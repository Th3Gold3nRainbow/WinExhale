import { tr } from "./i18n.js";

const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const { getCurrentWindow } = window.__TAURI__.window;

const win = getCurrentWindow();
const kind = win.label === "widget-dns" ? "dns" : "junk";

const state = {
  lang: "en",
  busy: false,
  boot: null,
  junkBytes: 0,
  junkFormatted: "--",
  freedFormatted: "0 B",
  scanning: false,
  dnsResults: {},
  dnsFastest: null,
  statusMsg: "",
  statusColor: "var(--text-muted)",
};

const t = (key, fmt) => tr(state.lang, key, fmt);

function confirmWidget(title, msg) {
  return new Promise((resolve) => {
    const dlg = document.getElementById("w-confirm-dialog");
    document.getElementById("w-confirm-title").textContent = title;
    document.getElementById("w-confirm-msg").textContent = msg;
    document.getElementById("w-confirm-cancel").textContent = t("btn_cancel");
    document.getElementById("w-confirm-ok").textContent = t("btn_confirm");
    dlg.returnValue = "";
    dlg.addEventListener("close", () => {
      const ok = dlg.returnValue === "confirm";
      dlg.returnValue = "";
      resolve(ok);
    }, { once: true });
    dlg.showModal();
  });
}

function render() {
  document.getElementById("widget-title").textContent =
    kind === "dns" ? t("widget_dns_title") : t("widget_junk_title");
  const body = document.getElementById("widget-body");
  body.replaceChildren();
  if (kind === "junk") renderJunk(body);
  else renderDns(body);
}

function renderJunk(body) {
  const st = document.createElement("div");
  st.className = "card-desc";
  st.style.color = state.statusColor;
  st.textContent = state.scanning ? t("widget_analyzing") : (state.statusMsg || t("widget_complete"));

  const big = document.createElement("div");
  big.className = "widget-big-num";
  big.textContent = state.junkFormatted;

  const prog = document.createElement("div");
  prog.className = "widget-progress";
  const fill = document.createElement("div");
  fill.className = "widget-progress-fill";
  fill.style.width = state.junkBytes > 0 ? "100%" : "0%";
  prog.appendChild(fill);

  const freed = document.createElement("div");
  freed.className = "card-mono";
  freed.style.color = "var(--success)";
  freed.textContent = t("widget_freed", { size: state.freedFormatted });

  const row = document.createElement("div");
  row.className = "widget-dock-row";
  row.style.marginTop = "auto";

  const scanBtn = document.createElement("button");
  scanBtn.type = "button";
  scanBtn.className = "btn btn-cobalt";
  scanBtn.textContent = t("widget_scan");
  scanBtn.disabled = state.scanning || state.busy;
  scanBtn.addEventListener("click", doJunkScan);

  const cleanBtn = document.createElement("button");
  cleanBtn.type = "button";
  cleanBtn.className = "btn btn-primary";
  cleanBtn.textContent = t("widget_clean");
  cleanBtn.disabled = state.busy;
  cleanBtn.addEventListener("click", async () => {
    const ok = await confirmWidget(t("confirm_clean_title"), t("confirm_clean_msg"));
    if (!ok) return;
    try {
      const res = await invoke("clean_junk", { targets: ["user_temp", "win_temp", "shader"] });
      state.freedFormatted = res.formatted;
      state.statusMsg = t("widget_complete");
      state.statusColor = "var(--success)";
      await doJunkScan();
    } catch (err) {
      state.statusMsg = String(err) === "BUSY" ? t("widget_busy") : String(err);
      state.statusColor = "var(--warn)";
      render();
    }
  });

  row.append(scanBtn, cleanBtn);
  body.append(st, big, prog, freed, row);
}

async function doJunkScan() {
  if (state.scanning) return;
  state.scanning = true;
  render();
  try {
    const res = await invoke("scan_junk");
    state.junkBytes = res.bytes;
    state.junkFormatted = res.formatted;
  } finally {
    state.scanning = false;
    render();
  }
}

function renderDns(body) {
  const list = document.createElement("div");
  list.style.display = "flex";
  list.style.flexDirection = "column";
  list.style.gap = "5px";

  for (const srv of (state.boot?.dns_servers ?? [])) {
    const row = document.createElement("div");
    row.className = "card-row";
    row.style.padding = "7px 10px";

    const left = document.createElement("div");
    left.innerHTML = `<span class="card-title" style="font-size:12px;">${srv.name.replace(" Public DNS", "")}</span> <span class="card-mono">${srv.primary}</span>`;

    const lat = state.dnsResults[srv.key];
    const badge = document.createElement("span");
    badge.className = "latency-badge";
    badge.style.padding = "2px 8px";
    if (lat === undefined) badge.textContent = "...";
    else if (lat === null) {
      badge.textContent = "Timeout";
      badge.classList.add("latency-slow");
    } else {
      badge.textContent = `${lat.toFixed(1)} ms`;
      badge.classList.add(lat < 20 ? "latency-fast" : lat < 50 ? "latency-mid" : "latency-slow");
    }
    row.append(left, badge);
    list.appendChild(row);
  }

  const btns = document.createElement("div");
  btns.className = "widget-dock-row";
  btns.style.marginTop = "auto";

  const retest = document.createElement("button");
  retest.type = "button";
  retest.className = "btn btn-cobalt btn-sm";
  retest.textContent = t("widget_retest");
  retest.disabled = state.scanning;
  retest.addEventListener("click", doDnsBench);

  const apply = document.createElement("button");
  apply.type = "button";
  apply.className = "btn btn-primary btn-sm";
  apply.textContent = t("widget_apply");
  apply.disabled = state.busy || !state.dnsFastest;
  apply.addEventListener("click", async () => {
    try {
      const res = await invoke("apply_dns", { key: state.dnsFastest });
      state.statusMsg = res.ok ? `✓ ${res.detail}` : (res.detail === "NO_ADAPTER" ? t("widget_no_adapter") : res.detail);
      state.statusColor = res.ok ? "var(--success)" : "var(--error)";
    } catch (err) {
      state.statusMsg = String(err) === "BUSY" ? t("widget_busy") : String(err);
      state.statusColor = "var(--warn)";
    }
    render();
  });
  btns.append(retest, apply);

  const reset = document.createElement("button");
  reset.type = "button";
  reset.className = "btn btn-danger btn-sm";
  reset.textContent = t("widget_reset");
  reset.disabled = state.busy;
  reset.addEventListener("click", async () => {
    try {
      const res = await invoke("reset_dns");
      state.statusMsg = res.ok ? `✓ DHCP (${res.detail})` : (res.detail === "NO_ADAPTER" ? t("widget_no_adapter") : res.detail);
      state.statusColor = res.ok ? "var(--success)" : "var(--error)";
    } catch (err) {
      state.statusMsg = String(err) === "BUSY" ? t("widget_busy") : String(err);
      state.statusColor = "var(--warn)";
    }
    render();
  });

  const st = document.createElement("div");
  st.className = "card-mono";
  st.style.color = state.statusColor;
  st.textContent = state.statusMsg;

  body.append(list, btns, reset, st);
}

async function doDnsBench() {
  if (state.scanning) return;
  state.scanning = true;
  state.dnsResults = {};
  state.dnsFastest = null;
  render();
  try {
    const res = await invoke("benchmark_dns");
    state.dnsFastest = res.fastest_key;
    for (const r of res.results) state.dnsResults[r.key] = r.ms;
  } finally {
    state.scanning = false;
    render();
  }
}

async function init() {
  // Always wire close & smooth dragging FIRST before any IPC call so controls
  // remain 100% responsive even if a backend call is slow or fails.
  document.getElementById("w-close").addEventListener("click", async () => {
    try {
      await win.close();
    } catch {
      await win.destroy();
    }
  });

  const titlebar = document.querySelector(".titlebar");
  if (titlebar) {
    titlebar.addEventListener("mousedown", (e) => {
      if (e.button === 0 && !e.target.closest("button")) {
        win.startDragging().catch(() => {});
      }
    });
  }

  try {
    await listen("lang-changed", (ev) => {
      state.lang = ev.payload === "fr" ? "fr" : "en";
      render();
    });
    await listen("task-state", (ev) => {
      state.busy = Boolean(ev.payload.busy);
      render();
    });
    await listen("dns-bench-progress", (ev) => {
      state.dnsResults[ev.payload.key] = ev.payload.ms;
      if (kind === "dns") render();
    });

    state.boot = await invoke("get_bootstrap");
    if (state.boot.config && (state.boot.config.language === "en" || state.boot.config.language === "fr")) {
      state.lang = state.boot.config.language;
    }
    render();
    if (kind === "junk") await doJunkScan();
    else await doDnsBench();
  } catch (err) {
    state.statusMsg = String(err);
    state.statusColor = "var(--error)";
    render();
  }
}

init();
