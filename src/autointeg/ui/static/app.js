/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright (c) 2026 Zhangfan */
/* autointeg local configuration workspace: hierarchy-driven module port editor (offline). */
(function () {
  "use strict";

  const TOKEN = (document.querySelector('meta[name="autointeg-token"]') || {}).content || "";
  const CONN_PAGE_SIZE = 100;
  const MODULE_PAGE_SIZE = 100;
  const VALIDATE_DELAY = 450;

  function $(id) { return document.getElementById(id); }

  function h(tag, attrs, ...children) {
    const e = document.createElement(tag);
    if (attrs) {
      for (const k of Object.keys(attrs)) {
        const v = attrs[k];
        if (v === null || v === undefined || v === false) continue;
        if (k === "text") e.textContent = String(v);
        else if (k === "class") e.className = String(v);
        else if (k === "value") e.value = String(v);
        else if (k === "checked" || k === "disabled" || k === "selected" || k === "open") e[k] = !!v;
        else if (k === "dataset") Object.assign(e.dataset, v);
        else if (k === "listeners") {
          for (const ev of Object.keys(v)) e.addEventListener(ev, v[ev]);
        } else e.setAttribute(k, String(v));
      }
    }
    addChildren(e, children);
    return e;
  }

  function addChildren(e, children) {
    for (const c of children) {
      if (c === null || c === undefined || c === false) continue;
      if (Array.isArray(c)) addChildren(e, c);
      else if (c instanceof Node) e.appendChild(c);
      else e.appendChild(document.createTextNode(String(c)));
    }
  }

  function clear(e) { while (e && e.firstChild) e.removeChild(e.firstChild); }

  function autoGrowTextarea(el) {
    if (!el || el.tagName !== "TEXTAREA") return;
    const min = 28;
    el.style.height = "auto";
    el.style.height = Math.min(Math.max(el.scrollHeight, min), 132) + "px";
  }

  const VIEW_META = {
    module: { title: "模块工作台", sub: "" },
    connections: { title: "连接总表", sub: "cfg 中全部连接语句；可在表格中手写目标 LHS 与表达式 RHS，停止输入后自动做结构校验" },
    project: { title: "项目与检查", sub: "项目与产物状态、自动结构校验诊断、顶层端口、显式线网与 naming 生成设置" },
    compare: { title: "连接比较", sub: "比较两个工程目录展开后的连接关系（端点驱动表达式与 inout 并接组）" },
  };

  const REPORT_DEFAULT = { state: "missing", label: "未生成报告", report_exists: false, report_path: "", reason: "" };

  const state = {
    project: null,
    hierarchy: null,
    nodeByPath: new Map(),
    selectedNodePath: "",
    collapsedPaths: new Set(),
    hierQuery: "",
    draft: null,
    savedDraft: null,
    validation: null,
    diagnostics: [],
    rowMeta: {},
    sourceLoads: {},
    targetDiags: new Map(),
    endpoints: [],
    endpointByRef: new Map(),
    endpointsDirty: false,
    dirty: false,
    changes: { rows: new Set(), naming: false, count: 0 },
    revision: 0,
    validateSeq: 0,
    validateTimer: null,
    validating: false,
    validationError: null,
    lastValidatedRaw: null,
    saving: false,
    building: false,
    flowPending: false,
    currentView: "module",
    historyIndex: 0,
    historyMax: 0,
    connQuery: "",
    connPage: 0,
    connTableDirty: true,
    moduleQuery: "",
    moduleDir: "all",
    modulePage: 0,
    activeTarget: null,
    signalQuery: "",
    signalResults: [],
    signalActive: -1,
    selectedOutputRef: null,
    relationOpen: false,
    moduleNode: null,
    moduleLayout: null,
    moduleEntries: [],
    previewDigest: null,
    previewRevision: null,
    diffTab: "text",
    draftDiff: null,
    draftDiffLoading: false,
    draftDiffError: null,
    draftDiffSeq: 0,
    draftDiffQuery: "",
    draftDiffKind: "all",
    draftDiffPage: 0,
    compareResult: null,
    compareLoading: false,
    compareError: null,
    compareSeq: 0,
    compareQuery: "",
    compareKind: "all",
    compareTop: "all",
    comparePage: 0,
    compareInputs: null,
    reportStatus: Object.assign({}, REPORT_DEFAULT),
    diskChanged: false,
    bannerSource: "",
    moduleSearchIndex: null,
    availableModules: null,
    addInstAutoName: "",
    addInstPathAuto: "",
    nodeModuleCfg: "",
    availableModules: null,
    addInstFileAuto: "",
    addInstModuleAuto: "",
    toastTimer: null,
    idCounter: 0,
    connById: new Map(),
    topPortById: new Map(),
    wireById: new Map(),
    rowEls: { connections: new Map(), top_ports: new Map(), wires: new Map() },
  };

  let moduleSearchResults = [];
  let moduleSearchActive = -1;

  function nextId(prefix) {
    state.idCounter += 1;
    return prefix + Date.now().toString(36) + "_" + state.idCounter.toString(36);
  }

  function fmtWidth(e) {
    if (!e) return "—";
    if (e.msb === e.width - 1 && e.lsb === 0) return String(e.width);
    return e.width + " [" + e.msb + ":" + e.lsb + "]";
  }

  function tokensOf(text) {
    return String(text || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  }

  function matchesAll(hay, tokens) {
    for (const t of tokens) if (hay.indexOf(t) < 0) return false;
    return true;
  }

  function epSearchText(e) {
    return (e.ref + " " + e.port + " " + e.direction + " " + e.width + " " + (e.module || "") + " " + (e.group || "") + " " + (e.path || "")).toLowerCase();
  }

  function directionText(direction) {
    const d = direction || "";
    const cls = { input: "dir-input", output: "dir-output", inout: "dir-inout", wire: "dir-wire" }[d] || "dir-wire";
    return h("span", { class: "dir-text " + cls, text: d || "-" });
  }

  function directionLegend() {
    return h("span", { class: "dir-legend", "aria-label": "方向图例" },
      h("span", { class: "lg" }, h("span", { class: "dir-text dir-input", text: "input" }), " 输入"),
      h("span", { class: "lg" }, h("span", { class: "dir-text dir-output", text: "output" }), " 输出"),
      h("span", { class: "lg" }, h("span", { class: "dir-text dir-inout", text: "inout" }), " 双向")
    );
  }

  /* ---------------- API / toast / banner / dialogs ---------------- */

  async function api(path, body) {
    const opts = { method: body === undefined ? "GET" : "POST", headers: { "x-autointeg-token": TOKEN } };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    let res;
    try { res = await fetch(path, opts); }
    catch (err) { throw new Error("无法连接本地工作台服务：" + err.message); }
    const text = await res.text();
    let data = null;
    if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
    if (!res.ok) {
      const err = new Error((data && data.error) || ("请求失败 HTTP " + res.status));
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function showToast(msg, cls, ms) {
    const t = $("toast");
    t.textContent = msg;
    t.className = "toast show" + (cls ? " " + cls : "");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { t.className = "toast"; state.toastTimer = null; }, ms || 3600);
  }

  function hasTextSelection() {
    const sel = window.getSelection && window.getSelection();
    return !!(sel && !sel.isCollapsed && String(sel).trim());
  }

  function showBanner(msg, cls, source) {
    const b = $("banner");
    state.bannerSource = msg ? (source || "") : "";
    if (!msg) { b.textContent = ""; b.className = "banner hidden"; return; }
    b.textContent = msg;
    b.className = "banner " + (cls || "err");
  }

  function syncDiskBanner(v) {
    if (v && v.disk_changed) {
      showBanner("配置文件已在磁盘上被外部修改；保存与生成 RTL 与报告将被拒绝。请刷新页面重新加载工作台。", "err", "disk");
    } else if (state.bannerSource === "disk" || state.bannerSource === "net") {
      showBanner("", "", "");
    }
  }

  function openDialog(dlg) {
    if (!dlg || dlg.open) return;
    if (typeof dlg.showModal === "function") { try { dlg.showModal(); return; } catch (e) { /* fallthrough */ } }
    dlg.setAttribute("open", "");
  }

  function closeDialog(dlg) {
    if (!dlg) return;
    if (typeof dlg.close === "function") { try { dlg.close(); return; } catch (e) { /* fallthrough */ } }
    dlg.removeAttribute("open");
  }

  function anyDialogOpen() {
    return !!document.querySelector("dialog[open]");
  }

  /* ---------------- draft helpers ---------------- */

  function normalizeDraft(raw) {
    const d = raw && typeof raw === "object" ? raw : {};
    return {
      naming: typeof d.naming === "string" && d.naming ? d.naming : "full",
      top_ports: Array.isArray(d.top_ports) ? d.top_ports.map(function (p, i) {
        return {
          id: String(p.id || ("t" + i)), name: String(p.name || ""),
          direction: String(p.direction || "input"), range: String(p.range || ""),
          net_type: String(p.net_type || "wire"),
        };
      }) : [],
      wires: Array.isArray(d.wires) ? d.wires.map(function (w, i) {
        return { id: String(w.id || ("w" + i)), name: String(w.name || ""), range: String(w.range || "") };
      }) : [],
      connections: Array.isArray(d.connections) ? d.connections.map(function (c, i) {
        return { id: String(c.id || ("c" + i)), lhs: String(c.lhs || ""), rhs: String(c.rhs || "") };
      }) : [],
    };
  }

  function snapshotDraft() {
    return {
      naming: state.draft.naming,
      top_ports: state.draft.top_ports.map(function (p) {
        return { id: p.id, name: p.name, direction: p.direction, range: p.range, net_type: p.net_type };
      }),
      wires: state.draft.wires.map(function (w) { return { id: w.id, name: w.name, range: w.range }; }),
      connections: state.draft.connections.map(function (c) { return { id: c.id, lhs: c.lhs, rhs: c.rhs }; }),
    };
  }

  function valuesDiffer(a, b, fields) {
    for (const f of fields) {
      const av = (a[f] === undefined || a[f] === null) ? "" : String(a[f]);
      const bv = (b[f] === undefined || b[f] === null) ? "" : String(b[f]);
      if (av !== bv) return true;
    }
    return false;
  }

  function computeDraftChanges() {
    const changes = { rows: new Set(), naming: false, count: 0 };
    const saved = state.savedDraft;
    if (!saved || !state.draft) return changes;
    if (String(state.draft.naming || "full") !== String(saved.naming || "full")) {
      changes.naming = true;
      changes.count += 1;
    }
    function markCollection(savedRows, curRows, fields) {
      const savedMap = new Map((savedRows || []).map(function (r) { return [r.id, r]; }));
      const curIds = new Set();
      for (const r of (curRows || [])) {
        curIds.add(r.id);
        const s = savedMap.get(r.id);
        if (!s || valuesDiffer(s, r, fields)) {
          changes.rows.add(r.id);
          changes.count += 1;
        }
      }
      for (const id of savedMap.keys()) {
        if (!curIds.has(id)) changes.count += 1;
      }
    }
    markCollection(saved.connections, state.draft.connections, ["lhs", "rhs"]);
    markCollection(saved.top_ports, state.draft.top_ports, ["name", "direction", "range", "net_type"]);
    markCollection(saved.wires, state.draft.wires, ["name", "range"]);
    return changes;
  }

  function updateChanges() {
    state.changes = computeDraftChanges();
    return state.changes;
  }

  function setChangesFromServer(changes) {
    if (!changes || typeof changes !== "object") { updateChanges(); return; }
    state.changes = {
      rows: new Set(Array.isArray(changes.rows) ? changes.rows : []),
      naming: !!changes.naming,
      count: Number(changes.count) || 0,
    };
  }

  function applyChangeHighlights() {
    const ch = state.changes || { rows: new Set(), naming: false, count: 0 };
    const mark = function (tr, id) {
      if (!tr) return;
      tr.classList.toggle("row-changed", !!(id && ch.rows.has(id)));
    };
    for (const entry of state.moduleEntries) mark(entry.tr, entry.rowId);
    for (const entry of state.rowEls.connections.values()) mark(entry.tr, entry.tr.dataset.id);
    for (const entry of state.rowEls.top_ports.values()) mark(entry.tr, entry.tr.dataset.id);
    for (const entry of state.rowEls.wires.values()) mark(entry.tr, entry.tr.dataset.id);
    const settingRow = document.querySelector("#view-project .setting-row");
    if (settingRow) settingRow.classList.toggle("row-changed", !!ch.naming);
  }

  function rebuildMaps() {
    state.connById = new Map(state.draft.connections.map(function (c) { return [c.id, c]; }));
    state.topPortById = new Map(state.draft.top_ports.map(function (p) { return [p.id, p]; }));
    state.wireById = new Map(state.draft.wires.map(function (w) { return [w.id, w]; }));
  }

  function collectNodes(node) {
    if (!node) return;
    state.nodeByPath.set(node.path, node);
    for (const c of (node.children || [])) collectNodes(c);
  }

  function rebuildEndpointIndex() {
    state.endpointByRef = new Map(state.endpoints.map(function (e) { return [e.ref, e]; }));
    state.moduleSearchIndex = null;
  }

  function decodeEndpoints(data) {
    if (!data) return [];
    if (Array.isArray(data)) return data;
    const rows = Array.isArray(data.rows) ? data.rows : [];
    return rows.map(function (r) {
      const e = {
        kind: r[0], ref: r[1], module: r[2] || "", direction: r[3], width: r[4],
        msb: r[5], lsb: r[6], source_ok: !!r[7], sink_ok: !!r[8], group: r[9] || "",
      };
      if (e.kind === "top") {
        e.port = e.ref.replace(/^top\./, ""); e.path = ""; e.name = e.port;
      } else if (e.kind === "leaf") {
        const dot = e.ref.lastIndexOf(".");
        e.path = dot >= 0 ? e.ref.slice(0, dot) : "";
        e.port = dot >= 0 ? e.ref.slice(dot + 1) : e.ref;
        e.name = e.port;
      } else {
        e.port = e.ref; e.path = ""; e.name = e.ref;
      }
      return e;
    });
  }

  /* ---------------- automatic validation state machine ---------------- */

  function setBusyInert(on) {
    const content = $("content");
    const sidebar = document.querySelector(".sidebar");
    if (content) content.inert = !!on;
    if (sidebar) sidebar.inert = !!on;
  }

  function applyValidation(v) {
    state.validation = v;
    state.diagnostics = Array.isArray(v.diagnostics) ? v.diagnostics : [];
    if (v.ok) {
      state.rowMeta = (v.row_meta && typeof v.row_meta === "object") ? v.row_meta : {};
      state.sourceLoads = (v.source_loads && typeof v.source_loads === "object") ? v.source_loads : {};
    }
    if (v.endpoints !== undefined && v.endpoints !== null) {
      state.endpoints = decodeEndpoints(v.endpoints);
      rebuildEndpointIndex();
    }
    if (v.changes && typeof v.changes === "object") setChangesFromServer(v.changes);
    else updateChanges();
    state.dirty = !!v.changed;
    state.diskChanged = !!v.disk_changed;
    const buckets = new Map();
    for (const d of state.diagnostics) {
      if (!d.target || !d.target.id) continue;
      const b = buckets.get(d.target.id) || { errors: [], warnings: [] };
      if (d.severity === "error") b.errors.push(d);
      else if (d.severity === "warning") b.warnings.push(d);
      buckets.set(d.target.id, b);
    }
    state.targetDiags = buckets;
  }

  function scheduleValidation(delay) {
    if (state.saving || state.building) return;
    state.validating = true;
    state.validationError = null;
    if (state.validateTimer) clearTimeout(state.validateTimer);
    state.validateTimer = setTimeout(function () {
      state.validateTimer = null;
      runValidation();
    }, delay === undefined ? VALIDATE_DELAY : delay);
    renderHeader();
    renderNav();
    refreshStatusCells();
  }

  function markChanged() {
    if (state.saving || state.building) return;
    state.revision += 1;
    state.dirty = true;
    updateChanges();
    scheduleValidation(VALIDATE_DELAY);
    refreshStatusCells();
    renderHeader();
    renderNav();
  }

  async function runValidation(extra) {
    if (state.validateTimer) { clearTimeout(state.validateTimer); state.validateTimer = null; }
    if (state.saving || state.building) return null;
    const opts = extra || {};
    const rev = state.revision;
    const draft = snapshotDraft();
    const rawKey = JSON.stringify(draft);
    const wantEndpoints = !!state.endpointsDirty;
    const includeDiff = !!opts.includeDiff;

    // Content unchanged since the last successful validation: reuse it (no extra request).
    if (!includeDiff && !wantEndpoints && !opts.force && state.validation && state.lastValidatedRaw === rawKey) {
      state.validating = false;
      state.validationError = null;
      applyValidation(state.validation);
      syncDiskBanner(state.validation);
      renderAfterValidation();
      return state.validation;
    }

    const seq = ++state.validateSeq;
    const body = { draft: draft, include_endpoints: wantEndpoints };
    if (includeDiff) body.include_diff = true;
    state.validating = true;
    state.validationError = null;
    renderHeader();
    renderNav();
    refreshStatusCells();
    try {
      const v = await api("/api/validate", body);
      if (rev !== state.revision || seq !== state.validateSeq) return null;
      state.validating = false;
      if (wantEndpoints && v.ok) state.endpointsDirty = false;
      state.lastValidatedRaw = v.ok ? rawKey : null;
      applyValidation(v);
      syncDiskBanner(v);
      renderAfterValidation();
      return v;
    } catch (err) {
      if (rev !== state.revision || seq !== state.validateSeq) return null;
      state.validating = false;
      state.validationError = err.message;
      state.validation = null;
      state.lastValidatedRaw = null;
      state.diagnostics = [];
      state.targetDiags = new Map();
      renderHeader();
      renderNav();
      renderProjectStatus();
      renderDiagnostics();
      refreshStatusCells();
      showBanner("结构校验请求失败：" + err.message, "err", "net");
      showToast("结构校验请求失败：" + err.message, "err");
      return null;
    }
  }

  async function validateNow(extra) {
    if (state.validateTimer) { clearTimeout(state.validateTimer); state.validateTimer = null; }
    return await runValidation(extra || {});
  }

  function renderAfterValidation() {
    renderHeader();
    renderNav();
    renderProjectStatus();
    renderDiagnostics();
    if (state.currentView === "module" && state.moduleDir === "errors" && !state.activeTarget) {
      renderModuleWorkspace();
    } else {
      refreshModuleRelations();
      refreshStatusCells();
    }
  }

  /* ---------------- shell / nav / header ---------------- */

  const SIDEBAR_DEFAULT = 252;
  const SIDEBAR_MIN = 200;
  const SIDEBAR_MAX = 520;
  const SIDEBAR_STORAGE_KEY = "autointeg.sidebarWidth";

  function sidebarMaxWidth() {
    return Math.max(SIDEBAR_MIN, Math.min(SIDEBAR_MAX, window.innerWidth - 420));
  }

  function initSidebarResize() {
    const handle = $("sideResizer");
    if (!handle) return;
    const clampWidth = function (px) {
      return Math.round(Math.max(SIDEBAR_MIN, Math.min(sidebarMaxWidth(), px)));
    };
    let preferred = SIDEBAR_DEFAULT;
    try {
      const saved = Number(window.localStorage.getItem(SIDEBAR_STORAGE_KEY));
      if (saved && isFinite(saved)) preferred = clampWidth(saved);
    } catch (e) { /* ignore unavailable storage */ }
    const apply = function (px, persist) {
      const w = clampWidth(px);
      document.documentElement.style.setProperty("--sidebar-width", w + "px");
      handle.setAttribute("aria-valuenow", String(w));
      if (persist) {
        preferred = w;
        try { window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(w)); } catch (e) { /* ignore */ }
      }
      return w;
    };
    apply(preferred, false);
    let dragging = false;
    let dragWidth = preferred;
    handle.addEventListener("pointerdown", function (ev) {
      if (ev.button !== undefined && ev.button !== 0) return;
      dragging = true;
      dragWidth = preferred;
      document.body.classList.add("resizing-side");
      try { handle.setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
      ev.preventDefault();
    });
    handle.addEventListener("pointermove", function (ev) {
      if (!dragging) return;
      dragWidth = apply(ev.clientX, false);
      ev.preventDefault();
    });
    const endDrag = function () {
      if (!dragging) return;
      dragging = false;
      document.body.classList.remove("resizing-side");
      apply(dragWidth, true);
    };
    handle.addEventListener("pointerup", endDrag);
    handle.addEventListener("pointercancel", endDrag);
    handle.addEventListener("dblclick", function () { apply(SIDEBAR_DEFAULT, true); });
    handle.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowLeft") apply(preferred - 16, true);
      else if (ev.key === "ArrowRight") apply(preferred + 16, true);
      else if (ev.key === "Home") apply(SIDEBAR_DEFAULT, true);
      else return;
      ev.preventDefault();
    });
    window.addEventListener("resize", function () { apply(preferred, false); });
  }

  function updateTopbarHeight() {
    const tb = $("topbar");
    if (!tb) return;
    document.documentElement.style.setProperty("--topbar-h", tb.offsetHeight + "px");
  }

  function renderProjectMeta() {
    const p = state.project;
    if (!p) return;
    $("sideProject").textContent = p.name;
    $("sideProjectDir").textContent = p.name;
    $("sideTopModule").textContent = p.active_top || p.top_module;
    $("sideTopInstance").textContent = p.active_top || p.top_instance;
    $("sideCfgFile").textContent = p.cfg_file;
    const topSel = $("topSelect");
    const tops = p.tops || [];
    clear(topSel);
    tops.forEach(function (tp) {
      topSel.appendChild(h("option", { value: tp, text: "顶层：" + tp }));
    });
    if (tops.length > 1) {
      topSel.value = p.active_top || tops[0];
      topSel.classList.remove("hidden");
    } else {
      topSel.classList.add("hidden");
    }
    $("btnOpenTopModule").classList.add("hidden");
    $("btnOpenNodeModule").classList.add("hidden");
    $("btnAddInstance").title = "在选中父层级下添加 IP 模块实例";
    $("btnAddLayer").title = "封装选中的子节点为新的 Hierarchy 层级";
    document.title = "AutoInteg 配置工作台 · " + p.name;
  }

  function updateViewHeader() {
    if (state.currentView === "module") {
      const node = state.nodeByPath.get(state.selectedNodePath) || state.hierarchy;
      if (node) {
        const isRoot = node.path === "";
        $("pageTitle").textContent = isRoot ? ("模块工作台 · " + node.module) : (node.name + " · " + node.module);
        const kind = isRoot ? "顶层模块" : (node.is_leaf ? "底层 RTL 实例" : "封装模块");
        $("pageSubtitle").textContent = kind;
      }
      return;
    }
    const meta = VIEW_META[state.currentView];
    if (meta) {
      $("pageTitle").textContent = meta.title;
      $("pageSubtitle").textContent = meta.sub;
    }
  }

  function viewFromHash() {
    const rawHash = String(window.location.hash || "");
    if (rawHash.indexOf("#v=") === 0) {
      const view = rawHash.slice(3);
      if (view === "connections" || view === "project") return { view: view, path: null };
    }
    if (rawHash.indexOf("#m=") === 0) {
      let path = "";
      try { path = decodeURIComponent(rawHash.slice(3)); } catch (e) { path = ""; }
      if (!state.nodeByPath.has(path)) path = "";
      return { view: "module", path: path };
    }
    return { view: "module", path: null };
  }

  function renderModuleHistoryButtons() {
    const back = $("btnModuleBack");
    const fwd = $("btnModuleForward");
    if (!back || !fwd) return;
    const busy = state.saving || state.building;
    back.disabled = busy || state.historyIndex <= 0;
    fwd.disabled = busy || state.historyIndex >= state.historyMax;
  }

  function renderReportAccess() {
    const rs = state.reportStatus || REPORT_DEFAULT;
    const sideLabel = $("sideReportState");
    if (sideLabel) {
      sideLabel.textContent = rs.label || "未生成报告";
      sideLabel.className = "side-report-state" + (rs.state === "current" ? " ok" : (rs.state === "stale" ? " warn" : ""));
      sideLabel.title = (rs.reason || "") + (rs.report_path ? "：" + rs.report_path : "");
    }
    const sideBtn = $("btnSideOpenReport");
    if (sideBtn) {
      sideBtn.disabled = !rs.report_exists || state.saving || state.building;
      sideBtn.title = rs.report_exists ? ("用系统默认浏览器打开：" + rs.report_path) : "尚未生成 out/report.html";
    }
    const rp = $("reportState");
    if (rp) {
      rp.title = (rs.reason || "") + (rs.report_path ? "：" + rs.report_path : "") +
        (rs.report_exists ? "；点击打开报告" : "；点击查看项目与产物状态");
    }
  }

  function writeHashForState(method) {
    const m = method || "push";
    let hash;
    if (state.currentView === "module") hash = "#m=" + encodeURIComponent(state.selectedNodePath || "");
    else hash = "#v=" + state.currentView;
    if (m === "none") { renderModuleHistoryButtons(); return; }
    if (m === "replace") {
      try { window.history.replaceState({ aiIndex: state.historyIndex }, "", hash); }
      catch (e) { try { window.location.hash = hash; } catch (e2) { /* ignore */ } }
      renderModuleHistoryButtons();
      return;
    }
    if (window.location.hash === hash) { renderModuleHistoryButtons(); return; }
    state.historyIndex += 1;
    state.historyMax = state.historyIndex;
    try { window.history.pushState({ aiIndex: state.historyIndex }, "", hash); }
    catch (e) { window.location.hash = hash; }
    renderModuleHistoryButtons();
  }

  function switchView(view, opts) {
    if (!VIEW_META[view]) return;
    const options = opts || {};
    if (view !== "module" && state.relationOpen) closeRelationPreview();
    state.currentView = view;
    const links = document.querySelectorAll(".nav-link");
    for (const l of links) l.classList.toggle("active", l.getAttribute("data-view") === view);
    const views = document.querySelectorAll(".view");
    for (const v of views) v.classList.toggle("hidden", v.id !== ("view-" + view));
    updateViewHeader();
    writeHashForState(options.hashMethod || "push");
    if (view === "module") {
      renderModuleWorkspace();
    } else if (view === "connections") {
      if (state.connTableDirty) { state.connTableDirty = false; renderConnTable(); }
      else refreshStatusCells();
    } else if (view === "project") {
      renderProjectStatus();
      renderDiagnostics();
      renderTopPorts();
      renderWires();
      renderNaming();
      refreshStatusCells();
    } else if (view === "compare") {
      renderDirCompare();
    }
  }

  function renderNav() {
    if (!state.draft) return;
    $("navConnCount").textContent = String(state.draft.connections.length);
    const el = $("navDiagCount");
    const v = state.validation;
    if (state.validating) { el.textContent = "..."; el.className = "n"; }
    else if (state.validationError) { el.textContent = "!"; el.className = "n err"; }
    else if (v && v.errors > 0) { el.textContent = String(v.errors); el.className = "n err"; }
    else if (v && v.warnings > 0) { el.textContent = String(v.warnings); el.className = "n warn"; }
    else if (v) { el.textContent = "0"; el.className = "n"; }
    else { el.textContent = "-"; el.className = "n"; }
  }

  function renderHeader() {
    const v = state.validation;
    const vp = $("validationPill");
    if (state.validating) { vp.textContent = "结构校验中..."; vp.className = "pill warn clickable"; vp.title = "正在做结构 / 语法 / 位宽 / 连接检查"; }
    else if (state.validationError) { vp.textContent = "结构校验失败"; vp.className = "pill err clickable"; vp.title = state.validationError; }
    else if (!v) { vp.textContent = "尚未校验"; vp.className = "pill warn clickable"; vp.title = "仅结构 / 语法 / 位宽 / 连接检查，不含功能仿真"; }
    else if (!v.ok) { vp.textContent = v.errors + " 个错误"; vp.className = "pill err clickable"; vp.title = (v.warnings ? v.warnings + " 个警告；" : "") + "点击查看诊断"; }
    else { vp.textContent = "结构校验通过"; vp.className = "pill ok clickable"; vp.title = "仅语法 / 结构 / 位宽 / 连接检查通过，不含功能仿真" + (v.warnings ? "（" + v.warnings + " 个警告）" : ""); }

    const sp = $("saveState");
    const changeCount = state.changes ? state.changes.count : 0;
    if (state.building) { sp.textContent = "生成 RTL 与报告中..."; sp.className = "pill warn"; }
    else if (state.saving) { sp.textContent = "保存中..."; sp.className = "pill warn"; }
    else if (state.diskChanged) { sp.textContent = "磁盘配置已变更"; sp.className = "pill err"; sp.title = "配置文件在磁盘上被外部修改；请刷新页面重新加载"; }
    else if (changeCount > 0) { sp.textContent = "未保存（" + changeCount + " 处改动）"; sp.className = "pill warn"; sp.title = "草稿与已保存配置存在未保存改动"; }
    else if (state.validating || !v) { sp.textContent = "已保存"; sp.className = "pill ok"; sp.title = "当前草稿与磁盘配置一致"; }
    else { sp.textContent = "已保存"; sp.className = "pill ok"; sp.title = "当前草稿与磁盘配置一致"; }

    const rp = $("reportState");
    const rs = state.reportStatus || REPORT_DEFAULT;
    rp.textContent = rs.label || "未生成报告";
    rp.className = "pill clickable" + (rs.state === "current" ? " ok" : (rs.state === "stale" ? " warn" : ""));
    renderReportAccess();

    const busy = state.saving || state.building || state.flowPending;
    renderModuleHistoryButtons();
    $("btnDiff").disabled = busy || changeCount === 0;
    $("btnDiscard").disabled = busy || changeCount === 0;
    const primary = $("btnPrimary");
    primary.disabled = state.saving || state.building || state.flowPending;
    if (state.saving) primary.textContent = "保存中...";
    else if (state.building) primary.textContent = "生成中...";
    else if (changeCount > 0) primary.textContent = "保存并生成 RTL 与报告";
    else if (rs.state === "current") primary.textContent = "重新生成 RTL 与报告";
    else primary.textContent = "生成 RTL 与报告";
    primary.title = changeCount > 0 ? "保存配置并同时生成 RTL 与离线 HTML 报告（Ctrl+S 查看改动）" : "按当前已保存配置同时生成 RTL 与离线 HTML 报告";
    requestAnimationFrame(updateTopbarHeight);
  }

  /* ---------------- hierarchy tree ---------------- */

  function ensureTreeActiveVisible() {
    const host = $("hierTree");
    if (!host) return;
    const act = host.querySelector(".tree-item.active");
    if (!act) return;
    const hr = host.getBoundingClientRect();
    const ar = act.getBoundingClientRect();
    if (ar.top < hr.top + 4) host.scrollTop -= (hr.top + 4 - ar.top);
    else if (ar.bottom > hr.bottom - 4) host.scrollTop += (ar.bottom - hr.bottom + 4);
  }

  function renderHierarchyTree(opts) {
    const options = opts || {};
    const host = $("hierTree");
    if (!host) return;
    const prevScroll = host.scrollTop;
    clear(host);
    const root = state.hierarchy;
    if (!root) { host.appendChild(h("div", { class: "side-empty", text: "没有层级信息" })); return; }
    const tokens = tokensOf(state.hierQuery);

    function nodeMatches(node) {
      if (!tokens.length) return true;
      const hay = (node.path + " " + node.name + " " + node.module).toLowerCase();
      return matchesAll(hay, tokens);
    }

    function makeNodeLi(node, hasChildren, expanded, childUl) {
      let toggle;
      if (hasChildren) {
        toggle = h("button", {
          type: "button", class: "tree-toggle",
          "aria-expanded": expanded ? "true" : "false",
          "aria-label": expanded ? "折叠分支" : "展开分支",
          title: expanded ? "折叠分支" : "展开分支",
        }, h("span", { class: "caret" }));
        toggle.addEventListener("click", function (ev) {
          ev.stopPropagation();
          if (tokens.length) return;
          if (state.collapsedPaths.has(node.path)) state.collapsedPaths.delete(node.path);
          else state.collapsedPaths.add(node.path);
          renderHierarchyTree();
        });
      } else {
        toggle = h("span", { class: "tree-toggle leaf", "aria-hidden": "true" });
      }
      const btn = h("button", {
        type: "button",
        class: "tree-item" + (state.selectedNodePath === node.path ? " active" : ""),
        title: (node.path || node.name) + " : " + node.module,
      }, h("span", { class: "tname", text: node.name }));
      btn.addEventListener("click", function () { selectModule(node.path); });
      const li = h("li", { class: "tree-node" }, h("div", { class: "tree-row" }, toggle, btn));
      if (childUl) li.appendChild(childUl);
      return li;
    }

    function build(node) {
      const children = node.children || [];
      if (tokens.length) {
        const selfMatch = nodeMatches(node);
        const childLis = [];
        for (const c of children) {
          const li = build(c);
          if (li) childLis.push(li);
        }
        if (!selfMatch && !childLis.length) return null;
        const childUl = childLis.length ? h("ul", { class: "tree-children" }, childLis) : null;
        return makeNodeLi(node, childLis.length > 0, true, childUl);
      }
      const hasChildren = children.length > 0;
      const expanded = !state.collapsedPaths.has(node.path);
      let childUl = null;
      if (hasChildren && expanded) {
        const childLis = [];
        for (const c of children) {
          const li = build(c);
          if (li) childLis.push(li);
        }
        if (childLis.length) childUl = h("ul", { class: "tree-children" }, childLis);
      }
      return makeNodeLi(node, hasChildren, expanded, childUl);
    }

    const rootLi = build(root);
    if (!rootLi) {
      host.appendChild(h("div", { class: "side-empty", text: "没有匹配的层级节点" }));
      return;
    }
    host.appendChild(h("ul", { class: "tree-root" }, [rootLi]));
    host.scrollTop = options.resetScroll ? 0 : prevScroll;
    if (options.revealActive) ensureTreeActiveVisible();
  }

  function selectModule(path, opts) {
    if (!state.nodeByPath.has(path)) return;
    const options = opts || {};
    if (state.relationOpen) closeRelationPreview();
    if (path !== state.selectedNodePath) {
      state.moduleQuery = "";
      state.moduleDir = "all";
      state.modulePage = 0;
      if (state.activeTarget && state.activeTarget.modulePath !== path) clearActiveTarget();
    }
    // selecting a node always reveals its ancestor chain in the tree
    state.collapsedPaths.delete("");
    if (path) {
      const parts = path.split(".");
      let prefix = "";
      for (let i = 0; i < parts.length - 1; i++) {
        prefix = prefix ? prefix + "." + parts[i] : parts[i];
        state.collapsedPaths.delete(prefix);
      }
    }
    state.selectedNodePath = path;
    state.selectedOutputRef = null;
    renderHierarchyTree({ revealActive: true });
    switchView("module", { hashMethod: options.hashMethod || "push" });
  }

  function applyLocationFromHash() {
    const target = viewFromHash();
    if (target.view === "module") {
      const path = target.path === null ? "" : target.path;
      if (path !== state.selectedNodePath && state.nodeByPath.has(path)) {
        selectModule(path, { hashMethod: "none" });
      } else if (state.currentView !== "module") {
        switchView("module", { hashMethod: "none" });
      }
    } else if (state.currentView !== target.view) {
      switchView(target.view, { hashMethod: "none" });
    }
    renderModuleHistoryButtons();
  }

  function goHistory(delta) {
    if (state.saving || state.building) return;
    const target = state.historyIndex + delta;
    if (target < 0 || target > state.historyMax) return;
    try {
      if (delta < 0) window.history.back();
      else window.history.forward();
    } catch (e) { /* ignore */ }
  }

  /* ---------------- module quick search ---------------- */

  function buildModuleSearchIndex() {
    if (state.moduleSearchIndex) return state.moduleSearchIndex;
    const leafPorts = new Map();
    for (const e of (state.endpoints || [])) {
      if (e.kind !== "leaf") continue;
      if (!leafPorts.has(e.path)) leafPorts.set(e.path, []);
      leafPorts.get(e.path).push(e.port);
    }
    const topPorts = (state.endpoints || []).filter(function (e) { return e.kind === "top"; }).map(function (e) { return e.port; });
    const items = [];
    for (const node of state.nodeByPath.values()) {
      const isTop = node.path === "";
      items.push({
        path: node.path,
        display: isTop ? ("top (" + node.name + ")") : node.name,
        module: node.module,
        isTop: isTop,
        ports: isTop ? topPorts : (node.is_leaf ? (leafPorts.get(node.path) || []) : []),
      });
    }
    state.moduleSearchIndex = items;
    return items;
  }

  function hideModuleSearch() {
    const box = $("moduleSearchResults");
    if (box) box.classList.add("hidden");
    moduleSearchResults = [];
    moduleSearchActive = -1;
  }

  function chooseModuleSearch(idx) {
    const m = moduleSearchResults[idx];
    if (!m || !m.item) return;
    const path = m.item.path;
    $("moduleSearch").value = "";
    hideModuleSearch();
    $("moduleSearch").blur();
    selectModule(path);
  }

  function moveModuleSearch(delta) {
    if (!moduleSearchResults.length) return;
    moduleSearchActive = (moduleSearchActive + delta + moduleSearchResults.length) % moduleSearchResults.length;
    const box = $("moduleSearchResults");
    const btns = box.querySelectorAll(".module-search-result");
    for (let i = 0; i < btns.length; i++) btns[i].classList.toggle("active", i === moduleSearchActive);
    if (btns[moduleSearchActive]) btns[moduleSearchActive].scrollIntoView({ block: "nearest" });
  }

  function renderModuleSearch() {
    const input = $("moduleSearch");
    const box = $("moduleSearchResults");
    if (!input || !box) return;
    const q = input.value.trim();
    if (!q) { hideModuleSearch(); return; }
    const tokens = tokensOf(q);
    const all = buildModuleSearchIndex();
    const matches = [];
    for (const item of all) {
      const direct = (item.path + " " + item.display + " " + item.module + (item.isTop ? " top" : "")).toLowerCase();
      let portHit = "";
      let score = -1;
      if (matchesAll(direct, tokens)) {
        score = 0;
      } else {
        for (const p of item.ports) {
          const pl = p.toLowerCase();
          if (!matchesAll(direct + " " + pl, tokens)) continue;
          let s = 3;
          for (const t of tokens) {
            if (pl === t) { s = 1; break; }
            if (pl.startsWith(t)) s = Math.min(s, 2);
          }
          if (score < 0 || s < score) { score = s; portHit = p; }
          if (score === 1) break;
        }
      }
      if (score >= 0) matches.push({ item: item, score: score, portHit: portHit });
    }
    matches.sort(function (a, b) {
      if (a.score !== b.score) return a.score - b.score;
      const ap = a.item.path || "", bp = b.item.path || "";
      return ap < bp ? -1 : (ap > bp ? 1 : 0);
    });
    moduleSearchResults = matches.slice(0, 30);
    moduleSearchActive = moduleSearchResults.length ? 0 : -1;
    clear(box);
    box.classList.remove("hidden");
    if (!moduleSearchResults.length) {
      box.appendChild(h("div", { class: "module-search-empty", text: "没有匹配的模块、实例或端口" }));
      return;
    }
    moduleSearchResults.forEach(function (m, idx) {
      const item = m.item;
      const btn = h("button", {
        type: "button",
        class: "module-search-result" + (idx === moduleSearchActive ? " active" : ""),
        title: item.path || ("top (" + item.display + ")"),
      },
        h("span", { class: "ms-name", text: item.display }),
        h("span", { class: "ms-path", text: (item.path || "顶层") + " · " + item.module }),
        m.portHit ? h("span", { class: "ms-port", text: "端口 " + m.portHit }) : null
      );
      btn.addEventListener("click", function () { chooseModuleSearch(idx); });
      box.appendChild(btn);
    });
  }

  /* ---------------- insert signal reference (inline edit helper) ---------------- */

  function appendSignalText(cur, ref) {
    if (!cur) return ref;
    if (/[\s(\[{+\-*/%&|^~!?:,]$/.test(cur)) return cur + ref;
    return cur + " " + ref;
  }

  function resetSignalSearch() {
    state.signalQuery = "";
    state.signalResults = [];
    state.signalActive = -1;
    const inp = $("signalSearch");
    if (inp) inp.value = "";
    const box = $("signalResults");
    if (box) { box.classList.add("hidden"); clear(box); }
  }

  function renderSignalBar() {
    const bar = $("signalBar");
    const inp = $("signalSearch");
    const target = $("signalTargetLabel");
    if (!bar || !inp) return;
    if (!state.activeTarget) {
      resetSignalSearch();
      inp.disabled = true;
      inp.placeholder = "先双击表格中的表达式进入编辑，再搜索源信号插入";
      if (target) {
        target.textContent = "双击表达式后可用";
        target.className = "signal-bar-target";
        target.removeAttribute("title");
      }
      return;
    }
    inp.disabled = false;
    inp.placeholder = "搜索源信号（顶层 input / 底层 output / wire），点击或回车插入当前表达式";
    if (target) {
      const label = (state.activeTarget.portRef || "") + (state.activeTarget.suffix || "");
      target.textContent = label;
      target.title = label;
      target.className = "signal-bar-target editing";
    }
    if (state.signalQuery.trim()) renderSignalResults();
    else {
      const box = $("signalResults");
      if (box) { box.classList.add("hidden"); clear(box); }
    }
  }

  function renderSignalResults() {
    const box = $("signalResults");
    if (!box || !state.activeTarget) return;
    const q = state.signalQuery.trim();
    if (!q) { box.classList.add("hidden"); clear(box); state.signalResults = []; state.signalActive = -1; return; }
    const tokens = tokensOf(q);
    const targetRef = state.activeTarget.portRef;
    const all = (state.endpoints || []).filter(function (e) {
      return e.source_ok && e.direction !== "inout" && e.ref !== targetRef;
    });
    const matches = all.filter(function (e) { return matchesAll(epSearchText(e), tokens); }).slice(0, 40);
    state.signalResults = matches;
    if (state.signalActive >= matches.length) state.signalActive = matches.length ? matches.length - 1 : -1;
    if (state.signalActive < 0 && matches.length) state.signalActive = 0;
    clear(box);
    box.classList.remove("hidden");
    if (!matches.length) {
      box.appendChild(h("div", { class: "signal-empty", text: "没有匹配的源信号（顶层 input / 底层 output / wire）" }));
      return;
    }
    matches.forEach(function (e, idx) {
      const btn = h("button", {
        type: "button", class: "signal-result" + (idx === state.signalActive ? " active" : ""),
        title: "插入到当前表达式",
      },
        h("span", { class: "sref", text: e.ref }),
        h("span", { class: "smeta", text: e.direction + " · " + fmtWidth(e) + " bit" + (e.kind === "leaf" ? " · " + e.module : "") })
      );
      btn.addEventListener("click", function () { insertSignalRef(e.ref); });
      box.appendChild(btn);
    });
  }

  function moveSignalActive(delta) {
    const len = state.signalResults.length;
    if (!len) return;
    state.signalActive = (state.signalActive + delta + len) % len;
    const box = $("signalResults");
    const btns = box.querySelectorAll(".signal-result");
    for (let i = 0; i < btns.length; i++) btns[i].classList.toggle("active", i === state.signalActive);
    if (btns[state.signalActive]) btns[state.signalActive].scrollIntoView({ block: "nearest" });
  }

  function focusActiveTextarea() {
    const t = state.activeTarget;
    if (!t) return;
    const entry = state.moduleEntries.find(function (e) { return entryMatchesTarget(e, t); });
    if (entry && entry.textarea) {
      entry.textarea.focus();
      const len = entry.textarea.value.length;
      try { entry.textarea.setSelectionRange(len, len); } catch (e) { /* ignore */ }
    }
  }

  function insertSignalRef(ref) {
    const t = state.activeTarget;
    if (!t) { showToast("请先双击表达式进入编辑。", "warn"); return; }
    const entry = state.moduleEntries.find(function (e) { return entryMatchesTarget(e, t); });
    const ta = entry ? entry.textarea : null;
    const cur = ta ? ta.value : (t.text || "");
    const next = appendSignalText(cur, ref);
    if (ta) {
      ta.value = next;
      updateActiveExpression(next, ta);
      autoGrowTextarea(ta);
      ta.focus();
      const len = next.length;
      try { ta.setSelectionRange(len, len); } catch (e) { /* ignore */ }
    } else {
      updateActiveExpression(next, null);
    }
    resetSignalSearch();
  }

  /* ---------------- inline expression editing ---------------- */

  function entryMatchesTarget(entry, t) {
    if (!t) return false;
    if (entry.portRef !== t.portRef || entry.suffix !== (t.suffix || "")) return false;
    if (t.rowId && entry.rowId && entry.rowId !== t.rowId) return false;
    return true;
  }

  function setActiveTarget(entry) {
    state.activeTarget = {
      portRef: entry.portRef,
      portName: entry.portName,
      width: entry.portWidth,
      direction: entry.direction,
      suffix: entry.suffix || "",
      rowId: entry.rowId || null,
      removedRowId: null,
      removedIndex: -1,
      text: entry.textarea.value,
      modulePath: state.selectedNodePath,
    };
    resetSignalSearch();
    renderSignalBar();
    highlightActiveEntries();
    refreshStatusCells();
  }

  function paintEntryView(viewEl, suffix, text, rowId) {
    if (!viewEl) return;
    const display = String(text || "");
    if (!display && !rowId) {
      viewEl.textContent = suffix ? "输入表达式…" : "未连接（双击编辑）";
      viewEl.classList.add("empty");
    } else {
      viewEl.textContent = display;
      viewEl.classList.remove("empty");
    }
  }

  function setEntryView(entry, text, rowId) {
    if (entry && entry.viewEl) paintEntryView(entry.viewEl, entry.suffix, text, rowId);
  }

  function highlightActiveEntries() {
    for (const entry of state.moduleEntries) {
      const editing = !!state.activeTarget && entryMatchesTarget(entry, state.activeTarget);
      entry.tr.classList.toggle("editing", editing);
      if (editing) entry.tr.classList.remove("row-preview");
      entry.textarea.readOnly = !editing;
      if (!editing) {
        setEntryView(entry, entry.textarea.value, entry.rowId);
        if (document.activeElement === entry.textarea) entry.textarea.blur();
      }
    }
  }

  function createRowForTarget(t, text, restoreId, restoreIndex) {
    const row = { id: restoreId || nextId("c"), lhs: t.portRef + (t.suffix || ""), rhs: text };
    if (typeof restoreIndex === "number" && restoreIndex >= 0 && restoreIndex <= state.draft.connections.length) {
      state.draft.connections.splice(restoreIndex, 0, row);
    } else {
      state.draft.connections.push(row);
    }
    state.connById.set(row.id, row);
    state.rowMeta[row.id] = {
      kind: "connection", lhs_ref: t.portRef, lhs_suffix: t.suffix || "",
      lhs_width: t.width, rhs_refs: [], local: true,
    };
    t.rowId = row.id;
    state.connTableDirty = true;
    return row;
  }

  function removeDraftRow(rowId) {
    const idx = state.draft.connections.findIndex(function (c) { return c.id === rowId; });
    if (idx >= 0) state.draft.connections.splice(idx, 1);
    state.connById.delete(rowId);
    if (state.rowMeta) delete state.rowMeta[rowId];
    state.connTableDirty = true;
    const ce = state.rowEls.connections.get(rowId);
    if (ce) { ce.tr.remove(); state.rowEls.connections.delete(rowId); }
  }

  function updateActiveExpression(newText, sourceEl) {
    const t = state.activeTarget;
    if (!t) return;
    t.text = newText;
    if (t.rowId) {
      if (newText.trim() === "") {
        // Temporarily detach the row while the expression is empty; restoring the
        // same id on the next keystroke avoids counting an edited row as remove+add.
        const idx = state.draft.connections.findIndex(function (c) { return c.id === t.rowId; });
        const oldId = t.rowId;
        removeDraftRow(oldId);
        t.removedRowId = oldId;
        t.removedIndex = idx >= 0 ? idx : -1;
        t.rowId = null;
      } else {
        const row = state.connById.get(t.rowId);
        if (row) row.rhs = newText;
        else createRowForTarget(t, newText);
        t.removedRowId = null;
        t.removedIndex = -1;
      }
    } else if (newText.trim() !== "") {
      if (t.removedRowId) {
        const restoreId = t.removedRowId;
        const restoreIndex = t.removedIndex;
        t.removedRowId = null;
        t.removedIndex = -1;
        createRowForTarget(t, newText, restoreId, restoreIndex);
      } else {
        createRowForTarget(t, newText);
      }
    }
    for (const entry of state.moduleEntries) {
      if (!entryMatchesTarget(entry, t)) continue;
      if (entry.rowId !== t.rowId) { entry.rowId = t.rowId; entry.textarea.dataset.rowId = t.rowId || ""; }
      if (entry.textarea !== sourceEl && entry.textarea.value !== newText) {
        entry.textarea.value = newText;
        autoGrowTextarea(entry.textarea);
      }
      setEntryView(entry, newText, entry.rowId);
    }
    if (t.rowId) {
      const ce = state.rowEls.connections.get(t.rowId);
      if (ce && ce.rhs !== sourceEl && ce.rhs.value !== newText) {
        ce.rhs.value = newText;
        autoGrowTextarea(ce.rhs);
      }
    }
    highlightActiveEntries();
    markChanged();
  }

  function clearActiveTarget() {
    if (!state.activeTarget) return;
    state.activeTarget = null;
    resetSignalSearch();
    renderSignalBar();
    highlightActiveEntries();
    refreshStatusCells();
    if (state.moduleDir === "errors" && state.currentView === "module" && state.moduleNode && (state.moduleNode.is_leaf || state.moduleNode.path === "")) {
      renderModuleWorkspace();
    }
  }

  /* ---------------- module workspace ---------------- */

  function buildStatementGroups() {
    const groups = new Map();
    if (!state.draft) return groups;
    for (const row of state.draft.connections) {
      const meta = state.rowMeta ? state.rowMeta[row.id] : null;
      if (!meta || !meta.lhs_ref) continue;
      if (!groups.has(meta.lhs_ref)) groups.set(meta.lhs_ref, []);
      groups.get(meta.lhs_ref).push({ row: row, meta: meta });
    }
    return groups;
  }

  function moduleEndpointsFor(node) {
    if (!node) return [];
    if (node.path === "") return state.endpoints.filter(function (e) { return e.kind === "top"; });
    if (node.is_leaf) return state.endpoints.filter(function (e) { return e.kind === "leaf" && e.path === node.path; });
    return [];
  }

  function sourceLoadsFor(ref) {
    return (state.sourceLoads && Array.isArray(state.sourceLoads[ref])) ? state.sourceLoads[ref] : [];
  }

  function relationSummary(ref) {
    const loads = sourceLoadsFor(ref);
    if (!loads.length) return { text: "未使用", empty: true, count: 0, targets: [] };
    const targets = [];
    for (const l of loads) {
      const t = l[1] + (l[2] || "");
      if (targets.indexOf(t) < 0) targets.push(t);
    }
    return {
      text: targets[0] + (targets.length > 1 ? " 等 " + targets.length + " 个负载" : ""),
      empty: false, count: targets.length, targets: targets,
    };
  }

  function fillRelationButton(relBtn, ref) {
    const sum = relationSummary(ref);
    clear(relBtn);
    if (sum.empty) relBtn.appendChild(h("span", { class: "rempty", text: sum.text }));
    else relBtn.appendChild(document.createTextNode(sum.text));
    if (sum.count > 1) relBtn.appendChild(h("span", { class: "rmore", text: "，展开" }));
    relBtn.title = sum.empty
      ? "当前没有负载"
      : (sum.count > 1
        ? "1 对 " + sum.count + "：" + sum.targets.join("；") + "。单击选中；双击查看完整连接关系；可拖选复制"
        : "单击选中；双击查看连接关系；可拖选复制");
  }

  function makeModuleTable() {
    const table = h("table", { class: "grid-table port-table" });
    table.appendChild(h("thead"));
    table.appendChild(h("tbody"));
    return table;
  }

  function isSinkDescriptor(node, ep) {
    return node.path === "" ? ep.direction === "output" : ep.direction !== "output";
  }

  function buildModuleDescriptors(node, eps, groups) {
    const isTop = node.path === "";
    const errorIds = new Set();
    for (const pair of state.targetDiags.entries()) {
      if (pair[1] && pair[1].errors && pair[1].errors.length) errorIds.add(pair[0]);
    }
    const topErrorNames = new Set();
    if (isTop) {
      for (const p of state.draft.top_ports) {
        if (errorIds.has(p.id)) topErrorNames.add(p.name);
      }
    }
    const descs = [];
    for (const ep of eps) {
      if (isSinkDescriptor(node, ep)) {
        const entries = groups.get(ep.ref) || [];
        const rows = entries.length ? entries : [null];
        for (const item of rows) {
          const row = item ? item.row : null;
          const meta = item ? item.meta : null;
          const hasError = !!((row && errorIds.has(row.id)) || (isTop && topErrorNames.has(ep.port)));
          descs.push({
            type: "sink", ep: ep, row: row, meta: meta,
            suffix: meta && meta.lhs_suffix ? meta.lhs_suffix : "", hasError: hasError,
          });
        }
      } else {
        descs.push({ type: "source", ep: ep, row: null, meta: null, suffix: "", hasError: false });
      }
    }
    return descs;
  }

  function descriptorMatches(desc, tokens, dirFilter) {
    if (dirFilter === "errors") { if (!desc.hasError) return false; }
    else if (dirFilter && dirFilter !== "all") { if (desc.ep.direction !== dirFilter) return false; }
    if (!tokens.length) return true;
    const hay = (desc.ep.ref + " " + desc.ep.port + " " + (desc.ep.direction || "") + " " +
      (desc.row ? (desc.row.rhs + " " + desc.row.lhs) : "")).toLowerCase();
    return matchesAll(hay, tokens);
  }

  function populateModuleTable(table, node, pageDescs, emptyText) {
    const thead = table.querySelector("thead");
    const tbody = table.querySelector("tbody");
    clear(thead); clear(tbody);
    thead.appendChild(h("tr", null,
      h("th", { class: "p-name-col", text: "端口" }),
      h("th", { class: "p-dir-col", text: "方向" }),
      h("th", { class: "num p-width-col", text: "位宽" }),
      h("th", { class: "p-link-col", text: "连接表达式 / 连接关系" }),
      h("th", { class: "p-status-col", text: "状态" })
    ));
    if (!pageDescs.length) {
      tbody.appendChild(h("tr", null, h("td", { colspan: "5", class: "muted", text: emptyText })));
      return [];
    }
    const sourceRows = [];
    for (const desc of pageDescs) {
      const ep = desc.ep;
      if (desc.type === "sink") {
        const row = desc.row;
        const suffix = desc.suffix;
        const portBtn = h("span", {
          class: "port-link", role: "button", tabindex: "0", text: ep.port,
          title: "单击预览，双击编辑；可拖选后 Ctrl+C 复制",
        });
        const portCell = h("td", { class: "p-name-cell" }, portBtn);
        if (suffix) portCell.appendChild(h("span", { class: "p-sub", text: suffix }));
        const viewEl = h("div", {
          class: "expr-view", "aria-readonly": "true",
          title: "可拖选后 Ctrl+C 复制；双击编辑",
        });
        paintEntryView(viewEl, suffix, row ? row.rhs : "", row ? row.id : null);
        const ta = h("textarea", {
          class: "expr-input", rows: "1", spellcheck: "false", autocomplete: "off", readonly: "readonly",
          placeholder: (suffix || row) ? "输入表达式…" : "未连接（双击编辑）",
          "aria-label": ep.ref + (suffix || "") + " 连接表达式",
        });
        ta.value = row ? row.rhs : "";
        ta.readOnly = true;
        const statusEl = h("div", { class: "status-cell" });
        const tr = h("tr", { class: "port-row" },
          portCell,
          h("td", { class: "p-dir" }, directionText(ep.direction)),
          h("td", { class: "num p-width", text: fmtWidth(ep) }),
          h("td", { class: "p-expr" }, viewEl, ta),
          h("td", { class: "p-status" }, statusEl)
        );
        const entry = {
          portRef: ep.ref, portName: ep.port, portWidth: ep.width, direction: ep.direction,
          suffix: suffix, rowId: row ? row.id : null, textarea: ta, viewEl: viewEl,
          statusEl: statusEl, tr: tr,
        };
        const isEditingEntry = function () {
          return !!state.activeTarget && entryMatchesTarget(entry, state.activeTarget);
        };
        const startEditing = function () {
          if (!isEditingEntry()) setActiveTarget(entry);
          else highlightActiveEntries();
          ta.readOnly = false;
          autoGrowTextarea(ta);
          ta.focus();
          const len = ta.value.length;
          try { ta.setSelectionRange(len, len); } catch (e) { /* ignore */ }
        };
        viewEl.addEventListener("click", function () {
          if (isEditingEntry() || hasTextSelection()) return;
          previewSinkEntry(entry);
        });
        viewEl.addEventListener("dblclick", function (ev) {
          if (isEditingEntry()) return;
          ev.preventDefault();
          startEditing();
        });
        ta.addEventListener("input", function () {
          if (!isEditingEntry()) startEditing();
          updateActiveExpression(ta.value, ta);
          autoGrowTextarea(ta);
        });
        ta.addEventListener("keydown", function (ev) {
          if (ev.key === "Enter") { ev.preventDefault(); return; }
          if (ev.key === "Escape") { ev.preventDefault(); clearActiveTarget(); }
        });
        ta.addEventListener("blur", function (ev) {
          const rt = ev.relatedTarget;
          const bar = $("signalBar");
          if (rt && bar && bar.contains(rt)) return;
          if (state.activeTarget && entryMatchesTarget(entry, state.activeTarget)) clearActiveTarget();
        });
        portBtn.addEventListener("click", function () {
          if (hasTextSelection()) return;
          previewSinkEntry(entry);
        });
        portBtn.addEventListener("dblclick", function (ev) { ev.preventDefault(); startEditing(); });
        portBtn.addEventListener("keydown", function (ev) {
          if (ev.key === "Enter" || ev.key === "F2") { ev.preventDefault(); startEditing(); }
          else if (ev.key === " " || ev.key === "Spacebar") { ev.preventDefault(); previewSinkEntry(entry); }
        });
        ta.dataset.rowId = entry.rowId || "";
        if (state.activeTarget && entryMatchesTarget(entry, state.activeTarget)) {
          entry.rowId = state.activeTarget.rowId;
          ta.dataset.rowId = entry.rowId || "";
          if (ta.value !== state.activeTarget.text) ta.value = state.activeTarget.text;
          setEntryView(entry, ta.value, entry.rowId);
        }
        tbody.appendChild(tr);
        state.moduleEntries.push(entry);
      } else {
        const portBtn = h("span", {
          class: "port-signal", role: "button", tabindex: "0", text: ep.port,
          title: "单击选中；双击查看负载关系；可拖选后 Ctrl+C 复制",
        });
        const relBtn = h("span", { class: "relation-btn", role: "button", tabindex: "0" });
        fillRelationButton(relBtn, ep.ref);
        const tr = h("tr", {
          class: "port-row" + (state.selectedOutputRef === ep.ref ? " rel-selected" : ""),
          dataset: { ref: ep.ref },
        },
          h("td", { class: "p-name-cell" }, portBtn),
          h("td", { class: "p-dir" }, directionText(ep.direction)),
          h("td", { class: "num p-width", text: fmtWidth(ep) }),
          h("td", { class: "p-rel" }, relBtn),
          h("td", { class: "p-status" }, h("span", { class: "st muted", text: "-" }))
        );
        for (const el of [portBtn, relBtn]) {
          el.addEventListener("click", function () {
            if (hasTextSelection()) return;
            previewSourceEntry(ep.ref);
          });
          el.addEventListener("dblclick", function (ev) {
            ev.preventDefault();
            previewSignal(ep.ref);
          });
          el.addEventListener("keydown", function (ev) {
            if (ev.key === "Enter") { ev.preventDefault(); previewSignal(ep.ref); }
            else if (ev.key === " " || ev.key === "Spacebar") { ev.preventDefault(); previewSourceEntry(ep.ref); }
          });
        }
        tbody.appendChild(tr);
        sourceRows.push({ ref: ep.ref, relBtn: relBtn, tr: tr });
      }
    }
    for (const entry of state.moduleEntries) autoGrowTextarea(entry.textarea);
    return sourceRows;
  }

  function updateRelationSelection() {
    const rows = document.querySelectorAll("#moduleBody .port-row[data-ref]");
    for (const tr of rows) tr.classList.toggle("rel-selected", tr.getAttribute("data-ref") === state.selectedOutputRef);
  }

  function previewSinkEntry(entry) {
    if (!state.relationOpen) { state.selectedOutputRef = null; updateRelationSelection(); }
    for (const e of state.moduleEntries) e.tr.classList.toggle("row-preview", e === entry);
  }

  function previewSourceEntry(ref) {
    for (const e of state.moduleEntries) e.tr.classList.remove("row-preview");
    state.selectedOutputRef = ref;
    updateRelationSelection();
  }

  function previewSignal(ref) {
    const layout = state.moduleLayout;
    if (!layout || !layout.sourceRefs || layout.sourceRefs.indexOf(ref) < 0) return;
    for (const e of state.moduleEntries) e.tr.classList.remove("row-preview");
    state.selectedOutputRef = ref;
    state.relationOpen = true;
    updateRelationSelection();
    renderRelationDetail();
    if (state.relationOpen) openDialog($("relationDialog"));
  }

  function closeRelationPreview() {
    state.relationOpen = false;
    state.selectedOutputRef = null;
    updateRelationSelection();
    closeDialog($("relationDialog"));
  }

  function renderRelationDetail() {
    const dlg = $("relationDialog");
    if (!dlg) return;
    const layout = state.moduleLayout;
    const ref = state.selectedOutputRef;
    const valid = state.relationOpen && state.currentView === "module" && layout && ref && layout.sourceRefs && layout.sourceRefs.indexOf(ref) >= 0;
    if (!valid) {
      if (dlg.open) closeDialog(dlg);
      return;
    }
    const ep = state.endpointByRef.get(ref);
    const loads = sourceLoadsFor(ref);
    const uniqueTargets = [];
    for (const l of loads) {
      const t = l[1] + (l[2] || "");
      if (uniqueTargets.indexOf(t) < 0) uniqueTargets.push(t);
    }
    const titleText = (ep && ep.kind === "leaf" && ep.direction === "output") || (ep && ep.kind === "top" && ep.direction === "input")
      ? "输出连接关系 - " + ref : "信号连接关系 - " + ref;
    $("relationTitle").textContent = titleText;
    const body = $("relationBody");
    clear(body);
    body.appendChild(h("div", { class: "relation-meta" },
      ep ? directionText(ep.direction) : null,
      h("span", { class: "badge neutral", text: ep ? ("位宽 " + fmtWidth(ep) + " bit") : "" }),
      loads.length
        ? h("span", { class: "badge neutral", text: uniqueTargets.length > 1 ? ("1 对 " + uniqueTargets.length + " 个负载") : ("负载 " + loads.length + " 项") })
        : null
    ));
    if (state.validation && !state.validation.ok) {
      body.appendChild(h("p", { class: "rel-note", text: "当前草稿校验未通过，连接关系显示的是最近一次通过校验的结构快照。" }));
    }
    if (!loads.length) {
      body.appendChild(h("div", { class: "relation-empty", text: "未使用（当前 cfg 中没有引用该信号的负载）" }));
      return;
    }
    const rows = loads.map(function (l) {
      const rowId = l[0], target = l[1], suffix = l[2] || "";
      const idx = state.draft.connections.findIndex(function (c) { return c.id === rowId; });
      const locBtn = h("button", { type: "button", class: "linkbtn", text: idx >= 0 ? "连接总表 #" + (idx + 1) : "定位连接" });
      locBtn.addEventListener("click", function () { closeRelationPreview(); revealTarget({ kind: "connection", id: rowId }); });
      return h("tr", null,
        h("td", { class: "rel-target", text: target }),
        h("td", { class: "rel-suffix", text: suffix || "整端口" }),
        h("td", { class: "rel-row" }, locBtn)
      );
    });
    body.appendChild(h("div", { class: "tablewrap" },
      h("table", { class: "grid-table relation-table" },
        h("thead", null, h("tr", null, h("th", { text: "负载端点" }), h("th", { text: "位段" }), h("th", { text: "连接行" }))),
        h("tbody", null, rows)
      )
    ));
  }

  function renderWrapperPage(node, body) {
    body.appendChild(h("p", { class: "module-note", text: "封装模块端口由连接自动推导；请选择子实例进入底层 RTL 模块的端口工作台，或在连接总表中查看/编辑全部连接。" }));
    const kids = node.children || [];
    if (!kids.length) {
      body.appendChild(h("div", { class: "module-empty", text: "该封装模块没有子实例。" }));
      return;
    }
    const rows = kids.map(function (child) {
      const params = (child.params || []).map(function (p) {
        return p.name + "=" + (p.value !== null && p.value !== undefined ? p.value : p.expr);
      }).join(", ") || "默认";
      const openBtn = h("button", { type: "button", class: "open-module", text: child.name, title: "打开子实例" });
      openBtn.addEventListener("click", function () { selectModule(child.path); });
      const goBtn = h("button", { type: "button", class: "btn small", text: "打开" });
      goBtn.addEventListener("click", function () { selectModule(child.path); });
      return h("tr", null,
        h("td", null, openBtn),
        h("td", { class: "mono", text: child.module }),
        h("td", { text: child.is_leaf ? "底层 RTL 实例" : "封装模块" }),
        h("td", { class: "mono", text: params }),
        h("td", null, goBtn)
      );
    });
    body.appendChild(h("div", { class: "tablewrap" },
      h("table", { class: "grid-table" },
        h("thead", null, h("tr", null, h("th", { text: "实例名" }), h("th", { text: "模块类型" }), h("th", { text: "类型" }), h("th", { text: "参数覆盖" }), h("th", { text: "操作" }))),
        h("tbody", null, rows)
      )
    ));
  }

  function renderModuleWorkspace() {
    const node = state.nodeByPath.get(state.selectedNodePath) || state.nodeByPath.get("");
    if (!node) return;
    requestAnimationFrame(function () {
      if (state.currentView !== "module") return;
      for (const entry of state.moduleEntries) autoGrowTextarea(entry.textarea);
    });
    state.moduleNode = node;
    state.moduleEntries = [];
    state.moduleLayout = null;
    const body = $("moduleBody");
    clear(body);
    updateViewHeader();
    const isTop = node.path === "";
    const isWrapper = !node.is_leaf && !isTop;
    $("moduleTitle").textContent = node.path ? node.path : ("top (" + node.name + ")");
    const kindText = isTop ? "顶层 Hierarchy" : (node.is_leaf ? "IP 模块实例" : "Hierarchy 层级");
    $("moduleSub").textContent = kindText + " · " + node.module;
    state.nodeModuleCfg = "";
    $("btnOpenNodeModule").classList.add("hidden");
    $("btnUnwrapNode").classList.toggle("hidden", isTop || node.is_leaf);
    $("btnDeleteNode").classList.toggle("hidden", isTop);
    $("moduleToolbar").classList.toggle("hidden", isWrapper);
    $("modulePager").classList.toggle("hidden", true);
    $("moduleFilterInfo").textContent = "";
    $("modulePageInfo").textContent = "";

    if (isWrapper) {
      renderWrapperPage(node, body);
      state.moduleLayout = { node: node, eps: [], sourceRefs: [], groups: new Map(), sourceRows: [], descriptors: [] };
      renderSignalBar();
      refreshStatusCells();
      return;
    }
    $("moduleFilter").value = state.moduleQuery;
    $("moduleDir").value = state.moduleDir;
    const eps = moduleEndpointsFor(node);
    const groups = buildStatementGroups();
    body.appendChild(h("div", { class: "port-panel-head module-table-head" },
      h("div", { class: "table-head-left" },
        h("h3", { title: node.is_leaf ? "端口按 RTL 声明顺序" : "端口按 cfg 声明顺序" }, "端口表 ", h("span", { class: "count", text: String(eps.length) })),
        directionLegend())
    ));
    const allDescs = buildModuleDescriptors(node, eps, groups);
    const tokens = tokensOf(state.moduleQuery);
    const dirFilter = state.moduleDir || "all";
    const filtered = allDescs.filter(function (d) { return descriptorMatches(d, tokens, dirFilter); });
    const pages = Math.max(1, Math.ceil(filtered.length / MODULE_PAGE_SIZE));
    if (state.modulePage >= pages) state.modulePage = pages - 1;
    if (state.modulePage < 0) state.modulePage = 0;
    const start = state.modulePage * MODULE_PAGE_SIZE;
    const pageDescs = filtered.slice(start, start + MODULE_PAGE_SIZE);
    $("moduleFilterInfo").textContent = (tokens.length || dirFilter !== "all")
      ? ("匹配 " + filtered.length + " / " + allDescs.length + " 行")
      : ("共 " + allDescs.length + " 行");
    $("modulePageInfo").textContent = "第 " + (state.modulePage + 1) + " / " + pages + " 页" +
      (filtered.length ? "（显示 " + (start + 1) + "–" + Math.min(start + MODULE_PAGE_SIZE, filtered.length) + " / 共 " + filtered.length + " 行）" : "");
    $("btnModulePrev").disabled = state.modulePage <= 0;
    $("btnModuleNext").disabled = state.modulePage >= pages - 1;
    $("modulePager").classList.toggle("hidden", pages <= 1);

    let sourceRows = [];
    let emptyText = "该模块没有端口。";
    if (!eps.length) emptyText = "该模块没有端口。";
    else if (!allDescs.length) emptyText = "该模块没有端口。";
    else if (!filtered.length) emptyText = "没有符合当前筛选条件的端口。";
    else emptyText = "当前页没有端口。";
    const table = makeModuleTable();
    body.appendChild(h("div", { class: "tablewrap" }, table));
    sourceRows = populateModuleTable(table, node, pageDescs, emptyText);

    const allSourceRefs = allDescs.filter(function (d) { return d.type === "source"; }).map(function (d) { return d.ep.ref; });
    state.moduleLayout = {
      node: node, eps: eps, sourceRefs: allSourceRefs, groups: groups, sourceRows: sourceRows,
      descriptors: allDescs, filteredCount: filtered.length,
    };
    if (state.selectedOutputRef && allSourceRefs.indexOf(state.selectedOutputRef) < 0) { state.selectedOutputRef = null; state.relationOpen = false; }
    renderSignalBar();
    refreshStatusCells();
    highlightActiveEntries();
    if (state.relationOpen) renderRelationDetail();
  }

  function refreshModuleRelations() {
    if (state.currentView !== "module") return;
    const layout = state.moduleLayout;
    if (!layout || !layout.node) return;
    const node = layout.node;
    if (!node.is_leaf && node.path !== "") return;
    layout.groups = buildStatementGroups();
    // Refresh relation summaries in place; never rebuild editable expression rows while typing.
    for (const sr of (layout.sourceRows || [])) fillRelationButton(sr.relBtn, sr.ref);
    if (state.selectedOutputRef && (layout.sourceRefs || []).indexOf(state.selectedOutputRef) < 0) { state.selectedOutputRef = null; state.relationOpen = false; }
    updateRelationSelection();
    if (state.relationOpen) renderRelationDetail();
  }

  /* ---------------- connections table ---------------- */

  function connRowStatusMeta(id) {
    const meta = state.rowMeta && state.rowMeta[id];
    return meta && typeof meta === "object" ? meta : null;
  }

  function setConnField(id, field, value) {
    if (state.saving || state.building) return;
    const row = state.connById.get(id);
    if (!row) return;
    row[field] = value;
    markChanged();
  }

  function addBlankConnection() {
    if (state.saving || state.building) return;
    const row = { id: nextId("c"), lhs: "", rhs: "" };
    state.draft.connections.push(row);
    state.connById.set(row.id, row);
    state.connQuery = "";
    $("connFilter").value = "";
    state.connPage = Math.max(0, Math.floor((state.draft.connections.length - 1) / CONN_PAGE_SIZE));
    state.connTableDirty = false;
    renderConnTable();
    markChanged();
    const entry = state.rowEls.connections.get(row.id);
    if (entry && entry.lhs) entry.lhs.focus();
  }

  function deleteConnection(id) {
    if (state.saving || state.building) return;
    const idx = state.draft.connections.findIndex(function (c) { return c.id === id; });
    if (idx < 0) return;
    removeDraftRow(id);
    renderConnTable();
    if (state.currentView === "module") renderModuleWorkspace();
    markChanged();
  }

  function renderConnTable() {
    const body = $("connBody");
    clear(body);
    state.rowEls.connections = new Map();
    if (!state.draft) return;
    const tokens = tokensOf(state.connQuery);
    const filtered = [];
    state.draft.connections.forEach(function (c, idx) {
      if (tokens.length && !matchesAll((c.lhs + " " + c.rhs).toLowerCase(), tokens)) return;
      filtered.push({ c: c, idx: idx });
    });
    const pages = Math.max(1, Math.ceil(filtered.length / CONN_PAGE_SIZE));
    if (state.connPage >= pages) state.connPage = pages - 1;
    if (state.connPage < 0) state.connPage = 0;
    const start = state.connPage * CONN_PAGE_SIZE;
    const pageRows = filtered.slice(start, start + CONN_PAGE_SIZE);
    $("connCount").textContent = String(state.draft.connections.length);
    $("connFilterInfo").textContent = tokens.length
      ? ("匹配 " + filtered.length + " / " + state.draft.connections.length + " 条")
      : ("共 " + state.draft.connections.length + " 条");
    $("connPageInfo").textContent = "第 " + (state.connPage + 1) + " / " + pages + " 页" +
      (filtered.length ? "（显示 " + (start + 1) + "–" + Math.min(start + CONN_PAGE_SIZE, filtered.length) + "）" : "");
    $("btnConnPrev").disabled = state.connPage <= 0;
    $("btnConnNext").disabled = state.connPage >= pages - 1;
    const empty = $("connEmpty");
    if (!filtered.length) {
      empty.classList.remove("hidden");
      empty.textContent = state.draft.connections.length ? "没有匹配当前筛选条件的连接。" : "还没有连接。点击“+ 新增连接”后在表格中手写目标与表达式。";
    } else {
      empty.classList.add("hidden");
    }
    for (const item of pageRows) {
      const c = item.c;
      const lhsInput = h("textarea", {
        class: "cell-input lhs", rows: "1", spellcheck: "false", autocomplete: "off",
        placeholder: "如 u_dst.d 或 top.o[3:0]", "aria-label": "第 " + (item.idx + 1) + " 行目标 LHS",
      });
      lhsInput.value = c.lhs;
      const rhsInput = h("textarea", {
        class: "cell-input rhs", rows: "1", spellcheck: "false", autocomplete: "off",
        placeholder: "如 {u_src.q[3:0] ^ 4'b0101} 或 top.ia[3:0]", "aria-label": "第 " + (item.idx + 1) + " 行表达式 RHS",
      });
      rhsInput.value = c.rhs;
      lhsInput.addEventListener("input", function () { setConnField(c.id, "lhs", lhsInput.value); autoGrowTextarea(lhsInput); });
      rhsInput.addEventListener("input", function () { setConnField(c.id, "rhs", rhsInput.value); autoGrowTextarea(rhsInput); });
      for (const ta of [lhsInput, rhsInput]) {
        ta.addEventListener("keydown", function (ev) { if (ev.key === "Enter") ev.preventDefault(); });
      }
      const widthTd = h("td", { class: "num mono" });
      const statusCell = h("div", { class: "status-cell" });
      const delBtn = h("button", { type: "button", class: "btn small danger", text: "删除", title: "删除该连接语句" });
      delBtn.addEventListener("click", function () { deleteConnection(c.id); });
      const tr = h("tr", { dataset: { id: c.id } },
        h("td", { class: "col-idx" }, h("span", { class: "row-num", text: String(item.idx + 1) })),
        h("td", { class: "col-lhs" }, lhsInput),
        h("td", { class: "col-rhs" }, rhsInput),
        widthTd,
        h("td", { class: "col-status" }, statusCell),
        h("td", { class: "col-ops" }, delBtn)
      );
      body.appendChild(tr);
      autoGrowTextarea(lhsInput);
      autoGrowTextarea(rhsInput);
      state.rowEls.connections.set(c.id, { tr: tr, statusTd: statusCell, widthTd: widthTd, lhs: lhsInput, rhs: rhsInput });
    }
    refreshStatusCells();
  }

  /* ---------------- top ports / wires / naming ---------------- */

  function setTopPortField(id, field, value) {
    if (state.saving || state.building) return;
    const row = state.topPortById.get(id);
    if (!row) return;
    row[field] = value;
    state.endpointsDirty = true;
    markChanged();
  }

  function addTopPort() {
    if (state.saving || state.building) return;
    const row = { id: nextId("t"), name: "", direction: "input", range: "", net_type: "wire" };
    state.draft.top_ports.push(row);
    state.topPortById.set(row.id, row);
    state.endpointsDirty = true;
    renderTopPorts();
    markChanged();
    const entry = state.rowEls.top_ports.get(row.id);
    if (entry && entry.name) entry.name.focus();
  }

  function deleteTopPort(id) {
    if (state.saving || state.building) return;
    const idx = state.draft.top_ports.findIndex(function (p) { return p.id === id; });
    if (idx < 0) return;
    state.draft.top_ports.splice(idx, 1);
    state.topPortById.delete(id);
    state.endpointsDirty = true;
    renderTopPorts();
    markChanged();
  }

  function renderTopPorts() {
    const body = $("topPortBody");
    clear(body);
    state.rowEls.top_ports = new Map();
    if (!state.draft) return;
    $("topPortCount").textContent = String(state.draft.top_ports.length);
    for (const p of state.draft.top_ports) {
      const nameInput = h("input", {
        type: "text", class: "cell-input", value: p.name, spellcheck: "false", autocomplete: "off",
        placeholder: "端口名", "aria-label": "顶层端口名",
      });
      nameInput.addEventListener("input", function () { setTopPortField(p.id, "name", nameInput.value); });
      const dirSel = h("select", { class: "cell-input", "aria-label": "顶层端口方向" });
      for (const d of ["input", "output", "inout"]) dirSel.appendChild(h("option", { value: d, selected: p.direction === d, text: d }));
      dirSel.addEventListener("change", function () { setTopPortField(p.id, "direction", dirSel.value); });
      const rangeInput = h("input", {
        type: "text", class: "cell-input mono", value: p.range, spellcheck: "false", autocomplete: "off",
        placeholder: "如 7:0（空 = 1 bit）", "aria-label": "顶层端口位选范围",
      });
      rangeInput.addEventListener("input", function () { setTopPortField(p.id, "range", rangeInput.value); });
      const statusTd = h("td", null, h("div", { class: "status-cell" }));
      const delBtn = h("button", { type: "button", class: "btn small danger", text: "删除" });
      delBtn.addEventListener("click", function () { deleteTopPort(p.id); });
      const tr = h("tr", { dataset: { id: p.id } },
        h("td", null, nameInput), h("td", null, dirSel), h("td", null, rangeInput),
        statusTd, h("td", null, delBtn));
      body.appendChild(tr);
      state.rowEls.top_ports.set(p.id, { tr: tr, statusTd: statusTd.firstChild, name: nameInput });
    }
    if (!state.draft.top_ports.length) {
      body.appendChild(h("tr", null, h("td", { colspan: "5", class: "muted", text: "没有顶层端口（顶层模块可以没有显式端口）" })));
    }
    refreshStatusCells();
  }

  function setWireField(id, field, value) {
    if (state.saving || state.building) return;
    const row = state.wireById.get(id);
    if (!row) return;
    row[field] = value;
    state.endpointsDirty = true;
    markChanged();
  }

  function addWire() {
    if (state.saving || state.building) return;
    const row = { id: nextId("w"), name: "", range: "" };
    state.draft.wires.push(row);
    state.wireById.set(row.id, row);
    state.endpointsDirty = true;
    renderWires();
    markChanged();
    const entry = state.rowEls.wires.get(row.id);
    if (entry && entry.name) entry.name.focus();
  }

  function deleteWire(id) {
    if (state.saving || state.building) return;
    const idx = state.draft.wires.findIndex(function (w) { return w.id === id; });
    if (idx < 0) return;
    state.draft.wires.splice(idx, 1);
    state.wireById.delete(id);
    state.endpointsDirty = true;
    renderWires();
    markChanged();
  }

  function renderWires() {
    const body = $("wireBody");
    clear(body);
    state.rowEls.wires = new Map();
    if (!state.draft) return;
    $("wireCount").textContent = String(state.draft.wires.length);
    for (const w of state.draft.wires) {
      const nameInput = h("input", {
        type: "text", class: "cell-input", value: w.name, spellcheck: "false", autocomplete: "off",
        placeholder: "线网名", "aria-label": "线网名",
      });
      nameInput.addEventListener("input", function () { setWireField(w.id, "name", nameInput.value); });
      const rangeInput = h("input", {
        type: "text", class: "cell-input mono", value: w.range, spellcheck: "false", autocomplete: "off",
        placeholder: "如 7:0（空 = 1 bit）", "aria-label": "线网位选范围",
      });
      rangeInput.addEventListener("input", function () { setWireField(w.id, "range", rangeInput.value); });
      const statusTd = h("td", null, h("div", { class: "status-cell" }));
      const delBtn = h("button", { type: "button", class: "btn small danger", text: "删除" });
      delBtn.addEventListener("click", function () { deleteWire(w.id); });
      const tr = h("tr", { dataset: { id: w.id } },
        h("td", null, nameInput), h("td", null, rangeInput), statusTd, h("td", null, delBtn));
      body.appendChild(tr);
      state.rowEls.wires.set(w.id, { tr: tr, statusTd: statusTd.firstChild, name: nameInput });
    }
    if (!state.draft.wires.length) {
      body.appendChild(h("tr", null, h("td", { colspan: "4", class: "muted", text: "没有显式顶层线网" })));
    }
    refreshStatusCells();
  }

  function renderNaming() {
    $("namingSelect").value = state.draft.naming === "shortest" ? "shortest" : "full";
  }

  /* ---------------- row status ---------------- */

  function bucketFor(id) {
    return state.targetDiags.get(id) || { errors: [], warnings: [] };
  }

  function applyStatusTo(cell, tr, id) {
    if (!cell || !tr) return;
    tr.classList.remove("row-error", "row-warn");
    clear(cell);
    if (state.validating) {
      cell.appendChild(h("span", { class: "st muted", text: "结构校验中..." }));
      return;
    }
    if (state.validationError) {
      cell.appendChild(h("span", { class: "st err", text: "校验失败" }));
      return;
    }
    if (!state.validation) {
      cell.appendChild(h("span", { class: "st muted", text: "尚未校验" }));
      return;
    }
    if (!id) {
      cell.appendChild(h("span", { class: "st muted", text: "未连接" }));
      return;
    }
    const b = bucketFor(id);
    const errors = b.errors, warnings = b.warnings;
    if (errors.length) {
      tr.classList.add("row-error");
      cell.appendChild(h("span", { class: "st err", text: "错误" }));
      cell.appendChild(h("span", { class: "status-msg err", text: errors[0].message + (errors.length > 1 ? "（+" + (errors.length - 1) + "）" : "") }));
      tr.title = errors.map(function (d) { return d.message; }).join("\n");
    } else if (warnings.length) {
      tr.classList.add("row-warn");
      cell.appendChild(h("span", { class: "st warn", text: "警告" }));
      cell.appendChild(h("span", { class: "status-msg warn", text: warnings[0].message + (warnings.length > 1 ? "（+" + (warnings.length - 1) + "）" : "") }));
      tr.title = warnings.map(function (d) { return d.message; }).join("\n");
    } else {
      tr.removeAttribute("title");
      cell.appendChild(h("span", { class: "st ok", text: "通过" }));
    }
  }

  function updateRowStatus(entry, kind) {
    if (!entry) return;
    const tr = entry.tr;
    const cell = entry.statusTd;
    if (kind === "connection" && entry.widthTd) {
      const meta = connRowStatusMeta(tr.dataset.id);
      const w = meta && typeof meta.lhs_width === "number" ? meta.lhs_width : null;
      entry.widthTd.textContent = w !== null ? String(w) : "—";
    }
    applyStatusTo(cell, tr, tr.dataset.id);
  }

  function updateModuleEntryStatus(entry) {
    if (!entry) return;
    applyStatusTo(entry.statusEl, entry.tr, entry.rowId);
  }

  function refreshStatusCells() {
    for (const entry of state.rowEls.connections.values()) updateRowStatus(entry, "connection");
    for (const entry of state.rowEls.top_ports.values()) updateRowStatus(entry, "top_port");
    for (const entry of state.rowEls.wires.values()) updateRowStatus(entry, "wire");
    for (const entry of state.moduleEntries) updateModuleEntryStatus(entry);
    applyChangeHighlights();
  }

  /* ---------------- diagnostics / project status ---------------- */

  function diagLocationText(d) {
    if (!d.file) return "";
    if (d.line !== null && d.line !== undefined) {
      return d.file + ":" + d.line + (d.col !== null && d.col !== undefined ? ":" + d.col : "");
    }
    return d.file;
  }

  function targetLabel(t) {
    if (!t) return "";
    if (t.kind === "connection") {
      const idx = state.draft.connections.findIndex(function (c) { return c.id === t.id; });
      return idx >= 0 ? "连接总表第 " + (idx + 1) + " 行" : "连接行";
    }
    if (t.kind === "top_port") return "顶层端口行";
    if (t.kind === "wire") return "线网行";
    if (t.kind === "naming") return "naming 设置";
    return "定位";
  }

  function diagMessageCell(d) {
    const td = h("td", null, document.createTextNode(d.message));
    if (d.target) {
      const btn = h("button", { type: "button", class: "linkbtn", text: " [" + targetLabel(d.target) + "]" });
      btn.title = "跳转到对应编辑位置";
      btn.addEventListener("click", function () { revealTarget(d.target); });
      td.appendChild(btn);
    }
    return td;
  }

  function renderDiagCard(title, severity, items, emptyText) {
    const cls = severity === "error" ? "err" : "warn";
    const card = h("section", { class: "card" });
    card.appendChild(h("div", { class: "card-head" }, h("h2", null, title, " ", h("span", { class: "count", text: String(items.length) }))));
    if (!items.length) {
      card.appendChild(h("div", { class: "empty", text: emptyText }));
      return card;
    }
    const groups = new Map();
    for (const d of items) {
      const code = d.code || severity;
      if (!groups.has(code)) groups.set(code, []);
      groups.get(code).push(d);
    }
    for (const code of Array.from(groups.keys()).sort()) {
      const ds = groups.get(code);
      const det = h("details", { class: "diag-group" });
      det.open = severity === "error" || ds.length <= 3;
      const summary = h("summary", null,
        h("span", { class: "badge " + cls, text: severity === "error" ? "error" : "warning" }),
        h("span", { class: "mono", text: code }),
        h("span", { class: "muted", text: "共 " + ds.length + " 条" }),
        ds.length ? h("span", { class: "diag-sample muted", text: "— " + ds[0].message }) : null
      );
      det.appendChild(summary);
      const slice = ds.slice(0, 100);
      const rows = slice.map(function (d) {
        return h("tr", null, h("td", { class: "diag-loc", text: diagLocationText(d) || "—" }), diagMessageCell(d));
      });
      const box = h("div", { class: "diag-group-body" },
        h("div", { class: "tablewrap" },
          h("table", { class: "diag-table" },
            h("thead", null, h("tr", null, h("th", { text: "位置" }), h("th", { text: "消息" }))),
            h("tbody", null, rows)
          )
        )
      );
      if (ds.length > slice.length) {
        box.appendChild(h("p", { class: "section-note", text: "仅显示前 " + slice.length + " 条；共 " + ds.length + " 条。" }));
      }
      det.appendChild(box);
      card.appendChild(det);
    }
    return card;
  }

  function renderDiagnostics() {
    const host = $("diagHost");
    if (!host) return;
    clear(host);
    if (state.validating && !state.validation) {
      host.appendChild(h("section", { class: "card" }, h("div", { class: "empty", text: "正在做结构校验…" })));
      return;
    }
    if (state.validationError) {
      host.appendChild(h("section", { class: "card" }, h("div", { class: "empty", text: "结构校验请求失败：" + state.validationError })));
      return;
    }
    if (!state.validation) {
      host.appendChild(h("section", { class: "card" }, h("div", { class: "empty", text: "尚未校验" })));
      return;
    }
    const errors = state.diagnostics.filter(function (d) { return d.severity === "error"; });
    const warnings = state.diagnostics.filter(function (d) { return d.severity === "warning"; });
    host.appendChild(renderDiagCard("Errors", "error", errors, "无错误"));
    host.appendChild(renderDiagCard("Warnings", "warning", warnings, "无警告"));
  }

  function setOpenReportHint(text, isErr) {
    const el = $("openReportHint");
    if (!el) return;
    el.textContent = text || "";
    el.className = "hint" + (text ? (isErr ? " err" : " ok") : "");
  }

  function renderProjectStatus() {
    const host = $("statusDetail");
    if (!host) return;
    clear(host);
    const v = state.validation;
    const s = v && v.summary ? v.summary : null;
    const rs = state.reportStatus || REPORT_DEFAULT;
    const line1 = h("div", { class: "status-line-item" });
    if (state.validating) line1.appendChild(h("span", { class: "pill warn", text: "结构校验中..." }));
    else if (state.validationError) line1.appendChild(h("span", { class: "pill err", text: "结构校验请求失败" }));
    else if (!v) line1.appendChild(h("span", { class: "pill err", text: "尚未校验" }));
    else if (v.ok) line1.appendChild(h("span", { class: "pill ok", text: "结构校验通过" }));
    else line1.appendChild(h("span", { class: "pill err", text: v.errors + " 个错误" }));
    const changeCount = state.changes ? state.changes.count : 0;
    if (changeCount > 0) line1.appendChild(h("span", { class: "pill warn", text: "未保存（" + changeCount + " 处改动）" }));
    else line1.appendChild(h("span", { class: "pill ok", text: "已保存" }));
    line1.appendChild(h("span", { class: "pill" + (rs.state === "current" ? " ok" : (rs.state === "stale" ? " warn" : "")), text: rs.label || "未生成报告" }));
    host.appendChild(line1);
    host.appendChild(h("p", { class: "section-note", text: "“结构校验”只检查 cfg 语法、层次/端口、位宽与连接合法性，不等同于功能仿真或形式验证。" }));
    if (state.diskChanged) {
      host.appendChild(h("div", { class: "status-line-item" }, h("span", { class: "pill err", text: "磁盘配置已变更" }), h("span", { text: "配置文件被工作台之外的程序修改；保存与生成 RTL 会被拒绝，请刷新页面重新加载。" })));
    }
    if (s) {
      host.appendChild(h("div", { class: "status-line-item" }, "封装模块 ", h("b", { text: s.wrapper_modules }),
        "，底层实例 ", h("b", { text: s.leaf_instances }),
        "，顶层端口 ", h("b", { text: s.top_ports }),
        "，线网 ", h("b", { text: s.wires }),
        "，连接 ", h("b", { text: s.connections }),
        "，端点 ", h("b", { text: s.endpoints }),
        "，端口位总数 ", h("b", { text: s.port_bits }), " bit"));
    }
    const dl = h("dl", { class: "status-kv" });
    const add = function (k, val) {
      dl.appendChild(h("dt", { text: k }));
      dl.appendChild(h("dd", null, h("code", { text: val || "—" })));
    };
    add("配置文件", state.project ? state.project.cfg_file : "");
    add("输出目录", rs.out_dir || "");
    add("报告入口", rs.report_path || "");
    add("报告状态", (rs.label || "") + (rs.reason ? "（" + rs.reason + "）" : ""));
    host.appendChild(dl);
    host.appendChild(h("p", { class: "section-note", text: "保存写入 cfg；生成 RTL 与报告会同时更新 out/（wrapper、filelist、baseline 与离线 HTML 报告）。可用“打开本地报告”或双击 out/report.html 离线查看。" }));
    const btn = $("btnOpenReport");
    if (btn) {
      btn.disabled = !rs.report_exists || state.saving || state.building;
      btn.title = rs.report_exists ? ("用系统默认浏览器打开：" + rs.report_path) : "尚未生成 out/report.html";
    }
  }

  function revealTarget(target) {
    if (!target) return;
    if (target.kind === "connection") {
      const idx = state.draft.connections.findIndex(function (c) { return c.id === target.id; });
      if (idx < 0) return;
      state.connQuery = "";
      $("connFilter").value = "";
      state.connPage = Math.floor(idx / CONN_PAGE_SIZE);
      state.connTableDirty = false;
      switchView("connections");
      renderConnTable();
      const entry = state.rowEls.connections.get(target.id);
      if (entry) {
        entry.tr.scrollIntoView({ block: "center", behavior: "smooth" });
        (entry.rhs || entry.lhs).focus();
      }
    } else if (target.kind === "top_port" || target.kind === "wire" || target.kind === "naming") {
      switchView("project");
      if (target.kind === "top_port") {
        const entry = state.rowEls.top_ports.get(target.id);
        if (entry) { entry.tr.scrollIntoView({ block: "center", behavior: "smooth" }); entry.name.focus(); }
      } else if (target.kind === "wire") {
        const entry = state.rowEls.wires.get(target.id);
        if (entry) { entry.tr.scrollIntoView({ block: "center", behavior: "smooth" }); entry.name.focus(); }
      } else {
        $("namingSelect").scrollIntoView({ block: "center", behavior: "smooth" });
        $("namingSelect").focus();
      }
    }
  }

  /* ---------------- diff / save / build ---------------- */

  function setDiffBusy(on) {
    const dlg = $("diffDialog");
    const x = dlg.querySelector(".modal-x");
    if (x) x.disabled = !!on;
    $("btnCancelSave").disabled = !!on;
    if (on) {
      $("btnSaveOnly").disabled = true;
      $("btnSaveBuild").disabled = true;
    } else {
      syncDiffButtons();
    }
  }

  function syncDiffButtons() {
    const dlg = $("diffDialog");
    const busy = state.saving || state.building;
    const v = state.validation;
    const can = !!(v && v.ok && v.changed && state.previewDigest && state.previewRevision === state.revision);
    $("btnSaveOnly").classList.toggle("hidden", !can);
    $("btnSaveBuild").classList.toggle("hidden", !can);
    $("btnSaveOnly").disabled = busy || !can;
    $("btnSaveBuild").disabled = busy || !can;
    $("btnCancelSave").textContent = can ? "取消" : "关闭";
    $("btnCancelSave").disabled = !!busy;
    const x = dlg.querySelector(".modal-x");
    if (x) x.disabled = !!busy;
  }

  const DIFF_PAGE_SIZE = 100;
  const DIFF_KIND_LABELS = {
    changed_driver: "驱动变化",
    driver_added: "新增驱动",
    driver_removed: "驱动移除",
    missing_endpoint: "删除端点",
    extra_endpoint: "新增端点",
    changed_inout_net: "inout 并接变化",
    top_only_in_a: "仅 A 有该顶层",
    top_only_in_b: "仅 B 有该顶层",
  };
  const DIFF_KIND_BADGE = {
    changed_driver: "warn",
    driver_added: "info",
    driver_removed: "warn",
    missing_endpoint: "warn",
    extra_endpoint: "info",
    changed_inout_net: "warn",
    top_only_in_a: "warn",
    top_only_in_b: "warn",
  };
  const DIFF_KIND_ORDER = Object.keys(DIFF_KIND_LABELS);

  function diffKindLabel(kind) { return DIFF_KIND_LABELS[kind] || kind || "变化"; }
  function diffKindClass(kind) { return DIFF_KIND_BADGE[kind] || "neutral"; }

  function diffSearchText(c) {
    return [c.kind, diffKindLabel(c.kind), c.top, c.endpoint, c.old, c.new, c.message].join(" ").toLowerCase();
  }

  function filterDiffChanges(changes, query, kind, top) {
    const q = (query || "").trim().toLowerCase();
    const parts = q ? q.split(/\s+/) : [];
    return (changes || []).filter(function (c) {
      if (kind && kind !== "all" && c.kind !== kind) return false;
      if (top && top !== "all" && c.top !== top) return false;
      if (parts.length) {
        const hay = diffSearchText(c);
        for (const part of parts) {
          if (part && hay.indexOf(part) < 0) return false;
        }
      }
      return true;
    });
  }

  function buildDiffTable(changes) {
    const rows = changes.map(function (c) {
      return h("tr", null,
        h("td", null, h("span", { class: "badge " + diffKindClass(c.kind), text: diffKindLabel(c.kind) })),
        h("td", { class: "mono", text: c.top || "—" }),
        h("td", { class: "mono", text: c.endpoint || "—" }),
        h("td", null, c.old ? h("code", { class: "diff-cell-code diff-old", text: c.old }) : h("span", { class: "muted", text: "—" })),
        h("td", null, c.new ? h("code", { class: "diff-cell-code diff-new", text: c.new }) : h("span", { class: "muted", text: "—" })),
        h("td", { class: "diff-msg", text: c.message || "" })
      );
    });
    return h("table", { class: "diff-table" },
      h("thead", null, h("tr", null,
        h("th", { text: "类型" }),
        h("th", { text: "顶层" }),
        h("th", { text: "端点" }),
        h("th", { text: "旧值（A / 源目录）" }),
        h("th", { text: "新值（B / 当前草稿）" }),
        h("th", { text: "说明" })
      )),
      h("tbody", null, rows)
    );
  }

  function paginateDiff(rows, page) {
    const pages = Math.max(1, Math.ceil(rows.length / DIFF_PAGE_SIZE));
    const p = Math.min(Math.max(0, page || 0), pages - 1);
    return {
      page: p,
      pages: pages,
      slice: rows.slice(p * DIFF_PAGE_SIZE, (p + 1) * DIFF_PAGE_SIZE),
    };
  }

  function invalidDiffLines(result) {
    const out = [];
    const d = result && result.diagnostics;
    if (Array.isArray(d)) {
      for (const x of d) out.push(typeof x === "string" ? x : String((x && (x.message || x.code)) || x));
    } else if (d && typeof d === "object") {
      for (const side of ["a", "b"]) {
        const arr = Array.isArray(d[side]) ? d[side] : [];
        for (const x of arr) out.push((side === "a" ? "A: " : "B: ") + String(x));
      }
    }
    return out;
  }

  function appendDiagnostics(host, lines) {
    if (!lines || !lines.length) return;
    const ul = h("ul", { class: "diagnostic-list" });
    for (const line of lines.slice(0, 20)) ul.appendChild(h("li", { text: line }));
    host.appendChild(ul);
  }

  function fillKindSelect(select, result, allText) {
    if (!select) return;
    clear(select);
    select.appendChild(h("option", { value: "all", text: allText || "全部类型" }));
    const counts = (result && result.summary && result.summary.counts) || {};
    const kinds = Object.keys(counts).filter(function (k) { return counts[k] > 0; });
    if (!kinds.length) {
      const seen = new Set();
      for (const c of (result && result.changes) || []) {
        if (!seen.has(c.kind)) { seen.add(c.kind); kinds.push(c.kind); }
      }
    }
    kinds.sort(function (a, b) {
      const ia = DIFF_KIND_ORDER.indexOf(a), ib = DIFF_KIND_ORDER.indexOf(b);
      return ((ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib)) || a.localeCompare(b);
    });
    for (const k of kinds) {
      select.appendChild(h("option", { value: k, text: diffKindLabel(k) + "（" + (counts[k] || 0) + "）" }));
    }
  }

  function fillTopSelect(select, result) {
    if (!select) return;
    clear(select);
    select.appendChild(h("option", { value: "all", text: "全部顶层" }));
    const tops = new Set();
    for (const t of (result && result.tops) || []) if (t && t.top) tops.add(t.top);
    for (const c of (result && result.changes) || []) if (c.top) tops.add(c.top);
    for (const top of Array.from(tops).sort()) {
      select.appendChild(h("option", { value: top, text: top }));
    }
  }

  async function exportConnectionDiff(spec, hintEl) {
    if (hintEl) hintEl.textContent = "正在生成导出文件…";
    try {
      const res = await api("/api/compare-export", spec);
      const blob = new Blob([res.content || ""], { type: res.mime || "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = res.filename || "connection-diff.txt";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      if (hintEl) hintEl.textContent = "已导出 " + link.download + "（" + (res.exported || 0) + " 条）";
      showToast("已导出 " + link.download, "ok");
    } catch (err) {
      if (hintEl) hintEl.textContent = "";
      showToast("导出失败：" + ((err && err.message) ? err.message : "请求失败"), "err");
    }
  }

  /* ---------------- draft diff (inside 查看改动) ---------------- */

  function resetDraftCompare() {
    state.draftDiffSeq += 1;
    state.diffTab = "text";
    state.draftDiff = null;
    state.draftDiffLoading = false;
    state.draftDiffError = null;
    state.draftDiffQuery = "";
    state.draftDiffKind = "all";
    state.draftDiffPage = 0;
    const filter = $("diffConnFilter");
    if (filter) filter.value = "";
  }

  function renderDiffInfo() {
    const info = $("diffInfo");
    if (!info) return;
    if (state.diffTab === "conn") {
      info.textContent = "以下为当前草稿与磁盘源目录的连接关系比较：只比较展开后的端点驱动表达式与 inout 并接组，忽略 cfg 排版、注释、wrapper 命名和层级分组。";
      return;
    }
    const v = state.validation;
    if (!v || !v.ok) {
      info.textContent = "当前草稿有 " + (v ? (v.errors || 0) : 0) + " 个错误，修复后才能保存。以下为文本差异预览（仅预览，不会写入文件）：";
    } else {
      info.textContent = "以下为当前草稿与磁盘 " + state.project.cfg_file + " 的统一差异。可仅保存配置，或保存并生成 RTL 与离线报告（两者会一起更新 out/ 与 HTML 报告）。";
    }
  }

  function updateDraftDiffBadge() {
    const badge = $("diffConnBadge");
    if (!badge) return;
    let text = "";
    let cls = "badge neutral";
    if (state.draftDiffLoading) {
      text = "计算中…";
    } else if (state.draftDiffError) {
      text = "失败";
      cls = "badge err";
    } else if (state.draftDiff) {
      const d = state.draftDiff;
      if (!d.ok) {
        text = "不可比较";
        cls = "badge warn";
      } else if (d.status === "equivalent" || d.status === "unchanged") {
        text = "一致";
        cls = "badge ok";
      } else {
        const n = (d.summary && typeof d.summary.difference_count === "number")
          ? d.summary.difference_count : (d.changes || []).length;
        text = n + " 处";
        cls = "badge warn";
      }
    }
    badge.textContent = text;
    badge.className = cls + (text ? "" : " hidden");
  }

  function renderDraftDiff() {
    updateDraftDiffBadge();
    const summary = $("diffConnSummary");
    const toolbar = $("diffConnToolbar");
    const tableHost = $("diffConnTableHost");
    const empty = $("diffConnEmpty");
    const pager = $("diffConnPager");
    if (!summary || !toolbar || !tableHost || !empty || !pager) return;
    clear(tableHost);
    tableHost.classList.add("hidden");
    empty.classList.add("hidden");
    clear(empty);
    pager.classList.add("hidden");
    toolbar.classList.add("hidden");
    const d = state.draftDiff;
    const canExport = !!(d && d.ok);
    $("btnDiffConnExportCsv").disabled = !canExport;
    $("btnDiffConnExportHtml").disabled = !canExport;
    if (state.draftDiffLoading) {
      summary.textContent = "正在比较当前草稿与磁盘源目录的连接关系…";
      empty.textContent = "计算中…";
      empty.classList.remove("hidden");
      return;
    }
    if (state.draftDiffError) {
      summary.textContent = state.draftDiffError;
      return;
    }
    if (!d) {
      summary.textContent = "";
      return;
    }
    if (!d.ok) {
      summary.textContent = d.message || "当前草稿无法比较连接关系";
      if (d.errors) summary.textContent += "（" + d.errors + " 个错误；请先修复草稿）";
      appendDiagnostics(empty, invalidDiffLines(d));
      empty.classList.remove("hidden");
      return;
    }
    const s = d.summary || {};
    if (d.status === "unchanged" || d.status === "equivalent") {
      summary.textContent = (d.message || "连接关系一致") + "；已比较 " + (s.compared_points || 0) + " 个共用端点 bit。";
      empty.textContent = "连接关系一致，没有驱动或连接端点变化";
      empty.classList.remove("hidden");
      return;
    }
    let text = (d.message || "连接关系有变化") + "；已比较 " + (s.compared_points || 0) + " 个共用端点 bit。";
    if (d.truncated) {
      text += " 仅显示前 " + ((d.changes || []).length) + " 条，共 " + (s.difference_count || 0) + " 条；导出可获取完整结果。";
    }
    summary.textContent = text;
    toolbar.classList.remove("hidden");
    $("diffConnFilter").value = state.draftDiffQuery;
    const kindSel = $("diffConnKind");
    fillKindSelect(kindSel, d, "全部类型");
    const availableKinds = new Set((d.changes || []).map(function (c) { return c.kind; }));
    state.draftDiffKind = (state.draftDiffKind === "all" || availableKinds.has(state.draftDiffKind))
      ? state.draftDiffKind : "all";
    kindSel.value = state.draftDiffKind;
    const rows = filterDiffChanges(d.changes, state.draftDiffQuery, state.draftDiffKind, "all");
    const pg = paginateDiff(rows, state.draftDiffPage);
    state.draftDiffPage = pg.page;
    $("diffConnFilterInfo").textContent = "筛选出 " + rows.length + " / " + ((d.changes || []).length) + " 条变化";
    if (!rows.length) {
      empty.textContent = "没有符合筛选条件的连接变化";
      empty.classList.remove("hidden");
      return;
    }
    tableHost.classList.remove("hidden");
    tableHost.appendChild(buildDiffTable(pg.slice));
    if (pg.pages > 1) {
      pager.classList.remove("hidden");
      $("diffConnPageInfo").textContent = "第 " + (pg.page + 1) + " / " + pg.pages + " 页";
      $("btnDiffConnPrev").disabled = pg.page <= 0;
      $("btnDiffConnNext").disabled = pg.page >= pg.pages - 1;
    }
  }

  function renderDiffTabs() {
    const textTab = $("diffTabText");
    const connTab = $("diffTabConn");
    if (!textTab || !connTab) return;
    const isText = state.diffTab !== "conn";
    textTab.classList.toggle("active", isText);
    textTab.setAttribute("aria-selected", isText ? "true" : "false");
    connTab.classList.toggle("active", !isText);
    connTab.setAttribute("aria-selected", !isText ? "true" : "false");
    const textPane = $("diffTextPane");
    const connPane = $("diffConnPane");
    if (textPane) textPane.classList.toggle("hidden", !isText);
    if (connPane) connPane.classList.toggle("hidden", isText);
    renderDiffInfo();
    if (!isText) renderDraftDiff();
    else updateDraftDiffBadge();
  }

  function setDiffTab(tab) {
    state.diffTab = tab === "conn" ? "conn" : "text";
    renderDiffTabs();
  }

  async function loadDraftDiff() {
    const seq = ++state.draftDiffSeq;
    const rev = state.revision;
    state.draftDiff = null;
    state.draftDiffLoading = true;
    state.draftDiffError = null;
    renderDraftDiff();
    try {
      const res = await api("/api/compare-draft", { draft: snapshotDraft() });
      if (seq !== state.draftDiffSeq || rev !== state.revision) return null;
      state.draftDiffLoading = false;
      state.draftDiff = res;
      renderDraftDiff();
      return res;
    } catch (err) {
      if (seq !== state.draftDiffSeq || rev !== state.revision) return null;
      state.draftDiffLoading = false;
      state.draftDiffError = "连接关系比较失败：" + ((err && err.message) ? err.message : "请求失败");
      renderDraftDiff();
      return null;
    }
  }

  /* ---------------- two-directory compare page ---------------- */

  function resetDirCompareFilters() {
    state.compareQuery = "";
    state.compareKind = "all";
    state.compareTop = "all";
    state.comparePage = 0;
    const f = $("compareFilter");
    if (f) f.value = "";
  }

  function renderDirCompare() {
    const badge = $("compareBadge");
    const summary = $("compareSummary");
    const paths = $("comparePaths");
    const toolbar = $("compareToolbar");
    const tableHost = $("compareTableHost");
    const empty = $("compareEmpty");
    const pager = $("comparePager");
    if (!badge || !summary || !paths || !toolbar || !tableHost || !empty || !pager) return;
    clear(tableHost);
    tableHost.classList.add("hidden");
    pager.classList.add("hidden");
    toolbar.classList.add("hidden");
    empty.classList.add("hidden");
    clear(empty);
    $("btnCompareExportCsv").disabled = true;
    $("btnCompareExportHtml").disabled = true;
    const setBadge = function (text, cls) {
      badge.textContent = text;
      badge.className = "badge " + cls;
    };
    if (state.compareLoading) {
      setBadge("计算中…", "neutral");
      summary.textContent = "正在比较两个工程目录的连接关系…";
      paths.textContent = "";
      empty.textContent = "计算中…";
      empty.classList.remove("hidden");
      return;
    }
    if (state.compareError) {
      setBadge("失败", "err");
      summary.textContent = state.compareError;
      paths.textContent = "";
      return;
    }
    const d = state.compareResult;
    if (!d) {
      setBadge("未比较", "neutral");
      summary.textContent = "选择两个工程目录后点击“比较两个目录”。";
      paths.textContent = "";
      return;
    }
    if (!d.ok) {
      setBadge("不可比较", "warn");
      summary.textContent = d.message || "工程校验未通过，无法比较连接关系";
      paths.textContent = "";
      const lines = invalidDiffLines(d);
      if (lines.length) {
        appendDiagnostics(empty, lines);
        empty.classList.remove("hidden");
      }
      return;
    }
    $("btnCompareExportCsv").disabled = false;
    $("btnCompareExportHtml").disabled = false;
    paths.textContent = "目录 A（旧 / 源）：" + (d.dir_a || "") + "\n目录 B（新 / 目标）：" + (d.dir_b || "");
    const s = d.summary || {};
    if (d.status === "equivalent") {
      setBadge("一致", "ok");
      summary.textContent = (d.message || "两个目录连接关系一致") + "；已比较 " + (s.compared_points || 0)
        + " 个共用端点 bit、" + (s.compared_instances || 0) + " 个 IP 实例。";
      empty.textContent = "连接关系一致，没有驱动或连接端点变化";
      empty.classList.remove("hidden");
      return;
    }
    setBadge((s.difference_count || 0) + " 处", "warn");
    let text = (d.message || "两个目录有连接关系变化") + "；已比较 " + (s.compared_points || 0)
      + " 个共用端点 bit、" + (s.compared_instances || 0) + " 个 IP 实例。";
    if (d.truncated) {
      text += " 当前页仅返回前 " + ((d.changes || []).length) + " 条，共 " + (s.difference_count || 0)
        + " 条；导出可获取完整结果。";
    }
    summary.textContent = text;
    toolbar.classList.remove("hidden");
    $("compareFilter").value = state.compareQuery;
    fillKindSelect($("compareKind"), d, "全部类型");
    const availableKinds = new Set((d.changes || []).map(function (c) { return c.kind; }));
    state.compareKind = (state.compareKind === "all" || availableKinds.has(state.compareKind))
      ? state.compareKind : "all";
    $("compareKind").value = state.compareKind;
    fillTopSelect($("compareTop"), d);
    const tops = new Set();
    for (const t of d.tops || []) if (t && t.top) tops.add(t.top);
    for (const c of d.changes || []) if (c.top) tops.add(c.top);
    state.compareTop = (state.compareTop === "all" || tops.has(state.compareTop))
      ? state.compareTop : "all";
    $("compareTop").value = state.compareTop;
    const rows = filterDiffChanges(d.changes, state.compareQuery, state.compareKind, state.compareTop);
    const pg = paginateDiff(rows, state.comparePage);
    state.comparePage = pg.page;
    $("compareFilterInfo").textContent = "筛选出 " + rows.length + " / " + ((d.changes || []).length) + " 条变化";
    if (!rows.length) {
      empty.textContent = "没有符合筛选条件的连接变化";
      empty.classList.remove("hidden");
      return;
    }
    tableHost.classList.remove("hidden");
    tableHost.appendChild(buildDiffTable(pg.slice));
    if (pg.pages > 1) {
      pager.classList.remove("hidden");
      $("comparePageInfo").textContent = "第 " + (pg.page + 1) + " / " + pg.pages + " 页";
      $("btnComparePrev").disabled = pg.page <= 0;
      $("btnCompareNext").disabled = pg.page >= pg.pages - 1;
    }
  }

  async function runDirCompare() {
    if (state.saving || state.building) return null;
    const inputA = $("compareDirA").value.trim();
    const inputB = $("compareDirB").value.trim();
    if (!inputB) {
      state.compareLoading = false;
      state.compareResult = null;
      state.compareInputs = null;
      state.compareError = "请输入要比较的目录 B（旧版本或另一个工程目录）。";
      renderDirCompare();
      showToast(state.compareError, "warn");
      return null;
    }
    const seq = ++state.compareSeq;
    state.compareLoading = true;
    state.compareResult = null;
    state.compareError = null;
    state.compareInputs = { a: inputA, b: inputB };
    resetDirCompareFilters();
    renderDirCompare();
    try {
      const res = await api("/api/compare-folder", { dir_a: inputA, dir_b: inputB });
      if (seq !== state.compareSeq) return null;
      state.compareLoading = false;
      state.compareResult = res;
      renderDirCompare();
      return res;
    } catch (err) {
      if (seq !== state.compareSeq) return null;
      state.compareLoading = false;
      state.compareError = "连接关系比较失败：" + ((err && err.message) ? err.message : "请求失败");
      renderDirCompare();
      return null;
    }
  }

  function showDiffDialog(v) {
    const canSave = !!(v && v.ok && v.changed && v.draft_digest);
    state.previewDigest = canSave ? v.draft_digest : null;
    state.previewRevision = state.revision;
    resetDraftCompare();
    $("diffTitle").textContent = "本次改动预览";
    $("diffText").textContent = v.diff || "没有文本差异";
    renderDiffTabs();
    syncDiffButtons();
    openDialog($("diffDialog"));
    loadDraftDiff();
  }

  async function previewChanges() {
    if (state.saving || state.building || state.flowPending) return;
    if (state.diskChanged) { showToast("配置文件已在磁盘上被外部修改，请刷新页面后重试。", "err"); return; }
    state.flowPending = true;
    renderHeader();
    try {
      const v = await validateNow({ includeDiff: true });
      if (!v) { showToast("结构校验请求失败，无法生成差异。", "err"); return; }
      if (!v.changed) { showToast("草稿与磁盘配置一致，没有需要保存的改动。", "ok"); return; }
      showDiffDialog(v);
    } finally {
      if (state.flowPending) { state.flowPending = false; renderHeader(); }
    }
  }

  async function primaryFlow() {
    if (state.saving || state.building || state.flowPending) return;
    if (state.diskChanged) {
      showToast("配置文件已在磁盘上被外部修改，请刷新页面后重试。", "err");
      showBanner("配置文件已在磁盘上被外部修改；保存与生成 RTL 与报告将被拒绝。请刷新页面重新加载工作台。", "err", "disk");
      return;
    }
    state.flowPending = true;
    renderHeader();
    let goBuild = false;
    try {
      const v = await validateNow({ includeDiff: true });
      if (!v) { showToast("结构校验请求失败，无法继续。", "err"); return; }
      if (!v.ok) {
        showToast("结构校验未通过：请先修复 " + (v.errors || 0) + " 个错误。", "err");
        switchView("project");
        const target = $("diagHost") || $("statusDetail");
        if (target) target.scrollIntoView({ block: "start" });
        return;
      }
      if (v.changed) { showDiffDialog(v); return; }
      goBuild = true;
    } finally {
      if (state.flowPending) { state.flowPending = false; renderHeader(); }
    }
    if (goBuild) await runBuild();
  }

  async function confirmSave(mode) {
    if (!state.previewDigest || state.saving || state.building) return;
    if (state.previewRevision === null || state.previewRevision !== state.revision) {
      state.previewDigest = null;
      state.previewRevision = null;
      closeDialog($("diffDialog"));
      showToast("草稿在确认前发生了变化，本次保存已拒绝；请重新查看改动后再确认。", "warn");
      return;
    }
    const v = state.validation;
    if (!v || !v.ok || !v.changed) {
      state.previewDigest = null;
      state.previewRevision = null;
      closeDialog($("diffDialog"));
      showToast("草稿当前不满足保存条件，请修复错误后重新查看改动。", "warn");
      return;
    }
    if (state.validateTimer) { clearTimeout(state.validateTimer); state.validateTimer = null; }
    state.saving = true;
    setDiffBusy(true);
    renderHeader();
    try {
      const res = await api("/api/save", { draft: snapshotDraft(), draft_digest: state.previewDigest });
      if (res.validation) applyValidation(res.validation);
      state.dirty = false;
      if (res.report_status) state.reportStatus = res.report_status;
      state.savedDraft = snapshotDraft();
      state.changes = { rows: new Set(), naming: false, count: 0 };
      state.diskChanged = false;
      state.lastValidatedRaw = JSON.stringify(snapshotDraft());
      state.saving = false;
      setDiffBusy(false);
      state.previewDigest = null;
      state.previewRevision = null;
      closeDialog($("diffDialog"));
      setOpenReportHint("", false);
      syncDiskBanner(state.validation);
      renderAfterValidation();
      if (res.saved) { if (mode !== "build") showToast(res.message || ("已保存 " + state.project.cfg_file), "ok", 4500); }
      else if (mode !== "build") showToast(res.message || "配置没有变化", "warn");
      if (mode === "build") await runBuild();
    } catch (err) {
      state.saving = false;
      const data = err.data || {};
      if (data.validation) applyValidation(data.validation);
      if (data.stale) {
        state.previewDigest = null;
        state.previewRevision = null;
        setDiffBusy(false);
        closeDialog($("diffDialog"));
        renderAfterValidation();
        showToast("草稿摘要已变化，保存被拒绝；请重新查看改动并确认。", "warn");
        return;
      }
      if (data.conflict) {
        state.diskChanged = true;
        state.previewDigest = null;
        state.previewRevision = null;
        setDiffBusy(false);
        closeDialog($("diffDialog"));
        renderAfterValidation();
        showBanner("保存失败：" + err.message, "err", "disk");
        showToast("保存失败：" + err.message, "err");
        return;
      }
      if (data.validation) {
        renderAfterValidation();
        $("diffInfo").textContent = "保存失败：草稿未通过结构校验，请修复错误后重新查看改动。";
        setDiffBusy(false);
        showToast("保存失败：" + err.message, "err");
        return;
      }
      setDiffBusy(false);
      $("diffInfo").textContent = "保存失败：" + err.message;
      renderHeader();
      showToast("保存失败：" + err.message, "err");
    }
  }

  function renderBuildResult(res) {
    const body = $("buildBody");
    if (!body) return;
    clear(body);
    const ok = !!res.ok;
    $("buildTitle").textContent = ok ? "RTL 与报告生成成功" : "RTL 与报告生成失败";
    body.appendChild(h("div", { class: "build-summary" },
      h("span", { class: "pill " + (ok ? "ok" : "err"), text: ok ? "生成成功" : "生成失败" }),
      ok && res.files ? h("span", { class: "hint", text: "文件 " + (res.files.generated || 0) + " 个（变更 " + (res.files.changed || 0) + " / 未变 " + (res.files.unchanged || 0) + "）" }) : null,
      ok && res.diagnostics ? h("span", { class: "hint", text: "错误 " + res.diagnostics.error + " / 警告 " + res.diagnostics.warning }) : null
    ));
    if (ok) {
      const dl = h("dl", { class: "build-paths" });
      const addPath = function (k, val) {
        dl.appendChild(h("dt", { text: k }));
        dl.appendChild(h("dd", null, h("code", { text: val || "" })));
      };
      addPath("输出目录", res.out_dir);
      addPath("报告入口", res.report);
      addPath("filelist", res.filelist);
      addPath("语义基线", res.baseline);
      body.appendChild(dl);
      body.appendChild(h("p", { class: "build-note", text: "RTL、filelist、语义基线与离线报告已生成或保持最新（未变化的文件不会重复写入）。可点击“打开报告”用系统默认浏览器离线查看 out/report.html。" }));
    } else if (res.error) {
      body.appendChild(h("p", { class: "build-note", text: res.error }));
    }
    const note = h("p", { id: "buildOpenNote", class: "build-open-note hidden" });
    body.appendChild(note);
    if (res.log) body.appendChild(h("pre", { class: "build-log", text: res.log }));
    const openBtn = $("btnBuildOpenReport");
    if (openBtn) {
      openBtn.classList.toggle("hidden", !ok);
      openBtn.disabled = !ok;
    }
    openDialog($("buildDialog"));
  }

  async function runBuild() {
    if (state.building) return;
    if (state.validateTimer) { clearTimeout(state.validateTimer); state.validateTimer = null; }
    state.building = true;
    state.validating = false;
    setBusyInert(true);
    renderHeader();
    renderNav();
    renderProjectStatus();
    refreshStatusCells();
    showToast("正在同时生成 RTL 与离线 HTML 报告…", "warn", 2200);
    try {
      const res = await api("/api/build", {});
      state.building = false;
      setBusyInert(false);
      if (res.report_status) state.reportStatus = res.report_status;
      renderHeader();
      renderNav();
      renderProjectStatus();
      refreshStatusCells();
      renderBuildResult(res);
    } catch (err) {
      state.building = false;
      setBusyInert(false);
      const data = (err.data && typeof err.data === "object") ? err.data : {};
      if (data.conflict) {
        state.diskChanged = true;
        showBanner("配置文件已在磁盘上被外部修改；保存与生成 RTL 与报告将被拒绝。请刷新页面重新加载工作台。", "err", "disk");
      }
      if (data.report_status) state.reportStatus = data.report_status;
      renderHeader();
      renderNav();
      renderProjectStatus();
      refreshStatusCells();
      renderBuildResult(Object.assign({ ok: false, error: err.message }, data));
    }
  }

  async function requestOpenReport(noteEl) {
    try {
      const res = await api("/api/open-report", {});
      const msg = (res.message || "") + "：" + (res.path || "");
      if (noteEl) {
        noteEl.textContent = msg;
        noteEl.className = "build-open-note " + (res.opened ? "ok" : "");
      }
      if (state.currentView === "project") setOpenReportHint(msg, false);
      showToast(res.opened ? "已用系统默认浏览器打开报告" : "未检测到可用浏览器，请手动打开报告路径", res.opened ? "ok" : "warn", 4500);
      return res;
    } catch (err) {
      const msg = "打开报告失败：" + err.message;
      if (noteEl) {
        noteEl.textContent = msg;
        noteEl.className = "build-open-note err";
      }
      if (state.currentView === "project") setOpenReportHint(msg, true);
      showToast(msg, "err");
      return null;
    }
  }

  /* ---------------- project hierarchy dialogs ---------------- */
  function instSuggestion(target) {
    const base = String(target || "").split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
    const clean = base.replace(/[^A-Za-z0-9_$]/g, "_");
    return "u_" + (clean || "inst");
  }

  function moduleSuggestion(file) {
    const base = String(file || "").split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
    return base.replace(/[^A-Za-z0-9_$]/g, "_") || "";
  }

  function walkHierarchy(node, cb, parentPath) {
    if (!node) return;
    cb(node, parentPath === undefined ? null : parentPath);
    const kids = node.children || [];
    for (const c of kids) walkHierarchy(c, cb, node.path);
  }

  function hierarchyParentNodes() {
    const out = [];
    const root = state.hierarchy;
    if (!root) return out;
    walkHierarchy(root, function (node) {
      if (node.path === "" || !node.is_leaf) {
        const label = node.path === ""
          ? ("顶层根 · " + node.module)
          : ("层级 " + node.path + "（" + node.module + "）");
        out.push({ path: node.path, label: label, node: node });
      }
    });
    return out;
  }

  function fillParentSelect(selId, defaultPath) {
    const sel = $(selId);
    clear(sel);
    const nodes = hierarchyParentNodes();
    nodes.forEach(function (n) { sel.appendChild(h("option", { value: n.path, text: n.label })); });
    const want = defaultPath === undefined ? (state.selectedNodePath || "") : defaultPath;
    if (nodes.some(function (n) { return n.path === want; })) sel.value = want;
    else sel.value = "";
  }

  function renderAddInstanceParents() {
    fillParentSelect("addInstParent", state.selectedNodePath || "");
    const sel = $("addInstParent");
    if (sel.value && !hierarchyParentNodes().some(function (n) { return n.path === sel.value; })) {
      sel.value = "";
    }
  }

  function renderAddInstanceInfo() {
    const file = $("addInstFile").value;
    const mod = $("addInstModule").value.trim();
    const parent = $("addInstParent").value || "顶层根";
    if (file && (! $("addInstName").value.trim() || $("addInstName").value === state.addInstAutoName)) {
      state.addInstAutoName = "";
    }
    const portsHint = mod
      ? ("新 IP 实例：" + mod + "（来自 " + file + "）。添加后可在连接总表/模块工作台编辑连接；端口未连接只产生 warning，不影响保存与构建。")
      : "请选择 rtl.f 中的 RTL 文件并填写该文件内定义的 IP module 名。";
    $("addInstInfo").textContent = "父层级：" + parent + "。" + portsHint;
    const nameInput = $("addInstName");
    if (mod && (!nameInput.value.trim() || nameInput.value === state.addInstAutoName)) {
      state.addInstAutoName = instSuggestion(mod);
      nameInput.value = state.addInstAutoName;
    }
  }

  function populateAddInstanceFiles() {
    const avail = state.availableModules || { rtl_files: [] };
    const files = avail.rtl_files || [];
    const sel = $("addInstFile");
    clear(sel);
    if (!files.length) {
      sel.appendChild(h("option", { value: "", text: "rtl.f 中没有可用 RTL 文件" }));
      $("addInstInfo").textContent = "rtl.f 缺失或为空；请提供有效的 rtl.f。";
      return;
    }
    files.forEach(function (f) { sel.appendChild(h("option", { value: f, text: f })); });
    $("addInstModule").value = moduleSuggestion(files[0]);
    $("addInstName").value = "";
    state.addInstAutoName = "";
    renderAddInstanceInfo();
  }

  async function openAddInstanceDialog() {
    const p = state.project;
    if (!p) return;
    $("addInstError").classList.add("hidden");
    $("addInstError").textContent = "";
    $("addInstName").value = "";
    $("addInstParams").value = "";
    state.addInstAutoName = "";
    try {
      state.availableModules = await api("/api/modules");
    } catch (err) {
      showToast("读取 RTL 文件清单失败：" + err.message, "err");
      return;
    }
    renderAddInstanceParents();
    populateAddInstanceFiles();
    openDialog($("addInstanceDialog"));
    $("addInstName").focus();
  }

  async function submitAddInstance() {
    const btn = $("btnConfirmAddInstance");
    if (btn.disabled) return;
    const parent = $("addInstParent").value;
    const name = $("addInstName").value.trim();
    const file = $("addInstFile").value;
    const module = $("addInstModule").value.trim();
    const params = $("addInstParams").value.trim();
    const errEl = $("addInstError");
    errEl.classList.add("hidden");
    if (!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(name)) {
      errEl.textContent = "实例名必须是合法标识符（字母/下划线开头，仅字母数字下划线 $）";
      errEl.classList.remove("hidden");
      $("addInstName").focus();
      return;
    }
    if (!file || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(module)) {
      errEl.textContent = "请选择 RTL 文件并填写合法的 IP 模块名";
      errEl.classList.remove("hidden");
      return;
    }
    btn.disabled = true;
    btn.textContent = "添加中…";
    try {
      const body = { parent: parent, name: name, module: module, file: file };
      if (params) body.params = params;
      const res = await api("/api/add-instance", body);
      closeDialog($("addInstanceDialog"));
      const nextHash = res.hash || ("#m=" + encodeURIComponent(name));
      if (window.location.hash !== nextHash) window.location.hash = nextHash;
      window.location.reload();
    } catch (err) {
      errEl.textContent = "添加失败：" + err.message;
      errEl.classList.remove("hidden");
      showToast("添加 IP 实例失败：" + err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "添加";
    }
  }

  function findHierarchyNode(path) {
    let found = null;
    walkHierarchy(state.hierarchy, function (node) {
      if (node.path === path) found = node;
    });
    return found;
  }

  function renderLayerChildren() {
    const parentPath = $("addLayerParent").value || "";
    const box = $("addLayerChildren");
    clear(box);
    const parent = findHierarchyNode(parentPath);
    if (!parent || !(parent.children || []).length) {
      box.appendChild(h("div", { class: "hint", text: "该层级下没有可封装的直接子节点" }));
      $("addLayerInfo").textContent = "请选择包含直接子节点的父层级。";
      return;
    }
    parent.children.forEach(function (child) {
      const id = "layerChild_" + child.path.replace(/[^A-Za-z0-9_]/g, "_");
      const cb = h("input", { type: "checkbox", id: id, value: child.name });
      const label = h("label", { class: "layer-child", for: id }, cb, h("span", {
        text: child.name + " · " + (child.is_leaf ? "IP 模块 " + child.module : "Hierarchy 层级")
      }));
      box.appendChild(label);
    });
    $("addLayerInfo").textContent = "父层级 " + (parentPath || "顶层根") + " 下有 " + parent.children.length + " 个直接子节点。";
  }

  function openAddLayerDialog() {
    $("addLayerError").classList.add("hidden");
    $("addLayerError").textContent = "";
    $("addLayerName").value = "";
    const selected = findHierarchyNode(state.selectedNodePath || "");
    let defaultParent = "";
    if (selected) {
      if (selected.path === "" || !selected.is_leaf) defaultParent = selected.path;
      else {
        const idx = selected.path.lastIndexOf(".");
        defaultParent = idx >= 0 ? selected.path.slice(0, idx) : "";
      }
    }
    fillParentSelect("addLayerParent", defaultParent);
    renderLayerChildren();
    openDialog($("addLayerDialog"));
    $("addLayerName").focus();
  }

  async function submitAddLayer() {
    const btn = $("btnConfirmAddLayer");
    if (btn.disabled) return;
    const parent = $("addLayerParent").value || "";
    const name = $("addLayerName").value.trim();
    const children = Array.from(document.querySelectorAll("#addLayerChildren input[type=checkbox]:checked")).map(function (x) { return x.value; });
    const errEl = $("addLayerError");
    errEl.classList.add("hidden");
    if (!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(name)) {
      errEl.textContent = "新层级名必须是合法标识符";
      errEl.classList.remove("hidden");
      $("addLayerName").focus();
      return;
    }
    if (!children.length) {
      errEl.textContent = "请至少选择一个直接子节点";
      errEl.classList.remove("hidden");
      return;
    }
    btn.disabled = true;
    btn.textContent = "封装中…";
    try {
      await api("/api/hierarchy-op", { op: "encapsulate", parent: parent, name: name, children: children });
      closeDialog($("addLayerDialog"));
      const nextHash = "#m=" + encodeURIComponent(parent ? (parent + "." + name) : name);
      if (window.location.hash !== nextHash) window.location.hash = nextHash;
      window.location.reload();
    } catch (err) {
      errEl.textContent = "封装失败：" + err.message;
      errEl.classList.remove("hidden");
      showToast("封装层级失败：" + err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "封装为层级";
    }
  }

  async function doUnwrapNode() {
    const path = state.selectedNodePath || "";
    if (!path) return;
    if (!window.confirm("展开层级 " + path + "？内部 IP 实例和连接逻辑会保留。")) return;
    try {
      await api("/api/hierarchy-op", { op: "unwrap", path: path });
      window.location.hash = "#m=";
      window.location.reload();
    } catch (err) {
      showToast("展开层级失败：" + err.message, "err");
    }
  }

  async function doDeleteNode() {
    const path = state.selectedNodePath || "";
    if (!path) return;
    if (!window.confirm("删除实例/子树 " + path + " 及其连接？此操作会实际写入项目文件（自动备份）。")) return;
    try {
      const res = await api("/api/hierarchy-op", { op: "delete", paths: [path] });
      if (res.deleted && res.deleted.length) showToast(res.message || "已删除", "ok");
      window.location.hash = "#m=";
      window.location.reload();
    } catch (err) {
      showToast("删除失败：" + err.message, "err");
    }
  }

  async function changeTop() {
    const top = $("topSelect").value;
    if (!top) return;
    try {
      await api("/api/open-module", { cfg: top });
      window.location.hash = "#m=";
      window.location.reload();
    } catch (err) {
      showToast("切换顶层失败：" + err.message, "err");
    }
  }

  /* ---------------- event wiring ---------------- */

  function moduleFilterChanged() {
    if (state.relationOpen) closeRelationPreview();
    state.modulePage = 0;
    renderModuleWorkspace();
  }

  function bindEvents() {
    initSidebarResize();
    const topbarEl = $("topbar");
    if (topbarEl && window.ResizeObserver) {
      try { new ResizeObserver(updateTopbarHeight).observe(topbarEl); } catch (e) { /* ignore */ }
    }
    updateTopbarHeight();
    for (const link of document.querySelectorAll(".nav-link")) {
      link.addEventListener("click", function () { switchView(link.getAttribute("data-view")); });
    }
    $("hierFilter").addEventListener("input", function () {
      state.hierQuery = $("hierFilter").value;
      renderHierarchyTree({ resetScroll: true });
    });
    $("btnAddInstance").addEventListener("click", openAddInstanceDialog);
    $("btnAddLayer").addEventListener("click", openAddLayerDialog);
    $("btnUnwrapNode").addEventListener("click", doUnwrapNode);
    $("btnDeleteNode").addEventListener("click", doDeleteNode);
    $("topSelect").addEventListener("change", changeTop);
    $("addInstParent").addEventListener("change", renderAddInstanceInfo);
    $("addInstFile").addEventListener("change", function () {
      $("addInstModule").value = moduleSuggestion($("addInstFile").value);
      $("addInstName").value = "";
      state.addInstAutoName = "";
      renderAddInstanceInfo();
    });
    $("addInstModule").addEventListener("input", function () {
      $("addInstName").value = "";
      state.addInstAutoName = "";
      renderAddInstanceInfo();
    });
    $("addInstName").addEventListener("input", function () {
      if ($("addInstName").value !== state.addInstAutoName) state.addInstAutoName = "";
    });
    $("btnConfirmAddInstance").addEventListener("click", submitAddInstance);
    $("addLayerParent").addEventListener("change", renderLayerChildren);
    $("btnConfirmAddLayer").addEventListener("click", submitAddLayer);
    $("moduleSearch").addEventListener("input", renderModuleSearch);
    $("moduleSearch").addEventListener("focus", function () {
      if ($("moduleSearch").value.trim()) renderModuleSearch();
    });
    $("moduleSearch").addEventListener("keydown", function (ev) {
      if (ev.isComposing) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        if (!moduleSearchResults.length) renderModuleSearch();
        moveModuleSearch(1);
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        moveModuleSearch(-1);
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        if (!moduleSearchResults.length) renderModuleSearch();
        if (moduleSearchResults.length && moduleSearchActive >= 0) chooseModuleSearch(moduleSearchActive);
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        $("moduleSearch").value = "";
        hideModuleSearch();
      }
    });
    document.addEventListener("click", function (ev) {
      const box = $("moduleSearchBox");
      if (box && !box.contains(ev.target)) hideModuleSearch();
      const sbar = $("signalBar");
      if (sbar && !sbar.contains(ev.target)) {
        const sbox = $("signalResults");
        if (sbox) sbox.classList.add("hidden");
      }
    });

    $("signalSearch").addEventListener("input", function () {
      state.signalQuery = $("signalSearch").value;
      state.signalActive = 0;
      renderSignalResults();
    });
    $("signalSearch").addEventListener("focus", function () {
      if (state.signalQuery.trim()) renderSignalResults();
    });
    $("signalSearch").addEventListener("keydown", function (ev) {
      if (ev.isComposing) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        if (!state.signalResults.length && state.signalQuery.trim()) renderSignalResults();
        moveSignalActive(1);
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        if (!state.signalResults.length && state.signalQuery.trim()) renderSignalResults();
        moveSignalActive(-1);
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        if (state.signalResults.length && state.signalActive >= 0) {
          insertSignalRef(state.signalResults[state.signalActive].ref);
        }
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        if ($("signalSearch").value.trim() || state.signalResults.length) {
          resetSignalSearch();
        } else {
          focusActiveTextarea();
        }
      }
    });
    $("signalSearch").addEventListener("blur", function (ev) {
      if (!state.activeTarget) return;
      const rt = ev.relatedTarget;
      const bar = $("signalBar");
      if (rt && bar && bar.contains(rt)) return;
      if (rt && rt.classList && rt.classList.contains("expr-input")) return;
      clearActiveTarget();
    });

    $("btnCloseRelation").addEventListener("click", closeRelationPreview);
    $("btnCloseRelationFoot").addEventListener("click", closeRelationPreview);
    $("relationDialog").addEventListener("close", function () {
      if (state.relationOpen || state.selectedOutputRef) {
        state.relationOpen = false;
        state.selectedOutputRef = null;
        updateRelationSelection();
      }
    });

    $("btnDiff").addEventListener("click", previewChanges);
    $("diffTabText").addEventListener("click", function () { setDiffTab("text"); });
    $("diffTabConn").addEventListener("click", function () { setDiffTab("conn"); });
    $("diffConnFilter").addEventListener("input", function () {
      state.draftDiffQuery = this.value;
      state.draftDiffPage = 0;
      renderDraftDiff();
    });
    $("diffConnKind").addEventListener("change", function () {
      state.draftDiffKind = this.value || "all";
      state.draftDiffPage = 0;
      renderDraftDiff();
    });
    $("btnDiffConnPrev").addEventListener("click", function () { state.draftDiffPage -= 1; renderDraftDiff(); });
    $("btnDiffConnNext").addEventListener("click", function () { state.draftDiffPage += 1; renderDraftDiff(); });
    $("btnDiffConnExportCsv").addEventListener("click", function () {
      if (!state.draftDiff || !state.draftDiff.ok) return;
      exportConnectionDiff({ scope: "draft", format: "csv", draft: snapshotDraft() }, $("diffConnExportInfo"));
    });
    $("btnDiffConnExportHtml").addEventListener("click", function () {
      if (!state.draftDiff || !state.draftDiff.ok) return;
      exportConnectionDiff({ scope: "draft", format: "html", draft: snapshotDraft() }, $("diffConnExportInfo"));
    });
    $("btnCompareDirs").addEventListener("click", runDirCompare);
    $("btnComparePrev").addEventListener("click", function () { state.comparePage -= 1; renderDirCompare(); });
    $("btnCompareNext").addEventListener("click", function () { state.comparePage += 1; renderDirCompare(); });
    $("compareFilter").addEventListener("input", function () {
      state.compareQuery = this.value;
      state.comparePage = 0;
      renderDirCompare();
    });
    $("compareKind").addEventListener("change", function () {
      state.compareKind = this.value || "all";
      state.comparePage = 0;
      renderDirCompare();
    });
    $("compareTop").addEventListener("change", function () {
      state.compareTop = this.value || "all";
      state.comparePage = 0;
      renderDirCompare();
    });
    $("btnCompareExportCsv").addEventListener("click", function () {
      if (!state.compareInputs || !state.compareResult || !state.compareResult.ok) return;
      exportConnectionDiff({ scope: "folder", format: "csv", dir_a: state.compareInputs.a, dir_b: state.compareInputs.b }, null);
    });
    $("btnCompareExportHtml").addEventListener("click", function () {
      if (!state.compareInputs || !state.compareResult || !state.compareResult.ok) return;
      exportConnectionDiff({ scope: "folder", format: "html", dir_a: state.compareInputs.a, dir_b: state.compareInputs.b }, null);
    });
    $("btnPrimary").addEventListener("click", primaryFlow);
    $("btnSaveOnly").addEventListener("click", function () { confirmSave("save"); });
    $("btnSaveBuild").addEventListener("click", function () { confirmSave("build"); });
    $("btnDiscard").addEventListener("click", function () {
      if (state.saving || state.building || state.flowPending) return;
      openDialog($("discardDialog"));
    });
    $("btnConfirmDiscard").addEventListener("click", function () {
      closeDialog($("discardDialog"));
      window.location.reload();
    });
    $("validationPill").addEventListener("click", function () {
      if (state.saving || state.building) return;
      switchView("project");
      const target = (state.validation && state.validation.errors > 0) ? ($("diagHost") || $("statusDetail")) : $("statusDetail");
      if (target) target.scrollIntoView({ block: "start" });
    });

    $("btnAddConn").addEventListener("click", addBlankConnection);
    $("connFilter").addEventListener("input", function () { state.connQuery = $("connFilter").value; state.connPage = 0; renderConnTable(); });
    $("btnConnPrev").addEventListener("click", function () { if (state.connPage > 0) { state.connPage -= 1; renderConnTable(); } });
    $("btnConnNext").addEventListener("click", function () { state.connPage += 1; renderConnTable(); });

    $("moduleFilter").addEventListener("input", function () {
      state.moduleQuery = $("moduleFilter").value;
      moduleFilterChanged();
    });
    $("moduleDir").addEventListener("change", function () {
      state.moduleDir = $("moduleDir").value;
      moduleFilterChanged();
    });
    $("btnModulePrev").addEventListener("click", function () {
      if (state.modulePage > 0) {
        if (state.relationOpen) closeRelationPreview();
        state.modulePage -= 1;
        renderModuleWorkspace();
      }
    });
    $("btnModuleNext").addEventListener("click", function () {
      if (state.relationOpen) closeRelationPreview();
      state.modulePage += 1;
      renderModuleWorkspace();
    });

    $("btnAddTopPort").addEventListener("click", addTopPort);
    $("btnAddWire").addEventListener("click", addWire);
    $("namingSelect").addEventListener("change", function () {
      if (state.saving || state.building) return;
      state.draft.naming = $("namingSelect").value;
      markChanged();
    });

    $("btnOpenReport").addEventListener("click", function () { requestOpenReport(null); });
    $("btnBuildOpenReport").addEventListener("click", function () { requestOpenReport($("buildOpenNote")); });
    $("btnSideOpenReport").addEventListener("click", function () { requestOpenReport(null); });
    $("reportState").addEventListener("click", function () {
      const rs = state.reportStatus || REPORT_DEFAULT;
      if (rs.report_exists) {
        if (!state.saving && !state.building) requestOpenReport(null);
        return;
      }
      switchView("project");
      const target = $("statusDetail");
      if (target) target.scrollIntoView({ block: "start" });
    });
    $("btnModuleBack").addEventListener("click", function () { goHistory(-1); });
    $("btnModuleForward").addEventListener("click", function () { goHistory(1); });

    for (const el of document.querySelectorAll("[data-close]")) {
      el.addEventListener("click", function (ev) {
        const id = el.getAttribute("data-close");
        if (id === "diffDialog" && (state.saving || state.building)) return;
        ev.preventDefault();
        closeDialog($(id));
      });
    }
    for (const dlg of document.querySelectorAll("dialog.modal")) {
      dlg.addEventListener("click", function (ev) {
        if (ev.target !== dlg) return;
        if (dlg.id === "diffDialog" && (state.saving || state.building)) return;
        if (dlg.id === "relationDialog") closeRelationPreview();
        else closeDialog(dlg);
      });
    }
    $("diffDialog").addEventListener("cancel", function (ev) {
      if (state.saving || state.building) ev.preventDefault();
    });
    $("diffDialog").addEventListener("close", function () {
      state.previewDigest = null;
      state.previewRevision = null;
      state.draftDiffSeq += 1;
      state.draftDiffLoading = false;
    });

    document.addEventListener("keydown", function (ev) {
      const key = ev.key || "";
      if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && key.toLowerCase() === "s") {
        ev.preventDefault();
        if (state.saving || state.building || anyDialogOpen()) return;
        if (state.changes && state.changes.count > 0) previewChanges();
        else showToast("没有需要保存的改动。", "warn");
        return;
      }
      if (key === "Escape" && !ev.defaultPrevented && !anyDialogOpen() && state.activeTarget) {
        clearActiveTarget();
        return;
      }
      if (ev.altKey && !ev.ctrlKey && !ev.metaKey && (key === "ArrowLeft" || key === "ArrowRight")) {
        const tag = document.activeElement && document.activeElement.tagName;
        if (!anyDialogOpen() && !(tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT")) {
          ev.preventDefault();
          goHistory(key === "ArrowLeft" ? -1 : 1);
        }
      }
    });

    window.addEventListener("popstate", function (ev) {
      const st = ev.state;
      if (st && typeof st.aiIndex === "number") {
        state.historyIndex = st.aiIndex;
      } else {
        // An entry not created by the workspace (manual hash edit/foreign state):
        // treat it as a new step so back/forward buttons remain coherent.
        state.historyIndex += 1;
        state.historyMax = Math.max(state.historyMax, state.historyIndex);
        try { window.history.replaceState({ aiIndex: state.historyIndex }, "", window.location.href); } catch (e) { /* ignore */ }
      }
      applyLocationFromHash();
    });
  }

  async function init() {
    bindEvents();
    try {
      const initial = await Promise.all([api("/api/project"), api("/api/endpoints")]);
      const payload = initial[0];
      const epPayload = initial[1];
      state.project = payload.project || {};
      state.reportStatus = (state.project && state.project.report_status) || Object.assign({}, REPORT_DEFAULT);
      state.hierarchy = payload.hierarchy || null;
      state.nodeByPath = new Map();
      collectNodes(state.hierarchy);
      const hashTarget = viewFromHash();
      state.selectedNodePath = (hashTarget.path !== null && state.nodeByPath.has(hashTarget.path)) ? hashTarget.path : "";
      state.draft = normalizeDraft(payload.draft);
      state.savedDraft = snapshotDraft();
      updateChanges();
      rebuildMaps();
      state.endpoints = decodeEndpoints(epPayload && epPayload.endpoints);
      rebuildEndpointIndex();
      const v = payload.validation;
      state.validating = false;
      state.validationError = null;
      applyValidation(v || {
        ok: false, errors: 0, warnings: 0, diagnostics: [], changed: false, diff: "",
        summary: null, row_meta: {}, source_loads: {}, endpoints: [],
      });
      state.endpointsDirty = false;
      state.revision = 0;
      state.lastValidatedRaw = JSON.stringify(snapshotDraft());
      state.historyIndex = 0;
      state.historyMax = 0;
      try { window.history.replaceState({ aiIndex: 0 }, "", window.location.href); } catch (e) { /* ignore */ }
      renderProjectMeta();
      renderHierarchyTree({ revealActive: true });
      renderNaming();
      renderConnTable();
      renderTopPorts();
      renderWires();
      renderDiagnostics();
      renderProjectStatus();
      renderHeader();
      renderNav();
      applyChangeHighlights();
      switchView(hashTarget.view, { hashMethod: "replace" });
      renderModuleHistoryButtons();
      if (state.diskChanged) syncDiskBanner({ disk_changed: true });
      if (v && !v.ok) showBanner("初始配置结构校验未通过，请查看“项目与检查”页。", "err");
    } catch (err) {
      showBanner("加载工程失败：" + err.message, "err");
      $("pageSubtitle").textContent = "加载失败";
      $("validationPill").textContent = "未加载"; $("validationPill").className = "pill err clickable";
      $("saveState").textContent = "不可用"; $("saveState").className = "pill err";
      $("reportState").textContent = "不可用"; $("reportState").className = "pill err";
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
