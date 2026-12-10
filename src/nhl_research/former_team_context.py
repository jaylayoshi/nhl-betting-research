"""Research-only former-team first-meeting context from reviewed trade evidence.

This module never infers trades from names or rumours. A positive flag requires a
confirmed trade-ledger row and sufficient archived game-history coverage.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

TRADE_FIELDS = (
    "player_id", "former_team_abbrev", "new_team_abbrev", "trade_date",
    "review_status", "source_name", "source_url", "source_published_at_utc",
    "retrieved_at_utc", "evidence_note",
)
SLATE_FIELDS = (
    "game_id", "game_date", "player_id", "player_name",
    "team_abbrev", "opponent_abbrev",
)
HISTORY_FIELDS = ("game_id", "game_date", "team_abbrev")


def _read(path: str | Path, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} CSV not found: {source}")
    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(required) - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{label} CSV is missing required columns: " + ", ".join(missing))
        return [
            {field: (row.get(field) or "").strip() for field in required}
            for row in reader
        ]


def _date(value: str, field: str, row_number: int) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {row_number}: {field} must be YYYY-MM-DD.") from exc


def _utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: {field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _team(value: str, field: str, row_number: int) -> str:
    normalized = value.strip().upper()
    if not normalized or len(normalized) > 4 or not normalized.isalpha():
        raise ValueError(f"Row {row_number}: {field} must be a valid team abbreviation.")
    return normalized


def build_former_team_context(
    trade_csv: str | Path,
    slate_csv: str | Path,
    history_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    """Identify confirmed first scheduled team meetings after a reviewed trade."""
    trades = _read(trade_csv, TRADE_FIELDS, "Trade ledger")
    slate = _read(slate_csv, SLATE_FIELDS, "Scheduled player slate")
    history = _read(history_csv, HISTORY_FIELDS, "Historical player-game dataset")

    trade_by_player: dict[int, list[dict[str, Any]]] = defaultdict(list)
    seen_trades: set[tuple[int, str, str]] = set()
    for i, raw in enumerate(trades, start=2):
        if not all(raw.values()):
            raise ValueError(f"Trade ledger row {i}: all required fields must be populated.")
        try:
            player_id = int(raw["player_id"])
        except ValueError as exc:
            raise ValueError(f"Trade ledger row {i}: player_id must be an integer.") from exc
        if player_id <= 0:
            raise ValueError(f"Trade ledger row {i}: player_id must be positive.")
        trade_date = _date(raw["trade_date"], "trade_date", i)
        _utc(raw["source_published_at_utc"], "source_published_at_utc", i)
        _utc(raw["retrieved_at_utc"], "retrieved_at_utc", i)
        if not raw["source_url"].startswith("https://"):
            raise ValueError(f"Trade ledger row {i}: source_url must use HTTPS.")
        status = raw["review_status"].upper()
        if status not in {"CONFIRMED", "UNVERIFIED"}:
            raise ValueError(f"Trade ledger row {i}: review_status must be CONFIRMED or UNVERIFIED.")
        former = _team(raw["former_team_abbrev"], "former_team_abbrev", i)
        new = _team(raw["new_team_abbrev"], "new_team_abbrev", i)
        if former == new:
            raise ValueError(f"Trade ledger row {i}: former and new teams must differ.")
        key = (player_id, former, raw["trade_date"])
        if key in seen_trades:
            raise ValueError(f"Trade ledger row {i}: duplicate player/former-team/trade-date record.")
        seen_trades.add(key)
        trade_by_player[player_id].append({
            **raw, "player_id": player_id, "trade_date_value": trade_date,
            "former_team_abbrev": former, "new_team_abbrev": new,
            "review_status": status,
        })

    # The archive is game-level evidence: infer each game's two teams from all
    # player rows, not from whether this particular player appeared in it.
    teams_by_game: dict[str, dict[str, Any]] = {}
    for i, raw in enumerate(history, start=2):
        if not all(raw.values()):
            raise ValueError(f"Historical dataset row {i}: required fields must be populated.")
        game_date = _date(raw["game_date"], "game_date", i)
        game_id = raw["game_id"]
        if not game_id.isdigit() or int(game_id) <= 0:
            raise ValueError(f"Historical dataset row {i}: game_id must be a positive integer.")
        team = _team(raw["team_abbrev"], "team_abbrev", i)
        entry = teams_by_game.setdefault(game_id, {"game_date": game_date, "teams": set()})
        if entry["game_date"] != game_date:
            raise ValueError(f"Historical dataset has conflicting dates for game_id {game_id}.")
        entry["teams"].add(team)

    history_start = min((entry["game_date"] for entry in teams_by_game.values()), default=None)
    output: list[dict[str, Any]] = []
    seen_slate: set[tuple[str, int]] = set()
    for i, raw in enumerate(slate, start=2):
        if not all(raw.values()):
            raise ValueError(f"Scheduled slate row {i}: all required fields must be populated.")
        try:
            game_id, player_id = int(raw["game_id"]), int(raw["player_id"])
        except ValueError as exc:
            raise ValueError(f"Scheduled slate row {i}: game_id and player_id must be integers.") from exc
        if game_id <= 0 or player_id <= 0:
            raise ValueError(f"Scheduled slate row {i}: game_id and player_id must be positive.")
        game_date = _date(raw["game_date"], "game_date", i)
        team = _team(raw["team_abbrev"], "team_abbrev", i)
        opponent = _team(raw["opponent_abbrev"], "opponent_abbrev", i)
        if team == opponent:
            raise ValueError(f"Scheduled slate row {i}: team and opponent must differ.")
        key = (str(game_id), player_id)
        if key in seen_slate:
            raise ValueError(f"Scheduled slate row {i}: duplicate player/game key.")
        seen_slate.add(key)

        matching = [
            trade for trade in trade_by_player.get(player_id, [])
            if trade["former_team_abbrev"] == opponent
            and trade["new_team_abbrev"] == team
            and trade["trade_date_value"] < game_date
        ]
        base = {
            "game_id": game_id, "game_date": game_date.isoformat(),
            "player_id": player_id, "player_name": raw["player_name"],
            "team_abbrev": team, "opponent_abbrev": opponent,
            "flag": "", "status": "", "trade_date": "",
            "former_team_abbrev": "", "source_name": "", "source_url": "",
            "source_published_at_utc": "", "retrieved_at_utc": "",
            "evidence_note": "", "prior_team_meetings_since_trade": "",
            "history_start_date": history_start.isoformat() if history_start else "",
            "review_method": "AUTOMATED_FROM_REVIEWED_TRADE_LEDGER_AND_ARCHIVED_BOXSCORES",
        }
        if not matching:
            base.update(status="NOT_FOUND", evidence_note="No matching reviewed trade record for this player, current team, and scheduled opponent.")
            output.append(base)
            continue

        trade = max(matching, key=lambda item: item["trade_date_value"])
        base.update({
            "trade_date": trade["trade_date"],
            "former_team_abbrev": trade["former_team_abbrev"],
            "source_name": trade["source_name"],
            "source_url": trade["source_url"],
            "source_published_at_utc": trade["source_published_at_utc"],
            "retrieved_at_utc": trade["retrieved_at_utc"],
            "evidence_note": trade["evidence_note"],
        })
        if trade["review_status"] != "CONFIRMED":
            base.update(status="UNVERIFIED", evidence_note="Trade evidence has not been confirmed by review. " + trade["evidence_note"])
            output.append(base)
            continue
        if history_start is None or history_start > trade["trade_date_value"]:
            base.update(status="DATA_UNAVAILABLE", evidence_note="Archived game history begins after the trade date; first meeting cannot be established.")
            output.append(base)
            continue

        prior_meetings = [
            game_id for game_id, entry in teams_by_game.items()
            if trade["trade_date_value"] < entry["game_date"] < game_date
            and {team, opponent}.issubset(entry["teams"])
        ]
        base["prior_team_meetings_since_trade"] = len(prior_meetings)
        if prior_meetings:
            base.update(status="NOT_FIRST_MEETING", evidence_note=f"Archived game history shows {len(prior_meetings)} earlier meeting(s) between the teams after the trade.")
        else:
            base.update(
                flag="FORMER_TEAM_FIRST_MEETING",
                status="CONFIRMED",
                evidence_note="Confirmed trade record; no earlier archived game between the player's current team and former team was found after the trade date.",
            )
        output.append(base)

    output.sort(key=lambda row: (row["game_date"], row["game_id"], row["player_id"]))
    fields = list(output[0]) if output else [
        "game_id", "game_date", "player_id", "player_name", "team_abbrev",
        "opponent_abbrev", "flag", "status", "trade_date", "former_team_abbrev",
        "source_name", "source_url", "source_published_at_utc", "retrieved_at_utc",
        "evidence_note", "prior_team_meetings_since_trade", "history_start_date", "review_method",
    ]
    destination = Path(output_csv)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output)

    counts = {status: sum(row["status"] == status for row in output)
              for status in ("CONFIRMED", "UNVERIFIED", "NOT_FOUND", "DATA_UNAVAILABLE", "NOT_FIRST_MEETING")}
    report = {
        "scheduled_player_rows": len(output),
        "former_team_first_meeting_flags": sum(row["flag"] == "FORMER_TEAM_FIRST_MEETING" for row in output),
        "status_counts": counts,
        "historical_games": len(teams_by_game),
        "history_start_date": history_start.isoformat() if history_start else None,
        "trade_ledger_rows": len(trades),
        "research_only": True,
        "betting_status": "NO_BET",
        "limitations": [
            "Trade events must be manually reviewed and entered with public source provenance; this module does not discover or infer trades.",
            "A CONFIRMED flag requires archived history to begin on or before the trade date and no earlier archived matchup between the two teams.",
            "Missing or incomplete archived games can conceal an earlier meeting; source archive coverage must be reviewed before relying on the flag.",
            "The flag describes a first team meeting after a trade, not the player's emotions or motivation.",
            "This output must not affect model probabilities, candidate eligibility, scores, thresholds, ticket construction, or any ticket category.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "scheduled_player_rows": len(output),
        "former_team_first_meeting_flags": report["former_team_first_meeting_flags"],
        "status_counts": counts,
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build research-only former-team first-meeting context.")
    parser.add_argument("--trades", default="data/market/player_trade_events.csv")
    parser.add_argument("--slate", required=True, help="Upcoming player slate with game/player/team/opponent identity.")
    parser.add_argument("--history", default="data/processed/player_games.csv")
    parser.add_argument("--output", default="data/processed/former_team_context.csv")
    parser.add_argument("--report", default="data/processed/former_team_context_report.json")
    args = parser.parse_args()
    result = build_former_team_context(args.trades, args.slate, args.history, args.output, args.report)
    print("Former-team context report complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("Research-only; no predictions or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
