import copy
import csv
import datetime
import json
import math
import os
import sqlite3
import threading
import time
from typing import Optional, Dict, List, Any

DB_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bot_database.db')

# 舊的 JSON 檔案路徑（用於初次自動遷移資料）
BASE_DIR = os.path.dirname(os.path.dirname(__file__))
WELCOME_JSON = os.path.join(BASE_DIR, 'welcome_settings.json')
MUSIC_JSON = os.path.join(BASE_DIR, 'music_settings.json')
AUTO_REPLY_JSON = os.path.join(BASE_DIR, 'auto_reply.json')
REACTION_ROLES_JSON = os.path.join(BASE_DIR, 'reaction_roles.json')
COOLDOWNS_JSON = os.path.join(BASE_DIR, 'reaction_roles_cooldowns.json')

_lock = threading.RLock()
_csv_lock = threading.Lock()
_db_initialized = False
_wal_initialized = False
_profile_views_initialized = False


def get_connection() -> sqlite3.Connection:
    """取得 SQLite 連線並啟用 WAL 模式、外鍵限制與低記憶體 PRAGMA 設定。"""
    global _wal_initialized
    conn = sqlite3.connect(DB_FILE, check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    if not _wal_initialized:
        with _lock:
            if not _wal_initialized:
                conn.execute("PRAGMA journal_mode=WAL;")
                _wal_initialized = True
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA cache_size=-2000;")
    conn.execute("PRAGMA wal_autocheckpoint=200;")
    return conn


def init_db():
    """初始化 SQLite 資料表，並自動將現有的 .json 檔案資料遷移至資料庫（不遺失既有設定）。"""
    global _db_initialized
    if _db_initialized and os.path.exists(DB_FILE):
        return
    with _lock:
        if _db_initialized and os.path.exists(DB_FILE):
            return
        conn = get_connection()
        try:
            cursor = conn.cursor()

            # 1. 歡迎訊息設定表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS welcome_settings (
                guild_id TEXT PRIMARY KEY,
                welcome_channel_id INTEGER,
                rules_channel_id INTEGER,
                role_channel_id INTEGER,
                auto_role_id INTEGER
            );
            """)
            # 舊版資料庫沒有 auto_role_id 欄位：就地補上（既有設定不受影響）
            cursor.execute("PRAGMA table_info(welcome_settings);")
            if 'auto_role_id' not in {row[1] for row in cursor.fetchall()}:
                cursor.execute("ALTER TABLE welcome_settings ADD COLUMN auto_role_id INTEGER;")

            # 2. 音樂頻道設定表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS music_settings (
                guild_id TEXT PRIMARY KEY,
                music_channel_id INTEGER
            );
            """)

            # 3. 自動回覆規則表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS auto_reply_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                name TEXT NOT NULL,
                keywords TEXT NOT NULL,
                replies TEXT NOT NULL,
                channel_id INTEGER,
                is_paused INTEGER NOT NULL DEFAULT 0
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_auto_reply_guild ON auto_reply_rules (guild_id);")

            # 4. 表符身分組訊息表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS reaction_roles_messages (
                message_id INTEGER PRIMARY KEY,
                guild_id TEXT NOT NULL,
                channel_id INTEGER NOT NULL,
                strict INTEGER NOT NULL DEFAULT 1
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_reaction_roles_guild ON reaction_roles_messages (guild_id);")

            # 5. 表符配對表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS reaction_roles_pairs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                emoji TEXT NOT NULL,
                role_id INTEGER NOT NULL,
                FOREIGN KEY (message_id) REFERENCES reaction_roles_messages (message_id) ON DELETE CASCADE
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_reaction_roles_pairs_msg ON reaction_roles_pairs (message_id);")

            # 6. 表符限速冷卻表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS reaction_roles_cooldowns (
                key TEXT PRIMARY KEY,
                timestamp REAL NOT NULL
            );
            """)

            # 7. 外部 API 每日使用配額表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS daily_api_usage (
                service TEXT PRIMARY KEY,
                usage_date TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0
            );
            """)

            # 8. 經濟系統全域使用者帳戶表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS economy_users (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER NOT NULL DEFAULT 0,
                last_daily_ts REAL NOT NULL DEFAULT 0,
                daily_streak INTEGER NOT NULL DEFAULT 0,
                last_hourly_ts REAL NOT NULL DEFAULT 0,
                total_earned INTEGER NOT NULL DEFAULT 0,
                total_wagered INTEGER NOT NULL DEFAULT 0
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_economy_balance ON economy_users (balance DESC);")

            # 9. 經濟系統後台參數設定表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS economy_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """)

            # 10. AI 智慧助手設定表
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS ai_settings (
                guild_id TEXT PRIMARY KEY,
                is_enabled INTEGER NOT NULL DEFAULT 1,
                model TEXT NOT NULL DEFAULT 'openrouter/auto',
                instruction TEXT,
                channel_id INTEGER,
                temperature REAL NOT NULL DEFAULT 0.7,
                max_tokens INTEGER NOT NULL DEFAULT 3000,
                use_container INTEGER NOT NULL DEFAULT 1
            );
            """)
            # 舊版資料庫沒有 use_container 欄位：就地補上（預設 1 = 維持 Container 卡片格式）
            cursor.execute("PRAGMA table_info(ai_settings);")
            if 'use_container' not in {row[1] for row in cursor.fetchall()}:
                cursor.execute("ALTER TABLE ai_settings ADD COLUMN use_container INTEGER NOT NULL DEFAULT 1;")

            # 11. 伺服器 AI 功能授權名單表 (封測階段限定 Owner Guild 與獲授權之伺服器)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS ai_authorized_guilds (
                guild_id TEXT PRIMARY KEY,
                guild_name TEXT DEFAULT '',
                authorized_at REAL NOT NULL,
                authorized_by INTEGER NOT NULL DEFAULT 0,
                notes TEXT DEFAULT ''
            );
            """)

            # 12. 機器人全域預設設定表 (適用所有伺服器的通用預設值)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_default_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """)

            # 13. 個人 Profile 設定表 (網格拖移式 Bento Grid Profile)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                display_name TEXT,
                avatar_url TEXT,
                bio TEXT,
                theme_config TEXT,
                layout_widgets TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_user_profiles_username_lower ON user_profiles (LOWER(username));")

            # 14. 個人 Profile 授權名單表 (預設僅管理者可編輯，Bot Owner 可依 Discord ID 授權)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS profile_permissions (
                user_id TEXT PRIMARY KEY,
                granted_by TEXT,
                note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # 15. 服務支援與問題回報單據表 (支援個人檔案申請、問題回報等)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS support_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                username TEXT NOT NULL,
                display_name TEXT,
                category TEXT NOT NULL,
                reason TEXT,
                status TEXT DEFAULT 'pending',
                admin_note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_support_tickets_category ON support_tickets (category);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_support_tickets_user_id ON support_tickets (user_id);")

            # 16. 濫用與違規封鎖黑名單表 (手動封鎖濫用機器人或問題回報之使用者)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS blocked_users (
                user_id TEXT PRIMARY KEY,
                reason TEXT DEFAULT '',
                blocked_by TEXT DEFAULT 'owner',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_blocked_users_created_at ON blocked_users (created_at);")

            # 17. 限時訊息排程表 (持久化紀錄待自動刪除的訊息，確保重啟後仍會準時刪除)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS temp_messages (
                message_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                guild_id TEXT,
                author_id INTEGER NOT NULL,
                expire_at REAL NOT NULL,
                created_at REAL NOT NULL
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_temp_messages_expire_at ON temp_messages (expire_at);")

            # 18. 用戶音樂歌單表 (每位用戶上限 1 個歌單，最多 500 首歌，附帶獨一無二 6 碼英數混合分享碼)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_playlists (
                user_id TEXT PRIMARY KEY,
                owner_name TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                is_public INTEGER NOT NULL DEFAULT 0,
                share_code TEXT UNIQUE NOT NULL,
                tracks_json TEXT NOT NULL DEFAULT '[]',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_user_playlists_share_code ON user_playlists (share_code);")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_playlists_public ON user_playlists (is_public);")

            # 19. 用戶透過分享碼收藏之他人歌單表 (當原歌單重新產生分享碼時舊分享碼自動失效)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_saved_playlists (
                user_id TEXT NOT NULL,
                owner_user_id TEXT NOT NULL,
                saved_share_code TEXT NOT NULL,
                saved_at REAL NOT NULL,
                PRIMARY KEY (user_id, owner_user_id)
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_saved_playlists_user ON user_saved_playlists (user_id);")

            # 19-1. Bot 擁有者建立之官方歌單表（可建立多個，所有使用者皆可直接播放）
            _ensure_official_playlist_table(cursor)

            # 20.伺服器成員警告紀錄表 (供 cogs.manage 警告系統持久化儲存)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS moderation_warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                moderator_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_moderation_warnings_guild_user ON moderation_warnings (guild_id, user_id, created_at DESC);")

            # 21. 機器人運行累計統計表 (指令累計使用次數、累計播放歌曲數等)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_statistics (
                key TEXT PRIMARY KEY,
                value INTEGER NOT NULL DEFAULT 0
            );
            """)

            # 22. 伺服器訊息修改與刪除紀錄設定表 (供 cogs.manage /manage_msg_history 持久化儲存)
            _ensure_message_history_table(cursor)

            # 23. 伺服器專屬機器人檔案設定表 (Bot Profile Settings)
            _ensure_guild_bot_profiles_table(cursor)

            conn.commit()

            # ---------- 自動遷移既有 JSON 資料 ----------
            _migrate_from_json(conn)
            _db_initialized = True
        finally:
            conn.close()


def _is_json_migrated(cursor: sqlite3.Cursor, flag_key: str) -> bool:
    """檢查指定舊版 JSON 設定檔是否已完成遷移。"""
    cursor.execute("SELECT value FROM bot_default_settings WHERE key = ?;", (flag_key,))
    row = cursor.fetchone()
    return bool(row and row[0] == '1')


def _mark_json_migrated(cursor: sqlite3.Cursor, flag_key: str) -> None:
    """標記指定舊版 JSON 設定檔已完成遷移（避免刪空資料後重啟重複匯入）。"""
    cursor.execute(
        "INSERT OR REPLACE INTO bot_default_settings (key, value) VALUES (?, '1');",
        (flag_key,),
    )


def _migrate_from_json(conn: sqlite3.Connection):
    """如果資料庫為空且存在既有的 JSON 檔案，自動將資料轉入 SQLite。"""
    cursor = conn.cursor()

    # 1. 遷移 welcome_settings.json
    if not _is_json_migrated(cursor, 'json_migrated_welcome'):
        cursor.execute("SELECT COUNT(*) FROM welcome_settings;")
        if cursor.fetchone()[0] > 0:
            _mark_json_migrated(cursor, 'json_migrated_welcome')
            conn.commit()
        elif os.path.exists(WELCOME_JSON):
            try:
                with open(WELCOME_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for gid, val in data.items():
                        if isinstance(val, dict):
                            cursor.execute("""
                            INSERT OR REPLACE INTO welcome_settings (guild_id, welcome_channel_id, rules_channel_id, role_channel_id)
                            VALUES (?, ?, ?, ?)
                            """, (
                                str(gid),
                                val.get('welcome_channel_id'),
                                val.get('rules_channel_id'),
                                val.get('role_channel_id'),
                            ))
                    _mark_json_migrated(cursor, 'json_migrated_welcome')
                    conn.commit()
                    print("✅ 已成功將 welcome_settings.json 遷移至 SQLite。")
            except Exception as e:
                print(f"⚠️ 遷移 welcome_settings.json 失敗: {e}")

    # 2. 遷移 music_settings.json
    if not _is_json_migrated(cursor, 'json_migrated_music'):
        cursor.execute("SELECT COUNT(*) FROM music_settings;")
        if cursor.fetchone()[0] > 0:
            _mark_json_migrated(cursor, 'json_migrated_music')
            conn.commit()
        elif os.path.exists(MUSIC_JSON):
            try:
                with open(MUSIC_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for gid, val in data.items():
                        if isinstance(val, dict):
                            cursor.execute("""
                            INSERT OR REPLACE INTO music_settings (guild_id, music_channel_id)
                            VALUES (?, ?)
                            """, (str(gid), val.get('music_channel_id')))
                    _mark_json_migrated(cursor, 'json_migrated_music')
                    conn.commit()
                    print("✅ 已成功將 music_settings.json 遷移至 SQLite。")
            except Exception as e:
                print(f"⚠️ 遷移 music_settings.json 失敗: {e}")

    # 3. 遷移 auto_reply.json
    if not _is_json_migrated(cursor, 'json_migrated_auto_reply'):
        cursor.execute("SELECT COUNT(*) FROM auto_reply_rules;")
        if cursor.fetchone()[0] > 0:
            _mark_json_migrated(cursor, 'json_migrated_auto_reply')
            conn.commit()
        elif os.path.exists(AUTO_REPLY_JSON):
            try:
                with open(AUTO_REPLY_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for gid, entry in data.items():
                        rules = entry.get('rules') if isinstance(entry, dict) else entry
                        if isinstance(rules, list):
                            for r in rules:
                                if isinstance(r, dict):
                                    kw = r.get('keywords') or ([r.get('keyword')] if r.get('keyword') else [])
                                    rep = r.get('replies') or ([r.get('reply')] if r.get('reply') else [])
                                    is_paused = 0 if r.get('enabled', True) else 1
                                    chan_id = r.get('channel_id')
                                    if chan_id is None and r.get('scope') and str(r.get('scope')) != 'all':
                                        try:
                                            chan_id = int(r.get('scope'))
                                        except (ValueError, TypeError):
                                            chan_id = None
                                    rule_id = r.get('id')
                                    if rule_id is not None:
                                        cursor.execute("""
                                        INSERT INTO auto_reply_rules (id, guild_id, name, keywords, replies, channel_id, is_paused)
                                        VALUES (?, ?, ?, ?, ?, ?, ?)
                                        """, (
                                            int(rule_id),
                                            str(gid),
                                            r.get('name') or '',
                                            json.dumps(kw, ensure_ascii=False),
                                            json.dumps(rep, ensure_ascii=False),
                                            chan_id,
                                            is_paused,
                                        ))
                                    else:
                                        cursor.execute("""
                                        INSERT INTO auto_reply_rules (guild_id, name, keywords, replies, channel_id, is_paused)
                                        VALUES (?, ?, ?, ?, ?, ?)
                                        """, (
                                            str(gid),
                                            r.get('name') or '',
                                            json.dumps(kw, ensure_ascii=False),
                                            json.dumps(rep, ensure_ascii=False),
                                            chan_id,
                                            is_paused,
                                        ))
                    _mark_json_migrated(cursor, 'json_migrated_auto_reply')
                    conn.commit()
                    print("✅ 已成功將 auto_reply.json 遷移至 SQLite。")
            except Exception as e:
                print(f"⚠️ 遷移 auto_reply.json 失敗: {e}")

    # 4. 遷移 reaction_roles.json
    if not _is_json_migrated(cursor, 'json_migrated_reaction_roles'):
        cursor.execute("SELECT COUNT(*) FROM reaction_roles_messages;")
        if cursor.fetchone()[0] > 0:
            _mark_json_migrated(cursor, 'json_migrated_reaction_roles')
            conn.commit()
        elif os.path.exists(REACTION_ROLES_JSON):
            try:
                with open(REACTION_ROLES_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for gid, entry in data.items():
                        if not isinstance(entry, dict):
                            continue
                        msgs = entry.get('messages')
                        if msgs is None and 'message_id' in entry:
                            msgs = [entry]
                        if isinstance(msgs, list):
                            for m in msgs:
                                msg_id = m.get('message_id')
                                chan_id = m.get('channel_id')
                                if not msg_id or not chan_id:
                                    continue
                                strict_val = 1 if m.get('strict', True) else 0
                                cursor.execute("""
                                INSERT OR REPLACE INTO reaction_roles_messages (message_id, guild_id, channel_id, strict)
                                VALUES (?, ?, ?, ?)
                                """, (msg_id, str(gid), chan_id, strict_val))
                                for p in (m.get('pairs') or []):
                                    cursor.execute("""
                                    INSERT INTO reaction_roles_pairs (message_id, emoji, role_id)
                                    VALUES (?, ?, ?)
                                    """, (msg_id, str(p.get('emoji')), int(p.get('role_id'))))
                    _mark_json_migrated(cursor, 'json_migrated_reaction_roles')
                    conn.commit()
                    print("✅ 已成功將 reaction_roles.json 遷移至 SQLite。")
            except Exception as e:
                print(f"⚠️ 遷移 reaction_roles.json 失敗: {e}")

    # 5. 遷移 reaction_roles_cooldowns.json
    if not _is_json_migrated(cursor, 'json_migrated_cooldowns'):
        cursor.execute("SELECT COUNT(*) FROM reaction_roles_cooldowns;")
        if cursor.fetchone()[0] > 0:
            _mark_json_migrated(cursor, 'json_migrated_cooldowns')
            conn.commit()
        elif os.path.exists(COOLDOWNS_JSON):
            try:
                with open(COOLDOWNS_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    for k, ts in data.items():
                        cursor.execute("""
                        INSERT OR REPLACE INTO reaction_roles_cooldowns (key, timestamp)
                        VALUES (?, ?)
                        """, (str(k), float(ts)))
                    _mark_json_migrated(cursor, 'json_migrated_cooldowns')
                    conn.commit()
                    print("✅ 已成功將 reaction_roles_cooldowns.json 遷移至 SQLite。")
            except Exception as e:
                print(f"⚠️ 遷移 reaction_roles_cooldowns.json 失敗: {e}")


# ==============================================================================
# Welcome Settings API
# ==============================================================================

def load_welcome_settings() -> dict:
    """讀取歡迎訊息設定：{guild_id: {'welcome_channel_id', 'rules_channel_id', 'role_channel_id', 'auto_role_id'}}"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT guild_id, welcome_channel_id, rules_channel_id, role_channel_id, auto_role_id FROM welcome_settings;")
            res = {}
            for row in cursor.fetchall():
                res[str(row['guild_id'])] = {
                    'welcome_channel_id': row['welcome_channel_id'],
                    'rules_channel_id': row['rules_channel_id'],
                    'role_channel_id': row['role_channel_id'],
                    'auto_role_id': row['auto_role_id'],
                }
            return res
        finally:
            conn.close()


def save_welcome_settings(data: dict):
    """完整儲存歡迎訊息設定。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM welcome_settings;")
            for gid, val in data.items():
                if isinstance(val, dict):
                    cursor.execute("""
                    INSERT INTO welcome_settings (guild_id, welcome_channel_id, rules_channel_id, role_channel_id, auto_role_id)
                    VALUES (?, ?, ?, ?, ?)
                    """, (
                        str(gid),
                        val.get('welcome_channel_id'),
                        val.get('rules_channel_id'),
                        val.get('role_channel_id'),
                        val.get('auto_role_id'),
                    ))
            _mark_json_migrated(cursor, 'json_migrated_welcome')
            conn.commit()
        finally:
            conn.close()


# ==============================================================================
# Music Settings API
# ==============================================================================

def load_music_settings() -> dict:
    """讀取點歌頻道設定：{guild_id: {'music_channel_id': int}}"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT guild_id, music_channel_id FROM music_settings;")
            res = {}
            for row in cursor.fetchall():
                res[str(row['guild_id'])] = {'music_channel_id': row['music_channel_id']}
            return res
        finally:
            conn.close()


def save_music_settings(data: dict):
    """完整儲存點歌頻道設定。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM music_settings;")
            for gid, val in data.items():
                if isinstance(val, dict):
                    cursor.execute("""
                    INSERT INTO music_settings (guild_id, music_channel_id)
                    VALUES (?, ?)
                    """, (str(gid), val.get('music_channel_id')))
            _mark_json_migrated(cursor, 'json_migrated_music')
            conn.commit()
        finally:
            conn.close()


# ==============================================================================
# AI Settings API (Multi-Provider Free LLM Architecture: Gemini / NVIDIA)
# ==============================================================================

DEFAULT_AI_MODEL = "auto"
DEFAULT_AI_INSTRUCTION = (
    "你是 Discord 智慧助手「炙彗JI器人」（由「炙彗」開發）。"
    "請使用親切、禮貌且帶有一點幽默感的繁體中文直接回答問題，排版清晰美觀，善用條列式或粗體突顯重點。\n"
    "【對話準則】直接開始自然回答，嚴禁在開頭添加「xxx的我」等動作或心理前綴，亦切勿主動背誦自身身份設定。\n"
    "【成員辨識】本頻道為多人交流群組，每則訊息皆標有發言者名稱「[使用者名稱]: 訊息」。請明確辨識當前向你提問的成員，切勿將不同使用者的身份與名字相互混淆。"
)
DEFAULT_AI_TEMPERATURE = 0.7
DEFAULT_AI_MAX_TOKENS = 4000

# 多供應商免費模型與容錯容災配置清單
AI_PROVIDER_MODELS = [
    {
        "id": "auto",
        "provider": "auto",
        "name": "auto (text, vision)",
        "desc": "自動容錯容災鏈",
    },
    {
        "id": "gemini:gemini-3.5-flash-lite",
        "provider": "gemini",
        "name": "gemini-3.5-flash-lite (text, vision)",
        "desc": "Google Gemini (預設 · 最新 Flash-Lite)",
    },
    {
        "id": "gemini:gemini-4-hydrogen",
        "provider": "gemini",
        "name": "gemini-4-hydrogen (text, vision)",
        "desc": "Google Gemini 4 Hydrogen · 高階執行與推理",
    },
    {
        "id": "gemini:gemini-3.8-flash",
        "provider": "gemini",
        "name": "gemini-3.8-flash (text, vision)",
        "desc": "Google Gemini 3.8 Flash",
    },
    {
        "id": "gemini:gemini-3.7-flash",
        "provider": "gemini",
        "name": "gemini-3.7-flash (text, vision)",
        "desc": "Google Gemini 3.7 Flash",
    },
    {
        "id": "gemini:gemini-3.6-flash",
        "provider": "gemini",
        "name": "gemini-3.6-flash (text, vision)",
        "desc": "Google Gemini 3.6 Flash",
    },
    {
        "id": "gemini:gemini-3.5-flash",
        "provider": "gemini",
        "name": "gemini-3.5-flash (text, vision)",
        "desc": "Google Gemini 3.5 Flash",
    },
    {
        "id": "gemini:gemini-3-flash-preview",
        "provider": "gemini",
        "name": "gemini-3-flash-preview (text, vision)",
        "desc": "Google Gemini 3 Flash Preview",
    },
    {
        "id": "gemini:gemini-3.1-flash-lite",
        "provider": "gemini",
        "name": "gemini-3.1-flash-lite (text, vision)",
        "desc": "Google Gemini 3.1 Flash-Lite",
    },
    {
        "id": "gemini:gemini-2.5-flash",
        "provider": "gemini",
        "name": "gemini-2.5-flash (text, vision)",
        "desc": "Google Gemini 2.5 Flash",
    },
    {
        "id": "gemini:gemini-flash-latest",
        "provider": "gemini",
        "name": "gemini-flash-latest (text, vision)",
        "desc": "Google Gemini Flash 最新滾動別名",
    },
    {
        "id": "gemini:gemini-flash-lite-latest",
        "provider": "gemini",
        "name": "gemini-flash-lite-latest (text, vision)",
        "desc": "Google Gemini Flash-Lite 最新滾動別名",
    },
    {
        "id": "nvidia:z-ai/glm-5.3-flash",
        "provider": "nvidia",
        "name": "z-ai/glm-5.3-flash (text, vision)",
        "desc": "NVIDIA NIM · 預設圖文備援",
    },
    {
        "id": "nvidia:minimaxai/minimax-m3.1-flash",
        "provider": "nvidia",
        "name": "minimaxai/minimax-m3.1-flash (text, vision, video)",
        "desc": "NVIDIA NIM · 影片預設模型",
    },
    {
        "id": "nvidia:mistralai/mistral-large-4-1t-a52b",
        "provider": "nvidia",
        "name": "mistralai/mistral-large-4-1t-a52b (text, vision)",
        "desc": "NVIDIA NIM · Mistral Large 4",
    },
]

# 向下相容別名
OPENROUTER_FREE_MODELS = AI_PROVIDER_MODELS


def load_ai_settings() -> dict:
    """讀取所有伺服器的 AI 設定。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT guild_id, is_enabled, model, instruction, channel_id, temperature, max_tokens, use_container FROM ai_settings;"
            )
            res = {}
            for row in cursor.fetchall():
                res[str(row['guild_id'])] = {
                    'is_enabled': bool(row['is_enabled']),
                    'model': row['model'] or DEFAULT_AI_MODEL,
                    'instruction': row['instruction'] if row['instruction'] is not None else DEFAULT_AI_INSTRUCTION,
                    'channel_id': row['channel_id'],
                    'temperature': float(row['temperature']) if row['temperature'] is not None else DEFAULT_AI_TEMPERATURE,
                    'max_tokens': DEFAULT_AI_MAX_TOKENS if (row['max_tokens'] is None or int(row['max_tokens']) <= 1000) else int(row['max_tokens']),
                    'use_container': bool(1 if row['use_container'] is None else row['use_container']),
                }
            return res
        finally:
            conn.close()


def get_bot_default_settings() -> dict:
    """取得機器人全域預設設定（適用於所有未個別設定之伺服器）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT key, value FROM bot_default_settings;")
            raw = {row['key']: row['value'] for row in cursor.fetchall()}

            is_enabled_val = raw.get('ai_is_enabled', '1')
            is_enabled = (is_enabled_val == '1' or str(is_enabled_val).lower() == 'true')
            model = raw.get('ai_model', DEFAULT_AI_MODEL)
            instruction = raw.get('ai_instruction', DEFAULT_AI_INSTRUCTION)
            # 與各伺服器 AI 設定採用相同範圍（溫度 0.0~1.0、Tokens 100~4000），讀取舊資料時一併夾限
            try:
                temperature = max(0.0, min(1.0, float(raw.get('ai_temperature', DEFAULT_AI_TEMPERATURE))))
            except (ValueError, TypeError):
                temperature = DEFAULT_AI_TEMPERATURE
            try:
                max_tokens = max(100, min(4000, int(raw.get('ai_max_tokens', DEFAULT_AI_MAX_TOKENS))))
            except (ValueError, TypeError):
                max_tokens = DEFAULT_AI_MAX_TOKENS

            return {
                'ai_is_enabled': is_enabled,
                'ai_model': model,
                'ai_instruction': instruction,
                'ai_temperature': temperature,
                'ai_max_tokens': max_tokens,
            }
        finally:
            conn.close()


def save_bot_default_settings(data: dict, apply_to_all_guilds: bool = False) -> dict:
    """儲存機器人全域預設設定，並可選擇一鍵同步覆寫套用至所有伺服器。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()

            ai_is_enabled = '1' if data.get('ai_is_enabled', True) else '0'
            ai_model = str(data.get('ai_model') or DEFAULT_AI_MODEL).strip()
            ai_instruction = str(data.get('ai_instruction') if data.get('ai_instruction') is not None else DEFAULT_AI_INSTRUCTION).strip()

            try:
                ai_temp = max(0.0, min(1.0, float(data.get('ai_temperature', DEFAULT_AI_TEMPERATURE))))
            except (ValueError, TypeError):
                ai_temp = DEFAULT_AI_TEMPERATURE

            try:
                ai_tokens = max(100, min(4000, int(data.get('ai_max_tokens', DEFAULT_AI_MAX_TOKENS))))
            except (ValueError, TypeError):
                ai_tokens = DEFAULT_AI_MAX_TOKENS

            settings_to_save = {
                'ai_is_enabled': ai_is_enabled,
                'ai_model': ai_model,
                'ai_instruction': ai_instruction,
                'ai_temperature': str(ai_temp),
                'ai_max_tokens': str(ai_tokens),
            }

            for k, v in settings_to_save.items():
                cursor.execute("""
                INSERT OR REPLACE INTO bot_default_settings (key, value)
                VALUES (?, ?)
                """, (k, v))

            if apply_to_all_guilds:
                # 一鍵套用至所有已儲存設定之伺服器
                cursor.execute("""
                UPDATE ai_settings
                SET is_enabled = ?, model = ?, instruction = ?, temperature = ?, max_tokens = ?
                """, (
                    1 if ai_is_enabled == '1' else 0,
                    ai_model,
                    ai_instruction,
                    ai_temp,
                    ai_tokens,
                ))

            conn.commit()
            return get_bot_default_settings()
        finally:
            conn.close()


# ==============================================================================
# Bot Status Rotation Settings API (機器人狀態訊息輪替設定)
# ==============================================================================

VALID_STATUS_ACTIVITY_TYPES = ('playing', 'listening', 'watching', 'competing', 'custom')
VALID_ONLINE_STATUSES = ('online', 'mobile', 'idle', 'dnd', 'invisible')
STATUS_ROTATION_MAX_ITEMS = 20
DEFAULT_STATUS_ROTATION_INTERVAL = 30
DEFAULT_STATUS_ROTATION_ITEMS = [
    {"type": "playing", "text": "服務 {guilds} 個伺服器 | /panel 控制面板"},
    {"type": "listening", "text": "高音質音樂 🎵 | /music_play"},
    {"type": "watching", "text": "{users} 位成員的日常 | /ai 智慧助手"},
    {"type": "playing", "text": "/economy_daily 每日簽到領金幣 💰"},
    {"type": "custom", "text": "✨ 輸入 /ganhua 來點台灣幹話！"},
]


def _normalize_status_rotation_items(raw_items: Any) -> list[dict[str, str]]:
    """清理與校驗狀態輪替項目清單（過濾空白、限制長度與數量）。"""
    if not isinstance(raw_items, list):
        return []
    cleaned: list[dict[str, str]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        act_type = str(entry.get('type') or 'playing').strip().lower()
        if act_type not in VALID_STATUS_ACTIVITY_TYPES:
            act_type = 'playing'
        text = str(entry.get('text') or '').strip()[:128]
        if not text:
            continue
        cleaned.append({'type': act_type, 'text': text})
        if len(cleaned) >= STATUS_ROTATION_MAX_ITEMS:
            break
    return cleaned


def get_bot_status_rotation_settings() -> dict[str, Any]:
    """讀取機器人狀態訊息輪替設定（若尚未設定則回傳預設輪替清單）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT key, value FROM bot_default_settings
                WHERE key IN (
                    'status_rotation_enabled',
                    'status_rotation_interval',
                    'status_rotation_online_status',
                    'status_rotation_items'
                );
                """
            )
            raw = {row['key']: row['value'] for row in cursor.fetchall()}

            enabled_val = raw.get('status_rotation_enabled', '1')
            enabled = (enabled_val == '1' or str(enabled_val).strip().lower() == 'true')

            try:
                interval = max(10, min(600, int(raw.get('status_rotation_interval', DEFAULT_STATUS_ROTATION_INTERVAL))))
            except (ValueError, TypeError):
                interval = DEFAULT_STATUS_ROTATION_INTERVAL

            online_status = str(raw.get('status_rotation_online_status') or 'online').strip().lower()
            if online_status not in VALID_ONLINE_STATUSES:
                online_status = 'online'

            items: list[dict[str, str]] = []
            raw_items_json = raw.get('status_rotation_items')
            if raw_items_json:
                try:
                    parsed = json.loads(raw_items_json)
                    items = _normalize_status_rotation_items(parsed)
                except (ValueError, TypeError):
                    items = []
            if not items:
                items = copy.deepcopy(DEFAULT_STATUS_ROTATION_ITEMS)

            return {
                'enabled': enabled,
                'interval': interval,
                'online_status': online_status,
                'items': items,
            }
        finally:
            conn.close()


def save_bot_status_rotation_settings(data: dict[str, Any]) -> dict[str, Any]:
    """儲存機器人狀態訊息輪替設定（寫入 bot_default_settings 資料表）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()

            raw_enabled = data.get('enabled', True)
            if isinstance(raw_enabled, str):
                enabled_bool = raw_enabled.strip().lower() in ('1', 'true', 'yes', 'on')
            else:
                enabled_bool = bool(raw_enabled)
            enabled_str = '1' if enabled_bool else '0'

            try:
                interval = max(10, min(600, int(data.get('interval', DEFAULT_STATUS_ROTATION_INTERVAL))))
            except (ValueError, TypeError):
                interval = DEFAULT_STATUS_ROTATION_INTERVAL

            online_status = str(data.get('online_status') or 'online').strip().lower()
            if online_status not in VALID_ONLINE_STATUSES:
                online_status = 'online'

            if data.get('reset_to_default'):
                items = copy.deepcopy(DEFAULT_STATUS_ROTATION_ITEMS)
            else:
                items = _normalize_status_rotation_items(data.get('items'))
                if not items:
                    items = copy.deepcopy(DEFAULT_STATUS_ROTATION_ITEMS)

            settings_to_save = {
                'status_rotation_enabled': enabled_str,
                'status_rotation_interval': str(interval),
                'status_rotation_online_status': online_status,
                'status_rotation_items': json.dumps(items, ensure_ascii=False),
            }

            for k, v in settings_to_save.items():
                cursor.execute(
                    """
                    INSERT OR REPLACE INTO bot_default_settings (key, value)
                    VALUES (?, ?);
                    """,
                    (k, v),
                )

            conn.commit()
            return get_bot_status_rotation_settings()
        finally:
            conn.close()


def increment_bot_stat(stat_key: str, delta: int = 1) -> int:
    """累加機器人累計統計指標（如 command_uses、songs_played）並回傳更新後數值。"""
    clean_key = str(stat_key or '').strip()
    if not clean_key:
        return 0
    step = int(delta)
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO bot_statistics (key, value)
                VALUES (?, MAX(0, ?))
                ON CONFLICT(key) DO UPDATE SET value = MAX(0, bot_statistics.value + ?);
                """,
                (clean_key, step, step),
            )
            cursor.execute("SELECT value FROM bot_statistics WHERE key = ?;", (clean_key,))
            row = cursor.fetchone()
            conn.commit()
            return max(0, int(row['value'])) if row else 0
        finally:
            conn.close()


def get_bot_stat(stat_key: str) -> int:
    """讀取單一機器人累計統計指標數值。"""
    clean_key = str(stat_key or '').strip()
    if not clean_key:
        return 0
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM bot_statistics WHERE key = ?;", (clean_key,))
            row = cursor.fetchone()
            return max(0, int(row['value'])) if row else 0
        finally:
            conn.close()


def get_daily_checkin_count(now_ts: Optional[float] = None) -> int:
    """取得今日（UTC+8 每日 00:00 起算）完成每日簽到的總人數，每日 00:00 自動歸零。"""
    init_db()
    today_start_ts, _, _ = get_daily_window_utc8(now_ts)
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM economy_users WHERE last_daily_ts >= ?;",
                (float(today_start_ts),),
            )
            row = cursor.fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()


def get_bot_runtime_metrics(now_ts: Optional[float] = None) -> dict[str, int]:
    """一次讀取指令累計使用次數、累計播放歌曲數與今日（UTC+8 00:00 起算）簽到總人數。"""
    init_db()
    today_start_ts, _, _ = get_daily_window_utc8(now_ts)
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT key, value FROM bot_statistics WHERE key IN ('command_uses', 'songs_played');"
            )
            stats = {row['key']: max(0, int(row['value'])) for row in cursor.fetchall()}

            cursor.execute(
                "SELECT COUNT(*) FROM economy_users WHERE last_daily_ts >= ?;",
                (float(today_start_ts),),
            )
            daily_row = cursor.fetchone()
            daily_checkins = int(daily_row[0]) if daily_row else 0

            return {
                'command_uses': stats.get('command_uses', 0),
                'songs_played': stats.get('songs_played', 0),
                'daily_checkins': daily_checkins,
            }
        finally:
            conn.close()


def get_guild_ai_settings(guild_id: str) -> dict:
    """取得特定伺服器的 AI 設定（若未特別設定則自動套用全域預設）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT is_enabled, model, instruction, channel_id, temperature, max_tokens, use_container FROM ai_settings WHERE guild_id = ?;",
                (str(guild_id),),
            )
            row = cursor.fetchone()
            if row:
                return {
                    'is_enabled': bool(row['is_enabled']),
                    'model': row['model'] or DEFAULT_AI_MODEL,
                    'instruction': row['instruction'] if row['instruction'] is not None else DEFAULT_AI_INSTRUCTION,
                    'channel_id': row['channel_id'],
                    'temperature': float(row['temperature']) if row['temperature'] is not None else DEFAULT_AI_TEMPERATURE,
                    'max_tokens': DEFAULT_AI_MAX_TOKENS if (row['max_tokens'] is None or int(row['max_tokens']) <= 1000) else int(row['max_tokens']),
                    'use_container': bool(1 if row['use_container'] is None else row['use_container']),
                }
        finally:
            conn.close()
    defaults = get_bot_default_settings()
    return {
        'is_enabled': defaults['ai_is_enabled'],
        'model': defaults['ai_model'],
        'instruction': defaults['ai_instruction'],
        'channel_id': None,
        'temperature': defaults['ai_temperature'],
        'max_tokens': defaults['ai_max_tokens'],
        'use_container': True,
    }


def save_guild_ai_settings(guild_id: str, settings: dict) -> None:
    """儲存或更新指定伺服器的 AI 設定。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            is_enabled = 1 if settings.get('is_enabled', True) else 0
            use_container = 1 if settings.get('use_container', True) else 0
            model = str(settings.get('model') or DEFAULT_AI_MODEL).strip()
            instruction = settings.get('instruction')
            if instruction is None:
                instruction = DEFAULT_AI_INSTRUCTION
            else:
                instruction = str(instruction).strip()

            channel_id = settings.get('channel_id')
            if channel_id:
                try:
                    channel_id = int(channel_id)
                except (ValueError, TypeError):
                    channel_id = None
            else:
                channel_id = None

            try:
                temperature = float(settings.get('temperature', DEFAULT_AI_TEMPERATURE))
                temperature = max(0.0, min(1.0, temperature))
            except (ValueError, TypeError):
                temperature = DEFAULT_AI_TEMPERATURE

            try:
                max_tokens = int(settings.get('max_tokens', DEFAULT_AI_MAX_TOKENS))
                max_tokens = max(100, min(4000, max_tokens))
            except (ValueError, TypeError):
                max_tokens = DEFAULT_AI_MAX_TOKENS

            cursor.execute(
                """
                INSERT OR REPLACE INTO ai_settings (guild_id, is_enabled, model, instruction, channel_id, temperature, max_tokens, use_container)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(guild_id), is_enabled, model, instruction, channel_id, temperature, max_tokens, use_container),
            )
            conn.commit()
        finally:
            conn.close()


def delete_guild_ai_settings(guild_id: str) -> None:
    """清除伺服器 AI 設定（還原為預設值）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM ai_settings WHERE guild_id = ?;", (str(guild_id),))
            conn.commit()
        finally:
            conn.close()


def is_guild_ai_authorized(guild_id: Any, owner_guild_id: Optional[Any] = None) -> bool:
    """檢查指定伺服器是否具備使用 AI 智慧助手的封測授權。

    擁有者伺服器（Owner Guild）永遠預設為授權狀態。
    其他伺服器需在 ai_authorized_guilds 名單中方可使用。
    """
    if not guild_id:
        return False
    gid_str = str(guild_id).strip()
    if not gid_str:
        return False

    # 1. 檢查是否為擁有者伺服器 (永遠開通)
    resolved_owner_guild = owner_guild_id
    if not resolved_owner_guild:
        resolved_owner_guild = (
            os.getenv("DISCORD_OWNER_GUILD_ID")
            or os.getenv("OWNER_GUILD_ID")
            or "1477930950288478262"
        )
    if gid_str == str(resolved_owner_guild).strip():
        return True

    # 2. 查詢資料庫授權名單
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM ai_authorized_guilds WHERE guild_id = ? LIMIT 1;", (gid_str,))
            return cursor.fetchone() is not None
        finally:
            conn.close()


def get_ai_authorized_guilds() -> List[Dict[str, Any]]:
    """讀取所有已獲得 AI 功能封測授權的伺服器名單。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT guild_id, guild_name, authorized_at, authorized_by, notes FROM ai_authorized_guilds ORDER BY authorized_at DESC;"
            )
            res = []
            for row in cursor.fetchall():
                res.append({
                    "guild_id": str(row["guild_id"]),
                    "guild_name": row["guild_name"] or "",
                    "authorized_at": float(row["authorized_at"]),
                    "authorized_by": int(row["authorized_by"] or 0),
                    "notes": row["notes"] or "",
                })
            return res
        finally:
            conn.close()


def authorize_guild_ai(
    guild_id: Any,
    guild_name: str = "",
    authorized_by: int = 0,
    notes: str = "",
) -> None:
    """發放特定伺服器的 AI 功能封測授權。"""
    init_db()
    gid_str = str(guild_id).strip()
    if not gid_str:
        return
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO ai_authorized_guilds (guild_id, guild_name, authorized_at, authorized_by, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (gid_str, str(guild_name or "").strip(), time.time(), int(authorized_by or 0), str(notes or "").strip()),
            )
            conn.commit()
        finally:
            conn.close()


def revoke_guild_ai(guild_id: Any) -> bool:
    """撤銷特定伺服器的 AI 功能封測授權。"""
    init_db()
    gid_str = str(guild_id).strip()
    if not gid_str:
        return False
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM ai_authorized_guilds WHERE guild_id = ?;", (gid_str,))
            affected = cursor.rowcount > 0
            conn.commit()
            return affected
        finally:
            conn.close()


# ==============================================================================
# Auto Reply API
# ==============================================================================

def load_auto_reply_settings() -> dict:
    """讀取自動回覆設定：{guild_id: {'rules': [rule1, rule2, ...]}}"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT id, guild_id, name, keywords, replies, channel_id, is_paused FROM auto_reply_rules ORDER BY id ASC;")
            res: dict[str, dict] = {}
            for row in cursor.fetchall():
                gid = str(row['guild_id'])
                if gid not in res:
                    res[gid] = {'rules': []}
                try:
                    kw = json.loads(row['keywords'])
                except Exception:
                    kw = []
                try:
                    rep = json.loads(row['replies'])
                except Exception:
                    rep = []
                chan_id = row['channel_id']
                paused_flag = 1 if row['is_paused'] else 0
                res[gid]['rules'].append({
                    'id': row['id'],
                    'name': row['name'] or '',
                    'keywords': kw,
                    'keyword': kw[0] if kw else '',
                    'replies': rep,
                    'reply': rep[0] if rep else '',
                    'channel_id': chan_id,
                    'scope': str(chan_id) if chan_id else 'all',
                    'enabled': not bool(paused_flag),
                    'is_paused': paused_flag,
                })
            return res
        finally:
            conn.close()


def save_auto_reply_settings(data: dict):
    """完整儲存自動回覆設定。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM auto_reply_rules;")
            for gid, entry in data.items():
                rules = entry.get('rules') if isinstance(entry, dict) else entry
                if isinstance(rules, list):
                    for r in rules:
                        if isinstance(r, dict):
                            kw = r.get('keywords') or ([r.get('keyword')] if r.get('keyword') else [])
                            rep = r.get('replies') or ([r.get('reply')] if r.get('reply') else [])
                            if 'enabled' in r:
                                is_paused = 0 if r.get('enabled', True) else 1
                            else:
                                is_paused = 1 if r.get('is_paused') else 0
                            scope = r.get('scope')
                            if scope == 'all':
                                chan_id = None
                            elif scope:
                                try:
                                    chan_id = int(scope)
                                except (ValueError, TypeError):
                                    chan_id = r.get('channel_id')
                            else:
                                chan_id = r.get('channel_id')
                            rule_id = r.get('id')
                            if rule_id is not None:
                                cursor.execute("""
                                INSERT INTO auto_reply_rules (id, guild_id, name, keywords, replies, channel_id, is_paused)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    int(rule_id),
                                    str(gid),
                                    r.get('name') or '',
                                    json.dumps(kw, ensure_ascii=False),
                                    json.dumps(rep, ensure_ascii=False),
                                    chan_id,
                                    is_paused,
                                ))
                            else:
                                cursor.execute("""
                                INSERT INTO auto_reply_rules (guild_id, name, keywords, replies, channel_id, is_paused)
                                VALUES (?, ?, ?, ?, ?, ?)
                                """, (
                                    str(gid),
                                    r.get('name') or '',
                                    json.dumps(kw, ensure_ascii=False),
                                    json.dumps(rep, ensure_ascii=False),
                                    chan_id,
                                    is_paused,
                                ))
            _mark_json_migrated(cursor, 'json_migrated_auto_reply')
            conn.commit()
        finally:
            conn.close()


# ==============================================================================
# Reaction Roles API
# ==============================================================================

def load_reaction_roles() -> dict:
    """讀取表符身分組設定：{guild_id: {'messages': [...]}}"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT message_id, guild_id, channel_id, strict FROM reaction_roles_messages;")
            messages_by_guild: dict[str, list[dict]] = {}
            msg_map: dict[int, dict] = {}

            for row in cursor.fetchall():
                gid = str(row['guild_id'])
                msg_entry = {
                    'channel_id': row['channel_id'],
                    'message_id': row['message_id'],
                    'pairs': [],
                    'strict': bool(row['strict']),
                }
                messages_by_guild.setdefault(gid, []).append(msg_entry)
                msg_map[row['message_id']] = msg_entry

            cursor.execute("SELECT message_id, emoji, role_id FROM reaction_roles_pairs ORDER BY id ASC;")
            for row in cursor.fetchall():
                mid = row['message_id']
                if mid in msg_map:
                    msg_map[mid]['pairs'].append({
                        'emoji': row['emoji'],
                        'role_id': row['role_id'],
                    })

            return {gid: {'messages': msgs} for gid, msgs in messages_by_guild.items()}
        finally:
            conn.close()


def save_reaction_roles(data: dict):
    """完整儲存表符身分組設定。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM reaction_roles_pairs;")
            cursor.execute("DELETE FROM reaction_roles_messages;")

            for gid, entry in data.items():
                if not isinstance(entry, dict):
                    continue
                msgs = entry.get('messages') or []
                for m in msgs:
                    msg_id = m.get('message_id')
                    chan_id = m.get('channel_id')
                    if not msg_id or not chan_id:
                        continue
                    strict_val = 1 if m.get('strict', True) else 0
                    cursor.execute("""
                    INSERT OR REPLACE INTO reaction_roles_messages (message_id, guild_id, channel_id, strict)
                    VALUES (?, ?, ?, ?)
                    """, (msg_id, str(gid), chan_id, strict_val))

                    for p in (m.get('pairs') or []):
                        cursor.execute("""
                        INSERT INTO reaction_roles_pairs (message_id, emoji, role_id)
                        VALUES (?, ?, ?)
                        """, (msg_id, str(p.get('emoji')), int(p.get('role_id'))))

            _mark_json_migrated(cursor, 'json_migrated_reaction_roles')
            conn.commit()
        finally:
            conn.close()


def load_reaction_cooldowns() -> dict:
    """讀取表符限速冷卻狀態。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT key, timestamp FROM reaction_roles_cooldowns;")
            return {row['key']: float(row['timestamp']) for row in cursor.fetchall()}
        finally:
            conn.close()


def save_reaction_cooldowns(data: dict):
    """儲存表符限速冷卻狀態。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM reaction_roles_cooldowns;")
            for k, ts in data.items():
                cursor.execute("""
                INSERT OR REPLACE INTO reaction_roles_cooldowns (key, timestamp)
                VALUES (?, ?)
                """, (str(k), float(ts)))
            _mark_json_migrated(cursor, 'json_migrated_cooldowns')
            conn.commit()
        finally:
            conn.close()


def get_daily_api_usage(service: str) -> tuple[int, str]:
    """取得特定服務今日的累計呼叫次數及當前日期（若日期已跨日則自動回傳 0）。"""
    init_db()
    today_str = datetime.date.today().isoformat()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT usage_date, count FROM daily_api_usage WHERE service = ?;", (service,))
            row = cursor.fetchone()
            if row and row['usage_date'] == today_str:
                return int(row['count']), today_str
            return 0, today_str
        finally:
            conn.close()


def record_api_call_success(service: str) -> int:
    """呼叫成功後遞增該服務的今日計數，回傳遞增後的次數。"""
    init_db()
    today_str = datetime.date.today().isoformat()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT usage_date, count FROM daily_api_usage WHERE service = ?;", (service,))
            row = cursor.fetchone()
            if row and row['usage_date'] == today_str:
                new_count = int(row['count']) + 1
            else:
                new_count = 1
            cursor.execute("""
            INSERT OR REPLACE INTO daily_api_usage (service, usage_date, count)
            VALUES (?, ?, ?);
            """, (service, today_str, new_count))
            conn.commit()
            return new_count
        finally:
            conn.close()


def mark_api_quota_exhausted(service: str, limit: int = 100):
    """當外部 API 回傳 429 或配額用盡時，直接將今日計數標記為已達上限。"""
    init_db()
    today_str = datetime.date.today().isoformat()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT OR REPLACE INTO daily_api_usage (service, usage_date, count)
            VALUES (?, ?, ?);
            """, (service, today_str, limit))
            conn.commit()
        finally:
            conn.close()


# ==============================================================================
# Economy System API
# ==============================================================================

TZ_UTC8 = datetime.timezone(datetime.timedelta(hours=8))

DEFAULT_ECONOMY_CONFIG: dict[str, Any] = {
    # 貨幣與轉帳設定
    "currency_name": "金幣",
    "currency_emoji": "🪙",
    "transfer_enabled": True,
    "transfer_tax_percent": 5,
    "transfer_min": 10,

    # 初始資金與每日簽到設定（固定於每日 00:00 UTC+8 刷新）
    "initial_balance": 200,
    "daily_min": 100,
    "daily_max": 300,
    "daily_streak_bonus": 20,
    "daily_streak_max": 200,

    # 每小時簽到設定（固定於每小時整點 XX:00 UTC+8 刷新）
    "hourly_min": 20,
    "hourly_max": 60,

    # 小遊戲通用與賠率設定（擲硬幣 / 骰子 / 21點）
    "bet_min": 10,
    "bet_max": 50000,
    "coinflip_multiplier": 2.0,
    "dice_multiplier": 2.0,
    "blackjack_multiplier": 2.0,
    "blackjack_natural_multiplier": 2.5,

    # 拉霸機與刮刮樂設定
    "slots_jackpot_multiplier": 15.0,
    "slots_triple_multiplier": 5.0,
    "slots_pair_multiplier": 1.5,
    "scratch_cost": 100,
    "scratch_jackpot_multiplier": 10.0,
    "scratch_second_multiplier": 3.0,
    "scratch_third_multiplier": 1.5,
}


def get_daily_window_utc8(now_ts: Optional[float] = None) -> tuple[float, float, float]:
    """計算 UTC+8 時區下的每日簽到時間視窗：
    回傳 (今日 00:00 時間戳, 明日 00:00 下次刷新時間戳, 昨日 00:00 時間戳)。
    """
    ts = time.time() if now_ts is None else float(now_ts)
    now_dt = datetime.datetime.fromtimestamp(ts, tz=TZ_UTC8)
    today_start_dt = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    next_midnight_dt = today_start_dt + datetime.timedelta(days=1)
    yesterday_start_dt = today_start_dt - datetime.timedelta(days=1)
    return today_start_dt.timestamp(), next_midnight_dt.timestamp(), yesterday_start_dt.timestamp()


def get_hourly_window_utc8(now_ts: Optional[float] = None) -> tuple[float, float]:
    """計算 UTC+8 時區下的每小時整點簽到時間視窗：
    回傳 (本小時整點 XX:00 時間戳, 下個整點刷新時間戳)。
    """
    ts = time.time() if now_ts is None else float(now_ts)
    now_dt = datetime.datetime.fromtimestamp(ts, tz=TZ_UTC8)
    hour_start_dt = now_dt.replace(minute=0, second=0, microsecond=0)
    next_hour_dt = hour_start_dt + datetime.timedelta(hours=1)
    return hour_start_dt.timestamp(), next_hour_dt.timestamp()


def load_economy_config() -> dict[str, Any]:
    """讀取經濟系統後台參數設定（自動合併預設值、轉型，並執行上下限防呆校正）。"""
    init_db()
    config = dict(DEFAULT_ECONOMY_CONFIG)
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT key, value FROM economy_config;")
            for row in cursor.fetchall():
                k = row["key"]
                if k not in DEFAULT_ECONOMY_CONFIG:
                    continue
                default_val = DEFAULT_ECONOMY_CONFIG[k]
                try:
                    loaded_val = json.loads(row["value"])
                    if isinstance(default_val, bool):
                        config[k] = bool(loaded_val)
                    elif isinstance(default_val, int):
                        config[k] = int(float(loaded_val))
                    elif isinstance(default_val, float):
                        config[k] = float(loaded_val)
                    elif isinstance(default_val, str):
                        config[k] = str(loaded_val)
                    else:
                        config[k] = loaded_val
                except Exception:
                    pass

            # 防呆保護：避免資料庫中因手動修改出現「最高上限低於初始值」導致執行期例外
            if config["daily_max"] < config["daily_min"]:
                config["daily_max"] = config["daily_min"]
            if config["daily_streak_bonus"] > 0 and config["daily_streak_max"] < config["daily_streak_bonus"]:
                config["daily_streak_max"] = config["daily_streak_bonus"]
            if config["hourly_max"] < config["hourly_min"]:
                config["hourly_max"] = config["hourly_min"]
            if config["bet_max"] < config["bet_min"]:
                config["bet_max"] = config["bet_min"]

            return config
        finally:
            conn.close()


def save_economy_config(config: dict[str, Any]):
    """儲存經濟系統後台參數設定至 SQLite。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM economy_config;")
            for k, default_val in DEFAULT_ECONOMY_CONFIG.items():
                val = config.get(k, default_val)
                cursor.execute(
                    "INSERT OR REPLACE INTO economy_config (key, value) VALUES (?, ?);",
                    (str(k), json.dumps(val, ensure_ascii=False)),
                )
            conn.commit()
        finally:
            conn.close()


def get_economy_user(user_id: int) -> dict[str, Any]:
    """取得指定使用者的經濟帳戶資訊（若尚未建立則回傳預設 0 值結構）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, balance, last_daily_ts, daily_streak, last_hourly_ts, total_earned, total_wagered
                FROM economy_users
                WHERE user_id = ?;
                """,
                (int(user_id),),
            )
            row = cursor.fetchone()
            if row:
                return {
                    "user_id": int(row["user_id"]),
                    "balance": int(row["balance"]),
                    "last_daily_ts": float(row["last_daily_ts"]),
                    "daily_streak": int(row["daily_streak"]),
                    "last_hourly_ts": float(row["last_hourly_ts"]),
                    "total_earned": int(row["total_earned"]),
                    "total_wagered": int(row["total_wagered"]),
                }
            return {
                "user_id": int(user_id),
                "balance": 0,
                "last_daily_ts": 0.0,
                "daily_streak": 0,
                "last_hourly_ts": 0.0,
                "total_earned": 0,
                "total_wagered": 0,
            }
        finally:
            conn.close()


def _ensure_user_row(cursor: sqlite3.Cursor, user_id: int):
    cursor.execute(
        """
        INSERT OR IGNORE INTO economy_users (user_id, balance, last_daily_ts, daily_streak, last_hourly_ts, total_earned, total_wagered)
        VALUES (?, 0, 0, 0, 0, 0, 0);
        """,
        (int(user_id),),
    )


def update_economy_balance(
    user_id: int,
    delta: int,
    *,
    add_earned: int = 0,
    add_wagered: int = 0,
    allow_negative: bool = False,
) -> tuple[bool, int]:
    """原子化增減使用者餘額。

    當 delta < 0 且 allow_negative=False 時，若餘額不足則不會扣款並回傳 (False, 目前餘額)；
    成功時回傳 (True, 更新後餘額)。
    """
    init_db()
    uid = int(user_id)
    delta_int = int(delta)
    earned_int = max(0, int(add_earned))
    wagered_int = max(0, int(add_wagered))
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_user_row(cursor, uid)
            cursor.execute("SELECT balance FROM economy_users WHERE user_id = ?;", (uid,))
            current_balance = int(cursor.fetchone()["balance"])
            if delta_int < 0 and not allow_negative and current_balance + delta_int < 0:
                return False, current_balance

            new_balance = max(0, current_balance + delta_int) if not allow_negative else (current_balance + delta_int)
            cursor.execute(
                """
                UPDATE economy_users
                SET balance = ?,
                    total_earned = total_earned + ?,
                    total_wagered = total_wagered + ?
                WHERE user_id = ?;
                """,
                (new_balance, earned_int, wagered_int, uid),
            )
            conn.commit()
            return True, new_balance
        finally:
            conn.close()


def set_economy_balance(user_id: int, new_balance: int) -> int:
    """直接設定指定使用者的餘額（供後台管理指令使用），回傳設定後的餘額。"""
    init_db()
    uid = int(user_id)
    target = max(0, int(new_balance))
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_user_row(cursor, uid)
            cursor.execute(
                "UPDATE economy_users SET balance = ? WHERE user_id = ?;",
                (target, uid),
            )
            conn.commit()
            return target
        finally:
            conn.close()


def claim_economy_daily(
    user_id: int,
    now_ts: float,
    base_reward: int,
    streak_bonus_per_day: int,
    streak_bonus_max: int,
    initial_balance: int = 200,
) -> dict[str, Any]:
    """原子化執行每日簽到：以每日 00:00 (UTC+8) 為刷新基準，檢查當日是否已簽到、計算連簽天數與金幣獎勵並寫入資料庫。
    若為第一次使用簽到指令（last_daily_ts == 0 且 last_hourly_ts == 0），額外發放初始資金。
    """
    init_db()
    uid = int(user_id)
    today_start_ts, next_midnight_ts, yesterday_start_ts = get_daily_window_utc8(now_ts)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_user_row(cursor, uid)
            cursor.execute(
                "SELECT balance, last_daily_ts, daily_streak, last_hourly_ts FROM economy_users WHERE user_id = ?;",
                (uid,),
            )
            row = cursor.fetchone()
            balance = int(row["balance"])
            last_ts = float(row["last_daily_ts"])
            old_streak = int(row["daily_streak"])
            last_hourly_ts = float(row["last_hourly_ts"])

            # 若今日 00:00 (UTC+8) 之後已經簽到過，則需等到明日 00:00 (UTC+8)
            if last_ts >= today_start_ts:
                return {
                    "ok": False,
                    "next_available_ts": next_midnight_ts,
                    "balance": balance,
                    "streak": old_streak,
                }

            # 首次使用任何簽到指令時，發放初始資金（預設 200 金幣）
            is_first_checkin = (last_ts == 0.0 and last_hourly_ts == 0.0)
            init_bonus = max(0, int(initial_balance)) if is_first_checkin else 0

            # 判斷是否維持連簽：上次簽到落在「昨日 00:00 ~ 今日 00:00 (UTC+8)」之間即為連續簽到
            if last_ts >= yesterday_start_ts:
                new_streak = old_streak + 1
                streak_broken = False
            else:
                new_streak = 1
                streak_broken = old_streak > 1

            # 例外處理：若連簽加成上限設定低於單日加成初始值，以安全上限（不低於單日加成值）或 0 處理
            clean_per_day = max(0, int(streak_bonus_per_day))
            clean_max = max(0, int(streak_bonus_max))
            if clean_per_day > 0 and clean_max < clean_per_day:
                clean_max = clean_per_day

            bonus = min(max(0, (new_streak - 1) * clean_per_day), clean_max)
            total_reward = max(0, int(base_reward) + bonus + init_bonus)
            new_balance = balance + total_reward

            cursor.execute(
                """
                UPDATE economy_users
                SET balance = ?,
                    last_daily_ts = ?,
                    daily_streak = ?,
                    total_earned = total_earned + ?
                WHERE user_id = ?;
                """,
                (new_balance, float(now_ts), new_streak, total_reward, uid),
            )
            conn.commit()
            return {
                "ok": True,
                "base_reward": int(base_reward),
                "streak_bonus": bonus,
                "initial_bonus": init_bonus,
                "total_reward": total_reward,
                "new_balance": new_balance,
                "streak": new_streak,
                "streak_broken": streak_broken,
                "old_streak": old_streak,
                "next_available_ts": next_midnight_ts,
            }
        finally:
            conn.close()


def claim_economy_hourly(
    user_id: int,
    now_ts: float,
    reward: int,
    initial_balance: int = 200,
) -> dict[str, Any]:
    """原子化執行每小時簽到：以每小時整點 XX:00 (UTC+8) 為刷新基準，檢查本小時是否已領取並發放獎勵。
    若為第一次使用簽到指令（last_daily_ts == 0 且 last_hourly_ts == 0），額外發放初始資金 initial_balance。
    """
    init_db()
    uid = int(user_id)
    hour_start_ts, next_hour_ts = get_hourly_window_utc8(now_ts)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_user_row(cursor, uid)
            cursor.execute(
                "SELECT balance, last_daily_ts, last_hourly_ts FROM economy_users WHERE user_id = ?;",
                (uid,),
            )
            row = cursor.fetchone()
            balance = int(row["balance"])
            last_daily_ts = float(row["last_daily_ts"])
            last_ts = float(row["last_hourly_ts"])

            if last_ts >= hour_start_ts:
                return {
                    "ok": False,
                    "next_available_ts": next_hour_ts,
                    "balance": balance,
                }

            is_first_checkin = (last_daily_ts == 0.0 and last_ts == 0.0)
            init_bonus = max(0, int(initial_balance)) if is_first_checkin else 0

            clean_reward = max(0, int(reward))
            total_reward = clean_reward + init_bonus
            new_balance = balance + total_reward
            cursor.execute(
                """
                UPDATE economy_users
                SET balance = ?,
                    last_hourly_ts = ?,
                    total_earned = total_earned + ?
                WHERE user_id = ?;
                """,
                (new_balance, float(now_ts), total_reward, uid),
            )
            conn.commit()
            return {
                "ok": True,
                "reward": clean_reward,
                "initial_bonus": init_bonus,
                "total_reward": total_reward,
                "new_balance": new_balance,
                "next_available_ts": next_hour_ts,
            }
        finally:
            conn.close()


def transfer_economy_balance(
    sender_id: int,
    receiver_id: int,
    amount: int,
    tax_percent: int,
) -> dict[str, Any]:
    """原子化轉帳：從發送者扣除 amount，接收者獲得扣除手續費後的淨額。"""
    init_db()
    s_uid = int(sender_id)
    r_uid = int(receiver_id)
    amt = int(amount)
    tax = max(0, int(amt * max(0, min(100, int(tax_percent))) // 100))
    net_amount = max(0, amt - tax)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_user_row(cursor, s_uid)
            _ensure_user_row(cursor, r_uid)
            cursor.execute("SELECT balance FROM economy_users WHERE user_id = ?;", (s_uid,))
            s_bal = int(cursor.fetchone()["balance"])
            if s_bal < amt:
                return {"ok": False, "sender_balance": s_bal}

            cursor.execute("SELECT balance FROM economy_users WHERE user_id = ?;", (r_uid,))
            r_bal = int(cursor.fetchone()["balance"])

            new_s_bal = s_bal - amt
            new_r_bal = r_bal + net_amount

            cursor.execute(
                "UPDATE economy_users SET balance = ? WHERE user_id = ?;",
                (new_s_bal, s_uid),
            )
            cursor.execute(
                "UPDATE economy_users SET balance = ? WHERE user_id = ?;",
                (new_r_bal, r_uid),
            )
            conn.commit()
            return {
                "ok": True,
                "amount": amt,
                "tax": tax,
                "net_amount": net_amount,
                "sender_balance": new_s_bal,
                "receiver_balance": new_r_bal,
            }
        finally:
            conn.close()


def get_economy_leaderboard(
    limit: int = 10,
    user_id: Optional[int] = None,
    exclude_user_id: Optional[int] = None,
) -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
    """取得富豪排行榜前 limit 名（自動忽略 exclude_user_id 如機器人擁有者），以及可選的指定使用者排名資訊。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            if exclude_user_id is not None:
                cursor.execute(
                    """
                    SELECT user_id, balance, daily_streak, total_earned
                    FROM economy_users
                    WHERE balance > 0 AND user_id != ?
                    ORDER BY balance DESC, total_earned DESC, user_id ASC
                    LIMIT ?;
                    """,
                    (int(exclude_user_id), int(limit)),
                )
            else:
                cursor.execute(
                    """
                    SELECT user_id, balance, daily_streak, total_earned
                    FROM economy_users
                    WHERE balance > 0
                    ORDER BY balance DESC, total_earned DESC, user_id ASC
                    LIMIT ?;
                    """,
                    (int(limit),),
                )
            top_list = [
                {
                    "rank": idx,
                    "user_id": int(r["user_id"]),
                    "balance": int(r["balance"]),
                    "daily_streak": int(r["daily_streak"]),
                    "total_earned": int(r["total_earned"]),
                }
                for idx, r in enumerate(cursor.fetchall(), start=1)
            ]

            user_rank_info = None
            if user_id is not None:
                uid = int(user_id)
                cursor.execute(
                    "SELECT balance, daily_streak, total_earned FROM economy_users WHERE user_id = ?;",
                    (uid,),
                )
                u_row = cursor.fetchone()
                u_bal = int(u_row["balance"]) if u_row else 0
                u_streak = int(u_row["daily_streak"]) if u_row else 0
                if exclude_user_id is not None and uid == int(exclude_user_id):
                    rank = None
                elif u_bal > 0:
                    if exclude_user_id is not None:
                        cursor.execute(
                            "SELECT COUNT(*) FROM economy_users WHERE balance > ? AND user_id != ?;",
                            (u_bal, int(exclude_user_id)),
                        )
                    else:
                        cursor.execute(
                            "SELECT COUNT(*) FROM economy_users WHERE balance > ?;",
                            (u_bal,),
                        )
                    rank = int(cursor.fetchone()[0]) + 1
                else:
                    rank = None
                user_rank_info = {
                    "user_id": uid,
                    "balance": u_bal,
                    "daily_streak": u_streak,
                    "rank": rank,
                }
            return top_list, user_rank_info
        finally:
            conn.close()


# ==============================================================================
# 網頁控制面板連結按鈕共用工具 (供各 Cog 指令回覆附加按鈕使用)
# ==============================================================================

def get_panel_url(
    guild_id: Optional[Any] = None,
    *,
    owner: bool = False,
    personal: bool = False,
    **kwargs: Any,
) -> str:
    """取得網頁控制面板的完整網址（支援 /panel/personal、/panel/owner、/panel/guild 等深層錨點）。"""
    base = (os.getenv("PANEL_URL") or os.getenv("PUBLIC_BASE_URL") or "").strip()
    if not base:
        redirect_uri = os.getenv("DISCORD_REDIRECT_URI", "https://patricksu.nkhost.dev/api/auth").strip()
        if "/api/auth" in redirect_uri:
            base = redirect_uri.split("/api/auth")[0].rstrip("/") + "/panel"
        elif "/callback" in redirect_uri:
            base = redirect_uri.split("/callback")[0].rstrip("/") + "/panel"
        else:
            base = "https://patricksu.nkhost.dev/panel"
    elif not base.rstrip("/").endswith("/panel"):
        base = base.rstrip("/") + "/panel"

    base = base.rstrip("/")
    if personal:
        return f"{base}/personal#personal"
    if owner:
        return f"{base}/owner#owner"
    if guild_id is not None and str(guild_id).strip():
        return f"{base}/guild#guild-{guild_id}"
    return base


def build_panel_link_button(
    guild_id: Optional[Any] = None,
    *,
    owner: bool = False,
    personal: bool = False,
    label: str = "🌐 前往控制面板",
    row: Optional[int] = None,
    **kwargs: Any,
):
    """建立指向網頁控制面板的 Discord Link Button。"""
    import discord

    return discord.ui.Button(
        label=label,
        style=discord.ButtonStyle.link,
        url=get_panel_url(guild_id, owner=owner, personal=personal, **kwargs),
        row=row,
    )


def build_panel_link_view(
    guild_id: Optional[Any] = None,
    *,
    owner: bool = False,
    personal: bool = False,
    label: str = "🌐 前往控制面板",
    **kwargs: Any,
):
    """建立僅包含一顆網頁控制面板連結按鈕的 Discord View。"""
    import discord

    view = discord.ui.View()
    view.add_item(build_panel_link_button(guild_id, owner=owner, personal=personal, label=label, **kwargs))
    return view


# ==============================================================================
# 個人 Profile 模組 (Bento Grid 網格拖移式個人頁面)
# ==============================================================================

PROFILE_GRID_CELL_HEIGHT = 24
PROFILE_LEGACY_GRID_SCALE_Y = 4


def migrate_profile_grid_units(
    theme_config: Any,
    layout_widgets: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """將舊版 95px 垂直網格資料無損且冪等地遷移至 24px（4 倍精度）網格座標。"""
    theme = copy.deepcopy(theme_config) if isinstance(theme_config, dict) else {}
    widgets_in = copy.deepcopy(layout_widgets) if isinstance(layout_widgets, list) else []

    try:
        current_cell_h = int(theme.get("grid_cell_height") or 0)
    except (TypeError, ValueError):
        current_cell_h = 0

    if current_cell_h == PROFILE_GRID_CELL_HEIGHT:
        return theme, widgets_in

    scale = PROFILE_LEGACY_GRID_SCALE_Y
    migrated_widgets: list[dict[str, Any]] = []
    for w in widgets_in:
        if not isinstance(w, dict):
            continue
        item = dict(w)
        try:
            raw_y = float(item.get("y", 0) or 0)
        except (TypeError, ValueError):
            raw_y = 0.0
        try:
            raw_h = float(item.get("h", 2) or 2)
        except (TypeError, ValueError):
            raw_h = 2.0
        item["y"] = max(0, int(round(raw_y * scale)))
        item["h"] = max(1, int(round(raw_h * scale)))
        migrated_widgets.append(item)

    raw_splits = theme.get("section_splits", [])
    if isinstance(raw_splits, list):
        scaled_splits: list[int] = []
        for s in raw_splits:
            if isinstance(s, bool):
                continue
            try:
                scaled_val = int(round(float(s) * scale))
            except (TypeError, ValueError):
                continue
            if scaled_val > 0 and scaled_val not in scaled_splits:
                scaled_splits.append(scaled_val)
        scaled_splits.sort()
        theme["section_splits"] = scaled_splits

    raw_splits_x = theme.get("section_splits_x", [])
    if isinstance(raw_splits_x, list):
        scaled_splits_x: list[str] = []
        for key in raw_splits_x:
            parts = str(key).split("_")
            if len(parts) != 2:
                continue
            try:
                cut_x = int(parts[0])
                cut_y = int(round(float(parts[1]) * scale))
            except (TypeError, ValueError):
                continue
            norm_key = f"{cut_x}_{max(0, cut_y)}"
            if norm_key not in scaled_splits_x:
                scaled_splits_x.append(norm_key)
        theme["section_splits_x"] = scaled_splits_x

    theme["grid_cell_height"] = PROFILE_GRID_CELL_HEIGHT
    return theme, migrated_widgets


def get_default_profile_widgets(username: str, display_name: str, avatar_url: Optional[str] = None) -> list[dict[str, Any]]:
    """產生預設的 Bento Grid 卡片清單。

    規則：優先讀取資料庫中 @patricksu 的設定檔作為第一次登入編輯面板的預設畫面，
    並自動替換為該使用者的 display_name 與 username。
    """
    # 嘗試從資料庫讀取 patricksu 的現有版型作為母本
    try:
        init_db()
        with _lock:
            conn = get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT theme_config, layout_widgets FROM user_profiles WHERE LOWER(username) = 'patricksu';")
                row = cursor.fetchone()
                if row and row["layout_widgets"]:
                    raw_widgets = json.loads(row["layout_widgets"])
                    try:
                        raw_theme = json.loads(row["theme_config"]) if row["theme_config"] else {}
                    except Exception:
                        raw_theme = {}
                    if isinstance(raw_widgets, list) and len(raw_widgets) > 0:
                        _, cloned_widgets = migrate_profile_grid_units(raw_theme, raw_widgets)
                        # 個人化更新 header 卡片，並清空預設社群連結按鈕
                        for w in cloned_widgets:
                            if w.get("type") == "profile_header" or w.get("id") == "header":
                                if "content" not in w:
                                    w["content"] = {}
                                w["content"]["display_name"] = display_name
                                w["content"]["username"] = username
                                if avatar_url:
                                    w["content"]["avatar_url"] = avatar_url
                            elif w.get("type") == "social_link":
                                if "content" not in w or not isinstance(w["content"], dict):
                                    w["content"] = {"title": "社群連結", "links": []}
                                else:
                                    w["content"]["links"] = []
                        return cloned_widgets
            finally:
                conn.close()
    except Exception as exc:
        print(f"[WARN] 讀取 @patricksu 預設版型失敗，改用靜態範本: {exc}")

    # 若尚未建立或讀取異常，使用 @patricksu 的精美 Bento Grid 預設版型（24px 精細垂直網格）
    return [
        {
            "id": "header",
            "type": "profile_header",
            "x": 0,
            "y": 0,
            "w": 12,
            "h": 8,
            "content": {
                "display_name": display_name,
                "username": username,
                "hashtag": "自訂標籤",
                "hashtags": ["自訂標籤"],
                "bio": "自訂個性簽名",
                "avatar_url": avatar_url or "/static/logo.png"
            }
        },
        {
            "id": f"card-{int(time.time())}-text",
            "type": "text_card",
            "x": 0,
            "y": 8,
            "w": 6,
            "h": 16,
            "content": {
                "body": "# 自介\n\n- 暱稱：\n- 年齡：\n- 性別：\n- 生日：\n- 身高：\n- 體重：\n- 座標：\n- 遊戲：\n- 歌手：\n- 動漫：\n- VTuber：\n- 興趣："
            }
        },
        {
            "id": f"card-{int(time.time())}-social1",
            "type": "social_link",
            "x": 6,
            "y": 8,
            "w": 6,
            "h": 8,
            "content": {
                "title": "社群連結",
                "links": []
            }
        },
        {
            "id": f"card-{int(time.time())}-media",
            "type": "media_embed",
            "x": 6,
            "y": 16,
            "w": 6,
            "h": 12,
            "content": {
                "media_type": "image",
                "title": "",
                "media_url": "https://cdn.sounova.com/upload/I7Dy0Md2oO5sKJS0Jurx8.webp",
                "caption": "",
                "fit_mode": "cover",
                "pos_x": 50,
                "pos_y": 50,
                "zoom": 1,
                "show_caption": False
            }
        },
        {
            "id": f"card-{int(time.time())}-social2",
            "type": "social_link",
            "x": 0,
            "y": 24,
            "w": 6,
            "h": 8,
            "content": {
                "title": "友列",
                "links": []
            }
        },
        {
            "id": f"card-{int(time.time())}-economy",
            "type": "bot_economy",
            "x": 6,
            "y": 28,
            "w": 6,
            "h": 8,
            "content": {
                "title": "經濟數據"
            }
        }
    ]


def get_default_profile_theme() -> dict[str, Any]:
    """取得預設的主題設定（優先讀取 @patricksu 設定檔）。"""
    try:
        init_db()
        with _lock:
            conn = get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT theme_config, layout_widgets FROM user_profiles WHERE LOWER(username) = 'patricksu';")
                row = cursor.fetchone()
                if row and row["theme_config"]:
                    cfg = json.loads(row["theme_config"])
                    try:
                        raw_widgets = json.loads(row["layout_widgets"]) if row["layout_widgets"] else []
                    except Exception:
                        raw_widgets = []
                    if isinstance(cfg, dict):
                        migrated_cfg, _ = migrate_profile_grid_units(cfg, raw_widgets)
                        return migrated_cfg
            finally:
                conn.close()
    except Exception:
        pass

    return {
        "theme_id": "sky",
        "glow_color": "#7dd3fc",
        "card_radius": "16px",
        "bg_style": "default",
        "grid_cell_height": PROFILE_GRID_CELL_HEIGHT,
        "section_splits": [8],
        "section_splits_x": ["6_0"]
    }


def get_user_profile_by_username(username: str) -> Optional[dict[str, Any]]:
    """根據 Discord 使用者名稱查詢個人檔案 (不區分大小寫)。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, username, display_name, avatar_url, bio, theme_config, layout_widgets, updated_at
                FROM user_profiles
                WHERE LOWER(username) = LOWER(?);
                """,
                (username.strip(),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            theme_raw = row["theme_config"]
            layout_raw = row["layout_widgets"]

            try:
                theme_config = json.loads(theme_raw) if theme_raw else get_default_profile_theme()
            except Exception:
                theme_config = get_default_profile_theme()

            try:
                layout_widgets = json.loads(layout_raw) if layout_raw else []
            except Exception:
                layout_widgets = []

            theme_config, layout_widgets = migrate_profile_grid_units(theme_config, layout_widgets)

            return {
                "user_id": str(row["user_id"]),
                "username": str(row["username"]),
                "display_name": str(row["display_name"] or row["username"]),
                "avatar_url": str(row["avatar_url"] or "/static/logo.png"),
                "bio": str(row["bio"] or ""),
                "theme_config": theme_config,
                "layout_widgets": layout_widgets,
                "updated_at": str(row["updated_at"] or ""),
            }
        finally:
            conn.close()


def get_user_profile_by_user_id(user_id: str) -> Optional[dict[str, Any]]:
    """根據 Discord User ID 查詢個人檔案。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, username, display_name, avatar_url, bio, theme_config, layout_widgets, updated_at
                FROM user_profiles
                WHERE user_id = ?;
                """,
                (str(user_id).strip(),),
            )
            row = cursor.fetchone()
            if not row:
                return None

            theme_raw = row["theme_config"]
            layout_raw = row["layout_widgets"]

            try:
                theme_config = json.loads(theme_raw) if theme_raw else get_default_profile_theme()
            except Exception:
                theme_config = get_default_profile_theme()

            try:
                layout_widgets = json.loads(layout_raw) if layout_raw else []
            except Exception:
                layout_widgets = []

            theme_config, layout_widgets = migrate_profile_grid_units(theme_config, layout_widgets)

            return {
                "user_id": str(row["user_id"]),
                "username": str(row["username"]),
                "display_name": str(row["display_name"] or row["username"]),
                "avatar_url": str(row["avatar_url"] or "/static/logo.png"),
                "bio": str(row["bio"] or ""),
                "theme_config": theme_config,
                "layout_widgets": layout_widgets,
                "updated_at": str(row["updated_at"] or ""),
            }
        finally:
            conn.close()


def upsert_user_profile(
    user_id: str,
    username: str,
    display_name: str,
    avatar_url: str,
    bio: str,
    theme_config: dict[str, Any] | str,
    layout_widgets: list[dict[str, Any]] | str,
) -> bool:
    """新增或更新使用者 Profile 資料。"""
    init_db()
    theme_str = json.dumps(theme_config, ensure_ascii=False) if isinstance(theme_config, dict) else str(theme_config)
    layout_str = json.dumps(layout_widgets, ensure_ascii=False) if isinstance(layout_widgets, list) else str(layout_widgets)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_profiles (user_id, username, display_name, avatar_url, bio, theme_config, layout_widgets, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    display_name = excluded.display_name,
                    avatar_url = excluded.avatar_url,
                    bio = excluded.bio,
                    theme_config = excluded.theme_config,
                    layout_widgets = excluded.layout_widgets,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (
                    str(user_id).strip(),
                    username.strip(),
                    display_name.strip(),
                    avatar_url.strip(),
                    bio.strip(),
                    theme_str,
                    layout_str,
                ),
            )
            conn.commit()
            return True
        except Exception as exc:
            print(f"❌ upsert_user_profile 失敗: {exc}")
            return False
        finally:
            conn.close()


def seed_default_profile(
    username: str,
    user_id: Optional[str] = None,
    display_name: Optional[str] = None,
    avatar_url: Optional[str] = None,
    bio: Optional[str] = None,
) -> dict[str, Any]:
    """建立並寫入預設示範 Profile 種子資料，回傳完整的 profile 物件。"""
    clean_user = username.strip().lstrip('@')
    target_uid = str(user_id).strip() if user_id else f"dev_user_{clean_user.lower()}"
    target_display = display_name or (f"Patrick Su (炙彗)" if clean_user.lower() == "patricksu" else clean_user)
    target_avatar = avatar_url or "/static/logo.png"
    target_bio = bio or ("熱愛開源開發與社群建造。正在打造次世代 Discord 機器人！" if clean_user.lower() == "patricksu" else "這是我的專屬個人檔案主頁。")

    default_theme = get_default_profile_theme()
    default_widgets = get_default_profile_widgets(clean_user, target_display, avatar_url=target_avatar)

    upsert_user_profile(
        user_id=target_uid,
        username=clean_user,
        display_name=target_display,
        avatar_url=target_avatar,
        bio=target_bio,
        theme_config=default_theme,
        layout_widgets=default_widgets,
    )
    return {
        "user_id": target_uid,
        "username": clean_user,
        "display_name": target_display,
        "avatar_url": target_avatar,
        "bio": target_bio,
        "theme_config": default_theme,
        "layout_widgets": default_widgets,
        "updated_at": "剛剛",
    }


def get_profile_economy_data(user_id: Any, owner_id: Optional[Any] = None) -> dict[str, Any]:
    """查詢使用者的機器人經濟系統數據。
    若尚未於 economy_users 建立紀錄，回傳真實的零值與空狀態標記（不再顯示假模擬數據）；
    機器人擁有者 (Bot Owner) 不參與金幣富豪排行，且排除於其他玩家的名次計算之外。
    """
    numeric_id: Optional[int] = None
    try:
        numeric_id = int(user_id)
    except (ValueError, TypeError):
        numeric_id = None

    resolved_owner_id: Optional[int] = None
    raw_owner = owner_id or os.getenv("DISCORD_OWNER_ID") or os.getenv("OWNER_ID")
    if raw_owner:
        try:
            resolved_owner_id = int(str(raw_owner).strip())
        except (ValueError, TypeError):
            resolved_owner_id = None
    if resolved_owner_id is None:
        resolved_owner_id = 941935836189065236

    is_owner_account = (
        (numeric_id is not None and resolved_owner_id is not None and numeric_id == resolved_owner_id)
        or is_profile_admin(user_id)
    )

    if numeric_id is not None:
        init_db()
        try:
            row = None
            with _lock:
                conn = get_connection()
                try:
                    cursor = conn.cursor()
                    cursor.execute(
                        "SELECT balance, daily_streak, total_earned FROM economy_users WHERE user_id = ?;",
                        (numeric_id,),
                    )
                    row = cursor.fetchone()
                finally:
                    conn.close()

            if row is not None:
                if is_owner_account:
                    rank_str = "不參與排行"
                else:
                    rank_str = "未上榜"
                    try:
                        _, rank_info = get_economy_leaderboard(
                            limit=10,
                            user_id=numeric_id,
                            exclude_user_id=resolved_owner_id,
                        )
                        if rank_info and rank_info.get("rank") is not None:
                            rank_str = f"第 {rank_info['rank']} 名"
                    except Exception:
                        pass

                return {
                    "balance": int(row["balance"] or 0),
                    "daily_streak": int(row["daily_streak"] or 0),
                    "total_earned": int(row["total_earned"] or 0),
                    "gold_rank": rank_str,
                    "has_data": True,
                    "is_mock": False,
                }
        except Exception as exc:
            print(f"⚠️ 讀取經濟數據失敗，改用空狀態預設值: {exc}")

    # 尚未擁有經濟紀錄（或非真實 Discord ID）：回傳真實 0 值與空狀態標記
    return {
        "balance": 0,
        "daily_streak": 0,
        "total_earned": 0,
        "gold_rank": "不參與排行" if is_owner_account else "暫無排名",
        "has_data": False,
        "is_mock": False,
    }


# ==============================================================================
# 個人 Profile 編輯權限與支援單據模組
# ==============================================================================

def is_profile_admin(user_id: Any) -> bool:
    """檢查指定使用者是否為機器人擁有者或全域管理員。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()
    if str_uid in ("dev_user_patricksu", "dev_user_chienjungsu", "941935836189065236", "1477930950288478262"):
        return True

    # 檢查環境變數中的 owner_id
    owner_id = os.getenv("DISCORD_OWNER_ID") or os.getenv("OWNER_ID")
    if owner_id and str_uid == str(owner_id).strip():
        return True

    # 檢查 ADMIN_USER_IDS
    admin_ids = os.getenv("ADMIN_USER_IDS", "").split(",")
    for aid in admin_ids:
        if aid.strip() and str_uid == aid.strip():
            return True

    return False


_TZ_UTC8 = datetime.timezone(datetime.timedelta(hours=8))


def format_timestamp_utc8(raw_ts: Any) -> str:
    """將資料庫中的 UTC 時間戳或 Unix 秒數轉換為 UTC+8 標準顯示格式。"""
    if raw_ts is None or raw_ts == "":
        return ""
    if isinstance(raw_ts, (int, float)):
        return datetime.datetime.fromtimestamp(float(raw_ts), tz=datetime.timezone.utc).astimezone(_TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
    s = str(raw_ts).strip()
    if not s or s == "剛剛":
        return s
    # 純數字 Unix 時間戳字串
    try:
        if s.replace(".", "", 1).isdigit():
            return datetime.datetime.fromtimestamp(float(s), tz=datetime.timezone.utc).astimezone(_TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError):
        pass
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            return dt.astimezone(_TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
        # SQLite CURRENT_TIMESTAMP 預設儲存無時區標記之 UTC 時間（含時分秒）；純日期保留原樣
        if len(s) > 10 and ":" in s:
            return dt.replace(tzinfo=datetime.timezone.utc).astimezone(_TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
        return s
    except ValueError:
        pass
    clean_ts = s.split(".")[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.datetime.strptime(clean_ts, fmt).replace(tzinfo=datetime.timezone.utc)
            return dt.astimezone(_TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return s


def has_profile_permission(user_id: Any) -> bool:
    """檢查指定使用者是否擁有個人主頁編輯權限（管理者預設擁有，其餘需在授權表；被封鎖者一律禁止）。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()

    # 被封鎖的使用者一律不得編輯個人主頁
    if is_user_blocked(str_uid):
        return False

    # 管理者預設擁有編輯權限
    if is_profile_admin(str_uid):
        return True

    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM profile_permissions WHERE user_id = ?;", (str_uid,))
            return cursor.fetchone() is not None
        finally:
            conn.close()


def grant_profile_permission(user_id: str, granted_by: str = "owner", note: str = "") -> bool:
    """發放個人檔案編輯權限予指定 Discord ID。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO profile_permissions (user_id, granted_by, note, created_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    granted_by = excluded.granted_by,
                    note = excluded.note,
                    created_at = CURRENT_TIMESTAMP;
                """,
                (str_uid, str(granted_by).strip(), str(note).strip())
            )
            conn.commit()
            return True
        except Exception as exc:
            print(f"[ERROR] grant_profile_permission 失敗: {exc}")
            return False
        finally:
            conn.close()


def revoke_profile_permission(user_id: str) -> bool:
    """撤銷指定 Discord ID 的個人檔案編輯權限。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM profile_permissions WHERE user_id = ?;", (str_uid,))
            conn.commit()
            return True
        except Exception as exc:
            print(f"[ERROR] revoke_profile_permission 失敗: {exc}")
            return False
        finally:
            conn.close()


def get_all_profile_permissions() -> list[dict[str, Any]]:
    """取得所有已授權個人主頁編輯之名單，附加已儲存或申請時的使用者名稱以便一鍵造訪。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT p.user_id, p.granted_by, p.note, p.created_at,
                       CASE WHEN u.user_id IS NOT NULL THEN 1 ELSE 0 END AS has_profile,
                       COALESCE(u.username, (
                           SELECT s.username FROM support_tickets s 
                           WHERE s.user_id = p.user_id 
                           ORDER BY s.id DESC LIMIT 1
                       )) AS username,
                       COALESCE(u.display_name, (
                           SELECT s.display_name FROM support_tickets s 
                           WHERE s.user_id = p.user_id 
                           ORDER BY s.id DESC LIMIT 1
                       )) AS display_name
                FROM profile_permissions p
                LEFT JOIN user_profiles u ON p.user_id = u.user_id
                ORDER BY p.created_at DESC;
                """
            )
            rows = cursor.fetchall()
            return [
                {
                    "user_id": str(r["user_id"]),
                    "granted_by": str(r["granted_by"] or ""),
                    "note": str(r["note"] or ""),
                    "created_at": format_timestamp_utc8(r["created_at"]),
                    "username": str(r["username"] or ""),
                    "display_name": str(r["display_name"] or ""),
                    "has_profile": bool(r["has_profile"]),
                }
                for r in rows
            ]
        finally:
            conn.close()


def is_user_blocked(user_id: Any) -> bool:
    """檢查指定使用者是否已被系統管理員手動封鎖（黑名單）。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM blocked_users WHERE user_id = ?;", (str_uid,))
            return cursor.fetchone() is not None
        finally:
            conn.close()


def block_user(user_id: str, reason: str = "", blocked_by: str = "owner") -> bool:
    """手動將指定 Discord ID 列入全域封鎖黑名單，並同步撤銷其個人檔案權限。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO blocked_users (user_id, reason, blocked_by, created_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    reason = excluded.reason,
                    blocked_by = excluded.blocked_by,
                    created_at = CURRENT_TIMESTAMP;
                """,
                (str_uid, str(reason).strip(), str(blocked_by).strip())
            )
            # 同步撤銷個人主頁編輯權限
            cursor.execute("DELETE FROM profile_permissions WHERE user_id = ?;", (str_uid,))
            conn.commit()
            return True
        except Exception as exc:
            print(f"[ERROR] block_user 失敗: {exc}")
            return False
        finally:
            conn.close()


def unblock_user(user_id: str) -> bool:
    """將特定使用者移出封鎖黑名單。"""
    if not user_id:
        return False
    str_uid = str(user_id).strip()
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM blocked_users WHERE user_id = ?;", (str_uid,))
            conn.commit()
            return True
        except Exception as exc:
            print(f"[ERROR] unblock_user 失敗: {exc}")
            return False
        finally:
            conn.close()


def get_blocked_users() -> list[dict[str, Any]]:
    """取得所有被手動封鎖的使用者名單。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT b.user_id, b.reason, b.blocked_by, b.created_at,
                       COALESCE(u.username, (
                           SELECT s.username FROM support_tickets s 
                           WHERE s.user_id = b.user_id 
                           ORDER BY s.id DESC LIMIT 1
                       )) AS username,
                       COALESCE(u.display_name, (
                           SELECT s.display_name FROM support_tickets s 
                           WHERE s.user_id = b.user_id 
                           ORDER BY s.id DESC LIMIT 1
                       )) AS display_name
                FROM blocked_users b
                LEFT JOIN user_profiles u ON b.user_id = u.user_id
                ORDER BY b.created_at DESC;
                """
            )
            rows = cursor.fetchall()
            return [
                {
                    "user_id": str(r["user_id"]),
                    "reason": str(r["reason"] or ""),
                    "blocked_by": str(r["blocked_by"] or "owner"),
                    "created_at": format_timestamp_utc8(r["created_at"]),
                    "username": str(r["username"] or ""),
                    "display_name": str(r["display_name"] or ""),
                }
                for r in rows
            ]
        finally:
            conn.close()


def get_profile_request_cooldown(user_id: str) -> tuple[bool, int]:
    """檢查使用者申請個人主頁的 30 天冷卻限制。
    每位使用者每 30 天僅能提交一次 'profile_request' 申請。
    回傳 (is_allowed: bool, remaining_days: int)。
    """
    if not user_id:
        return True, 0
    str_uid = str(user_id).strip()
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT created_at FROM support_tickets
                WHERE user_id = ? AND category = 'profile_request'
                ORDER BY id DESC LIMIT 1;
                """,
                (str_uid,)
            )
            row = cursor.fetchone()
            if not row or not row["created_at"]:
                return True, 0

            raw_ts = str(row["created_at"]).strip()
            # 支援 SQLite CURRENT_TIMESTAMP "YYYY-MM-DD HH:MM:SS" 或 ISO 格式
            clean_ts = raw_ts.split('.')[0]
            dt = None
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
                try:
                    dt = datetime.datetime.strptime(clean_ts, fmt)
                    break
                except ValueError:
                    continue

            if not dt:
                return True, 0

            # SQLite CURRENT_TIMESTAMP 儲存 UTC 時間
            now_utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
            diff = now_utc - dt
            elapsed_days = diff.total_seconds() / 86400.0
            if elapsed_days < 30.0:
                remaining_days = int(math.ceil(30.0 - elapsed_days))
                return False, max(1, remaining_days)
            return True, 0
        except Exception as exc:
            print(f"[WARN] get_profile_request_cooldown 發生錯誤: {exc}")
            return True, 0
        finally:
            conn.close()


def create_support_ticket(
    user_id: str,
    username: str,
    display_name: str,
    category: str,
    reason: str
) -> int:
    """建立新的服務支援或個人檔案申請單據，回傳新產生的 Ticket ID。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO support_tickets (user_id, username, display_name, category, reason, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'pending', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
                """,
                (str(user_id).strip(), str(username).strip(), str(display_name).strip(), str(category).strip(), str(reason).strip())
            )
            conn.commit()
            return cursor.lastrowid or 0
        except Exception as exc:
            print(f"[ERROR] create_support_ticket 失敗: {exc}")
            return 0
        finally:
            conn.close()


def get_support_tickets(category: Optional[str] = None) -> list[dict[str, Any]]:
    """取得支援單據列表（可依分類篩選，例如 'profile_request'）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            if category:
                cursor.execute(
                    "SELECT id, user_id, username, display_name, category, reason, status, admin_note, created_at, updated_at "
                    "FROM support_tickets WHERE category = ? ORDER BY id DESC;",
                    (category.strip(),)
                )
            else:
                cursor.execute(
                    "SELECT id, user_id, username, display_name, category, reason, status, admin_note, created_at, updated_at "
                    "FROM support_tickets ORDER BY id DESC;"
                )
            rows = cursor.fetchall()
            return [
                {
                    "id": r["id"],
                    "user_id": str(r["user_id"]),
                    "username": str(r["username"]),
                    "display_name": str(r["display_name"] or r["username"]),
                    "category": str(r["category"]),
                    "reason": str(r["reason"] or ""),
                    "status": str(r["status"] or "pending"),
                    "admin_note": str(r["admin_note"] or ""),
                    "created_at": format_timestamp_utc8(r["created_at"]),
                    "updated_at": format_timestamp_utc8(r["updated_at"])
                }
                for r in rows
            ]
        finally:
            conn.close()


def update_support_ticket_status(ticket_id: int, status: str, admin_note: str = "") -> bool:
    """更新支援單據狀態（如 'authorized', 'rejected', 'resolved'）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE support_tickets
                SET status = ?, admin_note = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (str(status).strip(), str(admin_note).strip(), int(ticket_id))
            )
            conn.commit()
            return cursor.rowcount > 0
        except Exception as exc:
            print(f"[ERROR] update_support_ticket_status 失敗: {exc}")
            return False
        finally:
            conn.close()


# ==============================================================================
# 個人檔案瀏覽次數 (CSV + SQLite 雙重持久化與純 SVG 向量走勢作圖)
# ==============================================================================

PROFILE_VIEWS_CSV = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "profile_views.csv")


def init_profile_views_tables():
    """初始化瀏覽次數資料表與 CSV 儲存檔案。"""
    global _profile_views_initialized
    if _profile_views_initialized and os.path.exists(PROFILE_VIEWS_CSV):
        return
    init_db()
    with _lock:
        if _profile_views_initialized and os.path.exists(PROFILE_VIEWS_CSV):
            return
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS profile_views (
                    username TEXT PRIMARY KEY,
                    total_views INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS profile_daily_views (
                    username TEXT NOT NULL,
                    view_date TEXT NOT NULL,
                    views INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (username, view_date)
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

        try:
            os.makedirs(os.path.dirname(PROFILE_VIEWS_CSV), exist_ok=True)
            if not os.path.exists(PROFILE_VIEWS_CSV):
                with open(PROFILE_VIEWS_CSV, "w", encoding="utf-8", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(["date", "username", "views"])
            _profile_views_initialized = True
        except Exception as exc:
            print(f"[WARN] 初始化 profile_views.csv 失敗: {exc}")


def _sync_profile_views_csv(today_str: str, clean_username: str, today_views: int):
    """在背景安全同步 data/profile_views.csv，不阻塞 HTTP 請求回應。"""
    with _csv_lock:
        try:
            csv_rows = []
            found = False
            if os.path.exists(PROFILE_VIEWS_CSV):
                with open(PROFILE_VIEWS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.reader(f)
                    next(reader, None)
                    for r in reader:
                        if len(r) >= 3:
                            d_col, u_col, v_col = r[0].strip(), r[1].strip().lower(), r[2].strip()
                            if d_col == today_str and u_col == clean_username:
                                csv_rows.append([d_col, u_col, str(today_views)])
                                found = True
                            else:
                                csv_rows.append([d_col, u_col, v_col])
            if not found:
                csv_rows.append([today_str, clean_username, str(today_views)])

            with open(PROFILE_VIEWS_CSV, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["date", "username", "views"])
                writer.writerows(csv_rows)
        except Exception as exc:
            print(f"[WARN] 寫入 profile_views.csv 失敗: {exc}")


def record_profile_view(username: str, increment: bool = True) -> dict[str, Any]:
    """紀錄並取得個人檔案瀏覽次數與 SVG 趨勢走勢圖。
    同時儲存至 SQLite 資料庫與 data/profile_views.csv，支援 CSV 驅動作圖。
    """
    clean_username = username.strip().lower()
    if not clean_username:
        return {"total_views": 1, "sparkline_d": "M 36 17 Q 52 13, 68 10", "trend": [1]}

    init_profile_views_tables()
    today_date = datetime.date.today()
    today_str = today_date.isoformat()
    start_date_str = (today_date - datetime.timedelta(days=6)).isoformat()

    total_views = 0
    today_views = 0
    trend_vals = []

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            if increment:
                # 累加總次數
                cursor.execute(
                    """
                    INSERT INTO profile_views (username, total_views, updated_at)
                    VALUES (?, 1, CURRENT_TIMESTAMP)
                    ON CONFLICT(username) DO UPDATE SET
                        total_views = total_views + 1,
                        updated_at = CURRENT_TIMESTAMP;
                    """,
                    (clean_username,),
                )
                # 累加每日次數
                cursor.execute(
                    """
                    INSERT INTO profile_daily_views (username, view_date, views)
                    VALUES (?, ?, 1)
                    ON CONFLICT(username, view_date) DO UPDATE SET
                        views = views + 1;
                    """,
                    (clean_username, today_str),
                )
                conn.commit()

            cursor.execute("SELECT total_views FROM profile_views WHERE username = ?;", (clean_username,))
            row = cursor.fetchone()
            total_views = int(row["total_views"]) if row else 1

            # 單次查詢取得最近 7 天每日瀏覽數據（取代原本 7 次迴圈查詢與二次開關連線）
            cursor.execute(
                "SELECT view_date, views FROM profile_daily_views WHERE username = ? AND view_date >= ?;",
                (clean_username, start_date_str),
            )
            daily_map = {str(r["view_date"]): int(r["views"]) for r in cursor.fetchall()}
            today_views = daily_map.get(today_str, 1)
            for i in range(6, -1, -1):
                past_date = (today_date - datetime.timedelta(days=i)).isoformat()
                trend_vals.append(daily_map.get(past_date, 0))
        finally:
            conn.close()

    # 若有累增瀏覽數，透過背景執行緒更新 CSV，避免磁碟 I/O 阻塞頁面載入
    if increment:
        threading.Thread(
            target=_sync_profile_views_csv,
            args=(today_str, clean_username, today_views),
            daemon=True,
        ).start()

    # 若為剛建立帳號或今日初次瀏覽，補底維持曲線美感
    if not any(trend_vals):
        trend_vals[-1] = max(1, total_views)

    min_v = min(trend_vals)
    max_v = max(trend_vals)
    points = []
    for i, v in enumerate(trend_vals):
        x = round(36 + i * 5.33, 1)
        if max_v == min_v:
            y = 15.0
        else:
            y = round(21.0 - ((v - min_v) / (max_v - min_v)) * 11.0, 1)
        points.append(f"{x} {y}")

    sparkline_d = "M " + " L ".join(points)

    return {
        "total_views": total_views,
        "sparkline_d": sparkline_d,
        "trend": trend_vals,
    }


# ==============================================================================
# 限時訊息 (Temp Messages) 持久化排程 API
# ==============================================================================

def _ensure_temp_messages_table(cursor: sqlite3.Cursor) -> None:
    """確保 temp_messages 資料表已存在（支援熱重載時免重啟直接建表）。"""
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS temp_messages (
            message_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            guild_id TEXT,
            author_id INTEGER NOT NULL,
            expire_at REAL NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_temp_messages_expire_at ON temp_messages (expire_at);")


def add_temp_message(
    message_id: int,
    channel_id: int,
    guild_id: Optional[str | int],
    author_id: int,
    expire_at: float,
    created_at: Optional[float] = None,
) -> None:
    """新增一筆待自動刪除的限時訊息紀錄。"""
    init_db()
    now_ts = float(created_at if created_at is not None else time.time())
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_temp_messages_table(cursor)
            cursor.execute(
                """
                INSERT OR REPLACE INTO temp_messages
                    (message_id, channel_id, guild_id, author_id, expire_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    int(message_id),
                    int(channel_id),
                    str(guild_id) if guild_id is not None else None,
                    int(author_id),
                    float(expire_at),
                    now_ts,
                ),
            )
            conn.commit()
        finally:
            conn.close()


def remove_temp_message(message_id: int) -> None:
    """從資料庫中移除已刪除或失效的限時訊息紀錄。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_temp_messages_table(cursor)
            cursor.execute("DELETE FROM temp_messages WHERE message_id = ?;", (int(message_id),))
            conn.commit()
        finally:
            conn.close()


def load_temp_messages() -> list[dict[str, Any]]:
    """讀取所有尚未刪除的限時訊息紀錄（依到期時間由早到晚排序）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_temp_messages_table(cursor)
            cursor.execute(
                """
                SELECT message_id, channel_id, guild_id, author_id, expire_at, created_at
                FROM temp_messages
                ORDER BY expire_at ASC;
                """
            )
            return [
                {
                    "message_id": int(r["message_id"]),
                    "channel_id": int(r["channel_id"]),
                    "guild_id": r["guild_id"],
                    "author_id": int(r["author_id"]),
                    "expire_at": float(r["expire_at"]),
                    "created_at": float(r["created_at"]),
                }
                for r in cursor.fetchall()
            ]
        finally:
            conn.close()


# ==============================================================================
# 用戶個人音樂歌單 (User Music Playlists) SQLite 資料存取層
# ==============================================================================
import secrets as _secrets
import string as _string

PLAYLIST_MAX_TRACKS = 500
_SHARE_CODE_LETTERS = _string.ascii_uppercase
_SHARE_CODE_DIGITS = _string.digits
_SHARE_CODE_ALPHANUM = _SHARE_CODE_LETTERS + _SHARE_CODE_DIGITS


def is_live_track_data(t: Any) -> bool:
    """判斷曲目資料是否為直播串流（直播串流不可存入個人歌單）。"""
    if not isinstance(t, dict):
        return False
    if bool(t.get("_is_live_stream", False)) or bool(t.get("is_stream", False)):
        return True
    if not bool(t.get("is_seekable", True)):
        return True
    length = t.get("length", None)
    if length is not None:
        try:
            val = int(length)
            if val >= 86_400_000:  # 超過 24 小時視為長直播串流
                return True
        except (ValueError, TypeError):
            pass
    return False


def _ensure_playlist_tables(cursor: sqlite3.Cursor) -> None:
    """確保歌單相關資料表已存在（支援模組熱重載免重啟建表）。"""
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_playlists (
            user_id TEXT PRIMARY KEY,
            owner_name TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            is_public INTEGER NOT NULL DEFAULT 0,
            share_code TEXT UNIQUE NOT NULL,
            tracks_json TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_user_playlists_share_code ON user_playlists (share_code);")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_playlists_public ON user_playlists (is_public);")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_saved_playlists (
            user_id TEXT NOT NULL,
            owner_user_id TEXT NOT NULL,
            saved_share_code TEXT NOT NULL,
            saved_at REAL NOT NULL,
            PRIMARY KEY (user_id, owner_user_id)
        );
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_saved_playlists_user ON user_saved_playlists (user_id);")


def _generate_unique_share_code(cursor: sqlite3.Cursor, exclude_code: Optional[str] = None) -> str:
    """產生獨一無二的英數混合 6 碼分享碼（必定同時包含英文字母與數字）。"""
    exclude_upper = (exclude_code or "").strip().upper()
    for _ in range(200):
        # 確保至少包含 1 個英文字母與 1 個數字，其餘 4 碼隨機取自英數混合字元集
        chars = [
            _secrets.choice(_SHARE_CODE_LETTERS),
            _secrets.choice(_SHARE_CODE_DIGITS),
            *(_secrets.choice(_SHARE_CODE_ALPHANUM) for _ in range(4)),
        ]
        # Fisher-Yates 洗牌打散位置
        for i in range(len(chars) - 1, 0, -1):
            j = _secrets.randbelow(i + 1)
            chars[i], chars[j] = chars[j], chars[i]
        candidate = "".join(chars)
        if candidate == exclude_upper:
            continue
        cursor.execute("SELECT 1 FROM user_playlists WHERE share_code = ?;", (candidate,))
        if cursor.fetchone() is None:
            return candidate
    raise RuntimeError("無法產生唯一的 6 碼分享碼，請稍後再試。")


def _normalize_playlist_track(raw: dict[str, Any]) -> dict[str, Any]:
    """正規化單首曲目字典結構，確保序列化至 SQLite 的欄位乾淨一致。"""
    title = str(raw.get("title") or "未知曲目").strip()[:200] or "未知曲目"
    author = str(raw.get("author") or "未知").strip()[:120] or "未知"
    uri = str(raw.get("uri") or "").strip() or None
    try:
        length = max(0, int(raw.get("length") or 0))
    except (ValueError, TypeError):
        length = 0
    return {
        "title": title,
        "author": author,
        "uri": uri,
        "length": length,
        "encoded": str(raw.get("encoded") or "").strip() or None,
        "identifier": str(raw.get("identifier") or "").strip() or None,
        "source": str(raw.get("source") or "youtube").strip() or "youtube",
        "artwork_url": get_track_artwork(raw),
        "is_stream": bool(raw.get("is_stream", False)),
        "is_seekable": bool(raw.get("is_seekable", True)),
    }


def get_track_artwork(track: Any) -> Optional[str]:
    """從曲目物件或曲目 dict 中提取封面縮圖網址，若缺少則嘗試自動推導（如 YouTube 高畫質封面）。"""
    if track is None:
        return None

    def _get_val(obj: Any, key: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(key)
        return getattr(obj, key, None)

    # 1. 優先讀取現有 artwork 欄位
    for attr in ("artwork", "artwork_url", "artworkUrl", "thumbnail", "image"):
        val = _get_val(track, attr)
        if val and isinstance(val, str) and val.strip().startswith(("http://", "https://")):
            return val.strip()

    # 檢查內部 info dict (Lavalink / wavelink 結構)
    info = _get_val(track, "info")
    if isinstance(info, dict):
        for attr in ("artworkUrl", "artwork", "thumbnail"):
            val = info.get(attr)
            if val and isinstance(val, str) and val.strip().startswith(("http://", "https://")):
                return val.strip()

    # 2. 若為 YouTube 來源或無封面，嘗試從 identifier 或 uri 解析 YouTube 影片 ID
    uri = str(_get_val(track, "uri") or "").strip()
    identifier = str(_get_val(track, "identifier") or "").strip()
    source = str(_get_val(track, "source") or "").lower()

    yt_id = None
    if uri:
        import re
        m = re.search(r'(?:v=|youtu\.be/|shorts/|embed/|live/)([a-zA-Z0-9_-]{11})', uri)
        if m:
            yt_id = m.group(1)

    if not yt_id and identifier and len(identifier) == 11:
        import re
        if re.match(r'^[a-zA-Z0-9_-]{11}$', identifier):
            if source in ("youtube", "ytmsearch", "ytsearch", "unknown", "") or "youtube" in uri.lower() or "youtu" in uri.lower():
                yt_id = identifier

    if yt_id:
        return f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg"

    return None


def _canonicalize_track_url(uri: Any, identifier: Any = None) -> Optional[str]:
    """標準化歌曲網址連結，用於精確比對兩首歌曲連結是否一致。
    依使用者需求：必須歌曲連結一致才判定為重複。
    """
    u = str(uri or "").strip()
    ident = str(identifier or "").strip()
    if ident.lower() in ("none", "null", "unknown"):
        ident = ""

    # 若無 URI 但 identifier 本身是網址，以 identifier 為網址
    if not u and (ident.startswith("http://") or ident.startswith("https://")):
        u = ident

    if not u and not ident:
        return None

    import re
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

    # 1. 檢查 YouTube 影片 ID（支援 watch?v=, youtu.be/, shorts/, embed/, live/）
    yt_match = re.search(r'(?:v=|youtu\.be/|shorts/|embed/|live/)([a-zA-Z0-9_-]+)', u)
    if yt_match:
        return f"https://www.youtube.com/watch?v={yt_match.group(1)}"

    # 2. 檢查 Spotify Track
    sp_match = re.search(r'spotify\.com/track/([a-zA-Z0-9]+)', u)
    if sp_match:
        return f"https://open.spotify.com/track/{sp_match.group(1)}"
    sp_uri_match = re.search(r'spotify:track:([a-zA-Z0-9]+)', u)
    if sp_uri_match:
        return f"https://open.spotify.com/track/{sp_uri_match.group(1)}"

    # 3. 若有 identifier 且 URI 為空或包含 youtube / youtu
    if ident and (not u or 'youtube' in u.lower() or 'youtu' in u.lower()):
        return f"https://www.youtube.com/watch?v={ident}"

    # 4. 一般 URL 連結：標準化協定、網域名稱、路徑，並移除追蹤查詢參數
    if u.startswith("http://") or u.startswith("https://"):
        try:
            parsed = urlparse(u)
            ignored_params = {
                "si", "feature", "utm_source", "utm_medium", "utm_campaign",
                "utm_term", "utm_content", "fbclid", "gclid", "ref", "sp_pass_through"
            }
            query_pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False) if k.lower() not in ignored_params]
            query_pairs.sort(key=lambda x: x[0])
            clean_query = urlencode(query_pairs)
            clean_path = parsed.path.rstrip("/")
            return urlunparse((
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                clean_path,
                "",
                clean_query,
                "",
            ))
        except Exception:
            return u.split("?")[0].rstrip("/").lower()

    if u:
        return u.split("?")[0].rstrip("/").lower()

    if ident:
        return f"ident:{ident.lower()}"

    return None


def are_tracks_duplicate(t1: Any, t2: Any) -> bool:
    """判斷兩首歌曲是否重複（相容 wavelink.Playable 物件與資料庫曲目 dict）。

    比對規則（依使用者需求）：
    必須歌曲連結（URL）一致才判定為重複。
    絕不比對曲名或演出者文字，避免同名不同曲被誤判為重複。
    """
    if t1 is None or t2 is None:
        return False
    if t1 is t2:
        return True

    def get_f(t: Any, attr: str) -> Any:
        if isinstance(t, dict):
            return t.get(attr)
        return getattr(t, attr, None)

    url1 = _canonicalize_track_url(get_f(t1, "uri"), get_f(t1, "identifier"))
    url2 = _canonicalize_track_url(get_f(t2, "uri"), get_f(t2, "identifier"))

    if not url1 or not url2:
        return False

    return url1 == url2


def _row_to_playlist_dict(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    try:
        tracks_raw = json.loads(row["tracks_json"] or "[]")
        if not isinstance(tracks_raw, list):
            tracks_raw = []
    except Exception:
        tracks_raw = []
    tracks = [_normalize_playlist_track(t) for t in tracks_raw if isinstance(t, dict)][:PLAYLIST_MAX_TRACKS]
    return {
        "user_id": str(row["user_id"]),
        "owner_name": str(row["owner_name"] or ""),
        "name": str(row["name"] or "未命名歌單"),
        "is_public": bool(int(row["is_public"] or 0)),
        "share_code": str(row["share_code"] or "").upper(),
        "tracks": tracks,
        "track_count": len(tracks),
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def get_user_playlist(user_id: str | int) -> Optional[dict[str, Any]]:
    """取得指定用戶建立的個人歌單（無歌單時回傳 None）。"""
    init_db()
    uid = str(user_id).strip()
    if not uid:
        return None
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            return _row_to_playlist_dict(cursor.fetchone())
        finally:
            conn.close()


def get_playlist_by_share_code(share_code: str) -> Optional[dict[str, Any]]:
    """透過 6 碼英數分享碼查詢歌單（不分大小寫；無論歌單為公開或私人皆可透過有效分享碼取得）。"""
    init_db()
    code = (share_code or "").strip().upper()
    if len(code) != 6 or not code.isalnum():
        return None
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE UPPER(share_code) = ?;", (code,))
            return _row_to_playlist_dict(cursor.fetchone())
        finally:
            conn.close()


def create_user_playlist(
    user_id: str | int,
    name: str,
    owner_name: str = "",
    is_public: bool = False,
) -> dict[str, Any]:
    """為用戶建立歌單（每位用戶上限 1 個歌單，自動產生獨一無二的 6 碼英數混合分享碼）。"""
    init_db()
    uid = str(user_id).strip()
    clean_name = (name or "").strip()[:50]
    if not clean_name:
        raise ValueError("歌單名稱不可為空。")
    clean_owner = (owner_name or "").strip()[:80]
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT 1 FROM user_playlists WHERE user_id = ?;", (uid,))
            if cursor.fetchone() is not None:
                raise ValueError("每位用戶最多只能建立一個歌單！")
            share_code = _generate_unique_share_code(cursor)
            cursor.execute(
                """
                INSERT INTO user_playlists
                    (user_id, owner_name, name, is_public, share_code, tracks_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, '[]', ?, ?);
                """,
                (uid, clean_owner, clean_name, 1 if is_public else 0, share_code, now, now),
            )
            conn.commit()
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            res = _row_to_playlist_dict(cursor.fetchone())
            assert res is not None
            return res
        finally:
            conn.close()


def update_user_playlist(
    user_id: str | int,
    *,
    name: Optional[str] = None,
    owner_name: Optional[str] = None,
    is_public: Optional[bool] = None,
    tracks: Optional[list[dict[str, Any]]] = None,
) -> Optional[dict[str, Any]]:
    """更新用戶歌單的名稱、公開狀態或曲目清單（曲目上限 500 首，自動過濾直播影片）。"""
    init_db()
    uid = str(user_id).strip()
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            current = _row_to_playlist_dict(cursor.fetchone())
            if current is None:
                return None
            new_name = (name.strip()[:50] if name and name.strip() else current["name"])
            new_owner = (owner_name.strip()[:80] if owner_name is not None and owner_name.strip() else current["owner_name"])
            new_public = (1 if is_public else 0) if is_public is not None else (1 if current["is_public"] else 0)
            if tracks is not None:
                norm_tracks = [
                    _normalize_playlist_track(t)
                    for t in tracks
                    if isinstance(t, dict) and not is_live_track_data(t)
                ][:PLAYLIST_MAX_TRACKS]
            else:
                norm_tracks = current["tracks"]
            tracks_json = json.dumps(norm_tracks, ensure_ascii=False)
            cursor.execute(
                """
                UPDATE user_playlists
                SET name = ?, owner_name = ?, is_public = ?, tracks_json = ?, updated_at = ?
                WHERE user_id = ?;
                """,
                (new_name, new_owner, new_public, tracks_json, now, uid),
            )
            conn.commit()
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            return _row_to_playlist_dict(cursor.fetchone())
        finally:
            conn.close()


def add_tracks_to_user_playlist(
    user_id: str | int,
    new_tracks: list[dict[str, Any]],
    owner_name: Optional[str] = None,
) -> tuple[Optional[dict[str, Any]], int, int, int]:
    """將一或多首歌曲加入用戶歌單（自動檢查並忽略重複歌曲與直播影片，遵守 500 首上限）。
    回傳 (更新後的歌單字典, 實際新增首數, 忽略的重複首數, 因超過 500 首上限而略過的首數)。
    """
    init_db()
    uid = str(user_id).strip()
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            current = _row_to_playlist_dict(cursor.fetchone())
            if current is None:
                return None, 0, 0, len(new_tracks)
            existing = list(current["tracks"])
            # 自動過濾直播串流影片
            valid_incoming = [
                _normalize_playlist_track(t)
                for t in new_tracks
                if isinstance(t, dict) and not is_live_track_data(t)
            ]

            to_add: list[dict[str, Any]] = []
            duplicate_count = 0
            for t in valid_incoming:
                # 檢查是否與歌單內現有歌曲重複，或與同批次先前已排入之新曲目重複
                if any(are_tracks_duplicate(t, ex) for ex in existing) or any(are_tracks_duplicate(t, a) for a in to_add):
                    duplicate_count += 1
                    continue
                to_add.append(t)

            remaining = max(0, PLAYLIST_MAX_TRACKS - len(existing))
            final_to_add = to_add[:remaining]
            overflow_count = max(0, len(to_add) - len(final_to_add))

            if final_to_add:
                existing.extend(final_to_add)
                new_owner = (owner_name.strip()[:80] if owner_name and owner_name.strip() else current["owner_name"])
                cursor.execute(
                    """
                    UPDATE user_playlists
                    SET tracks_json = ?, owner_name = ?, updated_at = ?
                    WHERE user_id = ?;
                    """,
                    (json.dumps(existing, ensure_ascii=False), new_owner, now, uid),
                )
                conn.commit()

            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            return _row_to_playlist_dict(cursor.fetchone()), len(final_to_add), duplicate_count, overflow_count
        finally:
            conn.close()


def remove_track_from_user_playlist(
    user_id: str | int,
    index_0_based: int,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """刪除用戶歌單中指定索引（0-based）的歌曲，回傳 (更新後歌單, 被刪除的歌曲字典)。"""
    init_db()
    uid = str(user_id).strip()
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            current = _row_to_playlist_dict(cursor.fetchone())
            if current is None:
                return None, None
            tracks = list(current["tracks"])
            if index_0_based < 0 or index_0_based >= len(tracks):
                return current, None
            removed = tracks.pop(index_0_based)
            cursor.execute(
                "UPDATE user_playlists SET tracks_json = ?, updated_at = ? WHERE user_id = ?;",
                (json.dumps(tracks, ensure_ascii=False), now, uid),
            )
            conn.commit()
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            return _row_to_playlist_dict(cursor.fetchone()), removed
        finally:
            conn.close()


def reorder_track_in_user_playlist(
    user_id: str | int,
    from_index_0: int,
    to_index_0: int,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """將用戶歌單中第 from_index_0 首移動至 to_index_0（皆為 0-based），回傳 (更新後歌單, 被移動的歌曲字典)。"""
    init_db()
    uid = str(user_id).strip()
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            current = _row_to_playlist_dict(cursor.fetchone())
            if current is None:
                return None, None
            tracks = list(current["tracks"])
            if not tracks or from_index_0 < 0 or from_index_0 >= len(tracks):
                return current, None
            target = max(0, min(len(tracks) - 1, to_index_0))
            item = tracks.pop(from_index_0)
            tracks.insert(target, item)
            cursor.execute(
                "UPDATE user_playlists SET tracks_json = ?, updated_at = ? WHERE user_id = ?;",
                (json.dumps(tracks, ensure_ascii=False), now, uid),
            )
            conn.commit()
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            return _row_to_playlist_dict(cursor.fetchone()), item
        finally:
            conn.close()


def regenerate_user_playlist_share_code(user_id: str | int) -> Optional[dict[str, Any]]:
    """為用戶歌單重新產生獨一無二的 6 碼分享碼，並使舊分享碼（含他人以舊分享碼儲存的綁定）立即失效。"""
    init_db()
    uid = str(user_id).strip()
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            current = _row_to_playlist_dict(cursor.fetchone())
            if current is None:
                return None
            new_code = _generate_unique_share_code(cursor, exclude_code=current["share_code"])
            cursor.execute(
                "UPDATE user_playlists SET share_code = ?, updated_at = ? WHERE user_id = ?;",
                (new_code, now, uid),
            )
            # 清除其他用戶透過舊分享碼儲存的紀錄，確保舊分享碼徹底失效
            cursor.execute("DELETE FROM user_saved_playlists WHERE owner_user_id = ?;", (uid,))
            conn.commit()
            cursor.execute("SELECT * FROM user_playlists WHERE user_id = ?;", (uid,))
            return _row_to_playlist_dict(cursor.fetchone())
        finally:
            conn.close()


def delete_user_playlist(user_id: str | int) -> bool:
    """刪除指定用戶的歌單，並一併清除所有針對該歌單的分享收藏紀錄。"""
    init_db()
    uid = str(user_id).strip()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute("DELETE FROM user_saved_playlists WHERE owner_user_id = ?;", (uid,))
            cursor.execute("DELETE FROM user_playlists WHERE user_id = ?;", (uid,))
            deleted = cursor.rowcount > 0
            conn.commit()
            return deleted
        finally:
            conn.close()


def save_shared_playlist_for_user(
    user_id: str | int,
    owner_user_id: str | int,
    share_code: str,
) -> bool:
    """當用戶使用分享碼播放他人歌單時，自動為該用戶儲存該歌單（下次會直接出現在 /music_play 的 playlist 選單中）。"""
    init_db()
    uid = str(user_id).strip()
    owner_uid = str(owner_user_id).strip()
    code = (share_code or "").strip().upper()
    if not uid or not owner_uid or uid == owner_uid or not code:
        return False
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute(
                """
                INSERT INTO user_saved_playlists (user_id, owner_user_id, saved_share_code, saved_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, owner_user_id) DO UPDATE SET
                    saved_share_code = excluded.saved_share_code,
                    saved_at = excluded.saved_at;
                """,
                (uid, owner_uid, code, now),
            )
            conn.commit()
            return True
        finally:
            conn.close()


def remove_saved_playlist_for_user(user_id: str | int, owner_user_id: str | int) -> bool:
    """移除用戶已收藏的他人分享歌單。"""
    init_db()
    uid = str(user_id).strip()
    owner_uid = str(owner_user_id).strip()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute(
                "DELETE FROM user_saved_playlists WHERE user_id = ? AND owner_user_id = ?;",
                (uid, owner_uid),
            )
            deleted = cursor.rowcount > 0
            conn.commit()
            return deleted
        finally:
            conn.close()


def get_saved_playlists_for_user(user_id: str | int) -> list[dict[str, Any]]:
    """取得用戶透過分享碼自動儲存的所有有效他人歌單（若原歌單已重新產生分享碼或被刪除，自動過濾並清理）。"""
    init_db()
    uid = str(user_id).strip()
    if not uid:
        return []
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            cursor.execute(
                """
                SELECT p.*
                FROM user_saved_playlists s
                JOIN user_playlists p
                  ON p.user_id = s.owner_user_id
                 AND UPPER(p.share_code) = UPPER(s.saved_share_code)
                WHERE s.user_id = ?
                ORDER BY s.saved_at DESC;
                """,
                (uid,),
            )
            rows = cursor.fetchall()
            # 順便清理因對方重新產生分享碼或刪歌單而失效的孤兒紀錄
            cursor.execute(
                """
                DELETE FROM user_saved_playlists
                WHERE user_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM user_playlists p
                      WHERE p.user_id = user_saved_playlists.owner_user_id
                        AND UPPER(p.share_code) = UPPER(user_saved_playlists.saved_share_code)
                  );
                """,
                (uid,),
            )
            if cursor.rowcount > 0:
                conn.commit()
            result = []
            for r in rows:
                d = _row_to_playlist_dict(r)
                if d is not None:
                    result.append(d)
            return result
        finally:
            conn.close()


def get_all_public_playlists(exclude_user_id: Optional[str | int] = None) -> list[dict[str, Any]]:
    """取得所有設為公開（is_public=1）的用戶歌單。"""
    init_db()
    ex_uid = str(exclude_user_id).strip() if exclude_user_id is not None else ""
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_playlist_tables(cursor)
            if ex_uid:
                cursor.execute(
                    "SELECT * FROM user_playlists WHERE is_public = 1 AND user_id != ? ORDER BY updated_at DESC;",
                    (ex_uid,),
                )
            else:
                cursor.execute("SELECT * FROM user_playlists WHERE is_public = 1 ORDER BY updated_at DESC;")
            out = []
            for r in cursor.fetchall():
                d = _row_to_playlist_dict(r)
                if d is not None:
                    out.append(d)
            return out
        finally:
            conn.close()


# ==============================================================================
# 官方歌單 (Official Playlists) SQLite 資料存取層
# 由 Bot 擁有者於 Web 控制面板建立，可建立多個，所有使用者皆可在 /music_play 直接播放
# ==============================================================================
OFFICIAL_PLAYLIST_MAX_COUNT = 50
OFFICIAL_PLAYLIST_NAME_MAX = 50


def _ensure_official_playlist_table(cursor: sqlite3.Cursor) -> None:
    """確保官方歌單資料表已存在（支援模組熱重載免重啟建表）。"""
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS official_playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            tracks_json TEXT NOT NULL DEFAULT '[]',
            created_by TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )


def _row_to_official_playlist_dict(row: sqlite3.Row | None) -> Optional[dict[str, Any]]:
    """將官方歌單資料列轉為與個人歌單相容的 dict（可直接交由音樂模組播放）。"""
    if row is None:
        return None
    try:
        tracks_raw = json.loads(row["tracks_json"] or "[]")
        if not isinstance(tracks_raw, list):
            tracks_raw = []
    except Exception:
        tracks_raw = []
    tracks = [_normalize_playlist_track(t) for t in tracks_raw if isinstance(t, dict)][:PLAYLIST_MAX_TRACKS]
    pid = int(row["id"])
    return {
        "id": pid,
        "is_official": True,
        "user_id": f"official:{pid}",
        "owner_name": "官方",
        "name": str(row["name"] or "未命名歌單"),
        "is_public": True,
        "share_code": "",
        "tracks": tracks,
        "track_count": len(tracks),
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def _parse_official_id(playlist_id: Any) -> Optional[int]:
    try:
        pid = int(str(playlist_id).strip())
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def _fetch_official_row(cursor: sqlite3.Cursor, pid: int) -> Optional[dict[str, Any]]:
    cursor.execute("SELECT * FROM official_playlists WHERE id = ?;", (pid,))
    return _row_to_official_playlist_dict(cursor.fetchone())


def get_official_playlists() -> list[dict[str, Any]]:
    """取得所有官方歌單（依建立順序排列）。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            cursor.execute("SELECT * FROM official_playlists ORDER BY id ASC;")
            out = []
            for r in cursor.fetchall():
                d = _row_to_official_playlist_dict(r)
                if d is not None:
                    out.append(d)
            return out
        finally:
            conn.close()


def get_official_playlist(playlist_id: Any) -> Optional[dict[str, Any]]:
    """依 ID 取得單一官方歌單（不存在時回傳 None）。"""
    pid = _parse_official_id(playlist_id)
    if pid is None:
        return None
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            return _fetch_official_row(cursor, pid)
        finally:
            conn.close()


def create_official_playlist(name: str, created_by: str = "") -> dict[str, Any]:
    """建立官方歌單（名稱不可為空且不可與既有官方歌單重複，總數上限 OFFICIAL_PLAYLIST_MAX_COUNT 個）。"""
    init_db()
    clean_name = (name or "").strip()[:OFFICIAL_PLAYLIST_NAME_MAX]
    if not clean_name:
        raise ValueError("歌單名稱不可為空。")
    now = time.time()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            cursor.execute("SELECT COUNT(*) FROM official_playlists;")
            if int(cursor.fetchone()[0]) >= OFFICIAL_PLAYLIST_MAX_COUNT:
                raise ValueError(f"官方歌單最多只能建立 {OFFICIAL_PLAYLIST_MAX_COUNT} 個！")
            cursor.execute("SELECT 1 FROM official_playlists WHERE LOWER(name) = LOWER(?);", (clean_name,))
            if cursor.fetchone() is not None:
                raise ValueError(f"已存在名稱為「{clean_name}」的官方歌單。")
            cursor.execute(
                """
                INSERT INTO official_playlists (name, tracks_json, created_by, created_at, updated_at)
                VALUES (?, '[]', ?, ?, ?);
                """,
                (clean_name, str(created_by or "")[:80], now, now),
            )
            new_id = int(cursor.lastrowid)
            conn.commit()
            res = _fetch_official_row(cursor, new_id)
            assert res is not None
            return res
        finally:
            conn.close()


def rename_official_playlist(playlist_id: Any, name: str) -> Optional[dict[str, Any]]:
    """重新命名官方歌單（名稱不可為空或與其他官方歌單重複）；歌單不存在時回傳 None。"""
    pid = _parse_official_id(playlist_id)
    if pid is None:
        return None
    clean_name = (name or "").strip()[:OFFICIAL_PLAYLIST_NAME_MAX]
    if not clean_name:
        raise ValueError("歌單名稱不可為空。")
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            if _fetch_official_row(cursor, pid) is None:
                return None
            cursor.execute(
                "SELECT 1 FROM official_playlists WHERE LOWER(name) = LOWER(?) AND id != ?;",
                (clean_name, pid),
            )
            if cursor.fetchone() is not None:
                raise ValueError(f"已存在名稱為「{clean_name}」的官方歌單。")
            cursor.execute(
                "UPDATE official_playlists SET name = ?, updated_at = ? WHERE id = ?;",
                (clean_name, time.time(), pid),
            )
            conn.commit()
            return _fetch_official_row(cursor, pid)
        finally:
            conn.close()


def add_tracks_to_official_playlist(
    playlist_id: Any,
    new_tracks: list[dict[str, Any]],
) -> tuple[Optional[dict[str, Any]], int, int, int]:
    """將歌曲加入官方歌單（自動忽略重複與直播串流，遵守 PLAYLIST_MAX_TRACKS 上限）。
    回傳 (更新後歌單, 實際新增首數, 重複首數, 超過上限略過首數)。
    """
    pid = _parse_official_id(playlist_id)
    if pid is None:
        return None, 0, 0, len(new_tracks)
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            current = _fetch_official_row(cursor, pid)
            if current is None:
                return None, 0, 0, len(new_tracks)
            existing = list(current["tracks"])
            valid_incoming = [
                _normalize_playlist_track(t)
                for t in new_tracks
                if isinstance(t, dict) and not is_live_track_data(t)
            ]
            to_add: list[dict[str, Any]] = []
            duplicate_count = 0
            for t in valid_incoming:
                if any(are_tracks_duplicate(t, ex) for ex in existing) or any(are_tracks_duplicate(t, a) for a in to_add):
                    duplicate_count += 1
                    continue
                to_add.append(t)
            remaining = max(0, PLAYLIST_MAX_TRACKS - len(existing))
            final_to_add = to_add[:remaining]
            overflow_count = max(0, len(to_add) - len(final_to_add))
            if final_to_add:
                existing.extend(final_to_add)
                cursor.execute(
                    "UPDATE official_playlists SET tracks_json = ?, updated_at = ? WHERE id = ?;",
                    (json.dumps(existing, ensure_ascii=False), time.time(), pid),
                )
                conn.commit()
            return _fetch_official_row(cursor, pid), len(final_to_add), duplicate_count, overflow_count
        finally:
            conn.close()


def remove_track_from_official_playlist(
    playlist_id: Any,
    index_0_based: int,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """刪除官方歌單中指定索引（0-based）的歌曲，回傳 (更新後歌單, 被刪除的歌曲)。"""
    pid = _parse_official_id(playlist_id)
    if pid is None:
        return None, None
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            current = _fetch_official_row(cursor, pid)
            if current is None:
                return None, None
            tracks = list(current["tracks"])
            if index_0_based < 0 or index_0_based >= len(tracks):
                return current, None
            removed = tracks.pop(index_0_based)
            cursor.execute(
                "UPDATE official_playlists SET tracks_json = ?, updated_at = ? WHERE id = ?;",
                (json.dumps(tracks, ensure_ascii=False), time.time(), pid),
            )
            conn.commit()
            return _fetch_official_row(cursor, pid), removed
        finally:
            conn.close()


def reorder_track_in_official_playlist(
    playlist_id: Any,
    from_index_0: int,
    to_index_0: int,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """將官方歌單中第 from_index_0 首移動至 to_index_0（皆為 0-based），回傳 (更新後歌單, 被移動的歌曲)。"""
    pid = _parse_official_id(playlist_id)
    if pid is None:
        return None, None
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            current = _fetch_official_row(cursor, pid)
            if current is None:
                return None, None
            tracks = list(current["tracks"])
            if not tracks or from_index_0 < 0 or from_index_0 >= len(tracks):
                return current, None
            target = max(0, min(len(tracks) - 1, to_index_0))
            item = tracks.pop(from_index_0)
            tracks.insert(target, item)
            cursor.execute(
                "UPDATE official_playlists SET tracks_json = ?, updated_at = ? WHERE id = ?;",
                (json.dumps(tracks, ensure_ascii=False), time.time(), pid),
            )
            conn.commit()
            return _fetch_official_row(cursor, pid), item
        finally:
            conn.close()


def delete_official_playlist(playlist_id: Any) -> bool:
    """刪除指定官方歌單。"""
    pid = _parse_official_id(playlist_id)
    if pid is None:
        return False
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_official_playlist_table(cursor)
            cursor.execute("DELETE FROM official_playlists WHERE id = ?;", (pid,))
            deleted = cursor.rowcount > 0
            conn.commit()
            return deleted
        finally:
            conn.close()


# ==============================================================================
# 伺服器成員警告紀錄 (Moderation Warnings) SQLite 資料存取層
# ==============================================================================


def _ensure_moderation_warnings_table(cursor: sqlite3.Cursor) -> None:
    """確保 moderation_warnings 資料表已存在（支援熱重載時免重啟直接建表）。"""
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS moderation_warnings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            moderator_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_moderation_warnings_guild_user "
        "ON moderation_warnings (guild_id, user_id, created_at DESC);"
    )


def add_moderation_warning(
    guild_id: str | int,
    user_id: int,
    moderator_id: int,
    reason: str,
    created_at: Optional[float] = None,
) -> dict[str, Any]:
    """新增一筆伺服器成員警告紀錄，並回傳完整紀錄字典。"""
    init_db()
    gid = str(guild_id).strip()
    clean_reason = (reason or "").strip()[:500]
    if not gid or not clean_reason:
        raise ValueError("guild_id 與 reason 不可為空")
    now_ts = float(created_at if created_at is not None else time.time())

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_moderation_warnings_table(cursor)
            cursor.execute(
                """
                INSERT INTO moderation_warnings (guild_id, user_id, moderator_id, reason, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (gid, int(user_id), int(moderator_id), clean_reason, now_ts),
            )
            warning_id = int(cursor.lastrowid)
            conn.commit()
            return {
                "id": warning_id,
                "guild_id": gid,
                "user_id": int(user_id),
                "moderator_id": int(moderator_id),
                "reason": clean_reason,
                "created_at": now_ts,
            }
        finally:
            conn.close()


def get_moderation_warnings(guild_id: str | int, user_id: int) -> list[dict[str, Any]]:
    """取得指定伺服器成員的所有警告紀錄（依時間由新到舊排序）。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return []

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_moderation_warnings_table(cursor)
            cursor.execute(
                """
                SELECT id, guild_id, user_id, moderator_id, reason, created_at
                FROM moderation_warnings
                WHERE guild_id = ? AND user_id = ?
                ORDER BY created_at DESC, id DESC;
                """,
                (gid, int(user_id)),
            )
            return [
                {
                    "id": int(r["id"]),
                    "guild_id": r["guild_id"],
                    "user_id": int(r["user_id"]),
                    "moderator_id": int(r["moderator_id"]),
                    "reason": r["reason"],
                    "created_at": float(r["created_at"]),
                }
                for r in cursor.fetchall()
            ]
        finally:
            conn.close()


def get_guild_moderation_warnings(
    guild_id: str | int,
    user_id: Optional[int] = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """取得指定伺服器的成員警告紀錄（可選擇依成員篩選，依時間由新到舊排序）。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return []
    safe_limit = max(1, min(500, int(limit)))

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_moderation_warnings_table(cursor)
            if user_id is not None:
                cursor.execute(
                    """
                    SELECT id, guild_id, user_id, moderator_id, reason, created_at
                    FROM moderation_warnings
                    WHERE guild_id = ? AND user_id = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?;
                    """,
                    (gid, int(user_id), safe_limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, guild_id, user_id, moderator_id, reason, created_at
                    FROM moderation_warnings
                    WHERE guild_id = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?;
                    """,
                    (gid, safe_limit),
                )
            return [
                {
                    "id": int(r["id"]),
                    "guild_id": r["guild_id"],
                    "user_id": int(r["user_id"]),
                    "moderator_id": int(r["moderator_id"]),
                    "reason": r["reason"],
                    "created_at": float(r["created_at"]),
                }
                for r in cursor.fetchall()
            ]
        finally:
            conn.close()


def get_moderation_warning_count(guild_id: str | int, user_id: int) -> int:
    """查詢指定伺服器成員目前的警告總數。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return 0

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_moderation_warnings_table(cursor)
            cursor.execute(
                "SELECT COUNT(*) FROM moderation_warnings WHERE guild_id = ? AND user_id = ?;",
                (gid, int(user_id)),
            )
            row = cursor.fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()


def remove_moderation_warning(guild_id: str | int, user_id: int, warning_id: int) -> bool:
    """刪除指定編號的單筆警告紀錄（限定所屬伺服器與目標成員）。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return False

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_moderation_warnings_table(cursor)
            cursor.execute(
                "DELETE FROM moderation_warnings WHERE id = ? AND guild_id = ? AND user_id = ?;",
                (int(warning_id), gid, int(user_id)),
            )
            deleted = cursor.rowcount > 0
            conn.commit()
            return deleted
        finally:
            conn.close()


def clear_moderation_warnings(guild_id: str | int, user_id: int) -> int:
    """清空指定伺服器成員的所有警告紀錄，回傳被刪除的筆數。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return 0

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_moderation_warnings_table(cursor)
            cursor.execute(
                "DELETE FROM moderation_warnings WHERE guild_id = ? AND user_id = ?;",
                (gid, int(user_id)),
            )
            count = int(cursor.rowcount)
            conn.commit()
            return count
        finally:
            conn.close()


# ==============================================================================
# 訊息修改與刪除紀錄設定 (Message History Settings) SQLite 資料存取層
# ==============================================================================


def _ensure_message_history_table(cursor: sqlite3.Cursor) -> None:
    """確保 message_history_settings 資料表已存在（支援熱重載時免重啟直接建表）。"""
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS message_history_settings (
            guild_id TEXT PRIMARY KEY,
            log_channel_id INTEGER,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL DEFAULT 0,
            updated_by INTEGER NOT NULL DEFAULT 0
        );
        """
    )


def _row_to_message_history_dict(row: sqlite3.Row) -> dict[str, Any]:
    """將 SQLite row 轉換為訊息紀錄設定字典。"""
    return {
        "guild_id": str(row["guild_id"]),
        "log_channel_id": int(row["log_channel_id"]) if row["log_channel_id"] is not None else None,
        "enabled": bool(row["enabled"]),
        "updated_at": float(row["updated_at"] or 0.0),
        "updated_by": int(row["updated_by"] or 0),
    }


def load_all_message_history_settings() -> dict[str, dict[str, Any]]:
    """一次讀取所有伺服器的訊息紀錄設定，回傳 `{guild_id: config_dict}`。"""
    init_db()
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_message_history_table(cursor)
            cursor.execute(
                "SELECT guild_id, log_channel_id, enabled, updated_at, updated_by FROM message_history_settings;"
            )
            return {
                str(row["guild_id"]): _row_to_message_history_dict(row)
                for row in cursor.fetchall()
            }
        finally:
            conn.close()


def get_message_history_settings(guild_id: str | int) -> Optional[dict[str, Any]]:
    """取得指定伺服器的訊息紀錄設定；若尚未設定則回傳 None。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return None
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_message_history_table(cursor)
            cursor.execute(
                """
                SELECT guild_id, log_channel_id, enabled, updated_at, updated_by
                FROM message_history_settings
                WHERE guild_id = ?;
                """,
                (gid,),
            )
            row = cursor.fetchone()
            return _row_to_message_history_dict(row) if row is not None else None
        finally:
            conn.close()


def set_message_history_channel(
    guild_id: str | int,
    log_channel_id: int,
    updated_by: int = 0,
    enabled: bool = True,
) -> dict[str, Any]:
    """設定或更新指定伺服器的訊息紀錄頻道，並回傳最新設定字典。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        raise ValueError("guild_id 不可為空")
    now_ts = time.time()
    ch_id = int(log_channel_id)
    en_val = 1 if enabled else 0
    actor_id = int(updated_by or 0)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_message_history_table(cursor)
            cursor.execute(
                """
                INSERT INTO message_history_settings (guild_id, log_channel_id, enabled, updated_at, updated_by)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    log_channel_id = excluded.log_channel_id,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at,
                    updated_by = excluded.updated_by;
                """,
                (gid, ch_id, en_val, now_ts, actor_id),
            )
            conn.commit()
            return {
                "guild_id": gid,
                "log_channel_id": ch_id,
                "enabled": bool(en_val),
                "updated_at": now_ts,
                "updated_by": actor_id,
            }
        finally:
            conn.close()


def disable_message_history(guild_id: str | int, updated_by: int = 0) -> Optional[dict[str, Any]]:
    """停用指定伺服器的訊息紀錄功能（保留原頻道 ID 以便未來直接重新啟用）。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return None
    now_ts = time.time()
    actor_id = int(updated_by or 0)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_message_history_table(cursor)
            cursor.execute(
                """
                UPDATE message_history_settings
                SET enabled = 0, updated_at = ?, updated_by = ?
                WHERE guild_id = ?;
                """,
                (now_ts, actor_id, gid),
            )
            if cursor.rowcount <= 0:
                return None
            conn.commit()
            cursor.execute(
                """
                SELECT guild_id, log_channel_id, enabled, updated_at, updated_by
                FROM message_history_settings
                WHERE guild_id = ?;
                """,
                (gid,),
            )
            row = cursor.fetchone()
            return _row_to_message_history_dict(row) if row is not None else None
        finally:
            conn.close()


# ==============================================================================
# 伺服器專屬機器人檔案設定 (Guild Bot Profiles) SQLite 資料存取層
# ==============================================================================


def _ensure_guild_bot_profiles_table(cursor: sqlite3.Cursor) -> None:
    """確保 guild_bot_profiles 資料表已存在（支援熱重載時免重啟直接建表）。"""
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS guild_bot_profiles (
            guild_id TEXT PRIMARY KEY,
            raw_nickname TEXT NOT NULL DEFAULT '',
            name_font TEXT NOT NULL DEFAULT 'default',
            color_mode TEXT NOT NULL DEFAULT 'default',
            primary_color TEXT NOT NULL DEFAULT '',
            secondary_color TEXT NOT NULL DEFAULT '',
            color_role_id INTEGER,
            color_role_managed_by_panel INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0,
            updated_by INTEGER NOT NULL DEFAULT 0
        );
        """
    )


def _row_to_guild_bot_profile_dict(row: sqlite3.Row) -> dict[str, Any]:
    """將 SQLite row 轉換為伺服器機器人檔案設定字典。"""
    return {
        "guild_id": str(row["guild_id"]),
        "raw_nickname": str(row["raw_nickname"] or ""),
        "name_font": str(row["name_font"] or "default"),
        "color_mode": str(row["color_mode"] or "default"),
        "primary_color": str(row["primary_color"] or ""),
        "secondary_color": str(row["secondary_color"] or ""),
        "color_role_id": int(row["color_role_id"]) if row["color_role_id"] is not None else None,
        "color_role_managed_by_panel": bool(row["color_role_managed_by_panel"]),
        "updated_at": float(row["updated_at"] or 0.0),
        "updated_by": int(row["updated_by"] or 0),
    }


def get_guild_bot_profile(guild_id: str | int) -> Optional[dict[str, Any]]:
    """取得指定伺服器的機器人檔案設定；若尚未設定則回傳 None。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return None
    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_guild_bot_profiles_table(cursor)
            cursor.execute(
                """
                SELECT
                    guild_id, raw_nickname, name_font, color_mode,
                    primary_color, secondary_color, color_role_id,
                    color_role_managed_by_panel, updated_at, updated_by
                FROM guild_bot_profiles
                WHERE guild_id = ?;
                """,
                (gid,),
            )
            row = cursor.fetchone()
            return _row_to_guild_bot_profile_dict(row) if row is not None else None
        finally:
            conn.close()


def save_guild_bot_profile(
    guild_id: str | int,
    data: dict[str, Any],
    updated_by: int = 0,
) -> dict[str, Any]:
    """新增或更新指定伺服器的機器人檔案設定，並回傳最新設定字典。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        raise ValueError("guild_id 不可為空")

    now_ts = time.time()
    raw_nickname = str(data.get("raw_nickname") or "").strip()[:32]
    name_font = str(data.get("name_font") or "default").strip() or "default"
    color_mode = str(data.get("color_mode") or "default").strip() or "default"
    primary_color = str(data.get("primary_color") or "").strip()
    secondary_color = str(data.get("secondary_color") or "").strip()

    raw_role_id = data.get("color_role_id")
    color_role_id: Optional[int]
    if raw_role_id is None or str(raw_role_id).strip() == "":
        color_role_id = None
    else:
        color_role_id = int(raw_role_id)

    managed_by_panel = 1 if data.get("color_role_managed_by_panel") else 0
    actor_id = int(updated_by or 0)

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_guild_bot_profiles_table(cursor)
            cursor.execute(
                """
                INSERT INTO guild_bot_profiles (
                    guild_id, raw_nickname, name_font, color_mode,
                    primary_color, secondary_color, color_role_id,
                    color_role_managed_by_panel, updated_at, updated_by
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    raw_nickname = excluded.raw_nickname,
                    name_font = excluded.name_font,
                    color_mode = excluded.color_mode,
                    primary_color = excluded.primary_color,
                    secondary_color = excluded.secondary_color,
                    color_role_id = excluded.color_role_id,
                    color_role_managed_by_panel = excluded.color_role_managed_by_panel,
                    updated_at = excluded.updated_at,
                    updated_by = excluded.updated_by;
                """,
                (
                    gid,
                    raw_nickname,
                    name_font,
                    color_mode,
                    primary_color,
                    secondary_color,
                    color_role_id,
                    managed_by_panel,
                    now_ts,
                    actor_id,
                ),
            )
            conn.commit()
            return {
                "guild_id": gid,
                "raw_nickname": raw_nickname,
                "name_font": name_font,
                "color_mode": color_mode,
                "primary_color": primary_color,
                "secondary_color": secondary_color,
                "color_role_id": color_role_id,
                "color_role_managed_by_panel": bool(managed_by_panel),
                "updated_at": now_ts,
                "updated_by": actor_id,
            }
        finally:
            conn.close()


def delete_guild_bot_profile(guild_id: str | int) -> bool:
    """刪除指定伺服器的機器人檔案設定紀錄，回傳是否確實刪除資料。"""
    init_db()
    gid = str(guild_id).strip()
    if not gid:
        return False

    with _lock:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _ensure_guild_bot_profiles_table(cursor)
            cursor.execute("DELETE FROM guild_bot_profiles WHERE guild_id = ?;", (gid,))
            deleted = cursor.rowcount > 0
            conn.commit()
            return deleted
        finally:
            conn.close()




