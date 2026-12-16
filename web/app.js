(() => {
  "use strict";

  const API = Object.freeze({
    state: "/api/state",
    projects: "/api/projects",
    chat: "/api/chat",
    feedback: "/api/feedback",
    preferences: "/api/preferences",
    work: "/api/work",
    resolve: "/api/resolve",
    brief: "/api/brief",
  });

  const TABS = Object.freeze(["brief", "work", "prefs", "insights"]);
  const WORK_STATUS = Object.freeze({
    success: { label: "成功", className: "badge--success" },
    failure: { label: "失败", className: "badge--failure" },
    decision: { label: "待决策", className: "badge--decision" },
    resolved: { label: "已解决", className: "badge--resolved" },
  });
  const PREFERENCE_STATUS = Object.freeze({
    pending: { label: "待确认", className: "badge--pending" },
    confirmed: { label: "已确认", className: "badge--confirmed" },
    dismissed: { label: "已忽略", className: "badge--dismissed" },
  });
  const RUN_ROLES = Object.freeze({ chief: "主脑", worker: "Worker" });
  const RUN_STAGES = Object.freeze({ plan: "规划", work: "执行", final: "收尾", direct: "直接" });
  const RUN_STATUSES = Object.freeze({ ok: "成功", failed: "失败" });
  const RUN_EXECUTORS = Object.freeze({ opencode: "OpenCode", chat: "Chat" });
  const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

  const $ = (id) => document.getElementById(id);
  const dom = {
    bootScreen: $("bootScreen"),
    bootText: $("bootText"),
    bootSpinner: $("bootSpinner"),
    bootActions: $("bootActions"),
    bootRetry: $("bootRetry"),
    bootOpenLogin: $("bootOpenLogin"),
    loginScreen: $("loginScreen"),
    loginForm: $("loginForm"),
    tokenInput: $("tokenInput"),
    tokenToggle: $("tokenToggle"),
    loginError: $("loginError"),
    loginCancel: $("loginCancel"),
    loginSubmit: $("loginSubmit"),
    appShell: $("appShell"),
    newProjectBtn: $("newProjectBtn"),
    newProjectForm: $("newProjectForm"),
    projectNameInput: $("projectNameInput"),
    projectCreateBtn: $("projectCreateBtn"),
    projectCancelBtn: $("projectCancelBtn"),
    projectError: $("projectError"),
    projectList: $("projectList"),
    projectEmpty: $("projectEmpty"),
    lastSync: $("lastSync"),
    topProjectName: $("topProjectName"),
    modelStatus: $("modelStatus"),
    modelStatusText: $("modelStatusText"),
    tokenBtn: $("tokenBtn"),
    refreshBtn: $("refreshBtn"),
    chatHeading: $("chatHeading"),
    chiefModelBadge: $("chiefModelBadge"),
    chiefModelName: $("chiefModelName"),
    feedbackShortcut: $("feedbackShortcut"),
    modelNotice: $("modelNotice"),
    messageScroll: $("messageScroll"),
    chatEmpty: $("chatEmpty"),
    chatEmptyTitle: $("chatEmptyTitle"),
    chatEmptyText: $("chatEmptyText"),
    messageList: $("messageList"),
    chatForm: $("chatForm"),
    chatInput: $("chatInput"),
    chatSend: $("chatSend"),
    chatError: $("chatError"),
    dispatchBar: $("dispatchBar"),
    workerSelect: $("workerSelect"),
    workerRoster: $("workerRoster"),
    workerHelp: $("workerHelp"),
    tabBar: $("tabBar"),
    tabBrief: $("tab-brief"),
    tabWork: $("tab-work"),
    tabPrefs: $("tab-prefs"),
    tabInsights: $("tab-insights"),
    badgeWork: $("badgeWork"),
    badgePrefs: $("badgePrefs"),
    panelBrief: $("panel-brief"),
    panelWork: $("panel-work"),
    panelPrefs: $("panel-prefs"),
    panelInsights: $("panel-insights"),
    briefHeading: $("briefHeading"),
    briefDate: $("briefDate"),
    briefTodayBtn: $("briefTodayBtn"),
    briefBody: $("briefBody"),
    briefDateForm: $("briefDateForm"),
    briefDateInput: $("briefDateInput"),
    briefDateBtn: $("briefDateBtn"),
    briefDateError: $("briefDateError"),
    workForm: $("workForm"),
    workFields: $("workFields"),
    workTitle: $("workTitle"),
    workStatus: $("workStatus"),
    workDetail: $("workDetail"),
    workSubmit: $("workSubmit"),
    workError: $("workError"),
    workCount: $("workCount"),
    workList: $("workList"),
    feedbackForm: $("feedbackForm"),
    feedbackFields: $("feedbackFields"),
    feedbackInput: $("feedbackInput"),
    feedbackSubmit: $("feedbackSubmit"),
    feedbackError: $("feedbackError"),
    preferenceCount: $("preferenceCount"),
    preferenceList: $("preferenceList"),
    lessonCount: $("lessonCount"),
    lessonList: $("lessonList"),
    opportunityCount: $("opportunityCount"),
    opportunityList: $("opportunityList"),
    toastRegion: $("toastRegion"),
  };

  let token = "";
  let authorized = false;
  let appState = null;
  let selectedProjectId = null;
  let activeTab = "brief";
  let archivedBrief = null;
  let newProjectOpen = false;
  let autoOpenedNewProject = false;
  let chatBusy = false;
  let loginBusy = false;
  let refreshBusy = false;
  let briefBusy = false;
  let previousFocus = null;
  let selectedWorker = "auto";
  let localFailures = [];
  let localFailureSeq = 0;

  class ApiError extends Error {
    constructor(message, status = 0, unauthorized = false, payload = null) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.unauthorized = unauthorized;
      this.payload = payload;
    }
  }

  function asText(value) {
    if (typeof value === "string") return value;
    if (value === null || value === undefined) return "";
    return String(value);
  }

  function asArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function sameId(left, right) {
    return left !== null && left !== undefined
      && right !== null && right !== undefined
      && String(left) === String(right);
  }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function setError(element, message) {
    if (!element) return;
    element.textContent = message || "";
    element.hidden = !message;
  }

  function clearError(element) {
    setError(element, "");
  }

  function getErrorMessage(error) {
    if (error instanceof Error && error.message) return error.message;
    return "操作失败，请稍后重试。";
  }

  function showToast(message, tone = "success") {
    const text = asText(message).trim();
    if (!text) return;
    const toast = node(
      "div",
      "toast toast--" + (tone === "error" ? "error" : tone === "info" ? "info" : "success"),
      text,
    );
    toast.setAttribute("role", tone === "error" ? "alert" : "status");
    dom.toastRegion.append(toast);
    const delay = tone === "error" ? 5200 : 3000;
    window.setTimeout(() => {
      toast.classList.add("is-leaving");
      window.setTimeout(() => toast.remove(), 220);
    }, delay);
  }

  function setTextButtonBusy(button, busy, busyLabel) {
    if (!button) return;
    if (busy) {
      if (button.dataset.idleText === undefined) {
        button.dataset.idleText = button.textContent;
      }
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      if (busyLabel) button.textContent = busyLabel;
      return;
    }
    button.disabled = false;
    button.removeAttribute("aria-busy");
    if (button.dataset.idleText !== undefined) {
      button.textContent = button.dataset.idleText;
      delete button.dataset.idleText;
    }
  }

  function formatTimestamp(value) {
    const date = new Date(asText(value));
    if (Number.isNaN(date.getTime())) return asText(value) || "时间未知";
    const pad = (number) => String(number).padStart(2, "0");
    const now = new Date();
    const datePart = date.getFullYear() === now.getFullYear()
      ? `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
      : `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
    return `${datePart} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function formatCount(value) {
    const number = Number(value);
    return Number.isFinite(number) ? String(number) : "0";
  }

  function normalizeBrief(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    return {
      date: asText(raw.date),
      "成果": asArray(raw["成果"]).map(asText).filter((item) => item.length > 0),
      "风险": asArray(raw["风险"]).map(asText).filter((item) => item.length > 0),
      "待决策": asArray(raw["待决策"]).map(asText).filter((item) => item.length > 0),
    };
  }

  function normalizeRuns(rawRuns) {
    return asArray(rawRuns)
      .filter((run) => run && typeof run === "object")
      .map((run) => ({
        role: asText(run.role),
        name: asText(run.name),
        model: asText(run.model),
        stage: asText(run.stage),
        status: asText(run.status),
        task: asText(run.task),
        output: asText(run.output),
        executor: asText(run.executor),
        tools: asArray(run.tools).map(asText).filter((item) => item.length > 0),
        changed: asArray(run.changed).map(asText).filter((item) => item.length > 0),
        check: asText(run.check),
      }));
  }

  function runsSignature(runs) {
    return JSON.stringify(runs.map((run) => [
      run.role, run.name, run.model, run.stage, run.status, run.task, run.output,
      run.executor, run.tools, run.changed, run.check,
    ]));
  }

  function addLocalFailure(projectId, errorMessage, runs) {
    localFailures.push({
      id: "local-failure-" + (++localFailureSeq),
      project_id: projectId,
      role: "assistant",
      content: "本次请求未完成：" + errorMessage,
      created_at: new Date().toISOString(),
      runs,
      localFailure: true,
    });
  }

  function normalizeState(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      throw new ApiError("服务返回的数据格式无法识别。");
    }
    return {
      configured: raw.configured === true,
      briefHour: raw.brief_hour,
      model: asText(raw.model),
      workers: asArray(raw.workers)
        .filter((worker) => worker && typeof worker === "object" && asText(worker.id) !== "")
        .map((worker) => ({
          id: asText(worker.id),
          name: asText(worker.name),
          model: asText(worker.model),
          description: asText(worker.description),
          executor: asText(worker.executor),
          project_id: worker.project_id === undefined ? null : worker.project_id,
          mode: asText(worker.mode),
          auto: typeof worker.auto === "boolean" ? worker.auto : null,
          check: asText(worker.check),
        })),
      projects: asArray(raw.projects)
        .filter((project) => project && typeof project === "object"
          && project.id !== null && project.id !== undefined)
        .map((project) => ({ id: project.id, name: asText(project.name) })),
      messages: asArray(raw.messages)
        .filter((message) => message && typeof message === "object")
        .map((message) => ({
          id: message.id,
          project_id: message.project_id,
          role: asText(message.role),
          content: asText(message.content),
          created_at: asText(message.created_at),
          runs: normalizeRuns(message.runs),
        })),
      preferences: asArray(raw.preferences)
        .filter((preference) => preference && typeof preference === "object")
        .map((preference) => ({
          id: preference.id,
          project_id: preference.project_id,
          text: asText(preference.text),
          status: asText(preference.status),
          count: preference.count,
          source: asText(preference.source),
        })),
      work: asArray(raw.work)
        .filter((item) => item && typeof item === "object")
        .map((item) => ({
          id: item.id,
          project_id: item.project_id,
          title: asText(item.title),
          detail: asText(item.detail),
          status: asText(item.status),
          created_at: asText(item.created_at),
        })),
      lessons: asArray(raw.lessons)
        .filter((lesson) => lesson && typeof lesson === "object")
        .map((lesson) => ({
          project_id: lesson.project_id,
          text: asText(lesson.text),
          topic: asText(lesson.topic),
          count: lesson.count,
          workId: lesson.work_id,
        })),
      opportunities: asArray(raw.opportunities)
        .filter((opportunity) => opportunity && typeof opportunity === "object")
        .map((opportunity) => ({
          projects: asArray(opportunity.projects).map(asText),
          refs: asArray(opportunity.refs).map(asText),
          text: asText(opportunity.text),
        })),
      brief: normalizeBrief(raw.brief),
    };
  }

  function currentProject() {
    if (!appState) return null;
    return appState.projects.find((project) => sameId(project.id, selectedProjectId)) || null;
  }

  function projectOpenCount(projectId) {
    if (!appState) return 0;
    return appState.work.filter((item) => sameId(item.project_id, projectId)
      && (item.status === "failure" || item.status === "decision")).length;
  }

  function showBootLoading() {
    dom.bootText.textContent = "正在加载工作台…";
    dom.bootSpinner.hidden = false;
    dom.bootActions.hidden = true;
    dom.bootScreen.hidden = false;
    dom.loginScreen.hidden = true;
    dom.appShell.hidden = true;
    document.body.classList.remove("has-overlay");
  }

  function showBootError(message) {
    dom.bootText.textContent = message || "加载失败，请稍后重试。";
    dom.bootSpinner.hidden = true;
    dom.bootActions.hidden = false;
    dom.bootScreen.hidden = false;
    dom.loginScreen.hidden = true;
    dom.appShell.hidden = true;
    document.body.classList.remove("has-overlay");
  }

  function showLoginScreen(message, canCancel) {
    dom.appShell.hidden = true;
    dom.bootScreen.hidden = true;
    dom.loginScreen.hidden = false;
    dom.loginCancel.hidden = !canCancel;
    dom.tokenInput.value = "";
    dom.tokenInput.type = "password";
    dom.tokenToggle.textContent = "显示";
    dom.tokenToggle.setAttribute("aria-label", "显示访问令牌");
    setError(dom.loginError, message || "");
    document.body.classList.add("has-overlay");
    window.requestAnimationFrame(() => dom.tokenInput.focus());
  }

  function handleUnauthorized(message) {
    token = "";
    authorized = false;
    archivedBrief = null;
    const text = asText(message).trim() || "访问令牌无效或已失效，请重新输入。";
    showLoginScreen(text, false);
  }

  function cancelLogin() {
    if (!authorized) return;
    dom.loginScreen.hidden = true;
    dom.appShell.hidden = false;
    dom.loginCancel.hidden = true;
    dom.tokenInput.value = "";
    setError(dom.loginError, "");
    document.body.classList.remove("has-overlay");
    if (previousFocus && previousFocus.isConnected) previousFocus.focus();
    previousFocus = null;
  }

  async function apiRequest(path, options = {}) {
    const method = options.method || "GET";
    const headers = {
      "Accept": "application/json",
      "Authorization": "Bearer " + token,
    };
    const init = {
      method,
      headers,
      credentials: "same-origin",
      cache: "no-store",
    };
    if (Object.prototype.hasOwnProperty.call(options, "body")) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }

    let response;
    try {
      response = await fetch(path, init);
    } catch (error) {
      throw new ApiError("无法连接服务，请确认服务正在运行后重试。");
    }

    let rawText = "";
    try {
      rawText = await response.text();
    } catch (error) {
      rawText = "";
    }

    let payload = null;
    let hasJson = false;
    if (rawText) {
      try {
        payload = JSON.parse(rawText);
        hasJson = true;
      } catch (error) {
        hasJson = false;
      }
    }
    const serverMessage = hasJson && payload && typeof payload.error === "string"
      ? payload.error.trim()
      : "";

    if (response.status === 401) {
      const message = serverMessage || "访问令牌无效或已失效，请重新输入。";
      handleUnauthorized(message);
      throw new ApiError(message, 401, true, payload);
    }
    if (!response.ok) {
      throw new ApiError(
        serverMessage || `请求未完成（HTTP ${response.status}）。`,
        response.status,
        false,
        payload,
      );
    }
    if (!hasJson || payload === null || typeof payload !== "object") {
      throw new ApiError("服务返回了无法识别的响应。", response.status);
    }
    return payload;
  }

  async function loadState(options = {}) {
    const { initial = false, fromLogin = false, quiet = false } = options;
    try {
      const raw = await apiRequest(API.state);
      const next = normalizeState(raw);
      if (localFailures.length > 0) {
        const known = new Set();
        next.messages.forEach((message) => {
          if (message.runs.length > 0) {
            known.add(String(message.project_id) + "|" + runsSignature(message.runs));
          }
        });
        localFailures = localFailures.filter(
          (failure) => failure.runs.length === 0
            || !known.has(String(failure.project_id) + "|" + runsSignature(failure.runs)),
        );
      }
      if (fromLogin) localFailures = [];
      applyState(next);
      authorized = true;
      dom.bootScreen.hidden = true;
      dom.loginScreen.hidden = true;
      dom.loginCancel.hidden = true;
      dom.tokenInput.value = "";
      previousFocus = null;
      setError(dom.loginError, "");
      dom.appShell.hidden = false;
      document.body.classList.remove("has-overlay");
      dom.lastSync.textContent = "同步于 " + new Date().toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.unauthorized) return false;
      const message = getErrorMessage(error);
      if (fromLogin) {
        setError(dom.loginError, message);
      } else if (initial) {
        showBootError(message);
      } else if (!quiet) {
        showToast(message, "error");
      }
      return false;
    }
  }

  function applyState(next) {
    const previousProjectId = selectedProjectId;
    appState = next;
    const selectedExists = appState.projects.some(
      (project) => sameId(project.id, selectedProjectId),
    );
    if (!selectedExists) {
      selectedProjectId = appState.projects.length > 0 ? appState.projects[0].id : null;
    }
    if (!sameId(previousProjectId, selectedProjectId)) selectedWorker = "auto";
    if (appState.projects.length === 0 && !autoOpenedNewProject) {
      newProjectOpen = true;
      autoOpenedNewProject = true;
    }
    renderAll();
  }

  function renderAll() {
    renderTopbar();
    renderWorkerControls();
    renderProjects();
    renderNewProjectForm();
    renderChat();
    renderTabs();
    renderBrief();
    renderWork();
    renderPreferences();
    renderInsights();
    updateProjectBoundControls();
  }

  function renderTopbar() {
    const project = currentProject();
    dom.topProjectName.textContent = project ? project.name : "尚未创建项目";
    document.title = project ? `${project.name} · 主脑工作台` : "主脑工作台";

    const configured = Boolean(appState && appState.configured);
    const chiefModel = appState ? appState.model : "";
    dom.modelStatus.classList.remove("is-ok", "is-warn");
    dom.chiefModelBadge.classList.remove("is-ok", "is-warn");
    if (configured) {
      dom.modelStatus.classList.add("is-ok");
      dom.modelStatusText.textContent = chiefModel
        ? `主脑模型 · ${chiefModel}`
        : "主脑模型已配置";
      dom.chiefModelBadge.classList.add("is-ok");
      dom.chiefModelName.textContent = chiefModel || "已配置";
      dom.chiefModelBadge.removeAttribute("title");
      dom.modelStatus.removeAttribute("title");
    } else {
      dom.modelStatus.classList.add("is-warn");
      dom.modelStatusText.textContent = "模型未配置";
      dom.chiefModelBadge.classList.add("is-warn");
      dom.chiefModelName.textContent = "未配置";
      dom.chiefModelBadge.title = "主脑模型未配置，聊天暂不可用。";
      dom.modelStatus.title = "模型未配置，聊天暂不可用。";
    }
    dom.modelNotice.hidden = configured;
  }

  function workerDisplayName(worker) {
    return worker.name || worker.id || "Worker";
  }

  function workerModelName(worker) {
    return worker.model || "模型未注明";
  }

  function workerOption(value, label) {
    const option = node("option", "", label);
    option.value = value;
    return option;
  }

  function workerAvailableForProject(worker, projectId) {
    if (projectId === null || projectId === undefined) return false;
    if (worker.project_id !== null && worker.project_id !== undefined) {
      return sameId(worker.project_id, projectId);
    }
    return worker.executor !== "opencode";
  }

  function workersForCurrentProject() {
    const project = currentProject();
    if (!project || !appState) return [];
    return appState.workers.filter(
      (worker) => workerAvailableForProject(worker, project.id),
    );
  }

  function workerCapabilityTags(worker) {
    const tags = [];
    if (worker.executor === "opencode") {
      tags.push(["OpenCode", "executor"]);
    } else if (worker.executor && worker.executor !== "chat") {
      tags.push([worker.executor, "executor"]);
    }
    if (worker.mode === "edit") tags.push(["可写", "write"]);
    else if (worker.mode === "read") tags.push(["只读", "read"]);
    else if (worker.mode) tags.push([worker.mode, "neutral"]);
    if (worker.check === "unittest") tags.push(["运行测试", "check-on"]);
    else if (worker.check === "none") tags.push(["不运行测试", "check-off"]);
    else if (worker.check) tags.push(["测试：" + worker.check, "check-on"]);
    if (worker.executor === "opencode" || typeof worker.auto === "boolean") {
      tags.push(worker.auto === true ? ["可自动", "auto"] : ["仅手动", "manual"]);
    }
    return tags;
  }

  function workerPermissionText(worker) {
    return workerCapabilityTags(worker).map((tag) => tag[0]).join(" · ");
  }

  function updateWorkerHelp(workers = workersForCurrentProject()) {
    if (!workers || workers.length === 0) {
      dom.workerHelp.textContent = "";
      return;
    }
    let text = "";
    if (selectedWorker === "auto") {
      text = "由主脑决定是否分派。";
      if (workers.some((w) => w.executor === "opencode")) {
        text += "仅手动的成员不会参与。";
      }
    } else if (selectedWorker === "none") {
      text = "本次不委派 Worker，由主脑直接处理。";
    } else if (selectedWorker === "all") {
      text = workers.some((w) => w.executor === "opencode")
        ? "包括仅手动的 OpenCode 成员，可写成员可能修改文件。分工无效时停止。"
        : "全部成员参与。分工格式异常时，各成员会收到本次消息原文。";
    } else {
      const worker = workers.find((item) => item.id === selectedWorker);
      if (!worker) {
        text = "由主脑决定是否分派。";
      } else {
        const description = (worker.description || workerDisplayName(worker))
          .replace(/[。.!！?？]+$/, "");
        const permissions = workerPermissionText(worker);
        text = description + "。"
          + (permissions ? `权限：${permissions}。` : "")
          + (worker.executor === "opencode" ? "分工无效时停止。" : "分工格式异常时将收到本次消息原文。");
      }
    }
    dom.workerHelp.textContent = text;
  }

  function renderWorkerControls() {
    const workers = workersForCurrentProject();
    dom.workerSelect.replaceChildren();
    dom.workerRoster.replaceChildren();
    dom.workerHelp.textContent = "";
    if (workers.length === 0) {
      selectedWorker = "auto";
      dom.dispatchBar.hidden = true;
      dom.workerRoster.hidden = true;
      return;
    }

    dom.dispatchBar.hidden = false;
    dom.workerRoster.hidden = false;
    dom.workerSelect.append(
      workerOption("auto", "自动 · 由主脑决定"),
      workerOption("none", "不委派"),
    );
    const group = node("optgroup");
    group.label = "指定 Worker";
    workers.forEach((worker) => {
      const executor = worker.executor === "opencode" ? "OpenCode · " : "";
      group.append(workerOption(
        worker.id,
        `${executor}${workerDisplayName(worker)} · ${workerModelName(worker)}`,
      ));
    });
    dom.workerSelect.append(group, workerOption("all", "当前项目全部 Worker"));

    const allowed = ["auto", "none", "all"].concat(workers.map((worker) => worker.id));
    if (!allowed.includes(selectedWorker)) selectedWorker = "auto";
    dom.workerSelect.value = selectedWorker;

    workers.forEach((worker) => {
      const chip = node("span", "worker-chip");
      chip.setAttribute("role", "listitem");
      const main = node("span", "worker-chip-main");
      main.append(
        node("span", "worker-chip-name", workerDisplayName(worker)),
        node("span", "worker-chip-model", workerModelName(worker)),
      );
      chip.append(main);
      const capabilities = workerCapabilityTags(worker);
      if (capabilities.length > 0) {
        const capabilityLine = node("span", "worker-capabilities");
        capabilities.forEach(([label, modifier]) => {
          capabilityLine.append(node(
            "span",
            "worker-tag worker-tag--" + modifier,
            label,
          ));
        });
        chip.append(capabilityLine);
      }
      dom.workerRoster.append(chip);
    });
    updateWorkerHelp(workers);
  }

  function onWorkerChange() {
    selectedWorker = dom.workerSelect.value || "auto";
    updateWorkerHelp(workersForCurrentProject());
  }

  function projectInitial(name) {
    const chars = Array.from(asText(name).trim());
    return (chars[0] || "项").toUpperCase();
  }

  function renderProjects() {
    dom.projectList.replaceChildren();
    const projects = appState ? appState.projects : [];
    projects.forEach((project) => {
      const item = node("li", "project-item");
      const button = node("button", "project-button");
      button.type = "button";
      button.dataset.projectId = String(project.id);
      const active = sameId(project.id, selectedProjectId);
      if (active) {
        button.classList.add("is-active");
        button.setAttribute("aria-current", "true");
      } else {
        button.removeAttribute("aria-current");
      }
      const avatar = node("span", "project-avatar", projectInitial(project.name));
      avatar.setAttribute("aria-hidden", "true");
      const name = node("span", "project-name", project.name || "未命名项目");
      button.append(avatar, name);
      const count = projectOpenCount(project.id);
      if (count > 0) {
        const badge = node("span", "project-badge", String(count));
        badge.setAttribute("aria-label", `未解决记录 ${count} 项`);
        button.append(badge);
      }
      item.append(button);
      dom.projectList.append(item);
    });
    dom.projectEmpty.hidden = projects.length > 0;
  }

  function renderNewProjectForm() {
    dom.newProjectForm.hidden = !newProjectOpen;
    dom.newProjectBtn.setAttribute("aria-expanded", String(newProjectOpen));
  }

  function closeNewProjectForm() {
    newProjectOpen = false;
    dom.projectNameInput.value = "";
    clearError(dom.projectError);
    renderNewProjectForm();
  }

  function buildRunItem(run) {
    const isWorker = run.role === "worker";
    const isChief = run.role === "chief";
    const roleClass = isWorker ? "run-item--worker" : isChief ? "run-item--chief" : "run-item--other";
    const badgeClass = isWorker
      ? "run-role-badge--worker"
      : isChief ? "run-role-badge--chief" : "run-role-badge--other";
    const failed = run.status === "failed";
    const item = node(
      "li",
      "run-item " + roleClass + (failed ? " run-item--failed" : ""),
    );

    const head = node("div", "run-head");
    const actor = node("div", "run-actor");
    const roleLabel = RUN_ROLES[run.role] || run.role || "执行者";
    actor.append(node("span", "run-role-badge " + badgeClass, roleLabel));
    const actorName = run.name || (isWorker ? "Worker" : isChief ? "主脑" : "");
    if (actorName && actorName !== roleLabel) {
      actor.append(node("span", "run-name", actorName));
    }

    const tags = node("div", "run-tags");
    tags.append(
      node("span", "run-stage", RUN_STAGES[run.stage] || run.stage || "未标注"),
      node("span", "run-model", run.model || "模型未注明"),
    );
    const statusClass = failed
      ? "run-status--failed"
      : run.status === "ok" ? "run-status--ok" : "run-status--other";
    tags.append(node(
      "span",
      "run-status " + statusClass,
      RUN_STATUSES[run.status] || run.status || "未标注",
    ));
    head.append(actor, tags);
    item.append(head);

    const task = node("div", "run-field");
    task.append(
      node("span", "run-field-label", "任务"),
      node("p", "run-text", run.task || "未记录任务"),
    );
    const output = node("div", "run-field");
    output.append(
      node("span", "run-field-label", "结果"),
      node("p", "run-text", run.output || "未记录结果"),
    );
    item.append(task, output);

    const hasTrace = run.executor === "opencode"
      || run.tools.length > 0
      || run.changed.length > 0
      || Boolean(run.check);
    if (hasTrace) {
      const trace = node("dl", "run-trace");
      const addRow = (label, valueNode) => {
        const row = node("div", "run-trace-row");
        const value = node("dd", "run-trace-value");
        value.append(valueNode);
        row.append(node("dt", "run-trace-label", label), value);
        trace.append(row);
      };

      addRow(
        "执行器",
        node(
          "span",
          "run-executor" + (run.executor ? "" : " run-trace-empty"),
          RUN_EXECUTORS[run.executor] || run.executor || "未记录执行器",
        ),
      );

      const tools = node("span", "run-chip-list");
      if (run.tools.length > 0) {
        run.tools.forEach((tool) => tools.append(node("span", "run-chip run-chip--tool", tool)));
      } else {
        tools.append(node("span", "run-trace-empty", "未记录工具"));
      }
      addRow("工具", tools);

      const changed = node("span", "run-chip-list");
      if (run.changed.length > 0) {
        run.changed.forEach((file) => changed.append(node("span", "run-chip run-chip--path", file)));
      } else {
        changed.append(node("span", "run-trace-empty", "未记录改动"));
      }
      addRow("写回", changed);

      addRow(
        "测试",
        node(
          "span",
          "run-check" + (run.check ? "" : " run-trace-empty"),
          run.check || "未记录测试结论",
        ),
      );
      item.append(trace);
    }
    return item;
  }

  function buildRunDetails(runs, expanded = false) {
    const details = node("details", "run-details");
    details.open = expanded === true;
    const summary = node("summary", "run-summary");
    const models = [...new Set(runs.map((run) => run.model).filter(Boolean))];
    const meta = models.length > 0
      ? `${runs.length} 步 · ${models.join(" / ")}`
      : `${runs.length} 步 · 模型未注明`;
    summary.append(
      node("span", "run-summary-title", "执行明细"),
      node("span", "run-summary-meta", meta),
    );
    const list = node("ol", "run-list");
    runs.forEach((run) => list.append(buildRunItem(run)));
    details.append(summary, list);
    return details;
  }

  function buildMessage(message) {
    const isUser = message.role === "user";
    const isFailure = message.localFailure === true;
    const article = node(
      "article",
      "message " + (isUser ? "message--user" : "message--assistant")
        + (isFailure ? " message--failed" : ""),
    );
    const avatar = node("div", "message-avatar", isFailure ? "!" : isUser ? "我" : "脑");
    avatar.setAttribute("aria-hidden", "true");
    const body = node("div", "message-body");
    const meta = node("div", "message-meta");
    const author = isFailure
      ? "执行失败"
      : isUser ? "我" : message.role === "assistant" ? "主脑" : (message.role || "消息");
    const authorNode = node("span", "message-author", author);
    const timeNode = node("time", "message-time", formatTimestamp(message.created_at));
    meta.append(authorNode, timeNode);
    const content = node("div", "message-content", message.content);
    body.append(meta, content);
    if (message.role === "assistant" && message.runs.length > 0) {
      body.append(buildRunDetails(message.runs, isFailure));
    }
    article.append(avatar, body);
    return article;
  }

  function renderChat() {
    const project = currentProject();
    dom.chatHeading.textContent = project ? project.name : "尚未创建项目";
    const serverMessages = project && appState
      ? appState.messages.filter((message) => sameId(message.project_id, project.id))
      : [];
    const failures = project
      ? localFailures.filter((failure) => sameId(failure.project_id, project.id))
      : [];
    const messages = serverMessages.concat(failures).sort((left, right) => {
      const leftTime = Date.parse(left.created_at);
      const rightTime = Date.parse(right.created_at);
      if (Number.isFinite(leftTime) && Number.isFinite(rightTime) && leftTime !== rightTime) {
        return leftTime - rightTime;
      }
      return 0;
    });
    dom.messageList.replaceChildren();
    messages.forEach((message) => dom.messageList.append(buildMessage(message)));

    let emptyTitle = "";
    let emptyText = "";
    if (!project) {
      emptyTitle = "先创建一个项目";
      emptyText = "在左侧新建项目后，就可以和主脑一起推进它。";
    } else if (!appState || !appState.configured) {
      emptyTitle = "聊天暂不可用";
      emptyText = "请配置模型并重启服务，然后刷新页面。";
    } else if (messages.length === 0) {
      emptyTitle = "从第一条消息开始";
      emptyText = "说清目标、已有证据，或一个需要权衡的决定。";
    }
    dom.chatEmpty.hidden = messages.length > 0;
    if (emptyTitle) {
      dom.chatEmptyTitle.textContent = emptyTitle;
      dom.chatEmptyText.textContent = emptyText;
    }
    updateChatAvailability();
    scrollMessagesToBottom();
  }

  function scrollMessagesToBottom() {
    window.requestAnimationFrame(() => {
      dom.messageScroll.scrollTop = dom.messageScroll.scrollHeight;
    });
  }

  function updateChatAvailability() {
    const project = currentProject();
    const configured = Boolean(appState && appState.configured);
    const ready = Boolean(project && configured && !chatBusy);
    dom.chatInput.disabled = !ready;
    dom.workerSelect.disabled = !ready;
    dom.chatSend.disabled = !ready;
    dom.chatSend.classList.toggle("is-busy", chatBusy);
    dom.chatForm.classList.toggle("is-disabled", !ready);

    if (!appState) {
      dom.chatInput.placeholder = "正在加载…";
    } else if (!configured) {
      dom.chatInput.placeholder = "模型未配置，暂时无法发送消息";
    } else if (!project) {
      dom.chatInput.placeholder = "请先创建或选择项目";
    } else {
      dom.chatInput.placeholder = "向主脑描述你的问题或决定…";
    }
  }

  function updateProjectBoundControls() {
    const hasProject = Boolean(currentProject());
    dom.workFields.disabled = !hasProject;
    dom.feedbackFields.disabled = !hasProject;
    dom.feedbackShortcut.disabled = !hasProject;
  }

  function tabElements(key) {
    return {
      tab: dom["tab" + key[0].toUpperCase() + key.slice(1)],
      panel: dom["panel" + key[0].toUpperCase() + key.slice(1)],
    };
  }

  function setBadge(element, count) {
    element.textContent = count > 0 ? String(count) : "";
    element.hidden = count <= 0;
  }

  function renderTabs() {
    const project = currentProject();
    const openWork = project && appState
      ? appState.work.filter((item) => sameId(item.project_id, project.id)
        && (item.status === "failure" || item.status === "decision")).length
      : 0;
    const pendingPreferences = project && appState
      ? appState.preferences.filter((item) => sameId(item.project_id, project.id)
        && item.status === "pending").length
      : 0;
    setBadge(dom.badgeWork, openWork);
    setBadge(dom.badgePrefs, pendingPreferences);

    TABS.forEach((key) => {
      const { tab, panel } = tabElements(key);
      const selected = activeTab === key;
      tab.classList.toggle("is-active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      panel.hidden = !selected;
    });
  }

  function activateTab(key, moveFocus = false) {
    if (!TABS.includes(key)) return;
    activeTab = key;
    renderTabs();
    if (moveFocus) {
      const { tab } = tabElements(key);
      tab.focus();
    }
  }

  function appendEmpty(container, text) {
    container.replaceChildren(node("p", "empty-note", text));
  }

  function appendBriefBlock(title, tone, items, emptyText) {
    const block = node("section", "brief-block brief-block--" + tone);
    const head = node("div", "brief-block-head");
    const mark = node("span", "brief-mark brief-mark--" + tone);
    mark.setAttribute("aria-hidden", "true");
    head.append(mark, node("h3", "", title));
    block.append(head);
    if (items.length > 0) {
      const list = node("ul", "brief-list");
      items.forEach((text) => list.append(node("li", "brief-item", text)));
      block.append(list);
    } else {
      block.append(node("p", "brief-empty", emptyText));
    }
    dom.briefBody.append(block);
  }

  function renderBrief() {
    const archived = Boolean(archivedBrief);
    const brief = archived ? archivedBrief : (appState ? appState.brief : null);
    dom.briefHeading.textContent = archived ? "往日简报" : "今日简报";
    dom.briefDate.textContent = brief && brief.date ? brief.date : "—";
    dom.briefTodayBtn.hidden = !archived;
    dom.briefBody.replaceChildren();

    const todayBrief = appState ? appState.brief : null;
    if (todayBrief && DATE_PATTERN.test(todayBrief.date)) {
      dom.briefDateInput.max = todayBrief.date;
    } else {
      dom.briefDateInput.removeAttribute("max");
    }

    if (!brief) {
      dom.briefBody.append(node("p", "empty-note", "简报暂时不可用。"));
      return;
    }
    appendBriefBlock(
      "成果",
      "outcome",
      brief["成果"],
      archived ? "该日暂无重要成果。" : "今日暂无重要成果。",
    );
    appendBriefBlock("风险", "risk", brief["风险"], "暂无未解决风险。");
    appendBriefBlock(
      "待决策",
      "decision",
      brief["待决策"],
      archived ? "该日暂无待本人决策。" : "暂无待本人决策。",
    );
  }

  function buildWorkCard(item) {
    const status = WORK_STATUS[item.status] || { label: item.status || "未知", className: "badge--neutral" };
    const statusClass = WORK_STATUS[item.status] ? "entry-card--" + item.status : "";
    const card = node("article", ("entry-card " + statusClass).trim());
    const head = node("div", "entry-head");
    head.append(
      node("h3", "entry-title", item.title || "未命名记录"),
      node("span", "badge " + status.className, status.label),
    );
    card.append(head);
    if (item.detail) card.append(node("p", "entry-detail", item.detail));
    const meta = node("div", "entry-meta");
    meta.append(node("span", "", "W-" + item.id + " · " + formatTimestamp(item.created_at)));
    card.append(meta);
    if (item.status === "failure" || item.status === "decision") {
      const actions = node("div", "entry-actions");
      const button = node("button", "button-secondary button-small", "标记解决");
      button.type = "button";
      button.dataset.action = "resolve";
      button.dataset.id = String(item.id);
      actions.append(button);
      card.append(actions);
    }
    return card;
  }

  function renderWork() {
    const project = currentProject();
    const items = project && appState
      ? appState.work.filter((item) => sameId(item.project_id, project.id))
      : [];
    dom.workCount.textContent = project ? `${items.length} 条` : "";
    dom.workList.replaceChildren();
    if (!project) {
      appendEmpty(dom.workList, "选择一个项目后查看记录。");
      return;
    }
    if (items.length === 0) {
      appendEmpty(dom.workList, "还没有记录，添加第一条进展或待决策。");
      return;
    }
    items.forEach((item) => dom.workList.append(buildWorkCard(item)));
  }

  function preferenceAction(item, action, label, className) {
    const button = node("button", className, label);
    button.type = "button";
    button.dataset.action = "preference";
    button.dataset.id = String(item.id);
    button.dataset.status = action;
    return button;
  }

  function buildPreferenceCard(item) {
    const status = PREFERENCE_STATUS[item.status] || { label: item.status || "未知", className: "badge--neutral" };
    const card = node("article", "entry-card");
    card.append(node("p", "preference-text", item.text));
    const meta = node("div", "entry-meta");
    meta.append(
      node("span", "badge " + status.className, status.label),
      node("span", "", "提及 " + formatCount(item.count) + " 次"),
      node("span", "", item.source),
    );
    card.append(meta);
    const actions = node("div", "entry-actions");
    if (item.status === "pending") {
      actions.append(
        preferenceAction(item, "confirmed", "确认", "button-primary button-small"),
        preferenceAction(item, "dismissed", "忽略", "button-secondary button-small"),
      );
    } else if (item.status === "confirmed") {
      actions.append(preferenceAction(item, "dismissed", "撤销", "button-secondary button-small"));
    } else if (item.status === "dismissed") {
      actions.append(preferenceAction(item, "confirmed", "重新确认", "button-secondary button-small"));
    } else {
      actions.append(
        preferenceAction(item, "confirmed", "确认", "button-primary button-small"),
        preferenceAction(item, "dismissed", "忽略", "button-secondary button-small"),
      );
    }
    card.append(actions);
    return card;
  }

  function renderPreferences() {
    const project = currentProject();
    const items = project && appState
      ? appState.preferences.filter((item) => sameId(item.project_id, project.id))
      : [];
    dom.preferenceCount.textContent = project ? `${items.length} 条` : "";
    dom.preferenceList.replaceChildren();
    if (!project) {
      appendEmpty(dom.preferenceList, "选择一个项目后查看偏好。");
      return;
    }
    if (items.length === 0) {
      appendEmpty(dom.preferenceList, "还没有偏好反馈。");
      return;
    }
    items.forEach((item) => dom.preferenceList.append(buildPreferenceCard(item)));
  }

  function buildLessonCard(item) {
    const card = node("article", "entry-card");
    const meta = node("div", "entry-meta");
    meta.append(
      node("span", "topic-pill", item.topic || "未分类"),
      node("span", "", "出现 " + formatCount(item.count) + " 次"),
      node("span", "", "最近依据 W-" + item.workId),
    );
    card.append(meta, node("p", "lesson-text", item.text));
    return card;
  }

  function buildOpportunityCard(item) {
    const card = node("article", "entry-card opportunity-card");
    if (item.projects.length > 0) {
      const projectLine = node("div", "opportunity-projects");
      item.projects.forEach((name, index) => {
        if (index > 0) projectLine.append(node("span", "project-link-arrow", "↔"));
        projectLine.append(node("span", "project-pill", name || "未命名项目"));
      });
      card.append(projectLine);
    }
    if (item.refs.length > 0) {
      const refs = node("div", "opportunity-refs");
      item.refs.forEach((reference) => refs.append(node("span", "ref-pill", reference)));
      card.append(refs);
    }
    card.append(node("p", "entry-detail", item.text));
    return card;
  }

  function renderInsights() {
    const project = currentProject();
    const lessons = project && appState
      ? appState.lessons.filter((item) => sameId(item.project_id, project.id))
      : [];
    dom.lessonCount.textContent = project ? `${lessons.length} 条` : "";
    dom.lessonList.replaceChildren();
    if (!project) {
      appendEmpty(dom.lessonList, "选择一个项目后查看项目经验。");
    } else if (lessons.length === 0) {
      appendEmpty(dom.lessonList, "这个项目还没有沉淀经验。");
    } else {
      lessons.forEach((item) => dom.lessonList.append(buildLessonCard(item)));
    }

    const opportunities = appState ? appState.opportunities : [];
    dom.opportunityCount.textContent = `${opportunities.length} 条`;
    dom.opportunityList.replaceChildren();
    if (opportunities.length === 0) {
      appendEmpty(dom.opportunityList, "暂未发现跨项目机会。");
    } else {
      opportunities.forEach((item) => dom.opportunityList.append(buildOpportunityCard(item)));
    }
  }

  function selectProject(id) {
    if (!appState) return;
    const project = appState.projects.find((item) => sameId(item.id, id));
    if (!project) return;
    if (!sameId(project.id, selectedProjectId)) selectedWorker = "auto";
    selectedProjectId = project.id;
    clearError(dom.chatError);
    renderAll();
  }

  async function onLoginSubmit(event) {
    event.preventDefault();
    if (loginBusy) return;
    loginBusy = true;
    const candidate = dom.tokenInput.value.trim();
    setTextButtonBusy(dom.loginSubmit, true, "验证中…");
    clearError(dom.loginError);
    token = candidate;
    try {
      await loadState({ fromLogin: true });
    } finally {
      loginBusy = false;
      setTextButtonBusy(dom.loginSubmit, false);
    }
  }

  function onTokenToggle() {
    const reveal = dom.tokenInput.type === "password";
    dom.tokenInput.type = reveal ? "text" : "password";
    dom.tokenToggle.textContent = reveal ? "隐藏" : "显示";
    dom.tokenToggle.setAttribute("aria-label", reveal ? "隐藏访问令牌" : "显示访问令牌");
  }

  function openTokenGate() {
    if (!authorized) {
      showLoginScreen("", false);
      return;
    }
    previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    showLoginScreen("", true);
  }

  function toggleNewProjectForm() {
    newProjectOpen = !newProjectOpen;
    renderNewProjectForm();
    if (newProjectOpen) {
      clearError(dom.projectError);
      window.requestAnimationFrame(() => dom.projectNameInput.focus());
    } else {
      closeNewProjectForm();
    }
  }

  async function onNewProjectSubmit(event) {
    event.preventDefault();
    const name = dom.projectNameInput.value.trim();
    if (!name) {
      setError(dom.projectError, "请输入项目名称。");
      dom.projectNameInput.focus();
      return;
    }
    clearError(dom.projectError);
    setTextButtonBusy(dom.projectCreateBtn, true, "创建中…");
    dom.projectCancelBtn.disabled = true;
    try {
      const result = await apiRequest(API.projects, {
        method: "POST",
        body: { name },
      });
      if (result && result.id !== null && result.id !== undefined) {
        selectedProjectId = result.id;
        selectedWorker = "auto";
      }
      dom.projectNameInput.value = "";
      newProjectOpen = false;
      const refreshed = await loadState();
      if (refreshed) {
        showToast("项目已创建", "success");
        window.requestAnimationFrame(() => {
          if (!dom.chatInput.disabled) dom.chatInput.focus();
        });
      }
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        setError(dom.projectError, getErrorMessage(error));
      }
    } finally {
      setTextButtonBusy(dom.projectCreateBtn, false);
      dom.projectCancelBtn.disabled = false;
    }
  }

  async function onChatSubmit(event) {
    if (event) event.preventDefault();
    if (chatBusy) return;
    const project = currentProject();
    if (!appState || !appState.configured) {
      setError(dom.chatError, "模型尚未配置，暂时无法发送消息。");
      return;
    }
    if (!project) {
      setError(dom.chatError, "请先创建或选择项目。");
      return;
    }
    const message = dom.chatInput.value.trim();
    if (!message) {
      setError(dom.chatError, "请先输入消息。");
      dom.chatInput.focus();
      return;
    }
    clearError(dom.chatError);
    chatBusy = true;
    updateChatAvailability();
    const payload = { project_id: project.id, message };
    const availableWorkers = workersForCurrentProject();
    if (availableWorkers.length > 0) {
      const allowed = ["auto", "none", "all"].concat(
        availableWorkers.map((worker) => worker.id),
      );
      payload.worker = allowed.includes(selectedWorker) ? selectedWorker : "auto";
    }
    try {
      await apiRequest(API.chat, {
        method: "POST",
        body: payload,
      });
      dom.chatInput.value = "";
      const refreshed = await loadState();
      if (refreshed) scrollMessagesToBottom();
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        const failureMessage = getErrorMessage(error);
        setError(dom.chatError, failureMessage);
        if (
          error instanceof ApiError
          && error.status === 502
          && error.payload
          && Array.isArray(error.payload.runs)
        ) {
          addLocalFailure(project.id, failureMessage, normalizeRuns(error.payload.runs));
          renderChat();
          scrollMessagesToBottom();
        }
      }
    } finally {
      chatBusy = false;
      updateChatAvailability();
    }
  }

  async function onWorkSubmit(event) {
    event.preventDefault();
    const project = currentProject();
    if (!project) {
      setError(dom.workError, "请先创建或选择项目。");
      return;
    }
    const title = dom.workTitle.value.trim();
    const detail = dom.workDetail.value.trim();
    const status = dom.workStatus.value;
    if (!title) {
      setError(dom.workError, "请填写记录标题。");
      dom.workTitle.focus();
      return;
    }
    if (!["success", "failure", "decision"].includes(status)) {
      setError(dom.workError, "请选择记录状态。");
      return;
    }
    clearError(dom.workError);
    setTextButtonBusy(dom.workSubmit, true, "保存中…");
    try {
      await apiRequest(API.work, {
        method: "POST",
        body: { project_id: project.id, title, detail, status },
      });
      dom.workTitle.value = "";
      dom.workDetail.value = "";
      dom.workStatus.value = "success";
      const refreshed = await loadState();
      if (refreshed) showToast("记录已添加", "success");
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        setError(dom.workError, getErrorMessage(error));
      }
    } finally {
      setTextButtonBusy(dom.workSubmit, false);
    }
  }

  async function onFeedbackSubmit(event) {
    event.preventDefault();
    const project = currentProject();
    if (!project) {
      setError(dom.feedbackError, "请先创建或选择项目。");
      return;
    }
    const text = dom.feedbackInput.value.trim();
    if (!text) {
      setError(dom.feedbackError, "请先填写需要纠正的内容。");
      dom.feedbackInput.focus();
      return;
    }
    clearError(dom.feedbackError);
    setTextButtonBusy(dom.feedbackSubmit, true, "提交中…");
    try {
      await apiRequest(API.feedback, {
        method: "POST",
        body: { project_id: project.id, text },
      });
      dom.feedbackInput.value = "";
      const refreshed = await loadState();
      if (refreshed) showToast("纠正已提交", "success");
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        setError(dom.feedbackError, getErrorMessage(error));
      }
    } finally {
      setTextButtonBusy(dom.feedbackSubmit, false);
    }
  }

  async function onResolveClick(button) {
    if (!appState) return;
    const item = appState.work.find((work) => String(work.id) === button.dataset.id);
    if (!item || item.status === "resolved") return;
    setTextButtonBusy(button, true, "处理中…");
    try {
      await apiRequest(API.resolve, {
        method: "POST",
        body: { id: item.id },
      });
      const refreshed = await loadState();
      if (refreshed) showToast("已标记为解决", "success");
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        showToast(getErrorMessage(error), "error");
      }
    } finally {
      if (button.isConnected) setTextButtonBusy(button, false);
    }
  }

  async function onPreferenceClick(button) {
    if (!appState) return;
    const status = button.dataset.status;
    if (status !== "confirmed" && status !== "dismissed") return;
    const item = appState.preferences.find(
      (preference) => String(preference.id) === button.dataset.id,
    );
    if (!item) return;
    const oldStatus = item.status;
    setTextButtonBusy(button, true, "保存中…");
    try {
      await apiRequest(API.preferences, {
        method: "POST",
        body: { id: item.id, status },
      });
      const refreshed = await loadState();
      if (refreshed) {
        let message = "偏好已更新";
        if (status === "confirmed") {
          message = oldStatus === "dismissed" ? "已重新确认偏好" : "偏好已确认";
        } else if (status === "dismissed") {
          message = oldStatus === "confirmed" ? "偏好已撤销" : "偏好已忽略";
        }
        showToast(message, "success");
      }
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        showToast(getErrorMessage(error), "error");
      }
    } finally {
      if (button.isConnected) setTextButtonBusy(button, false);
    }
  }

  async function onBriefDateSubmit(event) {
    event.preventDefault();
    if (briefBusy) return;
    const date = dom.briefDateInput.value.trim();
    if (!DATE_PATTERN.test(date)) {
      setError(dom.briefDateError, "请选择要查看的日期。");
      dom.briefDateInput.focus();
      return;
    }
    clearError(dom.briefDateError);
    briefBusy = true;
    setTextButtonBusy(dom.briefDateBtn, true, "读取中…");
    try {
      const raw = await apiRequest(API.brief + "?date=" + encodeURIComponent(date));
      const next = normalizeBrief(raw);
      if (!next) throw new ApiError("简报返回格式无法识别。");
      archivedBrief = next;
      renderBrief();
    } catch (error) {
      if (!(error instanceof ApiError && error.unauthorized)) {
        setError(dom.briefDateError, getErrorMessage(error));
      }
    } finally {
      briefBusy = false;
      setTextButtonBusy(dom.briefDateBtn, false);
    }
  }

  function onTodayBrief() {
    archivedBrief = null;
    dom.briefDateInput.value = "";
    clearError(dom.briefDateError);
    renderBrief();
  }

  async function onRefresh() {
    if (refreshBusy) return;
    refreshBusy = true;
    dom.refreshBtn.disabled = true;
    dom.refreshBtn.classList.add("is-busy");
    try {
      const refreshed = await loadState();
      if (refreshed) showToast("数据已刷新", "success");
    } finally {
      refreshBusy = false;
      dom.refreshBtn.disabled = false;
      dom.refreshBtn.classList.remove("is-busy");
    }
  }

  function onTabKeydown(event) {
    const index = TABS.indexOf(activeTab);
    let nextIndex = null;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % TABS.length;
    else if (event.key === "ArrowLeft") nextIndex = (index - 1 + TABS.length) % TABS.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = TABS.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    activateTab(TABS[nextIndex], true);
  }

  function openFeedbackFromShortcut() {
    if (!currentProject()) return;
    activateTab("prefs");
    window.requestAnimationFrame(() => {
      if (!dom.feedbackInput.disabled) dom.feedbackInput.focus();
    });
  }

  function bindEvents() {
    dom.bootRetry.addEventListener("click", () => {
      showBootLoading();
      loadState({ initial: true });
    });
    dom.bootOpenLogin.addEventListener("click", () => {
      showLoginScreen("", false);
    });
    dom.loginForm.addEventListener("submit", onLoginSubmit);
    dom.loginCancel.addEventListener("click", cancelLogin);
    dom.tokenToggle.addEventListener("click", onTokenToggle);
    dom.tokenBtn.addEventListener("click", openTokenGate);
    dom.refreshBtn.addEventListener("click", onRefresh);

    dom.newProjectBtn.addEventListener("click", toggleNewProjectForm);
    dom.projectCancelBtn.addEventListener("click", closeNewProjectForm);
    dom.newProjectForm.addEventListener("submit", onNewProjectSubmit);
    dom.projectNameInput.addEventListener("input", () => clearError(dom.projectError));
    dom.projectList.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-project-id]");
      if (button) selectProject(button.dataset.projectId);
    });

    dom.chatForm.addEventListener("submit", onChatSubmit);
    dom.workerSelect.addEventListener("change", onWorkerChange);
    dom.chatInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        dom.chatForm.requestSubmit();
      }
    });
    dom.chatInput.addEventListener("input", () => clearError(dom.chatError));

    dom.tabBar.addEventListener("click", (event) => {
      const tab = event.target.closest("button[data-tab]");
      if (tab) activateTab(tab.dataset.tab);
    });
    dom.tabBar.addEventListener("keydown", onTabKeydown);
    dom.feedbackShortcut.addEventListener("click", openFeedbackFromShortcut);

    dom.briefDateForm.addEventListener("submit", onBriefDateSubmit);
    dom.briefDateInput.addEventListener("input", () => clearError(dom.briefDateError));
    dom.briefTodayBtn.addEventListener("click", onTodayBrief);

    dom.workForm.addEventListener("submit", onWorkSubmit);
    dom.workTitle.addEventListener("input", () => clearError(dom.workError));
    dom.workDetail.addEventListener("input", () => clearError(dom.workError));
    dom.workStatus.addEventListener("change", () => clearError(dom.workError));
    dom.workList.addEventListener("click", (event) => {
      const button = event.target.closest('button[data-action="resolve"]');
      if (button) onResolveClick(button);
    });

    dom.feedbackForm.addEventListener("submit", onFeedbackSubmit);
    dom.feedbackInput.addEventListener("input", () => clearError(dom.feedbackError));
    dom.preferenceList.addEventListener("click", (event) => {
      const button = event.target.closest('button[data-action="preference"]');
      if (button) onPreferenceClick(button);
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !dom.loginScreen.hidden && !dom.loginCancel.hidden) {
        cancelLogin();
      }
    });
  }

  let announcedDate = "";
  async function refreshBrief() {
    if (!authorized || !appState || document.hidden || !dom.loginScreen.hidden) return;
    try {
      const fresh = normalizeBrief(await apiRequest(API.brief));
      if (!appState || !authorized) return;
      appState.brief = fresh;
      if (!archivedBrief) renderBrief();
      const hour = (new Date().getUTCHours() + 8) % 24;
      if (hour >= appState.briefHour && announcedDate !== fresh.date) {
        announcedDate = fresh.date;
        showToast("每日简报已更新 · 风险 " + fresh["风险"].length + " · 待决策 " + fresh["待决策"].length, "info");
      }
    } catch (error) {
      // Foreground requests show connection errors. Retry on the next tick.
    }
  }

  function init() {
    bindEvents();
    loadState({ initial: true });
    window.setInterval(refreshBrief, 60000);
    document.addEventListener("visibilitychange", refreshBrief);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
