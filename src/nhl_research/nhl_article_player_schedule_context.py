"""Add schedule-context review hints to article player mentions.

This is a team/time relevance filter only. It does not link an article to a
specific game, establish that the article discusses that game, or verify status.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

INPUT_FIELDS = {
    "captured_at_utc", "article_url", "source_record_id",
    "matched_player_name", "matched_player_id", "matched_team_abbrev",
    "identity_match_status", "review_status", "game_identity_status",
    "participation_status",
}
SCHEDULE_FIELDS = {
    "observed_at_utc", "event_start_utc", "game_id",
    "home_team_abbrev", "away_team_abbrev", "source_url",
}
ADDED_FIELDS = (
    "schedule_context_status", "candidate_team_game_count",
    "candidate_team_game_ids", "nearest_candidate_team_game_start_utc",
    "schedule_observed_at_utc", "schedule_context_review_status",
)


def _parse_utc(value: str, field: str) -> datetime:
    if not value:
        raise ValueError(f"{field} must be a non-empty UTC timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _read_csv(path: str | Path, required: set[str]) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{path} missing required columns: {', '.join(missing)}")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def build_article_schedule_context(
    mentions_csv: str | Path,
    schedule_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
) -> dict:
    mentions = _read_csv(mentions_csv, INPUT_FIELDS)
    schedule = _read_csv(schedule_csv, SCHEDULE_FIELDS)
    if not schedule:
        raise ValueError("Schedule input is empty; refusing to label relevance without schedule coverage.")

    schedule_observations = {_parse_utc(row["observed_at_utc"], "schedule observed_at_utc") for row in schedule}
    if len(schedule_observations) != 1:
        raise ValueError("Schedule rows must share one observation timestamp.")
    observed_at = next(iter(schedule_observations))
    games = []
    seen_game_ids = set()
    for number, row in enumerate(schedule, start=2):
        game_id = row["game_id"]
        if not game_id.isdigit() or int(game_id) <= 0 or game_id in seen_game_ids:
            raise ValueError(f"Schedule row {number} has an invalid or duplicate game ID.")
        seen_game_ids.add(game_id)
        home, away = row["home_team_abbrev"].upper(), row["away_team_abbrev"].upper()
        if not home or not away or home == away:
            raise ValueError(f"Schedule row {number} has invalid team abbreviations.")
        if not row["source_url"].startswith("https://api-web.nhle.com/v1/"):
            raise ValueError(f"Schedule row {number} is not from the official NHL API.")
        games.append({
            "game_id": game_id,
            "start": _parse_utc(row["event_start_utc"], "event_start_utc"),
            "home": home,
            "away": away,
        })

    output = []
    statuses = Counter()
    for number, row in enumerate(mentions, start=2):
        if row["review_status"] != "UNREVIEWED":
            raise ValueError(f"Mention row {number} must remain UNREVIEWED.")
        if row["game_identity_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Mention row {number} must not have an established game identity.")
        if row["participation_status"] != "NOT_ESTABLISHED":
            raise ValueError(f"Mention row {number} must not have an established participation status.")
        captured_at = _parse_utc(row["captured_at_utc"], "mention captured_at_utc")
        if observed_at > captured_at:
            raise ValueError("Schedule observation must not occur after the article mention capture.")
        team = row["matched_team_abbrev"].upper()
        if not team:
            status = "NO_TEAM_IDENTITY_FOR_CONTEXT"
            upcoming = []
        else:
            upcoming = sorted(
                (game for game in games if team in {game["home"], game["away"]}
                 and game["start"] > captured_at),
                key=lambda game: (game["start"], int(game["game_id"])),
            )
            status = "TEAM_HAS_UPCOMING_SCHEDULED_GAME" if upcoming else "NO_UPCOMING_TEAM_GAME_IN_SCHEDULE"
        statuses[status] += 1
        output.append({
            **row,
            "schedule_context_status": status,
            "candidate_team_game_count": str(len(upcoming)),
            "candidate_team_game_ids": ";".join(game["game_id"] for game in upcoming),
            "nearest_candidate_team_game_start_utc": (
                upcoming[0]["start"].isoformat().replace("+00:00", "Z") if upcoming else ""
            ),
            "schedule_observed_at_utc": observed_at.isoformat().replace("+00:00", "Z"),
            "schedule_context_review_status": "UNREVIEWED",
        })

    fields = list(mentions[0].keys()) if mentions else sorted(INPUT_FIELDS)
    fields.extend(field for field in ADDED_FIELDS if field not in fields)
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(output)

    report = {
        "input_mention_rows": len(mentions),
        "output_rows": len(output),
        "schedule_game_rows": len(games),
        "schedule_observed_at_utc": observed_at.isoformat().replace("+00:00", "Z"),
        "schedule_context_status_counts": dict(sorted(statuses.items())),
        "all_context_rows_unreviewed": True,
        "specific_game_assignments": 0,
        "player_status_claims_created": 0,
        "participation_claims_created": 0,
        "evidence_ledger_modified": False,
        "betting_status": "NO_BET",
        "status": "ARTICLE_SCHEDULE_CONTEXT_BUILT" if output else "NO_ARTICLE_MENTIONS",
        "limitations": [
            "A team having a future scheduled game is only a review hint; it does not show that the article concerns that game.",
            "Candidate game IDs are team-level context only and are never assigned to the article or player mention.",
            "Article capture time is not a publication time and does not establish when the underlying claim was made.",
            "No article text is classified as current versus historical; human review of the full source passage remains required.",
            "No injury, scratch, availability, dressing, participation, or goalie-start claim is created.",
            "All source review states remain UNREVIEWED and NOT_ESTABLISHED; the permanent evidence ledger is untouched.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Add non-binding team schedule context to NHL article player mentions.")
    parser.add_argument("--mentions", default="data/processed/nhl_article_player_mention_candidates.csv")
    parser.add_argument("--schedule", default="data/processed/monitor_schedule.csv")
    parser.add_argument("--output", default="data/processed/nhl_article_player_schedule_context.csv")
    parser.add_argument("--report", default="data/processed/nhl_article_player_schedule_context_report.json")
    args = parser.parse_args()
    report = build_article_schedule_context(args.mentions, args.schedule, args.output, args.report)
    for key in ("input_mention_rows", "output_rows", "schedule_game_rows",
                "schedule_context_status_counts", "specific_game_assignments",
                "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("Schedule context is a review hint only; no game or player-status claims were created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
