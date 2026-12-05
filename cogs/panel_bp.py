import asyncio
import importlib
import json
import math
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

import discord
from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, '.env'))

from services.spotify import looks_like_spotify

from cogs.database import (
    AI_PROVIDER_MODELS,
    DEFAULT_STATUS_ROTATION_ITEMS,
    STATUS_ROTATION_MAX_ITEMS,
    VALID_ONLINE_STATUSES,
    VALID_STATUS_ACTIVITY_TYPES,
    authorize_guild_ai,
    delete_guild_ai_settings,
    get_ai_authorized_guilds,
    get_bot_default_settings,
    get_bot_status_rotation_settings,
    get_daily_api_usage,
    get_economy_user,
    get_guild_ai_settings,
    init_db,
    is_guild_ai_authorized,
    load_auto_reply_settings,
    load_economy_config,
    load_music_settings,
    load_reaction_roles,
    load_welcome_settings,
    revoke_guild_ai,
    save_auto_reply_settings,
    save_bot_default_settings,
    save_bot_status_rotation_settings,
    save_economy_config,
    save_guild_ai_settings,
    save_music_settings,
    save_reaction_roles,
    save_welcome_settings,
    set_economy_balance,
    update_economy_balance,
    get_all_profile_permissions,
    grant_profile_permission,
    revoke_profile_permission,
    has_profile_permission,
    get_user_profile_by_user_id,
    get_user_profile_by_username,
    get_support_tickets,
    update_support_ticket_status,
    is_user_blocked,
    block_user,
    unblock_user,
    get_blocked_users,
    are_tracks_duplicate,
    get_track_artwork,
    PLAYLIST_MAX_TRACKS,
    get_user_playlist,
    get_playlist_by_share_code,
    create_user_playlist,
    update_user_playlist,
    add_tracks_to_user_playlist,
    remove_track_from_user_playlist,
    reorder_track_in_user_playlist,
    regenerate_user_playlist_share_code,
    delete_user_playlist,
    save_shared_playlist_for_user,
    remove_saved_playlist_for_user,
    get_saved_playlists_for_user,
    OFFICIAL_PLAYLIST_MAX_COUNT,
    get_official_playlists,
    get_official_playlist,
    create_official_playlist,
    rename_official_playlist,
    add_tracks_to_official_playlist,
    remove_track_from_official_playlist,
    reorder_track_in_official_playlist,
    delete_official_playlist,
    get_message_history_settings,
    set_message_history_channel,
    disable_message_history,
    get_guild_moderation_warnings,
    add_moderation_warning,
    remove_moderation_warning,
    clear_moderation_warnings,
    get_guild_bot_profile,
    save_guild_bot_profile,
    delete_guild_bot_profile,
)
from cogs.sanitize import redact_secrets
from utils.bot_profile import (
    BOT_NAME_EFFECTS,
    BOT_NAME_FONTS,
    MAX_IMAGE_BYTES,
    VALID_BOT_NAME_FONTS,
    VALID_COLOR_MODES,
    color_mode_to_discord_effect_id,
    decode_base64_image,
    discord_effect_id_to_mode,
    discord_font_id_to_key,
    fetch_safe_image_bytes,
    font_key_to_discord_id,
    hex_to_int,
    int_to_hex,
    normalize_color_mode,
    normalize_font_id,
    validate_hex_color,
)

panel_bp = Blueprint('panel', __name__)

# Discord OAuth2 設定
DISCORD_CLIENT_ID = os.getenv('DISCORD_CLIENT_ID') or '1477930641944350952'
DISCORD_CLIENT_SECRET = os.getenv('DISCORD_CLIENT_SECRET', '').strip()
DISCORD_REDIRECT_URI = os.getenv('DISCORD_REDIRECT_URI', 'https://patricksu.nkhost.dev/api/auth').strip()


def get_owner_id() -> Optional[int]:
    """取得機器人擁有者 ID (優先讀取環境變數，其次讀取 bot.owner_id)。"""
    owner_id = os.getenv('DISCORD_OWNER_ID') or os.getenv('OWNER_ID')
    if not owner_id:
        bot = get_bot()
        if bot and getattr(bot, 'owner_id', None):
            return int(bot.owner_id)
    try:
        return int(owner_id) if owner_id else None
    except ValueError:
        return None


def get_owner_guild_id() -> Optional[int]:
    """取得擁有者伺服器 ID。"""
    guild_id = os.getenv('DISCORD_OWNER_GUILD_ID') or os.getenv('OWNER_GUILD_ID')
    if not guild_id:
        bot = get_bot()
        if bot and getattr(bot, 'owner_guild_id', None):
            return int(bot.owner_guild_id)
    try:
        return int(guild_id) if guild_id else None
    except ValueError:
        return None


def get_bot():
    return current_app.config.get('BOT')


def _sync_cog_settings(cog_name: str):
    """通知正在運行的 Bot Cog 重新載入資料庫設定，確保網頁控制面板與 Discord 指令雙向即時同步。"""
    bot = get_bot()
    if not bot:
        return
    try:
        cog = bot.get_cog(cog_name)
        if cog is not None and hasattr(cog, 'reload_settings'):
            cog.reload_settings()
    except Exception as exc:
        print(f"⚠️ 同步 {cog_name} 設定至 Bot 記憶體時發生例外: {exc}")


def is_current_user_owner() -> bool:
    """檢查目前 Session 中的登入使用者是否為機器人擁有者。"""
    user = session.get('user')
    if not user or not user.get('id'):
        return False
    owner_id = get_owner_id()
    if not owner_id:
        return False
    try:
        return int(user.get('id')) == owner_id
    except (ValueError, TypeError):
        return False


def can_manage_guild(guild_id: str) -> bool:
    """檢查目前登入使用者對指定伺服器是否具備管理權限 (伺服器擁有者、Administrator、Manage Guild)。

    嚴格規定：即使是機器人擁有者，若在該伺服器沒有管理伺服器權限，也嚴禁查看或更改資料。
    """
    user = session.get('user')
    if not user:
        return False

    guilds = session.get('guilds', [])
    for g in guilds:
        if str(g.get('id')) == str(guild_id):
            try:
                perms = int(g.get('permissions', 0))
            except (ValueError, TypeError):
                perms = 0
            if bool(g.get('owner', False)) or (perms & 0x8 != 0) or (perms & 0x20 != 0):
                return True
    return False


def run_coroutine_threadsafe(coro, timeout=15):
    """在 Discord Bot 的 asyncio event loop 執行異步操作並等待回傳結果。"""
    bot = get_bot()
    if bot is None or getattr(bot, 'loop', None) is None or not bot.loop.is_running():
        raise RuntimeError("Discord 機器人尚未啟動或事件迴圈未在運行")
    future = asyncio.run_coroutine_threadsafe(coro, bot.loop)
    return future.result(timeout=timeout)


# ==============================================================================
# OAuth2 登入 / 回呼 / 登出
# ==============================================================================

_AUTH_LOOP_PATHS = frozenset({
    '/login',
    '/logout',
    '/api/auth',
    '/api/auth/dev-login',
})


def _normalize_safe_next_url(raw_next: Optional[str]) -> Optional[str]:
    """驗證並正規化登入後導回之目標網址，嚴防 Open Redirect 與重導向迴圈。"""
    if not raw_next or not isinstance(raw_next, str):
        return None
    candidate = raw_next.strip()
    if not candidate or any(ch in candidate for ch in ('\r', '\n', '\x00', '\\')):
        return None

    try:
        parsed = urllib.parse.urlsplit(candidate)
    except ValueError:
        return None

    if parsed.scheme or parsed.netloc:
        if parsed.scheme.lower() not in ('http', 'https'):
            return None
        current_host = (request.host or '').lower()
        if not parsed.netloc or parsed.netloc.lower() != current_host:
            return None

    path = parsed.path or '/'
    if not path.startswith('/') or path.startswith('//'):
        return None
    if path in _AUTH_LOOP_PATHS or path.startswith('/api/auth/'):
        return None

    return urllib.parse.urlunsplit(('', '', path, parsed.query, parsed.fragment))


def _resolve_login_next_url() -> str:
    """依序從 ?next=、同源 Referer 或既有 Session 解析登入後導回網址。"""
    return (
        _normalize_safe_next_url(request.args.get('next'))
        or _normalize_safe_next_url(request.referrer)
        or _normalize_safe_next_url(session.get('login_next'))
        or url_for('panel.control_panel')
    )


@panel_bp.route('/login')
def login():
    """導向至 Discord OAuth2 授權頁面，並記住發起登入前的站內來源網址。"""
    state = secrets.token_urlsafe(24)
    session['oauth_state'] = state
    session['login_next'] = _resolve_login_next_url()

    params = {
        'client_id': DISCORD_CLIENT_ID,
        'redirect_uri': DISCORD_REDIRECT_URI,
        'response_type': 'code',
        'scope': 'identify guilds',
        'state': state,
        'prompt': 'consent',
    }
    auth_url = 'https://discord.com/oauth2/authorize?' + urllib.parse.urlencode(params)
    return redirect(auth_url)


@panel_bp.route('/api/auth')
def oauth_callback():
    """Discord OAuth2 回呼路由 (Redirect URI: https://patricksu.nkhost.dev/api/auth)。"""
    error = request.args.get('error')
    if error:
        error_desc = request.args.get('error_description', '授權被取消或拒絕')
        return render_template(
            'login_error.html',
            title='OAuth 授權取消',
            error=f"{error}: {error_desc}",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )

    code = request.args.get('code')
    state = request.args.get('state')

    if not code:
        return render_template(
            'login_error.html',
            title='缺少授權碼',
            error="Discord 未回傳有效的授權碼 (code)。",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )

    # 一次性 state：取出後立即自 Session 移除；缺少或不相符一律拒絕，防止登入 CSRF（強迫登入他人帳號）
    expected_state = session.pop('oauth_state', None)
    if not expected_state or not state or not secrets.compare_digest(str(state), str(expected_state)):
        return render_template(
            'login_error.html',
            title='CSRF 驗證失敗',
            error="狀態參數驗證未通過 (CSRF Check Failed)，請重新登入。",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )

    if not DISCORD_CLIENT_SECRET:
        return render_template(
            'login_error.html',
            title='伺服器未設定 Client Secret',
            error="伺服器環境變數尚未設定 DISCORD_CLIENT_SECRET。請至 Discord Developer Portal > OAuth2 > General 複製 Client Secret 並填入 .env 檔案中。",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
            secret_missing=True,
        )

    # 1. 交換 Token
    token_payload = urllib.parse.urlencode({
        'client_id': DISCORD_CLIENT_ID,
        'client_secret': DISCORD_CLIENT_SECRET,
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': DISCORD_REDIRECT_URI,
    }).encode('utf-8')

    token_req = urllib.request.Request(
        'https://discord.com/api/oauth2/token',
        data=token_payload,
        headers={
            'Content-Type': 'application/x-www-form-urlencoded',
            'User-Agent': 'JiRobot-Dashboard/1.0',
        },
        method='POST',
    )

    try:
        with urllib.request.urlopen(token_req, timeout=15) as res:
            token_data = json.loads(res.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        err_msg = exc.read().decode('utf-8', errors='ignore')
        return render_template(
            'login_error.html',
            title='Token 交換失敗',
            error=f"Discord 回傳錯誤 (HTTP {exc.code}): {err_msg}",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )
    except Exception as exc:
        return render_template(
            'login_error.html',
            title='連線例外',
            error=f"無法連線至 Discord 授權伺服器: {redact_secrets(str(exc))}",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )

    access_token = token_data.get('access_token')
    if not access_token:
        return render_template(
            'login_error.html',
            title='無效的 Token',
            error="Discord 未回傳 access_token。",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )

    # 2. 取得使用者資訊
    user_req = urllib.request.Request(
        'https://discord.com/api/users/@me',
        headers={
            'Authorization': f"Bearer {access_token}",
            'User-Agent': 'JiRobot-Dashboard/1.0',
        },
    )
    try:
        with urllib.request.urlopen(user_req, timeout=15) as res:
            user_data = json.loads(res.read().decode('utf-8'))
    except Exception as exc:
        return render_template(
            'login_error.html',
            title='讀取使用者資訊失敗',
            error=f"無法取得 Discord 使用者資訊: {redact_secrets(str(exc))}",
            redirect_uri=DISCORD_REDIRECT_URI,
            client_id=DISCORD_CLIENT_ID,
        )

    # 3. 取得使用者的伺服器清單
    guilds_req = urllib.request.Request(
        'https://discord.com/api/users/@me/guilds',
        headers={
            'Authorization': f"Bearer {access_token}",
            'User-Agent': 'JiRobot-Dashboard/1.0',
        },
    )
    try:
        with urllib.request.urlopen(guilds_req, timeout=15) as res:
            guilds_data = json.loads(res.read().decode('utf-8'))
    except Exception as exc:
        guilds_data = []

    user_id = str(user_data.get('id'))
    owner_id = get_owner_id()
    is_owner = (owner_id is not None and str(owner_id) == user_id)

    # 篩選可管理的伺服器
    manageable_guilds = []

    for g in guilds_data:
        try:
            perms = int(g.get('permissions', 0))
        except (ValueError, TypeError):
            perms = 0
        is_g_owner = bool(g.get('owner', False))
        # 嚴格限制：僅有具備「伺服器擁有者」、「Administrator (0x8)」或「Manage Guild (0x20)」的伺服器才可出現在控制面板
        # 嚴格禁止加入 or is_owner！即便是機器人擁有者，在自己沒有管理權限的伺服器同樣不可見、不可更改！
        can_manage = is_g_owner or (perms & 0x8 != 0) or (perms & 0x20 != 0)
        if can_manage:
            # Session Cookie 上限約 4 KB：僅保存精簡欄位，圖示網址與機器人加入狀態於渲染時再推導
            manageable_guilds.append({
                'id': str(g['id']),
                'name': str(g.get('name') or '未命名伺服器')[:100],
                'icon': g.get('icon'),
                'owner': is_g_owner,
                'permissions': perms,
            })

    avatar_hash = user_data.get('avatar')
    avatar_url = (
        f"https://cdn.discordapp.com/avatars/{user_id}/{avatar_hash}.png"
        if avatar_hash
        else "https://cdn.discordapp.com/embed/avatars/0.png"
    )

    session['user'] = {
        'id': user_id,
        'username': user_data.get('username'),
        'global_name': user_data.get('global_name') or user_data.get('username'),
        'avatar': avatar_hash,
        'avatar_url': avatar_url,
        'is_owner': is_owner,
    }
    session['guilds'] = manageable_guilds
    session.pop('oauth_state', None)

    target_url = _normalize_safe_next_url(session.pop('login_next', None)) or url_for('panel.control_panel')
    return redirect(target_url)


@panel_bp.route('/logout')
def logout():
    """清除登入 Session 並返回首頁。"""
    session.clear()
    return redirect('/')


def is_dev_login_enabled() -> bool:
    """模擬登入是否啟用：僅在 Flask 測試模式或明確設定環境變數 ENABLE_DEV_LOGIN=1 時開放。

    每次請求即時讀取環境變數，正式環境未設定時一律關閉，避免任何人冒用擁有者身分登入。
    """
    if current_app.testing:
        return True
    return os.getenv('ENABLE_DEV_LOGIN', '').strip().lower() in ('1', 'true', 'yes', 'on')


@panel_bp.app_context_processor
def _inject_dev_login_flag():
    """將模擬登入開關提供給模板（login_error.html 依此決定是否顯示開發測試按鈕）。"""
    try:
        return {'dev_login_enabled': is_dev_login_enabled()}
    except RuntimeError:
        return {'dev_login_enabled': False}


@panel_bp.route('/api/auth/dev-login')
def dev_login():
    """供本地開發測試使用的模擬登入端點（可切換 擁有者 或 一般管理員）。

    注意：此端點僅在 Flask 測試模式或設定 ENABLE_DEV_LOGIN=1 時可用，其餘情況一律回傳 404。
    """
    if not is_dev_login_enabled():
        abort(404)
    mode = request.args.get('role', 'owner')
    owner_gid = str(get_owner_guild_id() or '1477930950288478262')
    admin_gid = '222222222222222222'

    if mode == 'owner':
        uid = str(get_owner_id() or '941935836189065236')
        session['user'] = {
            'id': uid,
            'username': 'Bot_Owner',
            'global_name': '炙彗 (機器人擁有者)',
            'avatar': None,
            'avatar_url': '/static/logo.png',
            'is_owner': True,
        }
        # 機器人擁有者只在自己具備權限的伺服器 (owner_gid) 具有管理伺服器權限
        bot_guilds = [
            {
                'id': owner_gid,
                'name': '開發者專屬伺服器 (Owner Guild)',
                'icon_url': None,
                'owner': True,
                'permissions': 8,
                'bot_in_guild': True,
            }
        ]
    elif mode == 'none':
        session['user'] = {
            'id': '777777777777777777',
            'username': 'Normal_User',
            'global_name': '普通成員 (無任何伺服器管理權限)',
            'avatar': None,
            'avatar_url': 'https://cdn.discordapp.com/embed/avatars/2.png',
            'is_owner': False,
        }
        bot_guilds = []
    else:
        session['user'] = {
            'id': '888888888888888888',
            'username': 'Server_Admin',
            'global_name': '伺服器管理員 (非擁有者)',
            'avatar': None,
            'avatar_url': 'https://cdn.discordapp.com/embed/avatars/1.png',
            'is_owner': False,
        }
        # 一般管理員只在 admin_gid 具備 Manage Guild 權限
        bot_guilds = [
            {
                'id': admin_gid,
                'name': '示範管理伺服器 (Admin)',
                'icon_url': None,
                'owner': False,
                'permissions': 32,
                'bot_in_guild': True,
            }
        ]

    session['guilds'] = bot_guilds
    target_url = (
        _normalize_safe_next_url(request.args.get('next'))
        or _normalize_safe_next_url(session.pop('login_next', None))
        or _normalize_safe_next_url(request.referrer)
        or url_for('panel.control_panel')
    )
    return redirect(target_url)


# ==============================================================================
# 控制面板主要頁面 (Control Panel HTML)
# ==============================================================================

def _render_control_panel(panel_section: str = 'home'):
    """官網控制面板共用渲染函式（支援 /panel、/panel/guild、/panel/personal、/panel/owner）。"""
    user = session.get('user')
    is_owner = is_current_user_owner()

    # 更新 Session 中各伺服器的機器人在線/加入狀態
    bot = get_bot()
    bot_guild_ids = {str(g.id) for g in bot.guilds} if bot else set()
    guilds = []
    for g in session.get('guilds', []):
        icon_hash = g.get('icon')
        guilds.append({
            **g,
            'icon_url': g.get('icon_url') or (
                f"https://cdn.discordapp.com/icons/{g.get('id')}/{icon_hash}.png" if icon_hash else None
            ),
            'bot_in_guild': str(g.get('id')) in bot_guild_ids,
        })

    # 邀請網址
    invite_url = (
        f"https://discord.com/oauth2/authorize?client_id={DISCORD_CLIENT_ID}"
        "&permissions=8&integration_type=0&scope=bot+applications.commands"
    )

    can_edit_profile = False
    personal_profile = {
        'authorized': False,
        'has_existing': False,
        'profile_url': '/profile',
        'latest_ticket': None,
    }
    if user:
        uid = str(user.get('id', '')).strip()
        uname = str(user.get('username', '')).strip().lstrip('@').lower()
        existing_prof = get_user_profile_by_user_id(uid) if uid else None
        if not existing_prof and uname:
            existing_prof = get_user_profile_by_username(uname)
        can_edit_profile = bool(has_profile_permission(uid) or existing_prof)
        target_uname = str(
            existing_prof.get('username') if existing_prof and existing_prof.get('username') else uname
        ).strip().lower()
        profile_url = f"/profile/@{target_uname}" if target_uname else "/profile"
        latest_ticket = None
        if not can_edit_profile and uid:
            user_tickets = [
                t for t in get_support_tickets(category='profile_request')
                if str(t.get('user_id', '')).strip() == uid
            ]
            if user_tickets:
                latest_ticket = max(user_tickets, key=lambda x: int(x.get('id') or 0))
        personal_profile = {
            'authorized': can_edit_profile,
            'has_existing': bool(existing_prof),
            'profile_url': profile_url,
            'latest_ticket': latest_ticket,
        }

    return render_template(
        'panel.html',
        user=user,
        is_owner=is_owner,
        can_edit_profile=can_edit_profile,
        personal_profile=personal_profile,
        panel_section=panel_section,
        guilds=guilds,
        client_id=DISCORD_CLIENT_ID,
        invite_url=invite_url,
        owner_guild_id=str(get_owner_guild_id()) if get_owner_guild_id() else None,
        ai_models=AI_PROVIDER_MODELS,
    )


@panel_bp.route('/panel')
def control_panel():
    """控制面板首頁（雙入口導覽：伺服器設定 / 個人設定）。"""
    return _render_control_panel('home')


@panel_bp.route('/panel/guild')
def control_panel_guild():
    """控制面板：伺服器設定子頁。"""
    return _render_control_panel('guild')


@panel_bp.route('/panel/personal')
def control_panel_personal():
    """控制面板：個人設定子頁（包含個人檔案與個人歌單）。"""
    return _render_control_panel('personal')


@panel_bp.route('/panel/owner')
def control_panel_owner():
    """控制面板：管理員設定子頁（僅限機器人擁有者）。"""
    if session.get('user') and not is_current_user_owner():
        return redirect(url_for('panel.control_panel'))
    return _render_control_panel('owner')


# ==============================================================================
# 伺服器通用設定 API (所有伺服器管理員可用)
# ==============================================================================

@panel_bp.route('/api/panel/guild/<guild_id>/data')
def get_guild_data(guild_id: str):
    """取得特定伺服器的頻道清單、身分組清單與目前各功能設定值。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '您沒有權限管理此伺服器'}), 403

    bot = get_bot()
    guild_obj = bot.get_guild(int(guild_id)) if (bot and guild_id.isdigit()) else None

    # 頻道清單、身分組清單、成員清單與自訂表情符號清單
    channels = []
    roles = []
    emojis = []
    members = []
    if guild_obj:
        for ch in guild_obj.text_channels:
            channels.append({
                'id': str(ch.id),
                'name': ch.name,
                'type': 'text',
            })
        for r in guild_obj.roles:
            if r.name != '@everyone':
                color_hex = f"#{r.color.value:06x}" if r.color.value else '#94a3b8'
                roles.append({
                    'id': str(r.id),
                    'name': r.name,
                    'color': color_hex,
                    'position': r.position,
                })
        roles.sort(key=lambda x: x['position'], reverse=True)
        for em in guild_obj.emojis:
            ext = 'gif' if em.animated else 'png'
            emojis.append({
                'id': str(em.id),
                'name': em.name,
                'animated': bool(em.animated),
                'raw': str(em),
                'url': f"https://cdn.discordapp.com/emojis/{em.id}.{ext}?size=48",
            })
        non_bot_members = [m for m in guild_obj.members if not m.bot]
        # 優先保留管理員與高權限成員，並限制單次最大回傳筆數（300筆），避免大型伺服器產生巨量 JSON 與 DOM 卡頓
        non_bot_members.sort(
            key=lambda x: (
                0 if (x.guild_permissions.administrator or x.guild_permissions.manage_guild) else 1,
                (x.display_name or x.name).lower(),
            )
        )
        for m in non_bot_members[:300]:
            members.append({
                'id': str(m.id),
                'name': m.display_name,
                'username': m.name,
            })

    # 讀取各模組資料庫設定
    welcome_all = load_welcome_settings()
    welcome_cfg = welcome_all.get(str(guild_id), {})

    music_all = load_music_settings()
    music_cfg = music_all.get(str(guild_id), {})

    auto_reply_all = load_auto_reply_settings()
    raw_rules = auto_reply_all.get(str(guild_id), {}).get('rules', [])
    auto_reply_rules = []
    for r in raw_rules:
        r_copy = dict(r)
        r_copy['channel_id'] = str(r['channel_id']) if r.get('channel_id') else None
        is_paused_flag = 1 if (r.get('is_paused') or not r.get('enabled', True)) else 0
        r_copy['is_paused'] = is_paused_flag
        r_copy['enabled'] = not bool(is_paused_flag)
        auto_reply_rules.append(r_copy)

    reaction_roles_all = load_reaction_roles()
    raw_reaction_messages = reaction_roles_all.get(str(guild_id), {}).get('messages', [])
    reaction_messages = []
    for m in raw_reaction_messages:
        pairs_serialized = []
        for p in (m.get('pairs') or []):
            pairs_serialized.append({
                'emoji': str(p.get('emoji') or ''),
                'role_id': str(p.get('role_id') or ''),
            })
        reaction_messages.append({
            'channel_id': str(m.get('channel_id') or ''),
            'message_id': str(m.get('message_id') or ''),
            'strict': bool(m.get('strict', True)),
            'pairs': pairs_serialized,
        })

    # 指令清單（區分「所有成員」與「管理員」，且擁有者專屬指令僅對擁有者於專屬伺服器顯示）
    commands_list = [
        {"name": "/ping", "description": "測試機器人的連線延遲", "category": "General", "permission": "所有成員"},
        {"name": "/panel", "description": "取得網頁控制面板連結按鈕", "category": "General", "permission": "所有成員"},
        {"name": "/choice", "description": "隨機選擇輸入的選項", "category": "General", "permission": "所有成員"},
        {"name": "/quotes", "description": "隨機名言或笑話", "category": "General", "permission": "所有成員"},
        {"name": "/steal", "description": "偷取表情符號並新增至伺服器", "category": "General", "permission": "管理員"},
        {"name": "/weather", "description": "查詢台澎金馬地區天氣", "category": "Weather", "permission": "所有成員"},
        {"name": "/bus", "description": "查詢全台公車到站預估時間", "category": "Bus", "permission": "所有成員"},
        {"name": "/server_info", "description": "顯示當前伺服器詳細資訊", "category": "Server Info", "permission": "所有成員"},
        {"name": "/welcome_active", "description": "啟用並設定歡迎訊息頻道與身分組", "category": "Welcome", "permission": "管理員"},
        {"name": "/welcome_inactive", "description": "停用伺服器歡迎訊息功能", "category": "Welcome", "permission": "管理員"},
        {"name": "/auto_reply_add", "description": "新增關鍵字自動回覆規則", "category": "Auto Reply", "permission": "管理員"},
        {"name": "/auto_reply_edit", "description": "編輯現有關鍵字回覆規則", "category": "Auto Reply", "permission": "管理員"},
        {"name": "/auto_reply_list", "description": "檢視本伺服器自動回覆清單", "category": "Auto Reply", "permission": "管理員"},
        {"name": "/auto_reply_remove", "description": "刪除指定關鍵字回覆規則", "category": "Auto Reply", "permission": "管理員"},
        {"name": "/reaction_roles_create", "description": "建立表符身分組面板訊息", "category": "Reaction Roles", "permission": "管理員"},
        {"name": "/reaction_roles_edit", "description": "編輯表符身分組配置", "category": "Reaction Roles", "permission": "管理員"},
        {"name": "/music_join", "description": "讓機器人加入語音頻道", "category": "Music", "permission": "所有成員"},
        {"name": "/music_leave", "description": "讓機器人離開語音頻道", "category": "Music", "permission": "所有成員"},
        {"name": "/music_play", "description": "播放歌曲、用戶歌單或透過 6 碼分享碼跨服播放", "category": "Music", "permission": "所有成員"},
        {"name": "/music_skip", "description": "跳過當前歌曲", "category": "Music", "permission": "所有成員"},
        {"name": "/music_stop", "description": "停止播放並清空佇列", "category": "Music", "permission": "所有成員"},
        {"name": "/music_queue", "description": "顯示播放佇列", "category": "Music", "permission": "所有成員"},
        {"name": "/music_playlist", "description": "查看個人歌單（分頁顯示，每頁 10 首）", "category": "Music", "permission": "所有成員"},
        {"name": "/music_playlist_create", "description": "建立個人歌單並命名（上限 1 個，500 首）", "category": "Music", "permission": "所有成員"},
        {"name": "/music_playlist_add", "description": "搜尋歌曲並新增至個人歌單", "category": "Music", "permission": "所有成員"},
        {"name": "/music_playlist_edit", "description": "編輯個人歌單（刪除、重新排序、公開設定）", "category": "Music", "permission": "所有成員"},
        {"name": "/music_playlist_remove", "description": "刪除個人歌單（附確認提示）", "category": "Music", "permission": "所有成員"},
        {"name": "/music_playlist_sync", "description": "將當前播放佇列直接同步新增至個人歌單", "category": "Music", "permission": "所有成員"},
        {"name": "/music_set_channel", "description": "設定專屬點歌頻道", "category": "Music", "permission": "管理員"},
        {"name": "/tts", "description": "文字轉語音並在語音頻道朗讀", "category": "TTS", "permission": "所有成員"},
        {"name": "/shorten", "description": "將長網址縮短為短網址", "category": "Shortener", "permission": "所有成員"},
        {"name": "/economy_daily", "description": "領取每日簽到金幣與連簽獎勵", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_hourly", "description": "領取每小時整點簽到金幣", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_balance", "description": "查詢金幣餘額與統計", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_leaderboard", "description": "檢視金幣排行榜", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_pay", "description": "轉帳金幣給其他成員", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_slots", "description": "拉霸機小遊戲賭金幣", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_gamble", "description": "擲硬幣或骰子賭金幣", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_blackjack", "description": "21點小遊戲挑戰莊家", "category": "Economy", "permission": "所有成員"},
        {"name": "/economy_scratch", "description": "九宮格刮刮樂小遊戲", "category": "Economy", "permission": "所有成員"},
        {"name": "/ai", "description": "向多供應商免費 AI 智慧閘道發問（支援圖文雙模態）", "category": "AI", "permission": "所有成員"},
        {"name": "/ai_reset", "description": "清除當前文字頻道的對話上下文記憶", "category": "AI", "permission": "所有成員"},
        {"name": "/ai_provider", "description": "查看免費 AI 提供商狀態、即時冷卻與容災鏈", "category": "AI", "permission": "所有成員"},
        {"name": "/ai_persona", "description": "設定或檢視當前頻道的專屬 AI 人設指令", "category": "AI", "permission": "所有成員"},
        {"name": "/ai_config", "description": "查看伺服器當前 AI 人設與多供應商配置", "category": "AI", "permission": "所有成員"},
        {"name": "/ai_settings", "description": "設定伺服器預設 AI 引擎與人設指令", "category": "AI", "permission": "管理員"},
        {"name": "/manage_kick", "description": "踢出成員", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_ban", "description": "封鎖成員或使用者", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_unban", "description": "解除使用者封鎖", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_timeout", "description": "禁言成員", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_untimeout", "description": "解除成員禁言", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_warn", "description": "給予成員警告", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_warnings", "description": "管理成員警告紀錄", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_purge", "description": "批次清理頻道訊息", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_slowmode", "description": "設定頻道慢速模式", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_lock", "description": "鎖定頻道發言", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_unlock", "description": "解除頻道鎖定", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_channel_create", "description": "建立頻道", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_channel_edit", "description": "編輯頻道設定", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_channel_delete", "description": "刪除頻道", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_announce", "description": "發布或編輯公告", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_pin", "description": "固定或取消固定訊息", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_role", "description": "指派或移除身分組", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_nick", "description": "修改或重設成員暱稱", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_voice", "description": "管理語音頻道成員", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_member_info", "description": "查看成員管理資訊", "category": "Manage", "permission": "管理員"},
        {"name": "/manage_msg_history", "description": "設定訊息紀錄頻道", "category": "Manage", "permission": "管理員"},
    ]

    # 關鍵防護：管理員專用指令 (owner_guild_only) 絕對不對一般使用者顯示，且僅在擁有者檢視專屬伺服器時附加
    owner_gid = str(get_owner_guild_id() or '1477930950288478262')
    if is_current_user_owner() and str(guild_id) == owner_gid:
        commands_list.extend([
            {"name": "/reload_cogs", "description": "線上熱重載指定 Cog 模組並同步指令樹", "category": "Owner / System", "permission": "管理員", "owner_guild_only": True},
            {"name": "/economy_admin", "description": "開啟經濟系統參數控制面板與管理使用者金幣", "category": "Owner / Economy", "permission": "管理員", "owner_guild_only": True},
            {"name": "/bot_steal", "description": "偷取表情符號並新增至機器人的表情符號", "category": "Owner / General", "permission": "管理員", "owner_guild_only": True},
        ])

    # 以機器人實際註冊的斜線指令樹校正上方清單：移除已下架指令、補上新加入但尚未列入的指令，避免清單與實際指令脫節
    commands_list = _merge_live_slash_commands(
        commands_list,
        owner_gid,
        include_owner_guild=is_current_user_owner() and str(guild_id) == owner_gid,
    )

    ai_cfg = get_guild_ai_settings(str(guild_id))
    ai_authorized = is_guild_ai_authorized(str(guild_id), owner_gid)
    from cogs.llm_router import router
    ai_providers_status = router.get_providers_status()

    return jsonify({
        'status': 'ok',
        'guild_id': str(guild_id),
        'guild_name': guild_obj.name if guild_obj else '未命名伺服器',
        'bot_in_guild': guild_obj is not None,
        'is_owner_guild': (str(guild_id) == owner_gid),
        'ai_authorized': ai_authorized,
        'channels': channels,
        'roles': roles,
        'members': members,
        'emojis': emojis,
        'welcome': {
            'welcome_channel_id': str(welcome_cfg.get('welcome_channel_id') or ''),
            'rules_channel_id': str(welcome_cfg.get('rules_channel_id') or ''),
            'role_channel_id': str(welcome_cfg.get('role_channel_id') or ''),
            'auto_role_id': str(welcome_cfg.get('auto_role_id') or ''),
        },
        'music': {
            'music_channel_id': str(music_cfg.get('music_channel_id') or ''),
        },
        'manage': {
            'msg_history': _serialize_msg_history(str(guild_id), guild_obj),
            'warnings': _serialize_guild_warnings(str(guild_id), guild_obj),
        },
        'bot_profile': _serialize_bot_profile(str(guild_id), guild_obj),
        'ai': {
            'is_enabled': bool(ai_cfg.get('is_enabled', True)),
            'use_container': bool(ai_cfg.get('use_container', True)),
            'model': str(ai_cfg.get('model') or 'auto'),
            'instruction': str(ai_cfg.get('instruction') or ''),
            'channel_id': str(ai_cfg.get('channel_id') or ''),
            'temperature': float(ai_cfg.get('temperature', 0.7)),
            'max_tokens': int(ai_cfg.get('max_tokens', 3000)),
        },
        'ai_providers': ai_providers_status,
        'auto_reply_rules': auto_reply_rules,
        'reaction_roles_messages': reaction_messages,
        'commands': commands_list,
    })


def _parse_optional_snowflake(raw: Any, label: str) -> Optional[int]:
    """解析選填之 Discord ID（頻道／身分組／規則等）：空值回傳 None，格式錯誤拋出帶繁中說明的 ValueError。"""
    if raw is None or raw == '' or raw is False:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if not text.isdigit() or len(text) > 20:
        raise ValueError(f'{label}格式無效')
    return int(text)


def _check_ids_belong_to_guild(
    guild_id: str,
    channel_ids: tuple = (),
    role_ids: tuple = (),
) -> Optional[str]:
    """確認頻道與身分組 ID 皆屬於指定伺服器，避免寫入其他伺服器的 ID。

    機器人離線或未快取該伺服器（單機測試）時略過檢查並回傳 None；不符時回傳錯誤訊息。
    """
    guild_obj = _get_live_guild(guild_id)
    if guild_obj is None:
        return None
    for cid in channel_ids:
        if cid is not None and guild_obj.get_channel(int(cid)) is None:
            return f'❌ 頻道 ID {cid} 不屬於此伺服器'
    for rid in role_ids:
        if rid is not None and guild_obj.get_role(int(rid)) is None:
            return f'❌ 身分組 ID {rid} 不屬於此伺服器'
    return None


@panel_bp.route('/api/panel/guild/<guild_id>/ai', methods=['POST'])
def save_guild_ai(guild_id: str):
    """儲存或重設伺服器的 AI 智慧助手與人設配置 (OpenRouter)。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    owner_gid = str(get_owner_guild_id() or '1477930950288478262')
    if not is_guild_ai_authorized(str(guild_id), owner_gid):
        return jsonify({'status': 'error', 'message': '本伺服器尚未獲得 AI 功能封測授權，無法修改 AI 設定'}), 403

    payload = request.get_json(silent=True) or {}
    action = payload.get('action', 'save')

    if action in ('clear', 'reset'):
        delete_guild_ai_settings(str(guild_id))
        _sync_cog_settings('AI')
        updated = get_guild_ai_settings(str(guild_id))
        return jsonify({
            'status': 'ok',
            'message': 'AI 設定已成功重設為系統預設值！',
            'ai': {
                'is_enabled': bool(updated.get('is_enabled', True)),
                'use_container': bool(updated.get('use_container', True)),
                'model': str(updated.get('model') or 'auto'),
                'instruction': str(updated.get('instruction') or ''),
                'channel_id': str(updated.get('channel_id') or ''),
                'temperature': float(updated.get('temperature', 0.7)),
                'max_tokens': int(updated.get('max_tokens', 3000)),
            },
        })

    is_enabled = bool(payload.get('is_enabled', True))
    use_container = (
        bool(payload.get('use_container'))
        if 'use_container' in payload
        else bool(get_guild_ai_settings(str(guild_id)).get('use_container', True))
    )
    model = str(payload.get('model') or '').strip()
    instruction = payload.get('instruction')
    try:
        channel_id = _parse_optional_snowflake(payload.get('channel_id'), 'AI 對話頻道')
    except ValueError as exc:
        return jsonify({'status': 'error', 'message': f'❌ {exc}'}), 400
    ids_error = _check_ids_belong_to_guild(guild_id, channel_ids=(channel_id,))
    if ids_error:
        return jsonify({'status': 'error', 'message': ids_error}), 400
    temperature = payload.get('temperature')
    max_tokens = payload.get('max_tokens')

    settings = {
        'is_enabled': is_enabled,
        'use_container': use_container,
        'model': model,
        'instruction': instruction,
        'channel_id': channel_id,
        'temperature': temperature,
        'max_tokens': max_tokens,
    }

    save_guild_ai_settings(str(guild_id), settings)
    _sync_cog_settings('AI')
    updated = get_guild_ai_settings(str(guild_id))

    return jsonify({
        'status': 'ok',
        'message': 'AI 智慧助手與人設個人化設定已成功儲存！',
        'ai': {
            'is_enabled': bool(updated.get('is_enabled', True)),
            'use_container': bool(updated.get('use_container', True)),
            'model': str(updated.get('model') or 'auto'),
            'instruction': str(updated.get('instruction') or ''),
            'channel_id': str(updated.get('channel_id') or ''),
            'temperature': float(updated.get('temperature', 0.7)),
            'max_tokens': int(updated.get('max_tokens', 3000)),
        },
    })


@panel_bp.route('/api/panel/ai/providers')
def get_ai_providers():
    """取得所有免費 AI 提供商當前的在線與冷卻狀態。"""
    from cogs.llm_router import router
    return jsonify({
        'status': 'ok',
        'providers': router.get_providers_status(),
    })


@panel_bp.route('/api/panel/guild/<guild_id>/welcome', methods=['POST'])
def save_guild_welcome(guild_id: str):
    """儲存或停用伺服器的歡迎訊息設定。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    action = payload.get('action', 'save')

    all_data = load_welcome_settings()
    if action == 'clear':
        if str(guild_id) in all_data:
            del all_data[str(guild_id)]
            save_welcome_settings(all_data)
        return jsonify({'status': 'ok', 'message': '歡迎訊息設定已停用並清除'})

    try:
        welcome_channel_id = _parse_optional_snowflake(payload.get('welcome_channel_id'), '歡迎頻道')
        rules_channel_id = _parse_optional_snowflake(payload.get('rules_channel_id'), '規則頻道')
        role_channel_id = _parse_optional_snowflake(payload.get('role_channel_id'), '身分組領取頻道')
        auto_role_id = _parse_optional_snowflake(payload.get('auto_role_id'), '自動身分組')
    except ValueError as exc:
        return jsonify({'status': 'error', 'message': f'❌ {exc}'}), 400

    ids_error = _check_ids_belong_to_guild(
        guild_id,
        channel_ids=(welcome_channel_id, rules_channel_id, role_channel_id),
        role_ids=(auto_role_id,),
    )
    if ids_error:
        return jsonify({'status': 'error', 'message': ids_error}), 400

    all_data[str(guild_id)] = {
        'welcome_channel_id': welcome_channel_id,
        'rules_channel_id': rules_channel_id,
        'role_channel_id': role_channel_id,
        'auto_role_id': auto_role_id,
    }
    save_welcome_settings(all_data)
    return jsonify({'status': 'ok', 'message': '歡迎訊息設定已成功儲存！'})


@panel_bp.route('/api/panel/guild/<guild_id>/music', methods=['POST'])
def save_guild_music(guild_id: str):
    """儲存或解綁伺服器的音樂點歌專屬文字頻道。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    try:
        music_channel_id = _parse_optional_snowflake(payload.get('music_channel_id'), '點歌頻道')
    except ValueError as exc:
        return jsonify({'status': 'error', 'message': f'❌ {exc}'}), 400
    ids_error = _check_ids_belong_to_guild(guild_id, channel_ids=(music_channel_id,))
    if ids_error:
        return jsonify({'status': 'error', 'message': ids_error}), 400

    all_data = load_music_settings()
    if not music_channel_id:
        if str(guild_id) in all_data:
            del all_data[str(guild_id)]
            save_music_settings(all_data)
        return jsonify({'status': 'ok', 'message': '專屬點歌頻道已解除綁定（所有文字頻道皆可使用點歌指令）'})

    all_data[str(guild_id)] = {'music_channel_id': music_channel_id}
    save_music_settings(all_data)
    return jsonify({'status': 'ok', 'message': '專屬點歌文字頻道已成功設定！'})


# ==============================================================================
# 伺服器管理模組 (Manage Module) 網頁控制面板 API
# ==============================================================================


def _get_live_guild(guild_id: str) -> Optional[discord.Guild]:
    """安全取得連線中機器人所屬的伺服器物件。"""
    bot = get_bot()
    if bot and str(guild_id).isdigit():
        return bot.get_guild(int(guild_id))
    return None


async def _resolve_guild_text_channel(guild_obj: Any, channel_id: int) -> Optional[discord.TextChannel]:
    """僅在指定伺服器內取得文字頻道；快取未命中時改以伺服器範圍 API 查詢並再次確認所屬伺服器，
    嚴禁以 bot.fetch_channel 取得其他伺服器的頻道（防止跨伺服器發送或刪除訊息）。"""
    if guild_obj is None or not channel_id:
        return None
    ch = guild_obj.get_channel(int(channel_id))
    if isinstance(ch, discord.TextChannel):
        return ch
    fetch_fn = getattr(guild_obj, 'fetch_channel', None)
    if not callable(fetch_fn):
        return None
    try:
        fetched = await fetch_fn(int(channel_id))
    except Exception:
        return None
    if not isinstance(fetched, discord.TextChannel):
        return None
    if getattr(getattr(fetched, 'guild', None), 'id', None) != getattr(guild_obj, 'id', None):
        return None
    return fetched


def _validate_reaction_role_ids(guild_id: str, role_ids: list[int]) -> Optional[str]:
    """驗證表符身分組可發放之身分組：必須屬於該伺服器、不可為 @everyone 或整合管理身分組，
    且位階須低於機器人與操作者（非伺服器擁有者時）的最高身分組，防止透過面板自我提權。

    回傳錯誤訊息字串；驗證通過或機器人離線（單機測試）時回傳 None。
    """
    bot = get_bot()
    if not (bot and getattr(bot, 'loop', None) and bot.loop.is_running() and str(guild_id).isdigit()):
        return None
    user = session.get('user') or {}
    try:
        actor_id = int(user.get('id'))
    except (TypeError, ValueError):
        return '無法確認登入身分，請重新登入'

    async def _check() -> Optional[str]:
        guild_obj = bot.get_guild(int(guild_id))
        if guild_obj is None:
            return '機器人尚未加入此伺服器'
        me = getattr(guild_obj, 'me', None)
        me_top = getattr(me, 'top_role', None)
        actor_is_owner = getattr(guild_obj, 'owner_id', None) == actor_id
        actor = None
        if not actor_is_owner:
            actor = guild_obj.get_member(actor_id)
            if actor is None:
                try:
                    actor = await guild_obj.fetch_member(actor_id)
                except Exception:
                    actor = None
            if actor is None:
                return '無法確認您在此伺服器的身分組位階，請稍後再試'
        for rid in role_ids:
            role = guild_obj.get_role(int(rid))
            if role is None:
                return f'身分組 ID {rid} 不屬於此伺服器'
            if role.is_default() or role.managed:
                return f'身分組「{role.name}」為系統或整合管理身分組，無法設定為可領取身分組'
            if me_top is not None and role >= me_top:
                return f'身分組「{role.name}」位階不低於機器人最高身分組，機器人無法發放'
            if actor is not None and role >= actor.top_role:
                return f'身分組「{role.name}」位階不低於您的最高身分組，無法設定為可領取身分組'
        return None

    try:
        return run_coroutine_threadsafe(_check(), timeout=10)
    except Exception as exc:
        print(f"⚠️ 驗證表符身分組時發生例外: {redact_secrets(str(exc))}")
        return '暫時無法驗證身分組，請稍後再試'


def _serialize_msg_history(guild_id: str, guild_obj: Optional[discord.Guild]) -> dict[str, Any]:
    """序列化伺服器訊息紀錄設定，供前端呈現狀態與表單預設值。"""
    cfg = get_message_history_settings(str(guild_id)) or {}
    log_channel_id = str(cfg.get('log_channel_id') or '')
    enabled = bool(cfg.get('enabled', False))
    channel_exists = None
    everyone_visible = None

    if guild_obj is not None and log_channel_id.isdigit():
        ch = guild_obj.get_channel(int(log_channel_id))
        channel_exists = isinstance(ch, discord.TextChannel)
        if channel_exists:
            try:
                ow = ch.overwrites_for(guild_obj.default_role)
                if ow is not None and ow.view_channel is False:
                    everyone_visible = False
                else:
                    everyone_visible = bool(ch.permissions_for(guild_obj.default_role).view_channel)
            except Exception:
                everyone_visible = None

    return {
        'enabled': enabled,
        'log_channel_id': log_channel_id,
        'channel_exists': channel_exists,
        'everyone_visible': everyone_visible,
    }


def _serialize_guild_warnings(guild_id: str, guild_obj: Optional[discord.Guild]) -> list[dict[str, Any]]:
    """序列化伺服器成員警告紀錄清單（Snowflake ID 轉為字串以確保 JS 精度）。"""
    rows = get_guild_moderation_warnings(str(guild_id), limit=200)
    out = []
    for row in rows:
        uid = int(row['user_id'])
        mid = int(row['moderator_id'])
        target_member = guild_obj.get_member(uid) if guild_obj else None
        mod_member = guild_obj.get_member(mid) if guild_obj else None
        out.append({
            'id': int(row['id']),
            'user_id': str(uid),
            'user_name': target_member.display_name if target_member else f'成員 {uid}',
            'moderator_id': str(mid),
            'moderator_name': mod_member.display_name if mod_member else (f'管理員 {mid}' if mid else '控制面板'),
            'reason': str(row['reason'] or ''),
            'created_at': float(row['created_at'] or 0.0),
        })
    return out


@panel_bp.route('/api/panel/guild/<guild_id>/manage/msg-history', methods=['POST'])
def save_guild_manage_msg_history(guild_id: str):
    """儲存、停用或自動建立伺服器的訊息修改與刪除紀錄頻道。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    action = str(payload.get('action') or 'save').strip().lower()
    actor_raw = (session.get('user') or {}).get('id')
    actor_id = int(actor_raw) if str(actor_raw or '').isdigit() else 0
    guild_obj = _get_live_guild(guild_id)
    bot = get_bot()

    if action in ('disable', 'clear'):
        disable_message_history(guild_id, updated_by=actor_id)
        _sync_cog_settings('Manage')
        return jsonify({
            'status': 'ok',
            'message': '已停用訊息修改與刪除紀錄功能',
            'msg_history': _serialize_msg_history(str(guild_id), guild_obj),
        })

    if action == 'create_channel':
        admin_only = bool(payload.get('admin_only', True))
        if not (bot and getattr(bot, 'loop', None) and bot.loop.is_running() and guild_obj is not None):
            return jsonify({'status': 'error', 'message': '機器人尚未連線至此伺服器，無法自動建立頻道'}), 400

        async def _create_log_channel():
            g = bot.get_guild(int(guild_id))
            if g is None:
                raise RuntimeError('找不到目標伺服器')
            bm = g.me or (g.get_member(bot.user.id) if bot.user else None)
            if bm is None:
                raise RuntimeError('無法取得機器人在該伺服器的成員資訊')
            perms = bm.guild_permissions
            if not perms.administrator:
                if not perms.manage_channels:
                    raise RuntimeError('機器人缺少「管理頻道」權限')
                if admin_only and not perms.manage_roles:
                    raise RuntimeError('機器人缺少「管理身分組」權限，無法設為僅管理員可見')

            create_kwargs: dict[str, Any] = {
                'name': '訊息紀錄',
                'topic': '訊息編輯與刪除紀錄（預設僅管理員可見）',
                'reason': f'透過網頁控制面板建立訊息紀錄頻道（操作者 ID：{actor_id}）',
            }
            if admin_only:
                create_kwargs['overwrites'] = {
                    g.default_role: discord.PermissionOverwrite(view_channel=False),
                    bm: discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=True,
                        embed_links=True,
                        read_message_history=True,
                    ),
                }
            ch = await g.create_text_channel(**create_kwargs)
            try:
                vis_note = '🔒 僅管理員可見' if admin_only else '🔓 預設權限'
                intro = discord.Embed(
                    title='📜 訊息紀錄頻道',
                    description=f'自動記錄伺服器內的訊息編輯與刪除事件（{vis_note}）。',
                    color=discord.Color.blurple(),
                    timestamp=discord.utils.utcnow(),
                )
                await ch.send(embed=intro, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass
            return {'id': str(ch.id), 'name': ch.name}

        try:
            created_info = run_coroutine_threadsafe(_create_log_channel(), timeout=15)
        except RuntimeError as exc:
            return jsonify({'status': 'error', 'message': f'❌ 建立紀錄頻道失敗：{exc}'}), 400
        except discord.Forbidden:
            return jsonify({'status': 'error', 'message': '❌ 建立紀錄頻道失敗：機器人權限不足'}), 400
        except Exception as exc:
            print(f"⚠️ 建立訊息紀錄頻道失敗: {redact_secrets(str(exc))}")
            return jsonify({'status': 'error', 'message': '❌ 建立紀錄頻道失敗，請稍後再試'}), 400

        set_message_history_channel(guild_id, int(created_info['id']), updated_by=actor_id, enabled=True)
        _sync_cog_settings('Manage')
        return jsonify({
            'status': 'ok',
            'message': f"已建立訊息紀錄頻道 #{created_info['name']}！",
            'created_channel': created_info,
            'msg_history': _serialize_msg_history(str(guild_id), _get_live_guild(guild_id)),
        })

    if action != 'save':
        return jsonify({'status': 'error', 'message': '不支援的操作類型'}), 400

    enabled = bool(payload.get('enabled', False))
    channel_id_str = str(payload.get('log_channel_id') or '').strip()
    admin_only = bool(payload.get('admin_only', True))

    if not enabled:
        if channel_id_str.isdigit():
            set_message_history_channel(guild_id, int(channel_id_str), updated_by=actor_id, enabled=False)
        else:
            disable_message_history(guild_id, updated_by=actor_id)
        _sync_cog_settings('Manage')
        return jsonify({
            'status': 'ok',
            'message': '訊息紀錄設定已儲存（目前已停用）',
            'msg_history': _serialize_msg_history(str(guild_id), guild_obj),
        })

    if not channel_id_str or not channel_id_str.isdigit():
        return jsonify({'status': 'error', 'message': '請選擇訊息紀錄頻道，或點擊「自動建立」'}), 400

    if bot and getattr(bot, 'loop', None) and bot.loop.is_running() and guild_obj is not None:
        async def _verify_and_restrict_channel():
            g = bot.get_guild(int(guild_id))
            if g is None:
                raise RuntimeError('找不到目標伺服器')
            ch = g.get_channel(int(channel_id_str))
            if not isinstance(ch, discord.TextChannel):
                raise RuntimeError('找不到指定的文字頻道')
            bm = g.me or (g.get_member(bot.user.id) if bot.user else None)
            if bm is None:
                raise RuntimeError('無法取得機器人成員資訊')

            ch_perms = ch.permissions_for(bm)
            if not ch_perms.administrator:
                missing = []
                if not ch_perms.view_channel:
                    missing.append('檢視頻道')
                if not ch_perms.send_messages:
                    missing.append('發送訊息')
                if not ch_perms.embed_links:
                    missing.append('嵌入連結')
                if missing:
                    raise RuntimeError(f"機器人在 #{ch.name} 缺少權限：{'、'.join(missing)}")

            ow = ch.overwrites_for(g.default_role)
            everyone_visible = False if (ow is not None and ow.view_channel is False) else bool(
                ch.permissions_for(g.default_role).view_channel
            )
            if admin_only and everyone_visible:
                if not ch_perms.administrator and not ch_perms.manage_roles:
                    raise RuntimeError(f"機器人在 #{ch.name} 缺少「管理身分組」權限，無法設為僅管理員可見")
                reason = f'透過網頁控制面板設為預設僅管理員可見（操作者 ID：{actor_id}）'
                bot_ow = ch.overwrites_for(bm)
                bot_ow.view_channel = True
                bot_ow.send_messages = True
                bot_ow.embed_links = True
                bot_ow.read_message_history = True
                await ch.set_permissions(bm, overwrite=bot_ow, reason=reason)
                everyone_ow = ch.overwrites_for(g.default_role)
                everyone_ow.view_channel = False
                await ch.set_permissions(g.default_role, overwrite=everyone_ow, reason=reason)

        try:
            run_coroutine_threadsafe(_verify_and_restrict_channel(), timeout=15)
        except RuntimeError as exc:
            return jsonify({'status': 'error', 'message': f'❌ {exc}'}), 400
        except discord.Forbidden:
            return jsonify({'status': 'error', 'message': '❌ 機器人權限不足，無法調整紀錄頻道權限'}), 400
        except Exception as exc:
            print(f"⚠️ 設定訊息紀錄頻道失敗: {redact_secrets(str(exc))}")
            return jsonify({'status': 'error', 'message': '❌ 設定紀錄頻道失敗，請稍後再試'}), 400

    set_message_history_channel(guild_id, int(channel_id_str), updated_by=actor_id, enabled=True)
    _sync_cog_settings('Manage')
    return jsonify({
        'status': 'ok',
        'message': '訊息紀錄頻道設定已成功儲存！',
        'msg_history': _serialize_msg_history(str(guild_id), _get_live_guild(guild_id)),
    })


@panel_bp.route('/api/panel/guild/<guild_id>/manage/warnings/add', methods=['POST'])
def add_guild_manage_warning(guild_id: str):
    """從控制面板新增一筆成員警告紀錄。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    user_id_str = str(payload.get('user_id') or '').strip()
    reason = str(payload.get('reason') or '').strip()

    if not user_id_str or not user_id_str.isdigit():
        return jsonify({'status': 'error', 'message': '請選擇有效的目標成員'}), 400
    if not reason:
        return jsonify({'status': 'error', 'message': '警告原因不得為空白'}), 400
    if len(reason) > 500:
        return jsonify({'status': 'error', 'message': '警告原因不可超過 500 字元'}), 400

    actor_raw = (session.get('user') or {}).get('id')
    actor_id = int(actor_raw) if str(actor_raw or '').isdigit() else 0
    target_uid = int(user_id_str)
    if actor_id and target_uid == actor_id:
        return jsonify({'status': 'error', 'message': '無法對自己發送警告'}), 400

    guild_obj = _get_live_guild(guild_id)
    if guild_obj is not None:
        if target_uid == guild_obj.owner_id:
            return jsonify({'status': 'error', 'message': '無法對伺服器擁有者執行警告'}), 400
        target_member = guild_obj.get_member(target_uid)
        if target_member is not None and target_member.bot:
            return jsonify({'status': 'error', 'message': '無法對機器人執行警告'}), 400

    add_moderation_warning(guild_id, target_uid, actor_id, reason)
    return jsonify({
        'status': 'ok',
        'message': '已新增成員警告紀錄！',
        'warnings': _serialize_guild_warnings(str(guild_id), guild_obj),
    })


@panel_bp.route('/api/panel/guild/<guild_id>/manage/warnings/delete', methods=['POST'])
def delete_guild_manage_warning(guild_id: str):
    """從控制面板刪除單筆成員警告紀錄。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    warning_id_raw = payload.get('warning_id')
    user_id_str = str(payload.get('user_id') or '').strip()

    try:
        warning_id = int(warning_id_raw)
    except (TypeError, ValueError):
        return jsonify({'status': 'error', 'message': '無效的警告編號'}), 400
    if warning_id <= 0 or not user_id_str.isdigit():
        return jsonify({'status': 'error', 'message': '無效的成員或警告參數'}), 400

    deleted = remove_moderation_warning(guild_id, int(user_id_str), warning_id)
    if not deleted:
        return jsonify({'status': 'error', 'message': '找不到指定的警告紀錄'}), 404

    return jsonify({
        'status': 'ok',
        'message': f'已刪除警告 #{warning_id}',
        'warnings': _serialize_guild_warnings(str(guild_id), _get_live_guild(guild_id)),
    })


@panel_bp.route('/api/panel/guild/<guild_id>/manage/warnings/clear', methods=['POST'])
def clear_guild_manage_warnings(guild_id: str):
    """從控制面板清空指定成員的全部警告紀錄。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    user_id_str = str(payload.get('user_id') or '').strip()
    if not user_id_str or not user_id_str.isdigit():
        return jsonify({'status': 'error', 'message': '請指定有效的目標成員'}), 400

    cleared = clear_moderation_warnings(guild_id, int(user_id_str))
    return jsonify({
        'status': 'ok',
        'message': f'已清空該成員的 {cleared} 筆警告紀錄',
        'cleared_count': cleared,
        'warnings': _serialize_guild_warnings(str(guild_id), _get_live_guild(guild_id)),
    })


# ==============================================================================
# 伺服器機器人檔案設定 (Bot Profile Settings) API
# ==============================================================================


def _get_bot_member_in_guild(guild_obj: Optional[discord.Guild]) -> Any:
    """安全取得機器人在目標伺服器內的 Member 物件（相容測試用精簡 FakeGuild）。"""
    if guild_obj is None:
        return None
    me = getattr(guild_obj, 'me', None)
    if me is not None:
        return me
    bot = get_bot()
    bot_user = getattr(bot, 'user', None) if bot is not None else None
    bot_uid = getattr(bot_user, 'id', None)
    get_member_fn = getattr(guild_obj, 'get_member', None)
    if bot_uid is not None and callable(get_member_fn):
        try:
            return get_member_fn(int(bot_uid))
        except Exception:
            return None
    return None


def _asset_url(asset: Any) -> str:
    """安全取得 Discord Asset 物件之 URL 字串。"""
    if asset is None:
        return ''
    url = getattr(asset, 'url', None)
    if url:
        return str(url)
    if isinstance(asset, str):
        return asset
    return ''


def _role_color_int(color_obj: Any) -> int:
    """安全將 discord.Color 或整數轉為 24 位元色彩整數。"""
    if color_obj is None:
        return 0
    if isinstance(color_obj, int):
        return max(0, color_obj)
    val = getattr(color_obj, 'value', None)
    if val is not None:
        try:
            return max(0, int(val))
        except (TypeError, ValueError):
            return 0
    return 0


def _is_role_editable_by_bot(role_obj: Any, top_pos: int) -> bool:
    """檢查指定身分組是否可由機器人修改（非 @everyone 且階層嚴格低於機器人最高身分組）。"""
    if role_obj is None:
        return False
    is_default_fn = getattr(role_obj, 'is_default', None)
    if callable(is_default_fn) and is_default_fn():
        return False
    if str(getattr(role_obj, 'name', '') or '') == '@everyone':
        return False
    try:
        pos = int(getattr(role_obj, 'position', 0))
    except (TypeError, ValueError):
        pos = 0
    return pos < top_pos


async def _cleanup_legacy_panel_color_role(
    guild_obj: Any,
    me: Any,
    existing_cfg: dict[str, Any],
    *,
    can_roles: bool,
    reason: str,
) -> str:
    """若過去版本曾由面板建立過獨立的「顏色」身分組，於儲存或重設時安全清除之。"""
    if not existing_cfg.get('color_role_managed_by_panel'):
        return ''
    legacy_rid = str(existing_cfg.get('color_role_id') or '').strip()
    if not legacy_rid or not legacy_rid.isdigit() or guild_obj is None:
        return ''
    get_role_fn = getattr(guild_obj, 'get_role', None)
    legacy_role = get_role_fn(int(legacy_rid)) if callable(get_role_fn) else None
    if legacy_role is None:
        return ''
    if not can_roles:
        return '面板曾建立過舊版「顏色」身分組，但機器人目前缺少「管理身分組」權限，無法自動移除'
    me_top = int(getattr(getattr(me, 'top_role', None), 'position', 0) or 0)
    if not _is_role_editable_by_bot(legacy_role, me_top):
        return '舊版「顏色」身分組位階不低於機器人最高身分組，無法自動移除'
    try:
        await legacy_role.delete(reason=reason)
    except (discord.Forbidden, discord.HTTPException):
        return '無法自動移除舊版「顏色」身分組，請手動確認伺服器身分組清單'
    return ''


BOT_COLOR_ROLE_SUFFIX = ' 顏色'


def _find_bot_original_role(me: Any, bot_uid: Any) -> Any:
    """找出機器人原有的整合身分組（tags.bot_id 指向自身），作為顏色同步的首選目標。"""
    if me is None or bot_uid is None:
        return None
    for role in getattr(me, 'roles', None) or []:
        tags = getattr(role, 'tags', None)
        if tags is not None and getattr(tags, 'bot_id', None) == bot_uid:
            return role
    return None


def _is_role_color_editable(role_obj: Any, top_pos: int) -> bool:
    """判斷身分組顏色是否可由機器人修改（排除受管理身分組與不低於機器人的階層）。"""
    if not _is_role_editable_by_bot(role_obj, top_pos):
        return False
    if bool(getattr(role_obj, 'managed', False)):
        return False
    return True


async def _sync_bot_color_role(
    guild_obj: Any,
    me: Any,
    cfg: dict[str, Any],
    *,
    bot_display_name: str,
    primary_color: str,
    color_mode: str,
    can_roles: bool,
    reason: str,
) -> tuple[Optional[int], bool, str]:
    """將選取的主要顏色同步為機器人身分組顏色。

    優先修改面板先前建立或機器人原有的身分組顏色；若原身分組受 Discord 管理（如機器人整合身分組）
    或階層不允許修改，則自動建立（或沿用同名）專屬「<機器人名稱> 顏色」身分組並指派給機器人。
    名稱特效（Display Name Effects）維持由原生樣式處理，不因本函式而改變。

    回傳 (身分組 ID, 是否由面板建立, 警告訊息)。
    """
    existing_id: Optional[int] = None
    try:
        raw_existing = cfg.get('color_role_id')
        if raw_existing is not None and str(raw_existing).strip().isdigit():
            existing_id = int(raw_existing)
    except (TypeError, ValueError):
        existing_id = None
    existing_managed = bool(cfg.get('color_role_managed_by_panel'))

    get_role = getattr(guild_obj, 'get_role', None)
    existing_role = get_role(existing_id) if (callable(get_role) and existing_id) else None
    if existing_role is None:
        existing_id = None
        existing_managed = False

    me_top = int(getattr(getattr(me, 'top_role', None), 'position', 0) or 0)
    add_roles = getattr(me, 'add_roles', None)
    wants_color = normalize_color_mode(color_mode) != 'default' and bool(str(primary_color or '').strip())

    # 1. 設為預設無色：移除面板建立的身分組，或將曾修改過的身分組顏色還原
    if not wants_color:
        if existing_role is None:
            return None, False, ''
        if existing_managed:
            if not can_roles:
                return existing_id, True, '機器人缺少「管理身分組」權限，無法移除「顏色」身分組'
            if not _is_role_editable_by_bot(existing_role, me_top):
                return existing_id, True, '「顏色」身分組位階不低於機器人最高身分組，無法自動移除'
            try:
                await existing_role.delete(reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                return existing_id, True, '無法自動移除「顏色」身分組，請手動確認伺服器身分組清單'
            return None, False, ''
        if _is_role_color_editable(existing_role, me_top):
            try:
                await existing_role.edit(color=discord.Color(0), reason=reason)
            except (discord.Forbidden, discord.HTTPException):
                return existing_id, False, '無法還原原身分組顏色，請手動確認伺服器身分組設定'
        return None, False, ''

    try:
        color_int = hex_to_int(primary_color, preserve_black=True) or 1
    except ValueError:
        return existing_id, existing_managed, '色碼格式無效，未同步身分組顏色'

    # 2. 沿用資料庫記錄的身分組
    if existing_role is not None and _is_role_color_editable(existing_role, me_top):
        try:
            await existing_role.edit(color=discord.Color(color_int), reason=reason)
            return existing_id, existing_managed, ''
        except (discord.Forbidden, discord.HTTPException):
            pass

    # 3. 嘗試修改機器人原有的身分組（受管理的身分組無法修改，將自動退回建立專屬身分組）
    bot = get_bot()
    bot_uid = getattr(getattr(bot, 'user', None), 'id', None)
    original_role = _find_bot_original_role(me, bot_uid)
    if original_role is not None and _is_role_color_editable(original_role, me_top):
        try:
            await original_role.edit(color=discord.Color(color_int), reason=reason)
            return int(getattr(original_role, 'id', 0)) or None, False, ''
        except (discord.Forbidden, discord.HTTPException):
            pass

    if not can_roles:
        return existing_id, existing_managed, '機器人缺少「管理身分組」權限，無法同步身分組顏色'

    desired_name = f"{str(bot_display_name or '機器人').strip()}{BOT_COLOR_ROLE_SUFFIX}"[:100]

    # 4. 沿用伺服器中既有的「<名稱> 顏色」身分組，避免重複建立
    for role in getattr(guild_obj, 'roles', None) or []:
        if str(getattr(role, 'name', '') or '') != desired_name:
            continue
        if not _is_role_color_editable(role, me_top):
            continue
        try:
            await role.edit(color=discord.Color(color_int), reason=reason)
            if callable(add_roles) and role not in (getattr(me, 'roles', None) or []):
                await me.add_roles(role, reason=reason)
        except (discord.Forbidden, discord.HTTPException):
            return existing_id, existing_managed, '無法更新「顏色」身分組顏色，請確認機器人權限與身分組階層'
        return int(getattr(role, 'id', 0)) or None, False, ''

    # 5. 建立專屬「顏色」身分組並指派給機器人
    create_role = getattr(guild_obj, 'create_role', None)
    if not callable(create_role):
        return existing_id, existing_managed, '機器人缺少「管理身分組」權限，無法建立「顏色」身分組'
    try:
        new_role = await create_role(name=desired_name, reason=reason)
        await new_role.edit(color=discord.Color(color_int), reason=reason)
        if callable(add_roles):
            await me.add_roles(new_role, reason=reason)
    except (discord.Forbidden, discord.HTTPException):
        return existing_id, existing_managed, '無法建立「顏色」身分組，請確認機器人「管理身分組」權限與身分組階層'

    # 盡量把顏色身分組移到機器人最高身分組之下，確保顯示的成員顏色以本身分組為準
    try:
        target_pos = me_top - 1
        if target_pos > 0 and int(getattr(new_role, 'position', 0) or 0) < target_pos:
            await new_role.edit(position=target_pos, reason=reason)
    except (discord.Forbidden, discord.HTTPException):
        pass

    return int(getattr(new_role, 'id', 0)) or None, True, ''


_bot_global_profile_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_bot_guild_member_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_BOT_GLOBAL_CACHE_TTL = 60.0
_BOT_GUILD_CACHE_TTL = 30.0
# 即時檔案查詢失敗（逾時或 REST 錯誤）後的冷卻秒數：冷卻期間直接使用既有資料，
# 避免 Discord 異常時每次開啟面板都同步卡住最長逾時秒數
_BOT_LIVE_FETCH_FAIL_COOLDOWN = 20.0
_BOT_LIVE_FETCH_TIMEOUT = 5.0
_bot_live_fetch_fail_until: dict[str, float] = {}
_bot_live_fetch_inflight: set[str] = set()


def _invalidate_bot_profile_cache(guild_id: Optional[str] = None) -> None:
    """清除機器人檔案 REST 快取，確保儲存或重設後立即取得最新頭像與橫幅。"""
    if guild_id is None:
        _bot_global_profile_cache.clear()
        _bot_guild_member_cache.clear()
        _bot_live_fetch_fail_until.clear()
        return
    suffix = f':{guild_id}'
    for key in [k for k in _bot_guild_member_cache if k == str(guild_id) or k.endswith(suffix)]:
        _bot_guild_member_cache.pop(key, None)
    for key in [k for k in _bot_live_fetch_fail_until if k == str(guild_id) or k.endswith(suffix)]:
        _bot_live_fetch_fail_until.pop(key, None)


def _normalize_style_dict(styles: Any) -> Optional[dict[str, Any]]:
    """將 Discord 原始 display_name_styles 物件正規化為 {font_id, effect_id, colors}。"""
    if not isinstance(styles, dict):
        return None
    raw_colors = styles.get('colors')
    norm_colors: list[int] = []
    if isinstance(raw_colors, (list, tuple)):
        for c in raw_colors:
            try:
                norm_colors.append(int(c))
            except (TypeError, ValueError):
                continue
    fid = styles.get('font_id')
    eid = styles.get('effect_id')
    try:
        fid_val = int(fid) if fid is not None else None
    except (TypeError, ValueError):
        fid_val = None
    try:
        eid_val = int(eid) if eid is not None else None
    except (TypeError, ValueError):
        eid_val = None
    return {
        'font_id': fid_val,
        'effect_id': eid_val,
        'colors': norm_colors,
    }


def _extract_raw_member_style(raw_member: Any) -> tuple[bool, Optional[dict[str, Any]]]:
    """從 Discord 原始成員 JSON 中安全解析 display_name_styles（字體、特效與顏色）。"""
    if not isinstance(raw_member, dict):
        return False, None

    if 'display_name_styles' in raw_member or 'display_name_style' in raw_member:
        styles = (
            raw_member.get('display_name_styles')
            if 'display_name_styles' in raw_member
            else raw_member.get('display_name_style')
        )
        return True, _normalize_style_dict(styles)

    if (
        'display_name_font_id' in raw_member
        or 'display_name_effect_id' in raw_member
        or 'display_name_colors' in raw_member
    ):
        return True, _normalize_style_dict({
            'font_id': raw_member.get('display_name_font_id'),
            'effect_id': raw_member.get('display_name_effect_id'),
            'colors': raw_member.get('display_name_colors') or [],
        })

    user_obj = raw_member.get('user')
    if isinstance(user_obj, dict) and ('display_name_styles' in user_obj or 'display_name_style' in user_obj):
        u_styles = (
            user_obj.get('display_name_styles')
            if 'display_name_styles' in user_obj
            else user_obj.get('display_name_style')
        )
        norm = _normalize_style_dict(u_styles)
        if norm is not None:
            return True, norm

    return False, None


async def _sync_discord_display_name_styles(
    bot: Any,
    guild_id: int,
    *,
    name_font: str,
    color_mode: str,
    primary_color: str,
    secondary_color: str,
    reason: str,
) -> tuple[bool, dict[str, Any], str]:
    """透過 Discord REST 同步機器人原生 Nitro 名稱字體、特效與顏色並驗證實際套用結果。"""
    norm_font = normalize_font_id(name_font)
    norm_mode = normalize_color_mode(color_mode)
    norm_c1 = (validate_hex_color(primary_color) or '') if norm_mode != 'default' else ''
    norm_c2 = (validate_hex_color(secondary_color) or '') if norm_mode == 'gradient' else ''
    intended_style = {
        'name_font': norm_font,
        'color_mode': norm_mode,
        'primary_color': norm_c1,
        'secondary_color': norm_c2,
    }
    cleared_style = {
        'name_font': 'default',
        'color_mode': 'default',
        'primary_color': '',
        'secondary_color': '',
    }

    http_obj = getattr(bot, 'http', None)
    edit_my_member_fn = getattr(http_obj, 'edit_my_member', None) if http_obj is not None else None
    if not callable(edit_my_member_fn):
        return True, intended_style, ''

    if norm_font == 'default' and norm_mode == 'default':
        try:
            await edit_my_member_fn(
                int(guild_id),
                reason=reason,
                display_name_font_id=None,
                display_name_effect_id=None,
                display_name_colors=None,
            )
        except discord.HTTPException as exc:
            if getattr(exc, 'status', None) == 400:
                await edit_my_member_fn(
                    int(guild_id),
                    reason=reason,
                    display_name_font_id=11,
                    display_name_effect_id=1,
                    display_name_colors=[],
                )
            else:
                raise
        return True, cleared_style, ''

    send_font_id = font_key_to_discord_id(norm_font) or 11
    if norm_mode == 'default':
        send_effect_id = 1
        send_colors: list[int] = []
    else:
        send_effect_id = color_mode_to_discord_effect_id(norm_mode) or 1
        c1_int = hex_to_int(norm_c1, preserve_black=True)
        if norm_mode == 'gradient':
            c2_int = hex_to_int(norm_c2, preserve_black=True)
            send_colors = [c1_int, c2_int]
        else:
            send_colors = [c1_int]

    attempts: list[tuple[str, Any]] = [
        (
            'edit_my_member(flat)',
            lambda: edit_my_member_fn(
                int(guild_id),
                reason=reason,
                display_name_font_id=send_font_id,
                display_name_effect_id=send_effect_id,
                display_name_colors=send_colors,
            ),
        ),
        (
            'edit_my_member(nested_styles)',
            lambda: edit_my_member_fn(
                int(guild_id),
                reason=reason,
                display_name_styles={
                    'font_id': send_font_id,
                    'effect_id': send_effect_id,
                    'colors': send_colors,
                },
            ),
        ),
    ]
    request_fn = getattr(http_obj, 'request', None)
    if callable(request_fn):
        attempts.append(
            (
                'PATCH /guilds/{guild_id}/profile/@me',
                lambda: request_fn(
                    discord.http.Route('PATCH', '/guilds/{guild_id}/profile/@me', guild_id=int(guild_id)),
                    json={
                        'display_name_font_id': send_font_id,
                        'display_name_effect_id': send_effect_id,
                        'display_name_colors': send_colors,
                    },
                    reason=reason,
                ),
            )
        )

    last_diag = ''
    for idx, (label, call_fn) in enumerate(attempts):
        try:
            resp = await call_fn()
        except discord.HTTPException as exc:
            last_diag = f'{label}: HTTP {getattr(exc, "status", "?")} {redact_secrets(str(exc))}'
            continue

        if isinstance(resp, dict):
            has_field, applied = _extract_raw_member_style(resp)
            if has_field and isinstance(applied, dict):
                applied_fid = applied.get('font_id')
                applied_eid = applied.get('effect_id')
                applied_colors = list(applied.get('colors') or [])
                font_ok = (applied_fid in (None, 11)) if norm_font == 'default' else (applied_fid == send_font_id)
                if norm_mode == 'default':
                    color_ok = (applied_eid in (None, 1)) and not applied_colors
                else:
                    color_ok = (applied_eid == send_effect_id) and (applied_colors == send_colors)
                if font_ok and color_ok:
                    return True, intended_style, ''
                last_diag = f'{label}: response display_name_styles={applied!r}'
            elif not has_field and idx == 0 and len(resp) == 0:
                return True, intended_style, ''
            else:
                last_diag = f'{label}: response display_name_styles={applied!r}'
        else:
            last_diag = f'{label}: non-dict response {type(resp).__name__}'

    print(
        f'[BotProfile] Discord 未套用原生樣式 font_id={send_font_id}, effect_id={send_effect_id}, '
        f'colors={send_colors} ({last_diag})'
    )
    return (
        False,
        cleared_style,
        'Discord API 未套用原生 Nitro 名稱樣式（此機器人帳號或伺服器目前可能未開放 Bot Display Name Styles），已保留其餘設定',
    )


def _collect_live_slash_commands(tree: Any, guild: Any = None) -> dict[str, Any]:
    """將指令樹中的斜線指令（含群組子指令）展開為 {"/名稱": 指令物件}。"""
    collected: dict[str, Any] = {}
    for cmd in tree.get_commands(guild=guild, type=discord.AppCommandType.chat_input):
        walk = getattr(cmd, 'walk_commands', None)
        if callable(walk):
            for sub in walk():
                if not callable(getattr(sub, 'walk_commands', None)):
                    collected[f'/{sub.qualified_name}'] = sub
        else:
            collected[f'/{cmd.name}'] = cmd
    return collected


def _merge_live_slash_commands(
    commands_list: list[dict[str, Any]],
    owner_gid: str,
    *,
    include_owner_guild: bool,
) -> list[dict[str, Any]]:
    """以機器人實際指令樹校正面板指令清單；指令樹不可用或尚未載入時原樣回傳靜態清單。"""
    bot = get_bot()
    tree = getattr(bot, 'tree', None) if bot is not None else None
    if tree is None or not callable(getattr(tree, 'get_commands', None)):
        return commands_list
    try:
        live = _collect_live_slash_commands(tree)
        owner_live: dict[str, Any] = {}
        if include_owner_guild and str(owner_gid).isdigit():
            owner_live = _collect_live_slash_commands(tree, discord.Object(id=int(owner_gid)))
    except Exception:
        return commands_list
    if not live:
        return commands_list

    all_live = {**live, **owner_live}
    live_roots = {name.split(' ', 1)[0] for name in all_live}
    merged = [entry for entry in commands_list if entry.get('name') in all_live or entry.get('name') in live_roots]
    known = {entry.get('name') for entry in merged}

    # 依既有條目推導「模組 → 分類」，讓新指令沿用同模組的分類名稱
    module_category: dict[str, str] = {}
    for entry in merged:
        cmd = all_live.get(entry.get('name'))
        module = getattr(cmd, 'module', None) if cmd is not None else None
        category = str(entry.get('category') or '')
        if module and category and not category.startswith('Owner') and module not in module_category:
            module_category[module] = category

    for name, cmd in all_live.items():
        if name in known or name.split(' ', 1)[0] in known:
            continue
        owner_only = name in owner_live and name not in live
        root = getattr(cmd, 'root_parent', None) or cmd
        perms = getattr(root, 'default_permissions', None)
        is_admin = owner_only or bool(perms is not None and getattr(perms, 'value', 0))
        base_category = module_category.get(getattr(cmd, 'module', None) or '', 'Other')
        entry = {
            'name': name,
            'description': str(getattr(cmd, 'description', '') or ''),
            'category': f'Owner / {base_category}' if owner_only else base_category,
            'permission': '管理員' if is_admin else '所有成員',
        }
        if owner_only:
            entry['owner_guild_only'] = True
        merged.append(entry)
        known.add(name)
    return merged


def _fetch_bot_live_profile_assets(guild_id: str, guild_obj: Optional[discord.Guild]) -> tuple[dict[str, Any], dict[str, Any]]:
    """透過 Discord REST (fetch_user / fetch_member) 取得即時全域橫幅與伺服器專屬頭像／橫幅，附短期快取。"""
    bot = get_bot()
    bot_user = getattr(bot, 'user', None) if bot is not None else None
    bot_uid = getattr(bot_user, 'id', None)
    if bot is None or bot_uid is None:
        return {}, {}

    now = time.monotonic()
    uid_key = str(bot_uid)
    member_key = f'{uid_key}:{guild_id}'

    cached_global = _bot_global_profile_cache.get(uid_key)
    global_data = cached_global[1] if (cached_global and (now - cached_global[0]) < _BOT_GLOBAL_CACHE_TTL) else None
    stale_global = cached_global[1] if cached_global else None

    cached_member = _bot_guild_member_cache.get(member_key)
    member_data = cached_member[1] if (cached_member and (now - cached_member[0]) < _BOT_GUILD_CACHE_TTL) else None
    stale_member = cached_member[1] if cached_member else None

    # 近期查詢失敗或已有背景刷新進行中：直接回傳既有（可能過期）資料，不再同步等待
    if now < _bot_live_fetch_fail_until.get(member_key, 0.0) or member_key in _bot_live_fetch_inflight:
        return (global_data or stale_global or {}), (member_data or stale_member or {})

    need_global = global_data is None and callable(getattr(bot, 'fetch_user', None))
    http_obj = getattr(bot, 'http', None)
    need_member = (
        member_data is None
        and guild_obj is not None
        and (
            callable(getattr(guild_obj, 'fetch_member', None))
            or callable(getattr(http_obj, 'get_member', None))
        )
    )

    loop_obj = getattr(bot, 'loop', None)
    loop_running = bool(loop_obj is not None and callable(getattr(loop_obj, 'is_running', None)) and loop_obj.is_running())

    if (need_global or need_member) and loop_running:
        async def _fetch_live_assets():
            g_res: Optional[dict[str, Any]] = None
            m_res: Optional[dict[str, Any]] = None

            if need_global:
                try:
                    fetched_user = await bot.fetch_user(int(bot_uid))
                    if fetched_user is not None:
                        accent = getattr(fetched_user, 'accent_color', None) or getattr(fetched_user, 'accent_colour', None)
                        g_res = {
                            'username': str(getattr(fetched_user, 'name', '') or ''),
                            'display_name': str(
                                getattr(fetched_user, 'global_name', None)
                                or getattr(fetched_user, 'name', None)
                                or ''
                            ),
                            'avatar_url': _asset_url(
                                getattr(fetched_user, 'display_avatar', None)
                                or getattr(fetched_user, 'avatar', None)
                            ),
                            'banner_url': _asset_url(getattr(fetched_user, 'banner', None)),
                            'banner_color': int_to_hex(_role_color_int(accent)),
                        }
                except Exception:
                    g_res = None

            if need_member and str(guild_id).isdigit():
                try:
                    live_guild = bot.get_guild(int(guild_id)) if callable(getattr(bot, 'get_guild', None)) else guild_obj
                    if live_guild is not None and callable(getattr(live_guild, 'fetch_member', None)):
                        fetched_member = await live_guild.fetch_member(int(bot_uid))
                        if fetched_member is not None:
                            m_res = {
                                'nick': getattr(fetched_member, 'nick', None),
                                'guild_avatar_url': _asset_url(getattr(fetched_member, 'guild_avatar', None)),
                                'display_avatar_url': _asset_url(getattr(fetched_member, 'display_avatar', None)),
                                'guild_banner_url': _asset_url(getattr(fetched_member, 'guild_banner', None)),
                                'display_banner_url': _asset_url(getattr(fetched_member, 'display_banner', None)),
                            }
                except Exception:
                    m_res = None

                get_raw_member = getattr(http_obj, 'get_member', None) if http_obj is not None else None
                if callable(get_raw_member):
                    try:
                        raw_member = await get_raw_member(int(guild_id), int(bot_uid))
                        has_style_field, parsed_style = _extract_raw_member_style(raw_member)
                        if has_style_field:
                            if m_res is None:
                                m_res = {}
                            m_res['display_name_style'] = parsed_style
                    except Exception:
                        pass

            return g_res, m_res

        def _store_results(fetched_g, fetched_m) -> None:
            stamp = time.monotonic()
            if fetched_g is not None:
                _bot_global_profile_cache[uid_key] = (stamp, fetched_g)
            if fetched_m is not None:
                _bot_guild_member_cache[member_key] = (stamp, fetched_m)
            if (need_global and fetched_g is None) or (need_member and fetched_m is None):
                _bot_live_fetch_fail_until[member_key] = stamp + _BOT_LIVE_FETCH_FAIL_COOLDOWN
            else:
                _bot_live_fetch_fail_until.pop(member_key, None)

        has_stale = (not need_global or stale_global is not None) and (not need_member or stale_member is not None)
        if has_stale:
            # Stale-While-Revalidate：已有過期快取時立即回傳，於 Bot 事件迴圈背景刷新
            _bot_live_fetch_inflight.add(member_key)

            def _on_done(fut) -> None:
                _bot_live_fetch_inflight.discard(member_key)
                try:
                    _store_results(*fut.result())
                except Exception:
                    _bot_live_fetch_fail_until[member_key] = time.monotonic() + _BOT_LIVE_FETCH_FAIL_COOLDOWN

            try:
                asyncio.run_coroutine_threadsafe(_fetch_live_assets(), loop_obj).add_done_callback(_on_done)
            except Exception:
                _bot_live_fetch_inflight.discard(member_key)
            return (global_data or stale_global or {}), (member_data or stale_member or {})

        try:
            fetched_g, fetched_m = run_coroutine_threadsafe(_fetch_live_assets(), timeout=_BOT_LIVE_FETCH_TIMEOUT)
            _store_results(fetched_g, fetched_m)
            if fetched_g is not None:
                global_data = fetched_g
            if fetched_m is not None:
                member_data = fetched_m
        except Exception:
            _bot_live_fetch_fail_until[member_key] = time.monotonic() + _BOT_LIVE_FETCH_FAIL_COOLDOWN

    return (global_data or stale_global or {}), (member_data or stale_member or {})


def _serialize_bot_profile(
    guild_id: str,
    guild_obj: Optional[discord.Guild],
    *,
    confirmed_style_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """整合資料庫偏好與 Discord 即時成員狀態，序列化機器人在該伺服器的檔案設定。"""
    cfg = get_guild_bot_profile(str(guild_id)) or {}
    bot = get_bot()
    bot_user = getattr(bot, 'user', None) if bot is not None else None
    me = _get_bot_member_in_guild(guild_obj)
    rest_global, rest_member = _fetch_bot_live_profile_assets(str(guild_id), guild_obj)

    bot_username = str(
        rest_global.get('username')
        or getattr(bot_user, 'name', '')
        or '炙彗JI器人'
    )
    bot_display_name = str(
        rest_global.get('display_name')
        or getattr(bot_user, 'global_name', None)
        or getattr(bot_user, 'name', None)
        or '炙彗JI器人'
    )

    saved_raw = str(cfg.get('raw_nickname') or '')
    if me is not None:
        live_nick_raw = rest_member.get('nick') if 'nick' in rest_member else getattr(me, 'nick', None)
        raw_nickname = str(live_nick_raw or '')
    else:
        raw_nickname = saved_raw

    if confirmed_style_override is not None:
        name_font = normalize_font_id(confirmed_style_override.get('name_font'))
        color_mode = normalize_color_mode(confirmed_style_override.get('color_mode'))
        primary_color = str(confirmed_style_override.get('primary_color') or '') if color_mode != 'default' else ''
        secondary_color = str(confirmed_style_override.get('secondary_color') or '') if color_mode == 'gradient' else ''
    elif 'display_name_style' in rest_member:
        st = rest_member.get('display_name_style')
        if isinstance(st, dict):
            name_font = discord_font_id_to_key(st.get('font_id'))
            raw_colors = st.get('colors') or []
            raw_eid = st.get('effect_id')
            if raw_eid == 1 and not raw_colors:
                color_mode = 'default'
                primary_color = ''
                secondary_color = ''
            else:
                color_mode = discord_effect_id_to_mode(raw_eid)
                primary_color = int_to_hex(raw_colors[0]) if len(raw_colors) >= 1 and color_mode != 'default' else ''
                secondary_color = int_to_hex(raw_colors[1]) if len(raw_colors) >= 2 and color_mode == 'gradient' else ''
        else:
            name_font = 'default'
            color_mode = 'default'
            primary_color = ''
            secondary_color = ''
    else:
        name_font = normalize_font_id(cfg.get('name_font'))
        color_mode = normalize_color_mode(cfg.get('color_mode'))
        primary_color = str(cfg.get('primary_color') or '') if color_mode != 'default' else ''
        secondary_color = str(cfg.get('secondary_color') or '') if color_mode == 'gradient' else ''

    styled_nickname = raw_nickname

    can_change_nick = True
    if me is not None:
        perms = getattr(me, 'guild_permissions', None)
        if perms is not None:
            is_admin = bool(getattr(perms, 'administrator', False))
            can_change_nick = is_admin or bool(getattr(perms, 'change_nickname', False))

    default_avatar_url = (
        rest_global.get('avatar_url')
        or _asset_url(getattr(bot_user, 'display_avatar', None) or getattr(bot_user, 'avatar', None))
    )
    guild_avatar_url = (
        rest_member.get('guild_avatar_url')
        or (_asset_url(getattr(me, 'guild_avatar', None)) if me is not None else '')
    )
    effective_avatar_url = (
        guild_avatar_url
        or default_avatar_url
        or rest_member.get('display_avatar_url')
        or (_asset_url(getattr(me, 'display_avatar', None)) if me is not None else '')
    )

    default_banner_url = (
        rest_global.get('banner_url')
        or _asset_url(getattr(bot_user, 'banner', None))
    )
    default_banner_color = str(
        rest_global.get('banner_color')
        or int_to_hex(
            _role_color_int(
                getattr(bot_user, 'accent_color', None) or getattr(bot_user, 'accent_colour', None)
            )
        )
    )
    guild_banner_url = (
        rest_member.get('guild_banner_url')
        or (_asset_url(getattr(me, 'guild_banner', None)) if me is not None else '')
    )
    effective_banner_url = (
        guild_banner_url
        or rest_member.get('display_banner_url')
        or (_asset_url(getattr(me, 'display_banner', None)) if me is not None else '')
        or default_banner_url
    )

    return {
        'bot_in_guild': guild_obj is not None and me is not None,
        'bot_username': bot_username,
        'bot_display_name': bot_display_name,
        'raw_nickname': raw_nickname,
        'name_font': name_font,
        'styled_nickname': styled_nickname,
        'color_mode': color_mode,
        'primary_color': primary_color,
        'secondary_color': secondary_color,
        'enhanced_role_colors': True,
        'can_change_nick': bool(can_change_nick),
        'can_manage_roles': True,
        'blocking_role_name': '',
        'effective_avatar_url': effective_avatar_url,
        'guild_avatar_url': guild_avatar_url,
        'default_avatar_url': default_avatar_url,
        'has_custom_avatar': bool(guild_avatar_url),
        'effective_banner_url': effective_banner_url,
        'guild_banner_url': guild_banner_url,
        'default_banner_url': default_banner_url,
        'default_banner_color': default_banner_color,
        'has_custom_banner': bool(guild_banner_url),
        'fonts': list(BOT_NAME_FONTS),
        'effects': list(BOT_NAME_EFFECTS),
    }


@panel_bp.route('/api/panel/guild/<guild_id>/bot-profile', methods=['POST'])
def save_guild_bot_profile_route(guild_id: str):
    """儲存或重設機器人在指定伺服器的檔案設定（暱稱、字體、名稱顏色、伺服器頭像與橫幅）。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    action = str(payload.get('action') or 'save').strip().lower()
    actor_raw = (session.get('user') or {}).get('id')
    actor_id = int(actor_raw) if str(actor_raw or '').isdigit() else 0
    guild_obj = _get_live_guild(guild_id)
    bot = get_bot()
    bot_online = bool(
        bot is not None
        and getattr(bot, 'loop', None) is not None
        and bot.loop.is_running()
        and guild_obj is not None
    )

    existing_cfg = get_guild_bot_profile(str(guild_id)) or {}

    if action == 'reset':
        warnings_list: list[str] = []
        if bot_online:
            async def _reset_discord_bot_profile():
                g = bot.get_guild(int(guild_id))
                if g is None:
                    raise RuntimeError('找不到目標伺服器')
                me = _get_bot_member_in_guild(g)
                if me is None:
                    raise RuntimeError('找不到機器人在該伺服器的成員資訊')

                perms = getattr(me, 'guild_permissions', None)
                is_admin = bool(getattr(perms, 'administrator', False)) if perms is not None else True
                can_nick = is_admin or (bool(getattr(perms, 'change_nickname', False)) if perms is not None else True)
                can_roles = is_admin or (bool(getattr(perms, 'manage_roles', False)) if perms is not None else True)

                reason = f'透過網頁控制面板重設機器人伺服器檔案（操作者 ID：{actor_id}）'
                edit_kwargs: dict[str, Any] = {'avatar': None, 'banner': None}
                if can_nick:
                    edit_kwargs['nick'] = None
                elif getattr(me, 'nick', None):
                    warnings_list.append('機器人缺少「更改暱稱」權限，未重設伺服器暱稱')

                await me.edit(**edit_kwargs, reason=reason)

                try:
                    await _sync_discord_display_name_styles(
                        bot,
                        int(guild_id),
                        name_font='default',
                        color_mode='default',
                        primary_color='',
                        secondary_color='',
                        reason=reason,
                    )
                except Exception:
                    warnings_list.append('機器人伺服器檔案已重設，但重設原生名稱樣式時發生錯誤')

                legacy_warn = await _cleanup_legacy_panel_color_role(
                    g,
                    me,
                    existing_cfg,
                    can_roles=can_roles,
                    reason=reason,
                )
                if legacy_warn:
                    warnings_list.append(legacy_warn)

            try:
                run_coroutine_threadsafe(_reset_discord_bot_profile(), timeout=25)
            except discord.Forbidden:
                return jsonify({'status': 'error', 'message': '機器人權限不足，無法重設伺服器檔案'}), 400
            except discord.HTTPException as exc:
                return jsonify({'status': 'error', 'message': f'Discord API 錯誤：{redact_secrets(str(exc))}'}), 400
            except Exception as exc:
                return jsonify({'status': 'error', 'message': f'重設失敗：{redact_secrets(str(exc))}'}), 400

        delete_guild_bot_profile(str(guild_id))
        _invalidate_bot_profile_cache(str(guild_id))
        res_body: dict[str, Any] = {
            'status': 'ok',
            'message': '已重設機器人在本伺服器的檔案設定！',
            'bot_profile': _serialize_bot_profile(str(guild_id), _get_live_guild(guild_id)),
        }
        if warnings_list:
            res_body['warning'] = '；'.join(warnings_list)
        return jsonify(res_body)

    if action != 'save':
        return jsonify({'status': 'error', 'message': '不支援的操作類型'}), 400

    # 1. 驗證暱稱與字體
    raw_nickname = str(payload.get('raw_nickname') or '').strip()
    if len(raw_nickname) > 32:
        return jsonify({'status': 'error', 'message': '機器人暱稱不可超過 32 個字元'}), 400

    raw_font = payload.get('name_font')
    if raw_font is not None and str(raw_font).strip() != '':
        cleaned_font = str(raw_font).strip().lower()
        if cleaned_font not in VALID_BOT_NAME_FONTS:
            return jsonify({'status': 'error', 'message': '不支援的名稱字體選項'}), 400
        name_font = cleaned_font
    else:
        name_font = 'default'

    styled_nickname = raw_nickname

    # 2. 驗證名稱顏色設定
    color_mode = str(payload.get('color_mode') or 'default').strip().lower()
    if color_mode not in VALID_COLOR_MODES:
        return jsonify({'status': 'error', 'message': '不支援的顏色模式'}), 400

    try:
        primary_color = validate_hex_color(payload.get('primary_color')) or ''
        secondary_color = validate_hex_color(payload.get('secondary_color')) or ''
    except ValueError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 400

    if color_mode == 'default':
        primary_color = ''
        secondary_color = ''
    elif color_mode == 'gradient':
        if not primary_color or not secondary_color:
            return jsonify({'status': 'error', 'message': '漸層模式需要同時設定主要與次要顏色'}), 400
    else:
        if not primary_color:
            return jsonify({'status': 'error', 'message': '請選擇名稱效果的主要顏色'}), 400
        secondary_color = ''

    # 3. 驗證並於 Flask 執行緒預先處理頭像／橫幅圖片（避免阻塞 Discord 事件迴圈）
    avatar_action = str(payload.get('avatar_action') or 'keep').strip().lower()
    banner_action = str(payload.get('banner_action') or 'keep').strip().lower()
    if avatar_action not in ('keep', 'set', 'reset') or banner_action not in ('keep', 'set', 'reset'):
        return jsonify({'status': 'error', 'message': '無效的頭像或橫幅操作類型'}), 400

    avatar_bytes: Any = discord.utils.MISSING
    if avatar_action == 'reset':
        avatar_bytes = None
    elif avatar_action == 'set':
        avatar_data = str(payload.get('avatar_data') or '').strip()
        avatar_url = str(payload.get('avatar_url') or '').strip()
        try:
            if avatar_data:
                avatar_bytes = decode_base64_image(avatar_data, max_bytes=MAX_IMAGE_BYTES)
            elif avatar_url:
                avatar_bytes = fetch_safe_image_bytes(avatar_url, max_bytes=MAX_IMAGE_BYTES)
            else:
                return jsonify({'status': 'error', 'message': '請上傳頭像圖片或提供圖片網址'}), 400
        except ValueError as exc:
            return jsonify({'status': 'error', 'message': f'頭像設定失敗：{exc}'}), 400

    banner_bytes: Any = discord.utils.MISSING
    if banner_action == 'reset':
        banner_bytes = None
    elif banner_action == 'set':
        banner_data = str(payload.get('banner_data') or '').strip()
        banner_url = str(payload.get('banner_url') or '').strip()
        try:
            if banner_data:
                banner_bytes = decode_base64_image(banner_data, max_bytes=MAX_IMAGE_BYTES)
            elif banner_url:
                banner_bytes = fetch_safe_image_bytes(banner_url, max_bytes=MAX_IMAGE_BYTES)
            else:
                return jsonify({'status': 'error', 'message': '請上傳橫幅圖片或提供圖片網址'}), 400
        except ValueError as exc:
            return jsonify({'status': 'error', 'message': f'橫幅設定失敗：{exc}'}), 400

    # 離線或未同步時保留既有身分組紀錄，避免資料庫遺失面板建立的身分組參照
    next_color_role_id = existing_cfg.get('color_role_id')
    next_managed_by_panel = bool(existing_cfg.get('color_role_managed_by_panel'))
    sync_warning = ''
    effective_saved_font = name_font
    effective_saved_color_mode = color_mode
    effective_saved_primary = primary_color
    effective_saved_secondary = secondary_color
    confirmed_style_override: Optional[dict[str, Any]] = None

    if bot_online:
        async def _apply_discord_bot_profile():
            g = bot.get_guild(int(guild_id))
            if g is None:
                raise RuntimeError('找不到目標伺服器')
            me = _get_bot_member_in_guild(g)
            if me is None:
                raise RuntimeError('無法取得機器人在該伺服器的成員資訊')

            perms = getattr(me, 'guild_permissions', None)
            is_admin = bool(getattr(perms, 'administrator', False)) if perms is not None else True
            can_nick = is_admin or (bool(getattr(perms, 'change_nickname', False)) if perms is not None else True)
            can_roles = is_admin or (bool(getattr(perms, 'manage_roles', False)) if perms is not None else True)

            reason = f'透過網頁控制面板更新機器人伺服器檔案（操作者 ID：{actor_id}）'

            # A. 套用伺服器暱稱、頭像與橫幅
            edit_kwargs: dict[str, Any] = {}
            target_nick = styled_nickname or None
            current_nick = getattr(me, 'nick', None) or None
            if target_nick != current_nick:
                if not can_nick:
                    raise RuntimeError('機器人缺少「更改暱稱」權限，無法修改伺服器暱稱')
                edit_kwargs['nick'] = target_nick

            if avatar_bytes is not discord.utils.MISSING:
                edit_kwargs['avatar'] = avatar_bytes
            if banner_bytes is not discord.utils.MISSING:
                edit_kwargs['banner'] = banner_bytes

            if edit_kwargs:
                await me.edit(**edit_kwargs, reason=reason)

            # B. 套用 Discord 原生 Nitro 名稱字體與顏色特效（不建立額外身分組）
            prev_font_key = normalize_font_id(existing_cfg.get('name_font'))
            prev_color_mode = normalize_color_mode(existing_cfg.get('color_mode'))
            style_ok = True
            applied_style = {
                'name_font': name_font,
                'color_mode': color_mode,
                'primary_color': primary_color,
                'secondary_color': secondary_color,
            }
            style_warning = ''
            if (
                name_font != 'default'
                or color_mode != 'default'
                or prev_font_key != 'default'
                or prev_color_mode != 'default'
            ):
                style_ok, applied_style, style_warning = await _sync_discord_display_name_styles(
                    bot,
                    int(guild_id),
                    name_font=name_font,
                    color_mode=color_mode,
                    primary_color=primary_color,
                    secondary_color=secondary_color,
                    reason=reason,
                )

            # C. 將選取的主要顏色同步為身分組顏色（原身分組無法修改時自動建立「<名稱> 顏色」身分組）
            bot_user_obj = getattr(bot, 'user', None)
            bot_display_name = str(
                getattr(bot_user_obj, 'global_name', None)
                or getattr(bot_user_obj, 'name', None)
                or ''
            )
            color_role_id, color_role_managed, color_warning = await _sync_bot_color_role(
                g,
                me,
                existing_cfg,
                bot_display_name=bot_display_name,
                primary_color=primary_color,
                color_mode=color_mode,
                can_roles=can_roles,
                reason=reason,
            )

            combined_warning = '；'.join(w for w in (color_warning, style_warning) if w)
            return {
                'warning': combined_warning,
                'style_ok': style_ok,
                'applied_style': applied_style,
                'color_role_id': color_role_id,
                'color_role_managed_by_panel': color_role_managed,
            }

        try:
            sync_res = run_coroutine_threadsafe(_apply_discord_bot_profile(), timeout=25)
            sync_warning = str(sync_res.get('warning') or '')
            next_color_role_id = sync_res.get('color_role_id')
            next_managed_by_panel = bool(sync_res.get('color_role_managed_by_panel'))
            applied_style = sync_res.get('applied_style') or {}
            effective_saved_font = normalize_font_id(applied_style.get('name_font'))
            effective_saved_color_mode = normalize_color_mode(applied_style.get('color_mode'))
            effective_saved_primary = str(applied_style.get('primary_color') or '')
            effective_saved_secondary = str(applied_style.get('secondary_color') or '')
            confirmed_style_override = {
                'name_font': effective_saved_font,
                'color_mode': effective_saved_color_mode,
                'primary_color': effective_saved_primary,
                'secondary_color': effective_saved_secondary,
            }
        except discord.Forbidden:
            return jsonify({'status': 'error', 'message': '機器人權限不足，無法套用伺服器檔案設定'}), 400
        except discord.HTTPException as exc:
            return jsonify({'status': 'error', 'message': f'Discord API 拒絕更新：{redact_secrets(str(exc))}'}), 400
        except Exception as exc:
            return jsonify({'status': 'error', 'message': redact_secrets(str(exc))}), 400

    save_guild_bot_profile(
        str(guild_id),
        {
            'raw_nickname': raw_nickname,
            'name_font': effective_saved_font,
            'color_mode': effective_saved_color_mode,
            'primary_color': effective_saved_primary,
            'secondary_color': effective_saved_secondary,
            'color_role_id': next_color_role_id,
            'color_role_managed_by_panel': next_managed_by_panel,
        },
        updated_by=actor_id,
    )
    _invalidate_bot_profile_cache(str(guild_id))

    resp_data: dict[str, Any] = {
        'status': 'ok',
        'message': '機器人伺服器檔案設定已成功儲存並同步至 Discord！',
        'bot_profile': _serialize_bot_profile(
            str(guild_id),
            _get_live_guild(guild_id),
            confirmed_style_override=confirmed_style_override,
        ),
    }
    if sync_warning:
        resp_data['warning'] = sync_warning
    return jsonify(resp_data)


@panel_bp.route('/api/panel/guild/<guild_id>/auto-reply/save', methods=['POST'])
def save_guild_auto_reply_rule(guild_id: str):
    """新增或修改自動回覆規則。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    rule_id = payload.get('id')
    name = (payload.get('name') or '').strip()
    keywords_raw = payload.get('keywords') or []
    replies_raw = payload.get('replies') or []
    channel_id = payload.get('channel_id')
    is_paused = 1 if payload.get('is_paused') else 0

    if isinstance(keywords_raw, str):
        keywords = [k.strip() for k in keywords_raw.split(',') if k.strip()]
    else:
        keywords = [str(k).strip() for k in keywords_raw if str(k).strip()]

    if isinstance(replies_raw, str):
        replies = [r.strip() for r in replies_raw.split('\n') if r.strip()]
    else:
        replies = [str(r).strip() for r in replies_raw if str(r).strip()]

    if not name:
        return jsonify({'status': 'error', 'message': '規則名稱不得為空'}), 400
    if not keywords:
        return jsonify({'status': 'error', 'message': '至少需要設定一個觸發關鍵字'}), 400
    if not replies:
        return jsonify({'status': 'error', 'message': '至少需要設定一則回覆內容'}), 400

    try:
        chan_val = _parse_optional_snowflake(channel_id, '生效頻道')
        rule_id_val = _parse_optional_snowflake(rule_id, '規則 ID')
    except ValueError as exc:
        return jsonify({'status': 'error', 'message': f'❌ {exc}'}), 400
    ids_error = _check_ids_belong_to_guild(guild_id, channel_ids=(chan_val,))
    if ids_error:
        return jsonify({'status': 'error', 'message': ids_error}), 400

    all_data = load_auto_reply_settings()
    guild_data = all_data.setdefault(str(guild_id), {'rules': []})
    rules = guild_data.setdefault('rules', [])

    scope_val = str(chan_val) if chan_val else 'all'

    if rule_id_val is not None:
        # 修改現有規則
        updated = False
        for r in rules:
            if str(r.get('id')) == str(rule_id_val):
                r['name'] = name[:40]
                r['keywords'] = keywords[:10]
                r['keyword'] = keywords[0]
                r['replies'] = replies[:10]
                r['reply'] = replies[0]
                r['channel_id'] = chan_val
                r['scope'] = scope_val
                r['is_paused'] = is_paused
                r['enabled'] = not bool(is_paused)
                updated = True
                break
        if not updated:
            return jsonify({'status': 'error', 'message': '找不到指定的規則 ID'}), 404
    else:
        # 新增規則 (檢查上限 10 條)
        if len(rules) >= 10:
            return jsonify({'status': 'error', 'message': '伺服器自動回覆規則已達上限（10條）'}), 400
        new_id = int(time.time() * 1000) % 100000000
        rules.append({
            'id': new_id,
            'name': name[:40],
            'keywords': keywords[:10],
            'keyword': keywords[0],
            'replies': replies[:10],
            'reply': replies[0],
            'channel_id': chan_val,
            'scope': scope_val,
            'is_paused': is_paused,
            'enabled': not bool(is_paused),
        })

    save_auto_reply_settings(all_data)
    _sync_cog_settings('AutoReply')
    return jsonify({'status': 'ok', 'message': '自動回覆規則已儲存成功！'})


@panel_bp.route('/api/panel/guild/<guild_id>/auto-reply/delete', methods=['POST'])
def delete_guild_auto_reply_rule(guild_id: str):
    """刪除指定自動回覆規則。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    rule_id = payload.get('id')
    if rule_id is None:
        return jsonify({'status': 'error', 'message': '缺少 rule_id 參數'}), 400

    all_data = load_auto_reply_settings()
    guild_data = all_data.get(str(guild_id), {})
    rules = guild_data.get('rules', [])
    new_rules = [r for r in rules if str(r.get('id')) != str(rule_id)]

    if len(rules) == len(new_rules):
        return jsonify({'status': 'error', 'message': '找不到欲刪除的規則'}), 404

    if new_rules:
        guild_data['rules'] = new_rules
    else:
        all_data.pop(str(guild_id), None)
    save_auto_reply_settings(all_data)
    _sync_cog_settings('AutoReply')
    return jsonify({'status': 'ok', 'message': '規則已成功刪除'})


@panel_bp.route('/api/panel/guild/<guild_id>/auto-reply/toggle', methods=['POST'])
def toggle_guild_auto_reply_rule(guild_id: str):
    """暫停或啟用自動回覆規則。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    rule_id = payload.get('id')
    if rule_id is None:
        return jsonify({'status': 'error', 'message': '缺少 rule_id 參數'}), 400

    all_data = load_auto_reply_settings()
    guild_data = all_data.get(str(guild_id), {})
    rules = guild_data.get('rules', [])

    found = None
    for r in rules:
        if str(r.get('id')) == str(rule_id).strip():
            currently_paused = bool(r.get('is_paused')) or not bool(r.get('enabled', True))
            new_paused = 0 if currently_paused else 1
            r['is_paused'] = new_paused
            r['enabled'] = not bool(new_paused)
            found = r
            break

    if not found:
        return jsonify({'status': 'error', 'message': '找不到指定的規則'}), 404

    save_auto_reply_settings(all_data)
    _sync_cog_settings('AutoReply')
    status_str = "已暫停" if found['is_paused'] else "已啟用"
    return jsonify({'status': 'ok', 'message': f"規則「{found.get('name')}」{status_str}", 'is_paused': found['is_paused']})


# ==============================================================================
# 表符身分組 (Reaction Roles) 網頁控制面板同步編輯 / 刪除 API
# ==============================================================================

@panel_bp.route('/api/panel/guild/<guild_id>/reaction-roles/message/<message_id>', methods=['GET'])
def get_guild_reaction_role_message(guild_id: str, message_id: str):
    """讀取指定表符身分組訊息在 Discord 頻道中的目前文字內容（供編輯彈窗預填）。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    all_data = load_reaction_roles()
    messages = all_data.get(str(guild_id), {}).get('messages', [])
    target_msg = next((m for m in messages if str(m.get('message_id')) == str(message_id)), None)
    if not target_msg:
        return jsonify({'status': 'error', 'message': '找不到該筆表符身分組配置'}), 404

    content_text = ''
    bot = get_bot()
    if bot and getattr(bot, 'loop', None) and bot.loop.is_running() and guild_id.isdigit():
        async def _fetch_content():
            guild_obj = bot.get_guild(int(guild_id))
            if not guild_obj:
                return ''
            ch_id = int(target_msg.get('channel_id') or 0)
            msg_id = int(target_msg.get('message_id') or 0)
            ch = await _resolve_guild_text_channel(guild_obj, ch_id)
            if not ch:
                return ''
            try:
                m_obj = await ch.fetch_message(msg_id)
                return m_obj.content or ''
            except Exception:
                return ''

        try:
            content_text = run_coroutine_threadsafe(_fetch_content(), timeout=8)
        except Exception:
            content_text = ''

    return jsonify({
        'status': 'ok',
        'message_id': str(target_msg.get('message_id')),
        'channel_id': str(target_msg.get('channel_id')),
        'content': content_text,
    })


@panel_bp.route('/api/panel/guild/<guild_id>/reaction-roles/create', methods=['POST'])
def create_guild_reaction_role(guild_id: str):
    """從控制面板新增表符身分組領取訊息，並同步發送至 Discord 指定文字頻道與加上表符反應。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    channel_id = str(payload.get('channel_id') or '').strip()
    if not channel_id or not channel_id.isdigit():
        return jsonify({'status': 'error', 'message': '請選擇要發送領取訊息的文字頻道'}), 400

    strict_mode = bool(payload.get('strict', True))
    raw_pairs = payload.get('pairs')
    if not isinstance(raw_pairs, list) or len(raw_pairs) == 0:
        return jsonify({'status': 'error', 'message': '請至少新增 1 組表符與身分組配對'}), 400
    if len(raw_pairs) > 20:
        return jsonify({'status': 'error', 'message': '單一訊息最多只能設定 20 組表符配對'}), 400

    cleaned_pairs = []
    seen_emojis = set()
    for idx, p in enumerate(raw_pairs, start=1):
        if not isinstance(p, dict):
            continue
        em_str = str(p.get('emoji') or '').strip()
        r_id_str = str(p.get('role_id') or '').strip()
        if not em_str:
            return jsonify({'status': 'error', 'message': f'第 {idx} 組缺少表情符號'}), 400
        if not r_id_str or not r_id_str.isdigit():
            return jsonify({'status': 'error', 'message': f'第 {idx} 組缺少有效的身分組'}), 400
        if em_str in seen_emojis:
            return jsonify({'status': 'error', 'message': f'表符 {em_str} 重複使用，每個表符只能對應一個身分組'}), 400
        seen_emojis.add(em_str)
        cleaned_pairs.append({
            'emoji': em_str,
            'role_id': int(r_id_str),
        })

    if not cleaned_pairs:
        return jsonify({'status': 'error', 'message': '表符配對不可為空'}), 400

    role_error = _validate_reaction_role_ids(guild_id, [p['role_id'] for p in cleaned_pairs])
    if role_error:
        return jsonify({'status': 'error', 'message': role_error}), 400

    all_data = load_reaction_roles()
    guild_entry = all_data.setdefault(str(guild_id), {'messages': []})
    messages = guild_entry.setdefault('messages', [])
    if len(messages) >= 10:
        return jsonify({'status': 'error', 'message': '此伺服器的表符身分組訊息已達上限（10 則），請先刪除舊訊息'}), 400

    raw_content = str(payload.get('message_content') or '').strip()
    auto_sync_text = bool(payload.get('auto_sync_text', True))

    new_msg_id = None
    discord_note = ''
    bot = get_bot()
    if bot and getattr(bot, 'loop', None) and bot.loop.is_running() and guild_id.isdigit():
        async def _send_rr_message():
            guild_obj = bot.get_guild(int(guild_id))
            if not guild_obj:
                raise RuntimeError('機器人尚未加入此伺服器')
            ch = await _resolve_guild_text_channel(guild_obj, int(channel_id))
            if not ch:
                raise RuntimeError('找不到指定的 Discord 文字頻道')

            if raw_content and not auto_sync_text:
                final_text = raw_content[:2000]
            else:
                header = raw_content.split('\n', 1)[0].strip() if raw_content else '點擊表符領取身分組！'
                lines = [header, '']
                for p in cleaned_pairs:
                    r_obj = guild_obj.get_role(int(p['role_id']))
                    r_mention = r_obj.mention if r_obj else f"<@&{p['role_id']}>"
                    lines.append(f"{p['emoji']} {r_mention}")
                final_text = '\n'.join(lines)[:2000]

            sent = await ch.send(
                content=final_text,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            for p in cleaned_pairs:
                try:
                    await sent.add_reaction(p['emoji'])
                except Exception:
                    pass
            return sent.id

        try:
            new_msg_id = run_coroutine_threadsafe(_send_rr_message(), timeout=20)
            discord_note = '（已於 Discord 頻道發送領取訊息並掛載表符）'
        except RuntimeError as exc:
            return jsonify({'status': 'error', 'message': f'❌ 發送 Discord 訊息失敗：{exc}'}), 400
        except discord.Forbidden:
            return jsonify({'status': 'error', 'message': '❌ 機器人缺少於該頻道發送訊息或新增反應的權限'}), 400
        except Exception as exc:
            print(f"⚠️ 發送表符身分組訊息失敗: {redact_secrets(str(exc))}")
            return jsonify({'status': 'error', 'message': '❌ 發送 Discord 訊息失敗，請稍後再試'}), 400
    else:
        # 單機開發或測試環境模擬 ID
        mock_id = payload.get('mock_message_id')
        new_msg_id = int(mock_id) if (mock_id and str(mock_id).isdigit()) else int(time.time() * 1000)

    messages.append({
        'channel_id': int(channel_id),
        'message_id': int(new_msg_id),
        'strict': strict_mode,
        'pairs': cleaned_pairs,
    })
    save_reaction_roles(all_data)
    _sync_cog_settings('ReactionRoles')

    return jsonify({
        'status': 'ok',
        'message': f'已成功新增表符身分組訊息！{discord_note}',
        'message_id': str(new_msg_id),
    })


@panel_bp.route('/api/panel/guild/<guild_id>/reaction-roles/update', methods=['POST'])
def update_guild_reaction_role(guild_id: str):
    """修改表符身分組配置（配對清單、僅限有效表符開關、可選同步更新 Discord 訊息文字與反應）。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    message_id = payload.get('message_id')
    if not message_id or not str(message_id).isdigit():
        return jsonify({'status': 'error', 'message': '缺少有效的 message_id 參數'}), 400

    all_data = load_reaction_roles()
    guild_entry = all_data.get(str(guild_id), {})
    messages = guild_entry.get('messages', [])

    target_msg = next((m for m in messages if str(m.get('message_id')) == str(message_id)), None)
    if not target_msg:
        return jsonify({'status': 'error', 'message': '找不到指定的表符身分組訊息配置'}), 404

    # 更新 strict 開關
    if 'strict' in payload:
        target_msg['strict'] = bool(payload.get('strict'))

    # 更新 pairs 配對清單（若有傳入）
    if 'pairs' in payload:
        raw_pairs = payload.get('pairs')
        if not isinstance(raw_pairs, list) or len(raw_pairs) == 0:
            return jsonify({'status': 'error', 'message': '表符配對不可為空，請至少設定 1 組配對'}), 400
        if len(raw_pairs) > 20:
            return jsonify({'status': 'error', 'message': '單一訊息最多只能設定 20 組表符配對'}), 400

        cleaned_pairs = []
        seen_emojis = set()
        for idx, p in enumerate(raw_pairs, start=1):
            if not isinstance(p, dict):
                continue
            em_str = str(p.get('emoji') or '').strip()
            r_id_str = str(p.get('role_id') or '').strip()
            if not em_str:
                return jsonify({'status': 'error', 'message': f'第 {idx} 組缺少表情符號'}), 400
            if not r_id_str or not r_id_str.isdigit():
                return jsonify({'status': 'error', 'message': f'第 {idx} 組缺少有效的身分組'}), 400
            if em_str in seen_emojis:
                return jsonify({'status': 'error', 'message': f'表符 {em_str} 重複使用，每個表符只能對應一個身分組'}), 400
            seen_emojis.add(em_str)
            cleaned_pairs.append({
                'emoji': em_str,
                'role_id': int(r_id_str),
            })

        if not cleaned_pairs:
            return jsonify({'status': 'error', 'message': '表符配對不可為空'}), 400

        role_error = _validate_reaction_role_ids(guild_id, [p['role_id'] for p in cleaned_pairs])
        if role_error:
            return jsonify({'status': 'error', 'message': role_error}), 400

        target_msg['pairs'] = cleaned_pairs

    save_reaction_roles(all_data)
    _sync_cog_settings('ReactionRoles')

    # 若機器人在線，同步更新 Discord 原訊息的反應與內文
    message_content = payload.get('message_content')
    auto_sync_text = bool(payload.get('auto_sync_text', False))
    discord_sync_note = ''

    bot = get_bot()
    if bot and getattr(bot, 'loop', None) and bot.loop.is_running() and guild_id.isdigit():
        async def _sync_discord_message():
            guild_obj = bot.get_guild(int(guild_id))
            if not guild_obj:
                return ''
            ch_id = int(target_msg.get('channel_id') or 0)
            msg_id = int(target_msg.get('message_id') or 0)
            ch = await _resolve_guild_text_channel(guild_obj, ch_id)
            if not ch:
                return '（原頻道未找到，已僅更新資料庫配置）'
            try:
                m_obj = await ch.fetch_message(msg_id)
            except Exception:
                return '（原 Discord 訊息無法讀取，已僅更新資料庫配置）'

            # 1. 若有指定更新內文或自動排版內文
            new_text = None
            if isinstance(message_content, str) and message_content.strip():
                new_text = message_content.strip()[:2000]
            elif auto_sync_text:
                first_line = (m_obj.content or '').split('\n', 1)[0].strip()
                pairs_list = target_msg.get('pairs') or []
                if (
                    first_line
                    and not first_line.startswith('<')
                    and not first_line.startswith('•')
                    and not any(first_line.startswith(str(p.get('emoji', ''))) for p in pairs_list)
                ):
                    header = first_line
                else:
                    header = '點擊表符領取身分組！'
                lines = [header, '']
                for p in pairs_list:
                    r_obj = guild_obj.get_role(int(p.get('role_id') or 0))
                    r_mention = r_obj.mention if r_obj else f"<@&{p.get('role_id')}>"
                    lines.append(f"{p.get('emoji')} {r_mention}")
                new_text = '\n'.join(lines)[:2000]

            if new_text is not None and m_obj.author.id == (bot.user.id if bot.user else 0):
                try:
                    await m_obj.edit(content=new_text)
                except Exception:
                    pass

            # 2. 若這次有更新 pairs，同步訊息上的表符反應
            if 'pairs' in payload:
                desired_emojis = [str(p.get('emoji')) for p in (target_msg.get('pairs') or [])]
                desired_set = set(desired_emojis)
                already_on = {str(r.emoji) for r in m_obj.reactions if r.me and str(r.emoji) in desired_set}
                for reaction in list(m_obj.reactions):
                    if reaction.me and str(reaction.emoji) not in desired_set:
                        try:
                            await reaction.clear()
                        except Exception:
                            pass
                for em_str in desired_emojis:
                    if em_str not in already_on:
                        try:
                            await m_obj.add_reaction(em_str)
                        except Exception:
                            pass
            return '（已同步更新 Discord 訊息與反應）'

        try:
            discord_sync_note = run_coroutine_threadsafe(_sync_discord_message(), timeout=15)
        except Exception:
            discord_sync_note = ''

    return jsonify({
        'status': 'ok',
        'message': f'表符身分組配置已成功更新！{discord_sync_note}',
        'strict': bool(target_msg.get('strict', True)),
    })


@panel_bp.route('/api/panel/guild/<guild_id>/reaction-roles/delete', methods=['POST'])
def delete_guild_reaction_role(guild_id: str):
    """刪除指定的表符身分組訊息配置，並嘗試一併刪除 Discord 頻道內的原領取訊息。"""
    if not can_manage_guild(guild_id):
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    payload = request.get_json(silent=True) or {}
    message_id = payload.get('message_id')
    if not message_id or not str(message_id).isdigit():
        return jsonify({'status': 'error', 'message': '缺少有效的 message_id 參數'}), 400

    all_data = load_reaction_roles()
    guild_entry = all_data.get(str(guild_id), {})
    messages = guild_entry.get('messages', [])

    target_msg = next((m for m in messages if str(m.get('message_id')) == str(message_id)), None)
    if not target_msg:
        return jsonify({'status': 'error', 'message': '找不到欲刪除的表符身分組訊息配置'}), 404

    channel_id = int(target_msg.get('channel_id') or 0)
    msg_id_int = int(target_msg.get('message_id') or 0)

    new_messages = [m for m in messages if str(m.get('message_id')) != str(message_id)]
    if new_messages:
        guild_entry['messages'] = new_messages
    else:
        all_data.pop(str(guild_id), None)

    save_reaction_roles(all_data)
    _sync_cog_settings('ReactionRoles')

    # 若機器人在線，嘗試一併刪除 Discord 頻道內的原訊息
    discord_del_note = ''
    bot = get_bot()
    if bot and getattr(bot, 'loop', None) and bot.loop.is_running() and guild_id.isdigit() and channel_id:
        async def _del_discord_msg():
            guild_obj = bot.get_guild(int(guild_id))
            if not guild_obj:
                return ''
            ch = await _resolve_guild_text_channel(guild_obj, channel_id)
            if not ch:
                return ''
            try:
                m_obj = await ch.fetch_message(msg_id_int)
                await m_obj.delete()
                return '（頻道內的原領取訊息也已一併刪除）'
            except discord.NotFound:
                return '（原頻道訊息先前已被刪除，已清除設定）'
            except Exception:
                return '（已移除設定；原頻道訊息因權限或連線因素未刪除）'

        try:
            discord_del_note = run_coroutine_threadsafe(_del_discord_msg(), timeout=10)
        except Exception:
            discord_del_note = ''

    return jsonify({
        'status': 'ok',
        'message': f'表符身分組訊息配置已成功刪除！{discord_del_note}',
    })


# ==============================================================================
# 👑 擁有者專屬 API (owner_guild_only 指令設定控制專區)
# 確保非擁有者無法以任何途徑讀取或修改以下設定 (403 Forbidden)
# ==============================================================================

@panel_bp.before_request
def check_owner_for_owner_routes():
    """全域中介防護：所有 /api/panel/owner/ 端點必須嚴格校驗擁有者身分。"""
    if request.path.startswith('/api/panel/owner/'):
        if not is_current_user_owner():
            return jsonify({
                'status': 'error',
                'error': '403 Forbidden',
                'message': '權限不足：此設定為 owner_guild_only 擁有者專屬控制面板，僅機器人擁有者可存取。',
            }), 403


@panel_bp.route('/api/panel/owner/economy-config', methods=['GET', 'POST'])
def owner_economy_config():
    """對應 @owner_guild_only /economy_admin：檢視與修改經濟系統全域參數。"""
    if request.method == 'GET':
        config = load_economy_config()
        return jsonify({'status': 'ok', 'config': config})

    payload = request.get_json(silent=True) or {}
    cur_config = load_economy_config()

    # 安全地逐項更新數值，並防呆校驗
    for k in cur_config.keys():
        if k in payload:
            val = payload[k]
            if isinstance(cur_config[k], bool):
                cur_config[k] = bool(val)
            elif isinstance(cur_config[k], int):
                try:
                    cur_config[k] = int(float(val))
                except (ValueError, TypeError):
                    pass
            elif isinstance(cur_config[k], float):
                try:
                    cur_config[k] = float(val)
                except (ValueError, TypeError):
                    pass
            elif isinstance(cur_config[k], str):
                cur_config[k] = str(val).strip()

    # 防呆校驗
    if cur_config['daily_max'] < cur_config['daily_min']:
        cur_config['daily_max'] = cur_config['daily_min']
    if cur_config['hourly_max'] < cur_config['hourly_min']:
        cur_config['hourly_max'] = cur_config['hourly_min']
    if cur_config['bet_max'] < cur_config['bet_min']:
        cur_config['bet_max'] = cur_config['bet_min']

    save_economy_config(cur_config)
    _sync_cog_settings('Economy')
    return jsonify({'status': 'ok', 'message': '經濟系統後台參數已成功更新！', 'config': cur_config})


@panel_bp.route('/api/panel/owner/economy-user', methods=['GET', 'POST'])
def owner_economy_user():
    """對應 @owner_guild_only /economy_admin：查詢與手動調整使用者金幣帳戶。"""
    if request.method == 'GET':
        user_id_str = request.args.get('user_id', '').strip()
        if not user_id_str or not user_id_str.isdigit():
            return jsonify({'status': 'error', 'message': '請提供有效的數字格式 Discord 使用者 ID'}), 400
        user_data = get_economy_user(int(user_id_str))
        return jsonify({'status': 'ok', 'user': user_data})

    payload = request.get_json(silent=True) or {}
    user_id = payload.get('user_id')
    action = payload.get('action', 'set')  # 'set' 或 'add'
    amount = payload.get('amount')

    if not user_id or str(user_id).isdigit() is False:
        return jsonify({'status': 'error', 'message': '使用者 ID 格式錯誤'}), 400
    try:
        amount_int = int(amount)
    except (ValueError, TypeError):
        return jsonify({'status': 'error', 'message': '金額必須為整數'}), 400

    uid = int(user_id)
    if action == 'add':
        _, new_balance = update_economy_balance(uid, amount_int)
    else:
        new_balance = set_economy_balance(uid, max(0, amount_int))

    return jsonify({
        'status': 'ok',
        'message': f"使用者 {uid} 的金幣已成功調整為 {new_balance:,} 金幣！",
        'user': get_economy_user(uid),
    })


@panel_bp.route('/api/panel/owner/cogs')
def owner_cogs_list():
    """對應 @owner_guild_only /reload_cogs：僅列出目前已載入、可熱重載的 Cog 模組。

    database / sanitize / tls / panel_bp / web_server 等輔助模組不是 discord.py extension，
    無法透過 reload_extension 熱重載，因此不顯示於控制面板。
    """
    bot = get_bot()
    loaded_extensions = set(bot.extensions.keys()) if bot else set()

    all_cogs = [
        {
            'module': mod_name,
            'name': mod_name.split('.', 1)[-1],
            'loaded': True,
        }
        for mod_name in sorted(loaded_extensions)
        if mod_name.startswith('cogs.')
    ]

    return jsonify({
        'status': 'ok',
        'cogs': all_cogs,
        'owner_guild_id': get_owner_guild_id(),
    })


@panel_bp.route('/api/panel/owner/reload-cog', methods=['POST'])
def owner_reload_cog():
    """對應 @owner_guild_only /reload_cogs：執行線上熱重載並自動同步指令樹。"""
    payload = request.get_json(silent=True) or {}
    module_name = (payload.get('module') or '').strip()

    if not module_name:
        return jsonify({'status': 'error', 'message': '請指定要重載的模組名稱'}), 400

    bot = get_bot()
    if bot is None or getattr(bot, 'loop', None) is None or not bot.loop.is_running():
        return jsonify({'status': 'error', 'message': 'Discord 機器人尚未啟動或事件迴圈未在運行'}), 503

    if module_name != 'all':
        normalized = module_name if module_name.startswith('cogs.') else f"cogs.{module_name}"
        if normalized not in set(bot.extensions.keys()):
            return jsonify({
                'status': 'error',
                'message': f"模組 {normalized} 不是已載入的 Cog，無法熱重載",
            }), 400

    async def _async_reload():
        if 'cogs.database' in sys.modules:
            importlib.reload(sys.modules['cogs.database'])

        reloaded = []
        errors = []

        if module_name == 'all':
            for m in sorted(k for k in bot.extensions.keys() if k.startswith('cogs.')):
                try:
                    await bot.reload_extension(m)
                    reloaded.append(m)
                except Exception as e:
                    errors.append(f"{m}: {e}")
        else:
            await bot.reload_extension(normalized)
            reloaded.append(normalized)

        from cogs.general import sync_app_commands_after_reload
        sync_summary = await sync_app_commands_after_reload(bot)

        return {
            'reloaded': reloaded,
            'errors': errors,
            'sync_summary': sync_summary,
        }

    try:
        res = run_coroutine_threadsafe(_async_reload(), timeout=25)
        return jsonify({
            'status': 'ok',
            'message': f"成功重載模組：{', '.join(res['reloaded'])}",
            'sync_summary': res['sync_summary'],
            'errors': res['errors'],
        })
    except Exception as exc:
        return jsonify({
            'status': 'error',
            'message': f"重載模組失敗：{redact_secrets(str(exc))}",
        }), 500


@panel_bp.route('/api/panel/owner/sync-commands', methods=['POST'])
def owner_sync_commands():
    """對應 @owner_guild_only：強制向 Discord 官方重新同步指令樹。"""
    bot = get_bot()
    if bot is None or getattr(bot, 'loop', None) is None or not bot.loop.is_running():
        return jsonify({'status': 'error', 'message': 'Discord 機器人尚未啟動或事件迴圈未在運行'}), 503

    async def _async_sync():
        from cogs.general import sync_app_commands_after_reload
        return await sync_app_commands_after_reload(bot)

    try:
        summary = run_coroutine_threadsafe(_async_sync(), timeout=25)
        return jsonify({'status': 'ok', 'message': f"指令樹同步完成：{summary}"})
    except Exception as exc:
        return jsonify({'status': 'error', 'message': f"指令同步失敗：{redact_secrets(str(exc))}"}), 500


@panel_bp.route('/api/panel/owner/api-quota')
def owner_api_quota():
    """對應擁有者管理：檢視外部 API 每日使用配額與調用次數。"""
    services = ['weather_cwa', 'bus_tdx', 'shortener_reurl']
    results = {}
    for s in services:
        count, date_str = get_daily_api_usage(s)
        results[s] = {'count': count, 'date': date_str}

    return jsonify({'status': 'ok', 'quotas': results})


@panel_bp.route('/api/panel/owner/ai-guilds', methods=['GET', 'POST'])
def owner_ai_guilds():
    """管理員後台：檢視所有伺服器之 AI 封測授權狀態，並發放或撤銷其他伺服器的 AI 使用權限。"""
    owner_gid = str(get_owner_guild_id() or '1477930950288478262')

    if request.method == 'GET':
        bot = get_bot()
        auth_list = get_ai_authorized_guilds()
        auth_map = {str(a['guild_id']): a for a in auth_list}

        guilds_data = []
        if bot:
            for g in bot.guilds:
                gid = str(g.id)
                is_owner_g = (gid == owner_gid)
                is_auth = is_owner_g or (gid in auth_map)
                auth_info = auth_map.get(gid, {})
                guilds_data.append({
                    'id': gid,
                    'name': g.name,
                    'icon': g.icon.url if g.icon else None,
                    'member_count': g.member_count,
                    'is_owner_guild': is_owner_g,
                    'is_authorized': is_auth,
                    'authorized_at': auth_info.get('authorized_at'),
                    'authorized_by': auth_info.get('authorized_by'),
                    'notes': auth_info.get('notes', ''),
                })

        # 納入資料庫中已授權但機器人可能已離線的伺服器
        known_gids = {g['id'] for g in guilds_data}
        for a in auth_list:
            if a['guild_id'] not in known_gids:
                guilds_data.append({
                    'id': a['guild_id'],
                    'name': a['guild_name'] or f"伺服器 ({a['guild_id']})",
                    'icon': None,
                    'member_count': 0,
                    'is_owner_guild': (a['guild_id'] == owner_gid),
                    'is_authorized': True,
                    'authorized_at': a['authorized_at'],
                    'authorized_by': a['authorized_by'],
                    'notes': a['notes'],
                })

        # 排序：擁有者伺服器置頂，其餘按已授權在前、名稱排序
        guilds_data.sort(key=lambda x: (not x['is_owner_guild'], not x['is_authorized'], x['name'].lower()))

        return jsonify({
            'status': 'ok',
            'guilds': guilds_data,
            'owner_guild_id': owner_gid,
        })

    # POST: 授權或撤銷
    payload = request.get_json(silent=True) or {}
    guild_id = str(payload.get('guild_id') or '').strip()
    action = payload.get('action')  # 'authorize' or 'revoke'
    notes = str(payload.get('notes') or '').strip()

    if not guild_id:
        return jsonify({'status': 'error', 'message': '請提供有效的伺服器 ID'}), 400

    bot = get_bot()
    guild_name = ''
    if bot:
        try:
            g_obj = bot.get_guild(int(guild_id)) if guild_id.isdigit() else None
            if g_obj:
                guild_name = g_obj.name
        except Exception:
            pass

    user = session.get('user') or {}
    user_id = int(user.get('id', 0)) if str(user.get('id', '')).isdigit() else 0

    if action == 'authorize':
        authorize_guild_ai(guild_id, guild_name=guild_name, authorized_by=user_id, notes=notes)
        _sync_cog_settings('AI')
        return jsonify({
            'status': 'ok',
            'message': f"已成功開通伺服器「{guild_name or guild_id}」的 AI 智慧助手封測授權！",
        })
    elif action == 'revoke':
        if guild_id == owner_gid:
            return jsonify({'status': 'error', 'message': '機器人擁有者伺服器為預設開通，無法撤銷授權！'}), 400
        ok = revoke_guild_ai(guild_id)
        _sync_cog_settings('AI')
        if ok:
            return jsonify({
                'status': 'ok',
                'message': f"已撤銷伺服器「{guild_name or guild_id}」的 AI 智慧助手授權。",
            })
        else:
            return jsonify({'status': 'error', 'message': '找不到該伺服器的授權紀錄或已經被撤銷'}), 404
    else:
        return jsonify({'status': 'error', 'message': f"未知的操作類型: {action}"}), 400


@panel_bp.route('/api/panel/owner/bot-defaults', methods=['GET', 'POST'])
def owner_bot_defaults():
    """擁有者專屬：讀取或儲存機器人全域預設設定（適用於所有伺服器）。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    if request.method == 'GET':
        defaults = get_bot_default_settings()
        return jsonify({
            'status': 'ok',
            'defaults': defaults,
            'models': AI_PROVIDER_MODELS,
        })

    payload = request.get_json(silent=True) or {}
    apply_to_all = bool(payload.get('apply_to_all', False))

    updated = save_bot_default_settings(payload, apply_to_all_guilds=apply_to_all)
    _sync_cog_settings('AI')

    msg = '已成功儲存機器人全域預設設定！'
    if apply_to_all:
        msg += '（已同步套用覆寫至所有現有伺服器）'

    return jsonify({
        'status': 'ok',
        'message': msg,
        'defaults': updated,
    })


@panel_bp.route('/api/panel/owner/status-rotation', methods=['GET', 'POST'])
def owner_status_rotation():
    """擁有者專屬：讀取或儲存機器人狀態訊息輪替設定。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足'}), 403

    if request.method == 'GET':
        settings = get_bot_status_rotation_settings()
        return jsonify({
            'status': 'ok',
            'settings': settings,
            'defaults': DEFAULT_STATUS_ROTATION_ITEMS,
            'max_items': STATUS_ROTATION_MAX_ITEMS,
        })

    payload = request.get_json(silent=True) or {}
    if str(payload.get('action') or '').strip().lower() == 'reset':
        updated = save_bot_status_rotation_settings({
            'enabled': True,
            'interval': 30,
            'online_status': 'online',
            'reset_to_default': True,
        })
        _sync_cog_settings('General')
        return jsonify({
            'status': 'ok',
            'message': '已重設為預設狀態訊息輪替清單並立即套用！',
            'settings': updated,
        })

    raw_items = payload.get('items')
    if not isinstance(raw_items, list):
        return jsonify({'status': 'error', 'message': '請至少設定 1 則有效的狀態訊息內容'}), 400

    cleaned_items = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        act_type = str(item.get('type') or 'playing').strip().lower()
        if act_type not in VALID_STATUS_ACTIVITY_TYPES:
            act_type = 'playing'
        text = str(item.get('text') or '').strip()[:128]
        if text:
            cleaned_items.append({'type': act_type, 'text': text})

    if not cleaned_items:
        return jsonify({'status': 'error', 'message': '請至少設定 1 則有效的狀態訊息內容'}), 400
    if len(cleaned_items) > STATUS_ROTATION_MAX_ITEMS:
        return jsonify({'status': 'error', 'message': f'狀態訊息最多只能設定 {STATUS_ROTATION_MAX_ITEMS} 則'}), 400

    try:
        interval_val = int(payload.get('interval', 30))
    except (ValueError, TypeError):
        return jsonify({'status': 'error', 'message': '輪替間隔秒數必須為整數（10 ~ 600 秒）'}), 400
    interval_val = max(10, min(600, interval_val))

    online_status = str(payload.get('online_status') or 'online').strip().lower()
    if online_status not in VALID_ONLINE_STATUSES:
        online_status = 'online'

    raw_enabled = payload.get('enabled', True)
    if isinstance(raw_enabled, str):
        enabled_val = raw_enabled.strip().lower() in ('1', 'true', 'yes', 'on')
    else:
        enabled_val = bool(raw_enabled)

    prev_settings = get_bot_status_rotation_settings()
    prev_mobile = str(prev_settings.get('online_status') or 'online').strip().lower() == 'mobile'

    updated = save_bot_status_rotation_settings({
        'enabled': enabled_val,
        'interval': interval_val,
        'online_status': online_status,
        'items': cleaned_items,
    })
    _sync_cog_settings('General')

    next_mobile = online_status == 'mobile'
    bot = get_bot()
    vcs = getattr(bot, 'voice_clients', None) if bot is not None else None
    has_active_voice = isinstance(vcs, (list, tuple, set)) and len(vcs) > 0
    if prev_mobile != next_mobile and has_active_voice:
        msg = '機器人狀態訊息輪替設定已儲存！因目前有語音頻道播放中，手機／桌面圖示切換將於語音結束或重新連線後套用。'
    else:
        msg = '機器人狀態訊息輪替設定已成功儲存並立即套用！'

    return jsonify({
        'status': 'ok',
        'message': msg,
        'settings': updated,
    })


# ==============================================================================
# 個人主頁授權與申請審核 API (僅 Bot Owner 可用)
# ==============================================================================

@panel_bp.route('/api/panel/owner/profile-permissions', methods=['GET'])
def owner_profile_permissions_get():
    """取得個人檔案授權名單與申請審核列表。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    perms = get_all_profile_permissions()
    tickets = get_support_tickets(category='profile_request')
    return jsonify({
        'status': 'success',
        'permissions': perms,
        'applications': tickets,
    })


@panel_bp.route('/api/panel/owner/profile-permissions/grant', methods=['POST'])
def owner_profile_permissions_grant():
    """手動發放個人檔案編輯權限 (依 Discord User ID)。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    data = request.get_json() or {}
    user_id = str(data.get('user_id', '')).strip()
    note = str(data.get('note', '')).strip()

    if not user_id or not user_id.isdigit() or len(user_id) < 17 or len(user_id) > 22:
        return jsonify({'status': 'error', 'message': '無效的 Discord 使用者 ID (應為 17-22 位純數字)'}), 400

    success = grant_profile_permission(user_id, granted_by='owner', note=note)
    if success:
        return jsonify({'status': 'success', 'message': f'已成功發放個人檔案編輯權限予 Discord ID: {user_id}'})
    return jsonify({'status': 'error', 'message': '發放失敗，請檢查資料庫狀態'}), 500


@panel_bp.route('/api/panel/owner/profile-permissions/revoke', methods=['POST'])
def owner_profile_permissions_revoke():
    """撤銷特定使用者之個人檔案編輯權限。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    data = request.get_json() or {}
    user_id = str(data.get('user_id', '')).strip()

    if not user_id:
        return jsonify({'status': 'error', 'message': '缺少目標使用者 ID'}), 400

    success = revoke_profile_permission(user_id)
    if success:
        return jsonify({'status': 'success', 'message': f'已成功撤銷 Discord ID: {user_id} 之編輯權限'})
    return jsonify({'status': 'error', 'message': '撤銷失敗'}), 500


@panel_bp.route('/api/panel/owner/profile-applications/action', methods=['POST'])
def owner_profile_application_action():
    """審核個人檔案申請單據 (快捷授權 或 拒絕)。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    data = request.get_json() or {}
    ticket_id = data.get('ticket_id')
    action = str(data.get('action', '')).strip().lower()
    user_id = str(data.get('user_id', '')).strip()
    note = str(data.get('note', '')).strip()

    if not ticket_id or action not in ('authorize', 'reject'):
        return jsonify({'status': 'error', 'message': '無效的審核參數'}), 400

    if action == 'authorize':
        if not user_id:
            return jsonify({'status': 'error', 'message': '缺少目標使用者 ID'}), 400
        # 1. 發放編輯權限
        grant_profile_permission(user_id, granted_by='owner', note=note or f'單據 #{ticket_id} 審核通過')
        # 2. 更新單據狀態
        update_support_ticket_status(ticket_id, status='authorized', admin_note=note or '已授權開通')
        return jsonify({'status': 'success', 'message': f'已成功快捷授權 Discord ID: {user_id}，單據狀態已更新為已授權！'})

    elif action == 'reject':
        update_support_ticket_status(ticket_id, status='rejected', admin_note=note or '未通過審核')
        return jsonify({'status': 'success', 'message': f'已標記單據 #{ticket_id} 為拒絕'})


# ==============================================================================
# 使用者黑名單封鎖管理 API (僅 Bot Owner 可用)
# ==============================================================================

@panel_bp.route('/api/panel/owner/blocked-users', methods=['GET'])
def owner_blocked_users_get():
    """取得被封鎖的使用者黑名單。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    blocked = get_blocked_users()
    return jsonify({
        'status': 'success',
        'blocked_users': blocked,
    })


@panel_bp.route('/api/panel/owner/blocked-users/add', methods=['POST'])
def owner_blocked_users_add():
    """手動將指定 Discord ID 列入封鎖黑名單。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    data = request.get_json() or {}
    user_id = str(data.get('user_id', '')).strip()
    reason = str(data.get('reason', '')).strip()

    if not user_id or not user_id.isdigit() or len(user_id) < 17 or len(user_id) > 22:
        return jsonify({'status': 'error', 'message': '無效的 Discord 使用者 ID (應為 17-22 位純數字)'}), 400

    owner_user = session.get('user', {})
    blocked_by = str(owner_user.get('username') or 'owner')

    success = block_user(user_id, reason=reason, blocked_by=blocked_by)
    if success:
        return jsonify({'status': 'success', 'message': f'已成功將 Discord ID: {user_id} 列入封鎖黑名單！'})
    return jsonify({'status': 'error', 'message': '封鎖失敗，請檢查資料庫狀態'}), 500


@panel_bp.route('/api/panel/owner/blocked-users/remove', methods=['POST'])
def owner_blocked_users_remove():
    """將特定使用者移出封鎖黑名單。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    data = request.get_json() or {}
    user_id = str(data.get('user_id', '')).strip()

    if not user_id:
        return jsonify({'status': 'error', 'message': '缺少目標使用者 ID'}), 400

    success = unblock_user(user_id)
    if success:
        return jsonify({'status': 'success', 'message': f'已成功解除 Discord ID: {user_id} 之封鎖'})
    return jsonify({'status': 'error', 'message': '解除封鎖失敗'}), 500


# ==============================================================================
# 擁有者專屬 — 官方歌單管理 API（可建立多個，所有使用者皆可於 /music_play 直接播放）
# ==============================================================================

def _official_playlists_payload(message: str = '', selected_id: Optional[int] = None) -> dict:
    return {
        'status': 'ok',
        'message': message,
        'playlists': get_official_playlists(),
        'selected_id': selected_id,
        'max_tracks': PLAYLIST_MAX_TRACKS,
        'max_count': OFFICIAL_PLAYLIST_MAX_COUNT,
    }


@panel_bp.route('/api/panel/owner/official-playlists', methods=['GET', 'POST'])
def owner_official_playlists():
    """擁有者專屬：讀取全部官方歌單，或建立新的官方歌單。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    if request.method == 'GET':
        return jsonify(_official_playlists_payload())

    payload = request.get_json(silent=True) or {}
    name = str(payload.get('name') or '').strip()
    if not name:
        return jsonify({'status': 'error', 'message': '請輸入歌單名稱（最多 50 字）'}), 400
    owner_user = session.get('user', {})
    try:
        pl = create_official_playlist(name, created_by=str(owner_user.get('id') or ''))
    except ValueError as exc:
        return jsonify({'status': 'error', 'message': str(exc)}), 400
    return jsonify(_official_playlists_payload(f"已建立官方歌單「{pl['name']}」！", selected_id=pl['id']))


@panel_bp.route('/api/panel/owner/official-playlists/<int:playlist_id>', methods=['PUT', 'DELETE'])
def owner_official_playlist_item(playlist_id: int):
    """擁有者專屬：重新命名、刪除／排序曲目，或刪除整個官方歌單（皆為即時寫入）。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    current = get_official_playlist(playlist_id)
    if current is None:
        return jsonify({'status': 'error', 'message': '找不到指定的官方歌單'}), 404

    if request.method == 'DELETE':
        delete_official_playlist(playlist_id)
        return jsonify(_official_playlists_payload(f"已刪除官方歌單「{current['name']}」。"))

    payload = request.get_json(silent=True) or {}
    action = str(payload.get('action') or '').strip()

    def _parse_index(raw: Any) -> Optional[int]:
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    if action == 'rename':
        try:
            updated = rename_official_playlist(playlist_id, str(payload.get('name') or ''))
        except ValueError as exc:
            return jsonify({'status': 'error', 'message': str(exc)}), 400
        return jsonify(_official_playlists_payload(f"已將歌單重新命名為「{updated['name']}」", selected_id=playlist_id))

    if action == 'remove_track':
        idx = _parse_index(payload.get('index'))
        if idx is None:
            return jsonify({'status': 'error', 'message': '❌ 歌曲編號格式無效'}), 400
        _, removed = remove_track_from_official_playlist(playlist_id, idx)
        if removed is None:
            return jsonify({'status': 'error', 'message': '找不到指定的歌曲編號'}), 400
        return jsonify(_official_playlists_payload(
            f"已從歌單移除「{removed.get('title', '未知曲目')}」", selected_id=playlist_id
        ))

    if action == 'reorder_track':
        from_idx = _parse_index(payload.get('from_index'))
        to_idx = _parse_index(payload.get('to_index'))
        if from_idx is None or to_idx is None:
            return jsonify({'status': 'error', 'message': '❌ 排序編號格式無效'}), 400
        _, moved = reorder_track_in_official_playlist(playlist_id, from_idx, to_idx)
        if moved is None:
            return jsonify({'status': 'error', 'message': '重新排序編號超出範圍'}), 400
        return jsonify(_official_playlists_payload(
            f"已將「{moved.get('title', '未知曲目')}」移至第 {to_idx + 1} 首", selected_id=playlist_id
        ))

    return jsonify({'status': 'error', 'message': f'未知的操作類型：{action}'}), 400


@panel_bp.route('/api/panel/owner/official-playlists/<int:playlist_id>/add-track', methods=['POST'])
def owner_official_playlist_add_track(playlist_id: int):
    """擁有者專屬：以關鍵字、網址或 YouTube 播放清單新增歌曲至官方歌單。"""
    if not is_current_user_owner():
        return jsonify({'status': 'error', 'message': '權限不足：僅 Bot 擁有者可操作'}), 403

    current = get_official_playlist(playlist_id)
    if current is None:
        return jsonify({'status': 'error', 'message': '找不到指定的官方歌單'}), 404
    if len(current.get('tracks') or []) >= PLAYLIST_MAX_TRACKS:
        return jsonify({
            'status': 'error',
            'message': f'歌單已達上限（{PLAYLIST_MAX_TRACKS} 首），請先刪除部分歌曲。',
        }), 400

    payload = request.get_json(silent=True) or {}
    query = str(payload.get('query') or '').strip()
    if not query:
        return jsonify({'status': 'error', 'message': '請輸入歌曲名稱、關鍵字或網址'}), 400

    track_dicts, is_batch, err_msg = _resolve_playlist_track_query(query, payload, target_label='官方歌單')
    if err_msg:
        return jsonify({'status': 'error', 'message': err_msg}), 400

    _, added_count, dup_count, overflow_count = add_tracks_to_official_playlist(playlist_id, track_dicts)
    if is_batch:
        msg_parts = [f"已成功匯入 {added_count} 首歌曲！"]
        if dup_count > 0:
            msg_parts.append(f"忽略 {dup_count} 首重複")
        if overflow_count > 0:
            msg_parts.append(f"超過 {PLAYLIST_MAX_TRACKS} 首上限略過 {overflow_count} 首")
        return jsonify(_official_playlists_payload("，".join(msg_parts), selected_id=playlist_id))

    title = track_dicts[0].get('title', query)
    if dup_count > 0:
        res = _official_playlists_payload(f"歌單中已存在相同歌曲「{title}」，已自動忽略重複新增！", selected_id=playlist_id)
        res['status'] = 'warning'
        return jsonify(res)
    if added_count <= 0:
        return jsonify({'status': 'error', 'message': f'歌單已滿（上限 {PLAYLIST_MAX_TRACKS} 首）'}), 400
    return jsonify(_official_playlists_payload(f"已將「{title}」加入官方歌單！", selected_id=playlist_id))


# ==============================================================================
# 個人設定 — 用戶音樂歌單管理 API (所有已登入 Discord 用戶皆可管理自己的歌單)
# ==============================================================================

def _get_logged_in_user() -> Optional[dict]:
    user = session.get('user')
    if not user or not user.get('id'):
        return None
    return user


def _user_display_name(user: dict) -> str:
    return str(user.get('global_name') or user.get('username') or '未知用戶').strip()[:60]


@panel_bp.route('/api/panel/user/playlist', methods=['GET'])
def user_playlist_get():
    """取得當前登入用戶的個人歌單與已收藏的分享歌單。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    pl = get_user_playlist(user_id)
    saved = get_saved_playlists_for_user(user_id)
    return jsonify({
        'status': 'ok',
        'playlist': pl,
        'saved_playlists': saved,
        'max_tracks': PLAYLIST_MAX_TRACKS,
    })


@panel_bp.route('/api/panel/user/playlist', methods=['POST'])
def user_playlist_create_api():
    """建立當前登入用戶的個人歌單（上限 1 個）。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    existing = get_user_playlist(user_id)
    if existing is not None:
        return jsonify({
            'status': 'error',
            'message': f"你已經建立過歌單「{existing['name']}」（每位用戶上限 1 個歌單）。",
            'playlist': existing,
        }), 400

    payload = request.get_json(silent=True) or {}
    name = str(payload.get('name') or '').strip()[:50]
    if not name:
        return jsonify({'status': 'error', 'message': '請輸入歌單名稱（最多 50 字）'}), 400
    is_public = bool(payload.get('is_public', False))

    pl = create_user_playlist(
        user_id,
        name=name,
        owner_name=_user_display_name(user),
        is_public=is_public,
    )
    return jsonify({
        'status': 'ok',
        'message': f"已成功建立個人歌單「{pl['name']}」！專屬分享碼：{pl['share_code']}",
        'playlist': pl,
    })


@panel_bp.route('/api/panel/user/playlist', methods=['PUT'])
def user_playlist_update_api():
    """更新個人歌單（名稱、公開/私人狀態、或刪除/重新排序後的曲目清單）。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    existing = get_user_playlist(user_id)
    if existing is None:
        return jsonify({'status': 'error', 'message': '你尚未建立個人歌單'}), 404

    payload = request.get_json(silent=True) or {}
    name = None
    if 'name' in payload:
        name = str(payload.get('name') or '').strip()[:50]
        if not name:
            return jsonify({'status': 'error', 'message': '歌單名稱不能為空白'}), 400

    is_public = payload.get('is_public') if 'is_public' in payload else None
    tracks = payload.get('tracks') if 'tracks' in payload else None

    if tracks is not None and not isinstance(tracks, list):
        return jsonify({'status': 'error', 'message': '曲目清單格式不正確'}), 400

    if tracks is not None:
        # 整批曲目清單僅允許「重新排序／移除既有曲目」，不得夾帶新曲目或竄改欄位：
        # 依曲目識別鍵比對資料庫中既有曲目，並一律採用伺服器端已儲存的曲目資料
        def _track_key(t: Any) -> Optional[str]:
            if not isinstance(t, dict):
                return None
            for k in ('encoded', 'identifier', 'uri', 'url'):
                v = str(t.get(k) or '').strip()
                if v:
                    return f'{k}:{v}'
            return None

        existing_by_key: dict[str, dict] = {}
        for t in existing.get('tracks') or []:
            for k in ('encoded', 'identifier', 'uri', 'url'):
                v = str(t.get(k) or '').strip()
                if v:
                    existing_by_key.setdefault(f'{k}:{v}', t)
        resolved_tracks = []
        for t in tracks:
            key = _track_key(t)
            stored = existing_by_key.get(key) if key else None
            if stored is None:
                return jsonify({'status': 'error', 'message': '❌ 曲目清單僅能重新排序或移除既有歌曲，新增歌曲請使用「新增歌曲」功能'}), 400
            resolved_tracks.append(stored)
        tracks = resolved_tracks

    def _parse_index(raw: Any) -> Optional[int]:
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    # 若是單筆刪除或單筆排序指令，也支援透過 action 處理
    action = str(payload.get('action') or '').strip()
    if action == 'remove_track':
        idx = _parse_index(payload.get('index', -1))
        if idx is None:
            return jsonify({'status': 'error', 'message': '❌ 歌曲編號格式無效'}), 400
        updated_pl, removed = remove_track_from_user_playlist(user_id, idx)
        if removed is None or updated_pl is None:
            return jsonify({'status': 'error', 'message': '找不到指定的歌曲編號'}), 400
        return jsonify({
            'status': 'ok',
            'message': f"已從歌單移除「{removed.get('title', '未知曲目')}」",
            'playlist': updated_pl,
        })
    elif action == 'reorder_track':
        from_idx = _parse_index(payload.get('from_index', -1))
        to_idx = _parse_index(payload.get('to_index', -1))
        if from_idx is None or to_idx is None:
            return jsonify({'status': 'error', 'message': '❌ 排序編號格式無效'}), 400
        updated_pl, moved = reorder_track_in_user_playlist(user_id, from_idx, to_idx)
        if moved is None or updated_pl is None:
            return jsonify({'status': 'error', 'message': '重新排序編號超出範圍'}), 400
        return jsonify({
            'status': 'ok',
            'message': f"已將「{moved.get('title', '未知曲目')}」移至第 {to_idx + 1} 首",
            'playlist': updated_pl,
        })

    updated_pl = update_user_playlist(
        user_id,
        name=name,
        owner_name=_user_display_name(user),
        is_public=bool(is_public) if is_public is not None else None,
        tracks=tracks[:PLAYLIST_MAX_TRACKS] if tracks is not None else None,
    )
    return jsonify({
        'status': 'ok',
        'message': '個人歌單設定已成功儲存！',
        'playlist': updated_pl,
    })


@panel_bp.route('/api/panel/user/playlist', methods=['DELETE'])
def user_playlist_delete_api():
    """刪除當前登入用戶的個人歌單。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    deleted = delete_user_playlist(user_id)
    if not deleted:
        return jsonify({'status': 'error', 'message': '找不到可刪除的歌單'}), 404
    return jsonify({
        'status': 'ok',
        'message': '個人歌單已永久刪除，舊分享碼已失效。',
        'playlist': None,
    })


@panel_bp.route('/api/panel/user/playlist/regenerate-code', methods=['POST'])
def user_playlist_regenerate_code_api():
    """重新產生 6 碼英數混合分享碼，並使舊的分享碼與他人收藏立即失效。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    updated_pl = regenerate_user_playlist_share_code(user_id)
    if updated_pl is None:
        return jsonify({'status': 'error', 'message': '你尚未建立個人歌單'}), 404
    return jsonify({
        'status': 'ok',
        'message': f"已重新產生分享碼：{updated_pl['share_code']}（舊分享碼已立即失效）",
        'playlist': updated_pl,
    })


def _resolve_playlist_track_query(
    query: str,
    payload: dict,
    target_label: str = '歌單',
) -> tuple[list[dict], bool, Optional[str]]:
    """將網頁面板輸入的關鍵字／網址解析為可寫入歌單的曲目 dict 清單（個人歌單與官方歌單共用）。

    回傳 (曲目清單, 是否為 YouTube 播放清單批次匯入, 錯誤訊息)；有錯誤訊息時曲目清單為空。
    """
    # 依指示：在具備 Premium 應用程式前，輸入 Spotify 連結一律提示不支援
    if looks_like_spotify(query):
        return [], False, '目前不支援 Spotify 音源，請改用 YouTube 或 SoundCloud 連結／關鍵字。'

    from cogs.music import parse_youtube_playlist_url
    yt_url = parse_youtube_playlist_url(query)
    if yt_url:
        scan_limit = max(PLAYLIST_MAX_TRACKS, 1000)
        track_dicts = []
        bot = get_bot()
        if bot and getattr(bot, 'loop', None) and bot.loop.is_running():
            music_cog = bot.get_cog('Music')
            if music_cog is not None:
                async def _resolve_yt_playlist():
                    return await music_cog._fetch_youtube_playlist(
                        yt_url, scan_limit, supplement_all=True
                    )
                try:
                    fetch_res = run_coroutine_threadsafe(_resolve_yt_playlist(), timeout=45)
                    for yt_trk in (fetch_res.tracks if fetch_res else []):
                        td = music_cog._youtube_track_to_playlist_dict(yt_trk)
                        if td is not None:
                            track_dicts.append(td)
                except Exception as exc:
                    print(f"⚠️ 網頁面板透過 Lavalink 解析 YouTube 歌單失敗 ({redact_secrets(query)}): {redact_secrets(str(exc))}")

        if not track_dicts:
            return [], True, '無法解析此 YouTube 播放清單，或清單內曲目均為直播串流／私人影片。'
        return track_dicts, True, None

    track_dict = None
    bot = get_bot()
    if bot and getattr(bot, 'loop', None) and bot.loop.is_running():
        music_cog = bot.get_cog('Music')
        if music_cog is not None:
            async def _resolve_via_lavalink():
                tracks = await music_cog._fetch_tracks_with_fallback(query)
                if not tracks:
                    return None
                first = tracks[0] if not hasattr(tracks, 'tracks') else (tracks.tracks[0] if tracks.tracks else None)
                if first is None:
                    return None
                if music_cog._is_live_track(first):
                    return 'IS_LIVE'
                return music_cog._playable_to_playlist_dict(first, fallback_query=query)

            try:
                track_dict = run_coroutine_threadsafe(_resolve_via_lavalink(), timeout=12)
            except Exception as exc:
                print(f"⚠️ 網頁面板透過 Lavalink 解析歌曲失敗 ({redact_secrets(query)}): {redact_secrets(str(exc))}")

    if track_dict == 'IS_LIVE':
        return [], False, f'直播串流（Live Stream）無法加入{target_label}，請選擇一般的音訊或影片歌曲。'

    # 若 Lavalink 暫時未連線或找不到，仍允許以關鍵字/網址預存，待實際於語音頻道播放時由 _play_track 即時解析
    if track_dict is None:
        is_url = query.startswith('http://') or query.startswith('https://')
        track_dict = {
            'title': str(payload.get('title') or query)[:120],
            'author': str(payload.get('author') or ('外部連結' if is_url else '待播放時自動解析'))[:80],
            'uri': query if is_url else None,
            'identifier': None,
            'length': 0,
            'is_stream': False,
            'is_seekable': True,
            'source': 'youtube',
            'artwork': get_track_artwork({'uri': query, 'source': 'youtube'}) if is_url else None,
            'encoded': None,
            'query': query,
        }
    return [track_dict], False, None


@panel_bp.route('/api/panel/user/playlist/add-track', methods=['POST'])
def user_playlist_add_track_api():
    """在網頁控制面板透過關鍵字或網址搜尋並新增歌曲至個人歌單。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    pl = get_user_playlist(user_id)
    if pl is None:
        return jsonify({'status': 'error', 'message': '請先建立個人歌單後再新增歌曲'}), 404

    current_tracks = pl.get('tracks') or []
    if len(current_tracks) >= PLAYLIST_MAX_TRACKS:
        return jsonify({
            'status': 'error',
            'message': f'歌單已達上限（{PLAYLIST_MAX_TRACKS} 首），請先刪除部分歌曲。',
        }), 400

    payload = request.get_json(silent=True) or {}
    query = str(payload.get('query') or '').strip()
    if not query:
        return jsonify({'status': 'error', 'message': '請輸入歌曲名稱、關鍵字或網址'}), 400

    track_dicts, is_batch, err_msg = _resolve_playlist_track_query(query, payload, target_label='個人歌單')
    if err_msg:
        return jsonify({'status': 'error', 'message': err_msg}), 400

    if is_batch:
        updated_pl, added_count, dup_count, overflow_count = add_tracks_to_user_playlist(
            user_id, track_dicts, owner_name=_user_display_name(user)
        )
        msg_parts = [f"已成功匯入 {added_count} 首歌曲！"]
        if dup_count > 0:
            msg_parts.append(f"忽略 {dup_count} 首重複")
        if overflow_count > 0:
            msg_parts.append(f"超過 {PLAYLIST_MAX_TRACKS} 首上限略過 {overflow_count} 首")
        return jsonify({
            'status': 'ok',
            'message': "，".join(msg_parts),
            'playlist': updated_pl,
            'added_count': added_count,
        })

    track_dict = track_dicts[0]
    updated_pl, added_count, dup_count, overflow_count = add_tracks_to_user_playlist(
        user_id, [track_dict], owner_name=_user_display_name(user)
    )
    if dup_count > 0:
        return jsonify({
            'status': 'warning',
            'message': f"歌單中已存在相同歌曲「{track_dict.get('title', query)}」，已自動忽略重複新增！",
            'playlist': updated_pl or pl,
            'duplicate': True,
        })
    if added_count <= 0 or updated_pl is None:
        return jsonify({'status': 'error', 'message': f'歌單已滿（上限 {PLAYLIST_MAX_TRACKS} 首）'}), 400

    return jsonify({
        'status': 'ok',
        'message': f"已將「{track_dict.get('title', query)}」加入歌單（第 {len(updated_pl.get('tracks') or [])} / {PLAYLIST_MAX_TRACKS} 首）！",
        'playlist': updated_pl,
        'added_track': track_dict,
    })


@panel_bp.route('/api/panel/user/playlist/saved', methods=['POST'])
def user_playlist_save_by_code_api():
    """透過 6 碼分享碼在網頁端收藏其他用戶的歌單。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    payload = request.get_json(silent=True) or {}
    code = str(payload.get('share_code') or '').strip().upper()
    if len(code) != 6 or not code.isalnum():
        return jsonify({'status': 'error', 'message': '請輸入有效的 6 碼英數混合分享碼'}), 400

    target_pl = get_playlist_by_share_code(code)
    if target_pl is None:
        return jsonify({'status': 'error', 'message': f'找不到分享碼為 {code} 的歌單（可能輸入錯誤或舊分享碼已失效）'}), 404

    if str(target_pl['user_id']) == user_id:
        return jsonify({'status': 'error', 'message': '這是你自己的歌單，無需重複收藏'}), 400

    save_shared_playlist_for_user(user_id, target_pl['user_id'], target_pl['share_code'])
    saved = get_saved_playlists_for_user(user_id)
    return jsonify({
        'status': 'ok',
        'message': f"已成功收藏 {target_pl.get('owner_name') or '其他用戶'} 的歌單「{target_pl['name']}」！",
        'saved_playlists': saved,
    })


@panel_bp.route('/api/panel/user/playlist/saved/<owner_id>', methods=['DELETE'])
def user_playlist_remove_saved_api(owner_id: str):
    """移除已收藏的他人的分享歌單。"""
    user = _get_logged_in_user()
    if not user:
        return jsonify({'status': 'error', 'message': '請先登入 Discord 帳號'}), 401

    user_id = str(user['id'])
    remove_saved_playlist_for_user(user_id, owner_id)
    saved = get_saved_playlists_for_user(user_id)
    return jsonify({
        'status': 'ok',
        'message': '已從收藏清單中移除該歌單。',
        'saved_playlists': saved,
    })


