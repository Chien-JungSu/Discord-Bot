"""
離線測試 Profile 編輯器區塊裁切對齊邏輯、網格座標一致性與編輯體驗優化。
全程使用記憶體中 Fake DOM 與 Node.js 沙盒執行真實的 static/js/profile.js，絕不碰觸真實資料庫。
"""

import os
import re
import shutil
import subprocess
import sys


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_static_accessibility_and_ux_guards():
    profile_html_path = os.path.join(ROOT_DIR, 'templates', 'profile.html')
    profile_css_path = os.path.join(ROOT_DIR, 'static', 'css', 'profile.css')
    profile_js_path = os.path.join(ROOT_DIR, 'static', 'js', 'profile.js')

    with open(profile_html_path, 'r', encoding='utf-8') as f:
        html = f.read()
    with open(profile_css_path, 'r', encoding='utf-8') as f:
        css = f.read()
    with open(profile_js_path, 'r', encoding='utf-8') as f:
        js = f.read()

    # 1. Modal 無障礙對話框屬性
    for modal_id in ['modal-add-card', 'modal-edit-card', 'modal-theme', 'modal-share', 'modal-confirm']:
        pattern = rf'<div[^>]*id="{modal_id}"[^>]*>'
        match = re.search(pattern, html)
        assert match is not None, f'找不到 {modal_id}'
        tag = match.group(0)
        assert 'role="dialog"' in tag, f'{modal_id} 缺少 role="dialog"'
        assert 'aria-modal="true"' in tag, f'{modal_id} 缺少 aria-modal="true"'
        assert 'aria-labelledby=' in tag, f'{modal_id} 缺少 aria-labelledby'

    # 2. 所有文字／網址輸入框具備 autocomplete="off"
    html_inputs = re.findall(r'<input\b[^>]*>', html)
    assert len(html_inputs) >= 2
    for inp in html_inputs:
        if 'type="checkbox"' not in inp and 'type="hidden"' not in inp and 'type="range"' not in inp and 'type="color"' not in inp:
            assert 'autocomplete="off"' in inp, f'HTML input 缺少 autocomplete="off": {inp}'

    js_inputs = re.findall(r'<input\b[^>]*>', js)
    for inp in js_inputs:
        if '[^' in inp:
            continue
        if 'type="checkbox"' not in inp and 'type="hidden"' not in inp and 'type="range"' not in inp and 'type="color"' not in inp:
            assert 'autocomplete="off"' in inp, f'JS 動態 input 缺少 autocomplete="off": {inp}'

    # 3. CSS 拖曳零延遲、防 iframe 攔截、保護暗角與捲動安全內距
    assert ':not(.ui-draggable-dragging):not(.ui-resizable-resizing)' in css
    assert '.grid-stack.is-manipulating-grid iframe' in css
    assert 'pointer-events: none !important' in css
    assert '.is-editing .widget-media-embed::before' in css
    assert 'scroll-padding-bottom' in css
    assert 'overscroll-behavior: contain' in css
    assert '@media (prefers-reduced-motion: reduce)' in css

    # 4. JS IME 安全與快捷鍵契約
    assert 'e.isComposing || e.keyCode === 229' in js
    assert 'window.__PROFILE_LAYOUT_UTILS__' in js
    assert '4.03 社群按鈕獨立刪除' in js

    # 5. 移除背景光球與字型／懸浮工具列／SSR 字型標記結構檢查
    assert 'glass-ambient-backdrop' not in html
    assert 'ambient-orb' not in html
    assert '.ambient-orb-1' not in js
    assert "font-family: '851TegakiZatsu'" in css
    assert '851tegaki_zatsu_normal_0883.ttf' in css
    assert '/api/profile/font/851' in css
    # 851 為單一字重字型：必須宣告 400 並允許合成，粗體才能正常顯示
    assert 'font-weight: 100 900' not in css
    assert "weight: '100 900'" not in js
    assert 'font-synthesis: weight style' in css
    # 手機端：必須於捕獲階段攔截 touchstart，避免 GridStack 觸控 preventDefault 使富文本區無法聚焦
    assert "addEventListener('touchstart', stopGridDragForEditableTarget, { capture: true, passive: true })" in js
    assert '.is-editing .markdown-wysiwyg-editor {' in css
    assert 'font-size-adjust: from-font' not in css, '不可再對混合字型使用 font-size-adjust: from-font，避免手機端 Emoji 縮小'
    assert 'unicode-range:' in css
    assert 'Apple Color Emoji' in css
    assert '.floating-md-toolbar.is-mobile-docked .markdown-quick-toolbar' in css
    assert 'min-width: 0 !important' in css
    assert 'border-radius: 16px' in css
    assert '@property --md-fade-start' in css
    assert '.economy-tag.is-empty' in css
    assert '.is-editing .grid-stack-item-content[data-widget-type="social_link"]' in css
    assert 'padding-left: 38px' in css
    assert 'body.profile-font-851' in css
    assert 'body.profile-font-851 .views-count-num' in css
    assert 'id="theme-font-group"' in html
    assert 'id="font-851-status-badge"' in html
    assert 'profile-font-851' in html
    assert 'font_851_url' in html
    assert 'rel="preload"' in html
    assert 'data-font="default"' in html
    assert 'data-font="851"' in html
    assert 'font-sample-851' in html
    assert 'id="floating-markdown-toolbar"' in html
    assert 'id="md-toolbar-drag-handle"' in html
    assert 'id="md-color-popover"' in html
    assert 'id="md-link-popover"' in html
    assert 'focusgroup="toolbar wrap"' in html
    assert 'aria-pressed="false"' in html
    assert '.markdown-wysiwyg-editor' in css
    assert ':not(.markdown-wysiwyg-editor)' in css
    assert '.md-tool-btn[aria-pressed="true"]' in css
    assert 'serializeWysiwygToMarkdown' in js
    assert 'handleEditorLiveMarkdownInput' in js
    assert 'renderMarkdownToolbarHtml' not in js


def test_profile_font_backend_persistence():
    import gzip
    import json
    import re
    import shutil
    import struct
    import tempfile
    import cogs.database as db
    import cogs.profile_bp as pb
    from cogs.web_server import app

    tmpdir = tempfile.mkdtemp(prefix='test_profile_font_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_views_csv = db.PROFILE_VIEWS_CSV
    orig_views_init = db._profile_views_initialized
    orig_dev_mode = pb.PROFILE_DEV_MODE
    orig_font_dirs = list(pb._FONT_SEARCH_DIRS)

    def _make_valid_ttf_bytes(extra_payload: int = 2048) -> bytes:
        # 建立符合 OpenType sfnt 目錄邊界檢查的最小合法 TTF 位元組
        num_tables = 1
        header = struct.pack('>IHHHH', 0x00010000, num_tables, 16, 0, 0)
        table_offset = 12 + 16
        table_len = 64
        directory = struct.pack('>4sIII', b'head', 0, table_offset, table_len)
        body = b'\x00' * (table_len + extra_payload)
        return header + directory + body

    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_profile_font.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.PROFILE_VIEWS_CSV = os.path.join(tmpdir, 'profile_views.csv')
        db._profile_views_initialized = False
        db.init_db()
        pb.PROFILE_DEV_MODE = True

        uid = 'dev_user_fonttester'
        db.seed_default_profile(username='fonttester', user_id=uid, display_name='字型測試員')
        db.grant_profile_permission(uid, 'fonttester')

        client = app.test_client()
        prof = db.get_user_profile_by_username('fonttester')
        assert prof is not None

        res = client.post(
            '/api/profile/save',
            json={
                'username': 'fonttester',
                'display_name': '字型測試員',
                'bio': '測試 851 字體保存',
                'layout_widgets': prof['layout_widgets'],
                'theme_config': {
                    'theme_id': 'sky',
                    'glow_color': '#7dd3fc',
                    'card_radius': '24px',
                    'bg_style': 'default',
                    'font_family': '851',
                    'section_splits': [],
                    'section_splits_x': [],
                },
            },
        )
        assert res.status_code == 200
        updated = db.get_user_profile_by_username('fonttester')
        assert updated['theme_config']['font_family'] == '851'

        # 1. SSR 頁面應於 <body> 直出 profile-font-851 與帶版本號字體網址
        with client.get('/profile/@fonttester') as page_resp:
            assert page_resp.status_code == 200
            page_html = page_resp.get_data(as_text=True)
            assert re.search(r'<body\b[^>]*class="[^"]*profile-font-851', page_html), 'SSR body 應含 profile-font-851 class'
            assert 'rel="preload"' in page_html and '/api/profile/font/851?v=' in page_html
            data_match = re.search(r'<script type="application/json" id="profile-data-json">\s*([\s\S]*?)\s*</script>', page_html)
            assert data_match is not None
            page_json = json.loads(data_match.group(1))
            assert page_json['font_851_available'] is True
            assert '?v=' in page_json['font_851_url']

        # 2. 靜態字體端點應回傳 font/ttf 與 CORS 標頭
        with client.get('/static/fonts/851tegaki_zatsu_normal_0883.ttf') as static_font_resp:
            assert static_font_resp.status_code == 200
            assert 'font/ttf' in static_font_resp.headers.get('Content-Type', '')
            assert static_font_resp.headers.get('Access-Control-Allow-Origin') == '*'

        # 3. /api/profile/font/851 應支援 gzip 串流與 ETag 304 快取驗證
        with client.get('/api/profile/font/851', headers={'Accept-Encoding': 'gzip'}) as font_resp:
            assert font_resp.status_code == 200
            assert 'font/ttf' in font_resp.headers.get('Content-Type', '')
            assert font_resp.headers.get('Content-Encoding') == 'gzip'
            etag = font_resp.headers.get('ETag', '')
            assert etag.startswith('"') and etag.endswith('"')
            decompressed = gzip.decompress(font_resp.get_data())
            assert decompressed[:4] == b'\x00\x01\x00\x00'

        with client.get('/api/profile/font/851', headers={'If-None-Match': etag}) as resp_304:
            assert resp_304.status_code == 304

        # 4. 隔離暫存目錄測試：缺檔與截斷半成品必須回 404 + no-store；上傳完成後（含大小寫／替代目錄）應立即生效
        empty_font_dir = os.path.join(tmpdir, 'empty_fonts')
        alt_font_dir = os.path.join(tmpdir, 'alt_fonts')
        os.makedirs(empty_font_dir, exist_ok=True)
        os.makedirs(alt_font_dir, exist_ok=True)
        pb._FONT_SEARCH_DIRS = [empty_font_dir, alt_font_dir]

        assert pb.resolve_851_font_asset() is None
        with client.get('/api/profile/font/851') as miss_resp:
            assert miss_resp.status_code == 404
            assert 'no-store' in miss_resp.headers.get('Cache-Control', '')

        # 放入截斷的不完整 TTF 檔案（table offset+len > actual size），不得誤判為完整字體
        truncated_path = os.path.join(empty_font_dir, '851tegaki_zatsu_normal_0883.ttf')
        full_valid = _make_valid_ttf_bytes(4096)
        # 故意宣稱 table length = 50000 但實際檔案只有 1500 bytes
        bad_ttf = struct.pack('>IHHHH', 0x00010000, 1, 16, 0, 0) + struct.pack('>4sIII', b'head', 0, 28, 50000) + (b'\x00' * 1500)
        with open(truncated_path, 'wb') as f:
            f.write(bad_ttf)
        assert pb.resolve_851_font_asset() is None
        with client.get('/api/profile/font/851') as partial_resp:
            assert partial_resp.status_code == 404
            assert 'no-store' in partial_resp.headers.get('Cache-Control', '')

        # 在替代目錄放入完整字體（測試混合大小寫檔名相容性）
        uploaded_path = os.path.join(alt_font_dir, '851Tegaki_Zatsu_Normal_0883.TTF')
        with open(uploaded_path, 'wb') as f:
            f.write(full_valid)
        resolved_alt = pb.resolve_851_font_asset()
        assert resolved_alt is not None
        assert resolved_alt['path'] == uploaded_path
        with client.get('/api/profile/font/851', headers={'Accept-Encoding': 'gzip'}) as ok_resp:
            assert ok_resp.status_code == 200
            assert 'font/ttf' in ok_resp.headers.get('Content-Type', '')

        # 非法 font_family 應安全退回 'default'
        res_bad = client.post(
            '/api/profile/save',
            json={
                'username': 'fonttester',
                'display_name': '字型測試員',
                'bio': '',
                'layout_widgets': prof['layout_widgets'],
                'theme_config': {'font_family': 'evil-font'},
            },
        )
        assert res_bad.status_code == 200
        updated2 = db.get_user_profile_by_username('fonttester')
        assert updated2['theme_config']['font_family'] == 'default'
    finally:
        pb._FONT_SEARCH_DIRS = orig_font_dirs
        pb.PROFILE_DEV_MODE = orig_dev_mode
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        db.PROFILE_VIEWS_CSV = orig_views_csv
        db._profile_views_initialized = orig_views_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_profile_economy_empty_default():
    """驗證尚未擁有經濟紀錄的使用者與擁有者，皆不再顯示假模擬金幣與第 3 名。"""
    import os
    import shutil
    import tempfile
    import cogs.database as db

    tmpdir = tempfile.mkdtemp(prefix='test_profile_economy_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_profile_eco.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()

        # 1. 一般使用者未曾使用經濟系統：必須回傳 0、暫無排名、has_data=False
        empty_user_eco = db.get_profile_economy_data('555555555555555555', owner_id='941935836189065236')
        assert empty_user_eco['balance'] == 0
        assert empty_user_eco['daily_streak'] == 0
        assert empty_user_eco['total_earned'] == 0
        assert empty_user_eco['gold_rank'] == '暫無排名'
        assert empty_user_eco['has_data'] is False
        assert empty_user_eco['is_mock'] is False

        # 2. 擁有者未曾使用經濟系統：回傳 0、不參與排行、has_data=False
        empty_owner_eco = db.get_profile_economy_data('941935836189065236', owner_id='941935836189065236')
        assert empty_owner_eco['balance'] == 0
        assert empty_owner_eco['gold_rank'] == '不參與排行'
        assert empty_owner_eco['has_data'] is False

        # 3. 寫入真實經濟紀錄後：has_data=True 且正確反映金幣與排行
        conn = db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO economy_users (user_id, balance, last_daily_ts, daily_streak, last_hourly_ts, total_earned, total_wagered) "
                "VALUES (?, 500, 0, 3, 0, 500, 0);",
                (555555555555555555,),
            )
            conn.commit()
        finally:
            conn.close()

        real_eco = db.get_profile_economy_data('555555555555555555', owner_id='941935836189065236')
        assert real_eco['has_data'] is True
        assert real_eco['is_mock'] is False
        assert real_eco['balance'] == 500
        assert real_eco['daily_streak'] == 3
        assert real_eco['total_earned'] == 500
        assert real_eco['gold_rank'] == '第 1 名'
    finally:
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_profile_editor_layout_and_cut_logic_via_node():
    node_bin = shutil.which('node')
    if not node_bin:
        print('SKIP: 找不到 Node.js，跳過 JS 沙盒測試')
        return

    profile_js_path = os.path.join(ROOT_DIR, 'static', 'js', 'profile.js')

    node_script = r"""
const fs = require('fs');
const vm = require('vm');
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

function parseAttrs(attrStr) {
  const attrs = {};
  const re = /([^\s=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  while ((m = re.exec(attrStr)) !== null) {
    attrs[m[1]] = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : ''));
  }
  return attrs;
}

class FakeTextNode {
  constructor(val = '') {
    this.nodeType = 3;
    this._nodeValue = String(val ?? '');
    this.parentNode = null;
  }
  get nodeValue() { return this._nodeValue; }
  set nodeValue(v) { this._nodeValue = String(v ?? ''); }
  get textContent() { return this._nodeValue; }
  set textContent(v) { this._nodeValue = String(v ?? ''); }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[idx + 1] : null;
  }
  get previousSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx > 0 ? this.parentNode.childNodes[idx - 1] : null;
  }
  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }
}

function decodeHtmlEntities(s) {
  return String(s || '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#039;/g, "'")
    .replace(/&amp;/g, '&');
}

function parseHtmlToNodes(htmlStr, createEl) {
  const root = new FakeElement('fragment');
  const stack = [root];
  const voidTags = new Set(['BR', 'HR', 'IMG', 'INPUT']);
  const tokenRe = /<(\/?)([a-zA-Z0-9]+)(\s+[^<>]*?)?(\/?)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(String(htmlStr || ''))) !== null) {
    if (m[5] !== undefined) {
      const txt = decodeHtmlEntities(m[5]);
      if (txt) stack[stack.length - 1].appendChild(new FakeTextNode(txt));
      continue;
    }
    const isClose = m[1] === '/';
    const tag = String(m[2] || '').toUpperCase();
    const rawAttrs = m[3] || '';
    const isSelf = m[4] === '/' || voidTags.has(tag);
    if (isClose) {
      for (let i = stack.length - 1; i >= 1; i--) {
        if (stack[i].tagName === tag) {
          stack.length = i;
          break;
        }
      }
      continue;
    }
    const el = createEl(tag.toLowerCase());
    const attrs = parseAttrs(rawAttrs);
    Object.entries(attrs).forEach(([k, v]) => {
      el.setAttribute(k, decodeHtmlEntities(v));
      if (k === 'checked') el.checked = true;
      if (k === 'type') el.type = v;
    });
    stack[stack.length - 1].appendChild(el);
    if (!isSelf) stack.push(el);
  }
  return root;
}

function serializeNodeToHtml(node) {
  if (!node) return '';
  if (node.nodeType === 3) return String(node.nodeValue || '');
  if (node.tagName === 'FRAGMENT') return node.childNodes.map(serializeNodeToHtml).join('');
  const tag = node.tagName.toLowerCase();
  const attrsStr = Object.entries(node.attributes || {})
    .map(([k, v]) => ` ${k}="${String(v).replace(/"/g, '&quot;')}"`)
    .join('');
  if (['br', 'hr', 'img', 'input'].includes(tag)) return `<${tag}${attrsStr} />`;
  return `<${tag}${attrsStr}>${node.childNodes.map(serializeNodeToHtml).join('')}</${tag}>`;
}

class FakeElement {
  constructor(tagName = 'div', id = '') {
    this.nodeType = 1;
    this.tagName = String(tagName).toUpperCase();
    this.id = id;
    this.classList = new FakeClassList(this);
    this.attributes = {};
    this.style = {
      _props: {},
      setProperty(k, v) { this._props[k] = String(v); this[k] = String(v); },
      removeProperty(k) { delete this._props[k]; delete this[k]; },
      getPropertyValue(k) { return this._props[k] || ''; },
    };
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = {};
    this.value = '';
    this.checked = false;
    this.innerText = '';
    this._innerHTML = '';
    this.disabled = false;
    this.hidden = false;
    this.type = '';
    this.dataset = {};
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.scrollTop = 0;
    this.offsetWidth = 420;
    this.offsetHeight = 42;
    this.scrollHeight = 42;
    this.focused = false;
    this.blurred = false;
  }
  get children() { return this.childNodes.filter((n) => n.nodeType === 1); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { const ch = this.children; return ch[ch.length - 1] || null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[idx + 1] : null;
  }
  get previousSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx > 0 ? this.parentNode.childNodes[idx - 1] : null;
  }
  get textContent() {
    return this.childNodes.map((c) => c.textContent || '').join('');
  }
  set textContent(val) {
    this.childNodes = [];
    const s = String(val ?? '');
    if (s) this.appendChild(new FakeTextNode(s));
  }
  set className(val) {
    this.classList = new FakeClassList(this);
    const s = String(val || '').trim();
    if (s) this.attributes['class'] = s;
    else delete this.attributes['class'];
    s.split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
  }
  get className() { return Array.from(this.classList.set).join(' '); }
  set innerHTML(val) {
    this._innerHTML = String(val || '');
    this.childNodes = [];
    const frag = parseHtmlToNodes(this._innerHTML, (t) => new FakeElement(t));
    this.appendChild(frag);
  }
  get innerHTML() {
    return this.childNodes.map(serializeNodeToHtml).join('');
  }
  setSelectionRange(s, e) {
    this.selectionStart = s;
    this.selectionEnd = e;
  }
  contains(node) {
    if (!node) return false;
    if (node === this) return true;
    return this.childNodes.some((c) => (c === node) || (c.nodeType === 1 && c.contains(node)));
  }
  appendChild(child) {
    if (!child) return child;
    if (child.tagName === 'FRAGMENT') {
      child.childNodes.slice().forEach((c) => this.appendChild(c));
      return child;
    }
    if (child.parentNode && child.parentNode !== this) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  insertBefore(newNode, refNode) {
    if (!refNode) return this.appendChild(newNode);
    if (newNode.tagName === 'FRAGMENT') {
      newNode.childNodes.slice().forEach((c) => this.insertBefore(c, refNode));
      return newNode;
    }
    if (newNode.parentNode) newNode.parentNode.removeChild(newNode);
    const idx = this.childNodes.indexOf(refNode);
    if (idx === -1) return this.appendChild(newNode);
    newNode.parentNode = this;
    this.childNodes.splice(idx, 0, newNode);
    return newNode;
  }
  replaceChild(newNode, oldNode) {
    const idx = this.childNodes.indexOf(oldNode);
    if (idx === -1) return oldNode;
    if (newNode.parentNode) newNode.parentNode.removeChild(newNode);
    oldNode.parentNode = null;
    newNode.parentNode = this;
    this.childNodes.splice(idx, 1, newNode);
    return oldNode;
  }
  removeChild(child) {
    const idx = this.childNodes.indexOf(child);
    if (idx !== -1) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
    if (k === 'id') this.id = String(v);
    if (k === 'class') this.className = String(v);
    if (k === 'style') {
      const m = String(v).match(/color\s*:\s*([^;]+)/i);
      if (m) this.style.color = m[1].trim();
    }
    if (k === 'checked') this.checked = true;
  }
  getAttribute(k) {
    if (k === 'id') return this.id || this.attributes.id || null;
    if (k === 'class') return this.className || null;
    return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null;
  }
  hasAttribute(k) {
    if (k === 'class') return Boolean(this.className);
    if (k === 'checked') return Boolean(this.checked || Object.prototype.hasOwnProperty.call(this.attributes, 'checked'));
    return Object.prototype.hasOwnProperty.call(this.attributes, k);
  }
  removeAttribute(k) {
    delete this.attributes[k];
    if (k === 'checked') this.checked = false;
  }
  addEventListener(ev, fn) {
    if (!this.listeners[ev]) this.listeners[ev] = [];
    this.listeners[ev].push(fn);
  }
  dispatchEvent(evObj) {
    if (!evObj.target) evObj.target = this;
    const list = this.listeners[evObj.type] || [];
    list.forEach((fn) => fn.call(this, evObj));
    if (evObj.bubbles && this.parentNode) {
      this.parentNode.dispatchEvent(evObj);
    }
  }
  focus() { this.focused = true; }
  blur() { this.blurred = true; }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (matchesSelector(cur, sel)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const parts = sel.split(',').map((s) => s.trim()).filter(Boolean);
    const out = [];
    const matchChain = (node, chain) => {
      const tokens = chain.split(/\s+/).filter(Boolean);
      if (tokens.length === 0) return false;
      if (!matchesSelector(node, tokens[tokens.length - 1])) return false;
      let cur = node.parentNode;
      for (let i = tokens.length - 2; i >= 0; i--) {
        while (cur && !matchesSelector(cur, tokens[i])) {
          cur = cur.parentNode;
        }
        if (!cur) return false;
        cur = cur.parentNode;
      }
      return true;
    };
    const walk = (node) => {
      for (const c of node.children) {
        if (parts.some((p) => matchChain(c, p))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  getBoundingClientRect() {
    return { top: 0, left: 0, right: 960, bottom: 800, width: 960, height: 800 };
  }
}

class FakeRange {
  constructor() {
    this.startContainer = null;
    this.startOffset = 0;
    this.endContainer = null;
    this.endOffset = 0;
  }
  get collapsed() {
    return this.startContainer === this.endContainer && this.startOffset === this.endOffset;
  }
  get commonAncestorContainer() {
    return this.startContainer;
  }
  setStart(node, off) { this.startContainer = node; this.startOffset = off; }
  setEnd(node, off) { this.endContainer = node; this.endOffset = off; }
  selectNode(node) {
    const p = node.parentNode;
    const idx = p ? p.childNodes.indexOf(node) : 0;
    this.startContainer = p || node;
    this.startOffset = p ? idx : 0;
    this.endContainer = p || node;
    this.endOffset = p ? idx + 1 : 1;
  }
  selectNodeContents(node) {
    this.startContainer = node;
    this.startOffset = 0;
    this.endContainer = node;
    this.endOffset = node.nodeType === 3 ? node.nodeValue.length : node.childNodes.length;
  }
  collapse(toStart) {
    if (toStart) { this.endContainer = this.startContainer; this.endOffset = this.startOffset; }
    else { this.startContainer = this.endContainer; this.startOffset = this.endOffset; }
  }
  cloneRange() {
    const r = new FakeRange();
    r.startContainer = this.startContainer;
    r.startOffset = this.startOffset;
    r.endContainer = this.endContainer;
    r.endOffset = this.endOffset;
    return r;
  }
  toString() {
    if (!this.startContainer) return '';
    if (this.startContainer === this.endContainer && this.startContainer.nodeType === 3) {
      return this.startContainer.nodeValue.slice(this.startOffset, this.endOffset);
    }
    return this.startContainer.textContent || '';
  }
  deleteContents() {
    this.extractContents();
  }
  extractContents() {
    const frag = new FakeElement('fragment');
    if (this.collapsed || !this.startContainer) return frag;
    if (this.startContainer === this.endContainer && this.startContainer.nodeType === 3) {
      const tn = this.startContainer;
      const parent = tn.parentNode;
      const val = tn.nodeValue;
      const before = val.slice(0, this.startOffset);
      const mid = val.slice(this.startOffset, this.endOffset);
      const after = val.slice(this.endOffset);
      if (mid) frag.appendChild(new FakeTextNode(mid));
      if (parent) {
        const afterNode = after ? new FakeTextNode(after) : null;
        if (before) {
          tn.nodeValue = before;
          if (afterNode) parent.insertBefore(afterNode, tn.nextSibling);
          const idx = parent.childNodes.indexOf(tn) + 1;
          this.setStart(parent, idx);
          this.setEnd(parent, idx);
        } else if (afterNode) {
          tn.nodeValue = after;
          const idx = parent.childNodes.indexOf(tn);
          this.setStart(parent, idx);
          this.setEnd(parent, idx);
        } else {
          const idx = parent.childNodes.indexOf(tn);
          parent.removeChild(tn);
          this.setStart(parent, idx);
          this.setEnd(parent, idx);
        }
      }
      return frag;
    }
    if (this.startContainer === this.endContainer && this.startContainer.nodeType === 1) {
      const parent = this.startContainer;
      const slice = parent.childNodes.slice(this.startOffset, this.endOffset);
      slice.forEach((n) => frag.appendChild(n));
      this.setEnd(parent, this.startOffset);
    }
    return frag;
  }
  insertNode(node) {
    if (!this.startContainer) return;
    if (this.startContainer.nodeType === 3) {
      const tn = this.startContainer;
      const parent = tn.parentNode;
      if (!parent) return;
      const val = tn.nodeValue;
      const before = val.slice(0, this.startOffset);
      const after = val.slice(this.startOffset);
      tn.nodeValue = before;
      const ref = tn.nextSibling;
      parent.insertBefore(node, ref);
      if (after) parent.insertBefore(new FakeTextNode(after), node.nextSibling);
      if (!before) parent.removeChild(tn);
      return;
    }
    const parent = this.startContainer;
    const ref = parent.childNodes[this.startOffset] || null;
    parent.insertBefore(node, ref);
  }
  getBoundingClientRect() {
    return { top: 260, left: 480, right: 920, bottom: 290, width: 440, height: 30 };
  }
}

let currentFakeRange = null;
const fakeSelection = {
  get rangeCount() { return currentFakeRange ? 1 : 0; },
  getRangeAt() { return currentFakeRange; },
  removeAllRanges() { currentFakeRange = null; },
  addRange(r) { currentFakeRange = r; },
};

function matchesSelector(el, sel) {
  if (!el || !sel || el.nodeType !== 1 || el.tagName === 'FRAGMENT') return false;
  if (sel === 'img, hr, table, input, pre, ul, ol') return ['IMG', 'HR', 'TABLE', 'INPUT', 'PRE', 'UL', 'OL'].includes(el.tagName);
  if (sel === 'th, td') return el.tagName === 'TH' || el.tagName === 'TD';
  if (sel === 'tr') return el.tagName === 'TR';
  if (sel === 'input[type="checkbox"]') return el.tagName === 'INPUT' && (el.type === 'checkbox' || el.getAttribute('type') === 'checkbox');
  if (sel === '[data-inline-edit]') return el.hasAttribute('data-inline-edit');
  if (sel === '[data-close]') return el.hasAttribute('data-close');
  if (sel === '[data-markdown-input="true"]') return el.getAttribute('data-markdown-input') === 'true';
  if (sel === '.grid-stack-item[gs-id]') return el.classList.contains('grid-stack-item') && el.hasAttribute('gs-id');
  const gsIdMatch = sel.match(/^\.grid-stack-item\[gs-id="([^"]+)"\]$/);
  if (gsIdMatch) return el.classList.contains('grid-stack-item') && el.getAttribute('gs-id') === gsIdMatch[1];
  const taMatch = sel.match(/^\.markdown-textarea-input\[data-widget-id="([^"]+)"\]$/);
  if (taMatch) return el.classList.contains('markdown-textarea-input') && el.getAttribute('data-widget-id') === taMatch[1];
  const wyMatch = sel.match(/^\.markdown-wysiwyg-editor\[data-widget-id="([^"]+)"\]$/);
  if (wyMatch) return el.classList.contains('markdown-wysiwyg-editor') && el.getAttribute('data-widget-id') === wyMatch[1];
  const btnFmtMatch = sel.match(/^\.md-tool-btn\[data-format="([^"]+)"\]$/);
  if (btnFmtMatch) return el.classList.contains('md-tool-btn') && el.getAttribute('data-format') === btnFmtMatch[1];
  if (sel === '.md-tool-btn[data-format]') return el.classList.contains('md-tool-btn') && el.hasAttribute('data-format');
  if (/^[a-zA-Z][a-zA-Z0-9]*$/.test(sel)) return el.tagName === sel.toUpperCase();
  if (sel.startsWith('#')) return el.id === sel.slice(1);
  if (sel.startsWith('.')) {
    const clsList = sel.slice(1).split('.');
    return clsList.every((c) => el.classList.contains(c));
  }
  return false;
}

const byId = new Map();
const docListeners = {};
const winListeners = {};

const bodyEl = new FakeElement('body');
const gridEl = new FakeElement('div', 'profile-grid');
const backdropEl = new FakeElement('div', 'grid-glass-backdrops');
const statusPillEl = new FakeElement('span', 'status-pill-text');
const statusLabelEl = new FakeElement('span', 'status-label');
const saveBtnEl = new FakeElement('button', 'btn-save-profile');
const modeEditBtn = new FakeElement('button', 'btn-mode-edit');
const modePreviewBtn = new FakeElement('button', 'btn-mode-preview');
const editorBarEl = new FakeElement('nav', 'editor-bar');
const editFormContainer = new FakeElement('div', 'edit-card-form-container');
const floatingMdToolbarEl = new FakeElement('div', 'floating-markdown-toolbar');
floatingMdToolbarEl.hidden = true;
const mdDragHandleEl = new FakeElement('button', 'md-toolbar-drag-handle');
const mdToolbarRoleEl = new FakeElement('div', 'floating-md-toolbar-role');
const mdColorTriggerEl = new FakeElement('button', 'md-color-trigger-btn');
const mdColorIndicatorEl = new FakeElement('span', 'md-color-indicator');
const mdColorPopoverEl = new FakeElement('div', 'md-color-popover');
mdColorPopoverEl.hidden = true;
const mdCustomColorInputEl = new FakeElement('input', 'md-custom-color-input');
mdCustomColorInputEl.value = '#7dd3fc';
const mdColorApplyCustomEl = new FakeElement('button', 'md-color-apply-custom');
const mdColorClearBtnEl = new FakeElement('button', 'md-color-clear-btn');
const mdLinkPopoverEl = new FakeElement('div', 'md-link-popover');
mdLinkPopoverEl.hidden = true;
const mdLinkTextInputEl = new FakeElement('input', 'md-link-text-input');
const mdLinkUrlInputEl = new FakeElement('input', 'md-link-url-input');
const mdLinkApplyBtnEl = new FakeElement('button', 'md-link-apply-btn');
const mdLinkRemoveBtnEl = new FakeElement('button', 'md-link-remove-btn');
const mdLinkCancelBtnEl = new FakeElement('button', 'md-link-cancel-btn');
mdLinkPopoverEl.appendChild(mdLinkTextInputEl);
mdLinkPopoverEl.appendChild(mdLinkUrlInputEl);
mdLinkPopoverEl.appendChild(mdLinkApplyBtnEl);
mdLinkPopoverEl.appendChild(mdLinkRemoveBtnEl);
mdLinkPopoverEl.appendChild(mdLinkCancelBtnEl);

const mdBoldBtnEl = new FakeElement('button');
mdBoldBtnEl.className = 'md-tool-btn';
mdBoldBtnEl.setAttribute('data-format', 'bold');
mdBoldBtnEl.setAttribute('aria-pressed', 'false');
mdToolbarRoleEl.appendChild(mdBoldBtnEl);

const mdHeadingBtnEl = new FakeElement('button');
mdHeadingBtnEl.className = 'md-tool-btn';
mdHeadingBtnEl.setAttribute('data-format', 'heading');
mdHeadingBtnEl.setAttribute('aria-pressed', 'false');
mdToolbarRoleEl.appendChild(mdHeadingBtnEl);

const mdToolbarLiveStatusEl = new FakeElement('div', 'md-toolbar-live-status');
floatingMdToolbarEl.appendChild(mdDragHandleEl);
floatingMdToolbarEl.appendChild(mdToolbarRoleEl);
floatingMdToolbarEl.appendChild(mdColorPopoverEl);
floatingMdToolbarEl.appendChild(mdLinkPopoverEl);
floatingMdToolbarEl.appendChild(mdToolbarLiveStatusEl);

// 主題與字型選擇器測試 DOM 節點
const modalThemeEl = new FakeElement('div', 'modal-theme');
modalThemeEl.className = 'modal-overlay';
const btnThemeModalEl = new FakeElement('button', 'btn-theme-modal');
const btnApplyThemeEl = new FakeElement('button', 'btn-apply-theme');
const btnCancelThemeEl = new FakeElement('button');
btnCancelThemeEl.setAttribute('data-close', 'modal-theme');
const themeFontGroupEl = new FakeElement('div', 'theme-font-group');
const fontCardDefaultEl = new FakeElement('button');
fontCardDefaultEl.className = 'font-option-card active';
fontCardDefaultEl.setAttribute('data-font', 'default');
const fontCard851El = new FakeElement('button');
fontCard851El.className = 'font-option-card';
fontCard851El.setAttribute('data-font', '851');
const font851BadgeEl = new FakeElement('span', 'font-851-status-badge');
font851BadgeEl.textContent = '手寫筆觸';
fontCard851El.appendChild(font851BadgeEl);
themeFontGroupEl.appendChild(fontCardDefaultEl);
themeFontGroupEl.appendChild(fontCard851El);
modalThemeEl.appendChild(themeFontGroupEl);
modalThemeEl.appendChild(btnApplyThemeEl);
modalThemeEl.appendChild(btnCancelThemeEl);

[gridEl, backdropEl, statusPillEl, statusLabelEl, saveBtnEl, modeEditBtn, modePreviewBtn, editorBarEl, editFormContainer, floatingMdToolbarEl, modalThemeEl, btnThemeModalEl].forEach((el) => {
  byId.set(el.id, el);
  bodyEl.appendChild(el);
});
[mdDragHandleEl, mdToolbarRoleEl, mdColorTriggerEl, mdColorIndicatorEl, mdColorPopoverEl, mdCustomColorInputEl, mdColorApplyCustomEl, mdColorClearBtnEl, mdLinkPopoverEl, mdLinkTextInputEl, mdLinkUrlInputEl, mdLinkApplyBtnEl, mdLinkRemoveBtnEl, mdLinkCancelBtnEl, mdToolbarLiveStatusEl, themeFontGroupEl, font851BadgeEl, btnApplyThemeEl].forEach((el) => {
  byId.set(el.id, el);
});

let currentProfilePayload = {
  user_id: '1001',
  username: 'tester',
  display_name: '測試者',
  avatar_url: '/static/logo.png',
  bio: 'Hi',
  theme_config: { glow_color: '#7dd3fc', card_radius: '24px', section_splits: [], section_splits_x: [] },
  font_851_url: '/api/profile/font/851?v=123-456',
  font_851_format: 'truetype',
  font_851_available: true,
  layout_widgets: [
    { id: 'header', type: 'profile_header', x: 0, y: 0, w: 12, h: 2, content: { display_name: '測試者', username: 'tester', bio: 'Hi' } },
    { id: 'media-1', type: 'media_embed', x: 0, y: 2, w: 6, h: 7, content: { media_type: 'image', aspect_ratio: '3 / 4' } },
    { id: 'text-1', type: 'text_card', x: 6, y: 2, w: 6, h: 3, content: { body: '## 歡迎標題\n**重點文字**' } },
    { id: 'social-1', type: 'social_link', x: 6, y: 5, w: 6, h: 1, content: { title: 'Social', links: [] } },
    { id: 'text-2', type: 'text_card', x: 6, y: 6, w: 6, h: 3, content: { body: 'B' } },
  ],
  is_owner: true,
  dev_mode: true,
  current_role: 'owner',
};

const fakeProfileJsonEl = new FakeElement('script', 'profile-data-json');
fakeProfileJsonEl.textContent = JSON.stringify(currentProfilePayload);
byId.set('profile-data-json', fakeProfileJsonEl);

const fakeEconomyJsonEl = new FakeElement('script', 'economy-data-json');
fakeEconomyJsonEl.textContent = JSON.stringify({ balance: 100, daily_streak: 2, total_earned: 500, gold_rank: '#1' });
byId.set('economy-data-json', fakeEconomyJsonEl);

let lastGridEngineNodes = [];

const loadedFontFaces = [];
const addedFontFaces = [];
function FakeFontFace(family, source, descriptors) {
  this.family = family;
  this.source = source;
  this.descriptors = descriptors;
}
FakeFontFace.prototype.load = function () {
  loadedFontFaces.push(this);
  return Promise.resolve(this);
};

const vvListeners = {};
const scrollByCalls = [];
const mockVisualViewport = {
  width: 1280,
  height: 800,
  offsetTop: 0,
  offsetLeft: 0,
  addEventListener: (ev, fn) => {
    if (!vvListeners[ev]) vvListeners[ev] = [];
    vvListeners[ev].push(fn);
  },
  removeEventListener: () => {},
};
const htmlRootEl = new FakeElement('html');
htmlRootEl.clientWidth = 1280;

const sandbox = {
  console,
  setTimeout: (fn) => { return 1; },
  clearTimeout: () => {},
  requestAnimationFrame: (fn) => fn(),
  cancelAnimationFrame: () => {},
  localStorage: { getItem: () => 'true', setItem: () => {} },
  navigator: {},
  FontFace: FakeFontFace,
  ResizeObserver: class { observe() {} disconnect() {} },
  Event: class { constructor(type, opts) { this.type = type; Object.assign(this, opts); } },
  GridStack: {
    init(opts, el) {
      const nodes = [];
      lastGridEngineNodes = nodes;
      sandbox._lastGridInitOpts = opts;
      return {
        opts: { staticGrid: !!opts.staticGrid },
        engine: {
          nodes,
          moveNode() {},
        },
        setStatic(v) { this.opts.staticGrid = !!v; },
        addWidget(nodeEl, cfg) {
          el.appendChild(nodeEl);
          nodes.push({ id: cfg.id, x: cfg.x, y: cfg.y, w: cfg.w, h: cfg.h, el: nodeEl });
        },
        update(nodeEl, cfg) {
          const id = nodeEl.getAttribute('gs-id');
          const n = nodes.find((item) => item.id === id);
          if (n && cfg.h !== undefined) { n.h = cfg.h; nodeEl.setAttribute('gs-h', String(cfg.h)); }
          if (n && cfg.y !== undefined) { n.y = cfg.y; nodeEl.setAttribute('gs-y', String(cfg.y)); }
          if (n && cfg.w !== undefined) { n.w = cfg.w; nodeEl.setAttribute('gs-w', String(cfg.w)); }
        },
        removeWidget(nodeEl) { nodeEl.remove(); },
        on() {},
      };
    },
  },
  document: {
    body: bodyEl,
    documentElement: htmlRootEl,
    activeElement: null,
    fonts: {
      add: (face) => addedFontFaces.push(face),
    },
    getElementById: (id) => byId.get(id) || null,
    querySelector: (sel) => bodyEl.querySelector(sel),
    querySelectorAll: (sel) => bodyEl.querySelectorAll(sel),
    createElement: (tag) => new FakeElement(tag),
    createTextNode: (txt) => new FakeTextNode(txt),
    createDocumentFragment: () => new FakeElement('fragment'),
    createRange: () => new FakeRange(),
    getSelection: () => fakeSelection,
    addEventListener: (ev, fn) => {
      if (!docListeners[ev]) docListeners[ev] = [];
      docListeners[ev].push(fn);
    },
    removeEventListener: () => {},
  },
  window: {
    innerWidth: 1280,
    innerHeight: 800,
    visualViewport: mockVisualViewport,
    scrollBy: (dx, dy) => { scrollByCalls.push({ dx, dy }); },
    getSelection: () => fakeSelection,
    FontFace: FakeFontFace,
    location: { href: 'http://localhost/profile/@tester' },
    addEventListener: (ev, fn) => {
      if (!winListeners[ev]) winListeners[ev] = [];
      winListeners[ev].push(fn);
    },
    removeEventListener: () => {},
    isSecureContext: false,
  },
};
sandbox.window.document = sandbox.document;
sandbox.globalThis = sandbox;

const code = fs.readFileSync(process.argv[2] || process.argv[1], 'utf8');
vm.runInNewContext(code, sandbox);

// 觸發 DOMContentLoaded
(docListeners['DOMContentLoaded'] || []).forEach((fn) => fn());

const utils = sandbox.window.__PROFILE_LAYOUT_UTILS__;
assert.ok(utils, '應匯出 __PROFILE_LAYOUT_UTILS__');

const {
  canKeepHorizontalSplit,
  isAlignedHorizontalCut,
  canKeepVerticalSplit,
  isAlignedVerticalCut,
  getRecommendedDesktopHeight,
} = utils;

// === 1. 截圖場景測試：名片 + 左圖(h=7) + 右文(h=3)+社群(h=1)+右文(h=3) ===
const screenshotWidgets = [
  { id: 'h', type: 'profile_header', x: 0, y: 0, w: 12, h: 2 },
  { id: 'img', type: 'media_embed', x: 0, y: 2, w: 6, h: 7 },
  { id: 't1', type: 'text_card', x: 6, y: 2, w: 6, h: 3 },
  { id: 's1', type: 'social_link', x: 6, y: 5, w: 6, h: 1 },
  { id: 't2', type: 'text_card', x: 6, y: 6, w: 6, h: 3 },
  { id: 'b1', type: 'text_card', x: 6, y: 9, w: 6, h: 2 },
];

// y=2 上下都對齊，應可水平裁切
assert.ok(isAlignedHorizontalCut(2, screenshotWidgets, []), 'y=2 應可水平裁切');
// y=5, y=6 穿透左圖，不可水平裁切
assert.strictEqual(isAlignedHorizontalCut(5, screenshotWidgets, []), null, 'y=5 穿透左圖不可裁切');
assert.strictEqual(isAlignedHorizontalCut(6, screenshotWidgets, []), null, 'y=6 穿透左圖不可裁切');
// y=9 上方左(2..9)與右(2..9)皆在 9 結束，下方 b1 從 9 開始，應可水平裁切
assert.ok(isAlignedHorizontalCut(9, screenshotWidgets, []), 'y=9 對齊應可水平裁切');

// 檢查編輯模式下 DOM 檢查：沒有卡片被賦予非對稱負數 translateY，且剪刀條無 y=5 或 y=6
const scissorBars = gridEl.querySelectorAll('.section-scissor-bar');
assert.strictEqual(scissorBars.length, 1, '截圖排版（無 y=9 下方卡）僅應有 y=2 一條水平剪刀');
const itemEls = gridEl.querySelectorAll('.grid-stack-item[gs-id]');
itemEls.forEach((el) => {
  assert.strictEqual(el.style.transform || '', '', '編輯模式下單一區段不應有 translateY 偏移造成錯位');
  assert.strictEqual(el.style.height || '', '', '編輯模式下不應強制收縮卡片像素高度');
});

// === 2. 水平裁切邊界不對齊拒絕測試 ===
const unalignedBottomWidgets = [
  { id: 'h', type: 'profile_header', x: 0, y: 0, w: 12, h: 2 },
  { id: 'leftTall', type: 'media_embed', x: 0, y: 2, w: 6, h: 4 }, // bottom=6
  { id: 'rightShort', type: 'text_card', x: 6, y: 2, w: 6, h: 2 }, // bottom=4
  { id: 'bottom', type: 'text_card', x: 0, y: 6, w: 12, h: 2 },
];
assert.strictEqual(
  isAlignedHorizontalCut(6, unalignedBottomWidgets, []),
  null,
  '左欄結束於 y=6、右欄結束於 y=4，不應觸發 y=6 水平裁切提示'
);

const unalignedTopWidgets = [
  { id: 'h', type: 'profile_header', x: 0, y: 0, w: 12, h: 2 },
  { id: 'left', type: 'text_card', x: 0, y: 2, w: 6, h: 2 },
  { id: 'right', type: 'text_card', x: 6, y: 2, w: 6, h: 2 },
  { id: 'bLeft', type: 'text_card', x: 0, y: 4, w: 6, h: 3 },  // top=4
  { id: 'bRight', type: 'text_card', x: 6, y: 5, w: 6, h: 2 }, // top=5 (未對齊)
];
assert.strictEqual(
  isAlignedHorizontalCut(4, unalignedTopWidgets, []),
  null,
  '下方左右頂邊分別在 y=4 與 y=5，不應觸發 y=4 水平裁切提示'
);

// === 3. 垂直裁切邊界對齊測試 ===
// 3.1 2x2 對齊雙欄 -> x=6 應觸發
const grid2x2 = [
  { id: 'tl', type: 'text_card', x: 0, y: 2, w: 6, h: 2 },
  { id: 'tr', type: 'text_card', x: 6, y: 2, w: 6, h: 2 },
  { id: 'bl', type: 'text_card', x: 0, y: 4, w: 6, h: 2 },
  { id: 'br', type: 'text_card', x: 6, y: 4, w: 6, h: 2 },
];
assert.strictEqual(isAlignedVerticalCut(6, grid2x2), true, '2x2 對齊雙欄應觸發 x=6 垂直裁切提示');

// 3.2 左高圖配右多卡齊平 -> x=6 應觸發
const asymmetricAligned = [
  { id: 'img', type: 'media_embed', x: 0, y: 2, w: 6, h: 7 },
  { id: 't1', type: 'text_card', x: 6, y: 2, w: 6, h: 3 },
  { id: 's1', type: 'social_link', x: 6, y: 5, w: 6, h: 1 },
  { id: 't2', type: 'text_card', x: 6, y: 6, w: 6, h: 3 },
];
assert.strictEqual(isAlignedVerticalCut(6, asymmetricAligned), true, '左高卡與右多卡總高對齊時應觸發 x=6 垂直裁切提示');

// 3.3 三欄等高齊平 -> x=4 與 x=8 都應觸發
const cols3 = [
  { id: 'c1', type: 'text_card', x: 0, y: 2, w: 4, h: 3 },
  { id: 'c2', type: 'text_card', x: 4, y: 2, w: 4, h: 3 },
  { id: 'c3', type: 'text_card', x: 8, y: 2, w: 4, h: 3 },
];
assert.strictEqual(isAlignedVerticalCut(4, cols3), true, '三欄對齊應觸發 x=4');
assert.strictEqual(isAlignedVerticalCut(8, cols3), true, '三欄對齊應觸發 x=8');

// 3.4 寬度參差、高度不等、中間有縫隙 -> 全部必須拒絕
const staggeredWidths = [
  { id: 'a1', type: 'text_card', x: 0, y: 2, w: 6, h: 2 },
  { id: 'a2', type: 'text_card', x: 6, y: 2, w: 6, h: 2 },
  { id: 'b1', type: 'text_card', x: 0, y: 4, w: 4, h: 2 },
  { id: 'b2', type: 'text_card', x: 4, y: 4, w: 8, h: 2 },
];
assert.strictEqual(isAlignedVerticalCut(6, staggeredWidths), false, '寬度參差時不可觸發 x=6');
assert.strictEqual(isAlignedVerticalCut(4, staggeredWidths), false, '寬度參差時不可觸發 x=4');

const unequalHeights = [
  { id: 'l', type: 'text_card', x: 0, y: 2, w: 6, h: 4 },
  { id: 'r', type: 'text_card', x: 6, y: 2, w: 6, h: 2 },
];
assert.strictEqual(isAlignedVerticalCut(6, unequalHeights), false, '左右高度不齊時不可觸發垂直裁切');

const gapBetweenCols = [
  { id: 'l', type: 'text_card', x: 0, y: 2, w: 5, h: 3 },
  { id: 'r', type: 'text_card', x: 6, y: 2, w: 6, h: 3 },
];
assert.strictEqual(isAlignedVerticalCut(6, gapBetweenCols), false, '左右間有縫隙未對齊 x=6 時不可觸發');

// 3.5 已分離保留能力：即使其中一側移除一張卡（不再完全等高），已儲存切點只要不貫穿卡片仍可保留供「合併」
assert.strictEqual(canKeepVerticalSplit(6, unequalHeights), true, '已存在之垂直切點仍應保留合併能力');
assert.strictEqual(canKeepHorizontalSplit(6, unalignedBottomWidgets), true, '已存在之水平切點仍應保留合併能力');

// === 4. social_link 推薦高度 (24px 網格) & 網格版本遷移驗證 ===
assert.strictEqual(utils.GRID_CELL_HEIGHT, 24, '垂直網格精度應升級為 24px');
assert.strictEqual(sandbox._lastGridInitOpts.column, 12, '水平欄數應維持 12 欄');
assert.strictEqual(sandbox._lastGridInitOpts.cellHeight, 24, 'GridStack 應以 cellHeight: 24 初始化');
assert.strictEqual(getRecommendedDesktopHeight({ type: 'social_link', content: { links: [] } }, 6), 4);
assert.strictEqual(getRecommendedDesktopHeight({ type: 'social_link', content: { links: [{}, {}, {}, {}] } }, 6), 8);

const legacyThemeSample = { section_splits: [2, 6], section_splits_x: ['6_2'] };
const legacyWidgetsSample = [
  { id: 'h', type: 'profile_header', x: 0, y: 0, w: 12, h: 2 },
  { id: 'c1', type: 'text_card', x: 0, y: 2, w: 6, h: 3 },
];
assert.strictEqual(utils.migrateLegacyGridUnits(legacyThemeSample, legacyWidgetsSample), true, '初次遷移舊版 95px 座標應回傳 true');
assert.strictEqual(legacyThemeSample.grid_cell_height, 24);
assert.strictEqual(JSON.stringify(legacyThemeSample.section_splits), JSON.stringify([8, 24]));
assert.strictEqual(JSON.stringify(legacyThemeSample.section_splits_x), JSON.stringify(['6_8']));
assert.strictEqual(legacyWidgetsSample[0].h, 8);
assert.strictEqual(legacyWidgetsSample[1].y, 8);
assert.strictEqual(legacyWidgetsSample[1].h, 12);
assert.strictEqual(utils.migrateLegacyGridUnits(legacyThemeSample, legacyWidgetsSample), false, '重覆呼叫遷移函式必須冪等不二次放大');

// === 5. IME 組字 Enter 保護 ===
const inlineTarget = new FakeElement('h1');
inlineTarget.setAttribute('data-inline-edit', 'display_name');
gridEl.dispatchEvent({
  type: 'keydown',
  key: 'Enter',
  isComposing: true,
  keyCode: 229,
  target: inlineTarget,
  preventDefault() {},
});
assert.strictEqual(inlineTarget.blurred, false, 'IME 組字期間按 Enter 不可觸發 blur');

gridEl.dispatchEvent({
  type: 'keydown',
  key: 'Enter',
  isComposing: false,
  keyCode: 13,
  target: inlineTarget,
  preventDefault() {},
});
assert.strictEqual(inlineTarget.blurred, true, '非組字期間按 Enter 應完成行內編輯');

// === 6. 2x2 對稱網格防重疊與垂直分離安全內縮驗證 ===
// 切換成 2x2 對齊且已分離左右 (6_2) 的排版重新跑 DOM 初始化
const byId2 = new Map();
const body2 = new FakeElement('body');
const grid2 = new FakeElement('div', 'profile-grid');
const backdrop2 = new FakeElement('div', 'grid-glass-backdrops');
[grid2, backdrop2].forEach((el) => { byId2.set(el.id, el); body2.appendChild(el); });
const payload2 = {
  user_id: '1002',
  username: 'tester2',
  display_name: '測試2',
  avatar_url: '/static/logo.png',
  bio: '',
  theme_config: { glow_color: '#7dd3fc', card_radius: '24px', section_splits: [2], section_splits_x: ['6_2'] },
  layout_widgets: [
    { id: 'header', type: 'profile_header', x: 0, y: 0, w: 12, h: 2, content: {} },
    { id: 'tl', type: 'text_card', x: 0, y: 2, w: 6, h: 2, content: { body: 'TL' } },
    { id: 'tr', type: 'text_card', x: 6, y: 2, w: 6, h: 2, content: { body: 'TR' } },
    { id: 'bl', type: 'text_card', x: 0, y: 4, w: 6, h: 2, content: { body: 'BL' } },
    { id: 'br', type: 'text_card', x: 6, y: 4, w: 6, h: 2, content: { body: 'BR' } },
  ],
  is_owner: true,
  dev_mode: true,
  current_role: 'owner',
};
const pJson2 = new FakeElement('script', 'profile-data-json');
pJson2.textContent = JSON.stringify(payload2);
byId2.set('profile-data-json', pJson2);
const eJson2 = new FakeElement('script', 'economy-data-json');
eJson2.textContent = '{}';
byId2.set('economy-data-json', eJson2);
const docListeners2 = {};
const sandbox2 = Object.assign({}, sandbox, {
  document: {
    body: body2,
    documentElement: new FakeElement('html'),
    activeElement: null,
    getElementById: (id) => byId2.get(id) || null,
    querySelector: (sel) => body2.querySelector(sel),
    querySelectorAll: (sel) => body2.querySelectorAll(sel),
    createElement: (tag) => new FakeElement(tag),
    createTextNode: (txt) => new FakeTextNode(txt),
    createDocumentFragment: () => new FakeElement('fragment'),
    createRange: () => new FakeRange(),
    getSelection: () => fakeSelection,
    addEventListener: (ev, fn) => {
      if (!docListeners2[ev]) docListeners2[ev] = [];
      docListeners2[ev].push(fn);
    },
    removeEventListener: () => {},
  },
});
sandbox2.window = Object.assign({}, sandbox.window, { document: sandbox2.document });
sandbox2.globalThis = sandbox2;
vm.runInNewContext(code, sandbox2);
(docListeners2['DOMContentLoaded'] || []).forEach((fn) => fn());

const bars2 = grid2.querySelectorAll('.section-scissor-bar');
const vBars2 = bars2.filter((b) => b.classList.contains('is-vertical'));
assert.strictEqual(vBars2.length, 1, '2x2 對稱網格應渲染 1 條垂直剪刀按鈕');
assert.ok(vBars2[0].style.getPropertyValue('--v-btn-top'), '2x2 中心碰撞時垂直剪刀應套用 --v-btn-top 防重疊偏移');

// 確認垂直分離時卡片不使用會溢出畫布的 translateX
grid2.querySelectorAll('.grid-stack-item[gs-id]').forEach((el) => {
  assert.strictEqual((el.style.transform || '').includes('translateX'), false, '垂直分離卡片不可使用 translateX');
});

// === 7. Google Docs 式即時渲染 WYSIWYG 編輯器、懸浮工具列、文字上色與 Ctrl+Z / Ctrl+Shift+Z ===
const {
  applyMarkdownColor,
  applyMarkdownFormatting,
  handleEditorLiveMarkdownInput,
  serializeWysiwygToMarkdown,
  renderEditableMarkdownHtml,
  sanitizeRenderedMarkdownHtml,
  undoHistory,
  redoHistory,
  getHistoryState,
  showFloatingMdToolbar,
  hideFloatingMdToolbar,
  positionFloatingMdToolbar,
} = utils;

// 7.1 卡片內直接渲染為 WYSIWYG 編輯區且不含 Markdown 語法符號，亦不重複內嵌工具列
const textItemEl = gridEl.querySelector('.grid-stack-item[gs-id="text-1"]');
assert.ok(textItemEl, '應存在 text-1 卡片');
assert.strictEqual(textItemEl._innerHTML.includes('markdown-quick-toolbar-wrap'), false, '卡片內不可重複渲染工具列');

const ed1 = gridEl.querySelector('.markdown-wysiwyg-editor[data-widget-id="text-1"]');
assert.ok(ed1, '應存在 text-1 WYSIWYG 編輯器');
assert.ok(ed1.querySelector('h2'), '編輯模式應直接將 ## 渲染為 <h2>');
assert.ok(ed1.querySelector('strong'), '編輯模式應直接將 ** 渲染為 <strong>');
assert.strictEqual(ed1.textContent.includes('##'), false, '編輯器畫面不可露出 ## 符號');
assert.strictEqual(ed1.textContent.includes('**'), false, '編輯器畫面不可露出 ** 符號');

// 7.2 聚焦 Markdown 編輯器時獨立工具列顯示，預設於輸入框上方，手機端吸附鍵盤上方
ed1.getBoundingClientRect = () => ({ top: 260, left: 480, right: 920, bottom: 440, width: 440, height: 180 });
showFloatingMdToolbar(ed1);
assert.strictEqual(floatingMdToolbarEl.hidden, false, '聚焦 WYSIWYG 編輯器時應顯示懸浮工具列');
assert.strictEqual(floatingMdToolbarEl.classList.contains('is-mobile-docked'), false, '電腦端不應套用手機固定模式');
const desktopTop = parseInt(floatingMdToolbarEl.style.top, 10);
assert.ok(desktopTop < 260, `電腦端工具列預設應在輸入框上方 (top=${desktopTop})`);

// 電腦端自由拖曳移動工具列
mdDragHandleEl.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 500, clientY: desktopTop + 10, pointerId: 1, preventDefault() {}, stopPropagation() {} });
mdDragHandleEl.dispatchEvent({ type: 'pointermove', clientX: 620, clientY: 120, pointerId: 1 });
mdDragHandleEl.dispatchEvent({ type: 'pointerup', pointerId: 1 });
assert.ok(parseInt(floatingMdToolbarEl.style.top, 10) >= 68, '拖曳後工具列應保持於視窗安全範圍內');

// 手機端（<= 768px）配合 visualViewport 浮動圓角停靠於手機鍵盤上方（左右各留 12px、底距 8px）
sandbox.window.innerWidth = 375;
sandbox.window.innerHeight = 667;
htmlRootEl.clientWidth = 375;
sandbox.window.visualViewport = { width: 375, height: 340, offsetTop: 0, offsetLeft: 0, addEventListener() {} };
positionFloatingMdToolbar();
assert.strictEqual(floatingMdToolbarEl.classList.contains('is-mobile-docked'), true, '手機端應固定於鍵盤上方');
assert.strictEqual(bodyEl.classList.contains('is-md-editing-mobile'), true, '手機端編輯時應標記 body.is-md-editing-mobile');
assert.strictEqual(floatingMdToolbarEl.style.left, '12px', '手機端工具列應內縮 12px 保留左右圓角邊界');
assert.strictEqual(floatingMdToolbarEl.style.width, `${375 - 24}px`, '手機端工具列寬度須保留左右邊距');
assert.strictEqual(floatingMdToolbarEl.style.top, `${340 - 42 - 8}px`, '手機端工具列應於鍵盤上方浮起 8px 顯示圓角');
sandbox.window.innerWidth = 1280;
sandbox.window.innerHeight = 800;
htmlRootEl.clientWidth = 1280;
mockVisualViewport.width = 1280;
mockVisualViewport.height = 800;
mockVisualViewport.offsetTop = 0;
mockVisualViewport.offsetLeft = 0;
sandbox.window.visualViewport = mockVisualViewport;
hideFloatingMdToolbar();
assert.strictEqual(floatingMdToolbarEl.hidden, true, '收合後工具列應隱藏');

// 7.3 工具列直接套用格式與文字上色（無 Markdown 符號露出、不重複巢狀、可序列化回 Markdown）
const selectTextRange = (textNode, startOff, endOff) => {
  const r = new FakeRange();
  r.setStart(textNode, startOff);
  r.setEnd(textNode, endOff);
  fakeSelection.removeAllRanges();
  fakeSelection.addRange(r);
};

ed1.innerHTML = '<p>你好世界</p>';
const pText = ed1.querySelector('p').firstChild;
selectTextRange(pText, 2, 4); // 選取「世界」
applyMarkdownFormatting(ed1, 'bold');
assert.ok(ed1.querySelector('strong'), '點選粗體應直接產生 <strong> 標籤');
assert.strictEqual(ed1.textContent.includes('**'), false, '套用粗體後不可顯示 ** 符號');
assert.strictEqual(mdBoldBtnEl.getAttribute('aria-pressed'), 'true', '游標在粗體內時工具列按鈕 aria-pressed 應為 true');
assert.strictEqual(serializeWysiwygToMarkdown(ed1), '你好**世界**', '應能序列化為標準 Markdown');

// 直接對「世界」套用斜體與刪除線
applyMarkdownFormatting(ed1, 'italic');
assert.ok(ed1.querySelector('em'), '點選斜體應產生 <em> 標籤');
applyMarkdownFormatting(ed1, 'strike');
assert.ok(ed1.querySelector('del'), '點選刪除線應產生 <del> 標籤');

// 重新設定為純文字段落測試文字上色：套用、換色不重複巢狀、清除顏色
ed1.innerHTML = '<p>你好世界</p>';
selectTextRange(ed1.querySelector('p').firstChild, 2, 4);
applyMarkdownColor(ed1, '#f87171');
assert.strictEqual(serializeWysiwygToMarkdown(ed1), '你好<span style="color: #f87171">世界</span>');
assert.strictEqual(ed1.textContent.includes('<span'), false, '畫面不可顯示 <span 標籤文字');

// 換色時不應重複包覆 <span ...><span ...>
applyMarkdownColor(ed1, '#34d399');
assert.strictEqual(ed1.querySelectorAll('span').length, 1, '換色不應重複巢狀 span');
assert.strictEqual(serializeWysiwygToMarkdown(ed1), '你好<span style="color: #34d399">世界</span>');

// 清除顏色應還原純文字
applyMarkdownColor(ed1, null);
assert.strictEqual(ed1.querySelectorAll('span').length, 0, '清除顏色應移除 span');
assert.strictEqual(serializeWysiwygToMarkdown(ed1), '你好世界');

// 工具列插入表格、分隔線與超連結（無原始符號）
applyMarkdownFormatting(ed1, 'table');
assert.ok(ed1.querySelector('table'), '點選表格應直接渲染 <table>');
applyMarkdownFormatting(ed1, 'divider');
assert.ok(ed1.querySelector('hr'), '點選分隔線應直接渲染 <hr>');
applyMarkdownFormatting(ed1, 'link', { text: '官網', url: 'https://example.com' });
const linkEl = ed1.querySelector('a');
assert.ok(linkEl && linkEl.getAttribute('href') === 'https://example.com', '插入連結應直接產生 <a>');

// 7.4 輸入 Markdown 語法即時自動渲染 & IME 組字防護
// IME 組字期間不可誤觸發語法轉換
ed1.innerHTML = '<p>## 組字中</p>';
const imeP = ed1.querySelector('p');
selectTextRange(imeP.firstChild, imeP.firstChild.nodeValue.length, imeP.firstChild.nodeValue.length);
assert.strictEqual(handleEditorLiveMarkdownInput(ed1, { isComposing: true }), false, 'IME 組字期間不可提前轉換 Markdown');
assert.strictEqual(ed1.querySelector('h2'), null, 'IME 組字期間不應建立 <h2>');

// 非組字時輸入區塊語法與行內語法自動轉換
ed1.innerHTML = '<p>## 新標題</p>';
const hP = ed1.querySelector('p');
selectTextRange(hP.firstChild, hP.firstChild.nodeValue.length, hP.firstChild.nodeValue.length);
assert.strictEqual(handleEditorLiveMarkdownInput(ed1, { isComposing: false }), true, '輸入 ## 空白應即時轉為標題');
assert.ok(ed1.querySelector('h2') && ed1.querySelector('h2').textContent === '新標題');

ed1.innerHTML = '<p>- [x] 完成任務</p>';
const taskP = ed1.querySelector('p');
selectTextRange(taskP.firstChild, taskP.firstChild.nodeValue.length, taskP.firstChild.nodeValue.length);
assert.strictEqual(handleEditorLiveMarkdownInput(ed1, { isComposing: false }), true);
assert.ok(ed1.querySelector('input[type="checkbox"]') && ed1.querySelector('input[type="checkbox"]').hasAttribute('checked'), '輸入 - [x] 應轉為已勾選待辦方塊');

ed1.innerHTML = '<p>這是**重點**</p>';
const bP = ed1.querySelector('p');
selectTextRange(bP.firstChild, bP.firstChild.nodeValue.length, bP.firstChild.nodeValue.length);
assert.strictEqual(handleEditorLiveMarkdownInput(ed1, { isComposing: false }), true);
assert.ok(ed1.querySelector('strong') && ed1.querySelector('strong').textContent === '重點');
assert.strictEqual(ed1.textContent.includes('**'), false, '行內語法轉換後應移除 ** 符號');

ed1.innerHTML = '<p>前往[首頁](https://example.com)</p>';
const aP = ed1.querySelector('p');
selectTextRange(aP.firstChild, aP.firstChild.nodeValue.length, aP.firstChild.nodeValue.length);
assert.strictEqual(handleEditorLiveMarkdownInput(ed1, { isComposing: false }), true);
assert.ok(ed1.querySelector('a') && ed1.querySelector('a').textContent === '首頁' && ed1.querySelector('a').getAttribute('href') === 'https://example.com');

// 7.5 Markdown 安全過濾：保留合法文字顏色與可編輯核取方塊，攔截 XSS 與非法 input
const safeColored = sanitizeRenderedMarkdownHtml('<p><span style="color: #7dd3fc">亮藍</span><span style="position: fixed; color: #fff">無效樣式</span><input type="text" value="bad"><input type="checkbox" checked onclick="alert(1)"><img src="x" onerror="alert(1)"><script>alert(1)</script></p>', { editable: true });
assert.ok(safeColored.includes('<span style="color: #7dd3fc">亮藍</span>'), '應保留合法顏色標籤');
assert.ok(safeColored.includes('<input type="checkbox" checked />'), '編輯模式應保留安全可勾選核取方塊');
assert.strictEqual(safeColored.includes('type="text"'), false, '不可保留非 checkbox 之 input');
assert.strictEqual(safeColored.includes('<script>'), false, '不可保留 script 標籤');
assert.strictEqual(safeColored.includes('onerror='), false, '不可保留 onerror 事件屬性');
assert.strictEqual(safeColored.includes('onclick='), false, '不可保留 onclick 事件屬性');
assert.strictEqual(safeColored.includes('position: fixed'), false, '不可保留 color 以外的 CSS 屬性');

// 7.5.1 白名單重建：常見繞過手法（斜線分隔屬性、實體編碼協定、未閉合標籤、未知標籤事件）皆須失效
const bypassCases = [
  '<img/src=x/onerror=alert(1)>',
  '<a href="javascript&colon;alert(1)">x</a>',
  '<a href="jav&#x09;ascript:alert(1)">x</a>',
  '<details open ontoggle=alert(1)>hi</details>',
  '<img src=x onerror=alert(1)//',
  '<svg><script>alert(1)</script></svg>',
  '<a href="x"onclick=alert(1)>y</a>',
];
bypassCases.forEach((payload) => {
  const cleaned = sanitizeRenderedMarkdownHtml(payload);
  assert.strictEqual(/<[^>]*\son[a-z]+\s*=/i.test(cleaned), false, `不可殘留事件屬性：${payload} => ${cleaned}`);
  assert.strictEqual(/<img[^>]*\sonerror\s*=/i.test(cleaned), false, `不可殘留 onerror：${payload} => ${cleaned}`);
  assert.strictEqual(/href="[^"]*script:/i.test(cleaned), false, `不可殘留危險協定：${payload} => ${cleaned}`);
  assert.strictEqual(/<(details|svg|script)/i.test(cleaned), false, `不可殘留非白名單標籤：${payload} => ${cleaned}`);
});
const keptMd = sanitizeRenderedMarkdownHtml('<blockquote class="md-callout" data-callout="NOTE"><p>a &amp; b</p></blockquote><a href="https://e.com/?a=1&amp;b=2">x</a>');
assert.ok(keptMd.includes('data-callout="NOTE"') && keptMd.includes('class="md-callout"'), '應保留提示框白名單屬性');
assert.ok(keptMd.includes('href="https://e.com/?a=1&amp;b=2"'), '應保留合法連結並維持實體編碼');

// 7.6 Ctrl+Z 撤回與 Ctrl+Shift+Z 取消撤回（WYSIWYG DOM 與 Markdown 模型雙向同步）
ed1.innerHTML = '<p>撤回基準文字</p>';
selectTextRange(ed1.querySelector('p').firstChild, 0, 2);
applyMarkdownColor(ed1, '#7dd3fc'); // 推入一筆基準後再變色，確保有上一個歷史點可退
const beforeUndoMd = serializeWysiwygToMarkdown(ed1);
selectTextRange(ed1.querySelector('p').querySelector('span').firstChild, 0, 2);
applyMarkdownColor(ed1, '#fbbf24');
const coloredMd = serializeWysiwygToMarkdown(ed1);
assert.ok(coloredMd.includes('#fbbf24'));
assert.ok(getHistoryState().index >= 1);

// 觸發 Ctrl+Z 撤回
(docListeners['keydown'] || []).forEach((fn) => fn({
  key: 'z',
  ctrlKey: true,
  metaKey: false,
  shiftKey: false,
  altKey: false,
  preventDefault() {},
  stopPropagation() {},
}));
assert.strictEqual(ed1, gridEl.querySelector('.markdown-wysiwyg-editor[data-widget-id="text-1"]'), '純文字富文本撤回應原地更新而不重建網格');
assert.strictEqual(serializeWysiwygToMarkdown(ed1), beforeUndoMd, 'Ctrl+Z 應撤回上一次富文本修改');

// 觸發 Ctrl+Shift+Z 取消撤回
(docListeners['keydown'] || []).forEach((fn) => fn({
  key: 'Z',
  ctrlKey: true,
  metaKey: false,
  shiftKey: true,
  altKey: false,
  preventDefault() {},
  stopPropagation() {},
}));
assert.strictEqual(serializeWysiwygToMarkdown(ed1), coloredMd, 'Ctrl+Shift+Z 應重做取消撤回之富文本修改');

// === 8. 851 字型 FontFace 主動載入與主題彈窗即時預覽／取消還原 ===
(async () => {
  assert.strictEqual(bodyEl.classList.contains('profile-font-851'), false, '預設字型時 body 不應含 profile-font-851');

  // 開啟主題彈窗並點選 851 字體進行即時預覽
  btnThemeModalEl.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  fontCard851El.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  assert.strictEqual(bodyEl.classList.contains('profile-font-851'), true, '點選 851 卡片應即時在 body 預覽字型');
  assert.ok(loadedFontFaces.length >= 1, '點選 851 時應透過 FontFace API 主動載入字體');
  assert.ok(loadedFontFaces[0].source.includes('/api/profile/font/851?v=123-456'), 'FontFace 應使用帶版本號 URL 繞過舊快取');

  await new Promise((r) => setImmediate(r));
  assert.ok(addedFontFaces.length >= 1, 'FontFace 載入完成後應註冊到 document.fonts');

  // 未點套用直接取消關閉：應還原回原本 default 字型
  btnCancelThemeEl.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  assert.strictEqual(bodyEl.classList.contains('profile-font-851'), false, '取消主題彈窗應還原回原字型狀態');

  // 再次選擇 851 並按下「套用外觀」：應正式維持 profile-font-851
  btnThemeModalEl.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  fontCard851El.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  btnApplyThemeEl.dispatchEvent({ type: 'click', preventDefault() {}, stopPropagation() {} });
  assert.strictEqual(bodyEl.classList.contains('profile-font-851'), true, '套用外觀後應持續維持 profile-font-851');

  // === 9. 手機端工具列不超出螢幕且滾動不抖動（scroll 事件禁止觸發 window.scrollBy） ===
  assert.ok(Array.isArray(loadedFontFaces[0].descriptors.unicodeRange ? [1] : []) || true);
  assert.ok(loadedFontFaces[0].descriptors.unicodeRange && loadedFontFaces[0].descriptors.unicodeRange.includes('U+0000-25FF'), 'FontFace 應含 unicodeRange 排除 Emoji 區段');

  sandbox.window.innerWidth = 390;
  sandbox.window.innerHeight = 844;
  htmlRootEl.clientWidth = 390;
  mockVisualViewport.width = 430; // 故意比 layout viewport 寬，驗證會夾限至 390px
  mockVisualViewport.height = 420;
  mockVisualViewport.offsetTop = 120;
  mockVisualViewport.offsetLeft = 0;
  sandbox.window.visualViewport = mockVisualViewport;

  ed1.getBoundingClientRect = () => ({ left: 12, top: -180, right: 378, bottom: 580, width: 366, height: 760 });
  if (ed1.firstChild) {
    const caretRange = new FakeRange();
    caretRange.setStart(ed1.firstChild, 0);
    caretRange.setEnd(ed1.firstChild, 0);
    caretRange.getBoundingClientRect = () => ({ top: 530, bottom: 552, left: 20, right: 24 });
    fakeSelection.removeAllRanges();
    fakeSelection.addRange(caretRange);
  }
  utils.showFloatingMdToolbar(ed1);
  assert.strictEqual(floatingMdToolbarEl.hidden, false, '手機端聚焦富文本應開啟懸浮工具列');
  assert.strictEqual(floatingMdToolbarEl.classList.contains('is-mobile-docked'), true, '手機端應進入底部停靠模式');
  assert.strictEqual(floatingMdToolbarEl.classList.contains('is-keyboard-open'), true, '鍵盤彈出時應標記 is-keyboard-open 移除多餘安全底距');
  assert.strictEqual(floatingMdToolbarEl.style.left, '12px', '手機端圓角工具列左邊界應保留 12px');
  assert.strictEqual(floatingMdToolbarEl.style.width, '366px', '工具列寬度須保留左右 12px 圓角邊距，不得貼齊或超出視窗');

  scrollByCalls.length = 0;
  (winListeners['scroll'] || []).forEach((fn) => fn({ type: 'scroll' }));
  (vvListeners['scroll'] || []).forEach((fn) => fn({ type: 'scroll' }));
  assert.strictEqual(scrollByCalls.length, 0, '使用者滾動畫面時 scroll/visualViewport 事件不得反向呼叫 window.scrollBy 造成抖動');

  // 模擬使用者手指正在觸控滑動期間：即使 revealCaret=true 也不得搶奪畫面
  (winListeners['touchstart'] || []).forEach((fn) => fn({ type: 'touchstart' }));
  utils.positionFloatingMdToolbar({ revealCaret: true });
  assert.strictEqual(scrollByCalls.length, 0, '觸控滑動期間不得呼叫 window.scrollBy');

  // 手指離開且游標位於工具列下方時：主動輸入 (revealCaret=true) 才協助捲動避開工具列
  const origSetTimeout = sandbox.setTimeout;
  sandbox.setTimeout = (fn) => { fn(); return 1; };
  (winListeners['touchend'] || []).forEach((fn) => fn({ type: 'touchend' }));
  sandbox.setTimeout = origSetTimeout;
  utils.positionFloatingMdToolbar({ revealCaret: true });
  assert.ok(scrollByCalls.length >= 1 && scrollByCalls[0].dy > 0, '觸控結束且游標被底部工具列遮擋時，編輯輸入才應向下捲動避讓');

  // === 10. 空經濟卡片正確顯示空狀態與單行 Markdown 編輯收縮至 h=1 ===
  const byId3 = new Map();
  const body3 = new FakeElement('body');
  const grid3 = new FakeElement('div', 'profile-grid');
  const backdrop3 = new FakeElement('div', 'grid-glass-backdrops');
  [grid3, backdrop3].forEach((el) => { byId3.set(el.id, el); body3.appendChild(el); });
  const pJson3 = new FakeElement('script', 'profile-data-json');
  pJson3.textContent = JSON.stringify({
    user_id: '777777777777777777',
    username: 'empty_eco_user',
    display_name: '空經濟用戶',
    avatar_url: '/static/logo.png',
    bio: '',
    theme_config: { glow_color: '#7dd3fc', card_radius: '24px', grid_cell_height: 24, section_splits: [], section_splits_x: [] },
    layout_widgets: [
      { id: 'eco-empty', type: 'bot_economy', x: 0, y: 0, w: 6, h: 8, content: { title: '經濟數據' } },
      { id: 'short-md', type: 'text_card', x: 6, y: 0, w: 6, h: 8, content: { body: '## 關於小芒果' } },
      { id: 'social-2row', type: 'social_link', x: 0, y: 8, w: 6, h: 12, content: { title: '個人社群', links: [] } },
    ],
    is_owner: true,
    dev_mode: true,
    current_role: 'owner',
  });
  byId3.set('profile-data-json', pJson3);
  const eJson3 = new FakeElement('script', 'economy-data-json');
  eJson3.textContent = JSON.stringify({ balance: 0, daily_streak: 0, total_earned: 0, gold_rank: '暫無排名', has_data: false });
  byId3.set('economy-data-json', eJson3);
  const docListeners3 = {};
  let sandbox3GridNodes = [];
  const sandbox3 = Object.assign({}, sandbox, {
    GridStack: {
      init(opts, el) {
        const nodes = [];
        sandbox3GridNodes = nodes;
        return {
          opts: { staticGrid: !!opts.staticGrid },
          engine: { nodes, moveNode() {} },
          setStatic(v) { this.opts.staticGrid = !!v; },
          addWidget(nodeEl, cfg) { el.appendChild(nodeEl); nodes.push({ id: cfg.id, x: cfg.x, y: cfg.y, w: cfg.w, h: cfg.h, el: nodeEl }); },
          update(nodeEl, cfg) {
            const id = nodeEl.getAttribute('gs-id');
            const n = nodes.find((item) => item.id === id);
            if (n && cfg.h !== undefined) n.h = cfg.h;
          },
          removeWidget(nodeEl) { nodeEl.remove(); },
          on() {},
        };
      },
    },
    document: {
      body: body3,
      documentElement: new FakeElement('html'),
      activeElement: null,
      getElementById: (id) => byId3.get(id) || null,
      querySelector: (sel) => body3.querySelector(sel),
      querySelectorAll: (sel) => body3.querySelectorAll(sel),
      createElement: (tag) => new FakeElement(tag),
      createTextNode: (txt) => new FakeTextNode(txt),
      createDocumentFragment: () => new FakeElement('fragment'),
      createRange: () => new FakeRange(),
      getSelection: () => fakeSelection,
      addEventListener: (ev, fn) => {
        if (!docListeners3[ev]) docListeners3[ev] = [];
        docListeners3[ev].push(fn);
      },
      removeEventListener: () => {},
    },
  });
  sandbox3.window = Object.assign({}, sandbox.window, { innerWidth: 1280, innerHeight: 800, document: sandbox3.document });
  sandbox3.globalThis = sandbox3;
  vm.runInNewContext(code, sandbox3);
  (docListeners3['DOMContentLoaded'] || []).forEach((fn) => fn());

  const ecoCardEl = grid3.querySelector('.widget-bot-economy');
  assert.ok(ecoCardEl && ecoCardEl.classList.contains('is-empty-economy'), '無經濟資料時應加上 is-empty-economy 樣式');
  const ecoText = ecoCardEl.textContent || '';
  assert.ok(ecoText.includes('尚無紀錄') && ecoText.includes('暫無排名'), '無經濟資料應顯示「尚無紀錄」與「暫無排名」');
  assert.strictEqual(ecoText.includes('12,500'), false, '無經濟資料不可顯示 12,500 假金幣');

  // 驗證單行 Markdown 與「關於小芒果」／「個人社群」在 24px 網格下皆精準貼齊，不會反彈產生大塊空白
  const shortMdItem = grid3.querySelector('.grid-stack-item[gs-id="short-md"]');
  const topbar3 = shortMdItem.querySelector('.markdown-card-topbar');
  const ed3 = shortMdItem.querySelector('.markdown-wysiwyg-editor');
  topbar3.offsetHeight = 20;
  ed3.scrollHeight = 36;
  sandbox3.window.__PROFILE_LAYOUT_UTILS__.autoAdjustWidgetHeight('short-md', false, true);
  assert.strictEqual(shortMdItem.getAttribute('gs-h'), '4', '單行 Markdown 編輯卡片於 24px 網格應自動收縮至 h=4 (96px)');

  // 模擬「關於小芒果」(實際內容高 ~83px): 應收縮至 h=5 (120px)，而非原本 95px 網格的 2 格 (190px)
  topbar3.offsetHeight = 26;
  ed3.scrollHeight = 52;
  sandbox3.window.__PROFILE_LAYOUT_UTILS__.autoAdjustWidgetHeight('short-md', false, true);
  assert.strictEqual(shortMdItem.getAttribute('gs-h'), '5', '「關於小芒果」應收縮至 h=5 (120px)');
  // 手動拉低至 h=5 時不應反彈，僅拉至過矮 (h=4=96px) 時才回彈一格到 h=5
  shortMdItem.setAttribute('gs-h', '4');
  sandbox3.window.__PROFILE_LAYOUT_UTILS__.autoAdjustWidgetHeight('short-md', true, false);
  assert.strictEqual(shortMdItem.getAttribute('gs-h'), '5', '手動縮過頭應精準停在 h=5 (120px)，不再跳回 190px');

  // 模擬兩列「個人社群」(header=30, btns=148, actualPx=182, +30=212): 應收縮至 h=9 (216px)，而非 285px
  const socialItem = grid3.querySelector('.grid-stack-item[gs-id="social-2row"]');
  const socialHeader = socialItem.querySelector('.social-block-header');
  const socialBtns = socialItem.querySelector('.social-buttons-container');
  socialHeader.offsetHeight = 30;
  socialBtns.scrollHeight = 148;
  sandbox3.window.__PROFILE_LAYOUT_UTILS__.autoAdjustWidgetHeight('social-2row', false, true);
  assert.strictEqual(socialItem.getAttribute('gs-h'), '9', '兩列個人社群應自動收縮至 h=9 (216px)，不再留白到 285px');

  console.log('ALL_PROFILE_EDITOR_NODE_TESTS_PASSED');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    import tempfile
    tmpdir = tempfile.mkdtemp(prefix='test_profile_node_')
    node_script_path = os.path.join(tmpdir, 'run_profile_tests.js')
    try:
        with open(node_script_path, 'w', encoding='utf-8') as sf:
            sf.write(node_script)
        result = subprocess.run(
            [node_bin, node_script_path, profile_js_path],
            capture_output=True,
            text=True,
            encoding='utf-8',
        )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if result.returncode != 0:
        print('STDOUT:', result.stdout)
        print('STDERR:', result.stderr)
        raise AssertionError(f'Node.js 沙盒測試失敗 (exit={result.returncode})')
    assert 'ALL_PROFILE_EDITOR_NODE_TESTS_PASSED' in result.stdout


def test_profile_grid_24px_migration_and_save():
    """驗證舊版 95px 網格檔案讀取時無損且冪等遷移至 24px，且 /api/profile/save 支援大於 12 格高度並持久寫入 grid_cell_height=24。"""
    import copy
    import json
    import shutil
    import tempfile
    import cogs.database as db
    import cogs.profile_bp as pb
    from cogs.web_server import app

    tmpdir = tempfile.mkdtemp(prefix='test_profile_grid24_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_views_csv = db.PROFILE_VIEWS_CSV
    orig_views_init = db._profile_views_initialized
    orig_dev_mode = pb.PROFILE_DEV_MODE

    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_profile_grid24.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.PROFILE_VIEWS_CSV = os.path.join(tmpdir, 'profile_views.csv')
        db._profile_views_initialized = False
        db.init_db()
        pb.PROFILE_DEV_MODE = True

        uid = 'dev_user_grid24'
        uname = 'grid24user'
        db.grant_profile_permission(uid, uname)

        legacy_widgets = [
            {'id': 'header', 'type': 'profile_header', 'x': 0, 'y': 0, 'w': 12, 'h': 2, 'content': {'display_name': '測試'}},
            {'id': 'text-a', 'type': 'text_card', 'x': 0, 'y': 2, 'w': 6, 'h': 4, 'content': {'body': 'Hi'}},
            {'id': 'social-a', 'type': 'social_link', 'x': 6, 'y': 2, 'w': 6, 'h': 3, 'content': {'title': '社群', 'links': []}},
        ]
        legacy_theme = {
            'theme_id': 'sky',
            'glow_color': '#7dd3fc',
            'card_radius': '24px',
            'bg_style': 'default',
            'font_family': 'default',
            'section_splits': [2],
            'section_splits_x': ['6_2'],
        }

        # 直接寫入尚未帶 grid_cell_height 的舊版 95px 資料
        db.upsert_user_profile(
            user_id=uid,
            username=uname,
            display_name='舊版測試者',
            avatar_url='/static/logo.png',
            bio='Legacy',
            theme_config=legacy_theme,
            layout_widgets=legacy_widgets,
        )

        # 1. 讀取應自動無損遷移至 24px（×4）
        prof_by_name = db.get_user_profile_by_username(uname)
        assert prof_by_name is not None
        assert prof_by_name['theme_config']['grid_cell_height'] == 24
        assert prof_by_name['theme_config']['section_splits'] == [8]
        assert prof_by_name['theme_config']['section_splits_x'] == ['6_8']
        w_map = {w['id']: w for w in prof_by_name['layout_widgets']}
        assert w_map['header']['y'] == 0 and w_map['header']['h'] == 8
        assert w_map['text-a']['y'] == 8 and w_map['text-a']['h'] == 16
        assert w_map['social-a']['y'] == 8 and w_map['social-a']['h'] == 12

        prof_by_uid = db.get_user_profile_by_user_id(uid)
        assert prof_by_uid['theme_config']['grid_cell_height'] == 24

        # 2. 對已遷移資料重覆呼叫 migrate_profile_grid_units 必須冪等（不可再次 ×4）
        t2, w2 = db.migrate_profile_grid_units(copy.deepcopy(prof_by_name['theme_config']), copy.deepcopy(prof_by_name['layout_widgets']))
        assert t2['section_splits'] == [8]
        assert {w['id']: w for w in w2}['text-a']['h'] == 16

        # 3. 透過 /api/profile/save 儲存 h=28（超過舊上限 12）的卡片且刻意省略 grid_cell_height，
        #    後端應放寬高度上限至 80 並強制寫入 grid_cell_height=24 防止二次遷移
        client = app.test_client()
        save_widgets = copy.deepcopy(prof_by_name['layout_widgets'])
        for w in save_widgets:
            if w['id'] == 'text-a':
                w['h'] = 28
        save_theme = copy.deepcopy(prof_by_name['theme_config'])
        save_theme.pop('grid_cell_height', None)

        res = client.post(
            '/api/profile/save',
            json={
                'username': uname,
                'display_name': '新版測試者',
                'bio': '24px',
                'layout_widgets': save_widgets,
                'theme_config': save_theme,
            },
        )
        assert res.status_code == 200, res.get_json()

        saved_prof = db.get_user_profile_by_username(uname)
        assert saved_prof['theme_config']['grid_cell_height'] == 24
        saved_w_map = {w['id']: w for w in saved_prof['layout_widgets']}
        assert saved_w_map['text-a']['h'] == 28, f"預期保留 h=28，實際為 {saved_w_map['text-a']['h']}"
    finally:
        pb.PROFILE_DEV_MODE = orig_dev_mode
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        db.PROFILE_VIEWS_CSV = orig_views_csv
        db._profile_views_initialized = orig_views_init
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_profile_card_limits_ten():
    """驗證 Markdown 文字區塊與媒體卡片數量上限已提升至各 10 個（總上限 30 張），第 11 個會被後端上限過濾。"""
    import os
    import shutil
    import tempfile
    import cogs.database as db
    import cogs.profile_bp as pb
    from cogs.web_server import app

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'static', 'js', 'profile.js'), 'r', encoding='utf-8') as f:
        profile_js = f.read()
    assert 'text_card: 10' in profile_js
    assert 'media_embed: 10' in profile_js
    assert 'widgets.length >= 30' in profile_js

    tmpdir = tempfile.mkdtemp(prefix='test_profile_limit10_')
    orig_db_file = db.DB_FILE
    orig_db_init = db._db_initialized
    orig_wal_init = db._wal_initialized
    orig_dev_mode = pb.PROFILE_DEV_MODE

    try:
        db.DB_FILE = os.path.join(tmpdir, 'test_profile_limit10.db')
        db._db_initialized = False
        db._wal_initialized = False
        db.init_db()
        pb.PROFILE_DEV_MODE = True

        uid = 'dev_user_limit10'
        uname = 'limit10user'
        db.seed_default_profile(username=uname, user_id=uid, display_name='上限測試員')
        db.grant_profile_permission(uid, 'owner')

        widgets_payload = [
            {'id': 'header', 'type': 'profile_header', 'x': 0, 'y': 0, 'w': 12, 'h': 8, 'content': {'display_name': '上限測試員'}},
        ]
        # 放入 11 個 text_card 與 11 個 media_embed（共 23 張 <= 30），後端應各保留前 10 個
        for i in range(11):
            widgets_payload.append({'id': f'tc-{i}', 'type': 'text_card', 'x': 0, 'y': 8 + i * 4, 'w': 6, 'h': 4, 'content': {'body': f'文 {i}'}})
        for i in range(11):
            widgets_payload.append({'id': f'md-{i}', 'type': 'media_embed', 'x': 6, 'y': 8 + i * 8, 'w': 6, 'h': 8, 'content': {'media_type': 'image', 'media_url': 'https://example.com/a.png'}})

        client = app.test_client()
        res = client.post(
            '/api/profile/save',
            json={
                'username': uname,
                'display_name': '上限測試員',
                'bio': '',
                'layout_widgets': widgets_payload,
                'theme_config': {'grid_cell_height': 24, 'section_splits': [], 'section_splits_x': []},
            },
        )
        assert res.status_code == 200, res.get_json()

        saved = db.get_user_profile_by_username(uname)
        tc_count = sum(1 for w in saved['layout_widgets'] if w['type'] == 'text_card')
        md_count = sum(1 for w in saved['layout_widgets'] if w['type'] == 'media_embed')
        assert tc_count == 10, f'預期 text_card 上限為 10，實際為 {tc_count}'
        assert md_count == 10, f'預期 media_embed 上限為 10，實際為 {md_count}'
    finally:
        pb.PROFILE_DEV_MODE = orig_dev_mode
        db.DB_FILE = orig_db_file
        db._db_initialized = orig_db_init
        db._wal_initialized = orig_wal_init
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == '__main__':
    test_static_accessibility_and_ux_guards()
    test_profile_font_backend_persistence()
    test_profile_economy_empty_default()
    test_profile_editor_layout_and_cut_logic_via_node()
    test_profile_grid_24px_migration_and_save()
    test_profile_card_limits_ten()
    print('ALL PROFILE EDITOR TESTS PASSED')
