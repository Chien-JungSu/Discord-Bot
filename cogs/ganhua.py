from __future__ import annotations

import importlib
import json
import os
import re
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import cogs.ganhua_engine as _engine_mod

try:
    _engine_mod = importlib.reload(_engine_mod)
except Exception:
    pass

from cogs.ganhua_engine import LightweightGanhuaEngine, clean_input_text
from cogs.sanitize import redact_secrets
from cogs.tls import create_verified_ssl_context

# 保留相容別名供外部或測試直接呼叫
clean_message_content = clean_input_text

GANHUA_PRIMARY_MODEL = "gemini-3.5-flash-lite"
GANHUA_FALLBACK_MODEL = "z-ai/glm-5.3-flash"
GANHUA_MAX_REPLY_LENGTH = 1900
REPLY_TRIGGER_COMMANDS = frozenset({"/幹話", "/ganhua"})

GANHUA_LLM_TARGETS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "gemini",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "env_keys": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "model": GANHUA_PRIMARY_MODEL,
        "extra_params": {"reasoning_effort": "minimal"},
    },
    {
        "id": "nvidia",
        "url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "env_keys": ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"),
        "model": GANHUA_FALLBACK_MODEL,
        "extra_params": {},
    },
)

GANHUA_SYSTEM_PROMPT = (
    "你是一位擅長台灣網路用語與日常幽默吐槽的幹話產生器。\n"
    "請根據使用者提供的「對象訊息」，發想 1 句符合該訊息語境、有梗好笑又道地的繁體中文台灣幹話回覆（最多 1 到 2 句），"
    "並同時自行填入 3 到 8 個與該話題高度相關的中文或常見簡稱關鍵字，供後續幹話資料庫比對使用。\n\n"
    "【嚴格輸出格式】\n"
    "你必須只輸出一個合法的純 JSON 物件，嚴禁加上 Markdown 程式碼區塊（```）、前言、解釋或任何多餘文字：\n"
    '{"keywords": ["關鍵字1", "關鍵字2", "關鍵字3"], "reply": "純幹話回覆內容"}\n\n'
    "【欄位規則】\n"
    "1. keywords：非空字串陣列，填入 3~8 個貼近對象訊息主題的關鍵字（不可留空）。\n"
    "2. reply：只放純幹話內容本身；不要重複對象訊息、不要加動作或狀態前綴、不要出現 JSON 或關鍵字標籤。\n"
    "3. 語氣保持幽默吐槽與友善，不可包含仇恨言論、歧視或惡意人身攻擊。"
)

_THINK_BLOCK_RE = re.compile(
    r"<(think|thought|thinking|reasoning)(?:\s[^>]*)?>[\s\S]*?</\1>",
    flags=re.IGNORECASE,
)
_UNCLOSED_THINK_RE = re.compile(
    r"<(think|thought|thinking|reasoning)(?:\s[^>]*)?>[\s\S]*$",
    flags=re.IGNORECASE,
)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*([\s\S]*?)\s*```$", flags=re.IGNORECASE)


def parse_generated_ganhua_payload(raw_text: str) -> Optional[Tuple[List[str], str]]:
    """解析 AI 回傳的幹話 JSON，驗證並清理 (keywords, reply)；格式不符時回傳 None。"""
    if not raw_text or not isinstance(raw_text, str):
        return None

    cleaned = _THINK_BLOCK_RE.sub("", raw_text)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned).strip()
    if not cleaned:
        return None

    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            return None

    if not isinstance(parsed, dict):
        return None

    raw_reply = parsed.get("reply")
    reply_text = raw_reply.strip() if isinstance(raw_reply, str) else ""
    if not reply_text:
        raw_replies = parsed.get("replies")
        if isinstance(raw_replies, list):
            for candidate in raw_replies:
                if isinstance(candidate, str) and candidate.strip():
                    reply_text = candidate.strip()
                    break
    if not reply_text:
        return None

    if len(reply_text) > GANHUA_MAX_REPLY_LENGTH:
        reply_text = reply_text[:GANHUA_MAX_REPLY_LENGTH].rstrip()

    raw_keywords = parsed.get("keywords")
    kw_candidates: List[str] = []
    if isinstance(raw_keywords, list):
        kw_candidates = [str(item).strip() for item in raw_keywords]
    elif isinstance(raw_keywords, str):
        kw_candidates = [part.strip() for part in re.split(r"[,，、\n]+", raw_keywords)]
    else:
        return None

    keywords: List[str] = []
    seen_lower: set[str] = set()
    for kw in kw_candidates:
        if not kw or len(kw) > 40:
            continue
        kw_lower = kw.lower()
        if kw_lower in seen_lower:
            continue
        seen_lower.add(kw_lower)
        keywords.append(kw)
        if len(keywords) >= 12:
            break

    if not keywords:
        return None

    return keywords, reply_text


def build_ganhua_embed(
    question: str,
    reply_text: str,
    author: Optional[discord.abc.User] = None,
) -> discord.Embed:
    """建立簡潔有質感的台灣幹話回覆 Discord Embed（含提問者問題與幹話回覆）。"""
    safe_question = question if len(question) <= 900 else f"{question[:897]}..."
    safe_reply = reply_text if len(reply_text) <= 1000 else f"{reply_text[:997]}..."

    embed = discord.Embed(
        title="🗣️ 台灣幹話產生器",
        color=discord.Color.orange(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name="💬 提問／話題",
        value=f"> {safe_question}",
        inline=False,
    )
    embed.add_field(
        name="🔥 幹話吐槽",
        value=safe_reply,
        inline=False,
    )

    if author is not None:
        display_name = getattr(author, "display_name", None) or getattr(author, "name", "使用者")
        avatar = getattr(author, "display_avatar", None)
        icon_url = getattr(avatar, "url", None) if avatar is not None else None
        embed.set_footer(text=f"由 {display_name} 發起吐槽", icon_url=icon_url)
    else:
        embed.set_footer(text="輕量級字元 TF-IDF 台灣幹話引擎")

    return embed


class Ganhua(commands.Cog):
    """輕量級台灣幹話產生器 Cog：支援 /幹話、/ganhua 與「用幹話回覆」右鍵選單。"""

    def __init__(
        self,
        bot: commands.Bot,
        engine: Optional[LightweightGanhuaEngine] = None,
    ) -> None:
        self.bot: commands.Bot = bot
        self.engine: LightweightGanhuaEngine = engine or LightweightGanhuaEngine(data_path="memes_data.json")
        self._http_session: Optional[aiohttp.ClientSession] = None

        # 註冊訊息右鍵選單指令：用幹話回覆
        self.ctx_menu: app_commands.ContextMenu = app_commands.ContextMenu(
            name="用幹話回覆",
            callback=self.ganhua_context_menu,
        )
        self.bot.tree.add_command(self.ctx_menu)

    async def cog_unload(self) -> None:
        """卸載模組時移除右鍵選單並關閉 HTTP 連線池，避免重載時重複註冊或洩漏連線。"""
        self.bot.tree.remove_command(self.ctx_menu.name, type=self.ctx_menu.type)
        if self._http_session is not None and not self._http_session.closed:
            await self._http_session.close()
        self._http_session = None

    async def _get_http_session(self) -> aiohttp.ClientSession:
        """懶載入建立具備 TLS 驗證的 aiohttp ClientSession。"""
        if self._http_session is None or self._http_session.closed:
            connector = aiohttp.TCPConnector(ssl=create_verified_ssl_context())
            timeout = aiohttp.ClientTimeout(total=20.0)
            self._http_session = aiohttp.ClientSession(connector=connector, timeout=timeout)
        return self._http_session

    async def _post_llm_chat(
        self,
        url: str,
        api_key: str,
        payload: Dict[str, Any],
    ) -> Tuple[int, str]:
        """發送請求至 OpenAI 相容 Chat Completions 端點，回傳 (HTTP 狀態碼, 回應本文)。"""
        session = await self._get_http_session()
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        async with session.post(url, headers=headers, json=payload) as resp:
            return resp.status, await resp.text()

    @staticmethod
    def _get_target_api_key(env_keys: Tuple[str, ...]) -> str:
        """從環境變數依序取得目標供應商的可用 API Key。"""
        for env_name in env_keys:
            val = os.getenv(env_name, "").strip()
            if val:
                return val
        return ""

    async def _generate_ganhua_via_llm(
        self,
        target_message: str,
    ) -> Optional[Tuple[List[str], str]]:
        """依序透過高速免費模型（gemini-3.5-flash-lite → z-ai/glm-5.3-flash）生成幹話與關鍵字。"""
        configured_targets: List[Tuple[Dict[str, Any], str]] = []
        for target in GANHUA_LLM_TARGETS:
            api_key = self._get_target_api_key(tuple(target.get("env_keys") or ()))
            if api_key:
                configured_targets.append((target, api_key))

        if not configured_targets:
            print(
                "⚠️ [ganhua] 未設定 GEMINI_API_KEY 或 NVIDIA_API_KEY，改以保底幹話回覆。",
                file=sys.stderr,
            )
            return None

        base_messages = [
            {"role": "system", "content": GANHUA_SYSTEM_PROMPT},
            {"role": "user", "content": f"對象訊息：{target_message}"},
        ]

        for target, api_key in configured_targets:
            model_name = str(target["model"])
            url = str(target["url"])
            payload: Dict[str, Any] = {
                "model": model_name,
                "messages": base_messages,
                "temperature": 0.85,
                "max_tokens": 300,
                "response_format": {"type": "json_object"},
            }
            extra_params = target.get("extra_params")
            if isinstance(extra_params, dict):
                payload.update(extra_params)

            try:
                status, body_text = await self._post_llm_chat(url, api_key, payload)
                if status == 400:
                    lower_body = body_text.lower()
                    downgraded = dict(payload)
                    changed = False
                    if "response_format" in downgraded and "response_format" in lower_body:
                        downgraded.pop("response_format", None)
                        changed = True
                    if "reasoning_effort" in downgraded and any(
                        kw in lower_body for kw in ("reasoning_effort", "reasoning", "thinking")
                    ):
                        downgraded.pop("reasoning_effort", None)
                        changed = True
                    if changed:
                        status, body_text = await self._post_llm_chat(url, api_key, downgraded)
            except Exception as exc:
                print(
                    f"⚠️ [ganhua] 呼叫 {model_name} 失敗: {redact_secrets(str(exc))}",
                    file=sys.stderr,
                )
                continue

            if status != 200:
                safe_body = redact_secrets(body_text[:300])
                print(
                    f"⚠️ [ganhua] {model_name} 回傳異常 HTTP {status}: {safe_body}",
                    file=sys.stderr,
                )
                continue

            try:
                resp_json = json.loads(body_text)
                choices = resp_json.get("choices") or []
                message_obj = choices[0].get("message") if choices else None
                raw_content = message_obj.get("content") if isinstance(message_obj, dict) else None
            except Exception as exc:
                print(
                    f"⚠️ [ganhua] 解析 {model_name} 回應 JSON 失敗: {redact_secrets(str(exc))}",
                    file=sys.stderr,
                )
                continue

            if isinstance(raw_content, list):
                parts: List[str] = []
                for part in raw_content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        parts.append(part["text"])
                    elif isinstance(part, str):
                        parts.append(part)
                content_str = "".join(parts)
            elif isinstance(raw_content, str):
                content_str = raw_content
            else:
                content_str = ""

            parsed = parse_generated_ganhua_payload(content_str)
            if parsed is not None:
                return parsed

            print(
                f"⚠️ [ganhua] {model_name} 未回傳符合格式的 JSON，嘗試下一個備援模型。",
                file=sys.stderr,
            )

        return None

    async def _report_unexpected_error(
        self,
        exc: Exception,
        interaction: Optional[discord.Interaction],
        extra_info: str,
    ) -> None:
        """脫敏印出錯誤堆疊並通知機器人擁有者。"""
        safe_err = redact_secrets(str(exc))
        print(f"❌ [ganhua] {extra_info} 發生錯誤: {safe_err}", file=sys.stderr)
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)

        if hasattr(self.bot, "notify_owner_error"):
            try:
                await self.bot.notify_owner_error(exc, interaction, extra_info=extra_info)
            except Exception as notify_exc:
                print(
                    f"⚠️ [ganhua] 回報錯誤給擁有者時失敗: {redact_secrets(str(notify_exc))}",
                    file=sys.stderr,
                )

    async def _resolve_ganhua_reply(self, cleaned_text: str) -> str:
        """先檢索本地幹話；無匹配時呼叫快速免費模型生成並自動入庫，失敗退回保底池。"""
        reply_text = self.engine.match_reply(cleaned_text)
        if reply_text is not None:
            return reply_text

        generated = await self._generate_ganhua_via_llm(cleaned_text)
        if generated is not None:
            ai_keywords, ai_reply = generated
            try:
                self.engine.add_categorized_meme(ai_keywords, ai_reply)
            except Exception as save_exc:
                print(
                    f"⚠️ [ganhua] 自動寫入幹話 JSON 失敗: {redact_secrets(str(save_exc))}",
                    file=sys.stderr,
                )
            return ai_reply

        return self.engine.fallback_reply()

    async def _handle_ganhua_slash(
        self,
        interaction: discord.Interaction,
    ) -> None:
        """/幹話 與 /ganhua 共用之隨機幹話處理流程（無參數）。"""
        try:
            reply_text = self.engine.random_reply()
        except Exception as exc:
            await self._report_unexpected_error(exc, interaction, extra_info="Ganhua._handle_ganhua_slash")
            await interaction.response.send_message(
                "❌ 幹話檢索引擎發生異常，已回報給開發者，請稍後再試！",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            reply_text,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(
        name="幹話",
        description="隨機生成一句道地台灣幹話吐槽",
    )
    async def ganhua_zh_slash(self, interaction: discord.Interaction) -> None:
        """斜線指令 /幹話（無參數，直接隨機生成幹話）。"""
        await self._handle_ganhua_slash(interaction)

    @app_commands.command(
        name="ganhua",
        description="隨機生成一句道地台灣幹話吐槽",
    )
    async def ganhua_slash(self, interaction: discord.Interaction) -> None:
        """斜線指令 /ganhua（無參數，直接隨機生成幹話）。"""
        await self._handle_ganhua_slash(interaction)

    async def ganhua_context_menu(
        self,
        interaction: discord.Interaction,
        message: discord.Message,
    ) -> None:
        """訊息右鍵選單「用幹話回覆」：先檢索本地幹話，無匹配時由 AI 生成並自動入庫。"""
        raw_content = getattr(message, "content", "") or ""
        cleaned_text = clean_input_text(raw_content)

        # 例外處理：純圖片、貼圖或過濾 Mention 後無實際文字內容
        if not cleaned_text:
            await interaction.response.send_message(
                "ℹ️ 這則訊息沒有文字內容（可能是純圖片、貼圖或僅含標註），沒辦法針對無文字訊息吐槽喔！",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            reply_text = await self._resolve_ganhua_reply(cleaned_text)
        except Exception as exc:
            await self._report_unexpected_error(exc, interaction, extra_info="Ganhua.ganhua_context_menu")
            await interaction.followup.send(
                "❌ 幹話檢索引擎發生異常，已回報給開發者，請稍後再試！",
                ephemeral=True,
            )
            return

        try:
            await message.reply(
                reply_text,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            try:
                await interaction.delete_original_response()
            except discord.HTTPException:
                pass
        except (discord.Forbidden, discord.HTTPException):
            # 若頻道缺乏回覆權限或無法直接 reply 原訊息，退回使用 followup.send 發送幹話內容
            await interaction.followup.send(
                reply_text,
                allowed_mentions=discord.AllowedMentions.none(),
            )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """當使用者回覆其他訊息並輸入 /幹話 或 /ganhua 時，針對對象訊息執行相同幹話生成與回覆邏輯。"""
        if getattr(getattr(message, "author", None), "bot", False):
            return

        ref = getattr(message, "reference", None)
        if not ref or not getattr(ref, "message_id", None):
            return

        if getattr(message, "message_snapshots", None):
            return
        forward_type = getattr(getattr(discord, "MessageReferenceType", None), "forward", None)
        if forward_type is not None and getattr(ref, "type", None) == forward_type:
            return

        content_norm = (getattr(message, "content", "") or "").strip().lower()
        if content_norm not in REPLY_TRIGGER_COMMANDS:
            return

        channel = getattr(message, "channel", None)
        channel_id = getattr(channel, "id", None)
        ref_channel_id = getattr(ref, "channel_id", None)
        if ref_channel_id not in (None, channel_id):
            return

        ref_msg: Optional[discord.Message] = None
        resolved = getattr(ref, "resolved", None)
        if isinstance(resolved, discord.Message):
            ref_msg = resolved
        elif not isinstance(resolved, discord.DeletedReferencedMessage):
            if channel is None or not hasattr(channel, "fetch_message"):
                return
            try:
                ref_msg = await channel.fetch_message(ref.message_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return

        if ref_msg is None:
            return

        cleaned_text = clean_input_text(getattr(ref_msg, "content", "") or "")
        if not cleaned_text:
            try:
                await message.reply(
                    "ℹ️ 這則訊息沒有文字內容（可能是純圖片、貼圖或僅含標註），沒辦法針對無文字訊息吐槽喔！",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass
            return

        try:
            reply_text = await self._resolve_ganhua_reply(cleaned_text)
        except Exception as exc:
            await self._report_unexpected_error(exc, None, extra_info="Ganhua.on_message")
            try:
                await message.reply(
                    "❌ 幹話檢索引擎發生異常，已回報給開發者，請稍後再試！",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass
            return

        try:
            await ref_msg.reply(
                reply_text,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (discord.Forbidden, discord.HTTPException):
            if channel is not None and hasattr(channel, "send"):
                try:
                    await channel.send(
                        reply_text,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except (discord.Forbidden, discord.HTTPException):
                    pass


async def setup(bot: commands.Bot) -> None:
    """載入 Ganhua Cog 模組。"""
    await bot.add_cog(Ganhua(bot))
