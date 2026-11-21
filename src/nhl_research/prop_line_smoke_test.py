"""One-request, read-only PropLine NHL API connectivity and schema probe.

This probe never stores the API key or raw odds. It reports only response
shape, coverage counts, identity availability, and quota headers.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE_URL = "https://api.prop-line.com/v1/sports/hockey_nhl/odds"
MARKETS = ("player_shots_on_goal", "goalie_saves")
TIMEOUT_SECONDS = 30


def _events(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        events = payload
    elif isinstance(payload, dict) and isinstance(payload.get("events"), list):
        events = payload["events"]
    elif isinstance(payload, dict) and isinstance(payload.get("data"), list):
        events = payload["data"]
    elif isinstance(payload, dict) and "id" in payload:
        events = [payload]
    else:
        raise ValueError("Unexpected PropLine odds response: expected event list or event object.")
    if any(not isinstance(event, dict) for event in events):
        raise ValueError("PropLine response contains a non-object event.")
    return events


def inspect_payload(payload: Any, headers: dict[str, str] | None = None) -> dict[str, Any]:
    events = _events(payload)
    books: set[str] = set()
    market_counts: Counter[str] = Counter()
    player_ids: set[str] = set()
    outcomes_seen = 0
    missing_player_ids = 0
    malformed_outcomes = 0
    player_id_prefixes: Counter[str] = Counter()
    player_id_suffix_formats: Counter[str] = Counter()
    numeric_player_id_suffixes: set[str] = set()
    event_identity_records: list[dict[str, Any]] = []
    event_identity_complete = 0
    event_fields: set[str] = set()
    bookmaker_fields: set[str] = set()
    market_fields: set[str] = set()
    outcome_fields: set[str] = set()
    outcome_shapes: Counter[str] = Counter()
    player_id_presence_by_market: Counter[str] = Counter()
    outcome_name_counts: Counter[str] = Counter()
    price_present = 0
    point_present = 0
    outcome_id_present = 0
    book_outcome_id_present = 0
    market_update_present = 0

    for event in events:
        event_fields.update(str(key) for key in event)
        if all(event.get(field) not in (None, "") for field in
               ("id", "home_team", "away_team", "commence_time")):
            event_identity_complete += 1
        event_identity_records.append({
            "provider_event_id": event.get("id"),
            "home_team": event.get("home_team"),
            "away_team": event.get("away_team"),
            "commence_time": event.get("commence_time"),
            "home_team_id_present": event.get("home_team_id") not in (None, ""),
            "away_team_id_present": event.get("away_team_id") not in (None, ""),
        })
        bookmakers = event.get("bookmakers", [])
        if not isinstance(bookmakers, list):
            raise ValueError("PropLine event bookmakers field must be an array.")
        for bookmaker in bookmakers:
            if not isinstance(bookmaker, dict):
                raise ValueError("PropLine bookmaker entry must be an object.")
            bookmaker_fields.update(str(key) for key in bookmaker)
            book_key = bookmaker.get("key")
            if isinstance(book_key, str) and book_key:
                books.add(book_key)
            markets = bookmaker.get("markets", [])
            if not isinstance(markets, list):
                raise ValueError("PropLine bookmaker markets field must be an array.")
            for market in markets:
                if not isinstance(market, dict):
                    raise ValueError("PropLine market entry must be an object.")
                market_fields.update(str(field) for field in market)
                key = market.get("key")
                if key not in MARKETS:
                    continue
                market_counts[key] += 1
                if market.get("last_update") not in (None, ""):
                    market_update_present += 1
                outcomes = market.get("outcomes", [])
                if not isinstance(outcomes, list):
                    raise ValueError("PropLine outcomes field must be an array.")
                for outcome in outcomes:
                    outcomes_seen += 1
                    if not isinstance(outcome, dict):
                        malformed_outcomes += 1
                        continue
                    outcome_fields.update(str(field) for field in outcome)
                    name = outcome.get("name")
                    if isinstance(name, str):
                        outcome_name_counts[name] += 1
                    if outcome.get("price") is not None:
                        price_present += 1
                    if outcome.get("point") is not None:
                        point_present += 1
                    if outcome.get("outcome_id") not in (None, ""):
                        outcome_id_present += 1
                    if outcome.get("book_outcome_id") not in (None, ""):
                        book_outcome_id_present += 1
                    player_id = outcome.get("player_id")
                    if isinstance(player_id, str) and player_id.strip():
                        player_id = player_id.strip()
                        player_ids.add(player_id)
                        player_id_presence_by_market[key] += 1
                        prefix = player_id.split(":", 1)[0] if ":" in player_id else "unprefixed"
                        player_id_prefixes[prefix] += 1
                        suffix = player_id.split(":", 1)[1] if ":" in player_id else player_id
                        player_id_suffix_formats["numeric" if suffix.isdigit() else "non_numeric"] += 1
                        if suffix.isdigit():
                            numeric_player_id_suffixes.add(suffix)
                    else:
                        missing_player_ids += 1
                    shape = "two_way_with_point" if outcome.get("point") is not None else "no_point"
                    outcome_shapes[shape] += 1

    quota_headers = headers or {}
    supported = sum(market_counts.values())
    return {
        "captured_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "endpoint": BASE_URL,
        "requested_markets": list(MARKETS),
        "response_shape": "event_list",
        "events_returned": len(events),
        "events_with_complete_identity": event_identity_complete,
        "event_identity_records": event_identity_records,
        "schema_fields": {
            "event": sorted(event_fields),
            "bookmaker": sorted(bookmaker_fields),
            "market": sorted(market_fields),
            "outcome": sorted(outcome_fields),
        },
        "bookmaker_keys": sorted(books),
        "bookmaker_count": len(books),
        "market_rows_by_key": dict(sorted(market_counts.items())),
        "requested_market_rows": supported,
        "outcomes_seen": outcomes_seen,
        "unique_nonempty_player_ids": len(player_ids),
        "missing_player_id_outcomes": missing_player_ids,
        "player_id_prefix_counts": dict(sorted(player_id_prefixes.items())),
        "player_id_suffix_formats": dict(sorted(player_id_suffix_formats.items())),
        "numeric_player_id_suffixes": sorted(numeric_player_id_suffixes, key=int),
        "player_id_presence_by_market": dict(sorted(player_id_presence_by_market.items())),
        "outcome_name_counts": dict(sorted(outcome_name_counts.items())),
        "outcome_shapes": dict(sorted(outcome_shapes.items())),
        "price_present_outcomes": price_present,
        "point_present_outcomes": point_present,
        "outcome_id_present_outcomes": outcome_id_present,
        "book_outcome_id_present_outcomes": book_outcome_id_present,
        "markets_with_last_update": market_update_present,
        "malformed_outcomes": malformed_outcomes,
        "quota": {
            "daily_limit": quota_headers.get("X-Daily-Limit"),
            "daily_used": quota_headers.get("X-Daily-Used"),
            "daily_remaining": quota_headers.get("X-Daily-Remaining"),
            "daily_reset_epoch": quota_headers.get("X-Daily-Reset"),
        },
        "status": "API_CONNECTED_MARKETS_PRESENT" if supported else "API_CONNECTED_NO_MARKETS_IN_RESPONSE",
        "betting_status": "NO_BET",
        "limitations": [
            "This is a read-only connectivity/schema probe, not a production odds archive.",
            "No raw odds, credentials, player names, or prices are written to the report.",
            "Event identity records contain provider event IDs, team labels, and start times only; they are not NHL game IDs.",
            "Schema field inventories and value-presence counts are emitted without odds or player names; numeric NHL player ID suffixes are included for canonical-ID overlap validation.",
            "Missing player IDs are not repaired by matching names.",
            "The probe does not map provider event IDs to NHL game IDs or authorize model comparisons.",
            "Free-tier historical line movement and prop resolution are not assumed available.",
        ],
    }


def run_probe(api_key: str) -> dict[str, Any]:
    if not api_key or not api_key.strip():
        raise ValueError("PROPLINE_API_KEY is not configured.")
    response = requests.get(
        BASE_URL,
        params={"markets": ",".join(MARKETS), "includeBookIds": "true"},
        headers={"X-API-Key": api_key.strip(), "Accept": "application/json"},
        timeout=TIMEOUT_SECONDS,
    )
    if response.status_code == 401:
        raise RuntimeError("PropLine rejected the API key (HTTP 401). Check the PROPLINE_API_KEY repository secret.")
    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After", "not provided")
        raise RuntimeError(f"PropLine rate limit reached (HTTP 429); Retry-After={retry_after}. No retry was attempted.")
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("PropLine returned a non-JSON response.") from exc
    report = inspect_payload(payload, dict(response.headers))
    report["http_status"] = response.status_code
    report["provider_missing_markets_header"] = response.headers.get("X-PropLine-Missing-Markets")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe PropLine NHL player-prop API without storing raw odds.")
    parser.add_argument("--report", default="data/processed/prop_line_api_probe_report.json")
    args = parser.parse_args()
    report = run_probe(os.environ.get("PROPLINE_API_KEY", ""))
    destination = Path(args.report)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("PropLine NHL API probe complete.")
    for key in ("http_status", "status", "events_returned", "bookmaker_count",
                "market_rows_by_key", "outcomes_seen", "unique_nonempty_player_ids",
                "missing_player_id_outcomes", "player_id_prefix_counts",
                "player_id_presence_by_market", "outcome_shapes", "schema_fields", "quota"):
        print(f"{key}: {report.get(key)}")
    print("No raw odds were archived and no betting recommendation was generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
