import csv
from datetime import date, timedelta

from nhl_research.baseline_models import build_baseline_models


def test_baseline_models_use_chronological_holdout_and_lagged_features(tmp_path):
    features_path = tmp_path / "features.csv"
    targets_path = tmp_path / "targets.csv"
    predictions_path = tmp_path / "predictions.csv"
    report_path = tmp_path / "report.json"

    feature_fields = [
        "game_id", "game_date", "season", "game_type", "player_id", "player_name",
        "position_group", "team_abbrev", "opponent_abbrev", "venue",
        "prior_games_available", "opponent_prior_games_available", "venue_prior_games_available",
        "overall_shots_on_goal_last5_avg", "overall_saves_last5_avg",
        "target_shots_on_goal", "target_saves",
    ]
    label_fields = [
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
            player_id = str(1000 + index)
            shots = (index + day) % 5
            key = f"S{day}-{index}"
            features.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": player_id, "player_name": f"Skater {index}",
                "position_group": "forwards", "team_abbrev": "AAA", "opponent_abbrev": "BBB",
                "venue": "home", "prior_games_available": str(day),
                "opponent_prior_games_available": str(day // 2), "venue_prior_games_available": str(day // 2),
                "overall_shots_on_goal_last5_avg": str((index + day % 3) / 2),
                "overall_saves_last5_avg": "",
                "target_shots_on_goal": str(shots), "target_saves": "",
            })
            targets.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": player_id, "player_name": f"Skater {index}",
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
            player_id = str(2000 + index)
            saves = 22 + ((index * 3 + day) % 12)
            key = f"G{day}-{index}"
            features.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": player_id, "player_name": f"Goalie {index}",
                "position_group": "goalies", "team_abbrev": "CCC", "opponent_abbrev": "DDD",
                "venue": "away", "prior_games_available": str(day),
                "opponent_prior_games_available": str(day // 2), "venue_prior_games_available": str(day // 2),
                "overall_shots_on_goal_last5_avg": "",
                "overall_saves_last5_avg": str(20 + ((index + day) % 8)),
                "target_shots_on_goal": "", "target_saves": str(saves),
            })
            targets.append({
                "game_id": key, "game_date": game_date, "season": "20242025",
                "game_type": "2", "player_id": player_id, "player_name": f"Goalie {index}",
                "position_group": "goalies", "team_abbrev": "CCC", "opponent_abbrev": "DDD",
                "venue": "away", "target_family": "goalies", "target_observed": str(saves),
                "label_goals_1plus": "", "label_goals_2plus": "",
                "label_assists_1plus": "", "label_assists_2plus": "",
                "label_points_1plus": "", "label_points_2plus": "",
                "label_hits_2plus": "", "label_hits_3plus": "", "label_hits_4plus": "",
                "label_blocked_shots_1plus": "", "label_blocked_shots_2plus": "",
                "label_blocked_shots_3plus": "",
                "label_sog_2plus": "", "label_sog_3plus": "", "label_sog_4plus": "",
                "label_saves_25plus": str(int(saves >= 25)),
                "label_saves_28plus": str(int(saves >= 28)),
                "label_saves_30plus": str(int(saves >= 30)),
            })

    with features_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=feature_fields)
        writer.writeheader()
        writer.writerows(features)
    with targets_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=label_fields)
        writer.writeheader()
        writer.writerows(targets)

    result = build_baseline_models(features_path, targets_path, predictions_path, report_path)
    assert result["evaluated_target_count"] == 6
    assert result["betting_status"] == "NO_BET"

    import json
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["date_split"]["training_last_date"] < report["date_split"]["holdout_first_date"]
    assert report["date_split"]["same_date_games_stay_in_same_partition"] is True
    assert sum(item["status"] == "EVALUATED" for item in report["targets"].values()) == 6
    assert all(not name.startswith(("target_", "label_")) for name in report["feature_columns"])

    with predictions_path.open("r", newline="", encoding="utf-8") as handle:
        predictions = list(csv.DictReader(handle))
    assert predictions
    assert all(row["game_date"] >= report["date_split"]["holdout_first_date"] for row in predictions)
    assert all(0 <= float(row["model_probability"]) <= 1 for row in predictions)
