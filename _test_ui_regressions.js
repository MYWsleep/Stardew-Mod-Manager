// 回归测试：真实 web/app.js 的渲染函数 + 最小 DOM 假实现（无需浏览器）。
// 覆盖 2026-12-21 任务 A：骨架屏清除、缓存卡片重新挂回、缺 UniqueID 标签。
const fs = require('fs');
const path = require('path');
const appPath = process.argv[2] || path.join(__dirname, 'web', 'app.js');
const src = fs.readFileSync(appPath, 'utf8');
function extractFn(name) {
  const marker = '\nfunction ' + name + '(';
  const start = src.indexOf(marker);
  if (start < 0) throw new Error('找不到函数 ' + name);
  const end = src.indexOf('\n}\n', start + 1);
  if (end < 0) throw new Error('找不到函数结尾 ' + name);
  return src.slice(start + 1, end + 2);
}
class ClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  toggle(c, force) { const on = force === undefined ? !this.set.has(c) : !!force; if (on) this.set.add(c); else this.set.delete(c); return on; }
  add(c) { this.set.add(c); }
  remove(c) { this.set.delete(c); }
  contains(c) { return this.set.has(c); }
}
class El {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.dataset = {}; this.hidden = false; this.textContent = ''; this._className = ''; this._innerHTML = ''; this.classList = new ClassList(this); this.isFragment = false; }
  get className() { return this._className; }
  set className(v) { this._className = String(v); this.classList.set = new Set(this._className.split(/\s+/).filter(Boolean)); }
  get firstElementChild() { return this.children[0] || null; }
  get nextElementSibling() { if (!this.parentNode) return null; const a = this.parentNode.children; return a[a.indexOf(this) + 1] || null; }
  appendChild(c) {
    if (c.isFragment) { for (const ch of [...c.children]) this.appendChild(ch); c.children = []; return c; }
    if (c.parentNode) c.remove(); c.parentNode = this; this.children.push(c); return c;
  }
  remove() { if (!this.parentNode) return; const a = this.parentNode.children; const i = a.indexOf(this); if (i >= 0) a.splice(i, 1); this.parentNode = null; }
  replaceWith(n) { const p = this.parentNode; if (!p) return; const i = p.children.indexOf(this); if (i >= 0) { p.children[i] = n; n.parentNode = p; this.parentNode = null; } }
  _walk(out) { for (const c of this.children) { out.push(c); c._walk(out); } return out; }
  querySelectorAll(sel) { const all = this._walk([]); if (sel === '.skeleton') return all.filter(e => e.classList.contains('skeleton')); return []; }
  querySelector(sel) { const all = this._walk([]); if (sel === 'h3') return all.find(e => e.tagName === 'H3') || null; if (sel === 'p') return all.find(e => e.tagName === 'P') || null; return null; }
  set innerHTML(v) {
    this._innerHTML = String(v); this.children = [];
    if (this._innerHTML.includes('<div class="skeleton">')) { for (let i = 0; i < 6; i++) { const d = new El('div'); d.className = 'skeleton'; this.appendChild(d); } }
    else if (this._innerHTML.includes('<div class="mod-card')) { const d = new El('div'); d.className = this._innerHTML.includes('mod-card disabled') ? 'mod-card disabled' : 'mod-card'; this.appendChild(d); }
  }
  get innerHTML() { return this._innerHTML; }
}
const grid = new El('div'); grid.id = 'mod-grid';
const alertList = new El('div'); alertList.id = 'alert-list';
const empty = new El('div'); empty.id = 'mods-empty';
const dummy = new El('span'); dummy.textContent = '';
for (const id of ['st-enabled', 'st-disabled', 'st-total', 'st-issues', 'nav-mod-count']) { const e = new El('span'); e.id = id; }
const els = { '#mod-grid': grid, '#alert-list': alertList, '#mods-empty': empty };
const doc = {
  querySelector(sel) { if (els[sel]) return els[sel]; if (sel.startsWith('#st-') || sel === '#nav-mod-count') { const e = new El('span'); els[sel] = e; return e; } return null; },
  createElement(tag) { return new El(tag); },
  createDocumentFragment() { const f = new El('fragment'); f.isFragment = true; return f; },
};
const S = { mods: [], viewMode: 'grid', filter: '', tr: {} };
const CARD_CACHE = new Map();
function setupCardDelegation() {}
const code = [extractFn('esc'), extractFn('fmtBytes'), extractFn('modSig'), extractFn('brokenSig'), extractFn('htmlToEl'), extractFn('renderMods'), extractFn('modCard'), extractFn('brokenCard')].join('\n');
const runtime = new Function('document', '$', 'S', 'CARD_CACHE', 'setupCardDelegation', 'setText', code + '\nreturn { renderMods, modSig, htmlToEl, modCard };');
const api = runtime(doc, (sel) => doc.querySelector(sel), S, CARD_CACHE, setupCardDelegation, () => {});
let passed = 0; const failed = [];
function check(name, cond, extra) { if (cond) { passed++; console.log('  ok   ' + name); } else { failed.push(name); console.log('  FAIL ' + name + '  <- ' + (extra || '')); } }
const mods = [
  { folder: 'LadderLocator', name: 'LadderLocator', version: '1.5.2', author: 'ChaosEnergy', unique_id: 'ChaosEnergy.LadderLocator', description: 'Ladders', size_bytes: 54214, enabled: true, dependencies: [], path: 'D:/x/LadderLocator' },
  { folder: 'NPCMapLocations', name: 'NPC Map Locations', version: '3.5.2', author: 'Bouhm', unique_id: 'Bouhm.NPCMapLocations', description: 'Map', size_bytes: 100, enabled: true, dependencies: [], path: 'D:/x/NPCMapLocations' },
  { folder: 'ConsoleCommands', name: 'Console Commands', version: '4.5.2', author: 'SMAPI', unique_id: 'SMAPI.ConsoleCommands', description: 'Console', size_bytes: 100, enabled: false, dependencies: [], path: 'D:/x/ConsoleCommands' },
];
S.mods = mods;
const scan = { mods, issues: [], broken: [], total: 3, enabled: 2, disabled: 1 };
// 场景 1：缓存卡片被 loadMods 的 innerHTML 摘出 DOM，网格里是 6 张骨架
const cached = mods.map(m => { const el = api.htmlToEl(api.modCard(m), api.modSig(m)); CARD_CACHE.set('m:' + m.folder, { el, sig: api.modSig(m) }); return el; });
grid.innerHTML = Array(6).fill('<div class="skeleton"></div>').join('');
api.renderMods(scan);
check('渲染后网格无骨架卡残留', grid.querySelectorAll('.skeleton').length === 0, grid.querySelectorAll('.skeleton').length);
check('渲染后 3 张真实卡片都在网格里', grid.children.length === 3, grid.children.length);
check('缓存卡片节点原样挂回（没有重建丢节点）', grid.children.every((el, i) => el === cached[i]), grid.children.map(e => e.className));
// 场景 2：反复刷新，再次用骨架 innerHTML 替换，卡片不消失
for (let i = 0; i < 3; i++) { grid.innerHTML = Array(6).fill('<div class="skeleton"></div>').join(''); api.renderMods(scan); }
check('反复刷新后仍无骨架且 3 张卡不消失', grid.querySelectorAll('.skeleton').length === 0 && grid.children.length === 3 && grid.children.every((el, i) => el === cached[i]), (grid.querySelectorAll('.skeleton').length, grid.children.length));
// 场景 3：无缓存首次渲染
CARD_CACHE.clear(); grid.innerHTML = Array(6).fill('<div class="skeleton"></div>').join(''); api.renderMods(scan);
check('无缓存首次渲染也清掉骨架并生成 3 张卡', grid.querySelectorAll('.skeleton').length === 0 && grid.children.length === 3, (grid.querySelectorAll('.skeleton').length, grid.children.length));
// 场景 4：告警标签映射
api.renderMods({ mods, broken: [], total: 3, enabled: 2, disabled: 1, issues: [
  { type: 'missing_unique_id', mod: 'NoUid', detail: '没有 UniqueID' },
  { type: 'duplicate_id', mod: 'Dup', detail: '重复' },
  { type: 'missing_dependency', mod: 'Dep', detail: '缺前置' },
  { type: 'other', mod: 'X', detail: '其他' },
] });
const ah = alertList.innerHTML;
check('缺 UniqueID 告警显示「缺 UniqueID」', ah.includes('<b>缺 UniqueID</b><span>NoUid'), ah);
check('缺 UniqueID 告警不再显示「ID 重复」', !/<b>ID 重复<\/b><span>NoUid/.test(ah), ah);
check('重复 UniqueID 仍显示「ID 重复」', ah.includes('<b>ID 重复</b><span>Dup'), ah);
check('缺前置显示「缺前置」、未知类型显示「需处理」', ah.includes('<b>缺前置</b><span>Dep') && ah.includes('<b>需处理</b><span>X'), ah);
console.log('UI DOM: PASS ' + passed + '  FAIL ' + failed.length);
process.exit(failed.length ? 1 : 0);
