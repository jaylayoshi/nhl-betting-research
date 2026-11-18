"""Export SQLite raw snapshots as immutable JSON archive files."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3


def export_snapshots(database_path: str | Path, output_dir: str | Path) -> list[Path]:
    """Export valid snapshots, safely skipping identical existing archive files."""
    database = Path(database_path)
    if not database.is_file():
        raise FileNotFoundError(f"Snapshot database not found: {database}")

    connection = sqlite3.connect(database)
    try:
        rows = connection.execute(
            """
            SELECT snapshot_id, source, source_url, retrieved_at, event_id,
                   payload_sha256, payload_json, validation_status
            FROM raw_snapshots
            ORDER BY snapshot_id
            """
        ).fetchall()
    finally:
        connection.close()

    written: list[Path] = []
    root = Path(output_dir)
    for row in rows:
        snapshot_id, source, source_url, retrieved_at, event_id, digest, payload_json, status = row
        if status != "VALID":
            raise ValueError(f"Snapshot {snapshot_id} is not VALID.")
        timestamp = datetime.fromisoformat(retrieved_at)
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError(f"Snapshot {snapshot_id} has a timezone-naive retrieval time.")
        day_dir = root / timestamp.strftime("%Y") / timestamp.strftime("%m") / timestamp.strftime("%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        safe_timestamp = re.sub(r"[^0-9A-Za-zT_-]", "-", retrieved_at)
        safe_source = re.sub(r"[^0-9A-Za-z_-]", "-", source)
        destination = day_dir / f"{safe_timestamp}-{safe_source}-{snapshot_id}.json"
        document = {
            "snapshot_id": snapshot_id,
            "source": source,
            "source_url": source_url,
            "retrieved_at": retrieved_at,
            "event_id": event_id,
            "payload_sha256": digest,
            "validation_status": status,
            "payload": json.loads(payload_json),
        }
        serialized = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\\n"
        if destination.exists():
            if destination.read_text(encoding="utf-8") == serialized:
                continue
            raise FileExistsError(f"Existing archive file differs from snapshot {snapshot_id}: {destination}")
        # Exclusive creation makes accidental replacement impossible.
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(serialized)
        written.append(destination)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Export raw NHL snapshots to immutable JSON files.")
    parser.add_argument("--database", default="data/database/nhl_research.sqlite3")
    parser.add_argument("--output", default="archive/raw")
    args = parser.parse_args()
    paths = export_snapshots(args.database, args.output)
    print(f"Exported {len(paths)} new snapshot(s); identical existing files were skipped.")
    for path in paths:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
