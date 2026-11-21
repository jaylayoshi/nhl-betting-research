"""Validate reviewed, timestamped evidence before creating the prospective player slate.

This is a human-reviewed evidence gate. It does not scrape lineups or authenticate
the publisher automatically. Unreviewed/non-official confirmation claims are held.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

SOURCE_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "source_published_at_utc", "source_type",
    "source_claim", "source_evidence_type", "source_publisher", "source_review_status",
    "reviewed_at_utc", "review_player_identity", "review_team_identity",
    "review_claim_support", "source_evidence_excerpt", "source_evidence_locator",
    "source_url", "source_record_id",
)
OUTPUT_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "participation_status", "source_evidence_type", "source_evidence_excerpt",
    "source_evidence_locator", "review_player_identity", "review_team_identity",
    "review_claim_support", "source_url", "source_record_id",
)
SOURCE_TYPES = {"OFFICIAL_NHL", "OFFICIAL_TEAM", "CREDIBLE_MEDIA", "OTHER"}
CLAIM_STATUS = {
    "CONFIRMED_DRESSED": "CONFIRMED",
    "PROJECTED_TO_PLAY": "EXPECTED",
    "QUESTIONABLE": "QUESTIONABLE",
    "OUT": "OUT",
    "SCRATCHED": "OUT",
    "GOALIE_CONFIRMED_START": "CONFIRMED",
    "GOALIE_EXPECTED_START": "EXPECTED",
}
OFFICIAL_TYPES = {"OFFICIAL_NHL", "OFFICIAL_TEAM"}
OFFICIAL_NHL_HOST = "nhl.com"
OFFICIAL_TEAM_PAGES = {
    "ANA": ("Anaheim Ducks", "ducks"),
    "BOS": ("Boston Bruins", "bruins"),
    "BUF": ("Buffalo Sabres", "sabres"),
    "CGY": ("Calgary Flames", "flames"),
    "CAR": ("Carolina Hurricanes", "hurricanes"),
    "CHI": ("Chicago Blackhawks", "blackhawks"),
    "COL": ("Colorado Avalanche", "avalanche"),
    "CBJ": ("Columbus Blue Jackets", "bluejackets"),
    "DAL": ("Dallas Stars", "stars"),
    "DET": ("Detroit Red Wings", "redwings"),
    "EDM": ("Edmonton Oilers", "oilers"),
    "FLA": ("Florida Panthers", "panthers"),
    "LAK": ("Los Angeles Kings", "kings"),
    "MIN": ("Minnesota Wild", "wild"),
    "MTL": ("Montréal Canadiens", "canadiens"),
    "NSH": ("Nashville Predators", "predators"),
    "NJD": ("New Jersey Devils", "devils"),
    "NYI": ("New York Islanders", "islanders"),
    "NYR": ("New York Rangers", "rangers"),
    "OTT": ("Ottawa Senators", "senators"),
    "PHI": ("Philadelphia Flyers", "flyers"),
    "PIT": ("Pittsburgh Penguins", "penguins"),
    "SJS": ("San Jose Sharks", "sharks"),
    "SEA": ("Seattle Kraken", "kraken"),
    "STL": ("St. Louis Blues", "blues"),
    "TBL": ("Tampa Bay Lightning", "lightning"),
    "TOR": ("Toronto Maple Leafs", "mapleleafs"),
    "UTA": ("Utah Mammoth", "utah"),
    "VAN": ("Vancouver Canucks", "canucks"),
    "VGK": ("Vegas Golden Knights", "goldenknights"),
    "WSH": ("Washington Capitals", "capitals"),
    "WPG": ("Winnipeg Jets", "jets"),
}
CONFIRMED_CLAIMS = {"CONFIRMED_DRESSED", "GOALIE_CONFIRMED_START"}
EVIDENCE_TYPES = {
    "OFFICIAL_GAME_ROSTER", "OFFICIAL_LINEUP_ANNOUNCEMENT",
    "OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT", "OFFICIAL_GAME_PREVIEW",
    "OFFICIAL_PROJECTED_LINEUP", "OFFICIAL_INJURY_REPORT", "OTHER",
}
SKATER_CONFIRMATION_EVIDENCE = {"OFFICIAL_GAME_ROSTER", "OFFICIAL_LINEUP_ANNOUNCEMENT"}


def _validate_official_source(row: dict[str, Any], row_number: int) -> None:
    """Require official claims to use the NHL's official NHL.com team pages."""
    try:
        parsed = urlsplit(row["source_url"])
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: invalid official source URL.") from exc
    host = (parsed.hostname or "").lower()
    is_nhl_host = host == OFFICIAL_NHL_HOST or host.endswith("." + OFFICIAL_NHL_HOST)
    if parsed.scheme.lower() != "https" or not is_nhl_host:
        raise ValueError(
            f"Row {row_number}: official source types must use an HTTPS NHL.com domain."
        )

    publisher = row["source_publisher"].strip().casefold()
    path_parts = [part for part in parsed.path.split("/") if part]
    if row["source_type"] == "OFFICIAL_NHL":
        if publisher != "nhl.com":
            raise ValueError(
                f"Row {row_number}: OFFICIAL_NHL source_publisher must be NHL.com."
            )
        return

    team = OFFICIAL_TEAM_PAGES.get(row["team_abbrev"])
    if team is None:
        raise ValueError(
            f"Row {row_number}: no official NHL.com team-page mapping for team_abbrev."
        )
    team_name, team_slug = team
    if publisher != team_name.casefold():
        raise ValueError(
            f"Row {row_number}: OFFICIAL_TEAM source_publisher does not match team_abbrev."
        )
    if not path_parts or path_parts[0].lower() != team_slug:
        raise ValueError(
            f"Row {row_number}: OFFICIAL_TEAM source_url must use the matching NHL.com team page."
        )


def _utc(value: str, field: str, row_number: int) -> datetime:
    try:
        parsed = datetime.fromisoformat((value or "").strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Row {row_number}: {field} must be an ISO-8601 UTC timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"Row {row_number}: {field} must explicitly use UTC (Z or +00:00).")
    return parsed.astimezone(timezone.utc)


def audit_source_evidence(
    input_csv: str | Path, output_csv: str | Path, report_json: str | Path
) -> dict[str, Any]:
    source = Path(input_csv)
    if not source.is_file():
        raise FileNotFoundError(f"Player source evidence CSV not found: {source}")
    observations: list[dict[str, Any]] = []
    seen_observations: set[tuple[str, str, str]] = set()

    with source.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(set(SOURCE_FIELDS) - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Player source evidence CSV is missing columns: " + ", ".join(missing))
        for row_number, source_row in enumerate(reader, start=2):
            row = {field: (source_row.get(field) or "").strip() for field in SOURCE_FIELDS}
            required = set(SOURCE_FIELDS) - {"source_published_at_utc", "reviewed_at_utc", "source_evidence_excerpt", "source_evidence_locator", "review_player_identity", "review_team_identity", "review_claim_support"}
            if any(not row[field] for field in required):
                raise ValueError(f"Row {row_number}: required source evidence fields must be populated.")

            observed = _utc(row["observed_at_utc"], "observed_at_utc", row_number)
            event_start = _utc(row["event_start_utc"], "event_start_utc", row_number)
            if not observed < event_start:
                raise ValueError(f"Row {row_number}: observation must precede event start.")
            if row["source_published_at_utc"]:
                published = _utc(row["source_published_at_utc"], "source_published_at_utc", row_number)
                if published > observed:
                    raise ValueError(f"Row {row_number}: source publication cannot be after observation.")
            elif row["source_review_status"].upper() == "VERIFIED":
                raise ValueError(f"Row {row_number}: verified evidence requires source_published_at_utc.")

            excerpt = row["source_evidence_excerpt"].strip()
            locator = row["source_evidence_locator"].strip()
            if len(excerpt) > 500:
                raise ValueError(f"Row {row_number}: source_evidence_excerpt must be 500 characters or fewer.")
            if len(locator) > 160:
                raise ValueError(f"Row {row_number}: source_evidence_locator must be 160 characters or fewer.")
            if row["source_review_status"].upper() == "VERIFIED":
                if not excerpt:
                    raise ValueError(f"Row {row_number}: VERIFIED evidence requires source_evidence_excerpt.")
                if not locator:
                    raise ValueError(f"Row {row_number}: VERIFIED evidence requires source_evidence_locator.")

            try:
                game_id, player_id = int(row["game_id"]), int(row["player_id"])
                datetime.strptime(row["game_date"], "%Y-%m-%d")
            except ValueError as exc:
                raise ValueError(f"Row {row_number}: invalid game_id, player_id, or game_date.") from exc
            if game_id <= 0 or player_id <= 0:
                raise ValueError(f"Row {row_number}: game_id and player_id must be positive integers.")

            row["team_abbrev"] = row["team_abbrev"].upper()
            row["opponent_abbrev"] = row["opponent_abbrev"].upper()
            row["position_group"] = row["position_group"].lower()
            row["source_type"] = row["source_type"].upper()
            row["source_claim"] = row["source_claim"].upper()
            row["source_evidence_type"] = row["source_evidence_type"].upper()
            row["source_review_status"] = row["source_review_status"].upper()
            review_checks = (
                "review_player_identity", "review_team_identity", "review_claim_support"
            )
            for field in review_checks:
                row[field] = row[field].upper()
            if row["source_review_status"] == "VERIFIED":
                for field in review_checks:
                    if row[field] != "YES":
                        raise ValueError(
                            f"Row {row_number}: VERIFIED evidence requires {field}=YES."
                        )
            elif any(row[field] for field in review_checks):
                raise ValueError(
                    f"Row {row_number}: UNVERIFIED evidence must leave reviewer checklist fields blank."
                )
            if row["team_abbrev"] == row["opponent_abbrev"]:
                raise ValueError(f"Row {row_number}: team and opponent must differ.")
            if row["position_group"] not in {"skaters", "goalies"}:
                raise ValueError(f"Row {row_number}: position_group must be skaters or goalies.")
            if row["source_type"] not in SOURCE_TYPES:
                raise ValueError(f"Row {row_number}: unsupported source_type.")
            if row["source_claim"] not in CLAIM_STATUS:
                raise ValueError(f"Row {row_number}: unsupported source_claim.")
            if row["source_evidence_type"] not in EVIDENCE_TYPES:
                raise ValueError(f"Row {row_number}: unsupported source_evidence_type.")
            if row["source_review_status"] not in {"VERIFIED", "UNVERIFIED"}:
                raise ValueError(f"Row {row_number}: source_review_status must be VERIFIED or UNVERIFIED.")
            if not row["source_url"].startswith("https://"):
                raise ValueError(f"Row {row_number}: source_url must use HTTPS.")
            if row["source_type"] in OFFICIAL_TYPES:
                _validate_official_source(row, row_number)
            if row["source_claim"] in {"CONFIRMED_DRESSED", "PROJECTED_TO_PLAY"} and row["position_group"] != "skaters":
                raise ValueError(f"Row {row_number}: skater claim conflicts with position_group.")
            if row["source_claim"] in {"GOALIE_CONFIRMED_START", "GOALIE_EXPECTED_START"} and row["position_group"] != "goalies":
                raise ValueError(f"Row {row_number}: goalie claim conflicts with position_group.")
            if row["source_claim"] == "CONFIRMED_DRESSED" and row["source_evidence_type"] not in SKATER_CONFIRMATION_EVIDENCE:
                raise ValueError(
                    f"Row {row_number}: CONFIRMED_DRESSED requires OFFICIAL_GAME_ROSTER or OFFICIAL_LINEUP_ANNOUNCEMENT evidence."
                )
            if row["source_claim"] == "GOALIE_CONFIRMED_START" and row["source_evidence_type"] != "OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT":
                raise ValueError(
                    f"Row {row_number}: GOALIE_CONFIRMED_START requires OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT evidence."
                )
            if row["source_claim"] in CONFIRMED_CLAIMS and row["source_review_status"] == "VERIFIED":
                if row["player_name"].casefold() not in excerpt.casefold():
                    raise ValueError(
                        f"Row {row_number}: confirmed evidence excerpt must include the exact player_name."
                    )

            if row["source_review_status"] == "VERIFIED":
                if not row["reviewed_at_utc"]:
                    raise ValueError(f"Row {row_number}: VERIFIED evidence requires reviewed_at_utc.")
                reviewed = _utc(row["reviewed_at_utc"], "reviewed_at_utc", row_number)
                if not observed <= reviewed < event_start:
                    raise ValueError(f"Row {row_number}: review must be at/after observation and before event.")
            elif row["reviewed_at_utc"]:
                raise ValueError(f"Row {row_number}: UNVERIFIED evidence must not have reviewed_at_utc.")

            key = (str(game_id), str(player_id), row["observed_at_utc"])
            if key in seen_observations:
                raise ValueError(f"Row {row_number}: duplicate player/game observation timestamp.")
            seen_observations.add(key)
            row["game_id"], row["player_id"] = game_id, player_id
            row["_observed"] = observed
            observations.append(row)

    latest: dict[tuple[int, int], dict[str, Any]] = {}
    for row in observations:
        key = (row["game_id"], row["player_id"])
        prior = latest.get(key)
        if prior is None or row["_observed"] > prior["_observed"]:
            latest[key] = row

    approved: list[dict[str, Any]] = []
    held_confirmations = 0
    for row in latest.values():
        claim = row["source_claim"]
        confirmed_claim = claim in CONFIRMED_CLAIMS
        confirmed_is_approved = (
            row["source_review_status"] == "VERIFIED"
            and row["source_type"] in OFFICIAL_TYPES
        )
        if confirmed_claim and not confirmed_is_approved:
            held_confirmations += 1
            continue
        approved.append({
            "observed_at_utc": row["observed_at_utc"],
            "event_start_utc": row["event_start_utc"],
            "game_id": row["game_id"],
            "game_date": row["game_date"],
            "team_abbrev": row["team_abbrev"],
            "opponent_abbrev": row["opponent_abbrev"],
            "player_id": row["player_id"],
            "player_name": row["player_name"],
            "position_group": row["position_group"],
            "participation_status": CLAIM_STATUS[claim],
            "source_evidence_type": row["source_evidence_type"],
            "source_evidence_excerpt": row["source_evidence_excerpt"],
            "source_evidence_locator": row["source_evidence_locator"],
            "review_player_identity": row["review_player_identity"],
            "review_team_identity": row["review_team_identity"],
            "review_claim_support": row["review_claim_support"],
            "source_url": row["source_url"],
            "source_record_id": row["source_record_id"],
        })

    approved.sort(key=lambda row: (row["game_date"], row["game_id"], row["player_id"]))
    out = Path(output_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(approved)

    report = {
        "source_observation_rows": len(observations),
        "current_player_game_rows": len(latest),
        "source_approved_slate_rows": len(approved),
        "held_unverified_or_nonofficial_confirmation_rows": held_confirmations,
        "confirmed_skater_rows_approved": sum(
            row["position_group"] == "skaters" and row["participation_status"] == "CONFIRMED"
            for row in approved
        ),
        "confirmed_starting_goalie_rows_approved": sum(
            row["position_group"] == "goalies" and row["participation_status"] == "CONFIRMED"
            for row in approved
        ),
        "source_evidence_type_counts": {
            evidence_type: sum(row["source_evidence_type"] == evidence_type for row in approved)
            for evidence_type in sorted(EVIDENCE_TYPES)
        },
        "expected_rows": sum(row["participation_status"] == "EXPECTED" for row in approved),
        "questionable_rows": sum(row["participation_status"] == "QUESTIONABLE" for row in approved),
        "out_or_scratched_rows": sum(row["participation_status"] == "OUT" for row in approved),
        "status": "NO_PLAYER_SOURCE_EVIDENCE" if not observations else "SOURCE_EVIDENCE_AUDITED",
        "betting_status": "NO_BET",
        "limitations": [
            "The evidence ledger is manually maintained; this module does not scrape pages or authenticate source content.",
            "VERIFIED records preserve a short source excerpt, page locator, and three explicit reviewer checklist attestations for player identity, team identity, and claim support.",
            "Reviewer checklist fields are human attestations only; they do not independently authenticate the source, reviewer, or truth of the participation claim.",
            "For verified claims, the excerpt is limited to 500 characters, the locator to 160 characters, and confirmed claims must include the exact player_name text.",
            "VERIFIED is a human review attestation that the cited page supports the entered claim, not proof of actual participation.",
            "Only VERIFIED official NHL/team confirmation claims are passed through as CONFIRMED; unverified or non-official confirmation claims are held out.",
            "CONFIRMED_DRESSED requires official game-roster or official lineup-announcement evidence; previews and projected lineups cannot satisfy this gate.",
            "GOALIE_CONFIRMED_START requires an official starting-goalie announcement; confirmed goalies remain goalies and are never eligible skater SOG candidates.",
            "Evidence-type labels are human-entered classifications; source content is not automatically fetched or semantically authenticated.",
            "For each game/player pair, the latest observation supersedes older observations, including when the latest observation is unverified.",
            "No model probabilities, expected value, market comparisons, or betting recommendations are generated.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "source_observation_rows": len(observations),
        "current_player_game_rows": len(latest),
        "source_approved_slate_rows": len(approved),
        "held_unverified_or_nonofficial_confirmation_rows": held_confirmations,
        "status": report["status"],
        "betting_status": "NO_BET",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit reviewed prospective NHL player-source evidence.")
    parser.add_argument("--input", default="data/market/pregame_player_slate.csv")
    parser.add_argument("--output", default="data/processed/pregame_player_slate_source_approved.csv")
    parser.add_argument("--report", default="data/processed/player_source_evidence_report.json")
    args = parser.parse_args()
    result = audit_source_evidence(args.input, args.output, args.report)
    print("Prospective NHL player-source evidence audit complete.")
    for key, value in result.items():
        print(f"{key}: {value}")
    print("No player projections or betting recommendations were generated.")
    print("Betting status: NO_BET")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
