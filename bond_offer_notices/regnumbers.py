"""Fill a missing state registration number from the public ISS security card.

The notice stays the source of truth. This lookup runs only when the notice
has an ISIN and no registration number of its own.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from bond_offer_notices.client import FetchError, get_json
from bond_offer_notices.textutil import ISIN_RE

_URL = "https://iss.moex.com/iss/securities/{isin}.json?iss.meta=off&iss.only=description"


def _read_cache(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items()}


def _write_cache(path: Path, cache: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")


def _fetch(isin: str) -> tuple[str, str | None]:
    try:
        payload = get_json(_URL.format(isin=quote(isin)), pause_s=0)
    except FetchError:
        return isin, None
    table = payload.get("description") or {}
    columns = table.get("columns") or []
    for row in table.get("data") or []:
        record = dict(zip(columns, row))
        if str(record.get("name") or "").upper() == "REGNUMBER":
            return isin, str(record.get("value") or "").strip()
    return isin, ""


def lookup_regnumbers(isins: list[str], cache_path: Path, *, workers: int = 8) -> dict[str, str]:
    """Return ISIN -> registration number. Missing cards map to an empty string."""
    cache = _read_cache(cache_path)
    pending = [isin for isin in dict.fromkeys(isins) if isin not in cache]
    if pending:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for isin, value in pool.map(_fetch, pending):
                if value is None:
                    continue
                cache[isin] = value
        _write_cache(cache_path, cache)
    return {isin: cache.get(isin, "") for isin in isins}


def fill_missing_regnumbers(notices: list[dict], cache_path: Path, *, workers: int = 8) -> int:
    needed: list[tuple[dict, str]] = []
    for notice in notices:
        for issue in notice["issues"]:
            if issue.get("registration_number"):
                continue
            isin = issue.get("isin") or ""
            if not isin and ISIN_RE.fullmatch(issue.get("trading_code") or ""):
                isin = issue["trading_code"]
            if isin:
                needed.append((issue, isin))
    if not needed:
        return 0
    found = lookup_regnumbers([isin for _, isin in needed], cache_path, workers=workers)
    filled = 0
    for issue, isin in needed:
        value = found.get(isin) or ""
        if not value:
            continue
        issue["registration_number"] = value
        issue["evidence"]["registration_number_source"] = "iss"
        filled += 1
    return filled
