# CLAUDE.md

本專案的完整架構說明與修改原則統一維護於 `AGENTS.md`，以下匯入其全文；**`AGENTS.md` 為唯一權威來源**，規範有變動時請改 `AGENTS.md`，不要在本檔重複撰寫。

@AGENTS.md

---

## Claude Code 專屬補充

### 環境與指令
- 開發環境為 Windows（PowerShell 為主、Git Bash 可用），路徑含中文，指令中的路徑請加引號。
- 執行測試：`python tools/<test_file>.py`；修改哪個模組就跑對應測試，提交前至少執行 `test_music_import.py`、`test_auto_reply.py`、`test_panel.py`，FAIL 數必須為 0。
- 修改哪個模組，就一併執行 `tools/` 中對應的測試檔（完整清單見 `AGENTS.md` 目錄樹）。
- 根目錄另有 `bot_data.db`、`database.db` 等舊檔；**正式資料庫僅為 `bot_database.db`**，測試絕不可讀寫上述任何真實資料庫。
- 修改 Tailwind 樣式後執行 `npm run build:css` 重新產生 `static/css/tailwind.output.css`，勿直接編輯該產物。

### 對應 `AGENTS.md` 中其他 Agent 工具的規則
- 5.1 第 4 點的 `run_command` / `schedule` 計時器規則，在 Claude Code 中改為：長時間指令使用 Bash/PowerShell 的 `run_in_background`，完成時會自動通知，不需輪詢或 sleep 等待。
- 5.1 第 3 點的 `agent-desktop`：需要操作桌面應用程式時使用 `agent-desktop` skill。
- Git 提交遵循 5.3 Conventional Commits，訊息使用繁體中文，不相干改動分開提交；未經使用者要求不得自行 commit 或 push。
