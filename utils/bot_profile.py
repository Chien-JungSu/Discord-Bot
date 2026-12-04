"""伺服器機器人檔案設定（Bot Profile）共用無狀態工具模組。

包含：
1. 12 種 Discord 原生 Nitro 名稱字體（Display Name Styles font_id 1–12）定義與雙向對照。
2. Hex / 整數色彩轉換與驗證（支援單色、漸層與 Discord 全息預設）。
3. 圖片 Magic Bytes 驗證、Base64 Data URI 解碼與防 SSRF 安全下載器。
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
import socket
import urllib.parse
from typing import Any, Optional

import requests

# ==============================================================================
# Discord 原生 Display Name Styles 字體定義與對照（font_id 1–12）
# ==============================================================================

_CJK_SANS_FALLBACK = "'Roboto', 'Noto Sans TC', 'PingFang TC', 'Microsoft JhengHei', sans-serif"

BOT_NAME_FONTS: tuple[dict[str, Any], ...] = (
    {
        'id': 'default',
        'discord_id': 11,
        'label': '預設字體（gg sans）',
        'css_family': _CJK_SANS_FALLBACK,
        'sample': 'Gg',
    },
    {
        'id': 'bangers',
        'discord_id': 1,
        'label': 'Bangers',
        'css_family': f"'Bangers', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'bio_rhyme',
        'discord_id': 2,
        'label': 'BioRhyme',
        'css_family': f"'BioRhyme', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'cherry_bomb',
        'discord_id': 3,
        'label': 'Sakura（Cherry Bomb）',
        'css_family': f"'Cherry Bomb One', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'chicle',
        'discord_id': 4,
        'label': 'Jellybean（Chicle）',
        'css_family': f"'Chicle', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'compagnon',
        'discord_id': 5,
        'label': 'Compagnon',
        'css_family': f"'Courier Prime', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'museo_moderno',
        'discord_id': 6,
        'label': 'Modern（MuseoModerno）',
        'css_family': f"'MuseoModerno', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'neo_castel',
        'discord_id': 7,
        'label': 'Medieval（Néo-Castel）',
        'css_family': f"'Grenze Gotisch', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'pixelify',
        'discord_id': 8,
        'label': '8Bit（Pixelify Sans）',
        'css_family': f"'Pixelify Sans', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'ribes',
        'discord_id': 9,
        'label': 'Ribes',
        'css_family': f"'Modak', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'sinistre',
        'discord_id': 10,
        'label': 'Vampyre（Sinistre）',
        'css_family': f"'Pirata One', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
    {
        'id': 'zilla_slab',
        'discord_id': 12,
        'label': 'Tempo（Zilla Slab）',
        'css_family': f"'Zilla Slab', {_CJK_SANS_FALLBACK}",
        'sample': 'Gg',
    },
)

VALID_BOT_NAME_FONTS: frozenset[str] = frozenset(str(f['id']) for f in BOT_NAME_FONTS)
DISCORD_FONT_ID_TO_KEY: dict[int, str] = {int(f['discord_id']): str(f['id']) for f in BOT_NAME_FONTS}
KEY_TO_DISCORD_FONT_ID: dict[str, int] = {str(f['id']): int(f['discord_id']) for f in BOT_NAME_FONTS}


def discord_font_id_to_key(discord_font_id: Any) -> str:
    """將 Discord `display_name_font_id` 整數轉換為內部字體鍵名。"""
    if isinstance(discord_font_id, bool) or discord_font_id is None:
        return 'default'
    try:
        num = int(discord_font_id)
    except (TypeError, ValueError):
        return 'default'
    if num in (0, 11):
        return 'default'
    return DISCORD_FONT_ID_TO_KEY.get(num, 'default')


def font_key_to_discord_id(font_id: Optional[str]) -> Optional[int]:
    """將內部字體鍵名轉換為 Discord API 需要的整數 `display_name_font_id`（預設回傳 None 以清除自訂字體）。"""
    norm = normalize_font_id(font_id)
    if norm == 'default':
        return None
    return KEY_TO_DISCORD_FONT_ID.get(norm)


def normalize_font_id(font_id: Any) -> str:
    """正規化字體識別碼，支援數字 font_id 與舊版設定無痛退回 default。"""
    if isinstance(font_id, int) and not isinstance(font_id, bool):
        return discord_font_id_to_key(font_id)
    candidate = str(font_id or '').strip().lower()
    if not candidate:
        return 'default'
    if candidate.isdigit():
        return discord_font_id_to_key(int(candidate))
    if candidate in VALID_BOT_NAME_FONTS:
        return candidate
    return 'default'


def apply_name_font(text: str, font_id: Optional[str]) -> str:
    """相容保留函式：Discord 原生 Nitro 字體不需改寫暱稱字元，直接回傳原字串。"""
    return str(text or '')


# ==============================================================================
# 顏色與 Discord 原生 Display Name Effects 色彩模式工具（effect_id 1–6）
# ==============================================================================

BOT_NAME_EFFECTS: tuple[dict[str, Any], ...] = (
    {'id': 'solid', 'discord_id': 1, 'label': '單一顏色', 'color_count': 1},
    {'id': 'gradient', 'discord_id': 2, 'label': '雙色漸層', 'color_count': 2},
    {'id': 'neon', 'discord_id': 3, 'label': '霓虹光暈', 'color_count': 1},
    {'id': 'toon', 'discord_id': 4, 'label': '卡通描邊', 'color_count': 1},
    {'id': 'pop', 'discord_id': 5, 'label': '立體陰影', 'color_count': 1},
    {'id': 'glow', 'discord_id': 6, 'label': '柔光發亮', 'color_count': 1},
)

VALID_COLOR_MODES: frozenset[str] = frozenset({'default', *(str(e['id']) for e in BOT_NAME_EFFECTS)})
DISCORD_EFFECT_ID_TO_MODE: dict[int, str] = {int(e['discord_id']): str(e['id']) for e in BOT_NAME_EFFECTS}
MODE_TO_DISCORD_EFFECT_ID: dict[str, int] = {str(e['id']): int(e['discord_id']) for e in BOT_NAME_EFFECTS}
HOLOGRAPHIC_COLORS: tuple[int, int, int] = (11127295, 16759788, 16761760)
_HEX_COLOR_RE = re.compile(r'^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')


def discord_effect_id_to_mode(effect_id: Any) -> str:
    """將 Discord `display_name_effect_id` 整數轉換為內部顏色模式鍵名。"""
    if isinstance(effect_id, bool) or effect_id is None:
        return 'default'
    try:
        num = int(effect_id)
    except (TypeError, ValueError):
        return 'default'
    if num <= 0:
        return 'default'
    return DISCORD_EFFECT_ID_TO_MODE.get(num, 'default')


def color_mode_to_discord_effect_id(mode: Optional[str]) -> Optional[int]:
    """將內部顏色模式轉換為 Discord API 需要的整數 `display_name_effect_id`（default 回傳 None）。"""
    norm = normalize_color_mode(mode)
    if norm == 'default':
        return None
    return MODE_TO_DISCORD_EFFECT_ID.get(norm)


def normalize_color_mode(mode: Any) -> str:
    """正規化名稱顏色效果模式，支援整數 effect_id 與舊版設定（如 holographic）無痛退回 default。"""
    if isinstance(mode, int) and not isinstance(mode, bool):
        return discord_effect_id_to_mode(mode)
    candidate = str(mode or '').strip().lower()
    if not candidate:
        return 'default'
    if candidate.isdigit():
        return discord_effect_id_to_mode(int(candidate))
    if candidate in VALID_COLOR_MODES:
        return candidate
    return 'default'


def validate_hex_color(raw: Optional[str]) -> Optional[str]:
    """驗證並正規化 Hex 色碼為 `#rrggbb`；空值回傳 None，格式不符則拋出 ValueError。"""
    text = str(raw or '').strip()
    if not text:
        return None
    if text.startswith('#'):
        text = text[1:]
    if not _HEX_COLOR_RE.fullmatch(text):
        raise ValueError('色碼格式無效，請使用 #RRGGBB 或 #RGB 格式')
    if len(text) == 3:
        text = ''.join(ch * 2 for ch in text)
    return f'#{text.lower()}'


def hex_to_int(hex_str: Optional[str], *, preserve_black: bool = False) -> int:
    """將 `#rrggbb` 轉換為 24 位元整數；preserve_black=True 時將 0 轉為 1 以避免 Discord 視為無色。"""
    normalized = validate_hex_color(hex_str)
    if not normalized:
        return 0
    val = int(normalized[1:], 16)
    if preserve_black and val == 0:
        return 1
    return val


def int_to_hex(val: Optional[int]) -> str:
    """將正整數色彩值轉換為 `#rrggbb` 字串，無色或無效值回傳空字串。"""
    try:
        num = int(val) if val is not None else 0
    except (TypeError, ValueError):
        return ''
    if num <= 0 or num > 0xFFFFFF:
        return ''
    return f'#{num:06x}'


# ==============================================================================
# 圖片驗證與防 SSRF 安全下載
# ==============================================================================

MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB 上限
_DATA_URI_RE = re.compile(r'^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$', re.DOTALL)
_BASE64_ALLOW_RE = re.compile(r'^[A-Za-z0-9+/=\s]+$')


def detect_image_mime(data: bytes) -> Optional[str]:
    """透過檔案標頭 Magic Bytes 判斷圖片是否為 Discord 支援的 PNG / JPEG / GIF / WEBP。"""
    if not data or len(data) < 12:
        return None
    if data.startswith(b'\x89\x50\x4e\x47\x0d\x0a\x1a\x0a'):
        return 'image/png'
    if data[:3] == b'\xff\xd8\xff' or data[6:10] in (b'JFIF', b'Exif'):
        return 'image/jpeg'
    if data.startswith((b'\x47\x49\x46\x38\x37\x61', b'\x47\x49\x46\x38\x39\x61')):
        return 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def decode_base64_image(data_uri: str, max_bytes: int = MAX_IMAGE_BYTES) -> bytes:
    """解碼並驗證 Base64 圖片資料，檢查大小限制與 Magic Bytes。"""
    raw_text = str(data_uri or '').strip()
    if not raw_text:
        raise ValueError('圖片資料不可為空')

    match = _DATA_URI_RE.match(raw_text)
    if match:
        mime_hint = match.group(1).lower()
        if mime_hint not in ('image/png', 'image/jpeg', 'image/jpg', 'image/gif', 'image/webp'):
            raise ValueError('僅支援 PNG、JPEG、GIF 或 WEBP 格式的圖片')
        b64_payload = match.group(2).strip()
    elif raw_text.startswith('data:'):
        raise ValueError('圖片資料格式無效，僅支援 PNG、JPEG、GIF 或 WEBP')
    else:
        b64_payload = raw_text

    if not _BASE64_ALLOW_RE.fullmatch(b64_payload):
        raise ValueError('圖片 Base64 編碼內容無效')

    compact_b64 = re.sub(r'\s+', '', b64_payload)
    # 估算解碼後最大位元組數，避免解碼過大字串
    if len(compact_b64) > ((max_bytes + 2) // 3) * 4 + 16:
        raise ValueError('圖片檔案大小不可超過 8 MB')

    try:
        raw_bytes = base64.b64decode(compact_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError('無法解析上傳的圖片編碼') from exc

    if not raw_bytes:
        raise ValueError('圖片內容為空')
    if len(raw_bytes) > max_bytes:
        raise ValueError('圖片檔案大小不可超過 8 MB')
    if detect_image_mime(raw_bytes) is None:
        raise ValueError('僅支援 PNG、JPEG、GIF 或 WEBP 圖片檔案')
    return raw_bytes


def is_public_ip(ip_str: str) -> bool:
    """檢查 IP 位址是否為公開可路由位址（阻斷內網、Loopback 與保留區段）。"""
    try:
        ip = ipaddress.ip_address(str(ip_str).strip())
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return bool(ip.is_global)


def validate_public_image_url(url: str) -> str:
    """驗證外部圖片網址為合法 http(s) 且所有解析 IP 皆為公開位址（防範 SSRF）。"""
    cleaned = str(url or '').strip()
    if not cleaned or any(ch in cleaned for ch in ('\r', '\n', '\x00')):
        raise ValueError('請輸入有效的圖片網址')

    try:
        parsed = urllib.parse.urlsplit(cleaned)
    except ValueError as exc:
        raise ValueError('圖片網址格式無效') from exc

    if parsed.scheme.lower() not in ('http', 'https'):
        raise ValueError('圖片網址僅支援 http:// 或 https://')
    if parsed.username or parsed.password:
        raise ValueError('圖片網址不可包含帳號或密碼憑證')

    hostname = (parsed.hostname or '').strip().lower()
    if not hostname or hostname in ('localhost', 'localhost.localdomain') or hostname.endswith('.local'):
        raise ValueError('圖片網址不可指向本機或內部網路主機')

    port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f'無法解析圖片網址主機名稱：{hostname}') from exc

    resolved_ips = {info[4][0] for info in addr_infos if info and len(info) >= 5 and info[4]}
    if not resolved_ips:
        raise ValueError('無法取得圖片網址的有效網路位址')

    for ip_str in resolved_ips:
        if not is_public_ip(ip_str):
            raise ValueError('圖片網址不可指向私有、迴環或保留 IP 位址')

    return cleaned


def fetch_safe_image_bytes(
    url: str,
    max_bytes: int = MAX_IMAGE_BYTES,
    timeout: int = 10,
    headers: Optional[dict] = None,
) -> bytes:
    """安全下載外部圖片並驗證大小與 Magic Bytes（阻斷 SSRF 與重新導向內網）。

    headers 可自訂請求標頭（例如圖片代理需模擬瀏覽器 User-Agent 與 Referer），未提供時使用預設 User-Agent。
    """
    current_url = validate_public_image_url(url)
    headers = dict(headers) if headers else {'User-Agent': 'JiRobot-Dashboard/1.0'}

    for _ in range(4):
        try:
            resp = requests.get(
                current_url,
                stream=True,
                allow_redirects=False,
                timeout=timeout,
                headers=headers,
            )
        except requests.RequestException as exc:
            raise ValueError(f'下載圖片失敗：{exc}') from exc

        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get('Location')
                if not location:
                    raise ValueError('圖片網址重新導向缺少目標位址')
                next_url = urllib.parse.urljoin(current_url, location)
                current_url = validate_public_image_url(next_url)
                continue

            if resp.status_code != 200:
                raise ValueError(f'下載圖片失敗（HTTP {resp.status_code}）')

            content_len = resp.headers.get('Content-Length')
            if content_len and content_len.isdigit() and int(content_len) > max_bytes:
                raise ValueError('圖片檔案大小不可超過 8 MB')

            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError('圖片檔案大小不可超過 8 MB')
                chunks.append(chunk)

            raw_bytes = b''.join(chunks)
            if detect_image_mime(raw_bytes) is None:
                raise ValueError('網址內容不是有效的 PNG、JPEG、GIF 或 WEBP 圖片')
            return raw_bytes
        finally:
            resp.close()

    raise ValueError('圖片網址重新導向次數過多')
