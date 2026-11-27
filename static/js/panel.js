/**
 * 炙彗JI器人 - 官方控制面板前端互動邏輯 (Apple Liquid Glass Control Panel)
 */

(function () {
  'use strict';

  // 全域變數
  let currentGuildId = null;
  let currentGuildName = '';
  let currentChannels = [];
  let currentRoles = [];
  let currentMembers = [];
  let currentEmojis = [];
  let currentCommands = [];
  let currentReactionRoles = [];
  let currentManageData = { msg_history: {}, warnings: [] };
  let currentGuildAiAuthorized = true;

  // DOM 元素快取
  const toastContainer = document.getElementById('toast-container');
  const serverChips = document.querySelectorAll('.server-chip');
  const navTabs = document.querySelectorAll('.nav-tab');
  const tabPanes = document.querySelectorAll('.tab-pane');
  const botInviteBanner = document.getElementById('bot-invite-banner');
  const activeServerDisplay = document.getElementById('active-server-display');
  const activeServerIdDisplay = document.getElementById('active-server-id-display');
  const btnSwitchOwner = document.getElementById('btn-switch-owner');
  const viewServerSelection = document.getElementById('view-server-selection');
  const viewServerSettings = document.getElementById('view-server-settings');
  const btnBackToServers = document.getElementById('btn-back-to-servers');
  const btnDropdownOwner = document.getElementById('btn-dropdown-owner');
  const btnDropdownPersonal = document.getElementById('btn-dropdown-personal');
  const btnEmptyOpenPersonal = document.getElementById('btn-empty-open-personal');

  const modalConfirm = document.getElementById('modal-confirm-clear');
  const modalConfirmTitle = document.getElementById('modal-confirm-title');
  const modalConfirmMessage = document.getElementById('modal-confirm-message');
  const modalConfirmOk = document.getElementById('modal-confirm-ok');
  const modalConfirmCancel = document.getElementById('modal-confirm-cancel');
  const modalConfirmClose = document.getElementById('modal-confirm-close');

  const modalBackdrops = [
    document.getElementById('modal-auto-reply'),
    document.getElementById('modal-reaction-role'),
    document.getElementById('modal-manage-warn'),
    modalConfirm,
  ].filter(Boolean);

  function syncModalScrollLock() {
    const anyModalOpen = modalBackdrops.some((el) => el.style.display === 'flex');
    document.documentElement.classList.toggle('modal-open', anyModalOpen);
    document.body.classList.toggle('modal-open', anyModalOpen);
    modalBackdrops.forEach((el) => {
      el.setAttribute('aria-hidden', el.style.display === 'flex' ? 'false' : 'true');
    });
  }

  // 防止在彈出視窗開啟時，於背景遮罩或非捲動區塊滑動導致捲動穿透到底層頁面
  modalBackdrops.forEach((backdrop) => {
    const blockBackdropScroll = (e) => {
      const scrollable = e.target.closest(
        '.modal-body, .searchable-select-menu, .reply-blocks-list, .rr-editor-pairs-list, .rr-emoji-picker-list, textarea'
      );
      if (!scrollable) {
        e.preventDefault();
      }
    };
    backdrop.addEventListener('wheel', blockBackdropScroll, { passive: false });
    backdrop.addEventListener('touchmove', blockBackdropScroll, { passive: false });
  });

  // ---------- 清除設定確認 Modal (Confirm Modal) ----------
  let currentConfirmCallback = null;

  function closeConfirmModal() {
    if (modalConfirm) modalConfirm.style.display = 'none';
    currentConfirmCallback = null;
    syncModalScrollLock();
  }

  function showConfirmModal({
    title = '⚠️ 確認操作',
    message = '確定要執行此操作嗎？',
    confirmText = '確認',
    cancelText = '取消',
    variant = 'danger',
    onConfirm,
  }) {
    if (!modalConfirm) {
      if (window.confirm(message)) {
        if (typeof onConfirm === 'function') onConfirm();
      }
      return;
    }
    if (modalConfirmTitle) modalConfirmTitle.textContent = title;
    if (modalConfirmMessage) modalConfirmMessage.textContent = message;
    if (modalConfirmOk) {
      if (variant === 'primary') {
        modalConfirmOk.classList.remove('btn-confirm-danger');
        modalConfirmOk.classList.add('primary');
      } else {
        modalConfirmOk.classList.add('btn-confirm-danger');
        modalConfirmOk.classList.remove('primary');
      }
      const span = modalConfirmOk.querySelector('span');
      if (span) span.textContent = confirmText;
      else modalConfirmOk.textContent = confirmText;
    }
    if (modalConfirmCancel) {
      const span = modalConfirmCancel.querySelector('span');
      if (span) span.textContent = cancelText;
      else modalConfirmCancel.textContent = cancelText;
    }
    currentConfirmCallback = onConfirm;
    modalConfirm.style.display = 'flex';
    syncModalScrollLock();
  }

  if (modalConfirmOk) {
    modalConfirmOk.addEventListener('click', () => {
      const cb = currentConfirmCallback;
      closeConfirmModal();
      if (typeof cb === 'function') {
        cb();
      }
    });
  }
  if (modalConfirmCancel) modalConfirmCancel.addEventListener('click', closeConfirmModal);
  if (modalConfirmClose) modalConfirmClose.addEventListener('click', closeConfirmModal);
  if (modalConfirm) {
    modalConfirm.addEventListener('click', (e) => {
      if (e.target === modalConfirm) closeConfirmModal();
    });
  }

  // 移除訊息開頭既有的狀態 emoji（✅ / ❌ / ⚠️ 等），避免與 Toast 圖示重複
  function stripStatusEmoji(message) {
    return String(message ?? '').replace(/^\s*(?:[✅❌✔️✖️⚠️❎☑️]|\uFE0F)+\s*/u, '');
  }

  // ---------- Toast 提示通知函式 ----------
  function showToast(message, type = 'success', options = {}) {
    if (!toastContainer) return null;
    const persistent = Boolean(options && options.persistent);
    const isLoading = Boolean(options && options.loading) || type === 'loading';
    const resolvedType = type === 'loading' ? 'info' : type;

    const toast = document.createElement('div');
    toast.className = `toast ${resolvedType}${isLoading ? ' is-loading' : ''}`;
    if (options && options.silentAria) {
      toast.setAttribute('aria-hidden', 'true');
    }

    const iconEl = document.createElement(isLoading ? 'progress' : 'span');
    if (isLoading) {
      iconEl.className = 'loading-spinner loading-spinner-sm';
      iconEl.setAttribute('aria-hidden', 'true');
    } else {
      iconEl.textContent =
        resolvedType === 'success' ? '✅' :
        resolvedType === 'warning' ? '⚠️' :
        resolvedType === 'info' ? 'ℹ️' : '❌';
    }

    const msgEl = document.createElement('span');
    msgEl.textContent = stripStatusEmoji(message);

    toast.appendChild(iconEl);
    toast.appendChild(msgEl);
    toastContainer.appendChild(toast);

    let dismissed = false;
    let autoDismissTimer = null;

    function dismiss(immediate = false) {
      if (dismissed) return;
      dismissed = true;
      if (autoDismissTimer) {
        clearTimeout(autoDismissTimer);
        autoDismissTimer = null;
      }
      if (immediate) {
        toast.remove();
        return;
      }
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(10px)';
      toast.style.transition = 'all 0.3s ease';
      setTimeout(() => toast.remove(), 300);
    }

    if (!persistent) {
      const duration = typeof options?.duration === 'number' ? options.duration : 4000;
      autoDismissTimer = setTimeout(() => dismiss(false), duration);
    }

    return { element: toast, dismiss };
  }

  // ---------- 尚未儲存變更底部懸浮提示列 (Unsaved Changes Bar) ----------
  const unsavedBar = document.getElementById('unsaved-changes-bar');
  const btnUnsavedSave = document.getElementById('btn-unsaved-save');
  const btnUnsavedReset = document.getElementById('btn-unsaved-reset');
  const savedFormState = {
    welcome: null,
    music: null,
    ai: null,
    manage: null,
    ownerEconomy: null,
    ownerBotDefaults: null,
    ownerStatusRotation: null,
    personalPlaylist: null,
  };

  function submitFormSafely(formEl) {
    if (!formEl) return;
    if (typeof formEl.requestSubmit === 'function') {
      formEl.requestSubmit();
    } else {
      formEl.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    }
  }

  function bindImeSafeEnterSubmit(inputEl, formEl, canSubmit = null) {
    if (!inputEl || !formEl) return;
    inputEl.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      // 中文／日韓輸入法組字期間（isComposing 或 keyCode 229）按下 Enter 係確認選字，不可直接送出表單
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (typeof canSubmit === 'function' && !canSubmit()) return;
      submitFormSafely(formEl);
    });
  }

  function getPersonalPlaylistSnapshot(playlist) {
    if (!playlist) return null;
    return {
      'input-edit-playlist-name': String(playlist.name ?? ''),
      'select-edit-playlist-public': playlist.is_public ? '1' : '0',
    };
  }

  function getFormState(formEl) {
    if (!formEl) return null;
    const state = {};
    formEl.querySelectorAll('input, select, textarea').forEach((el) => {
      if (!el.id || el.classList.contains('searchable-select-input')) return;
      if (el.type === 'checkbox') {
        state[el.id] = Boolean(el.checked);
      } else {
        state[el.id] = String(el.value ?? '');
      }
    });
    return state;
  }

  function isFormDirty(formEl, snapshot) {
    if (!formEl || !snapshot) return false;
    const current = getFormState(formEl);
    if (!current) return false;
    const keys = Object.keys(snapshot);
    for (let i = 0; i < keys.length; i += 1) {
      const k = keys[i];
      if (current[k] !== snapshot[k]) return true;
    }
    return false;
  }

  function applyFormState(formEl, snapshot) {
    if (!formEl || !snapshot) return;
    Object.entries(snapshot).forEach(([id, val]) => {
      const el = document.getElementById(id);
      if (!el) return;
      if (el.type === 'checkbox') {
        el.checked = Boolean(val);
      } else {
        el.value = String(val ?? '');
      }
    });
  }

  function setUnsavedBarVisible(visible) {
    if (!unsavedBar) return;
    unsavedBar.classList.toggle('is-visible', Boolean(visible));
    unsavedBar.setAttribute('aria-hidden', visible ? 'false' : 'true');
    document.body.classList.toggle('has-unsaved-changes', Boolean(visible));
  }

  function checkUnsavedChanges() {
    if (!unsavedBar || !viewServerSettings || viewServerSettings.style.display === 'none') {
      setUnsavedBarVisible(false);
      return;
    }
    const fWelcome = document.getElementById('form-welcome');
    const fMusic = document.getElementById('form-music');
    const fAi = document.getElementById('form-ai');
    const fManageMsg = document.getElementById('form-manage-msg-history');
    const fOwnerEcon = document.getElementById('form-owner-economy');
    const fPersonalPlaylist = document.getElementById('form-update-personal-playlist');

    const isOwnerMode = viewServerSettings.classList.contains('owner-mode');
    const isPersonalMode = viewServerSettings.classList.contains('personal-mode');
    let dirty = false;
    if (isPersonalMode) {
      dirty = Boolean(personalPlaylistData) &&
              isFormDirty(fPersonalPlaylist, savedFormState.personalPlaylist);
    } else if (isOwnerMode) {
      const fBotDef = document.getElementById('form-owner-bot-defaults');
      dirty = isFormDirty(fOwnerEcon, savedFormState.ownerEconomy) ||
              isFormDirty(fBotDef, savedFormState.ownerBotDefaults) ||
              isStatusRotationDirty();
    } else {
      dirty =
        isFormDirty(fWelcome, savedFormState.welcome) ||
        isFormDirty(fMusic, savedFormState.music) ||
        isFormDirty(fAi, savedFormState.ai) ||
        isFormDirty(fManageMsg, savedFormState.manage);
    }
    setUnsavedBarVisible(dirty);
  }

  // ---------- 視圖切換與返回伺服器清單 ----------
  function returnToServerSelection() {
    if (viewServerSettings) {
      viewServerSettings.style.display = 'none';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.remove('personal-mode');
    }
    if (viewServerSelection) viewServerSelection.style.display = 'block';
    currentGuildId = null;
    currentGuildName = '';
    serverChips.forEach((c) => c.classList.remove('active'));
    setUnsavedBarVisible(false);
    if (window.location.hash) {
      history.replaceState(null, '', window.location.pathname);
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  if (btnBackToServers) {
    btnBackToServers.addEventListener('click', returnToServerSelection);
  }

  function closeTopbarUserDropdown() {
    const userDropdown = document.getElementById('topbar-user-dropdown');
    const userBtn = document.getElementById('topbar-user-btn');
    if (userDropdown) userDropdown.classList.remove('is-open');
    if (userBtn) {
      userBtn.classList.remove('is-active');
      userBtn.setAttribute('aria-expanded', 'false');
    }
  }

  function openSettingsViewForOwner() {
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'block';
      viewServerSettings.classList.remove('personal-mode');
      viewServerSettings.classList.add('owner-mode');
    }
    if (botInviteBanner) botInviteBanner.style.display = 'none';

    if (activeServerDisplay) activeServerDisplay.textContent = '👑 炙彗JI器人 (管理員設定)';
    if (activeServerIdDisplay) activeServerIdDisplay.textContent = '系統管理專區';

    switchTab('tab-owner');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function openSettingsViewForPersonal() {
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'block';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.add('personal-mode');
    }
    if (botInviteBanner) botInviteBanner.style.display = 'none';

    if (activeServerDisplay) activeServerDisplay.textContent = '🎵 個人設定 (歌單管理)';
    if (activeServerIdDisplay) activeServerIdDisplay.textContent = '個人專屬設定中心';

    history.replaceState(null, '', `${window.location.pathname}#personal`);
    switchTab('tab-personal');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  if (btnDropdownOwner) {
    btnDropdownOwner.addEventListener('click', () => {
      closeTopbarUserDropdown();
      openSettingsViewForOwner();
    });
  }

  if (btnDropdownPersonal) {
    btnDropdownPersonal.addEventListener('click', () => {
      closeTopbarUserDropdown();
      openSettingsViewForPersonal();
    });
  }

  if (btnEmptyOpenPersonal) {
    btnEmptyOpenPersonal.addEventListener('click', () => {
      openSettingsViewForPersonal();
    });
  }

  // ---------- Tab 切換邏輯 ----------
  function switchTab(tabId) {
    navTabs.forEach((tab) => {
      if (tab.getAttribute('data-tab') === tabId) {
        tab.classList.add('active');
      } else {
        tab.classList.remove('active');
      }
    });

    tabPanes.forEach((pane) => {
      if (pane.id === tabId) {
        pane.classList.add('active');
      } else {
        pane.classList.remove('active');
      }
    });

    // 若切換到擁有者專區，自動載入擁有者設定資料
    if (tabId === 'tab-owner') {
      loadOwnerEconomyConfig();
      loadOwnerCogsList();
      loadOwnerApiQuota();
      loadOwnerAiGuilds();
      loadOwnerBotDefaults();
      loadOwnerStatusRotation();
    } else if (tabId === 'tab-personal') {
      loadPersonalPlaylistData();
    }
    checkUnsavedChanges();
  }

  navTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const targetTab = tab.getAttribute('data-tab');
      switchTab(targetTab);
    });
  });

  if (btnSwitchOwner) {
    btnSwitchOwner.addEventListener('click', () => {
      openSettingsViewForOwner();
    });
  }

  // ---------- 伺服器切換邏輯 ----------
  function selectGuild(chip) {
    serverChips.forEach((c) => c.classList.remove('active'));
    chip.classList.add('active');

    currentGuildId = chip.getAttribute('data-guild-id');
    currentGuildName = chip.getAttribute('data-guild-name');
    const botInGuild = chip.getAttribute('data-bot-in') === 'true';

    if (activeServerDisplay) activeServerDisplay.textContent = currentGuildName;
    if (activeServerIdDisplay) activeServerIdDisplay.textContent = `ID: ${currentGuildId}`;

    if (botInviteBanner) {
      botInviteBanner.style.display = botInGuild ? 'none' : 'flex';
    }

    // 切換視圖至伺服器設定畫面
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'block';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.remove('personal-mode');
    }

    // 載入該伺服器的即時設定與頻道清單
    switchTab('tab-welcome');
    loadGuildData(currentGuildId);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  serverChips.forEach((chip) => {
    chip.addEventListener('click', () => selectGuild(chip));
  });

  // ---------- 載入伺服器資料與各模組設定 ----------
  async function loadGuildData(guildId) {
    if (!guildId) return;

    let data;
    try {
      const res = await fetch(`/api/panel/guild/${guildId}/data`);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showToast(err.message || '載入伺服器設定失敗', 'error');
        return;
      }
      data = await res.json();
    } catch (netErr) {
      console.error('Fetch guild data failed:', netErr);
      showToast('網路連線失敗，無法讀取伺服器設定', 'error');
      return;
    }

    try {
      currentChannels = data.channels || [];
      currentRoles = data.roles || [];
      currentMembers = data.members || [];
      currentEmojis = data.emojis || [];
      currentCommands = data.commands || [];
      currentReactionRoles = data.reaction_roles_messages || [];
      currentManageData = data.manage || { msg_history: {}, warnings: [] };

      // 1. 填入下拉選單 (歡迎頻道、身分組與管理模組等)
      populateDropdowns(data.welcome, data.music, data.ai, currentManageData);

      // 2. 渲染自動回覆規則清單
      renderAutoReplyRules(data.auto_reply_rules || []);

      // 3. 渲染表符身分組配置
      renderReactionRoles(currentReactionRoles);

      // 4. 渲染伺服器管理模組 (訊息紀錄狀態與警告清單)
      renderManageMsgHistoryBadges(currentManageData.msg_history || {});
      renderManageWarnings();

      // 5. 渲染指令清單 (確保 owner_guild_only 依身分嚴格隔離)
      renderCommandsTable(currentCommands);

      // 5. 處理 AI 智慧助手封測授權狀態 (未授權時全面鎖定控制項)
      const isAiAuthorized = data.ai_authorized !== false;
      currentGuildAiAuthorized = isAiAuthorized;
      const aiUnauthBanner = document.getElementById('ai-unauthorized-banner');
      if (aiUnauthBanner) {
        aiUnauthBanner.style.display = isAiAuthorized ? 'none' : 'block';
      }
      const formAi = document.getElementById('form-ai');
      if (formAi) {
        formAi.querySelectorAll('input, select, textarea, button').forEach((el) => {
          el.disabled = !isAiAuthorized;
        });
        formAi.style.opacity = isAiAuthorized ? '1' : '0.45';
        formAi.style.pointerEvents = isAiAuthorized ? 'auto' : 'none';
        const aiSubmit = formAi.querySelector('.btn-save-setting');
        const aiReset = document.getElementById('btn-reset-ai');
        if (aiSubmit) {
          aiSubmit.disabled = !isAiAuthorized;
          aiSubmit.title = isAiAuthorized ? '' : '本伺服器尚未獲得 AI 封測授權';
        }
        if (aiReset) {
          aiReset.disabled = !isAiAuthorized;
          aiReset.title = isAiAuthorized ? '' : '本伺服器尚未獲得 AI 封測授權';
        }
      }
    } catch (renderErr) {
      console.error('UI rendering failed:', renderErr);
    }
  }

  // ---------- 可輸入即時搜尋下拉選單 (Searchable Combobox) ----------
  function enhanceSearchableSelect(selectEl) {
    if (!selectEl) return;
    if (typeof selectEl._searchableSync === 'function') {
      selectEl._searchableSync();
      return;
    }

    const wrap = document.createElement('div');
    wrap.className = 'searchable-select-wrap';
    selectEl.parentNode.insertBefore(wrap, selectEl);
    wrap.appendChild(selectEl);
    selectEl.style.display = 'none';

    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'form-control searchable-select-input';
    input.autocomplete = 'off';
    input.spellcheck = false;

    const menu = document.createElement('div');
    menu.className = 'searchable-select-menu';

    wrap.appendChild(input);
    wrap.appendChild(menu);

    if (selectEl.id) {
      const assocLabel = document.querySelector(`label[for="${selectEl.id}"]`);
      if (assocLabel) {
        assocLabel.addEventListener('click', (e) => {
          e.preventDefault();
          input.focus();
        });
      }
    }

    let highlightedIndex = -1;

    function getSelectedLabel() {
      const opts = Array.from(selectEl.options);
      const found = opts.find((o) => String(o.value) === String(selectEl.value)) || opts[0];
      return found ? found.textContent : '';
    }

    function syncDisplayFromSelect() {
      input.disabled = Boolean(selectEl.disabled);
      const label = getSelectedLabel();
      if (!wrap.classList.contains('is-open')) {
        input.value = label;
        input.placeholder = label || '輸入關鍵字搜尋...';
      }
    }

    function renderMenu(query = '') {
      const q = String(query || '').trim().toLowerCase();
      const allOptions = Array.from(selectEl.options);
      const filtered = q
        ? allOptions.filter(
            (o) =>
              o.textContent.toLowerCase().includes(q) ||
              String(o.value).toLowerCase().includes(q)
          )
        : allOptions;

      menu.innerHTML = '';
      if (filtered.length === 0) {
        const emptyEl = document.createElement('div');
        emptyEl.className = 'searchable-select-empty';
        emptyEl.textContent = `找不到符合「${query.trim()}」的選項`;
        menu.appendChild(emptyEl);
        return;
      }

      if (highlightedIndex >= filtered.length) {
        highlightedIndex = filtered.length - 1;
      }

      const frag = document.createDocumentFragment();
      filtered.forEach((opt, i) => {
        const item = document.createElement('div');
        item.className = 'searchable-select-option';
        if (String(opt.value) === String(selectEl.value)) {
          item.classList.add('is-selected');
        }
        if (i === highlightedIndex) {
          item.classList.add('is-highlighted');
        }
        item.dataset.value = opt.value;
        item.textContent = opt.textContent;

        item.addEventListener('mousedown', (e) => {
          e.preventDefault();
          selectOption(opt.value);
        });

        frag.appendChild(item);
      });
      menu.appendChild(frag);
    }

    function openMenu() {
      if (selectEl.disabled || input.disabled) return;
      document.querySelectorAll('.searchable-select-wrap.is-open').forEach((otherWrap) => {
        if (otherWrap !== wrap) {
          otherWrap.classList.remove('is-open');
          const sel = otherWrap.querySelector('select');
          if (sel && typeof sel._searchableSync === 'function') {
            sel._searchableSync();
          }
        }
      });

      const rect = input.getBoundingClientRect();
      const modalBody = input.closest('.modal-body');
      const bottomBarReserve = !modalBody && unsavedBar && unsavedBar.classList.contains('is-visible') ? 96 : 24;
      const containerBottom = modalBody
        ? modalBody.getBoundingClientRect().bottom
        : window.innerHeight - bottomBarReserve;
      const containerTop = modalBody
        ? modalBody.getBoundingClientRect().top
        : 80;
      const spaceBelow = containerBottom - rect.bottom;
      const spaceAbove = rect.top - containerTop;
      const shouldFlipUp = spaceBelow < 236 && spaceAbove > spaceBelow;
      menu.classList.toggle('flip-up', shouldFlipUp);
      const availableSpace = shouldFlipUp ? spaceAbove : spaceBelow;
      menu.style.maxHeight = `${Math.max(120, Math.min(220, Math.floor(availableSpace - 12)))}px`;

      wrap.classList.add('is-open');
      const currentLabel = getSelectedLabel();
      input.placeholder = currentLabel || '輸入關鍵字搜尋...';
      input.value = '';
      highlightedIndex = -1;
      renderMenu('');

      const selectedItem = menu.querySelector('.searchable-select-option.is-selected');
      if (selectedItem && selectedItem.scrollIntoView) {
        selectedItem.scrollIntoView({ block: 'nearest' });
      }
    }

    function closeMenu() {
      if (!wrap.classList.contains('is-open')) return;
      wrap.classList.remove('is-open');
      syncDisplayFromSelect();
    }

    function selectOption(val) {
      selectEl.value = val;
      selectEl.dispatchEvent(new Event('change', { bubbles: true }));
      closeMenu();
      input.blur();
    }

    input.addEventListener('focus', () => {
      if (!wrap.classList.contains('is-open')) {
        openMenu();
      }
    });

    input.addEventListener('click', () => {
      if (!wrap.classList.contains('is-open')) {
        openMenu();
      }
    });

    input.addEventListener('input', () => {
      if (!wrap.classList.contains('is-open')) {
        wrap.classList.add('is-open');
      }
      highlightedIndex = 0;
      renderMenu(input.value);
    });

    input.addEventListener('keydown', (e) => {
      const items = menu.querySelectorAll('.searchable-select-option');
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (!wrap.classList.contains('is-open')) {
          openMenu();
          return;
        }
        if (items.length > 0) {
          highlightedIndex = (highlightedIndex + 1) % items.length;
          items.forEach((el, idx) => el.classList.toggle('is-highlighted', idx === highlightedIndex));
          if (items[highlightedIndex] && items[highlightedIndex].scrollIntoView) {
            items[highlightedIndex].scrollIntoView({ block: 'nearest' });
          }
        }
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (!wrap.classList.contains('is-open')) {
          openMenu();
          return;
        }
        if (items.length > 0) {
          highlightedIndex = (highlightedIndex - 1 + items.length) % items.length;
          items.forEach((el, idx) => el.classList.toggle('is-highlighted', idx === highlightedIndex));
          if (items[highlightedIndex] && items[highlightedIndex].scrollIntoView) {
            items[highlightedIndex].scrollIntoView({ block: 'nearest' });
          }
        }
      } else if (e.key === 'Enter') {
        if (wrap.classList.contains('is-open')) {
          e.preventDefault();
          const target = items[highlightedIndex >= 0 ? highlightedIndex : 0];
          if (target) {
            selectOption(target.dataset.value);
          } else {
            closeMenu();
            input.blur();
          }
        }
      } else if (e.key === 'Escape') {
        if (wrap.classList.contains('is-open')) {
          e.preventDefault();
          e.stopPropagation();
          closeMenu();
          input.blur();
        }
      }
    });

    input.addEventListener('blur', () => {
      setTimeout(() => {
        closeMenu();
      }, 120);
    });

    selectEl._searchableSync = syncDisplayFromSelect;
    syncDisplayFromSelect();
  }

  function refreshAllSearchableSelects() {
    const ids = [
      'select-welcome-channel',
      'select-rules-channel',
      'select-role-channel',
      'select-auto-role',
      'select-music-channel',
      'select-ai-channel',
      'select-manage-msg-history-channel',
      'select-manage-warn-filter-member',
      'modal-manage-warn-member',
      'modal-rule-channel',
      'modal-rr-channel',
      'modal-rr-new-role',
    ];
    ids.forEach((id) => {
      const el = document.getElementById(id);
      if (el) enhanceSearchableSelect(el);
    });
    document.querySelectorAll('.rr-draft-role-select').forEach((el) => {
      enhanceSearchableSelect(el);
    });
  }

  function populateDropdowns(welcomeCfg = {}, musicCfg = {}, aiCfg = {}, manageCfg = {}) {
    const welcomeSelect = document.getElementById('select-welcome-channel');
    const rulesSelect = document.getElementById('select-rules-channel');
    const roleSelect = document.getElementById('select-role-channel');
    const autoRoleSelect = document.getElementById('select-auto-role');
    const musicSelect = document.getElementById('select-music-channel');
    const aiChannelSelect = document.getElementById('select-ai-channel');
    const manageMsgChannelSelect = document.getElementById('select-manage-msg-history-channel');
    const manageWarnFilterSelect = document.getElementById('select-manage-warn-filter-member');
    const modalManageWarnMemberSelect = document.getElementById('modal-manage-warn-member');
    const modalRuleChannelSelect = document.getElementById('modal-rule-channel');
    const modalRrChannelSelect = document.getElementById('modal-rr-channel');

    function fillChannels(selectEl, selectedVal, defaultLabel) {
      if (!selectEl) return;
      selectEl.innerHTML = `<option value="">-- ${defaultLabel} --</option>`;
      const frag = document.createDocumentFragment();
      currentChannels.forEach((ch) => {
        const opt = document.createElement('option');
        opt.value = ch.id;
        opt.textContent = `# ${ch.name}`;
        if (String(ch.id) === String(selectedVal)) opt.selected = true;
        frag.appendChild(opt);
      });
      selectEl.appendChild(frag);
    }

    const msgHistoryCfg = (manageCfg && manageCfg.msg_history) ? manageCfg.msg_history : {};
    fillChannels(welcomeSelect, welcomeCfg.welcome_channel_id, '未設定（停用發送）');
    fillChannels(rulesSelect, welcomeCfg.rules_channel_id, '未指定（略過提及）');
    fillChannels(roleSelect, welcomeCfg.role_channel_id, '未指定（略過提及）');
    fillChannels(musicSelect, musicCfg.music_channel_id, '未綁定（所有頻道皆可使用）');
    fillChannels(aiChannelSelect, aiCfg.channel_id, '未綁定（所有文字頻道皆可使用）');
    fillChannels(manageMsgChannelSelect, msgHistoryCfg.log_channel_id || '', '未設定');
    fillChannels(modalRuleChannelSelect, '', '全伺服器所有文字頻道生效');
    fillChannels(modalRrChannelSelect, welcomeCfg.role_channel_id || '', '請選擇要發送領取訊息的文字頻道');

    const manageMsgEnabled = document.getElementById('manage-msg-history-enabled');
    const manageMsgAdminOnly = document.getElementById('manage-msg-history-admin-only');
    if (manageMsgEnabled) manageMsgEnabled.checked = Boolean(msgHistoryCfg.enabled);
    if (manageMsgAdminOnly) {
      manageMsgAdminOnly.checked = msgHistoryCfg.everyone_visible !== true;
    }

    function fillMembers(selectEl, selectedVal, defaultLabel) {
      if (!selectEl) return;
      selectEl.innerHTML = `<option value="">-- ${defaultLabel} --</option>`;
      const frag = document.createDocumentFragment();
      currentMembers.forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m.id;
        const uname = m.username ? ` (@${m.username})` : '';
        opt.textContent = `${m.name || m.username || m.id}${uname}`;
        if (String(m.id) === String(selectedVal)) opt.selected = true;
        frag.appendChild(opt);
      });
      selectEl.appendChild(frag);
    }

    fillMembers(manageWarnFilterSelect, '', '所有成員');
    fillMembers(modalManageWarnMemberSelect, '', '請選擇成員');

    if (autoRoleSelect) {
      autoRoleSelect.innerHTML = '<option value="">-- 未設定（不自動賦予） --</option>';
      const roleFrag = document.createDocumentFragment();
      currentRoles.forEach((r) => {
        const opt = document.createElement('option');
        opt.value = r.id;
        opt.textContent = `@ ${r.name}`;
        if (String(r.id) === String(welcomeCfg.auto_role_id)) opt.selected = true;
        roleFrag.appendChild(opt);
      });
      autoRoleSelect.appendChild(roleFrag);
    }

    // 填入 AI 智慧助手表單
    const aiEnabled = document.getElementById('ai-enabled');
    const aiModelSelect = document.getElementById('select-ai-model');
    const aiCustomWrap = document.getElementById('ai-custom-model-wrap');
    const aiCustomInput = document.getElementById('ai-custom-model-input');
    const aiInstruction = document.getElementById('ai-instruction');
    const aiTemp = document.getElementById('ai-temperature');
    const aiTokens = document.getElementById('ai-max-tokens');

    if (aiEnabled) aiEnabled.checked = aiCfg.is_enabled !== false;
    if (aiModelSelect) {
      const presetModels = Array.from(aiModelSelect.options)
        .map((opt) => opt.value)
        .filter((val) => val && val !== 'custom');
      const modelVal = aiCfg.model || 'auto';
      if (presetModels.includes(modelVal)) {
        aiModelSelect.value = modelVal;
        if (aiCustomWrap) aiCustomWrap.style.display = 'none';
        if (aiCustomInput) aiCustomInput.value = '';
      } else {
        aiModelSelect.value = 'custom';
        if (aiCustomWrap) aiCustomWrap.style.display = 'block';
        if (aiCustomInput) aiCustomInput.value = modelVal;
      }
    }
    if (aiInstruction) aiInstruction.value = aiCfg.instruction || '';
    if (aiTemp) aiTemp.value = aiCfg.temperature !== undefined ? aiCfg.temperature : 0.7;
    if (aiTokens) aiTokens.value = aiCfg.max_tokens !== undefined ? aiCfg.max_tokens : 3000;

    refreshAllSearchableSelects();
    savedFormState.welcome = getFormState(document.getElementById('form-welcome'));
    savedFormState.music = getFormState(document.getElementById('form-music'));
    savedFormState.ai = getFormState(document.getElementById('form-ai'));
    savedFormState.manage = getFormState(document.getElementById('form-manage-msg-history'));
    checkUnsavedChanges();
  }

  // ---------- 歡迎訊息設定儲存與清除 ----------
  const formWelcome = document.getElementById('form-welcome');
  if (formWelcome) {
    formWelcome.addEventListener('change', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formWelcome.addEventListener('input', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formWelcome.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;

      const payload = {
        action: 'save',
        welcome_channel_id: document.getElementById('select-welcome-channel').value || null,
        rules_channel_id: document.getElementById('select-rules-channel').value || null,
        role_channel_id: document.getElementById('select-role-channel').value || null,
        auto_role_id: document.getElementById('select-auto-role').value || null,
      };

      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/welcome`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
          savedFormState.welcome = getFormState(formWelcome);
          checkUnsavedChanges();
          showToast(data.message || '歡迎訊息設定已儲存！');
        } else {
          showToast(data.message || '儲存失敗', 'error');
        }
      } catch (err) {
        showToast('儲存請求發生網路錯誤', 'error');
      }
    });
  }

  const btnClearWelcome = document.getElementById('btn-clear-welcome');
  if (btnClearWelcome) {
    btnClearWelcome.addEventListener('click', () => {
      if (!currentGuildId) return;
      showConfirmModal({
        title: '⚠️ 確認清除歡迎設定',
        message: '確定要清除此伺服器的「歡迎訊息與身分組」設定嗎？清除後新進成員將不會收到歡迎訊息與自動身分組，此操作無法復原。',
        confirmText: '確認清除',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch(`/api/panel/guild/${currentGuildId}/welcome`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'clear' }),
            });
            const data = await res.json();
            if (res.ok) {
              showToast(data.message || '設定已清除');
              document.getElementById('select-welcome-channel').value = '';
              document.getElementById('select-rules-channel').value = '';
              document.getElementById('select-role-channel').value = '';
              document.getElementById('select-auto-role').value = '';
              refreshAllSearchableSelects();
              savedFormState.welcome = getFormState(formWelcome);
              checkUnsavedChanges();
            } else {
              showToast(data.message || '清除失敗', 'error');
            }
          } catch (err) {
            showToast('請求發生網路錯誤', 'error');
          }
        },
      });
    });
  }

  // ---------- 音樂點歌頻道設定儲存與解除 ----------
  const formMusic = document.getElementById('form-music');
  if (formMusic) {
    formMusic.addEventListener('change', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formMusic.addEventListener('input', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formMusic.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;

      const musicChannelId = document.getElementById('select-music-channel').value || null;
      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/music`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ music_channel_id: musicChannelId }),
        });
        const data = await res.json();
        if (res.ok) {
          savedFormState.music = getFormState(formMusic);
          checkUnsavedChanges();
          showToast(data.message || '點歌頻道設定已儲存！');
        } else {
          showToast(data.message || '儲存失敗', 'error');
        }
      } catch (err) {
        showToast('儲存請求發生網路錯誤', 'error');
      }
    });
  }

  const btnClearMusic = document.getElementById('btn-clear-music');
  if (btnClearMusic) {
    btnClearMusic.addEventListener('click', () => {
      if (!currentGuildId) return;
      showConfirmModal({
        title: '⚠️ 確認清除音樂點歌設定',
        message: '確定要解除此伺服器的「專屬點歌頻道」綁定嗎？清除後所有文字頻道皆可使用點歌指令。',
        confirmText: '確認清除',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch(`/api/panel/guild/${currentGuildId}/music`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ music_channel_id: null }),
            });
            const data = await res.json();
            if (res.ok) {
              showToast(data.message || '已解除頻道綁定');
              document.getElementById('select-music-channel').value = '';
              refreshAllSearchableSelects();
              savedFormState.music = getFormState(formMusic);
              checkUnsavedChanges();
            } else {
              showToast(data.message || '操作失敗', 'error');
            }
          } catch (err) {
            showToast('請求發生網路錯誤', 'error');
          }
        },
      });
    });
  }

  // ---------- AI 智慧助手與人設自訂 (AI Module) ----------
  const formAi = document.getElementById('form-ai');
  const selectAiModel = document.getElementById('select-ai-model');
  const aiCustomWrap = document.getElementById('ai-custom-model-wrap');

  if (selectAiModel && aiCustomWrap) {
    selectAiModel.addEventListener('change', () => {
      if (selectAiModel.value === 'custom') {
        aiCustomWrap.style.display = 'block';
        const inp = document.getElementById('ai-custom-model-input');
        if (inp) inp.focus();
      } else {
        aiCustomWrap.style.display = 'none';
      }
      checkUnsavedChanges();
    });
  }

  if (formAi) {
    formAi.addEventListener('change', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formAi.addEventListener('input', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formAi.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;
      if (!currentGuildAiAuthorized) {
        showToast('本伺服器尚未獲得 AI 封測授權，無法儲存或修改設定', 'error');
        return;
      }

      const modelSelectVal = document.getElementById('select-ai-model').value;
      const customModelVal = (document.getElementById('ai-custom-model-input').value || '').trim();
      const finalModel = modelSelectVal === 'custom' ? (customModelVal || 'auto') : modelSelectVal;

      const payload = {
        action: 'save',
        is_enabled: document.getElementById('ai-enabled').checked,
        model: finalModel,
        channel_id: document.getElementById('select-ai-channel').value || null,
        instruction: document.getElementById('ai-instruction').value,
        temperature: parseFloat(document.getElementById('ai-temperature').value) || 0.7,
        max_tokens: parseInt(document.getElementById('ai-max-tokens').value) || 3000,
      };

      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/ai`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
          savedFormState.ai = getFormState(formAi);
          checkUnsavedChanges();
          showToast(data.message || 'AI 設定已成功儲存！');
        } else {
          showToast(data.message || '儲存失敗', 'error');
        }
      } catch (err) {
        showToast('儲存請求發生網路錯誤', 'error');
      }
    });
  }

  const btnResetAi = document.getElementById('btn-reset-ai');
  if (btnResetAi) {
    btnResetAi.addEventListener('click', () => {
      if (!currentGuildId) return;
      if (!currentGuildAiAuthorized) {
        showToast('本伺服器尚未獲得 AI 封測授權，無法重設設定', 'error');
        return;
      }
      showConfirmModal({
        title: '⚠️ 確認重設 AI 設定',
        message: '確定要將此伺服器的「AI 智慧助手與人設」還原為系統預設值嗎？自訂的人設指令將會被清除。',
        confirmText: '確認重設',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch(`/api/panel/guild/${currentGuildId}/ai`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'reset' }),
            });
            const data = await res.json();
            if (res.ok && data.ai) {
              const ai = data.ai;
              document.getElementById('ai-enabled').checked = ai.is_enabled;
              document.getElementById('select-ai-model').value = ai.model || 'auto';
              if (aiCustomWrap) aiCustomWrap.style.display = 'none';
              document.getElementById('select-ai-channel').value = ai.channel_id || '';
              document.getElementById('ai-instruction').value = ai.instruction || '';
              document.getElementById('ai-temperature').value = ai.temperature !== undefined ? ai.temperature : 0.7;
              document.getElementById('ai-max-tokens').value = ai.max_tokens !== undefined ? ai.max_tokens : 3000;
              refreshAllSearchableSelects();
              savedFormState.ai = getFormState(formAi);
              checkUnsavedChanges();
              showToast(data.message || '已還原為預設設定');
            } else {
              showToast(data.message || '重設失敗', 'error');
            }
          } catch (err) {
            showToast('請求發生網路錯誤', 'error');
          }
        },
      });
    });
  }

  // ---------- 伺服器管理模組 (Manage Module) ----------
  function renderManageMsgHistoryBadges(msgCfg = {}) {
    const container = document.getElementById('manage-msg-history-badges');
    if (!container) return;

    const badges = [];
    if (msgCfg.enabled) {
      badges.push('<span class="rule-status-badge active">🟢 啟用中</span>');
    } else {
      badges.push('<span class="rule-status-badge paused">⏸️ 已停用</span>');
    }

    if (msgCfg.log_channel_id) {
      if (msgCfg.channel_exists === false) {
        badges.push('<span class="rule-status-badge paused">⚠️ 頻道不存在</span>');
      } else if (msgCfg.everyone_visible === false) {
        badges.push('<span class="rule-scope-badge">🔒 僅管理員可見</span>');
      } else if (msgCfg.everyone_visible === true) {
        badges.push('<span class="rule-scope-badge">🔓 一般成員可見</span>');
      }
    }
    container.innerHTML = badges.join('');
  }

  function formatManageTimestamp(ts) {
    if (!ts) return '未知時間';
    try {
      return new Date(Number(ts) * 1000).toLocaleString('zh-TW', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch (err) {
      return '未知時間';
    }
  }

  function renderManageWarnings() {
    const container = document.getElementById('manage-warnings-list-container');
    const filterSelect = document.getElementById('select-manage-warn-filter-member');
    const searchInput = document.getElementById('input-manage-warn-search');
    const btnClearMember = document.getElementById('btn-manage-warnings-clear');
    if (!container) return;

    const allWarnings = Array.isArray(currentManageData.warnings) ? currentManageData.warnings : [];
    const selectedMemberId = filterSelect ? String(filterSelect.value || '').trim() : '';
    const query = searchInput ? String(searchInput.value || '').trim().toLowerCase() : '';

    const filtered = allWarnings.filter((w) => {
      if (selectedMemberId && String(w.user_id) !== selectedMemberId) return false;
      if (query) {
        const hay = `${w.user_name || ''} ${w.user_id || ''} ${w.reason || ''} ${w.moderator_name || ''} #${w.id}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    if (btnClearMember) {
      const memberHasWarnings = Boolean(selectedMemberId) && allWarnings.some((w) => String(w.user_id) === selectedMemberId);
      btnClearMember.style.display = memberHasWarnings ? 'inline-flex' : 'none';
    }

    if (filtered.length === 0) {
      const emptyMsg = allWarnings.length === 0
        ? '此伺服器目前沒有任何成員警告紀錄。'
        : '沒有符合篩選條件的警告紀錄。';
      container.innerHTML = `<div class="empty-rules-hint">${emptyMsg}</div>`;
      return;
    }

    container.innerHTML = filtered.map((w) => `
      <div class="manage-warning-card">
        <div class="manage-warning-header">
          <div class="manage-warning-meta">
            <span class="manage-warning-id">#${escapeHtml(String(w.id))}</span>
            <span class="manage-warning-member">${escapeHtml(w.user_name || `成員 ${w.user_id}`)}</span>
            <span class="rule-scope-badge">ID: ${escapeHtml(String(w.user_id))}</span>
          </div>
          <button
            type="button"
            class="btn-icon-action danger btn-manage-warn-del"
            data-warning-id="${escapeHtml(String(w.id))}"
            data-user-id="${escapeHtml(String(w.user_id))}"
            data-user-name="${escapeHtml(w.user_name || `成員 ${w.user_id}`)}"
          >刪除</button>
        </div>
        <div class="manage-warning-reason">${escapeHtml(w.reason || '')}</div>
        <div class="manage-warning-footer">
          <span>執行者：${escapeHtml(w.moderator_name || `管理員 ${w.moderator_id}`)}</span>
          <span>${escapeHtml(formatManageTimestamp(w.created_at))}</span>
        </div>
      </div>
    `).join('');

    container.querySelectorAll('.btn-manage-warn-del').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!currentGuildId) return;
        const wid = btn.getAttribute('data-warning-id');
        const uid = btn.getAttribute('data-user-id');
        const uname = btn.getAttribute('data-user-name') || uid;
        showConfirmModal({
          title: '⚠️ 確認刪除警告紀錄',
          message: `確定要刪除「${uname}」的警告 #${wid} 嗎？此操作無法復原。`,
          confirmText: '確認刪除',
          cancelText: '取消',
          onConfirm: async () => {
            try {
              const res = await fetch(`/api/panel/guild/${currentGuildId}/manage/warnings/delete`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ warning_id: Number(wid), user_id: uid }),
              });
              const data = await res.json();
              if (res.ok) {
                currentManageData.warnings = Array.isArray(data.warnings) ? data.warnings : [];
                renderManageWarnings();
                showToast(data.message || `已刪除警告 #${wid}`);
              } else {
                showToast(data.message || '刪除失敗', 'error');
              }
            } catch (err) {
              showToast('網路請求錯誤', 'error');
            }
          },
        });
      });
    });
  }

  const formManageMsg = document.getElementById('form-manage-msg-history');
  if (formManageMsg) {
    formManageMsg.addEventListener('change', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formManageMsg.addEventListener('input', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('searchable-select-input')) return;
      checkUnsavedChanges();
    });
    formManageMsg.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;

      const enabledEl = document.getElementById('manage-msg-history-enabled');
      const chEl = document.getElementById('select-manage-msg-history-channel');
      const adminOnlyEl = document.getElementById('manage-msg-history-admin-only');
      const payload = {
        action: 'save',
        enabled: enabledEl ? Boolean(enabledEl.checked) : false,
        log_channel_id: chEl ? (chEl.value || null) : null,
        admin_only: adminOnlyEl ? Boolean(adminOnlyEl.checked) : true,
      };

      const loading = showLoadingToast('正在儲存訊息紀錄設定...');
      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/manage/msg-history`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
          currentManageData.msg_history = data.msg_history || {};
          renderManageMsgHistoryBadges(currentManageData.msg_history);
          savedFormState.manage = getFormState(formManageMsg);
          checkUnsavedChanges();
          showToast(data.message || '訊息紀錄設定已儲存！');
        } else {
          showToast(data.message || '儲存失敗', 'error');
        }
      } catch (err) {
        showToast('儲存請求發生網路錯誤', 'error');
      } finally {
        loading.dismiss();
      }
    });
  }

  const btnClearManageMsg = document.getElementById('btn-clear-manage-msg-history');
  if (btnClearManageMsg) {
    btnClearManageMsg.addEventListener('click', () => {
      if (!currentGuildId) return;
      showConfirmModal({
        title: '⚠️ 確認停用訊息紀錄',
        message: '確定要停用此伺服器的訊息修改與刪除紀錄嗎？原有紀錄頻道與歷史訊息將被保留。',
        confirmText: '確認停用',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch(`/api/panel/guild/${currentGuildId}/manage/msg-history`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'disable' }),
            });
            const data = await res.json();
            if (res.ok) {
              const enabledEl = document.getElementById('manage-msg-history-enabled');
              if (enabledEl) enabledEl.checked = false;
              currentManageData.msg_history = data.msg_history || {};
              renderManageMsgHistoryBadges(currentManageData.msg_history);
              savedFormState.manage = getFormState(formManageMsg);
              checkUnsavedChanges();
              showToast(data.message || '已停用訊息紀錄');
            } else {
              showToast(data.message || '停用失敗', 'error');
            }
          } catch (err) {
            showToast('請求發生網路錯誤', 'error');
          }
        },
      });
    });
  }

  const btnCreateManageMsgChannel = document.getElementById('btn-create-manage-msg-channel');
  if (btnCreateManageMsgChannel) {
    btnCreateManageMsgChannel.addEventListener('click', async () => {
      if (!currentGuildId) return;
      const adminOnlyEl = document.getElementById('manage-msg-history-admin-only');
      const adminOnly = adminOnlyEl ? Boolean(adminOnlyEl.checked) : true;
      btnCreateManageMsgChannel.disabled = true;
      const loading = showLoadingToast('正在建立訊息紀錄頻道...');
      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/manage/msg-history`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'create_channel', admin_only: adminOnly }),
        });
        const data = await res.json();
        if (res.ok) {
          if (data.created_channel && data.created_channel.id) {
            const createdCh = data.created_channel;
            if (!currentChannels.some((c) => String(c.id) === String(createdCh.id))) {
              currentChannels.push(createdCh);
              [
                'select-welcome-channel',
                'select-rules-channel',
                'select-role-channel',
                'select-music-channel',
                'select-ai-channel',
                'select-manage-msg-history-channel',
                'modal-rule-channel',
                'modal-rr-channel',
              ].forEach((selId) => {
                const selEl = document.getElementById(selId);
                if (!selEl) return;
                const opt = document.createElement('option');
                opt.value = createdCh.id;
                opt.textContent = `# ${createdCh.name}`;
                selEl.appendChild(opt);
              });
            }
          }
          const mh = data.msg_history || {};
          const chEl = document.getElementById('select-manage-msg-history-channel');
          const enabledEl = document.getElementById('manage-msg-history-enabled');
          if (chEl && mh.log_channel_id) chEl.value = String(mh.log_channel_id);
          if (enabledEl) enabledEl.checked = Boolean(mh.enabled);
          currentManageData.msg_history = mh;
          renderManageMsgHistoryBadges(mh);
          refreshAllSearchableSelects();
          savedFormState.manage = getFormState(formManageMsg);
          checkUnsavedChanges();
          showToast(data.message || '已建立訊息紀錄頻道！');
        } else {
          showToast(data.message || '建立頻道失敗', 'error');
        }
      } catch (err) {
        showToast('建立頻道請求發生網路錯誤', 'error');
      } finally {
        loading.dismiss();
        btnCreateManageMsgChannel.disabled = false;
      }
    });
  }

  const selectManageWarnFilter = document.getElementById('select-manage-warn-filter-member');
  if (selectManageWarnFilter) {
    selectManageWarnFilter.addEventListener('change', () => {
      renderManageWarnings();
    });
  }

  const inputManageWarnSearch = document.getElementById('input-manage-warn-search');
  if (inputManageWarnSearch) {
    inputManageWarnSearch.addEventListener('input', () => {
      renderManageWarnings();
    });
  }

  const btnClearMemberWarnings = document.getElementById('btn-manage-warnings-clear');
  if (btnClearMemberWarnings) {
    btnClearMemberWarnings.addEventListener('click', () => {
      if (!currentGuildId || !selectManageWarnFilter) return;
      const uid = String(selectManageWarnFilter.value || '').trim();
      if (!uid) return;
      const memberObj = currentMembers.find((m) => String(m.id) === uid);
      const memberLabel = memberObj ? (memberObj.name || memberObj.username || uid) : uid;
      showConfirmModal({
        title: '⚠️ 確認清空成員警告',
        message: `確定要永久清空「${memberLabel}」在本伺服器的全部警告紀錄嗎？此操作無法復原。`,
        confirmText: '確認清空',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch(`/api/panel/guild/${currentGuildId}/manage/warnings/clear`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ user_id: uid }),
            });
            const data = await res.json();
            if (res.ok) {
              currentManageData.warnings = Array.isArray(data.warnings) ? data.warnings : [];
              renderManageWarnings();
              showToast(data.message || '已清空成員警告紀錄');
            } else {
              showToast(data.message || '清空失敗', 'error');
            }
          } catch (err) {
            showToast('網路請求錯誤', 'error');
          }
        },
      });
    });
  }

  const modalManageWarn = document.getElementById('modal-manage-warn');
  const formModalManageWarn = document.getElementById('form-modal-manage-warn');
  const btnOpenManageWarnModal = document.getElementById('btn-open-manage-warn-modal');
  const btnCloseManageWarn = document.getElementById('modal-manage-warn-close');
  const btnCancelManageWarn = document.getElementById('modal-manage-warn-cancel');

  function openManageWarnModal() {
    if (!modalManageWarn) return;
    const memberSel = document.getElementById('modal-manage-warn-member');
    const reasonEl = document.getElementById('modal-manage-warn-reason');
    if (memberSel && selectManageWarnFilter && selectManageWarnFilter.value) {
      memberSel.value = selectManageWarnFilter.value;
    } else if (memberSel) {
      memberSel.value = '';
    }
    if (reasonEl) reasonEl.value = '';
    refreshAllSearchableSelects();
    modalManageWarn.style.display = 'flex';
    modalManageWarn.setAttribute('aria-hidden', 'false');
    syncModalScrollLock();
  }

  function closeManageWarnModal() {
    if (!modalManageWarn) return;
    modalManageWarn.style.display = 'none';
    modalManageWarn.setAttribute('aria-hidden', 'true');
    syncModalScrollLock();
  }

  if (btnOpenManageWarnModal) btnOpenManageWarnModal.addEventListener('click', openManageWarnModal);
  if (btnCloseManageWarn) btnCloseManageWarn.addEventListener('click', closeManageWarnModal);
  if (btnCancelManageWarn) btnCancelManageWarn.addEventListener('click', closeManageWarnModal);
  if (modalManageWarn) {
    modalManageWarn.addEventListener('click', (e) => {
      if (e.target === modalManageWarn) closeManageWarnModal();
    });
  }

  if (formModalManageWarn) {
    formModalManageWarn.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;
      const memberSel = document.getElementById('modal-manage-warn-member');
      const reasonEl = document.getElementById('modal-manage-warn-reason');
      const submitBtn = document.getElementById('btn-modal-manage-warn-submit');
      const uid = memberSel ? String(memberSel.value || '').trim() : '';
      const reason = reasonEl ? String(reasonEl.value || '').trim() : '';

      if (!uid) {
        showToast('請選擇目標成員', 'error');
        return;
      }
      if (!reason) {
        showToast('請輸入警告原因', 'error');
        return;
      }

      if (submitBtn) submitBtn.disabled = true;
      const loading = showLoadingToast('正在新增成員警告...');
      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/manage/warnings/add`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_id: uid, reason }),
        });
        const data = await res.json();
        if (res.ok) {
          currentManageData.warnings = Array.isArray(data.warnings) ? data.warnings : [];
          renderManageWarnings();
          closeManageWarnModal();
          showToast(data.message || '已新增成員警告紀錄！');
        } else {
          showToast(data.message || '新增警告失敗', 'error');
        }
      } catch (err) {
        showToast('網路請求錯誤', 'error');
      } finally {
        loading.dismiss();
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  // ---------- 關鍵字自動回覆 (Auto Reply) ----------
  const autoReplyListContainer = document.getElementById('auto-reply-list-container');
  const modalAutoReply = document.getElementById('modal-auto-reply');
  const btnAddAutoReply = document.getElementById('btn-add-auto-reply');
  const modalCloseBtn = document.getElementById('modal-auto-reply-close');
  const modalCancelBtn = document.getElementById('modal-auto-reply-cancel');
  const formModalAutoReply = document.getElementById('form-modal-auto-reply');
  const modalRuleRepliesList = document.getElementById('modal-rule-replies-list');
  const btnAddReplyBlock = document.getElementById('btn-add-reply-block');
  let currentRulesList = [];
  let ruleDraftReplies = [''];

  function renderRuleReplyBlocks() {
    if (!modalRuleRepliesList) return;
    if (!ruleDraftReplies || ruleDraftReplies.length === 0) {
      ruleDraftReplies = [''];
    }

    modalRuleRepliesList.innerHTML = '';
    ruleDraftReplies.forEach((replyText, idx) => {
      const item = document.createElement('div');
      item.className = 'reply-block-item';
      const removeBtnHtml = ruleDraftReplies.length > 1
        ? `<button type="button" class="btn-remove-reply-block" data-idx="${idx}">✕ 移除</button>`
        : '';

      item.innerHTML = `
        <div class="reply-block-top">
          <span class="reply-block-badge">回覆區塊 #${idx + 1}</span>
          ${removeBtnHtml}
        </div>
        <textarea class="form-control reply-block-textarea" data-idx="${idx}" rows="2" placeholder="輸入此則回覆內容（可直接按 Enter 換行）...">${escapeHtml(replyText)}</textarea>
      `;
      modalRuleRepliesList.appendChild(item);
    });

    modalRuleRepliesList.querySelectorAll('.reply-block-textarea').forEach((ta) => {
      ta.addEventListener('input', (e) => {
        const idx = parseInt(ta.getAttribute('data-idx'), 10);
        if (!Number.isNaN(idx)) {
          ruleDraftReplies[idx] = e.target.value;
        }
      });
    });

    modalRuleRepliesList.querySelectorAll('.btn-remove-reply-block').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = parseInt(btn.getAttribute('data-idx'), 10);
        if (Number.isNaN(idx) || ruleDraftReplies.length <= 1) return;
        const previewRaw = String(ruleDraftReplies[idx] || '').trim().replace(/\s+/g, ' ');
        const previewText = previewRaw
          ? `「${previewRaw.length > 36 ? `${previewRaw.slice(0, 36)}…` : previewRaw}」`
          : '（空白回覆區塊）';
        showConfirmModal({
          title: '🗑️ 確認移除回覆區塊',
          message: `確定要移除第 #${idx + 1} 則回覆區塊${previewText}嗎？移除後需點擊「儲存規則」才會套用變更。`,
          confirmText: '確認移除',
          cancelText: '取消',
          onConfirm: () => {
            if (ruleDraftReplies.length <= 1 || idx < 0 || idx >= ruleDraftReplies.length) return;
            ruleDraftReplies.splice(idx, 1);
            renderRuleReplyBlocks();
          },
        });
      });
    });
  }

  if (btnAddReplyBlock) {
    btnAddReplyBlock.addEventListener('click', () => {
      if (ruleDraftReplies.length >= 10) {
        showToast('單條規則最多只能設定 10 則隨機回覆區塊', 'error');
        return;
      }
      ruleDraftReplies.push('');
      renderRuleReplyBlocks();
      if (modalRuleRepliesList) {
        const textareas = modalRuleRepliesList.querySelectorAll('.reply-block-textarea');
        const lastTa = textareas[textareas.length - 1];
        if (lastTa) lastTa.focus();
      }
    });
  }

  function renderAutoReplyRules(rules) {
    currentRulesList = rules;
    if (!autoReplyListContainer) return;

    if (!rules || rules.length === 0) {
      autoReplyListContainer.innerHTML = '<div class="empty-rules-hint">目前尚未設定任何關鍵字自動回覆規則。點擊上方「＋ 新增回覆規則」開始建立！</div>';
      return;
    }

    autoReplyListContainer.innerHTML = '';
    rules.forEach((r) => {
      const card = document.createElement('div');
      card.className = `rule-card ${r.is_paused ? 'paused' : ''}`;

      const keywordsHtml = (r.keywords || [])
        .map((k) => `<span class="keyword-tag">${escapeHtml(k)}</span>`)
        .join('');

      const repliesList = r.replies || [];
      const repliesHtml = repliesList
        .map((rep, idx) => `
          <div class="rule-reply-item">
            ${repliesList.length > 1 ? `<span class="rule-reply-idx">#${idx + 1}</span>` : ''}
            <div class="rule-reply-text">${escapeHtml(rep)}</div>
          </div>
        `)
        .join('');

      let channelName = '全伺服器生效';
      if (r.channel_id) {
        const matched = currentChannels.find((c) => String(c.id) === String(r.channel_id));
        channelName = matched ? `# ${matched.name}` : `頻道 ID: ${r.channel_id}`;
      }

      const statusBadge = r.is_paused
        ? '<span class="rule-status-badge paused">⏸️ 已暫停</span>'
        : '<span class="rule-status-badge active">● 啟用中</span>';

      card.innerHTML = `
        <div class="rule-card-header">
          <div class="rule-card-title-group">
            <span class="rule-title">${escapeHtml(r.name || '未命名規則')}</span>
            ${statusBadge}
            <span class="rule-scope-badge">📍 ${escapeHtml(channelName)}</span>
          </div>
          <div class="rule-actions-row">
            <button class="btn-icon-action btn-edit-rule" data-id="${r.id}" type="button">✏️ 編輯</button>
            <button class="btn-icon-action btn-toggle-rule" data-id="${r.id}" type="button">${r.is_paused ? '▶️ 啟用' : '⏸️ 暫停'}</button>
            <button class="btn-icon-action delete btn-del-rule" data-id="${r.id}" type="button">🗑️ 刪除</button>
          </div>
        </div>
        <div class="rule-card-body">
          <div class="rule-section-block">
            <span class="rule-section-label">🔑 觸發關鍵字（符合任一即觸發）</span>
            <div class="rule-keywords-row">
              ${keywordsHtml}
            </div>
          </div>
          <div class="rule-section-block">
            <span class="rule-section-label">💬 自動回覆內容${repliesList.length > 1 ? `（共 ${repliesList.length} 則隨機回覆）` : ''}</span>
            <div class="rule-replies-list">${repliesHtml}</div>
          </div>
        </div>
      `;
      autoReplyListContainer.appendChild(card);
    });

    // 綁定按鈕監聽
    autoReplyListContainer.querySelectorAll('.btn-edit-rule').forEach((b) => {
      b.addEventListener('click', () => openEditRuleModal(b.getAttribute('data-id')));
    });
    autoReplyListContainer.querySelectorAll('.btn-toggle-rule').forEach((b) => {
      b.addEventListener('click', () => toggleRule(b.getAttribute('data-id')));
    });
    autoReplyListContainer.querySelectorAll('.btn-del-rule').forEach((b) => {
      b.addEventListener('click', () => deleteRule(b.getAttribute('data-id')));
    });
  }

  function openEditRuleModal(ruleId = null) {
    if (!modalAutoReply) return;
    const titleEl = document.getElementById('modal-auto-reply-title');
    const idEl = document.getElementById('modal-rule-id');
    const nameEl = document.getElementById('modal-rule-name');
    const kwEl = document.getElementById('modal-rule-keywords');
    const chanEl = document.getElementById('modal-rule-channel');
    const pausedEl = document.getElementById('modal-rule-paused');

    if (ruleId) {
      const rule = currentRulesList.find((r) => String(r.id) === String(ruleId));
      if (!rule) return;
      titleEl.textContent = '編輯自動回覆規則';
      idEl.value = rule.id;
      nameEl.value = rule.name || '';
      kwEl.value = (rule.keywords || []).join(', ');
      ruleDraftReplies = (rule.replies && rule.replies.length > 0) ? [...rule.replies] : [''];
      chanEl.value = rule.channel_id ? String(rule.channel_id) : '';
      pausedEl.checked = Boolean(rule.is_paused);
    } else {
      titleEl.textContent = '新增自動回覆規則';
      idEl.value = '';
      nameEl.value = '';
      kwEl.value = '';
      ruleDraftReplies = [''];
      chanEl.value = '';
      pausedEl.checked = false;
    }

    renderRuleReplyBlocks();
    refreshAllSearchableSelects();
    modalAutoReply.style.display = 'flex';
    if (formModalAutoReply) formModalAutoReply.scrollTop = 0;
    syncModalScrollLock();
  }

  function closeModal() {
    if (modalAutoReply) modalAutoReply.style.display = 'none';
    syncModalScrollLock();
  }

  if (btnAddAutoReply) btnAddAutoReply.addEventListener('click', () => openEditRuleModal(null));
  if (modalCloseBtn) modalCloseBtn.addEventListener('click', closeModal);
  if (modalCancelBtn) modalCancelBtn.addEventListener('click', closeModal);
  if (modalAutoReply) {
    modalAutoReply.addEventListener('click', (e) => {
      if (e.target === modalAutoReply) closeModal();
    });
  }

  if (formModalAutoReply) {
    formModalAutoReply.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;

      const cleanReplies = ruleDraftReplies
        .map((r) => String(r || '').trim())
        .filter(Boolean);

      if (cleanReplies.length === 0) {
        showToast('請至少填寫一則自動回覆內容', 'error');
        return;
      }

      const ruleId = document.getElementById('modal-rule-id').value;
      const payload = {
        id: ruleId ? parseInt(ruleId) : null,
        name: document.getElementById('modal-rule-name').value.trim(),
        keywords: document.getElementById('modal-rule-keywords').value.trim(),
        replies: cleanReplies,
        channel_id: document.getElementById('modal-rule-channel').value || null,
        is_paused: document.getElementById('modal-rule-paused').checked,
      };

      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/auto-reply/save`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
          showToast(data.message || '規則已成功儲存！');
          closeModal();
          loadGuildData(currentGuildId);
        } else {
          showToast(data.message || '儲存失敗', 'error');
        }
      } catch (err) {
        showToast('網路請求失敗', 'error');
      }
    });
  }

  async function toggleRule(ruleId) {
    if (!currentGuildId || !ruleId) return;
    try {
      const res = await fetch(`/api/panel/guild/${currentGuildId}/auto-reply/toggle`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: parseInt(ruleId) }),
      });
      const data = await res.json();
      if (res.ok) {
        showToast(data.message);
        loadGuildData(currentGuildId);
      } else {
        showToast(data.message || '切換失敗', 'error');
      }
    } catch (err) {
      showToast('請求網路錯誤', 'error');
    }
  }

  function deleteRule(ruleId) {
    if (!currentGuildId || !ruleId) return;
    const rule = currentRulesList.find((r) => String(r.id) === String(ruleId));
    const ruleTitle = rule && rule.name ? `「${rule.name}」` : '這條';

    showConfirmModal({
      title: '⚠️ 確認刪除自動回覆規則',
      message: `確定要刪除${ruleTitle}自動回覆規則嗎？刪除後將無法復原。`,
      confirmText: '確認刪除',
      cancelText: '取消',
      onConfirm: async () => {
        try {
          const res = await fetch(`/api/panel/guild/${currentGuildId}/auto-reply/delete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: parseInt(ruleId) }),
          });
          const data = await res.json();
          if (res.ok) {
            showToast(data.message || '規則已刪除');
            loadGuildData(currentGuildId);
          } else {
            showToast(data.message || '刪除失敗', 'error');
          }
        } catch (err) {
          showToast('請求網路錯誤', 'error');
        }
      },
    });
  }

  // ---------- 表符解析與表符身分組配置 (Reaction Roles) ----------
  function renderEmojiHtml(emojiStr) {
    const raw = String(emojiStr || '').trim();
    const match = raw.match(/^<(a?):([^:>]+):(\d+)>$/);
    if (match) {
      const isAnimated = match[1] === 'a';
      const id = match[3];
      const ext = isAnimated ? 'gif' : 'png';
      const url = `https://cdn.discordapp.com/emojis/${id}.${ext}?size=48&quality=lossless`;
      return `
        <span class="rr-emoji-wrap">
          <img class="rr-custom-emoji" src="${url}" alt="emoji" loading="lazy" />
        </span>
      `;
    }
    return `
      <span class="rr-emoji-wrap">
        <span class="rr-unicode-emoji">${escapeHtml(raw)}</span>
      </span>
    `;
  }

  function renderReactionRoles(messages) {
    const container = document.getElementById('reaction-roles-list-container');
    if (!container) return;

    if (!messages || messages.length === 0) {
      container.innerHTML = '<div class="empty-rules-hint">此伺服器目前尚未設定任何表符身分組。點擊上方「＋ 新增身分組訊息」即可直接建立並發送至 Discord 頻道！</div>';
      return;
    }

    container.innerHTML = '';
    messages.forEach((msg) => {
      const card = document.createElement('div');
      card.className = 'rr-card';

      const msgId = String(msg.message_id);
      const chanId = msg.channel_id ? String(msg.channel_id) : '';
      const channelObj = currentChannels.find((c) => String(c.id) === chanId);
      const channelLabel = channelObj ? `# ${channelObj.name}` : (chanId ? `頻道 ID: ${chanId}` : '未知頻道');
      const jumpUrl = currentGuildId && chanId && msgId
        ? `https://discord.com/channels/${currentGuildId}/${chanId}/${msgId}`
        : null;

      const pairsHtml = (msg.pairs || [])
        .map((p) => {
          const roleId = String(p.role_id);
          const roleObj = currentRoles.find((r) => String(r.id) === roleId);
          const roleName = roleObj ? roleObj.name : `身分組 ID: ${roleId}`;
          const roleColor = roleObj && roleObj.color ? roleObj.color : '#94a3b8';
          return `
            <div class="rr-pair-item">
              ${renderEmojiHtml(p.emoji)}
              <span class="rr-pair-arrow">→</span>
              <span class="rr-role-badge" style="color: ${roleColor};">
                <span class="rr-role-dot" style="background: ${roleColor};"></span>
                <span class="rr-role-text">@ ${escapeHtml(roleName)}</span>
              </span>
            </div>
          `;
        })
        .join('');

      const strictBadge = msg.strict
        ? '<span class="rr-meta-pill strict-on">🛡️ 僅限有效表符：開啟</span>'
        : '<span class="rr-meta-pill strict-off">🔓 僅限有效表符：關閉</span>';

      const jumpLinkHtml = jumpUrl
        ? `<a href="${jumpUrl}" target="_blank" rel="noopener noreferrer" class="rr-meta-pill" style="text-decoration: none; color: #93c5fd;">🔗 前往訊息</a>`
        : '';

      card.innerHTML = `
        <div class="rr-card-header">
          <div class="rr-meta-group">
            <span class="rr-meta-pill">📢 <strong>${escapeHtml(channelLabel)}</strong></span>
            <span class="rr-meta-pill">📨 訊息 ID：<code>${escapeHtml(msgId)}</code></span>
            ${strictBadge}
            ${jumpLinkHtml}
          </div>
          <div class="rr-actions-row">
            <button class="btn-icon-action btn-edit-rr" data-msg-id="${escapeHtml(msgId)}" type="button">✏️ 編輯配置</button>
            <button class="btn-icon-action btn-toggle-rr-strict" data-msg-id="${escapeHtml(msgId)}" type="button">${msg.strict ? '🔓 關閉限制' : '🛡️ 開啟限制'}</button>
            <button class="btn-icon-action delete btn-del-rr" data-msg-id="${escapeHtml(msgId)}" type="button">🗑️ 刪除訊息</button>
          </div>
        </div>
        <div class="rr-pairs-grid">
          ${pairsHtml || '<div class="empty-rules-hint">尚未設定任何表符與身分組配對</div>'}
        </div>
      `;
      container.appendChild(card);
    });

    container.querySelectorAll('.btn-edit-rr').forEach((btn) => {
      btn.addEventListener('click', () => openEditReactionRoleModal(btn.getAttribute('data-msg-id')));
    });
    container.querySelectorAll('.btn-toggle-rr-strict').forEach((btn) => {
      btn.addEventListener('click', () => toggleReactionRoleStrict(btn.getAttribute('data-msg-id')));
    });
    container.querySelectorAll('.btn-del-rr').forEach((btn) => {
      btn.addEventListener('click', () => deleteReactionRoleMessage(btn.getAttribute('data-msg-id')));
    });
  }

  // ---------- 表符身分組 新增 / 編輯 / 刪除 Modal 邏輯 ----------
  const btnAddReactionRole = document.getElementById('btn-add-reaction-role');
  const modalReactionRole = document.getElementById('modal-reaction-role');
  const modalRrTitle = document.getElementById('modal-rr-title');
  const modalRrClose = document.getElementById('modal-rr-close');
  const modalRrCancel = document.getElementById('modal-rr-cancel');
  const formModalRr = document.getElementById('form-modal-reaction-role');
  const modalRrMessageId = document.getElementById('modal-rr-message-id');
  const modalRrMetaInfo = document.getElementById('modal-rr-meta-info');
  const modalRrChannelGroup = document.getElementById('modal-rr-channel-group');
  const modalRrChannel = document.getElementById('modal-rr-channel');
  const modalRrStrict = document.getElementById('modal-rr-strict');
  const modalRrPairsList = document.getElementById('modal-rr-pairs-list');
  const modalRrNewEmoji = document.getElementById('modal-rr-new-emoji');
  const modalRrNewRole = document.getElementById('modal-rr-new-role');
  const btnRrAddPair = document.getElementById('btn-rr-add-pair');
  const modalRrEmojiPickerWrap = document.getElementById('modal-rr-emoji-picker-wrap');
  const modalRrEmojiPicker = document.getElementById('modal-rr-emoji-picker');
  const modalRrContent = document.getElementById('modal-rr-content');
  const modalRrAutoSyncText = document.getElementById('modal-rr-auto-sync-text');
  const btnModalRrSubmit = document.getElementById('btn-modal-rr-submit');

  let rrDraftPairs = [];

  function closeRrModal() {
    if (modalReactionRole) modalReactionRole.style.display = 'none';
    rrDraftPairs = [];
    syncModalScrollLock();
  }

  if (modalRrClose) modalRrClose.addEventListener('click', closeRrModal);
  if (modalRrCancel) modalRrCancel.addEventListener('click', closeRrModal);
  if (modalReactionRole) {
    modalReactionRole.addEventListener('click', (e) => {
      if (e.target === modalReactionRole) closeRrModal();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (document.querySelector('.searchable-select-wrap.is-open')) return;
    if (modalConfirm && modalConfirm.style.display === 'flex') {
      closeConfirmModal();
    } else if (modalReactionRole && modalReactionRole.style.display === 'flex') {
      closeRrModal();
    } else if (modalManageWarn && modalManageWarn.style.display === 'flex') {
      closeManageWarnModal();
    } else if (modalAutoReply && modalAutoReply.style.display === 'flex') {
      closeModal();
    }
  });

  function renderRrDraftPairs() {
    if (!modalRrPairsList) return;
    if (!rrDraftPairs || rrDraftPairs.length === 0) {
      modalRrPairsList.innerHTML = '<div class="empty-rules-hint" style="padding: 16px;">目前沒有任何配對，請在下方新增至少一組表符與身分組！</div>';
      return;
    }

    modalRrPairsList.innerHTML = '';
    rrDraftPairs.forEach((pair, idx) => {
      const row = document.createElement('div');
      row.className = 'rr-editor-pair-row';

      const roleOptionsHtml = currentRoles
        .map((r) => {
          const selected = String(r.id) === String(pair.role_id) ? 'selected' : '';
          return `<option value="${escapeHtml(String(r.id))}" ${selected}>@ ${escapeHtml(r.name)}</option>`;
        })
        .join('');

      // 若原角色不在清單中，保留該 ID 選項
      const hasRoleInList = currentRoles.some((r) => String(r.id) === String(pair.role_id));
      const fallbackOption = !hasRoleInList && pair.role_id
        ? `<option value="${escapeHtml(String(pair.role_id))}" selected>身分組 ID: ${escapeHtml(String(pair.role_id))}</option>`
        : '';

      row.innerHTML = `
        <div class="rr-editor-emoji-cell">
          ${renderEmojiHtml(pair.emoji)}
        </div>
        <span class="rr-pair-arrow">→</span>
        <div class="rr-editor-role-select">
          <select class="form-control rr-draft-role-select" data-idx="${idx}">
            ${fallbackOption}
            ${roleOptionsHtml}
          </select>
        </div>
        <button type="button" class="btn-icon-action danger delete btn-rr-remove-pair" data-idx="${idx}">✕ 移除</button>
      `;
      modalRrPairsList.appendChild(row);
    });

    modalRrPairsList.querySelectorAll('.rr-draft-role-select').forEach((sel) => {
      sel.addEventListener('change', (e) => {
        const idx = parseInt(sel.getAttribute('data-idx'), 10);
        if (rrDraftPairs[idx]) {
          rrDraftPairs[idx].role_id = e.target.value;
        }
      });
    });

    modalRrPairsList.querySelectorAll('.btn-rr-remove-pair').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = parseInt(btn.getAttribute('data-idx'), 10);
        if (Number.isNaN(idx) || idx < 0 || idx >= rrDraftPairs.length) return;
        const pair = rrDraftPairs[idx] || {};
        const roleObj = currentRoles.find((r) => String(r.id) === String(pair.role_id));
        const roleLabel = roleObj ? `@${roleObj.name}` : `身分組 ID: ${pair.role_id || '未知'}`;
        showConfirmModal({
          title: '🗑️ 確認移除表符身分組配對',
          message: `確定要移除此組配對（${roleLabel}）嗎？移除後點擊儲存即會套用變更。`,
          confirmText: '確認移除',
          cancelText: '取消',
          onConfirm: () => {
            if (idx < 0 || idx >= rrDraftPairs.length) return;
            rrDraftPairs.splice(idx, 1);
            renderRrDraftPairs();
          },
        });
      });
    });

    refreshAllSearchableSelects();
  }

  function populateRrModalRoleAndEmojis() {
    if (modalRrNewRole) {
      modalRrNewRole.innerHTML = '<option value="">-- 選擇對應身分組 --</option>';
      currentRoles.forEach((r) => {
        const opt = document.createElement('option');
        opt.value = String(r.id);
        opt.textContent = `@ ${r.name}`;
        modalRrNewRole.appendChild(opt);
      });
    }
    refreshAllSearchableSelects();

    if (modalRrEmojiPicker && modalRrEmojiPickerWrap) {
      // 收集伺服器自訂表符以及現有設定中的自訂表符
      const emojiMap = new Map();
      currentEmojis.forEach((em) => {
        emojiMap.set(em.raw, em);
      });
      currentReactionRoles.forEach((msg) => {
        (msg.pairs || []).forEach((p) => {
          const m = String(p.emoji || '').match(/^<(a?):([^:>]+):(\d+)>$/);
          if (m && !emojiMap.has(p.emoji)) {
            const isAnim = m[1] === 'a';
            const name = m[2];
            const id = m[3];
            emojiMap.set(p.emoji, {
              id,
              name,
              raw: p.emoji,
              url: `https://cdn.discordapp.com/emojis/${id}.${isAnim ? 'gif' : 'png'}?size=48&quality=lossless`,
            });
          }
        });
      });

      const emojiList = Array.from(emojiMap.values());
      if (emojiList.length > 0) {
        modalRrEmojiPickerWrap.style.display = 'block';
        modalRrEmojiPicker.innerHTML = '';
        emojiList.forEach((em) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'rr-picker-emoji-btn rr-emoji-chip-btn';
          btn.innerHTML = `<img src="${em.url}" alt="emoji" loading="lazy" />`;
          btn.addEventListener('click', () => {
            if (modalRrNewEmoji) {
              modalRrNewEmoji.value = em.raw;
              modalRrNewEmoji.focus();
            }
          });
          modalRrEmojiPicker.appendChild(btn);
        });
      } else {
        modalRrEmojiPickerWrap.style.display = 'none';
      }
    }
  }

  if (btnRrAddPair) {
    btnRrAddPair.addEventListener('click', () => {
      const emojiVal = modalRrNewEmoji ? modalRrNewEmoji.value.trim() : '';
      const roleVal = modalRrNewRole ? modalRrNewRole.value.trim() : '';

      if (!emojiVal) {
        showToast('請輸入或選擇一個表符', 'error');
        return;
      }
      if (!roleVal) {
        showToast('請選擇要綁定的身分組', 'error');
        return;
      }
      if (rrDraftPairs.length >= 20) {
        showToast('單一訊息最多只能設定 20 個表符配對', 'error');
        return;
      }
      if (rrDraftPairs.some((p) => p.emoji === emojiVal)) {
        showToast('此表符已經在配對清單中，請直接修改該列的身分組', 'error');
        return;
      }

      rrDraftPairs.push({ emoji: emojiVal, role_id: roleVal });
      if (modalRrNewEmoji) modalRrNewEmoji.value = '';
      if (modalRrNewRole) modalRrNewRole.value = '';
      renderRrDraftPairs();
      refreshAllSearchableSelects();
    });
  }

  function openCreateReactionRoleModal() {
    if (!modalReactionRole || !currentGuildId) return;

    if (modalRrTitle) modalRrTitle.textContent = '➕ 新增表符身分組訊息';
    if (modalRrMessageId) modalRrMessageId.value = '';
    if (modalRrMetaInfo) {
      modalRrMetaInfo.style.display = 'none';
      modalRrMetaInfo.innerHTML = '';
    }
    if (modalRrChannelGroup) modalRrChannelGroup.style.display = 'flex';
    if (modalRrStrict) modalRrStrict.checked = true;
    if (modalRrAutoSyncText) modalRrAutoSyncText.checked = true;
    if (modalRrContent) {
      modalRrContent.value = '';
      modalRrContent.placeholder = '可選填訊息開頭文字（預設為「點擊表符領取身分組！」），下方將自動依配對列出表符與身分組';
    }
    if (btnModalRrSubmit) {
      const span = btnModalRrSubmit.querySelector('span');
      if (span) span.textContent = '儲存設定';
    }

    rrDraftPairs = [];
    populateRrModalRoleAndEmojis();
    renderRrDraftPairs();
    modalReactionRole.style.display = 'flex';
    if (formModalRr) formModalRr.scrollTop = 0;
    syncModalScrollLock();
  }

  if (btnAddReactionRole) {
    btnAddReactionRole.addEventListener('click', openCreateReactionRoleModal);
  }

  async function openEditReactionRoleModal(messageId) {
    if (!modalReactionRole || !currentGuildId || !messageId) return;
    const msg = currentReactionRoles.find((m) => String(m.message_id) === String(messageId));
    if (!msg) return;

    const chanId = msg.channel_id ? String(msg.channel_id) : '';
    const channelObj = currentChannels.find((c) => String(c.id) === chanId);
    const channelLabel = channelObj ? `# ${channelObj.name}` : (chanId ? `頻道 ID: ${chanId}` : '未知頻道');

    if (modalRrTitle) modalRrTitle.textContent = '✏️ 編輯表符身分組配置';
    if (modalRrMessageId) modalRrMessageId.value = String(msg.message_id);
    if (modalRrChannelGroup) modalRrChannelGroup.style.display = 'none';
    if (modalRrStrict) modalRrStrict.checked = Boolean(msg.strict);
    if (modalRrAutoSyncText) modalRrAutoSyncText.checked = true;
    if (modalRrContent) {
      modalRrContent.value = '';
      modalRrContent.placeholder = '正在從 Discord 讀取現有訊息內文...';
    }
    if (modalRrMetaInfo) {
      modalRrMetaInfo.style.display = 'flex';
      modalRrMetaInfo.innerHTML = `
        <span class="rr-meta-pill">📢 頻道：<strong>${escapeHtml(channelLabel)}</strong></span>
        <span class="rr-meta-pill">📨 訊息 ID：<code>${escapeHtml(String(msg.message_id))}</code></span>
      `;
    }
    if (btnModalRrSubmit) {
      const span = btnModalRrSubmit.querySelector('span');
      if (span) span.textContent = '儲存設定';
    }

    rrDraftPairs = (msg.pairs || []).map((p) => ({
      emoji: String(p.emoji),
      role_id: String(p.role_id),
    }));

    populateRrModalRoleAndEmojis();
    renderRrDraftPairs();
    modalReactionRole.style.display = 'flex';
    if (formModalRr) formModalRr.scrollTop = 0;
    syncModalScrollLock();

    // 非同步向後端拉取現有 Discord 訊息內文
    try {
      const res = await fetch(`/api/panel/guild/${currentGuildId}/reaction-roles/message/${encodeURIComponent(String(messageId))}`);
      if (res.ok) {
        const data = await res.json();
        if (modalRrContent) {
          modalRrContent.value = data.content || '';
          modalRrContent.placeholder = '可在此編輯 Discord 訊息文字內容（留空則維持原訊息文字不變）';
        }
      } else if (modalRrContent) {
        modalRrContent.placeholder = '可在此輸入新的 Discord 訊息文字內容（留空則維持原訊息文字不變）';
      }
    } catch (err) {
      if (modalRrContent) {
        modalRrContent.placeholder = '可在此輸入新的 Discord 訊息文字內容（留空則維持原訊息文字不變）';
      }
    }
  }

  if (formModalRr) {
    formModalRr.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId) return;

      const messageId = modalRrMessageId ? modalRrMessageId.value.trim() : '';
      const isCreateMode = !messageId;

      if (rrDraftPairs.length === 0) {
        showToast('請至少新增一組表符與身分組配對！', 'error');
        return;
      }

      if (isCreateMode) {
        const channelId = modalRrChannel ? modalRrChannel.value.trim() : '';
        if (!channelId) {
          showToast('請選擇要發送領取訊息的文字頻道', 'error');
          return;
        }

        const createPayload = {
          channel_id: channelId,
          strict: modalRrStrict ? modalRrStrict.checked : true,
          pairs: rrDraftPairs,
          message_content: modalRrContent && modalRrContent.value.trim() ? modalRrContent.value : null,
          auto_sync_text: modalRrAutoSyncText ? modalRrAutoSyncText.checked : true,
        };

        try {
          const res = await fetch(`/api/panel/guild/${currentGuildId}/reaction-roles/create`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(createPayload),
          });
          const data = await res.json();
          if (res.ok) {
            showToast(data.message || '已成功建立表符身分組訊息！');
            closeRrModal();
            loadGuildData(currentGuildId);
          } else {
            showToast(data.message || '建立失敗', 'error');
          }
        } catch (err) {
          showToast('網路請求失敗', 'error');
        }
        return;
      }

      const payload = {
        message_id: messageId,
        strict: modalRrStrict ? modalRrStrict.checked : false,
        pairs: rrDraftPairs,
        message_content: modalRrContent && modalRrContent.value.trim() ? modalRrContent.value : null,
        auto_sync_text: modalRrAutoSyncText ? modalRrAutoSyncText.checked : false,
      };

      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/reaction-roles/update`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
          showToast(data.message || '表符身分組設定已儲存！');
          closeRrModal();
          loadGuildData(currentGuildId);
        } else {
          showToast(data.message || '更新失敗', 'error');
        }
      } catch (err) {
        showToast('網路請求失敗', 'error');
      }
    });
  }

  async function toggleReactionRoleStrict(messageId) {
    if (!currentGuildId || !messageId) return;
    const msg = currentReactionRoles.find((m) => String(m.message_id) === String(messageId));
    if (!msg) return;

    try {
      const res = await fetch(`/api/panel/guild/${currentGuildId}/reaction-roles/update`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message_id: String(messageId),
          strict: !msg.strict,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        showToast(data.message || '已切換表符限制模式');
        loadGuildData(currentGuildId);
      } else {
        showToast(data.message || '切換失敗', 'error');
      }
    } catch (err) {
      showToast('網路請求錯誤', 'error');
    }
  }

  function deleteReactionRoleMessage(messageId) {
    if (!currentGuildId || !messageId) return;
    showConfirmModal({
      title: '⚠️ 確認刪除表符身分組訊息',
      message: `確定要刪除訊息 ID (${messageId}) 的表符身分組設定嗎？此操作將清除資料庫綁定並一併刪除 Discord 頻道中的該則領取訊息，無法復原。`,
      confirmText: '確認刪除',
      cancelText: '取消',
      onConfirm: async () => {
        try {
          const res = await fetch(`/api/panel/guild/${currentGuildId}/reaction-roles/delete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message_id: String(messageId), delete_discord_message: true }),
          });
          const data = await res.json();
          if (res.ok) {
            showToast(data.message || '已刪除表符身分組訊息');
            loadGuildData(currentGuildId);
          } else {
            showToast(data.message || '刪除失敗', 'error');
          }
        } catch (err) {
          showToast('網路請求錯誤', 'error');
        }
      },
    });
  }

  // ---------- 指令清單表格渲染與即時搜尋 ----------
  function renderCommandsTable(commands) {
    const container = document.getElementById('commands-table-container');
    if (!container) return;

    // 過濾掉系統管理員專用指令 (owner_guild_only)，一般伺服器指令清單僅顯示「所有成員」與「管理員」指令
    const visibleCommands = (commands || []).filter((c) => !c.owner_guild_only);

    if (visibleCommands.length === 0) {
      container.innerHTML = '<div class="empty-rules-hint">沒有符合條件的可用指令。</div>';
      return;
    }

    let html = `
      <table class="commands-table">
        <thead>
          <tr>
            <th>指令名稱</th>
            <th>功能說明</th>
            <th>權限限制</th>
          </tr>
        </thead>
        <tbody>
    `;

    visibleCommands.forEach((c) => {
      const isAdminPerm = c.permission === '管理員';
      const permBadge = isAdminPerm
        ? '<span class="perm-badge admin">管理員</span>'
        : '<span class="perm-badge member">所有成員</span>';

      html += `
        <tr>
          <td><span class="cmd-badge">${escapeHtml(c.name)}</span></td>
          <td>${escapeHtml(c.description)}</td>
          <td>${permBadge}</td>
        </tr>
      `;
    });

    html += '</tbody></table>';
    container.innerHTML = html;
  }

  const cmdSearchInput = document.getElementById('command-search-input');
  if (cmdSearchInput) {
    cmdSearchInput.addEventListener('input', (e) => {
      const query = e.target.value.toLowerCase().trim();
      if (!query) {
        renderCommandsTable(currentCommands);
        return;
      }
      const filtered = currentCommands.filter(
        (c) =>
          !c.owner_guild_only &&
          (c.name.toLowerCase().includes(query) ||
            c.description.toLowerCase().includes(query) ||
            (c.permission && c.permission.toLowerCase().includes(query)))
      );
      renderCommandsTable(filtered);
    });
  }

  // ============================================================================
  // 👑 擁有者專區邏輯 (嚴格後台保護，只有 is_owner 為 True 時運作)
  // ============================================================================

  // 擁有者子分頁切換
  const ownerSubtabBtns = document.querySelectorAll('.owner-subtab-btn');
  const ownerSubpanes = document.querySelectorAll('.owner-subpane');

  ownerSubtabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      ownerSubtabBtns.forEach((b) => b.classList.remove('active'));
      ownerSubpanes.forEach((p) => p.classList.remove('active'));

      btn.classList.add('active');
      const targetSub = btn.getAttribute('data-subtab');
      const targetPane = document.getElementById(targetSub);
      if (targetPane) targetPane.classList.add('active');
      if (targetSub === 'owner-sub-ai-guilds') {
        loadOwnerAiGuilds();
      }
      if (targetSub === 'owner-sub-bot-defaults') {
        loadOwnerBotDefaults();
      }
      if (targetSub === 'owner-sub-status-rotation') {
        loadOwnerStatusRotation();
      }
      if (targetSub === 'owner-sub-profile-auth') {
        loadOwnerProfileAuthData();
      }
      if (targetSub === 'owner-sub-blocked-users') {
        loadOwnerBlockedUsers();
      }
      checkUnsavedChanges();
    });
  });

  // 1. 經濟系統設定 (讀取 & 儲存)
  async function loadOwnerEconomyConfig() {
    const form = document.getElementById('form-owner-economy');
    if (!form) return;

    try {
      const res = await fetch('/api/panel/owner/economy-config');
      if (res.status === 403) return; // 非擁有者，後端直接拒絕
      const data = await res.json();
      if (!res.ok || !data.config) return;

      const cfg = data.config;
      for (const [key, val] of Object.entries(cfg)) {
        const input = document.getElementById(`econ-${key}`);
        if (!input) continue;
        if (input.type === 'checkbox') {
          input.checked = Boolean(val);
        } else {
          input.value = val;
        }
      }
      savedFormState.ownerEconomy = getFormState(form);
      checkUnsavedChanges();
    } catch (err) {
      console.error('無法讀取經濟後台設定:', err);
    }
  }

  const formOwnerEconomy = document.getElementById('form-owner-economy');
  if (formOwnerEconomy) {
    formOwnerEconomy.addEventListener('change', checkUnsavedChanges);
    formOwnerEconomy.addEventListener('input', checkUnsavedChanges);
    formOwnerEconomy.addEventListener('submit', async (e) => {
      e.preventDefault();
      const payload = {};
      const inputs = formOwnerEconomy.querySelectorAll('input');
      inputs.forEach((inp) => {
        const key = inp.id.replace('econ-', '');
        if (inp.type === 'checkbox') {
          payload[key] = inp.checked;
        } else if (inp.type === 'number') {
          payload[key] = parseFloat(inp.value);
        } else {
          payload[key] = inp.value;
        }
      });

      try {
        const res = await fetch('/api/panel/owner/economy-config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (res.ok) {
          savedFormState.ownerEconomy = getFormState(formOwnerEconomy);
          checkUnsavedChanges();
          showToast(data.message || '經濟系統後台參數已成功套用！');
        } else {
          showToast(data.message || '更新失敗', 'error');
        }
      } catch (err) {
        showToast('網路請求發生錯誤', 'error');
      }
    });
  }

  if (btnUnsavedSave) {
    btnUnsavedSave.addEventListener('click', () => {
      const isPersonalMode = viewServerSettings && viewServerSettings.classList.contains('personal-mode');
      if (isPersonalMode) {
        const fPersonalPlaylist = document.getElementById('form-update-personal-playlist');
        if (fPersonalPlaylist && personalPlaylistData && isFormDirty(fPersonalPlaylist, savedFormState.personalPlaylist)) {
          submitFormSafely(fPersonalPlaylist);
        }
        return;
      }

      const isOwnerMode = viewServerSettings && viewServerSettings.classList.contains('owner-mode');
      if (isOwnerMode) {
        if (formOwnerEconomy && isFormDirty(formOwnerEconomy, savedFormState.ownerEconomy)) {
          submitFormSafely(formOwnerEconomy);
        }
        const fBotDef = document.getElementById('form-owner-bot-defaults');
        if (fBotDef && isFormDirty(fBotDef, savedFormState.ownerBotDefaults)) {
          submitFormSafely(fBotDef);
        }
        const fStatusRot = document.getElementById('form-owner-status-rotation');
        if (fStatusRot && isStatusRotationDirty()) {
          submitFormSafely(fStatusRot);
        }
        return;
      }

      if (formWelcome && isFormDirty(formWelcome, savedFormState.welcome)) {
        submitFormSafely(formWelcome);
      }
      if (formMusic && isFormDirty(formMusic, savedFormState.music)) {
        submitFormSafely(formMusic);
      }
      if (formAi && isFormDirty(formAi, savedFormState.ai)) {
        submitFormSafely(formAi);
      }
      if (formManageMsg && isFormDirty(formManageMsg, savedFormState.manage)) {
        submitFormSafely(formManageMsg);
      }
    });
  }

  if (btnUnsavedReset) {
    btnUnsavedReset.addEventListener('click', () => {
      const isPersonalMode = viewServerSettings && viewServerSettings.classList.contains('personal-mode');
      const isOwnerMode = viewServerSettings && viewServerSettings.classList.contains('owner-mode');
      if (isPersonalMode) {
        const fPersonalPlaylist = document.getElementById('form-update-personal-playlist');
        if (fPersonalPlaylist && savedFormState.personalPlaylist) {
          applyFormState(fPersonalPlaylist, savedFormState.personalPlaylist);
        }
      } else if (isOwnerMode) {
        if (formOwnerEconomy && savedFormState.ownerEconomy) {
          applyFormState(formOwnerEconomy, savedFormState.ownerEconomy);
        }
        const fBotDef = document.getElementById('form-owner-bot-defaults');
        if (fBotDef && savedFormState.ownerBotDefaults) {
          applyFormState(fBotDef, savedFormState.ownerBotDefaults);
        }
        if (savedFormState.ownerStatusRotation) {
          applyStatusRotationSnapshot(savedFormState.ownerStatusRotation);
        }
      } else {
        if (formWelcome && savedFormState.welcome) {
          applyFormState(formWelcome, savedFormState.welcome);
        }
        if (formMusic && savedFormState.music) {
          applyFormState(formMusic, savedFormState.music);
        }
        if (formAi && savedFormState.ai) {
          applyFormState(formAi, savedFormState.ai);
          const sel = document.getElementById('select-ai-model');
          const wrap = document.getElementById('ai-custom-model-wrap');
          if (sel && wrap) {
            wrap.style.display = sel.value === 'custom' ? 'block' : 'none';
          }
        }
        if (formManageMsg && savedFormState.manage) {
          applyFormState(formManageMsg, savedFormState.manage);
        }
        refreshAllSearchableSelects();
      }
      checkUnsavedChanges();
      showToast('已重設尚未儲存的變更');
    });
  }

  // 2. 玩家金幣帳戶查詢與修改
  const btnFetchUserBalance = document.getElementById('btn-fetch-user-balance');
  const userDetailsCard = document.getElementById('user-details-card');
  let currentInspectedUserId = null;

  async function inspectUserBalance() {
    const idInput = document.getElementById('manage-user-id');
    const uid = idInput ? idInput.value.trim() : '';
    if (!uid) {
      showToast('請輸入 Discord 使用者 ID', 'error');
      return;
    }

    try {
      const res = await fetch(`/api/panel/owner/economy-user?user_id=${encodeURIComponent(uid)}`);
      const data = await res.json();
      if (!res.ok) {
        showToast(data.message || '查詢失敗', 'error');
        return;
      }

      currentInspectedUserId = uid;
      const u = data.user;
      document.getElementById('stat-balance').textContent = u.balance.toLocaleString();
      document.getElementById('stat-streak').textContent = `${u.daily_streak} 天`;
      document.getElementById('stat-earned').textContent = u.total_earned.toLocaleString();
      document.getElementById('stat-wagered').textContent = u.total_wagered.toLocaleString();

      if (userDetailsCard) userDetailsCard.style.display = 'block';
      showToast(`已取得使用者 ${uid} 的帳戶資訊`);
    } catch (err) {
      showToast('查詢網路錯誤', 'error');
    }
  }

  if (btnFetchUserBalance) btnFetchUserBalance.addEventListener('click', inspectUserBalance);

  async function modifyUserBalance(action) {
    if (!currentInspectedUserId) return;
    const amtInput = document.getElementById('modify-amount-input');
    const amountVal = amtInput ? amtInput.value.trim() : '';
    if (!amountVal) {
      showToast('請輸入異動金額', 'error');
      return;
    }

    try {
      const res = await fetch('/api/panel/owner/economy-user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_id: currentInspectedUserId,
          action: action,
          amount: parseInt(amountVal),
        }),
      });
      const data = await res.json();
      if (res.ok) {
        showToast(data.message);
        inspectUserBalance(); // 重新整理顯示
        if (amtInput) amtInput.value = '';
      } else {
        showToast(data.message || '修改失敗', 'error');
      }
    } catch (err) {
      showToast('請求網路錯誤', 'error');
    }
  }

  const btnSetBal = document.getElementById('btn-set-balance');
  const btnAddBal = document.getElementById('btn-add-balance');
  const btnDedBal = document.getElementById('btn-deduct-balance');

  if (btnSetBal) btnSetBal.addEventListener('click', () => modifyUserBalance('set'));
  if (btnAddBal) btnAddBal.addEventListener('click', () => modifyUserBalance('add'));
  if (btnDedBal) {
    btnDedBal.addEventListener('click', () => {
      const amtInput = document.getElementById('modify-amount-input');
      const val = parseInt(amtInput ? amtInput.value : 0);
      if (val > 0) amtInput.value = -val;
      modifyUserBalance('add');
    });
  }

  // 3. Cog 模組線上熱重載
  const cogsGridList = document.getElementById('cogs-grid-list');
  const reloadOutput = document.getElementById('reload-sync-output');
  const btnReloadAllCogs = document.getElementById('btn-reload-all-cogs');
  const btnSyncAllCommands = document.getElementById('btn-sync-all-commands');

  async function loadOwnerCogsList() {
    if (!cogsGridList) return;
    try {
      const res = await fetch('/api/panel/owner/cogs');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || !data.cogs) return;

      cogsGridList.innerHTML = '';
      data.cogs.forEach((cog) => {
        const card = document.createElement('div');
        card.className = 'cog-card';
        card.innerHTML = `
          <div>
            <span class="cog-name">${escapeHtml(cog.name)}</span>
            <div style="font-size: 0.75rem; color: #64748b; font-family: monospace;">${escapeHtml(cog.module)}</div>
          </div>
          <button class="btn secondary btn-reload-single" data-mod="${cog.module}" style="padding: 6px 14px; font-size: 0.82rem;" type="button">
            <span>重載</span>
          </button>
        `;
        cogsGridList.appendChild(card);
      });

      cogsGridList.querySelectorAll('.btn-reload-single').forEach((b) => {
        b.addEventListener('click', () => reloadModule(b.getAttribute('data-mod')));
      });
    } catch (err) {
      console.error(err);
    }
  }

  async function reloadModule(modName) {
    if (reloadOutput) reloadOutput.textContent = `⏳ 正在重載模組 [${modName}] 並同步指令樹...`;
    showToast(`正在重載 ${modName}...`);

    try {
      const res = await fetch('/api/panel/owner/reload-cog', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ module: modName }),
      });
      const data = await res.json();
      if (res.ok) {
        showToast(data.message);
        if (reloadOutput) {
          reloadOutput.textContent = `✅ ${stripStatusEmoji(data.message)}\n指令同步狀態：${data.sync_summary}`;
        }
      } else {
        showToast(data.message || '重載失敗', 'error');
        if (reloadOutput) reloadOutput.textContent = `❌ ${stripStatusEmoji(data.message || '重載失敗')}`;
      }
    } catch (err) {
      showToast('重載模組時發生連線錯誤', 'error');
      if (reloadOutput) reloadOutput.textContent = `❌ 例外錯誤：${err.message}`;
    }
  }

  if (btnReloadAllCogs) btnReloadAllCogs.addEventListener('click', () => reloadModule('all'));

  if (btnSyncAllCommands) {
    btnSyncAllCommands.addEventListener('click', async () => {
      if (reloadOutput) reloadOutput.textContent = '⏳ 正在強制向 Discord 官方重新同步指令樹...';
      try {
        const res = await fetch('/api/panel/owner/sync-commands', { method: 'POST' });
        const data = await res.json();
        if (res.ok) {
          showToast(data.message);
          if (reloadOutput) reloadOutput.textContent = `✅ ${stripStatusEmoji(data.message)}`;
        } else {
          showToast(data.message || '同步失敗', 'error');
          if (reloadOutput) reloadOutput.textContent = `❌ ${stripStatusEmoji(data.message || '同步失敗')}`;
        }
      } catch (err) {
        showToast('指令同步請求失敗', 'error');
      }
    });
  }

  // 4. API 每日配額狀態
  async function loadOwnerApiQuota() {
    try {
      const res = await fetch('/api/panel/owner/api-quota');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || !data.quotas) return;

      const q = data.quotas;
      if (q.weather_cwa) {
        document.getElementById('quota-weather-count').textContent = q.weather_cwa.count;
        document.getElementById('quota-weather-date').textContent = `統計日期: ${q.weather_cwa.date || '今日'}`;
      }
      if (q.bus_tdx) {
        document.getElementById('quota-bus-count').textContent = q.bus_tdx.count;
        document.getElementById('quota-bus-date').textContent = `統計日期: ${q.bus_tdx.date || '今日'}`;
      }
      if (q.shortener_reurl) {
        document.getElementById('quota-reurl-count').textContent = q.shortener_reurl.count;
        document.getElementById('quota-reurl-date').textContent = `統計日期: ${q.shortener_reurl.date || '今日'}`;
      }
    } catch (err) {
      console.error(err);
    }
  }

  // 5. 擁有者後台：AI 伺服器授權管理
  let cachedOwnerAiGuilds = [];
  const ownerAiGuildsList = document.getElementById('owner-ai-guilds-list');
  const aiGuildSearchInput = document.getElementById('ai-guild-search-input');
  const btnRefreshAiGuilds = document.getElementById('btn-refresh-ai-guilds');

  async function loadOwnerAiGuilds() {
    if (!ownerAiGuildsList) return;
    try {
      const res = await fetch('/api/panel/owner/ai-guilds');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || !data.guilds) {
        ownerAiGuildsList.innerHTML = '<div class="empty-rules-hint">載入伺服器授權名單失敗</div>';
        return;
      }
      cachedOwnerAiGuilds = data.guilds;
      renderOwnerAiGuilds(cachedOwnerAiGuilds);
    } catch (err) {
      console.error(err);
      if (ownerAiGuildsList) {
        ownerAiGuildsList.innerHTML = '<div class="empty-rules-hint">載入失敗，網路連線異常</div>';
      }
    }
  }

  function renderOwnerAiGuilds(guilds) {
    if (!ownerAiGuildsList) return;

    if (!guilds || guilds.length === 0) {
      ownerAiGuildsList.innerHTML = '<div class="empty-rules-hint">沒有找到符合條件的伺服器。</div>';
      return;
    }

    ownerAiGuildsList.innerHTML = '';
    guilds.forEach((g) => {
      const card = document.createElement('div');
      card.className = `owner-ai-guild-card ${g.is_owner_guild ? 'is-owner-guild' : (g.is_authorized ? 'is-authorized' : '')}`;

      const iconHtml = g.icon
        ? `<img class="owner-ai-guild-icon" src="${escapeHtml(g.icon)}" alt="${escapeHtml(g.name)}" />`
        : `<div class="owner-ai-guild-placeholder">${escapeHtml(g.name ? g.name.slice(0, 2) : 'SV')}</div>`;

      let badgeHtml = '';
      if (g.is_owner_guild) {
        badgeHtml = '<span class="owner-ai-badge owner">擁有者伺服器 (預設開通)</span>';
      } else if (g.is_authorized) {
        badgeHtml = '<span class="owner-ai-badge authorized">已開通封測授權</span>';
      } else {
        badgeHtml = '<span class="owner-ai-badge unauthorized">未授權</span>';
      }

      let actionHtml = '';
      if (g.is_owner_guild) {
        actionHtml = '<span style="font-size: 0.8rem; color: #94a3b8;">永久開通</span>';
      } else if (g.is_authorized) {
        actionHtml = `
          <button type="button" class="btn-ai-auth btn-revoke" data-gid="${escapeHtml(g.id)}" data-gname="${escapeHtml(g.name)}">
            <span>撤銷授權</span>
          </button>
        `;
      } else {
        actionHtml = `
          <button type="button" class="btn-ai-auth btn-grant" data-gid="${escapeHtml(g.id)}" data-gname="${escapeHtml(g.name)}">
            <span>發放授權</span>
          </button>
        `;
      }

      const memberCountText = g.member_count ? `${g.member_count} 名成員` : '機器人所在伺服器';

      card.innerHTML = `
        <div class="owner-ai-guild-left">
          ${iconHtml}
          <div class="owner-ai-guild-info">
            <div class="owner-ai-guild-title-row">
              <span class="owner-ai-guild-name" title="${escapeHtml(g.name)}">${escapeHtml(g.name)}</span>
              ${badgeHtml}
            </div>
            <div class="owner-ai-guild-meta">
              <span>ID: <code>${escapeHtml(g.id)}</code></span>
              <span>•</span>
              <span>${escapeHtml(memberCountText)}</span>
              ${g.notes ? `<span>•</span><span>備註: ${escapeHtml(g.notes)}</span>` : ''}
            </div>
          </div>
        </div>
        <div class="owner-ai-guild-right">
          ${actionHtml}
        </div>
      `;
      ownerAiGuildsList.appendChild(card);
    });

    // 綁定發放授權按鈕
    ownerAiGuildsList.querySelectorAll('.btn-grant').forEach((btn) => {
      btn.addEventListener('click', () => {
        const gid = btn.getAttribute('data-gid');
        const gname = btn.getAttribute('data-gname');
        showConfirmModal({
          title: '確認發放 AI 封測授權',
          message: `確定要為伺服器「${gname}」(${gid}) 開通 AI 智慧助手封測使用權限嗎？開通後該伺服器成員將可使用 /ai 指令與 @機器人 對話。`,
          confirmText: '確認開通',
          cancelText: '取消',
          onConfirm: () => handleAiGuildAuth(gid, 'authorize'),
        });
      });
    });

    // 綁定撤銷授權按鈕
    ownerAiGuildsList.querySelectorAll('.btn-revoke').forEach((btn) => {
      btn.addEventListener('click', () => {
        const gid = btn.getAttribute('data-gid');
        const gname = btn.getAttribute('data-gname');
        showConfirmModal({
          title: '確認撤銷 AI 封測授權',
          message: `確定要撤銷伺服器「${gname}」(${gid}) 的 AI 封測使用權限嗎？撤銷後該伺服器將無法再使用 AI 相關功能。`,
          confirmText: '確認撤銷',
          cancelText: '取消',
          onConfirm: () => handleAiGuildAuth(gid, 'revoke'),
        });
      });
    });
  }

  async function handleAiGuildAuth(guildId, action) {
    try {
      const res = await fetch('/api/panel/owner/ai-guilds', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          guild_id: guildId,
          action: action,
        }),
      });
      const data = await res.json();
      if (res.ok) {
        showToast(data.message);
        loadOwnerAiGuilds(); // 重新整理清單
      } else {
        showToast(data.message || '操作失敗', 'error');
      }
    } catch (err) {
      showToast('請求網路連線失敗', 'error');
    }
  }

  if (aiGuildSearchInput) {
    aiGuildSearchInput.addEventListener('input', (e) => {
      const q = e.target.value.toLowerCase().trim();
      if (!q) {
        renderOwnerAiGuilds(cachedOwnerAiGuilds);
        return;
      }
      const filtered = (cachedOwnerAiGuilds || []).filter((g) =>
        (g.name && g.name.toLowerCase().includes(q)) ||
        (g.id && String(g.id).includes(q))
      );
      renderOwnerAiGuilds(filtered);
    });
  }

  if (btnRefreshAiGuilds) {
    btnRefreshAiGuilds.addEventListener('click', () => {
      loadOwnerAiGuilds();
      showToast('已重新整理伺服器授權名單');
    });
  }

  // 5. 機器人全域預設設定 (Bot Defaults)
  async function loadOwnerBotDefaults() {
    const form = document.getElementById('form-owner-bot-defaults');
    if (!form) return;

    try {
      const res = await fetch('/api/panel/owner/bot-defaults');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || !data.defaults) return;

      const defs = data.defaults;
      const chkEnabled = document.getElementById('bot-default-ai-enabled');
      const selModel = document.getElementById('bot-default-ai-model');
      const inTemp = document.getElementById('bot-default-ai-temperature');
      const inTokens = document.getElementById('bot-default-ai-max-tokens');
      const txtInst = document.getElementById('bot-default-ai-instruction');

      if (chkEnabled) chkEnabled.checked = Boolean(defs.ai_is_enabled);
      if (selModel && defs.ai_model) {
        const hasOption = Array.from(selModel.options).some((opt) => opt.value === defs.ai_model);
        if (!hasOption) {
          const extraOpt = document.createElement('option');
          extraOpt.value = defs.ai_model;
          extraOpt.textContent = `${defs.ai_model} (自訂/舊版設定)`;
          selModel.appendChild(extraOpt);
        }
        selModel.value = defs.ai_model;
      }
      if (inTemp && defs.ai_temperature !== undefined) inTemp.value = defs.ai_temperature;
      if (inTokens && defs.ai_max_tokens !== undefined) inTokens.value = defs.ai_max_tokens;
      if (txtInst && defs.ai_instruction !== undefined) txtInst.value = defs.ai_instruction;

      savedFormState.ownerBotDefaults = getFormState(form);
      checkUnsavedChanges();
    } catch (err) {
      console.error('載入機器人預設設定失敗:', err);
    }
  }

  async function submitOwnerBotDefaults(applyToAll = false) {
    const form = document.getElementById('form-owner-bot-defaults');
    if (!form) return;

    const btnSave = document.getElementById('btn-save-bot-defaults');
    const btnApply = document.getElementById('btn-apply-defaults-all');
    const origSaveHtml = btnSave ? btnSave.innerHTML : '';
    const origApplyHtml = btnApply ? btnApply.innerHTML : '';

    if (applyToAll && btnApply) {
      btnApply.disabled = true;
      btnApply.innerHTML = '<span>套用中...</span>';
    } else if (!applyToAll && btnSave) {
      btnSave.disabled = true;
      btnSave.innerHTML = '<span>儲存中...</span>';
    }

    const payload = {
      ai_is_enabled: document.getElementById('bot-default-ai-enabled')?.checked ?? true,
      ai_model: document.getElementById('bot-default-ai-model')?.value || 'auto',
      ai_temperature: parseFloat(document.getElementById('bot-default-ai-temperature')?.value || '0.7'),
      ai_max_tokens: parseInt(document.getElementById('bot-default-ai-max-tokens')?.value || '4000', 10),
      ai_instruction: document.getElementById('bot-default-ai-instruction')?.value || '',
      apply_to_all: applyToAll,
    };

    try {
      const res = await fetch('/api/panel/owner/bot-defaults', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (res.ok && data.status === 'ok') {
        savedFormState.ownerBotDefaults = getFormState(form);
        checkUnsavedChanges();
        showToast(data.message || '機器人全域預設設定已成功儲存！', 'success');

        if (applyToAll && btnApply) {
          btnApply.innerHTML = '<span>已套用至所有伺服器！</span>';
          setTimeout(() => {
            btnApply.innerHTML = origApplyHtml;
            btnApply.disabled = false;
          }, 2000);
        } else if (btnSave) {
          btnSave.innerHTML = '<span>儲存成功！</span>';
          setTimeout(() => {
            btnSave.innerHTML = origSaveHtml;
            btnSave.disabled = false;
          }, 2000);
        }
      } else {
        showToast(`儲存失敗: ${data.message || '未知錯誤'}`, 'error');
        if (btnSave) {
          btnSave.innerHTML = origSaveHtml;
          btnSave.disabled = false;
        }
        if (btnApply) {
          btnApply.innerHTML = origApplyHtml;
          btnApply.disabled = false;
        }
      }
    } catch (err) {
      console.error('儲存機器人預設設定出錯:', err);
      showToast('網路連線或伺服器回應錯誤', 'error');
      if (btnSave) {
        btnSave.innerHTML = origSaveHtml;
        btnSave.disabled = false;
      }
      if (btnApply) {
        btnApply.innerHTML = origApplyHtml;
        btnApply.disabled = false;
      }
    }
  }

  const formOwnerBotDefaults = document.getElementById('form-owner-bot-defaults');
  if (formOwnerBotDefaults) {
    formOwnerBotDefaults.addEventListener('input', checkUnsavedChanges);
    formOwnerBotDefaults.addEventListener('change', checkUnsavedChanges);
    formOwnerBotDefaults.addEventListener('submit', (e) => {
      e.preventDefault();
      submitOwnerBotDefaults(false);
    });
  }

  const btnApplyDefaultsAll = document.getElementById('btn-apply-defaults-all');
  if (btnApplyDefaultsAll) {
    btnApplyDefaultsAll.addEventListener('click', () => {
      showConfirmModal({
        title: '確認一鍵套用至所有伺服器',
        message: '確定要將此預設設定強制覆蓋套用至機器人已加入的所有伺服器嗎？\n此動作將立即更新所有伺服器的 AI 啟用狀態、模型與人設提示詞。',
        confirmText: '確認同步套用',
        cancelText: '取消',
        onConfirm: async () => {
          await submitOwnerBotDefaults(true);
        },
      });
    });
  }

  // 5-2. 機器人狀態訊息輪替設定 (Bot Status Rotation)
  let statusRotationMaxItems = 20;
  let statusDragFromIdx = null;
  const STATUS_ACTIVITY_OPTIONS = [
    { value: 'playing', label: '🎮 正在玩 (Playing)' },
    { value: 'listening', label: '🎧 正在聽 (Listening)' },
    { value: 'watching', label: '👀 正在觀看 (Watching)' },
    { value: 'competing', label: '🏆 競爭中 (Competing)' },
    { value: 'custom', label: '✨ 自訂狀態 (Custom)' },
  ];

  function getStatusRotationRowEls(listEl) {
    if (!listEl) return [];
    const queried = listEl.querySelectorAll('.status-rotation-item-row');
    if (queried && queried.length > 0) {
      return Array.from(queried);
    }
    if (Array.isArray(listEl.children)) {
      return listEl.children.filter(
        (el) => el && el.classList && el.classList.contains('status-rotation-item-row')
      );
    }
    return [];
  }

  function createStatusRotationRowEl(item = { type: 'playing', text: '' }, index = 0, totalCount = 1) {
    const row = document.createElement('div');
    row.className = 'status-rotation-item-row';
    row.setAttribute('draggable', 'true');
    row.setAttribute('data-status-idx', String(index));

    const dragHandle = document.createElement('span');
    dragHandle.className = 'status-item-drag-handle';
    dragHandle.title = '拖曳調整順序';
    dragHandle.textContent = '☰';

    const idxSpan = document.createElement('span');
    idxSpan.className = 'status-item-index';
    idxSpan.textContent = `#${index + 1}`;

    const typeSel = document.createElement('select');
    typeSel.className = 'form-control status-item-type';
    const currentType = String(item?.type || 'playing').toLowerCase();
    STATUS_ACTIVITY_OPTIONS.forEach((optData) => {
      const opt = document.createElement('option');
      opt.value = optData.value;
      opt.textContent = optData.label;
      if (optData.value === currentType) opt.selected = true;
      typeSel.appendChild(opt);
    });

    const textInput = document.createElement('input');
    textInput.type = 'text';
    textInput.className = 'form-control status-item-text';
    textInput.maxLength = 128;
    textInput.autocomplete = 'off';
    textInput.placeholder = '輸入狀態訊息，例如：服務 {guilds} 個伺服器 | /panel';
    textInput.value = String(item?.text ?? '');

    // 避免在文字框或下拉選單操作（如反白選取文字）時誤觸整列拖曳
    [textInput, typeSel].forEach((ctrl) => {
      ctrl.addEventListener('mousedown', () => {
        row.setAttribute('draggable', 'false');
      });
      ctrl.addEventListener('mouseup', () => {
        row.setAttribute('draggable', 'true');
      });
      ctrl.addEventListener('blur', () => {
        row.setAttribute('draggable', 'true');
      });
      ctrl.addEventListener('mouseleave', () => {
        row.setAttribute('draggable', 'true');
      });
    });

    const actionsWrap = document.createElement('div');
    actionsWrap.className = 'status-item-actions';

    const upBtn = document.createElement('button');
    upBtn.type = 'button';
    upBtn.className = 'btn-icon-action btn-status-item-up';
    upBtn.title = '上移一位';
    upBtn.textContent = '⬆️';
    upBtn.setAttribute('data-idx', String(index));
    upBtn.disabled = index === 0;

    const downBtn = document.createElement('button');
    downBtn.type = 'button';
    downBtn.className = 'btn-icon-action btn-status-item-down';
    downBtn.title = '下移一位';
    downBtn.textContent = '⬇️';
    downBtn.setAttribute('data-idx', String(index));
    downBtn.disabled = index >= totalCount - 1;

    const moveBtn = document.createElement('button');
    moveBtn.type = 'button';
    moveBtn.className = 'btn-icon-action btn-status-item-move';
    moveBtn.title = '輸入目標編號移動位置';
    moveBtn.textContent = '🔢 排序';
    moveBtn.setAttribute('data-idx', String(index));
    moveBtn.disabled = totalCount <= 1;

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn-icon-action danger delete btn-remove-status-item';
    removeBtn.title = '刪除此狀態訊息';
    removeBtn.textContent = '🗑️';
    removeBtn.setAttribute('data-idx', String(index));

    actionsWrap.appendChild(upBtn);
    actionsWrap.appendChild(downBtn);
    actionsWrap.appendChild(moveBtn);
    actionsWrap.appendChild(removeBtn);

    row.appendChild(dragHandle);
    row.appendChild(idxSpan);
    row.appendChild(typeSel);
    row.appendChild(textInput);
    row.appendChild(actionsWrap);

    row._statusRefs = {
      idxSpan,
      typeSel,
      textInput,
      actionsWrap,
      upBtn,
      downBtn,
      moveBtn,
      removeBtn,
    };

    upBtn.addEventListener('click', () => {
      const idx = Number(row.getAttribute('data-status-idx'));
      if (idx > 0) moveStatusRotationItem(idx, idx - 1);
    });

    downBtn.addEventListener('click', () => {
      const idx = Number(row.getAttribute('data-status-idx'));
      const total = getStatusRotationRowEls(document.getElementById('status-rotation-items-list')).length;
      if (idx < total - 1) moveStatusRotationItem(idx, idx + 1);
    });

    moveBtn.addEventListener('click', () => {
      const idx = Number(row.getAttribute('data-status-idx'));
      const listContainer = document.getElementById('status-rotation-items-list');
      const total = getStatusRotationRowEls(listContainer).length;
      if (total <= 1) return;
      const currentNum = idx + 1;
      const currentText = String(textInput.value || '').trim();
      const targetStr = window.prompt(
        `請輸入要將第 #${currentNum} 則「${currentText || '未命名狀態'}」移往的目標編號（1 ~ ${total}）：`,
        String(currentNum)
      );
      if (!targetStr) return;
      const targetNum = parseInt(targetStr.trim(), 10);
      if (Number.isNaN(targetNum) || targetNum < 1 || targetNum > total) {
        showToast(`請輸入 1 到 ${total} 之間的有效編號`, 'error');
        return;
      }
      if (targetNum - 1 !== idx) {
        moveStatusRotationItem(idx, targetNum - 1);
      }
    });

    removeBtn.addEventListener('click', () => {
      const listContainer = document.getElementById('status-rotation-items-list');
      const rows = getStatusRotationRowEls(listContainer);
      if (rows.length <= 1) {
        showToast('至少需保留 1 則狀態訊息', 'warning');
        return;
      }
      const rowIdx = rows.indexOf(row);
      const displayIdx = rowIdx >= 0 ? rowIdx + 1 : 1;
      const rawText = String(textInput.value || '').trim();
      const previewText = rawText ? `「${rawText}」` : '（未填寫文字）';
      showConfirmModal({
        title: '🗑️ 確認刪除狀態訊息',
        message: `確定要刪除第 #${displayIdx} 則狀態訊息${previewText}嗎？刪除後需點擊「儲存設定」才會套用至機器人。`,
        confirmText: '確認刪除',
        cancelText: '取消',
        onConfirm: () => {
          const latestRows = getStatusRotationRowEls(listContainer);
          if (latestRows.length <= 1) {
            showToast('至少需保留 1 則狀態訊息', 'warning');
            return;
          }
          if (!row.parentNode) return;
          row.remove();
          renumberStatusRotationRows();
          checkUnsavedChanges();
        },
      });
    });

    // 綁定 HTML5 拖曳重新排序
    row.addEventListener('dragstart', (e) => {
      statusDragFromIdx = Number(row.getAttribute('data-status-idx'));
      row.classList.add('is-dragging');
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
      }
    });
    row.addEventListener('dragend', () => {
      row.classList.remove('is-dragging');
      const listContainer = document.getElementById('status-rotation-items-list');
      getStatusRotationRowEls(listContainer).forEach((r) => r.classList.remove('drag-over'));
      statusDragFromIdx = null;
    });
    row.addEventListener('dragover', (e) => {
      e.preventDefault();
      row.classList.add('drag-over');
    });
    row.addEventListener('dragleave', () => {
      row.classList.remove('drag-over');
    });
    row.addEventListener('drop', (e) => {
      e.preventDefault();
      row.classList.remove('drag-over');
      const toIdx = Number(row.getAttribute('data-status-idx'));
      if (statusDragFromIdx !== null && statusDragFromIdx !== toIdx) {
        moveStatusRotationItem(statusDragFromIdx, toIdx);
      }
      statusDragFromIdx = null;
    });

    return row;
  }

  function renumberStatusRotationRows() {
    const listEl = document.getElementById('status-rotation-items-list');
    if (!listEl) return;
    const rows = getStatusRotationRowEls(listEl);
    const total = rows.length;
    rows.forEach((row, idx) => {
      row.setAttribute('data-status-idx', String(idx));
      const refs = row._statusRefs || {};
      const idxSpan = refs.idxSpan || row.querySelector('.status-item-index');
      if (idxSpan) idxSpan.textContent = `#${idx + 1}`;
      const upBtn = refs.upBtn || row.querySelector('.btn-status-item-up');
      if (upBtn) {
        upBtn.disabled = idx === 0;
        upBtn.setAttribute('data-idx', String(idx));
      }
      const downBtn = refs.downBtn || row.querySelector('.btn-status-item-down');
      if (downBtn) {
        downBtn.disabled = idx >= total - 1;
        downBtn.setAttribute('data-idx', String(idx));
      }
      const moveBtn = refs.moveBtn || row.querySelector('.btn-status-item-move');
      if (moveBtn) {
        moveBtn.disabled = total <= 1;
        moveBtn.setAttribute('data-idx', String(idx));
      }
      const removeBtn = refs.removeBtn || row.querySelector('.btn-remove-status-item');
      if (removeBtn) {
        removeBtn.setAttribute('data-idx', String(idx));
      }
    });
  }

  function renderStatusRotationItems(items = []) {
    const listEl = document.getElementById('status-rotation-items-list');
    if (!listEl) return;
    listEl.innerHTML = '';
    const list = Array.isArray(items) && items.length > 0 ? items : [{ type: 'playing', text: '' }];
    list.forEach((item, idx) => {
      listEl.appendChild(createStatusRotationRowEl(item, idx, list.length));
    });
    renumberStatusRotationRows();
  }

  function moveStatusRotationItem(fromIdx, toIdx) {
    const snapshot = getStatusRotationSnapshotFromDom();
    if (!snapshot || !Array.isArray(snapshot.items)) return;
    const items = snapshot.items.slice();
    if (
      fromIdx < 0 ||
      fromIdx >= items.length ||
      toIdx < 0 ||
      toIdx >= items.length ||
      fromIdx === toIdx
    ) {
      return;
    }
    const [moved] = items.splice(fromIdx, 1);
    items.splice(toIdx, 0, moved);
    renderStatusRotationItems(items);
    checkUnsavedChanges();
  }

  function getStatusRotationSnapshotFromDom() {
    const form = document.getElementById('form-owner-status-rotation');
    if (!form) return null;
    const chkEnabled = document.getElementById('status-rotation-enabled');
    const inInterval = document.getElementById('status-rotation-interval');
    const selOnline = document.getElementById('status-rotation-online-status');
    const listEl = document.getElementById('status-rotation-items-list');

    const items = [];
    if (listEl) {
      getStatusRotationRowEls(listEl).forEach((row) => {
        const refs = row._statusRefs || {};
        const typeEl = refs.typeSel || row.querySelector('.status-item-type');
        const textEl = refs.textInput || row.querySelector('.status-item-text');
        items.push({
          type: typeEl ? String(typeEl.value || 'playing') : 'playing',
          text: textEl ? String(textEl.value ?? '') : '',
        });
      });
    }

    return {
      enabled: chkEnabled ? Boolean(chkEnabled.checked) : true,
      interval: inInterval ? String(inInterval.value ?? '30') : '30',
      online_status: selOnline ? String(selOnline.value ?? 'online') : 'online',
      items,
    };
  }

  function applyStatusRotationSnapshot(snapshot) {
    if (!snapshot) return;
    const chkEnabled = document.getElementById('status-rotation-enabled');
    const inInterval = document.getElementById('status-rotation-interval');
    const selOnline = document.getElementById('status-rotation-online-status');

    if (chkEnabled) chkEnabled.checked = Boolean(snapshot.enabled);
    if (inInterval && snapshot.interval !== undefined) inInterval.value = String(snapshot.interval);
    if (selOnline && snapshot.online_status) selOnline.value = String(snapshot.online_status);
    renderStatusRotationItems(snapshot.items || []);
  }

  function isStatusRotationDirty() {
    if (!savedFormState.ownerStatusRotation) return false;
    const current = getStatusRotationSnapshotFromDom();
    if (!current) return false;
    return JSON.stringify(current) !== JSON.stringify(savedFormState.ownerStatusRotation);
  }

  async function loadOwnerStatusRotation() {
    const form = document.getElementById('form-owner-status-rotation');
    if (!form) return;
    try {
      const res = await fetch('/api/panel/owner/status-rotation');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || !data.settings) return;

      if (typeof data.max_items === 'number' && data.max_items > 0) {
        statusRotationMaxItems = data.max_items;
      }
      applyStatusRotationSnapshot(data.settings);
      savedFormState.ownerStatusRotation = getStatusRotationSnapshotFromDom();
      checkUnsavedChanges();
    } catch (err) {
      console.error('載入機器人狀態輪替設定失敗:', err);
    }
  }

  const formOwnerStatusRotation = document.getElementById('form-owner-status-rotation');
  const statusRotationListEl = document.getElementById('status-rotation-items-list');
  const btnAddStatusItem = document.getElementById('btn-add-status-item');
  const btnResetStatusRotation = document.getElementById('btn-reset-status-rotation');
  let isSavingStatusRotation = false;

  if (btnAddStatusItem && statusRotationListEl) {
    btnAddStatusItem.addEventListener('click', () => {
      const rows = getStatusRotationRowEls(statusRotationListEl);
      if (rows.length >= statusRotationMaxItems) {
        showToast(`狀態訊息最多只能設定 ${statusRotationMaxItems} 則`, 'warning');
        return;
      }
      const newRow = createStatusRotationRowEl({ type: 'playing', text: '' }, rows.length, rows.length + 1);
      statusRotationListEl.appendChild(newRow);
      renumberStatusRotationRows();
      const inputEl = (newRow._statusRefs && newRow._statusRefs.textInput) || newRow.querySelector('.status-item-text');
      if (inputEl && inputEl.focus) inputEl.focus();
      checkUnsavedChanges();
    });
  }

  if (statusRotationListEl) {
    statusRotationListEl.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      if (e.isComposing || e.keyCode === 229) {
        e.preventDefault();
        return;
      }
      if (e.target && e.target.classList && e.target.classList.contains('status-item-text')) {
        e.preventDefault();
        if (!isSavingStatusRotation) {
          submitFormSafely(formOwnerStatusRotation);
        }
      }
    });
  }

  if (formOwnerStatusRotation) {
    formOwnerStatusRotation.addEventListener('input', checkUnsavedChanges);
    formOwnerStatusRotation.addEventListener('change', checkUnsavedChanges);
    formOwnerStatusRotation.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (isSavingStatusRotation) return;

      const snapshot = getStatusRotationSnapshotFromDom();
      if (!snapshot) return;

      const intervalNum = parseInt(snapshot.interval, 10);
      if (Number.isNaN(intervalNum) || intervalNum < 10 || intervalNum > 600) {
        showToast('輪替間隔秒數必須介於 10 ~ 600 秒之間', 'error');
        return;
      }

      const cleanedItems = (snapshot.items || [])
        .map((it) => ({
          type: String(it.type || 'playing'),
          text: String(it.text || '').trim(),
        }))
        .filter((it) => it.text.length > 0);

      if (cleanedItems.length === 0) {
        showToast('請至少設定 1 則有效的狀態訊息內容', 'error');
        return;
      }

      const saveBtn = document.getElementById('btn-save-status-rotation');
      const origHtml = saveBtn ? saveBtn.innerHTML : '';
      isSavingStatusRotation = true;
      if (saveBtn) {
        saveBtn.disabled = true;
        saveBtn.innerHTML = '<span>儲存中...</span>';
      }

      try {
        const res = await fetch('/api/panel/owner/status-rotation', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            enabled: snapshot.enabled,
            interval: intervalNum,
            online_status: snapshot.online_status,
            items: cleanedItems,
          }),
        });
        const data = await res.json();
        if (res.ok && data.status === 'ok') {
          if (data.settings) {
            applyStatusRotationSnapshot(data.settings);
          }
          savedFormState.ownerStatusRotation = getStatusRotationSnapshotFromDom();
          checkUnsavedChanges();
          showToast(data.message || '機器人狀態訊息輪替設定已儲存！', 'success');
        } else {
          showToast(data.message || '儲存狀態輪替設定失敗', 'error');
        }
      } catch (err) {
        showToast('網路連線失敗，無法儲存狀態輪替設定', 'error');
      } finally {
        isSavingStatusRotation = false;
        if (saveBtn) {
          saveBtn.disabled = false;
          saveBtn.innerHTML = origHtml;
        }
      }
    });
  }

  if (btnResetStatusRotation) {
    btnResetStatusRotation.addEventListener('click', () => {
      showConfirmModal({
        title: '⚠️ 確認重設狀態訊息輪替',
        message: '確定要將狀態訊息輪替設定重設為系統預設清單嗎？目前自訂的狀態清單與輪替間隔將被覆蓋。',
        confirmText: '確認重設',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch('/api/panel/owner/status-rotation', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'reset' }),
            });
            const data = await res.json();
            if (res.ok && data.status === 'ok') {
              if (data.settings) {
                applyStatusRotationSnapshot(data.settings);
              }
              savedFormState.ownerStatusRotation = getStatusRotationSnapshotFromDom();
              checkUnsavedChanges();
              showToast(data.message || '已重設為預設狀態輪替清單！', 'success');
            } else {
              showToast(data.message || '重設失敗', 'error');
            }
          } catch (err) {
            showToast('網路連線失敗，無法重設設定', 'error');
          }
        },
      });
    });
  }

  // ---------- 輔助工具函式 ----------
  function escapeHtml(str) {
    if (!str) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  // ---------- 回到最頂端按鈕 ----------
  const backToTopBtn = document.getElementById('back-to-top');
  if (backToTopBtn) {
    backToTopBtn.addEventListener('mousemove', (e) => {
      const rect = backToTopBtn.getBoundingClientRect();
      const x = ((e.clientX - rect.left) / rect.width) * 100;
      const y = ((e.clientY - rect.top) / rect.height) * 100;
      backToTopBtn.style.setProperty('--mouse-x', `${x.toFixed(1)}%`);
      backToTopBtn.style.setProperty('--mouse-y', `${y.toFixed(1)}%`);
    });

    backToTopBtn.addEventListener('click', () => {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });

    const syncBackToTopVisibility = () => {
      const isVisible = window.scrollY > 120;
      backToTopBtn.classList.toggle('is-visible', isVisible);
      document.body.classList.toggle('has-back-to-top', isVisible);
    };

    window.addEventListener('scroll', syncBackToTopVisibility, { passive: true });
    syncBackToTopVisibility();
  }

  // ============================================================================
  // 6. 個人主頁授權與申請審核 (讀取、發放、撤銷、快捷授權)
  // ============================================================================

  async function loadOwnerProfileAuthData() {
    const tbodyPerms = document.getElementById('tbody-profile-permissions');
    const tbodyApps = document.getElementById('tbody-profile-applications');
    if (!tbodyPerms && !tbodyApps) return;

    try {
      const res = await fetch('/api/panel/owner/profile-permissions');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || data.status !== 'success') {
        showToast('載入授權名單失敗', 'error');
        return;
      }

      renderProfilePermissionsTable(data.permissions || []);
      renderProfileApplicationsTable(data.applications || []);
    } catch (err) {
      console.error(err);
      if (tbodyPerms) tbodyPerms.innerHTML = '<tr><td colspan="5" style="text-align:center; color:#f87171;">連線錯誤，無法載入名單</td></tr>';
      if (tbodyApps) tbodyApps.innerHTML = '<tr><td colspan="5" style="text-align:center; color:#f87171;">連線錯誤，無法載入申請</td></tr>';
    }
  }

  function renderProfilePermissionsTable(permissions) {
    const tbody = document.getElementById('tbody-profile-permissions');
    if (!tbody) return;

    if (!permissions || permissions.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color: var(--muted); padding: 18px;">目前尚未手動授權任何使用者（管理員預設具備權限）。</td></tr>';
      return;
    }

    tbody.innerHTML = permissions.map((p) => {
      const visitBtnHtml = p.username ? `
        <a href="/profile/@${escapeHtml(p.username)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-visit-profile" style="display: inline-flex; align-items: center; gap: 4px; background: rgba(56, 189, 248, 0.15); border: 1px solid rgba(56, 189, 248, 0.35); color: #38bdf8; border-radius: 6px; padding: 4px 10px; font-size: 12px; text-decoration: none; font-weight: 600; margin-right: 6px;">
          <span>造訪主頁</span>
        </a>
      ` : `
        <span style="font-size: 11.5px; color: var(--muted); margin-right: 6px;">(尚未建立)</span>
      `;

      return `
        <tr>
          <td style="font-family: monospace; font-weight: 700; color: #7dd3fc;">${escapeHtml(p.user_id)}</td>
          <td>
            <div style="font-weight: 600; color: #ffffff;">${escapeHtml(p.display_name || p.username || '—')}</div>
            ${p.username ? `<div style="font-size: 11.5px; color: var(--muted);">@${escapeHtml(p.username)}</div>` : ''}
          </td>
          <td><span class="badge" style="background: rgba(255,255,255,0.08);">${escapeHtml(p.granted_by || 'owner')}</span></td>
          <td style="color: var(--muted);">${escapeHtml(p.note || '—')}</td>
          <td style="font-size: 12px; color: var(--muted);">${escapeHtml(p.created_at || '剛剛')}</td>
          <td style="text-align: right; white-space: nowrap;">
            ${visitBtnHtml}
            <button type="button" class="btn btn-sm btn-revoke-profile" data-uid="${escapeHtml(p.user_id)}" style="background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.3); color: #f87171; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;">
              撤銷權限
            </button>
            <button type="button" class="btn btn-sm btn-block-user" data-uid="${escapeHtml(p.user_id)}" data-name="${escapeHtml(p.username || p.user_id)}" style="background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.25); color: #f87171; border-radius: 6px; padding: 4px 8px; font-size: 12px; cursor: pointer; margin-left: 6px;">
              封鎖
            </button>
          </td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('.btn-revoke-profile').forEach((btn) => {
      btn.addEventListener('click', () => {
        const uid = btn.getAttribute('data-uid');
        showConfirmModal({
          title: '⚠️ 確認撤銷個人檔案權限',
          message: `確定要撤銷使用者 (Discord ID: ${uid}) 的個人檔案編輯權限嗎？撤銷後該使用者將無法再編輯其個人主頁。`,
          confirmText: '確認撤銷',
          cancelText: '取消',
          variant: 'danger',
          onConfirm: async () => {
            try {
              const res = await fetch('/api/panel/owner/profile-permissions/revoke', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ user_id: uid }),
              });
              const ret = await res.json();
              if (ret.status === 'success') {
                showToast(ret.message, 'success');
                loadOwnerProfileAuthData();
              } else {
                showToast(ret.message || '撤銷失敗', 'error');
              }
            } catch (e) {
              showToast('連線失敗', 'error');
            }
          },
        });
      });
    });

    tbody.querySelectorAll('.btn-block-user').forEach((btn) => {
      btn.addEventListener('click', () => {
        const uid = btn.getAttribute('data-uid');
        const uname = btn.getAttribute('data-name');
        promptAndBlockUser(uid, uname);
      });
    });
  }

  function openAppReasonModal(user, reason) {
    const modal = document.getElementById('modal-view-app-reason');
    const userEl = document.getElementById('modal-view-app-user');
    const textEl = document.getElementById('modal-view-app-reason-text');
    if (!modal) return;
    if (userEl) userEl.textContent = user || '未知使用者';
    if (textEl) textEl.textContent = reason || '(無理由說明)';
    modal.style.display = 'flex';
    modal.setAttribute('aria-hidden', 'false');
  }

  function closeAppReasonModal() {
    const modal = document.getElementById('modal-view-app-reason');
    if (!modal) return;
    modal.style.display = 'none';
    modal.setAttribute('aria-hidden', 'true');
  }

  function renderProfileApplicationsTable(applications) {
    const tbody = document.getElementById('tbody-profile-applications');
    if (!tbody) return;

    if (!applications || applications.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" style="text-align:center; color: var(--muted); padding: 18px;">目前沒有任何個人檔案申請單據。</td></tr>';
      return;
    }

    tbody.innerHTML = applications.map((app) => {
      let statusBadge = '';
      if (app.status === 'authorized') {
        statusBadge = '<span style="color: #34d399; background: rgba(52, 211, 153, 0.15); border: 1px solid rgba(52, 211, 153, 0.3); padding: 3px 8px; border-radius: 6px; font-size: 11.5px; font-weight: 600; white-space: nowrap;">已授權</span>';
      } else if (app.status === 'rejected') {
        statusBadge = '<span style="color: #f87171; background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.3); padding: 3px 8px; border-radius: 6px; font-size: 11.5px; font-weight: 600; white-space: nowrap;">已拒絕</span>';
      } else {
        statusBadge = '<span style="color: #fbbf24; background: rgba(245, 158, 11, 0.15); border: 1px solid rgba(245, 158, 11, 0.3); padding: 3px 8px; border-radius: 6px; font-size: 11.5px; font-weight: 600; white-space: nowrap;">待審核</span>';
      }

      let actionsHtml = '';
      if (app.status === 'authorized') {
        actionsHtml = `
          <div style="display: flex; gap: 6px; justify-content: flex-end; align-items: center; white-space: nowrap;">
            <a href="/profile/@${escapeHtml(app.username)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-visit-profile" style="display: inline-flex; align-items: center; background: rgba(56, 189, 248, 0.15); border: 1px solid rgba(56, 189, 248, 0.35); color: #38bdf8; border-radius: 6px; padding: 4px 10px; font-size: 12px; text-decoration: none; font-weight: 600;">
              造訪主頁
            </a>
            <button type="button" class="btn btn-sm btn-block-user" data-uid="${escapeHtml(app.user_id)}" data-name="${escapeHtml(app.username)}" style="background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.25); color: #f87171; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;">
              封鎖
            </button>
          </div>
        `;
      } else if (app.status === 'rejected') {
        actionsHtml = `
          <div style="display: flex; gap: 6px; justify-content: flex-end; align-items: center; white-space: nowrap;">
            <span style="font-size: 12px; color: #f87171; margin-right: 4px;">已拒絕</span>
            <button type="button" class="btn btn-sm btn-block-user" data-uid="${escapeHtml(app.user_id)}" data-name="${escapeHtml(app.username)}" style="background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.25); color: #f87171; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;">
              封鎖
            </button>
          </div>
        `;
      } else {
        actionsHtml = `
          <div style="display: flex; gap: 6px; justify-content: flex-end; align-items: center; white-space: nowrap;">
            <button type="button" class="btn-quick-authorize" data-tid="${app.id}" data-uid="${escapeHtml(app.user_id)}" style="background: rgba(52, 211, 153, 0.18); border: 1px solid #34d399; color: #34d399; padding: 4px 12px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; transition: all 0.2s ease;">
              快捷授權
            </button>
            <button type="button" class="btn-reject-app" data-tid="${app.id}" style="background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.15); color: var(--muted); padding: 4px 10px; border-radius: 6px; font-size: 12px; cursor: pointer;">
              拒絕
            </button>
            <button type="button" class="btn btn-sm btn-block-user" data-uid="${escapeHtml(app.user_id)}" data-name="${escapeHtml(app.username)}" style="background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.25); color: #f87171; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;">
              封鎖
            </button>
          </div>
        `;
      }

      return `
        <tr>
          <td>
            <div style="font-weight: 700; color: #ffffff; line-height: 1.3;">${escapeHtml(app.display_name)}</div>
            <div style="font-size: 11.5px; color: var(--muted); margin-top: 1px;">@${escapeHtml(app.username)}</div>
            <div style="margin-top: 4px;">
              <code style="font-size: 11px; color: #7dd3fc; background: rgba(125, 211, 252, 0.08); padding: 1px 6px; border-radius: 4px; font-family: monospace;">${escapeHtml(app.user_id)}</code>
            </div>
          </td>
          <td style="text-align: center; white-space: nowrap;">
            <button type="button" class="btn-view-app-reason" data-user="${escapeHtml(app.display_name)} (@${escapeHtml(app.username)})" data-reason="${escapeHtml(app.reason)}" style="background: rgba(255, 255, 255, 0.08); border: 1px solid rgba(255, 255, 255, 0.16); color: var(--text); padding: 4px 12px; border-radius: 6px; font-size: 12px; cursor: pointer; transition: all 0.2s ease;">
              查看
            </button>
          </td>
          <td style="font-size: 11.5px; color: var(--muted); white-space: nowrap;">${escapeHtml(app.created_at)}</td>
          <td style="text-align: center; white-space: nowrap;">${statusBadge}</td>
          <td style="text-align: right; white-space: nowrap;">${actionsHtml}</td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('.btn-view-app-reason').forEach((btn) => {
      btn.addEventListener('click', () => {
        const user = btn.getAttribute('data-user') || '';
        const reason = btn.getAttribute('data-reason') || '';
        openAppReasonModal(user, reason);
      });
    });

    tbody.querySelectorAll('.btn-quick-authorize').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tid = btn.getAttribute('data-tid');
        const uid = btn.getAttribute('data-uid');
        showConfirmModal({
          title: '✅ 確認發放個人檔案權限',
          message: `確定要快捷發放個人檔案編輯權限予 Discord ID: ${uid} 嗎？`,
          confirmText: '確認發放',
          cancelText: '取消',
          variant: 'primary',
          onConfirm: async () => {
            try {
              const res = await fetch('/api/panel/owner/profile-applications/action', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ticket_id: tid, action: 'authorize', user_id: uid }),
              });
              const ret = await res.json();
              if (ret.status === 'success') {
                showToast(ret.message, 'success');
                loadOwnerProfileAuthData();
              } else {
                showToast(ret.message || '授權失敗', 'error');
              }
            } catch (e) {
              showToast('連線失敗', 'error');
            }
          },
        });
      });
    });

    tbody.querySelectorAll('.btn-reject-app').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tid = btn.getAttribute('data-tid');
        showConfirmModal({
          title: '⚠️ 確認拒絕申請單據',
          message: `確定要拒絕個人檔案申請單據 #${tid} 嗎？`,
          confirmText: '確認拒絕',
          cancelText: '取消',
          variant: 'danger',
          onConfirm: async () => {
            try {
              const res = await fetch('/api/panel/owner/profile-applications/action', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ticket_id: tid, action: 'reject' }),
              });
              const ret = await res.json();
              if (ret.status === 'success') {
                showToast(ret.message, 'info');
                loadOwnerProfileAuthData();
              } else {
                showToast(ret.message || '操作失敗', 'error');
              }
            } catch (e) {
              showToast('連線失敗', 'error');
            }
          },
        });
      });
    });

    tbody.querySelectorAll('.btn-block-user').forEach((btn) => {
      btn.addEventListener('click', () => {
        const uid = btn.getAttribute('data-uid');
        const uname = btn.getAttribute('data-name');
        promptAndBlockUser(uid, uname);
      });
    });
  }


  // ============================================================================
  // 7. 使用者封鎖黑名單管理
  // ============================================================================

  async function loadOwnerBlockedUsers() {
    const tbody = document.getElementById('tbody-blocked-users');
    if (!tbody) return;

    try {
      const res = await fetch('/api/panel/owner/blocked-users');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || data.status !== 'success') {
        showToast('載入封鎖名單失敗', 'error');
        return;
      }
      renderBlockedUsersTable(data.blocked_users || []);
    } catch (err) {
      console.error(err);
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color:#f87171;">連線錯誤，無法載入黑名單</td></tr>';
    }
  }

  function renderBlockedUsersTable(users) {
    const tbody = document.getElementById('tbody-blocked-users');
    if (!tbody) return;

    if (!users || users.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color: var(--muted); padding: 18px;">目前沒有任何被封鎖的使用者。</td></tr>';
      return;
    }

    tbody.innerHTML = users.map((u) => `
      <tr>
        <td style="font-family: monospace; font-weight: 700; color: #f87171;">${escapeHtml(u.user_id)}</td>
        <td>
          <div style="font-weight: 600; color: #ffffff;">${escapeHtml(u.display_name || u.username || '—')}</div>
          ${u.username ? `<div style="font-size: 11.5px; color: var(--muted);">@${escapeHtml(u.username)}</div>` : ''}
        </td>
        <td style="max-width: 220px; font-size: 12.5px; color: #e2e8f0; word-break: break-all;">
          ${escapeHtml(u.reason || '未說明原因')}
        </td>
        <td><span class="badge" style="background: rgba(255,255,255,0.08);">${escapeHtml(u.blocked_by || 'owner')}</span></td>
        <td style="font-size: 12px; color: var(--muted);">${escapeHtml(u.created_at || '剛剛')}</td>
        <td style="text-align: right;">
          <button type="button" class="btn btn-sm btn-unblock-user" data-uid="${escapeHtml(u.user_id)}" style="background: rgba(52, 211, 153, 0.15); border: 1px solid rgba(52, 211, 153, 0.35); color: #34d399; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;">
            解除封鎖
          </button>
        </td>
      </tr>
    `).join('');

    tbody.querySelectorAll('.btn-unblock-user').forEach((btn) => {
      btn.addEventListener('click', () => {
        const uid = btn.getAttribute('data-uid');
        showConfirmModal({
          title: '🔓 確認解除使用者封鎖',
          message: `確定要解除使用者 (Discord ID: ${uid}) 的封鎖嗎？解除後該使用者將可重新申請個人檔案編輯權限。`,
          confirmText: '確認解除',
          cancelText: '取消',
          variant: 'primary',
          onConfirm: async () => {
            try {
              const res = await fetch('/api/panel/owner/blocked-users/remove', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ user_id: uid }),
              });
              const ret = await res.json();
              if (ret.status === 'success') {
                showToast(ret.message, 'success');
                loadOwnerBlockedUsers();
                loadOwnerProfileAuthData();
              } else {
                showToast(ret.message || '解除失敗', 'error');
              }
            } catch (e) {
              showToast('連線失敗', 'error');
            }
          },
        });
      });
    });
  }

  // 快捷封鎖共用處理
  async function promptAndBlockUser(userId, defaultName = '') {
    if (!userId) return;
    const reason = prompt(`確定要封鎖此使用者 (${defaultName || userId}) 嗎？\n請輸入封鎖原因（例如：惡意濫用單據、違規個人檔案內容等）：`, '違反使用條款');
    if (reason === null) return;
    const cleanReason = reason.trim() || '違反使用條款與社群守則';

    try {
      const res = await fetch('/api/panel/owner/blocked-users/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId, reason: cleanReason }),
      });
      const ret = await res.json();
      if (ret.status === 'success') {
        showToast(ret.message, 'success');
        loadOwnerBlockedUsers();
        loadOwnerProfileAuthData();
      } else {
        showToast(ret.message || '封鎖失敗', 'error');
      }
    } catch (e) {
      showToast('連線失敗', 'error');
    }
  }

  // 表單手動封鎖監聽
  const formBlockUser = document.getElementById('form-block-user');
  if (formBlockUser) {
    formBlockUser.addEventListener('submit', async (e) => {
      e.preventDefault();
      const inputId = document.getElementById('input-block-user-id');
      const inputReason = document.getElementById('input-block-reason');
      const userId = inputId ? inputId.value.trim() : '';
      const reason = inputReason ? inputReason.value.trim() : '';

      if (!userId) {
        showToast('請輸入 Discord 使用者 ID', 'warning');
        return;
      }

      try {
        const res = await fetch('/api/panel/owner/blocked-users/add', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_id: userId, reason }),
        });
        const ret = await res.json();
        if (ret.status === 'success') {
          showToast(ret.message, 'success');
          if (inputId) inputId.value = '';
          if (inputReason) inputReason.value = '';
          loadOwnerBlockedUsers();
          loadOwnerProfileAuthData();
        } else {
          showToast(ret.message || '封鎖失敗', 'error');
        }
      } catch (e) {
        showToast('連線失敗', 'error');
      }
    });
  }

  const btnRefreshBlockedUsers = document.getElementById('btn-refresh-blocked-users');
  if (btnRefreshBlockedUsers) {
    btnRefreshBlockedUsers.addEventListener('click', () => {
      loadOwnerBlockedUsers();
      showToast('已重新整理封鎖黑名單', 'info');
    });
  }

  // 手動發放權限表單監聽
  const formGrantProfile = document.getElementById('form-grant-profile-permission');
  if (formGrantProfile) {
    formGrantProfile.addEventListener('submit', async (e) => {
      e.preventDefault();
      const inputId = document.getElementById('input-grant-user-id');
      const inputNote = document.getElementById('input-grant-note');
      const userId = inputId ? inputId.value.trim() : '';
      const note = inputNote ? inputNote.value.trim() : '';

      if (!userId) {
        showToast('請輸入 Discord 使用者 ID', 'warning');
        return;
      }

      try {
        const res = await fetch('/api/panel/owner/profile-permissions/grant', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_id: userId, note }),
        });
        const ret = await res.json();
        if (ret.status === 'success') {
          showToast(ret.message, 'success');
          if (inputId) inputId.value = '';
          if (inputNote) inputNote.value = '';
          loadOwnerProfileAuthData();
        } else {
          showToast(ret.message || '發放失敗', 'error');
        }
      } catch (err) {
        showToast('連線錯誤', 'error');
      }
    });
  }

  // 單據重新整理按鈕
  const btnRefreshApps = document.getElementById('btn-refresh-profile-applications');
  if (btnRefreshApps) {
    btnRefreshApps.addEventListener('click', () => {
      loadOwnerProfileAuthData();
      showToast('已更新申請單據列表', 'info');
    });
  }

  // 查看申請理由 Modal 關閉按鈕監聽
  const btnCloseAppReason = document.getElementById('modal-view-app-reason-close');
  const btnOkAppReason = document.getElementById('modal-view-app-reason-ok');
  const modalAppReason = document.getElementById('modal-view-app-reason');
  if (btnCloseAppReason) btnCloseAppReason.addEventListener('click', closeAppReasonModal);
  if (btnOkAppReason) btnOkAppReason.addEventListener('click', closeAppReasonModal);
  if (modalAppReason) {
    modalAppReason.addEventListener('click', (e) => {
      if (e.target === modalAppReason) closeAppReasonModal();
    });
  }

  // =========================================================================
  // 個人設定 — 個人音樂歌單管理 (Personal Playlist Settings)
  // =========================================================================
  let personalPlaylistData = null;
  let personalSavedPlaylists = [];
  let personalMaxTracks = 500;
  let personalDragFromIdx = null;
  const PERSONAL_TRACKS_PAGE_SIZE = 10;
  let personalTracksCurrentPage = 1;

  function formatDurationMs(ms) {
    const val = Number(ms || 0);
    if (!val || val < 0) return '待解析';
    if (val >= 86400000) return '🔴 直播';
    const totalSec = Math.floor(val / 1000);
    const hrs = Math.floor(totalSec / 3600);
    const mins = Math.floor((totalSec % 3600) / 60);
    const secs = totalSec % 60;
    if (hrs > 0) {
      return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }

  function escapeHtmlText(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  async function loadPersonalPlaylistData() {
    try {
      const res = await fetch('/api/panel/user/playlist');
      if (!res.ok) return;
      const data = await res.json();
      if (data.status === 'ok') {
        personalPlaylistData = data.playlist || null;
        personalSavedPlaylists = Array.isArray(data.saved_playlists) ? data.saved_playlists : [];
        personalMaxTracks = Number(data.max_tracks || 500);
        personalTracksCurrentPage = 1;
        renderPersonalPlaylistUI({ forceSyncMeta: true });
      }
    } catch (err) {
      console.error('載入個人歌單資料失敗:', err);
    }
  }

  function renderPersonalPlaylistUI({ forceSyncMeta = false } = {}) {
    const emptyBox = document.getElementById('personal-playlist-empty');
    const editorBox = document.getElementById('personal-playlist-editor');
    const formMeta = document.getElementById('form-update-personal-playlist');
    const inputName = document.getElementById('input-edit-playlist-name');
    const selectPublic = document.getElementById('select-edit-playlist-public');
    const shareCodeEl = document.getElementById('personal-share-code-value');
    const visBadge = document.getElementById('personal-playlist-vis-badge');
    const countBadge = document.getElementById('personal-track-count-badge');

    if (!personalPlaylistData) {
      if (emptyBox) emptyBox.style.display = 'block';
      if (editorBox) editorBox.style.display = 'none';
      savedFormState.personalPlaylist = null;
    } else {
      if (emptyBox) emptyBox.style.display = 'none';
      if (editorBox) editorBox.style.display = 'block';

      // 若即時操作（如新增／排序／刪除曲目）觸發重繪，保留使用者尚未儲存的名稱與權限編輯
      const wasMetaDirty =
        !forceSyncMeta &&
        Boolean(savedFormState.personalPlaylist) &&
        isFormDirty(formMeta, savedFormState.personalPlaylist);
      savedFormState.personalPlaylist = getPersonalPlaylistSnapshot(personalPlaylistData);
      if (!wasMetaDirty) {
        if (inputName) inputName.value = personalPlaylistData.name || '';
        if (selectPublic) selectPublic.value = personalPlaylistData.is_public ? '1' : '0';
      }

      if (shareCodeEl) shareCodeEl.textContent = personalPlaylistData.share_code || '------';
      if (visBadge) {
        if (personalPlaylistData.is_public) {
          visBadge.textContent = '🌐 公開歌單';
          visBadge.className = 'perm-badge member';
        } else {
          visBadge.textContent = '🔒 私人歌單';
          visBadge.className = 'perm-badge admin';
        }
      }
      const tracks = Array.isArray(personalPlaylistData.tracks) ? personalPlaylistData.tracks : [];
      if (countBadge) {
        countBadge.textContent = `${tracks.length} / ${personalMaxTracks} 首`;
      }
      renderPersonalTracksList();
    }

    renderSavedPlaylistsList();
    checkUnsavedChanges();
  }

  /**
   * 計算受控數量的分頁頁碼序列（最多 7 個槽位，超出以 ellipsis 省略）。
   * 確保頁面數量多時不溢位、不產生滾動條。
   */
  function buildPersonalPaginationItems(currentPage, totalPages) {
    if (totalPages <= 7) {
      return Array.from({ length: totalPages }, (_, i) => i + 1);
    }
    if (currentPage <= 4) {
      return [1, 2, 3, 4, 5, 'ellipsis', totalPages];
    }
    if (currentPage >= totalPages - 3) {
      return [1, 'ellipsis', totalPages - 4, totalPages - 3, totalPages - 2, totalPages - 1, totalPages];
    }
    return [1, 'ellipsis', currentPage - 1, currentPage, currentPage + 1, 'ellipsis', totalPages];
  }

  function createPaginationButton({ label, className, disabled = false, active = false, targetPage = null, action = null, title = '' }) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `${className}${active ? ' active' : ''}`;
    btn.textContent = label;
    btn.disabled = Boolean(disabled);
    if (title) btn.title = title;
    if (action) btn.setAttribute('data-page-action', action);
    if (targetPage !== null) btn.setAttribute('data-page', String(targetPage));
    if (active) btn.setAttribute('aria-current', 'page');

    if (!disabled && targetPage !== null) {
      btn.addEventListener('click', () => {
        if (personalTracksCurrentPage === targetPage) return;
        personalTracksCurrentPage = targetPage;
        renderPersonalTracksList();
      });
    }
    return btn;
  }

  function renderPersonalTracksPagination(totalItems, totalPages) {
    const paginationEl = document.getElementById('personal-tracks-pagination');
    if (!paginationEl) return;

    paginationEl.innerHTML = '';
    if (totalItems <= 0) {
      paginationEl.hidden = true;
      return;
    }

    paginationEl.hidden = false;
    const isFirst = personalTracksCurrentPage <= 1;
    const isLast = personalTracksCurrentPage >= totalPages;

    paginationEl.appendChild(
      createPaginationButton({
        label: '上一頁',
        className: 'btn-page-nav',
        disabled: isFirst,
        targetPage: Math.max(1, personalTracksCurrentPage - 1),
        action: 'prev',
        title: '前往上一頁',
      })
    );

    const items = buildPersonalPaginationItems(personalTracksCurrentPage, totalPages);
    items.forEach((item) => {
      if (item === 'ellipsis') {
        const span = document.createElement('span');
        span.className = 'pagination-ellipsis';
        span.textContent = '…';
        span.setAttribute('aria-hidden', 'true');
        paginationEl.appendChild(span);
      } else {
        paginationEl.appendChild(
          createPaginationButton({
            label: String(item),
            className: 'btn-page-num',
            active: item === personalTracksCurrentPage,
            targetPage: item,
            title: `第 ${item} 頁`,
          })
        );
      }
    });

    paginationEl.appendChild(
      createPaginationButton({
        label: '下一頁',
        className: 'btn-page-nav',
        disabled: isLast,
        targetPage: Math.min(totalPages, personalTracksCurrentPage + 1),
        action: 'next',
        title: '前往下一頁',
      })
    );
  }

  function renderPersonalTracksList() {
    const listEl = document.getElementById('personal-tracks-list');
    const filterInput = document.getElementById('input-filter-playlist-tracks');
    if (!listEl) return;

    const tracks = (personalPlaylistData && Array.isArray(personalPlaylistData.tracks))
      ? personalPlaylistData.tracks
      : [];

    if (tracks.length === 0) {
      personalTracksCurrentPage = 1;
      listEl.innerHTML = '<div class="empty-state">目前歌單內還沒有歌曲，快從上方搜尋欄新增第一首歌吧！</div>';
      renderPersonalTracksPagination(0, 1);
      return;
    }

    const kw = (filterInput ? filterInput.value : '').trim().toLowerCase();
    const filteredItems = [];

    tracks.forEach((t, idx) => {
      const title = String(t.title || '未知曲目');
      const author = String(t.author || '未知演出者');
      if (kw && !title.toLowerCase().includes(kw) && !author.toLowerCase().includes(kw)) {
        return;
      }
      filteredItems.push({ track: t, idx });
    });

    if (filteredItems.length === 0) {
      personalTracksCurrentPage = 1;
      listEl.innerHTML = '<div class="empty-state">沒有符合篩選條件的歌曲。</div>';
      renderPersonalTracksPagination(0, 1);
      return;
    }

    const totalPages = Math.max(1, Math.ceil(filteredItems.length / PERSONAL_TRACKS_PAGE_SIZE));
    personalTracksCurrentPage = Math.min(Math.max(1, personalTracksCurrentPage), totalPages);
    const startOffset = (personalTracksCurrentPage - 1) * PERSONAL_TRACKS_PAGE_SIZE;
    const pageItems = filteredItems.slice(startOffset, startOffset + PERSONAL_TRACKS_PAGE_SIZE);

    const rowsHtml = pageItems.map(({ track: t, idx }) => {
      const title = String(t.title || '未知曲目');
      const author = String(t.author || '未知演出者');
      const uri = t.uri ? String(t.uri) : '';
      const dur = t.is_stream ? '🔴 直播' : formatDurationMs(t.length);
      const titleHtml = uri
        ? `<a href="${escapeHtmlText(uri)}" target="_blank" rel="noreferrer" class="playlist-track-link">${escapeHtmlText(title)}</a>`
        : `<span class="playlist-track-title-text">${escapeHtmlText(title)}</span>`;

      return `
        <div class="personal-track-row" draggable="true" data-track-idx="${idx}">
          <div class="personal-track-left">
            <span class="personal-track-drag-handle" title="拖曳調整順序">☰</span>
            <span class="personal-track-index">#${idx + 1}</span>
            <div class="personal-track-info">
              <div class="personal-track-title">${titleHtml}</div>
              <div class="personal-track-meta">
                <span>👤 ${escapeHtmlText(author)}</span>
                <span>•</span>
                <span>⏱️ ${escapeHtmlText(dur)}</span>
              </div>
            </div>
          </div>
          <div class="personal-track-actions">
            <button type="button" class="btn-icon-action btn-track-up" data-idx="${idx}" ${idx === 0 ? 'disabled' : ''} title="上移一位">⬆️</button>
            <button type="button" class="btn-icon-action btn-track-down" data-idx="${idx}" ${idx === tracks.length - 1 ? 'disabled' : ''} title="下移一位">⬇️</button>
            <button type="button" class="btn-icon-action btn-track-move" data-idx="${idx}" title="輸入目標編號移動位置">🔢 排序</button>
            <button type="button" class="btn-icon-action danger delete btn-track-del" data-idx="${idx}" title="從歌單刪除此曲目">🗑️ 刪除</button>
          </div>
        </div>
      `;
    });

    listEl.innerHTML = rowsHtml.join('');
    renderPersonalTracksPagination(filteredItems.length, totalPages);

    // 綁定上移 / 下移 / 指定編號排序 / 刪除事件
    listEl.querySelectorAll('.btn-track-up').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        if (idx > 0) reorderPersonalTrack(idx, idx - 1);
      });
    });

    listEl.querySelectorAll('.btn-track-down').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        if (idx < tracks.length - 1) reorderPersonalTrack(idx, idx + 1);
      });
    });

    listEl.querySelectorAll('.btn-track-move').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        const currentNum = idx + 1;
        const targetStr = window.prompt(
          `請輸入要將第 #${currentNum} 首「${tracks[idx]?.title || ''}」移往的目標編號（1 ~ ${tracks.length}）：`,
          String(currentNum)
        );
        if (!targetStr) return;
        const targetNum = parseInt(targetStr.trim(), 10);
        if (Number.isNaN(targetNum) || targetNum < 1 || targetNum > tracks.length) {
          showToast(`請輸入 1 到 ${tracks.length} 之間的有效編號`, 'error');
          return;
        }
        if (targetNum - 1 !== idx) {
          reorderPersonalTrack(idx, targetNum - 1);
        }
      });
    });

    listEl.querySelectorAll('.btn-track-del').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        const track = (personalPlaylistData?.tracks || [])[idx];
        const trackTitle = track ? (track.title || '此歌曲') : '此歌曲';
        showConfirmModal({
          title: '🗑️ 確認刪除歌曲',
          message: `確定要從歌單中移除第 #${idx + 1} 首「${trackTitle}」嗎？此操作將即時更新資料庫。`,
          confirmText: '確認刪除',
          cancelText: '取消',
          onConfirm: () => {
            removePersonalTrack(idx);
          },
        });
      });
    });

    // 綁定 HTML5 拖曳重新排序
    listEl.querySelectorAll('.personal-track-row').forEach((row) => {
      row.addEventListener('dragstart', (e) => {
        personalDragFromIdx = Number(row.getAttribute('data-track-idx'));
        row.classList.add('is-dragging');
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = 'move';
        }
      });
      row.addEventListener('dragend', () => {
        row.classList.remove('is-dragging');
        listEl.querySelectorAll('.personal-track-row').forEach((r) => r.classList.remove('drag-over'));
      });
      row.addEventListener('dragover', (e) => {
        e.preventDefault();
        row.classList.add('drag-over');
      });
      row.addEventListener('dragleave', () => {
        row.classList.remove('drag-over');
      });
      row.addEventListener('drop', (e) => {
        e.preventDefault();
        row.classList.remove('drag-over');
        const toIdx = Number(row.getAttribute('data-track-idx'));
        if (personalDragFromIdx !== null && personalDragFromIdx !== toIdx) {
          reorderPersonalTrack(personalDragFromIdx, toIdx);
        }
        personalDragFromIdx = null;
      });
    });
  }

  async function reorderPersonalTrack(fromIdx, toIdx) {
    try {
      const res = await fetch('/api/panel/user/playlist', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'reorder_track',
          from_index: fromIdx,
          to_index: toIdx,
        }),
      });
      const data = await res.json();
      if (res.ok && data.status === 'ok') {
        personalPlaylistData = data.playlist;
        personalTracksCurrentPage = Math.floor(toIdx / PERSONAL_TRACKS_PAGE_SIZE) + 1;
        renderPersonalPlaylistUI();
        showToast(data.message || '已更新歌曲順序', 'success');
      } else {
        showToast(data.message || '調整順序失敗', 'error');
      }
    } catch (err) {
      showToast('連線失敗，無法調整順序', 'error');
    }
  }

  async function removePersonalTrack(idx) {
    try {
      const res = await fetch('/api/panel/user/playlist', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'remove_track',
          index: idx,
        }),
      });
      const data = await res.json();
      if (res.ok && data.status === 'ok') {
        personalPlaylistData = data.playlist;
        renderPersonalPlaylistUI();
        showToast(data.message || '已刪除歌曲', 'success');
      } else {
        showToast(data.message || '刪除歌曲失敗', 'error');
      }
    } catch (err) {
      showToast('連線失敗，無法刪除歌曲', 'error');
    }
  }

  function renderSavedPlaylistsList() {
    const container = document.getElementById('personal-saved-playlists-list');
    if (!container) return;

    if (!personalSavedPlaylists || personalSavedPlaylists.length === 0) {
      container.innerHTML = '<div class="empty-state">目前尚未收藏任何他人的分享歌單。</div>';
      return;
    }

    container.innerHTML = personalSavedPlaylists.map((pl) => {
      const count = Array.isArray(pl.tracks) ? pl.tracks.length : 0;
      const ownerName = escapeHtmlText(pl.owner_name || `用戶 ${pl.user_id}`);
      const plName = escapeHtmlText(pl.name || '未命名歌單');
      const code = escapeHtmlText(pl.share_code || '------');
      const ownerId = escapeHtmlText(pl.user_id || '');
      return `
        <div class="personal-saved-card">
          <div class="personal-saved-info">
            <div class="personal-saved-title">🎵 ${plName} <span class="cmd-badge">${code}</span></div>
            <div class="personal-saved-meta">擁有者：${ownerName} • 共 ${count} 首歌曲</div>
          </div>
          <button type="button" class="btn-icon-action danger delete btn-remove-saved-pl" data-owner-id="${ownerId}">
            🗑️ 移除收藏
          </button>
        </div>
      `;
    }).join('');

    container.querySelectorAll('.btn-remove-saved-pl').forEach((btn) => {
      btn.addEventListener('click', () => {
        const ownerId = btn.getAttribute('data-owner-id');
        if (!ownerId) return;
        const pl = (personalSavedPlaylists || []).find((p) => String(p.user_id) === String(ownerId));
        const plName = pl ? (pl.name || '此歌單') : '此歌單';
        showConfirmModal({
          title: '🔖 確認移除收藏歌單',
          message: `確定要將「${plName}」從你的已收藏分享歌單中移除嗎？`,
          confirmText: '確認移除',
          cancelText: '取消',
          onConfirm: async () => {
            try {
              const res = await fetch(`/api/panel/user/playlist/saved/${encodeURIComponent(ownerId)}`, {
                method: 'DELETE',
              });
              const data = await res.json();
              if (res.ok && data.status === 'ok') {
                personalSavedPlaylists = Array.isArray(data.saved_playlists) ? data.saved_playlists : [];
                renderSavedPlaylistsList();
                showToast(data.message || '已移除收藏歌單', 'success');
              } else {
                showToast(data.message || '移除失敗', 'error');
              }
            } catch (err) {
              showToast('網路連線失敗', 'error');
            }
          },
        });
      });
    });
  }

  // 建立個人歌單表單
  const formCreatePlaylist = document.getElementById('form-create-personal-playlist');
  if (formCreatePlaylist) {
    formCreatePlaylist.addEventListener('submit', async (e) => {
      e.preventDefault();
      const nameInput = document.getElementById('input-create-playlist-name');
      const publicSelect = document.getElementById('select-create-playlist-public');
      const name = nameInput ? nameInput.value.trim() : '';
      const isPublic = publicSelect ? publicSelect.value === '1' : false;
      if (!name) {
        showToast('請輸入歌單名稱', 'error');
        return;
      }
      try {
        const res = await fetch('/api/panel/user/playlist', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, is_public: isPublic }),
        });
        const data = await res.json();
        if (res.ok && data.status === 'ok') {
          personalPlaylistData = data.playlist;
          if (nameInput) nameInput.value = '';
          renderPersonalPlaylistUI({ forceSyncMeta: true });
          showToast(data.message || '個人歌單建立成功！', 'success');
        } else {
          showToast(data.message || '建立歌單失敗', 'error');
        }
      } catch (err) {
        showToast('連線錯誤，請稍後再試', 'error');
      }
    });
  }

  // 更新歌單名稱與公開權限表單
  const formUpdatePlaylist = document.getElementById('form-update-personal-playlist');
  const inputEditPlaylistName = document.getElementById('input-edit-playlist-name');
  let isUpdatingPlaylistMeta = false;
  if (formUpdatePlaylist) {
    formUpdatePlaylist.addEventListener('input', checkUnsavedChanges);
    formUpdatePlaylist.addEventListener('change', checkUnsavedChanges);
    bindImeSafeEnterSubmit(inputEditPlaylistName, formUpdatePlaylist, () => !isUpdatingPlaylistMeta);

    formUpdatePlaylist.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (isUpdatingPlaylistMeta) return;
      const nameInput = document.getElementById('input-edit-playlist-name');
      const publicSelect = document.getElementById('select-edit-playlist-public');
      const saveBtn = document.getElementById('btn-save-playlist-meta');
      const name = nameInput ? nameInput.value.trim() : '';
      const isPublic = publicSelect ? publicSelect.value === '1' : false;
      if (!name) {
        showToast('歌單名稱不得為空', 'error');
        return;
      }

      isUpdatingPlaylistMeta = true;
      const origBtnHtml = saveBtn ? saveBtn.innerHTML : '';
      if (saveBtn) {
        saveBtn.disabled = true;
        saveBtn.setAttribute('aria-busy', 'true');
        saveBtn.innerHTML = '<span>💾 儲存中...</span>';
      }
      try {
        const res = await fetch('/api/panel/user/playlist', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, is_public: isPublic }),
        });
        const data = await res.json();
        if (res.ok && data.status === 'ok') {
          personalPlaylistData = data.playlist;
          renderPersonalPlaylistUI({ forceSyncMeta: true });
          showToast(data.message || '歌單設定已儲存！', 'success');
        } else {
          showToast(data.message || '儲存失敗', 'error');
        }
      } catch (err) {
        showToast('連線錯誤，請稍後再試', 'error');
      } finally {
        isUpdatingPlaylistMeta = false;
        if (saveBtn) {
          saveBtn.disabled = false;
          saveBtn.removeAttribute('aria-busy');
          saveBtn.innerHTML = origBtnHtml;
        }
      }
    });
  }

  // 複製 6 碼分享碼按鈕
  const btnCopyShareCode = document.getElementById('btn-copy-share-code');
  if (btnCopyShareCode) {
    btnCopyShareCode.addEventListener('click', async () => {
      const code = personalPlaylistData?.share_code;
      if (!code) return;
      try {
        await navigator.clipboard.writeText(code);
        showToast(`已複製分享碼：${code}`, 'success');
      } catch (_) {
        showToast(`你的歌單分享碼為：${code}`, 'success');
      }
    });
  }

  // 重新產生 6 碼分享碼按鈕
  const btnRegenShareCode = document.getElementById('btn-regen-share-code');
  if (btnRegenShareCode) {
    btnRegenShareCode.addEventListener('click', () => {
      if (!personalPlaylistData) return;
      showConfirmModal({
        title: '🔄 確定要重新產生分享碼嗎？',
        message: `重新產生後，舊的分享碼「${personalPlaylistData.share_code}」將立即失效，且其他用戶先前透過舊分享碼儲存的歌單連結也會一併失效。`,
        confirmText: '確認重新產生',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch('/api/panel/user/playlist/regenerate-code', {
              method: 'POST',
            });
            const data = await res.json();
            if (res.ok && data.status === 'ok') {
              personalPlaylistData = data.playlist;
              renderPersonalPlaylistUI();
              showToast(data.message || '已重新產生分享碼！', 'success');
            } else {
              showToast(data.message || '重新產生失敗', 'error');
            }
          } catch (err) {
            showToast('網路連線失敗', 'error');
          }
        },
      });
    });
  }

  // 刪除整個個人歌單按鈕
  const btnDeletePlaylist = document.getElementById('btn-delete-personal-playlist');
  if (btnDeletePlaylist) {
    btnDeletePlaylist.addEventListener('click', () => {
      if (!personalPlaylistData) return;
      showConfirmModal({
        title: '⚠️ 確認刪除個人歌單',
        message: `確定要永久刪除歌單「${personalPlaylistData.name}」（共 ${(personalPlaylistData.tracks || []).length} 首）嗎？此操作無法復原，且分享碼將立即失效。`,
        confirmText: '確認刪除歌單',
        cancelText: '取消',
        onConfirm: async () => {
          try {
            const res = await fetch('/api/panel/user/playlist', {
              method: 'DELETE',
            });
            const data = await res.json();
            if (res.ok && data.status === 'ok') {
              personalPlaylistData = null;
              renderPersonalPlaylistUI({ forceSyncMeta: true });
              showToast(data.message || '個人歌單已刪除', 'success');
            } else {
              showToast(data.message || '刪除失敗', 'error');
            }
          } catch (err) {
            showToast('網路連線失敗', 'error');
          }
        },
      });
    });
  }

  // 新增歌曲至歌單表單
  const formAddPlaylistTrack = document.getElementById('form-add-playlist-track');
  const inputAddPlaylistTrack = document.getElementById('input-add-playlist-track');
  let isAddingPlaylistTrack = false;
  if (formAddPlaylistTrack) {
    bindImeSafeEnterSubmit(inputAddPlaylistTrack, formAddPlaylistTrack, () => !isAddingPlaylistTrack);

    formAddPlaylistTrack.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (isAddingPlaylistTrack) return;

      const inputQuery = document.getElementById('input-add-playlist-track');
      const submitBtn = document.getElementById('btn-add-playlist-track');
      const statusBox = document.getElementById('playlist-add-status');
      const query = inputQuery ? inputQuery.value.trim() : '';
      if (!query) {
        showToast('請輸入歌曲名稱、關鍵字或網址', 'warning');
        if (inputQuery) inputQuery.focus();
        return;
      }

      isAddingPlaylistTrack = true;
      const origBtnHtml = submitBtn ? submitBtn.innerHTML : '';
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.setAttribute('aria-busy', 'true');
        submitBtn.innerHTML = '<span>⏳ 新增中...</span>';
      }
      if (statusBox) statusBox.hidden = false;
      const loadingToast = showToast('新增中...，正在解析曲目資訊', 'info', {
        persistent: true,
        loading: true,
        silentAria: true,
      });

      const dismissLoadingToast = () => {
        if (loadingToast) loadingToast.dismiss(true);
      };

      try {
        const res = await fetch('/api/panel/user/playlist/add-track', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query }),
        });
        const data = await res.json();
        dismissLoadingToast();

        if (res.ok && data.status === 'ok') {
          personalPlaylistData = data.playlist;
          if (inputQuery) inputQuery.value = '';
          const trackCount = Array.isArray(personalPlaylistData?.tracks) ? personalPlaylistData.tracks.length : 0;
          if (trackCount > 0) {
            personalTracksCurrentPage = Math.ceil(trackCount / PERSONAL_TRACKS_PAGE_SIZE);
          }
          renderPersonalPlaylistUI();
          showToast(data.message || '已成功加入歌單！', 'success');
        } else if (data.status === 'warning') {
          if (data.playlist) personalPlaylistData = data.playlist;
          if (inputQuery) inputQuery.value = '';
          renderPersonalPlaylistUI();
          showToast(data.message || '已自動忽略重複歌曲', 'warning');
        } else {
          showToast(data.message || '加入歌單失敗', 'error');
        }
      } catch (err) {
        dismissLoadingToast();
        showToast('連線錯誤，請稍後再試', 'error');
      } finally {
        dismissLoadingToast();
        isAddingPlaylistTrack = false;
        if (statusBox) statusBox.hidden = true;
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.removeAttribute('aria-busy');
          submitBtn.innerHTML = origBtnHtml;
        }
      }
    });
  }

  // 歌單內關鍵字篩選
  const inputFilterPlaylistTracks = document.getElementById('input-filter-playlist-tracks');
  if (inputFilterPlaylistTracks) {
    inputFilterPlaylistTracks.addEventListener('input', () => {
      personalTracksCurrentPage = 1;
      renderPersonalTracksList();
    });
  }

  // 透過 6 碼分享碼收藏他人歌單表單
  const formSaveSharedPlaylist = document.getElementById('form-save-shared-playlist');
  if (formSaveSharedPlaylist) {
    formSaveSharedPlaylist.addEventListener('submit', async (e) => {
      e.preventDefault();
      const inputCode = document.getElementById('input-save-share-code');
      const code = inputCode ? inputCode.value.trim().toUpperCase() : '';
      if (code.length !== 6) {
        showToast('請輸入完整的 6 碼英數分享碼', 'error');
        return;
      }
      try {
        const res = await fetch('/api/panel/user/playlist/saved', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ share_code: code }),
        });
        const data = await res.json();
        if (res.ok && data.status === 'ok') {
          personalSavedPlaylists = Array.isArray(data.saved_playlists) ? data.saved_playlists : [];
          if (inputCode) inputCode.value = '';
          renderSavedPlaylistsList();
          showToast(data.message || '已成功收藏分享歌單！', 'success');
        } else {
          showToast(data.message || '收藏歌單失敗', 'error');
        }
      } catch (err) {
        showToast('網路連線失敗', 'error');
      }
    });
  }

  // ---------- 初始化動作 ----------
  document.addEventListener('DOMContentLoaded', () => {
    // 檢查網址 hash
    const hash = window.location.hash;
    if (hash === '#owner') {
      openSettingsViewForOwner();
    } else if (hash === '#personal') {
      openSettingsViewForPersonal();
    } else if (hash && hash.startsWith('#guild-')) {
      const targetGid = hash.replace('#guild-', '');
      const targetChip = document.querySelector(`.server-chip[data-guild-id="${targetGid}"]`);
      if (targetChip) {
        selectGuild(targetChip);
      }
    }
    // 預設留在伺服器選擇畫面，不自動跳轉
  });
})();

