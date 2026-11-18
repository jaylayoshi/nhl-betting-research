"""Command-line entry point for manually capturing NHL source snapshots."""

from __future__ import annotations

import argparse
from pathlib import Path

from .nhl_api import fetch_schedule, fetch_scoreboard
from .storage import connect, save_snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture and archive NHL public API data.")
    parser.add_argument("feed", choices=("schedule", "scoreboard"))
    parser.add_argument("--date", default="now", help="'now' or YYYY-MM-DD")
    parser.add_argument(
        "--database",
        default="data/database/nhl_research.sqlite3",
        help="SQLite database path (local data is git-ignored).",
    )
    args = parser.parse_args()

    fetcher = fetch_schedule if args.feed == "schedule" else fetch_scoreboard
    payload, retrieved_at, source_url = fetcher(args.date)
    database_path = Path(args.database)
    connection = connect(database_path)
    try:
        snapshot_id = save_snapshot(
            connection,
            source="nhl_api",
            source_url=source_url,
            retrieved_at=retrieved_at,
            payload=payload,
        )
    finally:
        connection.close()

    print(f"Captured {args.feed} response.")
    print(f"Retrieved at (UTC): {retrieved_at}")
    print(f"Snapshot ID: {snapshot_id}")
    print(f"Database: {database_path}")
    print("Note: this is a source capture, not a validated historical pregame snapshot.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
