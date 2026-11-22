"""Match NHL.com review passages to exact current-roster player names.

This is a review aid only. It does not assign a game, interpret the passage,
or establish injury, availability, dressing, participation, or goalie status.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

OUTPUT_FIELDS = (
    "captured_at_utc", "article_url", "article_title", "section_heading",
    "source_block_index", "source_record_id", "candidate_category",
    "trigger_phrase", "source_text", "matched_context", "matched_player_name", "matched_player_id",
    "matched_team_abbrev", "matched_position_code", "identity_match_status",
    "review_status", "game_identity_status", "participation_status",
)


def _read(path: str | Path, required: set[str]) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"{path} missing required columns: {', '.join(sorted(missing))}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _trigger_sentence(body: str, trigger_phrase: str) -> str:
    """Return only the sentence containing the exact phrase-trigger cue."""
    if not trigger_phrase:
        raise ValueError("Candidate has a blank trigger phrase.")
    match = re.search(re.escape(trigger_phrase), body, flags=re.IGNORECASE)
    if match is None:
        raise ValueError("Candidate trigger phrase is absent from source text.")
    boundaries = [0]
    boundaries.extend(m.end() for m in re.finditer(r"[.!?]+(?:[\"”’)]*)\s+", body))
    boundaries.append(len(body))
    for start, end in zip(boundaries, boundaries[1:]):
        if start <= match.start() < end:
            return body[start:end].strip()
    raise ValueError("Unable to isolate trigger sentence.")


def build_article_player_mentions(candidates_csv: str | Path, roster_csv: str | Path,
                                   output_csv: str | Path, report_json: str | Path) -> dict:
    candidates = _read(candidates_csv, {"captured_at_utc", "article_url", "article_title",
        "section_heading", "source_block_index", "source_record_id", "candidate_category",
        "trigger_phrase", "source_text"})
    roster = _read(roster_csv, {"player_id", "player_name", "team_abbrev", "position_code",
        "source_url"})
    by_name: dict[str, dict[tuple[str, str, str], dict[str, str]]] = defaultdict(dict)
    for number, row in enumerate(roster, start=2):
        if not row["player_id"].isdigit() or int(row["player_id"]) <= 0:
            raise ValueError(f"Roster row {number} has invalid player ID.")
        if not re.fullmatch(r"[A-Z]{2,3}", row["team_abbrev"]):
            raise ValueError(f"Roster row {number} has invalid team abbreviation.")
        if not row["source_url"].startswith("https://api-web.nhle.com/"):
            raise ValueError(f"Roster row {number} is not from the official NHL API.")
        if not row["player_name"]:
            raise ValueError(f"Roster row {number} has blank player name.")
        key = _key(row["player_name"])
        identity = (row["player_id"], row["team_abbrev"], row["position_code"])
        by_name[key][identity] = row

    output: list[dict[str, str]] = []
    matched_blocks: set[str] = set()
    for candidate in candidates:
        body = candidate["source_text"]
        context = _trigger_sentence(body, candidate["trigger_phrase"])
        context_key = _key(context)
        seen_names: set[str] = set()
        for name_key, identities in by_name.items():
            if name_key in seen_names:
                continue
            # Match full names only; punctuation/diacritics remain significant.
            pattern = r"(?<!\w)" + re.escape(name_key) + r"(?!\w)"
            if not re.search(pattern, context_key, flags=re.UNICODE):
                continue
            seen_names.add(name_key)
            matches = list(identities.values())
            status = "EXACT_NAME_MATCH" if len(matches) == 1 else "AMBIGUOUS_CURRENT_ROSTER_MATCH"
            for match in matches:
                output.append({
                    **{field: candidate[field] for field in (
                        "captured_at_utc", "article_url", "article_title", "section_heading",
                        "source_block_index", "source_record_id", "candidate_category",
                        "trigger_phrase", "source_text")},
                    "matched_context": context,
                    "matched_player_name": match["player_name"],
                    "matched_player_id": match["player_id"],
                    "matched_team_abbrev": match["team_abbrev"],
                    "matched_position_code": match["position_code"],
                    "identity_match_status": status,
                    "review_status": "UNREVIEWED",
                    "game_identity_status": "NOT_ESTABLISHED",
                    "participation_status": "NOT_ESTABLISHED",
                })
            matched_blocks.add(candidate["source_record_id"])

    out = Path(output_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)
    exact = sum(r["identity_match_status"] == "EXACT_NAME_MATCH" for r in output)
    ambiguous = sum(r["identity_match_status"] == "AMBIGUOUS_CURRENT_ROSTER_MATCH" for r in output)
    report = {
        "review_candidate_rows": len(candidates),
        "roster_rows": len(roster),
        "article_blocks_with_exact_roster_name_mentions": len(matched_blocks),
        "player_mention_rows": len(output),
        "exact_identity_match_rows": exact,
        "ambiguous_identity_match_rows": ambiguous,
        "all_rows_unreviewed": True,
        "match_scope": "TRIGGER_SENTENCE_ONLY",
        "game_ids_assigned": 0,
        "participation_claims_created": 0,
        "evidence_ledger_modified": False,
        "betting_status": "NO_BET",
        "status": "PLAYER_MENTION_CANDIDATES_BUILT" if output else "NO_PLAYER_MENTION_CANDIDATES",
        "limitations": [
            "Exact current-roster name matching is restricted to the sentence containing the candidate trigger phrase.",
            "Exact name matches identify possible mentions only; they do not establish that the passage refers to that player in the scheduled game.",
            "Names shared by multiple current-roster identities are emitted as ambiguous matches.",
            "No fuzzy, partial, nickname, game, team-from-article, injury, scratch, availability, participation, or goalie-start inference is performed.",
            "Every row remains UNREVIEWED and NOT_ESTABLISHED; no permanent evidence ledger is changed.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Match official NHL article review passages to exact current-roster names.")
    parser.add_argument("--candidates", default="data/processed/nhl_official_lineup_review_candidates.csv")
    parser.add_argument("--roster", default="data/processed/official_team_roster_players.csv")
    parser.add_argument("--output", default="data/processed/nhl_article_player_mention_candidates.csv")
    parser.add_argument("--report", default="data/processed/nhl_article_player_mention_report.json")
    args = parser.parse_args()
    report = build_article_player_mentions(args.candidates, args.roster, args.output, args.report)
    for key in ("review_candidate_rows", "article_blocks_with_exact_roster_name_mentions",
                "player_mention_rows", "exact_identity_match_rows",
                "ambiguous_identity_match_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("All player mentions remain unreviewed; no game or participation claims were created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
