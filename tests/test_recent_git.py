"""recent_git 的离线测试：只创建并读取临时合成仓库。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director import recent_git
from director.recent_git import recent_commits

NOW = 1_900_000_000
DAY = 86_400
NO_GIT = shutil.which("git")
if NO_GIT is None:  # pragma: no cover - 该测试文件需要本机离线 Git
    raise RuntimeError("these tests require a locally installed Git")
GIT = os.path.abspath(NO_GIT)


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recent_git, "_now", lambda: NOW)


def _git_env() -> dict[str, str]:
    env = {
        "PATH": os.path.dirname(GIT),
        "HOME": os.devnull,
        "LC_ALL": "C",
        "LANG": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Private Author",
        "GIT_AUTHOR_EMAIL": "private-author@example.invalid",
        "GIT_COMMITTER_NAME": "Private Committer",
        "GIT_COMMITTER_EMAIL": "private-committer@example.invalid",
    }
    for name in ("SYSTEMROOT", "WINDIR"):
        value = os.environ.get(name)
        if value:
            env[name] = value
    return env


def _git(
    cwd: Path,
    *args: str,
    at: int | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    env = _git_env()
    if at is not None:
        env["GIT_AUTHOR_DATE"] = f"@{at} +0000"
        env["GIT_COMMITTER_DATE"] = f"@{at} +0000"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [
            GIT,
            "-c",
            "user.name=Synthetic Test",
            "-c",
            "user.email=synthetic@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=20,
        check=True,
    )


def _new_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    template = tmp_path / f"{name}-empty-template"
    template.mkdir()
    _git(repo, "init", "-q", f"--template={template}")
    return repo


def _commit(repo: Path, message: str, at: int) -> str:
    _git(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "--no-gpg-sign",
        "--cleanup=verbatim",
        "-m",
        message,
        at=at,
    )
    return _git(repo, "rev-parse", "HEAD").stdout.decode("ascii").strip()


def test_metadata_window_order_and_exclusions(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)
    old = _commit(repo, "outside window", NOW - 8 * DAY)
    boundary = _commit(repo, "exactly at cutoff", NOW - 7 * DAY)
    newest = _commit(
        repo,
        "newest 标题\n\nBODY-MUST-NOT-APPEAR",
        NOW - DAY,
    )
    middle = _commit(repo, "middle", NOW - 3 * DAY)
    assert len({old, boundary, newest, middle}) == 4

    rows, warning = recent_commits(repo, 7)

    assert warning == ""
    assert [row["sha"] for row in rows] == [newest, middle, boundary]
    assert [row["at"] for row in rows] == [NOW - DAY, NOW - 3 * DAY, NOW - 7 * DAY]
    assert all(isinstance(row["at"], int) for row in rows)
    assert all(set(row) == {"sha", "at", "subject"} for row in rows)
    assert rows[0]["subject"] == "newest 标题"
    rendered = repr(rows)
    assert "BODY-MUST-NOT-APPEAR" not in rendered
    assert "private-author@example.invalid" not in rendered
    assert "private-committer@example.invalid" not in rendered

    limited, limited_warning = recent_commits(repo, 7, limit=1)
    assert [row["sha"] for row in limited] == [newest]
    assert "截断" in limited_warning


def test_limit_marks_truncation(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)
    first = _commit(repo, "first", NOW - 3 * DAY)
    second = _commit(repo, "second", NOW - 2 * DAY)
    third = _commit(repo, "third", NOW - DAY)

    rows, warning = recent_commits(repo, 7, limit=2)

    assert [row["sha"] for row in rows] == [third, second]
    assert "截断" in warning
    assert first not in {row["sha"] for row in rows}

    all_rows, all_warning = recent_commits(repo, 7, limit=3)
    assert [row["sha"] for row in all_rows] == [third, second, first]
    assert all_warning == ""


def test_does_not_discover_parent_repository(tmp_path: Path) -> None:
    outer = _new_repo(tmp_path, "outer")
    _commit(outer, "outer commit", NOW - DAY)
    nested = outer / "not-a-repo"
    nested.mkdir()

    rows, warning = recent_commits(nested, 7)

    assert rows == []
    assert "不是 Git 仓库" in warning

    missing = tmp_path / "missing"
    rows, warning = recent_commits(missing, 7)
    assert rows == []
    assert "不是 Git 仓库" in warning


def test_git_file_is_not_read(tmp_path: Path) -> None:
    donor = _new_repo(tmp_path, "donor")
    _commit(donor, "DONOR-MUST-NOT-LEAK", NOW - DAY)
    wrapper = tmp_path / "wrapper"
    wrapper.mkdir()
    (wrapper / ".git").write_text(f"gitdir: {donor / '.git'}\n", encoding="utf-8")

    rows, warning = recent_commits(wrapper, 7)

    assert rows == []
    assert "不是 Git 仓库" in warning


def test_git_symlink_is_not_read(tmp_path: Path) -> None:
    donor = _new_repo(tmp_path, "symlink-donor")
    _commit(donor, "SYMLINK-DONOR-MUST-NOT-LEAK", NOW - DAY)
    wrapper = tmp_path / "symlink-wrapper"
    wrapper.mkdir()
    try:
        os.symlink(donor / ".git", wrapper / ".git", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")

    rows, warning = recent_commits(wrapper, 7)

    assert rows == []
    assert "不是 Git 仓库" in warning


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_git_junction_is_not_read(tmp_path: Path) -> None:
    import _winapi

    donor = _new_repo(tmp_path, "junction-donor")
    _commit(donor, "JUNCTION-DONOR-MUST-NOT-LEAK", NOW - DAY)
    wrapper = tmp_path / "junction-wrapper"
    wrapper.mkdir()
    junction = wrapper / ".git"
    _winapi.CreateJunction(str(donor / ".git"), str(junction))

    rows, warning = recent_commits(wrapper, 7)

    assert rows == []
    assert "不是 Git 仓库" in warning


def test_alternates_repository_is_skipped(tmp_path: Path) -> None:
    donor = _new_repo(tmp_path, "alternates-donor")
    _commit(donor, "ALTERNATES-DONOR-MUST-NOT-LEAK", NOW - DAY)
    template = tmp_path / "empty-template"
    template.mkdir(exist_ok=True)
    borrower = tmp_path / "alternates-borrower"
    _git(
        tmp_path,
        "clone",
        "-q",
        "--shared",
        "--no-hardlinks",
        f"--template={template}",
        str(donor),
        str(borrower),
    )
    assert (borrower / ".git" / "objects" / "info" / "alternates").is_file()

    rows, warning = recent_commits(borrower, 7)

    assert rows == []
    assert "alternates" in warning


def test_commondir_repository_is_skipped(tmp_path: Path) -> None:
    donor = _new_repo(tmp_path, "commondir-donor")
    _commit(donor, "COMMONDIR-DONOR-MUST-NOT-LEAK", NOW - DAY)
    wrapper = tmp_path / "commondir-wrapper"
    (wrapper / ".git").mkdir(parents=True)
    (wrapper / ".git" / "commondir").write_text(
        str(donor / ".git"), encoding="utf-8"
    )

    rows, warning = recent_commits(wrapper, 7)

    assert rows == []
    assert "不支持" in warning


def test_subject_is_one_safe_line_and_at_most_180_characters(
    tmp_path: Path,
) -> None:
    repo = _new_repo(tmp_path)
    control = _commit(
        repo,
        "  spaced\t\t title\nsecond line \x1b[31mred\x1b[0m  ",
        NOW - 3 * DAY,
    )
    wide = _commit(repo, "界" * 200, NOW - 2 * DAY)
    very_long = _commit(repo, "a" * 700, NOW - DAY)

    rows, warning = recent_commits(repo, 7)

    assert warning == ""
    by_sha = {row["sha"]: row["subject"] for row in rows}
    cleaned = by_sha[control]
    assert cleaned.startswith("spaced title second line")
    assert "\n" not in cleaned and "\t" not in cleaned and "\x1b" not in cleaned
    assert "  " not in cleaned
    assert by_sha[wide] == "界" * 180
    assert len(by_sha[wide]) == 180
    assert by_sha[very_long] == "a" * 180
    assert len(by_sha[very_long]) == 180


def test_obvious_secret_subjects_are_redacted(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)
    fake_github = "ghp_" + "Z" * 36
    fake_password = "hunter2-fake-value"
    fake_bearer = "FakeBearerToken1234567890"
    subjects = [
        f"rotate {fake_github} now",
        f"DB password={fake_password}",
        f"Authorization: Bearer {fake_bearer}",
        "harmless tokenizer and password reset notes",
    ]
    for index, subject in enumerate(subjects):
        _commit(repo, subject, NOW - (len(subjects) - index) * DAY)

    rows, warning = recent_commits(repo, 30)

    assert warning == ""
    rendered = repr(rows)
    assert fake_github not in rendered
    assert fake_password not in rendered
    assert fake_bearer not in rendered
    redacted = recent_git._REDACTED_SUBJECT
    assert [row["subject"] for row in rows] == [subjects[-1]] + [redacted] * 3


def test_empty_repository_is_success_with_empty_warning(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)

    rows, warning = recent_commits(repo, 7)

    assert rows == []
    assert warning == ""


def test_shallow_repository_reports_incomplete_history(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)
    _commit(repo, "older shallow ancestor", NOW - 2 * DAY)
    head = _commit(repo, "shallow head", NOW - DAY)
    (repo / ".git" / "shallow").write_text(f"{head}\n", encoding="ascii")

    rows, warning = recent_commits(repo, 7)

    assert [row["sha"] for row in rows] == [head]
    assert "浅克隆" in warning
    assert "截断" in warning


def test_missing_git_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _new_repo(tmp_path)
    _commit(repo, "commit requiring git lookup", NOW - DAY)
    monkeypatch.setattr(recent_git.shutil, "which", lambda _name: None)

    rows, warning = recent_commits(repo, 7)

    assert rows == []
    assert "Git" in warning and "未找到" in warning


def test_invocation_is_absolute_shell_free_and_minimal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _new_repo(tmp_path)
    _commit(repo, "safe invocation", NOW - DAY)
    monkeypatch.setenv("GITHUB_TOKEN", "environment-canary-not-for-git")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "environment-canary-not-for-git")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "unrelated-git-dir"))
    monkeypatch.setenv("GIT_PAGER", "environment-canary-pager")
    real_run = subprocess.run
    captured: dict[str, object] = {}

    def spy(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return real_run(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(recent_git.subprocess, "run", spy)
    rows, warning = recent_commits(repo, 7)

    assert warning == ""
    assert len(rows) == 1
    command = captured["args"][0]
    assert isinstance(command, list)
    assert Path(command[0]).is_absolute()
    assert command[0] == GIT
    assert "--no-pager" in command
    assert "--no-replace-objects" in command
    assert "--no-lazy-fetch" in command
    assert "--no-show-signature" in command
    assert "--no-ext-diff" in command
    assert "--no-textconv" in command
    assert f"--git-dir={repo / '.git'}" in command

    kwargs = captured["kwargs"]
    assert kwargs["shell"] is False
    assert kwargs["timeout"] is not None and kwargs["timeout"] > 0
    assert kwargs["cwd"] == repo
    env = kwargs["env"]
    assert isinstance(env, dict)
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_CONFIG_SYSTEM"] == os.devnull
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert env["GIT_NO_LAZY_FETCH"] == "1"
    assert env["GIT_ALLOW_PROTOCOL"] == ""
    assert env["PATH"] == os.path.dirname(GIT)
    assert "GITHUB_TOKEN" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "GIT_DIR" not in env
    assert "GIT_PAGER" not in env


def test_parse_anomaly_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _new_repo(tmp_path)
    _commit(repo, "would be valid", NOW - DAY)

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b"not-a-valid-record\x00", stderr=b""
        )

    monkeypatch.setattr(recent_git.subprocess, "run", fake_run)
    rows, warning = recent_commits(repo, 7)

    assert rows == []
    assert "解析异常" in warning


def test_timeout_and_command_failure_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _new_repo(tmp_path)
    _commit(repo, "valid commit", NOW - DAY)
    calls: list[object] = []

    def timeout_run(cmd: object, **kwargs: object) -> object:
        calls.append(cmd)
        assert kwargs["timeout"] is not None
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])  # type: ignore[arg-type]

    monkeypatch.setattr(recent_git.subprocess, "run", timeout_run)
    rows, warning = recent_commits(repo, 7)
    assert rows == []
    assert "超时" in warning
    assert calls

    def failed_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=[], returncode=128, stdout=b"", stderr=b"fatal: synthetic failure\n"
        )

    monkeypatch.setattr(recent_git.subprocess, "run", failed_run)
    rows, warning = recent_commits(repo, 7)
    assert rows == []
    assert "失败" in warning


@pytest.mark.parametrize("days,limit", [(0, 1), (1, 0), (-1, 1), (1, -2)])
def test_non_positive_inputs_are_rejected(
    tmp_path: Path, days: int, limit: int
) -> None:
    with pytest.raises(ValueError):
        recent_commits(tmp_path, days, limit)


def test_sha256_repository_is_supported(tmp_path: Path) -> None:
    repo = tmp_path / "sha256-repo"
    repo.mkdir()
    template = tmp_path / "sha256-template"
    template.mkdir()
    try:
        _git(
            repo,
            "init",
            "-q",
            "--object-format=sha256",
            f"--template={template}",
        )
    except subprocess.CalledProcessError:
        pytest.skip("Git does not support SHA-256 repositories")
    sha = _commit(repo, "sha256 subject", NOW - DAY)
    assert len(sha) == 64

    rows, warning = recent_commits(repo, 7)

    assert warning == ""
    assert rows == [{"sha": sha, "at": NOW - DAY, "subject": "sha256 subject"}]
