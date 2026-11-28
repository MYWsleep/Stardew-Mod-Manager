"""内置 Nexus 浏览器窗口：登录、取 nxm 授权链接。

为什么必须用内置浏览器：
  * Cloudflare 挡死所有非浏览器请求（requests、headless Edge 都拿到"请稍候…"）
  * Nexus 的 API 下载地址是 Premium 专属（免费账号 403）

可行路径（本模块实现）：
  1. 用真实 WebView2 打开 mod 的 Files 页，等 Cloudflare 自动放行（约 10~60 秒）
  2. 页面上每个文件都有一个 "Mod manager download" 按钮，
     其 href 形如 /stardewvalley/mods/2400?tab=files&file_id=160380&nmm=1
  3. 在页面里 fetch 这个地址，返回的 HTML 里藏着真正的授权链接：
     nxm://stardewvalley/mods/2400/files/160380?key=...&expires=...&user_id=...
  4. 拿这个 nxm 去公开接口换真实下载地址（免费账号可用）
"""
from __future__ import annotations

import json
import os as _os
import threading
import time
import time as _time
from typing import Any

import webview

NEXUS_HOME = "https://www.nexusmods.com/"
NEXUS_LOGIN = "https://users.nexusmods.com/auth/sign_in"


def dlog(msg: str) -> None:
    """把诊断信息写到 %APPDATA%/StardewModManager/debug.log"""
    try:
        p = _os.path.join(_os.environ.get("APPDATA", "."), "StardewModManager", "debug.log")
        _os.makedirs(_os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write("[%s] %s" % (_time.strftime("%H:%M:%S"), msg) + chr(10))
    except Exception:
        pass


PROBE_JS = r"""
(function () {
  try {
    var body = (document.body && document.body.innerText) || "";
    var title = document.title || "";
    var url = location.href || "";
    var hasPwd = !!document.querySelector('input[type="password"]');
    var isAuthPage = /\/auth\/|sign_in|\/login|register|forgot/i.test(url);
    var hasWelcome = /(Welcome back|Tracking centre|Tracking center|Download history|My content|Log out|Sign out)/i.test(body.slice(0, 6000));
    var isCF = /请稍候|Just a moment|安全验证|Attention Required|Checking your browser/.test(title + body.slice(0, 200));
    var nmmCount = document.querySelectorAll('a[href*="nmm=1"]').length;
    return JSON.stringify({
      url: url,
      title: title,
      cf: isCF,
      logged_in: !hasPwd && !isAuthPage && hasWelcome,
      nmm_count: nmmCount,
      body_len: body.length
    });
  } catch (e) {
    return JSON.stringify({ error: String(e) });
  }
})()
"""


NMM_JS = r"""
(function () {
  var out = [];
  try {
    document.querySelectorAll('a[href*="nmm=1"]').forEach(function (a) {
      var h = a.getAttribute("href");
      if (h) out.push(h);
    });
  } catch (e) {}
  return JSON.stringify(out);
})()
"""


_FETCH_JS_TEMPLATE = r"""
(function () {
  window.__NXM__ = { stage: "start", nxm: [], error: "", target: "", total: 0, names: [] };
  try {
    var els = document.querySelectorAll("mod-download-modal[file]");
    window.__NXM__.total = els.length;
    if (!els.length) { window.__NXM__.stage = "no-links"; return "no-links"; }
    var want = "__NAME__";
    var pick = null, first = null;
    els.forEach(function (el) {
      var raw = (el.getAttribute("file") || "").replace(/\\\//g, "/");
      var j = null;
      try { j = JSON.parse(raw); } catch (e) {}
      if (!j) return;
      var fid = "";
      var lh = el.getAttribute("login-href") || "";
      if (lh) {
        try {
          var dec = decodeURIComponent(lh);
          var mm = dec.match(/file_id=(\d+)/);
          if (mm) fid = mm[1];
        } catch (e) {}
      }
      var info = { name: j.name || "", fid: fid };
      window.__NXM__.names.push(info.name);
      if (!first && fid) first = info;
      if (want && j.name === want && fid) pick = info;
    });
    window.__NXM__.names = window.__NXM__.names.slice(0, 6);
    var t = pick || first;
    if (!t) { window.__NXM__.stage = "no-links"; return "no-links"; }
    var base = location.pathname.replace(/\/$/, "");
    var target = base + "?tab=files&file_id=" + t.fid + "&nmm=1";
    window.__NXM__.target = target;
    window.__NXM__.picked = t.name;
    fetch(target, { credentials: "include" })
      .then(function (r) { return r.text(); })
      .then(function (text) {
        var m = text.match(/nxm:[^"'\s<>]+/g) || [];
        var clean = [];
        m.forEach(function (u) {
          u = u.replace(/&amp;/g, "&");
          if (clean.indexOf(u) === -1) clean.push(u);
        });
        window.__NXM__.nxm = clean.slice(0, 3);
        window.__NXM__.stage = "done";
      })
      .catch(function (e) {
        window.__NXM__.stage = "error";
        window.__NXM__.error = String(e).slice(0, 200);
      });
    return "started";
  } catch (e) {
    window.__NXM__.stage = "fatal";
    window.__NXM__.error = String(e);
    return "fatal";
  }
})()
"""


def _build_fetch_js(file_name: str = "") -> str:
    """生成抓取脚本；file_name 为空时用页面上第一个文件。"""
    name = "".join(ch for ch in (file_name or "") if ch not in '"\'\\')
    return _FETCH_JS_TEMPLATE.replace("__NAME__", name)


DIAG_JS = r"""
(function () {
  try {
    var out = {
      url: location.href,
      title: document.title,
      cf: false,
      nmm_links: [],
      nmm_total: 0,
      nxm_in_html: (document.documentElement.innerHTML.match(/nxm:/g) || []).length
    };
    out.cf = /请稍候|Just a moment|安全验证/.test(document.title + document.body.innerText.slice(0, 200));
    var links = [];
    document.querySelectorAll('a[href*="nmm=1"]').forEach(function (a) {
      var h = a.getAttribute("href");
      if (h && links.indexOf(h) === -1) links.push(h);
    });
    out.nmm_total = links.length;
    out.nmm_links = links.slice(0, 4);
    return JSON.stringify(out);
  } catch (e) {
    return JSON.stringify({ error: String(e) });
  }
})()
"""


def _is_cf(title: str) -> bool:
    t = title or ""
    return bool(
        ("请稍候" in t)
        or ("Just a moment" in t)
        or ("安全验证" in t)
        or ("Attention Required" in t)
        or ("Checking your browser" in t)
    )


class NexusBrowser:
    """管理内嵌的 Nexus 窗口。"""

    def __init__(self) -> None:
        self._win = None
        self._hidden = False
        self._lock = threading.Lock()

    # ---------- 窗口 ----------
    def is_open(self) -> bool:
        w = self._win
        if w is None:
            return False
        try:
            return not w.events.closed.is_set()
        except Exception:
            return False

    def open(self, url: str = NEXUS_LOGIN, hidden: bool = False) -> dict:
        """hidden=True 时窗口不可见，纯后台抓取，用户无感。"""
        with self._lock:
            if self.is_open():
                try:
                    self._win.load_url(url)
                    if not hidden:
                        self._win.show()
                    return {"ok": True, "reused": True, "hidden": self._hidden}
                except Exception:
                    self._win = None
            try:
                kw = {}
                if hidden:
                    # 屏外 = 用户看不见，但窗口真实渲染，CF 挑战能自动完成
                    kw = {"x": -32000, "y": -32000, "focus": False}
                self._win = webview.create_window(
                    "Nexus Mods",
                    url,
                    width=1120,
                    height=840,
                    min_size=(820, 620),
                    background_color="#100d0a",
                    **kw
                )
                self._hidden = bool(hidden)
                dlog("窗口已创建 hidden=%s: %s" % (hidden, url[:80]))
                return {"ok": True, "created": True, "hidden": bool(hidden)}
            except Exception as e:
                dlog("窗口创建失败: %r" % (e,))
                return {"ok": False, "error": str(e)}

    def show(self) -> dict:
        """把屏外窗口移回屏幕（验证需要人工点击时）。"""
        if not self.is_open():
            return {"ok": False, "error": "窗口没打开"}
        try:
            self._win.move(120, 90)
            try:
                self._win.show()
            except Exception:
                pass
            self._hidden = False
            dlog("窗口已移回屏内")
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def ensure_login(self) -> dict:
        """没有登录态时，用可见窗口让用户登录一次。"""
        if not self.is_open():
            r = self.open(NEXUS_LOGIN, hidden=False)
            return {"ok": r.get("ok", False), "needs_login": True, "opened": True}
        p = self.probe()
        if p.get("ok") and p.get("logged_in"):
            return {"ok": True, "needs_login": False}
        try:
            self._win.load_url(NEXUS_LOGIN)
            self._win.show()
            self._hidden = False
        except Exception:
            pass
        return {"ok": True, "needs_login": True, "opened": True}

    def close(self) -> dict:
        with self._lock:
            if self.is_open():
                try:
                    self._win.destroy()
                except Exception:
                    pass
            self._win = None
            return {"ok": True}

    def navigate(self, url: str, hidden: bool = False) -> dict:
        dlog("navigate: %s (open=%s hidden=%s)" % (url[:90], self.is_open(), hidden))
        if not self.is_open():
            return self.open(url, hidden=hidden)
        try:
            self._win.load_url(url)
            if hidden and not getattr(self, "_hidden", False):
                try:
                    self._win.hide()
                    self._hidden = True
                except Exception:
                    pass
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------- 状态 ----------
    def probe(self) -> dict:
        if not self.is_open():
            return {"ok": False, "error": "窗口没打开"}
        try:
            raw = self._win.evaluate_js(PROBE_JS)
        except Exception as e:
            return {"ok": False, "error": "读取页面失败：%s" % e}
        if not raw:
            return {"ok": False, "error": "页面还没加载完"}
        try:
            return {"ok": True, **(json.loads(raw) if isinstance(raw, str) else raw)}
        except Exception:
            return {"ok": False, "error": "页面返回格式异常"}

    def cookies(self) -> list:
        if not self.is_open():
            return []
        try:
            return [{"name": getattr(c, "name", ""), "domain": getattr(c, "domain", "")}
                    for c in (self._win.get_cookies() or [])]
        except Exception:
            return []

    def diagnose(self) -> dict:
        if not self.is_open():
            dlog("diagnose: 窗口没打开")
            return {"ok": False, "error": "窗口没打开"}
        try:
            raw = self._win.evaluate_js(DIAG_JS)
        except Exception as e:
            dlog("diagnose err: %r" % (e,))
            return {"ok": False, "error": str(e)}
        dlog("DIAG " + str(raw)[:1500])
        return {"ok": True, "raw": str(raw)[:1500]}

    # ---------- 等 CF ----------
    def _wait_cf(self, timeout: float, note: str = "") -> dict:
        if not self.is_open():
            return {"ok": False, "error": "窗口没打开"}
        deadline = time.time() + timeout
        waited = 0.0
        title = ""
        while time.time() < deadline:
            try:
                title = str(self._win.evaluate_js("document.title") or "")
            except Exception:
                title = ""
            if title and not _is_cf(title):
                return {"ok": True, "title": title, "cf_waited": waited}
            waited += 3
            if int(waited) % 15 == 0:
                dlog("等 CF %.0fs %s title=%r" % (waited, note, title[:40]))
            if waited >= 25 and getattr(self, "_hidden", False):
                dlog("CF 25s 未过，窗口移回屏内等人工")
                try:
                    self.show()
                except Exception:
                    pass
            time.sleep(3)
        return {"ok": False, "cf": True, "title": title,
                "error": "Nexus 人机验证还没通过，请在窗口里点一下验证框再试"}

    # ---------- 抓 nxm ----------
    def fetch_nxm(self, file_name: str = "", timeout: float = 90.0) -> dict:
        """等 CF → fetch nmm 链接 → 取出 nxm 授权链接。"""
        w = self._wait_cf(timeout, "fetch_nxm")
        if not w.get("ok"):
            return w

        # 页面是异步渲染的：CF 通过后文件列表还要等 JS 画出来。
        # 轮询等下载按钮出现，最多 30 秒。
        deadline = time.time() + 30
        count = 0
        while time.time() < deadline:
            try:
                raw = self._win.evaluate_js(
                    'document.querySelectorAll("mod-download-modal[file]").length')
                count = int(raw or 0)
            except Exception:
                count = 0
            if count > 0:
                break
            dlog("等页面渲染按钮… count=0")
            time.sleep(2)
        if count == 0:
            dlog("fetch_nxm: 30 秒仍无按钮 title=%r" % str(w.get("title"))[:50])
            return {"ok": False, "total_files": 0,
                    "error": "页面文件列表没加载出来，稍等几秒点「重新抓取」",
                    "title": w.get("title", "")}
        dlog("按钮就绪 count=%d" % count)

        try:
            self._win.evaluate_js(_build_fetch_js(file_name))
        except Exception as e:
            return {"ok": False, "error": "页面脚本执行失败：%s" % e}

        res: dict = {}
        sub = time.time() + 20
        while time.time() < sub:
            time.sleep(1.5)
            try:
                raw = self._win.evaluate_js("JSON.stringify(window.__NXM__ || {})")
                res = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except Exception:
                continue
            if res.get("stage") in ("done", "no-links", "error", "fatal"):
                break

        stage = res.get("stage", "timeout")
        nxm = res.get("nxm") or []
        dlog("fetch_nxm stage=%s total=%s nxm=%d cf=%.0fs target=%s" % (
            stage, res.get("total"), len(nxm), w.get("cf_waited", 0), str(res.get("target"))[:80]))

        if nxm:
            return {"ok": True, "nxm": nxm[0], "nxm_all": nxm,
                    "total_files": res.get("total", 0),
                    "cf_waited": w.get("cf_waited", 0), "title": w.get("title", "")}
        if stage == "no-links":
            return {"ok": False, "total_files": 0,
                    "error": "页面上没有下载按钮，请确认停在 Files 标签页"}
        return {"ok": False, "stage": stage,
                "error": res.get("error") or "没取到授权链接，页面可能还没加载完"}

    def list_nmm(self) -> dict:
        """列出当前页面所有 nmm 下载链接（调试用）。"""
        if not self.is_open():
            return {"ok": False, "error": "窗口没打开"}
        try:
            raw = self._win.evaluate_js(NMM_JS)
            items = json.loads(raw) if isinstance(raw, str) else (raw or [])
            return {"ok": True, "items": items, "count": len(items)}
        except Exception as e:
            return {"ok": False, "error": str(e)}


BROWSER = NexusBrowser()
