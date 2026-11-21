"""Create a non-authoritative worksheet for manual game-day evidence review.

The worksheet pre-fills schedule identity only. It never creates player claims,
copies rosterSpots IDs, or becomes input to the approved evidence pipeline.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

QUEUE_FIELDS = {
    "queue_rank", "queue_priority", "review_action", "row_type", "game_id",
    "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
}
SOURCE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "source_published_at_utc", "source_type",
    "source_claim", "source_evidence_type", "source_publisher",
    "source_review_status", "reviewed_at_utc", "review_player_identity",
    "review_team_identity", "review_claim_support", "source_evidence_excerpt",
    "source_evidence_locator", "source_url", "source_record_id",
)
WORKSHEET_FIELDS = (
    "queue_rank", "queue_priority", "review_action", "worksheet_status",
    *SOURCE_FIELDS,
)


def _read(path: str | Path, required: set[str], label: str) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError(f"{label} CSV is missing required fields")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def _utc(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label} must explicitly use UTC")
    return parsed.astimezone(timezone.utc)


def build_player_evidence_update_worksheet(
    schedule_csv: str | Path,
    queue_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 0:
        raise ValueError("now_utc must be timezone-aware UTC")
    now = now.astimezone(timezone.utc)

    schedule_rows = _read(
        schedule_csv,
        {"game_id", "game_date", "event_start_utc", "game_state", "schedule_state",
         "home_team_abbrev", "away_team_abbrev"},
        "Schedule",
    )
    schedule: dict[str, dict[str, str]] = {}
    for number, row in enumerate(schedule_rows, start=2):
        gid = row["game_id"]
        if not gid or gid in schedule:
            raise ValueError(f"Schedule row {number}: missing or duplicate game_id")
        event = _utc(row["event_start_utc"], f"schedule row {number} event_start_utc")
        if row["home_team_abbrev"] == row["away_team_abbrev"] or not row["home_team_abbrev"] or not row["away_team_abbrev"]:
            raise ValueError(f"Schedule row {number}: invalid home/away team identity")
        schedule[gid] = row

    queue_rows = _read(queue_csv, QUEUE_FIELDS, "Game-day review queue")
    actionable = {"REVIEW_NOW", "REVIEW_BEFORE_GAME", "CHECK_SOURCE_COVERAGE"}
    output: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for number, row in enumerate(queue_rows, start=2):
        if row["row_type"] != "TEAM" or row["queue_priority"] not in actionable:
            continue
        gid, team, opponent = row["game_id"], row["team_abbrev"], row["opponent_abbrev"]
        if gid not in schedule:
            raise ValueError(f"Queue row {number}: game is absent from schedule")
        game = schedule[gid]
        event = _utc(game["event_start_utc"], f"schedule game {gid} event_start_utc")
        if game["game_state"].upper() != "FUT" or game["schedule_state"].upper() != "OK" or event <= now:
            raise ValueError(f"Queue row {number}: only future scheduled games may enter worksheet")
        pair = {game["home_team_abbrev"], game["away_team_abbrev"]}
        if team not in pair or opponent not in pair or team == opponent:
            raise ValueError(f"Queue row {number}: team identity does not match schedule")
        if row["game_date"] != game["game_date"] or row["event_start_utc"] != game["event_start_utc"]:
            raise ValueError(f"Queue row {number}: game date/event identity mismatch")
        key = (gid, team)
        if key in seen:
            raise ValueError(f"Queue row {number}: duplicate game/team worksheet row")
        seen.add(key)

        source = {field: "" for field in SOURCE_FIELDS}
        source.update({
            "event_start_utc": game["event_start_utc"],
            "game_id": gid,
            "game_date": game["game_date"],
            "team_abbrev": team,
            "opponent_abbrev": opponent,
        })
        output.append({
            "queue_rank": row["queue_rank"],
            "queue_priority": row["queue_priority"],
            "review_action": row["review_action"],
            "worksheet_status": "FILL_ONLY_AFTER_REVIEWING_AN_OFFICIAL_SOURCE",
            **source,
        })

    output.sort(key=lambda row: (int(row["queue_rank"]), row["game_id"], row["team_abbrev"]))
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=WORKSHEET_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    report: dict[str, Any] = {
        "actionable_team_rows": len(output),
        "worksheet_rows": len(output),
        "player_identity_fields_prefilled": 0,
        "participation_claims_created": 0,
        "roster_listing_ids_copied": 0,
        "status": "WORKSHEET_READY" if output else "NO_ACTIONABLE_REVIEW_ROWS",
        "betting_status": "NO_BET",
        "limitations": [
            "This worksheet is a convenience template only and is never consumed by the evidence approval pipeline.",
            "Only game/date/event/team identity is copied from the schedule and review queue; player identity and all source/reviewer claims remain blank.",
            "Do not copy player IDs or names from rosterSpots as proof of participation.",
            "Complete a row only after independently reviewing an appropriate source. Use a new unique source_record_id and a later observed_at_utc when adding a new observation.",
            "Copy completed evidence fields into a new row in data/market/pregame_player_slate.csv; never edit or delete an earlier ledger row.",
            "The separate append-only and source-evidence audits remain mandatory. The system remains NO_BET.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a blank human-review worksheet for game-day player evidence.")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--queue", required=True)
    parser.add_argument("--output", default="data/processed/game_day_evidence_update_worksheet.csv")
    parser.add_argument("--report", default="data/processed/game_day_evidence_update_worksheet_report.json")
    args = parser.parse_args()
    report = build_player_evidence_update_worksheet(
        args.schedule, args.queue, args.output, args.report
    )
    print("Game-day player evidence update worksheet complete.")
    for field in ("actionable_team_rows", "worksheet_rows", "player_identity_fields_prefilled",
                  "participation_claims_created", "roster_listing_ids_copied", "status", "betting_status"):
        print(f"{field}: {report[field]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
