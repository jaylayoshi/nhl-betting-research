"""Reconcile prospective player observations against the captured NHL schedule.

This is a deterministic identity/timing gate, not a lineup verifier or predictor.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLAYER_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "source_url", "source_record_id",
)
SCHEDULE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_date", "game_id",
    "game_state", "schedule_state", "home_team_abbrev", "away_team_abbrev",
    "source_url", "source_record_id",
)
OUTPUT_EXTRA_FIELDS = (
    "schedule_observed_at_utc", "schedule_match_status",
    "reconciliation_reason", "eligible_sog_candidate",
)


def _parse_utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: {field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _read_csv(path: str | Path, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(required) - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{label} CSV is missing required columns: " + ", ".join(missing))
        return [{field: (row.get(field) or "").strip() for field in required} for row in reader]


def reconcile_player_slate(schedule_csv: str | Path, player_csv: str | Path,
                            output_csv: str | Path, report_json: str | Path) -> dict[str, Any]:
    schedule_rows = _read_csv(schedule_csv, SCHEDULE_FIELDS, "Schedule")
    player_rows = _read_csv(player_csv, PLAYER_FIELDS, "Player slate")

    schedule_by_game: dict[str, dict[str, str]] = {}
    for index, row in enumerate(schedule_rows, start=2):
        if not all(row.values()):
            raise ValueError(f"Schedule row {index}: required fields must be populated.")
        game_id = row["game_id"]
        if not game_id.isdigit() or int(game_id) <= 0:
            raise ValueError(f"Schedule row {index}: invalid game_id.")
        if game_id in schedule_by_game:
            raise ValueError(f"Schedule row {index}: duplicate game_id {game_id}.")
        observed = _parse_utc(row["observed_at_utc"], "schedule observed_at_utc", index)
        start = _parse_utc(row["event_start_utc"], "schedule event_start_utc", index)
        if row["home_team_abbrev"].upper() == row["away_team_abbrev"].upper():
            raise ValueError(f"Schedule row {index}: home and away teams must differ.")
        schedule_by_game[game_id] = row

    seen_players: set[tuple[str, str]] = set()
    output_rows: list[dict[str, Any]] = []
    reason_counts: dict[str, int] = {}
    eligible_count = 0
    matched_count = 0

    for index, player in enumerate(player_rows, start=2):
        if not all(player.values()):
            raise ValueError(f"Player slate row {index}: required fields must be populated.")
        game_id, player_id = player["game_id"], player["player_id"]
        if not game_id.isdigit() or int(game_id) <= 0 or not player_id.isdigit() or int(player_id) <= 0:
            raise ValueError(f"Player slate row {index}: game_id and player_id must be positive integers.")
        key = (game_id, player_id)
        if key in seen_players:
            raise ValueError(f"Player slate row {index}: duplicate game/player key.")
        seen_players.add(key)

        player_observed = _parse_utc(player["observed_at_utc"], "player observed_at_utc", index)
        player_start = _parse_utc(player["event_start_utc"], "player event_start_utc", index)
        if player_observed >= player_start:
            raise ValueError(f"Player slate row {index}: player observation must precede event start.")
        try:
            datetime.strptime(player["game_date"], "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"Player slate row {index}: invalid game_date.") from exc

        schedule = schedule_by_game.get(game_id)
        status, reason, schedule_observed = "UNMATCHED", "MISSING_GAME_ID_IN_SCHEDULE", ""
        if schedule is not None:
            schedule_observed = schedule["observed_at_utc"]
            schedule_start = _parse_utc(schedule["event_start_utc"], "schedule event_start_utc", index)
            schedule_seen = _parse_utc(schedule["observed_at_utc"], "schedule observed_at_utc", index)
            if player["game_date"] != schedule["game_date"] or player_start != schedule_start:
                status, reason = "IDENTITY_MISMATCH", "GAME_DATE_OR_EVENT_START_MISMATCH"
            elif {player["team_abbrev"].upper(), player["opponent_abbrev"].upper()} != {
                schedule["home_team_abbrev"].upper(), schedule["away_team_abbrev"].upper()
            }:
                status, reason = "IDENTITY_MISMATCH", "TEAM_PAIR_MISMATCH"
            else:
                # The workflow captures the schedule after a human-entered
                # player observation. It validates current game identity, not
                # what the schedule showed at the earlier observation time.
                status = "MATCHED"
                reason = (
                    "SCHEDULE_IDENTITY_MATCH_SCHEDULE_CAPTURED_AFTER_PLAYER_SOURCE"
                    if schedule_seen > player_observed
                    else "SCHEDULE_IDENTITY_AND_TIMING_MATCH"
                )
                matched_count += 1

        schedule_was_future_at_capture = False
        if schedule is not None:
            schedule_start_for_eligibility = _parse_utc(
                schedule["event_start_utc"], "schedule event_start_utc", index
            )
            schedule_observed_for_eligibility = _parse_utc(
                schedule["observed_at_utc"], "schedule observed_at_utc", index
            )
            schedule_was_future_at_capture = schedule_observed_for_eligibility < schedule_start_for_eligibility

        eligible = (
            status == "MATCHED"
            and schedule_was_future_at_capture
            and player["position_group"].lower() == "skaters"
            and player["participation_status"].upper() == "CONFIRMED"
            and schedule is not None
            and schedule["game_state"].upper() == "FUT"
            and schedule["schedule_state"].upper() == "OK"
        )
        if eligible:
            eligible_count += 1
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
        output_rows.append({
            **player,
            "schedule_observed_at_utc": schedule_observed,
            "schedule_match_status": status,
            "reconciliation_reason": reason,
            "eligible_sog_candidate": str(bool(eligible)).lower(),
        })

    output_fields = list(PLAYER_FIELDS) + list(OUTPUT_EXTRA_FIELDS)
    output_path = Path(output_csv)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_fields)
        writer.writeheader()
        writer.writerows(output_rows)

    report = {
        "schedule_rows": len(schedule_rows),
        "player_slate_rows": len(player_rows),
        "matched_player_rows": matched_count,
        "unmatched_or_mismatched_player_rows": len(player_rows) - matched_count,
        "eligible_confirmed_skater_candidates": eligible_count,
        "schedule_captured_after_player_source_rows": reason_counts.get(
            "SCHEDULE_IDENTITY_MATCH_SCHEDULE_CAPTURED_AFTER_PLAYER_SOURCE", 0
        ),
        "reconciliation_reason_counts": dict(sorted(reason_counts.items())),
        "status": (
            "NO_PLAYER_SLATE_DATA" if not player_rows
            else "RECONCILIATION_COMPLETE" if matched_count == len(player_rows)
            else "RECONCILIATION_WITH_EXCLUSIONS"
        ),
        "betting_status": "NO_BET",
        "limitations": [
            "A schedule match validates game identity, team pairing, and event time even when the schedule response includes games whose start time has already passed.",
            "A schedule row is eligible for prospective candidates only when its capture timestamp precedes the event start; past or in-progress schedule observations remain identity-only.",
            "When the workflow captures the schedule after a player-source observation, that schedule validates identity only; it does not prove the schedule was available at the earlier player-source timestamp.",
            "A CONFIRMED player status is accepted as supplied; this process does not independently verify the source or actual lineup.",
            "Eligible SOG candidates are confirmed skaters on a matched future game with schedule state OK; they are not projections or bets.",
            "The schedule observation must be no later than the player-source observation; this does not prove that a model forecast was generated at that time.",
            "No probabilities, expected value, market comparisons, or betting recommendations are generated.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "schedule_rows": len(schedule_rows),
        "player_slate_rows": len(player_rows),
        "matched_player_rows": matched_count,
        "unmatched_or_mismatched_player_rows": len(player_rows) - matched_count,
        "eligible_confirmed_skater_candidates": eligible_count,
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile prospective player-slate rows against the NHL schedule ledger.")
    parser.add_argument("--schedule", default="data/processed/upcoming_schedule.csv")
    parser.add_argument("--players", default="data/processed/pregame_player_slate_audited.csv")
    parser.add_argument("--output", default="data/processed/player_slate_reconciliation.csv")
    parser.add_argument("--report", default="data/processed/player_slate_reconciliation_report.json")
    args = parser.parse_args()
    result = reconcile_player_slate(args.schedule, args.players, args.output, args.report)
    print("Prospective player-slate/schedule reconciliation complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No player projections or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
