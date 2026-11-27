"""Import backups from docs/ticket-tracker.html into the private SQLite ledger.

Imports are local, idempotent by browser ticket ID, and fail closed on test or
incomplete records. This module never places bets or updates model parameters.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ticket_tracking import (
    add_ticket, connect, record_leg_result, record_ticket_result,
)

NAMESPACE = uuid.UUID("b8b7eab6-6fd5-4d50-a4c5-bfbb4f8c5d92")
SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_ticket_imports (
    external_ticket_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL UNIQUE,
    imported_at_utc TEXT NOT NULL
);
"""


def _utc(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone.")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value: Any, field: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be numeric.") from exc
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError(f"{field} must be finite.")
    return result


def _prepare(ticket: dict[str, Any]) -> dict[str, Any]:
    required = ("id", "book", "type", "placed", "stake", "odds", "legs")
    missing = [key for key in required if ticket.get(key) is None or ticket.get(key) == ""]
    if missing:
        raise ValueError("Missing ticket fields: " + ", ".join(missing))
    external_id = str(ticket["id"]).strip()
    if not external_id:
        raise ValueError("Browser ticket id is blank.")
    ticket_type = str(ticket["type"]).upper()
    if ticket_type not in {"SINGLE", "SAME_GAME_PARLAY", "MULTI_GAME_PARLAY"}:
        raise ValueError("Unsupported ticket type.")
    if not isinstance(ticket["legs"], list) or not ticket["legs"]:
        raise ValueError("Ticket must contain at least one leg.")
    legs = []
    for index, leg in enumerate(ticket["legs"], start=1):
        if not isinstance(leg, dict):
            raise ValueError(f"Leg {index} must be an object.")
        player_id = str(leg.get("player_id") or "").strip()
        player = str(leg.get("player") or "").strip()
        game_id = str(leg.get("game_id") or "").strip()
        game_date = str(leg.get("game_date") or "").strip()
        # The browser test ticket and placeholder/demo entries are deliberately rejected.
        if not re.fullmatch(r"\d{6,10}", player_id):
            raise ValueError(f"Leg {index}: player_id must be a real numeric NHL player ID; test/blank IDs are rejected.")
        if not re.fullmatch(r"\d{8,12}", game_id):
            raise ValueError(f"Leg {index}: game_id must be a numeric NHL game ID; test/blank IDs are rejected.")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", game_date):
            raise ValueError(f"Leg {index}: game_date must use YYYY-MM-DD.")
        if not player or player.upper() in {"TEST PLAYER", "EXAMPLE PLAYER"}:
            raise ValueError(f"Leg {index}: test/example player names are rejected.")
        side = str(leg.get("side") or "").upper()
        if side not in {"OVER", "UNDER", "YES", "NO"}:
            raise ValueError(f"Leg {index}: invalid side.")
        line = _number(leg.get("line"), f"Leg {index} line")
        probability = leg.get("probability")
        if probability is not None:
            probability = _number(probability, f"Leg {index} probability")
            if not 0 <= probability <= 1:
                raise ValueError(f"Leg {index}: probability must be between 0 and 1.")
        legs.append({
            "game_id": game_id, "game_date": game_date, "player_id": player_id,
            "player_name": player, "market": str(leg.get("market") or "").strip(),
            "line": line, "side": side, "accepted_american_odds": leg.get("american"),
            "model_probability": probability, "model_version": None,
            "recommendation_id": None,
        })
        if not legs[-1]["market"]:
            raise ValueError(f"Leg {index}: market is required.")
    return {
        "external_id": external_id, "sportsbook": str(ticket["book"]).strip(),
        "ticket_type": ticket_type, "placed_at_utc": _utc(ticket["placed"], "placed"),
        "stake": _number(ticket["stake"], "stake"),
        "odds": _number(ticket["odds"], "odds"), "legs": legs,
        "result": ticket.get("result"), "returned": ticket.get("returned"),
        "settled_at": ticket.get("settledAt"),
    }


def import_backup(connection: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    """Import valid browser tickets once; rejected test/incomplete rows stay out of the ledger."""
    if payload.get("format") != "nhl-ticket-tracker-v1":
        raise ValueError("Unsupported backup format; expected nhl-ticket-tracker-v1.")
    incoming = payload.get("tickets")
    if not isinstance(incoming, list):
        raise ValueError("Backup must contain a tickets array.")
    connection.executescript(SCHEMA)
    report = {"imported": 0, "already_imported": 0, "rejected": [], "ticket_ids": [],
              "status": "TRACKING_ONLY", "betting_status": "NO_BET"}
    for index, raw in enumerate(incoming):
        try:
            if not isinstance(raw, dict):
                raise ValueError("Ticket must be an object.")
            item = _prepare(raw)
            existing = connection.execute(
                "SELECT ticket_id FROM browser_ticket_imports WHERE external_ticket_id=?",
                (item["external_id"],)).fetchone()
            if existing:
                report["already_imported"] += 1
                report["ticket_ids"].append(existing["ticket_id"])
                continue
            stable_id = str(uuid.uuid5(NAMESPACE, item["external_id"]))
            # Recovery path: ticket row may exist if a prior process stopped before
            # writing the import receipt. The deterministic ID prevents duplication.
            exists = connection.execute("SELECT 1 FROM tickets WHERE ticket_id=?", (stable_id,)).fetchone()
            if not exists:
                ticket_id = add_ticket(
                    connection, sportsbook=item["sportsbook"], ticket_type=item["ticket_type"],
                    accepted_total_decimal_odds=item["odds"], stake=item["stake"],
                    legs=item["legs"], placed_at_utc=item["placed_at_utc"], ticket_id=stable_id,
                )
            else:
                ticket_id = stable_id

            # Resume safely after an interrupted import: only append a final result
            # when the latest ledger event for that item is still PENDING.
            leg_rows = connection.execute(
                "SELECT leg_id FROM legs WHERE ticket_id=? ORDER BY rowid", (ticket_id,)
            ).fetchall()
            if len(leg_rows) != len(raw["legs"]):
                raise ValueError("Existing imported ticket has an unexpected leg count.")
            for leg_row, source_leg in zip(leg_rows, raw["legs"]):
                latest = connection.execute(
                    """SELECT result FROM leg_result_events WHERE leg_id=?
                    ORDER BY event_id DESC LIMIT 1""", (leg_row["leg_id"],)
                ).fetchone()
                result = str(source_leg.get("result") or "PENDING").upper()
                if latest and latest["result"] == "PENDING" and result in {"WON", "LOST", "PUSH", "VOID"}:
                    record_leg_result(
                        connection, leg_id=leg_row["leg_id"], result=result,
                        recorded_at_utc=_utc(source_leg.get("events", [{}])[-1].get("at")
                                             if source_leg.get("events") else item["placed_at_utc"],
                                             "leg result timestamp"),
                        actual_stat=_number(source_leg["actual"], "actual stat")
                            if source_leg.get("actual") not in (None, "") else None,
                    )
            latest_ticket = connection.execute(
                """SELECT result FROM ticket_result_events WHERE ticket_id=?
                ORDER BY event_id DESC LIMIT 1""", (ticket_id,)
            ).fetchone()
            result = str(item["result"] or "").upper()
            if latest_ticket and latest_ticket["result"] == "PENDING" and result in {"WON", "LOST", "PUSH", "VOID"}:
                record_ticket_result(
                    connection, ticket_id=ticket_id, result=result,
                    recorded_at_utc=_utc(item["settled_at"] or item["placed_at_utc"], "settledAt"),
                    returned_amount=_number(item["returned"], "returned")
                        if item["returned"] is not None else None,
                    note="Imported from browser ticket tracker backup.",
                )
            with connection:
                connection.execute(
                    "INSERT OR IGNORE INTO browser_ticket_imports(external_ticket_id,ticket_id,imported_at_utc) VALUES(?,?,?)",
                    (item["external_id"], ticket_id, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")),
                )
            report["imported"] += 1
            report["ticket_ids"].append(ticket_id)
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError) as exc:
            report["rejected"].append({"index": index, "external_id": raw.get("id") if isinstance(raw, dict) else None,
                                       "reason": str(exc)})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import an offline browser ticket backup into the private NHL ticket ledger.")
    parser.add_argument("--input", required=True, help="Path to nhl-ticket-tracker-backup.json")
    parser.add_argument("--database", default="data/private/ticket_tracking.sqlite3")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        db = connect(args.database)
        try:
            report = import_backup(db, payload)
        finally:
            db.close()
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
