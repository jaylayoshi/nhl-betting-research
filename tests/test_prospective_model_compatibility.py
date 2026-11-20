from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from nhl_research.prospective_features import build_prospective_features
from nhl_research.prospective_model_compatibility import audit_prospective_model_compatibility
from test_prospective_features import make_inputs


def _build(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path)
    output, build_report = tmp_path / "features.csv", tmp_path / "build.json"
    build_prospective_features(history, schedule, slate, output, build_report)
    return output


def test_prospective_features_match_historical_sog_model_schema(tmp_path: Path):
    features = _build(tmp_path)
    report = tmp_path / "compatibility.json"
    result = audit_prospective_model_compatibility(features, report)
    data = json.loads(report.read_text(encoding="utf-8"))
    assert result["status"] == "PASSED"
    assert data["feature_schema_match"] is True
    assert data["explicit_aliases"]["historical_prior_games_available"] == "prior_games_available"
    assert "saves" in data["statistics"]["goalies_blank_for_skater_rows"]
    with features.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["overall_saves_last5_avg"] == ""


def test_empty_prospective_slate_still_passes_schema_audit(tmp_path: Path):
    history, schedule, slate = make_inputs(tmp_path, eligible=False)
    features, build_report = tmp_path / "features.csv", tmp_path / "build.json"
    build_prospective_features(history, schedule, slate, features, build_report)
    result = audit_prospective_model_compatibility(features, tmp_path / "compatibility.json")
    assert result["prospective_feature_rows"] == 0
    assert result["status"] == "PASSED"


def test_missing_model_feature_fails_closed(tmp_path: Path):
    features = _build(tmp_path)
    with features.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = [name for name in reader.fieldnames if name != "overall_shots_on_goal_last5_avg"]
        rows = list(reader)
    with features.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: value for key, value in row.items() if key in fields} for row in rows)
    with pytest.raises(ValueError, match="schema mismatch"):
        audit_prospective_model_compatibility(features, tmp_path / "compatibility.json")


def test_nonnumeric_model_feature_fails_closed(tmp_path: Path):
    features = _build(tmp_path)
    with features.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames
        rows = list(reader)
    rows[0]["overall_shots_on_goal_last5_avg"] = "not-a-number"
    with features.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="invalid values"):
        audit_prospective_model_compatibility(features, tmp_path / "compatibility.json")


def test_missing_goalie_only_schema_column_fails_closed(tmp_path: Path):
    features = _build(tmp_path)
    with features.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = [name for name in reader.fieldnames if name != "overall_saves_last5_avg"]
        rows = list(reader)
    with features.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: value for key, value in row.items() if key in fields} for row in rows)
    with pytest.raises(ValueError, match="schema mismatch"):
        audit_prospective_model_compatibility(features, tmp_path / "compatibility.json")


def test_reordered_model_columns_fail_closed(tmp_path: Path):
    features = _build(tmp_path)
    with features.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames)
        rows = list(reader)
    left, right = fields.index("overall_goals_last5_games"), fields.index("overall_goals_last5_avg")
    fields[left], fields[right] = fields[right], fields[left]
    with features.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="feature order mismatch"):
        audit_prospective_model_compatibility(features, tmp_path / "compatibility.json")
