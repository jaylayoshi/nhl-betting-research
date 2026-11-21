"""Enforce append-only updates to the manually reviewed player evidence ledger.

Corrections and new information must be new timestamped observations. Existing
ledger rows may not be edited or deleted; the upstream evidence audit remains
responsible for semantic/source validation.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_FIELDS = (
    "observed_at_utc", "event_start_utc", "game_id", "game_date",
    "team_abbrev", "opponent_abbrev", "player_id", "player_name",
    "position_group", "source_published_at_utc", "source_type",
    "source_claim", "source_evidence_type", "source_publisher",
    "source_review_status", "reviewed_at_utc", "review_player_identity",
    "review_team_identity", "review_claim_support", "source_evidence_excerpt",
    "source_evidence_locator", "source_url", "source_record_id",
)


def _read(path: str | Path, label: str) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames or [])
        missing = sorted(set(REQUIRED_FIELDS) - set(fields))
        if missing:
            raise ValueError(f"{label} is missing required columns: {', '.join(missing)}")
        rows = [{field: (row.get(field) or "").strip() for field in fields} for row in reader]
    return fields, rows


def _utc(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{label} must explicitly use UTC")
    return parsed.astimezone(timezone.utc)


def audit_append_only_player_evidence(
    baseline_csv: str | Path,
    current_csv: str | Path,
    report_json: str | Path,
) -> dict[str, Any]:
    baseline_fields, baseline_rows = _read(baseline_csv, "Baseline player evidence ledger")
    current_fields, current_rows = _read(current_csv, "Current player evidence ledger")
    if baseline_fields != current_fields:
        raise ValueError("Player evidence ledger schema/column order changed; append-only update rejected")

    def signature(row: dict[str, str]) -> tuple[str, ...]:
        return tuple(row[field] for field in current_fields)

    baseline_signatures = Counter(signature(row) for row in baseline_rows)
    current_signatures = Counter(signature(row) for row in current_rows)
    removed_or_modified = baseline_signatures - current_signatures
    if removed_or_modified:
        raise ValueError(
            f"Append-only ledger violation: {sum(removed_or_modified.values())} prior observation row(s) were removed or modified"
        )

    baseline_id_list = [row["source_record_id"] for row in baseline_rows]
    baseline_ids = set(baseline_id_list)
    if any(not record_id for record_id in baseline_ids):
        raise ValueError("Baseline contains a blank source_record_id")
    if len(baseline_ids) != len(baseline_id_list):
        raise ValueError("Baseline contains duplicate source_record_id values")
    new_rows: list[dict[str, str]] = []
    remaining = baseline_signatures.copy()
    for row in current_rows:
        sig = signature(row)
        if remaining[sig]:
            remaining[sig] -= 1
        else:
            new_rows.append(row)

    seen_ids = set(baseline_ids)
    latest_by_player: dict[tuple[str, str], datetime] = {}
    for number, row in enumerate(baseline_rows, start=2):
        record_id = row["source_record_id"]
        if not record_id:
            raise ValueError(f"Baseline row {number}: source_record_id is required")
        observed = _utc(row["observed_at_utc"], f"baseline row {number} observed_at_utc")
        key = (row["game_id"], row["player_id"])
        latest_by_player[key] = max(latest_by_player.get(key, observed), observed)

    new_record_ids: set[str] = set()
    new_observations: set[tuple[str, str, str]] = set()
    for number, row in enumerate(new_rows, start=2):
        record_id = row["source_record_id"]
        if not record_id or record_id in seen_ids or record_id in new_record_ids:
            raise ValueError(f"New ledger row {number}: source_record_id must be nonblank and unique")
        new_record_ids.add(record_id)
        observed = _utc(row["observed_at_utc"], f"new ledger row {number} observed_at_utc")
        _utc(row["event_start_utc"], f"new ledger row {number} event_start_utc")
        key = (row["game_id"], row["player_id"])
        observation_key = (row["game_id"], row["player_id"], row["observed_at_utc"])
        if observation_key in new_observations:
            raise ValueError(f"New ledger row {number}: duplicate game/player observation timestamp")
        new_observations.add(observation_key)
        previous = latest_by_player.get(key)
        if previous is not None and observed <= previous:
            raise ValueError(
                f"New ledger row {number}: observation for existing game/player must be later than prior observation"
            )
        latest_by_player[key] = observed

    report: dict[str, Any] = {
        "baseline_observation_rows": len(baseline_rows),
        "current_observation_rows": len(current_rows),
        "new_observation_rows": len(new_rows),
        "prior_observation_rows_preserved": len(baseline_rows),
        "removed_or_modified_prior_rows": 0,
        "new_unique_source_record_ids": len(new_record_ids),
        "status": "APPEND_ONLY_LEDGER_AUDITED",
        "betting_status": "NO_BET",
        "limitations": [
            "This audit proves prior CSV rows were retained byte-for-field and new observations were appended; it does not authenticate source content.",
            "A newer observation supersedes an older observation only in the downstream current-state view; the earlier row remains in the ledger.",
            "Human review and the separate source-evidence audit remain mandatory for all new rows.",
            "Corrections must be represented by a new observation with a unique source_record_id and a later observed_at_utc for that game/player.",
        ],
    }
    target = Path(report_json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit append-only player evidence ledger updates.")
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--current", default="data/market/pregame_player_slate.csv")
    parser.add_argument("--report", default="data/processed/player_evidence_ledger_report.json")
    args = parser.parse_args()
    report = audit_append_only_player_evidence(args.baseline, args.current, args.report)
    print("Append-only player evidence ledger audit complete.")
    for key in ("baseline_observation_rows", "current_observation_rows",
                "new_observation_rows", "prior_observation_rows_preserved",
                "new_unique_source_record_ids", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
