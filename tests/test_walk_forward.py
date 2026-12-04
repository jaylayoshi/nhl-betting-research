import csv
import json
from datetime import date, timedelta

from nhl_research.walk_forward import build_walk_forward_validation
from nhl_research.feature_ablation import build_feature_ablation
from nhl_research.feature_group_ablation import build_feature_group_ablation


def test_walk_forward_uses_expanding_chronological_folds_and_oof_predictions(tmp_path):
    features_path = tmp_path / "features.csv"
    targets_path = tmp_path / "targets.csv"
    predictions_path = tmp_path / "predictions.csv"
    report_path = tmp_path / "report.json"

    feature_fields = [
        "game_id", "game_date", "season", "game_type", "player_id", "player_name",
        "position_group", "team_abbrev", "opponent_abbrev", "venue",
        "prior_games_available", "opponent_prior_games_available", "venue_prior_games_available",
        "overall_shots_on_goal_last5_avg", "overall_saves_last5_avg",
        "overall_toi_seconds_last5_avg", "overall_shots_per_60_last5_avg",
        "target_shots_on_goal", "target_saves",
    ]
    target_fields = [
        "game_id", "game_date", "season", "game_type", "player_id", "player_name",
        "position_group", "team_abbrev", "opponent_abbrev", "venue", "target_family",
        "target_observed",
        "label_goals_1plus", "label_goals_2plus",
        "label_assists_1plus", "label_assists_2plus",
        "label_points_1plus", "label_points_2plus",
        "label_sog_2plus", "label_sog_3plus", "label_sog_4plus",
        "label_hits_2plus", "label_hits_3plus", "label_hits_4plus",
        "label_blocked_shots_1plus", "label_blocked_shots_2plus",
        "label_blocked_shots_3plus",
        "label_saves_25plus", "label_saves_28plus", "label_saves_30plus",
    ]
    features, targets = [], []
    start = date(2025, 1, 1)
    for day in range(40):
        game_date = (start + timedelta(days=day)).isoformat()
        for index in range(8):
            shots = (index + day) % 5
            key = f"S{day}-{index}"
            features.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": str(1000 + index), "player_name": f"Skater {index}",
                "position_group": "forwards", "team_abbrev": "AAA", "opponent_abbrev": "BBB",
                "venue": "home", "prior_games_available": str(day),
                "opponent_prior_games_available": str(day // 2), "venue_prior_games_available": str(day // 2),
                "overall_shots_on_goal_last5_avg": str((index + day % 3) / 2),
                "overall_saves_last5_avg": "", "overall_toi_seconds_last5_avg": str(900 + index * 30),
                "overall_shots_per_60_last5_avg": str(1.5 + index / 10),
                "target_shots_on_goal": str(shots), "target_saves": "",
            })
            targets.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": str(1000 + index), "player_name": f"Skater {index}",
                "position_group": "forwards", "team_abbrev": "AAA", "opponent_abbrev": "BBB",
                "venue": "home", "target_family": "skaters", "target_observed": str(shots),
                "label_goals_1plus": "", "label_goals_2plus": "",
                "label_assists_1plus": "", "label_assists_2plus": "",
                "label_points_1plus": "", "label_points_2plus": "",
                "label_hits_2plus": "", "label_hits_3plus": "", "label_hits_4plus": "",
                "label_blocked_shots_1plus": "", "label_blocked_shots_2plus": "",
                "label_blocked_shots_3plus": "",
                "label_sog_2plus": str(int(shots >= 2)), "label_sog_3plus": str(int(shots >= 3)),
                "label_sog_4plus": str(int(shots >= 4)), "label_saves_25plus": "",
                "label_saves_28plus": "", "label_saves_30plus": "",
            })
        for index in range(6):
            saves = 22 + ((index * 3 + day) % 12)
            key = f"G{day}-{index}"
            features.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": str(2000 + index), "player_name": f"Goalie {index}",
                "position_group": "goalies", "team_abbrev": "CCC", "opponent_abbrev": "DDD",
                "venue": "away", "prior_games_available": str(day),
                                "opponent_prior_games_available": str(day // 2), "venue_prior_games_available": str(day // 2),
                "overall_shots_on_goal_last5_avg": "", "overall_saves_last5_avg": str(20 + ((index + day) % 8)),
                "overall_toi_seconds_last5_avg": "", "overall_shots_per_60_last5_avg": "",
                "target_shots_on_goal": "", "target_saves": str(saves),
            })
            targets.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": str(2000 + index), "player_name": f"Goalie {index}",
                "position_group": "goalies", "team_abbrev": "CCC", "opponent_abbrev": "DDD",
                "venue": "away", "target_family": "goalies", "target_observed": str(saves),
                "label_sog_2plus": "", "label_sog_3plus": "", "label_sog_4plus": "",
		"label_goals_1plus": "", "label_goals_2plus": "",
                "label_assists_1plus": "", "label_assists_2plus": "",
                "label_points_1plus": "", "label_points_2plus": "",
                "label_hits_2plus": "", "label_hits_3plus": "", "label_hits_4plus": "",
                "label_blocked_shots_1plus": "", "label_blocked_shots_2plus": "",
                "label_blocked_shots_3plus": "",
                "label_saves_25plus": str(int(saves >= 25)),
                "label_saves_28plus": str(int(saves >= 28)),
                "label_saves_30plus": str(int(saves >= 30)),
            })

    with features_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=feature_fields)
        writer.writeheader()
        writer.writerows(features)
    with targets_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=target_fields)
        writer.writeheader()
        writer.writerows(targets)

    result = build_walk_forward_validation(
        features_path, targets_path, predictions_path, report_path,
        initial_train_fraction=0.50, folds=4,
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert result["evaluated_target_count"] == 6
    assert result["betting_status"] == "NO_BET"
    assert report["requested_folds"] == 4
    assert report["same_date_games_stay_in_same_partition"] is True
    assert all(not name.startswith(("target_", "label_")) for name in report["feature_columns"])
    evaluated_targets = [
        target for target in report["targets"].values()
        if target["status"] == "EVALUATED"
    ]
    assert len(evaluated_targets) == 6

    for target in evaluated_targets:
        assert target["evaluated_fold_count"] == 4
        assert target["aggregate_out_of_fold"]["rows"] > 0
        for fold in target["folds"]:
            assert fold["training_last_date"] < fold["test_first_date"]
            assert fold["status"] == "EVALUATED"

    with predictions_path.open("r", newline="", encoding="utf-8") as handle:
        predictions = list(csv.DictReader(handle))
    assert predictions
    assert all(0 <= float(row["model_probability"]) <= 1 for row in predictions)
    assert all(row["game_date"] >= row["training_cutoff_exclusive"] for row in predictions)
    assert len({(row["target_label"], row["game_id"], row["player_id"]) for row in predictions}) == len(predictions)

    ablation_result = build_feature_ablation(
        features_path, targets_path, tmp_path / "ablation",
        tmp_path / "ablation_report.json", initial_train_fraction=0.50, folds=4,
    )
    ablation = json.loads((tmp_path / "ablation_report.json").read_text(encoding="utf-8"))
    assert ablation_result["targets_compared"] == 6
    assert ablation["same_fold_dates"] is True
    assert ablation["same_out_of_fold_prediction_keys"] is True
    assert ablation["same_actuals_and_cutoffs"] is True
    assert ablation["with_usage_feature_count"] > ablation["without_usage_feature_count"]
    assert sum(
        item["status"] == "COMPARED"
        for item in ablation["targets"].values()
    ) == 6

    group_result = build_feature_group_ablation(
        features_path, targets_path, tmp_path / "group_ablation",
        tmp_path / "group_ablation_report.json", initial_train_fraction=0.50, folds=4,
    )
    group_report = json.loads((tmp_path / "group_ablation_report.json").read_text(encoding="utf-8"))
    assert group_result["variants"] == 4
    assert group_result["targets_compared"] == 18

    assert sum(all(variant["status"] == "EVALUATED" for variant in target.values()) for target in group_report["targets"].values()) == 6

    assert group_report["same_fold_dates"] is True
    assert group_report["same_out_of_fold_prediction_keys"] is True
    assert group_report["same_actuals_and_cutoffs"] is True
    assert group_report["feature_counts"]["none"] < group_report["feature_counts"]["toi_only"]
    assert group_report["feature_counts"]["none"] < group_report["feature_counts"]["shots_per_60_only"]
    assert group_report["feature_counts"]["all"] > group_report["feature_counts"]["toi_only"]
    assert group_report["betting_status"] == "NO_BET"
    assert ablation["betting_status"] == "NO_BET"
    assert sum(
    all(
        variant["status"] == "EVALUATED"
        for variant in target.values()
    )
    for target in group_report["targets"].values()
    ) == 6
    assert group_report["same_fold_dates"] is True
    assert group_report["same_out_of_fold_prediction_keys"] is True
    assert group_report["same_actuals_and_cutoffs"] is True
    assert group_report["feature_counts"]["none"] < group_report["feature_counts"]["toi_only"]
    assert group_report["feature_counts"]["none"] < group_report["feature_counts"]["shots_per_60_only"]
    assert group_report["feature_counts"]["all"] > group_report["feature_counts"]["toi_only"]
    assert group_report["betting_status"] == "NO_BET"
    assert ablation["betting_status"] == "NO_BET"
