from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from pathlib import Path

import joblib
import pytest

from nhl_research.prospective_model import build_prospective_sog_models
from nhl_research.prospective_model_compatibility import _historical_model_schema
from nhl_research.prospective_features import build_prospective_features
from test_prospective_features import make_inputs


IDENTITY = [
    "game_id", "game_date", "season", "game_type", "player_id", "player_name",
    "position_group", "team_abbrev", "opponent_abbrev", "venue",
]
LABELS = ["sog_2plus", "sog_3plus", "sog_4plus"]
LABEL_COLUMNS = [f"label_{label}" for label in LABELS]


def _write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _inputs(tmp_path: Path):
    history_source, schedule, slate = make_inputs(tmp_path)
    prospective = tmp_path / "prospective.csv"
    build_prospective_features(history_source, schedule, slate, prospective, tmp_path / "build.json")
    with prospective.open(newline="", encoding="utf-8") as handle:
        candidate_rows = list(csv.DictReader(handle))
        prospective_fields = next(csv.reader([prospective.read_text().splitlines()[0]]))
    candidate_rows[0]["event_start_utc"] = "2099-01-01T00:00:00Z"
    _write(prospective, prospective_fields, candidate_rows)

    model_columns = _historical_model_schema()
    feature_fields = IDENTITY + model_columns + ["target_shots_on_goal"]
    target_fields = IDENTITY + ["target_family", "target_observed"] + LABEL_COLUMNS
    feature_rows, target_rows = [], []
    start = date(2026, 1, 1)
    # 120 strictly prior rows, with both classes for every target.
    for index in range(120):
        game_date = (start + timedelta(days=index // 2)).isoformat()
        player_id = str(10000 + index)
        game_id = str(20000 + index)
        identity = {
            "game_id": game_id, "game_date": game_date, "season": "20262027",
            "game_type": "2", "player_id": player_id, "player_name": f"Skater {index}",
            "position_group": "forwards" if index % 2 == 0 else "defense",
            "team_abbrev": "AAA", "opponent_abbrev": "BBB", "venue": "home",
        }
        features = {name: "" for name in model_columns}
        features["prior_games_available"] = str(index % 20)
        features["overall_shots_on_goal_last5_avg"] = str(index % 5)
        feature_rows.append({**identity, **features, "target_shots_on_goal": str(index % 5)})
        target_rows.append({
            **identity, "target_family": "skaters", "target_observed": str(index % 5),
            "label_sog_2plus": str(index % 2),
            "label_sog_3plus": str((index // 2) % 2),
            "label_sog_4plus": str((index // 3) % 2),
        })
    # A deliberately future-dated labeled row must never enter training.
    future_identity = {
        "game_id": "99999", "game_date": "2026-11-21", "season": "20262027",
        "game_type": "2", "player_id": "99999", "player_name": "Future Skater",
        "position_group": "forwards", "team_abbrev": "AAA",
        "opponent_abbrev": "BBB", "venue": "home",
    }
    future_features = {name: "" for name in model_columns}
    future_features["overall_shots_on_goal_last5_avg"] = "4"
    feature_rows.append({**future_identity, **future_features, "target_shots_on_goal": "5"})
    target_rows.append({
        **future_identity, "target_family": "skaters", "target_observed": "5",
        "label_sog_2plus": "1", "label_sog_3plus": "1", "label_sog_4plus": "1",
    })

    historical_features = tmp_path / "historical_features.csv"
    historical_targets = tmp_path / "historical_targets.csv"
    _write(historical_features, feature_fields, feature_rows)
    _write(historical_targets, target_fields, target_rows)
    return historical_features, historical_targets, prospective


def test_fits_date_scoped_models_and_generates_three_timestamped_sog_predictions(tmp_path: Path):
    historical, targets, prospective = _inputs(tmp_path)
    predictions = tmp_path / "predictions.csv"
    model_dir = tmp_path / "models"
    report_path = tmp_path / "report.json"
    compatibility = tmp_path / "compatibility.json"

    result = build_prospective_sog_models(
        historical, targets, prospective, predictions, model_dir, report_path, compatibility
    )
    with predictions.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    manifest = json.loads((model_dir / "model_manifest.json").read_text(encoding="utf-8"))

    assert result["model_count"] == 3
    assert result["prediction_rows"] == 3
    assert {row["target_label"] for row in rows} == {
        "sog_2plus", "sog_3plus", "sog_4plus"
    }
    assert all(0 <= float(row["model_probability"]) <= 1 for row in rows)
    assert all(row["prediction_available_at_utc"].endswith("+00:00") for row in rows)
    assert all(row["event_start_utc"] == "2099-01-01T00:00:00Z" for row in rows)
    date_report = report["date_reports"][0]
    assert date_report["training_cutoff_exclusive"] == "2026-11-20"
    assert date_report["training_last_date"] < "2026-11-20"
    assert all(date_report["targets"][label]["training_rows"] == 120 for label in LABELS)
    assert report["betting_status"] == "NO_BET"
    assert manifest["feature_count"] == 363
    assert len(manifest["models"]) == 3
    for item in manifest["models"]:
        model = joblib.load(model_dir / item["model_file"])
        assert model.named_steps["classifier"].classes_.tolist() == [0, 1]
        assert len(item["model_sha256"]) == 64


def test_canonicalizes_historical_feature_columns_when_csv_order_differs(tmp_path: Path):
    historical, targets, prospective = _inputs(tmp_path)
    with historical.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    reordered_fields = IDENTITY + list(reversed(_historical_model_schema())) + ["target_shots_on_goal"]
    _write(historical, reordered_fields, rows)

    result = build_prospective_sog_models(
        historical, targets, prospective, tmp_path / "predictions.csv",
        tmp_path / "models", tmp_path / "report.json", tmp_path / "compatibility.json"
    )

    assert result["model_count"] == 3
    assert result["prediction_rows"] == 3
    manifest = json.loads((tmp_path / "models" / "model_manifest.json").read_text())
    assert manifest["feature_columns"] == _historical_model_schema()


def test_rejects_missing_historical_model_feature(tmp_path: Path):
    historical, targets, prospective = _inputs(tmp_path)
    with historical.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    shortened_fields = IDENTITY + _historical_model_schema()[1:] + ["target_shots_on_goal"]
    shortened_rows = [
        {name: value for name, value in row.items() if name in shortened_fields}
        for row in rows
    ]
    _write(historical, shortened_fields, shortened_rows)

    with pytest.raises(ValueError, match="schema does not match.*missing="):
        build_prospective_sog_models(
            historical, targets, prospective, tmp_path / "predictions.csv",
            tmp_path / "models", tmp_path / "report.json", tmp_path / "compatibility.json"
        )


def test_empty_slate_does_not_fit_models_or_generate_predictions(tmp_path: Path):
    historical, targets, _ = _inputs(tmp_path)
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    history_source, schedule, slate = make_inputs(empty_dir, eligible=False)
    prospective = empty_dir / "prospective.csv"
    build_prospective_features(history_source, schedule, slate, prospective, empty_dir / "build.json")
    result = build_prospective_sog_models(
        historical, targets, prospective, tmp_path / "predictions.csv",
        tmp_path / "models", tmp_path / "report.json", tmp_path / "compatibility.json"
    )
    assert result["prospective_feature_rows"] == 0
    assert result["model_count"] == 0
    assert result["prediction_rows"] == 0
    assert result["status"] == "NO_ELIGIBLE_CANDIDATES"


def test_rejects_training_target_keys_that_do_not_match_features(tmp_path: Path):
    historical, targets, prospective = _inputs(tmp_path)
    with targets.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames
        rows = list(reader)
    rows.pop()
    _write(targets, fields, rows)
    with pytest.raises(ValueError, match="keys do not match exactly"):
        build_prospective_sog_models(
            historical, targets, prospective, tmp_path / "predictions.csv",
            tmp_path / "models", tmp_path / "report.json", tmp_path / "compatibility.json"
        )


def test_skips_started_event_without_emitting_late_predictions(tmp_path: Path):
    historical, targets, prospective = _inputs(tmp_path)
    with prospective.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames
        rows = list(reader)
    rows[0]["event_start_utc"] = "2000-01-01T00:00:00Z"
    _write(prospective, fields, rows)
    result = build_prospective_sog_models(
        historical, targets, prospective, tmp_path / "predictions.csv",
        tmp_path / "models", tmp_path / "report.json", tmp_path / "compatibility.json"
    )
    assert result["model_count"] == 3
    assert result["prediction_rows"] == 0
    assert result["status"] == "MODELS_FITTED"
    assert all(
        report["targets"][label].get("candidates_skipped_event_started") == 1
        for report in json.loads((tmp_path / "report.json").read_text())["date_reports"]
        for label in LABELS
    )


def test_does_not_apply_regular_season_model_to_playoff_candidates(tmp_path: Path):
    historical, targets, prospective = _inputs(tmp_path)
    with prospective.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames
        rows = list(reader)
    rows[0]["game_type"] = "3"
    _write(prospective, fields, rows)
    result = build_prospective_sog_models(
        historical, targets, prospective, tmp_path / "predictions.csv",
        tmp_path / "models", tmp_path / "report.json", tmp_path / "compatibility.json"
    )
    assert result["model_count"] == 0
    assert result["prediction_rows"] == 0
    assert result["unsupported_game_type_rows"] == 1
    assert result["status"] == "NO_SUPPORTED_CANDIDATES"
