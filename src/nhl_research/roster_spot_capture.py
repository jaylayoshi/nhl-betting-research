"""Capture and normalize NHL gamecenter play-by-play rosterSpots observations.

A rosterSpots entry is an official source-listed player record, not proof that
the player dressed, will dress, or is the starting goalie.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .nhl_api import fetch_play_by_play_observation
from .storage import connect, save_snapshot

FIELDS = (
    "captured_at_utc", "event_start_utc", "game_date", "game_id",
    "home_team_id", "away_team_id", "roster_spots_status", "roster_spot_count",
    "home_roster_spot_count", "away_roster_spot_count", "home_goalie_count",
    "away_goalie_count", "player_ids_json", "capture_status", "source_url",
    "source_record_id", "error_type", "error_message",
)
PLAYER_FIELDS = (
    "captured_at_utc", "event_start_utc", "game_date", "game_id",
    "player_id", "player_name", "team_id", "team_abbrev", "position_code",
    "sweater_number", "source_url", "source_record_id",
)
SCHEDULE_FIELDS = (
    "event_start_utc", "game_date", "game_id", "game_state", "schedule_state",
    "home_team_id", "away_team_id", "home_team_abbrev", "away_team_abbrev",
)
POSITION_CODES = {"C", "L", "R", "D", "G"}


def _utc(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer.")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    return str(value.get("default") or next(iter(value.values()), ""))


def capture_roster_spot_observations(
    schedule_csv: str | Path,
    database_path: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    players_output_csv: str | Path | None = None,
    window_hours: int = 12,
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
    with Path(schedule_csv).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(SCHEDULE_FIELDS) - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Schedule CSV is missing columns: " + ", ".join(missing))
        schedule = list(reader)
    seen: set[str] = set()
    eligible = []
    for number, row in enumerate(schedule, start=2):
        game_id = (row.get("game_id") or "").strip()
        if not game_id or game_id in seen:
            raise ValueError(f"Schedule row {number}: missing or duplicate game_id.")
        seen.add(game_id)
        _positive_int(int(row["home_team_id"]), "home_team_id")
        _positive_int(int(row["away_team_id"]), "away_team_id")
        if row["home_team_id"] == row["away_team_id"]:
            raise ValueError(f"Schedule row {number}: home and away team IDs must differ.")
        start = _utc((row.get("event_start_utc") or "").strip(), "event_start_utc")
        if ((row.get("game_state") or "").upper() == "FUT"
                and (row.get("schedule_state") or "").upper() == "OK"
                and now < start <= now + timedelta(hours=window_hours)):
            eligible.append((start, row))
    eligible.sort(key=lambda item: (item[0], int(item[1]["game_id"])))
    selected = [row for _, row in eligible[:max_games]]

    connection = connect(database_path)
    rows: list[dict[str, Any]] = []
    player_rows: list[dict[str, Any]] = []
    captured = failed = available = unavailable = 0
    per_game_counts: dict[str, dict[str, int]] = {}
    team_position_totals: dict[str, Counter] = defaultdict(Counter)
    try:
        for game in selected:
            game_id = int(game["game_id"])
            base = {
                "event_start_utc": game["event_start_utc"],
                "game_date": game["game_date"], "game_id": game["game_id"],
                "home_team_id": game["home_team_id"], "away_team_id": game["away_team_id"],
            }
            try:
                payload, retrieved_at, source_url = fetch_play_by_play_observation(game_id)
                if isinstance(payload.get("gameDate"), str) and payload["gameDate"] != game["game_date"]:
                    raise ValueError("Play-by-play game date does not match schedule.")
                for side, expected_id, expected_abbrev in (
                    ("homeTeam", int(game["home_team_id"]), game["home_team_abbrev"]),
                    ("awayTeam", int(game["away_team_id"]), game["away_team_abbrev"]),
                ):
                    source_team = payload.get(side)
                    if isinstance(source_team, dict):
                        if source_team.get("id") != expected_id or source_team.get("abbrev") != expected_abbrev:
                            raise ValueError(f"Play-by-play {side} identity does not match schedule.")
                spots_present = "rosterSpots" in payload
                spots = payload.get("rosterSpots") if spots_present else None
                ids = [spot["playerId"] for spot in spots] if spots_present else []
                home_count = away_count = home_goalies = away_goalies = 0
                if spots_present:
                    for index, spot in enumerate(spots):
                        if not isinstance(spot, dict):
                            raise ValueError(f"Roster spot {index} is not an object.")
                        player_id = _positive_int(spot.get("playerId"), f"rosterSpots[{index}].playerId")
                        team_id = _positive_int(spot.get("teamId"), f"rosterSpots[{index}].teamId")
                        position = spot.get("positionCode")
                        if position not in POSITION_CODES:
                            raise ValueError(f"Roster spot {index} has invalid positionCode.")
                        if team_id == int(game["home_team_id"]):
                            team_abbrev = game["home_team_abbrev"]
                            home_count += 1
                            home_goalies += int(position == "G")
                        elif team_id == int(game["away_team_id"]):
                            team_abbrev = game["away_team_abbrev"]
                            away_count += 1
                            away_goalies += int(position == "G")
                        else:
                            raise ValueError(f"Roster spot {index} teamId is not a scheduled game team.")
                        player_rows.append({
                            "captured_at_utc": retrieved_at,
                            "event_start_utc": game["event_start_utc"],
                            "game_date": game["game_date"], "game_id": game_id,
                            "player_id": player_id,
                            "player_name": " ".join(part for part in (_name(spot.get("firstName")), _name(spot.get("lastName"))) if part),
                            "team_id": team_id, "team_abbrev": team_abbrev,
                            "position_code": position,
                            "sweater_number": spot.get("sweaterNumber", ""),
                            "source_url": source_url,
                            "source_record_id": f"{game_id}:{player_id}:{retrieved_at}",
                        })
                        team_position_totals[team_abbrev][position] += 1
                snapshot_id = save_snapshot(
                    connection, source="nhl_api", source_url=source_url,
                    retrieved_at=retrieved_at, payload=payload, event_id=str(game_id),
                )
                status = "AVAILABLE" if spots_present else "NOT_YET_AVAILABLE"
                available += int(spots_present)
                unavailable += int(not spots_present)
                per_game_counts[str(game_id)] = {
                    "home_roster_spot_count": home_count,
                    "away_roster_spot_count": away_count,
                    "home_goalie_count": home_goalies,
                    "away_goalie_count": away_goalies,
                }
                rows.append({
                    **base, "captured_at_utc": retrieved_at,
                    "roster_spots_status": status,
                    "roster_spot_count": len(ids) if spots_present else "",
                    "home_roster_spot_count": home_count if spots_present else "",
                    "away_roster_spot_count": away_count if spots_present else "",
                    "home_goalie_count": home_goalies if spots_present else "",
                    "away_goalie_count": away_goalies if spots_present else "",
                    "player_ids_json": json.dumps(ids) if spots_present else "",
                    "capture_status": "CAPTURED", "source_url": source_url,
                    "source_record_id": f"{game_id}:{snapshot_id}",
                    "error_type": "", "error_message": "",
                })
                captured += 1
            except Exception as exc:
                rows.append({
                    **base, "captured_at_utc": "", "roster_spots_status": "UNKNOWN",
                    "roster_spot_count": "", "home_roster_spot_count": "",
                    "away_roster_spot_count": "", "home_goalie_count": "",
                    "away_goalie_count": "", "player_ids_json": "",
                    "capture_status": "CAPTURE_FAILED",
                    "source_url": f"https://api-web.nhle.com/v1/gamecenter/{game_id}/play-by-play",
                    "source_record_id": str(game_id),
                    "error_type": type(exc).__name__, "error_message": str(exc)[:300],
                })
                failed += 1
    finally:
        connection.close()

    def write_csv(path: str | Path, fields: tuple[str, ...], data: list[dict[str, Any]]) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(data)

    write_csv(output_csv, FIELDS, rows)
    if players_output_csv is not None:
        write_csv(players_output_csv, PLAYER_FIELDS, player_rows)

    report = {
        "window_hours": window_hours, "max_games": max_games,
        "scheduled_games_in_window": len(eligible), "games_selected_for_capture": len(selected),
        "captured_games": captured, "failed_games": failed,
        "games_with_roster_spots_available": available,
        "games_without_roster_spots": unavailable,
        "listed_roster_spot_rows": sum(int(row["roster_spot_count"] or 0) for row in rows),
        "normalized_player_rows": len(player_rows),
        "per_game_team_counts": per_game_counts,
        "team_position_counts": {team: dict(counts) for team, counts in sorted(team_position_totals.items())},
        "status": "NO_GAMES_IN_WINDOW" if not selected else ("CAPTURED" if failed == 0 else "PARTIAL_CAPTURE"),
        "betting_status": "NO_BET",
        "limitations": [
            "rosterSpots is a source-listed roster collection with explicit team IDs and position codes; team attribution is accepted only when IDs match the scheduled home or away teams.",
            "A rosterSpots entry does not prove that a player dressed, will dress, or is the starting goalie.",
            "Goalie positionCode G identifies a goalie record, not the starting goalie.",
            "Availability time is the first time this collector observes the field, not the NHL publication time.",
            "Missing rosterSpots is unavailable data; an explicitly empty array is retained as zero records.",
            "All accepted raw responses are retained as timestamped immutable snapshots.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture gamecenter play-by-play rosterSpots observations.")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--database", default="data/database/nhl_monitor.sqlite3")
    parser.add_argument("--output", default="data/processed/roster_spot_capture.csv")
    parser.add_argument("--players-output", default="data/processed/roster_spot_players.csv")
    parser.add_argument("--report", default="data/processed/roster_spot_capture_report.json")
    parser.add_argument("--window-hours", type=int, default=12)
    parser.add_argument("--max-games", type=int, default=20)
    args = parser.parse_args()
    report = capture_roster_spot_observations(
        args.schedule, args.database, args.output, args.report,
        players_output_csv=args.players_output,
        window_hours=args.window_hours, max_games=args.max_games,
    )
    print("NHL gamecenter rosterSpots capture complete.")
    for key in ("scheduled_games_in_window", "games_selected_for_capture", "captured_games",
                "failed_games", "games_with_roster_spots_available", "games_without_roster_spots",
                "listed_roster_spot_rows", "normalized_player_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Roster spots are unclassified source observations; no participation or starter status is inferred.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
