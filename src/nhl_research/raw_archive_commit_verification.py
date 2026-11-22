"""Verify every file in an immutable archive is present byte-for-byte in a pushed Git commit."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any


def _git(repository: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", *args], cwd=repository, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return result.stdout


def verify_archive_commit(
    archive_dir: str | Path = "archive/raw",
    git_ref: str = "HEAD",
    remote_ref: str | None = "origin/main",
    repository: str | Path = ".",
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Check all archive file coverage/content in a commit and optional remote ancestry.

    This is a read-only check. It does not stage, commit, push, or modify archive
    files. The remote ref must be fetched by the caller before verification.
    """
    repo = Path(repository).resolve()
    archive = Path(archive_dir)
    archive_path = archive if archive.is_absolute() else repo / archive
    errors: list[str] = []
    checked = 0
    mismatched = 0
    missing_from_commit: list[str] = []
    missing_from_worktree: list[str] = []
    commit_sha = ""
    remote_contains_commit: bool | None = None

    try:
        commit_sha = _git(repo, "rev-parse", "--verify", f"{git_ref}^{{commit}}").decode().strip()
        tracked_output = _git(repo, "ls-tree", "-r", "--name-only", git_ref, "--", archive.as_posix())
        committed_paths = {
            line.decode("utf-8") for line in tracked_output.splitlines()
            if line.decode("utf-8")
        }
        worktree_paths = {
            path.relative_to(repo).as_posix()
            for path in archive_path.rglob("*") if path.is_file()
        } if archive_path.is_dir() else set()

        missing_from_commit = sorted(worktree_paths - committed_paths)
        missing_from_worktree = sorted(committed_paths - worktree_paths)
        if missing_from_commit:
            errors.append(f"ARCHIVE_FILES_NOT_COMMITTED: {len(missing_from_commit)}")
        if missing_from_worktree:
            errors.append(f"COMMITTED_ARCHIVE_FILES_MISSING_FROM_WORKTREE: {len(missing_from_worktree)}")
        if not worktree_paths:
            errors.append("NO_WORKTREE_ARCHIVE_FILES_FOUND")

        for relative in sorted(worktree_paths & committed_paths):
            working_bytes = (repo / relative).read_bytes()
            committed_bytes = _git(repo, "show", f"{git_ref}:{relative}")
            checked += 1
            if hashlib.sha256(working_bytes).digest() != hashlib.sha256(committed_bytes).digest():
                mismatched += 1
                errors.append(f"ARCHIVE_COMMIT_CONTENT_MISMATCH: {relative}")

        if remote_ref:
            ancestry = subprocess.run(
                ["git", "merge-base", "--is-ancestor", git_ref, remote_ref],
                cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            remote_contains_commit = ancestry.returncode == 0
            if ancestry.returncode not in (0, 1):
                errors.append(f"REMOTE_ANCESTRY_CHECK_FAILED: {ancestry.stderr.decode(errors='replace').strip()}")
            elif not remote_contains_commit:
                errors.append(f"COMMIT_NOT_REACHABLE_FROM_REMOTE_REF: {remote_ref}")
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", b"")
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        errors.append(f"GIT_VERIFICATION_FAILED: {exc}; {detail}")

    report = {
        "status": "FAILED" if errors else "PASSED",
        "git_ref": git_ref,
        "commit_sha": commit_sha or None,
        "remote_ref": remote_ref,
        "remote_contains_commit": remote_contains_commit,
        "archive_directory": archive.as_posix(),
        "worktree_archive_files": len(worktree_paths) if "worktree_paths" in locals() else 0,
        "committed_archive_files": len(committed_paths) if "committed_paths" in locals() else 0,
        "archive_files_compared_byte_for_byte": checked,
        "archive_content_mismatches": mismatched,
        "archive_files_not_committed": missing_from_commit,
        "committed_archive_files_missing_from_worktree": missing_from_worktree,
        "error_count": len(errors),
        "errors": errors,
        "repository_modified": False,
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
        description="Verify raw archive files are committed and the commit is present on the remote branch."
    )
    parser.add_argument("--archive-dir", default="archive/raw")
    parser.add_argument("--git-ref", default="HEAD")
    parser.add_argument("--remote-ref", default="origin/main")
    parser.add_argument("--repository", default=".")
    parser.add_argument("--report", default="data/processed/raw_archive_commit_verification_report.json")
    args = parser.parse_args()
    report = verify_archive_commit(
        archive_dir=args.archive_dir, git_ref=args.git_ref,
        remote_ref=args.remote_ref, repository=args.repository,
        report_path=args.report,
    )
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
