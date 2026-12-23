"""Measure NHL rosterSpots coverage and observation freshness by game/team."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OUTPUT_FIELDS = (
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "play_by_play_snapshot_count", "roster_field_missing_snapshot_count",
    "roster_field_available_empty_snapshot_count", "roster_field_populated_snapshot_count",
    "first_roster_field_available_at_utc", "first_populated_roster_at_utc",
    "latest_capture_at_utc", "latest_roster_spots_status",
    "latest_listed_player_count", "latest_listed_goalie_count",
    "minutes_since_latest_capture", "minutes_until_event",
    "source_coverage_status", "freshness_status", "team_source_list_change_count",
    "capture_attempt_count", "capture_failure_count", "latest_capture_attempt_status",
    "latest_capture_error_type", "latest_capture_error_message",
)


def _read(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: missing CSV header")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _utc(value: str, label: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO-8601 UTC timestamp") from exc
    if dt.tzinfo is None or dt.utcoffset() is None or dt.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label} must explicitly use UTC")
    return dt.astimezone(timezone.utc)


def audit_roster_source_coverage(
    schedule_csv: str | Path,
    history_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    now_utc: datetime | None = None,
    stale_after_minutes: int = 60,
    monitor_window_hours: int = 12,
    capture_csv: str | Path | None = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 0:
        raise ValueError("now_utc must be timezone-aware UTC")
    now = now.astimezone(timezone.utc)
    if isinstance(stale_after_minutes, bool) or not isinstance(stale_after_minutes, int) or stale_after_minutes <= 0:
        raise ValueError("stale_after_minutes must be a positive integer")
    if isinstance(monitor_window_hours, bool) or not isinstance(monitor_window_hours, int) or monitor_window_hours <= 0:
        raise ValueError("monitor_window_hours must be a positive integer")

    schedule = _read(schedule_csv)
    required_schedule = {"game_id", "game_date", "event_start_utc", "game_state",
                         "schedule_state", "home_team_abbrev", "away_team_abbrev"}
    if schedule and not required_schedule.issubset(schedule[0]):
        raise ValueError("Schedule is missing required identity/state fields")
    games: dict[str, dict[str, str]] = {}
    for n, row in enumerate(schedule, start=2):
        gid = row.get("game_id", "")
        if not gid or gid in games:
            raise ValueError(f"Schedule row {n}: missing or duplicate game_id")
        _utc(row["event_start_utc"], f"schedule row {n} event_start_utc")
        if not row["home_team_abbrev"] or not row["away_team_abbrev"] or row["home_team_abbrev"] == row["away_team_abbrev"]:
            raise ValueError(f"Schedule row {n}: invalid home/away team identity")
        if row["game_state"].upper() == "FUT" and row["schedule_state"].upper() == "OK":
            games[gid] = row

    capture_by_game: dict[str, list[dict[str, str]]] = {}
    if capture_csv is not None:
        capture_rows = _read(capture_csv)
        required_capture = {"game_id", "capture_status", "error_type", "error_message"}
        if capture_rows and not required_capture.issubset(capture_rows[0]):
            raise ValueError("Roster capture CSV is missing required fields")
        for number, row in enumerate(capture_rows, start=2):
            gid = row["game_id"]
            if gid not in games:
                continue
            if row["capture_status"] not in {"CAPTURED", "CAPTURE_FAILED"}:
                raise ValueError(f"Capture row {number}: unsupported capture status")
            capture_by_game.setdefault(gid, []).append(row)

    history = _read(history_csv)
    required_history = {"captured_at_utc", "game_id", "team_abbrev", "opponent_abbrev",
                        "roster_spots_status", "listed_player_count", "listed_goalie_count",
                        "source_list_change_detected"}
    if history and not required_history.issubset(history[0]):
        raise ValueError("Roster history is missing required fields")
    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    seen: set[tuple[str, str, str, str]] = set()
    for n, row in enumerate(history, start=2):
        gid, team = row["game_id"], row["team_abbrev"]
        if gid not in games:
            continue
        game = games[gid]
        pair = {game["home_team_abbrev"], game["away_team_abbrev"]}
        if team not in pair or row["opponent_abbrev"] not in pair or row["opponent_abbrev"] == team:
            raise ValueError(f"History row {n}: team identity does not match schedule")
        captured = _utc(row["captured_at_utc"], f"history row {n} captured_at_utc")
        if captured > now:
            raise ValueError(f"History row {n}: capture timestamp is in the future")
        key = (row.get("snapshot_id", ""), gid, row["captured_at_utc"], team)
        if key in seen:
            raise ValueError(f"History row {n}: duplicate team snapshot observation")
        seen.add(key)
        if row["roster_spots_status"] not in {"AVAILABLE", "NOT_YET_AVAILABLE"}:
            raise ValueError(f"History row {n}: unsupported roster status")
        grouped.setdefault((gid, team), []).append(row)

    output: list[dict[str, Any]] = []
    for gid, game in sorted(games.items(), key=lambda item: (_utc(item[1]["event_start_utc"], "event_start_utc"), item[0])):
        for team, opponent in ((game["home_team_abbrev"], game["away_team_abbrev"]),
                               (game["away_team_abbrev"], game["home_team_abbrev"])):
            rows = sorted(grouped.get((gid, team), []), key=lambda r: _utc(r["captured_at_utc"], "captured_at_utc"))
            available = [r for r in rows if r["roster_spots_status"] == "AVAILABLE"]
            missing = len(rows) - len(available)
            populated = []
            empty = []
            for row in available:
                try:
                    count = int(row["listed_player_count"])
                    goalie_count = int(row["listed_goalie_count"])
                except ValueError as exc:
                    raise ValueError("Available roster observations require integer player/goalie counts") from exc
                if count < 0 or goalie_count < 0 or goalie_count > count:
                    raise ValueError("Invalid roster player/goalie counts")
                (populated if count > 0 else empty).append(row)
            latest = rows[-1] if rows else None
            attempts = capture_by_game.get(gid, [])
            failures = [r for r in attempts if r["capture_status"] == "CAPTURE_FAILED"]
            latest_attempt = attempts[-1] if attempts else None
            latest_attempt_status = latest_attempt["capture_status"] if latest_attempt else "NO_ATTEMPT_RECORDED"
            latest_status = (
                "NOT_YET_AVAILABLE" if latest and latest["roster_spots_status"] == "NOT_YET_AVAILABLE"
                else "AVAILABLE_NONEMPTY" if latest and int(latest["listed_player_count"]) > 0
                else "AVAILABLE_EMPTY" if latest else "NO_CAPTURE"
            )
            event_start = _utc(game["event_start_utc"], "event_start_utc")
            minutes_until = (event_start - now).total_seconds() / 60
            outside_capture_window = not rows and minutes_until > monitor_window_hours * 60
            if populated:
                coverage = "POPULATED"
            elif empty:
                coverage = "EMPTY_ONLY"
            elif missing:
                coverage = "FIELD_NOT_AVAILABLE"
            elif latest_attempt_status == "CAPTURE_FAILED":
                coverage = "CAPTURE_FAILED"
            elif outside_capture_window:
                coverage = "OUTSIDE_MONITOR_WINDOW"
            else:
                coverage = "NO_CAPTURE"
            age = (now - _utc(latest["captured_at_utc"], "latest capture")).total_seconds() / 60 if latest else None
            freshness = ("NOT_IN_WINDOW" if outside_capture_window else "CAPTURE_FAILED" if latest_attempt_status == "CAPTURE_FAILED" else "NO_CAPTURE") if age is None else "STALE" if age > stale_after_minutes else "FRESH"
            if latest and latest["roster_spots_status"] == "AVAILABLE":
                latest_count = latest["listed_player_count"]
                latest_goalies = latest["listed_goalie_count"]
            else:
                latest_count = latest_goalies = ""
            changes = sum(1 for row in rows if row["source_list_change_detected"].strip().lower() == "true")
            output.append({
                "game_id": gid, "game_date": game["game_date"], "event_start_utc": game["event_start_utc"],
                "team_abbrev": team, "opponent_abbrev": opponent,
                "play_by_play_snapshot_count": len(rows),
                "roster_field_missing_snapshot_count": missing,
                "roster_field_available_empty_snapshot_count": len(empty),
                "roster_field_populated_snapshot_count": len(populated),
                "first_roster_field_available_at_utc": available[0]["captured_at_utc"] if available else "",
                "first_populated_roster_at_utc": populated[0]["captured_at_utc"] if populated else "",
                "latest_capture_at_utc": latest["captured_at_utc"] if latest else "",
                "latest_roster_spots_status": latest_status,
                "latest_listed_player_count": latest_count, "latest_listed_goalie_count": latest_goalies,
                "minutes_since_latest_capture": round(age, 2) if age is not None else "",
                "minutes_until_event": round(minutes_until, 2),
                "source_coverage_status": coverage, "freshness_status": freshness,
                "team_source_list_change_count": changes,
                "capture_attempt_count": len(attempts),
                "capture_failure_count": len(failures),
                "latest_capture_attempt_status": latest_attempt_status,
                "latest_capture_error_type": latest_attempt["error_type"] if latest_attempt_status == "CAPTURE_FAILED" else "",
                "latest_capture_error_message": latest_attempt["error_message"] if latest_attempt_status == "CAPTURE_FAILED" else "",
            })

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)
    counts = {status: sum(r["source_coverage_status"] == status for r in output)
              for status in ("POPULATED", "EMPTY_ONLY", "FIELD_NOT_AVAILABLE", "CAPTURE_FAILED", "NO_CAPTURE", "OUTSIDE_MONITOR_WINDOW")}
    fresh_counts = {status: sum(r["freshness_status"] == status for r in output)
                    for status in ("FRESH", "STALE", "NO_CAPTURE", "CAPTURE_FAILED", "NOT_IN_WINDOW")}
    report = {
        "scheduled_games": len(games), "scheduled_team_game_rows": len(output),
        "stale_after_minutes": stale_after_minutes,
        "source_coverage_status_counts": counts,
        "freshness_status_counts": fresh_counts,
        "monitor_window_hours": monitor_window_hours,
        "games_with_capture_failures": sum(any(r["capture_status"] == "CAPTURE_FAILED" for r in capture_by_game.get(gid, [])) for gid in games),
        "capture_failure_count": sum(1 for attempts in capture_by_game.values() for r in attempts if r["capture_status"] == "CAPTURE_FAILED"),
        "games_with_any_populated_team_roster": sum(
            any(r["game_id"] == gid and r["source_coverage_status"] == "POPULATED" for r in output)
            for gid in games
        ),
        "games_with_both_team_rosters_populated": sum(
            all(any(r["game_id"] == gid and r["team_abbrev"] == team and r["source_coverage_status"] == "POPULATED"
                    for r in output) for team in (game["home_team_abbrev"], game["away_team_abbrev"]))
            for gid, game in games.items()
        ),
        "status": "ROSTER_SOURCE_COVERAGE_AUDITED", "betting_status": "NO_BET",
        "limitations": [
            "Coverage describes only the monitor's captured NHL API responses, not exact NHL publication time.",
            "Freshness is measured from the latest capture against a configurable threshold; it is not source availability proof.",
            "An empty roster list is not a confirmed empty lineup, scratch list, or participation status.",
            "A populated roster list does not prove dressing or starting-goalie status.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print_report = report
    return print_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit NHL roster source coverage and freshness.")
    parser.add_argument("--schedule", default="data/processed/monitor_schedule.csv")
    parser.add_argument("--history", default="data/processed/roster_spot_history.csv")
    parser.add_argument("--output", default="data/processed/roster_source_coverage.csv")
    parser.add_argument("--report", default="data/processed/roster_source_coverage_report.json")
    parser.add_argument("--stale-after-minutes", type=int, default=60)
    parser.add_argument("--monitor-window-hours", type=int, default=12)
    parser.add_argument("--capture", default=None, help="Current-run roster spot capture CSV, including failed attempts")
    args = parser.parse_args()
    report = audit_roster_source_coverage(args.schedule, args.history, args.output, args.report,
                                          stale_after_minutes=args.stale_after_minutes,
                                          monitor_window_hours=args.monitor_window_hours,
                                          capture_csv=args.capture)
    print("NHL roster source coverage and freshness audit complete.")
    for key in ("scheduled_games", "scheduled_team_game_rows", "source_coverage_status_counts",
                "freshness_status_counts", "monitor_window_hours", "games_with_any_populated_team_roster",
                "games_with_both_team_rosters_populated", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Coverage and freshness are source-observation metrics, not participation evidence.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
