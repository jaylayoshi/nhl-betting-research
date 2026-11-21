"""Recover and replay the raw archive directly from a committed Git tree."""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
from typing import Any

from .raw_archive_replay import replay_archive


def _git(repository: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", *args], cwd=repository, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return result.stdout


def verify_remote_archive_recovery(
    remote_ref: str = "origin/main",
    archive_path: str = "archive/raw",
    repository: str | Path = ".",
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Extract a committed remote archive into temp storage and replay every JSON record."""
    repo = Path(repository).resolve()
    errors: list[str] = []
    commit_sha: str | None = None
    extracted = 0
    replay_report: dict[str, Any] = {}

    try:
        commit_sha = _git(repo, "rev-parse", "--verify", f"{remote_ref}^{{commit}}").decode().strip()
        prefix = PurePosixPath(archive_path)
        tracked = _git(
            repo, "ls-tree", "-r", "--name-only", commit_sha, "--", archive_path
        )
        paths = [
            line.decode("utf-8") for line in tracked.splitlines()
            if line.decode("utf-8").endswith(".json")
        ]

        with tempfile.TemporaryDirectory(prefix="nhl-remote-archive-recovery-") as temporary:
            extraction_root = Path(temporary)
            for committed_path in paths:
                source_path = PurePosixPath(committed_path)
                if prefix not in source_path.parents:
                    errors.append(f"COMMITTED_PATH_OUTSIDE_ARCHIVE: {committed_path}")
                    continue
                relative = source_path.relative_to(prefix)
                if relative.is_absolute() or ".." in relative.parts:
                    errors.append(f"UNSAFE_COMMITTED_ARCHIVE_PATH: {committed_path}")
                    continue
                destination = extraction_root.joinpath(*relative.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                try:
                    destination.write_bytes(_git(repo, "show", f"{commit_sha}:{committed_path}"))
                    extracted += 1
                except (OSError, subprocess.CalledProcessError) as exc:
                    errors.append(f"COMMITTED_FILE_EXTRACTION_FAILED: {committed_path}: {exc}")

            if extracted == 0:
                errors.append("NO_COMMITTED_ARCHIVE_JSON_FILES_FOUND")
            else:
                replay_report = replay_archive(extraction_root)
                if replay_report.get("status") != "PASSED":
                    errors.extend(replay_report.get("errors", []))
                if replay_report.get("files_found") != extracted:
                    errors.append("EXTRACTED_FILE_COUNT_DIFFERS_FROM_REPLAY_FILE_COUNT")
                if replay_report.get("snapshots_verified") != extracted:
                    errors.append("NOT_ALL_COMMITTED_ARCHIVE_FILES_WERE_REPLAYED")

    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", b"")
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        errors.append(f"REMOTE_ARCHIVE_RECOVERY_FAILED: {exc}; {detail}")

    report = {
        "status": "FAILED" if errors else "PASSED",
        "remote_ref": remote_ref,
        "commit_sha": commit_sha,
        "archive_path": archive_path,
        "committed_archive_files_extracted": extracted,
        "snapshots_restored": replay_report.get("snapshots_restored", 0),
        "snapshots_verified": replay_report.get("snapshots_verified", 0),
        "replay_error_count": replay_report.get("error_count", 0),
        "error_count": len(errors),
        "errors": errors,
        "recovery_source": "COMMITTED_GIT_TREE",
        "recovery_storage": "TEMPORARY_ONLY",
        "repository_modified": False,
        "permanent_database_modified": False,
        "archive_modified": False,
        "betting_status": "NO_BET",
    }
    if report_path is not None:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recover and replay raw snapshots directly from the committed remote Git tree."
    )
    parser.add_argument("--remote-ref", default="origin/main")
    parser.add_argument("--archive-path", default="archive/raw")
    parser.add_argument("--repository", default=".")
    parser.add_argument(
        "--report", default="data/processed/raw_archive_remote_recovery_report.json"
    )
    args = parser.parse_args()
    report = verify_remote_archive_recovery(
        remote_ref=args.remote_ref,
        archive_path=args.archive_path,
        repository=args.repository,
        report_path=args.report,
    )
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
