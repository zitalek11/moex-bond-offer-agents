"""Discover buyback notices in the public ISS sitenews list.

The list has no working search parameter. Callers must cap pages.
Observed page size is 50 rows even when a larger limit is requested.
"""

from __future__ import annotations

from bond_offer_notices.client import get_json

LIST_URL = "https://iss.moex.com/iss/sitenews.json?iss.meta=off&iss.only=sitenews&start={start}&limit=50"
DETAIL_URL = "https://iss.moex.com/iss/sitenews/{notice_id}.json?iss.meta=off"
PAGE_SIZE = 50


def title_is_relevant(title: str) -> bool:
    text = (title or "").lower().replace("ё", "е")
    if "облигац" not in text:
        return False
    if "выкуп" in text or "приобретен" in text:
        if "паев" in text or "паёв" in text or "ипиф" in text:
            return False
        return True
    return False


def iter_sitenews(*, max_pages: int = 2, pause_s: float = 0.35, start: int = 0):
    if max_pages < 1 or max_pages > 1200:
        raise ValueError("max_pages must be between 1 and 1200")
    if start < 0:
        raise ValueError("start must be >= 0")
    for page in range(max_pages):
        offset = start + page * PAGE_SIZE
        payload = get_json(LIST_URL.format(start=offset), pause_s=pause_s if page else 0)
        table = payload.get("sitenews") or {}
        columns = table.get("columns") or []
        rows = table.get("data") or []
        if not rows:
            return
        for row in rows:
            record = dict(zip(columns, row))
            yield record


def collect_relevant(*, until: str = "2022-01-01", max_pages: int = 900, pause_s: float = 0.2):
    """Page sitenews until `until` (YYYY-MM-DD) or the page cap. Returns matching list rows."""
    found: list[dict] = []
    seen = 0
    oldest = None
    for record in iter_sitenews(max_pages=max_pages, pause_s=pause_s, start=0):
        oldest = record.get("published_at")
        seen += 1
        if title_is_relevant(str(record.get("title") or "")):
            found.append(
                {
                    "id": record.get("id"),
                    "tag": record.get("tag"),
                    "title": record.get("title"),
                    "published_at": record.get("published_at"),
                    "modified_at": record.get("modified_at"),
                }
            )
        if seen % (PAGE_SIZE * 20) == 0:
            print(
                f"discover pages={seen // PAGE_SIZE} kept={len(found)} oldest={oldest}",
                flush=True,
            )
        if oldest and str(oldest) < until:
            break
    return found, oldest, seen


def fetch_notice(notice_id: int, *, pause_s: float = 0.35) -> dict:
    payload = get_json(DETAIL_URL.format(notice_id=notice_id), pause_s=pause_s)
    table = payload.get("content") or {}
    columns = table.get("columns") or []
    rows = table.get("data") or []
    if not rows:
        raise ValueError(f"empty sitenews content for {notice_id}")
    record = dict(zip(columns, rows[0]))
    record["_raw"] = payload
    return record
