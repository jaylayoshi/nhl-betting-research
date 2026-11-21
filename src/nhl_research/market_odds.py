"""Validate immutable sportsbook odds observations and calculate market probabilities.

This module does not collect odds, infer missing prices, or create betting picks.
Every observation must carry its source and UTC observation timestamp.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REQUIRED_FIELDS = (
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id", "game_date",
    "player_id", "player_name", "market_type", "line", "side", "american_odds",
    "source_url", "source_record_id",
)
VALID_MARKETS = {"player_sog", "player_saves"}
VALID_SIDES = {"OVER", "UNDER"}


def _parse_utc(value: str, field: str, row_number: int) -> datetime:
    raw = (value or "").strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: {field} must be an ISO-8601 timestamp with UTC offset.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC (Z or +00:00).")
    return parsed.astimezone(timezone.utc)


def american_to_decimal(american_odds: int) -> float:
    """Convert American odds to decimal odds."""
    if isinstance(american_odds, bool) or american_odds == 0:
        raise ValueError("American odds must be a non-zero integer.")
    if american_odds > 0:
        return 1.0 + american_odds / 100.0
    return 1.0 + 100.0 / abs(american_odds)


def implied_probability(american_odds: int) -> float:
    """Return the raw break-even probability implied by American odds."""
    decimal = american_to_decimal(american_odds)
    return 1.0 / decimal


def _parse_odds(value: str, row_number: int) -> int:
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {row_number}: american_odds must be an integer.") from exc
    if not math.isfinite(numeric) or not numeric.is_integer() or numeric == 0:
        raise ValueError(f"Row {row_number}: american_odds must be a finite non-zero integer.")
    return int(numeric)


def audit_market_odds(input_csv: str | Path, output_csv: str | Path, report_json: str | Path) -> dict[str, Any]:
    """Validate market snapshots, pair two-way prices, and calculate no-vig prices."""
    source = Path(input_csv)
    if not source.is_file():
        raise FileNotFoundError(f"Market odds CSV not found: {source}")
    observations: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    seen_record_ids: set[str] = set()
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        headers = set(reader.fieldnames or [])
        missing = sorted(set(REQUIRED_FIELDS) - headers)
        if missing:
            raise ValueError("Market odds CSV is missing required columns: " + ", ".join(missing))
        for row_number, source_row in enumerate(reader, start=2):
            row = {field: (source_row.get(field) or "").strip() for field in REQUIRED_FIELDS}
            if not all(row[field] for field in REQUIRED_FIELDS):
                raise ValueError(f"Row {row_number}: all required market fields must be populated.")
            if not row["sportsbook"].strip():
                raise ValueError(f"Row {row_number}: sportsbook must be populated.")
            if not row["game_id"].strip() or not row["player_id"].strip():
                raise ValueError(f"Row {row_number}: game_id and player_id must be populated.")
            if not row["source_record_id"].strip():
                raise ValueError(f"Row {row_number}: source_record_id must be populated.")
            if row["source_record_id"] in seen_record_ids:
                raise ValueError(f"Row {row_number}: duplicate source_record_id.")
            seen_record_ids.add(row["source_record_id"])
            parsed_url = urlsplit(row["source_url"])
            if parsed_url.scheme != "https" or not parsed_url.netloc:
                raise ValueError(f"Row {row_number}: source_url must be a valid HTTPS URL.")
            observed_at = _parse_utc(row["observed_at_utc"], "observed_at_utc", row_number)
            event_start = _parse_utc(row["event_start_utc"], "event_start_utc", row_number)
            if observed_at >= event_start:
                raise ValueError(f"Row {row_number}: odds observation must precede event start.")
            if row["market_type"] not in VALID_MARKETS:
                raise ValueError(f"Row {row_number}: market_type must be one of {sorted(VALID_MARKETS)}.")
            side = row["side"].upper()
            if side not in VALID_SIDES:
                raise ValueError(f"Row {row_number}: side must be OVER or UNDER.")
            row["side"] = side
            try:
                line = float(row["line"])
            except ValueError as exc:
                raise ValueError(f"Row {row_number}: line must be numeric.") from exc
            if not math.isfinite(line) or line < 0 or not math.isclose(line * 2, round(line * 2), abs_tol=1e-9):
                raise ValueError(f"Row {row_number}: line must be a non-negative half-point increment.")
            odds = _parse_odds(row["american_odds"], row_number)
            key = (
                row["observed_at_utc"], row["sportsbook"].casefold(), row["game_id"],
                row["player_id"], row["market_type"], str(line), side,
            )
            if key in seen:
                raise ValueError(f"Row {row_number}: duplicate sportsbook market-side snapshot.")
            seen.add(key)
            row["line"] = line
            row["american_odds"] = odds
            row["decimal_odds"] = american_to_decimal(odds)
            row["implied_probability"] = implied_probability(odds)
            row["_group_key"] = (
                row["observed_at_utc"], row["event_start_utc"],
                row["sportsbook"].casefold(), row["game_id"], row["player_id"],
                row["market_type"], str(line),
            )
            observations.append(row)

    paired: dict[tuple[str, ...], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in observations:
        paired[row["_group_key"]][row["side"]] = row

    complete_pairs = 0
    incomplete_groups = 0
    for sides in paired.values():
        if "OVER" in sides and "UNDER" in sides:
            over_p = sides["OVER"]["implied_probability"]
            under_p = sides["UNDER"]["implied_probability"]
            total = over_p + under_p
            if total <= 0 or not math.isfinite(total):
                raise ValueError("Invalid two-way implied probability total.")
            sides["OVER"]["no_vig_probability"] = over_p / total
            sides["UNDER"]["no_vig_probability"] = under_p / total
            sides["OVER"]["market_overround"] = total - 1.0
            sides["UNDER"]["market_overround"] = total - 1.0
            complete_pairs += 1
        else:
            incomplete_groups += 1
            for row in sides.values():
                row["no_vig_probability"] = ""
                row["market_overround"] = ""

    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    output_fields = list(REQUIRED_FIELDS) + [
        "decimal_odds", "implied_probability", "no_vig_probability", "market_overround",
    ]
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_fields)
        writer.writeheader()
        for row in observations:
            writer.writerow({field: row.get(field, "") for field in output_fields})

    report = {
        "input_rows": len(observations),
        "unique_market_side_snapshots": len(seen),
        "unique_source_record_ids": len(seen_record_ids),
        "complete_two_way_market_pairs": complete_pairs,
        "incomplete_two_way_market_groups": incomplete_groups,
        "sportsbooks": sorted({row["sportsbook"] for row in observations}),
        "market_types": sorted({row["market_type"] for row in observations}),
        "first_observation_utc": min((row["observed_at_utc"] for row in observations), default=None),
        "last_observation_utc": max((row["observed_at_utc"] for row in observations), default=None),
        "status": "MARKET_DATA_AUDITED" if observations else "NO_MARKET_DATA",
        "betting_status": "NO_BET",
        "limitations": [
            "This tool validates manually supplied odds observations; it does not collect odds or establish permission to use a provider.",
            "Capture only sportsbook information visible through an account and method you are authorized to use; do not automate authenticated pages, bypass access controls, or evade rate limits.",
            "Record the actual observation time in UTC when the price was seen; never substitute workflow execution time or reconstruct historical prices.",
            "No-vig probabilities are normalized two-way prices and assume both sides refer to the same player, line, sportsbook, and observation timestamp.",
            "Incomplete one-sided markets retain raw implied probability but have no no-vig probability.",
            "No model-versus-market comparison or expected-value calculation is performed until timestamp-aligned, eligible model predictions are available.",
            "Closing-line value requires a separately identified closing observation; it is not inferred from the latest available row.",
            "Historical market data must not be fabricated or backfilled from current prices.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "input_rows": len(observations),
        "complete_two_way_market_pairs": complete_pairs,
        "incomplete_two_way_market_groups": incomplete_groups,
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit sportsbook odds snapshots and calculate no-vig probabilities.")
    parser.add_argument("--input", default="data/market/market_odds.csv")
    parser.add_argument("--output", default="data/processed/market_odds_audited.csv")
    parser.add_argument("--report", default="data/processed/market_odds_report.json")
    args = parser.parse_args()
    result = audit_market_odds(args.input, args.output, args.report)
    print("Sportsbook market odds audit complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No model edge or betting recommendation was generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
