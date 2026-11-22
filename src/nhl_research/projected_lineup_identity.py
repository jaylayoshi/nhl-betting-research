"""Resolve projected-lineup names to official NHL roster IDs by exact game/team/name.

This is identity resolution only. RosterSpots is not participation evidence.
No candidate is promoted from EXPECTED and no evidence ledger is modified.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

CANDIDATE_REQUIRED = {
    "game_id", "team_abbrev", "player_name", "participation_status",
    "source_evidence_type", "source_record_id",
}
ROSTER_REQUIRED = {
    "game_id", "team_abbrev", "player_id", "player_name",
    "position_code", "source_url", "source_record_id",
}
OUTPUT_FIELDS = (
    "captured_at_utc", "article_published_date", "event_start_utc",
    "game_date", "game_id", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "source_evidence_type", "source_publisher", "source_url",
    "source_record_id", "source_excerpt", "identity_resolution_status",
    "identity_roster_observed_at_utc", "identity_roster_source_url",
    "identity_roster_source_record_id", "identity_roster_position_code",
)


def _read(path: str | Path, required: set[str]) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{path} missing required columns: {', '.join(missing)}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _key(value: str) -> str:
    # Unicode canonical equivalence and whitespace only; no fuzzy/punctuation matching.
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def resolve_projected_lineup_identities(
    candidates_csv: str | Path,
    roster_players_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    candidates = _read(candidates_csv, CANDIDATE_REQUIRED)
    roster = _read(roster_players_csv, ROSTER_REQUIRED)

    index: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    roster_games: set[str] = set()
    for number, row in enumerate(roster, start=2):
        if not row["game_id"] or not row["team_abbrev"] or not row["player_name"]:
            raise ValueError(f"Roster row {number} has blank game/team/player identity.")
        if not row["player_id"].isdigit() or int(row["player_id"]) <= 0:
            raise ValueError(f"Roster row {number} has invalid numeric player_id.")
        if not row["source_url"].startswith("https://api-web.nhle.com/"):
            raise ValueError(f"Roster row {number} is not from the official NHL API.")
        roster_games.add(row["game_id"])
        index[(row["game_id"], row["team_abbrev"], _key(row["player_name"]))].append(row)

    output: list[dict[str, str]] = []
    counts: Counter[str] = Counter()
    matched_ids: set[tuple[str, str, str]] = set()
    for number, candidate in enumerate(candidates, start=2):
        if candidate["participation_status"] != "EXPECTED":
            raise ValueError(f"Candidate row {number} is not EXPECTED; refusing status mutation.")
        if candidate["source_evidence_type"] != "OFFICIAL_PROJECTED_LINEUP":
            raise ValueError(f"Candidate row {number} has unexpected evidence type.")
        key = (candidate["game_id"], candidate["team_abbrev"], _key(candidate["player_name"]))
        matches = index.get(key, [])
        row = {field: candidate.get(field, "") for field in OUTPUT_FIELDS}
        row["player_id"] = ""
        row["position_group"] = ""
        row["identity_roster_observed_at_utc"] = ""
        row["identity_roster_source_url"] = ""
        row["identity_roster_source_record_id"] = ""
        row["identity_roster_position_code"] = ""
        if len(matches) == 1:
            match = matches[0]
            row["player_id"] = match["player_id"]
            row["position_group"] = "goalies" if match["position_code"] == "G" else "skaters"
            row["identity_resolution_status"] = "EXACT_GAME_TEAM_NAME_MATCH"
            row["identity_roster_observed_at_utc"] = match["captured_at_utc"]
            row["identity_roster_source_url"] = match["source_url"]
            row["identity_roster_source_record_id"] = match["source_record_id"]
            row["identity_roster_position_code"] = match["position_code"]
            matched_ids.add((candidate["game_id"], candidate["team_abbrev"], match["player_id"]))
        elif len(matches) > 1:
            row["identity_resolution_status"] = "AMBIGUOUS_MULTIPLE_ROSTER_MATCHES"
        elif candidate["game_id"] not in roster_games:
            row["identity_resolution_status"] = "NO_ROSTER_OBSERVATION_FOR_GAME"
        else:
            row["identity_resolution_status"] = "PLAYER_NOT_LISTED_IN_ROSTER_OBSERVATION"
        # Explicitly preserve expected status regardless of identity resolution.
        row["participation_status"] = "EXPECTED"
        counts[row["identity_resolution_status"]] += 1
        output.append(row)

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    report: dict[str, Any] = {
        "candidate_rows": len(candidates),
        "roster_player_rows": len(roster),
        "roster_games_with_observations": len(roster_games),
        "exact_identity_matches": counts["EXACT_GAME_TEAM_NAME_MATCH"],
        "unresolved_no_roster_observation": counts["NO_ROSTER_OBSERVATION_FOR_GAME"],
        "unresolved_player_not_listed": counts["PLAYER_NOT_LISTED_IN_ROSTER_OBSERVATION"],
        "ambiguous_matches": counts["AMBIGUOUS_MULTIPLE_ROSTER_MATCHES"],
        "unique_matched_game_team_player_ids": len(matched_ids),
        "identity_resolution_counts": dict(sorted(counts.items())),
        "confirmed_rows": 0,
        "expected_rows_preserved": sum(r["participation_status"] == "EXPECTED" for r in output),
        "permanent_ledger_modified": False,
        "status": "IDENTITIES_RESOLVED" if counts["EXACT_GAME_TEAM_NAME_MATCH"] else "NO_EXACT_IDENTITY_MATCHES",
        "betting_status": "NO_BET",
        "limitations": [
            "Identity resolution requires exact game ID, team abbreviation, and Unicode-normalized full player name.",
            "No fuzzy matching, partial-name matching, roster-wide matching, or cross-game matching is performed.",
            "A unique match supplies a player ID and position only; it does not prove participation or dressing.",
            "Every candidate remains EXPECTED, including exact identity matches.",
            "NHL gamecenter rosterSpots is a source listing, not proof a player dressed or a goalie started.",
            "Unmatched and ambiguous candidates remain unresolved; no player ID is guessed.",
            "This output is staging-only and never modifies the permanent evidence ledger.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Resolve projected lineup player IDs by exact NHL roster identity.")
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--roster-players", required=True)
    parser.add_argument("--output", default="data/processed/nhl_projected_lineup_resolved.csv")
    parser.add_argument("--report", default="data/processed/nhl_projected_lineup_identity_report.json")
    args = parser.parse_args()
    report = resolve_projected_lineup_identities(
        args.candidates, args.roster_players, args.output, args.report,
    )
    print("Projected lineup identity resolution complete.")
    for key in ("candidate_rows", "exact_identity_matches", "unresolved_no_roster_observation",
                "unresolved_player_not_listed", "ambiguous_matches", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("All resolved players remain EXPECTED; no evidence ledger update occurred.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
