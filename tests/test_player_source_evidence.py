import csv
import json
import pytest

from nhl_research.player_source_evidence import (
    SOURCE_FIELDS, audit_source_evidence,
)


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _row(**overrides):
    row = {
        "observed_at_utc": "2026-11-20T15:00:00Z",
        "event_start_utc": "2026-11-20T23:00:00Z",
        "game_id": "2026020301",
        "game_date": "2026-11-20",
        "team_abbrev": "VAN",
        "opponent_abbrev": "EDM",
        "player_id": "8470001",
        "player_name": "Example Player",
        "position_group": "skaters",
        "source_published_at_utc": "2026-11-20T14:45:00Z",
        "source_type": "OFFICIAL_TEAM",
        "source_claim": "CONFIRMED_DRESSED",
        "source_evidence_type": "OFFICIAL_LINEUP_ANNOUNCEMENT",
        "source_publisher": "Vancouver Canucks",
        "source_review_status": "VERIFIED",
        "reviewed_at_utc": "2026-11-20T15:05:00Z",
        "review_player_identity": "YES",
        "review_team_identity": "YES",
        "review_claim_support": "YES",
        "source_evidence_excerpt": "Example Player is confirmed dressed for tonight's game.",
        "source_evidence_locator": "Game-day lineup announcement, forward lines",
        "source_url": "https://www.nhl.com/canucks/news/lineup",
        "source_record_id": "lineup-1",
    }
    row.update(overrides)
    return row


def _run(tmp_path, rows):
    source, output, report = (tmp_path / name for name in ("in.csv", "out.csv", "report.json"))
    _write(source, rows)
    result = audit_source_evidence(source, output, report)
    with output.open(newline="", encoding="utf-8") as handle:
        output_rows = list(csv.DictReader(handle))
    return result, output_rows, json.loads(report.read_text(encoding="utf-8"))


def test_empty_evidence_template_is_valid_no_bet(tmp_path):
    result, rows, report = _run(tmp_path, [])
    assert rows == []
    assert result["status"] == "NO_PLAYER_SOURCE_EVIDENCE"
    assert report["betting_status"] == "NO_BET"


def test_verified_official_confirmed_skater_enters_slate(tmp_path):
    result, rows, _ = _run(tmp_path, [_row()])
    assert result["source_approved_slate_rows"] == 1
    assert rows[0]["participation_status"] == "CONFIRMED"
    assert rows[0]["player_id"] == "8470001"


@pytest.mark.parametrize("changes", [
    {"source_type": "CREDIBLE_MEDIA"},
    {"source_review_status": "UNVERIFIED", "reviewed_at_utc": "", "review_player_identity": "", "review_team_identity": "", "review_claim_support": ""},
])
def test_unverified_or_nonofficial_confirmation_is_held(tmp_path, changes):
    result, rows, report = _run(tmp_path, [_row(**changes)])
    assert rows == []
    assert result["held_unverified_or_nonofficial_confirmation_rows"] == 1
    assert report["betting_status"] == "NO_BET"


def test_projected_official_lineup_is_expected_not_confirmed(tmp_path):
    result, rows, _ = _run(tmp_path, [
        _row(source_claim="PROJECTED_TO_PLAY", source_evidence_type="OFFICIAL_GAME_PREVIEW")
    ])
    assert result["source_approved_slate_rows"] == 1
    assert rows[0]["participation_status"] == "EXPECTED"


def test_latest_observation_supersedes_earlier_confirmation(tmp_path):
    earlier = _row()
    later = _row(
        observed_at_utc="2026-11-20T16:00:00Z",
        source_published_at_utc="2026-11-20T15:55:00Z",
        source_claim="QUESTIONABLE",
        source_review_status="UNVERIFIED",
        reviewed_at_utc="",
        review_player_identity="",
        review_team_identity="",
        review_claim_support="",
        source_record_id="later-status",
    )
    _, rows, _ = _run(tmp_path, [earlier, later])
    assert len(rows) == 1
    assert rows[0]["participation_status"] == "QUESTIONABLE"
    assert rows[0]["source_record_id"] == "later-status"


@pytest.mark.parametrize("changes, message", [
    ({"source_published_at_utc": "2026-11-20T15:01:00Z"}, "cannot be after observation"),
    ({"reviewed_at_utc": "2026-11-20T14:59:00Z"}, "review must be at/after"),
    ({"observed_at_utc": "2026-11-20T23:00:00Z"}, "observation must precede"),
    ({"source_url": "http://example.com/lineup"}, "must use HTTPS"),
    ({"source_claim": "GOALIE_CONFIRMED_START"}, "goalie claim conflicts"),
    ({"source_review_status": "VERIFIED", "reviewed_at_utc": ""}, "requires reviewed_at_utc"),
])
def test_invalid_source_evidence_is_rejected(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, [_row(**changes)])


def test_duplicate_player_game_observation_timestamp_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate player/game observation"):
        _run(tmp_path, [_row(), _row(source_record_id="different-id")])


def test_unverified_projected_report_can_be_retained_as_expected(tmp_path):
    result, rows, _ = _run(tmp_path, [_row(
        source_claim="PROJECTED_TO_PLAY",
        source_review_status="UNVERIFIED",
        reviewed_at_utc="",
        source_published_at_utc="",
        review_player_identity="",
        review_team_identity="",
        review_claim_support="",
    )])
    assert result["source_approved_slate_rows"] == 1
    assert rows[0]["participation_status"] == "EXPECTED"

def test_verified_confirmation_requires_excerpt_and_locator(tmp_path):
    with pytest.raises(ValueError, match="requires source_evidence_excerpt"):
        _run(tmp_path, [_row(source_evidence_excerpt="")])
    with pytest.raises(ValueError, match="requires source_evidence_locator"):
        _run(tmp_path, [_row(source_evidence_locator="")])

def test_confirmed_excerpt_must_include_exact_player_name(tmp_path):
    with pytest.raises(ValueError, match="must include the exact player_name"):
        _run(tmp_path, [_row(
            source_evidence_excerpt="The Edmonton Oilers have their lineup ready."
        )])

def test_verified_excerpt_and_locator_are_preserved_in_approved_slate(tmp_path):
    _, rows, _ = _run(tmp_path, [_row()])
    assert rows[0]["source_evidence_type"] == "OFFICIAL_LINEUP_ANNOUNCEMENT"
    assert rows[0]["source_evidence_excerpt"] == "Example Player is confirmed dressed for tonight's game."
    assert rows[0]["source_evidence_locator"] == "Game-day lineup announcement, forward lines"

def test_verified_official_nhl_domain_is_accepted(tmp_path):
    _, rows, _ = _run(tmp_path, [_row(
        source_type="OFFICIAL_NHL",
        source_publisher="NHL.com",
        source_url="https://www.nhl.com/news/official-lineup",
    )])
    assert len(rows) == 1
    assert rows[0]["participation_status"] == "CONFIRMED"


@pytest.mark.parametrize("changes, message", [
    ({"source_url": "https://nhl.com.evil.example/canucks/news"}, "must use an HTTPS NHL.com domain"),
    ({"source_url": "https://www.nhl.com/oilers/news/lineup"}, "matching NHL.com team page"),
    ({"source_publisher": "Official Team"}, "does not match team_abbrev"),
])
def test_official_team_source_domain_path_and_publisher_must_match(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, [_row(**changes)])


def test_official_nhl_publisher_must_be_canonical(tmp_path):
    with pytest.raises(ValueError, match="source_publisher must be NHL.com"):
        _run(tmp_path, [_row(
            source_type="OFFICIAL_NHL",
            source_publisher="NHL News",
            source_url="https://www.nhl.com/news/lineup",
        )])


@pytest.mark.parametrize("field", [
    "review_player_identity", "review_team_identity", "review_claim_support",
])
def test_verified_confirmation_requires_each_reviewer_checklist_attestation(tmp_path, field):
    with pytest.raises(ValueError, match=f"requires {field}=YES"):
        _run(tmp_path, [_row(**{field: ""})])


@pytest.mark.parametrize("field", [
    "review_player_identity", "review_team_identity", "review_claim_support",
])
def test_negative_reviewer_checklist_attestation_blocks_verified_confirmation(tmp_path, field):
    with pytest.raises(ValueError, match=f"requires {field}=YES"):
        _run(tmp_path, [_row(**{field: "NO"})])


def test_invalid_reviewer_checklist_value_is_not_accepted(tmp_path):
    with pytest.raises(ValueError, match="requires review_player_identity=YES"):
        _run(tmp_path, [_row(review_player_identity="MAYBE")])


def test_unverified_observation_must_leave_reviewer_checklist_blank(tmp_path):
    with pytest.raises(ValueError, match="UNVERIFIED evidence must leave reviewer checklist fields blank"):
        _run(tmp_path, [_row(
            source_review_status="UNVERIFIED",
            reviewed_at_utc="",
        )])


def test_reviewer_checklist_is_preserved_in_approved_output(tmp_path):
    _, rows, _ = _run(tmp_path, [_row()])
    assert rows[0]["review_player_identity"] == "YES"
    assert rows[0]["review_team_identity"] == "YES"
    assert rows[0]["review_claim_support"] == "YES"


@pytest.mark.parametrize("evidence_type", [
    "OFFICIAL_GAME_PREVIEW", "OFFICIAL_PROJECTED_LINEUP",
    "OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT", "OFFICIAL_INJURY_REPORT", "OTHER",
])
def test_confirmed_dressed_requires_actual_roster_or_lineup_evidence_type(tmp_path, evidence_type):
    with pytest.raises(ValueError, match="CONFIRMED_DRESSED requires"):
        _run(tmp_path, [_row(source_evidence_type=evidence_type)])


def test_unknown_evidence_type_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="unsupported source_evidence_type"):
        _run(tmp_path, [_row(source_evidence_type="RANDOM_BLOG")])


def test_confirmed_starting_goalie_requires_specific_start_announcement(tmp_path):
    goalie = _row(
        position_group="goalies",
        source_claim="GOALIE_CONFIRMED_START",
        source_evidence_type="OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT",
        source_evidence_excerpt="Example Player is confirmed as tonight's starting goalie.",
        source_evidence_locator="Official starting goalie announcement",
    )
    result, rows, report = _run(tmp_path, [goalie])
    assert result["source_approved_slate_rows"] == 1
    assert rows[0]["position_group"] == "goalies"
    assert rows[0]["participation_status"] == "CONFIRMED"
    assert report["confirmed_starting_goalie_rows_approved"] == 1
    assert report["confirmed_skater_rows_approved"] == 0


@pytest.mark.parametrize("evidence_type", [
    "OFFICIAL_GAME_ROSTER", "OFFICIAL_LINEUP_ANNOUNCEMENT",
    "OFFICIAL_GAME_PREVIEW", "OFFICIAL_PROJECTED_LINEUP", "OTHER",
])
def test_confirmed_starting_goalie_rejects_non_starter_evidence_type(tmp_path, evidence_type):
    goalie = _row(
        position_group="goalies",
        source_claim="GOALIE_CONFIRMED_START",
        source_evidence_type=evidence_type,
        source_evidence_excerpt="Example Player is confirmed as tonight's starting goalie.",
        source_evidence_locator="Official starting goalie announcement",
    )
    with pytest.raises(ValueError, match="GOALIE_CONFIRMED_START requires"):
        _run(tmp_path, [goalie])


def test_expected_starting_goalie_stays_expected(tmp_path):
    goalie = _row(
        position_group="goalies",
        source_claim="GOALIE_EXPECTED_START",
        source_evidence_type="OFFICIAL_PROJECTED_LINEUP",
        source_evidence_excerpt="Example Player is expected to start tonight.",
        source_evidence_locator="Projected goalie section",
    )
    _, rows, report = _run(tmp_path, [goalie])
    assert rows[0]["position_group"] == "goalies"
    assert rows[0]["participation_status"] == "EXPECTED"
    assert report["confirmed_starting_goalie_rows_approved"] == 0
