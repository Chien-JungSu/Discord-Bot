import os as _os

# 測試環境明確開啟模擬登入端點（正式環境預設關閉）
_os.environ.setdefault('ENABLE_DEV_LOGIN', '1')

from cogs.web_server import app


def test_home_page():
    client = app.test_client()
    res = client.get('/')
    assert res.status_code == 200
    html = res.data.decode('utf-8')
    assert 'home-hero' in html
    assert '登入' in html
    assert '邀請到你的伺服器' in html
    assert '加入官方支援群' in html
    assert 'GitHub 原始碼' in html
    assert 'AI 智慧助手' in html
    assert 'cta-links-row' not in html
    assert 'top-right-nav' not in html
    assert '⚙️' not in html
    assert '(Control Panel)' not in html


def test_docs_page():
    client = app.test_client()
    res = client.get('/docs')
    assert res.status_code == 200
    html = res.data.decode('utf-8')
    assert 'page-title' in html
    assert '指令文檔' in html
    assert 'back-link' not in html
    assert '登入' in html
    assert 'header-top-right' not in html
    assert 'top-right-nav' not in html
    assert '⚙️' not in html
    assert '(Control Panel)' not in html


def test_login_oauth_redirect():
    client = app.test_client()
    res = client.get('/login')
    assert res.status_code == 302
    loc = res.headers.get('Location', '')
    assert 'https://discord.com/oauth2/authorize' in loc
    assert 'redirect_uri=https%3A%2F%2Fpatricksu.nkhost.dev%2Fapi%2Fauth' in loc
    assert 'client_id=1477930641944350952' in loc


def test_panel_unauthenticated():
    client = app.test_client()
    res = client.get('/panel')
    assert res.status_code == 200
    html = res.data.decode('utf-8')
    assert '登入控制面板' in html
    assert '透過 Discord 登入' in html
    assert 'tab-owner' not in html
    assert '擁有者專屬控制面板' not in html


def test_panel_non_owner_isolation():
    client = app.test_client()
    # 模擬一般管理員登入
    res_login = client.get('/api/auth/dev-login?role=admin')
    assert res_login.status_code == 302

    # 1. 前端頁面防護：確保不包含 owner_guild_only 與擁有者專區
    res_panel = client.get('/panel')
    html = res_panel.data.decode('utf-8')
    assert '伺服器管理員' in html
    assert 'BOT OWNER' not in html
    assert 'topbar-owner-crown' not in html
    assert 'tab-owner' not in html
    assert 'sidebar-owner-nav' not in html
    assert '擁有者專屬控制面板' not in html
    assert '管理員設定' not in html
    assert 'economy_admin' not in html

    # 2. 後端 API 防護：非擁有者調用所有 owner API 一律回傳 403 Forbidden
    res_econ = client.get('/api/panel/owner/economy-config')
    assert res_econ.status_code == 403

    res_user = client.get('/api/panel/owner/economy-user?user_id=123')
    assert res_user.status_code == 403

    res_cogs = client.get('/api/panel/owner/cogs')
    assert res_cogs.status_code == 403

    res_reload = client.post('/api/panel/owner/reload-cog', json={'module': 'general'})
    assert res_reload.status_code == 403

    res_sync = client.post('/api/panel/owner/sync-commands')
    assert res_sync.status_code == 403

    res_quota = client.get('/api/panel/owner/api-quota')
    assert res_quota.status_code == 403

    # 3. 伺服器指令清單防護：非擁有者絕對不會取得 owner_guild_only 指令
    res_guild = client.get('/api/panel/guild/222222222222222222/data')
    assert res_guild.status_code == 200
    commands = [c['name'] for c in res_guild.get_json().get('commands', [])]
    assert '/reload_cogs' not in commands
    assert '/economy_admin' not in commands
    assert '/bot_steal' not in commands


def test_panel_owner_access():
    client = app.test_client()
    # 模擬擁有者登入
    res_login = client.get('/api/auth/dev-login?role=owner')
    assert res_login.status_code == 302

    # 1. 前端頁面：擁有者正常載入管理員設定專區與分類子類別
    res_panel = client.get('/panel')
    html = res_panel.data.decode('utf-8')
    assert 'BOT OWNER' in html
    assert 'topbar-owner-crown' in html
    assert 'topbar-avatar-btn' in html
    assert 'topbar-user-dropdown' in html
    assert 'dropdown-owner-btn' in html
    assert 'owner-tab' not in html
    assert 'tab-owner' in html
    assert 'id="sidebar-owner-nav"' in html
    assert 'admin-categories-wrapper' not in html
    assert '管理員設定' in html
    assert '經濟系統設定' in html
    assert '授權與違規管理' in html
    assert '機器人全域設定' in html
    assert '系統維護設定' in html
    assert '擁有者專屬控制面板' not in html
    assert '儲存設定' in html
    assert '清除設定' in html
    assert 'btn-save-setting' in html
    assert 'btn-clear-setting' in html
    assert '<span>基礎與簽到設定</span>' in html
    assert '<span>小遊戲倍率設定</span>' in html
    assert '<span>玩家金幣帳戶</span>' in html
    assert '<span>模組熱重載</span>' in html
    assert '<span>指令同步與日誌</span>' in html
    assert '<span>外部 API 配額</span>' in html
    assert '<span>🪙 基礎與簽到設定</span>' not in html
    assert '<span>🔄 模組熱重載</span>' not in html

    # 2. 後端 API：擁有者可正常存取經濟參數、Cog 清單與 API 配額
    res_econ = client.get('/api/panel/owner/economy-config')
    assert res_econ.status_code == 200
    assert 'config' in res_econ.get_json()

    res_cogs = client.get('/api/panel/owner/cogs')
    assert res_cogs.status_code == 200
    assert 'cogs' in res_cogs.get_json()

    res_quota = client.get('/api/panel/owner/api-quota')
    assert res_quota.status_code == 200
    assert 'quotas' in res_quota.get_json()

    # 3. 伺服器指令清單：擁有者可查看到授權伺服器的指令
    res_guild = client.get('/api/panel/guild/1477930950288478262/data')
    assert res_guild.status_code == 200
    commands = [c['name'] for c in res_guild.get_json().get('commands', [])]
    assert '/reload_cogs' in commands
    assert '/economy_admin' in commands
    assert '/bot_steal' in commands

    # 4. 嚴格權限隔離：即便是機器人擁有者，若在該伺服器沒有管理伺服器權限，也絕對不可查看或修改
    res_unauth_guild = client.get('/api/panel/guild/222222222222222222/data')
    assert res_unauth_guild.status_code == 403

    # 5. 非擁有者直接存取 /panel/owner 導回 /panel，擁有者存取 /panel/owner 正常顯示 owner-mode
    res_non_owner_route = client.get('/panel/owner')
    assert res_non_owner_route.status_code == 200
    assert 'BOT OWNER' in res_non_owner_route.data.decode('utf-8')
    assert 'server-settings-view owner-mode' in res_non_owner_route.data.decode('utf-8')

    admin_only_client = app.test_client()
    admin_only_client.get('/api/auth/dev-login?role=admin')
    res_admin_owner = admin_only_client.get('/panel/owner')
    assert res_admin_owner.status_code == 302
    assert res_admin_owner.headers.get('Location', '').endswith('/panel')


def test_site_topbar_and_sidebar_ui():
    client = app.test_client()

    # 1. 檢驗首頁、指令頁、控制面板、服務條款、隱私權政策、登入提示頁均具備 site-topbar 與導覽選單
    for path in ['/', '/docs', '/panel', '/terms', '/privacy', '/api/auth']:
        res = client.get(path)
        assert res.status_code == 200
        html = res.data.decode('utf-8')
        assert 'site-topbar' in html
        assert 'site-menu-btn' in html
        assert 'hamburger-bar' in html
        assert 'topbar-brand' in html
        assert '炙彗JI器人' in html
        assert 'site-nav.js' in html
        assert 'href="/terms"' in html
        assert '<span>服務條款</span>' in html
        assert 'href="/privacy"' in html
        assert '<span>隱私權政策</span>' in html
        assert '<span>官方支援群</span>' not in html
        assert '<span>GitHub 原始碼</span>' not in html

    # 2. 檢驗服務條款與隱私權政策頁面內容
    res_terms = client.get('/terms')
    assert '服務條款' in res_terms.data.decode('utf-8')
    res_privacy = client.get('/privacy')
    assert '隱私權政策' in res_privacy.data.decode('utf-8')

    # 3. 檢驗首頁行動區：一個主要邀請按鈕＋一個次要按鈕；支援群與 GitHub 移到頂部列（只有首頁顯示）
    res_home = client.get('/')
    home_html = res_home.data.decode('utf-8')
    actions = home_html.split('<div class="home-actions">')[1].split('</div>')[0]
    assert actions.count('class="home-invite" href="/invite"') == 1
    assert actions.count('class="home-secondary" href="/docs"') == 1
    topbar = home_html.split('class="topbar-right"', 1)[1].split('</header>', 1)[0]
    assert topbar.count('class="topbar-ext-link"') == 2
    assert 'aria-label="加入官方支援群"' in topbar and 'aria-label="GitHub 原始碼"' in topbar
    assert 'topbar-ext-links' not in client.get('/docs').data.decode('utf-8')

    # 4. 檢驗 docs.html 專屬的側邊欄 UI 與邊緣熱區
    res_docs = client.get('/docs')
    docs_html = res_docs.data.decode('utf-8')
    assert 'docs-edge-hotspot' in docs_html
    assert 'docs-sidebar-trigger' in docs_html
    assert 'trigger-chevron' in docs_html
    assert 'docs-sidebar' in docs_html
    assert 'docs-sidebar-list' in docs_html


def test_local_logo_asset():
    client = app.test_client()
    res = client.get('/logo.png')
    assert res.status_code == 200
    assert 'image/png' in res.content_type

    res_static = client.get('/static/logo.png')
    assert res_static.status_code == 200

    # 確保所有頁面皆使用本地 logo.png 且不包含 dropbox 外部連結
    for path in ['/', '/docs', '/panel', '/terms', '/privacy', '/api/auth']:
        page_res = client.get(path)
        assert page_res.status_code == 200
        page_html = page_res.data.decode('utf-8')
        assert 'dropbox.com' not in page_html
        assert 'logo.png' in page_html


def test_panel_user_without_manageable_guilds():
    client = app.test_client()
    # 模擬登入無任何可管理伺服器的普通成員帳號
    res_login = client.get('/api/auth/dev-login?role=none')
    assert res_login.status_code == 302

    # 1. /panel 首頁僅顯示「伺服器設定」與「個人設定」兩個分流入口，且不含伺服器設定內容
    res_home = client.get('/panel')
    assert res_home.status_code == 200
    home_html = res_home.data.decode('utf-8')
    assert 'id="view-panel-home"' in home_html
    assert 'href="/panel/guild"' in home_html
    assert 'href="/panel/personal"' in home_html
    assert '<span>伺服器設定</span>' in home_html or '<h3>伺服器設定</h3>' in home_html
    assert '<h3>個人設定</h3>' in home_html
    assert 'sidebar-server-nav' not in home_html
    assert 'tab-welcome' not in home_html
    assert 'tab-owner' not in home_html

    # 2. /panel/guild 顯示無可管理伺服器提示，且移除多餘的個人歌單按鈕與伺服器分頁
    res_guild = client.get('/panel/guild')
    assert res_guild.status_code == 200
    guild_html = res_guild.data.decode('utf-8')
    assert 'no-guilds-card' in guild_html
    assert '您目前沒有可管理的伺服器' in guild_html
    assert '邀請機器人加入新伺服器' in guild_html
    assert 'btn-empty-open-personal' not in guild_html
    assert 'server-selector-section' not in guild_html
    assert 'sidebar-server-nav' not in guild_html
    assert 'tab-welcome' not in guild_html
    assert 'tab-music' not in guild_html
    assert 'tab-auto-reply' not in guild_html
    assert 'tab-reaction-roles' not in guild_html
    assert 'tab-manage' not in guild_html
    assert 'tab-commands' not in guild_html
    assert 'tab-owner' not in guild_html
    assert 'modal-auto-reply' not in guild_html
    assert 'modal-manage-warn' not in guild_html

    # 3. /panel/personal 即使無可管理伺服器，一般登入用戶仍可使用個人檔案與個人歌單設定
    res_personal = client.get('/panel/personal')
    assert res_personal.status_code == 200
    personal_html = res_personal.data.decode('utf-8')
    assert 'server-settings-view personal-mode' in personal_html
    assert 'id="sidebar-personal-nav"' in personal_html
    assert 'id="tab-personal-profile"' in personal_html
    assert 'id="tab-personal"' in personal_html
    assert 'sidebar-server-nav' not in personal_html
    assert 'tab-welcome' not in personal_html
    assert 'tab-owner' not in personal_html


def test_panel_server_selection_navigation_and_confirm_modal():
    client = app.test_client()

    # 1. 一般管理員：擁有伺服器選擇畫面、設定畫面僅有單一返回按鈕與清除設定確認 Modal，且無管理員設定入口
    client.get('/api/auth/dev-login?role=admin')
    res_admin = client.get('/panel')
    assert res_admin.status_code == 200
    admin_html = res_admin.data.decode('utf-8')
    assert 'view-server-selection' in admin_html
    assert 'server-cards-grid' in admin_html
    assert 'view-server-settings' in admin_html
    assert 'btn-back-to-servers' in admin_html
    assert 'btn-sidebar-back' not in admin_html
    assert admin_html.count('<span>返回伺服器選擇</span>') == 1
    assert 'modal-confirm-clear' in admin_html
    assert 'modal-reaction-role' in admin_html
    assert 'modal-confirm-ok' in admin_html
    assert 'btn-confirm-danger' in admin_html
    assert 'btn-dropdown-owner' not in admin_html

    # 2. 機器人擁有者：頭像下拉選單中包含管理員設定入口 (btn-dropdown-owner)
    client.get('/api/auth/dev-login?role=owner')
    res_owner = client.get('/panel')
    assert res_owner.status_code == 200
    owner_html = res_owner.data.decode('utf-8')
    assert 'btn-dropdown-owner' in owner_html
    assert 'view-server-selection' in owner_html
    assert 'view-server-settings' in owner_html
    assert 'btn-back-to-servers' in owner_html
    assert 'btn-sidebar-back' not in owner_html
    assert owner_html.count('<span>返回伺服器選擇</span>') == 1
    assert 'modal-confirm-clear' in owner_html
    assert 'modal-reaction-role' in owner_html


def test_reaction_roles_panel_crud_and_snowflake_precision():
    from cogs.database import load_reaction_roles, save_reaction_roles

    client = app.test_client()
    client.get('/api/auth/dev-login?role=admin')
    guild_id = '222222222222222222'
    msg_id = '1484534824910852137'
    chan_id = '1483075031796813946'
    role_a = '1477940768537444462'
    role_b = '1477940839828033567'

    all_rr = load_reaction_roles()
    orig_guild_rr = all_rr.get(guild_id)

    try:
        all_rr[guild_id] = {
            'messages': [
                {
                    'message_id': int(msg_id),
                    'channel_id': int(chan_id),
                    'strict': False,
                    'pairs': [
                        {'emoji': '🔥', 'role_id': int(role_a)},
                    ],
                }
            ]
        }
        save_reaction_roles(all_rr)

        # 1. 讀取伺服器設定，驗證 64-bit ID 轉為字串不失真
        res_data = client.get(f'/api/panel/guild/{guild_id}/data')
        assert res_data.status_code == 200
        rr_list = res_data.get_json().get('reaction_roles_messages', [])
        target = next((m for m in rr_list if m['message_id'] == msg_id), None)
        assert target is not None
        assert target['channel_id'] == chan_id
        assert target['strict'] is False
        assert target['pairs'] == [{'emoji': '🔥', 'role_id': role_a}]

        # 2. 透過控制面板 API 更新表符身分組配對與嚴格模式
        res_upd = client.post(
            f'/api/panel/guild/{guild_id}/reaction-roles/update',
            json={
                'message_id': msg_id,
                'strict': True,
                'pairs': [
                    {'emoji': '🔥', 'role_id': role_a},
                    {'emoji': '<:custom:1483078986119479377>', 'role_id': role_b},
                ],
            },
        )
        assert res_upd.status_code == 200
        updated_msgs = load_reaction_roles().get(guild_id, {}).get('messages', [])
        updated_rr = next((m for m in updated_msgs if str(m.get('message_id')) == msg_id), None)
        assert updated_rr is not None
        assert updated_rr['strict'] is True
        assert updated_rr['pairs'] == [
            {'emoji': '🔥', 'role_id': int(role_a)},
            {'emoji': '<:custom:1483078986119479377>', 'role_id': int(role_b)},
        ]

        # 3. 透過控制面板 API 刪除表符身分組訊息設定
        res_del = client.post(
            f'/api/panel/guild/{guild_id}/reaction-roles/delete',
            json={'message_id': msg_id, 'delete_discord_message': True},
        )
        assert res_del.status_code == 200
        after_msgs = load_reaction_roles().get(guild_id, {}).get('messages', [])
        assert all(str(m.get('message_id')) != msg_id for m in after_msgs)

        # 4. 透過控制面板 API 新增表符身分組訊息設定
        created_msg_id = '1484534824910899999'
        res_create = client.post(
            f'/api/panel/guild/{guild_id}/reaction-roles/create',
            json={
                'channel_id': chan_id,
                'mock_message_id': created_msg_id,
                'strict': True,
                'pairs': [
                    {'emoji': '🎉', 'role_id': role_a},
                    {'emoji': '<:custom:1483078986119479377>', 'role_id': role_b},
                ],
            },
        )
        assert res_create.status_code == 200
        assert res_create.get_json().get('message_id') == created_msg_id
        created_msgs = load_reaction_roles().get(guild_id, {}).get('messages', [])
        created_rr = next((m for m in created_msgs if str(m.get('message_id')) == created_msg_id), None)
        assert created_rr is not None
        assert str(created_rr['channel_id']) == chan_id
        assert created_rr['strict'] is True
        assert created_rr['pairs'] == [
            {'emoji': '🎉', 'role_id': int(role_a)},
            {'emoji': '<:custom:1483078986119479377>', 'role_id': int(role_b)},
        ]
    finally:
        all_rr = load_reaction_roles()
        if orig_guild_rr is None:
            all_rr.pop(guild_id, None)
        else:
            all_rr[guild_id] = orig_guild_rr
        save_reaction_roles(all_rr)


def test_auto_reply_multiline_blocks_and_command_permissions():
    from cogs.database import load_auto_reply_settings, save_auto_reply_settings

    client = app.test_client()
    client.get('/api/auth/dev-login?role=admin')
    guild_id = '222222222222222222'

    # 1. 驗證面板 HTML 包含新增身分組訊息、新增回覆區塊按鈕與統一的設定元素
    res_panel = client.get('/panel')
    assert res_panel.status_code == 200
    html = res_panel.data.decode('utf-8')
    assert 'btn-add-reaction-role' in html
    assert 'btn-add-reply-block' in html
    assert 'modal-rule-replies-list' in html
    assert 'modal-rr-channel' in html

    # 2. 驗證指令清單僅有「所有成員」與「管理員」兩種權限分類，且一般使用者看不到 owner_guild_only 指令
    res_data = client.get(f'/api/panel/guild/{guild_id}/data')
    assert res_data.status_code == 200
    commands = res_data.get_json().get('commands', [])
    assert len(commands) > 0
    for c in commands:
        assert c.get('permission') in ('所有成員', '管理員')
        assert not c.get('owner_guild_only')

    # 3. 驗證自動回覆多行回覆區塊儲存與讀取不會被拆成多則
    all_ar = load_auto_reply_settings()
    orig_guild_ar = all_ar.get(guild_id)
    try:
        multiline_reply_1 = '第一行文字\n第二行文字\n第三行文字'
        multiline_reply_2 = '另一則回覆的第一行\n另一則回覆的第二行'
        res_save = client.post(
            f'/api/panel/guild/{guild_id}/auto-reply/save',
            json={
                'name': '多行回覆測試規則',
                'keywords': ['早安', '你好'],
                'replies': [multiline_reply_1, multiline_reply_2],
            },
        )
        assert res_save.status_code == 200
        saved_rules = load_auto_reply_settings().get(guild_id, {}).get('rules', [])
        assert any(r.get('replies') == [multiline_reply_1, multiline_reply_2] for r in saved_rules)
    finally:
        all_ar = load_auto_reply_settings()
        if orig_guild_ar is None:
            all_ar.pop(guild_id, None)
        else:
            all_ar[guild_id] = orig_guild_ar
        save_auto_reply_settings(all_ar)


def test_bot_default_settings_api_and_ui():
    """驗證機器人管理員後台面板新增之『機器人預設設定』區域與後端 API。"""
    client = app.test_client()

    # 1. 未登入或非擁有者禁止存取
    res_unauth = client.get('/api/panel/owner/bot-defaults')
    assert res_unauth.status_code == 403

    # 2. 模擬機器人擁有者登入
    res_login = client.get('/api/auth/dev-login?role=owner')
    assert res_login.status_code == 302

    # 3. 驗證後台面板 HTML 包含機器人預設設定卡片、子分頁與拆開的 Gemini 模型選項
    res_page = client.get('/panel')
    assert res_page.status_code == 200
    html = res_page.data.decode('utf-8')
    assert 'owner-sub-bot-defaults' in html
    assert '機器人全域設定' in html
    assert '所有伺服器預設值' in html
    assert 'bot-default-ai-model' in html
    assert 'bot-default-ai-instruction' in html
    assert 'btn-apply-defaults-all' in html
    assert 'gemini:gemini-3.5-flash-lite' in html
    assert 'gemini:gemini-4-hydrogen' in html
    assert 'gemini:gemini-3.8-flash' in html
    assert 'gemini:gemini-2.5-flash' in html
    assert 'gemini:gemini-flash-latest' in html

    # 4. 讀取全域預設值 API
    res_get = client.get('/api/panel/owner/bot-defaults')
    assert res_get.status_code == 200
    data = res_get.get_json()
    assert data['status'] == 'ok'
    assert 'defaults' in data
    assert 'models' in data
    model_ids = {m['id'] for m in data['models']}
    assert 'gemini:gemini-3.5-flash-lite' in model_ids
    assert 'gemini:gemini-4-hydrogen' in model_ids
    assert 'gemini:gemini-3.8-flash' in model_ids
    assert 'gemini:gemini-3.5-flash' in model_ids

    # 5. 儲存全域預設值 API（測試完成後還原原設定以免汙染資料庫）
    from cogs.database import get_bot_default_settings, save_bot_default_settings
    orig_defaults = get_bot_default_settings()
    try:
        for test_model in ('gemini:gemini-flash-latest', 'gemini:gemini-4-hydrogen'):
            res_post = client.post(
                '/api/panel/owner/bot-defaults',
                json={
                    'ai_is_enabled': True,
                    'ai_model': test_model,
                    'ai_temperature': 0.8,
                    'ai_max_tokens': 3500,
                    'ai_instruction': '測試專用全域預設人設提示詞',
                    'apply_to_all': False,
                },
            )
            assert res_post.status_code == 200
            res_data = res_post.get_json()
            assert res_data['status'] == 'ok'
            assert res_data['defaults']['ai_model'] == test_model
            assert res_data['defaults']['ai_instruction'] == '測試專用全域預設人設提示詞'

            # 6. 驗證 cogs.database.get_bot_default_settings 回傳最新設定
            current_defaults = get_bot_default_settings()
            assert current_defaults['ai_model'] == test_model
            assert current_defaults['ai_instruction'] == '測試專用全域預設人設提示詞'
    finally:
        save_bot_default_settings(orig_defaults)


def test_table_to_image_extractor():
    """驗證 Markdown 表格抓取與轉製為圖片功能。"""
    from cogs.table_renderer import extract_and_render_markdown_tables

    sample_response = (
        "沒問題！既然你說「隨便」，那我就為你量身打造一張分析表：\n\n"
        "| 飲品名稱 | 主要功效 | 精神狀態 | 副作用 | 炙彗評分 |\n"
        "| :--- | :--- | :--- | :--- | :---: |\n"
        "| 美式黑咖啡 | 靈魂強制開機 | 表面冷靜，內心已靈魂出竅 | 心悸、突然看破紅塵 | ★★★★☆ |\n"
        "| 全糖珍奶 | 瞬間分泌多巴胺 | 充滿希望，覺得世界很美好 | 半小時後血糖驟降想睡覺 | ★★★★★ |\n\n"
        "如果需要其他表格隨時跟我說！"
    )

    clean_text, files = extract_and_render_markdown_tables(sample_response)
    assert "[[TABLE_IMAGE:table_1.png]]" in clean_text
    assert "📊" not in clean_text
    assert len(files) == 1
    assert files[0].filename == "table_1.png"
    # 確保圖片 bytes 非空
    assert len(files[0].fp.getvalue()) > 1000

    # 驗證 Components V2 Container 會將圖片嵌入 MediaGallery 組件且無多餘提示文字
    from cogs.ai import AI
    from discord import ui
    ai_cog = AI(None)
    view = ai_cog._build_ai_components_v2_view(clean_response=clean_text, footer_text="footer | stats")
    assert len(view.children) == 1
    container = view.children[0]
    assert isinstance(container, ui.Container)
    # 確保 Container 內部含有 MediaGallery 組件
    has_gallery = any(isinstance(c, ui.MediaGallery) for c in container.children)
    assert has_gallery, "Container 內部應包含 ui.MediaGallery 組件"

    # 無表格的一般文字應保持原樣且不產生圖片
    normal_text = "這是一段沒有表格的普通回覆。"
    clean_normal, normal_files = extract_and_render_markdown_tables(normal_text)
    assert clean_normal == normal_text
    assert len(normal_files) == 0


def test_chinese_font_loading():
    """驗證繁體中文字型載入與字元寬度計算，確保無豆腐塊。"""
    from cogs.table_renderer import get_font
    font = get_font(16, bold=False)
    assert font is not None
    # 4 個繁體中文字元在 16px 下寬度應約為 64px 左右 (非缺少字型時的 20px 豆腐塊)
    bbox = font.getbbox("繁體中文")
    width = bbox[2] - bbox[0]
    assert width >= 55, f"中文字串寬度異常 ({width}px)，可能缺字型造成豆腐塊"


def test_kaomoji_rendering():
    """驗證各國罕見符號與顏文字 (如 ٩(•̀ㅂ•́)و✧、( ⸝⸝> ᴗ <⸝⸝ )) 支援度。"""
    from cogs.table_renderer import extract_and_render_markdown_tables

    kaomoji_table = (
        "| 序號 | 狀態 | 代表顏文字 | 說明 |\n"
        "| :--- | :--- | :--- | :--- |\n"
        "| 1 | 開心 | ( ≧ ∇ ≦ )/ | 充滿元氣 |\n"
        "| 2 | 眼神死 | ( ¬_¬ ) | 神秘Bug |\n"
        "| 3 | 害羞 | ( ⸝⸝> ᴗ <⸝⸝ ) | 小扭呢 |\n"
        "| 4 | 思考 | ٩(•̀ㅂ•́)و✧ | 解決難題 |\n"
        "| 5 | 睏倦 | ( ¯ ꒳ ¯ ) ノ³ | 靈魂出竅 |\n"
    )

    clean_text, files = extract_and_render_markdown_tables(kaomoji_table)
    assert len(files) == 1
    assert files[0].filename == "table_1.png"
    assert len(files[0].fp.getvalue()) > 5000


def test_resolve_error_view_and_deduplication():
    """驗證 Fallback 逾時/失敗通報去重與已解決按鈕狀態。"""
    from cogs.ai import _unresolved_ai_error_keys, ResolveErrorView

    test_key = "測試異常類型_Timeout"
    _unresolved_ai_error_keys.discard(test_key)

    # 尚未解決時加入未解決集合
    _unresolved_ai_error_keys.add(test_key)
    assert test_key in _unresolved_ai_error_keys

    # 模擬按下『已解決』
    view = ResolveErrorView(test_key)
    assert view.timeout is None  # 不設 disable 時間

    # 觸發標記已解決
    _unresolved_ai_error_keys.discard(test_key)
    assert test_key not in _unresolved_ai_error_keys


def test_personal_playlist_ui_markup_and_agents_rules():
    """驗證個人歌單頁面具備 Enter 送出、新增中狀態指示器與 AGENTS.md 儲存提示規範。"""
    import os

    client = app.test_client()
    client.get('/api/auth/dev-login?role=admin')
    res = client.get('/panel')
    assert res.status_code == 200
    html = res.data.decode('utf-8')

    assert 'id="form-update-personal-playlist"' in html
    assert 'id="input-edit-playlist-name"' in html
    assert 'id="select-edit-playlist-public"' in html
    assert 'id="btn-save-playlist-meta"' in html

    assert 'id="form-add-playlist-track"' in html
    assert 'for="input-add-playlist-track" class="visually-hidden"' in html
    assert 'enterkeyhint="send"' in html
    assert 'id="playlist-add-status"' in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert '新增中...' in html
    assert 'id="unsaved-changes-bar"' in html
    assert 'id="personal-tracks-pagination"' in html

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root_dir, 'static', 'css', 'panel.css'), 'r', encoding='utf-8') as f:
        panel_css = f.read()
    tracks_css_block = panel_css.split('.personal-tracks-list {', 1)[1].split('}', 1)[0]
    assert 'max-height: 520px' not in tracks_css_block
    assert 'overflow-y: auto' not in tracks_css_block
    assert '.personal-tracks-pagination' in panel_css

    with open(os.path.join(root_dir, 'AGENTS.md'), 'r', encoding='utf-8') as f:
        agents_md = f.read()
    assert '未儲存變更統一提示規範（`#unsaved-changes-bar`）' in agents_md
    assert '#form-update-personal-playlist' in agents_md
    assert 'checkUnsavedChanges()' in agents_md
    assert 'isComposing || event.keyCode === 229' in agents_md


def test_personal_playlist_js_unsaved_bar_and_add_track_flow():
    """透過 Node.js 沙箱 DOM 執行 panel.js，實測新增中提示、IME 安全 Enter 送出與未儲存變更提示列。"""
    import os
    import shutil
    import subprocess

    node_bin = shutil.which('node')
    if not node_bin:
        return

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    panel_js_path = os.path.join(root_dir, 'static', 'js', 'panel.js')

    harness_script = r"""
const fs = require('fs');
const assert = require('assert');

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...tokens) { tokens.forEach((t) => this.set.add(t)); }
  remove(...tokens) { tokens.forEach((t) => this.set.delete(t)); }
  contains(t) { return this.set.has(t); }
  toggle(t, force) {
    if (force === undefined) {
      if (this.set.has(t)) { this.set.delete(t); return false; }
      this.set.add(t); return true;
    }
    if (force) { this.set.add(t); return true; }
    this.set.delete(t); return false;
  }
}

class FakeElement {
  constructor(tagName = 'div', id = '') {
    this.tagName = tagName.toUpperCase();
    this.id = id;
    this.classList = new FakeClassList();
    this.attributes = {};
    this.style = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.value = '';
    this.textContent = '';
    this._innerHTML = '';
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.selected = false;
    this.dataset = {};
  }
  set className(val) {
    this.classList = new FakeClassList();
    String(val || '').split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
  }
  get className() {
    return Array.from(this.classList.set).join(' ');
  }
  set innerHTML(val) {
    this._innerHTML = String(val || '');
    this.children = [];
    if (this.tagName === 'SELECT') {
      this.value = '';
      const optRe = /<option\b([^>]*)>([\s\S]*?)<\/option>/gi;
      let m;
      while ((m = optRe.exec(this._innerHTML)) !== null) {
        const opt = new FakeElement('option');
        const valMatch = m[1].match(/\bvalue=["']([^"']*)["']/i);
        opt.value = valMatch ? valMatch[1] : '';
        opt.selected = /\bselected\b/i.test(m[1]);
        opt.textContent = m[2];
        this.appendChild(opt);
      }
    }
  }
  get innerHTML() {
    return this._innerHTML;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  appendChild(child) {
    if (child && child.tagName === '#FRAGMENT') {
      const items = [...child.children];
      child.children = [];
      for (const item of items) this.appendChild(item);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    if (this.tagName === 'SELECT' && child.tagName === 'OPTION' && (child.selected || this.children.length === 1)) {
      this.value = String(child.value ?? '');
    }
    return child;
  }
  remove() {
    if (this.parentNode) {
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
      this.parentNode = null;
    }
  }
  focus() {}
  blur() {}
  closest() { return null; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(ev) {
    if (!ev.target) ev.target = this;
    ev.currentTarget = this;
    ev.defaultPrevented = Boolean(ev.defaultPrevented);
    let propagationStopped = false;
    ev.preventDefault = () => { ev.defaultPrevented = true; };
    ev.stopPropagation = () => { propagationStopped = true; };
    const fns = this.listeners[ev.type] || [];
    for (const fn of fns) fn(ev);
    if (ev.bubbles && !propagationStopped && this.parentNode) {
      this.parentNode.dispatchEvent(ev);
    }
    return !ev.defaultPrevented;
  }
  requestSubmit() {
    this.dispatchEvent({ type: 'submit', bubbles: true, cancelable: true });
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}

const byId = new Map();
function reg(tag, id) {
  const el = new FakeElement(tag, id);
  byId.set(id, el);
  return el;
}

const toastContainer = reg('div', 'toast-container');
const unsavedBar = reg('div', 'unsaved-changes-bar');
const btnUnsavedSave = reg('button', 'btn-unsaved-save');
const btnUnsavedReset = reg('button', 'btn-unsaved-reset');
const btnDropdownPersonal = reg('button', 'btn-dropdown-personal');
const btnDropdownOwner = reg('button', 'btn-dropdown-owner');
const viewServerSelection = reg('div', 'view-server-selection');
const viewServerSettings = reg('div', 'view-server-settings');
viewServerSettings.style.display = 'none';
reg('span', 'active-server-name');
reg('span', 'active-server-id');

// 擁有者 — 狀態訊息輪替 DOM 元素
const formOwnerStatusRotation = reg('form', 'form-owner-status-rotation');
const statusRotationEnabled = reg('input', 'status-rotation-enabled');
statusRotationEnabled.type = 'checkbox';
const statusRotationInterval = reg('input', 'status-rotation-interval');
statusRotationInterval.type = 'number';
const statusRotationOnlineStatus = reg('select', 'status-rotation-online-status');
const btnAddStatusItem = reg('button', 'btn-add-status-item');
const statusRotationItemsList = reg('div', 'status-rotation-items-list');
const btnSaveStatusRotation = reg('button', 'btn-save-status-rotation');
btnSaveStatusRotation.innerHTML = '<span>儲存設定</span>';
const btnResetStatusRotation = reg('button', 'btn-reset-status-rotation');
formOwnerStatusRotation.appendChild(statusRotationEnabled);
formOwnerStatusRotation.appendChild(statusRotationInterval);
formOwnerStatusRotation.appendChild(statusRotationOnlineStatus);
formOwnerStatusRotation.appendChild(statusRotationItemsList);
formOwnerStatusRotation.appendChild(btnSaveStatusRotation);

reg('div', 'personal-playlist-empty');
reg('div', 'personal-playlist-editor');
const formUpdateMeta = reg('form', 'form-update-personal-playlist');
const inputEditName = reg('input', 'input-edit-playlist-name');
const selectEditPublic = reg('select', 'select-edit-playlist-public');
const btnSaveMeta = reg('button', 'btn-save-playlist-meta');
btnSaveMeta.innerHTML = '<span>💾 儲存歌單設定</span>';
formUpdateMeta.appendChild(inputEditName);
formUpdateMeta.appendChild(selectEditPublic);
formUpdateMeta.appendChild(btnSaveMeta);
formUpdateMeta.querySelectorAll = () => [inputEditName, selectEditPublic];

reg('span', 'personal-share-code-value');
reg('span', 'personal-playlist-vis-badge');
reg('span', 'personal-track-count-badge');
const personalTracksList = reg('div', 'personal-tracks-list');
const personalTracksPagination = reg('nav', 'personal-tracks-pagination');
personalTracksPagination.hidden = true;
reg('div', 'personal-saved-list');
const inputFilterTracks = reg('input', 'input-filter-playlist-tracks');

const formAddTrack = reg('form', 'form-add-playlist-track');
const inputAddTrack = reg('input', 'input-add-playlist-track');
const btnAddTrack = reg('button', 'btn-add-playlist-track');
btnAddTrack.innerHTML = '<span>➕ 新增歌曲</span>';
formAddTrack.appendChild(inputAddTrack);
formAddTrack.appendChild(btnAddTrack);
const addStatusBox = reg('div', 'playlist-add-status');
addStatusBox.hidden = true;

const tabPersonal = new FakeElement('div', 'tab-personal');
tabPersonal.classList.add('tab-pane');
const tabOwner = new FakeElement('div', 'tab-owner');
tabOwner.classList.add('tab-pane');

const docListeners = {};
let promptQueue = [];
global.document = {
  body: new FakeElement('body', ''),
  getElementById: (id) => byId.get(id) || null,
  querySelector: () => null,
  querySelectorAll: (sel) => {
    if (sel === '.tab-pane') return [tabPersonal, tabOwner];
    return [];
  },
  createElement: (tag) => new FakeElement(tag),
  createDocumentFragment: () => new FakeElement('#fragment'),
  addEventListener: (type, fn) => {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
};
global.window = {
  location: { pathname: '/panel', hash: '#personal' },
  scrollTo: () => {},
  addEventListener: () => {},
  prompt: () => (promptQueue.length > 0 ? promptQueue.shift() : null),
};
global.history = { replaceState: () => {} };
global.navigator = { clipboard: { writeText: async () => {} } };
global.Event = class FakeEvent {
  constructor(type, opts = {}) { this.type = type; Object.assign(this, opts); }
};

let playlistState = {
  name: '原始歌單',
  is_public: false,
  share_code: 'ABC123',
  tracks: [],
};
let statusRotationState = {
  enabled: true,
  interval: 30,
  online_status: 'online',
  items: [
    { type: 'playing', text: '第一則狀態' },
    { type: 'listening', text: '第二則狀態' },
    { type: 'watching', text: '第三則狀態' },
  ],
};
let pendingAddResolve = null;
const fetchCalls = [];

global.fetch = (url, opts = {}) => {
  fetchCalls.push({ url, method: opts.method || 'GET', body: opts.body || null });
  if (url === '/api/panel/user/playlist' && (!opts.method || opts.method === 'GET')) {
    return Promise.resolve({
      ok: true,
      json: async () => ({ status: 'ok', playlist: JSON.parse(JSON.stringify(playlistState)), saved_playlists: [], max_tracks: 500 }),
    });
  }
  if (url === '/api/panel/user/playlist/add-track') {
    return new Promise((resolve) => {
      pendingAddResolve = (newPlaylist) => resolve({
        ok: true,
        json: async () => ({ status: 'ok', message: '已加入測試歌曲', playlist: newPlaylist }),
      });
    });
  }
  if (url === '/api/panel/user/playlist' && opts.method === 'PUT') {
    const body = JSON.parse(opts.body);
    playlistState = { ...playlistState, name: body.name, is_public: body.is_public };
    return Promise.resolve({
      ok: true,
      json: async () => ({ status: 'ok', message: '歌單設定已儲存！', playlist: JSON.parse(JSON.stringify(playlistState)) }),
    });
  }
  if (url === '/api/panel/owner/status-rotation' && (!opts.method || opts.method === 'GET')) {
    return Promise.resolve({
      ok: true,
      json: async () => ({ status: 'ok', max_items: 20, settings: JSON.parse(JSON.stringify(statusRotationState)) }),
    });
  }
  if (url === '/api/panel/owner/status-rotation' && opts.method === 'POST') {
    const body = JSON.parse(opts.body || '{}');
    statusRotationState = {
      enabled: Boolean(body.enabled),
      interval: Number(body.interval || 30),
      online_status: String(body.online_status || 'online'),
      items: JSON.parse(JSON.stringify(body.items || [])),
    };
    return Promise.resolve({
      ok: true,
      json: async () => ({ status: 'ok', message: '機器人狀態訊息輪替設定已儲存！', settings: JSON.parse(JSON.stringify(statusRotationState)) }),
    });
  }
  if (url.startsWith('/api/panel/owner/')) {
    return Promise.resolve({ ok: false, status: 403, json: async () => ({ status: 'error' }) });
  }
  return Promise.resolve({ ok: true, json: async () => ({ status: 'ok' }) });
};

const src = fs.readFileSync(process.argv[1], 'utf-8');
eval(src);

async function run() {
  for (const fn of (docListeners.DOMContentLoaded || [])) fn();
  await new Promise((r) => setTimeout(r, 20));

  assert.strictEqual(inputEditName.value, '原始歌單');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '初始載入不可顯示未儲存提示列');

  // 1. 僅輸入篩選關鍵字不可觸發未儲存提示列
  inputFilterTracks.value = '搜尋關鍵字';
  inputFilterTracks.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '歌單搜尋篩選不可觸發未儲存提示列');

  // 2. 修改歌單名稱應立即跳出未儲存提示列，點擊重設則還原並收起；切換公開權限亦然
  inputEditName.value = '改名後歌單';
  inputEditName.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true, '修改歌單名稱後應跳出未儲存提示列');
  assert.strictEqual(unsavedBar.getAttribute('aria-hidden'), 'false');

  btnUnsavedReset.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(inputEditName.value, '原始歌單');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '重設後應收起未儲存提示列');

  selectEditPublic.value = '1';
  selectEditPublic.dispatchEvent({ type: 'change', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true, '切換公開權限後應跳出未儲存提示列');
  btnUnsavedReset.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(selectEditPublic.value, '0');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);

  // 3. 修改歌單設定為未儲存狀態後，測試 IME 安全 Enter 送出與「新增中...」提示
  inputEditName.value = '保留未儲存名稱';
  inputEditName.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);

  inputAddTrack.value = '周杰倫 晴天';
  const beforeCalls = fetchCalls.length;
  inputAddTrack.dispatchEvent({ type: 'keydown', key: 'Enter', isComposing: true, keyCode: 229 });
  assert.strictEqual(fetchCalls.length, beforeCalls, 'IME 組字期間按下 Enter 不可送出表單');

  const enterEv = { type: 'keydown', key: 'Enter', isComposing: false, keyCode: 13 };
  inputAddTrack.dispatchEvent(enterEv);
  assert.strictEqual(enterEv.defaultPrevented, true, '非組字 Enter 應阻止預設重複送出');
  assert.strictEqual(fetchCalls.filter((c) => c.url === '/api/panel/user/playlist/add-track').length, 1);

  // 等待 API 回應期間，必須顯示「新增中...」Loading Toast、狀態區域與禁用按鈕
  assert.strictEqual(addStatusBox.hidden, false, '請求期間必須顯示新增中狀態列');
  assert.strictEqual(btnAddTrack.disabled, true, '請求期間必須禁用送出按鈕防連點');
  assert.ok(btnAddTrack.innerHTML.includes('新增中...'), '按鈕文字應顯示新增中...');
  const loadingToasts = toastContainer.children.filter((t) => t.classList.contains('is-loading'));
  assert.strictEqual(loadingToasts.length, 1, '成功提示跳出前必須先顯示新增中 Toast');
  assert.ok(loadingToasts[0].children[1].textContent.includes('新增中...'));

  // 完成請求：移除新增中 Toast、跳出成功 Toast、且保留先前尚未儲存的歌單名稱修改
  pendingAddResolve({
    ...playlistState,
    tracks: [{ title: '晴天', url: 'https://youtu.be/test', duration: 269000 }],
  });
  await new Promise((r) => setTimeout(r, 20));

  assert.strictEqual(addStatusBox.hidden, true, '完成後應隱藏新增中狀態列');
  assert.strictEqual(btnAddTrack.disabled, false, '完成後應恢復按鈕可用狀態');
  assert.strictEqual(inputAddTrack.value, '', '成功新增後應清空輸入框');
  assert.strictEqual(
    toastContainer.children.filter((t) => t.classList.contains('is-loading')).length,
    0,
    '完成後應移除新增中 Toast'
  );
  assert.ok(
    toastContainer.children.some((t) => t.classList.contains('success')),
    '完成後應顯示成功 Toast'
  );
  assert.strictEqual(inputEditName.value, '保留未儲存名稱', '新增歌曲重繪時不可覆寫尚未儲存的歌單名稱');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true, '尚未儲存的歌單名稱提示列應維持顯示');

  // 4. 點擊底部懸浮列「儲存設定」應送出 PUT 並於成功後收起提示列
  btnUnsavedSave.dispatchEvent({ type: 'click' });
  await new Promise((r) => setTimeout(r, 20));
  const putCalls = fetchCalls.filter((c) => c.url === '/api/panel/user/playlist' && c.method === 'PUT');
  assert.strictEqual(putCalls.length, 1);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '儲存成功後應收起未儲存提示列');

  // 5. 驗證每頁顯示 10 首與分頁按鈕列（25 首 -> 3 頁；201 首 -> 21 頁且按鈕數量受控）
  inputFilterTracks.value = '';
  const tracks25 = Array.from({ length: 25 }, (_, i) => ({
    title: `Track ${String(i + 1).padStart(2, '0')}`,
    author: `Artist ${i + 1}`,
    length: 180000 + i * 1000,
    uri: `https://youtu.be/t${i + 1}`,
  }));
  playlistState = { ...playlistState, tracks: tracks25 };
  btnDropdownPersonal.dispatchEvent({ type: 'click' });
  await new Promise((r) => setTimeout(r, 20));

  assert.strictEqual(personalTracksPagination.hidden, false);
  const countRenderedRows = () => (personalTracksList.innerHTML.match(/class="personal-track-row"/g) || []).length;
  const pageLabels = () => personalTracksPagination.children.map((c) => c.textContent);
  const findPageBtn = (label) => personalTracksPagination.children.find((c) => c.tagName === 'BUTTON' && c.textContent === String(label));

  assert.strictEqual(countRenderedRows(), 10, '第 1 頁應精準顯示 10 首歌曲');
  assert.ok(personalTracksList.innerHTML.includes('#1</span>'));
  assert.ok(personalTracksList.innerHTML.includes('#10</span>'));
  assert.ok(!personalTracksList.innerHTML.includes('#11</span>'));
  assert.deepStrictEqual(pageLabels(), ['上一頁', '1', '2', '3', '下一頁']);
  assert.strictEqual(findPageBtn('回到第一頁'), undefined);
  assert.strictEqual(findPageBtn('上一頁').disabled, true);
  assert.strictEqual(findPageBtn('1').classList.contains('active'), true);
  assert.strictEqual(findPageBtn('下一頁').disabled, false);

  // 點擊「下一頁」切至第 2 頁
  findPageBtn('下一頁').dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(countRenderedRows(), 10, '第 2 頁應顯示 10 首歌曲 (#11~#20)');
  assert.ok(personalTracksList.innerHTML.includes('#11</span>'));
  assert.ok(personalTracksList.innerHTML.includes('#20</span>'));
  assert.strictEqual(findPageBtn('2').classList.contains('active'), true);
  assert.strictEqual(findPageBtn('上一頁').disabled, false);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '翻頁不可觸發未儲存提示列');

  // 點擊「3」切至最後一頁
  findPageBtn('3').dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(countRenderedRows(), 5, '第 3 頁應顯示剩餘 5 首歌曲 (#21~#25)');
  assert.ok(personalTracksList.innerHTML.includes('#21</span>'));
  assert.ok(personalTracksList.innerHTML.includes('#25</span>'));
  assert.strictEqual(findPageBtn('下一頁').disabled, true);

  // 點擊「上一頁」回到第 2 頁，再點擊「1」回到第 1 頁
  findPageBtn('上一頁').dispatchEvent({ type: 'click', bubbles: true });
  assert.ok(personalTracksList.innerHTML.includes('#11</span>'));
  findPageBtn('1').dispatchEvent({ type: 'click', bubbles: true });
  assert.ok(personalTracksList.innerHTML.includes('#1</span>'));

  // 201 首（21 頁）時控制最大按鈕數量（頁碼槽位最多 7 個，總按鈕不超過 9 顆）
  const tracks201 = Array.from({ length: 201 }, (_, i) => ({
    title: `Track ${String(i + 1).padStart(3, '0')}`,
    author: `Artist ${i + 1}`,
    length: 180000,
    uri: `https://youtu.be/m${i + 1}`,
  }));
  playlistState = { ...playlistState, tracks: tracks201 };
  btnDropdownPersonal.dispatchEvent({ type: 'click' });
  await new Promise((r) => setTimeout(r, 20));
  assert.deepStrictEqual(pageLabels(), ['上一頁', '1', '2', '3', '4', '5', '…', '21', '下一頁']);
  assert.ok(personalTracksPagination.children.filter((c) => c.tagName === 'BUTTON').length <= 9);

  // 逐步翻頁至第 10 頁檢查雙側省略與上限控制
  for (const p of ['5', '6', '7', '8', '9', '10']) {
    findPageBtn(p).dispatchEvent({ type: 'click', bubbles: true });
  }
  assert.deepStrictEqual(pageLabels(), ['上一頁', '1', '…', '9', '10', '11', '…', '21', '下一頁']);
  assert.ok(personalTracksPagination.children.filter((c) => c.tagName === 'BUTTON').length <= 9);
  assert.ok(personalTracksList.innerHTML.includes('#91</span>'));
  assert.ok(personalTracksList.innerHTML.includes('#100</span>'));

  // 點擊末頁「21」檢查末頁視窗與「下一頁」禁用狀態
  findPageBtn('21').dispatchEvent({ type: 'click', bubbles: true });
  assert.deepStrictEqual(pageLabels(), ['上一頁', '1', '…', '17', '18', '19', '20', '21', '下一頁']);
  assert.strictEqual(countRenderedRows(), 1, '第 21 頁應僅顯示第 #201 首');
  assert.ok(personalTracksList.innerHTML.includes('#201</span>'));
  assert.strictEqual(findPageBtn('下一頁').disabled, true);

  // 搜尋篩選後應自動回到第 1 頁且保留原始序號 (#015 -> #15)
  inputFilterTracks.value = 'Track 015';
  inputFilterTracks.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(countRenderedRows(), 1);
  assert.ok(personalTracksList.innerHTML.includes('#15</span>'));
  assert.deepStrictEqual(pageLabels(), ['上一頁', '1', '下一頁']);

  // 6. 切換至擁有者狀態訊息輪替設定，驗證拖曳／上移／下移／指定編號排序與未儲存提示列
  btnDropdownOwner.dispatchEvent({ type: 'click' });
  await new Promise((r) => setTimeout(r, 30));

  const getStatusRows = () => statusRotationItemsList.children;
  const getStatusOrderTexts = () => getStatusRows().map((r) => r._statusRefs.textInput.value);
  const getStatusIndexLabels = () => getStatusRows().map((r) => r._statusRefs.idxSpan.textContent);

  assert.strictEqual(getStatusRows().length, 3);
  assert.deepStrictEqual(getStatusOrderTexts(), ['第一則狀態', '第二則狀態', '第三則狀態']);
  assert.deepStrictEqual(getStatusIndexLabels(), ['#1', '#2', '#3']);
  assert.strictEqual(getStatusRows()[0].getAttribute('draggable'), 'true');
  assert.strictEqual(getStatusRows()[0].children[0].className, 'status-item-drag-handle');
  assert.strictEqual(getStatusRows()[0]._statusRefs.upBtn.disabled, true);
  assert.strictEqual(getStatusRows()[0]._statusRefs.downBtn.disabled, false);
  assert.strictEqual(getStatusRows()[0]._statusRefs.moveBtn.disabled, false);
  assert.strictEqual(getStatusRows()[2]._statusRefs.upBtn.disabled, false);
  assert.strictEqual(getStatusRows()[2]._statusRefs.downBtn.disabled, true);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);

  // 輸入框 mousedown 應暫停列拖曳，mouseup 後恢復
  getStatusRows()[0]._statusRefs.textInput.dispatchEvent({ type: 'mousedown' });
  assert.strictEqual(getStatusRows()[0].getAttribute('draggable'), 'false');
  getStatusRows()[0]._statusRefs.textInput.dispatchEvent({ type: 'mouseup' });
  assert.strictEqual(getStatusRows()[0].getAttribute('draggable'), 'true');

  // 修改第一則文字（尚未儲存），再點擊下移應保留修改並跳出未儲存提示列
  getStatusRows()[0]._statusRefs.textInput.value = '第一則已編輯';
  getStatusRows()[0]._statusRefs.textInput.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);

  getStatusRows()[0]._statusRefs.downBtn.dispatchEvent({ type: 'click' });
  assert.deepStrictEqual(getStatusOrderTexts(), ['第二則狀態', '第一則已編輯', '第三則狀態']);
  assert.deepStrictEqual(getStatusIndexLabels(), ['#1', '#2', '#3']);
  assert.strictEqual(getStatusRows()[0]._statusRefs.upBtn.disabled, true);
  assert.strictEqual(getStatusRows()[1]._statusRefs.upBtn.disabled, false);
  assert.strictEqual(getStatusRows()[1]._statusRefs.downBtn.disabled, false);
  assert.strictEqual(getStatusRows()[2]._statusRefs.downBtn.disabled, true);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);

  // 點擊上移恢復順序，再點擊重設確認還原至已儲存快照
  getStatusRows()[1]._statusRefs.upBtn.dispatchEvent({ type: 'click' });
  assert.deepStrictEqual(getStatusOrderTexts(), ['第一則已編輯', '第二則狀態', '第三則狀態']);
  btnUnsavedReset.dispatchEvent({ type: 'click' });
  assert.deepStrictEqual(getStatusOrderTexts(), ['第一則狀態', '第二則狀態', '第三則狀態']);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);

  // 指定編號排序：無效編號不移動；有效編號「3」將第 1 則移至第 3 則
  promptQueue.push('99');
  getStatusRows()[0]._statusRefs.moveBtn.dispatchEvent({ type: 'click' });
  assert.deepStrictEqual(getStatusOrderTexts(), ['第一則狀態', '第二則狀態', '第三則狀態']);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);

  promptQueue.push('3');
  getStatusRows()[0]._statusRefs.moveBtn.dispatchEvent({ type: 'click' });
  assert.deepStrictEqual(getStatusOrderTexts(), ['第二則狀態', '第三則狀態', '第一則狀態']);
  assert.deepStrictEqual(getStatusIndexLabels(), ['#1', '#2', '#3']);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);

  // HTML5 拖曳排序：將第 3 則拖曳放至第 2 則位置 -> ['第二則狀態', '第一則狀態', '第三則狀態']
  const dragRow = getStatusRows()[2];
  const targetRow = getStatusRows()[1];
  dragRow.dispatchEvent({ type: 'dragstart', dataTransfer: { effectAllowed: '' } });
  assert.strictEqual(dragRow.classList.contains('is-dragging'), true);
  targetRow.dispatchEvent({ type: 'dragover' });
  assert.strictEqual(targetRow.classList.contains('drag-over'), true);
  targetRow.dispatchEvent({ type: 'drop' });
  dragRow.dispatchEvent({ type: 'dragend' });
  assert.deepStrictEqual(getStatusOrderTexts(), ['第二則狀態', '第一則狀態', '第三則狀態']);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);

  // 透過底部懸浮提示列「儲存設定」，確認以新順序送出 POST 並收起提示列
  btnUnsavedSave.dispatchEvent({ type: 'click' });
  await new Promise((r) => setTimeout(r, 30));
  const statusPosts = fetchCalls.filter((c) => c.url === '/api/panel/owner/status-rotation' && c.method === 'POST');
  assert.strictEqual(statusPosts.length, 1);
  assert.deepStrictEqual(
    JSON.parse(statusPosts[0].body).items,
    [
      { type: 'listening', text: '第二則狀態' },
      { type: 'playing', text: '第一則狀態' },
      { type: 'watching', text: '第三則狀態' },
    ]
  );
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false);

  // 新增第 4 則後，原第 3 則的下移按鈕應即時解除停用
  btnAddStatusItem.dispatchEvent({ type: 'click' });
  assert.strictEqual(getStatusRows().length, 4);
  assert.strictEqual(getStatusRows()[2]._statusRefs.downBtn.disabled, false);
  assert.strictEqual(getStatusRows()[3]._statusRefs.downBtn.disabled, true);
  assert.strictEqual(getStatusRows()[3]._statusRefs.moveBtn.disabled, false);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);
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
    )
    assert proc.returncode == 0, f'Node.js panel.js test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}'


def test_login_redirect_from_multiple_entry_points():
    """驗證從不同入口登入 Discord 帳號皆正確導回原入口，且嚴防 Open Redirect。"""
    import io
    import json
    import urllib.parse
    from unittest.mock import patch
    import cogs.panel_bp as panel_bp_mod

    client = app.test_client()

    # 1. 各公開頁面與控制面板頂部「登入」按鈕不可寫死跳轉 /panel，皆應帶入當前頁面路徑作為 ?next=
    for path in ['/', '/docs', '/commit', '/terms', '/privacy', '/panel']:
        res = client.get(path)
        assert res.status_code == 200
        html = res.data.decode('utf-8')
        assert "window.location.href='/panel'" not in html
        assert "window.location.href='/login?next='" in html

    # /profile 與 /support 未登入頁也應帶出明確的 next 目標
    res_prof = client.get('/profile')
    assert res_prof.status_code == 200
    assert '/login?next=/profile' in res_prof.data.decode('utf-8')

    res_sup = client.get('/support?category=profile')
    assert res_sup.status_code == 200
    sup_html = res_sup.data.decode('utf-8')
    assert '/login?next=%2Fsupport%3Fcategory%3Dprofile' in sup_html or '/login?next=/support%3Fcategory%3Dprofile' in sup_html

    # /panel 未登入主按鈕應於點擊時附上完整 pathname + search + hash
    panel_html = client.get('/panel').data.decode('utf-8')
    assert "this.href='/login?next='" in panel_html

    # 2. 各站內入口透過 /login?next=... 發起登入，Session 紀錄並由 dev-login 正確導回原頁（含 hash 與 query）
    entry_targets = [
        '/profile',
        '/support?category=profile',
        '/docs',
        '/',
        '/panel/guild',
        '/panel/personal#profile',
        '/panel/personal#playlist',
        '/panel/owner#profile-auth',
        '/panel#personal',
        '/panel#owner',
        '/panel#guild-222222222222222222',
        '/panel/guild#guild-222222222222222222/reaction-roles',
    ]
    for target in entry_targets:
        c = app.test_client()
        encoded_next = urllib.parse.quote(target, safe='')
        res_login = c.get(f'/login?next={encoded_next}')
        assert res_login.status_code == 302
        with c.session_transaction() as sess:
            assert sess.get('login_next') == target

        res_dev = c.get('/api/auth/dev-login?role=admin')
        assert res_dev.status_code == 302
        loc = res_dev.headers.get('Location', '')
        assert loc.endswith(target) or loc == target

    # 3. 驗證真實 OAuth callback (/api/auth) 在完成交換後導回來源頁 /panel#personal
    orig_secret = panel_bp_mod.DISCORD_CLIENT_SECRET
    panel_bp_mod.DISCORD_CLIENT_SECRET = 'test_client_secret'
    try:
        oauth_client = app.test_client()
        target_hash = '/panel#personal'
        res_start = oauth_client.get('/login?next=' + urllib.parse.quote(target_hash, safe=''))
        assert res_start.status_code == 302
        with oauth_client.session_transaction() as sess:
            oauth_state = sess.get('oauth_state')
            assert sess.get('login_next') == target_hash

        class _FakeResp:
            def __init__(self, payload):
                self._raw = json.dumps(payload).encode('utf-8')
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self._raw

        def _fake_urlopen(req, timeout=15):
            url = req.full_url if hasattr(req, 'full_url') else str(req)
            if 'oauth2/token' in url:
                return _FakeResp({'access_token': 'fake_token'})
            if 'users/@me/guilds' in url:
                return _FakeResp([{'id': '222222222222222222', 'name': 'Test Guild', 'permissions': 32, 'owner': False}])
            if 'users/@me' in url:
                return _FakeResp({'id': '888888888888888888', 'username': 'tester', 'global_name': 'Tester'})
            raise AssertionError(f'Unexpected URL: {url}')

        with patch('urllib.request.urlopen', side_effect=_fake_urlopen):
            res_cb = oauth_client.get(f'/api/auth?code=fake_code&state={oauth_state}')
        assert res_cb.status_code == 302
        cb_loc = res_cb.headers.get('Location', '')
        assert cb_loc.endswith('/panel#personal') or cb_loc == '/panel#personal'
        with oauth_client.session_transaction() as sess:
            assert 'login_next' not in sess
            assert 'oauth_state' not in sess
    finally:
        panel_bp_mod.DISCORD_CLIENT_SECRET = orig_secret

    # 4. 驗證未帶 ?next= 時可由同源 Referer 推導來源頁
    ref_client = app.test_client()
    res_ref = ref_client.get('/login', headers={'Referer': 'http://localhost/docs'})
    assert res_ref.status_code == 302
    with ref_client.session_transaction() as sess:
        assert sess.get('login_next') == '/docs'

    # 5. 嚴防 Open Redirect 與登入迴圈：外部網域、協定相對路徑、偽協議與 auth 端點皆退回 /panel
    malicious_targets = [
        'https://evil.example.com/phish',
        '//evil.example.com/steal',
        '/\\evil.example.com',
        'javascript:alert(1)',
        '/logout',
        '/api/auth',
        '/login',
    ]
    for bad in malicious_targets:
        c_bad = app.test_client()
        c_bad.get('/login?next=' + urllib.parse.quote(bad, safe=''))
        with c_bad.session_transaction() as sess:
            assert sess.get('login_next') == '/panel'
        res_bad_dev = c_bad.get('/api/auth/dev-login?role=admin')
        assert res_bad_dev.status_code == 302
        assert res_bad_dev.headers.get('Location', '').endswith('/panel')


def test_status_rotation_db_and_cog_logic():
    """驗證狀態訊息輪替的 SQLite 讀寫、模板變數替換、Activity 建構與 General Cog 輪替邏輯。"""
    import os
    import shutil
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    import cogs.database as db
    from cogs.general import (
        General,
        build_discord_activity,
        format_status_template,
        resolve_discord_status,
    )

    def _run_coro(coro):
        try:
            while True:
                yielded = coro.send(None)
                if yielded is not None:
                    raise RuntimeError(f'測試 coroutine 意外等待非同步物件: {yielded!r}')
        except StopIteration as exc:
            return exc.value

    tmpdir = tempfile.mkdtemp()
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_status_rotation.db')
        db._db_initialized = False
        db._wal_initialized = False

        # 1. 預設狀態讀取
        defaults = db.get_bot_status_rotation_settings()
        assert defaults['enabled'] is True
        assert defaults['interval'] == 30
        assert defaults['online_status'] == 'online'
        assert defaults['items'] == db.DEFAULT_STATUS_ROTATION_ITEMS

        # 2. 儲存自訂狀態與邊界夾限
        saved = db.save_bot_status_rotation_settings({
            'enabled': True,
            'interval': 5,  # 低於 10 應夾限為 10
            'online_status': 'dnd',
            'items': [
                {'type': 'watching', 'text': '測試 {guilds} 伺服器 / {users} 成員'},
                {'type': 'custom', 'text': '指令 {commands} 個 | {latency}ms'},
                {'type': 'invalid_type', 'text': '  空白項目不會影響合法項目  '},
                {'type': 'playing', 'text': '   '},  # 空字串應被過濾
            ],
        })
        assert saved['enabled'] is True
        assert saved['interval'] == 10
        assert saved['online_status'] == 'dnd'
        assert len(saved['items']) == 3
        assert saved['items'][0] == {'type': 'watching', 'text': '測試 {guilds} 伺服器 / {users} 成員'}
        assert saved['items'][1] == {'type': 'custom', 'text': '指令 {commands} 個 | {latency}ms'}
        assert saved['items'][2] == {'type': 'playing', 'text': '空白項目不會影響合法項目'}

        # 3. 上限與重設預設驗證
        too_many = [{'type': 'playing', 'text': f'item {i}'} for i in range(30)]
        capped = db.save_bot_status_rotation_settings({
            'enabled': False,
            'interval': 999,  # 高於 600 應夾限為 600
            'online_status': 'unknown',  # 應退回 online
            'items': too_many,
        })
        assert capped['enabled'] is False
        assert capped['interval'] == 600
        assert capped['online_status'] == 'online'
        assert len(capped['items']) == db.STATUS_ROTATION_MAX_ITEMS

        reset_res = db.save_bot_status_rotation_settings({'reset_to_default': True})
        assert reset_res['items'] == db.DEFAULT_STATUS_ROTATION_ITEMS

        # 4. 動態變數與 Activity / Status 建構測試
        fake_tree = SimpleNamespace(get_commands=lambda: [1, 2, 3, 4])
        fake_guilds = [
            SimpleNamespace(member_count=120, members=[]),
            SimpleNamespace(member_count=None, members=[1, 2, 3]),
        ]
        fake_bot = SimpleNamespace(
            guilds=fake_guilds,
            tree=fake_tree,
            latency=0.042,
            is_closed=lambda: False,
            is_ready=lambda: True,
            loop=None,
            change_presence=AsyncMock(),
        )
        rendered = format_status_template(
            '服務 {guilds} 群 / {users} 人 / {commands} 指令 / {latency}ms / {unknown}',
            fake_bot,
        )
        assert rendered == '服務 2 群 / 123 人 / 4 指令 / 42ms / {unknown}'

        assert isinstance(build_discord_activity('playing', 'abc'), discord.Game)
        assert build_discord_activity('listening', 'abc').type == discord.ActivityType.listening
        assert build_discord_activity('watching', 'abc').type == discord.ActivityType.watching
        assert build_discord_activity('competing', 'abc').type == discord.ActivityType.competing
        assert isinstance(build_discord_activity('custom', 'abc'), discord.CustomActivity)
        assert resolve_discord_status('idle') == discord.Status.idle
        assert resolve_discord_status('dnd') == discord.Status.dnd
        assert resolve_discord_status('invisible') == discord.Status.invisible
        assert resolve_discord_status('invalid') == discord.Status.online

        # 5. General Cog 依序輪替與停用清除測試
        db.save_bot_status_rotation_settings({
            'enabled': True,
            'interval': 45,
            'online_status': 'idle',
            'items': [
                {'type': 'playing', 'text': '第一則 {guilds}'},
                {'type': 'listening', 'text': '第二則 {users}'},
            ],
        })
        cog = General(fake_bot)
        assert cog._status_rotation_loop.seconds == 45

        async def _run_rotations():
            ok1 = await cog.apply_next_status()
            ok2 = await cog.apply_next_status()
            ok3 = await cog.apply_next_status()
            return ok1, ok2, ok3

        r1, r2, r3 = _run_coro(_run_rotations())
        assert (r1, r2, r3) == (True, True, True)
        assert fake_bot.change_presence.await_count == 3

        calls = fake_bot.change_presence.await_args_list
        assert calls[0].kwargs['status'] == discord.Status.idle
        assert isinstance(calls[0].kwargs['activity'], discord.Game)
        assert calls[0].kwargs['activity'].name == '第一則 2'
        assert calls[1].kwargs['activity'].type == discord.ActivityType.listening
        assert calls[1].kwargs['activity'].name == '第二則 123'
        assert calls[2].kwargs['activity'].name == '第一則 2'

        # 停用狀態輪替並 reload_settings 後應清除 activity
        db.save_bot_status_rotation_settings({
            'enabled': False,
            'interval': 30,
            'online_status': 'dnd',
            'items': [{'type': 'playing', 'text': '不會顯示'}],
        })
        cog.reload_settings()
        assert cog._status_rotation_loop.seconds == 30
        ok_disabled = _run_coro(cog.apply_next_status())
        assert ok_disabled is True
        last_call = fake_bot.change_presence.await_args_list[-1]
        assert last_call.kwargs['status'] == discord.Status.dnd
        assert last_call.kwargs['activity'] is None

        # 尚未就緒時不可發送 presence 更新
        fake_bot.is_ready = lambda: False
        assert _run_coro(cog.apply_next_status()) is False
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_status_rotation_owner_api_and_ui():
    """驗證狀態訊息輪替的擁有者 API 權限隔離、CRUD/重設與控制面板 HTML 結構。"""
    import os
    import shutil
    import tempfile
    from unittest.mock import MagicMock
    import cogs.database as db

    tmpdir = tempfile.mkdtemp()
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_bot = app.config.get('BOT')
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_panel_status_rotation.db')
        db._db_initialized = False
        db._wal_initialized = False

        fake_general_cog = MagicMock()
        fake_bot = MagicMock()
        fake_bot.get_cog.return_value = fake_general_cog
        app.config['BOT'] = fake_bot

        # 1. 未登入與一般管理員不可存取
        anon_client = app.test_client()
        assert anon_client.get('/api/panel/owner/status-rotation').status_code == 403
        assert anon_client.post('/api/panel/owner/status-rotation', json={}).status_code == 403

        admin_client = app.test_client()
        admin_client.get('/api/auth/dev-login?role=admin')
        assert admin_client.get('/api/panel/owner/status-rotation').status_code == 403
        assert admin_client.post('/api/panel/owner/status-rotation', json={'enabled': False}).status_code == 403
        admin_html = admin_client.get('/panel').data.decode('utf-8')
        assert 'owner-sub-status-rotation' not in admin_html

        # 2. 擁有者可讀取介面與設定
        owner_client = app.test_client()
        owner_client.get('/api/auth/dev-login?role=owner')
        owner_html = owner_client.get('/panel').data.decode('utf-8')
        assert 'owner-sub-status-rotation' in owner_html
        assert 'form-owner-status-rotation' in owner_html
        assert 'status-rotation-items-list' in owner_html
        assert 'btn-add-status-item' in owner_html
        assert 'btn-reset-status-rotation' in owner_html
        assert '<option value="mobile">' in owner_html
        for token in ('{command_uses}', '{songs_played}', '{uptime}', '{daily_checkins}'):
            assert token in owner_html

        res_get = owner_client.get('/api/panel/owner/status-rotation')
        assert res_get.status_code == 200
        data_get = res_get.get_json()
        assert data_get['status'] == 'ok'
        assert data_get['max_items'] == db.STATUS_ROTATION_MAX_ITEMS
        assert data_get['settings']['interval'] == 30
        assert len(data_get['settings']['items']) == len(db.DEFAULT_STATUS_ROTATION_ITEMS)

        # 3. 空清單防呆校驗
        res_empty = owner_client.post(
            '/api/panel/owner/status-rotation',
            json={'enabled': True, 'interval': 30, 'online_status': 'online', 'items': [{'type': 'playing', 'text': '   '}]},
        )
        assert res_empty.status_code == 400

        # 4. 儲存自訂清單並確認觸發 General Cog 同步
        res_save = owner_client.post(
            '/api/panel/owner/status-rotation',
            json={
                'enabled': True,
                'interval': 25,
                'online_status': 'idle',
                'items': [
                    {'type': 'listening', 'text': '音樂模式 {guilds}'},
                    {'type': 'custom', 'text': '自訂狀態測試'},
                ],
            },
        )
        assert res_save.status_code == 200
        saved = res_save.get_json()['settings']
        assert saved['interval'] == 25
        assert saved['online_status'] == 'idle'
        assert saved['items'] == [
            {'type': 'listening', 'text': '音樂模式 {guilds}'},
            {'type': 'custom', 'text': '自訂狀態測試'},
        ]
        fake_bot.get_cog.assert_called_with('General')
        assert fake_general_cog.reload_settings.called

        # 5. 重設為預設清單並支援儲存手機上線圖示狀態
        res_mobile = owner_client.post(
            '/api/panel/owner/status-rotation',
            json={
                'enabled': True,
                'interval': 30,
                'online_status': 'mobile',
                'items': [{'type': 'playing', 'text': '運行 {uptime} | 指令 {command_uses}'}],
            },
        )
        assert res_mobile.status_code == 200
        assert res_mobile.get_json()['settings']['online_status'] == 'mobile'

        fake_bot.voice_clients = [object()]
        res_voice_defer = owner_client.post(
            '/api/panel/owner/status-rotation',
            json={
                'enabled': True,
                'interval': 30,
                'online_status': 'online',
                'items': [{'type': 'playing', 'text': '測試語音不中斷'}],
            },
        )
        assert res_voice_defer.status_code == 200
        assert '語音頻道播放中' in res_voice_defer.get_json()['message']
        fake_bot.voice_clients = []

        res_reset = owner_client.post('/api/panel/owner/status-rotation', json={'action': 'reset'})
        assert res_reset.status_code == 200
        reset_settings = res_reset.get_json()['settings']
        assert reset_settings['interval'] == 30
        assert reset_settings['online_status'] == 'online'
        assert reset_settings['items'] == db.DEFAULT_STATUS_ROTATION_ITEMS
    finally:
        app.config['BOT'] = orig_bot
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_status_rotation_metrics_and_mobile_status():
    """驗證指令次數(排除按鈕)、累計播放歌曲、uptime、每日簽到歸零及手機圖示 Gateway 識別。"""
    import datetime
    import os
    import shutil
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    import discord
    import discord.gateway as gw
    import cogs.database as db
    from cogs.general import (
        General,
        format_status_template,
        format_uptime_short,
        install_mobile_status_gateway_patch,
        resolve_discord_status,
    )
    from cogs.music import Music

    def _run_coro(coro):
        try:
            while True:
                yielded = coro.send(None)
                if yielded is not None:
                    raise RuntimeError(f'測試 coroutine 意外等待非同步物件: {yielded!r}')
        except StopIteration as exc:
            return exc.value

    tmpdir = tempfile.mkdtemp()
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_status_metrics_mobile.db')
        db._db_initialized = False
        db._wal_initialized = False

        fake_bot = SimpleNamespace(
            guilds=[],
            tree=SimpleNamespace(get_commands=lambda: []),
            latency=0.025,
            uptime_seconds=90061,  # 1天1小時1分1秒 -> 1天1小時1分
            voice_clients=[],
            ws=None,
            is_closed=lambda: False,
            is_ready=lambda: True,
            loop=None,
            change_presence=AsyncMock(),
        )
        cog = General(fake_bot)

        # 1. {command_uses}：僅計算 application_command，嚴格排除 embed/container 按鈕 (component)、modal 與 autocomplete
        _run_coro(cog.on_app_command_completion(SimpleNamespace(type=discord.InteractionType.application_command)))
        _run_coro(cog.on_app_command_completion(SimpleNamespace(type=discord.InteractionType.application_command)))
        _run_coro(cog.on_app_command_completion(SimpleNamespace(type=discord.InteractionType.component)))
        _run_coro(cog.on_app_command_completion(SimpleNamespace(type=discord.InteractionType.modal_submit)))
        _run_coro(cog.on_app_command_completion(SimpleNamespace(type=discord.InteractionType.autocomplete)))
        _run_coro(cog.on_app_command_completion(None))
        assert db.get_bot_stat('command_uses') == 2

        # 2. {songs_played}：僅於實際開播計算，斷點續播/故障轉移不重複計算
        music_bot = MagicMock()
        music_bot.guilds = []
        music_bot.user = SimpleNamespace(id=999)
        music_cog = Music(music_bot)
        music_cog._sync_panel = AsyncMock()
        music_cog._snapshot_player_state = MagicMock()

        normal_player = SimpleNamespace(guild=SimpleNamespace(id=123), node=None)
        _run_coro(music_cog.on_wavelink_track_start(SimpleNamespace(player=normal_player, track=SimpleNamespace(title='Song A'))))
        _run_coro(music_cog.on_wavelink_track_start(SimpleNamespace(player=normal_player, track=SimpleNamespace(title='Song B'))))
        assert db.get_bot_stat('songs_played') == 2

        # 模擬故障轉移/斷點續播抑制旗標
        normal_player._suppress_next_track_stat = True
        _run_coro(music_cog.on_wavelink_track_start(SimpleNamespace(player=normal_player, track=SimpleNamespace(title='Song B Resume'))))
        assert db.get_bot_stat('songs_played') == 2
        assert normal_player._suppress_next_track_stat is False

        _run_coro(music_cog.on_wavelink_track_start(SimpleNamespace(player=normal_player, track=SimpleNamespace(title='Song C'))))
        assert db.get_bot_stat('songs_played') == 3

        # 3. {daily_checkins}：UTC+8 每日 00:00 歸零驗證
        tz8 = datetime.timezone(datetime.timedelta(hours=8))
        today_midnight_dt = datetime.datetime.now(tz8).replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday_ts = (today_midnight_dt - datetime.timedelta(seconds=10)).timestamp()
        today_early_ts = (today_midnight_dt + datetime.timedelta(seconds=5)).timestamp()
        today_later_ts = (today_midnight_dt + datetime.timedelta(seconds=60)).timestamp()
        today_eval_ts = (today_midnight_dt + datetime.timedelta(hours=23, minutes=59, seconds=59)).timestamp()
        next_midnight_ts = (today_midnight_dt + datetime.timedelta(days=1)).timestamp()

        db.claim_economy_daily(1001, yesterday_ts, 100, 20, 200)
        db.claim_economy_daily(1002, today_early_ts, 100, 20, 200)
        db.claim_economy_daily(1003, today_later_ts, 100, 20, 200)
        assert db.get_daily_checkin_count(today_eval_ts) == 2
        assert db.get_daily_checkin_count(next_midnight_ts) == 0

        # 4. {uptime} 格式化與四種新動態變數整體模板渲染
        assert format_uptime_short(42) == '42秒'
        assert format_uptime_short(60) == '1分'
        assert format_uptime_short(95) == '1分35秒'
        assert format_uptime_short(3600) == '1小時'
        assert format_uptime_short(90061) == '1天1小時1分'
        assert format_uptime_short(None, connected=False) == '離線中'

        rendered = format_status_template(
            '指令 {command_uses} 次 | 播歌 {songs_played} 首 | 上線 {uptime} | 今日簽到 {daily_checkins} 人',
            fake_bot,
        )
        assert rendered == '指令 2 次 | 播歌 3 首 | 上線 1天1小時1分 | 今日簽到 2 人'

        # 5. 手機圖示狀態：resolve_discord_status、IDENTIFY properties['browser']='Discord Android' 與切換重連
        assert resolve_discord_status('mobile') == discord.Status.online
        install_mobile_status_gateway_patch()

        sent_payloads = []

        async def _capture_send(payload, *args, **kwargs):
            sent_payloads.append(payload)

        def _make_fake_ws():
            ws = object.__new__(gw.DiscordWebSocket)
            ws.token = 'fake_token'
            ws.shard_id = None
            ws.shard_count = None
            ws._initial_identify = True
            ws._connection = SimpleNamespace(_activity=None, _status='online', _intents=None)
            ws.call_hooks = AsyncMock()
            ws.send_as_json = _capture_send
            ws.socket = object()
            ws.close = AsyncMock()
            return ws

        db.save_bot_status_rotation_settings({
            'enabled': True,
            'interval': 30,
            'online_status': 'mobile',
            'items': [{'type': 'playing', 'text': '手機上線中'}],
        })
        ws_mobile = _make_fake_ws()
        _run_coro(ws_mobile.identify())
        assert ws_mobile._identify_mobile is True
        assert sent_payloads[-1]['d']['properties']['browser'] == 'Discord Android'
        assert sent_payloads[-1]['d']['properties']['device'] == 'Discord Android'
        assert sent_payloads[-1]['d']['presence']['status'] == 'online'

        db.save_bot_status_rotation_settings({
            'enabled': True,
            'interval': 30,
            'online_status': 'online',
            'items': [{'type': 'playing', 'text': '桌面上線中'}],
        })
        ws_desktop = _make_fake_ws()
        _run_coro(ws_desktop.identify())
        assert ws_desktop._identify_mobile is False
        assert sent_payloads[-1]['d']['properties']['browser'] == 'discord.py'

        # 測試無語音播放時切換回手機模式會觸發 Gateway 重新 IDENTIFY（且關閉碼為 4000 以允許重連）
        cog.status_settings = {'enabled': True, 'interval': 30, 'online_status': 'mobile', 'items': []}
        fake_bot.ws = ws_desktop
        fake_bot.voice_clients = [object()]
        assert _run_coro(cog._maybe_reidentify_for_mobile_toggle()) is False
        assert ws_desktop.close.await_count == 0

        fake_bot.voice_clients = []
        assert _run_coro(cog._maybe_reidentify_for_mobile_toggle()) is True
        ws_desktop.close.assert_awaited_once_with(code=4000)
        assert fake_bot._force_gateway_identify is True
        assert cog._reapply_status_on_ready is True
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_commits_cache_sync_and_failover():
    """驗證託管伺服器在無 .git、過期 .git、ETag 304 與離線降級情境下的 commits_cache 同步機制。"""
    import copy
    import json
    import os
    import shutil
    import ssl
    import tempfile
    import time
    import urllib.error
    from email.message import Message
    from unittest.mock import patch
    import cogs.web_server as ws_mod

    for _ in range(50):
        with ws_mod._commits_cache_lock:
            if not ws_mod._commits_cache.get('refreshing'):
                break
        time.sleep(0.02)

    tmpdir = tempfile.mkdtemp()
    orig_cache_file = ws_mod.COMMITS_CACHE_FILE
    orig_local_fn = ws_mod._fetch_commits_from_local_git
    with ws_mod._commits_cache_lock:
        orig_cache_state = copy.deepcopy(ws_mod._commits_cache)

    def _reset_mem_cache():
        with ws_mod._commits_cache_lock:
            ws_mod._commits_cache.clear()
            ws_mod._commits_cache.update({
                'timestamp': 0.0,
                'remote_timestamp': 0.0,
                'commits': [],
                'limit': 0,
                'remote_commits': [],
                'remote_etag': '',
                'refreshing': False,
                'source': '',
            })

    def _make_gh_item(sha: str, subject: str, iso_date: str):
        return {
            'sha': sha,
            'commit': {
                'message': subject,
                'author': {'name': 'Tester', 'date': iso_date},
            },
        }

    class _FakeHttpResp:
        def __init__(self, payload, etag='', status=200):
            self._raw = json.dumps(payload).encode('utf-8')
            self.status = status
            hdrs = Message()
            if etag:
                hdrs['ETag'] = etag
            self.headers = hdrs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self._raw

    try:
        ws_mod.COMMITS_CACHE_FILE = os.path.join(tmpdir, 'commits_cache.json')
        _reset_mem_cache()

        # 1. 無 .git 的託管伺服器：從 GitHub API 拉取並原子寫入 commits_cache.json，且使用 verified SSLContext 與 ETag
        ws_mod._fetch_commits_from_local_git = lambda limit=10: []
        gh_calls = []

        def _fake_urlopen_stage1(req, timeout=8.0, context=None):
            assert isinstance(context, ssl.SSLContext)
            if_none_match = req.headers.get('If-none-match') or req.headers.get('If-None-Match') or ''
            gh_calls.append({'url': req.full_url, 'etag': if_none_match})
            if len(gh_calls) == 1:
                return _FakeHttpResp(
                    [_make_gh_item('1111111aaaaaaaa', 'feat: initial remote commit', '2026-11-17T01:00:00Z')],
                    etag='W/"etag-v1"',
                )
            if len(gh_calls) == 2:
                assert if_none_match == 'W/"etag-v1"'
                hdrs = Message()
                hdrs['ETag'] = 'W/"etag-v1"'
                raise urllib.error.HTTPError(req.full_url, 304, 'Not Modified', hdrs, None)
            assert if_none_match == 'W/"etag-v1"'
            return _FakeHttpResp(
                [
                    _make_gh_item('2222222bbbbbbbb', 'fix: hosted commits sync', '2026-11-17T03:00:00Z'),
                    _make_gh_item('1111111aaaaaaaa', 'feat: initial remote commit', '2026-11-17T01:00:00Z'),
                ],
                etag='W/"etag-v2"',
            )

        with patch('urllib.request.urlopen', side_effect=_fake_urlopen_stage1):
            commits1 = ws_mod.get_latest_commits(10)
            assert len(commits1) == 1
            assert commits1[0]['full_hash'] == '1111111aaaaaaaa'
            assert os.path.isfile(ws_mod.COMMITS_CACHE_FILE)
            with open(ws_mod.COMMITS_CACHE_FILE, 'r', encoding='utf-8') as f:
                disk_data1 = json.load(f)
            assert disk_data1[0]['full_hash'] == '1111111aaaaaaaa'

            # 模擬 ETag 304 未變更：仍保留快取不報錯
            commits2 = ws_mod.refresh_commits_cache(10)
            assert commits2[0]['full_hash'] == '1111111aaaaaaaa'

            # 模擬 GitHub 有新提交：立即更新記憶體與磁碟 commits_cache.json
            commits3 = ws_mod.refresh_commits_cache(10)
            assert commits3[0]['full_hash'] == '2222222bbbbbbbb'
            with open(ws_mod.COMMITS_CACHE_FILE, 'r', encoding='utf-8') as f:
                disk_data3 = json.load(f)
            assert [c['full_hash'] for c in disk_data3] == ['2222222bbbbbbbb', '1111111aaaaaaaa']

        # 2. 託管端留有過時 .git 時，GitHub 較新提交應勝出，且 GitHub 短暫失敗時不得讓過時 .git 覆寫磁碟快取
        old_local = [
            ws_mod._format_commit_info('1111111aaaaaaaa', '1111111', 'feat: initial remote commit', 'Tester', '2026-11-17 09:00:00', '2026-11-17T01:00:00Z'),
        ]
        ws_mod._fetch_commits_from_local_git = lambda limit=10: old_local
        _reset_mem_cache()

        with patch(
            'urllib.request.urlopen',
            return_value=_FakeHttpResp(
                [
                    _make_gh_item('2222222bbbbbbbb', 'fix: hosted commits sync', '2026-11-17T03:00:00Z'),
                    _make_gh_item('1111111aaaaaaaa', 'feat: initial remote commit', '2026-11-17T01:00:00Z'),
                ],
                etag='W/"etag-v2"',
            ),
        ):
            synced = ws_mod.refresh_commits_cache(10)
            assert synced[0]['full_hash'] == '2222222bbbbbbbb'
            assert ws_mod._commits_cache['source'] == 'github'

        # 模擬重啟後記憶體為空、GitHub 暫時 403、但磁碟 commits_cache.json 已有 2222222bbbbbbbb：不得退回 old_local
        _reset_mem_cache()
        with patch(
            'urllib.request.urlopen',
            side_effect=urllib.error.HTTPError('https://api.github.com', 403, 'rate limit', Message(), None),
        ):
            preserved = ws_mod.refresh_commits_cache(10)
            assert preserved[0]['full_hash'] == '2222222bbbbbbbb'
            assert ws_mod._commits_cache['source'] == 'disk'
            with open(ws_mod.COMMITS_CACHE_FILE, 'r', encoding='utf-8') as f:
                disk_preserved = json.load(f)
            assert disk_preserved[0]['full_hash'] == '2222222bbbbbbbb'

        # 3. 開發機本機 .git 領先尚未 push 時，保留本機最新提交
        ahead_local = [
            ws_mod._format_commit_info('3333333cccccccc', '3333333', 'feat: local unpushed', 'Tester', '2026-11-17 15:00:00', '2026-11-17T07:00:00Z'),
            ws_mod._format_commit_info('2222222bbbbbbbb', '2222222', 'fix: hosted commits sync', 'Tester', '2026-11-17 11:00:00', '2026-11-17T03:00:00Z'),
        ]
        ws_mod._fetch_commits_from_local_git = lambda limit=10: ahead_local
        _reset_mem_cache()
        with patch(
            'urllib.request.urlopen',
            return_value=_FakeHttpResp(
                [_make_gh_item('2222222bbbbbbbb', 'fix: hosted commits sync', '2026-11-17T03:00:00Z')],
                etag='W/"etag-v2"',
            ),
        ):
            dev_res = ws_mod.refresh_commits_cache(10)
            assert dev_res[0]['full_hash'] == '3333333cccccccc'
            assert ws_mod._commits_cache['source'] == 'local'

        ws_mod._fetch_commits_from_local_git = lambda limit=10: []
        _reset_mem_cache()
        with patch('urllib.request.urlopen', side_effect=OSError('network unreachable')):
            disk_res = ws_mod.get_latest_commits(10)
            assert disk_res[0]['full_hash'] == '3333333cccccccc'
            assert ws_mod._commits_cache['source'] == 'disk'

        atom_xml = '''<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>tag:github.com,2008:Grit::Commit/4444444dddddddd</id>
    <link type="text/html" rel="alternate" href="https://github.com/Chien-JungSu/Discord-Bot/commit/4444444dddddddd"/>
    <title>fix(web): atom fallback sync commit</title>
    <updated>2026-11-17T12:00:00Z</updated>
    <author><name>Chien-JungSu</name></author>
    <content type="html">&lt;pre&gt;fix(web): atom fallback sync commit&lt;/pre&gt;</content>
  </entry>
</feed>'''

        class _FakeAtomResp:
            def __init__(self, text_body):
                self.status = 200
                self._raw = text_body.encode('utf-8')
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return self._raw

        def _fake_api_403_atom_200(req, timeout=10.0, context=None):
            if 'api.github.com' in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 403, 'rate limit', Message(), None)
            if '.atom' in req.full_url:
                return _FakeAtomResp(atom_xml)
            raise AssertionError(f'Unexpected URL: {req.full_url}')

        _reset_mem_cache()
        with patch('urllib.request.urlopen', side_effect=_fake_api_403_atom_200):
            atom_res = ws_mod.refresh_commits_cache(10)
            assert atom_res[0]['full_hash'] == '4444444dddddddd'
            assert atom_res[0]['display_subject'] == 'atom fallback sync commit'
            assert atom_res[0]['scope'] == 'web'
            assert ws_mod._commits_cache['source'] == 'github'
            with open(ws_mod.COMMITS_CACHE_FILE, 'r', encoding='utf-8') as f:
                disk_atom = json.load(f)
            assert disk_atom[0]['full_hash'] == '4444444dddddddd'
    finally:
        for _ in range(50):
            with ws_mod._commits_cache_lock:
                if not ws_mod._commits_cache.get('refreshing'):
                    break
            time.sleep(0.02)
        ws_mod.COMMITS_CACHE_FILE = orig_cache_file
        ws_mod._fetch_commits_from_local_git = orig_local_fn
        with ws_mod._commits_cache_lock:
            ws_mod._commits_cache.clear()
            ws_mod._commits_cache.update(orig_cache_state)
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_manage_module_panel_integration():
    """驗證 Web 控制面板「伺服器管理模組（Manage）」HTML、資料聚合、跨服權限隔離、訊息紀錄與警告 CRUD。"""
    import os
    import shutil
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import cogs.database as db
    import cogs.web_server as ws_mod

    tmpdir = tempfile.mkdtemp(prefix='test_manage_panel_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_bot = ws_mod.app.config.get('BOT')

    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_manage_panel.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        guild_id = '222222222222222222'
        other_guild_id = '1477930950288478262'
        admin_uid = 999999999999999999
        member_uid = 300100000000000001

        fake_default_role = SimpleNamespace(
            id=int(guild_id),
            name='@everyone',
            position=0,
            is_default=lambda: True,
            managed=False,
        )

        import discord

        class _FakeTextChannel:
            def __init__(self, cid, name, position, view_channel=None):
                self.id = cid
                self.name = name
                self.position = position
                self._view_channel = view_channel

            @property
            def __class__(self):
                return discord.TextChannel

            def overwrites_for(self, role):
                return SimpleNamespace(view_channel=self._view_channel)

            def permissions_for(self, role):
                return SimpleNamespace(view_channel=(self._view_channel is not False))

        ch_logs = _FakeTextChannel(700100000000000001, 'mod-logs', 0, view_channel=False)
        ch_general = _FakeTextChannel(700200000000000002, 'general', 1, view_channel=True)

        fake_member = SimpleNamespace(
            id=member_uid,
            bot=False,
            display_name='Alice',
            name='alice',
            top_role=SimpleNamespace(position=1),
            guild_permissions=SimpleNamespace(administrator=False, manage_guild=False),
        )
        fake_admin = SimpleNamespace(
            id=admin_uid,
            bot=False,
            display_name='AdminTester',
            name='admintester',
            top_role=SimpleNamespace(position=10),
            guild_permissions=SimpleNamespace(administrator=True, manage_guild=True),
        )
        fake_members = {fake_member.id: fake_member, fake_admin.id: fake_admin}
        fake_channels = {ch_logs.id: ch_logs, ch_general.id: ch_general}
        fake_manage_cog = SimpleNamespace(reload_settings=MagicMock())

        fake_guild = SimpleNamespace(
            id=int(guild_id),
            name='測試伺服器',
            owner_id=888888888888888888,
            default_role=fake_default_role,
            text_channels=[ch_logs, ch_general],
            roles=[fake_default_role],
            emojis=[],
            members=[fake_member, fake_admin],
            get_channel=lambda cid: fake_channels.get(int(cid)),
            get_member=lambda uid: fake_members.get(int(uid)),
        )
        fake_bot = SimpleNamespace(
            guilds=[fake_guild],
            get_guild=lambda gid: fake_guild if int(gid) == int(guild_id) else None,
            get_cog=lambda name: fake_manage_cog if name == 'Manage' else None,
            user=SimpleNamespace(id=111111111111111111, name='TestBot'),
            tree=SimpleNamespace(get_commands=lambda: []),
        )
        ws_mod.app.config['BOT'] = fake_bot

        client = app.test_client()

        # 1. 未登入或無該伺服器權限者，不可呼叫任何 Manage 端點（403）
        assert client.post(f'/api/panel/guild/{guild_id}/manage/msg-history', json={'action': 'save'}).status_code == 403
        assert client.post(f'/api/panel/guild/{guild_id}/manage/warnings/add', json={'user_id': str(member_uid), 'reason': 'x'}).status_code == 403
        assert client.post(f'/api/panel/guild/{guild_id}/manage/warnings/delete', json={'warning_id': 1, 'user_id': str(member_uid)}).status_code == 403
        assert client.post(f'/api/panel/guild/{guild_id}/manage/warnings/clear', json={'user_id': str(member_uid)}).status_code == 403

        # 登入為伺服器 222222222222222222 管理員
        assert client.get('/api/auth/dev-login?role=admin').status_code == 302

        # 跨服權限隔離：無法存取未管理之伺服器 1477930950288478262
        assert client.post(f'/api/panel/guild/{other_guild_id}/manage/msg-history', json={'action': 'save'}).status_code == 403
        assert client.post(f'/api/panel/guild/{other_guild_id}/manage/warnings/add', json={'user_id': str(member_uid), 'reason': 'x'}).status_code == 403

        # 2. /panel HTML 需包含伺服器管理模組分頁與警告 Modal，且文字輸入框具 autocomplete="off"
        panel_html = client.get('/panel').data.decode('utf-8')
        assert 'data-tab="tab-manage"' in panel_html
        assert 'id="tab-manage"' in panel_html
        assert 'id="form-manage-msg-history"' in panel_html
        assert 'id="modal-manage-warn"' in panel_html
        assert 'id="input-manage-warn-search"' in panel_html
        assert 'autocomplete="off"' in panel_html

        # 3. 讀取 /api/panel/guild/<guild_id>/data 應包含 /manage_msg_history 指令、manage 欄位與頻道/成員清單
        res_data = client.get(f'/api/panel/guild/{guild_id}/data')
        assert res_data.status_code == 200
        payload = res_data.get_json()
        assert any(c.get('name') == '/manage_msg_history' for c in payload.get('commands', []))
        assert 'manage' in payload
        assert payload['manage']['msg_history']['enabled'] is False
        assert payload['manage']['warnings'] == []
        assert any(m.get('id') == str(member_uid) for m in payload.get('members', []))

        # 4. 儲存訊息紀錄設定時，若啟用但未選頻道應回傳 400
        res_missing_ch = client.post(
            f'/api/panel/guild/{guild_id}/manage/msg-history',
            json={'action': 'save', 'enabled': True, 'log_channel_id': '', 'admin_only': True},
        )
        assert res_missing_ch.status_code == 400

        # 正確儲存訊息紀錄頻道並驗證 DB 與 Manage.reload_settings 同步
        res_save = client.post(
            f'/api/panel/guild/{guild_id}/manage/msg-history',
            json={
                'action': 'save',
                'enabled': True,
                'log_channel_id': str(ch_logs.id),
                'admin_only': True,
            },
        )
        assert res_save.status_code == 200
        save_json = res_save.get_json()
        assert save_json['msg_history']['enabled'] is True
        assert save_json['msg_history']['log_channel_id'] == str(ch_logs.id)
        assert save_json['msg_history']['channel_exists'] is True
        assert save_json['msg_history']['everyone_visible'] is False
        assert fake_manage_cog.reload_settings.call_count == 1
        db_cfg = db.get_message_history_settings(guild_id)
        assert db_cfg['enabled'] is True
        assert db_cfg['log_channel_id'] == ch_logs.id

        # 停用訊息紀錄應保留原頻道 ID 但關閉 enabled
        res_disable = client.post(
            f'/api/panel/guild/{guild_id}/manage/msg-history',
            json={'action': 'disable'},
        )
        assert res_disable.status_code == 200
        dis_json = res_disable.get_json()
        assert dis_json['msg_history']['enabled'] is False
        assert dis_json['msg_history']['log_channel_id'] == str(ch_logs.id)
        assert fake_manage_cog.reload_settings.call_count == 2

        # 5. 成員警告紀錄新增、列表（Snowflake ID 必為字串）、單筆刪除與清空
        res_w1 = client.post(
            f'/api/panel/guild/{guild_id}/manage/warnings/add',
            json={'user_id': str(member_uid), 'reason': '洗版行為警告'},
        )
        assert res_w1.status_code == 200
        w1_json = res_w1.get_json()
        assert len(w1_json['warnings']) == 1
        assert w1_json['warnings'][0]['user_id'] == str(member_uid)
        assert w1_json['warnings'][0]['user_name'] == 'Alice'
        assert w1_json['warnings'][0]['reason'] == '洗版行為警告'

        res_w2 = client.post(
            f'/api/panel/guild/{guild_id}/manage/warnings/add',
            json={'user_id': str(member_uid), 'reason': '二次違規發言'},
        )
        assert res_w2.status_code == 200
        warnings_after_add = res_w2.get_json()['warnings']
        assert len(warnings_after_add) == 2

        wid_to_delete = warnings_after_add[0]['id']
        res_del = client.post(
            f'/api/panel/guild/{guild_id}/manage/warnings/delete',
            json={'warning_id': wid_to_delete, 'user_id': str(member_uid)},
        )
        assert res_del.status_code == 200
        assert len(res_del.get_json()['warnings']) == 1

        res_clear = client.post(
            f'/api/panel/guild/{guild_id}/manage/warnings/clear',
            json={'user_id': str(member_uid)},
        )
        assert res_clear.status_code == 200
        assert res_clear.get_json()['cleared_count'] == 1
        assert res_clear.get_json()['warnings'] == []
    finally:
        ws_mod.app.config['BOT'] = orig_bot
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_manage_panel_js_fakedom():
    """使用 Node.js 驗證 panel.js『伺服器管理模組』之未儲存提示列、篩選不誤觸與表單重設／儲存整合。"""
    import os
    import shutil
    import subprocess

    node_bin = shutil.which('node')
    if not node_bin:
        return

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    panel_js_path = os.path.join(root_dir, 'static', 'js', 'panel.js')

    harness_script = r"""
const fs = require('fs');
const assert = require('assert');

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...tokens) { tokens.forEach((t) => this.set.add(t)); }
  remove(...tokens) { tokens.forEach((t) => this.set.delete(t)); }
  contains(t) { return this.set.has(t); }
  toggle(t, force) {
    if (force === undefined) {
      if (this.set.has(t)) { this.set.delete(t); return false; }
      this.set.add(t); return true;
    }
    if (force) { this.set.add(t); return true; }
    this.set.delete(t); return false;
  }
}

class FakeElement {
  constructor(tagName = 'div', id = '') {
    this.tagName = tagName.toUpperCase();
    this.id = id;
    this.classList = new FakeClassList();
    this.attributes = {};
    this.style = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.value = '';
    this.textContent = '';
    this._innerHTML = '';
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.selected = false;
    this.dataset = {};
  }
  get options() { return this.children.filter((c) => c.tagName === 'OPTION'); }
  set className(val) {
    this.classList = new FakeClassList();
    String(val || '').split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
  }
  get className() { return Array.from(this.classList.set).join(' '); }
  set innerHTML(val) {
    this._innerHTML = String(val || '');
    this.children = [];
    if (this.tagName === 'SELECT') {
      this.value = '';
      const optRe = /<option\b([^>]*)>([\s\S]*?)<\/option>/gi;
      let m;
      while ((m = optRe.exec(this._innerHTML)) !== null) {
        const opt = new FakeElement('option');
        const valMatch = m[1].match(/\bvalue=["']([^"']*)["']/i);
        opt.value = valMatch ? valMatch[1] : '';
        opt.selected = /\bselected\b/i.test(m[1]);
        opt.textContent = m[2];
        this.appendChild(opt);
      }
    }
  }
  get innerHTML() { return this._innerHTML; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  appendChild(child) {
    if (child && child.tagName === '#FRAGMENT') {
      const items = [...child.children];
      child.children = [];
      for (const item of items) this.appendChild(item);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    if (this.tagName === 'SELECT' && child.tagName === 'OPTION' && (child.selected || this.children.length === 1)) {
      this.value = String(child.value ?? '');
    }
    return child;
  }
  insertBefore(newNode, refNode) {
    newNode.parentNode = this;
    const idx = this.children.indexOf(refNode);
    if (idx === -1) this.children.push(newNode);
    else this.children.splice(idx, 0, newNode);
    return newNode;
  }
  remove() {
    if (this.parentNode) {
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
      this.parentNode = null;
    }
  }
  focus() {}
  blur() {}
  closest() { return null; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(ev) {
    if (!ev.target) ev.target = this;
    ev.currentTarget = this;
    ev.defaultPrevented = Boolean(ev.defaultPrevented);
    let propagationStopped = false;
    ev.preventDefault = () => { ev.defaultPrevented = true; };
    ev.stopPropagation = () => { propagationStopped = true; };
    const fns = this.listeners[ev.type] || [];
    for (const fn of fns) fn(ev);
    if (ev.bubbles && !propagationStopped && this.parentNode) {
      this.parentNode.dispatchEvent(ev);
    }
    return !ev.defaultPrevented;
  }
  requestSubmit() {
    this.dispatchEvent({ type: 'submit', bubbles: true, cancelable: true });
  }
  querySelector(sel) {
    if (sel === '.server-name') return { textContent: '測試伺服器' };
    return null;
  }
  querySelectorAll() { return []; }
}

const byId = new Map();
function reg(tag, id) {
  const el = new FakeElement(tag, id);
  byId.set(id, el);
  return el;
}

const toastContainer = reg('div', 'toast-container');
const unsavedBar = reg('div', 'unsaved-changes-bar');
const btnUnsavedSave = reg('button', 'btn-unsaved-save');
const btnUnsavedReset = reg('button', 'btn-unsaved-reset');
const viewServerSelection = reg('div', 'view-server-selection');
const viewServerSettings = reg('div', 'view-server-settings');
viewServerSettings.style.display = 'none';
reg('span', 'active-server-name');
reg('span', 'active-server-id');
reg('span', 'unsaved-changes-count');

const serverChip = new FakeElement('div');
serverChip.classList.add('server-chip');
serverChip.dataset.guildId = '222222222222222222';
serverChip.dataset.guildName = '測試伺服器';
serverChip.setAttribute('data-guild-id', '222222222222222222');
serverChip.setAttribute('data-guild-name', '測試伺服器');

const tabManage = reg('div', 'tab-manage');
tabManage.classList.add('tab-pane');
const navManage = new FakeElement('button');
navManage.classList.add('nav-tab');
navManage.dataset.tab = 'tab-manage';
navManage.setAttribute('data-tab', 'tab-manage');

const formManageMsg = reg('form', 'form-manage-msg-history');
const manageMsgEnabled = reg('input', 'manage-msg-history-enabled');
manageMsgEnabled.type = 'checkbox';
const selectManageMsgChannel = reg('select', 'select-manage-msg-history-channel');
const manageMsgAdminOnly = reg('input', 'manage-msg-history-admin-only');
manageMsgAdminOnly.type = 'checkbox';
const btnSaveManageMsg = new FakeElement('button');
btnSaveManageMsg.classList.add('btn-save-setting');
btnSaveManageMsg.type = 'submit';
btnSaveManageMsg.innerHTML = '<span>儲存設定</span>';

formManageMsg.appendChild(manageMsgEnabled);
formManageMsg.appendChild(selectManageMsgChannel);
formManageMsg.appendChild(manageMsgAdminOnly);
formManageMsg.appendChild(btnSaveManageMsg);
formManageMsg.querySelectorAll = (sel) => {
  if (sel && sel.includes('input')) return [manageMsgEnabled, selectManageMsgChannel, manageMsgAdminOnly];
  return [];
};
formManageMsg.querySelector = (sel) => (sel === '.btn-save-setting' ? btnSaveManageMsg : null);

reg('div', 'manage-msg-history-badges');
const selectManageWarnFilter = reg('select', 'select-manage-warn-filter-member');
const manageFilterWrap = new FakeElement('div');
manageFilterWrap.appendChild(selectManageWarnFilter);
const inputManageWarnSearch = reg('input', 'input-manage-warn-search');
const btnManageWarnClear = reg('button', 'btn-manage-warnings-clear');
const warningsContainer = reg('div', 'manage-warnings-list-container');
tabManage.appendChild(formManageMsg);
tabManage.appendChild(manageFilterWrap);
tabManage.appendChild(inputManageWarnSearch);
tabManage.appendChild(warningsContainer);

const docListeners = {};
global.document = {
  documentElement: new FakeElement('html', ''),
  body: new FakeElement('body', ''),
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => {
    if (sel === '.server-chip[data-guild-id="222222222222222222"]') return serverChip;
    return null;
  },
  querySelectorAll: (sel) => {
    if (sel === '.tab-pane') return [tabManage];
    if (sel === '.nav-tab') return [navManage];
    if (sel === '.server-chip') return [serverChip];
    return [];
  },
  createElement: (tag) => new FakeElement(tag),
  createDocumentFragment: () => new FakeElement('#fragment'),
  addEventListener: (type, fn) => {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
};
global.window = {
  location: { pathname: '/panel', hash: '#guild-222222222222222222' },
  scrollTo: () => {},
  addEventListener: () => {},
  confirm: () => true,
  prompt: () => null,
};
global.history = { replaceState: () => {} };
global.navigator = { clipboard: { writeText: async () => {} } };
global.Event = class FakeEvent {
  constructor(type, opts = {}) { this.type = type; Object.assign(this, opts); }
};

let serverMsgState = {
  enabled: true,
  log_channel_id: '700100000000000001',
  channel_exists: true,
  everyone_visible: false,
};
const fetchCalls = [];

global.fetch = (url, opts = {}) => {
  fetchCalls.push({ url, method: opts.method || 'GET', body: opts.body || null });
  if (url === '/api/panel/guild/222222222222222222/data') {
    return Promise.resolve({
      ok: true,
      json: async () => ({
        status: 'ok',
        channels: [
          { id: '700100000000000001', name: 'mod-logs' },
          { id: '700200000000000002', name: 'general' },
        ],
        roles: [],
        emojis: [],
        members: [
          { id: '300100000000000001', name: 'Alice' },
          { id: '300200000000000002', name: 'Bob' },
        ],
        welcome: { enabled: false },
        music: { restrict_channel: false },
        ai: { is_enabled: false, authorized: false },
        auto_reply: { rules: [] },
        reaction_roles: [],
        commands: [],
        manage: {
          msg_history: { ...serverMsgState },
          warnings: [
            { id: 1, user_id: '300100000000000001', user_name: 'Alice', moderator_id: '999', moderator_name: 'Admin', reason: '洗版測試', created_at: 1700000000 },
            { id: 2, user_id: '300200000000000002', user_name: 'Bob', moderator_id: '999', moderator_name: 'Admin', reason: '無意義刷屏', created_at: 1700000100 },
          ],
        },
      }),
    });
  }
  if (url === '/api/panel/guild/222222222222222222/manage/msg-history' && opts.method === 'POST') {
    const body = JSON.parse(opts.body || '{}');
    serverMsgState = {
      enabled: Boolean(body.enabled),
      log_channel_id: body.log_channel_id || '',
      channel_exists: true,
      everyone_visible: !Boolean(body.admin_only),
    };
    return Promise.resolve({
      ok: true,
      json: async () => ({ status: 'ok', message: '訊息紀錄設定已儲存！', msg_history: { ...serverMsgState } }),
    });
  }
  return Promise.resolve({ ok: true, json: async () => ({ status: 'ok' }) });
};

const src = fs.readFileSync(process.argv[1], 'utf-8');
eval(src);

async function run() {
  for (const fn of (docListeners.DOMContentLoaded || [])) fn();
  await new Promise((r) => setTimeout(r, 30));

  // 1. 載入伺服器後應正確填入 Manage 表單且不可顯示未儲存提示列
  assert.strictEqual(manageMsgEnabled.checked, true);
  assert.strictEqual(selectManageMsgChannel.value, '700100000000000001');
  assert.strictEqual(manageMsgAdminOnly.checked, true);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '初始載入不可顯示未儲存提示列');
  assert.ok(
    warningsContainer.innerHTML.includes('Alice') && warningsContainer.innerHTML.includes('Bob'),
    `應渲染 Alice 與 Bob 警告，實際 html=${warningsContainer.innerHTML} filter=${selectManageWarnFilter.value}`
  );

  // 2. 警告搜尋輸入框與成員篩選不可觸發未儲存提示列
  inputManageWarnSearch.value = 'Alice';
  inputManageWarnSearch.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '警告搜尋不可觸發未儲存提示列');
  assert.ok(warningsContainer.innerHTML.includes('Alice'));
  assert.strictEqual(warningsContainer.innerHTML.includes('Bob'), false);
  inputManageWarnSearch.value = '';
  inputManageWarnSearch.dispatchEvent({ type: 'input', bubbles: true });

  // 3. 修改 #form-manage-msg-history 應觸發未儲存提示列，點擊重設應還原並收起
  selectManageMsgChannel.value = '700200000000000002';
  selectManageMsgChannel.dispatchEvent({ type: 'change', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true, '變更紀錄頻道後應顯示未儲存提示列');

  // 期間若進行警告篩選，不可誤清未儲存提示列或覆蓋表單修改
  inputManageWarnSearch.value = 'Bob';
  inputManageWarnSearch.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);
  assert.strictEqual(selectManageMsgChannel.value, '700200000000000002');

  btnUnsavedReset.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(selectManageMsgChannel.value, '700100000000000001');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '重設後應還原並收起未儲存提示列');

  // 4. 透過 #btn-unsaved-save 送出後應呼叫 API 並收起未儲存提示列
  manageMsgAdminOnly.checked = false;
  manageMsgAdminOnly.dispatchEvent({ type: 'change', bubbles: true });
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true);
  btnUnsavedSave.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 30));

  const saveCalls = fetchCalls.filter((c) => c.url === '/api/panel/guild/222222222222222222/manage/msg-history' && c.method === 'POST');
  assert.strictEqual(saveCalls.length, 1);
  assert.strictEqual(JSON.parse(saveCalls[0].body).admin_only, false);
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '儲存成功後應收起未儲存提示列');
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
    assert proc.returncode == 0, f"Manage panel.js FakeDOM 測試失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_delete_confirm_modals_fakedom():
    """使用 Node.js FakeDOM 驗證各刪除／移除／高風險操作皆彈出確認警告視窗，不直接使用瀏覽器原生 confirm()。"""
    import os
    import shutil
    import subprocess

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    panel_css_path = os.path.join(root_dir, 'static', 'css', 'panel.css')
    panel_js_path = os.path.join(root_dir, 'static', 'js', 'panel.js')
    profile_js_path = os.path.join(root_dir, 'static', 'js', 'profile.js')

    with open(panel_css_path, 'r', encoding='utf-8') as f:
        panel_css = f.read()
    assert '#modal-confirm-clear.modal-backdrop' in panel_css
    assert 'z-index: 400' in panel_css

    with open(profile_js_path, 'r', encoding='utf-8') as f:
        profile_js = f.read()
    social_block_idx = profile_js.find('4.03 社群按鈕獨立刪除')
    assert social_block_idx != -1
    social_block = profile_js[social_block_idx:social_block_idx + 1200]
    assert 'showConfirmModal({' in social_block
    assert "title: '確認刪除社群按鈕'" in social_block

    node_bin = shutil.which('node')
    if not node_bin:
        return

    harness_script = r"""
const fs = require('fs');
const assert = require('assert');

class FakeClassList {
  constructor(owner) { this.owner = owner; this.set = new Set(); }
  add(...tokens) { tokens.forEach((t) => { if (t) this.set.add(t); }); }
  remove(...tokens) { tokens.forEach((t) => this.set.delete(t)); }
  contains(t) { return this.set.has(t); }
  toggle(t, force) {
    if (force === undefined) {
      if (this.set.has(t)) { this.set.delete(t); return false; }
      this.set.add(t); return true;
    }
    if (force) { this.set.add(t); return true; }
    this.set.delete(t); return false;
  }
}

function parseTagAttributes(attrStr) {
  const attrs = {};
  const re = /([^\s=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  while ((m = re.exec(attrStr)) !== null) {
    const k = m[1];
    const v = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : ''));
    attrs[k] = v;
  }
  return attrs;
}

class FakeElement {
  constructor(tagName = 'div', id = '') {
    this.tagName = tagName.toUpperCase();
    this.id = id;
    this.classList = new FakeClassList(this);
    this.attributes = {};
    this.style = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.value = '';
    this.textContent = '';
    this._innerHTML = '';
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.selected = false;
    this.dataset = {};
  }
  get options() { return this.children.filter((c) => c.tagName === 'OPTION'); }
  set className(val) {
    this.classList = new FakeClassList(this);
    String(val || '').split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
  }
  get className() { return Array.from(this.classList.set).join(' '); }
  set innerHTML(val) {
    this._innerHTML = String(val || '');
    this.children = [];
    const html = this._innerHTML;
    // 解析測試所需的互動元件標籤 (<button>, <select>, <textarea>, <input>, <option>, <span>)
    const tokenRe = /<(button|select|textarea|input|option|span)\b([^>]*)>(?:([\s\S]*?)<\/\1>)?/gi;
    let m;
    while ((m = tokenRe.exec(html)) !== null) {
      const tag = m[1].toLowerCase();
      const attrs = parseTagAttributes(m[2] || '');
      const el = new FakeElement(tag, attrs.id || '');
      if (attrs.class) el.className = attrs.class;
      if (attrs.value !== undefined) el.value = attrs.value;
      if (attrs.type !== undefined) el.type = attrs.type;
      if (Object.prototype.hasOwnProperty.call(attrs, 'selected')) el.selected = true;
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
      el.textContent = (m[3] || '').replace(/<[^>]+>/g, '');
      this.appendChild(el);
    }
  }
  get innerHTML() { return this._innerHTML; }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
    if (k.startsWith('data-')) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  appendChild(child) {
    if (child && child.tagName === '#FRAGMENT') {
      const items = [...child.children];
      child.children = [];
      for (const item of items) this.appendChild(item);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    if (this.tagName === 'SELECT' && child.tagName === 'OPTION' && (child.selected || this.children.length === 1)) {
      this.value = child.value;
    }
    return child;
  }
  insertBefore(newNode, refNode) {
    newNode.parentNode = this;
    const idx = this.children.indexOf(refNode);
    if (idx === -1) this.children.push(newNode);
    else this.children.splice(idx, 0, newNode);
    return newNode;
  }
  remove() {
    if (this.parentNode) {
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
      this.parentNode = null;
    }
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(ev) {
    if (!ev.target) ev.target = this;
    let propagationStopped = false;
    ev.preventDefault = ev.preventDefault || (() => {});
    ev.stopPropagation = () => { propagationStopped = true; };
    for (const fn of (this.listeners[ev.type] || [])) fn(ev);
    if (ev.bubbles && !propagationStopped && this.parentNode) {
      this.parentNode.dispatchEvent(ev);
    }
  }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (sel.startsWith('.') && cur.classList.contains(sel.slice(1))) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelectorAll(sel) {
    const parts = sel.split(',').map((s) => s.trim()).filter(Boolean);
    const out = [];
    const matchesOne = (node, s) => {
      if (s.startsWith('.')) return node.classList && node.classList.contains(s.slice(1));
      if (s.startsWith('#')) return node.id === s.slice(1);
      return node.tagName === s.toUpperCase();
    };
    const walk = (node) => {
      for (const c of (node.children || [])) {
        if (parts.some((p) => matchesOne(c, p))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  focus() {}
  select() {}
  removeEventListener() {}
}

const byId = new Map();
function reg(tag, id) {
  const el = new FakeElement(tag, id);
  byId.set(id, el);
  return el;
}

reg('div', 'toast-container');
reg('div', 'view-server-selection');
const viewServerSettings = reg('div', 'view-server-settings');
const activeServerDisplay = reg('span', 'active-server-display');
const activeServerIdDisplay = reg('span', 'active-server-id-display');
const botInviteBanner = reg('div', 'bot-invite-banner');
const unsavedBar = reg('div', 'unsaved-changes-bar');
reg('button', 'btn-unsaved-save');
reg('button', 'btn-unsaved-reset');

// 確認彈窗 (#modal-confirm-clear)
const modalConfirm = reg('div', 'modal-confirm-clear');
modalConfirm.style.display = 'none';
const modalConfirmTitle = reg('h3', 'modal-confirm-title');
const modalConfirmMessage = reg('p', 'modal-confirm-message');
const modalConfirmOk = reg('button', 'modal-confirm-ok');
modalConfirmOk.className = 'btn btn-confirm-danger';
modalConfirmOk.appendChild(new FakeElement('span'));
const modalConfirmCancel = reg('button', 'modal-confirm-cancel');
modalConfirmCancel.appendChild(new FakeElement('span'));
const modalConfirmClose = reg('button', 'modal-confirm-close');

// 自動回覆 Modal 與清單
const modalAutoReply = reg('div', 'modal-auto-reply');
modalAutoReply.style.display = 'none';
reg('h3', 'modal-auto-reply-title');
reg('button', 'modal-auto-reply-close');
reg('button', 'modal-auto-reply-cancel');
const formAutoReply = reg('form', 'form-modal-auto-reply');
reg('input', 'modal-rule-id');
reg('input', 'modal-rule-name');
reg('input', 'modal-rule-keywords');
const modalRuleRepliesList = reg('div', 'modal-rule-replies-list');
const modalRuleChannel = reg('select', 'modal-rule-channel');
formAutoReply.appendChild(modalRuleChannel);
const modalRulePaused = reg('input', 'modal-rule-paused');
modalRulePaused.type = 'checkbox';
const btnAddReplyBlock = reg('button', 'btn-add-reply-block');
const btnAddRule = reg('button', 'btn-add-rule');
reg('div', 'auto-reply-list-container');

// 表符身分組 Modal 與清單
const modalRr = reg('div', 'modal-reaction-role');
modalRr.style.display = 'none';
reg('h3', 'modal-rr-title');
reg('button', 'modal-rr-close');
reg('button', 'modal-rr-cancel');
const formModalRr = reg('form', 'form-modal-reaction-role');
reg('input', 'modal-rr-message-id');
reg('div', 'modal-rr-meta-info');
const modalRrChGroup = reg('div', 'modal-rr-channel-group');
const modalRrCh = reg('select', 'modal-rr-channel');
modalRrChGroup.appendChild(modalRrCh);
reg('textarea', 'modal-rr-content');
const modalRrAutoSync = reg('input', 'modal-rr-auto-sync-text');
modalRrAutoSync.type = 'checkbox';
const modalRrStrict = reg('input', 'modal-rr-strict');
modalRrStrict.type = 'checkbox';
const modalRrPairsList = reg('div', 'modal-rr-pairs-list');
const modalRrNewRole = reg('select', 'modal-rr-new-role');
formModalRr.appendChild(modalRrNewRole);
reg('input', 'modal-rr-new-emoji');
reg('button', 'btn-rr-add-pair');
reg('div', 'modal-rr-emoji-picker-wrap');
reg('div', 'modal-rr-emoji-picker');
reg('button', 'btn-create-rr');
const rrListContainer = reg('div', 'reaction-roles-list-container');

// 擁有者控制區：狀態輪替 + 個人檔案權限 + 封鎖名單
const navTabOwner = new FakeElement('button');
navTabOwner.classList.add('nav-tab');
navTabOwner.dataset.tab = 'tab-owner';
navTabOwner.setAttribute('data-tab', 'tab-owner');

const tabOwner = reg('div', 'tab-owner');
tabOwner.classList.add('tab-pane');
const btnSwitchOwner = reg('button', 'btn-switch-owner');

const subtabStatus = new FakeElement('button');
subtabStatus.classList.add('owner-subtab-btn');
subtabStatus.dataset.subtab = 'owner-sub-status-rotation';
subtabStatus.setAttribute('data-subtab', 'owner-sub-status-rotation');

const subtabProfileAuth = new FakeElement('button');
subtabProfileAuth.classList.add('owner-subtab-btn');
subtabProfileAuth.dataset.subtab = 'owner-sub-profile-auth';
subtabProfileAuth.setAttribute('data-subtab', 'owner-sub-profile-auth');

const subtabBlocked = new FakeElement('button');
subtabBlocked.classList.add('owner-subtab-btn');
subtabBlocked.dataset.subtab = 'owner-sub-blocked-users';
subtabBlocked.setAttribute('data-subtab', 'owner-sub-blocked-users');

const paneStatus = reg('div', 'owner-sub-status-rotation');
paneStatus.classList.add('owner-subpane');
const paneProfileAuth = reg('div', 'owner-sub-profile-auth');
paneProfileAuth.classList.add('owner-subpane');
const paneBlocked = reg('div', 'owner-sub-blocked-users');
paneBlocked.classList.add('owner-subpane');

const formOwnerStatus = reg('form', 'form-owner-status-rotation');
const statusEnabled = reg('input', 'status-rotation-enabled');
statusEnabled.type = 'checkbox';
const statusInterval = reg('input', 'status-rotation-interval');
const statusOnline = reg('select', 'status-rotation-online-status');
statusOnline.innerHTML = '<option value="online">上線</option><option value="mobile">手機上線</option>';
const statusItemsList = reg('div', 'status-rotation-items-list');
reg('button', 'btn-add-status-item');
reg('button', 'btn-reset-status-rotation');

const permSectionEl = new FakeElement('div');
permSectionEl.className = 'auth-records-section';
const permHeaderBar = new FakeElement('div');
permHeaderBar.className = 'auth-records-header-bar';
const listProfilePerms = reg('div', 'list-profile-permissions');
const paginationProfilePerms = reg('nav', 'profile-permissions-pagination');
permSectionEl.appendChild(permHeaderBar);
permSectionEl.appendChild(listProfilePerms);
permSectionEl.appendChild(paginationProfilePerms);

const searchPermsInput = reg('input', 'input-search-permissions');

// 模擬未重啟時舊版模板結構（缺少 is-applications 且標頭仍是「備註」），驗證 panel.js 會自動修復對齊與分類
const appSectionEl = new FakeElement('div');
appSectionEl.className = 'auth-records-section';
const appHeaderBar = new FakeElement('div');
appHeaderBar.className = 'auth-records-header-bar';
appHeaderBar.innerHTML = '<span>使用者</span><span>Discord ID</span><span>備註</span><span style="text-align: right;">詳情</span>';
const listProfileApps = reg('div', 'list-profile-applications');
const paginationProfileApps = reg('nav', 'profile-applications-pagination');
appSectionEl.appendChild(appHeaderBar);
appSectionEl.appendChild(listProfileApps);
appSectionEl.appendChild(paginationProfileApps);

const searchAppsInput = reg('input', 'input-search-applications');
const tbodyBlockedUsers = reg('tbody', 'tbody-blocked-users');

// 詳情與操作彈窗 (#modal-auth-detail)
const modalAuthDetail = reg('div', 'modal-auth-detail');
modalAuthDetail.style.display = 'none';
reg('h3', 'modal-auth-detail-title');
reg('span', 'modal-auth-detail-badge');
reg('div', 'modal-auth-detail-meta');
reg('div', 'modal-auth-detail-note-section');
const modalAuthDetailNoteInput = reg('input', 'modal-auth-detail-note-input');
const formModalAuthNote = reg('form', 'form-modal-auth-note');
reg('button', 'btn-modal-auth-note-save');
reg('div', 'modal-auth-detail-reason-section');
const modalAuthDetailReasonText = reg('div', 'modal-auth-detail-reason-text');
const modalAuthDetailActions = reg('div', 'modal-auth-detail-actions');
const modalAuthDetailClose = reg('button', 'modal-auth-detail-close');

const serverChip = new FakeElement('div');
serverChip.classList.add('server-chip');
serverChip.dataset.guildId = '222222222222222222';
serverChip.dataset.guildName = '測試伺服器';
serverChip.setAttribute('data-guild-id', '222222222222222222');
serverChip.setAttribute('data-guild-name', '測試伺服器');

const tabManage = reg('div', 'tab-manage');
tabManage.classList.add('tab-pane');
const tabAutoReply = reg('div', 'tab-auto-reply');
tabAutoReply.classList.add('tab-pane');
const tabReactionRoles = reg('div', 'tab-reaction-roles');
tabReactionRoles.classList.add('tab-pane');

const docListeners = {};
global.document = {
  documentElement: new FakeElement('html', ''),
  body: new FakeElement('body', ''),
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => {
    if (sel === '.server-chip[data-guild-id="222222222222222222"]') return serverChip;
    return null;
  },
  querySelectorAll: (sel) => {
    if (sel === '.tab-pane') return [tabManage, tabAutoReply, tabReactionRoles, tabOwner];
    if (sel === '.nav-tab') return [navTabOwner];
    if (sel === '.server-chip') return [serverChip];
    if (sel === '.owner-subtab-btn') return [subtabStatus, subtabProfileAuth, subtabBlocked];
    if (sel === '.owner-subpane') return [paneStatus, paneProfileAuth, paneBlocked];
    return [];
  },
  createElement: (tag) => new FakeElement(tag),
  createDocumentFragment: () => new FakeElement('#fragment'),
  addEventListener: (type, fn) => {
    if (!docListeners[type]) docListeners[type] = [];
    docListeners[type].push(fn);
  },
};

let nativeConfirmCalls = 0;
global.window = {
  location: { pathname: '/panel', hash: '' },
  scrollTo: () => {},
  addEventListener: () => {},
  confirm: () => { nativeConfirmCalls += 1; return true; },
  prompt: () => null,
};
global.confirm = global.window.confirm;
global.history = { replaceState: () => {} };
global.navigator = { clipboard: { writeText: async () => {} } };
global.Event = class FakeEvent {
  constructor(type, opts = {}) { this.type = type; Object.assign(this, opts); }
};

const fetchCalls = [];
global.fetch = (url, opts = {}) => {
  fetchCalls.push({ url, method: opts.method || 'GET', body: opts.body || null });
  if (url === '/api/panel/owner/status-rotation') {
    return Promise.resolve({
      ok: true,
      json: async () => ({
        status: 'ok',
        settings: {
          enabled: true,
          interval: 30,
          online_status: 'online',
          items: [
            { type: 'playing', text: '狀態訊息 A' },
            { type: 'listening', text: '狀態訊息 B' },
          ],
        },
      }),
    });
  }
  if (url === '/api/panel/owner/profile-permissions') {
    const mockPermissions = Array.from({ length: 12 }, (_, idx) => ({
      user_id: idx === 0 ? '111111111111111111' : `1111111111111111${String(12 + idx).padStart(2, '0')}`,
      username: idx === 0 ? 'alice' : `user_${idx + 1}`,
      display_name: idx === 0 ? 'Alice' : `使用者 ${idx + 1}`,
      note: idx === 0 ? 'VIP 備註' : `備註 ${idx + 1}`,
      method: 'manual',
      updated_at: '2026-01-01',
    }));
    return Promise.resolve({
      ok: true,
      json: async () => ({
        status: 'success',
        permissions: mockPermissions,
        applications: [{ id: 42, user_id: '222222222222222222', username: 'bob', display_name: 'Bob', reason: '想自訂個人頁面詳細理由說明', status: 'pending', created_at: '2026-01-02' }],
      }),
    });
  }
  if (url === '/api/panel/owner/blocked-users') {
    return Promise.resolve({
      ok: true,
      json: async () => ({
        status: 'success',
        blocked_users: [{ user_id: '333333333333333333', username: 'charlie', display_name: 'Charlie', reason: '濫用', blocked_by: 'owner', created_at: '2026-01-03' }],
      }),
    });
  }
  if (url === '/api/panel/guild/222222222222222222/data') {
    return Promise.resolve({
      ok: true,
      json: async () => ({
        status: 'ok',
        channels: [{ id: '700100000000000001', name: 'general' }],
        roles: [{ id: '800100000000000001', name: '成員' }, { id: '800200000000000002', name: '玩家' }],
        emojis: [],
        members: [],
        commands: [],
        welcome: {},
        music: {},
        ai: { is_authorized: false },
        manage: { msg_history: {}, warnings: [] },
        auto_reply_rules: [],
        reaction_roles_messages: [
          {
            message_id: '999000111222333444',
            channel_name: 'roles',
            strict: true,
            pairs: [
              { emoji: '🎉', role_id: '800100000000000001' },
              { emoji: '🎮', role_id: '800200000000000002' },
            ],
          },
        ],
      }),
    });
  }
  return Promise.resolve({ ok: true, json: async () => ({ status: 'success', message: '完成' }) });
};

const src = fs.readFileSync(process.argv[1], 'utf-8');
eval(src);

async function run() {
  for (const fn of (docListeners.DOMContentLoaded || [])) fn();
  await new Promise((r) => setTimeout(r, 30));

  // 1. 狀態訊息輪替刪除單筆應彈出 #modal-confirm-clear 確認視窗
  btnSwitchOwner.dispatchEvent({ type: 'click', bubbles: true });
  subtabStatus.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 40));

  assert.strictEqual(statusItemsList.children.length, 2, '初始應載入 2 則狀態訊息');
  const firstDelStatusBtn = statusItemsList.querySelector('.btn-remove-status-item');
  assert.ok(firstDelStatusBtn, '應有狀態訊息刪除按鈕');

  firstDelStatusBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex', '點擊刪除狀態訊息必須彈出確認警告視窗');
  assert.ok(modalConfirmTitle.textContent.includes('確認刪除狀態訊息'));
  assert.strictEqual(statusItemsList.children.length, 2, '未按下確認前不可直接移除狀態列');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), false, '未確認刪除前不可觸發未儲存提示列');

  modalConfirmCancel.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'none');
  assert.strictEqual(statusItemsList.children.length, 2, '按取消後必須完整保留狀態列');

  firstDelStatusBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex');
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'none');
  assert.strictEqual(statusItemsList.children.length, 1, '確認後應刪除該狀態訊息');
  assert.strictEqual(unsavedBar.classList.contains('is-visible'), true, '確認刪除後應顯示未儲存變更提示列');

  // 2. 擁有者面板：簡化列表（僅顯示使用者/ID/備註 + 查看更多，每頁 10 筆分頁），詳細操作皆於彈窗內觸發且不呼叫原生 confirm()
  subtabProfileAuth.dispatchEvent({ type: 'click', bubbles: true });
  subtabBlocked.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 40));

  const permDetailBtnsPage1 = listProfilePerms.querySelectorAll('.btn-view-perm-detail');
  const appDetailBtns = listProfileApps.querySelectorAll('.btn-view-app-detail');
  assert.strictEqual(permDetailBtnsPage1.length, 10, '授權名單第 1 頁應顯示 10 筆簡化列');
  assert.strictEqual(listProfilePerms.querySelector('.btn-revoke-profile'), null, '簡化列表不得直接顯示撤銷按鈕');
  assert.strictEqual(listProfileApps.querySelector('.btn-quick-authorize'), null, '簡化列表不得直接顯示快捷授權按鈕');
  assert.strictEqual(appDetailBtns.length, 1, '申請列表應顯示查看更多按鈕');
  assert.strictEqual(appSectionEl.classList.contains('is-applications'), true, '即使初始為舊模板也應自動補上 .is-applications 對齊樣式');
  assert.ok(appHeaderBar.innerHTML.includes('單據編號'), '頂端分類列應自動同步為包含單據編號');
  assert.strictEqual(appHeaderBar.innerHTML.includes('備註'), false, '申請列表頂端分類不得殘留備註欄');
  assert.ok(listProfileApps.innerHTML.includes('#42'), '申請列表最左側應顯示單據編號 #42');
  assert.strictEqual(listProfileApps.innerHTML.includes('auth-record-note'), false, '申請列表應移除備註欄位');

  // 分頁切換：12 筆授權名單翻至第 2 頁應顯示剩餘 2 筆，搜尋應重設回第 1 頁
  assert.strictEqual(paginationProfilePerms.hidden, false, '超過 1 頁或有資料時應顯示分頁列');
  const page2Btn = paginationProfilePerms.querySelectorAll('.btn-page-num').find((b) => b.getAttribute('data-page') === '2');
  assert.ok(page2Btn, '應顯示第 2 頁按鈕');
  page2Btn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(listProfilePerms.querySelectorAll('.btn-view-perm-detail').length, 2, '第 2 頁應顯示剩餘 2 筆');
  searchPermsInput.value = 'alice';
  searchPermsInput.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(listProfilePerms.querySelectorAll('.btn-view-perm-detail').length, 1, '搜尋時應重設為第 1 頁並正確過濾');
  searchPermsInput.value = '';
  searchPermsInput.dispatchEvent({ type: 'input', bubbles: true });
  assert.strictEqual(listProfilePerms.querySelectorAll('.btn-view-perm-detail').length, 10);

  // 點選已授權使用者之「查看更多」應開啟 #modal-auth-detail，支援編輯備註與撤銷權限
  const aliceDetailBtn = listProfilePerms.querySelector('.btn-view-perm-detail');
  aliceDetailBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalAuthDetail.style.display, 'flex', '點擊查看更多應開啟詳細資訊彈窗');
  assert.strictEqual(modalAuthDetailActions.querySelector('#modal-auth-detail-ok'), null, '詳情彈窗底部不得顯示多餘的關閉按鈕');
  assert.strictEqual(modalAuthDetailNoteInput.value, 'VIP 備註');

  modalAuthDetailNoteInput.value = '更新後VIP備註';
  formModalAuthNote.dispatchEvent({ type: 'submit', bubbles: true });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetchCalls.some((c) => c.url === '/api/panel/owner/profile-permissions/grant' && JSON.parse(c.body).note === '更新後VIP備註'));

  const modalRevokeBtn = modalAuthDetailActions.querySelector('.btn-revoke-profile');
  assert.ok(modalRevokeBtn, '詳細資訊彈窗應包含撤銷權限操作按鈕');
  const unblockBtn = tbodyBlockedUsers.querySelector('.btn-unblock-user');
  assert.ok(unblockBtn, '封鎖黑名單應維持解除封鎖按鈕');

  const countPosts = () => fetchCalls.filter((c) => c.method === 'POST').length;
  const postsBeforeRevoke = countPosts();

  modalRevokeBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalAuthDetail.style.display, 'none', '開啟二次確認彈窗前應先關閉詳情彈窗');
  assert.strictEqual(modalConfirm.style.display, 'flex', '撤銷權限應開啟確認 Modal');
  assert.strictEqual(modalConfirmOk.classList.contains('btn-confirm-danger'), true);
  modalConfirmCancel.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(countPosts(), postsBeforeRevoke);
  listProfilePerms.querySelector('.btn-view-perm-detail').dispatchEvent({ type: 'click', bubbles: true });
  modalAuthDetailActions.querySelector('.btn-revoke-profile').dispatchEvent({ type: 'click', bubbles: true });
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetchCalls.some((c) => c.url === '/api/panel/owner/profile-permissions/revoke'));

  // 點選申請審核列之「查看更多」應開啟 #modal-auth-detail，顯示完整理由與快捷授權／拒絕操作
  appDetailBtns[0].dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalAuthDetail.style.display, 'flex');
  assert.ok(modalAuthDetailReasonText.textContent.includes('想自訂個人頁面詳細理由說明'));
  const authBtn = modalAuthDetailActions.querySelector('.btn-quick-authorize');
  assert.ok(authBtn, '申請詳情彈窗應包含快捷授權按鈕');
  authBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex', '快捷授權應開啟確認 Modal');
  assert.strictEqual(modalConfirmOk.classList.contains('primary'), true);
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetchCalls.some((c) => c.url === '/api/panel/owner/profile-applications/action' && JSON.parse(c.body).action === 'authorize'));

  appDetailBtns[0].dispatchEvent({ type: 'click', bubbles: true });
  const rejectBtn = modalAuthDetailActions.querySelector('.btn-reject-app');
  assert.ok(rejectBtn, '申請詳情彈窗應包含拒絕單據按鈕');
  rejectBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex', '拒絕單據應開啟確認 Modal');
  assert.strictEqual(modalConfirmOk.classList.contains('btn-confirm-danger'), true);
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetchCalls.some((c) => c.url === '/api/panel/owner/profile-applications/action' && JSON.parse(c.body).action === 'reject'));

  unblockBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex', '解除封鎖應開啟確認 Modal');
  assert.strictEqual(modalConfirmOk.classList.contains('primary'), true);
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetchCalls.some((c) => c.url === '/api/panel/owner/blocked-users/remove'));
  assert.strictEqual(nativeConfirmCalls, 0, '不得再呼叫瀏覽器原生 confirm()');

  // 3. 自動回覆編輯視窗之移除回覆區塊應顯示確認彈窗
  btnAddRule.dispatchEvent({ type: 'click', bubbles: true });
  btnAddReplyBlock.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalRuleRepliesList.children.length, 2, '應新增為 2 則回覆區塊');
  const delReplyBlockBtn = modalRuleRepliesList.querySelector('.btn-remove-reply-block');
  assert.ok(delReplyBlockBtn);
  delReplyBlockBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex', '移除回覆區塊應開啟確認警告視窗');
  modalConfirmCancel.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalRuleRepliesList.children.length, 2, '按取消後應保留回覆區塊');
  delReplyBlockBtn.dispatchEvent({ type: 'click', bubbles: true });
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalRuleRepliesList.children.length, 1, '確認後應移除回覆區塊');
  modalAutoReply.style.display = 'none';

  // 4. 表符身分組編輯視窗之移除配對應顯示確認彈窗
  serverChip.dispatchEvent({ type: 'click', bubbles: true });
  await new Promise((r) => setTimeout(r, 40));
  const editRrBtn = rrListContainer.querySelector('.btn-edit-rr');
  assert.ok(editRrBtn, '應渲染表符身分組編輯按鈕');
  editRrBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalRrPairsList.children.length, 2, '編輯視窗應載入 2 組配對');
  const removeRrPairBtn = modalRrPairsList.querySelector('.btn-rr-remove-pair');
  assert.ok(removeRrPairBtn);
  removeRrPairBtn.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalConfirm.style.display, 'flex', '移除表符配對應開啟確認警告視窗');
  modalConfirmCancel.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalRrPairsList.children.length, 2, '按取消後應保留配對');
  removeRrPairBtn.dispatchEvent({ type: 'click', bubbles: true });
  modalConfirmOk.dispatchEvent({ type: 'click', bubbles: true });
  assert.strictEqual(modalRrPairsList.children.length, 1, '確認後應移除配對');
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
    assert proc.returncode == 0, f"刪除確認視窗 FakeDOM 測試失敗:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_personal_playlist_youtube_import_beyond_100():
    """驗證網頁面板匯入超過 100 首且個人歌單剩餘空間小於歌單長度時，仍可完整掃描並補齊第 101 首以後的新曲。"""
    import os
    import shutil
    import tempfile
    from types import SimpleNamespace
    import cogs.database as db
    import cogs.panel_bp as panel_bp_mod
    from cogs.music import Music, YouTubeFetchResult, YouTubeTrack

    def _run_coro_sync(coro, timeout=45):
        try:
            while True:
                yielded = coro.send(None)
                if yielded is not None:
                    raise RuntimeError(f'測試 coroutine 意外等待非同步物件: {yielded!r}')
        except StopIteration as exc:
            return exc.value

    tmpdir = tempfile.mkdtemp()
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_get_bot = panel_bp_mod.get_bot
    orig_rcts = panel_bp_mod.run_coroutine_threadsafe
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_yt_import_panel.db')
        db._db_initialized = False
        db._wal_initialized = False

        client = app.test_client()
        res_login = client.get('/api/auth/dev-login?role=admin')
        assert res_login.status_code == 302
        with client.session_transaction() as sess:
            uid = sess['user']['id']

        # 先建立個人歌單並填入 450 首曲目（包含 yt001~yt194 與 extra001~extra256），使剩餘容量只剩 50 首 (< 196)
        db.create_user_playlist(uid, '測試YT歌單', owner_name='Tester')
        existing_450 = [
            {
                'title': f'Old {i}',
                'author': f'Artist {i}',
                'uri': f'https://www.youtube.com/watch?v=yt{i:08d}',
                'identifier': f'yt{i:08d}',
                'length': 180000,
                'source': 'youtube',
            }
            for i in range(1, 195)
        ] + [
            {
                'title': f'Extra {j}',
                'author': 'ExtraArtist',
                'uri': f'https://www.youtube.com/watch?v=ex{j:08d}',
                'identifier': f'ex{j:08d}',
                'length': 180000,
                'source': 'youtube',
            }
            for j in range(1, 257)
        ]
        db.add_tracks_to_user_playlist(uid, existing_450, owner_name='Tester')

        # 建立假的 Music Cog，記錄實際傳入 _fetch_youtube_playlist 的參數
        captured = {}
        fake_cog = Music(SimpleNamespace(user=SimpleNamespace(id=999)))

        async def _fake_fetch_yt(url, limit, *, supplement_all=False):
            captured['url'] = url
            captured['limit'] = limit
            captured['supplement_all'] = supplement_all
            # 前 194 首已在個人歌單中；第 195、196 首為新歌（無 encoded、帶完整中繼資料）
            tracks = [
                YouTubeTrack(
                    title=f'Old {i}',
                    playable=SimpleNamespace(
                        title=f'Old {i}',
                        author=f'Artist {i}',
                        uri=f'https://www.youtube.com/watch?v=yt{i:08d}',
                        identifier=f'yt{i:08d}',
                        length=180000,
                        is_stream=False,
                        is_seekable=True,
                        source='youtube',
                        artwork=None,
                        encoded=f'enc_{i}',
                    ),
                )
                for i in range(1, 195)
            ] + [
                YouTubeTrack(
                    title='『灯火』/ feat. 可不',
                    playable=None,
                    search_text='https://www.youtube.com/watch?v=new11111111',
                    author='りび',
                    uri='https://www.youtube.com/watch?v=new11111111',
                    identifier='new11111111',
                    length=206000,
                ),
                YouTubeTrack(
                    title='怪獣の花唄 (Kaiju no Hanauta)',
                    playable=None,
                    search_text='https://www.youtube.com/watch?v=new22222222',
                    author='Vtuber歌切推廣',
                    uri='https://www.youtube.com/watch?v=new22222222',
                    identifier='new22222222',
                    length=221000,
                ),
            ]
            return YouTubeFetchResult(tracks=tracks, truncated=False, skipped=0)

        fake_cog._fetch_youtube_playlist = _fake_fetch_yt
        fake_bot = SimpleNamespace(
            loop=SimpleNamespace(is_running=lambda: True),
            get_cog=lambda name: fake_cog if name == 'Music' else None,
        )
        panel_bp_mod.get_bot = lambda: fake_bot
        panel_bp_mod.run_coroutine_threadsafe = _run_coro_sync

        res_add = client.post(
            '/api/panel/user/playlist/add-track',
            json={'query': 'https://www.youtube.com/playlist?list=PLNXKIC8RHHHExqak9qJlSuPuZ5YSUTzKv'},
        )
        assert res_add.status_code == 200
        body = res_add.get_json()
        assert body['status'] == 'ok'
        assert body['added_count'] == 2
        assert '已成功匯入 2 首歌曲' in body['message']
        assert '忽略 194 首重複' in body['message']
        assert captured['limit'] >= 500
        assert captured['supplement_all'] is True

        final_tracks = body['playlist']['tracks']
        assert len(final_tracks) == 452
        assert final_tracks[-2]['title'] == '『灯火』/ feat. 可不'
        assert final_tracks[-2]['author'] == 'りび'
        assert final_tracks[-2]['length'] == 206000
        assert final_tracks[-2]['identifier'] == 'new11111111'
        assert final_tracks[-1]['title'] == '怪獣の花唄 (Kaiju no Hanauta)'
        assert final_tracks[-1]['author'] == 'Vtuber歌切推廣'
        assert final_tracks[-1]['length'] == 221000
        assert final_tracks[-1]['identifier'] == 'new22222222'
    finally:
        panel_bp_mod.get_bot = orig_get_bot
        panel_bp_mod.run_coroutine_threadsafe = orig_rcts
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_utc8_timestamp_formatting_and_auth_apis():
    """驗證授權名單、申請單據與黑名單查詢皆以 UTC+8 顯示時間（含跨日轉換）。"""
    import os
    import shutil
    import tempfile
    import cogs.database as db

    tmpdir = tempfile.mkdtemp(prefix='test_utc8_ts_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_utc8.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        assert db.format_timestamp_utc8('2026-11-27 15:43:13') == '2026-11-27 23:43:13'
        assert db.format_timestamp_utc8('2026-10-25 18:30:00') == '2026-10-26 02:30:00'
        assert db.format_timestamp_utc8('2026-01-01') == '2026-01-01'

        uid1 = '900000000000000001'
        uid2 = '900000000000000002'
        uid3 = '900000000000000003'
        tid = db.create_support_ticket(uid1, 'utc_user', 'UTC User', 'profile_request', '申請個人主頁測試原因至少十字以上')
        assert tid > 0
        assert db.grant_profile_permission(uid2, 'owner', '備註測試')
        assert db.block_user(uid3, '濫用測試', 'owner')

        conn = db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute("UPDATE support_tickets SET created_at = '2026-11-27 15:43:13', updated_at = '2026-11-27 16:00:00' WHERE id = ?;", (tid,))
            cur.execute("UPDATE profile_permissions SET created_at = '2026-10-25 22:09:12' WHERE user_id = ?;", (uid2,))
            cur.execute("UPDATE blocked_users SET created_at = '2026-11-27 17:10:00' WHERE user_id = ?;", (uid3,))
            conn.commit()
        finally:
            conn.close()

        tickets = db.get_support_tickets('profile_request')
        assert tickets[0]['created_at'] == '2026-11-27 23:43:13'
        assert tickets[0]['updated_at'] == '2026-11-28 00:00:00'

        perms = db.get_all_profile_permissions()
        assert perms[0]['created_at'] == '2026-10-26 06:09:12'
        assert perms[0]['has_profile'] is False

        blocked = db.get_blocked_users()
        assert blocked[0]['created_at'] == '2026-11-28 01:10:00'
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_support_already_authorized_profile_request():
    """驗證已獲得個人檔案授權的使用者送出個人檔案申請時，應提示無需申請並回傳個人檔案連結且不建單。"""
    import os
    import shutil
    import tempfile
    import cogs.database as db

    tmpdir = tempfile.mkdtemp(prefix='test_support_auth_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_support_auth.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        uid = '811111111111111111'
        db.grant_profile_permission(uid, 'owner', '預先授權')

        client = app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = {
                'id': uid,
                'username': 'AuthTester',
                'global_name': '已授權測試員',
                'avatar_url': '/static/logo.png',
            }

        page = client.get('/support?category=profile')
        assert page.status_code == 200
        html = page.data.decode('utf-8')
        assert 'data-has-profile-auth="true"' in html
        assert '/profile/@authtester' in html
        assert 'support-already-authorized-container' in html

        # 送出個人檔案申請應直接提示已獲得授權並提供連結，不得建立單據（即使理由空白也不觸發字數錯誤）
        res_req = client.post('/api/support/submit', json={'category': 'profile_request', 'reason': ''})
        assert res_req.status_code == 200
        body = res_req.get_json()
        assert body['success'] is False
        assert body['already_authorized'] is True
        assert body['profile_url'] == '/profile/@authtester'
        assert '無需申請' in body['error']
        assert len(db.get_support_tickets('profile_request')) == 0

        # 但切換為 bug_report 時仍可正常提交支援單據
        res_bug = client.post(
            '/api/support/submit',
            json={'category': 'bug_report', 'reason': '回報測試問題與詳細描述內容超過十字'},
        )
        assert res_bug.status_code == 200
        bug_body = res_bug.get_json()
        assert bug_body['success'] is True
        assert len(db.get_support_tickets('bug_report')) == 1
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_owner_auth_tab_layout_and_autocomplete_guards():
    """靜態檢查授權與封鎖分頁輸入框 autocomplete="off"、簡化列表分頁導覽列、詳情彈窗無障礙屬性與樣式規則。"""
    import os
    import re

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'templates', 'panel.html'), 'r', encoding='utf-8') as f:
        panel_html = f.read()
    with open(os.path.join(root, 'static', 'css', 'panel.css'), 'r', encoding='utf-8') as f:
        panel_css = f.read()

    for input_id in [
        'input-grant-user-id',
        'input-grant-note',
        'input-search-permissions',
        'input-search-applications',
        'input-block-user-id',
        'input-block-reason',
        'input-search-blocked-users',
        'modal-block-reason-input',
        'modal-auth-detail-note-input',
    ]:
        m = re.search(rf'<input\b[^>]*id="{input_id}"[^>]*>', panel_html, flags=re.DOTALL)
        assert m is not None, f'找不到 {input_id}'
        assert 'autocomplete="off"' in m.group(0), f'{input_id} 缺少 autocomplete="off"'

    modal_tag_match = re.search(r'<div\b[^>]*id="modal-auth-detail"[^>]*>', panel_html)
    assert modal_tag_match is not None, '找不到 #modal-auth-detail'
    assert 'role="dialog"' in modal_tag_match.group(0)
    assert 'aria-modal="true"' in modal_tag_match.group(0)

    assert 'UTC+8' in panel_html
    assert '單據編號' in panel_html
    assert 'auth-records-section is-applications' in panel_html
    assert 'id="list-profile-permissions"' in panel_html
    assert 'id="profile-permissions-pagination"' in panel_html
    assert 'id="list-profile-applications"' in panel_html
    assert 'id="profile-applications-pagination"' in panel_html
    assert 'aria-label="已授權使用者名單"' in panel_html and 'tabindex="0"' in panel_html
    assert 'aria-label="個人檔案申請審核列表"' in panel_html
    assert 'id="tbody-blocked-users"' in panel_html
    assert '@container (width < 680px)' in panel_css
    assert '.auth-overview-strip' in panel_css
    assert '.auth-record-row' in panel_css
    assert '.auth-record-ticket' in panel_css
    assert '.auth-detail-grid' in panel_css
    assert '#btn-modal-auth-note-save' in panel_css and 'white-space: nowrap' in panel_css
    assert '.data-table' in panel_css


def test_panel_hub_split_routes_topbar_dedup_and_deep_anchors():
    """驗證 /panel 雙分流首頁、/panel/personal 個人檔案＋歌單、全站入口去重與深層錨點重新整理還原。"""
    import os
    import tempfile
    import shutil
    import subprocess
    import cogs.database as db

    tmpdir = tempfile.mkdtemp()
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    db.DB_FILE = os.path.join(tmpdir, 'panel_split_test.db')
    db._db_initialized = False
    db._wal_initialized = False

    try:
        db.init_db()
        client = app.test_client()

        # 1. 一般管理員登入：檢查 /panel 首頁與全站頂部頭像選單已去重（無 dropdown-profile-link 與 dropdown-personal-link）
        assert client.get('/api/auth/dev-login?role=admin').status_code == 302
        for route in ['/', '/docs', '/commit', '/terms', '/privacy', '/panel', '/panel/guild', '/panel/personal']:
            res = client.get(route)
            assert res.status_code == 200
            page_html = res.data.decode('utf-8')
            assert 'dropdown-profile-link' not in page_html, f'{route} 不應保留重複的個人主頁入口'
            assert 'dropdown-personal-link' not in page_html, f'{route} 不應保留重複的個人設定入口'
            assert 'btn-dropdown-personal' not in page_html, f'{route} 不應保留重複的個人設定按鈕'

        # 檢查 /panel 首頁僅含伺服器設定與個人設定兩大導向入口，且無英文 Control Panel 標籤
        home_html = client.get('/panel').data.decode('utf-8')
        assert 'id="view-panel-home"' in home_html
        assert 'class="panel-hub-title">控制面板</h1>' in home_html
        assert '>Control Panel<' not in home_html
        assert 'href="/panel/guild"' in home_html
        assert 'href="/panel/personal"' in home_html

        # 檢查擁有者登入時全站頂部皆使用統一的金色 SVG 皇冠，無不一致的 emoji 皇冠
        owner_check_client = app.test_client()
        assert owner_check_client.get('/api/auth/dev-login?role=owner').status_code == 302
        for route in ['/', '/docs', '/commit', '/terms', '/privacy', '/panel']:
            o_html = owner_check_client.get(route).data.decode('utf-8')
            assert 'class="crown-icon"' in o_html, f'{route} 應使用統一 SVG 皇冠圖示'
            assert '👑 BOT OWNER' not in o_html, f'{route} 下拉選單不應殘留 emoji 皇冠'

        # 檢查尚未申請個人檔案時的 /panel/personal 顯示申請入口
        personal_locked_html = client.get('/panel/personal').data.decode('utf-8')
        assert 'id="sidebar-personal-nav"' in personal_locked_html
        assert 'data-personal-tab="tab-personal-profile"' in personal_locked_html
        assert 'data-personal-tab="tab-personal"' in personal_locked_html
        assert 'id="btn-apply-personal-profile"' in personal_locked_html
        assert 'href="/support?category=profile"' in personal_locked_html

        # 提交申請單據後應顯示審核中與單據編號
        tid = db.create_support_ticket('888888888888888888', 'Server_Admin', '伺服器管理員', 'profile_request', '申請個人主頁詳細理由測試至少十字')
        personal_pending_html = client.get('/panel/personal').data.decode('utf-8')
        assert f'#{tid}' in personal_pending_html
        assert '申請審核中' in personal_pending_html

        # 授權後應直接顯示專屬個人主頁網址與編輯器連結
        db.grant_profile_permission('888888888888888888', 'owner', '測試授權')
        personal_auth_html = client.get('/panel/personal').data.decode('utf-8')
        assert 'id="btn-open-personal-profile"' in personal_auth_html
        assert '/profile/@server_admin' in personal_auth_html
        assert 'id="btn-copy-personal-profile-url"' in personal_auth_html

        # 2. Node.js 沙箱實測深層錨點：重新整理後精準還原伺服器分頁、個人設定子分頁與管理員設定子分頁
        node_bin = shutil.which('node')
        assert node_bin is not None
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        panel_js_path = os.path.join(root_dir, 'static', 'js', 'panel.js')

        anchor_script = r"""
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
    this.style = { display: '' };
    this.attrs = {};
    this.listeners = {};
    this.children = [];
    this.textContent = '';
    this.innerHTML = '';
    this.scrolled = false;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(evt) {
    (this.listeners[evt.type] || []).forEach((fn) => fn(evt));
  }
  appendChild(c) { this.children.push(c); return c; }
  querySelector(sel) {
    if (sel === 'span') return this.children.find((c) => c.tagName === 'SPAN') || null;
    return null;
  }
  querySelectorAll() { return []; }
  scrollIntoView() { this.scrolled = true; }
  remove() {}
}

function runScenario({ pathname, hash }) {
  const byId = new Map();
  const reg = (tag, id) => { const el = new FakeElement(tag, id); if (id) byId.set(id, el); return el; };

  reg('div', 'toast-container');
  const viewPanelHome = reg('section', 'view-panel-home');
  const viewServerSelection = reg('section', 'view-server-selection');
  const viewServerSettings = reg('div', 'view-server-settings');
  viewServerSettings.style.display = 'none';
  reg('div', 'bot-invite-banner');
  reg('span', 'active-server-display');
  reg('span', 'active-server-id-display');
  const btnBack = reg('button', 'btn-back-to-servers');
  const btnBackSpan = reg('span', '');
  btnBackSpan.textContent = '返回伺服器選擇';
  btnBack.appendChild(btnBackSpan);

  const chip = reg('div', '');
  chip.classList.add('server-chip');
  chip.setAttribute('data-guild-id', '222222222222222222');
  chip.setAttribute('data-guild-name', '示範伺服器');
  chip.setAttribute('data-bot-in', 'true');

  const navWelcome = reg('button', ''); navWelcome.classList.add('nav-tab'); navWelcome.setAttribute('data-tab', 'tab-welcome');
  const navRr = reg('button', ''); navRr.classList.add('nav-tab'); navRr.setAttribute('data-tab', 'tab-reaction-roles');

  const tabWelcome = reg('div', 'tab-welcome'); tabWelcome.classList.add('tab-pane');
  const tabRr = reg('div', 'tab-reaction-roles'); tabRr.classList.add('tab-pane');
  const tabPersonalProfile = reg('div', 'tab-personal-profile'); tabPersonalProfile.classList.add('tab-pane');
  const tabPersonal = reg('div', 'tab-personal'); tabPersonal.classList.add('tab-pane');
  const tabOwner = reg('div', 'tab-owner'); tabOwner.classList.add('tab-pane');
  const savedCard = reg('div', 'personal-saved-card');

  const pBtnProfile = reg('button', ''); pBtnProfile.classList.add('personal-subtab-btn'); pBtnProfile.setAttribute('data-personal-tab', 'tab-personal-profile');
  const pBtnPlaylist = reg('button', ''); pBtnPlaylist.classList.add('personal-subtab-btn'); pBtnPlaylist.setAttribute('data-personal-tab', 'tab-personal');

  reg('div', 'owner-active-tag');
  reg('h2', 'owner-active-title');
  reg('div', 'list-profile-permissions');
  reg('div', 'list-profile-applications');
  const oBtnBase = reg('button', ''); oBtnBase.classList.add('owner-subtab-btn', 'active'); oBtnBase.setAttribute('data-subtab', 'owner-sub-economy-base'); oBtnBase.setAttribute('data-tag', 'Economy Settings'); oBtnBase.setAttribute('data-title', '基礎與簽到設定');
  const oBtnAuth = reg('button', ''); oBtnAuth.classList.add('owner-subtab-btn'); oBtnAuth.setAttribute('data-subtab', 'owner-sub-profile-auth'); oBtnAuth.setAttribute('data-tag', 'Profile Authorization'); oBtnAuth.setAttribute('data-title', '編輯權限與申請審核');
  const oPaneBase = reg('div', 'owner-sub-economy-base'); oPaneBase.classList.add('owner-subpane', 'active');
  const oPaneAuth = reg('div', 'owner-sub-profile-auth'); oPaneAuth.classList.add('owner-subpane');

  const docListeners = {};
  const fetchUrls = [];
  let currentPath = pathname;
  let currentHash = hash;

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
        if (sel === '#sidebar-owner-nav .owner-subtab-btn.active') return [oBtnBase, oBtnAuth].find((b) => b.classList.contains('active')) || null;
        return null;
      },
      querySelectorAll: (sel) => {
        if (sel === '.server-chip') return [chip];
        if (sel === '.nav-tab') return [navWelcome, navRr];
        if (sel === '.tab-pane') return [tabWelcome, tabRr, tabPersonalProfile, tabPersonal, tabOwner];
        if (sel === '.personal-subtab-btn') return [pBtnProfile, pBtnPlaylist];
        if (sel === '.owner-subtab-btn') return [oBtnBase, oBtnAuth];
        if (sel === '.owner-subpane') return [oPaneBase, oPaneAuth];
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
    fetch: (url) => {
      fetchUrls.push(url);
      return Promise.resolve({ ok: true, json: async () => ({ status: 'ok', channels: [], roles: [], members: [], emojis: [], commands: [], reaction_roles_messages: [], manage: { msg_history: {}, warnings: [] }, permissions: [], tickets: [], blocked_users: [], playlist: null, saved_playlists: [] }) });
    },
  };
  sandbox.global = sandbox;

  const code = fs.readFileSync(process.argv[1], 'utf-8');
  vm.runInNewContext(code, sandbox);
  (docListeners['DOMContentLoaded'] || []).forEach((fn) => fn());

  return {
    byId, viewPanelHome, viewServerSelection, viewServerSettings, btnBackSpan,
    tabWelcome, tabRr, tabPersonalProfile, tabPersonal, tabOwner, savedCard,
    pBtnProfile, pBtnPlaylist, oBtnAuth, oPaneAuth, navRr, fetchUrls,
    getUrl: () => `${currentPath}${currentHash}`,
  };
}

// 場景 A：重新整理 /panel/guild#guild-222222222222222222/reaction-roles 直接還原表符身分組分頁
const sA = runScenario({ pathname: '/panel/guild', hash: '#guild-222222222222222222/reaction-roles' });
assert.strictEqual(sA.viewServerSettings.style.display, 'block');
assert.strictEqual(sA.tabRr.classList.contains('active'), true);
assert.strictEqual(sA.navRr.classList.contains('active'), true);
assert.strictEqual(sA.btnBackSpan.textContent, '返回伺服器選擇');
assert.strictEqual(sA.getUrl(), '/panel/guild#guild-222222222222222222/reaction-roles');
assert.ok(sA.fetchUrls.includes('/api/panel/guild/222222222222222222/data'));

// 場景 B：重新整理 /panel/personal#saved-playlists 自動切入個人歌單並捲動至收藏歌單卡
const sB = runScenario({ pathname: '/panel/personal', hash: '#saved-playlists' });
assert.strictEqual(sB.viewServerSettings.classList.contains('personal-mode'), true);
assert.strictEqual(sB.tabPersonal.classList.contains('active'), true);
assert.strictEqual(sB.pBtnPlaylist.classList.contains('active'), true);
assert.strictEqual(sB.btnBackSpan.textContent, '返回控制面板');
assert.ok(sB.fetchUrls.includes('/api/panel/user/playlist'));

// 場景 C：重新整理 /panel/owner#profile-auth 自動開啟編輯權限與申請審核並更新右側標題與載入資料
const sC = runScenario({ pathname: '/panel/owner', hash: '#profile-auth' });
assert.strictEqual(sC.viewServerSettings.classList.contains('owner-mode'), true);
assert.strictEqual(sC.tabOwner.classList.contains('active'), true);
assert.strictEqual(sC.oBtnAuth.classList.contains('active'), true);
assert.strictEqual(sC.oPaneAuth.classList.contains('active'), true);
assert.strictEqual(sC.byId.get('owner-active-tag').textContent, 'Profile Authorization');
assert.strictEqual(sC.byId.get('owner-active-title').textContent, '編輯權限與申請審核');
assert.ok(sC.fetchUrls.includes('/api/panel/owner/profile-permissions'));
"""
        proc = subprocess.run(
            [node_bin, '-e', anchor_script, panel_js_path],
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
        assert proc.returncode == 0, f'Node.js deep-anchor test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}'
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)









def test_dev_login_disabled_without_flag():
    """未設定 ENABLE_DEV_LOGIN 且非測試模式時，模擬登入端點必須回傳 404 且不建立 Session。"""
    original_flag = _os.environ.pop('ENABLE_DEV_LOGIN', None)
    original_testing = app.testing
    app.testing = False
    try:
        client = app.test_client()
        res = client.get('/api/auth/dev-login?role=owner')
        assert res.status_code == 404
        with client.session_transaction() as sess:
            assert 'user' not in sess
    finally:
        app.testing = original_testing
        if original_flag is not None:
            _os.environ['ENABLE_DEV_LOGIN'] = original_flag


def _phase2_temp_db():
    """建立隔離之暫存 SQLite 資料庫，回傳 (tmpdir, 還原函式)。"""
    import shutil
    import tempfile
    import cogs.database as db

    tmpdir = tempfile.mkdtemp(prefix='test_panel_phase2_')
    orig = (db.DB_FILE, db._db_initialized, db._wal_initialized)
    db.DB_FILE = _os.path.join(tmpdir, 'test_phase2.db')
    db._db_initialized = False
    db._wal_initialized = False
    db.init_db()

    def _restore():
        db.DB_FILE, db._db_initialized, db._wal_initialized = orig
        shutil.rmtree(tmpdir, ignore_errors=True)

    return tmpdir, _restore


def test_oauth_callback_requires_matching_state():
    """OAuth 回呼缺少 Session state 或 state 不符時必須拒絕（防登入 CSRF），且不得建立登入 Session。"""
    client = app.test_client()
    res = client.get('/api/auth?code=fake_code&state=attacker_state')
    assert res.status_code == 200
    assert 'CSRF' in res.data.decode('utf-8')
    with client.session_transaction() as sess:
        assert 'user' not in sess

    with client.session_transaction() as sess:
        sess['oauth_state'] = 'expected_state'
    res_bad = client.get('/api/auth?code=fake_code&state=wrong_state')
    assert 'CSRF' in res_bad.data.decode('utf-8')
    with client.session_transaction() as sess:
        # state 為一次性，驗證後即移除
        assert 'oauth_state' not in sess
        assert 'user' not in sess


def test_settings_api_rejects_malformed_ids_without_500():
    """歡迎、點歌、自動回覆與個人歌單 API 收到格式錯誤的 ID 或編號時應回傳 4xx 而非 500。"""
    _tmp, restore = _phase2_temp_db()
    orig_bot = app.config.get('BOT')
    try:
        app.config['BOT'] = None
        client = app.test_client()
        client.get('/api/auth/dev-login?role=admin')
        gid = '222222222222222222'

        res = client.post(f'/api/panel/guild/{gid}/welcome', json={'welcome_channel_id': 'abc'})
        assert res.status_code == 400 and '格式無效' in res.get_json()['message']
        res = client.post(f'/api/panel/guild/{gid}/music', json={'music_channel_id': '12x'})
        assert res.status_code == 400
        res = client.post(f'/api/panel/guild/{gid}/auto-reply/save', json={
            'name': 'r', 'keywords': ['k'], 'replies': ['v'], 'channel_id': 'nope',
        })
        assert res.status_code == 400
        res = client.post(f'/api/panel/guild/{gid}/auto-reply/toggle', json={'id': 'abc'})
        assert res.status_code == 404

        assert client.post('/api/panel/user/playlist', json={'name': '測試歌單'}).status_code == 200
        res = client.put('/api/panel/user/playlist', json={'action': 'remove_track', 'index': 'x'})
        assert res.status_code == 400
        res = client.put('/api/panel/user/playlist', json={'action': 'reorder_track', 'from_index': None, 'to_index': 'b'})
        assert res.status_code == 400
        # 整批曲目清單不可夾帶歌單中不存在的新曲目
        res = client.put('/api/panel/user/playlist', json={'tracks': [{'title': '偽造', 'uri': 'https://evil.example/x', 'is_stream': True}]})
        assert res.status_code == 400
        res = client.put('/api/panel/user/playlist', json={'tracks': []})
        assert res.status_code == 200
    finally:
        app.config['BOT'] = orig_bot
        restore()


def test_settings_api_rejects_ids_from_other_guilds():
    """機器人在線時，頻道與身分組 ID 必須屬於目標伺服器。"""
    from types import SimpleNamespace

    _tmp, restore = _phase2_temp_db()
    orig_bot = app.config.get('BOT')
    try:
        gid = '222222222222222222'
        own_channel = SimpleNamespace(id=500000000000000001)
        fake_guild = SimpleNamespace(
            id=int(gid),
            get_channel=lambda cid: own_channel if int(cid) == own_channel.id else None,
            get_role=lambda rid: None,
        )
        app.config['BOT'] = SimpleNamespace(
            guilds=[fake_guild],
            get_guild=lambda g: fake_guild if int(g) == int(gid) else None,
            get_cog=lambda name: None,
        )
        client = app.test_client()
        client.get('/api/auth/dev-login?role=admin')

        res = client.post(f'/api/panel/guild/{gid}/music', json={'music_channel_id': '999999999999999999'})
        assert res.status_code == 400 and '不屬於此伺服器' in res.get_json()['message']
        res = client.post(f'/api/panel/guild/{gid}/music', json={'music_channel_id': str(own_channel.id)})
        assert res.status_code == 200
        res = client.post(f'/api/panel/guild/{gid}/welcome', json={'auto_role_id': '123456789012345678'})
        assert res.status_code == 400
    finally:
        app.config['BOT'] = orig_bot
        restore()


def test_reaction_role_validation_blocks_privilege_escalation():
    """表符身分組不可設定 @everyone、整合身分組，或位階不低於機器人／操作者最高身分組的身分組；
    且頻道查詢不得取得其他伺服器的頻道。"""
    import asyncio
    import threading
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import discord
    import cogs.panel_bp as panel_bp_mod

    class _Role:
        def __init__(self, rid, name, position, managed=False, default=False):
            self.id, self.name, self.position, self.managed, self._default = rid, name, position, managed, default

        def is_default(self):
            return self._default

        def __ge__(self, other):
            return self.position >= other.position

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    _tmp, restore = _phase2_temp_db()
    orig_bot = app.config.get('BOT')
    try:
        gid = '222222222222222222'
        admin_uid = 888888888888888888  # dev-login role=admin 之使用者 ID
        roles = {
            1: _Role(1, '@everyone', 0, default=True),
            2: _Role(2, '成員', 2),
            3: _Role(3, '整合', 3, managed=True),
            4: _Role(4, '管理員', 6),
            5: _Role(5, '機器人', 8),
        }
        actor = SimpleNamespace(id=admin_uid, top_role=roles[4])
        fake_guild = SimpleNamespace(
            id=int(gid),
            owner_id=1,
            me=SimpleNamespace(top_role=roles[5]),
            get_role=lambda rid: roles.get(int(rid)),
            get_member=lambda uid: actor if int(uid) == admin_uid else None,
        )
        app.config['BOT'] = SimpleNamespace(
            loop=loop,
            guilds=[fake_guild],
            get_guild=lambda g: fake_guild if int(g) == int(gid) else None,
        )

        with app.test_request_context():
            from flask import session
            session['user'] = {'id': str(admin_uid)}
            check = panel_bp_mod._validate_reaction_role_ids
            assert check(gid, [2]) is None
            assert '不屬於此伺服器' in check(gid, [99])
            assert '系統或整合' in check(gid, [1])
            assert '系統或整合' in check(gid, [3])
            assert '您的最高身分組' in check(gid, [4])
            assert '機器人最高身分組' in check(gid, [5])

        # 頻道查詢：快取未命中時只接受同一伺服器的頻道
        foreign = MagicMock(spec=discord.TextChannel)
        foreign.guild = SimpleNamespace(id=777)

        async def _fetch_foreign(cid):
            return foreign

        guild_for_fetch = SimpleNamespace(id=int(gid), get_channel=lambda cid: None, fetch_channel=_fetch_foreign)
        resolved = asyncio.run_coroutine_threadsafe(
            panel_bp_mod._resolve_guild_text_channel(guild_for_fetch, 123), loop
        ).result(timeout=5)
        assert resolved is None
    finally:
        app.config['BOT'] = orig_bot
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        restore()


def test_security_headers_and_secure_session_cookie_config():
    client = app.test_client()
    res = client.get('/')
    assert res.headers.get('X-Content-Type-Options') == 'nosniff'
    assert res.headers.get('X-Frame-Options') == 'SAMEORIGIN'
    assert "frame-ancestors 'self'" in (res.headers.get('Content-Security-Policy') or '')
    assert res.headers.get('Referrer-Policy') == 'strict-origin-when-cross-origin'
    assert 'SESSION_COOKIE_SECURE' in app.config


def test_support_ticket_category_whitelist_and_rate_limit():
    from unittest.mock import patch
    import cogs.profile_bp as profile_bp_mod

    _tmp, restore = _phase2_temp_db()
    try:
        profile_bp_mod._rate_limit_hits.clear()
        client = app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = {'id': '555555555555555555', 'username': 'tester', 'global_name': 'Tester'}

        res = client.post('/api/support/submit', json={'category': 'spam_category', 'reason': '這是一段足夠長度的說明文字'})
        assert res.status_code == 400

        with patch.object(profile_bp_mod, 'send_support_dm_to_owner'):
            codes = [
                client.post('/api/support/submit', json={'category': 'bug_report', 'reason': f'第 {i} 次回報的詳細說明文字'}).status_code
                for i in range(4)
            ]
        assert codes[:3] == [200, 200, 200]
        assert codes[3] == 429
    finally:
        profile_bp_mod._rate_limit_hits.clear()
        restore()


def test_all_pages_use_shared_site_shell():
    """全站頂部導覽列只能來自 _site_shell.html，避免各頁複製後逐漸漂移。"""
    import os
    tpl_dir = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'templates')
    for name in ['index', 'commit', 'login_error', 'privacy', 'terms', 'panel', 'profile', 'docs', 'support', 'profile_404', 'profile_prompt']:
        src = open(os.path.join(tpl_dir, f'{name}.html'), encoding='utf-8').read()
        assert "{% include '_site_shell.html' %}" in src, name
        assert '<header class="site-topbar"' not in src, f'{name} 不可再內嵌頂部導覽列'
        assert 'id="site-nav-drawer"' not in src, f'{name} 不可再內嵌導覽抽屜'

    client = app.test_client()
    html = client.get('/api/auth?error=access_denied').get_data(as_text=True)
    assert "window.location.href='/login?next='" in html
    assert 'class="topbar-logo"' in html and 'width="32" height="32"' in html


def test_support_confirm_modal_layering_and_limits():
    tpl = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'templates', 'support.html')
    src = open(tpl, encoding='utf-8').read()
    # 彈窗須高於頂部導覽列 (z-index 215) 與下拉選單 (220)
    assert 'z-index: 300; display: none;' in src
    assert 'role="dialog" aria-modal="true" aria-labelledby="modal-confirm-submit-title"' in src
    assert 'maxlength="3000"' in src and 'maxlength="2000"' not in src
    assert 'submitBtnOriginalHtml' in src
    assert "e.key === 'Escape'" in src


def test_panel_form_rules_autocomplete_and_danger():
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    skip = {'hidden', 'checkbox', 'radio', 'color', 'range', 'file', 'submit', 'button'}
    for m in re.finditer(r'<(input|textarea)\b[^>]*>', html):
        tag = m.group(0)
        t = re.search(r'type="([^"]+)"', tag)
        if (t.group(1) if t else 'text') in skip:
            continue
        assert 'autocomplete="off"' in tag, f'缺少 autocomplete="off"：{tag[:80]}'
    for bid in ['btn-clear-welcome', 'btn-clear-music', 'btn-reset-ai', 'btn-clear-manage-msg-history']:
        assert f'id="{bid}" class="btn btn-clear-setting danger"' in html, bid


def test_panel_js_session_expiry_and_unsaved_leave_guards():
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    js = open(_os.path.join(base, 'static', 'js', 'panel.js'), encoding='utf-8').read()
    assert 'function handleSessionExpired()' in js
    assert 'res.status === 401' in js
    assert "window.addEventListener('beforeunload'" in js


def test_bot_default_ai_ranges_match_guild_ranges():
    import cogs.database as db
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    assert 'min="0.0" max="1.0"' in html and 'id="bot-default-ai-max-tokens" class="form-control" min="100"' in html
    _tmp, restore = _phase2_temp_db()
    try:
        db.save_bot_default_settings({'ai_temperature': 1.8, 'ai_max_tokens': 120})
        defs = db.get_bot_default_settings()
        assert defs['ai_temperature'] == 1.0
        assert defs['ai_max_tokens'] == 120
    finally:
        restore()


def test_web_server_loads_dotenv_before_reading_secret_key():
    """main.py 於 import web_server 之後才載入 .env，web_server 須自行先載入，否則密鑰會被誤判為未設定。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    src = open(_os.path.join(base, 'cogs', 'web_server.py'), encoding='utf-8').read()
    load_pos = src.find("load_dotenv(os.path.join(BASE_DIR, '.env'))")
    secret_pos = src.find("_configured_secret = ")
    assert 0 <= load_pos < secret_pos
    assert 'except UnicodeEncodeError' in src


def test_panel_modals_have_dialog_semantics_and_focus_management():
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    js = open(_os.path.join(base, 'static', 'js', 'panel.js'), encoding='utf-8').read()
    backdrops = re.findall(r'<div id="([^"]+)" class="modal-backdrop"[^>]*>', html)
    assert len(backdrops) >= 6, backdrops
    for m in re.finditer(r'<div id="([^"]+)" class="modal-backdrop"([^>]*)>', html):
        attrs = m.group(2)
        assert re.search(r'role="(alert)?dialog"', attrs), m.group(1)
        assert 'aria-modal="true"' in attrs, m.group(1)
        label = re.search(r'aria-labelledby="([^"]+)"', attrs)
        assert label and f'id="{label.group(1)}"' in html, m.group(1)
    for m in re.finditer(r'<button[^>]*class="btn-close-modal"[^>]*>', html):
        assert 'aria-label="關閉"' in m.group(0), m.group(0)
    # 焦點移入、Tab 鎖定、關閉後還原焦點，且於無 MutationObserver 的環境下不拋錯
    assert 'modalOpeners.set(target, active)' in js
    assert "if (e.key !== 'Tab') return;" in js
    assert "typeof MutationObserver === 'function'" in js
    assert "e.key === 'Escape' && isModalVisible(modalBlockConfirm)" in js


def test_panel_sidebar_tabs_and_server_cards_keyboard_accessible():
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    js = open(_os.path.join(base, 'static', 'js', 'panel.js'), encoding='utf-8').read()
    for m in re.finditer(r'<button class="nav-tab[^"]*"[^>]*>', html):
        assert 'type="button"' in m.group(0), m.group(0)
    assert 'id="sidebar-server-nav" aria-label=' in html
    assert 'class="server-chip server-select-card" role="button" tabindex="0"' in html
    for call in ["'.nav-tab', 'data-tab'", "'.personal-subtab-btn', 'data-personal-tab'", "'.owner-subtab-btn', 'data-subtab'"]:
        assert f'enhanceSidebarTablist(' in js and call in js, call
    assert "btn.setAttribute('aria-selected'" in js
    assert "e.key === 'ArrowDown'" in js and "e.key === 'Home'" in js


def test_panel_labels_are_linked_to_controls():
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    for m in re.finditer(r'<label\b[^>]*\bfor="([^"]+)"', html):
        assert m.group(1) in ids, f'label for 指向不存在的 id：{m.group(1)}'
    lines = html.split('\n')
    for i, line in enumerate(lines):
        m = re.search(r'<label(?![^>]*\bfor=)[^>]*>.*</label>', line)
        if not m:
            continue
        nxt = '\n'.join(lines[i + 1:i + 3])
        assert not re.match(r'\s*<(input|select|textarea)\b[^>]*\bid=', nxt), f'第 {i + 1} 行 label 未以 for 連結：{line.strip()[:60]}'


def test_css_reduced_motion_and_focus_visible():
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    common = open(_os.path.join(base, 'static', 'css', 'common.css'), encoding='utf-8').read()
    panel = open(_os.path.join(base, 'static', 'css', 'panel.css'), encoding='utf-8').read()
    assert '@media (prefers-reduced-motion: reduce)' in common
    assert 'animation-iteration-count: 1 !important' in common
    assert 'button:focus-visible' in common and '[role="tab"]:focus-visible' in common
    assert '.server-select-card:focus-visible' in panel and '.nav-tab:focus-visible' in panel


def test_site_nav_single_escape_handler_closes_top_layer_only():
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    js = open(_os.path.join(base, 'static', 'js', 'site-nav.js'), encoding='utf-8').read()
    assert js.count("'Escape'") == 1, '應僅保留一個 ESC 處理器'
    assert 'isModalDialogOpen()' in js
    assert 'userBtn.focus()' in js and 'menuBtn.focus()' in js


def test_escape_html_keeps_zero_and_owner_profile_ids_centralized():
    import cogs.profile_bp as pb
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    for rel in (('static', 'js', 'panel.js'), ('static', 'js', 'profile.js')):
        js = open(_os.path.join(base, *rel), encoding='utf-8').read()
        assert 'if (str === null || str === undefined) return' in js, rel
        assert "function escapeHtml(str) {\n    if (!str) return '';" not in js, rel
    html = open(_os.path.join(base, 'templates', 'profile.html'), encoding='utf-8').read()
    assert '941935836189065236' not in html and 'owner_profile_flag' in html
    assert pb.is_bot_owner_profile('941935836189065236', 'someone')
    assert pb.is_bot_owner_profile('123', '@PatrickSu')
    assert not pb.is_bot_owner_profile('123', 'visitor')
    old = _os.environ.get('PROFILE_OWNER_IDS')
    _os.environ['PROFILE_OWNER_IDS'] = '555, 666'
    try:
        assert pb.is_bot_owner_profile('666', 'visitor')
    finally:
        if old is None:
            _os.environ.pop('PROFILE_OWNER_IDS', None)
        else:
            _os.environ['PROFILE_OWNER_IDS'] = old


def test_static_gzip_cache_covers_large_bundles_and_uptime_lock_released():
    import cogs.web_server as ws
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    for name in ('panel.js', 'profile.js'):
        size = _os.path.getsize(_os.path.join(base, 'static', 'js', name))
        assert size <= ws._STATIC_GZIP_CACHE_MAX_FILE_BYTES, name

    seen = {}
    original_fetch = ws._fetch_uptime_data_uncached
    original_data = dict(ws._uptime_cache)

    def fake_fetch():
        seen['cache_lock_held'] = ws._uptime_cache_lock.locked()
        return {'status': 'unconfigured', 'message': 'x'}

    ws._fetch_uptime_data_uncached = fake_fetch
    ws._uptime_cache.update({'data': None, 'timestamp': 0.0, 'refreshing': False})
    try:
        assert ws._fetch_uptime_data()['status'] == 'unconfigured'
        assert seen['cache_lock_held'] is False
    finally:
        ws._fetch_uptime_data_uncached = original_fetch
        ws._uptime_cache.clear()
        ws._uptime_cache.update(original_data)


def test_bot_live_profile_fetch_failure_cooldown_skips_repeat_stall():
    import types
    import cogs.panel_bp as pbp
    calls = {'n': 0}

    def fake_run(coro, timeout=15):
        calls['n'] += 1
        coro.close()
        raise TimeoutError('slow discord')

    fake_bot = types.SimpleNamespace(
        user=types.SimpleNamespace(id=42),
        fetch_user=lambda *_: None,
        loop=types.SimpleNamespace(is_running=lambda: True),
        http=None,
    )
    original_run = pbp.run_coroutine_threadsafe
    pbp.run_coroutine_threadsafe = fake_run
    pbp._invalidate_bot_profile_cache()
    try:
        with app.app_context():
            app.config['BOT'] = fake_bot
            assert pbp._fetch_bot_live_profile_assets('1', None) == ({}, {})
            assert pbp._fetch_bot_live_profile_assets('1', None) == ({}, {})
            assert calls['n'] == 1, '冷卻期間不應再次同步等待 Discord REST'
            pbp._invalidate_bot_profile_cache('1')
            pbp._fetch_bot_live_profile_assets('1', None)
            assert calls['n'] == 2, '儲存後清除快取應立即重新查詢'
    finally:
        pbp.run_coroutine_threadsafe = original_run
        pbp._invalidate_bot_profile_cache()
        app.config.pop('BOT', None)


def test_panel_command_list_follows_live_command_tree():
    import types
    import cogs.panel_bp as pbp

    def cmd(name, module, admin=False, description='說明'):
        perms = types.SimpleNamespace(value=8) if admin else None
        return types.SimpleNamespace(name=name, qualified_name=name, module=module,
                                     description=description, default_permissions=perms, root_parent=None)

    group = types.SimpleNamespace(name='ai_config', module='cogs.ai')
    sub = types.SimpleNamespace(name='persona', qualified_name='ai_config persona', module='cogs.ai',
                                description='子指令', default_permissions=None, root_parent=group)
    group.walk_commands = lambda: [sub]
    global_cmds = [cmd('ping', 'cogs.general'), cmd('music_seek', 'cogs.music'), group]
    owner_cmds = [cmd('node_kill', 'cogs.music', admin=True)]
    tree = types.SimpleNamespace(get_commands=lambda guild=None, type=None: owner_cmds if guild is not None else global_cmds)
    static = [
        {'name': '/ping', 'description': 'p', 'category': 'General', 'permission': '所有成員'},
        {'name': '/music_play', 'description': 'm', 'category': 'Music', 'permission': '所有成員'},
        {'name': '/ai_config', 'description': 'a', 'category': 'AI', 'permission': '所有成員'},
    ]
    with app.app_context():
        app.config['BOT'] = types.SimpleNamespace(tree=tree)
        try:
            merged = pbp._merge_live_slash_commands(list(static), '1477930950288478262', include_owner_guild=True)
            names = [c['name'] for c in merged]
            assert '/music_play' not in names, '已下架的指令應移除'
            assert '/ai_config' in names and '/ai_config persona' not in names, '群組已列出時不重複列子指令'
            seek = next(c for c in merged if c['name'] == '/music_seek')
            assert seek['permission'] == '所有成員'
            kill = next(c for c in merged if c['name'] == '/node_kill')
            assert kill['owner_guild_only'] and kill['permission'] == '管理員'
            hidden = pbp._merge_live_slash_commands(list(static), '1477930950288478262', include_owner_guild=False)
            assert '/node_kill' not in [c['name'] for c in hidden]
            app.config['BOT'] = types.SimpleNamespace(tree=types.SimpleNamespace(get_commands=lambda **_: []))
            assert pbp._merge_live_slash_commands(list(static), '1', include_owner_guild=False) == static
        finally:
            app.config.pop('BOT', None)


def test_fonts_sri_shared_fab_and_commit_link():
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    tdir = _os.path.join(base, 'templates')
    for name in _os.listdir(tdir):
        html = open(_os.path.join(tdir, name), encoding='utf-8').read()
        assert 'family=Roboto' not in html, name
        for m in re.finditer(r'<(script|link)\b[^>]*cdn\.jsdelivr\.net/npm/[^>]*>', html):
            assert 'integrity="sha384-' in m.group(0) and 'crossorigin="anonymous"' in m.group(0), m.group(0)[:80]
        if name in ('docs.html', 'terms.html', 'privacy.html', 'commit.html'):
            assert 'function setupSpecularHighlight' not in html, name
            assert '<body class="site-night" data-specular="' in html, name
    panel = open(_os.path.join(tdir, 'panel.html'), encoding='utf-8').read()
    assert 'family=Bangers' in panel and 'media="print" onload="this.media=\'all\'"' in panel
    assert 'id="back-to-top" data-fab-managed="page"' in panel
    nav = open(_os.path.join(base, 'static', 'js', 'site-nav.js'), encoding='utf-8').read()
    assert 'function setupSpecularHighlight(el)' in nav and "dataset.fabManaged !== 'page'" in nav
    res = app.test_client().get('/commits')
    assert res.status_code == 200
    assert 'https://github.com/Chien-JungSu/Discord-Bot/commits/main' in res.data.decode('utf-8')


def test_unused_css_rules_removed_but_library_classes_kept():
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    panel_css = open(_os.path.join(base, 'static', 'css', 'panel.css'), encoding='utf-8').read()
    profile_css = open(_os.path.join(base, 'static', 'css', 'profile.css'), encoding='utf-8').read()
    for sel in ('.panel-navbar', '.ai-pipeline-card', '.pipeline-step', '.auth-btn-visit'):
        assert sel not in panel_css, sel
    for sel in ('.mini-social-wrap', '.edit-social-link-item'):
        assert sel not in profile_css, sel
    # gridstack 於執行期才加上的類別不可誤刪
    assert '.ui-resizable-handle' in profile_css and 'ui-draggable-dragging' in profile_css
    assert panel_css.count('{') == panel_css.count('}')


def test_fluid_typography_uses_rem_based_clamp():
    """字體大小以 clamp(最小 rem, rem + vw, 最大 rem) 流動縮放：中間值含 rem 才能隨瀏覽器縮放，
    且原本斷點才縮小的字級已改由 clamp 處理，不應再於媒體查詢中重複覆寫。"""
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    css_dir = _os.path.join(base, 'static', 'css')
    pattern = re.compile(r'font-size:\s*clamp\(([^;]+)\);')
    total = 0
    for name in ('common.css', 'index.css', 'home.css', 'docs.css', 'commit.css', 'panel.css', 'profile.css', 'state-card.css'):
        css = open(_os.path.join(css_dir, name), encoding='utf-8').read()
        for m in pattern.finditer(css):
            total += 1
            lo, mid, hi = [p.strip() for p in m.group(1).split(',')]
            assert lo.endswith('rem') and hi.endswith('rem'), (name, m.group(0))
            assert 'rem' in mid and 'vw' in mid, f'{name} 中間值需同時含 rem 與 vw：{m.group(0)}'
            assert float(lo[:-3]) < float(hi[:-3]), (name, m.group(0))
    assert total >= 30, total
    docs = open(_os.path.join(css_dir, 'docs.css'), encoding='utf-8').read()
    assert 'font-size: 20px' not in docs and 'font-size: 28px' not in docs
    commit = open(_os.path.join(css_dir, 'commit.css'), encoding='utf-8').read()
    assert '.commit-time-meta {\n    font-size: 0.78rem;' not in commit


def test_owner_official_playlists_api_and_ui():
    """官方歌單：僅 Bot 擁有者可管理（可建立多個），API 即時寫入且面板具備對應介面。"""
    from unittest.mock import patch
    import cogs.panel_bp as pbp

    _tmp, restore = _phase2_temp_db()
    try:
        base = '/api/panel/owner/official-playlists'
        anon = app.test_client()
        assert anon.get(base).status_code == 403
        admin = app.test_client()
        admin.get('/api/auth/dev-login?role=admin')
        assert admin.post(base, json={'name': 'X'}).status_code == 403
        assert 'owner-sub-official-playlists' not in admin.get('/panel').data.decode('utf-8')

        owner = app.test_client()
        owner.get('/api/auth/dev-login?role=owner')
        html = owner.get('/panel/owner').data.decode('utf-8')
        for token in ('owner-sub-official-playlists', 'form-create-official-playlist', 'id="official-playlists-list"',
                      'id="modal-official-playlist" class="modal-backdrop"',
                      'id="btn-delete-official-playlist" class="btn btn-clear-setting danger', 'form-add-official-track'):
            assert token in html, token
        assert 'select-official-playlist' not in html, '官方歌單改為摺疊列表＋彈窗，不再使用下拉選單'
        # 曲目編輯區只存在於彈窗內，不直接展開於分頁中
        pane = html[html.index('id="owner-sub-official-playlists"'):html.index('子分頁 5-1')]
        assert 'official-tracks-list' not in pane and 'form-add-official-track' not in pane

        assert owner.get(base).get_json()['playlists'] == []
        assert owner.post(base, json={'name': '  '}).status_code == 400
        r1 = owner.post(base, json={'name': '官方 A'}).get_json()
        r2 = owner.post(base, json={'name': '官方 B'}).get_json()
        assert r1['status'] == 'ok' and len(r2['playlists']) == 2
        pid = r1['selected_id']
        assert owner.post(base, json={'name': '官方 a'}).status_code == 400, '名稱重複應拒絕'

        fake = [{'title': 'S1', 'uri': 'https://youtu.be/aaaaaaaaaaa'}]
        with patch.object(pbp, '_resolve_playlist_track_query', return_value=(fake, False, None)):
            res = owner.post(f'{base}/{pid}/add-track', json={'query': 'S1'}).get_json()
            assert res['status'] == 'ok'
            dup = owner.post(f'{base}/{pid}/add-track', json={'query': 'S1'}).get_json()
            assert dup['status'] == 'warning'
        with patch.object(pbp, '_resolve_playlist_track_query',
                          return_value=([{'title': 'S2', 'uri': 'https://youtu.be/bbbbbbbbbbb'}], False, None)):
            owner.post(f'{base}/{pid}/add-track', json={'query': 'S2'})
        assert admin.post(f'{base}/{pid}/add-track', json={'query': 'S3'}).status_code == 403

        res = owner.put(f'{base}/{pid}', json={'action': 'reorder_track', 'from_index': 1, 'to_index': 0}).get_json()
        pl = next(p for p in res['playlists'] if p['id'] == pid)
        assert [t['title'] for t in pl['tracks']] == ['S2', 'S1']
        res = owner.put(f'{base}/{pid}', json={'action': 'remove_track', 'index': 0}).get_json()
        pl = next(p for p in res['playlists'] if p['id'] == pid)
        assert [t['title'] for t in pl['tracks']] == ['S1']
        assert owner.put(f'{base}/{pid}', json={'action': 'remove_track', 'index': 'x'}).status_code == 400
        assert owner.put(f'{base}/{pid}', json={'action': 'rename', 'name': '官方 B'}).status_code == 400
        res = owner.put(f'{base}/{pid}', json={'action': 'rename', 'name': '官方 A2'}).get_json()
        assert any(p['name'] == '官方 A2' for p in res['playlists'])

        assert admin.delete(f'{base}/{pid}').status_code == 403
        res = owner.delete(f'{base}/{pid}').get_json()
        assert res['status'] == 'ok' and len(res['playlists']) == 1
        assert owner.delete(f'{base}/{pid}').status_code == 404

        js = open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'static', 'js', 'panel.js'), encoding='utf-8').read()
        assert "'owner-sub-official-playlists': 'official-playlists'" in js
        assert 'bindImeSafeEnterSubmit(inputAddOfficialTrack' in js
        assert 'class="official-playlist-item"' in js and 'openOfficialPlaylistModal(' in js
        # 確認彈框疊在官方歌單彈窗上時，Escape 只關閉確認彈框
        assert '!isModalVisible(modalConfirm)) {' in js and '}, { capture: true });' in js
    finally:
        restore()


def test_home_page_dark_visual_and_command_demo():
    """首頁採獨立深色視覺（home.css），不載入玻璃擬態專用樣式；
    英雄區依各指令在 Discord 的實際操作流程演出，未啟用 JavaScript 時也有靜態訊息可看。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = app.test_client().get('/').data.decode('utf-8')
    assert 'css/home.css' in html and 'js/home.js' in html
    assert 'css/index.css' not in html and 'tailwind.output.css' not in html
    assert '<body class="page-home">' in html
    # 示範視窗對輔助科技隱藏，改由 figcaption 說明；一次只演示一種指令，靜態保底訊息一則
    assert 'class="chat-log" id="chat-log" aria-hidden="true"' in html
    assert 'class="chat-composer" id="chat-composer" aria-hidden="true"' in html
    assert 'id="chat-demo-caption"' in html
    assert html.count('<div class="dc-message">') == 1
    assert 'id="chat-composer"' in html and 'id="chat-input"' in html
    # 狀態句與正常運行率欄位
    assert 'id="status-sentence" aria-live="polite"' in html
    for key in ('24h', '7d', '30d', '90d'):
        assert f'id="uptime-{key}"' in html and f'id="bar-{key}"' in html

    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    # 四段示範皆存在，且使用與正式指令一致的名稱、選項與說明文字
    for fn in ('sceneWeather', 'sceneBus', 'sceneMusic', 'sceneGanhua'):
        assert f'async function {fn}()' in js, fn
    assert "['/weather', '查詢各縣市即時天氣']" in js
    assert "fillOption(caret, 'city'," in js
    assert "['/bus', '使用下拉式選單查詢台灣公車']" in js
    assert "'輸入公車路線'" in js and "'選擇縣市'" in js
    # /bus 結果使用 307 實際站名與方向，呼叫列與標籤沿用 Discord 繁中介面用語
    assert "'10. 北門街(黃石市場)'" in js and "'往板橋方向'" in js
    assert "'已使用'" in js and "'應用'" in js and "'(已編輯)'" in js
    assert "'只有您才能看到這個 • '" in js and "'刪除這則訊息'" in js
    assert "['/music_play', '播放音樂或歌單（query 與 playlist 擇一）']" in js
    assert "fillOption(caret, 'query'," in js
    assert "['/幹話', '隨機生成一句道地台灣幹話吐槽']" in js
    # 偏好減少動態效果時不播放、分頁隱藏或不在畫面內時暫停
    assert 'prefers-reduced-motion: reduce' in js
    assert 'IntersectionObserver' in js and 'document.hidden' in js
    # 指令選單打字時就地更新、不重建（避免閃爍）；每段示範結束整段淡出
    assert 'if (picker && signature === pickerSignature) return;' in js
    assert 'async function fadeOutLog()' in js and 'await fadeOutLog();' in js
    # 播放示範時先清空靜態訊息，從空白頻道開始
    assert 'chatLog.replaceChildren();\n    runDemo();' in js
    # /bus 的選單為僅自己可見的私人訊息，需帶藍色半透明底色
    assert "botReply(USERS.yuzu, '/bus', [cityBox, ephemeralNote()], true);" in js

    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    assert css.count('{') == css.count('}')
    assert 'prefers-reduced-motion' in css
    assert '--home-night: #0e1320;' in css
    assert '.dc-message.is-ephemeral {' in css and 'background: rgba(88, 101, 242, 0.05);' in css
    assert '.chat-log.is-leaving {' in css
    # 首頁導覽列寬度與內容區同寬、左右切齊
    # 首頁內容寬度與全站頂部導覽列相同（1040px），不再另外覆寫導覽列寬度
    assert '.page-home .site-topbar' not in css and 'max-width: 1040px;' in css.split('.home {', 1)[1].split('}', 1)[0]


def test_home_feature_groups_put_commands_in_matching_category():
    """首頁功能清單：/tts（語音頻道朗讀）歸在「一起玩」，/temp_message（限時訊息）歸在「查詢與小工具」，
    兩者都不屬於「管伺服器」。"""
    html = app.test_client().get('/').data.decode('utf-8')
    groups = {}
    for block in html.split('<div class="feature-group">')[1:]:
        title = block.split('<h3 class="home-h3">')[1].split('</h3>')[0]
        groups[title] = block.split('</ul>')[0]
    assert set(groups) == {'查詢與小工具', '管伺服器', '一起玩'}
    assert '/temp_message' in groups['查詢與小工具']
    assert '/tts' in groups['一起玩']
    assert '/tts' not in groups['查詢與小工具'] and '/temp_message' not in groups['管伺服器']
    # 三組數量相同，搭配 subgrid 讓各列橫向對齊
    assert [g.count('<li>') for g in groups.values()] == [5, 5, 5]
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    assert css.count('grid-template-rows: subgrid;') == 2


def test_home_demo_matches_real_command_definitions():
    """首頁示範的指令說明與選項必須和實際斜線指令定義一致，避免改了指令後示範過時。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    def read(name):
        return open(_os.path.join(base, 'cogs', name), encoding='utf-8').read()
    weather, bus, music, ganhua = read('weather.py'), read('bus.py'), read('music.py'), read('ganhua.py')
    assert 'name="weather", description="查詢各縣市即時天氣"' in weather
    assert 'city="請輸入縣市名稱（中英皆可，英文請確保首字母大寫）"' in weather
    assert "'請輸入縣市名稱（中英皆可，英文請確保首字母大寫）'" in js
    assert 'name="bus", description="使用下拉式選單查詢台灣公車"' in bus
    assert 'title="輸入公車路線"' in bus and 'placeholder="選擇縣市"' in bus
    assert '("臺北市", "Taipei"), ("新北市", "NewTaipei"), ("基隆市", "Keelung"), ("桃園市", "Taoyuan"),' in bus
    assert "['臺北市', '新北市', '基隆市', '桃園市', '新竹市']" in js
    assert 'placeholder="例如：307、紅2、藍20"' in bus and "'例如：307、紅2、藍20'" in js
    assert 'name="music_play", description="播放音樂或歌單（query 與 playlist 擇一）"' in music
    for opt in ('query="歌曲名稱、關鍵字或網址"', 'playlist="選擇歌單或輸入 6 碼分享碼"', 'shuffle="隨機排列歌單"'):
        assert opt in music, opt
        name, desc = opt.split('=', 1)
        assert f"['{name}', '{desc.strip(chr(34))}']" in js, opt
    assert 'name="幹話",' in ganhua and 'description="隨機生成一句道地台灣幹話吐槽"' in ganhua


def test_home_music_demo_song_edited_mark_and_silent_autoplay():
    """音樂示範：曲目為 Never Gonna Give You Up、面板每 5 秒編輯後出現「(已編輯)」；
    演示時嘗試播放站方放置的前奏音檔，被瀏覽器擋下或找不到音檔就安靜略過，不顯示聲音開關。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = app.test_client().get('/').data.decode('utf-8')
    assert 'chat-sound' not in html
    assert 'id="demo-audio" preload="none"' in html and 'audio/demo-intro.mp3' in html
    assert 'autoplay' not in html
    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    assert "id: 'dQw4w9WgXcQ'" in js and "author: 'Rick Astley'" in js
    assert "fillOption(caret, 'query', 'never gonna give you up')" in js
    assert 'if (i === 0) panelBody.appendChild(editedMark());' in js
    assert 'soundBtn' not in js
    # 被擋下時靜默；分頁隱藏或捲出畫面時不播放；找不到音檔後不再嘗試
    assert 'if (!demoAudio || audioMissing || !introActive || document.hidden || !demoVisible) return;' in js
    assert "demoAudio.play().catch(() => {" in js
    assert "demoAudio.addEventListener('error', () => { audioMissing = true; });" in js
    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    assert 'chat-sound' not in css


def test_home_demo_only_plays_while_mostly_in_view():
    """指令示範只在使用者看著時播放：大半在畫面內才計時，捲走就在原處凍結（音檔一起停），
    回來再接著跑；尚未看到前不先開演。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    assert "let demoVisible = !('IntersectionObserver' in window);" in js
    pause_fn = js.split('async function pause(ms) {', 1)[1].split('\n  }\n', 1)[0]
    assert 'if (!document.hidden && demoVisible) remaining -= slice;' in pause_fn
    assert 'entry.intersectionRect.height / base >= 0.6' in js
    assert '{ threshold: thresholds }' in js
    # 音檔不依牆上時間跳轉，而是停在原處後接著播
    assert 'introStartedAt' not in js and 'function resumeIntro()' in js
    assert 'progressBar((i + 1) * 5, SONG.length, 14)' in js
    # 淡出以固定格數結束後一定暫停（iOS Safari volume 唯讀，不能等音量歸零）
    fade = js.split('function fadeOutAudio() {', 1)[1].split('\n  }\n', 1)[0]
    assert 'if (step >= FADE_STEPS) {' in fade and 'demoAudio.pause();' in fade
    assert 'demoAudio.volume <= 0.01' not in js
    assert "demoAudio.addEventListener('playing', () => {" in js
    # 播放面板曲名是連到 YouTube 原影片的真實連結（示範區 aria-hidden，不進 Tab 順序）
    assert "h('a.dc-h2.is-link', {" in js
    assert "href: `https://www.youtube.com/watch?v=${SONG.id}`," in js
    assert "tabindex: '-1'," in js and "rel: 'noreferrer'," in js


def test_home_demo_header_notes_it_is_not_live():
    """示範視窗標題列在「閒聊大廳」右側以小字標示「指令演示非即時內容」。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = app.test_client().get('/').data.decode('utf-8')
    header = html.split('<div class="chat-header">', 1)[1].split('</div>', 1)[0]
    assert header.index('閒聊大廳') < header.index('<span class="chat-note">指令演示非即時內容</span>')
    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    assert 'margin-left: auto;' in css.split('.chat-note {', 1)[1].split('}', 1)[0]


def test_topbar_right_side_never_overflows_on_narrow_screens():
    """頂部列在窄螢幕不可把右側圖示與頭像擠出：左側可收縮、名稱可省略，極窄時只留 Logo。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    css = open(_os.path.join(base, 'static', 'css', 'common.css'), encoding='utf-8').read()
    left = css.split('.topbar-left {', 1)[1].split('}', 1)[0]
    assert 'flex: 1 1 auto;' in left and 'min-width: 0;' in left
    name = css.split('.topbar-name {', 1)[1].split('}', 1)[0]
    assert 'text-overflow: ellipsis;' in name and 'min-width: 0;' in name
    assert 'flex: none;' in css.split('.topbar-right {', 1)[1].split('}', 1)[0]
    narrow = css.split('@media (max-width: 360px) {', 1)[1].split('\n}\n', 1)[0]
    assert '.topbar-name {' in narrow and 'display: none;' in narrow


def test_home_chat_demo_never_clips_content_on_narrow_screens():
    """手機版指令示範：聊天視窗只設最小高度，內容較高時跟著長高；
    輸入框、選項值與進度條在窄螢幕換行，不以 nowrap／隱藏溢位裁掉文字。"""
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()

    def rule(selector):
        m = re.search(r'(?m)^' + re.escape(selector) + r' \{([^}]*)\}', css)
        assert m, selector
        return m.group(1)

    window = rule('.chat-window')
    assert 'min-height:' in window and not re.search(r'(?m)^\s*height:', window)
    assert 'mask-image' not in rule('.chat-log')
    assert 'overflow: hidden' not in rule('.chat-log')
    chat_input = rule('.chat-input')
    assert 'flex-wrap: wrap' in chat_input and 'nowrap' not in chat_input
    bars = rule('.dc-bars')
    assert 'nowrap' not in bars and 'overflow' not in bars
    assert 'max-width: 100%' in rule('.dc-opt') and 'min-width: 0' in rule('.dc-opt-value')


def test_home_hero_motion_layers_are_decorative_and_respect_reduced_motion():
    """首屏置中大標＋全寬示範；點陣舞台與指令跑馬燈只作裝飾（aria-hidden），
    即時數字、捲動傾斜、聚光卡片等動態互動在偏好減少動態效果時全部停用。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = app.test_client().get('/').data.decode('utf-8')
    assert '<div class="hero-stage" id="hero-stage" aria-hidden="true"></div>' in html
    assert '<span class="visually-hidden">炙彗JI器人</span><span class="title-chars" aria-hidden="true">' in html
    assert '<div class="cmd-ribbon" aria-hidden="true">' in html
    for key in ('guilds', 'users', 'latency', 'uptime'):
        assert f'id="stat-{key}"' in html
    for removed in ('hero-cmd', 'hero-avatar', 'hero-app-tag', 'hero-sky', 'hero-comet'):
        assert removed not in html

    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    reduced = css.split('@media (prefers-reduced-motion: reduce)', 1)[1].split('\n}\n', 1)[0]
    for selector in ('.title-chars > span', '.cmd-ribbon-track', '.home-hero-status.is-online .status-dot::after'):
        assert selector in reduced
    assert '.motion-ok .reveal' in css

    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    motion = js.split('// 4. 動態互動', 1)[1]
    assert "if (!reduceMotion) {\n    document.documentElement.classList.add('motion-ok');" in motion
    assert "(hover: hover) and (pointer: fine)" in motion
    assert 'if (reduceMotion || from === to)' in js



def test_home_has_no_repeated_status_sentence_or_docs_link():
    """首頁不重複敘述：狀態數字正常顯示時隱藏說明句（只在讀取中、失敗或離線時出現）；
    「看全部指令」只保留首屏按鈕一處。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = app.test_client().get('/').data.decode('utf-8')
    assert html.count('href="/docs">看全部指令</a>') == 1
    assert 'class="home-secondary" href="/docs"' in html
    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    assert '正在服務' not in js
    assert "setSentence(stats.connected ? '' : '機器人目前離線，連線恢復後這裡會自動更新。');" in js
    assert 'sentenceEl.hidden = !text;' in js


def test_all_pages_share_night_design_language():
    """首頁以外的頁面（個人主頁除外）都套用與首頁相同的夜空設計語言：
    body 加上 site-night、載入粉圓字體，並在各頁專屬樣式之後載入 night.css 以覆寫舊的玻璃擬態。"""
    import re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    tdir = _os.path.join(base, 'templates')
    for name in ('docs', 'terms', 'privacy', 'commit', 'panel', 'support', 'login_error', 'profile_404', 'profile_prompt'):
        html = open(_os.path.join(tdir, f'{name}.html'), encoding='utf-8').read()
        assert re.search(r'<body class="site-night[" ]', html), name
        assert 'family=Huninn' in html, name
        sheets = re.findall(r"filename='css/([a-z.-]+\.css)'", html)
        assert sheets[-1] == 'night.css', (name, sheets)
    profile = open(_os.path.join(tdir, 'profile.html'), encoding='utf-8').read()
    assert 'night.css' not in profile and 'site-night' not in profile

    css = open(_os.path.join(base, 'static', 'css', 'night.css'), encoding='utf-8').read()
    assert '.site-night .glass-ambient-backdrop {\n  display: none;' in css
    assert '--night: #0e1320;' in css and '--night-amber: #f2a516;' in css
    home = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    for token in ('#0e1320', '#151b2b', '#252e42', '#f2a516', '#8db4ff'):
        assert token in home and token in css, token
    # 夜空頁面的專屬樣式不再殘留舊的天藍色主色
    for sheet in ('panel', 'index', 'docs', 'commit'):
        text = open(_os.path.join(base, 'static', 'css', f'{sheet}.css'), encoding='utf-8').read().lower()
        assert '#38bdf8' not in text and 'rgba(56, 189, 248' not in text, sheet


def test_every_page_shares_topbar_width_and_footer():
    """全站頂部導覽列與頁尾同寬（1040px）並左右切齊；頁尾只有 _site_footer.html 一份，
    每頁都在 </body> 前引入，舊的置中頁尾與首頁專屬頁尾不再存在。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    tdir = _os.path.join(base, 'templates')
    footer = open(_os.path.join(tdir, '_site_footer.html'), encoding='utf-8').read()
    assert 'class="site-footer"' in footer and '© 2026 炙彗JI器人' in footer and 'nyanko.host' in footer
    pages = ['index', 'docs', 'terms', 'privacy', 'commit', 'panel', 'support', 'login_error',
             'profile', 'profile_404', 'profile_prompt']
    for name in pages:
        html = open(_os.path.join(tdir, f'{name}.html'), encoding='utf-8').read()
        assert html.count("{% include '_site_footer.html' %}") == 1, name
        tail = html.split("{% include '_site_footer.html' %}", 1)[1]
        assert tail.strip().startswith('</body>'), name
        for old in ('class="footer"', 'footer-line', 'home-footer', 'profile-footer'):
            assert old not in html, (name, old)
    common = open(_os.path.join(base, 'static', 'css', 'common.css'), encoding='utf-8').read()
    topbar = common.split('.site-topbar {', 1)[1].split('}', 1)[0]
    site_footer = common.split('.site-footer {', 1)[1].split('}', 1)[0]
    assert 'max-width: 1040px;' in topbar and 'max-width: 1040px;' in site_footer
    assert 'body:has(> .site-footer)' in common and 'margin: auto auto 0;' in site_footer
    for page in app.test_client().get('/').data.decode('utf-8'), app.test_client().get('/docs').data.decode('utf-8'):
        assert page.count('id="site-footer"') == 1



def test_home_status_numbers_count_up_only_after_first_scroll_into_view():
    """狀態區的數字（伺服器、成員、延遲、正常運行率與量條）等狀態區第一次捲進畫面才開始滾動；
    偏好減少動態效果或不支援 IntersectionObserver 時直接顯示；「1 小時 16 分」這類文字不換行。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    js = open(_os.path.join(base, 'static', 'js', 'home.js'), encoding='utf-8').read()
    assert "let statusSeen = reduceMotion || !statusSection || !('IntersectionObserver' in window);" in js
    assert 'statusObserver.disconnect();' in js and 'pendingCounts.forEach((run) => run());' in js
    count_to = js.split('function countTo(el, target) {', 1)[1].split('\n  }\n', 1)[0]
    assert 'whenStatusSeen(el,' in count_to
    set_uptime = js.split('function setUptime(key, raw) {', 1)[1].split('\n  }\n', 1)[0]
    # 量條寬度跟著百分比逐格長滿（同一段動畫），不靠 CSS 過渡
    assert 'whenStatusSeen(valueEl,' in set_uptime and "barEl.style.width = `${v}%`;" in set_uptime.split('whenStatusSeen', 1)[1]
    assert 'if (onFrame) onFrame(value);' in js
    css = open(_os.path.join(base, 'static', 'css', 'home.css'), encoding='utf-8').read()
    assert 'transition' not in css.split('.uptime-bar-fill {', 1)[1].split('}', 1)[0]
    # 「查看監控紀錄」在手機上不可在字中間斷行
    assert 'white-space: nowrap;' in css.split('.home-note .home-link {', 1)[1].split('}', 1)[0]
    assert 'white-space: nowrap;' in css.split('.live-num.is-text {', 1)[1].split('}', 1)[0]


def test_footer_pages_main_fills_container_width():
    """body 為直向 flex 時，main 的 margin: 0 auto 會改用內容寬度，長段落把 main 撐得比手機螢幕寬，
    造成 docs／privacy 等頁面在手機上異常放大且無法縮回；main 必須明確撐滿容器寬度。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    common = open(_os.path.join(base, 'static', 'css', 'common.css'), encoding='utf-8').read()
    block = common.split('body:has(> .site-footer) > main {', 1)[1].split('}', 1)[0]
    assert 'width: 100%;' in block and 'min-width: 0;' in block


def test_panel_button_system_and_mobile_layout():
    """控制面板按鈕統一為夜空配色：儲存＝藍紫實心、清除／刪除＝紅框、二次確認＝紅色實心，
    不再以 !important 堆疊舊的玻璃光暈；手機版分頁改兩欄、表單按鈕並排，長頻道名稱不超出卡片。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    css = open(_os.path.join(base, 'static', 'css', 'panel.css'), encoding='utf-8').read()

    def block(selector):
        return css.split(selector + ' {', 1)[1].split('}', 1)[0]

    save = block('body.site-night .btn.primary,\nbody.site-night .btn.primary:visited')
    assert 'var(--panel-accent)' in save and '!important' not in save
    assert '--panel-accent: #5865f2;' in css
    # 未儲存提示列也改為夜空實色卡片，儲存鈕沿用主要按鈕樣式
    bar = block('.unsaved-changes-bar')
    assert 'backdrop-filter' not in bar and 'var(--panel-accent' in bar
    danger = block('.btn-danger,\n.btn-danger:visited')
    assert 'background: transparent;' in danger and '!important' not in danger
    confirm = block('.btn-confirm-danger,\n.btn-confirm-danger:visited')
    assert '#e5484d' in confirm and '!important' not in confirm
    assert '.btn.warning,' in css
    mobile = css.split('@media (max-width: 480px) {\n  .sidebar-nav {', 1)[1].split('\n}', 1)[0]
    assert 'grid-template-columns: repeat(2, minmax(0, 1fr));' in mobile
    assert '.personal-meta-actions .btn {' in mobile and 'flex: 1 1 0;' in mobile
    header = css.split('  .rule-card-header,\n  .rr-card-header {', 1)[1].split('}', 1)[0]
    assert 'flex-wrap: nowrap;' in header
    assert '  .modify-row {\n    display: grid;' in css



def test_panel_uses_svg_icons_instead_of_emoji():
    """控制面板介面圖示統一使用 SVG 圖示庫（_panel_icons.html），不再混用 emoji；
    個人歌單分享碼區不顯示公開狀態標籤，複製／重新產生為純圖示按鈕並保留 aria-label。"""
    import re as _re
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    js = open(_os.path.join(base, 'static', 'js', 'panel.js'), encoding='utf-8').read()
    sprite = open(_os.path.join(base, 'templates', '_panel_icons.html'), encoding='utf-8').read()

    assert "{% include '_panel_icons.html' %}" in html
    assert 'personal-playlist-vis-badge' not in html
    assert 'visBadge' not in js

    emoji = _re.compile('[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2B55\u231A-\u23FF]')
    # 唯一允許的 emoji 為表符輸入框 placeholder 的範例字元
    leftover = [m.group(0) for m in emoji.finditer(html)]
    assert leftover == ['🎉'], leftover
    js_code = '\n'.join(line for line in js.splitlines() if not line.strip().startswith('//'))
    assert not emoji.search(js_code), emoji.search(js_code)

    defined = set(_re.findall(r'<symbol id="i-([a-z0-9-]+)"', sprite))
    used = set(_re.findall(r'href="#i-([a-z0-9-]+)"', html))
    used |= set(_re.findall(r"uiIcon\('([a-z0-9-]+)'", js))
    assert used and used <= defined, used - defined

    for btn_id in ('btn-copy-share-code', 'btn-regen-share-code'):
        tag = html.split(f'id="{btn_id}"', 1)[1].split('</button>', 1)[0]
        assert 'aria-label=' in tag and '<svg class="ui-icon"' in tag


def test_panel_sidebar_hover_peek_and_mobile_toggle():
    """側欄分類摺疊：桌面（有滑鼠）平常為圖示軌道，游標停留／鍵盤聚焦時展開並推開內容（不重疊）、離開自動收回，
    不再提供收合按鈕；手機收成一列目前分類，選好分類後自動收回。"""
    base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    html = open(_os.path.join(base, 'templates', 'panel.html'), encoding='utf-8').read()
    js = open(_os.path.join(base, 'static', 'js', 'panel.js'), encoding='utf-8').read()
    css = open(_os.path.join(base, 'static', 'css', 'panel.css'), encoding='utf-8').read()
    sprite = open(_os.path.join(base, 'templates', '_panel_icons.html'), encoding='utf-8').read()

    assert '<aside class="panel-sidebar" id="panel-sidebar">' in html
    assert 'btn-sidebar-collapse' not in html and 'panel-left' not in sprite
    assert 'id="btn-sidebar-nav-toggle"' in html and '<symbol id="i-chevron-down"' in sprite

    assert 'function initSidebarCollapse()' in js and 'initSidebarCollapse();' in js
    assert 'sidebarRail' not in js and 'localStorage.setItem(RAIL_KEY' not in js
    for event in ('mouseenter', 'mouseleave', 'focusin', 'focusout'):
        assert f"sidebar.addEventListener('{event}'" in js
    assert "window.matchMedia('(min-width: 901px) and (hover: hover) and (pointer: fine)')" in js
    assert "e.key !== 'Escape'" in js and 'setNavOpen(false);' in js

    desktop = css.split('@media (min-width: 901px) and (hover: hover) and (pointer: fine) {', 1)[1].split('\n' + '}' + '\n', 1)[0]
    assert 'grid-template-columns: 76px minmax(0, 1fr);' in desktop
    # 展開時以網格欄寬讓出空間，側欄不再浮出蓋住設定內容
    assert '.panel-content-grid.is-sidebar-peek {\n    grid-template-columns: 280px minmax(0, 1fr);' in desktop
    assert 'z-index' not in desktop and 'width: 280px;' not in desktop
    assert "grid.classList.toggle('is-sidebar-peek', isPeek);" in js
    assert 'overflow: hidden;' in desktop and 'opacity: 0;' in desktop

    # 收合時名稱位置改顯示伺服器頭像（個人設定為使用者頭像、管理員設定為機器人頭像）
    assert '<span class="sidebar-server-avatar" id="sidebar-server-avatar" aria-hidden="true"></span>' in html
    assert "setSidebarAvatar(imageSrcOf('.card-server-icon', chip), currentGuildName);" in js
    assert "setSidebarAvatar(imageSrcOf('.topbar-user-avatar'), '個人');" in js
    assert "setSidebarAvatar(imageSrcOf('.topbar-logo'), '炙彗');" in js
    mobile = css.split('/* 收起時隱藏完整分類清單', 1)[1].split('}', 1)[0]
    assert '.panel-sidebar:not(.is-nav-open) .sidebar-nav {' + '\n' + '    display: none !important;' in mobile
