/**
 * 炙彗JI器人 - 首頁互動腳本
 * 1. 機器人狀態：/api/bot-stats 與 /api/uptime 組成一句話的現況說明與正常運行率
 * 2. 斜線指令示範：依各指令在 Discord 中的實際操作流程（選單、選項、表單、面板）演出
 * 3. 返回首頁時從最頂端開始
 * 4. 動態互動：游標點陣光暈、示範視窗捲動攤平、區塊進場、聚光卡片（偏好減少動態效果時全部停用）
 */
(function () {
  'use strict';

  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ==========================================================================
  // 1. 機器人狀態
  // ==========================================================================
  const heroStatus = document.getElementById('hero-status');
  const heroStatusText = document.getElementById('hero-status-text');
  const sentenceEl = document.getElementById('status-sentence');

  // UptimeRobot 狀態碼：0 暫停 / 1 待命 / 2 在線 / 8 維護 / 9 離線
  const STATUS_LABELS = { 0: '已暫停', 1: '待命中', 2: '在線中', 8: '維護中', 9: '離線' };
  const STATUS_TONES = { 0: 'is-warn', 1: 'is-warn', 2: 'is-online', 8: 'is-warn', 9: 'is-bad' };

  let stats = null;          // 最近一次 /api/bot-stats 成功結果
  let statsFailed = false;
  let uptimeBase = null;     // { seconds, at }：本地推算目前已連續運作時間

  function setHeroStatus(label, tone) {
    if (!heroStatus || !heroStatusText) return;
    heroStatusText.textContent = label;
    heroStatus.classList.remove('is-online', 'is-warn', 'is-bad');
    if (tone) heroStatus.classList.add(tone);
  }

  function formatNumber(value) {
    return Number(value || 0).toLocaleString('zh-Hant');
  }

  function formatDuration(totalSeconds) {
    let rest = Math.max(0, Math.floor(totalSeconds));
    const days = Math.floor(rest / 86400);
    rest %= 86400;
    const hours = Math.floor(rest / 3600);
    const minutes = Math.floor((rest % 3600) / 60);
    if (days > 0) return `${days} 天 ${hours} 小時`;
    if (hours > 0) return `${hours} 小時 ${minutes} 分`;
    return `${minutes} 分鐘`;
  }

  // 即時數字與正常運行率：狀態區第一次捲進畫面時才從 0 滾動到實際數值；
  // 在那之前先記下最新數值，之後的更新照常從舊值滾動到新值；偏好減少動態效果時直接顯示
  const statusSection = document.getElementById('home-status');
  let statusSeen = reduceMotion || !statusSection || !('IntersectionObserver' in window);
  const pendingCounts = new Map();

  function whenStatusSeen(key, run) {
    if (statusSeen) run();
    else pendingCounts.set(key, run);
  }

  if (!statusSeen) {
    const statusObserver = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      statusSeen = true;
      statusObserver.disconnect();
      // 稍等區塊淡入上移告一段落再開始滾動，數字與量條的變化才看得到
      setTimeout(() => {
        pendingCounts.forEach((run) => run());
        pendingCounts.clear();
      }, 350);
    }, { threshold: 0.4 });
    statusObserver.observe(statusSection);
  }

  // onFrame：每一格動畫同步呼叫（正常運行率用來讓量條與百分比一起長）
  function animateNumber(el, to, format, onFrame) {
    const from = Number(el.dataset.value || 0);
    el.dataset.value = String(to);
    const paint = (value) => {
      el.textContent = format(value);
      if (onFrame) onFrame(value);
    };
    if (reduceMotion || from === to) {
      paint(to);
      return;
    }
    const started = performance.now();
    const duration = 1500;
    const step = (now) => {
      const t = Math.min(1, (now - started) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      paint(from + (to - from) * eased);
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  const statEls = {
    guilds: document.getElementById('stat-guilds'),
    users: document.getElementById('stat-users'),
    latency: document.getElementById('stat-latency'),
    uptime: document.getElementById('stat-uptime'),
  };

  function countTo(el, target) {
    if (!el) return;
    const to = Math.max(0, Math.round(Number(target) || 0));
    if (!statusSeen && !el.dataset.value) el.textContent = '0';
    whenStatusSeen(el, () => animateNumber(el, to, (v) => formatNumber(Math.round(v))));
  }

  function renderStats() {
    if (!stats || !stats.connected) {
      Object.values(statEls).forEach((el) => {
        if (el) { el.textContent = '--'; el.dataset.value = '0'; }
      });
      return;
    }
    countTo(statEls.guilds, stats.guilds);
    countTo(statEls.users, stats.users);
    countTo(statEls.latency, stats.latency_ms);
    if (statEls.uptime) {
      statEls.uptime.textContent = uptimeBase
        ? formatDuration(uptimeBase.seconds + (Date.now() - uptimeBase.at) / 1000)
        : '--';
    }
  }

  // 狀態說明句只在讀取中、讀取失敗或離線時出現；正常時數字已在上方，不再重複敘述
  function setSentence(text) {
    if (!sentenceEl) return;
    sentenceEl.textContent = text;
    sentenceEl.hidden = !text;
  }

  function renderSentence() {
    renderStats();
    if (statsFailed || !stats) {
      setSentence(statsFailed
        ? '暫時讀不到機器人狀態，可以到下方的監控紀錄查看。'
        : '正在讀取機器人狀態…');
      return;
    }
    setSentence(stats.connected ? '' : '機器人目前離線，連線恢復後這裡會自動更新。');
  }

  async function loadBotStats() {
    try {
      const response = await fetch('/api/bot-stats');
      const data = await response.json();
      if (data.status !== 'ok') throw new Error('stats unavailable');
      stats = data;
      statsFailed = false;
      uptimeBase = data.connected ? { seconds: Number(data.uptime_seconds || 0), at: Date.now() } : null;
    } catch (error) {
      stats = null;
      statsFailed = true;
      uptimeBase = null;
    }
    renderSentence();
  }

  function toneForRatio(value) {
    if (value >= 99.9) return '';
    if (value >= 99) return 'is-warn';
    return 'is-bad';
  }

  function setUptime(key, raw) {
    const valueEl = document.getElementById(`uptime-${key}`);
    const barEl = document.getElementById(`bar-${key}`);
    const numeric = Number.parseFloat(raw);
    if (!valueEl || !barEl) return;
    if (!Number.isFinite(numeric)) {
      valueEl.textContent = '--';
      barEl.style.width = '0';
      return;
    }
    const clamped = Math.max(0, Math.min(100, numeric));
    if (!statusSeen && !valueEl.dataset.value) valueEl.textContent = '0.0%';
    whenStatusSeen(valueEl, () => {
      animateNumber(valueEl, clamped, (v) => `${v.toFixed(1)}%`, (v) => {
        barEl.style.width = `${v}%`;
      });
    });
    barEl.classList.remove('is-warn', 'is-bad');
    const tone = toneForRatio(clamped);
    if (tone) barEl.classList.add(tone);
  }

  async function loadUptime() {
    try {
      const response = await fetch('/api/uptime');
      const data = await response.json();
      if (data.status !== 'ok') {
        setHeroStatus('狀態未知', 'is-bad');
        return;
      }
      const code = Number(data.status_code);
      if (code in STATUS_LABELS) {
        setHeroStatus(STATUS_LABELS[code], STATUS_TONES[code]);
      } else {
        setHeroStatus(data.status_text || '狀態未知', 'is-bad');
      }
      const uptime = data.uptime || {};
      ['24h', '7d', '30d', '90d'].forEach((key) => setUptime(key, uptime[key]));
    } catch (error) {
      setHeroStatus('狀態讀取失敗', 'is-bad');
    }
  }

  loadBotStats();
  loadUptime();
  // 伺服器數／延遲每 60 秒校正、監控資料每 5 分鐘刷新；連續運作時間每 30 秒在本地推算一次
  setInterval(() => { if (!document.hidden) loadBotStats(); }, 60 * 1000);
  setInterval(() => { if (!document.hidden) loadUptime(); }, 5 * 60 * 1000);
  setInterval(() => { if (!document.hidden && uptimeBase) renderSentence(); }, 30 * 1000);

  // ==========================================================================
  // 2. 斜線指令示範：依照各指令在 Discord 中的實際操作流程演出
  //    /weather：選指令 → 填 city 選項 → 機器人「正在思考」→ 天氣 Embed
  //    /bus：選指令 → 僅自己可見的縣市選單 → 路線表單 → 站牌選單 → 到站卡片（同一則訊息就地更新）
  //    /music_play：選指令 → 填 query 選項 → 正在思考 → 刪除思考訊息、另發播放器面板
  //    /幹話：選指令直接送出 → 純文字回覆
  // ==========================================================================
  const chatWindow = document.querySelector('.chat-window');
  const chatLog = document.getElementById('chat-log');
  const composer = document.getElementById('chat-composer');
  const chatInput = document.getElementById('chat-input');
  const logoImg = document.querySelector('.dc-avatar');
  const logoSrc = logoImg ? logoImg.getAttribute('src') : '';
  const BOT_NAME = '炙彗JI器人';
  const PLACEHOLDER = '傳送訊息到 #閒聊大廳';

  // 示範視窗大半進入畫面才算「看得到」；不支援 IntersectionObserver 時一律視為可見
  let demoVisible = !('IntersectionObserver' in window);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // 只在使用者看著示範時計時：分頁在背景或示範視窗沒有大半在畫面內就停住，
  // 切成小段等待，離開畫面的瞬間就凍結，回到畫面再從原處接著跑
  async function pause(ms) {
    let remaining = ms;
    while (remaining > 0 || document.hidden || !demoVisible) {
      const slice = Math.min(120, Math.max(remaining, 0) || 120);
      await sleep(slice);
      if (!document.hidden && demoVisible) remaining -= slice;
    }
  }

  // 輕量 DOM 建構：h('div.a.b', { style }, 子節點或文字...)
  function h(spec, attrs, ...children) {
    const [tag, ...classes] = spec.split('.');
    const node = document.createElement(tag || 'div');
    if (classes.length) node.className = classes.join(' ');
    if (attrs) {
      Object.entries(attrs).forEach(([key, value]) => {
        if (key === 'style') node.style.cssText = value;
        else node.setAttribute(key, value);
      });
    }
    children.flat().forEach((child) => {
      if (child === null || child === undefined || child === false) return;
      node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    });
    return node;
  }

  // Discord 繁體中文介面的時間格式，例如「下午 8:10」
  function timeLabel() {
    const d = new Date();
    const hours = d.getHours();
    const period = hours < 12 ? '上午' : '下午';
    const h12 = hours % 12 === 0 ? 12 : hours % 12;
    return `${period} ${h12}:${String(d.getMinutes()).padStart(2, '0')}`;
  }

  function nowLabel() {
    return `今天 ${timeLabel()}`;
  }

  // ---------- 輸入框 ----------
  function resetInput() {
    chatInput.classList.remove('is-active');
    chatInput.replaceChildren(h('span.chat-placeholder', null, PLACEHOLDER));
  }

  function activateInput() {
    chatInput.classList.add('is-active');
    chatInput.replaceChildren();
    const caret = h('span.chat-caret');
    chatInput.appendChild(caret);
    return caret;
  }

  async function typeText(target, text, speed = 85) {
    for (const ch of Array.from(text)) {
      target.textContent += ch;
      await pause(ch === ' ' ? 130 : speed);
    }
  }

  // ---------- 指令選單（輸入 / 時跳出） ----------
  let picker = null;
  let pickerSignature = '';

  // 選單只在第一次出現時建立（含淡入動畫），之後打字只就地更新內容，
  // 內容沒變就完全不動 DOM，避免每打一個字就重建選單造成閃爍
  function showPicker(items, activeIndex) {
    const signature = JSON.stringify([items, activeIndex]);
    if (picker && signature === pickerSignature) return;
    pickerSignature = signature;
    const list = h('ul.dc-picker-list', null, items.map((item, i) => h(i === activeIndex ? 'li.is-active' : 'li', null,
      h('span.dc-picker-name', null, item[0]),
      h('span.dc-picker-desc', null, item[1]))));
    if (picker) {
      picker.querySelector('.dc-picker-list').replaceWith(list);
      return;
    }
    picker = h('div.dc-picker', null,
      h('p.dc-picker-head', null, h('img', { src: logoSrc, alt: '', width: '16', height: '16' }), BOT_NAME),
      list);
    composer.appendChild(picker);
  }

  function hidePicker() {
    if (picker) picker.remove();
    picker = null;
    pickerSignature = '';
  }

  // 輸入 /關鍵字 → 選單過濾 → 選定指令後輸入框變成指令名稱
  async function pickCommand(typed, matches, chosenIndex) {
    const caret = activateInput();
    const raw = h('span');
    chatInput.insertBefore(raw, caret);
    await pause(400);
    for (const ch of Array.from(typed)) {
      raw.textContent += ch;
      showPicker(matches.filter((m) => m[0].startsWith(raw.textContent)), -1);
      await pause(110);
    }
    const visible = matches.filter((m) => m[0].startsWith(typed));
    showPicker(visible, visible.indexOf(matches[chosenIndex]));
    await pause(700);
    hidePicker();
    raw.replaceWith(h('span.dc-cmd-name', null, matches[chosenIndex][0]));
    await pause(350);
    return caret;
  }

  // 選定選項後在輸入框加上「名稱：值」標籤並打字填值
  async function fillOption(caret, name, value) {
    const valueEl = h('span.dc-opt-value');
    chatInput.insertBefore(h('span.dc-opt', null, h('span.dc-opt-name', null, name), valueEl), caret);
    await pause(300);
    await typeText(valueEl, value);
    await pause(450);
  }

  async function submitInput() {
    hidePicker();
    await pause(250);
    resetInput();
  }

  // ---------- 頻道訊息 ----------
  function appendMessage(node) {
    node.classList.add('is-entering');
    node.addEventListener('animationend', () => node.classList.remove('is-entering'), { once: true });
    chatLog.appendChild(node);
    return node;
  }

  // 一段示範結束：整段對話淡出後清空，再開始下一種指令
  async function fadeOutLog() {
    chatLog.classList.add('is-leaving');
    await pause(600);
    chatLog.replaceChildren();
    chatLog.classList.remove('is-leaving');
  }

  function avatarSpan(user) {
    return h('span.dc-invoke-avatar', { style: `--c: ${user.color}` }, user.name.slice(0, 1));
  }

  // 斜線指令回覆：上方呼叫列（誰使用了哪個指令）＋機器人訊息；
  // ephemeral 為只有使用者看得到的私人訊息，Discord 會以藍色半透明底色標示
  function botReply(user, command, content, ephemeral = false) {
    const body = h('div.dc-body', null,
      h('p.dc-author', null, BOT_NAME, h('span.dc-app-tag', null, '應用'), h('span.dc-time', null, timeLabel())),
      content);
    const node = h(ephemeral ? 'div.dc-message.is-ephemeral' : 'div.dc-message', null,
      user ? h('p.dc-invoke', null, avatarSpan(user), h('span.dc-invoke-user', null, user.name),
        h('span.dc-invoke-verb', null, '已使用'), h('span.dc-invoke-cmd', null, command.replace(/^\//, ''))) : null,
      h('div.dc-msg', null, h('img.dc-avatar', { src: logoSrc, alt: '', width: '40', height: '40' }), body));
    return { node, body };
  }

  function thinking() {
    return h('p.dc-thinking', null, `${BOT_NAME} 正在思考`,
      h('span.dc-thinking-dots', null, h('span'), h('span'), h('span')));
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';

  // 私人訊息下方的「只有您才能看到這個 • 刪除這則訊息」，前面是眼睛圖示
  function ephemeralNote() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '2');
    path.setAttribute('d', 'M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zm10 3a3 3 0 1 0 0-6 3 3 0 0 0 0 6z');
    svg.appendChild(path);
    return h('p.dc-ephemeral', null, svg, '只有您才能看到這個 • ', h('b', null, '刪除這則訊息'));
  }

  function editedMark() {
    return h('p.dc-edited', null, '(已編輯)');
  }

  // 到站狀態圓點（對應機器人 _bus_status_dot：🟢 2 分內、🟡 10 分內、🔵 更久）
  const DOT_COLORS = { green: '#78b159', yellow: '#fdcb58', blue: '#55acee' };
  function dot(color) {
    return h('span.dc-dot', { style: `--dot: ${DOT_COLORS[color]}` });
  }

  function replaceContent(body, ...nodes) {
    while (body.children.length > 1) body.lastElementChild.remove();
    nodes.forEach((n) => body.appendChild(n));
  }

  function select(placeholder, picked) {
    return h(picked ? 'div.dc-select.is-picked' : 'div.dc-select', null, picked || placeholder);
  }

  // 展開下拉選單 → 停在要選的項目 → 收合並顯示選取結果
  async function chooseOption(container, selectEl, options, chosen) {
    selectEl.classList.add('is-open');
    const list = h('ul.dc-options', null, options.map((o) => h('li', null, o)));
    selectEl.after(list);
    await pause(500);
    const items = Array.from(list.children);
    for (let i = 0; i <= options.indexOf(chosen); i += 1) {
      items.forEach((li, j) => li.classList.toggle('is-active', j === i));
      await pause(220);
    }
    await pause(450);
    list.remove();
    selectEl.classList.remove('is-open');
    selectEl.classList.add('is-picked');
    selectEl.textContent = chosen;
    await pause(400);
  }

  // ---------- 各指令演出 ----------
  const USERS = {
    ming: { name: '小明', color: '#e67e22' },
    yuzu: { name: '柚子', color: '#e91e63' },
    yuki: { name: 'Yuki', color: '#9b59b6' },
    kai: { name: '阿凱', color: '#1abc9c' },
  };

  async function sceneWeather() {
    const caret = await pickCommand('/wea', [['/weather', '查詢各縣市即時天氣']], 0);
    showPicker([['city', '請輸入縣市名稱（中英皆可，英文請確保首字母大寫）']], 0);
    await pause(700);
    hidePicker();
    await fillOption(caret, 'city', '臺北市');
    await submitInput();

    const { node, body } = botReply(USERS.ming, '/weather', thinking());
    appendMessage(node);
    await pause(1300);
    replaceContent(body, h('div.dc-embed', { style: '--accent: #66ccff' },
      h('p.dc-embed-title', null, '🌦️ 臺北市 最新天氣預報'),
      h('p.dc-embed-desc', null, h('b', null, '天氣狀況：'), ' 多雲時晴'),
      h('div.dc-embed-fields', null,
        h('p.dc-field', null, h('b', null, '🌡️ 氣溫區間'), '22°C ~ 27°C'),
        h('p.dc-field', null, h('b', null, '🌧️ 降雨機率'), '20%'),
        h('p.dc-field.is-wide', null, h('b', null, '💡 舒適度'), '舒適')),
      h('p.dc-embed-footer', null, `資料來源：交通部中央氣象署・${nowLabel()}`)));
    await pause(3600);
  }

  async function sceneBus() {
    await pickCommand('/bu', [['/bus', '使用下拉式選單查詢台灣公車']], 0);
    await submitInput();

    // 1. 僅自己可見的縣市選單
    const citySelect = select('選擇縣市');
    const cityBox = h('div.dc-container', { style: '--accent: #3498db' },
      h('p.dc-sub', null, '🚌 公車查詢'),
      h('p.dc-h2', null, '請選擇查詢縣市'),
      citySelect);
    const { node, body } = botReply(USERS.yuzu, '/bus', [cityBox, ephemeralNote()], true);
    appendMessage(node);
    await pause(1100);
    // 選項順序與機器人 TDX_CITY_OPTIONS 相同
    await chooseOption(cityBox, citySelect, ['臺北市', '新北市', '基隆市', '桃園市', '新竹市'], '臺北市');

    // 2. 跳出輸入路線的表單
    const routeInput = h('div.dc-modal-input', { 'data-placeholder': '例如：307、紅2、藍20' });
    const submitBtn = h('span.dc-btn.is-primary', null, '提交');
    const modal = h('div.dc-modal-backdrop', null,
      h('div.dc-modal', null,
        h('div.dc-modal-body', null,
          h('p.dc-modal-title', null, '輸入公車路線'),
          h('p.dc-modal-label', null, '公車路線 ', h('i', null, '*')),
          routeInput),
        h('div.dc-modal-foot', null, h('span', null, '取消'), submitBtn)));
    chatWindow.appendChild(modal);
    await pause(700);
    await typeText(routeInput, '307', 160);
    await pause(500);
    submitBtn.classList.add('is-pressed');
    await pause(250);
    modal.remove();
    await pause(500);

    // 3. 同一則訊息就地更新為站牌選單
    // 站牌依 307 實際站序編號（往撫遠街方向第 10 站為北門街(黃石市場)），每頁 25 站共 3 頁
    const stopSelect = select('選擇站牌（第 1/3 頁）');
    const stopBox = h('div.dc-container', { style: '--accent: #3498db' },
      h('p.dc-sub', null, '🚌 臺北市 · 307'),
      h('p.dc-h2', null, '請選擇站牌'),
      h('p.dc-sub', null, '往撫遠街方向 · 往板橋方向'),
      stopSelect,
      h('div.dc-buttons', null, h('span.dc-btn.is-disabled', null, '上一頁'), h('span.dc-btn', null, '下一頁')));
    replaceContent(body, stopBox, editedMark(), ephemeralNote());
    await pause(1000);
    await chooseOption(stopBox, stopSelect,
      ['7. 大庭新村', '8. 社后', '9. 板橋戶政事務所', '10. 北門街(黃石市場)', '11. 捷運府中站(府中路)'],
      '10. 北門街(黃石市場)');
    await pause(500);

    // 4. 雙向到站卡片（版面對應機器人 _build_bus_result_view）
    replaceContent(body, h('div.dc-container', { style: '--accent: #2ecc71' },
      h('p.dc-sub', null, '🚌 臺北市 · 307'),
      h('p.dc-h2', null, '北門街(黃石市場)'),
      h('div.dc-sep'),
      h('p.dc-sub', null, h('b', null, '往撫遠街方向')),
      h('p.dc-h3', null, dot('yellow'), '約 4 分鐘'),
      h('div.dc-sep'),
      h('p.dc-sub', null, h('b', null, '往板橋方向')),
      h('p.dc-h3', null, dot('blue'), '約 13 分鐘'),
      h('div.dc-sep'),
      h('p.dc-sub', null, '資料來源：交通部 TDX ·', h('span.dc-time-chip', null, timeLabel()))),
      editedMark(), ephemeralNote());
    await pause(4500);
  }

  function progressBar(posSec, lenSec, width) {
    const index = Math.max(0, Math.min(width - 1, Math.round((posSec / lenSec) * (width - 1))));
    const fmt = (t) => `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`;
    return `${'▬'.repeat(index)}🔘${'▬'.repeat(width - 1 - index)} ${fmt(posSec)} / ${fmt(lenSec)}`;
  }

  // ---------- 示範音樂（站方自行放置的前奏音檔 static/audio/demo-intro.mp3） ----------
  // 演示到 /music_play 時嘗試播放約 10 秒前奏；被瀏覽器的自動播放政策擋下或找不到音檔時，
  // 就安靜地只演示畫面，不另外提示。分頁隱藏或示範視窗捲出畫面時暫停。
  const demoAudio = document.getElementById('demo-audio');
  const INTRO_SECONDS = 10;
  let audioMissing = false;
  let introActive = false;
  let fadeTimer = null;

  function playIntroFrom(offsetSec) {
    if (!demoAudio || audioMissing || !introActive || document.hidden || !demoVisible) return;
    if (offsetSec >= INTRO_SECONDS) return;
    clearInterval(fadeTimer);
    fadeTimer = null;
    try { demoAudio.currentTime = offsetSec; } catch (error) { /* 音檔尚未載入時忽略 */ }
    demoAudio.volume = 0.6;
    demoAudio.play().catch(() => { /* 瀏覽器不允許自動播放：只演示畫面 */ });
  }

  // 以固定格數淡出後一定暫停：iOS Safari 的 volume 是唯讀（永遠為 1），
  // 不能等音量降到 0 才停，否則淡出永遠不會結束、音樂就一直播下去
  const FADE_STEPS = 8;
  function fadeOutAudio() {
    if (!demoAudio || demoAudio.paused || fadeTimer) return;
    const startVolume = demoAudio.volume;
    let step = 0;
    fadeTimer = setInterval(() => {
      step += 1;
      demoAudio.volume = Math.max(0, startVolume * (1 - step / FADE_STEPS));
      if (step >= FADE_STEPS) {
        clearInterval(fadeTimer);
        fadeTimer = null;
        demoAudio.pause();
      }
    }, 60);
  }

  function startIntro() {
    introActive = true;
    playIntroFrom(0);
  }

  // 示範暫停時音檔也停在原處；回到畫面直接接著播，與凍結的畫面保持同步
  function resumeIntro() {
    if (!demoAudio || audioMissing || !introActive || document.hidden || !demoVisible) return;
    if (demoAudio.currentTime >= INTRO_SECONDS - 0.8) return;
    demoAudio.play().catch(() => { /* 瀏覽器不允許自動播放：只演示畫面 */ });
  }

  function stopIntro() {
    introActive = false;
    fadeOutAudio();
  }

  if (demoAudio) {
    demoAudio.addEventListener('error', () => { audioMissing = true; });
    // 保險：示範已離開音樂段落（或看不到）卻開始出聲時立刻停下，例如較晚才生效的 play()
    demoAudio.addEventListener('playing', () => {
      if (!introActive || document.hidden || !demoVisible) demoAudio.pause();
    });
    // 播到前奏長度就淡出，不播整首
    demoAudio.addEventListener('timeupdate', () => {
      if (demoAudio.currentTime >= INTRO_SECONDS - 0.8) fadeOutAudio();
    });
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) demoAudio.pause();
      else resumeIntro();
    });
  }

  const SONG = {
    id: 'dQw4w9WgXcQ',
    title: 'Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)',
    author: 'Rick Astley',
    length: 213,
  };

  async function sceneMusic() {
    const caret = await pickCommand('/music_p', [
      ['/music_play', '播放音樂或歌單（query 與 playlist 擇一）'],
      ['/music_play_next', '插播歌曲到佇列最前面'],
      ['/music_pause', '暫停目前播放的歌曲'],
    ], 0);
    showPicker([
      ['query', '歌曲名稱、關鍵字或網址'],
      ['playlist', '選擇歌單或輸入 6 碼分享碼'],
      ['shuffle', '隨機排列歌單'],
    ], 0);
    await pause(800);
    hidePicker();
    await fillOption(caret, 'query', 'never gonna give you up');
    await submitInput();

    // 思考訊息在開始播放後會被刪除，改由播放器面板取代
    const { node } = botReply(USERS.yuki, '/music_play', thinking());
    appendMessage(node);
    await pause(1600);
    node.remove();

    // 控制面板按鈕：[圖示代號, 無障礙名稱, 狀態樣式]，排列與 cogs/music.py MusicControlView 一致
    const MUSIC_BUTTON_ROWS = [
      [['rewind', '倒退 10 秒'], ['pause', '暫停', 'is-primary'], ['forward', '快進 10 秒'], ['skip', '切歌', 'is-disabled'], ['stop', '停止', 'is-danger']],
      [['vol_down', '音量 −'], ['vol_up', '音量 +', 'is-disabled'], ['loop', '循環'], ['shuffle', '隨機'], ['switch_node', '切換節點']],
    ];

    // 曲目資料對應 YouTube 官方影片；封面與機器人 get_track_artwork() 相同取自 i.ytimg.com
    const bars = h('p.dc-bars', null, progressBar(0, SONG.length, 14));
    const panel = h('div.dc-container', { style: '--accent: #5865f2' },
      h('div.dc-section', null,
        h('div', null,
          h('p.dc-h3', null, '🎶 正在播放'),
          // 與正式面板相同，曲名連到 YouTube 原影片；示範區對輔助科技隱藏，因此不放進 Tab 順序
          h('a.dc-h2.is-link', {
            href: `https://www.youtube.com/watch?v=${SONG.id}`,
            target: '_blank',
            rel: 'noreferrer',
            tabindex: '-1',
          }, SONG.title),
          h('p.dc-line', null, h('b', null, `👤 ${SONG.author}`))),
        h('img.dc-thumb', { src: `https://i.ytimg.com/vi/${SONG.id}/hqdefault.jpg`, alt: '', width: '72', height: '72', loading: 'lazy' })),
      bars,
      h('p.dc-bars', null, `🔊 − ${'▬'.repeat(11)}🔘 + 100%`),
      h('p.dc-line', null, h('b', null, '📜 下一首預告'), '：無'),
      h('p.dc-sub', null, `由 ${USERS.yuki.name} 點播　·　來源：YouTube`),
      h('div.dc-sep'),
      // 與正式面板相同：按鈕只顯示 music_btn_* 專屬表情符號；佇列空時切歌、音量 100% 時「+」為停用
      ...MUSIC_BUTTON_ROWS.map((row) => h('div.dc-buttons', null, row.map(([key, label, mod]) =>
        h(`span.dc-btn.is-icon${mod ? `.${mod}` : ''}`, { title: label },
          h('img', { src: `/static/emojis/music/music_btn_${key}.png`, alt: label, width: '20', height: '20' }))))));
    const { node: panelNode, body: panelBody } = botReply(null, '', panel);
    appendMessage(panelNode);
    startIntro();
    // 面板進度條與正式機器人相同，每 5 秒就地編輯一次訊息，因此出現「(已編輯)」
    for (let i = 0; i < 2; i += 1) {
      await pause(5000);
      bars.textContent = progressBar((i + 1) * 5, SONG.length, 14);
      if (i === 0) panelBody.appendChild(editedMark());
    }
    stopIntro();
    await pause(600);
  }

  async function sceneGanhua() {
    await pickCommand('/幹', [['/幹話', '隨機生成一句道地台灣幹話吐槽']], 0);
    await submitInput();
    const { node } = botReply(USERS.kai, '/幹話', h('p.dc-text', null, '努力不一定會成功，但不努力一定很輕鬆。'));
    appendMessage(node);
    await pause(3600);
  }

  async function runDemo() {
    // 一次只演示一種指令，從空白頻道開始，每段結束淡出後再載入下一種
    const scenes = [sceneWeather, sceneBus, sceneMusic, sceneGanhua];
    let index = 0;
    await pause(900);
    // eslint-disable-next-line no-constant-condition
    while (true) {
      try {
        await scenes[index]();
      } catch (error) {
        // 示範失敗不影響頁面其他功能；清掉殘留的選單或彈窗後繼續下一段
        hidePicker();
        document.querySelectorAll('.dc-modal-backdrop').forEach((m) => m.remove());
        resetInput();
      }
      await fadeOutLog();
      await pause(400);
      index = (index + 1) % scenes.length;
    }
  }

  if (chatWindow && chatLog && composer && chatInput && !reduceMotion) {
    if ('IntersectionObserver' in window) {
      // 露出比例以「視窗與畫面較矮者」為分母：示範比畫面高時，佔滿大半個畫面也算看得到
      const thresholds = Array.from({ length: 21 }, (_, i) => i / 20);
      new IntersectionObserver((entries) => {
        const entry = entries[entries.length - 1];
        const viewH = entry.rootBounds ? entry.rootBounds.height : window.innerHeight;
        const base = Math.min(entry.boundingClientRect.height, viewH) || 1;
        demoVisible = entry.isIntersecting && entry.intersectionRect.height / base >= 0.6;
        if (!demoVisible && demoAudio) demoAudio.pause();
        else resumeIntro();
      }, { threshold: thresholds }).observe(chatWindow);
    }
    // 靜態訊息只給未啟用 JavaScript 或偏好減少動態效果的人看；播放示範時從空白頻道開始
    chatLog.replaceChildren();
    runDemo();
  }

  // ==========================================================================
  // 3. 返回首頁時從最頂端開始（不沿用先前的捲動位置）
  // ==========================================================================
  if ('scrollRestoration' in history) {
    history.scrollRestoration = 'manual';
  }
  function resetScrollToTop() {
    if (!window.location.hash) {
      window.scrollTo(0, 0);
    }
  }
  window.addEventListener('pageshow', resetScrollToTop);
  if (sessionStorage.getItem('scroll_to_top') === 'true' || !window.location.hash) {
    sessionStorage.removeItem('scroll_to_top');
    resetScrollToTop();
  }

  // ==========================================================================
  // 4. 動態互動（偏好減少動態效果時全部不啟用，版面維持靜態）
  // ==========================================================================
  if (!reduceMotion) {
    document.documentElement.classList.add('motion-ok');

    const finePointer = window.matchMedia('(hover: hover) and (pointer: fine)').matches;

    // 4-1 首屏點陣：游標附近的點亮起，光暈以緩動追上游標
    const stage = document.getElementById('hero-stage');
    const hero = document.getElementById('home-hero');
    if (stage && hero && finePointer) {
      let targetX = 0.5;
      let targetY = 0.3;
      let currentX = targetX;
      let currentY = targetY;
      let frame = 0;
      const tick = () => {
        currentX += (targetX - currentX) * 0.12;
        currentY += (targetY - currentY) * 0.12;
        stage.style.setProperty('--mx', `${(currentX * 100).toFixed(2)}%`);
        stage.style.setProperty('--my', `${(currentY * 100).toFixed(2)}%`);
        if (Math.abs(targetX - currentX) > 0.0005 || Math.abs(targetY - currentY) > 0.0005) {
          frame = requestAnimationFrame(tick);
        } else {
          frame = 0;
        }
      };
      hero.addEventListener('pointermove', (event) => {
        const rect = stage.getBoundingClientRect();
        targetX = (event.clientX - rect.left) / rect.width;
        targetY = (event.clientY - rect.top) / rect.height;
        if (!frame) frame = requestAnimationFrame(tick);
      });
    }

    // 4-2 示範視窗：還沒捲到時向後傾斜，捲進畫面後攤平
    if (chatWindow) {
      let ticking = false;
      const MAX_TILT = window.innerWidth < 640 ? 10 : 20;
      const updateTilt = () => {
        ticking = false;
        const rect = chatWindow.getBoundingClientRect();
        const viewport = window.innerHeight || 1;
        const progress = Math.min(1, Math.max(0, (viewport - rect.top) / (viewport * 0.75)));
        chatWindow.style.setProperty('--tilt', (MAX_TILT * (1 - progress)).toFixed(2));
      };
      window.addEventListener('scroll', () => {
        if (!ticking) { ticking = true; requestAnimationFrame(updateTilt); }
      }, { passive: true });
      window.addEventListener('resize', updateTilt);
      updateTilt();
    }

    // 4-3 區塊進場：狀態區與三張功能卡片進入畫面時淡入上移（卡片依序錯開）
    const revealTargets = [
      ...document.querySelectorAll('.home-status, .home-features > .home-h2, .feature-group, .home-more'),
    ];
    if ('IntersectionObserver' in window && revealTargets.length) {
      document.querySelectorAll('.feature-group').forEach((el, i) => {
        el.style.setProperty('--reveal-delay', `${i * 120}ms`);
      });
      const revealer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return;
          entry.target.classList.add('is-in');
          revealer.unobserve(entry.target);
        });
      }, { rootMargin: '0px 0px -10% 0px' });
      revealTargets.forEach((el) => {
        el.classList.add('reveal');
        revealer.observe(el);
      });
    }

    // 4-4 聚光卡片：游標在功能卡片區移動時，每張卡片依游標相對位置亮起
    const groupsWrap = document.querySelector('.feature-groups');
    if (groupsWrap && finePointer) {
      const cards = [...groupsWrap.querySelectorAll('.feature-group')];
      groupsWrap.addEventListener('pointermove', (event) => {
        cards.forEach((card) => {
          const rect = card.getBoundingClientRect();
          card.style.setProperty('--x', `${event.clientX - rect.left}px`);
          card.style.setProperty('--y', `${event.clientY - rect.top}px`);
        });
      });
    }
  }
})();
