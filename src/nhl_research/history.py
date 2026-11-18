"""Bounded, idempotent ingestion of completed historical NHL boxscores."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from .nhl_api import fetch_boxscore, fetch_schedule
from .storage import connect, save_snapshot
from .validation import payload_sha256


COMPLETED_STATES = {"FINAL", "OFF"}
MAX_RANGE_DAYS = 31


def ingest_completed_games(
    start_date: str,
    end_date: str,
    *,
    database_path: str | Path = "data/database/nhl_research.sqlite3",
    schedule_fetcher: Callable = fetch_schedule,
    boxscore_fetcher: Callable = fetch_boxscore,
) -> dict[str, int]:
    """Capture completed games in an inclusive date range.

    Schedule requests are made at seven-day intervals because the NHL schedule
    endpoint returns a week window. Game IDs are deduplicated across windows.
    Identical boxscore payloads already stored are not inserted again.
    """
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except (TypeError, ValueError) as exc:
        raise ValueError("start_date and end_date must use YYYY-MM-DD.") from exc
    if end < start:
        raise ValueError("end_date must be on or after start_date.")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ValueError(f"Date range cannot exceed {MAX_RANGE_DAYS} days per run.")

    discovered: dict[int, str] = {}
    cursor = start
    while cursor <= end:
        schedule, _, _ = schedule_fetcher(cursor.isoformat())
        if not isinstance(schedule, dict) or not isinstance(schedule.get("gameWeek"), list):
            raise ValueError("Schedule response is missing a valid gameWeek array.")
        for day in schedule["gameWeek"]:
            if not isinstance(day, dict) or not isinstance(day.get("date"), str):
                raise ValueError("Schedule contains a malformed game-week date.")
            game_day = date.fromisoformat(day["date"])
            if not start <= game_day <= end:
                continue
            games = day.get("games")
            if not isinstance(games, list):
                raise ValueError("Schedule game day is missing its games array.")
            for game in games:
                if not isinstance(game, dict) or not isinstance(game.get("id"), int):
                    raise ValueError("Schedule contains a game without an integer ID.")
                if game.get("gameState") in COMPLETED_STATES:
                    discovered[game["id"]] = game_day.isoformat()
        cursor += timedelta(days=7)

    connection = connect(database_path)
    inserted = 0
    unchanged = 0
    try:
        for game_id in sorted(discovered):
            payload, retrieved_at, source_url = boxscore_fetcher(game_id)
            digest = payload_sha256(payload)
            exists = connection.execute(
                "SELECT 1 FROM raw_snapshots WHERE source_url = ? AND payload_sha256 = ? LIMIT 1",
                (source_url, digest),
            ).fetchone()
            if exists:
                unchanged += 1
                continue
            save_snapshot(
                connection,
                source="nhl_api",
                source_url=source_url,
                retrieved_at=retrieved_at,
                payload=payload,
                event_id=str(game_id),
            )
            inserted += 1
    finally:
        connection.close()

    return {
        "completed_games_found": len(discovered),
        "snapshots_inserted": inserted,
        "unchanged_snapshots_skipped": unchanged,
    }
