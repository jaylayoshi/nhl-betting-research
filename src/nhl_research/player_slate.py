"""Audit timestamped prospective NHL player-slate observations.

This is an intake/audit layer only. It does not infer active players from historical
boxscores or turn roster status into a probability or betting recommendation.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "source_url", "source_record_id",
)
POSITIONS = {"skaters", "goalies"}
STATUSES = {"CONFIRMED", "EXPECTED", "QUESTIONABLE", "OUT"}


def _utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: {field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC (Z or +00:00).")
    return parsed.astimezone(timezone.utc)


def audit_player_slate(input_csv: str | Path, output_csv: str | Path,
                       report_json: str | Path) -> dict[str, Any]:
    source = Path(input_csv)
    if not source.is_file():
        raise FileNotFoundError(f"Player slate CSV not found: {source}")
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(REQUIRED_FIELDS) - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Player slate CSV is missing required columns: " + ", ".join(missing))
        for row_number, source_row in enumerate(reader, start=2):
            row = {field: (source_row.get(field) or "").strip() for field in REQUIRED_FIELDS}
            if not all(row.values()):
                raise ValueError(f"Row {row_number}: all required player-slate fields must be populated.")
            observed = _utc(row["observed_at_utc"], "observed_at_utc", row_number)
            event_start = _utc(row["event_start_utc"], "event_start_utc", row_number)
            if observed >= event_start:
                raise ValueError(f"Row {row_number}: player observation must precede event start.")
            try:
                game_id, player_id = int(row["game_id"]), int(row["player_id"])
                datetime.strptime(row["game_date"], "%Y-%m-%d")
            except ValueError as exc:
                raise ValueError(f"Row {row_number}: invalid game_id, player_id, or game_date.") from exc
            if game_id <= 0 or player_id <= 0:
                raise ValueError(f"Row {row_number}: game_id and player_id must be positive integers.")
            row["team_abbrev"] = row["team_abbrev"].upper()
            row["opponent_abbrev"] = row["opponent_abbrev"].upper()
            row["position_group"] = row["position_group"].lower()
            row["participation_status"] = row["participation_status"].upper()
            if row["team_abbrev"] == row["opponent_abbrev"]:
                raise ValueError(f"Row {row_number}: team and opponent must differ.")
            if row["position_group"] not in POSITIONS:
                raise ValueError(f"Row {row_number}: position_group must be skaters or goalies.")
            if row["participation_status"] not in STATUSES:
                raise ValueError(f"Row {row_number}: invalid participation_status.")
            key = (str(game_id), str(player_id))
            if key in seen:
                raise ValueError(f"Row {row_number}: duplicate player in the same game.")
            seen.add(key)
            row["game_id"], row["player_id"] = game_id, player_id
            rows.append(row)

    output_fields = list(REQUIRED_FIELDS)
    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_fields)
        writer.writeheader()
        writer.writerows(rows)

    counts = {status: sum(r["participation_status"] == status for r in rows) for status in sorted(STATUSES)}
    report = {
        "input_rows": len(rows),
        "unique_game_player_keys": len(seen),
        "status_counts": counts,
        "confirmed_player_rows": counts["CONFIRMED"],
        "eligible_sog_candidate_rows": sum(
            r["participation_status"] == "CONFIRMED" and r["position_group"] == "skaters"
            for r in rows
        ),
        "first_observation_utc": min((r["observed_at_utc"] for r in rows), default=None),
        "last_observation_utc": max((r["observed_at_utc"] for r in rows), default=None),
        "status": "PLAYER_SLATE_AUDITED" if rows else "NO_PLAYER_SLATE_DATA",
        "betting_status": "NO_BET",
        "limitations": [
            "This audit validates supplied player-slate observations; it does not collect lineups or confirm source reliability.",
            "CONFIRMED means the supplied source explicitly marked the player confirmed; it is not inferred from historical participation.",
            "EXPECTED and QUESTIONABLE rows are retained but are not eligible confirmed SOG candidates.",
            "Every row must be observed before the scheduled event start; timestamps are not proof that the source was available to a specific model run unless the forecast records its own generation time.",
            "This is intake validation only. It does not generate features, probabilities, expected value, or betting recommendations.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "input_rows": len(rows),
        "confirmed_player_rows": counts["CONFIRMED"],
        "eligible_sog_candidate_rows": report["eligible_sog_candidate_rows"],
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit timestamped prospective NHL player-slate observations.")
    parser.add_argument("--input", default="data/market/pregame_player_slate.csv")
    parser.add_argument("--output", default="data/processed/pregame_player_slate_audited.csv")
    parser.add_argument("--report", default="data/processed/pregame_player_slate_report.json")
    args = parser.parse_args()
    result = audit_player_slate(args.input, args.output, args.report)
    print("Prospective NHL player-slate audit complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No player projections or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
