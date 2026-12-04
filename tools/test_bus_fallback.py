"""獨立離線單元測試：驗證台灣公車異質備援架構 (`services/bus_fallback.py`、`cogs/bus.py`、`cogs/ai_tools.py`)。

測試範圍（全程純離線 Mock，不發出真實網路請求、不修改資料庫）：
1. 全臺 22 縣市官方公車動態查詢入口覆蓋檢查
2. 六都轉接器解析驗證（雙北 gzipped JSON、桃園 GraphQL、臺南 2384、高雄 iBus JSON/XML、臺中 403 安全降級）
3. TDX 未設定金鑰時六都自動直連備援＋非六都互動導流按鈕卡片（且不騷擾 Bot Owner）
4. TDX 硬錯誤（429 / 503 / TimeoutError）2 分鐘熔斷冷卻與 `clear_bus_caches()` 重置
5. 積極雙查模式（TDX 回傳 200 [] 自動補查備援且不觸發熔斷）
6. 有界 Stale-While-Error 站序快取（128 筆上限淘汰＋24 小時過期沿用）
7. 錯誤訊息機密脫敏與 `/ai` 工具 `source` / `fallback_url` 透傳

執行方式：python tools/test_bus_fallback.py
"""
from __future__ import annotations

import asyncio
import gzip
import json
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import discord
from discord import ui

import cogs.bus as bus_mod
import services.bus_fallback as fb_mod
from cogs.ai_tools import AIToolContext, execute_ai_tool

PASS: list[str] = []
FAIL: list[str] = []


def check(cond: bool, name: str) -> None:
    (PASS if cond else FAIL).append(name)
    print(("✅ " if cond else "❌ ") + name)


def run_coro(coro):
    """輕量執行無真實網路 I/O 的測試 coroutine（相容 Windows 受限沙箱，不觸發事件迴圈 socketpair）。"""
    try:
        while True:
            yielded = coro.send(None)
            if yielded is not None:
                raise RuntimeError(f"測試 coroutine 意外等待非同步物件: {yielded!r}")
    except StopIteration as exc:
        return exc.value


class _FakeAsyncSession:
    """供純協程離線測試使用的假 aiohttp ClientSession 上下文管理員。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


def make_fake_bot(owner_id: int = 1) -> MagicMock:
    bot = MagicMock()
    bot.owner_id = owner_id
    bot.notify_owner_error = AsyncMock()
    bot.get_guild = MagicMock(return_value=None)
    return bot


def make_fake_interaction(user_id: int = 7) -> MagicMock:
    inter = MagicMock(spec=discord.Interaction)
    inter.user = SimpleNamespace(id=user_id, display_name="BusUser", bot=False)
    inter.guild = None
    inter.guild_id = None
    inter.channel = None
    inter.channel_id = 888
    inter.type = discord.InteractionType.modal_submit

    state = {"done": False, "sent": [], "edited": [], "followups": []}

    async def _defer(*, thinking=False, ephemeral=False):
        state["done"] = True

    async def _send_message(*args, **kwargs):
        state["done"] = True
        state["sent"].append(dict(kwargs))

    async def _edit_original_response(*args, **kwargs):
        state["edited"].append(dict(kwargs))

    async def _edit_message(*args, **kwargs):
        state["edited"].append(dict(kwargs))

    async def _followup_send(*args, **kwargs):
        state["followups"].append(dict(kwargs))

    inter.response = MagicMock()
    inter.response.is_done = MagicMock(side_effect=lambda: state["done"])
    inter.response.defer = AsyncMock(side_effect=_defer)
    inter.response.send_message = AsyncMock(side_effect=_send_message)
    inter.response.edit_message = AsyncMock(side_effect=_edit_message)
    inter.edit_original_response = AsyncMock(side_effect=_edit_original_response)
    inter.followup = MagicMock()
    inter.followup.send = AsyncMock(side_effect=_followup_send)
    inter._state_log = state
    return inter


def test_22_city_portals():
    print("\n--- [1] 全臺 22 縣市官方公車動態網站目錄驗證 ---")
    all_ok = True
    for city_name, city_code in bus_mod.TDX_CITY_OPTIONS:
        portal_name, portal_url = fb_mod.get_official_bus_portal(city_code)
        if not portal_name or not portal_url.startswith("https://"):
            all_ok = False
            print(f"  ❌ 缺少合法官方入口: {city_name} ({city_code}) -> {portal_name}, {portal_url}")
    check(
        all_ok and len(bus_mod.TDX_CITY_OPTIONS) == 22,
        "TDX_CITY_OPTIONS 全部 22 縣市皆具備有效中文系統名稱與 HTTPS 官方查詢網址",
    )


def test_municipal_parsers():
    print("\n--- [2] 六都地方轉接器解析與格式正規化驗證 ---")

    # 2.1 雙北 (GetRoute.gz + GetStop.gz + GetEstimateTime.gz)
    raw_tpe_routes = {
        "BusInfo": [
            {
                "Id": 16111,
                "nameZh": "307",
                "pathAttributeName": "307經西藏路",
                "departureZh": "板橋",
                "destinationZh": "撫遠街",
            },
            {
                "Id": 99999,
                "nameZh": "307區",
                "pathAttributeName": "307區間車",
                "departureZh": "板橋",
                "destinationZh": "臺北車站",
            },
        ]
    }
    raw_tpe_stops = {
        "BusInfo": [
            {"Id": 1001, "routeId": 16111, "nameZh": "板橋國中", "seqNo": 1, "goBack": "0"},
            {"Id": 1002, "routeId": 16111, "nameZh": "新北市政府(新府路)", "seqNo": 2, "goBack": "0"},
            {"Id": 1003, "routeId": 16111, "nameZh": "深丘里", "seqNo": 3, "goBack": "0"},
            {"Id": 1004, "routeId": 16111, "nameZh": "撫遠街", "seqNo": 1, "goBack": "1"},
            {"Id": 1005, "routeId": 16111, "nameZh": "停靠交管站", "seqNo": 2, "goBack": "1"},
            {"Id": 1006, "routeId": 16111, "nameZh": "末班已過站", "seqNo": 3, "goBack": "1"},
            {"Id": 1007, "routeId": 16111, "nameZh": "未營運站", "seqNo": 4, "goBack": "1"},
            {"Id": 9001, "routeId": 99999, "nameZh": "不應混入站", "seqNo": 1, "goBack": "0"},
        ]
    }
    raw_tpe_ests = {
        "BusInfo": [
            {"RouteID": 16111, "StopID": 1001, "EstimateTime": "0", "GoBack": "0"},
            {"RouteID": 16111, "StopID": 1002, "EstimateTime": "180", "GoBack": "0"},
            {"RouteID": 16111, "StopID": 1003, "EstimateTime": "-1", "GoBack": "3"},  # GoBack=3 應被 GetStop 修正為 0
            {"RouteID": 16111, "StopID": 1004, "EstimateTime": "300", "GoBack": "1"},
            {"RouteID": 16111, "StopID": 1005, "EstimateTime": "-2", "GoBack": "3"},
            {"RouteID": 16111, "StopID": 1006, "EstimateTime": "-3", "GoBack": "3"},
            {"RouteID": 16111, "StopID": 1007, "EstimateTime": "-4", "GoBack": "3"},
        ]
    }
    tpe_idx = fb_mod._parse_taipei_route_index(raw_tpe_routes)
    tpe_matched = fb_mod._match_route_records(tpe_idx, "307")
    tpe_r_entries, tpe_s_entries, tpe_lookup = fb_mod._extract_taipei_stops_for_route(raw_tpe_stops, tpe_matched)
    tpe_eta_entries = fb_mod._extract_taipei_estimates_for_route(raw_tpe_ests, tpe_matched, tpe_lookup)
    tpe_by_name = {e["StopName"]["Zh_tw"]: e for e in tpe_eta_entries}
    check(
        len(tpe_r_entries) == 1
        and len(tpe_s_entries) == 2
        and tpe_by_name["板橋國中"]["StopStatus"] == 0
        and tpe_by_name["板橋國中"]["EstimateTime"] == 0
        and tpe_by_name["新北市政府(新府路)"]["EstimateTime"] == 180
        and tpe_by_name["深丘里"]["Direction"] == 0
        and tpe_by_name["深丘里"]["StopStatus"] == 1
        and tpe_by_name["停靠交管站"]["Direction"] == 1
        and tpe_by_name["停靠交管站"]["StopStatus"] == 2
        and tpe_by_name["末班已過站"]["StopStatus"] == 3
        and tpe_by_name["未營運站"]["StopStatus"] == 4
        and "不應混入站" not in tpe_by_name,
        "雙北解析器正確篩選目標路線、依 GetStop 修正 GoBack=3 真實方向並映射 0/-1/-2/-3/-4 狀態",
    )

    # 2.2 桃園 GraphQL
    ty_route_node = {
        "id": "3010",
        "name": "1",
        "departure": "中壢",
        "destination": "桃園巨蛋",
        "stations": {
            "edges": [
                {"node": {"id": 501, "name": "中壢分局"}},
                {"node": {"id": 502, "name": "桃園火車站"}},
            ]
        },
        "estimateTimes": {
            "edges": [
                {"node": {"id": 501, "goBack": 1, "etas": [{"busId": "699-U7", "etaTime": 4, "isLast": False}]}},
                {"node": {"id": 502, "goBack": 2, "etas": []}},
            ]
        },
    }
    ty_r, ty_s, ty_e = fb_mod._parse_taoyuan_route_detail(ty_route_node, "1")
    check(
        len(ty_r) == 1
        and len(ty_s) == 2
        and ty_e[0]["Direction"] == 0
        and ty_e[0]["EstimateTime"] == 240
        and ty_e[0]["PlateNumb"] == "699-U7"
        and ty_e[1]["Direction"] == 1
        and ty_e[1]["StopStatus"] == 1
        and ty_e[1]["EstimateTime"] is None,
        "桃園 GraphQL 解析器正確將 goBack 1/2 轉為 0/1 並將 etaTime 分鐘換算為秒數",
    )

    # 2.3 臺南 2384
    tn_idx = fb_mod._parse_tainan_route_index([
        {"id": "2101", "name": "101路(原1路)", "Dept": "成大醫院", "Dest": "茄萣"},
    ])
    tn_matched = fb_mod._match_route_records(tn_idx, "101")
    tn_r, tn_s, tn_e = fb_mod._parse_tainan_route_detail(
        tn_matched[0],
        {
            "result": True,
            "Go": "茄萣",
            "Back": "成大醫院",
            "data": [
                {"id": 33316, "name": "成大醫院", "stopSeq": 1, "stop_type": "0", "stopStatus": "約 5 分", "busNo": "EAL-101"},
                {"id": 33317, "name": "臺南火車站", "stopSeq": 2, "stop_type": "0", "stopStatus": "進站中", "busNo": "EAL-102"},
                {"id": 33318, "name": "茄萣站", "stopSeq": 1, "stop_type": "1", "stopStatus": "末班已過", "busNo": "-1"},
            ],
        },
    )
    check(
        len(tn_matched) == 1
        and tn_matched[0]["name"] == "101"
        and len(tn_s) == 2
        and tn_e[0]["EstimateTime"] == 300
        and tn_e[0]["PlateNumb"] == "EAL-101"
        and tn_e[1]["EstimateTime"] == 0
        and tn_e[2]["Direction"] == 1
        and tn_e[2]["StopStatus"] == 3
        and tn_e[2]["PlateNumb"] == "",
        "臺南 2384 解析器正確比對『101路(原1路)』並解析分鐘／進站中／末班已過與車牌",
    )

    # 2.4 高雄 iBus (JSON + XML)
    kh_xml_stops = """<BusDynInfo><Stops>
        <Stop ID="S1" nameZh="高雄車站" GoBack="1" seqNo="1" />
        <Stop ID="S2" nameZh="美麗島站" GoBack="2" seqNo="1" />
    </Stops></BusDynInfo>"""
    kh_json_est = json.dumps([
        {"StopID": "S1", "EstimateTime": 120, "GoBack": 1, "PlateNumb": "KHH-100"},
        {"StopID": "S2", "EstimateTime": -1, "GoBack": 2, "PlateNumb": "-1"},
    ])
    kh_stop_rows = fb_mod._parse_xmlbus_rows(kh_xml_stops, ("Stop", "BusInfo"))
    kh_est_rows = fb_mod._parse_xmlbus_rows(kh_json_est, ("EstimateTime", "BusInfo"))
    kh_r, kh_s, kh_e = fb_mod._parse_kaohsiung_stops_and_etas(
        {"id": "100", "name": "100", "departure": "瑞豐站", "destination": "博愛路口"},
        kh_stop_rows,
        kh_est_rows,
    )
    check(
        len(kh_s) == 2
        and kh_e[0]["Direction"] == 0
        and kh_e[0]["EstimateTime"] == 120
        and kh_e[0]["PlateNumb"] == "KHH-100"
        and kh_e[1]["Direction"] == 1
        and kh_e[1]["StopStatus"] == 1,
        "高雄 iBus 解析器支援 XML 與 JSON 雙格式並正確將 1/2 方向正規化為 0/1",
    )

    # 2.5 雙北完整非同步管線（gzip 壓縮模擬）
    fb_mod.clear_bus_fallback_caches()
    gz_map = {
        fb_mod._TPE_ROUTE_GZ_URL: gzip.compress(json.dumps(raw_tpe_routes).encode("utf-8")),
        fb_mod._TPE_STOP_GZ_URL: gzip.compress(json.dumps(raw_tpe_stops).encode("utf-8")),
        fb_mod._TPE_EST_GZ_URL: gzip.compress(json.dumps(raw_tpe_ests).encode("utf-8")),
    }

    async def _fake_fetch_bytes(_session, url, **_kw):
        if url in gz_map:
            return 200, gz_map[url]
        return 404, b""

    with (
        patch.object(fb_mod, "_open_http_session", return_value=_FakeAsyncSession()),
        patch.object(fb_mod, "_fetch_bytes", side_effect=_fake_fetch_bytes),
    ):
        tpe_res = run_coro(fb_mod.fetch_fallback_bus_arrivals("Taipei", "307"))
    check(
        tpe_res["ok"] is True
        and tpe_res["source_name"] == "大臺北公車"
        and len(tpe_res["estimates"]) == 7,
        "大臺北公車非同步備援管線正常解壓 gzip 並產出標準 TDX 相容資料",
    )

    # 2.6 臺中 403 安全降級
    with (
        patch.object(fb_mod, "_open_http_session", return_value=_FakeAsyncSession()),
        patch.object(fb_mod, "_fetch_bytes", AsyncMock(return_value=(403, b"Forbidden"))),
    ):
        tc_res = run_coro(fb_mod.fetch_fallback_bus_arrivals("Taichung", "131"))
    check(
        tc_res["ok"] is False
        and tc_res["official_url"] == "https://citybus.taichung.gov.tw/ebus"
        and tc_res["source_name"] == "臺中公車動態",
        "臺中公車端點回傳 HTTP 403 時安全降級並附帶官方查詢網址",
    )


def test_failover_circuit_and_ui():
    print("\n--- [3] 熔斷器、積極雙查、Stale 快取與導流 UI 驗證 ---")
    bus_mod.clear_bus_caches()

    sample_fb_payload = {
        "ok": True,
        "source_name": "桃園公車動態",
        "official_url": "https://ebus.tycg.gov.tw/ebus",
        "routes": [fb_mod._make_tdx_route_entry("1", departure="中壢", destination="桃園巨蛋")],
        "stops": [
            fb_mod._make_tdx_stop_of_route_entry(
                "1",
                0,
                [{"StopUID": "TY-1", "StopID": "501", "StopName": {"Zh_tw": "中壢分局"}, "StopSequence": 1}],
            ),
            fb_mod._make_tdx_stop_of_route_entry(
                "1",
                1,
                [{"StopUID": "TY-2", "StopID": "502", "StopName": {"Zh_tw": "桃園火車站"}, "StopSequence": 1}],
            ),
        ],
        "estimates": [
            fb_mod._make_tdx_eta_entry("1", "中壢分局", 0, stop_uid="TY-1", stop_sequence=1, stop_status=0, estimate_seconds=120, plate="TY-777"),
            fb_mod._make_tdx_eta_entry("1", "桃園火車站", 1, stop_uid="TY-2", stop_sequence=1, stop_status=1, estimate_seconds=None),
        ],
        "error": None,
    }

    # 3.1 未設定 TDX 金鑰時：六都自動走備援成功（無「（備援）」字樣、不觸發 Owner 告警）
    bot = make_fake_bot()
    bus_cog = bus_mod.Bus(bot)
    inter_ty = make_fake_interaction()
    with (
        patch.dict(os.environ, {"TDX_CLIENT_ID": "", "TDX_CLIENT_SECRET": ""}),
        patch.object(bus_mod, "TDX_CLIENT_ID", None),
        patch.object(bus_mod, "TDX_CLIENT_SECRET", None),
        patch.object(bus_mod, "fetch_fallback_bus_arrivals", AsyncMock(return_value=sample_fb_payload)),
    ):
        run_coro(bus_cog.send_bus_result(inter_ty, "桃園市", "1", stop="中壢分局", city_code="Taoyuan"))

    edited_ty = inter_ty._state_log["edited"][-1]["view"]
    texts_ty = [it.content for it in edited_ty.walk_children() if isinstance(it, ui.TextDisplay)]
    full_ty = "\n".join(texts_ty)
    check(
        "資料來源：桃園公車動態" in full_ty
        and "（備援）" not in full_ty
        and "約 2 分鐘" in full_ty
        and bot.notify_owner_error.call_count == 0,
        "未設定 TDX 金鑰時六都自動走備援成功、顯示真實來源（無備援字樣）且不發送 Owner 告警",
    )

    # 3.2 非六都於無 TDX 金鑰 / TDX 異常時，渲染含 ButtonStyle.link 的互動導流卡片（不發 Owner 告警）
    bus_mod.clear_bus_caches()
    inter_hualien = make_fake_interaction()
    with (
        patch.dict(os.environ, {"TDX_CLIENT_ID": "", "TDX_CLIENT_SECRET": ""}),
        patch.object(bus_mod, "TDX_CLIENT_ID", None),
        patch.object(bus_mod, "TDX_CLIENT_SECRET", None),
    ):
        run_coro(bus_cog.send_bus_stop_picker(inter_hualien, "花蓮縣", "HualienCounty", "301"))

    hl_view = inter_hualien._state_log["edited"][-1]["view"]
    hl_btns = [it for it in hl_view.walk_children() if isinstance(it, ui.Button)]
    hl_texts = "\n".join(it.content for it in hl_view.walk_children() if isinstance(it, ui.TextDisplay))
    check(
        isinstance(hl_view, ui.LayoutView)
        and hl_view.has_components_v2() is True
        and bool(hl_view.to_components())
        and len(hl_btns) == 1
        and hl_btns[0].style == discord.ButtonStyle.link
        and hl_btns[0].url == "https://www.taiwanbus.tw/eBUSPage/Default.aspx"
        and "花蓮交通 e 點通" in hl_texts
        and bot.notify_owner_error.call_count == 0,
        "非六都於 TDX 不可用時就地渲染含 ButtonStyle.link 官方導流按鈕的 Components V2 卡片",
    )

    # 3.3 TDX 硬錯誤（HTTP 429 / TimeoutError）觸發 2 分鐘熔斷冷卻，冷卻內不重複打 TDX，clear_bus_caches() 後恢復
    bus_mod.clear_bus_caches()
    tdx_eta_mock = AsyncMock(side_effect=[
        (429, "Rate limit exceeded"),
        (200, [{"RouteName": {"Zh_tw": "1"}, "StopName": {"Zh_tw": "中壢分局"}, "Direction": 0, "StopStatus": 0, "EstimateTime": 60}]),
    ])
    fb_arr_mock = AsyncMock(return_value=sample_fb_payload)
    with (
        patch.object(bus_mod, "fetch_bus_estimates", tdx_eta_mock),
        patch.object(bus_mod, "fetch_bus_routes", AsyncMock(return_value=(200, []))),
        patch.object(bus_mod, "fetch_bus_stops", AsyncMock(return_value=(200, []))),
        patch.object(bus_mod, "fetch_fallback_bus_arrivals", fb_arr_mock),
    ):
        r1 = run_coro(bus_mod.query_bus_arrivals("Taoyuan", "1"))
        circuit_after_429 = bus_mod.is_tdx_circuit_open()
        r2 = run_coro(bus_mod.query_bus_arrivals("Taoyuan", "1"))
        calls_during_cooldown = tdx_eta_mock.call_count

        bus_mod.clear_bus_caches()
        circuit_after_clear = bus_mod.is_tdx_circuit_open()
        r3 = run_coro(bus_mod.query_bus_arrivals("Taoyuan", "1"))
        calls_after_clear = tdx_eta_mock.call_count

    check(
        r1["ok"] is True
        and r1["source"] == "桃園公車動態"
        and circuit_after_429 is True
        and r2["ok"] is True
        and calls_during_cooldown == 1
        and circuit_after_clear is False
        and r3["ok"] is True
        and r3["source"] == "交通部 TDX"
        and calls_after_clear == 2,
        "TDX HTTP 429 啟動 2 分鐘熔斷冷卻期間直走備援不卡 TDX，clear_bus_caches() 後恢復 TDX",
    )

    # 3.4 積極雙查模式：TDX 回傳 200 [] 時自動補查備援且不觸發熔斷
    bus_mod.clear_bus_caches()
    empty_then_ok = AsyncMock(side_effect=[
        (200, []),
        (200, [{"RouteName": {"Zh_tw": "1"}, "StopName": {"Zh_tw": "中壢分局"}, "Direction": 0, "StopStatus": 0, "EstimateTime": 90}]),
    ])
    with (
        patch.object(bus_mod, "fetch_bus_estimates", empty_then_ok),
        patch.object(bus_mod, "fetch_bus_routes", AsyncMock(return_value=(200, []))),
        patch.object(bus_mod, "fetch_bus_stops", AsyncMock(return_value=(200, []))),
        patch.object(bus_mod, "fetch_fallback_bus_arrivals", AsyncMock(return_value=sample_fb_payload)),
    ):
        dual_1 = run_coro(bus_mod.query_bus_arrivals("Taoyuan", "1"))
        circuit_after_empty = bus_mod.is_tdx_circuit_open()
        dual_2 = run_coro(bus_mod.query_bus_arrivals("Taoyuan", "1"))
    check(
        dual_1["ok"] is True
        and dual_1["source"] == "桃園公車動態"
        and circuit_after_empty is False
        and dual_2["ok"] is True
        and dual_2["source"] == "交通部 TDX"
        and empty_then_ok.call_count == 2,
        "積極雙查：TDX 回傳 200 [] 時自動補查六都備援且不觸發熔斷，下次仍優先查詢 TDX",
    )

    # 3.5 有界快取（128 上限）＋ Stale-While-Error 過期容錯
    bus_mod.clear_bus_caches()
    for i in range(135):
        bus_mod._set_bounded_meta_cache(
            bus_mod._STOPS_META_CACHE,
            "Taipei",
            f"R{i}",
            [fb_mod._make_tdx_stop_of_route_entry(f"R{i}", 0, [{"StopUID": f"S{i}", "StopName": {"Zh_tw": f"站{i}"}, "StopSequence": 1}])],
        )
    bounded_ok = len(bus_mod._STOPS_META_CACHE) == 128 and ("Taipei", "r0") not in bus_mod._STOPS_META_CACHE

    # 將最後一筆設為新鮮過期但 Stale 有效
    stale_key = ("Taipei", "r134")
    _f, stale_until, stale_data = bus_mod._STOPS_META_CACHE[stale_key]
    bus_mod._STOPS_META_CACHE[stale_key] = (time.monotonic() - 10.0, stale_until, stale_data)
    with (
        patch.object(bus_mod, "fetch_bus_stops", AsyncMock(side_effect=asyncio.TimeoutError())),
        patch.object(bus_mod, "fetch_fallback_bus_stops", AsyncMock(return_value={"ok": False, "error": "timeout"})),
    ):
        stale_res = run_coro(bus_mod.query_bus_stops("Taipei", "R134"))
    check(
        bounded_ok and stale_res["ok"] is True and stale_res["count"] == 1 and stale_res["stops"][0]["name"] == "站134",
        "站序記憶體快取嚴格限制 128 筆上限並於 TDX 與備援雙斷線時啟用 24 小時 Stale-While-Error",
    )

    # 3.6 脫敏與 /ai 工具透傳 source / fallback_url
    bus_mod.clear_bus_caches()
    ctx = AIToolContext(
        bot=bot,
        user=SimpleNamespace(id=7, display_name="User"),
        guild=SimpleNamespace(id=1, name="G"),
        channel=SimpleNamespace(id=2, name="C"),
    )
    with (
        patch.object(bus_mod, "fetch_bus_estimates", AsyncMock(side_effect=RuntimeError("TDX boom"))),
        patch.object(bus_mod, "fetch_fallback_bus_arrivals", AsyncMock(return_value=sample_fb_payload)),
    ):
        ai_ok_raw = run_coro(
            execute_ai_tool(ctx, "get_external_info", {"service": "bus_eta", "city": "桃園", "route": "1"})
        )
    ai_ok = json.loads(ai_ok_raw)

    bus_mod.clear_bus_caches()
    with (
        patch.dict(os.environ, {"TDX_CLIENT_SECRET": "SECRET_VAL_XYZ"}),
        patch.object(bus_mod, "TDX_CLIENT_SECRET", bus_mod._INITIAL_TDX_CLIENT_SECRET),
        patch.object(bus_mod, "fetch_bus_estimates", AsyncMock(return_value=(503, "Bearer TOK_123 SECRET_VAL_XYZ"))),
        patch.object(bus_mod, "fetch_fallback_bus_arrivals", AsyncMock(return_value={"ok": False, "error": "403", "official_url": "https://citybus.taichung.gov.tw/ebus"})),
    ):
        ai_err_raw = run_coro(
            execute_ai_tool(ctx, "get_external_info", {"service": "bus_eta", "city": "台中", "route": "131"})
        )
    ai_err = json.loads(ai_err_raw)
    check(
        ai_ok["ok"] is True
        and ai_ok["source"] == "桃園公車動態"
        and ai_err["ok"] is False
        and ai_err["fallback_url"] == "https://citybus.taichung.gov.tw/ebus"
        and "SECRET_VAL_XYZ" not in ai_err["message"]
        and "TOK_123" not in ai_err["message"]
        and "[REDACTED]" in ai_err["message"],
        "AI 工具成功時透傳真實來源名稱、雙重失敗時保留 official_url 並徹底脫敏機密",
    )


def main():
    try:
        test_22_city_portals()
        test_municipal_parsers()
        test_failover_circuit_and_ui()
    finally:
        bus_mod.clear_bus_caches()

    print(f"\n共 {len(PASS) + len(FAIL)} 項測試：{len(PASS)} 通過，{len(FAIL)} 失敗")
    if FAIL:
        print("失敗項目：", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
