/**
 * 炙彗JI機器人 - Bento Grid 個人 Profile 編輯器前端邏輯
 * 嚴格遵守規範：全純文字按鈕、無 Emoji、卡片文字直接點擊編輯、Apple Liquid Glass 風格
 */

(function () {
  'use strict';

  // ==================== 1. 全域變數與狀態管理 ====================
  const profileJsonEl = document.getElementById('profile-data-json');
  const economyJsonEl = document.getElementById('economy-data-json');

  let parsedProfile = {};
  let parsedEconomy = {};

  try {
    if (profileJsonEl && profileJsonEl.textContent) {
      parsedProfile = JSON.parse(profileJsonEl.textContent.trim());
    }
  } catch (e) {
    parsedProfile = window.PROFILE_DATA || {};
  }

  try {
    if (economyJsonEl && economyJsonEl.textContent) {
      parsedEconomy = JSON.parse(economyJsonEl.textContent.trim());
    }
  } catch (e) {
    parsedEconomy = window.BOT_ECONOMY_DATA || {};
  }

  const profileData = Object.assign({}, window.PROFILE_DATA || {}, parsedProfile);
  const economyData = Object.assign({}, window.BOT_ECONOMY_DATA || {}, parsedEconomy);

  function isBotOwnerProfile() {
    const uid = String(profileData.user_id || '').trim();
    const uname = String(profileData.username || '').trim().toLowerCase();
    return Boolean(
      profileData.is_bot_owner_profile ||
      ['941935836189065236', '1477930950288478262', 'dev_user_patricksu', 'dev_user_chienjungsu'].includes(uid) ||
      ['chienjungsu', 'patricksu'].includes(uname)
    );
  }

  if (isBotOwnerProfile()) {
    economyData.gold_rank = '不參與排行';
  }

  const GRID_CELL_HEIGHT = 24;
  const LEGACY_GRID_SCALE_Y = 4;

  let widgets = JSON.parse(JSON.stringify(profileData.layout_widgets || []));
  let themeConfig = Object.assign(
    {
      theme_id: 'sky',
      glow_color: '#7dd3fc',
      card_radius: '24px',
      bg_style: 'default',
      font_family: 'default',
    },
    profileData.theme_config || {}
  );

  // 將舊版 95px 垂直網格資料無損且冪等地遷移至 24px（4 倍精度）網格座標
  function migrateLegacyGridUnits(themeCfg, widgetList) {
    if (!themeCfg || typeof themeCfg !== 'object') return false;
    if (Number(themeCfg.grid_cell_height) === GRID_CELL_HEIGHT) {
      return false;
    }

    if (Array.isArray(widgetList)) {
      widgetList.forEach((w) => {
        if (!w || typeof w !== 'object') return;
        const rawY = Number(w.y);
        const rawH = Number(w.h);
        w.y = Math.max(0, Math.round((Number.isFinite(rawY) ? rawY : 0) * LEGACY_GRID_SCALE_Y));
        w.h = Math.max(1, Math.round((Number.isFinite(rawH) && rawH > 0 ? rawH : 2) * LEGACY_GRID_SCALE_Y));
      });
    }

    if (Array.isArray(themeCfg.section_splits)) {
      const scaledSplits = [];
      themeCfg.section_splits.forEach((s) => {
        const val = Math.round(Number(s) * LEGACY_GRID_SCALE_Y);
        if (Number.isFinite(val) && val > 0 && !scaledSplits.includes(val)) {
          scaledSplits.push(val);
        }
      });
      scaledSplits.sort((a, b) => a - b);
      themeCfg.section_splits = scaledSplits;
    }

    if (Array.isArray(themeCfg.section_splits_x)) {
      const scaledX = [];
      themeCfg.section_splits_x.forEach((key) => {
        const parts = String(key).split('_');
        if (parts.length !== 2) return;
        const cutX = parseInt(parts[0], 10);
        const cutY = Math.round(Number(parts[1]) * LEGACY_GRID_SCALE_Y);
        if (!Number.isFinite(cutX) || !Number.isFinite(cutY)) return;
        const normKey = `${cutX}_${Math.max(0, cutY)}`;
        if (!scaledX.includes(normKey)) {
          scaledX.push(normKey);
        }
      });
      themeCfg.section_splits_x = scaledX;
    }

    themeCfg.grid_cell_height = GRID_CELL_HEIGHT;
    return true;
  }

  migrateLegacyGridUnits(themeConfig, widgets);

  const isOwner = Boolean(profileData.is_owner);
  const devMode = Boolean(profileData.dev_mode);
  const currentRole = profileData.current_role || 'owner';

  let isEditing = isOwner; // 擁有者預設為編輯模式
  let gridInstance = null;
  let editingCardId = null;
  let editingSocialLinkId = null;
  let pendingConfirmCallback = null;
  let isGridResizing = false;
  let isGridDragging = false;
  let draggedSocialBtn = null;
  let glassUpdateTimer = null;
  let mobileOrderChanged = false;
  const initialDesktopGeometry = new Map();
  let savedSnapshotJson = '';
  let hasUnsavedChanges = false;
  let lastFocusedBeforeModal = null;

  // 獨立懸浮 Markdown 工具列狀態
  let activeMarkdownTextarea = null;
  let savedMarkdownSelection = { start: 0, end: 0 };
  let savedEditorRange = null;
  let mdToolbarCustomPos = null;
  let isDraggingMdToolbar = false;
  let isInteractingWithColorPicker = false;
  let isInteractingWithLinkPopover = false;
  let isComposingEditor = false;
  let mdActiveColor = '#7dd3fc';
  let mdLinkPopoverMode = 'link';
  let mdEditingAnchorEl = null;
  let font851LoadPromise = null;
  let font851LoadedOk = false;

  // Ctrl+Z / Ctrl+Shift+Z 撤回與取消撤回歷史堆疊
  const MAX_HISTORY_ENTRIES = 60;
  let historyStack = [];
  let historyIndex = -1;
  let isRestoringHistory = false;
  let textUndoDebounceTimer = null;

  function isMobileViewport() {
    return window.innerWidth <= 768;
  }

  function snapshotDesktopGeometry() {
    initialDesktopGeometry.clear();
    widgets.forEach((w) => {
      if (w && w.id) {
        initialDesktopGeometry.set(w.id, {
          x: w.x !== undefined ? Number(w.x) : 0,
          y: w.y !== undefined ? Number(w.y) : 0,
          w: w.w !== undefined ? Number(w.w) : 6,
          h: w.h !== undefined ? Number(w.h) : 8,
        });
      }
    });
  }

  // 手機版自適應排版顯示卡片順序演算法：
  // 1. 個人名片 (profile_header) 永遠置頂
  // 2. 優先由左上到左下 (左側欄位由上而下)，再往右顯示 (依欄位由左至右、各欄內由上而下)
  function getMobileOrderedWidgets(list) {
    if (!Array.isArray(list) || list.length <= 1) return Array.isArray(list) ? list.slice() : [];

    const headers = list.filter((w) => w && w.type === 'profile_header');
    const others = list.filter((w) => w && w.type !== 'profile_header');
    if (others.length <= 1) return [...headers, ...others];

    const getGeo = (w) => {
      const saved = initialDesktopGeometry.get(w.id);
      const src = (isMobileViewport() && saved) ? saved : w;
      const x = src.x !== undefined ? Number(src.x) : 0;
      const y = src.y !== undefined ? Number(src.y) : 0;
      const wCols = src.w !== undefined ? Number(src.w) : 6;
      const hRows = src.h !== undefined ? Number(src.h) : 8;
      return { x, y, w: wCols, h: hRows };
    };

    function orderBandByColumns(bandItems) {
      if (bandItems.length <= 1) return bandItems.slice();
      const itemsWithGeo = bandItems.map((w, idx) => ({ w, idx, geo: getGeo(w) }));
      const byX = itemsWithGeo.slice().sort((a, b) => a.geo.x - b.geo.x || a.geo.y - b.geo.y || a.idx - b.idx);
      const colGroups = [];

      byX.forEach((item) => {
        const startX = item.geo.x;
        const endX = item.geo.x + Math.max(1, item.geo.w);
        const itemW = Math.max(1, item.geo.w);

        const group = colGroups.find((g) => {
          if (g.minX === startX) return true;
          const overlap = Math.min(g.maxX, endX) - Math.max(g.minX, startX);
          const minW = Math.min(g.maxX - g.minX, itemW);
          return overlap >= minW * 0.5;
        });

        if (group) {
          group.items.push(item);
          group.minX = Math.min(group.minX, startX);
          group.maxX = Math.max(group.maxX, endX);
        } else {
          colGroups.push({
            minX: startX,
            maxX: endX,
            items: [item],
          });
        }
      });

      colGroups.sort((a, b) => a.minX - b.minX);
      const result = [];
      colGroups.forEach((g) => {
        g.items.sort((a, b) => a.geo.y - b.geo.y || a.geo.x - b.geo.x || a.idx - b.idx);
        g.items.forEach((item) => result.push(item.w));
      });
      return result;
    }

    const sortedByY = others
      .map((w, idx) => ({ w, idx, geo: getGeo(w) }))
      .sort((a, b) => a.geo.y - b.geo.y || a.geo.x - b.geo.x || a.idx - b.idx);

    const orderedOthers = [];
    let currentBand = [];
    sortedByY.forEach((entry) => {
      if (entry.w.type === 'divider' || entry.geo.w >= 12) {
        if (currentBand.length > 0) {
          orderedOthers.push(...orderBandByColumns(currentBand));
          currentBand = [];
        }
        orderedOthers.push(entry.w);
      } else {
        currentBand.push(entry.w);
      }
    });
    if (currentBand.length > 0) {
      orderedOthers.push(...orderBandByColumns(currentBand));
    }

    return [...headers, ...orderedOthers];
  }

  function sortWidgetsForMobileOrder() {
    if (isMobileViewport() && mobileOrderChanged) return;
    const ordered = getMobileOrderedWidgets(widgets);
    if (ordered.length === widgets.length) {
      widgets.splice(0, widgets.length, ...ordered);
    }
  }

  function syncMobileDomOrder() {
    const gridEl = document.getElementById('profile-grid');
    if (!gridEl) return;
    if (isMobileViewport() && mobileOrderChanged) return;

    sortWidgetsForMobileOrder();
    const domNodes = Array.from(gridEl.querySelectorAll('.grid-stack-item[gs-id]'));
    if (domNodes.length <= 1) return;

    const currentDomIds = domNodes.map((el) => String(el.getAttribute('gs-id')));
    const targetIds = widgets.map((w) => String(w.id));
    const isSameOrder =
      currentDomIds.length === targetIds.length &&
      currentDomIds.every((id, idx) => id === targetIds[idx]);
    if (isSameOrder) return;

    widgets.forEach((w) => {
      const itemEl = gridEl.querySelector(`.grid-stack-item[gs-id="${w.id}"]`);
      if (itemEl) {
        gridEl.appendChild(itemEl);
      }
    });
  }

  function debouncedUpdateGlassSections() {
    if (glassUpdateTimer) clearTimeout(glassUpdateTimer);
    glassUpdateTimer = setTimeout(() => {
      glassUpdateTimer = null;
      updateGlassSections();
    }, 40);
  }

  // ==================== 1.5 各卡片類型數量上限與顯示名稱 ====================
  const CARD_LIMITS = {
    profile_header: 1,
    bot_economy: 1,
    text_card: 10,
    social_link: 5,
    media_embed: 10,
  };

  const CARD_TYPE_NAMES = {
    profile_header: '名片區塊',
    bot_economy: '經濟數據',
    text_card: '文字區塊',
    social_link: '社群連結區塊',
    media_embed: '圖片或YouTube嵌入',
  };

  // ==================== 2. 各卡片最小與最大長寬限制 (24px 精細垂直網格) ====================
  function getWidgetSizeLimits(type) {
    switch (type) {
      case 'profile_header':
        return { minW: 4, maxW: 12, minH: 6, maxH: 24 };
      case 'bot_economy':
        return { minW: 3, maxW: 12, minH: 6, maxH: 16 };
      case 'text_card':
        return { minW: 3, maxW: 12, minH: 2, maxH: 80 };
      case 'social_link':
        return { minW: 3, maxW: 12, minH: 3, maxH: 80 };
      case 'media_embed':
        return { minW: 2, maxW: 12, minH: 4, maxH: 48 };
      case 'divider':
        return { minW: 1, maxW: 12, minH: 2, maxH: 24 };
      default:
        return { minW: 1, maxW: 12, minH: 2, maxH: 80 };
    }
  }

  function getMediaGridHeightForRatio(aspectRatio, colW = 6) {
    const w = Math.max(2, Number(colW) || 6);
    const approxWidthPx = w * 85;
    const cellHeight = GRID_CELL_HEIGHT;
    const ratioStr = String(aspectRatio || '16 / 9').trim();
    let ratioVal = 16 / 9;
    if (ratioStr.includes('/')) {
      const parts = ratioStr.split('/').map((s) => parseFloat(s.trim()));
      if (parts.length === 2 && parts[0] > 0 && parts[1] > 0) {
        ratioVal = parts[0] / parts[1];
      }
    }
    const idealHeightPx = approxWidthPx / ratioVal;
    const limits = getWidgetSizeLimits('media_embed');
    return Math.max(limits.minH, Math.min(limits.maxH, Math.round(idealHeightPx / cellHeight)));
  }

  // 檢查卡片是否支援內容自適應高度 (文字區塊與社群連結區塊)
  function isAutoHeightCard(widget) {
    if (!widget) return false;
    return widget.type === 'text_card' || widget.type === 'social_link';
  }

  function isMarkdownCard(widget) {
    return isAutoHeightCard(widget);
  }

  // ==================== 2.5 Markdown 解析、安全過濾與所見即所得 (WYSIWYG) 雙向轉換引擎 ====================
  function normalizeCssColorValue(raw) {
    const val = String(raw || '').trim();
    if (/^#[0-9a-fA-F]{3,8}$/.test(val)) return val.toLowerCase();
    const rgbMatch = val.match(/^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$/);
    if (rgbMatch) {
      const r = Math.min(255, Number(rgbMatch[1]));
      const g = Math.min(255, Number(rgbMatch[2]));
      const b = Math.min(255, Number(rgbMatch[3]));
      return `rgb(${r}, ${g}, ${b})`;
    }
    return '';
  }

  function rgbToHexColor(raw) {
    const val = String(raw || '').trim();
    if (/^#[0-9a-fA-F]{6}$/.test(val)) return val.toLowerCase();
    if (/^#[0-9a-fA-F]{3}$/.test(val)) {
      return '#' + val[1] + val[1] + val[2] + val[2] + val[3] + val[3];
    }
    const m = val.match(/^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
    if (m) {
      const hex = (n) => Math.max(0, Math.min(255, parseInt(n, 10) || 0)).toString(16).padStart(2, '0');
      return `#${hex(m[1])}${hex(m[2])}${hex(m[3])}`;
    }
    return normalizeCssColorValue(val);
  }

  // Markdown 渲染結果白名單：僅允許下列標籤，並逐一重建屬性（未列出之標籤直接移除、保留內文）
  const MD_ALLOWED_TAGS = new Set([
    'p', 'br', 'hr', 'div', 'span', 'strong', 'b', 'em', 'i', 'u', 's', 'del', 'ins', 'mark', 'sub', 'sup', 'small', 'kbd',
    'code', 'pre', 'blockquote', 'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'a', 'img', 'input', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td', 'caption',
  ]);
  const MD_VOID_TAGS = new Set(['br', 'hr', 'img', 'input']);
  // 連同內容一併移除的危險容器標籤
  const MD_DROP_WITH_CONTENT_RE = /<(script|style|iframe|object|embed|form|textarea|select|option|noscript|template|svg|math|title|xmp|noembed|noframes)\b[^>]*>[\s\S]*?<\/\1\s*>/gi;
  const MD_CALLOUT_KINDS = new Set(['NOTE', 'TIP', 'IMPORTANT', 'WARNING', 'CAUTION']);

  function escapeMdAttr(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  // 解碼屬性值中的 HTML 實體（含 &colon; 等具名實體與十／十六進位數值實體），以便正確判定 URL 協定
  function decodeMdAttrEntities(val) {
    const named = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", colon: ':', tab: '\t', newline: '\n', nbsp: ' ', sol: '/', lpar: '(', rpar: ')' };
    return String(val ?? '').replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);?/gi, (m, ent) => {
      const key = ent.toLowerCase();
      if (key.startsWith('#x')) {
        const code = parseInt(key.slice(2), 16);
        return Number.isFinite(code) && code <= 0x10ffff ? String.fromCodePoint(code) : '';
      }
      if (key.startsWith('#')) {
        const code = parseInt(key.slice(1), 10);
        return Number.isFinite(code) && code <= 0x10ffff ? String.fromCodePoint(code) : '';
      }
      return Object.prototype.hasOwnProperty.call(named, key) ? named[key] : m;
    });
  }

  // 僅允許 http(s)、mailto 協定與站內相對路徑／錨點；其餘（javascript:、data:、vbscript: 等）一律拒絕
  function safeMdUrl(rawVal, { allowMailto = false } = {}) {
    const decoded = decodeMdAttrEntities(rawVal).trim();
    if (!decoded) return '';
    const compact = decoded.replace(/[\s\u0000-\u001F\u007F]+/g, '').toLowerCase();
    if (compact.startsWith('//')) return '';
    if (compact.startsWith('#') || compact.startsWith('/') || compact.startsWith('./') || compact.startsWith('../')) return decoded;
    if (compact.startsWith('http://') || compact.startsWith('https://')) return decoded;
    if (allowMailto && compact.startsWith('mailto:')) return decoded;
    // 無協定之相對路徑（不含冒號）視為安全
    if (!compact.includes(':')) return decoded;
    return '';
  }

  function parseMdAttributes(attrsStr) {
    const attrs = {};
    const re = /([^\s"'<>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
    let m;
    while ((m = re.exec(String(attrsStr || ''))) !== null) {
      const name = m[1].toLowerCase();
      if (Object.prototype.hasOwnProperty.call(attrs, name)) continue;
      const value = m[2] ?? m[3] ?? m[4];
      attrs[name] = value === undefined ? true : value;
    }
    return attrs;
  }

  function buildSafeMdTag(tag, attrs, editable) {
    const out = [];
    const strAttr = (name) => (typeof attrs[name] === 'string' ? attrs[name] : '');

    if (tag === 'input') {
      if (decodeMdAttrEntities(strAttr('type')).trim().toLowerCase() !== 'checkbox') return '';
      const isChecked = Object.prototype.hasOwnProperty.call(attrs, 'checked');
      return `<input type="checkbox"${isChecked ? ' checked' : ''}${editable ? '' : ' disabled'} />`;
    }

    if (tag === 'a') {
      const href = safeMdUrl(strAttr('href'), { allowMailto: true });
      out.push(` href="${escapeMdAttr(href || '#')}"`);
      if (strAttr('title')) out.push(` title="${escapeMdAttr(decodeMdAttrEntities(strAttr('title')))}"`);
      if (strAttr('target').toLowerCase() === '_blank') out.push(' target="_blank" rel="noopener noreferrer"');
    } else if (tag === 'img') {
      const src = safeMdUrl(strAttr('src'));
      if (!src) return '';
      out.push(` src="${escapeMdAttr(src)}"`);
      out.push(` alt="${escapeMdAttr(decodeMdAttrEntities(strAttr('alt')))}"`);
      if (strAttr('title')) out.push(` title="${escapeMdAttr(decodeMdAttrEntities(strAttr('title')))}"`);
    } else if (tag === 'span') {
      const styleBody = decodeMdAttrEntities(strAttr('style'));
      const colorDecl = styleBody.match(/(?:^|;)\s*color\s*:\s*([^;]+)/i);
      const safeColor = colorDecl ? normalizeCssColorValue(colorDecl[1]) : '';
      if (safeColor) out.push(` style="color: ${safeColor}"`);
    } else if (tag === 'ol') {
      const start = parseInt(strAttr('start'), 10);
      if (Number.isFinite(start) && start >= 0 && start < 100000) out.push(` start="${start}"`);
    } else if (tag === 'th' || tag === 'td') {
      const align = strAttr('align').toLowerCase();
      if (['left', 'center', 'right'].includes(align)) out.push(` align="${align}"`);
    } else if (tag === 'blockquote') {
      const kind = strAttr('data-callout').toUpperCase();
      if (MD_CALLOUT_KINDS.has(kind)) out.push(` data-callout="${kind}"`);
    }

    // class 僅保留預期之安全白名單
    if (strAttr('class')) {
      const safeTokens = strAttr('class')
        .split(/\s+/)
        .filter((tok) => /^(?:md-callout|md-task-list|md-task-item|language-[a-zA-Z0-9_-]+)$/.test(tok));
      if (safeTokens.length) out.push(` class="${safeTokens.join(' ')}"`);
    }

    return `<${tag}${out.join('')}${MD_VOID_TAGS.has(tag) ? ' /' : ''}>`;
  }

  /**
   * Markdown 渲染結果之白名單安全過濾：
   * 逐一比對標籤並依白名單「重建」標籤與屬性（而非從原字串中刪除危險片段），
   * 任何無法辨識為合法標籤的 `<` 一律轉義為 `&lt;`，杜絕 `<img/src=x/onerror=...>`、
   * 實體編碼 `javascript&colon;` 與未閉合標籤等繞過手法。
   */
  function sanitizeRenderedMarkdownHtml(html, options = {}) {
    if (!html) return '';
    const editable = Boolean(options.editable);
    let out = String(html);
    // 1. 移除危險容器標籤及其內容（含未閉合者之開頭標籤，後續步驟亦會轉義殘留之 <）
    let prev;
    do {
      prev = out;
      out = out.replace(MD_DROP_WITH_CONTENT_RE, '');
    } while (out !== prev);
    // 移除 HTML 註解
    out = out.replace(/<!--[\s\S]*?-->/g, '');

    // 2. 逐一處理標籤：合法者依白名單重建、不合法者移除，單獨的 < 轉義
    return out.replace(/<(\/?)([a-zA-Z][a-zA-Z0-9-]*)((?:\s|\/)[^<>]*)?>|</g, (full, closing, tagName, attrsStr) => {
      if (!tagName) return '&lt;';
      const tag = tagName.toLowerCase();
      if (!MD_ALLOWED_TAGS.has(tag)) return '';
      if (closing) return MD_VOID_TAGS.has(tag) ? '' : `</${tag}>`;
      return buildSafeMdTag(tag, parseMdAttributes(attrsStr), editable);
    });
  }

  function convertCalloutsAndTaskLists(html, editable = false) {
    let out = String(html || '');
    // Callout 提示框 (> [!NOTE])
    out = out.replace(
      /<blockquote>\s*<p>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:<br\s*\/?>|\s)*([\s\S]*?)<\/p>/gi,
      (m, kind, inner) => {
        const upper = String(kind || 'NOTE').toUpperCase();
        return `<blockquote class="md-callout" data-callout="${upper}"><p>${inner}</p>`;
      }
    );

    // 正規化 Marked 產出之待辦清單，確保具備一致 class 與 checkbox 狀態
    out = out.replace(/<ul>(\s*(?:<li>\s*(?:<input[^>]*type=["']?checkbox["']?[^>]*>|\[[ xX]\])[\s\S]*?<\/li>\s*)+)<\/ul>/gi, (m, listBody) => {
      const normalizedBody = listBody.replace(
        /<li>\s*(?:(<input[^>]*type=["']?checkbox["']?[^>]*>)|\[([ xX])\])\s*([\s\S]*?)<\/li>/gi,
        (liMatch, inputTag, bracketMark, itemText) => {
          const isChecked = inputTag ? /\bchecked\b/i.test(inputTag) : String(bracketMark || '').toLowerCase() === 'x';
          return `<li class="md-task-item"><input type="checkbox"${isChecked ? ' checked' : ''}${editable ? '' : ' disabled'} /><span>${itemText}</span></li>`;
        }
      );
      return `<ul class="md-task-list">${normalizedBody}</ul>`;
    });

    return out;
  }

  function parseInlineMarkdownToHtml(text) {
    if (!text) return '';
    const raw = String(text);
    const tokens = [];
    const stashToken = (html) => {
      const idx = tokens.length;
      tokens.push(html);
      return `@@MDTOK${idx}@@`;
    };

    // 保留安全 <span style="color: ...">
    let work = raw.replace(
      /<span\s+style=["']\s*color\s*:\s*([^;"']+)\s*;?\s*["']\s*>([\s\S]*?)<\/span>/gi,
      (m, rawColor, inner) => {
        const safeColor = normalizeCssColorValue(rawColor);
        if (!safeColor) return escapeHtml(m);
        return stashToken(`<span style="color: ${safeColor}">${parseInlineMarkdownToHtml(inner)}</span>`);
      }
    );

    // 行內代碼 `...`
    work = work.replace(/`([^`\n]+)`/g, (m, codeText) => stashToken(`<code>${escapeHtml(codeText)}</code>`));

    // 圖片 ![alt](url) 與超連結 [text](url)
    work = work.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (m, alt, url) => {
      return stashToken(`<img src="${escapeHtml(sanitizeUrl(url))}" alt="${escapeHtml(alt)}" />`);
    });
    work = work.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (m, label, url) => {
      return stashToken(`<a href="${escapeHtml(sanitizeUrl(url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`);
    });

    work = escapeHtml(work);

    // 粗斜體 / 粗體 / 斜體 / 刪除線
    work = work.replace(/\*\*\*([^\n*]+?)\*\*\*/g, '<strong><em>$1</em></strong>');
    work = work.replace(/\*\*([^\n*]+?)\*\*/g, '<strong>$1</strong>');
    work = work.replace(/__([^\n_]+?)__/g, '<strong>$1</strong>');
    work = work.replace(/(^|[^\*])\*([^\s*](?:[^\n*]*?[^\s*])?)\*/g, '$1<em>$2</em>');
    work = work.replace(/~~([^\n~]+?)~~/g, '<del>$1</del>');

    work = work.replace(/@@MDTOK(\d+)@@/g, (m, idxStr) => tokens[Number(idxStr)] ?? '');
    return work;
  }

  function parseMarkdownFallback(md) {
    const lines = String(md || '').replace(/\r\n?/g, '\n').split('\n');
    const htmlBlocks = [];
    let i = 0;

    const isTableSep = (line) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(line || '');
    const splitTableCells = (line) => {
      let clean = String(line || '').trim();
      if (clean.startsWith('|')) clean = clean.slice(1);
      if (clean.endsWith('|')) clean = clean.slice(0, -1);
      return clean.split('|').map((c) => c.trim());
    };

    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) {
        i += 1;
        continue;
      }

      // 程式碼區塊 ```
      const fenceMatch = line.match(/^```(.*)$/);
      if (fenceMatch) {
        const lang = fenceMatch[1].trim().replace(/[^a-zA-Z0-9_-]/g, '');
        i += 1;
        const codeLines = [];
        while (i < lines.length && !lines[i].startsWith('```')) {
          codeLines.push(lines[i]);
          i += 1;
        }
        if (i < lines.length && lines[i].startsWith('```')) i += 1;
        const cls = lang ? ` class="language-${lang}"` : '';
        htmlBlocks.push(`<pre><code${cls}>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
        continue;
      }

      // 分隔線 --- / *** / ___
      if (/^(?:---+|\*\*\*+|___+)\s*$/.test(line.trim())) {
        htmlBlocks.push('<hr />');
        i += 1;
        continue;
      }

      // 標題 # .. ######
      const hMatch = line.match(/^(#{1,6})\s+(.*)$/);
      if (hMatch) {
        const level = hMatch[1].length;
        htmlBlocks.push(`<h${level}>${parseInlineMarkdownToHtml(hMatch[2])}</h${level}>`);
        i += 1;
        continue;
      }

      // GFM 表格
      if (line.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const headers = splitTableCells(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
          rows.push(splitTableCells(lines[i]));
          i += 1;
        }
        const thead = `<thead><tr>${headers.map((h) => `<th>${parseInlineMarkdownToHtml(h)}</th>`).join('')}</tr></thead>`;
        const tbody = rows.length
          ? `<tbody>${rows.map((r) => `<tr>${headers.map((_, ci) => `<td>${parseInlineMarkdownToHtml(r[ci] || '')}</td>`).join('')}</tr>`).join('')}</tbody>`
          : '';
        htmlBlocks.push(`<table>${thead}${tbody}</table>`);
        continue;
      }

      // 引用與 [!NOTE] 提示框
      if (/^\s*>/.test(line)) {
        const qLines = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s*>\s?/, ''));
          i += 1;
        }
        const calloutMatch = qLines[0] && qLines[0].match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i);
        if (calloutMatch) {
          const bodyLines = calloutMatch[2] ? [calloutMatch[2], ...qLines.slice(1)] : qLines.slice(1);
          const contentHtml = bodyLines.length ? bodyLines.map((l) => parseInlineMarkdownToHtml(l)).join('<br />') : '筆記內容或重要備註';
          htmlBlocks.push(`<blockquote class="md-callout" data-callout="${calloutMatch[1].toUpperCase()}"><p>${contentHtml}</p></blockquote>`);
        } else {
          htmlBlocks.push(`<blockquote><p>${qLines.map((l) => parseInlineMarkdownToHtml(l)).join('<br />')}</p></blockquote>`);
        }
        continue;
      }

      // 待辦或無序清單
      if (/^\s*[-*+]\s+/.test(line)) {
        const items = [];
        let isTask = false;
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          const itemRaw = lines[i].replace(/^\s*[-*+]\s+/, '');
          const tMatch = itemRaw.match(/^\[([ xX])\]\s*(.*)$/);
          if (tMatch) {
            isTask = true;
            items.push({ task: true, checked: tMatch[1].toLowerCase() === 'x', text: tMatch[2] });
          } else {
            items.push({ task: false, text: itemRaw });
          }
          i += 1;
        }
        if (isTask) {
          const lis = items
            .map((it) => `<li class="md-task-item"><input type="checkbox"${it.checked ? ' checked' : ''} /><span>${parseInlineMarkdownToHtml(it.text)}</span></li>`)
            .join('');
          htmlBlocks.push(`<ul class="md-task-list">${lis}</ul>`);
        } else {
          const lis = items.map((it) => `<li>${parseInlineMarkdownToHtml(it.text)}</li>`).join('');
          htmlBlocks.push(`<ul>${lis}</ul>`);
        }
        continue;
      }

      // 有序清單
      const olStartMatch = line.match(/^\s*(\d+)\.\s+(.*)$/);
      if (olStartMatch) {
        const startNum = parseInt(olStartMatch[1], 10) || 1;
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+(.*)$/.test(lines[i])) {
          const m = lines[i].match(/^\s*\d+\.\s+(.*)$/);
          items.push(`<li>${parseInlineMarkdownToHtml(m ? m[1] : '')}</li>`);
          i += 1;
        }
        const startAttr = startNum !== 1 ? ` start="${startNum}"` : '';
        htmlBlocks.push(`<ol${startAttr}>${items.join('')}</ol>`);
        continue;
      }

      // 一般段落
      const pLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,6}\s|```|>\s?|\s*[-*+]\s+|\s*\d+\.\s+|(?:---+|\*\*\*+|___+)\s*$)/.test(lines[i])
      ) {
        if (lines[i].includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) break;
        pLines.push(parseInlineMarkdownToHtml(lines[i]));
        i += 1;
      }
      htmlBlocks.push(`<p>${pLines.join('<br />')}</p>`);
    }

    return htmlBlocks.join('');
  }

  function renderMarkdown(md, options = {}) {
    if (!md) return '';
    const editable = Boolean(options.editable);
    let html = '';
    if (typeof marked !== 'undefined') {
      try {
        html = marked.parse(md, { gfm: true, breaks: true });
        html = convertCalloutsAndTaskLists(html, editable);
        return sanitizeRenderedMarkdownHtml(html, { editable });
      } catch (err) {
        console.warn('Markdown parse error:', err);
      }
    }
    html = parseMarkdownFallback(md);
    html = convertCalloutsAndTaskLists(html, editable);
    return sanitizeRenderedMarkdownHtml(html, { editable });
  }

  function renderEditableMarkdownHtml(md) {
    const clean = String(md || '').replace(/\u200B/g, '');
    if (!clean.trim()) return '<p><br /></p>';
    return renderMarkdown(clean, { editable: true }) || '<p><br /></p>';
  }

  function serializeInlineNodeToMarkdown(node) {
    if (!node) return '';
    if (node.nodeType === 3) {
      return String(node.nodeValue || '').replace(/\u200B/g, '');
    }
    if (node.nodeType !== 1) return '';
    const tag = String(node.tagName || '').toUpperCase();
    if (tag === 'BR') return '\n';
    if (tag === 'INPUT') return '';
    if (tag === 'IMG') {
      const alt = node.getAttribute('alt') || '';
      const src = sanitizeUrl(node.getAttribute('src') || '');
      return `![${alt}](${src})`;
    }
    if (tag === 'HR') return '\n---\n';

    const childrenMd = Array.from(node.childNodes || []).map(serializeInlineNodeToMarkdown).join('');

    const wrapPreserveSpaces = (inner, marker) => {
      if (!inner || !inner.trim()) return inner;
      const lead = (inner.match(/^\s*/) || [''])[0];
      const trail = (inner.match(/\s*$/) || [''])[0];
      const core = inner.slice(lead.length, inner.length - trail.length);
      return `${lead}${marker}${core}${marker}${trail}`;
    };

    if (tag === 'STRONG' || tag === 'B') return wrapPreserveSpaces(childrenMd, '**');
    if (tag === 'EM' || tag === 'I') return wrapPreserveSpaces(childrenMd, '*');
    if (tag === 'DEL' || tag === 'S' || tag === 'STRIKE') return wrapPreserveSpaces(childrenMd, '~~');
    if (tag === 'CODE') {
      const cleanCode = childrenMd.replace(/`/g, '');
      return cleanCode ? `\`${cleanCode}\`` : '';
    }
    if (tag === 'SPAN') {
      const rawStyle = (node.style && (node.style.color || node.style.getPropertyValue?.('color'))) || '';
      let safeColor = rgbToHexColor(rawStyle);
      if (!safeColor && node.getAttribute) {
        const attrStyle = node.getAttribute('style') || '';
        const m = attrStyle.match(/color\s*:\s*([^;]+)/i);
        if (m) safeColor = rgbToHexColor(m[1]);
      }
      if (safeColor && childrenMd.replace(/\u200B/g, '')) {
        return `<span style="color: ${safeColor}">${childrenMd}</span>`;
      }
      return childrenMd;
    }
    if (tag === 'A') {
      const href = sanitizeUrl(node.getAttribute('href') || '#');
      const label = childrenMd || href;
      return `[${label}](${href})`;
    }
    return childrenMd;
  }

  function serializeBlockNodeToMarkdown(node) {
    if (!node) return null;
    if (node.nodeType === 3) {
      const txt = String(node.nodeValue || '').replace(/\u200B/g, '').trim();
      return txt || null;
    }
    if (node.nodeType !== 1) return null;
    const tag = String(node.tagName || '').toUpperCase();

    if (/^H([1-6])$/.test(tag)) {
      const level = Number(RegExp.$1);
      const inner = Array.from(node.childNodes || []).map(serializeInlineNodeToMarkdown).join('').replace(/\n+$/, '').trim();
      return inner ? `${'#'.repeat(level)} ${inner}` : '';
    }
    if (tag === 'HR') return '---';
    if (tag === 'PRE') {
      const rawCode = (node.textContent || '').replace(/\u200B/g, '').replace(/\n+$/, '');
      return `\`\`\`\n${rawCode}\n\`\`\``;
    }
    if (tag === 'BLOCKQUOTE') {
      const callout = node.getAttribute && node.getAttribute('data-callout');
      const innerParts = [];
      Array.from(node.childNodes || []).forEach((ch) => {
        const serialized = serializeBlockNodeToMarkdown(ch);
        if (serialized !== null && serialized !== '') innerParts.push(serialized);
      });
      if (innerParts.length === 0) {
        const flat = Array.from(node.childNodes || []).map(serializeInlineNodeToMarkdown).join('').trim();
        if (flat) innerParts.push(flat);
      }
      const lines = [];
      if (callout) lines.push(`> [!${String(callout).toUpperCase()}]`);
      innerParts.join('\n').split('\n').forEach((line) => {
        lines.push(`> ${line}`);
      });
      return lines.join('\n');
    }
    if (tag === 'UL' || tag === 'OL') {
      const isOrdered = tag === 'OL';
      let num = isOrdered ? (parseInt(node.getAttribute('start') || '1', 10) || 1) : 1;
      const lines = [];
      Array.from(node.children || []).forEach((li) => {
        if (String(li.tagName || '').toUpperCase() !== 'LI') return;
        const cb = li.querySelector ? li.querySelector('input[type="checkbox"]') : null;
        let lineText = '';
        Array.from(li.childNodes || []).forEach((ch) => {
          if (ch === cb) return;
          lineText += serializeInlineNodeToMarkdown(ch);
        });
        lineText = lineText.replace(/\n+$/, '');
        if (cb || (li.classList && li.classList.contains('md-task-item'))) {
          const checked = Boolean(cb && (cb.checked || cb.hasAttribute?.('checked')));
          lines.push(`- [${checked ? 'x' : ' '}] ${lineText}`);
        } else if (isOrdered) {
          lines.push(`${num}. ${lineText}`);
          num += 1;
        } else {
          lines.push(`- ${lineText}`);
        }
      });
      return lines.join('\n');
    }
    if (tag === 'TABLE') {
      const allRows = node.querySelectorAll ? Array.from(node.querySelectorAll('tr')) : [];
      if (allRows.length === 0) return '';
      const tableData = allRows.map((tr) =>
        Array.from(tr.children || [])
          .filter((c) => /^(TH|TD)$/i.test(String(c.tagName || '')))
          .map((cell) => Array.from(cell.childNodes || []).map(serializeInlineNodeToMarkdown).join('').replace(/\n+/g, ' ').replace(/\|/g, '\\|').trim())
      );
      if (tableData.length === 0 || tableData[0].length === 0) return '';
      const colCount = Math.max(...tableData.map((r) => r.length));
      const padRow = (r) => Array.from({ length: colCount }, (_, idx) => r[idx] || '');
      const mdLines = [];
      mdLines.push(`| ${padRow(tableData[0]).join(' | ')} |`);
      mdLines.push(`| ${Array.from({ length: colCount }, () => ':---').join(' | ')} |`);
      for (let r = 1; r < tableData.length; r++) {
        mdLines.push(`| ${padRow(tableData[r]).join(' | ')} |`);
      }
      return mdLines.join('\n');
    }
    if (tag === 'P' || tag === 'DIV') {
      let inner = Array.from(node.childNodes || []).map(serializeInlineNodeToMarkdown).join('');
      // 移除空行佔位用結尾單個 <br> 換行
      inner = inner.replace(/\n$/, '');
      return inner;
    }
    return serializeInlineNodeToMarkdown(node);
  }

  function serializeWysiwygToMarkdown(editorEl) {
    if (!editorEl) return '';
    const blocks = [];
    let inlineRun = '';
    const flushInline = () => {
      if (inlineRun.trim()) {
        blocks.push(inlineRun.replace(/\n+$/, ''));
      }
      inlineRun = '';
    };

    Array.from(editorEl.childNodes || []).forEach((node) => {
      if (node.nodeType === 1) {
        const tag = String(node.tagName || '').toUpperCase();
        if (/^(H[1-6]|P|DIV|UL|OL|BLOCKQUOTE|PRE|TABLE|HR)$/.test(tag)) {
          flushInline();
          const b = serializeBlockNodeToMarkdown(node);
          if (b !== null) blocks.push(b);
          return;
        }
      }
      inlineRun += serializeInlineNodeToMarkdown(node);
    });
    flushInline();

    while (blocks.length > 0 && blocks[blocks.length - 1] === '') {
      blocks.pop();
    }
    return blocks.join('\n\n').replace(/\u200B/g, '');
  }

  function getMarkdownInputValue(el) {
    if (!el) return '';
    if (el.classList && el.classList.contains('markdown-wysiwyg-editor')) {
      return serializeWysiwygToMarkdown(el);
    }
    if (typeof el.value === 'string') return el.value;
    return el.textContent || '';
  }

  function updateEditorEmptyState(editorEl) {
    if (!editorEl || !editorEl.classList || !editorEl.classList.contains('markdown-wysiwyg-editor')) return;
    const rawTxt = String(editorEl.textContent || '').replace(/\u200B/g, '').trim();
    const hasMedia = Boolean(editorEl.querySelector && editorEl.querySelector('img, hr, table, input, pre, ul, ol'));
    editorEl.classList.toggle('is-empty', !rawTxt && !hasMedia);
  }

  function getEditorSelectionRange(editorEl) {
    if (!editorEl) return null;
    if (typeof window.getSelection === 'function') {
      const sel = window.getSelection();
      if (sel && sel.rangeCount > 0) {
        const range = sel.getRangeAt(0);
        if (editorEl.contains(range.commonAncestorContainer || range.startContainer)) {
          return range;
        }
      }
    }
    if (savedEditorRange && editorEl.contains(savedEditorRange.startContainer)) {
      return savedEditorRange;
    }
    return null;
  }

  function setEditorSelectionRange(editorEl, startContainer, startOffset, endContainer = startContainer, endOffset = startOffset) {
    if (!editorEl || typeof document.createRange !== 'function') return null;
    const range = document.createRange();
    range.setStart(startContainer, startOffset);
    range.setEnd(endContainer, endOffset);
    savedEditorRange = range;
    if (typeof window.getSelection === 'function') {
      const sel = window.getSelection();
      if (sel) {
        sel.removeAllRanges();
        sel.addRange(range);
      }
    }
    return range;
  }

  function saveEditorSelection(editorEl) {
    const r = getEditorSelectionRange(editorEl);
    if (r) {
      savedEditorRange = typeof r.cloneRange === 'function' ? r.cloneRange() : r;
    }
  }

  function restoreEditorSelection(editorEl) {
    if (!editorEl) return null;
    if (savedEditorRange && editorEl.contains(savedEditorRange.startContainer)) {
      if (typeof window.getSelection === 'function') {
        const sel = window.getSelection();
        if (sel) {
          sel.removeAllRanges();
          sel.addRange(savedEditorRange);
        }
      }
      return savedEditorRange;
    }
    return getEditorSelectionRange(editorEl);
  }

  function getAncestorTag(node, editorEl, tagNames) {
    let cur = node;
    while (cur && cur !== editorEl) {
      if (cur.nodeType === 1 && tagNames.includes(String(cur.tagName || '').toUpperCase())) {
        return cur;
      }
      cur = cur.parentNode;
    }
    return null;
  }

  function getCurrentBlockElement(node, editorEl) {
    if (!node || !editorEl) return null;
    let cur = node.nodeType === 3 ? node.parentNode : node;
    while (cur && cur !== editorEl) {
      const tag = String(cur.tagName || '').toUpperCase();
      if (/^(H[1-6]|P|DIV|LI|PRE)$/.test(tag) && (cur.parentNode === editorEl || /^(UL|OL|BLOCKQUOTE)$/.test(String(cur.parentNode?.tagName || '').toUpperCase()))) {
        return cur;
      }
      if (cur.parentNode === editorEl && /^(BLOCKQUOTE|TABLE|HR)$/.test(tag)) {
        return cur;
      }
      cur = cur.parentNode;
    }
    return null;
  }

  function moveCaretAfterNode(editorEl, targetNode) {
    if (!editorEl || !targetNode || !targetNode.parentNode) return;
    let anchor = targetNode.nextSibling;
    if (!anchor || anchor.nodeType !== 3) {
      anchor = document.createTextNode('\u200B');
      if (targetNode.nextSibling) {
        targetNode.parentNode.insertBefore(anchor, targetNode.nextSibling);
      } else {
        targetNode.parentNode.appendChild(anchor);
      }
    } else if (!anchor.nodeValue) {
      anchor.nodeValue = '\u200B';
    }
    setEditorSelectionRange(editorEl, anchor, anchor.nodeValue.length);
  }

  function moveCaretIntoElementEnd(editorEl, el) {
    if (!editorEl || !el) return;
    if (el.lastChild && el.lastChild.nodeType === 3) {
      setEditorSelectionRange(editorEl, el.lastChild, (el.lastChild.nodeValue || '').length);
    } else if (el.firstChild && el.firstChild.nodeType === 3) {
      setEditorSelectionRange(editorEl, el.firstChild, (el.firstChild.nodeValue || '').length);
    } else {
      const anchor = document.createTextNode('\u200B');
      el.appendChild(anchor);
      setEditorSelectionRange(editorEl, anchor, 1);
    }
  }

  function syncEditorToModelAndUi(editorEl, recordHistory = true, options = {}) {
    if (!editorEl) return;
    updateEditorEmptyState(editorEl);
    const mdVal = serializeWysiwygToMarkdown(editorEl);
    const targetWId = editorEl.getAttribute('data-widget-id');
    const targetWidget = targetWId ? widgets.find((w) => w.id === targetWId) : null;
    if (targetWidget) {
      if (!targetWidget.content) targetWidget.content = {};
      targetWidget.content.body = mdVal;
    }
    if (targetWId) debouncedAutoAdjustWidgetHeight(targetWId);
    updateToolbarActiveStates(editorEl);
    positionFloatingMdToolbar({ revealCaret: Boolean(options && options.revealCaret) });
    markUnsavedState();
    if (recordHistory) pushHistory(true);
  }

  function updateToolbarActiveStates(editorEl) {
    const roleBar = document.getElementById('floating-md-toolbar-role');
    if (!roleBar) return;
    const range = getEditorSelectionRange(editorEl);
    const startNode = range ? range.startContainer : null;

    const states = {
      bold: Boolean(startNode && getAncestorTag(startNode, editorEl, ['STRONG', 'B'])),
      italic: Boolean(startNode && getAncestorTag(startNode, editorEl, ['EM', 'I'])),
      strike: Boolean(startNode && getAncestorTag(startNode, editorEl, ['DEL', 'S', 'STRIKE'])),
      heading: Boolean(startNode && getAncestorTag(startNode, editorEl, ['H1', 'H2', 'H3', 'H4', 'H5', 'H6'])),
      code: Boolean(startNode && getAncestorTag(startNode, editorEl, ['CODE', 'PRE'])),
      quote: Boolean(startNode && (() => {
        const bq = getAncestorTag(startNode, editorEl, ['BLOCKQUOTE']);
        return bq && (!bq.classList || !bq.classList.contains('md-callout'));
      })()),
      comment: Boolean(startNode && (() => {
        const bq = getAncestorTag(startNode, editorEl, ['BLOCKQUOTE']);
        return bq && bq.classList && bq.classList.contains('md-callout');
      })()),
      list: Boolean(startNode && (() => {
        const ul = getAncestorTag(startNode, editorEl, ['UL']);
        return ul && (!ul.classList || !ul.classList.contains('md-task-list'));
      })()),
      numlist: Boolean(startNode && getAncestorTag(startNode, editorEl, ['OL'])),
      task: Boolean(startNode && (() => {
        const ul = getAncestorTag(startNode, editorEl, ['UL']);
        return ul && ul.classList && ul.classList.contains('md-task-list');
      })()),
    };

    Object.entries(states).forEach(([fmt, active]) => {
      const btn = roleBar.querySelector(`.md-tool-btn[data-format="${fmt}"]`);
      if (btn) btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    const indicator = document.getElementById('md-color-indicator');
    if (indicator && startNode) {
      let cur = startNode.nodeType === 3 ? startNode.parentNode : startNode;
      let foundColor = '';
      while (cur && cur !== editorEl) {
        if (cur.nodeType === 1 && String(cur.tagName || '').toUpperCase() === 'SPAN') {
          const c = (cur.style && (cur.style.color || cur.style.getPropertyValue?.('color'))) || '';
          const hex = rgbToHexColor(c);
          if (hex) { foundColor = hex; break; }
        }
        cur = cur.parentNode;
      }
      if (foundColor) {
        mdActiveColor = foundColor;
        indicator.style.setProperty('--md-active-color', foundColor);
        indicator.style.backgroundColor = foundColor;
      }
    }
  }

  function unwrapDomTagKeepChildren(el) {
    if (!el || !el.parentNode) return [];
    const parent = el.parentNode;
    const moved = [];
    while (el.firstChild) {
      const child = el.firstChild;
      parent.insertBefore(child, el);
      moved.push(child);
    }
    parent.removeChild(el);
    return moved;
  }

  function stripNestedTagInFragment(fragment, tagNames, isColorSpanOnly = false) {
    if (!fragment) return;
    const walk = (root) => {
      Array.from(root.childNodes || []).forEach((ch) => {
        if (ch.nodeType !== 1) return;
        walk(ch);
        const tag = String(ch.tagName || '').toUpperCase();
        if (tagNames.includes(tag)) {
          if (!isColorSpanOnly) {
            unwrapDomTagKeepChildren(ch);
          } else {
            const hasColor = Boolean((ch.style && ch.style.color) || (ch.getAttribute && /color\s*:/i.test(ch.getAttribute('style') || '')));
            if (hasColor) unwrapDomTagKeepChildren(ch);
          }
        }
      });
    };
    walk(fragment);
  }

  function applyMarkdownColor(editorEl, colorHex) {
    if (!editorEl) return;
    if (!editorEl.classList || !editorEl.classList.contains('markdown-wysiwyg-editor')) {
      return;
    }

    editorEl.focus();
    let range = restoreEditorSelection(editorEl);
    if (!range) {
      const firstBlock = editorEl.firstElementChild || editorEl;
      range = document.createRange();
      range.selectNodeContents(firstBlock);
      range.collapse(false);
    }

    const isColorSpan = (el) =>
      el && el.nodeType === 1 && String(el.tagName || '').toUpperCase() === 'SPAN' &&
      Boolean((el.style && (el.style.color || el.style.getPropertyValue?.('color'))) || (el.getAttribute && /color\s*:/i.test(el.getAttribute('style') || '')));

    const findEnclosingColorSpan = (node) => {
      let cur = node && node.nodeType === 3 ? node.parentNode : node;
      while (cur && cur !== editorEl) {
        if (isColorSpan(cur)) return cur;
        cur = cur.parentNode;
      }
      return null;
    };

    if (!colorHex) {
      const enclosing = findEnclosingColorSpan(range.commonAncestorContainer || range.startContainer);
      if (enclosing) {
        const children = unwrapDomTagKeepChildren(enclosing);
        if (children.length > 0 && typeof range.selectNode === 'function') {
          setEditorSelectionRange(editorEl, children[0], 0, children[children.length - 1], (children[children.length - 1].nodeType === 3 ? children[children.length - 1].nodeValue.length : children[children.length - 1].childNodes.length));
        }
      } else if (!range.collapsed) {
        const frag = range.extractContents();
        stripNestedTagInFragment(frag, ['SPAN'], true);
        const first = frag.firstChild;
        const last = frag.lastChild;
        range.insertNode(frag);
        if (first && last) {
          setEditorSelectionRange(editorEl, first, 0, last, (last.nodeType === 3 ? last.nodeValue.length : last.childNodes.length));
        }
      }
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    const safeColor = normalizeCssColorValue(colorHex) || '#7dd3fc';
    mdActiveColor = safeColor;
    const indicator = document.getElementById('md-color-indicator');
    if (indicator) {
      indicator.style.setProperty('--md-active-color', safeColor);
      indicator.style.backgroundColor = safeColor;
    }

    const enclosing = findEnclosingColorSpan(range.commonAncestorContainer || range.startContainer);
    if (range.collapsed) {
      if (enclosing) {
        enclosing.style.color = safeColor;
        enclosing.setAttribute('style', `color: ${safeColor}`);
      } else {
        const span = document.createElement('span');
        span.setAttribute('style', `color: ${safeColor}`);
        const anchor = document.createTextNode('\u200B');
        span.appendChild(anchor);
        range.insertNode(span);
        setEditorSelectionRange(editorEl, anchor, 1);
      }
    } else if (enclosing && String(enclosing.textContent || '').trim() === String(range.toString() || '').trim()) {
      enclosing.style.color = safeColor;
      enclosing.setAttribute('style', `color: ${safeColor}`);
    } else {
      const frag = range.extractContents();
      stripNestedTagInFragment(frag, ['SPAN'], true);
      const span = document.createElement('span');
      span.setAttribute('style', `color: ${safeColor}`);
      span.appendChild(frag);
      range.insertNode(span);
      if (span.firstChild) {
        setEditorSelectionRange(editorEl, span.firstChild, 0, span.lastChild, (span.lastChild.nodeType === 3 ? span.lastChild.nodeValue.length : span.lastChild.childNodes.length));
      }
    }

    syncEditorToModelAndUi(editorEl, true);
  }

  function closeMdLinkPopover() {
    const popover = document.getElementById('md-link-popover');
    if (popover) popover.hidden = true;
    isInteractingWithLinkPopover = false;
    mdEditingAnchorEl = null;
    document.querySelectorAll('.md-tool-btn[data-format="link"], .md-tool-btn[data-format="image"]').forEach((b) => {
      b.setAttribute('aria-expanded', 'false');
    });
  }

  function openMdLinkPopover(mode = 'link') {
    const popover = document.getElementById('md-link-popover');
    const textLabel = document.getElementById('md-link-text-label');
    const textInput = document.getElementById('md-link-text-input');
    const urlLabel = document.getElementById('md-link-url-label');
    const urlInput = document.getElementById('md-link-url-input');
    const removeBtn = document.getElementById('md-link-remove-btn');
    if (!popover || !textInput || !urlInput) return;

    closeMdColorPopover();
    mdLinkPopoverMode = mode === 'image' ? 'image' : 'link';
    mdEditingAnchorEl = null;

    let initialText = '';
    let initialUrl = '';
    if (activeMarkdownTextarea) {
      saveEditorSelection(activeMarkdownTextarea);
      const range = getEditorSelectionRange(activeMarkdownTextarea);
      if (range) {
        initialText = range.toString ? range.toString() : '';
        if (mdLinkPopoverMode === 'link') {
          const existingAnchor = getAncestorTag(range.startContainer, activeMarkdownTextarea, ['A']);
          if (existingAnchor) {
            mdEditingAnchorEl = existingAnchor;
            initialText = initialText || existingAnchor.textContent || '';
            initialUrl = existingAnchor.getAttribute('href') || '';
          }
        }
      }
    }

    if (textLabel) textLabel.textContent = mdLinkPopoverMode === 'image' ? '圖片說明 (Alt)' : '顯示文字';
    if (urlLabel) urlLabel.textContent = mdLinkPopoverMode === 'image' ? '圖片網址' : '連結網址';
    textInput.value = initialText;
    urlInput.value = initialUrl || (mdLinkPopoverMode === 'image' ? '' : 'https://');
    if (removeBtn) removeBtn.hidden = !mdEditingAnchorEl;

    isInteractingWithLinkPopover = true;
    popover.hidden = false;
    const triggerSelector = `.md-tool-btn[data-format="${mdLinkPopoverMode}"]`;
    document.querySelectorAll(triggerSelector).forEach((b) => {
      b.setAttribute('aria-expanded', 'true');
    });
    const triggerEl = document.querySelector(triggerSelector);
    if (typeof clampToolbarPopoverPosition === 'function') {
      clampToolbarPopoverPosition(popover, triggerEl);
    }
    setTimeout(() => {
      if (!initialText) textInput.focus();
      else urlInput.focus();
    }, 10);
  }

  function applyMarkdownFormatting(editorEl, format, customData = null) {
    if (!editorEl || !editorEl.classList || !editorEl.classList.contains('markdown-wysiwyg-editor')) return;

    if ((format === 'link' || format === 'image') && !customData) {
      openMdLinkPopover(format);
      return;
    }

    editorEl.focus();
    let range = restoreEditorSelection(editorEl);
    if (!range) {
      let target = editorEl.lastElementChild;
      if (!target) {
        target = document.createElement('p');
        target.appendChild(document.createElement('br'));
        editorEl.appendChild(target);
      }
      range = document.createRange();
      range.selectNodeContents(target);
      range.collapse(false);
    }

    const inlineTagMap = {
      bold: { tag: 'strong', match: ['STRONG', 'B'] },
      italic: { tag: 'em', match: ['EM', 'I'] },
      strike: { tag: 'del', match: ['DEL', 'S', 'STRIKE'] },
      code: { tag: 'code', match: ['CODE'] },
    };

    if (format === 'code') {
      const selStr = range.toString ? range.toString() : '';
      const insidePre = getAncestorTag(range.startContainer, editorEl, ['PRE']);
      if (insidePre) {
        const p = document.createElement('p');
        p.textContent = (insidePre.textContent || '').replace(/\u200B/g, '');
        if (!p.textContent) p.appendChild(document.createElement('br'));
        insidePre.parentNode.replaceChild(p, insidePre);
        moveCaretIntoElementEnd(editorEl, p);
        syncEditorToModelAndUi(editorEl, true);
        return;
      }
      if (selStr.includes('\n') || selStr.length > 35) {
        const pre = document.createElement('pre');
        const codeEl = document.createElement('code');
        codeEl.textContent = selStr || '代碼區塊';
        pre.appendChild(codeEl);
        range.deleteContents();
        range.insertNode(pre);
        moveCaretIntoElementEnd(editorEl, codeEl);
        syncEditorToModelAndUi(editorEl, true);
        return;
      }
    }

    if (inlineTagMap[format]) {
      const { tag, match } = inlineTagMap[format];
      const enclosing = getAncestorTag(range.startContainer, editorEl, match);
      if (range.collapsed) {
        if (enclosing) {
          // 游標位於已格式化的標籤內：將游標跳出至後方空白錨點（如 Google Docs 再按一次取消粗體）
          moveCaretAfterNode(editorEl, enclosing);
        } else {
          const el = document.createElement(tag);
          const anchor = document.createTextNode('\u200B');
          el.appendChild(anchor);
          range.insertNode(el);
          setEditorSelectionRange(editorEl, anchor, 1);
        }
      } else if (enclosing && range.endContainer && getAncestorTag(range.endContainer, editorEl, match) === enclosing) {
        const children = unwrapDomTagKeepChildren(enclosing);
        if (children.length > 0) {
          const last = children[children.length - 1];
          setEditorSelectionRange(editorEl, children[0], 0, last, (last.nodeType === 3 ? last.nodeValue.length : last.childNodes.length));
        }
      } else {
        const frag = range.extractContents();
        stripNestedTagInFragment(frag, match);
        if (!String(frag.textContent || '').replace(/\u200B/g, '')) {
          frag.appendChild(document.createTextNode('\u200B'));
        }
        const wrapper = document.createElement(tag);
        wrapper.appendChild(frag);
        range.insertNode(wrapper);
        if (wrapper.firstChild) {
          const last = wrapper.lastChild;
          setEditorSelectionRange(editorEl, wrapper.firstChild, 0, last, (last.nodeType === 3 ? last.nodeValue.length : last.childNodes.length));
        }
      }
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    const ensureEditableBlock = () => {
      let blk = getCurrentBlockElement(range.startContainer, editorEl);
      if (!blk) {
        blk = document.createElement('p');
        blk.appendChild(document.createElement('br'));
        editorEl.appendChild(blk);
      }
      return blk;
    };

    if (format === 'heading') {
      const existingH = getAncestorTag(range.startContainer, editorEl, ['H1', 'H2', 'H3', 'H4', 'H5', 'H6']);
      const targetBlk = existingH || ensureEditableBlock();
      const newTag = existingH ? 'p' : 'h2';
      const replacementEl = document.createElement(newTag);
      while (targetBlk.firstChild) replacementEl.appendChild(targetBlk.firstChild);
      if (!replacementEl.childNodes.length) replacementEl.appendChild(document.createElement('br'));
      targetBlk.parentNode.replaceChild(replacementEl, targetBlk);
      moveCaretIntoElementEnd(editorEl, replacementEl);
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    if (format === 'quote' || format === 'comment') {
      const existingBq = getAncestorTag(range.startContainer, editorEl, ['BLOCKQUOTE']);
      const wantCallout = format === 'comment';
      if (existingBq && (!wantCallout || (existingBq.classList && existingBq.classList.contains('md-callout')))) {
        const moved = [];
        while (existingBq.firstChild) {
          const ch = existingBq.firstChild;
          existingBq.parentNode.insertBefore(ch, existingBq);
          moved.push(ch);
        }
        existingBq.parentNode.removeChild(existingBq);
        if (moved.length > 0) moveCaretIntoElementEnd(editorEl, moved[moved.length - 1]);
      } else if (existingBq && wantCallout) {
        existingBq.classList.add('md-callout');
        existingBq.setAttribute('data-callout', 'NOTE');
      } else {
        const blk = ensureEditableBlock();
        const bq = document.createElement('blockquote');
        if (wantCallout) {
          bq.className = 'md-callout';
          bq.setAttribute('data-callout', 'NOTE');
        }
        const innerP = document.createElement('p');
        while (blk.firstChild) innerP.appendChild(blk.firstChild);
        if (!String(innerP.textContent || '').replace(/\u200B/g, '').trim() && wantCallout) {
          innerP.innerHTML = '';
          innerP.appendChild(document.createTextNode('筆記內容或重要備註'));
        } else if (!innerP.childNodes.length) {
          innerP.appendChild(document.createElement('br'));
        }
        bq.appendChild(innerP);
        blk.parentNode.replaceChild(bq, blk);
        moveCaretIntoElementEnd(editorEl, innerP);
      }
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    if (format === 'list' || format === 'numlist' || format === 'task') {
      const existingList = getAncestorTag(range.startContainer, editorEl, ['UL', 'OL']);
      const existingIsTask = Boolean(existingList && existingList.classList && existingList.classList.contains('md-task-list'));
      const existingKind = existingList ? (existingIsTask ? 'task' : (String(existingList.tagName).toUpperCase() === 'OL' ? 'numlist' : 'list')) : null;
      const currentLi = getAncestorTag(range.startContainer, editorEl, ['LI']);

      if (existingList && existingKind === format && currentLi) {
        const p = document.createElement('p');
        const cb = currentLi.querySelector ? currentLi.querySelector('input[type="checkbox"]') : null;
        Array.from(currentLi.childNodes || []).forEach((ch) => {
          if (ch !== cb) p.appendChild(ch);
        });
        if (!p.childNodes.length) p.appendChild(document.createElement('br'));
        if (existingList.children.length <= 1) {
          existingList.parentNode.replaceChild(p, existingList);
        } else {
          existingList.removeChild(currentLi);
          existingList.parentNode.insertBefore(p, existingList.nextSibling);
        }
        moveCaretIntoElementEnd(editorEl, p);
        syncEditorToModelAndUi(editorEl, true);
        return;
      }

      const targetTag = format === 'numlist' ? 'ol' : 'ul';
      const newList = document.createElement(targetTag);
      if (format === 'task') newList.className = 'md-task-list';
      const li = document.createElement('li');
      if (format === 'task') {
        li.className = 'md-task-item';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        const span = document.createElement('span');
        li.appendChild(cb);
        li.appendChild(span);
        const sourceBlk = currentLi || ensureEditableBlock();
        const oldCb = sourceBlk.querySelector ? sourceBlk.querySelector('input[type="checkbox"]') : null;
        while (sourceBlk.firstChild) {
          const ch = sourceBlk.firstChild;
          if (ch === oldCb) { sourceBlk.removeChild(ch); continue; }
          span.appendChild(ch);
        }
        if (!span.childNodes.length) span.appendChild(document.createTextNode('\u200B'));
        newList.appendChild(li);
        if (existingList && existingList.children.length <= 1) {
          existingList.parentNode.replaceChild(newList, existingList);
        } else if (existingList && currentLi) {
          existingList.parentNode.replaceChild(newList, existingList);
        } else {
          sourceBlk.parentNode.replaceChild(newList, sourceBlk);
        }
        moveCaretIntoElementEnd(editorEl, span);
      } else {
        const sourceBlk = currentLi || ensureEditableBlock();
        const oldCb = sourceBlk.querySelector ? sourceBlk.querySelector('input[type="checkbox"]') : null;
        while (sourceBlk.firstChild) {
          const ch = sourceBlk.firstChild;
          if (ch === oldCb) { sourceBlk.removeChild(ch); continue; }
          li.appendChild(ch);
        }
        if (!li.childNodes.length) li.appendChild(document.createTextNode('\u200B'));
        newList.appendChild(li);
        if (existingList) {
          Array.from(existingList.children).forEach((oldLi) => {
            if (oldLi === currentLi) return;
            const clonedLi = document.createElement('li');
            const cOld = oldLi.querySelector ? oldLi.querySelector('input[type="checkbox"]') : null;
            while (oldLi.firstChild) {
              const ch = oldLi.firstChild;
              if (ch === cOld) { oldLi.removeChild(ch); continue; }
              clonedLi.appendChild(ch);
            }
            newList.appendChild(clonedLi);
          });
          existingList.parentNode.replaceChild(newList, existingList);
        } else {
          sourceBlk.parentNode.replaceChild(newList, sourceBlk);
        }
        moveCaretIntoElementEnd(editorEl, li);
      }
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    if (format === 'divider') {
      const blk = ensureEditableBlock();
      const hr = document.createElement('hr');
      const nextP = document.createElement('p');
      nextP.appendChild(document.createElement('br'));
      blk.parentNode.insertBefore(hr, blk.nextSibling);
      blk.parentNode.insertBefore(nextP, hr.nextSibling);
      setEditorSelectionRange(editorEl, nextP, 0);
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    if (format === 'table') {
      const blk = ensureEditableBlock();
      const table = document.createElement('table');
      table.innerHTML = '<thead><tr><th>欄位 1</th><th>欄位 2</th></tr></thead><tbody><tr><td>項目 A</td><td>項目 B</td></tr></tbody>';
      const nextP = document.createElement('p');
      nextP.appendChild(document.createElement('br'));
      blk.parentNode.insertBefore(table, blk.nextSibling);
      blk.parentNode.insertBefore(nextP, table.nextSibling);
      const firstCell = table.querySelector('td') || table.querySelector('th');
      if (firstCell) moveCaretIntoElementEnd(editorEl, firstCell);
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    if (format === 'link' && customData) {
      const rawUrl = String(customData.url || '').trim();
      if (customData.remove && mdEditingAnchorEl && editorEl.contains(mdEditingAnchorEl)) {
        const moved = unwrapDomTagKeepChildren(mdEditingAnchorEl);
        if (moved.length) moveCaretIntoElementEnd(editorEl, moved[moved.length - 1]);
        syncEditorToModelAndUi(editorEl, true);
        return;
      }
      const safeHref = sanitizeUrl(rawUrl || 'https://');
      const label = String(customData.text || '').trim() || safeHref;
      if (mdEditingAnchorEl && editorEl.contains(mdEditingAnchorEl)) {
        mdEditingAnchorEl.setAttribute('href', safeHref);
        mdEditingAnchorEl.setAttribute('target', '_blank');
        mdEditingAnchorEl.setAttribute('rel', 'noopener noreferrer');
        mdEditingAnchorEl.textContent = label;
        moveCaretAfterNode(editorEl, mdEditingAnchorEl);
      } else {
        const a = document.createElement('a');
        a.setAttribute('href', safeHref);
        a.setAttribute('target', '_blank');
        a.setAttribute('rel', 'noopener noreferrer');
        a.textContent = label;
        range.deleteContents();
        range.insertNode(a);
        moveCaretAfterNode(editorEl, a);
      }
      syncEditorToModelAndUi(editorEl, true);
      return;
    }

    if (format === 'image' && customData) {
      const rawUrl = String(customData.url || '').trim() || 'https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?auto=format&fit=crop&w=800&q=80';
      const safeSrc = sanitizeUrl(normalizeMediaUrl(rawUrl));
      const altTxt = String(customData.text || '').trim() || '圖片';
      const img = document.createElement('img');
      img.setAttribute('src', safeSrc);
      img.setAttribute('alt', altTxt);
      range.deleteContents();
      range.insertNode(img);
      moveCaretAfterNode(editorEl, img);
      syncEditorToModelAndUi(editorEl, true);
    }
  }

  function convertMatchedInlineSyntax(textNode, caretOffset, editorEl) {
    if (!textNode || textNode.nodeType !== 3) return false;
    if (getAncestorTag(textNode, editorEl, ['CODE', 'PRE'])) return false;
    const raw = textNode.nodeValue || '';
    const before = raw.slice(0, caretOffset);
    const after = raw.slice(caretOffset);

    const rules = [
      {
        re: /\*\*\*([^\s*\u200B][^*\n]*?[^\s*\u200B]|[^\s*\u200B])\*\*\*$/,
        build: (m) => {
          const s = document.createElement('strong');
          const e = document.createElement('em');
          e.textContent = m[1];
          s.appendChild(e);
          return { prefixKeep: '', node: s };
        },
      },
      {
        re: /\*\*([^\s*\u200B][^*\n]*?[^\s*\u200B]|[^\s*\u200B])\*\*$/,
        build: (m) => {
          const s = document.createElement('strong');
          s.textContent = m[1];
          return { prefixKeep: '', node: s };
        },
      },
      {
        re: /__([^\s_\u200B][^_\n]*?[^\s_\u200B]|[^\s_\u200B])__$/,
        build: (m) => {
          const s = document.createElement('strong');
          s.textContent = m[1];
          return { prefixKeep: '', node: s };
        },
      },
      {
        re: /(^|[^*])\*([^\s*\u200B][^*\n]*?[^\s*\u200B]|[^\s*\u200B])\*$/,
        build: (m) => {
          const e = document.createElement('em');
          e.textContent = m[2];
          return { prefixKeep: m[1], node: e };
        },
      },
      {
        re: /~~([^\s~\u200B][^~\n]*?[^\s~\u200B]|[^\s~\u200B])~~$/,
        build: (m) => {
          const d = document.createElement('del');
          d.textContent = m[1];
          return { prefixKeep: '', node: d };
        },
      },
      {
        re: /(^|[^`])`([^`\n\u200B]+)`$/,
        build: (m) => {
          const c = document.createElement('code');
          c.textContent = m[2];
          return { prefixKeep: m[1], node: c };
        },
      },
      {
        re: /!\[([^\]]*)\]\((https?:\/\/[^\s)]+|\/[^\s)]+)\)$/,
        build: (m) => {
          const img = document.createElement('img');
          img.setAttribute('src', sanitizeUrl(normalizeMediaUrl(m[2])));
          img.setAttribute('alt', m[1] || '圖片');
          return { prefixKeep: '', node: img };
        },
      },
      {
        re: /(^|[^!])\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/[^\s)]+)\)$/,
        build: (m) => {
          const a = document.createElement('a');
          a.setAttribute('href', sanitizeUrl(m[3]));
          a.setAttribute('target', '_blank');
          a.setAttribute('rel', 'noopener noreferrer');
          a.textContent = m[2];
          return { prefixKeep: m[1], node: a };
        },
      },
    ];

    for (let i = 0; i < rules.length; i++) {
      const m = before.match(rules[i].re);
      if (!m) continue;
      const result = rules[i].build(m);
      const matchStart = before.length - m[0].length;
      const beforeLead = before.slice(0, matchStart) + (result.prefixKeep || '');
      const parent = textNode.parentNode;
      if (!parent) return false;

      const leadNode = document.createTextNode(beforeLead);
      const trailAnchor = document.createTextNode('\u200B' + after);
      if (beforeLead) {
        parent.insertBefore(leadNode, textNode);
      }
      parent.insertBefore(result.node, textNode);
      parent.insertBefore(trailAnchor, textNode);
      parent.removeChild(textNode);
      setEditorSelectionRange(editorEl, trailAnchor, 1);
      return true;
    }
    return false;
  }

  function handleEditorLiveMarkdownInput(editorEl, event) {
    if (!editorEl || !editorEl.classList || !editorEl.classList.contains('markdown-wysiwyg-editor')) return false;
    if (isComposingEditor || (event && (event.isComposing || event.keyCode === 229))) return false;

    const range = getEditorSelectionRange(editorEl);
    if (!range || !range.collapsed) return false;

    const startNode = range.startContainer;
    const caretOffset = typeof range.startOffset === 'number' ? range.startOffset : 0;

    // 1. 檢查游標所在段落開頭是否匹配 Markdown 區塊語法前綴
    const blk = getCurrentBlockElement(startNode, editorEl);
    if (blk && String(blk.tagName || '').toUpperCase() === 'P' && !getAncestorTag(blk, editorEl, ['PRE'])) {
      const firstTxtNode = blk.firstChild && blk.firstChild.nodeType === 3 ? blk.firstChild : (startNode.nodeType === 3 && startNode.parentNode === blk && blk.firstChild === startNode ? startNode : null);
      const blkTextClean = String(blk.textContent || '').replace(/\u200B/g, '');
      const normalizedSpaces = blkTextClean.replace(/\u00A0/g, ' ');

      const stripBlockPrefixChars = (targetBlk, charCount) => {
        let rem = charCount;
        while (rem > 0 && targetBlk.firstChild) {
          const ch = targetBlk.firstChild;
          if (ch.nodeType === 3) {
            const v = ch.nodeValue || '';
            let visibleCount = 0;
            let sliceIdx = 0;
            while (sliceIdx < v.length && visibleCount < rem) {
              if (v[sliceIdx] !== '\u200B') visibleCount += 1;
              sliceIdx += 1;
            }
            if (sliceIdx >= v.length) {
              targetBlk.removeChild(ch);
              rem -= visibleCount;
            } else {
              ch.nodeValue = v.slice(sliceIdx);
              rem = 0;
            }
          } else {
            break;
          }
        }
      };

      // --- 或 *** 分隔線
      if (/^(?:---+|\*\*\*+)\s*$/.test(normalizedSpaces.trim()) && normalizedSpaces.trim().length >= 3) {
        const hr = document.createElement('hr');
        const nextP = document.createElement('p');
        nextP.appendChild(document.createElement('br'));
        blk.parentNode.insertBefore(hr, blk);
        blk.parentNode.replaceChild(nextP, blk);
        setEditorSelectionRange(editorEl, nextP, 0);
        return true;
      }

      // ``` + 空白：程式碼區塊
      if (/^```[a-zA-Z0-9_-]*\s$/.test(normalizedSpaces)) {
        const pre = document.createElement('pre');
        const codeEl = document.createElement('code');
        const anchor = document.createTextNode('\u200B');
        codeEl.appendChild(anchor);
        pre.appendChild(codeEl);
        blk.parentNode.replaceChild(pre, blk);
        setEditorSelectionRange(editorEl, anchor, 1);
        return true;
      }

      // # .. #### 標題
      const hMatch = normalizedSpaces.match(/^(#{1,4}) /);
      if (hMatch) {
        const level = hMatch[1].length;
        stripBlockPrefixChars(blk, hMatch[0].length);
        const hEl = document.createElement(`h${level}`);
        while (blk.firstChild) hEl.appendChild(blk.firstChild);
        if (!hEl.childNodes.length) hEl.appendChild(document.createTextNode('\u200B'));
        blk.parentNode.replaceChild(hEl, blk);
        moveCaretIntoElementEnd(editorEl, hEl);
        return true;
      }

      // > [!NOTE] 提示框
      const calloutMatch = normalizedSpaces.match(/^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\] /i);
      if (calloutMatch) {
        stripBlockPrefixChars(blk, calloutMatch[0].length);
        const bq = document.createElement('blockquote');
        bq.className = 'md-callout';
        bq.setAttribute('data-callout', calloutMatch[1].toUpperCase());
        const innerP = document.createElement('p');
        while (blk.firstChild) innerP.appendChild(blk.firstChild);
        if (!innerP.childNodes.length) innerP.appendChild(document.createTextNode('\u200B'));
        bq.appendChild(innerP);
        blk.parentNode.replaceChild(bq, blk);
        moveCaretIntoElementEnd(editorEl, innerP);
        return true;
      }

      // > 引用
      if (/^> /.test(normalizedSpaces) && !normalizedSpaces.startsWith('> [!')) {
        stripBlockPrefixChars(blk, 2);
        const bq = document.createElement('blockquote');
        const innerP = document.createElement('p');
        while (blk.firstChild) innerP.appendChild(blk.firstChild);
        if (!innerP.childNodes.length) innerP.appendChild(document.createTextNode('\u200B'));
        bq.appendChild(innerP);
        blk.parentNode.replaceChild(bq, blk);
        moveCaretIntoElementEnd(editorEl, innerP);
        return true;
      }

      // - [ ] / - [x] / [ ] 待辦核取清單
      const taskMatch = normalizedSpaces.match(/^(?:[-*+] )?\[([ xX])\] /);
      if (taskMatch) {
        stripBlockPrefixChars(blk, taskMatch[0].length);
        const ul = document.createElement('ul');
        ul.className = 'md-task-list';
        const li = document.createElement('li');
        li.className = 'md-task-item';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        if (taskMatch[1].toLowerCase() === 'x') cb.checked = true;
        const span = document.createElement('span');
        while (blk.firstChild) span.appendChild(blk.firstChild);
        if (!span.childNodes.length) span.appendChild(document.createTextNode('\u200B'));
        li.appendChild(cb);
        li.appendChild(span);
        ul.appendChild(li);
        blk.parentNode.replaceChild(ul, blk);
        moveCaretIntoElementEnd(editorEl, span);
        return true;
      }

      // - / * / + 無序清單
      const ulMatch = normalizedSpaces.match(/^[-*+] /);
      if (ulMatch && !/^[-*+] \[[ xX]?/.test(normalizedSpaces)) {
        stripBlockPrefixChars(blk, ulMatch[0].length);
        const ul = document.createElement('ul');
        const li = document.createElement('li');
        while (blk.firstChild) li.appendChild(blk.firstChild);
        if (!li.childNodes.length) li.appendChild(document.createTextNode('\u200B'));
        ul.appendChild(li);
        blk.parentNode.replaceChild(ul, blk);
        moveCaretIntoElementEnd(editorEl, li);
        return true;
      }

      // 1. 有序清單
      const olMatch = normalizedSpaces.match(/^(\d+)\. /);
      if (olMatch) {
        stripBlockPrefixChars(blk, olMatch[0].length);
        const ol = document.createElement('ol');
        if (parseInt(olMatch[1], 10) !== 1) ol.setAttribute('start', olMatch[1]);
        const li = document.createElement('li');
        while (blk.firstChild) li.appendChild(blk.firstChild);
        if (!li.childNodes.length) li.appendChild(document.createTextNode('\u200B'));
        ol.appendChild(li);
        blk.parentNode.replaceChild(ol, blk);
        moveCaretIntoElementEnd(editorEl, li);
        return true;
      }

      void firstTxtNode;
    }

    // 2. 在 <li> 內輸入 [ ] 或 [x] 轉成待辦清單
    if (blk && String(blk.tagName || '').toUpperCase() === 'LI' && blk.parentNode && String(blk.parentNode.tagName || '').toUpperCase() === 'UL' && !blk.parentNode.classList?.contains('md-task-list')) {
      const liText = String(blk.textContent || '').replace(/\u200B/g, '').replace(/\u00A0/g, ' ');
      const taskInLi = liText.match(/^\[([ xX])\] /);
      if (taskInLi) {
        blk.parentNode.classList.add('md-task-list');
        blk.classList.add('md-task-item');
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        if (taskInLi[1].toLowerCase() === 'x') cb.checked = true;
        const span = document.createElement('span');
        const rest = liText.slice(taskInLi[0].length);
        span.textContent = rest || '\u200B';
        blk.innerHTML = '';
        blk.appendChild(cb);
        blk.appendChild(span);
        moveCaretIntoElementEnd(editorEl, span);
        return true;
      }
    }

    // 3. 行內結束語法轉換 (**粗體**, *斜體*, ~~刪除線~~, `code`, [文字](網址), ![說明](網址))
    if (startNode && startNode.nodeType === 3) {
      return convertMatchedInlineSyntax(startNode, caretOffset, editorEl);
    }
    return false;
  }

  function handleWysiwygKeyDown(editorEl, e) {
    if (!editorEl || !editorEl.classList || !editorEl.classList.contains('markdown-wysiwyg-editor')) return false;
    if (e.isComposing || e.keyCode === 229 || isComposingEditor) return false;

    const range = getEditorSelectionRange(editorEl);
    if (!range) return false;

    if ((e.ctrlKey || e.metaKey) && !e.altKey) {
      const k = String(e.key || '').toLowerCase();
      let fmt = null;
      if (k === 'b') fmt = 'bold';
      else if (k === 'i') fmt = 'italic';
      else if (k === 'k') fmt = 'link';
      if (fmt) {
        e.preventDefault();
        e.stopPropagation();
        applyMarkdownFormatting(editorEl, fmt);
        return true;
      }
    }

    // Tab 於表格內切換儲存格（末格按 Tab 自動新增一列）
    if (e.key === 'Tab') {
      const cell = getAncestorTag(range.startContainer, editorEl, ['TD', 'TH']);
      if (cell) {
        e.preventDefault();
        const table = getAncestorTag(cell, editorEl, ['TABLE']);
        const cells = table ? Array.from(table.querySelectorAll('th, td')) : [];
        const idx = cells.indexOf(cell);
        if (idx !== -1) {
          if (e.shiftKey && idx > 0) {
            moveCaretIntoElementEnd(editorEl, cells[idx - 1]);
          } else if (!e.shiftKey && idx < cells.length - 1) {
            moveCaretIntoElementEnd(editorEl, cells[idx + 1]);
          } else if (!e.shiftKey && idx === cells.length - 1 && table) {
            const tbody = table.querySelector('tbody') || table;
            const colCount = cell.parentNode ? cell.parentNode.children.length : 2;
            const newRow = document.createElement('tr');
            for (let c = 0; c < colCount; c++) {
              const td = document.createElement('td');
              td.appendChild(document.createTextNode('\u200B'));
              newRow.appendChild(td);
            }
            tbody.appendChild(newRow);
            const firstNewTd = newRow.querySelector('td');
            if (firstNewTd) moveCaretIntoElementEnd(editorEl, firstNewTd);
            syncEditorToModelAndUi(editorEl, true);
          }
        }
        return true;
      }
    }

    // Enter 處理：空白清單／引用項目跳出、待辦清單續行、程式碼塊檢查 ```
    if (e.key === 'Enter' && !e.shiftKey) {
      const blk = getCurrentBlockElement(range.startContainer, editorEl);
      if (blk) {
        const blkTag = String(blk.tagName || '').toUpperCase();
        const cleanTxt = String(blk.textContent || '').replace(/\u200B/g, '').trim();

        // 若輸入 ``` 按 Enter，轉為 <pre><code>
        if (blkTag === 'P' && /^```[a-zA-Z0-9_-]*$/.test(cleanTxt)) {
          e.preventDefault();
          const pre = document.createElement('pre');
          const codeEl = document.createElement('code');
          const anchor = document.createTextNode('\u200B');
          codeEl.appendChild(anchor);
          pre.appendChild(codeEl);
          blk.parentNode.replaceChild(pre, blk);
          setEditorSelectionRange(editorEl, anchor, 1);
          syncEditorToModelAndUi(editorEl, true);
          return true;
        }

        // 清單項目按 Enter：空白項目跳出清單；待辦項目自動建立下一行未勾選待辦
        const li = getAncestorTag(range.startContainer, editorEl, ['LI']);
        if (li && li.parentNode && /^(UL|OL)$/.test(String(li.parentNode.tagName || '').toUpperCase())) {
          const listEl = li.parentNode;
          const liTxt = String(li.textContent || '').replace(/\u200B/g, '').trim();
          if (!liTxt) {
            e.preventDefault();
            const p = document.createElement('p');
            p.appendChild(document.createElement('br'));
            if (listEl.children.length <= 1) {
              listEl.parentNode.replaceChild(p, listEl);
            } else {
              listEl.removeChild(li);
              listEl.parentNode.insertBefore(p, listEl.nextSibling);
            }
            setEditorSelectionRange(editorEl, p, 0);
            syncEditorToModelAndUi(editorEl, true);
            return true;
          }
          if (li.classList && li.classList.contains('md-task-item')) {
            e.preventDefault();
            const newLi = document.createElement('li');
            newLi.className = 'md-task-item';
            const cb = document.createElement('input');
            cb.type = 'checkbox';
            const span = document.createElement('span');
            const anchor = document.createTextNode('\u200B');
            span.appendChild(anchor);
            newLi.appendChild(cb);
            newLi.appendChild(span);
            if (li.nextSibling) listEl.insertBefore(newLi, li.nextSibling);
            else listEl.appendChild(newLi);
            setEditorSelectionRange(editorEl, anchor, 1);
            syncEditorToModelAndUi(editorEl, true);
            return true;
          }
        }

        // 引用區塊末尾空行按 Enter 跳出引用
        const bq = getAncestorTag(range.startContainer, editorEl, ['BLOCKQUOTE']);
        if (bq && !cleanTxt) {
          e.preventDefault();
          const p = document.createElement('p');
          p.appendChild(document.createElement('br'));
          if (blk.parentNode === bq && bq.children.length > 1) {
            bq.removeChild(blk);
            bq.parentNode.insertBefore(p, bq.nextSibling);
          } else {
            bq.parentNode.insertBefore(p, bq.nextSibling);
          }
          setEditorSelectionRange(editorEl, p, 0);
          syncEditorToModelAndUi(editorEl, true);
          return true;
        }
      }
    }

    // Backspace 於空標題／空引用退回一般段落
    if (e.key === 'Backspace' && range.collapsed && range.startOffset === 0) {
      const h = getAncestorTag(range.startContainer, editorEl, ['H1', 'H2', 'H3', 'H4', 'H5', 'H6']);
      if (h && (!h.firstChild || h.firstChild === range.startContainer || (range.startContainer.parentNode === h && range.startContainer === h.firstChild))) {
        const cleanH = String(h.textContent || '').replace(/\u200B/g, '');
        if (!cleanH) {
          e.preventDefault();
          const p = document.createElement('p');
          p.appendChild(document.createElement('br'));
          h.parentNode.replaceChild(p, h);
          setEditorSelectionRange(editorEl, p, 0);
          syncEditorToModelAndUi(editorEl, true);
          return true;
        }
      }
    }

    return false;
  }

  // ==================== 2.6 全域獨立懸浮 Markdown 工具列控制 ====================
  let isUserTouchingViewport = false;
  let touchEndResetTimer = null;
  let lastMobileToolbarGeoKey = '';
  let mdToolbarRafId = null;

  function getFloatingMdToolbarEl() {
    return document.getElementById('floating-markdown-toolbar');
  }

  function closeMdColorPopover() {
    const popover = document.getElementById('md-color-popover');
    const triggerBtn = document.getElementById('md-color-trigger-btn');
    if (popover) popover.hidden = true;
    if (triggerBtn) triggerBtn.setAttribute('aria-expanded', 'false');
  }

  let mdToolbarScrollSyncFn = null;

  function clampToolbarPopoverPosition(popoverEl, anchorEl) {
    const toolbar = getFloatingMdToolbarEl();
    if (!popoverEl || !toolbar) return;
    const vw = Math.min(
      window.innerWidth || 0,
      (document.documentElement && document.documentElement.clientWidth) || window.innerWidth || 1024
    ) || 1024;
    const vh = window.innerHeight || 768;
    const tbRect = toolbar.getBoundingClientRect ? toolbar.getBoundingClientRect() : { left: 12, top: 0, bottom: 44 };
    const popW = Math.min(popoverEl.offsetWidth || 260, vw - 24);
    const isMobile = isMobileViewport() || toolbar.classList.contains('is-mobile-docked');

    let desiredLeft = 0;
    if (anchorEl && typeof anchorEl.getBoundingClientRect === 'function') {
      const aRect = anchorEl.getBoundingClientRect();
      desiredLeft = aRect.left - tbRect.left;
    } else if (isMobile) {
      desiredLeft = 0;
    }
    const minLocalLeft = 12 - tbRect.left;
    const maxLocalLeft = vw - 12 - popW - tbRect.left;
    const clampedLocalLeft = Math.max(minLocalLeft, Math.min(desiredLeft, maxLocalLeft));
    popoverEl.style.left = `${Math.round(clampedLocalLeft)}px`;

    if (isMobile) {
      popoverEl.style.top = 'auto';
      popoverEl.style.bottom = 'calc(100% + 8px)';
    } else {
      const spaceBelow = vh - (tbRect.bottom || 44) - 16;
      const popH = popoverEl.offsetHeight || 220;
      if (spaceBelow < popH && (tbRect.top || 0) > popH + 24) {
        popoverEl.style.top = 'auto';
        popoverEl.style.bottom = 'calc(100% + 8px)';
      } else {
        popoverEl.style.top = 'calc(100% + 8px)';
        popoverEl.style.bottom = 'auto';
      }
    }
  }

  function clampMdToolbarPos(left, top) {
    const toolbar = getFloatingMdToolbarEl();
    if (!toolbar) return { left: 12, top: 68 };
    const vw = Math.min(
      window.innerWidth || 0,
      (document.documentElement && document.documentElement.clientWidth) || window.innerWidth || 1024
    ) || 1024;
    const w = Math.min(toolbar.offsetWidth || 440, Math.max(240, vw - 24));
    const h = toolbar.offsetHeight || 42;
    const maxLeft = Math.max(12, vw - w - 12);
    const maxTop = Math.max(68, (window.innerHeight || 768) - h - 16);
    return {
      left: Math.max(12, Math.min(left, maxLeft)),
      top: Math.max(68, Math.min(top, maxTop)),
    };
  }

  function ensureCaretVisibleAboveMobileToolbar(textarea, barHeight) {
    // 使用者手指觸控滑動期間嚴禁自動捲動，徹底杜絕上下拉扯抖動
    if (!textarea || !isMobileViewport() || isUserTouchingViewport) return;
    const vv = window.visualViewport;
    const viewportTop = vv ? (vv.offsetTop || 0) : 0;
    const viewportHeight = vv ? vv.height : window.innerHeight;
    const safeBottom = viewportTop + viewportHeight - barHeight - 18;

    const taRect = textarea.getBoundingClientRect();
    let caretScreenY = taRect.bottom;
    if (textarea.classList && textarea.classList.contains('markdown-wysiwyg-editor')) {
      const range = getEditorSelectionRange(textarea);
      if (range && typeof range.getBoundingClientRect === 'function') {
        const rRect = range.getBoundingClientRect();
        if (rRect && (rRect.bottom > 0 || rRect.top > 0)) {
          caretScreenY = rRect.bottom || rRect.top;
        }
      }
    } else {
      const val = textarea.value || '';
      const caretPos = typeof textarea.selectionEnd === 'number' ? textarea.selectionEnd : val.length;
      const linesBefore = val.slice(0, caretPos).split('\n').length;
      const approxLineHeight = 24;
      caretScreenY = taRect.top + 12 + (linesBefore * approxLineHeight) - (textarea.scrollTop || 0);
    }

    // 僅在游標被底部工具列／鍵盤遮擋時向下補齊，捲上去看上方內容時絕不強拉回去
    if (caretScreenY > safeBottom) {
      const delta = Math.round(caretScreenY - safeBottom);
      if (delta > 2 && typeof window.scrollBy === 'function') {
        window.scrollBy(0, delta);
      }
    }
  }

  function positionFloatingMdToolbar(options = {}) {
    const toolbar = getFloatingMdToolbarEl();
    if (!toolbar || toolbar.hidden || !activeMarkdownTextarea) return;
    const shouldRevealCaret = Boolean(options && options.revealCaret);

    if (isMobileViewport()) {
      toolbar.classList.add('is-mobile-docked');
      if (document.body) document.body.classList.add('is-md-editing-mobile');
      const vv = window.visualViewport;
      const layoutVw = (document.documentElement && document.documentElement.clientWidth) || window.innerWidth || 390;
      const barH = toolbar.offsetHeight || 44;
      const sideMargin = 12;
      const bottomGap = 8;
      const keyboardOpen = Boolean(vv && ((window.innerHeight || 0) - vv.height > 110));
      toolbar.classList.toggle('is-keyboard-open', keyboardOpen);
      if (document.documentElement && document.documentElement.style && typeof document.documentElement.style.setProperty === 'function') {
        document.documentElement.style.setProperty('--md-mobile-bar-offset', `${Math.round(barH + bottomGap + 12)}px`);
      }

      if (vv) {
        const availW = Math.min(Math.round(vv.width || layoutVw), layoutVw);
        const clampedWidth = Math.max(220, availW - sideMargin * 2);
        const clampedLeft = Math.max(
          sideMargin,
          Math.min(Math.round((vv.offsetLeft || 0) + sideMargin), Math.max(sideMargin, layoutVw - clampedWidth - sideMargin))
        );
        const top = Math.max(8, Math.round((vv.offsetTop || 0) + vv.height - barH - bottomGap));
        const geoKey = `${top}:${clampedLeft}:${clampedWidth}:${keyboardOpen ? 1 : 0}`;
        if (geoKey !== lastMobileToolbarGeoKey) {
          lastMobileToolbarGeoKey = geoKey;
          toolbar.style.top = `${top}px`;
          toolbar.style.left = `${clampedLeft}px`;
          toolbar.style.width = `${clampedWidth}px`;
          toolbar.style.bottom = 'auto';
        }
      } else {
        const fallbackWidth = Math.max(220, layoutVw - sideMargin * 2);
        const geoKey = `bottom:${sideMargin}:${fallbackWidth}`;
        if (geoKey !== lastMobileToolbarGeoKey) {
          lastMobileToolbarGeoKey = geoKey;
          toolbar.style.top = 'auto';
          toolbar.style.bottom = 'calc(8px + env(safe-area-inset-bottom, 0px))';
          toolbar.style.left = `${sideMargin}px`;
          toolbar.style.width = `${fallbackWidth}px`;
        }
      }
      if (typeof mdToolbarScrollSyncFn === 'function') {
        mdToolbarScrollSyncFn();
      }
      if (shouldRevealCaret) {
        ensureCaretVisibleAboveMobileToolbar(activeMarkdownTextarea, barH);
      }
      return;
    }

    lastMobileToolbarGeoKey = '';
    toolbar.classList.remove('is-mobile-docked', 'is-keyboard-open');
    if (document.body) document.body.classList.remove('is-md-editing-mobile');
    toolbar.style.bottom = 'auto';
    toolbar.style.width = '';

    if (mdToolbarCustomPos) {
      const clamped = clampMdToolbarPos(mdToolbarCustomPos.left, mdToolbarCustomPos.top);
      mdToolbarCustomPos = clamped;
      toolbar.style.left = `${Math.round(clamped.left)}px`;
      toolbar.style.top = `${Math.round(clamped.top)}px`;
      return;
    }

    // 預設出現在輸入位置上方，不遮蔽文字輸入區
    const taRect = activeMarkdownTextarea.getBoundingClientRect();
    const barW = toolbar.offsetWidth || 440;
    const barH = toolbar.offsetHeight || 42;
    const preferredTop = taRect.top - barH - 10;
    const fallbackBelowTop = Math.min(window.innerHeight - barH - 16, taRect.bottom + 10);
    const chosenTop = preferredTop >= 64 ? preferredTop : (taRect.top < 120 && fallbackBelowTop > taRect.bottom ? fallbackBelowTop : preferredTop);
    const clamped = clampMdToolbarPos(taRect.left, chosenTop);
    toolbar.style.left = `${Math.round(clamped.left)}px`;
    toolbar.style.top = `${Math.round(clamped.top)}px`;
  }

  function schedulePositionFloatingMdToolbar(revealCaret = false) {
    if (mdToolbarRafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(mdToolbarRafId);
      mdToolbarRafId = null;
    }
    if (typeof requestAnimationFrame === 'function') {
      mdToolbarRafId = requestAnimationFrame(() => {
        mdToolbarRafId = null;
        positionFloatingMdToolbar({ revealCaret: Boolean(revealCaret) });
      });
    } else {
      positionFloatingMdToolbar({ revealCaret: Boolean(revealCaret) });
    }
  }

  function showFloatingMdToolbar(textarea) {
    if (!isOwner || !isEditing || !textarea) return;
    const toolbar = getFloatingMdToolbarEl();
    if (!toolbar) return;

    const switchedTextarea = activeMarkdownTextarea !== textarea;
    activeMarkdownTextarea = textarea;
    if (textarea.classList && textarea.classList.contains('markdown-wysiwyg-editor')) {
      saveEditorSelection(textarea);
      updateToolbarActiveStates(textarea);
    } else {
      savedMarkdownSelection = {
        start: typeof textarea.selectionStart === 'number' ? textarea.selectionStart : 0,
        end: typeof textarea.selectionEnd === 'number' ? textarea.selectionEnd : 0,
      };
    }

    if (switchedTextarea && toolbar.hidden) {
      // 重新開啟時若未自訂拖曳則預設貼於輸入框上方
      mdToolbarCustomPos = null;
    }

    lastMobileToolbarGeoKey = '';
    toolbar.hidden = false;
    positionFloatingMdToolbar({ revealCaret: false });
  }

  function hideFloatingMdToolbar() {
    if (mdToolbarRafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(mdToolbarRafId);
      mdToolbarRafId = null;
    }
    lastMobileToolbarGeoKey = '';
    const toolbar = getFloatingMdToolbarEl();
    if (toolbar) {
      toolbar.hidden = true;
      toolbar.classList.remove('is-mobile-docked', 'is-keyboard-open');
    }
    if (document.body) {
      document.body.classList.remove('is-md-editing-mobile');
    }
    closeMdColorPopover();
    closeMdLinkPopover();
    activeMarkdownTextarea = null;
    savedEditorRange = null;
  }

  function setupFloatingMdToolbar() {
    const toolbar = getFloatingMdToolbarEl();
    if (!toolbar) return;

    const dragHandle = document.getElementById('md-toolbar-drag-handle');
    const colorTrigger = document.getElementById('md-color-trigger-btn');
    const colorPopover = document.getElementById('md-color-popover');
    const customColorInput = document.getElementById('md-custom-color-input');
    const applyCustomBtn = document.getElementById('md-color-apply-custom');
    const clearColorBtn = document.getElementById('md-color-clear-btn');
    const linkPopover = document.getElementById('md-link-popover');
    const linkTextInput = document.getElementById('md-link-text-input');
    const linkUrlInput = document.getElementById('md-link-url-input');
    const linkApplyBtn = document.getElementById('md-link-apply-btn');
    const linkRemoveBtn = document.getElementById('md-link-remove-btn');
    const linkCancelBtn = document.getElementById('md-link-cancel-btn');
    const liveStatus = document.getElementById('md-toolbar-live-status');

    // 防止工具列操作搶走編輯器選取範圍（允許顏色與連結彈窗原生輸入聚焦）
    toolbar.addEventListener('mousedown', (e) => {
      if (e.target.closest('.md-custom-color-input')) {
        isInteractingWithColorPicker = true;
        return;
      }
      if (e.target.closest('#md-link-popover')) {
        isInteractingWithLinkPopover = true;
        return;
      }
      e.preventDefault();
    });

    toolbar.addEventListener('click', (e) => {
      const formatBtn = e.target.closest('.md-tool-btn[data-format]');
      if (formatBtn) {
        e.preventDefault();
        e.stopPropagation();
        closeMdColorPopover();
        const fmt = formatBtn.getAttribute('data-format');
        if (fmt !== 'link' && fmt !== 'image') closeMdLinkPopover();
        if (activeMarkdownTextarea && fmt) {
          applyMarkdownFormatting(activeMarkdownTextarea, fmt);
          positionFloatingMdToolbar({ revealCaret: true });
        }
        return;
      }

      const swatchBtn = e.target.closest('.md-color-swatch');
      if (swatchBtn) {
        e.preventDefault();
        e.stopPropagation();
        const color = swatchBtn.getAttribute('data-color');
        if (customColorInput && color) customColorInput.value = color;
        if (activeMarkdownTextarea && color) {
          applyMarkdownColor(activeMarkdownTextarea, color);
        }
        closeMdColorPopover();
        return;
      }
    });

    if (colorTrigger && colorPopover) {
      colorTrigger.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        closeMdLinkPopover();
        const willOpen = colorPopover.hidden;
        colorPopover.hidden = !willOpen;
        colorTrigger.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
        if (willOpen) clampToolbarPopoverPosition(colorPopover, colorTrigger);
      });
    }

    if (linkPopover && linkApplyBtn && linkUrlInput) {
      const submitLinkPopover = () => {
        if (!activeMarkdownTextarea) { closeMdLinkPopover(); return; }
        const textVal = linkTextInput ? linkTextInput.value : '';
        const urlVal = linkUrlInput.value;
        const mode = mdLinkPopoverMode;
        const targetEd = activeMarkdownTextarea;
        closeMdLinkPopover();
        applyMarkdownFormatting(targetEd, mode, { text: textVal, url: urlVal });
      };

      linkApplyBtn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        submitLinkPopover();
      });

      if (linkRemoveBtn) {
        linkRemoveBtn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          if (activeMarkdownTextarea) {
            const targetEd = activeMarkdownTextarea;
            applyMarkdownFormatting(targetEd, 'link', { remove: true });
          }
          closeMdLinkPopover();
        });
      }

      if (linkCancelBtn) {
        linkCancelBtn.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          closeMdLinkPopover();
          if (activeMarkdownTextarea) activeMarkdownTextarea.focus();
        });
      }

      [linkTextInput, linkUrlInput].forEach((inp) => {
        if (!inp) return;
        inp.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            if (e.isComposing || e.keyCode === 229) return;
            e.preventDefault();
            submitLinkPopover();
          } else if (e.key === 'Escape') {
            e.preventDefault();
            closeMdLinkPopover();
            if (activeMarkdownTextarea) activeMarkdownTextarea.focus();
          }
        });
      });
    }

    if (customColorInput) {
      customColorInput.addEventListener('focus', () => {
        isInteractingWithColorPicker = true;
      });
      customColorInput.addEventListener('blur', () => {
        setTimeout(() => { isInteractingWithColorPicker = false; }, 180);
      });
      customColorInput.addEventListener('change', () => {
        isInteractingWithColorPicker = false;
        if (activeMarkdownTextarea) {
          applyMarkdownColor(activeMarkdownTextarea, customColorInput.value);
          const wItem = activeMarkdownTextarea.closest('.grid-stack-item');
          const wId = wItem?.getAttribute('gs-id');
          if (wId) debouncedAutoAdjustWidgetHeight(wId);
        }
      });
    }

    if (applyCustomBtn && customColorInput) {
      applyCustomBtn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (activeMarkdownTextarea) {
          applyMarkdownColor(activeMarkdownTextarea, customColorInput.value);
          const wItem = activeMarkdownTextarea.closest('.grid-stack-item');
          const wId = wItem?.getAttribute('gs-id');
          if (wId) debouncedAutoAdjustWidgetHeight(wId);
        }
        closeMdColorPopover();
      });
    }

    if (clearColorBtn) {
      clearColorBtn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (activeMarkdownTextarea) {
          applyMarkdownColor(activeMarkdownTextarea, null);
          const wItem = activeMarkdownTextarea.closest('.grid-stack-item');
          const wId = wItem?.getAttribute('gs-id');
          if (wId) debouncedAutoAdjustWidgetHeight(wId);
        }
        closeMdColorPopover();
      });
    }

    // 電腦端自由拖曳移動工具列 (setPointerCapture + 邊界夾限 + 鍵盤方向鍵移動)
    if (dragHandle) {
      let dragOffsetX = 0;
      let dragOffsetY = 0;

      dragHandle.addEventListener('pointerdown', (e) => {
        if (isMobileViewport() || e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const rect = toolbar.getBoundingClientRect();
        dragOffsetX = e.clientX - rect.left;
        dragOffsetY = e.clientY - rect.top;
        isDraggingMdToolbar = true;
        dragHandle.classList.add('is-dragging');
        if (typeof dragHandle.setPointerCapture === 'function') {
          try { dragHandle.setPointerCapture(e.pointerId); } catch (err) {}
        }
      });

      dragHandle.addEventListener('pointermove', (e) => {
        if (!isDraggingMdToolbar) return;
        const clamped = clampMdToolbarPos(e.clientX - dragOffsetX, e.clientY - dragOffsetY);
        mdToolbarCustomPos = clamped;
        toolbar.style.left = `${Math.round(clamped.left)}px`;
        toolbar.style.top = `${Math.round(clamped.top)}px`;
      });

      const endToolbarDrag = () => {
        if (!isDraggingMdToolbar) return;
        isDraggingMdToolbar = false;
        dragHandle.classList.remove('is-dragging');
        if (liveStatus) {
          liveStatus.textContent = '工具列位置已更新';
          setTimeout(() => { liveStatus.textContent = ''; }, 1000);
        }
        if (activeMarkdownTextarea) activeMarkdownTextarea.focus();
      };

      dragHandle.addEventListener('pointerup', endToolbarDrag);
      dragHandle.addEventListener('pointercancel', endToolbarDrag);
      dragHandle.addEventListener('lostpointercapture', endToolbarDrag);

      dragHandle.addEventListener('dblclick', (e) => {
        if (isMobileViewport()) return;
        e.preventDefault();
        mdToolbarCustomPos = null;
        positionFloatingMdToolbar();
        if (liveStatus) {
          liveStatus.textContent = '已重設工具列至輸入框上方';
          setTimeout(() => { liveStatus.textContent = ''; }, 1000);
        }
      });

      dragHandle.addEventListener('keydown', (e) => {
        if (isMobileViewport()) return;
        const step = 16;
        let dx = 0;
        let dy = 0;
        if (e.key === 'ArrowLeft') dx = -step;
        else if (e.key === 'ArrowRight') dx = step;
        else if (e.key === 'ArrowUp') dy = -step;
        else if (e.key === 'ArrowDown') dy = step;
        else return;
        e.preventDefault();
        const rect = toolbar.getBoundingClientRect();
        const clamped = clampMdToolbarPos(rect.left + dx, rect.top + dy);
        mdToolbarCustomPos = clamped;
        toolbar.style.left = `${Math.round(clamped.left)}px`;
        toolbar.style.top = `${Math.round(clamped.top)}px`;
      });
    }

    // 鍵盤左右導覽工具列按鈕（支援 focusgroup 與舊瀏覽器 roving-tabindex 回退）
    const roleBar = document.getElementById('floating-md-toolbar-role');
    if (roleBar) {
      // 不支援原生 scroll-driven animation 時，透過類別提供左右邊緣淡出捲動提示回退
      const supportsScrollTimeline =
        typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('animation-timeline', 'scroll()');
      if (!supportsScrollTimeline) {
        mdToolbarScrollSyncFn = () => {
          const maxScroll = Math.max(0, (roleBar.scrollWidth || 0) - (roleBar.clientWidth || 0));
          const left = roleBar.scrollLeft || 0;
          roleBar.classList.toggle('more-start', maxScroll > 2 && left > 2);
          roleBar.classList.toggle('more-end', maxScroll > 2 && left < maxScroll - 2);
        };
        roleBar.addEventListener('scroll', mdToolbarScrollSyncFn, { passive: true });
      }
    }
    if (roleBar && !(typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype)) {
      const toolItems = Array.from(roleBar.querySelectorAll('.md-tool-btn'));
      toolItems.forEach((btn, idx) => { btn.tabIndex = idx === 0 ? 0 : -1; });
      roleBar.addEventListener('focusin', (e) => {
        const btn = e.target.closest('.md-tool-btn');
        if (btn && toolItems.includes(btn)) {
          toolItems.forEach((b) => { b.tabIndex = b === btn ? 0 : -1; });
        }
      });
      roleBar.addEventListener('keydown', (e) => {
        const toolBtn = e.target.closest('.md-tool-btn');
        if (!toolBtn) return;
        const items = Array.from(roleBar.querySelectorAll('.md-tool-btn'));
        const idx = items.indexOf(toolBtn);
        if (idx === -1) return;
        const rtl = typeof getComputedStyle === 'function' && getComputedStyle(roleBar).direction === 'rtl';
        let nextIdx = null;
        if (e.key === 'ArrowRight') nextIdx = (idx + (rtl ? -1 : 1) + items.length) % items.length;
        else if (e.key === 'ArrowLeft') nextIdx = (idx + (rtl ? 1 : -1) + items.length) % items.length;
        else if (e.key === 'Home') nextIdx = 0;
        else if (e.key === 'End') nextIdx = items.length - 1;
        if (nextIdx !== null) {
          e.preventDefault();
          items[nextIdx].focus();
        }
      });
    }

    // 追蹤手機觸控滑動狀態，滑動過程禁止主動 scrollBy 搶奪畫面
    window.addEventListener('touchstart', () => {
      isUserTouchingViewport = true;
      if (touchEndResetTimer) {
        clearTimeout(touchEndResetTimer);
        touchEndResetTimer = null;
      }
    }, { passive: true });
    ['touchend', 'touchcancel'].forEach((evName) => {
      window.addEventListener(evName, () => {
        if (touchEndResetTimer) clearTimeout(touchEndResetTimer);
        touchEndResetTimer = setTimeout(() => {
          isUserTouchingViewport = false;
          touchEndResetTimer = null;
        }, 120);
      }, { passive: true });
    });

    // 手機與電腦視窗／軟鍵盤尺寸變動時同步定位（scroll 事件絕不觸發游標強制捲動）
    if (window.visualViewport) {
      let prevVvHeight = window.visualViewport.height || window.innerHeight || 0;
      window.visualViewport.addEventListener('resize', () => {
        const curVvHeight = window.visualViewport ? window.visualViewport.height : window.innerHeight;
        const kbJustOpened = (prevVvHeight - curVvHeight) > 80;
        prevVvHeight = curVvHeight;
        schedulePositionFloatingMdToolbar(kbJustOpened);
      });
      window.visualViewport.addEventListener('scroll', () => {
        schedulePositionFloatingMdToolbar(false);
      });
    }
    window.addEventListener('scroll', () => {
      if (!toolbar.hidden && !isDraggingMdToolbar && (!mdToolbarCustomPos || isMobileViewport())) {
        schedulePositionFloatingMdToolbar(false);
      }
    }, { passive: true });
    window.addEventListener('resize', () => {
      schedulePositionFloatingMdToolbar(false);
    });

    document.addEventListener('mousedown', (e) => {
      if (toolbar.hidden) return;
      if (toolbar.contains(e.target)) return;
      if (e.target && typeof e.target.closest === 'function' && e.target.closest('[data-markdown-input="true"]')) {
        closeMdColorPopover();
        closeMdLinkPopover();
        return;
      }
      hideFloatingMdToolbar();
    });
  }

  // ==================== 2.7 社群平台圖示庫 (支援 Threads, Spotify, GitHub, YouTube, Discord 等) ====================
  function getPlatformSvg(platform) {
    const p = String(platform || '').toLowerCase();
    switch (p) {
      case 'threads':
        return `<svg viewBox="0 0 192 192" width="18" height="18" fill="currentColor"><path d="M141.537 88.9883C140.71 88.5919 139.87 88.2104 139.019 87.8451C137.537 60.5382 122.616 44.905 97.5619 44.745C97.4484 44.7443 97.3355 44.7443 97.222 44.7443C82.2364 44.7443 69.7731 51.1409 62.102 62.7807L75.881 72.2328C81.6116 63.5383 90.6052 61.6848 97.2286 61.6848C97.3051 61.6848 97.3819 61.6848 97.4576 61.6855C105.707 61.7381 111.932 64.1366 115.961 68.814C118.893 72.2193 120.854 76.925 121.825 82.8638C114.511 81.6207 106.601 81.2385 98.145 81.7233C74.3247 83.0954 59.0111 96.9879 60.0396 116.292C60.5615 126.084 65.4397 134.508 73.775 140.011C80.8224 144.663 89.899 146.938 99.3323 146.423C111.79 145.74 121.563 140.987 128.381 132.296C133.559 125.696 136.834 117.143 138.28 106.366C144.217 109.949 148.617 114.664 151.047 120.332C155.179 129.967 155.42 145.8 142.501 158.708C131.182 170.016 117.576 174.908 97.0135 175.059C74.2042 174.89 56.9538 167.575 45.7381 153.317C35.2355 139.966 29.8077 120.682 29.6052 96C29.8077 71.3178 35.2355 52.0336 45.7381 38.6827C56.9538 24.4249 74.2039 17.11 97.0132 16.9405C119.988 17.1113 137.539 24.4614 149.184 38.788C154.894 45.8136 159.199 54.6488 162.037 64.9503L178.184 60.6422C174.744 47.9622 169.331 37.0357 161.965 27.974C147.036 9.60668 125.202 0.195148 97.0695 0H96.9569C68.8816 0.19447 47.2921 9.6418 32.7883 28.0793C19.8819 44.4864 13.2244 67.3157 13.0007 95.9325L13 96L13.0007 96.0675C13.2244 124.684 19.8819 147.514 32.7883 163.921C47.2921 182.358 68.8816 191.806 96.9569 192H97.0695C122.03 191.827 139.624 185.292 154.118 170.811C173.081 151.866 172.51 128.119 166.26 113.541C161.776 103.087 153.227 94.5962 141.537 88.9883ZM98.4405 129.507C88.0005 130.095 77.1544 125.409 76.6196 115.372C76.2232 107.93 81.9158 99.626 99.0812 98.6368C101.047 98.5234 102.976 98.468 104.871 98.468C111.106 98.468 116.939 99.0737 122.242 100.233C120.264 124.935 108.662 128.946 98.4405 129.507Z"/></svg>`;
      case 'steam':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M11.979 0C5.678 0 .511 4.86.022 11.037l6.432 2.658c.545-.371 1.203-.59 1.912-.59.063 0 .125.004.188.006l2.861-4.142V8.91c0-2.495 2.028-4.524 4.524-4.524 2.494 0 4.524 2.031 4.524 4.527s-2.03 4.525-4.524 4.525h-.105l-4.076 2.911c0 .052.004.105.004.159 0 1.875-1.515 3.396-3.39 3.396-1.635 0-3.016-1.173-3.331-2.727L.632 15.938C2.52 20.59 7.042 24 11.979 24c6.627 0 12-5.373 12-12s-5.373-12-12-12zm4.524 8.91c-1.047 0-1.898.851-1.898 1.898 0 1.047.851 1.898 1.898 1.898 1.047 0 1.898-.851 1.898-1.898 0-1.047-.851-1.898-1.898-1.898z"/></svg>`;
      case 'spotify':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 2C6.477 2 2 6.477 2 12s4.477 10 10 10 10-4.477 10-10S17.523 2 12 2zm4.586 14.424c-.18.295-.563.387-.857.207-2.35-1.434-5.308-1.758-8.793-.963-.335.077-.67-.133-.746-.469-.077-.334.132-.67.467-.747 3.808-.871 7.076-.496 9.721 1.117.295.18.388.563.208.855zm1.226-2.724c-.227.367-.71.482-1.077.254-2.69-1.652-6.79-2.131-9.97-1.165-.413.125-.849-.107-.974-.52-.125-.413.108-.849.52-.974 3.632-1.102 8.147-.568 11.248 1.328.366.226.481.71.253 1.077zm.106-2.835C14.692 8.85 9.375 8.673 6.297 9.608c-.494.15-1.022-.129-1.171-.623-.15-.494.129-1.022.623-1.171 3.536-1.073 9.404-.863 13.115 1.34.444.263.59.84.327 1.284-.264.444-.841.59-1.284.327z"/></svg>`;
      case 'github':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path fill-rule="evenodd" clip-rule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z"/></svg>`;
      case 'youtube':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>`;
      case 'twitter':
      case 'x':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>`;
      case 'discord':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994.021-.041.001-.09-.041-.106a13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.929 1.793 8.18 1.793 12.061 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.894.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z"/></svg>`;
      case 'instagram':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="2" width="20" height="20" rx="5" ry="5"></rect><path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z"></path><line x1="17.5" y1="6.5" x2="17.51" y2="6.5"></line></svg>`;
      case 'twitch':
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M11.571 4.714h1.715v5.143H11.57zm4.715 0H18v5.143h-1.714zM6 0L1.714 4.286v15.428h5.143V24l4.286-4.286h3.428L22.286 12V0zm14.571 11.143l-3.428 3.428h-3.429l-3 3v-3H6.857V1.714h13.714z"/></svg>`;
      default:
        return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"></circle><line x1="2" y1="12" x2="22" y2="12"></line><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"></path></svg>`;
    }
  }

  // ==================== 2.8 液態玻璃分區與剪刀分離運算 (24px 官網同款間距) ====================

  function syncWidgetCoordinatesFromGrid() {
    if (isMobileViewport()) return;
    if (!gridInstance || !gridInstance.engine || !gridInstance.engine.nodes) return;
    gridInstance.engine.nodes.forEach((node) => {
      const target = widgets.find((w) => w.id === node.id);
      if (target) {
        target.x = node.x;
        target.y = node.y;
        target.w = node.w;
        target.h = node.h;
      }
    });
    snapshotDesktopGeometry();
    if (!isGridDragging && !isGridResizing) {
      syncMobileDomOrder();
    }
  }

  // 自動將 legacy divider 轉移至 themeConfig.section_splits
  function migrateLegacyDividers() {
    if (!Array.isArray(themeConfig.section_splits)) {
      themeConfig.section_splits = [];
    }
    const legacyDividers = widgets.filter((w) => w.type === 'divider');
    if (legacyDividers.length > 0) {
      legacyDividers.forEach((d) => {
        const cutY = (d.y !== undefined ? d.y : 0);
        if (cutY > 0 && !themeConfig.section_splits.includes(cutY)) {
          themeConfig.section_splits.push(cutY);
        }
      });
      widgets = widgets.filter((w) => w.type !== 'divider');
      themeConfig.section_splits.sort((a, b) => a - b);
    }
  }

  // 檢驗指定 Y 切點是否仍可保留（切點絕不可切過任何卡片內部，且上下兩側均需有卡片）
  function canKeepHorizontalSplit(cutY, widgetsList) {
    if (!Number.isFinite(cutY) || cutY <= 0) return false;
    const slicesThrough = widgetsList.some((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      return wy < cutY && (wy + wh) > cutY;
    });
    if (slicesThrough) return false;

    const hasAbove = widgetsList.some((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      return (wy + wh) <= cutY;
    });
    const hasBelow = widgetsList.some((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      return wy >= cutY;
    });

    return hasAbove && hasBelow;
  }

  // 檢驗指定 Y 切點是否「同一水平線上的區塊上下邊界皆對齊」，僅在對齊時觸發水平裁切提示
  // 回傳 { minCol, maxCol } 或 null
  function isAlignedHorizontalCut(cutY, widgetsList, activeSplits = []) {
    if (!canKeepHorizontalSplit(cutY, widgetsList)) return null;

    const sortedSplits = Array.isArray(activeSplits)
      ? activeSplits.map(Number).filter((s) => !isNaN(s) && s > 0).sort((a, b) => a - b)
      : [];

    let prevSplit = 0;
    let nextSplit = Infinity;
    for (let i = 0; i < sortedSplits.length; i++) {
      const s = sortedSplits[i];
      if (s < cutY) prevSplit = s;
      else if (s > cutY) {
        nextSplit = s;
        break;
      }
    }

    const above = widgetsList.filter((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      return wy >= prevSplit && (wy + wh) <= cutY;
    });
    const below = widgetsList.filter((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      return wy >= cutY && wy < nextSplit;
    });

    const touchingAbove = above.filter((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      return (wy + wh) === cutY;
    });
    const touchingBelow = below.filter((w) => (w.y !== undefined ? Number(w.y) : 0) === cutY);

    if (touchingAbove.length === 0 || touchingBelow.length === 0) return null;

    // 1. 建立 cutY 上方 Y 軸重疊連通叢集，確保叢集內每個已佔用欄位的最底緣都精準對齊 cutY
    const upperSet = new Set(touchingAbove);
    let upperMinY = Math.min(...touchingAbove.map((w) => (w.y !== undefined ? Number(w.y) : 0)));
    let expanded = true;
    while (expanded) {
      expanded = false;
      above.forEach((w) => {
        if (upperSet.has(w)) return;
        const wy = w.y !== undefined ? Number(w.y) : 0;
        const wh = Number(w.h) || 8;
        if ((wy + wh) > upperMinY) {
          upperSet.add(w);
          if (wy < upperMinY) {
            upperMinY = wy;
          }
          expanded = true;
        }
      });
    }

    const upperColBottom = new Map();
    upperSet.forEach((w) => {
      const wx = Math.max(0, Math.min(11, Number(w.x) || 0));
      const ww = Math.max(1, Math.min(12 - wx, Number(w.w) || 1));
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      const bottom = wy + wh;
      for (let c = wx; c < wx + ww; c++) {
        const prev = upperColBottom.get(c);
        if (prev === undefined || bottom > prev) {
          upperColBottom.set(c, bottom);
        }
      }
    });
    for (const bottom of upperColBottom.values()) {
      if (bottom !== cutY) return null;
    }

    // 2. 建立 cutY 下方 Y 軸重疊連通叢集，確保叢集內每個已佔用欄位的最頂緣都精準對齊 cutY
    const lowerSet = new Set(touchingBelow);
    let lowerMaxY = Math.max(...touchingBelow.map((w) => (w.y !== undefined ? Number(w.y) : 0) + (Number(w.h) || 8)));
    expanded = true;
    while (expanded) {
      expanded = false;
      below.forEach((w) => {
        if (lowerSet.has(w)) return;
        const wy = w.y !== undefined ? Number(w.y) : 0;
        const wh = Number(w.h) || 8;
        if (wy < lowerMaxY) {
          lowerSet.add(w);
          if ((wy + wh) > lowerMaxY) {
            lowerMaxY = wy + wh;
          }
          expanded = true;
        }
      });
    }

    const lowerColTop = new Map();
    lowerSet.forEach((w) => {
      const wx = Math.max(0, Math.min(11, Number(w.x) || 0));
      const ww = Math.max(1, Math.min(12 - wx, Number(w.w) || 1));
      const wy = w.y !== undefined ? Number(w.y) : 0;
      for (let c = wx; c < wx + ww; c++) {
        const prev = lowerColTop.get(c);
        if (prev === undefined || wy < prev) {
          lowerColTop.set(c, wy);
        }
      }
    });
    for (const top of lowerColTop.values()) {
      if (top !== cutY) return null;
    }

    // 3. 上下對齊區塊必須至少共享一個垂直欄位
    let hasSharedCol = false;
    for (const col of upperColBottom.keys()) {
      if (lowerColTop.has(col)) {
        hasSharedCol = true;
        break;
      }
    }
    if (!hasSharedCol) return null;

    const allCols = [...upperColBottom.keys(), ...lowerColTop.keys()];
    return {
      minCol: Math.min(...allCols),
      maxCol: Math.max(...allCols) + 1,
    };
  }

  // 檢驗指定 X 切點是否仍可保留（切點絕不可切過該區段內任何卡片內部，且左右兩側均需有卡片）
  function canKeepVerticalSplit(cutX, bandWidgets, minY = 0, maxY = 9999) {
    if (!Number.isFinite(cutX) || cutX <= 0 || cutX >= 12) return false;
    const relevantWidgets = bandWidgets.filter((w) => {
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      return wy < maxY && (wy + wh) > minY;
    });
    if (relevantWidgets.length < 2) return false;

    const slicesThrough = relevantWidgets.some((w) => {
      const wx = w.x !== undefined ? Number(w.x) : 0;
      const ww = Number(w.w) || 1;
      return wx < cutX && (wx + ww) > cutX;
    });
    if (slicesThrough) return false;

    const hasLeft = relevantWidgets.some((w) => {
      const wx = w.x !== undefined ? Number(w.x) : 0;
      const ww = Number(w.w) || 1;
      return (wx + ww) <= cutX;
    });
    const hasRight = relevantWidgets.some((w) => {
      const wx = w.x !== undefined ? Number(w.x) : 0;
      return wx >= cutX;
    });

    return hasLeft && hasRight;
  }

  // 檢驗指定 X 切點是否「同一垂直線上的左右區塊邊界皆對齊」，僅在對齊時觸發垂直裁切提示
  function isAlignedVerticalCut(cutX, bandWidgets) {
    if (!Array.isArray(bandWidgets) || bandWidgets.length < 2) return false;
    if (!canKeepVerticalSplit(cutX, bandWidgets)) return false;

    const bandMinY = Math.min(...bandWidgets.map((w) => (w.y !== undefined ? Number(w.y) : 0)));
    const bandMaxY = Math.max(...bandWidgets.map((w) => (w.y !== undefined ? Number(w.y) : 0) + (Number(w.h) || 8)));
    if (bandMaxY <= bandMinY) return false;

    const leftWidgets = bandWidgets.filter((w) => ((w.x !== undefined ? Number(w.x) : 0) + (Number(w.w) || 1)) <= cutX);
    const rightWidgets = bandWidgets.filter((w) => (w.x !== undefined ? Number(w.x) : 0) >= cutX);

    if (leftWidgets.length === 0 || rightWidgets.length === 0) return false;

    // 在區段每一列整數高度內，左右兩側都必須緊貼 cutX，不可有缺口、空行或寬度參差
    for (let r = bandMinY; r < bandMaxY; r++) {
      const lRow = leftWidgets.filter((w) => {
        const wy = w.y !== undefined ? Number(w.y) : 0;
        const wh = Number(w.h) || 8;
        return wy <= r && (wy + wh) > r;
      });
      const rRow = rightWidgets.filter((w) => {
        const wy = w.y !== undefined ? Number(w.y) : 0;
        const wh = Number(w.h) || 8;
        return wy <= r && (wy + wh) > r;
      });
      if (lRow.length === 0 || rRow.length === 0) return false;

      const maxLeftRight = Math.max(...lRow.map((w) => (w.x !== undefined ? Number(w.x) : 0) + (Number(w.w) || 1)));
      const minRightLeft = Math.min(...rRow.map((w) => (w.x !== undefined ? Number(w.x) : 0)));
      if (maxLeftRight !== cutX || minRightLeft !== cutX) return false;
    }

    // 確認左右兩側各涵蓋欄位的頂邊與底邊亦完整對齊區段上下界，避免單側內部不齊造成錯切
    const leftBounds = new Map();
    leftWidgets.forEach((w) => {
      const wx = Math.max(0, Math.min(11, Number(w.x) || 0));
      const ww = Math.max(1, Math.min(12 - wx, Number(w.w) || 1));
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      for (let c = wx; c < wx + ww; c++) {
        const cur = leftBounds.get(c) || { top: Infinity, bottom: -Infinity };
        cur.top = Math.min(cur.top, wy);
        cur.bottom = Math.max(cur.bottom, wy + wh);
        leftBounds.set(c, cur);
      }
    });
    for (const b of leftBounds.values()) {
      if (b.top !== bandMinY || b.bottom !== bandMaxY) return false;
    }

    const rightBounds = new Map();
    rightWidgets.forEach((w) => {
      const wx = Math.max(0, Math.min(11, Number(w.x) || 0));
      const ww = Math.max(1, Math.min(12 - wx, Number(w.w) || 1));
      const wy = w.y !== undefined ? Number(w.y) : 0;
      const wh = Number(w.h) || 8;
      for (let c = wx; c < wx + ww; c++) {
        const cur = rightBounds.get(c) || { top: Infinity, bottom: -Infinity };
        cur.top = Math.min(cur.top, wy);
        cur.bottom = Math.max(cur.bottom, wy + wh);
        rightBounds.set(c, cur);
      }
    });
    for (const b of rightBounds.values()) {
      if (b.top !== bandMinY || b.bottom !== bandMaxY) return false;
    }

    return true;
  }

  // 預覽/瀏覽模式：計算區塊內每張卡片的實際高度與因上方卡片留白而需上移的距離，消除卡片間與底部的無效空白
  let viewBottomById = {};

  function computeBandLayout(inBand, minY, cellHeight, onlySocial) {
    const px = {};
    const slack = {};
    inBand.forEach((w) => {
      const wh = Number(w.h) || 8;
      let hPx = wh * cellHeight;
      if (isAutoHeightCard(w) && (!onlySocial || w.type === 'social_link')) {
        const nodeEl = document.querySelector('.grid-stack-item[gs-id="' + w.id + '"]');
        if (nodeEl) {
          const actualPx = getWidgetActualContentHeight(w, nodeEl);
          const buffer = w.type === 'social_link' ? 18 : 14;
          const need = Math.ceil(actualPx + buffer + 8);
          if (need > 0 && need < hPx) hPx = need;
        }
      }
      px[w.id] = hPx;
      slack[w.id] = Math.max(0, wh * cellHeight - hPx);
    });

    const sorted = inBand.slice().sort((m, n) => (Number(m.y) || 0) - (Number(n.y) || 0));
    const shift = {};
    const newTop = {};

    sorted.forEach((w) => {
      const wx = Number(w.x) || 0;
      const ww = Number(w.w) || 1;
      const wy = Number(w.y) || 0;
      const origTop = wy * cellHeight;
      let top = minY * cellHeight;
      sorted.forEach((u) => {
        if (u === w || newTop[u.id] === undefined) return;
        const uy = Number(u.y) || 0;
        if (uy > wy || (uy === wy && (Number(u.x) || 0) >= wx)) return;
        const ux = Number(u.x) || 0;
        const uw = Number(u.w) || 1;
        const overlapX = ux < wx + ww && wx < ux + uw;
        if (!overlapX) return;
        // 以上方同欄重疊卡片「實際」底部為準直接緊湊貼合，消除編輯/預覽/瀏覽模式下卡片下方的異常空白區域
        const candidate = newTop[u.id] + px[u.id];
        if (candidate > top) {
          top = candidate;
        }
      });
      newTop[w.id] = top;
      shift[w.id] = Math.max(0, origTop - top);
    });

    let bandPx = 0;
    let maxMediaBottom = 0;
    inBand.forEach((w) => {
      const bottom = ((Number(w.y) || 0) - minY) * cellHeight - shift[w.id] + px[w.id];
      if (bottom > bandPx) bandPx = bottom;
      if (w.type === 'media_embed' && bottom > maxMediaBottom) {
        maxMediaBottom = bottom;
      }
    });
    // 若圖片或 YouTube 嵌入卡片貼近畫布/區塊下方邊界，稍微延長下方邊界 (16px)，避免視覺貼邊壓迫
    if (maxMediaBottom > 0 && bandPx - maxMediaBottom < 16) {
      bandPx = maxMediaBottom + 16;
    }
    return { px, shift, bandPx };
  }

  function updateGlassSections() {
    const backdropContainer = document.getElementById('grid-glass-backdrops');
    if (!backdropContainer) return;
    backdropContainer.innerHTML = '';

    if (isMobileViewport()) {
      syncMobileDomOrder();
      document.querySelectorAll('.grid-stack-item[gs-id]').forEach((el) => {
        el.style.height = '';
        el.style.transform = '';
      });
      const mobileGridEl = document.getElementById('profile-grid');
      if (mobileGridEl) {
        mobileGridEl.style.removeProperty('min-height');
        mobileGridEl.style.removeProperty('height');
        mobileGridEl.querySelectorAll('.section-scissor-bar').forEach((el) => el.remove());
      }
      return;
    }

    syncWidgetCoordinatesFromGrid();
    migrateLegacyDividers();

    const activeWidgets = widgets.filter((w) => w.type !== 'divider');
    if (activeWidgets.length === 0) return;

    const itemElMap = new Map();
    document.querySelectorAll('.grid-stack-item[gs-id]').forEach((el) => {
      el.style.height = '';
      const contentEl = el.querySelector('.grid-stack-item-content');
      if (contentEl) {
        contentEl.style.left = '';
        contentEl.style.right = '';
      }
      itemElMap.set(el.getAttribute('gs-id'), el);
    });

    viewBottomById = {};
    const cellHeight = GRID_CELL_HEIGHT; // 24px 精細垂直網格單元高度 (大幅減少留白)
    const sectionGap = 24; // 官網其他分頁標準區塊間距 (24px)

    // 自動過濾任何穿透卡片內部的非法切點 (保留已分離且仍合法的切點)
    if (!Array.isArray(themeConfig.section_splits)) {
      themeConfig.section_splits = [];
    }
    themeConfig.section_splits = themeConfig.section_splits
      .map(Number)
      .filter((y) => !isNaN(y) && canKeepHorizontalSplit(y, activeWidgets));
    themeConfig.section_splits.sort((a, b) => a - b);

    const splits = themeConfig.section_splits;

    if (!Array.isArray(themeConfig.section_splits_x)) {
      themeConfig.section_splits_x = [];
    }
    const splitsX = themeConfig.section_splits_x;

    // 依 splits 切分垂直區段 (Y Bands)
    const yBands = [];
    let curY = 0;

    splits.forEach((splitY) => {
      if (splitY > curY) {
        yBands.push({ startY: curY, endY: splitY });
      }
      curY = splitY;
    });

    const maxAllY = Math.max(...activeWidgets.map((w) => (w.y || 0) + (w.h || 8)), curY);
    if (maxAllY > curY) {
      yBands.push({ startY: curY, endY: maxAllY + 1 });
    }

    // 預覽與瀏覽模式：裁掉區塊底部因網格單位化而產生的無效空白；編輯模式嚴格鎖定網格座標，杜絕錯位
    let cumulativeTrimPx = 0;
    const bandTrimTotals = [];
    const normalizedSplitsX = [];
    const backdropFrag = document.createDocumentFragment();
    let maxBackdropBottomPx = 0;

    // 依 Band 渲染獨立之液態玻璃背板 (支援垂直與水平雙向分離)
    yBands.forEach((band, bandIdx) => {
      const inBand = activeWidgets.filter((w) => {
        const wy = w.y !== undefined ? w.y : 0;
        return wy >= band.startY && wy < band.endY;
      });

      if (inBand.length === 0) return;

      const minY = Math.min(...inBand.map((w) => (w.y !== undefined ? w.y : 0)));
      const maxY = Math.max(...inBand.map((w) => (w.y !== undefined ? w.y : 0) + (w.h || 8)));

      // 背板上下高度精準貼合該區塊所有卡片，內部卡片透過 inset: 5px 自然形成 5px 內縮邊距，絕不超出背板
      const bandShiftBefore = isEditing ? 0 : cumulativeTrimPx;
      const topPx = minY * cellHeight + (bandIdx * sectionGap) - bandShiftBefore;
      const rawBandHeightPx = Math.max(48, (maxY - minY) * cellHeight);
      let heightPx = rawBandHeightPx;
      let bandTrim = 0;
      let bandLayout = null;

      // 檢查此 Band 是否有啟用的左右向垂直分離 (X Splits)，並嚴格過濾不可切過卡片內部
      const bandActiveSplitsX = splitsX.filter((key) => {
        const parts = String(key).split('_');
        const cutY = parseInt(parts[1], 10);
        return !isNaN(cutY) && (cutY === band.startY || cutY === minY || (cutY >= band.startY && cutY < band.endY));
      });
      const splitCols = [...new Set(
        bandActiveSplitsX
          .map((k) => parseInt(String(k).split('_')[0], 10))
          .filter((x) => !isNaN(x) && x > 0 && x < 12 && canKeepVerticalSplit(x, inBand, minY, maxY))
      )].sort((a, b) => a - b);

      splitCols.forEach((x) => {
        const normKey = `${x}_${minY}`;
        if (!normalizedSplitsX.includes(normKey)) {
          normalizedSplitsX.push(normKey);
        }
      });

      if (splitCols.length > 0) {
        // 存在左右分離：切分為多個獨立玻璃背板，間隔 24px (官網規範)
        const colCuts = [0, ...splitCols, 12];
        let maxSubBandBottomPx = 0;

        for (let i = 0; i < colCuts.length - 1; i++) {
          const startCol = colCuts[i];
          const endCol = colCuts[i + 1];
          const widgetsInColBand = inBand.filter((w) => {
            const wx = w.x !== undefined ? Number(w.x) : 0;
            return wx >= startCol && wx < endCol;
          });
          if (widgetsInColBand.length === 0) continue;

          // 背板寬度與位置精確對齊區塊內所有卡片實際涵蓋的欄位
          const minCol = Math.min(...widgetsInColBand.map((w) => (w.x !== undefined ? Number(w.x) : 0)));
          const maxCol = Math.max(...widgetsInColBand.map((w) => (w.x !== undefined ? Number(w.x) : 0) + (Number(w.w) || 1)));
          const colMinY = Math.min(...widgetsInColBand.map((w) => (w.y !== undefined ? Number(w.y) : 0)));
          const colMaxY = Math.max(...widgetsInColBand.map((w) => (w.y !== undefined ? Number(w.y) : 0) + (Number(w.h) || 8)));

          const colTopPx = colMinY * cellHeight + (bandIdx * sectionGap) - bandShiftBefore;
          let colHeightPx = Math.max(48, (colMaxY - colMinY) * cellHeight);
          let colLayout = null;
          if (!isEditing) {
            colLayout = computeBandLayout(widgetsInColBand, colMinY, cellHeight, false);
            if (colLayout.bandPx > 0) {
              colHeightPx = Math.max(48, colLayout.bandPx);
            }
          }

          const relBottom = (colMinY - minY) * cellHeight + colHeightPx;
          if (relBottom > maxSubBandBottomPx) maxSubBandBottomPx = relBottom;
          if (colTopPx + colHeightPx > maxBackdropBottomPx) {
            maxBackdropBottomPx = colTopPx + colHeightPx;
          }

          const leftPercent = (minCol / 12) * 100;
          const widthPercent = ((maxCol - minCol) / 12) * 100;

          const leftOffset = (minCol > 0 && splitCols.includes(minCol)) ? 12 : 0;
          const rightOffset = (maxCol < 12 && splitCols.includes(maxCol)) ? 12 : 0;

          const backdrop = document.createElement('div');
          backdrop.className = 'grid-section-glass-backdrop';
          backdrop.style.top = `${colTopPx}px`;
          backdrop.style.height = `${colHeightPx}px`;
          backdrop.style.left = `calc(${leftPercent}% + ${leftOffset}px)`;
          backdrop.style.width = `calc(${widthPercent}% - ${leftOffset + rightOffset}px)`;
          backdropFrag.appendChild(backdrop);

          const subCols = Math.max(1, maxCol - minCol);
          widgetsInColBand.forEach((w) => {
            const itemEl = itemElMap.get(String(w.id));
            if (itemEl) {
              const ty = (bandIdx > 0 ? bandIdx * sectionGap : 0) - bandShiftBefore - (colLayout ? (colLayout.shift[w.id] || 0) : 0);
              const wPxHeight = colLayout ? colLayout.px[w.id] : (Number(w.h) || 8) * cellHeight;
              if (!isEditing && colLayout && colLayout.px[w.id] < (Number(w.h) || 8) * cellHeight) {
                itemEl.style.height = colLayout.px[w.id] + 'px';
              }
              viewBottomById[w.id] = (Number(w.y) || 0) * cellHeight + ty + wPxHeight;
              itemEl.style.transform = ty ? `translateY(${ty}px)` : '';

              // 水平定位改用內容區 left/right 內縮偏移，維持背板 5px 邊距且絕不推出畫布外
              const contentEl = itemEl.querySelector('.grid-stack-item-content');
              if (contentEl && (leftOffset > 0 || rightOffset > 0)) {
                const wx = w.x !== undefined ? Number(w.x) : 0;
                const ww = Number(w.w) || 1;
                const deltaStart = leftOffset + ((wx - minCol) / subCols) * (-leftOffset - rightOffset);
                const deltaEnd = leftOffset + (((wx + ww) - minCol) / subCols) * (-leftOffset - rightOffset);
                contentEl.style.left = `${5 + Math.round(deltaStart)}px`;
                contentEl.style.right = `${5 - Math.round(deltaEnd)}px`;
              }
            }
          });
        }

        if (!isEditing && maxSubBandBottomPx > 0) {
          bandTrim = rawBandHeightPx - Math.max(48, maxSubBandBottomPx);
        }
        cumulativeTrimPx += bandTrim;
        bandTrimTotals[bandIdx] = cumulativeTrimPx;
      } else {
        // 未分離：連成單一液態玻璃無縫大背板，背板寬度精準對齊區塊內所有卡片實際涵蓋的欄位寬度
        if (!isEditing) {
          bandLayout = computeBandLayout(inBand, minY, cellHeight, false);
          const actualBandPx = bandLayout.bandPx;
          if (actualBandPx > 0) {
            bandTrim = rawBandHeightPx - Math.max(48, actualBandPx);
            heightPx -= bandTrim;
          }
        }
        cumulativeTrimPx += bandTrim;
        bandTrimTotals[bandIdx] = cumulativeTrimPx;
        if (topPx + heightPx > maxBackdropBottomPx) {
          maxBackdropBottomPx = topPx + heightPx;
        }

        const minCol = Math.min(...inBand.map((w) => (w.x !== undefined ? Number(w.x) : 0)));
        const maxCol = Math.max(...inBand.map((w) => (w.x !== undefined ? Number(w.x) : 0) + (Number(w.w) || 1)));

        const leftPercent = (minCol / 12) * 100;
        const widthPercent = ((maxCol - minCol) / 12) * 100;

        const backdrop = document.createElement('div');
        backdrop.className = 'grid-section-glass-backdrop';
        backdrop.style.top = `${topPx}px`;
        backdrop.style.height = `${heightPx}px`;
        backdrop.style.left = `${leftPercent}%`;
        backdrop.style.width = `${widthPercent}%`;
        backdropFrag.appendChild(backdrop);

        inBand.forEach((w) => {
          const itemEl = itemElMap.get(String(w.id));
          if (itemEl) {
            const tyAll = (bandIdx > 0 ? bandIdx * sectionGap : 0) - bandShiftBefore - (bandLayout ? (bandLayout.shift[w.id] || 0) : 0);
            const wPxHeight = bandLayout ? bandLayout.px[w.id] : (Number(w.h) || 8) * cellHeight;
            if (!isEditing && bandLayout && bandLayout.px[w.id] < (Number(w.h) || 8) * cellHeight) {
              itemEl.style.height = bandLayout.px[w.id] + 'px';
            }
            viewBottomById[w.id] = (Number(w.y) || 0) * cellHeight + tyAll + wPxHeight;
            itemEl.style.transform = tyAll ? `translateY(${tyAll}px)` : '';
          }
        });
      }
    });

    themeConfig.section_splits_x = normalizedSplitsX;

    backdropContainer.appendChild(backdropFrag);

    // 動態確保網格與編輯容器高度完整包覆所有平移卡片，杜絕下方界線超出或裁切問題
    let maxContentBottomPx = maxBackdropBottomPx;
    activeWidgets.forEach((w) => {
      const b = viewBottomById[w.id] !== undefined ? viewBottomById[w.id] : (((Number(w.y) || 0) + (Number(w.h) || 8)) * cellHeight);
      if (b > maxContentBottomPx) {
        maxContentBottomPx = b;
      }
    });

    const gridEl = document.getElementById('profile-grid');
    if (gridEl && maxContentBottomPx > 0) {
      // 以實際渲染後 (吸附/裁切/平移之後) 的卡片與背板底緣量測內容高度，
      // 並覆寫 GridStack 依「格數」撐出的高度，消除頁面底部多餘空白
      const gridTop = gridEl.getBoundingClientRect().top;
      let measuredBottom = maxBackdropBottomPx;
      itemElMap.forEach((el) => {
        const b = el.getBoundingClientRect().bottom - gridTop;
        if (b > measuredBottom) measuredBottom = b;
      });
      const finalPx = Math.ceil(measuredBottom > 0 ? measuredBottom : maxContentBottomPx) + 8;
      gridEl.style.setProperty('min-height', `${finalPx}px`, 'important');
      gridEl.style.setProperty('height', `${finalPx}px`, 'important');
    }

    // 渲染區塊間界剪刀圖案按鈕 (包含上下向與左右向)
    renderScissorCutBars(yBands, activeWidgets, cellHeight, sectionGap);
  }

  function renderScissorCutBars(yBands, activeWidgets, cellHeight, sectionGap) {
    const gridEl = document.getElementById('profile-grid');
    if (!gridEl) return;

    gridEl.querySelectorAll('.section-scissor-bar').forEach((el) => el.remove());

    if (!isEditing) return;

    const currentSplits = themeConfig.section_splits || [];
    const currentSplitsX = Array.isArray(themeConfig.section_splits_x) ? themeConfig.section_splits_x : [];
    const scissorFrag = document.createDocumentFragment();
    const horizontalSeamCenters = [];

    // 1. 渲染上下向（水平）剪刀按鈕：
    //    - 未分離處：僅在「同一水平線上的上下區塊邊界皆對齊」時觸發提示
    //    - 已分離處：只要不穿透卡片即可保留「合併區塊」控制項
    const horizontalCuts = new Map();
    activeWidgets.forEach((w) => {
      const bottomY = (w.y !== undefined ? Number(w.y) : 0) + (Number(w.h) || 8);
      if (currentSplits.includes(bottomY)) {
        if (canKeepHorizontalSplit(bottomY, activeWidgets)) {
          horizontalCuts.set(bottomY, { minCol: 0, maxCol: 12 });
        }
      } else {
        const aligned = isAlignedHorizontalCut(bottomY, activeWidgets, currentSplits);
        if (aligned) {
          horizontalCuts.set(bottomY, aligned);
        }
      }
    });
    currentSplits.forEach((s) => {
      if (!horizontalCuts.has(s) && canKeepHorizontalSplit(s, activeWidgets)) {
        horizontalCuts.set(s, { minCol: 0, maxCol: 12 });
      }
    });

    [...horizontalCuts.entries()]
      .sort((a, b) => a[0] - b[0])
      .forEach(([cutY, range]) => {
        const isSplit = currentSplits.includes(cutY);
        const priorSplits = currentSplits.filter((s) => s < cutY).length;
        const seamY = cutY * cellHeight + (priorSplits * sectionGap);
        // 已分離時精準置於 24px 間距中央；未分離時置於上下區塊接縫正中央
        const topPx = isSplit ? (seamY + (sectionGap / 2) - 12) : (seamY - 12);
        horizontalSeamCenters.push(topPx + 12);

        const leftPercent = (range.minCol / 12) * 100;
        const widthPercent = ((range.maxCol - range.minCol) / 12) * 100;

        const bar = document.createElement('div');
        bar.className = 'section-scissor-bar' + (isSplit ? ' is-split' : '');
        bar.style.top = `${topPx}px`;
        bar.style.left = `${leftPercent}%`;
        bar.style.width = `${widthPercent}%`;

        bar.innerHTML = `
          <button type="button" class="btn-scissor-split ${isSplit ? 'is-split' : ''}" data-cut-y="${cutY}" data-cut-dir="h" aria-label="${isSplit ? '合併上下區塊' : '分離上下區塊'}" title="${isSplit ? '點擊合併上下區塊' : '點擊在此分離上下區塊 (24px 間距)'}">
            <svg aria-hidden="true" viewBox="0 0 24 24" class="scissor-svg"><circle cx="6" cy="6" r="3"></circle><circle cx="6" cy="18" r="3"></circle><line x1="20" y1="4" x2="8.12" y2="15.88"></line><line x1="14.47" y1="14.48" x2="20" y2="20"></line><line x1="8.12" y1="8.12" x2="12" y2="12"></line></svg>
            <span>${isSplit ? '合併區塊' : '分離區塊'}</span>
          </button>
        `;

        scissorFrag.appendChild(bar);
      });

    // 2. 渲染左右向（垂直）剪刀按鈕（統一以 yBand 為單位，與背板切分完全一致）：
    //    - 未分離處：僅在該區段內「同一垂直線上的左右區塊邊界皆對齊」且上下高度齊平時觸發提示
    //    - 已分離處：只要不穿透該區段內卡片即可保留「合併」控制項
    yBands.forEach((band, bandIdx) => {
      const inBand = activeWidgets.filter((w) => {
        const wy = w.y !== undefined ? Number(w.y) : 0;
        return wy >= band.startY && wy < band.endY;
      });
      if (inBand.length < 2) return;

      const bandMinY = Math.min(...inBand.map((w) => (w.y !== undefined ? Number(w.y) : 0)));
      const bandMaxY = Math.max(...inBand.map((w) => (w.y !== undefined ? Number(w.y) : 0) + (Number(w.h) || 8)));
      const topPx = bandMinY * cellHeight + (bandIdx * sectionGap);
      const heightPx = (bandMaxY - bandMinY) * cellHeight;
      const midY = topPx + heightPx / 2;

      const possibleX = new Set();
      inBand.forEach((wA) => {
        const rightEdge = (Number(wA.x) || 0) + (Number(wA.w) || 1);
        if (rightEdge > 0 && rightEdge < 12 && isAlignedVerticalCut(rightEdge, inBand)) {
          possibleX.add(rightEdge);
        }
      });

      const activeBandSplitCols = new Set();
      currentSplitsX.forEach((k) => {
        const parts = String(k).split('_');
        const cutX = parseInt(parts[0], 10);
        const cutY = parseInt(parts[1], 10);
        if (!isNaN(cutX) && !isNaN(cutY) && (cutY === bandMinY || (cutY >= band.startY && cutY < band.endY))) {
          if (canKeepVerticalSplit(cutX, inBand, bandMinY, bandMaxY)) {
            possibleX.add(cutX);
            activeBandSplitCols.add(cutX);
          }
        }
      });

      // 若垂直按鈕中心點與任一水平剪刀列中心點接近（例如 2×2 對稱網格），自動偏移垂直按鈕位置以防重疊
      const collidesWithHorizontal = horizontalSeamCenters.some((hCenter) => Math.abs(hCenter - midY) < 36);
      let vBtnOffsetPx = null;
      if (collidesWithHorizontal && heightPx >= 120) {
        vBtnOffsetPx = Math.max(36, Math.round(heightPx * 0.25));
      }

      [...possibleX]
        .sort((a, b) => a - b)
        .forEach((cutX) => {
          const cutKey = `${cutX}_${bandMinY}`;
          const isSplit = activeBandSplitCols.has(cutX);

          const vBar = document.createElement('div');
          vBar.className = 'section-scissor-bar is-vertical' + (isSplit ? ' is-split' : '');
          vBar.style.left = `calc(${(cutX / 12) * 100}% - 12px)`;
          vBar.style.top = `${topPx}px`;
          vBar.style.height = `${heightPx}px`;
          if (vBtnOffsetPx !== null) {
            vBar.style.setProperty('--v-btn-top', `${vBtnOffsetPx}px`);
          }

          vBar.innerHTML = `
            <button type="button" class="btn-scissor-split is-vertical ${isSplit ? 'is-split' : ''}" data-cut-key="${cutKey}" data-cut-dir="v" aria-label="${isSplit ? '合併左右區塊' : '分離左右區塊'}" title="${isSplit ? '點擊合併左右兩區塊' : '點擊在此分離左右兩區塊 (24px 間距)'}">
              <svg aria-hidden="true" viewBox="0 0 24 24" class="scissor-svg"><circle cx="6" cy="6" r="3"></circle><circle cx="6" cy="18" r="3"></circle><line x1="20" y1="4" x2="8.12" y2="15.88"></line><line x1="14.47" y1="14.48" x2="20" y2="20"></line><line x1="8.12" y1="8.12" x2="12" y2="12"></line></svg>
              <span class="scissor-v-txt">
                ${isSplit ? '<span>合</span><span>併</span>' : '<span>分</span><span>離</span>'}
              </span>
            </button>
          `;

          scissorFrag.appendChild(vBar);
        });
    });

    gridEl.appendChild(scissorFrag);
  }

  // ==================== 2.9 上下區塊自動磁吸壓實 (分隔線除外) ====================
  function compactWidgetsWithDividerBounds(allowPullUp = true) {
    if (!gridInstance || isMobileViewport()) return;
    const wasStatic = !!(gridInstance.opts && gridInstance.opts.staticGrid);
    if (wasStatic) {
      gridInstance.setStatic(false);
    }
    try {
      syncWidgetCoordinatesFromGrid();

      // 取得所有水平分隔界線 (包含 0 與排序後的 section_splits)
      const splits = Array.isArray(themeConfig.section_splits)
        ? [...themeConfig.section_splits].map(Number).filter((y) => !isNaN(y) && y > 0).sort((a, b) => a - b)
        : [];

      const bounds = [0, ...splits, 9999];
      let changed = false;
      let currentBandStartY = 0;
      const updatedSplits = [];

      // 依分隔線切分區間 (各區間內部自動向上吸附，且區間交界處緊密接續前一區間的實際底緣，杜絕區間之間出現空行)
      for (let b = 0; b < bounds.length - 1; b++) {
        const rawMinYBound = bounds[b];
        const rawMaxYBound = bounds[b + 1];

        // 取得屬於該區間內的所有非分隔線卡片，按 y 座標由小至大排序
        const bandWidgets = widgets
          .filter((w) => {
            const wy = w.y !== undefined ? Number(w.y) : 0;
            return wy >= rawMinYBound && wy < rawMaxYBound && w.type !== 'divider';
          })
          .sort((a, b) => (Number(a.y) || 0) - (Number(b.y) || 0) || (Number(a.x) || 0) - (Number(b.x) || 0));

        if (bandWidgets.length === 0) {
          continue;
        }

        if (currentBandStartY > 0 && !updatedSplits.includes(currentBandStartY)) {
          updatedSplits.push(currentBandStartY);
        }

        const minYBound = currentBandStartY;

        // 記錄每欄目前已被卡片佔用的最高 y 座標
        const colMaxY = new Array(12).fill(minYBound);

        // 若區間內有實體分隔線卡片，納入邊界
        widgets.filter((w) => w.type === 'divider').forEach((d) => {
          const dy = Number(d.y) || 0;
          const dh = Number(d.h) || 2;
          const dx = Number(d.x) || 0;
          const dw = Number(d.w) || 12;
          if (dy >= rawMinYBound && dy < rawMaxYBound) {
            for (let c = dx; c < Math.min(12, dx + dw); c++) {
              colMaxY[c] = Math.max(colMaxY[c], dy + dh);
            }
          }
        });

        bandWidgets.forEach((w) => {
          const wx = Math.max(0, Math.min(11, Number(w.x) || 0));
          const ww = Math.max(1, Math.min(12 - wx, Number(w.w) || 1));
          const curY = Number(w.y) || 0;

          // 核心約束：名片卡 (profile_header) 永久置頂第一列 (y=0)，只能縮放禁止移位
          if (w.type === 'profile_header') {
            if (w.y !== 0) {
              w.y = 0;
              changed = true;
            }
            const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${w.id}"]`);
            if (nodeEl) {
              if (nodeEl.getAttribute('gs-y') !== '0') {
                nodeEl.setAttribute('gs-y', '0');
                gridInstance.update(nodeEl, { y: 0, noMove: true });
              }
            }
            const cardH = Number(w.h) || 8;
            for (let c = wx; c < wx + ww; c++) {
              colMaxY[c] = Math.max(colMaxY[c], cardH);
            }
            return;
          }

          // 計算此卡片涵蓋欄位中，上方卡片已佔用的最低 Y 座標
          let targetY = minYBound;
          for (let c = wx; c < wx + ww; c++) {
            if (colMaxY[c] > targetY) {
              targetY = colMaxY[c];
            }
          }

          // 預設 (allowPullUp = false) 僅在發生重疊 (curY < targetY) 時向下推開，禁止移動卡片時自動將其他卡片往上移！
          const shouldMove = allowPullUp ? (targetY !== curY) : (curY < targetY);
          if (shouldMove) {
            w.y = targetY;
            changed = true;
            const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${w.id}"]`);
            if (nodeEl) {
              nodeEl.setAttribute('gs-y', String(targetY));
              gridInstance.update(nodeEl, { y: targetY });
            }
          }

          // 更新此卡片佔用的欄位高度
          const cardH = Number(w.h) || 8;
          for (let c = wx; c < wx + ww; c++) {
            colMaxY[c] = Math.max(colMaxY[c], (w.y || 0) + cardH);
          }
        });

        currentBandStartY = Math.max(...colMaxY);
      }

      if (Array.isArray(themeConfig.section_splits)) {
        const prevStr = JSON.stringify(themeConfig.section_splits);
        const nextStr = JSON.stringify(updatedSplits);
        if (prevStr !== nextStr) {
          themeConfig.section_splits = updatedSplits;
          changed = true;
        }
      }

      if (changed) {
        updateGlassSections();
      }
    } finally {
      if (wasStatic) {
        gridInstance.setStatic(true);
      }
    }
  }

  // ==================== 3. 工具函式 (純文字 Toast 與安全剪貼簿) ====================

  function showToast(message, type = 'info', duration = 3000) {
    const container = document.getElementById('toast-container');
    if (!container) return;

    const toast = document.createElement('div');
    toast.className = `toast-item toast-${type}`;
    toast.textContent = message;

    container.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateX(20px)';
      setTimeout(() => {
        if (toast.parentNode) {
          toast.parentNode.removeChild(toast);
        }
      }, 300);
    }, duration);
  }

  function copyToClipboard(text, triggerBtn, successText = '已複製連結', toastMsg = '已複製個人主頁連結至剪貼簿') {
    if (!text) return;

    function onCopySuccess() {
      if (triggerBtn) {
        if (triggerBtn.classList.contains('btn-icon-sq')) {
          triggerBtn.classList.add('copied');
          setTimeout(() => {
            triggerBtn.classList.remove('copied');
          }, 2000);
        } else {
          const originalText = triggerBtn.textContent;
          triggerBtn.textContent = successText;
          triggerBtn.classList.add('copied');

          setTimeout(() => {
            triggerBtn.textContent = originalText;
            triggerBtn.classList.remove('copied');
          }, 2000);
        }
      }
      if (toastMsg) {
        showToast(toastMsg, 'success');
      }
    }

    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard
        .writeText(text)
        .then(onCopySuccess)
        .catch(() => fallbackCopy(text, onCopySuccess));
    } else {
      fallbackCopy(text, onCopySuccess);
    }
  }

  function fallbackCopy(text, callback) {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.top = '-9999px';
    textarea.style.left = '-9999px';
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    try {
      document.execCommand('copy');
      if (typeof callback === 'function') callback();
    } catch (err) {
      showToast('複製失敗，請手動複製', 'error');
    }
    document.body.removeChild(textarea);
  }

  function escapeHtml(str) {
    // 僅 null／undefined 視為空字串，數字 0 等假值仍須正常顯示
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function normalizeMediaUrl(url) {
    if (!url) return '';
    let clean = String(url).trim();
    if (!clean.startsWith('http://') && !clean.startsWith('https://') && !clean.startsWith('/')) {
      clean = 'https://' + clean;
    }
    // Google Drive 檢視/分享連結自動轉換為高畫質縮圖直鏈
    if (clean.includes('drive.google.com')) {
      const match = clean.match(/\/file\/d\/([a-zA-Z0-9_-]+)/) || clean.match(/[?&]id=([a-zA-Z0-9_-]+)/);
      if (match && match[1]) {
        return `https://drive.google.com/thumbnail?id=${match[1]}&sz=w1920`;
      }
    }
    // Imgur 單圖頁面連結轉直鏈 (如 https://imgur.com/abcde -> https://i.imgur.com/abcde.png)
    if (/^https?:\/\/imgur\.com\/([a-zA-Z0-9]+)$/.test(clean)) {
      const id = clean.match(/^https?:\/\/imgur\.com\/([a-zA-Z0-9]+)$/)[1];
      return `https://i.imgur.com/${id}.png`;
    }
    // Dropbox 連結轉直鏈
    if (clean.includes('dropbox.com') && clean.includes('dl=0')) {
      return clean.replace('dl=0', 'raw=1');
    }
    return clean;
  }

  function sanitizeUrl(url) {
    if (!url) return '#';
    const clean = String(url).trim();
    if (clean.startsWith('/') && !clean.startsWith('//')) {
      return clean;
    }
    const lower = clean.toLowerCase();
    if (lower.startsWith('http://') || lower.startsWith('https://')) {
      return clean;
    }
    return '#';
  }

  // 供 CSS url('...') 使用：先以安全協定過濾，再將引號、括號、反斜線與換行百分比編碼，避免跳脫 url() 注入其他 CSS
  function cssUrlValue(url) {
    const safe = sanitizeUrl(url);
    if (safe === '#') return '';
    return safe.replace(/['"()\\\s]/g, (ch) => '%' + ch.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0'));
  }

  // 圖片呈現模式僅允許白名單值，避免伺服器回傳之任意字串注入 class / style 屬性
  function normalizeFitMode(mode) {
    return ['cover', 'contain', 'fill'].includes(mode) ? mode : 'cover';
  }

  // YouTube 影片 ID 僅允許 11 碼英數、底線與連字號
  function normalizeYoutubeId(id) {
    const clean = String(id || '').trim();
    return /^[A-Za-z0-9_-]{11}$/.test(clean) ? clean : '';
  }

  window.handleMediaImageError = function (img) {
    if (!img) return;
    const stage = parseInt(img.dataset.errStage || '0', 10);
    const origSrc = img.dataset.originalSrc || img.getAttribute('src') || '';
    if (!origSrc || origSrc === '/static/logo.png') return;

    if (stage === 0 && !origSrc.startsWith('/api/profile/image-proxy')) {
      // 第一階段：走後端專屬圖片代理服務，突破防盜鏈、Referer 阻擋與跨域限制
      img.dataset.errStage = '1';
      const proxyUrl = `/api/profile/image-proxy?url=${encodeURIComponent(origSrc)}`;
      img.src = proxyUrl;
      const ambient = img.closest('.media-image-holder')?.querySelector('.media-ambient-blur') ||
                      img.closest('.crop-preview-box')?.querySelector('.crop-preview-ambient');
      if (ambient) {
        ambient.style.backgroundImage = `url('${proxyUrl}')`;
      }
    } else {
      // 第二階段：代理亦失敗，顯示優雅提示遮罩，杜絕瀏覽器破損圖示
      img.style.display = 'none';
      const holder = img.closest('.media-image-holder') || img.closest('.crop-preview-box');
      if (holder && !holder.querySelector('.media-fallback-placeholder')) {
        const placeholder = document.createElement('div');
        placeholder.className = 'media-fallback-placeholder';
        placeholder.innerHTML = `
          <div class="media-fallback-icon">
            <svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect>
              <circle cx="8.5" cy="8.5" r="1.5"></circle>
              <polyline points="21 15 16 10 5 21"></polyline>
            </svg>
          </div>
          <span class="media-fallback-text">${escapeHtml(img.alt || '精選視覺')}</span>
          <span class="media-fallback-hint">圖片載入受限或網址失效</span>
        `;
        holder.appendChild(placeholder);
      }
    }
  };

  // ==================== 4. Panel 同款確認刪除 Modal ====================

  function showConfirmModal({ title, message, confirmText = '確認刪除', cancelText = '取消', onConfirm }) {
    const modalEl = document.getElementById('modal-confirm');
    const titleEl = document.getElementById('modal-confirm-title');
    const msgEl = document.getElementById('modal-confirm-message');
    const okBtn = document.getElementById('modal-confirm-ok');

    if (!modalEl) {
      if (window.confirm(message)) {
        if (typeof onConfirm === 'function') onConfirm();
      }
      return;
    }

    if (titleEl && title) titleEl.textContent = title;
    if (msgEl && message) msgEl.textContent = message;
    if (okBtn && confirmText) {
      const span = okBtn.querySelector('span');
      if (span) span.textContent = confirmText;
      else okBtn.textContent = confirmText;
    }

    pendingConfirmCallback = onConfirm;
    openModal('modal-confirm');
  }

  // ==================== 5. 網格卡片 HTML 生成器 ====================

  function renderCardInnerHtml(widget) {
    const type = widget.type;
    const content = widget.content || {};
    let html = '';

    // 統一拖曳握把：僅圖示、不重疊
    const dragHandleHtml = (isOwner && type !== 'profile_header') ? `
      <div class="card-drag-handle" data-widget-id="${escapeHtml(widget.id)}" title="按住拖曳調整順序 (手機版亦可點選箭頭移動)">
        <svg viewBox="0 0 24 24" class="drag-handle-svg" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="9" cy="6" r="1.5" fill="currentColor"></circle>
          <circle cx="9" cy="12" r="1.5" fill="currentColor"></circle>
          <circle cx="9" cy="18" r="1.5" fill="currentColor"></circle>
          <circle cx="15" cy="6" r="1.5" fill="currentColor"></circle>
          <circle cx="15" cy="12" r="1.5" fill="currentColor"></circle>
          <circle cx="15" cy="18" r="1.5" fill="currentColor"></circle>
        </svg>
      </div>
    ` : '';

    // 手機版快速上下移動卡片控制項
    const moveBtnsHtml = (isOwner && type !== 'profile_header') ? `
      <button type="button" class="card-control-btn btn-move-card btn-move-up" data-id="${escapeHtml(widget.id)}" title="向上移動卡片">▲</button>
      <button type="button" class="card-control-btn btn-move-card btn-move-down" data-id="${escapeHtml(widget.id)}" title="向下移動卡片">▼</button>
    ` : '';

    // 右上角按鈕：個人基礎資訊卡片禁用刪除，分隔線提供 90° 旋轉，外部連結保留設定
    let controlsHtml = '';
    if (isOwner) {
      if (type === 'profile_header') {
        controlsHtml = '';
      } else if (type === 'text_card') {
        controlsHtml = `
          <div class="card-controls">
            ${moveBtnsHtml}
            <button type="button" class="card-control-btn btn-delete card-control-btn-del" data-id="${escapeHtml(widget.id)}" title="刪除卡片">刪除</button>
          </div>
        `;
      } else if (type === 'divider') {
        controlsHtml = `
          <div class="card-controls">
            ${moveBtnsHtml}
            <button type="button" class="card-control-btn btn-delete card-control-btn-del" data-id="${escapeHtml(widget.id)}" title="刪除分隔線">刪除</button>
          </div>
        `;
      } else if (type === 'social_link') {
        controlsHtml = `
          <div class="card-controls">
            ${moveBtnsHtml}
            <button type="button" class="card-control-btn btn-add-social-btn" data-widget-id="${escapeHtml(widget.id)}" title="新增社群連結">+ 新增連結</button>
            <button type="button" class="card-control-btn btn-delete card-control-btn-del" data-id="${escapeHtml(widget.id)}">刪除</button>
          </div>
        `;
      } else if (type === 'media_embed') {
        const isImage = (content.media_type || 'image') === 'image';
        controlsHtml = `
          <div class="card-controls">
            ${moveBtnsHtml}
            <button type="button" class="card-control-btn btn-edit-card" data-id="${escapeHtml(widget.id)}">${isImage ? '圖片裁切與設定' : '設定媒體'}</button>
            <button type="button" class="card-control-btn btn-delete card-control-btn-del" data-id="${escapeHtml(widget.id)}">刪除</button>
          </div>
        `;
      } else {
        controlsHtml = `
          <div class="card-controls">
            ${moveBtnsHtml}
            <button type="button" class="card-control-btn btn-delete card-control-btn-del" data-id="${escapeHtml(widget.id)}">刪除</button>
          </div>
        `;
      }
    }

    if (type === 'profile_header') {
      const displayName = escapeHtml(content.display_name || profileData.display_name || profileData.username);
      const username = escapeHtml(content.username || profileData.username);
      const bio = escapeHtml(content.bio || profileData.bio || '熱愛開源開發與社群建造。正在打造次世代 Discord 機器人。');
      const rawAvatar = (profileData.avatar_url && profileData.avatar_url !== '/static/logo.png')
        ? profileData.avatar_url
        : ((content.avatar_url && content.avatar_url !== '/static/logo.png') ? content.avatar_url : '/static/logo.png');
      const avatarUrl = sanitizeUrl(rawAvatar);

      let tags = [];
      if (Array.isArray(content.hashtags)) {
        tags = content.hashtags;
      } else if (content.badge) {
        tags = [content.badge];
      } else {
        tags = ['炙彗社群', '次世代機器人'];
      }
      tags = tags.slice(0, 5);

      let tagsHtml = '';
      if (isEditing) {
        tagsHtml = `
          <div class="header-hashtags-list" data-widget-id="${escapeHtml(widget.id)}">
            ${tags.map((tag, idx) => `
              <span class="header-hashtag-pill is-editing">
                <span class="hashtag-hash">#</span>
                <span class="hashtag-text" contenteditable="true" data-inline-edit="hashtag" data-widget-id="${escapeHtml(widget.id)}" data-tag-index="${idx}" title="點擊自訂標籤文字">${escapeHtml(tag)}</span>
                <button type="button" class="btn-remove-tag" data-widget-id="${escapeHtml(widget.id)}" data-tag-index="${idx}" title="刪除此標籤">&times;</button>
              </span>
            `).join('')}
            ${tags.length < 5 ? `
              <button type="button" class="btn-add-hashtag" data-widget-id="${escapeHtml(widget.id)}" title="新增自訂標籤 (上限 5 個)">
                <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg>
                新增標籤
              </button>
            ` : `
              <span class="hashtag-limit-hint">(已達上限 5 個)</span>
            `}
          </div>
        `;
      } else {
        tagsHtml = `
          <div class="header-hashtags-list">
            ${tags.map((tag) => `
              <span class="header-hashtag-pill">
                <span class="hashtag-hash">#</span>
                <span class="hashtag-text">${escapeHtml(tag)}</span>
              </span>
            `).join('')}
          </div>
        `;
      }

      html = `
        ${controlsHtml}
        <div class="widget-profile-header">
          <div class="header-main-row">
            <div class="header-avatar-wrap">
              <img class="header-avatar-img" src="${escapeHtml(avatarUrl)}" alt="${displayName}" referrerpolicy="no-referrer" onerror="this.onerror=null; this.src='/static/logo.png';" />
            </div>
            <div class="header-info">
              <div class="header-title-row">
                <h1 class="header-name" data-inline-edit="display_name" data-edit-title="點擊直接修改名稱" data-widget-id="${escapeHtml(widget.id)}"${isEditing ? ' title="點擊直接修改名稱"' : ''}>${displayName}</h1>
                ${tagsHtml}
              </div>
              <div class="header-username">@${username}</div>
              <p class="header-bio" data-inline-edit="bio" data-edit-title="點擊直接修改簡介" data-widget-id="${escapeHtml(widget.id)}"${isEditing ? ' title="點擊直接修改簡介"' : ''}>${bio}</p>
            </div>
          </div>
        </div>
      `;
    } else if (type === 'bot_economy') {
      const title = escapeHtml(content.title || '經濟數據');
      const hasEconomyData =
        economyData.has_data !== undefined
          ? Boolean(economyData.has_data)
          : Boolean(
              Number(economyData.balance || 0) > 0 ||
              Number(economyData.daily_streak || 0) > 0 ||
              Number(economyData.total_earned || 0) > 0
            );
      const balance = hasEconomyData ? Number(economyData.balance || 0).toLocaleString() : '0';
      const streak = hasEconomyData ? Number(economyData.daily_streak || 0) : 0;
      const earned = hasEconomyData ? Number(economyData.total_earned || 0).toLocaleString() : '0';
      const fallbackEmptyRank = isBotOwnerProfile() ? '不參與排行' : '暫無排名';
      const rawRank = isBotOwnerProfile()
        ? '不參與排行'
        : (hasEconomyData ? (economyData.gold_rank || '未上榜') : (economyData.gold_rank || fallbackEmptyRank));
      const goldRank = escapeHtml(String(rawRank));

      html = `
        ${dragHandleHtml}
        ${controlsHtml}
        <div class="widget-bot-economy${hasEconomyData ? '' : ' is-empty-economy'}">
          <div class="economy-header">
            <h3 class="economy-title">${title}</h3>
            <span class="economy-tag${hasEconomyData ? '' : ' is-empty'}">${hasEconomyData ? '即時連動' : '尚無紀錄'}</span>
          </div>
          <div class="economy-stats-grid">
            <div class="economy-stat-item">
              <span class="stat-label">金幣餘額</span>
              <span class="stat-val val-gold">${balance}</span>
            </div>
            <div class="economy-stat-item">
              <span class="stat-label">連續簽到</span>
              <span class="stat-val val-streak">${streak}<span class="stat-val-unit">天</span></span>
            </div>
            <div class="economy-stat-item">
              <span class="stat-label">累計收益</span>
              <span class="stat-val val-earn">${earned}</span>
            </div>
            <div class="economy-stat-item">
              <span class="stat-label">金幣排行</span>
              <span class="stat-val val-rank">${goldRank}</span>
            </div>
          </div>
        </div>
      `;
    } else if (type === 'text_card') {
      const rawBody = content.body || '### 歡迎來到我的個人空間\n點此直接編輯內容，支援 **粗體**、*斜體*、清單與 Markdown 語法。';

      if (isEditing) {
        const isEmptyBody = !String(content.body || '').trim();
        html = `
          ${dragHandleHtml}
          ${controlsHtml}
          <div class="widget-text-card is-editing-markdown">
            <div class="markdown-card-topbar" style="padding-left: 36px; padding-right: 120px;">
              <span class="markdown-card-tag">MARKDOWN 即時編輯</span>
            </div>
            <div class="markdown-pane-container">
              <div class="markdown-wysiwyg-editor markdown-body${isEmptyBody ? ' is-empty' : ''}" contenteditable="true" spellcheck="false" role="textbox" aria-multiline="true" aria-label="Markdown 富文本編輯區" data-markdown-input="true" data-widget-id="${escapeHtml(widget.id)}" data-placeholder="在此直接輸入文字或 Markdown 語法...">${renderEditableMarkdownHtml(rawBody)}</div>
            </div>
          </div>
        `;
      } else {
        html = `
          <div class="widget-text-card is-rendered">
            <div class="markdown-body markdown-rendered-content">${renderMarkdown(rawBody)}</div>
          </div>
        `;
      }
    } else if (type === 'divider') {
      const orientation = content.orientation || 'horizontal';
      if (isEditing) {
        html = `
          ${dragHandleHtml}
          ${controlsHtml}
          <div class="widget-divider-container is-editing orientation-${orientation}" data-widget-id="${escapeHtml(widget.id)}" title="短按旋轉 90° (切換水平 / 垂直)">
            <div class="divider-line-bar ${orientation}"></div>
            <span class="divider-orientation-label">短按旋轉 90° (${orientation === 'vertical' ? '垂直' : '水平'})</span>
          </div>
        `;
      } else {
        html = `
          <div class="widget-divider-container is-preview orientation-${orientation}" data-widget-id="${escapeHtml(widget.id)}">
            <div class="divider-line-bar ${orientation}"></div>
          </div>
        `;
      }
    } else if (type === 'social_link') {
      const title = escapeHtml(content.title || '社群連結');

      // 確保 widget.content.links 為真實陣列，並移除預設佔位按鈕
      if (!Array.isArray(content.links)) {
        if (content.url || content.platform) {
          content.links = [
            {
              id: 'legacy-' + String(widget.id),
              platform: content.platform || 'github',
              username: content.title || '前往專屬社群',
              url: content.url || '#',
              style: 'inline',
            },
          ];
          delete content.url;
          delete content.platform;
        } else {
          content.links = [];
        }
      }

      const DEFAULT_PLACEHOLDER_URLS = new Set([
        'https://threads.net',
        'https://spotify.com',
        'https://github.com',
        'https://discord.gg',
        'https://instagram.com',
      ]);
      const DEFAULT_PLACEHOLDER_NAMES = new Set([
        'username',
        'usename',
        'threads_user',
        'github_user',
      ]);

      content.links = content.links.filter((l, idx) => {
        if (!l || typeof l !== 'object') return false;
        if (!l.id) {
          l.id = 'btn-' + Date.now() + '-' + idx;
        }
        const uName = String(l.username || '').trim().toLowerCase();
        const uUrl = String(l.url || '').trim().replace(/\/+$/, '').toLowerCase();
        if (DEFAULT_PLACEHOLDER_NAMES.has(uName) && DEFAULT_PLACEHOLDER_URLS.has(uUrl)) {
          return false;
        }
        return true;
      });

      const links = content.links;

      const buttonsHtml = links.length > 0
        ? links.map((link) => {
            const platform = link.platform || 'custom';
            const rawUName = link.username || '用戶名';
            const displayUName = rawUName.startsWith('@') ? rawUName : '@' + rawUName;
            const linkUrl = sanitizeUrl(link.url || '#');
            const style = link.style || 'inline';
            const usePlatformIcon = Boolean(link.use_platform_icon);
            const safeLinkAvatar = link.avatar_url ? sanitizeUrl(link.avatar_url) : '';
            const avatarUrl = usePlatformIcon || safeLinkAvatar === '#' ? '' : safeLinkAvatar;

            if (style === 'avatar') {
              return `
                <div class="social-btn-wrap" data-link-id="${escapeHtml(link.id)}" data-widget-id="${escapeHtml(widget.id)}" draggable="${isEditing ? 'true' : 'false'}" style="position: relative; display: inline-flex;">
                  <a href="${escapeHtml(linkUrl)}" target="_blank" rel="noopener noreferrer" draggable="false" class="social-btn-item social-btn-avatar platform-${escapeHtml(platform)}" title="${isEditing ? '點擊編輯此連結 (可拖曳排序)' : escapeHtml(platform) + ': ' + escapeHtml(displayUName)}">
                    <div class="social-avatar-circle">
                      ${avatarUrl ? `<img src="${escapeHtml(avatarUrl)}" alt="${escapeHtml(displayUName)}" referrerpolicy="no-referrer" onerror="this.style.display='none'; if(this.nextElementSibling) this.nextElementSibling.style.display='inline-flex';" /><span class="social-avatar-svg" style="display:none;">${getPlatformSvg(platform)}</span>` : `<span class="social-avatar-svg">${getPlatformSvg(platform)}</span>`}
                    </div>
                    <span class="social-avatar-name">${escapeHtml(displayUName)}</span>
                  </a>
                  ${isEditing ? `<button type="button" class="btn-remove-social-btn" data-widget-id="${escapeHtml(widget.id)}" data-link-id="${escapeHtml(link.id)}" title="刪除此按鈕">&times;</button>` : ''}
                </div>
              `;
            } else {
              return `
                <div class="social-btn-wrap" data-link-id="${escapeHtml(link.id)}" data-widget-id="${escapeHtml(widget.id)}" draggable="${isEditing ? 'true' : 'false'}" style="position: relative; display: inline-flex;">
                  <a href="${escapeHtml(linkUrl)}" target="_blank" rel="noopener noreferrer" draggable="false" class="social-btn-item social-btn-inline platform-${escapeHtml(platform)}" title="${isEditing ? '點擊編輯此連結 (可拖曳排序)' : escapeHtml(platform) + ': ' + escapeHtml(displayUName)}">
                    <span class="social-btn-icon">${getPlatformSvg(platform)}</span>
                    <span class="social-btn-username">${escapeHtml(displayUName)}</span>
                  </a>
                  ${isEditing ? `<button type="button" class="btn-remove-social-btn" data-widget-id="${escapeHtml(widget.id)}" data-link-id="${escapeHtml(link.id)}" title="刪除此按鈕">&times;</button>` : ''}
                </div>
              `;
            }
          }).join('')
        : (isEditing
            ? `<div style="font-size: 12.5px; color: var(--muted, #94a3b8); padding: 6px 2px; user-select: none;">尚未新增連結，請點擊右上角「+ 新增連結」</div>`
            : '');

      html = `
        ${dragHandleHtml}
        ${controlsHtml}
        <div class="widget-social-link">
          <div class="social-block-header">
            <h3 class="social-block-title" data-inline-edit="title" data-edit-title="點擊直接修改區塊標題" data-widget-id="${escapeHtml(widget.id)}"${isEditing ? ' title="點擊直接修改區塊標題"' : ''}>${title}</h3>
          </div>
          <div class="social-buttons-container">
            ${buttonsHtml}
          </div>
        </div>
      `;
    } else if (type === 'media_embed') {
      let mediaType = content.media_type || 'image';
      const title = escapeHtml(content.title || '精選視覺展示');
      const caption = escapeHtml(content.caption || (isEditing ? '點擊編輯說明文字' : ''));
      let rawMediaUrl = String(content.media_url || '').trim();
      if (!rawMediaUrl || rawMediaUrl === '/static/logo.png') {
        rawMediaUrl = 'https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?auto=format&fit=crop&w=800&q=80';
      }
      const normalizedUrl = normalizeMediaUrl(rawMediaUrl);
      const mediaUrl = sanitizeUrl(normalizedUrl);
      const fitMode = normalizeFitMode(content.fit_mode);
      const aspectRatio = content.aspect_ratio || '16 / 9';
      const posX = content.pos_x !== undefined ? Number(content.pos_x) : 50;
      const posY = content.pos_y !== undefined ? Number(content.pos_y) : 50;
      const zoom = content.zoom !== undefined ? Number(content.zoom) : 1;
      const showCaption = content.show_caption !== false;

      const isYoutubeUrl = mediaUrl.includes('youtube.com/') || mediaUrl.includes('youtu.be/');
      if (mediaType === 'youtube' || isYoutubeUrl) {
        let videoId = '';
        if (mediaUrl.includes('youtu.be/')) {
          videoId = mediaUrl.split('youtu.be/')[1].split(/[?&]/)[0];
        } else if (mediaUrl.includes('v=')) {
          videoId = mediaUrl.split('v=')[1].split(/[?&]/)[0];
        } else if (mediaUrl.includes('/embed/')) {
          videoId = mediaUrl.split('/embed/')[1].split(/[?&]/)[0];
        } else if (mediaUrl.includes('/shorts/')) {
          videoId = mediaUrl.split('/shorts/')[1].split(/[?&]/)[0];
        } else if (mediaUrl.includes('/live/')) {
          videoId = mediaUrl.split('/live/')[1].split(/[?&]/)[0];
        }
        html = `
          ${dragHandleHtml}
          ${controlsHtml}
          <div class="widget-media-embed" data-aspect-ratio="16 / 9" style="--img-ratio: 16 / 9;">
            <iframe width="100%" height="100%" title="${title || 'YouTube 嵌入影片'}" src="https://www.youtube.com/embed/${normalizeYoutubeId(videoId)}" frameborder="0" allowfullscreen style="border:0; border-radius:18px;"></iframe>
          </div>
        `;
      } else {
        html = `
          ${dragHandleHtml}
          ${controlsHtml}
          <div class="widget-media-embed mode-${fitMode}" data-aspect-ratio="${escapeHtml(aspectRatio)}" style="--img-fit: ${fitMode}; --img-pos: ${posX}% ${posY}%; --img-zoom: ${zoom}; --img-ratio: ${escapeHtml(aspectRatio)};">
            <div class="media-image-holder">
              ${fitMode === 'contain' ? `<div class="media-ambient-blur" style="background-image: url('${escapeHtml(cssUrlValue(mediaUrl))}');"></div>` : ''}
              <img src="${escapeHtml(mediaUrl)}" alt="${title}" class="media-main-img" data-original-src="${escapeHtml(mediaUrl)}" onerror="handleMediaImageError(this);" />
            </div>
            ${showCaption ? `
              <div class="media-caption-overlay">
                <h4 class="media-title" data-inline-edit="title" data-edit-title="點擊直接修改標題" data-widget-id="${escapeHtml(widget.id)}"${isEditing ? ' title="點擊直接修改標題"' : ''}>${title}</h4>
                <p class="media-caption" data-inline-edit="caption" data-edit-title="點擊直接修改說明" data-widget-id="${escapeHtml(widget.id)}"${isEditing ? ' title="點擊直接修改說明"' : ''}>${caption}</p>
              </div>
            ` : ''}
          </div>
        `;
      }
    }

    return html;
  }

  // ==================== 6. GridStack 12 欄網格初始化與卡片尺寸限制 ====================

  // 監聽社群區塊寬度變更（僅在寬度改變時觸發窄版樣式與防抖自適應，嚴格阻斷因高度改變而引發之無限重繪震動）
  const lastObservedWidths = new WeakMap();
  const socialObserver = new ResizeObserver((entries) => {
    if (isGridResizing || isGridDragging) return;
    for (const entry of entries) {
      const el = entry.target;
      if (el && el.classList.contains('widget-social-link')) {
        const curW = Math.round(entry.contentRect.width);
        const prevW = lastObservedWidths.get(el);
        if (prevW === curW) {
          // 僅高度變動，寬度未變：嚴格忽略，阻斷無限重算與畫面震動死循環
          continue;
        }
        lastObservedWidths.set(el, curW);

        if (curW < 290) {
          el.classList.add('is-narrow-social');
        } else {
          el.classList.remove('is-narrow-social');
        }

        const wNode = el.closest('.grid-stack-item');
        const wId = wNode?.getAttribute('gs-id');
        if (wId) {
          debouncedAutoAdjustWidgetHeight(wId);
        }
      }
    }
  });

  function observeSocialBlocks() {
    document.querySelectorAll('.widget-social-link').forEach((el) => {
      socialObserver.observe(el);
    });
  }

  // 精確測量卡片內部真實內容高度（徹底排除 textarea 拉伸後的無效空白區域）
  // 精確測量卡片內部真實內容高度（徹底排除 textarea 拉伸後的無效空白區域）
  function getWidgetActualContentHeight(widget, nodeEl) {
    const contentEl = nodeEl.querySelector('.grid-stack-item-content');
    if (!contentEl) return 0;

    if (widget.type === 'text_card') {
      const isEditingMode = nodeEl.querySelector('.is-editing-markdown');
      if (isEditingMode) {
        const topbar = nodeEl.querySelector('.markdown-card-topbar');
        const topbarH = topbar ? topbar.offsetHeight : 34;
        const editorEl = nodeEl.querySelector('.markdown-wysiwyg-editor, .markdown-textarea-input');

        let textH = 42;
        if (editorEl) {
          // 精準測量文字本身的真實未拉伸高度
          const prevFlex = editorEl.style.flex;
          const prevH = editorEl.style.height;
          const prevMinH = editorEl.style.minHeight;
          editorEl.style.flex = 'none';
          editorEl.style.minHeight = '0px';
          if (editorEl.classList && editorEl.classList.contains('markdown-wysiwyg-editor')) {
            editorEl.style.height = 'auto';
            textH = Math.max(38, editorEl.scrollHeight || editorEl.offsetHeight || 42);
          } else {
            editorEl.style.height = '0px';
            textH = editorEl.scrollHeight;
            const val = editorEl.value || '';
            const trailingNewlines = (val.match(/\n+$/) || [''])[0].length;
            if (trailingNewlines > 0) {
              textH += trailingNewlines * 22;
            }
          }

          editorEl.style.flex = prevFlex;
          editorEl.style.height = prevH;
          editorEl.style.minHeight = prevMinH;
        }
        return topbarH + 5 + textH;
      } else {
        // 預覽效果或訪客實際瀏覽模式：精確測量渲染後 Markdown 的文字總高度 (切除頂部編輯工具列佔據的空間)
        const rendered = nodeEl.querySelector('.markdown-rendered-content');
        if (rendered) {
          let measuredH = 0;
          if (rendered.children && rendered.children.length > 0) {
            const firstChild = rendered.firstElementChild;
            const lastChild = rendered.lastElementChild;
            const rFirst = firstChild.getBoundingClientRect();
            const rLast = lastChild.getBoundingClientRect();
            measuredH = Math.max(0, rLast.bottom - rFirst.top);
          }
          if (!measuredH) {
            const rect = rendered.getBoundingClientRect();
            measuredH = Math.max(rect.height || 0, rendered.scrollHeight || 0, rendered.offsetHeight || 0);
          }
          return Math.max(20, Math.ceil(measuredH));
        }
        return 40;
      }
    }

    if (widget.type === 'social_link') {
      const card = nodeEl.querySelector('.widget-social-link');
      if (!card) return 60;

      const header = card.querySelector('.social-block-header');
      const headerH = header ? header.offsetHeight : 26;

      const btns = card.querySelector('.social-buttons-container');
      let btnsH = 32;
      if (btns) {
        const btnWraps = Array.from(btns.querySelectorAll('.social-btn-wrap, .social-btn-link'));
        if (btnWraps.length > 0) {
          const btnsRect = btns.getBoundingClientRect();
          let maxBottom = 0;
          btnWraps.forEach((bw) => {
            const r = bw.getBoundingClientRect();
            const b = r.bottom - btnsRect.top;
            if (b > maxBottom) maxBottom = b;
          });
          btnsH = Math.max(32, Math.ceil(maxBottom));
        } else {
          btnsH = Math.max(32, btns.scrollHeight || 0);
        }
      }

      const gap = 4;
      return headerH + gap + btnsH;
    }

    if (widget.type === 'profile_header') {
      const headerEl = nodeEl.querySelector('.widget-profile-header');
      return headerEl ? (headerEl.scrollHeight || 0) + 16 : 140;
    }

    if (widget.type === 'bot_economy') {
      const ecoEl = nodeEl.querySelector('.widget-bot-economy');
      return ecoEl ? (ecoEl.scrollHeight || 0) + 16 : 140;
    }

    if (widget.type === 'media_embed') {
      const mediaEl = nodeEl.querySelector('.widget-media-embed');
      return mediaEl ? (mediaEl.scrollHeight || 0) + 16 : 140;
    }

    return contentEl.scrollHeight || 0;
  }

  const adjustingWidgets = new Set();
  const adjustHeightTimers = {};

  function debouncedAutoAdjustWidgetHeight(widgetId, isManualResize = false) {
    if (adjustHeightTimers[widgetId]) {
      clearTimeout(adjustHeightTimers[widgetId]);
    }
    adjustHeightTimers[widgetId] = setTimeout(() => {
      delete adjustHeightTimers[widgetId];
      const changed = autoAdjustWidgetHeight(widgetId, isManualResize, !isManualResize);
      if (changed) {
        compactWidgetsWithDividerBounds();
        syncWidgetCoordinatesFromGrid();
        updateGlassSections();
      }
    }, 40);
  }

  function autoAdjustWidgetHeight(widgetId, isManualResize = false, allowShrinkInEdit = false) {
    if (!gridInstance || adjustingWidgets.has(widgetId) || isMobileViewport()) return false;
    const widget = widgets.find((w) => w.id === widgetId);
    if (!widget || !isAutoHeightCard(widget)) {
      return false; // 核心約束：僅支援自適應高度之卡片 (text_card 與 social_link) 改變高度
    }

    const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${widgetId}"]`);
    if (!nodeEl) return false;
    const contentEl = nodeEl.querySelector('.grid-stack-item-content');
    if (!contentEl) return false;

    const cellHeight = GRID_CELL_HEIGHT;
    const limits = getWidgetSizeLimits(widget.type);
    const actualPx = getWidgetActualContentHeight(widget, nodeEl);
    if (!Number.isFinite(actualPx)) return false; // 防護：量測失敗時不改動高度，避免 widget.h 變成 NaN

    // 核心計算：
    // 工具列已抽離為獨立懸浮元件，編輯與預覽模式下均可依真實內容最小收縮至 24px 精細網格下限 limits.minH
    const effectiveMinH = limits.minH;

    // 安全邊距緩衝：
    // 編輯模式下緊縮包覆實際內容並避免裁切圓角框；
    // 預覽與瀏覽模式下保持 18px (社群) / 14px (Markdown) 緊湊貼合
    const safetyBuffer = isEditing ? (widget.type === 'social_link' ? 30 : 32) : (widget.type === 'social_link' ? 18 : 14);
    const requiredH = Math.min(limits.maxH, Math.max(effectiveMinH, Math.ceil((actualPx + safetyBuffer) / cellHeight)));
    const currentH = Number(nodeEl.getAttribute('gs-h')) || widget.h || effectiveMinH;

    nodeEl.setAttribute('gs-min-h', String(effectiveMinH));

    let targetH = currentH;
    if (isManualResize) {
      targetH = currentH < requiredH ? requiredH : currentH;
    } else {
      if (isEditing && widget.type !== 'social_link' && !allowShrinkInEdit) {
        // 核心修復：在編輯打字時，只有在內容真正溢出當前卡片高度 (requiredH > currentH) 時才長高！
        targetH = requiredH > currentH ? requiredH : currentH;
      } else {
        // 頁面初始化、切換模式、預覽與實際瀏覽：精確收縮至實際內容高度 (requiredH)，杜絕卡片下方無效留白
        targetH = Math.max(effectiveMinH, requiredH);
      }
    }

    if (currentH !== targetH) {
      adjustingWidgets.add(widgetId);
      try {
        const wasStatic = !!(gridInstance.opts && gridInstance.opts.staticGrid);
        if (wasStatic) {
          gridInstance.setStatic(false);
        }
        widget.h = targetH;
        nodeEl.setAttribute('gs-h', String(targetH));
        nodeEl.setAttribute('gs-min-h', String(effectiveMinH));
        gridInstance.update(nodeEl, { h: targetH, minH: effectiveMinH });
        if (wasStatic) {
          gridInstance.setStatic(true);
        }
        return true;
      } catch (err) {
        console.warn('GridStack update height warning:', err);
        return false;
      } finally {
        adjustingWidgets.delete(widgetId);
      }
    }
    return false;
  }

  function checkMarkdownCardsAutoHeight(allowShrinkInEdit = true) {
    if (isMobileViewport()) return false;
    let anyChanged = false;
    widgets.forEach((w) => {
      if (isAutoHeightCard(w)) {
        const changed = autoAdjustWidgetHeight(w.id, false, allowShrinkInEdit);
        if (changed) anyChanged = true;
      }
    });
    if (anyChanged) {
      compactWidgetsWithDividerBounds();
      syncWidgetCoordinatesFromGrid();
      updateGlassSections();
    }
    return anyChanged;
  }

  function initGrid() {
    const gridEl = document.getElementById('profile-grid');
    if (!gridEl) return;

    migrateLegacyGridUnits(themeConfig, widgets);
    healMobileCorruptedLayout();
    snapshotDesktopGeometry();
    sortWidgetsForMobileOrder();

    gridEl.innerHTML = '';

    gridInstance = GridStack.init(
      {
        column: 12,
        cellHeight: GRID_CELL_HEIGHT,
        margin: 0,
        animate: true,
        float: true,
        staticGrid: !isOwner,
        minRow: 8,
        draggable: {
          cancel: 'input, textarea, button, select, option, [contenteditable="true"], [data-inline-edit], .card-controls, .card-control-btn, .social-btn-item, .social-btn-wrap, .btn-remove-social-btn, .btn-sub-action, .btn-scissor-split, .markdown-quick-toolbar, .md-tool-btn, .markdown-textarea-input, .markdown-wysiwyg-editor, .md-view-btn, .social-md-textarea, .social-md-preview-pane, .social-md-mode-btn, .btn-toggle-social-md',
        },
      },
      gridEl
    );

    widgets.forEach((w) => {
      const limits = getWidgetSizeLimits(w.type);
      const isHeader = w.type === 'profile_header';
      if (isHeader) {
        w.y = 0; // 永久置頂第一列
      }

      const nodeEl = document.createElement('div');
      nodeEl.className = 'grid-stack-item' + (w.type === 'divider' ? ' item-type-divider' : '');
      nodeEl.setAttribute('gs-id', w.id);
      nodeEl.setAttribute('data-widget-type', w.type);
      nodeEl.setAttribute('gs-x', String(w.x !== undefined ? w.x : 0));
      nodeEl.setAttribute('gs-y', String(isHeader ? 0 : (w.y !== undefined ? w.y : 0)));
      nodeEl.setAttribute('gs-w', String(w.w !== undefined ? w.w : 4));
      nodeEl.setAttribute('gs-h', String(w.h !== undefined ? w.h : 8));

      nodeEl.setAttribute('gs-min-w', String(limits.minW));
      nodeEl.setAttribute('gs-max-w', String(limits.maxW));
      nodeEl.setAttribute('gs-min-h', String(limits.minH));
      nodeEl.setAttribute('gs-max-h', String(limits.maxH));
      if (isHeader) {
        nodeEl.setAttribute('gs-no-move', 'true'); // 核心修復：永久置頂，只能縮放禁止移位
      }

      const contentEl = document.createElement('div');
      contentEl.className = 'grid-stack-item-content';
      contentEl.setAttribute('data-widget-type', w.type);
      contentEl.innerHTML = renderCardInnerHtml(w);
      nodeEl.appendChild(contentEl);

      gridInstance.addWidget(nodeEl, {
        id: w.id,
        x: w.x,
        y: isHeader ? 0 : w.y,
        w: w.w,
        h: w.h,
        minW: limits.minW,
        maxW: limits.maxW,
        minH: limits.minH,
        maxH: limits.maxH,
        noMove: isHeader, // 核心修復：只能縮放
        autoPosition: false,
      });
    });

    let dragStartPositions = new Map();
    let draggedNodeId = null;

    if (gridInstance.engine && typeof gridInstance.engine.moveNode === 'function') {
      const origMoveNode = gridInstance.engine.moveNode.bind(gridInstance.engine);
      gridInstance.engine.moveNode = function (node, o) {
        if (isGridDragging && node && draggedNodeId && String(node.id) === String(draggedNodeId) && o) {
          const origA = dragStartPositions.get(String(node.id));
          if (origA) {
            // 1. 每次拖曳判定前，先將所有非拖曳卡片還原至拖曳前的原始座標，徹底杜絕往下拖曳時下方卡片被不斷往下累加推擠 (雪球效應)
            this.nodes.forEach((n) => {
              if (n === node) return;
              const orig = dragStartPositions.get(String(n.id));
              if (orig && (n.x !== orig.x || n.y !== orig.y)) {
                n.x = orig.x;
                n.y = orig.y;
                n._dirty = true;
                if (n.el) {
                  n.el.setAttribute('gs-x', String(orig.x));
                  n.el.setAttribute('gs-y', String(orig.y));
                }
              }
            });

            const ax = o.x !== undefined ? o.x : node.x;
            const aw = o.w !== undefined ? o.w : node.w;
            const ah = o.h !== undefined ? o.h : node.h;
            let targetY = o.y !== undefined ? o.y : node.y;

            // 防止拖入名片卡 (profile_header) 所在的置頂列
            const headerNode = this.nodes.find((n) => {
              const wObj = widgets.find((w) => String(w.id) === String(n.id));
              return wObj && wObj.type === 'profile_header';
            });
            const minTopY = headerNode ? (Number(headerNode.h) || 8) : 0;
            if (targetY < minTopY) targetY = minTopY;

            // 2. 針對目標欄位同欄卡片進行中線交換判定，杜絕往下拖曳不斷推擠下方卡片或剛移動時其他卡片自動亂跳
            if (targetY > origA.y) {
              const colBelowNodes = this.nodes
                .filter((n) => {
                  if (n === node || n === headerNode) return false;
                  const orig = dragStartPositions.get(String(n.id));
                  if (!orig) return false;
                  const overlapX = orig.x < ax + aw && ax < orig.x + orig.w;
                  return overlapX && orig.y >= origA.y + origA.h;
                })
                .sort((m, n) => {
                  const om = dragStartPositions.get(String(m.id));
                  const on = dragStartPositions.get(String(n.id));
                  return (om ? om.y : 0) - (on ? on.y : 0);
                });

              for (let i = 0; i < colBelowNodes.length; i++) {
                const bNode = colBelowNodes[i];
                const origB = dragStartPositions.get(String(bNode.id));
                if (!origB) continue;
                const bMid = origB.y + Math.max(1, Math.floor(origB.h / 2));
                if (targetY + ah > origB.y) {
                  if (targetY + ah <= bMid) {
                    // 尚未越過 B 的中線：禁止把 B 往下推，將拖曳卡片停在 B 上緣
                    targetY = Math.max(minTopY, origB.y - ah);
                    break;
                  } else {
                    // 已越過 B 的中線：將 B 往上移補位，並確保拖曳卡片位於 B 新位置下方而不重疊
                    const shiftedY = Math.max(minTopY, origB.y - ah);
                    bNode.y = shiftedY;
                    bNode._dirty = true;
                    if (bNode.el) {
                      bNode.el.setAttribute('gs-y', String(shiftedY));
                    }
                    if (targetY < shiftedY + origB.h) {
                      targetY = shiftedY + origB.h;
                    }
                  }
                }
              }
            } else if (targetY < origA.y) {
              const colAboveNodes = this.nodes
                .filter((n) => {
                  if (n === node || n === headerNode) return false;
                  const orig = dragStartPositions.get(String(n.id));
                  if (!orig) return false;
                  const overlapX = orig.x < ax + aw && ax < orig.x + orig.w;
                  return overlapX && orig.y + orig.h <= origA.y;
                })
                .sort((m, n) => {
                  const om = dragStartPositions.get(String(m.id));
                  const on = dragStartPositions.get(String(n.id));
                  return (on ? on.y : 0) - (om ? om.y : 0);
                });

              for (let i = 0; i < colAboveNodes.length; i++) {
                const bNode = colAboveNodes[i];
                const origB = dragStartPositions.get(String(bNode.id));
                if (!origB) continue;
                const bMid = origB.y + Math.floor(origB.h / 2);
                if (targetY < origB.y + origB.h) {
                  if (targetY > bMid) {
                    targetY = origB.y + origB.h;
                    break;
                  } else {
                    const shiftedY = origB.y + ah;
                    bNode.y = shiftedY;
                    bNode._dirty = true;
                    if (bNode.el) {
                      bNode.el.setAttribute('gs-y', String(shiftedY));
                    }
                    if (targetY + ah > shiftedY) {
                      targetY = Math.max(minTopY, shiftedY - ah);
                    }
                  }
                }
              }
            }
            o.y = targetY;
          }
        }
        return origMoveNode(node, o);
      };
    }

    gridInstance.on('change', function (event, items) {
      if (isMobileViewport() || !items) return;
      items.forEach((item) => {
        const id = item.id;
        const target = widgets.find((w) => w.id === id);
        if (target) {
          if (target.type === 'profile_header') {
            target.y = 0;
            item.y = 0;
          } else {
            target.y = item.y;
          }
          target.x = item.x;
          target.w = item.w;
          target.h = item.h;
        }
      });
      // 核心防護：拖曳進行中嚴禁執行耗時之全畫布 DOM 銷毀與背板重繪，徹底解決移動卡片時網頁卡頓無回應問題！
      if (!isGridDragging && !isGridResizing) {
        debouncedUpdateGlassSections();
      }
    });

    gridInstance.on('dragstart', function (event, el) {
      isGridDragging = true;
      if (gridEl) gridEl.classList.add('is-manipulating-grid');
      draggedNodeId = el ? el.getAttribute('gs-id') : null;
      dragStartPositions.clear();
      if (gridInstance && gridInstance.engine && Array.isArray(gridInstance.engine.nodes)) {
        gridInstance.engine.nodes.forEach((n) => {
          dragStartPositions.set(String(n.id), {
            x: Number(n.x) || 0,
            y: Number(n.y) || 0,
            w: Number(n.w) || 1,
            h: Number(n.h) || 8,
          });
        });
      }
      // 僅清除被拖曳卡片自身的 transform，禁止清除其他卡片的區塊間距位移，避免移動卡片時其他卡片自動往上跳動
      if (el) {
        el.style.transform = '';
      }
    });

    gridInstance.on('resizestart', function (event, el) {
      isGridResizing = true;
      if (gridEl) gridEl.classList.add('is-manipulating-grid');
      if (el) {
        el.style.transform = '';
      }
    });

    // 手動縮放結束：同步座標、補正最小高度防裁切，並執行上下區塊自動吸附 (分隔線除外)
    gridInstance.on('resizestop', function (event, el) {
      isGridResizing = false;
      if (gridEl) gridEl.classList.remove('is-manipulating-grid');
      syncWidgetCoordinatesFromGrid();
      if (el) {
        const id = el.getAttribute('gs-id');
        const target = widgets.find((w) => w.id === id);
        if (target && isMarkdownCard(target)) {
          debouncedAutoAdjustWidgetHeight(id, true);
        }
      }
      compactWidgetsWithDividerBounds(true);
      syncWidgetCoordinatesFromGrid();
      updateGlassSections();
      markUnsavedState();
      pushHistory();
    });

    gridInstance.on('dragstop', function () {
      isGridDragging = false;
      if (gridEl) gridEl.classList.remove('is-manipulating-grid');
      draggedNodeId = null;
      dragStartPositions.clear();
      syncWidgetCoordinatesFromGrid();
      compactWidgetsWithDividerBounds(true);
      syncWidgetCoordinatesFromGrid();
      updateGlassSections();
      observeSocialBlocks();
      markUnsavedState();
      pushHistory();
    });

    ['added', 'removed'].forEach((evName) => {
      gridInstance.on(evName, function () {
        syncWidgetCoordinatesFromGrid();
        compactWidgetsWithDividerBounds(true);
        syncWidgetCoordinatesFromGrid();
        updateGlassSections();
        observeSocialBlocks();
      });
    });

    applyModeState(isEditing);
    setTimeout(() => {
      checkMarkdownCardsAutoHeight();
      compactWidgetsWithDividerBounds(true);
      syncWidgetCoordinatesFromGrid();
      updateGlassSections();
      observeSocialBlocks();
    }, 60);
  }

  function refreshCardContent(widgetId) {
    const widget = widgets.find((w) => w.id === widgetId);
    if (!widget) return;

    const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${widgetId}"]`);
    if (nodeEl) {
      const contentEl = nodeEl.querySelector('.grid-stack-item-content');
      if (contentEl) {
        contentEl.innerHTML = renderCardInnerHtml(widget);
      }
    }
    updateInlineEditableState();
    observeSocialBlocks();
    if (isMarkdownCard(widget)) {
      debouncedAutoAdjustWidgetHeight(widgetId);
    }
  }

  // ==================== 7. 文字直接點擊編輯 (Inline Editable) ====================

  function updateInlineEditableState() {
    const editableEls = document.querySelectorAll('[data-inline-edit]');
    editableEls.forEach((el) => {
      if (isEditing) {
        el.setAttribute('contenteditable', 'true');
        el.setAttribute('spellcheck', 'false');
        const editTitle = el.getAttribute('data-edit-title');
        if (editTitle) {
          el.setAttribute('title', editTitle);
        }
      } else {
        el.removeAttribute('contenteditable');
        el.removeAttribute('title');
      }
    });
  }

  function setupInlineEditListeners() {
    const gridEl = document.getElementById('profile-grid');
    if (!gridEl) return;

    // 1. 攔截 pointerdown、mousedown 與 touchstart 冒泡，防止 GridStack 拖曳機制搶奪文字編輯與工具列點擊
    //    手機端關鍵：GridStack 觸控外掛會在卡片內容的 touchstart 呼叫 preventDefault()，
    //    導致富文本編輯區點了無法取得焦點、叫不出鍵盤，因此必須於捕獲階段先行攔截 touchstart。
    const inlineEditExcludeSelector = [
      '[data-inline-edit]',
      '.header-hashtags-list',
      '.btn-add-hashtag',
      '.btn-remove-tag',
      '.social-btn-item',
      '.btn-remove-social-btn',
      '.btn-sub-action',
      '.btn-scissor-split',
      '.markdown-card-topbar',
      '.markdown-quick-toolbar-wrap',
      '.markdown-quick-toolbar',
      '.md-tool-btn',
      '.md-tool-group',
      '.markdown-textarea-input',
      '.markdown-wysiwyg-editor',
      '.md-view-btn',
      '.social-markdown-wrapper',
      '.social-md-textarea',
      '.social-md-preview-pane',
      '.social-md-mode-btn',
      '.btn-toggle-social-md',
      '.card-controls',
    ].join(', ');

    const stopGridDragForEditableTarget = function (e) {
      if (!isEditing || !e.target || typeof e.target.closest !== 'function') return;
      if (e.target.closest(inlineEditExcludeSelector)) {
        e.stopPropagation();
      }
    };

    gridEl.addEventListener('pointerdown', stopGridDragForEditableTarget, true);
    gridEl.addEventListener('mousedown', stopGridDragForEditableTarget, true);
    // 刻意不呼叫 preventDefault，保留瀏覽器原生點擊定位游標與叫出虛擬鍵盤
    gridEl.addEventListener('touchstart', stopGridDragForEditableTarget, { capture: true, passive: true });

    // 2. 點擊直接獲得焦點與輸入游標
    gridEl.addEventListener(
      'click',
      function (e) {
        const editable = e.target.closest('[data-inline-edit]');
        if (editable && isEditing) {
          e.stopPropagation();
          editable.focus();
          return;
        }
        // 手機瀏覽器保險：輕觸富文本編輯區卻未取得焦點時，主動聚焦（已聚焦則保留原生游標位置）
        const wysiwygEl = e.target.closest('.markdown-wysiwyg-editor');
        if (wysiwygEl && isEditing && document.activeElement !== wysiwygEl && !wysiwygEl.contains(document.activeElement)) {
          wysiwygEl.focus();
        }
      },
      true
    );

    // 3. 預覽模式或訪客模式下，點擊社群卡片背景直達外部連結
    gridEl.addEventListener('click', function (e) {
      if (!isEditing) {
        const card = e.target.closest('.widget-social-link');
        if (card && !e.target.closest('.card-control-btn') && !e.target.closest('.social-arrow-indicator')) {
          const url = card.getAttribute('data-url');
          if (url && url !== '#' && url !== 'https://') {
            window.open(url, '_blank', 'noopener,noreferrer');
          }
        }
      }
    });

    // 4. 失焦即時更新資料模型 (widget.content)
    gridEl.addEventListener('blur', function (e) {
      const target = e.target;
      if (!target || !target.hasAttribute('data-inline-edit')) return;

      const field = target.getAttribute('data-inline-edit');
      const widgetId = target.getAttribute('data-widget-id');
      const newText = target.innerText.trim();

      const widget = widgets.find((w) => w.id === widgetId);
      if (!widget) return;

      if (!widget.content) widget.content = {};
      widget.content[field] = newText;

      if (widget.type === 'profile_header') {
        if (field === 'display_name') profileData.display_name = newText;
        if (field === 'bio') profileData.bio = newText;
        if (field === 'hashtag') {
          const tagIdx = parseInt(target.getAttribute('data-tag-index'), 10);
          if (!Array.isArray(widget.content.hashtags)) {
            widget.content.hashtags = ['炙彗社群', '次世代機器人'];
          }
          let cleanTag = newText.replace(/^#+/, '').trim();
          if (!cleanTag) cleanTag = '標籤';
          if (cleanTag.length > 40) cleanTag = cleanTag.slice(0, 40);
          widget.content.hashtags[tagIdx] = cleanTag;
          target.innerText = cleanTag;
        }
      }
      markUnsavedState();
      pushHistory();
    }, true);

    // 5. 單行標題與標籤按 Enter 自動完成編輯 (IME 組字安全)
    gridEl.addEventListener('keydown', function (e) {
      const target = e.target;
      if (!target || !target.hasAttribute('data-inline-edit')) return;

      const field = target.getAttribute('data-inline-edit');
      if (field === 'display_name' || field === 'badge' || field === 'title' || field === 'platform' || field === 'hashtag') {
        if (e.key === 'Enter') {
          if (e.isComposing || e.keyCode === 229) return;
          e.preventDefault();
          target.blur();
        }
      }
    });
  }

  // ==================== 8. 「編輯模式 / 預覽效果」分段切換器邏輯 ====================

  function setViewMode(mode) {
    applyModeState(mode === 'edit');
  }

  function applyModeState(editState) {
    try {
      isEditing = !!editState;
      const gridEl = document.getElementById('profile-grid');
      const editorBar = document.getElementById('editor-bar');
      const btnEdit = document.getElementById('btn-mode-edit');
      const btnPreview = document.getElementById('btn-mode-preview');
      const statusPill = document.getElementById('status-pill-text');
      const statusLabel = document.getElementById('status-label');

      // 注意：切換模式期間保持 gridInstance 可寫 (staticGrid = false)，
      // 確保卡片內容重繪、高度自適應與緊湊吸附 (compaction) 順暢完成，最後再設定 static
      if (gridInstance) {
        try {
          gridInstance.setStatic(false);
        } catch (gsErr) {
          console.warn('GridStack setStatic warning:', gsErr);
        }
      }

      if (document.body) {
        document.body.classList.toggle('is-editing', isEditing);
      }
      const actionBtnTour = document.getElementById('action-btn-tour');
      if (actionBtnTour) {
        actionBtnTour.style.display = isEditing ? 'inline-flex' : 'none';
      }

      if (isEditing) {
        // 1. 切換至「編輯模式」
        if (gridEl) gridEl.classList.add('is-editing');
        if (editorBar) editorBar.classList.remove('editor-bar-preview');

        if (btnEdit) btnEdit.classList.add('active');
        if (btnPreview) btnPreview.classList.remove('active');

        // 狀態欄呈現「編輯中...」或未儲存變更提示
        if (statusPill) {
          statusPill.className = 'dev-status-pill status-editing' + (hasUnsavedChanges ? ' is-unsaved' : '');
        }
        if (statusLabel) {
          statusLabel.textContent = hasUnsavedChanges ? '編輯中 · 尚未儲存' : '編輯中...';
        }
      } else {
        // 2. 切換至「預覽效果」
        hideFloatingMdToolbar();
        if (gridEl) {
          gridEl.classList.remove('is-editing');
          gridEl.classList.remove('drag-target-active');
        }
        document.querySelectorAll('.drag-target-active').forEach((el) => {
          el.classList.remove('drag-target-active');
        });
        if (editorBar) editorBar.classList.add('editor-bar-preview');

        if (btnEdit) btnEdit.classList.remove('active');
        if (btnPreview) btnPreview.classList.add('active');

        // 狀態欄呈現「正在預覽...」
        if (statusPill) {
          statusPill.className = 'dev-status-pill status-previewing' + (hasUnsavedChanges ? ' is-unsaved' : '');
        }
        if (statusLabel) {
          statusLabel.textContent = hasUnsavedChanges ? '正在預覽 (有未儲存變更)' : '正在預覽...';
        }
      }

      // 切換模式前，先將當前正在編輯之編輯區內容即時同步至資料模型
      document.querySelectorAll('.markdown-wysiwyg-editor, .markdown-textarea-input').forEach((ed) => {
        const wId = ed.getAttribute('data-widget-id');
        const target = widgets.find((w) => w.id === wId);
        if (target) {
          if (!target.content) target.content = {};
          target.content.body = getMarkdownInputValue(ed);
        }
      });

      // 重新渲染卡片內部內容，使 Markdown 與分隔線在預覽與編輯間流暢切換
      widgets.forEach((w) => {
        try {
          refreshCardContent(w.id);
        } catch (cardErr) {
          console.error('Error refreshing card:', w.id, cardErr);
        }
      });

      // 模式切換收尾：高度自適應計算、格網向上緊湊吸附、玻璃背板更新與 staticGrid 鎖定
      const finalizeModeSwitch = () => {
        if (isEditing) {
          try {
            checkMarkdownCardsAutoHeight();
          } catch (err) {
            console.error('checkMarkdownCardsAutoHeight error:', err);
          }
          try {
            compactWidgetsWithDividerBounds(true);
          } catch (err) {
            console.error('compactWidgetsWithDividerBounds error:', err);
          }
        }
        try {
          syncWidgetCoordinatesFromGrid();
        } catch (err) {
          console.error('syncWidgetCoordinatesFromGrid error:', err);
        }
        try {
          updateInlineEditableState();
        } catch (err) {
          console.error('updateInlineEditableState error:', err);
        }
        try {
          applyThemeStyles();
        } catch (err) {
          console.error('applyThemeStyles error:', err);
        }
        try {
          updateGlassSections();
        } catch (err) {
          console.error('updateGlassSections error:', err);
        }
        if (gridInstance) {
          try {
            gridInstance.setStatic(!isEditing);
          } catch (gsErr) {
            console.warn('GridStack setStatic warning:', gsErr);
          }
        }
      };

      finalizeModeSwitch();
      requestAnimationFrame(() => {
        finalizeModeSwitch();
      });
      setTimeout(() => {
        finalizeModeSwitch();
      }, 60);

    } catch (e) {
      console.error('Fatal error in applyModeState:', e);
    }
  }

  // ==================== 9. 彈窗編輯 (社群按鈕 / 媒體設定) ====================

  function detectSocialLinkInfo(rawUrl) {
    if (!rawUrl || typeof rawUrl !== 'string') {
      return { platform: 'custom', username: '', avatar_url: '' };
    }

    const trimmed = rawUrl.trim();
    let urlObj = null;
    try {
      urlObj = new URL(trimmed.startsWith('http://') || trimmed.startsWith('https://') ? trimmed : 'https://' + trimmed);
    } catch (e) {
      return { platform: 'custom', username: '', avatar_url: '' };
    }

    const host = urlObj.hostname.toLowerCase().replace(/^www\./, '');
    const pathname = urlObj.pathname;
    const pathParts = pathname.split('/').filter(Boolean);

    // 系統保留字過濾（避免將 login, settings 等當作用戶名）
    const SYSTEM_WORDS = new Set(['login', 'signin', 'register', 'signup', 'explore', 'settings', 'about', 'help', 'features', 'home', 'watch', 'search', 'terms', 'privacy', 'blog', 'support', 'status']);

    // 1. GitHub
    if (host === 'github.com') {
      let u = pathParts[0] || '';
      if (u.startsWith('@')) u = u.slice(1);
      if (SYSTEM_WORDS.has(u.toLowerCase())) u = '';
      return {
        platform: 'github',
        username: u,
        avatar_url: u ? `https://github.com/${u}.png` : '',
      };
    }

    // 2. Threads (threads.net or threads.com)
    if (host === 'threads.net' || host === 'threads.com') {
      let u = pathParts[0] || '';
      if (u.startsWith('@')) u = u.slice(1);
      if (SYSTEM_WORDS.has(u.toLowerCase())) u = '';
      return {
        platform: 'threads',
        username: u,
        avatar_url: u ? `https://unavatar.io/threads/${u}` : '',
      };
    }

    // 3. X / Twitter
    if (host === 'x.com' || host === 'twitter.com') {
      let u = pathParts[0] || '';
      if (u.startsWith('@')) u = u.slice(1);
      if (SYSTEM_WORDS.has(u.toLowerCase())) u = '';
      return {
        platform: 'twitter',
        username: u,
        avatar_url: u ? `https://unavatar.io/x/${u}` : '',
      };
    }

    // 4. Instagram
    if (host === 'instagram.com') {
      let u = pathParts[0] || '';
      if (u.startsWith('@')) u = u.slice(1);
      if (SYSTEM_WORDS.has(u.toLowerCase())) u = '';
      return {
        platform: 'instagram',
        username: u,
        avatar_url: u ? `https://unavatar.io/instagram/${u}` : '',
      };
    }

    // 5. YouTube
    if (host === 'youtube.com' || host === 'youtu.be') {
      let u = '';
      if (pathParts[0]?.startsWith('@')) {
        u = pathParts[0].slice(1);
      } else if (pathParts[0] === 'c' || pathParts[0] === 'channel' || pathParts[0] === 'user') {
        u = pathParts[1] || '';
      }
      if (u.startsWith('@')) u = u.slice(1);
      if (SYSTEM_WORDS.has(u.toLowerCase())) u = '';
      return {
        platform: 'youtube',
        username: u,
        avatar_url: u ? `https://unavatar.io/youtube/${u}` : '',
      };
    }

    // 6. Twitch
    if (host === 'twitch.tv') {
      let u = pathParts[0] || '';
      if (u.startsWith('@')) u = u.slice(1);
      if (SYSTEM_WORDS.has(u.toLowerCase())) u = '';
      return {
        platform: 'twitch',
        username: u,
        avatar_url: u ? `https://unavatar.io/twitch/${u}` : '',
      };
    }

    // 7. Spotify
    if (host === 'spotify.com' || host === 'open.spotify.com') {
      let u = '';
      if (pathParts[0] === 'user' || pathParts[0] === 'artist') {
        u = pathParts[1] || '';
      }
      return {
        platform: 'spotify',
        username: u,
        avatar_url: '',
      };
    }

    // 8. Discord
    if (host === 'discord.gg' || host === 'discord.com') {
      let u = '';
      if (pathParts[0] === 'invite' && pathParts[1]) {
        u = pathParts[1];
      } else if (pathParts[0] === 'users' && pathParts[1]) {
        u = pathParts[1];
      } else if (host === 'discord.gg' && pathParts[0]) {
        u = pathParts[0];
      }
      return {
        platform: 'discord',
        username: u,
        avatar_url: '',
      };
    }

    // 9. Steam
    if (host === 'steamcommunity.com') {
      let u = '';
      if ((pathParts[0] === 'id' || pathParts[0] === 'profiles') && pathParts[1]) {
        u = pathParts[1];
      }
      return {
        platform: 'steam',
        username: u,
        avatar_url: '',
      };
    }

    // 10. General Website / Custom
    return {
      platform: 'custom',
      username: '',
      avatar_url: '',
    };
  }

  function openSocialButtonModal(widgetId, linkId = null) {
    const widget = widgets.find((w) => w.id === widgetId);
    if (!widget) return;

    editingCardId = widgetId;
    editingSocialLinkId = linkId;

    const container = document.getElementById('edit-card-form-container');
    const titleEl = document.getElementById('edit-card-modal-title');
    if (!container) return;

    if (!widget.content) widget.content = {};
    if (!Array.isArray(widget.content.links)) widget.content.links = [];

    let targetLink = null;
    if (linkId) {
      targetLink = widget.content.links.find((l) => String(l.id) === String(linkId));
      if (!targetLink) {
        editingSocialLinkId = null;
      }
    }

    const isEditMode = Boolean(targetLink);
    if (titleEl) {
      titleEl.textContent = isEditMode ? '編輯社群連結' : '新增社群連結';
    }

    const curUrl = targetLink ? (targetLink.url || '') : '';
    const curStyle = targetLink ? (targetLink.style || 'inline') : 'inline';
    const curPlatform = targetLink ? (targetLink.platform || 'auto') : 'auto';
    const curUsername = targetLink ? (targetLink.username || '') : '';
    const curAvatar = targetLink ? (targetLink.avatar_url || '') : '';
    const curUsePlatformIcon = Boolean(targetLink ? targetLink.use_platform_icon : false);

    container.innerHTML = `
      <div class="form-group">
        <label class="form-label" for="edit-link-url">連結網址 (URL) <span style="color: var(--danger, #f87171);">*</span></label>
        <input type="url" class="form-input" id="edit-link-url" autocomplete="off" value="${escapeHtml(curUrl)}" placeholder="貼上網址，例如 https://github.com/yourname" autofocus />
        <span class="modal-description" style="font-size: 11px; margin-top: 4px; display: block; color: var(--muted, #94a3b8);">
          支援自動偵測平台、用戶名稱與頭像
        </span>
      </div>

      <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 14px;">
        <div class="form-group">
          <label class="form-label" for="edit-link-style">外觀樣式</label>
          <select class="form-select" id="edit-link-style">
            <option value="inline" ${curStyle !== 'avatar' ? 'selected' : ''}>精簡</option>
            <option value="avatar" ${curStyle === 'avatar' ? 'selected' : ''}>頭像</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label" for="edit-link-platform">社群平台 <span style="color: var(--muted, #94a3b8); font-weight: normal;">(非必填)</span></label>
          <select class="form-select" id="edit-link-platform">
            <option value="auto" ${(!curPlatform || curPlatform === 'auto') ? 'selected' : ''}>自動偵測</option>
            <option value="threads" ${curPlatform === 'threads' ? 'selected' : ''}>Threads</option>
            <option value="spotify" ${curPlatform === 'spotify' ? 'selected' : ''}>Spotify</option>
            <option value="github" ${curPlatform === 'github' ? 'selected' : ''}>GitHub</option>
            <option value="youtube" ${curPlatform === 'youtube' ? 'selected' : ''}>YouTube</option>
            <option value="twitter" ${curPlatform === 'twitter' ? 'selected' : ''}>X / Twitter</option>
            <option value="instagram" ${curPlatform === 'instagram' ? 'selected' : ''}>Instagram</option>
            <option value="discord" ${curPlatform === 'discord' ? 'selected' : ''}>Discord</option>
            <option value="twitch" ${curPlatform === 'twitch' ? 'selected' : ''}>Twitch</option>
            <option value="steam" ${curPlatform === 'steam' ? 'selected' : ''}>Steam</option>
            <option value="custom" ${curPlatform === 'custom' ? 'selected' : ''}>官方網站 / 自訂</option>
          </select>
        </div>
      </div>

      <div class="form-group" style="margin-top: 14px;">
        <label class="form-label" for="edit-link-username">用戶名 / 顯示名稱 <span style="color: var(--muted, #94a3b8); font-weight: normal;">(非必填)</span></label>
        <input type="text" class="form-input" id="edit-link-username" autocomplete="off" value="${escapeHtml(curUsername)}" placeholder="留空將自動偵測並帶入用戶名" />
      </div>

      <div class="form-group" id="edit-link-avatar-wrap" style="margin-top: 14px; ${curStyle === 'avatar' ? '' : 'display: none;'}">
        <label class="form-label" for="edit-link-avatar-url">頭像網址 <span style="color: var(--muted, #94a3b8); font-weight: normal;">(若未設定頭像預設使用該平台圖標)</span></label>
        <div style="display: flex; gap: 8px; align-items: center;">
          <input type="url" class="form-input" id="edit-link-avatar-url" autocomplete="off" value="${escapeHtml(curAvatar)}" placeholder="留空預設使用社群平台官方圖標" style="flex: 1;" ${curUsePlatformIcon ? 'disabled' : ''} />
          <div id="edit-link-avatar-preview" style="width: 36px; height: 36px; border-radius: 50%; overflow: hidden; background: rgba(15,23,42,0.75); display: flex; align-items: center; justify-content: center; flex-shrink: 0; border: 1px solid rgba(255,255,255,0.18);">
            <img id="edit-link-avatar-img" src="${escapeHtml(curAvatar)}" alt="" style="width: 100%; height: 100%; object-fit: cover; ${curUsePlatformIcon || !curAvatar ? 'display: none;' : ''}" onerror="this.style.display='none'; const fb = document.getElementById('edit-link-avatar-fallback-icon'); if (fb) fb.style.display='inline-flex';" />
            <span id="edit-link-avatar-fallback-icon" class="social-avatar-svg" style="width: 20px; height: 20px; display: ${curUsePlatformIcon || !curAvatar ? 'inline-flex' : 'none'}; align-items: center; justify-content: center; color: var(--theme-glow, #7dd3fc);">
              ${getPlatformSvg(curPlatform || 'custom')}
            </span>
          </div>
        </div>
        <div class="form-group checkbox-group" style="margin-top: 10px;">
          <label class="form-checkbox-label" style="display: inline-flex; align-items: center; gap: 8px; cursor: pointer; font-size: 13px; color: #f1f5f9; user-select: none;">
            <input type="checkbox" id="edit-link-use-platform-icon" ${curUsePlatformIcon ? 'checked' : ''} style="accent-color: var(--theme-glow, #7dd3fc); width: 16px; height: 16px; cursor: pointer;" />
            <span>使用社群軟體圖標 (替代個人頭像)</span>
          </label>
        </div>
        <span id="edit-link-avatar-hint" style="font-size: 11px; margin-top: 4px; display: block; color: var(--theme-glow, #7dd3fc);">
          ✓ 若未設定頭像或勾選上方選項，頭像處將直接呈現社群官方圖標
        </span>
      </div>
    `;

    const urlInput = document.getElementById('edit-link-url');
    const styleSelect = document.getElementById('edit-link-style');
    const platSelect = document.getElementById('edit-link-platform');
    const usernameInput = document.getElementById('edit-link-username');
    const avatarWrap = document.getElementById('edit-link-avatar-wrap');
    const avatarInput = document.getElementById('edit-link-avatar-url');
    const avatarImg = document.getElementById('edit-link-avatar-img');

    if (styleSelect && avatarWrap) {
      styleSelect.addEventListener('change', () => {
        avatarWrap.style.display = styleSelect.value === 'avatar' ? 'block' : 'none';
      });
    }

    let userEditedName = Boolean(isEditMode && curUsername && !['username', 'usename', 'threads_user', 'github_user', '專屬連結', '用戶名'].includes(curUsername.trim().toLowerCase()));
    let userEditedAvatar = Boolean(isEditMode && curAvatar);
    let userEditedPlatform = false;

    const usePlatformIconCheckbox = document.getElementById('edit-link-use-platform-icon');
    const fallbackIcon = document.getElementById('edit-link-avatar-fallback-icon');

    function getEffectivePlatform() {
      const platVal = platSelect ? platSelect.value : 'auto';
      if (platVal && platVal !== 'auto') return platVal;
      const detected = detectSocialLinkInfo(urlInput ? urlInput.value : '');
      return detected.platform || 'custom';
    }

    function updateAvatarPreview() {
      const isChecked = usePlatformIconCheckbox ? usePlatformIconCheckbox.checked : false;
      const effectivePlat = getEffectivePlatform();
      if (fallbackIcon) {
        fallbackIcon.innerHTML = getPlatformSvg(effectivePlat);
      }
      if (avatarInput) {
        avatarInput.disabled = isChecked;
      }
      const val = avatarInput ? avatarInput.value.trim() : '';
      if (isChecked || !val) {
        if (avatarImg) avatarImg.style.display = 'none';
        if (fallbackIcon) fallbackIcon.style.display = 'inline-flex';
      } else {
        if (avatarImg) {
          avatarImg.style.display = 'block';
          avatarImg.src = val;
        }
        if (fallbackIcon) fallbackIcon.style.display = 'none';
      }
    }

    if (usePlatformIconCheckbox) {
      usePlatformIconCheckbox.addEventListener('change', updateAvatarPreview);
    }

    if (usernameInput) {
      usernameInput.addEventListener('input', () => { userEditedName = true; });
    }
    if (avatarInput) {
      avatarInput.addEventListener('input', () => {
        userEditedAvatar = true;
        updateAvatarPreview();
      });
    }
    if (platSelect) {
      platSelect.addEventListener('change', () => {
        userEditedPlatform = true;
        updateAvatarPreview();
      });
    }

    function handleUrlDetection() {
      if (!urlInput) return;
      const detected = detectSocialLinkInfo(urlInput.value);
      if (detected.username) {
        usernameInput.placeholder = `自動偵測: ${detected.username}`;
        if (!userEditedName) {
          usernameInput.value = detected.username;
        }
      } else {
        usernameInput.placeholder = '留空將自動偵測並帶入用戶名';
        if (!userEditedName) {
          usernameInput.value = '';
        }
      }
      if (detected.platform && detected.platform !== 'custom') {
        if (!userEditedPlatform) {
          platSelect.value = detected.platform;
        }
      }
      if (detected.avatar_url) {
        avatarInput.placeholder = `自動抓取: ${detected.avatar_url}`;
        if (!userEditedAvatar && !usePlatformIconCheckbox?.checked) {
          avatarInput.value = detected.avatar_url;
        }
      } else {
        avatarInput.placeholder = '留空預設使用社群平台官方圖標';
        if (!userEditedAvatar && !usePlatformIconCheckbox?.checked) {
          avatarInput.value = '';
        }
      }
      updateAvatarPreview();
    }

    if (urlInput) {
      urlInput.addEventListener('input', handleUrlDetection);
      if (isEditMode) {
        updateAvatarPreview();
      } else if (curUrl) {
        handleUrlDetection();
      }
      setTimeout(() => urlInput.focus(), 150);
    }

    openModal('modal-edit-card');
  }

  function openEditModal(widgetId) {
    const widget = widgets.find((w) => w.id === widgetId);
    if (!widget) return;

    if (widget.type === 'social_link') {
      openSocialButtonModal(widgetId, null);
      return;
    }

    editingCardId = widgetId;
    editingSocialLinkId = null;
    const container = document.getElementById('edit-card-form-container');
    const titleEl = document.getElementById('edit-card-modal-title');
    if (!container) return;

    container.innerHTML = '';
    const content = widget.content || {};

    if (widget.type === 'media_embed') {
      const dialogEl = document.querySelector('#modal-edit-card .modal-dialog');
      if (dialogEl) dialogEl.classList.add('modal-dialog-media');

      const mType = content.media_type || 'image';
      if (titleEl) titleEl.textContent = mType === 'image' ? '設定圖片裁切與呈現' : '設定 YouTube 影片嵌入';

      const mediaUrl = sanitizeUrl(content.media_url || 'https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?auto=format&fit=crop&w=800&q=80');
      const fitMode = normalizeFitMode(content.fit_mode);
      const aspectRatio = content.aspect_ratio || '16 / 9';
      const posX = content.pos_x !== undefined ? Number(content.pos_x) : 50;
      const posY = content.pos_y !== undefined ? Number(content.pos_y) : 50;
      const zoom = content.zoom !== undefined ? Number(content.zoom) : 1;
      const showCaption = content.show_caption !== false;
      const cardTitle = content.title || '精選視覺展示';
      const cardCaption = content.caption || '點擊編輯說明文字';

      container.innerHTML = `
        <div class="form-group">
          <label class="form-label" for="edit-media-type">媒體格式</label>
          <select class="form-select" id="edit-media-type">
            <option value="image" ${mType === 'image' ? 'selected' : ''}>精美圖片展示 (支援裁切與自動縮放填滿)</option>
            <option value="youtube" ${mType === 'youtube' ? 'selected' : ''}>YouTube 影片嵌入</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label" for="edit-media-url">媒體網址 (必須以 https:// 開頭)</label>
          <input type="url" class="form-input" id="edit-media-url" autocomplete="off" value="${escapeHtml(mediaUrl)}" placeholder="https://" />
        </div>

        <div id="image-crop-options-panel" style="${mType === 'image' ? '' : 'display: none;'}">
          <!-- 1. 即時裁切預覽視窗 -->
          <div class="crop-preview-section">
            <div class="crop-preview-header">
              <span class="crop-section-label">即時效果預覽</span>
              <div class="crop-ratio-toggles" id="crop-ratio-toggles">
                <button type="button" class="crop-ratio-btn ${aspectRatio === '2 / 1' ? 'active' : ''}" data-ratio="2 / 1">寬卡片 2:1</button>
                <button type="button" class="crop-ratio-btn ${aspectRatio === '16 / 9' ? 'active' : ''}" data-ratio="16 / 9">標準 16:9</button>
                <button type="button" class="crop-ratio-btn ${aspectRatio === '1 / 1' ? 'active' : ''}" data-ratio="1 / 1">正方 1:1</button>
                <button type="button" class="crop-ratio-btn ${aspectRatio === '3 / 4' ? 'active' : ''}" data-ratio="3 / 4">縱向 3:4</button>
              </div>
              <input type="hidden" id="edit-media-aspect-ratio" value="${escapeHtml(aspectRatio)}" />
            </div>

            <div class="crop-preview-box" id="crop-preview-box" data-ratio="${escapeHtml(aspectRatio)}" style="aspect-ratio: ${escapeHtml(aspectRatio)};">
              <div class="crop-preview-ambient" id="crop-preview-ambient" style="background-image: url('${escapeHtml(cssUrlValue(mediaUrl))}'); display: ${fitMode === 'contain' ? 'block' : 'none'};"></div>
              <img src="${escapeHtml(mediaUrl)}" id="crop-preview-img" class="crop-preview-img" data-original-src="${escapeHtml(mediaUrl)}" style="object-fit: ${fitMode}; object-position: ${posX}% ${posY}%; transform: scale(${zoom}); transform-origin: ${posX}% ${posY}%;" onerror="handleMediaImageError(this);" />
              <div class="crop-preview-overlay" id="crop-preview-overlay" style="${showCaption ? '' : 'display: none;'}">
                <h5 id="crop-preview-title" class="crop-overlay-title">${escapeHtml(cardTitle)}</h5>
                <p id="crop-preview-caption" class="crop-overlay-caption">${escapeHtml(cardCaption)}</p>
              </div>
            </div>
          </div>

          <!-- 2. 縮放適配模式 -->
          <div class="form-group">
            <label class="form-label">縮放適配模式 (Fit Mode)</label>
            <div class="crop-mode-group" id="crop-mode-group">
              <button type="button" class="crop-mode-btn ${fitMode === 'cover' ? 'active' : ''}" data-mode="cover">
                <div class="crop-mode-name">裁切填滿</div>
                <div class="crop-mode-desc">維持比例滿版填滿</div>
              </button>
              <button type="button" class="crop-mode-btn ${fitMode === 'contain' ? 'active' : ''}" data-mode="contain">
                <div class="crop-mode-name">完整縮放</div>
                <div class="crop-mode-desc">原圖完整呈現＋氛圍光暈</div>
              </button>
              <button type="button" class="crop-mode-btn ${fitMode === 'fill' ? 'active' : ''}" data-mode="fill">
                <div class="crop-mode-name">拉伸填滿</div>
                <div class="crop-mode-desc">強制縮放填滿邊界</div>
              </button>
            </div>
            <input type="hidden" id="edit-media-fit-mode" value="${fitMode}" />
          </div>

          <!-- 3. 裁切焦點對齊 -->
          <div class="form-group">
            <div class="crop-focal-header">
              <label class="form-label" style="margin-bottom: 0;">裁切焦點對齊 (Focal Point)</label>
              <span class="crop-coord-badge" id="crop-coord-display">X: ${posX}% , Y: ${posY}%</span>
            </div>
            <div class="crop-focal-layout">
              <!-- 九宮格按鈕 -->
              <div class="crop-grid-3x3" id="crop-grid-3x3">
                <button type="button" class="crop-grid-cell ${posX === 0 && posY === 0 ? 'active' : ''}" data-x="0" data-y="0" title="左上 (0%, 0%)">↖</button>
                <button type="button" class="crop-grid-cell ${posX === 50 && posY === 0 ? 'active' : ''}" data-x="50" data-y="0" title="置頂 (50%, 0%)">↑</button>
                <button type="button" class="crop-grid-cell ${posX === 100 && posY === 0 ? 'active' : ''}" data-x="100" data-y="0" title="右上 (100%, 0%)">↗</button>
                <button type="button" class="crop-grid-cell ${posX === 0 && posY === 50 ? 'active' : ''}" data-x="0" data-y="50" title="靠左 (0%, 50%)">←</button>
                <button type="button" class="crop-grid-cell ${posX === 50 && posY === 50 ? 'active' : ''}" data-x="50" data-y="50" title="置中 (50%, 50%)">•</button>
                <button type="button" class="crop-grid-cell ${posX === 100 && posY === 50 ? 'active' : ''}" data-x="100" data-y="50" title="靠右 (100%, 50%)">→</button>
                <button type="button" class="crop-grid-cell ${posX === 0 && posY === 100 ? 'active' : ''}" data-x="0" data-y="100" title="左下 (0%, 100%)">↙</button>
                <button type="button" class="crop-grid-cell ${posX === 50 && posY === 100 ? 'active' : ''}" data-x="50" data-y="100" title="置底 (50%, 100%)">↓</button>
                <button type="button" class="crop-grid-cell ${posX === 100 && posY === 100 ? 'active' : ''}" data-x="100" data-y="100" title="右下 (100%, 100%)">↘</button>
              </div>

              <!-- 微調滑桿 -->
              <div class="crop-sliders-wrap">
                <div class="crop-slider-row">
                  <div class="crop-slider-label-row">
                    <span class="crop-slider-label">水平焦點 (X)</span>
                    <span class="crop-slider-val" id="val-pos-x">${posX}%</span>
                  </div>
                  <input type="range" class="form-range" id="edit-crop-x" min="0" max="100" value="${posX}" />
                </div>
                <div class="crop-slider-row">
                  <div class="crop-slider-label-row">
                    <span class="crop-slider-label">垂直焦點 (Y)</span>
                    <span class="crop-slider-val" id="val-pos-y">${posY}%</span>
                  </div>
                  <input type="range" class="form-range" id="edit-crop-y" min="0" max="100" value="${posY}" />
                </div>
              </div>
            </div>
          </div>

          <!-- 4. 裁切縮放倍率 -->
          <div class="form-group">
            <div class="crop-slider-label-row" style="margin-bottom: 6px;">
              <label class="form-label" for="edit-crop-zoom" style="margin-bottom: 0;">縮放放大倍率 (Zoom Scale)</label>
              <span class="crop-slider-val" id="val-crop-zoom">${Math.round(zoom * 100)}%</span>
            </div>
            <input type="range" class="form-range" id="edit-crop-zoom" min="1.0" max="2.5" step="0.05" value="${zoom}" />
            <span class="form-hint" style="display:block; margin-top: 4px; font-size: 11.5px; color: var(--muted);">放大圖片可針對畫面特定局部進行特寫裁切。</span>
          </div>

          <!-- 5. 標題與說明文字設定 -->
          <div class="form-group" style="margin-top: 14px;">
            <label class="form-check-label" style="display: flex; align-items: center; gap: 8px; cursor: pointer; user-select: none;">
              <input type="checkbox" id="edit-media-show-caption" ${showCaption ? 'checked' : ''} style="accent-color: var(--theme-glow, #7dd3fc); width: 16px; height: 16px;" />
              <span style="font-size: 13.5px; font-weight: 600; color: #fff;">顯示底部文字覆蓋層 (標題與說明)</span>
            </label>
          </div>

          <div id="media-text-inputs-wrap" style="${showCaption ? '' : 'display: none;'}">
            <div class="form-group">
              <label class="form-label" for="edit-media-title">標題文字</label>
              <input type="text" class="form-input" id="edit-media-title" autocomplete="off" value="${escapeHtml(cardTitle)}" placeholder="輸入標題..." />
            </div>
            <div class="form-group">
              <label class="form-label" for="edit-media-caption">說明文字</label>
              <input type="text" class="form-input" id="edit-media-caption" autocomplete="off" value="${escapeHtml(cardCaption)}" placeholder="輸入說明文字..." />
            </div>
          </div>
        </div>
      `;

      // 綁定即時互動事件
      const mediaTypeSelect = document.getElementById('edit-media-type');
      const cropPanel = document.getElementById('image-crop-options-panel');
      const mediaUrlInput = document.getElementById('edit-media-url');
      const previewBox = document.getElementById('crop-preview-box');
      const previewImg = document.getElementById('crop-preview-img');
      const previewAmbient = document.getElementById('crop-preview-ambient');
      const previewOverlay = document.getElementById('crop-preview-overlay');
      const previewTitle = document.getElementById('crop-preview-title');
      const previewCaption = document.getElementById('crop-preview-caption');
      const fitModeInput = document.getElementById('edit-media-fit-mode');
      const sliderX = document.getElementById('edit-crop-x');
      const sliderY = document.getElementById('edit-crop-y');
      const sliderZoom = document.getElementById('edit-crop-zoom');
      const showCaptionCheck = document.getElementById('edit-media-show-caption');
      const textInputsWrap = document.getElementById('media-text-inputs-wrap');
      const titleInput = document.getElementById('edit-media-title');
      const captionInput = document.getElementById('edit-media-caption');
      const coordDisplay = document.getElementById('crop-coord-display');
      const valPosX = document.getElementById('val-pos-x');
      const valPosY = document.getElementById('val-pos-y');
      const valZoom = document.getElementById('val-crop-zoom');

      function updatePreviewStyles() {
        const curMode = fitModeInput ? fitModeInput.value || 'cover' : 'cover';
        const curX = sliderX ? sliderX.value : 50;
        const curY = sliderY ? sliderY.value : 50;
        const curZ = sliderZoom ? sliderZoom.value : 1;

        if (previewImg) {
          previewImg.style.objectFit = curMode;
          previewImg.style.objectPosition = `${curX}% ${curY}%`;
          previewImg.style.transform = `scale(${curZ})`;
          previewImg.style.transformOrigin = `${curX}% ${curY}%`;
        }

        if (previewAmbient) {
          previewAmbient.style.display = curMode === 'contain' ? 'block' : 'none';
        }

        if (coordDisplay) coordDisplay.textContent = `X: ${curX}% , Y: ${curY}%`;
        if (valPosX) valPosX.textContent = `${curX}%`;
        if (valPosY) valPosY.textContent = `${curY}%`;
        if (valZoom) valZoom.textContent = `${Math.round(curZ * 100)}%`;

        // 更新 3x3 九宮格 active 狀態
        document.querySelectorAll('#crop-grid-3x3 .crop-grid-cell').forEach((cell) => {
          const cx = cell.getAttribute('data-x');
          const cy = cell.getAttribute('data-y');
          if (cx === curX && cy === curY) {
            cell.classList.add('active');
          } else {
            cell.classList.remove('active');
          }
        });
      }

      mediaTypeSelect?.addEventListener('change', () => {
        const isImg = mediaTypeSelect.value === 'image';
        if (cropPanel) cropPanel.style.display = isImg ? '' : 'none';
        if (titleEl) titleEl.textContent = isImg ? '設定圖片裁切與呈現' : '設定 YouTube 影片嵌入';
      });

      mediaUrlInput?.addEventListener('input', () => {
        const val = mediaUrlInput.value.trim();
        const norm = normalizeMediaUrl(val);
        if (norm && previewImg) {
          previewImg.style.display = '';
          previewImg.dataset.errStage = '0';
          previewImg.dataset.originalSrc = norm;
          previewImg.src = norm;
          const oldPh = previewBox?.querySelector('.media-fallback-placeholder');
          if (oldPh) oldPh.remove();
        }
        if (norm && previewAmbient) {
          previewAmbient.style.backgroundImage = `url('${cssUrlValue(norm)}')`;
        }
      });

      // 比例切換按鈕
      const aspectRatioInput = document.getElementById('edit-media-aspect-ratio');
      document.querySelectorAll('#crop-ratio-toggles .crop-ratio-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          document.querySelectorAll('#crop-ratio-toggles .crop-ratio-btn').forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          const ratio = btn.getAttribute('data-ratio') || '16 / 9';
          if (aspectRatioInput) aspectRatioInput.value = ratio;
          if (previewBox && ratio) {
            previewBox.setAttribute('data-ratio', ratio);
            previewBox.style.aspectRatio = ratio;
          }
        });
      });

      // 適配模式按鈕
      document.querySelectorAll('#crop-mode-group .crop-mode-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          document.querySelectorAll('#crop-mode-group .crop-mode-btn').forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          const mode = btn.getAttribute('data-mode') || 'cover';
          if (fitModeInput) fitModeInput.value = mode;
          updatePreviewStyles();
        });
      });

      // 九宮格點擊
      document.querySelectorAll('#crop-grid-3x3 .crop-grid-cell').forEach((cell) => {
        cell.addEventListener('click', () => {
          const cx = cell.getAttribute('data-x');
          const cy = cell.getAttribute('data-y');
          if (sliderX) sliderX.value = cx;
          if (sliderY) sliderY.value = cy;
          updatePreviewStyles();
        });
      });

      sliderX?.addEventListener('input', updatePreviewStyles);
      sliderY?.addEventListener('input', updatePreviewStyles);
      sliderZoom?.addEventListener('input', updatePreviewStyles);

      showCaptionCheck?.addEventListener('change', () => {
        const checked = showCaptionCheck.checked;
        if (textInputsWrap) textInputsWrap.style.display = checked ? '' : 'none';
        if (previewOverlay) previewOverlay.style.display = checked ? '' : 'none';
      });

      titleInput?.addEventListener('input', () => {
        if (previewTitle) previewTitle.textContent = titleInput.value || '精選視覺展示';
      });

      captionInput?.addEventListener('input', () => {
        if (previewCaption) previewCaption.textContent = captionInput.value || '點擊編輯說明文字';
      });
    } else {
      const dialogEl = document.querySelector('#modal-edit-card .modal-dialog');
      if (dialogEl) dialogEl.classList.remove('modal-dialog-media');
    }

    openModal('modal-edit-card');
  }

  function saveCardFromModal() {
    if (!editingCardId) return;
    const widget = widgets.find((w) => w.id === editingCardId);
    if (!widget) return;

    if (!widget.content) widget.content = {};

    if (widget.type === 'social_link') {
      const urlInput = document.getElementById('edit-link-url');
      let rawUrl = urlInput ? urlInput.value.trim() : '';
      if (!rawUrl) {
        showToast('請輸入連結網址', 'warning');
        urlInput?.focus();
        return;
      }

      if (!rawUrl.startsWith('http://') && !rawUrl.startsWith('https://')) {
        rawUrl = 'https://' + rawUrl;
      }

      const detected = detectSocialLinkInfo(rawUrl);
      const style = document.getElementById('edit-link-style')?.value || 'inline';
      const platVal = document.getElementById('edit-link-platform')?.value;
      const platform = (platVal && platVal !== 'auto') ? platVal : (detected.platform || 'custom');

      const userInputName = document.getElementById('edit-link-username')?.value.trim();
      const PLATFORM_DISPLAY_NAMES = {
        threads: 'Threads',
        spotify: 'Spotify',
        github: 'GitHub',
        youtube: 'YouTube',
        twitter: 'X',
        instagram: 'Instagram',
        discord: 'Discord',
        twitch: 'Twitch',
        steam: 'Steam',
      };
      const username = userInputName || detected.username || PLATFORM_DISPLAY_NAMES[platform] || '專屬連結';

      const usePlatformIcon = document.getElementById('edit-link-use-platform-icon')?.checked || false;
      const userInputAvatar = document.getElementById('edit-link-avatar-url')?.value.trim();
      // 若勾選使用社群圖標或未自訂頭像，avatar_url 留空，自動於外層呈現官方圖標
      const avatar_url = usePlatformIcon ? '' : (userInputAvatar || detected.avatar_url || '');

      if (!Array.isArray(widget.content.links)) widget.content.links = [];

      if (editingSocialLinkId) {
        const linkIdx = widget.content.links.findIndex((l) => String(l.id) === String(editingSocialLinkId));
        if (linkIdx !== -1) {
          widget.content.links[linkIdx] = Object.assign({}, widget.content.links[linkIdx], {
            id: String(editingSocialLinkId),
            url: rawUrl,
            style: style,
            platform: platform,
            username: username,
            avatar_url: avatar_url,
            use_platform_icon: usePlatformIcon,
          });
        } else {
          widget.content.links.push({
            id: String(editingSocialLinkId),
            url: rawUrl,
            style: style,
            platform: platform,
            username: username,
            avatar_url: avatar_url,
            use_platform_icon: usePlatformIcon,
          });
        }
      } else {
        const newLinkId = 'l-' + Date.now() + '-' + Math.random().toString(36).substr(2, 4);
        widget.content.links.push({
          id: newLinkId,
          url: rawUrl,
          style: style,
          platform: platform,
          username: username,
          avatar_url: avatar_url,
          use_platform_icon: usePlatformIcon,
        });
      }

      const targetCardId = editingCardId;
      refreshCardContent(targetCardId);
      debouncedAutoAdjustWidgetHeight(targetCardId);
      updateGlassSections();
      markUnsavedState();
      pushHistory();
      closeModal('modal-edit-card');
      showToast('社群連結已更新 (請記得點擊「儲存變更」寫入資料庫)', 'info');
      return;
    } else if (widget.type === 'media_embed') {
      let mType = document.getElementById('edit-media-type')?.value || 'image';
      let url = document.getElementById('edit-media-url')?.value.trim() || '';
      if (url && !url.startsWith('http://') && !url.startsWith('https://') && !url.startsWith('/')) {
        url = 'https://' + url;
      }
      if (url && (url.includes('youtube.com/') || url.includes('youtu.be/'))) {
        mType = 'youtube';
      } else if (mType === 'image') {
        url = normalizeMediaUrl(url);
      }

      widget.content.media_type = mType;
      widget.content.media_url = url;

      if (mType === 'image') {
        const fitMode = document.getElementById('edit-media-fit-mode')?.value || 'cover';
        const aspectRatio = document.getElementById('edit-media-aspect-ratio')?.value || widget.content.aspect_ratio || '16 / 9';
        const posX = Number(document.getElementById('edit-crop-x')?.value || 50);
        const posY = Number(document.getElementById('edit-crop-y')?.value || 50);
        const zoom = Number(document.getElementById('edit-crop-zoom')?.value || 1);
        const showCaption = document.getElementById('edit-media-show-caption')?.checked !== false;
        const title = document.getElementById('edit-media-title')?.value.trim();
        const caption = document.getElementById('edit-media-caption')?.value.trim();

        widget.content.fit_mode = fitMode;
        widget.content.aspect_ratio = aspectRatio;
        widget.content.pos_x = posX;
        widget.content.pos_y = posY;
        widget.content.zoom = zoom;
        widget.content.show_caption = showCaption;
        if (title !== undefined && title !== '') widget.content.title = title;
        if (caption !== undefined && caption !== '') widget.content.caption = caption;

        // 根據所選裁切比例同步更新桌面端網格高度 (3:4 -> h=7, 1:1 -> h=5, 16:9 / 2:1 -> h=3)
        let targetW = Number(widget.w) || 6;
        if ((aspectRatio === '3 / 4' || aspectRatio === '1 / 1') && targetW > 6) {
          targetW = 6;
        }
        const targetH = getMediaGridHeightForRatio(aspectRatio, targetW);
        widget.w = targetW;
        widget.h = targetH;

        if (initialDesktopGeometry.has(widget.id)) {
          const savedGeo = initialDesktopGeometry.get(widget.id);
          const oldH = Number(savedGeo.h) || 3;
          const oldY = Number(savedGeo.y) || 0;
          const oldX = Number(savedGeo.x) || 0;
          const oldW = Number(savedGeo.w) || 6;
          const deltaH = targetH - oldH;
          savedGeo.w = targetW;
          savedGeo.h = targetH;
          if (deltaH !== 0) {
            initialDesktopGeometry.forEach((geo, otherId) => {
              if (otherId !== widget.id && geo.y >= oldY + oldH) {
                const overlapX = geo.x < oldX + oldW && geo.x + geo.w > oldX;
                if (overlapX) {
                  geo.y = Math.max(0, geo.y + deltaH);
                }
              }
            });
          }
        }

        if (!isMobileViewport() && gridInstance) {
          const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${widget.id}"]`);
          if (nodeEl) {
            const wasStatic = !!(gridInstance.opts && gridInstance.opts.staticGrid);
            if (wasStatic) gridInstance.setStatic(false);
            nodeEl.setAttribute('gs-w', String(targetW));
            nodeEl.setAttribute('gs-h', String(targetH));
            gridInstance.update(nodeEl, { w: targetW, h: targetH });
            if (wasStatic) gridInstance.setStatic(true);
            compactWidgetsWithDividerBounds();
            syncWidgetCoordinatesFromGrid();
          }
        }
      }
    }

    refreshCardContent(editingCardId);
    updateGlassSections();
    markUnsavedState();
    pushHistory();
    closeModal('modal-edit-card');
    showToast('卡片設定已更新 (請記得點擊「儲存變更」寫入資料庫)', 'info');
  }

  function deleteCard(widgetId) {
    const target = widgets.find((w) => w.id === widgetId);
    if (!target) return;
    if (target.type === 'profile_header') {
      showToast('個人基礎資訊卡片為必備項目，無法刪除', 'warning');
      return;
    }

    const index = widgets.findIndex((w) => w.id === widgetId);
    if (index === -1) return;

    const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${widgetId}"]`);
    if (nodeEl && gridInstance) {
      gridInstance.removeWidget(nodeEl);
    }
    widgets.splice(index, 1);
    if (isMobileViewport()) mobileOrderChanged = true;
    compactWidgetsWithDividerBounds();
    updateAddCardPaletteState();
    updateGlassSections();
    markUnsavedState();
    pushHistory();
    showToast('已自畫布移除卡片', 'info');
  }

  function rotateDivider(widgetId) {
    const widget = widgets.find((w) => w.id === widgetId);
    if (!widget || widget.type !== 'divider') return;

    if (!widget.content) widget.content = {};
    const curOrientation = widget.content.orientation || 'horizontal';
    const newOrientation = curOrientation === 'horizontal' ? 'vertical' : 'horizontal';
    widget.content.orientation = newOrientation;

    const nodeEl = document.querySelector(`.grid-stack-item[gs-id="${widgetId}"]`);
    if (gridInstance && nodeEl) {
      if (newOrientation === 'vertical') {
        widget.w = 1;
        widget.h = Math.max(12, Number(widget.h) || 12);
        gridInstance.update(nodeEl, { w: 1, h: widget.h, minW: 1, maxW: 1 });
      } else {
        widget.w = 12;
        widget.h = 2;
        gridInstance.update(nodeEl, { w: 12, h: 2, minW: 4, maxW: 12 });
      }
    }

    refreshCardContent(widgetId);
    updateGlassSections();
    markUnsavedState();
    pushHistory();
    showToast(`分隔線已切換為${newOrientation === 'vertical' ? '垂直' : '水平'}方向`, 'info');
  }

  function addNewWidget(type, dropX, dropY) {
    if (widgets.length >= 30) {
      showToast('卡片總數上限為 30 張，無法再新增', 'error');
      return;
    }

    // 嚴格卡片類型上限限制 (文字區塊與圖片或YouTube嵌入上限 10 個；社群連結上限 5 個；經濟面板與名片上限 1 個)
    const maxLimit = CARD_LIMITS[type] || 30;
    const currentCount = widgets.filter((w) => w.type === type).length;
    if (currentCount >= maxLimit) {
      const typeName = CARD_TYPE_NAMES[type] || '卡片';
      showToast(`${typeName}數量上限為 ${maxLimit} 個，無法再新增`, 'warning');
      return;
    }

    const newId = 'card-' + Date.now().toString(36);
    let newWidget = null;
    const limits = getWidgetSizeLimits(type);

    const xPos = dropX !== undefined ? dropX : 0;
    const yPos = dropY !== undefined ? dropY : 48;

    if (type === 'text_card') {
      newWidget = {
        id: newId,
        type: 'text_card',
        x: xPos,
        y: yPos,
        w: 6,
        h: 6,
        content: {
          body: '### 歡迎來到我的個人空間\n點此直接編輯內容，支援 **粗體**、*斜體*、清單與 Markdown 語法。',
        },
      };
    } else if (type === 'social_link') {
      newWidget = {
        id: newId,
        type: 'social_link',
        x: xPos,
        y: yPos,
        w: 6,
        h: 4,
        content: {
          title: '社群連結',
          links: [],
        },
      };
    } else if (type === 'media_embed') {
      newWidget = {
        id: newId,
        type: 'media_embed',
        x: xPos,
        y: yPos,
        w: 6,
        h: 12,
        content: {
          media_type: 'image',
          title: '精選視覺',
          media_url: 'https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?auto=format&fit=crop&w=800&q=80',
          caption: '點擊編輯說明',
          fit_mode: 'cover',
          pos_x: 50,
          pos_y: 50,
          zoom: 1,
          show_caption: true,
        },
      };
    } else if (type === 'divider') {
      newWidget = {
        id: newId,
        type: 'divider',
        x: 0,
        y: yPos,
        w: 12,
        h: 2,
        content: {
          orientation: 'horizontal',
        },
      };
    } else if (type === 'bot_economy') {
      newWidget = {
        id: newId,
        type: 'bot_economy',
        x: xPos,
        y: yPos,
        w: 6,
        h: 8,
        content: {
          title: '經濟數據',
        },
      };
    }

    if (!newWidget) return;

    if (dropX !== undefined) {
      if (newWidget.type === 'divider') {
        newWidget.x = 0;
      } else {
        newWidget.x = Math.max(0, Math.min(xPos, 12 - newWidget.w));
      }
    }

    widgets.push(newWidget);
    if (isMobileViewport()) mobileOrderChanged = true;

    const nodeEl = document.createElement('div');
    nodeEl.className = 'grid-stack-item' + (newWidget.type === 'divider' ? ' item-type-divider' : '');
    nodeEl.setAttribute('gs-id', newWidget.id);
    nodeEl.setAttribute('data-widget-type', newWidget.type);
    nodeEl.setAttribute('gs-x', String(newWidget.x));
    nodeEl.setAttribute('gs-y', String(newWidget.y));
    nodeEl.setAttribute('gs-w', String(newWidget.w));
    nodeEl.setAttribute('gs-h', String(newWidget.h));
    nodeEl.setAttribute('gs-min-w', String(limits.minW));
    nodeEl.setAttribute('gs-max-w', String(limits.maxW));
    nodeEl.setAttribute('gs-min-h', String(limits.minH));
    nodeEl.setAttribute('gs-max-h', String(limits.maxH));

    const contentEl = document.createElement('div');
    contentEl.className = 'grid-stack-item-content';
    contentEl.setAttribute('data-widget-type', newWidget.type);
    contentEl.innerHTML = renderCardInnerHtml(newWidget);
    nodeEl.appendChild(contentEl);

    gridInstance.addWidget(nodeEl, {
      id: newWidget.id,
      x: newWidget.x,
      y: newWidget.y,
      w: newWidget.w,
      h: newWidget.h,
      minW: limits.minW,
      maxW: limits.maxW,
      minH: limits.minH,
      maxH: limits.maxH,
      autoPosition: dropX === undefined && dropY === undefined,
    });

    syncWidgetCoordinatesFromGrid();
    // 拖曳放置至指定位置時，保留使用者拖曳落點，不執行自動吸附至頂端；僅在點擊新增 (未給座標) 時自動吸附
    if (dropX === undefined && dropY === undefined) {
      compactWidgetsWithDividerBounds();
    }
    closeModal('modal-add-card');
    updateAddCardPaletteState();
    updateGlassSections();
    markUnsavedState();
    pushHistory();
    showToast('已新增卡片至畫布', 'success');
    updateInlineEditableState();
    if (isMarkdownCard(newWidget)) {
      debouncedAutoAdjustWidgetHeight(newWidget.id);
    }

    if (type === 'media_embed') {
      setTimeout(() => {
        openEditModal(newId);
      }, 300);
    }
  }

  // ==================== 9.5 新增卡片 Palette 視覺預覽與拖曳互動 ====================

  function updateAddCardPaletteState() {
    const cardItems = document.querySelectorAll('.palette-card-item');
    cardItems.forEach((item) => {
      const type = item.getAttribute('data-type');
      if (!type) return;
      const maxLimit = CARD_LIMITS[type] || 30;
      const currentCount = widgets.filter((w) => w.type === type).length;
      const typeName = CARD_TYPE_NAMES[type] || '卡片';
      const actionEl = item.querySelector('.palette-card-action');

      if (currentCount >= maxLimit) {
        item.classList.add('card-disabled');
        item.setAttribute('draggable', 'false');
        item.setAttribute('title', `${typeName}已達數量上限 (最多 ${maxLimit} 個)`);
        if (actionEl) {
          actionEl.textContent = `已達上限 (${currentCount}/${maxLimit})`;
        }
      } else {
        item.classList.remove('card-disabled');
        item.setAttribute('draggable', 'true');
        item.setAttribute('title', '長按拖曳至畫布，或點擊直接新增');
        if (actionEl) {
          actionEl.textContent = maxLimit > 1 ? `點擊新增或拖曳 (${currentCount}/${maxLimit})` : '點擊新增或拖曳';
        }
      }
    });
  }

  function setupPaletteDragAndDrop() {
    const paletteModal = document.getElementById('modal-add-card');
    const gridEl = document.getElementById('profile-grid');
    const cardItems = document.querySelectorAll('.palette-card-item');

    let draggedType = null;

    cardItems.forEach((item) => {
      // 點擊卡片直接新增至版面
      item.addEventListener('click', function () {
        const type = this.getAttribute('data-type');
        if (this.classList.contains('card-disabled')) {
          const typeName = CARD_TYPE_NAMES[type] || '卡片';
          const maxLimit = CARD_LIMITS[type] || 1;
          showToast(`${typeName}數量已達上限 (${maxLimit} 個)`, 'warning');
          return;
        }
        if (type) {
          closeModal('modal-add-card');
          addNewWidget(type);
        }
      });

      // 長按拖曳至畫布
      item.addEventListener('dragstart', function (e) {
        const type = this.getAttribute('data-type');
        if (this.classList.contains('card-disabled')) {
          e.preventDefault();
          const typeName = CARD_TYPE_NAMES[type] || '卡片';
          const maxLimit = CARD_LIMITS[type] || 1;
          showToast(`${typeName}數量已達上限 (${maxLimit} 個)`, 'warning');
          return;
        }
        draggedType = type;
        if (e.dataTransfer) {
          e.dataTransfer.setData('text/plain', draggedType);
          e.dataTransfer.effectAllowed = 'copy';
        }
        setTimeout(() => {
          if (paletteModal) {
            paletteModal.classList.add('is-dragging-palette');
          }
        }, 20);
      });

      item.addEventListener('dragend', function () {
        draggedType = null;
        if (paletteModal) {
          paletteModal.classList.remove('is-dragging-palette');
        }
        if (gridEl) {
          gridEl.classList.remove('drag-target-active');
        }
      });
    });

    const handleDragOver = function (e) {
      if (draggedSocialBtn || !isEditing) return; // 絕不干擾社群按鈕拖曳與預覽模式
      if (draggedType) {
        e.preventDefault();
        if (e.dataTransfer) {
          e.dataTransfer.dropEffect = 'copy';
        }
        if (gridEl) {
          gridEl.classList.add('drag-target-active');
        }
      }
    };

    const handleDrop = function (e) {
      if (draggedSocialBtn || !isEditing) return;
      const typeToAdd = draggedType;
      if (!typeToAdd) return;
      e.preventDefault();
      e.stopPropagation();

      draggedType = null;

      if (paletteModal) {
        paletteModal.classList.remove('is-dragging-palette');
        closeModal('modal-add-card');
      }
      if (gridEl) {
        gridEl.classList.remove('drag-target-active');
      }

      let dropX = undefined;
      let dropY = undefined;

      if (gridEl) {
        const rect = gridEl.getBoundingClientRect();
        const cellWidth = rect.width / 12;
        const cellHeight = GRID_CELL_HEIGHT;
        const mouseX = e.clientX;
        const mouseY = e.clientY;

        if (mouseX >= rect.left && mouseX <= rect.right && mouseY >= rect.top) {
          const col = Math.floor((mouseX - rect.left) / cellWidth);
          const row = Math.floor((mouseY - rect.top) / cellHeight);
          dropX = Math.max(0, Math.min(11, col));
          dropY = Math.max(0, row);
        }
      }

      addNewWidget(typeToAdd, dropX, dropY);
    };

    // 監聽拖曳懸停在整個視窗、彈窗與畫布上
    document.addEventListener('dragover', handleDragOver);
    document.addEventListener('drop', handleDrop);
    if (paletteModal) {
      paletteModal.addEventListener('dragover', handleDragOver);
      paletteModal.addEventListener('drop', handleDrop);
    }
    if (gridEl) {
      gridEl.addEventListener('dragover', handleDragOver);
      gridEl.addEventListener('drop', handleDrop);
    }
  }

  // ==================== 10. 外觀主題樣式套用 (修復預覽畫面生效與動態字型載入) ====================

  function ensure851FontLoaded(options = {}) {
    const badgeEl = document.getElementById('font-851-status-badge');
    if (font851LoadedOk) {
      if (badgeEl) badgeEl.textContent = '手寫筆觸';
      return Promise.resolve(true);
    }
    if (typeof window.FontFace !== 'function' || !document.fonts || typeof document.fonts.add !== 'function') {
      return Promise.resolve(false);
    }

    if (!font851LoadPromise) {
      if (badgeEl) badgeEl.textContent = '載入字型中...';
      const fontUrl = profileData.font_851_url || '/api/profile/font/851';
      const fontFmt = profileData.font_851_format || 'truetype';
      font851LoadPromise = (async () => {
        try {
          const face = new window.FontFace(
            '851TegakiZatsu',
            `url("${fontUrl}") format("${fontFmt}")`,
            // 單一字重字型須宣告 400，且以 unicodeRange 排除 Emoji 區段交由系統原生彩色 Emoji 渲染
            {
              weight: '400',
              style: 'normal',
              display: 'swap',
              unicodeRange: 'U+0000-25FF, U+27C0-FDFF, U+FE10-1EFFF, U+1FB00-10FFFF',
            }
          );
          const loadedFace = await face.load();
          document.fonts.add(loadedFace);
          font851LoadedOk = true;
          const latestBadge = document.getElementById('font-851-status-badge');
          if (latestBadge) latestBadge.textContent = '手寫筆觸';
          try {
            checkMarkdownCardsAutoHeight(true);
            updateGlassSections();
          } catch (layoutErr) {}
          return true;
        } catch (err) {
          font851LoadPromise = null;
          const latestBadge = document.getElementById('font-851-status-badge');
          if (latestBadge) latestBadge.textContent = '字型未就緒';
          return false;
        }
      })();
    }

    return font851LoadPromise.then((ok) => {
      if (!ok && options.notifyOnError) {
        showToast('⚠️ 851 字體載入失敗，請確認伺服器已上傳字體檔後重新整理', 'warning');
      }
      return ok;
    });
  }

  function applyThemeStyles() {
    const glow = themeConfig.glow_color || '#7dd3fc';
    const radius = themeConfig.card_radius || '24px';
    const fontFamily = themeConfig.font_family === '851' ? '851' : 'default';

    document.documentElement.style.setProperty('--theme-glow', glow);
    document.body.style.setProperty('--theme-glow', glow);
    document.body.style.setProperty('--card-radius', radius);
    document.body.classList.toggle('profile-font-851', fontFamily === '851');
    if (fontFamily === '851') {
      ensure851FontLoaded({ notifyOnError: false });
    }
  }

  // ==================== 11. Modal 彈窗控制 (防選取文字拉到視窗外放開時閃退 + 焦點管理) ====================

  function openModal(id) {
    hideFloatingMdToolbar();
    const el = document.getElementById(id);
    if (!el) return;
    if (!lastFocusedBeforeModal && document.activeElement && document.activeElement !== document.body) {
      lastFocusedBeforeModal = document.activeElement;
    }
    el.classList.add('active');
    el.setAttribute('aria-hidden', 'false');
    requestAnimationFrame(() => {
      const focusTarget = el.querySelector('[autofocus], input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])');
      if (focusTarget && typeof focusTarget.focus === 'function') {
        focusTarget.focus();
      }
    });
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) {
      el.classList.remove('active');
      el.setAttribute('aria-hidden', 'true');
    }
    if (id === 'modal-confirm') {
      pendingConfirmCallback = null;
    }
    if (id === 'modal-theme') {
      applyThemeStyles();
    }
    if (id === 'modal-edit-card') {
      editingCardId = null;
      editingSocialLinkId = null;
      const dialogEl = document.querySelector('#modal-edit-card .modal-dialog');
      if (dialogEl) dialogEl.classList.remove('modal-dialog-media');
    }
    const anyOpen = document.querySelector('.modal-overlay.active');
    if (!anyOpen && lastFocusedBeforeModal && typeof lastFocusedBeforeModal.focus === 'function' && document.body.contains(lastFocusedBeforeModal)) {
      try {
        lastFocusedBeforeModal.focus();
      } catch (e) {}
      lastFocusedBeforeModal = null;
    }
  }

  // ==================== 11.5 未儲存變更偵測與狀態提示 ====================
  function getProfileStateSnapshot() {
    return JSON.stringify({
      display_name: profileData.display_name || '',
      bio: profileData.bio || '',
      theme_config: themeConfig,
      widgets: widgets,
    });
  }

  function updateSaveStateIndicator() {
    if (!isOwner) return;
    const statusPill = document.getElementById('status-pill-text');
    const statusLabel = document.getElementById('status-label');
    const saveBtn = document.getElementById('btn-save-profile');

    if (statusPill) {
      statusPill.className = 'dev-status-pill ' + (isEditing ? 'status-editing' : 'status-previewing') + (hasUnsavedChanges ? ' is-unsaved' : '');
    }
    if (statusLabel) {
      if (isEditing) {
        statusLabel.textContent = hasUnsavedChanges ? '編輯中 · 尚未儲存' : '編輯中...';
      } else {
        statusLabel.textContent = hasUnsavedChanges ? '正在預覽 (有未儲存變更)' : '正在預覽...';
      }
    }
    if (saveBtn) {
      saveBtn.classList.toggle('has-unsaved-changes', hasUnsavedChanges);
      if (!saveBtn.disabled) {
        saveBtn.textContent = hasUnsavedChanges ? '儲存變更 *' : '儲存變更';
      }
    }
  }

  function resetSavedSnapshot() {
    savedSnapshotJson = getProfileStateSnapshot();
    hasUnsavedChanges = false;
    updateSaveStateIndicator();
  }

  function markUnsavedState() {
    if (!isOwner || !savedSnapshotJson) return;
    hasUnsavedChanges = getProfileStateSnapshot() !== savedSnapshotJson;
    updateSaveStateIndicator();
  }

  // ==================== 11.6 Ctrl+Z 撤回與 Ctrl+Shift+Z 取消撤回歷史引擎 ====================
  function captureHistoryPayload() {
    let activeFocus = null;
    if (activeMarkdownTextarea && document.activeElement === activeMarkdownTextarea) {
      activeFocus = {
        widgetId: activeMarkdownTextarea.getAttribute('data-widget-id') || '',
        start: typeof activeMarkdownTextarea.selectionStart === 'number' ? activeMarkdownTextarea.selectionStart : 0,
        end: typeof activeMarkdownTextarea.selectionEnd === 'number' ? activeMarkdownTextarea.selectionEnd : 0,
      };
    }
    const snapshotObj = {
      display_name: profileData.display_name || '',
      bio: profileData.bio || '',
      theme_config: JSON.parse(JSON.stringify(themeConfig)),
      widgets: JSON.parse(JSON.stringify(widgets)),
    };
    return {
      sig: JSON.stringify(snapshotObj),
      data: snapshotObj,
      activeFocus,
    };
  }

  function initHistory() {
    if (!isOwner) return;
    historyStack = [captureHistoryPayload()];
    historyIndex = 0;
  }

  function pushHistory(force = false) {
    if (!isOwner || isRestoringHistory) return;
    if (textUndoDebounceTimer) {
      clearTimeout(textUndoDebounceTimer);
      textUndoDebounceTimer = null;
    }
    const entry = captureHistoryPayload();
    if (historyIndex >= 0 && historyStack[historyIndex] && historyStack[historyIndex].sig === entry.sig) {
      if (!force) return;
      historyStack[historyIndex] = entry;
      return;
    }
    if (historyIndex < historyStack.length - 1) {
      historyStack = historyStack.slice(0, historyIndex + 1);
    }
    historyStack.push(entry);
    if (historyStack.length > MAX_HISTORY_ENTRIES) {
      historyStack.shift();
    }
    historyIndex = historyStack.length - 1;
  }

  function scheduleTextHistoryPush() {
    if (!isOwner || isRestoringHistory) return;
    if (textUndoDebounceTimer) {
      clearTimeout(textUndoDebounceTimer);
    }
    textUndoDebounceTimer = setTimeout(() => {
      textUndoDebounceTimer = null;
      pushHistory();
    }, 350);
  }

  function flushPendingTextHistory() {
    if (!isOwner || isRestoringHistory) return;
    if (textUndoDebounceTimer) {
      clearTimeout(textUndoDebounceTimer);
      textUndoDebounceTimer = null;
    }
    // 確保輸入框文字已同步進 widgets
    document.querySelectorAll('.markdown-wysiwyg-editor, .markdown-textarea-input').forEach((ed) => {
      const wId = ed.getAttribute('data-widget-id');
      const target = widgets.find((w) => w.id === wId);
      if (target) {
        if (!target.content) target.content = {};
        target.content.body = getMarkdownInputValue(ed);
      }
    });
    pushHistory();
  }

  function canPatchTextInPlace(targetData) {
    if (!targetData || !Array.isArray(targetData.widgets)) return false;
    if (targetData.widgets.length !== widgets.length) return false;
    if ((profileData.display_name || '') !== (targetData.display_name || '')) return false;
    if ((profileData.bio || '') !== (targetData.bio || '')) return false;
    if (JSON.stringify(themeConfig) !== JSON.stringify(targetData.theme_config)) return false;

    for (let i = 0; i < widgets.length; i++) {
      const cur = widgets[i];
      const nxt = targetData.widgets[i];
      if (!cur || !nxt) return false;
      if (cur.id !== nxt.id || cur.type !== nxt.type) return false;
      if ((Number(cur.x) || 0) !== (Number(nxt.x) || 0) || (Number(cur.y) || 0) !== (Number(nxt.y) || 0) || (Number(cur.w) || 1) !== (Number(nxt.w) || 1) || (Number(cur.h) || 2) !== (Number(nxt.h) || 2)) return false;
      if (cur.type !== 'text_card') {
        if (JSON.stringify(cur.content || {}) !== JSON.stringify(nxt.content || {})) return false;
      }
    }
    return true;
  }

  function applyHistorySnapshot(entry) {
    if (!entry || !entry.data) return;
    const targetData = JSON.parse(JSON.stringify(entry.data));
    isRestoringHistory = true;
    try {
      if (isEditing && canPatchTextInPlace(targetData)) {
        const changedIds = [];
        for (let i = 0; i < widgets.length; i++) {
          const curBody = (widgets[i].content && widgets[i].content.body) || '';
          const nxtBody = (targetData.widgets[i].content && targetData.widgets[i].content.body) || '';
          if (curBody !== nxtBody) {
            if (!widgets[i].content) widgets[i].content = {};
            widgets[i].content.body = nxtBody;
            changedIds.push(widgets[i].id);
            const ed = document.querySelector(`.markdown-wysiwyg-editor[data-widget-id="${widgets[i].id}"], .markdown-textarea-input[data-widget-id="${widgets[i].id}"]`);
            if (ed) {
              if (ed.classList && ed.classList.contains('markdown-wysiwyg-editor')) {
                if (getMarkdownInputValue(ed) !== nxtBody) {
                  ed.innerHTML = renderEditableMarkdownHtml(nxtBody);
                  updateEditorEmptyState(ed);
                }
              } else if (ed.value !== nxtBody) {
                ed.value = nxtBody;
              }
            }
          }
        }
        changedIds.forEach((wId) => {
          autoAdjustWidgetHeight(wId, false, true);
        });
        if (entry.activeFocus && entry.activeFocus.widgetId) {
          const focusTa = document.querySelector(`.markdown-wysiwyg-editor[data-widget-id="${entry.activeFocus.widgetId}"], .markdown-textarea-input[data-widget-id="${entry.activeFocus.widgetId}"]`);
          if (focusTa) {
            focusTa.focus();
            if (focusTa.classList && focusTa.classList.contains('markdown-wysiwyg-editor')) {
              const targetBlock = focusTa.lastElementChild || focusTa;
              moveCaretIntoElementEnd(focusTa, targetBlock);
              saveEditorSelection(focusTa);
            } else if (typeof focusTa.setSelectionRange === 'function') {
              const len = (focusTa.value || '').length;
              const s = Math.max(0, Math.min(len, entry.activeFocus.start || 0));
              const e = Math.max(s, Math.min(len, entry.activeFocus.end || s));
              focusTa.setSelectionRange(s, e);
              savedMarkdownSelection = { start: s, end: e };
            }
            showFloatingMdToolbar(focusTa);
          }
        }
        compactWidgetsWithDividerBounds();
        syncWidgetCoordinatesFromGrid();
        updateGlassSections();
        markUnsavedState();
        return;
      }

      // 結構或非 text_card 狀態還原：完整同步模型並重建 GridStack
      widgets = targetData.widgets;
      themeConfig = Object.assign(
        {
          theme_id: 'sky',
          glow_color: '#7dd3fc',
          card_radius: '24px',
          bg_style: 'default',
          font_family: 'default',
        },
        targetData.theme_config || {}
      );
      profileData.display_name = targetData.display_name || '';
      profileData.bio = targetData.bio || '';

      hideFloatingMdToolbar();
      applyThemeStyles();
      if (gridInstance && typeof gridInstance.destroy === 'function') {
        try { gridInstance.destroy(false); } catch (e) {}
        gridInstance = null;
      }
      initGrid();
      updateAddCardPaletteState();

      if (isEditing && entry.activeFocus && entry.activeFocus.widgetId) {
        const focusTa = document.querySelector(`.markdown-wysiwyg-editor[data-widget-id="${entry.activeFocus.widgetId}"], .markdown-textarea-input[data-widget-id="${entry.activeFocus.widgetId}"]`);
        if (focusTa) {
          focusTa.focus();
          if (focusTa.classList && focusTa.classList.contains('markdown-wysiwyg-editor')) {
            const targetBlock = focusTa.lastElementChild || focusTa;
            moveCaretIntoElementEnd(focusTa, targetBlock);
            saveEditorSelection(focusTa);
          } else if (typeof focusTa.setSelectionRange === 'function') {
            const len = (focusTa.value || '').length;
            const s = Math.max(0, Math.min(len, entry.activeFocus.start || 0));
            const e = Math.max(s, Math.min(len, entry.activeFocus.end || s));
            focusTa.setSelectionRange(s, e);
            savedMarkdownSelection = { start: s, end: e };
          }
          showFloatingMdToolbar(focusTa);
        }
      }
      markUnsavedState();
    } finally {
      isRestoringHistory = false;
    }
  }

  function undoHistory() {
    if (!isOwner || historyIndex < 0) return false;
    flushPendingTextHistory();
    if (historyIndex <= 0) {
      showToast('已是最早操作紀錄', 'info', 1600);
      return false;
    }
    historyIndex -= 1;
    applyHistorySnapshot(historyStack[historyIndex]);
    showToast('已撤回變更', 'info', 1400);
    return true;
  }

  function redoHistory() {
    if (!isOwner || historyIndex < 0) return false;
    if (historyIndex >= historyStack.length - 1) {
      showToast('已是最新操作紀錄', 'info', 1600);
      return false;
    }
    historyIndex += 1;
    applyHistorySnapshot(historyStack[historyIndex]);
    showToast('已取消撤回', 'info', 1400);
    return true;
  }

  function getHistoryState() {
    return {
      index: historyIndex,
      length: historyStack.length,
    };
  }

  // ==================== 12. 分享彈窗與 QR Code ====================

  function initShareModal() {
    const qrContainer = document.getElementById('qr-code-container');
    if (!qrContainer) return;

    qrContainer.innerHTML = '';
    const targetUrl = profileData.canonical_url || window.location.href.split('?')[0];

    if (typeof QRCode !== 'undefined') {
      try {
        new QRCode(qrContainer, {
          text: targetUrl,
          width: 132,
          height: 132,
          colorDark: '#090d1a',
          colorLight: '#ffffff',
          correctLevel: QRCode.CorrectLevel.M,
        });
      } catch (e) {
        qrContainer.textContent = targetUrl;
      }
    } else {
      qrContainer.textContent = targetUrl;
    }
  }

  // ==================== 13. 後端儲存 API 整合 ====================

  function saveProfileToBackend() {
    // 確保任何正在編輯的輸入框在送出前完成失焦並同步資料
    if (document.activeElement && typeof document.activeElement.blur === 'function') {
      document.activeElement.blur();
    }

    // 同步所有 Markdown 編輯區當前輸入至資料結構
    document.querySelectorAll('.markdown-wysiwyg-editor, .markdown-textarea-input').forEach((ed) => {
      const widgetId = ed.getAttribute('data-widget-id');
      const target = widgets.find((w) => w.id === widgetId);
      if (target) {
        if (!target.content) target.content = {};
        target.content.body = getMarkdownInputValue(ed);
      }
    });

    const saveBtn = document.getElementById('btn-save-profile');
    if (saveBtn) {
      saveBtn.textContent = '儲存中...';
      saveBtn.disabled = true;
    }

    if (isMobileViewport()) {
      if (mobileOrderChanged) {
        normalizeMobileLayoutToDesktop();
      } else {
        // 若於手機端僅編輯文字/連結/主題而未變動卡片順序，完整保留桌面端雙欄 Bento 網格座標與尺寸
        widgets.forEach((w) => {
          const savedGeo = initialDesktopGeometry.get(w.id);
          if (savedGeo) {
            w.x = savedGeo.x;
            w.y = savedGeo.y;
            w.w = savedGeo.w;
            w.h = savedGeo.h;
          }
        });
        sortWidgetsForMobileOrder();
      }
    } else if (gridInstance && gridInstance.engine && gridInstance.engine.nodes) {
      gridInstance.engine.nodes.forEach((node) => {
        const id = node.id;
        const target = widgets.find((w) => w.id === id);
        if (target) {
          target.x = node.x;
          target.y = node.y;
          target.w = node.w;
          target.h = node.h;
        }
      });
      snapshotDesktopGeometry();
      sortWidgetsForMobileOrder();
    }

    // 確保名片卡片保存時帶上 Discord 真實頭像，避免覆蓋成預設 logo
    widgets.forEach((w) => {
      if (w.type === 'profile_header' || w.id === 'header') {
        if (!w.content) w.content = {};
        if (!w.content.avatar_url || w.content.avatar_url === '/static/logo.png') {
          if (profileData.avatar_url && profileData.avatar_url !== '/static/logo.png') {
            w.content.avatar_url = profileData.avatar_url;
          }
        }
      }
    });

    themeConfig.grid_cell_height = GRID_CELL_HEIGHT;

    const payload = {
      username: profileData.username,
      layout_widgets: widgets,
      theme_config: themeConfig,
      display_name: profileData.display_name,
      bio: profileData.bio,
      avatar_url: profileData.avatar_url,
    };

    let apiUrl = '/api/profile/save';
    if (devMode && currentRole === 'visitor') {
      apiUrl += '?role=visitor';
    }

    fetch(apiUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    })
      .then(async (res) => {
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.error || '儲存失敗 (HTTP ' + res.status + ')');
        }
        return data;
      })
      .then((data) => {
        resetSavedSnapshot();
        showToast(data.message || '個人檔案排版已成功儲存！', 'success');
      })
      .catch((err) => {
        showToast(err.message || '儲存失敗，請稍後再試', 'error');
      })
      .finally(() => {
        if (saveBtn) {
          saveBtn.disabled = false;
          updateSaveStateIndicator();
        }
      });
  }

  // ==================== 14. 事件綁定 (Event Listeners) ====================


  // ==================== 2.9 手機版排版正規化至電腦端 (智慧雙欄 Bento Grid 緊湊對齊，杜絕無效空白與圖片裁切) ====================
  function getRecommendedDesktopHeight(w, colWidth = 6) {
    if (!w) return 8;
    if (w.type === 'profile_header') return Math.max(8, Number(w.h) || 8);
    if (w.type === 'divider') return 2;
    if (w.type === 'bot_economy') return 8;
    if (w.type === 'media_embed') {
      if (w.content && w.content.aspect_ratio && (w.content.media_type || 'image') === 'image') {
        return getMediaGridHeightForRatio(w.content.aspect_ratio, colWidth);
      }
      // 6 欄寬 (約 540px) 時 h=12 (288px) 為標準 16:9 黃金比例，完整呈現圖片不裁切；若為 12 欄全寬則需 h=20
      return colWidth >= 10 ? Math.max(20, Number(w.h) || 20) : 12;
    }
    if (w.type === 'social_link') {
      const linkCount = Array.isArray(w.content?.links) ? w.content.links.length : 0;
      return linkCount > 3 ? 8 : 4;
    }
    if (w.type === 'text_card') {
      const rawH = Number(w.h) || 12;
      return Math.max(6, Math.min(32, rawH));
    }
    return Math.max(8, Number(w.h) || 8);
  }

  function packSegmentIntoTwoColumns(segment, startY) {
    if (!segment || segment.length === 0) return startY;
    if (segment.length === 1) {
      const only = segment[0];
      only.x = 0;
      only.y = startY;
      if (only.type === 'media_embed') {
        only.w = 6;
        only.h = getRecommendedDesktopHeight(only, 6);
      } else {
        only.w = 12;
        only.h = getRecommendedDesktopHeight(only, 12);
      }
      return startY + only.h;
    }

    const n = segment.length;
    const heights = segment.map((w) => getRecommendedDesktopHeight(w, 6));
    const totalH = heights.reduce((acc, h) => acc + h, 0);

    // 配合手機版「優先由左上到左下、再往右顯示」順序演算法：
    // 將前半段卡片由上而下配置於左欄 (x=0)，後半段卡片由上而下配置於右欄 (x=6)，並挑選左右欄高度最均衡之切分點
    let bestSplit = Math.max(1, Math.ceil(n / 2));
    let bestDiff = Infinity;
    let prefixH = 0;
    for (let i = 1; i < n; i++) {
      prefixH += heights[i - 1];
      const suffixH = totalH - prefixH;
      const diff = Math.abs(prefixH - suffixH);
      if (diff < bestDiff) {
        bestDiff = diff;
        bestSplit = i;
      }
    }

    let leftY = startY;
    let rightY = startY;
    for (let i = 0; i < n; i++) {
      const w = segment[i];
      const h = heights[i];
      w.w = 6;
      w.h = h;
      if (i < bestSplit) {
        w.x = 0;
        w.y = leftY;
        leftY += h;
      } else {
        w.x = 6;
        w.y = rightY;
        rightY += h;
      }
    }

    return Math.max(leftY, rightY);
  }

  function normalizeMobileLayoutToDesktop() {
    let curY = 0;
    const headerWidget = widgets.find((w) => w.type === 'profile_header');
    if (headerWidget) {
      headerWidget.x = 0;
      headerWidget.y = 0;
      headerWidget.w = 12;
      headerWidget.h = Math.max(8, Number(headerWidget.h) || 8);
      curY = headerWidget.h;
    }

    const nonHeader = widgets.filter((w) => w.type !== 'profile_header');
    let currentSegment = [];
    nonHeader.forEach((w) => {
      if (w.type === 'divider') {
        if (currentSegment.length > 0) {
          curY = packSegmentIntoTwoColumns(currentSegment, curY);
          currentSegment = [];
        }
        w.x = 0;
        w.w = 12;
        w.h = 2;
        w.y = curY;
        curY += 2;
      } else {
        currentSegment.push(w);
      }
    });
    if (currentSegment.length > 0) {
      curY = packSegmentIntoTwoColumns(currentSegment, curY);
    }

    // 同步清理並對齊分隔切點：保留名片下方預設分隔線 (y = header.h)，移除舊單欄造成的殘留無效切點
    const headerBottom = headerWidget ? (Number(headerWidget.h) || 8) : 8;
    themeConfig.section_splits = nonHeader.length > 0 ? [headerBottom] : [];
    themeConfig.section_splits_x = [];

    // 依手機版「優先由左上到左下、再往右顯示」順序演算法排序 widgets
    const ordered = getMobileOrderedWidgets(widgets);
    if (ordered.length === widgets.length) {
      widgets.splice(0, widgets.length, ...ordered);
    }
  }

  // 自動檢測並修復先前因舊版手機端強制單欄化 (全部 w=12) 之版面；絕不覆寫已具備多欄座標之電腦版排版
  function healMobileCorruptedLayout() {
    const nonHeader = widgets.filter((w) => w.type !== 'profile_header' && w.type !== 'divider');
    if (nonHeader.length < 2) return;

    // 僅在所有非名片卡片皆為 x=0 且 w=12 (舊版手機端單欄覆寫殘留) 時才重排為雙欄
    const allFullWidthSingleCol = nonHeader.every(
      (w) => (Number(w.w) || 12) === 12 && (Number(w.x) || 0) === 0
    );

    if (allFullWidthSingleCol) {
      widgets.sort((a, b) => {
        if (a.type === 'profile_header') return -1;
        if (b.type === 'profile_header') return 1;
        return (Number(a.y) || 0) - (Number(b.y) || 0) || (Number(a.x) || 0) - (Number(b.x) || 0);
      });
      mobileOrderChanged = true;
      normalizeMobileLayoutToDesktop();
    } else {
      // 若有圖片卡片已設定 3:4 或 1:1 裁切比例，確保桌面端網格高度與比例一致
      nonHeader.forEach((w) => {
        if (w.type === 'media_embed' && w.content && w.content.aspect_ratio && (w.content.media_type || 'image') === 'image') {
          const ratio = String(w.content.aspect_ratio).trim();
          if ((ratio === '3 / 4' || ratio === '1 / 1') && (Number(w.h) || 12) <= 12) {
            w.h = getMediaGridHeightForRatio(ratio, Number(w.w) || 6);
          }
        }
      });
    }
  }

  function moveWidgetOrder(widgetId, delta) {
    const gridEl = document.getElementById('profile-grid');
    if (!gridEl) return;

    const cardEl = gridEl.querySelector(`.grid-stack-item[gs-id="${widgetId}"]`);
    if (!cardEl || cardEl.getAttribute('gs-no-move') === 'true') {
      showToast('名片資訊固定置頂，無法移動', 'warning');
      return;
    }

    if (delta < 0) {
      // 向上移動
      const prev = cardEl.previousElementSibling;
      if (!prev || prev.getAttribute('gs-no-move') === 'true') {
        showToast('已在最頂端', 'info');
        return;
      }
      gridEl.insertBefore(cardEl, prev);
    } else {
      // 向下移動
      const next = cardEl.nextElementSibling;
      if (!next) {
        showToast('已在最底端', 'info');
        return;
      }
      gridEl.insertBefore(next, cardEl);
    }

    // 依目前 DOM 節點順序更新 widgets 陣列
    const domItems = Array.from(gridEl.querySelectorAll('.grid-stack-item'));
    const orderedIds = domItems.map((el) => el.getAttribute('gs-id'));
    widgets.sort((a, b) => {
      const idxA = orderedIds.indexOf(a.id);
      const idxB = orderedIds.indexOf(b.id);
      return (idxA === -1 ? 999 : idxA) - (idxB === -1 ? 999 : idxB);
    });

    mobileOrderChanged = true;
    normalizeMobileLayoutToDesktop();
    updateGlassSections();
    markUnsavedState();
    pushHistory();
    showToast('已調整卡片順序', 'info');
  }

  // ==================== Apple Liquid Glass 游標動態高光追蹤 ====================
  function setupGlobalSpecularTracking() {
    const container = document.getElementById('profile-container');
    if (!container) return;

    container.addEventListener('mousemove', (e) => {
      const backdrops = document.querySelectorAll('.grid-section-glass-backdrop');
      backdrops.forEach((el) => {
        const rect = el.getBoundingClientRect();
        if (e.clientX >= rect.left - 50 && e.clientX <= rect.right + 50 &&
            e.clientY >= rect.top - 50 && e.clientY <= rect.bottom + 50) {
          const x = ((e.clientX - rect.left) / rect.width) * 100;
          const y = ((e.clientY - rect.top) / rect.height) * 100;
          el.style.setProperty('--mouse-x', `${x.toFixed(1)}%`);
          el.style.setProperty('--mouse-y', `${y.toFixed(1)}%`);
        }
      });

      const cards = document.querySelectorAll('.grid-stack-item-content');
      cards.forEach((el) => {
        const rect = el.getBoundingClientRect();
        if (e.clientX >= rect.left - 30 && e.clientX <= rect.right + 30 &&
            e.clientY >= rect.top - 30 && e.clientY <= rect.bottom + 30) {
          const x = ((e.clientX - rect.left) / rect.width) * 100;
          const y = ((e.clientY - rect.top) / rect.height) * 100;
          el.style.setProperty('--mouse-x', `${x.toFixed(1)}%`);
          el.style.setProperty('--mouse-y', `${y.toFixed(1)}%`);
        }
      });
    }, { passive: true });
  }

  // ==================== 手機觸控拖曳排序支援 ====================
  function setupMobileTouchDrag() {
    const gridEl = document.getElementById('profile-grid');
    if (!gridEl) return;

    let touchDraggedItem = null;
    let initialY = 0;
    let currentY = 0;

    gridEl.addEventListener('touchstart', (e) => {
      const handle = e.target.closest('.card-drag-handle');
      if (!handle || !isEditing) return;

      const item = handle.closest('.grid-stack-item');
      if (!item || item.getAttribute('gs-no-move') === 'true') return;

      e.preventDefault();

      const touch = e.touches[0];
      touchDraggedItem = item;
      initialY = touch.clientY;
      currentY = touch.clientY;

      item.classList.add('is-touch-dragging');
      item.style.zIndex = '999';
      item.style.opacity = '0.85';
      item.style.boxShadow = '0 12px 30px rgba(0,0,0,0.6)';
    }, { passive: false });

    gridEl.addEventListener('touchmove', (e) => {
      if (!touchDraggedItem) return;
      e.preventDefault();

      const touch = e.touches[0];
      currentY = touch.clientY;
      const diffY = currentY - initialY;
      touchDraggedItem.style.transform = `translateY(${diffY}px) scale(1.02)`;

      touchDraggedItem.style.pointerEvents = 'none';
      const elemBelow = document.elementFromPoint(touch.clientX, touch.clientY);
      touchDraggedItem.style.pointerEvents = '';

      const targetItem = elemBelow?.closest('.grid-stack-item');
      if (targetItem && targetItem !== touchDraggedItem && targetItem.getAttribute('gs-no-move') !== 'true') {
        const rect = targetItem.getBoundingClientRect();
        const midY = rect.top + rect.height / 2;
        if (currentY < midY) {
          targetItem.parentNode.insertBefore(touchDraggedItem, targetItem);
        } else {
          targetItem.parentNode.insertBefore(touchDraggedItem, targetItem.nextSibling);
        }
      }
    }, { passive: false });

    const finishTouchDrag = () => {
      if (!touchDraggedItem) return;
      touchDraggedItem.classList.remove('is-touch-dragging');
      touchDraggedItem.style.zIndex = '';
      touchDraggedItem.style.opacity = '';
      touchDraggedItem.style.boxShadow = '';
      touchDraggedItem.style.transform = '';
      touchDraggedItem = null;

      // 依目前 DOM 順序重整 widgets
      const domItems = Array.from(gridEl.querySelectorAll('.grid-stack-item'));
      const orderedIds = domItems.map((el) => el.getAttribute('gs-id'));
      widgets.sort((a, b) => {
        const idxA = orderedIds.indexOf(a.id);
        const idxB = orderedIds.indexOf(b.id);
        return (idxA === -1 ? 999 : idxA) - (idxB === -1 ? 999 : idxB);
      });

      mobileOrderChanged = true;
      normalizeMobileLayoutToDesktop();
      updateGlassSections();
      markUnsavedState();
      pushHistory();
      showToast('已更新卡片順序', 'info');
    };

    gridEl.addEventListener('touchend', finishTouchDrag);
    gridEl.addEventListener('touchcancel', finishTouchDrag);
  }

  function setupEvents() {
    // 1. 模式分段切換器 [ 編輯模式 | 預覽效果 ] (含容器事件委派與按鈕綁定，杜絕點擊未觸發鎖定)
    const modeToggle = document.getElementById('mode-toggle');
    if (modeToggle) {
      modeToggle.addEventListener('click', function (e) {
        const optionBtn = e.target.closest('.toggle-option');
        if (!optionBtn) return;
        const mode = optionBtn.getAttribute('data-mode');
        if (mode === 'edit') {
          applyModeState(true);
        } else if (mode === 'preview') {
          applyModeState(false);
        }
      });
    }

    const btnEdit = document.getElementById('btn-mode-edit');
    const btnPreview = document.getElementById('btn-mode-preview');

    if (btnEdit) {
      btnEdit.addEventListener('click', function (e) {
        e.stopPropagation();
        applyModeState(true);
      });
    }
    if (btnPreview) {
      btnPreview.addEventListener('click', function (e) {
        e.stopPropagation();
        applyModeState(false);
      });
    }

    // 2. 儲存變更按鈕
    const btnSave = document.getElementById('btn-save-profile');
    if (btnSave) {
      btnSave.addEventListener('click', saveProfileToBackend);
    }

    // 3. 底部「新增卡片」按鈕 (展開縮小版互動 Palette)
    const btnAddCard = document.getElementById('btn-add-card');
    if (btnAddCard) {
      btnAddCard.addEventListener('click', function () {
        updateAddCardPaletteState();
        openModal('modal-add-card');
      });
    }

    // 4. 卡片內部專屬操作 (設定連結、刪除卡片、旋轉分隔線、HackMD 格式套用、編輯/預覽切換)
    const gridEl = document.getElementById('profile-grid');
    if (gridEl) {
      gridEl.addEventListener('click', function (e) {
        // 4.0 自訂標籤 (Hashtag) 新增與刪除
        const addTagBtn = e.target.closest('.btn-add-hashtag');
        if (addTagBtn) {
          e.preventDefault();
          e.stopPropagation();
          const widgetId = addTagBtn.getAttribute('data-widget-id');
          const widget = widgets.find((w) => w.id === widgetId);
          if (widget) {
            if (!widget.content) widget.content = {};
            if (!Array.isArray(widget.content.hashtags)) {
              widget.content.hashtags = widget.content.badge ? [widget.content.badge] : ['炙彗社群', '次世代機器人'];
            }
            if (widget.content.hashtags.length >= 5) {
              showToast('自訂標籤已達上限 (最多 5 個)', 'warning');
              return;
            }
            widget.content.hashtags.push('新標籤');
            refreshCardContent(widgetId);
            markUnsavedState();
            pushHistory();
            setTimeout(() => {
              const cardEl = document.querySelector(`.grid-stack-item[gs-id="${widgetId}"]`);
              const tagTexts = cardEl?.querySelectorAll('.header-hashtags-list .hashtag-text');
              if (tagTexts && tagTexts.length > 0) {
                const lastTag = tagTexts[tagTexts.length - 1];
                lastTag.focus();
                const range = document.createRange();
                range.selectNodeContents(lastTag);
                const sel = window.getSelection();
                sel.removeAllRanges();
                sel.addRange(range);
              }
            }, 60);
          }
          return;
        }

        const removeTagBtn = e.target.closest('.btn-remove-tag');
        if (removeTagBtn) {
          e.preventDefault();
          e.stopPropagation();
          const widgetId = removeTagBtn.getAttribute('data-widget-id');
          const tagIdx = parseInt(removeTagBtn.getAttribute('data-tag-index'), 10);
          const widget = widgets.find((w) => w.id === widgetId);
          if (widget && Array.isArray(widget.content?.hashtags)) {
            widget.content.hashtags.splice(tagIdx, 1);
            refreshCardContent(widgetId);
            markUnsavedState();
            pushHistory();
          }
          return;
        }

        // 4.01 剪刀分離/合併兩區塊 (支援上下水平與左右垂直雙向分離，官網 24px 間距)
        const scissorBtn = e.target.closest('.btn-scissor-split');
        if (scissorBtn) {
          e.preventDefault();
          e.stopPropagation();
          const cutDir = scissorBtn.getAttribute('data-cut-dir');
          if (cutDir === 'v') {
            const cutKey = scissorBtn.getAttribute('data-cut-key');
            if (!Array.isArray(themeConfig.section_splits_x)) {
              themeConfig.section_splits_x = [];
            }
            const parts = String(cutKey || '').split('_');
            const targetCutX = parseInt(parts[0], 10);
            const activeWidgets = widgets.filter((w) => w.type !== 'divider');
            const splits = Array.isArray(themeConfig.section_splits) ? themeConfig.section_splits : [];
            const targetBandIdx = parts.length === 2 ? parseInt(parts[1], 10) : NaN;
            // 移除與目標區段重疊之任何相同 X 切點鍵值
            let matchedBandStart = 0;
            let matchedBandEnd = 999999;
            if (!isNaN(targetBandIdx)) {
              const sortedSplits = [...splits].map(Number).filter((s) => !isNaN(s) && s > 0).sort((a, b) => a - b);
              for (const s of sortedSplits) {
                if (s <= targetBandIdx) matchedBandStart = s;
                else { matchedBandEnd = s; break; }
              }
            }
            const existingIdx = themeConfig.section_splits_x.findIndex((k) => {
              if (k === cutKey) return true;
              const kp = String(k).split('_');
              const kx = parseInt(kp[0], 10);
              const ky = parseInt(kp[1], 10);
              return kx === targetCutX && !isNaN(ky) && ky >= matchedBandStart && ky < matchedBandEnd;
            });
            if (existingIdx !== -1) {
              themeConfig.section_splits_x = themeConfig.section_splits_x.filter((k) => {
                const kp = String(k).split('_');
                const kx = parseInt(kp[0], 10);
                const ky = parseInt(kp[1], 10);
                return !(kx === targetCutX && !isNaN(ky) && ky >= matchedBandStart && ky < matchedBandEnd);
              });
              showToast('已合併左右區塊', 'info');
            } else if (!isNaN(targetCutX)) {
              const bandWidgets = activeWidgets.filter((w) => {
                const wy = w.y !== undefined ? Number(w.y) : 0;
                return wy >= matchedBandStart && wy < matchedBandEnd;
              });
              if (!isAlignedVerticalCut(targetCutX, bandWidgets)) {
                showToast('請先對齊同一垂直線上的區塊邊界再分離', 'warning');
                return;
              }
              themeConfig.section_splits_x.push(cutKey);
              showToast('已分離左右區塊 (官網標準 24px 間距)', 'success');
            }
            updateGlassSections();
            markUnsavedState();
            pushHistory();
          } else {
            const cutY = parseInt(scissorBtn.getAttribute('data-cut-y'), 10);
            if (!isNaN(cutY)) {
              if (!Array.isArray(themeConfig.section_splits)) {
                themeConfig.section_splits = [];
              }
              const idx = themeConfig.section_splits.indexOf(cutY);
              if (idx !== -1) {
                themeConfig.section_splits.splice(idx, 1);
                showToast('已合併上下區塊', 'info');
              } else {
                const activeWidgets = widgets.filter((w) => w.type !== 'divider');
                if (!isAlignedHorizontalCut(cutY, activeWidgets, themeConfig.section_splits)) {
                  showToast('請先對齊同一水平線上的區塊邊界再分離', 'warning');
                  return;
                }
                // 若原先所屬區段已啟用垂直分離，水平分離後為下半區段自動繼承合法之垂直分離
                const sortedPrev = [...themeConfig.section_splits].sort((a, b) => a - b);
                let prevSplit = 0;
                let nextSplit = 999999;
                for (const s of sortedPrev) {
                  if (s < cutY) prevSplit = s;
                  else if (s > cutY) { nextSplit = s; break; }
                }
                const lowerWidgets = activeWidgets.filter((w) => {
                  const wy = w.y !== undefined ? Number(w.y) : 0;
                  return wy >= cutY && wy < nextSplit;
                });
                const inheritedKeys = [];
                if (Array.isArray(themeConfig.section_splits_x)) {
                  themeConfig.section_splits_x.forEach((k) => {
                    const kp = String(k).split('_');
                    const kx = parseInt(kp[0], 10);
                    const ky = parseInt(kp[1], 10);
                    if (!isNaN(kx) && !isNaN(ky) && ky >= prevSplit && ky < cutY) {
                      if (canKeepVerticalSplit(kx, lowerWidgets, cutY, nextSplit)) {
                        inheritedKeys.push(`${kx}_${cutY}`);
                      }
                    }
                  });
                }

                themeConfig.section_splits.push(cutY);
                themeConfig.section_splits.sort((a, b) => a - b);
                if (inheritedKeys.length > 0) {
                  if (!Array.isArray(themeConfig.section_splits_x)) themeConfig.section_splits_x = [];
                  inheritedKeys.forEach((nk) => {
                    if (!themeConfig.section_splits_x.includes(nk)) themeConfig.section_splits_x.push(nk);
                  });
                }
                showToast('已分離上下區塊 (官網標準 24px 間距)', 'success');
              }
              updateGlassSections();
              markUnsavedState();
              pushHistory();
            }
          }
          return;
        }

        // 4.01 手機端卡片上下移動排序
        const moveUpBtn = e.target.closest('.btn-move-up');
        if (moveUpBtn) {
          e.preventDefault();
          e.stopPropagation();
          const id = moveUpBtn.getAttribute('data-id');
          moveWidgetOrder(id, -1);
          return;
        }

        const moveDownBtn = e.target.closest('.btn-move-down');
        if (moveDownBtn) {
          e.preventDefault();
          e.stopPropagation();
          const id = moveDownBtn.getAttribute('data-id');
          moveWidgetOrder(id, 1);
          return;
        }

        // 4.02 社群區塊快速新增連結
        const addSocialBtn = e.target.closest('.btn-add-social-btn');
        if (addSocialBtn) {
          e.preventDefault();
          e.stopPropagation();
          const wId = addSocialBtn.getAttribute('data-widget-id');
          if (wId) {
            openSocialButtonModal(wId, null);
          }
          return;
        }

        // 4.03 社群按鈕獨立刪除
        const removeSocialBtn = e.target.closest('.btn-remove-social-btn');
        if (removeSocialBtn) {
          e.preventDefault();
          e.stopPropagation();
          const wId = removeSocialBtn.getAttribute('data-widget-id');
          const lId = removeSocialBtn.getAttribute('data-link-id');
          const targetWidget = widgets.find((w) => w.id === wId);
          const links = targetWidget && targetWidget.type === 'social_link' && Array.isArray(targetWidget.content?.links)
            ? targetWidget.content.links
            : null;
          const targetLink = links ? links.find((l) => l.id === lId) : null;
          if (!targetLink) return;
          const linkLabel = String(targetLink.label || targetLink.platform || '此社群連結').trim();
          showConfirmModal({
            title: '確認刪除社群按鈕',
            message: `確定要刪除「${linkLabel}」社群連結按鈕嗎？此操作將自卡片移除該按鈕，儲存後生效。`,
            confirmText: '確認刪除',
            cancelText: '取消',
            onConfirm: () => {
              const latestWidget = widgets.find((w) => w.id === wId);
              if (latestWidget && latestWidget.type === 'social_link' && Array.isArray(latestWidget.content?.links)) {
                const lIdx = latestWidget.content.links.findIndex((l) => l.id === lId);
                if (lIdx !== -1) {
                  latestWidget.content.links.splice(lIdx, 1);
                  refreshCardContent(wId);
                  debouncedAutoAdjustWidgetHeight(wId);
                  markUnsavedState();
                  pushHistory();
                  showToast('已移除社群連結', 'info');
                }
              }
            },
          });
          return;
        }

        // 4.04 編輯模式下點擊單一社群按鈕開啟按鈕編輯
        if (isEditing) {
          const socialWrap = e.target.closest('.social-btn-wrap');
          if (socialWrap && !wasDraggingSocialBtn) {
            e.preventDefault();
            e.stopPropagation();
            const wId = socialWrap.getAttribute('data-widget-id');
            const lId = socialWrap.getAttribute('data-link-id');
            if (wId && lId) {
              openSocialButtonModal(wId, lId);
            }
            return;
          }
        }

        // 4.1 設定連結
        const editBtn = e.target.closest('.btn-edit-card');
        if (editBtn) {
          const id = editBtn.getAttribute('data-id');
          openEditModal(id);
          return;
        }

        // 4.1.1 編輯模式下點擊圖片區快速開啟裁切與縮放設定
        const mediaImageEl = e.target.closest('.media-image-holder');
        if (mediaImageEl && isEditing && !isGridDragging && !e.target.closest('[data-inline-edit]')) {
          const cardItem = mediaImageEl.closest('.grid-stack-item');
          const id = cardItem ? cardItem.getAttribute('gs-id') : null;
          if (id) {
            openEditModal(id);
            return;
          }
        }

        // 4.2 刪除卡片 (個人基礎資訊卡片禁用刪除)
        const delBtn = e.target.closest('.card-control-btn-del');
        if (delBtn) {
          const id = delBtn.getAttribute('data-id');
          const target = widgets.find((w) => w.id === id);
          if (target && target.type === 'profile_header') {
            showToast('個人基礎資訊卡片為必備項目，無法刪除', 'warning');
            return;
          }
          showConfirmModal({
            title: '確認刪除卡片',
            message: '確定要刪除這張卡片嗎？此操作將自畫布移除該卡片，儲存後生效。',
            confirmText: '確認刪除',
            cancelText: '取消',
            onConfirm: () => {
              deleteCard(id);
            },
          });
          return;
        }

        // 4.3 旋轉分隔線 90° (短按分隔線直接旋轉)
        const dividerEl = e.target.closest('.widget-divider-container');
        if (dividerEl && isEditing) {
          if (e.target.closest('.card-control-btn-del')) return;
          const id = dividerEl.getAttribute('data-widget-id');
          if (id) {
            rotateDivider(id);
            return;
          }
        }

        const rotateBtn = e.target.closest('.btn-rotate-divider');
        if (rotateBtn) {
          const id = rotateBtn.getAttribute('data-id');
          if (id) rotateDivider(id);
          return;
        }
      });

      // 4.4.5 獨立懸浮 Markdown 工具列：僅在編輯支援 Markdown 的文字時跳出，失焦自動收合
      const syncSelectionFromEditor = (ed) => {
        if (!ed || ed !== activeMarkdownTextarea) return;
        if (ed.classList && ed.classList.contains('markdown-wysiwyg-editor')) {
          saveEditorSelection(ed);
          updateToolbarActiveStates(ed);
        } else {
          savedMarkdownSelection = {
            start: typeof ed.selectionStart === 'number' ? ed.selectionStart : 0,
            end: typeof ed.selectionEnd === 'number' ? ed.selectionEnd : 0,
          };
        }
      };

      gridEl.addEventListener('focusin', function (e) {
        const mdInput = e.target.closest('[data-markdown-input="true"]');
        if (mdInput && isEditing) {
          showFloatingMdToolbar(mdInput);
        }
      });

      gridEl.addEventListener('focusout', function (e) {
        const mdInput = e.target.closest('[data-markdown-input="true"]');
        if (!mdInput) return;
        setTimeout(() => {
          if (isDraggingMdToolbar || isInteractingWithColorPicker || isInteractingWithLinkPopover) return;
          const toolbar = getFloatingMdToolbarEl();
          const activeEl = document.activeElement;
          const stayedInMdInput = activeEl && typeof activeEl.closest === 'function' && activeEl.closest('[data-markdown-input="true"]');
          const stayedInToolbar = toolbar && activeEl && typeof toolbar.contains === 'function' && toolbar.contains(activeEl);
          if (!stayedInMdInput && !stayedInToolbar) {
            hideFloatingMdToolbar();
          }
        }, 80);
      });

      ['select', 'keyup', 'mouseup'].forEach((evName) => {
        gridEl.addEventListener(evName, function (e) {
          const mdInput = e.target.closest('[data-markdown-input="true"]');
          if (mdInput) {
            syncSelectionFromEditor(mdInput);
            if (isMobileViewport()) {
              positionFloatingMdToolbar({ revealCaret: false });
            }
          }
        });
      });

      gridEl.addEventListener('compositionstart', function (e) {
        if (e.target && e.target.closest && e.target.closest('.markdown-wysiwyg-editor')) {
          isComposingEditor = true;
        }
      });

      gridEl.addEventListener('compositionend', function (e) {
        const editor = e.target && e.target.closest ? e.target.closest('.markdown-wysiwyg-editor') : null;
        if (!editor) return;
        isComposingEditor = false;
        handleEditorLiveMarkdownInput(editor, e);
        syncEditorToModelAndUi(editor, false, { revealCaret: true });
        scheduleTextHistoryPush();
      });

      // 即時待辦清單核取方塊勾選同步
      gridEl.addEventListener('change', function (e) {
        const target = e.target;
        if (target && target.tagName === 'INPUT' && target.type === 'checkbox') {
          const editor = target.closest('.markdown-wysiwyg-editor');
          if (editor) {
            if (target.checked) target.setAttribute('checked', '');
            else target.removeAttribute('checked');
            syncEditorToModelAndUi(editor, true);
          }
        }
      });

      // 攔截外部剪貼簿貼上：保留純文字與 Markdown 語法轉換，過濾外部污染樣式
      gridEl.addEventListener('paste', function (e) {
        const editor = e.target && e.target.closest ? e.target.closest('.markdown-wysiwyg-editor') : null;
        if (!editor || !isEditing || !e.clipboardData) return;
        e.preventDefault();
        const plain = e.clipboardData.getData('text/plain') || '';
        const range = restoreEditorSelection(editor) || getEditorSelectionRange(editor);
        if (!range) return;
        range.deleteContents();
        const looksMarkdown = /(^#{1,6}\s|^\s*[-*+]\s|^\s*\d+\.\s|\*\*[^*]+\*\*|~~[^~]+~~|\[[^\]]+\]\([^)]+\))/m.test(plain);
        if (looksMarkdown) {
          const tmp = document.createElement('div');
          tmp.innerHTML = renderEditableMarkdownHtml(plain);
          const frag = document.createDocumentFragment();
          let lastInserted = null;
          while (tmp.firstChild) {
            lastInserted = tmp.firstChild;
            frag.appendChild(tmp.firstChild);
          }
          range.insertNode(frag);
          if (lastInserted) moveCaretIntoElementEnd(editor, lastInserted);
        } else {
          const txtNode = document.createTextNode(plain);
          range.insertNode(txtNode);
          setEditorSelectionRange(editor, txtNode, txtNode.nodeValue.length);
        }
        syncEditorToModelAndUi(editor, true);
      });

      // 監聽富文本編輯器輸入：即時自動渲染 Markdown 語法並同步至資料模型
      gridEl.addEventListener('input', function (e) {
        const target = e.target;
        const wysiwyg = target && target.closest ? target.closest('.markdown-wysiwyg-editor') : null;
        if (wysiwyg) {
          if (!isComposingEditor && !e.isComposing) {
            handleEditorLiveMarkdownInput(wysiwyg, e);
          }
          syncEditorToModelAndUi(wysiwyg, false, { revealCaret: true });
          scheduleTextHistoryPush();
          return;
        }
        if (target && target.classList.contains('markdown-textarea-input')) {
          const widgetId = target.getAttribute('data-widget-id');
          const widget = widgets.find((w) => w.id === widgetId);
          if (widget) {
            if (!widget.content) widget.content = {};
            widget.content.body = target.value;
            syncSelectionFromEditor(target);
            debouncedAutoAdjustWidgetHeight(widgetId);
            markUnsavedState();
            scheduleTextHistoryPush();
            positionFloatingMdToolbar({ revealCaret: true });
          }
        }
      });

      // 支援 Markdown 編輯區快捷鍵 (Ctrl/Cmd + B 粗體, I 斜體, K 超連結) 與清單/表格鍵盤手感
      gridEl.addEventListener('keydown', function (e) {
        const wysiwyg = e.target && e.target.closest ? e.target.closest('.markdown-wysiwyg-editor') : null;
        if (wysiwyg) {
          handleWysiwygKeyDown(wysiwyg, e);
          return;
        }
        const ta = e.target.closest('.markdown-textarea-input');
        if (ta && (e.ctrlKey || e.metaKey) && !e.altKey) {
          const k = String(e.key || '').toLowerCase();
          let fmt = null;
          if (k === 'b') fmt = 'bold';
          else if (k === 'i') fmt = 'italic';
          else if (k === 'k') fmt = 'link';
          if (fmt) {
            e.preventDefault();
            e.stopPropagation();
            applyMarkdownFormatting(ta, fmt);
            const wItem = ta.closest('.grid-stack-item');
            const wId = wItem?.getAttribute('gs-id');
            if (wId) debouncedAutoAdjustWidgetHeight(wId);
            markUnsavedState();
            return;
          }
        }
      });

      // 4.6 社群矩陣按鈕在區域內自由拖動排序 (支援跨行與同列精準插入，絕無晃動與異常增高)
      let draggedWidgetId = null;
      let wasDraggingSocialBtn = false;

      gridEl.addEventListener('dragstart', function (e) {
        const btnWrap = e.target.closest('.social-btn-wrap');
        if (btnWrap && isEditing) {
          wasDraggingSocialBtn = true;
          draggedSocialBtn = btnWrap;
          draggedWidgetId = btnWrap.getAttribute('data-widget-id');
          btnWrap.classList.add('is-dragging-social-btn');
          if (e.dataTransfer) {
            e.dataTransfer.setData('text/plain', 'social-btn');
            e.dataTransfer.effectAllowed = 'move';
          }
        }
      });

      gridEl.addEventListener('dragover', function (e) {
        if (!draggedSocialBtn) return;
        const container = e.target.closest('.social-buttons-container');
        if (!container) return;

        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';

        const btnWraps = Array.from(container.querySelectorAll('.social-btn-wrap:not(.is-dragging-social-btn)'));
        if (btnWraps.length === 0) {
          if (container.lastElementChild !== draggedSocialBtn) {
            container.appendChild(draggedSocialBtn);
          }
          return;
        }

        // 依滑鼠座標找到最佳插入點 (支援拖曳到下一行或行首行尾)
        let afterElement = null;
        for (const child of btnWraps) {
          const box = child.getBoundingClientRect();
          const isAbove = e.clientY < box.top;
          const isSameLine = e.clientY >= box.top && e.clientY <= box.bottom;
          const isLeft = e.clientX < box.left + box.width / 2;

          if (isAbove || (isSameLine && isLeft)) {
            afterElement = child;
            break;
          }
        }

        if (afterElement) {
          if (draggedSocialBtn.nextSibling !== afterElement) {
            container.insertBefore(draggedSocialBtn, afterElement);
          }
        } else {
          if (container.lastElementChild !== draggedSocialBtn) {
            container.appendChild(draggedSocialBtn);
          }
        }
      });

      gridEl.addEventListener('dragend', function (e) {
        if (draggedSocialBtn) {
          draggedSocialBtn.classList.remove('is-dragging-social-btn');
          if (draggedWidgetId) {
            const widget = widgets.find((w) => w.id === draggedWidgetId);
            const container = document.querySelector(`.grid-stack-item[gs-id="${draggedWidgetId}"] .social-buttons-container`);
            if (widget && container && Array.isArray(widget.content?.links)) {
              const reorderedIds = Array.from(container.querySelectorAll('.social-btn-wrap')).map((el) => el.getAttribute('data-link-id'));
              widget.content.links.sort((a, b) => {
                const idxA = reorderedIds.indexOf(a.id);
                const idxB = reorderedIds.indexOf(b.id);
                return (idxA === -1 ? 999 : idxA) - (idxB === -1 ? 999 : idxB);
              });
              markUnsavedState();
              pushHistory();
            }
          }
          draggedSocialBtn = null;
          draggedWidgetId = null;
          setTimeout(() => {
            wasDraggingSocialBtn = false;
          }, 150);
        }
      });
    }

    // 5. 新增卡片視覺互動 Palette 拖曳與點擊初始化
    setupPaletteDragAndDrop();

    // 6. Panel 同款確認視窗按鈕綁定
    const modalConfirmOk = document.getElementById('modal-confirm-ok');
    if (modalConfirmOk) {
      modalConfirmOk.addEventListener('click', function () {
        const cb = pendingConfirmCallback;
        closeModal('modal-confirm');
        if (typeof cb === 'function') {
          cb();
        }
      });
    }

    // 7. 確定儲存卡片設定 Modal
    const btnConfirmEdit = document.getElementById('btn-confirm-edit-card');
    if (btnConfirmEdit) {
      btnConfirmEdit.addEventListener('click', saveCardFromModal);
    }

    // 8. 外觀主題 Modal、色盤與字型預覽選擇切換
    const btnThemeModal = document.getElementById('btn-theme-modal');
    if (btnThemeModal) {
      btnThemeModal.addEventListener('click', function () {
        document.querySelectorAll('.color-swatch').forEach((swatch) => {
          if (swatch.getAttribute('data-color') === themeConfig.glow_color) {
            swatch.classList.add('active');
          } else {
            swatch.classList.remove('active');
          }
        });
        const radiusSelect = document.getElementById('theme-radius-select');
        if (radiusSelect) radiusSelect.value = themeConfig.card_radius || '24px';

        const curFont = themeConfig.font_family === '851' ? '851' : 'default';
        document.querySelectorAll('#theme-font-group .font-option-card').forEach((card) => {
          const matched = card.getAttribute('data-font') === curFont;
          card.classList.toggle('active', matched);
          card.setAttribute('aria-checked', matched ? 'true' : 'false');
        });
        ensure851FontLoaded({ notifyOnError: false });
        openModal('modal-theme');
      });
    }

    document.querySelectorAll('.color-swatch').forEach((swatch) => {
      swatch.addEventListener('click', function () {
        document.querySelectorAll('.color-swatch').forEach((s) => s.classList.remove('active'));
        this.classList.add('active');
      });
    });

    document.querySelectorAll('#theme-font-group .font-option-card').forEach((card) => {
      card.addEventListener('click', function () {
        document.querySelectorAll('#theme-font-group .font-option-card').forEach((c) => {
          c.classList.remove('active');
          c.setAttribute('aria-checked', 'false');
        });
        this.classList.add('active');
        this.setAttribute('aria-checked', 'true');
        const chosen = this.getAttribute('data-font') === '851' ? '851' : 'default';
        document.body.classList.toggle('profile-font-851', chosen === '851');
        if (chosen === '851') {
          ensure851FontLoaded({ notifyOnError: true });
        }
      });
    });

    const btnApplyTheme = document.getElementById('btn-apply-theme');
    if (btnApplyTheme) {
      btnApplyTheme.addEventListener('click', function () {
        const activeSwatch = document.querySelector('.color-swatch.active');
        if (activeSwatch) {
          themeConfig.glow_color = activeSwatch.getAttribute('data-color');
        }
        const radiusSelect = document.getElementById('theme-radius-select');
        if (radiusSelect) {
          themeConfig.card_radius = radiusSelect.value;
        }
        const activeFontCard = document.querySelector('#theme-font-group .font-option-card.active');
        if (activeFontCard) {
          const chosenFont = activeFontCard.getAttribute('data-font');
          themeConfig.font_family = chosenFont === '851' ? '851' : 'default';
        }
        applyThemeStyles();
        checkMarkdownCardsAutoHeight();
        updateGlassSections();
        markUnsavedState();
        pushHistory();
        closeModal('modal-theme');
        showToast('已套用外觀主題與字型設定 (請記得儲存變更)', 'success');
      });
    }

    // 9. 頂部操作列「分享主頁」按鈕
    const actionBtnShare = document.getElementById('action-btn-share');
    if (actionBtnShare) {
      actionBtnShare.addEventListener('click', function () {
        initShareModal();
        openModal('modal-share');
      });
    }

    // 9.9 獨立操作列「?」導覽教學按鈕
    const actionBtnTour = document.getElementById('action-btn-tour');
    if (actionBtnTour) {
      actionBtnTour.addEventListener('click', function (e) {
        e.preventDefault();
        if (!isEditing && isOwner) {
          setViewMode('edit');
        }
        startSpotlightTour(true);
      });
    }

    // 10. 獨立操作列「複製連結」按鈕
    const actionBtnCopy = document.getElementById('action-btn-copy');
    if (actionBtnCopy) {
      actionBtnCopy.addEventListener('click', function () {
        const url = this.getAttribute('data-url') || profileData.canonical_url;
        copyToClipboard(url, this, '已複製連結', '已複製個人主頁連結至剪貼簿');
      });
    }

    // 11. 分享 Modal 內的複製網址與宣傳文案按鈕
    const btnShareCopyUrl = document.getElementById('btn-share-copy-url');
    if (btnShareCopyUrl) {
      btnShareCopyUrl.addEventListener('click', function () {
        const input = document.getElementById('share-link-input');
        if (input) {
          copyToClipboard(input.value, this, '已複製網址', '已複製個人主頁網址');
        }
      });
    }

    const btnShareCopyPromo = document.getElementById('btn-share-copy-promo');
    if (btnShareCopyPromo) {
      btnShareCopyPromo.addEventListener('click', function () {
        const input = document.getElementById('share-promo-input');
        if (input) {
          copyToClipboard(input.value, this, '已複製文案', '已複製 Discord 宣傳推廣文案');
        }
      });
    }

    // 12. Modal 關閉按鈕綁定
    document.querySelectorAll('[data-close]').forEach((btn) => {
      btn.addEventListener('click', function () {
        const targetId = this.getAttribute('data-close');
        closeModal(targetId);
      });
    });

    // 13. 修復滑鼠在編輯視窗外放開時異常關閉 (嚴格分離 mousedown 與 mouseup 來源)
    document.querySelectorAll('.modal-overlay').forEach((overlay) => {
      let isMouseDownOnBackdrop = false;

      overlay.addEventListener('mousedown', function (e) {
        isMouseDownOnBackdrop = (e.target === this);
      });

      overlay.addEventListener('mouseup', function (e) {
        if (isMouseDownOnBackdrop && e.target === this) {
          closeModal(this.id);
        }
        isMouseDownOnBackdrop = false;
      });
    });

    // 14. 編輯彈窗單行輸入框按 Enter 確認送出 (嚴格 IME 組字安全檢查)
    const editCardFormContainer = document.getElementById('edit-card-form-container');
    if (editCardFormContainer) {
      editCardFormContainer.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter') return;
        const target = e.target;
        if (!target || target.tagName !== 'INPUT' || target.type === 'checkbox') return;
        if (e.isComposing || e.keyCode === 229) return;
        e.preventDefault();
        saveCardFromModal();
      });
    }

    // 15. 全域鍵盤快捷鍵：Esc 關閉彈窗、Ctrl/Cmd + S 快速儲存、Ctrl/Cmd + Z 撤回、Ctrl/Cmd + Shift + Z 取消撤回
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !isTourActive) {
        const linkPopover = document.getElementById('md-link-popover');
        if (linkPopover && !linkPopover.hidden) {
          e.preventDefault();
          closeMdLinkPopover();
          return;
        }
        const colorPopover = document.getElementById('md-color-popover');
        if (colorPopover && !colorPopover.hidden) {
          e.preventDefault();
          closeMdColorPopover();
          return;
        }
        const activeModals = Array.from(document.querySelectorAll('.modal-overlay.active'));
        if (activeModals.length > 0) {
          e.preventDefault();
          closeModal(activeModals[activeModals.length - 1].id);
        }
        return;
      }

      if ((e.ctrlKey || e.metaKey) && !e.altKey) {
        const keyLower = String(e.key || '').toLowerCase();
        if (keyLower === 's') {
          if (isOwner) {
            e.preventDefault();
            saveProfileToBackend();
          }
          return;
        }

        if (keyLower === 'z' && isOwner && !isTourActive) {
          const activeModals = document.querySelectorAll('.modal-overlay.active');
          if (activeModals.length > 0) return; // 彈窗表單內維持原生輸入行為
          e.preventDefault();
          e.stopPropagation();
          if (e.shiftKey) {
            redoHistory();
          } else {
            undoHistory();
          }
        }
      }
    });

    // 16. 防止未儲存變更時誤關分頁或重整遺失排版
    window.addEventListener('beforeunload', function (e) {
      if (isOwner && hasUnsavedChanges) {
        e.preventDefault();
        e.returnValue = '';
      }
    });
  }

  // ==================== 14. 首次登入編輯介面聚光燈導覽 (Spotlight Tour) ====================
  let currentTourStep = 0;
  let isTourActive = false;

  const TOUR_STEPS = [
    {
      target: () => document.querySelector('.widget-profile-header')?.closest('.grid-stack-item') || document.querySelector('.widget-profile-header'),
      title: '個人名片區塊',
      desc: '這是你的核心個人名片（永久置頂）。點擊暱稱、簡介或標籤可直接輸入修改文字，拖曳右下角把手可自由調整寬度與高度。',
    },
    {
      target: () => {
        // 核心例外處理：優先聚焦文字區塊 (Markdown)；若已被刪除，智慧退回第一個非置頂的可移動卡片；若畫布全空，退回整張畫布 #profile-grid
        const textCard = document.querySelector('.widget-text-card')?.closest('.grid-stack-item');
        if (textCard) return textCard;
        const anyMovable = document.querySelector('.grid-stack-item:not([gs-no-move="true"])');
        if (anyMovable) return anyMovable;
        const anyCard = document.querySelector('.grid-stack-item');
        if (anyCard) return anyCard;
        return document.getElementById('profile-grid');
      },
      title: '自由排版與內容區塊',
      desc: '文字區塊支援 Markdown 格式與即時編輯；卡片可自由拖曳調整排列順序，亦可拖曳邊框縮放大小。',
    },
    {
      target: () => document.getElementById('btn-add-card'),
      title: '新增豐富卡片',
      desc: '點擊可開啟卡片面板，包含文字區塊、社群連結、圖片或YouTube嵌入及經濟數據，支援直接點擊新增或拖曳至畫布。',
    },
    {
      target: () => document.getElementById('mode-toggle'),
      title: '編輯與預覽切換',
      desc: '隨時切換「編輯模式」與「預覽效果」，即時預覽訪客看到的真實玻璃卡片與無框排版效果。',
    },
    {
      target: () => document.getElementById('btn-save-profile'),
      title: '儲存個人檔案',
      desc: '完成排版與文字設定後，點擊「儲存變更」即可立即將你的專屬主頁同步至伺服器並公開展示！',
    },
  ];

  function startSpotlightTour(force = false) {
    if (!isOwner) return;
    if (!isEditing) {
      setViewMode('edit');
    }
    const tourSeen = localStorage.getItem('jihui_profile_tour_seen');
    if (tourSeen && !force) return;

    const overlay = document.getElementById('spotlight-tour-overlay');
    if (!overlay) return;

    isTourActive = true;
    currentTourStep = 0;
    overlay.style.display = 'block';
    overlay.setAttribute('aria-hidden', 'false');

    renderTourStep(currentTourStep);
    bindTourKeyboard();
  }

  function renderTourStep(stepIndex) {
    const overlay = document.getElementById('spotlight-tour-overlay');
    const spotlightBox = document.getElementById('tour-spotlight-box');
    const tooltipBox = document.getElementById('tour-tooltip-box');
    const titleEl = document.getElementById('tour-step-title');
    const descEl = document.getElementById('tour-step-desc');
    const indicatorEl = document.getElementById('tour-step-indicator');
    const nextBtn = document.getElementById('tour-btn-next');

    if (!overlay || !spotlightBox || !tooltipBox) return;

    if (stepIndex < 0 || stepIndex >= TOUR_STEPS.length) {
      endSpotlightTour();
      return;
    }

    const step = TOUR_STEPS[stepIndex];
    let targetEl = typeof step.target === 'function' ? step.target() : step.target;

    if (indicatorEl) indicatorEl.textContent = `${stepIndex + 1} / ${TOUR_STEPS.length}`;
    if (titleEl) titleEl.textContent = step.title;
    if (descEl) descEl.textContent = step.desc;
    if (nextBtn) {
      nextBtn.textContent = (stepIndex === TOUR_STEPS.length - 1) ? '完成 (Enter)' : '下一步 (Enter)';
    }

    // 例外處理：若目標不存在或已被使用者刪除，智慧降級至畫布或自動進入下一步
    if (!targetEl || !document.body.contains(targetEl)) {
      const fallback = document.querySelector('.grid-stack-item:not([gs-no-move="true"])') || document.getElementById('profile-grid');
      if (fallback) {
        targetEl = fallback;
      } else if (stepIndex + 1 < TOUR_STEPS.length) {
        currentTourStep++;
        renderTourStep(currentTourStep);
        return;
      } else {
        endSpotlightTour();
        return;
      }
    }

    function updateSpotlightPos() {
      if (!isTourActive || !targetEl || !document.body.contains(targetEl)) return;
      const rect = targetEl.getBoundingClientRect();
      const pad = 6;
      const top = Math.max(0, rect.top - pad);
      const left = Math.max(0, rect.left - pad);
      const width = rect.width + pad * 2;
      const height = rect.height + pad * 2;

      spotlightBox.style.top = `${top}px`;
      spotlightBox.style.left = `${left}px`;
      spotlightBox.style.width = `${width}px`;
      spotlightBox.style.height = `${height}px`;

      const tipWidth = Math.min(340, window.innerWidth - 32);
      const tipHeight = tooltipBox.offsetHeight || 200;
      const topSafe = 72;     // 避開頂部導覽列
      const bottomSafe = 100; // 避開底部浮動工具列
      const gap = 16;
      const vw = window.innerWidth;
      const maxTop = Math.max(8, window.innerHeight - bottomSafe - tipHeight);
      const minTop = Math.min(topSafe, maxTop);
      const clampTop = (v) => Math.max(minTop, Math.min(v, maxTop));
      const clampLeft = (v) => Math.max(16, Math.min(v, vw - tipWidth - 16));
      const spot = { l: left, t: top, r: left + width, b: top + height };

      // 候選位置：下、上、右、左；挑選與聚光燈重疊面積最小者 (優先順序為先後)
      const candidates = [
        { top: clampTop(rect.bottom + gap), left: clampLeft(rect.left + (rect.width - tipWidth) / 2) },
        { top: clampTop(rect.top - tipHeight - gap), left: clampLeft(rect.left + (rect.width - tipWidth) / 2) },
        { top: clampTop(rect.top + (rect.height - tipHeight) / 2), left: clampLeft(rect.right + gap) },
        { top: clampTop(rect.top + (rect.height - tipHeight) / 2), left: clampLeft(rect.left - tipWidth - gap) },
      ];
      const overlapOf = (c) => {
        const w = Math.min(spot.r, c.left + tipWidth) - Math.max(spot.l, c.left);
        const h = Math.min(spot.b, c.top + tipHeight) - Math.max(spot.t, c.top);
        return w > 0 && h > 0 ? w * h : 0;
      };
      let best = candidates[0];
      let bestOverlap = overlapOf(best);
      for (let i = 1; i < candidates.length && bestOverlap > 0; i++) {
        const o = overlapOf(candidates[i]);
        if (o < bestOverlap) { best = candidates[i]; bestOverlap = o; }
      }
      const tipTop = best.top;
      const tipLeft = best.left;

      tooltipBox.style.top = `${tipTop}px`;
      tooltipBox.style.left = `${tipLeft}px`;
    }

    // 核心修復：立即對齊並在平滑捲動過程中持續透過 requestAnimationFrame 即時更新座標，徹底杜絕位置偏低或偏移
    updateSpotlightPos();
    targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const scrollStartTime = performance.now();
    function trackScrollLoop() {
      if (!isTourActive) return;
      updateSpotlightPos();
      if (performance.now() - scrollStartTime < 500) {
        requestAnimationFrame(trackScrollLoop);
      }
    }
    requestAnimationFrame(trackScrollLoop);
  }

  function nextTourStep() {
    if (!isTourActive) return;
    if (currentTourStep + 1 < TOUR_STEPS.length) {
      currentTourStep++;
      renderTourStep(currentTourStep);
    } else {
      endSpotlightTour();
      showToast('導覽結束！隨時開始打造專屬個人檔案吧', 'success');
    }
  }

  function endSpotlightTour() {
    isTourActive = false;
    const overlay = document.getElementById('spotlight-tour-overlay');
    if (overlay) {
      overlay.style.display = 'none';
      overlay.setAttribute('aria-hidden', 'true');
    }
    localStorage.setItem('jihui_profile_tour_seen', 'true');
    unbindTourKeyboard();
  }

  function handleTourKeyDown(e) {
    if (!isTourActive) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      nextTourStep();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      endSpotlightTour();
    }
  }

  // 導覽期間鎖定頁面捲動 (滾輪 / 觸控 / 鍵盤)；僅程式 scrollIntoView 可移動畫面
  const TOUR_SCROLL_KEYS = new Set([' ', 'PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown']);
  function blockTourScroll(e) {
    if (!isTourActive) return;
    e.preventDefault();
  }
  function blockTourScrollKeys(e) {
    if (!isTourActive) return;
    if (TOUR_SCROLL_KEYS.has(e.key) && !(e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName))) {
      e.preventDefault();
    }
  }

  function bindTourKeyboard() {
    document.addEventListener('keydown', handleTourKeyDown, true);
    document.addEventListener('keydown', blockTourScrollKeys, true);
    window.addEventListener('wheel', blockTourScroll, { passive: false, capture: true });
    window.addEventListener('touchmove', blockTourScroll, { passive: false, capture: true });
    document.documentElement.classList.add('tour-scroll-lock');
  }

  function unbindTourKeyboard() {
    document.removeEventListener('keydown', handleTourKeyDown, true);
    document.removeEventListener('keydown', blockTourScrollKeys, true);
    window.removeEventListener('wheel', blockTourScroll, { capture: true });
    window.removeEventListener('touchmove', blockTourScroll, { capture: true });
    document.documentElement.classList.remove('tour-scroll-lock');
  }

  function setupSpotlightTourEvents() {
    const nextBtn = document.getElementById('tour-btn-next');
    const skipBtn = document.getElementById('tour-btn-skip');
    const closeBtn = document.getElementById('tour-btn-close');

    if (nextBtn) nextBtn.addEventListener('click', nextTourStep);
    if (skipBtn) skipBtn.addEventListener('click', endSpotlightTour);
    if (closeBtn) closeBtn.addEventListener('click', endSpotlightTour);
  }

  window.jihuiStartTour = () => startSpotlightTour(true);

  // 匯出無狀態純幾何與編輯輔助函式供離線測試腳本驗證
  window.__PROFILE_LAYOUT_UTILS__ = {
    CARD_LIMITS,
    GRID_CELL_HEIGHT,
    migrateLegacyGridUnits,
    canKeepHorizontalSplit,
    isAlignedHorizontalCut,
    canKeepVerticalSplit,
    isAlignedVerticalCut,
    computeBandLayout,
    getRecommendedDesktopHeight,
    autoAdjustWidgetHeight,
    applyMarkdownColor,
    applyMarkdownFormatting,
    handleEditorLiveMarkdownInput,
    serializeWysiwygToMarkdown,
    renderEditableMarkdownHtml,
    sanitizeRenderedMarkdownHtml,
    renderMarkdown,
    pushHistory,
    undoHistory,
    redoHistory,
    getHistoryState,
    positionFloatingMdToolbar,
    showFloatingMdToolbar,
    hideFloatingMdToolbar,
  };

  // ==================== 15. 啟動入口 ====================
  document.addEventListener('DOMContentLoaded', function () {
    applyThemeStyles();
    initGrid();
    setupInlineEditListeners();
    setupFloatingMdToolbar();
    setupEvents();
    setupSpotlightTourEvents();
    setupGlobalSpecularTracking();
    setupMobileTouchDrag();
    if (isOwner) {
      initHistory();
      resetSavedSnapshot();
      setTimeout(() => {
        resetSavedSnapshot();
        if (historyStack.length <= 1) {
          initHistory();
        }
      }, 100);
    }
    window.addEventListener('resize', updateGlassSections);
    if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === 'function') {
      document.fonts.ready.then(() => {
        checkMarkdownCardsAutoHeight(true);
      });
    }
    setTimeout(() => {
      startSpotlightTour();
    }, 600);
  });
})();
