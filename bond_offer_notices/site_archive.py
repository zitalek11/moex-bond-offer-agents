"""Read the public news archive on www.moex.com.

The open list at /ru/news/ defaults to the last three years. The same form
accepts a date range back to 2001-01-01 (the field day1mindate on the page).
Article pages are https://www.moex.com/n{id}.
"""

from __future__ import annotations

import re
from html import unescape
from urllib.parse import urlencode

from bond_offer_notices.client import get_bytes
from bond_offer_notices.textutil import parse_dotted_date

LIST_URL = "https://www.moex.com/ru/news/"
ARTICLE_URL = "https://www.moex.com/n{notice_id}"

_RECORD_RE = re.compile(
    r"new-moex-news-list__date'>\s*([0-9.]{8,10})\s*</div>"
    r"(?:\s*<div class='new-moex-news-list__time'>\s*([0-9:]{4,5})\s*</div>)?"
    r".*?href='/n(\d+)'[^>]*>\s*(.*?)\s*</a>",
    re.S,
)


def _fields(page: int, *, day1: str, day2: str) -> dict[str, str]:
    def parts(token: str) -> tuple[str, str, str]:
        year, month, day = token[0:4], str(int(token[4:6])), str(int(token[6:8]))
        return day, month, year

    d1_day, d1_month, d1_year = parts(day1)
    d2_day, d2_month, d2_year = parts(day2)
    return {
        "pge": str(page),
        "ncat": "0",
        "exncat": "0",
        "exisdate": "1",
        "day1": day1,
        "day2": day2,
        "exday1": day1,
        "exday2": day2,
        "day1mindate": "20010101",
        "day2mindate": "20010101",
        "day1day": d1_day,
        "day1month": d1_month,
        "day1year": d1_year,
        "day2day": d2_day,
        "day2month": d2_month,
        "day2year": d2_year,
    }


def fetch_list_page(page: int, *, day1: str = "20010101", day2: str = "20261231") -> str:
    payload = urlencode(_fields(page, day1=day1, day2=day2)).encode()
    raw = get_bytes(
        LIST_URL,
        data=payload,
        content_type="application/x-www-form-urlencoded",
        timeout=40,
    )
    return raw.decode("utf-8", "replace")


def parse_list_page(html: str) -> list[dict]:
    rows = []
    seen = set()
    for match in _RECORD_RE.finditer(html or ""):
        notice_id = int(match.group(3))
        if notice_id in seen:
            continue
        seen.add(notice_id)
        day = parse_dotted_date(match.group(1)) or match.group(1)
        clock = (match.group(2) or "").strip()
        title = unescape(re.sub(r"\s+", " ", match.group(4)).strip())
        published = f"{day} {clock}".strip()
        rows.append(
            {
                "id": notice_id,
                "title": title,
                "published_at": published,
                "source_url": ARTICLE_URL.format(notice_id=notice_id),
            }
        )
    return rows


def slice_news_text(html: str) -> str:
    """Return the inner HTML of the article div, including nested divs."""
    match = re.search(r"<div[^>]*class=['\"]news_text['\"][^>]*>", html or "", flags=re.I)
    if not match:
        return ""
    start = match.end()
    depth = 1
    for tag in re.finditer(r"<div\b|</div>", html[start:], flags=re.I):
        if tag.group(0).lower().startswith("</"):
            depth -= 1
            if depth == 0:
                return html[start : start + tag.start()]
        else:
            depth += 1
    return html[start:]


def parse_article(html: str, *, notice_id: int) -> dict:
    title_match = re.search(r"class=['\"]news_title['\"]>(.*?)</h1>", html or "", flags=re.S | re.I)
    date_match = re.search(r"class=['\"]news_date['\"]>(.*?)</div>", html or "", flags=re.S | re.I)
    title = unescape(re.sub(r"<[^>]+>", " ", title_match.group(1))) if title_match else ""
    title = re.sub(r"\s+", " ", title).strip()
    date_raw = re.sub(r"<[^>]+>", " ", date_match.group(1)) if date_match else ""
    date_raw = re.sub(r"\s+", " ", date_raw).strip()
    day = parse_dotted_date(date_raw)
    clock = ""
    clock_match = re.search(r"(\d{1,2}:\d{2})", date_raw)
    if clock_match:
        clock = clock_match.group(1)
    published = f"{day} {clock}".strip() if day else date_raw
    return {
        "id": notice_id,
        "title": title,
        "published_at": published,
        "source_url": ARTICLE_URL.format(notice_id=notice_id),
        "body_html": slice_news_text(html),
    }


def fetch_article(notice_id: int) -> dict:
    raw = get_bytes(ARTICLE_URL.format(notice_id=notice_id), timeout=40)
    return parse_article(raw.decode("utf-8", "replace"), notice_id=notice_id)
