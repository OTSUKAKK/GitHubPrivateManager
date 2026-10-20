from pathlib import Path

import pytest

from github_private_manager.core import (
    CopyError,
    PrivateCopier,
    parse_refs,
    parse_url,
    token_from_git,
    validate_name,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/a/b", ("a", "b")),
        ("https://github.com/owner-name/repo_2.git/", ("owner-name", "repo_2")),
        (" https://GitHub.com/Me/Project ", ("Me", "Project")),
    ],
)
def test_url_parsing(url, expected):
    assert parse_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://user:pass@github.com/a/b",
        "https://evil.example/a/b",
        "https://github.com/a/b/tree/main",
        "https://github.com/a/b?token=123",
        "https://github.com/a/..",
        "https://github.com/a/b#section",
    ],
)
def test_reject_bad_urls(url):
    with pytest.raises(CopyError):
        parse_url(url)


def test_name_check():
    assert validate_name(" repo-private ") == "repo-private"
    with pytest.raises(CopyError):
        validate_name("../oops")


def test_git_credentials_accept_matching_host():
    def fake_git(args, *, input_text=None):
        assert args == ["credential", "fill"]
        assert input_text == "protocol=https\nhost=github.com\n\n"
        return "protocol=https\nhost=github.com\nusername=me\npassword=secret-token"

    assert token_from_git(fake_git) == "secret-token"


def test_git_credentials_reject_unexpected_host():
    with pytest.raises(CopyError, match="並非 github.com"):
        token_from_git(lambda *args, **kwargs: "protocol=https\nhost=evil.com\npassword=secret")


class FakeAPI:
    calls = []
    already_exists = False
    no_private = False
    actions_enabled = False
    interrupted_creation = False

    def __init__(self, token):
        assert token == "secret-token"

    def request(self, method, path, payload=None, *, authenticated=True, allow_404=False):
        self.calls.append((method, path, payload, authenticated, allow_404))
        if path == "/user":
            return {"login": "mine"}
        if path == "/repos/public/source":
            assert not authenticated
            return {"private": False, "default_branch": "develop"}
        if path == "/repos/mine/source-private/actions/permissions":
            if method == "PUT":
                assert payload == {"enabled": False}
                return {}
            return {"enabled": self.actions_enabled}
        if path == "/repos/mine/source-private":
            if method == "GET" and allow_404:
                return {"private": True} if self.already_exists else None
            return {"private": True, "default_branch": "develop"}
        if method == "POST":
            if self.interrupted_creation:
                raise CopyError("網絡連線中斷")
            assert path == "/user/repos"
            assert payload == {"name": "source-private", "private": True, "auto_init": False}
            return {"private": not self.no_private, "full_name": "mine/source-private"}
        raise AssertionError((method, path))


def build_copy(monkeypatch, fake_git):
    import github_private_manager.core as core

    monkeypatch.setattr(core.shutil, "which", lambda _: "/usr/bin/git")
    FakeAPI.calls = []
    FakeAPI.already_exists = False
    FakeAPI.no_private = False
    FakeAPI.actions_enabled = False
    FakeAPI.interrupted_creation = False
    return PrivateCopier(git=fake_git, api_class=FakeAPI)


def test_copies_every_branch_and_tag(monkeypatch):
    calls = []

    def fake_git(args, *, cwd=None, env=None, input_text=None):
        calls.append((args, cwd, env))
        if args[:2] == ["for-each-ref", "--format=%(refname)"]:
            return (
                "refs/heads/develop\nrefs/heads/feature" if args[2] == "refs/heads"
                else "refs/tags/v1\nrefs/tags/v2"
            )
        if args[:2] == ["for-each-ref", "--format=%(objectname) %(refname)"]:
            return ("a" * 40 + " refs/heads/develop\n" + "b" * 40 + " refs/heads/feature\n"
                    + "c" * 40 + " refs/tags/v1\n" + "d" * 40 + " refs/tags/v2")
        if args[:2] == ["ls-remote", "--refs"]:
            return ("a" * 40 + "\trefs/heads/develop\n" + "b" * 40
                    + "\trefs/heads/feature\n" + "c" * 40 + "\trefs/tags/v1\n"
                    + "d" * 40 + "\trefs/tags/v2")
        return ""

    copier = build_copy(monkeypatch, fake_git)
    result = copier.create("https://github.com/public/source", "source-private", "secret-token")
    assert result.url == "https://github.com/mine/source-private"
    assert (result.branches, result.tags) == (2, 2)
    cmds = [x[0] for x in calls]
    assert any(cmd[:2] == ["clone", "--bare"] for cmd in cmds)
    assert any(cmd[:2] == ["push", "--all"] for cmd in cmds)
    assert any(cmd[:2] == ["push", "--tags"] for cmd in cmds)
    first_push = next(cmd for cmd in cmds if cmd[0] == "push")
    assert "refs/heads/develop:refs/heads/develop" in first_push
    for cmd, directory, env in calls:
        if cmd[0] == "push":
            assert isinstance(directory, Path)
            assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
            assert "secret-token" not in " ".join(cmd)
    assert FakeAPI.calls[-1][0] == "GET"
    assert any(c[0] == "PUT" for c in FakeAPI.calls)


def test_existing_repo_stops_before_clone(monkeypatch):
    calls = []
    copier = build_copy(monkeypatch, lambda *args, **kw: calls.append(args))
    FakeAPI.already_exists = True
    with pytest.raises(CopyError, match="同名 Repository"):
        copier.create("https://github.com/public/source", "source-private", "secret-token")
    assert calls == []


def test_unverified_private_never_pushes(monkeypatch):
    calls = []

    def fake_git(args, **kwargs):
        calls.append(args)
        return ""

    copier = build_copy(monkeypatch, fake_git)
    FakeAPI.no_private = True
    with pytest.raises(CopyError, match="已建立，但複製或驗證未全部完成"):
        copier.create("https://github.com/public/source", "source-private", "secret-token")
    assert not any(cmd[0] == "push" for cmd in calls)


def test_parse_refs_checks_hashes_and_names():
    a = "a" * 40
    b = "b" * 40
    assert parse_refs(f"{a} refs/heads/main\n{b} refs/tags/v1") == {
        "refs/heads/main": a, "refs/tags/v1": b,
    }
    with pytest.raises(CopyError):
        parse_refs("invalid refs/heads/main")
    with pytest.raises(CopyError):
        parse_refs(f"{a} refs/heads/main\n{b} refs/heads/main")


def test_disabled_actions_must_be_verified_before_push(monkeypatch):
    calls = []
    copier = build_copy(monkeypatch, lambda args, **kwargs: calls.append(args) or "")
    FakeAPI.actions_enabled = True
    with pytest.raises(CopyError, match="無法安全停用 GitHub Actions"):
        copier.create("https://github.com/public/source", "source-private", "secret-token")
    assert not any(cmd[0] == "push" for cmd in calls)


def test_creation_timeout_reports_uncertain_remote(monkeypatch):
    calls = []
    copier = build_copy(monkeypatch, lambda args, **kwargs: calls.append(args) or "")
    FakeAPI.interrupted_creation = True
    with pytest.raises(CopyError, match="建立 Repository 的結果未能確認"):
        copier.create("https://github.com/public/source", "source-private", "secret-token")
    assert not any(cmd[0] == "push" for cmd in calls)


def test_remote_reference_mismatch_stops_success(monkeypatch):
    calls = []

    def fake_git(args, **kwargs):
        calls.append(args)
        if args[:2] == ["for-each-ref", "--format=%(refname)"]:
            return "refs/heads/develop" if args[2] == "refs/heads" else ""
        if args[:2] == ["for-each-ref", "--format=%(objectname) %(refname)"]:
            return "a" * 40 + " refs/heads/develop"
        if args[:2] == ["ls-remote", "--refs"]:
            return "b" * 40 + " refs/heads/develop"
        return ""

    copier = build_copy(monkeypatch, fake_git)
    with pytest.raises(CopyError, match="遠端分支或 Tags 與來源不一致"):
        copier.create("https://github.com/public/source", "source-private", "secret-token")
    assert any(c[0] == "push" for c in calls)
