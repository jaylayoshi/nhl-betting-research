"""SQLite storage for append-only raw source snapshots."""

from __future__ import annotations

from pathlib import Path
import json
import sqlite3
from typing import Any

from .validation import validate_snapshot_metadata


SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    source_url TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    event_id TEXT,
    payload_sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    validation_status TEXT NOT NULL DEFAULT 'VALID'
);
CREATE INDEX IF NOT EXISTS idx_raw_snapshots_source_time
    ON raw_snapshots(source, retrieved_at);
CREATE INDEX IF NOT EXISTS idx_raw_snapshots_event
    ON raw_snapshots(event_id);
"""


def connect(database_path: str | Path) -> sqlite3.Connection:
    """Open/create a database and ensure the schema exists."""
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def save_snapshot(connection: sqlite3.Connection, *, source: str,
                  source_url: str, retrieved_at: str, payload: Any,
                  event_id: str | None = None) -> int:
    """Append a validated response; never overwrite prior snapshots."""
    metadata = validate_snapshot_metadata(
        source=source, source_url=source_url, retrieved_at=retrieved_at,
        event_id=event_id, payload=payload)
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False, allow_nan=False)
    cursor = connection.execute(
        """INSERT INTO raw_snapshots
        (source, source_url, retrieved_at, event_id, payload_sha256,
         payload_json, validation_status)
        VALUES (?, ?, ?, ?, ?, ?, 'VALID')""",
        (metadata["source"], metadata["source_url"], metadata["retrieved_at"],
         metadata["event_id"], metadata["payload_sha256"], payload_json))
    connection.commit()
    return int(cursor.lastrowid)
