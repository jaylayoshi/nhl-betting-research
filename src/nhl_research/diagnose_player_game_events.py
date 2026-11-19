"""Read-only investigation of player-game quality discrepancies using NHL play-by-play."""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .nhl_api import fetch_play_by_play


def _number(row: dict[str, str], key: str) -> float | None:
    value = (row.get(key) or "").strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def diagnose_events(input_path: str | Path) -> dict[str, Any]:
    """Fetch PBP only for games containing the known goalie/SOG discrepancies."""
    path = Path(input_path)
    if not path.is_file():
        raise FileNotFoundError(f"Player-game CSV not found: {path}")

    affected: dict[int, list[dict[str, Any]]] = defaultdict(list)
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {
            "game_id", "game_date", "player_id", "player_name", "position_group",
            "played", "goals", "shots_on_goal", "saves", "shots_against",
            "goals_against", "save_pctg",
        }
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("CSV is missing event-diagnostic columns: " + ", ".join(missing))
        for row in reader:
            group = (row.get("position_group") or "").strip()
            played = (row.get("played") or "").strip().lower() == "true"
            reasons = []
            if group == "goalies" and played:
                saves, sa, ga = (_number(row, k) for k in ("saves", "shots_against", "goals_against"))
                if saves is not None and sa is not None and ga is not None and saves != sa - ga:
                    reasons.append("goalie_saves_reconciliation")
            elif group in {"forwards", "defense"}:
                goals, sog = _number(row, "goals"), _number(row, "shots_on_goal")
                if goals is not None and sog is not None and goals > sog:
                    reasons.append("goals_exceed_shots_on_goal")
            if reasons:
                try:
                    game_id = int(row["game_id"])
                    player_id = int(row["player_id"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("Invalid game_id/player_id in diagnostic CSV.") from exc
                affected[game_id].append({
                    "failure_types": reasons,
                    "game_date": row.get("game_date", ""),
                    "player_id": player_id,
                    "player_name": row.get("player_name", ""),
                    "position_group": group,
                    "goals": row.get("goals", ""),
                    "shots_on_goal": row.get("shots_on_goal", ""),
                    "saves": row.get("saves", ""),
                    "shots_against": row.get("shots_against", ""),
                    "goals_against": row.get("goals_against", ""),
                    "save_pctg": row.get("save_pctg", ""),
                })

    results = []
    for game_id in sorted(affected):
        payload, retrieved_at, source_url = fetch_play_by_play(game_id)
        goal_events = []
        for play in payload["plays"]:
            if play.get("typeDescKey") != "goal":
                continue
            goal_events.append({
                "event_id": play.get("eventId"),
                "period_descriptor": play.get("periodDescriptor"),
                "time_in_period": play.get("timeInPeriod"),
                "time_remaining": play.get("timeRemaining"),
                "situation_code": play.get("situationCode"),
                "details": play.get("details", {}),
            })
        results.append({
            "game_id": game_id,
            "game_date": affected[game_id][0]["game_date"],
            "source_url": source_url,
            "retrieved_at": retrieved_at,
            "affected_player_rows": affected[game_id],
            "goal_events": goal_events,
            "goal_event_count": len(goal_events),
        })
    return {
        "diagnostic_type": "read_only_nhl_play_by_play_investigation",
        "games_requested": len(affected),
        "games_returned": len(results),
        "affected_rows": sum(len(v) for v in affected.values()),
        "games": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Investigate player-game audit discrepancies with NHL play-by-play."
    )
    parser.add_argument("--input", default="data/processed/player_games.csv")
    parser.add_argument(
        "--output", default="data/processed/player_game_event_diagnostics.json"
    )
    args = parser.parse_args()
    report = diagnose_events(args.input)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("NHL PLAY-BY-PLAY DIAGNOSTICS COMPLETE")
    print(f"games_requested: {report['games_requested']}")
    print(f"games_returned: {report['games_returned']}")
    print(f"affected_rows: {report['affected_rows']}")
    print(f"goal_events_returned: {sum(g['goal_event_count'] for g in report['games'])}")
    print(f"output: {output}")
    print("No source statistics or quality rules were changed.")
    print("MATCHED GOAL EVENTS BEGIN")
    for game in report["games"]:
        for affected_row in game["affected_player_rows"]:
            player_id = affected_row["player_id"]
            group = affected_row["position_group"]
            matched = []
            for event in game["goal_events"]:
                details = event.get("details") or {}
                if group == "goalies":
                    is_match = details.get("goalieInNetId") == player_id
                else:
                    is_match = details.get("scoringPlayerId") == player_id
                if is_match:
                    matched.append({
                        "event_id": event.get("event_id"),
                        "period": event.get("period_descriptor"),
                        "time": event.get("time_in_period"),
                        "situation_code": event.get("situation_code"),
                        "details": details,
                    })
            print(json.dumps({
                "game_id": game["game_id"],
                "game_date": game["game_date"],
                "affected_player": affected_row,
                "matched_goal_events": matched,
            }, ensure_ascii=False, sort_keys=True))
    print("MATCHED GOAL EVENTS END")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
