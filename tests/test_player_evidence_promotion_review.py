import csv
import pytest
from pathlib import Path
from nhl_research.player_source_evidence import SOURCE_FIELDS, OUTPUT_FIELDS
from nhl_research.player_evidence_ledger import REQUIRED_FIELDS
from nhl_research.player_evidence_promotion_review import build_player_evidence_promotion_review

def write(p,fields,rows):
    with Path(p).open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
def row(**kw):
    r={"observed_at_utc":"2026-11-22T17:00:00Z","event_start_utc":"2026-11-22T23:00:00Z","game_id":"2026020301","game_date":"2026-11-22","team_abbrev":"VAN","opponent_abbrev":"EDM","player_id":"8478402","player_name":"Example Player","position_group":"skaters","source_published_at_utc":"2026-11-22T16:30:00Z","source_type":"OFFICIAL_NHL","source_claim":"PROJECTED_TO_PLAY","source_evidence_type":"OFFICIAL_GAME_PREVIEW","source_publisher":"NHL.com","source_review_status":"VERIFIED","reviewed_at_utc":"2026-11-22T17:05:00Z","review_player_identity":"YES","review_team_identity":"YES","review_claim_support":"YES","source_evidence_excerpt":"Example Player is projected to play.","source_evidence_locator":"Projected lineup section","source_url":"https://www.nhl.com/news/example-preview","source_record_id":"new-record-1"}; r.update(kw); return r
def approved(r):
    return {"observed_at_utc":r["observed_at_utc"],"event_start_utc":r["event_start_utc"],"game_id":int(r["game_id"]),"game_date":r["game_date"],"team_abbrev":r["team_abbrev"],"opponent_abbrev":r["opponent_abbrev"],"player_id":int(r["player_id"]),"player_name":r["player_name"],"position_group":r["position_group"],"participation_status":"EXPECTED","source_evidence_type":r["source_evidence_type"],"source_evidence_excerpt":r["source_evidence_excerpt"],"source_evidence_locator":r["source_evidence_locator"],"review_player_identity":r["review_player_identity"],"review_team_identity":r["review_team_identity"],"review_claim_support":r["review_claim_support"],"source_url":r["source_url"],"source_record_id":r["source_record_id"]}
def run(tmp,rows=None,approved_rows=None,ledger=None):
    v=tmp/"v.csv"; a=tmp/"a.csv"; l=tmp/"l.csv"
    write(v,SOURCE_FIELDS,rows or []); write(a,OUTPUT_FIELDS,approved_rows or []); write(l,REQUIRED_FIELDS,ledger or [])
    return build_player_evidence_promotion_review(v,a,l,tmp/"review.csv",tmp/"report.json")
def test_empty_safe_noop(tmp_path):
    r=run(tmp_path); assert r["status"]=="NO_PROMOTION_CANDIDATES" and r["permanent_ledger_modified"] is False
def test_verified_official_is_review_candidate_only(tmp_path):
    x=row(); r=run(tmp_path,[x],[approved(x)])
    assert r["eligible_for_human_review"]==1 and r["permanent_ledger_modified"] is False
    with (tmp_path/"review.csv").open(newline="",encoding="utf-8") as f: out=list(csv.DictReader(f))
    assert len(out)==1 and list(out[0])==list(REQUIRED_FIELDS)
def test_unverified_is_held(tmp_path):
    x=row(source_review_status="UNVERIFIED",reviewed_at_utc="",review_player_identity="",review_team_identity="",review_claim_support="")
    assert run(tmp_path,[x],[approved(x)])["held_unverified"]==1
def test_nonofficial_is_held(tmp_path):
    x=row(source_type="CREDIBLE_MEDIA",source_publisher="Example News",source_url="https://example.com/a")
    assert run(tmp_path,[x],[approved(x)])["held_non_official"]==1
def test_not_in_source_gate_is_held(tmp_path):
    assert run(tmp_path,[row()],[])["held_not_latest_or_source_gate"]==1
def test_existing_record_id_is_held(tmp_path):
    x=row(); old={f:"" for f in REQUIRED_FIELDS}; old.update(x)
    assert run(tmp_path,[x],[approved(x)],[old])["held_already_in_ledger"]==1
def test_duplicate_record_ids_rejected(tmp_path):
    x=row(); y=row(player_id="8478403")
    with pytest.raises(ValueError,match="unique"): run(tmp_path,[x,y],[approved(x)])
def test_source_approved_identity_mismatch_rejected(tmp_path):
    x=row(); a=approved(x); a["player_id"]=8478403
    with pytest.raises(ValueError,match="identity mismatch"): run(tmp_path,[x],[a])
