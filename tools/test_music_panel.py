"""第 5 週單元測試：驗證 cogs/music.py 互動式 UI 控制面板與持久化 View。

涵蓋項目：
1. 持久化 View（MusicControlView）：
   - timeout 為 None。
   - 兩列 ActionRow 共 10 顆按鈕（包在 Components V2 Container 內），各具固定且唯一的 custom_id。
2. refresh_buttons 動態按鈕狀態切換：
   - 無曲目/未播放時全部按鈕 disabled。
   - 播放中顯示暫停圖示（藍色 primary），暫停中顯示播放圖示（綠色 success）。
   - 佇列為空時切歌按鈕 disabled，佇列有歌曲時 enabled。
   - 音量 0% 時「−」disabled；音量 100% 時「+」disabled；中間狀態皆 enabled。
   - 直播時快進／倒退 disabled；循環與隨機依狀態切換圖示與顏色。
3. interaction_check 權限防呆與重啟優雅處理：
   - Bot 重啟後（Player 不存在）：發送 ephemeral「目前沒有播放中的內容」，按鈕全 disabled，不拋出例外。
   - 使用者與 Bot 不在同一個語音頻道：以 ephemeral 提示拒絕。
   - 使用者在同語音頻道：通過檢查。
4. 多伺服器隔離：
   - panel_messages 字典按 guild_id 隔離，互不干擾。
5. on_error 錯誤回報：
   - 異常時正確調用 bot.notify_owner_error。

執行方式：python tools/test_music_panel.py
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import asyncio
import os
from collections import deque
from unittest.mock import AsyncMock, MagicMock

# 專案根目錄載入
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord
import cogs.music as music
from cogs.music import MusicControlView, Music

PASS: list[str] = []
FAIL: list[str] = []


def check(cond: bool, name: str):
    (PASS if cond else FAIL).append(name)
    print(("✅" if cond else "❌") + f" {name}")


class FakePlayer:
    """模擬 wavelink.Player 的狀態。"""
    def __init__(self, current=None, song_queue=None, paused=False, volume=100, channel=None, guild=None):
        self.current = current
        self.song_queue = song_queue if song_queue is not None else deque()
        self.paused = paused
        self.volume = volume
        self.channel = channel
        self.guild = guild
        self.home_channel = None
        self.loop_mode = "off"
        self.current_requester = "測試者"


def _buttons(view):
    """面板按鈕包在 Container > ActionRow 內，必須用 walk_children() 才取得到。"""
    return [item for item in view.walk_children() if isinstance(item, discord.ui.Button)]


class FakeTrack:
    """模擬 wavelink.Playable。"""
    def __init__(self, title="測試歌曲", author="測試歌手", length=180000, uri="https://example.com"):
        self.title = title
        self.author = author
        self.length = length
        self.uri = uri
        self.artwork = None


async def test_view_persistence():
    """測試 1: View 持久化屬性與按鈕 custom_id。"""
    view = MusicControlView()
    check(view.timeout is None, "MusicControlView 的 timeout 為 None（持久化 View 必備）")

    buttons = _buttons(view)
    btn_map = {b.custom_id: b for b in buttons}
    expected_ids = {
        "music:rewind_10",
        "music:toggle_pause",
        "music:forward_10",
        "music:skip",
        "music:stop",
        "music:vol_down",
        "music:vol_up",
        "music:loop",
        "music:shuffle",
        "music:switch_node",
    }
    check(len(buttons) == 10 and set(btn_map.keys()) == expected_ids, "10 顆按鈕皆設定固定且唯一的 custom_id")
    check([len(view.row1.children), len(view.row2.children)] == [5, 5], "按鈕分成兩列 ActionRow，每列 5 顆")


async def test_refresh_buttons():
    """測試 2: refresh_buttons 動態狀態切換。"""
    view = MusicControlView()
    btn_map = {b.custom_id: b for b in _buttons(view)}

    # 1. Player 為 None（未播放）
    view.refresh_buttons(None)
    all_disabled = all(btn.disabled for btn in btn_map.values())
    check(all_disabled, "Player 為 None 時，所有按鈕皆 disabled")

    # 2. 正常播放中、佇列為空、音量 100%
    player = FakePlayer(current=FakeTrack(), song_queue=deque(), paused=False, volume=100)
    view.refresh_buttons(player)
    btn_toggle = btn_map["music:toggle_pause"]
    btn_skip = btn_map["music:skip"]
    btn_stop = btn_map["music:stop"]
    btn_vol_down = btn_map["music:vol_down"]
    btn_vol_up = btn_map["music:vol_up"]

    check(not btn_toggle.disabled and btn_toggle.label is None and btn_toggle.emoji.name == "⏸️", "播放中：暫停鈕只顯示 ⏸️ 圖示（無文字標籤）")
    check(btn_skip.disabled, "佇列沒有下一首時：切歌鈕 disabled")
    check(not btn_stop.disabled, "播放中：停止鈕 enabled")
    check(not btn_vol_down.disabled, "音量 100%：音量 − enabled")
    check(btn_vol_up.disabled, "音量 100%：音量 + disabled（上限邊界）")
    check(not btn_map["music:rewind_10"].disabled and not btn_map["music:forward_10"].disabled, "一般曲目：倒退／快進 enabled")
    check(not btn_map["music:switch_node"].disabled, "播放中：切換節點 enabled")
    btn_loop = btn_map["music:loop"]
    btn_shuffle = btn_map["music:shuffle"]
    check(btn_loop.style == discord.ButtonStyle.secondary and btn_shuffle.style == discord.ButtonStyle.secondary,
          "循環與隨機關閉時為灰色")

    # 3. 暫停中、佇列有 1 首、音量 50%
    player.paused = True
    player.song_queue.append((FakeTrack(title="第二首"), "點播者", 123))
    player.volume = 50
    view.refresh_buttons(player)

    check(not btn_toggle.disabled and btn_toggle.label is None and btn_toggle.emoji.name == "▶️", "暫停中：切換鈕只顯示 ▶️ 圖示")
    check(not btn_skip.disabled, "佇列有下一首時：切歌鈕 enabled")
    check(not btn_vol_down.disabled and not btn_vol_up.disabled, "音量 50%：音量 − 與 + 皆 enabled")

    # 4. 音量 0%
    player.volume = 0
    view.refresh_buttons(player)
    check(btn_vol_down.disabled, "音量 0%：音量 − disabled（下限邊界）")
    check(not btn_vol_up.disabled, "音量 0%：音量 + enabled")

    # 5. 單曲循環、隨機開啟
    player.loop_mode = "single"
    player.shuffle = True
    view.refresh_buttons(player)
    check(btn_loop.style == discord.ButtonStyle.primary and btn_loop.emoji.name == "🔂", "單曲循環：循環鈕改為單曲圖示並亮起")
    check(btn_shuffle.style == discord.ButtonStyle.primary, "隨機開啟：隨機鈕亮起")

    # 6. 直播無法 Seek
    player.current.is_stream = True
    view.refresh_buttons(player)
    check(btn_map["music:rewind_10"].disabled and btn_map["music:forward_10"].disabled, "直播：倒退／快進 disabled")


async def test_interaction_check():
    """測試 3: interaction_check 權限與 Bot 重啟防呆。"""
    view = MusicControlView()

    # 模擬 Interaction
    fake_guild = MagicMock(spec=discord.Guild)
    fake_guild.id = 1111

    fake_vc_channel = MagicMock(spec=discord.VoiceChannel)
    fake_vc_channel.id = 2222
    fake_vc_channel.mention = "<#2222>"

    # 情境 1: Bot 重啟後舊面板被點擊（voice_client 為 None）
    interaction_restart = MagicMock(spec=discord.Interaction)
    interaction_restart.guild = fake_guild
    fake_guild.voice_client = None
    interaction_restart.response = MagicMock()
    interaction_restart.response.send_message = AsyncMock()
    interaction_restart.message = MagicMock()
    interaction_restart.message.edit = AsyncMock()

    res = await view.interaction_check(interaction_restart)
    check(res is False, "Bot 重啟後無 Player：interaction_check 回傳 False 攔截")
    interaction_restart.response.send_message.assert_called_once()
    call_args = interaction_restart.response.send_message.call_args
    check("目前沒有播放中的內容" in call_args[0][0] and call_args[1].get("ephemeral") is True, "無 Player 時以 ephemeral 提示「目前沒有播放中的內容」")
    interaction_restart.message.edit.assert_called_once()
    edit_args = interaction_restart.message.edit.call_args
    disabled_view = edit_args[1].get("view")
    check(all(b.disabled for b in _buttons(disabled_view)), "無 Player 時將舊面板按鈕全部 disable")

    # 情境 2: 使用者與 Bot 不在同一個語音頻道
    player = FakePlayer(current=FakeTrack(), channel=fake_vc_channel, guild=fake_guild)
    fake_guild.voice_client = player
    # 讓 isinstance(player, music.wavelink.Player) 為 True
    music.wavelink.Player = FakePlayer

    interaction_diff_vc = MagicMock(spec=discord.Interaction)
    interaction_diff_vc.guild = fake_guild
    interaction_diff_vc.user = MagicMock()
    user_other_vc = MagicMock()
    user_other_vc.id = 3333
    interaction_diff_vc.user.voice = MagicMock()
    interaction_diff_vc.user.voice.channel = user_other_vc
    interaction_diff_vc.response = MagicMock()
    interaction_diff_vc.response.send_message = AsyncMock()

    res_diff = await view.interaction_check(interaction_diff_vc)
    check(res_diff is False, "非同頻道使用者：interaction_check 回傳 False 拒絕")
    interaction_diff_vc.response.send_message.assert_called_once()
    msg_arg = interaction_diff_vc.response.send_message.call_args[0][0]
    check("同一個語音頻道" in msg_arg and interaction_diff_vc.response.send_message.call_args[1].get("ephemeral") is True, "非同頻道以 ephemeral 提示拒絕")

    # 情境 3: 使用者在同一個語音頻道
    interaction_same_vc = MagicMock(spec=discord.Interaction)
    interaction_same_vc.guild = fake_guild
    interaction_same_vc.user = MagicMock()
    interaction_same_vc.user.voice = MagicMock()
    interaction_same_vc.user.voice.channel = fake_vc_channel

    res_same = await view.interaction_check(interaction_same_vc)
    check(res_same is True, "同頻道使用者：interaction_check 回傳 True 通過驗證")


async def test_multi_guild_isolation():
    """測試 4: 多伺服器面板狀態隔離。"""
    fake_bot = MagicMock(spec=discord.Client)
    cog = Music(fake_bot)

    guild_a_id = 1001
    guild_b_id = 2002

    guild_a = MagicMock(spec=discord.Guild)
    guild_a.id = guild_a_id
    guild_a.voice_client = None

    guild_b = MagicMock(spec=discord.Guild)
    guild_b.id = guild_b_id
    guild_b.voice_client = None

    channel_a = MagicMock(spec=discord.TextChannel)
    msg_a = MagicMock(spec=discord.Message)
    msg_a.edit = AsyncMock()
    channel_a.fetch_message = AsyncMock(return_value=msg_a)

    def get_guild(gid):
        return guild_a if gid == guild_a_id else (guild_b if gid == guild_b_id else None)

    fake_bot.get_guild.side_effect = get_guild
    fake_bot.get_channel.return_value = channel_a

    # 伺服器 A 記錄面板
    cog.panel_messages[guild_a_id] = (5001, 9001)
    # 伺服器 B 記錄面板
    cog.panel_messages[guild_b_id] = (5002, 9002)

    check(guild_a_id in cog.panel_messages and guild_b_id in cog.panel_messages, "字典各自保存不同伺服器的面板訊息")
    check(cog.panel_messages[guild_a_id] != cog.panel_messages[guild_b_id], "伺服器 A 與伺服器 B 面板 ID 相互獨立")

    # 模擬伺服器 A 播放結束更新
    await cog._update_panel_ended(guild_a_id)
    msg_a.edit.assert_called_once()
    check(guild_b_id in cog.panel_messages and cog.panel_messages[guild_b_id] == (5002, 9002), "操作伺服器 A 完全不影響伺服器 B 的面板狀態")


async def test_on_error_handling():
    """測試 5: on_error 異常捕獲與 notify_owner_error。"""
    view = MusicControlView()
    fake_bot = MagicMock()
    fake_bot.notify_owner_error = AsyncMock()
    # 沒有 Music Cog：不走 Lavalink Session 失效的自動恢復分支
    fake_bot.get_cog.return_value = None

    interaction = MagicMock(spec=discord.Interaction)
    interaction.client = fake_bot
    interaction.response = MagicMock()
    interaction.response.is_done.return_value = False
    interaction.response.send_message = AsyncMock()

    fake_item = MagicMock(spec=discord.ui.Button)
    fake_item.custom_id = "music:toggle_pause"

    err = RuntimeError("模擬按鈕未預期例外")
    await view.on_error(interaction, err, fake_item)

    fake_bot.notify_owner_error.assert_called_once()
    check(fake_bot.notify_owner_error.call_args[0][0] == err, "按鈕異常時正確呼叫 bot.notify_owner_error")
    interaction.response.send_message.assert_called_once()
    check("發生錯誤" in interaction.response.send_message.call_args[0][0], "向使用者回覆友善的錯誤訊息")


async def test_custom_button_emojis():
    print("\n--- 測試 6: 按鈕專屬表情符號（music_btn_*）同步與套用 ---")
    from types import SimpleNamespace
    import utils.music_emojis as me

    me.reset_cache()
    check(all(os.path.isfile(me.icon_path(k)) for k in me.FALLBACK_EMOJIS), "每個按鈕動作都有對應的 music_btn_*.png 圖檔")
    check(all(me.emoji_name(k).startswith("music_btn_") and len(me.emoji_name(k)) <= 32 for k in me.FALLBACK_EMOJIS),
          "表情符號名稱統一使用 music_btn_ 前綴且不超過 32 字元")
    check(me.button_emoji("pause") == "⏸️", "尚未同步時退回 Unicode 圖示")

    existing = SimpleNamespace(name="music_btn_pause", id=111, animated=False)
    created_ids = iter(range(200, 300))

    async def _create(name, image):
        return SimpleNamespace(name=name, id=next(created_ids), animated=False)

    bot = SimpleNamespace(
        fetch_application_emojis=AsyncMock(return_value=[existing, SimpleNamespace(name="other", id=5)]),
        create_application_emoji=AsyncMock(side_effect=_create),
    )
    count = await me.sync_music_emojis(bot)
    created_names = [c.kwargs["name"] for c in bot.create_application_emoji.await_args_list]
    check(count == len(me.FALLBACK_EMOJIS), "同步後所有按鈕皆取得專屬表情符號")
    check("music_btn_pause" not in created_names and len(created_names) == len(me.FALLBACK_EMOJIS) - 1,
          "已存在的同名表情符號直接沿用，只上傳缺少的圖示")
    check(all(c.kwargs["image"][:8] == b"\x89PNG\r\n\x1a\n" for c in bot.create_application_emoji.await_args_list),
          "上傳內容為 PNG 圖檔")
    check(me.button_emoji("pause").id == 111, "button_emoji 回傳既有的專屬表情符號")

    view = MusicControlView(None, player=FakePlayer(current=FakeTrack()))
    buttons = [i for i in view.walk_children() if isinstance(i, discord.ui.Button)]
    check(all(b.label is None for b in buttons), "控制面板按鈕全部不含文字標籤")
    check(all(b.emoji is not None and b.emoji.id is not None and b.emoji.name.startswith("music_btn_") for b in buttons),
          "同步後控制面板按鈕全部顯示專屬表情符號")

    me.reset_cache()
    fail_bot = SimpleNamespace(fetch_application_emojis=AsyncMock(side_effect=discord.MissingApplicationID()))
    try:
        await me.sync_music_emojis(fail_bot)
    except discord.MissingApplicationID:
        pass
    check(me.button_emoji("stop") == "⏹️", "同步失敗時按鈕維持 Unicode 備援圖示")


async def main():
    print("=== 開始執行第 5 週音樂面板單元測試 ===")
    await test_view_persistence()
    await test_refresh_buttons()
    await test_interaction_check()
    await test_multi_guild_isolation()
    await test_on_error_handling()
    await test_custom_button_emojis()

    total = len(PASS) + len(FAIL)
    print(f"\n共 {total} 項測試：{len(PASS)} 通過，{len(FAIL)} 失敗")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
