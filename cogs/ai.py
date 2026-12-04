from __future__ import annotations

import asyncio
import collections
import os
import re
import time
import traceback
import unicodedata
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import discord
from discord import app_commands, ui
from discord.ext import commands
from dotenv import load_dotenv

from cogs.ai_tools import (
    AIToolConfirmView,
    AIToolContext,
    ApplicationEmojiManager,
    build_caller_context_prompt,
    build_confirm_embed,
    execute_ai_tool,
    get_ai_tool_schemas,
    is_lightweight_tool_request,
    is_pure_image_capability_question,
    is_terminal_tool_round,
    normalize_application_emojis_in_text,
)
from cogs.database import (
    AI_PROVIDER_MODELS,
    DEFAULT_AI_INSTRUCTION,
    DEFAULT_AI_MAX_TOKENS,
    DEFAULT_AI_MODEL,
    DEFAULT_AI_TEMPERATURE,
    build_panel_link_button,
    build_panel_link_view,
    get_guild_ai_settings,
    is_guild_ai_authorized,
    load_ai_settings,
    save_guild_ai_settings,
)
from cogs.latex_formatter import format_latex_in_text
from cogs.llm_router import (
    DEFAULT_VIDEO_MODEL,
    DEFAULT_VIDEO_PROVIDER_ID,
    router,
    strip_roleplay_prefix,
    strip_thinking_tags,
)
from cogs.memory import memory_manager
from cogs.sanitize import redact_secrets

# 觸發延遲載入 LaTeX 圖片渲染器所需之數學標記（避免一般對話載入 Pillow 與字型模組）
_LATEX_RENDER_MARKERS: Tuple[str, ...] = ("$", "\\(", "\\[", "\\begin{")
_IMAGE_EXTENSIONS: Tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_VIDEO_EXTENSIONS: Tuple[str, ...] = (".mp4", ".mov", ".webm", ".mkv", ".avi")
_MAX_VIDEO_ATTACHMENT_BYTES: int = 50 * 1024 * 1024
# 關閉所有使用者／身分組／@everyone 標註通知，僅保留介面視覺標註連結
_NO_MENTIONS = discord.AllowedMentions.none()


def _is_image_attachment(attachment: Any) -> bool:
    """判斷 Discord 附件是否為支援的圖片格式。"""
    content_type = (getattr(attachment, "content_type", None) or "").lower()
    filename = (getattr(attachment, "filename", None) or "").lower()
    return content_type.startswith("image/") or filename.endswith(_IMAGE_EXTENSIONS)


def _is_video_attachment(attachment: Any) -> bool:
    """判斷 Discord 附件是否為支援的影片格式。"""
    content_type = (getattr(attachment, "content_type", None) or "").lower()
    filename = (getattr(attachment, "filename", None) or "").lower()
    return content_type.startswith("video/") or filename.endswith(_VIDEO_EXTENSIONS)


def __getattr__(name: str) -> Any:
    """按需延遲匯出表格與 LaTeX 渲染函式，維持外部匯入相容並省下啟動期常駐記憶體。"""
    if name == "extract_and_render_markdown_tables":
        from cogs.table_renderer import extract_and_render_markdown_tables

        return extract_and_render_markdown_tables
    if name == "extract_and_render_latex_formulas":
        from cogs.latex_renderer import extract_and_render_latex_formulas

        return extract_and_render_latex_formulas
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _close_discord_files(files: Optional[List[discord.File]]) -> None:
    """安全關閉 discord.File 及其底層 BytesIO 緩衝區，確保圖片與語音附件送出後立即釋放記憶體。"""
    if not files:
        return
    for item in files:
        try:
            item.close()
        except Exception:
            pass
        fp = getattr(item, "fp", None)
        if fp is not None:
            try:
                if not getattr(fp, "closed", False):
                    fp.close()
            except Exception:
                pass


def _try_trim_process_memory() -> None:
    """於釋放大塊圖片暫存後，安全嘗試歸還空閒堆積記憶體至作業系統（模組不存在時自動略過）。"""
    try:
        from utils.memory import trim_process_memory
    except ImportError:
        return
    try:
        trim_process_memory()
    except Exception:
        pass


def _build_ai_model_choices() -> List[app_commands.Choice[str]]:
    """依 `AI_PROVIDER_MODELS` 產生 Discord 斜線指令的模型選單項目（上限 25 項）。"""
    choices: List[app_commands.Choice[str]] = []
    for item in AI_PROVIDER_MODELS[:25]:
        model_id = str(item.get("id") or "auto")
        base_name = str(item.get("name") or model_id)
        if model_id == "gemini:gemini-3.5-flash-lite":
            label = "gemini-3.5-flash-lite (預設 · text, vision)"
        elif model_id == "gemini:gemini-4-hydrogen":
            label = "gemini-4-hydrogen (高階 · text, vision)"
        elif model_id == "nvidia:z-ai/glm-5.3-flash":
            label = "z-ai/glm-5.3-flash (NVIDIA 預設 · text, vision)"
        elif model_id == "nvidia:minimaxai/minimax-m3.1-flash":
            label = "minimaxai/minimax-m3.1-flash (影片預設 · text, vision, video)"
        elif model_id == "nvidia:mistralai/mistral-large-4-1t-a52b":
            label = "mistralai/mistral-large-4-1t-a52b (Mistral Large 4 · text, vision)"
        else:
            label = base_name
        choices.append(app_commands.Choice(name=label[:100], value=model_id))
    return choices


def _resolve_provider_and_model(
    selected_spec: Optional[str],
    guild_model: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """解析單次指令指定值或伺服器設定值，回傳 `(preferred_provider_id, preferred_model)`。"""
    spec = (selected_spec or "").strip()
    configured = (guild_model or "auto").strip()

    if spec and spec != "auto":
        if ":" in spec:
            prov, model = spec.split(":", 1)
            return (prov or None), (model or None)
        if spec in router.providers:
            if configured and configured != "auto" and ":" in configured:
                g_prov, g_model = configured.split(":", 1)
                if g_prov == spec:
                    return spec, (g_model or None)
            return spec, None
        return None, spec

    if not configured or configured == "auto":
        return None, None
    if ":" in configured:
        g_prov, g_model = configured.split(":", 1)
        return (g_prov or None), (g_model or None)
    return None, configured


def _prepare_ai_output(
    raw_text: str,
    *,
    app_emojis: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[discord.File]]:
    """清理推理標籤與角色前綴、按需延遲轉繪表格與 2D 數學公式為圖片、格式化行內 LaTeX，並正規化應用程式表情符號。"""
    raw_clean = strip_roleplay_prefix(strip_thinking_tags(raw_text or ""))
    clean_response = raw_clean
    table_files: List[discord.File] = []
    math_files: List[discord.File] = []

    # 僅在文字確實包含 '|' 時才延遲載入表格渲染器，避免一般對話預載 Pillow 與字型
    if "|" in clean_response:
        render_tables = globals().get("extract_and_render_markdown_tables")
        if render_tables is None:
            from cogs.table_renderer import extract_and_render_markdown_tables as render_tables
        clean_response, table_files = render_tables(clean_response)

    # 僅在文字確實包含數學標記時才延遲載入 LaTeX 圖片渲染器
    max_math_images = max(0, 40 - len(table_files))
    if max_math_images > 0 and any(marker in clean_response for marker in _LATEX_RENDER_MARKERS):
        render_latex = globals().get("extract_and_render_latex_formulas")
        if render_latex is None:
            from cogs.latex_renderer import extract_and_render_latex_formulas as render_latex
        clean_response, math_files = render_latex(
            clean_response,
            max_images=max_math_images,
        )

    clean_response = format_latex_in_text(clean_response, escape_markdown=True)
    if app_emojis:
        clean_response = normalize_application_emojis_in_text(clean_response, app_emojis)
    return clean_response, (table_files + math_files)


def _is_forwarded_message(message: Any) -> bool:
    """判定 Discord 訊息是否為「轉發（Forward）」訊息，避免與一般回覆（Reply）混淆。"""
    if not message:
        return False

    flags = getattr(message, "flags", None)
    if getattr(flags, "forwarded", False) is True:
        return True

    for attr in ("message_snapshots", "snapshots"):
        snaps = getattr(message, attr, None)
        if isinstance(snaps, (list, tuple, set)) and len(snaps) > 0:
            return True

    ref = getattr(message, "reference", None)
    if ref is not None:
        ref_type = getattr(ref, "type", None)
        forward_enum = getattr(getattr(discord, "MessageReferenceType", None), "forward", None)
        if forward_enum is not None and ref_type == forward_enum:
            return True
        if getattr(ref_type, "name", None) == "forward":
            return True
        if not isinstance(ref_type, bool) and (ref_type == 1 or getattr(ref_type, "value", None) == 1):
            return True

        # 一般回覆必位於同一頻道；跨頻道引用僅見於轉發訊息
        ref_channel_id = getattr(ref, "channel_id", None)
        msg_channel_id = getattr(getattr(message, "channel", None), "id", None)
        if (
            isinstance(ref_channel_id, (int, str))
            and not isinstance(ref_channel_id, bool)
            and isinstance(msg_channel_id, (int, str))
            and not isinstance(msg_channel_id, bool)
            and str(ref_channel_id) != str(msg_channel_id)
        ):
            return True

    return False

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, '.env'))


def get_char_width(c: str) -> int:
    """計算單一字元之視覺顯示寬度（支援中日韓 CJK 全形與常見 Emoji）。"""
    w = unicodedata.east_asian_width(c)
    if w in ('F', 'W'):
        return 2
    if ord(c) > 0x1F000 or c in ('✅', '❌', '⚠️', '⚡', '⭐', '🔥', '✨'):
        return 2
    return 1


def get_str_width(s: str) -> int:
    """計算字串於等寬字型下的總顯示寬度。"""
    return sum(get_char_width(c) for c in s)


def pad_string(s: str, width: int, align: str = 'left') -> str:
    """以顯示寬度進行精確補空白對齊（避免中英夾雜時長度錯位）。"""
    pad = max(0, width - get_str_width(s))
    if align == 'right':
        return ' ' * pad + s
    elif align == 'center':
        l = pad // 2
        r = pad - l
        return ' ' * l + s + ' ' * r
    return s + ' ' * pad


def strip_cell_markdown(s: str) -> str:
    """移除 Markdown 單元格內之粗體、斜體與程式碼標籤，確保等寬表格純淨排版。"""
    s = re.sub(r'\*\*(.*?)\*\*', r'\1', s)
    s = re.sub(r'\*(.*?)\*', r'\1', s)
    s = re.sub(r'`(.*?)`', r'\1', s)
    return s.strip()


DELIM_PATTERN = re.compile(r'^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$')


def format_markdown_tables(text: str) -> str:
    """自動偵測並將文字中的 Markdown 表格排版為等寬對齊的 Unicode 邊框表格。"""
    if not text or '|' not in text:
        return text

    lines = text.split('\n')
    output_lines: List[str] = []
    i = 0
    in_code_block = False

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith('```'):
            in_code_block = not in_code_block
            output_lines.append(line)
            i += 1
            continue

        if in_code_block:
            output_lines.append(line)
            i += 1
            continue

        if '|' in line and (i + 1 < len(lines)) and DELIM_PATTERN.match(lines[i + 1]):
            header_line = line
            delim_line = lines[i + 1]
            data_lines = []
            j = i + 2
            while j < len(lines) and '|' in lines[j] and lines[j].strip():
                data_lines.append(lines[j])
                j += 1

            def split_row(l: str) -> List[str]:
                s = l.strip()
                if s.startswith('|'):
                    s = s[1:]
                if s.endswith('|'):
                    s = s[:-1]
                return [strip_cell_markdown(c) for c in s.split('|')]

            headers = split_row(header_line)
            delims = split_row(delim_line)
            aligns = []
            for d in delims:
                d = d.strip()
                if d.startswith(':') and d.endswith(':'):
                    aligns.append('center')
                elif d.endswith(':'):
                    aligns.append('right')
                else:
                    aligns.append('left')

            rows = [split_row(dl) for dl in data_lines]
            col_count = len(headers)
            for r in rows:
                while len(r) < col_count:
                    r.append('')
            while len(aligns) < col_count:
                aligns.append('left')

            col_widths = [get_str_width(h) for h in headers]
            for r in rows:
                for idx_c, cell in enumerate(r[:col_count]):
                    col_widths[idx_c] = max(col_widths[idx_c], get_str_width(cell))
            col_widths = [max(w, 2) for w in col_widths]

            top = '┌─' + '─┬─'.join('─' * w for w in col_widths) + '─┐'
            head = '│ ' + ' │ '.join(pad_string(h, col_widths[idx_c], aligns[idx_c]) for idx_c, h in enumerate(headers)) + ' │'
            mid = '├─' + '─┼─'.join('─' * w for w in col_widths) + '─┤'
            data_strs = [
                '│ ' + ' │ '.join(pad_string(r[idx_c], col_widths[idx_c], aligns[idx_c]) for idx_c in range(col_count)) + ' │'
                for r in rows
            ]
            bot = '└─' + '─┴─'.join('─' * w for w in col_widths) + '─┘'
            formatted_box = '```text\n' + '\n'.join([top, head, mid] + data_strs + [bot]) + '\n```'
            output_lines.append(formatted_box)
            i = j
        else:
            output_lines.append(line)
            i += 1

    return '\n'.join(output_lines)


HORIZONTAL_RULE_PATTERN = re.compile(r'^[ \t]*([-_*─])(?:[ \t]*\1){2,}[ \t]*$')
# AI 回覆底部統計字串特徵（相容新版純 Token 統計與舊版歷史訊息格式）
AI_FOOTER_PATTERN = re.compile(
    r'(?:Tokens:\s*[\d,]+\s*\(In\s+[\d,]+\s*/\s*Out\s+[\d,]+\)\s*\|'
    r'|\|\s*I\s+\d+C/[^|\n]+\|\s*O\s+\d+C/[^|\n]+\|\s*TC\s+[^|\n]+\|\s*Pay\s+)'
)
# 限時訊息底部標註特徵：`-# 由 {username} 傳送 • <t:...:R> 自動刪除`
TEMP_MESSAGE_FOOTER_PATTERN = re.compile(
    r'(?:^|\n)-#\s*由\s+.+\s+傳送\s*•\s*<t:\d+:R>\s*自動刪除\s*$'
)
# AI 渲染之表格與數學公式附件檔名特徵與佔位標記正則
RENDERED_TABLE_FILENAME_PATTERN = re.compile(r'^table_\d+\.png$', re.IGNORECASE)
RENDERED_MEDIA_FILENAME_PATTERN = re.compile(r'^(?:table|math)_\d+\.png$', re.IGNORECASE)
MEDIA_IMAGE_SPLIT_RE = re.compile(r'(\[\[(?:TABLE|MATH)_IMAGE:[\w\.\-]+\]\])')
MEDIA_IMAGE_TOKEN_RE = re.compile(r'\[\[(?:TABLE|MATH)_IMAGE:([\w\.\-]+)\]\]')


def split_text_by_markdown_separators(text: str) -> List[str]:
    """將文本以不在程式碼區塊內的 markdown 分隔線 (---, ***, ___ 等) 切分成多個文字區塊。"""
    if not text:
        return []

    lines = text.split("\n")
    segments: List[str] = []
    current_lines: List[str] = []
    in_code_block = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            current_lines.append(line)
            continue

        if not in_code_block and HORIZONTAL_RULE_PATTERN.match(line):
            seg_text = "\n".join(current_lines).strip()
            if seg_text:
                segments.append(seg_text)
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines:
        seg_text = "\n".join(current_lines).strip()
        if seg_text:
            segments.append(seg_text)

    return segments if segments else [text.strip()]


def split_message_chunks(text: str, max_chars: int = 3500) -> List[str]:
    """將長文本切割為不超過 max_chars 的區塊，若在程式碼區塊內斷開則自動補齊關閉與開啟 code fence。"""
    if len(text) <= max_chars:
        return [text]

    chunks = []
    lines = text.split("\n")
    current_chunk = []
    current_len = 0
    in_code_block = False
    code_lang = ""

    for line in lines:
        line_len = len(line) + 1  # 包含換行符
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_code_block:
                in_code_block = True
                code_lang = stripped[3:].strip()
            else:
                in_code_block = False
                code_lang = ""

        # 單行長度本身超出限制的極端狀況
        if line_len > max_chars:
            if current_chunk:
                if in_code_block:
                    current_chunk.append("```")
                chunks.append("\n".join(current_chunk))
                current_chunk = []
                current_len = 0
            for start_idx in range(0, len(line), max_chars - 20):
                sub_part = line[start_idx:start_idx + max_chars - 20]
                chunks.append(sub_part)
            continue

        if current_len + line_len > max_chars and current_chunk:
            if in_code_block:
                current_chunk.append("```")
            chunks.append("\n".join(current_chunk))
            current_chunk = []
            if in_code_block:
                current_chunk.append(f"```{code_lang}")
                current_len = len(current_chunk[0]) + 1
            else:
                current_len = 0

        current_chunk.append(line)
        current_len += line_len

    if current_chunk:
        chunks.append("\n".join(current_chunk))

    return chunks


def split_ai_response_chunks(
    text: str,
    *,
    max_chars: int = 3500,
    max_images: int = 8,
    max_components: int = 34,
) -> List[str]:
    """依字元上限、單則 Container 圖片附件數（Discord 上限 10）與 Components V2 元件數切分 AI 回覆。"""
    if not text:
        return []

    total_images = len(MEDIA_IMAGE_TOKEN_RE.findall(text))
    total_hrules = sum(
        1 for ln in text.split("\n") if HORIZONTAL_RULE_PATTERN.match(ln)
    )
    if (
        len(text) <= max_chars
        and total_images <= max_images
        and (6 + total_images * 3 + total_hrules * 2) <= max_components
    ):
        return [text]

    chunks: List[str] = []
    lines = text.split("\n")
    current_chunk: List[str] = []
    current_len = 0
    current_images = 0
    current_comp_est = 6  # Container + 預留縮圖 Section + 頁尾 Separator/TextDisplay
    in_code_block = False
    code_lang = ""

    def _reset_with(carried_lines: List[str], *, reopen_code: bool = False) -> None:
        nonlocal current_chunk, current_len, current_images, current_comp_est
        current_chunk = []
        if reopen_code:
            current_chunk.append(f"```{code_lang}")
        current_chunk.extend(carried_lines)
        current_len = sum(len(x) + 1 for x in current_chunk)
        current_images = 0
        current_comp_est = 6

    for line in lines:
        line_len = len(line) + 1
        stripped = line.strip()
        is_fence_toggle = stripped.startswith("```")
        will_be_in_code = in_code_block
        if is_fence_toggle:
            will_be_in_code = not in_code_block

        line_images = 0 if (in_code_block or is_fence_toggle) else len(MEDIA_IMAGE_TOKEN_RE.findall(line))
        is_hrule = False if (in_code_block or is_fence_toggle) else bool(HORIZONTAL_RULE_PATTERN.match(line))
        line_comp = (line_images * 3) + (2 if is_hrule else 0)

        # 單行長度本身超出限制的極端狀況
        if line_len > max_chars:
            if is_fence_toggle:
                if not in_code_block:
                    in_code_block = True
                    code_lang = stripped[3:].strip()
                else:
                    in_code_block = False
                    code_lang = ""
            if current_chunk:
                if in_code_block:
                    current_chunk.append("```")
                chunks.append("\n".join(current_chunk))
                _reset_with([], reopen_code=False)
            for start_idx in range(0, len(line), max_chars - 20):
                chunks.append(line[start_idx:start_idx + max_chars - 20])
            continue

        needs_split = bool(current_chunk) and (
            (current_len + line_len > max_chars)
            or (line_images > 0 and current_images + line_images > max_images)
            or (line_comp > 0 and current_comp_est + line_comp > max_components)
        )

        if needs_split:
            carried: List[str] = []
            # 若因附帶公式/表格圖片而切分，嘗試將圖片前方同段的簡短導言文字一併移往下一則 Container
            if line_images > 0 and not in_code_block:
                idx = len(current_chunk) - 1
                while idx >= 0 and not current_chunk[idx].strip():
                    idx -= 1
                lead_end = idx
                while (
                    idx >= 0
                    and current_chunk[idx].strip()
                    and not MEDIA_IMAGE_TOKEN_RE.search(current_chunk[idx])
                    and not HORIZONTAL_RULE_PATTERN.match(current_chunk[idx])
                    and not current_chunk[idx].strip().startswith("```")
                ):
                    idx -= 1
                if lead_end >= 0 and idx > 0 and not current_chunk[idx].strip():
                    candidate = current_chunk[idx + 1 :]
                    if sum(len(x) + 1 for x in candidate) <= 200:
                        trim_to = idx
                        while trim_to > 0 and not current_chunk[trim_to - 1].strip():
                            trim_to -= 1
                        if trim_to > 0:
                            carried = list(candidate)
                            current_chunk = current_chunk[:trim_to]

            if in_code_block:
                current_chunk.append("```")
            emitted = "\n".join(current_chunk).strip("\n")
            if emitted:
                chunks.append(emitted)
            _reset_with(carried, reopen_code=in_code_block)

        if is_fence_toggle:
            if not in_code_block:
                in_code_block = True
                code_lang = stripped[3:].strip()
            else:
                in_code_block = False
                code_lang = ""

        current_chunk.append(line)
        current_len += line_len
        current_images += line_images
        current_comp_est += line_comp

    if current_chunk:
        emitted = "\n".join(current_chunk).strip("\n")
        if emitted:
            chunks.append(emitted)

    return chunks


class AIChannelActionView(discord.ui.View):
    """回覆下方的互動按鈕：控制面板連結 + 一鍵清除對話記憶。"""

    def __init__(self, guild_id: Optional[int], channel_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.channel_id = channel_id
        if guild_id:
            self.add_item(build_panel_link_button(guild_id, label="控制面板 AI 設定"))

    @discord.ui.button(label="清除頻道記憶", style=discord.ButtonStyle.secondary)
    async def clear_memory_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        count = memory_manager.clear_channel(self.channel_id)
        button.disabled = True
        button.label = "已清除記憶"
        button.style = discord.ButtonStyle.danger
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(
            f"已成功清除本頻道最近 {count} 則對話記憶！下一次對話將開啟全新上下文。",
            ephemeral=True,
        )


_unresolved_ai_error_keys: set[str] = set()


class ResolveErrorView(discord.ui.View):
    """管理者錯誤通報之『已解決』按鈕互動 View：
    - timeout=None (不設逾時時間，永不過期)
    - 點擊後將按鈕設為 disabled 並標記已解決
    - 點擊已解決之前，同類型的錯誤訊息不重複發送
    """

    def __init__(self, error_key: str):
        super().__init__(timeout=None)
        self.error_key = error_key

    @discord.ui.button(
        label="已解決",
        style=discord.ButtonStyle.success,
        emoji="✅",
    )
    async def resolve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        owner_id = getattr(interaction.client, "owner_id", None) or os.getenv("DISCORD_OWNER_ID") or os.getenv("OWNER_ID")
        if owner_id and interaction.user.id != int(owner_id):
            await interaction.response.send_message("❌ 只有機器人擁有者可以操作此按鈕！", ephemeral=True)
            return

        _unresolved_ai_error_keys.discard(self.error_key)
        button.disabled = True
        button.label = "已解決 (已確認)"
        button.style = discord.ButtonStyle.secondary
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(
            f"✅ 已將此類型異常「{self.error_key}」標記為已解決。後續若再發生將會再次發送通知。",
            ephemeral=True,
        )


async def notify_owner_ai_fallback_failure(
    bot: commands.Bot,
    error_msg: str,
    guild_name: str,
    guild_id: str,
    user_name: str,
    user_id: int,
    prompt: str,
) -> None:
    """所有模型 fallback 皆失效傳送逾時/錯誤訊息時，同步發送 bot owner DM。
    若該類型錯誤尚未被標記為『已解決』，則略過重複發送。
    """
    if not error_msg or any(k in error_msg for k in ("逾時", "Timeout", "timeout")):
        error_key = "AI模型請求逾時 (Timeout)"
    elif any(k in error_msg.lower() for k in ("429", "quota", "rate limit", "配額", "超額")):
        error_key = "AI模型配額耗盡或限流 (RateLimit/Quota)"
    elif any(k in error_msg.lower() for k in ("401", "auth", "unauthorized", "key", "密鑰")):
        error_key = "AI模型認證/金鑰失效 (Unauthorized)"
    else:
        error_key = f"AI服務全線Fallback失效 ({error_msg[:30]})"

    if error_key in _unresolved_ai_error_keys:
        print(f"ℹ️ [Owner DM] 錯誤類型「{error_key}」目前仍處於未解決狀態，略過重複通報。")
        return

    owner_id = getattr(bot, "owner_id", None) or os.getenv("DISCORD_OWNER_ID") or os.getenv("OWNER_ID")
    if not owner_id:
        try:
            app_info = await bot.application_info()
            owner_id = app_info.owner.id
        except Exception:
            owner_id = None

    if not owner_id:
        print("⚠️ 無法取得 Bot Owner ID，無法發送 Owner DM 通報。")
        return

    try:
        owner = bot.get_user(int(owner_id))
        if owner is None:
            owner = await bot.fetch_user(int(owner_id))
    except Exception as fetch_err:
        print(f"⚠️ 取得 Bot Owner 使用者失敗: {fetch_err}")
        return

    if not owner:
        return

    _unresolved_ai_error_keys.add(error_key)

    time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    clean_prompt = prompt[:150] + ("..." if len(prompt) > 150 else "")

    dm_text = (
        f"🚨 **【AI 服務異常警報】所有模型 Fallback 皆已失效**\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"**錯誤類型**: `{error_key}`\n"
        f"**伺服器**: {guild_name} (`{guild_id}`)\n"
        f"**觸發使用者**: {user_name} (`{user_id}`)\n"
        f"**提問摘要**: {clean_prompt or '（無文字）'}\n"
        f"**失敗訊息**: `{error_msg or '所有模型皆回應逾時或不可用'}`\n"
        f"**發生時間**: `{time_str}`\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"-# 💡 提示：在點擊下方「已解決」按鈕前，同類型之錯誤將不會重複對您發送 DM 警報。"
    )

    view = ResolveErrorView(error_key)
    try:
        await owner.send(dm_text, view=view)
        print(f"📢 已成功發送 AI 全線 Fallback 失效通報至 Bot Owner DM (類型: {error_key})。")
    except Exception as dm_err:
        print(f"❌ 發送 Owner DM 失敗: {dm_err}")


class AI(commands.Cog):
    """多供應商免費 LLM 智慧對話模組 (Gemini / NVIDIA)。

    支援文字/視覺圖片雙模態、自動限速 429 容錯容災輪詢與每頻道 15 則滑動視窗記憶。
    """

    MAX_PENDING_PER_CHANNEL: int = 5

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._settings_cache: Dict[str, Dict[str, Any]] = {}
        # 追蹤本模組發送過的 AI 回覆訊息 ID，用於精準判定用戶回覆的是否為 AI 訊息
        self._ai_message_ids: collections.deque[int] = collections.deque(maxlen=2000)
        # 按頻道隔離之 FIFO 序列鎖與排隊中（含執行中）請求計數，杜絕同頻道並發覆蓋與交錯
        self._channel_locks: Dict[int, asyncio.Lock] = {}
        self._channel_pending: Dict[int, int] = {}
        self.emoji_manager = ApplicationEmojiManager()
        self.reload_settings()

    def _get_ai_message_ids(self) -> collections.deque[int]:
        """取得或延遲初始化 AI 訊息 ID 追蹤佇列（相容 AI.__new__ 測試實例）。"""
        ids = getattr(self, "_ai_message_ids", None)
        if ids is None:
            ids = collections.deque(maxlen=2000)
            self._ai_message_ids = ids
        return ids

    def _get_channel_locks(self) -> Dict[int, asyncio.Lock]:
        """取得或延遲初始化頻道序列鎖字典（相容 AI.__new__ 測試實例）。"""
        locks = getattr(self, "_channel_locks", None)
        if locks is None:
            locks = {}
            self._channel_locks = locks
        return locks

    def _get_channel_pending(self) -> Dict[int, int]:
        """取得或延遲初始化頻道排隊計數字典（相容 AI.__new__ 測試實例）。"""
        pending = getattr(self, "_channel_pending", None)
        if pending is None:
            pending = {}
            self._channel_pending = pending
        return pending

    def _get_channel_lock(self, channel_id: int) -> asyncio.Lock:
        """取得或延遲建立指定頻道的 FIFO 序列鎖（相容 AI.__new__ 測試實例）。"""
        locks = self._get_channel_locks()
        lock = locks.get(channel_id)
        if lock is None:
            lock = asyncio.Lock()
            locks[channel_id] = lock
        return lock

    def _try_reserve_channel_slot(self, channel_id: int) -> Optional[asyncio.Lock]:
        """嘗試為指定頻道保留排隊席次；若達排隊上限回傳 None，否則遞增計數並回傳頻道鎖。"""
        pending_map = self._get_channel_pending()
        max_pending = max(1, int(getattr(self, "MAX_PENDING_PER_CHANNEL", 5)))
        current_pending = pending_map.get(channel_id, 0)
        if current_pending >= max_pending:
            return None
        pending_map[channel_id] = current_pending + 1
        return self._get_channel_lock(channel_id)

    def _release_channel_slot(self, channel_id: int, channel_lock: asyncio.Lock) -> None:
        """釋放指定頻道的排隊席次，並在頻道完全閒置時清理字典以避免記憶體洩漏。"""
        pending_map = self._get_channel_pending()
        remaining = pending_map.get(channel_id, 1) - 1
        if remaining <= 0:
            pending_map.pop(channel_id, None)
            locks = self._get_channel_locks()
            if locks.get(channel_id) is channel_lock and not channel_lock.locked():
                locks.pop(channel_id, None)
        else:
            pending_map[channel_id] = remaining

    def _get_emoji_manager(self) -> ApplicationEmojiManager:
        """取得或延遲初始化應用程式表情符號快取管理器（相容 AI.__new__ 測試實例）。"""
        mgr = getattr(self, "emoji_manager", None)
        if mgr is None:
            mgr = ApplicationEmojiManager()
            self.emoji_manager = mgr
        return mgr

    def invalidate_application_emoji_cache(self) -> None:
        """清除機器人應用程式表情符號快取（供 /bot_steal 新增表情或重載設定後即時刷新）。"""
        mgr = getattr(self, "emoji_manager", None)
        if mgr is not None:
            mgr.invalidate()

    def _record_ai_message(self, message_id: Optional[int]) -> None:
        """記錄由 AI 模組產生的訊息 ID。"""
        if message_id:
            self._get_ai_message_ids().append(int(message_id))

    def _notify_music_panel_bump(
        self,
        message: Optional[discord.Message],
        *,
        fallback_guild: Optional[discord.Guild] = None,
        fallback_channel: Any = None,
    ) -> None:
        """在 AI 成功送出伺服器回覆後，主動通知 Music Cog 觸發音樂面板防洗版置底。

        - 涵蓋 `/ai` 先 `defer(thinking=True)` 再以 `followup.send(..., wait=True)` 編輯原思考中訊息之情境
          （Discord 僅發送 `MESSAGE_UPDATE` 而不再派發 `on_message`）。
        - 消除一般 `@Bot`／回覆訊息的 Gateway 抵達順序競態，並交由 Music 端依訊息 ID 去重。
        - 全程以 `try/except` 保護，絕不干擾 AI 主流程。
        """
        if message is None:
            return
        try:
            msg_guild = getattr(message, "guild", None)
            if msg_guild is None and fallback_guild is not None:
                msg_guild = fallback_guild
                # discord.py 的 interaction.followup.send(..., wait=True) 回傳之 WebhookMessage
                # 其 guild 屬性常為 None，安全補回伺服器參考供音樂置底檢查使用
                try:
                    message.guild = fallback_guild
                except Exception:
                    pass
            if msg_guild is None:
                return

            if getattr(message, "channel", None) is None and fallback_channel is not None:
                try:
                    message.channel = fallback_channel
                except Exception:
                    pass

            bot = getattr(self, "bot", None)
            if bot is None:
                return
            music_cog = bot.get_cog("Music")
            if music_cog is None:
                return
            notify_fn = getattr(music_cog, "notify_panel_bump_message", None)
            if callable(notify_fn):
                notify_fn(message, allow_self_bot=True)
        except Exception:
            pass

    def _is_known_non_ai_message_id(self, message_id: Optional[int]) -> bool:
        """檢查指定訊息 ID 是否屬於已知的一般非 AI 訊息（如自動回覆訊息、限時訊息）。"""
        if not message_id:
            return False
        mid = int(message_id)
        temp_cog = self.bot.get_cog("TempMessage")
        if temp_cog is not None:
            if hasattr(temp_cog, "is_temp_message") and temp_cog.is_temp_message(mid):
                return True
            if mid in getattr(temp_cog, "_tasks", {}):
                return True
        auto_reply_cog = self.bot.get_cog("AutoReply")
        if auto_reply_cog is not None:
            if hasattr(auto_reply_cog, "is_auto_reply_message") and auto_reply_cog.is_auto_reply_message(mid):
                return True
        return False

    def _is_ai_generated_message(self, msg: discord.Message) -> bool:
        """判定機器人發送的訊息是否為 AI 產生的訊息（排除自動回覆訊息、限時訊息、轉發訊息與一般指令訊息）。"""
        if not msg or not self.bot.user or msg.author.id != self.bot.user.id:
            return False
        if _is_forwarded_message(msg):
            return False

        # 1. 明確排除：限時訊息 (temp_message) 與自動回覆訊息 (auto_reply)
        if self._is_known_non_ai_message_id(msg.id):
            return False
        if msg.content and TEMP_MESSAGE_FOOTER_PATTERN.search(msg.content):
            return False
        temp_cog = self.bot.get_cog("TempMessage")
        if temp_cog is not None and hasattr(temp_cog, "is_temp_message") and temp_cog.is_temp_message(msg):
            return False

        # 2. 讀取互動中繼資料（依 discord.py 2.4+ 規範優先存取 interaction_metadata，避免 DeprecationWarning）
        if hasattr(msg, "interaction_metadata"):
            meta = msg.interaction_metadata
        else:
            meta = getattr(msg, "interaction", None)

        # 若舊版 MessageInteraction 或測試 mock 帶有指令名稱且非 /ai，立即排除
        if meta is not None:
            meta_name = getattr(meta, "name", None)
            if isinstance(meta_name, str) and meta_name and meta_name != "ai":
                return False

        # 3. 掃描元件結構以識別互動元件（排除含 ActionRow 按鈕／選單之非 AI 卡片，如確認卡片與音樂面板）
        has_container = False
        has_interactive_controls = False
        has_container_ai_footer = False
        if msg.components:
            for comp in msg.components:
                comp_type = getattr(comp, "type", None)
                if comp_type == discord.ComponentType.action_row or isinstance(comp, discord.components.ActionRow):
                    has_interactive_controls = True
                elif comp_type == discord.ComponentType.container or isinstance(comp, discord.components.Container):
                    has_container = True
                    for child in getattr(comp, "children", []):
                        child_type = getattr(child, "type", None)
                        if child_type == discord.ComponentType.action_row or isinstance(child, discord.components.ActionRow):
                            has_interactive_controls = True
                        elif child_type == discord.ComponentType.text_display or isinstance(child, discord.components.TextDisplay):
                            text_val = getattr(child, "content", "") or ""
                            if AI_FOOTER_PATTERN.search(text_val):
                                has_container_ai_footer = True
                        elif child_type == discord.ComponentType.section or isinstance(child, discord.components.SectionComponent):
                            for sec_child in getattr(child, "children", []):
                                sec_text = getattr(sec_child, "content", "") or ""
                                if AI_FOOTER_PATTERN.search(sec_text):
                                    has_container_ai_footer = True

        # 4. 記憶體追蹤命中：確認為本模組發送之 AI 訊息
        #    斜線指令後續追蹤訊息僅在不含互動元件（ActionRow）時視為 AI 回覆，避免誤判二次確認卡片（AIToolConfirmView）
        ai_message_ids = self._get_ai_message_ids()
        if msg.id in ai_message_ids:
            return True
        orig_resp_id = getattr(meta, "original_response_message_id", None) if meta is not None else None
        if orig_resp_id is not None and orig_resp_id in ai_message_ids and not has_interactive_controls:
            return True

        # 5. 互動類型過濾（新版 MessageInteractionMetadata 不含指令名稱）：
        #    排除元件按鈕與表單提交回覆；斜線指令回覆（例如機器人重啟後的舊訊息）僅接受明確 AI 特徵
        if meta is not None:
            meta_type = getattr(meta, "type", None)
            if meta_type in (
                discord.InteractionType.component,
                discord.InteractionType.modal_submit,
            ):
                return False
            if meta_type is not None and meta_type != discord.InteractionType.application_command:
                return False

        # 6. 結構與內容特徵判定（相容機器人重啟前的歷史 AI 訊息）：
        # (a) Components V2 Container 含明確 AI 統計 Footer
        if has_container_ai_footer:
            return True

        # (b) 檢查傳統 Embed 降級格式（含 AI 統計 Footer）
        if msg.embeds:
            for emb in msg.embeds:
                desc = emb.description or ""
                if AI_FOOTER_PATTERN.search(desc):
                    return True

        # (b2) 檢查純文字模式（停用 Container 時）之 AI 統計 Footer
        if msg.content and AI_FOOTER_PATTERN.search(msg.content):
            return True

        # (c) 檢查是否為 @機器人 的 AI 引導問候訊息
        if msg.content and "使用 `/ai` 指令開始智慧對話" in msg.content:
            return True

        # (d) 僅在一般訊息回覆（meta is None）時允許以無互動按鈕的 Container 識別歷史 AI 訊息；
        #     斜線指令回覆（meta is not None）必須命中明確 AI 特徵，避免將 /bus 等其他指令容器誤判為 AI 訊息
        if meta is None and has_container and not has_interactive_controls:
            return True

        # 其餘一般訊息（如自動回覆訊息、歡迎訊息、系統通知、其他指令輸出等）皆非 AI 訊息
        return False

    def reload_settings(self) -> None:
        """重新載入所有伺服器的 AI 設定至記憶體快取，並重設應用程式表情符號快取。"""
        try:
            load_dotenv(os.path.join(BASE_DIR, '.env'), override=True)
            self._settings_cache = load_ai_settings()
            router.reload_env_keys()
            self.invalidate_application_emoji_cache()
        except Exception as exc:
            print(f"⚠️ 載入 AI 設定失敗: {exc}")
            self._settings_cache = {}

    def _get_guild_cfg(self, guild_id: Optional[int]) -> Dict[str, Any]:
        """讀取指定伺服器的 AI 設定。"""
        if not guild_id:
            return {
                "is_enabled": True,
                "model": DEFAULT_AI_MODEL,
                "instruction": DEFAULT_AI_INSTRUCTION,
                "channel_id": None,
                "temperature": DEFAULT_AI_TEMPERATURE,
                "max_tokens": DEFAULT_AI_MAX_TOKENS,
                "use_container": True,
            }
        gid_str = str(guild_id)
        cache = getattr(self, "_settings_cache", None)
        if cache is None:
            cache = {}
            self._settings_cache = cache
        if gid_str in cache:
            return cache[gid_str]
        cfg = get_guild_ai_settings(gid_str)
        cache[gid_str] = cfg
        return cfg

    async def cog_unload(self) -> None:
        """Cog 卸載時安全關閉 router 連線資源。"""
        await router.close()

    def _format_ai_footer(
        self,
        stats: Dict[str, Any],
    ) -> str:
        """格式化 AI 回覆底部統計字串（顯示 Token 用量、模型與耗時）。"""
        model_raw = str(stats.get("model") or "auto")
        if ":" in model_raw:
            model_raw = model_raw.split(":", 1)[1]
        clean_model = model_raw.split("/")[-1] if "/" in model_raw else model_raw

        prompt_tokens = stats.get("prompt_tokens", 0) or 0
        completion_tokens = stats.get("completion_tokens", 0) or 0
        total_tokens = stats.get("total_tokens", 0) or (prompt_tokens + completion_tokens)
        thinking_time = float(stats.get("thinking_time", 0.0) or 0.0)

        return (
            f"Tokens: {total_tokens:,} (In {prompt_tokens:,} / Out {completion_tokens:,}) | "
            f"{clean_model} | {thinking_time:.2f}s"
        )

    def _build_ai_components_v2_view(
        self,
        clean_response: str,
        footer_text: Optional[str] = None,
        image_url: Optional[str] = None,
        color: int = 0x5865F2,
        extra_file_names: Optional[List[str]] = None,
    ) -> ui.LayoutView:
        """依照圖二風格使用 Discord Components V2 建構容器、真實不可選取實體橫線與 Footer：
        - 自動將 AI 輸出的「---」分隔線轉為 Discord 原生 ui.Separator
        - 將 Markdown 表格渲染之圖片以 ui.MediaGallery 完美嵌入 Container 內部
        - 支援以 ui.File 嵌入額外工具產生之附件（例如 TTS MP3 語音檔）
        - 不輸出任何「表格已轉換為圖片」多餘提示文字
        - 若有 footer_text，在容器最底端加上分隔線與 -# footer (僅在最後一則 container 顯示)
        """
        view = ui.LayoutView()
        safe_response = clean_response[:3850] if len(clean_response) > 3850 else (clean_response or "（無回覆內容）")

        # 1. 依據 markdown 分隔線 (---) 切分內容區塊，自動轉換為 Separator
        segments = split_text_by_markdown_separators(safe_response)
        if not segments:
            segments = [safe_response]

        # 限制單一 container 內最多 15 個段落，避免超過 Discord 組件數量上限
        if len(segments) > 15:
            merged_last = "\n\n---\n\n".join(segments[14:])
            segments = segments[:14] + [merged_last]

        container_children: List[discord.ui.Item] = []
        thumbnail_added = False

        for idx, seg in enumerate(segments):
            # 切分 segment 內的表格與公式圖片標記 [[TABLE_IMAGE:...]] / [[MATH_IMAGE:...]]
            sub_parts = MEDIA_IMAGE_SPLIT_RE.split(seg)
            for part in sub_parts:
                m = MEDIA_IMAGE_TOKEN_RE.fullmatch(part)
                if m:
                    filename = m.group(1)
                    gallery_item = discord.MediaGalleryItem(f"attachment://{filename}")
                    container_children.append(ui.MediaGallery(gallery_item))
                else:
                    stripped_part = part.strip()
                    if not stripped_part:
                        continue
                    safe_seg = stripped_part[:3850] if len(stripped_part) > 3850 else stripped_part
                    text_item = ui.TextDisplay(safe_seg)

                    if image_url and not thumbnail_added:
                        thumbnail = ui.Thumbnail(image_url)
                        container_children.append(ui.Section(text_item, accessory=thumbnail))
                        thumbnail_added = True
                    else:
                        container_children.append(text_item)

            # 若非最後一個段落，插入原生 Separator (避免連續 Separator)
            if idx < len(segments) - 1:
                if container_children and not isinstance(container_children[-1], ui.Separator):
                    container_children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))

        # 若有指定 image_url 但尚未被加入 Section accessory，以獨立 Section 插入
        if image_url and not thumbnail_added:
            thumbnail = ui.Thumbnail(image_url)
            container_children.insert(0, ui.Section(ui.TextDisplay(" "), accessory=thumbnail))
            thumbnail_added = True

        # 1.5 嵌入額外工具產生之附件：圖片檔以 MediaGallery 直接內嵌大圖，非圖片檔以 ui.File 顯示
        if extra_file_names:
            image_exts = (".png", ".jpg", ".jpeg", ".webp", ".gif")
            extra_image_names: List[str] = []
            extra_other_names: List[str] = []
            for fname in extra_file_names:
                if not fname:
                    continue
                if fname.lower().endswith(image_exts):
                    extra_image_names.append(fname)
                else:
                    extra_other_names.append(fname)
            if extra_image_names:
                gallery_items = [
                    discord.MediaGalleryItem(f"attachment://{fname}")
                    for fname in extra_image_names
                ]
                container_children.append(ui.MediaGallery(*gallery_items))
            for fname in extra_other_names:
                container_children.append(ui.File(f"attachment://{fname}"))

        # 2. 若有傳入 footer_text (僅在最後一則 container 附加)，在最底端插入分隔線與 footer
        if footer_text and footer_text.strip():
            if container_children and not isinstance(container_children[-1], ui.Separator):
                container_children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
            container_children.append(ui.TextDisplay(f"-# {footer_text.strip()}"))

        # 確保不超過 Discord Components V2 單則訊息 40 個元件之上限
        has_footer = bool(footer_text and footer_text.strip())

        def _component_count(items: List[discord.ui.Item]) -> int:
            total = 1  # Container 本體
            for it in items:
                if isinstance(it, ui.Section):
                    total += 3
                elif isinstance(it, ui.MediaGallery):
                    total += 1 + len(it.items)
                else:
                    total += 1
            return total

        if _component_count(container_children) > 38:
            footer_sep_idx = len(container_children) - 2 if (has_footer and len(container_children) >= 2) else -1
            container_children = [
                it for i, it in enumerate(container_children)
                if not isinstance(it, ui.Separator) or i == footer_sep_idx
            ]
        if _component_count(container_children) > 38:
            merged: List[discord.ui.Item] = []
            for it in container_children:
                if (
                    merged
                    and isinstance(it, ui.TextDisplay)
                    and isinstance(merged[-1], ui.TextDisplay)
                    and not (has_footer and it is container_children[-1])
                ):
                    combined = f"{merged[-1].content}\n\n{it.content}"
                    if len(combined) <= 3850:
                        merged[-1] = ui.TextDisplay(combined)
                        continue
                merged.append(it)
            container_children = merged

        if not container_children:
            container_children.append(ui.TextDisplay("（無回覆內容）"))

        container = ui.Container(*container_children, accent_color=color)
        view.add_item(container)
        return view

    def _build_ai_embed(
        self,
        response_text: str,
        footer_text: Optional[str] = None,
        image_url: Optional[str] = None,
        table_files: Optional[List[discord.File]] = None,
        color: int = 0x5865F2,
    ) -> discord.Embed:
        """傳統 Embed 降級回退方法（若 Components V2 渲染例外時使用）。"""
        clean_response = MEDIA_IMAGE_TOKEN_RE.sub('', response_text).rstrip()
        if not clean_response:
            clean_response = "（無回覆內容）"

        if footer_text and footer_text.strip():
            divider = "─" * 36
            footer_block = f"\n\n-# {divider}\n-# {footer_text.strip()}"
            max_len = 4096 - len(footer_block)
            if len(clean_response) > max_len:
                clean_response = f"{clean_response[:max_len - 3]}..."
            desc = f"{clean_response}{footer_block}"
        else:
            if len(clean_response) > 4096:
                clean_response = f"{clean_response[:4093]}..."
            desc = clean_response

        embed = discord.Embed(description=desc, color=color)
        if image_url:
            embed.set_thumbnail(url=image_url)
        if table_files and len(table_files) > 0:
            embed.set_image(url=f"attachment://{table_files[0].filename}")
        return embed

    def _split_plain_ai_chunks(
        self,
        raw_text: str,
        *,
        footer_text: str = "",
        max_chars: int = 1950,
    ) -> List[str]:
        """將停用 Container 時的 AI 純文字回覆依 2000 字元上限分段，並於最後一段附加統計列。"""
        cleaned = MEDIA_IMAGE_TOKEN_RE.sub("", raw_text or "").strip() or "（無回覆內容）"
        footer_block = f"\n\n-# {footer_text.strip()}" if footer_text and footer_text.strip() else ""
        limit = max(200, min(1950, int(max_chars)))

        chunks: List[str] = []
        remaining = cleaned
        while remaining:
            if len(remaining) <= limit:
                chunks.append(remaining)
                break
            window = remaining[:limit]
            split_at = -1
            for sep in ("\n\n", "\n", " "):
                pos = window.rfind(sep)
                if pos > limit // 2:
                    split_at = pos + len(sep)
                    break
            if split_at <= 0:
                split_at = limit
            part = remaining[:split_at].rstrip()
            if part:
                chunks.append(part)
            remaining = remaining[split_at:].lstrip()

        if not chunks:
            chunks = ["（無回覆內容）"]

        if footer_block:
            if len(chunks[-1]) + len(footer_block) <= 2000:
                chunks[-1] = f"{chunks[-1]}{footer_block}"
            else:
                chunks.append(footer_block.lstrip("\n"))
        return chunks

    async def _send_plain_text_chunks(
        self,
        *,
        target: Any,
        clean_response: str,
        footer_text: str,
        all_files: List[discord.File],
        is_interaction: bool,
        existing_status_message: Optional[Any],
        edit_original_interaction: bool,
        fallback_guild: Any,
        fallback_channel: Any,
    ) -> None:
        """停用 Container 時改以一般純文字訊息發送 AI 回覆（支援進度訊息原地編輯與 2000 字元分段）。"""
        chunks = self._split_plain_ai_chunks(clean_response, footer_text=footer_text)
        total_chunks = len(chunks)
        first_files = all_files[:10]
        pending_extra = all_files[10:]

        for idx, chunk_text in enumerate(chunks):
            is_first = (idx == 0)
            cur_files = first_files if (is_first and first_files) else None
            if cur_files:
                for f in cur_files:
                    try:
                        f.fp.seek(0)
                    except Exception:
                        pass

            sent_msg = None
            if is_interaction:
                if is_first and edit_original_interaction:
                    edit_kw: Dict[str, Any] = {
                        "content": chunk_text,
                        "allowed_mentions": _NO_MENTIONS,
                    }
                    if cur_files:
                        edit_kw["attachments"] = cur_files
                    sent_msg = await target.edit_original_response(**edit_kw)
                elif cur_files:
                    sent_msg = await target.followup.send(
                        content=chunk_text, files=cur_files, wait=True, allowed_mentions=_NO_MENTIONS
                    )
                else:
                    sent_msg = await target.followup.send(
                        content=chunk_text, wait=True, allowed_mentions=_NO_MENTIONS
                    )
            else:
                if is_first:
                    if callable(getattr(existing_status_message, "edit", None)):
                        edit_kw = {
                            "content": chunk_text,
                            "allowed_mentions": _NO_MENTIONS,
                        }
                        if cur_files:
                            edit_kw["attachments"] = cur_files
                        sent_msg = await existing_status_message.edit(**edit_kw)
                    elif cur_files:
                        sent_msg = await target.reply(
                            content=chunk_text, files=cur_files, mention_author=False, allowed_mentions=_NO_MENTIONS
                        )
                    else:
                        sent_msg = await target.reply(
                            content=chunk_text, mention_author=False, allowed_mentions=_NO_MENTIONS
                        )
                else:
                    if cur_files:
                        sent_msg = await target.channel.send(
                            content=chunk_text, files=cur_files, allowed_mentions=_NO_MENTIONS
                        )
                    else:
                        sent_msg = await target.channel.send(
                            content=chunk_text, allowed_mentions=_NO_MENTIONS
                        )

            if sent_msg is not None:
                self._record_ai_message(getattr(sent_msg, "id", None))
                self._notify_music_panel_bump(
                    sent_msg,
                    fallback_guild=fallback_guild,
                    fallback_channel=fallback_channel,
                )

        # 若極端情況下總附件超過 10 個，補送剩餘附件訊息
        if pending_extra:
            for ef in pending_extra[:10]:
                try:
                    ef.fp.seek(0)
                except Exception:
                    pass
            if is_interaction:
                extra_msg = await target.followup.send(
                    files=pending_extra[:10], wait=True, allowed_mentions=_NO_MENTIONS
                )
            else:
                extra_msg = await target.channel.send(
                    files=pending_extra[:10], allowed_mentions=_NO_MENTIONS
                )
            if extra_msg is not None:
                self._notify_music_panel_bump(
                    extra_msg,
                    fallback_guild=fallback_guild,
                    fallback_channel=fallback_channel,
                )

    async def _send_ai_response_chunks(
        self,
        target: Any,
        clean_response: str,
        footer_text: str,
        image_url: Optional[str] = None,
        files: Optional[List[discord.File]] = None,
        is_interaction: bool = True,
        extra_files: Optional[List[discord.File]] = None,
        existing_status_message: Optional[Any] = None,
        edit_original_interaction: bool = False,
        use_container: bool = True,
    ) -> None:
        """超出字數、圖片數或元件上限時自動切割訊息並分成多個 Container 發送；停用 Container 時改發純文字。"""
        if not use_container:
            fallback_guild = getattr(target, "guild", None)
            fallback_channel = getattr(target, "channel", None)
            all_files = list(files or []) + list(extra_files or [])
            try:
                await self._send_plain_text_chunks(
                    target=target,
                    clean_response=clean_response,
                    footer_text=footer_text,
                    all_files=all_files,
                    is_interaction=is_interaction,
                    existing_status_message=existing_status_message,
                    edit_original_interaction=edit_original_interaction,
                    fallback_guild=fallback_guild,
                    fallback_channel=fallback_channel,
                )
            finally:
                has_extra_images = any(
                    str(getattr(ef, "filename", "")).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
                    for ef in (extra_files or [])
                )
                _close_discord_files(files)
                _close_discord_files(extra_files)
                if files or has_extra_images:
                    _try_trim_process_memory()
            return
        chunks = split_ai_response_chunks(
            clean_response,
            max_chars=3500,
            max_images=8,
            max_components=34,
        )
        if not chunks:
            chunks = ["（無回覆內容）"]

        total_chunks = len(chunks)

        # 建立檔名映射，並找出各 chunk 明確引用的檔案以免第一則誤搶後續 Container 的附件
        file_map = {f.filename: f for f in (files or [])}
        all_chunk_referenced = {
            fname for ch in chunks for fname in MEDIA_IMAGE_TOKEN_RE.findall(ch)
        }
        allocated_files = set()
        pending_extra = list(extra_files or [])
        fallback_guild = getattr(target, "guild", None)
        fallback_channel = getattr(target, "channel", None)

        try:
            for idx, chunk in enumerate(chunks):
                is_first = (idx == 0)
                is_last = (idx == total_chunks - 1)
                # 關鍵：footer 永遠放在訊息尾端（最後一則 container）！
                cur_footer = footer_text if is_last else None
                cur_image = image_url if is_first else None

                # 找出此 chunk 內引用的所有 table / math image 檔名
                needed_filenames = MEDIA_IMAGE_TOKEN_RE.findall(chunk)
                chunk_files: List[discord.File] = []
                for fname in needed_filenames:
                    if fname in file_map and fname not in allocated_files and len(chunk_files) < 10:
                        chunk_files.append(file_map[fname])
                        allocated_files.add(fname)

                # 若是第一則訊息，僅補入完全未被任何 chunk 引用的孤兒附件，絕不搶走後續 Container 的圖片
                if is_first:
                    for fname, f in file_map.items():
                        if fname not in allocated_files and fname not in all_chunk_referenced and len(chunk_files) < 10:
                            chunk_files.append(f)
                            allocated_files.add(fname)

                # 若為最後一則訊息且仍有工具產生的附件（如 TTS MP3），併入最後一則 Container 並建立 ui.File 參考
                chunk_extra_names: List[str] = []
                if is_last and pending_extra:
                    remaining_extras: List[discord.File] = []
                    for ef in pending_extra:
                        if len(chunk_files) < 10:
                            chunk_files.append(ef)
                            chunk_extra_names.append(ef.filename)
                        else:
                            remaining_extras.append(ef)
                    pending_extra = remaining_extras

                cur_files = chunk_files if chunk_files else None

                # 確保檔案讀取指標歸零
                if cur_files:
                    for f in cur_files:
                        try:
                            f.fp.seek(0)
                        except Exception:
                            pass

                # 優先嘗試 Components V2 LayoutView
                sent_v2 = False
                sent_msg = None
                try:
                    layout_view = self._build_ai_components_v2_view(
                        clean_response=chunk,
                        footer_text=cur_footer,
                        image_url=cur_image,
                        extra_file_names=chunk_extra_names or None,
                    )
                    if is_interaction:
                        if is_first and edit_original_interaction:
                            edit_kw: Dict[str, Any] = {
                                "content": None,
                                "view": layout_view,
                                "allowed_mentions": _NO_MENTIONS,
                            }
                            if cur_files:
                                edit_kw["attachments"] = cur_files
                            sent_msg = await target.edit_original_response(**edit_kw)
                        elif cur_files:
                            sent_msg = await target.followup.send(
                                view=layout_view, files=cur_files, wait=True, allowed_mentions=_NO_MENTIONS
                            )
                        else:
                            sent_msg = await target.followup.send(
                                view=layout_view, wait=True, allowed_mentions=_NO_MENTIONS
                            )
                    else:
                        if is_first:
                            if callable(getattr(existing_status_message, "edit", None)):
                                edit_kw = {
                                    "content": None,
                                    "view": layout_view,
                                    "allowed_mentions": _NO_MENTIONS,
                                }
                                if cur_files:
                                    edit_kw["attachments"] = cur_files
                                sent_msg = await existing_status_message.edit(**edit_kw)
                            elif cur_files:
                                sent_msg = await target.reply(
                                    view=layout_view, files=cur_files, mention_author=False, allowed_mentions=_NO_MENTIONS
                                )
                            else:
                                sent_msg = await target.reply(
                                    view=layout_view, mention_author=False, allowed_mentions=_NO_MENTIONS
                                )
                        else:
                            if cur_files:
                                sent_msg = await target.channel.send(
                                    view=layout_view, files=cur_files, allowed_mentions=_NO_MENTIONS
                                )
                            else:
                                sent_msg = await target.channel.send(
                                    view=layout_view, allowed_mentions=_NO_MENTIONS
                                )
                    sent_v2 = True
                except Exception as v2_err:
                    print(f"⚠️ Components V2 渲染例外，降級為傳統 Embed 發送: {v2_err}")

                if not sent_v2:
                    if not is_interaction and is_first and existing_status_message is not None:
                        try:
                            await existing_status_message.delete()
                        except Exception:
                            pass
                    if cur_files:
                        for f in cur_files:
                            try:
                                f.fp.seek(0)
                            except Exception:
                                pass
                    image_only_files = [f for f in (cur_files or []) if f.filename not in set(chunk_extra_names)]
                    fallback_embed = self._build_ai_embed(
                        response_text=chunk,
                        footer_text=cur_footer,
                        image_url=cur_image,
                        table_files=image_only_files or None,
                    )
                    if is_interaction:
                        if cur_files:
                            sent_msg = await target.followup.send(
                                embed=fallback_embed, files=cur_files, wait=True, allowed_mentions=_NO_MENTIONS
                            )
                        else:
                            sent_msg = await target.followup.send(
                                embed=fallback_embed, wait=True, allowed_mentions=_NO_MENTIONS
                            )
                    else:
                        if is_first:
                            if cur_files:
                                sent_msg = await target.reply(
                                    embed=fallback_embed, files=cur_files, mention_author=False, allowed_mentions=_NO_MENTIONS
                                )
                            else:
                                sent_msg = await target.reply(
                                    embed=fallback_embed, mention_author=False, allowed_mentions=_NO_MENTIONS
                                )
                        else:
                            if cur_files:
                                sent_msg = await target.channel.send(
                                    embed=fallback_embed, files=cur_files, allowed_mentions=_NO_MENTIONS
                                )
                            else:
                                sent_msg = await target.channel.send(
                                    embed=fallback_embed, allowed_mentions=_NO_MENTIONS
                                )

                if sent_msg is not None:
                    self._record_ai_message(getattr(sent_msg, "id", None))
                    self._notify_music_panel_bump(
                        sent_msg,
                        fallback_guild=fallback_guild,
                        fallback_channel=fallback_channel,
                    )

            # 若極端情況下仍有超額附件未隨最後一則送出，補送一則附件訊息
            if pending_extra:
                for ef in pending_extra:
                    try:
                        ef.fp.seek(0)
                    except Exception:
                        pass
                if is_interaction:
                    extra_msg = await target.followup.send(
                        files=pending_extra[:10], wait=True, allowed_mentions=_NO_MENTIONS
                    )
                else:
                    extra_msg = await target.channel.send(
                        files=pending_extra[:10], allowed_mentions=_NO_MENTIONS
                    )
                if extra_msg is not None:
                    self._notify_music_panel_bump(
                        extra_msg,
                        fallback_guild=fallback_guild,
                        fallback_channel=fallback_channel,
                    )
        finally:
            # 確保送出圖片／語音附件後釋放 BytesIO 緩衝區，並於有圖片附件時嘗試歸還堆積記憶體
            has_extra_images = any(
                str(getattr(ef, "filename", "")).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
                for ef in (extra_files or [])
            )
            _close_discord_files(files)
            _close_discord_files(extra_files)
            if files or has_extra_images:
                _try_trim_process_memory()

    async def _send_pending_confirmations(
        self,
        target: Any,
        tool_ctx: AIToolContext,
        *,
        is_interaction: bool,
    ) -> None:
        """發送需要發起者本人確認的高風險／不可逆操作按鈕卡片（不列入 AI 對話訊息追蹤以免誤觸回覆）。"""
        initiator_id = int(getattr(tool_ctx.user, "id", 0) or 0)
        for pending in tool_ctx.pending_confirmations[:3]:
            view = AIToolConfirmView(initiator_id=initiator_id, pending=pending)
            embed = build_confirm_embed(pending)
            try:
                if is_interaction:
                    sent = await target.followup.send(
                        embed=embed, view=view, wait=True, allowed_mentions=_NO_MENTIONS
                    )
                else:
                    sent = await target.reply(
                        embed=embed, view=view, mention_author=False, allowed_mentions=_NO_MENTIONS
                    )
                view.message = sent
            except Exception as exc:
                print(f"⚠️ 發送 AI 操作確認卡片失敗: {exc}")

    async def _run_ai_turn(
        self,
        *,
        target: Any,
        user: Any,
        guild: Optional[discord.Guild],
        channel: Any,
        channel_id: int,
        base_instruction: str,
        context_messages: List[Dict[str, Any]],
        user_name: str,
        user_memory_text: str,
        prompt_summary: str,
        img_url: Optional[str],
        video_url: Optional[str] = None,
        preferred_provider_id: Optional[str],
        preferred_model: Optional[str],
        temperature: float,
        max_tokens: int,
        is_interaction: bool,
        expected_memory_epoch: Optional[int] = None,
        on_status_sent: Optional[Callable[[], Awaitable[None]]] = None,
        use_container: bool = True,
    ) -> None:
        """執行單次 AI 對話（含應用程式表情符號注入、動態工具篩選與權限驗證、回覆排版與確認卡片送出）。"""
        emoji_mgr = self._get_emoji_manager()
        app_emojis = await emoji_mgr.get_emojis(self.bot)

        status_state: Dict[str, Any] = {
            "message": None,
            "interaction_edited": False,
            "last_text": None,
        }

        async def _on_tool_status(tool_name: str, info: Dict[str, Any]) -> None:
            if tool_name == "generate_image":
                summary = str(info.get("summary") or info.get("prompt") or "").strip()
                ratio = str(info.get("aspect_ratio") or "1:1").strip()
                raw_status = (
                    f":loading: 正在生成圖片「{summary}」（`{ratio}`）…"
                    if summary
                    else f":loading: 正在生成圖片（`{ratio}`）…"
                )
            else:
                raw_status = str(info.get("text") or "").strip() or ":loading: 正在執行工具…"

            # 將進度訊息中的 :loading: 等短碼轉換為機器人的實際應用程式動態表情（無對應表情時保留原字）
            status_line = normalize_application_emojis_in_text(raw_status, app_emojis)[:1900]
            if status_state.get("last_text") == status_line:
                return
            status_state["last_text"] = status_line
            try:
                if is_interaction:
                    edited = await target.edit_original_response(
                        content=status_line, allowed_mentions=_NO_MENTIONS
                    )
                    status_state["interaction_edited"] = True
                    if edited is not None:
                        status_state["message"] = edited
                else:
                    existing_msg = status_state.get("message")
                    if existing_msg is not None:
                        await existing_msg.edit(content=status_line, allowed_mentions=_NO_MENTIONS)
                    else:
                        sent_status = await target.reply(
                            content=status_line, mention_author=False, allowed_mentions=_NO_MENTIONS
                        )
                        status_state["message"] = sent_status
                        self._notify_music_panel_bump(
                            sent_status,
                            fallback_guild=guild,
                            fallback_channel=channel,
                        )
                if on_status_sent is not None:
                    try:
                        await on_status_sent()
                    except Exception:
                        pass
            except Exception:
                pass

        tool_ctx = AIToolContext(
            bot=self.bot,
            user=user,
            guild=guild,
            channel=channel,
            is_interaction=is_interaction,
            interaction=target if is_interaction else None,
            message=target if not is_interaction else None,
            emoji_manager=emoji_mgr,
            on_tool_status=_on_tool_status,
        )

        # 將歷史對話與當前輸入分開，供意圖動態篩選工具時參考近期脈絡
        prior_history = context_messages[:-1] if len(context_messages) >= 2 else []
        tool_schemas = get_ai_tool_schemas(
            tool_ctx,
            prompt_text=prompt_summary,
            recent_context=prior_history,
        )

        # 輕量工具操作僅保留當前輸入（及緊鄰之 [引述 ...] 訊息）與最多 4 則先前歷史，降低輸入 Token
        effective_messages = context_messages
        if is_lightweight_tool_request(prompt_summary, tool_schemas) and len(context_messages) > 5:
            has_quote_turn = (
                len(context_messages) >= 2
                and isinstance(context_messages[-2], dict)
                and str(context_messages[-2].get("content", "")).startswith("[引述 ")
            )
            keep_count = 6 if has_quote_turn else 5
            effective_messages = context_messages[-keep_count:]

        has_image_gen = any(s["function"]["name"] == "generate_image" for s in tool_schemas)
        prompt_parts = [
            (base_instruction or "").strip(),
            build_caller_context_prompt(
                tool_ctx,
                has_tools=bool(tool_schemas),
                has_image_gen=has_image_gen,
            ),
            emoji_mgr.build_prompt_section(app_emojis),
        ]
        full_instruction = "\n\n".join(part for part in prompt_parts if part)

        async def _tool_exec(tool_name: str, tool_args: Dict[str, Any]) -> str:
            return await execute_ai_tool(tool_ctx, tool_name, tool_args)

        drop_tools_cb = (
            (lambda records: is_terminal_tool_round(records, tool_schemas))
            if tool_schemas
            else None
        )
        # 明確生圖請求且僅掛載 generate_image 時第 1 輪強制呼叫工具；純詢問「能否生圖」則維持 auto
        first_round_tc = (
            "required"
            if len(tool_schemas) == 1
            and has_image_gen
            and not is_pure_image_capability_question(prompt_summary)
            else None
        )

        router_kwargs: Dict[str, Any] = {
            "system_instruction": full_instruction,
            "image_url": img_url,
            "video_url": video_url,
            "preferred_provider_id": preferred_provider_id,
            "preferred_model": preferred_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "user_name": user_name,
            "tools": tool_schemas or None,
            "tool_executor": _tool_exec if tool_schemas else None,
            "should_drop_tools_next_round": drop_tools_cb,
        }
        if first_round_tc is not None:
            router_kwargs["first_round_tool_choice"] = first_round_tc

        response_text, error_msg, stats = await router.generate_chat_completion(
            effective_messages,
            **router_kwargs,
        )

        if error_msg or not response_text:
            final_err = (
                "請求逾時，請稍後再試"
                if (not error_msg or "逾時" in error_msg or "Timeout" in error_msg or "timeout" in error_msg)
                else error_msg
            )
            handled_err_edit = False
            if is_interaction and status_state.get("interaction_edited"):
                try:
                    await target.edit_original_response(content=final_err, allowed_mentions=_NO_MENTIONS)
                    handled_err_edit = True
                except Exception:
                    pass
            elif not is_interaction and status_state.get("message") is not None:
                try:
                    await status_state["message"].edit(content=final_err, allowed_mentions=_NO_MENTIONS)
                    handled_err_edit = True
                except Exception:
                    pass
            if not handled_err_edit:
                if is_interaction:
                    await target.followup.send(final_err, allowed_mentions=_NO_MENTIONS)
                else:
                    await target.reply(final_err, mention_author=False, allowed_mentions=_NO_MENTIONS)

            g_name = guild.name if guild else "私訊/未知伺服器"
            g_id = str(guild.id) if guild else "DM"
            u_id = getattr(user, "id", 0)
            asyncio.create_task(
                notify_owner_ai_fallback_failure(
                    bot=self.bot,
                    error_msg=error_msg or "請求逾時",
                    guild_name=g_name,
                    guild_id=g_id,
                    user_name=user_name,
                    user_id=u_id,
                    prompt=prompt_summary or "[圖片提問]",
                )
            )
            return

        # 僅於未執行 clear_memory 工具時原子寫入本輪對話記憶；
        # 若執行期間頻道記憶曾被外部清除（epoch 變更），則略過回寫避免覆寫已清空的記憶
        if not tool_ctx.memory_cleared:
            memory_manager.commit_turn(
                channel_id,
                user_name,
                user_memory_text,
                response_text,
                expected_epoch=expected_memory_epoch,
            )

        clean_response, table_files = _prepare_ai_output(response_text or "", app_emojis=app_emojis)
        send_entered = False
        try:
            footer_text = self._format_ai_footer(stats=stats)
            send_entered = True
            await self._send_ai_response_chunks(
                target=target,
                clean_response=clean_response,
                footer_text=footer_text,
                image_url=img_url,
                files=table_files,
                is_interaction=is_interaction,
                extra_files=tool_ctx.pending_files or None,
                existing_status_message=status_state.get("message"),
                edit_original_interaction=bool(status_state.get("interaction_edited")),
                use_container=use_container,
            )
        finally:
            if not send_entered:
                _close_discord_files(table_files)
                _close_discord_files(tool_ctx.pending_files)
                if table_files:
                    _try_trim_process_memory()

        if tool_ctx.pending_confirmations:
            await self._send_pending_confirmations(target, tool_ctx, is_interaction=is_interaction)

    # ==========================================================================
    # /ai 斜線指令 (支援文字、圖片與影片多模態附件)
    # ==========================================================================

    @app_commands.command(name="ai", description="向免費 AI 智慧多供應商閘道發問（支援文字、圖片與影片多模態）")
    @app_commands.describe(
        prompt="你想詢問 AI 的問題或對話內容",
        image="可選附帶圖片（支援 PNG/JPG/WebP/GIF，自動啟用視覺多模態分析）",
        video="可選附帶影片（支援 MP4/MOV/WebM/MKV/AVI，上限 50 MB，預設使用 MiniMax-M3.1-Flash）",
        provider="臨時指定優先使用的 AI 模型或供應商 (預設 auto 自動容錯容災鏈)",
        system_prompt="臨時覆蓋本次回答的 AI 人設指令 (留空則使用伺服器預設)",
        use_container="臨時設定本次是否使用 Container 卡片格式回覆 (留空則依伺服器設定)",
    )
    @app_commands.choices(provider=_build_ai_model_choices())
    async def ai_command(
        self,
        interaction: discord.Interaction,
        prompt: str,
        image: Optional[discord.Attachment] = None,
        video: Optional[discord.Attachment] = None,
        provider: Optional[str] = "auto",
        system_prompt: Optional[str] = None,
        use_container: Optional[bool] = None,
    ):
        clean_prompt = prompt.strip()
        if not clean_prompt and not image and not video:
            await interaction.response.send_message("請輸入提問內容或上傳圖片／影片！", ephemeral=True)
            return

        guild_id = interaction.guild_id

        # 0. 封測階段伺服器授權檢查
        if not is_guild_ai_authorized(guild_id):
            panel_view = build_panel_link_view(guild_id) if guild_id else None
            embed_unauth = discord.Embed(
                title="AI 智慧助手內部封測中",
                description=(
                    "**本伺服器尚未獲得 AI 智慧問答功能的封測使用授權。**\n\n"
                    "**封測說明**：\n"
                    "• 因目前處於初階測試階段且各免費 API 具備頻率上限，目前預設僅開放給機器人擁有者伺服器。\n"
                    "• 如需開通本伺服器權限，請聯繫機器人擁有者至後台控制面板發放封測授權！"
                ),
                color=0xf59e0b,
            )
            embed_unauth.set_footer(text="待測試穩定後將全面開放所有伺服器使用！")
            await interaction.response.send_message(embed=embed_unauth, view=panel_view, ephemeral=True)
            return

        cfg = self._get_guild_cfg(guild_id)

        # 1. 檢查伺服器是否停用 AI 功能
        if not cfg.get("is_enabled", True):
            view = build_panel_link_view(guild_id) if guild_id else None
            await interaction.response.send_message(
                "**本伺服器目前已由管理員停用 AI 智慧問答功能。**\n若需啟用，請伺服器管理員前往網頁控制面板開啟。",
                ephemeral=True,
                view=view,
            )
            return

        # 2. 檢查專屬頻道限制
        allowed_channel_id = cfg.get("channel_id")
        if allowed_channel_id and interaction.channel_id != allowed_channel_id:
            await interaction.response.send_message(
                f"本伺服器已設定 AI 專屬點歌/對話頻道，請至 <#{allowed_channel_id}> 使用 `/ai` 指令！",
                ephemeral=True,
            )
            return

        # 3. 圖片與影片格式驗證與 URL 提取（於 defer 與進入頻道排隊鎖前先完成，避免無效附件產生思考訊息）
        img_url: Optional[str] = None
        video_url: Optional[str] = None

        def _validate_video_attachment(att: discord.Attachment) -> Optional[str]:
            size = getattr(att, "size", None)
            if isinstance(size, int) and size > _MAX_VIDEO_ATTACHMENT_BYTES:
                return f"⚠️ 影片附件大小超過上限（最大 50 MB，目前約 {size / (1024 * 1024):.1f} MB）。"
            return None

        if image:
            if _is_image_attachment(image):
                img_url = image.url
            elif video is None and _is_video_attachment(image):
                size_err = _validate_video_attachment(image)
                if size_err:
                    await interaction.response.send_message(size_err, ephemeral=True)
                    return
                video_url = image.url
            else:
                await interaction.response.send_message(
                    "⚠️ 上傳的附件非支援的圖片格式 (僅支援 PNG/JPG/WebP/GIF)。",
                    ephemeral=True,
                )
                return

        if video:
            if _is_video_attachment(video):
                size_err = _validate_video_attachment(video)
                if size_err:
                    await interaction.response.send_message(size_err, ephemeral=True)
                    return
                video_url = video.url
            else:
                await interaction.response.send_message(
                    "⚠️ 上傳的附件非支援的影片格式 (僅支援 MP4/MOV/WebM/MKV/AVI)。",
                    ephemeral=True,
                )
                return

        # 4. 凍結本請求獨立快照，並於 defer 前先檢查頻道排隊席次：
        #    若排隊已滿直接以 ephemeral 初始回覆通知，避免公開 defer 後第一則 followup 忽略 ephemeral 造成公開洗版
        channel_id = interaction.channel_id
        user_name = interaction.user.display_name or interaction.user.name
        if clean_prompt:
            prompt_text = clean_prompt
            user_memory_text = clean_prompt
            prompt_summary = prompt or clean_prompt
        elif img_url and video_url:
            prompt_text = "請分析這張圖片與這段影片"
            user_memory_text = "[圖片與影片提問]"
            prompt_summary = "[圖片與影片提問]"
        elif video_url:
            prompt_text = "請分析這段影片"
            user_memory_text = "[影片提問]"
            prompt_summary = "[影片提問]"
        else:
            prompt_text = "請分析圖片"
            user_memory_text = "[圖片提問]"
            prompt_summary = "[圖片提問]"
        selected_provider = provider
        override_system_prompt = system_prompt

        channel_lock = self._try_reserve_channel_slot(channel_id)
        if channel_lock is None:
            await interaction.response.send_message(
                "⏳ 本頻道目前排隊中的 AI 請求較多，請稍候再試！",
                ephemeral=True,
            )
            return

        caught_exc: Optional[Exception] = None
        deferred = False
        try:
            # 5. 保留席次後立即延遲回覆（必須在進入頻道排隊鎖前完成，避免排隊等待超過 Discord 3 秒初次 ack 逾時）
            await interaction.response.defer(thinking=True)
            deferred = True

            async with channel_lock:
                # 6. 取得頻道鎖後才讀取最新設定、人設、記憶版本與上下文，確保嚴格 FIFO 順序不交錯
                latest_cfg = self._get_guild_cfg(guild_id)
                if not latest_cfg.get("is_enabled", True):
                    await interaction.followup.send(
                        "⚠️ 本伺服器目前已由管理員停用 AI 智慧問答功能。",
                        ephemeral=True,
                    )
                    return

                instruction = override_system_prompt or memory_manager.get_channel_persona(
                    channel_id,
                    fallback_default=latest_cfg.get("instruction") or DEFAULT_AI_INSTRUCTION,
                )
                temperature = float(latest_cfg.get("temperature", DEFAULT_AI_TEMPERATURE))
                max_tokens = int(latest_cfg.get("max_tokens", DEFAULT_AI_MAX_TOKENS))

                # 記錄本輪起始記憶版本並取得最新歷史上下文（限制輪數與單則字元上限）
                start_epoch = memory_manager.get_channel_epoch(channel_id)
                context_messages = memory_manager.get_context_messages(
                    channel_id,
                    max_turns=12,
                    max_chars_per_turn=600,
                )
                context_messages.append({"role": "user", "content": f"[{user_name}]: {prompt_text}"})

                # 7. 呼叫 Multi-Provider Router（含工具呼叫與應用程式表情符號注入）執行生成與發送
                if video_url and (not selected_provider or selected_provider == "auto"):
                    preferred_p, preferred_m = DEFAULT_VIDEO_PROVIDER_ID, DEFAULT_VIDEO_MODEL
                else:
                    preferred_p, preferred_m = _resolve_provider_and_model(
                        selected_provider,
                        str(latest_cfg.get("model") or "auto"),
                    )

                effective_use_container = (
                    bool(latest_cfg.get("use_container", True))
                    if use_container is None
                    else bool(use_container)
                )

                await self._run_ai_turn(
                    target=interaction,
                    user=interaction.user,
                    guild=interaction.guild,
                    channel=interaction.channel,
                    channel_id=channel_id,
                    base_instruction=instruction,
                    context_messages=context_messages,
                    user_name=user_name,
                    user_memory_text=user_memory_text,
                    prompt_summary=prompt_summary,
                    img_url=img_url,
                    video_url=video_url,
                    preferred_provider_id=preferred_p,
                    preferred_model=preferred_m,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    is_interaction=True,
                    expected_memory_epoch=start_epoch,
                    use_container=effective_use_container,
                )
        except Exception as exc:
            caught_exc = exc
            print(redact_secrets(traceback.format_exc()))
            print(f"⚠️ /ai 對話處理例外: {redact_secrets(str(exc))}")
            try:
                is_done_fn = getattr(interaction.response, "is_done", None)
                already_responded = bool(is_done_fn()) if callable(is_done_fn) else deferred
                if already_responded:
                    await interaction.followup.send(
                        "❌ 處理 AI 對話時發生未預期錯誤，請稍後再試！",
                        ephemeral=True,
                    )
                else:
                    await interaction.response.send_message(
                        "❌ 處理 AI 對話時發生未預期錯誤，請稍後再試！",
                        ephemeral=True,
                    )
            except Exception:
                pass
        finally:
            self._release_channel_slot(channel_id, channel_lock)

        if caught_exc is not None:
            notify_fn = getattr(self.bot, "notify_owner_error", None)
            if callable(notify_fn):
                try:
                    await notify_fn(caught_exc, interaction, extra_info="/ai 指令處理例外")
                except Exception:
                    pass

    # ==========================================================================
    # /reset 與 /ai_reset: 清除頻道對話記憶
    # ==========================================================================

    async def _handle_ai_reset(self, interaction: discord.Interaction) -> None:
        """清除當前頻道的 AI 對話記憶並回覆確認訊息。"""
        count = memory_manager.clear_channel(interaction.channel_id)
        embed = discord.Embed(
            title="頻道記憶已清除",
            description=f"已成功清除本頻道最近 **{count}** 則對話記憶！下次發問將作為全新對話起始。",
            color=0x38bdf8,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="ai_reset", description="清除當前頻道的 AI 對話記憶")
    async def ai_reset_command(self, interaction: discord.Interaction):
        await self._handle_ai_reset(interaction)

    @app_commands.command(name="reset", description="[快捷] 清除當前頻道的 AI 對話記憶")
    async def reset_shortcut_command(self, interaction: discord.Interaction):
        await self._handle_ai_reset(interaction)

    # ==========================================================================
    # /provider 與 /ai_provider: 檢視提供商在線狀態與容災鏈
    # ==========================================================================

    async def _handle_ai_provider(self, interaction: discord.Interaction) -> None:
        """組裝並傳送 AI 供應商在線狀態與容災鏈監控面板。"""
        statuses = router.get_providers_status()
        embed = discord.Embed(
            title="多供應商免費 AI 網關狀態監控",
            description=(
                "本系統採用動態多供應商容錯容災架構（Failover Gateway），調用時遇 `429 速率限制` 或服務端錯誤時，"
                "**0 秒自動無縫切換**至下一順位提供商！\n\n"
                "**文字請求鏈**：Google AI Studio ➔ NVIDIA NIM\n"
                "**圖片視覺鏈**：Google AI Studio ➔ NVIDIA NIM\n"
                f"**影片分析預設**：NVIDIA NIM (`{DEFAULT_VIDEO_MODEL}`)"
            ),
            color=0x818cf8,
        )

        for s in statuses:
            lines = [
                f"• **狀態**：{s['status_label']}",
                f"• **速率上限**：`{s['rpm_limit']}`",
                f"• **免費額度**：{s['quota']}",
                f"• **預設模型**：`{s['default_text_model']}`",
            ]
            if s['supports_vision']:
                lines.append(f"• **視覺模型**：`{s['default_vision_model']}` (支援圖片分析)")
            if s.get('supports_video') and s.get('default_video_model'):
                lines.append(f"• **影片模型**：`{s['default_video_model']}` (支援影片分析)")
            if s['last_error']:
                lines.append(f"• **最近事件**：`{s['last_error'][:60]}`")
            embed.add_field(name=s['name'], value="\n".join(lines), inline=False)

        embed.set_footer(text="動態容災智慧輪詢架構 · 炙彗JI器人")
        if interaction.guild_id:
            view = build_panel_link_view(interaction.guild_id, label="前往後台檢視 AI 配置")
            await interaction.response.send_message(embed=embed, view=view)
        else:
            await interaction.response.send_message(embed=embed)

    @app_commands.command(name="ai_provider", description="查看 AI 供應商狀態")
    async def ai_provider_command(self, interaction: discord.Interaction):
        await self._handle_ai_provider(interaction)

    @app_commands.command(name="provider", description="查看 AI 供應商狀態")
    async def provider_shortcut_command(self, interaction: discord.Interaction):
        await self._handle_ai_provider(interaction)

    # ==========================================================================
    # /persona 與 /ai_persona: 設定或清除頻道自訂人設
    # ==========================================================================

    async def _handle_ai_persona(
        self,
        interaction: discord.Interaction,
        instruction: Optional[str] = None,
        clear: Optional[bool] = False,
    ) -> None:
        """檢視、設定或清除當前頻道的 AI 專屬人設。"""
        channel_id = interaction.channel_id
        if clear:
            memory_manager.reset_channel_persona(channel_id)
            await interaction.response.send_message("已清除本頻道的專屬人設，恢復套用伺服器預設人設！")
            return

        if instruction and instruction.strip():
            memory_manager.set_channel_persona(channel_id, instruction.strip())
            embed = discord.Embed(
                title="頻道專屬人設已更新",
                description=f"本頻道後續對話將使用以下自訂人設：\n```\n{instruction.strip()}\n```",
                color=0xa855f7,
            )
            embed.set_footer(text="提示：可使用 /ai_persona clear:True 隨時還原")
            await interaction.response.send_message(embed=embed)
        else:
            cur_persona = memory_manager.get_channel_persona(channel_id, fallback_default="（未設定，套用伺服器預設）")
            await interaction.response.send_message(f"**當前頻道自訂人設**：\n```{cur_persona}```")

    @app_commands.command(name="ai_persona", description="設定當前頻道的 AI 人設")
    @app_commands.describe(
        instruction="為當前頻道自訂的人設指令 (留空且 clear=True 則還原為伺服器預設)",
        clear="設為 True 則清除頻道專屬人設，恢復使用本伺服器控制面板預設人設",
    )
    async def ai_persona_command(
        self,
        interaction: discord.Interaction,
        instruction: Optional[str] = None,
        clear: Optional[bool] = False,
    ):
        await self._handle_ai_persona(interaction, instruction, clear)

    @app_commands.command(name="persona", description="[快捷] 查看或設定當前頻道 AI 人設")
    @app_commands.describe(instruction="為當前頻道自訂的人設指令", clear="設為 True 則清除頻道專屬人設")
    async def persona_shortcut_command(self, interaction: discord.Interaction, instruction: Optional[str] = None, clear: Optional[bool] = False):
        await self._handle_ai_persona(interaction, instruction, clear)

    # ==========================================================================
    # /ai_config 斜線指令：快速檢視當前伺服器配置
    # ==========================================================================

    @app_commands.command(name="ai_config", description="查看伺服器的 AI 設定")
    async def ai_config_command(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        cfg = self._get_guild_cfg(guild_id)

        status_text = "啟用中" if cfg.get("is_enabled", True) else "已停用"
        model_name = cfg.get("model", DEFAULT_AI_MODEL)
        inst_preview = cfg.get("instruction", DEFAULT_AI_INSTRUCTION)
        if len(inst_preview) > 120:
            inst_preview = inst_preview[:117] + "..."
        chan_id = cfg.get("channel_id")
        channel_text = f"<#{chan_id}>" if chan_id else "所有文字頻道皆可使用"
        temp = cfg.get("temperature", DEFAULT_AI_TEMPERATURE)
        tokens = cfg.get("max_tokens", DEFAULT_AI_MAX_TOKENS)
        container_text = "Container 卡片格式" if cfg.get("use_container", True) else "一般純文字訊息"

        is_auth = is_guild_ai_authorized(guild_id)
        auth_text = "已開通封測授權" if is_auth else "未授權 (內部封測中)"

        embed = discord.Embed(
            title="伺服器 AI 智慧助手配置狀態",
            description="管理員可隨時透過 `/ai_settings` 指令或點擊下方按鈕前往「網頁控制面板」即時自訂 AI 人設與預設模式！",
            color=0xa78bfa,
        )
        embed.add_field(name="封測授權狀態", value=auth_text, inline=True)
        embed.add_field(name="功能狀態", value=status_text, inline=True)
        embed.add_field(name="預設引擎", value=f"`{model_name}`", inline=True)
        embed.add_field(name="限定頻道", value=channel_text, inline=True)
        embed.add_field(name="回覆格式", value=container_text, inline=True)
        embed.add_field(name="創意度 (Temperature)", value=f"`{temp}`", inline=True)
        embed.add_field(name="最大長度 (Max Tokens)", value=f"`{tokens}`", inline=True)
        embed.add_field(name="目前人設指令 (Instruction)", value=f"```\n{inst_preview}\n```", inline=False)
        embed.set_footer(text="Multi-Provider Failover Gateway · 炙彗JI器人")

        if guild_id:
            view = build_panel_link_view(guild_id, label="前往控制面板自訂 AI 人設")
            await interaction.response.send_message(embed=embed, view=view)
        else:
            await interaction.response.send_message(embed=embed)

    # ==========================================================================
    # /ai_settings 斜線指令：伺服器管理員自訂
    # ==========================================================================

    @app_commands.command(
        name="ai_settings",
        description="[管理員] 設定本伺服器的預設 AI 提供商/模型與人設指令",
    )
    @app_commands.describe(
        model="選擇本伺服器預設使用的 AI 提供商與模型",
        instruction="自訂本伺服器的 AI 人設指令 (System Instruction)",
        channel="限定 AI 對話的專屬文字頻道 (留空則不限制頻道)",
        clear_channel="設為 True 則解除頻道限制（所有文字頻道皆可使用）",
        temperature="設定創意度 (0.0 ~ 1.0，預設 0.7)",
        max_tokens="設定最大回覆 Token 限制 (100 ~ 4000，預設 3000)",
        enabled="是否啟用本伺服器的 AI 智慧問答功能",
        use_container="是否預設使用 Container 卡片格式回覆（False 則改為一般純文字訊息）",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(model=_build_ai_model_choices())
    async def ai_settings_command(
        self,
        interaction: discord.Interaction,
        model: Optional[str] = None,
        instruction: Optional[str] = None,
        channel: Optional[discord.TextChannel] = None,
        clear_channel: Optional[bool] = False,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        enabled: Optional[bool] = None,
        use_container: Optional[bool] = None,
    ):
        if not interaction.guild_id:
            await interaction.response.send_message("❌ 此指令僅限在伺服器中使用！", ephemeral=True)
            return

        guild_id = interaction.guild_id

        # 封測階段伺服器授權檢查
        if not is_guild_ai_authorized(guild_id):
            panel_view = build_panel_link_view(guild_id) if guild_id else None
            embed_unauth = discord.Embed(
                title="AI 智慧助手內部封測中",
                description=(
                    "**本伺服器尚未獲得 AI 智慧助手封測授權，無法修改相關設定。**\n\n"
                    "請聯繫機器人擁有者/管理員在後台控制面板發放本伺服器的 AI 封測授權後再進行設定！"
                ),
                color=0xf59e0b,
            )
            await interaction.response.send_message(embed=embed_unauth, view=panel_view, ephemeral=True)
            return

        if not interaction.user.guild_permissions.manage_guild and not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("你需要具備「管理伺服器」權限才能使用此設定指令！", ephemeral=True)
            return

        cfg = dict(self._get_guild_cfg(guild_id))

        updates = []
        if model is not None:
            cfg["model"] = model.strip()
            updates.append(f"• **預設引擎**：`{cfg['model']}`")

        if instruction is not None:
            cfg["instruction"] = instruction.strip()
            updates.append(f"• **人設指令**：已更新（長度 {len(cfg['instruction'])} 字元）")

        if clear_channel:
            cfg["channel_id"] = None
            updates.append("• **頻道限制**：已解除（所有文字頻道皆可使用）")
        elif channel is not None:
            cfg["channel_id"] = channel.id
            updates.append(f"• **限定頻道**：{channel.mention}")

        if temperature is not None:
            cfg["temperature"] = max(0.0, min(1.0, float(temperature)))
            updates.append(f"• **創意度**：`{cfg['temperature']}`")

        if max_tokens is not None:
            cfg["max_tokens"] = max(100, min(4000, int(max_tokens)))
            updates.append(f"• **最大長度**：`{cfg['max_tokens']}` Tokens")

        if enabled is not None:
            cfg["is_enabled"] = bool(enabled)
            updates.append(f"• **AI 功能**：{'已啟用' if cfg['is_enabled'] else '已停用'}")

        if use_container is not None:
            cfg["use_container"] = bool(use_container)
            updates.append(f"• **回覆格式**：{'Container 卡片格式' if cfg['use_container'] else '一般純文字訊息'}")

        if not updates:
            await interaction.response.send_message(
                "未提供任何需要變更的設定參數。可使用 `/ai_config` 檢視當前設定狀態。",
                ephemeral=True,
            )
            return

        save_guild_ai_settings(str(guild_id), cfg)
        self.reload_settings()

        embed = discord.Embed(
            title="伺服器 AI 設定已成功更新！",
            description="\n".join(updates),
            color=discord.Color.green(),
        )
        embed.set_footer(text="設定已即時同步至資料庫與網頁控制面板")
        view = build_panel_link_view(guild_id, label="前往控制面板查看")
        await interaction.response.send_message(embed=embed, view=view)

    # ==========================================================================
    # @機器人 提及 / 直接回覆 / 專屬頻道對話事件監聽器
    # ==========================================================================

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """當成員在文字頻道標記 @機器人、直接回覆機器人訊息或在專屬 AI 頻道發言時觸發自然對話。"""
        # 忽略機器人自身訊息或來自其他 Bot 的訊息
        if message.author.bot:
            return

        # 忽略 Discord 轉發（Forward）訊息，避免將轉發的 AI 訊息誤判為對機器人的回覆或提問
        if _is_forwarded_message(message):
            return

        bot_user = self.bot.user
        if not bot_user:
            return

        guild = message.guild
        # 僅處理伺服器文字頻道，私訊（DM）不自動觸發 AI 對話呼叫
        if guild is None or isinstance(message.channel, discord.DMChannel):
            return
        guild_id = guild.id

        # 封測階段授權檢查 (未獲授權之伺服器不觸發)
        if not is_guild_ai_authorized(guild_id):
            return

        cfg = self._get_guild_cfg(guild_id)
        if not cfg.get("is_enabled", True):
            return

        # 檢查訊息內文是否明確輸入 @機器人 標註（區別於 Discord 回覆訊息時自動附加的被回覆者 mention）
        is_explicitly_mentioned = bool(re.search(rf'<@!?{bot_user.id}>', message.content or ''))
        is_mentioned = is_explicitly_mentioned or (bot_user in message.mentions and message.reference is None)
        is_reply_to_bot = False
        ref_msg = None

        if message.reference and message.reference.message_id:
            ref_msg_id = message.reference.message_id
            ref_channel_id = getattr(message.reference, "channel_id", None)
            if ref_channel_id in (None, message.channel.id):
                resolved = message.reference.resolved
                if isinstance(resolved, discord.Message):
                    ref_msg = resolved
                elif not resolved or not isinstance(resolved, discord.DeletedReferencedMessage):
                    try:
                        ref_msg = await message.channel.fetch_message(ref_msg_id)
                    except Exception:
                        ref_msg = None

                if ref_msg and ref_msg.author.id == bot_user.id:
                    # 先判定用戶回覆的是 AI 產生的訊息還是一般訊息（如自動回覆訊息、限時訊息等）
                    # 若非 AI 訊息則無需呼叫 AI 的 API 進行回覆
                    if not self._is_ai_generated_message(ref_msg):
                        return
                    is_reply_to_bot = True
                elif ref_msg is None:
                    # 若被回覆的原訊息已被刪除（例如剛到期的限時訊息），檢查 ID 是否屬於已知的非 AI 訊息或 AI 訊息
                    if self._is_known_non_ai_message_id(ref_msg_id):
                        return
                    if ref_msg_id in self._get_ai_message_ids():
                        is_reply_to_bot = True

        dedicated_channel_id = cfg.get("channel_id")
        is_in_dedicated_channel = dedicated_channel_id and (message.channel.id == dedicated_channel_id)

        # 僅在提及機器人、回覆 AI 訊息或在專屬 AI 頻道時觸發（不包含私訊 DM）
        should_respond = is_mentioned or is_reply_to_bot or is_in_dedicated_channel
        if not should_respond:
            return

        # 濾除 @機器人 標註後的實際文字
        clean_content = re.sub(rf'<@!?{bot_user.id}>', '', message.content or '').strip()

        # 檢查是否有圖片或影片附件 (優先使用當前訊息的附件)
        img_url: Optional[str] = None
        video_url: Optional[str] = None
        oversized_video_msg: Optional[str] = None
        for att in message.attachments:
            if not img_url and _is_image_attachment(att):
                img_url = att.url
            elif not video_url and _is_video_attachment(att):
                size = getattr(att, "size", None)
                if isinstance(size, int) and size > _MAX_VIDEO_ATTACHMENT_BYTES:
                    oversized_video_msg = f"⚠️ 影片附件大小超過上限（最大 50 MB，目前約 {size / (1024 * 1024):.1f} MB）。"
                else:
                    video_url = att.url

        # 若當前訊息未附帶圖片或影片，但用戶正在回覆某一則訊息，自動抓取被回覆訊息中帶有的媒體
        if (not img_url or not video_url) and ref_msg:
            # 1. 優先檢查被回覆訊息的附件（略過 AI 自身渲染產生的 table_*.png / math_*.png 圖片）
            for att in ref_msg.attachments:
                fn = (getattr(att, "filename", None) or "").lower()
                if ref_msg.author.id == bot_user.id and RENDERED_MEDIA_FILENAME_PATTERN.match(fn):
                    continue
                if not img_url and _is_image_attachment(att):
                    img_url = att.url
                elif not video_url and _is_video_attachment(att):
                    size = getattr(att, "size", None)
                    if isinstance(size, int) and size > _MAX_VIDEO_ATTACHMENT_BYTES:
                        if not oversized_video_msg:
                            oversized_video_msg = f"⚠️ 被回覆的影片附件大小超過上限（最大 50 MB，目前約 {size / (1024 * 1024):.1f} MB）。"
                    else:
                        video_url = att.url
            # 2. 若無附件圖片，檢查被回覆訊息中的 Embeds 圖片或縮圖
            if not img_url and ref_msg.embeds:
                for emb in ref_msg.embeds:
                    if emb.image and emb.image.url:
                        img_url = emb.image.url
                        break
                    elif emb.thumbnail and emb.thumbnail.url:
                        img_url = emb.thumbnail.url
                        break

        if oversized_video_msg and not video_url and not img_url and not clean_content:
            try:
                await message.reply(oversized_video_msg, mention_author=False, allowed_mentions=_NO_MENTIONS)
            except Exception:
                pass
            return

        # 若僅標註卻無文字亦無圖片或影片，發送親切引導問候；非明確 @機器人 標註（例如僅回覆貼圖或空白訊息）則不觸發罐頭訊息
        if not clean_content and not img_url and not video_url:
            if not is_mentioned:
                return
            greeting = (
                f"嗨 {message.author.mention}！有什麼我可以幫忙的嗎？\n"
                "你可以直接在訊息中提及我並輸入問題、上傳圖片或影片，或使用 `/ai` 指令開始智慧對話！\n"
                "提示：使用 `/ai_provider` 可即時檢視 Gemini 與 NVIDIA 等免費 AI 引擎的在線狀態。"
            )
            try:
                sent_greeting = await message.reply(greeting, mention_author=False, allowed_mentions=_NO_MENTIONS)
                self._record_ai_message(getattr(sent_greeting, "id", None))
                self._notify_music_panel_bump(
                    sent_greeting,
                    fallback_guild=message.guild,
                    fallback_channel=message.channel,
                )
            except Exception:
                pass
            return

        # 凍結本請求獨立快照（避免排隊等待期間受後續新訊息影響）
        channel_id = message.channel.id
        user_name = message.author.display_name or message.author.name
        quoted_ref_entry: Optional[Dict[str, str]] = None
        if ref_msg and ref_msg.author.id != bot_user.id:
            ref_author = ref_msg.author.display_name or ref_msg.author.name
            ref_text = (getattr(ref_msg, "clean_content", None) or "").strip()
            if ref_text:
                quoted_ref_entry = {
                    "role": "user",
                    "content": f"[引述 {ref_author} 的訊息]: {ref_text}",
                }
        if clean_content:
            prompt_text = clean_content
            user_memory_text = clean_content
            prompt_summary = clean_content
        elif img_url and video_url:
            prompt_text = "請分析這張圖片與這段影片"
            user_memory_text = "[圖片與影片提問]"
            prompt_summary = "[圖片與影片提問]"
        elif video_url:
            prompt_text = "請分析這段影片"
            user_memory_text = "[影片提問]"
            prompt_summary = "[影片提問]"
        else:
            prompt_text = "請分析這張圖片"
            user_memory_text = "[圖片提問]"
            prompt_summary = "[圖片提問]"

        # 進入按頻道隔離的 FIFO 序列鎖（超額時立即友善提示，不覆蓋或取消前面進行中的請求）
        channel_lock = self._try_reserve_channel_slot(channel_id)
        if channel_lock is None:
            try:
                await message.reply(
                    "⏳ 本頻道目前排隊中的 AI 請求較多，請稍候再試！",
                    mention_author=False,
                    allowed_mentions=_NO_MENTIONS,
                )
            except Exception:
                pass
            return

        caught_exc: Optional[Exception] = None
        try:
            async with channel_lock:
                # 取得頻道鎖後才讀取最新設定、人設、記憶版本與上下文，確保前後對話順序精確且多則 Container 不交錯
                latest_cfg = self._get_guild_cfg(guild_id)
                if not latest_cfg.get("is_enabled", True):
                    return

                instruction = memory_manager.get_channel_persona(
                    channel_id,
                    fallback_default=latest_cfg.get("instruction") or DEFAULT_AI_INSTRUCTION,
                )
                temperature = float(latest_cfg.get("temperature", DEFAULT_AI_TEMPERATURE))
                max_tokens = int(latest_cfg.get("max_tokens", DEFAULT_AI_MAX_TOKENS))

                # 記錄本輪起始記憶版本並構建最新上下文列表（限制輪數與單則字元上限）
                start_epoch = memory_manager.get_channel_epoch(channel_id)
                context_messages = memory_manager.get_context_messages(
                    channel_id,
                    max_turns=12,
                    max_chars_per_turn=600,
                )

                # 若用戶回覆了某則訊息且該訊息有文字內容，將其附帶為參考上下文（非機器人自身訊息，避免重複記錄）
                if quoted_ref_entry is not None:
                    context_messages.append(dict(quoted_ref_entry))

                context_messages.append({"role": "user", "content": f"[{user_name}]: {prompt_text}"})

                # 解析伺服器預設模型與提供商（含影片輸入時預設優先路由至 MiniMax-M3.1-Flash）
                if video_url:
                    configured_p, configured_m = DEFAULT_VIDEO_PROVIDER_ID, DEFAULT_VIDEO_MODEL
                else:
                    configured_p, configured_m = _resolve_provider_and_model(
                        None,
                        str(latest_cfg.get("model") or "auto"),
                    )

                # 打字動態與調用 Router（一旦送出工具進度即停止背景「正在輸入中」指示）
                typing_cm = message.channel.typing()
                typing_active = False

                async def _stop_typing() -> None:
                    nonlocal typing_active
                    if typing_active:
                        typing_active = False
                        try:
                            await typing_cm.__aexit__(None, None, None)
                        except Exception:
                            pass

                await typing_cm.__aenter__()
                typing_active = True
                try:
                    await self._run_ai_turn(
                        target=message,
                        user=message.author,
                        guild=message.guild,
                        channel=message.channel,
                        channel_id=channel_id,
                        base_instruction=instruction,
                        context_messages=context_messages,
                        user_name=user_name,
                        user_memory_text=user_memory_text,
                        prompt_summary=prompt_summary,
                        img_url=img_url,
                        video_url=video_url,
                        preferred_provider_id=configured_p,
                        preferred_model=configured_m,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        is_interaction=False,
                        expected_memory_epoch=start_epoch,
                        on_status_sent=_stop_typing,
                        use_container=bool(latest_cfg.get("use_container", True)),
                    )
                finally:
                    await _stop_typing()
        except Exception as exc:
            caught_exc = exc
            print(redact_secrets(traceback.format_exc()))
            print(f"⚠️ @機器人 AI 對話處理例外: {redact_secrets(str(exc))}")
            try:
                await message.reply(
                    "❌ 處理 AI 對話時發生未預期錯誤，請稍後再試！",
                    mention_author=False,
                    allowed_mentions=_NO_MENTIONS,
                )
            except Exception:
                pass
        finally:
            self._release_channel_slot(channel_id, channel_lock)

        if caught_exc is not None:
            notify_fn = getattr(self.bot, "notify_owner_error", None)
            if callable(notify_fn):
                try:
                    await notify_fn(caught_exc, None, extra_info="@機器人 AI 對話處理例外")
                except Exception:
                    pass


async def setup(bot: commands.Bot):
    await bot.add_cog(AI(bot))
