"""Extract buyback requisites from one MOEX sitenews HTML body.

Values are taken only from the document. A missing source field stays null
with FIELD_NOT_PRESENT_IN_SOURCE. Settlement code is never copied into
settlement mode, and a buyer is never copied into agent_name.
"""

from __future__ import annotations

import re
from html import unescape

from bond_offer_notices.html_tables import extract_tables, html_to_text
from bond_offer_notices.textutil import (
    ISIN_RE,
    fold_latin,
    norm,
    normalize_currency,
    normalize_participant_id,
    parse_dotted_date,
    parse_ru_range,
    parse_russian_date,
    parse_time,
    parse_time_range,
    settlement_tokens,
)

_RELATED_RE = re.compile(r"https?://www\.moex\.com/n(\d+)")
_REG_RE = re.compile(r"регистрационн\w*\s+номер\w*(?:\s+выпуска)?\s*[–—-]?\s*([0-9A-Z][0-9A-Z-]{6,})", re.I)
_TRADE_RE = re.compile(r"торговый\s+код\s*[–—-]?\s*([A-Z0-9]{12})", re.I)
_ISIN_LABEL_RE = re.compile(r"ISIN\s*[–—:\-]?\s*([A-Z]{2}[A-Z0-9]{9}\d)", re.I)


def _blank_issue() -> dict:
    return {
        "isin": None,
        "trading_code": None,
        "registration_number": None,
        "security_name": None,
        "series": None,
        "issuer_name": None,
        "event_date": None,
        "agent_name": None,
        "buyer_name": None,
        "participant_role": None,
        "participant_name_raw": None,
        "participant_name_normalized": None,
        "mc_code_raw": None,
        "participant_mc_code": None,
        "participant_source": None,
        "settlement_code_raw": None,
        "settlement_code": None,
        "settlement_codes": [],
        "settlement_mode": None,
        "settlement_currency": None,
        "currency_raw": None,
        "trading_mode": None,
        "purchase_form": None,
        "lot_size": None,
        "purchase_price": None,
        "purchase_price_unit": None,
        "collection_start_date": None,
        "collection_end_date": None,
        "activation_date": None,
        "activation_time": None,
        "collection_time_start": None,
        "collection_time_end": None,
        "execution_time_start": None,
        "execution_time_end": None,
        "collection_days": [],
        "execution_days": [],
        "additional_conditions": None,
        "order_submission_requirements": None,
        "evidence": {},
    }


def _clean_name(value: str) -> str:
    text = unescape(value or "")
    text = text.replace("«", '"').replace("»", '"')
    return re.sub(r"\s+", " ", text).strip(" .;")


def _split_participant(value: str) -> tuple[str, str | None]:
    raw_id = None
    match = re.search(
        r"идентификатор[^()]{0,80}?([A-ZА-Я]{2}\d{10})",
        value or "",
        flags=re.I,
    )
    if match:
        raw_id = match.group(1)
    name = re.sub(r"\([^)]*идентификатор[^)]*\)", "", value or "", flags=re.I)
    name = re.sub(r"\(далее\s*[–—-]\s*покупатель\)", "", name, flags=re.I)
    return _clean_name(name), raw_id


def _apply_participant(issue: dict, raw: str, role: str, source: str) -> None:
    name, raw_id = _split_participant(raw)
    issue["participant_role"] = role
    issue["participant_name_raw"] = raw.strip()
    issue["participant_name_normalized"] = name or None
    issue["participant_source"] = source
    issue["mc_code_raw"] = raw_id
    issue["participant_mc_code"] = normalize_participant_id(raw_id)
    if role == "AGENT":
        issue["agent_name"] = name or None
        if re.search(r"далее\s*[–—-]\s*покупатель", raw, flags=re.I):
            issue["buyer_name"] = name or None
            issue["evidence"]["role_alias"] = "source defines this agent as buyer"
    elif role == "BUYER":
        issue["buyer_name"] = name or None
    else:
        issue["evidence"]["order_addressee"] = name or None


def _apply_settlement(issue: dict, raw: str | None) -> None:
    if not raw:
        return
    issue["settlement_code_raw"] = raw.strip()
    codes = settlement_tokens(raw)
    issue["settlement_codes"] = codes
    issue["settlement_code"] = codes[0] if len(codes) == 1 else None


def _apply_price(issue: dict, raw: str | None) -> None:
    if not raw:
        return
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", raw)
    if match:
        issue["purchase_price"] = match.group(1).replace(",", ".")
        issue["purchase_price_unit"] = "percent_of_nominal"
    else:
        issue["purchase_price"] = raw.strip()
        issue["purchase_price_unit"] = None


def _apply_currency(issue: dict, raw: str | None) -> None:
    if not raw or issue["currency_raw"]:
        return
    issue["currency_raw"] = re.sub(r"\s+", " ", raw).strip(" .;")
    issue["settlement_currency"] = normalize_currency(raw)


def _apply_purchase_info(issue: dict, raw: str) -> None:
    issue["purchase_form"] = raw.strip()
    mode = re.search(r"режиме торгов\s*[«\"]([^»\"]+)[»\"]", raw, flags=re.I)
    if mode and not issue["trading_mode"]:
        issue["trading_mode"] = mode.group(1).strip()
    currency = re.search(r"расч[её]ты\s*:\s*([^.)]+)", raw, flags=re.I)
    if currency:
        _apply_currency(issue, currency.group(1))


def _label(value: str) -> str | None:
    text = norm(value)
    if text.startswith("наименование эмитента"):
        return "issuer"
    if text == "isin" or text.startswith("isin "):
        return "isin"
    if "торговый код" in text:
        return "trading_code"
    if "регистрационный номер" in text or "государственный регистрационный" in text:
        return "registration_number"
    if text.startswith("код расчетов"):
        return "settlement"
    if "агент" in text and "наименование" in text:
        return "agent"
    if "цена приобретения" in text:
        return "price"
    if "лот" in text and "размер" in text:
        return "lot"
    if "дата начала сбора" in text:
        return "collection_start"
    if "дата окончания сбора" in text:
        return "collection_end"
    if text.startswith("дата активации"):
        return "activation"
    if "информация о приобретении" in text:
        return "purchase_info"
    if "наименование ценной бумаги" in text or "полное наименование ценных бумаг" in text:
        return "security_name"
    if "время активации" in text:
        return "activation_time"
    return None


def _schedule_kind(header: str) -> str | None:
    text = norm(header)
    if "удовлетвор" in text:
        return "execution"
    if "сбор" in text:
        return "collection"
    return None


def _consume_kv_table(table: list[list[str]]) -> list[dict]:
    issues: list[dict] = []
    issue = _blank_issue()
    schedule_kind = None
    started = False

    def flush() -> None:
        nonlocal issue, started
        if started:
            issues.append(issue)
        issue = _blank_issue()
        started = False

    for row in table:
        joined = " ".join(row)
        kind = _schedule_kind(joined) if "время начала" in norm(joined) and "дата" in norm(joined) else None
        if kind:
            schedule_kind = kind
            continue
        if len(row) == 3 and parse_dotted_date(row[0]) and schedule_kind:
            day = {
                "date": parse_dotted_date(row[0]),
                "time_start": parse_time(row[1]),
                "time_end": parse_time(row[2]),
            }
            issue[f"{schedule_kind}_days"].append(day)
            started = True
            continue
        if len(row) != 2:
            schedule_kind = None
            continue
        schedule_kind = None
        key = _label(row[0])
        if key is None:
            continue
        if key == "issuer" and started and issue.get("issuer_name"):
            flush()
        value = row[1].strip()
        started = True
        if key == "issuer":
            issue["issuer_name"] = _clean_name(value)
        elif key == "isin":
            match = ISIN_RE.search(fold_latin(value))
            issue["isin"] = match.group(1) if match else None
            issue["evidence"]["isin"] = value
        elif key == "trading_code":
            issue["trading_code"] = fold_latin(re.sub(r"\s+", "", value))
        elif key == "registration_number":
            issue["registration_number"] = _registration_number(value)
        elif key == "settlement":
            _apply_settlement(issue, value)
            issue["evidence"]["settlement"] = value
        elif key == "agent":
            _apply_participant(issue, value, "AGENT", "kv_table")
            issue["evidence"]["participant"] = value
        elif key == "price":
            _apply_price(issue, value)
        elif key == "lot":
            issue["lot_size"] = value
        elif key == "collection_start":
            issue["collection_start_date"] = parse_dotted_date(value)
        elif key == "collection_end":
            issue["collection_end_date"] = parse_dotted_date(value)
        elif key == "activation":
            issue["activation_date"] = parse_dotted_date(value) or parse_russian_date(value)
            issue["event_date"] = issue["activation_date"]
        elif key == "purchase_info":
            _apply_purchase_info(issue, value)
        elif key == "security_name":
            issue["security_name"] = _clean_name(value)
        elif key == "activation_time":
            issue["activation_time"] = parse_time(value)
            extra_day = parse_dotted_date(value)
            if extra_day and not issue["activation_date"]:
                issue["activation_date"] = extra_day
                issue["event_date"] = extra_day
    flush()
    return issues


def _is_headerless_multi(table: list[list[str]]) -> bool:
    hits = 0
    for row in table:
        if len(row) < 5:
            continue
        isin = fold_latin(re.sub(r"\s+", "", row[1]))
        code = fold_latin(re.sub(r"\s+", "", row[4]))
        if parse_dotted_date(row[0]) and ISIN_RE.fullmatch(isin) and re.fullmatch(r"[A-Z]{2}\d{10}", code):
            hits += 1
    return hits >= 1


def _consume_headerless_multi(table: list[list[str]]) -> list[dict]:
    issues = []
    for row in table:
        if len(row) < 5:
            continue
        isin_match = ISIN_RE.fullmatch(fold_latin(re.sub(r"\s+", "", row[1])))
        if not parse_dotted_date(row[0]) or not isin_match:
            continue
        issue = _blank_issue()
        issue["event_date"] = parse_dotted_date(row[0])
        issue["isin"] = isin_match.group(1)
        issue["security_name"] = _clean_name(row[2])
        buyer = row[3]
        raw_id = row[4]
        if buyer or raw_id:
            _apply_participant(
                issue,
                f"{buyer} (идентификатор в системе торгов – {raw_id})",
                "BUYER",
                "headerless_table",
            )
            issue["mc_code_raw"] = raw_id.strip() or issue["mc_code_raw"]
            issue["participant_mc_code"] = normalize_participant_id(raw_id)
        if len(row) > 5 and row[5].strip():
            issue["additional_conditions"] = row[5]
            _fill_from_prose(issue, row[5], overwrite=False)
            issue["evidence"]["conditions"] = re.sub(r"\s+", " ", row[5])[:300]
        issues.append(issue)
    return issues


_LEGAL = r"(?:ПАО|ОАО|ЗАО|НАО|АО|ООО|АКБ|НКО|МФК|КБ)"
_TITLE_ISSUER_RE = re.compile(
    rf"(?:еврооблигац\w+|облигац\w+)\s+(?:серии\s+\S+\s+)?({_LEGAL}\b.+?)(?=\s+с\s+\d|\s+на\s+\d|\s+\d{{1,2}}\s+[а-я]|\s*$)",
    re.I,
)
_SEC_ISSUER_RE = re.compile(
    rf"(?:биржев\w+|корпоративн\w+)\s+(\S+)\s+({_LEGAL}\b.+)$",
    re.I,
)
_MINFIN_RE = re.compile(r"\b(Минфин\w*\s+.+)$", re.I)
_SERIES_LABELED_RE = re.compile(r"серии\s+([0-9A-ZА-Я][0-9A-ZА-Я.\-]{1,40})", re.I)
_SERIES_AFTER_KIND_RE = re.compile(
    r"(?:биржев\w+|корпоративн\w+)\s+([0-9A-ZА-Я][0-9A-ZА-Я.\-]{1,40})\b",
    re.I,
)
_RECEIVED_FROM_RE = re.compile(
    rf"полученного от\s+({_LEGAL}\b[^,.]{{2,160}})",
    re.I,
)


def _series_token(token: str) -> str | None:
    token = (token or "").strip(" .,;")
    if not token or len(token) > 40:
        return None
    if token.upper() in {"ПАО", "ОАО", "ЗАО", "НАО", "АО", "ООО", "АКБ", "НКО", "МФК", "КБ"}:
        return None
    if not re.search(r"\d", token) and "-" not in token:
        return None
    return token


def _series_from(text: str) -> str | None:
    labeled = _SERIES_LABELED_RE.search(text or "")
    if labeled:
        return _series_token(labeled.group(1))
    short = _SERIES_AFTER_KIND_RE.search(text or "")
    if short:
        return _series_token(short.group(1))
    return None


def _trim_issuer(value: str) -> str | None:
    text = _clean_name(value)
    text = re.split(r"\s+(?:о|об|с|на|в)\s+", text, maxsplit=1, flags=re.I)[0].strip(" .")
    return text or None


def _issuer_from_security_name(name: str) -> str | None:
    if not name:
        return None
    match = _SEC_ISSUER_RE.search(name)
    if match:
        return _trim_issuer(match.group(2))
    ministry = _MINFIN_RE.search(name)
    if ministry:
        return _trim_issuer(ministry.group(1))
    if "облигац" not in norm(name) and re.search(r"[A-Za-zА-Яа-я]", name) and len(name.strip()) > 4:
        return _trim_issuer(name)
    return None


def _issuer_from_title(title: str) -> str | None:
    match = _TITLE_ISSUER_RE.search(title or "")
    if not match:
        return None
    return _trim_issuer(match.group(1))


def _issuer_from_received(text: str) -> str | None:
    match = _RECEIVED_FROM_RE.search(text or "")
    if not match:
        return None
    return _trim_issuer(match.group(1))


def _apply_identity(issue: dict, title: str, text: str) -> None:
    if not issue.get("issuer_name"):
        issue["issuer_name"] = (
            _issuer_from_security_name(issue.get("security_name") or "")
            or _issuer_from_title(title)
            or _issuer_from_received(text)
        )
    if not issue.get("series"):
        issue["series"] = _series_from(issue.get("security_name") or "") or _series_from(title)
    if issue.get("registration_number") and not issue["evidence"].get("registration_number_source"):
        issue["evidence"]["registration_number_source"] = "notice"


def _registration_number(value: str) -> str | None:
    raw = re.split(r"\s+от\s+", value or "", maxsplit=1, flags=re.I)[0]
    compact = re.sub(r"[^0-9A-Z-]", "", fold_latin(raw))
    if re.fullmatch(r"[0-9][0-9A-Z-]{5,}", compact):
        return compact
    return None


def _is_reg_list(table: list[list[str]]) -> bool:
    if len(table) < 2:
        return False
    header = norm(" ".join(table[0]))
    return "регистрационный номер" in header and ("торговый код" in header or "isin" in header)


def _consume_reg_list(table: list[list[str]]) -> list[dict]:
    header = [norm(cell) for cell in table[0]]
    issues = []
    for row in table[1:]:
        padded = row + [""] * (len(header) - len(row))
        cells = dict(zip(header, padded))
        reg = _registration_number(_cell(cells, "регистрационный номер"))
        code = fold_latin(re.sub(r"\s+", "", _cell(cells, "торговый код") or _cell(cells, "isin")))
        name = _clean_name(_cell(cells, "наименование"))
        if not reg and not ISIN_RE.fullmatch(code or ""):
            continue
        issue = _blank_issue()
        issue["registration_number"] = reg
        if ISIN_RE.fullmatch(code or ""):
            issue["isin"] = code
            issue["trading_code"] = code
        elif code:
            issue["trading_code"] = code
        issue["security_name"] = name or None
        price = _cell(cells, "цена")
        if price:
            _apply_price(issue, price)
        issues.append(issue)
    return issues


_SHARED_FIELDS = (
    "issuer_name",
    "agent_name",
    "buyer_name",
    "participant_role",
    "participant_name_raw",
    "participant_name_normalized",
    "mc_code_raw",
    "participant_mc_code",
    "participant_source",
    "settlement_code_raw",
    "settlement_code",
    "settlement_mode",
    "settlement_currency",
    "currency_raw",
    "trading_mode",
    "purchase_form",
    "lot_size",
    "purchase_price",
    "purchase_price_unit",
    "collection_start_date",
    "collection_end_date",
    "activation_date",
    "activation_time",
    "event_date",
)


def _copy_shared_fields(issues: list[dict], donors: list[dict]) -> None:
    donor = next(
        (
            item
            for item in donors
            if item.get("participant_mc_code") or item.get("agent_name") or item.get("buyer_name") or item.get("settlement_code")
        ),
        donors[0] if donors else None,
    )
    if donor is None:
        return
    for issue in issues:
        for field in _SHARED_FIELDS:
            if issue.get(field) in (None, "", []) and donor.get(field) not in (None, "", []):
                issue[field] = donor[field]
        if not issue["settlement_codes"] and donor.get("settlement_codes"):
            issue["settlement_codes"] = list(donor["settlement_codes"])
        if not issue["collection_days"] and donor.get("collection_days"):
            issue["collection_days"] = list(donor["collection_days"])
        if not issue["execution_days"] and donor.get("execution_days"):
            issue["execution_days"] = list(donor["execution_days"])


def _is_isin_catalog(table: list[list[str]]) -> bool:
    if len(table) < 2:
        return False
    header = norm(" ".join(table[0]))
    if "isin" not in header or "наименование" not in header or "покупател" in header:
        return False
    return ISIN_RE.search(fold_latin(table[1][0])) is not None


def _consume_isin_catalog(table: list[list[str]]) -> list[dict]:
    header = [norm(cell) for cell in table[0]]
    issues = []
    for row in table[1:]:
        padded = row + [""] * (len(header) - len(row))
        cells = dict(zip(header, padded))
        match = ISIN_RE.search(fold_latin(_cell(cells, "isin")))
        if not match:
            continue
        issue = _blank_issue()
        issue["isin"] = match.group(1)
        issue["security_name"] = _clean_name(_cell(cells, "наименование"))
        price = _cell(cells, "цена")
        if price:
            _apply_price(issue, price)
        issues.append(issue)
    return issues


def _is_multi_header(row: list[str]) -> bool:
    text = norm(" ".join(row))
    return "isin" in text and "покупател" in text and "идентификатор" in text


def _consume_multi_table(table: list[list[str]]) -> list[dict]:
    header_index = next((i for i, row in enumerate(table) if _is_multi_header(row)), None)
    if header_index is None:
        return []
    header = [norm(cell) for cell in table[header_index]]
    issues = []
    for row in table[header_index + 1 :]:
        if not any(cell.strip() for cell in row):
            continue
        padded = row + [""] * (len(header) - len(row))
        cells = dict(zip(header, padded))
        isin_raw = _cell(cells, "isin")
        event_raw = _cell(cells, "дата выкупа")
        if not parse_dotted_date(event_raw) and not ISIN_RE.search(fold_latin(isin_raw)):
            continue
        issue = _blank_issue()
        issue["event_date"] = parse_dotted_date(event_raw)
        match = ISIN_RE.search(fold_latin(isin_raw))
        issue["isin"] = match.group(1) if match else None
        issue["security_name"] = _clean_name(_cell(cells, "наименование выпуска"))
        buyer = _cell(cells, "наименование участника")
        raw_id = _cell(cells, "идентификатор участника")
        if buyer or raw_id:
            _apply_participant(issue, f"{buyer} (идентификатор в системе торгов – {raw_id})", "BUYER", "multi_table")
            issue["mc_code_raw"] = raw_id.strip() or issue["mc_code_raw"]
            issue["participant_mc_code"] = normalize_participant_id(raw_id)
        conditions = _cell(cells, "дополнительные условия")
        if conditions:
            issue["additional_conditions"] = conditions
            _fill_from_prose(issue, conditions, overwrite=False)
            issue["evidence"]["conditions"] = re.sub(r"\s+", " ", conditions)[:300]
        issues.append(issue)
    return issues


def _cell(cells: dict[str, str], needle: str) -> str:
    for key, value in cells.items():
        if needle in key:
            return value or ""
    return ""


def _window_after(text: str, keyword: str, size: int = 220) -> str:
    low = norm(text)
    idx = low.find(norm(keyword))
    if idx < 0:
        return ""
    return low[idx : idx + size]


def _fill_from_prose(issue: dict, text: str, *, overwrite: bool) -> None:
    def empty(field: str) -> bool:
        value = issue.get(field)
        return overwrite or value in (None, "", [])

    if empty("isin"):
        match = _ISIN_LABEL_RE.search(text)
        if match:
            issue["isin"] = fold_latin(match.group(1))
            issue["evidence"]["isin"] = match.group(0)
    if empty("trading_code"):
        match = _TRADE_RE.search(text)
        if match:
            issue["trading_code"] = fold_latin(match.group(1))
    if empty("registration_number"):
        match = _REG_RE.search(text)
        if match:
            issue["registration_number"] = _registration_number(match.group(1))
    if empty("trading_mode"):
        match = re.search(r"режиме торгов\s*[«\"]([^»\"]+)[»\"]", text, flags=re.I)
        if match:
            issue["trading_mode"] = match.group(1).strip()
    if empty("agent_name"):
        match = re.search(
            r"агентом,\s*выкупающим.{0,180}?выступит\s+(.+?\([^)]*идентификатор[^)]*\)(?:\s*\([^)]*покупатель[^)]*\))?)",
            text,
            flags=re.I | re.S,
        )
        if match:
            _apply_participant(issue, match.group(1), "AGENT", "prose")
            issue["evidence"]["participant"] = re.sub(r"\s+", " ", match.group(0))[:300]
    if empty("participant_mc_code") and empty("agent_name") and empty("buyer_name"):
        match = re.search(
            r"в адрес\s+(.+?\([^)]*идентификатор[^)]*\))",
            text,
            flags=re.I,
        )
        if match:
            _apply_participant(issue, match.group(1), "ORDER_ADDRESSEE", "prose")
            issue["evidence"]["participant"] = re.sub(r"\s+", " ", match.group(0))[:300]
    if empty("settlement_code_raw"):
        match = re.search(
            r"код(?:ы)?\s+расчетов\s*[–—:-]?\s*([A-ZА-Я0-9]+(?:\s+и\s+[A-ZА-Я0-9]+)?)",
            text,
            flags=re.I,
        )
        if match:
            _apply_settlement(issue, match.group(1))
            issue["evidence"]["settlement"] = re.sub(r"\s+", " ", match.group(0))[:180]
    if empty("purchase_price"):
        match = re.search(
            r"цен[аы]\s+приобретения[^%]{0,80}?(\d+(?:[.,]\d+)?)\s*%",
            text,
            flags=re.I,
        )
        if match:
            _apply_price(issue, match.group(0))
    if empty("currency_raw"):
        match = re.search(
            r"(?:валюта выкупа|расч[её]ты)\s*[–—:-]\s*([^\n.]{3,80})",
            text,
            flags=re.I,
        )
        if match:
            _apply_currency(issue, match.group(1))
    if empty("lot_size"):
        match = re.search(r"размер (?:стандартного |одного )?лота[^.]{0,80}", text, flags=re.I)
        if match:
            issue["lot_size"] = re.sub(r"\s+", " ", match.group(0)).strip()
    if empty("collection_start_date"):
        window = _window_after(text, "период сбора")
        start, end = parse_ru_range(window)
        if start:
            issue["collection_start_date"] = start
            issue["collection_end_date"] = end
    if empty("activation_date"):
        window = _window_after(text, "датой активации является") or _window_after(text, "дата активации")
        parsed = parse_russian_date(window)
        if parsed:
            issue["activation_date"] = parsed
    if empty("activation_time"):
        window = _window_after(text, "время активации")
        issue["activation_time"] = parse_time(window)
    if empty("event_date"):
        window = (
            _window_after(text, "датой приобретения")
            or _window_after(text, "дата приобретения")
            or _window_after(text, "дату приобретения")
        )
        parsed = parse_dotted_date(window) or parse_russian_date(window)
        if parsed:
            issue["event_date"] = parsed
        elif issue.get("activation_date"):
            issue["event_date"] = issue["activation_date"]
        else:
            match = re.search(
                r"(\d{1,2}\s+[а-я]+\s+\d{4})\s+года?\s+подача заявок",
                norm(text),
            )
            if match:
                issue["event_date"] = parse_russian_date(match.group(1))
    if empty("collection_time_start"):
        window = _window_after(text, "период сбора адресных заявок", 280)
        if not window:
            window = _window_after(text, "период сбора заявок", 180)
        start, end = parse_time_range(window)
        issue["collection_time_start"] = start
        issue["collection_time_end"] = end
    if empty("execution_time_start"):
        window = _window_after(text, "удовлетворение заявок", 180)
        start, end = parse_time_range(window)
        issue["execution_time_start"] = start
        issue["execution_time_end"] = end
    if "каждый рабочий день" in norm(text) and issue["collection_days"] == []:
        issue["evidence"]["collection_granularity"] = "range_only_no_daily_table"


def _classify(title: str, text: str, template: str) -> str:
    blob = norm(f"{title}\n{text}")
    if "проводиться не будут" in blob or norm(title).startswith("об отмене"):
        return "BUYBACK_CANCELLED"
    if "переговорных сделок" in blob:
        return "NEGOTIATED_DEAL_BUYBACK"
    if "выкуп: адресные заявки" in blob or "выкуп: адресные заявки" in norm(title):
        if template == "amendment":
            return "ADDRESS_BUYBACK_AMENDMENT"
        return "ADDRESS_ORDER_BUYBACK"
    if template == "amendment":
        return "BUYBACK_AMENDMENT"
    if "выкуп" in blob and "облигац" in blob:
        return "BOND_BUYBACK_UNSPECIFIED_MODE"
    return "UNCLASSIFIED"


def _template(title: str, tables: list[list[list[str]]]) -> str:
    low = norm(title)
    if low.startswith("об отмене"):
        return "cancellation"
    if low.startswith("дополнительные условия") or low.startswith("об изменении") or low.startswith("особенности проведения"):
        return "amendment"
    for table in tables:
        if any(_is_multi_header(row) for row in table) or _is_headerless_multi(table):
            return "multi_table"
    for table in tables:
        if _is_isin_catalog(table):
            return "isin_catalog"
    for table in tables:
        labels = [_label(row[0]) for row in table if len(row) == 2]
        if "isin" in labels or "issuer" in labels:
            return "kv_table"
    if any("дата сбора" in norm(" ".join(row)) for table in tables for row in table):
        return "schedule_amendment"
    return "narrative"


def _dates_from_schedule(issue: dict) -> None:
    days = [row["date"] for row in issue["collection_days"] if row.get("date")]
    if days:
        issue["collection_start_date"] = issue["collection_start_date"] or min(days)
        issue["collection_end_date"] = issue["collection_end_date"] or max(days)
        issue["collection_time_start"] = issue["collection_time_start"] or issue["collection_days"][0].get("time_start")
        issue["collection_time_end"] = issue["collection_time_end"] or issue["collection_days"][0].get("time_end")
    execution = [row for row in issue["execution_days"] if row.get("date")]
    if execution:
        issue["execution_time_start"] = issue["execution_time_start"] or execution[0].get("time_start")
        issue["execution_time_end"] = issue["execution_time_end"] or execution[0].get("time_end")


def _inherit_preamble(issues: list[dict], preamble: str) -> None:
    """Fill fields that the appendix states once for every row, and mark the source."""
    if len(issues) < 1 or not preamble:
        return
    probe = _blank_issue()
    _fill_from_prose(probe, preamble, overwrite=True)
    for field in ("trading_mode", "lot_size", "settlement_code_raw", "currency_raw"):
        if not probe.get(field):
            continue
        values = {issue.get(field) for issue in issues}
        if values == {None} or values == {None, ""}:
            for issue in issues:
                issue[field] = probe[field]
                issue["evidence"][f"{field}_source"] = "notice_preamble"
            if field == "settlement_code_raw":
                for issue in issues:
                    issue["settlement_codes"] = list(probe["settlement_codes"])
                    issue["settlement_code"] = probe["settlement_code"]
            if field == "currency_raw":
                for issue in issues:
                    issue["settlement_currency"] = probe["settlement_currency"]


def parse_notice(notice_id: int, title: str, published_at: str, html: str) -> dict:
    text = html_to_text(html or "")
    tables = extract_tables(html or "")
    template = _template(title, tables)
    action_type = _classify(title, text, template)
    issues: list[dict] = []
    reg_tables = [table for table in tables if _is_reg_list(table)]
    if reg_tables and template != "multi_table":
        for table in reg_tables:
            issues.extend(_consume_reg_list(table))
        shared: list[dict] = []
        reg_ids = {id(table) for table in reg_tables}
        for table in tables:
            if id(table) in reg_ids:
                continue
            if any(_is_multi_header(row) for row in table):
                issues.extend(_consume_multi_table(table))
            else:
                shared.extend(_consume_kv_table(table))
        _copy_shared_fields(issues, shared)
        if not issues:
            issues = [_blank_issue()]
        for issue in issues:
            _fill_from_prose(issue, text, overwrite=False)
    elif template == "multi_table":
        for table in tables:
            if any(_is_multi_header(row) for row in table):
                issues.extend(_consume_multi_table(table))
            elif _is_headerless_multi(table):
                issues.extend(_consume_headerless_multi(table))
        preamble = text.split("Приложение", 1)[0]
        _inherit_preamble(issues, preamble)
    elif template == "isin_catalog":
        for table in tables:
            if _is_isin_catalog(table):
                issues.extend(_consume_isin_catalog(table))
        for issue in issues:
            _fill_from_prose(issue, text, overwrite=False)
    elif template in {"kv_table", "amendment", "schedule_amendment"}:
        for table in tables:
            if any(_is_multi_header(row) for row in table):
                issues.extend(_consume_multi_table(table))
            else:
                issues.extend(_consume_kv_table(table))
        if not issues:
            issues = [_blank_issue()]
        for issue in issues:
            _fill_from_prose(issue, text, overwrite=False)
    else:
        issue = _blank_issue()
        _fill_from_prose(issue, text, overwrite=True)
        issues = [issue]

    for issue in issues:
        _dates_from_schedule(issue)
        if action_type == "BUYBACK_CANCELLED" and not issue["event_date"]:
            window = _window_after(text, "торгового дня")
            issue["event_date"] = parse_dotted_date(window) or parse_russian_date(window)
        if not issue["trading_mode"]:
            match = re.search(r"режиме торгов\s*[«\"]([^»\"]+)[»\"]", text, flags=re.I)
            if match:
                issue["trading_mode"] = match.group(1).strip()
        if issue["trading_code"] and issue["isin"] and issue["trading_code"] == issue["isin"]:
            issue["evidence"]["trading_code_equals_isin"] = True
        if issue["trading_code"] and not issue["isin"] and ISIN_RE.fullmatch(issue["trading_code"] or ""):
            issue["evidence"]["trading_code_isin_shaped_but_unlabeled"] = True
        _apply_identity(issue, title, text)

    related = [int(item) for item in _RELATED_RE.findall(html or "") if int(item) != int(notice_id)]
    # Footer links are not notice links; the regex is limited to /n{id}.
    return {
        "notice_id": int(notice_id),
        "source_url": f"https://www.moex.com/n{notice_id}",
        "iss_url": f"https://iss.moex.com/iss/sitenews/{notice_id}.json",
        "source_published_at": published_at,
        "title": unescape(title or ""),
        "document_type": "HTML",
        "template": template,
        "corporate_action_type": action_type,
        "related_notice_ids": related,
        "issue_count": len(issues),
        "issues": issues,
        "text_length": len(text),
        "table_count": len(tables),
        "has_pdf": ".pdf" in (html or "").lower(),
        "settlement_mode_label_present": "режим расчетов" in norm(text),
    }


