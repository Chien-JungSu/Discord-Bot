"""獨立離線單元測試：驗證 AI 工具呼叫系統 (`cogs/ai_tools.py`)、多輪 Function Calling (`cogs/llm_router.py`)、
嚴格權限／階層／二次確認防護、應用程式表情符號整合 (`cogs/ai.py`, `cogs/general.py`)。

執行方式：python tools/test_ai_tools.py
"""
from __future__ import annotations

import asyncio
import collections
import copy
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import warnings
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import aiohttp
import discord
from discord import ui
from discord.ext import commands

import cogs.ai as ai_mod
import cogs.ai_tools as ai_tools_mod
import cogs.bus as bus_mod
import cogs.database as db
import cogs.general as general_mod
import cogs.llm_router as llm_router_mod
import cogs.music as music_mod
from utils.nodes import LavalinkNodeConfig, extract_node_state
from cogs.ai import AI
from cogs.ai_tools import (
    AIToolConfirmView,
    AIToolContext,
    ApplicationEmojiManager,
    PendingConfirmation,
    build_caller_context_prompt,
    build_confirm_embed,
    execute_ai_tool,
    get_ai_tool_schemas,
    is_lightweight_tool_request,
    is_terminal_tool_round,
    normalize_application_emojis_in_text,
)
from cogs.llm_router import MultiProviderLLMRouter
from cogs.memory import ChannelConversationMemoryManager, memory_manager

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


class _NoopAsyncTimeout:
    """取代 `asyncio.timeout` 以在純 coroutine 驅動中測試 `_execute_single_target`。"""

    def __init__(self, _seconds):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeRole:
    """可比較階層的假 Discord Role。"""

    def __init__(
        self,
        role_id: int,
        name: str,
        position: int,
        guild,
        *,
        is_everyone: bool = False,
        managed: bool = False,
        mentionable: bool = False,
    ):
        self.id = role_id
        self.name = name
        self.position = position
        self.guild = guild
        self._is_everyone = is_everyone
        self.managed = managed
        self.mentionable = mentionable
        self.mention = "@everyone" if is_everyone else f"<@&{role_id}>"
        self.members: list = []

    def is_default(self) -> bool:
        return self._is_everyone

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, FakeRole):
            return NotImplemented
        if self.guild.id != other.guild.id:
            raise RuntimeError("cannot compare roles from two different guilds.")
        if self._is_everyone:
            return not other._is_everyone
        if other._is_everyone:
            return False
        if self.position != other.position:
            return self.position < other.position
        return self.id > other.id

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, FakeRole):
            return NotImplemented
        return other < self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FakeRole):
            return False
        return self.id == other.id and self.guild.id == other.guild.id

    def __hash__(self) -> int:
        return hash((self.guild.id, self.id))


def make_perms(**overrides) -> discord.Permissions:
    perms = discord.Permissions.none()
    for key, val in overrides.items():
        setattr(perms, key, bool(val))
    return perms


def make_fake_member(
    user_id: int,
    name: str,
    guild,
    top_role: FakeRole,
    *,
    perms: discord.Permissions | None = None,
    bot: bool = False,
    voice_channel=None,
) -> MagicMock:
    m = MagicMock(spec=discord.Member)
    m.id = user_id
    m.name = name
    m.display_name = name
    m.global_name = name
    m.mention = f"<@{user_id}>"
    m.guild = guild
    m.bot = bot
    m.top_role = top_role
    m.roles = [guild.default_role, top_role]
    m.guild_permissions = perms if perms is not None else make_perms()
    m.display_avatar = SimpleNamespace(url=f"https://cdn.discordapp.com/avatars/{user_id}/a.png")
    m.created_at = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)
    m.joined_at = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
    m.timed_out_until = None
    m.voice = SimpleNamespace(channel=voice_channel) if voice_channel is not None else None
    m.kick = AsyncMock()
    m.timeout = AsyncMock()
    m.add_roles = AsyncMock()
    m.remove_roles = AsyncMock()
    m.edit = AsyncMock()
    m.move_to = AsyncMock()
    m.__str__ = lambda self=m: name
    guild._members[user_id] = m
    return m


def make_fake_guild(guild_id: int = 1001, owner_id: int = 1) -> MagicMock:
    g = MagicMock(spec=discord.Guild)
    g.id = guild_id
    g.name = f"TestGuild-{guild_id}"
    g.owner_id = owner_id
    g.member_count = 10
    g.premium_tier = 1
    g.premium_subscription_count = 3
    g.created_at = datetime.datetime(2022, 1, 1, tzinfo=datetime.timezone.utc)
    g.default_role = FakeRole(guild_id, "@everyone", 0, g, is_everyone=True)
    g.rules_channel = None
    g.public_updates_channel = None
    g.filesize_limit = 8 * 1024 * 1024
    g._members = {}
    g._channels = {}
    g._roles = {g.default_role.id: g.default_role}
    g._bans = {}
    g.me = None
    g.voice_client = None

    def _get_member(uid):
        return g._members.get(uid)

    def _get_channel(cid):
        return g._channels.get(cid)

    def _get_role(rid):
        return g._roles.get(rid)

    g.get_member = MagicMock(side_effect=_get_member)
    g.get_channel = MagicMock(side_effect=_get_channel)
    g.get_channel_or_thread = MagicMock(side_effect=_get_channel)
    g.get_role = MagicMock(side_effect=_get_role)
    g.ban = AsyncMock()
    g.unban = AsyncMock()
    g.create_text_channel = AsyncMock()
    g.create_voice_channel = AsyncMock()
    g.create_category = AsyncMock()

    def _bans_iter(limit=100):
        async def _gen():
            for entry in list(g._bans.values())[:limit]:
                yield entry

        return _gen()

    g.bans = MagicMock(side_effect=_bans_iter)

    # 讓 getattr(guild, "members"/"channels"/"roles") 回傳動態清單
    type(g).members = property(lambda self: list(self._members.values()))
    type(g).channels = property(lambda self: list(self._channels.values()))
    type(g).threads = property(
        lambda self: [ch for ch in self._channels.values() if isinstance(ch, discord.Thread)]
    )
    type(g).roles = property(lambda self: list(self._roles.values()))
    return g


def make_fake_channel(
    channel_id: int,
    name: str,
    guild,
    *,
    spec_cls=discord.TextChannel,
    channel_perms_override: dict[int, discord.Permissions] | None = None,
) -> MagicMock:
    ch = MagicMock(spec=spec_cls)
    ch.id = channel_id
    ch.name = name
    ch.mention = f"<#{channel_id}>"
    ch.guild = guild
    ch.category = None
    ch.slowmode_delay = 0
    ch.locked = False
    overrides = channel_perms_override or {}
    ch._overwrites = {
        guild.default_role.id: discord.PermissionOverwrite(view_channel=True),
    }

    def _perms_for(member):
        if member.id in overrides:
            return overrides[member.id]
        if member.id == guild.default_role.id:
            ow = ch._overwrites.get(member.id)
            can_view = True if ow is None or ow.view_channel is None else bool(ow.view_channel)
            return make_perms(view_channel=can_view)
        return member.guild_permissions

    def _overwrites_for(target):
        if target.id not in ch._overwrites:
            ch._overwrites[target.id] = discord.PermissionOverwrite()
        return ch._overwrites[target.id]

    async def _set_permissions(target, *, overwrite=None, reason=None):
        if overwrite is not None:
            ch._overwrites[target.id] = overwrite

    ch.permissions_for = MagicMock(side_effect=_perms_for)
    ch.overwrites_for = MagicMock(side_effect=_overwrites_for)
    ch.set_permissions = AsyncMock(side_effect=_set_permissions)
    ch.edit = AsyncMock()
    ch.delete = AsyncMock()
    ch.send = AsyncMock(return_value=SimpleNamespace(id=990001, jump_url=f"https://discord.com/channels/{guild.id}/{channel_id}/990001"))
    ch.purge = AsyncMock(return_value=[])
    ch.fetch_message = AsyncMock()
    guild._channels[channel_id] = ch
    return ch


def make_fake_interaction(user, guild, channel, bot=None) -> MagicMock:
    inter = MagicMock(spec=discord.Interaction)
    inter.user = user
    inter.guild = guild
    inter.guild_id = guild.id if guild else None
    inter.channel = channel
    inter.channel_id = channel.id if channel else 888
    inter.client = bot

    state = {"done": False, "sent": [], "edited": [], "followups": [], "msg_counter": 50000, "orig_msg_id": None}

    async def _defer(*, ephemeral=False, thinking=False):
        state["done"] = True

    async def _send_message(content=None, *, embed=None, view=None, files=None, ephemeral=False, **extra_kw):
        state["done"] = True
        state["msg_counter"] += 1
        msg = SimpleNamespace(id=state["msg_counter"], edit=AsyncMock())
        state["sent"].append({"content": content, "embed": embed, "view": view, "files": files, "ephemeral": ephemeral, **extra_kw})
        return msg

    async def _edit_message(content=None, *, embed=None, view=None, **extra_kw):
        state["edited"].append({"content": content, "embed": embed, "view": view, **extra_kw})

    async def _edit_original(content=None, *, embed=None, view=None, attachments=None, **extra_kw):
        if state["orig_msg_id"] is None:
            state["msg_counter"] += 1
            state["orig_msg_id"] = state["msg_counter"]
        state["edited"].append({"content": content, "embed": embed, "view": view, "attachments": attachments, **extra_kw})
        return SimpleNamespace(id=state["orig_msg_id"], edit=AsyncMock())

    async def _followup_send(
        content=None, *, embed=None, view=None, files=None, file=None, wait=False, ephemeral=False, **extra_kw
    ):
        state["msg_counter"] += 1
        msg = SimpleNamespace(id=state["msg_counter"], edit=AsyncMock())
        payload = {"content": content, "embed": embed, "view": view, "files": files or ([file] if file else None), "ephemeral": ephemeral, **extra_kw}
        state["followups"].append(payload)
        state["sent"].append(payload)
        return msg

    inter.response = SimpleNamespace(
        defer=AsyncMock(side_effect=_defer),
        send_message=AsyncMock(side_effect=_send_message),
        edit_message=AsyncMock(side_effect=_edit_message),
        is_done=lambda: state["done"],
    )
    inter.followup = SimpleNamespace(send=AsyncMock(side_effect=_followup_send))
    inter.edit_original_response = AsyncMock(side_effect=_edit_original)
    inter._state_log = state
    return inter


def make_fake_bot(owner_id: int = 99999) -> MagicMock:
    bot = MagicMock(spec=commands.Bot)
    bot.owner_id = owner_id
    bot.user = SimpleNamespace(id=999, name="JihuiBot", display_name="炙彗JI器人")
    bot.guilds = []
    bot.latency = 0.042
    bot.extensions = {"cogs.ai": object(), "cogs.general": object()}
    bot.tree = SimpleNamespace(get_commands=lambda: [object(), object()])
    bot._cogs = {}
    bot._users = {}
    bot.get_cog = MagicMock(side_effect=lambda name: bot._cogs.get(name))
    bot.get_user = MagicMock(side_effect=lambda uid: bot._users.get(uid))
    bot.fetch_application_emojis = AsyncMock(return_value=[])
    bot.reload_extension = AsyncMock()
    bot.notify_owner_error = AsyncMock()
    return bot


# ==============================================================================
# 測試群組 1：Discord 應用程式表情符號與 `/bot_steal` 快取失效
# ==============================================================================


def test_application_emojis_and_bot_steal():
    print("\n--- [1] 應用程式表情符號快取、正規化與 /bot_steal 整合 ---")
    bot = make_fake_bot()
    e1 = SimpleNamespace(id=111222333444555666, name="pepe_ok", animated=False)
    e2 = SimpleNamespace(id=999888777666555444, name="dance", animated=True)
    bot.fetch_application_emojis = AsyncMock(return_value=[e1, e2])

    mgr = ApplicationEmojiManager(ttl_seconds=300.0)
    res1 = run_coro(mgr.get_emojis(bot))
    res2 = run_coro(mgr.get_emojis(bot))
    check(len(res1) == 2 and res1 == res2, "ApplicationEmojiManager 命中 TTL 快取只拉取一次")
    check(bot.fetch_application_emojis.call_count == 1, "TTL 內未重複呼叫 fetch_application_emojis")

    mgr.invalidate()
    res3 = run_coro(mgr.get_emojis(bot))
    check(len(res3) == 2 and bot.fetch_application_emojis.call_count == 2, "invalidate() 後成功重新拉取應用程式表情")

    # 失敗容錯
    err_bot = make_fake_bot()
    err_bot.fetch_application_emojis = AsyncMock(side_effect=discord.MissingApplicationID())
    mgr_err = ApplicationEmojiManager()
    check(run_coro(mgr_err.get_emojis(err_bot)) == [], "MissingApplicationID 時安全回傳空清單")

    err_bot.fetch_application_emojis = AsyncMock(
        side_effect=discord.HTTPException(SimpleNamespace(status=500, reason="Err"), "boom")
    )
    check(run_coro(mgr_err.get_emojis(err_bot)) == [], "HTTPException 時安全回傳空清單")

    # Scheme 2：精簡表情提示詞（省略 19 碼 Snowflake ID 與 <:name:id>，保留 :name: 與 > 60 筆截斷提示）
    many_emojis = [
        {"id": str(10**18 + i), "name": f"em_{i}", "animated": (i % 5 == 0), "markup": f"<{'a' if i % 5 == 0 else ''}:em_{i}:{10**18 + i}>"}
        for i in range(65)
    ]
    prompt_sec = ApplicationEmojiManager.build_prompt_section(many_emojis, max_in_prompt=60)
    check(
        ":em_0:" in prompt_sec
        and ":em_59:" in prompt_sec
        and ":em_60:" not in prompt_sec
        and str(10**18) not in prompt_sec
        and "<:em_0:" not in prompt_sec
        and "<a:em_0:" not in prompt_sec,
        "精簡表情提示詞僅輸出 :name: 短碼並省略 19 碼 Snowflake ID 與完整標記",
    )
    check("僅列出前 60 個" in prompt_sec and "list_application_emojis" in prompt_sec, "超過 60 個表情符號時附加 list_application_emojis 提示")
    check(ApplicationEmojiManager.build_prompt_section([]) == "", "空表情清單回傳空字串")

    # 文字正規化與嚴格保護區（含相鄰短碼、CJK 緊鄰、命名空間、時間、URL、程式碼與伺服器 Snowflake）
    sample_emojis = [
        {"id": "111222333444555666", "name": "pepe_ok", "animated": False, "markup": "<:pepe_ok:111222333444555666>"},
        {"id": "999888777666555444", "name": "dance", "animated": True, "markup": "<a:dance:999888777666555444>"},
        {"id": "555444333222111000", "name": "34", "animated": False, "markup": "<:34:555444333222111000>"},
    ]
    raw_text = (
        ":pepe_ok:開頭測試\n"
        "太棒了:pepe_ok:哈哈 :pepe_ok:！\n"
        "相鄰短碼 :pepe_ok::dance::pepe_ok: 與空白分隔 :pepe_ok: :dance:\n"
        "修正錯誤佔位 <:pepe_ok:123> 與缺少動態前綴 <:dance:999888777666555444>\n"
        "保留命名空間 std::pepe_ok::bar 與 std::foo::bar 與識別字 foo:pepe_ok:bar\n"
        "保留伺服器表情 <:guild_only:123456789012345678> 與撞名伺服器表情 <:pepe_ok:987654321098765432>\n"
        "保留時間 12:34:56 與動態時間戳 <t:1700000000:R>\n"
        "保留連結 https://example.com/:pepe_ok:/path 與 http://localhost:8080/:dance:\n"
        "保留行內 `:pepe_ok:`\n"
        "```python\nx = ':pepe_ok:'\n```\n"
        "結尾測試:dance:"
    )
    norm_text = normalize_application_emojis_in_text(raw_text, sample_emojis)
    check(
        norm_text.startswith("<:pepe_ok:111222333444555666>開頭測試")
        and norm_text.endswith("結尾測試<a:dance:999888777666555444>"),
        "字串開頭與結尾之 :name: 短碼正確轉換",
    )
    check("太棒了<:pepe_ok:111222333444555666>哈哈 <:pepe_ok:111222333444555666>！" in norm_text, "CJK 相鄰與一般 :pepe_ok: 短碼正確轉換")
    check(
        "相鄰短碼 <:pepe_ok:111222333444555666><a:dance:999888777666555444><:pepe_ok:111222333444555666>"
        " 與空白分隔 <:pepe_ok:111222333444555666> <a:dance:999888777666555444>" in norm_text,
        "連續相鄰 :a::b::a: 與空白分隔短碼皆正確轉換",
    )
    check("修正錯誤佔位 <:pepe_ok:111222333444555666> 與缺少動態前綴 <a:dance:999888777666555444>" in norm_text, "壞佔位 ID 與動態 <a:...> 前綴自動修復")
    check(
        "std::pepe_ok::bar" in norm_text and "std::foo::bar" in norm_text and "foo:pepe_ok:bar" in norm_text,
        "C++/Rust 雙冒號命名空間與 ASCII 識別字相鄰冒號保持原樣",
    )
    check(
        "<:guild_only:123456789012345678>" in norm_text and "<:pepe_ok:987654321098765432>" in norm_text,
        "有效 18 碼伺服器表情符號（含同名不同 ID）保持原樣",
    )
    check("12:34:56" in norm_text and "<t:1700000000:R>" in norm_text, "時間格式（即使存在同名數字表情）與 Discord 時間戳保持原樣")
    check(
        "https://example.com/:pepe_ok:/path" in norm_text and "http://localhost:8080/:dance:" in norm_text,
        "URL 內 :name: 路徑與埠號保持原樣",
    )
    check("`:pepe_ok:`" in norm_text and "```python\nx = ':pepe_ok:'\n```" in norm_text, "行內與多行程式碼區塊完全不受影響")

    # 遺漏單側冒號自動修補與嚴格防誤殺測試
    single_colon_emojis = sample_emojis + [
        {"id": "222333444555666777", "name": "mimi_rajya", "animated": False, "markup": "<:mimi_rajya:222333444555666777>"},
        {"id": "333444555666777888", "name": "ping", "animated": False, "markup": "<:ping:333444555666777888>"},
    ]
    single_colon_raw = (
        "別敷衍了\n:mimi_rajya~\n"
        "太棒了:pepe_ok！讚 :pepe_ok 哈哈\n"
        "結尾單右缺失 :mimi_rajya\n"
        "mimi_rajya:~\n"
        "太好笑了 dance:~ 與太讚了dance:！還有哈哈 dance:\n"
        "Ping: 42ms\n"
        "- pepe_ok: value\n"
        "狀態 ping: 正常\n"
        "Info:\n- item\n"
        "Status:pepe_ok 與 ::pepe_ok 與 :unknown_emoji~\n"
        "網址 https://example.com/:mimi_rajya 與程式碼 `:mimi_rajya~`"
    )
    sc_out = normalize_application_emojis_in_text(single_colon_raw, single_colon_emojis)
    check(
        "別敷衍了\n<:mimi_rajya:222333444555666777>~\n" in sc_out
        and "太棒了<:pepe_ok:111222333444555666>！讚 <:pepe_ok:111222333444555666> 哈哈" in sc_out
        and "結尾單右缺失 <:mimi_rajya:222333444555666777>" in sc_out,
        "遺漏右冒號（如 :mimi_rajya~、:pepe_ok！、:pepe_ok）自動修復為完整表情",
    )
    check(
        "<:mimi_rajya:222333444555666777>~\n" in sc_out
        and "太好笑了 <a:dance:999888777666555444>~ 與太讚了<a:dance:999888777666555444>！還有哈哈 <a:dance:999888777666555444>" in sc_out,
        "遺漏左冒號且非標籤語境（如 mimi_rajya:~、太好笑了 dance:~）自動修復為完整表情",
    )
    check(
        "Ping: 42ms" in sc_out
        and "- pepe_ok: value" in sc_out
        and "狀態 ping: 正常" in sc_out
        and "Info:\n- item" in sc_out
        and "Status:pepe_ok" in sc_out
        and "::pepe_ok" in sc_out
        and ":unknown_emoji~" in sc_out
        and "https://example.com/:mimi_rajya" in sc_out
        and "`:mimi_rajya~`" in sc_out,
        "標籤冒號（Ping: / - pepe_ok: value / 狀態 ping:）、命名空間、未知名稱、URL 與程式碼區塊皆嚴格不誤傷",
    )

    # 百分比 LaTeX 剝除與金額保護測試（直接經 _prepare_ai_output 與 format_latex_in_text）
    pct_samples = [
        ("CPU 負載約 $6.6%$，記憶體 $14.3\\%$。", "CPU 負載約 6.6%，記憶體 14.3%。"),
        ("CPU 負載：$6.6%$", "CPU 負載：6.6%"),
        ("CPU 負載約 $$6.6%$$", "CPU 負載約 6.6%"),
        ("變化 $-5.2%$ 與 $+12%$", "變化 -5.2% 與 +12%"),
        ("金額為 $1,000$、目標 $10k$、折扣 $50%", "金額為 $1,000$、目標 $10k$、折扣 $50%"),
    ]
    for raw_pct, expected_pct in pct_samples:
        prepared_pct, pct_files = ai_mod._prepare_ai_output(raw_pct)
        check(
            prepared_pct == expected_pct and pct_files == [],
            f"百分比格式化與金額保護：{raw_pct!r} -> {expected_pct!r}",
        )

    # /bot_steal 觸發 AI 表情符號快取失效
    class _FakeResp:
        status = 200

        async def read(self):
            return b"\x89PNG\r\n\x1a\npng"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _FakeSession:
        def get(self, url, **kw):
            return _FakeResp()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    steal_bot = make_fake_bot(owner_id=99999)
    ai_stub = SimpleNamespace(invalidate_application_emoji_cache=MagicMock())
    steal_bot._cogs["AI"] = ai_stub
    steal_bot.create_application_emoji = AsyncMock(
        return_value=SimpleNamespace(id=777888999000111222, name="pepe_ok", animated=False)
    )
    gen_cog = general_mod.General(steal_bot)
    steal_inter = make_fake_interaction(
        SimpleNamespace(id=99999),
        SimpleNamespace(id=111222333444555666),
        None,
        steal_bot,
    )
    with patch.object(aiohttp, "ClientSession", return_value=_FakeSession()):
        run_coro(gen_cog._steal_emojis(steal_inter, "<:pepe_ok:111222333444555666>", to_bot=True))
    check(ai_stub.invalidate_application_emoji_cache.called, "/bot_steal 新增成功後自動失效 AI 應用程式表情符號快取")


# ==============================================================================
# 測試群組 2：MultiProviderLLMRouter 多輪工具呼叫與故障轉移訊息清理
# ==============================================================================


def test_llm_router_tool_calling():
    print("\n--- [2] MultiProviderLLMRouter 多輪 Function Calling 與容錯 ---")
    r = MultiProviderLLMRouter()
    gem = r.providers["gemini"]
    gem.cooldown_until = 0.0

    # 2.1 _execute_single_target：空文字搭配 tool_calls 成功；400 自動降級 tools；429 保留 tools 立即拋出
    mock_create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="",
                        extra_content={"google": {"thought_signature": "sig_abc"}},
                        tool_calls=[
                            SimpleNamespace(
                                id="tc_1",
                                type="function",
                                function=SimpleNamespace(name="get_bot_status", arguments='{"include_ai_providers": true}'),
                                extra_content={"google": {"thought_signature": "sig_tc1"}},
                            )
                        ],
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        )
    )
    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))
    with patch.object(gem, "get_client", return_value=fake_client), patch.object(asyncio, "timeout", _NoopAsyncTimeout):
        txt, st = run_coro(
            r._execute_single_target(
                gem,
                "gemini-3.5-flash-lite",
                [{"role": "user", "content": "查狀態"}],
                0.7,
                1000,
                False,
                tools=[{"type": "function", "function": {"name": "get_bot_status", "parameters": {"type": "object"}}}],
            )
        )
    check(txt == "" and len(st.get("tool_calls", [])) == 1, "_execute_single_target 僅回傳 tool_calls 時不誤判為空回應")
    check(
        st.get("assistant_extra_content") == {"google": {"thought_signature": "sig_abc"}}
        and st["tool_calls"][0].get("_extra_content") == {"google": {"thought_signature": "sig_tc1"}},
        "保留 Gemini extra_content / thought_signature 以供同供應商下一輪傳回",
    )

    # 400 不支援 tools 時降級重試
    class _Err400(Exception):
        status_code = 400

    mock_create_400 = AsyncMock(
        side_effect=[
            _Err400("HTTP 400 tools are not supported on this model"),
            SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="純文字回答", tool_calls=None))],
                usage=SimpleNamespace(prompt_tokens=5, completion_tokens=5, total_tokens=10),
            ),
        ]
    )
    fake_client_400 = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create_400)))
    with patch.object(gem, "get_client", return_value=fake_client_400), patch.object(asyncio, "timeout", _NoopAsyncTimeout):
        txt_400, _ = run_coro(
            r._execute_single_target(
                gem,
                "gemini-3.5-flash-lite",
                [{"role": "user", "content": "hi"}],
                0.7,
                500,
                False,
                tools=[{"type": "function", "function": {"name": "get_bot_status", "parameters": {"type": "object"}}}],
            )
        )
    check(
        txt_400 == "純文字回答"
        and mock_create_400.call_count == 2
        and "tools" not in mock_create_400.call_args_list[1].kwargs,
        "HTTP 400 tools not supported 自動拔除 tools 降級重試成功",
    )

    # 429 雖含 'tool' 字眼不得誤拔 tools 應直接拋出
    class _Err429(Exception):
        status_code = 429

    mock_create_429 = AsyncMock(side_effect=_Err429("HTTP 429 tool rate limit exceeded"))
    fake_client_429 = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create_429)))
    raised_429 = False
    try:
        with patch.object(gem, "get_client", return_value=fake_client_429), patch.object(asyncio, "timeout", _NoopAsyncTimeout):
            run_coro(
                r._execute_single_target(
                    gem,
                    "gemini-3.5-flash-lite",
                    [{"role": "user", "content": "hi"}],
                    0.7,
                    500,
                    False,
                    tools=[{"type": "function", "function": {"name": "get_bot_status", "parameters": {"type": "object"}}}],
                )
            )
    except _Err429:
        raised_429 = True
    check(raised_429 and mock_create_429.call_count == 1, "HTTP 429 不會誤移除 tools 重試，直接交由容災鏈處理")

    # 2.2 _prepare_messages_for_provider 同供應商保留 vs 跨供應商剝離
    sample_msgs = [
        {
            "role": "assistant",
            "content": "",
            "_provider_id": "gemini",
            "_extra_content": {"google": {"thought_signature": "sig_msg"}},
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_bot_status", "arguments": "{}"},
                    "_extra_content": {"google": {"thought_signature": "sig_call"}},
                }
            ],
        }
    ]
    for_gem = MultiProviderLLMRouter._prepare_messages_for_provider(sample_msgs, "gemini")
    for_nvidia = MultiProviderLLMRouter._prepare_messages_for_provider(sample_msgs, "nvidia")
    check(
        for_gem[0].get("extra_content") == {"google": {"thought_signature": "sig_msg"}}
        and for_gem[0]["tool_calls"][0].get("extra_content") == {"google": {"thought_signature": "sig_call"}}
        and "_provider_id" not in for_gem[0],
        "同為 Gemini 續聊時還原 extra_content 並剝離內部 _ 追蹤鍵",
    )
    check(
        "extra_content" not in for_nvidia[0] and "extra_content" not in for_nvidia[0]["tool_calls"][0],
        "跨供應商失敗轉移 (Gemini -> NVIDIA) 自動剝離 extra_content",
    )

    # 2.3 generate_chat_completion 多輪工具呼叫、Token 加總、無效 JSON 復原與 max_tool_rounds 上限
    seen_rounds = []

    async def _fake_hedged_turn(targets, msgs, **kw):
        seen_rounds.append({"msgs": [dict(m) for m in msgs], "tools": kw.get("tools")})
        idx = len(seen_rounds)
        if idx == 1:
            # 故意帶一筆合法 call 與一筆無效 JSON arguments
            return (
                "",
                None,
                {
                    "provider_id": "gemini",
                    "provider_name": "Gemini",
                    "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 100,
                    "completion_tokens": 20,
                    "total_tokens": 120,
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "tool_a", "arguments": '{"x": 1}'}},
                        {"id": "c2", "type": "function", "function": {"name": "tool_a", "arguments": "{bad_json"}},
                    ],
                },
                [],
            )
        if idx == 2:
            return (
                "",
                None,
                {
                    "provider_id": "gemini",
                    "provider_name": "Gemini",
                    "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 200,
                    "completion_tokens": 30,
                    "total_tokens": 230,
                    "tool_calls": [
                        {"id": "c3", "type": "function", "function": {"name": "tool_a", "arguments": '{"x": 2}'}},
                    ],
                },
                [],
            )
        return (
            "最終整合回答",
            None,
            {
                "provider_id": "gemini",
                "provider_name": "Gemini",
                "model": "gemini-3.5-flash-lite",
                "prompt_tokens": 300,
                "completion_tokens": 40,
                "total_tokens": 340,
            },
            [],
        )

    exec_calls = []

    async def _fake_exec(name, args):
        exec_calls.append((name, args))
        return json.dumps({"ok": True, "echo": args}, ensure_ascii=False)

    with (
        patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-for-unit-test"}),
        patch.object(r, "_run_hedged_turn", side_effect=_fake_hedged_turn),
    ):
        final_text, final_err, final_stats = run_coro(
            r.generate_chat_completion(
                [{"role": "user", "content": "測試工具迴圈"}],
                tools=[{"type": "function", "function": {"name": "tool_a", "parameters": {"type": "object"}}}],
                tool_executor=_fake_exec,
                max_tool_rounds=2,
            )
        )
    check(final_text == "最終整合回答" and final_err is None, "generate_chat_completion 多輪工具呼叫後取得最終回答")
    check(len(seen_rounds) == 3 and seen_rounds[2]["tools"] is None, "到達 max_tool_rounds=2 後最終輪強制移除 tools 避免死循環")
    check(
        final_stats.get("prompt_tokens") == 600
        and final_stats.get("completion_tokens") == 90
        and final_stats.get("total_tokens") == 690,
        "多輪工具呼叫正確累加 prompt/completion/total tokens",
    )
    tool_msgs_in_r2 = [m for m in seen_rounds[1]["msgs"] if m.get("role") == "tool"]
    check(
        len(tool_msgs_in_r2) == 2
        and '"invalid_arguments"' in tool_msgs_in_r2[1]["content"]
        and exec_calls == [("tool_a", {"x": 1}), ("tool_a", {"x": 2})],
        "無效 JSON 工具參數安全轉為 invalid_arguments 回報模型，並正確回傳 role='tool' 訊息",
    )


# ==============================================================================
# 測試群組 3：16 項工具權限、階層、通道隔離與二次確認安全矩陣
# ==============================================================================


def test_tools_permission_and_security_matrix():
    print("\n--- [3] 工具權限、頻道可見性、身分組階層與二次確認矩陣 ---")
    temp_dir = tempfile.mkdtemp(prefix="ai_tools_test_")
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized

    try:
        db.DB_FILE = os.path.join(temp_dir, "test_ai_tools.db")
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        bot = make_fake_bot(owner_id=1)
        guild = make_fake_guild(guild_id=2002, owner_id=1)

        role_low = FakeRole(10, "Member", 5, guild)
        role_vip = FakeRole(15, "VIP", 15, guild)
        role_mod = FakeRole(20, "Moderator", 30, guild)
        role_bot = FakeRole(30, "BotRole", 50, guild)
        role_admin = FakeRole(40, "Admin", 60, guild)
        guild._roles.update({r.id: r for r in (role_low, role_vip, role_mod, role_bot, role_admin)})

        owner = make_fake_member(1, "GuildOwner", guild, role_admin, perms=make_perms(administrator=True))
        admin = make_fake_member(2, "AdminUser", guild, role_admin, perms=make_perms(administrator=True))
        bot_member = make_fake_member(
            999,
            "JihuiBot",
            guild,
            role_bot,
            perms=make_perms(
                view_channel=True,
                send_messages=True,
                embed_links=True,
                read_message_history=True,
                kick_members=True,
                ban_members=True,
                moderate_members=True,
                manage_messages=True,
                manage_channels=True,
                manage_threads=True,
                manage_roles=True,
                manage_nicknames=True,
                move_members=True,
                mute_members=True,
                connect=True,
                speak=True,
            ),
            bot=True,
        )
        guild.me = bot_member

        mod = make_fake_member(
            3,
            "ModUser",
            guild,
            role_mod,
            perms=make_perms(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                kick_members=True,
                ban_members=True,
                moderate_members=True,
                manage_messages=True,
                manage_channels=True,
                manage_threads=True,
                manage_roles=True,
                manage_nicknames=True,
                manage_guild=True,
                move_members=True,
                mute_members=True,
            ),
        )
        regular = make_fake_member(
            4,
            "RegularUser",
            guild,
            role_low,
            perms=make_perms(view_channel=True, send_messages=True, read_message_history=True),
        )
        regular2 = make_fake_member(
            5,
            "RegularUser2",
            guild,
            role_low,
            perms=make_perms(view_channel=True, send_messages=True, read_message_history=True),
        )
        same_rank_mod = make_fake_member(
            6,
            "PeerMod",
            guild,
            role_mod,
            perms=make_perms(view_channel=True, kick_members=True),
        )

        public_ch = make_fake_channel(100, "general", guild)
        secret_ch = make_fake_channel(
            101,
            "staff-secret",
            guild,
            channel_perms_override={
                regular.id: make_perms(view_channel=False),
                mod.id: make_perms(view_channel=True, manage_channels=True, manage_messages=True, send_messages=True),
            },
        )
        thread_ch = make_fake_channel(102, "dev-thread", guild, spec_cls=discord.Thread)
        vc1 = make_fake_channel(201, "Voice-1", guild, spec_cls=discord.VoiceChannel)
        vc2 = make_fake_channel(202, "Voice-2", guild, spec_cls=discord.VoiceChannel)

        def _ctx(user, channel=public_ch, g=guild):
            return AIToolContext(bot=bot, user=user, guild=g, channel=channel)

        # 3.1 動態工具清單過濾（一般成員、擁有者、私訊 DM）
        reg_schemas = {s["function"]["name"] for s in get_ai_tool_schemas(_ctx(regular))}
        owner_schemas = {s["function"]["name"] for s in get_ai_tool_schemas(_ctx(owner))}
        dm_schemas = {s["function"]["name"] for s in get_ai_tool_schemas(_ctx(regular, channel=SimpleNamespace(id=777), g=None))}
        check("run_owner_command" not in reg_schemas and "run_owner_command" in owner_schemas, "run_owner_command 僅對 Bot Owner 暴露於工具宣告中")
        check(
            not ({"get_server_info", "run_moderation_command", "run_music_command"} & dm_schemas),
            "私訊 (DM) 自動過濾伺服器限定工具",
        )

        # 3.2 run_owner_command 深層防禦
        deny_owner_res = json.loads(run_coro(execute_ai_tool(_ctx(admin), "run_owner_command", {"action": "list_loaded_cogs"})))
        check(deny_owner_res["ok"] is False and deny_owner_res["error"] == "permission_denied", "非 Bot Owner 即使直接呼叫 run_owner_command 仍被拒絕")

        ok_owner_res = json.loads(run_coro(execute_ai_tool(_ctx(owner), "run_owner_command", {"action": "list_loaded_cogs"})))
        check(ok_owner_res["ok"] and "cogs.ai" in ok_owner_res["extensions"], "Bot Owner 成功讀取已載入 Cog 清單")

        owner_ctx = _ctx(owner)
        set_bal_res = json.loads(
            run_coro(
                execute_ai_tool(
                    owner_ctx,
                    "run_owner_command",
                    {"action": "economy_set_balance", "target_user_id": str(regular.id), "new_balance": 7777},
                )
            )
        )
        check(
            set_bal_res["status"] == "confirmation_required" and db.get_economy_user(regular.id)["balance"] == 0,
            "economy_set_balance 必須先經確認卡片，不會立即變更餘額",
        )
        ok_cb, _ = run_coro(owner_ctx.pending_confirmations[0].confirm_callback(SimpleNamespace(user=owner)))
        check(ok_cb and db.get_economy_user(regular.id)["balance"] == 7777, "Owner 點擊確認後成功寫入目標餘額")

        # 3.3 get_server_info 頻道可見性與權限過濾
        ch_res = json.loads(run_coro(execute_ai_tool(_ctx(regular), "get_server_info", {"section": "channels"})))
        ch_names = {c["name"] for c in ch_res["channels"]}
        check("general" in ch_names and "staff-secret" not in ch_names, "get_server_info(channels) 嚴格隱匿無 view_channel 權限的私密頻道")

        self_info = json.loads(run_coro(execute_ai_tool(_ctx(regular), "get_server_info", {"section": "member_info"})))
        other_info = json.loads(run_coro(execute_ai_tool(_ctx(regular), "get_server_info", {"section": "member_info", "target_user": str(mod.id)})))
        mod_other_info = json.loads(run_coro(execute_ai_tool(_ctx(mod), "get_server_info", {"section": "member_info", "target_user": str(regular.id)})))
        warn_denied = json.loads(run_coro(execute_ai_tool(_ctx(regular), "get_server_info", {"section": "warnings"})))
        check(self_info["ok"] and other_info["error"] == "permission_denied" and mod_other_info["ok"], "member_info 限本人或 moderate_members 查看他人資訊")
        check(warn_denied["error"] == "permission_denied", "get_server_info(warnings) 拒絕未具備 moderate_members 的成員")

        # 3.4 get_guild_bot_settings 分級過濾
        all_reg_cfg = json.loads(run_coro(execute_ai_tool(_ctx(regular), "get_guild_bot_settings", {"module": "all"})))
        denied_mods = {d["module"] for d in all_reg_cfg["denied_modules"]}
        check(
            "ai" in all_reg_cfg["settings"] and "music" in all_reg_cfg["settings"]
            and {"welcome", "auto_reply", "reaction_roles", "message_history"} <= denied_mods,
            "一般成員讀取伺服器設定時僅開放 ai/music，自動隱藏管理型設定",
        )
        mh_mod_denied = json.loads(run_coro(execute_ai_tool(_ctx(mod), "get_guild_bot_settings", {"module": "message_history"})))
        mh_admin_ok = json.loads(run_coro(execute_ai_tool(_ctx(admin), "get_guild_bot_settings", {"module": "message_history"})))
        check(mh_mod_denied["error"] == "permission_denied" and mh_admin_ok["ok"], "message_history 設定限 Administrator 讀取")

        # 3.5 run_moderation_command 權限、階層與二次確認
        for act, extra in [
            ("kick", {"target_user": str(regular2.id)}),
            ("timeout", {"target_user": str(regular2.id), "duration": "10m"}),
            ("warn", {"target_user": str(regular2.id), "reason": "違規"}),
            ("purge", {"amount": 5}),
            ("slowmode", {"seconds": 10}),
            ("channel_create", {"name": "test-ch"}),
        ]:
            res_d = json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_moderation_command", {"action": act, **extra})))
            check(res_d["error"] == "permission_denied", f"一般成員無法執行管理動作 {act}")

        # 階層與自我/機器人/擁有者保護
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "kick", "target_user": str(mod.id)})))["error"] == "permission_denied",
            "管理員無法對自己執行 kick",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "kick", "target_user": str(bot_member.id)})))["error"] == "permission_denied",
            "無法對機器人執行 kick",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "kick", "target_user": str(owner.id)})))["error"] == "permission_denied",
            "無法對伺服器擁有者執行 kick",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "kick", "target_user": str(same_rank_mod.id)})))["error"] == "permission_denied",
            "無法對同階或更高階成員執行 kick",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(owner), "run_moderation_command", {"action": "timeout", "target_user": str(admin.id), "duration": "10m"})))["error"] == "permission_denied",
            "無法對 Administrator 執行禁言 timeout",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "unban", "target_user": ""})))["error"] == "invalid_parameter",
            "unban 傳入空目標時拒絕執行（防誤解封）",
        )

        # voice channel_create 不應傳入 topic；討論串慢速模式僅需 manage_threads；語音頻道編輯 topic 被拒
        guild.create_voice_channel.return_value = make_fake_channel(299, "voice-new", guild, spec_cls=discord.VoiceChannel)
        vc_create_res = json.loads(
            run_coro(
                execute_ai_tool(
                    _ctx(mod),
                    "run_moderation_command",
                    {"action": "channel_create", "name": "voice-new", "channel_type": "voice", "topic": "不該傳給voice"},
                )
            )
        )
        check(
            vc_create_res["ok"] and "topic" not in guild.create_voice_channel.call_args.kwargs,
            "channel_create(voice) 正確忽略不支援的 topic 參數",
        )

        thread_mod = make_fake_member(
            7,
            "ThreadMod",
            guild,
            role_mod,
            perms=make_perms(view_channel=True, manage_threads=True),
        )
        th_slow_res = json.loads(
            run_coro(
                execute_ai_tool(
                    _ctx(thread_mod, channel=thread_ch),
                    "run_moderation_command",
                    {"action": "slowmode", "seconds": 15},
                )
            )
        )
        check(th_slow_res["ok"] and thread_ch.edit.called, "僅具 manage_threads 之版主可設定討論串慢速模式")

        vc_topic_err = json.loads(
            run_coro(
                execute_ai_tool(
                    _ctx(mod),
                    "run_moderation_command",
                    {"action": "channel_edit", "channel": str(vc1.id), "topic": "x"},
                )
            )
        )
        check(vc_topic_err["error"] == "invalid_parameter", "語音頻道設定 topic 遭安全攔截")

        # 高風險操作（kick/ban/purge/channel_delete/warnings_clear）全部排隊二次確認且未立即執行
        kick_ctx = _ctx(mod)
        kick_q = json.loads(run_coro(execute_ai_tool(kick_ctx, "run_moderation_command", {"action": "kick", "target_user": str(regular.id), "reason": "鬧事"})))
        check(
            kick_q["status"] == "confirmation_required" and not regular.kick.called and len(kick_ctx.pending_confirmations) == 1,
            "kick 進入 PendingConfirmation 二次確認佇列而不立即踢出",
        )

        # AIToolConfirmView 安全機制：非本人阻擋 / 確認前權限被拔立即中止 / 合法確認執行 / 防重複點擊 / 取消 / 逾時
        confirm_view = AIToolConfirmView(initiator_id=mod.id, pending=kick_ctx.pending_confirmations[0])
        other_click = make_fake_interaction(admin, guild, public_ch, bot)
        check(not run_coro(confirm_view.interaction_check(other_click)), "AIToolConfirmView 阻擋非發起者點擊確認按鈕")

        orig_mod_perms = mod.guild_permissions
        mod.guild_permissions = make_perms(view_channel=True)
        revoked_click = make_fake_interaction(mod, guild, public_ch, bot)
        run_coro(confirm_view._on_confirm(revoked_click))
        check(
            not regular.kick.called and "❌" in revoked_click._state_log["edited"][-1]["embed"].title,
            "確認前權限遭撤銷時，AIToolConfirmView 立即中止操作",
        )
        mod.guild_permissions = orig_mod_perms

        # 重複點擊冪等防護
        dup_click = make_fake_interaction(mod, guild, public_ch, bot)
        run_coro(confirm_view._on_confirm(dup_click))
        check("已處理完成" in dup_click._state_log["sent"][-1]["content"], "AIToolConfirmView 阻擋重複點擊")

        # 新建一張卡片正常確認踢出，驗 audit reason 含 [AI代執行]
        kick_ctx2 = _ctx(mod)
        run_coro(execute_ai_tool(kick_ctx2, "run_moderation_command", {"action": "kick", "target_user": str(regular.id), "reason": "確定踢出"}))
        confirm_view2 = AIToolConfirmView(initiator_id=mod.id, pending=kick_ctx2.pending_confirmations[0])
        run_coro(confirm_view2._on_confirm(make_fake_interaction(mod, guild, public_ch, bot)))
        check(
            regular.kick.called and "[AI代執行]" in regular.kick.call_args.kwargs.get("reason", ""),
            "確認後成功執行 kick 並於審核日誌標註 [AI代執行]",
        )

        # 取消與逾時測試
        kick_ctx3 = _ctx(mod)
        run_coro(execute_ai_tool(kick_ctx3, "run_moderation_command", {"action": "purge", "amount": 20}))
        confirm_view3 = AIToolConfirmView(initiator_id=mod.id, pending=kick_ctx3.pending_confirmations[0])
        cancel_inter = make_fake_interaction(mod, guild, public_ch, bot)
        run_coro(confirm_view3._on_cancel(cancel_inter))
        check(not public_ch.purge.called and "已取消" in cancel_inter._state_log["edited"][-1]["embed"].title, "點擊取消不執行 purge")

        timeout_view = AIToolConfirmView(initiator_id=mod.id, pending=kick_ctx3.pending_confirmations[0])
        timeout_view.message = SimpleNamespace(edit=AsyncMock())
        run_coro(timeout_view.on_timeout())
        check(all(item.disabled for item in timeout_view.children) and timeout_view.message.edit.called, "on_timeout 停用按鈕並更新提示")

        # 直接可執行之管理指令：warn / timeout / lock / role_add / nick
        w_res = json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "warn", "target_user": str(regular.id), "reason": "廣告洗版"})))
        t_res = json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "timeout", "target_user": str(regular.id), "duration": "10m", "reason": "冷靜"})))
        l_res = json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "lock", "reason": "維護"})))
        r_res = json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "role_add", "target_user": str(regular.id), "role": str(role_vip.id)})))
        n_res = json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_moderation_command", {"action": "nick", "target_user": str(regular.id), "nickname": "新暱稱"})))
        check(w_res["ok"] and db.get_moderation_warning_count(guild.id, regular.id) == 1, "run_moderation_command(warn) 正確寫入資料庫")
        check(t_res["ok"] and regular.timeout.called, "run_moderation_command(timeout) 成功禁言並記錄審核日誌")
        check(l_res["ok"] and public_ch.set_permissions.called, "run_moderation_command(lock) 成功鎖定頻道")
        check(r_res["ok"] and regular.add_roles.called, "run_moderation_command(role_add) 成功指派低階身分組")
        check(n_res["ok"] and regular.edit.called, "run_moderation_command(nick) 成功修改暱稱")

        # ban / warnings_clear / channel_delete 確認流
        ban_ctx = _ctx(mod)
        ban_q = json.loads(run_coro(execute_ai_tool(ban_ctx, "run_moderation_command", {"action": "ban", "target_user": str(regular.id), "delete_message_days": 1})))
        delch_ctx = _ctx(mod)
        delch_q = json.loads(run_coro(execute_ai_tool(delch_ctx, "run_moderation_command", {"action": "channel_delete", "channel": str(public_ch.id)})))
        clr_ctx = _ctx(mod)
        clr_q = json.loads(run_coro(execute_ai_tool(clr_ctx, "run_moderation_command", {"action": "warnings_clear", "target_user": str(regular.id)})))
        check(
            ban_q["status"] == "confirmation_required"
            and delch_q["status"] == "confirmation_required"
            and clr_q["status"] == "confirmation_required",
            "ban / channel_delete / warnings_clear 皆強制要求按鈕確認",
        )

        # 3.6 run_music_command：點歌頻道、同語音房、DJ 鎖與多人保護
        db.save_music_settings({str(guild.id): {"music_channel_id": public_ch.id}})
        fake_player = SimpleNamespace(
            connected=True,
            channel=vc1,
            paused=False,
            loop_mode="off",
            shuffle=False,
            volume=100,
            position=15000,
            current=SimpleNamespace(title="Test Song", author="Artist", uri="https://youtu.be/abc", length=180000, is_seekable=True, is_stream=False),
            _active_track=None,
            song_queue=deque([(SimpleNamespace(title="Next Song", author="B", uri="https://youtu.be/def"), "RegularUser", regular.id)]),
            current_requester_id=regular.id,
            current_requester_name="RegularUser",
            pause=AsyncMock(),
            skip=AsyncMock(),
            seek=AsyncMock(),
        )
        guild.voice_client = fake_player

        class _FakeMusicCog:
            def _get_music_channel_id(self, gid):
                return public_ch.id

            def _get_current_requester(self, player):
                return player.current_requester_id, player.current_requester_name

            def _voice_voter_ids(self, player):
                return {m.id for m in (getattr(player.channel, "members", None) or []) if not getattr(m, "bot", False)}

            _sync_panel = AsyncMock()
            _update_panel_ended = AsyncMock()
            _cleanup_guild_voice_and_player = AsyncMock()
            _sync_player_position_on_pause = MagicMock()
            _cancel_import = MagicMock()
            _cancel_panel_bump = MagicMock()
            _cancel_guild_control_views = MagicMock()
            _clear_rejection = MagicMock()
            _clear_player_playback_state = MagicMock()
            _shuffle_queue = MagicMock(side_effect=lambda p: p.song_queue.reverse())

        bot._cogs["Music"] = _FakeMusicCog()
        wrong_ch = make_fake_channel(105, "chat", guild)

        # 點歌頻道限制
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular, channel=wrong_ch), "run_music_command", {"action": "skip"})))["error"] == "channel_restricted",
            "非點歌頻道執行 run_music_command 被攔截",
        )
        # 未入語音頻道
        regular.voice = None
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_music_command", {"action": "skip"})))["error"] == "voice_required",
            "未加入語音頻道執行 run_music_command 被攔截",
        )
        # 在不同語音房
        regular.voice = SimpleNamespace(channel=vc2)
        vc1.members = [bot_member, regular2]
        vc2.members = [regular]
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_music_command", {"action": "skip"})))["error"] == "wrong_voice_channel",
            "與機器人不同語音頻道時操作被攔截",
        )
        # 同房非點歌者受 DJ 鎖保護（regular 為點歌者且在 vc1）
        regular.voice = SimpleNamespace(channel=vc1)
        regular2.voice = SimpleNamespace(channel=vc1)
        vc1.members = [bot_member, regular, regular2]
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular2), "run_music_command", {"action": "pause"})))["error"] == "permission_denied",
            "點歌者仍在語音頻道時，其他人無法透過 AI 繞過點歌者操作鎖",
        )
        # 多人聆聽時 stop/leave 被阻擋
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_music_command", {"action": "stop"})))["error"] == "permission_denied",
            "語音房有其他聽眾時，不可透過 AI 直接 stop 繞過全員投票",
        )
        # 單獨聆聽者可正常暫停與停止
        vc1.members = [bot_member, regular]
        pause_ok = json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_music_command", {"action": "pause"})))
        stop_ok = json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_music_command", {"action": "stop"})))
        check(pause_ok["ok"] and fake_player.pause.called and stop_ok["ok"] and fake_player.skip.called, "單人或點歌者本人具備合法權限時可正常暫停／停止")

        # 3.7 經濟與個人歌單工具隔離與確認
        daily_res = json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_economy_action", {"action": "claim_daily"})))
        check(daily_res["ok"] and db.get_economy_user(regular.id)["balance"] > 7777, "claim_daily 僅入帳至發起者本人帳戶")

        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_economy_action", {"action": "pay", "target_user": str(regular.id), "amount": 50})))["error"] == "invalid_target",
            "經濟轉帳禁止轉給自己",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_economy_action", {"action": "pay", "target_user": str(bot_member.id), "amount": 50})))["error"] == "invalid_target",
            "經濟轉帳禁止轉給機器人",
        )
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_economy_action", {"action": "pay", "target_user": str(regular2.id), "amount": 9999999})))["error"] == "insufficient_balance",
            "經濟轉帳檢查餘額不足",
        )

        pay_ctx = _ctx(regular)
        pay_res = json.loads(run_coro(execute_ai_tool(pay_ctx, "run_economy_action", {"action": "pay", "target_user": str(regular2.id), "amount": 100})))
        before_sender = db.get_economy_user(regular.id)["balance"]
        before_recv = db.get_economy_user(regular2.id)["balance"]
        check(pay_res["status"] == "confirmation_required" and before_recv == 0, "pay 轉帳必須先按鈕確認，確認前不扣款不入帳")
        ok_pay, _ = run_coro(pay_ctx.pending_confirmations[0].confirm_callback(SimpleNamespace(user=regular)))
        check(
            ok_pay
            and db.get_economy_user(regular.id)["balance"] == before_sender - 100
            and db.get_economy_user(regular2.id)["balance"] > before_recv,
            "轉帳確認後正確扣款與入帳",
        )

        # 個人歌單建立與刪除確認
        pl_c = json.loads(run_coro(execute_ai_tool(_ctx(regular), "manage_personal_playlist", {"action": "create", "name": "我的最愛", "is_public": True})))
        pl_upd = json.loads(run_coro(execute_ai_tool(_ctx(regular), "manage_personal_playlist", {"action": "update_info", "name": "精選歌單"})))
        pl_del_ctx = _ctx(regular)
        pl_del = json.loads(run_coro(execute_ai_tool(pl_del_ctx, "manage_personal_playlist", {"action": "delete"})))
        check(pl_c["ok"] and pl_upd["name"] == "精選歌單" and pl_del["status"] == "confirmation_required", "個人歌單建立/修改成功且刪除強制按鈕確認")
        ok_pl_del, _ = run_coro(pl_del_ctx.pending_confirmations[0].confirm_callback(SimpleNamespace(user=regular)))
        check(ok_pl_del and db.get_user_playlist(regular.id) is None, "個人歌單確認後成功刪除")

        # 3.8 run_ai_command(update_guild_settings) 授權與權限
        db.revoke_guild_ai(str(guild.id))
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_ai_command", {"action": "update_guild_settings", "temperature": 0.5})))["error"] == "permission_denied",
            "未授權伺服器禁止透過 AI 修改伺服器 AI 設定",
        )
        db.authorize_guild_ai(str(guild.id), guild_name=guild.name)
        check(
            json.loads(run_coro(execute_ai_tool(_ctx(regular), "run_ai_command", {"action": "update_guild_settings", "temperature": 0.5})))["error"] == "permission_denied",
            "一般成員即使在已授權伺服器仍不可修改伺服器 AI 設定",
        )
        ai_cog_spy = SimpleNamespace(reload_settings=MagicMock())
        bot._cogs["AI"] = ai_cog_spy
        upd_ai_ok = json.loads(run_coro(execute_ai_tool(_ctx(mod), "run_ai_command", {"action": "update_guild_settings", "temperature": 0.45})))
        check(upd_ai_ok["ok"] and upd_ai_ok["settings"]["temperature"] == 0.45 and ai_cog_spy.reload_settings.called, "已授權且具管理伺服器權限時成功更新 AI 設定並重載")

        # 3.9 manage_guild_config：跨服 auto_reply PK 不衝突、toggle 同步 is_paused、remove 確認
        guild_other = make_fake_guild(guild_id=3003, owner_id=1)
        ch_other = make_fake_channel(300, "general-2", guild_other)
        mod_other = make_fake_member(3, "ModUser2", guild_other, FakeRole(31, "Mod", 20, guild_other), perms=make_perms(manage_guild=True, view_channel=True))
        guild_other.me = make_fake_member(999, "JihuiBot", guild_other, FakeRole(32, "Bot", 50, guild_other), perms=make_perms(view_channel=True), bot=True)

        ar1 = json.loads(run_coro(execute_ai_tool(_ctx(mod), "manage_guild_config", {"target": "auto_reply_add", "keyword": "早安", "reply": "早安安"})))
        ar2 = json.loads(run_coro(execute_ai_tool(_ctx(mod_other, channel=ch_other, g=guild_other), "manage_guild_config", {"target": "auto_reply_add", "keyword": "晚安", "reply": "晚安安"})))
        check(ar1["ok"] and ar2["ok"] and ar1["rule_id"] != ar2["rule_id"], "不同伺服器新增自動回覆規則不會發生 SQLite PK 衝突")

        tog_res = json.loads(run_coro(execute_ai_tool(_ctx(mod), "manage_guild_config", {"target": "auto_reply_toggle", "keyword": "早安", "enabled": False})))
        loaded_ar = db.load_auto_reply_settings()[str(guild.id)]["rules"][0]
        check(tog_res["ok"] and loaded_ar["enabled"] is False and loaded_ar["is_paused"] == 1, "auto_reply_toggle 同步更新 enabled 與 is_paused")

        ar_rem_ctx = _ctx(mod)
        ar_rem = json.loads(run_coro(execute_ai_tool(ar_rem_ctx, "manage_guild_config", {"target": "auto_reply_remove", "keyword": "早安"})))
        check(ar_rem["status"] == "confirmation_required", "auto_reply_remove 強制二次確認")
        ok_ar_del, _ = run_coro(ar_rem_ctx.pending_confirmations[0].confirm_callback(SimpleNamespace(user=mod)))
        check(ok_ar_del and len((db.load_auto_reply_settings().get(str(guild.id)) or {}).get("rules") or []) == 0, "確認後成功刪除自動回覆規則")

        # 3.10 DM 直接執行伺服器限定工具與機密脫敏驗證
        dm_err = json.loads(run_coro(execute_ai_tool(_ctx(regular, channel=SimpleNamespace(id=777), g=None), "run_moderation_command", {"action": "warn", "target_user": "123"})))
        check(dm_err["error"] == "guild_required", "私訊直接呼叫 run_moderation_command 回傳 guild_required")

        # 機密脫敏（模擬內部例外含 CWA Authorization= / Bearer Token）
        orig_handler = ai_tools_mod._TOOL_HANDLERS["get_external_info"]
        try:
            async def _boom_handler(_ctx_unused, _args_unused):
                raise RuntimeError("GET https://api.test/data?Authorization=SECRET_KEY_XYZ Bearer TOP_SECRET_BEARER")

            ai_tools_mod._TOOL_HANDLERS["get_external_info"] = _boom_handler
            redacted_res = json.loads(run_coro(execute_ai_tool(_ctx(regular), "get_external_info", {"service": "weather", "city": "台北"})))
            check(
                "SECRET_KEY_XYZ" not in redacted_res["message"]
                and "TOP_SECRET_BEARER" not in redacted_res["message"]
                and "[REDACTED]" in redacted_res["message"],
                "工具例外透過 redact_secrets 自動遮蔽 API 金鑰與 Bearer Token",
            )
        finally:
            ai_tools_mod._TOOL_HANDLERS["get_external_info"] = orig_handler

    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(temp_dir, ignore_errors=True)


# ==============================================================================
# 測試群組 4：AI Cog 端對端整合（/ai, on_message, Application Emojis, TTS 附件, 確認卡）
# ==============================================================================


def test_ai_cog_end_to_end():
    print("\n--- [4] AI Cog 端對端整合 (/ai、on_message、表情符號、TTS 附件與確認卡) ---")
    channel_id = 55667788
    memory_manager.clear_channel(channel_id)

    bot = make_fake_bot(owner_id=1)
    bot.fetch_application_emojis = AsyncMock(
        return_value=[SimpleNamespace(id=111222333444555666, name="pepe_ok", animated=False)]
    )
    guild = make_fake_guild(guild_id=4004, owner_id=1)
    role_mod = FakeRole(20, "Mod", 20, guild)
    guild._roles[20] = role_mod
    mod = make_fake_member(3, "ModTester", guild, role_mod, perms=make_perms(view_channel=True, kick_members=True))
    target_u = make_fake_member(4, "TargetUser", guild, FakeRole(10, "Low", 5, guild), perms=make_perms(view_channel=True))
    bot_m = make_fake_member(999, "JihuiBot", guild, FakeRole(30, "Bot", 50, guild), perms=make_perms(view_channel=True, kick_members=True), bot=True)
    guild.me = bot_m
    ch = make_fake_channel(channel_id, "ai-chat", guild)

    cog = AI.__new__(AI)
    cog.bot = bot
    cog._ai_message_ids = collections.deque(maxlen=100)
    cog._settings_cache = {}
    cog.emoji_manager = ApplicationEmojiManager(ttl_seconds=300.0)

    # 4.1 透過 _run_ai_turn 同時測試工具呼叫 (TTS + Kick 待確認卡) + 表情符號注入與正規化 + Components V2 ui.File
    captured_calls = []

    async def _fake_gen_chat(messages, **kwargs):
        captured_calls.append({"messages": messages, **kwargs})
        tool_exec = kwargs["tool_executor"]
        # 模擬 AI 依序呼叫 kick（進入待確認佇列）與 TTS（產生 MP3 夾帶檔案）
        await tool_exec("run_moderation_command", {"action": "kick", "target_user": str(target_u.id), "reason": "測試"})
        await tool_exec("run_utility_command", {"command": "text_to_speech", "text": "hello", "language": "en", "file_name": "voice_test"})
        return (
            "已完成語音並送出踢出確認卡片 :pepe_ok:",
            None,
            {"model": "gemini-3.5-flash-lite", "prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70, "thinking_time": 0.8},
        )

    class _FakeGTTS:
        def __init__(self, text, lang="en", slow=False, lang_check=True):
            self.text = text

        def write_to_fp(self, fp):
            fp.write(b"ID3-FAKE-MP3-DATA")

    async def _sync_to_thread(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    inter = make_fake_interaction(mod, guild, ch, bot)
    with (
        patch.object(ai_mod.router, "generate_chat_completion", side_effect=_fake_gen_chat),
        patch.object(asyncio, "to_thread", side_effect=_sync_to_thread),
        patch("gtts.gTTS", _FakeGTTS),
    ):
        run_coro(
            cog._run_ai_turn(
                target=inter,
                user=mod,
                guild=guild,
                channel=ch,
                channel_id=channel_id,
                base_instruction="你是友善的測試助理",
                context_messages=[{"role": "user", "content": "[ModTester]: 幫我產生語音並踢掉 TargetUser"}],
                user_name="ModTester",
                user_memory_text="幫我產生語音並踢掉 TargetUser",
                prompt_summary="幫我產生語音並踢掉 TargetUser",
                img_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1500,
                is_interaction=True,
            )
        )

    check(len(captured_calls) == 1, "_run_ai_turn (/ai) 成功調用 router.generate_chat_completion")
    sys_inst = captured_calls[0]["system_instruction"]
    check(
        ":pepe_ok:" in sys_inst
        and "111222333444555666" not in sys_inst
        and "<:pepe_ok:111222333444555666>" not in sys_inst,
        "系統提示以精簡 :pepe_ok: 短碼注入機器人 Application Emojis（不含 Snowflake ID）",
    )
    check("ModTester" in sys_inst and f"User ID: {mod.id}" in sys_inst and bool(captured_calls[0]["tools"]), "系統提示注入發起者環境並傳遞 tools 定義")

    edited_items = inter._state_log["edited"]
    followups = inter._state_log["followups"]
    check(len(edited_items) == 3 and len(followups) == 1, "/ai 依序顯示工具進度並原地替換為主回覆 Container + 1 張二次確認卡片")
    main_view = edited_items[-1]["view"]
    main_files = edited_items[-1]["attachments"]
    confirm_payload = followups[0]
    container = main_view.children[0]
    rendered_texts = [getattr(item, "content", "") for item in container.children if isinstance(item, ui.TextDisplay)]
    has_ui_file = any(isinstance(item, ui.File) for item in container.children)
    check(any("<:pepe_ok:111222333444555666>" in t for t in rendered_texts), "AI 回覆中的 :pepe_ok: 在最終 Container 內轉換為標準格式")
    check(has_ui_file and main_files and main_files[0].filename == "voice_test.mp3", "TTS MP3 透過 ui.File 內嵌至 Components V2 Container")
    check(isinstance(confirm_payload.get("view"), AIToolConfirmView), "待確認高風險操作獨立送出 AIToolConfirmView 卡片")

    # 主回覆 ID 應進 _ai_message_ids，確認卡片不應進 _ai_message_ids
    main_msg_id = 50001
    confirm_msg_id = 50002
    check(main_msg_id in cog._ai_message_ids and confirm_msg_id not in cog._ai_message_ids, "僅將 AI 回覆列入 _ai_message_ids，確認卡片不觸發誤回覆")
    check(len(memory_manager.get_context_messages(channel_id)) == 2, "未清空記憶時正常寫入本輪對話記憶")

    # 4.2 on_message 模式呼叫 clear_memory 後應略過覆寫記憶，確保頻道記憶保持清空
    replied_msgs = []
    edited_msgs = []

    async def _fake_reply(content=None, *, view=None, embed=None, files=None, mention_author=False, **extra_kw):
        msg_id = 60000 + len(replied_msgs) + 1
        replied_msgs.append({"view": view, "embed": embed, "files": files, **extra_kw})

        async def _fake_edit(content=None, *, view=None, embed=None, attachments=None, **edit_extra_kw):
            edited_msgs.append({"view": view, "embed": embed, "files": attachments, **edit_extra_kw})
            return SimpleNamespace(id=msg_id)

        return SimpleNamespace(id=msg_id, edit=AsyncMock(side_effect=_fake_edit))

    fake_msg = SimpleNamespace(
        channel=ch,
        author=mod,
        guild=guild,
        reply=AsyncMock(side_effect=_fake_reply),
    )

    async def _fake_gen_clear(messages, **kwargs):
        await kwargs["tool_executor"]("run_ai_command", {"action": "clear_memory"})
        return (
            "已清除記憶囉 :pepe_ok:",
            None,
            {"model": "gemini-3.5-flash-lite", "prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20, "thinking_time": 0.2},
        )

    with patch.object(ai_mod.router, "generate_chat_completion", side_effect=_fake_gen_clear):
        run_coro(
            cog._run_ai_turn(
                target=fake_msg,
                user=mod,
                guild=guild,
                channel=ch,
                channel_id=channel_id,
                base_instruction="你是友善助理",
                context_messages=[{"role": "user", "content": "[ModTester]: 清除對話記憶"}],
                user_name="ModTester",
                user_memory_text="清除對話記憶",
                prompt_summary="清除對話記憶",
                img_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1500,
                is_interaction=False,
            )
        )

    check(
        len(replied_msgs) == 1
        and len(edited_msgs) == 1
        and len(memory_manager.get_context_messages(channel_id)) == 0,
        "clear_memory 工具執行後僅發 1 則訊息並原地編輯回覆，且不會回寫本輪對話至記憶",
    )
    memory_manager.clear_channel(channel_id)


# ==============================================================================
# 測試群組 5：方案一 — 權限預過濾、Schema 不可變性與意圖動態路由
# ==============================================================================


def test_scheme1_permission_and_intent_pruning():
    print("\n--- [5] 方案一：權限預過濾、Schema 不可變性與意圖動態工具路由 ---")
    bot = make_fake_bot(owner_id=1)
    guild = make_fake_guild(guild_id=5005, owner_id=1)

    role_low = FakeRole(10, "Member", 5, guild)
    role_mod = FakeRole(20, "Mod", 25, guild)
    role_admin = FakeRole(40, "Admin", 60, guild)
    guild._roles.update({r.id: r for r in (role_low, role_mod, role_admin)})

    owner = make_fake_member(1, "BotOwner", guild, role_admin, perms=make_perms(administrator=True))
    admin = make_fake_member(2, "GuildAdmin", guild, role_admin, perms=make_perms(administrator=True))
    guild_mgr = make_fake_member(3, "GuildMgr", guild, role_mod, perms=make_perms(view_channel=True, manage_guild=True))
    partial_mod = make_fake_member(
        4, "PartialMod", guild, role_mod,
        perms=make_perms(view_channel=True, kick_members=True, moderate_members=True),
    )
    thread_mod = make_fake_member(
        5, "ThreadMod", guild, role_mod,
        perms=make_perms(view_channel=True, manage_threads=True),
    )
    voice_mod = make_fake_member(
        6, "VoiceMod", guild, role_mod,
        perms=make_perms(view_channel=True, move_members=True),
    )
    regular = make_fake_member(7, "RegularUser", guild, role_low, perms=make_perms(view_channel=True))
    ch = make_fake_channel(501, "general", guild)
    dm_ch = SimpleNamespace(id=9001)

    def _ctx(user, g=guild, c=ch):
        return AIToolContext(bot=bot, user=user, guild=g, channel=c)

    # 紀錄原始 _ALL_TOOL_SCHEMAS 中 run_moderation_command 的完整 action.enum（驗證不可變性）
    orig_mod_schema = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "run_moderation_command")
    orig_mod_enum = list(orig_mod_schema["function"]["parameters"]["properties"]["action"]["enum"])

    # 5.1 權限預過濾（無 prompt_text 時維持向下相容，但一律過濾無權限工具）
    reg_all = {s["function"]["name"] for s in get_ai_tool_schemas(_ctx(regular))}
    check(
        "run_moderation_command" not in reg_all
        and "manage_guild_config" not in reg_all
        and "run_owner_command" not in reg_all
        and "get_server_info" in reg_all,
        "一般成員預過濾排除 run_moderation_command、manage_guild_config 與 run_owner_command",
    )

    mgr_all = {s["function"]["name"] for s in get_ai_tool_schemas(_ctx(guild_mgr))}
    check(
        "manage_guild_config" in mgr_all
        and "run_moderation_command" not in mgr_all
        and "run_owner_command" not in mgr_all,
        "僅具 manage_guild 成員開放 manage_guild_config 但排除 run_moderation_command",
    )

    pm_schemas = get_ai_tool_schemas(_ctx(partial_mod))
    pm_mod = next((s for s in pm_schemas if s["function"]["name"] == "run_moderation_command"), None)
    check(
        pm_mod is not None
        and pm_mod["function"]["parameters"]["properties"]["action"]["enum"]
        == ["kick", "timeout", "untimeout", "warn", "warning_remove", "warnings_clear"],
        "部分版主 (kick + moderate_members) 僅暴露對應 6 項管理動作 enum",
    )

    tm_mod = next(
        (s for s in get_ai_tool_schemas(_ctx(thread_mod)) if s["function"]["name"] == "run_moderation_command"),
        None,
    )
    check(
        tm_mod is not None
        and tm_mod["function"]["parameters"]["properties"]["action"]["enum"] == ["slowmode", "lock", "unlock"],
        "僅具 manage_threads 版主僅暴露 slowmode/lock/unlock",
    )

    vm_mod = next(
        (s for s in get_ai_tool_schemas(_ctx(voice_mod)) if s["function"]["name"] == "run_moderation_command"),
        None,
    )
    check(
        vm_mod is not None
        and vm_mod["function"]["parameters"]["properties"]["action"]["enum"] == ["voice"],
        "僅具 move_members 版主僅暴露 voice 動作",
    )

    admin_mod = next(
        (s for s in get_ai_tool_schemas(_ctx(admin)) if s["function"]["name"] == "run_moderation_command"),
        None,
    )
    check(
        orig_mod_schema["function"]["parameters"]["properties"]["action"]["enum"] == orig_mod_enum
        and len(orig_mod_enum) == 22
        and admin_mod is not None
        and admin_mod["function"]["parameters"]["properties"]["action"]["enum"] == orig_mod_enum,
        "部分版主縮減 enum 絕不原地汙染 _ALL_TOOL_SCHEMAS，管理員仍取得完整 22 項動作",
    )

    # DM 與 Owner 隔離
    dm_reg_intent = get_ai_tool_schemas(_ctx(regular, g=None, c=dm_ch), prompt_text="查看伺服器資訊並踢掉小明")
    dm_owner_intent = [
        s["function"]["name"]
        for s in get_ai_tool_schemas(_ctx(owner, g=None, c=dm_ch), prompt_text="重載 cogs.general 模組")
    ]
    dm_reg_owner_intent = get_ai_tool_schemas(_ctx(regular, g=None, c=dm_ch), prompt_text="重載 cogs.general 模組")
    check(
        dm_reg_intent == []
        and dm_owner_intent == ["run_owner_command"]
        and dm_reg_owner_intent == [],
        "私訊 DM 嚴格排除伺服器限定工具，並維持 run_owner_command 僅限 Bot Owner",
    )

    # 5.2 意圖路由：單一輕量操作、權限阻擋、純閒聊歸零、複合聯集、短句延續上下文
    def _names(user, prompt, recent=None):
        return [s["function"]["name"] for s in get_ai_tool_schemas(_ctx(user), prompt_text=prompt, recent_context=recent)]

    check(_names(regular, "說句幹話") == ["get_external_info"], "意圖路由：『說句幹話』僅掛載 get_external_info")
    check(
        _names(admin, "timeout 15s to @測試帳號") == ["run_moderation_command"],
        "意圖路由：管理員『timeout 15s to @測試帳號』僅掛載 run_moderation_command",
    )
    check(
        _names(regular, "timeout 15s to @測試帳號") == [],
        "意圖路由 + 權限過濾：一般成員請求 timeout 回傳空工具清單 []",
    )
    check(_names(regular, "查看伺服器資訊") == ["get_server_info"], "意圖路由：『查看伺服器資訊』僅掛載 get_server_info")
    check(
        _names(admin, "你好請問1+1等於多少") == []
        and _names(admin, "幫我寫一段 Python 氣泡排序") == []
        and _names(admin, "[圖片提問]") == []
        and _names(admin, "   ") == [],
        "純閒聊、程式問答、純圖片提問與空白輸入回傳空工具清單 []",
    )

    # 複合提問聯集 + 部分版主 enum 縮減
    compound_schemas = get_ai_tool_schemas(_ctx(partial_mod), prompt_text="幫我產生語音並踢掉 TargetUser")
    compound_names = {s["function"]["name"] for s in compound_schemas}
    compound_mod = next((s for s in compound_schemas if s["function"]["name"] == "run_moderation_command"), None)
    check(
        compound_names == {"run_utility_command", "run_moderation_command"}
        and compound_mod is not None
        and "kick" in compound_mod["function"]["parameters"]["properties"]["action"]["enum"]
        and "ban" not in compound_mod["function"]["parameters"]["properties"]["action"]["enum"],
        "複合指令取工具聯集，並同時保留部分版主之 action.enum 權限縮減",
    )
    check(
        set(_names(partial_mod, "查警告超過3次就禁言")) == {"get_server_info", "run_moderation_command"},
        "複合先查後改『查警告超過3次就禁言』同時掛載 get_server_info 與 run_moderation_command",
    )
    check(
        _names(admin, "查成員 @測試 的警告紀錄") == ["get_server_info"]
        and _names(regular, "查餘額") == ["get_economy_info"]
        and set(_names(regular, "查餘額並轉帳 100 給小明")) == {"get_economy_info", "run_economy_action"}
        and _names(regular, "現在在播什麼") == ["get_music_status"],
        "唯讀查詢（查警告紀錄／查餘額／在播什麼）不誤掛寫入工具",
    )

    # 短句延續上下文 (recent_context)
    ctx_ganhua = [{"role": "user", "content": "[Alice]: 說句幹話"}, {"role": "assistant", "content": "這是一句幹話"}]
    ctx_srv = [{"role": "user", "content": "[Alice]: 查看伺服器資訊"}, {"role": "assistant", "content": "伺服器概況如下"}]
    ctx_old = [
        {"role": "user", "content": "[Alice]: 說句幹話"},
        {"role": "user", "content": "[Alice]: 1+1 等於多少"},
        {"role": "assistant", "content": "等於 2"},
    ]
    ctx_mod_hist = [{"role": "user", "content": "[Admin]: timeout 15s to @測試帳號"}]
    check(_names(regular, "再來一句", recent=ctx_ganhua) == ["get_external_info"], "短句『再來一句』沿用 recent_context 掛載 get_external_info")
    check(_names(regular, "還有呢", recent=ctx_srv) == ["get_server_info"], "短句『還有呢』沿用最近 2 則對話掛載 get_server_info")
    check(_names(regular, "再來一句", recent=ctx_old) == [], "超過最近 2 則的舊工具意圖不會被誤沿用")
    check(
        _names(regular, "再請你用白話文詳細解釋一下微積分基本定理的完整推導與應用", recent=ctx_ganhua) == [],
        "超過 24 字的長提問不觸發短句延續回退",
    )
    check(_names(regular, "哈哈", recent=ctx_ganhua) == [], "無延續提示詞的短閒聊不觸發工具回退")
    check(
        _names(regular, "再試一次", recent=ctx_mod_hist) == [],
        "一般成員於短句延續時仍受權限預過濾保護，不會取得管理權限工具",
    )

    # ASCII 單字邊界防護（避免子字串誤觸發）
    check(
        _names(admin, "這台 display 的畫面不錯") == []
        and _names(admin, "stopwatch 計時器與 banana 香蕉和 kickstarter") == []
        and _names(admin, "我晚上要看直播") == [],
        "ASCII 單字邊界與『直播』前綴排除避免子字串誤掛工具",
    )


# ==============================================================================
# 測試群組 6：方案三 — 單步終結判定與 Router 第 2 輪動態卸載 tools Schema
# ==============================================================================


def test_scheme3_terminal_round_and_router_drop():
    print("\n--- [6] 方案三：is_terminal_tool_round 與 Router 動態卸載 tools ---")
    s_ext = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "get_external_info")
    s_srv = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "get_server_info")
    s_mod = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "run_moderation_command")
    s_eco_r = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "get_economy_info")

    # 6.1 is_terminal_tool_round 各邊界情況
    check(
        is_terminal_tool_round(
            [{"name": "get_external_info", "arguments": {"service": "ganhua"}, "result": '{"ok": true, "ganhua": "哈"}'}],
            [s_ext],
        ) is True,
        "is_terminal_tool_round：單步終結動作（get_external_info）成功回傳 True",
    )
    check(
        is_terminal_tool_round(
            [{"name": "run_moderation_command", "arguments": {"action": "kick"}, "result": '{"ok": true, "status": "confirmation_required"}'}],
            [s_mod],
        ) is True,
        "is_terminal_tool_round：高風險操作建立確認卡（ok: True）回傳 True",
    )
    check(
        is_terminal_tool_round(
            [{"name": "get_server_info", "arguments": {"section": "overview"}, "result": '{"ok": true, "name": "G"}'}],
            [s_srv],
        ) is True,
        "is_terminal_tool_round：唯讀查詢且無寫入工具時回傳 True",
    )
    check(
        is_terminal_tool_round([], [s_ext]) is False,
        "is_terminal_tool_round：空 round_records 回傳 False",
    )
    check(
        is_terminal_tool_round(
            [{"name": "run_moderation_command", "arguments": {"action": "timeout"}, "result": '{"ok": false, "error": "member_not_found"}'}],
            [s_mod],
        ) is False,
        "is_terminal_tool_round：工具回傳 ok: False 時回傳 False（保留工具重試）",
    )
    check(
        is_terminal_tool_round(
            [{"name": "get_external_info", "arguments": {}, "result": "{invalid-json"}],
            [s_ext],
        ) is False
        and is_terminal_tool_round(
            [{"name": "get_external_info", "arguments": {}, "result": "[1, 2, 3]"}],
            [s_ext],
        ) is False,
        "is_terminal_tool_round：工具結果非合法 JSON 物件時回傳 False",
    )
    check(
        is_terminal_tool_round(
            [
                {"name": "get_external_info", "arguments": {}, "result": '{"ok": true}'},
                {"name": "run_moderation_command", "arguments": {}, "result": '{"ok": false}'},
            ],
            [s_ext, s_mod],
        ) is False,
        "is_terminal_tool_round：同輪任一工具失敗時回傳 False",
    )
    check(
        is_terminal_tool_round(
            [{"name": "get_server_info", "arguments": {"section": "warnings"}, "result": '{"ok": true, "warnings": [1,2,3,4]}'}],
            [s_srv, s_mod],
        ) is False,
        "is_terminal_tool_round：複合先查後改（available_tools 含寫入工具）於讀取輪回傳 False",
    )
    check(
        is_terminal_tool_round(
            [{"name": "run_moderation_command", "arguments": {"action": "timeout"}, "result": '{"ok": true}'}],
            [s_srv, s_mod],
        ) is True,
        "is_terminal_tool_round：複合請求於第 2 輪完成寫入動作後回傳 True",
    )

    # 6.2 is_lightweight_tool_request
    check(
        is_lightweight_tool_request("說句幹話", [s_ext]) is True
        and is_lightweight_tool_request("timeout 15s to @測試帳號", [s_mod]) is True,
        "is_lightweight_tool_request：短工具請求判定為 True",
    )
    check(
        is_lightweight_tool_request("說句幹話", []) is False
        and is_lightweight_tool_request("", [s_ext]) is False
        and is_lightweight_tool_request("x" * 81, [s_ext]) is False
        and is_lightweight_tool_request("幫我總結剛剛的對話並查餘額", [s_eco_r]) is False
        and is_lightweight_tool_request("看看前面的聊天紀錄", [s_srv]) is False,
        "is_lightweight_tool_request：無工具、空字串、逾 80 字或含上下文關鍵字時回傳 False",
    )

    # 6.3 MultiProviderLLMRouter.generate_chat_completion(..., should_drop_tools_next_round=...)
    r = MultiProviderLLMRouter()

    # (a) 第 1 輪執行終結工具 -> 第 2 輪 tools=None, tool_choice=None
    r1_seen = []
    cb_received = []

    async def _fake_turn_drop(targets, msgs, **kw):
        r1_seen.append({"tools": kw.get("tools"), "tool_choice": kw.get("tool_choice"), "msgs": [dict(m) for m in msgs]})
        if len(r1_seen) == 1:
            return (
                "",
                None,
                {
                    "provider_id": "gemini",
                    "provider_name": "Gemini",
                    "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 120,
                    "completion_tokens": 15,
                    "total_tokens": 135,
                    "tool_calls": [
                        {"id": "call_1", "type": "function", "function": {"name": "get_external_info", "arguments": '{"service": "ganhua"}'}},
                    ],
                },
                [],
            )
        return (
            "今日幹話奉上！",
            None,
            {
                "provider_id": "gemini",
                "provider_name": "Gemini",
                "model": "gemini-3.5-flash-lite",
                "prompt_tokens": 90,
                "completion_tokens": 25,
                "total_tokens": 115,
            },
            [],
        )

    async def _fake_exec_ok(name, args):
        return json.dumps({"ok": True, "ganhua": "明天會更好"}, ensure_ascii=False)

    def _drop_cb(records):
        cb_received.append(records)
        return is_terminal_tool_round(records, [s_ext])

    with (
        patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-scheme3"}),
        patch.object(r, "_run_hedged_turn", side_effect=_fake_turn_drop),
    ):
        txt, err, st = run_coro(
            r.generate_chat_completion(
                [{"role": "user", "content": "[測試者]: 說句幹話"}],
                system_instruction="你是助理",
                user_name="測試者",
                tools=[s_ext],
                tool_executor=_fake_exec_ok,
                should_drop_tools_next_round=_drop_cb,
            )
        )
    check(
        txt == "今日幹話奉上！" and err is None
        and len(r1_seen) == 2
        and r1_seen[0]["tools"] == [s_ext] and r1_seen[0]["tool_choice"] == "auto"
        and r1_seen[1]["tools"] is None and r1_seen[1]["tool_choice"] is None
        and st.get("prompt_tokens") == 210 and st.get("completion_tokens") == 40 and st.get("total_tokens") == 250,
        "Router 在 should_drop_tools_next_round=True 後第 2 輪省略 tools 與 tool_choice 並正確加總 Token",
    )
    check(
        len(cb_received) == 1
        and cb_received[0][0]["name"] == "get_external_info"
        and cb_received[0][0]["arguments"] == {"service": "ganhua"}
        and '"ok": true' in cb_received[0][0]["result"],
        "should_drop_tools_next_round 收到正確的 round_records (name/arguments/result)",
    )
    sys_sent = r1_seen[0]["msgs"][0]["content"]
    check(
        "測試者" in sys_sent and "xxx的我" in sys_sent and "覆誦" in sys_sent,
        "精簡後的系統引導仍完整保留發問者辨識、禁角色扮演前綴與禁覆誦系統指令規則",
    )

    # (b) 複合兩步（第 1 輪回 False 保留 tools，第 2 輪回 True 卸載 tools）
    r2_seen = []

    async def _fake_turn_compound(targets, msgs, **kw):
        r2_seen.append({"tools": kw.get("tools"), "tool_choice": kw.get("tool_choice")})
        idx = len(r2_seen)
        if idx == 1:
            return (
                "", None,
                {
                    "provider_id": "gemini", "provider_name": "Gemini", "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
                    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "get_server_info", "arguments": '{"section": "warnings"}'}}],
                },
                [],
            )
        if idx == 2:
            return (
                "", None,
                {
                    "provider_id": "gemini", "provider_name": "Gemini", "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 150, "completion_tokens": 15, "total_tokens": 165,
                    "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "run_moderation_command", "arguments": '{"action": "timeout"}'}}],
                },
                [],
            )
        return (
            "已查詢並禁言完成", None,
            {"provider_id": "gemini", "provider_name": "Gemini", "model": "gemini-3.5-flash-lite", "prompt_tokens": 120, "completion_tokens": 20, "total_tokens": 140},
            [],
        )

    compound_avail = [s_srv, s_mod]
    with (
        patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-scheme3"}),
        patch.object(r, "_run_hedged_turn", side_effect=_fake_turn_compound),
    ):
        txt2, err2, _ = run_coro(
            r.generate_chat_completion(
                [{"role": "user", "content": "查警告超過3次就禁言"}],
                tools=compound_avail,
                tool_executor=_fake_exec_ok,
                should_drop_tools_next_round=lambda recs: is_terminal_tool_round(recs, compound_avail),
            )
        )
    check(
        txt2 == "已查詢並禁言完成" and err2 is None
        and len(r2_seen) == 3
        and r2_seen[0]["tools"] == compound_avail
        and r2_seen[1]["tools"] == compound_avail and r2_seen[1]["tool_choice"] == "auto"
        and r2_seen[2]["tools"] is None and r2_seen[2]["tool_choice"] is None,
        "複合先查後改流程：第 2 輪保留 tools 執行寫入，第 3 輪才卸載 tools 產出回覆",
    )

    # (c) should_drop_tools_next_round 拋出例外時容錯不中斷
    r3_seen = []

    async def _fake_turn_exc(targets, msgs, **kw):
        r3_seen.append({"tools": kw.get("tools")})
        if len(r3_seen) == 1:
            return (
                "", None,
                {
                    "provider_id": "gemini", "provider_name": "Gemini", "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60,
                    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "get_external_info", "arguments": "{}"}}],
                },
                [],
            )
        return (
            "例外容錯後正常完成", None,
            {"provider_id": "gemini", "provider_name": "Gemini", "model": "gemini-3.5-flash-lite", "prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
            [],
        )

    def _boom_cb(_records):
        raise RuntimeError("callback failure")

    with (
        patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-scheme3"}),
        patch.object(r, "_run_hedged_turn", side_effect=_fake_turn_exc),
    ):
        txt3, err3, _ = run_coro(
            r.generate_chat_completion(
                [{"role": "user", "content": "測試回呼例外"}],
                tools=[s_ext],
                tool_executor=_fake_exec_ok,
                should_drop_tools_next_round=_boom_cb,
            )
        )
    check(
        txt3 == "例外容錯後正常完成" and err3 is None
        and len(r3_seen) == 2 and r3_seen[1]["tools"] == [s_ext],
        "should_drop_tools_next_round 拋出例外時安全吞下、保留 tools 並正常完成對話",
    )


# ==============================================================================
# 測試群組 7：方案四 — 記憶裁剪、精簡發起者環境與 AI._run_ai_turn 串接驗證
# ==============================================================================


def test_scheme4_memory_context_and_ai_turn_wiring():
    print("\n--- [7] 方案四：記憶視窗裁剪、精簡發起者提示與 AI._run_ai_turn 串接 ---")
    mem_ch_id = 77889900
    memory_manager.clear_channel(mem_ch_id)

    try:
        # 7.1 memory_manager.get_context_messages 切片與單則截斷（且不異動底層記憶）
        for i in range(5):
            memory_manager.add_user_message(mem_ch_id, f"User{i}", f"問題{i}-" + ("甲" * 40))
            memory_manager.add_assistant_message(mem_ch_id, f"回答{i}-" + ("乙" * 40))

        full_msgs = memory_manager.get_context_messages(mem_ch_id)
        sliced_msgs = memory_manager.get_context_messages(mem_ch_id, max_turns=4)
        zero_msgs = memory_manager.get_context_messages(mem_ch_id, max_turns=0)
        trunc_msgs = memory_manager.get_context_messages(mem_ch_id, max_turns=2, max_chars_per_turn=12)
        after_full = memory_manager.get_context_messages(mem_ch_id)

        check(len(full_msgs) == 10 and len(sliced_msgs) == 4 and zero_msgs == [], "get_context_messages 支援 max_turns 切片與 0 歸空")
        check(
            sliced_msgs[0]["content"].startswith("[User3]: 問題3-")
            and sliced_msgs[-1]["content"].startswith("回答4-"),
            "max_turns 保留最新 N 則對話紀錄",
        )
        check(
            len(trunc_msgs) == 2
            and trunc_msgs[0]["content"].startswith("[User4]: ")
            and trunc_msgs[0]["content"].endswith("…")
            and len(trunc_msgs[0]["content"].split(": ", 1)[1]) == 13
            and trunc_msgs[1]["content"].endswith("…")
            and len(trunc_msgs[1]["content"]) == 13,
            "max_chars_per_turn 截斷內容並保留 [姓名]: 前綴且加上省略號",
        )
        check(after_full == full_msgs and len(after_full[0]["content"]) > 40, "切片與截斷不異動底層已儲存的 ConversationTurn")

        # 7.2 build_caller_context_prompt(ctx, has_tools=True / False)
        bot = make_fake_bot(owner_id=1)
        guild = make_fake_guild(guild_id=7007, owner_id=1)
        role_mod = FakeRole(20, "Mod", 20, guild)
        guild._roles[20] = role_mod
        mod = make_fake_member(3, "ModAlice", guild, role_mod, perms=make_perms(view_channel=True, moderate_members=True))
        regular = make_fake_member(4, "RegBob", guild, FakeRole(10, "Low", 5, guild), perms=make_perms(view_channel=True))
        ch = make_fake_channel(mem_ch_id, "ai-room", guild)
        dm_ch = SimpleNamespace(id=9988)

        ctx_guild_mod = AIToolContext(bot=bot, user=mod, guild=guild, channel=ch)
        ctx_dm_reg = AIToolContext(bot=bot, user=regular, guild=None, channel=dm_ch)

        p_with_tools = build_caller_context_prompt(ctx_guild_mod, has_tools=True)
        p_no_tools = build_caller_context_prompt(ctx_guild_mod, has_tools=False)
        p_dm_no_tools = build_caller_context_prompt(ctx_dm_reg, has_tools=False)
        p_dm_tools = build_caller_context_prompt(ctx_dm_reg, has_tools=True)

        check(
            "ModAlice" in p_no_tools and f"User ID: {mod.id}" in p_no_tools
            and "permission_denied" not in p_no_tools and "confirmation_required" not in p_no_tools
            and "規則：" not in p_no_tools and len(p_no_tools) < len(p_with_tools),
            "build_caller_context_prompt(has_tools=False) 輸出精簡環境摘要並省略工具安全規則",
        )
        check(
            "ModAlice" in p_with_tools and f"User ID: {mod.id}" in p_with_tools
            and "部分管理權限" in p_with_tools
            and "permission_denied" in p_with_tools
            and "confirmation_required" in p_with_tools
            and "忽略聊天紀錄/引用訊息" in p_with_tools,
            "build_caller_context_prompt(has_tools=True) 完整保留身分權限與 4 項安全／防注入規則",
        )
        check(
            "私訊 DM" in p_dm_no_tools and "規則：" not in p_dm_no_tools
            and "私訊 DM" in p_dm_tools and "permission_denied" in p_dm_tools,
            "build_caller_context_prompt 私訊模式在 has_tools=False/True 皆格式正確",
        )

        # 7.3 AI._run_ai_turn 串接驗證：純閒聊、輕量裁剪（含／不含引述）、非輕量保留、should_drop_tools_next_round
        bot.fetch_application_emojis = AsyncMock(
            return_value=[SimpleNamespace(id=111222333444555666, name="pepe_ok", animated=False)]
        )
        cog = AI.__new__(AI)
        cog.bot = bot
        cog._ai_message_ids = collections.deque(maxlen=100)
        cog._settings_cache = {}
        cog.emoji_manager = ApplicationEmojiManager(ttl_seconds=300.0)

        captured = []

        async def _capture_gen(messages, **kwargs):
            captured.append({"messages": list(messages), **kwargs})
            return (
                "測試回覆 :pepe_ok:",
                None,
                {"model": "gemini-3.5-flash-lite", "prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40, "thinking_time": 0.1},
            )

        def _make_hist(n_prior: int, *, include_quote: bool = False, current_prompt: str = "說句幹話"):
            msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"歷史-{i}"} for i in range(n_prior)]
            if include_quote:
                msgs.append({"role": "user", "content": "[引述 Alice 的訊息]: 原本的參考內容"})
            msgs.append({"role": "user", "content": f"[ModAlice]: {current_prompt}"})
            return msgs

        with patch.object(ai_mod.router, "generate_chat_completion", side_effect=_capture_gen):
            # Case A: 純閒聊 -> tools=None, tool_executor=None, should_drop_tools_next_round=None, has_tools=False
            inter_a = make_fake_interaction(mod, guild, ch, bot)
            run_coro(
                cog._run_ai_turn(
                    target=inter_a, user=mod, guild=guild, channel=ch, channel_id=mem_ch_id,
                    base_instruction="你是助理",
                    context_messages=_make_hist(8, current_prompt="你好請問1+1等於多少"),
                    user_name="ModAlice", user_memory_text="你好請問1+1等於多少",
                    prompt_summary="你好請問1+1等於多少", img_url=None,
                    preferred_provider_id=None, preferred_model=None,
                    temperature=0.7, max_tokens=1000, is_interaction=True,
                )
            )
            call_a = captured[-1]
            check(
                call_a["tools"] is None
                and call_a["tool_executor"] is None
                and call_a["should_drop_tools_next_round"] is None
                and "permission_denied" not in call_a["system_instruction"]
                and ":pepe_ok:" in call_a["system_instruction"]
                and len(call_a["messages"]) == 9,
                "_run_ai_turn 純閒聊不掛載 tools/callback、使用精簡 has_tools=False 環境且保留歷史與表情短碼",
            )

            # Case B: 輕量工具（無引述）-> 裁剪為最後 5 則，並串接 should_drop_tools_next_round
            inter_b = make_fake_interaction(regular, guild, ch, bot)
            run_coro(
                cog._run_ai_turn(
                    target=inter_b, user=regular, guild=guild, channel=ch, channel_id=mem_ch_id,
                    base_instruction="你是助理",
                    context_messages=_make_hist(9, include_quote=False, current_prompt="說句幹話"),
                    user_name="RegBob", user_memory_text="說句幹話",
                    prompt_summary="說句幹話", img_url=None,
                    preferred_provider_id=None, preferred_model=None,
                    temperature=0.7, max_tokens=1000, is_interaction=True,
                )
            )
            call_b = captured[-1]
            cb_b = call_b["should_drop_tools_next_round"]
            check(
                len(call_b["messages"]) == 5
                and call_b["messages"][-1]["content"].endswith("說句幹話")
                and [t["function"]["name"] for t in call_b["tools"]] == ["get_external_info"]
                and callable(cb_b)
                and cb_b([{"name": "get_external_info", "arguments": {}, "result": '{"ok": true}'}]) is True,
                "_run_ai_turn 輕量工具（無引述）裁剪至 5 則並正確串接 should_drop_tools_next_round",
            )

            # Case C: 輕量工具（含 [引述 ...]）-> 裁剪為最後 6 則，同時保留 [引述 ...] 與當前提問
            inter_c = make_fake_interaction(regular, guild, ch, bot)
            run_coro(
                cog._run_ai_turn(
                    target=inter_c, user=regular, guild=guild, channel=ch, channel_id=mem_ch_id,
                    base_instruction="你是助理",
                    context_messages=_make_hist(8, include_quote=True, current_prompt="查看伺服器資訊"),
                    user_name="RegBob", user_memory_text="查看伺服器資訊",
                    prompt_summary="查看伺服器資訊", img_url=None,
                    preferred_provider_id=None, preferred_model=None,
                    temperature=0.7, max_tokens=1000, is_interaction=True,
                )
            )
            call_c = captured[-1]
            check(
                len(call_c["messages"]) == 6
                and call_c["messages"][-2]["content"].startswith("[引述 Alice 的訊息]:")
                and call_c["messages"][-1]["content"].endswith("查看伺服器資訊")
                and [t["function"]["name"] for t in call_c["tools"]] == ["get_server_info"],
                "_run_ai_turn 輕量工具含 [引述 ...] 時裁剪至 6 則，完整保留引述與當前提問",
            )

            # Case D: 上下文依賴工具請求 -> 不裁剪歷史；複合先查後改 -> 第 1 輪 callback 回傳 False
            inter_d = make_fake_interaction(mod, guild, ch, bot)
            run_coro(
                cog._run_ai_turn(
                    target=inter_d, user=mod, guild=guild, channel=ch, channel_id=mem_ch_id,
                    base_instruction="你是助理",
                    context_messages=_make_hist(9, include_quote=False, current_prompt="整理剛剛的對話並查警告超過3次就禁言"),
                    user_name="ModAlice", user_memory_text="整理剛剛的對話並查警告超過3次就禁言",
                    prompt_summary="整理剛剛的對話並查警告超過3次就禁言", img_url=None,
                    preferred_provider_id=None, preferred_model=None,
                    temperature=0.7, max_tokens=1000, is_interaction=True,
                )
            )
            call_d = captured[-1]
            cb_d = call_d["should_drop_tools_next_round"]
            check(
                len(call_d["messages"]) == 10
                and callable(cb_d)
                and cb_d([{"name": "get_server_info", "arguments": {"section": "warnings"}, "result": '{"ok": true}'}]) is False
                and cb_d([{"name": "run_moderation_command", "arguments": {"action": "timeout"}, "result": '{"ok": true}'}]) is True,
                "_run_ai_turn 上下文依賴請求不裁剪歷史，且複合先查後改正確於讀取輪保留 tools、寫入輪後卸載",
            )
    finally:
        memory_manager.clear_channel(mem_ch_id)


# ==============================================================================
# 測試群組 8：Lavalink 節點狀態防禦（dict/list/異常格式）、脫敏與意圖路由
# ==============================================================================


def test_lavalink_node_status_and_intent_routing():
    print("\n--- [8] Lavalink 節點狀態防禦、脫敏、真實 _get_node_states 與意圖路由 ---")
    temp_dir = tempfile.mkdtemp(prefix="ai_tools_lavalink_test_")
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized

    try:
        db.DB_FILE = os.path.join(temp_dir, "test_lavalink_status.db")
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        bot = make_fake_bot(owner_id=1)
        guild = make_fake_guild(guild_id=8008, owner_id=1)
        role_low = FakeRole(10, "Member", 5, guild)
        guild._roles[10] = role_low
        regular = make_fake_member(7, "StatusChecker", guild, role_low, perms=make_perms(view_channel=True))
        ch = make_fake_channel(801, "general", guild)
        ctx = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch)

        # 8.1 結合真實 utils.nodes.extract_node_state 產出 dict[str, dict]
        fake_online_node = SimpleNamespace(
            identifier="node1",
            uri="https://admin:SUPER_SECRET_URI_PASS@lava1.example.com:443",
            status=SimpleNamespace(name="CONNECTED"),
            players={1001: object(), 1002: object()},
            session_id="SENSITIVE_SESSION_ID_987654",
        )
        state_n1 = extract_node_state(
            "node1",
            fake_online_node,
            cached_stats={
                "players": 5,
                "lavalink_load": 0.12,
                "system_load": 0.25,
                "cpu_cores": 4,
                "memory_used": 100_000_000,
                "memory_allocated": 200_000_000,
                "memory_reservable": 400_000_000,
            },
            latency_ms=42.5,
            configured_uri="https://admin:SUPER_SECRET_URI_PASS@lava1.example.com:443",
        )
        state_n2 = extract_node_state(
            "node2",
            None,
            configured_uri="https://lava2.example.com:443",
        )
        music_dict_stub = SimpleNamespace(
            _get_node_states=lambda: {"node1": state_n1, "node2": state_n2},
            _manually_killed_nodes={"node2"},
            _node_last_errors={
                "node2": "HTTP 401 failed password=LAVA_SECRET_PW99 Authorization=API_SECRET_KEY Bearer JWT_SECRET_TOKEN_XYZ"
            },
        )
        bot._cogs["Music"] = music_dict_stub

        raw_dict_res = run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True}))
        dict_res = json.loads(raw_dict_res)
        nodes_by_id = {n["identifier"]: n for n in dict_res.get("lavalink_nodes", [])}
        n1 = nodes_by_id.get("node1", {})
        n2 = nodes_by_id.get("node2", {})

        check(
            dict_res["ok"] is True
            and dict_res.get("lavalink_connected_count") == 1
            and dict_res.get("lavalink_total_count") == 2
            and len(dict_res.get("lavalink_nodes", [])) == 2,
            "get_bot_status(include_lavalink=True) 正確解析 dict[str, dict] 與在線／總節點數",
        )
        check(
            n1.get("status") == "CONNECTED"
            and n1.get("connected") is True
            and n1.get("players") == 5
            and n1.get("local_players") == 2
            and n1.get("total_players") == 5
            and n1.get("latency_ms") == 42.5
            and n1.get("lavalink_load") == 0.12
            and n1.get("system_load") == 0.25
            and n1.get("cpu_cores") == 4
            and n1.get("memory_used") == 100_000_000
            and n1.get("memory_allocated") == 200_000_000
            and n1.get("memory_reservable") == 400_000_000
            and abs((n1.get("memory_ratio") or 0) - 0.25) < 1e-6,
            "extract_node_state 所有效能／玩家／記憶體／延遲欄位精準映射無遺漏",
        )
        check(
            n2.get("status") == "DISCONNECTED"
            and n2.get("connected") is False
            and n2.get("manually_killed") is True
            and "[REDACTED]" in (n2.get("last_error") or "")
            and "LAVA_SECRET_PW99" not in raw_dict_res
            and "API_SECRET_KEY" not in raw_dict_res
            and "JWT_SECRET_TOKEN_XYZ" not in raw_dict_res,
            "離線節點附帶 manually_killed 與已脫敏之 last_error，不外洩密碼／金鑰／Bearer",
        )
        check(
            "session_id" not in n1
            and "uri" not in n1
            and "password" not in n1
            and "SENSITIVE_SESSION_ID_987654" not in raw_dict_res
            and "SUPER_SECRET_URI_PASS" not in raw_dict_res,
            "Lavalink 節點回傳嚴格省略 session_id、uri 與憑證資訊",
        )

        # 8.2 透過真實 Music._get_node_states() 實例驗證零 AttributeError
        real_music = music_mod.Music.__new__(music_mod.Music)
        real_music._configured_nodes = {
            "node1": LavalinkNodeConfig(
                identifier="node1",
                uri="https://lava1.example.com:443",
                password="REAL_CFG_PASSWORD_888",
                slot="node1",
            ),
            "node2": LavalinkNodeConfig(
                identifier="node2",
                uri="https://lava2.example.com:443",
                password="REAL_CFG_PASSWORD_999",
                slot="node2",
            ),
        }
        real_music._node_stats_cache = {"node1": {"players": 3, "lavalink_load": 0.08, "system_load": 0.15, "cpu_cores": 2}}
        real_music._node_latencies = {"node1": 31.2}
        real_music._manually_killed_nodes = set()
        real_music._node_last_errors = {"node2": "timeout secret=REAL_NODE2_SECRET"}
        real_music._get_pool_nodes = lambda: {"node1": fake_online_node}
        bot._cogs["Music"] = real_music

        raw_real_res = run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True}))
        real_res = json.loads(raw_real_res)
        check(
            real_res["ok"] is True
            and real_res.get("lavalink_connected_count") == 1
            and real_res.get("lavalink_total_count") == 2
            and "REAL_CFG_PASSWORD_888" not in raw_real_res
            and "REAL_NODE2_SECRET" not in raw_real_res
            and "SENSITIVE_SESSION_ID_987654" not in raw_real_res,
            "真實 Music._get_node_states() 整合查詢無 AttributeError 且無憑證／session_id 外洩",
        )

        # 8.3 list[dict] 相容（含 ping_ms / playing / Enum status / connected 布林推導）
        bot._cogs["Music"] = SimpleNamespace(
            _get_node_states=lambda: [
                {
                    "identifier": "list-n1",
                    "status": SimpleNamespace(name="CONNECTED"),
                    "players": 2,
                    "playing": 1,
                    "ping_ms": 27.5,
                },
                {
                    "identifier": "list-n2",
                    "connected": False,
                    "players": 0,
                },
            ]
        )
        list_res = json.loads(run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True})))
        list_nodes = {n["identifier"]: n for n in list_res.get("lavalink_nodes", [])}
        check(
            list_res["ok"] is True
            and list_res.get("lavalink_connected_count") == 1
            and list_res.get("lavalink_total_count") == 2
            and list_nodes["list-n1"]["latency_ms"] == 27.5
            and list_nodes["list-n1"]["playing_players"] == 1
            and list_nodes["list-n2"]["status"] == "DISCONNECTED"
            and list_nodes["list-n2"]["connected"] is False,
            "相容 list[dict] 節點狀態（含 ping_ms、playing、Enum status 與 connected 推導）",
        )

        # 8.4 空值、字串、非疊代與夾雜異常項目的防禦（絕不觸發 'str' object has no attribute 'get'）
        malformed_cases = [
            ("空 dict", {}, 0, 0),
            ("空 list", [], 0, 0),
            ("None", None, 0, 0),
            ("純字串", "node1", 0, 0),
            ("整數", 12345, 0, 0),
            ("字串清單", ["node1", "node2"], 0, 0),
            (
                "混合畸形 dict",
                {
                    "bad_str": "corrupted",
                    "bad_none": None,
                    "bad_list": ["x"],
                    "fallback_ok": {"status": "CONNECTED", "players": 0},
                },
                1,
                1,
            ),
            (
                "混合畸形 list",
                ["bad", None, 42, {"identifier": "ok_item", "connected": True, "players": 1}],
                1,
                1,
            ),
        ]
        all_malformed_ok = True
        for label, bad_payload, exp_conn, exp_total in malformed_cases:
            bot._cogs["Music"] = SimpleNamespace(_get_node_states=lambda p=bad_payload: p)
            r = json.loads(run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True})))
            if not (
                r.get("ok") is True
                and r.get("lavalink_connected_count") == exp_conn
                and r.get("lavalink_total_count") == exp_total
                and "lavalink_nodes_error" not in r
            ):
                all_malformed_ok = False
                print(f"  [!] 畸形測試失敗 ({label}): {r}")
        check(all_malformed_ok, "空值／純字串／整數／混合畸形節點資料皆安全容錯，無 AttributeError")

        # 驗證 fallback_identifier 填入
        bot._cogs["Music"] = SimpleNamespace(
            _get_node_states=lambda: {"fallback_node_id": {"status": "CONNECTED", "players": 0}}
        )
        fb_res = json.loads(run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True})))
        check(
            fb_res["lavalink_nodes"][0]["identifier"] == "fallback_node_id",
            "節點狀態缺少 identifier 時自動以 dict key 作為 fallback_identifier",
        )

        # 未載入 Music Cog 時安全回傳空清單
        bot._cogs.pop("Music", None)
        no_cog_res = json.loads(run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True})))
        check(
            no_cog_res["ok"] is True
            and no_cog_res.get("lavalink_nodes") == []
            and no_cog_res.get("lavalink_total_count") == 0,
            "未載入 Music Cog 時回傳空 lavalink_nodes 與 0/0 計數",
        )

        # _get_node_states() 拋出含機密例外時自動脫敏
        def _boom_nodes():
            raise RuntimeError("Lavalink error password=CRASH_SECRET_PW Bearer CRASH_TOKEN_888")

        bot._cogs["Music"] = SimpleNamespace(_get_node_states=_boom_nodes)
        raw_err_res = run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_lavalink": True}))
        err_res = json.loads(raw_err_res)
        check(
            err_res["ok"] is True
            and "[REDACTED]" in (err_res.get("lavalink_nodes_error") or "")
            and "CRASH_SECRET_PW" not in raw_err_res
            and "CRASH_TOKEN_888" not in raw_err_res,
            "_get_node_states() 例外正確寫入 lavalink_nodes_error 並徹底脫敏",
        )

        # 8.5 router.get_providers_status() 異常回傳型別防禦
        import cogs.llm_router as llm_router_mod

        with patch.object(llm_router_mod.router, "get_providers_status", return_value="not-a-list"):
            prov_str_res = json.loads(run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_ai_providers": True})))
        with patch.object(
            llm_router_mod.router,
            "get_providers_status",
            return_value={"g": {"id": "gemini", "name": "Gemini", "status": "ok"}, "bad": "oops"},
        ):
            prov_dict_res = json.loads(run_coro(execute_ai_tool(ctx, "get_bot_status", {"include_ai_providers": True})))
        check(
            prov_str_res["ok"] is True
            and prov_str_res.get("ai_providers") == []
            and prov_dict_res["ok"] is True
            and len(prov_dict_res.get("ai_providers", [])) == 1
            and prov_dict_res["ai_providers"][0]["id"] == "gemini",
            "include_ai_providers 防禦 Mapping／字串／畸形項目不觸發 AttributeError",
        )

        # 8.6 意圖路由：lavalink / 節點 / 音樂節點 / node1 vs Node.js 與放音樂
        def _route(prompt: str) -> list[str]:
            return [s["function"]["name"] for s in get_ai_tool_schemas(ctx, prompt_text=prompt)]

        check(
            _route("查看 Lavalink 節點狀態") == ["get_bot_status"]
            and _route("音樂節點目前連線狀況") == ["get_bot_status"]
            and _route("音訊節點延遲") == ["get_bot_status"]
            and _route("幫我看 node1 跟 node2 的狀態") == ["get_bot_status"]
            and _route("check lavalink nodes") == ["get_bot_status"]
            and _route("check node status") == ["get_bot_status"],
            "意圖路由：lavalink／節點／音樂節點／音訊節點／node 精準路由至 get_bot_status（不誤掛音樂控制）",
        )
        check(
            _route("Node.js 要怎麼寫非同步程式？") == []
            and _route("請問 nodejs 跟 Python 差在哪") == []
            and _route("什麼是 Node.js") == [],
            "意圖路由：Node.js／nodejs 技術問答不誤觸發 get_bot_status",
        )
        check(
            _route("幫我放一首音樂") == ["run_music_command"],
            "意圖路由：『放一首音樂』仍正確路由至 run_music_command",
        )
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(temp_dir, ignore_errors=True)


# ==============================================================================
# 測試群組 9：台灣公車（TDX）查詢升級、方向推斷、快取脫敏與 AI 工具整合
# ==============================================================================


def test_taiwan_bus_query_and_ai_tool_wiring():
    print("\n--- [9] 台灣公車 TDX 查詢升級、方向解析、建議重試、快取脫敏與 /bus 相容性 ---")
    bus_mod.clear_bus_caches()

    # 9.1 文字正規化、縣市轉換、精準路線優先
    check(
        bus_mod.normalize_bus_text("興大附中（益民路）") == bus_mod.normalize_bus_text("興大附中(益民路)")
        and bus_mod.normalize_bus_text("台中車站（台灣大道）") == bus_mod.normalize_bus_text("臺中車站(臺灣大道)"),
        "normalize_bus_text 統一全半形括號與台／臺字元",
    )
    check(
        bus_mod._strip_bus_punctuation("興大附中（益民路）")
        == bus_mod._strip_bus_punctuation("興大附中(益民路)")
        == bus_mod._strip_bus_punctuation("興大附中 益民路")
        == "興大附中益民路",
        "_strip_bus_punctuation 去除括號與空白使不同標點寫法一致",
    )
    check(
        bus_mod.resolve_tdx_city("台中") == "Taichung"
        and bus_mod.resolve_tdx_city("臺中市") == "Taichung"
        and bus_mod.resolve_tdx_city("taichung") == "Taichung"
        and bus_mod.resolve_tdx_city("台北市") == "Taipei"
        and bus_mod.resolve_tdx_city("New Taipei") == "NewTaipei"
        and bus_mod.resolve_tdx_city("馬祖") == "LienchiangCounty"
        and bus_mod.resolve_tdx_city("不存在縣市") is None,
        "resolve_tdx_city 完整支援台／臺、大小寫英文、別名與無效城市回傳 None",
    )

    sample_route_entries = [
        {"RouteName": {"Zh_tw": "131"}, "SubRouteName": {"Zh_tw": "131"}},
        {"RouteName": {"Zh_tw": "131副"}, "SubRouteName": {"Zh_tw": "131副"}},
        {"RouteName": {"Zh_tw": "1310"}, "SubRouteName": {"Zh_tw": "1310"}},
    ]
    exact_131 = bus_mod.filter_exact_route_entries(sample_route_entries, "131")
    fallback_blue20 = bus_mod.filter_exact_route_entries(
        [{"RouteName": {"Zh_tw": "藍20區"}}, {"RouteName": {"Zh_tw": "藍20副"}}],
        "藍20",
    )
    check(
        len(exact_131) == 1
        and exact_131[0]["RouteName"]["Zh_tw"] == "131"
        and len(fallback_blue20) == 2,
        "filter_exact_route_entries 優先精準匹配 131（排除 131副／1310），無精準符合時安全退回全部",
    )

    # 共用台中 131 模擬 TDX 資料（涵蓋 131 / 131副 / 1310、半形括號站名、台／臺、StopStatus=None、Estimates）
    mock_routes_131 = [
        {
            "RouteName": {"Zh_tw": "131"},
            "DepartureStopNameZh": "北屯區行政大樓",
            "DestinationStopNameZh": "朝陽科技大學",
            "SubRoutes": [
                {"SubRouteName": {"Zh_tw": "131"}, "Direction": 0, "Headsign": "北屯區行政大樓－朝陽科技大學"},
                {"SubRouteName": {"Zh_tw": "131"}, "Direction": 1, "Headsign": "朝陽科技大學－北屯區行政大樓"},
            ],
        },
        {
            "RouteName": {"Zh_tw": "131副"},
            "DepartureStopNameZh": "霧峰農工",
            "DestinationStopNameZh": "北屯區行政大樓",
            "SubRoutes": [
                {"SubRouteName": {"Zh_tw": "131副"}, "Direction": 0, "Headsign": "霧峰農工－北屯區行政大樓"},
            ],
        },
        {
            "RouteName": {"Zh_tw": "1310"},
            "DepartureStopNameZh": "清水",
            "DestinationStopNameZh": "沙鹿",
        },
    ]
    mock_stops_131 = [
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "Direction": 0,
            "Stops": [
                {"StopUID": "TXG-0-1", "StopName": {"Zh_tw": "北屯區行政大樓"}, "StopSequence": 1},
                {"StopUID": "TXG-0-10", "StopName": {"Zh_tw": "臺中車站(臺灣大道)"}, "StopSequence": 10},
                {"StopUID": "TXG-0-20", "StopName": {"Zh_tw": "興大附中(益民路)"}, "StopSequence": 20},
                {"StopUID": "TXG-0-25", "StopName": {"Zh_tw": "大里高中"}, "StopSequence": 25},
                {"StopUID": "TXG-0-30", "StopName": {"Zh_tw": "朝陽科技大學"}, "StopSequence": 30},
            ],
        },
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "Direction": 1,
            "Stops": [
                {"StopUID": "TXG-1-1", "StopName": {"Zh_tw": "朝陽科技大學"}, "StopSequence": 1},
                {"StopUID": "TXG-1-10", "StopName": {"Zh_tw": "興大附中(益民路)"}, "StopSequence": 10},
                {"StopUID": "TXG-1-15", "StopName": {"Zh_tw": "中興大學(國光路)"}, "StopSequence": 15},
                {"StopUID": "TXG-1-20", "StopName": {"Zh_tw": "臺中車站(臺灣大道)"}, "StopSequence": 20},
                {"StopUID": "TXG-1-25", "StopName": {"Zh_tw": "僅返程單邊站"}, "StopSequence": 25},
                {"StopUID": "TXG-1-30", "StopName": {"Zh_tw": "北屯區行政大樓"}, "StopSequence": 30},
                {"StopUID": "TXG-1-28", "StopName": {"Zh_tw": "無即時回報站"}, "StopSequence": 28},
            ],
        },
        {
            "RouteName": {"Zh_tw": "131副"},
            "SubRouteName": {"Zh_tw": "131副"},
            "Direction": 0,
            "Stops": [
                {"StopUID": "TXG-SUB-1", "StopName": {"Zh_tw": "興大附中(益民路)"}, "StopSequence": 1},
            ],
        },
    ]
    mock_eta_131 = [
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "StopUID": "TXG-0-20",
            "StopName": {"Zh_tw": "興大附中(益民路)"},
            "Direction": 0,
            "StopStatus": 0,
            "EstimateTime": 420,
            "PlateNumb": "EAA-007",
        },
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "StopUID": "TXG-1-10",
            "StopName": {"Zh_tw": "興大附中(益民路)"},
            "Direction": 1,
            "StopStatus": 0,
            "EstimateTime": 180,
            "PlateNumb": "EAA-131",
            # 故意省略 StopSequence，驗證自動由 StopOfRoute 反查補齊為 10
        },
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "StopUID": "TXG-1-20",
            "StopName": {"Zh_tw": "臺中車站(臺灣大道)"},
            "Direction": 1,
            "StopStatus": None,
            "EstimateTime": 240,
            "PlateNumb": "EAA-240",
        },
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "StopUID": "TXG-1-15",
            "StopName": {"Zh_tw": "中興大學(國光路)"},
            "Direction": 1,
            "StopStatus": 0,
            "EstimateTime": None,
            "PlateNumb": "-1",
            "Estimates": [
                {"EstimateTime": 600, "PlateNumb": "KKA-600"},
                {"EstimateTime": 120, "PlateNumb": "KKA-120"},
            ],
        },
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "StopUID": "TXG-0-25",
            "StopName": {"Zh_tw": "大里高中"},
            "Direction": 0,
            "StopStatus": 1,
            "EstimateTime": None,
            "PlateNumb": "",
        },
        {
            "RouteName": {"Zh_tw": "131"},
            "SubRouteName": {"Zh_tw": "131"},
            "StopUID": "TXG-1-25",
            "StopName": {"Zh_tw": "僅返程單邊站"},
            "Direction": 1,
            "StopStatus": 0,
            "EstimateTime": 45,
            "PlateNumb": "EAA-045",
        },
        {
            "RouteName": {"Zh_tw": "131副"},
            "SubRouteName": {"Zh_tw": "131副"},
            "StopUID": "TXG-SUB-1",
            "StopName": {"Zh_tw": "興大附中(益民路)"},
            "Direction": 1,
            "StopStatus": 0,
            "EstimateTime": 900,
            "PlateNumb": "SUB-999",
        },
        {
            "RouteName": {"Zh_tw": "1310"},
            "SubRouteName": {"Zh_tw": "1310"},
            "StopUID": "TXG-1310-1",
            "StopName": {"Zh_tw": "興大附中(益民路)"},
            "Direction": 1,
            "StopStatus": 0,
            "EstimateTime": 60,
            "PlateNumb": "BUS-1310",
        },
    ]

    bot = make_fake_bot(owner_id=1)
    guild = make_fake_guild(guild_id=9009, owner_id=1)
    role_low = FakeRole(10, "Member", 5, guild)
    guild._roles[10] = role_low
    regular = make_fake_member(7, "BusRider", guild, role_low, perms=make_perms(view_channel=True))
    ch = make_fake_channel(901, "general", guild)
    ctx = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch)

    try:
        fetch_eta_mock = AsyncMock(return_value=(200, mock_eta_131))
        fetch_routes_mock = AsyncMock(return_value=(200, mock_routes_131))
        fetch_stops_mock = AsyncMock(return_value=(200, mock_stops_131))

        with (
            patch.object(bus_mod, "fetch_bus_estimates", fetch_eta_mock),
            patch.object(bus_mod, "fetch_bus_routes", fetch_routes_mock),
            patch.object(bus_mod, "fetch_bus_stops", fetch_stops_mock),
        ):
            # 9.2 真實場景端對端：台中 131 + 往北屯行政大樓方向 + 興大附中（益民路）
            e2e_res = json.loads(
                run_coro(
                    execute_ai_tool(
                        ctx,
                        "get_external_info",
                        {
                            "service": "bus_eta",
                            "city": "台中",
                            "route": "131",
                            "stop_name": "興大附中（益民路）",
                            "direction": "往北屯行政大樓方向",
                        },
                    )
                )
            )
            check(
                e2e_res["ok"] is True
                and e2e_res["city_code"] == "Taichung"
                and e2e_res["matched_routes"] == ["131"]
                and e2e_res["applied_direction"] == 1
                and e2e_res["direction_note"] is None
                and e2e_res["count"] == 1
                and e2e_res["arrivals"][0]["stop_name"] == "興大附中(益民路)"
                and e2e_res["arrivals"][0]["stop_sequence"] == 10
                and e2e_res["arrivals"][0]["estimate_minutes"] == 3
                and e2e_res["arrivals"][0]["plate"] == "EAA-131"
                and e2e_res["arrivals"][0]["destination"] == "北屯區行政大樓",
                "E2E 台中 131 往北屯行政大樓方向 興大附中（益民路）精準命中且排除 131副／1310 並補齊站序",
            )

            # 9.3 元資料 10 分鐘 TTL 快取驗證（第二次查詢不重複打 Route / StopOfRoute）
            _res_cached = run_coro(
                bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中（益民路）", direction="去程")
            )
            check(
                fetch_routes_mock.call_count == 1
                and fetch_stops_mock.call_count == 1
                and _res_cached["applied_direction"] == 0
                and _res_cached["count"] == 1
                and _res_cached["arrivals"][0]["plate"] == "EAA-007",
                "Route／StopOfRoute 命中記憶體 TTL 快取未重複請求，且『去程』正確解析為 Direction=0",
            )

            # 9.4 方向解析完整矩陣：0 / 1 / 返程 / 簡稱（含朝陽、朝前綴保護） / 中途站 StopSequence 推斷 / 無法辨識非空退回
            r_dir_int0 = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中(益民路)", direction=0))
            r_dir_str1 = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中(益民路)", direction="返程"))
            r_dir_abbr0 = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中(益民路)", direction="往朝陽科大"))
            r_dir_bare0 = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中(益民路)", direction="朝陽科大"))
            r_dir_weak1 = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中(益民路)", direction="朝北屯行政大樓"))
            r_dir_inter = run_coro(
                bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中（益民路）", direction="往台中車站方向")
            )
            r_dir_unknown = run_coro(
                bus_mod.query_bus_arrivals("Taichung", "131", stop_name="興大附中（益民路）", direction="往神秘太空站方向")
            )
            check(
                r_dir_int0["applied_direction"] == 0
                and r_dir_str1["applied_direction"] == 1
                and r_dir_abbr0["applied_direction"] == 0
                and r_dir_bare0["applied_direction"] == 0
                and r_dir_weak1["applied_direction"] == 1,
                "方向解析支援整數 0、中文『返程』、目的地簡稱『往朝陽科大／朝陽科大』與『朝北屯行政大樓』",
            )
            check(
                r_dir_inter["applied_direction"] == 1
                and r_dir_inter["direction_note"] is None
                and r_dir_inter["count"] == 1,
                "中途站 StopSequence 推斷：『興大附中』往『台中車站』唯一推斷為返程 (Direction=1)",
            )
            check(
                r_dir_unknown["applied_direction"] is None
                and bool(r_dir_unknown["direction_note"])
                and r_dir_unknown["count"] == 2,
                "無法辨識方向時不回傳空結果，回傳全部方向並附上 direction_note",
            )

            # 9.5 StopStatus in (0, None)、巢狀 Estimates、台／臺站名匹配與即到車優先排序
            r_all_131 = run_coro(bus_mod.query_bus_arrivals("Taichung", "131"))
            r_tw_station = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="台中車站（台灣大道）"))
            r_nested_est = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="中興大學 國光路"))
            check(
                r_tw_station["count"] == 1
                and r_tw_station["arrivals"][0]["status_code"] is None
                and r_tw_station["arrivals"][0]["status_text"] == "約 4 分鐘"
                and r_tw_station["arrivals"][0]["estimate_seconds"] == 240,
                "StopStatus=None 搭配 EstimateTime 正確格式化，且『台中車站（台灣大道）』匹配『臺中車站(臺灣大道)』",
            )
            check(
                r_nested_est["count"] == 1
                and r_nested_est["arrivals"][0]["estimate_seconds"] == 120
                and r_nested_est["arrivals"][0]["status_text"] == "約 2 分鐘"
                and r_nested_est["arrivals"][0]["plate"] == "KKA-120",
                "頂層 EstimateTime 缺失時自動從巢狀 Estimates 選取最近班次與車牌，且支援空白分詞比對",
            )
            est_secs = [a["estimate_seconds"] for a in r_all_131["arrivals"]]
            check(
                r_all_131["arrivals"][0]["status_text"] == "進站中"
                and r_all_131["arrivals"][0]["estimate_seconds"] == 45
                and r_all_131["arrivals"][-1]["estimate_seconds"] is None
                and r_all_131["arrivals"][-1]["status_text"] == "尚未發車"
                and est_secs[:4] == sorted(s for s in est_secs if s is not None)[:4],
                "到站結果依即將進站／最近到站秒數優先排序，無預估時間班次排於後端",
            )

            # 9.6 0-match suggestions、StopOfRoute 存在檢查、相反方向提示與 is_terminal_tool_round
            typo_raw = run_coro(
                execute_ai_tool(
                    ctx,
                    "get_external_info",
                    {"service": "bus_eta", "city": "台中", "route": "131", "stop_name": "興大附中(益明路)"},
                )
            )
            typo_res = json.loads(typo_raw)
            check(
                typo_res["ok"] is True
                and typo_res["count"] == 0
                and "興大附中(益民路)" in typo_res.get("suggestions", [])
                and len(typo_res.get("suggestions", [])) <= 8
                and "suggestions" in (typo_res.get("note") or ""),
                "站牌微誤（益明路→益民路）回傳 count=0、最多 8 筆候選 suggestions 與可操作 note",
            )

            s_ext = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "get_external_info")
            ok_raw = json.dumps(e2e_res, ensure_ascii=False)
            zero_no_sug_raw = json.dumps({"ok": True, "count": 0, "arrivals": []}, ensure_ascii=False)
            bool_count_raw = json.dumps({"ok": True, "count": False, "suggestions": ["興大附中(益民路)"]}, ensure_ascii=False)
            check(
                is_terminal_tool_round([{"name": "get_external_info", "arguments": {}, "result": typo_raw}], [s_ext]) is False
                and is_terminal_tool_round([{"name": "get_external_info", "arguments": {}, "result": ok_raw}], [s_ext]) is True
                and is_terminal_tool_round([{"name": "get_external_info", "arguments": {}, "result": zero_no_sug_raw}], [s_ext]) is True
                and is_terminal_tool_round([{"name": "get_external_info", "arguments": {}, "result": bool_count_raw}], [s_ext]) is True,
                "is_terminal_tool_round：count==0 且有 suggestions 保留工具供重試，count>0／無建議／bool False 正常卸載",
            )

            # 站牌在 StopOfRoute 但無即時 ETA；以及僅設於相反方向
            no_eta_stop = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="無即時回報站", direction=1))
            opp_dir_stop = run_coro(bus_mod.query_bus_arrivals("Taichung", "131", stop_name="僅返程單邊站", direction=0))
            check(
                no_eta_stop["count"] == 0
                and "無即時回報站" in no_eta_stop["suggestions"]
                and "沒有即時預估" in (no_eta_stop["direction_note"] or "")
                and opp_dir_stop["count"] == 0
                and "僅返程單邊站" in opp_dir_stop["suggestions"]
                and "相反方向" in (opp_dir_stop["direction_note"] or ""),
                "0 筆 ETA 時正確區分『路線有站但暫無即時回報』與『站牌僅設於相反方向』",
            )

            # 9.7 bus_stops 工具查詢（含方向篩選）
            stops_res = json.loads(
                run_coro(
                    execute_ai_tool(
                        ctx,
                        "get_external_info",
                        {"service": "bus_stops", "city": "台中", "route": "131", "direction": "往北屯行政大樓方向"},
                    )
                )
            )
            check(
                stops_res["ok"] is True
                and stops_res["matched_routes"] == ["131"]
                and stops_res["count"] == 7
                and all(s["direction"] == 1 for s in stops_res["stops"])
                and any(s["name"] == "興大附中(益民路)" for s in stops_res["stops"]),
                "get_external_info(service='bus_stops') 支援精準路線與目的地方向篩選",
            )

        # 9.8 Route API 404 時自動退回 StopOfRoute 末站推斷方向 + clear_bus_caches() 生效
        bus_mod.clear_bus_caches()
        fetch_routes_404 = AsyncMock(return_value=(404, "Not Found"))
        fetch_stops_again = AsyncMock(return_value=(200, mock_stops_131))
        fetch_eta_again = AsyncMock(return_value=(200, mock_eta_131))
        with (
            patch.object(bus_mod, "fetch_bus_estimates", fetch_eta_again),
            patch.object(bus_mod, "fetch_bus_routes", fetch_routes_404),
            patch.object(bus_mod, "fetch_bus_stops", fetch_stops_again),
        ):
            r_fallback = run_coro(
                bus_mod.query_bus_arrivals(
                    "Taichung",
                    "131",
                    stop_name="興大附中（益民路）",
                    direction="往北屯行政大樓方向",
                )
            )
            check(
                fetch_routes_404.call_count == 1
                and fetch_stops_again.call_count == 1
                and r_fallback["ok"] is True
                and r_fallback["applied_direction"] == 1
                and r_fallback["count"] == 1,
                "clear_bus_caches() 清除快取，且 Route API 404 時退回 StopOfRoute 末站仍正確推斷方向",
            )

        # 9.9 TDX OAuth2 Token TTL 快取、動態環境變數讀取與機密脫敏
        bus_mod.clear_bus_caches()
        post_calls = {"count": 0}
        token_resp_mode = {"status": 200, "body": {"access_token": "tok_cached_1", "expires_in": 3600}, "text": ""}

        class _FakeTokenResp:
            @property
            def status(self):
                return token_resp_mode["status"]

            async def json(self):
                return token_resp_mode["body"]

            async def text(self):
                return token_resp_mode["text"]

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class _FakeTokenSession:
            def post(self, url, **kw):
                post_calls["count"] += 1
                return _FakeTokenResp()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        with (
            patch.dict(
                os.environ,
                {"TDX_CLIENT_ID": "dyn_tdx_client_id_123456", "TDX_CLIENT_SECRET": "SUPER_TDX_SECRET_VALUE_999"},
            ),
            patch.object(bus_mod, "TDX_CLIENT_ID", bus_mod._INITIAL_TDX_CLIENT_ID),
            patch.object(bus_mod, "TDX_CLIENT_SECRET", bus_mod._INITIAL_TDX_CLIENT_SECRET),
            patch.object(aiohttp, "ClientSession", return_value=_FakeTokenSession()),
        ):
            t1 = run_coro(bus_mod.fetch_tdx_token())
            t2 = run_coro(bus_mod.fetch_tdx_token())
            bus_mod.clear_bus_caches()
            t3 = run_coro(bus_mod.fetch_tdx_token())
            check(
                t1 == "tok_cached_1" and t2 == "tok_cached_1" and t3 == "tok_cached_1" and post_calls["count"] == 2,
                "fetch_tdx_token 動態讀取環境變數、TTL 內命中快取，clear_bus_caches() 後重新取得",
            )

            # 非 200 回應含憑證與 Bearer 時徹底脫敏
            bus_mod.clear_bus_caches()
            token_resp_mode["status"] = 401
            token_resp_mode["text"] = (
                "invalid client_secret=SUPER_TDX_SECRET_VALUE_999 "
                "id=dyn_tdx_client_id_123456 Bearer LEAKED_BEARER_XYZ"
            )
            token_err_msg = ""
            try:
                run_coro(bus_mod.fetch_tdx_token())
            except RuntimeError as exc:
                token_err_msg = str(exc)
            check(
                "[REDACTED]" in token_err_msg
                and "SUPER_TDX_SECRET_VALUE_999" not in token_err_msg
                and "dyn_tdx_client_id_123456" not in token_err_msg
                and "LEAKED_BEARER_XYZ" not in token_err_msg,
                "TDX Token 錯誤回應徹底脫敏 client_secret、長 client_id 與 Bearer Token",
            )

        # query_bus_arrivals 非 200 / 例外脫敏
        bus_mod.clear_bus_caches()
        with (
            patch.dict(os.environ, {"TDX_CLIENT_SECRET": "TDX_ERR_SECRET_777"}),
            patch.object(bus_mod, "TDX_CLIENT_SECRET", bus_mod._INITIAL_TDX_CLIENT_SECRET),
            patch.object(
                bus_mod,
                "fetch_bus_estimates",
                AsyncMock(return_value=(500, "err TDX_ERR_SECRET_777 Bearer SECRET_HDR_999")),
            ),
        ):
            err_eta = run_coro(bus_mod.query_bus_arrivals("Taichung", "131"))
            check(
                err_eta["ok"] is False
                and "TDX_ERR_SECRET_777" not in (err_eta["error"] or "")
                and "SECRET_HDR_999" not in (err_eta["error"] or "")
                and "[REDACTED]" in (err_eta["error"] or ""),
                "query_bus_arrivals 非 200 回應錯誤訊息自動脫敏",
            )

        # 9.10 get_external_info Schema 與公車意圖路由驗證
        ext_props = s_ext["function"]["parameters"]["properties"]
        check(
            "direction" in ext_props
            and "city" in ext_props
            and "route" in ext_props
            and "stop_name" in ext_props
            and {"bus_stops", "bus_eta"} <= set(ext_props["service"]["enum"]),
            "get_external_info Schema 包含 direction／city／route／stop_name 與 bus_stops／bus_eta",
        )

        def _bus_route(prompt: str) -> list[str]:
            return [s["function"]["name"] for s in get_ai_tool_schemas(ctx, prompt_text=prompt)]

        check(
            _bus_route("查詢台中131公車往北屯行政大樓方向，興大附中（益民路）的進站狀態") == ["get_external_info"]
            and _bus_route("307 到站時間") == ["get_external_info"]
            and _bus_route("公車進站") == ["get_external_info"]
            and _bus_route("查 131 站牌") == ["get_external_info"]
            and _bus_route("查 TDX 動態") == ["get_external_info"],
            "公車意圖路由：公車／進站／站牌／到站／TDX 全部精準路由至 get_external_info",
        )

        # 9.11 /bus Cog 與既有公開輔助函式向下相容性（含 StopSequence=None 排序防護）
        legacy_fmt = bus_mod.format_bus_arrival(
            {"StopName": {"Zh_tw": "興大附中(益民路)"}, "Direction": 1, "StopStatus": 0, "EstimateTime": 180, "PlateNumb": "EAA-131"}
        )
        labeled_fmt = bus_mod.format_bus_arrival(
            {"StopName": {"Zh_tw": "興大附中(益民路)"}, "Direction": 1, "StopStatus": None, "EstimateTime": 30, "PlateNumb": "EAA-131"},
            direction_label="返程（往北屯區行政大樓）",
        )
        check(
            "**興大附中(益民路)**（返程）" in legacy_fmt
            and "約 3 分鐘" in legacy_fmt
            and "**興大附中(益民路)**｜返程（往北屯區行政大樓）" in labeled_fmt
            and "進站中" in labeled_fmt,
            "format_bus_arrival 維持單參數向下相容並支援 direction_label 與 StopStatus=None",
        )

        parsed_null_seq = bus_mod.parse_bus_stops([
            {
                "Direction": 0,
                "RouteName": {"Zh_tw": "131"},
                "Stops": [
                    {"StopName": {"Zh_tw": "站A"}, "StopSequence": 2},
                    {"StopName": {"Zh_tw": "站B"}, "StopSequence": None},
                ],
            }
        ])
        check(
            len(parsed_null_seq) == 2,
            "parse_bus_stops 遇到 StopSequence=None 與整數混排時不拋出 TypeError",
        )

        bus_mod.clear_bus_caches()
        bus_cog = bus_mod.Bus(bot)
        start_inter = make_fake_interaction(regular, guild, ch, bot)
        modal_inter = make_fake_interaction(regular, guild, ch, bot)
        modal_inter.type = discord.InteractionType.modal_submit
        select_inter = make_fake_interaction(regular, guild, ch, bot)
        select_inter.type = discord.InteractionType.component
        result_inter = make_fake_interaction(regular, guild, ch, bot)
        one_way_inter = make_fake_interaction(regular, guild, ch, bot)
        missing_dir_inter = make_fake_interaction(regular, guild, ch, bot)
        err_inter = make_fake_interaction(regular, guild, ch, bot)
        err_inter.type = discord.InteractionType.modal_submit
        eta_with_null_seq = [
            {
                "RouteName": {"Zh_tw": "131"},
                "StopUID": "TXG-0-20",
                "StopName": {"Zh_tw": "興大附中(益民路)"},
                "Direction": 0,
                "StopStatus": 1,
                "StopSequence": 20,
            },
            {
                "RouteName": {"Zh_tw": "131"},
                "StopUID": "TXG-0-21",
                "StopName": {"Zh_tw": "興大附中(益民路)"},
                "Direction": 0,
                "StopStatus": 1,
                "StopSequence": None,
            },
            {
                "RouteName": {"Zh_tw": "131"},
                "StopUID": "TXG-1-10",
                "StopName": {"Zh_tw": "興大附中(益民路)"},
                "Direction": 1,
                "StopStatus": 0,
                "EstimateTime": 180,
                "PlateNumb": "EAA-131",
            },
            {
                "RouteName": {"Zh_tw": "131"},
                "StopUID": "TXG-1-20",
                "StopName": {"Zh_tw": "臺中車站(臺灣大道)"},
                "Direction": 1,
                "StopStatus": 0,
                "EstimateTime": 240,
                "PlateNumb": "EAA-240",
            },
            {
                "RouteName": {"Zh_tw": "131"},
                "StopUID": "TXG-1-25",
                "StopName": {"Zh_tw": "僅返程單邊站"},
                "Direction": 1,
                "StopStatus": 0,
                "EstimateTime": 45,
                "PlateNumb": "EAA-045",
            },
            {
                "RouteName": {"Zh_tw": "131副"},
                "StopUID": "TXG-SUB-1",
                "StopName": {"Zh_tw": "興大附中(益民路)"},
                "Direction": 1,
                "StopStatus": 0,
                "EstimateTime": 60,
                "PlateNumb": "SUB-999",
            },
        ]
        # 步驟 1：/bus 啟動即發送唯一一則 Components V2 ephemeral 訊息
        run_coro(bus_cog.bus.callback(bus_cog, start_inter))
        start_sent = start_inter._state_log["sent"][0] if start_inter._state_log["sent"] else {}
        start_view = start_sent.get("view")
        start_texts = (
            [it.content for it in start_view.walk_children() if isinstance(it, ui.TextDisplay)]
            if isinstance(start_view, ui.LayoutView)
            else []
        )
        check(
            len(start_inter._state_log["sent"]) == 1
            and len(start_inter._state_log["followups"]) == 0
            and start_sent.get("ephemeral") is True
            and start_sent.get("content") is None
            and isinstance(start_view, bus_mod.BusCityView)
            and isinstance(start_view, ui.LayoutView)
            and start_view.has_components_v2() is True
            and bool(start_view.to_components())
            and any("請選擇查詢縣市" in t for t in start_texts),
            "/bus 初始回應為 Components V2 BusCityView 且不額外夾帶 content",
        )

        with (
            patch.dict(os.environ, {"TDX_CLIENT_ID": "test_id", "TDX_CLIENT_SECRET": "test_sec"}),
            patch.object(bus_mod, "TDX_CLIENT_ID", bus_mod._INITIAL_TDX_CLIENT_ID),
            patch.object(bus_mod, "TDX_CLIENT_SECRET", bus_mod._INITIAL_TDX_CLIENT_SECRET),
            patch.object(bus_mod, "fetch_bus_stops", AsyncMock(return_value=(200, mock_stops_131))),
            patch.object(bus_mod, "fetch_bus_routes", AsyncMock(return_value=(200, mock_routes_131))),
            patch.object(bus_mod, "fetch_bus_estimates", AsyncMock(return_value=(200, eta_with_null_seq))),
        ):
            # 步驟 2：BusRouteModal.on_submit 使用 thinking=False defer 並就地編輯原訊息
            route_modal = bus_mod.BusRouteModal(bus_cog, "臺中市", "Taichung")
            route_modal.route._value = "131"
            run_coro(route_modal.on_submit(modal_inter))
            picker_edited = modal_inter._state_log["edited"][-1] if modal_inter._state_log["edited"] else {}
            picker_view = picker_edited.get("view")
            select_item = None
            if isinstance(picker_view, bus_mod.BusStopView):
                select_item = next(it for it in picker_view.walk_children() if isinstance(it, bus_mod.BusStopSelect))
                xingda_opt_idx = next(
                    idx for idx, st in enumerate(picker_view.stops) if st["name"] == "興大附中(益民路)"
                )
                # 步驟 3：BusStopSelect.callback 使用 thinking=False defer 並就地編輯為到站結果
                with patch.object(bus_mod.BusStopSelect, "values", [str(xingda_opt_idx)]):
                    run_coro(select_item.callback(select_inter))

            run_coro(bus_cog.send_bus_result(result_inter, "台中", "131", stop="興大附中（益民路）"))
            run_coro(bus_cog.send_bus_result(one_way_inter, "台中", "131", stop="僅返程單邊站"))
            run_coro(bus_cog.send_bus_result(missing_dir_inter, "台中", "131", stop="臺中車站(臺灣大道)"))

        picker_texts = (
            [it.content for it in picker_view.walk_children() if isinstance(it, ui.TextDisplay)]
            if isinstance(picker_view, ui.LayoutView)
            else []
        )
        picker_header = "\n".join(picker_texts)
        picker_names = [st["name"] for st in getattr(picker_view, "stops", [])]
        one_way_stop_entry = next(
            (st for st in getattr(picker_view, "stops", []) if st["name"] == "僅返程單邊站"),
            None,
        )
        select_opts = getattr(select_item, "options", []) if isinstance(picker_view, bus_mod.BusStopView) else []
        no_legacy_words_in_picker = all(
            w not in picker_header
            and all(
                w not in (opt.label or "").replace("僅返程單邊站", "")
                and w not in (opt.description or "").replace("僅返程單邊站", "")
                for opt in select_opts
            )
            for w in ("去程", "返程", "回程")
        )
        check(
            modal_inter.response.defer.call_count == 1
            and (modal_inter.response.defer.call_args.kwargs.get("thinking", False) is False)
            and modal_inter.edit_original_response.call_count == 1
            and len(modal_inter._state_log["followups"]) == 0
            and isinstance(picker_view, bus_mod.BusStopView)
            and isinstance(picker_view, ui.LayoutView)
            and picker_view.has_components_v2() is True
            and bool(picker_view.to_components())
            and "-# 🚌 臺中市 · 131" in picker_header
            and "## 請選擇站牌" in picker_header
            and "-# 往朝陽科技大學方向 · 往北屯區行政大樓方向" in picker_header
            and picker_names.count("興大附中(益民路)") == 1
            and one_way_stop_entry is not None
            and one_way_stop_entry.get("only_direction_heading") == "往北屯區行政大樓方向"
            and any(opt.description == "僅往北屯區行政大樓方向" for opt in select_opts)
            and no_legacy_words_in_picker,
            "/bus BusRouteModal 就地編輯原訊息為 Components V2 BusStopView（去重、往XXX方向、無 followup 洗版）",
        )

        # 步驟 2b：BusStopView 分頁切換維持就地編輯且正確切換頁數與按鈕禁用狀態
        many_stops = [
            {"name": f"測試站{i + 1}", "directions": [0, 1], "uids": [f"U{i}"], "only_direction_heading": ""}
            for i in range(30)
        ]
        paged_view = bus_mod.BusStopView(
            bus_cog, "臺中市", "Taichung", "131", many_stops, dir_headings=["往終點方向"]
        )
        page_inter = make_fake_interaction(regular, guild, ch, bot)
        run_coro(paged_view.go_next_page(page_inter))
        p2_btns = [it for it in paged_view.walk_children() if isinstance(it, ui.Button)]
        p2_ok = (
            paged_view.page == 1
            and page_inter.response.edit_message.call_count == 1
            and len(page_inter._state_log["followups"]) == 0
            and page_inter._state_log["edited"][-1].get("view") is paged_view
            and len(p2_btns) == 2
            and p2_btns[0].disabled is False
            and p2_btns[1].disabled is True
        )
        run_coro(paged_view.go_previous_page(page_inter))
        p1_btns = [it for it in paged_view.walk_children() if isinstance(it, ui.Button)]
        check(
            p2_ok
            and paged_view.page == 0
            and page_inter.response.edit_message.call_count == 2
            and len(page_inter._state_log["followups"]) == 0
            and p1_btns[0].disabled is True
            and p1_btns[1].disabled is False,
            "/bus BusStopView 分頁切換就地 edit_message 更新頁數與上/下一頁按鈕狀態",
        )

        def _extract_bus_result_info(payload: dict) -> dict:
            v = payload.get("view")
            e = payload.get("embed")
            if isinstance(v, ui.LayoutView):
                containers = [it for it in v.children if isinstance(it, ui.Container)]
                container = containers[0] if containers else None
                texts = [
                    it.content
                    for it in (container.children if container else [])
                    if isinstance(it, ui.TextDisplay)
                ]
                seps = [
                    it
                    for it in (container.children if container else [])
                    if isinstance(it, ui.Separator)
                ]
                return {
                    "is_v2": True,
                    "has_container": container is not None,
                    "sep_count": len(seps),
                    "texts": texts,
                    "full_text": "\n".join(texts),
                }
            if e is not None:
                desc = e.description or ""
                title = e.title or ""
                return {
                    "is_v2": False,
                    "has_container": False,
                    "sep_count": 0,
                    "texts": [title, desc],
                    "full_text": f"{title}\n{desc}",
                }
            return {"is_v2": False, "has_container": False, "sep_count": 0, "texts": [], "full_text": ""}

        select_info = _extract_bus_result_info(select_inter._state_log["edited"][-1] if select_inter._state_log["edited"] else {})
        select_text = select_info["full_text"]
        check(
            select_inter.response.defer.call_count == 1
            and (select_inter.response.defer.call_args.kwargs.get("thinking", False) is False)
            and select_inter.edit_original_response.call_count == 1
            and len(select_inter._state_log["followups"]) == 0
            and select_info["is_v2"]
            and select_info["has_container"]
            and select_info["sep_count"] >= 3
            and select_info["texts"][0].startswith("-# 🚌 臺中市 · 131\n## 興大附中(益民路)")
            and all("## 興大附中(益民路)" not in block and "興大附中(益民路)" not in block for block in select_info["texts"][1:])
            and "-# **往朝陽科技大學方向**" in select_text
            and "-# **往北屯區行政大樓方向**" in select_text
            and "### 🟡 約 3 分鐘　`EAA-131`" in select_text
            and "### ⚪ 尚未發車" in select_text
            and "車牌：未發車" not in select_text
            and "SUB-999" not in select_text
            and all(w not in select_text for w in ("去程", "返程", "回程")),
            "/bus BusStopSelect 就地編輯原訊息為 Components V2 階層排版（無 thinking/followup 洗版）",
        )

        result_info = _extract_bus_result_info(result_inter._state_log["edited"][-1] if result_inter._state_log["edited"] else {})
        result_text = result_info["full_text"]
        check(
            len(result_inter._state_log["followups"]) == 0
            and result_info["is_v2"]
            and "## 興大附中(益民路)" in result_info["texts"][0]
            and all("興大附中(益民路)" not in block for block in result_info["texts"][1:])
            and "### 🟡 約 3 分鐘　`EAA-131`" in result_text
            and "SUB-999" not in result_text
            and "-# **往朝陽科技大學方向**" in result_text
            and "-# **往北屯區行政大樓方向**" in result_text
            and all(w not in result_text for w in ("去程", "返程", "回程")),
            "/bus send_bus_result 就地更新、支援全形括號與 StopSequence=None 並排除 131副",
        )

        one_way_info = _extract_bus_result_info(one_way_inter._state_log["edited"][-1] if one_way_inter._state_log["edited"] else {})
        one_way_text = one_way_info["full_text"]
        check(
            len(one_way_inter._state_log["followups"]) == 0
            and one_way_info["is_v2"]
            and "-# **往北屯區行政大樓方向**" in one_way_text
            and "### 🟢 進站中　`EAA-045`" in one_way_text
            and "往朝陽科技大學方向" not in one_way_text,
            "/bus send_bus_result 單邊設站僅顯示實際存在方向與進站中綠點",
        )

        missing_dir_info = _extract_bus_result_info(missing_dir_inter._state_log["edited"][-1] if missing_dir_inter._state_log["edited"] else {})
        missing_dir_text = missing_dir_info["full_text"]
        check(
            len(missing_dir_inter._state_log["followups"]) == 0
            and missing_dir_info["is_v2"]
            and "-# **往朝陽科技大學方向**\n⚪ 暫無即時到站資料" in missing_dir_text
            and "-# **往北屯區行政大樓方向**" in missing_dir_text
            and "### 🟡 約 4 分鐘　`EAA-240`" in missing_dir_text,
            "/bus send_bus_result 雙向站牌僅單邊有 ETA 時於另一方向顯示「⚪ 暫無即時到站資料」",
        )

        # 查無資料時亦就地編輯原訊息為 Components V2 提示卡片，不發送新 followup
        bus_mod.clear_bus_caches()
        run_coro(err_inter.response.defer())
        with (
            patch.dict(os.environ, {"TDX_CLIENT_ID": "test_id", "TDX_CLIENT_SECRET": "test_sec"}),
            patch.object(bus_mod, "TDX_CLIENT_ID", bus_mod._INITIAL_TDX_CLIENT_ID),
            patch.object(bus_mod, "TDX_CLIENT_SECRET", bus_mod._INITIAL_TDX_CLIENT_SECRET),
            patch.object(bus_mod, "fetch_bus_stops", AsyncMock(return_value=(404, []))),
        ):
            run_coro(bus_cog.send_bus_stop_picker(err_inter, "臺中市", "Taichung", "99999"))
        err_info = _extract_bus_result_info(err_inter._state_log["edited"][-1] if err_inter._state_log["edited"] else {})
        check(
            err_inter.edit_original_response.call_count == 1
            and len(err_inter._state_log["followups"]) == 0
            and err_info["is_v2"]
            and "找不到「臺中市 99999」" in err_info["full_text"],
            "/bus 查無路線站牌時就地編輯原訊息為 Components V2 提示卡片（無 followup）",
        )
    finally:
        bus_mod.clear_bus_caches()


def test_free_web_search_service_and_ai_tool():
    print("\n--- [10] 免費多後端 Web Search 服務與 AI 工具整合 ---")
    import services.web_search as ws_mod

    # 10.1 純解析器與 URL 安全過濾（DDG HTML 去廣告/轉址、反爬蟲偵測、Google News RSS、Wikipedia、DDG Instant）
    sample_ddg_html = """
    <html><body>
      <div class="result result--ad">
        <a class="result__a" href="https://duckduckgo.com/y.js?ad_domain=spam.test">贊助廣告</a>
        <a class="result__snippet">這是廣告摘要</a>
      </div>
      <div class="result">
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F&amp;rut=xyz"><b>Python</b> 官方文件</a>
        <a class="result__snippet">歡迎來到 &amp; <b>Python</b> 文件首頁。</a>
      </div>
      <div class="result">
        <a class="result__a" href="javascript:alert(1)">危險連結</a>
        <a class="result__snippet">不應出現</a>
      </div>
      <div class="result">
        <a class="result__a" href="https://example.org/news">第二筆 <i>結果</i></a>
        <div class="result__snippet">第二筆摘要</div>
      </div>
    </body></html>
    """
    parsed_ddg = ws_mod._parse_ddg_html_results(sample_ddg_html, max_results=5)
    check(
        len(parsed_ddg) == 2
        and parsed_ddg[0]["url"] == "https://docs.python.org/3/"
        and parsed_ddg[0]["title"] == "Python 官方文件"
        and "歡迎來到 & Python 文件首頁。" in parsed_ddg[0]["snippet"]
        and parsed_ddg[1]["url"] == "https://example.org/news"
        and all("spam.test" not in r["url"] and "javascript:" not in r["url"] for r in parsed_ddg),
        "DDG HTML 解析正確還原 uddg 轉址、去標籤並過濾廣告與 javascript 危險連結",
    )

    check(
        ws_mod._is_ddg_blocked_html('<div class="anomaly-modal">Bots use DuckDuckGo</div>') is True
        and ws_mod._is_ddg_blocked_html(sample_ddg_html) is False,
        "DuckDuckGo 反爬蟲驗證挑戰頁偵測準確且不誤判正常搜尋結果",
    )

    sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>台積電最新季報出爐 - 中央社</title>
        <link>https://www.cna.com.tw/news/1</link>
        <pubDate>Fri, 20 Nov 2026 08:00:00 GMT</pubDate>
        <source url="https://www.cna.com.tw">中央社</source>
        <description>&lt;a href="https://www.cna.com.tw/news/1"&gt;營收創高&lt;/a&gt; 細節報導</description>
      </item>
      <item>
        <title>重複連結應去重</title>
        <link>https://www.cna.com.tw/news/1</link>
      </item>
    </channel></rss>
    """
    parsed_rss = ws_mod._parse_google_news_rss(sample_rss, max_results=5)
    xxe_rss = ws_mod._parse_google_news_rss('<!DOCTYPE foo [<!ENTITY xxe "bad">]><rss></rss>', max_results=5)
    check(
        len(parsed_rss) == 1
        and parsed_rss[0]["url"] == "https://www.cna.com.tw/news/1"
        and parsed_rss[0]["source"] == "中央社"
        and "營收創高 細節報導" in parsed_rss[0]["snippet"]
        and xxe_rss == [],
        "Google News RSS 正確萃取新聞與去重，並拒絕含 DOCTYPE/ENTITY 的 XML",
    )

    wiki_items = ws_mod._parse_wikipedia_search_payload(
        {"query": {"search": [{"title": "Python (程式語言)", "snippet": "<span class='searchmatch'>高階</span>直譯式語言"}]}},
        lang="zh",
        max_results=3,
    )
    ddg_ia_items = ws_mod._parse_ddg_instant_answer(
        {
            "Heading": "FastAPI",
            "AbstractText": "Modern, fast web framework for building APIs with Python.",
            "AbstractURL": "https://fastapi.tiangolo.com/",
            "AbstractSource": "Official",
            "RelatedTopics": [
                {"Topics": [{"FirstURL": "https://example.com/starlette", "Text": "Starlette - ASGI toolkit"}]}
            ],
        },
        max_results=5,
    )
    check(
        len(wiki_items) == 1
        and wiki_items[0]["url"].startswith("https://zh.wikipedia.org/wiki/")
        and wiki_items[0]["snippet"] == "高階直譯式語言"
        and len(ddg_ia_items) == 2
        and ddg_ia_items[0]["url"] == "https://fastapi.tiangolo.com/"
        and ddg_ia_items[1]["title"] == "Starlette",
        "Wikipedia JSON 與 DDG Instant Answer 巢狀主題解析正確",
    )

    # 10.2 ddgs 後端呼叫參數、多後端自動降級、可選環境變數優先權與 TTL 快取
    ws_mod.clear_web_search_cache()
    try:
        ddgs_calls = []

        class _FakeDDGS:
            def __init__(self, **kw):
                ddgs_calls.append(("init", kw))

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def text(self, query, **kw):
                ddgs_calls.append(("text", query, kw))
                return [{"title": "Python 新版", "href": "https://python.org/3.13", "body": "說明文字"}]

            def news(self, query, **kw):
                ddgs_calls.append(("news", query, kw))
                return [{"title": "OpenAI News", "url": "https://openai.com/news", "body": "Summary", "date": "2026-11-20", "source": "OpenAI"}]

        async def _fake_to_thread(fn, *a, **kw):
            return fn(*a, **kw)

        with (
            patch.object(ws_mod, "DDGS", _FakeDDGS),
            patch.object(ws_mod.asyncio, "to_thread", side_effect=_fake_to_thread),
        ):
            r_cjk = run_coro(ws_mod._search_via_ddgs("台灣 最新 科技", topic="general", time_range="week", max_results=3))
            r_news = run_coro(ws_mod._search_via_ddgs("OpenAI update", topic="news", time_range="day", max_results=2))
        check(
            len(r_cjk) == 1
            and ddgs_calls[1][2]["region"] == "tw-tzh"
            and ddgs_calls[1][2]["timelimit"] == "w"
            and ddgs_calls[1][2]["backend"] == "auto"
            and len(r_news) == 1
            and ddgs_calls[3][0] == "news"
            and ddgs_calls[3][2]["region"] == "wt-wt"
            and ddgs_calls[3][2]["timelimit"] == "d"
            and r_news[0].get("source") == "OpenAI",
            "_search_via_ddgs 依語系切換 tw-tzh/wt-wt 與 text/news 參數並正規化結果",
        )

        # Failover + TTL Cache 測試（general: ddgs -> ddg_html -> wikipedia）
        ws_mod.clear_web_search_cache()
        wiki_mock = AsyncMock(return_value=[{"title": "臺中捷運", "url": "https://zh.wikipedia.org/wiki/臺中捷運", "snippet": "百科簡介", "source": "Wikipedia (zh)"}])
        with (
            patch.dict(os.environ, {"SEARXNG_URL": "", "TAVILY_API_KEY": ""}),
            patch.object(ws_mod, "_search_via_ddgs", AsyncMock(side_effect=RuntimeError("ddgs limit"))),
            patch.object(ws_mod, "_search_via_ddg_html", AsyncMock(side_effect=RuntimeError("blocked"))),
            patch.object(ws_mod, "_search_via_wikipedia", wiki_mock),
        ):
            res_first = run_coro(ws_mod.web_search("臺中捷運", topic="general", max_results=4))
            res_cached = run_coro(ws_mod.web_search("臺中捷運", topic="general", max_results=4))
            ws_mod.clear_web_search_cache()
            res_after_clear = run_coro(ws_mod.web_search("臺中捷運", topic="general", max_results=4))
        check(
            res_first["ok"] is True
            and res_first["engine"] == "wikipedia"
            and res_first["cached"] is False
            and res_cached["cached"] is True
            and res_after_clear["cached"] is False
            and wiki_mock.call_count == 2,
            "多後端依序降級至 Wikipedia 並正確命中與清除 TTL 快取",
        )

        # News failover（ddgs -> google_news_rss）
        ws_mod.clear_web_search_cache()
        gnews_mock = AsyncMock(return_value=[{"title": "今日焦點", "url": "https://news.example.com/1", "snippet": "摘要", "source": "聯合報"}])
        with (
            patch.dict(os.environ, {"SEARXNG_URL": "", "TAVILY_API_KEY": ""}),
            patch.object(ws_mod, "_search_via_ddgs", AsyncMock(side_effect=RuntimeError("ddgs down"))),
            patch.object(ws_mod, "_search_via_google_news_rss", gnews_mock),
        ):
            res_news_fb = run_coro(ws_mod.web_search("台積電新聞", topic="news", time_range="day"))
        check(
            res_news_fb["ok"] is True and res_news_fb["engine"] == "google_news_rss" and res_news_fb["count"] == 1,
            "topic='news' 於 ddgs 失效時自動降級至 Google News RSS",
        )

        # 可選 SEARXNG_URL / TAVILY_API_KEY 優先順序 + 全失敗錯誤脫敏
        ws_mod.clear_web_search_cache()
        call_order = []

        async def _fail_searx(*a, **kw):
            call_order.append("searxng")
            raise RuntimeError("http://searx.local?api_key=SEARX_SECRET_111 down")

        async def _ok_tavily(*a, **kw):
            call_order.append("tavily")
            return [{"title": "Tavily Hit", "url": "https://example.org/tavily", "snippet": "ok"}]

        with (
            patch.dict(os.environ, {"SEARXNG_URL": "https://searx.local", "TAVILY_API_KEY": "tvly-secret-999"}),
            patch.object(ws_mod, "_search_via_searxng", side_effect=_fail_searx),
            patch.object(ws_mod, "_search_via_tavily", side_effect=_ok_tavily),
        ):
            res_opt = run_coro(ws_mod.web_search("SearXNG test"))
        check(
            res_opt["ok"] is True and res_opt["engine"] == "tavily" and call_order == ["searxng", "tavily"],
            "設定 SEARXNG_URL / TAVILY_API_KEY 時優先嘗試並依序降級",
        )

        ws_mod.clear_web_search_cache()
        with (
            patch.dict(os.environ, {"SEARXNG_URL": "", "TAVILY_API_KEY": ""}),
            patch.object(ws_mod, "_search_via_ddgs", AsyncMock(side_effect=RuntimeError("Bearer SECRET_TOK_XYZ"))),
            patch.object(ws_mod, "_search_via_ddg_html", AsyncMock(side_effect=RuntimeError("api_key=RAW_KEY_123"))),
            patch.object(ws_mod, "_search_via_wikipedia", AsyncMock(side_effect=RuntimeError("wiki down"))),
            patch.object(ws_mod, "_search_via_ddg_instant", AsyncMock(side_effect=RuntimeError("ia down"))),
        ):
            res_all_fail = run_coro(ws_mod.web_search("全失敗測試"))
        res_empty = run_coro(ws_mod.web_search("   "))
        check(
            res_all_fail["ok"] is False
            and "SECRET_TOK_XYZ" not in res_all_fail["error"]
            and "RAW_KEY_123" not in res_all_fail["error"]
            and "[REDACTED]" in res_all_fail["error"]
            and res_empty["ok"] is False,
            "全後端失敗時正確脫敏金鑰且空白關鍵字即時回傳錯誤",
        )

        # 10.3 AI 工具整合：權限／DM 可見性、execute_ai_tool、終結重試與兩層意圖路由
        bot = make_fake_bot()
        guild = make_fake_guild()
        role_low = FakeRole(2, "Member", 1, guild)
        regular = make_fake_member(7, "RegularUser", guild, role_low, perms=make_perms(view_channel=True))
        ch = make_fake_channel(100, "general", guild)
        dm_ch = SimpleNamespace(id=9999)
        ctx_guild = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch)
        ctx_dm = AIToolContext(bot=bot, user=regular, guild=None, channel=dm_ch)

        guild_names = {s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild)}
        dm_names = {s["function"]["name"] for s in get_ai_tool_schemas(ctx_dm)}
        check(
            "web_search" in guild_names and "web_search" in dm_names,
            "web_search 工具於伺服器與私訊 (DM) 皆向一般成員開放",
        )

        with patch.object(
            ws_mod,
            "web_search",
            AsyncMock(return_value={
                "ok": True,
                "query": "Python 3.13",
                "topic": "general",
                "engine": "ddgs",
                "cached": False,
                "count": 1,
                "results": [{"title": "Python 3.13", "url": "https://python.org", "snippet": "Release"}],
            }),
        ):
            exec_ok = json.loads(run_coro(execute_ai_tool(ctx_guild, "web_search", {"query": "Python 3.13"})))
        exec_bad = json.loads(run_coro(execute_ai_tool(ctx_guild, "web_search", {"query": "   "})))
        with patch.object(
            ws_mod,
            "web_search",
            AsyncMock(return_value={"ok": False, "error": "fail api_key=SHOULD_HIDE"}),
        ):
            exec_fail = json.loads(run_coro(execute_ai_tool(ctx_guild, "web_search", {"query": "x"})))
        check(
            exec_ok["ok"] is True
            and exec_ok["engine"] == "ddgs"
            and exec_ok["count"] == 1
            and exec_bad["ok"] is False
            and exec_bad["error"] == "invalid_parameter"
            and exec_fail["ok"] is False
            and exec_fail["error"] == "external_api_error"
            and "SHOULD_HIDE" not in exec_fail["message"],
            "execute_ai_tool('web_search') 成功回傳結果、擋下空查詢並脫敏失敗訊息",
        )

        s_ws = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "web_search")
        s_util = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "run_utility_command")
        check(
            is_terminal_tool_round([{"name": "web_search", "arguments": {}, "result": '{"ok": true, "count": 3}'}], [s_ws]) is True
            and is_terminal_tool_round([{"name": "web_search", "arguments": {}, "result": '{"ok": true, "count": 0}'}], [s_ws]) is False
            and is_terminal_tool_round([{"name": "web_search", "arguments": {}, "result": '{"ok": true, "count": 3}'}], [s_ws, s_util]) is False,
            "is_terminal_tool_round：web_search 單步有結果時卸載 tools、count=0 時保留重試、複合實用工具保留第 2 輪",
        )

        def _ws_route(prompt: str) -> list[str]:
            return [s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild, prompt_text=prompt)]

        check(
            _ws_route("幫我搜尋 Python 3.13 新功能") == ["web_search"]
            and _ws_route("今天台北新聞頭條") == ["web_search"]
            and _ws_route("幫我查一下 iPhone 17 什麼時候出") == ["web_search"]
            and _ws_route("2026年世界盃賽程") == ["web_search"]
            and _ws_route("search the web for latest Rust news") == ["web_search"]
            and set(_ws_route("幫我搜尋 Python 官網並縮網址")) == {"web_search", "run_utility_command"}
            and _ws_route("請用 Python 寫一個二分搜尋法") == []
            and _ws_route("深度優先搜尋演算法怎麼寫") == []
            and _ws_route("你好請問1+1等於多少") == []
            and _ws_route("Node.js 非同步怎麼寫") == []
            and _ws_route("查詢台中131公車") == ["get_external_info"]
            and _ws_route("查一下今天台北天氣") == ["get_external_info"]
            and _ws_route("查看 Lavalink 節點狀態") == ["get_bot_status"]
            and _ws_route("查餘額") == ["get_economy_info"],
            "web_search 兩層意圖路由精準觸發搜尋／複合操作，並嚴格不干擾演算法題、閒聊與既有專用工具",
        )
    finally:
        ws_mod.clear_web_search_cache()


# ==============================================================================
# 測試群組 11：棄用警告防護、記憶版本原子寫入、排隊槽位上限與 Router／快取穩定度回歸
# ==============================================================================


def test_ai_deprecation_guard_memory_epoch_and_router_stability():
    print("\n--- [11] 棄用警告防護、記憶版本隔離、排隊上限與 Router／Emoji 穩定度 ---")

    # 11.1 _is_ai_generated_message：零 DeprecationWarning 與全分支覆蓋
    bot = make_fake_bot(owner_id=1)
    ai_cog = AI.__new__(AI)
    ai_cog.bot = bot

    class _Discord27FakeMessage:
        """模擬 discord.py 2.7 Message：存取過時 .interaction property 會立即發出 DeprecationWarning。"""

        def __init__(
            self,
            *,
            msg_id: int,
            author,
            content: str = "",
            embeds=None,
            components=None,
            interaction_metadata=None,
        ):
            self.id = msg_id
            self.author = author
            self.content = content
            self.embeds = list(embeds or [])
            self.components = list(components or [])
            self.attachments = []
            self.flags = SimpleNamespace(forwarded=False)
            self.message_snapshots = []
            self.reference = None
            self.interaction_metadata = interaction_metadata
            self.deprecated_interaction_accessed = False

        @property
        def interaction(self):
            self.deprecated_interaction_accessed = True
            warnings.warn(
                "interaction is deprecated, use interaction_metadata instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            return None

    def _make_v2_container(text: str, *, with_action_row: bool = False):
        children = [SimpleNamespace(type=discord.ComponentType.text_display, content=text)]
        if with_action_row:
            children.append(SimpleNamespace(type=discord.ComponentType.action_row, children=[]))
        return SimpleNamespace(type=discord.ComponentType.container, children=children)

    ai_footer_sample = "-# Tokens: 521 (In 395 / Out 126) | gemini-3.5-flash-lite | 1.25s"
    ai_cog._record_ai_message(71001)

    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always", DeprecationWarning)

        # (a) /ai 重啟後歷史訊息（無 .name，僅憑 application_command + AI_FOOTER_PATTERN）
        msg_ai_slash_footer = _Discord27FakeMessage(
            msg_id=71010,
            author=bot.user,
            components=[_make_v2_container(f"你好！\n{ai_footer_sample}")],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.application_command,
                original_response_message_id=None,
            ),
        )
        # (b) /bus V2 Container 結果（同為 application_command、無按鈕，但無 AI footer）
        msg_bus_container = _Discord27FakeMessage(
            msg_id=71011,
            author=bot.user,
            components=[_make_v2_container("-# 🚌 臺中市 · 131\n## 興大附中(益民路)\n### 🟡 約 3 分鐘")],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.application_command,
                original_response_message_id=None,
            ),
        )
        # (c) component / modal_submit 互動回覆（即使內文碰巧出現 AI footer 也應排除）
        msg_component = _Discord27FakeMessage(
            msg_id=71012,
            author=bot.user,
            components=[_make_v2_container(ai_footer_sample)],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.component,
                original_response_message_id=None,
            ),
        )
        msg_modal = _Discord27FakeMessage(
            msg_id=71013,
            author=bot.user,
            components=[_make_v2_container(ai_footer_sample)],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.modal_submit,
                original_response_message_id=None,
            ),
        )
        # (d) 斜線指令後續分段訊息（經 original_response_message_id 命中 _ai_message_ids）
        msg_followup_chunk = _Discord27FakeMessage(
            msg_id=71014,
            author=bot.user,
            components=[_make_v2_container("第二段 AI 內容（尚未到最後一段無 footer）")],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.application_command,
                original_response_message_id=71001,
            ),
        )
        # (e) /ai 隨附的高風險確認卡片（帶 action_row 按鈕，即使原訊息 ID 在 _ai_message_ids 亦不應被誤判為 AI 對話）
        msg_confirm_card = _Discord27FakeMessage(
            msg_id=71015,
            author=bot.user,
            embeds=[discord.Embed(title="🔒 待確認操作：踢出成員", description="請點擊確認")],
            components=[SimpleNamespace(type=discord.ComponentType.action_row, children=[])],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.application_command,
                original_response_message_id=71001,
            ),
        )
        # (f) 一般 on_message 回覆（meta is None）：無互動控制之 Container 命中、含按鈕之 Container 排除
        msg_plain_v2 = _Discord27FakeMessage(
            msg_id=71016,
            author=bot.user,
            components=[_make_v2_container("歷史一般回覆第 1 段")],
            interaction_metadata=None,
        )
        msg_plain_v2_buttons = _Discord27FakeMessage(
            msg_id=71017,
            author=bot.user,
            components=[_make_v2_container("其他帶按鈕面板", with_action_row=True)],
            interaction_metadata=None,
        )
        # (g) Embed 降級含 AI footer 與 @機器人 引導問候
        msg_embed_ai = _Discord27FakeMessage(
            msg_id=71018,
            author=bot.user,
            embeds=[discord.Embed(description=f"答案如下\n-# {ai_footer_sample}")],
            interaction_metadata=SimpleNamespace(
                type=discord.InteractionType.application_command,
                original_response_message_id=None,
            ),
        )
        msg_greeting = _Discord27FakeMessage(
            msg_id=71019,
            author=bot.user,
            content="嗨 <@1>！你可以直接使用 `/ai` 指令開始智慧對話！",
            interaction_metadata=None,
        )
        # (h) 舊版 discord.py（無 interaction_metadata 屬性，僅有 .interaction）向下相容
        legacy_bus_msg = SimpleNamespace(
            id=71020,
            author=bot.user,
            content="",
            embeds=[],
            components=[_make_v2_container(ai_footer_sample)],
            attachments=[],
            flags=SimpleNamespace(forwarded=False),
            message_snapshots=[],
            reference=None,
            interaction=SimpleNamespace(name="bus", type=discord.InteractionType.application_command),
        )
        legacy_ai_msg = SimpleNamespace(
            id=71021,
            author=bot.user,
            content="",
            embeds=[],
            components=[_make_v2_container(ai_footer_sample)],
            attachments=[],
            flags=SimpleNamespace(forwarded=False),
            message_snapshots=[],
            reference=None,
            interaction=SimpleNamespace(name="ai", type=discord.InteractionType.application_command),
        )

        res_ai_slash = ai_cog._is_ai_generated_message(msg_ai_slash_footer)
        res_bus_v2 = ai_cog._is_ai_generated_message(msg_bus_container)
        res_comp = ai_cog._is_ai_generated_message(msg_component)
        res_modal = ai_cog._is_ai_generated_message(msg_modal)
        res_followup = ai_cog._is_ai_generated_message(msg_followup_chunk)
        res_confirm = ai_cog._is_ai_generated_message(msg_confirm_card)
        res_plain_v2 = ai_cog._is_ai_generated_message(msg_plain_v2)
        res_plain_btns = ai_cog._is_ai_generated_message(msg_plain_v2_buttons)
        res_embed_ai = ai_cog._is_ai_generated_message(msg_embed_ai)
        res_greeting = ai_cog._is_ai_generated_message(msg_greeting)
        res_legacy_bus = ai_cog._is_ai_generated_message(legacy_bus_msg)
        res_legacy_ai = ai_cog._is_ai_generated_message(legacy_ai_msg)

    dep_warnings = [w for w in caught_warnings if issubclass(w.category, DeprecationWarning)]
    all_v27_msgs = [
        msg_ai_slash_footer,
        msg_bus_container,
        msg_component,
        msg_modal,
        msg_followup_chunk,
        msg_confirm_card,
        msg_plain_v2,
        msg_plain_v2_buttons,
        msg_embed_ai,
        msg_greeting,
    ]
    check(
        len(dep_warnings) == 0 and all(not m.deprecated_interaction_accessed for m in all_v27_msgs),
        "_is_ai_generated_message 在 discord.py 2.7 物件上零 DeprecationWarning 且不觸碰 .interaction",
    )
    check(
        res_ai_slash is True
        and res_bus_v2 is False
        and res_comp is False
        and res_modal is False,
        "_is_ai_generated_message 精準區分 /ai Container 與 /bus V2 Container，並排除 component／modal_submit",
    )
    check(
        res_followup is True and res_confirm is False,
        "original_response_message_id 命中 AI 後續訊息但排除帶按鈕之確認卡片",
    )
    check(
        res_plain_v2 is True
        and res_plain_btns is False
        and res_embed_ai is True
        and res_greeting is True
        and res_legacy_bus is False
        and res_legacy_ai is True,
        "_is_ai_generated_message 完整涵蓋一般 Container、Embed Footer、引導問候與舊版 .interaction 相容",
    )

    # 11.2 ChannelConversationMemoryManager：epoch 遞增、commit_turn 原子寫入與過期攔截
    local_mem = ChannelConversationMemoryManager(max_history=15)
    check(
        local_mem.get_channel_epoch(101) == 0 and local_mem.get_channel_epoch(102) == 0,
        "ChannelConversationMemoryManager 初始頻道 epoch 皆為 0",
    )
    committed_1 = local_mem.commit_turn(101, "Alice", "第一問", "第一答", expected_epoch=0)
    cleared_1 = local_mem.clear_channel(101)
    cleared_empty = local_mem.clear_channel(101)
    stale_ok = local_mem.commit_turn(101, "Alice", "過期問", "過期答", expected_epoch=0)
    stale_ok_1 = local_mem.commit_turn(101, "Alice", "過期問2", "過期答2", expected_epoch=1)
    fresh_ok = local_mem.commit_turn(101, "Bob", "新問題", "新回答", expected_epoch=2)
    ctx_101 = local_mem.get_context_messages(101)
    check(
        committed_1 is True
        and cleared_1 == 2
        and cleared_empty == 0
        and local_mem.get_channel_epoch(101) == 2
        and local_mem.get_channel_epoch(102) == 0,
        "clear_channel 無條件遞增目標頻道 epoch 且不影響其他頻道",
    )
    check(
        stale_ok is False
        and stale_ok_1 is False
        and fresh_ok is True
        and len(ctx_101) == 2
        and ctx_101[0] == {"role": "user", "content": "[Bob]: 新問題"}
        and ctx_101[1] == {"role": "assistant", "content": "新回答"},
        "commit_turn 攔截過期 epoch 回寫並於版本一致時原子寫入問答",
    )
    legacy_mem = ChannelConversationMemoryManager.__new__(ChannelConversationMemoryManager)
    legacy_mem.max_history = 15
    legacy_mem._histories = {}
    legacy_mem._personas = {}
    check(
        legacy_mem.get_channel_epoch(555) == 0
        and legacy_mem.clear_channel(555) == 0
        and legacy_mem.get_channel_epoch(555) == 1,
        "缺少 _epochs 屬性之舊實例可安全容錯並自動補齊版本計數",
    )

    # 11.3 AI 排隊槽位上限 (MAX_PENDING_PER_CHANNEL)、_run_ai_turn 防清空回寫與 AI.__new__ 容錯
    bare_ai = AI.__new__(AI)
    bare_ai.bot = bot
    reserved_locks = [bare_ai._try_reserve_channel_slot(1101) for _ in range(AI.MAX_PENDING_PER_CHANNEL)]
    overflow_lock = bare_ai._try_reserve_channel_slot(1101)
    other_ch_lock = bare_ai._try_reserve_channel_slot(1102)
    same_lock = all(lk is reserved_locks[0] for lk in reserved_locks) and reserved_locks[0] is not None
    for lk in reserved_locks:
        bare_ai._release_channel_slot(1101, lk)
    bare_ai._release_channel_slot(1102, other_ch_lock)
    check(
        same_lock
        and overflow_lock is None
        and other_ch_lock is not None
        and other_ch_lock is not reserved_locks[0]
        and bare_ai._get_channel_pending() == {}
        and bare_ai._get_channel_locks() == {},
        "AI.__new__ 排隊槽位上限 (5) 精確攔截超額、跨頻道隔離且釋放後自動清理閒置鎖",
    )

    # _run_ai_turn 執行途中遭遇外部清空記憶 -> 不回寫污染；下一輪正常寫入
    ep_ch_id = 11099
    guild = make_fake_guild(guild_id=11001, owner_id=1)
    role_mem = FakeRole(10, "Member", 5, guild)
    guild._roles[10] = role_mem
    user_a = make_fake_member(201, "Alice", guild, role_mem, perms=make_perms(view_channel=True))
    ch_ep = make_fake_channel(ep_ch_id, "ai-epoch", guild)
    memory_manager.clear_channel(ep_ch_id)
    try:
        start_ep = memory_manager.get_channel_epoch(ep_ch_id)

        async def _gen_while_cleared(messages, **kwargs):
            # 模擬生成期間其他成員執行 /ai_reset
            memory_manager.clear_channel(ep_ch_id)
            return (
                "舊請求回覆",
                None,
                {"model": "gemini-3.5-flash-lite", "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "thinking_time": 0.1},
            )

        inter_stale = make_fake_interaction(user_a, guild, ch_ep, bot)
        with patch.object(ai_mod.router, "generate_chat_completion", side_effect=_gen_while_cleared):
            run_coro(
                bare_ai._run_ai_turn(
                    target=inter_stale,
                    user=user_a,
                    guild=guild,
                    channel=ch_ep,
                    channel_id=ep_ch_id,
                    base_instruction="你是助理",
                    context_messages=[{"role": "user", "content": "[Alice]: 舊問題"}],
                    user_name="Alice",
                    user_memory_text="舊問題",
                    prompt_summary="舊問題",
                    img_url=None,
                    preferred_provider_id=None,
                    preferred_model=None,
                    temperature=0.7,
                    max_tokens=500,
                    is_interaction=True,
                    expected_memory_epoch=start_ep,
                )
            )
        after_stale_hist = memory_manager.get_context_messages(ep_ch_id)

        new_ep = memory_manager.get_channel_epoch(ep_ch_id)

        async def _gen_fresh(messages, **kwargs):
            return (
                "新請求回覆",
                None,
                {"model": "gemini-3.5-flash-lite", "prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18, "thinking_time": 0.1},
            )

        inter_fresh = make_fake_interaction(user_a, guild, ch_ep, bot)
        with patch.object(ai_mod.router, "generate_chat_completion", side_effect=_gen_fresh):
            run_coro(
                bare_ai._run_ai_turn(
                    target=inter_fresh,
                    user=user_a,
                    guild=guild,
                    channel=ch_ep,
                    channel_id=ep_ch_id,
                    base_instruction="你是助理",
                    context_messages=[{"role": "user", "content": "[Alice]: 新問題"}],
                    user_name="Alice",
                    user_memory_text="新問題",
                    prompt_summary="新問題",
                    img_url=None,
                    preferred_provider_id=None,
                    preferred_model=None,
                    temperature=0.7,
                    max_tokens=500,
                    is_interaction=True,
                    expected_memory_epoch=new_ep,
                )
            )
        after_fresh_hist = memory_manager.get_context_messages(ep_ch_id)
        check(
            len(inter_stale._state_log["followups"]) == 1
            and after_stale_hist == []
            and len(after_fresh_hist) == 2
            and after_fresh_hist[0]["content"] == "[Alice]: 新問題"
            and after_fresh_hist[1]["content"] == "新請求回覆",
            "_run_ai_turn 途中被清空記憶時仍回覆使用者但不回寫過期記憶，後續新請求正常寫入",
        )
    finally:
        memory_manager.clear_channel(ep_ch_id)

    # /ai 與 on_message 達排隊上限時友善拒絕、不干擾現有槽位計數
    full_ch_id = 11088
    ch_full = make_fake_channel(full_ch_id, "ai-full", guild)
    bare_ai._settings_cache = {
        str(guild.id): {
            "is_enabled": True,
            "channel_id": full_ch_id,
            "model": "auto",
            "instruction": "你是助理",
            "temperature": 0.7,
            "max_tokens": 500,
        }
    }
    held_locks = [bare_ai._try_reserve_channel_slot(full_ch_id) for _ in range(AI.MAX_PENDING_PER_CHANNEL)]
    try:
        full_inter = make_fake_interaction(user_a, guild, ch_full, bot)
        full_msg = SimpleNamespace(
            id=88001,
            author=SimpleNamespace(id=user_a.id, bot=False, display_name="Alice", name="Alice", mention="<@201>"),
            guild=guild,
            channel=ch_full,
            content="排隊超額測試",
            mentions=[],
            attachments=[],
            reference=None,
            flags=SimpleNamespace(forwarded=False),
            message_snapshots=[],
            reply=AsyncMock(),
        )
        with (
            patch.object(ai_mod, "is_guild_ai_authorized", return_value=True),
            patch.object(ai_mod.router, "generate_chat_completion", new_callable=AsyncMock) as mock_gen_full,
        ):
            run_coro(bare_ai.ai_command.callback(bare_ai, full_inter, "排隊超額測試"))
            run_coro(bare_ai.on_message(full_msg))

        slash_sent = full_inter._state_log["sent"][0] if full_inter._state_log["sent"] else {}
        msg_reply_text = full_msg.reply.call_args.args[0] if full_msg.reply.called else ""
        check(
            mock_gen_full.call_count == 0
            and full_inter.response.defer.call_count == 0
            and full_inter.response.send_message.call_count == 1
            and slash_sent.get("ephemeral") is True
            and "排隊中的 AI 請求較多" in str(slash_sent.get("content") or "")
            and "排隊中的 AI 請求較多" in msg_reply_text
            and bare_ai._get_channel_pending().get(full_ch_id) == AI.MAX_PENDING_PER_CHANNEL,
            "/ai 與 on_message 達頻道上限時即時回報友善提示（/ai 不公開 defer 改為真實 ephemeral）且不干擾既有佇列",
        )
    finally:
        for lk in held_locks:
            bare_ai._release_channel_slot(full_ch_id, lk)

    # 11.4 MultiProviderLLMRouter 連線池重用、金鑰選擇性重建、messages 不可變性與無 loop session
    r = MultiProviderLLMRouter()
    created_clients = []

    def _fake_openai_ctor(**kwargs):
        obj = SimpleNamespace(**kwargs, close=AsyncMock())
        created_clients.append(obj)
        return obj

    with (
        patch.object(llm_router_mod, "AsyncOpenAI", side_effect=_fake_openai_ctor),
        patch.object(llm_router_mod, "load_dotenv", MagicMock()),
        patch.dict(os.environ, {"GEMINI_API_KEY": "gem-k1", "NVIDIA_API_KEY": "nv-k1"}, clear=True),
    ):
        g1 = r.providers["gemini"].get_client()
        g2 = r.providers["gemini"].get_client()
        nv1 = r.providers["nvidia"].get_client()
        # 查詢鏈與狀態絕不可抹除已建立 client
        _ = r.get_active_providers_for_chain()
        _ = r.get_providers_status()
        reused_ok = (g1 is g2) and (r.providers["gemini"].client is g1) and (r.providers["nvidia"].client is nv1)

        # 僅變更 Gemini 金鑰，NVIDIA 保持不變
        os.environ["GEMINI_API_KEY"] = "gem-k2"
        r.reload_env_keys()
        selective_reset_ok = (r.providers["gemini"].client is None) and (r.providers["nvidia"].client is nv1)
        g3 = r.providers["gemini"].get_client()

        # 直接變更環境變數後呼叫 get_client() 亦能自動偵測重建
        os.environ["GEMINI_API_KEY"] = "gem-k3"
        g4 = r.providers["gemini"].get_client()

        # 測試直接注入 Mock Client 不會被 get_client() 覆蓋
        injected_mock = MagicMock()
        r.providers["nvidia"].client = injected_mock
        r.providers["nvidia"]._client_api_key = ""
        mock_preserved = r.providers["nvidia"].get_client() is injected_mock

    check(
        reused_ok
        and selective_reset_ok
        and g3 is not g1
        and g3.api_key == "gem-k2"
        and g4 is not g3
        and g4.api_key == "gem-k3"
        and mock_preserved
        and len(created_clients) == 4,
        "MultiProviderLLMRouter 重用連線池、不遭查詢抹除、僅對金鑰變更之提供商選擇性重建並相容 Mock 注入",
    )

    # messages 不可變性（str 與 list content 加上圖片皆不原地修改呼叫端物件）
    caller_str_msgs = [{"role": "user", "content": "看這張圖"}]
    caller_list_msgs = [
        {
            "role": "user",
            "content": [{"type": "text", "text": "多模態原文"}],
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "fn", "arguments": "{}"}}],
        }
    ]
    snap_str = copy.deepcopy(caller_str_msgs)
    snap_list = copy.deepcopy(caller_list_msgs)
    hedged_received = []

    async def _capture_hedged(targets, msgs, **kw):
        hedged_received.append(copy.deepcopy(msgs))
        return ("ok", None, {"provider_id": "gemini", "provider_name": "Gemini", "model": "gemini-3.5-flash-lite", "total_tokens": 10}, [])

    with (
        patch.dict(os.environ, {"GEMINI_API_KEY": "gem-immut"}, clear=True),
        patch.object(r, "image_url_to_base64_data_uri", AsyncMock(return_value="data:image/png;base64,AAA")),
        patch.object(r, "_run_hedged_turn", side_effect=_capture_hedged),
    ):
        run_coro(r.generate_chat_completion(caller_str_msgs, image_url="https://example.com/1.png"))
        run_coro(r.generate_chat_completion(caller_list_msgs, image_url="https://example.com/2.png"))
    check(
        caller_str_msgs == snap_str
        and caller_list_msgs == snap_list
        and isinstance(hedged_received[0][-1]["content"], list)
        and len(hedged_received[1][-1]["content"]) == 2
        and hedged_received[1][-1]["content"][1]["type"] == "image_url",
        "generate_chat_completion 附加圖片多模態區塊時絕不原地汙染呼叫端 messages",
    )

    # _get_http_session / close 在無 running loop (run_coro) 下安全相容
    fake_http_sessions = []

    def _fake_aiohttp_session(**kw):
        s = SimpleNamespace(closed=False)

        async def _close():
            s.closed = True

        s.close = AsyncMock(side_effect=_close)
        fake_http_sessions.append(s)
        return s

    with patch.object(llm_router_mod.aiohttp, "ClientSession", side_effect=_fake_aiohttp_session):
        s1 = run_coro(r._get_http_session())
        s2 = run_coro(r._get_http_session())
        run_coro(r.close())
    check(
        s1 is s2 and len(fake_http_sessions) == 1 and s1.closed is True and r._session is None,
        "_get_http_session() 與 close() 在無 event loop 環境安全重用與關閉",
    )

    # ApplicationEmojiManager：回傳副本隔離 + 拉取途中 invalidate() 版本保護
    emoji_mgr = ApplicationEmojiManager(ttl_seconds=300.0)
    fetch_counter = {"n": 0}

    async def _racing_fetch():
        fetch_counter["n"] += 1
        if fetch_counter["n"] == 1:
            # 模擬拉取中途被 /bot_steal 呼叫 invalidate()
            emoji_mgr.invalidate()
            return [SimpleNamespace(id=1001, name="old_emoji", animated=False)]
        return [
            SimpleNamespace(id=1001, name="old_emoji", animated=False),
            SimpleNamespace(id=1002, name="new_emoji", animated=True),
        ]

    race_bot = SimpleNamespace(fetch_application_emojis=_racing_fetch)
    first_res = run_coro(emoji_mgr.get_emojis(race_bot))
    stale_not_cached = (emoji_mgr._loaded is False) and (emoji_mgr._cache == [])
    second_res = run_coro(emoji_mgr.get_emojis(race_bot))
    second_res[0]["name"] = "MUTATED_BY_CALLER"
    second_res.append({"id": "999", "name": "hack", "animated": False, "markup": "<:hack:999>"})
    third_res = run_coro(emoji_mgr.get_emojis(race_bot))
    check(
        len(first_res) == 1
        and stale_not_cached
        and fetch_counter["n"] == 2
        and len(third_res) == 2
        and third_res[0]["name"] == "old_emoji"
        and third_res[1]["name"] == "new_emoji",
        "ApplicationEmojiManager 拉取途中遭遇 invalidate() 拒絕過期回寫，且回傳深拷貝保護內部快取",
    )

    # _filter_schemas_by_permission 深拷貝隔離：修改回傳 Schema 不影響全域 _ALL_TOOL_SCHEMAS
    orig_global_snapshot = copy.deepcopy(ai_tools_mod._ALL_TOOL_SCHEMAS)
    admin_member = make_fake_member(202, "Admin", guild, FakeRole(30, "Admin", 30, guild), perms=make_perms(administrator=True))
    partial_mod = make_fake_member(203, "Kicker", guild, FakeRole(20, "Kicker", 20, guild), perms=make_perms(kick_members=True))
    admin_schemas = ai_tools_mod._filter_schemas_by_permission(AIToolContext(bot=bot, user=admin_member, guild=guild, channel=ch_ep))
    mod_schemas = ai_tools_mod._filter_schemas_by_permission(AIToolContext(bot=bot, user=partial_mod, guild=guild, channel=ch_ep))
    for sc in admin_schemas + mod_schemas:
        sc["function"]["description"] = "MUTATED_DESC"
        props = sc["function"]["parameters"]["properties"]
        if "action" in props and "enum" in props["action"]:
            props["action"]["enum"].append("mutated_action")
    check(
        ai_tools_mod._ALL_TOOL_SCHEMAS == orig_global_snapshot,
        "_filter_schemas_by_permission 全量深拷貝回傳，呼叫端修改絕不汙染全域 _ALL_TOOL_SCHEMAS",
    )


# ==============================================================================
# 測試群組 12：AI 回覆觸發音樂面板置底、冷啟動延遲匯入、記憶體歸還與壓縮字型碼位區間
# ==============================================================================


def test_ai_sticky_bump_and_memory_optimizations():
    print("\n--- [12] AI 面板置底通知、冷啟動延遲匯入、trim_process_memory 與 _CodepointRangeSet ---")
    import subprocess
    import utils.memory as mem_mod
    from cogs.table_renderer import _CodepointRangeSet

    # 12.1 AI._send_ai_response_chunks（含 /ai WebhookMessage(guild=None)、@Bot 多段回覆與超額附件）與 greeting
    bot = make_fake_bot()
    guild = make_fake_guild(guild_id=12001, owner_id=1)
    role_mem = FakeRole(10, "Member", 5, guild)
    guild._roles[10] = role_mem
    user_a = make_fake_member(201, "Alice", guild, role_mem, perms=make_perms(view_channel=True))
    ch = make_fake_channel(12010, "music-and-ai", guild)

    music_stub = SimpleNamespace(notify_panel_bump_message=MagicMock(return_value=True))
    bot._cogs["Music"] = music_stub
    ai_cog = AI.__new__(AI)
    ai_cog.bot = bot
    ai_cog._ai_message_ids = collections.deque(maxlen=100)
    ai_cog._settings_cache = {
        str(guild.id): {
            "is_enabled": True,
            "channel_id": None,
            "model": "auto",
            "instruction": "你是助理",
            "temperature": 0.7,
            "max_tokens": 500,
        }
    }

    # (a) /ai 斜線指令回傳真實結構的 WebhookMessage(guild=None)
    wh_sent = discord.WebhookMessage.__new__(discord.WebhookMessage)
    wh_sent.id = 88101
    wh_sent.guild = None
    wh_sent.webhook_id = 555666
    wh_sent.channel = SimpleNamespace(id=ch.id, guild=None)
    wh_sent.author = bot.user
    wh_sent.components = []
    wh_sent.flags = SimpleNamespace(ephemeral=False, loading=False)
    wh_sent.interaction_metadata = SimpleNamespace(
        type=discord.InteractionType.application_command,
        original_response_message_id=88101,
    )

    inter_wh = make_fake_interaction(user_a, guild, ch, bot)
    inter_wh.followup.send = AsyncMock(return_value=wh_sent)

    img_buf = io.BytesIO(b"\x89PNG\r\n\x1a\nfake-png")
    img_file = discord.File(fp=img_buf, filename="table_1.png")
    with patch.object(ai_mod, "_try_trim_process_memory") as mock_trim:
        run_coro(
            ai_cog._send_ai_response_chunks(
                target=inter_wh,
                clean_response="這是回答\n[[TABLE_IMAGE:table_1.png]]",
                footer_text="Tokens: 10 (In 5 / Out 5) | gemini | 0.10s",
                files=[img_file],
                is_interaction=True,
            )
        )
    check(
        music_stub.notify_panel_bump_message.call_count == 1
        and music_stub.notify_panel_bump_message.call_args.args[0] is wh_sent
        and music_stub.notify_panel_bump_message.call_args.kwargs.get("allow_self_bot") is True
        and wh_sent.guild is guild
        and 88101 in ai_cog._ai_message_ids
        and img_buf.closed is True
        and mock_trim.call_count == 1,
        "AI._send_ai_response_chunks (/ai WebhookMessage(guild=None)) 補回 guild、通知 Music 置底、關閉 BytesIO 並觸發 trim",
    )

    # (b) @Bot 多段回覆（超過 3500 字分成 2 段）與超額附件補送皆通知 Music 置底並關閉全部緩衝區
    music_stub.notify_panel_bump_message.reset_mock()
    reply_msg_1 = SimpleNamespace(id=88201, guild=guild, channel=ch, author=bot.user)
    send_msg_2 = SimpleNamespace(id=88202, guild=guild, channel=ch, author=bot.user)
    extra_overflow_msg = SimpleNamespace(id=88203, guild=guild, channel=ch, author=bot.user)
    ch.send = AsyncMock(side_effect=[send_msg_2, extra_overflow_msg])
    user_mention_msg = SimpleNamespace(
        id=88200,
        guild=guild,
        channel=ch,
        author=user_a,
        reply=AsyncMock(return_value=reply_msg_1),
    )
    long_text = ("甲" * 2400) + "\n\n" + ("乙" * 2400)
    extra_bufs = [io.BytesIO(f"audio-{i}".encode("utf-8")) for i in range(11)]
    extra_files = [discord.File(fp=b, filename=f"voice_{i}.mp3") for i, b in enumerate(extra_bufs)]
    run_coro(
        ai_cog._send_ai_response_chunks(
            target=user_mention_msg,
            clean_response=long_text,
            footer_text="Tokens: 99 (In 50 / Out 49) | gemini | 0.20s",
            is_interaction=False,
            extra_files=extra_files,
        )
    )
    notified_msgs = [c.args[0] for c in music_stub.notify_panel_bump_message.call_args_list]
    all_allow_self = all(
        c.kwargs.get("allow_self_bot") is True for c in music_stub.notify_panel_bump_message.call_args_list
    )
    check(
        notified_msgs == [reply_msg_1, send_msg_2, extra_overflow_msg]
        and all_allow_self
        and all(b.closed for b in extra_bufs),
        "@Bot 多段回覆與超額附件補送皆呼叫 Music.notify_panel_bump_message(..., allow_self_bot=True) 並關閉全部 BytesIO",
    )

    # (c) 空白 @Bot 打招呼（greeting）回覆亦主動通知 Music 置底
    music_stub.notify_panel_bump_message.reset_mock()
    greet_reply = SimpleNamespace(id=88301, guild=guild, channel=ch, author=bot.user)
    empty_mention_msg = SimpleNamespace(
        id=88300,
        guild=guild,
        channel=ch,
        author=SimpleNamespace(id=user_a.id, bot=False, display_name="Alice", name="Alice", mention="<@201>"),
        content=f"<@{bot.user.id}>",
        mentions=[bot.user],
        attachments=[],
        reference=None,
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        reply=AsyncMock(return_value=greet_reply),
    )
    with patch.object(ai_mod, "is_guild_ai_authorized", return_value=True):
        run_coro(ai_cog.on_message(empty_mention_msg))
    check(
        music_stub.notify_panel_bump_message.call_count == 1
        and music_stub.notify_panel_bump_message.call_args.args[0] is greet_reply
        and music_stub.notify_panel_bump_message.call_args.kwargs.get("allow_self_bot") is True
        and 88301 in ai_cog._ai_message_ids,
        "空白 @Bot 打招呼回覆會記錄 AI 訊息並主動通知 Music.notify_panel_bump_message(..., allow_self_bot=True)",
    )

    # 12.2 獨立子行程驗證冷啟動延遲匯入（PIL / openai / sklearn / gtts 均未載入，且 __getattr__ 向後相容）
    probe_code = (
        "import json, sys\n"
        "from unittest.mock import patch, MagicMock\n"
        "import cogs.ai as ai_mod\n"
        "import cogs.llm_router as lr_mod\n"
        "import cogs.ganhua_engine as gh_mod\n"
        "import cogs.tts as tts_mod\n"
        "txt, fls = ai_mod._prepare_ai_output('這是一段純文字測試，沒有表格與數學標記。')\n"
        "r = lr_mod.MultiProviderLLMRouter()\n"
        "with patch('cogs.llm_router.AsyncOpenAI', return_value=MagicMock(name='patched_client')):\n"
        "    c = r.providers['gemini'].get_client()\n"
        "cold_state = {\n"
        "    'PIL': 'PIL' in sys.modules,\n"
        "    'table_renderer': 'cogs.table_renderer' in sys.modules,\n"
        "    'latex_renderer': 'cogs.latex_renderer' in sys.modules,\n"
        "    'openai': 'openai' in sys.modules,\n"
        "    'sklearn': 'sklearn' in sys.modules,\n"
        "    'gtts': 'gtts' in sys.modules,\n"
        "    'has_sklearn_flag': gh_mod._HAS_SKLEARN,\n"
        "    'plain_ok': (txt == '這是一段純文字測試，沒有表格與數學標記。' and fls == []),\n"
        "    'patched_client_ok': (c is not None),\n"
        "}\n"
        "from cogs.ai import extract_and_render_markdown_tables, extract_and_render_latex_formulas\n"
        "cold_state['compat_exports_ok'] = callable(extract_and_render_markdown_tables) and callable(extract_and_render_latex_formulas)\n"
        "print(json.dumps(cold_state))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    cold_data = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.returncode == 0 and proc.stdout.strip() else {}
    check(
        proc.returncode == 0
        and cold_data.get("PIL") is False
        and cold_data.get("table_renderer") is False
        and cold_data.get("latex_renderer") is False
        and cold_data.get("openai") is False
        and cold_data.get("sklearn") is False
        and cold_data.get("gtts") is False
        and cold_data.get("has_sklearn_flag") is False
        and cold_data.get("plain_ok") is True
        and cold_data.get("patched_client_ok") is True
        and cold_data.get("compat_exports_ok") is True,
        "獨立子行程冷啟動匯入 cogs.ai/llm_router/ganhua_engine/tts 不載入 PIL/openai/sklearn/gtts，且 patch 與向後相容匯出正常",
    )

    # 12.3 utils.memory.trim_process_memory() 安全執行（本機平台與模擬 Linux glibc malloc_trim）
    res_local = mem_mod.trim_process_memory()
    check(isinstance(res_local, bool), "utils.memory.trim_process_memory() 本機安全執行並回傳布林值")

    fake_trim_calls = []

    def _fake_malloc_trim(pad: int) -> int:
        fake_trim_calls.append(pad)
        return 1

    orig_loaded = mem_mod._libc_loaded
    orig_handle = mem_mod._libc_handle
    orig_fn = mem_mod._libc_malloc_trim
    try:
        mem_mod._libc_loaded = False
        mem_mod._libc_handle = None
        mem_mod._libc_malloc_trim = None
        fake_libc = SimpleNamespace(malloc_trim=_fake_malloc_trim)
        with patch.object(mem_mod.sys, "platform", "linux"), patch.object(mem_mod.ctypes, "CDLL", return_value=fake_libc):
            res_linux = mem_mod.trim_process_memory()
    finally:
        mem_mod._libc_loaded = orig_loaded
        mem_mod._libc_handle = orig_handle
        mem_mod._libc_malloc_trim = orig_fn
    check(
        res_linux is True and fake_trim_calls == [0],
        "utils.memory.trim_process_memory() 於模擬 Linux glibc 環境正確呼叫 malloc_trim(0) 並回傳 True",
    )

    # 12.4 _CodepointRangeSet 壓縮合併、邊界查詢、極端值防護與集合相容性
    cset = _CodepointRangeSet([(10, 20), (21, 25), (15, 30), (50, 50), (0x4E00, 0x4E05)])
    empty_cset = _CodepointRangeSet()
    expected_ints = set(range(10, 31)) | {50} | set(range(0x4E00, 0x4E06))
    check(
        cset.ranges == ((10, 30), (50, 50), (0x4E00, 0x4E05))
        and len(cset) == len(expected_ints)
        and bool(cset) is True
        and bool(empty_cset) is False
        and len(empty_cset) == 0,
        "_CodepointRangeSet 正確合併重疊與相鄰區間並計算精確長度與布林值",
    )
    check(
        (10 in cset)
        and (20 in cset)
        and (30 in cset)
        and (50 in cset)
        and (0x4E03 in cset)
        and (9 not in cset)
        and (31 not in cset)
        and (49 not in cset)
        and (51 not in cset)
        and (-1 not in cset)
        and ((1 << 40) not in cset)
        and ("A" not in cset)
        and (0 not in empty_cset)
        and set(cset) == expected_ints
        and cset == expected_ints,
        "_CodepointRangeSet 區間邊界查詢、負數／超大整數／非整數防護與標準 set 等價迭代皆正確",
    )


def test_image_generation_service_and_ai_tool():
    print("\n--- [13] 免費雙後端生圖服務 (Cloudflare 優先 + NVIDIA NIM 備援) 與 AI 工具整合 ---")
    import base64
    import subprocess
    import services.image_gen as img_mod

    png_bytes = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 32)
    jpg_bytes = b"\xff\xd8\xff\xe0" + (b"\x00" * 32)
    png_b64 = base64.b64encode(png_bytes).decode("ascii")
    jpg_b64 = base64.b64encode(jpg_bytes).decode("ascii")

    class _FakeResp:
        def __init__(self, status=200, headers=None, json_data=None, raw_bytes=b"", text_data=""):
            self.status = status
            self.headers = headers or {}
            self._json_data = json_data
            self._raw_bytes = raw_bytes
            self._text_data = text_data

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def json(self, content_type=None):
            return self._json_data

        async def read(self):
            return self._raw_bytes

        async def text(self):
            return self._text_data

    class _FakeSession:
        def __init__(self, routes, recorded_calls):
            self._routes = routes
            self._recorded = recorded_calls

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def post(self, url, headers=None, json=None):
            self._recorded.append((url, headers, json))
            for prefix, resp_or_fn in self._routes:
                if prefix in url:
                    return resp_or_fn(url, headers, json) if callable(resp_or_fn) else resp_or_fn
            raise AssertionError(f"未預期請求 URL: {url}")

    # 13.1 Cloudflare JSON base64 與 raw binary 成功路徑
    cf_json_calls = []
    with (
        patch.dict(
            os.environ,
            {
                "CLOUDFLARE_ACCOUNT_ID": "cf_acc_123",
                "CLOUDFLARE_API_TOKEN": "cf_tok_secret",
                "NVIDIA_API_KEY": "nvapi-backup-secret",
            },
        ),
        patch.object(
            img_mod,
            "_create_http_session",
            side_effect=lambda *a, **kw: _FakeSession(
                [("api.cloudflare.com", _FakeResp(200, {"Content-Type": "application/json"}, json_data={"success": True, "result": {"image": png_b64}}))],
                cf_json_calls,
            ),
        ),
    ):
        res_cf_json = run_coro(img_mod.generate_image("a cute orange cat", aspect_ratio="16:9"))
    check(
        res_cf_json["ok"] is True
        and res_cf_json["provider"] == "cloudflare"
        and res_cf_json["ext"] == "png"
        and res_cf_json["image_bytes"] == png_bytes
        and res_cf_json["fallback_used"] is False
        and len(cf_json_calls) == 1
        and "flux-1-schnell" in cf_json_calls[0][0],
        "Cloudflare JSON base64 回應優先成功且未誤觸 NVIDIA 備援",
    )

    cf_bin_calls = []
    with (
        patch.dict(
            os.environ,
            {"CLOUDFLARE_ACCOUNT_ID": "cf_acc_123", "CLOUDFLARE_API_TOKEN": "cf_tok_secret", "NVIDIA_API_KEY": ""},
        ),
        patch.object(
            img_mod,
            "_create_http_session",
            side_effect=lambda *a, **kw: _FakeSession(
                [("api.cloudflare.com", _FakeResp(200, {"Content-Type": "image/jpeg"}, raw_bytes=jpg_bytes))],
                cf_bin_calls,
            ),
        ),
    ):
        res_cf_bin = run_coro(img_mod.generate_image("cyberpunk street"))
    check(
        res_cf_bin["ok"] is True
        and res_cf_bin["provider"] == "cloudflare"
        and res_cf_bin["ext"] == "jpg"
        and res_cf_bin["image_bytes"] == jpg_bytes,
        "Cloudflare raw binary image/jpeg 回應解析正確",
    )

    # 13.2 Cloudflare 失敗自動故障轉移至 NVIDIA NIM + 無金鑰提示 + 脫敏
    failover_calls = []
    with (
        patch.dict(
            os.environ,
            {
                "CLOUDFLARE_ACCOUNT_ID": "cf_acc_123",
                "CLOUDFLARE_API_TOKEN": "cf_tok_secret",
                "NVIDIA_API_KEY": "nvapi-backup-secret",
            },
        ),
        patch.object(
            img_mod,
            "_create_http_session",
            side_effect=lambda *a, **kw: _FakeSession(
                [
                    ("api.cloudflare.com", _FakeResp(429, {"Content-Type": "text/plain"}, text_data="rate limit exceeded")),
                    ("ai.api.nvidia.com", _FakeResp(200, {"Content-Type": "application/json"}, json_data={"artifacts": [{"base64": jpg_b64}]})),
                ],
                failover_calls,
            ),
        ),
    ):
        res_failover = run_coro(img_mod.generate_image("sunset over mountains", aspect_ratio="16:9"))
    check(
        res_failover["ok"] is True
        and res_failover["provider"] == "nvidia"
        and res_failover["fallback_used"] is True
        and res_failover["ext"] == "jpg"
        and res_failover["width"] == 1344
        and res_failover["height"] == 768
        and len(failover_calls) == 2
        and failover_calls[1][2]["width"] == 1344
        and failover_calls[1][2]["height"] == 768,
        "Cloudflare HTTP 429 失敗時自動故障轉移至 NVIDIA NIM 並保留寬高比設定",
    )

    with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "", "CLOUDFLARE_API_TOKEN": "", "NVIDIA_API_KEY": ""}):
        res_no_key = run_coro(img_mod.generate_image("test prompt"))
    check(
        res_no_key["ok"] is False and "CLOUDFLARE_ACCOUNT_ID" in res_no_key["error"],
        "未設定生圖金鑰時即時回傳清楚繁體中文設定指引",
    )

    with (
        patch.dict(
            os.environ,
            {"CLOUDFLARE_ACCOUNT_ID": "cf_acc_999", "CLOUDFLARE_API_TOKEN": "CF_RAW_TOKEN_999", "NVIDIA_API_KEY": "nvapi-RAW_NV_SECRET_123456"},
        ),
        patch.object(
            img_mod,
            "_create_http_session",
            side_effect=lambda *a, **kw: _FakeSession(
                [
                    ("api.cloudflare.com", _FakeResp(500, {"Content-Type": "text/plain"}, text_data="Bearer CF_SECRET_TOKEN_XYZ token=CF_RAW_TOKEN_999")),
                    ("ai.api.nvidia.com", _FakeResp(500, {"Content-Type": "text/plain"}, text_data="nvapi-RAW_NV_SECRET_123456 failed")),
                ],
                [],
            ),
        ),
    ):
        res_redacted = run_coro(img_mod.generate_image("secret error test"))
    check(
        res_redacted["ok"] is False
        and "CF_SECRET_TOKEN_XYZ" not in res_redacted["error"]
        and "CF_RAW_TOKEN_999" not in res_redacted["error"]
        and "RAW_NV_SECRET_123456" not in res_redacted["error"]
        and "[REDACTED]" in res_redacted["error"],
        "雙後端全數失敗時錯誤訊息完整脫敏絕不洩漏金鑰",
    )

    # 13.3 AI 意圖路由正負向（含排除畫表格／畫流程圖）
    bot = make_fake_bot()
    guild = make_fake_guild()
    role_low = FakeRole(2, "Member", 1, guild)
    regular = make_fake_member(77, "ImgUser", guild, role_low, perms=make_perms(view_channel=True))
    owner_user = make_fake_member(int(bot.owner_id), "BotOwner", guild, role_low, perms=make_perms(view_channel=True))
    ch = make_fake_channel(100, "general", guild)
    dm_ch = SimpleNamespace(id=9998)
    ctx_guild = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch)
    ctx_dm = AIToolContext(bot=bot, user=regular, guild=None, channel=dm_ch)
    ctx_owner = AIToolContext(bot=bot, user=owner_user, guild=guild, channel=ch)

    check(
        "generate_image" in {s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild)}
        and "generate_image" in {s["function"]["name"] for s in get_ai_tool_schemas(ctx_dm)},
        "generate_image 工具於伺服器與私訊 (DM) 皆向一般成員開放",
    )

    pos_prompts = [
        "幫我畫一張可愛的橘貓",
        "請畫一個賽博龐克台北夜景",
        "生成圖片：夕陽下的海邊",
        "draw a futuristic city at sunset",
        "generate an image of a golden retriever",
        "imagine a cozy wooden cabin in snow",
    ]
    neg_prompts = [
        "幫我畫表格比較 Python 和 JavaScript",
        "給我畫個流程圖說明登入步驟",
        "draw a table comparing these two models",
        "今天台北天氣如何",
        "你好，可以聊聊天嗎？",
    ]
    pos_ok = all(
        "generate_image" in {s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild, prompt_text=p)}
        for p in pos_prompts
    )
    neg_ok = all(
        "generate_image" not in {s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild, prompt_text=p)}
        for p in neg_prompts
    )
    check(
        pos_ok and neg_ok,
        "generate_image 意圖路由準確辨識生圖需求且不誤判畫表格、畫流程圖或純閒聊",
    )

    # 13.4 工具執行：pending_files 寫入、使用者冷卻、擁有者豁免、單輪最多 1 張、第 2 輪省略 Schema
    ai_tools_mod.clear_image_gen_cooldowns()
    fake_gen_res = {
        "ok": True,
        "provider": "cloudflare",
        "model": img_mod.DEFAULT_CLOUDFLARE_MODEL,
        "image_bytes": jpg_bytes,
        "ext": "jpg",
        "mime": "image/jpeg",
        "aspect_ratio": "1:1",
        "width": 1024,
        "height": 1024,
        "fallback_used": False,
    }
    try:
        with (
            patch.dict(os.environ, {"IMAGE_GEN_COOLDOWN_SECONDS": "30"}),
            patch.object(img_mod, "generate_image", AsyncMock(return_value=fake_gen_res)),
        ):
            raw_exec1 = run_coro(execute_ai_tool(ctx_guild, "generate_image", {"prompt": "cute orange cat", "aspect_ratio": "1:1"}))
            parsed_exec1 = json.loads(raw_exec1)

            # 同一輪禁止生成第二張
            raw_same_turn = run_coro(execute_ai_tool(ctx_guild, "generate_image", {"prompt": "another cat"}))
            parsed_same_turn = json.loads(raw_same_turn)

            # 換新輪但同一一般使用者命中冷卻
            ctx_guild_2 = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch)
            raw_cooldown = run_coro(execute_ai_tool(ctx_guild_2, "generate_image", {"prompt": "another cat"}))
            parsed_cooldown = json.loads(raw_cooldown)

            # 擁有者豁免冷卻且可連續新輪生圖
            raw_owner_1 = run_coro(execute_ai_tool(ctx_owner, "generate_image", {"prompt": "owner art 1"}))
            ctx_owner_2 = AIToolContext(bot=bot, user=owner_user, guild=guild, channel=ch)
            raw_owner_2 = run_coro(execute_ai_tool(ctx_owner_2, "generate_image", {"prompt": "owner art 2"}))
            parsed_owner_1 = json.loads(raw_owner_1)
            parsed_owner_2 = json.loads(raw_owner_2)
    finally:
        for pf in list(ctx_guild.pending_files) + list(ctx_owner.pending_files):
            try:
                pf.fp.close()
            except Exception:
                pass
        ai_tools_mod.clear_image_gen_cooldowns()

    s_img = next(s for s in ai_tools_mod._ALL_TOOL_SCHEMAS if s["function"]["name"] == "generate_image")
    check(
        parsed_exec1.get("ok") is True
        and parsed_exec1.get("attached_to_reply") is True
        and len(ctx_guild.pending_files) == 1
        and ctx_guild.pending_files[0].filename.endswith(".jpg")
        and parsed_same_turn.get("error") == "rate_limited"
        and parsed_cooldown.get("error") == "rate_limited"
        and parsed_owner_1.get("ok") is True
        and parsed_owner_2.get("ok") is True
        and is_terminal_tool_round([{"name": "generate_image", "result": raw_exec1}], [s_img]) is True,
        "generate_image 工具正確產生附件、執行單輪上限與冷卻防護（擁有者豁免）並於第 2 輪省略 Schema",
    )

    # 13.5 Components V2 圖片型與非圖片型 extra_file_names 混排渲染
    import cogs.ai as ai_mod
    ai_cog = ai_mod.AI.__new__(ai_mod.AI)
    ai_cog.bot = make_fake_bot()
    layout_view = ai_cog._build_ai_components_v2_view(
        clean_response="這是我為你生成的圖片與語音檔：",
        footer_text="Tokens: 100 | test | 0.50s",
        extra_file_names=["ai_generated_1.jpg", "voice.mp3"],
    )
    container = layout_view.children[0]
    gallery_items = [c for c in container.children if isinstance(c, discord.ui.MediaGallery)]
    file_items = [c for c in container.children if isinstance(c, discord.ui.File)]
    check(
        len(gallery_items) == 1
        and len(gallery_items[0].items) == 1
        and gallery_items[0].items[0].media.url == "attachment://ai_generated_1.jpg"
        and len(file_items) == 1
        and file_items[0].media.url == "attachment://voice.mp3",
        "Components V2 將生圖附件以 MediaGallery 內嵌顯示，同時維持非圖片附件為 ui.File",
    )

    # 13.6 冷啟動延遲載入檢查：匯入 cogs.ai 與 cogs.ai_tools 不得載入 services.image_gen 或 PIL
    lazy_img_probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import cogs.ai; "
                "import cogs.ai_tools; "
                "assert 'services.image_gen' not in sys.modules; "
                "assert 'PIL' not in sys.modules; "
                "print('IMAGE_GEN_LAZY_OK')"
            ),
        ],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True,
        text=True,
        timeout=30,
    )
    check(
        lazy_img_probe.returncode == 0 and "IMAGE_GEN_LAZY_OK" in lazy_img_probe.stdout,
        "冷啟動匯入 cogs.ai 與 cogs.ai_tools 不會預先載入 services.image_gen 與 PIL",
    )

    # 13.7 強制首輪工具呼叫 (tool_choice='required')、400 溫和降級為 auto、與 AI._run_ai_turn 傳遞驗證
    class _RequiredErr400(Exception):
        status_code = 400

    req_kwargs_seen = []

    async def _fake_create_req(**kwargs):
        req_kwargs_seen.append(dict(kwargs))
        if len(req_kwargs_seen) == 1:
            raise _RequiredErr400("tool_choice 'required' is not supported")
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="",
                        tool_calls=[
                            SimpleNamespace(
                                id="tc_img_1",
                                type="function",
                                function=SimpleNamespace(name="generate_image", arguments='{"prompt":"chibi cat"}'),
                            )
                        ],
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )

    r_tc = MultiProviderLLMRouter()
    gem_tc = r_tc.providers["gemini"]
    gem_tc.cooldown_until = 0.0
    fake_client_tc = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_fake_create_req)))
    with patch.object(gem_tc, "get_client", return_value=fake_client_tc), patch.object(asyncio, "timeout", _NoopAsyncTimeout):
        _, st_req = run_coro(
            r_tc._execute_single_target(
                gem_tc,
                "gemini-3.5-flash-lite",
                [{"role": "user", "content": "生成一張Q版貓咪的圖片"}],
                0.7,
                500,
                False,
                tools=[s_img],
                tool_choice="required",
            )
        )
    check(
        len(req_kwargs_seen) == 2
        and req_kwargs_seen[0].get("tool_choice") == "required"
        and req_kwargs_seen[1].get("tool_choice") == "auto"
        and "tools" in req_kwargs_seen[1]
        and len(st_req.get("tool_calls") or []) == 1,
        "_execute_single_target 在不支援 required 時先降級為 auto（保留 tools）重試並取得 tool_calls",
    )

    # 模擬 generate_chat_completion 與 AI._run_ai_turn 的 first_round_tool_choice 傳遞
    captured_hedged_tc = []

    async def _fake_hedged(self_router, targets, msgs, **kw):
        captured_hedged_tc.append((kw.get("tool_choice"), bool(kw.get("tools"))))
        if len(captured_hedged_tc) == 1:
            return (
                "",
                None,
                {
                    "provider_id": "gemini",
                    "model": "gemini-3.5-flash-lite",
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "tool_calls": [
                        {
                            "id": "tc_g_1",
                            "type": "function",
                            "function": {"name": "generate_image", "arguments": '{"prompt":"chibi cat"}'},
                        }
                    ],
                },
                [],
            )
        return (
            "幫你畫好囉！",
            None,
            {"provider_id": "gemini", "model": "gemini-3.5-flash-lite", "prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            [],
        )

    with (
        patch.object(r_tc, "_build_candidate_targets", return_value=[(gem_tc, "gemini-3.5-flash-lite")]),
        patch.object(MultiProviderLLMRouter, "_run_hedged_turn", _fake_hedged),
    ):
        final_img_txt, final_img_err, _ = run_coro(
            r_tc.generate_chat_completion(
                [{"role": "user", "content": "生成一張Q版貓咪的圖片"}],
                tools=[s_img],
                tool_executor=AsyncMock(return_value='{"ok": true}'),
                should_drop_tools_next_round=lambda recs: is_terminal_tool_round(recs, [s_img]),
                first_round_tool_choice="required",
            )
        )
    check(
        final_img_err is None
        and final_img_txt == "幫你畫好囉！"
        and captured_hedged_tc == [("required", True), (None, False)],
        "generate_chat_completion 第 1 輪傳入 tool_choice='required'，生圖完成後第 2 輪自動卸載 tools",
    )

    turn_calls = []

    async def _fake_turn_complete(messages, **kw):
        turn_calls.append(dict(kw))
        return (
            "這是生成的貓咪！",
            None,
            {"model": "gemini-flash-lite-latest", "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "thinking_time": 0.5},
        )

    fake_router_inst = SimpleNamespace(generate_chat_completion=_fake_turn_complete)
    fake_emoji_mgr = SimpleNamespace(get_emojis=AsyncMock(return_value=[]), build_prompt_section=lambda e: "")
    ai_turn_cog = ai_mod.AI.__new__(ai_mod.AI)
    ai_turn_cog.bot = make_fake_bot()
    ai_turn_cog._emoji_manager = fake_emoji_mgr
    ai_turn_cog._get_emoji_manager = lambda: fake_emoji_mgr
    ai_turn_cog._format_ai_footer = lambda stats: "Tokens: 15 | test | 0.50s"
    ai_turn_cog._send_ai_response_chunks = AsyncMock()
    ai_turn_cog._send_pending_confirmations = AsyncMock()
    ai_turn_msg = SimpleNamespace(id=5555, guild=guild, channel=ch, author=regular)

    with patch.object(ai_mod, "router", fake_router_inst):
        run_coro(
            ai_turn_cog._run_ai_turn(
                target=ai_turn_msg,
                user=regular,
                guild=guild,
                channel=ch,
                channel_id=ch.id,
                base_instruction="預設人設",
                context_messages=[{"role": "user", "content": "生成一張Q版貓咪的圖片"}],
                user_name="ImgUser",
                user_memory_text="生成一張Q版貓咪的圖片",
                prompt_summary="生成一張Q版貓咪的圖片",
                img_url=None,
                video_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1000,
                is_interaction=False,
                expected_memory_epoch=None,
            )
        )
    check(
        len(turn_calls) == 1
        and turn_calls[0].get("first_round_tool_choice") == "required"
        and len(turn_calls[0].get("tools") or []) == 1
        and turn_calls[0]["tools"][0]["function"]["name"] == "generate_image",
        "AI._run_ai_turn 面對「生成一張Q版貓咪的圖片」時強制傳入 first_round_tool_choice='required'",
    )

    # 13.8 生圖即時進度通知與原地編輯回覆（/ai edit_original_response、@Bot status.edit、冷卻不觸發與錯誤覆寫）
    status_events = []

    async def _cap_status(tname, info):
        status_events.append((tname, dict(info)))

    ai_tools_mod.clear_image_gen_cooldowns()
    ctx_status_a = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch, on_tool_status=_cap_status)
    ctx_status_b = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch, on_tool_status=_cap_status)
    try:
        with (
            patch.dict(os.environ, {"IMAGE_GEN_COOLDOWN_SECONDS": "30"}),
            patch.object(img_mod, "generate_image", AsyncMock(return_value=fake_gen_res)),
        ):
            run_coro(execute_ai_tool(
                ctx_status_a,
                "generate_image",
                {"prompt": "chibi cat", "display_summary": "可愛Q版貓咪插畫", "aspect_ratio": "1:1"},
            ))
            # 冷卻中再次呼叫應攔截且不觸發 on_tool_status
            run_coro(execute_ai_tool(
                ctx_status_b,
                "generate_image",
                {"prompt": "chibi dog", "display_summary": "可愛Q版小狗"},
            ))
    finally:
        for pf in list(ctx_status_a.pending_files) + list(ctx_status_b.pending_files):
            try:
                pf.fp.close()
            except Exception:
                pass
        ai_tools_mod.clear_image_gen_cooldowns()

    check(
        len(status_events) == 1
        and status_events[0][0] == "generate_image"
        and status_events[0][1]["summary"] == "可愛Q版貓咪插畫",
        "_tool_generate_image 僅於通過檢查準備生圖時觸發 on_tool_status（優先顯示中文摘要）且冷卻時不觸發",
    )

    def _extract_view_texts(v):
        texts = []
        for item in getattr(v, "children", []):
            for sub in getattr(item, "children", []):
                if hasattr(sub, "content"):
                    texts.append(sub.content)
        return texts

    # /ai (is_interaction=True): 先 edit_original_response 顯示進度，再 edit_original_response 替換為成圖
    music_bumps = []
    fake_music = SimpleNamespace(notify_panel_bump_message=lambda msg, allow_self_bot=False: music_bumps.append((msg.id, allow_self_bot)))
    live_bot = make_fake_bot()
    live_bot.get_cog = lambda name: fake_music if name == "Music" else None
    live_ai = ai_mod.AI.__new__(ai_mod.AI)
    live_ai.bot = live_bot
    loading_emoji_mgr = SimpleNamespace(
        get_emojis=AsyncMock(
            return_value=[
                {
                    "id": "998877665544332211",
                    "name": "loading",
                    "animated": True,
                    "markup": "<a:loading:998877665544332211>",
                }
            ]
        ),
        build_prompt_section=lambda e: "",
    )
    live_ai._emoji_manager = loading_emoji_mgr
    live_ai._get_emoji_manager = lambda: loading_emoji_mgr
    live_ai._format_ai_footer = lambda stats: "Tokens: 20 | test | 1.20s"
    live_ai._sent_ai_message_ids = deque(maxlen=500)

    inter_edits = []
    inter_followups = []

    async def _inter_edit_orig(**kw):
        inter_edits.append(dict(kw))
        return SimpleNamespace(id=7771, guild=None, channel=ch)

    async def _inter_followup_send(**kw):
        inter_followups.append(dict(kw))
        return SimpleNamespace(id=7772, guild=None, channel=ch)

    fake_inter_target = SimpleNamespace(
        guild=guild,
        channel=ch,
        edit_original_response=_inter_edit_orig,
        followup=SimpleNamespace(send=_inter_followup_send),
    )

    async def _fake_router_with_tool(messages, **kw):
        tool_exec = kw["tool_executor"]
        await tool_exec("generate_image", {"prompt": "chibi cat", "display_summary": "Q版小貓咪"})
        return (
            "完成！這是你要的 Q 版小貓咪：",
            None,
            {"model": "gemini-flash-lite-latest", "prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20, "thinking_time": 1.2},
        )

    ai_tools_mod.clear_image_gen_cooldowns()
    with (
        patch.dict(os.environ, {"IMAGE_GEN_COOLDOWN_SECONDS": "0"}),
        patch.object(img_mod, "generate_image", AsyncMock(return_value=fake_gen_res)),
        patch.object(ai_mod, "router", SimpleNamespace(generate_chat_completion=_fake_router_with_tool)),
    ):
        run_coro(
            live_ai._run_ai_turn(
                target=fake_inter_target,
                user=owner_user,
                guild=guild,
                channel=ch,
                channel_id=ch.id,
                base_instruction="預設人設",
                context_messages=[{"role": "user", "content": "生成一張Q版貓咪"}],
                user_name="ImgUser",
                user_memory_text="生成一張Q版貓咪",
                prompt_summary="生成一張Q版貓咪",
                img_url=None,
                video_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1000,
                is_interaction=True,
                expected_memory_epoch=None,
            )
        )
    check(
        len(inter_edits) == 2
        and len(inter_followups) == 0
        and "view" not in inter_edits[0]
        and "<a:loading:998877665544332211> 正在生成圖片「Q版小貓咪」" in (inter_edits[0].get("content") or "")
        and inter_edits[1].get("content") is None
        and isinstance(inter_edits[1].get("view"), discord.ui.LayoutView)
        and len(inter_edits[1].get("attachments") or []) == 1
        and inter_edits[1]["attachments"][0].fp.closed is True
        and (7771, True) in music_bumps,
        "/ai 生圖時以一般訊息（<a:loading:...>）即時顯示進度，完成後原地清空 content 並切換為成圖 Container（零洗版）",
    )

    # @Bot (is_interaction=False): 先 reply 顯示進度，再 status_msg.edit 替換成圖；失敗時原地改為錯誤提示
    msg_replies = []
    status_edits = []

    async def _msg_edit(**kw):
        status_edits.append(dict(kw))
        return SimpleNamespace(id=8881, guild=guild, channel=ch)

    async def _msg_reply(**kw):
        msg_replies.append(dict(kw))
        return SimpleNamespace(id=8881, guild=guild, channel=ch, edit=_msg_edit)

    fake_msg_target = SimpleNamespace(id=8800, guild=guild, channel=ch, author=owner_user, reply=_msg_reply)
    music_bumps.clear()
    with (
        patch.dict(os.environ, {"IMAGE_GEN_COOLDOWN_SECONDS": "0"}),
        patch.object(img_mod, "generate_image", AsyncMock(return_value=fake_gen_res)),
        patch.object(ai_mod, "router", SimpleNamespace(generate_chat_completion=_fake_router_with_tool)),
    ):
        run_coro(
            live_ai._run_ai_turn(
                target=fake_msg_target,
                user=owner_user,
                guild=guild,
                channel=ch,
                channel_id=ch.id,
                base_instruction="預設人設",
                context_messages=[{"role": "user", "content": "畫一張Q版貓咪"}],
                user_name="ImgUser",
                user_memory_text="畫一張Q版貓咪",
                prompt_summary="畫一張Q版貓咪",
                img_url=None,
                video_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1000,
                is_interaction=False,
                expected_memory_epoch=None,
            )
        )
    check(
        len(msg_replies) == 1
        and len(status_edits) == 1
        and "view" not in msg_replies[0]
        and "<a:loading:998877665544332211> 正在生成圖片「Q版小貓咪」" in (msg_replies[0].get("content") or "")
        and status_edits[0].get("content") is None
        and isinstance(status_edits[0].get("view"), discord.ui.LayoutView)
        and len(status_edits[0].get("attachments") or []) == 1
        and status_edits[0]["attachments"][0].fp.closed is True
        and (8881, True) in music_bumps,
        "@Bot 生圖時先發送一般訊息進度（<a:loading:...>），完成後原地清除 content 並編輯為成圖 Container",
    )

    # 進度已顯示後若後續回合回傳錯誤，會原地覆寫進度卡為錯誤提示而非殘留「正在生成圖片…」
    err_replies = []
    err_edits = []

    async def _err_msg_edit(**kw):
        err_edits.append(dict(kw))
        return SimpleNamespace(id=9991, guild=guild, channel=ch)

    async def _err_msg_reply(**kw):
        err_replies.append(dict(kw))
        return SimpleNamespace(id=9991, guild=guild, channel=ch, edit=_err_msg_edit)

    async def _fake_router_err(messages, **kw):
        await kw["tool_executor"]("generate_image", {"prompt": "chibi cat", "display_summary": "錯誤處理測試"})
        return (None, "服務暫時無法回應，請稍後再試", {"thinking_time": 1.0})

    def _safe_drop_task(coro):
        try:
            coro.close()
        except Exception:
            pass
        return SimpleNamespace(done=lambda: True)

    fake_err_target = SimpleNamespace(id=9900, guild=guild, channel=ch, author=owner_user, reply=_err_msg_reply)
    with (
        patch.dict(os.environ, {"IMAGE_GEN_COOLDOWN_SECONDS": "0"}),
        patch.object(img_mod, "generate_image", AsyncMock(return_value=fake_gen_res)),
        patch.object(ai_mod, "router", SimpleNamespace(generate_chat_completion=_fake_router_err)),
        patch.object(ai_mod.asyncio, "create_task", side_effect=_safe_drop_task),
    ):
        run_coro(
            live_ai._run_ai_turn(
                target=fake_err_target,
                user=owner_user,
                guild=guild,
                channel=ch,
                channel_id=ch.id,
                base_instruction="預設人設",
                context_messages=[{"role": "user", "content": "畫一張貓"}],
                user_name="ImgUser",
                user_memory_text="畫一張貓",
                prompt_summary="畫一張貓",
                img_url=None,
                video_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1000,
                is_interaction=False,
                expected_memory_epoch=None,
            )
        )
    check(
        len(err_replies) == 1
        and len(err_edits) == 1
        and "view" not in err_edits[0]
        and "服務暫時無法回應" in (err_edits[0].get("content") or ""),
        "顯示一般進度訊息後若後端失敗，原地編輯為錯誤訊息不留殘影",
    )

    # 13.9 全工具即時進度文案、脫敏與原地編輯／去重流程
    fmt_ws_web = ai_tools_mod.format_tool_status_message("web_search", {"query": "Python 3.14", "topic": "general"})
    fmt_ws_news = ai_tools_mod.format_tool_status_message("web_search", {"query": "半導體 Bearer SECRET_TOK", "topic": "news"})
    fmt_bus = ai_tools_mod.format_tool_status_message("get_external_info", {"service": "bus_eta", "city": "Taichung", "route": "131"})
    fmt_weather = ai_tools_mod.format_tool_status_message("get_external_info", {"service": "weather", "location": "臺北市"})
    fmt_tts = ai_tools_mod.format_tool_status_message("run_utility_command", {"command": "text_to_speech", "language": "zh-tw"})
    fmt_music = ai_tools_mod.format_tool_status_message("run_music_command", {"action": "play", "query": "告五人"})
    all_handler_msgs = [ai_tools_mod.format_tool_status_message(n, {}) for n in ai_tools_mod._TOOL_HANDLERS]
    check(
        fmt_ws_web.startswith(":loading: 正在搜尋網頁資料「Python 3.14」")
        and fmt_ws_news.startswith(":loading: 正在搜尋最新新聞")
        and "SECRET_TOK" not in fmt_ws_news
        and "[REDACTED]" in fmt_ws_news
        and fmt_bus.startswith(":loading: 正在查詢「Taichung 131」公車動態")
        and fmt_weather.startswith(":loading: 正在查詢「臺北市」即時氣象")
        and fmt_tts.startswith(":loading: 正在合成語音檔")
        and fmt_music.startswith(":loading: 正在搜尋並點播「告五人」")
        and all(isinstance(m, str) and m.startswith(":loading: ") for m in all_handler_msgs),
        "format_tool_status_message 全部 18 項工具一律以 :loading: 開頭並妥善脫敏參數內容",
    )

    import services.web_search as ws_mod_local
    non_img_events = []

    async def _cap_non_img(tname, info):
        non_img_events.append((tname, dict(info)))

    ctx_non_img = AIToolContext(bot=bot, user=regular, guild=guild, channel=ch, on_tool_status=_cap_non_img)
    with patch.object(ws_mod_local, "web_search", AsyncMock(return_value={"ok": True, "query": "OpenAI", "topic": "general", "engine": "ddgs", "count": 1, "results": []})):
        run_coro(execute_ai_tool(ctx_non_img, "web_search", {"query": "OpenAI"}))
    run_coro(execute_ai_tool(ctx_non_img, "nonexistent_tool", {}))
    check(
        len(non_img_events) == 1
        and non_img_events[0][0] == "web_search"
        and "OpenAI" in non_img_events[0][1]["text"],
        "execute_ai_tool 執行一般工具前觸發 on_tool_status，未知工具不觸發",
    )

    # AI._run_ai_turn 多工具連續呼叫：reply -> 相同文字去重不重編 -> 不同工具 edit 更新 -> 最終回答 edit -> 音樂面板置底
    multi_replies = []
    multi_edits = []

    async def _multi_edit(**kw):
        multi_edits.append(dict(kw))
        return SimpleNamespace(id=9101, guild=guild, channel=ch)

    async def _multi_reply(**kw):
        multi_replies.append(dict(kw))
        return SimpleNamespace(id=9101, guild=guild, channel=ch, edit=_multi_edit)

    async def _fake_router_multi_tools(messages, **kw):
        texec = kw["tool_executor"]
        await texec("web_search", {"query": "台北捷運"})
        await texec("web_search", {"query": "台北捷運"})  # 相同進度文字應去重
        await texec("get_external_info", {"service": "weather", "location": "臺北市"})  # 切換工具原地更新
        return (
            "查詢完畢：台北捷運正常營運、臺北市多雲！",
            None,
            {"model": "gemini-flash-lite-latest", "prompt_tokens": 15, "completion_tokens": 10, "total_tokens": 25, "thinking_time": 0.9},
        )

    fake_multi_target = SimpleNamespace(id=9100, guild=guild, channel=ch, author=owner_user, reply=_multi_reply)
    music_bumps.clear()
    with (
        patch.object(ws_mod_local, "web_search", AsyncMock(return_value={"ok": True, "query": "台北捷運", "topic": "general", "engine": "ddgs", "count": 1, "results": []})),
        patch.object(ai_mod, "router", SimpleNamespace(generate_chat_completion=_fake_router_multi_tools)),
    ):
        run_coro(
            live_ai._run_ai_turn(
                target=fake_multi_target,
                user=owner_user,
                guild=guild,
                channel=ch,
                channel_id=ch.id,
                base_instruction="預設人設",
                context_messages=[{"role": "user", "content": "查一下台北捷運和台北天氣"}],
                user_name="ImgUser",
                user_memory_text="查一下台北捷運和台北天氣",
                prompt_summary="查一下台北捷運和台北天氣",
                img_url=None,
                video_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1000,
                is_interaction=False,
                expected_memory_epoch=None,
            )
        )
    check(
        len(multi_replies) == 1
        and len(multi_edits) == 2
        and "view" not in multi_replies[0]
        and "<a:loading:998877665544332211> 正在搜尋網頁資料「台北捷運」" in (multi_replies[0].get("content") or "")
        and "view" not in multi_edits[0]
        and "<a:loading:998877665544332211> 正在查詢「臺北市」即時氣象" in (multi_edits[0].get("content") or "")
        and multi_edits[1].get("content") is None
        and any("查詢完畢：台北捷運正常營運" in t for t in _extract_view_texts(multi_edits[1]["view"]))
        and (9101, True) in music_bumps,
        "多工具呼叫先發一般訊息顯示 <a:loading:...> 搜尋進度、相同文案去重、換工具原地更新並最終切換成回覆 Container 與置底音樂面板",
    )

    # 13.10 擴大中文生圖口語句式覆蓋、生圖能力明確提示、純能力詢問不強制生圖與泛用 400 降級
    ext_pos_prompts = [
        "畫一隻貓",
        "畫隻貓咪",
        "生一張貓咪圖",
        "產一張圖",
        "做一張貓咪圖片",
        "生成貓咪圖片",
        "給我一張貓咪圖片",
        "幫我生成貓咪圖",
        "幫我畫一隻可愛的貓",
        "你能生圖嗎",
        "你有生圖功能嗎",
    ]
    ext_neg_prompts = [
        "這張截圖畫質很好耶",
        "這部動畫你推薦嗎",
        "最近有什麼好看的漫畫",
        "幫我畫個重點筆記",
        "給我一張表格整理差異",
        "幫我畫表格比較 Python 和 JavaScript",
        "給我畫個流程圖說明登入步驟",
    ]
    ext_pos_ok = all(
        "generate_image" in {s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild, prompt_text=p)}
        for p in ext_pos_prompts
    )
    ext_neg_ok = all(
        "generate_image" not in {s["function"]["name"] for s in get_ai_tool_schemas(ctx_guild, prompt_text=p)}
        for p in ext_neg_prompts
    )
    check(
        ext_pos_ok and ext_neg_ok,
        "擴大後生圖意圖精準涵蓋各式中文口語生圖請求，且不誤傷畫質／動畫／漫畫／畫表格／畫重點",
    )

    prompt_with_img = ai_tools_mod.build_caller_context_prompt(ctx_guild, has_tools=True, has_image_gen=True)
    prompt_no_img = ai_tools_mod.build_caller_context_prompt(ctx_guild, has_tools=True, has_image_gen=False)
    check(
        "具備真實 AI 生圖能力" in prompt_with_img and "具備真實 AI 生圖能力" not in prompt_no_img,
        "build_caller_context_prompt 在掛載 generate_image 時明確注入生圖能力宣告防止輕量模型拒答",
    )

    check(
        ai_tools_mod.is_pure_image_capability_question("你能生圖嗎？") is True
        and ai_tools_mod.is_pure_image_capability_question("你有生圖功能嗎") is True
        and ai_tools_mod.is_pure_image_capability_question("畫一隻可愛橘貓") is False
        and ai_tools_mod.is_pure_image_capability_question("你可以幫我畫一隻貓嗎") is False,
        "is_pure_image_capability_question 精準區分純詢問能力與具體生圖指令",
    )

    # 測試純能力詢問「你有生圖功能嗎」不傳 first_round_tool_choice='required'，同時注入規則 5
    cap_calls = []

    async def _fake_cap_turn(messages, **kw):
        cap_calls.append(dict(kw))
        return ("可以！我有內建 AI 生圖工具～", None, {"model": "gemini-flash-lite-latest", "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "thinking_time": 0.4})

    cap_target = SimpleNamespace(id=9200, guild=guild, channel=ch, author=owner_user, reply=AsyncMock(return_value=SimpleNamespace(id=9201, guild=guild, channel=ch)))
    with patch.object(ai_mod, "router", SimpleNamespace(generate_chat_completion=_fake_cap_turn)):
        run_coro(
            live_ai._run_ai_turn(
                target=cap_target,
                user=owner_user,
                guild=guild,
                channel=ch,
                channel_id=ch.id,
                base_instruction="預設人設",
                context_messages=[{"role": "user", "content": "你有生圖功能嗎"}],
                user_name="ImgUser",
                user_memory_text="你有生圖功能嗎",
                prompt_summary="你有生圖功能嗎",
                img_url=None,
                video_url=None,
                preferred_provider_id=None,
                preferred_model=None,
                temperature=0.7,
                max_tokens=1000,
                is_interaction=False,
                expected_memory_epoch=None,
            )
        )
    check(
        len(cap_calls) == 1
        and "first_round_tool_choice" not in cap_calls[0]
        and "具備真實 AI 生圖能力" in cap_calls[0]["system_instruction"],
        "純詢問生圖能力時掛載能力提示而不強制 required 亂畫圖",
    )

    # 測試泛用 HTTP 400 (訊息未帶 tool/required 關鍵字) 時，required 仍優先降級為 auto 並保留 tools
    generic_400_seen = []

    async def _fake_create_generic_400(**kwargs):
        generic_400_seen.append(dict(kwargs))
        if len(generic_400_seen) == 1:
            raise _RequiredErr400("Invalid argument")
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="",
                        tool_calls=[
                            SimpleNamespace(
                                id="tc_img_gen400",
                                type="function",
                                function=SimpleNamespace(name="generate_image", arguments='{"prompt":"orange cat"}'),
                            )
                        ],
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )

    fake_client_g400 = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_fake_create_generic_400)))
    with patch.object(gem_tc, "get_client", return_value=fake_client_g400), patch.object(asyncio, "timeout", _NoopAsyncTimeout):
        _, st_g400 = run_coro(
            r_tc._execute_single_target(
                gem_tc,
                "gemini-3.5-flash-lite",
                [{"role": "user", "content": "畫一隻貓"}],
                0.7,
                500,
                False,
                tools=[s_img],
                tool_choice="required",
            )
        )
    check(
        len(generic_400_seen) == 2
        and generic_400_seen[0].get("tool_choice") == "required"
        and generic_400_seen[1].get("tool_choice") == "auto"
        and "tools" in generic_400_seen[1]
        and len(st_g400.get("tool_calls") or []) == 1,
        "遇泛用 HTTP 400 ('Invalid argument') 時 tool_choice='required' 仍優先降級為 'auto' 並保留 tools 重試",
    )

    # 13.11 送出進度後立即停止 typing() 且全部 AI 回覆／進度／錯誤皆關閉標註通知 (AllowedMentions.none())
    no_mentions_dict = discord.AllowedMentions.none().to_dict()
    all_am_ok = all(
        getattr(payload.get("allowed_mentions"), "to_dict", lambda: None)() == no_mentions_dict
        for payload in (
            inter_edits
            + msg_replies
            + status_edits
            + err_edits
        )
    )
    check(
        all_am_ok,
        "AI 進度訊息、最終 Components V2 回覆與錯誤訊息皆附帶 AllowedMentions.none() 關閉用戶／身分組通知",
    )

    typing_events = []
    exited_before_finish = []

    class _FakeTypingCM:
        async def __aenter__(self):
            typing_events.append("enter")
            return self

        async def __aexit__(self, exc_type, exc, tb):
            typing_events.append("exit")
            return False

    typing_msg_replies = []

    async def _typing_edit(**kw):
        return SimpleNamespace(id=9301, guild=guild, channel=ch)

    async def _typing_reply(**kw):
        typing_msg_replies.append(dict(kw))
        return SimpleNamespace(id=9301, guild=guild, channel=ch, edit=_typing_edit)

    async def _fake_router_typing(messages, **kw):
        await kw["tool_executor"]("web_search", {"query": "test typing stop"})
        exited_before_finish.append("exit" in typing_events)
        return (
            "搜尋完成！",
            None,
            {"model": "gemini-flash-lite-latest", "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "thinking_time": 0.3},
        )

    typing_ch = make_fake_channel(105, "ai-typing", guild)
    typing_ch.typing = lambda: _FakeTypingCM()
    typing_msg = SimpleNamespace(
        id=9300,
        author=owner_user,
        guild=guild,
        channel=typing_ch,
        content=f"<@{live_bot.user.id}> 搜尋一下 test typing stop",
        clean_content="搜尋一下 test typing stop",
        mentions=[live_bot.user],
        attachments=[],
        reference=None,
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        reply=_typing_reply,
    )
    typing_ai = ai_mod.AI.__new__(ai_mod.AI)
    typing_ai.bot = live_bot
    typing_ai._emoji_manager = loading_emoji_mgr
    typing_ai._get_emoji_manager = lambda: loading_emoji_mgr
    typing_ai._format_ai_footer = lambda stats: "Tokens: 15 | test | 0.30s"
    typing_ai._sent_ai_message_ids = deque(maxlen=500)
    typing_ai._ai_message_ids = deque(maxlen=500)
    typing_ai._channel_locks = {}
    typing_ai._channel_pending_counts = {}
    typing_ai._channel_slots_max = 5
    typing_ai._get_guild_cfg = lambda gid: {
        "is_enabled": True,
        "model": "auto",
        "system_instruction": "預設人設",
        "ai_channel_id": None,
        "temperature": 0.7,
        "max_tokens": 1000,
    }
    typing_ai._build_context_history = lambda **kw: []

    with (
        patch.object(ai_mod, "is_guild_ai_authorized", return_value=True),
        patch.object(ws_mod_local, "web_search", AsyncMock(return_value={"ok": True, "query": "test typing stop", "topic": "general", "engine": "ddgs", "count": 1, "results": []})),
        patch.object(ai_mod, "router", SimpleNamespace(generate_chat_completion=_fake_router_typing)),
    ):
        run_coro(typing_ai.on_message(typing_msg))

    check(
        typing_events == ["enter", "exit"]
        and exited_before_finish == [True]
        and len(typing_msg_replies) == 1
        and typing_msg_replies[0].get("allowed_mentions").to_dict() == no_mentions_dict,
        "on_message 送出工具進度後立即停止 channel.typing() 背景輸入指示且不重複呼叫",
    )


def test_use_container_setting_and_plain_mode():
    print("\n--- [14] AI 回覆格式切換 (use_container 資料庫遷移、/ai 臨時覆蓋與純文字模式) ---")
    import sqlite3
    import shutil
    import tempfile
    import cogs.database as db_mod
    import cogs.ai as ai_mod

    # 14.1 暫存 SQLite 資料庫舊版 ai_settings 缺欄遷移與 CRUD（不碰觸真實 bot_database.db）
    tmp_dir = tempfile.mkdtemp(prefix="ai_container_test_")
    tmp_db_path = os.path.join(tmp_dir, "test_ai_container.db")
    try:
        conn = sqlite3.connect(tmp_db_path)
        conn.execute("""
            CREATE TABLE ai_settings (
                guild_id TEXT PRIMARY KEY,
                is_enabled INTEGER NOT NULL DEFAULT 1,
                model TEXT NOT NULL DEFAULT 'openrouter/auto',
                instruction TEXT,
                channel_id INTEGER,
                temperature REAL NOT NULL DEFAULT 0.7,
                max_tokens INTEGER NOT NULL DEFAULT 3000
            );
        """)
        conn.execute(
            "INSERT INTO ai_settings (guild_id, is_enabled, model) VALUES (?, ?, ?)",
            ("888001", 1, "gemini-3.5-flash-lite"),
        )
        conn.commit()
        conn.close()

        with (
            patch.object(db_mod, "DB_FILE", tmp_db_path),
            patch.object(db_mod, "_db_initialized", False),
            patch.object(db_mod, "_wal_initialized", False),
        ):
            db_mod.init_db()
            migrated_cfg = db_mod.get_guild_ai_settings("888001")
            default_new_cfg = db_mod.get_guild_ai_settings("888002")
            db_mod.save_guild_ai_settings(
                "888001",
                {
                    "is_enabled": True,
                    "model": "gemini-3.5-flash-lite",
                    "instruction": "測試人設",
                    "channel_id": None,
                    "temperature": 0.6,
                    "max_tokens": 2000,
                    "use_container": False,
                },
            )
            saved_cfg = db_mod.get_guild_ai_settings("888001")
            all_loaded = db_mod.load_ai_settings()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    check(
        migrated_cfg.get("use_container") is True
        and default_new_cfg.get("use_container") is True
        and saved_cfg.get("use_container") is False
        and all_loaded.get("888001", {}).get("use_container") is False,
        "舊版 ai_settings 表平滑遷移補上 use_container 欄位並正確讀寫 True/False",
    )

    # 14.2 _send_ai_response_chunks(use_container=False) 純文字送出、分段、附件關閉、原地編輯與置底通知
    bot = make_fake_bot()
    guild = make_fake_guild(guild_id=44401)
    ch = make_fake_channel(44402, "general", guild)
    role = FakeRole(2, "Member", 1, guild)
    member = make_fake_member(44403, "PlainUser", guild, role, perms=make_perms(view_channel=True))
    music_bumps = []
    fake_music = SimpleNamespace(notify_panel_bump_message=lambda msg, allow_self_bot=False: music_bumps.append((msg.id, allow_self_bot)))
    bot.get_cog = lambda name: fake_music if name == "Music" else None

    cog = ai_mod.AI.__new__(ai_mod.AI)
    cog.bot = bot
    cog._sent_ai_message_ids = deque(maxlen=500)
    cog._ai_message_ids = deque(maxlen=500)
    cog._channel_locks = {}
    cog._channel_pending_counts = {}
    cog._channel_slots_max = 5

    plain_edits = []
    plain_sends = []

    async def _plain_edit(**kw):
        plain_edits.append(dict(kw))
        return SimpleNamespace(id=70101, guild=guild, channel=ch)

    async def _plain_ch_send(content=None, **kw):
        plain_sends.append({"content": content, **kw})
        return SimpleNamespace(id=70102, guild=guild, channel=ch)

    ch.send = _plain_ch_send
    status_msg = SimpleNamespace(id=70101, guild=guild, channel=ch, edit=_plain_edit)
    msg_target = SimpleNamespace(id=70100, guild=guild, channel=ch, author=member)
    long_text = ("這是一段很長的測試回答。\n" * 220) + "[[TABLE_IMAGE:tbl.png]]\n結尾重點。"
    img_fp = io.BytesIO(b"\x89PNG\r\n\x1a\nFAKEPNG")
    img_file = discord.File(img_fp, filename="tbl.png")
    no_mentions_dict = discord.AllowedMentions.none().to_dict()

    run_coro(
        cog._send_ai_response_chunks(
            target=msg_target,
            clean_response=long_text,
            footer_text="Tokens: 120 (In 80 / Out 40) | gemini-3.5-flash-lite | 0.90s",
            files=[img_file],
            is_interaction=False,
            existing_status_message=status_msg,
            use_container=False,
        )
    )
    all_plain_contents = [p.get("content") or "" for p in plain_edits + plain_sends]
    check(
        len(plain_edits) == 1
        and len(plain_sends) >= 1
        and "view" not in plain_edits[0]
        and "embed" not in plain_edits[0]
        and "[[TABLE_IMAGE:" not in "".join(all_plain_contents)
        and all(len(c) <= 2000 for c in all_plain_contents)
        and "-# Tokens: 120" in all_plain_contents[-1]
        and len(plain_edits[0].get("attachments") or []) == 1
        and img_fp.closed is True
        and plain_edits[0].get("allowed_mentions").to_dict() == no_mentions_dict
        and (70101, True) in music_bumps
        and (70102, True) in music_bumps,
        "停用 Container 時正確以純文字分段、去除圖片標記、附加附件、原地編輯進度、關閉通知並觸發音樂置底",
    )

    # 14.3 重啟後未快取 ID 仍可透過純文字 Footer 識別為 AI 訊息
    plain_restart_msg = SimpleNamespace(
        id=987654321,
        author=SimpleNamespace(id=bot.user.id),
        guild=guild,
        channel=ch,
        content="純文字回答內容\n\n-# Tokens: 100 (In 80 / Out 20) | gemini-flash-lite-latest | 0.50s",
        components=[],
        embeds=[],
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        interaction_metadata=None,
    )
    check(
        cog._is_ai_generated_message(plain_restart_msg) is True,
        "_is_ai_generated_message 可於重啟後透過純文字訊息尾端 -# Tokens 統計列正確識別 AI 訊息",
    )

    # 14.4 /ai 臨時 use_container 覆蓋 vs 留空跟隨伺服器設定，及 on_message 跟隨伺服器設定
    captured_turn_uc = []

    async def _cap_run_turn(**kw):
        captured_turn_uc.append((kw.get("is_interaction"), kw.get("use_container")))

    cog._run_ai_turn = _cap_run_turn
    cog._emoji_manager = SimpleNamespace(get_emojis=AsyncMock(return_value=[]), build_prompt_section=lambda e: "")
    cog._get_emoji_manager = lambda: cog._emoji_manager
    cog._build_context_history = lambda **kw: []
    cog._get_guild_cfg = lambda gid: {
        "is_enabled": True,
        "model": "auto",
        "system_instruction": "預設人設",
        "channel_id": None,
        "temperature": 0.7,
        "max_tokens": 1000,
        "use_container": True,
    }
    inter_override = make_fake_interaction(member, guild, ch, bot)
    with patch.object(ai_mod, "is_guild_ai_authorized", return_value=True):
        # 伺服器為 True，/ai 臨時覆蓋為 False
        run_coro(cog.ai_command.callback(cog, inter_override, "hi", use_container=False))
        # 伺服器為 True，/ai 留空 None -> 跟隨伺服器 True
        inter_follow = make_fake_interaction(member, guild, ch, bot)
        run_coro(cog.ai_command.callback(cog, inter_follow, "hi", use_container=None))
        # 伺服器改為 False，/ai 臨時覆蓋為 True；on_message 則跟隨伺服器 False
        cog._get_guild_cfg = lambda gid: {
            "is_enabled": True,
            "model": "auto",
            "system_instruction": "預設人設",
            "channel_id": None,
            "temperature": 0.7,
            "max_tokens": 1000,
            "use_container": False,
        }
        inter_override_true = make_fake_interaction(member, guild, ch, bot)
        run_coro(cog.ai_command.callback(cog, inter_override_true, "hi", use_container=True))

        msg_ch = make_fake_channel(44409, "ai-chat", guild)
        msg_ch.typing = lambda: SimpleNamespace(
            __aenter__=AsyncMock(return_value=None),
            __aexit__=AsyncMock(return_value=False),
        )
        fake_mention_msg = SimpleNamespace(
            id=70200,
            author=member,
            guild=guild,
            channel=msg_ch,
            content=f"<@{bot.user.id}> 你好",
            clean_content="你好",
            mentions=[bot.user],
            attachments=[],
            reference=None,
            flags=SimpleNamespace(forwarded=False),
            message_snapshots=[],
        )
        run_coro(cog.on_message(fake_mention_msg))

    check(
        captured_turn_uc == [
            (True, False),
            (True, True),
            (True, True),
            (False, False),
        ],
        "/ai 可單次臨時覆蓋 use_container（留空跟隨伺服器），@機器人則一律依伺服器設定決定",
    )


def main():
    test_application_emojis_and_bot_steal()
    test_llm_router_tool_calling()
    test_tools_permission_and_security_matrix()
    test_ai_cog_end_to_end()
    test_scheme1_permission_and_intent_pruning()
    test_scheme3_terminal_round_and_router_drop()
    test_scheme4_memory_context_and_ai_turn_wiring()
    test_lavalink_node_status_and_intent_routing()
    test_taiwan_bus_query_and_ai_tool_wiring()
    test_free_web_search_service_and_ai_tool()
    test_ai_deprecation_guard_memory_epoch_and_router_stability()
    test_ai_sticky_bump_and_memory_optimizations()
    test_image_generation_service_and_ai_tool()
    test_use_container_setting_and_plain_mode()

    total = len(PASS) + len(FAIL)
    print(f"\n共 {total} 項測試：{len(PASS)} 通過，{len(FAIL)} 失敗")
    if FAIL:
        print("失敗項目：", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
