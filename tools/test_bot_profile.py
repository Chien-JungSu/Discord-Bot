import os as _os

# 測試環境明確開啟模擬登入端點（正式環境預設關閉）
_os.environ.setdefault('ENABLE_DEV_LOGIN', '1')

import asyncio
import base64
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest

import cogs.database as db
import cogs.panel_bp as panel_bp_mod
import cogs.web_server as ws_mod
from utils.bot_profile import (
    BOT_NAME_EFFECTS,
    BOT_NAME_FONTS,
    DISCORD_EFFECT_ID_TO_MODE,
    DISCORD_FONT_ID_TO_KEY,
    HOLOGRAPHIC_COLORS,
    KEY_TO_DISCORD_FONT_ID,
    MAX_IMAGE_BYTES,
    MODE_TO_DISCORD_EFFECT_ID,
    apply_name_font,
    color_mode_to_discord_effect_id,
    decode_base64_image,
    detect_image_mime,
    discord_effect_id_to_mode,
    discord_font_id_to_key,
    fetch_safe_image_bytes,
    font_key_to_discord_id,
    hex_to_int,
    int_to_hex,
    normalize_color_mode,
    normalize_font_id,
    validate_hex_color,
    validate_public_image_url,
)

# 最小化合法圖檔位元組（用於離線測試 Magic Bytes 與上傳解碼）
SAMPLE_PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 24
SAMPLE_JPEG = b'\xff\xd8\xff\xe0' + b'\x00\x10JFIF' + b'\x00' * 16
SAMPLE_GIF = b'GIF89a' + b'\x01\x00\x01\x00' + b'\x00' * 16
SAMPLE_WEBP = b'RIFF\x18\x00\x00\x00WEBP' + b'\x00' * 16


# ==============================================================================
# 1. utils/bot_profile.py 單元測試
# ==============================================================================


def test_discord_nitro_fonts_mapping_and_normalization():
    assert len(BOT_NAME_FONTS) == 12
    expected_ids = set(range(1, 13))
    assert {int(f['discord_id']) for f in BOT_NAME_FONTS} == expected_ids
    assert set(DISCORD_FONT_ID_TO_KEY.keys()) == expected_ids
    assert len(KEY_TO_DISCORD_FONT_ID) == 12

    assert normalize_font_id('PIXELIFY') == 'pixelify'
    assert normalize_font_id(3) == 'cherry_bomb'
    assert normalize_font_id('8') == 'pixelify'
    assert normalize_font_id(11) == 'default'
    # 舊版 Unicode 字體鍵名與未知值皆無痛退回 default
    assert normalize_font_id('sans_bold') == 'default'
    assert normalize_font_id('unknown_font') == 'default'

    assert discord_font_id_to_key(None) == 'default'
    assert discord_font_id_to_key(0) == 'default'
    assert discord_font_id_to_key(11) == 'default'
    assert discord_font_id_to_key(12) == 'zilla_slab'
    assert font_key_to_discord_id('default') is None
    assert font_key_to_discord_id('cherry_bomb') == 3
    assert font_key_to_discord_id('zilla_slab') == 12

    # 相容保留函式不再轉換為 Unicode 字元，且所有中文字型退回一致使用無襯線堆疊
    src = '炙彗 JiRobot 09 🎵'
    for font_meta in BOT_NAME_FONTS:
        assert apply_name_font(src, font_meta['id']) == src
        css_family = font_meta['css_family']
        assert css_family.endswith("'Microsoft JhengHei', sans-serif")
        assert ', cursive' not in css_family
        assert ', serif' not in css_family
        assert ', monospace' not in css_family

    # 原生 Nitro 6 種名稱色彩特效映射與正規化
    assert len(BOT_NAME_EFFECTS) == 6
    assert {int(e['discord_id']) for e in BOT_NAME_EFFECTS} == set(range(1, 7))
    assert set(DISCORD_EFFECT_ID_TO_MODE.keys()) == set(range(1, 7))
    assert len(MODE_TO_DISCORD_EFFECT_ID) == 6
    assert normalize_color_mode('NEON') == 'neon'
    assert normalize_color_mode(5) == 'pop'
    assert normalize_color_mode('6') == 'glow'
    assert normalize_color_mode('holographic') == 'default'
    assert normalize_color_mode('unknown') == 'default'
    assert color_mode_to_discord_effect_id('default') is None
    assert color_mode_to_discord_effect_id('toon') == 4
    assert discord_effect_id_to_mode(3) == 'neon'
    assert discord_effect_id_to_mode(None) == 'default'


def test_hex_color_validation_and_conversions():
    assert validate_hex_color('') is None
    assert validate_hex_color('#F0a') == '#ff00aa'
    assert validate_hex_color('38BDF8') == '#38bdf8'

    with pytest.raises(ValueError):
        validate_hex_color('#12345')
    with pytest.raises(ValueError):
        validate_hex_color('#zzzzzz')

    assert hex_to_int('#000000', preserve_black=True) == 1
    assert hex_to_int('#000000', preserve_black=False) == 0
    assert hex_to_int('#38bdf8') == 0x38BDF8
    assert int_to_hex(0x38BDF8) == '#38bdf8'
    assert int_to_hex(0) == ''
    assert int_to_hex(None) == ''


def test_image_magic_bytes_and_base64_decoding():
    assert detect_image_mime(SAMPLE_PNG) == 'image/png'
    assert detect_image_mime(SAMPLE_JPEG) == 'image/jpeg'
    assert detect_image_mime(SAMPLE_GIF) == 'image/gif'
    assert detect_image_mime(SAMPLE_WEBP) == 'image/webp'
    assert detect_image_mime(b'<svg></svg>') is None
    assert detect_image_mime(b'short') is None

    png_uri = 'data:image/png;base64,' + base64.b64encode(SAMPLE_PNG).decode('ascii')
    assert decode_base64_image(png_uri) == SAMPLE_PNG

    # 拒絕 SVG / HTML 與超過大小上限的圖片
    svg_uri = 'data:image/svg+xml;base64,' + base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>').decode('ascii')
    with pytest.raises(ValueError):
        decode_base64_image(svg_uri)

    bad_payload_uri = 'data:image/png;base64,' + base64.b64encode(b'<html>not an image</html>').decode('ascii')
    with pytest.raises(ValueError):
        decode_base64_image(bad_payload_uri)

    oversized_uri = 'data:image/png;base64,' + base64.b64encode(SAMPLE_PNG + b'A' * 64).decode('ascii')
    with pytest.raises(ValueError):
        decode_base64_image(oversized_uri, max_bytes=32)


def test_ssrf_url_validation_and_safe_fetch():
    for bad_url in [
        'file:///etc/passwd',
        'javascript:alert(1)',
        'http://localhost/avatar.png',
        'http://127.0.0.1/avatar.png',
        'http://169.254.169.254/latest/meta-data/',
        'http://10.0.0.5/internal.png',
        'https://user:pass@example.com/a.png',
    ]:
        with pytest.raises(ValueError):
            validate_public_image_url(bad_url)

    public_addr_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {'Content-Length': str(len(SAMPLE_PNG))}
    mock_resp.iter_content.return_value = [SAMPLE_PNG]
    mock_resp.close = MagicMock()

    with patch('utils.bot_profile.socket.getaddrinfo', return_value=public_addr_info), \
         patch('utils.bot_profile.requests.get', return_value=mock_resp):
        fetched = fetch_safe_image_bytes('https://example.com/bot.png')
        assert fetched == SAMPLE_PNG

    # 測試重新導向至內網 IP 時必須被阻斷
    redirect_resp = MagicMock()
    redirect_resp.status_code = 302
    redirect_resp.headers = {'Location': 'http://127.0.0.1/secret.png'}
    redirect_resp.close = MagicMock()
    with patch('utils.bot_profile.socket.getaddrinfo', return_value=public_addr_info), \
         patch('utils.bot_profile.requests.get', return_value=redirect_resp):
        with pytest.raises(ValueError):
            fetch_safe_image_bytes('https://example.com/redirect.png')


def test_profile_image_proxy_blocks_ssrf_and_svg():
    """圖片代理必須阻斷內網位址、拒絕 SVG 等非點陣格式，且不外洩例外內容。"""
    client = ws_mod.app.test_client()

    # 1. 十進位 IP 與內網網域：DNS 解析為私有位址時一律拒絕，且不得發出任何請求
    private_addr_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.5', 80))]
    with patch('utils.bot_profile.socket.getaddrinfo', return_value=private_addr_info),          patch('utils.bot_profile.requests.get') as mock_get:
        for bad in ['http://2130706433/a.png', 'http://internal.example.com/a.png']:
            res = client.get('/api/profile/image-proxy', query_string={'url': bad})
            assert res.status_code == 502
            assert 'Traceback' not in res.get_data(as_text=True)
        mock_get.assert_not_called()

    public_addr_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]

    # 2. SVG（可內嵌腳本）必須拒絕
    svg_resp = MagicMock()
    svg_resp.status_code = 200
    svg_resp.headers = {'Content-Type': 'image/svg+xml'}
    svg_resp.iter_content.return_value = [b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>']
    svg_resp.close = MagicMock()
    with patch('utils.bot_profile.socket.getaddrinfo', return_value=public_addr_info),          patch('utils.bot_profile.requests.get', return_value=svg_resp):
        res = client.get('/api/profile/image-proxy', query_string={'url': 'https://example.com/x.svg'})
        assert res.status_code == 502
        assert 'svg' not in (res.headers.get('Content-Type') or '')

    # 3. 合法 PNG 正常代理，並附帶 nosniff 與沙箱 CSP 標頭
    png_resp = MagicMock()
    png_resp.status_code = 200
    png_resp.headers = {'Content-Length': str(len(SAMPLE_PNG))}
    png_resp.iter_content.return_value = [SAMPLE_PNG]
    png_resp.close = MagicMock()
    with patch('utils.bot_profile.socket.getaddrinfo', return_value=public_addr_info),          patch('utils.bot_profile.requests.get', return_value=png_resp):
        res = client.get('/api/profile/image-proxy', query_string={'url': 'https://example.com/ok.png'})
        assert res.status_code == 200
        assert res.headers['Content-Type'] == 'image/png'
        assert res.headers['X-Content-Type-Options'] == 'nosniff'
        assert 'sandbox' in res.headers['Content-Security-Policy']
        assert res.data == SAMPLE_PNG


# ==============================================================================
# 2. cogs/database.py 伺服器機器人檔案 CRUD 測試
# ==============================================================================


def test_guild_bot_profile_database_crud():
    tmpdir = tempfile.mkdtemp(prefix='test_bot_profile_db_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_bot_profile.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        gid = '222222222222222222'
        assert db.get_guild_bot_profile(gid) is None

        saved = db.save_guild_bot_profile(
            gid,
            {
                'raw_nickname': 'JiBot',
                'name_font': 'sans_bold',
                'color_mode': 'solid',
                'primary_color': '#38bdf8',
                'secondary_color': '',
                'color_role_id': 9001,
                'color_role_managed_by_panel': True,
            },
            updated_by=123456,
        )
        assert saved['raw_nickname'] == 'JiBot'
        assert saved['name_font'] == 'sans_bold'
        assert saved['color_role_id'] == 9001
        assert saved['color_role_managed_by_panel'] is True

        # Upsert 更新
        updated = db.save_guild_bot_profile(
            gid,
            {
                'raw_nickname': 'JiBotPro',
                'name_font': 'monospace',
                'color_mode': 'gradient',
                'primary_color': '#38bdf8',
                'secondary_color': '#a855f7',
                'color_role_id': 9001,
                'color_role_managed_by_panel': False,
            },
            updated_by=654321,
        )
        assert updated['raw_nickname'] == 'JiBotPro'
        assert updated['color_mode'] == 'gradient'
        assert updated['secondary_color'] == '#a855f7'
        assert updated['color_role_managed_by_panel'] is False

        loaded = db.get_guild_bot_profile(gid)
        assert loaded is not None
        assert loaded['name_font'] == 'monospace'
        assert loaded['updated_by'] == 654321

        assert db.delete_guild_bot_profile(gid) is True
        assert db.delete_guild_bot_profile(gid) is False
        assert db.get_guild_bot_profile(gid) is None
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


# ==============================================================================
# 3. Flask API 權限、序列化、Discord 同步與防禦測試
# ==============================================================================


class _FakeRole:
    def __init__(
        self,
        role_id,
        name,
        position,
        color_val=0,
        secondary_val=None,
        tertiary_val=None,
        bot_id=None,
        is_default=False,
        managed=False,
    ):
        self.id = role_id
        self.name = name
        self.position = position
        self.managed = managed
        self.color = discord.Color(color_val)
        self.colour = self.color
        self.secondary_color = discord.Color(secondary_val) if secondary_val else None
        self.secondary_colour = self.secondary_color
        self.tertiary_color = discord.Color(tertiary_val) if tertiary_val else None
        self.tertiary_colour = self.tertiary_color
        self.tags = SimpleNamespace(bot_id=bot_id) if bot_id is not None else None
        self._is_default = is_default
        self.edit_calls = []
        self.delete_calls = []

    def is_default(self):
        return self._is_default

    async def edit(self, **kwargs):
        self.edit_calls.append(kwargs)
        if 'color' in kwargs:
            c = kwargs['color']
            self.color = c if isinstance(c, discord.Color) else discord.Color(int(c))
            self.colour = self.color
        if 'secondary_color' in kwargs:
            sc = kwargs['secondary_color']
            self.secondary_color = None if sc is None else (sc if isinstance(sc, discord.Color) else discord.Color(int(sc)))
            self.secondary_colour = self.secondary_color
        if 'tertiary_color' in kwargs:
            tc = kwargs['tertiary_color']
            self.tertiary_color = None if tc is None else (tc if isinstance(tc, discord.Color) else discord.Color(int(tc)))
            self.tertiary_colour = self.tertiary_color
        return self

    async def delete(self, **kwargs):
        self.delete_calls.append(kwargs)


def _run_coro_sync(coro, timeout=15):
    try:
        coro.send(None)
    except StopIteration as exc:
        return exc.value
    raise RuntimeError('Unexpected pending await in synchronous test coroutine')


def test_bot_profile_api_permissions_sync_and_hierarchy():
    tmpdir = tempfile.mkdtemp(prefix='test_bot_profile_api_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_bot = ws_mod.app.config.get('BOT')
    orig_rcts = panel_bp_mod.run_coroutine_threadsafe

    try:
        panel_bp_mod.run_coroutine_threadsafe = _run_coro_sync
        db.DB_FILE = os.path.join(tmpdir, 'test_bot_profile_api.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        guild_id = '222222222222222222'
        other_guild_id = '1477930950288478262'
        bot_uid = 111111111111111111

        everyone_role = _FakeRole(int(guild_id), '@everyone', 0, is_default=True)
        managed_bot_role = _FakeRole(5001, 'JiRobot', 3, bot_id=bot_uid, managed=True)
        top_admin_role = _FakeRole(5002, 'BotAdmin', 10)
        created_roles = []

        class _FakeBotMember:
            def __init__(self):
                self.id = bot_uid
                self.bot = True
                self.nick = None
                self.roles = [everyone_role, managed_bot_role, top_admin_role]
                self.top_role = top_admin_role
                self.guild_permissions = SimpleNamespace(
                    administrator=True,
                    change_nickname=True,
                    manage_roles=True,
                )
                self.guild_avatar = None
                self.guild_banner = None
                self.display_avatar = SimpleNamespace(url='https://cdn.discordapp.com/avatars/111/global.png')
                self.display_banner = None
                self.edit_calls = []

            async def edit(self, **kwargs):
                self.edit_calls.append(kwargs)
                if 'nick' in kwargs:
                    self.nick = kwargs['nick']
                if 'avatar' in kwargs:
                    self.guild_avatar = (
                        None if kwargs['avatar'] is None
                        else SimpleNamespace(url='https://cdn.discordapp.com/guilds/222/users/111/avatars/g.png')
                    )
                if 'banner' in kwargs:
                    self.guild_banner = (
                        None if kwargs['banner'] is None
                        else SimpleNamespace(url='https://cdn.discordapp.com/guilds/222/users/111/banners/b.png')
                    )
                return self

            async def add_roles(self, *roles, **kwargs):
                for r in roles:
                    if r not in self.roles:
                        self.roles.append(r)

            async def remove_roles(self, *roles, **kwargs):
                for r in roles:
                    if r in self.roles:
                        self.roles.remove(r)

        fake_me = _FakeBotMember()

        class _FakeGuild:
            def __init__(self):
                self.id = int(guild_id)
                self.name = 'BotProfile測試伺服器'
                self.default_role = everyone_role
                self.text_channels = []
                self.roles = [everyone_role, managed_bot_role, top_admin_role]
                self.emojis = []
                self.members = [fake_me]
                self.me = fake_me
                self.features = ('ENHANCED_ROLE_COLORS',)

            def get_member(self, uid):
                return fake_me if int(uid) == bot_uid else None

            def get_role(self, rid):
                return next((r for r in self.roles if int(r.id) == int(rid)), None)

            async def create_role(self, name, **kwargs):
                new_role = _FakeRole(6000 + len(created_roles), name, 2)
                created_roles.append(new_role)
                self.roles.append(new_role)
                return new_role

        fake_guild = _FakeGuild()

        class _FakeHttp:
            def __init__(self):
                self.edit_calls = []
                self.request_calls = []
                self.current_font_id = None
                self.current_effect_id = None
                self.current_colors = []
                self.fail_first_400_on_empty_colors = False
                self.ignore_all_styles = False
                self.omit_styles_in_get_member = False

            def _build_style_payload(self):
                if (
                    self.current_font_id is None
                    and self.current_effect_id is None
                    and not self.current_colors
                ):
                    return None
                return {
                    'font_id': self.current_font_id,
                    'effect_id': self.current_effect_id if self.current_effect_id is not None else 1,
                    'colors': list(self.current_colors),
                }

            async def edit_my_member(self, gid, *, reason=None, **fields):
                if (
                    self.fail_first_400_on_empty_colors
                    and fields.get('display_name_colors') == []
                    and fields.get('display_name_font_id') is not None
                ):
                    self.fail_first_400_on_empty_colors = False
                    resp = SimpleNamespace(status=400, reason='Bad Request')
                    raise discord.HTTPException(resp, 'Colors cannot be empty')
                self.edit_calls.append({'guild_id': gid, 'reason': reason, **fields})
                if self.ignore_all_styles:
                    self.current_font_id = None
                    self.current_effect_id = None
                    self.current_colors = []
                    return {'user': {'id': str(bot_uid)}, 'nick': fake_me.nick, 'display_name_styles': None}
                if 'display_name_styles' in fields:
                    st = fields['display_name_styles']
                    if isinstance(st, dict):
                        self.current_font_id = st.get('font_id')
                        self.current_effect_id = st.get('effect_id')
                        self.current_colors = list(st.get('colors') or [])
                    else:
                        self.current_font_id = None
                        self.current_effect_id = None
                        self.current_colors = []
                else:
                    if 'display_name_font_id' in fields:
                        self.current_font_id = fields['display_name_font_id']
                    if 'display_name_effect_id' in fields:
                        self.current_effect_id = fields['display_name_effect_id']
                    if 'display_name_colors' in fields:
                        self.current_colors = list(fields['display_name_colors'] or [])
                return {
                    'user': {'id': str(bot_uid)},
                    'nick': fake_me.nick,
                    'display_name_styles': self._build_style_payload(),
                }

            async def request(self, route, *, json=None, reason=None):
                self.request_calls.append({'route': str(getattr(route, 'path', '')), 'json': json, 'reason': reason})
                if self.ignore_all_styles:
                    return {'user': {'id': str(bot_uid)}, 'display_name_styles': None}
                return {'user': {'id': str(bot_uid)}, 'display_name_styles': self._build_style_payload()}

            async def get_member(self, gid, uid):
                data = {
                    'user': {'id': str(uid)},
                    'nick': fake_me.nick,
                }
                if not self.omit_styles_in_get_member:
                    data['display_name_styles'] = self._build_style_payload()
                return data

        fake_http = _FakeHttp()
        fake_bot = SimpleNamespace(
            loop=SimpleNamespace(is_running=lambda: True),
            guilds=[fake_guild],
            get_guild=lambda gid: fake_guild if int(gid) == int(guild_id) else None,
            http=fake_http,
            user=SimpleNamespace(
                id=bot_uid,
                name='JiRobot',
                global_name='炙彗JI器人',
                display_avatar=SimpleNamespace(url='https://cdn.discordapp.com/avatars/111/global.png'),
                avatar=SimpleNamespace(url='https://cdn.discordapp.com/avatars/111/global.png'),
                banner=None,
            ),
            tree=SimpleNamespace(get_commands=lambda: []),
        )
        ws_mod.app.config['BOT'] = fake_bot

        client = ws_mod.app.test_client()

        # 1. 未登入 -> 403
        assert client.post(f'/api/panel/guild/{guild_id}/bot-profile', json={'action': 'save'}).status_code == 403

        # 2. Bot Owner 若無該伺服器管理權限 -> 403
        owner_client = ws_mod.app.test_client()
        assert owner_client.get('/api/auth/dev-login?role=owner').status_code == 302
        assert owner_client.post(f'/api/panel/guild/{guild_id}/bot-profile', json={'action': 'save'}).status_code == 403

        # 3. 該伺服器管理員登入，不可操作未授權之其他伺服器
        assert client.get('/api/auth/dev-login?role=admin').status_code == 302
        assert client.post(f'/api/panel/guild/{other_guild_id}/bot-profile', json={'action': 'save'}).status_code == 403

        # 4. GET /api/panel/guild/<id>/data 應完整回傳 bot_profile 欄位（包含 12 字體與 6 特效）
        res_data = client.get(f'/api/panel/guild/{guild_id}/data')
        assert res_data.status_code == 200
        bp = res_data.get_json()['bot_profile']
        assert bp['bot_in_guild'] is True
        assert bp['enhanced_role_colors'] is True
        assert len(bp['fonts']) == 12
        assert len(bp['effects']) == 6
        assert bp['color_mode'] == 'default'

        # 5. 儲存暱稱 + Discord 原生 Nitro 字體 + 單色特效 + Base64 頭像與橫幅（不應建立/修改身分組）
        png_uri = 'data:image/png;base64,' + base64.b64encode(SAMPLE_PNG).decode('ascii')
        webp_uri = 'data:image/webp;base64,' + base64.b64encode(SAMPLE_WEBP).decode('ascii')
        res_save = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': 'JiBot',
                'name_font': 'pixelify',
                'color_mode': 'solid',
                'primary_color': '#38bdf8',
                'avatar_action': 'set',
                'avatar_data': png_uri,
                'banner_action': 'set',
                'banner_data': webp_uri,
            },
        )
        assert res_save.status_code == 200
        body = res_save.get_json()
        assert body['status'] == 'ok'
        assert body['bot_profile']['raw_nickname'] == 'JiBot'
        assert body['bot_profile']['name_font'] == 'pixelify'
        assert body['bot_profile']['styled_nickname'] == 'JiBot'
        assert fake_me.nick == 'JiBot'
        assert fake_http.edit_calls[-1]['display_name_font_id'] == 8
        assert fake_http.edit_calls[-1]['display_name_effect_id'] == 1
        assert fake_http.edit_calls[-1]['display_name_colors'] == [0x38BDF8]
        assert body['bot_profile']['color_mode'] == 'solid'
        assert body['bot_profile']['primary_color'] == '#38bdf8'
        assert body['bot_profile']['has_custom_avatar'] is True
        assert body['bot_profile']['has_custom_banner'] is True
        assert fake_me.edit_calls[-1]['avatar'] == SAMPLE_PNG
        assert fake_me.edit_calls[-1]['banner'] == SAMPLE_WEBP
        # 原整合身分組受 Discord 管理無法改色，應自動建立並指派「炙彗JI器人 顏色」身分組
        assert managed_bot_role.color.value == 0
        assert len(created_roles) == 1
        auto_color_role = created_roles[0]
        assert auto_color_role.name == '炙彗JI器人 顏色'
        assert auto_color_role.color.value == 0x38BDF8
        assert auto_color_role in fake_me.roles
        saved_color_row = db.get_guild_bot_profile(guild_id)
        assert saved_color_row['color_role_id'] == auto_color_role.id
        assert saved_color_row['color_role_managed_by_panel'] is True

        # 6. 僅更新暱稱與雙色漸層（avatar_action='keep', banner_action='keep'）時，不應傳入 avatar=None / banner=None
        res_keep = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': 'JiBotV2',
                'name_font': 'zilla_slab',
                'color_mode': 'gradient',
                'primary_color': '#38bdf8',
                'secondary_color': '#a855f7',
                'avatar_action': 'keep',
                'banner_action': 'keep',
            },
        )
        assert res_keep.status_code == 200
        last_edit = fake_me.edit_calls[-1]
        assert 'avatar' not in last_edit
        assert 'banner' not in last_edit
        assert last_edit['nick'] == 'JiBotV2'
        assert fake_http.edit_calls[-1]['display_name_font_id'] == 12
        assert fake_http.edit_calls[-1]['display_name_effect_id'] == 2
        assert fake_http.edit_calls[-1]['display_name_colors'] == [0x38BDF8, 0xA855F7]
        # 同步主顏色時應沿用既有「顏色」身分組，不重複建立
        assert len(created_roles) == 1
        assert created_roles[0].color.value == 0x38BDF8

        # 7. 原生 Nitro 名稱特效無須伺服器加成（features=() 仍可儲存 neon/toon/pop/glow/gradient）
        fake_guild.features = ()
        for mode_name, expected_eid in [('neon', 3), ('toon', 4), ('pop', 5), ('glow', 6)]:
            res_fx = client.post(
                f'/api/panel/guild/{guild_id}/bot-profile',
                json={
                    'action': 'save',
                    'raw_nickname': 'JiBotV2',
                    'name_font': 'zilla_slab',
                    'color_mode': mode_name,
                    'primary_color': '#f472b6',
                },
            )
            assert res_fx.status_code == 200
            fx_bp = res_fx.get_json()['bot_profile']
            assert fx_bp['color_mode'] == mode_name
            assert fx_bp['primary_color'] == '#f472b6'
            assert fake_http.edit_calls[-1]['display_name_effect_id'] == expected_eid
            assert fake_http.edit_calls[-1]['display_name_colors'] == [0xF472B6]

        # 8. 預設字體 + 特效應傳送 Discord 預設 font_id=11
        res_default_font_fx = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': 'JiBotV2',
                'name_font': 'default',
                'color_mode': 'neon',
                'primary_color': '#22c55e',
            },
        )
        assert res_default_font_fx.status_code == 200
        assert fake_http.edit_calls[-1]['display_name_font_id'] == 11
        assert fake_http.edit_calls[-1]['display_name_effect_id'] == 3
        assert fake_http.edit_calls[-1]['display_name_colors'] == [0x22C55E]
        fake_guild.features = ('ENHANCED_ROLE_COLORS',)

        # 9. 資料庫已記錄的面板「顏色」身分組應直接改色沿用，而非刪除後重建
        legacy_color_role = _FakeRole(6500, 'JiRobot 顏色', 2)
        fake_guild.roles.append(legacy_color_role)
        fake_me.roles.append(legacy_color_role)
        db.save_guild_bot_profile(
            guild_id,
            {
                'raw_nickname': 'JiBotV2',
                'name_font': 'default',
                'color_mode': 'solid',
                'primary_color': '#38bdf8',
                'secondary_color': '',
                'color_role_id': str(legacy_color_role.id),
                'color_role_managed_by_panel': True,
            },
        )
        res_cleanup = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': 'AutoRoleBot',
                'name_font': 'default',
                'color_mode': 'solid',
                'primary_color': '#34d399',
            },
        )
        assert res_cleanup.status_code == 200
        assert 'warning' not in res_cleanup.get_json()
        assert len(legacy_color_role.delete_calls) == 0
        assert legacy_color_role.color.value == 0x34D399
        assert len(created_roles) == 1
        saved_row = db.get_guild_bot_profile(guild_id)
        assert saved_row['color_role_id'] == legacy_color_role.id
        assert saved_row['color_role_managed_by_panel'] is True

        # 9b. 切回預設無色時，應自動移除面板建立的「顏色」身分組
        res_clear_color = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': 'AutoRoleBot',
                'name_font': 'default',
                'color_mode': 'default',
            },
        )
        assert res_clear_color.status_code == 200
        assert len(legacy_color_role.delete_calls) == 1
        cleared_row = db.get_guild_bot_profile(guild_id)
        assert cleared_row['color_role_id'] is None
        assert cleared_row['color_role_managed_by_panel'] is False

        # 10. 驗證攔截：超過 32 字元、無效字體、無效色碼與 SSRF 網址一律 400
        assert client.post(f'/api/panel/guild/{guild_id}/bot-profile', json={'raw_nickname': 'A' * 33}).status_code == 400
        assert client.post(f'/api/panel/guild/{guild_id}/bot-profile', json={'name_font': 'comic_sans'}).status_code == 400
        assert client.post(f'/api/panel/guild/{guild_id}/bot-profile', json={'color_mode': 'neon', 'primary_color': 'badhex'}).status_code == 400
        assert client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={'avatar_action': 'set', 'avatar_url': 'http://127.0.0.1/a.png'},
        ).status_code == 400

        # 11. 重設全部檔案：應重設 nick/avatar/banner/display_name_styles 並清除資料庫
        res_reset = client.post(f'/api/panel/guild/{guild_id}/bot-profile', json={'action': 'reset'})
        assert res_reset.status_code == 200
        assert fake_me.nick is None
        assert fake_me.guild_avatar is None
        assert fake_me.guild_banner is None
        assert fake_http.edit_calls[-1]['display_name_font_id'] is None
        assert fake_http.current_font_id is None
        assert fake_http.current_effect_id is None
        assert fake_http.current_colors == []
        assert db.get_guild_bot_profile(guild_id) is None

        # 12b. REST fetch_user 與 get_member 補充預設頭像／橫幅／accent_color 及 Nitro 特效色彩
        orig_fetch_user = getattr(fake_bot, 'fetch_user', None)
        panel_bp_mod._bot_global_profile_cache['fetched_at'] = 0.0
        panel_bp_mod._bot_global_profile_cache['data'] = {}
        panel_bp_mod._invalidate_bot_profile_cache(guild_id)
        fake_http.current_font_id = 6  # museo_moderno
        fake_http.current_effect_id = 3  # neon
        fake_http.current_colors = [0xFF00AA]

        async def _fake_fetch_user(_uid):
            return SimpleNamespace(
                id=int(fake_bot.user.id),
                avatar=SimpleNamespace(url='https://cdn.example/global-av.png'),
                banner=SimpleNamespace(url='https://cdn.example/global-bn.png'),
                accent_color=SimpleNamespace(value=0x38BDF8),
            )

        fake_bot.fetch_user = _fake_fetch_user
        try:
            res_hydrated = client.get(f'/api/panel/guild/{guild_id}/data')
            assert res_hydrated.status_code == 200
            bp_hyd = res_hydrated.get_json()['bot_profile']
            assert bp_hyd['default_avatar_url'] == 'https://cdn.example/global-av.png'
            assert bp_hyd['effective_avatar_url'] == 'https://cdn.example/global-av.png'
            assert bp_hyd['default_banner_url'] == 'https://cdn.example/global-bn.png'
            assert bp_hyd['effective_banner_url'] == 'https://cdn.example/global-bn.png'
            assert bp_hyd['default_banner_color'] == '#38bdf8'
            assert bp_hyd['name_font'] == 'museo_moderno'
            assert bp_hyd['color_mode'] == 'neon'
            assert bp_hyd['primary_color'] == '#ff00aa'
        finally:
            if orig_fetch_user is None:
                try:
                    delattr(fake_bot, 'fetch_user')
                except AttributeError:
                    pass
            else:
                fake_bot.fetch_user = orig_fetch_user
            panel_bp_mod._bot_global_profile_cache['fetched_at'] = 0.0
            panel_bp_mod._bot_global_profile_cache['data'] = {}
            panel_bp_mod._invalidate_bot_profile_cache(guild_id)

        res_empty_font = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': '',
                'name_font': 'cherry_bomb',
                'color_mode': 'default',
            },
        )
        assert res_empty_font.status_code == 200
        bp_empty_font = res_empty_font.get_json()['bot_profile']
        assert bp_empty_font['raw_nickname'] == ''
        assert bp_empty_font['name_font'] == 'cherry_bomb'
        assert fake_me.nick is None
        assert fake_http.edit_calls[-1]['display_name_font_id'] == 3

        fake_http.fail_first_400_on_empty_colors = True
        res_retry = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': '',
                'name_font': 'pixelify',
                'color_mode': 'default',
            },
        )
        assert res_retry.status_code == 200
        bp_retry = res_retry.get_json()['bot_profile']
        assert bp_retry['name_font'] == 'pixelify'
        assert fake_http.edit_calls[-1]['display_name_styles']['font_id'] == 8

        # 若 GET /members 未回傳 display_name_styles 欄位，應保留 DB 已存的 name_font，不可誤判為 default
        fake_http.omit_styles_in_get_member = True
        panel_bp_mod._invalidate_bot_profile_cache(guild_id)
        res_omit = client.get(f'/api/panel/guild/{guild_id}/data')
        assert res_omit.status_code == 200
        assert res_omit.get_json()['bot_profile']['name_font'] == 'pixelify'
        fake_http.omit_styles_in_get_member = False

        # 若 Discord 忽略所有樣式欄位（全部回傳 display_name_styles=None），應誠實回傳 warning 並將 DB 樣式退回 default
        fake_http.ignore_all_styles = True
        res_ignored = client.post(
            f'/api/panel/guild/{guild_id}/bot-profile',
            json={
                'action': 'save',
                'raw_nickname': '',
                'name_font': 'zilla_slab',
                'color_mode': 'neon',
                'primary_color': '#38bdf8',
            },
        )
        fake_http.ignore_all_styles = False
        assert res_ignored.status_code == 200
        ignored_body = res_ignored.get_json()
        assert ignored_body['bot_profile']['name_font'] == 'default'
        assert ignored_body['bot_profile']['color_mode'] == 'default'
        assert 'Discord API 未套用原生 Nitro 名稱樣式' in ignored_body.get('warning', '')
        assert len(fake_http.request_calls) >= 1

        # 13. 相容極簡 SimpleNamespace FakeGuild（不含 .me / .features）不可報錯
        minimal_guild = SimpleNamespace(
            id=int(guild_id),
            name='Minimal',
            text_channels=[],
            roles=[everyone_role],
            emojis=[],
            members=[],
        )
        fake_bot.get_guild = lambda gid: minimal_guild if int(gid) == int(guild_id) else None
        res_min = client.get(f'/api/panel/guild/{guild_id}/data')
        assert res_min.status_code == 200
        assert res_min.get_json()['bot_profile']['bot_in_guild'] is False
    finally:
        panel_bp_mod.run_coroutine_threadsafe = orig_rcts
        ws_mod.app.config['BOT'] = orig_bot
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


# ==============================================================================
# 4. HTML / CSS / panel.js FakeDOM 前端整合測試
# ==============================================================================


def test_bot_profile_html_css_and_fakedom():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'templates', 'panel.html'), 'r', encoding='utf-8') as f:
        panel_html = f.read()
    with open(os.path.join(root, 'static', 'css', 'panel.css'), 'r', encoding='utf-8') as f:
        panel_css = f.read()

    # 靜態檢查 HTML 結構、autocomplete="off"、移除畫叉冗餘元素與無障礙語義
    assert 'data-tab="tab-bot-profile"' in panel_html
    assert 'id="tab-bot-profile"' in panel_html
    assert 'id="bot-profile-visual-card" class="rr-card bp-hero-card"' in panel_html
    assert 'id="bot-profile-chat-name"' in panel_html
    assert 'id="bot-profile-member-name"' in panel_html
    assert 'id="bot-profile-font-grid"' in panel_html
    assert 'id="form-bot-profile"' in panel_html
    assert '<fieldset class="rr-card bp-card bot-profile-fieldset">' in panel_html
    assert '<legend class="visually-hidden">名稱與字體</legend>' in panel_html
    assert 'id="btn-reset-bot-profile" class="btn btn-clear-setting danger"' in panel_html
    assert 'id="bot-profile-banner-preview-box"' in panel_html
    assert 'id="bot-profile-avatar-dropzone"' in panel_html
    assert 'id="btn-reset-bot-avatar"' in panel_html
    assert 'id="btn-reset-bot-banner"' in panel_html
    assert 'id="bp-gradient-stop-tabs"' in panel_html
    assert 'id="bp-color-sv-pad"' in panel_html
    assert 'id="bp-color-hue-bar"' in panel_html
    assert 'id="btn-bot-color-eyedropper"' in panel_html
    assert 'id="bot-mode-preview-solid" class="bp-mode-name-preview is-solid">Solid<' in panel_html
    assert 'id="bot-mode-preview-gradient" class="bp-mode-name-preview is-gradient">Gradient<' in panel_html
    assert 'id="bot-mode-preview-neon" class="bp-mode-name-preview is-neon">Neon<' in panel_html
    assert 'id="bot-mode-preview-toon" class="bp-mode-name-preview is-toon">Toon<' in panel_html
    assert 'id="bot-mode-preview-pop" class="bp-mode-name-preview is-pop">Pop<' in panel_html
    assert 'id="bot-mode-preview-glow" class="bp-mode-name-preview is-glow">Glow<' in panel_html
    assert 'bp-mode-swatch' not in panel_html
    assert 'bp-mode-pill-top' not in panel_html

    for removed_id in [
        'btn-header-save-bot-profile',
        'bot-profile-pill-font',
        'bot-profile-pill-color',
        'bot-profile-pill-media',
        'btn-clear-bot-nick',
        'bot-profile-primary-active-tag',
        'bot-profile-secondary-active-tag',
        'input-bot-profile-avatar-url',
        'input-bot-profile-banner-url',
        'bot-color-mode-default',
        'bot-color-mode-holographic',
        'bot-mode-preview-holo',
        'bot-color-gradient-boost-tag',
        'bot-color-holo-boost-tag',
    ]:
        assert f'id="{removed_id}"' not in panel_html, f'不應再保留已刪除元素 {removed_id}'

    for input_id in [
        'input-bot-profile-nick',
        'input-bot-profile-primary-hex',
        'input-bot-profile-secondary-hex',
    ]:
        m = re.search(rf'<input\b[^>]*id="{input_id}"[^>]*>', panel_html, flags=re.DOTALL)
        assert m is not None, f'找不到 {input_id}'
        assert 'autocomplete="off"' in m.group(0), f'{input_id} 缺少 autocomplete="off"'

    assert 'clip-path: inset(50%)' in panel_css
    assert 'forced-color-adjust: none' in panel_css
    assert 'Pixelify+Sans' in panel_html
    assert 'Cherry+Bomb+One' in panel_html
    assert 'grid-template-columns: repeat(3, minmax(0, 1fr));' in panel_css
    assert 'overflow: visible;' in panel_css
    assert 'text-overflow: clip;' in panel_css
    for fx_cls in ['.is-neon', '.is-toon', '.is-pop', '.is-glow']:
        assert fx_cls in panel_css
    assert 'paint-order: stroke fill' in panel_css
    for fx_id in [
        '#bot-mode-preview-solid',
        '#bot-mode-preview-gradient',
        '#bot-mode-preview-neon',
        '#bot-mode-preview-toon',
        '#bot-mode-preview-pop',
        '#bot-mode-preview-glow',
    ]:
        assert fx_id in panel_css
    assert '.bot-profile-boost-tag' not in panel_css
    assert '.is-holographic' not in panel_css

    # Node.js VM FakeDOM 測試：深層錨點、Gg 字體預覽、空白暱稱字體同步、互動式色譜與圖片點擊上傳
    node_bin = shutil.which('node')
    assert node_bin is not None
    panel_js_path = os.path.join(root, 'static', 'js', 'panel.js')

    harness_script = r"""
const fs = require('fs');
const assert = require('assert');
const vm = require('vm');

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...names) { names.forEach((n) => this.set.add(n)); }
  remove(...names) { names.forEach((n) => this.set.delete(n)); }
  toggle(n, force) {
    if (typeof force === 'boolean') {
      if (force) this.set.add(n); else this.set.delete(n);
      return force;
    }
    if (this.set.has(n)) { this.set.delete(n); return false; }
    this.set.add(n); return true;
  }
  contains(n) { return this.set.has(n); }
}

class FakeElement {
  constructor(tag, id = '') {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.classList = new FakeClassList();
    this.style = {
      display: '',
      color: '',
      background: '',
      fontFamily: '',
      vars: {},
      setProperty(k, v) { this.vars[k] = String(v); },
    };
    this.attrs = {};
    this.listeners = {};
    this.children = [];
    this.options = [];
    this.value = '';
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.textContent = '';
    this.innerHTML = '';
    this.src = '';
    this.type = '';
    this.title = '';
    this.clickCount = 0;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(evt) {
    (this.listeners[evt.type] || []).forEach((fn) => fn(evt));
  }
  click() {
    this.clickCount += 1;
    this.dispatchEvent({ type: 'click', bubbles: true, stopPropagation: () => {}, target: this });
  }
  requestSubmit() {
    this.dispatchEvent({ type: 'submit', preventDefault: () => {} });
  }
  appendChild(c) {
    if (c && c.tagName === '#FRAGMENT') {
      c.children.forEach((cc) => this.appendChild(cc));
      return c;
    }
    this.children.push(c);
    if (this.tagName === 'SELECT' && c && c.tagName === 'OPTION') {
      this.options.push(c);
    }
    return c;
  }
  querySelector(sel) {
    if (sel === 'span') return this.children.find((c) => c.tagName === 'SPAN') || null;
    return null;
  }
  querySelectorAll() { return []; }
  closest() { return null; }
  focus() {}
  remove() {}
}

async function run() {
  const byId = new Map();
  const reg = (tag, id) => { const el = new FakeElement(tag, id); if (id) byId.set(id, el); return el; };

  reg('div', 'toast-container');
  reg('section', 'view-panel-home');
  reg('section', 'view-server-selection');
  const viewServerSettings = reg('div', 'view-server-settings');
  viewServerSettings.style.display = 'none';
  reg('div', 'bot-invite-banner');
  reg('span', 'active-server-display');
  reg('span', 'active-server-id-display');
  const btnBack = reg('button', 'btn-back-to-servers');
  btnBack.appendChild(reg('span', ''));

  const unsavedBar = reg('div', 'unsaved-changes-bar');
  const btnUnsavedSave = reg('button', 'btn-unsaved-save');
  const btnUnsavedReset = reg('button', 'btn-unsaved-reset');

  const chip = reg('div', '');
  chip.classList.add('server-chip');
  chip.setAttribute('data-guild-id', '222222222222222222');
  chip.setAttribute('data-guild-name', '示範伺服器');
  chip.setAttribute('data-bot-in', 'true');

  const navWelcome = reg('button', ''); navWelcome.classList.add('nav-tab'); navWelcome.setAttribute('data-tab', 'tab-welcome');
  const navBotProfile = reg('button', ''); navBotProfile.classList.add('nav-tab'); navBotProfile.setAttribute('data-tab', 'tab-bot-profile');

  const tabWelcome = reg('div', 'tab-welcome'); tabWelcome.classList.add('tab-pane');
  const tabBotProfile = reg('div', 'tab-bot-profile'); tabBotProfile.classList.add('tab-pane');

  reg('form', 'form-bot-profile');
  const inputNick = reg('input', 'input-bot-profile-nick');
  const selectFont = reg('select', 'select-bot-profile-font');
  const fontGrid = reg('div', 'bot-profile-font-grid');
  const previewText = reg('span', 'bot-profile-name-preview-text');
  const chatName = reg('span', 'bot-profile-chat-name');
  const memberName = reg('span', 'bot-profile-member-name');
  const nickMeta = reg('span', 'bot-profile-nick-meta');
  reg('span', 'bot-profile-hero-handle');
  const headerColorDot = reg('span', 'bot-profile-color-header-dot');
  const headerColorText = reg('span', 'bot-profile-color-header-text');
  const solidModePreview = reg('span', 'bot-mode-preview-solid'); solidModePreview.textContent = 'Solid';
  const gradModePreview = reg('span', 'bot-mode-preview-gradient'); gradModePreview.textContent = 'Gradient';
  const neonModePreview = reg('span', 'bot-mode-preview-neon'); neonModePreview.textContent = 'Neon';
  const toonModePreview = reg('span', 'bot-mode-preview-toon'); toonModePreview.textContent = 'Toon';
  const popModePreview = reg('span', 'bot-mode-preview-pop'); popModePreview.textContent = 'Pop';
  const glowModePreview = reg('span', 'bot-mode-preview-glow'); glowModePreview.textContent = 'Glow';

  const rSolid = reg('input', 'bot-color-mode-solid'); rSolid.type = 'radio'; rSolid.value = 'solid';
  const rGrad = reg('input', 'bot-color-mode-gradient'); rGrad.type = 'radio'; rGrad.value = 'gradient';
  const rNeon = reg('input', 'bot-color-mode-neon'); rNeon.type = 'radio'; rNeon.value = 'neon';
  const rToon = reg('input', 'bot-color-mode-toon'); rToon.type = 'radio'; rToon.value = 'toon';
  const rPop = reg('input', 'bot-color-mode-pop'); rPop.type = 'radio'; rPop.value = 'pop';
  const rGlow = reg('input', 'bot-color-mode-glow'); rGlow.type = 'radio'; rGlow.value = 'glow';
  reg('div', 'bot-profile-color-inputs');
  reg('div', 'bot-profile-secondary-color-group');
  const primaryHex = reg('input', 'input-bot-profile-primary-hex');
  const secondaryHex = reg('input', 'input-bot-profile-secondary-hex');
  reg('div', 'bp-gradient-stop-tabs');
  reg('button', 'bp-stop-btn-primary');
  reg('span', 'bp-stop-dot-primary');
  const stopBtnSecondary = reg('button', 'bp-stop-btn-secondary');
  reg('span', 'bp-stop-dot-secondary');
  const svPad = reg('div', 'bp-color-sv-pad');
  svPad.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 });
  reg('span', 'bp-color-sv-cursor');
  const hueBar = reg('div', 'bp-color-hue-bar');
  hueBar.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 16 });
  const btnEyedropper = reg('button', 'btn-bot-color-eyedropper');
  reg('span', 'bp-color-hue-thumb');
  const statusBadges = reg('div', 'bot-profile-status-badges');

  const avatarDropzone = reg('div', 'bot-profile-avatar-dropzone');
  const bannerDropzone = reg('div', 'bot-profile-banner-preview-box');
  const heroAvatar = reg('img', 'bot-profile-hero-avatar');
  const chatAvatar = reg('img', 'bot-profile-chat-avatar');
  const memberAvatar = reg('img', 'bot-profile-member-avatar');
  const heroBanner = reg('img', 'bot-profile-hero-banner');
  const avatarFile = reg('input', 'input-bot-profile-avatar-file');
  const bannerFile = reg('input', 'input-bot-profile-banner-file');
  const btnResetAvatar = reg('button', 'btn-reset-bot-avatar');
  const btnResetBanner = reg('button', 'btn-reset-bot-banner');
  reg('button', 'btn-save-bot-profile');
  reg('button', 'btn-reset-bot-profile');

  const docListeners = {};
  const fetchCalls = [];
  let currentPath = '/panel/guild';
  let currentHash = '#guild-222222222222222222/bot-profile';

  const botProfilePayload = {
    bot_in_guild: true,
    bot_username: 'JiRobot',
    bot_display_name: '炙彗JI器人',
    raw_nickname: '',
    name_font: 'default',
    styled_nickname: '',
    color_mode: 'default',
    primary_color: '',
    secondary_color: '',
    enhanced_role_colors: false,
    can_change_nick: true,
    can_manage_roles: true,
    blocking_role_name: '',
    effective_avatar_url: 'https://cdn.example/global-av.png',
    default_avatar_url: 'https://cdn.example/global-av.png',
    has_custom_avatar: false,
    effective_banner_url: 'https://cdn.example/global-bn.png',
    default_banner_url: 'https://cdn.example/global-bn.png',
    default_banner_color: '#1e293b',
    has_custom_banner: false,
    fonts: [
      { id: 'default', discord_id: 11, label: '預設字體（gg sans）', css_family: "'Roboto', 'Noto Sans TC', 'PingFang TC', 'Microsoft JhengHei', sans-serif", sample: 'Gg' },
      { id: 'pixelify', discord_id: 8, label: '8Bit（Pixelify Sans）', css_family: "'Pixelify Sans', 'Roboto', 'Noto Sans TC', 'PingFang TC', 'Microsoft JhengHei', sans-serif", sample: 'Gg' },
    ],
  };

  const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    document: {
      documentElement: { classList: new FakeClassList() },
      body: new FakeElement('body', ''),
      getElementById: (id) => byId.get(id) || null,
      querySelector: (sel) => {
        if (sel === '.server-chip[data-guild-id="222222222222222222"]') return chip;
        return null;
      },
      querySelectorAll: (sel) => {
        if (sel === '.server-chip') return [chip];
        if (sel === '.nav-tab') return [navWelcome, navBotProfile];
        if (sel === '.tab-pane') return [tabWelcome, tabBotProfile];
        return [];
      },
      createElement: (tag) => new FakeElement(tag),
      createDocumentFragment: () => new FakeElement('#fragment'),
      addEventListener: (type, fn) => { (docListeners[type] = docListeners[type] || []).push(fn); },
    },
    window: {
      location: {
        origin: 'http://localhost',
        get pathname() { return currentPath; },
        get hash() { return currentHash; },
      },
      EyeDropper: class FakeEyeDropper {
        async open() {
          if (sandbox.window.__abortEyeDropper) {
            const err = new Error('User cancelled');
            err.name = 'AbortError';
            throw err;
          }
          return { sRGBHex: '#22C55E' };
        }
      },
      __abortEyeDropper: false,
      scrollTo: () => {},
      addEventListener: () => {},
    },
    history: {
      replaceState: (_s, _t, url) => {
        const idx = url.indexOf('#');
        currentPath = idx >= 0 ? url.slice(0, idx) : url;
        currentHash = idx >= 0 ? url.slice(idx) : '';
      },
      pushState: (_s, _t, url) => {
        const idx = url.indexOf('#');
        currentPath = idx >= 0 ? url.slice(0, idx) : url;
        currentHash = idx >= 0 ? url.slice(idx) : '';
      },
    },
    navigator: { clipboard: { writeText: async () => {} } },
    Event: class FakeEvent { constructor(type, opts = {}) { this.type = type; Object.assign(this, opts); } },
    fetch: (url, opts = {}) => {
      fetchCalls.push({ url, method: opts.method || 'GET', body: opts.body || null });
      if (url.endsWith('/data')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'ok',
            channels: [],
            roles: [],
            members: [],
            emojis: [],
            commands: [],
            reaction_roles_messages: [],
            manage: { msg_history: {}, warnings: [] },
            bot_profile: botProfilePayload,
          }),
        });
      }
      if (url.endsWith('/bot-profile')) {
        const parsed = JSON.parse(opts.body || '{}');
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'ok',
            message: '已更新',
            bot_profile: Object.assign({}, botProfilePayload, {
              raw_nickname: parsed.raw_nickname || '',
              name_font: parsed.name_font || 'default',
            }),
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'ok' }) });
    },
  };
  sandbox.global = sandbox;

  const code = fs.readFileSync(process.argv[1], 'utf-8');
  vm.runInNewContext(code, sandbox);
  (docListeners['DOMContentLoaded'] || []).forEach((fn) => fn());
  await new Promise((r) => setTimeout(r, 30));

  // 1. 深層錨點開啟 tab-bot-profile，預設頭像／橫幅與字體「Gg」預覽格正確初始化
  assert.strictEqual(tabBotProfile.classList.contains('active'), true);
  assert.strictEqual(navBotProfile.classList.contains('active'), true);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);
  assert.strictEqual(heroAvatar.src, 'https://cdn.example/global-av.png');
  assert.strictEqual(chatAvatar.src, 'https://cdn.example/global-av.png');
  assert.strictEqual(memberAvatar.src, 'https://cdn.example/global-av.png');
  assert.strictEqual(heroBanner.src, 'https://cdn.example/global-bn.png');
  assert.strictEqual(heroBanner.hidden, false);
  assert.strictEqual(fontGrid.children.length, 2);

  const defTile = fontGrid.children.find((btn) => btn.getAttribute('data-font-id') === 'default');
  const pixTile = fontGrid.children.find((btn) => btn.getAttribute('data-font-id') === 'pixelify');
  assert.ok(defTile && pixTile, '應渲染預設與 pixelify 字體卡片');
  assert.strictEqual(defTile.children.length, 1);
  assert.strictEqual(pixTile.children.length, 1);
  assert.strictEqual(defTile.children[0].textContent, 'Gg');
  assert.strictEqual(pixTile.children[0].textContent, 'Gg');
  assert.ok(pixTile.children[0].style.fontFamily.includes('Pixelify Sans'));
  assert.strictEqual(rSolid.checked, false);
  assert.strictEqual(rGrad.checked, false);
  assert.strictEqual(rNeon.checked, false);
  assert.strictEqual(rToon.checked, false);
  assert.strictEqual(rPop.checked, false);
  assert.strictEqual(rGlow.checked, false);
  assert.strictEqual(solidModePreview.textContent, 'Solid');
  assert.strictEqual(gradModePreview.textContent, 'Gradient');
  assert.strictEqual(neonModePreview.textContent, 'Neon');
  assert.strictEqual(toonModePreview.textContent, 'Toon');
  assert.strictEqual(popModePreview.textContent, 'Pop');
  assert.strictEqual(glowModePreview.textContent, 'Glow');

  // 2. 空白暱稱下切換字體，主檔案／聊天室／成員名單預覽同步套用 Webfont，6 大特效選擇鈕保持靜態展示
  pixTile.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(selectFont.value, 'pixelify');
  assert.strictEqual(previewText.textContent, '炙彗JI器人');
  assert.strictEqual(chatName.textContent, '炙彗JI器人');
  assert.strictEqual(memberName.textContent, '炙彗JI器人');
  assert.ok(previewText.style.fontFamily.includes('Pixelify Sans'));
  assert.ok(chatName.style.fontFamily.includes('Pixelify Sans'));
  assert.ok(memberName.style.fontFamily.includes('Pixelify Sans'));
  const expectedStaticEffects = [
    [solidModePreview, 'Solid'],
    [gradModePreview, 'Gradient'],
    [neonModePreview, 'Neon'],
    [toonModePreview, 'Toon'],
    [popModePreview, 'Pop'],
    [glowModePreview, 'Glow'],
  ];
  for (const [fxEl, fxLabel] of expectedStaticEffects) {
    assert.strictEqual(fxEl.textContent, fxLabel);
    assert.strictEqual(fxEl.style.fontFamily, '');
    assert.strictEqual(fxEl.style.color, '');
    assert.strictEqual(Object.keys(fxEl.style.vars).length, 0);
  }
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);

  // 2b. 輸入自訂暱稱後保持原字元且字數統計同步更新，特效選擇鈕文字仍維持靜態展示
  inputNick.value = 'JiBot';
  inputNick.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(previewText.textContent, 'JiBot');
  assert.strictEqual(solidModePreview.textContent, 'Solid');
  assert.strictEqual(neonModePreview.textContent, 'Neon');
  assert.strictEqual(nickMeta.textContent, '5 / 32 字元');

  // 2c. 單色與 Nitro 單色特效共用 single 草稿且與漸層主要顏色彼此獨立，且特效按鈕樣式不被使用者色碼覆寫
  rSolid.checked = true;
  rSolid.dispatchEvent({ type: 'change', bubbles: true });
  svPad.dispatchEvent({ type: 'pointerdown', clientX: 200, clientY: 0, pointerId: 1 });
  const chosenSolidHex = primaryHex.value;
  assert.ok(/^#[0-9a-f]{6}$/.test(chosenSolidHex), '互動色譜點擊應寫入 6 碼 Hex');
  assert.strictEqual(previewText.style.color, chosenSolidHex);
  assert.strictEqual(chatName.style.color, chosenSolidHex);
  assert.strictEqual(memberName.style.color, chosenSolidHex);
  assert.strictEqual(solidModePreview.style.color, '');
  assert.strictEqual(neonModePreview.style.vars['--bot-preview-c1'], undefined);
  assert.strictEqual(gradModePreview.style.vars['--bot-preview-c1'], undefined);
  assert.ok(headerColorText.textContent.includes(chosenSolidHex));
  assert.ok(headerColorDot.style.background);

  rSolid.checked = false;
  rNeon.checked = true;
  rNeon.dispatchEvent({ type: 'change', bubbles: true });
  assert.strictEqual(primaryHex.value, chosenSolidHex);
  assert.strictEqual(previewText.classList.contains('is-neon'), true);
  assert.strictEqual(previewText.style.vars['--bot-preview-c1'], chosenSolidHex);
  assert.strictEqual(chatName.style.vars['--bot-preview-c1'], chosenSolidHex);
  assert.strictEqual(memberName.style.vars['--bot-preview-c1'], chosenSolidHex);
  assert.ok(headerColorText.textContent.includes('霓虹'));

  rNeon.checked = false;
  rGrad.checked = true;
  rGrad.dispatchEvent({ type: 'change', bubbles: true });
  assert.strictEqual(primaryHex.value, '#38bdf8');
  assert.strictEqual(statusBadges.innerHTML.includes('僅預覽效果'), false);
  stopBtnSecondary.dispatchEvent({ type: 'click', bubbles: true });
  hueBar.dispatchEvent({ type: 'pointerdown', clientX: 160, pointerId: 2 });
  assert.ok(/^#[0-9a-f]{6}$/.test(secondaryHex.value));
  assert.strictEqual(previewText.style.vars['--bot-preview-c1'], '#38bdf8');
  assert.strictEqual(previewText.style.vars['--bot-preview-c2'], secondaryHex.value);
  assert.strictEqual(gradModePreview.style.vars['--bot-preview-c2'], undefined);

  // 切換回單色模式應保留稍早選擇的 chosenSolidHex（與漸層主色互不連動）
  rGrad.checked = false;
  rSolid.checked = true;
  rSolid.dispatchEvent({ type: 'change', bubbles: true });
  assert.strictEqual(primaryHex.value, chosenSolidHex);
  assert.strictEqual(previewText.style.color, chosenSolidHex);

  rSolid.checked = false;
  rGrad.checked = true;
  rGrad.dispatchEvent({ type: 'change', bubbles: true });
  stopBtnSecondary.dispatchEvent({ type: 'click', bubbles: true });

  // 頁面取色器應能吸取顏色寫入目前停點並即時更新預覽，取消 (AbortError) 則保留原色碼
  btnEyedropper.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(secondaryHex.value, '#22c55e');
  assert.strictEqual(previewText.style.vars['--bot-preview-c2'], '#22c55e');
  assert.strictEqual(gradModePreview.style.vars['--bot-preview-c2'], undefined);
  assert.strictEqual(btnEyedropper.disabled, false);

  sandbox.window.__abortEyeDropper = true;
  btnEyedropper.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(secondaryHex.value, '#22c55e');
  sandbox.window.__abortEyeDropper = false;

  // 2d. 直接點擊預覽區頭像與橫幅可觸發檔案選擇，角落重置按鈕不穿透觸發檔案框
  avatarDropzone.dispatchEvent({ type: 'click', bubbles: true, target: avatarDropzone });
  bannerDropzone.dispatchEvent({ type: 'click', bubbles: true, target: bannerDropzone });
  assert.strictEqual(avatarFile.clickCount, 1);
  assert.strictEqual(bannerFile.clickCount, 1);
  let stopped = false;
  btnResetAvatar.dispatchEvent({ type: 'click', bubbles: true, stopPropagation: () => { stopped = true; } });
  assert.strictEqual(stopped, true);
  assert.strictEqual(avatarFile.clickCount, 1);

  // 3. 點擊重設應還原表單並收起未儲存提示列
  btnUnsavedReset.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(inputNick.value, '');
  assert.strictEqual(selectFont.value, 'default');
  assert.strictEqual(rSolid.checked, false);
  assert.strictEqual(rGrad.checked, false);
  assert.strictEqual(rNeon.checked, false);
  assert.strictEqual(rToon.checked, false);
  assert.strictEqual(rPop.checked, false);
  assert.strictEqual(rGlow.checked, false);
  assert.strictEqual(previewText.textContent, '炙彗JI器人');
  assert.strictEqual(previewText.style.fontFamily, '');
  assert.strictEqual(solidModePreview.textContent, 'Solid');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);

  // 4. 修改名稱、字體與霓虹特效後透過 #btn-unsaved-save 儲存（即使 enhanced_role_colors 為 false 也不阻擋）
  inputNick.value = 'JiBot';
  inputNick.dispatchEvent({ type: 'input', bubbles: true });
  pixTile.dispatchEvent({ type: 'click', bubbles: true });
  rNeon.checked = true;
  rNeon.dispatchEvent({ type: 'change', bubbles: true });
  btnUnsavedSave.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 30));

  const saveCalls = fetchCalls.filter((c) => c.url === '/api/panel/guild/222222222222222222/bot-profile' && c.method === 'POST');
  assert.strictEqual(saveCalls.length, 1);
  const sent = JSON.parse(saveCalls[0].body);
  assert.strictEqual(sent.raw_nickname, 'JiBot');
  assert.strictEqual(sent.name_font, 'pixelify');
  assert.strictEqual(sent.color_mode, 'neon');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, '-e', harness_script, panel_js_path],
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=30,
    )
    assert proc.returncode == 0, f"Bot Profile FakeDOM 測試失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
