"""Analyze observed PropLine quote movement across immutable hourly snapshots.

Comparisons retain exact sportsbook/game/player/market/line/side identity.
This is descriptive market research, not closing-line identification or betting advice.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

from nhl_research.prop_line_market_archive import audit_archive

REQUIRED_FIELDS = {
    "observed_at_utc", "event_start_utc", "sportsbook", "game_id",
    "player_id", "market_type", "line", "side", "american_odds",
    "source_record_id", "captured_at_utc",
}
OUTPUT_FIELDS = [
    "sportsbook", "game_id", "game_date", "event_start_utc", "player_id",
    "player_name", "market_type", "line", "side", "snapshot_count",
    "first_captured_at_utc", "last_captured_at_utc",
    "first_observed_at_utc", "last_observed_at_utc",
    "first_american_odds", "last_american_odds",
    "first_implied_probability", "last_implied_probability",
    "implied_probability_change_pp", "price_changed",
]


def _utc(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _probability(american: int) -> float:
    decimal = 1.0 + (american / 100.0 if american > 0 else 100.0 / abs(american))
    return 1.0 / decimal


def _read_archive(root: Path) -> list[dict[str, Any]]:
    integrity = audit_archive(root)
    if integrity["status"] != "PASSED":
        raise ValueError("PropLine archive integrity audit failed; movement analysis aborted.")
    rows: list[dict[str, Any]] = []
    for manifest_path in sorted(root.rglob("*.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        csv_path = manifest_path.parent / manifest["observations_file"]
        with csv_path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            missing = REQUIRED_FIELDS - set(reader.fieldnames or [])
            if missing:
                raise ValueError("Archived observations missing fields: " + ", ".join(sorted(missing)))
            for row in reader:
                if row.get("captured_at_utc") != manifest["captured_at_utc"]:
                    raise ValueError("Archived row capture timestamp does not match manifest.")
                observed = _utc(row["observed_at_utc"], "observed_at_utc")
                captured = _utc(row["captured_at_utc"], "captured_at_utc")
                start = _utc(row["event_start_utc"], "event_start_utc")
                if observed >= start or observed > captured:
                    raise ValueError("Non-pregame or future-observed quote found in archive.")
                if not row.get("source_record_id"):
                    raise ValueError("Archived quote missing source_record_id.")
                try:
                    line = float(row["line"])
                    odds_float = float(row["american_odds"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("Archived line/odds must be numeric.") from exc
                if (not math.isfinite(line) or line < 0
                        or not math.isclose(line * 2, round(line * 2), abs_tol=1e-9)
                        or not math.isfinite(odds_float) or not odds_float.is_integer()
                        or odds_float == 0):
                    raise ValueError("Archived line/odds failed validation.")
                if row["side"] not in {"OVER", "UNDER"}:
                    raise ValueError("Archived side must be OVER or UNDER.")
                row["_line"] = line
                row["_odds"] = int(odds_float)
                row["_captured"] = captured
                row["_observed"] = observed
                rows.append(row)
    return rows


def analyze_market_movement(
    archive_dir: str | Path = "archive/market/prop_line",
    output_csv: str | Path = "data/processed/prop_line_market_movement.csv",
    report_json: str | Path = "data/processed/prop_line_market_movement_report.json",
) -> dict[str, Any]:
    """Summarize first-to-last observed price changes for exact quote identities."""
    root = Path(archive_dir)
    rows = _read_archive(root)
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in rows:
        key = (
            row["sportsbook"].casefold(), row["game_id"], row["player_id"],
            row["market_type"], str(row["_line"]), row["side"],
        )
        groups.setdefault(key, []).append(row)

    movement: list[dict[str, Any]] = []
    repeated_groups = 0
    changed_groups = 0
    for key, observations in sorted(groups.items()):
        observations.sort(key=lambda row: (row["_captured"], row["_observed"], row["_odds"]))
        # Multiple captures can repeat a provider timestamp. Captures are retained as
        # separate observations because they prove when the quote was actually seen.
        unique_captures = {row["captured_at_utc"] for row in observations}
        if len(unique_captures) < 2:
            continue
        repeated_groups += 1
        first, last = observations[0], observations[-1]
        first_p = _probability(first["_odds"])
        last_p = _probability(last["_odds"])
        changed = first["_odds"] != last["_odds"]
        changed_groups += int(changed)
        movement.append({
            "sportsbook": first["sportsbook"],
            "game_id": first["game_id"],
            "game_date": first.get("game_date", ""),
            "event_start_utc": first["event_start_utc"],
            "player_id": first["player_id"],
            "player_name": first.get("player_name", ""),
            "market_type": first["market_type"],
            "line": first["_line"],
            "side": first["side"],
            "snapshot_count": len(unique_captures),
            "first_captured_at_utc": first["captured_at_utc"],
            "last_captured_at_utc": last["captured_at_utc"],
            "first_observed_at_utc": first["observed_at_utc"],
            "last_observed_at_utc": last["observed_at_utc"],
            "first_american_odds": first["_odds"],
            "last_american_odds": last["_odds"],
            "first_implied_probability": round(first_p, 8),
            "last_implied_probability": round(last_p, 8),
            "implied_probability_change_pp": round((last_p - first_p) * 100, 6),
            "price_changed": str(changed).lower(),
        })

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(movement)

    report = {
        "status": "ANALYZED" if rows else "NO_ARCHIVED_QUOTES",
        "archive_integrity_status": "PASSED",
        "archived_quote_rows": len(rows),
        "exact_quote_identities": len(groups),
        "identities_with_multiple_captures": repeated_groups,
        "identities_with_first_to_last_price_change": changed_groups,
        "movement_rows": len(movement),
        "first_capture_utc": min((r["captured_at_utc"] for r in rows), default=None),
        "last_capture_utc": max((r["captured_at_utc"] for r in rows), default=None),
        "betting_status": "NO_BET",
        "limitations": [
            "Movement is compared only within the exact sportsbook, game, player, market, line, and side identity.",
            "First and last refer to this archive's observed capture window, not true market opening or closing prices.",
            "Repeated captures of an unchanged provider quote are retained as evidence of when it was observed.",
            "Raw one-sided implied probabilities are descriptive and are not no-vig fair probabilities.",
            "A changed line is a separate identity and is not silently treated as a price move on the same line.",
            "No model edge, expected value, closing-line value, pick, or bet is generated.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze observed NHL player-prop market movement.")
    parser.add_argument("--archive-dir", default="archive/market/prop_line")
    parser.add_argument("--output", default="data/processed/prop_line_market_movement.csv")
    parser.add_argument("--report", default="data/processed/prop_line_market_movement_report.json")
    args = parser.parse_args()
    report = analyze_market_movement(args.archive_dir, args.output, args.report)
    print(json.dumps(report, indent=2))
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
