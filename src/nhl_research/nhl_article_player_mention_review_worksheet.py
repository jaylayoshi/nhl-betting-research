"""Build a human-review worksheet from exact NHL article player mentions.

This is a staging aid only. It never assigns a game, establishes participation,
or writes to the append-only player evidence ledger.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

REQUIRED_FIELDS = {
    "captured_at_utc", "article_url", "article_title", "section_heading",
    "source_block_index", "source_record_id", "candidate_category",
    "trigger_phrase", "source_text", "matched_context", "matched_player_name", "matched_player_id",
    "matched_team_abbrev", "matched_position_code", "identity_match_status",
    "review_status", "game_identity_status", "participation_status",
}
REVIEW_FIELDS = (
    "review_priority", "article_url", "article_title", "captured_at_utc",
    "section_heading", "source_block_index", "source_record_id",
    "candidate_category", "trigger_phrase", "source_text", "matched_context",
    "matched_player_name", "matched_player_id", "matched_team_abbrev",
    "matched_position_code", "identity_match_status",
    "review_status", "reviewer_identity_status", "reviewer_game_status",
    "reviewer_claim_support_status", "reviewer_notes",
    "game_id", "game_identity_status", "participation_status",
)
PRIORITY = {
    "INJURY_OR_UNAVAILABLE_TEXT": 1,
    "QUESTIONABLE_OR_DAY_TO_DAY_TEXT": 2,
    "SCRATCH_LIST_TEXT": 3,
    "POTENTIAL_RETURN_TEXT": 4,
    "POTENTIAL_STARTER_TEXT": 5,
}


def build_article_player_mention_review_worksheet(
    input_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    with Path(input_csv).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not REQUIRED_FIELDS.issubset(reader.fieldnames):
            raise ValueError("Player mention CSV is missing required fields")
        source_rows = [
            {key: (value or "").strip() for key, value in row.items()}
            for row in reader
        ]

    output: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for number, row in enumerate(source_rows, start=2):
        if not row["article_url"].startswith("https://"):
            raise ValueError(f"Player mention row {number}: article URL must use HTTPS")
        if not row["source_text"] or not row["matched_player_name"]:
            raise ValueError(f"Player mention row {number}: missing source text or player name")
        if row["identity_match_status"] not in {
            "EXACT_NAME_MATCH", "AMBIGUOUS_CURRENT_ROSTER_MATCH"
        }:
            raise ValueError(f"Player mention row {number}: invalid identity match status")
        if row["review_status"] != "UNREVIEWED":
            raise ValueError(f"Player mention row {number}: expected UNREVIEWED input")
        if row["game_identity_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Player mention row {number}: game identity must remain unestablished")
        if row["participation_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Player mention row {number}: participation must remain unestablished")
        if row["identity_match_status"] == "AMBIGUOUS_CURRENT_ROSTER_MATCH" and not row["matched_player_id"]:
            raise ValueError(f"Player mention row {number}: ambiguous identity must retain its candidate ID")

        # One article block can contain multiple distinct candidate passages or
        # trigger categories mentioning the same player. Preserve those rows.
        # Reject only byte-for-byte equivalent source/player candidate records.
        key = (
            row["source_record_id"], row["matched_player_id"],
            row["matched_player_name"], row["candidate_category"],
            row["trigger_phrase"], row["source_text"],
        )
        if key in seen:
            raise ValueError(f"Player mention row {number}: duplicate candidate record")
        seen.add(key)
        output.append({
            "review_priority": str(PRIORITY.get(row["candidate_category"], 99)),
            **{field: row[field] for field in (
                "article_url", "article_title", "captured_at_utc",
                "section_heading", "source_block_index", "source_record_id",
                "candidate_category", "trigger_phrase", "source_text", "matched_context",
                "matched_player_name", "matched_player_id", "matched_team_abbrev",
                "matched_position_code", "identity_match_status",
            )},
            "review_status": "UNREVIEWED",
            "reviewer_identity_status": "",
            "reviewer_game_status": "",
            "reviewer_claim_support_status": "",
            "reviewer_notes": "",
            "game_id": "",
            "game_identity_status": "NOT_ESTABLISHED",
            "participation_status": "NOT_ESTABLISHED",
        })

    output.sort(key=lambda row: (
        int(row["review_priority"]), row["article_title"],
        row["source_block_index"], row["matched_player_name"],
        row["matched_player_id"],
    ))
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    categories = Counter(row["candidate_category"] for row in source_rows)
    identities = Counter(row["identity_match_status"] for row in source_rows)
    report: dict[str, Any] = {
        "input_rows": len(source_rows),
        "worksheet_rows": len(output),
        "identity_match_status_counts": dict(sorted(identities.items())),
        "candidate_category_counts": dict(sorted(categories.items())),
        "review_status": "UNREVIEWED",
        "game_ids_assigned": 0,
        "participation_claims_created": 0,
        "evidence_ledger_modified": False,
        "status": "ARTICLE_PLAYER_MENTION_REVIEW_WORKSHEET_BUILT" if output else "NO_PLAYER_MENTION_ROWS",
        "betting_status": "NO_BET",
        "limitations": [
            "Name matching is restricted to the sentence containing the trigger phrase; the full source block is retained for provenance.",
            "Exact roster-name matches are identity candidates, not proof the passage concerns a particular scheduled game.",
            "Ambiguous roster identities remain ambiguous and require human review.",
            "The worksheet does not infer injuries, scratches, availability, dressing, participation, or goalie starts.",
            "Game identity and participation remain NOT_ESTABLISHED; game_id and reviewer fields are blank.",
            "This worksheet is not consumed by the evidence approval pipeline and never modifies the append-only evidence ledger.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a review-only worksheet from official NHL article player mentions.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="data/processed/nhl_article_player_mention_review_worksheet.csv")
    parser.add_argument("--report", default="data/processed/nhl_article_player_mention_review_worksheet_report.json")
    args = parser.parse_args()
    report = build_article_player_mention_review_worksheet(args.input, args.output, args.report)
    for field in (
        "input_rows", "worksheet_rows", "identity_match_status_counts",
        "game_ids_assigned", "participation_claims_created",
        "evidence_ledger_modified", "status", "betting_status",
    ):
        print(f"{field}: {report[field]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
