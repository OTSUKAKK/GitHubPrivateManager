# GitHub Private Manager

透過 Windows 圖形介面，將公開 GitHub Repository 建立為**獨立的私人副本**，並安全地檢查及同步原作者的後續更新。適合不熟悉 Git 指令的使用者。

> 本工具建立的是獨立 Private Repository，**不是 GitHub Fork**。工具不會公開原作者的程式碼，亦不會將你的私人修改推送到原作者的 Repository。

## 主要功能

- 輸入公開 Repository 網址，一次建立私人副本及本地專案。
- 保留原始預設分支的提交歷史及 Git Tags，並設定 `upstream`（原作者）和 `origin`（你的私人副本）。
- 管理多個專案，檢查原作者有沒有新提交。
- 只在可安全 Fast-forward 時同步；遇到未提交變更或分支分歧會停止操作，**不會強制覆蓋資料**。
- 建立時強制指定 Private，並在後續同步推送前再次核實其 Private 狀態；不儲存 GitHub 密碼或 Token。

## Windows 使用方法

1. 安裝 [Git for Windows](https://git-scm.com/downloads/win) 和 [GitHub CLI](https://cli.github.com/)。
2. 下載 [Releases](../../releases) 的 `GitHubPrivateManager.exe` 並啟動；第一次使用時按「登入 GitHub」，透過瀏覽器完成登入。
3. 貼上原始公開 GitHub Repository 網址。程式會建議私人副本名稱；按需要選擇本地路徑。
4. 按「建立私人副本」。完成後，在「管理與同步」分頁按「檢查原作者更新」或「安全同步更新」。

**重要：** EXE 內已包含 Python GUI 執行環境，但仍需要 Git for Windows 及 GitHub CLI。首個版本未提供程式碼簽署，Windows SmartScreen 可能顯示未知發行者警告。請只從此 Repository 的 Release 下載，並核對 SHA-256。

## 原始碼執行

需要 Python 3.11 或以上：

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
github-private-manager
```

執行測試：

```powershell
python -m pytest
ruff check .
```

## 安全及限制

- 僅支援 `https://github.com/擁有者/Repository` 形式的**公開且非空白** Repository；目前只建立至已登入的個人 GitHub 帳戶。
- 不會複製原作者的 Issues、Pull Requests、Actions Secrets、GitHub 設定或所有非預設分支；只複製**預設分支歷史及 Tags**。不會下載 Git LFS 的檔案內容或 submodules 的內容，可能需要另行處理。
- 同步只支援來源及本地分支仍同名、且可以 Fast-forward 的情況；來源刪除／改名預設分支、雙方提交分歧或本地工作目錄有變更時不會自動修復。
- 建立 Repository 後若網絡中斷或 Tags 推送失敗，**不會自動刪除**已建立的 GitHub Repository 或本地檔案。請檢查 GitHub 狀態後再處理；避免重覆建立同名項目。
- 只保留專案位置、來源、目標和分支在本機 `%LOCALAPPDATA%\GitHubPrivateManager\projects.json`。GitHub 登入由官方 `gh` CLI 管理。
- 本工具只操作你明確選擇的專案；未提供刪除 Repository、Force Push 或強制覆蓋功能。

## 開發及發佈

使用 `src/` 結構、PySide6、pytest、Ruff、PyInstaller。提交 Pull Request 時執行 CI；合併至 `main` 後由 GitHub Actions 在 Windows 編譯 EXE。當 `pyproject.toml` 版本標籤尚未存在時，Release 工作流程才會建立相應版本，避免每次提交重覆發佈。

本 Repository 為私人專案，目前沒有對外公開的軟件授權條款。
