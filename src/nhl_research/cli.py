"""Command-line entry point for capturing NHL public API snapshots."""

from __future__ import annotations

import argparse
from pathlib import Path

from .nhl_api import fetch_boxscore, fetch_schedule, fetch_scoreboard
from .storage import connect, save_snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture and archive NHL public API data.")
    parser.add_argument("feed", choices=("schedule", "scoreboard", "boxscore"))
    parser.add_argument("--date", default="now", help="'now' or YYYY-MM-DD")
    parser.add_argument("--game-id", type=int, help="Required for boxscore capture.")
    parser.add_argument(
        "--database",
        default="data/database/nhl_research.sqlite3",
        help="SQLite database path (local data is git-ignored).",
    )
    args = parser.parse_args()

    if args.feed == "boxscore":
        if args.game_id is None:
            parser.error("--game-id is required when feed is boxscore.")
        payload, retrieved_at, source_url = fetch_boxscore(args.game_id)
        event_id = str(args.game_id)
    else:
        if args.game_id is not None:
            parser.error("--game-id is only valid when feed is boxscore.")
        fetcher = fetch_schedule if args.feed == "schedule" else fetch_scoreboard
        payload, retrieved_at, source_url = fetcher(args.date)
        event_id = None

    database_path = Path(args.database)
    connection = connect(database_path)
    try:
        snapshot_id = save_snapshot(
            connection,
            source="nhl_api",
            source_url=source_url,
            retrieved_at=retrieved_at,
            payload=payload,
            event_id=event_id,
        )
    finally:
        connection.close()

    print(f"Captured {args.feed} response.")
    print(f"Retrieved at (UTC): {retrieved_at}")
    print(f"Snapshot ID: {snapshot_id}")
    print(f"Database: {database_path}")
    if args.feed == "boxscore":
        print(f"Game ID: {args.game_id}")
    print("Note: historical boxscores are post-game observations, not historical pregame snapshots.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
