# Discord Bot

[English](README.en.md) · **繁體中文**

[官方網站](https://patricksu.nkhost.dev) · [服務條款](https://patricksu.nkhost.dev/terms) · [隱私權政策](https://patricksu.nkhost.dev/privacy) · [指令文檔](https://patricksu.nkhost.dev/docs) · [控制面板](https://patricksu.nkhost.dev/panel)

## 簡介

這是一個使用 `discord.py` 與 `aiohttp` 編寫的 Discord 機器人專案。

支援功能：

- `/ping`：檢查機器人延遲
- `/choice`：從使用者輸入的選項中隨機選一個
- `/quotes`：顯示隨機名言或笑話，並支援互動按鈕
- `/steal emoji:<emoji>`：從 Discord 表情符號字串或引用直接下載並複製到本伺服器；可一次處理多個 emoji，超過 256 KB 時會給出友善文字提示
- `/bot_steal emoji:<emoji>`：後台專屬（`owner_guild_only` 且限機器人擁有者），運作原理與 `/steal` 相同，但會將表情符號直接新增至機器人的表情符號（Application Emojis）
- `/weather <city>`：查詢全台各縣市即時天氣預報
- `/bus`：使用下拉式選單查詢台灣公車即時到站資訊
- `/server_info`：顯示目前伺服器詳細資訊
- `/welcome_active`：開啟歡迎訊息設定面板（設定歡迎頻道、規則頻道、身份組領取頻道與新成員自動身份組）
- `/welcome_inactive`：取消伺服器歡迎訊息功能
- **專屬身分組自動建立**：機器人加入新伺服器時自動為自己建立並指派「炙彗JI器人」身分組（需「管理身分組」權限）
- `/reaction_roles_create`：發送「按表符領身份組」訊息（每伺服器可多則），成員按表符自動獲得身份組、取消表符自動收回，亂按的其他表符會被自動移除；需「管理伺服器」權限
- `/reaction_roles_edit`：以選單選擇要編輯的訊息，支援視覺化編輯配對（身分組原生選單＋到訊息上按表符直接捕捉，免複製 ID）、修改訊息文字或切換「僅限有效表符」；需「管理伺服器」權限
- `/music_join`：加入使用者目前所在的語音頻道
- `/music_leave`：離開目前所在的語音頻道
- `/music_play [query] [playlist] [shuffle]`：搜尋並播放音樂、點播個人歌單、官方歌單、伺服器公開歌單或輸入他人 6 碼跨服分享碼點播；若目前已在播放，會自動排入佇列（支援 YouTube／SoundCloud 關鍵字、網址或 YouTube 播放清單網址（`/playlist?list=`、`watch?v=...&list=`、`youtu.be`）批量匯入，具備 yt-dlp 平坦解析備援；可選開啟 `shuffle`，僅在開啟當下將歌單整份隨機排列，之後新增歌曲一律排在佇列尾端）
- `/music_play_next <query>`：插播，搜尋一首歌曲並插入佇列最前面，下一首就會播放它
- `/music_queue`：顯示目前伺服器的播放佇列（正在播放中的歌曲＋接下來排隊的清單；支援觸發控制面板自動置底）
- `/music_queue_clear`：清空目前的播放佇列（不影響正在播放的歌曲）
- `/music_pause`：暫停目前播放的歌曲
- `/music_resume`：繼續播放被暫停的歌曲
- `/music_skip`：跳過目前歌曲並播放佇列中的下一首
- `/music_loop [mode]`：切換循環模式（關閉 → 單曲 → 佇列，可指定模式或留空循序切換）
- `/music_seek <time>`：跳轉到指定時間（支援秒數、`mm:ss`、`hh:mm:ss`，或 `+10`／`-15` 相對秒數）
- `/music_stop`：停止播放並清空佇列（需全員投票同意）
- `/music_set_channel [channel]`：設定點歌頻道，音樂指令只在該頻道回應；不帶參數則取消限制。需「管理伺服器」權限
- `/music_node_status`：全域查看所有已設定／註冊 Lavalink 節點的連線狀態、玩家數、延遲（ms）與 CPU／記憶體負載（包含離線節點）
- `/node_kill node:<identifier>`：後台擁有者專屬（`owner_guild_only` 且檢查 `OWNER_ID`），模擬指定節點斷線以實測雙節點故障轉移
- `/node_revive node:<identifier>`：後台擁有者專屬（`owner_guild_only` 且檢查 `OWNER_ID`），重新連線指定節點
- `/music_playlist [member]`：查看自己或指定成員的個人專屬歌單（分頁檢視，附前往控制面板按鈕）
- `/music_playlist_create <name> [is_public]`：建立個人專屬音樂歌單（上限 1 個歌單，最多 500 首；自動獲取 6 碼跨服分享碼）
- `/music_playlist_add <query>`：搜尋歌曲或 YouTube 播放清單並新增至個人歌單（上限 500 首；自動攔截直播串流，內建 URL 去重判定，重複歌曲自動忽略）
- `/music_playlist_edit [name] [is_public] [move_from] [move_to] [delete_index] [regenerate_share_code]`：編輯個人歌單（改名、公開/私人切換、排序、刪除曲目或重產分享碼）
- `/music_playlist_remove`：刪除個人專屬音樂歌單（具備確認按鈕防呆）
- `/music_playlist_sync`：一鍵將當前伺服器的播放佇列同步新增至個人歌單中
- `/auto_reply_add`：新增關鍵字自動回覆規則（規則名稱、偵測關鍵字、機器人回覆內容、生效範圍）。需「管理伺服器」權限
- `/auto_reply_edit`：編輯自動回覆規則（輸入框編輯關鍵字／回覆內容，留空＝刪除該項；也能暫停或恢復整條規則）。需「管理伺服器」權限
- `/auto_reply_list`：列出所有自動回覆規則（一頁一條，可翻頁：規則名稱、狀態、關鍵字、回覆內容、生效範圍）。需「管理伺服器」權限
- `/auto_reply_remove`：刪除自動回覆規則（從已生效的偵測關鍵字選單中選取，刪除前需確認）。需「管理伺服器」權限
- `/tts`：將輸入文字透過 Google 文字轉語音 (gTTS) 轉換為語音並輸出為 MP3 檔案傳送（支援自訂檔名與語言代碼，預設英文 en）
- `/economy_daily`：每日簽到領取金幣獎勵（連續簽到可享額外加成）
- `/economy_hourly`：每小時簽到領取零用錢
- `/economy_balance [member]`：查詢自己或指定成員的全域金幣餘額與富豪排名
- `/economy_leaderboard`：查看全域金幣富豪排行榜前 10 名與自己的名次
- `/economy_pay <recipient> <amount>`：將金幣轉帳給其他成員（依後台設定扣除手續費）
- `/economy_slots`：花費金幣遊玩皇家拉霸機，湊齊相同圖案贏取倍率獎金
- `/economy_gamble`：花費金幣玩擲硬幣猜正反、或擲骰子猜大小／單雙
- `/economy_blackjack`：花費金幣與莊家進行 21 點撲克牌對決（支援抽牌、停牌、雙倍下注）
- `/economy_scratch`：花費金幣購買九宮格互動刮刮樂，湊滿 3 個相同圖案贏大獎
- `/economy_admin`：後台專屬（`owner_guild_only`）參數控制面板，修改簽到獎勵、小遊戲倍率與管理使用者金幣
- `/temp_message`：發送限時訊息（可輸入文字或上傳圖片，由機器人代為傳送並於底部附上 `-# 由 {username} 傳送` 與動態剩餘時間，到期後自動刪除；亦支援對自己的訊息按右鍵「限時訊息」透過私密下拉選單設定時效）
- `/shorten`（或 `/reurl`）：透過 Reurl.cc 快速縮短網址（支援 UTM 追蹤參數與公開／私密回覆），亦支援右鍵訊息選單「縮短訊息中的網址」
- AI 智慧問答系列：`/ai`、`/ai_reset`（`/reset`）、`/ai_provider`（`/provider`）、`/ai_persona`（`/persona`）、`/ai_config`、`/ai_settings`，支援圖文與影片多模態（含影片時預設使用 `minimaxai/minimax-m3.1-flash`）與 `@機器人`／回覆／專屬頻道自然對話（自動過濾轉發訊息與非 AI 訊息回覆）、多供應商免費自動容錯鏈（Google AI Studio → NVIDIA NIM）、預設 `gemini-3.5-flash-lite` 與獨立拆分 Gemini／NVIDIA 模型選單（含 `gemini-4-hydrogen`、`z-ai/glm-5.3-flash`、`minimaxai/minimax-m3.1-flash`、`mistralai/mistral-large-4-1t-a52b` 等），完全免費無 AI 貨幣扣款；支援動態工具調用（依需求讀取機器人資料／代執行指令，執行前嚴格驗證使用者權限與階層並對高風險操作顯示確認按鈕卡片）、Discord 應用程式表情符號使用、行內 LaTeX Unicode 自動排版與區塊公式／Markdown 表格純黑圓角 PNG 卡片渲染，並於超出上限時自動切割為多則 Container
- `/幹話`（或 `/ganhua`）：無參數直接隨機生成一句道地台灣幹話吐槽；亦支援對任意訊息按右鍵「應用程式」→「用幹話回覆」，或直接**回覆該訊息並輸入 `/幹話`／`/ganhua`** 於頻道針對對象訊息講幹話，若 `memes_data.json` 無匹配主題則自動呼叫 `gemini-3.5-flash-lite`（並以 NVIDIA NIM `z-ai/glm-5.3-flash` 快速備援）生成符合對象訊息的幹話並由 AI 填入關鍵字自動寫入 `memes_data.json`（機器人僅輸出幹話內容，修改 `memes_data.json` 後可使用 `/reload_cogs` 重載 `cogs.ganhua` 即時套用）
- **伺服器管理套件（`/manage_*`）**：包含 `/manage_kick`、`/manage_ban`、`/manage_unban`、`/manage_timeout`、`/manage_untimeout`、`/manage_warn`、`/manage_warnings`、`/manage_purge`、`/manage_slowmode`、`/manage_lock`、`/manage_unlock`、`/manage_channel_create`、`/manage_channel_edit`、`/manage_channel_delete`、`/manage_announce`、`/manage_pin`、`/manage_role`、`/manage_nick`、`/manage_voice`、`/manage_member_info`、`/manage_msg_history`，依指令分層嚴格驗證執行者與機器人權限、頻道覆寫、身分組階層及高風險二次確認按鈕
- **機器人狀態訊息輪替**：自動定時輪替 Discord 狀態訊息（支援「正在玩／正在聽／正在觀看／競爭中／自訂狀態」、手機上線圖示狀態 `mobile` 與 `{guilds}`、`{users}`、`{commands}`、`{latency}`、`{command_uses}`、`{songs_played}`、`{uptime}`、`{daily_checkins}` 動態變數），擁有者可於 Web 控制面板「管理員設定 → 狀態訊息輪替」即時增刪、拖曳排序與調整秒數（預設 30 秒）
- **伺服器機器人檔案設定（Web 控制面板）**：具備管理權限的伺服器管理員可於 Web 控制面板「伺服器設定 → 機器人檔案設定」自訂機器人在該伺服器的專屬暱稱、11 種 Unicode 名稱字體轉換與即時預覽、名稱顏色（支援單色與已加成伺服器的雙色漸層／全息身分組色彩）以及伺服器專屬頭像與橫幅（支援本地圖片上傳或公開網址，並保留單獨還原／全部重設選項）
- `!sync`（擁有者專用）：即時同步全域斜線／右鍵指令；`!sync guild` 或 `!sync .` 可立即同步目前伺服器指令

### 點歌者操作鎖

`/music_pause`、`/music_resume`、`/music_skip`、`/music_stop`、`/music_seek` 五個指令受到「點歌者操作鎖」保護：

- 當前曲目的點歌者若還在機器人所在的語音頻道，僅點歌者本人能直接操作；點歌者退出語音頻道後，任何人都能操作。
- **暫停／續播**：非點歌者使用時，機器人會在原文字頻道公開發送請求，附「✅ 允許／❌ 拒絕」按鈕，只有點歌者能按；按鈕為一次性（決定後即失效），30 秒內未決定視為拒絕。
- **停止**：任何人使用都會發起全員投票，同意／不同意按鈕即時顯示人數；任何一票不同意即否決，全員同意才會停止，按鈕同樣 30 秒有效。頻道裡只剩自己時不用投票、直接執行。投票被否決後，同一首歌在下一首開始播放前無法再次發起投票。
- **拒絕鎖**：同一首歌的操作請求被拒絕或逾時後（含暫停／續播按鈕請求，以及被否決或逾時結算為否決的停止投票），在下一首開始播放前不得再次提出或發起；換歌後自動解鎖。

### 互動式 UI 控制面板（第 5 週新增）

點播音樂開始播放時（`on_wavelink_track_start`），機器人會自動於點歌文字頻道發送「多按鈕互動控制面板」：

- **6 顆即時操作按鈕**：
  - 按鈕只顯示專屬圖示、不放文字：Bot 啟動時自動把 `static/emojis/music/` 中的圖示上傳為應用程式表情符號，名稱一律為 `music_btn_<動作>`（如 `music_btn_pause`、`music_btn_loop_one`）；已有同名表情符號會直接沿用，上傳失敗時自動改用 Unicode 表情符號。圖示可用 `python tools/gen_music_button_icons.py` 重新產生。
  - `⏯ 暫停/繼續`：單一切換按鈕，播放中顯示藍色暫停圖示、暫停中顯示綠色播放圖示。
  - `⏭ 切歌`：跳過目前歌曲播放下一首；佇列沒有待播歌曲時自動設為 `disabled`。
  - `⏹ 停止`：停止播放並清空佇列（發起全員投票）。
  - `🔉 音量 −`：降低音量 10%；降至 0% 時自動設為 `disabled`。
  - `🔊 音量 +`：提高音量 10%；升至 100% 時自動設為 `disabled`。
  - `🔀 隨機：關閉 / 開啟`：一鍵打亂播放佇列順序（不影響當前正在播放的歌曲）。
- **動態狀態同步**：
  - 切歌、暫停、繼續、音量微調、隨機切換或佇列異動時，面板訊息與按鈕即時原地編輯更新（`edit_message`），避免洗版。
  - 播放結束、佇列清空或 Bot 離開語音頻道時，自動將面板更新為「已結束」狀態，所有按鈕設為 `disabled`。
- **持久化 View 與重啟防呆**：
  - 控制面板採用持久化 View（`bot.add_view()`，`timeout=None`，按鈕具備唯一固定 `custom_id`）。
  - Bot 重啟後，舊面板按鈕被按下時若播放器已銷毀，機器人將以 ephemeral 訊息提示「目前沒有播放中的內容」，並自動將該舊面板按鈕全部 disable，避免互動失敗或產生未處理例外。
- **多伺服器狀態隔離與權限防呆**：
  - 各伺服器控制面板訊息以 `guild_id` 字典嚴格隔離，互不干擾。
  - 統一於 `interaction_check` 檢查操作者是否與 Bot 處於同一個語音頻道，非同頻道成員無法操作。


### 現代化 UI Components V2 與進階播放韌性（第 7 週新增）

為配合 Discord 官方現代化介面更新，音樂控制面板全面升級為 UI Components V2 架構，並導入多項容錯與自動修復機制：

- **Container 視覺化容器與右上角封面縮圖**：
  - 控制面板外層採用 `discord.ui.Container` 容器，頂部配置 `ui.Section`，右上角以 `accessory=ui.Thumbnail(artwork_url)` 呈現精緻小圖封面。
  - 封面縮圖由 `get_track_artwork()` 自動解析，支援 YouTube 網址/ID 自動推導（`hqdefault.jpg`），完全不消耗主機記憶體快取。
- **動態防洗版自動置底（Sticky Panel）**：
  - 當普通成員在點歌頻道發送聊天訊息或執行 `/music_queue` 產生佇列訊息時，自動啟動防抖（Debounce）定時器，將控制面板平滑移動至頻道最底端並安全刪除舊面板訊息，避免控制介面被刷掉。
  - 內建訊息 ID 追蹤與自我排除，杜絕無限觸發迴圈與幽靈訊息。
- **Lavalink 404 Session Lost 自動復原與斷點續播**：
  - 自動攔截 Lavalink WebSocket 404 Session Lost 異常，具備連線去重保護，自動重啟 WebSocket 連線、重送語音狀態，並從斷線前的播放秒數無縫續播。
- **直播串流防斷流續播**：
  - 直播串流（`is_stream=True`）因 HLS 視窗刷新被觸發 finished 時，系統自動重抓串流位址並無縫銜接續播，徹底解決長播自動中斷問題。


### 用戶個人專屬歌單與 6 碼跨服分享碼（第 7 週新增）

每位 Discord 用戶皆可在機器人中建立專屬個人的雲端音樂歌單，所有資料持久化儲存於 SQLite 資料庫（`bot_database.db`）：

- **專屬歌單規格**：每位用戶上限建立 1 個個人歌單，單一歌單最多容納 500 首歌曲（系統會自動攔截直播串流，避免無法回放的暫時串流混入歌單）。
- **官方歌單**：Bot 擁有者可於 Web 控制面板「管理員設定 → 官方歌單」建立多個官方歌單並管理曲目（新增、排序、刪除、重新命名），所有使用者皆可在任何伺服器的 `/music_play` 直接選取播放；`playlist` 選單中官方歌單排列於個人歌單之後。
- **6 碼英數跨服分享碼**：歌單建立後系統自動配發一組獨一無二的 6 碼英數分享碼（如 `5Y1V36`）。無論設為公開或私人，在任何伺服器的 `/music_play` 指令將此 6 碼填入 `playlist` 參數，即可跨伺服器播放該歌單，並自動為點播者收藏該歌單。若重新產生分享碼，舊碼與他人先前的收藏立即失效。
- **URL 智能去重機制**：新增歌曲至歌單時，系統自動比對歌曲連結（包含 YouTube 參數標準化與 ID 解析），重複歌曲自動忽略並提示略過數量，確保歌單不被重複歌曲灌滿。
- **Web 控制面板個人設定專區**：用戶登入 Web 控制面板後可直接進入「個人設定」，提供全功能視覺化歌單編輯器（即時更名、公開/私人權限切換、拖曳或上下按鈕調整順序、輸入網址搜尋新增、刪除曲目二次確認彈框、重新產生分享碼與管理他人收藏歌單）。


### 動態 Embed 與進度條渲染（第 6 週新增）

在播放音樂時，控制面板 Embed 整合即時中繼資料與定時動態進度條，為聽歌成員提供視覺化播放狀態：

- **動態曲目中繼資料 Embed**：
  - 呈現曲目標題（可點擊 Markdown 超連結）、作者、音量百分比、循環模式、封面縮圖（Thumbnail，直接使用 URL 不額外快取圖片本體以節省 Render 512MB RAM 限制）、音訊來源站（YouTube / SoundCloud 等）與點播者標籤。
  - 隨播放狀態動態改變：播放中顯示藍紫色與 `🎶 正在播放`，暫停中即時切換為橘色與 `⏸️ 已暫停`，播放結束切換為淺灰色與 `⏹️ 播放已結束`。
  - 佇列即時預告：自伺服器獨立 `song_queue` 取出下一首即將播放歌曲名稱與連結，無待播歌曲時顯示「無」。
  - 缺漏中繼資料時提供完整預設 fallback（如作者為「未知」、長度為「🔴 直播中」），確保穩定不拋例外。
- **純函式進度條換算（`build_progress_bar` & `format_time`）**：
  - 換算公式：`ratio = safe_pos / total_len`，指標位置 `index = int(round(ratio * (width - 1)))`，渲染出如 `▬▬▬🔘▬▬▬▬▬▬ 01:23 / 04:05` 的進度指示。
  - 支援超過一小時曲目自動轉換 `h:mm:ss`（例如 `1:02:03`），小於一小時維持 `mm:ss`。
  - 邊界情況防呆：`is_stream=True`、長度為 0、None、負值、或大於 24 小時（極大值）皆安全識別為「🔴 直播中」，不繪製進度條；進度位置超出或小於 0 則自動夾在 100% 或 0%。
- **全域背景迴圈與 API Rate Limit 節流防護**：
  - 單一全域背景迴圈（`@tasks.loop(seconds=PROGRESS_UPDATE_INTERVAL)`，預設 5 秒集中常數可調），逐一處理所有播放中伺服器，不為各伺服器獨立開啟 task。
  - 三重智慧節流（Skip Condition）：
    1. 播放器暫停中（`player.paused`）進度不變，跳過 edit。
    2. 渲染後的進度條字串與上次更新完全相同時跳過 edit。
    3. 語音頻道內無真人使用者（僅剩 Bot）時跳過 edit。
  - 採用 `channel.get_partial_message(message_id).edit()` 直接以 PATCH 更新，省去每次先 GET 的冗餘 HTTP 請求。
  - 捕捉 `discord.NotFound`（訊息被刪）時自動清除記錄並重新發送面板；遭遇 HTTP 429 Rate Limit 時依據 `retry_after` 退避並記錄冷卻截止時間，各伺服器狀態嚴格隔離。

### AI 智慧問答、多模型路由與 LaTeX 卡片排版

- **多供應商免費自動容錯鏈 (`cogs/llm_router.py`)**：整合 Google AI Studio → NVIDIA NIM 雙段式免費閘道與圖文雙模態支援；遇到 429 限速或逾時自動進入短期冷卻並切換下一可用模型與供應商，**已全面移除 AI 專屬貨幣／點數限制與扣款機制**，授權伺服器成員皆可免費使用。
- **獨立拆分 Gemini／NVIDIA 模型選單與影片多模態**：預設採用最新 **`gemini-3.5-flash-lite`**，並新增 **`gemini-4-hydrogen`**（Gemini Hydrogen）以及各世代 Gemini 模型（`3.8 Flash`、`3.7 Flash`、`3.6 Flash`、`3.5 Flash`、`3 Flash Preview`、`3.1 Flash-Lite`、`2.5 Flash`、`Flash Latest`、`Flash-Lite Latest`）各自獨立選項；NVIDIA NIM 提供 **`z-ai/glm-5.3-flash`**（預設圖文備援）、**`minimaxai/minimax-m3.1-flash`**（輸入含影片時的預設模型）與 **`mistralai/mistral-large-4-1t-a52b`**（Mistral Large 4），可於 `/ai` 單次切換或於 `/ai_settings`／網頁控制面板設定預設值。
- **LaTeX 自動格式化與純黑圓角公式卡片**：
  - 行內公式（`$...$`，包含純數值常數如 `$24$` 去除字面 `$` 符號，同時保留真實價格如 `$100`）透過 `cogs/latex_formatter.py` 自動排版為高可讀性 Unicode 上下標與數學符號。
  - 獨立區塊公式（`$$...$$`、`\[...\]`、`\begin{aligned}` 等，支援含換行之多行方程組與分數／根式／矩陣／積分）與 Markdown 表格分別透過 `cogs/latex_renderer.py` 與 `cogs/table_renderer.py`（內建 **STIX Two Math** 出版級數學字型）渲染為純黑圓角高解析 PNG 卡片。
  - 當單則回覆文字較長、元件數較多或公式與表格圖片數量接近 Discord 單則訊息 10 張附件上限時，系統自動切割為多則 **UI Components V2 Container** 分段送出，確保公式卡片不會因單則容器上限回退為純文字；Token 與模型延遲統計固定附於最後一則卡片末端。
- **智慧防誤觸發防護**：自動忽略 Discord 轉發（Forward）訊息，且當成員直接回覆機器人的非 AI 訊息（如自動回覆或限時訊息）時不誤觸發 AI 回覆。
- **智慧工具調用與權限安全防護 (`cogs/ai_tools.py`)**：AI 可依使用者需求即時讀取機器人狀態、伺服器資訊、經濟、音樂／歌單、天氣／公車等資料、呼叫免費多後端即時網路搜尋（`web_search`，預設免金鑰支援網頁／新聞／百科搜尋）、觸發免費雙後端 AI 生圖（`generate_image`，Cloudflare Workers AI 優先 + NVIDIA NIM 自動備援，並內建冷卻防濫用保護與 Components V2 大圖內嵌）或代執行功能與管理指令；導入**意圖與權限雙重動態工具篩選**、**單步工具第二輪自動省略 Schema** 與**受限對話上下文視窗**（輕量工具操作自動精簡歷史與字元長度），有效降低輕量操作 Token 消耗與延遲。所有工具在執行前嚴格檢驗發起者真實 Discord 權限、頻道可見性、身分組階層、點歌鎖與擁有者身分，高風險／不可逆操作（如踢出、封鎖、清訊、刪頻道、轉帳、刪歌單、重載模組等）一律改以「限發起者點擊」的二次確認卡片執行並於確認時重驗權限。
- **Discord 應用程式表情符號支援**：自動載入並快取機器人擁有的應用程式表情符號（Application Emojis），提示詞改採精簡 `:name:` 短碼清單注入以節省 Token，輸出後自動轉為完整 `<:name:id>`／`<a:name:id>` 格式；透過 `/bot_steal` 新增後自動更新快取。

專案也包含 `cogs/web_server.py`（搭配 `cogs/panel_bp.py` 與 `cogs/profile_bp.py`），會在背景啟動 Flask 網頁伺服器（支援官網儀表板、指令文檔 `/docs`、網頁控制面板 `/panel` 與個人公開主頁 `/profile`），提供 Discord OAuth2 登入原頁導回、伺服器設定與個人歌單分頁管理，並提供健康檢查與狀態 API，方便部署於需要存活檢查的雲端平台。

## 專案需求

請先安裝套件（建議 Python 3.11+，相容 Python 3.14）：

```bash
pip install -r requirements.txt
```

`requirements.txt` 內容：

- discord.py (>=2.3.2)
- python-dotenv (>=1.0.0)
- scikit-learn (>=1.3.0)
- Flask
- waitress
- certifi
- aiohttp
- wavelink (>=3.5.0,<4.0.0)
- gTTS
- aiosqlite
- openai (>=1.50.0)
- Pillow
- yt-dlp

`wavelink>=3.5.0,<4.0.0`（對應 Lavalink v4 協定並提供 `Node.fetch_stats()`、多節點搜尋指定與 `on_wavelink_node_closed` / `on_wavelink_node_disconnected` 事件）、`openai`（用於多供應商 AI 相容介面）與 `Pillow`（用於 LaTeX 公式與表格 PNG 卡片渲染）均已包含在 `requirements.txt` 中，執行 `pip install -r requirements.txt` 即可一併安裝。音樂功能採用「**雙第三方公開 Lavalink v4 節點容錯**」（不自架節點）；即使完全未設定節點或僅設定單一節點，其他功能仍可正常啟動，雙節點中任一節點故障時會自動切換至備援節點續播。

網頁儀表板與控制面板改以 production WSGI server `waitress` 啟動（已加入 `requirements.txt`），監聽 `0.0.0.0` 與 `PORT` 環境變數（未設定時預設 `20198`）。

## 環境變數

請在專案根目錄建立 `.env`，或直接將以下變數設定於系統環境：

```env
DISCORD_TOKEN=你的 Discord Bot Token
CWA_API_KEY=中央氣象署 API 金鑰
TDX_CLIENT_ID=交通部 TDX Client ID
TDX_CLIENT_SECRET=交通部 TDX Client Secret
GEMINI_API_KEY=Google AI Studio API 金鑰（AI 模組主要引擎，亦可用 GOOGLE_API_KEY）
NVIDIA_API_KEY=NVIDIA NIM API 金鑰（AI 模組備援 #1，亦可用 NVIDIA_NIM_API_KEY，選填）
REURL_API_KEY=Reurl.cc 短網址 API 金鑰（/shorten、/reurl 用，選填）
DISCORD_OWNER_ID=你的 Discord 使用者 ID（亦可用 OWNER_ID）
DISCORD_OWNER_GUILD_ID=機器人擁有者後台伺服器 ID（/economy_admin 與開發認證用，亦可用 OWNER_GUILD_ID，選填）
DISCORD_CLIENT_ID=網頁控制面板 OAuth2 Client ID（選填）
DISCORD_CLIENT_SECRET=網頁控制面板 OAuth2 Client Secret（選填）
DISCORD_REDIRECT_URI=網頁控制面板 OAuth2 回呼網址（選填）
FLASK_SECRET_KEY=Flask Session 加密金鑰（選填）
LAVALINK_NODE1_URI=第一組公開 Lavalink v4 節點網址
LAVALINK_NODE1_PASSWORD=第一組節點密碼
LAVALINK_NODE1_IDENTIFIER=node1
LAVALINK_NODE2_URI=第二組公開 Lavalink v4 節點網址（選填，建議設定以啟用雙節點容錯）
LAVALINK_NODE2_PASSWORD=第二組節點密碼（選填）
LAVALINK_NODE2_IDENTIFIER=node2
# 向下相容舊參數（僅在未設定 LAVALINK_NODE1_URI 時生效）
# LAVALINK_URI=舊版單節點網址
# LAVALINK_PASSWORD=舊版單節點密碼
EMPTY_VOICE_CHANNEL_TIMEOUT=語音頻道空掉多久後自動離開（秒，選填，預設 60）
LAVALINK_CONNECT_TIMEOUT=連線 Lavalink 節點的逾時秒數（選填，預設 15）
LAVALINK_SEARCH_TIMEOUT=單次搜尋／解析曲目逾時秒數（選填，預設 15）
NODE_HEALTH_CHECK_INTERVAL=定期健康檢查節點連線狀態的間隔秒數（選填，預設 30，最低 30 秒）
LAVALINK_RECONNECT_COOLDOWN=節點未在連線池時自動重連的冷卻秒數（選填，預設 60）
```

`GEMINI_API_KEY`（或 `GOOGLE_API_KEY`）與 `NVIDIA_API_KEY` 用於 `/ai` 多供應商免費問答閘道；`REURL_API_KEY` 用於 `/shorten`、`/reurl` 短網址功能；`DISCORD_CLIENT_ID`、`DISCORD_CLIENT_SECRET`、`DISCORD_REDIRECT_URI` 與 `FLASK_SECRET_KEY` 用於網頁控制面板與個人主頁 Discord OAuth2 登入驗證。
`TDX_CLIENT_ID` 與 `TDX_CLIENT_SECRET` 用於 `/bus` 主資料源（交通部 TDX）；若未設定或 TDX 暫時異常時，六都（雙北、桃園、臺中、臺南、高雄）將自動切換地方政府官方公車動態備援，其他縣市則提供對應官方公車動態網直達導流。`DISCORD_OWNER_ID` 為選填，用來接收機器人錯誤通知與 AI 後備失敗通報（同時用於 `/node_kill`、`/node_revive` 權限檢查）。若未設定，錯誤通知會略過。
也可以使用 `OWNER_ID` 作為 `DISCORD_OWNER_ID` 的替代名稱。`LAVALINK_NODE1_*` 與 `LAVALINK_NODE2_*` 用於設定雙公開 Lavalink v4 節點（若未設定 `LAVALINK_NODE1_URI` 會自動向下相容讀取 `LAVALINK_URI` / `LAVALINK_PASSWORD`）；只設定單一節點時會於後台 log 警告並降級為單節點模式，完全未設定時僅警告並略過節點連線，不影響其他功能啟動。
`EMPTY_VOICE_CHANNEL_TIMEOUT` 為選填，設定語音頻道裡沒有真人成員（只剩機器人自己）超過幾秒後自動離開並清空佇列；未設定時預設為 60 秒。
`LAVALINK_CONNECT_TIMEOUT` 與 `LAVALINK_SEARCH_TIMEOUT` 為選填，分別設定連線與單次搜尋逾時（預設皆為 15 秒）。
`NODE_HEALTH_CHECK_INTERVAL` 為選填，設定定期健康檢查 Lavalink 節點連線狀態與更新負載的間隔秒數（低資源限制最低 30 秒，預設 30 秒）；節點離線時只 DM 通知一次，恢復連線後重置。
`LAVALINK_RECONNECT_COOLDOWN` 為選填，設定單一節點不在連線池時健康檢查自動重連的冷卻秒數；未設定時預設為 60 秒。
Lavalink 連線失敗時，機器人會先對節點 `/version` 做一次快速探測，把 wavelink 刻意吞掉的真實原因（例如誤用 `https://` 但節點只講明文 HTTP、密碼錯誤、節點離線）翻譯成可行動的中文訊息再 DM 給 `DISCORD_OWNER_ID`，訊息不含密碼；同一輪故障只通知一次，連線恢復後才會在下次故障重新通知。

若要啟用音樂功能，請確保已安裝 `wavelink>=3.5.0,<4.0.0`，並在 `.env` 或託管平台設定兩個第三方公開 Lavalink v4 節點的 `LAVALINK_NODE1_*` 與 `LAVALINK_NODE2_*` 環境變數（切勿將公開節點主機或密碼寫入版本庫）。

## 啟動方式

```bash
python main.py
```

啟動後，機器人會先啟動 `cogs/web_server.py` 中的 Flask 背景伺服器，再檢查必要環境變數，最後以 `bot.run(TOKEN)` 連線 Discord。

## 機器人指令說明

- `/ping`：回傳機器人目前延遲
- `/choice options:<文字>`：輸入用空格分隔的選項，機器人會隨機選一個
- `/quotes`：展示名言 / 笑話選擇按鈕
- `/steal emoji:<表情符號字串或引用>`：從 Discord 的表情符號 CDN 直接下載，並建立為本伺服器自訂表情；支援多個 emoji 一次處理，超過 256 KB 會回覆友善提示，不會直接顯示原始錯誤代碼
- `/bot_steal emoji:<表情符號字串或引用>`：後台專屬（`owner_guild_only` 且限機器人擁有者）指令，解析與下載流程與 `/steal` 相同，但會透過機器人應用程式介面將表情符號直接新增至機器人的表情符號庫（自動避免與既有機器人表情符號名稱重複）
- `/weather city:<縣市名稱或英文>`：查詢天氣，支援如 `臺北`、`Taichung`、`Matsu` 等對照
- `/bus`：先選擇縣市，再輸入公車號碼，從去重站牌選單選擇站牌後一次顯示雙向（以「往XXX方向」標示）即時到站資訊與實際資料來源；全程於原 ephemeral 訊息就地編輯更新，支援 TDX 異常／空資料時自動切換六都官方備援與全臺 22 縣市官方查詢按鈕導流，不重複洗版
- `/server_info`：顯示所在伺服器的詳細資訊
- `/welcome_active`：開啟歡迎設定互動面板。透過下拉選單設定歡迎頻道（必填）、規則頻道（選填）、身份組領取頻道（選填）以及新成員自動給予的身份組（選填，加入時自動指派）。需要「管理伺服器」權限。
- `/welcome_inactive`：停用本伺服器的歡迎訊息功能。需要「管理伺服器」權限。
- `/reaction_roles_create message:<文字> pairs:<表符 身份組 表符 身份組 …> [channel:<頻道>] [strict:<開/關>]`：發送表符身份組訊息（表符＋身份組一對一、以空白分隔，最多 20 組），未指定頻道時自動使用 `/welcome_active` 設定的身份組領取頻道；發送後機器人會自動按下所有表符，成員按下表符獲得身份組、取消表符則收回。每個伺服器可同時保留多則領取訊息（上限 10 則）。`strict` 預設開啟，會自動移除亂按的其他表符（需機器人在該頻道有「管理訊息」權限）。需要「管理伺服器」權限。
- `/reaction_roles_edit`：編輯已發送的表符身份組訊息。從選單選擇要編輯的訊息（選項顯示該訊息的表符配對摘要）後：
  - **編輯表符配對**：進入視覺化配對編輯器，提供**原生身分組選單**（支援搜尋名稱與點選，免複製身分組 ID）與「**👆 到訊息按表符**」（點擊後直接在原訊息按一下表情即可自動捕捉，免複製表情 ID），並可針對單組配對更換身分組、更換表符或單獨刪除，暫存確認後按「💾 儲存並套用」批次寫入訊息；亦保留「📝 純文字批次編輯」供進階批次輸入使用。
  - **編輯訊息文字**：開啟輸入框修改文字內容（自動將 `<@&ID>` 與 `<:emoji:ID>` 轉為人類可讀的 `@身分組名稱` 與 `:表符名稱:`，支援直接輸入身分組名稱與表情，送出後自動轉換為標籤，免複製任何數字 ID）。
  - **✨ 依配對同步文字**：一鍵將目前設定的表符配對自動排版更新至頻道訊息內文，完全免手動排版輸入。
  - **🛡️ 僅限有效表符**：一鍵切換開／關。
  修改配對時會同步調整訊息上的反應：移除不再使用的舊表符連同成員的反應（需「管理訊息」權限）、按上新的表符（仍在使用的表符保留，成員不用重按）。所有操作都在同一則訊息上就地進行（連續編輯不會洗版）；連續 120 秒沒操作按鈕會自動失效。需要「管理伺服器」權限。
- `/music_join`：機器人加入你目前所在的語音頻道；需要已安裝 `wavelink` 並設定 Lavalink。
- `/music_leave`：機器人離開目前所在的語音頻道，並清空該伺服器的播放佇列。
- `/music_play [query:<關鍵字或網址>] [playlist:<歌單名稱或6碼分享碼>] [shuffle:<True/False>]`：搜尋並播放音樂、點播個人歌單、官方歌單、伺服器公開歌單或輸入他人 6 碼跨服分享碼點播；若機器人尚未加入語音頻道會自動加入。若目前已經有歌曲在播放（或暫停中），新點的歌會依序排入佇列（FIFO），而不是直接取代；支援開啟 `shuffle` 隨機播放模式（打亂佇列順序，不影響當前播放曲目）。
- `/music_play_next query:<關鍵字或網址>`：插播。跟 `/music_play` 一樣會搜尋歌曲，但會插入佇列最前面，目前這首播完後會優先播放插播的歌曲。
- `/music_queue`：顯示目前伺服器正在播放的歌曲，以及接下來排隊中的清單（最多列出前 10 首；支援觸發控制面板自動置底）。
- `/music_queue_clear`：清空目前伺服器的播放佇列，正在播放中的歌曲不受影響。
- `/music_pause`：暫停目前播放的歌曲。受「點歌者操作鎖」保護（規則見上方簡介）。
- `/music_resume`：繼續播放被暫停的歌曲。受「點歌者操作鎖」保護。
- `/music_skip`：跳過目前歌曲並播放佇列中的下一首。受「點歌者操作鎖」保護。
- `/music_loop [mode:<off/single/queue>]`：切換循環模式（關閉 → 單曲 → 佇列，可直接指定模式或留空循序切換）。
- `/music_seek time:<90 | 1:30 | +10 | -15>`：跳轉到指定時間（秒數、`mm:ss`、`hh:mm:ss`，或以 `+`／`-` 開頭的相對秒數）。受「點歌者操作鎖」保護。
- `/music_stop`：停止播放並清空佇列（會發起全員投票）。受「點歌者操作鎖」保護。
- `/music_set_channel [channel]`：設定點歌頻道，音樂指令只在該頻道回應；不帶參數則取消限制。需「管理伺服器」權限。
- `/music_node_status`：全域查看目前所有已設定與連線中 Lavalink 節點的詳細狀態（連線狀態、本機／總玩家數、延遲 ms、CPU／記憶體負載與 Session ID，離線節點亦會顯示）；當機器人在語音頻道內時，同步顯示目前語音房連接的節點並附帶「🔄 切換節點」按鈕（音樂控制面板亦有快捷切換按鈕）；僅使用者可見。
- `/node_kill node:<identifier>`：後台專屬（`owner_guild_only` 且限 `OWNER_ID`），呼叫節點斷線以模擬故障並立即觸發／記錄故障轉移結果。
- `/node_revive node:<identifier>`：後台專屬（`owner_guild_only` 且限 `OWNER_ID`），重新連線指定的 Lavalink 節點。
- `/music_playlist [member:<成員>]`：查看自己或指定成員的個人音樂歌單曲目（分頁檢視，每頁 10 首，附前往控制面板按鈕）。
- `/music_playlist_create name:<歌單名稱> [is_public:<公開/私人>]`：建立個人專屬音樂歌單（每位使用者上限 1 個歌單，最多 500 首歌曲；自動配發獨一無二的 6 碼跨服分享碼）。
- `/music_playlist_add query:<關鍵字或網址>`：搜尋歌曲並新增至個人歌單（上限 500 首；自動攔截直播串流，內建 URL 去重判定，重複歌曲自動忽略並提示）。
- `/music_playlist_edit [name] [is_public] [move_from] [move_to] [delete_index] [regenerate_share_code]`：編輯個人歌單（修改歌單名稱、切換公開/私人狀態、以序號調整播放順序、刪除指定曲目，或重新產生 6 碼分享碼）。
- `/music_playlist_remove`：刪除個人專屬音樂歌單（彈出確認訊息與防呆按鈕）。
- `/music_playlist_sync`：一鍵將當前伺服器語音播放佇列中的所有曲目同步批次加入至個人歌單中。
- `/auto_reply_add keyword:<關鍵字> reply:<回覆內容> [name:<規則名稱>] [channel:<頻道>]`：新增自動回覆規則。成員訊息「包含」關鍵字（不分大小寫、忽略多餘空白）時，機器人會引用該訊息自動回覆；未指定 `channel` 時整個伺服器生效；未指定 `name` 時以關鍵字作為規則名稱。每個伺服器上限 10 條。需要「管理伺服器」權限。
- `/auto_reply_edit`：編輯自動回覆規則。送出後自動抓取目前所有規則的**規則名稱**製成下拉選單供選取（舊規則退回顯示偵測關鍵字）；選取後有四顆按鈕：「編輯關鍵字」、「編輯回覆內容」、「⏸️ 暫停規則」（暫停後變成「▶️ 恢復規則」）、「取消」。兩個編輯視窗都是每頁 5 個輸入框（Discord 上限），預先帶入現有內容，**留空＝刪除該項**；存檔結果會**直接更新同一則訊息**（不會一直開新訊息洗版），並附「編輯第 6-10 個」按鈕（編完第二頁則是「回到第 1-5 個」），隨時都能跨頁繼續編輯。回覆超過一則時自動切換成**隨機回覆模式**（每次觸發從所有回覆中隨機挑選一則）。需要「管理伺服器」權限。
- `/auto_reply_list`：快速檢視目前的自動回覆規則。**一頁一條規則**（用「◀️ 上一頁／下一頁 ▶️」兩顆按鈕翻頁），完整顯示規則名稱、狀態、全部關鍵字、回覆內容與生效範圍；單則回覆超過 300 字時會截斷，內容真的塞不下時會標示省略並提示用 `/auto_reply_edit` 查看完整內容。沒有任何規則時會提示先用 `/auto_reply_add` 新增。需要「管理伺服器」權限。
- `/auto_reply_remove`：刪除自動回覆規則。送出後自動抓取目前**已生效**的偵測關鍵字製成下拉選單供選取，選取後先顯示確認訊息（附「確認刪除／取消」按鈕，只有執行指令的人能按）。需要「管理伺服器」權限。
- `/tts text:<文字> [file_name:<檔案名稱>] [language:<語言代碼>]`：將輸入的文字透過 Google 文字轉語音 (gTTS) 轉換成語音，並儲存為 MP3 檔案上傳發送。未輸入語言代碼時預設為英文（`en`），未輸入檔案名稱時預設使用文字前 10 個字命名。
- `/economy_daily`：每日簽到領取金幣獎勵（固定於每日 **00:00 (UTC+8)** 刷新），包含隨機基礎獎勵與連續簽到每日額外加成（首次使用簽到指令的用戶會額外獲得 **200** 初始資金）；若前一日未簽到則重置連簽天數，已簽到時會顯示距離明日 00:00 刷新的 Discord 動態倒數提示。
- `/economy_hourly`：每小時簽到領取零用錢（固定於每小時**整點 XX:00** 刷新，首次使用簽到指令時亦會一併發放 **200** 初始資金），已領取時會顯示距離下個整點刷新的動態倒數時間。
- `/economy_balance [member:<成員>]`：查詢自己或指定成員的目前全域金幣餘額與富豪排名（若查詢對象為機器人擁有者則顯示「機器人擁有者不參與排行」）。
- `/economy_leaderboard`：查看全域金幣富豪排行榜前 10 名（自動排除機器人擁有者 `owner_id`），並於底部顯示執行者自己的目前名次與餘額。
- `/economy_pay recipient:<成員> amount:<金額>`：將自己的金幣轉帳給其他成員（不可轉給自己或機器人），系統會自動依後台設定比例扣除手續費並檢查單筆最低轉帳金額。
- `/economy_slots`：開啟皇家拉霸機互動投注面板（無需預填參數），可自由調整賭注（最低、減半、加倍、自訂金額或 **🔥 All In**；自訂賭注輸入框會提示最低及最高金額，輸入高於自身餘額時自動修正為所有餘額，當賭注等於自身所有餘額或點擊 All In 時會先於原訊息切換為確認按鈕防誤觸），點擊啟動後以動態編輯訊息方式逐輪揭曉三個轉輪圖案（`🍒`、`🍋`、`🍇`、`🔔`、`💎`、`7️⃣`），依頭獎、三連線或雙連線派彩；結算後「🔄 再轉一次」按鈕會自動同步最新可用下注金額（若餘額不足則自動停用）。
- `/economy_gamble`：開啟擲硬幣與骰子互動投注面板（無需預填參數），支援快速調整賭注、自訂金額（提示上下限、超額自動改為自身餘額）與 **🔥 All In**（含原訊息二次確認按鈕），點選硬幣正反面或骰子大小（4~6 / 1~3）、單雙數即可觀看動態開獎動畫並揭曉結果。
- `/economy_blackjack`：開啟 21 點撲克牌互動投注面板（無需預填參數），支援調整賭注、自訂金額（提示上下限、超額自動改為自身餘額）與 **🔥 All In**（含原訊息二次確認按鈕）；開局後提供「🃏 抽牌 (Hit)」、「🛑 停牌 (Stand)」、「💰 雙倍下注 (Double)」按鈕，支援 A 自動 1/11 點計算與天生 Blackjack 高倍率派彩，結算後可一鍵「🃏 再玩一局」（自動同步最新可用下注金額，餘額不足時自動停用）。
- `/economy_scratch`：花費金幣購買一張 3×3 九宮格互動刮刮樂，可逐格點擊刮開或按「✨ 全部刮開」，湊滿 3 個相同圖案即可贏得頭獎（💎×3）、貳獎（🌟×3）、參獎（🍀×3）或回本獎（🍒×3），刮完後可一鍵「🎫 再買一張」。
- `/economy_admin`：後台專屬（`owner_guild_only` 且限機器人擁有者）互動式參數控制面板。可透過下拉選單與彈出視窗即時修改每日/每小時簽到獎勵與連簽加成上限、小遊戲賭注上下限、各項遊戲賠率、刮刮樂票價、貨幣名稱/圖示/轉帳手續費，以及直接發放、扣除或設定指定使用者的金幣餘額，所有設定皆持久化儲存於 SQLite（`bot_database.db`）。
- `/temp_message duration:<時效> [text:<文字>] [image:<圖片>]`：發送限時訊息。時效提供 `1min`、`30min`、`1hr`、`6hr`、`12hr`、`24hr` 六種選項（有效時間從使用指令當下開始計算），文字與圖片至少需提供一項；機器人會代為傳送訊息，並於訊息底部加上 `-# 由 {username} 傳送 • <t:...:R> 自動刪除` 的動態剩餘時間標註，到期後自動刪除（排程持久化儲存於 SQLite `bot_database.db`，重啟後仍會準時刪除）。
- **右鍵訊息選單「限時訊息」**：對自己傳送的訊息按右鍵 →「應用程式」→「限時訊息」，機器人會傳送私密訊息（Ephemeral）讓使用者透過下拉選單選擇有效時間（`1min`、`30min`、`1hr`、`6hr`、`12hr`、`24hr`，有效時間自點擊指令當下起算）；選取後機器人會刪除原訊息並代為重發（保留原文字與圖片附件，底部附上 `-# 由 {username} 傳送` 與動態剩餘時間），到期後自動刪除。

- `/shorten url:<網址> [utm_source] [utm_medium] [utm_campaign] [ephemeral]`（或 `/reurl`）：透過 Reurl.cc 縮短網址，未輸入協定時自動補上 `https://`，可選填 UTM 追蹤參數與公開／私密回覆，底部顯示今日配額；亦支援對訊息按右鍵「應用程式」→「縮短訊息中的網址」。
- `/ai prompt:<提問內容> [image:<圖片>] [video:<影片>] [provider:<模型或供應商>] [system_prompt:<人設指令>] [use_container:<True/False>]`：向免費多供應商 AI 閘道發問，支援文字、PNG/JPG/WebP/GIF 圖片與 MP4/MOV/WebM/MKV/AVI 影片多模態（含影片時預設路由至 NVIDIA NIM `minimaxai/minimax-m3.1-flash`）；預設使用最新 `gemini-3.5-flash-lite`，選單列出 `gemini-4-hydrogen`（Gemini Hydrogen）、`z-ai/glm-5.3-flash`、`minimaxai/minimax-m3.1-flash`、`mistralai/mistral-large-4-1t-a52b` 等各級模型，發生 429 或逾時自動容錯切換且無任何 AI 貨幣扣款限制；支援 `@機器人` 提及、直接回覆 AI 訊息與專屬頻道自然對話（自動過濾轉發訊息與回覆非 AI 訊息，回覆格式依伺服器設定決定，`/ai` 可用 `use_container` 臨時覆蓋是否使用 Container 卡片或純文字），並內建行內 LaTeX Unicode 排版（含純數值 `$24$`）、區塊公式與 Markdown 表格純黑圓角 PNG 卡片渲染及多 Container 自動切割。
- `/ai_reset`（或 `/reset`）：清除當前頻道的 AI 對話記憶。
- `/ai_provider`（或 `/provider`）：檢視目前各 AI 供應商連線狀態、預設模型與冷卻資訊。
- `/ai_persona [instruction:<人設指令>] [clear:<True/False>]`（或 `/persona`）：查看或自訂當前頻道的 AI 人設指令。
- `/ai_config`：檢視本伺服器目前的 AI 設定（預設引擎、限定頻道、回覆格式、創意度、最大長度與啟用狀態）。
- `/ai_settings [model] [instruction] [channel] [clear_channel] [temperature] [max_tokens] [enabled] [use_container]`：由管理員調整本伺服器 AI 預設模型、人設指令、專屬頻道、是否預設使用 Container 卡片與開關（亦可透過 `/panel` 網頁控制面板調整，需「管理伺服器」權限）。
- `/幹話`（或 `/ganhua`）：無須參數直接隨機生成一句道地台灣幹話發佈到頻道；亦支援對任意訊息按右鍵「應用程式」→「用幹話回覆」，或**回覆該訊息輸入 `/幹話`／`/ganhua`**（本地無匹配時自動透過 `gemini-3.5-flash-lite`／`z-ai/glm-5.3-flash` 生成幹話與關鍵字並寫入 `memes_data.json`，機器人僅輸出幹話內容）。
- **伺服器管理指令（`/manage_*` 系列，嚴格檢查權限、頻道覆寫與身分組階層，高風險操作附二次確認）**：
  - `/manage_kick member:<成員> [reason]`：踢出成員。需「踢出成員」權限。
  - `/manage_ban user:<使用者> [reason] [delete_message_days:0~7]`：封鎖成員或指定 ID 使用者並可刪除近期訊息。需「封鎖成員」權限。
  - `/manage_unban user:<ID或名稱> [reason]`：解除封鎖（支援自動完成搜尋）。需「封鎖成員」權限。
  - `/manage_timeout member:<成員> duration:<時長> [reason]`：禁言成員（5 秒～28 天，支援 `10m`、`1h`、`1d`）。需「禁言成員」權限。
  - `/manage_untimeout member:<成員> [reason]`：解除成員禁言。需「禁言成員」權限。
  - `/manage_warn member:<成員> reason:<原因>`：給予成員警告並記錄於資料庫。需「禁言成員」權限。
  - `/manage_warnings member:<成員> [action] [warning_id]`：查看、刪除單筆或清空警告紀錄。需「禁言成員」權限。
  - `/manage_purge amount:<1~100> [member] [contains] [bots_only] [ignore_pinned]`：依條件批次清理當前頻道訊息（超過 25 則需確認）。需「管理訊息」權限。
  - `/manage_slowmode seconds:<0~21600> [channel] [reason]`：設定或關閉慢速模式。需「管理頻道」權限。
  - `/manage_lock [channel] [reason]` / `/manage_unlock [channel] [reason]`：鎖定或解鎖頻道／討論串發言。需「管理頻道」權限。
  - `/manage_channel_create name:<名稱> [channel_type] [category] [topic] [nsfw]`：建立文字、語音、分類、公告、論壇或舞台頻道。需「管理頻道」權限。
  - `/manage_channel_edit [channel] [name] [topic] [clear_topic] [nsfw] [category] [clear_category]`：編輯頻道名稱、主題、NSFW 與分類。需「管理頻道」權限。
  - `/manage_channel_delete channel:<頻道> [reason]`：永久刪除頻道。需「管理頻道」權限。
  - `/manage_announce [channel] [title] [content] [color] [mention_role] [edit_message_id]`：發布或編輯 Embed 公告；標題與內容留空時開啟多行視窗。需「管理訊息」權限。
  - `/manage_pin action:<固定/取消固定> message_id:<ID或連結> [channel]`：固定或取消固定訊息。需「管理訊息」權限。
  - `/manage_role action:<指派/移除> member:<成員> role:<身分組> [reason]`：指派或移除身分組。需「管理身分組」權限。
  - `/manage_nick member:<成員> [nickname] [reason]`：修改或重設成員暱稱。需「管理暱稱」權限。
  - `/manage_voice action:<動作> member:<成員> [target_channel] [reason]`：語音斷線、移動、靜音或拒聽管理。需對應語音管理權限。
  - `/manage_member_info member:<成員>`：私密查看成員身分組、權限、狀態與警告數。需「禁言成員」權限。
  - `/manage_msg_history [action] [channel] [admin_only]`：設定、查看或停用訊息編輯與刪除紀錄頻道（留空自動建立）；發送 Embed 記錄編輯原／新內容對照、刪除內容及發送與操作者，紀錄頻道預設僅管理員可見（可由管理員手動修改頻道設定開放）。需「管理員」權限。
  - **Web 控制面板整合（伺服器管理分頁）**：擁有「管理伺服器」權限之管理員可於 Web 控制面板設定、自動建立或停用訊息紀錄頻道，並線上篩選、搜尋、新增、刪除與清空成員警告紀錄。

## 表符身份組功能說明

`/reaction_roles_create` 用來發送「按表符領身份組」的訊息：機器人送出訊息後會自己先把所有指定的表符按一輪，成員按下表符即可獲得對應身份組，取消表符則自動收回；每個伺服器可同時保留多則領取訊息（上限 10 則，達上限時會提示先刪除舊訊息），設定儲存於 SQLite 資料庫（`bot_database.db`），重啟後不會遺失（若初次從舊版升級，既有的 `reaction_roles.json` 會自動遷移匯入）。

`/reaction_roles_edit` 用來修改已發送的領取訊息：執行指令後從下拉選單選擇要編輯的訊息，可按「編輯訊息文字」修改內文、按「🛡️ 僅限有效表符」一鍵切換開／關，或按「**編輯表符配對**」進入全新的視覺化配對編輯器。配對編輯器大幅簡化操作流程：

- **免複製身分組 ID**：直接使用 Discord 原生身分組選單搜尋與挑選身分組，點選即用。
- **免複製表情符號 ID**：點選「**👆 到訊息按表符**」後，直接前往原訊息點一下想綁定的表情反應，機器人會自動捕捉並移除暫存反應；亦可透過「➕ 輸入表符」彈出視窗直接貼上或輸入表情。
- **靈活單組管理**：在配對清單選單中點選特定項目，即可單獨更換身分組、更換表情或刪除該組配對。
- **暫存預覽與儲存**：所有更動在暫存清單中即時預覽，確認無誤後點擊「**💾 儲存並套用**」才一次性同步至 Discord 原訊息與設定檔，避免頻繁呼叫 Discord API 觸發限速。
- **文字相容**：依然保留「📝 純文字批次編輯」彈出視窗，方便一次貼上多組配對。

結果會就地更新在同一則訊息上（連續編輯不會洗版），連續 120 秒沒操作按鈕會自動失效，再執行一次指令即可。修改配對時會同步調整訊息上的反應：不再使用的舊表符連同成員的反應一併清除（需要「管理訊息」權限），仍在使用的表符保留原樣，成員不需要重新按一次；儲存失敗時會回滾設定與表符反應。

**防止亂按（僅限有效表符）**：`strict` 預設為開啟。成員在領取訊息上按了**不對應任何身份組**的表符時，機器人會自動移除該反應，只留下能換到身份組的表符。機器人替別人移除反應需要該頻道的「管理訊息」權限；發送時若權限不足會直接列出缺少的權限並中止。權限不足、訊息已被刪除等情況只會在主控台留下紀錄、不影響其他功能。若希望保留其他反應（例如當成留言板），發送時把 `strict` 關掉即可。舊的領取訊息（設定檔裡沒有 `strict` 欄位）一律視為開啟。

**反應限速**：成員對「同一個表符」的發放／收回動作最快每 5 秒生效一次；冷卻期間內重複按／取消同一個表符會被靜默忽略（不同表符、不同成員互不影響），避免高頻點擊洗身份組。移除無效表符也套用同一套冷卻，連續狂按同一個無效表符只會移除一次。冷卻狀態儲存於 SQLite 資料庫（`bot_database.db`），重啟後仍有效。

`pairs` 參數的拆分規則：

- 以**空白分隔**的自動拆分：`pairs` 會先依空白切成 token，依序「表符 → 身份組 → 表符 → 身份組…」兩兩一組解析，例如：`🎉 @帥 🎮 @打電動`。
- 表符支援 Unicode 表符與自訂表符代碼（`<:name:id>`、`<a:name:id>`，需真實的 13～20 位 ID）；純文字（如英文單字）不會被誤判成表符，中文身份組名稱可以安全使用。
- 身份組支援三種寫法：@提及（`<@&id>`）、純數字 ID、身份組名稱（不分大小寫）。因為名稱本身不能含空白，**含空白的名稱請改用 @提及或 ID**。
- 同一個表符只能對應一個身份組；單一訊息最多 20 組（Discord 反應數上限）。
- 解析失敗時會停在第一個無法解析的位置並回覆中文錯誤訊息（指出第 N 組與原因：無法辨識的表符、表符重複、缺少身份組、找不到身份組、超過上限），先前已成功解析的配對仍會保留在錯誤訊息外的檢查流程中；任何錯誤存在時都不會發送訊息。

## 自動回覆功能說明

`/auto_reply_add` 用來新增「關鍵字自動回覆」規則，四個要素：

- **規則名稱**：選填；之後 `/auto_reply_edit`、`/auto_reply_remove` 的下拉選單以此辨識規則（最多 40 字，不填時以關鍵字作為名稱）。
- **偵測的關鍵字**：成員訊息內容「包含」此關鍵字即觸發（不分大小寫、比對前會壓縮連續空白），最多 60 字。一條規則可以有多個關鍵字（上限 10 個），**命中任一個即會觸發**，之後可用 `/auto_reply_edit` 在輸入框中自行增修。
- **機器人回覆內容**：觸發後機器人會引用觸發訊息並回覆這段文字（一律不 @ 任何人），最多 1500 字。
- **生效範圍**：可指定單一文字頻道，或整個伺服器（不填 `channel` 時）。

每個伺服器最多同時保留 **10 條**規則（達上限時會提示先刪除舊規則）；一則訊息最多只會觸發第一條命中的規則；同一個成員對同一條規則 3 秒內重複觸發不會重複回覆（防洗版）。設定儲存於 SQLite 資料庫（`bot_database.db`），重啟後不會遺失（若初次從舊版升級，既有的 `auto_reply.json` 會自動遷移匯入）。

**隨機回覆模式**：一條規則可以有多則回覆內容（上限 10 則）；當規則有超過一則回覆時，每次觸發會從所有回覆中**隨機挑選一則**回覆。

`/auto_reply_edit` 用來編輯現有規則：送出後機器人會自動抓取目前所有規則的**規則名稱**製成下拉選單（舊規則退回顯示偵測關鍵字）；選取規則後會顯示規則詳情與四顆按鈕——「編輯關鍵字」、「編輯回覆內容」、「⏸️ 暫停規則」、「取消」：

- **編輯關鍵字**／**編輯回覆內容**：彈出視窗，每個輸入框對應清單中的一項並預先帶入現有內容，**留空＝刪除該項**、往空格補字＝新增一項，整份清單一次儲存（沿用空白壓縮、60／1500 字與 10 項的上限檢查，重複關鍵字會自動略過）。
- **分頁**：Discord 每個彈出視窗最多只能放 5 個輸入框，所以清單的第 1–5 項在第一頁、第 6–10 項在第二頁；存檔訊息上一定會附「編輯第 6-10 個」按鈕（不管目前有幾項，所以清單只有 5 項時也還能繼續加第 6 項），第二頁存檔後則附「回到第 1-5 個」按鈕。**沒有編到的其他頁不會被動到**（編第 6–10 項時第 1–5 項也會原樣保留，順序不變）。
- **全空會追問**：若關鍵字或回覆內容**每一格都留空**，機器人不會直接存成空清單，而是跳出「是否要刪除整條規則？」的確認訊息（附「🗑️ 確認刪除／取消」，按取消則規則完全不動）。
- **⏸️ 暫停規則**：按下即暫停這條規則，**不會刪掉任何設定**（關鍵字、回覆內容、生效範圍都保留），只是讓它暫時不再回覆；暫停後按鈕會變成「▶️ 恢復規則」，再按一次就恢復，主訊息的規則詳情也會同步更新狀態。
- **同一則訊息編輯到底**：整個流程（選規則 → 編關鍵字 → 編回覆 → 暫停）都留在 `/auto_reply_edit` 那一則訊息上，每次存檔都是**就地改寫原訊息**並把按鈕換成可繼續編輯的那組，連續編輯不會在頻道洗出一整串訊息；只有原訊息已經不能再編輯時（例如超過 15 分鐘的臨時訊息）才會另外補一則。
- 回覆刪到只剩一則時，會自動回到固定回覆模式（不再隨機挑選）。

編輯操作只有執行指令的人能按，按鈕可連續使用（例如先改關鍵字再改回覆），**每次按下都會重新計時，連續 120 秒沒有操作才自動失效**（按鈕變灰）；儲存失敗時會回滾變更並回報開發者。

`/auto_reply_list` 用來快速檢視目前的設定：**一頁一條規則**，用「◀️ 上一頁／下一頁 ▶️」翻頁，每頁完整顯示該條規則的規則名稱、狀態、全部關鍵字、回覆內容與生效範圍。因為不用把所有規則塞進同一則訊息，單則回覆可以顯示到 300 字；真的超出 embed 字數上限時會截斷並標示省略。

被暫停的規則不會被 `on_message` 偵測，但其他規則不受影響，一則訊息仍最多只觸發第一條命中的**啟用中**規則。

`/auto_reply_remove` 送出後，機器人會自動抓取目前**已生效**的規則製成下拉選單供管理員選取；選取後會先發送確認訊息（顯示該規則的名稱、關鍵字、回覆內容與生效範圍），附「🗑️ 確認刪除／取消」兩顆按鈕，按確認才會真的刪除；只有執行指令的人能操作這些按鈕。

## 歡迎訊息功能說明

啟用後，每當有新成員加入伺服器，機器人會在指定的歡迎頻道發送一則嵌入訊息，包含：

- 新成員的大頭貼與 @ 標註
- 加入時間與目前成員人數
- 若有設定規則頻道，附上引導連結
- 若有設定身份組頻道，附上引導連結

歡迎設定會儲存於 SQLite 資料庫（`bot_database.db`），重啟機器人後不會遺失（若初次從舊版升級，既有的 `welcome_settings.json` 會自動遷移匯入）。

> **注意**：使用歡迎訊息功能前，請至 [Discord Developer Portal](https://discord.com/developers/applications) → **Bot** → **Privileged Gateway Intents** 開啟 **Server Members Intent**，否則 `on_member_join` 事件不會觸發。

機器人也會啟用 `Message Content Intent` 與語音狀態 intents，以支援目前的指令與 `/music_join`、`/music_leave`、`/music_play` 語音功能；請在 Discord Developer Portal 的 Bot 設定中依需求開啟對應權限。

## 特別說明

- `/weather` 會呼叫中央氣象署公開資料 API，全程啟用 TLS 憑證驗證（沿用 `cogs/tls.py` 的共用 SSL context，相容舊式政府 CA 憑證鏈）；若憑證驗證失敗會直接回報連線異常，不會關閉驗證重試。
- `/bus` 優先呼叫交通部 TDX API（單次逾時 5 秒），並具備**異質公車備援機制**：當 TDX 憑證未設定、發生異常（啟動 2 分鐘熔斷冷卻）或回傳空資料時，六都自動切換至地方政府官方公車動態來源，站序亦支援 24 小時 Stale-While-Error 記憶體容錯；若地方端點亦無法取得或為非六都縣市，則就地顯示對應官方公車動態網站直達按鈕。所有公車查詢訊息皆為僅使用者可見，避免干擾頻道版面。
- `/bus` 若輸入不存在的公車號碼，會提示找不到站牌或到站資料；備援切換成功或正常降級導流不會重複私訊打擾擁有者，僅於未預期程式例外時自動嘗試 DM 通知 `DISCORD_OWNER_ID`。
- `/music_join`、`/music_leave`、`/music_play`、`/music_play_next`、`/music_queue`、`/music_queue_clear`、`/music_node_status` 需要已安裝 `wavelink>=3.5.0,<4.0.0` 並設定 `LAVALINK_NODE1_*` / `LAVALINK_NODE2_*`（或向下相容之 `LAVALINK_URI` / `LAVALINK_PASSWORD`）；未安裝或節點無法連線時，這些指令會回覆友善錯誤訊息，不影響機器人其他功能。
- **雙 Lavalink 節點容錯與故障轉移（第 8 週新增）**：
  - 因免費託管（如 Render）資源有限且自架 YouTube `poToken`／OAuth2 維護門檻高，本專案採用**雙第三方公開 Lavalink v4 節點**而不自架；只設定單一節點時會自動降級運作並於 log 警告。
  - 建立新播放器時透過純函式 `pick_best_node()`（實作於 `utils/nodes.py`）從 `CONNECTED` 節點中挑選主力節點：若有任何節點已偵測到延遲（`latency_ms`），未偵測到延遲的節點優先順序自動往後排；再依「玩家數最低」為主、「CPU／記憶體負載與延遲最低」為輔選出最佳節點（無負載統計時自動退回比較延遲或玩家數）。
  - 機器人在語音頻道內時，`/music_join`、`/music_node_status` 與音樂控制面板均會顯示目前語音房連接的節點名稱，並可透過控制面板或 `/music_node_status` 上的「🔄 切換節點」按鈕手動切換至其他可用節點（切換前會先預載檢查，確認目標節點支援該曲目後再無縫接續原進度）。
  - 監聽 `on_wavelink_node_disconnected` 與 `on_wavelink_node_closed` 並以 per-guild `asyncio.Lock` 防重複觸發：任一節點斷線時，自動記下各伺服器當前曲目與播放進度，於另一在線節點重建 Player、重入原語音頻道、重新載入曲目並 `seek` 回原進度；若兩個節點同時離線，則通知文字頻道並於背景以指數退避（上限 60 秒）自動重連。
- Music Cog 啟動後會在背景以 `LAVALINK_CONNECT_TIMEOUT`（預設 15 秒）為逾時限制並發嘗試連線所有已設定節點（任一節點失敗不阻擋其他節點與機器人啟動）；之後每隔 `NODE_HEALTH_CHECK_INTERVAL`（預設 30 秒，最低 30 秒）定期檢查節點狀態與負載統計，節點離線時 DM 通知 `DISCORD_OWNER_ID` 一次，恢復連線後重置旗標。
- Lavalink 連線失敗時（連線逾時、TLS 握手失敗、密碼錯誤，或 wavelink 的 `Pool.connect` 靜默失敗沒把節點註冊進連線池），機器人會探測節點 `/version` 取得診斷、清理失敗的節點（WebSocket 退避重試與 aiohttp session），再把帶原因的 DM 送給 `DISCORD_OWNER_ID`（錯誤訊息欄位不再空白，同一輪故障只送一次）。若有未註冊節點不在連線池，健康檢查會在 `LAVALINK_RECONNECT_COOLDOWN`（預設 60 秒）冷卻後自動重連，不需重啟機器人。
- 播放佇列是各伺服器獨立的 FIFO（先進先出）佇列，實作於 `cogs/music.py` 的 `player.song_queue`（`collections.deque`）。歌曲播完（或被跳過、發生錯誤）時會觸發 wavelink 的 `on_wavelink_track_end` 事件，由監聽器從佇列最前面取出下一首並自動播放；佇列空了則會發一次通知。`player.autoplay` 因此設為 `disabled`，改由這個監聽器完全接管「播完接下一首」的邏輯，避免跟 wavelink 內建的 autoplay 互相搶播。
- 語音頻道裡只剩機器人自己（沒有真人成員）超過 `EMPTY_VOICE_CHANNEL_TIMEOUT` 秒（預設 60 秒）就會自動離開並清空佇列，並在最近一次下指令的文字頻道發一則通知。這個功能監聽 `discord.py` 的 `on_voice_state_update` 事件，每次有人加入/離開/切換頻道時檢查機器人所在頻道還有沒有真人；沒有的話才啟動倒數計時器，且倒數期間只要有人回來就會立刻取消，避免誤判暫時性的斷線重連。
- **已知限制（公開節點與音源）**：第三方公開 Lavalink 節點本質上不穩定，可能隨時重啟、限流或踢除連線，且許多公開節點因 YouTube 反爬蟲驗證而無法搜尋或載入 YouTube 來源。因此 `/music_play` 搜尋關鍵字時預設優先使用 YouTube，失敗會自動 fallback 到 SoundCloud（亦可使用 `scsearch:` 前綴指定）；若曲目在背景載入階段失敗（登入要求、地區限制、連結失效），`on_wavelink_track_exception` 會回報友善繁體中文原因至原文字頻道。
- `/steal` 會解析 Discord 的 emoji 引用字串（如 `<:pepe_smile:123456789>`、`<a:cat:456789>`），依據 `emoji_id` 及是否動態組出對應 CDN 下載網址，下載圖片 bytes 後透過 `guild.create_custom_emoji()` 建立到目前伺服器；若來源超過 256 KB 或無法讀取，會回覆友善文字提示，而不是直接曝露原始錯誤代碼。
- `/bot_steal` 為 `owner_guild_only` 且限機器人擁有者（`owner_only`）的伺服器專屬指令，沿用與 `/steal` 相同的解析、下載與 256 KB 容量檢查流程，改以 `bot.create_application_emoji()` 將表情符號建立至機器人的應用程式表情符號庫，並會先檢查既有機器人表情符號名稱以避免名稱衝突。
- `/tts` 模組透過 `gTTS`（Google Text-to-Speech）將文字轉換為 MP3 音訊，運作邏輯完整移植自 `tts.py`（未指定語言預設為英文 `en`、未指定檔名預設以文字前 10 個字命名）；生成過程以非同步執行緒處理，不會阻塞機器人主事件循環。
- 機器人在 `setup_hook` 內進行全域斜線指令同步，若同步失敗會在 `on_ready` 內再嘗試一次作為 fallback。
- `cogs/web_server.py` 會在背景執行 Flask 網頁服務，首頁 `/` 顯示機器人狀態儀表板（`templates/index.html`），並提供 `/api/bot-stats`、`/api/uptime` 兩支 API。

## 開發建議

- 若要新增指令，請在 `cogs/` 建立或修改 Cog，再將模組路徑加入 `main.py` 的 `INITIAL_EXTENSIONS`。
- 若要部署到雲端平台，請確認 `PORT` 環境變數或預設 `8080` 可正常對外連線。
