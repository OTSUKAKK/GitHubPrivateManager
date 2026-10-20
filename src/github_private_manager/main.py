"""Windows 圖形介面入口。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from github_private_manager.core import (
    GitHubManager,
    ManagerError,
    Project,
    ProjectStore,
    parse_public_url,
)


class Task(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, operation):
        super().__init__()
        self.operation = operation

    @Slot()
    def execute(self):
        try:
            result = self.operation(self.progress.emit)
        except (ManagerError, OSError, ValueError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"操作發生未預期錯誤：{type(exc).__name__}: {exc}")
        else:
            self.finished.emit(result)


def default_workspace() -> Path:
    preferred = Path("R:/Github")
    return preferred if preferred.is_dir() else Path.home() / "GitHub"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.manager = GitHubManager()
        self.store: ProjectStore = self.manager.store
        self._threads: list[QThread] = []
        self._active = False
        self.setWindowTitle("GitHub Private Manager")
        self.resize(820, 680)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.tabs.addTab(self._make_create_tab(), "建立私人副本")
        self.tabs.addTab(self._make_manage_tab(), "管理與同步")

        login_bar = QHBoxLayout()
        self.login_btn = QPushButton("登入 GitHub")
        self.login_btn.clicked.connect(self.login)
        login_bar.addWidget(self.login_btn)
        self.refresh_auth_btn = QPushButton("檢查登入狀態")
        self.refresh_auth_btn.clicked.connect(self.check_login)
        login_bar.addWidget(self.refresh_auth_btn)
        login_bar.addStretch()
        layout.addLayout(login_bar)

        layout.addWidget(QLabel("操作記錄"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(300)
        layout.addWidget(self.log, stretch=1)
        self.statusBar().showMessage("就緒")
        self._controls = [
            self.create_btn, self.check_btn, self.sync_btn, self.login_btn, self.refresh_auth_btn
        ]
        self.refresh_projects()
        self._append("工具不會儲存 GitHub 密碼或存取權杖。")

    def _make_create_tab(self) -> QWidget:
        panel = QWidget()
        box = QVBoxLayout(panel)
        form = QFormLayout()
        self.source_input = QLineEdit()
        self.source_input.setPlaceholderText("https://github.com/擁有者/專案名稱")
        self.source_input.editingFinished.connect(self.suggest_name)
        form.addRow("原始公開 Repository：", self.source_input)
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("例如：project-private")
        form.addRow("私人 Repository 名稱：", self.name_input)
        workspace_row = QHBoxLayout()
        self.workspace_input = QLineEdit(str(default_workspace()))
        workspace_row.addWidget(self.workspace_input)
        browse_btn = QPushButton("瀏覽…")
        browse_btn.clicked.connect(self.browse_workspace)
        workspace_row.addWidget(browse_btn)
        form.addRow("本地儲存位置：", workspace_row)
        box.addLayout(form)
        box.addWidget(QLabel("目標 Repo 固定為 Private；保留原始提交歷史、Tags 及 Upstream。"))
        self.create_btn = QPushButton("建立私人副本")
        self.create_btn.clicked.connect(self.create_project)
        box.addWidget(self.create_btn)
        box.addStretch()
        self._browse_btn = browse_btn
        return panel

    def _make_manage_tab(self) -> QWidget:
        panel = QWidget()
        box = QVBoxLayout(panel)
        self.projects = QListWidget()
        box.addWidget(self.projects)
        actions = QHBoxLayout()
        self.refresh_btn = QPushButton("重新整理清單")
        self.refresh_btn.clicked.connect(self.refresh_projects)
        actions.addWidget(self.refresh_btn)
        self.check_btn = QPushButton("檢查原作者更新")
        self.check_btn.clicked.connect(self.check_updates)
        actions.addWidget(self.check_btn)
        self.sync_btn = QPushButton("安全同步更新")
        self.sync_btn.clicked.connect(self.sync)
        actions.addWidget(self.sync_btn)
        box.addLayout(actions)
        self.selected_detail = QLabel("選擇專案後可檢查或同步更新。")
        self.selected_detail.setWordWrap(True)
        box.addWidget(self.selected_detail)
        self.projects.currentRowChanged.connect(self.project_selected)
        open_btn = QPushButton("開啟私人 Repository 網頁")
        open_btn.clicked.connect(self.open_selected)
        box.addWidget(open_btn)
        box.addStretch()
        self._open_btn = open_btn
        return panel

    def _append(self, message: str) -> None:
        self.log.appendPlainText(message)
        self.statusBar().showMessage(message, 12000)

    def suggest_name(self) -> None:
        if self.name_input.text().strip():
            return
        try:
            _, name = parse_public_url(self.source_input.text())
        except ManagerError:
            return
        self.name_input.setText(f"{name}-private")

    def browse_workspace(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "選擇儲存位置", self.workspace_input.text()
        )
        if selected:
            self.workspace_input.setText(selected)

    def login(self) -> None:
        if sys.platform != "win32":
            QMessageBox.information(self, "GitHub 登入", "請在終端機執行 gh auth login --web。")
            return
        try:
            subprocess.Popen(
                ["gh", "auth", "login", "--web", "--git-protocol", "https"],
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
            self._append("已開啟 GitHub 登入視窗。完成授權後請按「檢查登入狀態」。")
        except OSError as exc:
            QMessageBox.warning(self, "無法開啟登入", f"請先安裝 GitHub CLI。\n{exc}")

    def check_login(self) -> None:
        self._start(lambda note: self._check_login_task(note), lambda who: self._append(
            f"GitHub 登入成功：{who}"
        ))

    def _check_login_task(self, note) -> str:
        self.manager.prerequisites()
        return self.manager.current_owner()

    def _set_busy(self, busy: bool) -> None:
        self._active = busy
        for button in self._controls:
            button.setEnabled(not busy)
        self.refresh_btn.setEnabled(not busy)
        self._browse_btn.setEnabled(not busy)
        self._open_btn.setEnabled(not busy)

    def _start(self, operation, on_success) -> None:
        if self._active:
            return
        self._set_busy(True)
        thread = QThread(self)
        task = Task(operation)
        task.moveToThread(thread)
        self._threads.append(thread)
        thread.started.connect(task.execute)
        task.progress.connect(self._append)
        task.finished.connect(on_success)
        task.finished.connect(thread.quit)
        task.failed.connect(self._error)
        task.failed.connect(thread.quit)
        thread.finished.connect(task.deleteLater)
        thread.finished.connect(lambda: self._task_done(thread))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _task_done(self, thread: QThread) -> None:
        if thread in self._threads:
            self._threads.remove(thread)
        self._set_busy(False)

    def _error(self, message: str) -> None:
        self._append(f"失敗：{message}")
        QMessageBox.warning(self, "操作未完成", message)

    def create_project(self) -> None:
        source = self.source_input.text().strip()
        name = self.name_input.text().strip()
        workspace = Path(self.workspace_input.text().strip())
        if not source or not name or not self.workspace_input.text().strip():
            QMessageBox.information(self, "資料未齊全", "請填寫來源網址、名稱及儲存位置。")
            return
        self._append(f"準備建立：{name}")
        self._start(
            lambda note: self.manager.create(source, name, workspace, note),
            self._created,
        )

    def _created(self, project: Project) -> None:
        self.refresh_projects()
        self.tabs.setCurrentIndex(1)
        self._append(f"建立成功：{project.target}")
        QMessageBox.information(
            self, "建立成功", f"私人 Repository：{project.target}\n本地位置：{project.folder}"
        )

    def refresh_projects(self) -> None:
        try:
            items = self.store.load()
        except ManagerError as exc:
            self._error(str(exc))
            return
        self.projects.clear()
        self._project_items = items
        for project in items:
            self.projects.addItem(f"{project.target}   ←   {project.source}")
        if items:
            self.projects.setCurrentRow(0)
        else:
            self.selected_detail.setText("尚未建立私人副本。")

    def selected_project(self) -> Project | None:
        row = self.projects.currentRow()
        if row < 0 or row >= len(self._project_items):
            QMessageBox.information(self, "請選擇專案", "請先在清單中選擇一個 Repository。")
            return None
        return self._project_items[row]

    def project_selected(self, row: int) -> None:
        if 0 <= row < len(self._project_items):
            p = self._project_items[row]
            self.selected_detail.setText(
                f"來源：{p.source}\n私人副本：{p.target}\n本地位置：{p.folder}\n分支：{p.branch}"
            )

    def check_updates(self) -> None:
        project = self.selected_project()
        if project:
            self._start(
                lambda note: self.manager.check_updates(project, note),
                lambda result: self._append(result.description),
            )

    def sync(self) -> None:
        project = self.selected_project()
        if project is None:
            return
        answer = QMessageBox.question(
            self, "確認同步", f"檢查並同步 {project.source} 至 {project.target}？\n"
            "如本地存在未提交變更或分支分歧，程式會停止同步。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._start(
            lambda note: self.manager.sync(project, note),
            self._sync_finished,
        )

    def _sync_finished(self, result: str) -> None:
        self._append(result)
        QMessageBox.information(self, "同步結果", result)

    def open_selected(self) -> None:
        project = self.selected_project()
        if project:
            QDesktopServices.openUrl(QUrl(f"https://github.com/{project.target}"))

    def closeEvent(self, event) -> None:
        if self._active:
            QMessageBox.information(self, "操作進行中", "請完成目前的 Git 操作後再關閉程式。")
            event.ignore()
            return
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("GitHub Private Manager")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
