"""Quality flags for extracted notice rows. Absence in the source is not a parser error."""

from __future__ import annotations

import re

from bond_offer_notices.textutil import ISIN_RE, norm

_MANUAL = "REQUIRES_MANUAL_REVIEW"
_FAILED = "EXTRACTION_FAILED"
_ABSENT = "FIELD_NOT_PRESENT_IN_SOURCE"
_AMBIGUOUS = "AMBIGUOUS_VALUE"


def _add(issue: dict, code: str, detail: str | None = None) -> None:
    flags = issue.setdefault("quality_flags", [])
    if code not in flags:
        flags.append(code)
    if detail:
        notes = issue.setdefault("notes", [])
        if detail not in notes:
            notes.append(detail)


def assess_issue(issue: dict, notice: dict) -> None:
    issue.setdefault("quality_flags", [])
    issue.setdefault("notes", [])
    text = norm(notice.get("_text") or "")
    isin_labeled = "isin" in text
    if issue.get("isin"):
        if not ISIN_RE.fullmatch(issue["isin"]):
            _add(issue, "INVALID_ISIN", "ISIN не проходит формат")
    elif isin_labeled:
        _add(issue, _FAILED, "в тексте есть ISIN, значение не извлечено")
    else:
        _add(issue, _ABSENT, "ISIN отдельным полем в источнике не подписан")

    if not issue.get("event_date"):
        if notice["corporate_action_type"] in {"BUYBACK_AMENDMENT", "ADDRESS_BUYBACK_AMENDMENT"}:
            _add(issue, _ABSENT, "у уточнения нет собственной даты события")
        else:
            _add(issue, _ABSENT, "дата события в источнике не найдена")

    identifier_labeled = "идентификатор" in text
    if issue.get("participant_mc_code"):
        pass
    elif issue.get("mc_code_raw"):
        _add(issue, _FAILED, "идентификатор участника есть, но не нормализуется")
    elif identifier_labeled:
        _add(issue, _FAILED, "в тексте есть идентификатор участника, код не извлечён")
    else:
        _add(issue, _ABSENT, "идентификатор участника в источнике не указан")

    if issue.get("participant_role") == "BUYER" and not issue.get("agent_name"):
        _add(issue, _ABSENT, "агент отдельно не назван, в таблице указан покупатель")
    elif issue.get("participant_role") == "ORDER_ADDRESSEE" and not issue.get("agent_name"):
        _add(issue, _ABSENT, "агент не назван, указан адресат заявки")
    elif not issue.get("agent_name") and "агент" not in text:
        _add(issue, _ABSENT, "наименование агента в источнике не указано")

    if issue.get("settlement_codes") and len(issue["settlement_codes"]) > 1:
        _add(issue, _AMBIGUOUS, "в источнике несколько кодов расчётов: " + ", ".join(issue["settlement_codes"]))
    elif issue.get("settlement_code"):
        pass
    elif "код расчетов" in text or "код расчета" in text:
        _add(issue, _FAILED, "код расчётов упомянут, значение не извлечено")
    else:
        _add(issue, _ABSENT, "код расчётов в источнике не указан")

    if not notice.get("settlement_mode_label_present"):
        _add(issue, _ABSENT, "отдельное поле «режим расчётов» в источнике не указано")

    start, end = issue.get("collection_start_date"), issue.get("collection_end_date")
    if start and end and start > end:
        _add(issue, "DATE_ORDER", "начало сбора позже окончания")
    activation = issue.get("activation_date")
    if start and activation and activation < start:
        _add(issue, "DATE_ORDER", "дата активации раньше начала сбора")
    if issue.get("event_date") and activation and issue["event_date"] != activation:
        _add(issue, _AMBIGUOUS, "дата события и дата активации различаются")

    for label, value in (
        ("activation_time", issue.get("activation_time")),
        ("collection_time_start", issue.get("collection_time_start")),
        ("collection_time_end", issue.get("collection_time_end")),
    ):
        if value and not re.fullmatch(r"\d{2}:\d{2}", value):
            _add(issue, "INVALID_TIME", label)

    if issue["evidence"].get("trading_code_isin_shaped_but_unlabeled"):
        _add(issue, _ABSENT, "торговый код похож на ISIN, но поле ISIN в тексте не подписано")

    action = notice["corporate_action_type"]
    if action in {"BUYBACK_CANCELLED", "ADDRESS_BUYBACK_AMENDMENT", "BUYBACK_AMENDMENT", "NEGOTIATED_DEAL_BUYBACK", "UNCLASSIFIED", "BOND_BUYBACK_UNSPECIFIED_MODE"}:
        _add(issue, _MANUAL, action)
    if _FAILED in issue["quality_flags"] or _AMBIGUOUS in issue["quality_flags"]:
        _add(issue, _MANUAL, "нужна сверка с текстом уведомления")

    issue["parsing_result"] = _result(issue)


def _result(issue: dict) -> str:
    flags = set(issue.get("quality_flags") or [])
    has_security = bool(issue.get("isin") or issue.get("trading_code") or issue.get("registration_number"))
    if not has_security or "INVALID_ISIN" in flags:
        return "error"
    if _FAILED in flags or _AMBIGUOUS in flags or _MANUAL in flags or "DATE_ORDER" in flags:
        return "partial"
    return "success"


def cross_check(notices: list[dict]) -> None:
    by_key: dict[tuple[str, str], list[dict]] = {}
    by_id = {notice["notice_id"]: notice for notice in notices}
    for notice in notices:
        for issue in notice["issues"]:
            if issue.get("isin") and issue.get("event_date") and issue.get("participant_mc_code"):
                by_key.setdefault((issue["isin"], issue["event_date"]), []).append((notice, issue))
            for related in notice.get("related_notice_ids") or []:
                other = by_id.get(related)
                if not other:
                    continue
                for left in other["issues"]:
                    if issue.get("isin") and left.get("isin") and issue["isin"] == left["isin"]:
                        if issue.get("participant_mc_code") and left.get("participant_mc_code") and issue["participant_mc_code"] != left["participant_mc_code"]:
                            detail = (
                                f"ISIN {issue['isin']}: {left['participant_mc_code']} в n{other['notice_id']} "
                                f"и {issue['participant_mc_code']} в n{notice['notice_id']}"
                            )
                            for row in (issue, left):
                                _add(row, "CONTRADICTION_ACROSS_NOTICES", detail)
                                _add(row, _MANUAL, "исправление не перезаписывает исходное уведомление")
                                row["parsing_result"] = _result(row)
    for group in by_key.values():
        codes = {issue["participant_mc_code"] for _, issue in group}
        if len(codes) < 2:
            continue
        detail = "один ISIN и одна дата события, разные идентификаторы участников"
        for _, issue in group:
            _add(issue, "CONTRADICTION_ACROSS_NOTICES", detail)
            _add(issue, _MANUAL, "конфликт идентификаторов")
            issue["parsing_result"] = _result(issue)
