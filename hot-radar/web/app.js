/* HOTRADAR front end — vanilla JS, no build step. */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = {
  status: null,
  keywords: [],
  alerts: [],
  view: "notified",
  filterKeyword: "",
  scopes: [],
  activeScope: null,
  ticker: [],
};

const AUTH = {
  confirmed: { label: "已证实", icon: "i-check" },
  likely: { label: "较可信", icon: "i-dot" },
  rumor: { label: "待证实", icon: "i-help" },
  fake: { label: "疑似假冒", icon: "i-x" },
  clickbait: { label: "标题党", icon: "i-alert" },
};

// ------------------------------------------------------------------ helpers
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
const icon = (id) => `<svg class="ic" aria-hidden="true"><use href="#${id}"/></svg>`;

function ago(iso) {
  if (!iso) return "—";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body ? { "Content-Type": "application/json" } : undefined,
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail?.[0]?.msg || data.detail || `请求失败 (${res.status})`);
  return data;
}

function toast(title, html, tone = "confirmed", ms = 6000) {
  const el = document.createElement("div");
  el.className = `toast tone-${tone}`;
  el.innerHTML = `<b>${esc(title)}</b>${html}`;
  $("#toasts").prepend(el);
  setTimeout(() => el.remove(), ms);
}

function emptyItem(text) {
  const node = $("#tpl-empty").content.cloneNode(true);
  node.querySelector("p").textContent = text;
  return node;
}

function authBadge(a) {
  const meta = AUTH[a] || AUTH.rumor;
  return `<span class="badge-auth tone-${esc(a)}">${icon(meta.icon)}${meta.label}</span>`;
}

// ------------------------------------------------------------------ status bar
async function loadStatus() {
  try {
    state.status = await api("/api/status");
  } catch {
    return;
  }
  const s = state.status;
  const ai = $("#chip-ai");
  ai.classList.toggle("ai-on", s.ai_enabled);
  ai.classList.toggle("ai-off", !s.ai_enabled);
  $("#ai-text").textContent = s.ai_enabled ? `AI · ${s.model}` : "规则模式";
  if (!s.ai_enabled) ai.setAttribute("aria-label", "规则模式：未配置 AI");
  ai.title = s.ai_enabled ? "由 OpenRouter 模型判断真伪" : "未配置 OPENROUTER_API_KEY，真伪由规则判断";
  $("#stat-found").textContent = s.found_today ?? 0;
  $("#stat-alerts").textContent = s.alerts_today ?? 0;
  const badge = $("#badge-unread");
  badge.hidden = !s.unread;
  badge.textContent = s.unread > 99 ? "99+" : s.unread;
  document.title = s.unread ? `(${s.unread}) HOTRADAR · 热点雷达` : "HOTRADAR · 热点雷达";
  tickCountdown();
}

function tickCountdown() {
  const next = state.status?.next_keyword_scan;
  const el = $("#countdown");
  if (!next) { el.textContent = state.status && !state.status.search_enabled ? "未配置搜索" : "--:--"; return; }
  const s = Math.max(0, Math.round((new Date(next) - Date.now()) / 1000));
  el.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  if (s === 0) setTimeout(loadStatus, 3000);
}

// ------------------------------------------------------------------ keywords
async function loadKeywords() {
  state.keywords = await api("/api/keywords");
  renderKeywords();
}

function renderKeywords() {
  const list = $("#targets");
  list.innerHTML = "";
  if (!state.keywords.length) {
    list.append(emptyItem("还没有监控目标。加一个你最关心的词，比如「GPT-6」。"));
  }
  for (const k of state.keywords) {
    const li = document.createElement("li");
    li.className = `target${k.enabled ? "" : " paused"}`;
    const last = k.last_scan_at ? `扫描于 ${ago(k.last_scan_at)}` : "等待首次扫描";
    li.innerHTML = `
      <div class="target-term">${esc(k.term)}</div>
      <div class="target-meta"><span class="hit">${k.hits} 告警</span> / ${k.total} 拦截 · ${k.enabled ? last : "已暂停"}</div>
      <div class="target-actions">
        <button class="icon-btn${k.scanning ? " spinning" : ""}" data-act="scan" aria-label="立即扫描 ${esc(k.term)}" title="立即扫描">${icon("i-scan")}</button>
        <button class="icon-btn" data-act="toggle" aria-label="${k.enabled ? "暂停" : "恢复"} ${esc(k.term)}" title="${k.enabled ? "暂停" : "恢复"}">${icon(k.enabled ? "i-pause" : "i-play")}</button>
        <button class="icon-btn danger" data-act="delete" aria-label="删除 ${esc(k.term)}" title="删除">${icon("i-trash")}</button>
      </div>`;
    li.dataset.id = k.id;
    list.append(li);
  }
  const sel = $("#filter-keyword");
  const current = sel.value;
  sel.innerHTML = `<option value="">全部关键词</option>` + state.keywords.map((k) => `<option value="${k.id}">${esc(k.term)}</option>`).join("");
  sel.value = state.keywords.some((k) => String(k.id) === current) ? current : "";
  $(".radar").classList.toggle("scanning", state.keywords.some((k) => k.scanning) || state.scopes.some((s) => s.scanning));
}

$("#targets").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const id = btn.closest(".target").dataset.id;
  const kw = state.keywords.find((k) => String(k.id) === id);
  try {
    if (btn.dataset.act === "scan") {
      btn.classList.add("spinning");
      await api(`/api/keywords/${id}/scan`, { method: "POST" });
    } else if (btn.dataset.act === "toggle") {
      await api(`/api/keywords/${id}`, { method: "PATCH", body: { enabled: !kw.enabled } });
      await loadKeywords();
    } else if (btn.dataset.act === "delete") {
      if (!confirm(`删除「${kw.term}」以及它的全部拦截记录？`)) return;
      await api(`/api/keywords/${id}`, { method: "DELETE" });
      await Promise.all([loadKeywords(), loadAlerts(), loadStatus()]);
    }
  } catch (err) {
    toast("操作失败", esc(err.message), "fake");
  }
});

$("#form-keyword").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#input-keyword");
  const err = $("#keyword-error");
  err.textContent = "";
  const term = input.value.trim();
  if (!term) { err.textContent = "请输入关键词"; return; }
  try {
    await api("/api/keywords", { method: "POST", body: { term } });
    input.value = "";
    toast("目标已锁定", `正在为「${esc(term)}」做基线扫描……`, "likely");
    await loadKeywords();
  } catch (ex) {
    err.textContent = ex.message;
  }
});

// ------------------------------------------------------------------ alerts
async function loadAlerts() {
  const q = new URLSearchParams({ view: state.view, limit: "80" });
  if (state.filterKeyword) q.set("keyword_id", state.filterKeyword);
  state.alerts = await api(`/api/alerts?${q}`);
  renderAlerts();
}

function alertNode(a) {
  const li = document.createElement("li");
  const dim = !a.notified;
  li.className = `alert tone-${a.authenticity}${a.notified && !a.read ? " unread" : ""}${dim ? " dim" : ""}`;
  li.dataset.id = a.id;
  const conf = Math.round((a.confidence || 0) * 100);
  const pips = "▮".repeat(a.importance) + `<span class="off">${"▮".repeat(5 - a.importance)}</span>`;
  const status = a.notified ? "" : a.baseline ? `<span title="首次扫描时已存在的内容，作为基线不推送">基线</span>` : `<span title="未达到推送门槛">已过滤</span>`;
  li.innerHTML = `
    <div class="alert-top">
      ${authBadge(a.authenticity)}
      <span class="term-tag">#${esc(a.term)}</span>
      <span>${esc(a.domain)}</span>
      <span>${ago(a.published || a.found_at)}</span>
      ${a.relevant ? "" : `<span>不相关</span>`}
      ${status}
    </div>
    <h3 class="alert-title"><a href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">${esc(a.title)}</a></h3>
    ${a.summary && a.summary !== a.title ? `<p class="alert-summary">${esc(a.summary)}</p>` : ""}
    <p class="why"><span class="why-label">${a.judged_by === "ai" ? "AI 判定" : "规则判定"} ›</span><span>${esc(a.reason)}</span></p>
    <div class="alert-foot">
      <span class="meter" title="可信度 ${conf}%">可信度 <span class="meter-bar"><i style="width:${conf}%"></i></span> ${conf}%</span>
      <span title="重要度 ${a.importance}/5">重要度 <span class="pips">${pips}</span></span>
      <span title="报道相似内容的独立来源数">信源 ×${a.corroboration}</span>
      <span class="judge ${a.judged_by === "ai" ? "ai" : ""}">${a.judged_by === "ai" ? "AI" : "RULES"}</span>
    </div>`;
  return li;
}

function renderAlerts() {
  const list = $("#feed");
  list.innerHTML = "";
  if (!state.alerts.length) {
    list.append(emptyItem(state.view === "notified"
      ? "暂无推送。雷达在持续扫描，出现经过判定的真实新动态会第一时间出现在这里。"
      : "还没有拦截到任何内容。"));
    return;
  }
  for (const a of state.alerts) list.append(alertNode(a));
  renderBlips();
}

function renderBlips() {
  const box = $("#blips");
  box.innerHTML = "";
  state.alerts.slice(0, 12).forEach((a, i) => {
    const angle = ((a.id * 137.5) % 360) * (Math.PI / 180);
    const r = 18 + ((i * 29) % 28);
    const b = document.createElement("span");
    b.className = `blip${a.authenticity === "confirmed" ? " blip-hot" : ""}`;
    b.style.left = `${50 + r * Math.cos(angle)}%`;
    b.style.top = `${50 + r * Math.sin(angle)}%`;
    b.style.animationDelay = `${(i * 0.37) % 2.4}s`;
    box.append(b);
  });
}

$("#feed").addEventListener("click", (e) => {
  const li = e.target.closest(".alert.unread");
  if (!li) return;
  li.classList.remove("unread");
  api(`/api/alerts/${li.dataset.id}/read`, { method: "POST" }).then(loadStatus).catch(() => {});
});

$$(".seg button").forEach((btn) => btn.addEventListener("click", () => {
  $$(".seg button").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
  state.view = btn.dataset.view;
  loadAlerts();
}));
$("#filter-keyword").addEventListener("change", (e) => { state.filterKeyword = e.target.value; loadAlerts(); });
$("#btn-read-all").addEventListener("click", async () => {
  await api("/api/alerts/read-all", { method: "POST" });
  await Promise.all([loadAlerts(), loadStatus()]);
});

// ------------------------------------------------------------------ ticker
function pushTicker(items) {
  state.ticker = [...items, ...state.ticker].slice(0, 12);
  const track = $("#ticker");
  if (!state.ticker.length) return;
  const html = state.ticker.map((a) =>
    `<a class="ticker-item" href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer"><b>[${esc(a.term)}]</b>${esc(a.title)}</a>`).join("");
  track.innerHTML = html + html.replace(/<a /g, '<a aria-hidden="true" tabindex="-1" '); // duplicated for a seamless loop
  track.style.animationDuration = `${Math.max(30, state.ticker.length * 9)}s`;
}

// ------------------------------------------------------------------ scopes & hotspots
async function loadScopes() {
  state.scopes = await api("/api/scopes");
  if (!state.scopes.some((s) => s.id === state.activeScope)) state.activeScope = state.scopes[0]?.id ?? null;
  renderScopes();
  await loadHotspots();
}

function renderScopes() {
  const box = $("#scopes");
  box.innerHTML = state.scopes.map((s) => `
    <button type="button" role="tab" class="scope-tab" data-id="${s.id}" aria-selected="${s.id === state.activeScope}">
      ${esc(s.name)}<span class="x" data-del="${s.id}" role="button" aria-label="删除领域 ${esc(s.name)}" title="删除">${icon("i-x")}</span>
    </button>`).join("");
  $("#btn-scan-scope").disabled = !state.activeScope;
}

async function loadHotspots() {
  const board = $("#hotboard");
  const meta = $("#scope-meta");
  if (!state.activeScope) {
    board.innerHTML = "";
    board.append(emptyItem("添加一个领域（如「AI 编程」），雷达会定时汇总这个领域 24 小时内的热点。"));
    meta.textContent = "";
    return;
  }
  const token = (state.hotToken = (state.hotToken || 0) + 1);
  const data = await api(`/api/scopes/${state.activeScope}/hotspots`);
  if (token !== state.hotToken) return; // a newer refresh is on its way
  const scan = data.last_scan;
  let line = data.scope.scanning || scan?.status === "running" ? "正在扫描全网……" :
    scan ? `更新于 ${ago(scan.finished_at || scan.started_at)} · 每 ${state.status?.hotspot_interval_min ?? "—"} 分钟自动刷新` : "等待首次扫描";
  const judged = data.hotspots[0]?.judged_by;
  if (judged) line += ` · ${judged === "ai" ? "AI 聚合" : "规则聚合"}`;
  const stale = scan?.status === "error" && data.hotspots.length ? "（本次失败，显示上一次结果）" : "";
  meta.innerHTML = esc(line) + (scan?.error ? ` <span class="warn">· ${esc(scan.error)}${stale}</span>` : "");
  board.innerHTML = "";
  if (!data.hotspots.length) {
    if (data.scope.scanning || scan?.status === "running") {
      for (let i = 0; i < 4; i++) { const s = document.createElement("li"); s.className = "skeleton"; board.append(s); }
    } else {
      board.append(emptyItem("这次没有聚合出热点，稍后再试或点「立即扫描」。"));
    }
    return;
  }
  data.hotspots.forEach((h, i) => {
    const li = document.createElement("li");
    li.className = "hot";
    li.style.animationDelay = `${i * 40}ms`;
    li.innerHTML = `
      <div class="hot-rank">${String(h.rank).padStart(2, "0")}</div>
      <div>
        <h3 class="hot-title">${esc(h.title)}</h3>
        <div class="hot-heat"><span class="heat-bar" role="img" aria-label="热度 ${h.heat}"><i style="width:${h.heat}%"></i></span><span class="heat-num">${h.heat}</span>${authBadge(h.authenticity)}</div>
        ${h.summary && h.summary !== h.title ? `<p class="hot-summary">${esc(h.summary)}</p>` : ""}
        <details><summary>${h.sources.length} 个来源</summary><ul>${h.sources.map((s) =>
          `<li><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(s.domain)}</a> — ${esc(s.title)}</li>`).join("")}</ul></details>
      </div>`;
    board.append(li);
  });
}

$("#scopes").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del]");
  if (del) {
    e.stopPropagation();
    const scope = state.scopes.find((s) => String(s.id) === del.dataset.del);
    if (!confirm(`删除领域「${scope.name}」及其热点记录？`)) return;
    await api(`/api/scopes/${del.dataset.del}`, { method: "DELETE" });
    return loadScopes();
  }
  const tab = e.target.closest(".scope-tab");
  if (!tab) return;
  state.activeScope = Number(tab.dataset.id);
  renderScopes();
  loadHotspots();
});

$("#form-scope").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#input-scope");
  const err = $("#scope-error");
  err.textContent = "";
  try {
    const scope = await api("/api/scopes", { method: "POST", body: { name: input.value.trim() } });
    input.value = "";
    state.activeScope = scope.id;
    await loadScopes();
  } catch (ex) {
    err.textContent = ex.message;
  }
});

$("#btn-scan-scope").addEventListener("click", async () => {
  if (!state.activeScope) return;
  await api(`/api/scopes/${state.activeScope}/scan`, { method: "POST" });
  loadHotspots();
});

// ------------------------------------------------------------------ browser notifications
function renderNotifyButton() {
  const btn = $("#btn-notify");
  if (!("Notification" in window)) { btn.hidden = true; return; }
  const p = Notification.permission;
  btn.setAttribute("aria-pressed", String(p === "granted"));
  $("#notify-text").textContent = p === "granted" ? "通知已开启" : p === "denied" ? "通知被禁止" : "开启通知";
}
$("#btn-notify").addEventListener("click", async () => {
  if (!("Notification" in window)) return;
  if (Notification.permission === "default") await Notification.requestPermission();
  else if (Notification.permission === "denied") toast("通知被浏览器禁止", "请在浏览器地址栏的站点设置里允许通知。", "rumor");
  renderNotifyButton();
});

function systemNotify(a) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const n = new Notification(`[${a.term}] ${AUTH[a.authenticity]?.label ?? ""}`, {
    body: a.summary || a.title, tag: `alert-${a.id}`,
  });
  n.onclick = () => { window.focus(); window.open(safeUrl(a.url), "_blank", "noopener"); };
}

// ------------------------------------------------------------------ live events (SSE)
function connect() {
  const es = new EventSource("/api/events");
  const led = $("#led");
  es.addEventListener("hello", () => { led.className = "led on"; $("#link-text").textContent = "实时"; });
  es.onerror = () => { led.className = "led off"; $("#link-text").textContent = "重连中"; };
  es.addEventListener("alert", (ev) => {
    const a = JSON.parse(ev.data);
    pushTicker([a]);
    toast(`${AUTH[a.authenticity]?.label ?? "新情报"} · ${a.term}`,
      `<a href="${esc(safeUrl(a.url))}" target="_blank" rel="noopener noreferrer">${esc(a.title)}</a>`, a.authenticity, 10000);
    systemNotify(a);
    loadAlerts();
    loadStatus();
    loadKeywords();
  });
  es.addEventListener("scan", (ev) => {
    const s = JSON.parse(ev.data);
    if (s.kind === "keyword") {
      loadKeywords();
      if (s.status !== "running") {
        loadStatus();
        if (state.view === "all" || s.notified) loadAlerts();
        const kw = state.keywords.find((k) => k.id === s.owner_id);
        if (s.status === "error") toast("扫描失败", esc(`${kw?.term ?? ""}：${s.error}`), "fake");
        else if (kw && !s.notified) toast("扫描完成", esc(`「${kw.term}」新拦截 ${s.found} 条，无需推送`), "likely", 3500);
      }
    } else {
      state.scopes = state.scopes.map((sc) => (sc.id === s.owner_id ? { ...sc, scanning: s.status === "running" } : sc));
      renderKeywords();
      if (s.owner_id === state.activeScope) loadHotspots();
      if (s.status === "error") toast("热点扫描失败", esc(s.error || ""), "fake");
    }
  });
  es.addEventListener("hotspots", (ev) => {
    const h = JSON.parse(ev.data);
    if (h.scope_id === state.activeScope) loadHotspots();
  });
}

// ------------------------------------------------------------------ mobile tabs
$$(".tabbar button").forEach((btn) => btn.addEventListener("click", () => {
  document.body.dataset.tab = btn.dataset.goto;
  $$(".tabbar button").forEach((b) => (b === btn ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
  history.replaceState(null, "", `#${btn.dataset.goto}`);
  window.scrollTo({ top: 0 });
}));
function initTab() {
  const tab = location.hash.slice(1);
  if (["targets", "feed", "hot"].includes(tab)) $(`.tabbar button[data-goto="${tab}"]`).click();
}

// ------------------------------------------------------------------ boot
(async function boot() {
  initTab();
  renderNotifyButton();
  await loadStatus();
  await Promise.all([loadKeywords(), loadAlerts(), loadScopes()]);
  pushTicker(state.view === "notified" ? state.alerts.slice(0, 8) : []);
  connect();
  setInterval(tickCountdown, 1000);
  setInterval(loadStatus, 30000);
  setInterval(() => { renderKeywords(); }, 60000); // refresh relative times
})();
