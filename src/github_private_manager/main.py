"""一鍵建立 GitHub 私人副本的 PySide6 介面。"""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from github_private_manager.core import CopyError, CopyResult, PrivateCopier, parse_url


class CopyTask(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, source: str, target: str, token: str):
        super().__init__()
        self.source = source
        self.target = target
        self.token = token

    @Slot()
    def run(self) -> None:
        try:
            result = PrivateCopier().create(
                self.source, self.target, self.token, self.progress.emit
            )
        except CopyError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"發生未預期錯誤（{type(exc).__name__}），請檢查 GitHub 狀態。")
        else:
            self.finished.emit(result)
        finally:
            self.token = ""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("GitHub Private Manager")
        self.resize(650, 430)
        self._busy = False
        self._name_modified = False
        self._thread: QThread | None = None
        self._result_url = ""

        central = QWidget(self)
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(14)
        heading = QLabel("建立 GitHub 私人副本")
        font = heading.font()
        font.setPointSize(17)
        font.setBold(True)
        heading.setFont(font)
        layout.addWidget(heading)
        layout.addWidget(
            QLabel("貼上公開 Repository 網址，複製全部 Branches、Tags 及 Commit History。")
        )

        form = QFormLayout()
        self.source_input = QLineEdit()
        self.source_input.setPlaceholderText("https://github.com/owner/project")
        self.source_input.textChanged.connect(self._suggest_name)
        form.addRow("公開 Repo 網址", self.source_input)
        self.target_input = QLineEdit()
        self.target_input.setPlaceholderText("自動使用原始 Repository 名稱")
        self.target_input.textEdited.connect(self._mark_name_modified)
        form.addRow("新 Repo 名稱", self.target_input)
        layout.addLayout(form)
        layout.addWidget(QLabel("🔒 Private（固定）｜優先使用你現有的 Git 登入；不保留本地副本。"))

        self.advanced_button = QPushButton("其他登入方式（有需要才使用） ▸")
        self.advanced_button.setFlat(True)
        self.advanced_button.clicked.connect(self._toggle_advanced)
        layout.addWidget(self.advanced_button)
        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText("輸入具有建立私人 Repository 權限的 GitHub Token")
        self.token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_input.setVisible(False)
        layout.addWidget(self.token_input)

        actions = QHBoxLayout()
        self.create_button = QPushButton("建立私人副本")
        self.create_button.setDefault(True)
        self.create_button.clicked.connect(self._create)
        actions.addWidget(self.create_button)
        self.open_button = QPushButton("開啟新 Repository")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._open_result)
        actions.addWidget(self.open_button)
        layout.addLayout(actions)
        layout.addWidget(QLabel("操作進度"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(100)
        layout.addWidget(self.log, stretch=1)
        self.statusBar().showMessage("就緒")

    def _mark_name_modified(self, _: str) -> None:
        self._name_modified = True

    def _suggest_name(self, value: str) -> None:
        if self._name_modified:
            return
        try:
            _, repository = parse_url(value)
        except CopyError:
            return
        self.target_input.setText(repository)

    def _toggle_advanced(self) -> None:
        visible = not self.token_input.isVisible()
        self.token_input.setVisible(visible)
        self.advanced_button.setText(
            "其他登入方式 ▾" if visible else "其他登入方式（有需要才使用） ▸"
        )

    def _append(self, message: str) -> None:
        self.log.appendPlainText(message)
        self.statusBar().showMessage(message)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for control in (
            self.create_button, self.source_input, self.target_input,
            self.advanced_button, self.token_input,
        ):
            control.setEnabled(not busy)
        self.create_button.setText("建立中……" if busy else "建立私人副本")

    def _create(self) -> None:
        if self._busy:
            return
        source = self.source_input.text().strip()
        target = self.target_input.text().strip()
        try:
            parse_url(source)
            from github_private_manager.core import validate_name

            validate_name(target)
        except CopyError as exc:
            QMessageBox.warning(self, "請檢查輸入", str(exc))
            return
        token = self.token_input.text().strip()
        self.token_input.clear()
        self._result_url = ""
        self.open_button.setEnabled(False)
        self.log.clear()
        self._set_busy(True)
        thread = QThread(self)
        task = CopyTask(source, target, token)
        task.moveToThread(thread)
        self._thread = thread
        thread.started.connect(task.run)
        task.progress.connect(self._append)
        task.finished.connect(self._success)
        task.failed.connect(self._failure)
        task.finished.connect(thread.quit)
        task.failed.connect(thread.quit)
        thread.finished.connect(task.deleteLater)
        thread.finished.connect(self._thread_done)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    @Slot(object)
    def _success(self, result: CopyResult) -> None:
        self._result_url = result.url
        self.open_button.setEnabled(True)
        self._append(f"建立成功：{result.url}（{result.branches} 個分支、{result.tags} 個 Tags）")
        QMessageBox.information(self, "建立成功", f"私人 Repository 已建立：\n{result.url}")

    @Slot(str)
    def _failure(self, message: str) -> None:
        self._append(f"未完成：{message}")
        QMessageBox.warning(self, "未能完成", message)

    @Slot()
    def _thread_done(self) -> None:
        self._thread = None
        self._set_busy(False)

    def _open_result(self) -> None:
        if self._result_url:
            QDesktopServices.openUrl(QUrl(self._result_url))

    def closeEvent(self, event) -> None:
        if self._busy:
            QMessageBox.information(self, "操作進行中", "請在目前複製操作完成後關閉程式。")
            event.ignore()
        else:
            super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("GitHub Private Manager")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
