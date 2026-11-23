"""Build a human-review worksheet from exact NHL article player mentions.

Schedule context is joined as a non-binding team-level hint only. This staging
aid never assigns a game, establishes participation, or writes to the evidence ledger.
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
CONTEXT_FIELDS = {
    "captured_at_utc", "article_url", "source_record_id", "candidate_category",
    "trigger_phrase", "source_text", "matched_player_name", "matched_player_id",
    "matched_team_abbrev", "identity_match_status", "review_status",
    "game_identity_status", "participation_status", "schedule_context_status",
    "candidate_team_game_count", "candidate_team_game_ids",
    "nearest_candidate_team_game_start_utc", "schedule_observed_at_utc",
    "schedule_context_review_status",
}
SCHEDULE_REVIEW_FIELDS = (
    "schedule_context_status", "candidate_team_game_count",
    "candidate_team_game_ids", "nearest_candidate_team_game_start_utc",
    "schedule_observed_at_utc", "schedule_context_review_status",
)
REVIEW_FIELDS = (
    "review_priority", "article_url", "article_title", "captured_at_utc",
    "section_heading", "source_block_index", "source_record_id",
    "candidate_category", "trigger_phrase", "source_text", "matched_context",
    "matched_player_name", "matched_player_id", "matched_team_abbrev",
    "matched_position_code", "identity_match_status", *SCHEDULE_REVIEW_FIELDS,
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
CONTEXT_STATUSES = {
    "TEAM_HAS_UPCOMING_SCHEDULED_GAME",
    "NO_UPCOMING_TEAM_GAME_IN_SCHEDULE",
    "NO_TEAM_IDENTITY_FOR_CONTEXT",
}
CONTEXT_KEY_FIELDS = (
    "captured_at_utc", "article_url", "source_record_id",
    "candidate_category", "trigger_phrase", "source_text",
    "matched_player_name", "matched_player_id",
)


def _read_csv(path: str | Path, required: set[str], label: str) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError(f"{label} CSV is missing required fields")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def _context_key(row: dict[str, str]) -> tuple[str, ...]:
    return tuple(row[field] for field in CONTEXT_KEY_FIELDS)


def _load_schedule_context(path: str | Path, source_rows: list[dict[str, str]]) -> dict[tuple[str, ...], dict[str, str]]:
    context_rows = _read_csv(path, CONTEXT_FIELDS, "Schedule context")
    context_by_key: dict[tuple[str, ...], dict[str, str]] = {}
    for number, row in enumerate(context_rows, start=2):
        key = _context_key(row)
        if key in context_by_key:
            raise ValueError(f"Schedule context row {number}: duplicate mention identity")
        if row["review_status"] != "UNREVIEWED" or row["schedule_context_review_status"] != "UNREVIEWED":
            raise ValueError(f"Schedule context row {number}: context must remain UNREVIEWED")
        if row["game_identity_status"] != "NOT_ESTABLISHED" or row["participation_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Schedule context row {number}: game and participation must remain NOT_ESTABLISHED")
        status = row["schedule_context_status"]
        if status not in CONTEXT_STATUSES:
            raise ValueError(f"Schedule context row {number}: invalid context status")
        raw_ids = row["candidate_team_game_ids"]
        ids = raw_ids.split(";") if raw_ids else []
        if any(not value.isdigit() or int(value) <= 0 for value in ids) or len(ids) != len(set(ids)):
            raise ValueError(f"Schedule context row {number}: invalid candidate game IDs")
        try:
            count = int(row["candidate_team_game_count"])
        except ValueError as exc:
            raise ValueError(f"Schedule context row {number}: invalid candidate game count") from exc
        if count < 0 or count != len(ids):
            raise ValueError(f"Schedule context row {number}: candidate game count does not match IDs")
        if status == "TEAM_HAS_UPCOMING_SCHEDULED_GAME":
            if count < 1 or not row["nearest_candidate_team_game_start_utc"]:
                raise ValueError(f"Schedule context row {number}: upcoming-game hint is incomplete")
        elif count != 0 or row["nearest_candidate_team_game_start_utc"]:
            raise ValueError(f"Schedule context row {number}: no-game context must have no candidate IDs")
        if not row["schedule_observed_at_utc"]:
            raise ValueError(f"Schedule context row {number}: missing schedule observation timestamp")
        context_by_key[key] = row

    source_keys = [_context_key(row) for row in source_rows]
    if len(source_keys) != len(set(source_keys)):
        raise ValueError("Player mention input contains duplicate context join identities")
    missing = set(source_keys) - set(context_by_key)
    extra = set(context_by_key) - set(source_keys)
    if missing or extra:
        raise ValueError(
            f"Schedule context must match mention input exactly (missing={len(missing)}, extra={len(extra)})"
        )
    return context_by_key


def build_article_player_mention_review_worksheet(
    input_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    schedule_context_csv: str | Path | None = None,
) -> dict[str, Any]:
    source_rows = _read_csv(input_csv, REQUIRED_FIELDS, "Player mention")
    context_by_key = (
        _load_schedule_context(schedule_context_csv, source_rows)
        if schedule_context_csv is not None else {}
    )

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

        key = (
            row["source_record_id"], row["matched_player_id"],
            row["matched_player_name"], row["candidate_category"],
            row["trigger_phrase"], row["source_text"],
        )
        if key in seen:
            raise ValueError(f"Player mention row {number}: duplicate candidate record")
        seen.add(key)
        context = context_by_key.get(_context_key(row), {})
        output.append({
            "review_priority": str(PRIORITY.get(row["candidate_category"], 99)),
            **{field: row[field] for field in (
                "article_url", "article_title", "captured_at_utc",
                "section_heading", "source_block_index", "source_record_id",
                "candidate_category", "trigger_phrase", "source_text", "matched_context",
                "matched_player_name", "matched_player_id", "matched_team_abbrev",
                "matched_position_code", "identity_match_status",
            )},
            **{field: context.get(field, "") for field in SCHEDULE_REVIEW_FIELDS},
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
    context_statuses = Counter(row["schedule_context_status"] for row in output if row["schedule_context_status"])
    report: dict[str, Any] = {
        "input_rows": len(source_rows),
        "worksheet_rows": len(output),
        "schedule_context_rows_joined": len(context_by_key),
        "schedule_context_status_counts": dict(sorted(context_statuses.items())),
        "identity_match_status_counts": dict(sorted(identities.items())),
        "candidate_category_counts": dict(sorted(categories.items())),
        "review_status": "UNREVIEWED",
        "game_ids_assigned": 0,
        "candidate_game_ids_displayed_as_context_only": sum(
            bool(row["candidate_team_game_ids"]) for row in output
        ),
        "participation_claims_created": 0,
        "evidence_ledger_modified": False,
        "status": "ARTICLE_PLAYER_MENTION_REVIEW_WORKSHEET_BUILT" if output else "NO_PLAYER_MENTION_ROWS",
        "betting_status": "NO_BET",
        "limitations": [
            "Name matching is restricted to the sentence containing the trigger phrase; the full source block is retained for provenance.",
            "Exact roster-name matches are identity candidates, not proof the passage concerns a particular scheduled game.",
            "Schedule context is joined by exact mention identity and is a team-level review hint only; candidate game IDs are never assigned to the article or player.",
            "Schedule observation time is not article publication time and does not establish when the underlying claim was made.",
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
    parser.add_argument("--schedule-context", help="Optional team-level schedule-context CSV; never a game assignment.")
    parser.add_argument("--output", default="data/processed/nhl_article_player_mention_review_worksheet.csv")
    parser.add_argument("--report", default="data/processed/nhl_article_player_mention_review_worksheet_report.json")
    args = parser.parse_args()
    report = build_article_player_mention_review_worksheet(
        args.input, args.output, args.report, args.schedule_context
    )
    for field in (
        "input_rows", "worksheet_rows", "schedule_context_rows_joined",
        "schedule_context_status_counts", "identity_match_status_counts",
        "game_ids_assigned", "participation_claims_created",
        "evidence_ledger_modified", "status", "betting_status",
    ):
        print(f"{field}: {report[field]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
