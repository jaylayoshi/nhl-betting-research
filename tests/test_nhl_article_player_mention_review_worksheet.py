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


def _context(row, **updates):
    context = {
        **{key: row[key] for key in (
            "captured_at_utc", "article_url", "source_record_id",
            "candidate_category", "trigger_phrase", "source_text",
            "matched_player_name", "matched_player_id", "matched_team_abbrev",
            "identity_match_status", "review_status", "game_identity_status",
            "participation_status",
        )},
        "candidate_team_game_count": "2",
        "candidate_team_game_ids": "2026020101;2026020102",
        "nearest_candidate_team_game_start_utc": "2026-11-23T23:00:00Z",
        "schedule_observed_at_utc": "2026-11-23T18:00:00Z",
        "schedule_context_review_status": "UNREVIEWED",
        "schedule_context_status": "TEAM_HAS_UPCOMING_SCHEDULED_GAME",
    }
    context.update(updates)
    return context


CONTEXT_FIELDS = [
    "captured_at_utc", "article_url", "source_record_id", "candidate_category",
    "trigger_phrase", "source_text", "matched_player_name", "matched_player_id",
    "matched_team_abbrev", "identity_match_status", "review_status",
    "game_identity_status", "participation_status", "schedule_context_status",
    "candidate_team_game_count", "candidate_team_game_ids",
    "nearest_candidate_team_game_start_utc", "schedule_observed_at_utc",
    "schedule_context_review_status",
]


def _run(tmp_path, rows, context_rows=None, publication_rows=None):
    source = tmp_path / "mentions.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    output = tmp_path / "review.csv"
    report_path = tmp_path / "report.json"
    context_path = None
    if context_rows is not None:
        context_path = tmp_path / "schedule_context.csv"
        with context_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CONTEXT_FIELDS)
            writer.writeheader()
            writer.writerows(context_rows)
    publication_path = None
    if publication_rows is not None:
        publication_path = tmp_path / "publication_audit.csv"
        publication_fields = [
            "article_url", "article_title", "captured_at_utc", "published_at_utc",
            "publication_metadata_source", "publication_time_status",
            "publication_age_minutes", "publication_age_bucket", "review_status",
            "claim_currentness_status",
        ]
        with publication_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=publication_fields)
            writer.writeheader()
            writer.writerows(publication_rows)
    report = build_article_player_mention_review_worksheet(
        source, output, report_path, context_path, publication_path
    )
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
    assert rows[0]["reviewer_article_temporal_context"] == ""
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




def test_grouped_queue_collapses_players_from_same_source_passage(tmp_path):
    first = _row(
        source_record_id="article-1:block-12",
        source_text="Scratched: Example Player, Second Player",
        candidate_category="SCRATCH_LIST_TEXT",
        trigger_phrase="Scratched:",
        matched_player_name="Example Player",
    )
    second = _row(
        source_record_id="article-1:block-12",
        source_text="Scratched: Example Player, Second Player",
        candidate_category="SCRATCH_LIST_TEXT",
        trigger_phrase="Scratched:",
        matched_player_name="Second Player",
        matched_player_id="8480002",
    )
    source = tmp_path / "mentions.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows([first, second])
    grouped_path = tmp_path / "grouped.csv"
    report = build_article_player_mention_review_worksheet(
        source, tmp_path / "review.csv", tmp_path / "report.json",
        grouped_output_csv=grouped_path,
    )
    with grouped_path.open(newline="", encoding="utf-8") as handle:
        grouped = list(csv.DictReader(handle))
    assert report["worksheet_rows"] == 2
    assert report["grouped_review_rows"] == 1
    assert report["mentions_collapsed_in_grouped_queue"] == 1
    assert grouped[0]["mention_count"] == "2"
    assert grouped[0]["matched_player_names"] == "Example Player; Second Player"
    assert grouped[0]["matched_player_ids"] == "8480001; 8480002"
    assert grouped[0]["matched_player_identity_details"] == (
        "Example Player [ID: 8480001] (EXACT_NAME_MATCH) | "
        "Second Player [ID: 8480002] (EXACT_NAME_MATCH)"
    )
    assert grouped[0]["source_text"] == first["source_text"]

def test_exact_duplicate_candidate_record_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate candidate record"):
        _run(tmp_path, [_row(), _row()])



def test_schedule_context_is_joined_as_hint_without_assigning_game(tmp_path):
    mention = _row()
    report, rows, saved = _run(tmp_path, [mention], [_context(mention)])
    assert rows[0]["schedule_context_status"] == "TEAM_HAS_UPCOMING_SCHEDULED_GAME"
    assert rows[0]["candidate_team_game_count"] == "2"
    assert rows[0]["candidate_team_game_ids"] == "2026020101;2026020102"
    assert rows[0]["schedule_context_review_status"] == "UNREVIEWED"
    assert rows[0]["game_id"] == ""
    assert rows[0]["game_identity_status"] == "NOT_ESTABLISHED"
    assert rows[0]["participation_status"] == "NOT_ESTABLISHED"
    assert report["schedule_context_rows_joined"] == 1
    assert report["game_ids_assigned"] == 0
    assert report["participation_claims_created"] == 0
    assert report["evidence_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"
    assert tuple(rows[0]) == REVIEW_FIELDS


def test_schedule_context_must_match_every_mention_exactly(tmp_path):
    with pytest.raises(ValueError, match="match mention input exactly"):
        _run(tmp_path, [_row()], [])


@pytest.mark.parametrize("updates, message", [
    ({"schedule_context_review_status": "REVIEWED"}, "UNREVIEWED"),
    ({"candidate_team_game_count": "1"}, "does not match IDs"),
    ({"candidate_team_game_ids": "not-a-game"}, "invalid candidate game IDs"),
    ({"game_identity_status": "ESTABLISHED"}, "NOT_ESTABLISHED"),
])
def test_rejects_unsafe_schedule_context(tmp_path, updates, message):
    mention = _row()
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, [mention], [_context(mention, **updates)])


def _publication(row, age_minutes, bucket):
    return {
        "article_url": row["article_url"],
        "article_title": row["article_title"],
        "captured_at_utc": "2026-11-25T12:00:00Z",
        "published_at_utc": "2026-11-25T11:00:00Z",
        "publication_metadata_source": "JSON_LD_datePublished",
        "publication_time_status": "VERIFIED_OFFICIAL_PAGE_METADATA",
        "publication_age_minutes": str(age_minutes),
        "publication_age_bucket": bucket,
        "review_status": "UNREVIEWED",
        "claim_currentness_status": "NOT_ASSESSED",
    }


def test_publication_age_is_joined_and_recent_articles_sort_first(tmp_path):
    older = _row()
    newer = _row(
        article_url="https://www.nhl.com/news/newer-example",
        article_title="Newer lineup update",
        source_record_id="article-2:block-4",
    )
    report, rows, saved = _run(
        tmp_path, [older, newer],
        publication_rows=[
            _publication(older, 9000, "AGE_1_TO_7_DAYS"),
            _publication(newer, 30, "AGE_UNDER_24_HOURS"),
        ],
    )
    assert rows[0]["article_url"] == newer["article_url"]
    assert rows[0]["publication_age_bucket"] == "AGE_UNDER_24_HOURS"
    assert rows[1]["publication_age_bucket"] == "AGE_1_TO_7_DAYS"
    assert rows[0]["publication_review_status"] == "UNREVIEWED"
    assert rows[0]["claim_currentness_status"] == "NOT_ASSESSED"
    assert report["publication_audit_articles_joined"] == 2
    assert report["publication_claim_currentness_established"] is False
    assert saved["betting_status"] == "NO_BET"


def test_publication_audit_allows_extra_articles_without_player_mentions(tmp_path):
    mention = _row()
    extra = _publication(mention, 30, "AGE_UNDER_24_HOURS")
    extra["article_url"] = "https://www.nhl.com/news/unmatched-article"
    report, rows, _ = _run(tmp_path, [mention], publication_rows=[
        _publication(mention, 45, "AGE_UNDER_24_HOURS"), extra,
    ])
    assert len(rows) == 1
    assert rows[0]["publication_age_minutes"] == "45"
    assert report["publication_audit_articles_joined"] == 2


def test_publication_audit_requires_every_mention_article_url(tmp_path):
    mention = _row()
    wrong = _publication(mention, 30, "AGE_UNDER_24_HOURS")
    wrong["article_url"] = "https://www.nhl.com/news/different-article"
    with pytest.raises(ValueError, match="missing mention article URLs"):
        _run(tmp_path, [mention], publication_rows=[wrong])


@pytest.mark.parametrize("updates, message", [
    ({"review_status": "REVIEWED"}, "remain unreviewed"),
    ({"claim_currentness_status": "CURRENT"}, "remain unreviewed"),
    ({"publication_age_minutes": "-1"}, "negative publication age"),
    ({"publication_age_bucket": "AGE_OVER_7_DAYS"}, "does not match its age bucket"),
    ({"publication_age_minutes": "9000", "publication_age_bucket": "AGE_UNDER_24_HOURS"}, "does not match its age bucket"),
    ({"publication_metadata_source": ""}, "missing its metadata source"),
])
def test_rejects_unsafe_publication_audit_rows(tmp_path, updates, message):
    mention = _row()
    publication = _publication(mention, 30, "AGE_UNDER_24_HOURS")
    publication.update(updates)
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, [mention], publication_rows=[publication])


def test_grouped_queue_handles_player_specific_schedule_context_and_prioritizes_upcoming_games(tmp_path):
    first = _row(
        source_record_id="article-1:block-12",
        source_text="Scratched: Example Player, Second Player",
        candidate_category="SCRATCH_LIST_TEXT",
        trigger_phrase="Scratched:",
        matched_player_name="Example Player",
    )
    second = _row(
        source_record_id="article-1:block-12",
        source_text="Scratched: Example Player, Second Player",
        candidate_category="SCRATCH_LIST_TEXT",
        trigger_phrase="Scratched:",
        matched_player_name="Second Player",
        matched_player_id="8480002",
        matched_team_abbrev="TOR",
    )
    older = _row(
        article_url="https://www.nhl.com/news/older-example",
        article_title="Older injury update",
        source_record_id="article-2:block-4",
        candidate_category="INJURY_OR_UNAVAILABLE_TEXT",
    )
    context_first = _context(first)
    context_second = _context(
        second,
        schedule_context_status="NO_UPCOMING_TEAM_GAME_IN_SCHEDULE",
        candidate_team_game_count="0",
        candidate_team_game_ids="",
        nearest_candidate_team_game_start_utc="",
    )
    grouped_path = tmp_path / "grouped.csv"
    source = tmp_path / "mentions.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows([older, first, second])
    context_path = tmp_path / "context.csv"
    with context_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CONTEXT_FIELDS)
        writer.writeheader()
        writer.writerows([
            _context(older, schedule_context_status="NO_UPCOMING_TEAM_GAME_IN_SCHEDULE",
                     candidate_team_game_count="0", candidate_team_game_ids="",
                     nearest_candidate_team_game_start_utc=""),
            context_first, context_second,
        ])
    report = build_article_player_mention_review_worksheet(
        source, tmp_path / "review.csv", tmp_path / "report.json",
        schedule_context_csv=context_path, grouped_output_csv=grouped_path,
    )
    with grouped_path.open(newline="", encoding="utf-8") as handle:
        grouped = list(csv.DictReader(handle))
    assert report["grouped_review_rows"] == 2
    assert grouped[0]["review_queue_rank"] == "1"
    assert grouped[0]["mention_count"] == "2"
    assert grouped[0]["players_with_upcoming_team_games"] == "Example Player"
    assert "Second Player: NO_UPCOMING_TEAM_GAME_IN_SCHEDULE" in grouped[0]["schedule_context_player_summaries"]
    assert grouped[0]["review_queue_reason"].startswith("AT_LEAST_ONE_PLAYER_TEAM_HAS_UPCOMING_SCHEDULED_GAME")
    assert grouped[1]["review_queue_rank"] == "2"



def test_duplicate_source_passage_audit_flags_cross_url_exact_repeats_without_merging(tmp_path):
    from nhl_research.nhl_article_player_mention_review_worksheet import (
        DUPLICATE_SOURCE_REVIEW_FIELDS,
    )

    first = _row()
    second = _row(
        article_url="https://www.nhl.com/news/example?source=alternate",
        source_record_id="article-alias:block-4",
        matched_player_name="Second Player",
        matched_player_id="8480002",
    )
    source = tmp_path / "mentions.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows([first, second])
    duplicate_path = tmp_path / "duplicates.csv"
    report = build_article_player_mention_review_worksheet(
        source, tmp_path / "review.csv", tmp_path / "report.json",
        duplicate_source_output_csv=duplicate_path,
    )
    with duplicate_path.open(newline="", encoding="utf-8") as handle:
        duplicates = list(csv.DictReader(handle))
    assert tuple(duplicates[0]) == DUPLICATE_SOURCE_REVIEW_FIELDS
    assert report["potential_duplicate_source_passage_groups"] == 1
    assert report["potential_duplicate_source_mentions"] == 2
    assert report["duplicate_source_records_merged"] == 0
    assert duplicates[0]["distinct_article_url_count"] == "2"
    assert duplicates[0]["matched_player_names"] == "Example Player; Second Player"
    assert duplicates[0]["matched_player_ids"] == "8480001; 8480002"
    assert duplicates[0]["matched_player_identity_details"] == (
        "Example Player [ID: 8480001] (EXACT_NAME_MATCH) | "
        "Second Player [ID: 8480002] (EXACT_NAME_MATCH)"
    )
    assert duplicates[0]["identity_match_statuses"] == "EXACT_NAME_MATCH"
    assert duplicates[0]["review_status"] == "UNREVIEWED"
    assert duplicates[0]["duplicate_status"] == "POTENTIAL_DUPLICATE_SOURCE_PASSAGE"
