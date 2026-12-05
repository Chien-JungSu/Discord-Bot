"""音樂控制面板按鈕專屬表情符號。

命名規則：所有按鈕圖示一律以 `music_btn_<動作>` 命名（例如 `music_btn_pause`），
圖檔放在 `static/emojis/music/<名稱>.png`，由 `tools/gen_music_button_icons.py` 產生。

Bot 啟動後由 `sync_music_emojis()` 比對機器人的應用程式表情符號：
缺少的圖示自動上傳，已存在的直接沿用。同步完成前或同步失敗時，
`button_emoji()` 會退回原本的 Unicode 表情符號，按鈕永遠有圖示可顯示。

若要更換圖示：重新產生 PNG 後，到 Discord Developer Portal 刪除舊的同名表情符號，
重啟 Bot 即會重新上傳。
"""

from __future__ import annotations

import inspect
import os
from typing import Any

import discord

EMOJI_PREFIX = "music_btn_"

ICON_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "static", "emojis", "music",
)

# 動作代號 -> 同步失敗時的 Unicode 備援
FALLBACK_EMOJIS: dict[str, str] = {
    "play": "▶️",
    "pause": "⏸️",
    "rewind": "⏪",
    "forward": "⏩",
    "skip": "⏭️",
    "stop": "⏹️",
    "vol_down": "🔉",
    "vol_up": "🔊",
    "loop": "🔁",
    "loop_one": "🔂",
    "shuffle": "🔀",
    "switch_node": "🔄",
}

_resolved: dict[str, discord.PartialEmoji] = {}


def emoji_name(key: str) -> str:
    """回傳動作代號對應的應用程式表情符號名稱。"""
    return f"{EMOJI_PREFIX}{key}"


def icon_path(key: str) -> str:
    return os.path.join(ICON_DIR, f"{emoji_name(key)}.png")


def button_emoji(key: str) -> discord.PartialEmoji | str:
    """取得按鈕要顯示的表情符號：已同步則為專屬表情符號，否則為 Unicode 備援。"""
    return _resolved.get(key) or FALLBACK_EMOJIS[key]


def reset_cache() -> None:
    """清除已解析的專屬表情符號（測試用）。"""
    _resolved.clear()


async def sync_music_emojis(bot: Any) -> int:
    """確保所有按鈕圖示都已上傳為應用程式表情符號，回傳可用的專屬表情符號數量。

    任何錯誤都只影響圖示顯示（自動退回 Unicode），因此由呼叫端記錄即可，不會中斷播放功能。
    """
    fetch_fn = getattr(bot, "fetch_application_emojis", None)
    if not callable(fetch_fn):
        return 0
    existing = fetch_fn()
    if inspect.isawaitable(existing):
        existing = await existing
    by_name = {getattr(e, "name", None): e for e in (existing or [])}

    for key in FALLBACK_EMOJIS:
        name = emoji_name(key)
        emoji = by_name.get(name)
        if emoji is None:
            path = icon_path(key)
            if not os.path.isfile(path):
                continue
            with open(path, "rb") as fp:
                image = fp.read()
            emoji = await bot.create_application_emoji(name=name, image=image)
        _resolved[key] = discord.PartialEmoji(
            name=emoji.name, id=emoji.id, animated=bool(getattr(emoji, "animated", False))
        )
    return len(_resolved)
