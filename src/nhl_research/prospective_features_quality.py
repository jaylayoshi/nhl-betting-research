"""Independent integrity audit for prospective NHL player features."""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WINDOWS = (5, 10, 20)
CONTEXTS = ("overall", "opponent", "venue")


def _rows(path: str | Path, label: str) -> tuple[list[str], list[dict[str, str]]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: invalid {field}.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def audit_prospective_features(
    features_csv: str | Path,
    schedule_csv: str | Path,
    slate_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    feature_fields, features = _rows(features_csv, "Prospective features")
    _, schedule = _rows(schedule_csv, "Schedule")
    _, slate = _rows(slate_csv, "Reconciled player slate")
    required = {
        "feature_generated_at_utc", "player_observed_at_utc", "schedule_observed_at_utc",
        "event_start_utc", "game_date", "game_id", "season", "game_type", "player_id",
        "player_name", "team_abbrev", "opponent_abbrev", "venue", "position_group",
        "participation_status", "historical_prior_games_available",
        "opponent_prior_games_available", "venue_prior_games_available",
        "history_last_game_date", "feature_cutoff_date_exclusive",
    }
    missing = sorted(required - set(feature_fields))
    if missing:
        raise ValueError("Prospective feature CSV is missing columns: " + ", ".join(missing))
    if any(field.startswith("target_") for field in feature_fields):
        raise ValueError("Prospective feature output must not contain target columns.")

    schedule_by_id = {row["game_id"]: row for row in schedule}
    expected: set[tuple[str, str]] = set()
    for row in slate:
        if row.get("eligible_sog_candidate", "").lower() == "true":
            game = schedule_by_id.get(row.get("game_id", ""))
            if game and game.get("game_state", "").upper() == "FUT" and game.get("schedule_state", "").upper() == "OK":
                expected.add((row["game_id"], row["player_id"]))

    seen: set[tuple[str, str]] = set()
    errors: list[str] = []
    feature_columns = [
        f"{context}_{stat}_last{window}_{suffix}"
        for context in CONTEXTS for stat in
        ("goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus")
        for window in WINDOWS for suffix in ("games", "avg", "stddev", "threshold", "hit_rate")
    ]
    absent_features = sorted(set(feature_columns) - set(feature_fields))
    if absent_features:
        raise ValueError("Prospective feature CSV is missing expected rolling fields: " + ", ".join(absent_features))

    for index, row in enumerate(features, start=2):
        key = (row["game_id"], row["player_id"])
        if key in seen:
            errors.append(f"Row {index}: duplicate player/game key {key}.")
        seen.add(key)
        if row["position_group"] != "skaters" or row["participation_status"] != "CONFIRMED":
            errors.append(f"Row {index}: non-confirmed skater appears in feature output.")
        if row["feature_cutoff_date_exclusive"] != row["game_date"]:
            errors.append(f"Row {index}: feature cutoff does not equal upcoming game date.")
        if row["history_last_game_date"] and row["history_last_game_date"] >= row["game_date"]:
            errors.append(f"Row {index}: historical feature date is not strictly prior.")
        try:
            generated = _utc(row["feature_generated_at_utc"], "feature_generated_at_utc", index)
            player_seen = _utc(row["player_observed_at_utc"], "player_observed_at_utc", index)
            schedule_seen = _utc(row["schedule_observed_at_utc"], "schedule_observed_at_utc", index)
            event_start = _utc(row["event_start_utc"], "event_start_utc", index)
            if not (schedule_seen <= player_seen < event_start and generated < event_start):
                errors.append(f"Row {index}: invalid feature/source/event timestamp ordering.")
        except ValueError as exc:
            errors.append(str(exc))
        for context in CONTEXTS:
            for stat in ("goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus"):
                for window in WINDOWS:
                    stem = f"{context}_{stat}_last{window}"
                    try:
                        count = int(row[f"{stem}_games"])
                        if not 0 <= count <= window:
                            errors.append(f"Row {index}: {stem}_games outside 0..{window}.")
                        for suffix in ("avg", "stddev", "threshold", "hit_rate"):
                            raw = row[f"{stem}_{suffix}"]
                            if raw == "":
                                continue
                            value = float(raw)
                            if not math.isfinite(value):
                                errors.append(f"Row {index}: non-finite {stem}_{suffix}.")
                            if suffix == "stddev" and value < 0:
                                errors.append(f"Row {index}: negative {stem}_stddev.")
                            if suffix == "hit_rate" and not 0 <= value <= 1:
                                errors.append(f"Row {index}: {stem}_hit_rate outside 0..1.")
                    except (KeyError, ValueError):
                        errors.append(f"Row {index}: invalid numeric feature fields for {stem}.")

    missing_rows = sorted(expected - seen)
    unexpected_rows = sorted(seen - expected)
    if missing_rows:
        errors.append(f"Missing eligible candidate feature rows: {len(missing_rows)}.")
    if unexpected_rows:
        errors.append(f"Unexpected feature rows: {len(unexpected_rows)}.")
    report = {
        "feature_rows_checked": len(features),
        "expected_eligible_candidate_rows": len(expected),
        "unique_player_game_keys": len(seen),
        "missing_candidate_rows": len(missing_rows),
        "unexpected_rows": len(unexpected_rows),
        "errors": errors,
        "status": "PASSED" if not errors else "FAILED",
        "betting_status": "NO_BET",
        "checks": [
            "Exact eligible candidate coverage and unique player/game keys.",
            "No target columns or non-confirmed skaters.",
            "Exclusive historical date cutoff and source/event timestamp ordering.",
            "Finite numeric features, valid sample counts, nonnegative standard deviations, and hit rates in [0,1].",
        ],
    }
    target = Path(report_json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if errors:
        raise ValueError(f"Prospective feature audit FAILED with {len(errors)} error(s); see {target}.")
    return {
        "feature_rows_checked": len(features),
        "expected_eligible_candidate_rows": len(expected),
        "status": "PASSED",
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit prospective NHL player features.")
    parser.add_argument("--features", default="data/processed/prospective_player_features.csv")
    parser.add_argument("--schedule", default="data/processed/upcoming_schedule.csv")
    parser.add_argument("--slate", default="data/processed/player_slate_reconciliation.csv")
    parser.add_argument("--report", default="data/processed/prospective_player_features_quality.json")
    args = parser.parse_args()
    result = audit_prospective_features(args.features, args.schedule, args.slate, args.report)
    print("Prospective NHL player feature audit PASSED.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
