"""AI 模型拆分（含 Gemini Hydrogen 與預設 Flash-Lite）及 LaTeX 自動格式化離線單元測試。"""
# pyright: reportMissingImports=false

import asyncio
import collections
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cogs.database as db_mod
from cogs.ai import (
    AI,
    AI_FOOTER_PATTERN,
    MEDIA_IMAGE_TOKEN_RE,
    RENDERED_MEDIA_FILENAME_PATTERN,
    _build_ai_model_choices,
    _is_forwarded_message,
    _prepare_ai_output,
    _resolve_provider_and_model,
    split_ai_response_chunks,
)
from cogs.ai_tools import ApplicationEmojiManager
from cogs.database import AI_PROVIDER_MODELS
from cogs.latex_formatter import format_latex_expression, format_latex_in_text
from cogs.latex_renderer import extract_and_render_latex_formulas, render_latex_to_image
import cogs.llm_router as llm_router_mod
from cogs.llm_router import (
    DEPRECATED_MODEL_MAPPING,
    MultiProviderLLMRouter,
    _gemini_reasoning_effort,
    _infer_provider_from_model,
)
from cogs.memory import memory_manager
from cogs.table_renderer import _split_table_pipes, extract_and_render_markdown_tables, strip_cell_markdown


def test_gemini_models_split_and_defaults():
    """驗證 Gemini 模型已拆分為獨立選項，預設為最新 Flash-Lite 並納入 Hydrogen。"""
    assert len(AI_PROVIDER_MODELS) <= 25
    ids = [m["id"] for m in AI_PROVIDER_MODELS]

    assert "gemini:gemini-3.5-flash-lite" in ids
    assert "gemini:gemini-4-hydrogen" in ids
    expected_split = [
        "gemini:gemini-3.8-flash",
        "gemini:gemini-3.7-flash",
        "gemini:gemini-3.6-flash",
        "gemini:gemini-3.5-flash",
        "gemini:gemini-3-flash-preview",
        "gemini:gemini-3.1-flash-lite",
        "gemini:gemini-2.5-flash",
        "gemini:gemini-flash-latest",
        "gemini:gemini-flash-lite-latest",
    ]
    for model_id in expected_split:
        assert model_id in ids, f"缺少獨立模型選項: {model_id}"

    # 預設 Gemini 項目應排在第一位 Gemini 模型
    gemini_entries = [m for m in AI_PROVIDER_MODELS if m.get("provider") == "gemini"]
    assert gemini_entries[0]["id"] == "gemini:gemini-3.5-flash-lite"

    # 斜線指令選單符合 Discord 上限規定
    choices = _build_ai_model_choices()
    assert len(choices) == len(AI_PROVIDER_MODELS)
    assert all(len(c.name) <= 100 for c in choices)
    choice_values = [c.value for c in choices]
    assert "gemini:gemini-3.5-flash-lite" in choice_values
    assert "gemini:gemini-4-hydrogen" in choice_values


def test_ai_command_provider_and_model_resolution():
    """驗證 /ai 與伺服器設定解析能相容 `provider:model`、純模型名稱與舊版 `provider` 值。"""
    assert _resolve_provider_and_model("gemini:gemini-4-hydrogen", "auto") == ("gemini", "gemini-4-hydrogen")
    assert _resolve_provider_and_model("auto", "gemini:gemini-3.8-flash") == ("gemini", "gemini-3.8-flash")
    assert _resolve_provider_and_model("gemini", "gemini:gemini-3.6-flash") == ("gemini", "gemini-3.6-flash")
    assert _resolve_provider_and_model("gemini", "nvidia:z-ai/glm-5.3-flash") == ("gemini", None)
    assert _resolve_provider_and_model("gemini-4-hydrogen", "auto") == (None, "gemini-4-hydrogen")
    assert _resolve_provider_and_model("auto", "auto") == (None, None)


def test_llm_router_defaults_and_hydrogen_routing():
    """離線模擬 OpenAI 端點，驗證預設 Flash-Lite、Hydrogen 路由與 reasoning_effort 降級。"""
    assert DEPRECATED_MODEL_MAPPING["gemini-2.5-flash-lite"] == "gemini-3.5-flash-lite"
    assert DEPRECATED_MODEL_MAPPING["gemini-3.0-flash"] == "gemini-3-flash-preview"
    assert _infer_provider_from_model("gemini-4-hydrogen") == "gemini"
    assert _infer_provider_from_model("gemini-3.5-flash-lite") == "gemini"
    assert _gemini_reasoning_effort("gemini-3.5-flash-lite") == "minimal"
    assert _gemini_reasoning_effort("gemini-2.5-flash") == "none"
    assert _gemini_reasoning_effort("gemini-4-hydrogen") == "low"

    with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key-for-test"}, clear=True):
        r = MultiProviderLLMRouter()
        r.reload_env_keys = MagicMock()
        gemini = r.providers["gemini"]
        assert gemini.default_text_model == "gemini-3.5-flash-lite"
        assert gemini.default_vision_model == "gemini-3.5-flash-lite"
        assert "gemini-4-hydrogen" in gemini.fallback_models

        fake_resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            usage=SimpleNamespace(total_tokens=42, prompt_tokens=20, completion_tokens=22),
        )

        # 1. 指定 bare preferred_model='gemini-4-hydrogen' 時自動選用 Gemini 並帶 reasoning_effort='low'
        mock_create = AsyncMock(return_value=fake_resp)
        mock_client = MagicMock()
        mock_client.chat.completions.create = mock_create
        gemini.client = mock_client
        r.image_url_to_base64_data_uri = AsyncMock(return_value="data:image/png;base64,ZmFrZQ==")

        text, err, stats = asyncio.run(
            r.generate_chat_completion(
                messages=[{"role": "user", "content": "hi"}],
                preferred_model="gemini-4-hydrogen",
            )
        )
        assert err is None and text == "ok"
        assert stats["provider_id"] == "gemini"
        assert stats["model"] == "gemini-4-hydrogen"
        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["model"] == "gemini-4-hydrogen"
        assert call_kwargs.get("reasoning_effort") == "low"
        assert "extra_body" not in call_kwargs

        # 2. 不指定模型時文字與圖片視覺模式預設皆走 gemini-3.5-flash-lite + reasoning_effort='minimal'
        mock_create.reset_mock()
        _, err_v, stats_v = asyncio.run(
            r.generate_chat_completion(
                messages=[{"role": "user", "content": "看圖"}],
                image_url="https://example.com/test.png",
                preferred_provider_id="gemini",
            )
        )
        assert err_v is None
        assert stats_v["model"] == "gemini-3.5-flash-lite"
        assert mock_create.call_args.kwargs.get("reasoning_effort") == "minimal"

        # 3. 模擬 400 Bad Request 時自動移除 reasoning_effort 重試並成功
        mock_create.reset_mock()
        mock_create.side_effect = [
            Exception("Error code: 400 - Unknown field reasoning_effort"),
            fake_resp,
        ]
        text_retry, err_retry, _ = asyncio.run(
            r.generate_chat_completion(
                messages=[{"role": "user", "content": "retry"}],
                preferred_model="gemini-3.8-flash",
            )
        )
        assert err_retry is None and text_retry == "ok"
        assert mock_create.await_count == 2
        assert "reasoning_effort" in mock_create.call_args_list[0].kwargs
        assert "reasoning_effort" not in mock_create.call_args_list[1].kwargs


def test_latex_expression_conversion():
    """驗證常見數學公式、分數、開方、上下標、希臘字母與化學式轉換。"""
    assert format_latex_expression(r"E = mc^2") == "E = mc²"
    assert format_latex_expression(r"\alpha + \beta = \gamma") == "α + β = γ"
    assert format_latex_expression(r"x_1 + x_2 + \dots + x_n") == "x₁ + x₂ + … + xₙ"
    assert format_latex_expression(r"2^{10} = 1024") == "2¹⁰ = 1024"
    assert format_latex_expression(r"10^{-5}") == "10⁻⁵"
    assert format_latex_expression(r"x^{2k}") == "x^(2k)"
    assert format_latex_expression(r"\frac{1}{2}") == "½"
    assert format_latex_expression(r"\frac{1}{2a}") == "1/(2a)"
    assert format_latex_expression(r"\frac{-b \pm \sqrt{b^2 - 4ac}}{2a}") == "(-b ± √(b² - 4ac))/(2a)"
    assert format_latex_expression(r"\sqrt[3]{27} = 3") == "∛27 = 3"
    assert format_latex_expression(r"\binom{n}{k}") == "C(n, k)"
    assert format_latex_expression(r"90^\circ") == "90°"
    assert format_latex_expression(r"\forall x \in \mathbb{R}, x^2 \geq 0") == "∀ x ∈ ℝ, x² ≥ 0"
    assert "H₂O" in format_latex_expression(r"\ce{CO2 + H2O -> H2CO3}")
    assert "→" in format_latex_expression(r"\ce{CO2 + H2O -> H2CO3}")


def test_latex_in_text_blocks_currency_and_code_safety():
    """驗證區塊公式、矩陣、分段函式、程式碼保護與金額防誤判機制。"""
    # 單行區塊公式置於引用粗體中，混合星號粗體亦能安全共處
    assert format_latex_in_text("**$\\frac{1}{2} mv^2$**") == "**½ mv²**"
    assert format_latex_in_text("$$\n\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}\n$$") == "> **∑\\_(i = 1)ⁿ i = (n(n + 1))/2**"
    assert format_latex_in_text("\\[ \\lim_{x \\to \\infty} \\frac{1}{x} = 0 \\]") == "> **lim\\_(x → ∞) 1/x = 0**"

    # Markdown 跳脫保護：可轉換下標優先轉為 Unicode（如 aₘₐₓ），無法轉換者保留並跳脫底線（如 a\_(foo), b\_i）
    escaped = format_latex_in_text(r"令 $a_{max} + a_{foo} + b_i = c_1$")
    assert "aₘₐₓ" in escaped
    assert r"a\_(foo)" in escaped
    assert r"b\_i" in escaped
    assert "c₁" in escaped

    # 矩陣與 cases 分段函式（包含未加 $$ 的獨立環境）轉為對齊 code block
    matrix_src = r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}"
    matrix_out = format_latex_in_text(matrix_src)
    assert matrix_out.startswith("```text\n") and matrix_out.endswith("\n```")
    assert "⎡" in matrix_out and "⎣" in matrix_out

    cases_src = r"$$f(x) = \begin{cases} x^2 & x \ge 0 \\ -x & x < 0 \end{cases}$$"
    cases_out = format_latex_in_text(cases_src)
    assert "⎧" in cases_out and "⎩" in cases_out and "≥" in cases_out

    # 程式碼區塊與反引號內文字嚴格不受影響
    code_sample = "行內 `$x^2$` 保留：\n```latex\n$$\\frac{a}{b}$$\n```"
    assert format_latex_in_text(code_sample) == code_sample

    # 金額寫法嚴格不誤判為數學公式，同時單純常數 `$24$` 可正常去除 `$` 符號
    money_samples = [
        "這本書售價 $100。",
        "Costs $10 to $20 per item.",
        "價格區間為 $10-$20 之間",
        r"跳脫錢字號 \$50 與 $x^2$",
        "金額為 $1,000$、目標 $10k$、折扣 $50%",
    ]
    assert format_latex_in_text(money_samples[0]) == money_samples[0]
    assert format_latex_in_text(money_samples[1]) == money_samples[1]
    assert format_latex_in_text(money_samples[2]) == money_samples[2]
    assert format_latex_in_text(money_samples[3]) == r"跳脫錢字號 \$50 與 x²"
    assert format_latex_in_text(money_samples[4]) == money_samples[4]

    # 句中單獨以成對 `$` 包夾之純數字常數（例如 `$24$`）應平滑轉為純數字而不殘留 `$`
    const_text = "且扣掉常數 $24$，右邊的 $24$ 相抵銷後只剩 $0$ 與 $3.14$。"
    assert format_latex_in_text(const_text) == "且扣掉常數 24，右邊的 24 相抵銷後只剩 0 與 3.14。"

    # 被 `$...$` 或 `$$...$$` 包夾的百分比數值應剝除 `$` 並轉為純文字百分比（不誤渲染成 PNG）
    pct_text = "CPU 負載約 $6.6%$、另一台 $14.3\\%$，獨立 $$6.6%$$ 與變化 $-5.2%$／$+12%$。"
    pct_out, pct_files = _prepare_ai_output(pct_text)
    assert pct_files == []
    assert pct_out == "CPU 負載約 6.6%、另一台 14.3%，獨立 6.6% 與變化 -5.2%／+12%。"
    labeled_pct_out, labeled_pct_files = _prepare_ai_output("CPU 負載：$6.6%$")
    assert labeled_pct_files == []
    assert labeled_pct_out == "CPU 負載：6.6%"


def test_table_and_ai_output_pipeline_with_latex():
    """驗證含 $|x|$、下標、分數與金額欄位的 Markdown 表格能正確轉圖且後續本文正常轉換。"""
    sample = (
        "導出公式整理：\n"
        "| 項目 | 表達式 | 備註 |\n"
        "| --- | --- | --- |\n"
        "| 絕對值 | $|x|$ | $a_{max}$ |\n"
        "| 分數 | **$\\frac{1}{2}$** | $100 | $200 |\n"
    )
    # 先檢查只包含 3 欄的有效表格（含 $|x|$ 與 $a_{max}$）
    table_only = (
        "前文 $x^2$。\n\n"
        "| 項目 | 表達式 | 備註 |\n"
        "| --- | --- | --- |\n"
        "| 絕對值 | $|x|$ | $a_{max}$ |\n"
        "| 分數 | **$\\frac{1}{2}$** | 單價 $100 |\n\n"
        "結論：\\[ E = mc^2 \\]"
    )
    rendered_text, files = extract_and_render_markdown_tables(table_only)
    assert len(files) == 1
    assert files[0].filename.endswith(".png")
    for f in files:
        f.close()

    # 確認 `_prepare_ai_output` 先轉表格，再將 2D/顯示公式轉圖片，最後格式化行內 Unicode
    final_text, final_files = _prepare_ai_output(table_only)
    try:
        assert [f.filename for f in final_files] == ["table_1.png", "math_1.png"]
    finally:
        for f in final_files:
            f.close()
    assert "前文 x²。" in final_text
    assert "[[TABLE_IMAGE:table_1.png]]" in final_text
    assert "[[MATH_IMAGE:math_1.png]]" in final_text
    assert MEDIA_IMAGE_TOKEN_RE.findall(final_text) == ["table_1.png", "math_1.png"]
    assert RENDERED_MEDIA_FILENAME_PATTERN.match("table_1.png")
    assert RENDERED_MEDIA_FILENAME_PATTERN.match("math_1.png")

    # 確認 `_split_table_pipes` 對 $|x|$ 不誤切欄，且對 $100 | $200 正常分欄
    abs_cells = [
        strip_cell_markdown(format_latex_in_text(c, escape_markdown=False, allow_multiline_block=False))
        for c in _split_table_pipes(" 絕對值 | $|x|$ | **$a_{max}$** | $b_{foo}$ ")
    ]
    assert abs_cells == ["絕對值", "|x|", "aₘₐₓ", "b_(foo)"]

    money_cells = [c.strip() for c in _split_table_pipes(" $100 | $200 ")]
    assert money_cells == ["$100", "$200"]

    # 測試 `$100 | $200` 兩欄金額不因跨欄 $ 被吃掉（table_renderer 欄數為 2）
    money_table = (
        "| A | B |\n"
        "| --- | --- |\n"
        "| $100 | $200 |\n"
    )
    _, money_files = extract_and_render_markdown_tables(money_table)
    assert len(money_files) == 1
    for f in money_files:
        f.close()


def test_latex_renderer_png_and_extraction():
    """驗證 2D LaTeX 圖片排版引擎能渲染常見高階公式並正確嵌入 Discord Components V2。"""
    import discord
    import pytest

    Image = pytest.importorskip("PIL.Image", reason="Pillow is required for PNG image validation")

    formulas = [
        r"ax^2 + bx + c = 0",
        r"x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}",
        r"\sum_{i=1}^{n} \frac{1}{i^2} = \frac{\pi^2}{6}",
        r"\int_{-\infty}^{\infty} e^{-x^2}\,dx = \sqrt{\pi}",
        r"f(x) = \begin{cases} x^2, & x \ge 0 \\ -x, & x < 0 \end{cases}",
        r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}",
        r"\text{最大值 }\vec{v} = \frac{1}{2}\sqrt[3]{\frac{\alpha+\beta}{\gamma^2+1}}",
        r"\lim_{x \to 0} \frac{\sin x}{x} = \binom{n}{k}, \quad \ce{2H2 + O2 -> 2H2O}",
    ]
    for expr in formulas:
        buf = render_latex_to_image(expr)
        raw = buf.getvalue()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n"), f"公式未產出合法 PNG: {expr}"
        buf.seek(0)
        with Image.open(buf) as im:
            assert im.width >= 60 and im.height >= 36

    # 測試抽出顯示公式、標籤公式與段落內結構化分數，同時保護程式碼與金額
    reply = (
        "先看標準型：\n\n"
        "$$ax^2 + bx + c = 0$$\n\n"
        "- 求根公式：$x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$\n"
        "另外若已知 $k = \\frac{1}{2}$ 且售價 $100 元（非公式），程式碼 `$$\\frac{1}{2}$$` 保留：\n"
        "```latex\n\\[ x^2 + y^2 = r^2 \\]\n```\n"
        "最後看分段函式：\n"
        "\\begin{cases} x^2 & x \\ge 0 \\\\ -x & x < 0 \\end{cases}"
    )
    rendered_text, math_files = extract_and_render_latex_formulas(reply, max_images=8)
    try:
        assert [f.filename for f in math_files] == ["math_1.png", "math_2.png", "math_3.png", "math_4.png"]
    finally:
        for f in math_files:
            f.close()

    assert "[[MATH_IMAGE:math_1.png]]" in rendered_text
    assert "[[MATH_IMAGE:math_2.png]]" in rendered_text
    assert "[[MATH_IMAGE:math_3.png]]" in rendered_text
    assert "[[MATH_IMAGE:math_4.png]]" in rendered_text
    assert "$100 元" in rendered_text
    assert "`$$\\frac{1}{2}$$`" in rendered_text
    assert "```latex\n\\[ x^2 + y^2 = r^2 \\]\n```" in rendered_text

    # max_images 上限測試
    capped_text, capped_files = extract_and_render_latex_formulas(reply, max_images=2)
    try:
        assert [f.filename for f in capped_files] == ["math_1.png", "math_2.png"]
    finally:
        for f in capped_files:
            f.close()
    assert "[[MATH_IMAGE:math_3.png]]" not in capped_text

    # 驗證 Discord Components V2 容器能把 TABLE_IMAGE 與 MATH_IMAGE 都轉成 ui.MediaGallery
    cog = AI.__new__(AI)

    async def _build_view():
        sample_out, sample_files = _prepare_ai_output(
            "| 名稱 | 式子 |\n| --- | --- |\n| 二次 | $x^2$ |\n\n$$x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$$"
        )
        for sf in sample_files:
            sf.close()
        return cog._build_ai_components_v2_view(sample_out, footer_text="gemini-3.5-flash-lite | 1.00s")

    view = asyncio.run(_build_view())
    container = view.children[0]
    gallery_urls = [
        item.media.url
        for child in container.children
        if isinstance(child, discord.ui.MediaGallery)
        for item in child.items
    ]
    assert "attachment://table_1.png" in gallery_urls
    assert "attachment://math_1.png" in gallery_urls


def test_forwarded_ai_message_does_not_trigger_canned_greeting():
    """驗證轉發 AI 生成的訊息（同頻道／跨頻道／專屬頻道）不會誤觸發罐頭引導訊息或呼叫模型。"""
    import discord

    # 1. 單元驗證 _is_forwarded_message 識別規則，且不誤判一般同頻道回覆
    same_channel_reply = SimpleNamespace(
        channel=SimpleNamespace(id=200),
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        reference=SimpleNamespace(
            type=discord.MessageReferenceType.default,
            message_id=5001,
            channel_id=200,
        ),
    )
    assert not _is_forwarded_message(same_channel_reply)

    by_ref_type = SimpleNamespace(
        channel=SimpleNamespace(id=200),
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        reference=SimpleNamespace(
            type=discord.MessageReferenceType.forward,
            message_id=5001,
            channel_id=200,
        ),
    )
    assert _is_forwarded_message(by_ref_type)

    by_snapshots = SimpleNamespace(
        channel=SimpleNamespace(id=200),
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[SimpleNamespace(content="AI 回覆")],
        reference=None,
    )
    assert _is_forwarded_message(by_snapshots)

    by_flags = SimpleNamespace(
        channel=SimpleNamespace(id=200),
        flags=SimpleNamespace(forwarded=True),
        message_snapshots=[],
        reference=None,
    )
    assert _is_forwarded_message(by_flags)

    by_cross_channel = SimpleNamespace(
        channel=SimpleNamespace(id=300),
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        reference=SimpleNamespace(
            type=discord.MessageReferenceType.default,
            message_id=5001,
            channel_id=200,
        ),
    )
    assert _is_forwarded_message(by_cross_channel)

    # 2. 模擬 AI.on_message 完整行為
    bot_user = SimpleNamespace(id=999, bot=True)
    human_user = SimpleNamespace(id=12345, bot=False, mention="<@12345>", display_name="測試員", name="tester")

    cog = AI.__new__(AI)
    cog.bot = SimpleNamespace(user=bot_user, get_cog=MagicMock(return_value=None))
    cog._ai_message_ids = collections.deque([5001], maxlen=2000)
    cog._settings_cache = {
        "10": {
            "is_enabled": True,
            "channel_id": 200,
            "model": "auto",
            "instruction": "test",
            "temperature": 0.7,
            "max_tokens": 1000,
        }
    }

    ai_ref_msg = SimpleNamespace(
        id=5001,
        author=bot_user,
        content="",
        embeds=[],
        components=[],
        attachments=[],
        flags=SimpleNamespace(forwarded=False),
        message_snapshots=[],
        reference=None,
        interaction=None,
    )

    def _make_msg(
        *,
        channel_id: int,
        content: str = "",
        mentions=None,
        reference=None,
        forwarded_flag: bool = False,
        snapshots=None,
        fetch_result=None,
    ):
        channel = SimpleNamespace(
            id=channel_id,
            fetch_message=AsyncMock(return_value=fetch_result),
            typing=MagicMock(return_value=AsyncMock()),
        )
        return SimpleNamespace(
            id=8001,
            author=human_user,
            guild=SimpleNamespace(id=10, name="測試伺服器"),
            channel=channel,
            content=content,
            mentions=list(mentions or []),
            attachments=[],
            reference=reference,
            flags=SimpleNamespace(forwarded=forwarded_flag),
            message_snapshots=list(snapshots or []),
            reply=AsyncMock(return_value=SimpleNamespace(id=9001)),
        )

    async def _run_cases():
        with (
            patch("cogs.ai.is_guild_ai_authorized", return_value=True),
            patch("cogs.ai.router.generate_chat_completion", new_callable=AsyncMock) as mock_gen,
        ):
            # (a) 同頻道轉發 AI 訊息（在專屬 AI 頻道內）
            fwd_same = _make_msg(
                channel_id=200,
                reference=SimpleNamespace(
                    type=discord.MessageReferenceType.forward,
                    message_id=5001,
                    channel_id=200,
                    resolved=None,
                ),
                forwarded_flag=True,
                snapshots=[SimpleNamespace(content="歐拉恆等式")],
                fetch_result=ai_ref_msg,
            )
            await cog.on_message(fwd_same)
            fwd_same.reply.assert_not_called()

            # (b) 跨頻道轉發 AI 訊息至一般頻道（即使無 snapshot、跨頻道 reference 亦不觸發）
            fwd_cross = _make_msg(
                channel_id=300,
                reference=SimpleNamespace(
                    type=discord.MessageReferenceType.forward,
                    message_id=5001,
                    channel_id=200,
                    resolved=None,
                ),
                forwarded_flag=True,
                snapshots=[SimpleNamespace(content="歐拉恆等式")],
                fetch_result=None,
            )
            await cog.on_message(fwd_cross)
            fwd_cross.reply.assert_not_called()

            # (c) 一般回覆 AI 訊息但無文字無圖片（例如僅貼圖，未 @機器人）：不應觸發罐頭引導訊息
            empty_reply = _make_msg(
                channel_id=300,
                content="",
                mentions=[bot_user],  # Discord 回覆預設帶入被回覆者 mention，但內文無 <@999>
                reference=SimpleNamespace(
                    type=discord.MessageReferenceType.default,
                    message_id=5001,
                    channel_id=300,
                    resolved=None,
                ),
                fetch_result=ai_ref_msg,
            )
            await cog.on_message(empty_reply)
            empty_reply.reply.assert_not_called()

            # (d) 單純 @機器人 且無文字／圖片：仍正常發送引導問候
            plain_mention = _make_msg(
                channel_id=300,
                content="<@999>",
                mentions=[bot_user],
                reference=None,
            )
            await cog.on_message(plain_mention)
            plain_mention.reply.assert_awaited_once()
            greeting_arg = plain_mention.reply.await_args.args[0]
            assert "使用 `/ai` 指令開始智慧對話" in greeting_arg

            mock_gen.assert_not_called()

    asyncio.run(_run_cases())


def test_ai_multi_container_image_chunking_and_no_ai_currency():
    """驗證多公式 (>10 張 PNG) 自動切割多 Container 不退化為引用粗體，且全面移除 AI 貨幣機制。"""
    # 1. 驗證資料庫模組與每日簽到已完全移除 AI 貨幣機制
    for removed_attr in ("MODEL_TOKEN_RATES", "calculate_ai_token_cost", "get_user_ai_points", "update_user_ai_points", "set_user_ai_points"):
        assert not hasattr(db_mod, removed_attr), f"不應再匯出 AI 貨幣符號: {removed_attr}"

    econ_cfg = db_mod.DEFAULT_ECONOMY_CONFIG
    assert not any(k.startswith("ai_") for k in econ_cfg), f"不應包含 ai_* 設定鍵: {list(econ_cfg)}"

    import shutil
    tmp_dir = tempfile.mkdtemp(prefix="test_no_ai_currency_")
    orig_db_file = db_mod.DB_FILE
    orig_init = db_mod._db_initialized
    orig_wal = db_mod._wal_initialized
    try:
        db_mod.DB_FILE = os.path.join(tmp_dir, "test_econ.db")
        db_mod._db_initialized = False
        db_mod._wal_initialized = False
        db_mod.init_db()

        res = db_mod.claim_economy_daily(
            user_id=987654321,
            now_ts=1760000000.0,
            base_reward=150,
            streak_bonus_per_day=20,
            streak_bonus_max=200,
            initial_balance=200,
        )
        assert res["ok"] is True
        assert "ai_points" not in res and "new_ai_points" not in res and "total_ai_reward" not in res
        user_info = db_mod.get_economy_user(987654321)
        assert "ai_points" not in user_info
        assert user_info["balance"] == 350

        db_mod.save_guild_ai_settings("12345", {"is_enabled": True, "model": "auto", "instruction": "hi"})
        guild_ai = db_mod.get_guild_ai_settings("12345")
        assert "payer_user_id" not in guild_ai
    finally:
        db_mod.DB_FILE = orig_db_file
        db_mod._db_initialized = orig_init
        db_mod._wal_initialized = orig_wal
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # 2. 驗證超過 9 個顯示公式時，不會因為舊版 max_images=9 限制而降級成 `> **...**`
    equations = []
    for k in range(1, 14):
        equations.append(f"第 {k} 步推導，扣掉常數 $24$，整理如下：\n\n$$x_{k} + 24 = \\frac{{k}}{{2}}$$")
    equations.append(
        "最後整理如下：\n\n$$\n(2k - 48) \\log 2 + (48 - 3k) \\log 3 - 24 + 24 \\log 2\n= (2k - 24) \\log 2 + (48 - 3k) \\log 3 - 24\n$$"
    )
    long_math_reply = "\n\n".join(equations)

    clean_text, rendered_files = _prepare_ai_output(long_math_reply)
    try:
        assert len(rendered_files) == 14, f"14 道顯示公式應全部渲染為 PNG，實際 {len(rendered_files)}"
        assert [f.filename for f in rendered_files] == [f"math_{k}.png" for k in range(1, 15)]
        assert "$24$" not in clean_text
        assert "扣掉常數 24，" in clean_text
        assert "> **" not in clean_text, f"不應觸發 blockquote fallback:\n{clean_text}"

        chunks = split_ai_response_chunks(clean_text, max_chars=3500, max_images=8, max_components=34)
        assert len(chunks) >= 2
        for ch in chunks:
            imgs = MEDIA_IMAGE_TOKEN_RE.findall(ch)
            assert len(imgs) <= 8

        cog = AI.__new__(AI)
        cog._ai_message_ids = collections.deque(maxlen=100)
        cog._settings_cache = {}
        footer = cog._format_ai_footer(
            {"model": "gemini:gemini-flash-lite-latest", "prompt_tokens": 395, "completion_tokens": 126, "total_tokens": 521, "thinking_time": 9.20}
        )
        assert footer == "Tokens: 521 (In 395 / Out 126) | gemini-flash-lite-latest | 9.20s"
        assert "Pay " not in footer and "TC " not in footer and "/C" not in footer
        assert AI_FOOTER_PATTERN.search(footer)

        sent_payloads = []
        msg_counter = [1000]

        async def _fake_send(**kwargs):
            msg_counter[0] += 1
            sent_payloads.append(kwargs)
            return SimpleNamespace(id=msg_counter[0])

        fake_interaction = SimpleNamespace(
            followup=SimpleNamespace(send=AsyncMock(side_effect=_fake_send)),
        )

        asyncio.run(
            cog._send_ai_response_chunks(
                target=fake_interaction,
                clean_response=clean_text,
                footer_text=footer,
                files=rendered_files,
                is_interaction=True,
            )
        )

        assert len(sent_payloads) == len(chunks) >= 2
        attached_names = []
        for idx, payload in enumerate(sent_payloads):
            assert "view" in payload and "embed" not in payload
            files_in_msg = payload.get("files") or []
            assert 1 <= len(files_in_msg) <= 8
            attached_names.extend(f.filename for f in files_in_msg)
        assert attached_names == [f"math_{k}.png" for k in range(1, 15)]
    finally:
        for f in rendered_files:
            f.close()


def test_ai_same_channel_fifo_cross_channel_parallel_and_error_recovery():
    """以真實 asyncio.gather 壓力驗證同頻道混合 FIFO、跨頻道並行、例外不死鎖與途中清空記憶防護。"""
    import discord

    bot_user = SimpleNamespace(id=999, bot=True, name="JihuiBot", display_name="炙彗JI器人")

    def _make_cog():
        cog = AI.__new__(AI)
        cog.bot = SimpleNamespace(
            user=bot_user,
            get_cog=MagicMock(return_value=None),
            fetch_application_emojis=AsyncMock(return_value=[]),
            notify_owner_error=AsyncMock(),
        )
        cog._settings_cache = {
            "10": {
                "is_enabled": True,
                "channel_id": None,
                "model": "auto",
                "instruction": "你是助理",
                "temperature": 0.7,
                "max_tokens": 500,
            }
        }
        return cog

    class _FakeTyping:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    def _make_channel(channel_id: int):
        return SimpleNamespace(
            id=channel_id,
            name=f"ch-{channel_id}",
            typing=MagicMock(side_effect=lambda: _FakeTyping()),
            send=AsyncMock(return_value=SimpleNamespace(id=900000 + channel_id)),
            fetch_message=AsyncMock(return_value=None),
        )

    def _make_interaction(user_id: int, user_name: str, guild, channel):
        sent_responses = []
        sent_followups = []
        state = {"done": False, "counter": user_id * 1000}

        async def _defer(*, thinking=False, ephemeral=False):
            state["done"] = True
            await asyncio.sleep(0)

        async def _send_message(content=None, *, embed=None, view=None, ephemeral=False):
            state["done"] = True
            state["counter"] += 1
            sent_responses.append({"content": content, "embed": embed, "view": view, "ephemeral": ephemeral})
            return SimpleNamespace(id=state["counter"])

        async def _followup_send(content=None, *, embed=None, view=None, files=None, wait=False, ephemeral=False, allowed_mentions=None):
            state["counter"] += 1
            sent_followups.append({"content": content, "embed": embed, "view": view, "files": files, "ephemeral": ephemeral})
            return SimpleNamespace(id=state["counter"])

        user = SimpleNamespace(id=user_id, bot=False, name=user_name, display_name=user_name, mention=f"<@{user_id}>")
        return SimpleNamespace(
            user=user,
            guild=guild,
            guild_id=guild.id,
            channel=channel,
            channel_id=channel.id,
            response=SimpleNamespace(
                defer=AsyncMock(side_effect=_defer),
                send_message=AsyncMock(side_effect=_send_message),
                is_done=lambda: state["done"],
            ),
            followup=SimpleNamespace(send=AsyncMock(side_effect=_followup_send)),
            _sent_responses=sent_responses,
            _sent_followups=sent_followups,
        )

    def _make_message(msg_id: int, user_id: int, user_name: str, guild, channel, text: str):
        replies = []

        async def _reply(content=None, *, embed=None, view=None, files=None, mention_author=False, allowed_mentions=None):
            replies.append({"content": content, "embed": embed, "view": view, "files": files})
            return SimpleNamespace(id=msg_id + 10000)

        author = SimpleNamespace(id=user_id, bot=False, name=user_name, display_name=user_name, mention=f"<@{user_id}>")
        return SimpleNamespace(
            id=msg_id,
            author=author,
            guild=guild,
            channel=channel,
            content=f"<@{bot_user.id}> {text}",
            mentions=[bot_user],
            attachments=[],
            reference=None,
            flags=SimpleNamespace(forwarded=False),
            message_snapshots=[],
            reply=AsyncMock(side_effect=_reply),
            _replies=replies,
        )

    def _extract_reply_text(payload: dict) -> str:
        if payload.get("content"):
            return str(payload["content"])
        v = payload.get("view")
        if isinstance(v, discord.ui.LayoutView):
            return "\n".join(
                it.content for it in v.walk_children() if isinstance(it, discord.ui.TextDisplay)
            )
        emb = payload.get("embed")
        if emb is not None:
            return str(emb.description or "")
        return ""

    async def _run_all():
        guild = SimpleNamespace(id=10, name="併發壓力測試服")

        # ------------------------------------------------------------------
        # 1. 同頻道混合 /ai 與 on_message：嚴格 FIFO、不交錯、不覆蓋且超額友善拒收
        # ------------------------------------------------------------------
        cog = _make_cog()
        ch_fifo_id = 50001
        ch_fifo = _make_channel(ch_fifo_id)
        memory_manager.clear_channel(ch_fifo_id)

        req1_started = asyncio.Event()
        release_req1 = asyncio.Event()
        active_count = 0
        max_active = 0
        exec_records = []

        async def _fifo_gen(messages, **kwargs):
            nonlocal active_count, max_active
            active_count += 1
            max_active = max(max_active, active_count)
            assert active_count == 1, f"同頻道出現併發交錯 active_count={active_count}"
            uname = kwargs.get("user_name") or ""
            last_text = messages[-1]["content"]
            exec_records.append((uname, [m["content"] for m in messages]))
            try:
                if uname == "User1":
                    req1_started.set()
                    await asyncio.wait_for(release_req1.wait(), timeout=3.0)
                else:
                    await asyncio.sleep(0.01)
                return (
                    f"專屬於{uname}的答案({last_text})",
                    None,
                    {"model": "gemini-3.5-flash-lite", "prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20, "thinking_time": 0.01},
                )
            finally:
                active_count -= 1

        inter1 = _make_interaction(101, "User1", guild, ch_fifo)
        msg2 = _make_message(202, 102, "User2", guild, ch_fifo, "問題二")
        inter3 = _make_interaction(103, "User3", guild, ch_fifo)
        msg4 = _make_message(204, 104, "User4", guild, ch_fifo, "問題四")
        inter5 = _make_interaction(105, "User5", guild, ch_fifo)
        inter6_over = _make_interaction(106, "User6", guild, ch_fifo)
        msg7_over = _make_message(207, 107, "User7", guild, ch_fifo, "超額七")

        with (
            patch("cogs.ai.is_guild_ai_authorized", return_value=True),
            patch("cogs.ai.router.generate_chat_completion", side_effect=_fifo_gen),
        ):
            t1 = asyncio.create_task(cog.ai_command.callback(cog, inter1, "問題一"))
            await asyncio.wait_for(req1_started.wait(), timeout=2.0)

            # 依序排入第 2~5 個混合請求，確保各自完成入鎖排隊
            t2 = asyncio.create_task(cog.on_message(msg2))
            await asyncio.sleep(0)
            t3 = asyncio.create_task(cog.ai_command.callback(cog, inter3, "問題三"))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            t4 = asyncio.create_task(cog.on_message(msg4))
            await asyncio.sleep(0)
            t5 = asyncio.create_task(cog.ai_command.callback(cog, inter5, "問題五"))
            await asyncio.sleep(0)
            await asyncio.sleep(0)

            # 此時排隊席次已滿 (5/5)，第 6、7 個請求應立即被拒收且不干擾前 5 個
            await asyncio.gather(
                cog.ai_command.callback(cog, inter6_over, "超額六"),
                cog.on_message(msg7_over),
            )
            release_req1.set()
            await asyncio.gather(t1, t2, t3, t4, t5)

        assert max_active == 1
        assert [r[0] for r in exec_records] == ["User1", "User2", "User3", "User4", "User5"]
        # 驗證每一輪均承接前一輪已提交的歷史記憶
        assert any("專屬於User1的答案" in c for c in exec_records[1][1])
        assert any("專屬於User4的答案" in c for c in exec_records[4][1])
        # 驗證每位使用者各自收到專屬回覆，絕無 target/user 互相覆蓋
        assert "專屬於User1的答案" in _extract_reply_text(inter1._sent_followups[0])
        assert "專屬於User2的答案" in _extract_reply_text(msg2._replies[0])
        assert "專屬於User3的答案" in _extract_reply_text(inter3._sent_followups[0])
        assert "專屬於User4的答案" in _extract_reply_text(msg4._replies[0])
        assert "專屬於User5的答案" in _extract_reply_text(inter5._sent_followups[0])
        # 超額請求立即收到友善提示且 /ai 未公開 defer
        assert inter6_over.response.defer.call_count == 0
        assert inter6_over._sent_responses[0]["ephemeral"] is True
        assert "排隊中的 AI 請求較多" in inter6_over._sent_responses[0]["content"]
        assert "排隊中的 AI 請求較多" in msg7_over._replies[0]["content"]
        assert cog._get_channel_pending() == {}
        assert cog._get_channel_locks() == {}
        memory_manager.clear_channel(ch_fifo_id)

        # ------------------------------------------------------------------
        # 2. 不同頻道真正重疊並行（以雙向屏障證明非全域鎖）
        # ------------------------------------------------------------------
        ch_a_id, ch_b_id = 51001, 51002
        ch_a, ch_b = _make_channel(ch_a_id), _make_channel(ch_b_id)
        memory_manager.clear_channel(ch_a_id)
        memory_manager.clear_channel(ch_b_id)

        parallel_in_flight = 0
        peak_parallel = 0
        both_inside = asyncio.Event()

        async def _parallel_gen(messages, **kwargs):
            nonlocal parallel_in_flight, peak_parallel
            parallel_in_flight += 1
            peak_parallel = max(peak_parallel, parallel_in_flight)
            if parallel_in_flight >= 2:
                both_inside.set()
            try:
                await asyncio.wait_for(both_inside.wait(), timeout=2.0)
                uname = kwargs.get("user_name") or ""
                return (
                    f"並行回覆-{uname}",
                    None,
                    {"model": "gemini-3.5-flash-lite", "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "thinking_time": 0.01},
                )
            finally:
                parallel_in_flight -= 1

        inter_a = _make_interaction(301, "Alpha", guild, ch_a)
        msg_b = _make_message(302, 302, "Beta", guild, ch_b, "跨頻道問題")
        with (
            patch("cogs.ai.is_guild_ai_authorized", return_value=True),
            patch("cogs.ai.router.generate_chat_completion", side_effect=_parallel_gen),
        ):
            await asyncio.gather(
                cog.ai_command.callback(cog, inter_a, "頻道A提問"),
                cog.on_message(msg_b),
            )

        assert peak_parallel == 2, f"不同頻道應真正並行，實際 peak_parallel={peak_parallel}"
        assert "並行回覆-Alpha" in _extract_reply_text(inter_a._sent_followups[0])
        assert "並行回覆-Beta" in _extract_reply_text(msg_b._replies[0])
        assert cog._get_channel_pending() == {} and cog._get_channel_locks() == {}
        memory_manager.clear_channel(ch_a_id)
        memory_manager.clear_channel(ch_b_id)

        # ------------------------------------------------------------------
        # 3. 單一請求拋例外絕不鎖死頻道，後續請求正常完成並自動清理鎖
        # ------------------------------------------------------------------
        ch_err_id = 52001
        ch_err = _make_channel(ch_err_id)
        memory_manager.clear_channel(ch_err_id)
        err_entered = asyncio.Event()
        err_release = asyncio.Event()

        async def _flaky_gen(messages, **kwargs):
            uname = kwargs.get("user_name") or ""
            if uname == "BoomUser":
                err_entered.set()
                await asyncio.wait_for(err_release.wait(), timeout=2.0)
                raise RuntimeError("模擬上游異常 api_key=SECRET_DO_NOT_LEAK")
            return (
                f"正常回覆-{uname}",
                None,
                {"model": "gemini-3.5-flash-lite", "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "thinking_time": 0.01},
            )

        inter_boom = _make_interaction(401, "BoomUser", guild, ch_err)
        msg_after = _make_message(402, 402, "AfterMsg", guild, ch_err, "緊接著提問")
        inter_after = _make_interaction(403, "AfterSlash", guild, ch_err)

        with (
            patch("cogs.ai.is_guild_ai_authorized", return_value=True),
            patch("cogs.ai.router.generate_chat_completion", side_effect=_flaky_gen),
        ):
            tb = asyncio.create_task(cog.ai_command.callback(cog, inter_boom, "會炸掉的提問"))
            await asyncio.wait_for(err_entered.wait(), timeout=2.0)
            tm = asyncio.create_task(cog.on_message(msg_after))
            await asyncio.sleep(0)
            ts = asyncio.create_task(cog.ai_command.callback(cog, inter_after, "再來一次"))
            await asyncio.sleep(0)
            err_release.set()
            await asyncio.gather(tb, tm, ts)

        assert "未預期錯誤" in inter_boom._sent_followups[0]["content"]
        assert cog.bot.notify_owner_error.await_count == 1
        assert "正常回覆-AfterMsg" in _extract_reply_text(msg_after._replies[0])
        assert "正常回覆-AfterSlash" in _extract_reply_text(inter_after._sent_followups[0])
        assert cog._get_channel_pending() == {} and cog._get_channel_locks() == {}
        memory_manager.clear_channel(ch_err_id)

        # ------------------------------------------------------------------
        # 4. 執行途中呼叫 /ai_reset：舊請求不回寫污染、排隊中的下一請求以全新空上下文執行
        # ------------------------------------------------------------------
        ch_rst_id = 53001
        ch_rst = _make_channel(ch_rst_id)
        memory_manager.clear_channel(ch_rst_id)
        memory_manager.add_user_message(ch_rst_id, "OldUser", "舊歷史")
        memory_manager.add_assistant_message(ch_rst_id, "舊回答")

        rst_entered = asyncio.Event()
        rst_done = asyncio.Event()
        seen_rst_contexts = {}

        async def _reset_race_gen(messages, **kwargs):
            uname = kwargs.get("user_name") or ""
            seen_rst_contexts[uname] = [m["content"] for m in messages]
            if uname == "BeforeReset":
                rst_entered.set()
                await asyncio.wait_for(rst_done.wait(), timeout=2.0)
                return (
                    "重置前的舊答案",
                    None,
                    {"model": "gemini-3.5-flash-lite", "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "thinking_time": 0.01},
                )
            return (
                "重置後的新答案",
                None,
                {"model": "gemini-3.5-flash-lite", "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "thinking_time": 0.01},
            )

        inter_before = _make_interaction(501, "BeforeReset", guild, ch_rst)
        inter_reset = _make_interaction(502, "Resetter", guild, ch_rst)
        inter_after_rst = _make_interaction(503, "AfterReset", guild, ch_rst)

        with (
            patch("cogs.ai.is_guild_ai_authorized", return_value=True),
            patch("cogs.ai.router.generate_chat_completion", side_effect=_reset_race_gen),
        ):
            t_before = asyncio.create_task(cog.ai_command.callback(cog, inter_before, "重置前提問"))
            await asyncio.wait_for(rst_entered.wait(), timeout=2.0)
            t_after = asyncio.create_task(cog.ai_command.callback(cog, inter_after_rst, "重置後提問"))
            await asyncio.sleep(0)
            # 在 t_before 執行途中透過 /ai_reset 清空頻道記憶
            await cog.ai_reset_command.callback(cog, inter_reset)
            rst_done.set()
            await asyncio.gather(t_before, t_after)

        # t_after 應完全看不到舊歷史或 t_before 的舊答案
        assert seen_rst_contexts["AfterReset"] == ["[AfterReset]: 重置後提問"]
        final_hist = memory_manager.get_context_messages(ch_rst_id)
        assert final_hist == [
            {"role": "user", "content": "[AfterReset]: 重置後提問"},
            {"role": "assistant", "content": "重置後的新答案"},
        ]
        assert cog._get_channel_pending() == {} and cog._get_channel_locks() == {}
        memory_manager.clear_channel(ch_rst_id)

    asyncio.run(_run_all())


def test_router_http_session_emoji_concurrency_and_hedged_cancel():
    """以真實 asyncio.gather 驗證 10 協程併發 _get_http_session、8 協程併發 Emoji 快取與 _run_hedged_turn 取消零孤兒。"""

    # 1. 10 協程併發 _get_http_session() 僅建立一次 + close() + 跨 event loop 安全重建
    r = MultiProviderLLMRouter()
    created_sessions = []

    def _make_fake_session(**kwargs):
        sess = SimpleNamespace(closed=False)

        async def _close():
            await asyncio.sleep(0)
            sess.closed = True

        sess.close = AsyncMock(side_effect=_close)
        created_sessions.append(sess)
        return sess

    async def _loop1_sessions():
        with patch.object(llm_router_mod.aiohttp, "ClientSession", side_effect=_make_fake_session):
            sessions = await asyncio.gather(*[r._get_http_session() for _ in range(10)])
            assert len(created_sessions) == 1
            assert all(s is created_sessions[0] for s in sessions)
            await r.close()
            assert created_sessions[0].closed is True
            assert r._session is None
            # 再次建立（未關閉）以測試跨 event loop 重建不誤用舊 loop session
            s_left = await r._get_http_session()
            assert len(created_sessions) == 2 and s_left is created_sessions[1]

    async def _loop2_sessions():
        with patch.object(llm_router_mod.aiohttp, "ClientSession", side_effect=_make_fake_session):
            sessions = await asyncio.gather(*[r._get_http_session() for _ in range(10)])
            assert len(created_sessions) == 3
            assert all(s is created_sessions[2] for s in sessions)
            await r.close()
            assert created_sessions[2].closed is True

    asyncio.run(_loop1_sessions())
    asyncio.run(_loop2_sessions())

    # 2. 8 協程併發 ApplicationEmojiManager.get_emojis() 防驚群 + 途中 invalidate() 版本保護
    async def _test_emoji_concurrency():
        mgr = ApplicationEmojiManager(ttl_seconds=300.0)
        fetch_calls = 0

        async def _slow_fetch():
            nonlocal fetch_calls
            fetch_calls += 1
            await asyncio.sleep(0.02)
            return [
                SimpleNamespace(id=111, name="ok_cat", animated=False),
                SimpleNamespace(id=222, name="spin_dog", animated=True),
            ]

        fake_bot = SimpleNamespace(fetch_application_emojis=_slow_fetch)
        results = await asyncio.gather(*[mgr.get_emojis(fake_bot) for _ in range(8)])
        assert fetch_calls == 1, f"8 協程併發應僅拉取 1 次，實際 {fetch_calls}"
        assert all(len(res) == 2 and res[0]["name"] == "ok_cat" for res in results)
        # 驗證各協程取得的是獨立副本
        results[0][0]["name"] = "tampered"
        assert results[1][0]["name"] == "ok_cat"

        # 併發競態：拉取進行中遭遇 invalidate()，不得將舊資料寫入快取
        mgr2 = ApplicationEmojiManager(ttl_seconds=300.0)
        in_fetch = asyncio.Event()
        resume_fetch = asyncio.Event()
        calls2 = 0

        async def _racy_fetch():
            nonlocal calls2
            calls2 += 1
            if calls2 == 1:
                in_fetch.set()
                await asyncio.wait_for(resume_fetch.wait(), timeout=2.0)
                return [SimpleNamespace(id=1, name="stale_one", animated=False)]
            await asyncio.sleep(0.01)
            return [
                SimpleNamespace(id=1, name="stale_one", animated=False),
                SimpleNamespace(id=2, name="fresh_two", animated=False),
            ]

        racy_bot = SimpleNamespace(fetch_application_emojis=_racy_fetch)
        t_first = asyncio.create_task(mgr2.get_emojis(racy_bot))
        await asyncio.wait_for(in_fetch.wait(), timeout=2.0)
        mgr2.invalidate()
        resume_fetch.set()
        res_stale = await t_first
        assert len(res_stale) == 1 and mgr2._loaded is False
        res_fresh_batch = await asyncio.gather(*[mgr2.get_emojis(racy_bot) for _ in range(8)])
        assert calls2 == 2
        assert all(len(batch) == 2 and batch[1]["name"] == "fresh_two" for batch in res_fresh_batch)

    asyncio.run(_test_emoji_concurrency())

    # 3. _run_hedged_turn 外部取消時正確回收 primary 與 fallback 雙背景任務，不遺留孤兒任務
    async def _test_hedged_cancel():
        hr = MultiProviderLLMRouter()
        p1 = hr.providers["gemini"]
        p2 = hr.providers["nvidia"]
        p1.clear_cooldown()
        p2.clear_cooldown()

        started = []
        cancelled = []
        running = 0
        both_started = asyncio.Event()

        async def _hanging_target(prov, model, *args, **kwargs):
            nonlocal running
            running += 1
            started.append(prov.id)
            if len(started) >= 2:
                both_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(prov.id)
                raise
            finally:
                running -= 1

        real_wait = asyncio.wait

        async def _fast_wait(fs, *, timeout=None, **kw):
            # 加速 15s 對沖預熱視窗，讓 primary 與 fallback 快速同時啟動
            scaled = 0.03 if timeout == 15.0 else timeout
            return await real_wait(fs, timeout=scaled, **kw)

        baseline_task = asyncio.current_task()
        with (
            patch.object(hr, "_execute_single_target", side_effect=_hanging_target),
            patch.object(llm_router_mod.asyncio, "wait", side_effect=_fast_wait),
        ):
            hedged_task = asyncio.create_task(
                hr._run_hedged_turn(
                    [(p1, "gemini-3.5-flash-lite"), (p2, "z-ai/glm-5.3-flash")],
                    [{"role": "user", "content": "test cancel"}],
                    temperature=0.7,
                    max_tokens=100,
                    is_vision=False,
                    start_time=0.0,
                )
            )
            await asyncio.wait_for(both_started.wait(), timeout=2.0)
            hedged_task.cancel()
            got_cancelled = False
            try:
                await hedged_task
            except asyncio.CancelledError:
                got_cancelled = True

        await asyncio.sleep(0)
        leftover_tasks = [t for t in asyncio.all_tasks() if t is not baseline_task and not t.done()]
        assert got_cancelled is True
        assert set(started) == {"gemini", "nvidia"}
        assert set(cancelled) == {"gemini", "nvidia"}
        assert running == 0
        assert leftover_tasks == [], f"取消後遺留孤兒背景任務: {leftover_tasks}"
        assert not p1.is_cooling_down() and not p2.is_cooling_down()

    asyncio.run(_test_hedged_cancel())


def test_ai_shortcut_commands_invoke_without_type_error():
    """驗證 /provider、/reset、/persona 等快捷斜線指令不會因直接呼叫 Command 物件而觸發 TypeError。"""
    import discord

    def _make_interaction(guild_id: int | None, channel_id: int):
        sent_calls = []

        async def _send_message(*args, **kwargs):
            sent_calls.append({"args": args, "kwargs": kwargs})
            return SimpleNamespace(id=1)

        return SimpleNamespace(
            guild_id=guild_id,
            channel_id=channel_id,
            response=SimpleNamespace(send_message=AsyncMock(side_effect=_send_message)),
            _sent_calls=sent_calls,
        )

    async def _run():
        fake_bot = SimpleNamespace(
            user=SimpleNamespace(id=999, bot=True, name="JihuiBot"),
            get_cog=MagicMock(return_value=None),
            fetch_application_emojis=AsyncMock(return_value=[]),
            notify_owner_error=AsyncMock(),
        )
        with patch.object(AI, "reload_settings", return_value=None):
            cog = AI(fake_bot)

        test_channel_id = 987654321
        memory_manager.clear_channel(test_channel_id)
        memory_manager.reset_channel_persona(test_channel_id)
        try:
            # 1. /provider (伺服器內：應帶 embed 與 view)
            guild_inter = _make_interaction(guild_id=1477930950288478262, channel_id=test_channel_id)
            await cog.provider_shortcut_command.callback(cog, guild_inter)
            assert len(guild_inter._sent_calls) == 1
            guild_kwargs = guild_inter._sent_calls[0]["kwargs"]
            assert isinstance(guild_kwargs.get("embed"), discord.Embed)
            assert isinstance(guild_kwargs.get("view"), discord.ui.View)

            # 2. /provider (DM：不應傳入 view=None，僅傳入 embed)
            dm_inter = _make_interaction(guild_id=None, channel_id=test_channel_id)
            await cog.provider_shortcut_command.callback(cog, dm_inter)
            assert len(dm_inter._sent_calls) == 1
            dm_kwargs = dm_inter._sent_calls[0]["kwargs"]
            assert isinstance(dm_kwargs.get("embed"), discord.Embed)
            assert "view" not in dm_kwargs

            # 3. /reset (先寫入一則記憶，再確認清除數量正確且回傳 embed)
            memory_manager.add_user_message(test_channel_id, "tester", "hello")
            reset_inter = _make_interaction(guild_id=1477930950288478262, channel_id=test_channel_id)
            await cog.reset_shortcut_command.callback(cog, reset_inter)
            assert len(reset_inter._sent_calls) == 1
            reset_embed = reset_inter._sent_calls[0]["kwargs"].get("embed")
            assert isinstance(reset_embed, discord.Embed)
            assert "**1**" in (reset_embed.description or "")

            # 4. /persona (設定、查詢、清除三種模式)
            persona_set_inter = _make_interaction(guild_id=1477930950288478262, channel_id=test_channel_id)
            await cog.persona_shortcut_command.callback(cog, persona_set_inter, instruction="測試人設", clear=False)
            set_embed = persona_set_inter._sent_calls[0]["kwargs"].get("embed")
            assert isinstance(set_embed, discord.Embed)
            assert "測試人設" in (set_embed.description or "")

            persona_get_inter = _make_interaction(guild_id=1477930950288478262, channel_id=test_channel_id)
            await cog.persona_shortcut_command.callback(cog, persona_get_inter)
            assert "測試人設" in str(persona_get_inter._sent_calls[0]["args"][0])

            persona_clear_inter = _make_interaction(guild_id=1477930950288478262, channel_id=test_channel_id)
            await cog.persona_shortcut_command.callback(cog, persona_clear_inter, clear=True)
            assert "已清除本頻道的專屬人設" in str(persona_clear_inter._sent_calls[0]["args"][0])
        finally:
            memory_manager.clear_channel(test_channel_id)
            memory_manager.reset_channel_persona(test_channel_id)

    asyncio.run(_run())


def test_nvidia_models_update_and_video_routing():
    """驗證已移除 DeepSeek-V4.1-Flash、新增三款 NVIDIA 模型、路由推斷與含影片輸入預設路由至 MiniMax-M3.1-Flash。"""
    import copy

    # 1. 驗證模型清單與斜線選單
    assert len(AI_PROVIDER_MODELS) <= 25
    ids = [m["id"] for m in AI_PROVIDER_MODELS]
    assert "nvidia:deepseek-ai/deepseek-v4.1-flash" not in ids
    assert "nvidia:z-ai/glm-5.3-flash" in ids
    assert "nvidia:minimaxai/minimax-m3.1-flash" in ids
    assert "nvidia:mistralai/mistral-large-4-1t-a52b" in ids
    assert "mistral:ministral-8b-latest" not in ids

    choices = _build_ai_model_choices()
    assert len(choices) == len(AI_PROVIDER_MODELS)
    assert all(len(c.name) <= 100 for c in choices)
    choice_values = [c.value for c in choices]
    assert "nvidia:deepseek-ai/deepseek-v4.1-flash" not in choice_values
    assert "nvidia:z-ai/glm-5.3-flash" in choice_values
    assert "nvidia:minimaxai/minimax-m3.1-flash" in choice_values
    assert "nvidia:mistralai/mistral-large-4-1t-a52b" in choice_values
    assert "mistral:ministral-8b-latest" not in choice_values

    # 2. 驗證過期模型與別名轉發及供應商推斷
    assert DEPRECATED_MODEL_MAPPING["deepseek-ai/deepseek-v4.1-flash"] == "z-ai/glm-5.3-flash"
    assert DEPRECATED_MODEL_MAPPING["nvidia:deepseek-ai/deepseek-v4.1-flash"] == "nvidia:z-ai/glm-5.3-flash"
    assert DEPRECATED_MODEL_MAPPING["glm-5-3-flash"] == "z-ai/glm-5.3-flash"
    assert DEPRECATED_MODEL_MAPPING["z-ai/glm-5-3-flash"] == "z-ai/glm-5.3-flash"
    assert DEPRECATED_MODEL_MAPPING["minimax-m3.1-flash"] == "minimaxai/minimax-m3.1-flash"
    assert DEPRECATED_MODEL_MAPPING["mistral-large-4"] == "mistralai/mistral-large-4-1t-a52b"
    assert DEPRECATED_MODEL_MAPPING["ministral-8b-latest"] == "gemini-3.5-flash-lite"
    assert DEPRECATED_MODEL_MAPPING["mistral:ministral-8b-latest"] == "gemini:gemini-3.5-flash-lite"

    assert _infer_provider_from_model("z-ai/glm-5.3-flash") == "nvidia"
    assert _infer_provider_from_model("minimaxai/minimax-m3.1-flash") == "nvidia"
    assert _infer_provider_from_model("mistralai/mistral-large-4-1t-a52b") == "nvidia"
    assert _infer_provider_from_model("ministral-8b-latest") is None

    # 3. 驗證 Router 預設模型、含影片輸入路由與超大影片退回 URL
    async def _run_router_and_cog_checks():
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "fake-gem-key", "NVIDIA_API_KEY": "fake-nv-key"},
            clear=True,
        ):
            r = MultiProviderLLMRouter()
            r.reload_env_keys = MagicMock()
            assert "mistral" not in r.providers
            assert r.text_chain == ["gemini", "nvidia"]
            assert r.vision_chain == ["gemini", "nvidia"]
            nv = r.providers["nvidia"]
            assert nv.default_text_model == "z-ai/glm-5.3-flash"
            assert nv.default_vision_model == "z-ai/glm-5.3-flash"
            assert nv.default_video_model == "minimaxai/minimax-m3.1-flash"
            assert nv.supports_video is True
            assert "mistralai/mistral-large-4-1t-a52b" in nv.fallback_models
            assert "deepseek-ai/deepseek-v4.1-flash" not in nv.fallback_models

            fake_resp = SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="影片內容整理完成"))],
                usage=SimpleNamespace(total_tokens=64, prompt_tokens=40, completion_tokens=24),
            )
            mock_nv_create = AsyncMock(return_value=fake_resp)
            nv.client = MagicMock(chat=MagicMock(completions=MagicMock(create=mock_nv_create)))
            r.providers["gemini"].client = MagicMock(
                chat=MagicMock(completions=MagicMock(create=AsyncMock(return_value=fake_resp)))
            )

            # 模擬短影片轉 Data URI 成功，以及超大影片 (>20 MB) 退回原始 HTTPS URL
            r.video_url_to_base64_data_uri = AsyncMock(return_value="data:video/mp4;base64,ZmFrZXZpZA==")
            caller_msgs = [{"role": "user", "content": "這段影片在做什麼？"}]
            snapshot = copy.deepcopy(caller_msgs)

            text, err, stats = await r.generate_chat_completion(
                caller_msgs,
                video_url="https://cdn.example.com/clip.mp4",
                preferred_provider_id="gemini",
                preferred_model="gemini-3.5-flash-lite",
            )
            assert err is None and text == "影片內容整理完成"
            assert stats["provider_id"] == "nvidia"
            assert stats["model"] == "minimaxai/minimax-m3.1-flash"
            assert stats["is_multimodal"] is True
            assert caller_msgs == snapshot, "generate_chat_completion 不應原地汙染呼叫端 messages"
            sent_payload = mock_nv_create.call_args.kwargs
            assert sent_payload["model"] == "minimaxai/minimax-m3.1-flash"
            user_content = sent_payload["messages"][-1]["content"]
            assert isinstance(user_content, list)
            assert any(
                b.get("type") == "video_url" and b["video_url"]["url"] == "data:video/mp4;base64,ZmFrZXZpZA=="
                for b in user_content
            )

            # 驗證 _infer_video_mime_type 與超限時退回直傳 URL
            mock_resp_oversized = MagicMock()
            mock_resp_oversized.status = 200
            mock_resp_oversized.headers = {"Content-Length": str(25 * 1024 * 1024), "Content-Type": "video/mp4"}
            mock_resp_oversized.__aenter__ = AsyncMock(return_value=mock_resp_oversized)
            mock_resp_oversized.__aexit__ = AsyncMock(return_value=False)
            mock_session = MagicMock()
            mock_session.get = MagicMock(return_value=mock_resp_oversized)

            r2 = MultiProviderLLMRouter()
            r2.reload_env_keys = MagicMock()
            r2.providers["nvidia"].client = MagicMock(chat=MagicMock(completions=MagicMock(create=mock_nv_create)))
            r2._get_http_session = AsyncMock(return_value=mock_session)
            mock_nv_create.reset_mock()

            text2, err2, stats2 = await r2.generate_chat_completion(
                [{"role": "user", "content": "分析這段大影片"}],
                video_url="https://cdn.example.com/large_clip.mp4",
            )
            assert err2 is None and text2 == "影片內容整理完成"
            assert stats2["model"] == "minimaxai/minimax-m3.1-flash"
            fallback_blocks = mock_nv_create.call_args.kwargs["messages"][-1]["content"]
            assert any(
                b.get("type") == "video_url" and b["video_url"]["url"] == "https://cdn.example.com/large_clip.mp4"
                for b in fallback_blocks
            )

            # 驗證舊設定殘留 mistral:ministral-8b-latest 時自動無縫轉導向 gemini:gemini-3.5-flash-lite
            r2.providers["gemini"].client = MagicMock(
                chat=MagicMock(completions=MagicMock(create=AsyncMock(return_value=fake_resp)))
            )
            _, err_legacy, stats_legacy = await r2.generate_chat_completion(
                [{"role": "user", "content": "測試舊模型轉發"}],
                preferred_provider_id="mistral",
                preferred_model="ministral-8b-latest",
            )
            assert err_legacy is None
            assert stats_legacy["provider_id"] == "gemini"
            assert stats_legacy["model"] == "gemini-3.5-flash-lite"

        # 4. 驗證 /ai 與 on_message 含影片附件之路由與邊界防護
        bot_user = SimpleNamespace(id=999, bot=True, name="JihuiBot", display_name="炙彗JI器人")
        cog = AI.__new__(AI)
        cog.bot = SimpleNamespace(
            user=bot_user,
            get_cog=MagicMock(return_value=None),
            fetch_application_emojis=AsyncMock(return_value=[]),
            notify_owner_error=AsyncMock(),
        )
        cog._settings_cache = {
            "10": {
                "is_enabled": True,
                "channel_id": None,
                "model": "gemini:gemini-3.5-flash-lite",
                "instruction": "你是助理",
                "temperature": 0.7,
                "max_tokens": 500,
            }
        }

        class _FakeTyping:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        guild = SimpleNamespace(id=10, name="影片測試服")
        ch_id = 777001
        channel = SimpleNamespace(
            id=ch_id,
            name="ai-video",
            typing=MagicMock(side_effect=lambda: _FakeTyping()),
            send=AsyncMock(return_value=SimpleNamespace(id=9001)),
            fetch_message=AsyncMock(return_value=None),
        )
        user = SimpleNamespace(id=101, bot=False, name="Tester", display_name="Tester", mention="<@101>")

        def _make_inter():
            sent_responses = []
            sent_followups = []
            state = {"done": False}

            async def _defer(*, thinking=False, ephemeral=False):
                state["done"] = True

            async def _send_msg(content=None, *, embed=None, view=None, ephemeral=False):
                state["done"] = True
                sent_responses.append({"content": content, "embed": embed, "view": view, "ephemeral": ephemeral})
                return SimpleNamespace(id=1)

            async def _followup(content=None, *, embed=None, view=None, files=None, wait=False, ephemeral=False, allowed_mentions=None):
                sent_followups.append({"content": content, "embed": embed, "view": view, "files": files, "ephemeral": ephemeral})
                return SimpleNamespace(id=2)

            return SimpleNamespace(
                user=user,
                guild=guild,
                guild_id=guild.id,
                channel=channel,
                channel_id=ch_id,
                response=SimpleNamespace(
                    defer=AsyncMock(side_effect=_defer),
                    send_message=AsyncMock(side_effect=_send_msg),
                    is_done=lambda: state["done"],
                ),
                followup=SimpleNamespace(send=AsyncMock(side_effect=_followup)),
                _sent_responses=sent_responses,
                _sent_followups=sent_followups,
            )

        memory_manager.clear_channel(ch_id)
        try:
            # 4a. /ai 超過 50 MB 影片立即以 ephemeral 攔截
            oversized_att = SimpleNamespace(
                url="https://cdn.example.com/huge.mp4",
                filename="huge.mp4",
                content_type="video/mp4",
                size=55 * 1024 * 1024,
            )
            inter_big = _make_inter()
            with patch("cogs.ai.is_guild_ai_authorized", return_value=True):
                await cog.ai_command.callback(cog, inter_big, "看看影片", video=oversized_att)
            assert len(inter_big._sent_responses) == 1
            assert inter_big._sent_responses[0]["ephemeral"] is True
            assert "50 MB" in inter_big._sent_responses[0]["content"]

            # 4b. /ai 正常影片覆蓋伺服器 Gemini 設定並路由至 MiniMax-M3.1-Flash，且回覆卡片不帶入影片 URL 作為縮圖
            ok_video_att = SimpleNamespace(
                url="https://cdn.example.com/demo.mp4",
                filename="demo.mp4",
                content_type="video/mp4",
                size=5 * 1024 * 1024,
            )
            inter_ok = _make_inter()
            captured_chunks_kwargs = []
            orig_send_chunks = cog._send_ai_response_chunks

            async def _spy_send_chunks(**kwargs):
                captured_chunks_kwargs.append(dict(kwargs))
                return await orig_send_chunks(**kwargs)

            with (
                patch("cogs.ai.is_guild_ai_authorized", return_value=True),
                patch("cogs.ai.router.generate_chat_completion", new_callable=AsyncMock) as mock_gen,
                patch.object(cog, "_send_ai_response_chunks", side_effect=_spy_send_chunks),
            ):
                mock_gen.return_value = (
                    "這是影片重點摘要",
                    None,
                    {"provider_id": "nvidia", "model": "minimaxai/minimax-m3.1-flash", "total_tokens": 50, "thinking_time": 0.2},
                )
                await cog.ai_command.callback(cog, inter_ok, "幫我看這支影片", video=ok_video_att)

            mock_gen.assert_awaited_once()
            gen_kw = mock_gen.call_args.kwargs
            assert gen_kw["video_url"] == "https://cdn.example.com/demo.mp4"
            assert gen_kw["image_url"] is None
            assert gen_kw["preferred_provider_id"] == "nvidia"
            assert gen_kw["preferred_model"] == "minimaxai/minimax-m3.1-flash"
            assert captured_chunks_kwargs and captured_chunks_kwargs[0]["image_url"] is None

            # 4c. on_message 附帶 .mp4 影片時亦自動路由至 MiniMax-M3.1-Flash
            replies = []

            async def _reply(content=None, *, embed=None, view=None, files=None, mention_author=False, allowed_mentions=None):
                replies.append({"content": content, "embed": embed, "view": view})
                return SimpleNamespace(id=3001)

            msg_video = SimpleNamespace(
                id=3000,
                author=user,
                guild=guild,
                channel=channel,
                content=f"<@{bot_user.id}>",
                mentions=[bot_user],
                attachments=[ok_video_att],
                reference=None,
                flags=SimpleNamespace(forwarded=False),
                message_snapshots=[],
                reply=AsyncMock(side_effect=_reply),
            )
            with (
                patch("cogs.ai.is_guild_ai_authorized", return_value=True),
                patch("cogs.ai.router.generate_chat_completion", new_callable=AsyncMock) as mock_gen_msg,
            ):
                mock_gen_msg.return_value = (
                    "影片回覆完成",
                    None,
                    {"provider_id": "nvidia", "model": "minimaxai/minimax-m3.1-flash", "total_tokens": 45, "thinking_time": 0.2},
                )
                await cog.on_message(msg_video)

            mock_gen_msg.assert_awaited_once()
            msg_kw = mock_gen_msg.call_args.kwargs
            assert msg_kw["video_url"] == "https://cdn.example.com/demo.mp4"
            assert msg_kw["image_url"] is None
            assert msg_kw["preferred_provider_id"] == "nvidia"
            assert msg_kw["preferred_model"] == "minimaxai/minimax-m3.1-flash"
            assert len(replies) == 1
        finally:
            memory_manager.clear_channel(ch_id)

    asyncio.run(_run_router_and_cog_checks())


def test_dm_messages_do_not_trigger_ai():
    """驗證私訊（DM）機器人無論純文字、@機器人或回覆機器人訊息皆不會自動觸發 AI 呼叫。"""
    import discord

    bot_user = SimpleNamespace(id=999, bot=True, name="JihuiBot", display_name="炙彗JI器人")
    cog = AI.__new__(AI)
    cog.bot = SimpleNamespace(
        user=bot_user,
        get_cog=MagicMock(return_value=None),
        fetch_application_emojis=AsyncMock(return_value=[]),
        notify_owner_error=AsyncMock(),
    )
    cog._settings_cache = {}
    cog._ai_message_ids = collections.deque([88001], maxlen=2000)

    class _FakeTyping:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _FakeDMChannel:
        def __init__(self, channel_id: int):
            self.id = channel_id

        @property
        def __class__(self):
            return discord.DMChannel

        def typing(self):
            return _FakeTyping()

        async def send(self, *args, **kwargs):
            return SimpleNamespace(id=99901)

        async def fetch_message(self, _mid):
            return None

    dm_channel = _FakeDMChannel(666001)
    user = SimpleNamespace(id=101, bot=False, name="DMUser", display_name="DMUser", mention="<@101>")

    def _make_dm_msg(msg_id: int, content: str, *, mentions=None, reference=None):
        return SimpleNamespace(
            id=msg_id,
            author=user,
            guild=None,
            channel=dm_channel,
            content=content,
            mentions=mentions or [],
            attachments=[],
            reference=reference,
            flags=SimpleNamespace(forwarded=False),
            message_snapshots=[],
            reply=AsyncMock(),
        )

    bot_ai_ref_msg = SimpleNamespace(
        id=88001,
        author=bot_user,
        content="之前的 AI 回覆",
        embeds=[],
        attachments=[],
        components=[],
        interaction_metadata=None,
    )
    dm_ref = SimpleNamespace(message_id=88001, channel_id=dm_channel.id, resolved=bot_ai_ref_msg)

    msg_plain = _make_dm_msg(1, "嗨機器人，請幫我寫作業")
    msg_mention = _make_dm_msg(2, f"<@{bot_user.id}> 請幫我查資料", mentions=[bot_user])
    msg_reply = _make_dm_msg(3, "繼續問下一題", reference=dm_ref)

    async def _run():
        with (
            patch("cogs.ai.is_guild_ai_authorized", return_value=True),
            patch("cogs.ai.router.generate_chat_completion", new_callable=AsyncMock) as mock_gen,
        ):
            for msg in (msg_plain, msg_mention, msg_reply):
                await cog.on_message(msg)
                msg.reply.assert_not_awaited()
            mock_gen.assert_not_awaited()

    asyncio.run(_run())


if __name__ == "__main__":
    test_gemini_models_split_and_defaults()
    test_ai_command_provider_and_model_resolution()
    test_llm_router_defaults_and_hydrogen_routing()
    test_latex_expression_conversion()
    test_latex_in_text_blocks_currency_and_code_safety()
    test_table_and_ai_output_pipeline_with_latex()
    test_latex_renderer_png_and_extraction()
    test_forwarded_ai_message_does_not_trigger_canned_greeting()
    test_ai_multi_container_image_chunking_and_no_ai_currency()
    test_ai_same_channel_fifo_cross_channel_parallel_and_error_recovery()
    test_router_http_session_emoji_concurrency_and_hedged_cancel()
    test_ai_shortcut_commands_invoke_without_type_error()
    test_nvidia_models_update_and_video_routing()
    test_dm_messages_do_not_trigger_ai()
    print("✅ 所有 AI 模型與 LaTeX 格式化／圖片渲染測試皆通過！")
