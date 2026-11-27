import os
import sys
import time
import traceback

from utils.memory import configure_low_memory_gc, trim_process_memory

# 啟動早期即套用低記憶體 GC 門檻，降低容器常駐記憶體佔用
configure_low_memory_gc()

import discord
from discord.ext import commands, tasks
from discord import app_commands
from dotenv import load_dotenv

from cogs.sanitize import redact_secrets
from cogs.web_server import app, start_web_server, mark_bot_connected, mark_bot_disconnected, get_bot_uptime

# ================= 環境變數載入 =================
dotenv_path = os.path.join(os.path.dirname(__file__), '.env')
load_dotenv(dotenv_path=dotenv_path)

TOKEN = os.getenv('DISCORD_TOKEN')
CWA_API_KEY = os.getenv('CWA_API_KEY')  # 由 cogs/weather.py 讀取，這裡僅做啟動前檢查
OWNER_ID = os.getenv('DISCORD_OWNER_ID') or os.getenv('OWNER_ID')
try:
    OWNER_ID = int(OWNER_ID) if OWNER_ID else None
except ValueError:
    print('❌ 環境變數 DISCORD_OWNER_ID 必須是 Discord 使用者 ID 的整數格式。')
    OWNER_ID = None

OWNER_GUILD_ID = os.getenv('DISCORD_OWNER_GUILD_ID') or os.getenv('OWNER_GUILD_ID')
try:
    OWNER_GUILD_ID = int(OWNER_GUILD_ID) if OWNER_GUILD_ID else None
except ValueError:
    print('❌ 環境變數 DISCORD_OWNER_GUILD_ID 必須是 Discord 伺服器 ID 的整數格式。')
    OWNER_GUILD_ID = None


def _parse_int_env(name: str, default: int, minimum: int) -> int:
    """安全解析整數環境變數並套用最小值保護；格式異常時回退預設值。"""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return max(minimum, default)
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        print(f"⚠️ 環境變數 {name} 格式無效（{raw!r}），將使用預設值 {default}。")
        return max(minimum, default)


# ================= Owner DM 錯誤通知限流（H4） =================
# 修正：任何使用者只要連續觸發錯誤（例如狂打外部 API 或輸入異常內容），
# 就會透過 notify_owner_error 灌爆開發者的 DM，也可能撞到 Discord 的 DM
# rate limit。這裡加入兩層保護：
#   1. 去重：相同「錯誤類型 + 錯誤訊息」在 OWNER_ERROR_DEDUP_SECONDS 秒內只送一次。
#   2. 上限：任何 60 秒滾動視窗內最多送 OWNER_ERROR_MAX_PER_WINDOW 封，
#      超過就略過並在後台 log 提示（錯誤本身仍會完整印到 stderr，不會漏掉）。
OWNER_ERROR_DEDUP_SECONDS = 60.0
OWNER_ERROR_MAX_PER_WINDOW = 5
OWNER_ERROR_WINDOW_SECONDS = 60.0
_owner_error_last_sent: dict[str, float] = {}
_owner_error_send_times: list[float] = []


def _should_send_owner_error(error: Exception) -> bool:
    """判斷這個錯誤是否應該送出 DM 通知（去重 + 速率限制）。"""
    now = time.monotonic()
    key = f"{type(error).__name__}:{str(error)[:200]}"

    last = _owner_error_last_sent.get(key)
    if last is not None and now - last < OWNER_ERROR_DEDUP_SECONDS:
        return False

    global _owner_error_send_times
    _owner_error_send_times = [t for t in _owner_error_send_times if now - t < OWNER_ERROR_WINDOW_SECONDS]
    if len(_owner_error_send_times) >= OWNER_ERROR_MAX_PER_WINDOW:
        print(
            f"⚠️ 達到 owner 錯誤通知上限（{OWNER_ERROR_MAX_PER_WINDOW} 封 / {OWNER_ERROR_WINDOW_SECONDS:.0f} 秒），"
            "略過這次 DM 通知（錯誤仍會印在後台 log）。"
        )
        return False

    _owner_error_last_sent[key] = now
    _owner_error_send_times.append(now)
    return True

intents = discord.Intents.default()
intents.message_content = True
intents.members = True       # on_member_join（歡迎訊息）需要
intents.voice_states = True  # /music_join、/music_leave（語音狀態）需要，第1週新增

# 每週新增的功能模組，依序加入這個清單即可自動載入
INITIAL_EXTENSIONS = [
    'cogs.general',       # /ping /choice /quotes
    'cogs.weather',       # /weather
    'cogs.bus',           # /bus
    'cogs.server_info',   # /server_info
    'cogs.welcome',       # /welcome_active /welcome_inactive + on_member_join
    'cogs.reaction_roles',  # /reaction_roles_create /reaction_roles_edit 表符身份組（重用 cogs.welcome 的設定檔工具）
    'cogs.auto_reply',    # /auto_reply_add /auto_reply_edit /auto_reply_list /auto_reply_remove 關鍵字自動回覆（重用 cogs.welcome 的頻道驗證工具）
    'cogs.music',         # /music_join /music_leave /music_play ...（第1週新增，之後每週持續擴充）
    'cogs.tts',           # /tts 文字轉語音 (gTTS)
    'cogs.shortener',     # /shorten /reurl 短網址產生器 (reurl.cc API)
    'cogs.economy',       # /economy_daily /economy_hourly /economy_balance /economy_leaderboard /economy_pay /economy_slots /economy_gamble /economy_blackjack /economy_scratch /economy_admin 經濟系統
    'cogs.ai',            # /ai /ai_config 智慧對話 (OpenRouter 免費模型)
    'cogs.temp_message',  # /temp_message + 右鍵選單「限時訊息」
    'cogs.ganhua',        # /幹話 /ganhua + 右鍵選單「用幹話回覆」（輕量級 TF-IDF 台灣幹話產生器）
    'cogs.manage',        # /manage_* 伺服器管理者專用管理指令（成員審核、頻道與訊息管理、身分組／暱稱／語音控制）
]


class MyBot(commands.Bot):
    def __init__(self):
        max_messages = _parse_int_env("BOT_MAX_MESSAGES", 300, 50)
        super().__init__(command_prefix=('!', '/'), intents=intents, max_messages=max_messages)
        self._global_synced = False
        self.owner_id = OWNER_ID
        self.owner_guild_id = OWNER_GUILD_ID

    @tasks.loop(minutes=10)
    async def periodic_memory_trim(self):
        """定期執行垃圾回收並於 Linux 環境嘗試歸還閒置堆積記憶體給作業系統。"""
        trim_process_memory()

    async def close(self):
        """安全停止定期記憶體整理背景任務後再關閉機器人連線。"""
        if self.periodic_memory_trim.is_running():
            self.periodic_memory_trim.cancel()
        await super().close()

    def _print_synced_commands(self, synced_commands, scope: str):
        if not synced_commands:
            print(f"ℹ️ [{scope}] 本次沒有任何指令同步成功。")
            return
        slash_names = [
            cmd.name for cmd in synced_commands
            if getattr(cmd, 'type', discord.AppCommandType.chat_input) == discord.AppCommandType.chat_input
        ]
        msg_menu_names = [
            cmd.name for cmd in synced_commands
            if getattr(cmd, 'type', discord.AppCommandType.chat_input) == discord.AppCommandType.message
        ]
        user_menu_names = [
            cmd.name for cmd in synced_commands
            if getattr(cmd, 'type', discord.AppCommandType.chat_input) == discord.AppCommandType.user
        ]

        if slash_names:
            print(f"ℹ️ [{scope}] 已同步指令：{slash_names}")
        if msg_menu_names:
            print(f"ℹ️ [{scope}] 已同步右鍵訊息選單：{msg_menu_names}")
        if user_menu_names:
            print(f"ℹ️ [{scope}] 已同步右鍵成員選單：{user_menu_names}")

    async def on_connect(self):
        print("ℹ️ on_connect event fired")

    async def notify_owner_error(self, error: Exception, interaction: discord.Interaction | None = None, extra_info: str = ""):
        """統一的錯誤回報函式，所有 Cog 都透過 self.bot.notify_owner_error(...) 呼叫。"""
        if not self.owner_id:
            return

        # H4 限流：去重 + 速率限制，避免被惡意使用者灌爆 DM。
        if not _should_send_owner_error(error):
            return

        try:
            owner = self.get_user(self.owner_id)
            if owner is None:
                owner = await self.fetch_user(self.owner_id)
            if owner is None:
                print(f"❌ 無法取得管理者 Discord 使用者: {self.owner_id}")
                return

            command_name = interaction.command.name if interaction and interaction.command else 'N/A'
            user_info = f"{interaction.user} ({interaction.user.id})" if interaction else 'N/A'
            guild_info = f"{interaction.guild} ({interaction.guild.id})" if interaction and interaction.guild else 'Direct Message / N/A'
            trace = ''.join(traceback.format_exception(type(error), error, error.__traceback__))

            err_str = redact_secrets(str(error))
            if len(err_str) > 300:
                err_str = err_str[:297] + "..."

            header = (
                f"⚠️ **機器人錯誤通知**\n"
                f"**使用者**: {user_info}\n"
                f"**伺服器**: {guild_info}\n"
                f"**指令**: {command_name}\n"
                f"**錯誤類型**: {type(error).__name__}\n"
                f"**錯誤訊息**: {err_str}\n"
            )
            if extra_info:
                clean_extra = redact_secrets(extra_info)
                if len(clean_extra) > 200:
                    clean_extra = clean_extra[:197] + "..."
                header += f"**額外資訊**: {clean_extra}\n"

            # Discord 單則訊息上限 2000 字元，保留 50 字元餘裕給代碼區塊與換行
            max_trace_len = 1950 - len(header) - len("```py\n\n```")
            if max_trace_len > 100:
                trace_clean = redact_secrets(trace)
                if len(trace_clean) > max_trace_len:
                    trace_clean = trace_clean[-max_trace_len:]
                content = f"{header}```py\n{trace_clean}\n```"
            else:
                content = header[:1950]

            await owner.send(content)
        except discord.HTTPException as exc:
            print(f"❌ 無法將錯誤 DM 給管理者: {exc}")
        except Exception as exc:
            print(f"❌ notify_owner_error 發生例外: {exc}")

    async def setup_hook(self):
        # 綁定全局 app command 錯誤處理器
        self.tree.on_error = self.on_app_command_error

        # 初始化 SQLite 資料庫（建立資料表與自動資料遷移）
        try:
            from cogs.database import init_db
            init_db()
            print("📦 SQLite 資料庫初始化完成（已確認資料表與既有資料遷移）。")
        except Exception as e:
            print(f"⚠️ SQLite 資料庫初始化失敗: {e}")
            traceback.print_exc()

        print("🔧 開始載入 Cogs...")
        for extension in INITIAL_EXTENSIONS:
            try:
                await self.load_extension(extension)
                print(f"✅ 已載入模組：{extension}")
            except Exception as e:
                print(f"❌ 載入模組 {extension} 失敗：{e}")
                traceback.print_exc()

        if self.owner_guild_id:
            print(f"ℹ️ [同步策略] owner_guild_id 已設定，將先同步 owner guild ({self.owner_guild_id})。")
            print(f"⏳ [後台提示] 正在同步 owner guild ({self.owner_guild_id}) 的指令...")
            try:
                guild = self.get_guild(self.owner_guild_id) or discord.Object(id=self.owner_guild_id)
                synced = await self.tree.sync(guild=guild)
                self._global_synced = True
                print(f"✅ 成功同步了 {len(synced)} 個 guild 指令到伺服器 {self.owner_guild_id}！")
                self._print_synced_commands(synced, 'guild')
            except Exception as e:
                print(f"⚠️ owner guild 同步失敗，將改為全域同步：{e}")
                traceback.print_exc()

        print("⏳ [後台提示] 正在向 Discord 官方伺服器發送全域指令同步請求...")
        print("ℹ️ [同步策略] guild sync 已完成，接著實際執行全域同步以便確認全域指令狀態。")
        try:
            synced = await self.tree.sync()
            self._global_synced = True
            print(f"✅ 成功同步了 {len(synced)} 個全域斜線指令！")
            self._print_synced_commands(synced, 'global')
        except Exception as e:
            print(f"❌ 同步全域指令時發生錯誤: {e}")
            traceback.print_exc()

        # 啟動週期性記憶體回收與堆積歸還任務
        if not self.periodic_memory_trim.is_running():
            self.periodic_memory_trim.start()

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        responded = interaction.response.is_done()

        if isinstance(error, app_commands.CommandOnCooldown):
            msg = f"系統冷卻中，請稍後再試！(還需 {error.retry_after:.1f} 秒)"
        elif isinstance(error, app_commands.TransformerError):
            # 參數轉換失敗（例如在需要文字頻道的參數選了語音/論壇頻道），
            # 屬於使用者輸入問題，直接給出友善提示即可，不需要回報開發者。
            transformer_name = getattr(error.transformer, '_error_display_name', type(error.transformer).__name__) if error.transformer else '未知型別'
            msg = (
                f"❌ 參數無法轉換成 {transformer_name}（收到的值：{error.value!r}）。\n"
                f"請在 Discord 的選單中重新選擇正確型別的選項。"
            )
        elif isinstance(error, app_commands.MissingPermissions):
            perms = '、'.join(error.missing_permissions) if error.missing_permissions else '所需權限'
            msg = f"❌ 你沒有使用此指令所需的權限（{perms}）。"
        elif isinstance(error, app_commands.CheckFailure):
            msg = "❌ 你沒有權限使用此指令。"
        else:
            msg = "發生了未知錯誤，已回報給開發者。"

            if interaction.command is not None:
                cmd_name = interaction.command.name
            else:
                cmd_name = "未知或未同步之全域指令"

            print(f"Ignoring exception in command {cmd_name}:", file=sys.stderr)
            traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)
            await self.notify_owner_error(error, interaction)

        try:
            if not responded:
                await interaction.response.send_message(msg, ephemeral=True)
            else:
                await interaction.followup.send(msg, ephemeral=True)
        except discord.HTTPException:
            pass

    async def on_command_error(self, context: commands.Context, error: commands.CommandError):
        """處理前綴指令錯誤。

        1. 忽略以 / 或 ! 開頭的一般聊天訊息所產生的 CommandNotFound 雜訊。
        2. 忽略非擁有者誤觸 !sync 等擁有者專用指令時所拋出的 NotOwner 例外，避免 log 雜訊。
        """
        if isinstance(error, (commands.CommandNotFound, commands.NotOwner)):
            return

        print(f"Ignoring exception in command {context.command}:", file=sys.stderr)
        traceback.print_exception(type(error), error, error.__traceback__, file=sys.stderr)


bot = MyBot()
app.config['BOT'] = bot


@bot.command(name="sync")
@commands.is_owner()
async def sync_commands(ctx: commands.Context, scope: str | None = None) -> None:
    """僅限機器人擁有者使用：即時同步全域或目前伺服器的斜線／右鍵指令。

    用法：
    - `!sync`：同步全域指令
    - `!sync guild` 或 `!sync .`：同步目前伺服器指令
    """
    target = (scope or "").strip().lower()

    try:
        if target in ("guild", "."):
            if ctx.guild is None:
                await ctx.reply("⚠️ `!sync guild` 或 `!sync .` 只能在伺服器頻道中使用，請改用 `!sync` 同步全域指令。")
                return
            synced = await ctx.bot.tree.sync(guild=ctx.guild)
            if hasattr(ctx.bot, "_print_synced_commands"):
                ctx.bot._print_synced_commands(synced, f"manual-guild:{ctx.guild.id}")
            await ctx.reply(f"✅ 已同步 **{len(synced)}** 個指令到目前伺服器 `{ctx.guild.name}` (`{ctx.guild.id}`)！")
            return

        if target:
            if target.isdigit():
                guild_obj = ctx.bot.get_guild(int(target)) or discord.Object(id=int(target))
                synced = await ctx.bot.tree.sync(guild=guild_obj)
                if hasattr(ctx.bot, "_print_synced_commands"):
                    ctx.bot._print_synced_commands(synced, f"manual-guild:{target}")
                await ctx.reply(f"✅ 已同步 **{len(synced)}** 個指令到指定伺服器 (`{target}`)！")
                return
            await ctx.reply("ℹ️ 用法：`!sync`（全域同步）或 `!sync guild` / `!sync .`（同步目前伺服器）。")
            return

        synced = await ctx.bot.tree.sync()
        if hasattr(ctx.bot, "_print_synced_commands"):
            ctx.bot._print_synced_commands(synced, "manual-global")
        await ctx.reply(f"✅ 已同步 **{len(synced)}** 個全域斜線與右鍵指令！")
    except Exception as exc:
        safe_err = redact_secrets(str(exc))
        print(f"❌ [!sync] 同步指令失敗: {safe_err}", file=sys.stderr)
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
        await ctx.reply(f"❌ 同步指令失敗：{safe_err}")


@bot.event
async def on_connect():
    # 儀表板的「運行時間」是以這次連線為準：每次（重）連線都重新計時，
    # 這樣掉線過就會看得出來，而不是一直顯示從行程啟動算起的天數。
    # 若為切換手機圖示狀態所觸發的短暫主動重新識別，則保留既有運行時間。
    if getattr(bot, '_skip_next_uptime_reset_until', 0.0) > time.monotonic() and get_bot_uptime()[1]:
        bot._skip_next_uptime_reset_until = 0.0
        print('🟢 已完成狀態識別切換重新連線，保留目前運行時間。')
        return
    bot._skip_next_uptime_reset_until = 0.0
    mark_bot_connected()
    print('🟢 已與 Discord 建立連線，上線時間重新開始計算。')


@bot.event
async def on_resumed():
    # 重要：掉線後如果 session 還能續傳，discord.py 會派發 resumed 而不是 connect
    # （見 state.py 的 parse_resumed），所以這裡也要重新計時，
    # 否則儀表板會卡在「離線中」永遠不會恢復計數。
    mark_bot_connected()
    print('🟢 已恢復與 Discord 的連線（session resume），上線時間重新開始計算。')


@bot.event
async def on_disconnect():
    # 非主動關閉時 discord.py 會自動重連，重連後的 on_connect / on_resumed 會再重新計時。
    if getattr(bot, '_skip_next_uptime_reset_until', 0.0) > time.monotonic() and get_bot_uptime()[1]:
        return
    mark_bot_disconnected()
    print('🔴 與 Discord 的連線已中斷（若非主動關閉，將自動重連）。')


async def ensure_bot_role(guild: discord.Guild):
    """檢查並為機器人自動建立與指派「炙彗JI器人」專屬身分組。"""
    try:
        bot_member = guild.me
        if bot_member is None and bot.user:
            bot_member = guild.get_member(bot.user.id)
            if bot_member is None:
                try:
                    bot_member = await guild.fetch_member(bot.user.id)
                except Exception:
                    bot_member = None

        if bot_member is None:
            return

        ROLE_NAME = "炙彗JI器人"
        role = discord.utils.get(guild.roles, name=ROLE_NAME)

        # 缺少「管理身分組」權限時，無法建立或指派身分組
        if not bot_member.guild_permissions.manage_roles:
            if role is None:
                print(f"⚠️ [專屬身分組] 伺服器「{guild.name}」({guild.id}) 缺少「管理身分組」權限，無法自動建立「{ROLE_NAME}」身分組。")
            return

        # 若身分組不存在則建立
        if role is None:
            role = await guild.create_role(
                name=ROLE_NAME,
                reason="機器人加入伺服器時自動建立專屬身分組",
            )
            print(f"✅ [專屬身分組] 已在伺服器「{guild.name}」({guild.id}) 成功建立身分組「{ROLE_NAME}」")

        # 為機器人自身指派身分組（若尚未指派且符合階層限制）
        if role not in bot_member.roles:
            if bot_member.top_role > role or guild.owner_id == bot_member.id:
                await bot_member.add_roles(role, reason="機器人加入伺服器自動賦予自身專屬身分組")
                print(f"✅ [專屬身分組] 已為機器人在伺服器「{guild.name}」({guild.id}) 成功指派身分組「{ROLE_NAME}」")
            else:
                print(f"⚠️ [專屬身分組] 伺服器「{guild.name}」身分組「{ROLE_NAME}」階層過高，無法指派給自己。")
    except discord.Forbidden:
        print(f"⚠️ [專屬身分組] 伺服器「{guild.name}」({guild.id}) 權限不足，無法建立或指派「炙彗JI器人」身分組。")
    except Exception as e:
        print(f"❌ [專屬身分組] 處理伺服器「{guild.name}」({guild.id}) 專屬身分組時發生例外: {e}")
        await bot.notify_owner_error(e, extra_info=f"ensure_bot_role guild={guild.name} ({guild.id})")


@bot.event
async def on_guild_join(guild: discord.Guild):
    """當機器人加入新伺服器時觸發：自動為自己建立並指派「炙彗JI器人」身分組。"""
    print(f"🎉 機器人加入了新伺服器：{guild.name} (ID: {guild.id})，成員數：{guild.member_count}")
    await ensure_bot_role(guild)


@bot.event
async def on_ready():
    print(f'目前登入身份：{bot.user}')
    print('ℹ️ on_ready event fired')
    print('✅ 機器人已經百分之百在雲端準備就緒！')

    # 確保既有伺服器已建立並指派「炙彗JI器人」身分組
    for guild in bot.guilds:
        await ensure_bot_role(guild)

    if getattr(bot, '_global_synced', False):
        return

    # 保底：如果 setup_hook 沒有跑完，就只做一次最後同步，避免重複執行。
    if bot.owner_guild_id:
        print(f'ℹ️ [同步策略] owner_guild_id 已設定，on_ready 只會嘗試同步 owner guild ({bot.owner_guild_id})。')
        try:
            guild = bot.get_guild(bot.owner_guild_id) or discord.Object(id=bot.owner_guild_id)
            synced = await bot.tree.sync(guild=guild)
            bot._global_synced = True
            print(f'✅ on_ready 最後同步了 {len(synced)} 個 guild 指令！')
            bot._print_synced_commands(synced, 'guild')
            return
        except Exception as e:
            print(f'⚠️ owner guild on_ready 同步失敗，改為全域同步：{e}')
            traceback.print_exc()

    print('⏳ [後台提示] 正在向 Discord 官方伺服器發送全域指令同步請求...')
    print('ℹ️ [同步策略] owner_guild_id 未設定或 guild 同步失敗，on_ready 將執行全域同步。')
    synced = await bot.tree.sync()
    bot._global_synced = True
    print(f'✅ on_ready 最終同步了 {len(synced)} 個全域斜線指令！')
    bot._print_synced_commands(synced, 'global')


if __name__ == "__main__":
    start_web_server()
    print("🌐 外部 Flask 網頁伺服器已透過 web_server 模組在背景啟動...")

    if not TOKEN:
        print("❌ 環境變數 DISCORD_TOKEN 未設定或為空！請在環境變數中設定機器人 Token。")
        sys.exit(1)

    if not CWA_API_KEY:
        print("❌ 環境變數 CWA_API_KEY 未設定或為空！請在 .env 或系統環境變數中設定中央氣象署 API KEY。")
        sys.exit(1)

    print("🤖 正在啟動 Discord 機器人主程式...")
    bot.run(TOKEN)
