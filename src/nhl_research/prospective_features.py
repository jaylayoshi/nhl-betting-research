"""Build leakage-safe prospective NHL player features for reconciled upcoming games.

Only explicitly eligible, confirmed skater candidates are processed. Historical
features use games strictly earlier than the upcoming game date; no current-game
outcomes or target labels are included.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .player_performance import GOALIE_STATS, SKATER_STATS, WINDOWS, _load_games
from .pregame_features import _window_features

SCHEDULE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_date", "game_id", "season",
    "game_type", "game_state", "schedule_state", "home_team_abbrev",
    "away_team_abbrev",
)
SLATE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "schedule_match_status",
    "eligible_sog_candidate",
)


def _read(path: str | Path, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(required) - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{label} CSV is missing required columns: " + ", ".join(missing))
        return [{field: (row.get(field) or "").strip() for field in required} for row in reader]


def _parse_utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: invalid {field}.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def build_prospective_features(
    history_csv: str | Path,
    schedule_csv: str | Path,
    reconciled_slate_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    """Create one target-free historical feature row per eligible upcoming skater."""
    history = _load_games(history_csv, game_type_filter=None)
    schedule_rows = _read(schedule_csv, SCHEDULE_FIELDS, "Schedule")
    slate_rows = _read(reconciled_slate_csv, SLATE_FIELDS, "Reconciled player slate")

    schedule_by_game: dict[str, dict[str, str]] = {}
    for i, row in enumerate(schedule_rows, start=2):
        if not all(row.values()):
            raise ValueError(f"Schedule row {i}: required fields must be populated.")
        if row["game_id"] in schedule_by_game:
            raise ValueError(f"Schedule row {i}: duplicate game_id.")
        _parse_utc(row["observed_at_utc"], "schedule observed_at_utc", i)
        start = _parse_utc(row["event_start_utc"], "schedule event_start_utc", i)
        observed = _parse_utc(row["observed_at_utc"], "schedule observed_at_utc", i)
        # A daily schedule snapshot can legitimately include games that have
        # already started. Keep those rows for identity reconciliation only;
        # they cannot qualify as prospective candidates below.
        try:
            int(row["season"])
            int(row["game_type"])
            datetime.strptime(row["game_date"], "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"Schedule row {i}: invalid season, game_type, or game_date.") from exc
        schedule_by_game[row["game_id"]] = row

    history_by_player: dict[tuple[int, int, int], list[dict[str, Any]]] = defaultdict(list)
    for item in history:
        history_by_player[(item["player_id"], item["season"], item["game_type"])].append(item)
    for items in history_by_player.values():
        items.sort(key=lambda item: (item["game_date"], item["game_id"]))

    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    eligible_input_count = 0
    schedule_observations_at_or_after_event = sum(
        _parse_utc(row["observed_at_utc"], "schedule observed_at_utc", i) >=
        _parse_utc(row["event_start_utc"], "schedule event_start_utc", i)
        for i, row in enumerate(schedule_rows, start=2)
    )
    skipped_reason_counts: dict[str, int] = defaultdict(int)

    for i, player in enumerate(slate_rows, start=2):
        if not all(player.values()):
            raise ValueError(f"Reconciled slate row {i}: required fields must be populated.")
        key = (player["game_id"], player["player_id"])
        if key in seen:
            raise ValueError(f"Reconciled slate row {i}: duplicate player/game key.")
        seen.add(key)

        if player["eligible_sog_candidate"].lower() != "true":
            skipped_reason_counts["NOT_ELIGIBLE_SOG_CANDIDATE"] += 1
            continue
        eligible_input_count += 1
        if player["schedule_match_status"] != "MATCHED":
            raise ValueError(f"Reconciled slate row {i}: eligible candidate lacks MATCHED schedule status.")
        if player["position_group"].lower() != "skaters" or player["participation_status"].upper() != "CONFIRMED":
            raise ValueError(f"Reconciled slate row {i}: eligible candidate is not a confirmed skater.")

        schedule = schedule_by_game.get(player["game_id"])
        if schedule is None:
            raise ValueError(f"Reconciled slate row {i}: candidate game missing from supplied schedule.")
        player_observed = _parse_utc(player["observed_at_utc"], "player observed_at_utc", i)
        schedule_observed = _parse_utc(schedule["observed_at_utc"], "schedule observed_at_utc", i)
        event_start = _parse_utc(player["event_start_utc"], "player event_start_utc", i)
        schedule_start = _parse_utc(schedule["event_start_utc"], "schedule event_start_utc", i)
        if player_observed >= event_start or schedule_observed >= event_start or event_start != schedule_start:
            raise ValueError(f"Reconciled slate row {i}: observations must both precede event start and match schedule.")
        if player["game_date"] != schedule["game_date"]:
            raise ValueError(f"Reconciled slate row {i}: game date does not match schedule.")
        if {player["team_abbrev"].upper(), player["opponent_abbrev"].upper()} != {
            schedule["home_team_abbrev"].upper(), schedule["away_team_abbrev"].upper()
        }:
            raise ValueError(f"Reconciled slate row {i}: team pair does not match schedule.")
        if schedule["game_state"].upper() != "FUT" or schedule["schedule_state"].upper() != "OK":
            skipped_reason_counts["SCHEDULE_NOT_FUTURE_OR_OK"] += 1
            continue

        try:
            player_id = int(player["player_id"])
            season = int(schedule["season"])
            game_type = int(schedule["game_type"])
        except ValueError as exc:
            raise ValueError(f"Reconciled slate row {i}: invalid player, season, or game type.") from exc
        if schedule["home_team_abbrev"].upper() == player["team_abbrev"].upper():
            venue = "home"
        elif schedule["away_team_abbrev"].upper() == player["team_abbrev"].upper():
            venue = "away"
        else:
            raise ValueError(f"Reconciled slate row {i}: player team is not home or away.")

        prior = [
            item for item in history_by_player.get((player_id, season, game_type), [])
            if item["game_date"] < player["game_date"]
        ]
        opponent_history = [
            item for item in prior
            if item.get("opponent_abbrev") == player["opponent_abbrev"].upper()
        ]
        venue_history = [item for item in prior if item["team_side"] == venue]
        record: dict[str, Any] = {
            "feature_generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "player_observed_at_utc": player["observed_at_utc"],
            "schedule_observed_at_utc": schedule["observed_at_utc"],
            "event_start_utc": player["event_start_utc"],
            "game_date": player["game_date"],
            "game_id": player["game_id"],
            "season": season,
            "game_type": game_type,
            "player_id": player_id,
            "player_name": player["player_name"],
            "team_abbrev": player["team_abbrev"].upper(),
            "opponent_abbrev": player["opponent_abbrev"].upper(),
            "venue": venue,
            "position_group": "skaters",
            "participation_status": "CONFIRMED",
            "historical_prior_games_available": len(prior),
            "opponent_prior_games_available": len(opponent_history),
            "venue_prior_games_available": len(venue_history),
            "history_last_game_date": max((item["game_date"] for item in prior), default=""),
            "feature_cutoff_date_exclusive": player["game_date"],
        }
        # Match the exact context/statistic ordering of the historical combined
        # feature table. The SOG training matrix includes goalie-only columns;
        # keep those columns present but blank for skater inference so the fitted
        # median imputer receives the same ordered input schema.
        for context, context_history in (
            ("overall", prior),
            ("opponent", opponent_history),
            ("venue", venue_history),
        ):
            record.update(_window_features(context_history, SKATER_STATS, context))
            record.update({
                field: None for field in _window_features([], GOALIE_STATS, context)
            })
        output.append(record)

    output.sort(key=lambda row: (row["game_date"], row["game_id"], row["player_id"]))
    base_fields = [
        "feature_generated_at_utc", "player_observed_at_utc", "schedule_observed_at_utc",
        "event_start_utc", "game_date", "game_id", "season", "game_type", "player_id",
        "player_name", "team_abbrev", "opponent_abbrev", "venue", "position_group",
        "participation_status", "historical_prior_games_available",
        "opponent_prior_games_available", "venue_prior_games_available",
        "history_last_game_date", "feature_cutoff_date_exclusive",
    ]
    feature_fields = [
        field
        for context in ("overall", "opponent", "venue")
        for stats in (SKATER_STATS, GOALIE_STATS)
        for field in _window_features([], stats, context)
    ]
    fields = list(output[0]) if output else base_fields + feature_fields
    out_path = Path(output_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output)

    report = {
        "historical_player_game_rows": len(history),
        "schedule_rows": len(schedule_rows),
        "schedule_observations_at_or_after_event_start_rows": schedule_observations_at_or_after_event,
        "reconciled_player_rows": len(slate_rows),
        "eligible_sog_candidate_input_rows": eligible_input_count,
        "prospective_feature_rows": len(output),
        "skipped_reason_counts": dict(sorted(skipped_reason_counts.items())),
        "feature_windows": list(WINDOWS),
        "feature_contexts": ["overall", "opponent", "venue"],
        "status": "NO_ELIGIBLE_CANDIDATES" if not output else "PROSPECTIVE_FEATURES_BUILT",
        "leakage_controls": [
            "Only historical games with game_date strictly earlier than the upcoming game date are used.",
            "History is isolated by player_id, season, and game_type.",
            "All same-date historical games are excluded.",
            "Current/upcoming game outcomes and target labels are never included.",
            "Missing statistics remain missing and are excluded from denominators.",
            "Past schedule observations are retained for identity reconciliation only and never qualify for prospective features.",
            "For a candidate, both player-source and schedule observations must precede event start; their relative capture order may differ.",
        ],
        "limitations": [
            "CONFIRMED participation status is accepted from the supplied source and is not independently verified.",
            "Historical boxscores are lagged observations, not proof that lineup, injury, or market information was available historically.",
            "Features are descriptive inputs, not probabilities, expected value, or betting recommendations.",
            "No minimum history requirement is used to silently drop candidates; sample counts are explicit.",
        ],
        "betting_status": "NO_BET",
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "historical_player_game_rows": len(history),
        "reconciled_player_rows": len(slate_rows),
        "prospective_feature_rows": len(output),
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build prospective leakage-safe NHL player features.")
    parser.add_argument("--history", default="data/processed/player_games.csv")
    parser.add_argument("--schedule", default="data/processed/upcoming_schedule.csv")
    parser.add_argument("--slate", default="data/processed/player_slate_reconciliation.csv")
    parser.add_argument("--output", default="data/processed/prospective_player_features.csv")
    parser.add_argument("--report", default="data/processed/prospective_player_features_report.json")
    args = parser.parse_args()
    result = build_prospective_features(args.history, args.schedule, args.slate, args.output, args.report)
    print("Prospective NHL player feature build complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No probabilities or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
