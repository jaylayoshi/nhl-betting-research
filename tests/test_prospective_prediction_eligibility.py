from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from nhl_research.prospective_prediction_eligibility import audit_prospective_prediction_eligibility


ELIGIBILITY = ["game_id","game_date","event_start_utc","team_abbrev","opponent_abbrev","player_id","player_name","position_group","participation_status","sog_eligibility","eligibility_reason"]
FEATURES = ["feature_generated_at_utc","player_observed_at_utc","schedule_observed_at_utc","event_start_utc","game_date","game_id","player_id","player_name","team_abbrev","opponent_abbrev","position_group","participation_status"]
PREDICTIONS = ["prediction_available_at_utc","event_start_utc","game_id","game_date","player_id","player_name","target_label","model_probability"]


def write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def inputs(tmp_path: Path):
    eligibility = tmp_path / "eligibility.csv"
    features = tmp_path / "features.csv"
    predictions = tmp_path / "predictions.csv"
    event = "2099-01-01T00:00:00Z"
    identity = dict(game_id="2026999999", game_date="2098-12-31", event_start_utc=event,
                    team_abbrev="VAN", opponent_abbrev="EDM", player_id="8471",
                    player_name="Example Skater", position_group="skaters", participation_status="CONFIRMED")
    write(eligibility, ELIGIBILITY, [{**identity, "sog_eligibility":"ELIGIBLE","eligibility_reason":"ELIGIBLE_CONFIRMED_SKATER"}])
    write(features, FEATURES, [{**identity, "feature_generated_at_utc":"2098-12-31T12:00:00Z",
          "player_observed_at_utc":"2098-12-31T11:00:00Z","schedule_observed_at_utc":"2098-12-31T10:00:00Z"}])
    write(predictions, PREDICTIONS, [{"prediction_available_at_utc":"2098-12-31T13:00:00Z", "event_start_utc":event,
          "game_id":identity["game_id"],"game_date":identity["game_date"],"player_id":identity["player_id"],
          "player_name":identity["player_name"],"target_label":"sog_2plus","model_probability":"0.42"}])
    return eligibility, features, predictions


def test_accepts_matching_eligible_feature_and_prediction(tmp_path: Path):
    paths = inputs(tmp_path)
    result = audit_prospective_prediction_eligibility(*paths, tmp_path / "report.json")
    assert result["status"] == "PASSED"
    assert json.loads((tmp_path / "report.json").read_text())["betting_status"] == "NO_BET"


def test_rejects_feature_for_excluded_player(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with eligibility.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row.update(sog_eligibility="EXCLUDED", eligibility_reason="PARTICIPATION_NOT_CONFIRMED")
    write(eligibility, ELIGIBILITY, [row])
    with pytest.raises(ValueError, match="audit failed"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_prediction_without_feature(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    write(features, FEATURES, [])
    with pytest.raises(ValueError, match="NO_MATCHING_FEATURE_ROW"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_post_event_prediction(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with predictions.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row["prediction_available_at_utc"] = "2099-01-01T00:00:01Z"
    write(predictions, PREDICTIONS, [row])
    with pytest.raises(ValueError, match="PREDICTION_NOT_PRE_EVENT"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_empty_pipeline_is_safe_and_no_bet(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    write(eligibility, ELIGIBILITY, [])
    write(features, FEATURES, [])
    write(predictions, PREDICTIONS, [])
    result = audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")
    assert result["status"] == "PASSED"
    assert result["prediction_rows_checked"] == 0


def test_rejects_feature_team_or_opponent_mismatch(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with features.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row["team_abbrev"] = "CGY"
    write(features, FEATURES, [row])
    with pytest.raises(ValueError, match="TEAM_ABBREV_MISMATCH"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_duplicate_feature_key(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with features.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    write(features, FEATURES, [row, row])
    with pytest.raises(ValueError, match="DUPLICATE_GAME_PLAYER_KEY"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_duplicate_prediction_target(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with predictions.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    write(predictions, PREDICTIONS, [row, row])
    with pytest.raises(ValueError, match="DUPLICATE_PLAYER_GAME_TARGET"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_player_source_observed_after_feature_generation(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with features.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row["player_observed_at_utc"] = "2098-12-31T12:30:00Z"
    write(features, FEATURES, [row])
    with pytest.raises(ValueError, match="PLAYER_SOURCE_AFTER_FEATURE_GENERATION"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_prediction_timestamp_before_feature_generation(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with predictions.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row["prediction_available_at_utc"] = "2098-12-31T11:30:00Z"
    write(predictions, PREDICTIONS, [row])
    with pytest.raises(ValueError, match="PREDICTION_PRECEDES_FEATURE_GENERATION"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_inconsistent_eligibility_gate_fields(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with eligibility.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row["participation_status"] = "EXPECTED"
    write(eligibility, ELIGIBILITY, [row])
    with pytest.raises(ValueError, match="inconsistent eligible-skater gate fields"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_rejects_non_utc_timestamps(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with features.open(newline="", encoding="utf-8") as h:
        row = next(csv.DictReader(h))
    row["schedule_observed_at_utc"] = "2098-12-31T10:00:00-05:00"
    write(features, FEATURES, [row])
    with pytest.raises(ValueError, match="must explicitly use UTC"):
        audit_prospective_prediction_eligibility(eligibility, features, predictions, tmp_path / "report.json")


def test_cli_failure_writes_failed_report_and_exits_nonzero(tmp_path: Path):
    eligibility, features, predictions = inputs(tmp_path)
    with eligibility.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    row.update(sog_eligibility="EXCLUDED", eligibility_reason="PARTICIPATION_NOT_CONFIRMED")
    write(eligibility, ELIGIBILITY, [row])
    report = tmp_path / "failed_report.json"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    result = subprocess.run(
        [
            sys.executable, "-m", "nhl_research.prospective_prediction_eligibility",
            "--eligibility", str(eligibility),
            "--features", str(features),
            "--predictions", str(predictions),
            "--report", str(report),
        ],
        capture_output=True, text=True, env=env, check=False,
    )
    assert result.returncode != 0
    assert "Prospective eligibility audit failed" in result.stderr
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["status"] == "FAILED"
    assert payload["errors"]
    assert payload["betting_status"] == "NO_BET"
    assert payload["permanent_ledger_modified"] is False


def test_workflow_gates_archive_commit_on_success_but_keeps_failure_diagnostics():
    workflow_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily-nhl-archive.yml"
    workflow = workflow_path.read_text(encoding="utf-8")
    audit_step = workflow.index("- name: Independently audit eligibility lineage through features and predictions")
    archive_step = workflow.index("- name: Commit permanent raw snapshot archive")
    upload_step = workflow.index("- name: Upload prospective schedule and feature artifacts")
    archive_block = workflow[archive_step:upload_step]
    upload_block = workflow[upload_step:]
    assert audit_step < archive_step < upload_step
    assert "if: success()" in archive_block
    assert "if: always()" in upload_block
    assert "data/processed/prospective_prediction_eligibility_report.json" in upload_block
