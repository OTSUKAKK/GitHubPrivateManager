import json
from pathlib import Path

import pytest

from github_private_manager.core import (
    GitHubManager,
    ManagerError,
    Project,
    ProjectStore,
    UpdateStatus,
    parse_public_url,
    validate_repo_name,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/owner/repo", ("owner", "repo")),
        ("https://github.com/owner/repo.git/", ("owner", "repo")),
        (" https://GitHub.com/X-1/Tool_2 ", ("X-1", "Tool_2")),
    ],
)
def test_parse_public_url(url, expected):
    assert parse_public_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo",
        "https://evil.example/owner/repo",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/owner/repo?token=value",
        "https://name:secret@github.com/owner/repo",
        "https://github.com/owner/..",
        "https://github.com/owner/repo#readme",
    ],
)
def test_reject_invalid_source_url(url):
    with pytest.raises(ManagerError):
        parse_public_url(url)


def test_validate_repo_name():
    assert validate_repo_name(" sample-private ") == "sample-private"
    with pytest.raises(ManagerError):
        validate_repo_name("../wrong")


def test_project_store_round_trip(tmp_path):
    store = ProjectStore(tmp_path / "config" / "projects.json")
    project = Project("source/repo", "mine/repo-private", str(tmp_path / "repo"), "main")
    store.add(project)
    assert store.load() == [project]
    with pytest.raises(ManagerError):
        store.add(project)
    data = json.loads(store.file_path.read_text(encoding="utf-8"))
    assert data[0]["source"] == "source/repo"
    assert "token" not in json.dumps(data)


def test_status_messages():
    assert "安全同步" in UpdateStatus(0, 2, False).description
    assert "分歧" in UpdateStatus(1, 2, False).description
    assert "未提交" in UpdateStatus(0, 2, True).description


def test_sync_refuses_divergent_branches(tmp_path, monkeypatch):
    folder = tmp_path / "repo"
    (folder / ".git").mkdir(parents=True)
    project = Project("source/original", "mine/target", str(folder), "main")
    calls = []

    def fake_command(args: list[str], cwd: Path | None):
        calls.append(args)
        command = " ".join(args)
        if "remote get-url origin" in command:
            return "https://github.com/mine/target.git"
        if "remote get-url upstream" in command:
            return "https://github.com/source/original.git"
        if "branch --show-current" in command:
            return "main"
        if "repo view mine/target" in command:
            return "true"
        if "rev-list" in command:
            return "1 2"
        return ""

    manager = GitHubManager(ProjectStore(tmp_path / "projects.json"), fake_command)
    with pytest.raises(ManagerError, match="人工合併"):
        manager.sync(project)
    assert not any(args[:2] == ["git", "push"] for args in calls)
    assert not any(args[:2] == ["git", "merge"] for args in calls)


def test_sync_fast_forward_pushes_only_private_target(tmp_path):
    folder = tmp_path / "repo"
    (folder / ".git").mkdir(parents=True)
    project = Project("source/original", "mine/target", str(folder), "main")
    calls = []

    def fake_command(args: list[str], cwd: Path | None):
        calls.append(args)
        command = " ".join(args)
        if "remote get-url origin" in command:
            return "https://github.com/mine/target.git"
        if "remote get-url upstream" in command:
            return "https://github.com/source/original.git"
        if "branch --show-current" in command:
            return "main"
        if "repo view mine/target" in command:
            return "true"
        if "rev-list" in command:
            return "0 3"
        return ""

    manager = GitHubManager(ProjectStore(tmp_path / "projects.json"), fake_command)
    assert "3 個" in manager.sync(project)
    assert ["git", "merge", "--ff-only", "upstream/main"] in calls
    assert ["git", "push", "origin", "main"] in calls


def test_sync_blocks_changed_origin(tmp_path):
    folder = tmp_path / "repo"
    (folder / ".git").mkdir(parents=True)
    project = Project("source/original", "mine/target", str(folder), "main")

    def fake_command(args: list[str], cwd: Path | None):
        if args[:4] == ["git", "remote", "get-url", "origin"]:
            return "https://github.com/another/public.git"
        return ""

    manager = GitHubManager(ProjectStore(tmp_path / "projects.json"), fake_command)
    with pytest.raises(ManagerError, match="網址已被修改"):
        manager.sync(project)
