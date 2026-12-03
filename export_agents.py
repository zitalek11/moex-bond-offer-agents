"""Build the agent export from public MOEX buyback and acquisition notices.

Network is used only to read public ISS pages. Output is a local xlsx file.

Usage:
  python3 export_agents.py --xlsx ~/Downloads/MOEX-агенты-оферт-облигаций.xlsx
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bond_offer_notices.client import FetchError
from bond_offer_notices.discover import collect_relevant, fetch_notice, title_is_relevant
from bond_offer_notices.regnumbers import fill_missing_regnumbers
from bond_offer_notices.xlsx_export import write_xlsx
from run_poc import FIXTURES, build_notice, cross_check, load_fixture

LOG = logging.getLogger("bond_offer_export")
CACHE = ROOT / "cache" / "notices"
INDEX_PATH = ROOT / "cache" / "notice-index-full.jsonl"
REGNUMBER_CACHE = ROOT / "cache" / "regnumbers.json"

INSTRUMENT_COLUMNS = [
    "source_url",
    "published_at",
    "event_date",
    "issuer_name",
    "security_name",
    "series",
    "isin",
    "trading_code",
    "registration_number",
    "registration_number_source",
    "participant_role",
    "agent_name",
    "buyer_name",
    "participant_name",
    "mc_code",
    "mc_code_raw",
    "settlement_code",
    "settlement_code_raw",
    "currency",
    "purchase_price_pct",
    "trading_mode",
    "purchase_form",
    "lot_size",
    "collection_start",
    "collection_end",
    "collection_time_start",
    "collection_time_end",
    "collection_schedule",
    "activation_date",
    "activation_time",
    "execution_time_start",
    "execution_time_end",
    "execution_schedule",
    "additional_conditions",
    "corporate_action_type",
    "template",
    "parsing_result",
    "quality_flags",
    "notice_id",
    "notes",
]


def load_cached(notice_id: int) -> dict | None:
    for folder in (FIXTURES, CACHE):
        path = folder / f"{notice_id}.json"
        if path.exists() and path.stat().st_size > 100:
            return load_fixture(path)
    return None


def save_cache(notice_id: int, payload: dict) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / f"{notice_id}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def discover_index(until: str) -> list[dict]:
    found, oldest, seen = collect_relevant(until=until, max_pages=900, pause_s=0.2)
    dedup: dict[int, dict] = {}
    for row in found:
        notice_id = int(row["id"])
        if title_is_relevant(str(row.get("title") or "")):
            dedup[notice_id] = row
    rows = [dedup[key] for key in sorted(dedup)]
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    with INDEX_PATH.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    LOG.info("index notices=%s oldest_seen=%s list_rows=%s", len(rows), oldest, seen)
    return rows


def fetch_all(rows: list[dict], *, pause_s: float) -> tuple[list[dict], list[dict]]:
    loaded = []
    failures = []
    for index, row in enumerate(rows, start=1):
        notice_id = int(row["id"])
        cached = load_cached(notice_id)
        if cached is None:
            try:
                fetched = fetch_notice(notice_id, pause_s=pause_s)
                save_cache(notice_id, fetched["_raw"])
                cached = load_cached(notice_id)
            except (FetchError, ValueError, OSError) as exc:
                failures.append({"notice_id": notice_id, "title": row.get("title") or "", "error": str(exc)})
                LOG.error("fetch %s failed: %s", notice_id, exc)
                continue
        if cached is None:
            failures.append({"notice_id": notice_id, "title": row.get("title") or "", "error": "empty cache"})
            continue
        try:
            loaded.append(build_notice(cached))
        except Exception as exc:  # noqa: BLE001 — one bad notice must not abort the export
            failures.append({"notice_id": notice_id, "title": row.get("title") or "", "error": str(exc)})
            LOG.error("parse %s failed: %s", notice_id, exc)
        if index % 25 == 0:
            LOG.info("processed %s/%s", index, len(rows))
    return loaded, failures


def _schedule(days: list | None) -> str:
    parts = []
    for day in days or []:
        date = day.get("date") or ""
        if not date:
            continue
        start = day.get("time_start") or ""
        end = day.get("time_end") or ""
        clock = f"{start}-{end}" if start or end else ""
        parts.append(f"{date} {clock}".strip())
    return "; ".join(parts)


def instrument_row(issue: dict) -> list:
    notes = "; ".join(issue.get("notes") or [])
    evidence = issue.get("evidence") or {}
    return [
        issue.get("source_url") or "",
        issue.get("source_published_at") or "",
        issue.get("event_date") or "",
        issue.get("issuer_name") or "",
        issue.get("security_name") or "",
        issue.get("series") or "",
        issue.get("isin") or "",
        issue.get("trading_code") or "",
        issue.get("registration_number") or "",
        evidence.get("registration_number_source") or "",
        issue.get("participant_role") or "",
        issue.get("agent_name") or "",
        issue.get("buyer_name") or "",
        issue.get("participant_name_normalized") or "",
        issue.get("participant_mc_code") or "",
        issue.get("mc_code_raw") or "",
        issue.get("settlement_code") or "",
        issue.get("settlement_code_raw") or "",
        issue.get("settlement_currency") or "",
        issue.get("purchase_price") or "",
        issue.get("trading_mode") or "",
        issue.get("purchase_form") or "",
        issue.get("lot_size") or "",
        issue.get("collection_start_date") or "",
        issue.get("collection_end_date") or "",
        issue.get("collection_time_start") or "",
        issue.get("collection_time_end") or "",
        _schedule(issue.get("collection_days")),
        issue.get("activation_date") or "",
        issue.get("activation_time") or "",
        issue.get("execution_time_start") or "",
        issue.get("execution_time_end") or "",
        _schedule(issue.get("execution_days")),
        issue.get("additional_conditions") or "",
        issue.get("corporate_action_type") or "",
        issue.get("template") or "",
        issue.get("parsing_result") or "",
        "|".join(issue.get("quality_flags") or []),
        issue.get("notice_id") or "",
        notes,
    ]


def agent_rows(issues: list[dict]) -> list[list]:
    grouped: dict[tuple, list[dict]] = defaultdict(list)
    for issue in issues:
        code = issue.get("participant_mc_code") or ""
        name = issue.get("agent_name") or issue.get("buyer_name") or issue.get("participant_name_normalized") or ""
        role = issue.get("participant_role") or ""
        if not code and not name:
            continue
        grouped[(role, name, code)].append(issue)
    header = ["participant_role", "participant_name", "mc_code", "instrument_count", "isin_count", "isins"]
    rows = [header]
    for (role, name, code), items in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0][1])):
        isins = []
        for issue in items:
            token = issue.get("isin") or issue.get("trading_code") or ""
            if token and token not in isins:
                isins.append(token)
        shown = ", ".join(isins[:80])
        if len(isins) > 80:
            shown += f" … (+{len(isins) - 80})"
        rows.append([role, name, code, len(items), len(isins), shown])
    return rows


def about_rows(summary: dict) -> list[list]:
    return [
        ["field", "value"],
        ["generated_at_utc", summary["generated_at"]],
        ["source", "https://iss.moex.com/iss/sitenews/{id}.json"],
        ["history_until", summary["until"]],
        ["notices", summary["notice_count"]],
        ["instrument_rows", summary["issue_count"]],
        ["fetch_failures", summary["failures"]],
        ["parsing", json.dumps(summary["parsing_result"], ensure_ascii=False)],
        [
            "role_rule",
            "AGENT заполняется только если документ называет агента. BUYER — колонка покупателя. В агента покупатель не копируется.",
        ],
        [
            "coverage",
            "Все уведомления ленты sitenews с заголовком про выкуп или приобретение облигаций до указанной даты. Это не справочник всех выпусков MOEX.",
        ],
        [
            "issuer_rule",
            "Эмитент берётся из строки «Наименование эмитента», иначе из названия выпуска или заголовка, если там есть организационно-правовая форма (ПАО, АО, ООО, АКБ и похожие) или «Минфин». Иначе из «полученного от …». Без такой формы ячейка пустая.",
        ],
        [
            "regnumber_rule",
            "Регистрационный номер из уведомления. Если в тексте его нет, а ISIN есть — из ISS securities description REGNUMBER. registration_number_source: notice или iss.",
        ],
        [
            "nominal",
            "Сумма номинала в этих уведомлениях не указана. В тексте есть только цена в процентах от номинала.",
        ],
    ]


def load_saved_index() -> list[dict]:
    if not INDEX_PATH.exists():
        raise SystemExit(f"no saved index at {INDEX_PATH}")
    rows = []
    seen = set()
    for line in INDEX_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        notice_id = int(row["id"])
        if notice_id in seen or not title_is_relevant(str(row.get("title") or "")):
            continue
        seen.add(notice_id)
        rows.append(row)
    return rows


def export(until: str, xlsx_path: Path, *, pause_s: float, reuse_index: bool) -> dict:
    rows = load_saved_index() if reuse_index else discover_index(until)
    notices, failures = fetch_all(rows, pause_s=pause_s)
    filled_reg = fill_missing_regnumbers(notices, REGNUMBER_CACHE)
    LOG.info("registration numbers filled from ISS: %s", filled_reg)
    cross_check(notices)
    issues = [issue for notice in notices for issue in notice["issues"]]
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "until": until,
        "notice_count": len(notices),
        "issue_count": len(issues),
        "failures": len(failures),
        "parsing_result": {},
    }
    for issue in issues:
        summary["parsing_result"][issue["parsing_result"]] = summary["parsing_result"].get(issue["parsing_result"], 0) + 1
    instrument_sheet = [INSTRUMENT_COLUMNS]
    instrument_sheet.extend(instrument_row(issue) for issue in issues)
    failure_sheet = [["notice_id", "title", "error"]]
    failure_sheet.extend([item["notice_id"], item["title"], item["error"]] for item in failures)
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    write_xlsx(
        xlsx_path,
        [
            ("Инструменты", instrument_sheet),
            ("Агенты", agent_rows(issues)),
            ("Ошибки", failure_sheet),
            ("О выгрузке", about_rows(summary)),
        ],
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Export MOEX bond-offer agents to xlsx")
    parser.add_argument("--until", default="2022-01-01", help="Include sitenews published on or after this date")
    parser.add_argument(
        "--xlsx",
        type=Path,
        default=Path.home() / "Downloads" / "MOEX-агенты-оферт-облигаций.xlsx",
    )
    parser.add_argument("--pause", type=float, default=0.25, help="Pause between notice downloads, seconds")
    parser.add_argument("--reuse-index", action="store_true", help="Parse the saved index and cache, without calling MOEX")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    summary = export(args.until, args.xlsx, pause_s=args.pause, reuse_index=args.reuse_index)
    LOG.info("wrote %s notices=%s instruments=%s failures=%s", args.xlsx, summary["notice_count"], summary["issue_count"], summary["failures"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
