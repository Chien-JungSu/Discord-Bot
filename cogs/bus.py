import asyncio
import difflib
import os
import re
import sys
import time
import traceback
import unicodedata
from collections import OrderedDict
from typing import Any, Callable
from urllib.parse import quote

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from cogs.sanitize import redact_secrets
from cogs.tls import create_verified_ssl_context
from services.bus_fallback import (
    SIX_MUNICIPALITY_CODES,
    clear_bus_fallback_caches,
    fetch_fallback_bus_arrivals,
    fetch_fallback_bus_stops,
    get_official_bus_portal,
)

# 保留模組層級變數以維持向下相容；實際呼叫時會動態 fallback 至 os.getenv(...)
TDX_CLIENT_ID = os.getenv('TDX_CLIENT_ID')
TDX_CLIENT_SECRET = os.getenv('TDX_CLIENT_SECRET')
_INITIAL_TDX_CLIENT_ID = TDX_CLIENT_ID
_INITIAL_TDX_CLIENT_SECRET = TDX_CLIENT_SECRET

TDX_CITY_MAP = {
    "臺北": "Taipei", "台北": "Taipei", "臺北市": "Taipei", "台北市": "Taipei", "Taipei": "Taipei",
    "新北": "NewTaipei", "新北市": "NewTaipei", "New Taipei": "NewTaipei", "NewTaipei": "NewTaipei",
    "基隆": "Keelung", "基隆市": "Keelung", "Keelung": "Keelung",
    "桃園": "Taoyuan", "桃園市": "Taoyuan", "Taoyuan": "Taoyuan",
    "新竹": "Hsinchu", "新竹市": "Hsinchu", "Hsinchu": "Hsinchu",
    "新竹縣": "HsinchuCounty", "HsinchuCounty": "HsinchuCounty",
    "苗栗": "MiaoliCounty", "苗栗縣": "MiaoliCounty", "Miaoli": "MiaoliCounty", "MiaoliCounty": "MiaoliCounty",
    "臺中": "Taichung", "台中": "Taichung", "臺中市": "Taichung", "台中市": "Taichung", "Taichung": "Taichung",
    "彰化": "ChanghuaCounty", "彰化縣": "ChanghuaCounty", "Changhua": "ChanghuaCounty", "ChanghuaCounty": "ChanghuaCounty",
    "南投": "NantouCounty", "南投縣": "NantouCounty", "Nantou": "NantouCounty", "NantouCounty": "NantouCounty",
    "雲林": "YunlinCounty", "雲林縣": "YunlinCounty", "Yunlin": "YunlinCounty", "YunlinCounty": "YunlinCounty",
    "嘉義": "Chiayi", "嘉義市": "Chiayi", "Chiayi": "Chiayi",
    "嘉義縣": "ChiayiCounty", "ChiayiCounty": "ChiayiCounty",
    "臺南": "Tainan", "台南": "Tainan", "臺南市": "Tainan", "台南市": "Tainan", "Tainan": "Tainan",
    "高雄": "Kaohsiung", "高雄市": "Kaohsiung", "Kaohsiung": "Kaohsiung",
    "屏東": "PingtungCounty", "屏東縣": "PingtungCounty", "Pingtung": "PingtungCounty", "PingtungCounty": "PingtungCounty",
    "宜蘭": "YilanCounty", "宜蘭縣": "YilanCounty", "Yilan": "YilanCounty", "YilanCounty": "YilanCounty",
    "花蓮": "HualienCounty", "花蓮縣": "HualienCounty", "Hualien": "HualienCounty", "HualienCounty": "HualienCounty",
    "臺東": "TaitungCounty", "台東": "TaitungCounty", "臺東縣": "TaitungCounty", "台東縣": "TaitungCounty",
    "Taitung": "TaitungCounty", "TaitungCounty": "TaitungCounty",
    "澎湖": "PenghuCounty", "澎湖縣": "PenghuCounty", "Penghu": "PenghuCounty", "PenghuCounty": "PenghuCounty",
    "金門": "KinmenCounty", "金門縣": "KinmenCounty", "Kinmen": "KinmenCounty", "KinmenCounty": "KinmenCounty",
    "連江": "LienchiangCounty", "連江縣": "LienchiangCounty", "馬祖": "LienchiangCounty",
    "Lienchiang": "LienchiangCounty", "LienchiangCounty": "LienchiangCounty", "Matsu": "LienchiangCounty",
}

TDX_CITY_OPTIONS = [
    ("臺北市", "Taipei"), ("新北市", "NewTaipei"), ("基隆市", "Keelung"), ("桃園市", "Taoyuan"),
    ("新竹市", "Hsinchu"), ("新竹縣", "HsinchuCounty"), ("苗栗縣", "MiaoliCounty"), ("臺中市", "Taichung"),
    ("彰化縣", "ChanghuaCounty"), ("南投縣", "NantouCounty"), ("雲林縣", "YunlinCounty"), ("嘉義市", "Chiayi"),
    ("嘉義縣", "ChiayiCounty"), ("臺南市", "Tainan"), ("高雄市", "Kaohsiung"), ("屏東縣", "PingtungCounty"),
    ("宜蘭縣", "YilanCounty"), ("花蓮縣", "HualienCounty"), ("臺東縣", "TaitungCounty"), ("澎湖縣", "PenghuCounty"),
    ("金門縣", "KinmenCounty"), ("連江縣", "LienchiangCounty"),
]

BUS_STOP_STATUS = {0: "即將進站", 1: "尚未發車", 2: "交管不停靠", 3: "末班車已過", 4: "今日未營運"}
BUS_DIRECTION = {0: "去程", 1: "返程"}

# TDX OAuth2 Token、路線／站牌記憶體快取與硬錯誤熔斷設定
TDX_SOURCE_NAME = "交通部 TDX"
TDX_REQUEST_TIMEOUT_SECONDS = 5.0
TDX_CIRCUIT_COOLDOWN_SECONDS = 120.0
_TOKEN_SAFETY_BUFFER_SECONDS = 60.0
_DEFAULT_TOKEN_TTL_SECONDS = 3600.0
_METADATA_TTL_SECONDS = 600.0         # 10 分鐘新鮮快取，避免頻繁觸發 TDX 速率限制
_METADATA_STALE_TTL_SECONDS = 86400.0  # 24 小時過期容錯視窗（Stale-While-Error）
_METADATA_CACHE_MAX_ENTRIES = 128

_TOKEN_CACHE: dict[str, Any] = {
    "token": None,
    "expires_at": 0.0,
    "client_id": None,
}
_ROUTE_META_CACHE: "OrderedDict[tuple[str, str], tuple[float, float, list[dict[str, Any]]]]" = OrderedDict()
_STOPS_META_CACHE: "OrderedDict[tuple[str, str], tuple[float, float, list[dict[str, Any]]]]" = OrderedDict()
_TDX_CIRCUIT_STATE: dict[str, Any] = {
    "open_until": 0.0,
    "last_reason": "",
}

# 公車文字標點與分隔符正規表達式
_BUS_PUNCTUATION_RE = re.compile(r"[\s()\[\]{}（）【】「」『』<>《》\-_—–‧·・•,，、.。/／\\:：;；'\"`~～]+")
_BUS_TOKEN_SPLIT_RE = re.compile(r"[\s()\[\]{}（）【】「」『』<>《》\-_—–‧·・•,，、.。/／\\:：;；'\"`~～]+")
_HEADSIGN_SPLIT_RE = re.compile(r"\s*(?:->|→|－|—|–|~|～)\s*|\s+-\s+|(?<=[^\x00-\x7f])-(?=[^\x00-\x7f])")

_STRONG_DIRECTION_PREFIXES = ("方向往", "前往", "開往", "朝向", "往")
_WEAK_DIRECTION_PREFIXES = ("朝", "至", "到")
_DIRECTION_PREFIXES = _STRONG_DIRECTION_PREFIXES + _WEAK_DIRECTION_PREFIXES
_DIRECTION_SUFFIXES = ("的方向", "方向", "終點站", "終點", "總站")
_OUTBOUND_EXACT_TOKENS = frozenset({"0", "去程", "去", "順行", "往去程", "去程方向", "outbound"})
_INBOUND_EXACT_TOKENS = frozenset({"1", "返程", "回程", "返", "回", "逆行", "往返程", "往回程", "返程方向", "回程方向", "inbound"})


def clear_bus_caches() -> None:
    """清除所有 TDX Token、熔斷狀態、路線／站牌快取與地方備援快取（供測試或手動重整使用）。"""
    _TOKEN_CACHE["token"] = None
    _TOKEN_CACHE["expires_at"] = 0.0
    _TOKEN_CACHE["client_id"] = None
    _ROUTE_META_CACHE.clear()
    _STOPS_META_CACHE.clear()
    _TDX_CIRCUIT_STATE["open_until"] = 0.0
    _TDX_CIRCUIT_STATE["last_reason"] = ""
    clear_bus_fallback_caches()


def is_tdx_circuit_open() -> bool:
    """檢查 TDX 硬錯誤熔斷冷卻是否仍在生效中。"""
    return time.monotonic() < float(_TDX_CIRCUIT_STATE.get("open_until") or 0.0)


def _trip_tdx_circuit(reason: str) -> None:
    """因 TDX 連線／逾時／429／5xx／憑證異常啟動 2 分鐘熔斷冷卻。"""
    _TDX_CIRCUIT_STATE["open_until"] = time.monotonic() + TDX_CIRCUIT_COOLDOWN_SECONDS
    _TDX_CIRCUIT_STATE["last_reason"] = _sanitize_error_text(reason)


def _reset_tdx_circuit() -> None:
    """TDX 成功回應後立即重置熔斷狀態。"""
    _TDX_CIRCUIT_STATE["open_until"] = 0.0
    _TDX_CIRCUIT_STATE["last_reason"] = ""


def _get_tdx_credentials() -> tuple[str | None, str | None]:
    """動態取得 TDX OAuth2 憑證（支援模組變數覆寫與執行期環境變數即時讀取）。"""
    if TDX_CLIENT_ID != _INITIAL_TDX_CLIENT_ID:
        client_id = TDX_CLIENT_ID
    else:
        client_id = os.getenv("TDX_CLIENT_ID") or TDX_CLIENT_ID

    if TDX_CLIENT_SECRET != _INITIAL_TDX_CLIENT_SECRET:
        client_secret = TDX_CLIENT_SECRET
    else:
        client_secret = os.getenv("TDX_CLIENT_SECRET") or TDX_CLIENT_SECRET

    return client_id, client_secret


def _sanitize_error_text(text: Any) -> str:
    """對外部 API 錯誤訊息執行機密脫敏，並額外遮蔽目前載入的 TDX 憑證。"""
    cleaned = redact_secrets(text)
    client_id, client_secret = _get_tdx_credentials()
    if client_secret:
        cleaned = cleaned.replace(client_secret, "[REDACTED]")
    if client_id and len(client_id) >= 12:
        cleaned = cleaned.replace(client_id, "[REDACTED]")
    return cleaned


def normalize_bus_text(text: str) -> str:
    """正規化公車路線、方向與站牌文字：NFKC、小寫、台→臺、收斂空白。"""
    normalized = unicodedata.normalize("NFKC", str(text or "")).strip().lower().replace("台", "臺")
    return re.sub(r"\s+", " ", normalized)


def _strip_bus_punctuation(text: str) -> str:
    """移除正規化公車文字中的空白與常見括號／標點符號，方便跨全半形比對。"""
    return _BUS_PUNCTUATION_RE.sub("", normalize_bus_text(text))


_TDX_CITY_NORMALIZED_MAP: dict[str, str] = {}
for _city_key, _city_val in TDX_CITY_MAP.items():
    _TDX_CITY_NORMALIZED_MAP[normalize_bus_text(_city_key)] = _city_val
    _TDX_CITY_NORMALIZED_MAP[_strip_bus_punctuation(_city_key)] = _city_val


def resolve_tdx_city(city: str) -> str | None:
    """將使用者輸入的台灣縣市中文／英文名稱轉換為 TDX API 縣市代碼。"""
    if not city or not isinstance(city, str):
        return None
    normalized = city.strip()
    direct = TDX_CITY_MAP.get(normalized) or TDX_CITY_MAP.get(normalized.replace("台", "臺"))
    if direct:
        return direct
    norm_key = normalize_bus_text(normalized)
    return _TDX_CITY_NORMALIZED_MAP.get(norm_key) or _TDX_CITY_NORMALIZED_MAP.get(_strip_bus_punctuation(norm_key))


def _get_zh_name(name_obj: Any, default: str = "") -> str:
    """安全擷取 TDX 名稱物件中的繁體中文（或英文備援）字串。"""
    if isinstance(name_obj, dict):
        value = name_obj.get("Zh_tw") or name_obj.get("En") or ""
        text = str(value).strip()
        return text or default
    if isinstance(name_obj, str):
        text = name_obj.strip()
        return text or default
    return default


def _safe_int(value: Any, default: int | None = None) -> int | None:
    """安全將數值轉為整數（忽略 bool 與 None），無法轉換時回傳 default。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _format_base_direction(direction: Any) -> str:
    """將 TDX 方向代碼轉換為基本中文方向名稱。"""
    dir_int = _safe_int(direction, default=None)
    if dir_int in BUS_DIRECTION:
        return BUS_DIRECTION[dir_int]
    if dir_int == 2:
        return "循環"
    return "方向未知"


def _entry_matches_route_exact(entry: dict[str, Any], target_route: str, *, compact: bool = False) -> bool:
    """檢查單筆 TDX 路線／站牌／到站資料的 RouteName 或 SubRouteName 是否精準符合目標路線。"""
    norm_fn = _strip_bus_punctuation if compact else normalize_bus_text
    target = norm_fn(target_route)
    if not target:
        return False

    route_name = _get_zh_name(entry.get("RouteName"))
    if route_name and norm_fn(route_name) == target:
        return True

    sub_route_name = _get_zh_name(entry.get("SubRouteName"))
    if sub_route_name and norm_fn(sub_route_name) == target:
        return True

    sub_routes = entry.get("SubRoutes")
    if isinstance(sub_routes, list):
        for sr in sub_routes:
            if not isinstance(sr, dict):
                continue
            sr_name = _get_zh_name(sr.get("SubRouteName"))
            if sr_name and norm_fn(sr_name) == target:
                return True

    return False


def filter_exact_route_entries(entries: list[dict[str, Any]], route: str) -> list[dict[str, Any]]:
    """
    優先篩選 RouteName.Zh_tw 或 SubRouteName.Zh_tw 精準符合目標路線的 TDX 資料，
    解決 TDX 前綴匹配（例如查「131」卻混入「131副」、「1310」）的問題；
    若無精準符合項目，則退回全部原始資料。
    """
    if not entries or not route:
        return list(entries)

    valid_entries = [item for item in entries if isinstance(item, dict)]
    if not valid_entries:
        return []

    exact = [item for item in valid_entries if _entry_matches_route_exact(item, route, compact=False)]
    if exact:
        return exact

    compact_exact = [item for item in valid_entries if _entry_matches_route_exact(item, route, compact=True)]
    if compact_exact:
        return compact_exact

    return valid_entries


def _extract_matched_routes(entries: list[dict[str, Any]], fallback_route: str = "") -> list[str]:
    """從已篩選的 TDX 資料列舉去重後的路線名稱清單。"""
    matched: list[str] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = _get_zh_name(item.get("RouteName")) or _get_zh_name(item.get("SubRouteName"))
        if name and name not in seen:
            seen.add(name)
            matched.append(name)
    if not matched and fallback_route:
        matched.append(fallback_route.strip())
    return matched


def _extract_estimate_info(item: dict[str, Any]) -> tuple[int | None, int | None, int | None, str, str]:
    """
    解析 TDX 單筆到站預估資料，回傳：
    (status_code, estimate_seconds, estimate_minutes, status_text, plate)。

    支援：
    - StopStatus 為 0 或 None 且存在 EstimateTime 時，格式化為「進站中」或「約 N 分鐘」。
    - 若頂層 EstimateTime 為 None，自動檢查 Estimates 子清單取最近班次與車牌。
    """
    raw_status = item.get("StopStatus")
    status_code: int | None
    try:
        status_code = int(raw_status) if raw_status is not None else None
    except (TypeError, ValueError):
        status_code = None

    raw_estimate = item.get("EstimateTime")
    raw_plate = item.get("PlateNumb")

    # 頂層 EstimateTime 缺失時，嘗試由 Estimates 子陣列取最近將到站的班次
    if raw_estimate is None:
        estimates = item.get("Estimates")
        if isinstance(estimates, list):
            best_sec: int | None = None
            best_plate: Any = None
            for est in estimates:
                if not isinstance(est, dict):
                    continue
                est_val = est.get("EstimateTime")
                if est_val is None:
                    continue
                try:
                    sec_val = int(est_val)
                except (TypeError, ValueError):
                    continue
                if sec_val < 0:
                    continue
                if best_sec is None or sec_val < best_sec:
                    best_sec = sec_val
                    best_plate = est.get("PlateNumb")
            if best_sec is not None:
                raw_estimate = best_sec
                if (not raw_plate or str(raw_plate).strip() in ("", "-1")) and best_plate:
                    raw_plate = best_plate

    estimate_seconds: int | None = None
    if raw_estimate is not None:
        try:
            parsed_sec = int(raw_estimate)
            if parsed_sec >= 0:
                estimate_seconds = parsed_sec
        except (TypeError, ValueError):
            estimate_seconds = None

    plate_text = str(raw_plate).strip() if raw_plate is not None else ""
    plate = plate_text if plate_text and plate_text != "-1" else "未發車"

    if estimate_seconds is not None and status_code in (0, None):
        estimate_minutes = max(estimate_seconds // 60, 0)
        status_text = "進站中" if estimate_minutes == 0 else f"約 {estimate_minutes} 分鐘"
    else:
        estimate_seconds = None
        estimate_minutes = None
        status_text = BUS_STOP_STATUS.get(status_code, "狀態未知")

    return status_code, estimate_seconds, estimate_minutes, status_text, plate


def format_bus_arrival(item: dict, *, direction_label: str | None = None) -> str:
    """將單筆 TDX 到站預估資料格式化為 Discord 可讀訊息文字。"""
    stop_name = _get_zh_name(item.get("StopName"), default="未知站牌")
    direction = direction_label or _format_base_direction(item.get("Direction"))
    _status_code, _est_sec, _est_min, arrival, plate = _extract_estimate_info(item)

    if direction_label and "（" in direction_label:
        return f"**{stop_name}**｜{direction}\n{arrival}｜車牌：{plate}"
    return f"**{stop_name}**（{direction}）\n{arrival}｜車牌：{plate}"


def _extract_headsign_destination(headsign: str) -> str:
    """從 TDX SubRoute.Headsign 擷取目的地端名稱（避免誤將起點端當作方向目的地）。"""
    text = str(headsign or "").strip()
    if not text:
        return ""
    parts = [p.strip() for p in _HEADSIGN_SPLIT_RE.split(text) if p and p.strip()]
    candidate = parts[-1] if len(parts) >= 2 else text
    for prefix in ("前往", "開往", "往"):
        if candidate.startswith(prefix) and len(candidate) > len(prefix):
            candidate = candidate[len(prefix):].strip()
            break
    return candidate


def _strip_direction_base(direction_text: str) -> tuple[str, bool]:
    """
    移除方向字串外層的去程／返程提示、至多一個明確方向前綴（往／前往／開往／朝向）
    與方向後綴，避免誤削以「朝／至／到」開頭的台灣真實站名（如朝陽科技大學、朝馬、至善）。
    回傳 (清理後文字, 是否已去除明確前綴)。
    """
    text = normalize_bus_text(direction_text)
    if not text:
        return "", False

    # 若混有「去程／返程／回程」前綴加目的地（例如「去程（往北屯行政大樓）」），先移除前導方向字樣
    for dir_word in ("去程", "返程", "回程"):
        if text.startswith(dir_word) and len(text) > len(dir_word):
            rest = text[len(dir_word):].strip(" ()[]（）【】、，,｜|：:-")
            if rest:
                text = rest
                break

    # 至多移除一個明確方向前綴，絕不連續剝離第二個前綴（例如「往朝陽科大」只去「往」，不去「朝」）
    stripped_strong = False
    for prefix in _STRONG_DIRECTION_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix):
            text = text[len(prefix):].strip()
            stripped_strong = True
            break

    # 至多移除一個方向後綴
    for suffix in _DIRECTION_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[:-len(suffix)].strip()
            break

    text = text.strip(" ()[]（）【】、，,")
    return text, stripped_strong


def _clean_direction_keyword(direction_text: str) -> tuple[str, str]:
    """
    清理方向關鍵字中的明確前綴（往／開往／前往／朝向）與後綴（方向／終點），
    不剝離具歧義的單字前綴（朝／至／到），回傳 (保留「站」字版本, 去除尾端「站」字版本)。
    """
    text, _ = _strip_direction_base(direction_text)
    if not text:
        return "", ""

    no_station = text
    if no_station.endswith("站") and len(no_station) > 2:
        no_station = no_station[:-1].strip()
    return text, no_station


def _extract_direction_keywords(direction_text: str) -> list[str]:
    """
    產出方向比對候選關鍵字清單（依優先級排序）：
    1. 保留未剝離單字前綴的完整關鍵字（保護「朝陽科大」「朝馬」「至善」等真實站名）。
    2. 僅在未曾移除明確前綴（往／前往／開往／朝向）時，額外附上移除單字前綴（朝／至／到）之備援候選
       （且剩餘長度至少 2 字元，支援「朝北屯行政大樓」「至北屯行政大樓」等寫法）。
    """
    text, stripped_strong = _strip_direction_base(direction_text)
    if not text:
        return []

    candidates: list[str] = []

    def _push(val: str) -> None:
        cleaned = val.strip()
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)
        if cleaned.endswith("站") and len(cleaned) > 2:
            no_st = cleaned[:-1].strip()
            if no_st and no_st not in candidates:
                candidates.append(no_st)

    _push(text)

    if not stripped_strong:
        for weak_prefix in _WEAK_DIRECTION_PREFIXES:
            if text.startswith(weak_prefix):
                rest = text[len(weak_prefix):].strip()
                if len(rest) >= 2:
                    _push(rest)
                break

    return candidates


def _is_ordered_subsequence(shorter: str, longer: str) -> bool:
    """檢查 shorter 的所有字元是否依序出現於 longer 中（用於容忍如「北屯行政大樓」vs「北屯區行政大樓」）。"""
    if not shorter or not longer or len(shorter) > len(longer):
        return False
    it = iter(longer)
    return all(ch in it for ch in shorter)


def _score_destination_match(keyword: str, target: str) -> int:
    """
    計算使用者輸入的方向目的地關鍵字與路線目的地字串的匹配等級（分數越高越精準）：
    - 4：正規化或去標點完全相符
    - 3：正規化或去標點子字串相符（至少 2 字元）
    - 2：全詞元符合，或高比例依序子序列相符（例如「北屯行政大樓」對「北屯區行政大樓」）
    - 0：不符合
    """
    norm_kw = normalize_bus_text(keyword)
    norm_target = normalize_bus_text(target)
    if not norm_kw or not norm_target:
        return 0

    compact_kw = _strip_bus_punctuation(norm_kw)
    compact_target = _strip_bus_punctuation(norm_target)
    if not compact_kw or not compact_target:
        return 0

    if norm_kw == norm_target or compact_kw == compact_target:
        return 4

    min_len = min(len(compact_kw), len(compact_target))
    if min_len >= 2 and (
        norm_kw in norm_target
        or norm_target in norm_kw
        or compact_kw in compact_target
        or compact_target in compact_kw
    ):
        return 3

    tokens = [t for t in _BUS_TOKEN_SPLIT_RE.split(norm_kw) if t]
    if len(tokens) >= 2 and all(t in norm_target or _strip_bus_punctuation(t) in compact_target for t in tokens):
        return 2

    shorter, longer = (compact_kw, compact_target) if len(compact_kw) <= len(compact_target) else (compact_target, compact_kw)
    if len(shorter) >= 3 and (len(shorter) / len(longer)) >= 0.55 and _is_ordered_subsequence(shorter, longer):
        return 2

    return 0


def _match_stop_items(
    items: list[Any],
    stop_name: str,
    name_getter: Callable[[Any], str],
) -> list[Any]:
    """
    以四層優先級比對站牌名稱：
    (a) 正規化完全相符
    (b) 正規化子字串相符
    (c) 去標點／空白子字串相符
    (d) 多詞元（依空白／括號／標點切分）全部包含比對
    若四層皆無結果且查詢字尾為「站」（長度 > 2），自動去除尾端「站」字再試一次。
    """
    raw_query = str(stop_name or "").strip()
    if not raw_query:
        return list(items)

    def _run_tiers(query_text: str) -> list[Any]:
        norm_q = normalize_bus_text(query_text)
        compact_q = _strip_bus_punctuation(query_text)
        tokens = [t for t in _BUS_TOKEN_SPLIT_RE.split(norm_q) if t]
        compact_tokens = [_strip_bus_punctuation(t) for t in tokens if _strip_bus_punctuation(t)]

        tier_a: list[Any] = []
        tier_b: list[Any] = []
        tier_c: list[Any] = []
        tier_d: list[Any] = []

        for item in items:
            sname = name_getter(item)
            if not sname:
                continue
            norm_s = normalize_bus_text(sname)
            compact_s = _strip_bus_punctuation(sname)

            if norm_q and norm_s == norm_q:
                tier_a.append(item)
            elif norm_q and norm_q in norm_s:
                tier_b.append(item)
            elif compact_q and compact_q in compact_s:
                tier_c.append(item)
            elif compact_tokens and all(tok in norm_s or tok in compact_s for tok in compact_tokens):
                tier_d.append(item)

        if tier_a:
            return tier_a
        if tier_b:
            return tier_b
        if tier_c:
            return tier_c
        if tier_d:
            return tier_d
        return []

    matched = _run_tiers(raw_query)
    if matched:
        return matched

    norm_raw = normalize_bus_text(raw_query)
    if norm_raw.endswith("站") and len(norm_raw) > 2:
        return _run_tiers(norm_raw[:-1])
    return []


def _build_stop_suggestions(query: str, candidate_names: list[str], *, limit: int = 8) -> list[str]:
    """結合詞元／字元重疊度與 difflib 相似度，產出最多 limit 個最接近的候選站牌名稱。"""
    unique_candidates: list[str] = []
    seen_names: set[str] = set()
    for name in candidate_names:
        cleaned = str(name or "").strip()
        if cleaned and cleaned not in seen_names:
            seen_names.add(cleaned)
            unique_candidates.append(cleaned)

    if not unique_candidates:
        return []

    norm_q = normalize_bus_text(query)
    compact_q = _strip_bus_punctuation(query)
    if not compact_q:
        return unique_candidates[:limit]

    q_tokens = [t for t in _BUS_TOKEN_SPLIT_RE.split(norm_q) if t]
    q_bigrams = {compact_q[i:i + 2] for i in range(len(compact_q) - 1)} if len(compact_q) >= 2 else set(compact_q)
    q_chars = set(compact_q)

    # 先以 difflib 取得相近名稱清單作為加權依據
    norm_to_orig: dict[str, list[str]] = {}
    compact_to_orig: dict[str, list[str]] = {}
    for orig in unique_candidates:
        norm_to_orig.setdefault(normalize_bus_text(orig), []).append(orig)
        compact_to_orig.setdefault(_strip_bus_punctuation(orig), []).append(orig)

    close_norm = set(difflib.get_close_matches(norm_q, list(norm_to_orig.keys()), n=limit * 2, cutoff=0.3))
    close_compact = set(difflib.get_close_matches(compact_q, list(compact_to_orig.keys()), n=limit * 2, cutoff=0.3))

    scored: list[tuple[float, int, str]] = []
    for idx, orig in enumerate(unique_candidates):
        norm_c = normalize_bus_text(orig)
        compact_c = _strip_bus_punctuation(orig)
        if not compact_c:
            continue

        score = 0.0
        # 詞元重疊
        if q_tokens:
            token_hits = sum(1 for tok in q_tokens if tok in norm_c or _strip_bus_punctuation(tok) in compact_c)
            score += (token_hits / len(q_tokens)) * 3.0

        # 雙字組（bigram）重疊，對中文站名特別有效
        c_bigrams = {compact_c[i:i + 2] for i in range(len(compact_c) - 1)} if len(compact_c) >= 2 else set(compact_c)
        if q_bigrams and c_bigrams:
            bigram_overlap = len(q_bigrams & c_bigrams) / max(len(q_bigrams), 1)
            score += bigram_overlap * 2.5

        # 字元重疊
        c_chars = set(compact_c)
        if q_chars:
            char_overlap = len(q_chars & c_chars) / len(q_chars)
            score += char_overlap * 1.5

        # difflib 序列相似度
        seq_ratio = max(
            difflib.SequenceMatcher(None, norm_q, norm_c).ratio(),
            difflib.SequenceMatcher(None, compact_q, compact_c).ratio(),
        )
        score += seq_ratio * 2.0

        if norm_c in close_norm or compact_c in close_compact:
            score += 1.0

        if score >= 1.2:
            scored.append((score, -idx, orig))

    scored.sort(reverse=True)
    return [orig for _, _, orig in scored[:limit]]


def _build_direction_metadata(
    route_entries: list[dict[str, Any]],
    stop_entries: list[dict[str, Any]],
    eta_entries: list[dict[str, Any]] | None = None,
) -> tuple[dict[int, dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    """
    綜合 TDX Route、StopOfRoute 與 ETA 資料建構各方向（0／1 等）的中繼資訊與站序清單。

    回傳：
    - directions_meta: {direction_int: {direction, label, destination, headsign, aliases}}
    - stops_by_direction: {direction_int: [ordered_stop_dict, ...]}
    """
    meta_by_dir: dict[int, dict[str, Any]] = {}

    def _ensure_dir(d: int) -> dict[str, Any]:
        if d not in meta_by_dir:
            meta_by_dir[d] = {
                "direction": d,
                "destination": "",
                "headsign": "",
                "terminal_stop": "",
                "aliases": [],
            }
        return meta_by_dir[d]

    def _add_alias(info: dict[str, Any], value: str) -> None:
        cleaned = str(value or "").strip()
        if cleaned and cleaned not in info["aliases"]:
            info["aliases"].append(cleaned)

    # 1. 由 Route API 擷取 DepartureStopNameZh／DestinationStopNameZh 與 SubRoutes[].Headsign
    for entry in route_entries or []:
        if not isinstance(entry, dict):
            continue
        dep = str(entry.get("DepartureStopNameZh") or "").strip()
        dest = str(entry.get("DestinationStopNameZh") or "").strip()

        if dest or dep:
            info0 = _ensure_dir(0)
            if dest:
                if not info0["destination"]:
                    info0["destination"] = dest
                _add_alias(info0, dest)
            if dep and dep != dest:
                info1 = _ensure_dir(1)
                if not info1["destination"]:
                    info1["destination"] = dep
                _add_alias(info1, dep)

        sub_routes = entry.get("SubRoutes")
        if isinstance(sub_routes, list):
            for sr in sub_routes:
                if not isinstance(sr, dict):
                    continue
                d_val = sr.get("Direction")
                if d_val is None:
                    continue
                try:
                    d_int = int(d_val)
                except (TypeError, ValueError):
                    continue
                info = _ensure_dir(d_int)
                headsign = str(sr.get("Headsign") or "").strip()
                if headsign:
                    if not info["headsign"]:
                        info["headsign"] = headsign
                    hs_dest = _extract_headsign_destination(headsign)
                    if hs_dest:
                        if not info["destination"]:
                            info["destination"] = hs_dest
                        _add_alias(info, hs_dest)

    # 2. 由 StopOfRoute 擷取各方向完整站序，並推導終點站（優先取最長主線站序之末站）
    stops_by_direction: dict[int, list[dict[str, Any]]] = {}
    longest_run_by_dir: dict[int, list[dict[str, Any]]] = {}
    seen_stop_keys_by_dir: dict[int, set[tuple[int, str]]] = {}

    for route_info in stop_entries or []:
        if not isinstance(route_info, dict):
            continue
        d_val = route_info.get("Direction")
        if d_val is None:
            continue
        try:
            d_int = int(d_val)
        except (TypeError, ValueError):
            continue

        _ensure_dir(d_int)
        route_name = _get_zh_name(route_info.get("RouteName"))
        sub_route_name = _get_zh_name(route_info.get("SubRouteName")) or route_name

        raw_stops = route_info.get("Stops")
        if not isinstance(raw_stops, list):
            continue

        run_stops: list[dict[str, Any]] = []
        for stop_info in raw_stops:
            if not isinstance(stop_info, dict):
                continue
            stop_name = _get_zh_name(stop_info.get("StopName"), default="未知站牌")
            raw_seq = stop_info.get("StopSequence", 0)
            try:
                sequence = int(raw_seq)
            except (TypeError, ValueError):
                sequence = 0
            stop_uid = str(stop_info.get("StopUID") or f"{d_int}-{sequence}-{stop_name}")
            stop_record = {
                "name": stop_name,
                "direction": d_int,
                "direction_name": _format_base_direction(d_int),
                "sequence": sequence,
                "uid": stop_uid,
                "route_name": route_name,
                "sub_route_name": sub_route_name,
            }
            run_stops.append(stop_record)

            seen_keys = seen_stop_keys_by_dir.setdefault(d_int, set())
            dedup_key = (sequence, stop_uid)
            if dedup_key not in seen_keys:
                seen_keys.add(dedup_key)
                stops_by_direction.setdefault(d_int, []).append(stop_record)

        run_stops.sort(key=lambda s: (s["sequence"], s["name"]))
        if run_stops and len(run_stops) > len(longest_run_by_dir.get(d_int, [])):
            longest_run_by_dir[d_int] = run_stops

    for d_int, stop_list in stops_by_direction.items():
        stop_list.sort(key=lambda s: (s["sequence"], s["name"]))
        longest_run = longest_run_by_dir.get(d_int) or stop_list
        if longest_run:
            terminal = longest_run[-1]["name"]
            info = _ensure_dir(d_int)
            info["terminal_stop"] = terminal
            if not info["destination"]:
                info["destination"] = terminal
            _add_alias(info, terminal)

    # 3. 補齊僅出現於 ETA 資料中的方向
    for eta in eta_entries or []:
        if not isinstance(eta, dict):
            continue
        d_val = eta.get("Direction")
        if d_val is None:
            continue
        try:
            d_int = int(d_val)
        except (TypeError, ValueError):
            continue
        _ensure_dir(d_int)

    # 4. 組合最終顯示 label 與標準欄位
    directions_meta: dict[int, dict[str, Any]] = {}
    for d_int in sorted(meta_by_dir.keys()):
        raw = meta_by_dir[d_int]
        base_dir = _format_base_direction(d_int)
        destination = raw["destination"]
        label = f"{base_dir}（往{destination}）" if destination else base_dir
        directions_meta[d_int] = {
            "direction": d_int,
            "label": label,
            "destination": destination,
            "headsign": raw["headsign"],
            "aliases": raw["aliases"],
        }

    return directions_meta, stops_by_direction


def _serialize_directions(directions_meta: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """將內部方向中繼資料轉換為對外公開的 directions 清單結構。"""
    return [
        {
            "direction": info["direction"],
            "label": info["label"],
            "destination": info["destination"],
            "headsign": info["headsign"],
        }
        for _d, info in sorted(directions_meta.items(), key=lambda pair: pair[0])
    ]


def _resolve_direction_filter(
    direction: str | int | None,
    directions_meta: dict[int, dict[str, Any]],
    stops_by_direction: dict[int, list[dict[str, Any]]],
    *,
    stop_name: str | None = None,
) -> tuple[int | None, str | None]:
    """
    將使用者指定的方向參數（0/1/去程/返程/往XX方向/沿途目標站）解析為確定的 TDX Direction 代碼。

    回傳 (applied_direction, direction_note)：
    - 若未提供 direction：回傳 (None, None)。
    - 若能唯一辨識方向：回傳 (direction_int, None)。
    - 若無法唯一辨識方向：回傳 (None, 說明文字)，不回傳空結果而是保留所有方向供參考。
    """
    if direction is None or isinstance(direction, bool):
        return None, None

    if isinstance(direction, int):
        if direction in (0, 1) or direction in directions_meta:
            return direction, None
        return None, f"無法辨識行駛方向代碼「{direction}」，已列出所有方向供參考。"

    raw_dir = str(direction).strip()
    if not raw_dir:
        return None, None

    norm_dir = normalize_bus_text(raw_dir)
    if norm_dir in _OUTBOUND_EXACT_TOKENS:
        return 0, None
    if norm_dir in _INBOUND_EXACT_TOKENS:
        return 1, None

    # 記錄前綴方向提示（例如「去程（往XX）」），僅作為目的地無法匹配時的備援
    prefix_hint: int | None = None
    if norm_dir.startswith("去程"):
        prefix_hint = 0
    elif norm_dir.startswith(("返程", "回程")):
        prefix_hint = 1

    keywords = _extract_direction_keywords(raw_dir)

    # 1. 以各方向的目的地／終點站／Headsign 目的地端計分比對
    if keywords and directions_meta:
        best_score = 0
        best_dirs: list[int] = []
        for d_int, info in directions_meta.items():
            targets = list(info.get("aliases") or [])
            if info.get("destination") and info["destination"] not in targets:
                targets.insert(0, info["destination"])
            dir_score = 0
            for kw in keywords:
                for target in targets:
                    score = _score_destination_match(kw, target)
                    if score > dir_score:
                        dir_score = score
            if dir_score > best_score:
                best_score = dir_score
                best_dirs = [d_int]
            elif dir_score > 0 and dir_score == best_score:
                best_dirs.append(d_int)

        if best_score > 0 and len(best_dirs) == 1:
            return best_dirs[0], None

    # 2. 中途站推斷：若目的地關鍵字非終點站，且有指定 stop_name，比對 StopOfRoute 站序
    #    僅當某方向中「目的地站序 > 查詢站序」且其他方向不符合時，採用該方向
    if keywords and stop_name and stops_by_direction:
        qualifying_dirs: list[int] = []
        for d_int, dir_stops in stops_by_direction.items():
            if not dir_stops:
                continue
            target_stops = _match_stop_items(dir_stops, stop_name, lambda s: s["name"])
            if not target_stops:
                continue
            target_seqs = [s["sequence"] for s in target_stops]

            dest_stops: list[dict[str, Any]] = []
            for kw in keywords:
                dest_stops = _match_stop_items(dir_stops, kw, lambda s: s["name"])
                if dest_stops:
                    break
            if not dest_stops:
                continue
            dest_seqs = [s["sequence"] for s in dest_stops]

            if any(d_seq > t_seq for t_seq in target_seqs for d_seq in dest_seqs):
                qualifying_dirs.append(d_int)

        if len(qualifying_dirs) == 1:
            return qualifying_dirs[0], None

    # 3. 若原字串帶有明確「去程／返程」前綴，退回採用該提示
    if prefix_hint is not None:
        return prefix_hint, None

    return None, f"無法從「{raw_dir}」唯一辨識行駛方向，已列出所有方向供參考。"


async def fetch_tdx_token() -> str:
    """向 TDX 取得 OAuth2 Access Token，並於記憶體依 expires_in 快取（預留 60 秒安全緩衝）。"""
    client_id, client_secret = _get_tdx_credentials()
    if not client_id or not client_secret:
        raise RuntimeError("伺服器端尚未設定 TDX_CLIENT_ID / TDX_CLIENT_SECRET，請聯絡管理員。")

    now = time.monotonic()
    if (
        _TOKEN_CACHE["token"]
        and _TOKEN_CACHE["client_id"] == client_id
        and now < _TOKEN_CACHE["expires_at"]
    ):
        return str(_TOKEN_CACHE["token"])

    token_url = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
    payload = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }
    ssl_context = create_verified_ssl_context()

    async with aiohttp.ClientSession() as session:
        async with session.post(token_url, data=payload, timeout=TDX_REQUEST_TIMEOUT_SECONDS, ssl=ssl_context) as resp:
            if resp.status != 200:
                # 先檢查 status 再解析 JSON，避免非 JSON 錯誤回應造成解碼錯誤，並先做機密脫敏。
                raise RuntimeError(f"TDX token API 回應 {resp.status}: {_sanitize_error_text(await resp.text())}")
            data = await resp.json()
            access_token = data.get("access_token")
            if not access_token:
                raise RuntimeError("TDX token API 回傳資料缺少 access_token。")

            try:
                expires_in = float(data.get("expires_in", _DEFAULT_TOKEN_TTL_SECONDS))
            except (TypeError, ValueError):
                expires_in = _DEFAULT_TOKEN_TTL_SECONDS
            ttl = max(expires_in - _TOKEN_SAFETY_BUFFER_SECONDS, 0.0)

            _TOKEN_CACHE["token"] = str(access_token)
            _TOKEN_CACHE["expires_at"] = time.monotonic() + ttl
            _TOKEN_CACHE["client_id"] = client_id
            return str(access_token)


async def fetch_bus_estimates(city_code: str, route: str):
    """查詢 TDX 縣市公車即時預估到站資料（EstimatedTimeOfArrival）。"""
    token = await fetch_tdx_token()
    encoded_route = quote(route.strip(), safe="")
    url = f"https://tdx.transportdata.tw/api/basic/v2/Bus/EstimatedTimeOfArrival/City/{city_code}/{encoded_route}"
    headers = {"Authorization": f"Bearer {token}"}
    params = {"$format": "JSON"}
    ssl_context = create_verified_ssl_context()

    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers, params=params, timeout=TDX_REQUEST_TIMEOUT_SECONDS, ssl=ssl_context) as resp:
            if resp.status != 200:
                return resp.status, await resp.text()
            return resp.status, await resp.json()


async def fetch_bus_stops(city_code: str, route: str):
    """查詢 TDX 縣市公車路線站序資料（StopOfRoute）。"""
    token = await fetch_tdx_token()
    encoded_route = quote(route.strip(), safe="")
    url = f"https://tdx.transportdata.tw/api/basic/v2/Bus/StopOfRoute/City/{city_code}/{encoded_route}"
    headers = {"Authorization": f"Bearer {token}"}
    params = {"$format": "JSON"}
    ssl_context = create_verified_ssl_context()

    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers, params=params, timeout=TDX_REQUEST_TIMEOUT_SECONDS, ssl=ssl_context) as resp:
            if resp.status != 200:
                return resp.status, await resp.text()
            return resp.status, await resp.json()


async def fetch_bus_routes(city_code: str, route: str):
    """查詢 TDX 縣市公車路線中繼資料（Route，含起迄站與副線 Headsign）。"""
    token = await fetch_tdx_token()
    encoded_route = quote(route.strip(), safe="")
    url = f"https://tdx.transportdata.tw/api/basic/v2/Bus/Route/City/{city_code}/{encoded_route}"
    headers = {"Authorization": f"Bearer {token}"}
    params = {"$format": "JSON"}
    ssl_context = create_verified_ssl_context()

    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers, params=params, timeout=TDX_REQUEST_TIMEOUT_SECONDS, ssl=ssl_context) as resp:
            if resp.status != 200:
                return resp.status, await resp.text()
            return resp.status, await resp.json()


def _set_bounded_meta_cache(
    cache: "OrderedDict[tuple[str, str], tuple[float, float, list[dict[str, Any]]]]",
    city_code: str,
    route: str,
    data: list[dict[str, Any]],
) -> None:
    """寫入有界路線／站牌中繼快取（含新鮮 TTL 與 24 小時 Stale 容錯視窗，上限 128 筆）。"""
    cache_key = (city_code, normalize_bus_text(route))
    now = time.monotonic()
    cache[cache_key] = (
        now + _METADATA_TTL_SECONDS,
        now + _METADATA_STALE_TTL_SECONDS,
        data,
    )
    cache.move_to_end(cache_key)
    while len(cache) > _METADATA_CACHE_MAX_ENTRIES:
        cache.popitem(last=False)


def _get_stale_meta_cache(
    cache: "OrderedDict[tuple[str, str], tuple[float, float, list[dict[str, Any]]]]",
    city_code: str,
    route: str,
) -> list[dict[str, Any]] | None:
    """讀取未超過 24 小時容錯視窗的舊快取資料（Stale-While-Error）。"""
    cache_key = (city_code, normalize_bus_text(route))
    cached = cache.get(cache_key)
    if cached and time.monotonic() < cached[1]:
        cache.move_to_end(cache_key)
        return cached[2]
    return None


async def _get_cached_bus_routes(city_code: str, route: str) -> tuple[int, Any]:
    """帶 10 分鐘記憶體 TTL 與有界淘汰的路線中繼資料查詢。"""
    cache_key = (city_code, normalize_bus_text(route))
    now = time.monotonic()
    cached = _ROUTE_META_CACHE.get(cache_key)
    if cached and now < cached[0]:
        _ROUTE_META_CACHE.move_to_end(cache_key)
        return 200, cached[2]

    status, data = await fetch_bus_routes(city_code, route)
    if status == 200 and isinstance(data, list):
        _set_bounded_meta_cache(_ROUTE_META_CACHE, city_code, route, data)
    return status, data


async def _get_cached_bus_stops(city_code: str, route: str) -> tuple[int, Any]:
    """帶 10 分鐘記憶體 TTL 與有界淘汰的路線站序資料查詢。"""
    cache_key = (city_code, normalize_bus_text(route))
    now = time.monotonic()
    cached = _STOPS_META_CACHE.get(cache_key)
    if cached and now < cached[0]:
        _STOPS_META_CACHE.move_to_end(cache_key)
        return 200, cached[2]

    status, data = await fetch_bus_stops(city_code, route)
    if status == 200 and isinstance(data, list):
        _set_bounded_meta_cache(_STOPS_META_CACHE, city_code, route, data)
    return status, data


async def _safe_fetch_metadata(
    fetcher: Callable[[str, str], Any],
    city_code: str,
    route: str,
) -> list[dict[str, Any]]:
    """安全取得輔助中繼資料（Route 或 StopOfRoute）；若發生非 200 或例外則靜默降級回傳空清單。"""
    try:
        status, data = await fetcher(city_code, route)
        if status == 200 and isinstance(data, list):
            return data
    except Exception:
        pass
    return []


async def _fetch_route_and_stop_metadata(
    city_code: str,
    route: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """同時取得路線與站序中繼資料；於正式事件迴圈內併行請求，於無迴圈離線測試環境自動循序執行。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        raw_routes = await _safe_fetch_metadata(_get_cached_bus_routes, city_code, route)
        raw_stops = await _safe_fetch_metadata(_get_cached_bus_stops, city_code, route)
        return raw_routes, raw_stops

    raw_routes, raw_stops = await asyncio.gather(
        _safe_fetch_metadata(_get_cached_bus_routes, city_code, route),
        _safe_fetch_metadata(_get_cached_bus_stops, city_code, route),
    )
    return raw_routes, raw_stops


def _is_missing_tdx_credentials_error(exc: BaseException) -> bool:
    return "尚未設定 TDX_CLIENT_ID" in str(exc)


def _merge_fallback_error(primary_error: str, portal_name: str, fb_error: str | None) -> str:
    clean_primary = _sanitize_error_text(primary_error)
    clean_fb = _sanitize_error_text(fb_error or "")
    if clean_fb:
        return f"{clean_primary}（{portal_name}備援查詢失敗：{clean_fb}）"
    return clean_primary


async def _acquire_stops_bundle(city_code: str, route: str) -> dict[str, Any]:
    """
    協調 TDX 與六都備援之路線站序查詢（支援 2 分鐘熔斷、積極雙查與 Stale-While-Error 快取）。
    """
    clean_route = str(route or "").strip()
    portal_name, portal_url = get_official_bus_portal(city_code, clean_route)

    tdx_hard_error = False
    tdx_not_found = False
    primary_error = ""
    tdx_status = 0

    if is_tdx_circuit_open():
        tdx_hard_error = True
        primary_error = _TDX_CIRCUIT_STATE.get("last_reason") or "TDX 處於 2 分鐘異常冷卻中"
    else:
        try:
            status, raw_stops = await _get_cached_bus_stops(city_code, clean_route)
            tdx_status = status
            if status == 200 and isinstance(raw_stops, list):
                filtered_stops = filter_exact_route_entries(raw_stops, clean_route)
                if filtered_stops:
                    _reset_tdx_circuit()
                    raw_routes = await _safe_fetch_metadata(_get_cached_bus_routes, city_code, clean_route)
                    filtered_routes = filter_exact_route_entries(raw_routes, clean_route)
                    return {
                        "ok": True,
                        "not_found": False,
                        "status": 200,
                        "source": TDX_SOURCE_NAME,
                        "portal_name": portal_name,
                        "official_url": portal_url,
                        "routes": filtered_routes,
                        "stops": filtered_stops,
                        "error": None,
                    }
                # 積極雙查：TDX 正常回傳空陣列（不觸發熔斷）
                tdx_not_found = True
                primary_error = f"TDX 查無「{clean_route}」站牌資料。"
            elif status in (400, 404):
                tdx_not_found = True
                primary_error = f"無法取得公車站牌資訊（HTTP {status}）：{_sanitize_error_text(raw_stops)}"
            elif status != 200:
                tdx_hard_error = True
                primary_error = f"無法取得公車站牌資訊（HTTP {status}）：{_sanitize_error_text(raw_stops)}"
                _trip_tdx_circuit(primary_error)
            else:
                tdx_hard_error = True
                primary_error = "TDX 公車站牌回傳資料格式異常。"
                _trip_tdx_circuit(primary_error)
        except Exception as exc:
            tdx_hard_error = True
            primary_error = f"查詢 TDX 公車站牌失敗：{_sanitize_error_text(exc)}"
            if not _is_missing_tdx_credentials_error(exc):
                _trip_tdx_circuit(primary_error)

    # 切換六都地方政府直連備援（TDX 硬錯誤 或 積極雙查空資料）
    if city_code in SIX_MUNICIPALITY_CODES and (tdx_hard_error or tdx_not_found):
        fb = await fetch_fallback_bus_stops(city_code, clean_route)
        if fb.get("ok") and fb.get("stops"):
            fb_routes = filter_exact_route_entries(list(fb.get("routes") or []), clean_route)
            fb_stops = filter_exact_route_entries(list(fb.get("stops") or []), clean_route)
            if fb_stops:
                _set_bounded_meta_cache(_STOPS_META_CACHE, city_code, clean_route, fb_stops)
            if fb_routes:
                _set_bounded_meta_cache(_ROUTE_META_CACHE, city_code, clean_route, fb_routes)
            return {
                "ok": True,
                "not_found": False,
                "status": 200,
                "source": fb.get("source_name") or portal_name,
                "portal_name": portal_name,
                "official_url": fb.get("official_url") or portal_url,
                "routes": fb_routes,
                "stops": fb_stops,
                "error": None,
            }
        fb_err = fb.get("error")
    else:
        fb_err = None

    # Stale-While-Error：外部端點異常時沿用 24 小時內舊站序快取
    if tdx_hard_error:
        stale_stops = _get_stale_meta_cache(_STOPS_META_CACHE, city_code, clean_route)
        if stale_stops:
            stale_routes = _get_stale_meta_cache(_ROUTE_META_CACHE, city_code, clean_route) or []
            return {
                "ok": True,
                "not_found": False,
                "status": 200,
                "source": TDX_SOURCE_NAME,
                "portal_name": portal_name,
                "official_url": portal_url,
                "routes": filter_exact_route_entries(stale_routes, clean_route),
                "stops": filter_exact_route_entries(stale_stops, clean_route),
                "error": None,
            }

    return {
        "ok": False,
        "not_found": bool(tdx_not_found and not tdx_hard_error),
        "status": tdx_status,
        "source": portal_name,
        "portal_name": portal_name,
        "official_url": portal_url,
        "routes": [],
        "stops": [],
        "error": _merge_fallback_error(primary_error, portal_name, fb_err),
    }


async def _acquire_arrivals_bundle(city_code: str, route: str) -> dict[str, Any]:
    """
    協調 TDX 與六都備援之即時公車到站查詢（支援 5 秒逾時、2 分鐘熔斷與積極雙查）。
    """
    clean_route = str(route or "").strip()
    portal_name, portal_url = get_official_bus_portal(city_code, clean_route)

    tdx_hard_error = False
    tdx_not_found = False
    primary_error = ""
    tdx_status = 0

    if is_tdx_circuit_open():
        tdx_hard_error = True
        primary_error = _TDX_CIRCUIT_STATE.get("last_reason") or "TDX 處於 2 分鐘異常冷卻中"
    else:
        try:
            status, raw_eta = await fetch_bus_estimates(city_code, clean_route)
            tdx_status = status
            if status == 200 and isinstance(raw_eta, list):
                filtered_eta = filter_exact_route_entries(raw_eta, clean_route)
                if filtered_eta:
                    _reset_tdx_circuit()
                    raw_routes, raw_stops = await _fetch_route_and_stop_metadata(city_code, clean_route)
                    if not raw_routes:
                        raw_routes = _get_stale_meta_cache(_ROUTE_META_CACHE, city_code, clean_route) or []
                    if not raw_stops:
                        raw_stops = _get_stale_meta_cache(_STOPS_META_CACHE, city_code, clean_route) or []
                    return {
                        "ok": True,
                        "not_found": False,
                        "status": 200,
                        "source": TDX_SOURCE_NAME,
                        "portal_name": portal_name,
                        "official_url": portal_url,
                        "routes": filter_exact_route_entries(raw_routes, clean_route),
                        "stops": filter_exact_route_entries(raw_stops, clean_route),
                        "estimates": filtered_eta,
                        "error": None,
                    }
                # 積極雙查：TDX 正常回傳空陣列（不觸發熔斷）
                tdx_not_found = True
                primary_error = f"TDX 查無「{clean_route}」即時到站資料。"
            elif status in (400, 404):
                tdx_not_found = True
                primary_error = f"無法取得公車到站時間（HTTP {status}）：{_sanitize_error_text(raw_eta)}"
            elif status != 200:
                tdx_hard_error = True
                primary_error = f"無法取得公車到站時間（HTTP {status}）：{_sanitize_error_text(raw_eta)}"
                _trip_tdx_circuit(primary_error)
            else:
                tdx_hard_error = True
                primary_error = "TDX 公車到站時間回傳資料格式異常。"
                _trip_tdx_circuit(primary_error)
        except Exception as exc:
            tdx_hard_error = True
            primary_error = f"查詢 TDX 公車到站時間失敗：{_sanitize_error_text(exc)}"
            if not _is_missing_tdx_credentials_error(exc):
                _trip_tdx_circuit(primary_error)

    if city_code in SIX_MUNICIPALITY_CODES and (tdx_hard_error or tdx_not_found):
        fb = await fetch_fallback_bus_arrivals(city_code, clean_route)
        if fb.get("ok") and fb.get("estimates"):
            fb_routes = filter_exact_route_entries(list(fb.get("routes") or []), clean_route)
            fb_stops = filter_exact_route_entries(list(fb.get("stops") or []), clean_route)
            fb_est = filter_exact_route_entries(list(fb.get("estimates") or []), clean_route)
            if fb_stops:
                _set_bounded_meta_cache(_STOPS_META_CACHE, city_code, clean_route, fb_stops)
            if fb_routes:
                _set_bounded_meta_cache(_ROUTE_META_CACHE, city_code, clean_route, fb_routes)
            return {
                "ok": True,
                "not_found": False,
                "status": 200,
                "source": fb.get("source_name") or portal_name,
                "portal_name": portal_name,
                "official_url": fb.get("official_url") or portal_url,
                "routes": fb_routes,
                "stops": fb_stops,
                "estimates": fb_est,
                "error": None,
            }
        fb_err = fb.get("error")
    else:
        fb_err = None

    return {
        "ok": False,
        "not_found": bool(tdx_not_found and not tdx_hard_error),
        "status": tdx_status,
        "source": portal_name,
        "portal_name": portal_name,
        "official_url": portal_url,
        "routes": [],
        "stops": [],
        "estimates": [],
        "error": _merge_fallback_error(primary_error, portal_name, fb_err),
    }


def parse_bus_stops(data: list) -> list[dict]:
    """將 TDX StopOfRoute 回傳資料解析為去重並依方向與站序排序的站牌清單。"""
    stops = []
    seen = set()
    for route_info in data:
        if not isinstance(route_info, dict):
            continue
        direction = _safe_int(route_info.get("Direction"), default=None)
        direction_name = _format_base_direction(direction)
        route_name = _get_zh_name(route_info.get("RouteName"))
        sub_route_name = _get_zh_name(route_info.get("SubRouteName")) or route_name
        raw_stops = route_info.get("Stops")
        if not isinstance(raw_stops, list):
            continue
        for stop_info in raw_stops:
            if not isinstance(stop_info, dict):
                continue
            stop_name = _get_zh_name(stop_info.get("StopName"), default="未知站牌")
            sequence = _safe_int(stop_info.get("StopSequence"), default=0)
            stop_uid = stop_info.get("StopUID") or f"{direction}-{sequence}-{stop_name}"
            key = (direction, sequence, stop_uid)
            if key in seen:
                continue
            seen.add(key)
            stops.append({
                "name": stop_name,
                "direction": direction,
                "direction_name": direction_name,
                "sequence": sequence,
                "uid": stop_uid,
                "route_name": route_name,
                "sub_route_name": sub_route_name,
            })

    stops.sort(key=lambda item: (
        item["direction"] if isinstance(item["direction"], int) else 9,
        item["sequence"] if isinstance(item["sequence"], int) else 0,
        item["name"],
    ))
    return stops


async def query_bus_stops(
    city_code: str,
    route: str,
    *,
    direction: str | int | None = None,
) -> dict[str, Any]:
    """
    查詢指定縣市與公車路線之方向資訊與完整站牌清單（支援方向／目的地篩選、精準路線優先與異質備援）。
    """
    clean_route = str(route or "").strip()
    portal_name, portal_url = get_official_bus_portal(city_code, clean_route)
    base_result: dict[str, Any] = {
        "ok": False,
        "status": 0,
        "error": None,
        "city_code": city_code,
        "route": clean_route,
        "source": portal_name,
        "portal_name": portal_name,
        "official_url": portal_url,
        "matched_routes": [],
        "directions": [],
        "count": 0,
        "stops": [],
    }

    if not city_code or not clean_route:
        base_result["error"] = "查詢公車站牌必須提供有效的縣市代碼與路線名稱。"
        return base_result

    try:
        bundle = await _acquire_stops_bundle(city_code, clean_route)
        base_result["status"] = bundle.get("status", 0)
        base_result["source"] = bundle.get("source") or portal_name
        base_result["portal_name"] = bundle.get("portal_name") or portal_name
        base_result["official_url"] = bundle.get("official_url") or portal_url

        if not bundle.get("ok"):
            base_result["error"] = bundle.get("error") or "無法取得公車站牌資訊。"
            return base_result

        filtered_stop_entries = list(bundle.get("stops") or [])
        filtered_route_entries = list(bundle.get("routes") or [])

        directions_meta, stops_by_direction = _build_direction_metadata(
            filtered_route_entries,
            filtered_stop_entries,
        )
        matched_routes = _extract_matched_routes(
            filtered_stop_entries or filtered_route_entries,
            fallback_route=clean_route if (filtered_stop_entries or filtered_route_entries) else "",
        )

        applied_direction, _direction_note = _resolve_direction_filter(
            direction,
            directions_meta,
            stops_by_direction,
        )

        parsed_stops = parse_bus_stops(filtered_stop_entries)
        structured_stops: list[dict[str, Any]] = []
        for stop in parsed_stops:
            d_val = stop.get("direction")
            if applied_direction is not None and d_val != applied_direction:
                continue
            d_meta = directions_meta.get(d_val) if d_val is not None else None
            structured_stops.append({
                "name": stop["name"],
                "direction": d_val,
                "direction_name": stop["direction_name"],
                "destination": (d_meta or {}).get("destination", ""),
                "sequence": stop["sequence"],
                "uid": stop["uid"],
                "route_name": stop.get("route_name") or clean_route,
                "sub_route_name": stop.get("sub_route_name") or stop.get("route_name") or clean_route,
            })

        return {
            "ok": True,
            "status": 200,
            "error": None,
            "city_code": city_code,
            "route": clean_route,
            "source": bundle.get("source") or TDX_SOURCE_NAME,
            "portal_name": portal_name,
            "official_url": bundle.get("official_url") or portal_url,
            "matched_routes": matched_routes,
            "directions": _serialize_directions(directions_meta),
            "count": len(structured_stops),
            "stops": structured_stops,
        }
    except Exception as exc:
        base_result["error"] = f"查詢公車站牌失敗：{_sanitize_error_text(exc)}"
        return base_result


async def query_bus_arrivals(
    city_code: str,
    route: str,
    *,
    stop_name: str | None = None,
    direction: str | int | None = None,
) -> dict[str, Any]:
    """
    查詢指定縣市與公車路線之即時預估到站資訊（支援異質備援與熔斷保護）。

    支援：
    - 精準路線名稱優先篩選（避免「131」混入「131副」、「1310」）。
    - 全半形標點、台／臺、空白差異之四層智慧站牌比對。
    - 以去程／返程／0／1／終點站關鍵字／沿途中途站推斷行駛方向；若無法唯一判定則回傳全部方向並附上 direction_note。
    - 查無符合站牌時，檢查路線站序並提供最多 8 筆最相近之候選站牌建議。
    """
    clean_route = str(route or "").strip()
    clean_stop = str(stop_name).strip() if stop_name is not None else ""
    portal_name, portal_url = get_official_bus_portal(city_code, clean_route)
    base_result: dict[str, Any] = {
        "ok": False,
        "status": 0,
        "error": None,
        "city_code": city_code,
        "route": clean_route,
        "source": portal_name,
        "portal_name": portal_name,
        "official_url": portal_url,
        "matched_routes": [],
        "directions": [],
        "applied_direction": None,
        "direction_note": None,
        "count": 0,
        "arrivals": [],
        "suggestions": [],
    }

    if not city_code or not clean_route:
        base_result["error"] = "查詢公車到站時間必須提供有效的縣市代碼與路線名稱。"
        return base_result

    try:
        bundle = await _acquire_arrivals_bundle(city_code, clean_route)
        base_result["status"] = bundle.get("status", 0)
        base_result["source"] = bundle.get("source") or portal_name
        base_result["portal_name"] = bundle.get("portal_name") or portal_name
        base_result["official_url"] = bundle.get("official_url") or portal_url

        if not bundle.get("ok"):
            base_result["error"] = bundle.get("error") or "無法取得公車到站時間。"
            return base_result

        source_name = bundle.get("source") or TDX_SOURCE_NAME
        filtered_eta = list(bundle.get("estimates") or [])
        filtered_routes = list(bundle.get("routes") or [])
        filtered_stops = list(bundle.get("stops") or [])

        directions_meta, stops_by_direction = _build_direction_metadata(
            filtered_routes,
            filtered_stops,
            filtered_eta,
        )
        matched_routes = _extract_matched_routes(
            filtered_eta or filtered_routes or filtered_stops,
            fallback_route=clean_route if (filtered_eta or filtered_routes or filtered_stops) else "",
        )

        # 建立站序反查表，補齊部分縣市 ETA 省略 StopSequence 的情境
        seq_by_uid: dict[tuple[int | None, str], int] = {}
        seq_by_name: dict[tuple[int | None, str], int] = {}
        for d_int, dir_stops in stops_by_direction.items():
            for st in dir_stops:
                seq_by_uid.setdefault((d_int, st["uid"]), st["sequence"])
                seq_by_name.setdefault((d_int, normalize_bus_text(st["name"])), st["sequence"])

        applied_direction, direction_note = _resolve_direction_filter(
            direction,
            directions_meta,
            stops_by_direction,
            stop_name=clean_stop or None,
        )

        eta_candidates = filtered_eta
        if applied_direction is not None:
            eta_candidates = [e for e in eta_candidates if _safe_int(e.get("Direction")) == applied_direction]

        if clean_stop:
            matched_eta = _match_stop_items(
                eta_candidates,
                clean_stop,
                lambda item: _get_zh_name(item.get("StopName")),
            )
        else:
            matched_eta = eta_candidates

        suggestions: list[str] = []
        if clean_stop and not matched_eta:
            # 1. 檢查 StopOfRoute：確認該站牌是否存在於路線站序中（但暫無即時 ETA 回報）
            route_stops_scope: list[dict[str, Any]] = []
            if applied_direction is not None and applied_direction in stops_by_direction:
                route_stops_scope = stops_by_direction[applied_direction]
            else:
                for dir_stops in stops_by_direction.values():
                    route_stops_scope.extend(dir_stops)

            matched_route_stops = _match_stop_items(route_stops_scope, clean_stop, lambda s: s["name"])
            if matched_route_stops:
                for st in matched_route_stops:
                    if st["name"] not in suggestions:
                        suggestions.append(st["name"])
                        if len(suggestions) >= 8:
                            break
                extra_note = f"路線上有符合「{clean_stop}」的站牌，但 {source_name} 目前沒有即時預估到站資料（可能尚未發車、末班車已過或暫無回報）。"
                direction_note = f"{direction_note} {extra_note}".strip() if direction_note else extra_note
            else:
                # 檢查是否該站牌僅存在於相反方向（例如單邊設站）
                other_dir_eta = (
                    _match_stop_items(filtered_eta, clean_stop, lambda item: _get_zh_name(item.get("StopName")))
                    if applied_direction is not None
                    else []
                )
                if other_dir_eta:
                    for item in other_dir_eta:
                        sname = _get_zh_name(item.get("StopName"))
                        if sname and sname not in suggestions:
                            suggestions.append(sname)
                            if len(suggestions) >= 8:
                                break
                    extra_note = f"在選定方向查無「{clean_stop}」，該站牌可能僅設於相反方向。"
                    direction_note = f"{direction_note} {extra_note}".strip() if direction_note else extra_note
                else:
                    # 2. 彙整候選站名並產生最多 8 筆最相近站牌建議
                    candidate_names: list[str] = []
                    for item in eta_candidates:
                        sname = _get_zh_name(item.get("StopName"))
                        if sname:
                            candidate_names.append(sname)
                    for st in route_stops_scope:
                        candidate_names.append(st["name"])
                    for item in filtered_eta:
                        sname = _get_zh_name(item.get("StopName"))
                        if sname:
                            candidate_names.append(sname)
                    for dir_stops in stops_by_direction.values():
                        for st in dir_stops:
                            candidate_names.append(st["name"])

                    suggestions = _build_stop_suggestions(clean_stop, candidate_names, limit=8)

        arrivals: list[dict[str, Any]] = []
        for item in matched_eta:
            d_raw = item.get("Direction")
            try:
                d_val: int | None = int(d_raw) if d_raw is not None else None
            except (TypeError, ValueError):
                d_val = None

            d_meta = directions_meta.get(d_val) if d_val is not None else None
            direction_label = (d_meta or {}).get("label") or _format_base_direction(d_val)
            destination = (d_meta or {}).get("destination", "")

            sname = _get_zh_name(item.get("StopName"), default="未知站牌")
            rname = _get_zh_name(item.get("RouteName")) or clean_route
            srname = _get_zh_name(item.get("SubRouteName")) or rname

            raw_seq = item.get("StopSequence")
            stop_sequence: int | None
            if raw_seq is not None:
                try:
                    stop_sequence = int(raw_seq)
                except (TypeError, ValueError):
                    stop_sequence = None
            else:
                stop_uid = str(item.get("StopUID") or "")
                stop_sequence = (
                    seq_by_uid.get((d_val, stop_uid))
                    if stop_uid
                    else None
                )
                if stop_sequence is None:
                    stop_sequence = seq_by_name.get((d_val, normalize_bus_text(sname)))

            status_code, est_sec, est_min, status_text, plate = _extract_estimate_info(item)
            formatted = format_bus_arrival(item, direction_label=direction_label)

            arrivals.append({
                "route_name": rname,
                "sub_route_name": srname,
                "stop_name": sname,
                "stop_sequence": stop_sequence,
                "direction": d_val,
                "direction_label": direction_label,
                "destination": destination,
                "status_code": status_code,
                "status_text": status_text,
                "estimate_seconds": est_sec,
                "estimate_minutes": est_min,
                "plate": plate,
                "formatted": formatted,
            })

        arrivals.sort(key=lambda entry: (
            0 if entry["estimate_seconds"] is not None else 1,
            entry["estimate_seconds"] if entry["estimate_seconds"] is not None else 999999,
            entry["direction"] if entry["direction"] is not None else 9,
            entry["stop_sequence"] if entry["stop_sequence"] is not None else 999999,
            entry["stop_name"],
        ))

        return {
            "ok": True,
            "status": 200,
            "error": None,
            "city_code": city_code,
            "route": clean_route,
            "source": source_name,
            "portal_name": portal_name,
            "official_url": bundle.get("official_url") or portal_url,
            "matched_routes": matched_routes,
            "directions": _serialize_directions(directions_meta),
            "applied_direction": applied_direction,
            "direction_note": direction_note,
            "count": len(arrivals),
            "arrivals": arrivals,
            "suggestions": suggestions,
        }
    except Exception as exc:
        base_result["error"] = f"查詢公車到站時間失敗：{_sanitize_error_text(exc)}"
        return base_result


def _format_slash_direction_heading(
    direction: int | None,
    directions_meta: dict[int, dict[str, Any]],
) -> str:
    """為 `/bus` 介面格式化方向標題，一律以「往XXX方向」標示（不使用去程／返程）。"""
    dest = ""
    if direction is not None:
        dest = str((directions_meta.get(direction) or {}).get("destination") or "").strip()
    if dest:
        if dest.startswith("往") and len(dest) > 1:
            dest = dest[1:].strip()
        if dest.endswith("方向"):
            return f"往{dest}"
        return f"往{dest}方向"
    if isinstance(direction, int):
        return f"方向 {direction + 1}"
    return "方向未知"


def _merge_bus_stops_for_picker(
    stops: list[dict[str, Any]],
    directions_meta: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    將雙向站牌依站名去重整合為單一站牌選單項目，維持沿途站序並標記單邊設站提示。
    """
    merged_by_key: dict[str, dict[str, Any]] = {}
    multi_dir = len(directions_meta) > 1

    # 依去向優先順序整理，確保沿線站序自然排列
    ordered_stops = sorted(
        stops,
        key=lambda st: (
            0 if _safe_int(st.get("direction"), default=None) == 0 else 1,
            st["direction"] if isinstance(st.get("direction"), int) else 9,
            st["sequence"] if isinstance(st.get("sequence"), int) else 0,
            str(st.get("name") or ""),
        ),
    )

    for st in ordered_stops:
        name = str(st.get("name") or "").strip()
        if not name:
            continue
        norm_key = normalize_bus_text(name) or name
        d_int = _safe_int(st.get("direction"), default=None)
        uid = str(st.get("uid") or "").strip()

        entry = merged_by_key.get(norm_key)
        if entry is None:
            entry = {
                "name": name,
                "directions": [],
                "uids": [],
                "only_direction_heading": "",
            }
            merged_by_key[norm_key] = entry
        elif d_int == 0 and 0 not in entry["directions"]:
            entry["name"] = name

        if d_int is not None and d_int not in entry["directions"]:
            entry["directions"].append(d_int)
        if uid and uid not in entry["uids"]:
            entry["uids"].append(uid)

    merged_list: list[dict[str, Any]] = []
    for entry in merged_by_key.values():
        entry["directions"].sort()
        if multi_dir and len(entry["directions"]) == 1:
            entry["only_direction_heading"] = _format_slash_direction_heading(
                entry["directions"][0],
                directions_meta,
            )
        merged_list.append(entry)
    return merged_list


def _bus_status_dot(est_min: int | None) -> str:
    """依剩餘到站分鐘數回傳直覺狀態圓點圖示。"""
    if est_min is None:
        return "⚪"
    if est_min <= 2:
        return "🟢"
    if est_min <= 10:
        return "🟡"
    return "🔵"


def _format_bus_direction_block(
    heading: str,
    dir_items: list[dict[str, Any]],
    *,
    queried_stop: str | None,
) -> str:
    """格式化單一方向之字級分層到站資訊區塊（省略重複站名與未發車冗詞）。"""
    lines: list[str] = [f"-# **{heading}**"]
    if not dir_items:
        lines.append("⚪ 暫無即時到站資料")
        return "\n".join(lines)

    norm_queried = normalize_bus_text(queried_stop) if queried_stop else ""
    for idx, item in enumerate(dir_items):
        sname = _get_zh_name(item.get("StopName"), default="未知站牌")
        _sc, _es, est_min, arrival, plate = _extract_estimate_info(item)
        dot = _bus_status_dot(est_min)
        plate_badge = f"　`{plate}`" if (plate and plate != "未發車") else ""
        show_stop = (not norm_queried) or (normalize_bus_text(sname) != norm_queried)

        if idx == 0:
            lines.append(f"### {dot} {arrival}{plate_badge}")
            if show_stop:
                lines.append(f"-# {sname}")
        else:
            if show_stop:
                lines.append(f"-# {dot} {sname} · {arrival}{plate_badge}")
            else:
                lines.append(f"-# {dot} {arrival}{plate_badge}")

    return "\n".join(lines)


def _build_bus_result_view(
    city: str,
    route: str,
    stop: str | None,
    direction_sections: list[str],
    *,
    source_name: str = TDX_SOURCE_NAME,
) -> discord.ui.LayoutView:
    """建構採用 Discord UI Components V2 的雙向公車到站卡片（標題大字、方向細標、分隔線）。"""
    header_text = f"-# 🚌 {city} · {route}\n## {stop}" if stop else f"-# 🚌 {city}\n## {route} 即時到站"
    children: list[discord.ui.Item] = [discord.ui.TextDisplay(header_text)]
    for section_text in direction_sections:
        children.append(discord.ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
        children.append(discord.ui.TextDisplay(section_text))
    children.append(discord.ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
    children.append(discord.ui.TextDisplay(f"-# 資料來源：{source_name} · <t:{int(time.time())}:t>"))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_color=discord.Color.green()))
    return view


def _build_bus_result_embed(
    city: str,
    route: str,
    stop: str | None,
    direction_sections: list[str],
    *,
    source_name: str = TDX_SOURCE_NAME,
) -> discord.Embed:
    """傳統 Embed 降級排版（Components V2 發送失敗時備援使用）。"""
    title = f"🚌 {city} · {route}｜{stop}" if stop else f"🚌 {city} {route} 公車到站資訊"
    embed = discord.Embed(
        title=title,
        description="\n\n".join(direction_sections),
        color=discord.Color.green(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text=f"資料來源：{source_name}")
    return embed


def _build_bus_notice_view(
    message: str,
    *,
    accent_color: discord.Color | None = None,
) -> discord.ui.LayoutView:
    """建構 Components V2 提示／錯誤卡片，供 `/bus` 就地編輯原訊息使用。"""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(message),
            accent_color=accent_color or discord.Color.orange(),
        )
    )
    return view


def _build_bus_fallback_link_view(
    message: str,
    *,
    portal_name: str,
    portal_url: str,
    accent_color: discord.Color | None = None,
) -> discord.ui.LayoutView:
    """建構附帶官方公車動態網站直達按鈕的 Components V2 保底導流卡片。"""
    link_btn = discord.ui.Button(
        style=discord.ButtonStyle.link,
        label=f"前往{portal_name}查詢",
        url=portal_url,
    )
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(message),
            discord.ui.ActionRow(link_btn),
            accent_color=accent_color or discord.Color.orange(),
        )
    )
    return view


async def _update_bus_message(
    interaction: discord.Interaction,
    *,
    view: discord.ui.LayoutView,
) -> None:
    """優先就地編輯原本的 `/bus` ephemeral 訊息，避免重複發送新訊息；僅於原訊息失效時降級補送。"""
    if interaction.response.is_done():
        try:
            await interaction.edit_original_response(view=view)
            return
        except discord.HTTPException:
            await interaction.followup.send(view=view, ephemeral=True)
            return

    inter_type = getattr(interaction, "type", None)
    if inter_type is discord.InteractionType.application_command:
        await interaction.response.send_message(view=view, ephemeral=True)
        return

    try:
        await interaction.response.edit_message(view=view)
    except discord.HTTPException:
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)


class BusRouteModal(discord.ui.Modal, title="輸入公車路線"):
    route = discord.ui.TextInput(label="公車路線", placeholder="例如：307、紅2、藍20", max_length=30)

    def __init__(self, cog: "Bus", city_name: str, city_code: str):
        super().__init__()
        self.cog = cog
        self.city_name = city_name
        self.city_code = city_code

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.send_bus_stop_picker(interaction, self.city_name, self.city_code, self.route.value.strip())

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        print(f">>> 公車路線輸入視窗發生未知錯誤: {error}")
        traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)
        await self.cog.bot.notify_owner_error(error, interaction, extra_info="BusRouteModal.on_error")
        await _update_bus_message(
            interaction,
            view=_build_bus_notice_view(
                "❌ 公車查詢發生未知錯誤，已回報開發者。",
                accent_color=discord.Color.red(),
            ),
        )


class BusStopSelect(discord.ui.Select):
    def __init__(self, parent_view: "BusStopView"):
        self.parent_view = parent_view
        start = parent_view.page * parent_view.page_size
        end = start + parent_view.page_size
        page_stops = parent_view.stops[start:end]
        options = []

        for index, stop_info in enumerate(page_stops, start=start):
            label = f"{index + 1}. {stop_info['name']}"
            only_dir = str(stop_info.get("only_direction_heading") or "").strip()
            desc = f"僅{only_dir}"[:100] if only_dir else None
            options.append(
                discord.SelectOption(
                    label=label[:100],
                    value=str(index),
                    description=desc,
                )
            )

        super().__init__(
            placeholder=f"選擇站牌（第 {parent_view.page + 1}/{parent_view.total_pages} 頁）",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        stop_info = self.parent_view.stops[int(self.values[0])]
        await interaction.response.defer()
        await self.parent_view.cog.send_bus_result(
            interaction,
            self.parent_view.city_name,
            self.parent_view.route,
            stop_info["name"],
            city_code=self.parent_view.city_code,
            stop_uids=stop_info.get("uids"),
        )


class BusStopView(discord.ui.LayoutView):
    page_size = 25

    def __init__(
        self,
        cog: "Bus",
        city_name: str,
        city_code: str,
        route: str,
        stops: list[dict],
        page: int = 0,
        dir_headings: list[str] | None = None,
    ):
        super().__init__(timeout=180)
        self.cog = cog
        self.city_name = city_name
        self.city_code = city_code
        self.route = route
        self.stops = stops
        self.page = page
        self.dir_headings = list(dir_headings or [])
        self.total_pages = max((len(stops) + self.page_size - 1) // self.page_size, 1)
        self.refresh_items()

    def refresh_items(self):
        self.clear_items()
        header_lines = [f"-# 🚌 {self.city_name} · {self.route}", "## 請選擇站牌"]
        if self.dir_headings:
            header_lines.append(f"-# {' · '.join(self.dir_headings)}")

        self.stop_select = BusStopSelect(self)
        previous_button = discord.ui.Button(label="上一頁", style=discord.ButtonStyle.secondary, disabled=self.page <= 0)
        next_button = discord.ui.Button(label="下一頁", style=discord.ButtonStyle.secondary, disabled=self.page >= self.total_pages - 1)
        previous_button.callback = self.go_previous_page
        next_button.callback = self.go_next_page

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("\n".join(header_lines)),
                discord.ui.ActionRow(self.stop_select),
                discord.ui.ActionRow(previous_button, next_button),
                accent_color=discord.Color.blue(),
            )
        )

    async def go_previous_page(self, interaction: discord.Interaction):
        self.page = max(self.page - 1, 0)
        self.refresh_items()
        await interaction.response.edit_message(view=self)

    async def go_next_page(self, interaction: discord.Interaction):
        self.page = min(self.page + 1, self.total_pages - 1)
        self.refresh_items()
        await interaction.response.edit_message(view=self)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item):
        print(f">>> 公車站牌選單發生未知錯誤: {error}")
        traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)
        await self.cog.bot.notify_owner_error(error, interaction, extra_info=f"BusStopView.on_error item={item}")
        await _update_bus_message(
            interaction,
            view=_build_bus_notice_view(
                "❌ 公車站牌選單發生未知錯誤，已回報開發者。",
                accent_color=discord.Color.red(),
            ),
        )


class BusCitySelect(discord.ui.Select):
    def __init__(self, cog: "Bus"):
        self.cog = cog
        options = [discord.SelectOption(label=city_name, value=city_code) for city_name, city_code in TDX_CITY_OPTIONS]
        super().__init__(placeholder="選擇縣市", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        city_code = self.values[0]
        city_name = next(name for name, code in TDX_CITY_OPTIONS if code == city_code)
        await interaction.response.send_modal(BusRouteModal(self.cog, city_name, city_code))


class BusCityView(discord.ui.LayoutView):
    def __init__(self, cog: "Bus"):
        super().__init__(timeout=120)
        self.cog = cog
        self.city_select = BusCitySelect(cog)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("-# 🚌 公車查詢\n## 請選擇查詢縣市"),
                discord.ui.ActionRow(self.city_select),
                accent_color=discord.Color.blue(),
            )
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item):
        print(f">>> 公車縣市選單發生未知錯誤: {error}")
        traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)
        await self.cog.bot.notify_owner_error(error, interaction, extra_info=f"BusCityView.on_error item={item}")
        await _update_bus_message(
            interaction,
            view=_build_bus_notice_view(
                "❌ 公車縣市選單發生未知錯誤，已回報開發者。",
                accent_color=discord.Color.red(),
            ),
        )


class Bus(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def send_bus_stop_picker(self, interaction: discord.Interaction, city_name: str, city_code: str, route: str):
        route = route.strip()
        if not route:
            await _update_bus_message(interaction, view=_build_bus_notice_view("請輸入公車路線名稱。"))
            return

        try:
            bundle = await _acquire_stops_bundle(city_code, route)
            if not bundle.get("ok"):
                if bundle.get("not_found"):
                    await _update_bus_message(
                        interaction,
                        view=_build_bus_notice_view(f"找不到「{city_name} {route}」的站牌資料，請確認公車號碼是否正確。"),
                    )
                else:
                    portal_name = bundle.get("portal_name") or "官方公車動態網"
                    portal_url = bundle.get("official_url") or "https://www.taiwanbus.tw/eBUSPage/Default.aspx"
                    print(f">>> 公車站牌查詢降級導流 ({city_code} {route}): {_sanitize_error_text(bundle.get('error'))}")
                    await _update_bus_message(
                        interaction,
                        view=_build_bus_fallback_link_view(
                            f"⚠️ 目前無法自動取得「{city_name} {route}」的站牌資料。\n請點擊下方按鈕前往 **{portal_name}** 進行即時查詢：",
                            portal_name=portal_name,
                            portal_url=portal_url,
                        ),
                    )
                return

            filtered_data = list(bundle.get("stops") or [])
            filtered_routes = list(bundle.get("routes") or [])
            directions_meta, _ = _build_direction_metadata(filtered_routes, filtered_data)

            stops = parse_bus_stops(filtered_data)
            if not stops:
                await _update_bus_message(
                    interaction,
                    view=_build_bus_notice_view(f"「{city_name} {route}」目前沒有可選擇的站牌資料。"),
                )
                return

            merged_stops = _merge_bus_stops_for_picker(stops, directions_meta)
            dir_headings = [
                _format_slash_direction_heading(d_int, directions_meta)
                for d_int in sorted(directions_meta.keys())
                if (directions_meta[d_int] or {}).get("destination")
            ]

            stop_view = BusStopView(
                self,
                city_name,
                city_code,
                route,
                merged_stops,
                dir_headings=dir_headings,
            )
            await _update_bus_message(interaction, view=stop_view)

        except Exception as e:
            print(f">>> 公車站牌查詢發生未預期錯誤: {_sanitize_error_text(e)}")
            await self.bot.notify_owner_error(e, interaction, extra_info=f"bus stops for city={city_code}, route={route}")
            await _update_bus_message(
                interaction,
                view=_build_bus_notice_view(
                    "❌ 獲取站牌資料時發生錯誤，已回報開發者!",
                    accent_color=discord.Color.red(),
                ),
            )

    async def send_bus_result(
        self,
        interaction,
        city,
        route,
        stop=None,
        city_code=None,
        stop_direction=None,
        stop_uid=None,
        stop_uids=None,
    ):
        city_code = city_code or resolve_tdx_city(city)
        if not city_code:
            await _update_bus_message(
                interaction,
                view=_build_bus_notice_view(f"找不到「{city}」對應的縣市，請輸入例如：臺北、新北、桃園、臺中、臺南、高雄。"),
            )
            return

        clean_route = str(route or "").strip()
        try:
            bundle = await _acquire_arrivals_bundle(city_code, clean_route)
            if not bundle.get("ok"):
                if bundle.get("not_found"):
                    await _update_bus_message(
                        interaction,
                        view=_build_bus_notice_view(f"找不到「{city} {clean_route}」的公車到站資料，請確認公車號碼是否正確。"),
                    )
                else:
                    portal_name = bundle.get("portal_name") or "官方公車動態網"
                    portal_url = bundle.get("official_url") or "https://www.taiwanbus.tw/eBUSPage/Default.aspx"
                    print(f">>> 公車到站查詢降級導流 ({city_code} {clean_route}): {_sanitize_error_text(bundle.get('error'))}")
                    await _update_bus_message(
                        interaction,
                        view=_build_bus_fallback_link_view(
                            f"⚠️ 目前無法自動取得「{city} {clean_route}」的即時到站資料。\n請點擊下方按鈕前往 **{portal_name}** 進行即時查詢：",
                            portal_name=portal_name,
                            portal_url=portal_url,
                        ),
                    )
                return

            source_name = bundle.get("source") or TDX_SOURCE_NAME
            filtered_data = list(bundle.get("estimates") or [])
            filtered_routes = list(bundle.get("routes") or [])
            filtered_stops = list(bundle.get("stops") or [])
            directions_meta, stops_by_direction = _build_direction_metadata(
                filtered_routes,
                filtered_stops,
                filtered_data,
            )

            results = filtered_data
            if stop_direction is not None:
                target_dir = _safe_int(stop_direction, default=None)
                if target_dir is not None:
                    results = [item for item in results if _safe_int(item.get("Direction")) == target_dir]
                else:
                    results = [item for item in results if item.get("Direction") == stop_direction]

            uid_set = {str(u).strip() for u in (stop_uids or []) if str(u).strip()}
            if uid_set:
                uid_results = [item for item in results if str(item.get("StopUID") or "").strip() in uid_set]
                if uid_results:
                    results = uid_results
                elif stop:
                    results = _match_stop_items(results, stop, lambda item: _get_zh_name(item.get("StopName")))
            else:
                uid_results = [item for item in results if stop_uid and item.get("StopUID") == stop_uid]
                if uid_results:
                    results = uid_results
                elif stop:
                    results = _match_stop_items(results, stop, lambda item: _get_zh_name(item.get("StopName")))

            grouped_results: dict[int | None, list[dict[str, Any]]] = {}
            for item in results:
                d_val = _safe_int(item.get("Direction"), default=None)
                grouped_results.setdefault(d_val, []).append(item)

            display_dirs: list[int | None] = list(grouped_results.keys())
            if stop and stop_direction is None:
                for d_int, dir_stops in stops_by_direction.items():
                    if d_int in grouped_results:
                        continue
                    has_stop_in_dir = (
                        any(str(st.get("uid") or "").strip() in uid_set for st in dir_stops)
                        if uid_set
                        else False
                    ) or bool(_match_stop_items(dir_stops, stop, lambda st: st["name"]))
                    if has_stop_in_dir:
                        display_dirs.append(d_int)
                        grouped_results.setdefault(d_int, [])

            if not display_dirs:
                target_label = f"「{clean_route}」在「{stop}」" if stop else f"「{clean_route}」"
                await _update_bus_message(
                    interaction,
                    view=_build_bus_notice_view(f"找不到{target_label}的站牌到站資料。"),
                )
                return

            def _sort_key(item: dict[str, Any]):
                _sc, est_sec, _est_min, _st, _pl = _extract_estimate_info(item)
                d_val = _safe_int(item.get("Direction"), default=9)
                seq_val = _safe_int(item.get("StopSequence"), default=999999)
                return (
                    0 if est_sec is not None else 1,
                    est_sec if est_sec is not None else 999999,
                    d_val,
                    seq_val,
                )

            matched_stop_names = [
                _get_zh_name(it.get("StopName"))
                for it in results
                if _get_zh_name(it.get("StopName"))
            ]
            unique_stop_names = list(dict.fromkeys(matched_stop_names))
            display_stop = unique_stop_names[0] if (stop and len(unique_stop_names) == 1) else stop

            display_dirs.sort(key=lambda d: (d is None, d if isinstance(d, int) else 9))
            per_dir_limit = 8 if len(display_dirs) == 1 else 4
            remaining_budget = 8
            direction_sections: list[str] = []

            for d_val in display_dirs:
                heading = _format_slash_direction_heading(d_val, directions_meta)
                dir_items = list(grouped_results.get(d_val) or [])
                dir_items.sort(key=_sort_key)

                take = min(per_dir_limit, remaining_budget) if (dir_items and remaining_budget > 0) else 0
                shown_items = dir_items[:take]
                remaining_budget -= len(shown_items)
                direction_sections.append(
                    _format_bus_direction_block(heading, shown_items, queried_stop=display_stop)
                )

            try:
                layout_view = _build_bus_result_view(
                    city,
                    clean_route,
                    display_stop,
                    direction_sections,
                    source_name=source_name,
                )
                await _update_bus_message(interaction, view=layout_view)
            except Exception as v2_err:
                print(f"⚠️ /bus Components V2 渲染例外，降級為傳統 Embed 發送: {v2_err}")
                fallback_embed = _build_bus_result_embed(
                    city,
                    clean_route,
                    display_stop,
                    direction_sections,
                    source_name=source_name,
                )
                if interaction.response.is_done():
                    await interaction.followup.send(embed=fallback_embed, ephemeral=True)
                else:
                    await interaction.response.send_message(embed=fallback_embed, ephemeral=True)

        except Exception as e:
            print(f">>> TDX 公車 API 發生錯誤: {_sanitize_error_text(e)}")
            await self.bot.notify_owner_error(e, interaction, extra_info=f"bus command for city={city_code}, route={clean_route}, stop={stop}")
            await _update_bus_message(
                interaction,
                view=_build_bus_notice_view(
                    "❌ 獲取公車資料時發生錯誤，已回報開發者!",
                    accent_color=discord.Color.red(),
                ),
            )

    @app_commands.command(name="bus", description="使用下拉式選單查詢台灣公車")
    @app_commands.checks.cooldown(1, 10.0, key=lambda i: i.user.id)
    async def bus(self, interaction: discord.Interaction):
        await interaction.response.send_message(view=BusCityView(self), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Bus(bot))
