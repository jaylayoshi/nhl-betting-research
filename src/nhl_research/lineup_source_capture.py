"""Capture timestamped NHL gamecenter boxscore observations for upcoming games.

The feed is preserved as source evidence only. Listed players are NOT automatically
classified as dressed, confirmed, or starting goalies.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .nhl_api import fetch_boxscore_observation
from .storage import connect, save_snapshot

SCHEDULE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_date", "game_id",
    "game_state", "schedule_state", "home_team_abbrev", "away_team_abbrev",
)
OUTPUT_FIELDS = (
    "captured_at_utc", "event_start_utc", "game_date", "game_id",
    "team_abbrev", "opponent_abbrev", "listed_forward_rows",
    "listed_defense_rows", "listed_goalie_rows", "listed_player_rows",
    "capture_status", "player_stats_status", "participation_confirmation", "source_url",
    "source_record_id", "error_type", "error_message",
)


def _utc(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _read_schedule(path: str | Path) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Schedule CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(SCHEDULE_FIELDS) - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Schedule CSV is missing columns: " + ", ".join(missing))
        rows = [{field: (row.get(field) or "").strip() for field in SCHEDULE_FIELDS}
                for row in reader]
    seen: set[str] = set()
    for number, row in enumerate(rows, start=2):
        if not all(row.values()):
            raise ValueError(f"Schedule row {number}: required fields must be populated.")
        _utc(row["event_start_utc"], "event_start_utc")
        if row["game_id"] in seen:
            raise ValueError(f"Schedule row {number}: duplicate game_id.")
        seen.add(row["game_id"])
        if row["home_team_abbrev"].upper() == row["away_team_abbrev"].upper():
            raise ValueError(f"Schedule row {number}: home and away teams must differ.")
    return rows


def _validate_identity(payload: dict[str, Any], game: dict[str, str]) -> None:
    if payload.get("id") != int(game["game_id"]):
        raise ValueError("Boxscore game ID does not match schedule.")
    if payload.get("gameDate") != game["game_date"]:
        raise ValueError("Boxscore game date does not match schedule.")
    home = payload.get("homeTeam")
    away = payload.get("awayTeam")
    if not isinstance(home, dict) or not isinstance(away, dict):
        raise ValueError("Boxscore is missing home/away team identity.")
    if str(home.get("abbrev", "")).upper() != game["home_team_abbrev"].upper():
        raise ValueError("Boxscore home team does not match schedule.")
    if str(away.get("abbrev", "")).upper() != game["away_team_abbrev"].upper():
        raise ValueError("Boxscore away team does not match schedule.")


def capture_upcoming_boxscores(
    schedule_csv: str | Path,
    database_path: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    window_hours: int = 36,
    max_games: int = 20,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    if isinstance(window_hours, bool) or not isinstance(window_hours, int) or window_hours <= 0:
        raise ValueError("window_hours must be a positive integer.")
    if isinstance(max_games, bool) or not isinstance(max_games, int) or max_games <= 0:
        raise ValueError("max_games must be a positive integer.")
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 0:
        raise ValueError("now_utc must be timezone-aware UTC.")
    now = now.astimezone(timezone.utc)
    end = now + timedelta(hours=window_hours)
    schedule = _read_schedule(schedule_csv)
    eligible = [
        row for row in schedule
        if row["game_state"].upper() == "FUT"
        and row["schedule_state"].upper() == "OK"
        and now < _utc(row["event_start_utc"], "event_start_utc") <= end
    ]
    eligible.sort(key=lambda row: (_utc(row["event_start_utc"], "event_start_utc"), int(row["game_id"])))
    selected = eligible[:max_games]

    connection = connect(database_path)
    output: list[dict[str, Any]] = []
    captured_games = 0
    failed_games = 0
    try:
        for game in selected:
            home = game["home_team_abbrev"].upper()
            away = game["away_team_abbrev"].upper()
            try:
                payload, retrieved_at, source_url = fetch_boxscore_observation(int(game["game_id"]))
                _validate_identity(payload, game)
                snapshot_id = save_snapshot(
                    connection, source="nhl_api", source_url=source_url,
                    retrieved_at=retrieved_at, payload=payload,
                    event_id=str(game["game_id"]),
                )
                stats = payload.get("playerByGameStats")
                for team, opponent, side in (
                    (home, away, "homeTeam"), (away, home, "awayTeam")
                ):
                    if isinstance(stats, dict):
                        team_stats = stats[side]
                        counts = {
                            "listed_forward_rows": len(team_stats["forwards"]),
                            "listed_defense_rows": len(team_stats["defense"]),
                            "listed_goalie_rows": len(team_stats["goalies"]),
                        }
                        listed = sum(counts.values())
                        capture_status, stats_status = "BOXSCORE_CAPTURED", "AVAILABLE"
                    else:
                        counts = {"listed_forward_rows": "", "listed_defense_rows": "", "listed_goalie_rows": ""}
                        listed = ""
                        capture_status, stats_status = "BOXSCORE_CAPTURED_NO_PLAYER_STATS", "NOT_YET_AVAILABLE"
                    output.append({
                        "captured_at_utc": retrieved_at, "event_start_utc": game["event_start_utc"],
                        "game_date": game["game_date"], "game_id": game["game_id"],
                        "team_abbrev": team, "opponent_abbrev": opponent, **counts,
                        "listed_player_rows": listed,
                        "capture_status": capture_status, "player_stats_status": stats_status,
                        "participation_confirmation": "NOT_ESTABLISHED",
                        "source_url": source_url,
                        "source_record_id": f"{game['game_id']}:{snapshot_id}",
                        "error_type": "", "error_message": "",
                    })
                captured_games += 1
            except Exception as exc:
                failed_games += 1
                for team, opponent in ((home, away), (away, home)):
                    output.append({
                        "captured_at_utc": "", "event_start_utc": game["event_start_utc"],
                        "game_date": game["game_date"], "game_id": game["game_id"],
                        "team_abbrev": team, "opponent_abbrev": opponent,
                        "listed_forward_rows": "", "listed_defense_rows": "",
                        "listed_goalie_rows": "", "listed_player_rows": "",
                        "capture_status": "CAPTURE_FAILED",
                        "player_stats_status": "UNKNOWN",
                        "participation_confirmation": "NOT_ESTABLISHED",
                        "source_url": f"https://api-web.nhle.com/v1/gamecenter/{game['game_id']}/boxscore",
                        "source_record_id": str(game["game_id"]),
                        "error_type": type(exc).__name__,
                        "error_message": str(exc)[:300],
                    })
    finally:
        connection.close()

    output.sort(key=lambda row: (row["event_start_utc"], row["game_id"], row["team_abbrev"]))
    destination = Path(output_csv)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    report = {
        "window_hours": window_hours,
        "max_games": max_games,
        "window_start_utc": now.isoformat().replace("+00:00", "Z"),
        "window_end_utc": end.isoformat().replace("+00:00", "Z"),
        "scheduled_games_in_window": len(eligible),
        "games_selected_for_capture": len(selected),
        "captured_games": captured_games,
        "failed_games": failed_games,
        "team_observation_rows": len(output),
        "listed_player_rows": sum(int(row["listed_player_rows"] or 0) for row in output),
        "status": ("NO_GAMES_IN_WINDOW" if not selected else
                   "CAPTURED" if failed_games == 0 else "PARTIAL_CAPTURE"),
        "betting_status": "NO_BET",
        "limitations": [
            "This collector captures official NHL gamecenter boxscore responses for upcoming games only.",
            "A player listed in playerByGameStats is not automatically proof that the player dressed or will dress.",
            "A goalie listed in a goalie array is not proof that the goalie is the announced starter.",
            "The collector does not create source-evidence ledger rows or promote EXPECTED/QUESTIONABLE to CONFIRMED.",
            "Raw responses are appended to SQLite and subsequently included in the immutable raw archive workflow.",
            "The NHL web API is not treated as a guaranteed versioned contract; schema changes and capture failures remain visible.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture NHL gamecenter boxscore observations for upcoming games.")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--database", default="data/database/nhl_research.sqlite3")
    parser.add_argument("--output", default="data/processed/lineup_source_capture.csv")
    parser.add_argument("--report", default="data/processed/lineup_source_capture_report.json")
    parser.add_argument("--window-hours", type=int, default=36)
    parser.add_argument("--max-games", type=int, default=20)
    args = parser.parse_args()
    report = capture_upcoming_boxscores(
        args.schedule, args.database, args.output, args.report,
        window_hours=args.window_hours, max_games=args.max_games,
    )
    print("NHL gamecenter lineup-source capture complete.")
    for key in ("scheduled_games_in_window", "games_selected_for_capture", "captured_games", "failed_games",
                "team_observation_rows", "listed_player_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Listed players are source observations only; participation and starting-goalie status are not confirmed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
