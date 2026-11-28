"""獨立離線單元測試：驗證極致輕量、零 AI 模型依賴的「台灣幹話產生器」。

涵蓋項目：
- memes_data.json 語料結構與規模驗證（categorized_memes >= 15 組、fallback_memes >= 15 句）
- LightweightGanhuaEngine：字元級 TF-IDF 檢索、模糊比對、未命中保底池、Mention 清理與 reload() 熱重載
- /幹話 與 /ganhua 斜線指令：Embed 格式、ephemeral 控制、空輸入防呆
- 右鍵訊息選單「用幹話回覆」：純圖片/貼圖防呆、過濾 Mention、target_message.reply + ephemeral 確認與權限退回
- main.py 整合檢查：INITIAL_EXTENSIONS、intents.message_content、!sync 擁有者指令與確認未註冊冗餘重載指令
- 零深度學習框架檢驗：確認未匯入 torch / transformers / tensorflow

執行方式：python tools/test_ganhua.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import discord
from discord import app_commands
from discord.ext import commands

import cogs.ganhua as ganhua_mod
import cogs.ganhua_engine as engine_mod
from cogs.ganhua import (
    GANHUA_FALLBACK_MODEL,
    GANHUA_PRIMARY_MODEL,
    GANHUA_SYSTEM_PROMPT,
    Ganhua,
    build_ganhua_embed,
    parse_generated_ganhua_payload,
)
from cogs.ganhua_engine import (
    EMPTY_INPUT_REPLY,
    LightweightGanhuaEngine,
    clean_input_text,
)

PASS: list[str] = []
FAIL: list[str] = []


def check(cond: bool, name: str) -> None:
    (PASS if cond else FAIL).append(name)
    print(("✅ " if cond else "❌ ") + name)


def run_coro(coro):
    """輕量執行測試 coroutine，避免受限沙箱無法建立事件迴圈 socketpair。"""
    try:
        while True:
            yielded = coro.send(None)
            if yielded is not None:
                raise RuntimeError(f"測試 coroutine 意外等待非同步物件: {yielded!r}")
    except StopIteration as exc:
        return exc.value


def make_fake_bot(owner_id: int = 99999) -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix=("!", "/"), intents=intents)
    bot.owner_id = owner_id
    bot.notify_owner_error = AsyncMock()  # type: ignore[attr-defined]
    return bot


def make_fake_interaction(
    user_name: str = "測試仔",
    user_id: int = 10001,
    manage_guild: bool = False,
) -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    user = MagicMock(spec=discord.Member)
    user.id = user_id
    user.name = user_name
    user.display_name = user_name
    user.display_avatar = SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/0.png")
    user.guild_permissions = SimpleNamespace(manage_guild=manage_guild, administrator=False)
    interaction.user = user

    response = MagicMock()
    response.defer = AsyncMock()
    response.send_message = AsyncMock()
    response.is_done = MagicMock(return_value=False)
    interaction.response = response

    followup = MagicMock()
    followup.send = AsyncMock()
    interaction.followup = followup
    interaction.delete_original_response = AsyncMock()
    return interaction


def make_fake_message(content: str = "", attachments: list | None = None) -> MagicMock:
    message = MagicMock(spec=discord.Message)
    message.content = content
    message.attachments = attachments or []
    message.reply = AsyncMock()
    return message


def test_zero_deep_learning_deps() -> None:
    print("\n--- [1] 測試零深度學習框架依賴 ---")
    forbidden = ("torch", "transformers", "tensorflow")
    for mod_name in forbidden:
        check(mod_name not in sys.modules, f"執行環境未載入 {mod_name}")

    for rel_path in ("cogs/ganhua_engine.py", "cogs/ganhua.py"):
        full_path = os.path.join(PROJECT_ROOT, rel_path)
        with open(full_path, "r", encoding="utf-8") as fp:
            src = fp.read()
        has_dl_import = any(
            f"import {lib}" in src or f"from {lib}" in src
            for lib in forbidden
        )
        check(not has_dl_import, f"{rel_path} 原始碼完全不含深度學習框架匯入")


def test_memes_data_json() -> None:
    print("\n--- [2] 測試 memes_data.json 外部語料庫規格 ---")
    json_path = os.path.join(PROJECT_ROOT, "memes_data.json")
    check(os.path.exists(json_path), "專案根目錄存在 memes_data.json")
    with open(json_path, "r", encoding="utf-8") as fp:
        data = json.load(fp)

    cat_memes = data.get("categorized_memes", [])
    fb_memes = data.get("fallback_memes", [])
    check(isinstance(cat_memes, list) and len(cat_memes) >= 15, f"categorized_memes 至少 15 組（目前 {len(cat_memes)} 組）")
    check(isinstance(fb_memes, list) and len(fb_memes) >= 15, f"fallback_memes 至少 15 句（目前 {len(fb_memes)} 句）")

    all_valid = all(
        isinstance(item, dict)
        and isinstance(item.get("keywords"), list)
        and len(item["keywords"]) > 0
        and isinstance(item.get("replies"), list)
        and len(item["replies"]) > 0
        for item in cat_memes
    )
    check(all_valid, "所有主題皆包含非空的 keywords 與 replies 陣列")


def test_lightweight_engine() -> None:
    print("\n--- [3] 測試 LightweightGanhuaEngine 檢索、保底與熱重載 ---")
    check(clean_input_text(" <@123456>  明天要段考  <@!999> \n <#777> ") == "明天要段考", "clean_input_text 正確過濾 Mention 與空白")
    check(clean_input_text("<@123> <@&456>") == "", "純 Mention 清理後回傳空字串")

    engine = LightweightGanhuaEngine(data_path="memes_data.json")
    check(len(engine.categorized_memes) >= 30, f"引擎載入至少 30 組分類幹話（目前 {len(engine.categorized_memes)} 組）")
    check(len(engine.fallback_memes) >= 30, f"引擎載入至少 30 句萬用保底幹話（目前 {len(engine.fallback_memes)} 句）")

    # 測試毫秒級反應與關鍵字命中
    t0 = time.perf_counter()
    exam_reply = engine.reply("明天要段考微積分讀不完怎麼辦")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    exam_candidates = set(engine.categorized_memes[0][1])
    check(exam_reply in exam_candidates, "段考提問精準命中考試學業幹話庫")
    check(elapsed_ms < 50.0, f"單次推論耗時極低（{elapsed_ms:.2f} ms）")

    food_reply = engine.reply("好餓喔宵夜吃什麼義大利麵")
    food_candidates = set(engine.categorized_memes[2][1])
    check(food_reply in food_candidates, "宵夜飲食提問命中義大利麵混凝土／西北風幹話庫")

    # 測試新增之寶可夢梗、諧音梗與時事梗
    groudon_reply = engine.reply("固拉多為什麼不會飛 塞車")
    check(groudon_reply in set(engine.categorized_memes[20][1]), "固拉多梗精準命中寶可夢固拉多幹話庫")

    ptcg_reply = engine.reply("PTCG 小霞擲硬幣反面 開卡包")
    check(ptcg_reply in set(engine.categorized_memes[22][1]), "PTCG Pocket 抽卡梗精準命中卡牌幹話庫")

    pun_reply = engine.reply("台灣諧音梗 冷笑話 講個笑話")
    check(pun_reply in set(engine.categorized_memes[24][1]), "台灣諧音梗提問命中諧教冷笑話幹話庫")

    threads_reply = engine.reply("這波操作 YBSG 高麗菜 留友看")
    check(threads_reply in set(engine.categorized_memes[26][1]), "Threads 流行語命中高麗菜煮蛋桌幹話庫")

    stock_reply = engine.reply("台股 台積電 套牢 當沖 韭菜")
    check(stock_reply in set(engine.categorized_memes[29][1]), "台股韭菜時事提問命中股票幹話庫")

    # 測試未命中任何關鍵字時從 fallback_memes 抽取
    unmatched_reply = engine.reply("xyzqwertypoiuytrewq 完全不相關測試詞彙")
    check(unmatched_reply in set(engine.fallback_memes), "未命中關鍵字時從 fallback_memes 保底抽取")

    # 測試空輸入／純 Mention
    check(engine.reply("   <@12345>  ") == EMPTY_INPUT_REPLY, "過濾後為空字串時回傳預設無文字吐槽")

    # 測試隨機生成 random_reply()
    all_pool = {rep for _, reps in engine.categorized_memes for rep in reps} | set(engine.fallback_memes)
    rand_msg = engine.random_reply()
    check(isinstance(rand_msg, str) and rand_msg in all_pool, "random_reply() 從所有幹話語料總池隨機抽選")

    # 測試暫存 JSON 熱重載（不碰觸真實檔案）
    tmp_dir = tempfile.mkdtemp()
    try:
        tmp_json = os.path.join(tmp_dir, "custom_memes.json")
        with open(tmp_json, "w", encoding="utf-8") as fp:
            json.dump(
                {
                    "categorized_memes": [
                        {"keywords": ["測試熱重載"], "replies": ["第一版幹話"]}
                    ],
                    "fallback_memes": ["保底一號"],
                },
                fp,
                ensure_ascii=False,
            )
        hot_engine = LightweightGanhuaEngine(data_path=tmp_json)
        check(hot_engine.reply("測試熱重載") == "第一版幹話", "暫存 JSON 初次載入成功")

        with open(tmp_json, "w", encoding="utf-8") as fp:
            json.dump(
                {
                    "categorized_memes": [
                        {"keywords": ["測試熱重載"], "replies": ["第二版新梗"]},
                        {"keywords": ["新增主題"], "replies": ["熱更新成功"]},
                    ],
                    "fallback_memes": ["保底二號"],
                },
                fp,
                ensure_ascii=False,
            )
        reloaded_count = hot_engine.reload()
        check(reloaded_count == 2, "reload() 回傳最新載入的主題組數 (2)")
        check(hot_engine.reply("新增主題") == "熱更新成功", "reload() 後新加入的主題立刻生效")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_slash_commands() -> None:
    print("\n--- [4] 測試 /幹話 與 /ganhua 無參數隨機斜線指令 ---")
    bot = make_fake_bot()
    engine = LightweightGanhuaEngine(data_path="memes_data.json")
    cog = Ganhua(bot, engine=engine)
    run_coro(bot.add_cog(cog))

    zh_cmd = bot.tree.get_command("幹話")
    en_cmd = bot.tree.get_command("ganhua")
    check(zh_cmd is not None and isinstance(zh_cmd, app_commands.Command), "已註冊 /幹話 斜線指令")
    check(en_cmd is not None and isinstance(en_cmd, app_commands.Command), "已註冊 /ganhua 斜線指令")
    check(bot.tree.get_command("重載幹話庫") is None, "已移除冗餘的 /重載幹話庫 指令（統一使用 /reload_cogs）")
    check(bot.tree.get_command("reload_ganhua") is None, "已移除冗餘的 /reload_ganhua 指令")

    if isinstance(zh_cmd, app_commands.Command) and isinstance(en_cmd, app_commands.Command):
        check(len(zh_cmd.parameters) == 0, "/幹話 已移除所有參數")
        check(len(en_cmd.parameters) == 0, "/ganhua 已移除所有參數")

    all_pool = {rep for _, reps in engine.categorized_memes for rep in reps} | set(engine.fallback_memes)

    # 測試 /幹話 直接隨機生成幹話並公開發送
    interaction_zh = make_fake_interaction()
    run_coro(cog.ganhua_zh_slash.callback(cog, interaction_zh))
    interaction_zh.response.send_message.assert_awaited_once()
    zh_reply = interaction_zh.response.send_message.call_args.args[0]
    zh_kwargs = interaction_zh.response.send_message.call_args.kwargs
    check(zh_reply in all_pool, "/幹話 回傳幹話語料池內的隨機一句")
    check("ephemeral" not in zh_kwargs, "/幹話 預設公開發送至頻道")

    # 測試 /ganhua 直接隨機生成幹話
    interaction_en = make_fake_interaction()
    run_coro(cog.ganhua_slash.callback(cog, interaction_en))
    interaction_en.response.send_message.assert_awaited_once()
    en_reply = interaction_en.response.send_message.call_args.args[0]
    check(en_reply in all_pool, "/ganhua 回傳幹話語料池內的隨機一句")

    run_coro(bot.remove_cog(cog.qualified_name))


def test_context_menu() -> None:
    print("\n--- [5] 測試訊息右鍵選單「用幹話回覆」（無私人確認通知） ---")
    bot = make_fake_bot()
    engine = LightweightGanhuaEngine(data_path="memes_data.json")
    cog = Ganhua(bot, engine=engine)

    ctx_cmd = bot.tree.get_command("用幹話回覆", type=discord.AppCommandType.message)
    check(ctx_cmd is not None and isinstance(ctx_cmd, app_commands.ContextMenu), "已註冊右鍵訊息選單「用幹話回覆」")

    # 情境 1：純圖片 / 貼圖（無文字）
    interaction_img = make_fake_interaction()
    msg_img = make_fake_message(content="", attachments=[MagicMock()])
    run_coro(cog.ganhua_context_menu(interaction_img, msg_img))
    interaction_img.response.send_message.assert_awaited_once()
    check(interaction_img.response.send_message.call_args.kwargs["ephemeral"] is True, "純圖片/貼圖訊息以 ephemeral=True 提示無法吐槽")
    msg_img.reply.assert_not_awaited()

    # 情境 2：正常文字含 Mention，透過 target_message.reply 回覆並刪除互動佔位，不留私人通知
    interaction_ok = make_fake_interaction()
    msg_ok = make_fake_message(content=" <@111222> 借錢不還 下週還 ")
    run_coro(cog.ganhua_context_menu(interaction_ok, msg_ok))
    interaction_ok.response.defer.assert_awaited_once_with(ephemeral=True)
    msg_ok.reply.assert_awaited_once()
    reply_text = msg_ok.reply.call_args.args[0]
    pidgeot_candidates = set(engine.categorized_memes[10][1])
    check(reply_text in pidgeot_candidates, "右鍵訊息過濾 Mention 後精準檢索出比雕幹話")
    check(msg_ok.reply.call_args.kwargs["mention_author"] is False, "target_message.reply 關閉 mention_author")
    interaction_ok.delete_original_response.assert_awaited_once()
    interaction_ok.response.send_message.assert_not_awaited()
    interaction_ok.followup.send.assert_not_awaited()
    check(True, "右鍵成功回覆後刪除佔位回應，完全不發送私人通知")

    # 情境 3：頻道缺乏回覆權限時安全退回 followup.send
    interaction_fb = make_fake_interaction()
    msg_fb = make_fake_message(content="群組好安靜 好無聊")
    msg_fb.reply = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions"))
    run_coro(cog.ganhua_context_menu(interaction_fb, msg_fb))
    interaction_fb.response.defer.assert_awaited_once_with(ephemeral=True)
    interaction_fb.followup.send.assert_awaited_once()
    interaction_fb.delete_original_response.assert_not_awaited()
    fb_reply = interaction_fb.followup.send.call_args.args[0]
    check(fb_reply in set(engine.categorized_memes[9][1]), "reply 受限時安全退回 followup.send 並傳送對應幹話")

    run_coro(cog.cog_unload())
    check(bot.tree.get_command("用幹話回覆", type=discord.AppCommandType.message) is None, "cog_unload 正確卸載右鍵選單")


def test_main_integration() -> None:
    print("\n--- [6] 測試 main.py 整合與 !sync 指令 ---")
    import main as main_mod

    check("cogs.ganhua" in main_mod.INITIAL_EXTENSIONS, "main.INITIAL_EXTENSIONS 包含 cogs.ganhua")
    check(main_mod.bot.intents.message_content is True, "main.bot.intents.message_content 已啟用")

    sync_cmd = main_mod.bot.get_command("sync")
    check(sync_cmd is not None and len(sync_cmd.checks) >= 1, "main.bot 已註冊含 @commands.is_owner() 的 !sync 指令")

    fake_ctx = MagicMock(spec=commands.Context)
    fake_ctx.bot = MagicMock()
    fake_ctx.bot.tree = MagicMock()
    fake_ctx.bot.tree.sync = AsyncMock(return_value=[MagicMock(), MagicMock(), MagicMock()])
    fake_ctx.bot._print_synced_commands = MagicMock()
    fake_ctx.reply = AsyncMock()
    fake_ctx.guild = MagicMock(spec=discord.Guild)
    fake_ctx.guild.id = 123456
    fake_ctx.guild.name = "幹話測試群"

    run_coro(main_mod.sync_commands.callback(fake_ctx, None))
    fake_ctx.bot.tree.sync.assert_awaited_once_with()
    check("3" in fake_ctx.reply.call_args.args[0], "!sync 全域同步回報同步指令數")

    fake_ctx.bot.tree.sync.reset_mock()
    fake_ctx.reply.reset_mock()
    run_coro(main_mod.sync_commands.callback(fake_ctx, "guild"))
    fake_ctx.bot.tree.sync.assert_awaited_once_with(guild=fake_ctx.guild)
    check("幹話測試群" in fake_ctx.reply.call_args.args[0], "!sync guild 立即同步當前伺服器")


def test_engine_match_and_atomic_add() -> None:
    print("\n--- [7] 測試 match_reply 與 add_categorized_meme 原子寫入 ---")
    tmp_dir = tempfile.mkdtemp()
    try:
        tmp_json = os.path.join(tmp_dir, "memes_tmp.json")
        with open(tmp_json, "w", encoding="utf-8") as fp:
            json.dump(
                {
                    "categorized_memes": [
                        {"keywords": ["週一", "不想上班"], "replies": ["星期一就是人類集體意志的測試日。"]}
                    ],
                    "fallback_memes": ["保底幹話測試"],
                },
                fp,
                ensure_ascii=False,
            )

        engine = LightweightGanhuaEngine(data_path=tmp_json)
        check(engine.match_reply("週一 不想上班") == "星期一就是人類集體意志的測試日。", "match_reply 命中時回傳對應幹話")
        check(engine.match_reply("完全無關星際黑洞量子貓") is None, "match_reply 未命中時回傳 None")
        check(engine.match_reply("   <@12345>  ") is None, "match_reply 空輸入時回傳 None")
        check(engine.fallback_reply() == "保底幹話測試", "fallback_reply 回傳保底池內容")

        check(not engine.add_categorized_meme([], "缺少關鍵字"), "add_categorized_meme 拒絕空關鍵字")
        check(not engine.add_categorized_meme(["測試"], "   "), "add_categorized_meme 拒絕空幹話")

        added = engine.add_categorized_meme(
            ["手搖飲", "珍奶", "手搖飲", "微糖"],
            "台南的微糖就是台北的全糖加倍。",
        )
        check(added is True, "add_categorized_meme 成功寫入新幹話")
        check(
            engine.match_reply("買手搖飲點珍奶微糖") == "台南的微糖就是台北的全糖加倍。",
            "add_categorized_meme 寫入後無需手動 reload 即可立刻命中新關鍵字",
        )

        # 相同關鍵字集合再次寫入應合併至同一分類而不重複建立
        added_same = engine.add_categorized_meme(
            ["微糖", "手搖飲", "珍奶"],
            "喝手搖飲配雞排才是標準台灣日常。",
        )
        check(added_same is True, "相同關鍵字集合追加新幹話成功")
        engine.add_categorized_meme(["珍奶", "手搖飲", "微糖"], "喝手搖飲配雞排才是標準台灣日常。")

        with open(tmp_json, "r", encoding="utf-8") as fp:
            saved = json.load(fp)
        check(len(saved["categorized_memes"]) == 2, "相同關鍵字集合自動合併，不重複新增分類項目")
        check(
            saved["categorized_memes"][1]["replies"]
            == ["台南的微糖就是台北的全糖加倍。", "喝手搖飲配雞排才是標準台灣日常。"],
            "合併時保留原順序且過濾重複幹話文字",
        )
        check(saved["fallback_memes"] == ["保底幹話測試"], "寫入時完整保留既有 fallback_memes")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_llm_prompt_parser_and_api() -> None:
    print("\n--- [8] 測試幹話提示詞格式、JSON 解析與快速免費模型呼叫 ---")
    check("JSON" in GANHUA_SYSTEM_PROMPT, "後台系統提示詞直接要求 JSON 格式輸出")
    check('"keywords"' in GANHUA_SYSTEM_PROMPT and '"reply"' in GANHUA_SYSTEM_PROMPT, "提示詞明確規範 keywords 與 reply 欄位")
    check("關鍵字" in GANHUA_SYSTEM_PROMPT, "提示詞明確要求 AI 填入關鍵字")
    check(GANHUA_PRIMARY_MODEL == "gemini-3.5-flash-lite", "主模型固定為高速免費 gemini-3.5-flash-lite")
    check(GANHUA_FALLBACK_MODEL == "z-ai/glm-5.3-flash", "備援模型固定為高速免費 z-ai/glm-5.3-flash")

    with open(os.path.join(PROJECT_ROOT, "cogs/ganhua.py"), "r", encoding="utf-8") as fp:
        ganhua_src = fp.read()
    check("ministral-8b-latest" not in ganhua_src, "cogs/ganhua.py 已完全移除需訂閱的 ministral-8b-latest")

    parsed_pure = parse_generated_ganhua_payload('{"keywords": ["電梯", "遲到"], "reply": "電梯永遠在你趕時間的時候每層都停。"}')
    check(
        parsed_pure == (["電梯", "遲到"], "電梯永遠在你趕時間的時候每層都停。"),
        "parse_generated_ganhua_payload 正確解析純 JSON",
    )

    parsed_fence = parse_generated_ganhua_payload(
        '<think>想一下</think>\n```json\n{"keywords": ["冷氣", "電費", "冷氣"], "replies": ["夏天開冷氣就是在幫台電做業績。"]}\n```'
    )
    check(
        parsed_fence == (["冷氣", "電費"], "夏天開冷氣就是在幫台電做業績。"),
        "parse_generated_ganhua_payload 支援移除 think/code fence、關鍵字去重與 replies 容錯",
    )

    check(parse_generated_ganhua_payload("這不是 JSON") is None, "非法 JSON 回傳 None")
    check(parse_generated_ganhua_payload('{"keywords": [], "reply": "缺關鍵字"}') is None, "空 keywords 回傳 None")
    check(parse_generated_ganhua_payload('{"keywords": ["測試"], "reply": ""}') is None, "空 reply 回傳 None")

    bot = make_fake_bot()
    tmp_dir = tempfile.mkdtemp()
    try:
        tmp_json = os.path.join(tmp_dir, "memes_api.json")
        with open(tmp_json, "w", encoding="utf-8") as fp:
            json.dump({"categorized_memes": [], "fallback_memes": ["保底幹話"]}, fp, ensure_ascii=False)

        cog = Ganhua(bot, engine=LightweightGanhuaEngine(data_path=tmp_json))

        # 缺少任何 API Key 時安全回傳 None
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "NVIDIA_API_KEY": "", "NVIDIA_NIM_API_KEY": ""},
            clear=False,
        ):
            res_no_key = run_coro(cog._generate_ganhua_via_llm("今天公車又誤點"))
        check(res_no_key is None, "未設定任何可用 API Key 時安全回傳 None")

        # 正常呼叫 gemini-3.5-flash-lite 並帶系統提示詞、minimal 思考與 json_object 格式
        mock_post = AsyncMock(
            return_value=(
                200,
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "keywords": ["公車", "誤點", "通勤"],
                                            "reply": "台灣公車的準點率跟老闆加薪承諾一樣只存在傳說裡。",
                                        },
                                        ensure_ascii=False,
                                    )
                                }
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
            )
        )
        cog._post_llm_chat = mock_post  # type: ignore[method-assign]
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test-gemini-secret", "NVIDIA_API_KEY": ""},
            clear=False,
        ):
            res_ok = run_coro(cog._generate_ganhua_via_llm("今天公車又誤點"))

        check(
            res_ok == (["公車", "誤點", "通勤"], "台灣公車的準點率跟老闆加薪承諾一樣只存在傳說裡。"),
            "_generate_ganhua_via_llm 正確解析 API 回傳幹話與關鍵字",
        )
        sent_url, sent_api_key, sent_payload = mock_post.call_args.args
        check("generativelanguage.googleapis.com" in sent_url, "優先呼叫 Gemini OpenAI 相容端點")
        check(sent_api_key == "test-gemini-secret", "使用 GEMINI_API_KEY 呼叫 API")
        check(sent_payload["model"] == "gemini-3.5-flash-lite", "請求 payload 指定高速 gemini-3.5-flash-lite")
        check(sent_payload["reasoning_effort"] == "minimal", "主模型啟用 reasoning_effort=minimal 加速回覆")
        check(sent_payload["response_format"] == {"type": "json_object"}, "請求 payload 啟用 json_object 格式")
        check(sent_payload["messages"][0]["content"] == GANHUA_SYSTEM_PROMPT, "請求附帶後台格式規範系統提示詞")

        # 若端點回報 400 不支援 response_format / reasoning_effort，應自動降級重試
        mock_retry = AsyncMock(
            side_effect=[
                (400, '{"error": "response_format and reasoning_effort not supported"}'),
                (
                    200,
                    json.dumps(
                        {
                            "choices": [
                                {
                                    "message": {
                                        "content": '{"keywords": ["降級"], "reply": "沒關係，降級重試照樣能嘴。"}'
                                    }
                                }
                            ]
                        },
                        ensure_ascii=False,
                    ),
                ),
            ]
        )
        cog._post_llm_chat = mock_retry  # type: ignore[method-assign]
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test-gemini-secret", "NVIDIA_API_KEY": ""},
            clear=False,
        ):
            res_retry = run_coro(cog._generate_ganhua_via_llm("測試降級"))
        check(mock_retry.await_count == 2, "遇到 400 參數錯誤時自動移除不支援參數並重試")
        retried_payload = mock_retry.call_args_list[1].args[2]
        check(
            "response_format" not in retried_payload and "reasoning_effort" not in retried_payload,
            "重試請求已移除 response_format 與 reasoning_effort",
        )
        check(res_retry == (["降級"], "沒關係，降級重試照樣能嘴。"), "降級重試成功取得解析結果")

        # Gemini HTTP 500 失敗時自動切換至 NVIDIA NIM z-ai/glm-5.3-flash 備援
        mock_failover = AsyncMock(
            side_effect=[
                (500, "Gemini Internal Server Error"),
                (
                    200,
                    json.dumps(
                        {
                            "choices": [
                                {
                                    "message": {
                                        "content": '{"keywords": ["備援", "高速"], "reply": "主線塞車直接切備援高架橋，幹話照送不誤。"}'
                                    }
                                }
                            ]
                        },
                        ensure_ascii=False,
                    ),
                ),
            ]
        )
        cog._post_llm_chat = mock_failover  # type: ignore[method-assign]
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test-gemini-secret", "NVIDIA_API_KEY": "test-nvidia-secret"},
            clear=False,
        ):
            res_failover = run_coro(cog._generate_ganhua_via_llm("測試容錯備援"))
        check(mock_failover.await_count == 2, "Gemini 失敗時自動切換至備援模型")
        fb_url, fb_key, fb_payload = mock_failover.call_args_list[1].args
        check("integrate.api.nvidia.com" in fb_url and fb_key == "test-nvidia-secret", "備援呼叫 NVIDIA NIM 端點與金鑰")
        check(fb_payload["model"] == "z-ai/glm-5.3-flash", "備援模型指定 z-ai/glm-5.3-flash")
        check(
            res_failover == (["備援", "高速"], "主線塞車直接切備援高架橋，幹話照送不誤。"),
            "備援容錯成功取得生成幹話與關鍵字",
        )

        # 全部模型皆失敗時安全回傳 None
        cog._post_llm_chat = AsyncMock(return_value=(503, "Service Unavailable"))  # type: ignore[method-assign]
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test-gemini-secret", "NVIDIA_API_KEY": "test-nvidia-secret"},
            clear=False,
        ):
            res_err = run_coro(cog._generate_ganhua_via_llm("伺服器錯誤"))
        check(res_err is None, "所有快速模型皆失敗時安全回傳 None")

        run_coro(cog.cog_unload())
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_context_menu_ai_fallback_and_persist() -> None:
    print("\n--- [9] 測試右鍵選單無匹配時呼叫 AI 生成、僅輸出幹話與自動入庫 ---")
    tmp_dir = tempfile.mkdtemp()
    try:
        tmp_json = os.path.join(tmp_dir, "memes_flow.json")
        with open(tmp_json, "w", encoding="utf-8") as fp:
            json.dump(
                {
                    "categorized_memes": [
                        {"keywords": ["明天要段考", "段考"], "replies": ["本地命中段考幹話！"]}
                    ],
                    "fallback_memes": ["保底萬用幹話"],
                },
                fp,
                ensure_ascii=False,
            )

        bot = make_fake_bot()
        engine = LightweightGanhuaEngine(data_path=tmp_json)
        cog = Ganhua(bot, engine=engine)

        mock_post = AsyncMock(
            return_value=(
                200,
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "keywords": ["貓咪", "半夜跑酷", "主子"],
                                            "reply": "貓咪半夜三點跑酷不是失眠，是在幫你檢查屋頂隔音。",
                                        },
                                        ensure_ascii=False,
                                    )
                                }
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
            )
        )
        cog._post_llm_chat = mock_post  # type: ignore[method-assign]

        # 1) 本地命中時不應呼叫 LLM API
        inter_hit = make_fake_interaction()
        msg_hit = make_fake_message(content="明天要段考怎麼辦")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.ganhua_context_menu(inter_hit, msg_hit))
        mock_post.assert_not_awaited()
        check(msg_hit.reply.call_args.args[0] == "本地命中段考幹話！", "本地命中時直接回覆本地幹話且不呼叫 API")

        # 2) 本地無匹配時呼叫 gemini-3.5-flash-lite，只輸出幹話內容並自動寫入 JSON
        inter_miss = make_fake_interaction()
        msg_miss = make_fake_message(content="我家貓咪每天半夜跑酷都不睡覺")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.ganhua_context_menu(inter_miss, msg_miss))
        mock_post.assert_awaited_once()
        bot_output = msg_miss.reply.call_args.args[0]
        check(bot_output == "貓咪半夜三點跑酷不是失眠，是在幫你檢查屋頂隔音。", "無匹配時機器人訊息只輸出純幹話內容")
        check("keywords" not in bot_output and "{" not in bot_output, "機器人輸出不包含 JSON 或關鍵字欄位")

        with open(tmp_json, "r", encoding="utf-8") as fp:
            saved_data = json.load(fp)
        check(len(saved_data["categorized_memes"]) == 2, "AI 生成之幹話與關鍵字已自動寫入 JSON 檔")
        check(
            saved_data["categorized_memes"][1]
            == {
                "keywords": ["貓咪", "半夜跑酷", "主子"],
                "replies": ["貓咪半夜三點跑酷不是失眠，是在幫你檢查屋頂隔音。"],
            },
            "寫入 JSON 的格式完全符合 categorized_memes 結構",
        )

        # 3) 第二次針對同樣話題執行右鍵回覆時直接命中本地 JSON，不再呼叫 API
        mock_post.reset_mock()
        inter_second = make_fake_interaction()
        msg_second = make_fake_message(content="主子又在貓咪半夜跑酷")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.ganhua_context_menu(inter_second, msg_second))
        mock_post.assert_not_awaited()
        check(
            msg_second.reply.call_args.args[0] == "貓咪半夜三點跑酷不是失眠，是在幫你檢查屋頂隔音。",
            "自動入庫後第二次命中相同關鍵字不再呼叫 API",
        )

        # 4) 無匹配且 API 失敗時安全退回保底池，不汙染 JSON 檔
        cog._post_llm_chat = AsyncMock(return_value=(503, "Service Unavailable"))  # type: ignore[method-assign]
        inter_fail = make_fake_interaction()
        msg_fail = make_fake_message(content="宇宙大爆炸前的湯圓口味")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.ganhua_context_menu(inter_fail, msg_fail))
        check(msg_fail.reply.call_args.args[0] == "保底萬用幹話", "API 失敗時安全退回保底幹話池")
        with open(tmp_json, "r", encoding="utf-8") as fp:
            saved_after_fail = json.load(fp)
        check(len(saved_after_fail["categorized_memes"]) == 2, "API 失敗時不會寫入異常資料至 JSON")

        run_coro(cog.cog_unload())
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_reply_message_ganhua_command() -> None:
    print("\n--- [10] 測試回覆其他訊息時輸入 /幹話 或 /ganhua 觸發相同邏輯 ---")
    tmp_dir = tempfile.mkdtemp()
    try:
        tmp_json = os.path.join(tmp_dir, "memes_reply_cmd.json")
        with open(tmp_json, "w", encoding="utf-8") as fp:
            json.dump(
                {
                    "categorized_memes": [
                        {"keywords": ["明天要段考", "段考"], "replies": ["本地命中段考幹話！"]}
                    ],
                    "fallback_memes": ["保底萬用幹話"],
                },
                fp,
                ensure_ascii=False,
            )

        bot = make_fake_bot()
        engine = LightweightGanhuaEngine(data_path=tmp_json)
        cog = Ganhua(bot, engine=engine)

        # 確認未註冊傳統前綴指令
        check(bot.get_command("幹話") is None, "未註冊傳統前綴指令 !幹話 / /幹話")
        check(bot.get_command("ganhua") is None, "未註冊傳統前綴指令 !ganhua / /ganhua")

        mock_post = AsyncMock(
            return_value=(
                200,
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "keywords": ["便當", "漲價", "荷包"],
                                            "reply": "便當漲價沒關係，至少你的食量也一起被錢包物理節食了。",
                                        },
                                        ensure_ascii=False,
                                    )
                                }
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
            )
        )
        cog._post_llm_chat = mock_post  # type: ignore[method-assign]

        def make_channel(channel_id: int = 88888, fetch_map: dict | None = None) -> MagicMock:
            ch = MagicMock()
            ch.id = channel_id
            ch.send = AsyncMock()

            async def _fetch(mid: int):
                if fetch_map and mid in fetch_map:
                    return fetch_map[mid]
                raise discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Message")

            ch.fetch_message = AsyncMock(side_effect=_fetch)
            return ch

        def make_chat_msg(
            content: str = "",
            *,
            is_bot: bool = False,
            channel: MagicMock | None = None,
            ref_msg_id: int | None = None,
            resolved: object = None,
            ref_channel_id: int | None = None,
            snapshots: list | None = None,
        ) -> MagicMock:
            msg = MagicMock(spec=discord.Message)
            msg.content = content
            msg.author = SimpleNamespace(bot=is_bot, id=55555)
            msg.channel = channel or make_channel()
            msg.reply = AsyncMock()
            msg.message_snapshots = snapshots or []
            if ref_msg_id is not None:
                msg.reference = SimpleNamespace(
                    message_id=ref_msg_id,
                    channel_id=ref_channel_id if ref_channel_id is not None else msg.channel.id,
                    resolved=resolved,
                    type=None,
                )
            else:
                msg.reference = None
            return msg

        # 1) 非回覆訊息、一般聊天包含 /幹話、Bot 訊息、轉發訊息均不觸發
        ch_ignore = make_channel()
        for ignored_msg in (
            make_chat_msg("/幹話", channel=ch_ignore, ref_msg_id=None),
            make_chat_msg("剛才用了 /幹話 好笑", channel=ch_ignore, ref_msg_id=1, resolved=make_chat_msg("早安")),
            make_chat_msg("/幹話", is_bot=True, channel=ch_ignore, ref_msg_id=1, resolved=make_chat_msg("早安")),
            make_chat_msg("/幹話", channel=ch_ignore, ref_msg_id=1, resolved=make_chat_msg("早安"), snapshots=[MagicMock()]),
        ):
            with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
                run_coro(cog.on_message(ignored_msg))
        mock_post.assert_not_awaited()
        ch_ignore.send.assert_not_awaited()
        check(True, "非回覆訊息、一般對話夾帶指令、Bot 與轉發訊息皆不誤觸發")

        # 2) 回覆本地命中訊息並輸入 /幹話：直接針對對象訊息回覆且不呼叫 API
        ch_hit = make_channel()
        target_hit = make_chat_msg("明天要段考救命", channel=ch_hit)
        trigger_hit = make_chat_msg(" /幹話 ", channel=ch_hit, ref_msg_id=101, resolved=target_hit)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.on_message(trigger_hit))
        mock_post.assert_not_awaited()
        target_hit.reply.assert_awaited_once()
        check(target_hit.reply.call_args.args[0] == "本地命中段考幹話！", "回覆本地命中訊息輸入 /幹話 時直接輸出本地幹話")
        check(target_hit.reply.call_args.kwargs["mention_author"] is False, "回覆對象訊息時關閉 mention_author")

        # 3) 回覆無本地匹配訊息並輸入 /ganhua（含大小寫）：呼叫高速免費模型、僅輸出純幹話並自動入庫
        ch_miss = make_channel()
        target_miss = make_chat_msg("今天中午便當又漲價了氣死", channel=ch_miss)
        trigger_miss = make_chat_msg(" /Ganhua ", channel=ch_miss, ref_msg_id=102, resolved=target_miss)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.on_message(trigger_miss))
        mock_post.assert_awaited_once()
        target_miss.reply.assert_awaited_once()
        ai_out = target_miss.reply.call_args.args[0]
        check(ai_out == "便當漲價沒關係，至少你的食量也一起被錢包物理節食了。", "回覆訊息輸入 /ganhua 無匹配時只輸出純幹話內容")
        check("keywords" not in ai_out and "{" not in ai_out, "回覆訊息觸發時同樣不輸出 JSON 或關鍵字")

        with open(tmp_json, "r", encoding="utf-8") as fp:
            saved_data = json.load(fp)
        check(len(saved_data["categorized_memes"]) == 2, "回覆訊息觸發 AI 生成後自動寫入 JSON")
        check(
            saved_data["categorized_memes"][1]
            == {
                "keywords": ["便當", "漲價", "荷包"],
                "replies": ["便當漲價沒關係，至少你的食量也一起被錢包物理節食了。"],
            },
            "自動寫入的關鍵字與幹話格式完全正確",
        )

        # 4) reference.resolved 為 None 時應透過 fetch_message 抓取對象訊息，且第二次同主題不再呼叫 API
        mock_post.reset_mock()
        target_fetched = make_chat_msg("中午買便當發現漲價傷荷包")
        ch_fetch = make_channel(fetch_map={202: target_fetched})
        trigger_fetch = make_chat_msg("/幹話", channel=ch_fetch, ref_msg_id=202, resolved=None)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.on_message(trigger_fetch))
        ch_fetch.fetch_message.assert_awaited_once_with(202)
        mock_post.assert_not_awaited()
        check(
            target_fetched.reply.call_args.args[0] == "便當漲價沒關係，至少你的食量也一起被錢包物理節食了。",
            "resolved 為 None 時透過 fetch_message 抓取對象並命中已入庫幹話",
        )

        # 5) 被回覆的對象訊息無文字時回覆提示且不呼叫 API
        ch_empty = make_channel()
        target_empty = make_chat_msg(" <@999888> ", channel=ch_empty)
        trigger_empty = make_chat_msg("/幹話", channel=ch_empty, ref_msg_id=303, resolved=target_empty)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.on_message(trigger_empty))
        mock_post.assert_not_awaited()
        target_empty.reply.assert_not_awaited()
        trigger_empty.reply.assert_awaited_once()
        check("沒有文字內容" in trigger_empty.reply.call_args.args[0], "被回覆訊息無文字時給予友善提示")

        # 6) ref_msg.reply 權限受限時安全退回 channel.send
        ch_fb = make_channel()
        target_fb = make_chat_msg("明天要段考", channel=ch_fb)
        target_fb.reply = AsyncMock(
            side_effect=discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions")
        )
        trigger_fb = make_chat_msg("/幹話", channel=ch_fb, ref_msg_id=404, resolved=target_fb)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini-secret"}, clear=False):
            run_coro(cog.on_message(trigger_fb))
        ch_fb.send.assert_awaited_once()
        check(ch_fb.send.call_args.args[0] == "本地命中段考幹話！", "對象訊息 reply 受限時安全退回 channel.send")

        run_coro(cog.cog_unload())
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    test_zero_deep_learning_deps()
    test_memes_data_json()
    test_lightweight_engine()
    test_slash_commands()
    test_context_menu()
    test_main_integration()
    test_engine_match_and_atomic_add()
    test_llm_prompt_parser_and_api()
    test_context_menu_ai_fallback_and_persist()
    test_reply_message_ganhua_command()

    print(f"\n共 {len(PASS) + len(FAIL)} 項測試：{len(PASS)} 通過，{len(FAIL)} 失敗")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
