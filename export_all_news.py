"""Download the public MOEX news archive and write one workbook.

The list is the date-filtered form on https://www.moex.com/ru/news/.
Without a date, that page shows only the last three years. This script
sets the range from 2001-01-01. Each article is https://www.moex.com/n{id}.

Usage:
  python3 export_all_news.py
  python3 export_all_news.py --reuse-cache --xlsx ~/Downloads/MOEX-все-новости.xlsx
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bond_offer_notices.client import FetchError
from bond_offer_notices.event_type import classify_event
from bond_offer_notices.html_tables import html_to_text
from bond_offer_notices.parse import parse_notice
from bond_offer_notices.site_archive import fetch_article, fetch_list_page, parse_list_page
from bond_offer_notices.textutil import ISIN_RE, fold_latin
from bond_offer_notices.xlsx_export import write_xlsx

LOG = logging.getLogger("moex_all_news")
INDEX_PATH = ROOT / "cache" / "site-index.jsonl"
ARTICLE_DIR = ROOT / "cache" / "site-articles"
_MAX_TEXT = 32000
_REG_TOKEN = __import__("re").compile(r"\b[1-9](?:B\d{2}|-\d{2})(?:-[0-9A-Z]{1,8}){1,6}\b")

NEWS_COLUMNS = [
    "source_url",
    "published_at",
    "title",
    "event_type",
    "issuer_name",
    "isin",
    "registration_number",
    "trading_code",
    "series",
    "agent_name",
    "buyer_name",
    "mc_code",
    "notice_id",
    "text",
]

ISSUE_COLUMNS = [
    "source_url",
    "published_at",
    "title",
    "event_type",
    "issuer_name",
    "security_name",
    "series",
    "isin",
    "trading_code",
    "registration_number",
    "participant_role",
    "agent_name",
    "buyer_name",
    "mc_code",
    "settlement_code",
    "currency",
    "purchase_price_pct",
    "trading_mode",
    "event_date",
    "notice_id",
]


def _uniq(values) -> list[str]:
    found = []
    for value in values:
        text = (value or "").strip()
        if text and text not in found:
            found.append(text)
    return found


def _join(values) -> str:
    return "; ".join(_uniq(values))


def load_index() -> list[dict]:
    rows = []
    seen = set()
    for line in INDEX_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        notice_id = int(row["id"])
        if notice_id in seen:
            continue
        seen.add(notice_id)
        rows.append(row)
    return rows


def save_index(rows: list[dict]) -> None:
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    with INDEX_PATH.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _page_rows(page: int, day1: str, day2: str) -> list[dict]:
    last_error: Exception | None = None
    for _ in range(3):
        try:
            return parse_list_page(fetch_list_page(page, day1=day1, day2=day2))
        except FetchError as exc:
            last_error = exc
    raise last_error or FetchError(str(page), "empty")


def last_page(day1: str, day2: str) -> int:
    lo, hi = 1, 5000
    last = 1
    while lo <= hi:
        mid = (lo + hi) // 2
        rows = _page_rows(mid, day1, day2)
        LOG.info("probe page %s rows %s", mid, len(rows))
        if rows:
            last = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return last


def collect_index(day1: str, day2: str, *, workers: int) -> list[dict]:
    end = last_page(day1, day2)
    LOG.info("archive pages 1..%s", end)
    found: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_page_rows, page, day1, day2): page for page in range(1, end + 1)}
        done = 0
        for future in as_completed(futures):
            done += 1
            page = futures[future]
            for row in future.result():
                found[int(row["id"])] = row
            if done % 100 == 0 or done == end:
                LOG.info("listed pages %s/%s notices %s", done, end, len(found))
    rows = sorted(found.values(), key=lambda row: (str(row.get("published_at") or ""), int(row["id"])), reverse=True)
    save_index(rows)
    return rows


def article_path(notice_id: int) -> Path:
    return ARTICLE_DIR / f"{notice_id}.json"


def download_article(row: dict) -> dict:
    notice_id = int(row["id"])
    path = article_path(notice_id)
    if path.exists() and path.stat().st_size > 40:
        return json.loads(path.read_text(encoding="utf-8"))
    article = fetch_article(notice_id)
    if not article.get("title"):
        article["title"] = row.get("title") or ""
    if not article.get("published_at"):
        article["published_at"] = row.get("published_at") or ""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(article, ensure_ascii=False), encoding="utf-8")
    return article


def download_articles(rows: list[dict], *, workers: int) -> tuple[dict[int, dict], list[dict]]:
    pending = [row for row in rows if not article_path(int(row["id"])).exists()]
    LOG.info("articles cached %s to fetch %s", len(rows) - len(pending), len(pending))
    failures = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_article, row): row for row in pending}
        done = 0
        for future in as_completed(futures):
            done += 1
            row = futures[future]
            try:
                future.result()
            except (FetchError, OSError, ValueError) as exc:
                failures.append({"notice_id": int(row["id"]), "title": row.get("title") or "", "error": str(exc)})
                LOG.error("article %s failed: %s", row["id"], exc)
            if done % 250 == 0 or done == len(pending):
                LOG.info("downloaded %s/%s failures %s", done, len(pending), len(failures))
    loaded = {}
    for row in rows:
        path = article_path(int(row["id"]))
        if path.exists():
            loaded[int(row["id"])] = json.loads(path.read_text(encoding="utf-8"))
    return loaded, failures


def _reg_tokens(text: str) -> list[str]:
    compact = fold_latin(text or "")
    return _uniq(_REG_TOKEN.findall(compact))


def build_rows(index_rows: list[dict], articles: dict[int, dict]) -> tuple[list[list], list[list], Counter]:
    news_sheet = [NEWS_COLUMNS]
    issue_sheet = [ISSUE_COLUMNS]
    types: Counter = Counter()
    for row in index_rows:
        notice_id = int(row["id"])
        article = articles.get(notice_id) or {}
        title = article.get("title") or row.get("title") or ""
        published = article.get("published_at") or row.get("published_at") or ""
        body_html = article.get("body_html") or ""
        plain = html_to_text(body_html)
        if len(plain) > _MAX_TEXT:
            plain = plain[: _MAX_TEXT - 1] + "…"
        event_type = classify_event(title)
        types[event_type] += 1
        parsed = parse_notice(notice_id, title, published, body_html) if body_html else {"issues": []}
        issues = parsed.get("issues") or []
        isins = _uniq([issue.get("isin") for issue in issues] + ISIN_RE.findall(fold_latin(plain)))
        regs = _uniq([issue.get("registration_number") for issue in issues] + _reg_tokens(plain))
        news_sheet.append(
            [
                row.get("source_url") or article.get("source_url") or f"https://www.moex.com/n{notice_id}",
                published,
                title,
                event_type,
                _join(issue.get("issuer_name") for issue in issues),
                _join(isins),
                _join(regs),
                _join(issue.get("trading_code") for issue in issues),
                _join(issue.get("series") for issue in issues),
                _join(issue.get("agent_name") for issue in issues),
                _join(issue.get("buyer_name") for issue in issues),
                _join(issue.get("participant_mc_code") for issue in issues),
                notice_id,
                plain,
            ]
        )
        for issue in issues:
            if not any(
                issue.get(key)
                for key in (
                    "isin",
                    "trading_code",
                    "registration_number",
                    "agent_name",
                    "buyer_name",
                    "issuer_name",
                    "participant_mc_code",
                )
            ):
                continue
            issue_sheet.append(
                [
                    row.get("source_url") or f"https://www.moex.com/n{notice_id}",
                    published,
                    title,
                    event_type,
                    issue.get("issuer_name") or "",
                    issue.get("security_name") or "",
                    issue.get("series") or "",
                    issue.get("isin") or "",
                    issue.get("trading_code") or "",
                    issue.get("registration_number") or "",
                    issue.get("participant_role") or "",
                    issue.get("agent_name") or "",
                    issue.get("buyer_name") or "",
                    issue.get("participant_mc_code") or "",
                    issue.get("settlement_code") or "",
                    issue.get("settlement_currency") or "",
                    issue.get("purchase_price") or "",
                    issue.get("trading_mode") or "",
                    issue.get("event_date") or "",
                    notice_id,
                ]
            )
    return news_sheet, issue_sheet, types


def export(day1: str, day2: str, xlsx_path: Path, *, workers: int, reuse_cache: bool) -> dict:
    if reuse_cache and INDEX_PATH.exists():
        rows = load_index()
        LOG.info("reuse index notices %s", len(rows))
    else:
        rows = collect_index(day1, day2, workers=workers)
    articles, failures = download_articles(rows, workers=workers)
    news_sheet, issue_sheet, types = build_rows(rows, articles)
    type_sheet = [["event_type", "notices"]]
    type_sheet.extend([label, count] for label, count in types.most_common())
    about = [
        ["field", "value"],
        ["generated_at_utc", datetime.now(timezone.utc).isoformat()],
        ["source", "https://www.moex.com/ru/news/ with day1=20010101"],
        ["article", "https://www.moex.com/n{id}"],
        ["day1", day1],
        ["day2", day2],
        ["notices", len(rows)],
        ["articles_saved", len(articles)],
        ["issue_rows", len(issue_sheet) - 1],
        ["fetch_failures", len(failures)],
        [
            "default_list",
            "Открытая страница /ru/news/ без фильтра показывает примерно три последних года. Архив с 2001 года — та же форма, поле day1.",
        ],
    ]
    failure_sheet = [["notice_id", "title", "error"]]
    failure_sheet.extend([item["notice_id"], item["title"], item["error"]] for item in failures)
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    write_xlsx(
        xlsx_path,
        [
            ("Новости", news_sheet),
            ("Выпуски", issue_sheet),
            ("Типы", type_sheet),
            ("Ошибки", failure_sheet),
            ("О выгрузке", about),
        ],
    )
    return {
        "notices": len(rows),
        "articles": len(articles),
        "issues": len(issue_sheet) - 1,
        "failures": len(failures),
        "types": dict(types),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export the MOEX website news archive")
    parser.add_argument("--day1", default="20010101")
    parser.add_argument("--day2", default=datetime.now().strftime("%Y%m%d"))
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--reuse-cache", action="store_true")
    parser.add_argument(
        "--xlsx",
        type=Path,
        default=Path.home() / "Downloads" / "MOEX-все-новости.xlsx",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    summary = export(args.day1, args.day2, args.xlsx, workers=max(1, args.workers), reuse_cache=args.reuse_cache)
    LOG.info("wrote %s %s", args.xlsx, summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
