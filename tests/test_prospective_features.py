from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from nhl_research.prospective_features import build_prospective_features
from nhl_research.prospective_features_quality import audit_prospective_features


HISTORY_FIELDS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "toi",
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots",
    "plus_minus", "saves", "shots_against", "goals_against", "save_pctg",
]
SCHEDULE_FIELDS = [
    "observed_at_utc", "event_start_utc", "game_date", "game_id", "season",
    "game_type", "game_state", "schedule_state", "home_team_abbrev",
    "away_team_abbrev",
]
SLATE_FIELDS = [
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "schedule_match_status",
    "eligible_sog_candidate",
]


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def history_row(game_id: int, game_date: str, team: str, side: str, shots: int) -> dict:
    return {
        "game_id": game_id, "game_date": game_date, "season": 20262027,
        "game_type": 2, "team_side": side, "team_abbrev": team,
        "player_id": 101, "player_name": "Example Skater", "position_group": "forwards",
        "played": "true", "toi": "18:00", "goals": 0, "assists": 1, "points": 1,
        "shots_on_goal": shots, "hits": 1, "blocked_shots": 0, "plus_minus": 1,
        "saves": "", "shots_against": "", "goals_against": "", "save_pctg": "",
    }


def make_inputs(tmp_path: Path, eligible: bool = True):
    history = tmp_path / "history.csv"
    schedule = tmp_path / "schedule.csv"
    slate = tmp_path / "slate.csv"
    write_csv(history, HISTORY_FIELDS, [
        history_row(10, "2029-12-28", "VAN", "home", 3),
        {**history_row(10, "2029-12-28", "EDM", "away", 0), "player_id": 202, "player_name": "Other Skater"},
        history_row(11, "2029-12-29", "VAN", "away", 2),
        {**history_row(11, "2029-12-29", "EDM", "home", 0), "player_id": 202, "player_name": "Other Skater"},
        # Same-date observation must be excluded from the upcoming game.
        history_row(12, "2030-01-01", "VAN", "home", 5),
        {**history_row(12, "2030-01-01", "EDM", "away", 0), "player_id": 202, "player_name": "Other Skater"},
    ])
    write_csv(schedule, SCHEDULE_FIELDS, [{
        "observed_at_utc": "2029-12-30T12:00:00Z",
        "event_start_utc": "2030-01-01T03:00:00Z",
        "game_date": "2030-01-01", "game_id": 999, "season": 20262027,
        "game_type": 2, "game_state": "FUT", "schedule_state": "OK",
        "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
    }])
    write_csv(slate, SLATE_FIELDS, [{
        "observed_at_utc": "2029-12-30T12:30:00Z",
        "event_start_utc": "2030-01-01T03:00:00Z",
        "game_id": 999, "game_date": "2030-01-01", "team_abbrev": "VAN",
        "opponent_abbrev": "EDM", "player_id": 101, "player_name": "Example Skater",
        "position_group": "skaters", "participation_status": "CONFIRMED",
        "schedule_match_status": "MATCHED",
        "eligible_sog_candidate": "true" if eligible else "false",
    }])
    return history, schedule, slate


def test_builds_only_strictly_prior_target_free_features(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    output, report = tmp_path / "features.csv", tmp_path / "report.json"
    result = build_prospective_features(history, schedule, slate, output, report)

    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert result["prospective_feature_rows"] == 1
    assert len(rows) == 1
    row = rows[0]
    assert row["overall_shots_on_goal_last5_games"] == "2"
    assert float(row["overall_shots_on_goal_last5_avg"]) == pytest.approx(2.5)
    assert row["overall_toi_seconds_last5_games"] == "2"
    assert float(row["overall_shots_per_60_last5_avg"]) == pytest.approx((10.0 + 6.6666666667) / 2)
    assert float(row["overall_shots_per_60_last5_weighted_avg"]) == pytest.approx(8.3333333333)
    assert row["history_last_game_date"] == "2029-12-29"
    assert row["feature_cutoff_date_exclusive"] == "2030-01-01"
    assert not any(field.startswith("target_") for field in row)
    assert json.loads(report.read_text())["betting_status"] == "NO_BET"


def test_noneligible_rows_are_not_featured(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path, eligible=False)
    output, report = tmp_path / "features.csv", tmp_path / "report.json"
    result = build_prospective_features(history, schedule, slate, output, report)
    assert result["prospective_feature_rows"] == 0
    assert result["status"] == "NO_ELIGIBLE_CANDIDATES"
    with output.open(newline="", encoding="utf-8") as handle:
        assert list(csv.DictReader(handle)) == []


def test_rejects_duplicate_schedule_game_ids(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    with schedule.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    write_csv(schedule, SCHEDULE_FIELDS, [row, row])
    with pytest.raises(ValueError, match="duplicate game_id"):
        build_prospective_features(history, schedule, slate, tmp_path / "out.csv", tmp_path / "report.json")


def test_rejects_candidate_with_schedule_identity_mismatch(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    with slate.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    row["opponent_abbrev"] = "CGY"
    write_csv(slate, SLATE_FIELDS, [row])
    with pytest.raises(ValueError, match="team pair"):
        build_prospective_features(history, schedule, slate, tmp_path / "out.csv", tmp_path / "report.json")



def test_independent_audit_passes_built_features(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    output, report = tmp_path / "features.csv", tmp_path / "build_report.json"
    quality = tmp_path / "quality.json"
    build_prospective_features(history, schedule, slate, output, report)
    result = audit_prospective_features(output, schedule, slate, quality)
    assert result["status"] == "PASSED"
    assert json.loads(quality.read_text())["errors"] == []


def test_independent_audit_accepts_empty_candidate_output(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path, eligible=False)
    output, report = tmp_path / "features.csv", tmp_path / "build_report.json"
    quality = tmp_path / "quality.json"
    build_prospective_features(history, schedule, slate, output, report)
    result = audit_prospective_features(output, schedule, slate, quality)
    assert result["feature_rows_checked"] == 0
    assert result["status"] == "PASSED"


def test_independent_audit_rejects_target_leakage_column(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    output, report = tmp_path / "features.csv", tmp_path / "build_report.json"
    quality = tmp_path / "quality.json"
    build_prospective_features(history, schedule, slate, output, report)
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
        fields = list(rows[0]) + ["target_shots_on_goal"]
    rows[0]["target_shots_on_goal"] = "4"
    write_csv(output, fields, rows)
    with pytest.raises(ValueError, match="target columns"):
        audit_prospective_features(output, schedule, slate, quality)


def test_past_schedule_rows_are_retained_for_identity_but_not_candidates(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path, eligible=False)
    with schedule.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    row["observed_at_utc"] = "2030-01-01T04:00:00Z"
    write_csv(schedule, SCHEDULE_FIELDS, [row])
    output, report = tmp_path / "features.csv", tmp_path / "report.json"
    result = build_prospective_features(history, schedule, slate, output, report)
    assert result["prospective_feature_rows"] == 0
    report_data = json.loads(report.read_text())
    assert report_data["schedule_observations_at_or_after_event_start_rows"] == 1


def test_candidate_rejects_schedule_observation_at_or_after_event_start(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    with schedule.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    row["observed_at_utc"] = "2030-01-01T04:00:00Z"
    write_csv(schedule, SCHEDULE_FIELDS, [row])
    with pytest.raises(ValueError, match="observations must both precede event start"):
        build_prospective_features(history, schedule, slate, tmp_path / "out.csv", tmp_path / "report.json")
