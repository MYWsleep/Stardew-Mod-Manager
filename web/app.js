/* ================= 星露谷 Mod 管理器 · 前端 ================= */
"use strict";

const S = {
  ready: false, state: null, mods: [], filter: "", view: "mods",
  browseSort: "downloads", browseQuery: "", browseItems: [],
  browseOffset: 0, browseTotal: 0, browseLoading: false, category: "",
  browseSrc: "nexus", cfItems: [], cfIndex: 0, cfTotal: 0, cfCat: 0, cfSeq: 0,
  about: null, discTimer: null, viewMode: "grid",
  pollTimer: null, activeTask: null,
  dlTasks: [], dlTimer: null,
  browseSeq: 0, scan: null, updates: {}, updatesAt: 0,
  appUpdate: null, appUpdateTask: null, appUpdatePoll: null, appUpdateInstaller: "",
};

/* 浏览页分类：Nexus 星露谷分类名 -> 中文名（顺序按常见度） */
const CATEGORIES = [
  ["", "全部"],
  ["Gameplay Mechanics", "玩法机制"],
  ["User Interface", "界面美化"],
  ["Expansions", "扩展内容"],
  ["Characters", "角色"],
  ["New Characters", "新增角色"],
  ["Portraits", "人物立绘"],
  ["Visuals and Graphics", "视觉画面"],
  ["Items", "物品道具"],
  ["Crops", "作物"],
  ["Fishing", "钓鱼"],
  ["Crafting", "制作合成"],
  ["Maps", "地图场景"],
  ["Buildings", "建筑"],
  ["Furniture", "家具"],
  ["Clothing", "服饰"],
  ["Livestock and Animals", "畜牧动物"],
  ["Pets / Horses", "宠物马匹"],
  ["Dialogue", "对话文本"],
  ["Events", "事件"],
  ["Locations", "地点"],
  ["Interiors", "室内装修"],
  ["Player", "玩家"],
  ["Audio", "音频"],
  ["Cheats", "作弊"],
  ["Modding Tools", "模组工具"],
  ["Miscellaneous", "其他杂项"],
];
function catLabel(v) {
  const hit = CATEGORIES.find(c => c[0] === v);
  return hit ? hit[1] : v;
}

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

/* ---------- 工具 ---------- */
function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function fmtBytes(n) {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB"];
  let i = 0, v = Number(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return v.toFixed(v >= 10 || i === 0 ? 0 : 1) + " " + u[i];
}
function fmtNum(n) {
  n = Number(n) || 0;
  if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(n);
}
function toast(msg, type) {
  const el = document.createElement("div");
  el.className = "toast" + (type ? " " + type : "");
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 240); }, type === "err" ? 5200 : 3200);
}

/* ---------- API ---------- */
async function api(method, ...args) {
  if (!window.pywebview || !window.pywebview.api) throw new Error("桥接未就绪");
  const fn = window.pywebview.api[method];
  if (typeof fn !== "function") throw new Error("未知接口: " + method);
  return await fn(...args);
}
async function safeApi(method, ...args) {
  try { return await api(method, ...args); }
  catch (e) { toast(String(e && e.message ? e.message : e), "err"); return { ok: false, error: String(e) }; }
}

/* ---------- 中文翻译（浏览列表 / 详情 / 我的 Mod 共用） ---------- */
const TR_CACHE = {};
const TR_FAIL = {};
const TR_FAIL_MS = 5 * 60 * 1000;

function wantCN() {
  return !(window.SMM_I18N && SMM_I18N.lang === "en");
}
function hasCJK(s) {
  return /[\u4e00-\u9fff]/.test(String(s || ""));
}
let trDown = false;
function setTrDown(v) {
  if (trDown === v) return;
  trDown = v;
  const el = $("#tr-note");
  if (el) el.hidden = !v || !wantCN();
}

async function trBatch(texts) {
  const now = Date.now();
  const need = [], seen = {};
  for (const t of texts) {
    const s = String(t || "").trim();
    if (!s || seen[s] || hasCJK(s) || s in TR_CACHE) continue;
    if (TR_FAIL[s] && now - TR_FAIL[s] < TR_FAIL_MS) continue;
    seen[s] = 1;
    need.push(s);
  }
  if (need.length) {
    const r = await safeApi("translate_texts", need.slice(0, 60));
    const got = (r && r.ok && r.map) ? r.map : null;
    let hit = 0;
    for (const s of need) {
      const v = got ? got[s] : "";
      if (v && v !== s) { TR_CACHE[s] = v; delete TR_FAIL[s]; hit++; }
      else TR_FAIL[s] = Date.now();
    }
    if (hit === 0 && need.length >= 3) setTrDown(true);
    else if (hit > 0) setTrDown(false);
  }
  return TR_CACHE;
}

async function translateBrowse(items) {
  if (!wantCN() || !items.length) return;
  const texts = [];
  for (const m of items) {
    // 只翻简介：mod 原名是搜索和对站依据，翻了反而对不上
    const s = (m.summary || "").slice(0, 200);
    if (s) texts.push(s);
  }
  const map = await trBatch(texts);
  const grid = $("#nexus-grid");
  if (!grid) return;
  for (const m of items) {
    const card = grid.querySelector('.nexus-card[data-mod-id="' + m.mod_id + '"]');
    if (!card) continue;
    const sum = (m.summary || "").slice(0, 200);
    const sEl = card.querySelector(".nexus-sum");
    const cs = sum ? map[sum] : "";
    if (sEl && cs && cs !== sum) { sEl.textContent = cs; sEl.title = sum; }
  }
}

async function translateDetailPane() {
  if (!wantCN()) return;
  const body = $("#drawer-body");
  if (!body) return;
  const els = [body.querySelector(".dc-title"), body.querySelector(".dc-desc"), body.querySelector(".dc-long")].filter(Boolean);
  const map = await trBatch(els.map(el => el.textContent));
  for (const el of els) {
    const raw = el.textContent;
    const cn = map[raw];
    if (cn && cn !== raw) { el.textContent = cn; el.title = raw; }
  }
  const note = $("#dc-tr");
  if (note) note.remove();
}

async function translateMyMods(scan) {
  if (!wantCN()) return;
  const mods = (scan && scan.mods) || S.mods || [];
  const byFolder = new Map();
  const texts = [];
  for (const m of mods) {
    byFolder.set(m.folder, m);
    if (m.description) texts.push(String(m.description).trim());
  }
  const map = await trBatch(texts);
  S.tr = Object.assign(S.tr || {}, map);
  const grid = $("#mod-grid");
  if (!grid) return;
  grid.querySelectorAll(".mod-card[data-detail]").forEach(card => {
    const m = byFolder.get(card.dataset.detail);
    if (!m) return;
    const dEl = card.querySelector(".mod-desc");
    const d = String(m.description || "").trim();
    const cd = d ? map[d] : "";
    if (dEl && cd && cd !== d) { dEl.textContent = cd; dEl.title = d; }
  });
}

/* ---------- 更新检查 ---------- */
function cloneScan() {
  if (!S.scan) return { mods: S.mods || [] };
  return Object.assign({}, S.scan, { mods: S.mods || [] });
}

function paintUpdateBadges() {
  const grid = $("#mod-grid");
  if (grid) {
    grid.querySelectorAll(".mod-card[data-detail]").forEach(card => {
      const folder = card.dataset.detail;
      const u = S.updates[folder];
      const head = card.querySelector(".mod-head");
      const acts = card.querySelector(".mod-actions");
      if (!u) {
        const b = card.querySelector(".upd-badge");
        if (b) b.remove();
        const bt = card.querySelector("[data-update]");
        if (bt) bt.remove();
        card.classList.remove("has-upd");
        return;
      }
      card.classList.add("has-upd");
      if (head && !head.querySelector(".upd-badge")) {
        const s = document.createElement("span");
        s.className = "upd-badge";
        s.title = "Nexus 最新版本 " + u.latest;
        s.textContent = "可更新 " + u.latest;
        head.appendChild(s);
      }
      if (acts && !acts.querySelector("[data-update]")) {
        const bt = document.createElement("button");
        bt.className = "btn primary sm";
        bt.setAttribute("data-update", folder);
        bt.textContent = "更新";
        bt.addEventListener("click", ev => { ev.stopPropagation(); updateMod(folder, bt); });
        const del = acts.querySelector("[data-del]");
        if (del) acts.insertBefore(bt, del);
        else acts.appendChild(bt);
      }
    });
  }
  const n = Object.keys(S.updates).length;
  const banner = $("#upd-banner");
  if (banner) {
    banner.hidden = n === 0;
    if (n) {
      banner.innerHTML = '<b>' + n + '</b> 个模组有新版本';
      const go = document.createElement("button");
      go.className = "btn ghost sm";
      go.textContent = "查看";
      go.addEventListener("click", () => switchView("downloads"));
      banner.appendChild(go);
    }
  }
}

function renderUpdatesPanel(data) {
  const p = $("#upd-panel");
  if (!p) return;
  const ups = (data && data.updates) || [];
  if (!ups.length) { p.hidden = true; p.innerHTML = ""; return; }
  p.hidden = false;
  const head = document.createElement("div");
  head.className = "upd-head";
  head.innerHTML = "<b>可更新的模组 (" + ups.length + ")</b><span>下载会走内置浏览器取授权</span>";
  const rows = ups.map(u => '<div class="upd-row"><div class="upd-info">' +
    '<div class="upd-name">' + esc(u.name) + '</div>' +
    '<div class="upd-sub">已安装 ' + esc(u.installed || "—") + ' → 最新 ' + esc(u.latest) + '</div></div>' +
    '<button class="btn primary sm" data-upd="' + esc(u.folder) + '">更新</button></div>').join("");
  p.innerHTML = "";
  p.appendChild(head);
  const box = document.createElement("div");
  box.innerHTML = rows;
  while (box.firstChild) p.appendChild(box.firstChild);
  p.querySelectorAll("[data-upd]").forEach(el => {
    el.addEventListener("click", () => updateMod(el.getAttribute("data-upd"), el));
  });
}

async function updateMod(folder, btn) {
  const old = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "准备中…"; }
  const r = await safeApi("update_mod", folder);
  if (btn) { btn.disabled = false; btn.textContent = old; }
  if (r && r.ok) {
    toast("已开始更新到 v" + (r.latest || "?") + "，去「下载」看进度", "ok");
    startDlPoll();
    switchView("downloads");
    refreshDownloads(true);
  } else {
    toast((r && r.error) || "更新失败", "err");
    if (r && r.error === "已经是最新版本") { S.updatesAt = 0; refreshUpdates(true); }
  }
}

async function refreshUpdates(force) {
  const now = Date.now();
  if (!force && S.updatesAt && now - S.updatesAt < 6 * 3600 * 1000) {
    paintUpdateBadges();
    return;
  }
  const r = await safeApi("check_updates", !!force);
  if (!r || r.ok === false) return;
  S.updates = {};
  for (const u of (r.updates || [])) S.updates[u.folder] = u;
  S.updatesAt = Date.now();
  paintUpdateBadges();
  renderUpdatesPanel(r);
}

/* ---------- 启动 ---------- */
async function boot() {
  try {
    const st = await api("get_state");
    S.state = st;
    applyState(st);
    refreshTranslate().then(r => { if (r && r.ok && r.state === "downloading") pollTranslate(); });
    const cache = st.mods_cache && st.mods_cache.data;
    if (cache) afterMods(cache);
    else await loadMods();
    if (st.browse_cache && (st.browse_cache.items || []).length) restoreBrowse(st.browse_cache);
    hideBoot();
    S.ready = true;
    loadAbout().then(() => setTimeout(() => showDisclaimer(false), 520));
  } catch (e) {
    const bt = $("#boot .boot-text");
    if (bt) bt.textContent = "启动失败：" + e;
    console.error(e);
    setTimeout(hideBoot, 1400);
  }
}
function hideBoot() {
  const b = $("#boot");
  if (b) { b.classList.add("hide"); setTimeout(() => b.remove(), 500); }
}
function applyState(st) {
  const cfg = st.config || {};
  const det = st.detect || {};
  const gp = cfg.game_path || "";
  const dot = $("#game-dot"), txt = $("#game-chip-text");
  if (st.game_valid) {
    dot.className = "dot ok";
    txt.textContent = gp.split(/[\/]/).filter(Boolean).pop() || "已就绪";
    txt.title = gp;
  } else {
    dot.className = "dot bad";
    txt.textContent = det.found ? "路径待确认" : "未找到游戏";
  }
  $("#set-game-path").value = gp;
  $("#set-api-key").value = cfg.has_api_key ? "••••••••••••••••" : "";
  const cfk = $("#set-cf-key");
  if (cfk) cfk.value = cfg.has_cf_key ? "••••••••••••••••" : "";
  $("#set-auto-backup").checked = !!cfg.auto_backup;
  $("#set-confirm-delete").checked = !!cfg.confirm_delete;
  const sm = st.smapi || {};
  $("#smapi-installed").textContent = sm.installed ? "已安装" : "未安装";
  $("#smapi-version").textContent = sm.version || "—";
  $("#smapi-latest").textContent = sm.latest || "—";
  const sp = $("#smapi-path");
  if (sp) sp.textContent = sm.path || (sm.installed ? "未知" : "未安装");
  const lang = cfg.lang === "en" ? "en" : "zh-CN";
  Array.from(document.querySelectorAll("#lang-seg .lang-opt")).forEach(b => b.classList.toggle("active", b.dataset.lang === lang));
  if (window.SMM_I18N) SMM_I18N.setLang(lang);
  applyViewMode(cfg.view_mode === "list" ? "list" : "grid");
  // 浏览不需要 API Key（GraphQL 公开查询），只有下载才需要
}

/* ---------- Mod 列表 ---------- */
async function loadMods() {
  const grid = $("#mod-grid");
  let sk = "";
  for (let i = 0; i < 6; i++) sk += `<div class="skeleton"></div>`;
  grid.innerHTML = sk;
  $("#mods-empty").hidden = true;
  $("#alert-list").innerHTML = "";
  const res = await safeApi("scan_mods");
  if (!res || res.ok === false) {
    grid.innerHTML = "";
    toast(res && res.error ? res.error : "扫描失败", "err");
    return;
  }
  afterMods(res);
  if (S.state) S.state.mods_cache = { ts: Math.floor(Date.now() / 1000), data: res };
}
function nexusText(raw, limit) {
  let t = String(raw || "");
  t = t.replace(/<br\s*\/?>/gi, "\n");
  t = t.replace(/\[\/?(?:b|i|u|s|url|img|quote|code|center|color|size|font|list|line|\*)[^\]]*\]/gi, "");
  t = t.replace(/<[^>]+>/g, "");
  t = t.replace(/&nbsp;/gi, " ").replace(/&amp;/gi, "&").replace(/&lt;/gi, "<")
       .replace(/&gt;/gi, ">").replace(/&quot;/gi, '"').replace(/&#0?39;/gi, "'");
  t = t.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  if (limit && t.length > limit) t = t.slice(0, limit).replace(/\s+\S*$/, "") + "…";
  return t;
}

function afterMods(scan) {
  S.mods = (scan && scan.mods) || [];
  S.scan = scan;
  renderMods(scan);
  refreshPrereq();
  refreshUpdates(false);
  translateMyMods(scan);
}

/* ---------- Mod 网格：增量渲染（卡片节点复用，筛选只切 hidden） ---------- */
const CARD_CACHE = new Map();

function modSig(m) {
  const deps = (m.dependencies || []).filter(d => d.required).length;
  return [m.enabled ? 1 : 0, m.name, m.version, m.author, m.unique_id, m.description,
    m.size_bytes, deps, m.nexus_id, m.path].join("\u0001");
}

function brokenSig(b) {
  return [b.kind, b.folder, b.reason, b.size_bytes, b.path].join("\u0001");
}

function htmlToEl(html, sig) {
  const box = document.createElement("div");
  box.innerHTML = html;
  const el = box.firstElementChild;
  if (el) el.dataset.sig = sig;
  return el;
}

function setText(sel, v) {
  const el = document.querySelector(sel);
  if (el && el.textContent !== String(v)) el.textContent = v;
}

function renderMods(scan) {
  const grid = $("#mod-grid");
  if (!grid) return;
  setupCardDelegation();
  const issues = scan.issues || [];
  const broken = scan.broken || [];
  const mods = S.mods || [];
  setText("#st-enabled", scan.enabled || 0);
  setText("#st-disabled", scan.disabled || 0);
  setText("#st-total", scan.total || 0);
  setText("#st-issues", issues.length + broken.length);
  setText("#nav-mod-count", scan.total || 0);

  const alertEl = $("#alert-list");
  if (alertEl) {
    const parts = [];
    for (const it of issues.slice(0, 4)) {
      const tag = it.type === "missing_dependency" ? "缺前置"
        : it.type === "missing_unique_id" ? "缺 UniqueID"
        : it.type === "duplicate_id" ? "ID 重复" : "需处理";
      parts.push('<div class="alert"><b>' + tag + '</b><span>' + esc(it.mod) + ' — ' + esc(it.detail) + '</span></div>');
    }
    for (const b of broken.slice(0, 3)) {
      parts.push('<div class="alert warn"><b>结构异常</b><span>' + esc(b.folder) + ' — ' + esc(b.reason) + '</span></div>');
    }
    const html = parts.join("");
    if (alertEl.innerHTML !== html) alertEl.innerHTML = html;
  }

  // loadMods 的骨架屏不是卡片，渲染真卡前先清掉，否则 6 张空卡会一直留在网格里
  grid.querySelectorAll(".skeleton").forEach(el => el.remove());
  grid.classList.toggle("list", S.viewMode === "list");
  const q = S.filter.trim().toLowerCase();
  const order = [];
  const want = new Set();
  let shown = 0;

  const put = (key, sig, gen, show) => {
    want.add(key);
    order.push(key);
    let rec = CARD_CACHE.get(key);
    if (!rec || rec.sig !== sig) {
      const el = htmlToEl(gen(), sig);
      if (rec && rec.el.parentNode) rec.el.replaceWith(el);
      else grid.appendChild(el);
      rec = { el: el, sig: sig };
      CARD_CACHE.set(key, rec);
    }
    // loadMods 用 innerHTML 换骨架屏会把缓存卡片摘出 DOM；sig 没变也要挂回去
    if (rec.el.parentNode !== grid) grid.appendChild(rec.el);
    if (rec.el.hidden !== !show) rec.el.hidden = !show;
    if (show) shown++;
  };

  for (const m of mods) {
    const trName = (S.tr && S.tr[m.name]) || "";
    const trDesc = (S.tr && S.tr[String(m.description || "").trim()]) || "";
    const hit = !q
      || (m.name || "").toLowerCase().includes(q)
      || (m.author || "").toLowerCase().includes(q)
      || (m.unique_id || "").toLowerCase().includes(q)
      || trName.toLowerCase().includes(q)
      || trDesc.toLowerCase().includes(q);
    put("m:" + m.folder, modSig(m), function () { return modCard(m); }, hit);
  }
  for (const b of broken) put("b:" + b.folder, brokenSig(b), function () { return brokenCard(b); }, true);

  for (const [key, rec] of CARD_CACHE) {
    if (!want.has(key)) { rec.el.remove(); CARD_CACHE.delete(key); }
  }
  let inOrder = true;
  let node = grid.firstElementChild;
  for (const key of order) {
    if (node !== CARD_CACHE.get(key).el) { inOrder = false; break; }
    node = node.nextElementSibling;
  }
  if (!inOrder) {
    const frag = document.createDocumentFragment();
    for (const key of order) frag.appendChild(CARD_CACHE.get(key).el);
    grid.appendChild(frag);
  }
  const empty = $("#mods-empty");
  if (empty) {
    empty.hidden = shown > 0;
    const filtering = !!q && mods.length > 0;
    const h3 = empty.querySelector("h3");
    const hp = empty.querySelector("p");
    if (h3) h3.textContent = filtering ? "没有匹配的 Mod" : "还没有安装任何 Mod";
    if (hp) hp.textContent = filtering ? "换个关键词试试，或清空搜索框" : "去「浏览 Mod」找点好玩的，或者直接拖入 zip 文件";
  }
}

function modCard(m) {
  const deps = (m.dependencies || []).filter(d => d.required).length;
  let meta = "";
  if (m.author) meta += `<span>by ` + esc(m.author) + `</span>`;
  if (m.unique_id) meta += `<span title="` + esc(m.unique_id) + `">· ` + esc(m.unique_id) + `</span>`;
  if (deps) meta += `<span>· ` + deps + ` 个前置</span>`;
  meta += `<span>· ` + fmtBytes(m.size_bytes) + `</span>`;
  let nexusBtn = "";
  if (m.nexus_id) {
    nexusBtn = `<button class="icon-btn" data-nexus="` + m.nexus_id + `" title="在 Nexus 打开"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><path d="M15 3h6v6"/><path d="M10 14L21 3"/></svg></button>`;
  }
  return `<div class="mod-card` + (m.enabled ? "" : " disabled") + `" data-detail="` + esc(m.folder) + `">`
    + `<div class="mod-head"><div class="mod-title">` + esc(m.name) + `</div>`
    + (m.version ? `<span class="mod-ver">` + esc(m.version) + `</span>` : "")
    + `</div>`
    + `<div class="mod-meta">` + meta + `</div>`
    + `<div class="mod-desc">` + esc(m.description || "（没有描述）") + `</div>`
    + `<div class="mod-actions">`
    + `<label class="switch"><input type="checkbox" data-toggle data-folder="` + esc(m.folder) + `" ` + (m.enabled ? "checked" : "") + ` /><span class="track"></span></label>`
    + `<span style="font-size:11.5px;color:var(--text-mute)">` + (m.enabled ? "启用中" : "已禁用") + `</span>`
    + `<div class="spacer"></div>`
    + nexusBtn
    + `<button class="icon-btn" data-open="` + esc(m.path) + `" title="打开文件夹"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg></button>`
    + `<button class="icon-btn danger" data-del="` + esc(m.folder) + `" title="移除"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg></button>`
    + `</div></div>`;
}

function brokenCard(b) {
  const tag = b.kind === "bad_manifest" ? "解析失败" : "异常";
  return `<div class="mod-card disabled">`
    + `<div class="mod-head"><div class="mod-title">` + esc(b.folder) + `</div><span class="mod-ver" style="background:rgba(224,101,92,.15);color:var(--red)">` + tag + `</span></div>`
    + `<div class="mod-meta"><span>` + fmtBytes(b.size_bytes) + `</span></div>`
    + `<div class="mod-desc">` + esc(b.reason) + `</div>`
    + `<div class="mod-actions"><div class="spacer"></div>`
    + `<button class="icon-btn" data-open="` + esc(b.path) + `" title="打开文件夹"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg></button>`
    + `<button class="icon-btn danger" data-del="` + esc(b.folder) + `" title="移除"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg></button>`
    + `</div></div>`;
}

/* 事件委托：卡片重建后无需重新绑定 */
function setupCardDelegation() {
  const grid = $("#mod-grid");
  if (!grid || grid.dataset.deleg === "1") return;
  grid.dataset.deleg = "1";

  grid.addEventListener("click", async (ev) => {
    const act = ev.target.closest("button, input, .switch, [data-toggle]");
    if (act) {
      const openEl = act.closest("[data-open]");
      if (openEl) { safeApi("open_path", openEl.getAttribute("data-open")); return; }
      const nx = act.closest("[data-nexus]");
      if (nx) { safeApi("open_url", "https://www.nexusmods.com/stardewvalley/mods/" + nx.getAttribute("data-nexus")); return; }
      const upd = act.closest("[data-update]");
      if (upd) { updateMod(upd.getAttribute("data-update"), upd); return; }
      const del = act.closest("[data-del]");
      if (del) { confirmDeleteMod(del.getAttribute("data-del")); return; }
      return;
    }
    const card = ev.target.closest(".mod-card[data-detail]");
    if (card) openModDetail(card.getAttribute("data-detail"));
  });

  grid.addEventListener("change", async (ev) => {
    const cb = ev.target.closest("[data-toggle]");
    if (!cb) return;
    const folder = cb.getAttribute("data-folder");
    const enabled = cb.checked;
    cb.disabled = true;
    const r = await safeApi("toggle_mod", folder, enabled);
    cb.disabled = false;
    if (r && r.ok) { toast((enabled ? "已启用 " : "已禁用 ") + folder, "ok"); await loadMods(); }
    else { cb.checked = !enabled; toast((r && r.error) || "操作失败", "err"); }
  });
}
/* ---------- Nexus 浏览 ---------- */
function setBrowseInfo(txt, spinning) {
  const el = $("#browse-info");
  if (!el) return;
  el.innerHTML = (spinning ? '<span class="spinner"></span>' : "") + "<span>" + esc(txt) + "</span>";
}

async function loadBrowse(reset) {
  if (S.browseSrc === "curseforge") return loadCFBrowse(reset);
  if (S.browseLoading && !reset) return;
  const grid = $("#nexus-grid");
  if (reset) {
    S.browseOffset = 0;
    S.browseItems = [];
    if (S.browseItems.length) {
      grid.classList.add("stale");
    } else if (!grid.querySelector(".nexus-card")) {
      let sk = "";
      for (let i = 0; i < 8; i++) sk += '<div class="skeleton" style="height:250px"></div>';
      grid.innerHTML = sk;
    } else {
      grid.classList.add("stale");
    }
    $("#nexus-empty").hidden = true;
  }
  S.browseLoading = true;
  setBrowseInfo("正在从 Nexus 读取…", true);

  const seq = ++S.browseSeq;
  const q = (S.browseQuery || "").trim();
  const res = await safeApi("nexus_browse", q, S.browseSort, S.browseOffset, 24, S.category);
  if (seq !== S.browseSeq) { S.browseLoading = false; return; }
  S.browseLoading = false;
  grid.classList.remove("stale");

  if (!res || res.ok === false) {
    if (reset) grid.innerHTML = "";
    $("#nexus-empty-title").textContent = "加载失败";
    $("#nexus-empty-text").textContent = (res && res.error) || "请检查网络";
    $("#nexus-empty").hidden = false;
    setBrowseInfo("加载失败");
    return;
  }

  const items = res.items || [];
  S.browseTotal = res.total || 0;
  S.browseOffset = (res.offset || 0) + items.length;

  if (reset) {
    S.browseItems = items;
    grid.innerHTML = items.map(nexusCard).join("");
  } else {
    S.browseItems = S.browseItems.concat(items);
    const frag = document.createElement("div");
    frag.innerHTML = items.map(nexusCard).join("");
    while (frag.firstChild) grid.appendChild(frag.firstChild);
  }
  bindNexusCards();
  translateBrowse(items);

  $("#nexus-empty").hidden = items.length > 0;
  if (!items.length) {
    $("#nexus-empty-title").textContent = q ? "没有搜到结果" : "没有数据";
    $("#nexus-empty-text").textContent = q
      ? "换个英文关键词试试，比如 fishing、tractor、automate"
      : "稍后再试";
  }
  $("#load-more-wrap").hidden = true;
  updateBrowseInfo();
}

/* ---------- CurseForge：第二个搜索源 ---------- */
const CF_SORT_MAP = { downloads: "downloads", endorsements: "popularity", updated: "updated", new: "released" };
const SORT_LABEL = {
  nexus: { downloads: "最热门", endorsements: "最多推荐", updated: "最近更新", new: "最新发布" },
  curseforge: { downloads: "下载最多", endorsements: "最热门", updated: "最近更新", new: "最新发布" },
};
let CF_CATS = null;

function paintSortTabs() {
  const map = SORT_LABEL[S.browseSrc] || SORT_LABEL.nexus;
  $$("#browse-sort .tab").forEach(x => {
    if (map[x.dataset.sort]) x.textContent = map[x.dataset.sort];
    x.classList.toggle("active", x.dataset.sort === S.browseSort);
  });
}

function switchBrowseSrc(src) {
  const next = src === "curseforge" ? "curseforge" : "nexus";
  if (next === S.browseSrc) return;
  S.browseSrc = next;
  $$("#browse-src .src-tab").forEach(x => x.classList.toggle("active", x.dataset.src === next));
  S.browseSort = "downloads";
  S.browseQuery = "";
  S.browseOffset = 0; S.browseTotal = 0; S.browseItems = [];
  S.cfItems = []; S.cfIndex = 0; S.cfTotal = 0; S.cfCat = 0;
  S.browseSeq++; S.cfSeq++;
  S.browseLoading = false;
  const si = $("#nexus-search");
  if (si) {
    si.value = "";
    si.placeholder = next === "curseforge"
      ? "搜索 CurseForge（英文关键词更准）"
      : "搜索模组（用英文关键词，如 fishing）";
  }
  const grid = $("#nexus-grid");
  if (grid) { grid.innerHTML = ""; grid.classList.toggle("cf-mode", next === "curseforge"); }
  const ne = $("#nexus-empty");
  if (ne) ne.hidden = true;
  const lm = $("#load-more-wrap");
  if (lm) lm.hidden = true;
  paintSortTabs();
  renderCats();
  loadBrowse(true);
}

async function loadCFBrowse(reset) {
  const grid = $("#nexus-grid");
  if (!grid) return;
  if (S.browseLoading && !reset) return;
  const seq = ++S.cfSeq;
  if (reset) {
    S.cfItems = [];
    S.cfIndex = 0;
    let sk = "";
    for (let i = 0; i < 8; i++) sk += '<div class="skeleton" style="height:210px"></div>';
    grid.innerHTML = sk;
    const ne = $("#nexus-empty");
    if (ne) ne.hidden = true;
  }
  S.browseLoading = true;
  setBrowseInfo("正在从 CurseForge 读取…", true);

  const q = (S.browseQuery || "").trim();
  const r = await safeApi("cf_search", q, CF_SORT_MAP[S.browseSort] || "downloads", reset ? 0 : S.cfIndex, 20, S.cfCat || 0);
  if (seq !== S.cfSeq || S.browseSrc !== "curseforge") { S.browseLoading = false; return; }
  S.browseLoading = false;

  if (!r || !r.ok) {
    if (r && r.need_key) {
      grid.innerHTML = "";
      const ne = $("#nexus-empty");
      if (ne) ne.hidden = false;
      $("#nexus-empty-title").textContent = "还没填 CurseForge API Key";
      $("#nexus-empty-text").textContent = "去「设置 → CurseForge API Key」填一个，免费的";
      setBrowseInfo("缺少 CurseForge API Key");
      return;
    }
    if (reset) grid.innerHTML = "";
    const ne = $("#nexus-empty");
    if (ne) ne.hidden = false;
    $("#nexus-empty-title").textContent = "加载失败";
    $("#nexus-empty-text").textContent = (r && r.error) || "请检查网络";
    setBrowseInfo("加载失败");
    return;
  }

  const items = r.items || [];
  S.cfItems = reset ? items : S.cfItems.concat(items);
  S.cfIndex = S.cfItems.length;
  S.cfTotal = r.total || S.cfItems.length;
  grid.innerHTML = S.cfItems.map(cfCard).join("");
  bindCFCards();

  const ne = $("#nexus-empty");
  if (ne) ne.hidden = S.cfItems.length > 0;
  if (!S.cfItems.length) {
    $("#nexus-empty-title").textContent = q ? "没有搜到结果" : "没有数据";
    $("#nexus-empty-text").textContent = q ? "换个英文关键词试试，比如 tractor" : "稍后再试";
  }
  const lm = $("#load-more-wrap");
  if (lm) lm.hidden = !(S.cfItems.length && S.cfItems.length < S.cfTotal);
  updateCFInfo();
}

function updateCFInfo() {
  const parts = [];
  parts.push(S.browseQuery ? "CurseForge 搜索「" + S.browseQuery + "」" : "CurseForge 全部模组");
  if (S.cfCat) parts.push("已筛分类");
  parts.push("共 " + Number(S.cfTotal || 0).toLocaleString() + " 个");
  parts.push("已显示 " + S.cfItems.length);
  setBrowseInfo(parts.join(" · "));
}

function cfCard(m, i) {
  const logo = m.logo
    ? '<img class="cf-logo" src="' + esc(m.logo) + '" alt="" loading="lazy" onerror="this.style.visibility=\'hidden\'" />'
    : '<span class="cf-logo"></span>';
  return '<div class="nexus-card cf-card" data-cf-i="' + i + '">' +
    '<div class="cf-head">' + logo +
      '<div class="cf-titles">' +
        '<div class="nexus-title">' + esc(m.name) + '</div>' +
        '<div class="cf-author">' + esc(m.author || "未知作者") + (m.updated ? " · " + esc(m.updated) : "") + '</div>' +
      '</div>' +
    '</div>' +
    '<div class="nexus-body">' +
      '<div class="nexus-sum">' + esc(m.summary || "") + '</div>' +
      '<div class="nexus-foot">' +
        '<span class="dl">↓ ' + fmtNum(m.downloads || 0) + '</span>' +
        '<span class="cf-acts">' +
          '<button class="btn ghost sm" data-cf-files="' + i + '">选版本</button>' +
          '<button class="btn sm primary" data-cf-install="' + i + '">装最新</button>' +
        '</span>' +
      '</div>' +
      '<div class="cf-slot" data-cf-slot="' + i + '"></div>' +
    '</div>' +
  '</div>';
}

function bindCFCards() {
  const grid = $("#nexus-grid");
  if (!grid) return;

  grid.querySelectorAll("[data-cf-install]").forEach(b => {
    b.addEventListener("click", async () => {
      const m = S.cfItems[Number(b.getAttribute("data-cf-install"))];
      if (!m) return;
      const old = b.textContent;
      b.disabled = true;
      b.textContent = "入队中…";
      const r = await safeApi("cf_install", m.id, 0, m.name);
      b.disabled = false;
      b.textContent = old;
      if (r && r.ok) {
        toast("已加入下载队列：" + m.name, "ok");
        startDlPoll();
        refreshDownloads(true);
      } else {
        toast((r && r.error) || "装不了这个", "err");
      }
    });
  });

  grid.querySelectorAll("[data-cf-files]").forEach(b => {
    b.addEventListener("click", async () => {
      const i = Number(b.getAttribute("data-cf-files"));
      const m = S.cfItems[i];
      const slot = grid.querySelector('[data-cf-slot="' + i + '"]');
      if (!m || !slot) return;
      if (slot.innerHTML) { slot.innerHTML = ""; b.textContent = "选版本"; return; }
      slot.innerHTML = '<div class="cf-loading">正在读文件列表…</div>';
      const r = await safeApi("cf_files", m.id, 0, 20);
      if (!r || !r.ok) {
        slot.innerHTML = '<div class="cf-loading">' + esc((r && r.error) || "读不到") + '</div>';
        return;
      }
      const files = r.files || [];
      if (!files.length) {
        slot.innerHTML = '<div class="cf-loading">这个模组还没传过文件</div>';
        return;
      }
      slot.innerHTML = files.map((f, j) =>
        '<div class="cf-file">' +
          '<div class="cf-file-main">' +
            '<div class="cf-file-name">' + esc(f.name || f.file_name) + '</div>' +
            '<div class="cf-file-meta">' + esc(f.date || "") + ' · ' + fmtBytes(f.size || 0) + '</div>' +
          '</div>' +
          '<button class="btn sm" data-cf-pick="' + i + ':' + j + '">装</button>' +
        '</div>'
      ).join("");
      b.textContent = "收起";
      slot.querySelectorAll("[data-cf-pick]").forEach(fb => {
        fb.addEventListener("click", async () => {
          const parts = fb.getAttribute("data-cf-pick").split(":");
          const mm = S.cfItems[Number(parts[0])];
          const ff = files[Number(parts[1])];
          if (!mm || !ff) return;
          fb.disabled = true;
          const res = await safeApi("cf_install", mm.id, ff.id, mm.name);
          fb.disabled = false;
          if (res && res.ok) { toast("已加入下载队列", "ok"); startDlPoll(); refreshDownloads(true); }
          else toast((res && res.error) || "下载失败", "err");
        });
      });
    });
  });
}

async function renderCFCats(bar) {
  bar.classList.add("cf-cats");
  if (CF_CATS === null) {
    bar.innerHTML = '<span class="cat-chip">分类加载中…</span>';
    const r = await safeApi("cf_categories");
    if (!r || !r.ok) { bar.innerHTML = ""; return; }
    CF_CATS = r.categories || [];
  }
  const list = [{ id: 0, name: "全部" }].concat(CF_CATS);
  bar.innerHTML = list.map(c =>
    '<button class="cat-chip' + ((S.cfCat || 0) === c.id ? " active" : "") + '" data-cfcat="' + c.id + '">' + esc(c.name) + '</button>'
  ).join("");
  bar.querySelectorAll("[data-cfcat]").forEach(el => {
    el.addEventListener("click", () => {
      S.cfCat = Number(el.getAttribute("data-cfcat"));
      bar.querySelectorAll("[data-cfcat]").forEach(c =>
        c.classList.toggle("active", Number(c.getAttribute("data-cfcat")) === S.cfCat));
      loadCFBrowse(true);
    });
  });
}

function updateBrowseInfo(suffix) {
  const parts = [];
  parts.push(S.browseQuery ? "搜索「" + S.browseQuery + "」" : "全部模组");
  if (S.category) parts.push("分类「" + catLabel(S.category) + "」");
  parts.push("共 " + S.browseTotal.toLocaleString() + " 个");
  parts.push("已显示 " + S.browseItems.length);
  if (suffix) parts.push(suffix);
  setBrowseInfo(parts.join(" · "));
}

function renderCats() {
  const bar = $("#cat-bar");
  if (!bar) return;
  if (S.browseSrc === "curseforge") { renderCFCats(bar); return; }
  bar.classList.remove("cf-cats");
  bar.innerHTML = CATEGORIES.map(([v, label]) =>
    '<button class="cat-chip' + (S.category === v ? " active" : "") + '" data-cat="' + esc(v) + '">' + esc(label) + '</button>'
  ).join("");
  bar.querySelectorAll("[data-cat]").forEach(el => {
    el.addEventListener("click", () => {
      const v = el.getAttribute("data-cat") || "";
      if (v === S.category) return;
      S.category = v;
      bar.querySelectorAll(".cat-chip").forEach(c => c.classList.toggle("active", c.getAttribute("data-cat") === v));
      loadBrowse(true);
    });
  });
}

function bindNexusCards() {
  const grid = $("#nexus-grid");
  grid.querySelectorAll("[data-mod-id]").forEach(el => {
    if (el.dataset.bound) return;
    el.dataset.bound = "1";
    el.addEventListener("click", () => openDetail(el.getAttribute("data-mod-id")));
  });
}

function nexusCard(m) {
  const thumb = m.thumb_url || m.picture_url || "";
  const img = thumb
    ? `style="background-image:url('${esc(thumb)}')"`
    : "";
  const glyph = thumb ? "" : "🌱";
  const sum = (m.summary || "").slice(0, 200);
  const cat = m.category ? `<span class="cat-chip">${esc(m.category)}</span>` : "";
  return `<div class="nexus-card" data-mod-id="${m.mod_id}">
    <div class="nexus-thumb" ${img}>${glyph}</div>
    <div class="nexus-body">
      <div class="nexus-title" data-cn-name="${esc(m.name)}">${esc(m.name)}</div>
      <div class="nexus-sum" data-cn-sum="${esc(sum)}">${esc(sum)}</div>
      <div class="nexus-foot">
        <span class="dl">↓ ${fmtNum(m.mod_downloads)}</span>
        <span>♥ ${fmtNum(m.endorsement_count)}</span>
        ${cat}
        <span style="margin-left:auto">${esc(m.version || "")}</span>
      </div>
    </div>
  </div>`;
}

async function openDetail(modId) {
  $("#drawer-mask").hidden = false;
  $("#drawer").hidden = false;
  $("#drawer-body").innerHTML = '<div class="skeleton" style="height:170px"></div>';
  const res = await safeApi("nexus_detail", Number(modId));
  if (!res || res.ok === false) {
    $("#drawer-body").innerHTML = '<p class="dc-desc">加载失败：' + esc((res && res.error) || "未知错误") + "</p>";
    return;
  }
  const m = res.mod, files = res.files || [];
  const pills = [];
  pills.push('<span class="pill"><i>↓</i>' + fmtNum(m.mod_downloads) + "</span>");
  pills.push('<span class="pill"><i>♥</i>' + fmtNum(m.endorsement_count) + "</span>");
  if (m.version) pills.push('<span class="pill">v' + esc(m.version) + "</span>");
  if (m.category) pills.push('<span class="pill cat">' + esc(m.category) + "</span>");
  let fileRows = "";
  for (const f of files.slice(0, 14)) {
    fileRows += '<div class="file-row">' +
      '<div class="file-info"><div class="file-name">' + esc(f.name) +
      (f.is_primary ? ' <span class="file-badge">主文件</span>' : "") + "</div>" +
      '<div class="file-sub">' + esc(f.version || "") + " · " + fmtBytes((f.size_kb || 0) * 1024) + "</div></div>" +
      '<button class="btn primary sm" data-fname="' + esc(f.name) + '" data-install="' + f.file_id + '">下载并安装</button></div>';
  }
  if (!fileRows) fileRows = '<p class="dc-desc">没有可下载文件</p>';
  const desc = String(m.summary || "").trim();
  const long = nexusText(m.description, 4000);
  $("#drawer-body").innerHTML =
    '<div class="dc-hero"></div>' +
    '<div class="dc-head"><div class="dc-title">' + esc(m.name) + "</div>" +
    '<div class="dc-by">by <b>' + esc(m.author || "未知作者") + "</b>" +
    (wantCN() ? '<span id="dc-tr">翻译中…</span>' : "") + "</div></div>" +
    '<div class="dc-pills">' + pills.join("") + "</div>" +
    (desc ? '<div class="dc-desc">' + esc(desc) + "</div>" : "") +
    (long ? '<div class="dc-section-title">模组简介</div><div class="dc-long">' + esc(long) + "</div>" : "") +
    '<div class="dc-section-title">文件 (' + files.length + ")</div>" +
    '<div id="file-list">' + fileRows + "</div>" +
    '<div class="drawer-acts"><button class="btn ghost" id="btn-open-nexus">在 Nexus 网页打开</button></div>';
  const heroEl = $("#drawer-body").querySelector(".dc-hero");
  if (heroEl && m.picture_url) heroEl.style.backgroundImage = "url(" + JSON.stringify(m.picture_url) + ")";
  const on = $("#btn-open-nexus");
  if (on) on.addEventListener("click", () => safeApi("open_url", m.nexus_url));
  $("#drawer-body").querySelectorAll("[data-install]").forEach(el => {
    el.addEventListener("click", async () => {
      const old = el.textContent;
      el.disabled = true;
      el.textContent = "取授权中…";
      const mid = Number(modId);
      const fid = Number(el.getAttribute("data-install") || 0);
      const fname = el.getAttribute("data-fname") || "";
      const r = await safeApi("install_via_browser", mid, m.name, fid, fname);
      el.disabled = false;
      el.textContent = old;
      startDlPoll();
      await refreshDownloads(true);
      switchView("downloads");
      if (r && r.ok) {
        const wait = r.cf_waited ? "（人机验证等了 " + Math.round(r.cf_waited) + " 秒）" : "";
        toast("已取到授权链接，开始下载" + wait, "ok");
      } else if (r && r.need_verify) {
        toast("Nexus 人机验证没通过，窗口已弹出，请在窗口里点一下验证框再点「重新抓取」", "err");
      } else {
        toast((r && r.error) || "没能抓到下载授权，点「重新抓取」再试一次", "err");
      }
    });
  });
  translateDetailPane();
}

function closeDrawer() {
  $("#drawer-mask").hidden = true;
  $("#drawer").hidden = true;
}

/* ---------- 已安装 Mod 详情 ---------- */
function openModDetail(folder) {
  const m = (S.mods || []).find(x => x.folder === folder);
  if (!m) return;
  const deps = m.dependencies || [];
  const cells = [
    ["文件夹", m.folder],
    ["版本", m.version || "—"],
    ["作者", m.author || "—"],
    ["ID", m.unique_id || "—"],
    ["大小", fmtBytes(m.size_bytes)],
    ["状态", m.enabled ? "启用中" : "已禁用"],
  ];
  const depRows = deps.length
    ? deps.map(d => '<div class="dep-row"><span>' + esc(d.unique_id) + "</span><em>" + (d.required ? "必需" : "可选") + "</em></div>").join("")
    : '<p class="dc-desc">没有声明前置</p>';
  $("#drawer-mask").hidden = false;
  $("#drawer").hidden = false;
  $("#drawer-body").innerHTML =
    '<div class="md-head"><div class="md-kicker">已安装模组</div>' +
    '<div class="dc-title">' + esc(m.name) + "</div>" +
    '<div class="dc-by">by <b>' + esc(m.author || "未知作者") + "</b></div></div>" +
    '<div class="md-grid">' + cells.map(([k, v]) => '<div class="md-cell"><span>' + k + "</span><b>" + esc(v) + "</b></div>").join("") + "</div>" +
    '<div class="dc-section-title">描述</div><div class="dc-desc">' + esc(m.description || "（没有描述）") + "</div>" +
    '<div class="dc-section-title">前置依赖 (' + deps.length + ")</div>" + depRows +
    '<div class="dc-section-title">路径</div><div class="md-path">' + esc(m.path) + "</div>" +
    '<div class="drawer-acts"><button class="btn ghost" id="md-open">打开文件夹</button>' +
    (m.nexus_id ? '<button class="btn ghost" id="md-nexus">在 Nexus 打开</button>' : "") + "</div>";
  const bo = $("#md-open");
  if (bo) bo.addEventListener("click", () => safeApi("open_path", m.path));
  const bn = $("#md-nexus");
  if (bn) bn.addEventListener("click", () => safeApi("open_url", "https://www.nexusmods.com/stardewvalley/mods/" + m.nexus_id));
  translateDetailPane();
}

/* ---------- 视图模式（网格 / 列表）---------- */
function applyViewMode(mode) {
  S.viewMode = mode === "list" ? "list" : "grid";
  const grid = $("#mod-grid");
  if (grid) grid.classList.toggle("list", S.viewMode === "list");
  const g = $("#vm-grid"), l = $("#vm-list");
  if (g) g.classList.toggle("active", S.viewMode === "grid");
  if (l) l.classList.toggle("active", S.viewMode === "list");
}

function setViewMode(mode) {
  applyViewMode(mode);
  safeApi("save_settings", { view_mode: S.viewMode });
}

/* ---------- 恢复上次浏览缓存 ---------- */
function restoreBrowse(cache) {
  if (S.browseSrc === "curseforge") return;
  const items = cache.items || [];
  if (!items.length) return;
  S.browseItems = items;
  S.browseTotal = cache.total || items.length;
  S.browseOffset = cache.count || items.length;
  S.browseQuery = cache.query || "";
  S.browseSort = cache.sort || "downloads";
  S.category = cache.category || "";
  const si = $("#nexus-search");
  if (si) si.value = S.browseQuery;
  $$("#browse-sort .tab").forEach(x => x.classList.toggle("active", x.dataset.sort === S.browseSort));
  renderCats();
  $("#nexus-grid").innerHTML = items.map(nexusCard).join("");
  bindNexusCards();
  translateBrowse(items);
  const ne = $("#nexus-empty");
  if (ne) ne.hidden = true;
  updateBrowseInfo("上次结果");
}

/* ---------- 玻璃弹窗：免责声明 / 使用说明 ---------- */
function modalData(kind) {
  const a = S.about || {};
  const en = (window.SMM_I18N && SMM_I18N.lang) === "en";
  if (kind === "disc") return (en && (a.disclaimer_en || []).length) ? a.disclaimer_en : (a.disclaimer || []);
  return (en && (a.guide_en || []).length) ? a.guide_en : (a.guide_zh || []);
}

function paintModal(kind) {
  const isDisc = kind === "disc";
  const body = $(isDisc ? "#disc2-body" : "#guide2-body");
  if (!body) return;
  const tl = $("#disc2-title");
  if (tl && window.SMM_I18N) tl.textContent = SMM_I18N.lang === "en" ? "Disclaimer" : "免责声明";
  const data = modalData(kind);
  if (!data.length) { body.innerHTML = '<p class="gm-empty">内容还没准备好，请稍后再试</p>'; return; }
  body.innerHTML = data.map((item, i) => {
    const title = Array.isArray(item) ? item[0] : (item.title || "");
    const text = Array.isArray(item) ? item[1] : (item.body || "");
    const paras = Array.isArray(text) ? text : [text];
    const idx = isDisc ? String(i + 1).padStart(2, "0") : String(i + 1);
    return '<div class="gm-item"><div class="gm-idx">' + idx + '</div><div class="gm-text"><b>' + esc(title) + "</b>" +
      paras.map(p => "<p>" + esc(p) + "</p>").join("") + "</div></div>";
  }).join("");
  body.scrollTop = 0;
}

async function openGlass(kind) {
  const info = S.about || await loadAbout();
  if (!info) return;
  paintModal(kind);
  const mask = $(kind === "disc" ? "#disc2-mask" : "#guide2-mask");
  if (!mask) return;
  mask.hidden = false;
  requestAnimationFrame(() => mask.classList.add("show"));
}

function closeGlass(kind) {
  const masks = kind ? [$(kind === "disc" ? "#disc2-mask" : "#guide2-mask")] : [$("#disc2-mask"), $("#guide2-mask")];
  for (const mk of masks) {
    if (!mk) continue;
    mk.classList.remove("show");
    setTimeout(() => { mk.hidden = true; }, 220);
  }
}

window.onLangApplied = function () {
  renderCats();
  if (S.browseItems.length) updateBrowseInfo();
  const d = $("#disc2-mask"), g = $("#guide2-mask");
  if (d && !d.hidden) paintModal("disc");
  if (g && !g.hidden) paintModal("guide");
};

/* ---------- 任务进度 ---------- */
function startPolling(task) {
  if (!task || !task.id) return;
  S.activeTask = task.id;
  const bar = $("#taskbar");
  bar.hidden = false;
  $("#task-label").textContent = task.label || "处理中…";
  $("#task-fill").style.width = "0%";
  $("#task-pct").textContent = "0%";
  const cbtn = $("#task-cancel");
  if (cbtn) {
    cbtn.hidden = false;
    cbtn.disabled = false;
    cbtn.textContent = "取消";
    cbtn.onclick = async () => {
      cbtn.disabled = true;
      cbtn.textContent = "取消中…";
      const res = await safeApi("cancel_task", S.activeTask);
      if (!res || !res.ok) {
        cbtn.disabled = false;
        cbtn.textContent = "取消";
        toast((res && res.error) || "取消失败", "err");
      }
    };
  }
  if (S.pollTimer) clearInterval(S.pollTimer);
  S.pollTimer = setInterval(async () => {
    const r = await safeApi("task_status", S.activeTask);
    const t = r && r.task;
    if (!t) return;
    const pct = t.total ? t.percent : (t.status === "running" ? 0 : 100);
    $("#task-fill").style.width = Math.max(0, Math.min(100, pct)) + "%";
    $("#task-pct").textContent = t.total ? (pct.toFixed(0) + "%") : (t.status === "running" ? "…" : "100%");
    if (t.status !== "running") {
      clearInterval(S.pollTimer);
      S.pollTimer = null;
      setTimeout(() => { bar.hidden = true; }, 1400);
      if (cbtn) cbtn.hidden = true;
      if (t.status === "ok") { toast("安装完成：" + t.label, "ok"); await loadMods(); }
      else if (t.status === "cancelled") {
        const en = window.SMM_I18N && SMM_I18N.lang === "en";
        toast((en ? "Cancelled: " : "已取消：") + t.label +
              (en ? " (unfinished file deleted)" : "（没下完的文件已删掉）"), "ok");
        refreshDownloads(true);
      } else toast("失败：" + (t.error || "未知错误"), "err");
    }
  }, 600);
}
/* ---------- 下载页 ---------- */
const DL_STATUS_TEXT = {
  queued: "排队中", running: "下载中", waiting: "等待授权",
  ok: "已完成", error: "失败", cancelled: "已取消",
};
const DL_KIND_TEXT = {
  nexus: "Premium 直下", nxm: "浏览器授权", nxm_wait: "待授权", manual: "本地",
};

function fmtSpeed(bps) {
  if (!bps) return "";
  return fmtBytes(bps) + "/s";
}
function fmtEta(sec) {
  if (!sec || sec <= 0) return "";
  if (sec < 60) return sec + " 秒";
  if (sec < 3600) return Math.floor(sec / 60) + " 分 " + (sec % 60) + " 秒";
  return Math.floor(sec / 3600) + " 小时";
}

async function refreshDownloads(silent) {
  const r = await safeApi("download_queue");
  if (!r || r.ok === false) {
    if (!silent) toast((r && r.error) || "读取队列失败", "err");
    return;
  }
  S.dlTasks = r.tasks || [];
  renderDownloads(r.counts || {});
}

/* 下载列表：按 task id 增量复用，只有内容真变了才重建那一张卡 */
const DL_CACHE = new Map();

function dlSig(t) {
  const sub = t.sub ? [t.sub.done, t.sub.total, t.sub.label].join("/") : "";
  return [t.status, t.percent, t.done, t.total, t.speed, t.eta, t.step, t.error,
    t.cancelled ? 1 : 0, t.label, sub, (t.steps || []).join("|")].join("\u0001");
}

function paintDlBadge(n) {
  const el = $("#nav-dl-count");
  if (!el) return;
  el.style.display = n ? "" : "none";
  const txt = n ? String(n) : "";
  if (el.textContent !== txt) el.textContent = txt;
}
function setupDlDelegation() {
  const list = $("#dl-list");
  if (!list || list.dataset.deleg === "1") return;
  list.dataset.deleg = "1";
  list.addEventListener("click", async (ev) => {
    const cancel = ev.target.closest("[data-cancel]");
    if (cancel) {
      cancel.disabled = true;
      cancel.textContent = "取消中…";
      const r2 = await safeApi("cancel_task", cancel.getAttribute("data-cancel"));
      if (r2 && r2.ok) {
        toast(r2.cancelling ? "正在取消，未下载完的文件会被删掉" : "已取消，未下载完的文件已删除", "ok");
        refreshDownloads(true);
      } else {
        cancel.disabled = false;
        cancel.textContent = "取消";
        toast((r2 && r2.error) || "取消失败", "err");
      }
      return;
    }
    const retry = ev.target.closest("[data-retry]");
    if (retry) {
      const r2 = await safeApi("retry_task", retry.getAttribute("data-retry"));
      if (r2 && r2.ok) { toast("已重新排队", "ok"); refreshDownloads(true); }
      else toast((r2 && r2.error) || "重试失败", "err");
      return;
    }
    const del = ev.target.closest("[data-del]");
    if (del) { confirmDelete(del.getAttribute("data-del")); return; }
    const nx = ev.target.closest("[data-open-nexus]");
    if (nx) { safeApi("open_url", nx.getAttribute("data-open-nexus")); return; }
    const wp = ev.target.closest("[data-wait-page]");
    if (wp) { safeApi("open_url", wp.getAttribute("data-wait-page")); }
  });
}

function renderDownloads(counts) {
  const list = $("#dl-list");
  const empty = $("#dl-empty");
  const summary = $("#dl-summary");
  const foot = $("#dl-foot");
  if (!list) return;

  const tasks = S.dlTasks || [];
  paintDlBadge((counts.running || 0) + (counts.queued || 0) + (counts.waiting || 0));

  if (!tasks.length) {
    if (list.firstElementChild) list.innerHTML = "";
    DL_CACHE.clear();
    if (empty) empty.hidden = false;
    if (summary) summary.innerHTML = "";
    if (foot) foot.hidden = true;
    return;
  }
  if (empty) empty.hidden = true;

  if (summary) {
    const chips = [];
    if (counts.running) chips.push('<span class="dl-chip run"><b>' + counts.running + '</b> 下载中</span>');
    if (counts.queued) chips.push('<span class="dl-chip"><b>' + counts.queued + '</b> 排队</span>');
    if (counts.waiting) chips.push('<span class="dl-chip wait"><b>' + counts.waiting + '</b> 等待授权</span>');
    if (counts.ok) chips.push('<span class="dl-chip"><b>' + counts.ok + '</b> 已完成</span>');
    if (counts.error) chips.push('<span class="dl-chip err"><b>' + counts.error + '</b> 失败</span>');
    const html = chips.join("");
    if (summary.innerHTML !== html) summary.innerHTML = html;
  }
  if (foot) foot.hidden = !(counts.ok || counts.error || counts.cancelled);

  setupDlDelegation();
  const want = new Set();
  const order = [];
  for (const t of tasks) {
    const key = String(t.id);
    want.add(key);
    order.push(key);
    const sig = dlSig(t);
    let rec = DL_CACHE.get(key);
    if (!rec || rec.sig !== sig) {
      const el = htmlToEl(dlCard(t), sig);
      if (rec && rec.el.parentNode) rec.el.replaceWith(el);
      else list.appendChild(el);
      rec = { el: el, sig: sig };
      DL_CACHE.set(key, rec);
    }
  }
  for (const [key, rec] of DL_CACHE) {
    if (!want.has(key)) { rec.el.remove(); DL_CACHE.delete(key); }
  }
  let inOrder = true;
  let node = list.firstElementChild;
  for (const key of order) {
    if (node !== DL_CACHE.get(key).el) { inOrder = false; break; }
    node = node.nextElementSibling;
  }
  if (!inOrder) {
    const frag = document.createDocumentFragment();
    for (const key of order) frag.appendChild(DL_CACHE.get(key).el);
    list.appendChild(frag);
  }
  paintDlProgress();
}

/* 运行中的卡片只更新进度条宽度与百分比文字，避免整块重排 */
function paintDlProgress() {
  for (const [key, rec] of DL_CACHE) {
    const t = (S.dlTasks || []).find(x => String(x.id) === key);
    if (!t) continue;
    const fill = rec.el.querySelector(".dl-bar-fill");
    if (fill) {
      const pct = t.status === "ok" ? 100 : Math.max(0, Math.min(100, t.percent || 0));
      const w = pct + "%";
      if (fill.style.width !== w) fill.style.width = w;
    }
  }
}

function dlCard(t) {
  const cls = t.status || "queued";
  const badge = DL_STATUS_TEXT[cls] || cls;
  const kind = DL_KIND_TEXT[t.kind] || "";
  const pct = cls === "ok" ? 100 : (t.percent || 0);

  const metas = [];
  if (t.total > 0) metas.push(fmtBytes(t.done) + " / " + fmtBytes(t.total));
  else if (t.done > 0) metas.push(fmtBytes(t.done));
  if (t.speed > 0) metas.push('<span class="spd">' + fmtSpeed(t.speed) + "</span>");
  if (t.eta > 0) metas.push("剩余 " + fmtEta(t.eta));
  if (kind) metas.push(kind);
  // 子进度：整合包逐个解包时用，没有字节进度可显示，只能报第几个
  const sub = (t.sub && Number(t.sub.total) > 0) ? t.sub : null;
  if (sub) {
    metas.push("第 " + (Number(sub.done) || 0) + "/" + Number(sub.total) + " 个" +
      (sub.label ? "：" + esc(String(sub.label).slice(0, 40)) : ""));
  }
  if (t.error) metas.push('<span class="err">' + esc(t.error).slice(0, 160) + "</span>");

  const page = t.mod_id ? "https://www.nexusmods.com/stardewvalley/mods/" + t.mod_id : "";
  const acts = [];
  const closable = cls === "running" || cls === "queued" || cls === "waiting";
  if (closable && t.cancelled) {
    acts.push('<button class="btn ghost sm" disabled>取消中…</button>');
  } else if (closable) {
    acts.push('<button class="btn ghost sm" data-cancel="' + t.id + '">取消</button>');
  }
  if (cls === "error") {
    acts.push('<button class="btn ghost sm" data-retry="' + t.id + '">重试</button>');
  }
  if (cls === "waiting" && page) {
    acts.push('<button class="btn primary sm" data-wait-page="' + page + '">打开下载页</button>');
  }
  if (page && cls !== "waiting") {
    acts.push('<button class="icon-btn" data-open-nexus="' + page + '" title="在 Nexus 打开"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><path d="M15 3h6v6"/><path d="M10 14L21 3"/></svg></button>');
  }

  // 删除按钮（所有终结状态都可删）
  if (cls === "ok" || cls === "error" || cls === "cancelled") {
    acts.push('<button class="icon-btn" data-del="' + t.id + '" title="删除记录"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg></button>');
  }

  const steps = Array.isArray(t.steps) ? t.steps : [];
  const cur = Number(t.step || 0);
  let stepper = "";
  if (steps.length) {
    stepper = '<div class="dl-steps">';
    steps.forEach((name, i) => {
      let st = "pending";
      if (cls === "ok") st = "done";
      else if (i + 1 < cur) st = "done";
      else if (i + 1 === cur) st = (cls === "error" ? "fail" : "active");
      const mark = st === "done" ? "✓" : (st === "fail" ? "!" : String(i + 1));
      stepper += '<div class="dl-step ' + st + '"><i>' + mark + "</i><span>" + esc(name) + "</span></div>";
      if (i < steps.length - 1) stepper += '<div class="dl-step-line ' + (i + 1 < cur ? "done" : "") + '"></div>';
    });
    stepper += "</div>";
  }

  let note = "";
  if (cls === "waiting") {
    note = '<div class="dl-note">正在后台打开 Nexus 页面，第一次需要过人机验证，可能要 40-60 秒</div>';
  }

  return '<div class="dl-card ' + cls + '">' +
    '<div class="dl-head">' +
      '<div class="dl-name">' + esc(t.label) + "</div>" +
      '<span class="dl-badge ' + cls + '">' + badge + "</span>" +
    "</div>" +
    stepper +
    '<div class="dl-bar"><div class="dl-bar-fill" style="width:' + Math.max(0, Math.min(100, pct)) + '%"></div></div>' +
    '<div class="dl-meta">' + metas.join(" · ") +
      '<div class="dl-actions">' + acts.join("") + "</div>" +
    "</div>" + note +
  "</div>";
}

/* ---------- 删 Mod 确认对话框（替代原生 confirm，和其它 dlg 同风格） ---------- */
function confirmDeleteMod(folder) {
  const toBackup = $("#set-confirm-delete").checked;
  const m = (S.mods || []).find(x => x.folder === folder) || {};
  const name = m.name || folder;
  const meta = [m.version ? "v" + m.version : "", m.size_bytes ? fmtBytes(m.size_bytes) : "",
    m.enabled === false ? "已禁用" : "启用中", folder !== name ? folder : ""].filter(Boolean).join(" · ");
  const mask = document.createElement("div");
  mask.className = "dlg-mask";
  mask.innerHTML =
    '<div class="dlg" role="alertdialog" aria-modal="true">' +
      '<div class="dlg-head"><span class="dlg-ico">' +
        '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>' +
      "</span><h3>" + (toBackup ? "移除这个 Mod？" : "彻底删除这个 Mod？") + "</h3></div>" +
      '<div class="dlg-mod"><b>' + esc(name) + "</b>" + (meta ? "<span>" + esc(meta) + "</span>" : "") + "</div>" +
      (toBackup
        ? '<p class="dlg-sub">会移入备份文件夹，游戏不再加载它；想恢复时把文件夹移回 Mods 即可。</p>'
        : '<p class="dlg-warn">已关闭「删除时移入备份」：文件会直接删掉，不可撤销。</p>') +
      '<div class="dlg-acts">' +
        '<button class="btn ghost sm" data-act="cancel">取消</button>' +
        '<button class="btn danger sm" data-act="go">' + (toBackup ? "移除并备份" : "彻底删除") + "</button>" +
      "</div>" +
    "</div>";
  document.body.appendChild(mask);
  const close = () => { document.removeEventListener("keydown", onKey); mask.remove(); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  mask.addEventListener("click", (e) => { if (e.target === mask) close(); });
  mask.querySelector('[data-act="cancel"]').addEventListener("click", close);
  mask.querySelector('[data-act="cancel"]').focus();
  mask.querySelector('[data-act="go"]').addEventListener("click", async (ev) => {
    ev.target.disabled = true;
    ev.target.textContent = toBackup ? "移除中…" : "删除中…";
    const r = await safeApi("delete_mod", folder, toBackup);
    close();
    if (r && r.ok) { toast(toBackup ? "已移入备份" : "已删除", "ok"); await loadMods(); }
    else toast((r && r.error) || "删除失败", "err");
  });
}

/* ---------- 删除确认对话框 ---------- */
function confirmDelete(taskId) {
  safeApi("task_preview_delete", taskId).then(info => {
    if (!info || !info.ok) { toast((info && info.error) || "读取失败", "err"); return; }
    const hasFiles = (info.existing_files || []).length > 0;
    const mask = document.createElement("div");
    mask.className = "dlg-mask";
    mask.innerHTML =
      '<div class="dlg">' +
        '<h3>删除这条记录？</h3>' +
        '<p class="dlg-sub">' + esc(info.label) + "</p>" +
        (hasFiles
          ? '<p class="dlg-warn">这个模组已装进 Mods：' + esc((info.existing_files || []).join("、")) + "</p>"
          : '<p class="dlg-sub">它没有装进 Mods 的文件</p>') +
        '<div class="dlg-acts">' +
          '<button class="btn ghost sm" data-act="cancel">取消</button>' +
          '<button class="btn ghost sm" data-act="rec">只删记录</button>' +
          (hasFiles ? '<button class="btn danger sm" data-act="all">删记录 + 删文件</button>' : "") +
        "</div>" +
      "</div>";
    document.body.appendChild(mask);
    const close = () => mask.remove();
    mask.addEventListener("click", (e) => { if (e.target === mask) close(); });
    mask.querySelectorAll("[data-act]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const act = btn.getAttribute("data-act");
        if (act === "cancel") { close(); return; }
        btn.disabled = true;
        const r = await safeApi("task_delete", taskId, act === "all");
        close();
        if (r && r.ok) {
          toast(r.message || "已删除", "ok");
          refreshDownloads(true);
        } else {
          toast((r && r.error) || "删除失败", "err");
        }
      });
    });
  });
}

/* ---------- SMAPI 前提卡（前提必安）---------- */
async function refreshPrereq() {
  const box = $("#smapi-prereq");
  if (!box) return;
  const r = await safeApi("smapi_status");
  if (!r || r.ok === false) { box.innerHTML = ""; return; }
  S.smapi = r;
  const ok = !!r.installed;
  const ver = (r.version || "").trim();
  const outdated = !!r.outdated;
  const shield = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v6c0 4.2-2.9 7.6-7 9-4.1-1.4-7-4.8-7-9V6z"/><path d="M9 12l2 2 4-4"/></svg>';
  const warn = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l9 16H3z"/><path d="M12 9v4"/><path d="M12 16.5v.01"/></svg>';
  const title = ok ? ("SMAPI" + (ver ? " " + ver : "") + " 已就位") : "缺少运行前提 SMAPI";
  const sub = ok
    ? (outdated ? "已安装，但有新版本 " + (r.latest || "") + " 可选更新" : "所有模组的运行前提，已装入游戏根目录")
    : "没有 SMAPI，Mods 里的模组都不会生效。先装好它再装模组。";
  const acts = [];
  if (ok) {
    acts.push('<button class="btn ghost sm" id="prereq-check">重新检测</button>');
    acts.push('<button class="btn ghost sm" id="prereq-page">SMAPI 官网</button>');
  } else {
    acts.push('<button class="btn primary sm" id="prereq-get">获取 SMAPI</button>');
    acts.push('<button class="btn ghost sm" id="prereq-check">我已装好</button>');
  }
  box.innerHTML = '<div class="prereq ' + (ok ? "ok" : "miss") + '">'
    + '<div class="prereq-icon">' + (ok ? shield : warn) + '</div>'
    + '<div class="prereq-main">'
    + '<div class="prereq-title">' + esc(title)
    + '<span class="prereq-tag">前提必安</span>'
    + (ok ? '<span class="prereq-dot ok"></span>' : '<span class="prereq-dot bad"></span>') + '</div>'
    + '<div class="prereq-sub">' + esc(sub) + '</div>'
    + (ok && r.path ? '<div class="prereq-path">' + esc(r.path) + '</div>' : "")
    + '</div>'
    + '<div class="prereq-acts">' + acts.join("") + '</div>'
    + '</div>';
  const bGet = $("#prereq-get");
  if (bGet) bGet.addEventListener("click", () => safeApi("open_url", r.download_page || "https://smapi.io/"));
  const bPage = $("#prereq-page");
  if (bPage) bPage.addEventListener("click", () => safeApi("open_url", r.download_page || "https://smapi.io/"));
  const bChk = $("#prereq-check");
  if (bChk) bChk.addEventListener("click", async () => { await refreshPrereq(); toast("已重新检测", "ok"); });
}

async function refreshSmapiStatus() {
  const r = await safeApi("smapi_status");
  if (!r || r.ok === false) return;
  const inst = $("#smapi-installed");
  const ver = $("#smapi-version");
  const lat = $("#smapi-latest");
  if (inst) {
    inst.textContent = r.installed ? "已安装" : "未安装";
    inst.className = r.installed ? "val ok" : "val warn";
  }
  if (ver) ver.textContent = r.version || "—";
  if (lat) lat.textContent = r.latest || "—";
  const sp = $("#smapi-path");
  if (sp) sp.textContent = r.path || (r.installed ? "未知" : "未安装");
}

async function updateWinStatus() {
  const el = $("#dl-win-status");
  if (!el) return;
  el.textContent = "下载全部在后台完成";
  el.className = "dl-win-status";
}

function startDlPoll() {
  if (S.dlTimer) return;
  S.dlTimer = setInterval(() => {
    if (document.hidden) return;
    if (S.view === "downloads") refreshDownloads(true);
    else {
      // 非下载页只刷新角标
      safeApi("download_queue").then(r => {
        if (!r || !r.ok) return;
        const c = r.counts || {};
        paintDlBadge((c.running || 0) + (c.queued || 0) + (c.waiting || 0));
      });
    }
  }, 2000);
}

/* ---------- 视图切换 ---------- */
const VIEW_META = {
  mods: ["我的 Mod", "管理已安装的模组"],
  browse: ["浏览 Mod", "从 Nexus 与 CurseForge 找模组、装模组"],
  downloads: ["下载", "下载队列、进度与安装结果"],
  settings: ["设置", "游戏路径、账号凭据与组件"],
};

function switchView(name) {
  S.view = name;
  $$(".nav-item").forEach(el => el.classList.toggle("active", el.dataset.view === name));
  $$(".view").forEach(el => el.classList.toggle("active", el.id === "view-" + name));
  const meta = VIEW_META[name] || ["", ""];
  $("#view-title").textContent = meta[0];
  $("#view-sub").textContent = meta[1];
  $("#search-wrap").style.display = name === "mods" ? "" : "none";
  $("#btn-install-zip").style.display = name === "mods" ? "" : "none";
  const vt = $("#view-toggle");
  if (vt) vt.style.display = (name === "mods" || name === "browse") ? "" : "none";
  if (name === "browse") { if (S.browseItems.length) updateBrowseInfo(); else loadBrowse(true); }
  if (name === "downloads") { refreshDownloads(); refreshUpdates(false); }
  if (name === "mods") refreshUpdates(false);
  if (name === "settings") { refreshSmapiStatus(); refreshTranslate(); }
}

/* ---------- 翻译引擎（离线模型） ---------- */
let trPoll = null;

function renderTrStatus(st) {
  const eng = $("#tr-engine");
  if (!eng) return;
  const ready = !!st.ready;
  const dl = st.state === "downloading";
  eng.textContent = ready ? "离线模型 · 不限次数" : (st.online_ready ? "在线翻译 · 有每日额度" : "在线额度已用完");
  const md = $("#tr-model");
  if (md) md.textContent = ready ? "已安装 · " + (st.size_mb || 0) + " MB" : (dl ? "下载中 " + (st.pct || 0) + "%" : "未下载");
  const bar = $("#tr-track"), fill = $("#tr-fill");
  if (bar) { bar.hidden = !dl; if (fill) fill.style.width = (st.pct || 0) + "%"; }
  const note = $("#tr-state");
  if (note) {
    note.className = "key-status" + (st.state === "error" ? " err" : ready ? " ok" : "");
    note.textContent = st.state === "error"
      ? "下载失败：" + (st.error || "未知错误") + "，点按钮重试"
      : ready ? "英文内容直接在本机翻成中文，断网也能用"
      : dl ? "正在下载（约 70 MB），可以离开这个页面等着"
      : "下载约 70 MB；下完之前先用在线翻译（有每日额度）";
  }
  const btn = $("#btn-tr-dl");
  if (btn) {
    btn.disabled = ready || dl;
    btn.textContent = ready ? "已安装" : dl ? "下载中…" : "下载离线模型";
  }
  if (ready) setTrDown(false);
}

async function refreshTranslate() {
  const r = await safeApi("translate_status");
  if (r && r.ok) renderTrStatus(r);
  return r;
}

function pollTranslate() {
  if (trPoll) return;
  trPoll = setInterval(async () => {
    const r = await refreshTranslate();
    if (!r || !r.ok) return;
    if (r.ready) {
      clearInterval(trPoll); trPoll = null;
      toast("离线翻译模型已就绪，现在可以无限翻译了", "ok");
    } else if (r.state === "error") {
      clearInterval(trPoll); trPoll = null;
    }
  }, 900);
}

/* ---------- 事件 ---------- */
function bindEvents() {
  $$(".nav-item").forEach(el => el.addEventListener("click", () => switchView(el.dataset.view)));

  const trd = $("#btn-tr-dl");
  if (trd) trd.addEventListener("click", async () => {
    trd.disabled = true;
    const r = await safeApi("translate_prepare");
    if (r && r.ok) { renderTrStatus(r); pollTranslate(); }
    else { trd.disabled = false; toast((r && r.error) || "启动下载失败", "err"); }
  });
  const trc = $("#btn-tr-cache");
  if (trc) trc.addEventListener("click", async () => {
    const r = await safeApi("translate_clear_cache");
    if (r && r.ok) {
      Object.keys(TR_CACHE).forEach(k => { delete TR_CACHE[k]; });
      toast("翻译缓存已清空", "ok");
    } else toast("清空失败", "err");
  });

  const cu = $("#btn-check-upd");
  if (cu) cu.addEventListener("click", async () => {
    const old = cu.textContent;
    cu.disabled = true;
    cu.textContent = "检查中…";
    await refreshUpdates(true);
    cu.disabled = false;
    cu.textContent = old;
    const n = Object.keys(S.updates).length;
    toast(n ? "发现 " + n + " 个可更新模组" : "全部都是最新版本", n ? "ok" : "");
  });

  const vg = $("#vm-grid"), vl = $("#vm-list");
  if (vg) vg.addEventListener("click", () => setViewMode("grid"));
  if (vl) vl.addEventListener("click", () => setViewMode("list"));

  $("#btn-refresh").addEventListener("click", async () => {
    if (S.view === "mods") { await loadMods(); toast("已刷新", "ok"); }
    else if (S.view === "browse") await loadBrowse();
    else {
      const st = await safeApi("get_state");
      if (st) { S.state = st; applyState(st); }
      toast("已刷新", "ok");
    }
  });

  const si = $("#search-input");
  if (si) si.addEventListener("input", (e) => {
    S.filter = e.target.value;
    if (S.searchTimer) clearTimeout(S.searchTimer);
    S.searchTimer = setTimeout(() => {
      const scan = { mods: S.mods, issues: [], broken: [], total: S.mods.length,
        enabled: S.mods.filter(m => m.enabled).length, disabled: S.mods.filter(m => !m.enabled).length };
      renderMods(scan);
      paintUpdateBadges();
      translateMyMods(scan);
    }, 90);
  });

  $("#btn-install-zip").addEventListener("click", async () => {
    const r = await safeApi("install_from_file");
    if (r && r.cancelled) return;
    if (r && r.ok) { toast("安装完成", "ok"); await loadMods(); }
    else if (r && r.error) toast(r.error, "err");
    else if (r && r.results) {
      const bad = r.results.filter(x => !x.ok);
      if (bad.length) toast(bad.map(b => b.error).join("；"), "err");
    }
  });

  document.addEventListener("dragover", e => e.preventDefault());
  document.addEventListener("drop", async e => {
    e.preventDefault();
    const files = Array.from(e.dataTransfer.files || []);
    const zips = files.filter(f => f.name.toLowerCase().endsWith(".zip"));
    if (!zips.length) { toast("请拖入 zip 文件", "err"); return; }
    for (const f of zips) {
      const path = f.path;
      if (!path) { toast("无法读取拖入文件路径，请用「安装 ZIP」按钮", "err"); continue; }
      const r = await safeApi("install_from_path", path);
      if (r && r.ok) toast("已安装 " + f.name, "ok");
      else toast((r && r.error) || "安装失败", "err");
    }
    await loadMods();
  });

  $$("#browse-src .src-tab").forEach(el => {
    el.addEventListener("click", () => switchBrowseSrc(el.dataset.src));
  });

  $$("#browse-sort .tab").forEach(el => {
    el.addEventListener("click", () => {
      $$("#browse-sort .tab").forEach(x => x.classList.remove("active"));
      el.classList.add("active");
      S.browseSort = el.dataset.sort;
      loadBrowse(true);
    });
  });

  let searchTimer = null;
  const si2 = $("#nexus-search");
  if (si2) {
    si2.addEventListener("input", (e) => {
      S.browseQuery = e.target.value;
      if (searchTimer) clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadBrowse(true), 500);
    });
    si2.addEventListener("keydown", e => {
      if (e.key === "Enter") {
        if (searchTimer) clearTimeout(searchTimer);
        loadBrowse(true);
      }
    });
  }

  const bv = $("#view-browse");
  if (bv) {
    let lastScroll = 0;
    bv.addEventListener("scroll", () => {
      const st = bv.scrollTop;
      // 向下滚到底部前 400px 自动加载下一页
      if (st > lastScroll && st + bv.clientHeight >= bv.scrollHeight - 400) {
        if (S.browseSrc === "curseforge") {
          if (!S.browseLoading && S.cfItems.length && S.cfIndex < S.cfTotal) loadCFBrowse(false);
        } else if (!S.browseLoading && S.browseItems.length && S.browseOffset < S.browseTotal) {
          loadBrowse(false);
        }
      }
      lastScroll = st;
    }, { passive: true });
  }

  const cf = $("#btn-clear-finished");
  if (cf) cf.addEventListener("click", async () => {
    const r = await safeApi("clear_finished");
    if (r && r.ok) { toast("已清除 " + (r.removed || 0) + " 条", "ok"); refreshDownloads(true); }
  });

  const bl = $("#btn-nexus-login");
  if (bl) bl.addEventListener("click", async () => {
    const r = await safeApi("nexus_login_visible");
    if (r && r.ok) {
      toast("已打开 Nexus 窗口，登录后回到这里点「从浏览器抓取下载」");
      setTimeout(updateWinStatus, 1200);
    } else {
      toast((r && r.error) || "打开失败", "err");
    }
  });

  const bg = $("#btn-grab");
  if (bg) bg.addEventListener("click", async () => {
    bg.disabled = true;
    const old = bg.innerHTML;
    bg.textContent = "抓取中…";
    const r = await safeApi("grab_from_browser", "", 80);
    bg.disabled = false;
    bg.innerHTML = old;
    if (r && r.ok) {
      toast("已抓到链接，开始下载", "ok");
      await refreshDownloads(true);
    } else {
      toast((r && r.error) || "没抓到，稍后再点「重新抓取」", "err");
      updateWinStatus();
    }
  });

  startDlPoll();

  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#drawer-mask").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });

  $("#btn-choose-path").addEventListener("click", async () => {
    const r = await safeApi("choose_game_path");
    if (r && r.ok) {
      toast("已设置游戏路径", "ok");
      const st = await safeApi("get_state");
      if (st) { S.state = st; applyState(st); }
      await loadMods();
    } else if (r && !r.cancelled) toast((r && r.error) || "设置失败", "err");
  });

  $("#btn-auto-detect").addEventListener("click", async () => {
    const d = await safeApi("detect_game");
    if (d && d.found) {
      const r = await safeApi("set_game_path", d.primary);
      if (r && r.ok) {
        toast("已自动检测：" + d.primary, "ok");
        const st = await safeApi("get_state");
        if (st) { S.state = st; applyState(st); }
        await loadMods();
      }
    } else toast("没有找到星露谷安装目录", "err");
  });

  $("#btn-open-mods").addEventListener("click", () => safeApi("open_mods_folder"));
  $("#btn-open-backup").addEventListener("click", async () => {
    const st = S.state || (await safeApi("get_state"));
    const gp = st && st.config ? st.config.game_path : "";
    if (gp) safeApi("open_path", gp + "\\Mods.backup");
  });

  $("#btn-save-key").addEventListener("click", async () => {
    const v = $("#set-api-key").value.trim();
    const stt = $("#key-status");
    if (!v || v.indexOf("•") >= 0) { stt.textContent = "请输入新的 API Key"; stt.className = "key-status err"; return; }
    stt.textContent = "验证中…"; stt.className = "key-status";
    const r = await safeApi("nexus_validate", v);
    if (r && r.ok) {
      stt.textContent = "已验证：" + r.name + (r.is_premium ? "（Premium）" : "（免费账号）");
      stt.className = "key-status ok";
      toast("API Key 已保存", "ok");
      const st = await safeApi("get_state");
      if (st) { S.state = st; applyState(st); $("#set-api-key").value = "••••••••••••••••"; }
    } else {
      stt.textContent = (r && r.error) || "验证失败";
      stt.className = "key-status err";
    }
  });

  $("#btn-smapi-check").addEventListener("click", async () => {
    const r = await safeApi("smapi_status");
    if (r && r.ok) {
      $("#smapi-installed").textContent = r.installed ? "已安装" : "未安装";
      $("#smapi-version").textContent = r.version || "—";
      $("#smapi-latest").textContent = r.latest || "—";
      if (r.outdated) toast("SMAPI 可更新：" + r.version + " → " + r.latest, "err");
      else toast("SMAPI 检查完成", "ok");
    } else toast((r && r.error) || "检查失败", "err");
  });
  $("#btn-smapi-download").addEventListener("click", () => safeApi("open_url", "https://smapi.io/"));

  const un = $("#btn-smapi-uninstall");
  if (un) un.addEventListener("click", () => {
    const mask = document.createElement("div");
    mask.className = "dlg-mask";
    mask.innerHTML =
      '<div class="dlg">' +
        '<h3>卸载 SMAPI？</h3>' +
        '<p class="dlg-sub">会删除游戏根目录下的 SMAPI 程序和 smapi-internal 文件夹。</p>' +
        '<p class="dlg-warn">Mods 里的模组不受影响，但删掉 SMAPI 后游戏就不再加载任何 mod。</p>' +
        '<div class="dlg-acts">' +
          '<button class="btn ghost sm" data-act="cancel">取消</button>' +
          '<button class="btn danger sm" data-act="go">确认卸载</button>' +
        "</div>" +
      "</div>";
    document.body.appendChild(mask);
    const close = () => mask.remove();
    mask.addEventListener("click", e => { if (e.target === mask) close(); });
    mask.querySelector('[data-act="cancel"]').addEventListener("click", close);
    mask.querySelector('[data-act="go"]').addEventListener("click", async (ev) => {
      ev.target.disabled = true;
      const r = await safeApi("smapi_uninstall");
      close();
      if (r && r.ok) {
        toast(r.message || "已卸载", "ok");
        refreshSmapiStatus();
      } else {
        toast((r && r.error) || "卸载失败", "err");
      }
    });
  });

  const nxmReg = $("#btn-nxm-register");
  if (nxmReg) nxmReg.addEventListener("click", async () => {
    const r = await safeApi("register_nxm");
    if (r && r.ok) {
      toast("已注册 nxm:// 协议", "ok");
      $("#nxm-badge").textContent = "已注册";
      $("#nxm-badge").classList.add("ok");
    } else toast((r && r.error) || "注册失败", "err");
  });
  const nxmUnreg = $("#btn-nxm-unregister");
  if (nxmUnreg) nxmUnreg.addEventListener("click", async () => {
    const r = await safeApi("unregister_nxm");
    if (r && r.ok) {
      toast("已取消注册", "ok");
      $("#nxm-badge").textContent = "未注册";
      $("#nxm-badge").classList.remove("ok");
    } else toast((r && r.error) || "操作失败", "err");
  });

  $("#set-auto-backup").addEventListener("change", e => safeApi("save_settings", { auto_backup: e.target.checked }));
  $("#set-confirm-delete").addEventListener("change", e => safeApi("save_settings", { confirm_delete: e.target.checked }));

  $("#lnk-apikey").addEventListener("click", e => {
    e.preventDefault();
    safeApi("open_url", "https://www.nexusmods.com/users/myaccount?tab=api");
  });

  const lnkCf = $("#lnk-cf-key");
  if (lnkCf) lnkCf.addEventListener("click", e => {
    e.preventDefault();
    safeApi("open_url", "https://console.curseforge.com/?#/api-keys");
  });

  const btnCfKey = $("#btn-save-cf-key");
  if (btnCfKey) btnCfKey.addEventListener("click", async () => {
    const v = ($("#set-cf-key").value || "").trim();
    const stt = $("#cf-key-status");
    if (!v || v.indexOf("•") >= 0) {
      stt.textContent = "请输入新的 CurseForge API Key";
      stt.className = "key-status err";
      return;
    }
    stt.textContent = "验证中…";
    stt.className = "key-status";
    const r = await safeApi("cf_validate", v);
    if (r && r.ok) {
      stt.textContent = "已验证，Key 已保存";
      stt.className = "key-status ok";
      toast("CurseForge API Key 已保存", "ok");
      CF_CATS = null;
      $("#set-cf-key").value = "••••••••••••••••";
      const st = await safeApi("get_state");
      if (st) S.state = st;
      if (S.browseSrc === "curseforge") loadCFBrowse(true);
    } else {
      stt.textContent = (r && r.error) || "验证失败";
      stt.className = "key-status err";
    }
  });

  const btnClearNxKey = $("#btn-clear-key");
  if (btnClearNxKey) btnClearNxKey.addEventListener("click", async () => {
    const stt = $("#key-status");
    const r = await safeApi("clear_api_key", "nexus");
    if (r && r.ok) {
      stt.textContent = "已清除 Nexus API Key";
      stt.className = "key-status ok";
      const st = await safeApi("get_state");
      if (st) { S.state = st; applyState(st); }
    } else {
      stt.textContent = (r && r.error) || "清除失败";
      stt.className = "key-status err";
    }
  });

  const btnClearCfKey = $("#btn-clear-cf-key");
  if (btnClearCfKey) btnClearCfKey.addEventListener("click", async () => {
    const stt = $("#cf-key-status");
    const r = await safeApi("clear_api_key", "curseforge");
    if (r && r.ok) {
      stt.textContent = "已清除 CurseForge API Key";
      stt.className = "key-status ok";
      CF_CATS = null;
      const st = await safeApi("get_state");
      if (st) { S.state = st; applyState(st); }
    } else {
      stt.textContent = (r && r.error) || "清除失败";
      stt.className = "key-status err";
    }
  });

  $("#disc-ok").addEventListener("click", async (e) => {
    if (e.currentTarget.disabled) return;
    await safeApi("ack_disclaimer");
    if (S.about) S.about.acked = S.about.disclaimer_version || S.about.version;
    closeDisclaimer();
  });
  const langSeg = $("#lang-seg");
  if (langSeg) langSeg.addEventListener("click", async (e) => {
    const btn = e.target.closest(".lang-opt");
    if (!btn) return;
    const lang = btn.dataset.lang === "en" ? "en" : "zh-CN";
    Array.from(document.querySelectorAll("#lang-seg .lang-opt")).forEach(b => b.classList.toggle("active", b.dataset.lang === lang));
    if (window.SMM_I18N) SMM_I18N.setLang(lang);
    await safeApi("save_settings", { lang });
    toast(lang === "en" ? "Language switched to English" : "界面语言已切换为简体中文", "ok");
  });

  const bsd = $("#btn-show-disclaimer");
  if (bsd) bsd.addEventListener("click", () => openGlass("disc"));
  const bog = $("#btn-open-guide");
  if (bog) bog.addEventListener("click", () => openGlass("guide"));
  const bau = $("#btn-app-update");
  if (bau) bau.addEventListener("click", appUpdateCheck);
  const bad = $("#btn-app-download");
  if (bad) bad.addEventListener("click", appUpdateDownload);
  const baa = $("#btn-app-apply");
  if (baa) baa.addEventListener("click", appUpdateApply);
  const bar = $("#btn-app-release");
  if (bar) bar.addEventListener("click", () => {
    const page = S.appUpdate && S.appUpdate.page;
    if (page) safeApi("open_url", page);
  });
  [["#disc2-mask", "disc"], ["#guide2-mask", "guide"]].forEach(([sel, kind]) => {
    const mk = $(sel);
    if (mk) mk.addEventListener("click", (e) => { if (e.target === mk) closeGlass(kind); });
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeGlass(); });
}

/* ---------- nxm 回调 ---------- */
window.__smmOnNxm = async function (url) {
  toast("收到 nxm 链接，正在处理…");
  const r = await safeApi("handle_nxm", url);
  if (r && r.ok) startPolling(r.task);
  else toast((r && r.error) || "处理失败", "err");
};

/* ---------- 关于 / 免责声明 ---------- */
async function loadAbout() {
  const r = await safeApi("about_info");
  if (!r || r.ok === false) return null;
  S.about = r;
  const v = $("#about-version");
  if (v) v.textContent = "v" + r.version;
  const b = $("#about-build");
  if (b) b.textContent = r.build || "—";
  return r;
}

/* ---------- 软件自更新（设置 → 关于） ---------- */
function appUpdateEls() {
  return {
    box: $("#app-update-box"), msg: $("#app-update-msg"), sub: $("#app-update-sub"),
    track: $("#app-update-track"), fill: $("#app-update-fill"),
    check: $("#btn-app-update"), dl: $("#btn-app-download"),
    apply: $("#btn-app-apply"), rel: $("#btn-app-release"),
  };
}
function appUpdateStatus(msg, sub, kind) {
  const e = appUpdateEls();
  if (!e.box) return;
  e.box.hidden = false;
  if (e.msg) {
    e.msg.textContent = msg || "";
    e.msg.className = "app-update-msg" + (kind ? " " + kind : "");
  }
  if (e.sub) {
    e.sub.textContent = sub || "";
    e.sub.hidden = !sub;
  }
}
function appUpdateReset() {
  const e = appUpdateEls();
  if (S.appUpdatePoll) { clearInterval(S.appUpdatePoll); S.appUpdatePoll = null; }
  S.appUpdateTask = null;
  S.appUpdateInstaller = "";
  if (e.track) e.track.hidden = true;
  if (e.fill) e.fill.style.width = "0%";
  if (e.dl) { e.dl.hidden = true; e.dl.disabled = false; }
  if (e.apply) { e.apply.hidden = true; e.apply.disabled = false; }
  if (e.rel) e.rel.hidden = true;
  if (e.check) e.check.disabled = false;
}
async function appUpdateCheck() {
  const e = appUpdateEls();
  if (!e.check || e.check.disabled) return;
  const old = e.check.textContent;
  const wasDownloading = !!S.appUpdateTask;
  if (!wasDownloading) {
    if (S.appUpdatePoll) { clearInterval(S.appUpdatePoll); S.appUpdatePoll = null; }
    S.appUpdateTask = null; S.appUpdateInstaller = "";
    if (e.track) e.track.hidden = true;
    if (e.fill) e.fill.style.width = "0%";
    if (e.dl) { e.dl.hidden = true; e.dl.disabled = false; }
    if (e.apply) { e.apply.hidden = true; e.apply.disabled = false; }
    if (e.rel) e.rel.hidden = true;
  }
  e.check.disabled = true;
  e.check.textContent = "检查中…";
  appUpdateStatus("检查中…", "", "");
  const r = await safeApi("update_check");
  e.check.disabled = wasDownloading;
  e.check.textContent = old;
  if (!r || !r.ok) {
    const err = (r && r.error) || "检查更新失败";
    appUpdateStatus(err, "", "err");
    toast(err, "err");
    return;
  }
  S.appUpdate = r;
  if (!r.has_update) {
    appUpdateStatus("已是最新版本 v" + (r.current || ""), "最新 Release：" + (r.latest || "—"), "ok");
    toast("已是最新版本", "ok");
    return;
  }
  let sub = "当前版本 v" + (r.current || "");
  if (r.asset && r.asset.size) sub += " · 安装包 " + fmtBytes(r.asset.size);
  if (r.published) sub += " · 发布 " + r.published;
  if (r.asset && r.asset.url) {
    appUpdateStatus("发现新版本 " + (r.latest || ""), sub, "ok");
    if (e.dl) e.dl.hidden = false;
    if (e.rel && r.page) e.rel.hidden = false;
    toast("发现新版本 " + (r.latest || ""), "ok");
  } else {
    appUpdateStatus("发现新版本 " + (r.latest || "") + "，但发布页没有可下载的安装包", sub, "err");
    if (e.rel && r.page) e.rel.hidden = false;
  }
}
async function appUpdateDownload() {
  const e = appUpdateEls();
  const info = S.appUpdate;
  if (!info || !info.has_update || !info.asset || !info.asset.url) return;
  if (S.appUpdateTask) return;
  if (e.dl) e.dl.disabled = true;
  if (e.apply) e.apply.hidden = true;
  if (e.track) { e.track.hidden = false; e.track.style.display = ""; }
  if (e.fill) e.fill.style.width = "0%";
  if (e.check) e.check.disabled = true;
  appUpdateStatus("正在下载更新 " + (info.latest || "") + "…", "", "");
  const res = await safeApi("update_download", info.asset.url,
    info.asset.name || "StardewModManager-setup.exe",
    info.asset.size || 0, info.asset.sha256 || "");
  if (!res || !res.ok || !res.task || !res.task.id) {
    if (e.dl) e.dl.disabled = false;
    if (e.track) e.track.hidden = true;
    if (e.check) e.check.disabled = false;
    appUpdateStatus("下载失败：" + ((res && res.error) || "无法启动下载"), "", "err");
    return;
  }
  S.appUpdateTask = res.task.id;
  if (S.appUpdatePoll) clearInterval(S.appUpdatePoll);
  S.appUpdatePoll = setInterval(appUpdatePoll, 600);
  appUpdatePoll();
}
function appUpdateStop(msg, sub, kind) {
  const e = appUpdateEls();
  if (S.appUpdatePoll) { clearInterval(S.appUpdatePoll); S.appUpdatePoll = null; }
  S.appUpdateTask = null;
  if (e.track) e.track.hidden = true;
  if (e.check) e.check.disabled = false;
  if (e.dl) e.dl.disabled = false;
  appUpdateStatus(msg, sub, kind);
}
async function appUpdatePoll() {
  const id = S.appUpdateTask;
  if (!id) {
    if (S.appUpdatePoll) { clearInterval(S.appUpdatePoll); S.appUpdatePoll = null; }
    return;
  }
  const e = appUpdateEls();
  const r = await safeApi("task_status", id);
  if (S.appUpdateTask !== id) return;
  const t = r && r.task;
  if (!t) return;
  const pct = t.total ? Math.max(0, Math.min(100, Number(t.percent) || 0))
    : (t.status === "running" ? 0 : 100);
  if (e.fill) e.fill.style.width = pct + "%";
  if (t.status === "queued" || t.status === "running") {
    const sub = t.total
      ? pct.toFixed(0) + "% · " + fmtBytes(t.done) + " / " + fmtBytes(t.total) +
        (t.speed ? " · " + fmtSpeed(t.speed) : "")
      : "";
    appUpdateStatus("正在下载更新 " + ((S.appUpdate && S.appUpdate.latest) || "") + "…", sub, "");
    return;
  }
  if (t.status === "ok") {
    const path = t.result && t.result.path;
    if (!path) { appUpdateStop("下载失败：没有拿到安装包路径", "", "err"); return; }
    if (S.appUpdatePoll) { clearInterval(S.appUpdatePoll); S.appUpdatePoll = null; }
    S.appUpdateTask = null;
    S.appUpdateInstaller = path;
    if (e.track) e.track.hidden = true;
    if (e.dl) { e.dl.hidden = true; e.dl.disabled = false; }
    if (e.apply) { e.apply.hidden = false; e.apply.disabled = false; }
    if (e.check) e.check.disabled = false;
    appUpdateStatus("下载完成，可以重启并更新",
      ((S.appUpdate && S.appUpdate.latest) || "v" + ((S.appUpdate && S.appUpdate.current) || "")) +
      " · " + fmtBytes(t.result.size || t.done || 0), "ok");
    toast("更新包下载完成", "ok");
  } else if (t.status === "cancelled") {
    appUpdateStop("已取消下载", "", "");
  } else {
    appUpdateStop("下载失败：" + (t.error || "未知错误"), "", "err");
    toast("更新下载失败", "err");
  }
}
async function appUpdateApply() {
  const e = appUpdateEls();
  if (!S.appUpdateInstaller) return;
  if (e.apply) e.apply.disabled = true;
  if (e.dl) e.dl.hidden = true;
  if (e.rel) e.rel.hidden = true;
  appUpdateStatus("正在启动安装程序，管理器即将关闭…", "", "");
  const r = await safeApi("update_apply", S.appUpdateInstaller);
  if (!r || !r.ok) {
    if (e.apply) e.apply.disabled = false;
    if (e.rel) e.rel.hidden = false;
    appUpdateStatus("更新失败：" + ((r && r.error) || "无法启动安装程序"), "", "err");
    toast((r && r.error) || "无法启动安装程序", "err");
    return;
  }
  appUpdateStatus("更新程序已启动，安装完成后会自动重新打开管理器", "", "ok");
}

function renderDisclaimer(info) {
  const body = $("#disc-body");
  if (!body) return;
  body.innerHTML = (info.disclaimer || []).map((c, i) =>
    '<div class="disc-clause"><span class="disc-no">' + String(i + 1).padStart(2, "0") + '</span>'
    + '<div class="disc-text"><b>' + esc(c.title) + '</b><p>' + esc(c.body) + '</p></div></div>'
  ).join("");
  body.scrollTop = 0;
}

function closeDisclaimer() {
  const mask = $("#disc-mask");
  if (!mask) return;
  if (S.discTimer) { clearInterval(S.discTimer); S.discTimer = null; }
  mask.classList.remove("show");
  setTimeout(() => { mask.hidden = true; }, 260);
}

async function showDisclaimer(force) {
  const mask = $("#disc-mask");
  if (!mask) return;
  const info = S.about || await loadAbout();
  if (!info) return;
  if (!force && info.acked && info.acked === (info.disclaimer_version || info.version)) return;
  renderDisclaimer(info);
  const btn = $("#disc-ok");
  const tip = $("#disc-tip");
  let left = 5;
  if (S.discTimer) { clearInterval(S.discTimer); S.discTimer = null; }
  btn.disabled = true;
  btn.textContent = "我已知晓（" + left + "s）";
  tip.textContent = "请阅读以下条款，5 秒后可确认";
  mask.hidden = false;
  requestAnimationFrame(() => mask.classList.add("show"));
  S.discTimer = setInterval(() => {
    left -= 1;
    if (left > 0) {
      btn.textContent = "我已知晓（" + left + "s）";
      return;
    }
    clearInterval(S.discTimer);
    S.discTimer = null;
    btn.disabled = false;
    btn.textContent = "我已知晓";
    tip.textContent = "点击下方按钮表示你已阅读并同意上述条款";
  }, 1000);
}

/* ---------- 初始化 ---------- */
function init() {
  bindEvents();
  renderCats();
  if (window.pywebview && window.pywebview.api) boot();
  else {
    window.addEventListener("pywebviewready", boot, { once: true });
    setTimeout(() => { if (!S.ready) hideBoot(); }, 7000);
  }
}
document.addEventListener("DOMContentLoaded", init);
