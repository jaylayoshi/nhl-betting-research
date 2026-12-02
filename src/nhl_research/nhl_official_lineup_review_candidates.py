"""Create phrase-triggered NHL article review candidates; never infer player claims.

Rows retain exact source blocks and are only a human-review aid. No names, IDs,
teams, games, statuses, or betting eligibility are resolved or promoted here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

INPUT_FIELDS = (
    "captured_at_utc", "article_url", "article_title", "source_publisher",
    "block_type", "section_heading", "block_index", "body_text",
    "source_record_id", "review_status",
)
OUTPUT_FIELDS = (
    "captured_at_utc", "article_url", "article_title", "section_heading",
    "source_block_index", "source_record_id", "candidate_category",
    "trigger_phrase", "source_text", "review_status", "player_identity_status",
    "game_identity_status", "participation_status",
)

# Deliberately broad candidate cues; these labels describe wording only.
PATTERNS = (
    ("OFFICIAL_GAME_DAY_LINEUP_TEXT", re.compile(
        r"\bconfirmed (?:game[- ]day )?lineup\b"
        r"|\bofficial (?:game[- ]day )?lineup\b"
        r"|\blineup (?:is|has been) (?:confirmed|set)\b"
        r"|\bwill dress tonight\b"
        r"|\bwill dress today\b"
        r"|\bwill be in the lineup tonight\b"
        r"|\bin tonight's lineup\b",
        re.I,
    )),

    ("GAME_DAY_LINEUP_OBSERVATION_TEXT", re.compile(
        r"\b(?:"
        r"(?:line rushes|line combinations?)\s+"
        r"(?:observed|during|at|from)\s+(?:the\s+)?"
        r"(?:morning skate|pre[- ]game warm[- ]?ups?)"
        r"|(?:morning skate|pre[- ]game warm[- ]?ups?)"
	r".{0,100}\b(?:line rushes|line combinations?|lined up|starter'?s net|first goalie off)\b"
	r"|\blined up\b.{0,60}\b(?:morning skate|pre[- ]game warm[- ]?ups?)\b"
        r"|(?:line rushes|line combinations?)\s+.{0,60}\bmorning skate\b"
        r"|(?:starter'?s net|first goalie off)\s+.{0,60}\b(?:morning skate|warm[- ]?ups?)\b"
        r")",
        re.I,
    )),

    ("PROJECTED_LINEUP_TEXT", re.compile(r"\bprojected lineup\b|\bprojected lines?\b", re.I)),
    ("SCRATCH_LIST_TEXT", re.compile(r"\bscratched\s*:", re.I)),
    ("INJURY_OR_UNAVAILABLE_TEXT", re.compile(r"\binjur(?:y|ed)\b|\bwill not play\b|\bdid not play\b|\bnot with the team\b|\bwill miss\b|\bout\s+(?:for|because of)\b", re.I)),
    ("QUESTIONABLE_OR_DAY_TO_DAY_TEXT", re.compile(r"\bquestionable\b|\bday[- ]to[- ]day\b|\bgame[- ]time decision\b|\bunavailable\b", re.I)),
    ("POTENTIAL_RETURN_TEXT", re.compile(r"\bcould return\b|\bpotentially return\b|\bexpected to return\b|\bmay return\b|\bhope(?:s)? to return\b", re.I)),
    ("POTENTIAL_STARTER_TEXT", re.compile(r"\bcould start\b|\bmay start\b|\bexpected to start\b|\bprojected starter\b", re.I)),
    ("EXPLICIT_START_LANGUAGE", re.compile(r"\bwill start\b|\bis starting\b|\bgets the start\b|\bwill get the start\b", re.I)),
)


def build_review_candidates(input_csv: str | Path, output_csv: str | Path,
                            report_json: str | Path) -> dict:
    with Path(input_csv).open(newline="", encoding="utf-8") as handle:
        source_rows = list(csv.DictReader(handle))
    output: list[dict[str, str]] = []
    for row in source_rows:
        body = row.get("body_text", "")
        for category, pattern in PATTERNS:
            match = pattern.search(body)
            if not match:
                continue
            output.append({
                "captured_at_utc": row.get("captured_at_utc", ""),
                "article_url": row.get("article_url", ""),
                "article_title": row.get("article_title", ""),
                "section_heading": row.get("section_heading", ""),
                "source_block_index": row.get("block_index", ""),
                "source_record_id": row.get("source_record_id", ""),
                "candidate_category": category,
                "trigger_phrase": match.group(0),
                "source_text": body,
                "review_status": "UNREVIEWED",
                "player_identity_status": "NOT_ASSESSED",
                "game_identity_status": "NOT_ASSESSED",
                "participation_status": "NOT_ESTABLISHED",
            })

    out = Path(output_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(output)

    counts: dict[str, int] = {}
    for row in output:
        counts[row["candidate_category"]] = counts.get(row["candidate_category"], 0) + 1
    report = {
        "source_blocks": len(source_rows),
        "review_candidate_rows": len(output),
        "candidate_category_counts": counts,
        "all_candidates_unreviewed": True,
        "player_names_extracted": 0,
        "player_ids_assigned": 0,
        "game_ids_assigned": 0,
        "evidence_claims_created": 0,
        "permanent_ledger_modified": False,
        "betting_status": "NO_BET",
        "status": "REVIEW_CANDIDATES_BUILT" if output else "NO_REVIEW_CANDIDATES",
        "limitations": [
            "Categories are phrase-triggered labels for human review, not verified claims or semantic interpretations.",
            "A candidate row preserves the exact source text and article section; no player, team, game, or status is extracted.",
            "Projected lineup, scratch, injury, questionable, potential return, and goalie-start language remain distinct candidate categories.",
            "All candidates remain UNREVIEWED and NOT_ESTABLISHED; no evidence ledger or betting eligibility is changed.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build phrase-triggered NHL article review candidates.")
    parser.add_argument("--input", default="data/processed/nhl_official_lineup_article_blocks.csv")
    parser.add_argument("--output", default="data/processed/nhl_official_lineup_review_candidates.csv")
    parser.add_argument("--report", default="data/processed/nhl_official_lineup_review_candidates_report.json")
    args = parser.parse_args()
    report = build_review_candidates(args.input, args.output, args.report)
    print(f"source_blocks: {report['source_blocks']}")
    print(f"review_candidate_rows: {report['review_candidate_rows']}")
    print(f"candidate_category_counts: {report['candidate_category_counts']}")
    print("All candidates remain UNREVIEWED; no claims or IDs were created.")
    print(f"betting_status: {report['betting_status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
