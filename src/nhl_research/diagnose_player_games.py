""""Print source-level details for the player-game audit's two consistency checks."""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any


def _number(row: dict[str, str], field: str) -> float | None:
    value = (row.get(field) or "").strip()
    if not value:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def diagnose_player_games(csv_path: str | Path) -> list[dict[str, Any]]:
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Player-game CSV not found: {path}")

    failures: list[dict[str, Any]] = []
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"game_id", "game_date", "team_side", "team_abbrev", "player_id",
                    "player_name", "position", "position_group", "played", "goals",
                    "shots_on_goal", "saves", "saves_method", "shots_against",
                    "goals_against", "player_stats_json"}
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("CSV is missing diagnostic columns: " + ", ".join(missing))

        for row_number, row in enumerate(reader, start=2):
            group = (row.get("position_group") or "").strip()
            played = (row.get("played") or "").strip().lower() == "true"
            reasons: list[str] = []

            if group == "goalies" and played:
                saves = _number(row, "saves")
                shots_against = _number(row, "shots_against")
                goals_against = _number(row, "goals_against")
                if (saves is not None and shots_against is not None
                        and goals_against is not None
                        and saves != shots_against - goals_against):
                    reasons.append("goalie_saves_reconciliation")

            if group in {"forwards", "defense"}:
                goals = _number(row, "goals")
                sog = _number(row, "shots_on_goal")
                if goals is not None and sog is not None and goals > sog:
                    reasons.append("goals_exceed_shots_on_goal")

            if not reasons:
                continue

            raw_stats = (row.get("player_stats_json") or "").strip()
            try:
                parsed_stats: Any = json.loads(raw_stats) if raw_stats else None
            except json.JSONDecodeError:
                parsed_stats = {"unparsed_raw_value": raw_stats}

            failures.append({
                "csv_row_number": row_number,
                "failure_types": reasons,
                "game_date": row.get("game_date", ""),
                "game_id": row.get("game_id", ""),
                "team_side": row.get("team_side", ""),
                "team_abbrev": row.get("team_abbrev", ""),
                "player_id": row.get("player_id", ""),
                "player_name": row.get("player_name", ""),
                "position": row.get("position", ""),
                "position_group": group,
                "played": row.get("played", ""),
                "goals": row.get("goals", ""),
                "shots_on_goal": row.get("shots_on_goal", ""),
                "saves": row.get("saves", ""),
                "saves_method": row.get("saves_method", ""),
                "shots_against": row.get("shots_against", ""),
                "goals_against": row.get("goals_against", ""),
                "save_pctg": row.get("save_pctg", ""),
                "player_stats_json": parsed_stats,
            })
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Print source-level details for goalie-save and goals/SOG audit mismatches."
    )
    parser.add_argument("--input", default="data/processed/player_games.csv")
    args = parser.parse_args()
    failures = diagnose_player_games(args.input)
    print("PLAYER-GAME DIAGNOSTICS BEGIN")
    print(f"diagnostic_records: {len(failures)}")
    for item in failures:
        print(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    print("PLAYER-GAME DIAGNOSTICS END")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
