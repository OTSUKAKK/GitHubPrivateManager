"""將公開 GitHub Repository 複製到目前帳戶的全新私人 Repository。"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


class CopyError(Exception):
    """適合直接向使用者顯示的操作錯誤。"""


_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}\Z")
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")


def validate_name(name: str) -> str:
    name = name.strip()
    if not _REPO.fullmatch(name) or name in {".", ".."} or ".." in name:
        raise CopyError("Repository 名稱只能包含英文字母、數字、句點、底線及連字號。")
    return name


def parse_url(value: str) -> tuple[str, str]:
    """只容許 github.com 的 Repository 首頁 HTTPS 網址。"""
    url = urlsplit(value.strip())
    if (
        url.scheme != "https"
        or url.netloc.lower() != "github.com"
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
    ):
        raise CopyError("請貼上 https://github.com/擁有者/專案名稱 格式的公開網址。")
    parts = url.path.strip("/").split("/")
    if len(parts) != 2 or not _OWNER.fullmatch(parts[0]):
        raise CopyError("請輸入 GitHub Repository 首頁網址，而非檔案或子資料夾網址。")
    repository = parts[1]
    if repository.endswith(".git"):
        repository = repository[:-4]
    return parts[0], validate_name(repository)


def git_command(
    args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
    input_text: str | None = None,
) -> str:
    try:
        process = subprocess.run(
            ["git", *args], cwd=cwd, input=input_text, text=True,
            encoding="utf-8", errors="replace", capture_output=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
            timeout=900, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise CopyError("找不到 Git，請先確認已安裝 Git for Windows。") from exc
    except subprocess.TimeoutExpired as exc:
        raise CopyError("Git 操作逾時；請檢查網絡及私人 Repository 狀態。") from exc
    if process.returncode:
        error = (process.stderr or process.stdout).strip()[-500:]
        raise CopyError(f"Git 操作失敗：{error or '請檢查 Git 登入及網絡連線。'}")
    return process.stdout.strip()


def token_from_git(git: Callable = git_command) -> str:
    """由 Git Credential Manager 取得現有憑證，只於記憶體使用。"""
    try:
        reply = git(["credential", "fill"], input_text="protocol=https\nhost=github.com\n\n")
    except CopyError as exc:
        raise CopyError(
            "無法取得 Git 已儲存的 GitHub 登入憑證。可展開「其他登入方式」輸入存取權杖。"
        ) from exc
    data = dict(line.split("=", 1) for line in reply.splitlines() if "=" in line)
    if data.get("protocol") != "https" or data.get("host") != "github.com":
        raise CopyError("Git 憑證的來源並非 github.com，已停止操作。")
    token = data.get("password", "")
    if not token or any(c in token for c in "\r\n"):
        raise CopyError("沒有取得可用的 GitHub 憑證，請使用「其他登入方式」。")
    return token


class GitHubAPI:
    """使用標準函式庫和 GitHub REST API，毋須 GitHub CLI。"""

    def __init__(self, token: str):
        self.token = token

    def request(
        self, method: str, path: str, payload: dict | None = None, *,
        authenticated: bool = True, allow_404: bool = False,
    ) -> dict | None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "GitHubPrivateManager-Python",
        }
        if authenticated:
            headers["Authorization"] = f"Bearer {self.token}"
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(f"https://api.github.com{path}", body, headers, method=method)
        try:
            with urlopen(request, timeout=45) as response:
                data = {} if response.status == 204 else json.load(response)
        except HTTPError as exc:
            if exc.code == 404 and allow_404:
                return None
            if exc.code == 404:
                raise CopyError("GitHub 找不到指定 Repository，或目前帳戶沒有存取權限。") from exc
            if exc.code == 401:
                raise CopyError("GitHub 登入憑證無效，請重新登入或使用其他存取權杖。") from exc
            if exc.code == 403:
                raise CopyError(
                    "GitHub 拒絕操作：憑證可能沒有建立私人 Repository 的權限。"
                ) from exc
            if exc.code == 422:
                raise CopyError("GitHub 拒絕建立 Repository；名稱可能已被使用。") from exc
            raise CopyError(f"GitHub API 回應錯誤（HTTP {exc.code}）。") from exc
        except (OSError, URLError) as exc:
            raise CopyError("無法連接 GitHub API，請檢查網絡連線。") from exc
        except ValueError as exc:
            raise CopyError("GitHub API 回傳了無法識別的資料。") from exc
        if not isinstance(data, dict):
            raise CopyError("GitHub API 回傳了不正確的資料格式。")
        return data




def parse_refs(output: str) -> dict[str, str]:
    """比較來源與目的 Git refs 的名稱及 SHA，忽略欄位空白差異。"""
    refs: dict[str, str] = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) != 2 or not re.fullmatch(r"[0-9a-fA-F]{40,64}", fields[0]):
            raise CopyError("Git 回傳的分支或 Tags 資料格式不正確。")
        sha, ref = fields
        if ref in refs or not ref.startswith(("refs/heads/", "refs/tags/")):
            raise CopyError("Git 回傳的分支或 Tags 清單不正確。")
        refs[ref] = sha.lower()
    return refs


@dataclass(frozen=True)
class CopyResult:
    url: str
    source: str
    branches: int
    tags: int


Progress = Callable[[str], None]


class PrivateCopier:
    def __init__(self, git: Callable = git_command, api_class: type = GitHubAPI):
        self.git = git
        self.api_class = api_class

    @staticmethod
    def _push_env(token: str) -> dict[str, str]:
        encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
        return {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {encoded}",
        }

    def create(
        self, source_url: str, target_name: str, manual_token: str = "",
        progress: Progress | None = None,
    ) -> CopyResult:
        note = progress or (lambda _: None)
        source_owner, source_repo = parse_url(source_url)
        target_name = validate_name(target_name)
        if not shutil.which("git"):
            raise CopyError("找不到 Git，請先確認已安裝 Git for Windows。")
        note("正在確認 GitHub 身份及來源專案……")
        token = manual_token.strip() if manual_token else token_from_git(self.git)
        if not token or "\n" in token or "\r" in token:
            raise CopyError("請提供有效的 GitHub 存取權杖。")
        api = self.api_class(token)
        user = api.request("GET", "/user")
        login = user.get("login", "") if user else ""
        if not _OWNER.fullmatch(login):
            raise CopyError("無法確認目前登入的 GitHub 個人帳戶。")
        source = f"{source_owner}/{source_repo}"
        target = f"{login}/{target_name}"
        if source.casefold() == target.casefold():
            raise CopyError("私人 Repository 不能與原始 Repository 使用相同帳戶及名稱。")
        src = api.request(
            "GET", f"/repos/{quote(source_owner)}/{quote(source_repo)}", authenticated=False
        )
        if not src or src.get("private") is not False or not src.get("default_branch"):
            raise CopyError("來源必須是非空白的公開 GitHub Repository。")
        default_branch = src["default_branch"]
        target_path = f"/repos/{quote(login)}/{quote(target_name)}"
        if api.request("GET", target_path, allow_404=True) is not None:
            raise CopyError("你已經有同名 Repository，請更改私人副本名稱。")
        destination = f"https://github.com/{target}.git"
        created = False
        creation_attempted = False
        try:
            with tempfile.TemporaryDirectory(prefix="github-private-manager-") as tmp:
                bare = Path(tmp) / "source.git"
                note("正在下載原始 Repository 的 Git 歷史、Branches 及 Tags……")
                self.git(
                    ["clone", "--bare", "--quiet", f"https://github.com/{source}.git", str(bare)]
                )
                self.git(["show-ref", "--verify", f"refs/heads/{default_branch}"], cwd=bare)
                branches = len(
                    self.git(["for-each-ref", "--format=%(refname)", "refs/heads"], cwd=bare)
                    .splitlines()
                )
                tags = len(
                    self.git(["for-each-ref", "--format=%(refname)", "refs/tags"], cwd=bare)
                    .splitlines()
                )
                note("正在建立全新的 Private Repository……")
                creation_attempted = True
                new = api.request(
                    "POST", "/user/repos",
                    {"name": target_name, "private": True, "auto_init": False},
                )
                created = True
                if (
                    not new or new.get("private") is not True
                    or new.get("full_name", "").casefold() != target.casefold()
                ):
                    raise CopyError("未能核實新 Repository 為 Private，已停止推送。")
                verified = api.request("GET", target_path)
                if not verified or verified.get("private") is not True:
                    raise CopyError("未能再次確認 Repository 私隱設定，已停止推送。")
                note("正在停用新 Repo 的 GitHub Actions，防止來源工作流程自動執行……")
                try:
                    api.request("PUT", f"{target_path}/actions/permissions", {"enabled": False})
                    action_policy = api.request("GET", f"{target_path}/actions/permissions")
                    if not action_policy or action_policy.get("enabled") is not False:
                        raise CopyError("未能核實 GitHub Actions 已停用，尚未推送任何內容。")
                except CopyError as exc:
                    raise CopyError(
                        "無法安全停用 GitHub Actions；尚未推送來源內容。"
                        "請使用具有 Repository Administration 權限的憑證，"
                        "或先在 GitHub 網頁檢查新建的私人 Repository。"
                        f"\n詳細原因：{exc}"
                    ) from exc
                auth_env = self._push_env(token)
                note("正在推送預設分支……")
                self.git(
                    [
                        "push", destination,
                        f"refs/heads/{default_branch}:refs/heads/{default_branch}",
                    ],
                    cwd=bare, env=auth_env,
                )
                note(f"正在複製全部 {branches} 個分支及 {tags} 個 Tags……")
                self.git(["push", "--all", destination], cwd=bare, env=auth_env)
                self.git(["push", "--tags", destination], cwd=bare, env=auth_env)
                note("正在核對所有分支與 Tags 已完整複製……")
                expected = self.git(
                    ["for-each-ref", "--format=%(objectname) %(refname)",
                     "refs/heads", "refs/tags"], cwd=bare,
                )
                actual = self.git(
                    ["ls-remote", "--refs", destination,
                     "refs/heads/*", "refs/tags/*"],
                    cwd=bare, env=auth_env,
                )
                if parse_refs(expected) != parse_refs(actual):
                    raise CopyError(
                        "遠端分支或 Tags 與來源不一致；可能只複製了部分內容。"
                    )
                current = api.request("GET", target_path)
                if not current or current.get("private") is not True:
                    raise CopyError("複製完成，但無法確認目標為 Private，請立即在 GitHub 檢查。")
                if current.get("default_branch") != default_branch:
                    api.request("PATCH", target_path, {"default_branch": default_branch})
                note("完成！GitHub 已建立私人副本；臨時檔案已清理。")
                return CopyResult(
                    url=f"https://github.com/{target}", source=source,
                    branches=branches, tags=tags,
                )
        except CopyError as exc:
            if created:
                # 建立後失敗時不刪除遠端資料；不要重複建立同名 Repo。
                raise CopyError(
                    f"私人 Repository 已建立，但複製或驗證未全部完成："
                    f"https://github.com/{target}。請先檢查該網頁；原有資料不會被刪除。"
                    f"\n詳細原因：{str(exc).replace(token, '[已隱藏]')}"
                ) from exc
            if creation_attempted:
                raise CopyError(
                    "GitHub 建立 Repository 的結果未能確認。請先檢查帳戶內"
                    f"是否已有 https://github.com/{target}，避免重複建立。"
                    f"\n詳細原因：{str(exc).replace(token, '[已隱藏]')}"
                ) from exc
            raise CopyError(str(exc).replace(token, "[已隱藏]")) from exc
