"""Shared normalizers for notice text. No inferred business values."""

from __future__ import annotations

import re
from datetime import date

# Cyrillic homoglyphs that appear inside MC/EC identifiers and settlement codes.
_FOLD = str.maketrans(
    {
        "А": "A",
        "В": "B",
        "Е": "E",
        "К": "K",
        "М": "M",
        "Н": "H",
        "О": "O",
        "Р": "P",
        "С": "C",
        "Т": "T",
        "У": "Y",
        "Х": "X",
        "а": "a",
        "е": "e",
        "к": "k",
        "м": "m",
        "о": "o",
        "р": "p",
        "с": "c",
        "т": "t",
        "у": "y",
        "х": "x",
    }
)

MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}

ISIN_RE = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}\d)\b")
PARTICIPANT_RE = re.compile(r"\b([A-ZА-Я]{2}\d{10})\b")
SETTLEMENT_TOKEN_RE = re.compile(r"\b([A-ZА-Я]\s*[0-9])\b")


def norm(value: str) -> str:
    text = (value or "").replace("ё", "е").replace("Ё", "Е")
    text = text.replace("«", '"').replace("»", '"')
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def fold_latin(value: str) -> str:
    return (value or "").translate(_FOLD).upper()


def iso_date(day: int, month: int, year: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_dotted_date(value: str) -> str | None:
    match = re.search(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", value or "")
    if not match:
        return None
    return iso_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse_russian_date(value: str) -> str | None:
    dotted = parse_dotted_date(value)
    if dotted:
        return dotted
    match = re.search(r"\b(\d{1,2})\s+([а-я]+)\s+(\d{4})\b", norm(value))
    if not match or match.group(2) not in MONTHS:
        return None
    return iso_date(int(match.group(1)), MONTHS[match.group(2)], int(match.group(3)))


def parse_ru_range(snippet: str) -> tuple[str | None, str | None]:
    """Parse 'с 27 августа по 02 сентября 2025' or 'с 16 по 20 февраля 2026'."""
    text = norm(snippet)
    match = re.search(
        r"с\s+(\d{1,2})(?:\s+([а-я]+))?\s+по\s+(\d{1,2})\s+([а-я]+)\s+(\d{4})",
        text,
    )
    if not match or match.group(4) not in MONTHS:
        return None, None
    end_month = MONTHS[match.group(4)]
    year = int(match.group(5))
    start_month_name = match.group(2)
    start_month = MONTHS[start_month_name] if start_month_name in MONTHS else end_month
    start_year = year
    if start_month > end_month:
        start_year = year - 1
    return (
        iso_date(int(match.group(1)), start_month, start_year),
        iso_date(int(match.group(3)), end_month, year),
    )


def parse_time(value: str) -> str | None:
    match = re.search(r"(\d{1,2})\s*:\s*(\d{2})", value or "")
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def parse_time_range(value: str) -> tuple[str | None, str | None]:
    matches = re.findall(r"(\d{1,2}\s*:\s*\d{2})", value or "")
    if len(matches) >= 2:
        return parse_time(matches[0]), parse_time(matches[1])
    if len(matches) == 1:
        return parse_time(matches[0]), None
    return None, None


def normalize_participant_id(raw: str | None) -> str | None:
    if not raw:
        return None
    folded = fold_latin(re.sub(r"\s+", "", raw))
    return folded if re.fullmatch(r"[A-Z]{2}\d{10}", folded) else None


def settlement_tokens(raw: str | None) -> list[str]:
    if not raw:
        return []
    found: list[str] = []
    for match in SETTLEMENT_TOKEN_RE.finditer(fold_latin(raw)):
        token = re.sub(r"\s+", "", match.group(1))
        if token not in found:
            found.append(token)
    return found


def normalize_currency(raw: str | None) -> str | None:
    text = norm(raw or "")
    if not text:
        return None
    if "руб" in text:
        return "RUB"
    if "юан" in text or "cny" in text:
        return "CNY"
    if "доллар" in text or "usd" in text:
        return "USD"
    if "евро" in text or re.search(r"\beur\b", text):
        return "EUR"
    return None


def snippet(text: str, needle: str, limit: int = 240) -> str | None:
    if not text or not needle:
        return None
    idx = text.lower().find(needle.lower())
    if idx < 0:
        return None
    start = max(0, idx - 40)
    return re.sub(r"\s+", " ", text[start : start + limit]).strip()
