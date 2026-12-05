"""第 7 週單元測試：驗證 cogs/music.py 的面板拋棄機制與 Spotify 批次匯入流程（全程離線、用假物件）。

涵蓋項目：
1. 面板拋棄：結束後移除記錄、最終狀態含原因；下次播放建立「新」Container 而不是編輯舊的
2. 通知集中：播完／自動離開原因寫進面板，不另外發訊息
3. 匯入：第一首立刻播放、其餘分批依序加入、成功／失敗統計、截斷提示
4. Semaphore 並發上限、單首逾時只失敗該首
5. 取消：/stop、/leave、清佇列取消背景任務，已解析未加入的曲目丟棄，無殘留任務
6. 同伺服器重複匯入被擋、金鑰未設定／連結無效的友善提示
7. 匯入期間佇列暫空不會被當成播放結束

執行方式：python tools/test_music_import.py
"""
import sys

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

import asyncio
import os
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cogs.music as music_mod  # noqa: E402
from cogs.music import Music  # noqa: E402
from services.spotify import SpotifyClient, SpotifyFetchResult, SpotifyTrack  # noqa: E402

PASS, FAIL = [], []
GID = 1


def check(cond, name):
    (PASS if cond else FAIL).append(name)
    print(("✅ " if cond else "❌ ") + name)


class FakePlayer:
    def __init__(self):
        self.song_queue = deque()
        self.current = None
        self.paused = False
        self.connected = True
        self.loop_mode = "off"
        self.end_intent = None
        self.volume = 100
        self.position = 0
        self.home_channel = None
        self.channel = None
        self.guild = SimpleNamespace(id=GID)
        self.played = []

    @property
    def playing(self):
        return self.current is not None and not self.paused

    async def play(self, track):
        self.current = track
        self.played.append(track)


def fake_track(name, **kw):
    defaults = {
        "title": name,
        "uri": f"https://x/{name}",
        "author": "A",
        "length": 200000,
        "is_stream": False,
        "is_seekable": True,
        "artwork": None,
        "source": "youtube",
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def make_cog(player):
    bot = MagicMock()
    guild = SimpleNamespace(id=GID, voice_client=player)
    bot.get_guild = lambda gid: guild if gid == GID else None
    bot.user = SimpleNamespace(id=999)
    bot.notify_owner_error = AsyncMock()
    cog = Music(bot)
    cog._sync_panel = AsyncMock()  # 匯入邏輯測試不關心 Discord 實際 edit
    cog.panel_messages[GID] = (10, 20)
    return cog


def make_interaction():
    it = MagicMock()
    it.guild = SimpleNamespace(id=GID)
    it.user = SimpleNamespace(id=7, display_name="測試者")
    it.delete_original_response = AsyncMock()
    it.followup.send = AsyncMock()
    it.response.defer = AsyncMock()
    it.response.send_message = AsyncMock()
    it.response.is_done = MagicMock(return_value=False)
    return it


def make_tracks(n):
    return [SpotifyTrack(title=f"歌{i}", artist=f"手{i}", duration_ms=1000) for i in range(n)]


def patch_fetch(cog, n, truncated=False, skipped=0):
    cog.spotify = MagicMock()
    cog.spotify.enabled = True
    cog.spotify.fetch_tracks = AsyncMock(return_value=SpotifyFetchResult("playlist", make_tracks(n), truncated, skipped))
    cog.spotify.close = AsyncMock()


async def wait_task(cog):
    task = cog._import_tasks.get(GID)
    if task:
        await asyncio.wait_for(asyncio.shield(task), timeout=10)


# ---------- 測試 1、2：面板拋棄 ----------
async def test_panel_abandon():
    print("\n--- 測試 1/2: 面板拋棄與通知集中 ---")
    player = FakePlayer()
    player.current = fake_track("now")
    bot = MagicMock()
    guild = SimpleNamespace(id=GID, voice_client=player)
    bot.get_guild = lambda gid: guild
    msg = MagicMock()
    msg.id = 20
    msg.edit = AsyncMock()
    channel = MagicMock()
    channel.id = 10
    channel.fetch_message = AsyncMock(return_value=msg)
    new_msg = MagicMock()
    new_msg.id = 30
    channel.send = AsyncMock(return_value=new_msg)
    bot.get_channel = lambda cid: channel
    cog = Music(bot)
    cog.panel_messages[GID] = (10, 20)
    player.home_channel = channel

    shown = await cog._update_panel_ended(GID, reason="📭 播完了")
    check(shown is True, "結束時有面板可顯示 → 回傳 True")
    check(GID not in cog.panel_messages, "結束後面板記錄被移除（拋棄舊 Container）")
    check(msg.edit.await_count == 1, "舊面板被編輯成最終狀態")
    final_view = msg.edit.await_args.kwargs["view"]
    texts = " ".join(getattr(c, "content", "") for c in final_view.container.children if hasattr(c, "content"))
    check("播完了" in texts, "結束原因寫在面板最終狀態內")
    check(all(getattr(i, "disabled", False) for i in final_view.walk_children() if isinstance(i, music_mod.ui.Button)),
          "最終狀態的按鈕全部 disabled")

    # 下次點歌：沒有記錄 → 必須送出全新的面板
    player.current = fake_track("next")
    await cog._sync_panel(GID, player)
    check(channel.send.await_count == 1, "重新點歌時送出新的 Container 訊息")
    check(cog.panel_messages.get(GID) == (10, 30), "記錄改指向新訊息")
    check(msg.edit.await_count == 1, "舊面板不再被編輯")

    # 沒有面板時 → 回傳 False（呼叫端才會退回其他方式）
    cog.panel_messages.clear()
    check(await cog._update_panel_ended(GID, reason="x") is False, "沒有面板時回傳 False")

    # 通知集中：有面板 → 寫進 notice；沒面板 → False
    cog.panel_messages[GID] = (10, 30)
    cog._sync_panel = AsyncMock()
    check(await cog._notify_panel(GID, "⚠️ 測試通知", duration=None) is True, "有面板時通知寫進 Container")
    check(cog._panel_notices.get(GID) == "⚠️ 測試通知", "notice 內容正確")
    cog.panel_messages.clear()
    check(await cog._notify_panel(GID, "x") is False, "沒有面板時 _notify_panel 回傳 False")


# ---------- 測試 3：匯入流程 ----------
async def test_import_flow():
    print("\n--- 測試 3: 匯入流程 ---")
    player = FakePlayer()
    cog = make_cog(player)
    patch_fetch(cog, 25, truncated=True, skipped=2)

    async def fake_search(sem, st):
        async with sem:
            await asyncio.sleep(0.01)
        if st.title in ("歌5", "歌10"):
            return None  # 模擬找不到
        return fake_track(st.title)

    cog._search_spotify_track = fake_search
    it = make_interaction()
    await cog._start_spotify_import(it, player, "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc")
    check(GID in cog._import_tasks, "背景任務已建立並保存參照")
    await wait_task(cog)
    await asyncio.sleep(0.05)

    check(player.played and player.played[0].title == "歌0", "第一首解析完立刻開始播放")
    check(it.delete_original_response.await_count >= 1, "第一首開始後收掉 defer 思考訊息")
    queued = [i[0].title for i in player.song_queue]
    expected = [f"歌{i}" for i in range(1, 25) if i not in (5, 10)]
    check(queued == expected, "其餘曲目依原順序加入佇列（失敗的被略過）")
    check(all(i[1] == "測試者" and i[2] == 7 for i in player.song_queue), "佇列項目格式與一般點播一致 (track, 名稱, ID)")
    notice = cog._panel_notices.get(GID, "")
    check("成功 23 首／失敗 2 首" in notice, f"結果回報成功／失敗數 ({notice})")
    check("僅匯入前" in notice and "略過 2 首" in notice, "回報包含截斷與略過提示")
    check(GID not in cog._import_tasks, "任務結束後字典自動清除（無殘留）")


# ---------- 測試 4：並發與逾時 ----------
async def test_semaphore_and_timeout():
    print("\n--- 測試 4: Semaphore 並發與單首逾時 ---")
    cog = make_cog(FakePlayer())
    running = {"now": 0, "max": 0}

    class FakePlaylist:
        pass

    async def slow_search(q):
        running["now"] += 1
        running["max"] = max(running["max"], running["now"])
        await asyncio.sleep(0.02)
        running["now"] -= 1
        return [fake_track(q)]

    orig = music_mod.wavelink
    music_mod.wavelink = SimpleNamespace(Playable=SimpleNamespace(search=slow_search), Playlist=FakePlaylist)
    try:
        sem = asyncio.Semaphore(3)
        res = await asyncio.gather(*(cog._search_spotify_track(sem, st) for st in make_tracks(12)))
        check(running["max"] <= 3, f"同時搜尋數不超過 Semaphore 上限 (最大 {running['max']})")
        check(all(r is not None for r in res), "12 首全部成功解析")

        async def hang(q):
            await asyncio.sleep(5)

        music_mod.wavelink.Playable.search = hang
        old = music_mod.IMPORT_SEARCH_TIMEOUT
        music_mod.IMPORT_SEARCH_TIMEOUT = 0.05
        r = await cog._search_spotify_track(asyncio.Semaphore(1), make_tracks(1)[0])
        music_mod.IMPORT_SEARCH_TIMEOUT = old
        check(r is None, "單首逾時只回傳 None，不拋例外")

        async def boom(q):
            raise RuntimeError("node down")

        music_mod.wavelink.Playable.search = boom
        check(await cog._search_spotify_track(asyncio.Semaphore(1), make_tracks(1)[0]) is None, "搜尋例外只讓該首失敗")

        async def empty(q):
            return []

        music_mod.wavelink.Playable.search = empty
        check(await cog._search_spotify_track(asyncio.Semaphore(1), make_tracks(1)[0]) is None, "找不到結果回傳 None")
    finally:
        music_mod.wavelink = orig


# ---------- 測試 5：取消 ----------
async def test_cancel():
    print("\n--- 測試 5: 取消與清理 ---")
    player = FakePlayer()
    cog = make_cog(player)
    patch_fetch(cog, 60)
    gate = asyncio.Event()

    async def gated_search(sem, st):
        if st.title != "歌0":
            await gate.wait()  # 第一首之後全部卡住，模擬還在解析
        return fake_track(st.title)

    cog._search_spotify_track = gated_search
    it = make_interaction()
    await cog._start_spotify_import(it, player, "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M")
    await asyncio.sleep(0.1)
    task = cog._import_tasks.get(GID)
    check(task is not None and not task.done(), "背景匯入進行中")
    check(len(player.song_queue) == 0 and player.played[0].title == "歌0", "第一首已播放、其餘尚在解析")

    # 重複匯入被擋
    cog._ephemeral_error = AsyncMock()
    await cog._start_spotify_import(it, player, "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M")
    msg = cog._ephemeral_error.await_args.args[1] if cog._ephemeral_error.await_args else ""
    check("已經有" in msg, "同伺服器重複匯入被擋下並提示")
    check(cog._import_tasks.get(GID) is task, "原任務不受影響")

    check(cog._cancel_import(GID) is True, "_cancel_import 回報有任務被取消")
    gate.set()  # 就算解析現在才完成，也不能再加入佇列
    await asyncio.sleep(0.1)
    check(task.cancelled() or task.done(), "任務已結束")
    check(len(player.song_queue) == 0, "已解析但未加入的曲目被丟棄（佇列維持空）")
    check(GID not in cog._import_tasks, "取消後字典無殘留")
    check(not cog._panel_notices.get(GID, "").startswith("📥"), "取消後『匯入中』提示被清除")
    check(cog._cancel_import(GID) is False, "沒有任務時再次取消回傳 False")


# ---------- 測試 6：錯誤提示 ----------
async def test_errors():
    print("\n--- 測試 6: 友善錯誤提示 ---")
    player = FakePlayer()
    cog = make_cog(player)
    cog._ephemeral_error = AsyncMock()
    it = make_interaction()

    await cog._start_spotify_import(it, player, "https://open.spotify.com/artist/37i9dQZF1DXcBWIGoYBM5M")
    check("無法辨識" in cog._ephemeral_error.await_args.args[1], "無法辨識的連結 → 友善錯誤")

    cog.spotify = SpotifyClient("", "")
    await cog._start_spotify_import(it, player, "spotify:track:37i9dQZF1DXcBWIGoYBM5M")
    check("未啟用" in cog._ephemeral_error.await_args.args[1], "金鑰未設定 → 友善提示")
    check(GID not in cog._import_tasks, "上述情況不會建立背景任務")

    # Spotify 回報私人歌單 → 友善訊息，且不建立殘留任務
    from services.spotify import SpotifyForbiddenError
    cog = make_cog(player)
    cog.spotify = MagicMock()
    cog.spotify.enabled = True
    cog.spotify.fetch_tracks = AsyncMock(side_effect=SpotifyForbiddenError("無法讀取：私人歌單"))
    cog._ephemeral_error = AsyncMock()
    await cog._start_spotify_import(it, player, "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M")
    await asyncio.sleep(0.1)
    check("私人歌單" in cog._ephemeral_error.await_args.args[1], "私人歌單 → 友善訊息")
    check(GID not in cog._import_tasks, "失敗後無殘留任務")


# ---------- 測試 7：匯入期間佇列暫空 ----------
async def test_track_end_guard():
    print("\n--- 測試 7: 匯入期間佇列暫空不視為播放結束 ---")
    player = FakePlayer()
    cog = make_cog(player)
    cog._update_panel_ended = AsyncMock(return_value=True)
    cog._cleanup_control_state = MagicMock()
    track = fake_track("a")
    payload = SimpleNamespace(player=player, reason="finished", track=track)

    cog._import_tasks[GID] = asyncio.create_task(asyncio.sleep(5))
    await cog.on_wavelink_track_end(payload)
    check(cog._update_panel_ended.await_count == 0, "匯入進行中：佇列空時不收掉面板")
    cog._cancel_import(GID)

    await cog.on_wavelink_track_end(payload)
    check(cog._update_panel_ended.await_count == 1, "沒有匯入時：佇列空 → 收掉面板")
    check("播完" in cog._update_panel_ended.await_args.kwargs.get("reason", ""), "播完原因寫在面板，不另外發訊息")

    # 匯入的下一批抵達時，閒置的播放器會被接手播放
    player.current = None
    player.song_queue.append((fake_track("b"), "x", 1))
    await cog._start_if_idle(player)
    check(player.played and player.played[-1].title == "b", "閒置時 _start_if_idle 接手播放下一批")
    player.song_queue.append((fake_track("c"), "x", 1))
    await cog._start_if_idle(player)
    check(player.played[-1].title == "b" and len(player.song_queue) == 1, "播放中不會被覆蓋")
    player.current = None
    player.advancing = True
    await cog._start_if_idle(player)
    check(player.played[-1].title == "b", "track_end 正在接歌時匯入不搶播")


# ---------- 測試 8：面板循環按鈕與關閉循環不自動跳歌 ----------
async def test_loop_button_and_no_autoskip():
    print("\n--- 測試 8: 控制面板循環按鈕與關閉循環防自動跳歌 ---")
    player = FakePlayer()
    cog = make_cog(player)
    song_a = fake_track("SongA", identifier="id_a", encoded="enc_a")
    song_b = fake_track("SongB", identifier="id_b", encoded="enc_b")
    song_c = fake_track("SongC", identifier="id_c", encoded="enc_c")

    await cog._play_track(player, song_a, "測試者", 7)
    player.song_queue.append((song_b, "測試者", 7))
    player.song_queue.append((song_c, "測試者", 7))

    view = music_mod.MusicControlView(cog, player=player)
    check(hasattr(view, "btn_loop") and view.btn_loop in view.row2.children, "控制面板第二列包含循環按鈕")
    check(view.btn_loop.label is None and str(view.btn_loop.emoji) == "🔁" and view.btn_loop.style == music_mod.discord.ButtonStyle.secondary and not view.btn_loop.disabled, "初始狀態為循環關閉（灰色 🔁、無文字標籤）且可點擊")

    it = make_interaction()
    it.guild.voice_client = player

    # 點擊第 1 次：off -> single
    await view.toggle_loop(it)
    view.refresh_buttons(player)
    check(player.loop_mode == "single" and str(view.btn_loop.emoji) == "🔂" and view.btn_loop.style == music_mod.discord.ButtonStyle.primary, "點擊第 1 次切換為單曲循環（藍色 🔂）")

    # 點擊第 2 次：single -> all
    await view.toggle_loop(it)
    view.refresh_buttons(player)
    check(player.loop_mode == "all" and str(view.btn_loop.emoji) == "🔁" and view.btn_loop.style == music_mod.discord.ButtonStyle.primary, "點擊第 2 次切換為佇列循環（藍色 🔁）")

    # 點擊第 3 次：all -> off（關閉循環狀態時絕不跳過當前歌曲）
    await view.toggle_loop(it)
    view.refresh_buttons(player)
    check(player.loop_mode == "off" and view.btn_loop.style == music_mod.discord.ButtonStyle.secondary, "點擊第 3 次切換回循環關閉（灰色）")
    check(player.current is song_a and len(player.played) == 1, "關閉循環狀態時不會跳過當前播放中的 SongA")

    # 情境 A：SongA 自然結束（Lavalink v4 會在 TrackEndEvent 的 encoded 寫入結尾播放位置，導致 encoded 與開始時不同）
    # 必須能透過 identifier / uri / title 識別為同一首歌並自動播放下一首 SongB
    end_a = SimpleNamespace(
        player=player,
        reason="finished",
        track=fake_track("SongA", identifier="id_a", encoded="enc_a_finished_pos_200000"),
    )
    await cog.on_wavelink_track_end(end_a)
    check(
        player.current is song_b and len(player.song_queue) == 1,
        "SongA 結束後（即使 Lavalink 改變 encoded 內含的播放進度）仍正常自動換播下一首 SongB",
    )

    # 模擬重複抵達的 SongA TrackEndEvent（包含模擬 wavelink/websocket.py 將 _current 清成 None）
    player._current = None
    player.current = None
    await cog.on_wavelink_track_end(end_a)
    check(
        getattr(player, "_current", None) is song_b and len(player.song_queue) == 1,
        "延遲抵達的上一首 TrackEndEvent 被攔截並還原 _current，不會在關閉循環時自動跳過 SongB",
    )
    player.current = song_b

    # 情境 B：沒有 end_intent 的殘留 stopped 事件不能把當前歌曲跳過
    spurious_stop = SimpleNamespace(player=player, reason="stopped", track=fake_track("SongB", identifier="id_b", encoded="enc_b"))
    await cog.on_wavelink_track_end(spurious_stop)
    check(player.current is song_b and len(player.song_queue) == 1, "無意圖的殘留 stopped 事件不會跳過當前歌曲 SongB")


# ---------- 測試 9：防洗版自動置底（Sticky Panel） ----------
async def test_sticky_panel_auto_bump():
    print("\n--- 測試 9: 控制面板防被普通訊息刷掉（自動置底與暫時訊息過濾） ---")
    player = FakePlayer()
    player.current = fake_track("PlayingSong")
    bot = MagicMock()
    guild = SimpleNamespace(id=GID, voice_client=player)
    bot.get_guild = lambda gid: guild

    old_panel_msg = MagicMock()
    old_panel_msg.delete = AsyncMock()
    new_panel_msg = MagicMock()
    new_panel_msg.id = 999

    channel = MagicMock()
    channel.id = 10
    channel.last_message_id = 500  # 最新訊息是普通聊天訊息，不是舊面板 (id=20)
    channel.send = AsyncMock(return_value=new_panel_msg)
    channel.get_partial_message = MagicMock(return_value=old_panel_msg)
    bot.get_channel = lambda cid: channel

    cog = Music(bot)
    cog.panel_messages[GID] = (10, 20)

    old_delay = music_mod.PANEL_BUMP_DELAY
    old_cooldown = music_mod.PANEL_BUMP_COOLDOWN
    music_mod.PANEL_BUMP_DELAY = 0.05
    music_mod.PANEL_BUMP_COOLDOWN = 0.15
    try:
        # 0. 機器人自身訊息或面板訊息絕不能觸發置底任務
        bot.user = SimpleNamespace(id=999)
        bot_msg = SimpleNamespace(
            id=250,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=999, bot=True),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        await cog.on_message(bot_msg)
        check(GID not in cog._panel_bump_tasks, "機器人自身發送的普通訊息不會誤觸置底任務")

        # 0.05 驗證其他機器人發送的訊息出現在面板下方時會成功觸發置底任務
        other_bot_msg = SimpleNamespace(
            id=255,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=888, bot=True),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        await cog.on_message(other_bot_msg)
        check(GID in cog._panel_bump_tasks, "其他機器人發送的訊息會正常觸發面板置底任務")
        cog._cancel_panel_bump(GID, force=True)

        # 0.1 驗證 /music_queue 產生的公開佇列訊息會成功觸發置底任務（即使 author.bot 為 True）
        queue_bot_msg = SimpleNamespace(
            id=260,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=999, bot=True),
            flags=SimpleNamespace(ephemeral=False, loading=False),
            interaction_metadata=SimpleNamespace(name="music_queue"),
            embeds=[SimpleNamespace(title="🎵 播放佇列")],
        )
        await cog.on_message(queue_bot_msg)
        check(GID in cog._panel_bump_tasks, "on_message: /music_queue 的播放佇列訊息會觸發置底任務")
        cog._cancel_panel_bump(GID, force=True)

        # 0.2 驗證呼叫 /music_queue 指令時會主動為該訊息排程面板置底任務
        it_q = make_interaction()
        it_q.guild = guild
        it_q.channel = SimpleNamespace(id=10)
        it_q.channel_id = 10
        q_msg_obj = SimpleNamespace(id=270)
        it_q.original_response = AsyncMock(return_value=q_msg_obj)
        cog._check_music_channel = AsyncMock(return_value=True)
        await cog.queue_.callback(cog, it_q)
        check(GID in cog._panel_bump_tasks, "/music_queue 指令執行後成功排程面板置底任務")
        check(270 in cog._bump_trigger_msgs.get(GID, set()), "/music_queue 訊息 ID 成功加入置底觸發集合")
        cog._cancel_panel_bump(GID, force=True)

        # 1. 暫時訊息發出後立刻被刪除（如指令 defer 思考訊息）-> 取消置底，不重發面板
        temp_msg = SimpleNamespace(
            id=300,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=123, bot=False),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        await cog.on_message(temp_msg)
        check(GID in cog._panel_bump_tasks, "收到同頻道普通訊息後建立防抖置底任務")
        await cog.on_message_delete(temp_msg)
        check(GID not in cog._panel_bump_tasks, "暫時訊息被刪除後自動取消置底任務，避免無謂重發")
        await asyncio.sleep(0.08)
        check(channel.send.await_count == 0, "暫時訊息刪除後不會觸發面板重發")

        # 2. 一般聊天訊息保留在頻道上，且模擬 Discord Gateway 在 channel.send 回傳前先觸發 on_message ->
        #    絕不能中斷 _bump_panel、必須刪除舊面板、且不能無限重發
        async def send_simulating_gateway_race(**kwargs):
            # 模擬新面板訊息在 send() 尚未返回時先由 Gateway 推播 on_message
            gateway_panel_msg = SimpleNamespace(
                id=999,
                guild=guild,
                channel=SimpleNamespace(id=10),
                author=SimpleNamespace(id=999, bot=True),
                components=[SimpleNamespace(custom_id="music:toggle_pause")],
                flags=SimpleNamespace(ephemeral=False, loading=False),
            )
            await cog.on_message(gateway_panel_msg)
            return new_panel_msg

        channel.send = AsyncMock(side_effect=send_simulating_gateway_race)

        chat_msg = SimpleNamespace(
            id=500,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=123, bot=False),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        await cog.on_message(chat_msg)
        await asyncio.sleep(0.08)
        check(channel.send.await_count == 1, "普通訊息刷過面板後，於頻道底部重發新面板（僅發送 1 次）")
        check(cog.panel_messages.get(GID) == (10, 999), "panel_messages 更新為新面板訊息 ID")
        check(old_panel_msg.delete.await_count == 1, "舊面板訊息被自動刪除")

        # 再等一輪防抖時間，確認不會無限重發
        await asyncio.sleep(0.08)
        check(channel.send.await_count == 1 and GID not in cog._panel_bump_tasks, "置底完成後不會再次觸發或無限重發面板")

        # 3. 短時間重複觸發冷卻保護（PANEL_BUMP_COOLDOWN）：剛置底完立刻又有訊息時，在冷卻結束前不會馬上重發，冷卻後才置底並清除舊面板
        cog._last_bump_at[GID] = music_mod.time.monotonic()
        second_panel_msg = MagicMock()
        second_panel_msg.id = 1500
        new_panel_msg.delete = AsyncMock()
        new_panel_msg.edit = AsyncMock()
        channel.last_message_id = 1200
        channel.send = AsyncMock(return_value=second_panel_msg)
        channel.get_partial_message = MagicMock(return_value=new_panel_msg)
        channel.fetch_message = AsyncMock(return_value=second_panel_msg)
        second_panel_msg.edit = AsyncMock()

        burst_msg = SimpleNamespace(
            id=1200,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=123, bot=False),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        await cog.on_message(burst_msg)
        await asyncio.sleep(0.07)  # 超過 PANEL_BUMP_DELAY (0.05s)，但尚未超過 PANEL_BUMP_COOLDOWN (0.15s)
        check(channel.send.await_count == 0, "冷卻期間內不會短時間重複觸發置底")
        await asyncio.sleep(0.12)  # 冷卻時間到達後才執行置底並清除上一張面板 (id=999)
        check(channel.send.await_count == 1 and new_panel_msg.delete.await_count == 1, "冷卻結束後正常置底並清除舊面板")

        # 4. 播放停止或結束後：立即取消排程中的置底任務，且後續新訊息絕不再觸發置底
        pending_msg = SimpleNamespace(
            id=1800,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=123, bot=False),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        channel.last_message_id = 1800
        await cog.on_message(pending_msg)
        check(GID in cog._panel_bump_tasks, "結束前收到訊息已排程置底任務")
        await cog._update_panel_ended(GID, reason="⏹️ 已停止播放")
        check(GID not in cog._panel_bump_tasks and GID not in cog.panel_messages, "播放停止／結束時立即取消置底任務並移除面板追蹤")

        after_end_msg = SimpleNamespace(
            id=1900,
            guild=guild,
            channel=SimpleNamespace(id=10),
            author=SimpleNamespace(id=123, bot=False),
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        await cog.on_message(after_end_msg)
        await asyncio.sleep(0.18)
        check(channel.send.await_count == 1 and GID not in cog._panel_bump_tasks, "播放停止或結束後新訊息不再觸發置底")
    finally:
        music_mod.PANEL_BUMP_DELAY = old_delay
        music_mod.PANEL_BUMP_COOLDOWN = old_cooldown


# ---------- 測試 9B：AI 回覆置底整合、防誤觸鐵律、零 DeprecationWarning 與長期記憶體邊界 ----------
async def test_sticky_panel_ai_and_memory_bounds():
    print("\n--- 測試 9B: AI 回覆觸發面板置底、安全防護鐵律與長期記憶體邊界 ---")
    import warnings
    import discord

    player = FakePlayer()
    player.current = fake_track("AIStickySong")

    bot = MagicMock()
    guild = SimpleNamespace(id=GID, voice_client=player)
    channel = MagicMock()
    channel.id = 10
    channel.guild = guild
    bot.get_guild = lambda gid: guild if gid == GID else None
    bot.get_channel = lambda cid: channel if cid == 10 else None
    bot.user = SimpleNamespace(id=999)

    # 配置可控的假 AI Cog，模擬判斷 AI 訊息
    ai_msg_ids = {201, 202}
    fake_ai_cog = SimpleNamespace(_is_ai_generated_message=lambda msg: getattr(msg, "id", None) in ai_msg_ids)
    bot.get_cog = MagicMock(side_effect=lambda name: fake_ai_cog if name == "AI" else None)

    cog = Music(bot)
    cog.panel_messages[GID] = (10, 20)

    old_delay = music_mod.PANEL_BUMP_DELAY
    old_cooldown = music_mod.PANEL_BUMP_COOLDOWN
    music_mod.PANEL_BUMP_DELAY = 0.2
    music_mod.PANEL_BUMP_COOLDOWN = 0.2
    try:
        # 1. @Bot / 一般 AI 回覆透過 Music.on_message 觸發音樂面板置底排程（含零 DeprecationWarning 驗證）
        class _GuardV27Message:
            def __init__(self, msg_id: int, *, interaction_metadata=None, flags=None, components=None):
                self.id = msg_id
                self.guild = guild
                self.channel = SimpleNamespace(id=10, guild=guild)
                self.author = SimpleNamespace(id=999, bot=True)
                self.interaction_metadata = interaction_metadata
                self.embeds = []
                self.components = components or []
                self.flags = flags or SimpleNamespace(ephemeral=False, loading=False)
                self.deprecated_interaction_accessed = False

            @property
            def interaction(self):
                self.deprecated_interaction_accessed = True
                warnings.warn("Message.interaction is deprecated", DeprecationWarning)
                return None

        ai_reply_msg = _GuardV27Message(201)
        with warnings.catch_warnings(record=True) as caught_warn:
            warnings.simplefilter("always", DeprecationWarning)
            await cog.on_message(ai_reply_msg)
        dep_warns = [w for w in caught_warn if issubclass(w.category, DeprecationWarning)]
        check(
            len(dep_warns) == 0 and not ai_reply_msg.deprecated_interaction_accessed,
            "Music.on_message 優先存取 interaction_metadata，零 DeprecationWarning 且不觸碰 .interaction",
        )
        check(
            GID in cog._panel_bump_tasks and 201 in cog._bump_trigger_msgs.get(GID, set()),
            "@Bot / 一般 AI 回覆透過 Music.on_message 正確寫入 _bump_trigger_msgs 並排程置底",
        )
        # 重複經由主動通知同一則訊息 ID 應去重不重複排程
        dup_scheduled = cog.notify_panel_bump_message(ai_reply_msg, allow_self_bot=True)
        check(dup_scheduled is False, "相同 AI 訊息同時走 on_message 與主動通知時正確去重（不重複排程）")
        cog._cancel_panel_bump(GID, force=True)

        # 2. /ai 斜線指令回傳 WebhookMessage(guild=None, interaction_metadata 存在) 經 notify_panel_bump_message 觸發並去重
        wh_msg = discord.WebhookMessage.__new__(discord.WebhookMessage)
        wh_msg.id = 210
        wh_msg.guild = None
        wh_msg.webhook_id = 777888
        wh_msg.channel = SimpleNamespace(id=10, guild=None)
        wh_msg.author = SimpleNamespace(id=999, bot=True)
        wh_msg.components = []
        wh_msg.flags = SimpleNamespace(ephemeral=False, loading=False)
        wh_msg.interaction_metadata = SimpleNamespace(
            type=discord.InteractionType.application_command,
            original_response_message_id=210,
        )

        orig_schedule = cog._schedule_panel_bump
        schedule_calls = []

        def _spy_schedule(gid: int) -> None:
            schedule_calls.append(gid)
            orig_schedule(gid)

        cog._schedule_panel_bump = _spy_schedule
        try:
            first_wh = cog.notify_panel_bump_message(wh_msg, allow_self_bot=True)
            second_wh = cog.notify_panel_bump_message(wh_msg, allow_self_bot=True)
            check(
                first_wh is True
                and second_wh is False
                and schedule_calls == [GID]
                and 210 in cog._bump_trigger_msgs.get(GID, set())
                and GID in cog._panel_bump_tasks,
                "/ai WebhookMessage(guild=None) 透過頻道快取還原伺服器並觸發置底，同 ID 重複通知精準去重",
            )
        finally:
            cog._schedule_panel_bump = orig_schedule
            cog._cancel_panel_bump(GID, force=True)

        # DM 訊息（guild=None、非 WebhookMessage、channel 無 guild）絕不誤觸伺服器置底
        dm_channel = SimpleNamespace(id=10, guild=None)
        dm_msg = SimpleNamespace(
            id=211,
            guild=None,
            channel=dm_channel,
            author=SimpleNamespace(id=12345, bot=False),
            flags=SimpleNamespace(ephemeral=False, loading=False),
            components=[],
        )
        check(
            cog.notify_panel_bump_message(dm_msg, allow_self_bot=True) is False and GID not in cog._panel_bump_tasks,
            "DM 訊息（非 WebhookMessage）不會經由頻道 ID 誤還原為伺服器並誤觸置底",
        )

        # 3. 安全防護鐵律：面板本身、_sending_panel_guilds、ephemeral、loading、非 AI 自身訊息與未配置 MagicMock 絕不觸發置底
        # (a) 已知面板 ID
        cog._known_panel_msg_ids.append(220)
        known_panel_msg = SimpleNamespace(
            id=220, guild=guild, channel=SimpleNamespace(id=10, guild=guild),
            author=SimpleNamespace(id=999, bot=True), components=[],
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        # (b) 帶 music:* 元件之面板訊息（即使 allow_self_bot=True）
        comp_panel_msg = SimpleNamespace(
            id=221, guild=guild, channel=SimpleNamespace(id=10, guild=guild),
            author=SimpleNamespace(id=999, bot=True),
            components=[SimpleNamespace(children=[SimpleNamespace(custom_id="music:pause")])],
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        # (c) _sending_panel_guilds 進行中
        sending_blocked_msg = SimpleNamespace(
            id=222, guild=guild, channel=SimpleNamespace(id=10, guild=guild),
            author=SimpleNamespace(id=123, bot=False), components=[],
            flags=SimpleNamespace(ephemeral=False, loading=False),
        )
        # (d) ephemeral=True / loading=True
        ephemeral_msg = SimpleNamespace(
            id=223, guild=guild, channel=SimpleNamespace(id=10, guild=guild),
            author=SimpleNamespace(id=999, bot=True), components=[],
            flags=SimpleNamespace(ephemeral=True, loading=False),
        )
        loading_msg = SimpleNamespace(
            id=224, guild=guild, channel=SimpleNamespace(id=10, guild=guild),
            author=SimpleNamespace(id=999, bot=True), components=[],
            flags=SimpleNamespace(ephemeral=False, loading=True),
        )
        # (e) 非 AI 的本機器人一般訊息（例如自動回覆 / 音樂提示）
        non_ai_self_msg = _GuardV27Message(225)

        r_known = cog.notify_panel_bump_message(known_panel_msg, allow_self_bot=True)
        r_comp = cog.notify_panel_bump_message(comp_panel_msg, allow_self_bot=True)
        cog._sending_panel_guilds.add(GID)
        try:
            r_sending = cog.notify_panel_bump_message(sending_blocked_msg, allow_self_bot=True)
        finally:
            cog._sending_panel_guilds.discard(GID)
        r_eph = cog.notify_panel_bump_message(ephemeral_msg, allow_self_bot=True)
        r_load = cog.notify_panel_bump_message(loading_msg, allow_self_bot=True)
        await cog.on_message(non_ai_self_msg)
        r_non_ai_triggered = GID in cog._panel_bump_tasks

        # (f) bot.get_cog("AI") 回傳未設定 return_value 之 MagicMock（truthy 但非 `is True`）絕不誤觸
        bot.get_cog = MagicMock(return_value=MagicMock())
        unconfigured_mock_msg = _GuardV27Message(226)
        await cog.on_message(unconfigured_mock_msg)
        r_mock_triggered = GID in cog._panel_bump_tasks

        check(
            r_known is False
            and r_comp is False
            and r_sending is False
            and r_eph is False
            and r_load is False
            and r_non_ai_triggered is False
            and r_mock_triggered is False
            and GID not in cog._panel_bump_tasks,
            "面板本身、_sending_panel_guilds、ephemeral、loading、非 AI 自身訊息與未配置 MagicMock 均嚴格攔截不觸發置底",
        )

        # 4. 長期記憶體邊界：KNOWN_PANEL_MSG_IDS_MAX、_record_bump_trigger_msg、history/rejected/locks 與 on_guild_remove
        mem_cog = Music(MagicMock())
        # 4a. _known_panel_msg_ids 容量上限
        for idx in range(music_mod.KNOWN_PANEL_MSG_IDS_MAX + 50):
            mem_cog._known_panel_msg_ids.append(10000 + idx)
        check(
            len(mem_cog._known_panel_msg_ids) == music_mod.KNOWN_PANEL_MSG_IDS_MAX
            and (10000 not in mem_cog._known_panel_msg_ids)
            and (10000 + music_mod.KNOWN_PANEL_MSG_IDS_MAX + 49 in mem_cog._known_panel_msg_ids),
            f"_known_panel_msg_ids 遵守上限 KNOWN_PANEL_MSG_IDS_MAX={music_mod.KNOWN_PANEL_MSG_IDS_MAX} 並保留最新項目",
        )

        # 4b. _record_bump_trigger_msg 容量修剪與去重
        cap = music_mod.BUMP_TRIGGER_MSGS_MAX_PER_GUILD
        for mid in range(1, cap + 1):
            mem_cog._record_bump_trigger_msg(9001, mid)
        dup_mid = mem_cog._record_bump_trigger_msg(9001, cap)
        added_over = mem_cog._record_bump_trigger_msg(9001, cap + 1)
        triggers_9001 = mem_cog._bump_trigger_msgs.get(9001, set())
        check(
            dup_mid is False
            and added_over is True
            and len(triggers_9001) == (cap // 2) + 1
            and (1 not in triggers_9001)
            and ((cap + 1) in triggers_9001),
            f"_record_bump_trigger_msg 達上限 {cap} 時正確去重並修剪保留較新半數",
        )

        # 4c. _record_guild_panel_history 與 _record_rejected_track 與 _prune_idle_guild_caches 上限
        hist_cap = music_mod.GUILD_PANEL_HISTORY_MAX_PER_GUILD
        for mid in range(1, hist_cap + 10):
            mem_cog._record_guild_panel_history(9002, 10, mid)
        hist_9002 = mem_cog._guild_panel_history.get(9002, set())

        rej_cap = music_mod.REJECTED_TRACK_KEYS_MAX
        for idx in range(rej_cap + 25):
            mem_cog._record_rejected_track(SimpleNamespace(identifier=f"trk_{idx}"), guild_id=9002)

        lock_cap = music_mod.GUILD_LOCKS_MAX_IDLE
        for gid_i in range(1, lock_cap + 15):
            mem_cog._panel_locks[gid_i] = asyncio.Lock()
            mem_cog._guild_failover_locks[gid_i] = asyncio.Lock()
        mem_cog.panel_messages[1] = (10, 20)  # 活躍伺服器鎖必須保留
        mem_cog._guild_active_node[2] = "node1"
        mem_cog._prune_idle_guild_caches()

        check(
            len(hist_9002) == hist_cap
            and (10, hist_cap + 9) in hist_9002
            and len(mem_cog._rejected_track_keys) == rej_cap
            and (9002, "trk_0") not in mem_cog._rejected_track_keys
            and (9002, f"trk_{rej_cap + 24}") in mem_cog._rejected_track_keys
            and 1 in mem_cog._panel_locks
            and len(mem_cog._panel_locks) == 1
            and 2 in mem_cog._guild_failover_locks
            and len(mem_cog._guild_failover_locks) == 1,
            "_record_guild_panel_history、_record_rejected_track 與 _prune_idle_guild_caches 均確實收斂上限",
        )

        # 4d. on_guild_remove 徹底回收離服伺服器快取與任務
        leave_gid = 9099
        mem_cog.panel_messages[leave_gid] = (10, 50)
        mem_cog._guild_panel_history[leave_gid] = {(10, 50)}
        mem_cog._bump_trigger_msgs[leave_gid] = {51, 52}
        mem_cog._bump_due_at[leave_gid] = 123.0
        mem_cog._last_bump_at[leave_gid] = 100.0
        mem_cog._last_progress_str[leave_gid] = "bar"
        mem_cog._rate_limit_until[leave_gid] = 200.0
        mem_cog._last_panel_edit_at[leave_gid] = 100.0
        mem_cog._last_panel_state[leave_gid] = ("sig",)
        mem_cog._track_overdue_since[leave_gid] = (fake_track("old"), 1.0)
        mem_cog._panel_notices[leave_gid] = "notice"
        mem_cog._panel_locks[leave_gid] = asyncio.Lock()
        mem_cog._guild_failover_locks[leave_gid] = asyncio.Lock()
        mem_cog._bumping_guilds.add(leave_gid)
        mem_cog._sending_panel_guilds.add(leave_gid)
        mem_cog._connecting_guilds.add(leave_gid)
        mem_cog._failing_over_guilds.add(leave_gid)
        dummy_notice_task = asyncio.create_task(asyncio.sleep(10))
        dummy_bump_task = asyncio.create_task(asyncio.sleep(10))
        mem_cog._panel_notice_tasks[leave_gid] = dummy_notice_task
        mem_cog._panel_bump_tasks[leave_gid] = dummy_bump_task

        await mem_cog.on_guild_remove(SimpleNamespace(id=leave_gid))
        await asyncio.sleep(0)

        check(
            leave_gid not in mem_cog.panel_messages
            and leave_gid not in mem_cog._guild_panel_history
            and leave_gid not in mem_cog._bump_trigger_msgs
            and leave_gid not in mem_cog._bump_due_at
            and leave_gid not in mem_cog._last_bump_at
            and leave_gid not in mem_cog._last_progress_str
            and leave_gid not in mem_cog._rate_limit_until
            and leave_gid not in mem_cog._last_panel_edit_at
            and leave_gid not in mem_cog._last_panel_state
            and leave_gid not in mem_cog._track_overdue_since
            and leave_gid not in mem_cog._panel_notices
            and leave_gid not in mem_cog._panel_locks
            and leave_gid not in mem_cog._guild_failover_locks
            and leave_gid not in mem_cog._bumping_guilds
            and leave_gid not in mem_cog._sending_panel_guilds
            and leave_gid not in mem_cog._connecting_guilds
            and leave_gid not in mem_cog._failing_over_guilds
            and dummy_notice_task.cancelled()
            and dummy_bump_task.cancelled(),
            "on_guild_remove 徹底清理離服伺服器的所有面板快取、鎖字典與背景任務",
        )
    finally:
        cog._cancel_panel_bump(GID, force=True)
        music_mod.PANEL_BUMP_DELAY = old_delay
        music_mod.PANEL_BUMP_COOLDOWN = old_cooldown


async def main_async():
    await test_panel_abandon()
    await test_import_flow()
    await test_semaphore_and_timeout()
    await test_cancel()
    await test_errors()
    await test_track_end_guard()
    await test_loop_button_and_no_autoskip()
    await test_sticky_panel_auto_bump()
    await test_sticky_panel_ai_and_memory_bounds()
    await test_session_lost_recovery()
    await test_bug_fixes()
    await test_youtube_playlist_full_merge()


# ---------- 測試 10：Lavalink Session 失效（404）自動復原 ----------
class SessionLostError(Exception):
    def __init__(self):
        self.status = 404
        self.path = "/v4/sessions/ax2kzn2hj4g42fpk/players/1"
        super().__init__(f"Failed to fulfill request to Lavalink: status=404, reason=Not Found, path={self.path}")


class RecoverablePlayer(FakePlayer):
    def __init__(self):
        super().__init__()
        self.play_calls = []
        self.voice_updates = 0
        self.fail_next_play = False

    async def _dispatch_voice_update(self):
        self.voice_updates += 1

    async def play(self, track, **kwargs):
        if self.fail_next_play:
            self.fail_next_play = False
            self.current = None
            raise SessionLostError()
        self.play_calls.append((track, kwargs))
        await super().play(track)


async def test_session_lost_recovery():
    print("\n--- 測試 10: Lavalink Session 失效（404）自動復原 ---")
    check(Music._is_session_lost_error(SessionLostError()), "辨識 404 /v4/sessions/... 為 Session 失效")
    check(not Music._is_session_lost_error(RuntimeError("boom")), "一般例外不會被誤判為 Session 失效")

    # 1. 重置去重：短時間內多次偵測只關閉一次 WebSocket，並清掉舊 session_id
    cog = make_cog(FakePlayer())
    socket = SimpleNamespace(closed=False, close=AsyncMock())
    node = SimpleNamespace(identifier="n1", _session_id="old", _websocket=SimpleNamespace(socket=socket))
    first = await cog._reset_lavalink_session(node, "test")
    second = await cog._reset_lavalink_session(node, "test")
    check(first and not second and socket.close.await_count == 1, "Session 重置受去重保護，只關閉一次 WebSocket")
    check(node._session_id is None, "重置時清除失效的 session_id，重連會取得全新 Session")

    # 2. 中斷點恢復：歌曲播到一半 → 重送語音狀態並從原位置續播
    player = RecoverablePlayer()
    cog = make_cog(player)
    song = fake_track("Mid", identifier="id_mid")
    player._current = song
    player.current = song
    player._active_track = song
    player.position = 60000
    await cog._recover_player_after_session_reset(player)
    check(player.voice_updates == 1, "新 Session 就緒後重送語音狀態")
    check(player.play_calls and player.play_calls[-1][0] is song and player.play_calls[-1][1].get("start") == 60000,
          "從中斷位置 (60 秒) 恢復播放同一首歌")

    # 3. 中斷時已播完 → 直接換下一首（修復「播完沒自動播下一首」）
    player = RecoverablePlayer()
    cog = make_cog(player)
    ended = fake_track("Ended", identifier="id_end")
    nxt = fake_track("Next", identifier="id_next")
    await cog._play_track(player, ended, "測試者", 7)
    player._current = ended
    player.position = 199500  # 長度 200000，已到結尾
    player.song_queue.append((nxt, "測試者", 7))
    await cog._recover_player_after_session_reset(player)
    check(player.current is nxt and not player.song_queue, "中斷時歌曲已播完 → 恢復後自動播放佇列下一首")

    # 4. 自動換歌時遇到 Session 失效：不 DM 開發者，觸發重置，恢復後從頭播放下一首
    player = RecoverablePlayer()
    cog = make_cog(player)
    cog._handle_session_lost = AsyncMock()
    a = fake_track("A", identifier="id_a2")
    b = fake_track("B", identifier="id_b2")
    await cog._play_track(player, a, "測試者", 7)
    player.song_queue.append((b, "測試者", 7))
    player.fail_next_play = True
    await cog.on_wavelink_track_end(SimpleNamespace(player=player, reason="finished", track=a))
    check(cog._handle_session_lost.await_count == 1 and cog.bot.notify_owner_error.await_count == 0,
          "自動換歌遇到 Session 失效時觸發重置且不 DM 開發者")
    player._current = None
    await Music._recover_player_after_session_reset(cog, player)
    check(player.current is b and player.play_calls[-1][1].get("start") == 0, "重連後從頭播放原本要接的下一首")

    # 5. 面板按鈕遇到 404：友善提示、觸發復原、不 DM 開發者
    player = RecoverablePlayer()
    cog = make_cog(player)
    cog._handle_session_lost = AsyncMock()
    view = music_mod.MusicControlView(cog, player=player)
    it = make_interaction()
    it.guild = SimpleNamespace(id=GID, voice_client=player)
    it.client = cog.bot
    it.response.is_done = MagicMock(return_value=False)
    it.response.send_message = AsyncMock()
    await view.on_error(it, SessionLostError(), SimpleNamespace(custom_id="music:skip"))
    msg = it.response.send_message.await_args.args[0] if it.response.send_message.await_args else ""
    check(cog._handle_session_lost.await_count == 1 and cog.bot.notify_owner_error.await_count == 0 and "重新連線" in msg,
          "按鈕遇到 Session 失效時提示使用者並自動復原，不 DM 開發者")

    # 6. 跳過按鈕遇到 404 時直接推進佇列（即使 Lavalink 未送出 TrackEndEvent 也能播下一首）
    player = RecoverablePlayer()
    cog = make_cog(player)
    cur_t = fake_track("StuckTrack", identifier="id_stuck")
    nxt_t = fake_track("NextAfter404", identifier="id_nxt404")
    await cog._play_track(player, cur_t, "測試者", 7)
    player.song_queue.append((nxt_t, "測試者", 7))
    player.skip = AsyncMock(side_effect=SessionLostError())
    view = music_mod.MusicControlView(cog, player=player)
    it2 = make_interaction()
    it2.guild = SimpleNamespace(id=GID, voice_client=player)
    it2.client = cog.bot
    it2.response.defer = AsyncMock()
    await view.skip(it2)
    check(player.current is nxt_t and not player.song_queue, "skip 按鈕遇到 404 時直接觸發換歌流程播放下一首")

    # ----------------------------------------------------------
    print("\n[G] 直播串流自動斷流重連與用戶歌單 SQLite 功能測試")

    # G-1: 直播串流（is_stream=True）播放一段時間後被 Lavalink 觸發 finished，應自動重抓串流並無縫續播，不結束播放
    player = RecoverablePlayer()
    cog = make_cog(player)
    live_t = SimpleNamespace(
        title="24/7 Lofi Live",
        author="Lofi Girl",
        uri="https://www.youtube.com/watch?v=live123",
        identifier="live123",
        length=0,
        is_stream=True,
        is_seekable=False,
        source="youtube",
        artwork=None,
    )
    refreshed_live_t = SimpleNamespace(
        title="24/7 Lofi Live",
        author="Lofi Girl",
        uri="https://www.youtube.com/watch?v=live123",
        identifier="live123",
        length=0,
        is_stream=True,
        is_seekable=False,
        source="youtube",
        artwork=None,
    )
    cog._refresh_live_stream_track = AsyncMock(return_value=refreshed_live_t)
    await cog._play_track(player, live_t, "直播聽眾", 99)
    check(cog._is_live_track(live_t) is True, "_is_live_track 正確識別直播串流")
    await cog.on_wavelink_track_end(SimpleNamespace(player=player, reason="finished", track=live_t))
    check(
        player.current is refreshed_live_t and getattr(player, "_live_retry_count", 0) == 1,
        "直播串流因 HLS 視窗刷新觸發 finished 時自動重連續播，不會自動結束播放",
    )

    # G-1b: 直播串流重連失敗（重試次數達上限或續播異常）時，直接視為直播結束，不向開發者報錯 (不呼叫 notify_owner_error)
    player = RecoverablePlayer()
    cog = make_cog(player)
    cog.bot.notify_owner_error = AsyncMock()
    channel = AsyncMock()
    player.home_channel = channel
    live_t_fail = SimpleNamespace(
        title="24/7 Lofi Live Ended",
        author="Lofi Girl",
        uri="https://www.youtube.com/watch?v=live_ended",
        identifier="live_ended",
        length=0,
        is_stream=True,
        is_seekable=False,
        source="youtube",
        artwork=None,
    )
    cog._refresh_live_stream_track = AsyncMock(side_effect=RuntimeError("Stream ended (404)"))
    cog._update_panel_ended = AsyncMock(return_value=True)
    await cog._play_track(player, live_t_fail, "聽眾A", 123)
    await cog.on_wavelink_track_end(SimpleNamespace(player=player, reason="finished", track=live_t_fail))
    check(
        cog.bot.notify_owner_error.call_count == 0,
        "直播重連失敗時不呼叫 notify_owner_error（不報錯）",
    )
    check(
        cog._update_panel_ended.called is True,
        "直播重連失敗時直接視為直播結束並更新面板為結束狀態",
    )
    check(
        getattr(player, "_live_retry_count", 0) == 0 and getattr(player, "_is_current_stream", False) is False,
        "直播結束後播放器串流狀態與重試計數成功重置",
    )

    # G-1c: 直播中收到 TrackException (404/斷流) 時直接視為直播結束，不向開發者報錯，亦不在頻道發送錯誤訊息
    player = RecoverablePlayer()
    cog = make_cog(player)
    cog.bot.notify_owner_error = AsyncMock()
    channel = AsyncMock()
    player.home_channel = channel
    cog._update_panel_ended = AsyncMock(return_value=True)
    await cog._play_track(player, live_t_fail, "聽眾B", 456)
    exception_payload = SimpleNamespace(
        player=player,
        track=live_t_fail,
        exception={"severity": "fault", "message": "invalid status code: 404", "cause": "404 Not Found"},
    )
    await cog.on_wavelink_track_exception(exception_payload)
    check(
        cog.bot.notify_owner_error.call_count == 0,
        "直播收到 TrackException 時不呼叫 notify_owner_error（不報錯）",
    )
    check(
        channel.send.call_count == 0,
        "直播收到 TrackException 時不在文字頻道發送錯誤訊息",
    )

    # G-2: 用戶歌單 SQLite CRUD、6 碼英數分享碼、重產失效、以及 /music_play 分享碼自動收藏測試
    from cogs.database import (
        create_user_playlist,
        get_user_playlist,
        get_playlist_by_share_code,
        add_tracks_to_user_playlist,
        remove_track_from_user_playlist,
        reorder_track_in_user_playlist,
        regenerate_user_playlist_share_code,
        delete_user_playlist,
        get_saved_playlists_for_user,
        are_tracks_duplicate,
        PLAYLIST_MAX_TRACKS,
        is_live_track_data,
    )

    # 歌曲重複判斷邏輯測試（必須歌曲連結一致才判定為重複）
    t_a1 = fake_track("Idol", identifier="id_idol", author="YOASOBI", uri="https://youtu.be/id_idol")
    t_a2 = fake_track("Idol", identifier="id_idol", author="YOASOBI", uri="https://www.youtube.com/watch?v=id_idol")
    t_a3 = SimpleNamespace(title="idol", author="yoasobi", uri="https://youtu.be/id_idol?si=123")
    t_same_title_diff_url1 = fake_track("Amore", uri="https://www.youtube.com/watch?v=11111111111", identifier="11111111111")
    t_same_title_diff_url2 = fake_track("Amore", uri="https://www.youtube.com/watch?v=22222222222", identifier="22222222222")
    check(are_tracks_duplicate(t_a1, t_a2) is True, "are_tracks_duplicate: 相同 YouTube ID 連結判定重複")
    check(are_tracks_duplicate(t_a1, t_a3) is True, "are_tracks_duplicate: 帶追蹤參數與短網址判定重複")
    check(are_tracks_duplicate(t_same_title_diff_url1, t_same_title_diff_url2) is False, "are_tracks_duplicate: 同歌名但不同連結不判定重複（解決同名誤判）")

    # 播放佇列點歌重複測試：加入播放佇列時不阻擋重複歌曲點播
    player_dup = RecoverablePlayer()
    cog_dup = make_cog(player_dup)
    t_playing = fake_track("PlayingNow", uri="https://x/play_now", identifier="id_play_now")
    await cog_dup._play_track(player_dup, t_playing, "點歌者", 1)
    player_dup._current = t_playing
    player_dup.current = t_playing
    it_dup_play = make_interaction()
    it_dup_play.user = SimpleNamespace(id=1, display_name="點歌者")
    it_dup_play.guild = SimpleNamespace(id=GID, voice_client=player_dup)
    cog_dup._check_music_channel = AsyncMock(return_value=True)
    cog_dup._ensure_player = AsyncMock(return_value=player_dup)
    cog_dup._search_one_track = AsyncMock(return_value=fake_track("PlayingNow", uri="https://x/play_now", identifier="id_play_now"))
    await cog_dup.play.callback(cog_dup, it_dup_play, query="PlayingNow")
    check(len(player_dup.song_queue) == 1, "/music_play 點播重複歌曲不被阻擋，正常加入待播佇列")

    # 測試隨機播放模式（shuffle mode）
    player_shuf = RecoverablePlayer()
    cog_shuf = make_cog(player_shuf)
    view_shuf = music_mod.MusicControlView(cog_shuf, player=player_shuf)
    check(hasattr(view_shuf, "btn_shuffle") and view_shuf.btn_shuffle.custom_id == "music:shuffle", "控制面板具備隨機播放按鈕 (CUSTOM_ID_SHUFFLE)")
    check(view_shuf.btn_shuffle.style == music_mod.discord.ButtonStyle.secondary and getattr(player_shuf, "shuffle", False) is False, "隨機播放預設關閉（灰色按鈕）")

    # 點擊開啟隨機播放模式：打亂佇列（不影響當前正在播放曲目）
    t_curr = fake_track("Playing", uri="https://x/playing")
    await cog_shuf._play_track(player_shuf, t_curr, "DJ", 1)
    player_shuf.current = t_curr
    for i in range(10):
        player_shuf.song_queue.append((fake_track(f"QSong-{i}", uri=f"https://x/q{i}"), "DJ", 1))

    it_shuf = make_interaction()
    it_shuf.guild = SimpleNamespace(id=GID, voice_client=player_shuf)
    await view_shuf.toggle_shuffle(it_shuf)
    check(player_shuf.shuffle is True, "點擊按鈕成功切換 player.shuffle 為 True")
    view_shuf.refresh_buttons(player_shuf)
    check(view_shuf.btn_shuffle.style == music_mod.discord.ButtonStyle.primary, "隨機開啟後按鈕刷新為藍色")
    check(player_shuf.current is t_curr, "隨機播放打亂佇列時，當前正在播放曲目保持不變")

    # /music_play 支援 shuffle 參數
    it_play_shuf = make_interaction()
    it_play_shuf.user = SimpleNamespace(id=1, display_name="點歌者")
    it_play_shuf.guild = SimpleNamespace(id=GID, voice_client=player_shuf)
    cog_shuf._check_music_channel = AsyncMock(return_value=True)
    cog_shuf._ensure_player = AsyncMock(return_value=player_shuf)
    cog_shuf._search_one_track = AsyncMock(return_value=fake_track("NewShufSong", uri="https://x/new_shuf"))
    await cog_shuf.play.callback(cog_shuf, it_play_shuf, query="NewShufSong", shuffle=True)
    check(player_shuf.shuffle is True, "/music_play 帶入 shuffle=True 成功啟用隨機播放模式")

    uid_owner = "999000111222333444"
    uid_listener = 888000111222333444
    delete_user_playlist(uid_owner)
    delete_user_playlist(uid_listener)

    pl = create_user_playlist(uid_owner, "測試精選歌單", owner_name="歌單主人", is_public=False)
    code1 = pl["share_code"]
    check(
        len(code1) == 6 and code1.isalnum() and any(c.isalpha() for c in code1) and any(c.isdigit() for c in code1),
        f"建立歌單自動產生英數混合 6 碼分享碼 ({code1})",
    )

    # 新增 3 首歌曲並測試重新排序與刪除
    sample_tracks = [
        cog._playable_to_playlist_dict(fake_track(f"Song-{i}", identifier=f"id_{i}"))
        for i in range(1, 4)
    ]
    pl, added_n, dup_n, overflow_n = add_tracks_to_user_playlist(uid_owner, sample_tracks, owner_name="歌單主人")
    check(added_n == 3 and dup_n == 0 and len(pl["tracks"]) == 3, "成功新增 3 首歌曲至 SQLite 歌單")

    # 測試歌單新增重複歌曲：自動忽略並回報重複首數
    dup_sample = [
        cog._playable_to_playlist_dict(fake_track("Song-1", identifier="id_1")),
        cog._playable_to_playlist_dict(fake_track("Song-New", identifier="id_new")),
    ]
    pl, added_n2, dup_n2, _ = add_tracks_to_user_playlist(uid_owner, dup_sample, owner_name="歌單主人")
    check(added_n2 == 1 and dup_n2 == 1 and len(pl["tracks"]) == 4, "歌單新增曲目時自動忽略重複歌曲 (dup_count=1, added=1)")

    pl, moved = reorder_track_in_user_playlist(uid_owner, 0, 2)
    check(
        moved["title"] == "Song-1" and [t["title"] for t in pl["tracks"]] == ["Song-2", "Song-3", "Song-1", "Song-New"],
        "重新排序歌單曲目成功更新 SQLite 順序",
    )

    pl, removed = remove_track_from_user_playlist(uid_owner, 1)
    check(
        removed["title"] == "Song-3" and [t["title"] for t in pl["tracks"]] == ["Song-2", "Song-1", "Song-New"],
        "刪除指定編號歌曲成功",
    )

    # 測試歌單規格上限為 500 首與自動攔截直播串流
    check(PLAYLIST_MAX_TRACKS == 500, "個人歌單曲目上限為 500 首")
    live_sample = [
        {"title": "24/7 Live Stream", "uri": "https://www.youtube.com/watch?v=live1", "is_stream": True, "length": 0},
        {"title": "Radio Stream", "uri": "https://stream.radio/live", "_is_live_stream": True, "length": 999999999},
    ]
    check(all(is_live_track_data(t) for t in live_sample), "is_live_track_data 正確識別直播串流字典")
    pl_live, added_live, _, _ = add_tracks_to_user_playlist(uid_owner, live_sample, owner_name="歌單主人")
    check(added_live == 0, "自動攔截直播影片加入歌單（add_tracks_to_user_playlist 忽略直播串流）")

    # 測試 Spotify 輸入攔截與提示
    check(music_mod.looks_like_spotify("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"), "looks_like_spotify 正確識別 Spotify 連結")
    it_sp = make_interaction()
    it_sp.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    await cog.music_playlist_add.callback(cog, it_sp, "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
    check(it_sp.response.deferred, "/music_playlist_add 收到 Spotify 網址已 defer")
    check("目前不支援 Spotify 音源" in str(it_sp.followup.send.await_args), "/music_playlist_add 正確提示目前不支援 Spotify 音源")

    it_play_sp = make_interaction()
    it_play_sp.guild_id = GID
    it_play_sp.user = SimpleNamespace(
        id=int(uid_owner),
        display_name="歌單主人",
        voice=SimpleNamespace(channel=SimpleNamespace(id=123)),
    )
    cog._ensure_player = AsyncMock(return_value=RecoverablePlayer())
    await cog.play.callback(cog, it_play_sp, query="https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
    check("目前不支援 Spotify 音源播放" in str(it_play_sp.followup.send.await_args), "/music_play 正確提示目前不支援 Spotify 音源播放")

    # 測試 /music_playlist_add 攔截直播影片
    it_live_add = make_interaction()
    it_live_add.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    live_fake = fake_track("Live Stream Video", identifier="live_id")
    live_fake.is_stream = True
    cog._search_one_track = AsyncMock(return_value=live_fake)
    await cog.music_playlist_add.callback(cog, it_live_add, "https://youtube.com/watch?v=live_id")
    check("直播串流（Live Stream）無法加入個人歌單" in str(it_live_add.followup.send.await_args), "/music_playlist_add 自動攔截直播影片加入歌單")

    # 測試 /music_playlist_add 批次匯入 YouTube 歌單
    it_batch_add = make_interaction()
    it_batch_add.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    mock_batch_tracks = [
        music_mod.YouTubeTrack(title="Song-Batch-1", playable=fake_track("Song-Batch-1", identifier="b1", uri="https://x/b1")),
        music_mod.YouTubeTrack(title="Song-Batch-2", playable=fake_track("Song-Batch-2", identifier="b2", uri="https://x/b2")),
        music_mod.YouTubeTrack(title="Song-1", playable=fake_track("Song-1", identifier="id_1", uri="https://x/Song-1")),  # 重複歌曲
    ]
    cog._fetch_youtube_playlist = AsyncMock(return_value=music_mod.YouTubeFetchResult(tracks=mock_batch_tracks, truncated=False, skipped=1))
    await cog.music_playlist_add.callback(cog, it_batch_add, "https://www.youtube.com/playlist?list=PLtestbatch123")
    check("已成功將 YouTube 播放清單批次匯入" in str(it_batch_add.followup.send.await_args), "/music_playlist_add 成功批次匯入 YouTube 歌單")
    check("成功新增：**2** 首" in str(it_batch_add.followup.send.await_args), "/music_playlist_add 批次匯入正確統計成功新增數")
    check("自動略過重複：**1** 首" in str(it_batch_add.followup.send.await_args), "/music_playlist_add 批次匯入正確統計重複歌曲數")

    # 測試 /music_play 收到多曲 wavelink.Playlist 能夠整批加入佇列
    player_multi = RecoverablePlayer()
    cog_multi = make_cog(player_multi)
    orig_pl_cls = getattr(music_mod.wavelink, "Playlist", None)
    class FakeWavelinkPlaylist:
        def __init__(self, name, tracks):
            self.name = name
            self.tracks = tracks
    music_mod.wavelink.Playlist = FakeWavelinkPlaylist
    fake_wavelink_playlist = FakeWavelinkPlaylist(
        name="SoundCloud 多曲歌單",
        tracks=[
            fake_track("SC-Track-1", uri="https://sc/1"),
            fake_track("SC-Track-2", uri="https://sc/2"),
            fake_track("SC-Track-3", uri="https://sc/3"),
        ]
    )
    cog_multi._ensure_player = AsyncMock(return_value=player_multi)
    cog_multi._check_music_channel = AsyncMock(return_value=True)
    cog_multi._search_one_track = AsyncMock(return_value=fake_wavelink_playlist)
    it_play_multi = make_interaction()
    it_play_multi.guild_id = GID
    it_play_multi.user = SimpleNamespace(id=1, display_name="聽眾")
    await cog_multi.play.callback(cog_multi, it_play_multi, query="https://soundcloud.com/test/sets/my-set")
    check(player_multi.current.title == "SC-Track-1", "/music_play 收到多曲 Playlist 時第一首立即播放")
    check(len(player_multi.song_queue) == 2, "/music_play 收到多曲 Playlist 時其餘曲目依序加入佇列")
    check(player_multi.song_queue[0][0].title == "SC-Track-2" and player_multi.song_queue[1][0].title == "SC-Track-3", "多曲 Playlist 佇列順序正確")
    if orig_pl_cls is not None:
        music_mod.wavelink.Playlist = orig_pl_cls

    # 測試跨伺服器透過 6 碼分享碼解析歌單，並自動為該用戶儲存歌單
    it_play = make_interaction()
    it_play.user = SimpleNamespace(id=uid_listener, display_name="跨服聽眾")
    resolved_pl, err_msg, used_code = cog._resolve_playlist_selection(it_play, code1)
    saved_for_listener = get_saved_playlists_for_user(uid_listener)
    check(
        resolved_pl is not None
        and err_msg is None
        and used_code is True
        and any(str(s["user_id"]) == uid_owner for s in saved_for_listener),
        "在 /music_play 輸入 6 碼分享碼可跨服讀取私人歌單，並自動為該用戶儲存至歌單選單",
    )

    # 測試重新產生分享碼後，舊分享碼立即失效，且他人已儲存的舊連結同步失效
    regen_pl = regenerate_user_playlist_share_code(uid_owner)
    code2 = regen_pl["share_code"]
    check(
        code2 != code1
        and get_playlist_by_share_code(code1) is None
        and get_playlist_by_share_code(code2) is not None
        and len(get_saved_playlists_for_user(uid_listener)) == 0,
        f"重新產生分享碼 ({code1} -> {code2}) 後舊分享碼與他人舊收藏立即失效",
    )

    # 官方歌單：Bot 擁有者可建立多個，所有使用者皆可直接播放，選單排列於個人歌單之後
    from cogs.database import (
        create_official_playlist,
        get_official_playlists,
        rename_official_playlist,
        add_tracks_to_official_playlist,
        remove_track_from_official_playlist,
        reorder_track_in_official_playlist,
        delete_official_playlist,
    )
    off_a = create_official_playlist("官方精選 A", created_by="owner")
    off_b = create_official_playlist("官方精選 B", created_by="owner")
    check(off_a["id"] != off_b["id"] and len(get_official_playlists()) == 2, "官方歌單可建立多個")
    try:
        create_official_playlist("官方精選 a")
        dup_blocked = False
    except ValueError:
        dup_blocked = True
    check(dup_blocked, "官方歌單名稱不分大小寫不可重複")
    off_a, added, dups, _ = add_tracks_to_official_playlist(
        off_a["id"],
        [
            {"title": "Off-1", "uri": "https://x/off1"},
            {"title": "Off-2", "uri": "https://x/off2"},
            {"title": "Off-1 重複", "uri": "https://x/off1"},
            {"title": "Live", "uri": "https://x/live", "is_stream": True},
        ],
    )
    check(added == 2 and dups == 1 and off_a["track_count"] == 2, "官方歌單新增曲目會略過重複與直播")
    off_a, moved = reorder_track_in_official_playlist(off_a["id"], 1, 0)
    check(moved["title"] == "Off-2" and off_a["tracks"][0]["title"] == "Off-2", "官方歌單可重新排序")
    off_a, removed = remove_track_from_official_playlist(off_a["id"], 0)
    check(removed["title"] == "Off-2" and off_a["track_count"] == 1, "官方歌單可刪除單首曲目")
    off_a = rename_official_playlist(off_a["id"], "官方精選 A2")
    check(off_a["name"] == "官方精選 A2", "官方歌單可重新命名")

    it_ac = make_interaction()
    it_ac.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    it_ac.guild = None
    ac_choices = await cog.play_playlist_autocomplete(it_ac, "")
    ac_values = [c.value for c in ac_choices]
    check(
        ac_values[:3] == [f"own:{uid_owner}", f"official:{off_a['id']}", f"official:{off_b['id']}"],
        "/music_play 歌單選單中官方歌單排列於個人歌單之後",
    )
    it_ac_kw = make_interaction()
    it_ac_kw.user = SimpleNamespace(id=424242, display_name="路人")
    it_ac_kw.guild = None
    kw_values = [c.value for c in await cog.play_playlist_autocomplete(it_ac_kw, "官方")]
    check(f"official:{off_a['id']}" in kw_values and f"official:{off_b['id']}" in kw_values, "沒有個人歌單的使用者也能在選單看到官方歌單")

    it_off = make_interaction()
    it_off.user = SimpleNamespace(id=424242, display_name="路人")
    res_off, err_off, used_off = cog._resolve_playlist_selection(it_off, f"official:{off_a['id']}")
    check(res_off is not None and res_off["is_official"] and err_off is None and used_off is False, "任何使用者皆可透過選單值播放官方歌單")
    res_off_name, _, _ = cog._resolve_playlist_selection(it_off, "官方精選 a2")
    check(res_off_name is not None and res_off_name["id"] == off_a["id"], "可直接輸入官方歌單名稱播放")

    player_off = RecoverablePlayer()
    cog_off = make_cog(player_off)
    cog_off._check_music_channel = AsyncMock(return_value=True)
    cog_off._ensure_player = AsyncMock(return_value=player_off)
    cog_off._playlist_dict_to_playable = lambda item: fake_track(item["title"], uri=item["uri"])
    it_off_play = make_interaction()
    it_off_play.user = SimpleNamespace(id=424242, display_name="路人")
    await cog_off.play.callback(cog_off, it_off_play, playlist=f"official:{off_a['id']}")
    notice_off = str(cog_off._panel_notices.get(GID) or "")
    check(getattr(player_off.current, "title", None) == "Off-1", "/music_play 播放官方歌單立即開始播放")
    check("官方歌單" in notice_off, "播放官方歌單時面板通知標示為官方歌單")

    check(delete_official_playlist(off_b["id"]) and len(get_official_playlists()) == 1, "官方歌單可刪除")
    res_gone, err_gone, _ = cog._resolve_playlist_selection(it_off, f"official:{off_b['id']}")
    check(res_gone is None and "官方歌單" in (err_gone or ""), "已刪除的官方歌單回傳友善錯誤訊息")
    delete_official_playlist(off_a["id"])

    # 測試 PlaylistPaginationView / PlaylistEditView / PlaylistRemoveConfirmView 參數容錯與 slash 指令呼叫
    # 1. 驗證傳入 cog (self) 作為第一參數不會報 TypeError
    pv_cog = music_mod.PlaylistPaginationView(cog, int(uid_owner), page=0)
    check(pv_cog.user_id == int(uid_owner), "PlaylistPaginationView 支援 (cog, user_id, ...) 呼叫且不拋 TypeError")
    pv_direct = music_mod.PlaylistPaginationView(int(uid_owner), page=0)
    check(pv_direct.user_id == int(uid_owner), "PlaylistPaginationView 支援 (user_id, ...) 呼叫")

    ev_cog = music_mod.PlaylistEditView(cog, int(uid_owner), page=0)
    check(ev_cog.user_id == int(uid_owner), "PlaylistEditView 支援 (cog, user_id, ...) 呼叫且不拋 TypeError")
    ev_direct = music_mod.PlaylistEditView(int(uid_owner), page=0)
    check(ev_direct.user_id == int(uid_owner), "PlaylistEditView 支援 (user_id, ...) 呼叫")

    rv_cog = music_mod.PlaylistRemoveConfirmView(cog, int(uid_owner), "測試歌單")
    check(rv_cog.user_id == int(uid_owner) and rv_cog.playlist_name == "測試歌單", "PlaylistRemoveConfirmView 支援 (cog, user_id, ...) 呼叫且不拋 TypeError")
    rv_direct = music_mod.PlaylistRemoveConfirmView(int(uid_owner), "測試歌單")
    check(rv_direct.user_id == int(uid_owner) and rv_direct.playlist_name == "測試歌單", "PlaylistRemoveConfirmView 支援 (user_id, ...) 呼叫")

    # 2. 呼叫 /music_playlist 指令回呼驗證
    it_view = make_interaction()
    it_view.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    it_view.original_response = AsyncMock()
    await cog.music_playlist_view.callback(cog, it_view)
    check(it_view.response.send_message.called, "/music_playlist 指令正常發送訊息")
    view_call_kwargs = it_view.response.send_message.call_args.kwargs
    sent_embed = view_call_kwargs.get("embed")
    sent_view = view_call_kwargs.get("view")
    check(isinstance(sent_embed, music_mod.discord.Embed), "/music_playlist 送出之 embed 為 discord.Embed 實例（非 tuple）")
    check(isinstance(sent_view, music_mod.PlaylistPaginationView), "/music_playlist 正確掛載 PlaylistPaginationView")
    panel_btn = next((b for b in sent_view.children if "控制面板" in getattr(b, "label", "")), None)
    check(panel_btn is not None and panel_btn.style == music_mod.discord.ButtonStyle.link and "#personal" in panel_btn.url, "/music_playlist 回覆包含指向個人設定的「前往控制面板」按鈕")

    # 2b. 呼叫 /music_playlist（用戶無歌單情況）
    it_noplist = make_interaction()
    it_noplist.user = SimpleNamespace(id=999999999, display_name="無歌單用戶")
    await cog.music_playlist_view.callback(cog, it_noplist)
    check(it_noplist.response.send_message.called, "/music_playlist 無歌單時正常發送提示訊息")
    noplist_kwargs = it_noplist.response.send_message.call_args.kwargs
    noplist_view = noplist_kwargs.get("view")
    noplist_btn = next((b for b in noplist_view.children if "控制面板" in getattr(b, "label", "")), None) if noplist_view else None
    check(noplist_btn is not None and noplist_btn.style == music_mod.discord.ButtonStyle.link and "#personal" in noplist_btn.url, "/music_playlist 無歌單提示訊息下方包含「前往控制面板」按鈕")

    # 3. 呼叫 /music_playlist_edit 指令回呼驗證
    it_edit = make_interaction()
    it_edit.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    it_edit.original_response = AsyncMock()
    await cog.music_playlist_edit.callback(cog, it_edit, name=None, is_public=None, move_from=None, move_to=None, delete_index=None, regenerate_share_code=False)
    check(it_edit.response.send_message.called, "/music_playlist_edit 指令正常發送訊息")
    edit_call_kwargs = it_edit.response.send_message.call_args.kwargs
    sent_edit_embed = edit_call_kwargs.get("embed")
    sent_edit_view = edit_call_kwargs.get("view")
    check(isinstance(sent_edit_embed, music_mod.discord.Embed), "/music_playlist_edit 送出之 embed 為 discord.Embed 實例（非 tuple）")
    check(isinstance(sent_edit_view, music_mod.PlaylistEditView), "/music_playlist_edit 正確掛載 PlaylistEditView")

    # 4. 呼叫 /music_playlist_remove 指令回呼驗證
    it_remove = make_interaction()
    it_remove.user = SimpleNamespace(id=int(uid_owner), display_name="歌單主人")
    await cog.music_playlist_remove.callback(cog, it_remove)
    check(it_remove.response.send_message.called, "/music_playlist_remove 指令正常發送確認訊息")
    rem_call_kwargs = it_remove.response.send_message.call_args.kwargs
    sent_rem_embed = rem_call_kwargs.get("embed")
    sent_rem_view = rem_call_kwargs.get("view")
    check(isinstance(sent_rem_embed, music_mod.discord.Embed), "/music_playlist_remove 送出之 embed 為 discord.Embed 實例")
    check(isinstance(sent_rem_view, music_mod.PlaylistRemoveConfirmView), "/music_playlist_remove 正確掛載 PlaylistRemoveConfirmView")

    # 5. 測試封面縮圖解析與 Container 右上角排版 (build_now_playing_container)
    from cogs.database import get_track_artwork
    # (a) 驗證 YouTube URL / identifier 自動推導封面縮圖
    t_yt = SimpleNamespace(title="Test YT", uri="https://www.youtube.com/watch?v=dQw4w9WgXcQ", identifier="dQw4w9WgXcQ", artwork=None)
    art_yt = get_track_artwork(t_yt)
    check(art_yt == "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg", "get_track_artwork: 成功從 YouTube 連結自動推導封面縮圖")

    # (b) 驗證已有 artwork 者優先保留
    t_sp = SimpleNamespace(title="Test SP", artwork="https://i.scdn.co/image/abc12345")
    check(get_track_artwork(t_sp) == "https://i.scdn.co/image/abc12345", "get_track_artwork: 保留原生 artwork 網址")

    # (c) 驗證 Container 將封面縮圖作為頂部 Section accessory 置於右上角 (小圖)
    player_art = RecoverablePlayer()
    player_art.current = t_yt
    container = music_mod.build_now_playing_container(player_art)
    top_item = container.children[0]
    check(isinstance(top_item, music_mod.ui.Section), "build_now_playing_container: 頂部為 ui.Section 元件")
    check(isinstance(getattr(top_item, "accessory", None), music_mod.ui.Thumbnail), "build_now_playing_container: 頂部 Section 具有 ui.Thumbnail accessory (右上角小圖)")
    thumb_media = getattr(top_item.accessory, "media", None)
    thumb_url = getattr(thumb_media, "url", None) if hasattr(thumb_media, "url") else str(thumb_media)
    check(thumb_url == "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg", "build_now_playing_container: 縮圖網址正確對應自動推導之封面")

    # 清理測試歌單資料
    delete_user_playlist(uid_owner)
    delete_user_playlist(uid_listener)
    check(get_user_playlist(uid_owner) is None, "刪除歌單成功清除 SQLite 紀錄")


# ---------- 測試 11：潛藏漏洞與邊界條件回歸測試 ----------
async def test_bug_fixes():
    print("\n--- 測試 11: 潛藏漏洞與邊界條件回歸測試 ---")

    # 1. _is_live_track 區分未解析 length=0 曲目與真實直播串流
    check(
        Music._is_live_track({"title": "Unresolved", "length": 0, "is_stream": False, "is_seekable": True}) is False,
        "_is_live_track: length=0 且 is_stream=False 之歌單曲目不誤判為直播 (dict)",
    )
    check(
        Music._is_live_track(SimpleNamespace(title="Unresolved", length=0, is_stream=False, is_seekable=True)) is False,
        "_is_live_track: length=0 且 is_stream=False 之歌單曲目不誤判為直播 (obj)",
    )
    check(
        Music._is_live_track({"title": "RealLive", "length": 0, "is_stream": True, "is_seekable": True}) is True
        and Music._is_live_track(SimpleNamespace(title="NoSeek", length=0, is_stream=False, is_seekable=False)) is True
        and Music._is_live_track({"title": "24h+", "length": 86_400_000, "is_stream": False, "is_seekable": True}) is True,
        "_is_live_track: 真正直播串流／不可跳轉／>=24h 曲目仍正確判定為直播",
    )

    # 2. _run_spotify_import 單曲 YouTube 歌單在播放中匯入不會噴 UnboundLocalError
    player_yt1 = RecoverablePlayer()
    player_yt1.current = fake_track("PlayingNow")
    cog_yt1 = make_cog(player_yt1)
    cog_yt1._notify_panel = AsyncMock(return_value=True)
    it_yt1 = make_interaction()
    single_yt = music_mod.YouTubeTrack(
        title="Single YT Playlist Track",
        playable=fake_track("Single YT Playlist Track", identifier="yt1"),
    )
    cog_yt1._fetch_youtube_playlist = AsyncMock(
        return_value=music_mod.YouTubeFetchResult(tracks=[single_yt], truncated=False, skipped=0)
    )
    cog_yt1._import_tasks[GID] = asyncio.current_task()
    await cog_yt1._run_spotify_import(
        it_yt1,
        player_yt1,
        "youtube",
        "PL1track",
        yt_url="https://www.youtube.com/playlist?list=PL1track",
    )
    cog_yt1._import_tasks.pop(GID, None)
    check(
        len(player_yt1.song_queue) == 1 and cog_yt1._notify_panel.await_count >= 1
        and "第 1 位" in str(cog_yt1._notify_panel.await_args),
        "_run_spotify_import: 單曲 YouTube 歌單在播放中匯入正確記錄佇列位置（無 UnboundLocalError）",
    )

    # 3. 歌單未編碼 SimpleNamespace 曲目解析失敗時安全略過，不拋 AttributeError: extras
    player_res = RecoverablePlayer()
    cog_res = make_cog(player_res)
    cog_res._notify_panel = AsyncMock(return_value=True)
    cog_res._update_panel_ended = AsyncMock(return_value=True)
    ended_ok = fake_track("PrevSong", identifier="prev1")
    dead_ns = SimpleNamespace(
        title="DeadPlaylistTrack",
        author="Artist",
        uri="https://www.youtube.com/watch?v=dead000",
        identifier="dead000",
        length=0,
        is_stream=False,
        is_seekable=True,
        source="youtube",
        artwork=None,
        encoded=None,
        _from_playlist_dict=True,
        _playlist_query="https://www.youtube.com/watch?v=dead000",
    )
    next_valid = fake_track("ValidNext", identifier="valid2", encoded="encoded_valid2")
    player_res.current = ended_ok
    player_res._active_track = ended_ok
    player_res._play_seq = 1
    player_res.song_queue.append((dead_ns, "A", 1))
    player_res.song_queue.append((next_valid, "A", 1))
    cog_res._resolve_playlist_track_obj = AsyncMock(return_value=None)
    await cog_res.on_wavelink_track_end(SimpleNamespace(player=player_res, reason="finished", track=ended_ok))
    check(
        player_res.current is next_valid and player_res.advancing is False,
        "on_wavelink_track_end: 無法解析之未編碼歌單曲目自動略過並接續下一首",
    )
    check(
        cog_res.bot.notify_owner_error.await_count == 0
        and any("無法載入" in str(call) for call in cog_res._notify_panel.await_args_list),
        "on_wavelink_track_end: 歌單曲目無法解析時只在面板提示略過、不驚動開發者錯誤通報",
    )

    # 佇列只剩無法解析的曲目時應收尾面板並清乾淨狀態
    player_res.song_queue.clear()
    dead_only = SimpleNamespace(**dead_ns.__dict__)
    player_res.song_queue.append((dead_only, "A", 1))
    await cog_res.on_wavelink_track_end(SimpleNamespace(player=player_res, reason="finished", track=next_valid))
    check(
        player_res.current is None and player_res.advancing is False and cog_res._update_panel_ended.await_count == 1,
        "on_wavelink_track_end: 剩餘佇列皆無法解析時正確收尾面板並釋放 advancing 狀態",
    )

    # 4. player.channel 為 None 時的安全防護（interaction_check / leave / _ensure_player）
    player_none_ch = RecoverablePlayer()
    player_none_ch.channel = None
    player_none_ch.current = fake_track("Playing")
    player_none_ch.disconnect = AsyncMock()
    cog_none_ch = make_cog(player_none_ch)
    view_none_ch = music_mod.MusicControlView(cog_none_ch, player=player_none_ch)
    it_panel_none = make_interaction()
    it_panel_none.guild = SimpleNamespace(id=GID, voice_client=player_none_ch)
    it_panel_none.message = MagicMock()
    it_panel_none.message.edit = AsyncMock()
    allowed = await view_none_ch.interaction_check(it_panel_none)
    check(
        allowed is False and it_panel_none.response.send_message.await_count == 1,
        "MusicControlView.interaction_check: player.channel 為 None 時安全回傳 False 不崩潰",
    )

    it_leave_none = make_interaction()
    it_leave_none.guild = SimpleNamespace(id=GID, voice_client=player_none_ch)
    cog_none_ch._check_music_channel = AsyncMock(return_value=True)
    cog_none_ch._update_panel_ended = AsyncMock(return_value=True)
    await cog_none_ch.leave.callback(cog_none_ch, it_leave_none)
    check(
        player_none_ch.disconnect.await_count == 1 and it_leave_none.response.send_message.await_count == 1,
        "/music_leave: voice_client.channel 為 None 時仍能正常離開語音",
    )

    # 5. /music_play 拒絕 Spotify 連結時不先加入語音房且清掉公開 thinking 訊息
    player_sp = RecoverablePlayer()
    cog_sp = make_cog(player_sp)
    cog_sp._check_music_channel = AsyncMock(return_value=True)
    cog_sp._ensure_player = AsyncMock(return_value=player_sp)
    it_sp_play = make_interaction()
    it_sp_play.guild_id = GID
    await cog_sp.play.callback(cog_sp, it_sp_play, query="https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
    check(
        cog_sp._ensure_player.await_count == 0
        and it_sp_play.delete_original_response.await_count == 1
        and it_sp_play.followup.send.await_args.kwargs.get("ephemeral") is True,
        "/music_play 阻擋 Spotify 連結前不建立語音連線，並以 ephemeral 清除公開思考訊息",
    )

    # 6. RequesterApprovalView / StopVoteView timeout(message=None) 與多伺服器狀態隔離
    cog_iso = make_cog(RecoverablePlayer())
    shared_track_g1 = fake_track("SharedTrack", identifier="shared_123")
    shared_track_g2 = fake_track("SharedTrack", identifier="shared_123")
    p_g1 = RecoverablePlayer()
    p_g1.guild = SimpleNamespace(id=101)
    p_g1.current = shared_track_g1
    p_g2 = RecoverablePlayer()
    p_g2.guild = SimpleNamespace(id=202)
    p_g2.current = shared_track_g2

    req_view_g1 = music_mod.RequesterApprovalView(cog_iso, requester_id=50, requester_name="U50", track=shared_track_g1, guild_id=101)
    cog_iso._register_control_request(50, "暫停", req_view_g1, guild_id=101)
    check(
        cog_iso._control_request_key(202, 50) not in cog_iso._pending_requests,
        "不同伺服器同一點歌者之暫停請求鎖彼此隔離",
    )
    await req_view_g1.on_timeout()  # message=None 時也應清除待決定狀態並標記拒絕鎖
    check(
        req_view_g1.decided is True
        and cog_iso._control_request_key(101, 50) not in cog_iso._pending_requests
        and cog_iso._is_track_rejected(p_g1) is True
        and cog_iso._is_track_rejected(p_g2) is False,
        "RequesterApprovalView.on_timeout: message=None 時仍清理請求鎖，且拒絕鎖按 guild_id 隔離",
    )

    vote_executed = False
    stop_view_g1 = music_mod.StopVoteView(cog_iso, 101, 1, "Initiator", {1, 2}, track=shared_track_g1)
    async def on_stop_ok():
        nonlocal vote_executed
        vote_executed = True
    stop_view_g1.on_approved = on_stop_ok
    cog_iso._register_stop_vote(101, stop_view_g1)
    await stop_view_g1.on_timeout()  # message=None 時也應釋放 _stop_votes 並執行回呼
    check(
        stop_view_g1.finished is True and 101 not in cog_iso._stop_votes and vote_executed is True,
        "StopVoteView.on_timeout: message=None 時仍完成結算並釋放 _stop_votes",
    )

    # 7. _bump_panel 非 429 失敗停止重試 + progress_update_loop 不覆寫已結束面板
    player_bump_err = RecoverablePlayer()
    player_bump_err.current = fake_track("Playing")
    cog_bump_err = make_cog(player_bump_err)
    bad_ch = MagicMock()
    bad_ch.id = 10
    bad_ch.last_message_id = 50
    http_403 = music_mod.discord.HTTPException(SimpleNamespace(status=403, reason="Forbidden"), "Missing Access")
    bad_ch.send = AsyncMock(side_effect=http_403)
    cog_bump_err.bot.get_channel = lambda cid: bad_ch if cid == 10 else None
    cog_bump_err.panel_messages[GID] = (10, 20)
    cog_bump_err._bump_trigger_msgs[GID] = {50}
    cog_bump_err._bump_due_at[GID] = 1.0
    await cog_bump_err._bump_panel(GID)
    check(
        GID not in cog_bump_err._bump_trigger_msgs and GID not in cog_bump_err._bump_due_at,
        "_bump_panel: 遇到非 429 HTTP 錯誤 (403) 會停止重複置底排程，避免無限重試洗版",
    )

    # 驗證 MusicControlView.skip 在 advancing=True 時防連點重複 skip
    player_dbl = RecoverablePlayer()
    player_dbl.advancing = True
    player_dbl.skip = AsyncMock()
    cog_dbl = make_cog(player_dbl)
    view_dbl = music_mod.MusicControlView(cog_dbl, player=player_dbl)
    it_dbl = make_interaction()
    it_dbl.guild = SimpleNamespace(id=GID, voice_client=player_dbl)
    await view_dbl.skip(it_dbl)
    check(
        player_dbl.skip.await_count == 0 and it_dbl.response.send_message.await_count == 1,
        "MusicControlView.skip: advancing 換歌期間阻擋連點重複跳過",
    )

    # 驗證 progress_update_loop 與 _update_panel_ended 受 _panel_locks 同步保護
    player_lock = RecoverablePlayer()
    player_lock.current = fake_track("LockTrack", length=120000)
    player_lock.position = 10000
    cog_lock = Music(MagicMock())
    panel_msg = MagicMock()
    panel_msg.id = 20
    edit_called = 0
    async def tracked_edit(**kw):
        nonlocal edit_called
        edit_called += 1
    panel_msg.edit = tracked_edit
    partial_msg = MagicMock()
    partial_msg.edit = AsyncMock()
    lock_ch = MagicMock()
    lock_ch.id = 10
    lock_ch.fetch_message = AsyncMock(return_value=panel_msg)
    lock_ch.get_partial_message = MagicMock(return_value=partial_msg)
    lock_guild = SimpleNamespace(id=GID, voice_client=player_lock)
    cog_lock.bot.get_guild = lambda cid: lock_guild if cid == GID else None
    cog_lock.bot.get_channel = lambda cid: None
    fetch_started = asyncio.Event()
    allow_fetch_finish = asyncio.Event()
    async def slow_fetch_channel(cid):
        fetch_started.set()
        await allow_fetch_finish.wait()
        return lock_ch
    cog_lock.bot.fetch_channel = slow_fetch_channel
    cog_lock.panel_messages[GID] = (10, 20)

    # 模擬 fetch_channel 等待期間另一個協程執行 _update_panel_ended 清空 panel_messages，
    # progress_update_loop 進入面板鎖二次檢查後必須放棄 edit，不得覆寫已結束面板
    loop_task = asyncio.create_task(cog_lock.progress_update_loop.coro(cog_lock))
    await asyncio.wait_for(fetch_started.wait(), timeout=2.0)
    cog_lock.panel_messages.pop(GID, None)
    cog_lock._clear_player_playback_state(player_lock)
    allow_fetch_finish.set()
    await loop_task
    check(
        partial_msg.edit.await_count == 0,
        "progress_update_loop 與 _update_panel_ended 受面板鎖保護，結束後不會被舊進度條覆寫",
    )

    # 8. 語音交握穩定性：Gateway 亂序、404 Session Lost 不退房、閒置探測與連線重試防護
    orig_pool_nodes = dict(getattr(music_mod.wavelink.Pool, "nodes", {}))
    try:
        # 8a. VOICE_SERVER_UPDATE 先於 VOICE_STATE_UPDATE 抵達時仍能完成交握
        fake_node = SimpleNamespace(
            identifier="test_voice_node",
            status=SimpleNamespace(name="CONNECTED"),
            _session_id="sess_ok",
            _players={},
            players={},
            _inactive_channel_tokens=3,
            _inactive_player_timeout=300,
            _update_player=AsyncMock(),
            _destroy_player=AsyncMock(),
        )
        music_mod.wavelink.Pool.nodes = {"test_voice_node": fake_node}

        bot_v = MagicMock()
        bot_v.user = SimpleNamespace(id=999)
        bot_v.get_channel = lambda cid: None  # 刻意回傳 None，驗證既有 player.channel 不會被洗掉
        cog_v = Music(bot_v)
        guild_v = SimpleNamespace(id=GID, voice_client=None, change_voice_state=AsyncMock())
        voice_ch_v = SimpleNamespace(id=555, guild=guild_v)

        player_cls_v = cog_v._get_player_cls()
        vp = player_cls_v(bot_v, voice_ch_v, nodes=[fake_node])
        vp._guild = guild_v
        vp.channel = voice_ch_v

        # Gateway 先送 VOICE_SERVER_UPDATE 再送 VOICE_STATE_UPDATE
        await vp.on_voice_server_update({"token": "tok_1", "endpoint": "ep_1"})
        check(
            fake_node._update_player.await_count == 0 and not vp._connection_event.is_set(),
            "_StableVoicePlayer: 僅收到 VOICE_SERVER_UPDATE 尚無 session_id 時等待 STATE 事件",
        )
        await vp.on_voice_state_update({"channel_id": "555", "session_id": "v_sess_1"})
        check(
            fake_node._update_player.await_count == 1
            and vp._connection_event.is_set()
            and vp._connected is True
            and vp.channel is voice_ch_v,
            "_StableVoicePlayer: VOICE_SERVER_UPDATE 先到、VOICE_STATE_UPDATE 後到時仍能觸發 _update_player 並保留 channel",
        )

        # 8b. 語音交握期間遭遇 404 Session Lost 時不呼叫 disconnect() 踢出機器人，而是重建 Session 並重送成功
        fake_node._update_player = AsyncMock(side_effect=[SessionLostError(), None])
        vp2 = player_cls_v(bot_v, voice_ch_v, nodes=[fake_node])
        vp2._guild = guild_v
        vp2.channel = voice_ch_v
        vp2.disconnect = AsyncMock()
        cog_v._ensure_node_session_ready = AsyncMock(return_value=True)

        await vp2.on_voice_state_update({"channel_id": "555", "session_id": "v_sess_2"})
        await vp2.on_voice_server_update({"token": "tok_2", "endpoint": "ep_2"})
        check(
            vp2.disconnect.await_count == 0
            and cog_v._ensure_node_session_ready.await_count == 1
            and cog_v._ensure_node_session_ready.await_args.kwargs.get("force_reset") is True
            and fake_node._update_player.await_count == 2
            and vp2._connection_event.is_set()
            and vp2._connected is True,
            "_StableVoicePlayer: 交握遭遇 404 Session Lost 時不踢出語音房，自動重建 Session 並重送完成連線",
        )

        # 8c. 若重建後仍失敗，立即 set _connection_event 解除阻塞且不呼 disconnect（避免卡死 30 秒逾時）
        fake_node._update_player = AsyncMock(side_effect=RuntimeError("boom_voice"))
        vp3 = player_cls_v(bot_v, voice_ch_v, nodes=[fake_node])
        vp3._guild = guild_v
        vp3.channel = voice_ch_v
        vp3.disconnect = AsyncMock()
        await vp3.on_voice_state_update({"channel_id": "555", "session_id": "v_sess_3"})
        await vp3.on_voice_server_update({"token": "tok_3", "endpoint": "ep_3"})
        check(
            vp3.disconnect.await_count == 0
            and vp3._connection_event.is_set()
            and vp3._connected is False
            and isinstance(vp3._last_voice_update_error, RuntimeError),
            "_StableVoicePlayer: _update_player 失敗時立即喚醒 _connection_event 並記錄錯誤，避免乾等 30 秒",
        )

        # 8d. 閒置狀態（node.players 為空）下 node_health_check 仍主動探測並修復已失效的 Session
        idle_socket = SimpleNamespace(closed=False, close=AsyncMock())
        idle_node = SimpleNamespace(
            identifier="idle_n1",
            uri="http://localhost:2333",
            status=SimpleNamespace(name="CONNECTED"),
            _session_id="expired_sess",
            players={},
            _websocket=SimpleNamespace(socket=idle_socket),
            fetch_players=AsyncMock(side_effect=SessionLostError()),
        )
        music_mod.wavelink.Pool.nodes = {"idle_n1": idle_node}
        cog_idle = Music(MagicMock())
        cog_idle.bot.notify_owner_error = AsyncMock()
        await cog_idle.node_health_check.coro(cog_idle)
        check(
            idle_node.fetch_players.await_count == 1
            and idle_socket.close.await_count == 1
            and idle_node._session_id is None,
            "node_health_check: 閒置無播放器期間仍主動探測 Session，遭遇 404 立即關閉舊 WebSocket 重建",
        )

        # 8e. _connect_voice_channel 首次失敗自動清理並重試成功，且連線期間忽略自身 on_voice_state_update 干擾
        bot_conn = MagicMock()
        bot_conn.user = SimpleNamespace(id=999)
        cog_conn = Music(bot_conn)
        cog_conn._ensure_node_session_ready = AsyncMock(return_value=True)
        cleanup_mock = AsyncMock()
        cog_conn._cleanup_guild_voice_and_player = cleanup_mock
        connected_player = SimpleNamespace(channel=None, connected=True)
        guild_conn = SimpleNamespace(id=GID, voice_client=None, change_voice_state=AsyncMock())

        connect_calls = 0

        async def flaky_channel_connect(*, cls=None):
            nonlocal connect_calls
            connect_calls += 1
            # 模擬連線期間 Discord Gateway 觸發機器人自身的 voice_state_update
            await cog_conn.on_voice_state_update(
                SimpleNamespace(id=999, guild=guild_conn),
                SimpleNamespace(channel=None),
                SimpleNamespace(channel=SimpleNamespace(id=777)),
            )
            if connect_calls == 1:
                raise RuntimeError("transient handshake failure")
            return connected_player

        ch_conn = SimpleNamespace(id=777, connect=flaky_channel_connect)
        res_player = await cog_conn._connect_voice_channel(guild_conn, ch_conn)
        check(
            res_player is connected_player
            and connect_calls == 2
            and cleanup_mock.await_count == 1
            and GID not in cog_conn._connecting_guilds,
            "_connect_voice_channel: 連線期間不觸發自身清理，首次失敗後自動清理重試第 2 次成功",
        )
    finally:
        music_mod.wavelink.Pool.nodes = orig_pool_nodes

    # 9. 控制面板節流、PartialMessage 優先與狀態簽章去重（防止 429）
    orig_monotonic = music_mod.time.monotonic
    try:
        base_mono = orig_monotonic() + 1000.0
        now = [base_mono]
        music_mod.time.monotonic = lambda: now[0]

        player_rl = FakePlayer()
        player_rl.shuffle = False
        player_rl.current = fake_track("ThrottleTrack", length=200000)
        player_rl.position = 10000
        player_rl.channel = SimpleNamespace(members=[SimpleNamespace(bot=False)])

        partial_msg = MagicMock()
        partial_msg.edit = AsyncMock()
        rl_ch = MagicMock()
        rl_ch.id = 10
        rl_ch.fetch_message = AsyncMock()
        rl_ch.get_partial_message = MagicMock(return_value=partial_msg)

        bot_rl = MagicMock()
        bot_rl.user = SimpleNamespace(id=999)
        guild_rl = SimpleNamespace(id=GID, voice_client=player_rl)
        bot_rl.get_guild = lambda gid: guild_rl if gid == GID else None
        bot_rl.get_channel = lambda cid: rl_ch if cid == 10 else None
        bot_rl.notify_owner_error = AsyncMock()

        cog_rl = Music(bot_rl)
        cog_rl.panel_messages[GID] = (10, 20)

        await cog_rl._sync_panel(GID, player_rl)
        check(
            partial_msg.edit.await_count == 1
            and rl_ch.fetch_message.await_count == 0
            and GID in cog_rl._last_panel_edit_at
            and GID in cog_rl._last_panel_state,
            "_sync_panel 優先使用 PartialMessage 編輯（免 GET）並記錄編輯時間與狀態簽章",
        )

        now[0] += 2.0
        await cog_rl._sync_panel(GID, player_rl)
        check(
            partial_msg.edit.await_count == 1,
            "_sync_panel 相同狀態於最短編輯間隔內跳過重複 PATCH",
        )

        now[0] += 3.0  # 距上次編輯僅 5 秒（< PANEL_PROGRESS_MIN_INTERVAL）
        player_rl.position = 40000
        await cog_rl.progress_update_loop.coro(cog_rl)
        check(
            partial_msg.edit.await_count == 1,
            "progress_update_loop 尊重 _sync_panel 編輯時間，最短間隔內即使進度條改變亦不 PATCH",
        )

        now[0] = base_mono + music_mod.PANEL_PROGRESS_MIN_INTERVAL + 1.0
        await cog_rl.progress_update_loop.coro(cog_rl)
        check(
            partial_msg.edit.await_count == 2 and rl_ch.fetch_message.await_count == 0,
            "超過 PANEL_PROGRESS_MIN_INTERVAL 後 progress_update_loop 透過 PartialMessage 正常更新",
        )

        # 10. 模擬 discord.py 內部因 429 retry_after 睡眠造成 edit 耗時 >= PANEL_EDIT_SLOW_THRESHOLD
        async def slow_429_retry_edit(**kw):
            now[0] += 5.7

        partial_msg.edit = AsyncMock(side_effect=slow_429_retry_edit)
        now[0] += music_mod.PANEL_PROGRESS_MIN_INTERVAL + 1.0
        player_rl.position = 80000
        await cog_rl.progress_update_loop.coro(cog_rl)
        edit_done_at = now[0]
        cooldown_until = cog_rl._rate_limit_until.get(GID, 0.0)
        check(
            partial_msg.edit.await_count == 1
            and cooldown_until >= edit_done_at + music_mod.PANEL_RATE_LIMIT_BACKOFF - 0.01,
            "edit 耗時達慢速閾值時自動偵測 Discord 內部 429 重試並設定退避冷卻",
        )

        # 退避期間內（即使已超過 PANEL_PROGRESS_MIN_INTERVAL）仍阻擋 progress_update_loop 與非互動 _sync_panel
        now[0] = edit_done_at + music_mod.PANEL_PROGRESS_MIN_INTERVAL + 0.1
        player_rl.position = 120000
        cog_rl._panel_notices[GID] = "冷卻測試提示"
        await cog_rl.progress_update_loop.coro(cog_rl)
        await cog_rl._sync_panel(GID, player_rl)
        check(
            partial_msg.edit.await_count == 1,
            "429 自動退避期間同時擋下 progress_update_loop 與非互動式 _sync_panel",
        )

        # 退避期間曲目結束看門狗仍可正常運作
        cog_rl.on_wavelink_track_end = AsyncMock()
        player_rl.position = 200000
        await cog_rl.progress_update_loop.coro(cog_rl)
        now[0] += 4.1  # 總計經過 14.2 秒，仍在 15 秒退避冷卻內
        await cog_rl.progress_update_loop.coro(cog_rl)
        check(
            cog_rl.on_wavelink_track_end.await_count == 1 and partial_msg.edit.await_count == 1,
            "429 自動退避期間曲目結束看門狗仍可觸發換歌且不送出面板 PATCH",
        )
    finally:
        music_mod.time.monotonic = orig_monotonic

    # 11. _play_user_playlist 閒置首播先掛佇列與通知再起播，避免與 on_wavelink_track_start 連續重複編輯
    player_pl = FakePlayer()
    player_pl.shuffle = False
    target_ch = MagicMock()
    target_ch.id = 88
    sent_panel = MagicMock()
    sent_panel.id = 999
    target_ch.send = AsyncMock(return_value=sent_panel)
    partial_pl = MagicMock()
    partial_pl.edit = AsyncMock()
    target_ch.get_partial_message = MagicMock(return_value=partial_pl)
    player_pl.home_channel = target_ch

    bot_pl = MagicMock()
    bot_pl.user = SimpleNamespace(id=999)
    guild_pl = SimpleNamespace(id=GID, voice_client=player_pl)
    bot_pl.get_guild = lambda gid: guild_pl if gid == GID else None
    bot_pl.get_channel = lambda cid: target_ch if cid == 88 else None
    bot_pl.notify_owner_error = AsyncMock()

    cog_pl = Music(bot_pl)
    cog_pl._playlist_dict_to_playable = lambda item: fake_track(
        item["title"], uri=item["uri"], identifier=item["identifier"]
    )

    seen_queue_len_on_play = None
    seen_notice_on_play = None
    orig_play = player_pl.play

    async def play_and_trigger_start(trk):
        nonlocal seen_queue_len_on_play, seen_notice_on_play
        seen_queue_len_on_play = len(player_pl.song_queue)
        seen_notice_on_play = cog_pl._panel_notices.get(GID)
        await orig_play(trk)
        await cog_pl._sync_panel(GID, player_pl)

    player_pl.play = play_and_trigger_start
    inter_pl = SimpleNamespace(
        user=SimpleNamespace(id=55, display_name="測試用戶"),
        guild=guild_pl,
        delete_original_response=AsyncMock(),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    pl_data = {
        "user_id": 55,
        "owner_name": "測試用戶",
        "name": "測試歌單",
        "tracks": [
            {"title": "Track1", "uri": "https://x/1", "identifier": "id1"},
            {"title": "Track2", "uri": "https://x/2", "identifier": "id2"},
            {"title": "Track3", "uri": "https://x/3", "identifier": "id3"},
        ],
    }
    try:
        await cog_pl._play_user_playlist(inter_pl, player_pl, pl_data)
        check(
            seen_queue_len_on_play == 2
            and bool(seen_notice_on_play)
            and "測試歌單" in seen_notice_on_play
            and target_ch.send.await_count == 1
            and partial_pl.edit.await_count == 0,
            "_play_user_playlist 閒置首播合併送出通知與待播佇列，僅建置 1 次面板無重複 PATCH",
        )
    finally:
        for t in list(cog_pl._panel_notice_tasks.values()):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass

    # 12 & 13. _StableVoicePlayer 換歌重置進度、過濾舊歌殘留 playerUpdate、暫停/續播與 Seek 進度同步
    orig_nodes_pos = dict(getattr(music_mod.wavelink.Pool, "nodes", {}))
    try:
        fake_pos_node = SimpleNamespace(
            identifier="test_pos_node",
            status=SimpleNamespace(name="CONNECTED"),
            _session_id="sess_pos",
            _players={},
            players={},
            _inactive_channel_tokens=3,
            _inactive_player_timeout=300,
            _update_player=AsyncMock(),
            _destroy_player=AsyncMock(),
        )
        music_mod.wavelink.Pool.nodes = {"test_pos_node": fake_pos_node}

        bot_pos = MagicMock()
        bot_pos.user = SimpleNamespace(id=999)
        cog_pos = Music(bot_pos)
        cog_pos._sync_panel = AsyncMock()
        guild_pos = SimpleNamespace(id=GID, voice_client=None, change_voice_state=AsyncMock())
        voice_ch_pos = SimpleNamespace(
            id=666, guild=guild_pos, members=[SimpleNamespace(id=1, bot=False)]
        )

        stable_cls = cog_pos._get_player_cls()
        vp_pos = stable_cls(bot_pos, voice_ch_pos, nodes=[fake_pos_node])
        vp_pos._guild = guild_pos
        vp_pos.channel = voice_ch_pos
        vp_pos._connected = True
        vp_pos.song_queue = deque()
        vp_pos.end_intent = None
        vp_pos.loop_mode = "off"
        guild_pos.voice_client = vp_pos
        cog_pos.panel_messages[GID] = (10, 20)

        def _mk_playable(title: str, identifier: str, length: int, encoded: str):
            return music_mod.wavelink.Playable(
                {
                    "encoded": encoded,
                    "info": {
                        "identifier": identifier,
                        "isSeekable": True,
                        "author": "A",
                        "length": length,
                        "isStream": False,
                        "position": 0,
                        "title": title,
                        "uri": f"https://x/{title}",
                        "artworkUrl": None,
                        "isrc": None,
                        "sourceName": "youtube",
                    },
                    "pluginInfo": {},
                    "userData": {},
                }
            )

        t_prev = _mk_playable("PrevSong", "id_prev", 240000, "enc_prev")
        t_next_short = _mk_playable("NextShort", "id_next_s", 180000, "enc_next_s")

        cog_pos._last_panel_edit_at[GID] = music_mod.time.monotonic()

        # 先播放 240 秒的前一首歌並收到 Lavalink 結尾進度回報（模擬已播放 240 秒）
        await cog_pos._play_track(vp_pos, t_prev, "測試者", 7)
        vp_pos._track_started_mono -= 240.0
        prev_upd = SimpleNamespace(player=vp_pos, position=240000, ping=10)
        await cog_pos.on_wavelink_player_update(prev_upd)
        await vp_pos._update_event(prev_upd)
        check(vp_pos._last_position == 240000, "前一首歌正常記錄結束位置 240,000 ms")

        # 換成 180 秒的新歌：進度必須立刻歸零，且換歌 3 秒內若收到舊歌在途 playerUpdate (235,000 ms) 應忽略
        await cog_pos._play_track(vp_pos, t_next_short, "測試者", 7)
        check(
            vp_pos._last_position == 0 and vp_pos.position < 5000 and vp_pos._last_lavalink_update_mono == 0.0,
            "_StableVoicePlayer 換歌時重置 _last_position 與遙測時間戳，不沿用上一首進度",
        )
        stale_upd = SimpleNamespace(player=vp_pos, position=235000, ping=10)
        await cog_pos.on_wavelink_player_update(stale_upd)
        await vp_pos._update_event(stale_upd)
        orig_track_end_fn = cog_pos.on_wavelink_track_end
        cog_pos.on_wavelink_track_end = AsyncMock()
        try:
            await cog_pos.progress_update_loop.coro(cog_pos)
        finally:
            wd_called_on_stale = cog_pos.on_wavelink_track_end.await_count
            cog_pos.on_wavelink_track_end = orig_track_end_fn
        check(
            vp_pos._last_position == 0
            and vp_pos.position < 5000
            and vp_pos._last_lavalink_update_mono == 0.0
            and wd_called_on_stale == 0,
            "換歌 3 秒內收到上一首殘留高進度 playerUpdate 會被攔截，不會讓看門狗誤切新歌",
        )

        # 模擬新歌正常播放 30 秒後收到 30,000 ms 回報，接著暫停 180 秒再續播：進度不可把暫停時間算進去而衝到 100%
        vp_pos._track_started_mono -= 30.0
        valid_upd = SimpleNamespace(player=vp_pos, position=30000, ping=10)
        await cog_pos.on_wavelink_player_update(valid_upd)
        await vp_pos._update_event(valid_upd)
        await vp_pos.pause(True)
        vp_pos._last_update -= 180_000_000_000  # 模擬暫停經過 180 秒
        await vp_pos.pause(False)
        check(
            vp_pos.paused is False and 29000 <= vp_pos.position < 40000,
            "_StableVoicePlayer Pause -> Resume 重置單調時鐘基準，長時間暫停後續播不會暴衝到 100%",
        )

        # 曲尾往回 Seek：同步更新進度並清除看門狗逾期紀錄
        cog_pos._track_overdue_since[GID] = (t_next_short, music_mod.time.monotonic() - 3.5, 180000)
        await vp_pos.seek(90000)
        check(
            GID not in cog_pos._track_overdue_since
            and vp_pos._last_position == 90000
            and vp_pos._last_raw_lavalink_pos == 90000
            and 89000 <= vp_pos.position < 95000,
            "_StableVoicePlayer seek 後同步更新進度基準並清除看門狗逾期紀錄",
        )
    finally:
        music_mod.wavelink.Pool.nodes = orig_nodes_pos

    # 14. 一般非直播歌曲中途異常結束（無意圖）自動從斷點續播 + 看門狗不誤切中途斷流
    player_mid = RecoverablePlayer()
    cog_mid = make_cog(player_mid)
    cog_mid._last_panel_edit_at[GID] = music_mod.time.monotonic()
    t_mid = fake_track("MidCut", identifier="id_cut", length=240000, is_seekable=True)
    t_queued_nxt = fake_track("QueuedNext", identifier="id_q_nxt", length=180000)
    await cog_mid._play_track(player_mid, t_mid, "測試者", 7)
    player_mid.song_queue.append((t_queued_nxt, "測試者", 7))
    player_mid._track_started_mono -= 60.0
    await cog_mid.on_wavelink_player_update(SimpleNamespace(player=player_mid, position=60000))

    # 若本地時鐘頂到結尾但 Lavalink 最後位置仍停在 60 秒（距離 240 秒 > 15 秒），看門狗不可當作播完切歌
    player_mid.channel = SimpleNamespace(members=[SimpleNamespace(bot=False)])
    player_mid.position = 240000
    cog_mid._track_overdue_since[GID] = (t_mid, music_mod.time.monotonic() - 10.0, 240000)
    await cog_mid.progress_update_loop.coro(cog_mid)
    check(
        player_mid.current is t_mid and len(player_mid.song_queue) == 1 and GID not in cog_mid._track_overdue_since,
        "看門狗偵測到 Lavalink 實際進度停在中途（距結尾 > 15 秒）時不會誤切下一首",
    )

    # 模擬中途異常收到無意圖 finished（wavelink 會先清掉 _current）：自動從 ~60 秒續播，不跳到下一首
    player_mid.current = None
    await cog_mid.on_wavelink_track_end(SimpleNamespace(player=player_mid, reason="finished", track=t_mid))
    last_start_arg = player_mid.play_calls[-1][1].get("start", 0) if player_mid.play_calls else 0
    check(
        player_mid.current is t_mid
        and len(player_mid.song_queue) == 1
        and 60000 <= last_start_arg < 65000,
        "一般可跳轉曲目於播放中途異常結束時自動從斷點續播，不會提早切到下一首歌",
    )

    # 15. on_wavelink_track_end 重入防護還原 _current 與同名不同 ID 曲目區分
    player_g = RecoverablePlayer()
    cog_g = make_cog(player_g)
    same_name_1 = fake_track("Amore", identifier="yt_amore_1", uri="https://www.youtube.com/watch?v=yt_amore_1", author="SingerA")
    same_name_2 = fake_track("Amore", identifier="yt_amore_2", uri="https://www.youtube.com/watch?v=yt_amore_2", author="SingerB")
    check(
        Music._is_same_track(same_name_1, same_name_2) is False,
        "_is_same_track: 同歌名但 identifier 不同時嚴格判定為不同曲目",
    )
    check(
        Music._is_same_track(SimpleNamespace(title="TrackA", identifier=""), SimpleNamespace(title="TrackB", identifier="")) is False,
        "_is_same_track: 皆為空字串 identifier 且標題不同時不會誤判同一首",
    )

    await cog_g._play_track(player_g, same_name_2, "測試者", 7)
    # 情境 A：advancing=True 期間收到會把 _current 清為 None 的事件，必須還原 _current 防止誤判閒置
    player_g.advancing = True
    player_g._current = None
    player_g.current = None
    await cog_g.on_wavelink_track_end(SimpleNamespace(player=player_g, reason="finished", track=same_name_1))
    player_g.advancing = False
    check(
        player_g.current is same_name_2 and cog_g._is_player_idle(player_g) is False,
        "advancing 期間收到遲到 TrackEndEvent 時仍還原 current，避免誤判播放器閒置",
    )
    # 情境 B：同名但不同 ID 的上一首延遲 TrackEndEvent 不得切掉正在播放的新歌
    player_g.current = None
    await cog_g.on_wavelink_track_end(SimpleNamespace(player=player_g, reason="finished", track=same_name_1))
    check(
        player_g.current is same_name_2,
        "同名但不同 identifier 的舊 TrackEndEvent 不會誤切當前正在播放的新歌",
    )


def test_youtube_playlist_helpers():
    pu = music_mod.parse_youtube_playlist_url
    check(pu("https://www.youtube.com/playlist?list=PLabc123") == "https://www.youtube.com/playlist?list=PLabc123", "YouTube /playlist 網址可辨識")
    check(pu("https://www.youtube.com/watch?v=abc&list=PLabc") == "https://www.youtube.com/playlist?list=PLabc", "watch 網址帶 list 正確正規化為播放清單")
    check(pu("https://youtu.be/abc?list=PLabc") == "https://www.youtube.com/playlist?list=PLabc", "youtu.be 網址帶 list 正確正規化為播放清單")
    check(pu("https://music.youtube.com/watch?v=abc&list=PLabc") == "https://www.youtube.com/playlist?list=PLabc", "music.youtube.com 網址帶 list 正確正規化")
    check(pu("<https://www.youtube.com/watch?v=abc&list=PLabc>") == "https://www.youtube.com/playlist?list=PLabc", "角括號包覆之 YouTube 網址正確解析")
    check(pu("https://www.youtube.com/watch?v=abc&list=RDabc") is None, "list=RD 合輯不視為播放清單")
    check(pu("https://www.youtube.com/playlist?list=RDabc") is None, "/playlist?list=RD 合輯不視為播放清單")
    check(pu("https://www.youtube.com/watch?v=abc") is None, "無 list 參數之單曲網址不視為播放清單")
    check(pu("周杰倫 晴天") is None, "一般關鍵字不是播放清單")
    mk = lambda title, ident="x", stream=False: SimpleNamespace(title=title, identifier=ident, is_stream=stream)
    res = music_mod.filter_youtube_tracks(
        [mk("好歌", "a1"), mk("[Deleted video]", "b2"), mk("[Private video]", "c3"), mk("", "d4"), mk("無ID", ""), mk("直播串流", "s1", stream=True), mk("另一首", "e5")],
        10,
    )
    check([t_.title for t_ in res.tracks] == ["好歌", "另一首"] and res.skipped == 5, "過濾已刪除／私人／直播串流／無效曲目")
    res2 = music_mod.filter_youtube_tracks([mk(f"t{i}", str(i)) for i in range(5)], 3)
    check(len(res2.tracks) == 3 and res2.truncated, "超過上限時截斷")
    check(res.tracks[0].playable.identifier == "a1", "YouTube 曲目攜帶 Lavalink Playable，不需再搜尋")
    yt_fallback_trk = music_mod.YouTubeTrack(title="測試備援曲", playable=None, search_text="https://www.youtube.com/watch?v=fallback123")
    check(yt_fallback_trk.search_query() == "https://www.youtube.com/watch?v=fallback123", "YouTubeTrack 支援 search_text 備援搜尋文字")

    # 新版 lockupViewModel + continuationItemViewModel 解析與多頁補齊回歸測試
    def _mk_lockup(vid: str, title: str, author: str = "作者", duration_str: str = "3:26", *, is_live: bool = False):
        badges = []
        if is_live:
            badges.append({"thumbnailBadgeViewModel": {"badgeStyle": "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE", "text": "LIVE"}})
        elif duration_str:
            badges.append({"thumbnailBadgeViewModel": {"badgeStyle": "THUMBNAIL_OVERLAY_BADGE_STYLE_DEFAULT", "text": duration_str}})
        return {
            "lockupViewModel": {
                "contentId": vid,
                "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                "contentImage": {
                    "thumbnailViewModel": {
                        "overlays": [{"thumbnailBottomOverlayViewModel": {"badges": badges}}]
                    }
                },
                "metadata": {
                    "lockupMetadataViewModel": {
                        "title": {"content": title},
                        "metadata": {
                            "contentMetadataViewModel": {
                                "metadataRows": [
                                    {"metadataParts": [{"text": {"content": author}}]}
                                ]
                            }
                        },
                    }
                },
            }
        }

    def _mk_cont_vm(token: str, ctp: str = "ctp_tok"):
        return {
            "continuationItemViewModel": {
                "continuationCommand": {
                    "innertubeCommand": {
                        "clickTrackingParams": ctp,
                        "continuationCommand": {"token": token},
                    }
                }
            }
        }

    # 測試 initial JSON：itemSectionRenderer 有 100 筆影片 + 真正接續 token；sectionListRenderer 尾端另有推薦清單 token 不可誤採
    sample_page1 = {
        "contents": {
            "twoColumnBrowseResultsRenderer": {
                "tabs": [
                    {
                        "tabRenderer": {
                            "selected": True,
                            "content": {
                                "sectionListRenderer": {
                                    "contents": [
                                        {
                                            "itemSectionRenderer": {
                                                "contents": [
                                                    _mk_lockup(f"vid_{i:03d}", f"Song {i}", f"Artist {i}", "3:26")
                                                    for i in range(1, 101)
                                                ]
                                                + [
                                                    _mk_lockup("[Deleted video]" if False else "del_1", "[Deleted video]"),
                                                    _mk_lockup("live_1", "24h Stream", is_live=True),
                                                    _mk_cont_vm("TOKEN_PAGE_2", "ctp_p2"),
                                                ]
                                            }
                                        },
                                        _mk_cont_vm("WRONG_SHELF_TOKEN", "ctp_wrong"),
                                    ]
                                }
                            },
                        }
                    }
                ]
            }
        }
    }
    p1_items, p1_cont = music_mod._extract_yt_page_items_and_token(sample_page1)
    check(len(p1_items) == 103, "新版 lockupViewModel 初始頁正確擷取 itemSectionRenderer 項目（含過濾項與續頁項）")
    check(p1_cont == ("TOKEN_PAGE_2", "ctp_p2"), "僅採納播放清單容器的 continuationItemViewModel，不誤抓頁尾推薦分頁")

    parsed_ok, skipped_ok = music_mod._parse_yt_playlist_item_renderer(p1_items[0])
    check(
        parsed_ok is not None
        and skipped_ok is False
        and parsed_ok.identifier == "vid_001"
        and parsed_ok.author == "Artist 1"
        and parsed_ok.length == 206000
        and parsed_ok.uri == "https://www.youtube.com/watch?v=vid_001",
        "lockupViewModel 正確萃取標題、作者、時長(206,000 ms)、影片 ID 與網址",
    )
    _, skipped_del = music_mod._parse_yt_playlist_item_renderer(p1_items[100])
    _, skipped_live = music_mod._parse_yt_playlist_item_renderer(p1_items[101])
    _, skipped_cont = music_mod._parse_yt_playlist_item_renderer(p1_items[102])
    check(skipped_del is True and skipped_live is True and skipped_cont is False, "刪除影片與直播標記正確記為略過，分頁物件不計入略過")

    # 測試傳統 playlistVideoRenderer + continuationItemRenderer 亦維持相容
    classic_pvr = {
        "playlistVideoRenderer": {
            "videoId": "classic_111",
            "title": {"runs": [{"text": "Classic Song"}]},
            "shortBylineText": {"runs": [{"text": "Classic Artist"}]},
            "lengthText": {"simpleText": "1:02:05"},
        }
    }
    parsed_classic, skipped_classic = music_mod._parse_yt_playlist_item_renderer(classic_pvr)
    check(
        parsed_classic is not None
        and not skipped_classic
        and parsed_classic.title == "Classic Song"
        and parsed_classic.author == "Classic Artist"
        and parsed_classic.length == 3725000,
        "相容解析傳統 playlistVideoRenderer（含超過 1 小時之 h:mm:ss 時長）",
    )

    # 測試三頁（共 250 首）continuationItemViewModel 分頁抓取
    import yt_dlp as _real_ytdlp

    class _FakeTabIE:
        def _extract_data(self, url, pid):
            return sample_page1, {"INNERTUBE_API_KEY": "k"}

        def _extract_delegated_session_id(self, ytcfg, data):
            return None

        def _extract_visitor_data(self, data, ytcfg=None):
            return "vis_1"

        def generate_api_headers(self, **kw):
            return {}

        def _build_api_continuation_query(self, token, ctp):
            return {"continuation": token}

        def _extract_response(self, *, item_id, query, headers, ytcfg, check_get_keys):
            tok = query.get("continuation")
            if tok == "TOKEN_PAGE_2":
                return {
                    "onResponseReceivedActions": [
                        {
                            "appendContinuationItemsAction": {
                                "continuationItems": [
                                    _mk_lockup(f"vid_{i:03d}", f"Song {i}", f"Artist {i}", "3:40")
                                    for i in range(101, 201)
                                ]
                                + [_mk_cont_vm("TOKEN_PAGE_3", "ctp_p3")]
                            }
                        }
                    ]
                }
            if tok == "TOKEN_PAGE_3":
                return {
                    "onResponseReceivedEndpoints": [
                        {
                            "appendContinuationItemsAction": {
                                "continuationItems": [
                                    _mk_lockup(f"vid_{i:03d}", f"Song {i}", f"Artist {i}", "4:10")
                                    for i in range(201, 251)
                                ]
                            }
                        }
                    ]
                }
            raise AssertionError(f"unexpected continuation token: {tok}")

    class _FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_info_extractor(self, name):
            return _FakeTabIE()

        def extract_info(self, *a, **kw):
            raise AssertionError("不應退回會遺漏 continuationItemViewModel 的舊 extract_info")

    orig_ydl_cls = _real_ytdlp.YoutubeDL
    _real_ytdlp.YoutubeDL = _FakeYDL
    try:
        all_tracks, trunc_all, skip_all = Music._fetch_youtube_playlist_via_ytdlp(
            "https://www.youtube.com/playlist?list=PLTEST123", 500
        )
        check(
            len(all_tracks) == 250
            and not trunc_all
            and skip_all == 2
            and all_tracks[0].identifier == "vid_001"
            and all_tracks[199].identifier == "vid_200"
            and all_tracks[249].identifier == "vid_250",
            "YouTubeTab 分頁擷取可跨過第 1 頁 100 首上限完整取回第 2、3 頁共 250 首曲目",
        )
    finally:
        _real_ytdlp.YoutubeDL = orig_ydl_cls


async def test_youtube_playlist_full_merge():
    import yt_dlp as _real_ytdlp

    def _mk_lockup(vid: str, title: str, author: str = "作者", duration_str: str = "4:10"):
        return {
            "lockupViewModel": {
                "contentId": vid,
                "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                "contentImage": {
                    "thumbnailViewModel": {
                        "overlays": [
                            {"thumbnailBottomOverlayViewModel": {"badges": [{"thumbnailBadgeViewModel": {"text": duration_str}}]}}
                        ]
                    }
                },
                "metadata": {
                    "lockupMetadataViewModel": {
                        "title": {"content": title},
                        "metadata": {"contentMetadataViewModel": {"metadataRows": [{"metadataParts": [{"text": {"content": author}}]}]}},
                    }
                },
            }
        }

    def _mk_cont_vm(token: str, ctp: str = "ctp_tok"):
        return {
            "continuationItemViewModel": {
                "continuationCommand": {
                    "innertubeCommand": {"clickTrackingParams": ctp, "continuationCommand": {"token": token}}
                }
            }
        }

    p1 = {
        "contents": {
            "twoColumnBrowseResultsRenderer": {
                "tabs": [
                    {
                        "tabRenderer": {
                            "selected": True,
                            "content": {
                                "sectionListRenderer": {
                                    "contents": [
                                        {
                                            "itemSectionRenderer": {
                                                "contents": [
                                                    _mk_lockup(f"vid_{i:03d}", f"Song {i}", f"Artist {i}", "3:26")
                                                    for i in range(1, 101)
                                                ]
                                                + [_mk_cont_vm("TOKEN_P2", "ctp_p2")]
                                            }
                                        }
                                    ]
                                }
                            },
                        }
                    }
                ]
            }
        }
    }

    class _FakeTabIE:
        def _extract_data(self, url, pid):
            return p1, {"INNERTUBE_API_KEY": "k"}

        def _extract_delegated_session_id(self, ytcfg, data):
            return None

        def _extract_visitor_data(self, data, ytcfg=None):
            return "vis_1"

        def generate_api_headers(self, **kw):
            return {}

        def _build_api_continuation_query(self, token, ctp):
            return {"continuation": token}

        def _extract_response(self, *, item_id, query, headers, ytcfg, check_get_keys):
            return {
                "onResponseReceivedActions": [
                    {
                        "appendContinuationItemsAction": {
                            "continuationItems": [
                                _mk_lockup(f"vid_{i:03d}", f"Song {i}", f"Artist {i}", "4:10")
                                for i in range(101, 251)
                            ]
                        }
                    }
                ]
            }

    class _FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_info_extractor(self, name):
            return _FakeTabIE()

    orig_ydl_cls = _real_ytdlp.YoutubeDL
    _real_ytdlp.YoutubeDL = _FakeYDL
    try:
        # 模擬 Lavalink 僅回傳前 100 首，_fetch_youtube_playlist 自動合併補齊第 101–250 首並保留前 100 首 Playable
        cog_merge = make_cog(FakePlayer())
        ll_first_100 = [
            SimpleNamespace(
                title=f"Song {i}",
                author=f"LL Artist {i}",
                identifier=f"vid_{i:03d}",
                uri=f"https://www.youtube.com/watch?v=vid_{i:03d}",
                length=200000,
                is_stream=False,
                encoded=f"enc_{i:03d}",
                source="youtube",
            )
            for i in range(1, 101)
        ]
        fake_pl_cls = music_mod.wavelink.Playlist

        class _FakePlaylist(fake_pl_cls):
            def __init__(self, tracks):
                self._tracks = tracks

            @property
            def tracks(self):
                return self._tracks

        cog_merge._fetch_tracks_with_fallback = AsyncMock(return_value=_FakePlaylist(ll_first_100))

        merged_res = await cog_merge._fetch_youtube_playlist(
            "https://www.youtube.com/playlist?list=PLTEST123", 1000, supplement_all=True
        )
        check(
            len(merged_res.tracks) == 250
            and merged_res.tracks[0].playable is not None
            and merged_res.tracks[99].playable is not None
            and merged_res.tracks[100].playable is None
            and merged_res.tracks[100].identifier == "vid_101"
            and merged_res.tracks[249].identifier == "vid_250",
            "_fetch_youtube_playlist 保留 Lavalink 前 100 首 Playable 並自動補齊第 101–250 首",
        )
        td_ll = cog_merge._youtube_track_to_playlist_dict(merged_res.tracks[0])
        td_sup = cog_merge._youtube_track_to_playlist_dict(merged_res.tracks[249])
        check(
            td_ll is not None
            and td_ll.get("encoded") == "enc_001"
            and td_sup is not None
            and td_sup.get("title") == "Song 250"
            and td_sup.get("author") == "Artist 250"
            and td_sup.get("length") == 250000
            and td_sup.get("identifier") == "vid_250"
            and td_sup.get("uri") == "https://www.youtube.com/watch?v=vid_250",
            "_youtube_track_to_playlist_dict 完整保留補齊曲目之作者、時長、ID 與網址",
        )
    finally:
        _real_ytdlp.YoutubeDL = orig_ydl_cls


def main():
    test_youtube_playlist_helpers()
    print("=== 開始執行第 7 週匯入與面板單元測試 ===")
    asyncio.run(main_async())
    total = len(PASS) + len(FAIL)
    print(f"\n測試統計：共 {total} 項，{len(PASS)} 通過，{len(FAIL)} 失敗")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    main()

