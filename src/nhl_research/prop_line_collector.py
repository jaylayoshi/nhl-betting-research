"""Collect a single authorized PropLine NHL pregame player-prop snapshot.

This is an isolated, read-only collector. It does not place bets, infer missing
quotes, use paid history endpoints, or commit odds to the repository. Only
conventional sportsbook Over/Under quotes with explicit player IDs, numeric
half-point lines, prices, and source timestamps are normalized.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from nhl_research.prop_line_event_reconciliation import reconcile_events

BASE_URL = "https://api.prop-line.com/v1/sports/hockey_nhl/odds"
MARKETS = {"player_shots_on_goal": "player_sog", "goalie_saves": "player_saves"}
# Explicit allowlist: exclude pick'em/DFS products and exchanges from American-odds
# comparisons. A book not on this list is reported as excluded, not guessed.
CONVENTIONAL_BOOKS = {
    # NHL player-prop books documented by PropLine. Caesars, bet365, and Circa
    # are retained when returned by an entitled API plan; the collector does
    # not assume that any particular subscription tier includes them.
    "ballybet", "bet365", "betmgm", "betparx", "bovada", "caesars",
    "circa", "draftkings", "fanatics", "fanduel", "hardrock",
    "pinnacle", "betrivers", "thescorebet", "tonybet", "unibet",
}
TIMEOUT_SECONDS = 30
OUTPUT_FIELDS = [
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
    "player_id", "player_name", "market_type", "line", "side", "american_odds",
    "source_url", "source_record_id", "captured_at_utc", "provider_event_id",
    "provider_market_key", "provider_outcome_id", "book_outcome_id",
]


def _utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is missing.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} is not ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly be UTC.")
    return parsed.astimezone(timezone.utc)


def _side(outcome: dict[str, Any]) -> str | None:
    value = outcome.get("side")
    if not isinstance(value, str) or value.strip().casefold() not in {"over", "under"}:
        value = outcome.get("name")
    if isinstance(value, str) and value.strip().casefold() in {"over", "under"}:
        return value.strip().upper()
    return None


def _line(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or not math.isclose(number * 2, round(number * 2), abs_tol=1e-9):
        return None
    return number


def _american_price(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or not number.is_integer() or number == 0:
        return None
    return int(number)


def _player_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"nhl:(\d+)", value.strip())
    return match.group(1) if match else None


def _source_timestamp(outcome: dict[str, Any], market: dict[str, Any]) -> str | None:
    # Prefer quote-specific provider timestamps. Market last_update is an
    # acceptable fallback only when the provider does not supply one per outcome.
    for value in (outcome.get("book_updated_at"), outcome.get("last_change_at"), market.get("last_update")):
        if value not in (None, ""):
            try:
                return _utc(value, "quote timestamp").isoformat().replace("+00:00", "Z")
            except ValueError:
                return None
    return None


def _record_id(captured_at: str, provider_event_id: str, book_key: str,
               market_key: str, player_id: str, line: float, side: str,
               outcome: dict[str, Any]) -> str:
    identity = "|".join([
        captured_at, provider_event_id, book_key, market_key, player_id,
        str(line), side, str(outcome.get("outcome_id") or ""),
        str(outcome.get("book_outcome_id") or ""),
    ])
    return "prop-line:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


def collect_observations(payload: Any, schedule_rows: list[dict[str, str]],
                         captured_at: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize eligible quotes; unsupported or ambiguous records fail closed."""
    if isinstance(payload, dict):
        events = payload.get("events", payload.get("data"))
    else:
        events = payload
    if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
        raise ValueError("PropLine response must contain an event list.")
    captured = _utc(captured_at or datetime.now(timezone.utc).isoformat(), "captured_at_utc")
    captured_text = captured.isoformat().replace("+00:00", "Z")
    mappings = reconcile_events(events, schedule_rows)
    mapping_by_id = {row["provider_event_id"]: row for row in mappings}

    counts = {
        "events_received": len(events), "events_reconciled": len(mappings),
        "books_seen": 0, "eligible_book_quote_rows": 0,
        "excluded_book_quote_rows": 0, "unsupported_market_rows": 0,
        "excluded_outcome_rows": 0, "missing_player_id_rows": 0,
        "missing_quote_timestamp_rows": 0, "invalid_price_rows": 0,
        "invalid_line_rows": 0, "invalid_side_rows": 0,
        "quotes_at_or_after_event_start": 0,
        "identical_duplicate_quote_rows": 0,
    }
    observations: list[dict[str, Any]] = []
    seen_snapshots: set[tuple[str, ...]] = set()
    seen_record_ids: set[str] = set()
    books_seen: set[str] = set()
    excluded_book_keys: set[str] = set()

    for event in events:
        provider_event_id = str(event["id"])
        game = mapping_by_id[provider_event_id]
        for bookmaker in event.get("bookmakers", []) or []:
            if not isinstance(bookmaker, dict):
                raise ValueError("PropLine bookmaker entry is not an object.")
            book_key = bookmaker.get("key")
            if not isinstance(book_key, str) or not book_key.strip():
                continue
            book_key = book_key.strip().casefold()
            books_seen.add(book_key)
            allowed = book_key in CONVENTIONAL_BOOKS
            for market in bookmaker.get("markets", []) or []:
                if not isinstance(market, dict):
                    raise ValueError("PropLine market entry is not an object.")
                market_key = market.get("key")
                if market_key not in MARKETS:
                    counts["unsupported_market_rows"] += 1
                    continue
                for outcome in market.get("outcomes", []) or []:
                    if not isinstance(outcome, dict):
                        counts["excluded_outcome_rows"] += 1
                        continue
                    if not allowed:
                        counts["excluded_book_quote_rows"] += 1
                        excluded_book_keys.add(book_key)
                        continue
                    player_id = _player_id(outcome.get("player_id"))
                    if not player_id:
                        counts["missing_player_id_rows"] += 1
                        continue
                    line = _line(outcome.get("point"))
                    if line is None:
                        counts["invalid_line_rows"] += 1
                        continue
                    side = _side(outcome)
                    if side is None:
                        counts["invalid_side_rows"] += 1
                        continue
                    price = _american_price(outcome.get("price"))
                    if price is None:
                        counts["invalid_price_rows"] += 1
                        continue
                    observed = _source_timestamp(outcome, market)
                    if observed is None:
                        counts["missing_quote_timestamp_rows"] += 1
                        continue
                    observed_dt = _utc(observed, "quote timestamp")
                    event_start_dt = _utc(game["event_start_utc"], "event_start_utc")
                    if observed_dt >= event_start_dt or observed_dt > captured:
                        counts["quotes_at_or_after_event_start"] += 1
                        continue
                    player_name = outcome.get("description") or outcome.get("player_name") or market.get("description")
                    if not isinstance(player_name, str) or not player_name.strip():
                        counts["excluded_outcome_rows"] += 1
                        continue
                    source_id = _record_id(captured_text, provider_event_id, book_key,
                                           market_key, player_id, line, side, outcome)
                    if source_id in seen_record_ids:
                        raise ValueError("Duplicate generated PropLine source_record_id.")
                    seen_record_ids.add(source_id)
                    snapshot_key = (observed, book_key, game["game_id"], player_id,
                                    MARKETS[market_key], str(line), side)
                    observation = {
                        "observed_at_utc": observed,
                        "event_start_utc": game["event_start_utc"],
                        "sportsbook": book_key,
                        "game_id": game["game_id"],
                        "game_date": game["game_date"],
                        "player_id": player_id,
                        "player_name": player_name.strip(),
                        "market_type": MARKETS[market_key],
                        "line": line,
                        "side": side,
                        "american_odds": price,
                        "source_url": BASE_URL,
                        "source_record_id": source_id,
                        "captured_at_utc": captured_text,
                        "provider_event_id": provider_event_id,
                        "provider_market_key": market_key,
                        "provider_outcome_id": outcome.get("outcome_id") or "",
                        "book_outcome_id": outcome.get("book_outcome_id") or "",
                    }
                    if snapshot_key in seen_snapshots:
                        existing = next(
                            row for row in observations
                            if (
                                row["observed_at_utc"], row["sportsbook"], row["game_id"],
                                row["player_id"], row["market_type"], str(row["line"]), row["side"],
                            ) == snapshot_key
                        )
                        comparable_fields = ("player_name", "american_odds", "event_start_utc")
                        if any(existing[field] != observation[field] for field in comparable_fields):
                            raise ValueError(
                                "Conflicting duplicate sportsbook market-side quote in one capture."
                            )
                        counts["identical_duplicate_quote_rows"] += 1
                        continue
                    seen_snapshots.add(snapshot_key)
                    observations.append(observation)
                    counts["eligible_book_quote_rows"] += 1

    counts["books_seen"] = len(books_seen)
    counts["conventional_books_seen"] = sorted(books_seen & CONVENTIONAL_BOOKS)
    counts["excluded_book_keys"] = sorted(excluded_book_keys)
    report = {
        **counts,
        "captured_at_utc": captured_text,
        "status": "QUOTES_COLLECTED" if observations else "NO_ELIGIBLE_QUOTES",
        "betting_status": "NO_BET",
        "limitations": [
            "This is one forward-looking snapshot; it is not historical odds or closing-line data.",
            "Only allowlisted conventional sportsbooks and explicit Over/Under outcomes with numeric half-point lines are retained.",
            "Pick'em/DFS products and exchanges are excluded from conventional American-odds comparisons.",
            "Quotes without stable NHL player IDs, explicit lines, prices, sides, or provider timestamps are excluded.",
            "Provider event IDs are reconciled to NHL game IDs only by exact home/away team identity and UTC start time.",
            "No model comparison, edge qualification, pick, or bet is generated by collection.",
        ],
    }
    return observations, report


def _read_schedule(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _write_csv(path: str | Path, rows: list[dict[str, Any]]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def collect_from_api(schedule_csv: str | Path, output_csv: str | Path,
                     report_json: str | Path, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("PROPLINE_API_KEY")
    if not key:
        raise ValueError("PROPLINE_API_KEY is required; never pass or print it.")
    response = requests.get(
        BASE_URL,
        params={"markets": ",".join(MARKETS), "includeBookIds": "true"},
        headers={"X-API-Key": key, "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
    )
    if response.status_code in (401, 403):
        raise RuntimeError(f"PropLine authorization failed (HTTP {response.status_code}).")
    if response.status_code == 429:
        raise RuntimeError("PropLine rate limit reached (HTTP 429); no retry was attempted.")
    response.raise_for_status()
    observations, report = collect_observations(response.json(), _read_schedule(schedule_csv))
    _write_csv(output_csv, observations)
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "status": report["status"],
        "quote_rows": len(observations),
        "events_reconciled": report["events_reconciled"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect one PropLine NHL player-prop snapshot.")
    parser.add_argument("--schedule", default="data/processed/upcoming_schedule.csv")
    parser.add_argument("--output", default="data/processed/prop_line_market_observations.csv")
    parser.add_argument("--report", default="data/processed/prop_line_collector_report.json")
    args = parser.parse_args()
    result = collect_from_api(args.schedule, args.output, args.report)
    print("PropLine snapshot collection complete.")
    for name, value in result.items():
        print(f"{name}: {value}")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
