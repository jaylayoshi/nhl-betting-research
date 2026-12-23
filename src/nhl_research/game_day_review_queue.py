"""Build a human-prioritized game-day review queue from evidence and roster coverage.

This module combines existing audits. It never infers participation, scratch status,
lineup completeness, or starting-goalie status from missing or source-listed data.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OUTPUT_FIELDS = (
    "queue_rank", "queue_priority", "review_action", "row_type",
    "game_id", "game_date", "event_start_utc", "minutes_until_event",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "evidence_freshness_status",
    "evidence_review_priority", "source_observed_at_utc", "source_url",
    "approved_player_evidence_count", "confirmed_player_evidence_count",
    "expected_player_evidence_count", "questionable_player_evidence_count",
    "out_player_evidence_count", "stale_player_evidence_count",
    "roster_source_coverage_status", "roster_source_freshness_status",
    "latest_roster_spots_status", "latest_listed_player_count",
    "latest_listed_goalie_count", "latest_roster_capture_at_utc",
    "team_source_list_change_count", "capture_attempt_count", "capture_failure_count",
    "latest_capture_attempt_status", "latest_capture_error_type", "latest_capture_error_message",
    "review_reason",
)

SCHEDULE_FIELDS = {
    "game_id", "game_date", "event_start_utc", "game_state", "schedule_state",
    "home_team_abbrev", "away_team_abbrev",
}
EVIDENCE_FIELDS = {
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "freshness_status", "review_priority", "source_observed_at_utc", "source_url",
}
COVERAGE_FIELDS = {
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "minutes_until_event", "source_coverage_status", "freshness_status",
    "latest_roster_spots_status", "latest_listed_player_count",
    "latest_listed_goalie_count", "latest_capture_at_utc",
    "team_source_list_change_count", "capture_attempt_count", "capture_failure_count",
    "latest_capture_attempt_status", "latest_capture_error_type", "latest_capture_error_message",
}
PRIORITY_ORDER = {
    "REVIEW_NOW": 1,
    "REVIEW_BEFORE_GAME": 2,
    "CHECK_SOURCE_COVERAGE": 3,
    "MONITOR": 4,
    "WAIT_FOR_MONITOR_WINDOW": 5,
    "CLOSED": 6,
}


def _read(path: str | Path, required: set[str], label: str) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError(f"{label} CSV is missing required fields")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def _utc(value: str, label: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO-8601 UTC timestamp") from exc
    if result.tzinfo is None or result.utcoffset() is None or result.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label} must explicitly use UTC")
    return result.astimezone(timezone.utc)


def build_game_day_review_queue(
    schedule_csv: str | Path,
    evidence_freshness_csv: str | Path,
    roster_coverage_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    now_utc: datetime | None = None,
    priority_window_hours: int = 6,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 0:
        raise ValueError("now_utc must be timezone-aware UTC")
    now = now.astimezone(timezone.utc)
    if isinstance(priority_window_hours, bool) or not isinstance(priority_window_hours, int) or priority_window_hours <= 0:
        raise ValueError("priority_window_hours must be a positive integer")

    schedule_rows = _read(schedule_csv, SCHEDULE_FIELDS, "Schedule")
    evidence_rows = _read(evidence_freshness_csv, EVIDENCE_FIELDS, "Player evidence freshness")
    coverage_rows = _read(roster_coverage_csv, COVERAGE_FIELDS, "Roster source coverage")

    games: dict[str, dict[str, str]] = {}
    all_schedule_games: dict[str, dict[str, str]] = {}
    for number, row in enumerate(schedule_rows, start=2):
        game_id = row["game_id"]
        if not game_id or game_id in all_schedule_games:
            raise ValueError(f"Schedule row {number}: missing or duplicate game_id")
        event = _utc(row["event_start_utc"], f"schedule row {number} event_start_utc")
        if not row["home_team_abbrev"] or not row["away_team_abbrev"] or row["home_team_abbrev"] == row["away_team_abbrev"]:
            raise ValueError(f"Schedule row {number}: invalid home/away team identity")
        all_schedule_games[game_id] = row
        if row["game_state"].upper() == "FUT" and row["schedule_state"].upper() == "OK" and event > now:
            games[game_id] = row

    coverage_by_team: dict[tuple[str, str], dict[str, str]] = {}
    for number, row in enumerate(coverage_rows, start=2):
        key = (row["game_id"], row["team_abbrev"])
        if row["game_id"] not in games:
            raise ValueError(f"Coverage row {number}: game is not in the future schedule")
        game = games[row["game_id"]]
        pair = {game["home_team_abbrev"], game["away_team_abbrev"]}
        if row["team_abbrev"] not in pair or row["opponent_abbrev"] not in pair or row["team_abbrev"] == row["opponent_abbrev"]:
            raise ValueError(f"Coverage row {number}: team identity does not match schedule")
        if key in coverage_by_team:
            raise ValueError(f"Coverage row {number}: duplicate game/team coverage")
        if row["source_coverage_status"] not in {
            "POPULATED", "EMPTY_ONLY", "FIELD_NOT_AVAILABLE", "NO_CAPTURE", "OUTSIDE_MONITOR_WINDOW"
        }:
            raise ValueError(f"Coverage row {number}: unsupported source coverage status")
        if row["freshness_status"] not in {"FRESH", "STALE", "NO_CAPTURE", "NOT_IN_WINDOW"}:
            raise ValueError(f"Coverage row {number}: unsupported source freshness status")
        coverage_by_team[key] = row

    evidence_by_team: dict[tuple[str, str], list[dict[str, str]]] = {}
    seen_players: set[tuple[str, str]] = set()
    evidence_rows_outside_captured_schedule = 0
    for number, row in enumerate(evidence_rows, start=2):
        game_id, team, opponent = row["game_id"], row["team_abbrev"], row["opponent_abbrev"]
        if game_id not in all_schedule_games:
            # The evidence freshness input is cumulative and may retain older games
            # after the current schedule endpoint rolls forward. Keep those rows in
            # their source audit, but exclude them from this run's review queue.
            evidence_rows_outside_captured_schedule += 1
            continue
        if game_id not in games:
            # Historical or already-started evidence remains in its own freshness
            # audit; it is not part of the current pregame review queue.
            continue
        game = games[game_id]
        pair = {game["home_team_abbrev"], game["away_team_abbrev"]}
        if team not in pair or opponent not in pair or team == opponent:
            raise ValueError(f"Evidence row {number}: team identity does not match schedule")
        if row["game_date"] != game["game_date"] or row["event_start_utc"] != game["event_start_utc"]:
            raise ValueError(f"Evidence row {number}: date/event identity mismatch")
        if not row["player_id"].isdigit() or int(row["player_id"]) <= 0:
            raise ValueError(f"Evidence row {number}: player_id must be a positive integer")
        player_key = (game_id, row["player_id"])
        if player_key in seen_players:
            raise ValueError(f"Evidence row {number}: duplicate game/player evidence")
        seen_players.add(player_key)
        if row["freshness_status"] not in {"FRESH", "STALE"} or row["review_priority"] not in {"CURRENT", "REVIEW_BEFORE_GAME", "REVIEW_NOW"}:
            raise ValueError(f"Evidence row {number}: unsupported pregame evidence freshness/priority")
        if row["participation_status"] not in {"CONFIRMED", "EXPECTED", "QUESTIONABLE", "OUT"}:
            raise ValueError(f"Evidence row {number}: unsupported participation status")
        _utc(row["source_observed_at_utc"], f"evidence row {number} source_observed_at_utc")
        evidence_by_team.setdefault((game_id, team), []).append(row)

    output: list[dict[str, Any]] = []
    for game_id, game in games.items():
        event = _utc(game["event_start_utc"], "event_start_utc")
        minutes_until = (event - now).total_seconds() / 60
        for team, opponent in (
            (game["home_team_abbrev"], game["away_team_abbrev"]),
            (game["away_team_abbrev"], game["home_team_abbrev"]),
        ):
            coverage = coverage_by_team.get((game_id, team))
            if coverage is None:
                raise ValueError(f"Missing roster coverage row for {game_id}/{team}")
            team_evidence = evidence_by_team.get((game_id, team), [])
            counts = {
                status: sum(row["participation_status"] == status for row in team_evidence)
                for status in ("CONFIRMED", "EXPECTED", "QUESTIONABLE", "OUT")
            }
            stale_count = sum(row["freshness_status"] == "STALE" for row in team_evidence)
            source_status = coverage["source_coverage_status"]
            capture_failed = coverage["latest_capture_attempt_status"] == "CAPTURE_FAILED"

            if minutes_until <= 0:
                team_priority, team_action = "CLOSED", "NO_PREGAME_REVIEW"
                team_reason = "Scheduled event has started; pregame review is closed"
            elif capture_failed:
                team_priority, team_action = "CHECK_SOURCE_COVERAGE", "RETRY_FAILED_ROSTER_CAPTURE"
                team_reason = "Latest roster capture attempt failed: " + (coverage["latest_capture_error_type"] or "unknown error") + (": " + coverage["latest_capture_error_message"] if coverage["latest_capture_error_message"] else "")
            elif minutes_until <= priority_window_hours * 60 and not team_evidence:
                team_priority, team_action = "REVIEW_NOW", "CHECK_OFFICIAL_TEAM_LINEUP_SOURCE"
                team_reason = "No approved player evidence is recorded for this team/game"
            elif team_evidence and stale_count:
                team_priority, team_action = "REVIEW_BEFORE_GAME", "RECHECK_STALE_PLAYER_EVIDENCE"
                team_reason = "One or more approved player observations are stale"
            elif source_status in {"NO_CAPTURE", "FIELD_NOT_AVAILABLE", "EMPTY_ONLY"}:
                team_priority, team_action = (
                    ("CHECK_SOURCE_COVERAGE", "CHECK_OFFICIAL_TEAM_LINEUP_SOURCE")
                    if minutes_until <= priority_window_hours * 60
                    else ("MONITOR", "WAIT_FOR_ADDITIONAL_SOURCE_OBSERVATIONS")
                )
                team_reason = "Roster source coverage is absent, unavailable, or explicitly empty"
            else:
                team_priority, team_action = "MONITOR", "MONITOR_WITHOUT_STATUS_CHANGE"
                team_reason = "No immediate review trigger; source listing is not participation evidence"

            team_row = {
                "row_type": "TEAM", "game_id": game_id, "game_date": game["game_date"],
                "event_start_utc": game["event_start_utc"], "minutes_until_event": round(minutes_until, 2),
                "team_abbrev": team, "opponent_abbrev": opponent, "player_id": "", "player_name": "",
                "position_group": "", "participation_status": "", "evidence_freshness_status": "",
                "evidence_review_priority": "", "source_observed_at_utc": "", "source_url": "",
                "approved_player_evidence_count": len(team_evidence),
                "confirmed_player_evidence_count": counts["CONFIRMED"],
                "expected_player_evidence_count": counts["EXPECTED"],
                "questionable_player_evidence_count": counts["QUESTIONABLE"],
                "out_player_evidence_count": counts["OUT"], "stale_player_evidence_count": stale_count,
                "roster_source_coverage_status": source_status,
                "roster_source_freshness_status": coverage["freshness_status"],
                "latest_roster_spots_status": coverage["latest_roster_spots_status"],
                "latest_listed_player_count": coverage["latest_listed_player_count"],
                "latest_listed_goalie_count": coverage["latest_listed_goalie_count"],
                "latest_roster_capture_at_utc": coverage["latest_capture_at_utc"],
                "team_source_list_change_count": coverage["team_source_list_change_count"],
                "capture_attempt_count": coverage["capture_attempt_count"],
                "capture_failure_count": coverage["capture_failure_count"],
                "latest_capture_attempt_status": coverage["latest_capture_attempt_status"],
                "latest_capture_error_type": coverage["latest_capture_error_type"],
                "latest_capture_error_message": coverage["latest_capture_error_message"],
                "queue_priority": team_priority, "review_action": team_action,
                "review_reason": team_reason,
            }
            output.append(team_row)

            for evidence in team_evidence:
                priority = evidence["review_priority"]
                if priority == "REVIEW_NOW":
                    action, reason = "RECHECK_PLAYER_SOURCE_NOW", "Player evidence is stale and event is within the priority window"
                elif priority == "REVIEW_BEFORE_GAME":
                    action, reason = "RECHECK_PLAYER_SOURCE_BEFORE_GAME", "Player evidence is stale"
                else:
                    action, reason = "MONITOR_PLAYER_EVIDENCE", "Player evidence is within the freshness threshold"
                output.append({
                    **team_row,
                    "row_type": "PLAYER",
                    "player_id": evidence["player_id"], "player_name": evidence["player_name"],
                    "position_group": evidence["position_group"],
                    "participation_status": evidence["participation_status"],
                    "evidence_freshness_status": evidence["freshness_status"],
                    "evidence_review_priority": priority,
                    "source_observed_at_utc": evidence["source_observed_at_utc"],
                    "source_url": evidence["source_url"],
                    "queue_priority": priority if priority in {"REVIEW_NOW", "REVIEW_BEFORE_GAME"} else "MONITOR",
                    "review_action": action, "review_reason": reason,
                })

    output.sort(key=lambda row: (
        PRIORITY_ORDER[row["queue_priority"]],
        _utc(row["event_start_utc"], "event_start_utc"),
        row["game_id"], row["team_abbrev"],
        0 if row["row_type"] == "TEAM" else 1,
        int(row["player_id"]) if row["player_id"] else 0,
    ))
    for rank, row in enumerate(output, start=1):
        row["queue_rank"] = rank

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    priority_counts = {priority: sum(row["queue_priority"] == priority for row in output)
                       for priority in PRIORITY_ORDER}
    team_rows = [row for row in output if row["row_type"] == "TEAM"]
    player_rows = [row for row in output if row["row_type"] == "PLAYER"]
    report = {
        "scheduled_future_games": len(games),
        "team_review_rows": len(team_rows),
        "player_review_rows": len(player_rows),
        "queue_rows": len(output),
        "evidence_rows_outside_captured_schedule": evidence_rows_outside_captured_schedule,
        "queue_priority_counts": priority_counts,
        "teams_without_approved_player_evidence": sum(row["approved_player_evidence_count"] == 0 for row in team_rows),
        "teams_with_stale_player_evidence": sum(row["stale_player_evidence_count"] > 0 for row in team_rows),
        "teams_requiring_immediate_human_review": sum(row["queue_priority"] == "REVIEW_NOW" for row in team_rows),
        "teams_with_latest_roster_capture_failure": sum(row["latest_capture_attempt_status"] == "CAPTURE_FAILED" for row in team_rows),
        "status": "GAME_DAY_REVIEW_QUEUE_BUILT" if output else "NO_FUTURE_GAMES_TO_REVIEW",
        "betting_status": "NO_BET",
        "limitations": [
            "The queue combines existing source audits; it does not authenticate sources or establish actual participation.",
            "No approved evidence means unknown coverage, not OUT, scratched, or inactive.",
            "A populated rosterSpots list is an NHL source listing, not proof a player dressed or a goalie starts.",
            "An explicitly empty rosterSpots array is not an empty lineup and does not imply players are OUT.",
            "Queue priority is an operational human-review convention, not a probability, prediction, or betting recommendation.",
            "Participation status and source evidence are copied unchanged; no automatic promotion or demotion occurs.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a human-prioritized NHL game-day evidence review queue.")
    parser.add_argument("--schedule", default="data/processed/monitor_schedule.csv")
    parser.add_argument("--evidence", default="data/processed/player_evidence_freshness.csv")
    parser.add_argument("--roster-coverage", default="data/processed/roster_source_coverage.csv")
    parser.add_argument("--output", default="data/processed/game_day_review_queue.csv")
    parser.add_argument("--report", default="data/processed/game_day_review_queue_report.json")
    parser.add_argument("--priority-window-hours", type=int, default=6)
    args = parser.parse_args()
    report = build_game_day_review_queue(
        args.schedule, args.evidence, args.roster_coverage, args.output, args.report,
        priority_window_hours=args.priority_window_hours,
    )
    print("NHL game-day human review queue complete.")
    for key in ("scheduled_future_games", "team_review_rows", "player_review_rows",
                "queue_rows", "evidence_rows_outside_captured_schedule", "queue_priority_counts", "teams_without_approved_player_evidence",
                "teams_with_stale_player_evidence", "teams_requiring_immediate_human_review",
                "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("No participation status was inferred or changed; betting status remains NO_BET.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
