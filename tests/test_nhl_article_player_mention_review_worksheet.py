import csv
import json

import pytest

from nhl_research.nhl_article_player_mention_review_worksheet import (
    REVIEW_FIELDS, build_article_player_mention_review_worksheet,
)


FIELDS = [
    "captured_at_utc", "article_url", "article_title", "section_heading",
    "source_block_index", "source_record_id", "candidate_category",
    "trigger_phrase", "source_text", "matched_context", "matched_player_name", "matched_player_id",
    "matched_team_abbrev", "matched_position_code", "identity_match_status",
    "review_status", "game_identity_status", "participation_status",
]


def _row(**updates):
    row = {
        "captured_at_utc": "2026-11-22T23:00:00Z",
        "article_url": "https://www.nhl.com/news/example",
        "article_title": "Projected lineups tonight",
        "section_heading": "Injuries",
        "source_block_index": "4",
        "source_record_id": "article-1:block-4",
        "candidate_category": "INJURY_OR_UNAVAILABLE_TEXT",
        "trigger_phrase": "Injured:",
        "source_text": "Example Player (upper body) is out.",
        "matched_context": "Example Player (upper body) is out.",
        "matched_player_name": "Example Player",
        "matched_player_id": "8480001",
        "matched_team_abbrev": "BOS",
        "matched_position_code": "C",
        "identity_match_status": "EXACT_NAME_MATCH",
        "review_status": "UNREVIEWED",
        "game_identity_status": "NOT_ESTABLISHED",
        "participation_status": "NOT_ESTABLISHED",
    }
    row.update(updates)
    return row


def _run(tmp_path, rows):
    source = tmp_path / "mentions.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    output = tmp_path / "review.csv"
    report_path = tmp_path / "report.json"
    report = build_article_player_mention_review_worksheet(source, output, report_path)
    with output.open(newline="", encoding="utf-8") as handle:
        worksheet = list(csv.DictReader(handle))
    return report, worksheet, json.loads(report_path.read_text(encoding="utf-8"))


def test_builds_review_rows_without_assigning_games_or_participation(tmp_path):
    report, rows, saved_report = _run(tmp_path, [_row()])
    assert report["worksheet_rows"] == 1
    assert rows[0]["matched_player_name"] == "Example Player"
    assert rows[0]["matched_context"] == "Example Player (upper body) is out."
    assert rows[0]["game_id"] == ""
    assert rows[0]["game_identity_status"] == "NOT_ESTABLISHED"
    assert rows[0]["participation_status"] == "NOT_ESTABLISHED"
    assert rows[0]["review_status"] == "UNREVIEWED"
    assert rows[0]["reviewer_claim_support_status"] == ""
    assert report["game_ids_assigned"] == 0
    assert report["participation_claims_created"] == 0
    assert report["evidence_ledger_modified"] is False
    assert saved_report["betting_status"] == "NO_BET"
    assert tuple(rows[0]) == REVIEW_FIELDS


def test_ambiguous_identity_is_preserved_for_review(tmp_path):
    ambiguous = _row(
        matched_player_id="8480002",
        identity_match_status="AMBIGUOUS_CURRENT_ROSTER_MATCH",
    )
    report, rows, _ = _run(tmp_path, [_row(), ambiguous])
    assert report["identity_match_status_counts"] == {
        "AMBIGUOUS_CURRENT_ROSTER_MATCH": 1,
        "EXACT_NAME_MATCH": 1,
    }
    assert rows[1]["identity_match_status"] == "AMBIGUOUS_CURRENT_ROSTER_MATCH"


def test_priority_orders_injury_before_potential_starter(tmp_path):
    starter = _row(
        source_record_id="article-1:block-5",
        candidate_category="POTENTIAL_STARTER_TEXT",
        matched_player_name="Goalie Example",
    )
    _, rows, _ = _run(tmp_path, [starter, _row()])
    assert rows[0]["candidate_category"] == "INJURY_OR_UNAVAILABLE_TEXT"
    assert rows[1]["candidate_category"] == "POTENTIAL_STARTER_TEXT"


@pytest.mark.parametrize("updates, message", [
    ({"article_url": "http://www.nhl.com/news/example"}, "HTTPS"),
    ({"review_status": "REVIEWED"}, "UNREVIEWED"),
    ({"game_identity_status": "ESTABLISHED"}, "game identity"),
    ({"participation_status": "CONFIRMED_DRESSED"}, "participation"),
    ({"source_text": ""}, "source text"),
    ({"identity_match_status": "FUZZY_MATCH"}, "identity match status"),
])
def test_rejects_unsafe_or_incomplete_input(tmp_path, updates, message):
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, [_row(**updates)])


def test_distinct_mentions_of_same_player_are_preserved(tmp_path):
    second = _row(
        candidate_category="SCRATCH_LIST_TEXT",
        trigger_phrase="not expected to play",
        source_text="Example Player is not expected to play tonight.",
    )
    report, rows, _ = _run(tmp_path, [_row(), second])
    assert report["worksheet_rows"] == 2
    assert {row["candidate_category"] for row in rows} == {
        "INJURY_OR_UNAVAILABLE_TEXT", "SCRATCH_LIST_TEXT"
    }
    assert all(row["matched_player_id"] == "8480001" for row in rows)
    assert all(row["review_status"] == "UNREVIEWED" for row in rows)


def test_exact_duplicate_candidate_record_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate candidate record"):
        _run(tmp_path, [_row(), _row()])
