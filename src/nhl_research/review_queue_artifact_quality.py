"""Validate the two article-player review queue artifacts before upload."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


IDENTITY_FIELDS = {
    "matched_player_names",
    "matched_player_ids",
    "matched_player_identity_details",
    "identity_match_statuses",
}


def validate_review_queue(
    path: str | Path, *, require_unreviewed_status: bool = True
) -> dict[str, int | str]:
    artifact = Path(path)
    if not artifact.is_file():
        raise ValueError(f"Missing review queue artifact: {artifact}")

    with artifact.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = sorted(IDENTITY_FIELDS - fields)
        if missing:
            raise ValueError(
                f"{artifact} is missing required columns: {', '.join(missing)}"
            )
        if require_unreviewed_status and "review_status" not in fields:
            raise ValueError(f"{artifact} is missing required column: review_status")
        rows = list(reader)

    missing_identity_details = [
        str(index)
        for index, row in enumerate(rows, start=2)
        if row.get("matched_player_names", "").strip()
        and not row.get("matched_player_identity_details", "").strip()
    ]
    if missing_identity_details:
        raise ValueError(
            f"{artifact} has player names without paired identity details "
            f"on CSV line(s): {', '.join(missing_identity_details)}"
        )

    if "review_status" in fields:
        non_unreviewed = [
            str(index)
            for index, row in enumerate(rows, start=2)
            if row.get("review_status", "").strip() != "UNREVIEWED"
        ]
        if non_unreviewed:
            raise ValueError(
                f"{artifact} contains rows not marked UNREVIEWED on CSV line(s): "
                f"{', '.join(non_unreviewed)}"
            )

    return {
        "path": str(artifact),
        "rows": len(rows),
        "status": "PASS",
        "review_status_column": "PRESENT" if "review_status" in fields else "IMPLICIT_QUEUE",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grouped", required=True)
    parser.add_argument("--duplicate-source", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()

    # The grouped queue is intentionally a ranked worklist with no decision
    # column. The duplicate-source queue has an explicit UNREVIEWED status.
    results = [
        validate_review_queue(args.grouped, require_unreviewed_status=False),
        validate_review_queue(args.duplicate_source, require_unreviewed_status=True),
    ]
    report = {
        "status": "PASS",
        "artifact_count": len(results),
        "artifacts": results,
        "evidence_ledger_modified": False,
        "betting_status": "NO_BET",
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        "Review queue artifact quality PASSED; "
        + ", ".join(
            f"{item['path']} rows={item['rows']} "
            f"review_status={item['review_status_column']}"
            for item in results
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
