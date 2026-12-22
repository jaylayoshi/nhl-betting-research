"""Build a human-review worksheet from exact NHL article player mentions.

Schedule context is joined as a non-binding team-level hint only. This staging
aid never assigns a game, establishes participation, or writes to the evidence ledger.
"""
from __future__ import annotations

import argparse
import csv
import json
import hashlib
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
PUBLICATION_FIELDS = {
    "article_url", "published_at_utc", "publication_metadata_source",
    "publication_time_status", "publication_age_minutes",
    "publication_age_bucket", "review_status", "claim_currentness_status",
}
PUBLICATION_REVIEW_FIELDS = (
    "published_at_utc", "publication_metadata_source",
    "publication_time_status", "publication_age_minutes",
    "publication_age_bucket", "publication_review_status",
    "claim_currentness_status",
)
DUPLICATE_SOURCE_REVIEW_FIELDS = (
    "duplicate_group_id", "duplicate_status", "review_status",
    "article_title", "section_heading", "candidate_category", "trigger_phrase",
    "source_text", "article_urls", "source_record_ids", "matched_player_names",
    "matched_player_ids", "matched_player_identity_details", "identity_match_statuses",
    "mention_count", "distinct_article_url_count",
)

GROUPED_REVIEW_FIELDS = (
    "review_queue_rank", "review_queue_reason", "review_group_id",
    "article_url", "article_title", "captured_at_utc", "section_heading",
    "source_record_id", "candidate_category", "trigger_phrase", "source_text",
    "matched_player_names", "matched_player_ids", "matched_player_identity_details", "identity_match_statuses",
    "mention_count", "players_with_upcoming_team_games",
    "schedule_context_player_summaries", *PUBLICATION_REVIEW_FIELDS[:-2],
)

PUBLICATION_BUCKET_PRIORITY = {
    "AGE_UNDER_24_HOURS": 0,
    "AGE_1_TO_7_DAYS": 1,
    "AGE_OVER_7_DAYS": 2,
    "PUBLICATION_TIME_UNKNOWN": 3,
    "PUBLICATION_TIME_INVALID": 4,
    "PUBLICATION_TIMESTAMP_AFTER_CAPTURE_INVALID": 4,
}
REVIEW_FIELDS = (
    "review_priority", "article_url", "article_title", "captured_at_utc",
    "section_heading", "source_block_index", "source_record_id",
    "candidate_category", "trigger_phrase", "source_text", "matched_context",
    "matched_player_name", "matched_player_id", "matched_team_abbrev",
    "matched_position_code", "identity_match_status", *SCHEDULE_REVIEW_FIELDS,
    *PUBLICATION_REVIEW_FIELDS, "review_status", "reviewer_identity_status", "reviewer_game_status",
    "reviewer_claim_support_status", "reviewer_article_temporal_context", "reviewer_notes",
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




def _load_publication_metadata(path: str | Path, source_rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    rows = _read_csv(path, PUBLICATION_FIELDS, "Publication audit")
    by_url: dict[str, dict[str, str]] = {}
    for number, row in enumerate(rows, start=2):
        url = row["article_url"]
        if not url.startswith("https://"):
            raise ValueError(f"Publication audit row {number}: article URL must use HTTPS")
        if url in by_url:
            raise ValueError(f"Publication audit row {number}: duplicate article URL")
        if row["review_status"] != "UNREVIEWED" or row["claim_currentness_status"] != "NOT_ASSESSED":
            raise ValueError(f"Publication audit row {number}: publication data must remain unreviewed")
        if row["publication_time_status"] not in {
            "VERIFIED_OFFICIAL_PAGE_METADATA", "PUBLICATION_TIME_UNKNOWN", "PUBLICATION_TIME_INVALID"
        }:
            raise ValueError(f"Publication audit row {number}: invalid publication status")
        if row["publication_age_bucket"] not in PUBLICATION_BUCKET_PRIORITY:
            raise ValueError(f"Publication audit row {number}: invalid publication age bucket")
        status = row["publication_time_status"]
        bucket = row["publication_age_bucket"]
        age_raw = row["publication_age_minutes"]
        if status == "VERIFIED_OFFICIAL_PAGE_METADATA" and not row["publication_metadata_source"]:
            raise ValueError(f"Publication audit row {number}: verified publication time is missing its metadata source")
        if age_raw:
            try:
                age = float(age_raw)
            except ValueError as exc:
                raise ValueError(f"Publication audit row {number}: invalid publication age") from exc
            if age < 0:
                raise ValueError(f"Publication audit row {number}: negative publication age")
            if status != "VERIFIED_OFFICIAL_PAGE_METADATA":
                raise ValueError(f"Publication audit row {number}: unverified publication time cannot have an age")
            compatible_buckets = set()
            # The audit rounds ages to two decimals. Allow a 0.01-minute
            # overlap at day boundaries so rounding cannot reject valid rows.
            if age < 24 * 60 + 0.01:
                compatible_buckets.add("AGE_UNDER_24_HOURS")
            if 24 * 60 - 0.01 <= age < 7 * 24 * 60 + 0.01:
                compatible_buckets.add("AGE_1_TO_7_DAYS")
            if age >= 7 * 24 * 60 - 0.01:
                compatible_buckets.add("AGE_OVER_7_DAYS")
            if bucket not in compatible_buckets:
                raise ValueError(f"Publication audit row {number}: publication age does not match its age bucket")
        elif bucket not in {
            "PUBLICATION_TIME_UNKNOWN",
            "PUBLICATION_TIME_INVALID",
            "PUBLICATION_TIMESTAMP_AFTER_CAPTURE_INVALID",
        }:
            raise ValueError(f"Publication audit row {number}: missing publication age for an age bucket")
        if status == "PUBLICATION_TIME_INVALID" and bucket != "PUBLICATION_TIME_INVALID":
            raise ValueError(f"Publication audit row {number}: invalid publication time has an inconsistent age bucket")
        if status == "PUBLICATION_TIME_UNKNOWN" and bucket not in {
            "PUBLICATION_TIME_UNKNOWN", "PUBLICATION_TIME_INVALID"
        }:
            raise ValueError(f"Publication audit row {number}: unknown publication time has an inconsistent age bucket")
        by_url[url] = row
    source_urls = {row["article_url"] for row in source_rows}
    missing = source_urls - set(by_url)
    if missing:
        raise ValueError(
            f"Publication audit is missing mention article URLs (missing={len(missing)})"
        )
    return by_url


def _build_grouped_review_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    groups: dict[tuple[str, ...], list[dict[str, str]]] = {}
    key_fields = ("article_url", "source_record_id", "candidate_category", "trigger_phrase", "source_text")
    for row in rows:
        key = tuple(row[field] for field in key_fields)
        groups.setdefault(key, []).append(row)

    grouped: list[dict[str, str]] = []
    shared_fields = (
        "article_url", "article_title", "captured_at_utc", "section_heading",
        "source_record_id", "candidate_category", "trigger_phrase", "source_text",
        *PUBLICATION_REVIEW_FIELDS[:-2],
    )
    for key, members in groups.items():
        first = members[0]
        for field in shared_fields:
            if any(member[field] != first[field] for member in members[1:]):
                raise ValueError(f"Grouped review source has inconsistent shared field: {field}")
        names = sorted({row["matched_player_name"] for row in members if row["matched_player_name"]})
        player_ids = sorted({row["matched_player_id"] for row in members if row["matched_player_id"]})
        identity_statuses = sorted({row["identity_match_status"] for row in members})
        identity_details = sorted({
            f'{row["matched_player_name"]} [ID: {row["matched_player_id"] or "UNAVAILABLE"}] ({row["identity_match_status"]})'
            for row in members
        })
        upcoming_players = sorted({
            row["matched_player_name"] for row in members
            if row["schedule_context_status"] == "TEAM_HAS_UPCOMING_SCHEDULED_GAME"
        })
        schedule_summaries = sorted({
            (
                f'{row["matched_player_name"]}: {row["schedule_context_status"]}'
                + (f' (candidate team game IDs: {row["candidate_team_game_ids"]})'
                   if row["candidate_team_game_ids"] else "")
            )
            for row in members if row["schedule_context_status"]
        })
        grouped.append({
            "review_queue_rank": "",
            "review_queue_reason": "",
            "review_group_id": f"{key[0]}::{key[1]}",
            **{field: first[field] for field in shared_fields},
            "matched_player_names": "; ".join(names),
            "matched_player_ids": "; ".join(player_ids),
            "matched_player_identity_details": " | ".join(identity_details),
            "identity_match_statuses": "; ".join(identity_statuses),
            "mention_count": str(len(members)),
            "players_with_upcoming_team_games": "; ".join(upcoming_players),
            "schedule_context_player_summaries": " | ".join(schedule_summaries),
        })

    grouped.sort(key=lambda row: (
        0 if row["players_with_upcoming_team_games"] else 1,
        PUBLICATION_BUCKET_PRIORITY.get(row["publication_age_bucket"], 5),
        float(row["publication_age_minutes"]) if row["publication_age_minutes"] else float("inf"),
        int(PRIORITY.get(row["candidate_category"], 99)), row["article_title"],
        row["source_record_id"],
    ))
    for rank, row in enumerate(grouped, start=1):
        row["review_queue_rank"] = str(rank)
        reasons = []
        if row["players_with_upcoming_team_games"]:
            reasons.append("AT_LEAST_ONE_PLAYER_TEAM_HAS_UPCOMING_SCHEDULED_GAME")
        else:
            reasons.append("NO_UPCOMING_TEAM_GAME_HINT")
        bucket = row["publication_age_bucket"]
        if bucket == "AGE_UNDER_24_HOURS":
            reasons.append("VERIFIED_PUBLICATION_UNDER_24_HOURS")
        elif bucket == "AGE_1_TO_7_DAYS":
            reasons.append("VERIFIED_PUBLICATION_1_TO_7_DAYS")
        elif bucket == "AGE_OVER_7_DAYS":
            reasons.append("VERIFIED_PUBLICATION_OVER_7_DAYS")
        else:
            reasons.append("PUBLICATION_AGE_UNKNOWN_OR_INVALID")
        reasons.append(f'CANDIDATE_CATEGORY_PRIORITY_{PRIORITY.get(row["candidate_category"], 99)}')
        row["review_queue_reason"] = "; ".join(reasons)
    return grouped

def _build_duplicate_source_review_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Flag exact repeated source passages found under multiple article URLs."""
    key_fields = ("article_title", "section_heading", "candidate_category", "trigger_phrase", "source_text")
    groups: dict[tuple[str, ...], list[dict[str, str]]] = {}
    for row in rows:
        key = tuple(row[field] for field in key_fields)
        groups.setdefault(key, []).append(row)

    output: list[dict[str, str]] = []
    for key, members in groups.items():
        urls = sorted({row["article_url"] for row in members})
        if len(urls) < 2:
            continue
        record_ids = sorted({row["source_record_id"] for row in members})
        names = sorted({row["matched_player_name"] for row in members if row["matched_player_name"]})
        player_ids = sorted({row["matched_player_id"] for row in members if row["matched_player_id"]})
        identity_statuses = sorted({row["identity_match_status"] for row in members})
        identity_details = sorted({
            f'{row["matched_player_name"]} [ID: {row["matched_player_id"] or "UNAVAILABLE"}] ({row["identity_match_status"]})'
            for row in members
        })
        digest = hashlib.sha256("\x1f".join(key).encode("utf-8")).hexdigest()[:16]
        output.append({
            "duplicate_group_id": f"passage-{digest}",
            "duplicate_status": "POTENTIAL_DUPLICATE_SOURCE_PASSAGE",
            "review_status": "UNREVIEWED",
            "article_title": key[0],
            "section_heading": key[1],
            "candidate_category": key[2],
            "trigger_phrase": key[3],
            "source_text": key[4],
            "article_urls": "; ".join(urls),
            "source_record_ids": "; ".join(record_ids),
            "matched_player_names": "; ".join(names),
            "matched_player_ids": "; ".join(player_ids),
            "matched_player_identity_details": " | ".join(identity_details),
            "identity_match_statuses": "; ".join(identity_statuses),
            "mention_count": str(len(members)),
            "distinct_article_url_count": str(len(urls)),
        })
    output.sort(key=lambda row: (-int(row["distinct_article_url_count"]), row["article_title"], row["duplicate_group_id"]))
    return output


def build_article_player_mention_review_worksheet(
    input_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    schedule_context_csv: str | Path | None = None,
    publication_audit_csv: str | Path | None = None,
    grouped_output_csv: str | Path | None = None,
    duplicate_source_output_csv: str | Path | None = None,
) -> dict[str, Any]:
    source_rows = _read_csv(input_csv, REQUIRED_FIELDS, "Player mention")
    publication_by_url = (
        _load_publication_metadata(publication_audit_csv, source_rows)
        if publication_audit_csv is not None else {}
    )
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
        publication = publication_by_url.get(row["article_url"], {})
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
            **{field: publication.get(field, "") for field in (
                "published_at_utc", "publication_metadata_source",
                "publication_time_status", "publication_age_minutes",
                "publication_age_bucket",
            )},
            "publication_review_status": publication.get("review_status", ""),
            "claim_currentness_status": publication.get("claim_currentness_status", ""),
            "review_status": "UNREVIEWED",
            "reviewer_identity_status": "",
            "reviewer_game_status": "",
            "reviewer_claim_support_status": "",
            "reviewer_article_temporal_context": "",
            "reviewer_notes": "",
            "game_id": "",
            "game_identity_status": "NOT_ESTABLISHED",
            "participation_status": "NOT_ESTABLISHED",
        })

    output.sort(key=lambda row: (
        0 if row["schedule_context_status"] == "TEAM_HAS_UPCOMING_SCHEDULED_GAME" else 1,
        PUBLICATION_BUCKET_PRIORITY.get(row["publication_age_bucket"], 5),
        float(row["publication_age_minutes"]) if row["publication_age_minutes"] else float("inf"),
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

    grouped_rows = _build_grouped_review_rows(output)
    duplicate_source_rows = _build_duplicate_source_review_rows(output)
    if grouped_output_csv is not None:
        grouped_target = Path(grouped_output_csv)
        grouped_target.parent.mkdir(parents=True, exist_ok=True)
        with grouped_target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=GROUPED_REVIEW_FIELDS)
            writer.writeheader()
            writer.writerows(grouped_rows)

    if duplicate_source_output_csv is not None:
        duplicate_target = Path(duplicate_source_output_csv)
        duplicate_target.parent.mkdir(parents=True, exist_ok=True)
        with duplicate_target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=DUPLICATE_SOURCE_REVIEW_FIELDS)
            writer.writeheader()
            writer.writerows(duplicate_source_rows)

    categories = Counter(row["candidate_category"] for row in source_rows)
    identities = Counter(row["identity_match_status"] for row in source_rows)
    context_statuses = Counter(row["schedule_context_status"] for row in output if row["schedule_context_status"])
    publication_statuses = Counter(row["publication_age_bucket"] for row in output if row["publication_age_bucket"])
    report: dict[str, Any] = {
        "input_rows": len(source_rows),
        "worksheet_rows": len(output),
        "grouped_review_rows": len(grouped_rows),
        "mentions_collapsed_in_grouped_queue": len(output) - len(grouped_rows),
        "potential_duplicate_source_passage_groups": len(duplicate_source_rows),
        "potential_duplicate_source_mentions": sum(int(row["mention_count"]) for row in duplicate_source_rows),
        "duplicate_source_records_merged": 0,
        "schedule_context_rows_joined": len(context_by_key),
        "schedule_context_status_counts": dict(sorted(context_statuses.items())),
        "publication_age_bucket_counts": dict(sorted(publication_statuses.items())),
        "publication_audit_articles_joined": len(publication_by_url),
        "publication_metadata_rows_joined": sum(bool(row["publication_time_status"]) for row in output),
        "publication_claim_currentness_established": False,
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
    parser.add_argument("--publication-audit", help="Optional exact-URL publication audit CSV; age is a review-order hint only.")
    parser.add_argument("--grouped-output", help="Optional source-passage queue that groups player mentions sharing the same article block.")
    parser.add_argument("--duplicate-source-output", help="Optional review-only report of exact source passages repeated under multiple article URLs; no records are merged.")
    parser.add_argument("--output", default="data/processed/nhl_article_player_mention_review_worksheet.csv")
    parser.add_argument("--report", default="data/processed/nhl_article_player_mention_review_worksheet_report.json")
    args = parser.parse_args()
    report = build_article_player_mention_review_worksheet(
        args.input, args.output, args.report, args.schedule_context, args.publication_audit, args.grouped_output, args.duplicate_source_output
    )
    for field in (
        "input_rows", "worksheet_rows", "grouped_review_rows", "mentions_collapsed_in_grouped_queue", "potential_duplicate_source_passage_groups", "potential_duplicate_source_mentions", "duplicate_source_records_merged", "schedule_context_rows_joined",
        "schedule_context_status_counts", "publication_age_bucket_counts",
        "publication_audit_articles_joined", "identity_match_status_counts",
        "game_ids_assigned", "participation_claims_created",
        "evidence_ledger_modified", "status", "betting_status",
    ):
        print(f"{field}: {report[field]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
