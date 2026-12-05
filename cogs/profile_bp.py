import asyncio
import datetime
import gzip
import json
import os
import re
import struct
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
)

import cogs.database as _db_mod
from cogs.sanitize import redact_secrets
from utils.bot_profile import detect_image_mime, fetch_safe_image_bytes
from cogs.database import (
    get_profile_economy_data,
    get_user_profile_by_user_id,
    get_user_profile_by_username,
    seed_default_profile,
    upsert_user_profile,
    has_profile_permission,
    is_profile_admin,
    create_support_ticket,
    get_support_tickets,
    is_user_blocked,
    get_profile_request_cooldown,
)

profile_bp = Blueprint('profile', __name__)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FONT_SEARCH_DIRS: List[str] = [
    os.path.join(_BASE_DIR, 'static', 'fonts'),
    os.path.join(_BASE_DIR, 'fonts'),
    _BASE_DIR,
]
_FONT_EXT_META: Dict[str, Tuple[str, str]] = {
    '.woff2': ('font/woff2', 'woff2'),
    '.woff': ('font/woff', 'woff'),
    '.ttf': ('font/ttf', 'truetype'),
    '.otf': ('font/otf', 'opentype'),
}
_FONT_PREFERRED_NAMES: Tuple[str, ...] = (
    '851tegaki_zatsu_normal_0883.woff2',
    '851tegaki_zatsu_normal_0883.woff',
    '851tegaki_zatsu_normal_0883.ttf',
    '851tegaki_zatsu_normal_0883.otf',
)
_font_gzip_lock = threading.Lock()


def _is_complete_font_file(file_path: str) -> bool:
    """驗證字體檔案是否為完整且有效的 OpenType / TrueType / WOFF 檔案，避免上傳未完成即被快取。"""
    try:
        st = os.stat(file_path)
    except OSError:
        return False
    file_size = st.st_size
    if file_size <= 1024:
        return False
    try:
        with open(file_path, 'rb') as f:
            head = f.read(12)
            if len(head) < 12:
                return False
            magic = head[:4]
            if magic in (b'wOF2', b'wOFF'):
                declared_len = struct.unpack('>I', head[8:12])[0]
                return 12 <= declared_len <= file_size
            if magic in (b'\x00\x01\x00\x00', b'OTTO', b'true'):
                num_tables = struct.unpack('>H', head[4:6])[0]
                if not (1 <= num_tables <= 64):
                    return False
                dir_bytes = f.read(16 * num_tables)
                if len(dir_bytes) < 16 * num_tables:
                    return False
                for i in range(num_tables):
                    _, _, toff, tlen = struct.unpack('>4sIII', dir_bytes[i * 16:(i + 1) * 16])
                    if toff + tlen > file_size:
                        return False
                return True
    except OSError:
        return False
    return False


def resolve_851_font_asset(search_dirs: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """動態搜尋已上傳且完整的 851 字體檔案（相容 woff2/woff/ttf/otf、大小寫與常見目錄），並回傳版本資訊。"""
    dirs = search_dirs if search_dirs is not None else _FONT_SEARCH_DIRS
    dir_entries: List[Tuple[str, Dict[str, str]]] = []
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        try:
            mapping = {
                name.lower(): name
                for name in os.listdir(d)
                if os.path.isfile(os.path.join(d, name))
            }
            dir_entries.append((d, mapping))
        except OSError:
            continue

    def _build_asset(full_path: str, ext: str) -> Optional[Dict[str, Any]]:
        if not _is_complete_font_file(full_path):
            return None
        try:
            st = os.stat(full_path)
        except OSError:
            return None
        mime, css_fmt = _FONT_EXT_META[ext]
        mtime_int = int(st.st_mtime)
        return {
            'path': full_path,
            'ext': ext,
            'mimetype': mime,
            'css_format': css_fmt,
            'mtime': mtime_int,
            'size': st.st_size,
            'version': f'{mtime_int}-{st.st_size}',
        }

    # 1. 優先精確匹配標準檔名（支援 WOFF2 / WOFF 優先與大小寫相容）
    for pref in _FONT_PREFERRED_NAMES:
        ext = os.path.splitext(pref)[1].lower()
        for d, mapping in dir_entries:
            actual_name = mapping.get(pref)
            if actual_name:
                asset = _build_asset(os.path.join(d, actual_name), ext)
                if asset:
                    return asset

    # 2. 次之掃描含 '851' 的字體檔案（依格式優先順序）
    ext_order = ('.woff2', '.woff', '.ttf', '.otf')
    for target_ext in ext_order:
        for d, mapping in dir_entries:
            candidates = sorted(
                actual_name
                for lower_name, actual_name in mapping.items()
                if '851' in lower_name and os.path.splitext(lower_name)[1] == target_ext
            )
            for actual_name in candidates:
                asset = _build_asset(os.path.join(d, actual_name), target_ext)
                if asset:
                    return asset

    return None


def _get_or_create_gzipped_font(src_path: str, version: str) -> Optional[str]:
    """於系統暫存目錄建立帶版本號的預壓縮字體快取，以低記憶體分塊寫入避免 28MB 字體傳輸逾時或記憶體飆升。"""
    safe_ver = re.sub(r'[^0-9A-Za-z._-]', '_', str(version))
    cache_dir = tempfile.gettempdir()
    target_path = os.path.join(cache_dir, f'ji_profile_font_851_{safe_ver}.gz')

    with _font_gzip_lock:
        try:
            if os.path.isfile(target_path) and os.path.getsize(target_path) > 32:
                return target_path
        except OSError:
            pass

        tmp_path = None
        try:
            # 清理舊版本暫存壓縮檔
            for entry in os.listdir(cache_dir):
                if entry.startswith('ji_profile_font_851_') and entry.endswith('.gz') and entry != os.path.basename(target_path):
                    try:
                        os.remove(os.path.join(cache_dir, entry))
                    except OSError:
                        pass

            fd, tmp_path = tempfile.mkstemp(prefix='.ji_font_851_', suffix='.gz.tmp', dir=cache_dir)
            with os.fdopen(fd, 'wb') as raw_out:
                with gzip.GzipFile(fileobj=raw_out, mode='wb', compresslevel=6) as gz_out:
                    with open(src_path, 'rb') as src_f:
                        while True:
                            chunk = src_f.read(256 * 1024)
                            if not chunk:
                                break
                            gz_out.write(chunk)
            os.replace(tmp_path, target_path)
            tmp_path = None
            return target_path
        except Exception as exc:
            print(f'[WARN] 預壓縮 851 字體失敗: {exc}')
            return None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


# 頭像背景同步冷卻表，減少重複請求與阻塞
_avatar_sync_cooldown: Dict[str, float] = {}


@profile_bp.after_request
def add_no_cache_headers(response):
    """確保個人檔案動態頁面與 API 響應不被快取；但保留圖片代理 (image-proxy) 與字型端點的長效快取標頭。"""
    if request.path == '/api/profile/image-proxy' and response.status_code == 200:
        return response
    if request.path.startswith('/api/profile/font/') and response.status_code in (200, 206, 304):
        return response
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

# ==============================================================================
# 兩階段開發模式開關 (第一階段預設開啟本地免登入測試)
# ==============================================================================
# 當 PROFILE_DEV_MODE 為 True 時：
#   - 無需 Discord OAuth2 登入，直接視為本人擁有者 (is_owner = True)。
#   - 支援 URL 參數 ?role=visitor 或頂部測試列切換至一般訪客視角 (唯讀)。
# 當 PROFILE_DEV_MODE 為 False 時：
#   - 正式部署模式：嚴格檢查 session['user']['id'] == profile.user_id。
# ==============================================================================
PROFILE_DEV_MODE: bool = os.getenv("PROFILE_DEV_MODE", "false").strip().lower() in ("true", "1", "yes")

# 機器人擁有者本人的個人主頁判定（不參與金幣排行、顯示擁有者標記）。
# 名單唯一維護於此，模板改讀 render 時傳入的 is_bot_owner_profile；
# 可用環境變數 PROFILE_OWNER_IDS／PROFILE_OWNER_USERNAMES（逗號分隔）追加帳號，
# DISCORD_OWNER_ID／OWNER_ID 與 bot.owner_id 亦會自動納入。
_DEFAULT_OWNER_PROFILE_IDS = ('941935836189065236', '1477930950288478262', 'dev_user_patricksu', 'dev_user_chienjungsu')
_DEFAULT_OWNER_PROFILE_USERNAMES = ('chienjungsu', 'patricksu')


def _split_env_list(name: str) -> List[str]:
    return [item.strip() for item in (os.getenv(name) or '').split(',') if item.strip()]


def is_bot_owner_profile(user_id: Any, username: Any, bot_owner_id: Any = None) -> bool:
    """判斷該個人主頁是否屬於機器人擁有者本人。"""
    owner_ids = set(_DEFAULT_OWNER_PROFILE_IDS) | set(_split_env_list('PROFILE_OWNER_IDS'))
    for value in (os.getenv('DISCORD_OWNER_ID'), os.getenv('OWNER_ID'), bot_owner_id):
        if value:
            owner_ids.add(str(value).strip())
    owner_usernames = set(_DEFAULT_OWNER_PROFILE_USERNAMES) | {
        name.lower() for name in _split_env_list('PROFILE_OWNER_USERNAMES')
    }
    uid = str(user_id or '').strip()
    uname = str(username or '').strip().lstrip('@').lower()
    return bool((uid and uid in owner_ids) or (uname and uname in owner_usernames))

# 允許的網格卡片類型清單
ALLOWED_WIDGET_TYPES = {
    "profile_header",
    "bot_economy",
    "text_card",
    "social_link",
    "media_embed",
    "divider",
}

# 允許的社群平台
ALLOWED_SOCIAL_PLATFORMS = {
    "discord",
    "github",
    "youtube",
    "twitch",
    "instagram",
    "steam",
    "twitter",
    "threads",
    "spotify",
    "custom",
}


def is_safe_url(url: Optional[str]) -> bool:
    """檢查 URL 是否安全，嚴格防止 javascript: 或 data: 等偽協議 XSS。"""
    if not url:
        return True
    url_clean = url.strip()
    if url_clean.startswith('/') and not url_clean.startswith('//'):
        return True  # 允許相對站內路徑如 /static/logo.png
    lower = url_clean.lower()
    return lower.startswith('http://') or lower.startswith('https://')


def sanitize_text(text: Optional[str], max_len: int = 500) -> str:
    """清理文字並限制最大長度。"""
    if not text:
        return ""
    # 去除前後空白並限制長度，但不做 HTML entity encode，由前端或 Jinja 負責 safe 輸出
    return str(text).strip()[:max_len]


def get_current_profile_user(
    target_username: str,
    target_profile: Optional[dict[str, Any]] = None,
    role_override: Optional[str] = None,
) -> Tuple[Optional[dict[str, Any]], bool]:
    """統一的身分取得與權限判定輔助函式。

    回傳：
        (current_user, is_owner)
    """
    clean_target = target_username.strip().lower()

    if PROFILE_DEV_MODE:
        # 第一階段：本地免登入測試模式
        if role_override == 'visitor':
            # 模擬一般訪客（未登入/唯讀視角）
            return None, False

        # 預設：模擬當前使用者即為該個人檔案之擁有者
        mock_uid = target_profile["user_id"] if target_profile else f"dev_user_{clean_target}"
        user_info = {
            "id": mock_uid,
            "username": clean_target,
            "display_name": target_profile.get("display_name", clean_target) if target_profile else clean_target,
            "is_dev": True,
        }
        return user_info, True

    # 第二階段：正式部署模式（Discord OAuth2 驗證）
    user = session.get('user')
    if not user or not user.get('id'):
        return None, False

    session_user_id = str(user.get('id'))
    if target_profile and target_profile.get('user_id'):
        is_owner = (session_user_id == str(target_profile['user_id']))
    else:
        # 若尚未有 profile，比對使用者名稱
        session_uname = str(user.get('username', '')).lower()
        is_owner = (session_uname == clean_target)

    return user, is_owner


def _resolve_user_profile_auth_and_url(user: Optional[dict]) -> Tuple[bool, str]:
    """判斷登入使用者是否已獲個人檔案授權，並回傳對應個人主頁路徑。"""
    if not user:
        return False, "/profile"
    user_id = str(user.get("id", "")).strip()
    uname = str(user.get("username", "")).strip().lstrip("@").lower()
    existing = get_user_profile_by_user_id(user_id) if user_id else None
    if not existing and uname:
        existing = get_user_profile_by_username(uname)
    authorized = bool(has_profile_permission(user_id) or existing)
    target_uname = str(
        existing.get("username") if existing and existing.get("username") else uname
    ).strip().lower()
    profile_url = f"/profile/@{target_uname}" if target_uname else "/profile"
    return authorized, profile_url


def send_support_dm_to_owner(
    user_id: str,
    username: str,
    display_name: str,
    category: str,
    reason: str,
    ticket_id: int,
):
    """異步發送申請或支援單據通報至 Bot Owner 的 Discord 私訊。"""
    try:
        bot = current_app.config.get('BOT')
    except Exception:
        bot = None

    if not bot or getattr(bot, 'loop', None) is None or not bot.loop.is_running():
        print("[WARN] Bot 尚未啟動或 event loop 未在運行，略過 Owner DM 發送。")
        return

    owner_id = os.getenv('DISCORD_OWNER_ID') or os.getenv('OWNER_ID')
    if not owner_id and getattr(bot, 'owner_id', None):
        owner_id = str(bot.owner_id)

    if not owner_id:
        print("[WARN] 無法獲取 Bot Owner ID，無法發送 DM。")
        return

    async def _send_dm():
        try:
            owner = bot.get_user(int(owner_id))
            if owner is None:
                owner = await bot.fetch_user(int(owner_id))
            if not owner:
                return
            tz_utc8 = datetime.timezone(datetime.timedelta(hours=8))
            time_str = datetime.datetime.now(tz_utc8).strftime("%Y-%m-%d %H:%M:%S") + " (UTC+8)"
            cat_display = "申請個人檔案" if category == "profile_request" else category
            dm_text = (
                f"📝 **【個人檔案建立申請】新提交通知**\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"**單據編號**: `#{ticket_id}`\n"
                f"**申請類別**: {cat_display}\n"
                f"**申請者名稱**: {display_name} (`@{username}`)\n"
                f"**Discord ID**: `{user_id}`\n"
                f"**申請理由 / 內容**:\n{reason}\n"
                f"**提交時間**: `{time_str}`\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"-# 💡 提示：前往網頁管理員設定（Bot Owner 後台）可查看申請詳情並點擊「快捷授權」完成審核！"
            )
            import discord
            from cogs.database import get_panel_url

            view = discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(
                label="🌐 前往管理員後台審核",
                style=discord.ButtonStyle.link,
                url=get_panel_url(owner=True),
            ))
            await owner.send(dm_text, view=view)
            print(f"[INFO] 已成功發送單據 #{ticket_id} 之通報至 Bot Owner DM。")
        except Exception as exc:
            print(f"[WARN] 發送 Owner DM 失敗: {exc}")

    try:
        asyncio.run_coroutine_threadsafe(_send_dm(), bot.loop)
    except Exception as exc:
        print(f"[WARN] run_coroutine_threadsafe 發送 Owner DM 失敗: {exc}")


# ==============================================================================
# 路由定義
# ==============================================================================

@profile_bp.route('/profile')
def profile_root():
    """快捷路由：
    - 未登入用戶：跳出「登入編輯個人檔案」提示頁面
    - 已登入但未授權用戶：跳出「尚未申請個人檔案頁面」提示頁面並附申請按鈕
    - 已授權或已有主頁用戶：自動導向至其專屬個人主頁 /profile/@<username>
    """
    user = session.get('user')
    if not user:
        return render_template(
            'profile_prompt.html',
            state='login_required',
            title='登入編輯個人檔案',
            user=None,
        )

    user_id = str(user.get('id', ''))
    uname = str(user.get('username', '')).strip().lower()

    # 檢查是否擁有編輯權限或已有 profile
    existing = get_user_profile_by_username(uname)
    has_perm = has_profile_permission(user_id)

    if has_perm or existing:
        return redirect(f'/profile/@{uname}')

    return render_template(
        'profile_prompt.html',
        state='not_applied',
        title='尚未申請個人檔案頁面',
        user=user,
    )


@profile_bp.route('/profile/@<username>')
def profile_view(username: str):
    """Bento Grid 網格個人 Profile 頁面。"""
    clean_username = username.strip().lstrip('@').lower()
    logged_user = session.get('user')

    if not clean_username or len(clean_username) > 32:
        return render_template('profile_404.html', username=clean_username or 'unknown', user=logged_user), 404

    role_param = request.args.get('role', '').strip().lower()
    logged_user_id = str(logged_user.get('id', '')) if logged_user else ''
    logged_uname = str(logged_user.get('username', '')).lower() if logged_user else ''

    # 1. 查詢 SQLite 個人檔案
    profile = get_user_profile_by_username(clean_username)

    if not profile:
        # 正式上線規則：若該 profile 不存在於資料庫中，
        # 僅當當前登入者剛好是該使用者，且擁有授權/管理員編輯權限時，才為其初次初始化
        if logged_user and logged_uname == clean_username and has_profile_permission(logged_user_id):
            profile = seed_default_profile(
                username=clean_username,
                user_id=logged_user_id,
                display_name=logged_user.get('global_name') or logged_user.get('username'),
                avatar_url=logged_user.get('avatar_url'),
            )
        else:
            # 使用者無編輯權限且不存在於資料庫中，自動轉向到無此頁面的畫面 (404)
            return render_template('profile_404.html', username=clean_username, user=logged_user), 404

    # 1.5 自動將 Discord 最新頭像與全域名稱同步至個人檔案與名片（包含本人登入與訪客瀏覽狀態）
    try:
        bot = current_app.config.get('BOT')
    except Exception:
        bot = None

    latest_avatar = None
    latest_display = None

    if logged_user and (logged_uname == clean_username or logged_user_id == str(profile.get('user_id', ''))):
        latest_avatar = logged_user.get('avatar_url')
        latest_display = logged_user.get('global_name') or logged_user.get('username')

    if (not latest_avatar or latest_avatar == '/static/logo.png') and bot:
        raw_uid = str(profile.get('user_id', '')).strip()
        if raw_uid.isdigit():
            try:
                d_user = bot.get_user(int(raw_uid))
                if d_user:
                    if getattr(d_user, 'display_avatar', None):
                        latest_avatar = str(d_user.display_avatar.url)
                    if not latest_display:
                        latest_display = getattr(d_user, 'global_name', None) or getattr(d_user, 'name', None)
                elif getattr(bot, 'loop', None) and bot.loop.is_running():
                    # 非同步背景抓取頭像並寫回資料庫（加上 10 分鐘冷卻），避免阻塞訪客頁面載入
                    now_ts = datetime.datetime.now().timestamp()
                    if now_ts - _avatar_sync_cooldown.get(raw_uid, 0.0) > 600.0:
                        _avatar_sync_cooldown[raw_uid] = now_ts

                        async def _bg_sync_user_avatar(uid_int: int, uname: str):
                            try:
                                u_obj = await bot.fetch_user(uid_int)
                                if u_obj and getattr(u_obj, 'display_avatar', None):
                                    av_url = str(u_obj.display_avatar.url)
                                    d_name = getattr(u_obj, 'global_name', None) or getattr(u_obj, 'name', None)
                                    curr_prof = get_user_profile_by_username(uname)
                                    if curr_prof and av_url and av_url != '/static/logo.png':
                                        w_list = curr_prof.get('layout_widgets') or []
                                        for w_item in w_list:
                                            if w_item.get('type') == 'profile_header' or w_item.get('id') == 'header':
                                                wc = w_item.setdefault('content', {})
                                                wc['avatar_url'] = av_url
                                                if d_name and (not wc.get('display_name') or wc.get('display_name') == uname):
                                                    wc['display_name'] = d_name
                                        upsert_user_profile(
                                            user_id=curr_prof['user_id'],
                                            username=curr_prof['username'],
                                            display_name=curr_prof.get('display_name') or d_name or uname,
                                            avatar_url=av_url,
                                            bio=curr_prof.get('bio', ''),
                                            theme_config=curr_prof.get('theme_config', {}),
                                            layout_widgets=w_list,
                                        )
                            except Exception:
                                pass

                        asyncio.run_coroutine_threadsafe(_bg_sync_user_avatar(int(raw_uid), clean_username), bot.loop)
            except Exception:
                pass

    if latest_avatar and latest_avatar != '/static/logo.png':
        needs_sync = False
        if profile.get('avatar_url') != latest_avatar:
            profile['avatar_url'] = latest_avatar
            needs_sync = True

        widgets = profile.get('layout_widgets') or []
        for w in widgets:
            if w.get('type') == 'profile_header' or w.get('id') == 'header':
                w_content = w.setdefault('content', {})
                if w_content.get('avatar_url') != latest_avatar:
                    w_content['avatar_url'] = latest_avatar
                    needs_sync = True
                if latest_display and (not w_content.get('display_name') or w_content.get('display_name') == clean_username):
                    w_content['display_name'] = latest_display
                    needs_sync = True

        if needs_sync:
            upsert_user_profile(
                user_id=profile['user_id'],
                username=profile['username'],
                display_name=profile.get('display_name') or latest_display,
                avatar_url=profile.get('avatar_url') or latest_avatar,
                bio=profile.get('bio', ''),
                theme_config=profile.get('theme_config', {}),
                layout_widgets=widgets,
            )

    # 2. 判定當前瀏覽者權限 (is_owner)
    current_user, is_owner = get_current_profile_user(
        target_username=clean_username,
        target_profile=profile,
        role_override=role_param,
    )

    # 嚴格規則：只有擁有 profile 編輯權限的使用者才能開啟編輯工具列
    if is_owner:
        uid = current_user.get('id') if current_user else None
        if not has_profile_permission(uid):
            is_owner = False

    # 3. 取得機器人連動之經濟數據（傳入 Bot Owner ID 確保擁有者顯示不參與排行且不影響他人名次）
    try:
        bot = current_app.config.get('BOT')
    except Exception:
        bot = None
    bot_owner_id = os.getenv('DISCORD_OWNER_ID') or os.getenv('OWNER_ID')
    if not bot_owner_id and bot and getattr(bot, 'owner_id', None):
        bot_owner_id = bot.owner_id
    economy_data = _db_mod.get_profile_economy_data(profile.get('user_id'), owner_id=bot_owner_id)
    owner_profile = (
        is_bot_owner_profile(profile.get('user_id'), clean_username, bot_owner_id)
        or is_bot_owner_profile(profile.get('user_id'), profile.get('username'), bot_owner_id)
    )
    if owner_profile:
        economy_data['gold_rank'] = '不參與排行'

    # 4. 組裝標準公開 URL (Canonical URL，去除 ?role= 測試參數)
    host_url = request.host_url.rstrip('/')
    canonical_url = f"{host_url}/profile/@{clean_username}"

    # 當前視角模式（供狀態顯示）
    current_role_view = "owner" if is_owner else "visitor"

    # 5. 紀錄與查詢個人檔案瀏覽次數 (CSV + SQLite 持久化，支援純 SVG 視覺作圖)
    # 以單一上限 50 筆之清單記錄本 Session 已瀏覽的主頁，避免每瀏覽一個主頁就新增一個 Session 鍵導致 Cookie 膨脹
    viewed_profiles = [str(v) for v in (session.get('viewed_profiles') or []) if isinstance(v, str)]
    should_increment = clean_username not in viewed_profiles
    if should_increment:
        viewed_profiles.append(clean_username)
        session['viewed_profiles'] = viewed_profiles[-50:]

    view_stats = _db_mod.record_profile_view(clean_username, increment=should_increment)

    font_asset = resolve_851_font_asset()
    font_851_available = font_asset is not None
    font_851_url = f"/api/profile/font/851?v={font_asset['version']}" if font_asset else "/api/profile/font/851"
    font_851_format = font_asset['css_format'] if font_asset else "truetype"
    font_851_mime = font_asset['mimetype'] if font_asset else "font/ttf"

    return render_template(
        'profile.html',
        profile=profile,
        economy=economy_data,
        is_owner=is_owner,
        owner_profile_flag=owner_profile,
        dev_mode=PROFILE_DEV_MODE,
        current_role=current_role_view,
        canonical_url=canonical_url,
        view_stats=view_stats,
        font_851_url=font_851_url,
        font_851_format=font_851_format,
        font_851_mime=font_851_mime,
        font_851_available=font_851_available,
    )


@profile_bp.route('/api/profile/font/851')
def serve_profile_font_851():
    """提供帶版本號與預壓縮 Gzip 串流之 851 字體端點，徹底解決 404 快取、MIME 錯誤與大檔逾時問題。"""
    asset = resolve_851_font_asset()
    if not asset:
        resp = jsonify({"error": "尚未在伺服器找到可用的 851 字體檔案"})
        resp.status_code = 404
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp

    version = asset['version']
    etag = f'"{version}"'
    versioned = request.args.get('v', '').strip() == version
    cache_ctrl = 'public, max-age=604800, immutable' if versioned else 'public, no-cache'

    if_none_match = request.headers.get('If-None-Match', '')
    if etag in if_none_match or (if_none_match.strip().strip('"') == version):
        resp = Response(status=304)
        resp.headers['ETag'] = etag
        resp.headers['Cache-Control'] = cache_ctrl
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Vary'] = 'Accept-Encoding'
        return resp

    accept_enc = request.headers.get('Accept-Encoding', '').lower()
    if asset['ext'] in ('.ttf', '.otf') and 'gzip' in accept_enc and 'Range' not in request.headers:
        gz_path = _get_or_create_gzipped_font(asset['path'], version)
        if gz_path:
            resp = send_file(gz_path, mimetype=asset['mimetype'], conditional=False)
            resp.headers['Content-Encoding'] = 'gzip'
            resp.headers['Vary'] = 'Accept-Encoding'
            resp.headers['ETag'] = etag
            resp.headers['Cache-Control'] = cache_ctrl
            resp.headers['Access-Control-Allow-Origin'] = '*'
            return resp

    resp = send_file(asset['path'], mimetype=asset['mimetype'], conditional=True)
    resp.headers['ETag'] = etag
    resp.headers['Cache-Control'] = cache_ctrl
    resp.headers['Access-Control-Allow-Origin'] = '*'
    resp.headers['Vary'] = 'Accept-Encoding'
    return resp


@profile_bp.route('/support')
def support_page():
    """服務支援與回報分頁 (支援個人檔案申請、問題回報)。"""
    cat = request.args.get('category', '').strip() or request.args.get('type', '').strip()
    user = session.get('user')
    is_blocked = is_user_blocked(user.get('id')) if user else False
    has_profile_auth, profile_url = _resolve_user_profile_auth_and_url(user)
    if is_blocked:
        has_profile_auth = False
    return render_template(
        'support.html',
        user=user,
        initial_category=cat,
        is_blocked=is_blocked,
        has_profile_auth=has_profile_auth,
        profile_url=profile_url,
    )


# ==============================================================================
# 記憶體內滑動視窗速率限制（單一行程；重啟後歸零，作為濫用防護的第一道防線）
# ==============================================================================
_rate_limit_lock = threading.Lock()
_rate_limit_hits: Dict[str, List[float]] = {}

SUPPORT_TICKET_CATEGORIES = ('profile_request', 'feature_request', 'bug_report', 'other')


def _rate_limited(bucket: str, key: str, limit: int, window_seconds: float) -> bool:
    """記錄一次請求並回傳是否超過「window_seconds 秒內最多 limit 次」的限制。"""
    now = time.monotonic()
    full_key = f'{bucket}:{key}'
    with _rate_limit_lock:
        hits = [t for t in _rate_limit_hits.get(full_key, []) if now - t < window_seconds]
        if len(hits) >= limit:
            _rate_limit_hits[full_key] = hits
            return True
        hits.append(now)
        _rate_limit_hits[full_key] = hits
        # 偶爾清理過期鍵，避免字典無限成長
        if len(_rate_limit_hits) > 5000:
            for k in [k for k, v in _rate_limit_hits.items() if not v or now - v[-1] >= window_seconds]:
                _rate_limit_hits.pop(k, None)
        return False


@profile_bp.route('/api/support/submit', methods=['POST'])
def submit_support_ticket():
    """提交服務支援或個人檔案申請 API。"""
    user = session.get('user')
    if not user:
        return jsonify({"success": False, "error": "請先登入 Discord 帳號後再提交申請。"}), 401

    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"success": False, "error": "無效的 JSON 酬載"}), 400

    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "請求格式不正確"}), 400

    category = str(data.get('category', 'profile_request')).strip()
    reason = str(data.get('reason', '')).strip()
    if category not in SUPPORT_TICKET_CATEGORIES:
        return jsonify({"success": False, "error": "❌ 不支援的問題分類，請重新選擇。"}), 400

    user_id = str(user.get('id', ''))
    username = str(user.get('username', ''))
    display_name = str(user.get('global_name') or username)

    # 檢查是否為被封鎖用戶
    if is_user_blocked(user_id):
        return jsonify({"success": False, "error": "您的帳號因違反服務條款或濫用服務已被系統封鎖，無法提交支援單據。"}), 403

    # 若為申請個人檔案且已獲得授權，直接提醒無需申請並附上專屬個人主頁連結
    if category == 'profile_request':
        has_auth, profile_url = _resolve_user_profile_auth_and_url(user)
        if has_auth:
            return jsonify({
                "success": False,
                "already_authorized": True,
                "profile_url": profile_url,
                "error": f"您已獲得個人檔案編輯權限，無需申請！請直接前往您的個人檔案：{profile_url}",
                "message": "您的帳號已具備個人檔案建立與編輯權限，無需重複申請，可直接前往您的專屬個人檔案頁面。",
            }), 200

    if len(reason) < 10:
        return jsonify({"success": False, "error": "請至少填寫 10 個字元之說明理由。"}), 400
    if len(reason) > 3000:
        return jsonify({"success": False, "error": "內容長度超出限制 (上限 3000 字)。"}), 400

    # 一般支援單據：每位用戶 10 分鐘內最多 3 張、24 小時內最多 10 張，避免洗版擁有者私訊
    if category != 'profile_request':
        if _rate_limited('support_10m', user_id, 3, 600) or _rate_limited('support_24h', user_id, 10, 86400):
            return jsonify({"success": False, "error": "⚠️ 您提交單據的頻率過高，請稍後再試。"}), 429

    # 個人檔案申請限制每 30 天僅能申請一次
    if category == 'profile_request':
        can_apply, remaining_days = get_profile_request_cooldown(user_id)
        if not can_apply:
            return jsonify({
                "success": False,
                "error": f"個人檔案申請每 30 天限制申請一次。您近期已提交過申請，請於 {remaining_days} 天後再試。"
            }), 429

    ticket_id = create_support_ticket(
        user_id=user_id,
        username=username,
        display_name=display_name,
        category=category,
        reason=reason,
    )

    if not ticket_id:
        return jsonify({"success": False, "error": "資料庫寫入失敗，請稍後再試。"}), 500

    # 同步發送 Bot Owner DM 通報
    try:
        send_support_dm_to_owner(
            user_id=user_id,
            username=username,
            display_name=display_name,
            category=category,
            reason=reason,
            ticket_id=ticket_id,
        )
    except Exception as exc:
        print(f"[WARN] 通報 Owner DM 發生錯誤: {exc}")

    success_msg = (
        "個人檔案申請已成功送出！已同步發送通報至管理團隊審核，審核通過後您即可在用戶中心開啟個人主頁。"
        if category == "profile_request"
        else "您的單據已成功送出，管理團隊將盡速為您處理。"
    )

    return jsonify({
        "success": True,
        "ticket_id": ticket_id,
        "message": success_msg,
    })


@profile_bp.route('/api/profile/image-proxy')
def profile_image_proxy():
    """安全圖片代理端點：解決第三方圖床熱鏈保護 (Hotlink Protection)、Referer 限制與 CORS 阻擋問題。

    安全設計：
    - 透過 utils.bot_profile.fetch_safe_image_bytes 下載：解析 DNS 後拒絕私有／迴環／保留 IP，
      每次重新導向皆重新驗證目標，並限制 8 MB 大小上限與強制驗證 TLS 憑證。
    - 僅回傳 Magic Bytes 驗證為 PNG / JPEG / GIF / WEBP 的點陣圖片，拒絕 SVG 等可執行腳本之格式。
    - 錯誤一律回傳通用訊息，不外洩遠端狀態碼或例外內容。
    """
    raw_url = request.args.get('url', '').strip()
    if not raw_url or len(raw_url) > 2048:
        return jsonify({"error": "缺少或不合法的 url 參數"}), 400

    # 每個來源 IP 每分鐘最多 300 次代理請求，避免被當作免費頻寬或對外掃描跳板
    # （部署於反向代理後方時所有訪客可能共用同一來源 IP，故上限保守放寬）
    if _rate_limited('image_proxy', request.remote_addr or 'unknown', 300, 60):
        return jsonify({"error": "請求過於頻繁，請稍後再試"}), 429

    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return jsonify({"error": "不合法的網址通訊協定"}), 400

    # 針對常見圖床做 URL 優化 (如 Google Drive)
    clean_url = raw_url
    if (parsed.hostname or '').lower() == 'drive.google.com':
        match = re.search(r'/file/d/([a-zA-Z0-9_-]+)', clean_url) or re.search(r'id=([a-zA-Z0-9_-]+)', clean_url)
        if match:
            clean_url = f"https://drive.google.com/thumbnail?id={match.group(1)}&sz=w1920"

    # 特殊字元與空格安全編碼
    fetch_url = urllib.parse.quote(clean_url, safe=":/?#[]@!$&'()*+,;=%")

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'Accept': 'image/webp,image/apng,image/*;q=0.8',
        'Referer': f"{parsed.scheme}://{parsed.netloc}/",
    }

    try:
        try:
            raw_bytes = fetch_safe_image_bytes(fetch_url, timeout=6, headers=headers)
        except ValueError:
            # 部分圖床（如 imgur）會阻擋同源 Referer，改以無 Referer 重試一次
            headers.pop('Referer', None)
            raw_bytes = fetch_safe_image_bytes(fetch_url, timeout=6, headers=headers)
    except ValueError:
        return jsonify({"error": "無法取得或驗證遠端圖片"}), 502
    except Exception as exc:
        print(f"[ProfileBP] 圖片代理發生未預期錯誤：{redact_secrets(str(exc))}")
        return jsonify({"error": "圖片代理擷取失敗"}), 502

    content_type = detect_image_mime(raw_bytes) or 'application/octet-stream'
    response = Response(raw_bytes, content_type=content_type)
    response.headers['Cache-Control'] = 'public, max-age=86400, stale-while-revalidate=604800'
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response.headers['Content-Disposition'] = 'inline'
    return response


@profile_bp.route('/api/profile/save', methods=['POST'])
def save_profile():
    """儲存個人檔案排版、卡片與外觀設定 API。"""
    try:
        data = request.get_json(force=True)
    except Exception:
        return jsonify({"success": False, "error": "無效的 JSON 酬載"}), 400

    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "請求格式必須是 JSON 物件"}), 400

    target_username = str(data.get('username', '')).strip().lstrip('@')
    if not target_username:
        return jsonify({"success": False, "error": "缺少目標使用者名稱"}), 400

    # 1. 查詢目標 Profile
    profile = get_user_profile_by_username(target_username)
    if not profile:
        return jsonify({"success": False, "error": "找不到該使用者個人檔案"}), 404

    # 2. 權限檢查
    role_param = request.args.get('role', '').strip().lower()
    current_user, is_owner = get_current_profile_user(
        target_username=target_username,
        target_profile=profile,
        role_override=role_param,
    )

    if not is_owner:
        return jsonify({
            "success": False,
            "error": "權限不足：您並非此個人檔案的擁有者，無法儲存變更。",
        }), 403

    # 檢查是否具備授權編輯權限或是否已被封鎖
    uid = current_user.get('id') if current_user else None
    if is_user_blocked(uid):
        return jsonify({
            "success": False,
            "error": "帳號已被封鎖：您的帳號已被系統管理員封鎖，無法編輯或儲存個人主頁。",
        }), 403

    if not has_profile_permission(uid):
        return jsonify({
            "success": False,
            "error": "權限不足：您的帳號尚未取得個人主頁編輯權限，請先前往支援頁面申請。",
        }), 403

    # 3. 資料驗證與清理
    # 3.1 驗證 layout_widgets
    raw_widgets = data.get('layout_widgets')
    if not isinstance(raw_widgets, list):
        return jsonify({"success": False, "error": "layout_widgets 必須是陣列"}), 400

    if len(raw_widgets) > 30:
        return jsonify({"success": False, "error": "網格卡片數量不能超過 30 張"}), 400

    # 嚴格卡片類型上限設定 (依規範：文字區塊與圖片或YouTube嵌入上限為 10 個；社群連結上限為 5 個；經濟面板與名片上限為 1 個)
    CARD_LIMITS: Dict[str, int] = {
        'profile_header': 1,
        'bot_economy': 1,
        'text_card': 10,
        'social_link': 5,
        'media_embed': 10,
    }

    cleaned_widgets: List[Dict[str, Any]] = []
    widget_counts: Dict[str, int] = {}
    for idx, widget in enumerate(raw_widgets):
        if not isinstance(widget, dict):
            continue

        w_id = sanitize_text(widget.get('id', f'card-{idx}'), max_len=60)
        w_type = str(widget.get('type', '')).strip()
        if w_type not in ALLOWED_WIDGET_TYPES:
            continue

        # 檢查卡片類型數量上限
        current_type_count = widget_counts.get(w_type, 0)
        max_type_limit = CARD_LIMITS.get(w_type, 30)
        if current_type_count >= max_type_limit:
            continue
        widget_counts[w_type] = current_type_count + 1

        try:
            x = max(0, min(11, int(widget.get('x', 0))))
            y = max(0, min(500, int(widget.get('y', 0))))
            w = max(1, min(12, int(widget.get('w', 1))))
            h = max(1, min(80, int(widget.get('h', 4))))
        except (ValueError, TypeError):
            continue

        raw_content = widget.get('content', {})
        if not isinstance(raw_content, dict):
            raw_content = {}

        cleaned_content: Dict[str, Any] = {}
        for k, v in raw_content.items():
            k_clean = str(k).strip()[:40]
            if isinstance(v, str):
                # 支援較長之 Markdown 內容，提升至 10000 字元
                cleaned_val = sanitize_text(v, max_len=10000)
                # 檢查 URL 欄位安全性
                if 'url' in k_clean.lower() or 'link' in k_clean.lower():
                    if not is_safe_url(cleaned_val):
                        return jsonify({"success": False, "error": f"偵測到不安全之網址格式：{k_clean}"}), 400
                cleaned_content[k_clean] = cleaned_val
            elif isinstance(v, (int, float, bool)):
                cleaned_content[k_clean] = v
            elif isinstance(v, list):
                if k_clean == 'links':
                    cleaned_links = []
                    for item in v[:30]:
                        if isinstance(item, dict):
                            l_url = sanitize_text(item.get("url", ""), max_len=500)
                            if l_url and not is_safe_url(l_url):
                                l_url = "#"
                            cleaned_links.append({
                                "id": sanitize_text(item.get("id", ""), max_len=30),
                                "platform": sanitize_text(item.get("platform", "custom"), max_len=30).lower(),
                                "username": sanitize_text(item.get("username", ""), max_len=60),
                                "url": l_url,
                                "style": sanitize_text(item.get("style", "inline"), max_len=20),
                                "avatar_url": sanitize_text(item.get("avatar_url", ""), max_len=500) if is_safe_url(item.get("avatar_url", "")) else "",
                                "use_platform_icon": bool(item.get("use_platform_icon", False)),
                            })
                    cleaned_content['links'] = cleaned_links
                else:
                    # 支援標籤陣列 (Hashtags)，最多 5 個標籤，每個標籤最長 40 字元
                    cleaned_content[k_clean] = [
                        sanitize_text(str(item).lstrip('#'), max_len=40)
                        for item in v if isinstance(item, (str, int, float))
                    ][:5]
            elif v is None:
                cleaned_content[k_clean] = None

        cleaned_widgets.append({
            "id": w_id,
            "type": w_type,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "content": cleaned_content,
        })

    # 個人基礎資訊卡片禁用刪除：若提交中遺失 profile_header，自動補回舊有 header
    has_header = any(w.get('type') == 'profile_header' for w in cleaned_widgets)
    if not has_header:
        orig_widgets = profile.get('layout_widgets', [])
        orig_header = next((w for w in orig_widgets if w.get('type') == 'profile_header'), None)
        if orig_header:
            cleaned_widgets.insert(0, orig_header)
        else:
            cleaned_widgets.insert(0, {
                "id": "card-header",
                "type": "profile_header",
                "x": 0, "y": 0, "w": 8, "h": 8,
                "content": {
                    "display_name": profile.get("display_name", target_username),
                    "username": target_username,
                    "hashtags": ["炙彗社群", "次世代機器人"],
                    "bio": profile.get("bio", ""),
                    "avatar_url": profile.get("avatar_url", "/static/logo.png")
                }
            })

    # 3.2 驗證 theme_config
    raw_theme = data.get('theme_config')
    if not isinstance(raw_theme, dict):
        raw_theme = profile.get('theme_config', {})

    raw_font = sanitize_text(raw_theme.get('font_family', 'default'), max_len=20).lower()
    font_family = raw_font if raw_font in ('default', '851') else 'default'

    cleaned_theme = {
        "theme_id": sanitize_text(raw_theme.get('theme_id', 'sky'), max_len=30),
        "glow_color": sanitize_text(raw_theme.get('glow_color', '#38bdf8'), max_len=20),
        "card_radius": sanitize_text(raw_theme.get('card_radius', '16px'), max_len=15),
        "bg_style": sanitize_text(raw_theme.get('bg_style', 'default'), max_len=30),
        "font_family": font_family,
        "grid_cell_height": _db_mod.PROFILE_GRID_CELL_HEIGHT,
        "section_splits": [
            int(s) for s in raw_theme.get('section_splits', [])
            if isinstance(s, (int, float))
        ][:20],
        "section_splits_x": [
            sanitize_text(str(s), max_len=30)
            for s in raw_theme.get('section_splits_x', [])
            if isinstance(s, (str, int, float))
        ][:30],
    }

    # 3.3 驗證基本資料 (display_name, bio, avatar_url)
    display_name = sanitize_text(data.get('display_name', profile.get('display_name', '')), max_len=50)
    bio = sanitize_text(data.get('bio', profile.get('bio', '')), max_len=300)
    avatar_url = sanitize_text(data.get('avatar_url', profile.get('avatar_url', '')), max_len=500)
    # 若前端未指定特別頭像或傳入預設 logo，優先保留使用者的 Discord 真實頭像
    user_avatar = current_user.get('avatar_url') if current_user else None
    if (not avatar_url or avatar_url == '/static/logo.png') and user_avatar and user_avatar != '/static/logo.png':
        avatar_url = user_avatar

    # 同步確保 profile_header 卡片 content 中的 avatar_url 也是真實頭像
    for w in cleaned_widgets:
        if w.get('type') == 'profile_header' or w.get('id') == 'header':
            w_c = w.setdefault('content', {})
            if (not w_c.get('avatar_url') or w_c.get('avatar_url') == '/static/logo.png') and avatar_url:
                w_c['avatar_url'] = avatar_url
    if avatar_url and not is_safe_url(avatar_url):
        return jsonify({"success": False, "error": "頭像網址必須以 http:// 或 https:// 開頭"}), 400

    # 4. 寫入 SQLite
    success = upsert_user_profile(
        user_id=profile['user_id'],
        username=profile['username'],
        display_name=display_name or profile['username'],
        avatar_url=avatar_url or profile.get('avatar_url', '/static/logo.png'),
        bio=bio,
        theme_config=cleaned_theme,
        layout_widgets=cleaned_widgets,
    )

    if success:
        return jsonify({
            "success": True,
            "message": "個人檔案已成功儲存",
        })
    else:
        return jsonify({
            "success": False,
            "error": "資料庫寫入失敗，請稍後再試",
        }), 500

