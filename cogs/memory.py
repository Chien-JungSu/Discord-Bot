from __future__ import annotations

import collections
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class ConversationTurn:
    role: str  # 'user' 或 'assistant'
    author_name: str
    content: str
    timestamp: float = 0.0


class ChannelConversationMemoryManager:
    """維護每個文字頻道或討論串 (Thread) 的最近 15 則滑動視窗對話記憶與專屬人設。"""

    def __init__(self, max_history: int = 15):
        self.max_history = max_history
        self._histories: Dict[int, collections.deque[ConversationTurn]] = {}
        self._personas: Dict[int, str] = {}  # 頻道專屬自訂人設覆蓋
        self._epochs: Dict[int, int] = {}  # 每頻道單調遞增記憶版本計數器（清空時遞增）

    def _get_deque(self, channel_id: int) -> collections.deque[ConversationTurn]:
        if channel_id not in self._histories:
            self._histories[channel_id] = collections.deque(maxlen=self.max_history)
        return self._histories[channel_id]

    def add_user_message(self, channel_id: int, author_name: str, content: str) -> None:
        """紀錄發問者訊息，標註發言者名稱以利群聊上下文辨別。"""
        if not content.strip():
            return
        q = self._get_deque(channel_id)
        q.append(
            ConversationTurn(
                role="user",
                author_name=author_name.strip() or "User",
                content=content.strip(),
                timestamp=time.time(),
            )
        )

    def add_assistant_message(self, channel_id: int, content: str) -> None:
        """紀錄 AI 回覆訊息。"""
        if not content.strip():
            return
        q = self._get_deque(channel_id)
        q.append(
            ConversationTurn(
                role="assistant",
                author_name="AI",
                content=content.strip(),
                timestamp=time.time(),
            )
        )

    def get_context_messages(
        self,
        channel_id: int,
        *,
        max_turns: Optional[int] = None,
        max_chars_per_turn: Optional[int] = None,
    ) -> List[Dict[str, str]]:
        """組裝提供給 LLM 的歷史上下文列表。群聊使用者訊息會格式化為 `[姓名]: 內容`。

        Args:
            channel_id: 目標文字頻道或討論串 ID。
            max_turns: 僅保留最新 N 則對話紀錄；為 `None` 時回傳全部已儲存紀錄。
            max_chars_per_turn: 單則訊息內容字數上限（不含 `[姓名]: ` 前綴）；超過時截斷並加上 `…`。
        """
        q = self._get_deque(channel_id)
        if max_turns is None:
            turns = list(q)
        elif max_turns > 0:
            turns = list(q)[-max_turns:]
        else:
            turns = []

        formatted: List[Dict[str, str]] = []
        for turn in turns:
            content = turn.content
            if (
                max_chars_per_turn is not None
                and max_chars_per_turn > 0
                and len(content) > max_chars_per_turn
            ):
                content = content[:max_chars_per_turn].rstrip() + "…"
            if turn.role == "user":
                formatted.append({
                    "role": "user",
                    "content": f"[{turn.author_name}]: {content}",
                })
            else:
                formatted.append({
                    "role": "assistant",
                    "content": content,
                })
        return formatted

    def get_channel_epoch(self, channel_id: int) -> int:
        """取得指定頻道目前的記憶版本計數器（每次清除頻道記憶時遞增）。"""
        epochs = getattr(self, "_epochs", None)
        if epochs is None:
            return 0
        return epochs.get(channel_id, 0)

    def commit_turn(
        self,
        channel_id: int,
        author_name: str,
        user_content: str,
        assistant_content: str,
        *,
        expected_epoch: Optional[int] = None,
    ) -> bool:
        """原子寫入單輪使用者提問與 AI 回覆至頻道記憶。

        若指定 `expected_epoch` 且與當前頻道記憶版本不符（代表執行期間曾被清除記憶），
        則略過寫入並回傳 `False`，避免過期對話回寫污染已清空的頻道記憶。
        """
        if expected_epoch is not None and self.get_channel_epoch(channel_id) != expected_epoch:
            return False
        self.add_user_message(channel_id, author_name, user_content)
        self.add_assistant_message(channel_id, assistant_content)
        return True

    def clear_channel(self, channel_id: int) -> int:
        """清除該頻道的對話歷史記憶並遞增版本計數器，回傳被清除的訊息數量。"""
        epochs = getattr(self, "_epochs", None)
        if epochs is None:
            epochs = {}
            self._epochs = epochs
        epochs[channel_id] = epochs.get(channel_id, 0) + 1
        if channel_id in self._histories:
            count = len(self._histories[channel_id])
            self._histories[channel_id].clear()
            return count
        return 0

    def set_channel_persona(self, channel_id: int, persona: str) -> None:
        """設定頻道專屬人設 (System Prompt)。"""
        if persona and persona.strip():
            self._personas[channel_id] = persona.strip()
        else:
            self._personas.pop(channel_id, None)

    def get_channel_persona(self, channel_id: int, fallback_default: str = "") -> str:
        """取得頻道專屬人設，若無則回退預設。"""
        return self._personas.get(channel_id) or fallback_default

    def reset_channel_persona(self, channel_id: int) -> bool:
        """重設頻道專屬人設回伺服器預設值。"""
        if channel_id in self._personas:
            del self._personas[channel_id]
            return True
        return False


# 全域單例對話記憶體實例
memory_manager = ChannelConversationMemoryManager(max_history=15)

