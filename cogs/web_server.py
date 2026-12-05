import datetime
import gzip
import html as html_lib
import json
import math
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import OrderedDict
from typing import Any, Optional

# 確保直接執行此檔案 (如 python cogs/web_server.py 或 IDE 單獨除錯) 時，
# 正確將專案根目錄加入模組搜尋路徑，避免 ModuleNotFoundError: No module named 'cogs'
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import discord
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for as flask_url_for
from waitress import serve

try:
    from cogs.sanitize import redact_secrets
except ModuleNotFoundError:
    from sanitize import redact_secrets

try:
    from cogs.tls import create_verified_ssl_context
except ModuleNotFoundError:
    from tls import create_verified_ssl_context

# 註冊標準網頁字型 MIME 類型，避免 Windows/精簡 Linux 容器回傳 application/octet-stream 導致字體被拒
mimetypes.add_type('font/ttf', '.ttf')
mimetypes.add_type('font/otf', '.otf')
mimetypes.add_type('font/woff', '.woff')
mimetypes.add_type('font/woff2', '.woff2')
mimetypes.add_type('font/collection', '.ttc')

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, 'templates'),
    static_folder=os.path.join(BASE_DIR, 'static'),
)
# 模板自動重載：預設開啟，確保修改 HTML 模板後無需重啟行程即可即時生效（可透過環境變數關閉）。
app.config['TEMPLATES_AUTO_RELOAD'] = os.environ.get('TEMPLATES_AUTO_RELOAD', 'true').strip().lower() not in ('0', 'false', 'no')

# 靜態檔案快取與自動版本更新（Cache-Busting）：
# 1. override_url_for 自動在 static url_for 附加檔案最後修改時間戳記 (?v=mtime)。
#    當 CSS、JS 等靜態檔案修改後，mtime 改變，網址隨之改變，瀏覽器會立即載入新版。
# 2. 搭配 SEND_FILE_MAX_AGE_DEFAULT = 86400（1 天），讓未修改的靜態資源可直接命中瀏覽器快取，
#    大幅加速換頁與重複造訪速度，同時保留改檔即更新的便利性。
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400

# Session 密鑰與 Cookie 安全設定（供控制面板 OAuth2 登入與權限管理使用）
# main.py 於 import 本模組之後才載入 .env，故讀取密鑰等設定前須先自行載入（不覆寫已存在的環境變數）
load_dotenv(os.path.join(BASE_DIR, '.env'))
# 未設定密鑰時改用每次啟動隨機產生之密鑰（重啟後需重新登入），絕不使用寫死於原始碼的固定值，避免 Session 遭偽造
_configured_secret = (os.getenv('FLASK_SECRET_KEY') or os.getenv('SECRET_KEY') or '').strip()
if not _configured_secret:
    _secret_warning = '⚠️ [WebServer] 未設定 FLASK_SECRET_KEY，已改用隨機產生的暫時密鑰；重新啟動後所有登入狀態將失效，請於 .env 設定固定密鑰。'
    try:
        print(_secret_warning)
    except UnicodeEncodeError:
        # Windows cp950 等主控台無法輸出 emoji 時改輸出 ASCII 版本，避免啟動失敗
        print('[WebServer] WARNING: FLASK_SECRET_KEY is not set; using a temporary random secret key.')
app.secret_key = _configured_secret or secrets.token_hex(32)
app.config['SESSION_COOKIE_NAME'] = 'ji_robot_session'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# HTTPS 部署時 Session Cookie 僅經加密連線傳送：預設依 OAuth 回呼網址是否為 https 判定，
# 亦可由 SESSION_COOKIE_SECURE=1/0 明確覆寫（瀏覽器對 http://localhost 仍允許 Secure Cookie）
_cookie_secure_env = os.getenv('SESSION_COOKIE_SECURE', '').strip().lower()
if _cookie_secure_env in ('1', 'true', 'yes', 'on'):
    app.config['SESSION_COOKIE_SECURE'] = True
elif _cookie_secure_env in ('0', 'false', 'no', 'off'):
    app.config['SESSION_COOKIE_SECURE'] = False
else:
    app.config['SESSION_COOKIE_SECURE'] = os.getenv('DISCORD_REDIRECT_URI', '').strip().lower().startswith('https://')

from cogs.panel_bp import panel_bp
app.register_blueprint(panel_bp)

from cogs.profile_bp import profile_bp
app.register_blueprint(profile_bp)

# 靜態檔案 mtime 短期快取（5 秒 TTL，減少每次渲染重複呼叫 os.stat 的磁碟 I/O）
_static_mtime_cache: dict[str, tuple[float, int]] = {}
_STATIC_MTIME_TTL = 5.0

# 靜態資源 Gzip 壓縮快取：{(path, mtime_v): compressed_bytes}
# 限制最大筆數與單檔大小上限，滿時淘汰最舊項目，避免長期運行無限成長
_STATIC_GZIP_CACHE_MAX_ENTRIES = 32
_STATIC_GZIP_CACHE_MAX_FILE_BYTES = 1024 * 1024  # 1 MiB：涵蓋 panel.js／profile.js（約 300 KB），避免每次請求重新壓縮
_static_gzip_cache_lock = threading.Lock()
_static_gzip_cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_COMPRESSIBLE_MIMETYPES = frozenset({
    'text/html',
    'text/css',
    'text/plain',
    'text/javascript',
    'application/javascript',
    'application/x-javascript',
    'application/json',
    'image/svg+xml',
})


@app.after_request
def _apply_security_headers(response):
    """全站基礎安全標頭：禁止 MIME 嗅探、禁止被其他網站以 iframe 嵌入（防點擊劫持）、限制 Referer 外洩。

    使用 setdefault，保留個別端點（如圖片代理的沙箱 CSP）自行設定的值。
    """
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Content-Security-Policy', "frame-ancestors 'self'")
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    return response


@app.after_request
def _compress_and_optimize_response(response):
    """對 HTML / CSS / JS / JSON / SVG 自動進行 Gzip 壓縮，減少 70%~80% 網路傳輸體積。"""
    if request.path.startswith('/static/fonts/') or request.path.startswith('/api/profile/font/'):
        response.headers.setdefault('Access-Control-Allow-Origin', '*')
        if response.status_code not in (200, 206, 304):
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'

    if (
        response.status_code != 200
        or 'gzip' not in request.headers.get('Accept-Encoding', '').lower()
        or 'Content-Encoding' in response.headers
        or response.mimetype not in _COMPRESSIBLE_MIMETYPES
    ):
        return response

    try:
        # 針對 /static/ 靜態 CSS/JS 資源啟用帶版本號的記憶體壓縮快取（有容量與單檔大小上限）
        if request.path.startswith('/static/'):
            v_key = request.args.get('v', '')
            cache_key = (request.path, v_key)
            with _static_gzip_cache_lock:
                gz_data = _static_gzip_cache.get(cache_key)
                if gz_data is not None:
                    _static_gzip_cache.move_to_end(cache_key)
            if gz_data is None:
                response.direct_passthrough = False
                raw_data = response.get_data()
                if len(raw_data) < 512:
                    return response
                gz_data = gzip.compress(raw_data, compresslevel=6)
                if len(raw_data) <= _STATIC_GZIP_CACHE_MAX_FILE_BYTES:
                    with _static_gzip_cache_lock:
                        if cache_key in _static_gzip_cache:
                            _static_gzip_cache.move_to_end(cache_key)
                        else:
                            while len(_static_gzip_cache) >= _STATIC_GZIP_CACHE_MAX_ENTRIES:
                                _static_gzip_cache.popitem(last=False)
                        _static_gzip_cache[cache_key] = gz_data
            else:
                response.direct_passthrough = False
            response.set_data(gz_data)
            response.headers['Content-Encoding'] = 'gzip'
            response.headers['Content-Length'] = str(len(gz_data))
            response.headers['Vary'] = 'Accept-Encoding'
            return response

        if response.direct_passthrough:
            return response

        raw_data = response.get_data()
        if len(raw_data) < 512:
            return response

        gz_data = gzip.compress(raw_data, compresslevel=6)
        response.set_data(gz_data)
        response.headers['Content-Encoding'] = 'gzip'
        response.headers['Content-Length'] = str(len(gz_data))
        response.headers['Vary'] = 'Accept-Encoding'
    except Exception:
        pass
    return response


@app.context_processor
def override_url_for():
    """覆寫 Jinja 模板內的 url_for，自動為 static 檔案附加 ?v=<mtime> 快取標記"""
    return dict(url_for=_versioned_url_for)


def _versioned_url_for(endpoint: str, **values) -> str:
    if endpoint == 'static':
        filename = values.get('filename')
        if filename and app.static_folder:
            now = time.monotonic()
            cached = _static_mtime_cache.get(filename)
            if cached and (now - cached[0]) < _STATIC_MTIME_TTL:
                values['v'] = cached[1]
            else:
                file_path = os.path.join(app.static_folder, filename)
                if os.path.exists(file_path):
                    mtime = int(os.stat(file_path).st_mtime)
                    _static_mtime_cache[filename] = (now, mtime)
                    values['v'] = mtime
    return flask_url_for(endpoint, **values)

# ---------- 機器人實際上線時間（以 Discord 連線為準） ----------
# 為什麼不用「行程啟動時間」：行程活著不等於機器人活著。discord.py 掉線後會
# 自動重連，若以模組匯入的時間當基準，重連後儀表板會顯示「已連續運行好幾天」，
# 明明中間斷線過。儀表板要的是「機器人實際連線了多久」，所以基準點綁在
# on_connect / on_disconnect（由 main.py 的事件呼叫），重連就歸零。
# 這個值由 Discord 事件執行緒寫入、waitress 工作執行緒讀取；單純的 float 指派
# 與讀取在 CPython 的 GIL 下是原子的，不需要額外加鎖。
_bot_connected_since: Optional[float] = None


def mark_bot_connected() -> None:
    """由 main.py 的 on_connect 事件呼叫：從現在開始計算上線時間。"""
    global _bot_connected_since
    _bot_connected_since = time.monotonic()


def mark_bot_disconnected() -> None:
    """由 main.py 的 on_disconnect 事件呼叫：標記為離線，上線時間暫停計算。"""
    global _bot_connected_since
    _bot_connected_since = None


def get_bot_uptime() -> tuple[Optional[float], bool]:
    """回傳 (已連線秒數, 是否在線)。尚未連線或已斷線時回傳 (None, False)。"""
    if _bot_connected_since is None:
        return None, False
    return time.monotonic() - _bot_connected_since, True


def _format_uptime_seconds(total_seconds: float) -> str:
    total_seconds = max(0, int(total_seconds))
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{days}天, {hours}小時\n{minutes}分, {seconds}秒"


# ---------- UptimeRobot 監控資料快取（避免每次造訪首頁都同步阻塞與觸發速率限制） ----------
_uptime_cache_lock = threading.Lock()
_uptime_first_fetch_lock = threading.Lock()
_uptime_cache: dict[str, Any] = {
    'timestamp': 0.0,
    'data': None,
    'refreshing': False,
}
_UPTIME_CACHE_TTL = 90.0       # 成功時快取 90 秒
_UPTIME_ERROR_CACHE_TTL = 30.0 # 錯誤時冷卻 30 秒


def _fetch_uptime_data_uncached() -> dict[str, Any]:
    api_key = os.getenv('UPTIMEROBOT_API_KEY')
    monitor_id = os.getenv('UPTIMEROBOT_MONITOR_ID')

    if not api_key or not monitor_id:
        return {
            'status': 'unconfigured',
            'message': '尚未設定 UPTIMEROBOT_API_KEY / UPTIMEROBOT_MONITOR_ID',
        }

    # 修正: logs 只能是 0 或 1（是否回傳事件記錄），不是筆數。
    # 另外要拿 24h/7d/30d/90d 的正常運行率，正確參數是 custom_uptime_ratios
    # （輸入天數，用 "-" 分隔），custom_uptime_ranges 是另一個參數，
    # 格式是時間戳記區間（start_end-start_end...），傳天數進去會驗證失敗。
    payload = urllib.parse.urlencode({
        'api_key': api_key,
        'format': 'json',
        'monitors': monitor_id,
        'logs': 0,
        'custom_uptime_ratios': '1-7-30-90',
        'all_time_uptime_ratio': '1',
    }).encode('utf-8')

    try:
        req = urllib.request.Request(
            'https://api.uptimerobot.com/v2/getMonitors',
            data=payload,
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read().decode('utf-8'))
    except Exception as exc:  # pragma: no cover - runtime dependency on external API
        # 修正（M2）：這個 message 會原封不動回傳給任何未認證的網站訪客，
        # 不能把原始例外字串（可能含 URL、api_key 等）直接外流。
        print(f">>> UptimeRobot API 查詢失敗: {redact_secrets(exc)}")
        return {
            'status': 'error',
            'message': '監控服務暫時無法連線，請稍後再試。',
        }

    if data.get('stat') != 'ok':
        error_message = data.get('error', {}).get('message', 'UptimeRobot API 查詢失敗')
        print(f">>> UptimeRobot API 回應錯誤: {redact_secrets(error_message)}")
        return {
            'status': 'error',
            'message': '監控服務查詢失敗，請稍後再試。',
        }

    monitors = data.get('monitors') or []
    if not monitors:
        return {
            'status': 'error',
            'message': '找不到對應的 UptimeRobot Monitor',
        }

    monitor = monitors[0]

    # 修正: 請求參數是 custom_uptime_ratios，但 UptimeRobot 回傳的欄位名稱是
    # 單數的 custom_uptime_ratio，值是用 "-" 分隔的字串（依照請求順序對應 1-7-30-90）
    custom_ranges_raw = monitor.get('custom_uptime_ratio') or ''
    ranges_list = custom_ranges_raw.split('-') if custom_ranges_raw else []

    def _range_value(index: int) -> str:
        if index < len(ranges_list) and ranges_list[index]:
            return ranges_list[index]
        return '0'

    uptime = {
        '24h': _range_value(0),
        '7d': _range_value(1),
        '30d': _range_value(2),
        '90d': _range_value(3),
        'all': monitor.get('all_time_uptime_ratio') or '0',
    }

    status_text = {
        0: '暫停',
        1: '待命',
        2: '在線',
        8: '維護',
        9: '離線',
    }.get(monitor.get('status'), '未知')

    return {
        'status': 'ok',
        'friendly_name': monitor.get('friendly_name', '機器人監控'),
        'status_code': monitor.get('status'),
        'status_text': status_text,
        'uptime': uptime,
        'logs': monitor.get('logs') or [],
    }


def _refresh_uptime_cache_bg():
    try:
        fresh = _fetch_uptime_data_uncached()
        with _uptime_cache_lock:
            if fresh.get('status') == 'ok' or _uptime_cache['data'] is None:
                _uptime_cache['data'] = fresh
            _uptime_cache['timestamp'] = time.monotonic()
    finally:
        with _uptime_cache_lock:
            _uptime_cache['refreshing'] = False


def _fetch_uptime_data() -> dict[str, Any]:
    now = time.monotonic()
    cached_data = _uptime_cache['data']
    if cached_data is not None:
        ttl = _UPTIME_CACHE_TTL if cached_data.get('status') == 'ok' else _UPTIME_ERROR_CACHE_TTL
        if (now - _uptime_cache['timestamp']) < ttl:
            return cached_data
        # Stale-While-Revalidate：已有快取時立即回傳，並於背景執行緒非同步刷新
        with _uptime_cache_lock:
            if not _uptime_cache['refreshing']:
                _uptime_cache['refreshing'] = True
                threading.Thread(target=_refresh_uptime_cache_bg, daemon=True).start()
        return cached_data

    # 首次請求（尚無快取）時同步查詢一次並寫入快取。
    # 以獨立的首次查詢鎖讓同時湧入的請求只打一次外部 API；網路呼叫期間不持有快取鎖，
    # 背景刷新與其他讀取快取的程式不會被最長 10 秒的逾時卡住。
    with _uptime_first_fetch_lock:
        cached_data = _uptime_cache['data']
        if cached_data is not None:
            return cached_data
        fresh = _fetch_uptime_data_uncached()
        with _uptime_cache_lock:
            if _uptime_cache['data'] is None:
                _uptime_cache['data'] = fresh
                _uptime_cache['timestamp'] = time.monotonic()
            return _uptime_cache['data']


def _warm_uptime_cache() -> None:
    """伺服器啟動時於背景預先取得監控資料，讓第一位訪客不必等待外部 API。"""
    try:
        _fetch_uptime_data()
    except Exception:
        pass


@app.route('/')
def home():
    return render_template('index.html')


@app.route('/docs')
def docs_page():
    return render_template('docs.html')


@app.route('/terms')
def terms_page():
    return render_template('terms.html')


@app.route('/privacy')
def privacy_page():
    return render_template('privacy.html')


DISCORD_INVITE_URL = os.getenv(
    'DISCORD_INVITE_URL',
    'https://discord.com/oauth2/authorize?client_id=1477930641944350952&permissions=8&integration_type=0&scope=bot+applications.commands',
)


@app.route('/invite')
@app.route('/invite/')
def invite_redirect():
    return redirect(DISCORD_INVITE_URL, code=302)


# ---------- GitHub 最新 Commit 紀錄快取與解析 ----------
COMMITS_CACHE_FILE = os.path.join(BASE_DIR, 'commits_cache.json')
TZ_UTC8 = datetime.timezone(datetime.timedelta(hours=8))
_commits_cache_lock = threading.RLock()
_commits_cache: dict[str, Any] = {
    'timestamp': 0.0,
    'remote_timestamp': 0.0,
    'commits': [],
    'limit': 0,
    'remote_commits': [],
    'remote_etag': '',
    'refreshing': False,
    'source': '',
}
_commits_sync_thread_started = False
_COMMITS_CACHE_TTL = 60.0       # 記憶體快取有效期（秒）
_COMMITS_BG_SYNC_INTERVAL = 60.0  # 背景定期向 GitHub 同步 commits_cache.json 間隔（秒，ETag 304 不計入 REST 配額）
_COMMITS_ERROR_COOLDOWN = 30.0  # 外部同步失敗後的最短重試冷卻時間（秒）


_DEFAULT_GITHUB_REPO = 'Chien-JungSu/Discord-Bot'


def _github_repo() -> str:
    """GitHub 儲存庫（owner/name），統一由 GITHUB_REPO 環境變數設定。"""
    return (os.getenv('GITHUB_REPO') or _DEFAULT_GITHUB_REPO).strip() or _DEFAULT_GITHUB_REPO


def _github_commits_url() -> str:
    """開發更新紀錄頁「查看更多」連結：與抓取提交紀錄使用同一儲存庫與分支設定。"""
    branch = (os.getenv('GITHUB_COMMITS_BRANCH') or 'main').strip() or 'main'
    return f"https://github.com/{_github_repo()}/commits/{urllib.parse.quote(branch, safe='')}"


def _format_relative_time_zh(iso_date: str, fallback_date: str = '') -> tuple[str, str, str]:
    """將 ISO 時間正規化為 UTC+8 日期字串與中文相對時間。"""
    date_str = fallback_date or iso_date
    normalized_iso = iso_date
    relative_time = date_str
    if not iso_date:
        return date_str, normalized_iso, relative_time
    try:
        clean_iso = str(iso_date).strip().replace('Z', '+00:00')
        commit_dt = datetime.datetime.fromisoformat(clean_iso)
        if commit_dt.tzinfo is None:
            commit_dt = commit_dt.replace(tzinfo=TZ_UTC8)
        else:
            commit_dt = commit_dt.astimezone(TZ_UTC8)
        date_str = commit_dt.strftime('%Y-%m-%d %H:%M:%S')
        normalized_iso = commit_dt.isoformat()
        now_dt = datetime.datetime.now(TZ_UTC8)
        diff = max(0.0, (now_dt - commit_dt).total_seconds())
        if diff < 60:
            relative_time = '剛剛'
        elif diff < 3600:
            relative_time = f'{int(diff // 60)} 分鐘前'
        elif diff < 86400:
            relative_time = f'{int(diff // 3600)} 小時前'
        elif diff < 86400 * 30:
            relative_time = f'{int(diff // 86400)} 天前'
        elif diff < 86400 * 365:
            relative_time = f'{int(diff // (86400 * 30))} 個月前'
        else:
            relative_time = f'{int(diff // (86400 * 365))} 年前'
    except Exception:
        relative_time = date_str
    return date_str, normalized_iso, relative_time


def _with_fresh_relative_time(commit: dict[str, Any]) -> dict[str, Any]:
    """回傳重新計算過相對時間的 commit 複本，避免記憶體快取隨時間推移顯示過期字串。"""
    item = dict(commit)
    iso = str(item.get('iso_date') or '')
    if iso:
        date_str, norm_iso, rel = _format_relative_time_zh(iso, str(item.get('date') or ''))
        item['date'] = date_str
        item['iso_date'] = norm_iso
        item['relative_time'] = rel
    return item


def _parse_commit_iso_dt(iso_date: str) -> datetime.datetime:
    """將 commit ISO 字串轉為可用於新舊比較的 UTC-aware datetime。"""
    if not iso_date:
        return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    try:
        clean_iso = str(iso_date).strip().replace('Z', '+00:00')
        dt = datetime.datetime.fromisoformat(clean_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_UTC8)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


def _format_commit_info(
    full_hash: str,
    short_hash: str,
    raw_subject: str,
    author: str,
    date_str: str,
    iso_date: str = '',
    body: str = '',
) -> dict[str, Any]:
    """格式化單則 Commit 資訊，支援 Conventional Commits 前綴解析與相對時間計算（統一使用 UTC+8 時區）。"""
    match = re.match(r'^([a-zA-Z]+)(?:\(([^)]+)\))?!?:\s*(.*)$', raw_subject)
    if match:
        c_type = match.group(1).lower()
        scope = match.group(2)
        display_subject = match.group(3)
    else:
        c_type = 'commit'
        scope = None
        display_subject = raw_subject

    type_meta = {
        'feat': {'label': '新增功能', 'tag': 'FEAT', 'cls': 'badge-feat'},
        'fix': {'label': '問題修復', 'tag': 'FIX', 'cls': 'badge-fix'},
        'docs': {'label': '文檔更新', 'tag': 'DOCS', 'cls': 'badge-docs'},
        'style': {'label': '介面優化', 'tag': 'STYLE', 'cls': 'badge-style'},
        'refactor': {'label': '重構調整', 'tag': 'REFACTOR', 'cls': 'badge-refactor'},
        'perf': {'label': '效能優化', 'tag': 'PERF', 'cls': 'badge-perf'},
        'chore': {'label': '專案維護', 'tag': 'CHORE', 'cls': 'badge-chore'},
    }.get(c_type, {'label': '提交更新', 'tag': c_type.upper() if len(c_type) <= 6 else 'COMMIT', 'cls': 'badge-commit'})

    date_str, iso_date, relative_time = _format_relative_time_zh(iso_date, date_str)
    repo = _github_repo()

    return {
        'full_hash': full_hash,
        'short_hash': short_hash,
        'subject': raw_subject,
        'display_subject': display_subject,
        'author': author,
        'date': date_str,
        'iso_date': iso_date,
        'relative_time': relative_time,
        'body': body,
        'type': c_type,
        'scope': scope,
        'badge_label': type_meta['label'],
        'badge_tag': type_meta['tag'],
        'badge_cls': type_meta['cls'],
        'github_url': f'https://github.com/{repo}/commit/{full_hash}',
    }


def _parse_commit_record(record: str) -> Optional[dict[str, Any]]:
    """解析由本機 git log --format 輸出的單行 commit 紀錄。"""
    parts = record.strip().split('\x1f')
    if len(parts) < 5:
        return None
    full_hash = parts[0].strip()
    short_hash = parts[1].strip()
    raw_subject = parts[2].strip()
    author = parts[3].strip()
    date_str = parts[4].strip()
    iso_date = parts[5].strip() if len(parts) > 5 else ''
    body = parts[6].strip() if len(parts) > 6 else ''

    return _format_commit_info(
        full_hash=full_hash,
        short_hash=short_hash,
        raw_subject=raw_subject,
        author=author,
        date_str=date_str,
        iso_date=iso_date,
        body=body,
    )


def _parse_github_api_commit(item: dict[str, Any]) -> Optional[dict[str, Any]]:
    """解析由 GitHub REST API /commits 回傳的單筆 commit 紀錄。"""
    full_hash = item.get('sha', '').strip()
    if not full_hash:
        return None
    short_hash = full_hash[:7]
    commit_data = item.get('commit') or {}
    msg = commit_data.get('message') or ''
    lines = msg.splitlines()
    raw_subject = lines[0].strip() if lines else ''
    body = '\n'.join(lines[1:]).strip() if len(lines) > 1 else ''

    author_obj = commit_data.get('author') or {}
    author = author_obj.get('name') or (item.get('author') or {}).get('login') or 'GitHub User'
    iso_date = author_obj.get('date', '')

    date_str = iso_date
    if iso_date:
        try:
            dt = datetime.datetime.fromisoformat(iso_date.replace('Z', '+00:00')).astimezone(TZ_UTC8)
            date_str = dt.strftime('%Y-%m-%d %H:%M:%S')
        except Exception:
            pass

    return _format_commit_info(
        full_hash=full_hash,
        short_hash=short_hash,
        raw_subject=raw_subject,
        author=author,
        date_str=date_str,
        iso_date=iso_date,
        body=body,
    )


def _is_cache_commit(commit: dict[str, Any]) -> bool:
    """判斷該 commit 是否為維護 commits_cache.json 的提交，以在網頁 /commit 頁面中自動忽略。"""
    subject = str(commit.get('subject') or '').strip().lower()
    display_subject = str(commit.get('display_subject') or '').strip().lower()
    body = str(commit.get('body') or '').strip().lower()
    text = f"{subject} {display_subject} {body}"

    # 1. 包含快取檔案名稱或特定命名
    if 'commits_cache' in text or 'commits-cache' in text or 'commit_cache' in text:
        return True

    # 2. 匹配 "commits cache", "commit cache", "update cache", "sync cache" 等短語
    if re.search(r'\bcommits?\s+cache\b', text, re.IGNORECASE) or re.search(r'\b(update|sync)\s+cache\b', text, re.IGNORECASE):
        return True

    # 3. 專門針對維護快取的 chore 提交（例如 "chore: update cache", "chore: 更新本機快取", "chore: 更新 commit 快取" 等）
    if subject.startswith('chore:') or subject.startswith('chore(') or commit.get('type') == 'chore':
        if '快取' in text or 'cache' in text:
            return True

    return False


def _fetch_commits_from_local_git(limit: int = 10) -> list[dict[str, Any]]:
    """嘗試從本機 .git 目錄執行 git log 取得 commit 紀錄（自動忽略 commits_cache.json 相關提交）。"""
    git_dir = os.path.join(BASE_DIR, '.git')
    # 若本機非 git 儲存庫（如雲端主機/容器部屬未攜帶 .git），直接返回空清單，避免拋出 fatal 錯誤
    if not os.path.exists(git_dir):
        return []

    try:
        # 讀取較多筆數以確保過濾 commits_cache 後仍有足夠數量的有效 commit
        fetch_limit = max(50, limit * 4)
        res = subprocess.run(
            [
                'git',
                'log',
                '-n',
                str(fetch_limit),
                '--format=%H%x1f%h%x1f%s%x1f%an%x1f%ad%x1f%aI%x1f%b%x1e',
                '--date=format:%Y-%m-%d %H:%M:%S',
            ],
            cwd=BASE_DIR,
            capture_output=True,
            encoding='utf-8',
            errors='replace',
            timeout=5.0,
        )
        if res.returncode != 0:
            return []

        commits: list[dict[str, Any]] = []
        for record in res.stdout.strip('\x1e\n').split('\x1e'):
            if not record.strip():
                continue
            item = _parse_commit_record(record)
            if item and not _is_cache_commit(item):
                commits.append(item)
                if len(commits) >= limit:
                    break
        return commits
    except Exception:
        return []


def _parse_github_atom_commits(xml_text: str, limit: int = 10) -> list[dict[str, Any]]:
    """解析 GitHub commits/<branch>.atom 公開訂閱源，作為 REST API 限流時的免配額備援。"""
    if not xml_text or '<!ENTITY' in xml_text.upper():
        return []
    root = ET.fromstring(xml_text)
    ns = {'atom': 'http://www.w3.org/2005/Atom'}
    commits: list[dict[str, Any]] = []
    for entry in root.findall('atom:entry', ns):
        entry_id = (entry.findtext('atom:id', default='', namespaces=ns) or '').strip()
        link_el = entry.find('atom:link', ns)
        link_href = str(link_el.attrib.get('href', '')).strip() if link_el is not None else ''

        full_hash = ''
        if '/Commit/' in entry_id:
            full_hash = entry_id.rsplit('/Commit/', 1)[-1].strip()
        elif '/' in entry_id:
            full_hash = entry_id.rsplit('/', 1)[-1].strip()
        if not full_hash and '/commit/' in link_href:
            full_hash = link_href.rsplit('/commit/', 1)[-1].strip()
        if not full_hash:
            continue

        raw_title = (entry.findtext('atom:title', default='', namespaces=ns) or '').strip()
        title_lines = [line.strip() for line in raw_title.splitlines() if line.strip()]
        raw_subject = title_lines[0] if title_lines else ''
        author_name = (entry.findtext('atom:author/atom:name', default='', namespaces=ns) or '').strip() or 'GitHub User'
        iso_date = (entry.findtext('atom:updated', default='', namespaces=ns) or '').strip()

        body = ''
        content_raw = entry.findtext('atom:content', default='', namespaces=ns) or ''
        if content_raw:
            plain = html_lib.unescape(re.sub(r'<[^>]+>', '', content_raw)).strip()
            plain_lines = plain.splitlines()
            if len(plain_lines) > 1:
                body = '\n'.join(plain_lines[1:]).strip()

        parsed = _format_commit_info(
            full_hash=full_hash,
            short_hash=full_hash[:7],
            raw_subject=raw_subject,
            author=author_name,
            date_str=iso_date,
            iso_date=iso_date,
            body=body,
        )
        if not _is_cache_commit(parsed):
            commits.append(parsed)
            if len(commits) >= limit:
                break
    return commits


def _fetch_commits_from_github_atom(limit: int = 10) -> list[dict[str, Any]]:
    """當 GitHub REST API 遭遇共享 IP 限流 (403/429) 時，改由 commits Atom feed 同步最新紀錄。"""
    repo = _github_repo()
    branch = (os.getenv('GITHUB_COMMITS_BRANCH') or 'main').strip() or 'main'
    safe_branch = urllib.parse.quote(branch, safe='')
    url = f"https://github.com/{repo}/commits/{safe_branch}.atom"
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': 'Mozilla/5.0 (compatible; DiscordBot-CommitFetcher/1.0)',
            'Accept': 'application/atom+xml, application/xml, text/xml',
        },
    )
    try:
        ssl_ctx = create_verified_ssl_context()
        with urllib.request.urlopen(req, timeout=10.0, context=ssl_ctx) as resp:
            if resp.status == 200:
                xml_text = resp.read().decode('utf-8', errors='replace')
                return _parse_github_atom_commits(xml_text, limit=limit)
    except Exception as exc:
        print(f">>> [Web] GitHub Atom feed 同步 commit 失敗: {redact_secrets(exc)}", file=sys.stderr, flush=True)
    return []


def _fetch_commits_from_github_api_with_etag(
    limit: int = 10,
    etag: str = '',
) -> tuple[str, str, list[dict[str, Any]]]:
    """透過 GitHub REST API 取得最新 commit（支援 ETag、certifi TLS 與 Atom feed 免限流備援）。

    回傳 (status, etag, commits)，其中 status 為 'ok'、'not_modified' 或 'error'。
    """
    repo = _github_repo()
    branch = (os.getenv('GITHUB_COMMITS_BRANCH') or '').strip()
    per_page = min(100, max(30, limit * 4))
    params = {'per_page': str(per_page)}
    if branch:
        params['sha'] = branch
    url = f"https://api.github.com/repos/{repo}/commits?{urllib.parse.urlencode(params)}"

    headers = {
        'User-Agent': 'Mozilla/5.0 (compatible; DiscordBot-CommitFetcher/1.0)',
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    github_token = (os.getenv('GITHUB_TOKEN') or '').strip()
    if github_token:
        headers['Authorization'] = f"Bearer {github_token}"
    if etag:
        headers['If-None-Match'] = etag

    req = urllib.request.Request(url, headers=headers)
    try:
        ssl_ctx = create_verified_ssl_context()
        with urllib.request.urlopen(req, timeout=10.0, context=ssl_ctx) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode('utf-8'))
                commits: list[dict[str, Any]] = []
                for item in data:
                    parsed = _parse_github_api_commit(item)
                    if parsed and not _is_cache_commit(parsed):
                        commits.append(parsed)
                        if len(commits) >= limit:
                            break
                resp_etag = str(resp.headers.get('ETag') or '').strip() if resp.headers else ''
                return 'ok', resp_etag, commits
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            resp_etag = str(exc.headers.get('ETag') or etag or '').strip() if exc.headers else etag
            return 'not_modified', resp_etag, []
        print(f">>> [Web] GitHub API 同步 commit 失敗 (HTTP {exc.code}): {redact_secrets(exc)}", file=sys.stderr, flush=True)
    except Exception as exc:
        print(f">>> [Web] GitHub API 同步 commit 失敗: {redact_secrets(exc)}", file=sys.stderr, flush=True)

    # 若 REST API 限流或異常，自動改用公開 Atom feed（無 60 次/小時 API 配額限制）
    atom_commits = _fetch_commits_from_github_atom(limit=limit)
    if atom_commits:
        return 'ok', '', atom_commits
    return 'error', '', []


def _fetch_commits_from_github_api(limit: int = 10) -> list[dict[str, Any]]:
    """透過 GitHub 官方公開 REST API 取得最新 commit（自動忽略 commits_cache.json）。"""
    status, _, commits = _fetch_commits_from_github_api_with_etag(limit=limit, etag='')
    return commits if status == 'ok' else []


def _load_disk_cached_commits() -> list[dict[str, Any]]:
    """從硬碟備援檔案讀取最後一次成功的 commit 快取（自動過濾 commits_cache.json 相關項目，並校準至 UTC+8）。"""
    if os.path.isfile(COMMITS_CACHE_FILE):
        try:
            with open(COMMITS_CACHE_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    commits = []
                    for c in data:
                        if isinstance(c, dict) and not _is_cache_commit(c):
                            commits.append(_with_fresh_relative_time(c))
                    return commits
        except Exception as exc:
            print(f">>> [Web] 讀取硬碟 commits 快取失敗: {redact_secrets(exc)}", file=sys.stderr)
    return []


def _save_disk_cached_commits(commits: list[dict[str, Any]]) -> None:
    """以原子寫入將成功的 commit 快取持久化至硬碟。"""
    if not commits:
        return
    target_path = os.path.abspath(COMMITS_CACHE_FILE)
    target_dir = os.path.dirname(target_path) or '.'
    tmp_path = None
    try:
        os.makedirs(target_dir, exist_ok=True)
        if os.path.isfile(target_path):
            try:
                with open(target_path, 'r', encoding='utf-8') as rf:
                    existing = json.load(rf)
                if (
                    isinstance(existing, list)
                    and [c.get('full_hash') for c in existing] == [c.get('full_hash') for c in commits]
                    and [c.get('relative_time') for c in existing] == [c.get('relative_time') for c in commits]
                ):
                    return
            except Exception:
                pass
        fd, tmp_path = tempfile.mkstemp(prefix='.commits_cache_', suffix='.tmp', dir=target_dir)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(commits, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, target_path)
        tmp_path = None
    except Exception as exc:
        print(f">>> [Web] 寫入硬碟 commits 快取失敗: {redact_secrets(exc)}", file=sys.stderr)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _select_fresher_commits(
    local_commits: list[dict[str, Any]],
    remote_commits: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """比較本機 Git 與遠端 GitHub 提交紀錄，回傳較新且具權威性的來源 (source, commits)。"""
    if not local_commits and not remote_commits:
        return '', []
    if not local_commits:
        return 'github', remote_commits
    if not remote_commits:
        return 'local', local_commits

    local_head = local_commits[0].get('full_hash')
    remote_head = remote_commits[0].get('full_hash')
    if local_head and local_head == remote_head:
        return 'github', remote_commits

    local_hashes = {c.get('full_hash') for c in local_commits if c.get('full_hash')}
    remote_hashes = {c.get('full_hash') for c in remote_commits if c.get('full_hash')}

    # 遠端包含本機最新提交、但本機尚未拉取遠端最新提交 -> 託管端 .git 已過時，以 GitHub 為準
    if local_head in remote_hashes and remote_head not in local_hashes:
        return 'github', remote_commits

    # 本機包含遠端最新提交、且本地另有尚未 push 的新提交 -> 開發機領先，保留本機紀錄
    if remote_head in local_hashes and local_head not in remote_hashes:
        return 'local', local_commits

    remote_dt = _parse_commit_iso_dt(str(remote_commits[0].get('iso_date') or ''))
    local_dt = _parse_commit_iso_dt(str(local_commits[0].get('iso_date') or ''))
    if remote_dt >= local_dt:
        return 'github', remote_commits
    return 'local', local_commits


def refresh_commits_cache(limit: int = 10, *, fetch_remote: bool = True) -> list[dict[str, Any]]:
    """同步本機 Git 與 GitHub REST API 的最新提交並寫入記憶體與 commits_cache.json。"""
    local_commits = _fetch_commits_from_local_git(limit)
    remote_commits: list[dict[str, Any]] = []
    remote_status = 'skipped'
    new_etag = ''

    if fetch_remote:
        with _commits_cache_lock:
            cached_remote = list(_commits_cache.get('remote_commits') or [])
            cached_limit = int(_commits_cache.get('limit') or 0)
            use_etag = str(_commits_cache.get('remote_etag') or '') if (cached_remote and cached_limit >= limit) else ''

        remote_status, new_etag, fetched_remote = _fetch_commits_from_github_api_with_etag(
            limit=limit,
            etag=use_etag,
        )
        if remote_status == 'ok':
            remote_commits = fetched_remote
        elif remote_status == 'not_modified':
            remote_commits = cached_remote

    # 若遠端連線失敗但磁碟快取比本機 .git 還新（例如託管端 .git 未拉取更新且 GitHub 暫時限流），
    # 不得讓過時的本機 .git 降級覆寫 commits_cache.json
    if remote_status not in ('ok', 'not_modified'):
        disk_commits = _load_disk_cached_commits()
        if disk_commits:
            if not local_commits:
                source, selected = 'disk', disk_commits
            else:
                src_cand, chosen = _select_fresher_commits(local_commits, disk_commits)
                source = 'disk' if src_cand == 'github' else src_cand
                selected = chosen
        else:
            source, selected = ('local', local_commits) if local_commits else ('', [])
    else:
        source, selected = _select_fresher_commits(local_commits, remote_commits)

    now = time.monotonic()

    if selected:
        fresh_list = [_with_fresh_relative_time(c) for c in selected[:limit]]
        with _commits_cache_lock:
            prev_cached = _commits_cache.get('commits') or []
            prev_head = prev_cached[0].get('full_hash') if prev_cached else None
            new_head = fresh_list[0].get('full_hash') if fresh_list else None
        if source != 'disk':
            _save_disk_cached_commits(fresh_list)
        if prev_head != new_head and new_head:
            print(
                f"🔄 [Web] 已同步最新更新紀錄 ({source}: #{str(new_head)[:7]} · 共 {len(fresh_list)} 筆)",
                flush=True,
            )
        with _commits_cache_lock:
            _commits_cache['commits'] = fresh_list
            _commits_cache['limit'] = max(limit, len(fresh_list))
            _commits_cache['timestamp'] = (
                now if source != 'disk' else (now - max(0.0, _COMMITS_CACHE_TTL - _COMMITS_ERROR_COOLDOWN))
            )
            _commits_cache['source'] = source
            if remote_status in ('ok', 'not_modified'):
                _commits_cache['remote_timestamp'] = now
                if remote_status == 'ok' and remote_commits:
                    _commits_cache['remote_commits'] = list(remote_commits)
                _commits_cache['remote_etag'] = new_etag
            elif fetch_remote:
                _commits_cache['remote_timestamp'] = now
        return [_with_fresh_relative_time(c) for c in fresh_list[:limit]]

    with _commits_cache_lock:
        if fetch_remote:
            _commits_cache['remote_timestamp'] = now
        _commits_cache['timestamp'] = now - max(0.0, _COMMITS_CACHE_TTL - _COMMITS_ERROR_COOLDOWN)
    return []


def _trigger_commits_bg_refresh(limit: int = 10) -> None:
    """以 Stale-While-Revalidate 模式在背景非同步向 GitHub 同步 commits，不阻塞頁面回應。"""
    with _commits_cache_lock:
        if _commits_cache.get('refreshing'):
            return
        _commits_cache['refreshing'] = True

    def _worker():
        try:
            refresh_commits_cache(limit=limit, fetch_remote=True)
        finally:
            with _commits_cache_lock:
                _commits_cache['refreshing'] = False

    threading.Thread(target=_worker, daemon=True).start()


def get_latest_commits(limit: int = 10) -> list[dict[str, Any]]:
    """讀取最新 commit 紀錄：即時比較本機 Git 與 GitHub API 並同步寫入 commits_cache.json。"""
    now = time.monotonic()
    with _commits_cache_lock:
        cached = list(_commits_cache.get('commits') or [])
        cache_age = now - float(_commits_cache.get('timestamp') or 0.0)
        cached_limit = int(_commits_cache.get('limit') or 0)
        remote_age = now - float(_commits_cache.get('remote_timestamp') or 0.0)
        cached_remote = list(_commits_cache.get('remote_commits') or [])

    if cached and cache_age < _COMMITS_CACHE_TTL and (cached_limit >= limit or len(cached) >= limit):
        return [_with_fresh_relative_time(c) for c in cached[:limit]]

    # 先快速檢查本機是否有 .git：
    # - 無 .git 的託管伺服器：同步向 GitHub API 同步（遇 304 僅 ~80ms、失敗自動退回 commits_cache.json）
    # - 有 .git 的環境：先比較已知較新結果並寫檔（不降級既有的更新磁碟快取），再於背景非同步向 GitHub 比對
    local_commits = _fetch_commits_from_local_git(limit)
    if not local_commits:
        return refresh_commits_cache(limit=limit, fetch_remote=True)

    fallback_ref = cached_remote if cached_remote else _load_disk_cached_commits()
    fast_source, fast_selected = _select_fresher_commits(local_commits, fallback_ref)
    if not cached_remote and fast_source == 'github':
        fast_source = 'disk'
    fast_list = [_with_fresh_relative_time(c) for c in fast_selected[:limit]]
    if fast_list:
        if fast_source != 'disk':
            _save_disk_cached_commits(fast_list)
        with _commits_cache_lock:
            _commits_cache['commits'] = fast_list
            _commits_cache['limit'] = max(limit, len(fast_list))
            _commits_cache['timestamp'] = now
            if fast_source:
                _commits_cache['source'] = fast_source
        if remote_age >= _COMMITS_CACHE_TTL:
            _trigger_commits_bg_refresh(limit=limit)
    return [_with_fresh_relative_time(c) for c in fast_list[:limit]]


def start_commits_sync_thread() -> Optional[threading.Thread]:
    """於 Web 伺服器啟動時啟動背景同步執行緒：開機立即同步並定期以 ETag 檢查更新。"""
    global _commits_sync_thread_started
    with _commits_cache_lock:
        if _commits_sync_thread_started:
            return None
        _commits_sync_thread_started = True

    def _sync_loop():
        try:
            refresh_commits_cache(limit=10, fetch_remote=True)
        except Exception as exc:
            print(f">>> [Web] 啟動同步 commits 快取失敗: {redact_secrets(exc)}", file=sys.stderr)
        while True:
            time.sleep(_COMMITS_BG_SYNC_INTERVAL)
            try:
                refresh_commits_cache(limit=10, fetch_remote=True)
            except Exception as exc:
                print(f">>> [Web] 定期同步 commits 快取失敗: {redact_secrets(exc)}", file=sys.stderr)

    t = threading.Thread(target=_sync_loop, daemon=True)
    t.start()
    return t


@app.before_request
def _ensure_commits_sync_started():
    """確保無論由 run() 或 WSGI 伺服器啟動，背景 commits 同步執行緒均已運行。"""
    if not app.testing and not os.environ.get('PYTEST_CURRENT_TEST'):
        start_commits_sync_thread()


@app.route('/commit')
@app.route('/commits')
def commits_page():
    commits = [c for c in get_latest_commits(10) if not _is_cache_commit(c)]
    return render_template('commit.html', commits=commits, github_commits_url=_github_commits_url())


@app.route('/logo.png')
def root_logo():
    return app.send_static_file('logo.png')

@app.route('/health')
def health_check():
    bot = app.config.get('BOT')
    if bot and bot.is_ready() and not bot.is_closed():
        return jsonify({
            "status": "online",
            "bot_user": str(bot.user),
            "latency_ms": round(bot.latency * 1000) if bot.latency else None,
            "guilds": len(bot.guilds)
        }), 200
    else:
        return jsonify({
            "status": "offline",
            "error": "Discord bot is disconnected or not ready"
        }), 503


@app.route('/api/bot-stats')
def bot_stats_api():
    bot = app.config.get('BOT')
    if bot is None:
        return jsonify({
            'status': 'unavailable',
            'message': 'Discord bot 尚未註冊到 Web 伺服器',
        })

    latency_value = getattr(bot, 'latency', None)
    if latency_value is None or not math.isfinite(latency_value):
        latency_ms = 0
    else:
        latency_ms = int(round(latency_value * 1000))

    total_servers = len(bot.guilds)
    # 修正: guild.member_count 在缺少 Server Members Intent 或快取尚未就緒時可能是 None，
    # 直接 sum() 會丟 TypeError 導致整支 API 回傳 500，前端因此全部顯示 "--"
    total_users = sum((guild.member_count or 0) for guild in bot.guilds)
    # 上線時間 = 這次 Discord 連線持續了多久（不是行程跑了多久）
    uptime_seconds, connected = get_bot_uptime()
    uptime_text = _format_uptime_seconds(uptime_seconds) if connected else '離線中'
    version = os.getenv('APP_VERSION') or getattr(bot, 'version', None) or discord.__version__

    return jsonify({
        'status': 'ok',
        'guilds': total_servers,
        'users': total_users,
        'latency_ms': latency_ms,
        'connected': connected,
        'uptime_seconds': uptime_seconds if connected else 0,
        'uptime_text': uptime_text,
        'version': version,
    })


@app.route('/api/uptime')
def uptime_api():
    return jsonify(_fetch_uptime_data())


def run():
    """以 production WSGI server（waitress）啟動網頁服務。

    修正（H1）：原本用 Flask 內建的 Werkzeug 開發伺服器直接對外服務，
    官方明確警告不適合生產環境（無 slowloris 防護、連線管理脆弱）。
    改用 waitress 後監聽行為不變：照樣綁 0.0.0.0 與 PORT（託管面板
    綁定 0.0.0.0:20198 的部署方式不受影響）。
    """
    start_commits_sync_thread()
    threading.Thread(target=_warm_uptime_cache, daemon=True).start()
    port = int(os.environ.get('PORT', 20198))
    try:
        web_threads = max(2, int(os.environ.get('WEB_THREADS', '4')))
    except ValueError:
        web_threads = 4
    print(
        f"[Web] 伺服器已啟動，請開啟瀏覽器造訪: http://127.0.0.1:{port} 或 http://localhost:{port} (threads={web_threads})",
        flush=True,
    )
    serve(app, host='0.0.0.0', port=port, threads=web_threads)


def start_web_server():
    """Start the Flask web server in a background thread for local bot use."""
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


if __name__ == '__main__':
    run()
