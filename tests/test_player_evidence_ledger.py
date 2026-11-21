import csv

import pytest

from nhl_research.player_evidence_ledger import REQUIRED_FIELDS, audit_append_only_player_evidence


def _row(observed="2026-11-21T17:00:00Z", record="record-1"):
    return {
        "observed_at_utc": observed, "event_start_utc": "2026-11-21T23:00:00Z",
        "game_id": "2026020301", "game_date": "2026-11-21",
        "team_abbrev": "VAN", "opponent_abbrev": "EDM",
        "player_id": "8478402", "player_name": "Example Player",
        "position_group": "skaters", "source_published_at_utc": "",
        "source_type": "OFFICIAL_NHL", "source_claim": "PROJECTED_TO_PLAY",
        "source_evidence_type": "OFFICIAL_GAME_PREVIEW", "source_publisher": "NHL.com",
        "source_review_status": "UNVERIFIED", "reviewed_at_utc": "",
        "review_player_identity": "", "review_team_identity": "",
        "review_claim_support": "", "source_evidence_excerpt": "",
        "source_evidence_locator": "", "source_url": "https://www.nhl.com/example",
        "source_record_id": record,
    }


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REQUIRED_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _run(tmp_path, baseline, current):
    baseline_path = tmp_path / "baseline.csv"
    current_path = tmp_path / "current.csv"
    _write(baseline_path, baseline)
    _write(current_path, current)
    return audit_append_only_player_evidence(
        baseline_path, current_path, tmp_path / "report.json"
    )


def test_unchanged_ledger_passes_with_no_new_rows(tmp_path):
    row = _row()
    report = _run(tmp_path, [row], [row])
    assert report["new_observation_rows"] == 0
    assert report["prior_observation_rows_preserved"] == 1
    assert report["status"] == "APPEND_ONLY_LEDGER_AUDITED"


def test_newer_observation_appends_and_preserves_prior(tmp_path):
    old = _row()
    new = _row("2026-11-21T18:00:00Z", "record-2")
    report = _run(tmp_path, [old], [old, new])
    assert report["new_observation_rows"] == 1
    assert report["current_observation_rows"] == 2
    assert report["prior_observation_rows_preserved"] == 1


def test_removing_prior_observation_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="removed or modified"):
        _run(tmp_path, [_row()], [])


def test_modifying_prior_observation_is_rejected(tmp_path):
    old = _row()
    changed = _row()
    changed["source_claim"] = "OUT"
    with pytest.raises(ValueError, match="removed or modified"):
        _run(tmp_path, [old], [changed])


def test_new_observation_must_be_later_for_same_player_game(tmp_path):
    old = _row()
    new = _row("2026-11-21T16:59:59Z", "record-2")
    with pytest.raises(ValueError, match="must be later"):
        _run(tmp_path, [old], [old, new])


def test_new_observation_requires_unique_record_id(tmp_path):
    old = _row()
    new = _row("2026-11-21T18:00:00Z", "record-1")
    with pytest.raises(ValueError, match="unique"):
        _run(tmp_path, [old], [old, new])


def test_duplicate_new_observation_timestamp_is_rejected(tmp_path):
    old = _row()
    new_a = _row("2026-11-21T18:00:00Z", "record-2")
    new_b = _row("2026-11-21T18:00:00Z", "record-3")
    with pytest.raises(ValueError, match="duplicate"):
        _run(tmp_path, [old], [old, new_a, new_b])


def test_non_utc_new_observation_is_rejected(tmp_path):
    old = _row()
    new = _row("2026-11-21T18:00:00-05:00", "record-2")
    with pytest.raises(ValueError, match="UTC"):
        _run(tmp_path, [old], [old, new])


def test_empty_baseline_can_be_initialized(tmp_path):
    new = _row()
    report = _run(tmp_path, [], [new])
    assert report["baseline_observation_rows"] == 0
    assert report["new_observation_rows"] == 1


def test_schema_column_order_must_remain_stable(tmp_path):
    baseline_path = tmp_path / "baseline.csv"
    current_path = tmp_path / "current.csv"
    _write(baseline_path, [_row()])
    with current_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(reversed(REQUIRED_FIELDS)))
        writer.writeheader()
        writer.writerow(_row())
    with pytest.raises(ValueError, match="schema/column order"):
        audit_append_only_player_evidence(baseline_path, current_path, tmp_path / "report.json")
