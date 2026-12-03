"""Parse the saved notice fixtures and write a local JSON and CSV sample.

Usage:
  python3 run_poc.py

Network is not used.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bond_offer_notices.html_tables import html_to_text
from bond_offer_notices.parse import parse_notice
from bond_offer_notices.quality import assess_issue, cross_check

LOG = logging.getLogger("bond_offer_poc")
FIXTURES = ROOT / "fixtures" / "notices"
DEFAULT_OUT = ROOT / "output"


def load_fixture(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    table = payload["content"]
    record = dict(zip(table["columns"], table["data"][0]))
    record["source_hash"] = hashlib.sha256((record.get("body") or "").encode("utf-8")).hexdigest()
    return record


def build_notice(record: dict) -> dict:
    notice = parse_notice(
        int(record["id"]),
        str(record.get("title") or ""),
        str(record.get("published_at") or ""),
        str(record.get("body") or ""),
    )
    notice["source_hash"] = record.get("source_hash")
    notice["_text"] = html_to_text(str(record.get("body") or ""))
    for index, issue in enumerate(notice["issues"], start=1):
        issue["notice_id"] = notice["notice_id"]
        issue["source_url"] = notice["source_url"]
        issue["source_published_at"] = notice["source_published_at"]
        issue["source_hash"] = notice["source_hash"]
        issue["title"] = notice["title"]
        issue["template"] = notice["template"]
        issue["corporate_action_type"] = notice["corporate_action_type"]
        issue["document_type"] = "HTML"
        issue["row_in_notice"] = index
        assess_issue(issue, notice)
    return notice


def participant_label(issue: dict) -> str:
    role = issue.get("participant_role") or ""
    name = issue.get("agent_name") or issue.get("buyer_name") or issue.get("participant_name_normalized") or ""
    if role and name:
        return f"{role}: {name}"
    return name


def write_outputs(notices: list[dict], out_dir: Path) -> dict:
    issues = [issue for notice in notices for issue in notice["issues"]]
    counts = Counter(issue["parsing_result"] for issue in issues)
    manual = sum(1 for issue in issues if "REQUIRES_MANUAL_REVIEW" in issue.get("quality_flags", []))
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "notice_count": len(notices),
        "issue_count": len(issues),
        "parsing_result": dict(counts),
        "manual_review": manual,
        "pdf_count": sum(1 for notice in notices if notice.get("has_pdf")),
        "templates": dict(Counter(notice["template"] for notice in notices)),
        "action_types": dict(Counter(notice["corporate_action_type"] for notice in notices)),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "summary": summary,
        "notices": [{key: value for key, value in notice.items() if key != "_text"} for notice in notices],
    }
    (out_dir / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    fieldnames = [
        "source_url",
        "source_published_at",
        "event_date",
        "issuer_name",
        "isin_list",
        "buyer_or_agent",
        "mc_code",
        "settlement_code",
        "currency",
        "document_type",
        "parsing_result",
        "notes",
        "notice_id",
        "corporate_action_type",
        "trading_code",
        "security_name",
        "participant_role",
        "mc_code_raw",
        "settlement_code_raw",
        "template",
        "quality_flags",
    ]
    csv_path = out_dir / "sample-dataset.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for issue in issues:
            notes = list(issue.get("notes") or [])
            if issue.get("additional_conditions"):
                notes.append("доп. условия: " + re_space(issue["additional_conditions"])[:180])
            writer.writerow(
                {
                    "source_url": issue["source_url"],
                    "source_published_at": issue["source_published_at"],
                    "event_date": issue.get("event_date") or "",
                    "issuer_name": issue.get("issuer_name") or "",
                    "isin_list": issue.get("isin") or "",
                    "buyer_or_agent": participant_label(issue),
                    "mc_code": issue.get("participant_mc_code") or "",
                    "settlement_code": issue.get("settlement_code") or "",
                    "currency": issue.get("settlement_currency") or "",
                    "document_type": "HTML",
                    "parsing_result": issue["parsing_result"],
                    "notes": "; ".join(notes),
                    "notice_id": issue["notice_id"],
                    "corporate_action_type": issue["corporate_action_type"],
                    "trading_code": issue.get("trading_code") or "",
                    "security_name": issue.get("security_name") or "",
                    "participant_role": issue.get("participant_role") or "",
                    "mc_code_raw": issue.get("mc_code_raw") or "",
                    "settlement_code_raw": issue.get("settlement_code_raw") or "",
                    "template": issue.get("template") or "",
                    "quality_flags": "|".join(issue.get("quality_flags") or []),
                }
            )
    return summary


def re_space(value: str) -> str:
    return " ".join(value.split())


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse local MOEX buyback notice fixtures")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    paths = sorted(args.fixtures.glob("*.json"), key=lambda path: int(path.stem))
    if not paths:
        LOG.error("no fixtures in %s", args.fixtures)
        return 1
    notices = []
    for path in paths:
        try:
            notices.append(build_notice(load_fixture(path)))
        except Exception as exc:  # noqa: BLE001 — one bad fixture must not abort the sample
            LOG.error("fixture %s failed: %s", path.name, exc)
    cross_check(notices)
    summary = write_outputs(notices, args.out)
    LOG.info(
        "notices=%s issues=%s results=%s manual=%s",
        summary["notice_count"],
        summary["issue_count"],
        summary["parsing_result"],
        summary["manual_review"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
