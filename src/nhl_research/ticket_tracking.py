"""Append-only tracking for manually placed NHL tickets and their outcomes.

This database is intended for user-entered records only. It does not place bets,
connect to sportsbook accounts, or feed outcomes back into model training.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    placed_at_utc TEXT NOT NULL,
    sportsbook TEXT NOT NULL,
    ticket_type TEXT NOT NULL CHECK(ticket_type IN ('SINGLE','SAME_GAME_PARLAY','MULTI_GAME_PARLAY')),
    accepted_total_decimal_odds REAL NOT NULL CHECK(accepted_total_decimal_odds > 1),
    stake REAL NOT NULL CHECK(stake > 0),
    currency TEXT NOT NULL DEFAULT 'CAD',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS legs (
    leg_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL REFERENCES tickets(ticket_id),
    game_id TEXT NOT NULL,
    game_date TEXT NOT NULL,
    player_id TEXT NOT NULL,
    player_name TEXT NOT NULL,
    market TEXT NOT NULL,
    line REAL NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('OVER','UNDER','YES','NO')),
    accepted_american_odds INTEGER,
    accepted_decimal_odds REAL,
    model_probability REAL CHECK(model_probability IS NULL OR (model_probability >= 0 AND model_probability <= 1)),
    model_version TEXT,
    recommendation_id TEXT,
    closing_line REAL,
    closing_american_odds INTEGER,
    closing_observed_at_utc TEXT,
    created_at_utc TEXT NOT NULL,
    UNIQUE(ticket_id, leg_id)
);
CREATE TABLE IF NOT EXISTS leg_result_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    leg_id TEXT NOT NULL REFERENCES legs(leg_id),
    recorded_at_utc TEXT NOT NULL,
    result TEXT NOT NULL CHECK(result IN ('PENDING','WON','LOST','PUSH','VOID')),
    actual_stat REAL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ticket_result_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL REFERENCES tickets(ticket_id),
    recorded_at_utc TEXT NOT NULL,
    result TEXT NOT NULL CHECK(result IN ('PENDING','WON','LOST','PUSH','VOID')),
    returned_amount REAL CHECK(returned_amount IS NULL OR returned_amount >= 0),
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_legs_ticket ON legs(ticket_id);
CREATE INDEX IF NOT EXISTS idx_leg_results_latest ON leg_result_events(leg_id, event_id);
CREATE INDEX IF NOT EXISTS idx_ticket_results_latest ON ticket_result_events(ticket_id, event_id);
CREATE TRIGGER IF NOT EXISTS tickets_no_update BEFORE UPDATE ON tickets
BEGIN SELECT RAISE(ABORT, 'ticket records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS tickets_no_delete BEFORE DELETE ON tickets
BEGIN SELECT RAISE(ABORT, 'ticket records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS legs_no_update BEFORE UPDATE ON legs
BEGIN SELECT RAISE(ABORT, 'leg records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS legs_no_delete BEFORE DELETE ON legs
BEGIN SELECT RAISE(ABORT, 'leg records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS leg_results_no_update BEFORE UPDATE ON leg_result_events
BEGIN SELECT RAISE(ABORT, 'result events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS leg_results_no_delete BEFORE DELETE ON leg_result_events
BEGIN SELECT RAISE(ABORT, 'result events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS ticket_results_no_update BEFORE UPDATE ON ticket_result_events
BEGIN SELECT RAISE(ABORT, 'result events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS ticket_results_no_delete BEFORE DELETE ON ticket_result_events
BEGIN SELECT RAISE(ABORT, 'result events are append-only'); END;
"""

VALID_RESULTS = {"PENDING", "WON", "LOST", "PUSH", "VOID"}
VALID_TYPES = {"SINGLE", "SAME_GAME_PARLAY", "MULTI_GAME_PARLAY"}


def _utc(value: str, field: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC (Z or +00:00).")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _positive_number(value: Any, field: str, minimum: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be numeric.") from exc
    if not math.isfinite(number) or number <= minimum:
        raise ValueError(f"{field} must be greater than {minimum}.")
    return number


def connect(database_path: str | Path) -> sqlite3.Connection:
    """Open a private/local tracking database and ensure its schema exists."""
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)
    return connection


def add_ticket(connection: sqlite3.Connection, *, sportsbook: str, ticket_type: str,
               accepted_total_decimal_odds: float, stake: float,
               legs: list[dict[str, Any]], placed_at_utc: str,
               currency: str = "CAD", notes: str = "",
               ticket_id: str | None = None) -> str:
    """Append a placed ticket and its legs atomically; no bet is placed by this function."""
    ticket_type = str(ticket_type).strip().upper()
    if ticket_type not in VALID_TYPES:
        raise ValueError("ticket_type must be SINGLE, SAME_GAME_PARLAY, or MULTI_GAME_PARLAY.")
    if not sportsbook.strip() or not currency.strip():
        raise ValueError("sportsbook and currency are required.")
    if not isinstance(legs, list) or not legs:
        raise ValueError("At least one ticket leg is required.")
    if ticket_type == "SINGLE" and len(legs) != 1:
        raise ValueError("SINGLE tickets must contain exactly one leg.")
    odds = _positive_number(accepted_total_decimal_odds, "accepted_total_decimal_odds", 1.0)
    stake_value = _positive_number(stake, "stake")
    placed = _utc(placed_at_utc, "placed_at_utc")
    ticket_id = str(ticket_id or uuid.uuid4())
    if connection.execute("SELECT 1 FROM tickets WHERE ticket_id=?", (ticket_id,)).fetchone():
        raise ValueError(f"Ticket ID already exists: {ticket_id}")
    prepared: list[dict[str, Any]] = []
    for index, leg in enumerate(legs, start=1):
        required = ("game_id", "game_date", "player_id", "player_name", "market", "line", "side")
        missing = [key for key in required if leg.get(key) is None or str(leg.get(key)).strip() == ""]
        if missing:
            raise ValueError(f"Leg {index} is missing required fields: {', '.join(missing)}.")
        side = str(leg["side"]).strip().upper()
        if side not in {"OVER", "UNDER", "YES", "NO"}:
            raise ValueError(f"Leg {index}: side must be OVER, UNDER, YES, or NO.")
        probability = leg.get("model_probability")
        if probability is not None:
            probability = float(probability)
            if not math.isfinite(probability) or not 0 <= probability <= 1:
                raise ValueError(f"Leg {index}: model_probability must be between 0 and 1.")
        decimal = leg.get("accepted_decimal_odds")
        if decimal is not None:
            decimal = _positive_number(decimal, f"Leg {index} accepted_decimal_odds", 1.0)
        prepared.append({
            "leg_id": str(uuid.uuid4()), "game_id": str(leg["game_id"]).strip(),
            "game_date": str(leg["game_date"]).strip(), "player_id": str(leg["player_id"]).strip(),
            "player_name": str(leg["player_name"]).strip(), "market": str(leg["market"]).strip(),
            "line": float(leg["line"]), "side": side,
            "accepted_american_odds": leg.get("accepted_american_odds"),
            "accepted_decimal_odds": decimal, "model_probability": probability,
            "model_version": leg.get("model_version"), "recommendation_id": leg.get("recommendation_id"),
            "closing_line": leg.get("closing_line"), "closing_american_odds": leg.get("closing_american_odds"),
            "closing_observed_at_utc": _utc(leg["closing_observed_at_utc"], "closing_observed_at_utc")
                if leg.get("closing_observed_at_utc") else None,
            "created_at_utc": placed,
        })
    if ticket_type == "SAME_GAME_PARLAY" and len({x["game_id"] for x in prepared}) != 1:
        raise ValueError("SAME_GAME_PARLAY legs must all belong to the same game_id.")
    if ticket_type == "MULTI_GAME_PARLAY" and len({x["game_id"] for x in prepared}) < 2:
        raise ValueError("MULTI_GAME_PARLAY must include at least two distinct games.")
    with connection:
        connection.execute(
            """INSERT INTO tickets(ticket_id,placed_at_utc,sportsbook,ticket_type,
            accepted_total_decimal_odds,stake,currency,notes) VALUES(?,?,?,?,?,?,?,?)""",
            (ticket_id, placed, sportsbook.strip(), ticket_type, odds, stake_value, currency.strip(), notes))
        for leg in prepared:
            fields = list(leg)
            connection.execute(
                f"INSERT INTO legs({','.join(fields)},ticket_id) VALUES({','.join('?' for _ in fields)},?)",
                [leg[field] for field in fields] + [ticket_id])
            connection.execute(
                "INSERT INTO leg_result_events(leg_id,recorded_at_utc,result) VALUES(?,?,'PENDING')",
                (leg["leg_id"], placed))
        connection.execute(
            "INSERT INTO ticket_result_events(ticket_id,recorded_at_utc,result) VALUES(?,?,'PENDING')",
            (ticket_id, placed))
    return ticket_id


def record_leg_result(connection: sqlite3.Connection, *, leg_id: str, result: str,
                      recorded_at_utc: str, actual_stat: float | None = None,
                      note: str = "") -> int:
    result = result.strip().upper()
    if result not in VALID_RESULTS:
        raise ValueError("result must be PENDING, WON, LOST, PUSH, or VOID.")
    if connection.execute("SELECT 1 FROM legs WHERE leg_id=?", (leg_id,)).fetchone() is None:
        raise ValueError(f"Unknown leg_id: {leg_id}")
    with connection:
        cursor = connection.execute(
            """INSERT INTO leg_result_events(leg_id,recorded_at_utc,result,actual_stat,note)
            VALUES(?,?,?,?,?)""",
            (leg_id, _utc(recorded_at_utc, "recorded_at_utc"), result, actual_stat, note))
    return int(cursor.lastrowid)


def record_ticket_result(connection: sqlite3.Connection, *, ticket_id: str, result: str,
                         recorded_at_utc: str, returned_amount: float | None = None,
                         note: str = "") -> int:
    """Record the sportsbook's final ticket settlement and actual returned amount."""
    result = result.strip().upper()
    if result not in VALID_RESULTS - {"PENDING"}:
        raise ValueError("Final ticket result must be WON, LOST, PUSH, or VOID.")
    if connection.execute("SELECT 1 FROM tickets WHERE ticket_id=?", (ticket_id,)).fetchone() is None:
        raise ValueError(f"Unknown ticket_id: {ticket_id}")
    if returned_amount is not None:
        returned_amount = float(returned_amount)
        if not math.isfinite(returned_amount) or returned_amount < 0:
            raise ValueError("returned_amount must be a finite non-negative amount.")
    with connection:
        cursor = connection.execute(
            """INSERT INTO ticket_result_events(ticket_id,recorded_at_utc,result,returned_amount,note)
            VALUES(?,?,?,?,?)""",
            (ticket_id, _utc(recorded_at_utc, "recorded_at_utc"), result, returned_amount, note))
    return int(cursor.lastrowid)


def build_report(connection: sqlite3.Connection) -> dict[str, Any]:
    """Summarize settled tickets and latest leg outcomes without changing model weights."""
    tickets = connection.execute("""
        SELECT t.*, r.result, r.returned_amount
        FROM tickets t JOIN ticket_result_events r ON r.event_id=(
            SELECT MAX(event_id) FROM ticket_result_events WHERE ticket_id=t.ticket_id)
        WHERE r.result IN ('WON','LOST','PUSH','VOID')
        ORDER BY t.placed_at_utc
    """).fetchall()
    legs = connection.execute("""
        SELECT l.*, r.result FROM legs l JOIN leg_result_events r ON r.event_id=(
            SELECT MAX(event_id) FROM leg_result_events WHERE leg_id=l.leg_id)
    """).fetchall()
    settled = [row for row in tickets if row["returned_amount"] is not None]
    total_stake = sum(float(row["stake"]) for row in settled)
    total_return = sum(float(row["returned_amount"]) for row in settled)
    by_type: dict[str, dict[str, Any]] = {}
    for row in settled:
        item = by_type.setdefault(row["ticket_type"], {"settled_tickets": 0, "stake": 0.0, "returned": 0.0})
        item["settled_tickets"] += 1
        item["stake"] += float(row["stake"])
        item["returned"] += float(row["returned_amount"])
    for item in by_type.values():
        item["net"] = item["returned"] - item["stake"]
        item["roi"] = item["net"] / item["stake"] if item["stake"] else None
    leg_counts = {result: sum(row["result"] == result for row in legs) for result in sorted(VALID_RESULTS)}

    # Group only final leg outcomes. Pushes and voids are visible but excluded
    # from hit-rate and Brier-score denominators.
    market_side: dict[str, dict[str, Any]] = {}
    for row in legs:
        result = row["result"]
        if result not in {"WON", "LOST", "PUSH", "VOID"}:
            continue
        key = f'{row["market"]}|{row["side"]}'
        item = market_side.setdefault(key, {
            "market": row["market"], "side": row["side"], "settled_legs": 0,
            "won": 0, "lost": 0, "push": 0, "void": 0,
            "decisive_legs": 0, "hit_rate": None,
            "model_probability_count": 0, "mean_model_probability": None,
            "brier_score": None, "_probability_sum": 0.0, "_brier_sum": 0.0,
        })
        item["settled_legs"] += 1
        item[result.lower()] += 1
        if result in {"WON", "LOST"}:
            item["decisive_legs"] += 1
            if row["model_probability"] is not None:
                probability = float(row["model_probability"])
                outcome = 1.0 if result == "WON" else 0.0
                item["model_probability_count"] += 1
                item["_probability_sum"] += probability
                item["_brier_sum"] += (probability - outcome) ** 2
    for item in market_side.values():
        decisive = item["decisive_legs"]
        if decisive:
            item["hit_rate"] = item["won"] / decisive
        probability_count = item["model_probability_count"]
        if probability_count:
            item["mean_model_probability"] = item["_probability_sum"] / probability_count
            item["brier_score"] = item["_brier_sum"] / probability_count
        del item["_probability_sum"]
        del item["_brier_sum"]

    return {
        "status": "TRACKING_ONLY",
        "ticket_count": connection.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
        "leg_count": len(legs),
        "settled_ticket_count": len(tickets),
        "settled_tickets_with_return_data": len(settled),
        "ticket_results": {result: sum(row["result"] == result for row in tickets)
                           for result in ("WON", "LOST", "PUSH", "VOID")},
        "leg_results": leg_counts,
        "by_market_side": market_side,
        "stake_with_return_data": total_stake,
        "returned_amount": total_return,
        "net": total_return - total_stake,
        "roi": (total_return - total_stake) / total_stake if total_stake else None,
        "by_ticket_type": by_type,
        "limitations": [
            "Only manually entered placed tickets and user-recorded settlements are included.",
            "ROI is calculated only for settled tickets with an explicitly recorded returned_amount.",
            "Parlay settlement is taken from the sportsbook's ticket result; leg probabilities are not multiplied.",
            "Push and void handling follows the recorded sportsbook ticket settlement and return.",
            "This report does not generate recommendations, place bets, or update model parameters.",
            "Closing-line value and probability calibration require additional timestamped market and prediction records.",
        ],
        "betting_status": "NO_BET",
    }


def _load_json(path: str) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read valid JSON input from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("JSON input must contain an object.")
    return value


def _write_json(path: str, value: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ticket_template() -> dict[str, Any]:
    return {
        "sportsbook": "Bet365",
        "ticket_type": "SINGLE",
        "accepted_total_decimal_odds": 1.90,
        "stake": 10.00,
        "currency": "CAD",
        "placed_at_utc": "2026-11-26T16:00:00Z",
        "notes": "",
        "legs": [{
            "game_id": "REPLACE_WITH_NHL_GAME_ID",
            "game_date": "2026-11-26",
            "player_id": "REPLACE_WITH_NHL_PLAYER_ID",
            "player_name": "REPLACE_WITH_PLAYER_NAME",
            "market": "player_shots_on_goal",
            "line": 2.5,
            "side": "OVER",
            "accepted_american_odds": -110,
            "accepted_decimal_odds": 1.91,
            "model_probability": None,
            "model_version": None,
            "recommendation_id": None
        }]
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Track manually placed NHL tickets and results. This tool never places bets."
    )
    parser.add_argument("--database", default="data/private/ticket_tracking.sqlite3",
                        help="Local private database path (default: data/private/ticket_tracking.sqlite3).")
    commands = parser.add_subparsers(dest="command", required=True)

    template = commands.add_parser("template", help="Write a starter ticket JSON file.")
    template.add_argument("--output", default="data/private/new_ticket.json")

    add = commands.add_parser("add-ticket", help="Record a ticket from a completed JSON input file.")
    add.add_argument("--input", required=True, help="Path to the ticket JSON file.")

    settle_ticket = commands.add_parser("settle-ticket", help="Record the sportsbook's final ticket settlement.")
    settle_ticket.add_argument("--ticket-id", required=True)
    settle_ticket.add_argument("--result", required=True, choices=("WON", "LOST", "PUSH", "VOID"))
    settle_ticket.add_argument("--returned-amount", type=float,
                               help="Total amount returned, including stake; enter 0 for a loss.")
    settle_ticket.add_argument("--recorded-at-utc", required=True)
    settle_ticket.add_argument("--note", default="")

    settle_leg = commands.add_parser("settle-leg", help="Append an individual leg result.")
    settle_leg.add_argument("--leg-id", required=True)
    settle_leg.add_argument("--result", required=True, choices=tuple(sorted(VALID_RESULTS)))
    settle_leg.add_argument("--recorded-at-utc", required=True)
    settle_leg.add_argument("--actual-stat", type=float)
    settle_leg.add_argument("--note", default="")

    commands.add_parser("report", help="Print a summary of tracked tickets and results.")
    args = parser.parse_args(argv)

    if args.command == "template":
        _write_json(args.output, _ticket_template())
        print(f"Starter ticket template written to {args.output}")
        print("Replace the example values with the details from a ticket you have already placed.")
        return 0

    connection = connect(args.database)
    try:
        if args.command == "add-ticket":
            payload = _load_json(args.input)
            try:
                ticket_id = add_ticket(connection, **payload)
            except TypeError as exc:
                raise ValueError(
                    "Ticket JSON contains unsupported or misspelled fields, or is missing required fields."
                ) from exc
            leg_ids = [row["leg_id"] for row in connection.execute(
                "SELECT leg_id FROM legs WHERE ticket_id=? ORDER BY rowid", (ticket_id,)).fetchall()]
            print(json.dumps({"ticket_id": ticket_id, "leg_ids": leg_ids, "status": "RECORDED"}, indent=2))
        elif args.command == "settle-ticket":
            event_id = record_ticket_result(
                connection, ticket_id=args.ticket_id, result=args.result,
                recorded_at_utc=args.recorded_at_utc,
                returned_amount=args.returned_amount, note=args.note)
            print(json.dumps({"ticket_id": args.ticket_id, "event_id": event_id, "status": "RECORDED"}, indent=2))
        elif args.command == "settle-leg":
            event_id = record_leg_result(
                connection, leg_id=args.leg_id, result=args.result,
                recorded_at_utc=args.recorded_at_utc, actual_stat=args.actual_stat, note=args.note)
            print(json.dumps({"leg_id": args.leg_id, "event_id": event_id, "status": "RECORDED"}, indent=2))
        else:
            report = build_report(connection)
            _write_json("data/private/ticket_tracking_report.json", report)
            print(json.dumps(report, indent=2, sort_keys=True))
            print("Tracking only; no betting recommendations generated. Betting status: NO_BET")
    except (ValueError, sqlite3.IntegrityError) as exc:
        parser.error(str(exc))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
