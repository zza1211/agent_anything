(function () {
  'use strict';

  const POLL_MS = 3000;
  const GET_TIMEOUT_MS = 6500;
  const POST_TIMEOUT_MS = 15000;
  const GOAL_MIN = 5;
  const GOAL_MAX = 1800;
  const RULE_MIN = 2;
  const RULE_MAX = 300;
  const EXAMPLE_GOAL = '请使用可用执行工具研究合成中文技术条款的检索策略：围绕数据出境、个人信息保护与网络安全等级保护，构造不含真实主体信息的合成条款，对比关键词检索与条款结构检索在开发集、复验集上的命中率，并报告基线、每轮参数、证据与可复用方案。';

  const STATUS_META = Object.freeze({
    todo: { label: '待办' },
    in_progress: { label: '进行中' },
    blocked: { label: '受阻' },
    done: { label: '已完成' },
    cancelled: { label: '已取消' },
    in_review: { label: '复核中' },
    backlog: { label: '待规划' }
  });

  const MODE_META = Object.freeze({
    study: { label: '技术研判', glyph: '研' },
    research: { label: '检索实验', glyph: '实' }
  });

  const SCOPE_META = Object.freeze({
    all: { label: '全部新任务' },
    study: { label: '技术研判' },
    research: { label: '检索实验' }
  });

  const AGENT_STATUS_LABELS = Object.freeze({
    active: '活跃',
    idle: '待命',
    running: '执行中',
    working: '执行中',
    busy: '协作中',
    in_progress: '协作中',
    executing: '执行中',
    ready: '就绪',
    available: '可用',
    online: '在线',
    offline: '离线',
    blocked: '受阻',
    error: '异常',
    failed: '异常',
    done: '已完成',
    completed: '已完成',
    todo: '待办'
  });

  class ApiError extends Error {
    constructor(message, status, code) {
      super(message);
      this.name = 'ApiError';
      this.status = status || 0;
      this.code = code || 'http';
    }
  }

  const state = {
    data: null,
    selectedGoalId: null,
    view: 'workspace',
    expanded: new Set(),
    pollInProgress: false,
    pollQueued: false,
    pollTimer: null,
    lastSuccessAt: null,
    pollError: null,
    initialError: null,
    listSig: '',
    detailSig: '',
    emptySig: '',
    rulesSig: '',
    previousSig: null,
    ruleSourceSig: null,
    pendingIdentifier: null,
    pendingIdentifierAttempts: 0,
    goalSubmitting: false,
    ruleSubmitting: false,
    revokeSubmitting: false,
    revokeRuleId: null,
    goalAttempt: null
  };

  const dom = {};

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  function init() {
    cacheElements();
    bindEvents();
    setGoalMode('study');
    updateGoalCharCount();
    updateRuleCharCount();
    setView('workspace', { scroll: false });
    setSyncState('loading');
    void refreshState();
  }

  function byId(id) {
    const node = document.getElementById(id);
    if (!node) throw new Error('缺少页面节点：' + id);
    return node;
  }

  function cacheElements() {
    dom.appShell = byId('app-shell');
    dom.navWorkspace = byId('nav-workspace');
    dom.navPrinciples = byId('nav-principles');
    dom.navRuleCount = byId('nav-rule-count');
    dom.modelName = byId('model-name');
    dom.syncState = byId('sync-state');
    dom.syncText = byId('sync-text');

    dom.goalCount = byId('goal-count');
    dom.openGoalDialog = byId('open-goal-dialog');
    dom.goalListLoading = byId('goal-list-loading');
    dom.goalList = byId('goal-list');
    dom.goalListEmpty = byId('goal-list-empty');
    dom.boardLink = byId('board-link');

    dom.connectionStrip = byId('connection-strip');
    dom.connectionText = byId('connection-text');
    dom.retryPoll = byId('retry-poll');
    dom.workspaceView = byId('workspace-view');
    dom.detailLoading = byId('detail-loading');
    dom.detailEmpty = byId('detail-empty');
    dom.goalDetail = byId('goal-detail');

    dom.principlesView = byId('principles-view');
    dom.jumpRuleComposer = byId('jump-rule-composer');
    dom.rulesActiveCount = byId('rules-active-count');
    dom.rulesRevokedCount = byId('rules-revoked-count');
    dom.rulesSummary = byId('rules-summary');
    dom.ruleForm = byId('rule-form');
    dom.ruleText = byId('rule-text');
    dom.ruleCount = byId('rule-count');
    dom.ruleScope = byId('rule-scope');
    dom.ruleSource = byId('rule-source');
    dom.ruleError = byId('rule-error');
    dom.ruleSubmit = byId('rule-submit');
    dom.ruleSubmitLabel = byId('rule-submit-label');
    dom.rulesLoading = byId('rules-loading');
    dom.ruleList = byId('rule-list');
    dom.ruleEmpty = byId('rule-empty');

    dom.goalDialog = byId('goal-dialog');
    dom.goalForm = byId('goal-form');
    dom.goalFormScroll = byId('goal-form-scroll');
    dom.goalClose = byId('goal-close');
    dom.goalText = byId('goal-text');
    dom.goalCharCount = byId('goal-char-count');
    dom.goalExampleBtn = byId('goal-example-btn');
    dom.goalPrevious = byId('goal-previous');
    dom.goalPreviousHint = byId('goal-previous-hint');
    dom.goalError = byId('goal-error');
    dom.goalCancel = byId('goal-cancel');
    dom.goalSubmit = byId('goal-submit');
    dom.goalSubmitLabel = byId('goal-submit-label');
    dom.goalModeInputs = Array.from(document.querySelectorAll('input[name="goal-mode"]'));

    dom.revokeDialog = byId('revoke-dialog');
    dom.revokeClose = byId('revoke-close');
    dom.revokeRuleQuote = byId('revoke-rule-quote');
    dom.revokeRuleMeta = byId('revoke-rule-meta');
    dom.revokeError = byId('revoke-error');
    dom.revokeCancel = byId('revoke-cancel');
    dom.revokeConfirm = byId('revoke-confirm');
    dom.revokeConfirmLabel = byId('revoke-confirm-label');

    dom.toastRegion = byId('toast-region');
  }

  function bindEvents() {
    dom.navWorkspace.addEventListener('click', function () {
      setView('workspace', { scroll: true });
    });
    dom.navPrinciples.addEventListener('click', function () {
      setView('principles', { scroll: true });
    });

    dom.openGoalDialog.addEventListener('click', function () {
      openGoalDialog();
    });
    dom.goalExampleBtn.addEventListener('click', fillResearchExample);
    dom.goalForm.addEventListener('submit', handleGoalSubmit);
    dom.goalText.addEventListener('input', function () {
      updateGoalCharCount();
      clearFieldError(dom.goalText, dom.goalError);
    });
    dom.goalModeInputs.forEach(function (input) {
      input.addEventListener('change', syncGoalModeStyles);
    });
    dom.goalPrevious.addEventListener('change', updateGoalPreviousHint);
    dom.goalClose.addEventListener('click', closeGoalDialog);
    dom.goalCancel.addEventListener('click', closeGoalDialog);
    dom.goalDialog.addEventListener('cancel', function (event) {
      if (state.goalSubmitting) event.preventDefault();
    });
    dom.goalDialog.addEventListener('close', syncDialogBodyClass);
    dom.goalDialog.addEventListener('click', function (event) {
      if (event.target === dom.goalDialog && !state.goalSubmitting) closeGoalDialog();
    });

    dom.jumpRuleComposer.addEventListener('click', function () {
      focusRuleComposer();
    });
    dom.ruleForm.addEventListener('submit', handleRuleSubmit);
    dom.ruleText.addEventListener('input', function () {
      updateRuleCharCount();
      clearFieldError(dom.ruleText, dom.ruleError);
    });
    dom.ruleScope.addEventListener('change', function () {
      clearFieldError(dom.ruleText, dom.ruleError);
    });
    dom.ruleSource.addEventListener('change', function () {
      clearFieldError(dom.ruleText, dom.ruleError);
    });
    dom.ruleList.addEventListener('click', handleRuleListClick);

    dom.revokeClose.addEventListener('click', closeRevokeDialog);
    dom.revokeCancel.addEventListener('click', closeRevokeDialog);
    dom.revokeConfirm.addEventListener('click', handleRevokeConfirm);
    dom.revokeDialog.addEventListener('cancel', function (event) {
      if (state.revokeSubmitting) event.preventDefault();
    });
    dom.revokeDialog.addEventListener('close', syncDialogBodyClass);
    dom.revokeDialog.addEventListener('click', function (event) {
      if (event.target === dom.revokeDialog && !state.revokeSubmitting) closeRevokeDialog();
    });

    dom.retryPoll.addEventListener('click', function () {
      void refreshState({ manual: true });
    });
    dom.goalList.addEventListener('click', handleGoalListClick);
    dom.goalDetail.addEventListener('click', handleDetailClick);
    dom.detailEmpty.addEventListener('click', handleDetailEmptyClick);

    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) void refreshState();
    });
    window.addEventListener('online', function () {
      if (!document.hidden) void refreshState();
    });
  }

  /* ---------- 通用小工具 ---------- */

  function makeEl(tag, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    for (let index = 2; index < arguments.length; index += 1) {
      appendContent(node, arguments[index]);
    }
    return node;
  }

  function appendContent(parent, content) {
    if (content === null || content === undefined || content === false) return;
    if (Array.isArray(content)) {
      content.forEach(function (item) {
        appendContent(parent, item);
      });
      return;
    }
    if (content instanceof Node) {
      parent.appendChild(content);
      return;
    }
    parent.appendChild(document.createTextNode(String(content)));
  }

  function createOption(label, value) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    return option;
  }

  function readString(value, fallback) {
    if (typeof value === 'string') return value;
    if (value === null || value === undefined) return fallback === undefined ? '' : fallback;
    return String(value);
  }

  function finiteNumberOrNull(value) {
    if (value === null || value === undefined || value === '') return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function shorten(text, max) {
    const chars = Array.from(readString(text).replace(/\s+/g, ' ').trim());
    if (chars.length <= max) return chars.join('');
    return chars.slice(0, max).join('') + '…';
  }

  function firstSentence(text) {
    const trimmed = readString(text).trim();
    if (!trimmed) return '';
    const match = trimmed.match(/^[^。！？!?\n]+[。！？!?]?/);
    return match ? match[0].trim() : trimmed;
  }

  function pad2(value) {
    return String(value).padStart(2, '0');
  }

  function formatDateTime(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) {
      const text = readString(value).trim();
      return text || '时间未记录';
    }
    return date.getFullYear() + '-' + pad2(date.getMonth() + 1) + '-' + pad2(date.getDate()) + ' ' + pad2(date.getHours()) + ':' + pad2(date.getMinutes());
  }

  function formatClock(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return '--:--:--';
    return pad2(date.getHours()) + ':' + pad2(date.getMinutes()) + ':' + pad2(date.getSeconds());
  }

  function formatScore(score) {
    if (typeof score !== 'number' || !Number.isFinite(score)) return '—';
    return score.toFixed(3);
  }

  function formatParamValue(value) {
    if (value === null) return 'null';
    if (typeof value === 'string') return value.length ? value : '（空）';
    if (typeof value === 'number' || typeof value === 'boolean') return String(value);
    try {
      const serialised = JSON.stringify(value);
      return serialised === undefined ? String(value) : serialised;
    } catch (error) {
      return String(value);
    }
  }

  function createUuid() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return window.crypto.randomUUID();
    }
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, function (byte) {
      return byte.toString(16).padStart(2, '0');
    }).join('');
    return hex.slice(0, 8) + '-' + hex.slice(8, 12) + '-' + hex.slice(12, 16) + '-' + hex.slice(16, 20) + '-' + hex.slice(20);
  }

  function prefersReducedMotion() {
    return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }

  function scrollPageTop() {
    window.scrollTo({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  }

  function captureFocusKey(container) {
    const active = document.activeElement;
    if (active && active instanceof HTMLElement && container.contains(active)) {
      return active.dataset.focusKey || null;
    }
    return null;
  }

  function restoreFocusKey(container, key) {
    if (!key) return;
    const nodes = container.querySelectorAll('[data-focus-key]');
    for (let index = 0; index < nodes.length; index += 1) {
      const node = nodes[index];
      if (node.dataset.focusKey === key) {
        try {
          node.focus({ preventScroll: true });
        } catch (error) {
          node.focus();
        }
        return;
      }
    }
  }

  function showError(node, message) {
    node.textContent = message;
    node.hidden = false;
  }

  function clearFormError(node) {
    node.textContent = '';
    node.hidden = true;
  }

  function setFieldError(input, errorNode, message) {
    input.setAttribute('aria-invalid', 'true');
    showError(errorNode, message);
  }

  function clearFieldError(input, errorNode) {
    input.removeAttribute('aria-invalid');
    clearFormError(errorNode);
  }

  function revealGoalError() {
    if (dom.goalError.hidden) return;
    try {
      dom.goalError.scrollIntoView({ block: 'nearest' });
    } catch (error) {
      // 滚动仅为辅助提示，失败时错误文案仍会保留在表单内。
    }
  }

  function getSelectedGoal() {
    if (!state.data) return null;
    return state.data.goals.find(function (goal) {
      return goal.id === state.selectedGoalId;
    }) || null;
  }

  function getRuleById(ruleId) {
    if (!state.data) return null;
    return state.data.rules.find(function (rule) {
      return rule.id === ruleId;
    }) || null;
  }

  function getStatusMeta(status, rawStatus) {
    if (STATUS_META[status]) return STATUS_META[status];
    const raw = readString(rawStatus).trim();
    return { label: raw && raw !== 'unknown' ? raw : '未知' };
  }

  function getModeMeta(mode) {
    return MODE_META[mode] || MODE_META.study;
  }

  function getScopeMeta(scope) {
    return SCOPE_META[scope] || SCOPE_META.all;
  }

  function getAgentTone(status) {
    const key = readString(status).trim().toLowerCase();
    if (['active', 'running', 'working', 'busy', 'in_progress', 'executing'].indexOf(key) !== -1) return 'active';
    if (['idle', 'ready', 'available', 'online', 'waiting', 'todo'].indexOf(key) !== -1) return 'idle';
    if (['blocked', 'error', 'failed', 'offline', 'paused'].indexOf(key) !== -1) return 'alert';
    return 'neutral';
  }

  function getAgentStatusLabel(status) {
    const raw = readString(status).trim();
    return AGENT_STATUS_LABELS[raw.toLowerCase()] || raw || '未知';
  }

  function sortTrials(trials) {
    return trials.slice().sort(function (a, b) {
      return (a.round - b.round) || (a.order - b.order);
    });
  }

  function isHttpUrl(value) {
    try {
      const url = new URL(value);
      return url.protocol === 'http:' || url.protocol === 'https:';
    } catch (error) {
      return false;
    }
  }

  function safeHttpUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(value, window.location.origin);
      if (url.protocol === 'http:' || url.protocol === 'https:') return url.href;
    } catch (error) {
      return null;
    }
    return null;
  }

  function getBoardUrl() {
    if (!state.data || !state.data.board) return null;
    return safeHttpUrl(state.data.board);
  }

  function getIssueUrl(identifier) {
    if (!state.data || !state.data.board || !identifier) return null;
    const base = state.data.board.replace(/\/+$/, '');
    if (!base) return null;
    return safeHttpUrl(base + '/issues/' + encodeURIComponent(identifier));
  }

  /* ---------- 接口与轮询 ---------- */

  function translateFetchError(error) {
    if (error && error.name === 'AbortError') {
      return new ApiError('请求超时，请稍后重试。', 0, 'timeout');
    }
    return new ApiError('无法连接主脑服务，请检查连接后重试。', 0, 'network');
  }

  async function requestJson(path, options) {
    const config = options || {};
    const method = config.method || 'GET';
    const timeoutMs = config.timeoutMs || POST_TIMEOUT_MS;
    const controller = new AbortController();
    const timer = window.setTimeout(function () {
      controller.abort();
    }, timeoutMs);
    const headers = { Accept: 'application/json' };
    const init = {
      method: method,
      headers: headers,
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller.signal
    };
    if (config.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      headers['X-Director'] = '1';
      init.body = JSON.stringify(config.body);
    }

    try {
      let response;
      try {
        response = await fetch(path, init);
      } catch (error) {
        throw translateFetchError(error);
      }

      let data = null;
      let parseFailed = false;
      try {
        data = await response.json();
      } catch (error) {
        if (error && error.name === 'AbortError') {
          throw new ApiError('请求超时，请稍后重试。', 0, 'timeout');
        }
        parseFailed = true;
      }

      if (!response.ok) {
        const message = data && typeof data.error === 'string' && data.error.trim()
          ? data.error.trim().slice(0, 600)
          : '请求失败（HTTP ' + response.status + '）。';
        throw new ApiError(message, response.status, 'http');
      }
      if (parseFailed || data === null || typeof data !== 'object' || Array.isArray(data)) {
        throw new ApiError('服务返回了无法识别的数据，请稍后重试。', response.status, 'format');
      }
      return data;
    } finally {
      window.clearTimeout(timer);
    }
  }

  function ensurePostOk(data) {
    if (data && data.ok === true) return data;
    const message = data && typeof data.error === 'string' && data.error.trim()
      ? data.error.trim().slice(0, 600)
      : '服务未确认操作成功，请稍后重试。';
    throw new ApiError(message, 200, 'format');
  }

  function describeError(error, fallback) {
    if (error instanceof ApiError && error.message) return error.message;
    return fallback;
  }

  function normalizeState(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw) || !Array.isArray(raw.goals) || !Array.isArray(raw.rules)) {
      throw new ApiError('主脑返回的数据格式异常，请稍后重试。', 0, 'format');
    }

    const agents = Array.isArray(raw.agents) ? raw.agents.filter(function (agent) {
      return agent && typeof agent === 'object';
    }).map(function (agent) {
      return {
        name: readString(agent.name).trim() || '未命名成员',
        role: readString(agent.role).trim() || '协作成员',
        status: readString(agent.status).trim() || '未知',
        model: readString(agent.model).trim() || '未注明模型'
      };
    }) : [];

    const rules = raw.rules.filter(function (rule) {
      return rule && typeof rule === 'object';
    }).map(function (rule) {
      const id = finiteNumberOrNull(rule.id);
      return {
        id: id,
        text: readString(rule.text),
        source: readString(rule.source).trim() || '本人',
        scope: rule.scope === 'study' || rule.scope === 'research' ? rule.scope : 'all',
        active: Boolean(rule.active)
      };
    }).filter(function (rule) {
      return rule.id !== null;
    });

    const goals = raw.goals.filter(function (goal) {
      if (!goal || typeof goal !== 'object') return false;
      if (typeof goal.id === 'string') return goal.id.length > 0;
      return typeof goal.id === 'number' && Number.isFinite(goal.id);
    }).map(function (goal) {
      const status = Object.prototype.hasOwnProperty.call(STATUS_META, goal.status) ? goal.status : 'unknown';
      const used = Array.isArray(goal.used) ? goal.used.map(function (id) {
        return finiteNumberOrNull(id);
      }).filter(function (id) {
        return id !== null;
      }) : [];

      const children = Array.isArray(goal.children) ? goal.children.filter(function (child) {
        return child && typeof child === 'object';
      }).map(function (child) {
        return {
          identifier: readString(child.identifier).trim(),
          role: readString(child.role).trim(),
          status: Object.prototype.hasOwnProperty.call(STATUS_META, child.status) ? child.status : 'unknown',
          rawStatus: readString(child.status).trim(),
          task: readString(child.task),
          answer: readString(child.answer)
        };
      }) : [];

      const trials = Array.isArray(goal.trials) ? goal.trials.filter(function (trial) {
        return trial && typeof trial === 'object';
      }).map(function (trial, index) {
        const round = finiteNumberOrNull(trial.round);
        const score = finiteNumberOrNull(trial.score);
        const split = trial.split === 'confirm' || trial.split === 'dev' ? trial.split : 'unknown';
        return {
          round: round === null ? index + 1 : round,
          hypothesis: readString(trial.hypothesis),
          params: trial.params && typeof trial.params === 'object' && !Array.isArray(trial.params) ? trial.params : {},
          split: split,
          rawSplit: readString(trial.split).trim(),
          score: score,
          hits: finiteNumberOrNull(trial.hits),
          total: finiteNumberOrNull(trial.total),
          evidence: readString(trial.evidence),
          baseline: Boolean(trial.baseline),
          order: index
        };
      }) : [];

      return {
        id: String(goal.id),
        identifier: readString(goal.identifier).trim(),
        goal: readString(goal.goal),
        mode: goal.mode === 'research' ? 'research' : 'study',
        status: status,
        rawStatus: readString(goal.status).trim(),
        created_at: readString(goal.created_at),
        plan: readString(goal.plan),
        used: used,
        impact: readString(goal.impact),
        answer: readString(goal.answer),
        children: children,
        trials: trials,
        note: readString(goal.note),
        candidate: readString(goal.candidate),
        previous: readString(goal.previous).trim()
      };
    });

    return {
      board: readString(raw.board).trim(),
      model: readString(raw.model).trim(),
      agents: agents,
      rules: rules,
      goals: goals
    };
  }

  function scheduleNextPoll(delay) {
    if (state.pollTimer !== null) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
    state.pollTimer = window.setTimeout(function () {
      state.pollTimer = null;
      if (document.hidden) {
        scheduleNextPoll(POLL_MS);
        return;
      }
      void refreshState();
    }, typeof delay === 'number' ? delay : POLL_MS);
  }

  async function refreshState(options) {
    const config = options || {};
    if (state.pollInProgress) {
      state.pollQueued = true;
      return;
    }

    state.pollInProgress = true;
    if (state.pollTimer !== null) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
    dom.retryPoll.disabled = true;
    if (config.manual) setSyncState('loading', '正在重试…');

    try {
      const raw = await requestJson('/api/state', { timeoutMs: GET_TIMEOUT_MS });
      const next = normalizeState(raw);
      const hadDataError = Boolean(state.data && state.pollError);

      state.data = next;
      state.initialError = null;
      state.pollError = null;
      state.lastSuccessAt = new Date();

      if (state.pendingIdentifier) {
        const target = next.goals.find(function (goal) {
          return goal.identifier === state.pendingIdentifier;
        });
        if (target) {
          state.selectedGoalId = target.id;
          state.pendingIdentifier = null;
          state.pendingIdentifierAttempts = 0;
        } else {
          state.pendingIdentifierAttempts += 1;
          if (state.pendingIdentifierAttempts >= 5) {
            state.pendingIdentifier = null;
            state.pendingIdentifierAttempts = 0;
          }
        }
      }

      if (!next.goals.some(function (goal) { return goal.id === state.selectedGoalId; })) {
        state.selectedGoalId = next.goals.length ? next.goals[0].id : null;
      }

      updateAllFromData();
      dom.connectionStrip.hidden = true;
      setSyncState('ok');
      if (hadDataError) showToast('已重新连接主脑，数据已同步。', 'success');
    } catch (error) {
      const fallback = config.manual ? '重试失败，请稍后再试。' : '读取主脑状态失败，请稍后再试。';
      const message = describeError(error, fallback);
      if (!(error instanceof ApiError)) console.error(error);
      state.pollError = message;
      if (!state.data) {
        state.initialError = message;
        handleInitialFailure(message);
      } else {
        setSyncState('error');
        showConnectionStrip(message);
      }
    } finally {
      state.pollInProgress = false;
      dom.retryPoll.disabled = false;
      if (state.pollQueued) {
        state.pollQueued = false;
        scheduleNextPoll(0);
      } else {
        scheduleNextPoll(POLL_MS);
      }
    }
  }

  function setSyncState(kind, overrideText) {
    dom.syncState.dataset.state = kind;
    let text = overrideText || '';
    if (!text) {
      if (kind === 'ok') {
        text = state.lastSuccessAt ? '已同步 ' + formatClock(state.lastSuccessAt) : '已同步';
      } else if (kind === 'error') {
        text = state.lastSuccessAt ? '同步中断 ' + formatClock(state.lastSuccessAt) : '连接失败';
      } else {
        text = '正在连接…';
      }
    }
    dom.syncText.textContent = text;
    dom.syncState.title = kind === 'ok'
      ? '主脑状态已同步：' + formatDateTime(state.lastSuccessAt)
      : kind === 'error'
        ? '同步失败' + (state.pollError ? '：' + state.pollError : '')
        : '正在读取主脑状态';
  }

  function showConnectionStrip(message) {
    dom.connectionStrip.hidden = false;
    const last = state.lastSuccessAt ? formatClock(state.lastSuccessAt) : '';
    dom.connectionText.textContent = (last ? '当前显示 ' + last + ' 同步的数据；' : '') + shorten(message, 96);
    dom.connectionStrip.title = message;
  }

  function handleInitialFailure(message) {
    dom.goalListLoading.hidden = true;
    dom.goalList.hidden = true;
    dom.goalListEmpty.hidden = false;
    dom.goalListEmpty.textContent = '暂时无法读取目标，连接恢复后会自动出现。';
    dom.detailLoading.hidden = true;
    dom.goalDetail.hidden = true;
    renderDetailEmpty('error', message);
    updateHeader();
    updateBoardLink();
    updateRulesView();
    setSyncState('error');
  }

  function updateAllFromData() {
    updateHeader();
    updateBoardLink();
    updateGoalList();
    updatePreviousOptions();
    updateRuleSourceOptions();
    updateWorkspace();
    updateRulesView();
    updateDocumentTitle();
  }

  function updateHeader() {
    if (state.data) {
      const model = state.data.model || '未配置';
      dom.modelName.textContent = model;
      dom.modelName.title = '当前主脑模型：' + model;
    } else if (state.initialError) {
      dom.modelName.textContent = '未连接';
      dom.modelName.title = '尚未连接到主脑';
    } else {
      dom.modelName.textContent = '读取中…';
      dom.modelName.title = '正在读取主脑模型';
    }
  }

  function updateBoardLink() {
    const url = getBoardUrl();
    if (url) {
      dom.boardLink.href = url;
      dom.boardLink.hidden = false;
    } else {
      dom.boardLink.hidden = true;
      dom.boardLink.removeAttribute('href');
    }
  }

  function updateDocumentTitle() {
    if (state.view === 'principles') {
      document.title = '纠偏与原则 · 主脑工作台';
      return;
    }
    const goal = getSelectedGoal();
    document.title = goal
      ? (goal.identifier || '目标') + ' · 主脑工作台'
      : '主脑工作台 · 个人主脑专属视图';
  }

  /* ---------- 视图切换与目标选择 ---------- */

  function setView(view, options) {
    if (view !== 'workspace' && view !== 'principles') return;
    const config = options || {};
    state.view = view;
    dom.workspaceView.hidden = view !== 'workspace';
    dom.principlesView.hidden = view !== 'principles';

    const workspaceActive = view === 'workspace';
    dom.navWorkspace.classList.toggle('is-active', workspaceActive);
    dom.navPrinciples.classList.toggle('is-active', !workspaceActive);
    if (workspaceActive) {
      dom.navWorkspace.setAttribute('aria-current', 'page');
      dom.navPrinciples.removeAttribute('aria-current');
    } else {
      dom.navPrinciples.setAttribute('aria-current', 'page');
      dom.navWorkspace.removeAttribute('aria-current');
    }
    updateDocumentTitle();
    if (config.scroll !== false) scrollPageTop();
  }

  function selectGoalById(goalId, options) {
    if (!state.data) return;
    const goal = state.data.goals.find(function (item) { return item.id === goalId; });
    if (!goal) return;
    const config = options || {};
    state.pendingIdentifier = null;
    state.pendingIdentifierAttempts = 0;
    state.selectedGoalId = goal.id;
    if (state.view !== 'workspace') setView('workspace', { scroll: false });
    updateGoalListSelection();
    updateWorkspace();
    updateDocumentTitle();
    if (config.scroll !== false) scrollPageTop();
  }

  function handleGoalListClick(event) {
    const target = event.target instanceof Element ? event.target.closest('.goal-item') : null;
    if (!target || !dom.goalList.contains(target)) return;
    selectGoalById(target.dataset.goalId, { scroll: true });
  }

  /* ---------- 目标列表 ---------- */

  function createStatusBadge(status, rawStatus) {
    const meta = getStatusMeta(status, rawStatus);
    const badge = makeEl('span', 'status-badge');
    badge.dataset.status = STATUS_META[status] ? status : 'unknown';
    const dot = makeEl('span', 'status-dot');
    dot.setAttribute('aria-hidden', 'true');
    badge.append(dot, makeEl('span', 'status-label', meta.label));
    return badge;
  }

  function populateGoalItem(item, goal) {
    const modeMeta = getModeMeta(goal.mode);
    const badge = createStatusBadge(goal.status, goal.rawStatus);
    const top = makeEl('span', 'goal-item-top');
    top.append(
      makeEl('span', 'goal-item-id', goal.identifier || '未编号'),
      makeEl('span', 'goal-item-mode', modeMeta.label)
    );
    const text = makeEl('span', 'goal-item-text', goal.goal.trim() || '未填写目标');
    const meta = makeEl('span', 'goal-item-meta');
    meta.append(badge);
    if (goal.children.length) {
      const doneCount = goal.children.filter(function (child) { return child.status === 'done'; }).length;
      meta.append(makeEl('span', 'goal-item-progress', '分工 ' + doneCount + '/' + goal.children.length));
    }
    item.replaceChildren(top, text, meta);
    item.dataset.goalId = goal.id;
    item.dataset.focusKey = 'goal-item:' + goal.id;
    item.setAttribute(
      'aria-label',
      '查看目标 ' + (goal.identifier || '未编号') + '：' + shorten(goal.goal, 58) + '，状态：' + getStatusMeta(goal.status, goal.rawStatus).label
    );
  }

  function createGoalItem(goal) {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'goal-item';
    populateGoalItem(item, goal);
    return item;
  }

  function updateGoalListSelection() {
    Array.from(dom.goalList.children).forEach(function (item) {
      const active = item.dataset.goalId === state.selectedGoalId;
      item.classList.toggle('is-active', active);
      if (active) {
        item.setAttribute('aria-current', 'true');
      } else {
        item.removeAttribute('aria-current');
      }
    });
  }

  function reconcileGoalList(goals) {
    const focusKey = captureFocusKey(dom.goalList);
    const existing = new Map();
    Array.from(dom.goalList.children).forEach(function (node) {
      if (node.dataset && node.dataset.goalId) existing.set(node.dataset.goalId, node);
    });
    const validIds = new Set(goals.map(function (goal) { return goal.id; }));
    Array.from(dom.goalList.children).forEach(function (node) {
      if (!node.dataset || !validIds.has(node.dataset.goalId)) node.remove();
    });

    goals.forEach(function (goal, index) {
      let item = existing.get(goal.id);
      if (!item) {
        item = createGoalItem(goal);
      } else {
        populateGoalItem(item, goal);
      }
      const at = dom.goalList.children[index] || null;
      if (at !== item) dom.goalList.insertBefore(item, at);
    });
    restoreFocusKey(dom.goalList, focusKey);
  }

  function updateGoalList() {
    if (!state.data) return;
    const goals = state.data.goals;
    dom.goalListLoading.hidden = true;
    dom.goalCount.textContent = String(goals.length);
    dom.goalCount.setAttribute('aria-label', '共 ' + goals.length + ' 个长期目标');

    const signature = JSON.stringify(goals.map(function (goal) {
      return {
        id: goal.id,
        identifier: goal.identifier,
        goal: goal.goal,
        mode: goal.mode,
        status: goal.status,
        rawStatus: goal.rawStatus,
        childCount: goal.children.length,
        childDone: goal.children.filter(function (child) { return child.status === 'done'; }).length
      };
    }));

    if (signature !== state.listSig) {
      reconcileGoalList(goals);
      state.listSig = signature;
    }

    dom.goalList.hidden = goals.length === 0;
    dom.goalListEmpty.hidden = goals.length > 0;
    if (goals.length === 0) {
      dom.goalListEmpty.textContent = '主脑还没有接手目标。从上方交办第一个长期目标。';
    }
    updateGoalListSelection();
  }

  function hasPreviousOptions() {
    return Array.from(dom.goalPrevious.options).some(function (option) {
      return option.value !== '';
    });
  }

  function updateGoalPreviousHint() {
    if (dom.goalPrevious.value && hasPreviousOptions()) {
      dom.goalPreviousHint.textContent = '将在所选已完成目标的基础上附加这次的新要求，主脑会带着前一轮结论继续推进。';
    } else {
      dom.goalPreviousHint.textContent = '在前一个目标的结论上附加新要求，不必从头再来。';
    }
  }

  function updatePreviousOptions() {
    const doneGoals = state.data ? state.data.goals.filter(function (goal) {
      return goal.status === 'done';
    }) : [];
    const signature = JSON.stringify(doneGoals.map(function (goal) {
      return [goal.id, goal.identifier, goal.goal];
    }));
    if (signature === state.previousSig) return;

    const previousValue = dom.goalPrevious.value;
    const options = [];
    if (doneGoals.length === 0) {
      options.push(createOption('暂无已完成目标可接续', ''));
    } else {
      options.push(createOption('不接续，新开一个目标', ''));
      doneGoals.forEach(function (goal) {
        options.push(createOption('接续 ' + (goal.identifier || '未编号') + ' · ' + shorten(goal.goal, 34), goal.id));
      });
    }
    dom.goalPrevious.replaceChildren.apply(dom.goalPrevious, options);
    const validPrevious = doneGoals.length > 0 && doneGoals.some(function (goal) { return goal.id === previousValue; });
    dom.goalPrevious.value = validPrevious ? previousValue : '';
    dom.goalPrevious.disabled = state.goalSubmitting || doneGoals.length === 0;
    state.previousSig = signature;
    updateGoalPreviousHint();
  }

  /* ---------- 详情上下文 ---------- */

  function resolveUsedRules(usedIds) {
    const seen = new Set();
    const resolved = [];
    usedIds.forEach(function (ruleId) {
      if (seen.has(ruleId)) return;
      seen.add(ruleId);
      const rule = state.data.rules.find(function (item) { return item.id === ruleId; }) || null;
      resolved.push({ id: ruleId, rule: rule });
    });
    return resolved;
  }

  function getNowText(goal) {
    switch (goal.status) {
      case 'in_progress': {
        const active = goal.children.find(function (child) { return child.status === 'in_progress'; })
          || goal.children.find(function (child) { return child.status === 'in_review'; });
        if (active) {
          const role = active.role || '协作成员';
          const identifierPart = active.identifier ? ' ' + active.identifier : '';
          const taskPart = shorten(active.task, 41);
          return '正与「' + role + '」推进' + identifierPart + (taskPart ? '：' + taskPart : '的任务。');
        }
        if (goal.plan.trim()) {
          const focus = firstSentence(goal.plan);
          if (focus) return '正在按规划推进：' + shorten(focus, 58);
        }
        return '正在组织团队分工，安排下一轮研判与验证。';
      }
      case 'in_review':
        return '正在复核团队回复与实验证据，准备收束最终判断。';
      case 'blocked':
        return goal.note.trim() ? '推进受阻：' + shorten(goal.note, 62) : '推进遇到阻碍，等待你的进一步判断。';
      case 'done':
        return goal.trials.length ? '已汇总团队结论与实测记录，可查看复验结果。' : '已汇总研判与核验意见，未进行新实验。';
      case 'cancelled':
        return '这个目标已取消，不再继续推进。';
      case 'backlog':
        return '已进入待规划队列，等待主脑安排优先级。';
      case 'todo':
        return '已登记，等待主脑接手拆解。';
      default:
        return goal.rawStatus ? '当前状态：' + shorten(goal.rawStatus, 48) : '主脑尚未提供当前动态。';
    }
  }

  function createExternalLink(href, className, label, focusKey) {
    const link = makeEl('a', className);
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    appendContent(link, label);
    const arrow = makeEl('span', 'external-arrow', '↗');
    arrow.setAttribute('aria-hidden', 'true');
    link.append(arrow, makeEl('span', 'sr-only', '（在新窗口打开）'));
    if (focusKey) link.dataset.focusKey = focusKey;
    return link;
  }

  function createSectionHead(index, title) {
    const head = makeEl('div', 'section-head');
    const group = makeEl('div', 'section-title-group');
    group.append(makeEl('span', 'section-index', index), makeEl('h2', null, title));
    head.append(group);
    return head;
  }

  function createPreviousLink(goal, focusKey) {
    const previousGoal = state.data.goals.find(function (item) {
      return item.identifier === goal.previous;
    });
    if (previousGoal) {
      const button = makeEl('button', 'inline-link', goal.previous);
      button.type = 'button';
      button.dataset.action = 'select-goal';
      button.dataset.goalId = previousGoal.id;
      button.dataset.focusKey = focusKey;
      return button;
    }
    const url = getIssueUrl(goal.previous);
    if (url) return createExternalLink(url, 'inline-link', goal.previous, focusKey);
    return makeEl('span', 'inline-link is-static', goal.previous);
  }

  function createPulseCell(label, value, unit, sub) {
    const cell = makeEl('div', 'pulse-cell');
    const valueLine = makeEl('div', 'pulse-value');
    valueLine.append(makeEl('span', 'pulse-number', value));
    if (unit) valueLine.append(makeEl('small', null, unit));
    const subLine = makeEl('div', 'pulse-sub', sub);
    subLine.title = sub;
    cell.append(makeEl('span', 'pulse-label', label), valueLine, subLine);
    return cell;
  }

  function createPulseGrid(goal, usedRules) {
    const grid = makeEl('div', 'pulse-grid');
    const children = goal.children;
    const doneChildren = children.filter(function (child) { return child.status === 'done'; }).length;
    const trials = sortTrials(goal.trials);
    const baselines = trials.filter(function (trial) { return trial.baseline; });
    const confirms = trials.filter(function (trial) { return trial.split === 'confirm'; });
    const latestConfirm = confirms.length ? confirms[confirms.length - 1] : null;

    const childrenSub = children.length
      ? '共 ' + children.length + ' 项子任务，' + doneChildren + ' 项完成'
      : '尚未拆出子任务';
    const trialsSub = trials.length
      ? '基线 ' + baselines.length + ' · 复验 ' + confirms.length
      : '尚无实验记录';
    let confirmSub = '等待复验结果';
    if (latestConfirm) {
      confirmSub = '第 ' + latestConfirm.round + ' 轮';
      if (latestConfirm.hits !== null && latestConfirm.total !== null) {
        confirmSub += ' · 命中 ' + latestConfirm.hits + '/' + latestConfirm.total;
      }
    }

    grid.append(
      createPulseCell('团队分工', children.length ? doneChildren + '/' + children.length : '—', children.length ? '项已回复' : '', childrenSub),
      goal.mode === 'study' ? createPulseCell('研判依据', goal.previous || '当前', '', goal.previous ? '已接续前轮材料' : '依据目标提供的材料') :
        createPulseCell('测量记录', trials.length ? String(trials.length) : '—', trials.length ? '项' : '', trialsSub),
      goal.mode === 'study' ? createPulseCell('独立复核', doneChildren ? '有回执' : '待回复', '', '仅技术研判，未做新实验') :
        createPulseCell('最新复验', latestConfirm ? formatScore(latestConfirm.score) : '—', '', confirmSub),
      createPulseCell('本次纠偏', String(usedRules.length), '条', usedRules.length ? '已进入本次判断' : '未引用长期原则')
    );
    return grid;
  }

  function createHero(goal, usedRules) {
    const hero = makeEl('header', 'hero');
    const top = makeEl('div', 'hero-top');
    const labels = makeEl('div', 'hero-labels');
    labels.append(makeEl('span', 'goal-id', goal.identifier || '未编号'));

    const modeMeta = getModeMeta(goal.mode);
    const modeBadge = makeEl('span', 'mode-badge');
    const glyph = makeEl('span', 'mode-glyph', modeMeta.glyph);
    glyph.setAttribute('aria-hidden', 'true');
    modeBadge.append(glyph, modeMeta.label);
    labels.append(modeBadge);
    top.append(labels);

    const right = makeEl('div', 'hero-right');
    const statusBlock = makeEl('span', 'hero-status');
    statusBlock.append(makeEl('span', 'status-caption', '当前状态'), createStatusBadge(goal.status, goal.rawStatus));
    right.append(statusBlock);
    const issueUrl = getIssueUrl(goal.identifier);
    if (issueUrl) {
      right.append(createExternalLink(issueUrl, 'hero-link', '在 Paperclip 查看', 'paperclip-goal'));
    } else {
      right.append(makeEl('span', 'hero-link hero-link-disabled', 'Paperclip 链接不可用'));
    }
    top.append(right);
    hero.append(top);

    const titleText = goal.goal.trim() || '（未填写目标）';
    const fullKey = 'goal-full::' + goal.id;
    const isFullOpen = state.expanded.has(fullKey);
    const canToggleTitle = titleText.length > 100;
    const title = makeEl('h1', 'goal-title' + (canToggleTitle && !isFullOpen ? ' is-clamped' : ''), titleText);
    title.id = 'goal-title';
    hero.append(title);

    if (canToggleTitle) {
      const toggle = makeEl('button', 'title-toggle');
      toggle.type = 'button';
      toggle.dataset.action = 'toggle-goal';
      toggle.dataset.expandKey = fullKey;
      toggle.dataset.focusKey = 'goal-title-toggle';
      toggle.setAttribute('aria-expanded', String(isFullOpen));
      toggle.setAttribute('aria-controls', 'goal-title');
      toggle.append(makeEl('span', 'disclosure-label', isFullOpen ? '收起目标' : '查看完整目标'));
      const chevron = makeEl('span', 'disclosure-chevron');
      chevron.setAttribute('aria-hidden', 'true');
      toggle.append(chevron);
      hero.append(toggle);
    }

    const meta = makeEl('div', 'hero-meta');
    meta.append(makeEl('span', 'hero-meta-item', '交办于 ' + formatDateTime(goal.created_at)));
    if (goal.previous) {
      const previousItem = makeEl('span', 'hero-meta-item');
      previousItem.append('接续自 ', createPreviousLink(goal, 'previous-link'));
      meta.append(previousItem);
    }
    hero.append(meta);

    const brain = makeEl('div', 'brain-now');
    brain.dataset.status = STATUS_META[goal.status] ? goal.status : 'unknown';
    brain.setAttribute('aria-label', '主脑当前动态');
    const orb = makeEl('span', 'brain-orb', '✦');
    orb.setAttribute('aria-hidden', 'true');
    const copy = makeEl('div', 'brain-now-copy');
    copy.append(makeEl('span', 'brain-now-label', '主脑现在'), makeEl('p', 'brain-now-text', getNowText(goal)));
    brain.append(orb, copy);
    hero.append(brain);
    hero.append(createPulseGrid(goal, usedRules));
    return hero;
  }

  function createAnswerCard(goal) {
    const card = makeEl('section', 'paper-card answer-card');
    const index = goal.status === 'done' ? '01 · 回复' : '01 · 当前回复';
    card.append(createSectionHead(index, '主脑回复'));
    const answer = goal.answer.trim();
    let placeholder = '暂无回复。';
    if (goal.status === 'in_progress') placeholder = '主脑还在推进，尚未形成最终回复。新的协作与实验进展会在这里出现。';
    else if (goal.status === 'blocked') placeholder = '主脑尚未形成回复，当前推进受阻。请查看下方手记，或前往 Paperclip 了解需要你判断的问题。';
    else if (goal.status === 'in_review') placeholder = '主脑正在复核团队回复与实验结果，最终答复尚未落定。';
    else if (goal.status === 'todo' || goal.status === 'backlog') placeholder = '目标已登记，等待主脑接手研判。';
    else if (goal.status === 'cancelled') placeholder = '目标已取消，没有形成回复。';
    else if (goal.status === 'done') placeholder = '主脑尚未留下文字回复。可以前往 Paperclip 查看完整执行记录。';
    const splitAt = answer.indexOf('\n', 65);
    if (answer.length > 540 && splitAt > 0 && splitAt < 480) {
      card.append(makeEl('p', 'answer-text', answer.slice(0,splitAt)));
      const more = makeEl('details', 'answer-more');
      const key = 'reply:' + goal.id;
      more.open = state.expanded.has(key);
      more.addEventListener('toggle', function () {
        if (more.open) state.expanded.add(key); else state.expanded.delete(key);
      });
      more.append(makeEl('summary','text-link','详细依据与下一步'),
                  makeEl('p','answer-text',answer.slice(splitAt).trim()));
      card.append(more);
    } else {
      card.append(makeEl('p', 'answer-text' + (answer ? '' : ' is-placeholder'), answer || placeholder));
    }
    return card;
  }

  function createPlanCard(goal, usedRules) {
    const card = makeEl('section', 'paper-card plan-card');
    card.append(createSectionHead('02 · 依据', '主脑规划依据'));
    const plan = goal.plan.trim();
    card.append(plan ? makeEl('p', 'body-copy', plan) : makeEl('p', 'empty-inline', '主脑尚未记录规划依据。'));
    if (usedRules.length) {
      const block = makeEl('div', 'cited-block');
      block.append(makeEl('span', 'mini-label', '引用的长期纠偏 · ' + usedRules.length + ' 条'));
      const list = makeEl('div', 'cited-rules');
      usedRules.forEach(function (entry) {
        const item = makeEl('div', 'cited-rule');
        const rule = entry.rule;
        item.append(makeEl('p', 'cited-rule-text', rule ? rule.text : '原则 #' + entry.id + '（当前状态中未找到原文）'));
        const meta = makeEl('div', 'cited-rule-meta');
        meta.append(makeEl('span', null, rule ? '#' + rule.id + ' · 来源 ' + (rule.source || '未注明') : '#' + entry.id));
        if (rule) {
          meta.append(makeEl('span', 'inline-state ' + (rule.active ? 'is-active' : 'is-revoked'), rule.active ? '生效中' : '现已撤销'));
        }
        item.append(meta);
        list.append(item);
      });
      block.append(list);
      card.append(block);
    }
    return card;
  }

  function createImpactCard(goal, usedRules) {
    const card = makeEl('section', 'paper-card impact-card');
    card.append(createSectionHead('03 · 个人原则', '纠偏如何影响决策'));
    if (goal.candidate) {
      card.append(makeEl('p','body-copy','待确认的偏好 · ' + goal.candidate));
      const edit = makeEl('button','text-link','修改并确认这条偏好');
      edit.type = 'button';
      edit.dataset.action = 'review-candidate';
      card.append(edit);
    }
    const impact = goal.impact.trim();
    card.append(impact ? makeEl('p', 'body-copy', impact) : makeEl('p', 'empty-inline', '主脑尚未记录这次纠偏对决策的影响。'));

    const flow = makeEl('div', 'impact-flow');
    if (usedRules.length) {
      const chip = makeEl('span', 'impact-chip');
      chip.append(makeEl('span', 'impact-count', String(usedRules.length)), '条长期原则已进入本次判断');
      flow.append(chip);
      const link = makeEl('button', 'text-link', '查看纠偏与原则');
      link.type = 'button';
      link.dataset.action = 'open-principles';
      link.dataset.focusKey = 'impact-open-principles';
      flow.append(link);
    } else {
      flow.append(makeEl('span', 'impact-none', '本次判断未引用已存纠偏。'));
      const link = makeEl('button', 'text-link', '为这个目标记下纠偏');
      link.type = 'button';
      link.dataset.action = 'add-rule-for-goal';
      link.dataset.focusKey = 'impact-add-rule';
      flow.append(link);
    }
    card.append(flow);
    return card;
  }

  function createAgentCard(agent) {
    const card = makeEl('div', 'agent-card');
    card.dataset.agentTone = getAgentTone(agent.status);
    const top = makeEl('div', 'agent-top');
    const dot = makeEl('span', 'agent-dot');
    dot.setAttribute('aria-hidden', 'true');
    top.append(dot, makeEl('strong', 'agent-name', agent.name), makeEl('span', 'agent-status', getAgentStatusLabel(agent.status)));
    const role = makeEl('div', 'agent-role', agent.role);
    role.title = agent.role;
    const model = makeEl('div', 'agent-model', agent.model);
    model.title = agent.model;
    card.append(top, role, model);
    return card;
  }

  function createChildCard(goal, child, index) {
    const key = 'child::' + goal.id + '::' + index + '::' + child.identifier;
    const open = state.expanded.has(key);
    const card = makeEl('article', 'child-card' + (open ? ' is-open' : ''));

    const head = makeEl('div', 'child-head');
    const identity = makeEl('div', 'child-identity');
    identity.append(makeEl('span', 'role-tag', child.role || '协作成员'));
    if (child.identifier) identity.append(makeEl('span', 'child-code', child.identifier));
    const actions = makeEl('div', 'child-actions');
    actions.append(createStatusBadge(child.status, child.rawStatus));
    const childUrl = getIssueUrl(child.identifier);
    if (childUrl) {
      const link = createExternalLink(childUrl, 'child-paperclip', 'Paperclip', 'child-paperclip:' + key);
      link.setAttribute('aria-label', '在 Paperclip 查看 ' + child.identifier);
      actions.append(link);
    }
    head.append(identity, actions);

    const taskText = child.task.trim() || '未填写任务说明。';
    const answerText = child.answer.trim();
    const hasMore = Boolean(answerText) || taskText.length > 104;
    const task = makeEl('p', 'child-task' + (hasMore && !open ? ' is-clamped' : ''), taskText);
    card.append(head, task);

    if (answerText) {
      const preview = makeEl('div', 'child-answer-preview');
      preview.hidden = open;
      preview.append(makeEl('span', 'child-answer-label', '协作回复'), makeEl('p', null, answerText));
      card.append(preview);
    } else if (!hasMore) {
      card.append(makeEl('span', 'child-waiting', '等待协作回复'));
    }

    if (hasMore) {
      const panelId = 'child-more-' + index;
      const foot = makeEl('div', 'child-foot');
      const button = makeEl('button', 'disclosure');
      button.type = 'button';
      button.dataset.action = 'toggle-child';
      button.dataset.expandKey = key;
      button.dataset.focusKey = 'child-toggle:' + key;
      button.setAttribute('aria-expanded', String(open));
      button.setAttribute('aria-controls', panelId);
      button.append(makeEl('span', 'disclosure-label', open ? '收起全文' : '展开全文'));
      const chevron = makeEl('span', 'disclosure-chevron');
      chevron.setAttribute('aria-hidden', 'true');
      button.append(chevron);
      foot.append(button);
      card.append(foot);

      const more = makeEl('div', 'child-more');
      more.id = panelId;
      more.hidden = !open;
      more.append(makeEl('span', 'child-more-label', '完整协作回复'));
      more.append(answerText ? makeEl('p', 'child-reply-full', answerText) : makeEl('p', 'empty-inline', '该协作成员尚未回复。'));
      card.append(more);
    }
    return card;
  }

  function createTeamSection(goal) {
    const section = makeEl('section', 'paper-card team-section');
    const doneCount = goal.children.filter(function (child) { return child.status === 'done'; }).length;
    const note = goal.children.length ? doneCount + ' / ' + goal.children.length + ' 项已回复' : null;
    const head = createSectionHead('04 · 协作', '团队分工与证据');
    if (note) head.append(makeEl('span', 'section-note', note));
    section.append(head);

    if (state.data.agents.length) {
      const roster = makeEl('div', 'crew-roster');
      const rosterHead = makeEl('div', 'crew-roster-head');
      rosterHead.append(
        makeEl('span', 'micro-label', '主脑团队'),
        makeEl('span', 'crew-count', state.data.agents.length + ' 位成员')
      );
      const grid = makeEl('div', 'crew-grid');
      state.data.agents.forEach(function (agent) {
        grid.append(createAgentCard(agent));
      });
      roster.append(rosterHead, grid);
      section.append(roster);
    }

    const list = makeEl('div', 'child-list');
    if (goal.children.length === 0) {
      list.append(makeEl('p', 'empty-inline', '尚未拆出子任务。主脑规划后，团队分工与协作回复会在这里出现。'));
    } else {
      goal.children.forEach(function (child, index) {
        list.append(createChildCard(goal, child, index));
      });
    }
    section.append(list);
    return section;
  }

  function createTrialRow(trial) {
    const row = makeEl('div', 'trial-row');
    row.dataset.split = trial.split;
    row.dataset.baseline = String(trial.baseline);

    const round = makeEl('div', 'trial-round');
    round.append(makeEl('span', 'trial-round-label', '轮次'), makeEl('strong', null, String(trial.round).padStart(2, '0')));

    const main = makeEl('div', 'trial-main');
    const tags = makeEl('div', 'trial-tags');
    if (trial.baseline) tags.append(makeEl('span', 'trial-tag is-baseline', '基线'));
    if (trial.split === 'confirm') tags.append(makeEl('span', 'trial-tag is-confirm', '复验'));
    else if (trial.split === 'dev') tags.append(makeEl('span', 'trial-tag is-dev', '开发集'));
    else if (trial.rawSplit) tags.append(makeEl('span', 'trial-tag is-other', trial.rawSplit));
    main.append(tags, makeEl('h3', 'trial-hypothesis', trial.hypothesis.trim() || '未填写实验假设。'));

    const paramEntries = Object.entries(trial.params || {});
    if (paramEntries.length) {
      const params = makeEl('div', 'trial-params');
      params.append(makeEl('span', 'param-label', '参数'));
      paramEntries.forEach(function (entry) {
        const chip = makeEl('span', 'param-chip');
        chip.append(makeEl('code', null, entry[0]), makeEl('span', null, formatParamValue(entry[1])));
        params.append(chip);
      });
      main.append(params);
    }

    const evidence = makeEl('div', 'trial-evidence');
    evidence.append(makeEl('span', 'evidence-label', '证据'));
    const evidenceText = trial.evidence.trim();
    if (!evidenceText) {
      evidence.append(makeEl('span', 'evidence-text is-empty', '未附证据'));
    } else if (isHttpUrl(evidenceText)) {
      evidence.append(createExternalLink(evidenceText, 'evidence-link', evidenceText, 'evidence:' + trial.order));
    } else {
      evidence.append(makeEl('span', 'evidence-text', evidenceText));
    }
    main.append(evidence);

    const score = makeEl('div', 'trial-score');
    const scoreTop = makeEl('div', 'trial-score-top');
    scoreTop.append(makeEl('span', 'trial-score-label', '得分'), makeEl('strong', null, formatScore(trial.score)));
    score.append(scoreTop);
    if (trial.score !== null) {
      const progress = document.createElement('progress');
      progress.className = 'score-progress';
      progress.max = 1;
      progress.value = Math.max(0, Math.min(1, trial.score));
      progress.setAttribute('aria-label', '第 ' + trial.round + ' 轮得分 ' + formatScore(trial.score));
      score.append(progress);
    }
    if (trial.hits !== null && trial.total !== null) {
      score.append(makeEl('span', 'trial-hits', '命中 ' + trial.hits + ' / ' + trial.total));
    } else {
      score.append(makeEl('span', 'trial-hits', '命中数据未记录'));
    }

    row.append(round, main, score);
    return row;
  }

  function createTrialsSection(goal) {
    const section = makeEl('section', 'paper-card trials-section');
    const head = createSectionHead('05 · 实验', '轮次实验与复验');
    const trials = sortTrials(goal.trials);

    if (trials.length) {
      const baselines = trials.filter(function (trial) { return trial.baseline; });
      const confirms = trials.filter(function (trial) { return trial.split === 'confirm'; });
      const right = makeEl('div', 'section-head-right');
      const glance = makeEl('div', 'trial-glance');
      if (baselines.length) {
        glance.append(makeEl('span', 'glance-tag is-baseline', '基线 ' + formatScore(baselines[baselines.length - 1].score)));
      }
      if (confirms.length) {
        glance.append(makeEl('span', 'glance-tag is-confirm', '复验 ' + formatScore(confirms[confirms.length - 1].score)));
      }
      if (!glance.childNodes.length) {
        glance.append(makeEl('span', 'glance-tag', '共 ' + trials.length + ' 轮'));
      }
      right.append(glance);
      head.append(right);
    }
    section.append(head);

    if (!trials.length) {
      section.append(makeEl('p', 'empty-inline', '尚未记录实验。基线、开发集与复验结果会按轮次出现在这里。'));
      return section;
    }

    const list = makeEl('div', 'trial-list');
    trials.forEach(function (trial) {
      list.append(createTrialRow(trial));
    });
    section.append(list);
    return section;
  }

  function createDetailBottom(goal) {
    const grid = makeEl('div', 'detail-bottom-grid');

    const noteCard = makeEl('section', 'paper-card note-card');
    noteCard.append(createSectionHead('手记', '主脑手记'));
    const note = goal.note.trim();
    noteCard.append(note ? makeEl('p', 'body-copy', note) : makeEl('p', 'empty-inline', '本轮暂无补充手记。'));
    grid.append(noteCard);

    const provenance = makeEl('section', 'paper-card provenance-card');
    provenance.append(createSectionHead('留痕', '接续与留痕'));
    provenance.append(makeEl('p', 'prov-copy', '工单和团队回复可在 Paperclip 查阅。主脑规划、个人原则及实验参数保存在本机。'));

    const actions = makeEl('div', 'prov-actions');
    const issueUrl = getIssueUrl(goal.identifier);
    if (issueUrl) {
      actions.append(createExternalLink(issueUrl, 'btn btn-secondary', '打开 Paperclip 记录', 'paperclip-record'));
    }
    if (goal.status === 'done') {
      const continueButton = makeEl('button', 'btn btn-soft');
      continueButton.type = 'button';
      continueButton.dataset.action = 'continue-goal';
      continueButton.dataset.goalId = goal.id;
      continueButton.dataset.focusKey = 'continue-goal';
      continueButton.append(makeEl('span', null, '接续此目标，附加要求'));
      const arrow = makeEl('span', 'btn-trail', '→');
      arrow.setAttribute('aria-hidden', 'true');
      continueButton.append(arrow);
      actions.append(continueButton);
    }
    provenance.append(actions);

    if (goal.previous) {
      const previousLine = makeEl('p', 'prov-prev');
      previousLine.append('上一目标：', createPreviousLink(goal, 'prov-previous'));
      provenance.append(previousLine);
    }
    if (goal.status === 'done') {
      provenance.append(makeEl('p', 'prov-note', '接续会带着这个已完成目标的上下文，并把你新补充的要求交给主脑继续推进。'));
    } else {
      provenance.append(makeEl('p', 'prov-note', '目标完成后，可从这里接续并附加新的要求。'));
    }
    grid.append(provenance);
    return grid;
  }

  function renderGoalDetail(goal) {
    const focusKey = captureFocusKey(dom.goalDetail);
    const usedRules = resolveUsedRules(goal.used);
    const fragment = document.createDocumentFragment();
    fragment.append(createHero(goal, usedRules), createAnswerCard(goal));

    const twoCol = makeEl('div', 'two-col');
    twoCol.append(createPlanCard(goal, usedRules), createImpactCard(goal, usedRules));
    fragment.append(twoCol, createTeamSection(goal));
    if (goal.mode === 'research' || goal.trials.length) fragment.append(createTrialsSection(goal));
    fragment.append(createDetailBottom(goal));
    dom.goalDetail.replaceChildren(fragment);
    restoreFocusKey(dom.goalDetail, focusKey);
  }

  function renderDetailEmpty(kind, message) {
    dom.goalDetail.hidden = true;
    dom.detailEmpty.hidden = false;
    dom.detailLoading.hidden = true;
    state.detailSig = '';
    const signature = kind + '|' + readString(message);
    if (state.emptySig === signature) return;
    state.emptySig = signature;

    const fragment = document.createDocumentFragment();
    const art = makeEl('div', 'empty-art');
    const glyph = makeEl('span', 'empty-art-glyph', kind === 'error' ? '↻' : '✦');
    glyph.setAttribute('aria-hidden', 'true');
    art.append(glyph);
    fragment.append(art);

    if (kind === 'error') {
      fragment.append(
        makeEl('span', 'empty-eyebrow', '连接中断'),
        makeEl('h2', null, '暂时连不上主脑'),
        makeEl('p', 'empty-copy', '无法读取工作状态。页面会每 3 秒自动重试；恢复后，目标与最新进展会自动出现在这里。')
      );
      if (message) {
        const detail = makeEl('p', 'empty-error-detail');
        detail.textContent = message;
        detail.title = message;
        fragment.append(detail);
      }
      const actions = makeEl('div', 'empty-actions');
      const retry = makeEl('button', 'btn btn-primary');
      retry.type = 'button';
      retry.dataset.emptyAction = 'retry-state';
      retry.append('立即重试');
      actions.append(retry);
      fragment.append(actions);
    } else {
      fragment.append(
        makeEl('span', 'empty-eyebrow', '开始之前'),
        makeEl('h2', null, '主脑还没有接手任何目标'),
        makeEl('p', 'empty-copy', '交办一个长期目标，主脑会拆解团队分工、记录实验证据，并把每一次纠偏如何影响判断都留在明面上。')
      );
      const actions = makeEl('div', 'empty-actions');
      const createButton = makeEl('button', 'btn btn-primary');
      createButton.type = 'button';
      createButton.dataset.emptyAction = 'create-goal';
      const icon = makeEl('span', 'btn-icon', '＋');
      icon.setAttribute('aria-hidden', 'true');
      const trail = makeEl('span', 'btn-trail', '→');
      trail.setAttribute('aria-hidden', 'true');
      createButton.append(icon, makeEl('span', null, '交办第一个目标'), trail);

      const exampleButton = makeEl('button', 'btn btn-secondary', '用研究示例开始');
      exampleButton.type = 'button';
      exampleButton.dataset.emptyAction = 'example-goal';
      actions.append(createButton, exampleButton);
      fragment.append(
        actions,
        makeEl('p', 'empty-privacy', '目标会交给外部 DeepSeek 处理，提交目标会产生模型费用；仅可使用合成或可公开的材料。示例填入后仍由你确认交办。')
      );
    }
    dom.detailEmpty.replaceChildren(fragment);
  }

  function updateWorkspace() {
    if (!state.data) return;
    dom.detailLoading.hidden = true;
    const goal = getSelectedGoal();
    if (!goal) {
      dom.goalDetail.hidden = true;
      renderDetailEmpty('empty', '');
      return;
    }
    dom.detailEmpty.hidden = true;
    dom.goalDetail.hidden = false;
    const signature = JSON.stringify({
      goal: goal,
      rules: state.data.rules,
      agents: state.data.agents,
      board: state.data.board,
      goalIndex: state.data.goals.map(function (item) { return [item.id, item.identifier]; })
    });
    if (signature !== state.detailSig) {
      renderGoalDetail(goal);
      state.detailSig = signature;
    }
  }

  function handleDetailClick(event) {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target || !dom.goalDetail.contains(target)) return;
    const action = target.dataset.action;
    if (action === 'toggle-child') {
      toggleChildButton(target);
    } else if (action === 'toggle-goal') {
      toggleGoalTitle(target);
    } else if (action === 'open-principles') {
      setView('principles', { scroll: true });
    } else if (action === 'review-candidate') {
      const goal = getSelectedGoal();
      if (!goal || !goal.candidate) return;
      if (dom.ruleText.value.trim()) {
        setView('principles', { scroll: true });
        showToast('请先处理已有的纠偏草稿。','info');
        return;
      }
      goToRuleComposerFor(goal.identifier);
      dom.ruleText.value = goal.candidate;
      dom.ruleScope.value = goal.mode;
      updateRuleCharCount();
    } else if (action === 'add-rule-for-goal') {
      const goal = getSelectedGoal();
      goToRuleComposerFor(goal ? goal.identifier : '');
    } else if (action === 'select-goal') {
      selectGoalById(target.dataset.goalId, { scroll: true });
    } else if (action === 'continue-goal') {
      openGoalDialog({ previousId: target.dataset.goalId });
    }
  }

  function toggleChildButton(button) {
    const key = button.dataset.expandKey;
    if (!key) return;
    const open = !state.expanded.has(key);
    if (open) state.expanded.add(key);
    else state.expanded.delete(key);
    const card = button.closest('.child-card');
    if (!card) return;
    card.classList.toggle('is-open', open);
    const task = card.querySelector('.child-task');
    if (task) task.classList.toggle('is-clamped', !open);
    const preview = card.querySelector('.child-answer-preview');
    if (preview) preview.hidden = open;
    const more = card.querySelector('.child-more');
    if (more) more.hidden = !open;
    button.setAttribute('aria-expanded', String(open));
    const label = button.querySelector('.disclosure-label');
    if (label) label.textContent = open ? '收起全文' : '展开全文';
  }

  function toggleGoalTitle(button) {
    const key = button.dataset.expandKey;
    const title = document.getElementById('goal-title');
    if (!key || !title) return;
    const open = !state.expanded.has(key);
    if (open) state.expanded.add(key);
    else state.expanded.delete(key);
    title.classList.toggle('is-clamped', !open);
    button.setAttribute('aria-expanded', String(open));
    const label = button.querySelector('.disclosure-label');
    if (label) label.textContent = open ? '收起目标' : '查看完整目标';
  }

  function handleDetailEmptyClick(event) {
    const target = event.target instanceof Element ? event.target.closest('[data-empty-action]') : null;
    if (!target) return;
    const action = target.dataset.emptyAction;
    if (action === 'create-goal') {
      openGoalDialog();
    } else if (action === 'example-goal') {
      openGoalDialog({ fillExample: true });
    } else if (action === 'retry-state') {
      void refreshState({ manual: true });
    }
  }

  /* ---------- 原则列表 ---------- */

  function updateRulesView() {
    const hasData = Boolean(state.data);
    const rules = hasData ? state.data.rules : [];
    const activeCount = rules.filter(function (rule) { return rule.active; }).length;
    const revokedCount = rules.length - activeCount;

    dom.navRuleCount.textContent = String(activeCount);
    dom.navRuleCount.setAttribute('aria-label', '生效原则 ' + activeCount + ' 条');
    dom.rulesActiveCount.textContent = String(activeCount);
    dom.rulesRevokedCount.textContent = String(revokedCount);
    dom.rulesSummary.textContent = '生效 ' + activeCount + ' · 已撤销 ' + revokedCount;

    if (!hasData) {
      dom.ruleList.hidden = true;
      dom.ruleEmpty.hidden = true;
      dom.rulesLoading.hidden = false;
      dom.rulesLoading.textContent = state.initialError
        ? '暂时无法读取长期原则，连接恢复后会自动更新。'
        : '正在读取长期原则…';
      state.rulesSig = '';
      return;
    }

    dom.rulesLoading.hidden = true;
    const sorted = rules.slice().sort(function (a, b) {
      return Number(b.active) - Number(a.active);
    });
    const signature = JSON.stringify({
      rules: sorted,
      goalIndex: state.data.goals.map(function (goal) { return [goal.identifier, goal.id]; }),
      board: state.data.board
    });
    if (signature !== state.rulesSig) {
      renderRuleList(sorted);
      state.rulesSig = signature;
    }
    const hasRules = sorted.length > 0;
    dom.ruleList.hidden = !hasRules;
    dom.ruleEmpty.hidden = hasRules;
  }

  function renderRuleList(rules) {
    const focusKey = captureFocusKey(dom.ruleList);
    const fragment = document.createDocumentFragment();
    rules.forEach(function (rule) {
      fragment.append(createRuleCard(rule));
    });
    dom.ruleList.replaceChildren(fragment);
    restoreFocusKey(dom.ruleList, focusKey);
  }

  function createRuleCard(rule) {
    const card = makeEl('article', 'rule-card' + (rule.active ? '' : ' is-revoked'));
    card.dataset.ruleId = String(rule.id);

    const head = makeEl('div', 'rule-head');
    const meta = makeEl('div', 'rule-meta');
    const scope = makeEl('span', 'scope-badge', getScopeMeta(rule.scope).label);
    scope.dataset.scope = rule.scope;
    meta.append(scope);

    const source = makeEl('span', 'rule-source');
    source.append(makeEl('span', null, '来源 · '));
    if (!rule.source || rule.source === '本人') {
      source.append('本人');
    } else {
      const sourceGoal = state.data.goals.find(function (goal) { return goal.identifier === rule.source; });
      if (sourceGoal) {
        const sourceButton = makeEl('button', 'source-link', rule.source);
        sourceButton.type = 'button';
        sourceButton.dataset.action = 'open-source';
        sourceButton.dataset.goalId = sourceGoal.id;
        sourceButton.dataset.focusKey = 'rule-source:' + rule.id;
        source.append(sourceButton);
      } else {
        const sourceUrl = getIssueUrl(rule.source);
        if (sourceUrl) {
          source.append(createExternalLink(sourceUrl, 'source-link', rule.source, 'rule-source:' + rule.id));
        } else {
          source.append(makeEl('span', null, rule.source));
        }
      }
    }
    meta.append(source);
    head.append(meta, makeEl('span', 'rule-state', rule.active ? '生效中' : '已撤销'));

    const text = makeEl('p', 'rule-text', rule.text.trim() || '（未填写内容）');
    const foot = makeEl('div', 'rule-foot');
    foot.append(makeEl('span', 'rule-id', '原则 #' + rule.id));
    if (rule.active) {
      const revoke = makeEl('button', 'revoke-button', '撤销');
      revoke.type = 'button';
      revoke.dataset.action = 'revoke-rule';
      revoke.dataset.ruleId = String(rule.id);
      revoke.dataset.focusKey = 'revoke:' + rule.id;
      revoke.setAttribute('aria-label', '撤销原则 #' + rule.id + '：' + shorten(rule.text, 28));
      foot.append(revoke);
    } else {
      foot.append(makeEl('span', 'revoked-note', '不再影响新任务'));
    }
    card.append(head, text, foot);
    return card;
  }

  function handleRuleListClick(event) {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target || !dom.ruleList.contains(target)) return;
    if (target.dataset.action === 'revoke-rule') {
      const ruleId = Number(target.dataset.ruleId);
      if (Number.isFinite(ruleId)) openRevokeDialog(ruleId);
    } else if (target.dataset.action === 'open-source') {
      if (target.dataset.goalId) selectGoalById(target.dataset.goalId, { scroll: true });
    }
  }

  /* ---------- 原则来源与撤销 ---------- */

  function updateRuleSourceOptions() {
    if (!state.data) return;
    const seen = new Set();
    const goalsWithIdentifiers = [];
    state.data.goals.forEach(function (goal) {
      const identifier = goal.identifier.trim();
      if (!identifier || seen.has(identifier)) return;
      seen.add(identifier);
      goalsWithIdentifiers.push(goal);
    });
    const signature = JSON.stringify(goalsWithIdentifiers.map(function (goal) {
      return [goal.identifier, goal.goal];
    }));
    if (signature === state.ruleSourceSig) return;

    const current = dom.ruleSource.value || '本人';
    const options = [createOption('本人', '本人')];
    goalsWithIdentifiers.forEach(function (goal) {
      options.push(createOption(goal.identifier + ' · ' + shorten(goal.goal, 28), goal.identifier));
    });
    dom.ruleSource.replaceChildren.apply(dom.ruleSource, options);
    const hasCurrent = options.some(function (option) { return option.value === current; });
    dom.ruleSource.value = hasCurrent ? current : '本人';
    state.ruleSourceSig = signature;
  }

  function focusRuleComposer(preferredSource) {
    if (preferredSource && Array.from(dom.ruleSource.options).some(function (option) {
      return option.value === preferredSource;
    })) {
      dom.ruleSource.value = preferredSource;
    }
    const target = dom.ruleText.closest('.composer-card') || dom.ruleText;
    try {
      dom.ruleText.focus({ preventScroll: true });
    } catch (error) {
      dom.ruleText.focus();
    }
    try {
      target.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' });
    } catch (error) {
      target.scrollIntoView();
    }
  }

  function goToRuleComposerFor(identifier) {
    setView('principles', { scroll: false });
    focusRuleComposer(identifier);
  }

  function openRevokeDialog(ruleId) {
    const rule = getRuleById(ruleId);
    if (!rule) return;
    if (!rule.active) {
      showToast('这条原则已经撤销。', 'info');
      return;
    }
    if (state.revokeSubmitting) return;
    state.revokeRuleId = rule.id;
    dom.revokeRuleQuote.textContent = rule.text.trim() || '（未填写内容）';
    dom.revokeRuleMeta.textContent = '原则 #' + rule.id + ' · ' + getScopeMeta(rule.scope).label + ' · 来源 ' + (rule.source || '本人');
    clearFormError(dom.revokeError);
    dom.revokeDialog.showModal();
    syncDialogBodyClass();
    dom.revokeCancel.focus();
  }

  function closeRevokeDialog() {
    if (state.revokeSubmitting) return;
    if (dom.revokeDialog.open) dom.revokeDialog.close();
    syncDialogBodyClass();
  }

  function setRevokeSubmitting(busy) {
    state.revokeSubmitting = busy;
    dom.revokeClose.disabled = busy;
    dom.revokeCancel.disabled = busy;
    dom.revokeConfirm.disabled = busy;
    dom.revokeConfirm.classList.toggle('is-busy', busy);
    dom.revokeConfirmLabel.textContent = busy ? '正在撤销…' : '确认撤销';
  }

  async function handleRevokeConfirm() {
    if (state.revokeSubmitting || state.revokeRuleId === null) return;
    const ruleId = state.revokeRuleId;
    clearFormError(dom.revokeError);
    setRevokeSubmitting(true);
    try {
      const result = await requestJson('/api/revoke', {
        method: 'POST',
        body: { id: ruleId },
        timeoutMs: POST_TIMEOUT_MS
      });
      ensurePostOk(result);
      setRevokeSubmitting(false);
      state.revokeRuleId = null;
      if (dom.revokeDialog.open) dom.revokeDialog.close();
      syncDialogBodyClass();
      showToast('已撤销这条长期原则，之后的新任务不再采用。', 'success');
      void refreshState();
    } catch (error) {
      setRevokeSubmitting(false);
      showError(dom.revokeError, describeError(error, '撤销失败，请稍后重试。'));
    }
  }

  /* ---------- 纠偏表单 ---------- */

  function updateRuleCharCount() {
    const length = dom.ruleText.value.length;
    dom.ruleCount.textContent = length + ' / ' + RULE_MAX;
    dom.ruleCount.classList.toggle('is-near', length > RULE_MAX * 0.9);
  }

  function setRuleSubmitting(busy) {
    state.ruleSubmitting = busy;
    dom.ruleForm.setAttribute('aria-busy', String(busy));
    dom.ruleText.disabled = busy;
    dom.ruleScope.disabled = busy;
    dom.ruleSource.disabled = busy;
    dom.ruleSubmit.disabled = busy;
    dom.ruleSubmit.classList.toggle('is-busy', busy);
    dom.ruleSubmitLabel.textContent = busy ? '正在存入…' : '存入长期原则';
  }

  async function handleRuleSubmit(event) {
    event.preventDefault();
    if (state.ruleSubmitting) return;
    clearFieldError(dom.ruleText, dom.ruleError);

    const text = dom.ruleText.value.trim();
    if (text.length < RULE_MIN) {
      setFieldError(dom.ruleText, dom.ruleError, '纠偏内容至少需要 ' + RULE_MIN + ' 个字。');
      dom.ruleText.focus();
      return;
    }
    if (text.length > RULE_MAX) {
      setFieldError(dom.ruleText, dom.ruleError, '纠偏内容不能超过 ' + RULE_MAX + ' 个字。');
      dom.ruleText.focus();
      return;
    }

    const scope = dom.ruleScope.value;
    if (!SCOPE_META[scope]) {
      showError(dom.ruleError, '请选择有效的适用范围。');
      return;
    }
    const source = dom.ruleSource.value || '本人';
    if (source !== '本人') {
      const sourceExists = Boolean(state.data) && state.data.goals.some(function (goal) {
        return goal.identifier === source;
      });
      if (!sourceExists) {
        showError(dom.ruleError, '所选的来源目标已不存在，请重新选择来源。');
        state.ruleSourceSig = null;
        updateRuleSourceOptions();
        return;
      }
    }

    setRuleSubmitting(true);
    try {
      const result = await requestJson('/api/rules', {
        method: 'POST',
        body: { text: text, scope: scope, source: source },
        timeoutMs: POST_TIMEOUT_MS
      });
      ensurePostOk(result);
      dom.ruleText.value = '';
      dom.ruleText.removeAttribute('aria-invalid');
      updateRuleCharCount();
      clearFormError(dom.ruleError);
      showToast('纠偏已存入长期原则，新任务生效。', 'success');
      void refreshState();
    } catch (error) {
      setFieldError(dom.ruleText, dom.ruleError, describeError(error, '存入纠偏失败，请稍后重试。'));
    } finally {
      setRuleSubmitting(false);
    }
  }

  /* ---------- 交办目标弹窗与表单 ---------- */

  function getSelectedGoalMode() {
    const selected = dom.goalModeInputs.find(function (input) { return input.checked; });
    return selected ? selected.value : 'study';
  }

  function syncGoalModeStyles() {
    dom.goalModeInputs.forEach(function (input) {
      const option = input.closest('.mode-option');
      if (option) option.classList.toggle('is-selected', input.checked);
    });
  }

  function setGoalMode(mode) {
    dom.goalModeInputs.forEach(function (input) {
      input.checked = input.value === mode;
    });
    syncGoalModeStyles();
  }

  function updateGoalCharCount() {
    const length = dom.goalText.value.length;
    dom.goalCharCount.textContent = length + ' / ' + GOAL_MAX;
    dom.goalCharCount.classList.toggle('is-near', length > GOAL_MAX * 0.9);
  }

  function openGoalDialog(options) {
    if (state.goalSubmitting) return;
    const config = options || {};
    dom.goalForm.reset();
    const memory = byId('goal-memory');
    memory.textContent = '正在读取…';
    const marker = memory.firstChild;
    requestJson('/api/profile/confirmed').then(function (data) {
      if (memory.firstChild !== marker) return;
      memory.textContent = data.cards.length ? '' : '尚未确认任何认知。';
      data.cards.forEach(function (card) {
        const label = document.createElement('label');
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.value = JSON.stringify({id:card.id,revision:card.revision});
        label.append(input,' '+card.kind+' · '+card.body);
        memory.append(label,document.createElement('br'));
      });
    }).catch(function () {
      if (memory.firstChild === marker) memory.textContent = '无法读取认知，可不附带继续。';
    });
    const fillExample = Boolean(config.fillExample);
    dom.goalText.value = fillExample ? EXAMPLE_GOAL : '';
    setGoalMode(fillExample ? 'research' : 'study');
    updateGoalCharCount();
    clearFieldError(dom.goalText, dom.goalError);

    let previousId = config.previousId || '';
    if (previousId) {
      const validPrevious = Boolean(state.data) && state.data.goals.some(function (goal) {
        return goal.id === previousId && goal.status === 'done';
      });
      previousId = validPrevious ? previousId : '';
    }
    const previousExists = previousId && Array.from(dom.goalPrevious.options).some(function (option) {
      return option.value === previousId;
    });
    dom.goalPrevious.value = previousExists ? previousId : '';
    dom.goalPrevious.disabled = state.goalSubmitting || !hasPreviousOptions();
    updateGoalPreviousHint();

    dom.goalDialog.showModal();
    syncDialogBodyClass();
    dom.goalFormScroll.scrollTop = 0;
    dom.goalText.focus();
    if (dom.goalText.value) {
      try {
        dom.goalText.setSelectionRange(dom.goalText.value.length, dom.goalText.value.length);
      } catch (error) {
        // 某些浏览器不允许对隐藏文本域设置选区，忽略即可。
      }
    }
  }

  function closeGoalDialog() {
    if (state.goalSubmitting) return;
    if (dom.goalDialog.open) dom.goalDialog.close();
    syncDialogBodyClass();
  }

  function fillResearchExample() {
    if (state.goalSubmitting) return;
    dom.goalText.value = EXAMPLE_GOAL;
    setGoalMode('research');
    updateGoalCharCount();
    clearFieldError(dom.goalText, dom.goalError);
    dom.goalText.focus();
    try {
      dom.goalText.setSelectionRange(dom.goalText.value.length, dom.goalText.value.length);
    } catch (error) {
      // 选区不是必要行为。
    }
    showToast('已填入研究示例，你可以继续修改后交办。', 'info');
  }

  function setGoalSubmitting(busy) {
    state.goalSubmitting = busy;
    dom.goalForm.setAttribute('aria-busy', String(busy));
    dom.goalText.disabled = busy;
    dom.goalModeInputs.forEach(function (input) { input.disabled = busy; });
    dom.goalExampleBtn.disabled = busy;
    dom.goalCancel.disabled = busy;
    dom.goalClose.disabled = busy;
    dom.goalSubmit.disabled = busy;
    dom.goalPrevious.disabled = busy || !hasPreviousOptions();
    dom.goalSubmit.classList.toggle('is-busy', busy);
    dom.goalSubmitLabel.textContent = busy ? '正在交办…' : '交给主脑';
  }

  async function handleGoalSubmit(event) {
    event.preventDefault();
    if (state.goalSubmitting) return;
    clearFieldError(dom.goalText, dom.goalError);

    const goalText = dom.goalText.value.trim();
    if (goalText.length < GOAL_MIN) {
      setFieldError(dom.goalText, dom.goalError, '目标内容至少需要 ' + GOAL_MIN + ' 个字。');
      dom.goalText.focus();
      revealGoalError();
      return;
    }
    if (goalText.length > GOAL_MAX) {
      setFieldError(dom.goalText, dom.goalError, '目标内容不能超过 ' + GOAL_MAX + ' 个字。');
      dom.goalText.focus();
      revealGoalError();
      return;
    }

    const mode = getSelectedGoalMode();
    if (mode !== 'study' && mode !== 'research') {
      showError(dom.goalError, '请选择主脑的工作方式。');
      revealGoalError();
      return;
    }

    let previous = dom.goalPrevious.value || '';
    if (previous) {
      const validPrevious = Boolean(state.data) && state.data.goals.some(function (goal) {
        return goal.id === previous && goal.status === 'done';
      });
      if (!validPrevious) {
        showError(dom.goalError, '所选接续目标已不再处于已完成状态，请重新选择。');
        state.previousSig = null;
        updatePreviousOptions();
        dom.goalPrevious.value = '';
        updateGoalPreviousHint();
        revealGoalError();
        return;
      }
    }

    const basePayload = { goal: goalText, mode: mode };
    const selected = Array.from(document.querySelectorAll('#goal-memory input:checked'), c => JSON.parse(c.value));
    if (selected.length) basePayload.memory = selected;
    if (previous) basePayload.previous = previous;
    const payloadKey = JSON.stringify(basePayload);
    if (!state.goalAttempt || state.goalAttempt.key !== payloadKey) {
      state.goalAttempt = { id: createUuid(), key: payloadKey };
    }
    const payload = Object.assign({}, basePayload, { request_id: state.goalAttempt.id });

    setGoalSubmitting(true);
    try {
      const result = await requestJson('/api/goals', {
        method: 'POST',
        body: payload,
        timeoutMs: POST_TIMEOUT_MS
      });
      ensurePostOk(result);
      state.goalAttempt = null;
      const identifier = typeof result.identifier === 'string' ? result.identifier.trim() : '';
      state.pendingIdentifier = identifier || null;
      state.pendingIdentifierAttempts = 0;
      setGoalSubmitting(false);
      closeGoalDialog();
      setView('workspace', { scroll: true });
      showToast(identifier ? '已交办给主脑 · ' + identifier : '已交办给主脑，正在读取最新目标。', 'success');
      void refreshState();
    } catch (error) {
      setGoalSubmitting(false);
      let message = describeError(error, '交办失败，请稍后重试。');
      if (error instanceof ApiError && (error.code === 'network' || error.code === 'timeout')) {
        message = '连接中断，未能确认主脑是否已收到交办。表单已保留，请直接重试；重试会复用同一请求编号。';
      }
      setFieldError(dom.goalText, dom.goalError, message);
      revealGoalError();
    }
  }

  function syncDialogBodyClass() {
    const anyOpen = dom.goalDialog.open || dom.revokeDialog.open;
    document.body.classList.toggle('has-dialog', anyOpen);
  }

  /* ---------- 提示消息 ---------- */

  function showToast(message, type) {
    const kind = type === 'error' || type === 'info' ? type : 'success';
    const toast = makeEl('div', 'toast' + (kind === 'error' ? ' is-error' : kind === 'info' ? ' is-info' : ''));
    const icon = makeEl('span', 'toast-icon', kind === 'error' ? '!' : kind === 'info' ? 'i' : '✓');
    icon.setAttribute('aria-hidden', 'true');
    const text = makeEl('span', 'toast-text', message);
    const close = makeEl('button', 'toast-close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', '关闭提示');
    close.addEventListener('click', function () {
      toast.remove();
    });
    toast.append(icon, text, close);
    dom.toastRegion.append(toast);
    window.setTimeout(function () {
      if (toast.isConnected) toast.remove();
    }, kind === 'error' ? 7000 : 4500);
  }
})();
