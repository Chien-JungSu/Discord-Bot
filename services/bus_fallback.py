"""台灣公車動態備援服務 (`services.bus_fallback`)。

設計重點：
- 純異質外部備援：不依賴第二組 TDX 金鑰，於 TDX 異常、未設定金鑰或查無資料時提供備援。
- 六都地方直連轉接器：
  - 臺北市 / 新北市 (`Taipei`, `NewTaipei`)：大臺北公車開放資料 (`tcgbusfs.blob.core.windows.net`) ＋ 新北市開放資料輔助 (`data.ntpc.gov.tw`)
  - 桃園市 (`Taoyuan`)：桃園公車動態 GraphQL (`ebus.tycg.gov.tw/ebus/graphql`)
  - 臺中市 (`Taichung`)：臺中公車動態轉接介面（受限或異常時安全降級導流）
  - 臺南市 (`Tainan`)：大臺南公車 (`2384.tainan.gov.tw`)
  - 高雄市 (`Kaohsiung`)：高雄 iBus (`ibus.tbkc.gov.tw`)
- 全臺 22 縣市保底導流：提供所有縣市對應官方公車動態網站名稱與網址，供互動卡片按鈕與 AI 工具引導。
- 低配容器記憶體保護：所有大型資料檔於解析篩選後立即釋放，僅於有界快取保留精簡索引與單一路線資料。
- 安全性：全程使用 `cogs.tls.create_verified_ssl_context()` 驗證憑證，錯誤文字一律經 `cogs.sanitize.redact_secrets()` 脫敏，絕不繞過任何安全或反爬蟲驗證。
"""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import re
import time
import unicodedata
import weakref
import xml.etree.ElementTree as ET
from collections import OrderedDict
from typing import Any
from urllib.parse import quote

import aiohttp

from cogs.sanitize import redact_secrets
from cogs.tls import create_verified_ssl_context

# ---------- 常數與設定 ----------
SIX_MUNICIPALITY_CODES: frozenset[str] = frozenset({
    "Taipei",
    "NewTaipei",
    "Taoyuan",
    "Taichung",
    "Tainan",
    "Kaohsiung",
})

FALLBACK_REQUEST_TIMEOUT_SECONDS = 8.0
FALLBACK_ROUTE_INDEX_TTL_SECONDS = 1800.0  # 30 分鐘路線名稱索引快取
FALLBACK_STOPS_TTL_SECONDS = 600.0         # 10 分鐘單一路線站序快取
FALLBACK_ESTIMATE_TTL_SECONDS = 10.0       # 10 秒單一路線即時估時微快取
FALLBACK_CACHE_MAX_ROUTES = 64
MAX_FALLBACK_PAYLOAD_BYTES = 16 * 1024 * 1024  # 16 MB 上限保護（解壓後 / 下載）

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.7",
}

_PUNCT_RE = re.compile(r"[\s()\[\]{}（）【】「」『』<>《》\-_—–‧·・•,，、.。/／\\:：;；'\"`~～]+")
_ROUTE_PAREN_RE = re.compile(r"[（(].*?[)）]")
_MINUTE_TEXT_RE = re.compile(r"(\d+)\s*分")

# 全臺 22 縣市官方公車動態查詢系統對照表：(系統顯示名稱, 官方 HTTPS 查詢網址)
CITY_OFFICIAL_PORTALS: dict[str, tuple[str, str]] = {
    "Taipei": ("大臺北公車", "https://ebus.gov.taipei/"),
    "NewTaipei": ("大臺北公車", "https://ebus.gov.taipei/"),
    "Keelung": ("基隆市公車動態", "https://ebus.klcba.gov.tw/"),
    "Taoyuan": ("桃園公車動態", "https://ebus.tycg.gov.tw/ebus"),
    "Hsinchu": ("新竹市公車動態", "https://hsinchu.5284.com.tw/"),
    "HsinchuCounty": ("新竹縣公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "MiaoliCounty": ("公路客運 iBus 動態網", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "Taichung": ("臺中公車動態", "https://citybus.taichung.gov.tw/ebus"),
    "ChanghuaCounty": ("彰化縣公車動態", "https://chbus.chcg.gov.tw/"),
    "NantouCounty": ("公路客運 iBus 動態網", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "YunlinCounty": ("雲林縣公車動態", "https://yunlinbus.yunlin.gov.tw/"),
    "Chiayi": ("嘉義市公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "ChiayiCounty": ("嘉義縣公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "Tainan": ("大臺南公車", "https://2384.tainan.gov.tw/"),
    "Kaohsiung": ("高雄 iBus", "https://ibus.tbkc.gov.tw/ibus/"),
    "PingtungCounty": ("屏東公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "YilanCounty": ("宜蘭勁好行", "https://e-landbus.tw/"),
    "HualienCounty": ("花蓮交通 e 點通", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "TaitungCounty": ("臺東轉運站公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "PenghuCounty": ("澎湖縣公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
    "KinmenCounty": ("金門縣公車動態", "https://ebus.kinmen.gov.tw/"),
    "LienchiangCounty": ("馬祖公車動態", "https://www.taiwanbus.tw/eBUSPage/Default.aspx"),
}

_DEFAULT_PORTAL = ("公路客運 iBus 動態網", "https://www.taiwanbus.tw/eBUSPage/Default.aspx")

# 備援模組記憶體快取（有界 LRU）
_ROUTE_INDEX_CACHE: dict[str, tuple[float, dict[str, list[dict[str, Any]]]]] = {}
_FALLBACK_STOPS_CACHE: OrderedDict[tuple[str, str], tuple[float, list[dict[str, Any]], list[dict[str, Any]]]] = OrderedDict()
_FALLBACK_EST_CACHE: OrderedDict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = OrderedDict()
_FALLBACK_SEMAPHORES: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _get_fallback_semaphore() -> Any:
    """依當前執行中的事件迴圈取得並發限制 Semaphore；無迴圈純協程測試時安全退回空上下文。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return contextlib.nullcontext()
    sem = _FALLBACK_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(4)
        _FALLBACK_SEMAPHORES[loop] = sem
    return sem


def _norm_text(text: Any) -> str:
    """正規化路線與站牌文字：NFKC、小寫、台→臺、收斂空白。"""
    normalized = unicodedata.normalize("NFKC", str(text or "")).strip().lower().replace("台", "臺")
    return re.sub(r"\s+", " ", normalized)


def _compact_text(text: Any) -> str:
    """移除標點與空白，方便跨格式比對。"""
    return _PUNCT_RE.sub("", _norm_text(text))


def _safe_int(value: Any, default: int | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _lru_get(cache: OrderedDict[Any, Any], key: Any, ttl_check: float | None = None) -> Any:
    item = cache.get(key)
    if item is None:
        return None
    if ttl_check is not None and time.monotonic() >= item[0]:
        return None
    cache.move_to_end(key)
    return item


def _lru_set(cache: OrderedDict[Any, Any], key: Any, value: Any, max_size: int = FALLBACK_CACHE_MAX_ROUTES) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > max_size:
        cache.popitem(last=False)


def clear_bus_fallback_caches() -> None:
    """清除公車備援模組內所有快取（供測試或手動重整使用）。"""
    _ROUTE_INDEX_CACHE.clear()
    _FALLBACK_STOPS_CACHE.clear()
    _FALLBACK_EST_CACHE.clear()


def get_official_bus_portal(city_code: str, route: str | None = None) -> tuple[str, str]:
    """取得指定縣市之官方公車動態系統名稱與查詢網址。"""
    portal_name, portal_url = CITY_OFFICIAL_PORTALS.get(str(city_code or "").strip(), _DEFAULT_PORTAL)
    return portal_name, portal_url


def _make_tdx_route_entry(
    route_name: str,
    *,
    departure: str = "",
    destination: str = "",
    headsign_go: str = "",
    headsign_back: str = "",
) -> dict[str, Any]:
    """建構與 TDX Route API 相容的標準路線物件。"""
    sub_routes: list[dict[str, Any]] = []
    if headsign_go or destination:
        sub_routes.append({
            "SubRouteName": {"Zh_tw": route_name},
            "Direction": 0,
            "Headsign": headsign_go or (f"往{destination}" if destination else ""),
        })
    if headsign_back or departure:
        sub_routes.append({
            "SubRouteName": {"Zh_tw": route_name},
            "Direction": 1,
            "Headsign": headsign_back or (f"往{departure}" if departure else ""),
        })
    return {
        "RouteName": {"Zh_tw": route_name},
        "SubRouteName": {"Zh_tw": route_name},
        "DepartureStopNameZh": departure,
        "DestinationStopNameZh": destination,
        "SubRoutes": sub_routes,
    }


def _make_tdx_stop_of_route_entry(
    route_name: str,
    direction: int,
    stops: list[dict[str, Any]],
    *,
    sub_route_name: str | None = None,
) -> dict[str, Any]:
    """建構與 TDX StopOfRoute API 相容的標準路線站序物件。"""
    return {
        "RouteName": {"Zh_tw": route_name},
        "SubRouteName": {"Zh_tw": sub_route_name or route_name},
        "Direction": direction,
        "Stops": stops,
    }


def _make_tdx_eta_entry(
    route_name: str,
    stop_name: str,
    direction: int | None,
    *,
    stop_uid: str = "",
    stop_sequence: int | None = None,
    stop_status: int | None = None,
    estimate_seconds: int | None = None,
    plate: str = "",
    sub_route_name: str | None = None,
) -> dict[str, Any]:
    """建構與 TDX EstimatedTimeOfArrival API 相容的標準到站物件。"""
    entry: dict[str, Any] = {
        "RouteName": {"Zh_tw": route_name},
        "SubRouteName": {"Zh_tw": sub_route_name or route_name},
        "StopUID": stop_uid,
        "StopName": {"Zh_tw": stop_name},
        "Direction": direction,
        "StopStatus": stop_status,
        "EstimateTime": estimate_seconds,
        "PlateNumb": plate or "",
    }
    if stop_sequence is not None:
        entry["StopSequence"] = stop_sequence
    return entry


def _map_taipei_estimate_value(raw_val: Any) -> tuple[int | None, int | None]:
    """將大臺北 / 傳統 xmlbus EstimateTime 數值映射為 TDX (StopStatus, EstimateTime)。"""
    sec = _safe_int(raw_val, default=None)
    if sec is None:
        return None, None
    if sec >= 0:
        return 0, sec
    if sec == -1:
        return 1, None  # 尚未發車
    if sec == -2:
        return 2, None  # 交管不停靠
    if sec == -3:
        return 3, None  # 末班車已過
    if sec == -4:
        return 4, None  # 今日未營運
    return None, None


def _match_route_records(
    route_index: dict[str, list[dict[str, Any]]],
    route: str,
) -> list[dict[str, Any]]:
    """從路線索引精準比對目標路線，支援去空白標點與去括號後備對照。"""
    norm_q = _norm_text(route)
    compact_q = _compact_text(route)
    if not norm_q and not compact_q:
        return []

    if norm_q in route_index:
        return list(route_index[norm_q])

    for key, items in route_index.items():
        if _compact_text(key) == compact_q:
            return list(items)

    # 例如臺南路線名稱「101路(原1路)」或「101路」對查詢「101」
    partial_hits: list[dict[str, Any]] = []
    for key, items in route_index.items():
        stripped = _ROUTE_PAREN_RE.sub("", key).strip()
        stripped_no_lu = stripped[:-1].strip() if stripped.endswith("路") and len(stripped) > 1 else stripped
        if _compact_text(stripped) == compact_q or _compact_text(stripped_no_lu) == compact_q:
            partial_hits.extend(items)
    return partial_hits


async def _fetch_bytes(
    session: aiohttp.ClientSession,
    url: str,
    *,
    timeout_sec: float = FALLBACK_REQUEST_TIMEOUT_SECONDS,
) -> tuple[int, bytes]:
    async with _get_fallback_semaphore():
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout_sec)) as resp:
            if resp.status != 200:
                body = await resp.read()
                return resp.status, body[:4096]
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.content.iter_chunked(65536):
                total += len(chunk)
                if total > MAX_FALLBACK_PAYLOAD_BYTES:
                    raise ValueError("外部公車資料大小超過安全限制")
                chunks.append(chunk)
            return resp.status, b"".join(chunks)


async def _fetch_json_gz(
    session: aiohttp.ClientSession,
    url: str,
    *,
    timeout_sec: float = FALLBACK_REQUEST_TIMEOUT_SECONDS,
) -> Any:
    status, raw = await _fetch_bytes(session, url, timeout_sec=timeout_sec)
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    decompressed = gzip.decompress(raw)
    if len(decompressed) > MAX_FALLBACK_PAYLOAD_BYTES:
        raise ValueError("解壓縮後公車資料大小超過安全限制")
    return json.loads(decompressed.decode("utf-8", errors="replace"))


async def _fetch_json(
    session: aiohttp.ClientSession,
    url: str,
    *,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    timeout_sec: float = FALLBACK_REQUEST_TIMEOUT_SECONDS,
) -> tuple[int, Any]:
    async with _get_fallback_semaphore():
        req_timeout = aiohttp.ClientTimeout(total=timeout_sec)
        async with session.request(method, url, json=json_body, timeout=req_timeout) as resp:
            raw = await resp.read()
            if len(raw) > MAX_FALLBACK_PAYLOAD_BYTES:
                raise ValueError("外部公車 JSON 大小超過安全限制")
            text = raw.decode("utf-8", errors="replace")
            if resp.status != 200:
                return resp.status, text[:500]
            return resp.status, json.loads(text)


# ==============================================================================
# 1. 大臺北公車轉接器（Taipei / NewTaipei）
# ==============================================================================
_TPE_ROUTE_GZ_URL = "https://tcgbusfs.blob.core.windows.net/blobbus/GetRoute.gz"
_TPE_STOP_GZ_URL = "https://tcgbusfs.blob.core.windows.net/blobbus/GetStop.gz"
_TPE_EST_GZ_URL = "https://tcgbusfs.blob.core.windows.net/blobbus/GetEstimateTime.gz"
_NTPC_ROUTE_API_URL = "https://data.ntpc.gov.tw/api/datasets/0ee4e6bf-cee6-4ec8-8fe1-71f544015127/json?page=0&size=2000"
_NTPC_STOP_API_BASE = "https://data.ntpc.gov.tw/api/datasets/34b402a8-53d9-483d-9406-24a682c2d6dc/json"
_NTPC_EST_API_BASE = "https://data.ntpc.gov.tw/api/datasets/07f7ccb3-ed00-43c4-966d-08e9dab24e95/json"


def _parse_taipei_route_index(payload: Any) -> dict[str, list[dict[str, Any]]]:
    """將大臺北 GetRoute.gz JSON 解析為精簡路線索引並釋放原始物件。"""
    items = payload.get("BusInfo") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return {}
    index: dict[str, list[dict[str, Any]]] = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        name = str(row.get("nameZh") or row.get("namezh") or "").strip()
        rid = str(row.get("Id") or row.get("id") or "").strip()
        if not name or not rid:
            continue
        rec = {
            "id": rid,
            "name": name,
            "sub_name": str(row.get("pathAttributeName") or row.get("pathattributename") or name).strip(),
            "departure": str(row.get("departureZh") or row.get("departurezh") or "").strip(),
            "destination": str(row.get("destinationZh") or row.get("destinationzh") or "").strip(),
        }
        index.setdefault(_norm_text(name), []).append(rec)
    return index


def _extract_taipei_stops_for_route(
    payload: Any,
    route_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """從 GetStop.gz 僅抽取出目標路線的站序與站牌對照表。"""
    items = payload.get("BusInfo") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not route_records:
        return [], [], {}

    rec_by_rid = {str(r["id"]): r for r in route_records}
    target_rids = set(rec_by_rid.keys())

    # 依 (route_name, sub_name, direction) 分組站牌
    grouped_stops: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    stop_lookup: dict[str, dict[str, Any]] = {}

    for st in items:
        if not isinstance(st, dict):
            continue
        rid = str(st.get("routeId") if st.get("routeId") is not None else st.get("routeid") or "").strip()
        if rid not in target_rids:
            continue
        rec = rec_by_rid[rid]
        stop_id = str(st.get("Id") if st.get("Id") is not None else st.get("id") or "").strip()
        stop_name = str(st.get("nameZh") or st.get("namezh") or "").strip() or "未知站牌"
        d_raw = _safe_int(st.get("goBack") if st.get("goBack") is not None else st.get("goback"), default=None)
        direction = d_raw if d_raw in (0, 1) else 0
        seq = _safe_int(st.get("seqNo") if st.get("seqNo") is not None else st.get("seqno"), default=0) or 0
        uid = f"TPE-{rid}-{stop_id or seq}"

        stop_obj = {
            "StopUID": uid,
            "StopID": stop_id,
            "StopName": {"Zh_tw": stop_name},
            "StopSequence": seq,
        }
        group_key = (rec["name"], rec["sub_name"], direction)
        grouped_stops.setdefault(group_key, []).append(stop_obj)
        if stop_id:
            stop_lookup[stop_id] = {
                "uid": uid,
                "name": stop_name,
                "direction": direction,
                "sequence": seq,
                "route_name": rec["name"],
                "sub_route_name": rec["sub_name"],
            }

    stop_entries: list[dict[str, Any]] = []
    for (rname, srname, direction), st_list in grouped_stops.items():
        st_list.sort(key=lambda s: (s.get("StopSequence", 0), s["StopName"]["Zh_tw"]))
        stop_entries.append(
            _make_tdx_stop_of_route_entry(rname, direction, st_list, sub_route_name=srname)
        )

    route_entries: list[dict[str, Any]] = []
    seen_route_pairs: set[tuple[str, str, str]] = set()
    for rec in route_records:
        key = (rec["name"], rec["departure"], rec["destination"])
        if key in seen_route_pairs:
            continue
        seen_route_pairs.add(key)
        route_entries.append(
            _make_tdx_route_entry(
                rec["name"],
                departure=rec["departure"],
                destination=rec["destination"],
            )
        )

    return route_entries, stop_entries, stop_lookup


def _extract_taipei_estimates_for_route(
    payload: Any,
    route_records: list[dict[str, Any]],
    stop_lookup: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """從 GetEstimateTime.gz 僅抽取出目標路線之即時到站資料並補齊站名與真實方向。"""
    items = payload.get("BusInfo") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not route_records:
        return []

    rec_by_rid = {str(r["id"]): r for r in route_records}
    target_rids = set(rec_by_rid.keys())

    eta_entries: list[dict[str, Any]] = []
    for est in items:
        if not isinstance(est, dict):
            continue
        rid = str(est.get("RouteID") if est.get("RouteID") is not None else est.get("routeid") or "").strip()
        if rid not in target_rids:
            continue
        rec = rec_by_rid[rid]
        stop_id = str(est.get("StopID") if est.get("StopID") is not None else est.get("stopid") or "").strip()
        st_info = stop_lookup.get(stop_id)
        if not st_info:
            continue

        # 雙北 GetEstimateTime 的 GoBack 在未發車／末班已過時常為 '2'/'3'，優先信任 GetStop 的真實方向
        est_gb = _safe_int(est.get("GoBack") if est.get("GoBack") is not None else est.get("goback"), default=None)
        direction = st_info["direction"] if st_info["direction"] in (0, 1) else (est_gb if est_gb in (0, 1) else 0)

        raw_est = est.get("EstimateTime") if "EstimateTime" in est else est.get("estimatetime")
        status_code, est_sec = _map_taipei_estimate_value(raw_est)

        eta_entries.append(
            _make_tdx_eta_entry(
                rec["name"],
                st_info["name"],
                direction,
                stop_uid=st_info["uid"],
                stop_sequence=st_info["sequence"],
                stop_status=status_code,
                estimate_seconds=est_sec,
                sub_route_name=st_info["sub_route_name"],
            )
        )

    return eta_entries


async def _get_taipei_route_index(session: aiohttp.ClientSession) -> dict[str, list[dict[str, Any]]]:
    cached = _ROUTE_INDEX_CACHE.get("Taipei")
    now = time.monotonic()
    if cached and now < cached[0]:
        return cached[1]
    payload = await _fetch_json_gz(session, _TPE_ROUTE_GZ_URL)
    index = _parse_taipei_route_index(payload)
    if index:
        _ROUTE_INDEX_CACHE["Taipei"] = (now + FALLBACK_ROUTE_INDEX_TTL_SECONDS, index)
    return index


async def _query_taipei_bus(
    session: aiohttp.ClientSession,
    city_code: str,
    route: str,
    *,
    need_estimates: bool,
) -> dict[str, Any]:
    portal_name, portal_url = get_official_bus_portal(city_code, route)
    route_index = await _get_taipei_route_index(session)
    matched = _match_route_records(route_index, route)

    # 若為新北市專屬路線且不在雙北共同包，嘗試新北市公開路線索引確認（僅回傳路線方向或依站牌提示）
    if not matched and city_code == "NewTaipei":
        ntpc_cached = _ROUTE_INDEX_CACHE.get("NewTaipei_extra")
        now = time.monotonic()
        if ntpc_cached and now < ntpc_cached[0]:
            ntpc_index = ntpc_cached[1]
        else:
            st, ntpc_routes = await _fetch_json(session, _NTPC_ROUTE_API_URL)
            ntpc_index = _parse_taipei_route_index(ntpc_routes) if st == 200 else {}
            if ntpc_index:
                _ROUTE_INDEX_CACHE["NewTaipei_extra"] = (now + FALLBACK_ROUTE_INDEX_TTL_SECONDS, ntpc_index)
        ntpc_matched = _match_route_records(ntpc_index, route)
        if ntpc_matched:
            # 嘗試查詢新北市開放資料站牌／預估分頁（過濾該路線 ID）
            target_rids = {str(r["id"]) for r in ntpc_matched}
            stop_rows: list[dict[str, Any]] = []
            for page in range(5):
                st_s, rows = await _fetch_json(session, f"{_NTPC_STOP_API_BASE}?page={page}&size=2000")
                if st_s != 200 or not isinstance(rows, list) or not rows:
                    break
                stop_rows.extend(r for r in rows if isinstance(r, dict) and str(r.get("routeid") or "") in target_rids)
                if len(rows) < 2000:
                    break
            route_entries, stop_entries, stop_lookup = _extract_taipei_stops_for_route(stop_rows, ntpc_matched)
            if stop_entries:
                eta_entries: list[dict[str, Any]] = []
                if need_estimates:
                    est_rows: list[dict[str, Any]] = []
                    for page in range(10):
                        st_e, rows = await _fetch_json(session, f"{_NTPC_EST_API_BASE}?page={page}&size=2000")
                        if st_e != 200 or not isinstance(rows, list) or not rows:
                            break
                        est_rows.extend(r for r in rows if isinstance(r, dict) and str(r.get("routeid") or "") in target_rids)
                        if len(rows) < 2000:
                            break
                    eta_entries = _extract_taipei_estimates_for_route(est_rows, ntpc_matched, stop_lookup)
                return {
                    "ok": bool(eta_entries) if need_estimates else True,
                    "source_name": portal_name,
                    "official_url": portal_url,
                    "routes": route_entries,
                    "stops": stop_entries,
                    "estimates": eta_entries,
                    "error": None if (not need_estimates or eta_entries) else "新北市即時預估資料未涵蓋此路線",
                }

    if not matched:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"找不到「{route}」的路線資料",
        }

    cache_key = ("Taipei", _norm_text(route))
    now = time.monotonic()
    cached_stops = _lru_get(_FALLBACK_STOPS_CACHE, cache_key, ttl_check=now)
    stop_lookup: dict[str, dict[str, Any]] = {}

    if cached_stops is not None:
        _exp, route_entries, stop_entries = cached_stops[0], cached_stops[1], cached_stops[2]
        # 從 stop_entries 重建 stop_lookup
        for sr in stop_entries:
            d_val = sr.get("Direction", 0)
            rname = sr["RouteName"]["Zh_tw"]
            srname = sr["SubRouteName"]["Zh_tw"]
            for s in sr.get("Stops") or []:
                sid = str(s.get("StopID") or "").strip()
                if sid:
                    stop_lookup[sid] = {
                        "uid": s["StopUID"],
                        "name": s["StopName"]["Zh_tw"],
                        "direction": d_val,
                        "sequence": s["StopSequence"],
                        "route_name": rname,
                        "sub_route_name": srname,
                    }
    else:
        stop_payload = await _fetch_json_gz(session, _TPE_STOP_GZ_URL)
        route_entries, stop_entries, stop_lookup = _extract_taipei_stops_for_route(stop_payload, matched)
        del stop_payload
        if stop_entries:
            _lru_set(_FALLBACK_STOPS_CACHE, cache_key, (now + FALLBACK_STOPS_TTL_SECONDS, route_entries, stop_entries))

    if not stop_entries:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": route_entries,
            "stops": [],
            "estimates": [],
            "error": f"找不到「{route}」的站牌資料",
        }

    if not need_estimates:
        return {
            "ok": True,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": route_entries,
            "stops": stop_entries,
            "estimates": [],
            "error": None,
        }

    est_cached = _lru_get(_FALLBACK_EST_CACHE, cache_key, ttl_check=now)
    if est_cached is not None:
        eta_entries = est_cached[1]
    else:
        est_payload = await _fetch_json_gz(session, _TPE_EST_GZ_URL)
        eta_entries = _extract_taipei_estimates_for_route(est_payload, matched, stop_lookup)
        del est_payload
        if eta_entries:
            _lru_set(_FALLBACK_EST_CACHE, cache_key, (now + FALLBACK_ESTIMATE_TTL_SECONDS, eta_entries))

    return {
        "ok": bool(eta_entries),
        "source_name": portal_name,
        "official_url": portal_url,
        "routes": route_entries,
        "stops": stop_entries,
        "estimates": eta_entries,
        "error": None if eta_entries else f"查無「{route}」即時到站資料",
    }


# ==============================================================================
# 2. 桃園公車動態轉接器（Taoyuan GraphQL）
# ==============================================================================
_TY_GRAPHQL_URL = "https://ebus.tycg.gov.tw/ebus/graphql"
_TY_ROUTES_QUERY = '{ routes(lang: "zh") { edges { node { id name departure destination } } } }'
_TY_ROUTE_DETAIL_QUERY = """
query QUERY_ESTIMATE_TIMES($routeId: Int!, $lang: String!) {
  route(xno: $routeId, lang: $lang) {
    id
    name
    departure
    destination
    estimateTimes {
      edges {
        node {
          id
          goBack
          etas {
            busId
            etaTime
            isLast
          }
        }
      }
    }
    stations {
      edges {
        node {
          id
          name
        }
      }
    }
  }
}
"""


def _parse_taoyuan_route_index(payload: Any) -> dict[str, list[dict[str, Any]]]:
    edges = (
        payload.get("data", {}).get("routes", {}).get("edges", [])
        if isinstance(payload, dict)
        else []
    )
    index: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if not isinstance(node, dict):
            continue
        rid = str(node.get("id") or "").strip()
        name = str(node.get("name") or "").strip()
        if not rid or not name:
            continue
        rec = {
            "id": rid,
            "name": name,
            "departure": str(node.get("departure") or "").strip(),
            "destination": str(node.get("destination") or "").strip(),
        }
        index.setdefault(_norm_text(name), []).append(rec)
    return index


def _parse_taoyuan_route_detail(
    route_node: dict[str, Any],
    fallback_name: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """將桃園 GraphQL 單一路線回傳轉換為標準 TDX Route / StopOfRoute / ETA。"""
    route_name = str(route_node.get("name") or fallback_name).strip()
    departure = str(route_node.get("departure") or "").strip()
    destination = str(route_node.get("destination") or "").strip()
    route_entries = [_make_tdx_route_entry(route_name, departure=departure, destination=destination)]

    station_edges = (route_node.get("stations") or {}).get("edges") or []
    station_names: dict[str, str] = {}
    for edge in station_edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if not isinstance(node, dict):
            continue
        sid = str(node.get("id") or "").strip()
        sname = str(node.get("name") or "").strip()
        if sid and sname:
            station_names[sid] = sname

    est_edges = (route_node.get("estimateTimes") or {}).get("edges") or []
    raw_gbs = {
        _safe_int((e.get("node") or {}).get("goBack"), default=None)
        for e in est_edges
        if isinstance(e, dict) and isinstance(e.get("node"), dict)
    }
    # 桃園通常使用 goBack 1=去程, 2=返程；若出現 0/1 制則維持 0/1
    one_based = 0 not in raw_gbs and (1 in raw_gbs or 2 in raw_gbs)

    stops_by_dir: dict[int, list[dict[str, Any]]] = {}
    eta_entries: list[dict[str, Any]] = []
    seq_counter: dict[int, int] = {}

    for edge in est_edges:
        node = edge.get("node") if isinstance(edge, dict) else None
        if not isinstance(node, dict):
            continue
        sid = str(node.get("id") or "").strip()
        gb = _safe_int(node.get("goBack"), default=None)
        if one_based:
            direction = 0 if gb == 1 else (1 if gb == 2 else 0)
        else:
            direction = gb if gb in (0, 1) else 0

        seq_counter[direction] = seq_counter.get(direction, 0) + 1
        seq = seq_counter[direction]
        stop_name = station_names.get(sid) or f"站牌 {sid}"
        stop_uid = f"TY-{route_node.get('id') or route_name}-{direction}-{sid or seq}"

        stops_by_dir.setdefault(direction, []).append({
            "StopUID": stop_uid,
            "StopID": sid,
            "StopName": {"Zh_tw": stop_name},
            "StopSequence": seq,
        })

        etas = node.get("etas") if isinstance(node.get("etas"), list) else []
        best_min: int | None = None
        best_plate = ""
        for eta in etas:
            if not isinstance(eta, dict):
                continue
            eta_min = _safe_int(eta.get("etaTime"), default=None)
            if eta_min is None or eta_min < 0:
                continue
            if best_min is None or eta_min < best_min:
                best_min = eta_min
                best_plate = str(eta.get("busId") or "").strip()

        if best_min is not None:
            # 桃園 GraphQL etaTime 單位為「分鐘」，換算為 TDX 標準秒數
            eta_entries.append(
                _make_tdx_eta_entry(
                    route_name,
                    stop_name,
                    direction,
                    stop_uid=stop_uid,
                    stop_sequence=seq,
                    stop_status=0,
                    estimate_seconds=best_min * 60,
                    plate=best_plate,
                )
            )
        else:
            eta_entries.append(
                _make_tdx_eta_entry(
                    route_name,
                    stop_name,
                    direction,
                    stop_uid=stop_uid,
                    stop_sequence=seq,
                    stop_status=1,
                    estimate_seconds=None,
                    plate="",
                )
            )

    stop_entries = [
        _make_tdx_stop_of_route_entry(route_name, d_int, st_list)
        for d_int, st_list in sorted(stops_by_dir.items())
    ]
    return route_entries, stop_entries, eta_entries


async def _query_taoyuan_bus(
    session: aiohttp.ClientSession,
    route: str,
    *,
    need_estimates: bool,
) -> dict[str, Any]:
    portal_name, portal_url = get_official_bus_portal("Taoyuan", route)
    now = time.monotonic()
    cached = _ROUTE_INDEX_CACHE.get("Taoyuan")
    if cached and now < cached[0]:
        route_index = cached[1]
    else:
        st, payload = await _fetch_json(session, _TY_GRAPHQL_URL, method="POST", json_body={"query": _TY_ROUTES_QUERY})
        if st != 200:
            return {
                "ok": False,
                "source_name": portal_name,
                "official_url": portal_url,
                "routes": [],
                "stops": [],
                "estimates": [],
                "error": f"桃園公車端點回應 HTTP {st}",
            }
        route_index = _parse_taoyuan_route_index(payload)
        if route_index:
            _ROUTE_INDEX_CACHE["Taoyuan"] = (now + FALLBACK_ROUTE_INDEX_TTL_SECONDS, route_index)

    matched = _match_route_records(route_index, route)
    if not matched:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"桃園公車查無「{route}」路線",
        }

    xno = _safe_int(matched[0]["id"], default=None)
    if xno is None:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": "桃園公車路線代碼格式無效",
        }

    st2, detail_payload = await _fetch_json(
        session,
        _TY_GRAPHQL_URL,
        method="POST",
        json_body={"query": _TY_ROUTE_DETAIL_QUERY, "variables": {"routeId": xno, "lang": "zh"}},
    )
    if st2 != 200 or not isinstance(detail_payload, dict):
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"桃園公車明細查詢失敗（HTTP {st2}）",
        }

    route_node = (detail_payload.get("data") or {}).get("route")
    if not isinstance(route_node, dict):
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"桃園公車查無「{route}」明細資料",
        }

    route_entries, stop_entries, eta_entries = _parse_taoyuan_route_detail(route_node, matched[0]["name"])
    ok = bool(eta_entries) if need_estimates else bool(stop_entries)
    return {
        "ok": ok,
        "source_name": portal_name,
        "official_url": portal_url,
        "routes": route_entries,
        "stops": stop_entries,
        "estimates": eta_entries,
        "error": None if ok else f"桃園公車查無「{route}」資料",
    }


# ==============================================================================
# 3. 大臺南公車轉接器（Tainan 2384）
# ==============================================================================
_TN_PATH_LIST_URL = "https://2384.tainan.gov.tw/NewTNBusAPI_V2/API/PathListV2.ashx?Lang=cht"
_TN_ROUTE_INFO_URL = "https://2384.tainan.gov.tw/IMP/jsp/rwd_api/ajax_routeinfo.jsp"
_TN_PATH_ATTR_URL = "https://2384.tainan.gov.tw/IMP/jsp/rwd_api/ajax_routeinfo_pathattr.jsp"


def _parse_tainan_route_index(payload: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(payload, list):
        return {}
    index: dict[str, list[dict[str, Any]]] = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "").strip()
        raw_name = str(row.get("name") or "").strip()
        if not rid or not raw_name:
            continue
        clean_name = _ROUTE_PAREN_RE.sub("", raw_name).strip()
        if clean_name.endswith("路") and len(clean_name) > 1 and any(ch.isdigit() for ch in clean_name):
            clean_name = clean_name[:-1].strip()
        rec = {
            "id": rid,
            "name": clean_name or raw_name,
            "raw_name": raw_name,
            "departure": str(row.get("Dept") or "").strip(),
            "destination": str(row.get("Dest") or "").strip(),
        }
        index.setdefault(_norm_text(raw_name), []).append(rec)
        if clean_name and _norm_text(clean_name) != _norm_text(raw_name):
            index.setdefault(_norm_text(clean_name), []).append(rec)
    return index


def _parse_tainan_stop_status(status_text: str, info_id: str | None = None) -> tuple[int | None, int | None]:
    """解析臺南 stopStatus / stopInfo 與 infoId 為 TDX (StopStatus, EstimateTime 秒數)。"""
    text = str(status_text or "").strip()
    if "進站" in text or "將到" in text:
        return 0, 0
    m = _MINUTE_TEXT_RE.search(text)
    if m:
        mins = _safe_int(m.group(1), default=None)
        if mins is not None and mins >= 0:
            return 0, mins * 60
    if "交管" in text or info_id == "-2":
        return 2, None
    if "末班" in text or info_id == "-3":
        return 3, None
    if "未營運" in text or info_id == "-4":
        return 4, None
    if "尚未發車" in text or "未發車" in text or info_id == "-1":
        return 1, None
    if info_id is not None:
        sec_or_min = _safe_int(info_id, default=None)
        if sec_or_min is not None and sec_or_min >= 0:
            return 0, sec_or_min * 60
    return 1, None


def _parse_tainan_route_detail(
    route_rec: dict[str, Any],
    info_payload: Any,
    attr_payload: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(info_payload, dict) or not info_payload.get("result"):
        return [], [], []

    route_name = route_rec["name"]
    go_dest = str(info_payload.get("Go") or route_rec.get("destination") or "").strip()
    back_dest = str(info_payload.get("Back") or route_rec.get("departure") or "").strip()
    route_entries = [_make_tdx_route_entry(route_name, departure=back_dest, destination=go_dest)]

    attr_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(attr_payload, dict) and isinstance(attr_payload.get("data"), list):
        for item in attr_payload["data"]:
            if isinstance(item, dict) and item.get("id") is not None:
                attr_by_id[str(item["id"])] = item

    stops_by_dir: dict[int, list[dict[str, Any]]] = {}
    eta_entries: list[dict[str, Any]] = []
    seen_stop_uid: set[tuple[int, str]] = set()

    for row in info_payload.get("data") or []:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("id") or "").strip()
        sname = str(row.get("name") or "").strip() or "未知站牌"
        d_raw = _safe_int(row.get("stop_type"), default=0)
        direction = d_raw if d_raw in (0, 1) else 0
        seq = _safe_int(row.get("stopSeq"), default=0) or 0
        uid = f"TN-{route_rec['id']}-{direction}-{sid or seq}"
        if (direction, uid) not in seen_stop_uid:
            seen_stop_uid.add((direction, uid))
            stops_by_dir.setdefault(direction, []).append({
                "StopUID": uid,
                "StopID": sid,
                "StopName": {"Zh_tw": sname},
                "StopSequence": seq,
            })

        attr = attr_by_id.get(sid) or {}
        raw_status_text = str(row.get("stopStatus") or attr.get("stopInfo") or "").strip()
        info_id = str(attr.get("infoId")) if attr.get("infoId") is not None else None
        status_code, est_sec = _parse_tainan_stop_status(raw_status_text, info_id)
        raw_plate = str(row.get("busNo") or attr.get("carNo") or "").strip()
        plate = "" if raw_plate in ("", "-1") else raw_plate

        eta_entries.append(
            _make_tdx_eta_entry(
                route_name,
                sname,
                direction,
                stop_uid=uid,
                stop_sequence=seq,
                stop_status=status_code,
                estimate_seconds=est_sec,
                plate=plate,
            )
        )

    stop_entries = [
        _make_tdx_stop_of_route_entry(route_name, d_int, sorted(st_list, key=lambda s: s["StopSequence"]))
        for d_int, st_list in sorted(stops_by_dir.items())
    ]
    return route_entries, stop_entries, eta_entries


async def _query_tainan_bus(
    session: aiohttp.ClientSession,
    route: str,
    *,
    need_estimates: bool,
) -> dict[str, Any]:
    portal_name, portal_url = get_official_bus_portal("Tainan", route)
    now = time.monotonic()
    cached = _ROUTE_INDEX_CACHE.get("Tainan")
    if cached and now < cached[0]:
        route_index = cached[1]
    else:
        st, payload = await _fetch_json(session, _TN_PATH_LIST_URL)
        if st != 200:
            return {
                "ok": False,
                "source_name": portal_name,
                "official_url": portal_url,
                "routes": [],
                "stops": [],
                "estimates": [],
                "error": f"大臺南公車端點回應 HTTP {st}",
            }
        route_index = _parse_tainan_route_index(payload)
        if route_index:
            _ROUTE_INDEX_CACHE["Tainan"] = (now + FALLBACK_ROUTE_INDEX_TTL_SECONDS, route_index)

    matched = _match_route_records(route_index, route)
    if not matched:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"大臺南公車查無「{route}」路線",
        }

    rec = matched[0]
    path_id = quote(str(rec["id"]), safe="")
    st_info, info_payload = await _fetch_json(session, f"{_TN_ROUTE_INFO_URL}?prj=tn&id={path_id}&Lang=cht")
    if st_info != 200:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"大臺南公車明細查詢失敗（HTTP {st_info}）",
        }

    attr_payload = None
    if need_estimates:
        try:
            st_attr, raw_attr = await _fetch_json(session, f"{_TN_PATH_ATTR_URL}?prj=tn&id={path_id}&Lang=cht")
            if st_attr == 200:
                attr_payload = raw_attr
        except Exception:
            attr_payload = None

    route_entries, stop_entries, eta_entries = _parse_tainan_route_detail(rec, info_payload, attr_payload)
    ok = bool(eta_entries) if need_estimates else bool(stop_entries)
    return {
        "ok": ok,
        "source_name": portal_name,
        "official_url": portal_url,
        "routes": route_entries,
        "stops": stop_entries,
        "estimates": eta_entries,
        "error": None if ok else f"大臺南公車查無「{route}」資料",
    }


# ==============================================================================
# 4. 高雄 iBus 與臺中公車動態轉接器（xmlbus / 安全降級）
# ==============================================================================
_KH_ROUTE_URL = "https://ibus.tbkc.gov.tw/xmlbus/StaticData/GetRoute.json"
_KH_STOP_URL = "https://ibus.tbkc.gov.tw/xmlbus/StaticData/GetStop.json"
_KH_EST_URL = "https://ibus.tbkc.gov.tw/xmlbus/GetEstimateTime.json"


def _parse_xmlbus_rows(raw_text: str, tag_names: tuple[str, ...]) -> list[dict[str, Any]]:
    """支援 JSON 或 XML 屬性／子節點解析 xmlbus 資料列。"""
    text = raw_text.strip()
    if not text:
        return []
    if text.startswith("{") or text.startswith("["):
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [r for r in parsed if isinstance(r, dict)]
        if isinstance(parsed, dict):
            for k in ("BusInfo", "Routes", "Stops", "EstimateTimes", "data"):
                val = parsed.get(k)
                if isinstance(val, list):
                    return [r for r in val if isinstance(r, dict)]
        return []

    root = ET.fromstring(text)
    rows: list[dict[str, Any]] = []
    for elem in root.iter():
        local_tag = elem.tag.split("}")[-1]
        if local_tag in tag_names:
            row = dict(elem.attrib)
            for child in elem:
                c_tag = child.tag.split("}")[-1]
                if child.text is not None and c_tag not in row:
                    row[c_tag] = child.text.strip()
            if row:
                rows.append(row)
    return rows


def _parse_kaohsiung_route_index(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rid = str(row.get("ID") or row.get("Id") or row.get("routeId") or "").strip()
        name = str(row.get("nameZh") or row.get("RouteName") or "").strip()
        if not rid or not name:
            continue
        rec = {
            "id": rid,
            "name": name,
            "departure": str(row.get("departureZh") or "").strip(),
            "destination": str(row.get("destinationZh") or "").strip(),
        }
        index.setdefault(_norm_text(name), []).append(rec)
    return index


def _normalize_one_based_direction(raw_gb: Any) -> int:
    gb = _safe_int(raw_gb, default=None)
    if gb == 1:
        return 0
    if gb == 2:
        return 1
    if gb in (0, 1):
        return gb
    return 0


def _parse_kaohsiung_stops_and_etas(
    route_rec: dict[str, Any],
    stop_rows: list[dict[str, Any]],
    est_rows: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rname = route_rec["name"]
    route_entries = [_make_tdx_route_entry(rname, departure=route_rec["departure"], destination=route_rec["destination"])]

    raw_gbs = {
        _safe_int(r.get("GoBack") if "GoBack" in r else r.get("goBack"), default=None)
        for r in stop_rows
        if isinstance(r, dict)
    }
    one_based = 0 not in raw_gbs and (1 in raw_gbs or 2 in raw_gbs)

    def _norm_dir(val: Any) -> int:
        if one_based:
            return _normalize_one_based_direction(val)
        d_int = _safe_int(val, default=0)
        return d_int if d_int in (0, 1) else 0

    stops_by_dir: dict[int, list[dict[str, Any]]] = {}
    stop_by_id: dict[str, dict[str, Any]] = {}
    for row in stop_rows:
        sid = str(row.get("StopID") or row.get("Id") or row.get("ID") or "").strip()
        sname = str(row.get("nameZh") or row.get("StopName") or "").strip() or "未知站牌"
        direction = _norm_dir(row.get("GoBack") if "GoBack" in row else row.get("goBack"))
        seq = _safe_int(row.get("seqNo") if "seqNo" in row else row.get("SeqNo"), default=0) or 0
        uid = f"KH-{route_rec['id']}-{direction}-{sid or seq}"
        stops_by_dir.setdefault(direction, []).append({
            "StopUID": uid,
            "StopID": sid,
            "StopName": {"Zh_tw": sname},
            "StopSequence": seq,
        })
        if sid:
            stop_by_id[sid] = {"uid": uid, "name": sname, "direction": direction, "sequence": seq}

    stop_entries = [
        _make_tdx_stop_of_route_entry(rname, d_int, sorted(st_list, key=lambda s: s["StopSequence"]))
        for d_int, st_list in sorted(stops_by_dir.items())
    ]

    eta_entries: list[dict[str, Any]] = []
    for row in est_rows or []:
        sid = str(row.get("StopID") or row.get("stopId") or "").strip()
        st_info = stop_by_id.get(sid)
        sname = str(row.get("StopName") or (st_info or {}).get("name") or "").strip()
        if not sname:
            continue
        direction = st_info["direction"] if st_info else _norm_dir(row.get("GoBack") if "GoBack" in row else row.get("goBack"))
        seq = st_info["sequence"] if st_info else _safe_int(row.get("seqNo"), default=None)
        uid = st_info["uid"] if st_info else f"KH-{route_rec['id']}-{direction}-{sid or sname}"
        raw_est = row.get("EstimateTime") if "EstimateTime" in row else row.get("comeTime")
        status_code, est_sec = _map_taipei_estimate_value(raw_est)
        raw_plate = str(row.get("PlateNumb") or row.get("carId") or row.get("BusID") or "").strip()
        plate = "" if raw_plate in ("", "-1") else raw_plate
        eta_entries.append(
            _make_tdx_eta_entry(
                rname,
                sname,
                direction,
                stop_uid=uid,
                stop_sequence=seq,
                stop_status=status_code,
                estimate_seconds=est_sec,
                plate=plate,
            )
        )

    return route_entries, stop_entries, eta_entries


async def _query_kaohsiung_bus(
    session: aiohttp.ClientSession,
    route: str,
    *,
    need_estimates: bool,
) -> dict[str, Any]:
    portal_name, portal_url = get_official_bus_portal("Kaohsiung", route)
    now = time.monotonic()
    cached = _ROUTE_INDEX_CACHE.get("Kaohsiung")
    if cached and now < cached[0]:
        route_index = cached[1]
    else:
        st, raw_bytes = await _fetch_bytes(session, _KH_ROUTE_URL, timeout_sec=5.0)
        if st != 200:
            return {
                "ok": False,
                "source_name": portal_name,
                "official_url": portal_url,
                "routes": [],
                "stops": [],
                "estimates": [],
                "error": f"高雄 iBus 端點回應 HTTP {st}",
            }
        rows = _parse_xmlbus_rows(raw_bytes.decode("utf-8", errors="replace"), ("Route", "BusInfo"))
        route_index = _parse_kaohsiung_route_index(rows)
        if route_index:
            _ROUTE_INDEX_CACHE["Kaohsiung"] = (now + FALLBACK_ROUTE_INDEX_TTL_SECONDS, route_index)

    matched = _match_route_records(route_index, route)
    if not matched:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"高雄 iBus 查無「{route}」路線",
        }

    rec = matched[0]
    rid = quote(str(rec["id"]), safe="")
    st_s, stop_bytes = await _fetch_bytes(session, f"{_KH_STOP_URL}?routeIds={rid}", timeout_sec=5.0)
    if st_s != 200:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"高雄 iBus 站牌查詢失敗（HTTP {st_s}）",
        }
    stop_rows = _parse_xmlbus_rows(stop_bytes.decode("utf-8", errors="replace"), ("Stop", "BusInfo"))

    est_rows: list[dict[str, Any]] = []
    if need_estimates:
        st_e, est_bytes = await _fetch_bytes(session, f"{_KH_EST_URL}?routeIds={rid}", timeout_sec=5.0)
        if st_e == 200:
            est_rows = _parse_xmlbus_rows(est_bytes.decode("utf-8", errors="replace"), ("EstimateTime", "BusInfo"))

    route_entries, stop_entries, eta_entries = _parse_kaohsiung_stops_and_etas(rec, stop_rows, est_rows)
    ok = bool(eta_entries) if need_estimates else bool(stop_entries)
    return {
        "ok": ok,
        "source_name": portal_name,
        "official_url": portal_url,
        "routes": route_entries,
        "stops": stop_entries,
        "estimates": eta_entries,
        "error": None if ok else f"高雄 iBus 查無「{route}」資料",
    }


_TC_XMLBUS_ROUTE_URL = "https://citybus.taichung.gov.tw/xmlbus4/GetRoute.xml"


async def _query_taichung_bus(
    session: aiohttp.ClientSession,
    route: str,
    *,
    need_estimates: bool,
) -> dict[str, Any]:
    """臺中公車轉接器：遵守機關存取規範，若端點回傳 403/非 200 立即安全降級至官方查詢連結。"""
    portal_name, portal_url = get_official_bus_portal("Taichung", route)
    st, _raw = await _fetch_bytes(session, _TC_XMLBUS_ROUTE_URL, timeout_sec=5.0)
    if st != 200:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": f"臺中公車直連端點暫未開放存取（HTTP {st}），請改由官方網站查詢。",
        }
    return {
        "ok": False,
        "source_name": portal_name,
        "official_url": portal_url,
        "routes": [],
        "stops": [],
        "estimates": [],
        "error": "臺中公車直連格式暫無可用資料，請改由官方網站查詢。",
    }


# ==============================================================================
# 對外統一非同步備援介面
# ==============================================================================
def _open_http_session() -> aiohttp.ClientSession:
    """建立具備完整憑證驗證的 aiohttp ClientSession（可於離線測試覆寫）。"""
    ssl_context = create_verified_ssl_context()
    return aiohttp.ClientSession(
        headers=_DEFAULT_HEADERS,
        connector=aiohttp.TCPConnector(ssl=ssl_context),
    )


async def _dispatch_fallback(city_code: str, route: str, *, need_estimates: bool) -> dict[str, Any]:
    portal_name, portal_url = get_official_bus_portal(city_code, route)
    if city_code not in SIX_MUNICIPALITY_CODES:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": "此縣市目前未提供直連備援來源，請使用官方公車動態網站查詢。",
        }

    try:
        async with _open_http_session() as session:
            if city_code in ("Taipei", "NewTaipei"):
                return await _query_taipei_bus(session, city_code, route, need_estimates=need_estimates)
            if city_code == "Taoyuan":
                return await _query_taoyuan_bus(session, route, need_estimates=need_estimates)
            if city_code == "Tainan":
                return await _query_tainan_bus(session, route, need_estimates=need_estimates)
            if city_code == "Kaohsiung":
                return await _query_kaohsiung_bus(session, route, need_estimates=need_estimates)
            if city_code == "Taichung":
                return await _query_taichung_bus(session, route, need_estimates=need_estimates)
    except Exception as exc:
        return {
            "ok": False,
            "source_name": portal_name,
            "official_url": portal_url,
            "routes": [],
            "stops": [],
            "estimates": [],
            "error": redact_secrets(f"{type(exc).__name__}: {exc}") or "地方公車備援端點連線失敗",
        }

    return {
        "ok": False,
        "source_name": portal_name,
        "official_url": portal_url,
        "routes": [],
        "stops": [],
        "estimates": [],
        "error": "不支援的備援縣市代碼",
    }


async def fetch_fallback_bus_stops(city_code: str, route: str) -> dict[str, Any]:
    """查詢六都地方政府官方公車備援之路線與站序資料。"""
    return await _dispatch_fallback(city_code, route, need_estimates=False)


async def fetch_fallback_bus_arrivals(city_code: str, route: str) -> dict[str, Any]:
    """查詢六都地方政府官方公車備援之路線、站序與即時預估到站資料。"""
    return await _dispatch_fallback(city_code, route, need_estimates=True)
