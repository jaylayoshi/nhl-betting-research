"""Audit human decisions on NHL article-player review worksheets.

This is a quality-control report only. Article review never establishes game
identity or participation and never writes to the permanent evidence ledger.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from nhl_research.nhl_article_player_mention_review_worksheet import REVIEW_FIELDS

AUDIT_FIELDS = (*REVIEW_FIELDS, "audit_disposition", "audit_reason")
REVIEW_STATUSES = {"UNREVIEWED", "REVIEWED", "REJECTED"}
CHECK_VALUES = {"YES", "NO", "UNCLEAR"}
ARTICLE_TEMPORAL_VALUES = {"CURRENT_CONTEXT", "HISTORICAL_CONTEXT", "UNCLEAR"}


def audit_article_player_reviews(
    input_csv: str | Path, output_csv: str | Path, report_json: str | Path
) -> dict[str, Any]:
    with Path(input_csv).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != REVIEW_FIELDS:
            raise ValueError("Article review worksheet schema/column order is invalid.")
        rows = [{key: (value or "").strip() for key, value in row.items()} for row in reader]

    audited: list[dict[str, str]] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    dispositions: Counter[str] = Counter()
    for number, row in enumerate(rows, start=2):
        key = tuple(row[field] for field in (
            "source_record_id", "matched_player_id", "matched_player_name",
            "candidate_category", "trigger_phrase", "source_text",
        ))
        if not all(key) or key in seen:
            raise ValueError(f"Worksheet row {number}: missing or duplicate mention identity.")
        seen.add(key)

        if row["review_status"] not in REVIEW_STATUSES:
            raise ValueError(f"Worksheet row {number}: invalid review_status.")
        if row["game_id"]:
            raise ValueError(f"Worksheet row {number}: article review cannot assign game_id.")
        if row["game_identity_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Worksheet row {number}: article review cannot establish game identity.")
        if row["participation_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Worksheet row {number}: article review cannot establish participation.")
        if row["schedule_context_review_status"] not in {"", "UNREVIEWED"}:
            raise ValueError(f"Worksheet row {number}: schedule hint must remain unreviewed.")
        if row["identity_match_status"] not in {"EXACT_NAME_MATCH", "AMBIGUOUS_CURRENT_ROSTER_MATCH"}:
            raise ValueError(f"Worksheet row {number}: invalid identity match status.")

        checks = [
            row["reviewer_identity_status"],
            row["reviewer_game_status"],
            row["reviewer_claim_support_status"],
        ]
        temporal_context = row["reviewer_article_temporal_context"]
        if temporal_context not in {"", *ARTICLE_TEMPORAL_VALUES}:
            raise ValueError(f"Worksheet row {number}: invalid reviewer article temporal context.")
        if any(value not in {"", *CHECK_VALUES} for value in checks):
            raise ValueError(f"Worksheet row {number}: invalid reviewer checklist value.")

        if row["review_status"] == "UNREVIEWED":
            if any(checks) or temporal_context or row["reviewer_notes"]:
                raise ValueError(f"Worksheet row {number}: unreviewed row contains reviewer decisions.")
            disposition = "PENDING_HUMAN_REVIEW"
            reason = "No reviewer decision recorded."
        elif row["review_status"] == "REJECTED":
            if not row["reviewer_notes"] or not all(checks) or not temporal_context:
                raise ValueError(f"Worksheet row {number}: rejected row requires all checklist values, temporal context, and notes.")
            disposition = "REJECTED_BY_REVIEWER"
            reason = "Reviewer rejected the article mention; no evidence promotion is permitted."
        else:
            if not all(checks) or not temporal_context or not row["reviewer_notes"]:
                raise ValueError(f"Worksheet row {number}: reviewed row requires all checklist values, temporal context, and reviewer notes.")
            if row["identity_match_status"] == "AMBIGUOUS_CURRENT_ROSTER_MATCH" and row["reviewer_identity_status"] == "YES":
                disposition = "HELD_AMBIGUOUS_IDENTITY"
                reason = "Ambiguous roster identity cannot be resolved in this worksheet."
            elif any(value != "YES" for value in checks):
                disposition = "HELD_REVIEW_CHECK_NOT_PASSED"
                reason = "One or more reviewer checks are NO or UNCLEAR."
            elif temporal_context == "HISTORICAL_CONTEXT":
                disposition = "REVIEWED_HISTORICAL_CONTEXT_NOT_CURRENT"
                reason = "Reviewer classified the passage as historical context; it is not a current-status source."
            elif temporal_context == "UNCLEAR":
                disposition = "HELD_TEMPORAL_CONTEXT_UNCLEAR"
                reason = "Reviewer could not establish whether the passage is current or historical."
            else:
                disposition = "REVIEWED_SOURCE_CONTEXT_ONLY_NOT_PROMOTABLE"
                reason = "Article review is complete, but article text and schedule hints do not establish game participation."

        audited.append({**row, "audit_disposition": disposition, "audit_reason": reason})
        dispositions[disposition] += 1

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=AUDIT_FIELDS)
        writer.writeheader()
        writer.writerows(audited)

    report: dict[str, Any] = {
        "input_rows": len(rows),
        "audited_rows": len(audited),
        "disposition_counts": dict(sorted(dispositions.items())),
        "game_ids_assigned": 0,
        "game_identity_claims_created": 0,
        "participation_claims_created": 0,
        "evidence_ledger_modified": False,
        "status": "ARTICLE_REVIEW_AUDIT_COMPLETE" if rows else "NO_ARTICLE_REVIEW_ROWS",
        "betting_status": "NO_BET",
        "limitations": [
            "Reviewer checklist values are human attestations and are not independently authenticated.",
            "Article review and team schedule context do not establish a specific game, dressing, participation, availability, injury status, or goalie start.",
            "Ambiguous player identity remains held; this worksheet has no authority to resolve roster identity.",
            "Even a fully reviewed row is source-context-only and is not eligible for automatic evidence promotion.",
            "This audit writes a separate report and CSV only; the permanent append-only evidence ledger is never modified.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit human review decisions on article-player mentions.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="data/processed/nhl_article_player_review_audit.csv")
    parser.add_argument("--report", default="data/processed/nhl_article_player_review_audit_report.json")
    args = parser.parse_args()
    report = audit_article_player_reviews(args.input, args.output, args.report)
    for key in ("input_rows", "audited_rows", "disposition_counts", "game_ids_assigned",
                "participation_claims_created", "evidence_ledger_modified", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
