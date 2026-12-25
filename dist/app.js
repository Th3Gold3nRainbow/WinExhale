import { tr } from "./i18n.js";

const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const { getCurrentWindow } = window.__TAURI__.window;

const NAV_GROUPS = [
  {
    groupKey: "nav_group_system",
    items: [
      { id: "debloat", tabKey: "tab_debloat", descKey: "debloat_desc", icon: "🧹" },
      { id: "privacy", tabKey: "tab_privacy", descKey: "privacy_desc", icon: "🛡" },
      { id: "perf", tabKey: "tab_perf", descKey: "perf_desc", icon: "⚡" },
      { id: "annoyances", tabKey: "tab_annoyances", descKey: "annoyances_desc", icon: "✦" },
    ],
  },
  {
    groupKey: "nav_group_network",
    items: [
      { id: "dns", tabKey: "tab_dns", descKey: "dns_desc", icon: "🌐" },
      { id: "apps", tabKey: "tab_apps", descKey: "apps_desc", icon: "📦" },
    ],
  },
  {
    groupKey: "nav_group_maintenance",
    items: [
      { id: "startup", tabKey: "tab_startup", descKey: "startup_desc", icon: "🚀" },
      { id: "clean", tabKey: "tab_clean", descKey: "clean_desc", icon: "✨" },
    ],
  },
];

const state = {
  lang: "en",
  busy: false,
  activePage: "debloat",
  boot: null,
  consoleCollapsed: false,
  debloat: new Set(),
  privacy: new Set(),
  perf: new Set(),          // default OFF
  annoyances: new Set(),    // default OFF
  apps: new Set(),
  clean: new Set(["user_temp", "win_temp", "dns", "shader"]),
  dnsKey: "cloudflare",
  dnsAdapter: null,
  dnsResults: {},
  dnsFastest: null,
  startupItems: null,
  startupPendingRefresh: false,
  lastFreed: "—",
};

const t = (key, fmt) => tr(state.lang, key, fmt);

function appendLog(ts, level, msg) {
  const body = document.getElementById("console-body");
  const line = document.createElement("div");
  line.className = "log-line";
  const tsSpan = document.createElement("span");
  tsSpan.className = "log-ts";
  tsSpan.textContent = `[${ts}] `;
  const msgSpan = document.createElement("span");
  msgSpan.className = `log-${level || "info"}`;
  msgSpan.textContent = msg;
  line.append(tsSpan, msgSpan);
  body.appendChild(line);
  body.scrollTop = body.scrollHeight;
}

function localLog(level, msg) {
  const now = new Date();
  const ts = now.toTimeString().slice(0, 8);
  appendLog(ts, level, msg);
}

function setBusy(busy) {
  state.busy = busy;
  const pill = document.getElementById("status-pill");
  const txt = document.getElementById("status-text");
  pill.classList.toggle("busy", busy);
  txt.textContent = t(busy ? "status_busy" : "status_ready");
  document.querySelectorAll("[data-busy-disable]").forEach((el) => {
    el.disabled = busy;
  });
  document.getElementById("btn-restore-point").disabled = busy;
  if (!busy && state.startupPendingRefresh) {
    state.startupPendingRefresh = false;
    refreshStartup();
  }
}

function confirmModal(title, message) {
  return new Promise((resolve) => {
    const dlg = document.getElementById("confirm-dialog");
    document.getElementById("confirm-title").textContent = title;
    document.getElementById("confirm-msg").textContent = message;
    document.getElementById("confirm-cancel").textContent = t("btn_cancel");
    document.getElementById("confirm-ok").textContent = t("btn_confirm");
    dlg.returnValue = "";
    const onClose = () => {
      const ok = dlg.returnValue === "confirm";
      dlg.returnValue = "";
      resolve(ok);
    };
    dlg.addEventListener("close", onClose, { once: true });
    dlg.showModal();
  });
}

async function askRestoreDefaultsIfNeeded(section, keys) {
  try {
    const info = await invoke("check_missing_backups", { req: { section, keys } });
    if (info.missing === 0) return { proceed: true, useDefaults: false };
    const ok = await confirmModal(t("confirm_win_defaults_title"), t("confirm_win_defaults_msg"));
    if (!ok && info.missing === info.total) return { proceed: false, useDefaults: false };
    return { proceed: true, useDefaults: ok };
  } catch (err) {
    localLog("error", String(err));
    return { proceed: false, useDefaults: false };
  }
}

function renderChrome() {
  document.documentElement.lang = state.lang;
  document.getElementById("app-ver").textContent = `v${state.boot.version}`;
  const adminEl = document.getElementById("admin-badge");
  adminEl.textContent = t(state.boot.is_admin ? "badge_admin" : "badge_nonadmin");
  adminEl.className = state.boot.is_admin ? "titlebar-badge-admin" : "titlebar-badge-nonadmin";

  document.getElementById("dock-widgets-title").textContent = t("nav_group_widgets");
  document.getElementById("dock-junk").textContent = `↗ ${t("btn_widget_junk_short")}`;
  document.getElementById("dock-dns").textContent = `↗ ${t("btn_widget_dns_short")}`;
  document.getElementById("btn-restore-point").textContent = `🛡 ${t("btn_restore_point")}`;
  document.getElementById("console-title").textContent = t("console_title");
  document.getElementById("btn-console-clear").textContent = t("btn_clear");
  document.getElementById("btn-console-toggle").textContent = t(
    state.consoleCollapsed ? "console_show" : "console_hide"
  );
  document.getElementById("status-text").textContent = t(state.busy ? "status_busy" : "status_ready");

  document.querySelectorAll(".lang-pill").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.lang === state.lang);
  });

  // Render sidebar navigation
  const nav = document.getElementById("sidebar-nav");
  nav.replaceChildren();
  for (const group of NAV_GROUPS) {
    const wrap = document.createElement("div");
    const hdr = document.createElement("div");
    hdr.className = "nav-group-title";
    hdr.textContent = t(group.groupKey);
    const list = document.createElement("div");
    list.className = "nav-list";
    for (const item of group.items) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `nav-btn${state.activePage === item.id ? " active" : ""}`;
      btn.innerHTML = `<span class="nav-icon">${item.icon}</span><span>${t(item.tabKey)}</span>`;
      btn.addEventListener("click", () => selectPage(item.id));
      list.appendChild(btn);
    }
    wrap.append(hdr, list);
    nav.appendChild(wrap);
  }
}

function selectPage(pageId) {
  state.activePage = pageId;
  renderChrome();
  renderPage();
  if (pageId === "dns" && !state.dnsAdapter) {
    detectAdapter();
  }
  if (pageId === "startup" && state.startupItems === null) {
    refreshStartup();
  }
}

async function detectAdapter() {
  const adapter = await invoke("detect_dns_adapter");
  state.dnsAdapter = adapter || "";
  if (state.activePage === "dns") renderPage();
}

async function refreshStartup() {
  if (state.busy) {
    state.startupPendingRefresh = true;
    localLog("warn", t("log_busy"));
    return;
  }
  try {
    state.startupItems = await invoke("scan_startup");
    if (state.activePage === "startup") renderPage();
  } catch (err) {
    localLog("error", String(err));
  }
}

function renderPage() {
  const meta = NAV_GROUPS.flatMap((g) => g.items).find((i) => i.id === state.activePage);
  document.getElementById("page-title").textContent = t(meta.tabKey);
  document.getElementById("page-desc").textContent = t(meta.descKey);

  const host = document.getElementById("page-surface");
  host.replaceChildren();

  switch (state.activePage) {
    case "debloat": renderDebloat(host); break;
    case "privacy": renderPrivacy(host); break;
    case "perf": renderPerf(host); break;
    case "annoyances": renderAnnoyances(host); break;
    case "dns": renderDns(host); break;
    case "apps": renderApps(host); break;
    case "startup": renderStartup(host); break;
    case "clean": renderClean(host); break;
  }
  if (state.busy) setBusy(true);
}

// ==================== Module Renderers ====================

function renderDebloat(host) {
  const apps = state.boot.bloat_apps;
  const bar = document.createElement("div");
  bar.className = "action-bar";

  const left = document.createElement("div");
  left.className = "action-group";
  const btnAll = makeBtn(t("btn_select_all"), "btn-secondary btn-sm", () => {
    apps.forEach((a) => state.debloat.add(a.pattern));
    renderPage();
  });
  const btnNone = makeBtn(t("btn_deselect_all"), "btn-secondary btn-sm", () => {
    state.debloat.clear();
    renderPage();
  });
  const counter = document.createElement("span");
  counter.className = `counter-pill${state.debloat.size ? " has-selection" : ""}`;
  counter.textContent = t("selected_count", { n: state.debloat.size, total: apps.length });
  left.append(btnAll, btnNone, counter);

  const btnApply = makeBtn(t("btn_apply_debloat"), "btn-primary", async () => {
    const patterns = [...state.debloat];
    if (!patterns.length) return localLog("warn", t("log_none_selected"));
    const ok = await confirmModal(t("confirm_debloat_title"), t("confirm_debloat_msg", { n: patterns.length }));
    if (!ok) return;
    await invokeSafe("run_debloat", { patterns });
  }, true);
  bar.append(left, btnApply);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";
  const grid = document.createElement("div");
  grid.className = "grid-2";

  for (const app of apps) {
    const label = document.createElement("label");
    label.className = "card-check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "chk-input";
    cb.checked = state.debloat.has(app.pattern);
    cb.addEventListener("change", () => {
      if (cb.checked) state.debloat.add(app.pattern);
      else state.debloat.delete(app.pattern);
      counter.textContent = t("selected_count", { n: state.debloat.size, total: apps.length });
      counter.classList.toggle("has-selection", state.debloat.size > 0);
    });
    const txt = document.createElement("span");
    txt.className = "card-title";
    txt.style.fontWeight = "500";
    txt.style.fontFamily = "var(--font-body)";
    txt.textContent = app[state.lang] || app.en;
    label.append(cb, txt);
    grid.appendChild(label);
  }
  scroll.appendChild(grid);
  host.append(bar, scroll);
}

function renderPrivacy(host) {
  const items = state.boot.privacy_items;
  const bar = document.createElement("div");
  bar.className = "action-bar";

  const left = document.createElement("div");
  left.className = "action-group";
  const btnAll = makeBtn(t("btn_select_all"), "btn-secondary btn-sm", () => {
    items.forEach((i) => state.privacy.add(i.key));
    renderPage();
  });
  const btnNone = makeBtn(t("btn_deselect_all"), "btn-secondary btn-sm", () => {
    state.privacy.clear();
    renderPage();
  });
  const counter = document.createElement("span");
  counter.className = `counter-pill${state.privacy.size ? " has-selection" : ""}`;
  counter.textContent = `${state.privacy.size}/${items.length}`;
  left.append(btnAll, btnNone, counter);

  const right = document.createElement("div");
  right.className = "action-group";
  const btnRestore = makeBtn(t("btn_restore_privacy"), "btn-danger", async () => {
    const keys = [...state.privacy];
    if (!keys.length) return localLog("warn", t("log_none_selected"));
    const { proceed, useDefaults } = await askRestoreDefaultsIfNeeded("privacy", keys);
    if (!proceed) return;
    await invokeSafe("restore_privacy", { keys, useWindowsDefaults: useDefaults });
  }, true);
  const btnApply = makeBtn(t("btn_apply_privacy"), "btn-primary", async () => {
    const keys = [...state.privacy];
    if (!keys.length) return localLog("warn", t("log_none_selected"));
    await invokeSafe("apply_privacy", { keys });
  }, true);
  right.append(btnRestore, btnApply);
  bar.append(left, right);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  for (const item of items) {
    const row = document.createElement("div");
    row.className = `card-row${state.privacy.has(item.key) ? " selected" : ""}`;
    const badges = [];
    if (item.service) badges.push(`<span class="badge badge-violet">${t("badge_service")}</span>`);
    if (item.regs.length) badges.push(`<span class="badge badge-cobalt">${t("badge_registry")}</span>`);

    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.innerHTML = `<div class="card-title-row"><span class="card-title">${esc(item.title[state.lang])}</span>${badges.join("")}</div><div class="card-desc">${esc(item.desc[state.lang])}</div>`;

    const sw = makeSwitch(state.privacy.has(item.key), (on) => {
      if (on) state.privacy.add(item.key);
      else state.privacy.delete(item.key);
      row.classList.toggle("selected", on);
      counter.textContent = `${state.privacy.size}/${items.length}`;
      counter.classList.toggle("has-selection", state.privacy.size > 0);
    });
    row.append(meta, sw);
    scroll.appendChild(row);
  }
  host.append(bar, scroll);
}

function renderPerf(host) {
  const rows = [
    { key: "sysmain", titleKey: "switch_sysmain", descKey: "perf_sysmain_desc", badge: t("badge_service") },
    { key: "wsearch", titleKey: "switch_wsearch", descKey: "perf_wsearch_desc", badge: t("badge_service") },
    { key: "power", titleKey: "switch_powerplan", descKey: "perf_powerplan_desc", badge: "POWER" },
  ];

  const bar = document.createElement("div");
  bar.className = "action-bar";
  const spacer = document.createElement("div");
  const right = document.createElement("div");
  right.className = "action-group";
  const btnRestore = makeBtn(t("btn_restore_perf"), "btn-danger", async () => {
    const { proceed, useDefaults } = await askRestoreDefaultsIfNeeded("perf", []);
    if (!proceed) return;
    await invokeSafe("restore_perf", { useWindowsDefaults: useDefaults });
    state.perf.delete("sysmain");
    state.perf.delete("wsearch");
    renderPage();
  }, true);
  const btnApply = makeBtn(t("btn_apply_perf"), "btn-primary", async () => {
    const keys = [...state.perf];
    if (!keys.length) return localLog("warn", t("log_none_selected"));
    await invokeSafe("apply_perf", { keys });
  }, true);
  right.append(btnRestore, btnApply);
  bar.append(spacer, right);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  for (const r of rows) {
    const card = document.createElement("div");
    card.className = `card-row${state.perf.has(r.key) ? " selected" : ""}`;
    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.innerHTML = `<div class="card-title-row"><span class="card-title">${esc(t(r.titleKey))}</span><span class="badge badge-cobalt">${esc(r.badge)}</span></div><div class="card-desc">${esc(t(r.descKey))}</div>`;
    const sw = makeSwitch(state.perf.has(r.key), (on) => {
      if (on) state.perf.add(r.key);
      else state.perf.delete(r.key);
      card.classList.toggle("selected", on);
    });
    card.append(meta, sw);
    scroll.appendChild(card);
  }
  host.append(bar, scroll);
}

function renderAnnoyances(host) {
  const items = state.boot.annoyance_items;
  const bar = document.createElement("div");
  bar.className = "action-bar";

  const left = document.createElement("div");
  left.className = "action-group";
  const btnAll = makeBtn(t("btn_select_all"), "btn-secondary btn-sm", () => {
    items.forEach((i) => state.annoyances.add(i.key));
    renderPage();
  });
  const btnNone = makeBtn(t("btn_deselect_all"), "btn-secondary btn-sm", () => {
    state.annoyances.clear();
    renderPage();
  });
  const counter = document.createElement("span");
  counter.className = `counter-pill${state.annoyances.size ? " has-selection" : ""}`;
  counter.textContent = `${state.annoyances.size}/${items.length}`;
  left.append(btnAll, btnNone, counter);

  const right = document.createElement("div");
  right.className = "action-group";
  const btnRestore = makeBtn(t("btn_restore_annoyances"), "btn-danger", async () => {
    const keys = [...state.annoyances];
    if (!keys.length) return localLog("warn", t("log_none_selected"));
    const { proceed, useDefaults } = await askRestoreDefaultsIfNeeded("annoyances", keys);
    if (!proceed) return;
    if (keys.includes("bing_search")) {
      const okExp = await confirmModal(t("confirm_explorer_title"), t("confirm_explorer_msg"));
      if (!okExp) return;
    }
    await invokeSafe("restore_annoyances", { keys, useWindowsDefaults: useDefaults });
  }, true);
  const btnApply = makeBtn(t("btn_apply_annoyances"), "btn-primary", async () => {
    const keys = [...state.annoyances];
    if (!keys.length) return localLog("warn", t("log_none_selected"));
    if (keys.includes("bing_search")) {
      const okExp = await confirmModal(t("confirm_explorer_title"), t("confirm_explorer_msg"));
      if (!okExp) return;
    }
    await invokeSafe("apply_annoyances", { keys });
  }, true);
  right.append(btnRestore, btnApply);
  bar.append(left, right);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  for (const item of items) {
    const row = document.createElement("div");
    row.className = `card-row${state.annoyances.has(item.key) ? " selected" : ""}`;
    let extraBadge = "";
    if (item.key === "bing_search") extraBadge = `<span class="badge badge-warn">${t("badge_explorer_restart")}</span>`;
    if (item.key === "taskbar_widgets") extraBadge = `<span class="badge badge-violet">${t("badge_win11_protected")}</span>`;

    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.innerHTML = `<div class="card-title-row"><span class="card-title">${esc(item.title[state.lang])}</span>${extraBadge}</div><div class="card-desc">${esc(item.desc[state.lang])}</div>`;

    const sw = makeSwitch(state.annoyances.has(item.key), (on) => {
      if (on) state.annoyances.add(item.key);
      else state.annoyances.delete(item.key);
      row.classList.toggle("selected", on);
      counter.textContent = `${state.annoyances.size}/${items.length}`;
      counter.classList.toggle("has-selection", state.annoyances.size > 0);
    });
    row.append(meta, sw);
    scroll.appendChild(row);
  }
  host.append(bar, scroll);
}

function renderDns(host) {
  const banner = document.createElement("div");
  banner.className = "adapter-banner";
  const adapterLabel = state.dnsAdapter === null
    ? t("dns_adapter_detecting")
    : (state.dnsAdapter || t("dns_adapter_none"));
  banner.innerHTML = `<div class="adapter-info"><span class="status-dot" style="color:${state.dnsAdapter ? "var(--success)" : "var(--warn)"}"></span><span>${esc(t("dns_adapter_label"))}</span><span class="adapter-name">${esc(adapterLabel)}</span></div>`;
  const btnDetach = makeBtn(`↗ ${t("btn_detach_widget")}`, "btn-cobalt btn-sm", () => invokeSafe("open_widget", { kind: "dns" }));
  banner.appendChild(btnDetach);

  const bar = document.createElement("div");
  bar.className = "action-bar";
  const btnBench = makeBtn(t("btn_benchmark_dns"), "btn-violet", async () => {
    state.dnsResults = {};
    state.dnsFastest = null;
    for (const s of state.boot.dns_servers) state.dnsResults[s.key] = "testing";
    renderPage();
    try {
      const res = await invoke("benchmark_dns");
      state.dnsFastest = res.fastest_key;
      for (const r of res.results) state.dnsResults[r.key] = r.ms;
      if (res.fastest_key) state.dnsKey = res.fastest_key;
      renderPage();
    } catch (err) {
      localLog("error", String(err));
    }
  }, true);
  const right = document.createElement("div");
  right.className = "action-group";
  const btnReset = makeBtn(t("btn_reset_dns"), "btn-danger", () => invokeSafe("reset_dns", {}), true);
  const btnApply = makeBtn(t("btn_apply_dns"), "btn-primary", () => invokeSafe("apply_dns", { key: state.dnsKey }), true);
  right.append(btnReset, btnApply);
  bar.append(btnBench, right);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  for (const srv of state.boot.dns_servers) {
    const card = document.createElement("label");
    card.className = `card-row${state.dnsKey === srv.key ? " selected" : ""}`;
    card.style.cursor = "pointer";

    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "dns-provider";
    radio.className = "radio-input";
    radio.checked = state.dnsKey === srv.key;
    radio.addEventListener("change", () => {
      state.dnsKey = srv.key;
      renderPage();
    });

    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.innerHTML = `<div class="card-title-row"><span class="card-title">${esc(srv.name)}</span><span class="badge badge-cobalt">${esc(srv.primary)} / ${esc(srv.secondary)}</span></div><div class="card-desc">${esc(srv.desc[state.lang])}</div>`;

    const lat = state.dnsResults[srv.key];
    const latEl = document.createElement("span");
    latEl.className = "latency-badge";
    if (lat === "testing") {
      latEl.textContent = t("dns_testing");
    } else if (lat === undefined) {
      latEl.textContent = "— ms";
    } else if (lat === null) {
      latEl.textContent = "Timeout";
      latEl.classList.add("latency-slow");
    } else {
      const badge = state.dnsFastest === srv.key ? ` ★ ${t("dns_fastest_badge")}` : "";
      latEl.textContent = `${Math.round(lat)} ms${badge}`;
      latEl.classList.add(lat < 20 ? "latency-fast" : lat < 50 ? "latency-mid" : "latency-slow");
    }
    card.append(radio, meta, latEl);
    scroll.appendChild(card);
  }
  host.append(banner, bar, scroll);
}

function renderApps(host) {
  const allApps = state.boot.app_packages.flatMap((c) => c.apps);
  const bar = document.createElement("div");
  bar.className = "action-bar";

  const left = document.createElement("div");
  left.className = "action-group";
  const btnAll = makeBtn(t("btn_select_all"), "btn-secondary btn-sm", () => {
    allApps.forEach((a) => state.apps.add(a.id));
    renderPage();
  });
  const btnNone = makeBtn(t("btn_deselect_all"), "btn-secondary btn-sm", () => {
    state.apps.clear();
    renderPage();
  });
  const counter = document.createElement("span");
  counter.className = `counter-pill${state.apps.size ? " has-selection" : ""}`;
  counter.textContent = t("selected_count", { n: state.apps.size, total: allApps.length });
  left.append(btnAll, btnNone, counter);

  const btnInstall = makeBtn(t("btn_install_apps"), "btn-primary", async () => {
    const ids = [...state.apps];
    if (!ids.length) return localLog("warn", t("log_none_selected"));
    await invokeSafe("install_apps", { ids });
  }, true);
  bar.append(left, btnInstall);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  for (const cat of state.boot.app_packages) {
    const ch = document.createElement("div");
    ch.className = "cat-header";
    ch.textContent = t(cat.category);
    scroll.appendChild(ch);

    const grid = document.createElement("div");
    grid.className = "grid-2";
    for (const app of cat.apps) {
      const label = document.createElement("label");
      label.className = "card-check";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "chk-input";
      cb.checked = state.apps.has(app.id);
      cb.addEventListener("change", () => {
        if (cb.checked) state.apps.add(app.id);
        else state.apps.delete(app.id);
        counter.textContent = t("selected_count", { n: state.apps.size, total: allApps.length });
        counter.classList.toggle("has-selection", state.apps.size > 0);
      });
      const meta = document.createElement("div");
      meta.className = "card-meta";
      meta.innerHTML = `<div class="card-title">${esc(app.name)}</div><div class="card-desc">${esc(app.desc)}</div><div class="card-mono">${esc(app.id)}</div>`;
      label.append(cb, meta);
      grid.appendChild(label);
    }
    scroll.appendChild(grid);
  }
  host.append(bar, scroll);
}

function renderStartup(host) {
  const items = state.startupItems || [];
  const disabledCount = items.filter((i) => i.disabled).length;

  const bar = document.createElement("div");
  bar.className = "action-bar";
  const status = document.createElement("span");
  status.className = "counter-pill";
  status.textContent = state.startupItems === null
    ? "…"
    : t("startup_status", { n: items.length, d: disabledCount });
  const btnRef = makeBtn(t("btn_refresh"), "btn-cobalt", refreshStartup, true);
  bar.append(status, btnRef);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  if (state.startupItems !== null && items.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card-desc";
    empty.style.padding = "20px";
    empty.style.textAlign = "center";
    empty.textContent = t("startup_empty");
    scroll.appendChild(empty);
  }

  for (const item of items) {
    const row = document.createElement("div");
    row.className = "card-row";
    const srcLabel = item.source === "Folder" ? t("src_folder") : item.source;
    const badgeClass = item.source === "HKLM" ? "badge-crimson" : item.source === "HKCU" ? "badge-cobalt" : "badge-violet";

    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.innerHTML = `<div class="card-title-row"><span class="card-title" style="opacity:${item.disabled ? 0.55 : 1}">${esc(item.name)}</span><span class="badge ${badgeClass}">${esc(srcLabel)}</span></div><div class="card-mono">${esc(item.command)}</div>`;

    const sw = makeSwitch(!item.disabled, async (enabled) => {
      try {
        state.startupItems = await invoke("toggle_startup", { item, disable: !enabled });
        renderPage();
      } catch (err) {
        // Revert switch to real state on error (LOT 2 requirement)
        sw.checked = !item.disabled;
        localLog("error", String(err));
      }
    });
    sw.dataset.busyDisable = "1";
    row.append(meta, sw);
    scroll.appendChild(row);
  }
  host.append(bar, scroll);
}

function renderClean(host) {
  const rows = [
    { key: "user_temp", titleKey: "switch_user_temp", descKey: "clean_user_temp_desc" },
    { key: "win_temp", titleKey: "switch_win_temp", descKey: "clean_win_temp_desc" },
    { key: "dns", titleKey: "switch_dns", descKey: "clean_dns_desc" },
    { key: "shader", titleKey: "switch_shader", descKey: "clean_shader_desc" },
  ];

  const bar = document.createElement("div");
  bar.className = "action-bar";
  const freedEl = document.createElement("span");
  freedEl.className = "counter-pill";
  freedEl.style.color = "var(--success)";
  freedEl.textContent = state.lastFreed;

  const right = document.createElement("div");
  right.className = "action-group";
  const btnDetach = makeBtn(`↗ ${t("btn_detach_widget")}`, "btn-cobalt", () => invokeSafe("open_widget", { kind: "junk" }));
  const btnClean = makeBtn(t("btn_clean"), "btn-primary", async () => {
    const targets = [...state.clean];
    if (!targets.length) return localLog("warn", t("log_none_selected"));
    const ok = await confirmModal(t("confirm_clean_title"), t("confirm_clean_msg"));
    if (!ok) return;
    const res = await invokeSafe("clean_junk", { targets });
    if (res) {
      state.lastFreed = t("label_freed", { size: res.formatted });
      renderPage();
    }
  }, true);
  right.append(btnDetach, btnClean);
  bar.append(freedEl, right);

  const scroll = document.createElement("div");
  scroll.className = "page-scroll scroller";

  for (const r of rows) {
    const card = document.createElement("div");
    card.className = `card-row${state.clean.has(r.key) ? " selected" : ""}`;
    const meta = document.createElement("div");
    meta.className = "card-meta";
    meta.innerHTML = `<div class="card-title">${esc(t(r.titleKey))}</div><div class="card-desc">${esc(t(r.descKey))}</div>`;
    const sw = makeSwitch(state.clean.has(r.key), (on) => {
      if (on) state.clean.add(r.key);
      else state.clean.delete(r.key);
      card.classList.toggle("selected", on);
    });
    card.append(meta, sw);
    scroll.appendChild(card);
  }
  host.append(bar, scroll);
}

// ==================== Helpers ====================

function makeBtn(label, cls, onClick, busyDisable = false) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = `btn ${cls}`;
  b.textContent = label;
  if (busyDisable) b.dataset.busyDisable = "1";
  b.addEventListener("click", onClick);
  return b;
}

function makeSwitch(checked, onChange) {
  const input = document.createElement("input");
  input.type = "checkbox";
  input.className = "switch";
  input.checked = checked;
  input.addEventListener("change", () => onChange(input.checked));
  return input;
}

function esc(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function invokeSafe(cmd, args) {
  try {
    return await invoke(cmd, args);
  } catch (err) {
    if (String(err) === "BUSY") localLog("warn", t("log_busy"));
    else localLog("error", String(err));
    return null;
  }
}

// ==================== Bootstrap ====================

async function init() {
  const appWin = getCurrentWindow();
  document.getElementById("win-min").addEventListener("click", () => appWin.minimize());
  document.getElementById("win-max").addEventListener("click", () => appWin.toggleMaximize());
  document.getElementById("win-close").addEventListener("click", () => appWin.close());
  const mainTitlebar = document.querySelector(".titlebar");
  if (mainTitlebar) {
    mainTitlebar.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest("button")) return;
      if (e.detail === 2) appWin.toggleMaximize().catch(() => {});
      else appWin.startDragging().catch(() => {});
    });
  }

  document.getElementById("dock-junk").addEventListener("click", () => invokeSafe("open_widget", { kind: "junk" }));
  document.getElementById("dock-dns").addEventListener("click", () => invokeSafe("open_widget", { kind: "dns" }));
  document.getElementById("btn-restore-point").addEventListener("click", () => invokeSafe("create_restore_point", {}));

  document.getElementById("btn-console-clear").addEventListener("click", () => {
    document.getElementById("console-body").replaceChildren();
  });
  document.getElementById("btn-console-toggle").addEventListener("click", () => {
    state.consoleCollapsed = !state.consoleCollapsed;
    document.getElementById("console-body").classList.toggle("collapsed", state.consoleCollapsed);
    document.getElementById("btn-console-toggle").textContent = t(
      state.consoleCollapsed ? "console_show" : "console_hide"
    );
  });

  document.querySelectorAll(".lang-pill").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const next = btn.dataset.lang;
      if (next === state.lang) return;
      state.lang = next;
      await invoke("set_language", { lang: next });
      renderChrome();
      renderPage();
      localLog("info", t("log_lang_changed"));
    });
  });

  await listen("console-log", (ev) => {
    const { ts, level, msg } = ev.payload;
    appendLog(ts, level, msg);
  });
  await listen("task-state", (ev) => {
    setBusy(Boolean(ev.payload.busy));
  });
  await listen("dns-bench-progress", (ev) => {
    state.dnsResults[ev.payload.key] = ev.payload.ms;
    if (state.activePage === "dns") renderPage();
  });

  state.boot = await invoke("get_bootstrap");
  if (state.boot.config && (state.boot.config.language === "en" || state.boot.config.language === "fr")) {
    state.lang = state.boot.config.language;
  } else {
    const langDlg = document.getElementById("lang-dialog");
    langDlg.returnValue = "";
    langDlg.showModal();
    await new Promise((resolve) => {
      langDlg.addEventListener("close", () => {
        state.lang = langDlg.returnValue === "fr" ? "fr" : "en";
        langDlg.returnValue = "";
        resolve();
      }, { once: true });
    });
    await invoke("set_language", { lang: state.lang });
  }

  renderChrome();
  renderPage();
  localLog("success", t("log_welcome", { v: state.boot.version }));
}

init();
