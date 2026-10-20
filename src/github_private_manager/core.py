"""GitHub 私人副本管理；所有外部操作均透過可檢查的命令參數執行。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit


class ManagerError(Exception):
    """可直接提供予使用者的操作錯誤。"""


OWNER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}\Z")
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")


def validate_repo_name(name: str) -> str:
    name = name.strip()
    if not REPO_RE.fullmatch(name) or ".." in name:
        raise ManagerError("Repository 名稱只能使用英文字母、數字、句點、底線及連字號。")
    return name


def parse_public_url(url: str) -> tuple[str, str]:
    """只接受標準 github.com Repository URL，避免不可信 URL 被當作 Git remote。"""
    value = url.strip()
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or parts.netloc.lower() != "github.com"
        or parts.query
        or parts.fragment
    ):
        raise ManagerError("請輸入 https://github.com/擁有者/Repository 格式的公開網址。")
    path = parts.path.strip("/").split("/")
    if len(path) != 2:
        raise ManagerError("請輸入 Repository 首頁網址，不能使用子資料夾或檔案網址。")
    owner, repo = path
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not OWNER_RE.fullmatch(owner):
        raise ManagerError("原始 Repository 擁有者名稱不正確。")
    return owner, validate_repo_name(repo)


def app_data_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    return (Path(root) if root else Path.home() / ".config") / "GitHubPrivateManager"


@dataclass(frozen=True)
class Project:
    source: str
    target: str
    folder: str
    branch: str


@dataclass(frozen=True)
class UpdateStatus:
    ahead: int
    behind: int
    dirty: bool

    @property
    def description(self) -> str:
        if self.dirty:
            return "工作目錄有未提交的變更；同步功能已暫停。"
        if self.ahead and self.behind:
            return f"本地有 {self.ahead} 個提交，上游有 {self.behind} 個提交；須人工處理分歧。"
        if self.behind:
            return f"原作者有 {self.behind} 個新提交，可以安全同步。"
        if self.ahead:
            return f"沒有上游更新；你的版本另有 {self.ahead} 個提交。"
        return "已是最新版本。"


class ProjectStore:
    def __init__(self, file_path: Path | None = None):
        self.file_path = file_path or app_data_dir() / "projects.json"

    def load(self) -> list[Project]:
        if not self.file_path.exists():
            return []
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("資料格式不正確")
            return [Project(**item) for item in data]
        except (OSError, ValueError, TypeError) as exc:
            raise ManagerError(f"無法讀取本地專案清單：{exc}") from exc

    def add(self, project: Project) -> None:
        projects = self.load()
        if any(p.target.casefold() == project.target.casefold() for p in projects):
            raise ManagerError("此私人 Repository 已存在於管理清單。")
        projects.append(project)
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.file_path.with_suffix(".tmp")
        try:
            temp.write_text(
                json.dumps([asdict(p) for p in projects], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temp, self.file_path)
        except OSError as exc:
            raise ManagerError(f"無法儲存專案清單：{exc}") from exc


Command = Callable[[list[str], Path | None], str]
Progress = Callable[[str], None]


def run_command(args: list[str], cwd: Path | None = None) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GH_PROMPT_DISABLED"] = "1"
    try:
        result = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=900,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ManagerError(f"找不到所需程式：{args[0]}。請先安裝 Git 及 GitHub CLI。") from exc
    except subprocess.TimeoutExpired as exc:
        raise ManagerError(f"操作逾時（{args[0]}）。請檢查網絡連線及 Repository 狀態。") from exc
    if result.returncode:
        error = (result.stderr or result.stdout).strip()[-700:]
        raise ManagerError(f"{args[0]} 操作失敗：{error or '未有詳細錯誤訊息'}")
    return result.stdout.strip()


class GitHubManager:
    def __init__(self, store: ProjectStore | None = None, command: Command = run_command):
        self.store = store or ProjectStore()
        self.command = command

    def run(self, *args: str, cwd: Path | None = None) -> str:
        return self.command(list(args), cwd)

    def prerequisites(self) -> None:
        missing = [exe for exe in ("git", "gh") if not shutil.which(exe)]
        if missing:
            raise ManagerError(
                "尚未安裝 " + "、".join(missing) + "。請先安裝 Git for Windows 及 GitHub CLI。"
            )
        self.run("gh", "auth", "status", "--active", "--hostname", "github.com")

    def current_owner(self) -> str:
        owner = self.run("gh", "api", "user", "--jq", ".login").strip()
        if not OWNER_RE.fullmatch(owner):
            raise ManagerError("無法辨識目前登入的 GitHub 帳戶。")
        return owner

    def is_private(self, repo: str) -> bool:
        value = self.run("gh", "repo", "view", repo, "--json", "isPrivate", "--jq", ".isPrivate")
        if value.lower() not in ("true", "false"):
            raise ManagerError(f"無法確認 Repository 私隱設定：{repo}")
        return value.lower() == "true"

    def create(
        self, source_url: str, target_name: str, workspace: Path, progress: Progress | None = None
    ) -> Project:
        note = progress or (lambda message: None)
        self.prerequisites()
        owner, source_repo = parse_public_url(source_url)
        target_name = validate_repo_name(target_name)
        workspace = workspace.expanduser().resolve()
        target_folder = workspace / target_name
        if target_folder.exists() or target_folder.is_symlink():
            raise ManagerError("目的資料夾已存在。為保護現有資料，請更換名稱或位置。")
        username = self.current_owner()
        source = f"{owner}/{source_repo}"
        target = f"{username}/{target_name}"
        if source.casefold() == target.casefold():
            raise ManagerError("原始 Repository 與目標 Repository 不能相同。")
        note("確認原始專案為公開及非空白 Repository……")
        if self.is_private(source):
            raise ManagerError("原始 Repository 並非公開；本工具目前只支援公開來源。")
        is_empty = self.run(
            "gh", "repo", "view", source, "--json", "isEmpty", "--jq", ".isEmpty"
        )
        if is_empty.lower() != "false":
            raise ManagerError("原始 Repository 尚未有提交，無法複製。")
        if any(p.target.casefold() == target.casefold() for p in self.store.load()):
            raise ManagerError("此私人 Repository 已加入管理清單。")
        note("設定 GitHub 驗證及建立本地副本……")
        self.run("gh", "auth", "setup-git")
        workspace.mkdir(parents=True, exist_ok=True)
        self.run(
            "git", "clone", "--origin", "upstream", f"https://github.com/{source}.git",
            str(target_folder),
        )
        branch = self.run("git", "branch", "--show-current", cwd=target_folder)
        if not branch:
            raise ManagerError("無法識別原始 Repository 的預設分支。")
        note("在你的 GitHub 帳戶建立 Private Repository 並推送提交……")
        self.run(
            "gh", "repo", "create", target, "--private", "--source", str(target_folder),
            "--remote", "origin", "--push",
        )
        note("驗證新 Repository 的私隱權限……")
        if not self.is_private(target):
            raise ManagerError("重要：新 Repository 未能確認為 Private，已停止後續操作。")
        project = Project(
            source=source, target=target, folder=str(target_folder), branch=branch
        )
        self.store.add(project)
        note("推送原始 Git Tags……")
        self.run("git", "push", "origin", "--tags", cwd=target_folder)
        return project

    def _validate_remotes(self, project: Project) -> Path:
        folder = Path(project.folder)
        if not folder.is_dir() or not (folder / ".git").exists():
            raise ManagerError("本地 Repository 路徑不存在或不是 Git 專案。")
        for remote, expected in (("origin", project.target), ("upstream", project.source)):
            value = self.run("git", "remote", "get-url", remote, cwd=folder).strip()
            options = {
                f"https://github.com/{expected}",
                f"https://github.com/{expected}.git",
                f"git@github.com:{expected}.git",
                f"git@github.com:{expected}",
            }
            if value.casefold() not in {item.casefold() for item in options}:
                raise ManagerError(f"{remote} 網址已被修改，為安全起見已停止操作。")
        current = self.run("git", "branch", "--show-current", cwd=folder)
        if current != project.branch:
            raise ManagerError(f"請先切換至 {project.branch} 分支，再進行同步。")
        if not self.is_private(project.target):
            raise ManagerError("目標 Repository 並非 Private，已停止操作以免意外公開內容。")
        return folder

    def check_updates(self, project: Project, progress: Progress | None = None) -> UpdateStatus:
        folder = self._validate_remotes(project)
        if progress:
            progress("正在取得原作者最新提交……")
        self.run("git", "fetch", "upstream", "--prune", cwd=folder)
        self.run(
            "git", "show-ref", "--verify", f"refs/remotes/upstream/{project.branch}",
            cwd=folder,
        )
        counts = self.run(
            "git", "rev-list", "--left-right", "--count",
            f"HEAD...refs/remotes/upstream/{project.branch}", cwd=folder,
        ).split()
        if len(counts) != 2:
            raise ManagerError("無法計算與原作者的提交差異。")
        dirty = bool(self.run("git", "status", "--porcelain", cwd=folder))
        return UpdateStatus(ahead=int(counts[0]), behind=int(counts[1]), dirty=dirty)

    def sync(self, project: Project, progress: Progress | None = None) -> str:
        note = progress or (lambda message: None)
        status = self.check_updates(project, note)
        if status.dirty:
            raise ManagerError("工作目錄有未提交的變更。請先提交或備份，再進行同步。")
        if status.ahead and status.behind:
            raise ManagerError(
                "本地與上游均有新提交。為避免覆蓋修改，已停止自動同步；需人工合併。"
            )
        if not status.behind:
            return status.description
        folder = Path(project.folder)
        note("正在進行不會覆蓋本地提交的 Fast-forward 合併……")
        self.run("git", "merge", "--ff-only", f"upstream/{project.branch}", cwd=folder)
        note("再次確認私人權限並推送更新……")
        self._validate_remotes(project)
        self.run("git", "push", "origin", project.branch, cwd=folder)
        return f"已安全同步 {status.behind} 個新提交至私人 Repository。"
