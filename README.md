# GitHub Private Manager

一個簡潔的 Windows Python 圖形工具，將**公開 GitHub Repository 一鍵建立為自己帳戶下的 Private Repository**。不需要使用者學習 Git 指令。

> 本工具建立**獨立私人副本**，並非 GitHub 的 Fork；不會追蹤或同步原作者後續更新。

## 使用方式

需要 **Python 3.11 或以上**、已安裝並登入 GitHub 的 **Git for Windows**，並可連接 GitHub。

```powershell
python -m pip install -r requirements.txt
python main.py
```

1. 貼上公開 Repository 的網址，例如 `https://github.com/owner/project`。
2. 程式自動填寫原始專案名稱；如有需要，可更改私人副本名稱。
3. 按 **建立私人副本**。完成後可直接開啟新的 Private Repository。

正常情況下，程式會透過 `git credential fill` 使用 Git Credential Manager 已保存的 GitHub 憑證。**不需要另外安裝 GitHub CLI**。如現有 Git 憑證沒有 GitHub API 建立 Repository 的權限，可展開「其他登入方式」臨時提供具所需權限的 GitHub Token；程式不會將 Token 寫入設定檔、Repository 或日誌。

## 複製範圍與安全措施

- 保留一般 Git **Commit History、所有 Branches 及 Tags**；優先推送原有預設分支。
- 不複製 Issues、Pull Requests、Secrets、Wiki、GitHub 平台設定、Git LFS 實際物件或 Git Submodule 內容。
- 使用臨時 Bare Clone，完成操作後刪除暫存目錄；不建立永久本地專案及管理清單。
- 建立時指定 **Private**，並在推送前再次透過 GitHub API 核實私隱設定。
- **推送前停用並重新核實目標 Repo 的 GitHub Actions**，避免複製到的第三方 Workflow 自動執行；若沒有足夠權限完成這項安全檢查，程式會停止推送。
- 如目標名稱已存在，會停止而不覆蓋；不會刪除 GitHub Repository、強制推送或修改原始 Repository。
- 推送後會比對來源及目標的分支、Tags 名稱與 SHA，驗證 Git 歷史是否完整。
- 若遠端已建立但推送中途失敗，**遠端可能保留部分內容**，程式不會自動刪除；會顯示私人 Repo 網址及錯誤原因。請先按連結檢查，再自行決定是否刪除未完成的私人副本後重試。若建立請求逾時，亦應先到 GitHub 檢查名稱是否已被使用。
- 依賴 GitHub 對單一檔案、Repository 大小和受保護分支的既有限制，某些大型或特殊專案可能無法完整複製。

## 開發及測試

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
ruff check .
```

GitHub Actions 執行 Python 測試及靜態檢查；**不編譯 EXE**。在 `main` 的 CI 成功後，會為新版本建立**僅包含 GitHub 自動產生原始碼壓縮檔**的 Release，並使用香港書面繁體中文版本說明。舊版 v1.0.0 EXE Release 僅作歷史保留。

本專案使用香港書面繁體中文；必要技術術語保留英文。Repository 為私人專案，目前沒有對外公開授權條款。

### CI Runner

CI uses the dedicated private self-hosted Runner2 label `ghpm-ci` with job-local Python 3.12 via uv. The administrator-configured completion hook clears the dedicated checkout after artifacts and action post-steps; shared toolchains and caches are retained. Existing release triggers are unchanged.
