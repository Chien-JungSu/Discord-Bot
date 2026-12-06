/**
 * 炙彗JI器人 - 官方控制面板前端互動邏輯 (Apple Liquid Glass Control Panel)
 */

(function () {
  'use strict';

  // ---------- 共用 fetch 包裝：登入狀態逾時處理 ----------
  // 以同名區域函式覆蓋本檔內所有 fetch 呼叫：API 回傳 401（Session 已失效）時，
  // 僅提示一次並導向重新登入（登入後回到目前頁面），原回應仍交由呼叫端照常處理。
  let sessionExpiredNotified = false;
  function handleSessionExpired() {
    // 未登入狀態渲染的頁面（無頭像選單）不自動導向，避免造成重新導向迴圈
    if (sessionExpiredNotified || !document.getElementById('topbar-user-btn')) return;
    sessionExpiredNotified = true;
    try {
      showToast('登入狀態已逾時，即將導向重新登入...', 'warning', { persistent: true });
    } catch (_) { /* Toast 容器不存在時略過 */ }
    const loc = window.location || {};
    const nextTarget = encodeURIComponent(`${loc.pathname || '/panel'}${loc.search || ''}${loc.hash || ''}`);
    setTimeout(() => {
      window.location.href = `/login?next=${nextTarget}`;
    }, 1800);
  }
  const fetch = async (...args) => {
    const res = await globalThis.fetch(...args);
    if (res && res.status === 401) handleSessionExpired();
    return res;
  };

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
  let currentBotProfile = null;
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
  const viewPanelHome = document.getElementById('view-panel-home');
  const hubCardGuild = document.getElementById('hub-card-guild');
  const hubCardPersonal = document.getElementById('hub-card-personal');
  const btnBackFromGuildList = document.getElementById('btn-back-from-guild-list');
  const viewServerSelection = document.getElementById('view-server-selection');
  const viewServerSettings = document.getElementById('view-server-settings');
  const btnBackToServers = document.getElementById('btn-back-to-servers');
  const btnDropdownPanel = document.getElementById('btn-dropdown-panel');
  const btnDropdownOwner = document.getElementById('btn-dropdown-owner');
  const btnDropdownPersonal = document.getElementById('btn-dropdown-personal');
  const btnEmptyOpenPersonal = document.getElementById('btn-empty-open-personal');
  const personalSubtabBtns = document.querySelectorAll('.personal-subtab-btn');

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
    document.getElementById('modal-official-playlist'),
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

  // ---------- 彈出視窗無障礙：開啟時移入焦點、Tab 焦點鎖定、關閉後還原焦點 ----------
  // 以 MutationObserver 監看各 .modal-backdrop 的 display 變化，統一處理所有彈窗，
  // 各彈窗原有的開關函式不需逐一修改；若開啟函式已自行聚焦，則不覆寫其焦點。
  const MODAL_FOCUSABLE_SELECTOR = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled]):not([type="hidden"])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(', ');
  const allModalBackdrops = Array.from(document.querySelectorAll('.modal-backdrop') || []);
  const modalOpeners = new WeakMap();
  const canObserveDom = typeof MutationObserver === 'function';

  function isModalVisible(el) {
    return !!el && el.style.display === 'flex';
  }

  function getModalFocusable(modal) {
    return Array.from(modal.querySelectorAll(MODAL_FOCUSABLE_SELECTOR) || []).filter(
      (el) => typeof el.getClientRects !== 'function' || el.getClientRects().length > 0
    );
  }

  function getTopOpenModal() {
    const opened = allModalBackdrops.filter(isModalVisible);
    return opened.length ? opened[opened.length - 1] : null;
  }

  function focusModalInitial(modal) {
    const items = getModalFocusable(modal);
    // 優先聚焦第一個非「×」關閉按鈕的元素，讓使用者直接開始填寫或選擇
    const target = items.find((el) => !el.classList.contains('btn-close-modal')) || items[0];
    if (target) target.focus();
  }

  const modalA11yObserver = canObserveDom ? new MutationObserver((records) => {
    records.forEach(({ target }) => {
      const opened = isModalVisible(target);
      if (opened && !target.dataset.a11yOpen) {
        target.dataset.a11yOpen = '1';
        const active = document.activeElement;
        if (active && active !== document.body && !target.contains(active)) {
          modalOpeners.set(target, active);
        }
        const schedule = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 0);
        schedule(() => {
          if (!isModalVisible(target) || target.contains(document.activeElement)) return;
          focusModalInitial(target);
        });
      } else if (!opened && target.dataset.a11yOpen) {
        delete target.dataset.a11yOpen;
        const opener = modalOpeners.get(target);
        modalOpeners.delete(target);
        const active = document.activeElement;
        const focusLost = !active || active === document.body || target.contains(active);
        if (opener && opener.isConnected && focusLost && typeof opener.focus === 'function') {
          opener.focus();
        }
      }
    });
  }) : null;
  if (modalA11yObserver) {
    allModalBackdrops.forEach((el) => {
      modalA11yObserver.observe(el, { attributes: true, attributeFilter: ['style'] });
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab') return;
    const modal = getTopOpenModal();
    if (!modal) return;
    const items = getModalFocusable(modal);
    if (items.length === 0) {
      e.preventDefault();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    if (!modal.contains(document.activeElement)) {
      e.preventDefault();
      first.focus();
    } else if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  });

  // ---------- 清除設定確認 Modal (Confirm Modal) ----------
  let currentConfirmCallback = null;

  function closeConfirmModal() {
    if (modalConfirm) modalConfirm.style.display = 'none';
    currentConfirmCallback = null;
    syncModalScrollLock();
  }

  function showConfirmModal({
    title = '確認操作',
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
    if (modalConfirmTitle) modalConfirmTitle.textContent = stripStatusEmoji(title);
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

  // 移除訊息開頭的 emoji（後端訊息常以 ✅ / ❌ / ⚠️ 開頭），改由 SVG 圖示呈現狀態，避免重複
  function stripStatusEmoji(message) {
    return String(message ?? '').replace(/^\s*(?:\p{Extended_Pictographic}|\uFE0F|\u200D)+\s*/u, '');
  }

  // 控制面板 SVG 圖示：引用 templates/_panel_icons.html 的 <symbol id="i-名稱">，顏色跟隨文字（currentColor）
  function uiIcon(name, extraClass = '') {
    const cls = extraClass ? `ui-icon ${extraClass}` : 'ui-icon';
    return `<svg class="${cls}" aria-hidden="true" focusable="false"><use href="#i-${name}"></use></svg>`;
  }

  // 以「圖示＋文字」設定元素內容（文字一律跳脫）
  function setIconLabel(el, name, text) {
    if (!el) return;
    el.innerHTML = `${uiIcon(name)}<span>${escapeHtmlText(text)}</span>`;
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
      iconEl.className = 'toast-icon';
      iconEl.innerHTML = uiIcon(
        resolvedType === 'success' ? 'check-circle' :
        resolvedType === 'warning' ? 'alert' :
        resolvedType === 'info' ? 'info' : 'x-circle'
      );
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

  // 顯示持久化「處理中」載入 Toast；一律回傳可安全呼叫 dismiss() 的物件（無 Toast 容器時為空操作）
  function showLoadingToast(message) {
    const handle = showToast(message, 'info', { persistent: true, loading: true, silentAria: true });
    return {
      element: handle ? handle.element : null,
      dismiss: () => { if (handle) handle.dismiss(true); },
    };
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
    botProfile: null,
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

  // 尚有未儲存變更時離開或重新整理頁面，交由瀏覽器原生確認對話框攔截
  if (typeof window.addEventListener === 'function') {
    window.addEventListener('beforeunload', (e) => {
      if (unsavedBar && unsavedBar.classList.contains('is-visible')) {
        e.preventDefault();
        e.returnValue = '';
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
        isFormDirty(fManageMsg, savedFormState.manage) ||
        isBotProfileDirty();
    }
    setUnsavedBarVisible(dirty);
  }

  // ---------- 深層錨點與視圖切換輔助 ----------
  const GUILD_TAB_TO_SLUG = {
    'tab-welcome': 'welcome',
    'tab-music': 'music',
    'tab-auto-reply': 'auto-reply',
    'tab-reaction-roles': 'reaction-roles',
    'tab-ai': 'ai',
    'tab-manage': 'manage',
    'tab-bot-profile': 'bot-profile',
    'tab-commands': 'commands',
  };
  const SLUG_TO_GUILD_TAB = Object.fromEntries(
    Object.entries(GUILD_TAB_TO_SLUG).map(([tabId, slug]) => [slug, tabId])
  );

  const OWNER_SUBTAB_TO_SLUG = {
    'owner-sub-economy-base': 'economy-base',
    'owner-sub-economy-games': 'economy-games',
    'owner-sub-users': 'users',
    'owner-sub-profile-auth': 'profile-auth',
    'owner-sub-blocked-users': 'blocked-users',
    'owner-sub-ai-guilds': 'ai-guilds',
    'owner-sub-bot-defaults': 'bot-defaults',
    'owner-sub-status-rotation': 'status-rotation',
    'owner-sub-official-playlists': 'official-playlists',
    'owner-sub-reload': 'reload',
    'owner-sub-sync': 'sync',
    'owner-sub-quota': 'quota',
  };
  const SLUG_TO_OWNER_SUBTAB = Object.fromEntries(
    Object.entries(OWNER_SUBTAB_TO_SLUG).map(([subId, slug]) => [slug, subId])
  );

  function updatePanelUrl(targetUrl, { push = false } = {}) {
    if (!targetUrl || typeof history === 'undefined') return;
    const currentFull = `${window.location?.pathname || ''}${window.location?.hash || ''}`;
    if (currentFull === targetUrl) return;
    if (push && typeof history.pushState === 'function') {
      history.pushState(null, '', targetUrl);
    } else if (typeof history.replaceState === 'function') {
      history.replaceState(null, '', targetUrl);
    }
  }

  // 側欄頭像：伺服器設定顯示伺服器圖示（無圖示時顯示名稱前兩字），個人設定顯示使用者頭像，管理員設定顯示機器人頭像
  const sidebarServerAvatar = document.getElementById('sidebar-server-avatar');
  function setSidebarAvatar(src, fallbackText = '') {
    if (!sidebarServerAvatar) return;
    if (src) {
      sidebarServerAvatar.innerHTML = `<img src="${escapeHtmlText(src)}" alt="" decoding="async" />`;
    } else {
      sidebarServerAvatar.textContent = String(fallbackText || '').slice(0, 2);
    }
  }

  function imageSrcOf(selector, root = document) {
    const img = root && root.querySelector ? root.querySelector(selector) : null;
    return img && img.getAttribute ? (img.getAttribute('src') || '') : '';
  }

  function setBackButtonLabel(labelText) {
    if (!btnBackToServers) return;
    const labelSpan = btnBackToServers.querySelector ? btnBackToServers.querySelector('span') : null;
    if (labelSpan) {
      labelSpan.textContent = labelText;
    }
  }

  function openPanelHome({ updateUrl = true, push = false } = {}) {
    if (!viewPanelHome) {
      returnToServerSelection();
      return;
    }
    viewPanelHome.style.display = 'block';
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'none';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.remove('personal-mode');
    }
    if (botInviteBanner) botInviteBanner.style.display = 'none';
    currentGuildId = null;
    currentGuildName = '';
    serverChips.forEach((c) => c.classList.remove('active'));
    setUnsavedBarVisible(false);
    if (updateUrl) {
      updatePanelUrl('/panel', { push });
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function openGuildSelectionView({ updateUrl = true, push = false } = {}) {
    if (viewPanelHome) viewPanelHome.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'none';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.remove('personal-mode');
    }
    if (viewServerSelection) viewServerSelection.style.display = 'block';
    if (botInviteBanner) botInviteBanner.style.display = 'none';
    currentGuildId = null;
    currentGuildName = '';
    serverChips.forEach((c) => c.classList.remove('active'));
    setUnsavedBarVisible(false);
    if (updateUrl) {
      updatePanelUrl('/panel/guild', { push });
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function returnToServerSelection() {
    if (viewServerSettings && (viewServerSettings.classList.contains('personal-mode') || viewServerSettings.classList.contains('owner-mode')) && viewPanelHome) {
      openPanelHome({ updateUrl: true, push: true });
      return;
    }
    if (viewServerSelection) {
      openGuildSelectionView({ updateUrl: true, push: Boolean(viewPanelHome) });
      return;
    }
    if (viewServerSettings) {
      viewServerSettings.style.display = 'none';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.remove('personal-mode');
    }
    currentGuildId = null;
    currentGuildName = '';
    serverChips.forEach((c) => c.classList.remove('active'));
    setUnsavedBarVisible(false);
    updatePanelUrl('/panel', { push: false });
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

  function syncOwnerActivePaneHeader(activeBtn) {
    const btn = activeBtn || document.querySelector('#sidebar-owner-nav .owner-subtab-btn.active');
    if (!btn) return;
    const tagEl = document.getElementById('owner-active-tag');
    const titleEl = document.getElementById('owner-active-title');
    const tag = btn.getAttribute('data-tag');
    const title = btn.getAttribute('data-title');
    if (tagEl && tag) tagEl.textContent = tag;
    if (titleEl && title) titleEl.textContent = title;
  }

  function activateOwnerSubtab(subtabId, { updateUrl = true, push = false, scrollSectionId = null } = {}) {
    const ownerBtns = document.querySelectorAll('.owner-subtab-btn');
    const ownerPanes = document.querySelectorAll('.owner-subpane');
    let targetBtn = subtabId
      ? Array.from(ownerBtns).find((b) => b.getAttribute('data-subtab') === subtabId)
      : Array.from(ownerBtns).find((b) => b.classList.contains('active'));
    if (!targetBtn && ownerBtns.length > 0) {
      targetBtn = ownerBtns[0];
    }
    const resolvedSubtab = targetBtn ? targetBtn.getAttribute('data-subtab') : (subtabId || 'owner-sub-economy-base');

    if (ownerBtns.length > 0) {
      ownerBtns.forEach((b) => b.classList.toggle('active', b === targetBtn));
    }
    if (ownerPanes.length > 0) {
      ownerPanes.forEach((p) => p.classList.toggle('active', p.id === resolvedSubtab));
    }

    syncOwnerActivePaneHeader(targetBtn);

    if (resolvedSubtab === 'owner-sub-ai-guilds' && typeof loadOwnerAiGuilds === 'function') {
      loadOwnerAiGuilds();
    } else if (resolvedSubtab === 'owner-sub-bot-defaults' && typeof loadOwnerBotDefaults === 'function') {
      loadOwnerBotDefaults();
    } else if (resolvedSubtab === 'owner-sub-status-rotation' && typeof loadOwnerStatusRotation === 'function') {
      loadOwnerStatusRotation();
    } else if (resolvedSubtab === 'owner-sub-profile-auth' && typeof loadOwnerProfileAuthData === 'function') {
      loadOwnerProfileAuthData();
    } else if (resolvedSubtab === 'owner-sub-blocked-users' && typeof loadOwnerBlockedUsers === 'function') {
      loadOwnerBlockedUsers();
    } else if (resolvedSubtab === 'owner-sub-official-playlists' && typeof loadOfficialPlaylists === 'function') {
      loadOfficialPlaylists();
    }

    if (updateUrl) {
      const slug = scrollSectionId === 'owner-profile-applications-section'
        ? 'profile-applications'
        : (OWNER_SUBTAB_TO_SLUG[resolvedSubtab] || 'economy-base');
      updatePanelUrl(`/panel/owner#${slug}`, { push });
    }

    if (scrollSectionId) {
      const secEl = document.getElementById(scrollSectionId);
      if (secEl && typeof secEl.scrollIntoView === 'function') {
        setTimeout(() => secEl.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
      }
    }
    checkUnsavedChanges();
  }

  function openSettingsViewForOwner(subtabId = null, { updateUrl = true, push = false, scrollSectionId = null } = {}) {
    if (!document.getElementById('tab-owner') && viewPanelHome) {
      openPanelHome({ updateUrl: true, push: false });
      return;
    }
    if (viewPanelHome) viewPanelHome.style.display = 'none';
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'block';
      viewServerSettings.classList.remove('personal-mode');
      viewServerSettings.classList.add('owner-mode');
    }
    if (botInviteBanner) botInviteBanner.style.display = 'none';

    setBackButtonLabel('返回控制面板');
    setIconLabel(activeServerDisplay, 'crown', '炙彗JI器人 (管理員設定)');
    setSidebarAvatar(imageSrcOf('.topbar-logo'), '炙彗');
    if (activeServerIdDisplay) activeServerIdDisplay.textContent = '系統管理專區';

    switchTab('tab-owner', { updateUrl: false });
    activateOwnerSubtab(subtabId, { updateUrl, push, scrollSectionId });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function openSettingsViewForPersonal(subTab = 'tab-personal-profile', { updateUrl = true, push = false, scrollTarget = null } = {}) {
    let resolvedTab = subTab || 'tab-personal-profile';
    if (resolvedTab === 'tab-personal-profile' && !document.getElementById('tab-personal-profile')) {
      resolvedTab = 'tab-personal';
    }

    if (viewPanelHome) viewPanelHome.style.display = 'none';
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'block';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.add('personal-mode');
    }
    if (botInviteBanner) botInviteBanner.style.display = 'none';

    setBackButtonLabel('返回控制面板');
    setIconLabel(activeServerDisplay, 'user', '個人設定');
    setSidebarAvatar(imageSrcOf('.topbar-user-avatar'), '個人');
    if (activeServerIdDisplay) activeServerIdDisplay.textContent = '個人檔案與音樂歌單';

    personalSubtabBtns.forEach((btn) => {
      btn.classList.toggle('active', btn.getAttribute('data-personal-tab') === resolvedTab);
    });

    if (updateUrl) {
      const anchor = scrollTarget === 'personal-saved-card'
        ? 'saved-playlists'
        : (resolvedTab === 'tab-personal' ? 'playlist' : 'profile');
      updatePanelUrl(`/panel/personal#${anchor}`, { push });
    }

    switchTab(resolvedTab, { updateUrl: false });
    if (scrollTarget) {
      const el = document.getElementById(scrollTarget);
      if (el && typeof el.scrollIntoView === 'function') {
        setTimeout(() => el.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
      }
    } else {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }
  }

  function bindSpaLink(linkEl, handler) {
    if (!linkEl) return;
    linkEl.addEventListener('click', (e) => {
      if (e && (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || (typeof e.button === 'number' && e.button !== 0))) {
        return;
      }
      if (e && typeof e.preventDefault === 'function') e.preventDefault();
      handler();
    });
  }

  bindSpaLink(hubCardGuild, () => openGuildSelectionView({ updateUrl: true, push: true }));
  bindSpaLink(hubCardPersonal, () => openSettingsViewForPersonal('tab-personal-profile', { updateUrl: true, push: true }));
  bindSpaLink(btnBackFromGuildList, () => openPanelHome({ updateUrl: true, push: true }));
  bindSpaLink(btnDropdownPanel, () => {
    closeTopbarUserDropdown();
    openPanelHome({ updateUrl: true, push: true });
  });

  if (btnDropdownOwner) {
    btnDropdownOwner.addEventListener('click', (e) => {
      if (e && (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || (typeof e.button === 'number' && e.button !== 0))) {
        return;
      }
      if (e && typeof e.preventDefault === 'function') e.preventDefault();
      closeTopbarUserDropdown();
      openSettingsViewForOwner(null, { updateUrl: true, push: true });
    });
  }

  if (btnDropdownPersonal) {
    btnDropdownPersonal.addEventListener('click', () => {
      closeTopbarUserDropdown();
      openSettingsViewForPersonal('tab-personal', { updateUrl: true, push: true });
    });
  }

  if (btnEmptyOpenPersonal) {
    btnEmptyOpenPersonal.addEventListener('click', () => {
      openSettingsViewForPersonal('tab-personal', { updateUrl: true, push: true });
    });
  }

  personalSubtabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetTab = btn.getAttribute('data-personal-tab') || 'tab-personal-profile';
      openSettingsViewForPersonal(targetTab, { updateUrl: true, push: false });
    });
  });

  // ---------- Tab 切換邏輯 ----------
  function switchTab(tabId, { updateUrl = true } = {}) {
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

    // 若切換到伺服器設定子分頁，同步更新 URL 深層錨點
    if (updateUrl && currentGuildId && GUILD_TAB_TO_SLUG[tabId]) {
      const slug = GUILD_TAB_TO_SLUG[tabId];
      updatePanelUrl(`/panel/guild#guild-${currentGuildId}/${slug}`, { push: false });
    }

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
      openSettingsViewForOwner(null, { updateUrl: true, push: true });
    });
  }

  // ---------- 伺服器切換邏輯 ----------
  function selectGuild(chip, { initialTab = 'tab-welcome', updateUrl = true, push = false } = {}) {
    serverChips.forEach((c) => c.classList.remove('active'));
    chip.classList.add('active');

    const nextGuildId = chip.getAttribute('data-guild-id');
    const isSameGuild = Boolean(currentGuildId && String(currentGuildId) === String(nextGuildId));
    currentGuildId = nextGuildId;
    currentGuildName = chip.getAttribute('data-guild-name');
    const botInGuild = chip.getAttribute('data-bot-in') === 'true';

    if (activeServerDisplay) activeServerDisplay.textContent = currentGuildName;
    if (activeServerIdDisplay) activeServerIdDisplay.textContent = `ID: ${currentGuildId}`;
    setSidebarAvatar(imageSrcOf('.card-server-icon', chip), currentGuildName);

    if (botInviteBanner) {
      botInviteBanner.style.display = botInGuild ? 'none' : 'flex';
    }

    // 切換視圖至伺服器設定畫面
    if (viewPanelHome) viewPanelHome.style.display = 'none';
    if (viewServerSelection) viewServerSelection.style.display = 'none';
    if (viewServerSettings) {
      viewServerSettings.style.display = 'block';
      viewServerSettings.classList.remove('owner-mode');
      viewServerSettings.classList.remove('personal-mode');
    }

    setBackButtonLabel('返回伺服器選擇');

    const resolvedTab = (initialTab && GUILD_TAB_TO_SLUG[initialTab]) ? initialTab : 'tab-welcome';
    switchTab(resolvedTab, { updateUrl: false });
    if (updateUrl && currentGuildId) {
      const slug = GUILD_TAB_TO_SLUG[resolvedTab] || 'welcome';
      updatePanelUrl(`/panel/guild#guild-${currentGuildId}/${slug}`, { push });
    }
    if (!isSameGuild) {
      loadGuildData(currentGuildId);
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  serverChips.forEach((chip) => {
    chip.addEventListener('click', () => selectGuild(chip, { push: true }));
    // 伺服器卡片為 div，補上 Enter／空白鍵觸發，讓鍵盤使用者也能選擇伺服器
    chip.addEventListener('keydown', (e) => {
      if (e.target !== chip) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        chip.click();
      }
    });
  });

  // ---------- 側邊欄分頁無障礙：tablist 語意、aria-selected 同步與方向鍵切換 ----------
  // 各分頁按鈕原有的 click 切換邏輯維持不變；此處監看 .active 類別同步 ARIA 狀態，
  // 並以「漫遊 tabindex」讓 Tab 鍵只停在目前分頁，上下方向鍵／Home／End 於分頁間移動。
  function enhanceSidebarTablist(nav, buttonSelector, targetAttr) {
    if (!nav || typeof nav.querySelectorAll !== 'function' || typeof nav.setAttribute !== 'function') return;
    const buttons = Array.from(nav.querySelectorAll(buttonSelector) || []);
    if (buttons.length === 0) return;
    nav.setAttribute('role', 'tablist');
    nav.setAttribute('aria-orientation', 'vertical');
    nav.querySelectorAll('.sidebar-owner-group, .sidebar-owner-items').forEach((el) => {
      el.setAttribute('role', 'presentation');
    });

    const syncState = () => {
      const hasActive = buttons.some((btn) => btn.classList.contains('active'));
      buttons.forEach((btn, index) => {
        const selected = btn.classList.contains('active');
        btn.setAttribute('aria-selected', selected ? 'true' : 'false');
        btn.setAttribute('tabindex', selected || (!hasActive && index === 0) ? '0' : '-1');
      });
    };

    buttons.forEach((btn) => {
      btn.setAttribute('type', 'button');
      btn.setAttribute('role', 'tab');
      const paneId = btn.getAttribute(targetAttr);
      const pane = paneId ? document.getElementById(paneId) : null;
      if (pane) {
        if (!btn.id) btn.id = `${paneId}-tab`;
        btn.setAttribute('aria-controls', paneId);
        pane.setAttribute('role', 'tabpanel');
        pane.setAttribute('aria-labelledby', btn.id);
      }
      btn.addEventListener('keydown', (e) => {
        const index = buttons.indexOf(btn);
        let next = null;
        if (e.key === 'ArrowDown' || e.key === 'ArrowRight') next = buttons[(index + 1) % buttons.length];
        else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') next = buttons[(index - 1 + buttons.length) % buttons.length];
        else if (e.key === 'Home') next = buttons[0];
        else if (e.key === 'End') next = buttons[buttons.length - 1];
        if (!next) return;
        e.preventDefault();
        next.focus();
        next.click();
      });
    });

    if (canObserveDom) {
      const observer = new MutationObserver(syncState);
      buttons.forEach((btn) => observer.observe(btn, { attributes: true, attributeFilter: ['class'] }));
    }
    syncState();
  }

  enhanceSidebarTablist(document.getElementById('sidebar-server-nav'), '.nav-tab', 'data-tab');
  enhanceSidebarTablist(document.getElementById('sidebar-personal-nav'), '.personal-subtab-btn', 'data-personal-tab');
  enhanceSidebarTablist(document.getElementById('sidebar-owner-nav'), '.owner-subtab-btn', 'data-subtab');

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
      currentBotProfile = data.bot_profile || null;

      // 1. 填入下拉選單 (歡迎頻道、身分組與管理模組等)
      populateDropdowns(data.welcome, data.music, data.ai, currentManageData);
      populateBotProfile(currentBotProfile || {});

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
    const aiUseContainer = document.getElementById('ai-use-container');
    const aiModelSelect = document.getElementById('select-ai-model');
    const aiCustomWrap = document.getElementById('ai-custom-model-wrap');
    const aiCustomInput = document.getElementById('ai-custom-model-input');
    const aiInstruction = document.getElementById('ai-instruction');
    const aiTemp = document.getElementById('ai-temperature');
    const aiTokens = document.getElementById('ai-max-tokens');

    if (aiEnabled) aiEnabled.checked = aiCfg.is_enabled !== false;
    if (aiUseContainer) aiUseContainer.checked = aiCfg.use_container !== false;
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
        title: '確認清除歡迎設定',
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
        title: '確認清除音樂點歌設定',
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
        use_container: document.getElementById('ai-use-container')?.checked ?? true,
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
        title: '確認重設 AI 設定',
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
              const chkUseContainer = document.getElementById('ai-use-container');
              if (chkUseContainer) chkUseContainer.checked = ai.use_container !== false;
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
      badges.push(`<span class="rule-status-badge active">${uiIcon('dot')}啟用中</span>`);
    } else {
      badges.push(`<span class="rule-status-badge paused">${uiIcon('pause')}已停用</span>`);
    }

    if (msgCfg.log_channel_id) {
      if (msgCfg.channel_exists === false) {
        badges.push(`<span class="rule-status-badge paused">${uiIcon('alert')}頻道不存在</span>`);
      } else if (msgCfg.everyone_visible === false) {
        badges.push(`<span class="rule-scope-badge">${uiIcon('lock')}僅管理員可見</span>`);
      } else if (msgCfg.everyone_visible === true) {
        badges.push(`<span class="rule-scope-badge">${uiIcon('unlock')}一般成員可見</span>`);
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
          title: '確認刪除警告紀錄',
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
        title: '確認停用訊息紀錄',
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
        title: '確認清空成員警告',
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

  // ---------- 伺服器機器人檔案設定 (Bot Profile Settings) ----------
  const BOT_PROFILE_MAX_IMAGE_BYTES = 8 * 1024 * 1024;
  const BOT_PROFILE_ALLOWED_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
  const BOT_PROFILE_COLOR_MODE_IDS = [
    'bot-color-mode-solid',
    'bot-color-mode-gradient',
    'bot-color-mode-neon',
    'bot-color-mode-toon',
    'bot-color-mode-pop',
    'bot-color-mode-glow',
  ];
  const BOT_PROFILE_SINGLE_COLOR_MODES = ['solid', 'neon', 'toon', 'pop', 'glow'];
  const BOT_PROFILE_EFFECT_META = [
    { id: 'solid', elId: 'bot-mode-preview-solid', label: '單色' },
    { id: 'gradient', elId: 'bot-mode-preview-gradient', label: '漸層' },
    { id: 'neon', elId: 'bot-mode-preview-neon', label: '霓虹' },
    { id: 'toon', elId: 'bot-mode-preview-toon', label: '卡通' },
    { id: 'pop', elId: 'bot-mode-preview-pop', label: '立體' },
    { id: 'glow', elId: 'bot-mode-preview-glow', label: '柔光' },
  ];
  const BOT_PROFILE_CJK_SANS_FALLBACK = "'Roboto', 'Noto Sans TC', 'PingFang TC', 'Microsoft JhengHei', sans-serif";
  const BOT_PROFILE_DEFAULT_FONTS = [
    { id: 'default', discord_id: 11, label: '預設字體（gg sans）', css_family: BOT_PROFILE_CJK_SANS_FALLBACK, sample: 'Gg' },
    { id: 'bangers', discord_id: 1, label: 'Bangers', css_family: `'Bangers', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'bio_rhyme', discord_id: 2, label: 'BioRhyme', css_family: `'BioRhyme', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'cherry_bomb', discord_id: 3, label: 'Sakura（Cherry Bomb）', css_family: `'Cherry Bomb One', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'chicle', discord_id: 4, label: 'Jellybean（Chicle）', css_family: `'Chicle', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'compagnon', discord_id: 5, label: 'Compagnon', css_family: `'Courier Prime', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'museo_moderno', discord_id: 6, label: 'Modern（MuseoModerno）', css_family: `'MuseoModerno', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'neo_castel', discord_id: 7, label: 'Medieval（Néo-Castel）', css_family: `'Grenze Gotisch', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'pixelify', discord_id: 8, label: '8Bit（Pixelify Sans）', css_family: `'Pixelify Sans', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'ribes', discord_id: 9, label: 'Ribes', css_family: `'Modak', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'sinistre', discord_id: 10, label: 'Vampyre（Sinistre）', css_family: `'Pirata One', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
    { id: 'zilla_slab', discord_id: 12, label: 'Tempo（Zilla Slab）', css_family: `'Zilla Slab', ${BOT_PROFILE_CJK_SANS_FALLBACK}`, sample: 'Gg' },
  ];

  function applyBotNameFont(text) {
    return String(text ?? '');
  }

  function getBotFontCssFamily(fontId) {
    const fid = String(fontId || 'default').trim().toLowerCase();
    if (!fid || fid === 'default') return '';
    const source = (currentBotProfile && Array.isArray(currentBotProfile.fonts) && currentBotProfile.fonts.length > 0)
      ? currentBotProfile.fonts
      : BOT_PROFILE_DEFAULT_FONTS;
    const found = source.find((f) => String(f.id || '').toLowerCase() === fid)
      || BOT_PROFILE_DEFAULT_FONTS.find((f) => String(f.id || '').toLowerCase() === fid);
    return found ? String(found.css_family || '') : '';
  }

  let botProfileMediaDraft = {
    avatarAction: 'keep',
    avatarData: '',
    avatarUrl: '',
    bannerAction: 'keep',
    bannerData: '',
    bannerUrl: '',
  };
  let lastFocusedBotColorTarget = 'primary';
  let isSavingBotProfile = false;
  let botProfileFontTiles = [];
  let botColorHsv = { h: 199, s: 0.77, v: 0.97 };
  let botProfileColorDraft = {
    single: '#38bdf8',
    gradPrimary: '#38bdf8',
    gradSecondary: '#a855f7',
  };

  function syncActiveInputsToColorDraft() {
    const mode = getSelectedBotColorMode();
    const pEl = document.getElementById('input-bot-profile-primary-hex');
    const sEl = document.getElementById('input-bot-profile-secondary-hex');
    const pHex = normalizeHexColor(pEl ? pEl.value : '');
    const sHex = normalizeHexColor(sEl ? sEl.value : '');
    if (mode === 'gradient') {
      if (pHex) botProfileColorDraft.gradPrimary = pHex;
      if (sHex) botProfileColorDraft.gradSecondary = sHex;
    } else if (BOT_PROFILE_SINGLE_COLOR_MODES.includes(mode)) {
      if (pHex) botProfileColorDraft.single = pHex;
    }
  }

  function normalizeHexColor(raw) {
    const text = String(raw ?? '').trim().replace(/^#/, '');
    if (!text) return '';
    if (!/^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(text)) return null;
    const expanded = text.length === 3
      ? text.split('').map((c) => c + c).join('')
      : text;
    return `#${expanded.toLowerCase()}`;
  }

  function hexToHsv(hex) {
    const norm = normalizeHexColor(hex);
    if (!norm) return null;
    const r = parseInt(norm.slice(1, 3), 16) / 255;
    const g = parseInt(norm.slice(3, 5), 16) / 255;
    const b = parseInt(norm.slice(5, 7), 16) / 255;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    const d = max - min;
    let h = 0;
    const s = max === 0 ? 0 : d / max;
    const v = max;
    if (d !== 0) {
      if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6;
      else if (max === g) h = ((b - r) / d + 2) / 6;
      else h = ((r - g) / d + 4) / 6;
    }
    return { h: h * 360, s, v };
  }

  function hsvToHex(h, s, v) {
    const hue = ((Number(h) % 360) + 360) % 360;
    const sat = Math.max(0, Math.min(1, Number(s)));
    const val = Math.max(0, Math.min(1, Number(v)));
    const c = val * sat;
    const x = c * (1 - Math.abs(((hue / 60) % 2) - 1));
    const m = val - c;
    let rp = 0;
    let gp = 0;
    let bp = 0;
    if (hue < 60) {
      rp = c; gp = x; bp = 0;
    } else if (hue < 120) {
      rp = x; gp = c; bp = 0;
    } else if (hue < 180) {
      rp = 0; gp = c; bp = x;
    } else if (hue < 240) {
      rp = 0; gp = x; bp = c;
    } else if (hue < 300) {
      rp = x; gp = 0; bp = c;
    } else {
      rp = c; gp = 0; bp = x;
    }
    const toHex = (n) => Math.round((n + m) * 255).toString(16).padStart(2, '0');
    return `#${toHex(rp)}${toHex(gp)}${toHex(bp)}`;
  }

  function getSelectedBotColorMode() {
    for (let i = 0; i < BOT_PROFILE_COLOR_MODE_IDS.length; i += 1) {
      const el = document.getElementById(BOT_PROFILE_COLOR_MODE_IDS[i]);
      if (el && el.checked) return String(el.value || 'default');
    }
    return 'default';
  }

  function setSelectedBotColorMode(mode) {
    const targetMode = String(mode || 'default');
    BOT_PROFILE_COLOR_MODE_IDS.forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.checked = (String(el.value) === targetMode);
    });
  }

  function getBotProfileSnapshot() {
    const nickEl = document.getElementById('input-bot-profile-nick');
    const fontEl = document.getElementById('select-bot-profile-font');
    const primaryHexEl = document.getElementById('input-bot-profile-primary-hex');
    const secondaryHexEl = document.getElementById('input-bot-profile-secondary-hex');
    return {
      raw_nickname: nickEl ? String(nickEl.value ?? '') : '',
      name_font: fontEl ? String(fontEl.value || 'default') : 'default',
      color_mode: getSelectedBotColorMode(),
      primary_color: primaryHexEl ? String(primaryHexEl.value ?? '').trim().toLowerCase() : '',
      secondary_color: secondaryHexEl ? String(secondaryHexEl.value ?? '').trim().toLowerCase() : '',
      avatarAction: botProfileMediaDraft.avatarAction,
      avatarData: botProfileMediaDraft.avatarData,
      avatarUrl: botProfileMediaDraft.avatarUrl,
      bannerAction: botProfileMediaDraft.bannerAction,
      bannerData: botProfileMediaDraft.bannerData,
      bannerUrl: botProfileMediaDraft.bannerUrl,
    };
  }

  function isBotProfileDirty() {
    if (!savedFormState.botProfile) return false;
    const current = getBotProfileSnapshot();
    const keys = Object.keys(savedFormState.botProfile);
    for (let i = 0; i < keys.length; i += 1) {
      const k = keys[i];
      if (current[k] !== savedFormState.botProfile[k]) return true;
    }
    return false;
  }

  function applyPreviewColorStyles(el, mode, c1, c2) {
    if (!el) return;
    el.classList.remove('is-gradient', 'is-neon', 'is-toon', 'is-pop', 'is-glow');
    if (mode === 'gradient') {
      el.classList.add('is-gradient');
      el.style.color = '';
      if (el.style && typeof el.style.setProperty === 'function') {
        el.style.setProperty('--bot-preview-c1', c1);
        el.style.setProperty('--bot-preview-c2', c2);
      }
    } else if (mode === 'neon' || mode === 'toon' || mode === 'pop' || mode === 'glow') {
      el.classList.add(`is-${mode}`);
      el.style.color = '';
      if (el.style && typeof el.style.setProperty === 'function') {
        el.style.setProperty('--bot-preview-c1', c1);
        el.style.setProperty('--bot-preview-c2', c2 || c1);
      }
    } else if (mode === 'solid') {
      el.style.color = c1;
    } else {
      el.style.color = '';
    }
  }

  function getActiveBotColorHex() {
    const mode = getSelectedBotColorMode();
    const useSecondary = mode === 'gradient' && lastFocusedBotColorTarget === 'secondary';
    const targetEl = document.getElementById(
      useSecondary ? 'input-bot-profile-secondary-hex' : 'input-bot-profile-primary-hex',
    );
    const fallback = useSecondary ? '#a855f7' : '#38bdf8';
    return normalizeHexColor(targetEl ? targetEl.value : '') || fallback;
  }

  function renderSpectrumControls() {
    const svPad = document.getElementById('bp-color-sv-pad');
    const svCursor = document.getElementById('bp-color-sv-cursor');
    const hueBar = document.getElementById('bp-color-hue-bar');
    const hueThumb = document.getElementById('bp-color-hue-thumb');
    const hueHex = hsvToHex(botColorHsv.h, 1, 1);
    const curHex = hsvToHex(botColorHsv.h, botColorHsv.s, botColorHsv.v);

    if (svPad && svPad.style && typeof svPad.style.setProperty === 'function') {
      svPad.style.setProperty('--bp-hue-color', hueHex);
    }
    if (svCursor && svCursor.style) {
      svCursor.style.left = `${Math.max(0, Math.min(100, botColorHsv.s * 100)).toFixed(2)}%`;
      svCursor.style.top = `${Math.max(0, Math.min(100, (1 - botColorHsv.v) * 100)).toFixed(2)}%`;
      svCursor.style.backgroundColor = curHex;
    }
    if (hueBar) {
      hueBar.setAttribute('aria-valuenow', String(Math.round(botColorHsv.h)));
    }
    if (hueThumb && hueThumb.style) {
      hueThumb.style.left = `${Math.max(0, Math.min(100, (botColorHsv.h / 360) * 100)).toFixed(2)}%`;
    }
  }

  function syncSpectrumFromActiveHex() {
    const hex = getActiveBotColorHex();
    const parsed = hexToHsv(hex);
    if (parsed) {
      botColorHsv = {
        h: parsed.s > 0.001 && parsed.v > 0.001 ? parsed.h : botColorHsv.h,
        s: parsed.s,
        v: parsed.v,
      };
    }
    renderSpectrumControls();
  }

  function syncHsvToActiveHex() {
    const mode = getSelectedBotColorMode();
    const useSecondary = mode === 'gradient' && lastFocusedBotColorTarget === 'secondary';
    const targetEl = document.getElementById(
      useSecondary ? 'input-bot-profile-secondary-hex' : 'input-bot-profile-primary-hex',
    );
    const hex = hsvToHex(botColorHsv.h, botColorHsv.s, botColorHsv.v);
    if (targetEl) {
      targetEl.value = hex;
      targetEl.removeAttribute('aria-invalid');
    }
    syncActiveInputsToColorDraft();
    renderSpectrumControls();
    updateBotProfileNamePreview();
    checkUnsavedChanges();
  }

  function renderGradientStopTabs() {
    const mode = getSelectedBotColorMode();
    const tabsWrap = document.getElementById('bp-gradient-stop-tabs');
    const pBtn = document.getElementById('bp-stop-btn-primary');
    const sBtn = document.getElementById('bp-stop-btn-secondary');
    const pDot = document.getElementById('bp-stop-dot-primary');
    const sDot = document.getElementById('bp-stop-dot-secondary');
    const pHexEl = document.getElementById('input-bot-profile-primary-hex');
    const sHexEl = document.getElementById('input-bot-profile-secondary-hex');

    if (tabsWrap) {
      tabsWrap.hidden = (mode !== 'gradient');
    }
    const isSecondary = mode === 'gradient' && lastFocusedBotColorTarget === 'secondary';
    if (pBtn) {
      pBtn.classList.toggle('is-active', !isSecondary);
      pBtn.setAttribute('aria-pressed', isSecondary ? 'false' : 'true');
    }
    if (sBtn) {
      sBtn.classList.toggle('is-active', isSecondary);
      sBtn.setAttribute('aria-pressed', isSecondary ? 'true' : 'false');
    }
    const c1 = normalizeHexColor(pHexEl ? pHexEl.value : '') || '#38bdf8';
    const c2 = normalizeHexColor(sHexEl ? sHexEl.value : '') || '#a855f7';
    if (pDot) pDot.style.background = c1;
    if (sDot) sDot.style.background = c2;
  }

  function updateBotProfileFontGridState() {
    const fontEl = document.getElementById('select-bot-profile-font');
    const activeFont = fontEl ? String(fontEl.value || 'default') : 'default';

    botProfileFontTiles.forEach((tile) => {
      const selected = tile.id === activeFont;
      tile.btn.classList.toggle('is-selected', selected);
      tile.btn.setAttribute('aria-pressed', selected ? 'true' : 'false');
    });
  }

  function renderBotProfileFontGrid(fontsList) {
    const gridEl = document.getElementById('bot-profile-font-grid');
    if (!gridEl) return;
    const list = Array.isArray(fontsList) && fontsList.length > 0 ? fontsList : BOT_PROFILE_DEFAULT_FONTS;
    gridEl.innerHTML = '';
    botProfileFontTiles = [];

    const frag = document.createDocumentFragment();
    list.forEach((f) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'bp-font-tile';
      btn.setAttribute('data-font-id', f.id);
      btn.setAttribute('aria-pressed', 'false');
      btn.setAttribute('aria-label', f.label || f.id);
      btn.title = f.label || f.id;

      const sampleSpan = document.createElement('span');
      sampleSpan.className = 'bp-font-tile-sample';
      sampleSpan.textContent = f.sample || 'Gg';
      if (sampleSpan.style) {
        sampleSpan.style.fontFamily = f.css_family || '';
      }

      btn.appendChild(sampleSpan);

      btn.addEventListener('click', () => {
        const fontEl = document.getElementById('select-bot-profile-font');
        if (fontEl) fontEl.value = f.id;
        updateBotProfileNamePreview();
        checkUnsavedChanges();
      });

      frag.appendChild(btn);
      botProfileFontTiles.push({ id: f.id, btn, sampleEl: sampleSpan });
    });
    gridEl.appendChild(frag);
    updateBotProfileFontGridState();
  }

  function renderBotProfileStatusBadges(cfg = {}) {
    const container = document.getElementById('bot-profile-status-badges');
    if (!container) return;
    const badges = [];
    if (cfg.bot_in_guild === false) {
      badges.push(`<span class="rr-meta-pill bp-warn-pill">${uiIcon('alert')}機器人尚未加入此伺服器</span>`);
    } else if (cfg.can_change_nick === false) {
      badges.push(`<span class="rr-meta-pill bp-warn-pill">${uiIcon('alert')}缺少「更改暱稱」權限</span>`);
    }
    container.innerHTML = badges.join('');
  }

  function updateBotProfileColorControlsVisibility() {
    const mode = getSelectedBotColorMode();
    const inputsBox = document.getElementById('bot-profile-color-inputs');
    const secGroup = document.getElementById('bot-profile-secondary-color-group');
    if (inputsBox) {
      inputsBox.hidden = (mode === 'default');
    }
    if (secGroup) {
      secGroup.hidden = (mode !== 'gradient');
    }
    if (mode !== 'gradient') {
      lastFocusedBotColorTarget = 'primary';
    }
    renderGradientStopTabs();
    syncSpectrumFromActiveHex();
    renderBotProfileStatusBadges(currentBotProfile || {});
  }

  function updateBotProfileNamePreview() {
    const nickEl = document.getElementById('input-bot-profile-nick');
    const fontEl = document.getElementById('select-bot-profile-font');
    const previewEl = document.getElementById('bot-profile-name-preview-text');
    const chatNameEl = document.getElementById('bot-profile-chat-name');
    const memberNameEl = document.getElementById('bot-profile-member-name');
    const heroHandleEl = document.getElementById('bot-profile-hero-handle');
    const metaEl = document.getElementById('bot-profile-nick-meta');
    const headerColorDot = document.getElementById('bot-profile-color-header-dot');
    const headerColorText = document.getElementById('bot-profile-color-header-text');
    const primaryHexEl = document.getElementById('input-bot-profile-primary-hex');
    const secondaryHexEl = document.getElementById('input-bot-profile-secondary-hex');

    const rawNick = nickEl ? String(nickEl.value ?? '').trim() : '';
    const fontId = fontEl ? String(fontEl.value || 'default') : 'default';
    const fallbackName = (currentBotProfile && currentBotProfile.bot_display_name) || '炙彗JI器人';
    const displayText = rawNick || fallbackName;
    const styledLen = Array.from(rawNick).length;
    const fontFamily = getBotFontCssFamily(fontId);

    if (metaEl) {
      metaEl.textContent = `${styledLen} / 32 字元`;
      metaEl.style.color = styledLen > 32 ? '#f87171' : '';
    }

    if (heroHandleEl) {
      const uname = (currentBotProfile && currentBotProfile.bot_username) || 'JiRobot';
      heroHandleEl.textContent = `@${uname}`;
    }

    const mode = getSelectedBotColorMode();
    const singleHex = botProfileColorDraft.single || '#38bdf8';
    const gradC1 = botProfileColorDraft.gradPrimary || '#38bdf8';
    const gradC2 = botProfileColorDraft.gradSecondary || '#a855f7';
    const c1 = mode === 'gradient'
      ? (normalizeHexColor(primaryHexEl ? primaryHexEl.value : '') || gradC1)
      : (normalizeHexColor(primaryHexEl ? primaryHexEl.value : '') || singleHex);
    const c2 = normalizeHexColor(secondaryHexEl ? secondaryHexEl.value : '') || gradC2;

    [previewEl, chatNameEl, memberNameEl].forEach((el) => {
      if (!el) return;
      el.textContent = displayText;
      if (el.style) el.style.fontFamily = fontFamily;
      applyPreviewColorStyles(el, mode, c1, c2);
    });

    let colorDesc = '預設無色';
    let dotBg = '#94a3b8';
    if (mode === 'gradient') {
      colorDesc = `漸層 ${c1} → ${c2}`;
      dotBg = `linear-gradient(135deg, ${c1}, ${c2})`;
    } else if (BOT_PROFILE_SINGLE_COLOR_MODES.includes(mode)) {
      const meta = BOT_PROFILE_EFFECT_META.find((item) => item.id === mode);
      colorDesc = `${meta ? meta.label : mode} ${c1}`;
      dotBg = c1;
    }

    if (headerColorDot) headerColorDot.style.background = dotBg;
    if (headerColorText) headerColorText.textContent = colorDesc;

    const swatchesWrap = document.getElementById('bot-profile-color-swatches');
    if (swatchesWrap && typeof swatchesWrap.querySelectorAll === 'function') {
      const activeSwatchHex = (mode === 'gradient' && lastFocusedBotColorTarget === 'secondary') ? c2 : c1;
      swatchesWrap.querySelectorAll('.bot-color-swatch').forEach((btn) => {
        const swHex = normalizeHexColor(btn.getAttribute('data-color'));
        const isMatch = (mode !== 'default') && swHex === activeSwatchHex;
        btn.classList.toggle('is-selected', isMatch);
        btn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
      });
    }

    renderGradientStopTabs();
    updateBotProfileFontGridState();
  }

  function updateBotProfileMediaPreviews() {
    const cfg = currentBotProfile || {};
    const heroAvatar = document.getElementById('bot-profile-hero-avatar');
    const chatAvatar = document.getElementById('bot-profile-chat-avatar');
    const memberAvatar = document.getElementById('bot-profile-member-avatar');
    const heroBanner = document.getElementById('bot-profile-hero-banner');
    const bannerWrap = document.getElementById('bot-profile-banner-preview-box');
    const btnResetAv = document.getElementById('btn-reset-bot-avatar');
    const btnResetBn = document.getElementById('btn-reset-bot-banner');

    const fallbackAvatar = cfg.default_avatar_url || '/static/logo.png';
    let resolvedAvatarSrc = cfg.effective_avatar_url || fallbackAvatar;
    if (botProfileMediaDraft.avatarAction === 'set') {
      resolvedAvatarSrc = botProfileMediaDraft.avatarData || fallbackAvatar;
    } else if (botProfileMediaDraft.avatarAction === 'reset') {
      resolvedAvatarSrc = fallbackAvatar;
    }

    [heroAvatar, chatAvatar, memberAvatar].forEach((imgEl) => {
      if (imgEl) imgEl.src = resolvedAvatarSrc;
    });

    if (btnResetAv) {
      const showAvatarReset = botProfileMediaDraft.avatarAction === 'set'
        || (botProfileMediaDraft.avatarAction === 'keep' && Boolean(cfg.has_custom_avatar));
      btnResetAv.hidden = !showAvatarReset;
    }

    let bannerSrc = '';
    if (botProfileMediaDraft.bannerAction === 'set') {
      bannerSrc = botProfileMediaDraft.bannerData || '';
    } else if (botProfileMediaDraft.bannerAction === 'reset') {
      bannerSrc = cfg.default_banner_url || '';
    } else {
      bannerSrc = cfg.effective_banner_url || cfg.default_banner_url || '';
    }

    if (heroBanner) {
      if (bannerSrc) {
        heroBanner.src = bannerSrc;
        heroBanner.hidden = false;
      } else {
        heroBanner.src = '';
        heroBanner.hidden = true;
      }
    }
    if (bannerWrap && bannerWrap.style) {
      bannerWrap.style.background = (!bannerSrc && cfg.default_banner_color) ? cfg.default_banner_color : '';
    }

    if (btnResetBn) {
      const showBannerReset = botProfileMediaDraft.bannerAction === 'set'
        || (botProfileMediaDraft.bannerAction === 'keep' && Boolean(cfg.has_custom_banner));
      btnResetBn.hidden = !showBannerReset;
    }
  }

  function applyBotProfileSnapshot(snapshot) {
    if (!snapshot) return;
    const nickEl = document.getElementById('input-bot-profile-nick');
    const fontEl = document.getElementById('select-bot-profile-font');
    const primaryHexEl = document.getElementById('input-bot-profile-primary-hex');
    const secondaryHexEl = document.getElementById('input-bot-profile-secondary-hex');
    const avatarFileEl = document.getElementById('input-bot-profile-avatar-file');
    const bannerFileEl = document.getElementById('input-bot-profile-banner-file');

    if (nickEl) {
      nickEl.value = snapshot.raw_nickname || '';
      nickEl.removeAttribute('aria-invalid');
    }
    if (fontEl) fontEl.value = snapshot.name_font || 'default';
    setSelectedBotColorMode(snapshot.color_mode || 'default');

    const snapMode = snapshot.color_mode || 'default';
    const snapPrimary = normalizeHexColor(snapshot.primary_color) || '';
    const snapSecondary = normalizeHexColor(snapshot.secondary_color) || '';
    botProfileColorDraft = {
      single: (BOT_PROFILE_SINGLE_COLOR_MODES.includes(snapMode) && snapPrimary) ? snapPrimary : '#38bdf8',
      gradPrimary: (snapMode === 'gradient' && snapPrimary) ? snapPrimary : '#38bdf8',
      gradSecondary: (snapMode === 'gradient' && snapSecondary) ? snapSecondary : '#a855f7',
    };

    if (primaryHexEl) {
      primaryHexEl.value = snapshot.primary_color || '';
      primaryHexEl.removeAttribute('aria-invalid');
    }
    if (secondaryHexEl) {
      secondaryHexEl.value = snapshot.secondary_color || '';
      secondaryHexEl.removeAttribute('aria-invalid');
    }

    botProfileMediaDraft = {
      avatarAction: snapshot.avatarAction || 'keep',
      avatarData: snapshot.avatarData || '',
      avatarUrl: '',
      bannerAction: snapshot.bannerAction || 'keep',
      bannerData: snapshot.bannerData || '',
      bannerUrl: '',
    };
    if (avatarFileEl) avatarFileEl.value = '';
    if (bannerFileEl) bannerFileEl.value = '';

    lastFocusedBotColorTarget = 'primary';
    updateBotProfileColorControlsVisibility();
    updateBotProfileNamePreview();
    updateBotProfileMediaPreviews();
  }

  function populateBotProfile(profileCfg = {}) {
    currentBotProfile = profileCfg || {};
    const fontEl = document.getElementById('select-bot-profile-font');
    const fontsList = Array.isArray(currentBotProfile.fonts) && currentBotProfile.fonts.length > 0
      ? currentBotProfile.fonts
      : BOT_PROFILE_DEFAULT_FONTS;

    if (fontEl) {
      fontEl.innerHTML = '';
      const frag = document.createDocumentFragment();
      fontsList.forEach((f) => {
        const opt = document.createElement('option');
        opt.value = f.id;
        opt.textContent = f.label || f.id;
        frag.appendChild(opt);
      });
      fontEl.appendChild(frag);
    }

    renderBotProfileFontGrid(fontsList);

    const colorMode = String(currentBotProfile.color_mode || 'default');

    const initialSnapshot = {
      raw_nickname: String(currentBotProfile.raw_nickname || ''),
      name_font: String(currentBotProfile.name_font || 'default'),
      color_mode: colorMode,
      primary_color: String(currentBotProfile.primary_color || '').trim().toLowerCase(),
      secondary_color: String(currentBotProfile.secondary_color || '').trim().toLowerCase(),
      avatarAction: 'keep',
      avatarData: '',
      avatarUrl: '',
      bannerAction: 'keep',
      bannerData: '',
      bannerUrl: '',
    };
    applyBotProfileSnapshot(initialSnapshot);
    savedFormState.botProfile = getBotProfileSnapshot();
    checkUnsavedChanges();
  }

  const formBotProfile = document.getElementById('form-bot-profile');
  const inputBotNick = document.getElementById('input-bot-profile-nick');
  const selectBotFont = document.getElementById('select-bot-profile-font');
  const inputBotPrimaryHex = document.getElementById('input-bot-profile-primary-hex');
  const inputBotSecondaryHex = document.getElementById('input-bot-profile-secondary-hex');
  const stopBtnPrimary = document.getElementById('bp-stop-btn-primary');
  const stopBtnSecondary = document.getElementById('bp-stop-btn-secondary');
  const svPadEl = document.getElementById('bp-color-sv-pad');
  const hueBarEl = document.getElementById('bp-color-hue-bar');
  const btnBotColorEyedropper = document.getElementById('btn-bot-color-eyedropper');
  const inputBotAvatarFile = document.getElementById('input-bot-profile-avatar-file');
  const btnResetBotAvatar = document.getElementById('btn-reset-bot-avatar');
  const inputBotBannerFile = document.getElementById('input-bot-profile-banner-file');
  const btnResetBotBanner = document.getElementById('btn-reset-bot-banner');
  const btnResetBotProfile = document.getElementById('btn-reset-bot-profile');
  const avatarDropzoneEl = document.getElementById('bot-profile-avatar-dropzone');
  const bannerDropzoneEl = document.getElementById('bot-profile-banner-preview-box');

  if (inputBotNick) {
    inputBotNick.addEventListener('input', () => {
      inputBotNick.removeAttribute('aria-invalid');
      updateBotProfileNamePreview();
      checkUnsavedChanges();
    });
  }

  if (selectBotFont) {
    selectBotFont.addEventListener('change', () => {
      updateBotProfileNamePreview();
      checkUnsavedChanges();
    });
  }

  BOT_PROFILE_COLOR_MODE_IDS.forEach((id) => {
    const radioEl = document.getElementById(id);
    if (!radioEl) return;
    radioEl.addEventListener('change', () => {
      if (radioEl.value === 'gradient') {
        if (inputBotPrimaryHex) {
          inputBotPrimaryHex.value = botProfileColorDraft.gradPrimary || '#38bdf8';
          inputBotPrimaryHex.removeAttribute('aria-invalid');
        }
        if (inputBotSecondaryHex) {
          inputBotSecondaryHex.value = botProfileColorDraft.gradSecondary || '#a855f7';
          inputBotSecondaryHex.removeAttribute('aria-invalid');
        }
      } else if (BOT_PROFILE_SINGLE_COLOR_MODES.includes(radioEl.value) && inputBotPrimaryHex) {
        inputBotPrimaryHex.value = botProfileColorDraft.single || '#38bdf8';
        inputBotPrimaryHex.removeAttribute('aria-invalid');
      }
      updateBotProfileColorControlsVisibility();
      updateBotProfileNamePreview();
      checkUnsavedChanges();
    });
  });

  [
    { el: stopBtnPrimary, target: 'primary' },
    { el: stopBtnSecondary, target: 'secondary' },
  ].forEach(({ el, target }) => {
    if (!el) return;
    el.addEventListener('click', () => {
      lastFocusedBotColorTarget = target;
      renderGradientStopTabs();
      syncSpectrumFromActiveHex();
      updateBotProfileNamePreview();
    });
  });

  function bindBotHexInput(hexEl, targetName) {
    if (!hexEl) return;
    hexEl.addEventListener('focus', () => {
      lastFocusedBotColorTarget = targetName;
      renderGradientStopTabs();
      syncSpectrumFromActiveHex();
      updateBotProfileNamePreview();
    });
    hexEl.addEventListener('input', () => {
      hexEl.removeAttribute('aria-invalid');
      const normalized = normalizeHexColor(hexEl.value);
      if (normalized) {
        syncActiveInputsToColorDraft();
        syncSpectrumFromActiveHex();
      }
      updateBotProfileNamePreview();
      checkUnsavedChanges();
    });
    hexEl.addEventListener('blur', () => {
      const raw = String(hexEl.value || '').trim();
      if (!raw) return;
      const normalized = normalizeHexColor(raw);
      if (!normalized) {
        hexEl.setAttribute('aria-invalid', 'true');
      } else {
        hexEl.value = normalized;
        hexEl.removeAttribute('aria-invalid');
        syncActiveInputsToColorDraft();
        syncSpectrumFromActiveHex();
        updateBotProfileNamePreview();
      }
    });
  }

  bindBotHexInput(inputBotPrimaryHex, 'primary');
  bindBotHexInput(inputBotSecondaryHex, 'secondary');

  if (svPadEl) {
    let draggingSv = false;
    const applySvClient = (clientX, clientY) => {
      if (typeof svPadEl.getBoundingClientRect !== 'function') return;
      const rect = svPadEl.getBoundingClientRect();
      if (!rect || !rect.width || !rect.height) return;
      botColorHsv.s = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      botColorHsv.v = Math.max(0, Math.min(1, 1 - (clientY - rect.top) / rect.height));
      syncHsvToActiveHex();
    };
    svPadEl.addEventListener('pointerdown', (e) => {
      draggingSv = true;
      if (typeof svPadEl.setPointerCapture === 'function' && e && e.pointerId !== undefined) {
        try {
          svPadEl.setPointerCapture(e.pointerId);
        } catch (_err) {
          // 忽略部分模擬環境不支援 pointerId 的例外
        }
      }
      applySvClient(e.clientX, e.clientY);
    });
    svPadEl.addEventListener('pointermove', (e) => {
      if (!draggingSv) return;
      applySvClient(e.clientX, e.clientY);
    });
    svPadEl.addEventListener('pointerup', () => {
      draggingSv = false;
    });
    svPadEl.addEventListener('pointercancel', () => {
      draggingSv = false;
    });
  }

  if (hueBarEl) {
    let draggingHue = false;
    const applyHueClient = (clientX) => {
      if (typeof hueBarEl.getBoundingClientRect !== 'function') return;
      const rect = hueBarEl.getBoundingClientRect();
      if (!rect || !rect.width) return;
      const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
      botColorHsv.h = Math.round(ratio * 359);
      syncHsvToActiveHex();
    };
    hueBarEl.addEventListener('pointerdown', (e) => {
      draggingHue = true;
      if (typeof hueBarEl.setPointerCapture === 'function' && e && e.pointerId !== undefined) {
        try {
          hueBarEl.setPointerCapture(e.pointerId);
        } catch (_err) {
          // 忽略部分模擬環境不支援 pointerId 的例外
        }
      }
      applyHueClient(e.clientX);
    });
    hueBarEl.addEventListener('pointermove', (e) => {
      if (!draggingHue) return;
      applyHueClient(e.clientX);
    });
    hueBarEl.addEventListener('pointerup', () => {
      draggingHue = false;
    });
    hueBarEl.addEventListener('pointercancel', () => {
      draggingHue = false;
    });
    hueBarEl.addEventListener('keydown', (e) => {
      const step = e.shiftKey ? 15 : 5;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
        e.preventDefault();
        botColorHsv.h = (botColorHsv.h - step + 360) % 360;
        syncHsvToActiveHex();
      } else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
        e.preventDefault();
        botColorHsv.h = (botColorHsv.h + step) % 360;
        syncHsvToActiveHex();
      }
    });
  }

  if (btnBotColorEyedropper) {
    let isPickingBotColor = false;
    btnBotColorEyedropper.addEventListener('click', async () => {
      if (isPickingBotColor) return;
      if (typeof window === 'undefined' || typeof window.EyeDropper !== 'function') {
        showToast('目前瀏覽器不支援頁面取色器，請使用 Chrome 或 Edge 桌面版（需 HTTPS 連線）', 'warning');
        return;
      }
      isPickingBotColor = true;
      btnBotColorEyedropper.disabled = true;
      btnBotColorEyedropper.classList.add('is-picking');
      try {
        const eyeDropper = new window.EyeDropper();
        const picked = await eyeDropper.open();
        const hex = normalizeHexColor(picked && picked.sRGBHex);
        if (hex) {
          const useSecondary = (getSelectedBotColorMode() === 'gradient' && lastFocusedBotColorTarget === 'secondary');
          const targetHex = useSecondary ? inputBotSecondaryHex : inputBotPrimaryHex;
          if (targetHex) {
            targetHex.value = hex;
            targetHex.removeAttribute('aria-invalid');
          }
          syncActiveInputsToColorDraft();
          syncSpectrumFromActiveHex();
          updateBotProfileNamePreview();
          checkUnsavedChanges();
        }
      } catch (err) {
        if (!err || err.name !== 'AbortError') {
          showToast('無法開啟頁面取色器，請確認瀏覽器權限或安全連線狀態', 'error');
        }
      } finally {
        isPickingBotColor = false;
        btnBotColorEyedropper.disabled = false;
        btnBotColorEyedropper.classList.remove('is-picking');
      }
    });
  }

  const botColorSwatchesWrap = document.getElementById('bot-profile-color-swatches');
  if (botColorSwatchesWrap && typeof botColorSwatchesWrap.querySelectorAll === 'function') {
    botColorSwatchesWrap.querySelectorAll('.bot-color-swatch').forEach((btn) => {
      btn.addEventListener('click', () => {
        const hex = normalizeHexColor(btn.getAttribute('data-color'));
        if (!hex) return;
        const useSecondary = (getSelectedBotColorMode() === 'gradient' && lastFocusedBotColorTarget === 'secondary');
        const targetHex = useSecondary ? inputBotSecondaryHex : inputBotPrimaryHex;
        if (targetHex) {
          targetHex.value = hex;
          targetHex.removeAttribute('aria-invalid');
        }
        syncActiveInputsToColorDraft();
        syncSpectrumFromActiveHex();
        updateBotProfileNamePreview();
        checkUnsavedChanges();
      });
    });
  }

  function bindBotMediaUpload(fileEl, dropzoneEl, kind) {
    function handleSelectedFile(file) {
      if (!file) return;
      if (!BOT_PROFILE_ALLOWED_IMAGE_TYPES.includes(file.type)) {
        showToast('僅支援 PNG、JPEG、GIF 或 WEBP 圖片檔案', 'error');
        if (fileEl) fileEl.value = '';
        return;
      }
      if (file.size > BOT_PROFILE_MAX_IMAGE_BYTES) {
        showToast('圖片檔案大小不可超過 8 MB', 'error');
        if (fileEl) fileEl.value = '';
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const dataUri = typeof reader.result === 'string' ? reader.result : '';
        if (!dataUri) return;
        if (kind === 'avatar') {
          botProfileMediaDraft.avatarAction = 'set';
          botProfileMediaDraft.avatarData = dataUri;
          botProfileMediaDraft.avatarUrl = '';
        } else {
          botProfileMediaDraft.bannerAction = 'set';
          botProfileMediaDraft.bannerData = dataUri;
          botProfileMediaDraft.bannerUrl = '';
        }
        updateBotProfileMediaPreviews();
        checkUnsavedChanges();
      };
      reader.readAsDataURL(file);
    }

    if (fileEl) {
      fileEl.addEventListener('change', () => {
        handleSelectedFile(fileEl.files && fileEl.files[0]);
      });
    }

    if (dropzoneEl) {
      const resetBtnId = kind === 'avatar' ? 'btn-reset-bot-avatar' : 'btn-reset-bot-banner';
      dropzoneEl.addEventListener('click', (e) => {
        const target = e && e.target;
        if (target && typeof target.closest === 'function' && target.closest(`#${resetBtnId}`)) {
          return;
        }
        if (fileEl && typeof fileEl.click === 'function') {
          fileEl.click();
        }
      });
      dropzoneEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          const target = e && e.target;
          if (target && target !== dropzoneEl) return;
          e.preventDefault();
          if (fileEl && typeof fileEl.click === 'function') {
            fileEl.click();
          }
        }
      });
      dropzoneEl.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropzoneEl.classList.add('is-dragover');
      });
      dropzoneEl.addEventListener('dragleave', () => {
        dropzoneEl.classList.remove('is-dragover');
      });
      dropzoneEl.addEventListener('drop', (e) => {
        e.preventDefault();
        dropzoneEl.classList.remove('is-dragover');
        const dtFiles = e.dataTransfer && e.dataTransfer.files;
        if (dtFiles && dtFiles.length > 0) {
          handleSelectedFile(dtFiles[0]);
        }
      });
    }
  }

  bindBotMediaUpload(inputBotAvatarFile, avatarDropzoneEl, 'avatar');
  bindBotMediaUpload(inputBotBannerFile, bannerDropzoneEl, 'banner');

  if (btnResetBotAvatar) {
    btnResetBotAvatar.addEventListener('click', (e) => {
      if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
      if (inputBotAvatarFile) inputBotAvatarFile.value = '';
      botProfileMediaDraft.avatarAction = 'reset';
      botProfileMediaDraft.avatarData = '';
      botProfileMediaDraft.avatarUrl = '';
      updateBotProfileMediaPreviews();
      checkUnsavedChanges();
    });
  }

  if (btnResetBotBanner) {
    btnResetBotBanner.addEventListener('click', (e) => {
      if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
      if (inputBotBannerFile) inputBotBannerFile.value = '';
      botProfileMediaDraft.bannerAction = 'reset';
      botProfileMediaDraft.bannerData = '';
      botProfileMediaDraft.bannerUrl = '';
      updateBotProfileMediaPreviews();
      checkUnsavedChanges();
    });
  }

  [inputBotNick, inputBotPrimaryHex, inputBotSecondaryHex].forEach((inp) => {
    if (inp && formBotProfile) {
      bindImeSafeEnterSubmit(inp, formBotProfile, () => !isSavingBotProfile);
    }
  });

  if (formBotProfile) {
    formBotProfile.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!currentGuildId || isSavingBotProfile) return;

      const rawNickname = inputBotNick ? String(inputBotNick.value || '').trim() : '';
      const nameFont = selectBotFont ? String(selectBotFont.value || 'default') : 'default';

      if (Array.from(rawNickname).length > 32) {
        if (inputBotNick) {
          inputBotNick.setAttribute('aria-invalid', 'true');
          inputBotNick.focus();
        }
        showToast('暱稱長度不可超過 32 個字元', 'error');
        return;
      }

      const colorMode = getSelectedBotColorMode();
      let primaryHex = '';
      let secondaryHex = '';
      if (colorMode !== 'default') {
        const parsedPrimary = normalizeHexColor(inputBotPrimaryHex ? inputBotPrimaryHex.value : '');
        if (!parsedPrimary) {
          if (inputBotPrimaryHex) {
            inputBotPrimaryHex.setAttribute('aria-invalid', 'true');
            inputBotPrimaryHex.focus();
          }
          showToast('請輸入有效的 6 碼 Hex 主要色碼（例如 #38bdf8）', 'error');
          return;
        }
        primaryHex = parsedPrimary;
      }
      if (colorMode === 'gradient') {
        const parsedSecondary = normalizeHexColor(inputBotSecondaryHex ? inputBotSecondaryHex.value : '');
        if (!parsedSecondary) {
          if (inputBotSecondaryHex) {
            inputBotSecondaryHex.setAttribute('aria-invalid', 'true');
            inputBotSecondaryHex.focus();
          }
          showToast('請輸入有效的 6 碼 Hex 次要色碼（例如 #a855f7）', 'error');
          return;
        }
        secondaryHex = parsedSecondary;
      }

      const saveBtn = document.getElementById('btn-save-bot-profile');
      isSavingBotProfile = true;
      if (saveBtn) {
        saveBtn.disabled = true;
        saveBtn.setAttribute('aria-busy', 'true');
      }
      const loadingToast = showToast('正在同步機器人檔案至 Discord...', 'info', {
        persistent: true,
        loading: true,
        silentAria: true,
      });

      const payload = {
        action: 'save',
        raw_nickname: rawNickname,
        name_font: nameFont,
        color_mode: colorMode,
        primary_color: primaryHex,
        secondary_color: secondaryHex,
        avatar_action: botProfileMediaDraft.avatarAction,
        avatar_data: botProfileMediaDraft.avatarAction === 'set' ? botProfileMediaDraft.avatarData : '',
        avatar_url: '',
        banner_action: botProfileMediaDraft.bannerAction,
        banner_data: botProfileMediaDraft.bannerAction === 'set' ? botProfileMediaDraft.bannerData : '',
        banner_url: '',
      };

      try {
        const res = await fetch(`/api/panel/guild/${currentGuildId}/bot-profile`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (loadingToast) loadingToast.dismiss(true);

        if (res.ok && data.status === 'ok') {
          if (data.bot_profile) {
            populateBotProfile(data.bot_profile);
          } else {
            savedFormState.botProfile = getBotProfileSnapshot();
            checkUnsavedChanges();
          }
          showToast(data.message || '機器人伺服器檔案已成功儲存！', 'success');
          if (data.warning) {
            showToast(data.warning, 'warning');
          }
        } else {
          showToast(data.message || '儲存機器人檔案失敗', 'error');
        }
      } catch (err) {
        if (loadingToast) loadingToast.dismiss(true);
        showToast('儲存請求發生網路錯誤', 'error');
      } finally {
        if (loadingToast) loadingToast.dismiss(true);
        isSavingBotProfile = false;
        if (saveBtn) {
          saveBtn.disabled = false;
          saveBtn.removeAttribute('aria-busy');
        }
      }
    });
  }

  if (btnResetBotProfile) {
    btnResetBotProfile.addEventListener('click', () => {
      if (!currentGuildId) return;
      showConfirmModal({
        title: '確認重設機器人檔案',
        message: '確定要重設機器人在本伺服器的暱稱、字體、名稱顏色、伺服器頭像與橫幅嗎？此操作將立即同步至 Discord。',
        confirmText: '確認重設',
        cancelText: '取消',
        variant: 'danger',
        onConfirm: async () => {
          const loadingToast = showToast('正在重設機器人伺服器檔案...', 'info', {
            persistent: true,
            loading: true,
            silentAria: true,
          });
          try {
            const res = await fetch(`/api/panel/guild/${currentGuildId}/bot-profile`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ action: 'reset' }),
            });
            const data = await res.json();
            if (loadingToast) loadingToast.dismiss(true);

            if (res.ok && data.status === 'ok') {
              if (data.bot_profile) {
                populateBotProfile(data.bot_profile);
              }
              showToast(data.message || '已重設機器人伺服器檔案！', 'success');
              if (data.warning) {
                showToast(data.warning, 'warning');
              }
            } else {
              showToast(data.message || '重設失敗', 'error');
            }
          } catch (err) {
            if (loadingToast) loadingToast.dismiss(true);
            showToast('重設請求發生網路錯誤', 'error');
          } finally {
            if (loadingToast) loadingToast.dismiss(true);
          }
        },
      });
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
        ? `<button type="button" class="btn-remove-reply-block" data-idx="${idx}">${uiIcon('x')}移除</button>`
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
          title: '確認移除回覆區塊',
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
        ? `<span class="rule-status-badge paused">${uiIcon('pause')}已暫停</span>`
        : `<span class="rule-status-badge active">${uiIcon('dot')}啟用中</span>`;

      card.innerHTML = `
        <div class="rule-card-header">
          <div class="rule-card-title-group">
            <span class="rule-title">${escapeHtml(r.name || '未命名規則')}</span>
            ${statusBadge}
            <span class="rule-scope-badge">${uiIcon('pin')}${escapeHtml(channelName)}</span>
          </div>
          <div class="rule-actions-row">
            <button class="btn-icon-action btn-edit-rule" data-id="${r.id}" type="button">${uiIcon('pencil')}編輯</button>
            <button class="btn-icon-action btn-toggle-rule" data-id="${r.id}" type="button">${r.is_paused ? `${uiIcon('play')}啟用` : `${uiIcon('pause')}暫停`}</button>
            <button class="btn-icon-action delete btn-del-rule" data-id="${r.id}" type="button">${uiIcon('trash')}刪除</button>
          </div>
        </div>
        <div class="rule-card-body">
          <div class="rule-section-block">
            <span class="rule-section-label">${uiIcon('key')}觸發關鍵字（符合任一即觸發）</span>
            <div class="rule-keywords-row">
              ${keywordsHtml}
            </div>
          </div>
          <div class="rule-section-block">
            <span class="rule-section-label">${uiIcon('message')}自動回覆內容${repliesList.length > 1 ? `（共 ${repliesList.length} 則隨機回覆）` : ''}</span>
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
      title: '確認刪除自動回覆規則',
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
              <span class="rr-pair-arrow">${uiIcon('arrow-right')}</span>
              <span class="rr-role-badge" style="color: ${roleColor};">
                <span class="rr-role-dot" style="background: ${roleColor};"></span>
                <span class="rr-role-text">@ ${escapeHtml(roleName)}</span>
              </span>
            </div>
          `;
        })
        .join('');

      const strictBadge = msg.strict
        ? `<span class="rr-meta-pill strict-on">${uiIcon('shield')}僅限有效表符：開啟</span>`
        : `<span class="rr-meta-pill strict-off">${uiIcon('unlock')}僅限有效表符：關閉</span>`;

      const jumpLinkHtml = jumpUrl
        ? `<a href="${jumpUrl}" target="_blank" rel="noopener noreferrer" class="rr-meta-pill" style="text-decoration: none; color: #93c5fd;">${uiIcon('link')}前往訊息</a>`
        : '';

      card.innerHTML = `
        <div class="rr-card-header">
          <div class="rr-meta-group">
            <span class="rr-meta-pill">${uiIcon('megaphone')}<strong>${escapeHtml(channelLabel)}</strong></span>
            <span class="rr-meta-pill">${uiIcon('mail')}訊息 ID：<code>${escapeHtml(msgId)}</code></span>
            ${strictBadge}
            ${jumpLinkHtml}
          </div>
          <div class="rr-actions-row">
            <button class="btn-icon-action btn-edit-rr" data-msg-id="${escapeHtml(msgId)}" type="button">${uiIcon('pencil')}編輯配置</button>
            <button class="btn-icon-action btn-toggle-rr-strict" data-msg-id="${escapeHtml(msgId)}" type="button">${msg.strict ? `${uiIcon('unlock')}關閉限制` : `${uiIcon('shield')}開啟限制`}</button>
            <button class="btn-icon-action delete btn-del-rr" data-msg-id="${escapeHtml(msgId)}" type="button">${uiIcon('trash')}刪除訊息</button>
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
        <span class="rr-pair-arrow">${uiIcon('arrow-right')}</span>
        <div class="rr-editor-role-select">
          <select class="form-control rr-draft-role-select" data-idx="${idx}">
            ${fallbackOption}
            ${roleOptionsHtml}
          </select>
        </div>
        <button type="button" class="btn-icon-action danger delete btn-rr-remove-pair" data-idx="${idx}">${uiIcon('x')}移除</button>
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
          title: '確認移除表符身分組配對',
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

    if (modalRrTitle) modalRrTitle.textContent = '新增表符身分組訊息';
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

    if (modalRrTitle) modalRrTitle.textContent = '編輯表符身分組配置';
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
        <span class="rr-meta-pill">${uiIcon('megaphone')}頻道：<strong>${escapeHtml(channelLabel)}</strong></span>
        <span class="rr-meta-pill">${uiIcon('mail')}訊息 ID：<code>${escapeHtml(String(msg.message_id))}</code></span>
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
      title: '確認刪除表符身分組訊息',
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
  // 擁有者專區邏輯 (嚴格後台保護，只有 is_owner 為 True 時運作)
  // ============================================================================

  // 擁有者子分頁切換
  const ownerSubtabBtns = document.querySelectorAll('.owner-subtab-btn');

  ownerSubtabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetSub = btn.getAttribute('data-subtab');
      activateOwnerSubtab(targetSub, { updateUrl: true, push: false });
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
      const formBotProfileEl = document.getElementById('form-bot-profile');
      if (formBotProfileEl && isBotProfileDirty()) {
        submitFormSafely(formBotProfileEl);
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
        if (savedFormState.botProfile) {
          applyBotProfileSnapshot(savedFormState.botProfile);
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
    if (reloadOutput) reloadOutput.textContent = `正在重載模組 [${modName}] 並同步指令樹...`;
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
          reloadOutput.textContent = `${stripStatusEmoji(data.message)}\n指令同步狀態：${data.sync_summary}`;
        }
      } else {
        showToast(data.message || '重載失敗', 'error');
        if (reloadOutput) reloadOutput.textContent = `失敗：${stripStatusEmoji(data.message || '重載失敗')}`;
      }
    } catch (err) {
      showToast('重載模組時發生連線錯誤', 'error');
      if (reloadOutput) reloadOutput.textContent = `例外錯誤：${err.message}`;
    }
  }

  if (btnReloadAllCogs) btnReloadAllCogs.addEventListener('click', () => reloadModule('all'));

  if (btnSyncAllCommands) {
    btnSyncAllCommands.addEventListener('click', async () => {
      if (reloadOutput) reloadOutput.textContent = '正在強制向 Discord 官方重新同步指令樹...';
      try {
        const res = await fetch('/api/panel/owner/sync-commands', { method: 'POST' });
        const data = await res.json();
        if (res.ok) {
          showToast(data.message);
          if (reloadOutput) reloadOutput.textContent = stripStatusEmoji(data.message);
        } else {
          showToast(data.message || '同步失敗', 'error');
          if (reloadOutput) reloadOutput.textContent = `失敗：${stripStatusEmoji(data.message || '同步失敗')}`;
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
    { value: 'playing', label: '正在玩 (Playing)' },
    { value: 'listening', label: '正在聽 (Listening)' },
    { value: 'watching', label: '正在觀看 (Watching)' },
    { value: 'competing', label: '競爭中 (Competing)' },
    { value: 'custom', label: '自訂狀態 (Custom)' },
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
    dragHandle.innerHTML = uiIcon('grip');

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
    upBtn.innerHTML = uiIcon('arrow-up');
    upBtn.setAttribute('aria-label', '上移一位');
    upBtn.setAttribute('data-idx', String(index));
    upBtn.disabled = index === 0;

    const downBtn = document.createElement('button');
    downBtn.type = 'button';
    downBtn.className = 'btn-icon-action btn-status-item-down';
    downBtn.title = '下移一位';
    downBtn.innerHTML = uiIcon('arrow-down');
    downBtn.setAttribute('aria-label', '下移一位');
    downBtn.setAttribute('data-idx', String(index));
    downBtn.disabled = index >= totalCount - 1;

    const moveBtn = document.createElement('button');
    moveBtn.type = 'button';
    moveBtn.className = 'btn-icon-action btn-status-item-move';
    moveBtn.title = '輸入目標編號移動位置';
    moveBtn.innerHTML = `${uiIcon('sort')}排序`;
    moveBtn.setAttribute('data-idx', String(index));
    moveBtn.disabled = totalCount <= 1;

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn-icon-action danger delete btn-remove-status-item';
    removeBtn.title = '刪除此狀態訊息';
    removeBtn.innerHTML = uiIcon('trash');
    removeBtn.setAttribute('aria-label', '刪除此狀態訊息');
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
        title: '確認刪除狀態訊息',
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
        title: '確認重設狀態訊息輪替',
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
    // 僅 null／undefined 視為空字串，數字 0 等假值仍須正常顯示
    if (str === null || str === undefined) return '';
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
  // 6. 個人主頁授權與申請審核 (讀取、發放、撤銷、快捷授權、搜尋與 UTC+8 時間)
  // ============================================================================

  let cachedProfilePermissions = [];
  let cachedProfileApplications = [];
  let cachedBlockedUsers = [];
  let activeAppStatusFilter = 'all';
  const AUTH_LIST_PAGE_SIZE = 10;
  let permissionsCurrentPage = 1;
  let applicationsCurrentPage = 1;
  let activeAuthDetailContext = null;
  let lastAuthDetailTrigger = null;

  /**
   * 計算受控數量的分頁頁碼序列（最多 7 個槽位，超出以 ellipsis 省略）。
   * 確保頁面數量多時不溢位、不產生滾動條。
   */
  function buildPaginationItems(currentPage, totalPages) {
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

  function createSharedPaginationButton({ label, className, disabled = false, active = false, targetPage = null, action = null, title = '', onSelectPage }) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `${className}${active ? ' active' : ''}`;
    btn.textContent = label;
    btn.disabled = Boolean(disabled);
    if (title) btn.title = title;
    if (action) btn.setAttribute('data-page-action', action);
    if (targetPage !== null) btn.setAttribute('data-page', String(targetPage));
    if (active) btn.setAttribute('aria-current', 'page');

    if (!disabled && targetPage !== null && typeof onSelectPage === 'function') {
      btn.addEventListener('click', () => {
        onSelectPage(targetPage);
      });
    }
    return btn;
  }

  function renderPaginationBar(paginationEl, { currentPage, totalItems, totalPages, onPageChange }) {
    if (!paginationEl) return;

    paginationEl.innerHTML = '';
    if (totalItems <= 0) {
      paginationEl.hidden = true;
      return;
    }

    paginationEl.hidden = false;
    const isFirst = currentPage <= 1;
    const isLast = currentPage >= totalPages;

    paginationEl.appendChild(
      createSharedPaginationButton({
        label: '上一頁',
        className: 'btn-page-nav',
        disabled: isFirst,
        targetPage: Math.max(1, currentPage - 1),
        action: 'prev',
        title: '前往上一頁',
        onSelectPage: (p) => {
          if (p !== currentPage) onPageChange(p);
        },
      })
    );

    const items = buildPaginationItems(currentPage, totalPages);
    items.forEach((item) => {
      if (item === 'ellipsis') {
        const span = document.createElement('span');
        span.className = 'pagination-ellipsis';
        span.textContent = '…';
        span.setAttribute('aria-hidden', 'true');
        paginationEl.appendChild(span);
      } else {
        paginationEl.appendChild(
          createSharedPaginationButton({
            label: String(item),
            className: 'btn-page-num',
            active: item === currentPage,
            targetPage: item,
            title: `第 ${item} 頁`,
            onSelectPage: (p) => {
              if (p !== currentPage) onPageChange(p);
            },
          })
        );
      }
    });

    paginationEl.appendChild(
      createSharedPaginationButton({
        label: '下一頁',
        className: 'btn-page-nav',
        disabled: isLast,
        targetPage: Math.min(totalPages, currentPage + 1),
        action: 'next',
        title: '前往下一頁',
        onSelectPage: (p) => {
          if (p !== currentPage) onPageChange(p);
        },
      })
    );
  }

  function formatUtc8Timestamp(rawTs) {
    if (!rawTs) return '—';
    const str = String(rawTs).trim();
    if (!str || str === '剛剛') return str || '—';
    // 後端未帶 Z/+ 偏移時已是轉換過之 "YYYY-MM-DD HH:MM:SS" UTC+8 字串
    if (!/[zZ]|[+-]\d{2}:?\d{2}$/.test(str)) {
      return str;
    }
    try {
      const parsed = new Date(str);
      if (Number.isNaN(parsed.getTime())) return str;
      return new Intl.DateTimeFormat('sv-SE', {
        timeZone: 'Asia/Taipei',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      }).format(parsed);
    } catch (e) {
      return str;
    }
  }

  function updateAuthOverviewStats() {
    const authCountEl = document.getElementById('stat-auth-count');
    const pendingCountEl = document.getElementById('stat-pending-app-count');
    const blockedCountEl = document.getElementById('stat-blocked-count');
    if (authCountEl) authCountEl.textContent = String(cachedProfilePermissions.length);
    if (pendingCountEl) {
      const pendingNum = cachedProfileApplications.filter((a) => a.status === 'pending').length;
      pendingCountEl.textContent = String(pendingNum);
    }
    if (blockedCountEl) blockedCountEl.textContent = String(cachedBlockedUsers.length);
  }

  async function copyDiscordIdText(uid) {
    if (!uid) return;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(uid);
        showToast(`已複製 Discord ID：${uid}`, 'info');
      }
    } catch (e) {}
  }

  function refreshFilteredPermissions(resetPage = false) {
    if (resetPage) permissionsCurrentPage = 1;
    renderProfilePermissionsTable(cachedProfilePermissions);
  }

  function refreshFilteredApplications(resetPage = false) {
    if (resetPage) applicationsCurrentPage = 1;
    renderProfileApplicationsTable(cachedProfileApplications);
  }

  function refreshFilteredBlockedUsers() {
    renderBlockedUsersTable(cachedBlockedUsers);
  }

  async function loadOwnerProfileAuthData() {
    const listPerms = document.getElementById('list-profile-permissions');
    const listApps = document.getElementById('list-profile-applications');
    if (!listPerms && !listApps) return;

    try {
      const res = await fetch('/api/panel/owner/profile-permissions');
      if (res.status === 403) return;
      const data = await res.json();
      if (!res.ok || data.status !== 'success') {
        showToast('載入授權名單失敗', 'error');
        return;
      }

      cachedProfilePermissions = Array.isArray(data.permissions) ? data.permissions : [];
      cachedProfileApplications = Array.isArray(data.applications) ? data.applications : [];
      updateAuthOverviewStats();
      renderProfilePermissionsTable(cachedProfilePermissions);
      renderProfileApplicationsTable(cachedProfileApplications);

      // 若詳情彈窗開啟中，重新同步最新資料
      if (activeAuthDetailContext && document.getElementById('modal-auth-detail')?.style.display === 'flex') {
        if (activeAuthDetailContext.kind === 'permission') {
          const fresh = cachedProfilePermissions.find((item) => String(item.user_id) === String(activeAuthDetailContext.data.user_id));
          if (fresh) openPermissionDetailModal(fresh, lastAuthDetailTrigger);
        } else if (activeAuthDetailContext.kind === 'application') {
          const fresh = cachedProfileApplications.find((item) => String(item.id) === String(activeAuthDetailContext.data.id));
          if (fresh) openApplicationDetailModal(fresh, lastAuthDetailTrigger);
        }
      }
    } catch (err) {
      console.error(err);
      if (listPerms) listPerms.innerHTML = '<div class="empty-state" style="color:#f87171;">連線錯誤，無法載入名單</div>';
      if (listApps) listApps.innerHTML = '<div class="empty-state" style="color:#f87171;">連線錯誤，無法載入申請</div>';
    }
  }

  function syncAuthSectionStructure() {
    const permList = document.getElementById('list-profile-permissions');
    const permSection = permList && permList.parentNode;
    if (permSection && typeof permSection.querySelector === 'function') {
      const permHeader = permSection.querySelector('.auth-records-header-bar');
      if (permHeader) {
        permHeader.innerHTML = '<span>使用者</span><span>Discord ID</span><span>備註</span><span class="col-action">詳情</span>';
      }
    }

    const appList = document.getElementById('list-profile-applications');
    const appSection = appList && appList.parentNode;
    if (appSection) {
      if (appSection.classList && typeof appSection.classList.add === 'function') {
        appSection.classList.add('is-applications');
      }
      if (typeof appSection.querySelector === 'function') {
        const appHeader = appSection.querySelector('.auth-records-header-bar');
        if (appHeader) {
          appHeader.innerHTML = '<span>單據編號</span><span>使用者</span><span>Discord ID</span><span class="col-action">詳情</span>';
        }
      }
    }

    const searchAppEl = document.getElementById('input-search-applications');
    if (searchAppEl) {
      searchAppEl.placeholder = '搜尋單據編號、申請者、ID 或理由...';
    }
  }

  syncAuthSectionStructure();

  function renderProfilePermissionsTable(permissions) {
    syncAuthSectionStructure();
    const listEl = document.getElementById('list-profile-permissions');
    const paginationEl = document.getElementById('profile-permissions-pagination');
    if (!listEl) return;

    const searchInput = document.getElementById('input-search-permissions');
    const q = searchInput && searchInput.value ? searchInput.value.trim().toLowerCase() : '';
    const filtered = (permissions || []).filter((p) => {
      if (!q) return true;
      const hay = `${p.user_id || ''} ${p.username || ''} ${p.display_name || ''} ${p.note || ''}`.toLowerCase();
      return hay.includes(q);
    });

    if (!filtered.length) {
      permissionsCurrentPage = 1;
      const emptyMsg = q ? '找不到符合搜尋條件的授權使用者。' : '目前尚未手動授權任何使用者（管理員預設具備權限）。';
      listEl.innerHTML = `<div class="empty-state">${emptyMsg}</div>`;
      renderPaginationBar(paginationEl, { currentPage: 1, totalItems: 0, totalPages: 1 });
      return;
    }

    const totalPages = Math.max(1, Math.ceil(filtered.length / AUTH_LIST_PAGE_SIZE));
    permissionsCurrentPage = Math.min(Math.max(1, permissionsCurrentPage), totalPages);
    const startOffset = (permissionsCurrentPage - 1) * AUTH_LIST_PAGE_SIZE;
    const pageItems = filtered.slice(startOffset, startOffset + AUTH_LIST_PAGE_SIZE);

    listEl.innerHTML = pageItems.map((p) => {
      const noteText = String(p.note || '').trim();
      return `
        <div class="auth-record-row" data-uid="${escapeHtml(p.user_id)}">
          <div class="auth-record-user">
            <div class="auth-user-display">${escapeHtml(p.display_name || p.username || '—')}</div>
            ${p.username ? `<div class="auth-user-handle">@${escapeHtml(p.username)}</div>` : ''}
          </div>
          <div class="auth-record-id">
            <button type="button" class="uid-copy-pill" data-copy-uid="${escapeHtml(p.user_id)}" title="點擊複製 Discord ID">${escapeHtml(p.user_id)}</button>
          </div>
          <div class="auth-record-note" title="${escapeHtml(noteText)}">${escapeHtml(noteText || '—')}</div>
          <div class="auth-record-action">
            <button type="button" class="auth-btn-sm auth-btn-neutral btn-view-perm-detail" data-uid="${escapeHtml(p.user_id)}">
              查看更多
            </button>
          </div>
        </div>
      `;
    }).join('');

    renderPaginationBar(paginationEl, {
      currentPage: permissionsCurrentPage,
      totalItems: filtered.length,
      totalPages,
      onPageChange: (nextPage) => {
        permissionsCurrentPage = nextPage;
        renderProfilePermissionsTable(cachedProfilePermissions);
      },
    });

    listEl.querySelectorAll('.uid-copy-pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        copyDiscordIdText(btn.getAttribute('data-copy-uid'));
      });
    });

    listEl.querySelectorAll('.btn-view-perm-detail').forEach((btn) => {
      btn.addEventListener('click', () => {
        const uid = btn.getAttribute('data-uid') || '';
        const target = filtered.find((item) => String(item.user_id) === String(uid));
        if (target) openPermissionDetailModal(target, btn);
      });
    });
  }

  function triggerRevokePermissionConfirm(uid) {
    showConfirmModal({
      title: '確認撤銷個人檔案權限',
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
  }

  function triggerQuickAuthorizeConfirm(tid, uid) {
    showConfirmModal({
      title: '確認發放個人檔案權限',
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
  }

  function triggerRejectApplicationConfirm(tid) {
    showConfirmModal({
      title: '確認拒絕申請單據',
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
  }

  function getApplicationStatusBadgeHtml(status) {
    if (status === 'authorized') {
      return '<span class="auth-status-pill is-authorized">已授權</span>';
    }
    if (status === 'rejected') {
      return '<span class="auth-status-pill is-rejected">已拒絕</span>';
    }
    return '<span class="auth-status-pill is-pending">待審核</span>';
  }

  function renderAuthDetailMetaRows(rows) {
    return rows.map((row) => {
      const valueHtml = row.isUid
        ? `<button type="button" class="uid-copy-pill" data-copy-uid="${escapeHtml(row.value)}" title="點擊複製 Discord ID">${escapeHtml(row.value)}</button>`
        : row.isBadge
          ? `<span class="badge" style="background: rgba(255,255,255,0.08);">${escapeHtml(row.value)}</span>`
          : escapeHtml(row.value || '—');
      return `
        <div class="auth-detail-row">
          <span class="auth-detail-label">${escapeHtml(row.label)}</span>
          <span class="auth-detail-value">${valueHtml}</span>
        </div>
      `;
    }).join('');
  }

  function openPermissionDetailModal(perm, triggerEl = null) {
    const modal = document.getElementById('modal-auth-detail');
    const titleEl = document.getElementById('modal-auth-detail-title');
    const badgeEl = document.getElementById('modal-auth-detail-badge');
    const metaEl = document.getElementById('modal-auth-detail-meta');
    const noteSection = document.getElementById('modal-auth-detail-note-section');
    const noteInput = document.getElementById('modal-auth-detail-note-input');
    const reasonSection = document.getElementById('modal-auth-detail-reason-section');
    const actionsEl = document.getElementById('modal-auth-detail-actions');
    if (!modal || !perm) return;

    activeAuthDetailContext = { kind: 'permission', data: perm };
    if (triggerEl) lastAuthDetailTrigger = triggerEl;

    const displayLabel = perm.display_name || perm.username || perm.user_id || '使用者';
    const userLabel = perm.username ? `${displayLabel} (@${perm.username})` : displayLabel;
    const canVisit = perm.has_profile !== undefined ? Boolean(perm.has_profile && perm.username) : Boolean(perm.username);
    const timeLabel = formatUtc8Timestamp(perm.created_at || perm.updated_at);

    if (titleEl) titleEl.textContent = '已授權使用者詳情';
    if (badgeEl) badgeEl.innerHTML = '<span class="auth-status-pill is-authorized">已授權</span>';
    if (metaEl) {
      metaEl.innerHTML = renderAuthDetailMetaRows([
        { label: '使用者', value: userLabel },
        { label: 'Discord ID', value: perm.user_id, isUid: true },
        { label: '授權來源', value: perm.granted_by || perm.method || 'owner', isBadge: true },
        { label: '授權時間 (UTC+8)', value: timeLabel },
        { label: '個人主頁', value: canVisit ? '已建立' : '尚未建立主頁' },
      ]);
      metaEl.querySelectorAll('.uid-copy-pill').forEach((btn) => {
        btn.addEventListener('click', () => copyDiscordIdText(btn.getAttribute('data-copy-uid')));
      });
    }

    if (noteSection) noteSection.style.display = 'block';
    if (noteInput) noteInput.value = perm.note || '';
    if (reasonSection) reasonSection.style.display = 'none';

    if (actionsEl) {
      const visitHtml = canVisit
        ? `<a href="/profile/@${escapeHtml(perm.username)}" target="_blank" rel="noopener noreferrer" class="btn secondary btn-visit-profile">造訪主頁</a>`
        : '';
      actionsEl.innerHTML = `
        ${visitHtml}
        <button type="button" class="btn danger btn-revoke-profile" data-uid="${escapeHtml(perm.user_id)}">撤銷權限</button>
        <button type="button" class="btn danger btn-block-user" data-uid="${escapeHtml(perm.user_id)}" data-name="${escapeHtml(perm.username || perm.user_id)}">封鎖</button>
      `;

      const revokeBtn = actionsEl.querySelector('.btn-revoke-profile');
      if (revokeBtn) {
        revokeBtn.addEventListener('click', () => {
          const uid = revokeBtn.getAttribute('data-uid');
          closeAuthDetailModal(false);
          triggerRevokePermissionConfirm(uid);
        });
      }
      const blockBtn = actionsEl.querySelector('.btn-block-user');
      if (blockBtn) {
        blockBtn.addEventListener('click', () => {
          const uid = blockBtn.getAttribute('data-uid');
          const uname = blockBtn.getAttribute('data-name');
          closeAuthDetailModal(false);
          promptAndBlockUser(uid, uname);
        });
      }
    }

    modal.style.display = 'flex';
    modal.setAttribute('aria-hidden', 'false');
    const closeBtn = document.getElementById('modal-auth-detail-close');
    if (closeBtn && typeof closeBtn.focus === 'function') closeBtn.focus();
  }

  function openApplicationDetailModal(app, triggerEl = null) {
    const modal = document.getElementById('modal-auth-detail');
    const titleEl = document.getElementById('modal-auth-detail-title');
    const badgeEl = document.getElementById('modal-auth-detail-badge');
    const metaEl = document.getElementById('modal-auth-detail-meta');
    const noteSection = document.getElementById('modal-auth-detail-note-section');
    const reasonSection = document.getElementById('modal-auth-detail-reason-section');
    const reasonTextEl = document.getElementById('modal-auth-detail-reason-text');
    const actionsEl = document.getElementById('modal-auth-detail-actions');
    if (!modal || !app) return;

    activeAuthDetailContext = { kind: 'application', data: app };
    if (triggerEl) lastAuthDetailTrigger = triggerEl;

    const userLabel = app.username ? `${app.display_name || app.username} (@${app.username})` : (app.display_name || '—');
    const timeLabel = formatUtc8Timestamp(app.created_at);

    if (titleEl) titleEl.textContent = '個人檔案申請詳情';
    if (badgeEl) badgeEl.innerHTML = getApplicationStatusBadgeHtml(app.status);
    if (metaEl) {
      metaEl.innerHTML = renderAuthDetailMetaRows([
        { label: '單據編號', value: app.id !== undefined && app.id !== null ? `#${app.id}` : '—' },
        { label: '提交者', value: userLabel },
        { label: 'Discord ID', value: app.user_id, isUid: true },
        { label: '提交時間 (UTC+8)', value: timeLabel },
      ]);
      metaEl.querySelectorAll('.uid-copy-pill').forEach((btn) => {
        btn.addEventListener('click', () => copyDiscordIdText(btn.getAttribute('data-copy-uid')));
      });
    }

    if (noteSection) noteSection.style.display = 'none';
    if (reasonSection) reasonSection.style.display = 'block';
    if (reasonTextEl) reasonTextEl.textContent = String(app.reason || '').trim() || '(無理由說明)';

    if (actionsEl) {
      let primaryActionsHtml = '';
      if (app.status === 'authorized') {
        primaryActionsHtml = `
          ${app.username ? `<a href="/profile/@${escapeHtml(app.username)}" target="_blank" rel="noopener noreferrer" class="btn secondary btn-visit-profile">造訪主頁</a>` : ''}
          <button type="button" class="btn danger btn-block-user" data-uid="${escapeHtml(app.user_id)}" data-name="${escapeHtml(app.username || app.user_id)}">封鎖</button>
        `;
      } else if (app.status === 'rejected') {
        primaryActionsHtml = `
          <button type="button" class="btn danger btn-block-user" data-uid="${escapeHtml(app.user_id)}" data-name="${escapeHtml(app.username || app.user_id)}">封鎖</button>
        `;
      } else {
        primaryActionsHtml = `
          <button type="button" class="btn btn-save-setting btn-quick-authorize" data-tid="${escapeHtml(app.id)}" data-uid="${escapeHtml(app.user_id)}">快捷授權</button>
          <button type="button" class="btn danger btn-reject-app" data-tid="${escapeHtml(app.id)}">拒絕單據</button>
          <button type="button" class="btn danger btn-block-user" data-uid="${escapeHtml(app.user_id)}" data-name="${escapeHtml(app.username || app.user_id)}">封鎖</button>
        `;
      }

      actionsEl.innerHTML = primaryActionsHtml;

      const authBtn = actionsEl.querySelector('.btn-quick-authorize');
      if (authBtn) {
        authBtn.addEventListener('click', () => {
          const tid = authBtn.getAttribute('data-tid');
          const uid = authBtn.getAttribute('data-uid');
          closeAuthDetailModal(false);
          triggerQuickAuthorizeConfirm(tid, uid);
        });
      }
      const rejectBtn = actionsEl.querySelector('.btn-reject-app');
      if (rejectBtn) {
        rejectBtn.addEventListener('click', () => {
          const tid = rejectBtn.getAttribute('data-tid');
          closeAuthDetailModal(false);
          triggerRejectApplicationConfirm(tid);
        });
      }
      const blockBtn = actionsEl.querySelector('.btn-block-user');
      if (blockBtn) {
        blockBtn.addEventListener('click', () => {
          const uid = blockBtn.getAttribute('data-uid');
          const uname = blockBtn.getAttribute('data-name');
          closeAuthDetailModal(false);
          promptAndBlockUser(uid, uname);
        });
      }
    }

    modal.style.display = 'flex';
    modal.setAttribute('aria-hidden', 'false');
    const closeBtn = document.getElementById('modal-auth-detail-close');
    if (closeBtn && typeof closeBtn.focus === 'function') closeBtn.focus();
  }

  function closeAuthDetailModal(restoreFocus = true) {
    const modal = document.getElementById('modal-auth-detail');
    if (!modal) return;
    activeAuthDetailContext = null;
    modal.style.display = 'none';
    modal.setAttribute('aria-hidden', 'true');
    if (restoreFocus && lastAuthDetailTrigger && typeof lastAuthDetailTrigger.focus === 'function') {
      lastAuthDetailTrigger.focus();
    }
    if (restoreFocus) {
      lastAuthDetailTrigger = null;
    }
  }

  function renderProfileApplicationsTable(applications) {
    syncAuthSectionStructure();
    const listEl = document.getElementById('list-profile-applications');
    const paginationEl = document.getElementById('profile-applications-pagination');
    if (!listEl) return;

    const searchInput = document.getElementById('input-search-applications');
    const q = searchInput && searchInput.value ? searchInput.value.trim().toLowerCase() : '';
    const filtered = (applications || []).filter((app) => {
      if (activeAppStatusFilter !== 'all' && app.status !== activeAppStatusFilter) return false;
      if (!q) return true;
      const hay = `#${app.id || ''} ${app.id || ''} ${app.user_id || ''} ${app.username || ''} ${app.display_name || ''} ${app.reason || ''}`.toLowerCase();
      return hay.includes(q);
    });

    if (!filtered.length) {
      applicationsCurrentPage = 1;
      const emptyMsg = (q || activeAppStatusFilter !== 'all') ? '沒有符合目前篩選條件的申請單據。' : '目前沒有任何個人檔案申請單據。';
      listEl.innerHTML = `<div class="empty-state">${emptyMsg}</div>`;
      renderPaginationBar(paginationEl, { currentPage: 1, totalItems: 0, totalPages: 1 });
      return;
    }

    const totalPages = Math.max(1, Math.ceil(filtered.length / AUTH_LIST_PAGE_SIZE));
    applicationsCurrentPage = Math.min(Math.max(1, applicationsCurrentPage), totalPages);
    const startOffset = (applicationsCurrentPage - 1) * AUTH_LIST_PAGE_SIZE;
    const pageItems = filtered.slice(startOffset, startOffset + AUTH_LIST_PAGE_SIZE);

    listEl.innerHTML = pageItems.map((app) => {
      const statusBadge = getApplicationStatusBadgeHtml(app.status);
      return `
        <div class="auth-record-row is-application-row" data-tid="${escapeHtml(app.id)}">
          <div class="auth-record-ticket">#${escapeHtml(app.id)}</div>
          <div class="auth-record-user">
            <div class="auth-record-user-top">
              <span class="auth-user-display">${escapeHtml(app.display_name || app.username || '—')}</span>
              ${statusBadge}
            </div>
            ${app.username ? `<div class="auth-user-handle">@${escapeHtml(app.username)}</div>` : ''}
          </div>
          <div class="auth-record-id">
            <button type="button" class="uid-copy-pill" data-copy-uid="${escapeHtml(app.user_id)}" title="點擊複製 Discord ID">${escapeHtml(app.user_id)}</button>
          </div>
          <div class="auth-record-action">
            <button type="button" class="auth-btn-sm auth-btn-neutral btn-view-app-detail" data-tid="${escapeHtml(app.id)}">
              查看更多
            </button>
          </div>
        </div>
      `;
    }).join('');

    renderPaginationBar(paginationEl, {
      currentPage: applicationsCurrentPage,
      totalItems: filtered.length,
      totalPages,
      onPageChange: (nextPage) => {
        applicationsCurrentPage = nextPage;
        renderProfileApplicationsTable(cachedProfileApplications);
      },
    });

    listEl.querySelectorAll('.uid-copy-pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        copyDiscordIdText(btn.getAttribute('data-copy-uid'));
      });
    });

    listEl.querySelectorAll('.btn-view-app-detail').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tid = btn.getAttribute('data-tid') || '';
        const target = filtered.find((item) => String(item.id) === String(tid));
        if (target) openApplicationDetailModal(target, btn);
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
      cachedBlockedUsers = Array.isArray(data.blocked_users) ? data.blocked_users : [];
      updateAuthOverviewStats();
      renderBlockedUsersTable(cachedBlockedUsers);
    } catch (err) {
      console.error(err);
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center; color:#f87171;">連線錯誤，無法載入黑名單</td></tr>';
    }
  }

  function renderBlockedUsersTable(users) {
    const tbody = document.getElementById('tbody-blocked-users');
    if (!tbody) return;

    const searchInput = document.getElementById('input-search-blocked-users');
    const q = searchInput && searchInput.value ? searchInput.value.trim().toLowerCase() : '';
    const filtered = (users || []).filter((u) => {
      if (!q) return true;
      const hay = `${u.user_id || ''} ${u.username || ''} ${u.display_name || ''} ${u.reason || ''}`.toLowerCase();
      return hay.includes(q);
    });

    if (!filtered.length) {
      const emptyMsg = q ? '找不到符合搜尋條件的封鎖紀錄。' : '目前沒有任何被封鎖的使用者。';
      tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color: var(--muted); padding: 20px;">${emptyMsg}</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered.map((u) => {
      const timeLabel = formatUtc8Timestamp(u.created_at);
      return `
        <tr>
          <td data-label="使用者">
            <div class="auth-user-cell">
              <div class="auth-user-display">${escapeHtml(u.display_name || u.username || '—')}</div>
              ${u.username ? `<div class="auth-user-handle">@${escapeHtml(u.username)}</div>` : ''}
            </div>
          </td>
          <td data-label="Discord ID">
            <button type="button" class="uid-copy-pill is-danger" data-copy-uid="${escapeHtml(u.user_id)}" title="點擊複製 Discord ID">${escapeHtml(u.user_id)}</button>
          </td>
          <td data-label="封鎖原因" style="max-width: 240px; font-size: 0.82rem; color: #e2e8f0; word-break: break-word;">
            ${escapeHtml(u.reason || '未說明原因')}
          </td>
          <td data-label="處置者"><span class="badge" style="background: rgba(255,255,255,0.08);">${escapeHtml(u.blocked_by || 'owner')}</span></td>
          <td data-label="處置時間 (UTC+8)" class="auth-time-cell">${escapeHtml(timeLabel)}</td>
          <td data-label="操作" style="text-align: right;">
            <div class="auth-actions-group">
              <button type="button" class="auth-btn-sm auth-btn-unblock btn-unblock-user" data-uid="${escapeHtml(u.user_id)}">
                解除封鎖
              </button>
            </div>
          </td>
        </tr>
      `;
    }).join('');

    tbody.querySelectorAll('.uid-copy-pill').forEach((btn) => {
      btn.addEventListener('click', () => {
        copyDiscordIdText(btn.getAttribute('data-copy-uid'));
      });
    });

    tbody.querySelectorAll('.btn-unblock-user').forEach((btn) => {
      btn.addEventListener('click', () => {
        const uid = btn.getAttribute('data-uid');
        showConfirmModal({
          title: '確認解除使用者封鎖',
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

  async function executeBlockUserRequest(userId, cleanReason) {
    try {
      const res = await fetch('/api/panel/owner/blocked-users/add', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId, reason: cleanReason || '違反使用條款與社群守則' }),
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

  function closeBlockUserConfirmModal() {
    const modal = document.getElementById('modal-block-user-confirm');
    if (!modal) return;
    pendingBlockContext = null;
    modal.style.display = 'none';
    modal.setAttribute('aria-hidden', 'true');
  }

  // 快捷封鎖共用處理（全面使用自訂確認彈窗，取代瀏覽器原生 prompt）
  function promptAndBlockUser(userId, defaultName = '') {
    if (!userId) return;
    const modal = document.getElementById('modal-block-user-confirm');
    const targetEl = document.getElementById('modal-block-user-target');
    const reasonInput = document.getElementById('modal-block-reason-input');
    if (modal && reasonInput) {
      pendingBlockContext = { userId, defaultName };
      if (targetEl) targetEl.textContent = defaultName ? `${defaultName} (${userId})` : userId;
      reasonInput.value = '違反使用條款與社群守則';
      modal.style.display = 'flex';
      modal.setAttribute('aria-hidden', 'false');
      reasonInput.focus();
      if (typeof reasonInput.select === 'function') reasonInput.select();
      return;
    }
    showConfirmModal({
      title: '確認封鎖使用者',
      message: `確定要封鎖此使用者 (${defaultName || userId}) 並同步撤銷其個人檔案編輯權限嗎？`,
      confirmText: '確認封鎖',
      cancelText: '取消',
      variant: 'danger',
      onConfirm: () => executeBlockUserRequest(userId, '違反使用條款與社群守則'),
    });
  }

  // 授權與申請分頁搜尋及狀態篩選事件
  const searchPermsInput = document.getElementById('input-search-permissions');
  if (searchPermsInput) {
    searchPermsInput.addEventListener('input', () => refreshFilteredPermissions(true));
  }
  const btnRefreshPerms = document.getElementById('btn-refresh-profile-permissions');
  if (btnRefreshPerms) {
    btnRefreshPerms.addEventListener('click', () => {
      loadOwnerProfileAuthData();
      showToast('已更新授權使用者名單', 'info');
    });
  }
  const searchAppsInput = document.getElementById('input-search-applications');
  if (searchAppsInput) {
    searchAppsInput.addEventListener('input', () => refreshFilteredApplications(true));
  }
  const filterAppStatusGroup = document.getElementById('filter-app-status-group');
  if (filterAppStatusGroup) {
    filterAppStatusGroup.querySelectorAll('.auth-filter-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeAppStatusFilter = btn.getAttribute('data-status') || 'all';
        filterAppStatusGroup.querySelectorAll('.auth-filter-btn').forEach((b) => {
          b.classList.toggle('active', b === btn);
        });
        refreshFilteredApplications(true);
      });
    });
  }
  const searchBlockedInput = document.getElementById('input-search-blocked-users');
  if (searchBlockedInput) {
    searchBlockedInput.addEventListener('input', refreshFilteredBlockedUsers);
  }

  // 自訂封鎖確認彈窗事件綁定（含快速原因標籤與 IME 安全 Enter）
  const modalBlockConfirm = document.getElementById('modal-block-user-confirm');
  const formModalBlock = document.getElementById('form-modal-block-user');
  const modalBlockReasonInput = document.getElementById('modal-block-reason-input');
  const btnModalBlockClose = document.getElementById('modal-block-user-close');
  const btnModalBlockCancel = document.getElementById('modal-block-user-cancel');
  if (btnModalBlockClose) btnModalBlockClose.addEventListener('click', closeBlockUserConfirmModal);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && isModalVisible(modalBlockConfirm)) {
      closeBlockUserConfirmModal();
    }
  });
  if (btnModalBlockCancel) btnModalBlockCancel.addEventListener('click', closeBlockUserConfirmModal);
  if (modalBlockConfirm) {
    modalBlockConfirm.addEventListener('click', (e) => {
      if (e.target === modalBlockConfirm) closeBlockUserConfirmModal();
    });
  }
  const modalBlockPresets = document.getElementById('modal-block-reason-presets');
  if (modalBlockPresets && modalBlockReasonInput) {
    modalBlockPresets.querySelectorAll('.auth-filter-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        modalBlockReasonInput.value = btn.getAttribute('data-reason') || '';
        modalBlockReasonInput.focus();
      });
    });
  }
  if (modalBlockReasonInput && formModalBlock) {
    modalBlockReasonInput.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (typeof formModalBlock.requestSubmit === 'function') formModalBlock.requestSubmit();
      else formModalBlock.dispatchEvent(new Event('submit', { cancelable: true }));
    });
  }
  if (formModalBlock) {
    formModalBlock.addEventListener('submit', (e) => {
      e.preventDefault();
      if (!pendingBlockContext) {
        closeBlockUserConfirmModal();
        return;
      }
      const { userId } = pendingBlockContext;
      const reasonVal = modalBlockReasonInput ? modalBlockReasonInput.value.trim() : '';
      closeBlockUserConfirmModal();
      executeBlockUserRequest(userId, reasonVal || '違反使用條款與社群守則');
    });
  }

  // 單行手動發放／封鎖表單補充 IME 安全 Enter 保護
  ['input-grant-user-id', 'input-grant-note'].forEach((id) => {
    const el = document.getElementById(id);
    const form = document.getElementById('form-grant-profile-permission');
    if (!el || !form) return;
    el.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (typeof form.requestSubmit === 'function') form.requestSubmit();
      else form.dispatchEvent(new Event('submit', { cancelable: true }));
    });
  });

  ['input-block-user-id', 'input-block-reason'].forEach((id) => {
    const el = document.getElementById(id);
    const form = document.getElementById('form-block-user');
    if (!el || !form) return;
    el.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (typeof form.requestSubmit === 'function') form.requestSubmit();
      else form.dispatchEvent(new Event('submit', { cancelable: true }));
    });
  });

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
          const submitBtn = document.getElementById('btn-submit-grant-profile');
          const btnSpan = submitBtn && submitBtn.querySelector('span');
          if (btnSpan) btnSpan.textContent = '發放編輯權限';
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

  // 個人檔案授權與申請詳細資訊 Modal 關閉、Escape 與備註即時儲存事件
  const modalAuthDetail = document.getElementById('modal-auth-detail');
  const btnCloseAuthDetail = document.getElementById('modal-auth-detail-close');
  const formModalAuthNote = document.getElementById('form-modal-auth-note');
  const inputModalAuthNote = document.getElementById('modal-auth-detail-note-input');
  const btnSaveAuthNote = document.getElementById('btn-modal-auth-note-save');
  if (btnCloseAuthDetail) btnCloseAuthDetail.addEventListener('click', () => closeAuthDetailModal(true));
  if (modalAuthDetail) {
    modalAuthDetail.addEventListener('click', (e) => {
      if (e.target === modalAuthDetail) closeAuthDetailModal(true);
    });
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && modalAuthDetail && modalAuthDetail.style.display === 'flex') {
      closeAuthDetailModal(true);
    }
  });
  if (inputModalAuthNote && formModalAuthNote) {
    inputModalAuthNote.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      if (typeof formModalAuthNote.requestSubmit === 'function') formModalAuthNote.requestSubmit();
      else formModalAuthNote.dispatchEvent(new Event('submit', { cancelable: true }));
    });
  }
  if (formModalAuthNote) {
    formModalAuthNote.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!activeAuthDetailContext || activeAuthDetailContext.kind !== 'permission') return;
      const uid = activeAuthDetailContext.data && activeAuthDetailContext.data.user_id;
      if (!uid) return;
      const newNote = inputModalAuthNote ? inputModalAuthNote.value.trim() : '';
      if (btnSaveAuthNote) btnSaveAuthNote.disabled = true;
      try {
        const res = await fetch('/api/panel/owner/profile-permissions/grant', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_id: uid, note: newNote }),
        });
        const ret = await res.json();
        if (ret.status === 'success') {
          showToast('授權備註已更新', 'success');
          await loadOwnerProfileAuthData();
        } else {
          showToast(ret.message || '更新備註失敗', 'error');
        }
      } catch (err) {
        showToast('連線錯誤', 'error');
      } finally {
        if (btnSaveAuthNote) btnSaveAuthNote.disabled = false;
      }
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
    if (val >= 86400000) return '直播';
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
      const tracks = Array.isArray(personalPlaylistData.tracks) ? personalPlaylistData.tracks : [];
      if (countBadge) {
        countBadge.textContent = `${tracks.length} / ${personalMaxTracks} 首`;
      }
      renderPersonalTracksList();
    }

    renderSavedPlaylistsList();
    checkUnsavedChanges();
  }

  function buildPersonalPaginationItems(currentPage, totalPages) {
    return buildPaginationItems(currentPage, totalPages);
  }

  function renderPersonalTracksPagination(totalItems, totalPages) {
    const paginationEl = document.getElementById('personal-tracks-pagination');
    renderPaginationBar(paginationEl, {
      currentPage: personalTracksCurrentPage,
      totalItems,
      totalPages,
      onPageChange: (nextPage) => {
        personalTracksCurrentPage = nextPage;
        renderPersonalTracksList();
      },
    });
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
      const isLive = Boolean(t.is_stream) || Number(t.length || 0) >= 86400000;
      const dur = isLive ? '直播' : formatDurationMs(t.length);
      const titleHtml = uri
        ? `<a href="${escapeHtmlText(uri)}" target="_blank" rel="noreferrer" class="playlist-track-link">${escapeHtmlText(title)}</a>`
        : `<span class="playlist-track-title-text">${escapeHtmlText(title)}</span>`;

      return `
        <div class="personal-track-row" draggable="true" data-track-idx="${idx}">
          <div class="personal-track-left">
            <span class="personal-track-drag-handle" title="拖曳調整順序">${uiIcon('grip')}</span>
            <span class="personal-track-index">#${idx + 1}</span>
            <div class="personal-track-info">
              <div class="personal-track-title">${titleHtml}</div>
              <div class="personal-track-meta">
                <span>${uiIcon('user')}${escapeHtmlText(author)}</span>
                <span>•</span>
                <span>${isLive ? uiIcon('dot', 'is-live') : uiIcon('clock')}${escapeHtmlText(dur)}</span>
              </div>
            </div>
          </div>
          <div class="personal-track-actions">
            <button type="button" class="btn-icon-action btn-track-up" data-idx="${idx}" ${idx === 0 ? 'disabled' : ''} title="上移一位" aria-label="上移一位">${uiIcon('arrow-up')}</button>
            <button type="button" class="btn-icon-action btn-track-down" data-idx="${idx}" ${idx === tracks.length - 1 ? 'disabled' : ''} title="下移一位" aria-label="下移一位">${uiIcon('arrow-down')}</button>
            <button type="button" class="btn-icon-action btn-track-move" data-idx="${idx}" title="輸入目標編號移動位置">${uiIcon('sort')}排序</button>
            <button type="button" class="btn-icon-action danger delete btn-track-del" data-idx="${idx}" title="從歌單刪除此曲目">${uiIcon('trash')}刪除</button>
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
          title: '確認刪除歌曲',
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
            <div class="personal-saved-title">${uiIcon('music')}${plName} <span class="cmd-badge">${code}</span></div>
            <div class="personal-saved-meta">擁有者：${ownerName} • 共 ${count} 首歌曲</div>
          </div>
          <button type="button" class="btn-icon-action danger delete btn-remove-saved-pl" data-owner-id="${ownerId}">
            ${uiIcon('trash')}移除收藏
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
          title: '確認移除收藏歌單',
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
        saveBtn.innerHTML = `${uiIcon('hourglass')}<span>儲存中...</span>`;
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
        title: '確定要重新產生分享碼嗎？',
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
        title: '確認刪除個人歌單',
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
        submitBtn.innerHTML = `${uiIcon('hourglass')}<span>新增中...</span>`;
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

  // ---------- 擁有者：官方歌單管理（所有操作皆即時寫入，不接入未儲存提示列） ----------
  let officialPlaylists = [];
  let officialSelectedId = null;
  let officialMaxTracks = 500;
  let officialTracksPage = 1;
  let isAddingOfficialTrack = false;

  function getSelectedOfficialPlaylist() {
    return officialPlaylists.find((p) => String(p.id) === String(officialSelectedId)) || null;
  }

  const modalOfficialPlaylist = document.getElementById('modal-official-playlist');

  function openOfficialPlaylistModal(playlistId) {
    if (!modalOfficialPlaylist) return;
    officialSelectedId = playlistId;
    officialTracksPage = 1;
    if (!getSelectedOfficialPlaylist()) return;
    const inputAdd = document.getElementById('input-add-official-track');
    if (inputAdd) inputAdd.value = '';
    renderOfficialPlaylistModal();
    modalOfficialPlaylist.style.display = 'flex';
    syncModalScrollLock();
  }

  function closeOfficialPlaylistModal() {
    if (!modalOfficialPlaylist) return;
    modalOfficialPlaylist.style.display = 'none';
    officialSelectedId = null;
    syncModalScrollLock();
  }

  function applyOfficialPlaylistsResponse(data) {
    officialPlaylists = Array.isArray(data.playlists) ? data.playlists : [];
    officialMaxTracks = Number(data.max_tracks || 500);
    renderOfficialPlaylistsUI();
    // 彈窗開啟中的歌單已被刪除時自動關閉
    if (isModalVisible(modalOfficialPlaylist)) {
      if (getSelectedOfficialPlaylist()) renderOfficialPlaylistModal();
      else closeOfficialPlaylistModal();
    }
  }

  async function loadOfficialPlaylists() {
    try {
      const res = await fetch('/api/panel/owner/official-playlists');
      if (!res.ok) return;
      const data = await res.json();
      if (data.status === 'ok') applyOfficialPlaylistsResponse(data);
    } catch (err) {
      console.error('載入官方歌單失敗:', err);
    }
  }

  async function sendOfficialPlaylistRequest(url, method, body, fallbackError) {
    try {
      const res = await fetch(url, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = await res.json();
      if (res.ok && (data.status === 'ok' || data.status === 'warning')) {
        applyOfficialPlaylistsResponse(data);
        showToast(data.message || '已更新官方歌單', data.status === 'warning' ? 'warning' : 'success');
        return data;
      }
      showToast(data.message || fallbackError, 'error');
    } catch (err) {
      showToast('連線失敗，請稍後再試', 'error');
    }
    return null;
  }

  // 摺疊列表：每個官方歌單只顯示名稱與曲目數，點選後以彈窗顯示完整內容
  function renderOfficialPlaylistsUI() {
    const listEl = document.getElementById('official-playlists-list');
    if (!listEl) return;
    if (officialPlaylists.length === 0) {
      listEl.innerHTML = '<div class="empty-state">尚未建立官方歌單。</div>';
      return;
    }
    listEl.innerHTML = officialPlaylists.map((p) => {
      const count = Array.isArray(p.tracks) ? p.tracks.length : 0;
      return `
        <button type="button" class="official-playlist-item" data-official-id="${escapeHtmlText(p.id)}" aria-haspopup="dialog">
          <span class="official-playlist-item-name">${uiIcon('medal')}${escapeHtmlText(p.name)}</span>
          <span class="official-playlist-item-side">
            <span class="cmd-badge">${count} 首</span>
            <span aria-hidden="true">›</span>
          </span>
        </button>
      `;
    }).join('');
    listEl.querySelectorAll('.official-playlist-item').forEach((btn) => {
      btn.addEventListener('click', () => {
        openOfficialPlaylistModal(Number(btn.getAttribute('data-official-id')));
      });
    });
  }

  function renderOfficialPlaylistModal() {
    const pl = getSelectedOfficialPlaylist();
    if (!pl) return;
    const titleEl = document.getElementById('modal-official-playlist-title');
    const countBadge = document.getElementById('official-track-count-badge');
    const tracks = Array.isArray(pl.tracks) ? pl.tracks : [];
    if (titleEl) titleEl.textContent = pl.name;
    if (countBadge) countBadge.textContent = `${tracks.length} / ${officialMaxTracks} 首`;
    renderOfficialTracksList();
  }

  function renderOfficialTracksList() {
    const listEl = document.getElementById('official-tracks-list');
    const paginationEl = document.getElementById('official-tracks-pagination');
    const pl = getSelectedOfficialPlaylist();
    if (!listEl || !pl) return;
    const tracks = Array.isArray(pl.tracks) ? pl.tracks : [];

    const totalPages = Math.max(1, Math.ceil(tracks.length / PERSONAL_TRACKS_PAGE_SIZE));
    officialTracksPage = Math.min(Math.max(1, officialTracksPage), totalPages);
    renderPaginationBar(paginationEl, {
      currentPage: officialTracksPage,
      totalItems: tracks.length,
      totalPages,
      onPageChange: (nextPage) => {
        officialTracksPage = nextPage;
        renderOfficialTracksList();
      },
    });

    if (tracks.length === 0) {
      listEl.innerHTML = '<div class="empty-state">此官方歌單還沒有歌曲。</div>';
      return;
    }

    const start = (officialTracksPage - 1) * PERSONAL_TRACKS_PAGE_SIZE;
    listEl.innerHTML = tracks.slice(start, start + PERSONAL_TRACKS_PAGE_SIZE).map((t, offset) => {
      const idx = start + offset;
      const title = String(t.title || '未知曲目');
      const author = String(t.author || '未知演出者');
      const uri = t.uri ? String(t.uri) : '';
      const titleHtml = uri
        ? `<a href="${escapeHtmlText(uri)}" target="_blank" rel="noreferrer" class="playlist-track-link">${escapeHtmlText(title)}</a>`
        : `<span class="playlist-track-title-text">${escapeHtmlText(title)}</span>`;
      return `
        <div class="personal-track-row" data-track-idx="${idx}">
          <div class="personal-track-left">
            <span class="personal-track-index">#${idx + 1}</span>
            <div class="personal-track-info">
              <div class="personal-track-title">${titleHtml}</div>
              <div class="personal-track-meta">
                <span>${uiIcon('user')}${escapeHtmlText(author)}</span>
                <span>•</span>
                <span>${uiIcon('clock')}${escapeHtmlText(formatDurationMs(t.length))}</span>
              </div>
            </div>
          </div>
          <div class="personal-track-actions">
            <button type="button" class="btn-icon-action btn-official-up" data-idx="${idx}" ${idx === 0 ? 'disabled' : ''} title="上移一位" aria-label="上移一位">${uiIcon('arrow-up')}</button>
            <button type="button" class="btn-icon-action btn-official-down" data-idx="${idx}" ${idx === tracks.length - 1 ? 'disabled' : ''} title="下移一位" aria-label="下移一位">${uiIcon('arrow-down')}</button>
            <button type="button" class="btn-icon-action danger delete btn-official-del" data-idx="${idx}" title="從官方歌單刪除此曲目">${uiIcon('trash')}刪除</button>
          </div>
        </div>
      `;
    }).join('');

    const itemUrl = `/api/panel/owner/official-playlists/${encodeURIComponent(pl.id)}`;
    const reorder = (fromIdx, toIdx) => {
      officialTracksPage = Math.floor(toIdx / PERSONAL_TRACKS_PAGE_SIZE) + 1;
      sendOfficialPlaylistRequest(itemUrl, 'PUT', { action: 'reorder_track', from_index: fromIdx, to_index: toIdx }, '調整順序失敗');
    };
    listEl.querySelectorAll('.btn-official-up').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        if (idx > 0) reorder(idx, idx - 1);
      });
    });
    listEl.querySelectorAll('.btn-official-down').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        if (idx < tracks.length - 1) reorder(idx, idx + 1);
      });
    });
    listEl.querySelectorAll('.btn-official-del').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-idx'));
        const trackTitle = tracks[idx] ? (tracks[idx].title || '此歌曲') : '此歌曲';
        showConfirmModal({
          title: '確認刪除歌曲',
          message: `確定要從官方歌單「${pl.name}」移除第 #${idx + 1} 首「${trackTitle}」嗎？`,
          confirmText: '確認刪除',
          cancelText: '取消',
          onConfirm: () => {
            sendOfficialPlaylistRequest(itemUrl, 'PUT', { action: 'remove_track', index: idx }, '刪除歌曲失敗');
          },
        });
      });
    });
  }

  if (modalOfficialPlaylist) {
    const btnCloseOfficial = document.getElementById('modal-official-playlist-close');
    if (btnCloseOfficial) btnCloseOfficial.addEventListener('click', closeOfficialPlaylistModal);
    modalOfficialPlaylist.addEventListener('click', (e) => {
      if (e.target === modalOfficialPlaylist) closeOfficialPlaylistModal();
    });
    // 以捕獲階段監聽，確保在確認彈框的 Escape 處理關閉它之前判斷：
    // 確認彈框疊在上層時，Escape 只關閉確認彈框，不連帶關閉官方歌單彈窗
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && isModalVisible(modalOfficialPlaylist) && !isModalVisible(modalConfirm)) {
        closeOfficialPlaylistModal();
      }
    }, { capture: true });
  }

  const formCreateOfficialPlaylist = document.getElementById('form-create-official-playlist');
  const inputCreateOfficialPlaylist = document.getElementById('input-create-official-playlist');
  if (formCreateOfficialPlaylist) {
    bindImeSafeEnterSubmit(inputCreateOfficialPlaylist, formCreateOfficialPlaylist);
    formCreateOfficialPlaylist.addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = inputCreateOfficialPlaylist ? inputCreateOfficialPlaylist.value.trim() : '';
      if (!name) {
        showToast('請輸入歌單名稱', 'warning');
        return;
      }
      const created = await sendOfficialPlaylistRequest('/api/panel/owner/official-playlists', 'POST', { name }, '建立官方歌單失敗');
      if (created) {
        if (inputCreateOfficialPlaylist) inputCreateOfficialPlaylist.value = '';
        // 建立後直接彈出新歌單，方便立即新增歌曲
        if (created.selected_id !== undefined && created.selected_id !== null) {
          openOfficialPlaylistModal(created.selected_id);
        }
      }
    });
  }

  const btnRenameOfficialPlaylist = document.getElementById('btn-rename-official-playlist');
  if (btnRenameOfficialPlaylist) {
    btnRenameOfficialPlaylist.addEventListener('click', () => {
      const pl = getSelectedOfficialPlaylist();
      if (!pl) return;
      const newName = window.prompt('請輸入新的官方歌單名稱（最多 50 字）：', pl.name || '');
      if (newName === null) return;
      const trimmed = newName.trim();
      if (!trimmed || trimmed === pl.name) return;
      sendOfficialPlaylistRequest(
        `/api/panel/owner/official-playlists/${encodeURIComponent(pl.id)}`,
        'PUT',
        { action: 'rename', name: trimmed },
        '重新命名失敗'
      );
    });
  }

  const btnDeleteOfficialPlaylist = document.getElementById('btn-delete-official-playlist');
  if (btnDeleteOfficialPlaylist) {
    btnDeleteOfficialPlaylist.addEventListener('click', () => {
      const pl = getSelectedOfficialPlaylist();
      if (!pl) return;
      showConfirmModal({
        title: '確認刪除官方歌單',
        message: `確定要永久刪除官方歌單「${pl.name}」嗎？所有使用者將無法再播放此歌單，且無法復原。`,
        confirmText: '確認刪除',
        cancelText: '取消',
        onConfirm: () => {
          sendOfficialPlaylistRequest(
            `/api/panel/owner/official-playlists/${encodeURIComponent(pl.id)}`,
            'DELETE',
            null,
            '刪除官方歌單失敗'
          );
        },
      });
    });
  }

  const formAddOfficialTrack = document.getElementById('form-add-official-track');
  const inputAddOfficialTrack = document.getElementById('input-add-official-track');
  if (formAddOfficialTrack) {
    bindImeSafeEnterSubmit(inputAddOfficialTrack, formAddOfficialTrack, () => !isAddingOfficialTrack);
    formAddOfficialTrack.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (isAddingOfficialTrack) return;
      const pl = getSelectedOfficialPlaylist();
      const query = inputAddOfficialTrack ? inputAddOfficialTrack.value.trim() : '';
      if (!pl) return;
      if (!query) {
        showToast('請輸入歌曲名稱、關鍵字或網址', 'warning');
        return;
      }

      isAddingOfficialTrack = true;
      const submitBtn = document.getElementById('btn-add-official-track');
      const statusBox = document.getElementById('official-add-status');
      const origBtnHtml = submitBtn ? submitBtn.innerHTML : '';
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.setAttribute('aria-busy', 'true');
        submitBtn.innerHTML = `${uiIcon('hourglass')}<span>新增中...</span>`;
      }
      if (statusBox) statusBox.hidden = false;
      const loadingToast = showToast('新增中...，正在解析曲目資訊', 'info', {
        persistent: true,
        loading: true,
        silentAria: true,
      });

      try {
        const res = await fetch(`/api/panel/owner/official-playlists/${encodeURIComponent(pl.id)}/add-track`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query }),
        });
        const data = await res.json();
        if (loadingToast) loadingToast.dismiss(true);
        if (res.ok && (data.status === 'ok' || data.status === 'warning')) {
          if (inputAddOfficialTrack) inputAddOfficialTrack.value = '';
          applyOfficialPlaylistsResponse(data);
          const updated = getSelectedOfficialPlaylist();
          const count = updated && Array.isArray(updated.tracks) ? updated.tracks.length : 0;
          if (data.status === 'ok' && count > 0) {
            officialTracksPage = Math.ceil(count / PERSONAL_TRACKS_PAGE_SIZE);
            renderOfficialTracksList();
          }
          showToast(data.message || '已加入官方歌單', data.status === 'warning' ? 'warning' : 'success');
        } else {
          showToast(data.message || '加入官方歌單失敗', 'error');
        }
      } catch (err) {
        showToast('連線錯誤，請稍後再試', 'error');
      } finally {
        if (loadingToast) loadingToast.dismiss(true);
        isAddingOfficialTrack = false;
        if (statusBox) statusBox.hidden = true;
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.removeAttribute('aria-busy');
          submitBtn.innerHTML = origBtnHtml;
        }
      }
    });
  }

  // 複製個人檔案專屬網址按鈕
  const btnCopyPersonalProfileUrl = document.getElementById('btn-copy-personal-profile-url');
  if (btnCopyPersonalProfileUrl) {
    btnCopyPersonalProfileUrl.addEventListener('click', async () => {
      const relUrl = btnCopyPersonalProfileUrl.getAttribute('data-profile-url') || '/profile';
      const origin = (window.location && window.location.origin) ? window.location.origin : '';
      const fullUrl = relUrl.startsWith('http') ? relUrl : `${origin}${relUrl}`;
      try {
        await navigator.clipboard.writeText(fullUrl);
        showToast(`已複製個人檔案網址：${fullUrl}`, 'success');
      } catch (_) {
        showToast(`您的個人檔案網址：${fullUrl}`, 'info');
      }
    });
  }

  // ---------- 深層錨點路由解析與重新整理還原 ----------
  function applyLocationRoute() {
    const rawPath = String((window.location && window.location.pathname) || '/panel').toLowerCase();
    const hash = String((window.location && window.location.hash) || '');

    const guildMatch = hash.match(/^#guild-(\d+)(?:[\/-]([a-z0-9-]+))?$/i);
    if (guildMatch) {
      const targetGid = guildMatch[1];
      const tabSlug = (guildMatch[2] || '').toLowerCase();
      const initialTab = SLUG_TO_GUILD_TAB[tabSlug] || 'tab-welcome';
      const targetChip = document.querySelector(`.server-chip[data-guild-id="${targetGid}"]`);
      if (targetChip) {
        selectGuild(targetChip, { initialTab, updateUrl: true, push: false });
        return;
      }
    }

    if (hash === '#saved-playlists') {
      openSettingsViewForPersonal('tab-personal', { updateUrl: true, push: false, scrollTarget: 'personal-saved-card' });
      return;
    }
    if (hash === '#personal' || hash === '#playlist') {
      openSettingsViewForPersonal('tab-personal', { updateUrl: true, push: false });
      return;
    }
    if (hash === '#profile') {
      openSettingsViewForPersonal('tab-personal-profile', { updateUrl: true, push: false });
      return;
    }

    const isOwnerHash = hash === '#owner' || hash.startsWith('#owner-') || (rawPath.startsWith('/panel/owner') && hash.length > 1);
    if (isOwnerHash) {
      if (hash === '#profile-applications' || hash === '#owner-profile-applications') {
        openSettingsViewForOwner('owner-sub-profile-auth', {
          updateUrl: true,
          push: false,
          scrollSectionId: 'owner-profile-applications-section',
        });
        return;
      }
      const slug = hash === '#owner' ? '' : hash.replace(/^#(?:owner-)?/i, '').toLowerCase();
      const targetSubtab = SLUG_TO_OWNER_SUBTAB[slug] || null;
      openSettingsViewForOwner(targetSubtab, { updateUrl: true, push: false });
      return;
    }

    if (rawPath.startsWith('/panel/personal')) {
      openSettingsViewForPersonal('tab-personal-profile', { updateUrl: true, push: false });
      return;
    }
    if (rawPath.startsWith('/panel/owner')) {
      openSettingsViewForOwner(null, { updateUrl: true, push: false });
      return;
    }
    if (rawPath.startsWith('/panel/guild')) {
      openGuildSelectionView({ updateUrl: false, push: false });
      return;
    }
    if (viewPanelHome) {
      openPanelHome({ updateUrl: false, push: false });
    }
  }

  // ---------- 側欄分類摺疊 ----------
  // 桌面（> 900px 且有滑鼠）：側欄平常是圖示軌道，游標停留或鍵盤聚焦時浮出展開，離開後自動收回。
  // 手機（≤ 900px）：分類清單預設收起，只顯示一列「目前分類」，點開才展開完整清單，選好後自動收回。
  function initSidebarCollapse() {
    if (typeof document.querySelector !== 'function') return;
    const sidebar = document.getElementById('panel-sidebar');
    if (!sidebar || !sidebar.classList) return;
    const grid = document.querySelector('.panel-content-grid');

    const navToggle = document.getElementById('btn-sidebar-nav-toggle');
    const toggleIcon = document.getElementById('sidebar-nav-toggle-icon');
    const toggleGroup = document.getElementById('sidebar-nav-toggle-group');
    const toggleLabel = document.getElementById('sidebar-nav-toggle-label');
    const NAV_BUTTON_SELECTOR = '.nav-tab, .personal-subtab-btn, .owner-subtab-btn';
    const PEEK_OPEN_DELAY = 120;   // 游標掠過不誤觸展開
    const PEEK_CLOSE_DELAY = 260;  // 游標短暫滑出不立刻收回
    const peekMedia = typeof window.matchMedia === 'function'
      ? window.matchMedia('(min-width: 901px) and (hover: hover) and (pointer: fine)')
      : null;
    let peekTimer = null;

    const buttonLabel = (btn) => {
      const span = btn && btn.querySelector ? btn.querySelector('span:not(.tab-icon)') : null;
      return span ? String(span.textContent || '').trim() : '';
    };

    function setPeek(isOpen) {
      clearTimeout(peekTimer);
      peekTimer = null;
      const isPeek = Boolean(isOpen && peekMedia && peekMedia.matches);
      sidebar.classList.toggle('is-peek', isPeek);
      if (grid) grid.classList.toggle('is-sidebar-peek', isPeek);
    }

    function schedulePeek(isOpen, delay) {
      clearTimeout(peekTimer);
      peekTimer = setTimeout(() => setPeek(isOpen), delay);
    }

    sidebar.addEventListener('mouseenter', () => schedulePeek(true, PEEK_OPEN_DELAY));
    sidebar.addEventListener('mouseleave', () => schedulePeek(false, PEEK_CLOSE_DELAY));
    sidebar.addEventListener('focusin', () => setPeek(true));
    sidebar.addEventListener('focusout', (e) => {
      const next = e ? e.relatedTarget : null;
      if (next && typeof sidebar.contains === 'function' && sidebar.contains(next)) return;
      if (typeof sidebar.matches === 'function' && sidebar.matches(':hover')) return;
      setPeek(false);
    });
    if (peekMedia && typeof peekMedia.addEventListener === 'function') {
      peekMedia.addEventListener('change', () => setPeek(false));
    }

    function currentNav() {
      if (viewServerSettings && viewServerSettings.classList.contains('owner-mode')) {
        return document.getElementById('sidebar-owner-nav');
      }
      if (viewServerSettings && viewServerSettings.classList.contains('personal-mode')) {
        return document.getElementById('sidebar-personal-nav');
      }
      return document.getElementById('sidebar-server-nav');
    }

    function syncNavToggle() {
      if (!navToggle) return;
      const nav = currentNav();
      navToggle.hidden = !nav;
      if (!nav) return;
      navToggle.setAttribute('aria-controls', nav.id);
      const active = nav.querySelector('.nav-tab.active, .personal-subtab-btn.active, .owner-subtab-btn.active')
        || nav.querySelector(NAV_BUTTON_SELECTOR);
      if (!active) return;
      const iconEl = active.querySelector('.tab-icon');
      if (toggleIcon) toggleIcon.innerHTML = iconEl ? iconEl.innerHTML : '';
      const group = active.closest ? active.closest('.sidebar-owner-group') : null;
      const groupLabel = group ? group.querySelector('.sidebar-group-label') : null;
      if (toggleGroup) toggleGroup.textContent = groupLabel ? String(groupLabel.textContent || '').trim() : '';
      if (toggleLabel) toggleLabel.textContent = buttonLabel(active);
    }

    function setNavOpen(isOpen) {
      sidebar.classList.toggle('is-nav-open', isOpen);
      if (navToggle) {
        navToggle.setAttribute('aria-expanded', String(isOpen));
        navToggle.setAttribute('aria-label', `${isOpen ? '收起' : '展開'}設定分類，目前為 ${toggleLabel ? toggleLabel.textContent : ''}`);
      }
    }

    if (navToggle) {
      navToggle.addEventListener('click', () => setNavOpen(!sidebar.classList.contains('is-nav-open')));
    }

    // 點選分類後（各按鈕自己的處理先執行完）收回清單並更新目前分類
    sidebar.addEventListener('click', (e) => {
      const target = e && e.target && e.target.closest ? e.target.closest(NAV_BUTTON_SELECTOR) : null;
      if (!target) return;
      syncNavToggle();
      setNavOpen(false);
    });

    document.addEventListener('click', (e) => {
      if (!sidebar.classList.contains('is-nav-open')) return;
      if (e && e.target && typeof sidebar.contains === 'function' && sidebar.contains(e.target)) return;
      setNavOpen(false);
    });

    document.addEventListener('keydown', (e) => {
      if (!e || e.key !== 'Escape') return;
      if (sidebar.classList.contains('is-peek')) setPeek(false);
      if (!sidebar.classList.contains('is-nav-open')) return;
      setNavOpen(false);
      if (navToggle && typeof navToggle.focus === 'function') navToggle.focus();
    });

    // 分頁由網址、返回鍵或程式切換時也要同步目前分類；切換模式（伺服器／個人／管理員）一律收回清單
    if (typeof MutationObserver === 'function') {
      new MutationObserver(syncNavToggle).observe(sidebar, { subtree: true, attributes: true, attributeFilter: ['class'] });
      if (viewServerSettings) {
        new MutationObserver(() => {
          setNavOpen(false);
          syncNavToggle();
        }).observe(viewServerSettings, { attributes: true, attributeFilter: ['class'] });
      }
    }

    syncNavToggle();
    setNavOpen(false);
  }

  initSidebarCollapse();

  // ---------- 初始化動作 ----------
  document.addEventListener('DOMContentLoaded', () => {
    applyLocationRoute();
  });

  if (typeof window.addEventListener === 'function') {
    window.addEventListener('popstate', applyLocationRoute);
    window.addEventListener('hashchange', applyLocationRoute);
  }
})();

