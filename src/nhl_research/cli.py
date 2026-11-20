"""Command-line entry point for capturing NHL public API snapshots."""

from __future__ import annotations

import argparse
from pathlib import Path

from .history import ingest_completed_games
from .nhl_api import fetch_boxscore, fetch_schedule, fetch_scoreboard
from .storage import connect, save_snapshot
from .schedule_ledger import audit_schedule_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture and archive NHL public API data.")
    parser.add_argument("feed", choices=("schedule", "schedule-ledger", "scoreboard", "boxscore", "history"))
    parser.add_argument("--date", default="now", help="'now' or YYYY-MM-DD")
    parser.add_argument("--start-date", help="Inclusive start date for history ingestion.")
    parser.add_argument("--end-date", help="Inclusive end date for history ingestion.")
    parser.add_argument("--archive-dir", default="archive/raw", help="Existing JSON archive used for historical deduplication.")
    parser.add_argument("--game-id", type=int, help="Required for boxscore capture.")
    parser.add_argument("--schedule-output", default="data/processed/upcoming_schedule.csv")
    parser.add_argument("--schedule-report", default="data/processed/upcoming_schedule_report.json")
    parser.add_argument(
        "--database",
        default="data/database/nhl_research.sqlite3",
        help="SQLite database path (local data is git-ignored).",
    )
    args = parser.parse_args()

    if args.feed == "history":
        if args.start_date is None or args.end_date is None:
            parser.error("--start-date and --end-date are required when feed is history.")
        if args.game_id is not None or args.date != "now":
            parser.error("--game-id and --date cannot be used with history.")
        result = ingest_completed_games(
            args.start_date,
            args.end_date,
            database_path=args.database,
            archive_dir=args.archive_dir,
        )
        print("Historical NHL boxscore ingestion complete.")
        for key, value in result.items():
            print(f"{key}: {value}")
        print("Historical boxscores are post-game observations, not historical pregame snapshots.")
        return 0

    if args.start_date is not None or args.end_date is not None:
        parser.error("--start-date and --end-date are only valid with history.")

    if args.feed == "boxscore":
        if args.game_id is None:
            parser.error("--game-id is required when feed is boxscore.")
        payload, retrieved_at, source_url = fetch_boxscore(args.game_id)
        event_id = str(args.game_id)
    else:
        if args.game_id is not None:
            parser.error("--game-id is only valid when feed is boxscore.")
        fetcher = fetch_schedule if args.feed in {"schedule", "schedule-ledger"} else fetch_scoreboard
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
    if args.feed == "schedule-ledger":
        result = audit_schedule_payload(payload, retrieved_at, source_url,
                                        args.schedule_output, args.schedule_report)
        print("Prospective NHL schedule audit complete.")
        for key, value in result.items():
            print(f"{key}: {value}")
        print("No player projections or betting recommendations were generated.")
        print("Betting status: NO_BET")
    print("Note: historical boxscores are post-game observations, not historical pregame snapshots.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
