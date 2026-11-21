"""Capture NHL gamecenter play-by-play rosterSpots as unclassified source observations.

The feed is exploratory. A rosterSpots entry is not proof that a player dressed,
belongs to a particular team, or is the starting goalie.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .nhl_api import fetch_play_by_play_observation
from .storage import connect, save_snapshot

FIELDS = (
    "captured_at_utc", "event_start_utc", "game_date", "game_id",
    "roster_spots_status", "roster_spot_count", "player_ids_json",
    "capture_status", "source_url", "source_record_id", "error_type", "error_message",
)
SCHEDULE_FIELDS = (
    "event_start_utc", "game_date", "game_id", "game_state", "schedule_state",
)


def _utc(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def capture_roster_spot_observations(
    schedule_csv: str | Path,
    database_path: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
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
        start = _utc((row.get("event_start_utc") or "").strip(), "event_start_utc")
        if ((row.get("game_state") or "").upper() == "FUT"
                and (row.get("schedule_state") or "").upper() == "OK"
                and now < start <= now + timedelta(hours=window_hours)):
            eligible.append((start, row))
    eligible.sort(key=lambda item: (item[0], int(item[1]["game_id"])))
    selected = [row for _, row in eligible[:max_games]]

    connection = connect(database_path)
    rows: list[dict[str, Any]] = []
    captured = failed = available = unavailable = 0
    try:
        for game in selected:
            game_id = int(game["game_id"])
            base = {
                "event_start_utc": game["event_start_utc"],
                "game_date": game["game_date"], "game_id": game["game_id"],
            }
            try:
                payload, retrieved_at, source_url = fetch_play_by_play_observation(game_id)
                if isinstance(payload.get("gameDate"), str) and payload["gameDate"] != game["game_date"]:
                    raise ValueError("Play-by-play game date does not match schedule.")
                spots_present = "rosterSpots" in payload
                spots = payload.get("rosterSpots") if spots_present else None
                ids = [spot["playerId"] for spot in spots] if spots_present else []
                snapshot_id = save_snapshot(
                    connection, source="nhl_api", source_url=source_url,
                    retrieved_at=retrieved_at, payload=payload, event_id=str(game_id),
                )
                status = "AVAILABLE" if spots_present else "NOT_YET_AVAILABLE"
                available += int(spots_present)
                unavailable += int(not spots_present)
                rows.append({
                    **base, "captured_at_utc": retrieved_at,
                    "roster_spots_status": status,
                    "roster_spot_count": len(ids) if spots_present else "",
                    "player_ids_json": json.dumps(ids) if spots_present else "",
                    "capture_status": "CAPTURED", "source_url": source_url,
                    "source_record_id": f"{game_id}:{snapshot_id}",
                    "error_type": "", "error_message": "",
                })
                captured += 1
            except Exception as exc:
                rows.append({
                    **base, "captured_at_utc": "", "roster_spots_status": "UNKNOWN",
                    "roster_spot_count": "", "player_ids_json": "",
                    "capture_status": "CAPTURE_FAILED",
                    "source_url": f"https://api-web.nhle.com/v1/gamecenter/{game_id}/play-by-play",
                    "source_record_id": str(game_id),
                    "error_type": type(exc).__name__, "error_message": str(exc)[:300],
                })
                failed += 1
    finally:
        connection.close()

    destination = Path(output_csv)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    report = {
        "window_hours": window_hours, "max_games": max_games,
        "scheduled_games_in_window": len(eligible), "games_selected_for_capture": len(selected),
        "captured_games": captured, "failed_games": failed,
        "games_with_roster_spots_available": available,
        "games_without_roster_spots": unavailable,
        "listed_roster_spot_rows": sum(int(row["roster_spot_count"] or 0) for row in rows),
        "status": "NO_GAMES_IN_WINDOW" if not selected else ("CAPTURED" if failed == 0 else "PARTIAL_CAPTURE"),
        "betting_status": "NO_BET",
        "limitations": [
            "rosterSpots is recorded as a game-level source list; no team assignment is inferred.",
            "A rosterSpots entry does not prove that a player dressed, will dress, or is the starting goalie.",
            "Availability time is the first time this collector observes the field, not the NHL publication time.",
            "Missing rosterSpots is unavailable data, not an empty roster.",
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
    parser.add_argument("--report", default="data/processed/roster_spot_capture_report.json")
    parser.add_argument("--window-hours", type=int, default=12)
    parser.add_argument("--max-games", type=int, default=20)
    args = parser.parse_args()
    report = capture_roster_spot_observations(
        args.schedule, args.database, args.output, args.report,
        window_hours=args.window_hours, max_games=args.max_games,
    )
    print("NHL gamecenter rosterSpots capture complete.")
    for key in ("scheduled_games_in_window", "games_selected_for_capture", "captured_games",
                "failed_games", "games_with_roster_spots_available", "games_without_roster_spots",
                "listed_roster_spot_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Roster spots are unclassified source observations; no participation or starter status is inferred.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
