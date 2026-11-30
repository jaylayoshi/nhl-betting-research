import subprocess

from nhl_research.raw_archive_commit_verification import verify_archive_commit


def _git(path, *args, input_text=None):
    return subprocess.run(
        ["git", *args], cwd=path, check=True, capture_output=True,
        input=input_text, text=True,
    ).stdout.strip()


def _repository(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "core.autocrlf", "false")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    archive = repo / "archive" / "raw" / "2026" / "11" / "21"
    archive.mkdir(parents=True)
    (archive / "one.json").write_text('{"payload":{"score":1}}\n', encoding="utf-8")
    (archive / "two.json").write_text('{"payload":{"score":2}}\n', encoding="utf-8")
    _git(repo, "add", "archive/raw")
    _git(repo, "commit", "-m", "archive snapshots")
    return repo


def test_archive_files_are_verified_against_commit(tmp_path):
    repo = _repository(tmp_path)

    report = verify_archive_commit(repository=repo, remote_ref=None)

    assert report["status"] == "PASSED"
    assert report["archive_files_compared_byte_for_byte"] == 2
    assert report["archive_content_mismatches"] == 0
    assert report["repository_modified"] is False


def test_worktree_tampering_is_detected(tmp_path):
    repo = _repository(tmp_path)
    target = repo / "archive/raw/2026/11/21/one.json"
    target.write_text('{"payload":{"score":999}}\n', encoding="utf-8")

    report = verify_archive_commit(repository=repo, remote_ref=None)

    assert report["status"] == "FAILED"
    assert report["archive_content_mismatches"] == 1
    assert any("ARCHIVE_COMMIT_CONTENT_MISMATCH" in error for error in report["errors"])


def test_uncommitted_archive_file_is_detected(tmp_path):
    repo = _repository(tmp_path)
    target = repo / "archive/raw/2026/11/21/new.json"
    target.write_text('{"payload":{"score":3}}\n', encoding="utf-8")

    report = verify_archive_commit(repository=repo, remote_ref=None)

    assert report["status"] == "FAILED"
    assert report["archive_files_not_committed"] == ["archive/raw/2026/11/21/new.json"]


def test_committed_file_missing_from_worktree_is_detected(tmp_path):
    repo = _repository(tmp_path)
    (repo / "archive/raw/2026/11/21/one.json").unlink()

    report = verify_archive_commit(repository=repo, remote_ref=None)

    assert report["status"] == "FAILED"
    assert report["committed_archive_files_missing_from_worktree"] == ["archive/raw/2026/11/21/one.json"]


def test_remote_ref_containing_commit_passes(tmp_path):
    repo = _repository(tmp_path)

    report = verify_archive_commit(repository=repo, remote_ref="main")

    assert report["status"] == "PASSED"
    assert report["remote_contains_commit"] is True


def test_remote_ref_without_commit_fails(tmp_path):
    repo = _repository(tmp_path)
    empty_tree = _git(repo, "mktree", input_text="")
    unrelated_commit = _git(repo, "commit-tree", empty_tree, "-m", "unrelated history")
    _git(repo, "update-ref", "refs/remotes/origin/main", unrelated_commit)

    report = verify_archive_commit(repository=repo, remote_ref="refs/remotes/origin/main")

    assert report["status"] == "FAILED"
    assert report["remote_contains_commit"] is False
    assert any("COMMIT_NOT_REACHABLE_FROM_REMOTE_REF" in error for error in report["errors"])

def test_all_archive_file_types_are_verified_against_commit(tmp_path):
    repo = _repository(tmp_path)
    csv_path = repo / "archive/raw/2026/11/21/quotes.csv"
    csv_path.write_text("side,price\\nOVER,-120\\n", encoding="utf-8")
    _git(repo, "add", "archive/raw")
    _git(repo, "commit", "-m", "add quote archive file")

    report = verify_archive_commit(repository=repo, remote_ref=None)

    assert report["status"] == "PASSED"
    assert report["archive_files_compared_byte_for_byte"] == 3

    csv_path.write_text("side,price\\nOVER,+100\\n", encoding="utf-8")
    report = verify_archive_commit(repository=repo, remote_ref=None)

    assert report["status"] == "FAILED"
    assert any("quotes.csv" in error for error in report["errors"])
