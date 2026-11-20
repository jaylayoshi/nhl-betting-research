import csv
import json

from nhl_research.probability_calibration import build_probability_calibration


def test_calibration_uses_only_earlier_folds_and_keeps_goalies_monitoring_only(tmp_path):
    predictions_path = tmp_path / "walk_forward_predictions.csv"
    output_path = tmp_path / "calibrated_predictions.csv"
    report_path = tmp_path / "calibration_report.json"
    fields = [
        "target_label", "fold", "game_id", "game_date", "player_id", "actual",
        "model_probability",
    ]
    labels = ("sog_2plus", "sog_3plus", "sog_4plus", "saves_25plus")
    with predictions_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for label_index, label in enumerate(labels):
            for fold in range(1, 5):
                for index in range(120):
                    # The outcome is correlated with the model score, while each
                    # fold retains both classes for the calibration safeguards.
                    probability = 0.15 + 0.70 * ((index % 20) / 19)
                    actual = int((index + fold + label_index) % 5 < (1 + int(probability * 3)))
                    writer.writerow({
                        "target_label": label,
                        "fold": fold,
                        "game_id": f"{label}-{fold}-{index}",
                        "game_date": f"2026-0{fold}-01",
                        "player_id": f"{label}-{index}",
                        "actual": actual,
                        "model_probability": probability,
                    })

    result = build_probability_calibration(predictions_path, output_path, report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    sog = report["targets"]["sog_2plus"]
    assert result["betting_status"] == "NO_BET"
    assert sog["status"] == "EVALUATED"
    assert sog["folds"][0]["status"] == "SKIPPED"
    assert "seed" in sog["folds"][0]["reason"]
    for fold in sog["folds"][1:]:
        assert fold["status"] == "EVALUATED"
        assert all(previous < fold["fold"] for previous in fold["calibration_training_folds"])
    goalie = report["targets"]["saves_25plus"]
    assert goalie["status"] == "MONITORING_ONLY_NOT_CALIBRATED"
    assert goalie["calibrated_evaluation"] is None

    with output_path.open("r", newline="", encoding="utf-8") as handle:
        output = list(csv.DictReader(handle))
    assert output
    assert all(
        row["calibration_status"] != "CALIBRATED" or float(row["calibrated_probability"]) in (0.0, 1.0)
        or 0.0 < float(row["calibrated_probability"]) < 1.0
        for row in output
    )
    assert all(
        row["calibration_status"] == "MONITORING_ONLY" and row["calibrated_probability"] == ""
        for row in output if row["target_label"] == "saves_25plus"
    )


def test_rejects_invalid_probability_and_duplicate_prediction_key(tmp_path):
    predictions_path = tmp_path / "walk_forward_predictions.csv"
    fields = ["target_label", "fold", "actual", "model_probability", "game_date", "game_id", "player_id"]
    with predictions_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        row = {
            "target_label": "sog_2plus", "fold": 1, "actual": 1,
            "model_probability": 1.2, "game_date": "2026-01-01", "game_id": "G1", "player_id": "P1",
        }
        writer.writerow(row)
    try:
        build_probability_calibration(predictions_path, tmp_path / "out.csv", tmp_path / "report.json")
    except ValueError as exc:
        assert "within [0, 1]" in str(exc)
    else:
        raise AssertionError("Expected invalid probability to be rejected")

    row["model_probability"] = 0.5
    with predictions_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(row)
        writer.writerow(row)
    try:
        build_probability_calibration(predictions_path, tmp_path / "out.csv", tmp_path / "report.json")
    except ValueError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("Expected duplicate key to be rejected")
