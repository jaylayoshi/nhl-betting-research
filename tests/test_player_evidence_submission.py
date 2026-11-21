import csv
from pathlib import Path

import pytest

from nhl_research.player_source_evidence import SOURCE_FIELDS
from nhl_research.player_evidence_ledger import REQUIRED_FIELDS
from nhl_research.player_evidence_submission import validate_player_evidence_submission


def _write(path, fields, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _schedule():
    return {"game_id":"2026020301","game_date":"2026-11-22",
            "event_start_utc":"2026-11-22T23:00:00Z","game_state":"FUT",
            "schedule_state":"OK","home_team_abbrev":"VAN","away_team_abbrev":"EDM"}


def _row():
    return {
        "observed_at_utc":"2026-11-22T17:00:00Z","event_start_utc":"2026-11-22T23:00:00Z",
        "game_id":"2026020301","game_date":"2026-11-22","team_abbrev":"VAN","opponent_abbrev":"EDM",
        "player_id":"8478402","player_name":"Example Player","position_group":"skaters",
        "source_published_at_utc":"","source_type":"OFFICIAL_NHL","source_claim":"PROJECTED_TO_PLAY",
        "source_evidence_type":"OFFICIAL_GAME_PREVIEW","source_publisher":"NHL.com",
        "source_review_status":"UNVERIFIED","reviewed_at_utc":"","review_player_identity":"",
        "review_team_identity":"","review_claim_support":"","source_evidence_excerpt":"",
        "source_evidence_locator":"","source_url":"https://www.nhl.com/example","source_record_id":"new-1",
    }


def _run(tmp_path, rows=None, ledger_rows=None):
    sub=tmp_path/"submission.csv"; sched=tmp_path/"schedule.csv"; ledger=tmp_path/"ledger.csv"
    _write(sub,SOURCE_FIELDS,rows if rows is not None else [])
    _write(sched,list(_schedule()),[_schedule()])
    _write(ledger,REQUIRED_FIELDS,ledger_rows if ledger_rows is not None else [])
    return validate_player_evidence_submission(sub,sched,ledger,tmp_path/"validated.csv",tmp_path/"report.json")


def test_empty_submission_is_safe_noop(tmp_path):
    report=_run(tmp_path)
    assert report["status"]=="NO_SUBMISSIONS"
    assert report["validated_submission_rows"]==0
    assert report["ledger_modified"] is False


def test_valid_new_row_passes_and_is_written_only_to_staging(tmp_path):
    report=_run(tmp_path,[_row()])
    assert report["status"]=="SUBMISSION_VALIDATED"
    assert report["validated_submission_rows"]==1
    assert report["ledger_modified"] is False
    with (tmp_path/"validated.csv").open(newline="",encoding="utf-8") as f:
        assert len(list(csv.DictReader(f)))==1


def test_wrong_schedule_identity_rejected(tmp_path):
    row=_row(); row["team_abbrev"]="BOS"
    with pytest.raises(ValueError,match="team/opponent identity"):
        _run(tmp_path,[row])


def test_wrong_event_time_rejected(tmp_path):
    row=_row(); row["event_start_utc"]="2026-11-22T22:00:00Z"
    with pytest.raises(ValueError,match="does not match schedule"):
        _run(tmp_path,[row])


def test_post_event_observation_rejected(tmp_path):
    row=_row(); row["observed_at_utc"]="2026-11-22T23:00:00Z"
    with pytest.raises(ValueError,match="must precede"):
        _run(tmp_path,[row])


def test_duplicate_record_id_against_ledger_rejected(tmp_path):
    row=_row(); old=_row(); old["source_record_id"]="new-1"; old["observed_at_utc"]="2026-11-22T16:00:00Z"
    with pytest.raises(ValueError,match="unique"):
        _run(tmp_path,[row],[old])


def test_new_observation_must_be_later_than_ledger(tmp_path):
    row=_row(); old=_row(); old["source_record_id"]="old-1"; old["observed_at_utc"]="2026-11-22T18:00:00Z"
    with pytest.raises(ValueError,match="later than existing"):
        _run(tmp_path,[row],[old])


def test_partial_submission_row_rejected(tmp_path):
    row=_row(); row["player_name"]=""
    with pytest.raises(ValueError,match="required source evidence fields"):
        _run(tmp_path,[row])


def test_source_evidence_gate_rejects_unsupported_confirmed_claim(tmp_path):
    row=_row(); row["source_claim"]="CONFIRMED_DRESSED"
    with pytest.raises(ValueError,match="CONFIRMED_DRESSED requires"):
        _run(tmp_path,[row])


def test_duplicate_ids_inside_submission_rejected(tmp_path):
    a=_row(); b=_row(); b["player_id"]="8478403"
    with pytest.raises(ValueError,match="unique"):
        _run(tmp_path,[a,b])
