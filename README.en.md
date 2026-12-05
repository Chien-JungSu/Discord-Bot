# Discord Bot

**English** · [繁體中文](README.md)

[Official Website](https://patricksu.nkhost.dev) · [Terms of Service](https://patricksu.nkhost.dev/terms) · [Privacy Policy](https://patricksu.nkhost.dev/privacy) · [Docs](https://patricksu.nkhost.dev/docs) · [Control Panel](https://patricksu.nkhost.dev/panel)

## Overview

This is a Discord bot project written with `discord.py` and `aiohttp`.

Supported features:

- `/ping`: check bot latency
- `/choice`: randomly select one option from user input
- `/quotes`: show random quotes or jokes with interaction buttons
- `/steal emoji:<emoji>`: download a Discord emoji reference or mention directly from the CDN and add it to the current guild as a custom emoji; supports multiple emoji in one call and replies with a friendly message when a source exceeds the 256 KB Discord limit
- `/bot_steal emoji:<emoji>`: owner-only (`owner_guild_only`) command that works like `/steal`, but adds the emoji directly to the bot's application emojis instead of the current guild
- `/weather <city>`: query real-time weather for Taiwan cities
- `/bus`: query Taiwan bus arrivals through dropdown menus
- `/server_info`: display detailed server information
- `/welcome_active`: open the welcome settings panel (configure welcome channel, rules channel, role claim channel, and new member auto-role)
- `/welcome_inactive`: disable the server welcome message feature
- **Automatic Dedicated Role**: automatically creates and assigns the "炙彗JI器人" role to the bot upon joining a server (requires "Manage Roles" permission)
- `/reaction_roles_create`: post a reaction-role message with emoji + role pairs (multiple messages per server); members gain the role by reacting and lose it when un-reacting, and reactions that grant nothing are removed automatically. Requires **Manage Server** permission
- `/reaction_roles_edit`: select a message from a dropdown menu to edit it interactively with the new visual pair editor (native Discord role selector + click reactions directly on the message to capture, no copying IDs required), modify message text, or toggle strict mode. Requires **Manage Server** permission
- `/music_join`: join the voice channel where the user is currently connected
- `/music_leave`: leave the current voice channel
- `/music_play [query] [playlist] [shuffle]`: search and play music, personal playlists, official playlists, server public playlists, or a 6-character cross-server share code; automatically queues the track if something is already playing (accepts YouTube/SoundCloud keywords or URLs, or YouTube playlist URLs (`/playlist?list=`, `/watch?v=...&list=`, `youtu.be`) for bulk import with yt-dlp fallback; optional `shuffle` randomizes the whole playlist once when enabled, later additions are appended to the end of the queue)
- `/music_play_next <query>`: play next (jump the queue), search a track and insert it at the front of the queue
- `/music_queue`: show the current server's playback queue (now playing + upcoming tracks; triggers sticky panel bump)
- `/music_queue_clear`: clear the current playback queue (does not affect the currently playing track)
- `/music_pause`: pause the currently playing track
- `/music_resume`: resume a paused track
- `/music_skip`: skip the current track and play the next one in the queue
- `/music_loop [mode]`: switch loop mode (Off → Single → Queue, or specify mode directly)
- `/music_seek <time>`: seek to a position (seconds, `mm:ss`, `hh:mm:ss`, or relative `+10` / `-15`)
- `/music_stop`: stop playback and clear the queue (requires a group vote)
- `/music_set_channel [channel]`: restrict music commands to a single text channel; run without arguments to lift the restriction. Requires **Manage Server** permission
- `/music_node_status`: globally inspect the connection status, player counts, REST latency (ms), and CPU/memory load of all configured and connected Lavalink nodes (including offline nodes)
- `/node_kill node:<identifier>`: owner-only (`owner_guild_only` with `OWNER_ID` check), simulate a node disconnect to test automatic dual-node failover
- `/node_revive node:<identifier>`: owner-only (`owner_guild_only` with `OWNER_ID` check), reconnect a disconnected Lavalink node
- `/music_playlist [member]`: view your own or another user's personal playlist (paged view, with a button to open the web panel editor)
- `/music_playlist_create <name> [is_public]`: create a personal music playlist (up to 1 playlist per user, 500 tracks max; automatically generates a 6-character cross-server share code)
- `/music_playlist_add <query>`: search and add single tracks or YouTube playlists to your playlist (up to 500 tracks; live streams blocked; built-in URL deduplication to ignore duplicates)
- `/music_playlist_edit [name] [is_public] [move_from] [move_to] [delete_index] [regenerate_share_code]`: edit your playlist (rename, toggle visibility, reorder songs, delete songs, or regenerate share code)
- `/music_playlist_remove`: delete your personal music playlist (with confirmation prompt)
- `/music_playlist_sync`: import all tracks from the server's current voice playback queue directly into your personal playlist
- `/auto_reply_add`: add a keyword auto-reply rule (rule name, trigger keyword, bot reply text, active scope). Requires **Manage Server** permission
- `/auto_reply_edit`: edit an auto-reply rule (edit keywords / reply text in modals, leaving a field empty deletes that entry; can also pause or resume the whole rule). Requires **Manage Server** permission
- `/auto_reply_list`: list all auto-reply rules (one rule per page, with paging: rule name, status, keywords, reply text, active scope). Requires **Manage Server** permission
- `/auto_reply_remove`: delete an auto-reply rule (pick from a menu of the currently active rules, with a confirmation step). Requires **Manage Server** permission
- `/tts`: convert text to speech using Google Text-to-Speech (gTTS) and output as an MP3 audio file (supports custom filename and language code, defaults to English `en`)
- `/economy_daily`: claim daily check-in coin rewards (with consecutive streak bonuses)
- `/economy_hourly`: claim hourly check-in pocket money
- `/economy_balance [member]`: check global coin balance and leaderboard rank for yourself or another member
- `/economy_leaderboard`: view the global top 10 richest players and your own rank
- `/economy_pay <recipient> <amount>`: transfer coins to another member (with configurable transfer tax)
- `/economy_slots`: spend coins to play the Royal Slot Machine and win multiplier payouts
- `/economy_gamble`: wager coins on coinflip (heads/tails) or dice (big/small, odd/even)
- `/economy_blackjack`: play interactive Blackjack (21) against the dealer (Hit, Stand, Double Down)
- `/economy_scratch`: buy an interactive 3×3 scratch card and match 3 identical symbols to win prizes
- `/economy_admin`: owner-only (`owner_guild_only`) interactive control panel to configure check-in rewards, game multipliers, and user balances
- `/temp_message`: send a timed/self-destructing message (with text and/or an uploaded image) on behalf of the user with a `-# 由 {username} 傳送` footer and a live countdown timer, automatically deleting it after the chosen duration; also includes a right-click message context menu ("限時訊息") with an ephemeral dropdown selector
- `/shorten` (or `/reurl`): shorten URLs via Reurl.cc with optional UTM parameters and ephemeral mode, plus a right-click message context menu ("縮短訊息中的網址")
- AI Smart Assistant suite: `/ai`, `/ai_reset` (`/reset`), `/ai_provider` (`/provider`), `/ai_persona` (`/persona`), `/ai_config`, `/ai_settings`, plus natural conversations via `@bot` mentions, direct replies, and dedicated channels (automatically ignores Discord forwarded messages and replies to non-AI messages); multi-provider free failover chain (Google AI Studio → NVIDIA NIM) defaulting to `gemini-3.5-flash-lite` (and `minimaxai/minimax-m3.1-flash` when video input is attached) with individually selectable Gemini & NVIDIA models (including `gemini-4-hydrogen`, `z-ai/glm-5.3-flash`, `minimaxai/minimax-m3.1-flash`, and `mistralai/mistral-large-4-1t-a52b`) and zero AI currency restrictions; supports dynamic Function Calling (reads bot data and executes commands on demand with strict pre-execution Discord permission/hierarchy verification and confirmation button cards for high-risk actions), Discord Application Emojis, automatic inline LaTeX Unicode formatting, and pure-black rounded PNG card rendering for block math & Markdown tables with automatic multi-Container chunking
- `/幹話` (or `/ganhua`): take no parameters and randomly generate a Taiwanese banter/meme reply directly in the channel; also supports the right-click message context menu ("應用程式" → "用幹話回覆") or **replying directly to a message with `/幹話` / `/ganhua`** to roast that target message—when no local topic matches in `memes_data.json`, it calls `gemini-3.5-flash-lite` (with fast NVIDIA NIM `z-ai/glm-5.3-flash` fallback) to generate a tailored reply with AI-filled keywords, saves it back to `memes_data.json`, and outputs only the banter text (use `/reload_cogs` on `cogs.ganhua` after editing `memes_data.json` to hot-reload without restarting)
- **Server Management Suite (`/manage_*`)**: includes `/manage_kick`, `/manage_ban`, `/manage_unban`, `/manage_timeout`, `/manage_untimeout`, `/manage_warn`, `/manage_warnings`, `/manage_purge`, `/manage_slowmode`, `/manage_lock`, `/manage_unlock`, `/manage_channel_create`, `/manage_channel_edit`, `/manage_channel_delete`, `/manage_announce`, `/manage_pin`, `/manage_role`, `/manage_nick`, `/manage_voice`, `/manage_member_info`, and `/manage_msg_history`, enforcing per-command Discord permissions, channel overwrites, role hierarchy guards, and confirmation prompts for high-risk actions
- **Bot Status Message Rotation**: automatically rotates Discord presence messages on a configurable interval (default 30s) across Playing / Listening / Watching / Competing / Custom activity types, supports the mobile phone online icon (`mobile`), and dynamic placeholders (`{guilds}`, `{users}`, `{commands}`, `{latency}`, `{command_uses}`, `{songs_played}`, `{uptime}`, `{daily_checkins}`), manageable in real time with drag-and-drop/button reordering by the Bot Owner from the Web Control Panel ("Admin Settings → Status Rotation")
- **Per-Guild Bot Profile Settings (Web Control Panel)**: server administrators can customize the bot's per-server nickname, choose from 11 Unicode display font styles with live preview, configure bot name colors (solid colors, plus gradient and holographic role styles on boosted servers), and upload or link per-server avatars and banners with one-click reset controls from "Server Settings → Bot Profile"
- `!sync` (owner-only): immediately sync global slash and context-menu commands, or use `!sync guild` / `!sync .` to sync commands for the current server

### Requester control lock

The five commands `/music_pause`, `/music_resume`, `/music_skip`, `/music_stop`, and `/music_seek` are protected by a requester control lock:

- While the current track's requester stays in the bot's voice channel, only they can control that track; once the requester leaves the voice channel, anyone may control it.
- **Pause/Resume**: when used by someone else, the bot posts a public request in the original text channel with "✅ Allow / ❌ Deny" buttons. Only the requester can press them; the buttons are one-shot (disabled once decided) and unanswered requests are denied after 30 seconds.
- **Stop**: any use starts a group vote with agree/disagree buttons showing live tallies; a single disagreement vetoes the request, and only unanimous agreement stops playback. Buttons are valid for 30 seconds. If the channel only has one human, the command executes directly without a vote. Once vetoed, no new stop vote can be started for that track until the next one begins.
- **Rejection lock**: once a request for a track is denied (or times out) — including pause/resume button requests and a vetoed (or timed-out-as-denied) stop vote — no new request or vote can be started for that track until the next one starts playing; the lock clears when the track changes.

### Interactive UI Control Panel (Week 5)

When a track begins playing (`on_wavelink_track_start`), the bot automatically sends an interactive multi-button control panel to the music text channel:

- **6 Interactive Control Buttons**:
  - Buttons show custom icons only, no text: on startup the bot uploads the icons in `static/emojis/music/` as application emojis named `music_btn_<action>` (e.g. `music_btn_pause`, `music_btn_loop_one`). Existing emojis with the same name are reused, and buttons fall back to Unicode emojis if the upload fails. Regenerate the icons with `python tools/gen_music_button_icons.py`.
  - `⏯ Pause/Resume`: A single toggle button showing a blue pause icon during playback and a green play icon when paused.
  - `⏭ Skip`: Skip the current track to play the next one; automatically `disabled` when the queue is empty.
  - `⏹ Stop`: Stop playback and clear the queue (initiates a group vote).
  - `🔉 Volume −`: Decrease player volume by 10%; automatically `disabled` at 0%.
  - `🔊 Volume +`: Increase player volume by 10%; automatically `disabled` at 100%.
  - `🔀 Shuffle: Off / On`: Toggle queue shuffle mode in real time (randomizes the queue order without interrupting the current track).
- **Dynamic State Synchronization**:
  - Buttons and embed information update in-place (`edit_message`) upon skipping, pausing, resuming, volume adjustments, shuffle mode changes, or queue changes, preventing message spam.
  - When playback ends, the queue clears, or the bot leaves the voice channel, the panel transitions to an "Ended" state with all buttons disabled.
- **Persistent View & Graceful Restart Handling**:
  - Implemented as a persistent `discord.ui.View` (`bot.add_view()`, `timeout=None`, unique fixed `custom_id` for every button).
  - If an old panel button is clicked after the bot restarts (when the player no longer exists), the bot responds gracefully with an ephemeral message "目前沒有播放中的內容" and disables all buttons on the old panel without crashing or showing interaction failures.
- **Multi-Server Isolation & Voice Channel Safety**:
  - Panel tracking messages are strictly isolated per `guild_id` in memory, ensuring operations in one server never interfere with another.
  - Operator voice state is checked uniformly in `interaction_check`; users not in the bot's voice channel are denied with an ephemeral message.


### Modern UI Components V2 & Advanced Playback Resilience (Week 7)

In alignment with Discord's latest UI specifications, the music control panel has been upgraded to UI Components V2, integrating several high-reliability auto-recovery mechanisms:

- **Container Architecture & Artwork Thumbnail Accessory**:
  - The control panel is structured using `discord.ui.Container`, with a top `ui.Section` featuring an `accessory=ui.Thumbnail(artwork_url)` thumbnail in the top-right corner.
  - Artwork URLs are automatically derived via `get_track_artwork()` from YouTube URLs / video IDs (`hqdefault.jpg`), consuming zero host memory cache.
- **Anti-Spam Sticky Panel (Auto-Bump)**:
  - When members send text chat in the music channel or run `/music_queue`, a debounce timer is scheduled to safely re-send the control panel at the bottom of the channel and delete the previous panel message, preventing the control interface from being scrolled away.
  - Features strict message ID tracking to eliminate infinite bounce loops and ghost messages.
- **Lavalink 404 Session Lost Auto-Recovery**:
  - Automatically captures 404 Session Lost errors from Lavalink, dedupes reconnect attempts, automatically reconnects the WebSocket, re-dispatches voice state, and resumes playback from the exact position where it left off.
- **Live Stream Disconnect Protection**:
  - When long-running live streams (`is_stream=True`) trigger finished events due to HLS window resets, the system automatically fetches fresh stream URLs and seamlessly resumes streaming without interruption.


### User Personal Playlists & 6-Character Cross-Server Share Codes (Week 7)

Every Discord member can create a personal music playlist stored persistently in the SQLite database (`bot_database.db`):

- **Capacity & Limits**: Each user can create 1 personal playlist holding up to 500 tracks (live streams are automatically blocked from being added to playlists).
- **Official Playlists**: The bot owner can create multiple official playlists under "Admin Settings → Official Playlists" in the Web Control Panel and manage their tracks (add, reorder, delete, rename). Every user can play them directly from `/music_play` in any server; in the `playlist` picker they are listed right after the user's own playlist.
- **6-Character Cross-Server Share Code**: Upon creation, the system issues a unique 6-character alphanumeric share code (e.g., `5Y1V36`). Whether set to Public or Private, entering this code in `/music_play playlist:<CODE>` in any Discord server allows cross-server playback and automatically adds the playlist to the caller's saved list. Regenerating the code immediately invalidates previous shares.
- **Intelligent URL Deduplication**: When adding tracks, URLs are sanitized and compared (including YouTube video ID resolution). Duplicate tracks are automatically skipped with friendly count notifications.
- **Web Panel Management Suite**: Logged-in users can access "Personal Settings" on the Web Control Panel to manage their playlist with an interactive UI (in-place renaming, drag-and-drop / arrow reordering, URL search, confirm modals for deletion, code regeneration, and saved playlist management).

### Dynamic Now-Playing Embed & Progress Bar Rendering (Week 6)

During playback, the music control panel integrates real-time track metadata and periodic in-place progress bar updates:

- **Dynamic Track Metadata Embed**:
  - Displays track title (clickable Markdown URL), artist/author, volume percentage, loop mode, artwork thumbnail (set via direct URL without caching raw image bytes in memory, saving Render's 512MB RAM limit), audio source (YouTube, SoundCloud, etc.), and requester tag.
  - Dynamically changes with playback states: blurple with `🎶 正在播放` while playing, orange with `⏸️ 已暫停` when paused, and light grey with `⏹️ 播放已結束` when playback ends.
  - Upcoming track preview: peeks the server's isolated `song_queue` to preview the next track title and link (shows "無" if the queue is empty).
  - Robust fallbacks: missing or `None` attributes fall back to safe defaults (e.g. author defaults to "未知", length defaults to "🔴 直播中") without raising unhandled exceptions.
- **Pure-Function Progress Bar (`build_progress_bar` & `format_time`)**:
  - Calculation formula: `ratio = safe_pos / total_len`, indicator index `index = int(round(ratio * (width - 1)))`, rendering e.g. `▬▬▬🔘▬▬▬▬▬▬ 01:23 / 04:05`.
  - Automatically formats hours as `h:mm:ss` (e.g. `1:02:03`) and sub-hour tracks as `mm:ss`.
  - Edge cases: live streams (`is_stream=True`, length is 0, None, negative, or >= 24h) safely render `🔴 直播中` without a progress bar; out-of-bound playback positions are clamped to 0% or 100%.
- **Single Global Task Loop & API Rate-Limit Protection**:
  - Runs a single background task (`@tasks.loop(seconds=PROGRESS_UPDATE_INTERVAL)`, default 5s constant) across all playing guilds rather than spawning a separate task per guild.
  - Triple intelligent throttling:
    1. Skips edit if player is paused (`player.paused == True`).
    2. Skips edit if the rendered progress bar string is unchanged from the last successful edit.
    3. Skips edit if the voice channel has no human members (bots only).
  - Uses `channel.get_partial_message(message_id).edit()` to perform direct PATCH requests, eliminating redundant GET roundtrips.
  - Gracefully recovers from `discord.NotFound` (auto-resends panel) and backs off per-guild during HTTP 429 rate limits according to `retry_after`.


### AI Smart Assistant, Multi-Provider Routing & LaTeX Card Rendering

- **Multi-Provider Free Failover Chain (`cogs/llm_router.py`)**: Routes both text and vision queries across Google AI Studio → NVIDIA NIM. Automatically enters short cooldowns and fails over on 429 rate limits or timeouts. **All AI-specific currency / point billing and payer checks have been removed** — authorized servers can use all AI features free of charge.
- **Individually Selectable Gemini & NVIDIA Models with Video Multimodality**: Defaults Gemini to **`gemini-3.5-flash-lite`**, adds **`gemini-4-hydrogen`** (Gemini Hydrogen), and splits all supported Gemini models (`3.8 Flash`, `3.7 Flash`, `3.6 Flash`, `3.5 Flash`, `3 Flash Preview`, `3.1 Flash-Lite`, `2.5 Flash`, `Flash Latest`, `Flash-Lite Latest`) alongside NVIDIA NIM models (**`z-ai/glm-5.3-flash`** as default text/vision fallback, **`minimaxai/minimax-m3.1-flash`** as default video model, and **`mistralai/mistral-large-4-1t-a52b`** for Mistral Large 4) into standalone selectable options via `/ai` or as server defaults via `/ai_settings` / Web Control Panel.
- **Automatic LaTeX Formatting & Pure-Black Rounded Math Cards**:
  - Inline LaTeX (`$...$`, including standalone numeric constants like `$24$` while preserving real prices such as `$100`) is automatically formatted into readable Unicode subscripts/superscripts and math symbols via `cogs/latex_formatter.py`.
  - Block equations (`$$...$$`, `\[...\]`, `\begin{aligned}`, including multi-line newline-separated formulas, fractions, roots, matrices, and integrals) and Markdown tables are rendered into pure-black rounded PNG cards (`cogs/latex_renderer.py`, `cogs/table_renderer.py`) using bundled **STIX Two Math** publication fonts.
  - Long responses or replies with many images automatically split cleanly across multiple **UI Components V2 Container** messages (respecting Discord's 10-attachment-per-message and component limits without falling back to raw text), placing the `Tokens: ... | model | latency` footer on the final card.
- **Smart Trigger Guards**: Automatically ignores Discord forwarded messages and avoids accidental AI replies when responding to non-AI bot messages (such as auto-replies or temp messages).
- **Tool Calling & Pre-Execution Permission Guards (`cogs/ai_tools.py`)**: Enables the AI to query live bot status, server info, economy, music/playlists, and external services, run free multi-backend real-time web search (`web_search`, zero-key by default for web, news, and encyclopedia queries), generate images via dual free backends (`generate_image`, Cloudflare Workers AI first with automatic NVIDIA NIM failover, cooldown protection, and inline Components V2 gallery display), or execute commands on demand, using **dynamic intent- and permission-based tool pruning**, **single-step round-2 tool schema omission**, and **bounded conversation context** (trimming history turns and per-turn length on lightweight operations) to minimize token usage and latency. Strictly verifies the caller's real Discord permissions, channel visibility, role hierarchy, music requester locks, and bot ownership before execution, and enforces user-locked confirmation button cards (re-verifying permissions on click) for high-risk or irreversible actions.
- **Discord Application Emojis Support**: Fetches and caches the bot's Application Emojis, injecting a compact `:name:` shortcode list into the prompt to save tokens while automatically normalizing `:name:` shortcodes into `<:name:id>` / `<a:name:id>` on output, with automatic cache invalidation when adding emojis via `/bot_steal`.

The project also includes `cogs/web_server.py` (with `cogs/panel_bp.py` and `cogs/profile_bp.py`), which starts a Flask web server in the background backing the dashboard (`templates/index.html`), live command docs (`/docs`), Web Control Panel (`/panel`), and public user profiles (`/profile`) with Discord OAuth2 redirect-back support, paginated personal playlists, and keep-alive health APIs for cloud deployments.

## Requirements

Install dependencies first (Python 3.11+ recommended, Python 3.14 compatible):

```bash
pip install -r requirements.txt
```

`requirements.txt` contains:

- discord.py (>=2.3.2)
- python-dotenv (>=1.0.0)
- scikit-learn (>=1.3.0)
- Flask
- waitress
- certifi
- aiohttp
- wavelink (>=3.5.0,<4.0.0)
- gTTS
- aiosqlite
- openai (>=1.50.0)
- Pillow
- yt-dlp

`wavelink>=3.5.0,<4.0.0` (compatible with Lavalink v4 and providing `Node.fetch_stats()`, per-node search, `Node.close(eject=...)`, and `on_wavelink_node_closed` / `on_wavelink_node_disconnected`), `openai` (for the OpenAI-compatible multi-provider AI gateway), and `Pillow` (for LaTeX equation and Markdown table PNG card rendering) are already included in `requirements.txt`, so running `pip install -r requirements.txt` installs them together with all other dependencies. Music playback uses **dual third-party public Lavalink v4 nodes** (no self-hosting required); if only one node is set or none are configured, the bot still starts normally and degrades gracefully.

The web dashboard and control panel run on the production WSGI server `waitress` (also listed in `requirements.txt`), listening on `0.0.0.0` and the `PORT` environment variable (defaults to `20198` when unset).

## Environment Variables

Create a `.env` file in the project root, or set these variables in your environment:

```env
DISCORD_TOKEN=your Discord bot token
CWA_API_KEY=your Central Weather Administration API key
TDX_CLIENT_ID=your TDX Client ID
TDX_CLIENT_SECRET=your TDX Client Secret
GEMINI_API_KEY=your Google AI Studio API key (primary AI provider; GOOGLE_API_KEY also supported)
NVIDIA_API_KEY=your NVIDIA NIM API key (AI failover #1; NVIDIA_NIM_API_KEY also supported, optional)
REURL_API_KEY=your Reurl.cc URL shortener API key (for /shorten & /reurl, optional)
DISCORD_OWNER_ID=your Discord user ID (OWNER_ID also supported)
DISCORD_OWNER_GUILD_ID=owner management guild ID (for /economy_admin & owner controls; OWNER_GUILD_ID also supported, optional)
DISCORD_CLIENT_ID=Web Panel Discord OAuth2 Client ID (optional)
DISCORD_CLIENT_SECRET=Web Panel Discord OAuth2 Client Secret (optional)
DISCORD_REDIRECT_URI=Web Panel Discord OAuth2 Redirect URI (optional)
FLASK_SECRET_KEY=Flask session secret key (optional)
LAVALINK_NODE1_URI=first public Lavalink v4 node URL
LAVALINK_NODE1_PASSWORD=first node password
LAVALINK_NODE1_IDENTIFIER=node1
LAVALINK_NODE2_URI=second public Lavalink v4 node URL (optional; recommended for dual-node failover)
LAVALINK_NODE2_PASSWORD=second node password (optional)
LAVALINK_NODE2_IDENTIFIER=node2
# Legacy single-node fallback (optional; only used when LAVALINK_NODE1_URI is unset)
# LAVALINK_URI=legacy single Lavalink node URL
# LAVALINK_PASSWORD=legacy single Lavalink node password
EMPTY_VOICE_CHANNEL_TIMEOUT=seconds of an empty voice channel before auto-leaving (optional, default 60)
LAVALINK_CONNECT_TIMEOUT=seconds before a Lavalink node connection attempt times out (optional, default 15)
LAVALINK_SEARCH_TIMEOUT=seconds before a single track search/resolve request times out (optional, default 15)
NODE_HEALTH_CHECK_INTERVAL=interval in seconds between Lavalink node health checks (optional, default 30, minimum 30)
LAVALINK_RECONNECT_COOLDOWN=cooldown in seconds before an automatic reconnect when a configured node is missing from the pool (optional, default 60)
```

`GEMINI_API_KEY` (or `GOOGLE_API_KEY`) and `NVIDIA_API_KEY` power the `/ai` multi-provider gateway; `REURL_API_KEY` enables `/shorten` and `/reurl`; `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_REDIRECT_URI`, and `FLASK_SECRET_KEY` configure Discord OAuth2 login for the Web Control Panel and User Profiles.
`TDX_CLIENT_ID` and `TDX_CLIENT_SECRET` configure the primary Taiwan TDX source for `/bus`; when unset or unavailable, the six special municipalities automatically fail over to official municipal bus feeds, while all other counties provide a direct link button to their official bus portal. `DISCORD_OWNER_ID` is optional and is used to receive bot error/failover notifications and authorize `/node_kill` / `/node_revive`. If it is not set, error notifications will be skipped.
`OWNER_ID` can also be used as an alternative name for `DISCORD_OWNER_ID`. `LAVALINK_NODE1_*` and `LAVALINK_NODE2_*` configure dual public Lavalink v4 nodes (falling back to `LAVALINK_URI` / `LAVALINK_PASSWORD` as Node 1 when `LAVALINK_NODE1_URI` is unset). Configuring only one node logs a warning and degrades cleanly to single-node mode; omitting all node variables skips Lavalink connections without blocking bot startup.
`EMPTY_VOICE_CHANNEL_TIMEOUT` is optional: how many seconds a voice channel can have no human members (bot only) before the bot auto-leaves and clears its queue. Defaults to 60 seconds.
`LAVALINK_CONNECT_TIMEOUT` and `LAVALINK_SEARCH_TIMEOUT` are optional timeouts (both default to 15 seconds).
`NODE_HEALTH_CHECK_INTERVAL` is optional: interval in seconds between periodic Lavalink node health checks and stats refreshes (enforced >= 30 seconds for low-resource hosts, default 30 seconds); the owner is notified once when a node goes offline and the flag resets upon recovery.
`LAVALINK_RECONNECT_COOLDOWN` is optional: cooldown in seconds before the health check retries connecting a missing configured node. Defaults to 60 seconds.
When a Lavalink connection fails, the bot first probes the node's `/version` endpoint and turns the real cause that wavelink swallows (for example using `https://` against a plain-HTTP node, a wrong password, or an offline node) into an actionable Chinese message and DMs it to `DISCORD_OWNER_ID`; the message never contains the password, and only one DM is sent per outage until the connection recovers.

To enable the music features, ensure `wavelink>=3.5.0,<4.0.0` is installed and configure two third-party public Lavalink v4 nodes via `LAVALINK_NODE1_*` and `LAVALINK_NODE2_*` (never commit real node hosts or passwords into the repository).

## Run

```bash
python main.py
```

When launched, the bot starts the Flask background server from `cogs/web_server.py`, checks required environment variables, and then connects to Discord with `bot.run(TOKEN)`.

## Commands

- `/ping`: reply with current bot latency
- `/choice options:<text>`: enter options separated by spaces and the bot chooses one randomly
- `/quotes`: show buttons for random quote or joke
- `/steal emoji:<emoji string or reference>`: parse a Discord emoji string, download the asset from the CDN, and create it as a custom emoji in the current server; supports multiple emoji at once and prevents failed uploads from exposing raw HTTP error codes by returning a friendly message when the asset is too large
- `/bot_steal emoji:<emoji string or reference>`: owner-only (`owner_guild_only` and restricted to the bot owner) command with the same parsing, download, and 256 KB validation logic as `/steal`, creating the emoji in the bot's own application emoji pool while automatically avoiding name collisions with existing bot emojis
- `/weather city:<city name or English name>`: query weather, supports mappings like `臺北`, `Taichung`, `Matsu`
- `/bus`: select a city, enter a bus route, choose a stop from a deduplicated dropdown menu, and view bidirectional real-time arrivals labeled by destination (`往XXX方向`) alongside the active data source; all steps update in place on the original ephemeral message with automatic failover to official municipal bus feeds and nationwide portal link buttons without message spam
- `/server_info`: display the current server's details
- `/welcome_active`: open the interactive welcome settings panel. Configure the welcome channel (required), rules channel (optional), role claim channel (optional), and auto-assigned role for new members (optional, automatically given upon join) via dropdown menus. Requires **Manage Server** permission.
- `/welcome_inactive`: disable welcome messages for this server. Requires **Manage Server** permission.
- `/reaction_roles_create message:<text> pairs:<emoji role emoji role ...> [channel:<channel>] [strict:<true/false>]`: post a reaction-role message to the role channel configured via `/welcome_active` (or the given channel). Emoji + role pairs are space-separated, one-to-one, up to 20 pairs; the bot reacts with every emoji first, and members gain or lose the matching role as they add or remove reactions. Each server keeps up to 10 reaction-role messages at once. `strict` is on by default and auto-removes reactions that grant no role (the bot needs **Manage Messages** in that channel). Requires **Manage Server** permission.
- `/reaction_roles_edit`: edit a posted reaction-role message. Pick the message from a dropdown menu (options show a summary of its emoji/role pairs):
  - **Edit emoji pairs**: open the visual pair editor with native Discord role search (no copying role IDs needed) and "**👆 React on message to capture**" (react directly on the message to automatically capture the emoji without copying emoji IDs), modify individual pairs, or open "📝 Plain text batch editor" for advanced batch input.
  - **Edit message text**: open a modal to edit the message body (automatically converts `<@&ID>` and `<:emoji:ID>` into human-readable `@RoleName` and `:emoji_name:`; automatically converts them back to valid tags upon submission).
  - **✨ Sync text with pairs**: automatically format and update the message body based on current emoji-role pairs with a single click.
  - **🛡️ Strict mode**: toggle valid-emoji-only enforcement on/off in one click.
  Changing pairs automatically syncs reactions on the message (unused emojis are cleared along with members' reactions; newly added emojis are added by the bot; pairs still in use remain untouched). All interactions happen in place on the same message without spam; buttons expire after 120 seconds of inactivity. Requires **Manage Server** permission.
- `/music_join`: join the user's current voice channel. Requires `wavelink` and a configured Lavalink node.
- `/music_leave`: leave the current voice channel, and clear that server's playback queue.
- `/music_play [query:<keywords or URL>] [playlist:<playlist name or 6-char share code>] [shuffle:<True/False>]`: search and play music, personal playlists, official playlists, server public playlists, or a 6-character cross-server share code; auto-joins your voice channel if the bot isn't connected yet. If something is already playing (or paused), the track is appended to the FIFO queue; supports `shuffle` mode to randomize the queue order (without affecting the currently playing track).
- `/music_play_next query:<keywords or URL>`: play next / jump the queue. Same search as `/music_play`, but the track is inserted at the front of the queue and plays right after the current one.
- `/music_queue`: show what's currently playing plus the upcoming tracks in the queue (up to the first 10; triggers sticky panel bump).
- `/music_queue_clear`: clear the current server's queue. The currently playing track is not affected.
- `/music_pause`: pause the currently playing track. Protected by the requester control lock described above.
- `/music_resume`: resume a paused track. Protected by the requester control lock described above.
- `/music_skip`: skip the current track and play the next one in the queue. Protected by the requester control lock described above.
- `/music_loop [mode:<off/single/queue>]`: switch loop mode (Off → Single → Queue, or specify the mode directly).
- `/music_seek time:<90 | 1:30 | +10 | -15>`: seek to an absolute position (seconds, `mm:ss`, `hh:mm:ss`) or a relative offset (`+10` / `-15`). Protected by the requester control lock described above.
- `/music_stop`: stop playback and clear the queue (starts a group vote). Protected by the requester control lock described above.
- `/music_set_channel [channel]`: restrict music commands to a single text channel; run without arguments to lift the restriction. Requires **Manage Server** permission.
- `/music_node_status`: globally inspect all configured and registered Lavalink nodes (connection state, local/total players, REST latency in ms, CPU/memory load, and Session ID — offline nodes are also shown). When the bot is in a voice channel, it also displays which node that voice room is connected to and provides an interactive **Switch Node** button (also available on the playback control panel). Ephemeral (only visible to you).
- `/node_kill node:<identifier>`: owner-only (`owner_guild_only` with `OWNER_ID` check), disconnect the specified node to simulate failure and verify automatic failover.
- `/node_revive node:<identifier>`: owner-only (`owner_guild_only` with `OWNER_ID` check), reconnect the specified Lavalink node.
- `/music_playlist [member:<user>]`: view your own or another user's personal playlist (paged view, with a button to open the web panel editor).
- `/music_playlist_create name:<name> [is_public:<public/private>]`: create a personal music playlist (up to 1 playlist per user, 500 tracks max; automatically generates a unique 6-character cross-server share code).
- `/music_playlist_add query:<keywords or URL>`: search and add tracks to your playlist (up to 500 tracks; live streams blocked; built-in URL deduplication to ignore duplicates).
- `/music_playlist_edit [name] [is_public] [move_from] [move_to] [delete_index] [regenerate_share_code]`: edit your playlist (rename, toggle visibility, reorder songs by index, delete songs, or regenerate share code).
- `/music_playlist_remove`: delete your personal music playlist (with confirmation prompt).
- `/music_playlist_sync`: import all tracks from the server's current voice playback queue directly into your personal playlist.
- `/auto_reply_add keyword:<keyword> reply:<reply> [name:<rule name>] [channel:<channel>]`: add an auto-reply rule. When a member's message **contains** the keyword (case-insensitive, extra whitespace ignored), the bot quotes that message and auto-replies; without `channel` the rule applies to the whole server, and without `name` the keyword is used as the rule name. Up to 10 rules per server. Requires **Manage Server** permission.
- `/auto_reply_edit`: edit an auto-reply rule. After submission the bot builds a dropdown from the **rule names** of all current rules (older rules fall back to showing their trigger keyword); selecting one shows four buttons: "Edit keywords", "Edit reply text", "⏸️ Pause rule" (becomes "▶️ Resume rule" while paused), and "Cancel". Both edit modals hold 5 input boxes per page (Discord's limit), pre-filled with the current values, and **leaving a box empty deletes that entry**; saving **edits that same message in place** (it never keeps posting new messages) and always leaves an "Edit entries 6-10" button on it (and "Back to entries 1-5" after editing the second page) so you can jump between pages whenever you want. When a rule has more than one reply it automatically switches to **random reply mode** (picks one reply at random on every trigger). Requires **Manage Server** permission.
- `/auto_reply_list`: a quick way to review the current rules. **One rule per page** (paged with "◀️ Previous / Next ▶️"), showing the rule name, status, all keywords, reply text, and active scope; a single reply longer than 300 characters is truncated, and if the content still does not fit it is marked as shortened with a hint to use `/auto_reply_edit`. Tells you to add one with `/auto_reply_add` when there is no rule yet. Requires **Manage Server** permission.
- `/auto_reply_remove`: delete an auto-reply rule. After submission the bot builds a dropdown from the **currently active** trigger keywords; selecting one shows a confirmation message with "Confirm delete / Cancel" buttons that only the person who ran the command can press. Requires **Manage Server** permission.
- `/tts text:<text> [file_name:<filename>] [language:<language_code>]`: convert input text to speech using Google Text-to-Speech (gTTS) and send the generated MP3 file. Defaults to English (`en`) if language is omitted, and defaults to the first 10 characters of the text if filename is omitted.
- `/economy_daily`: claim daily check-in coin rewards (refreshes daily at **00:00 UTC+8**), including a random base reward plus a consecutive daily streak bonus (first-time check-in users also receive an initial **200** starter fund); resets the streak if a calendar day is missed, and displays a live Discord countdown to the next 00:00 (UTC+8) refresh.
- `/economy_hourly`: claim hourly pocket money (refreshes at the **top of every hour XX:00**, also granting the **200** starter fund if it is the user's very first check-in), displaying a live countdown to the next hour when already claimed.
- `/economy_balance [member:<user>]`: check the current global coin balance and leaderboard rank for yourself or a specified user (shows that the bot owner does not participate in rankings when querying `owner_id`).
- `/economy_leaderboard`: view the global top 10 richest users (automatically excluding the bot owner `owner_id`) along with your own current rank and balance.
- `/economy_pay recipient:<user> amount:<amount>`: transfer coins from your wallet to another user (cannot pay yourself or bots), automatically applying the configured transfer tax percentage and minimum transfer limit.
- `/economy_slots`: open the interactive Royal Slot Machine betting panel (no command arguments needed). Adjust your bet (Min, Half, Double, Custom amount, or **🔥 All In**; custom bet input displays min/max hints, automatically caps amounts exceeding your wallet to your full balance, and triggers an in-place confirmation prompt whenever the bet equals your entire balance or **🔥 All In** is clicked), then spin with a step-by-step message-edit animation revealing three reels (`🍒`, `🍋`, `🍇`, `🔔`, `💎`, `7️⃣`) for Jackpot, triple, or pair payouts; after each spin, the replay button automatically updates to the latest available bet (or disables if out of funds).
- `/economy_gamble`: open the interactive Coinflip & Dice betting panel (no command arguments needed). Supports quick bet adjustments, custom amounts (with min/max hints and auto-cap to wallet balance), and **🔥 All In** (with in-place confirmation buttons); pick Coinflip (Heads/Tails) or Dice (Big 4–6 / Small 1–3, Odd / Even) to watch a live message-edit roll animation and reveal the outcome.
- `/economy_blackjack`: open the interactive Blackjack (21) betting panel (no command arguments needed) with quick bet controls, custom bet input (with min/max hints and auto-cap to wallet balance), and **🔥 All In** (with in-place confirmation buttons). Once dealt, play against the dealer using "🃏 Hit", "🛑 Stand", and "💰 Double Down" buttons with automatic Ace (1/11) valuation, Natural Blackjack payouts, and a "🃏 Play Again" button (automatically synced to the latest available bet or disabled if out of funds).
- `/economy_scratch`: buy an interactive 3×3 scratch card, click cells one by one or press "✨ Scratch All", and match 3 identical symbols to win Jackpot (💎×3), 2nd Prize (🌟×3), 3rd Prize (🍀×3), or Consolation Prize (🍒×3), with a "🎫 Buy Another" button once finished.
- `/economy_admin`: owner-only (`owner_guild_only` and restricted to the bot owner) interactive parameter control panel. Use the dropdown menu and pre-filled modals to modify daily/hourly check-in rewards and streak bonus caps, minigame bet limits and multipliers, scratch card price, currency name/emoji/transfer tax, or directly grant/deduct/set any user's coin balance; all parameters are persisted in SQLite (`bot_database.db`).
- `/temp_message duration:<duration> [text:<text>] [image:<image>]`: send a timed message. Choose a duration from `1min`, `30min`, `1hr`, `6hr`, `12hr`, or `24hr` (counted from the moment the command is invoked) and provide text and/or an image; the bot sends the message on behalf of the user with a `-# 由 {username} 傳送 • <t:...:R> 自動刪除` footer showing the sender's display name and live remaining time, and automatically deletes it upon expiration (persisted in SQLite `bot_database.db` across restarts).
- **Message Context Menu ("限時訊息")**: right-click one of your own messages → "Apps" → "限時訊息" to receive an ephemeral message with a dropdown menu (`1min`, `30min`, `1hr`, `6hr`, `12hr`, `24hr`, counted from when the command was invoked); once selected, the bot deletes the original message, resends its text and image attachments with the sender & remaining time footer, and automatically deletes it when the timer expires.

- `/shorten url:<url> [utm_source] [utm_medium] [utm_campaign] [ephemeral]` (or `/reurl`): shorten URLs via Reurl.cc (automatically prepends `https://` if scheme is omitted) with optional UTM tracking parameters and daily quota display; also includes a right-click message context menu ("縮短訊息中的網址").
- `/ai prompt:<question> [image:<image>] [video:<video>] [provider:<model_or_provider>] [system_prompt:<instruction>] [use_container:<True/False>]`: ask the free multi-provider AI gateway (text, PNG/JPG/WebP/GIF images, and MP4/MOV/WebM/MKV/AVI videos; video inputs default to NVIDIA NIM `minimaxai/minimax-m3.1-flash`). Uses `gemini-3.5-flash-lite` as Gemini default and lets you choose individual Gemini & NVIDIA models including `gemini-4-hydrogen` (Gemini Hydrogen), `z-ai/glm-5.3-flash`, `minimaxai/minimax-m3.1-flash`, and `mistralai/mistral-large-4-1t-a52b`, automatic inline LaTeX formatting (including numeric constants like `$24$`), pure-black rounded PNG cards for block math (`$$...$$`, `\[...\]`, `\begin{...}`) and Markdown tables, automatic multi-Container splitting without AI currency billing, and `@bot` / direct-reply / dedicated-channel conversations (automatically filters forwarded messages and replies to non-AI messages; reply format follows the server default, while `/ai` can temporarily override Container vs. plain text via `use_container`).
- `/ai_reset` (or `/reset`): clear the AI conversation memory for the current channel.
- `/ai_provider` (or `/provider`): inspect online, default-model, and cooldown status across configured AI providers.
- `/ai_persona [instruction:<persona>] [clear:<True/False>]` (or `/persona`): view or customize the channel-specific AI persona.
- `/ai_config`: inspect the server's current AI configuration (model, channel restriction, reply format, temperature, max tokens, and enabled status).
- `/ai_settings [model] [instruction] [channel] [clear_channel] [temperature] [max_tokens] [enabled] [use_container]`: update server AI defaults including Container vs. plain-text reply format via slash command or the Web Control Panel (requires **Manage Server** permission).
- `/幹話` (or `/ganhua`): take no parameters and randomly generate a Taiwanese banter/meme reply directly in the channel; also supports the right-click message context menu ("用幹話回覆") and **replying to a message with `/幹話` / `/ganhua`**, automatically generating a reply and keywords via `gemini-3.5-flash-lite` / `z-ai/glm-5.3-flash` into `memes_data.json` when no local match exists while outputting only the banter text.
- **Server Management Suite (`/manage_*`, enforces Discord permissions, channel overwrites, role hierarchy, and confirmation buttons on high-risk actions)**:
  - `/manage_kick member:<member> [reason]`: kick a member. Requires **Kick Members**.
  - `/manage_ban user:<user> [reason] [delete_message_days:0~7]`: ban a member or user ID and optionally purge recent messages. Requires **Ban Members**.
  - `/manage_unban user:<id_or_name> [reason]`: unban a user (with ban-list autocomplete). Requires **Ban Members**.
  - `/manage_timeout member:<member> duration:<duration> [reason]`: timeout a member (5s–28d, e.g., `10m`, `1h`, `1d`). Requires **Moderate Members**.
  - `/manage_untimeout member:<member> [reason]`: remove a member's timeout. Requires **Moderate Members**.
  - `/manage_warn member:<member> reason:<reason>`: issue a persistent warning stored in SQLite. Requires **Moderate Members**.
  - `/manage_warnings member:<member> [action] [warning_id]`: view, delete a single warning, or clear all warnings. Requires **Moderate Members**.
  - `/manage_purge amount:<1~100> [member] [contains] [bots_only] [ignore_pinned]`: bulk-delete channel messages with filters (>25 requires confirmation). Requires **Manage Messages**.
  - `/manage_slowmode seconds:<0~21600> [channel] [reason]`: set or disable slowmode. Requires **Manage Channels**.
  - `/manage_lock [channel] [reason]` / `/manage_unlock [channel] [reason]`: lock or unlock a channel or thread. Requires **Manage Channels**.
  - `/manage_channel_create name:<name> [channel_type] [category] [topic] [nsfw]`: create text, voice, category, announcement, forum, or stage channels. Requires **Manage Channels**.
  - `/manage_channel_edit [channel] [name] [topic] [clear_topic] [nsfw] [category] [clear_category]`: edit channel name, topic, NSFW flag, or category. Requires **Manage Channels**.
  - `/manage_channel_delete channel:<channel> [reason]`: permanently delete a channel. Requires **Manage Channels**.
  - `/manage_announce [channel] [title] [content] [color] [mention_role] [edit_message_id]`: post or edit an embed announcement; opens a modal when title and content are omitted. Requires **Manage Messages**.
  - `/manage_pin action:<pin/unpin> message_id:<id_or_url> [channel]`: pin or unpin a message. Requires **Manage Messages**.
  - `/manage_role action:<add/remove> member:<member> role:<role> [reason]`: assign or remove a role. Requires **Manage Roles**.
  - `/manage_nick member:<member> [nickname] [reason]`: update or reset a member's nickname. Requires **Manage Nicknames**.
  - `/manage_voice action:<action> member:<member> [target_channel] [reason]`: disconnect, move, mute, or deafen a voice member. Requires corresponding voice permissions.
  - `/manage_member_info member:<member>`: ephemerally inspect a member's roles, permissions, status, and warnings. Requires **Moderate Members**.
  - `/manage_msg_history [action] [channel] [admin_only]`: configure, inspect, or disable the message edit/delete log channel (auto-creates a private channel when omitted); logs embeds with before/after edit diffs or deleted content along with author and operator, defaulting to administrator-only visibility unless manually modified in channel settings. Requires **Administrator**.
  - **Web Control Panel (Manage Tab)**: administrators with **Manage Server** permission can configure, auto-create, or disable the message log channel and filter, search, add, delete, or clear member warning records directly from the Web Panel.

## Reaction Roles Feature

`/reaction_roles_create` posts a reaction-role message: after sending it, the bot reacts with every configured emoji first, so members can gain the matching role by reacting and lose it when the reaction is removed. Each server can keep multiple reaction-role messages at once (up to 10; the command asks you to remove old ones when full). Settings are stored in the SQLite database (`bot_database.db`) and persist across restarts (if upgrading from an older version, existing `reaction_roles.json` files are migrated automatically).

`/reaction_roles_edit` modifies a posted reaction-role message: pick the message from a dropdown menu, then press "Edit message text" to modify the content, press "🛡️ Strict mode" to toggle it in one click, or press "**Edit emoji pairs**" to enter the all-new visual pair editor. The visual pair editor significantly streamlines management:

- **No copying role IDs**: search and pick roles directly from Discord's native role selector.
- **No copying emoji IDs**: click "**👆 React on message to capture**", head over to the original message and react with the emoji you want — the bot automatically captures and removes the temporary reaction; or use "➕ Input emoji" to type or paste emojis.
- **Flexible individual management**: select any pair from the menu to swap its role, change its emoji, or delete it individually.
- **Staged preview & save**: preview all changes in a staged list and click "**💾 Save & apply**" to sync everything in one batch, preventing frequent Discord API calls and rate limits.
- **Plain text compatibility**: the "📝 Plain text batch editor" modal is still available for pasting multiple pairs at once.

Results are updated in place on the same message (no spam when editing repeatedly), and buttons expire after 120 seconds of inactivity (just run the command again). Changing pairs also syncs the reactions on the message: emojis no longer used are cleared together with the members' reactions on them (requires **Manage Messages**), emojis still in use are kept as-is so members do not have to react again; settings and reactions are rolled back if saving fails.

**Only valid emojis (strict mode)**: `strict` is on by default. When a member reacts with an emoji that maps to no role, the bot removes that reaction so only role-granting emojis stay. Removing someone else's reaction requires **Manage Messages** in that channel; the command refuses to send and lists the missing permission if the bot lacks it. Missing permissions, a deleted message, or other failures are only logged in the console and never break the other features. Pass `strict: false` to keep free-form reactions (e.g. to use the message as a comment board). Reaction-role messages stored before this feature (no `strict` key in the settings file) are treated as strict.

**Reaction rate limit**: per (member, emoji) pair, a grant/revoke takes effect at most once every 5 seconds; repeated clicks/un-reacts on the same emoji during the cooldown are silently ignored (other emojis and other members are unaffected), preventing role spam through rapid toggling. Invalid-emoji cleanup shares the same cooldown, so spamming one invalid emoji only triggers a single removal. Cooldown state is stored in the SQLite database (`bot_database.db`) and survives restarts.

How the `pairs` parameter is parsed:

- **Space-separated auto-splitting**: the string is split on whitespace into tokens, then consumed two at a time (emoji → role → emoji → role ...), e.g. `🎉 @Mods 🎮 @Gamer`.
- Both Unicode emoji and custom emoji codes (`<:name:id>`, `<a:name:id>`, with a real 13-20 digit ID) are accepted; plain text (e.g. English words) is never mistaken for an emoji, and CJK role names are safe to use.
- Roles can be given three ways: an @mention (`<@&id>`), a numeric ID, or a role name (case-insensitive). Since names cannot contain spaces, **use a mention or ID for names with spaces**.
- Each emoji may map to only one role; a single message supports up to 20 pairs (Discord's reaction limit).
- On a parse failure the parser stops at the first unresolvable token and replies with a Chinese error message (pair number and reason: unrecognized emoji, duplicate emoji, missing role, role not found, or over the limit); successfully parsed pairs up to that point are still kept for the remaining validation. No message is sent if any error exists.

## Auto Reply Feature

`/auto_reply_add` creates a "keyword auto-reply" rule, which is built from four elements:

- **Rule name**: optional; it is how `/auto_reply_edit` and `/auto_reply_remove` identify rules in their dropdown menus (up to 40 characters, defaults to the keyword when omitted).
- **Trigger keywords**: a member's message fires the rule when it **contains** the keyword (case-insensitive, compared after collapsing repeated whitespace), up to 60 characters each. One rule can hold several keywords (up to 10), and **hitting any one of them triggers the rule**; more can be added later with `/auto_reply_edit`.
- **Bot reply text**: when triggered, the bot quotes the triggering message and replies with this text (it never @-mentions anyone), up to 1500 characters.
- **Active scope**: a single text channel, or the whole server (when `channel` is omitted).

Each server keeps at most **10 rules** at a time (the command asks you to remove old ones when full); a single message only ever triggers the first matching rule; the same member cannot retrigger the same rule within 3 seconds (anti-spam). Settings are stored in the SQLite database (`bot_database.db`) and persist across restarts (if upgrading from an older version, existing `auto_reply.json` files are migrated automatically into keyword and reply lists).

**Random reply mode**: a rule can hold several replies (up to 10); once a rule has more than one reply, every trigger picks one of them **at random**.

`/auto_reply_edit` edits an existing rule: after the command is submitted, the bot collects the **rule names** of all current rules into a dropdown (older rules fall back to showing their trigger keyword). Once a rule is selected, the bot shows its details plus four buttons — "Edit keywords", "Edit reply text", "⏸️ Pause rule", and "Cancel":

- **Edit keywords** / **Edit reply text**: open a modal where each input box maps to one entry of the list and is pre-filled with the current value; **leaving a box empty deletes that entry**, typing into a blank box adds a new one, and the whole list is saved in one go (keeping the whitespace collapsing, the 60 / 1500 character limits, and the 10-entry cap; duplicate keywords are skipped automatically).
- **Paging**: Discord allows at most 5 input boxes per modal, so entries 1–5 land on the first page and 6–10 on the second. The confirmation message always carries an "Edit entries 6-10" button regardless of how many entries exist (so a list of exactly 5 entries can still grow), and the second page offers a "Back to entries 1-5" button. **Pages you never edited stay completely untouched** — editing entries 6–10 keeps entries 1–5 exactly as they were, in the same order.
- **Everything empty asks first**: if **every** keyword or reply box is left empty, the bot does not silently store an empty list — it shows a "Do you want to delete this rule entirely?" confirmation (with "🗑️ Confirm delete / Cancel" buttons; cancelling leaves the rule completely untouched).
- **⏸️ Pause rule**: pausing deletes nothing (keywords, reply text, and active scope are all kept) and only stops the rule from replying for now; the button turns into "▶️ Resume rule" and the rule details in the main message update their status too.
- **One message for the whole flow**: picking a rule, editing keywords and reply text, and pausing all happen on the single `/auto_reply_edit` message; every save rewrites that message in place and swaps in the buttons for continuing, so editing never floods the channel. Only if the original message can no longer be edited (e.g. an ephemeral message older than 15 minutes) does the bot send a separate one.
- When replies are deleted down to a single one, the rule automatically returns to fixed-reply mode (no more random picking).

Edit interactions can only be pressed by the person who ran the command, and the buttons can be used consecutively (e.g. change the keywords first, then the reply); every press resets the countdown, so they only expire after **120 seconds without any interaction**. If saving fails, the change is rolled back and reported to the developer.

`/auto_reply_list` is a quick way to review the current setup: **one rule per page**, paged with "◀️ Previous / Next ▶️", where each page shows that rule's name, status, all keywords, reply text, and active scope in full. Because every rule gets its own page instead of sharing one message, a single reply can be displayed up to 300 characters; if it really exceeds the embed character limit, the text is truncated and marked as shortened.

Paused rules are not detected by `on_message`, but the other rules are unaffected, and a message still triggers at most the first matching **enabled** rule.

After `/auto_reply_remove` is submitted, the bot collects all **active** rules into a dropdown for an admin to pick from; selecting one first sends a confirmation message (showing that rule's name, keywords, reply text, and active scope) with "🗑️ Confirm delete / Cancel" buttons, and the rule is only really deleted on confirm. Only the person who ran the command can press these buttons.

## Welcome Message Feature

When enabled, the bot sends an embed to the configured welcome channel whenever a new member joins. The embed includes:

- The new member's avatar and @mention
- Join timestamp and current member count
- A link to the rules channel (if configured)
- A link to the role pickup channel (if configured)

Welcome settings are saved to the SQLite database (`bot_database.db`) and persist across restarts (if upgrading from an older version, existing `welcome_settings.json` files are migrated automatically).

> **Important**: Before using the welcome feature, go to the [Discord Developer Portal](https://discord.com/developers/applications) → **Bot** → **Privileged Gateway Intents** and enable **Server Members Intent**, otherwise the `on_member_join` event will not fire.

The bot also enables the `Message Content Intent` and voice-state intents for the current commands and the `/music_join`, `/music_leave`, and `/music_play` voice features. Enable the corresponding intents in the Discord Developer Portal as needed.

## Notes

- `/weather` calls the Taiwan Central Weather Administration API with TLS certificate verification always enabled (via the shared SSL context in `cogs/tls.py`, compatible with legacy government CA chains); if certificate verification fails, it reports a connection error instead of retrying with verification disabled.
- `/bus` queries the Taiwan TDX API first (5s request timeout) and includes **heterogeneous bus failover**: if TDX credentials are unset, TDX hits hard errors (2-minute circuit breaker cooldown), or TDX returns empty results, the six special municipalities automatically fall back to official municipal bus feeds, with 24-hour stale-while-error route/stop cache protection; for other counties or when municipal feeds are unavailable, it renders a direct link button to the official transit portal. Bus query messages are ephemeral, so only the user who started the query can see them.
- `/bus` handles unknown route numbers with a clear not-found message. Successful failovers and graceful portal redirects do not spam owner DMs; unexpected internal exceptions still trigger an owner DM when `DISCORD_OWNER_ID` is configured.
- `/music_join`, `/music_leave`, `/music_play`, `/music_play_next`, `/music_queue`, `/music_queue_clear`, and `/music_node_status` use `wavelink>=3.5.0,<4.0.0` and require `LAVALINK_NODE1_*` / `LAVALINK_NODE2_*` (or legacy `LAVALINK_URI` / `LAVALINK_PASSWORD`). The music Cog loads without stopping the bot when Wavelink or Lavalink nodes are unavailable.
- **Dual-Node Lavalink Failover (Week 8)**:
  - Due to free-tier hosting memory constraints (e.g. Render) and the complexity of maintaining YouTube `poToken`/OAuth2 on self-hosted instances, the bot connects to **two third-party public Lavalink v4 nodes** instead of self-hosting; if only one node is configured, it logs a warning and degrades cleanly to single-node mode.
  - New players select the optimal `CONNECTED` node via the pure function `pick_best_node()` in `utils/nodes.py`: nodes with undetected latency (`latency_ms is None`) are automatically deprioritized behind nodes with measured latency, then ranked primarily by fewest players and secondarily by lowest CPU/memory load and latency (gracefully falling back when stats are unavailable).
  - When the bot is in a voice channel, `/music_join`, `/music_node_status`, and the music control panel all display the active node for that voice room and provide a **Switch Node** button to move playback to another healthy node after pre-validating track loading.
  - Listening to both `on_wavelink_node_disconnected` and `on_wavelink_node_closed` with per-guild `asyncio.Lock` deduplication: when an active node disconnects, the bot snapshots the track and playback position, rebuilds the player on an alternate `CONNECTED` node in the same voice channel, reloads the track, and seeks back to the original position; if both nodes are down, it notifies the text channel and schedules background exponential-backoff reconnection (capped at 60 seconds).
- On startup, the Music Cog concurrently connects configured nodes in the background within `LAVALINK_CONNECT_TIMEOUT` seconds (default 15) without blocking other bot features. A health-check loop runs every `NODE_HEALTH_CHECK_INTERVAL` seconds (default 30, minimum 30), refreshing node stats and DMing the owner once when a node goes offline (resetting upon recovery).
- When a Lavalink connection fails (timeout, TLS handshake failure, wrong password, or wavelink's `Pool.connect` silently failing to register the node), the bot probes the node's `/version` endpoint for a diagnosis, discards the failed node (its backoff-retry websocket and aiohttp session), and DMs `DISCORD_OWNER_ID` an actionable Chinese error message without leaking passwords (once per outage until recovery). Missing configured nodes automatically reconnect after `LAVALINK_RECONNECT_COOLDOWN` (default 60 seconds).
- The playback queue is a per-server FIFO queue, implemented as `player.song_queue` (a `collections.deque`) in `cogs/music.py`. When a track ends (finishes, is skipped, or errors out), wavelink fires `on_wavelink_track_end`; the listener pops the next track off the front of the queue and plays it automatically, and sends a one-time notice once the queue is empty. `player.autoplay` is set to `disabled` so this listener fully owns the "advance to next track" logic instead of racing with wavelink's built-in autoplay.
- If a voice channel is left with only the bot (no human members) for more than `EMPTY_VOICE_CHANNEL_TIMEOUT` seconds (default 60), the bot automatically leaves and clears its queue, posting a notice to the text channel where it was last used. This listens to discord.py's `on_voice_state_update` event, checking the bot's channel every time someone joins, leaves, or switches channels; the countdown only starts once no humans remain, and is cancelled immediately if someone comes back, to avoid false positives from brief disconnects/reconnects.
- **Known Limitations (Public Nodes & Sources)**: Third-party public Lavalink nodes are inherently unstable (they may restart, rate-limit, or reject connections at any time), and many public nodes cannot search or stream YouTube due to bot/login checks. `/music_play` therefore tries YouTube first and automatically falls back to SoundCloud (or accepts explicit prefixes like `scsearch:`); background load failures (login prompts, region locks, or dead stream links) are reported cleanly to the text channel via `on_wavelink_track_exception`.
- `/steal` parses Discord emoji references such as `<:pepe_smile:123456789>` and `<a:cat:456789>`, builds the correct CDN path from the extracted `emoji_id`, and creates custom emoji in the current guild via `guild.create_custom_emoji()`. When a source exceeds Discord's 256 KB limit or cannot be fetched, it returns clear user-facing text instead of leaking the raw API error payload.
- `/bot_steal` is an `owner_guild_only` and `owner_only` command that shares the same reference parsing, CDN download, and 256 KB validation pipeline as `/steal`, but registers the emoji in the bot's application emoji pool via `bot.create_application_emoji()` while automatically deduplicating against existing application emoji names.
- `/tts` module converts text into MP3 audio via `gTTS` (Google Text-to-Speech), ported directly from `tts.py` (defaults to English `en` if language is omitted, and uses the first 10 characters of the text if filename is omitted); generation runs in an asynchronous thread to avoid blocking the event loop.
- The bot syncs global slash commands in `setup_hook`. If that fails, it retries in `on_ready` as a fallback.
- `cogs/web_server.py` runs a background Flask web service serving a modern Apple Liquid Glass dashboard (`templates/index.html`), a command documentation page (`templates/docs.html`) with modular CSS in `static/css/`, and the `/api/bot-stats` and `/api/uptime` endpoints.

## Tips

- To add a command, create or update a Cog under `cogs/`, then add its module path to `INITIAL_EXTENSIONS` in `main.py`.
- For cloud deployment, ensure the `PORT` environment variable or default port `20198` is accessible. The dashboard runs on the `waitress` production WSGI server (included in `requirements.txt`).
