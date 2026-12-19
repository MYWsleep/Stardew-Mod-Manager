"""Stardew Mod Manager —— 星露谷物语 Mod 管理器

启动：python app.py
处理 nxm 链接：python app.py "nxm://stardewvalley/mods/123/files/456?key=..&expires=.."
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
from collections import OrderedDict
from pathlib import Path

import requests
import webview

from backend import about, config, gamepath, mods as mods_mod, nexus, nxm, smapi, translate as translate_mod, updates as updates_mod, weblogin
from backend import analysis, curseforge, download as download_mod, instances, modpack, selfupdate

APP_TITLE = "星露谷物语 Mod 管理器"
if getattr(sys, "frozen", False):
    BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
# 下载缓存放在程序目录旁，用户能直接看到下载的 zip
DOWNLOAD_DIR = Path(os.environ.get("SMM_DOWNLOAD_DIR") or (config.DATA_DIR / "downloads"))
try:
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass


def _sweep_parts() -> None:
    """启动清理下载残留：无元数据的孤儿 .part 和过期残留删掉，
    有元数据未过期的保留，等同名任务重试时续传。"""
    try:
        download_mod.sweep(DOWNLOAD_DIR)
    except Exception:
        pass
NXM_QUEUE = config.DATA_DIR / "nxm_queue.jsonl"
CACHE_MODS = config.DATA_DIR / "cache_mods.json"
CACHE_BROWSE = config.DATA_DIR / "cache_browse.json"


def _cache_read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _cache_write(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


# ---------- 复用的 Nexus 连接（避免每次浏览都重做 TLS 握手）----------
_V2_LOCK = threading.Lock()
_V2_STATE: dict = {"key": None, "client": None}


def _v2() -> nexus.NexusV2:
    key = config.load().get("nexus_api_key", "") or ""
    with _V2_LOCK:
        if _V2_STATE["client"] is None or _V2_STATE["key"] != key:
            _V2_STATE["client"] = nexus.NexusV2(key)
            _V2_STATE["key"] = key
        return _V2_STATE["client"]


# ---------- 浏览结果内存缓存 + 预取下一页 ----------
BROWSE_TTL = 300
_BROWSE_MEMO: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
_BROWSE_LOCK = threading.Lock()


def _memo_get(key: tuple) -> dict | None:
    now = time.time()
    with _BROWSE_LOCK:
        hit = _BROWSE_MEMO.get(key)
        if not hit:
            return None
        ts, val = hit
        if now - ts > BROWSE_TTL:
            _BROWSE_MEMO.pop(key, None)
            return None
        _BROWSE_MEMO.move_to_end(key)
        return val


def _memo_put(key: tuple, val: dict) -> None:
    with _BROWSE_LOCK:
        _BROWSE_MEMO[key] = (time.time(), val)
        _BROWSE_MEMO.move_to_end(key)
        while len(_BROWSE_MEMO) > 40:
            _BROWSE_MEMO.popitem(last=False)


def _prefetch(query: str, sort: str, offset: int, count: int, category: str) -> None:
    def run() -> None:
        try:
            key = (query, sort, int(offset), int(count), category)
            if _memo_get(key):
                return
            r = _v2().browse(query=query, sort=sort, offset=int(offset), count=int(count), category=category)
            _memo_put(key, r)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()


# ============================ 下载任务 ============================
TASK_STEPS = ["打开页面", "获取授权", "下载文件", "安装到游戏"]


class Task:
    """一个下载/安装任务。status: queued | running | ok | error | cancelled | waiting"""

    def __init__(self, kind: str, label: str, *, mod_id: int = 0,
                 file_id: int = 0, url: str = "", game_path: str = "", note: str = "",
                 mods_root: str = "", payload: dict | None = None):
        self.id = f"{int(time.time() * 1000)}{len(TASKS):02d}"
        self.kind = kind
        self.label = label
        self.mod_id = int(mod_id or 0)
        self.file_id = int(file_id or 0)
        self.url = url
        self.game_path = game_path
        self.mods_root = mods_root
        self.payload = dict(payload or {})   # 整合包路径 / CF 参数等
        self.note = note
        self.total = 0
        self.done = 0
        # 子进度：一个任务里还有 N 个小步骤（批量下载、整包导出）时用它
        self.sub_total = 0
        self.sub_done = 0
        self.sub_label = ""
        self.status = "queued"
        self.error = ""
        self.result: dict = {}
        self.created = time.time()
        self.started = 0.0
        self.finished = 0.0
        self._last_done = 0
        self._last_t = 0.0
        self.speed = 0.0
        self.cancelled = False
        self.step = 0          # 0=未开始 1..4=进行中 5=全部完成
        self.installed = []    # 装进 Mods 的文件夹名，删除文件时用
        self.part = ""         # 没下完的临时文件（.part）
        self.src = ""          # 下完的安装包
        self._resp = None      # 正在读的响应，取消时关掉它

    def set_sub(self, total: int | None = None, *, done: int | None = None,
                label: str | None = None, bump: bool = False) -> None:
        """子进度。批量任务里每完成一项就 bump 一次。"""
        if total is not None:
            self.sub_total = max(0, int(total))
        if done is not None:
            self.sub_done = max(0, int(done))
        if bump:
            self.sub_done += 1
        if label is not None:
            self.sub_label = str(label)[:120]

    def tick_speed(self) -> None:
        now = time.time()
        if self._last_t and now - self._last_t > 0.6:
            inst = (self.done - self._last_done) / (now - self._last_t)
            self.speed = inst if self.speed == 0 else (self.speed * 0.6 + inst * 0.4)
            self._last_done = self.done
            self._last_t = now
        elif not self._last_t:
            self._last_t = now
            self._last_done = self.done

    def snapshot(self) -> dict:
        pct = (self.done / self.total * 100) if self.total else 0
        if self.status == "ok":
            pct = 100
        eta = 0
        speed = self.speed if self.status == "running" else 0
        if speed > 1024 and self.total > self.done:
            eta = int((self.total - self.done) / speed)
        elapsed = (self.finished or time.time()) - self.started if self.started else 0
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "mod_id": self.mod_id,
            "file_id": self.file_id,
            "note": self.note,
            "total": self.total,
            "done": self.done,
            "percent": round(min(100.0, pct), 1),
            "speed": int(speed),
            "eta": eta,
            "status": self.status,
            "error": self.error,
            "result": self.result,
            "elapsed": round(elapsed, 1),
            "step": self.step,
            "steps": TASK_STEPS,
            "installed": self.installed,
            "cancelled": bool(self.cancelled),
            "sub": {
                "total": self.sub_total,
                "done": self.sub_done,
                "percent": round(self.sub_done / self.sub_total * 100, 1) if self.sub_total else 0,
                "label": self.sub_label,
            },
        }


TASKS: dict[str, Task] = {}
TASKS_LOCK = threading.Lock()
WORKER_LOCK = threading.Lock()
WORKER_BUSY = False
MAX_KEEP = 60


def _new_task(kind: str, label: str, **kw) -> Task:
    t = Task(kind, label, **kw)
    with TASKS_LOCK:
        TASKS[t.id] = t
        if len(TASKS) > MAX_KEEP:
            finished = [k for k, v in TASKS.items() if v.status not in ("queued", "running", "waiting")]
            for k in sorted(finished, key=lambda x: TASKS[x].created)[: max(0, len(TASKS) - MAX_KEEP)]:
                TASKS.pop(k, None)
    return t


def _queue_snapshot() -> list[dict]:
    with TASKS_LOCK:
        items = sorted(TASKS.values(), key=lambda t: t.created, reverse=True)
    return [t.snapshot() for t in items]


MAX_WORKERS = 3
WORKER_THREADS = 3          # 实际启动的线程数，随需求增长不超过 MAX_WORKERS
INSTALL_LOCK = threading.Lock()   # 解压/写 Mods 目录仍然串行：同一个目录不能并发写


def _start_worker() -> None:
    """按需补足下载线程。下载可以并行，安装阶段由 INSTALL_LOCK 串起来。"""
    global WORKER_THREADS
    with WORKER_LOCK:
        alive = sum(1 for th in threading.enumerate() if th.name.startswith("sm-worker"))
        if alive >= MAX_WORKERS:
            return
        need = MAX_WORKERS - alive
    for _ in range(need):
        WORKER_THREADS += 1
        threading.Thread(target=_worker_loop, name=f"sm-worker-{WORKER_THREADS}", daemon=True).start()


def _take_queued() -> Task | None:
    """取一个排队任务并**在锁里**标记 running，避免两个线程抢到同一个。"""
    with TASKS_LOCK:
        nxt = None
        for t in TASKS.values():
            if t.status == "queued":
                if nxt is None or t.created < nxt.created:
                    nxt = t
        if nxt is not None:
            nxt.status = "running"
            nxt.started = time.time()
        return nxt


def _worker_loop() -> None:
    global WORKER_BUSY
    while True:
        task = _take_queued()
        if task is None:
            with WORKER_LOCK:
                WORKER_BUSY = False
            return
        try:
            _run_task(task)
        except Exception:
            traceback.print_exc()
            task.status = "error"
            task.error = task.error or "任务异常中断"
            task.finished = time.time()


def _run_task(task: Task) -> None:
    task.status = "running"
    task.started = task.started or time.time()
    weblogin.dlog("[task] start %r kind=%s url=%s" % (task.label, task.kind, str(task.url)[:90]))
    task.step = 3
    try:
        handler = {
            "modpack": _run_modpack,
            "selfupdate": _run_selfupdate,
        }.get(task.kind, _run_mod_install)
        handler(task)
    except Exception as e:
        if not task.cancelled:
            traceback.print_exc()
        _purge_task_files(task, keep_part=not task.cancelled)
        if task.cancelled:
            task.status = "cancelled"
            task.error = ""
        else:
            task.status = "error"
            task.error = str(e)
    finally:
        task.finished = time.time()


def _run_mod_install(task: Task) -> None:
    """下载 zip → 解压进 Mods。Nexus / CurseForge / 直链都走这里。"""
    fname = _safe_name(task.label)
    if not fname.lower().endswith(".zip"):
        fname += ".zip"
    dest = _task_dest(task, fname)
    print(f"[task] download -> {dest}", flush=True)
    dest = _download(task.url, dest, task)
    print(f"[task] saved {dest} ({task.done} bytes)", flush=True)
    if task.cancelled:
        task.status = "cancelled"
        _purge_task_files(task)
        return
    if not task.game_path:
        task.status = "error"
        task.error = "没有设置游戏路径"
        _purge_task_files(task)
        return
    task.step = 4
    root = task.mods_root or instances.active_mods_root(task.game_path)
    # 登记来源：导出整合包时靠它带上 Nexus/CF 的 ID
    if task.kind == "cf":
        source_meta = {"source": "curseforge", "cf_id": task.mod_id,
                       "cf_file_id": task.file_id}
    elif task.mod_id:
        source_meta = {"source": "nexus", "nexus_id": task.mod_id}
    else:
        source_meta = None
    with INSTALL_LOCK:
        res = mods_mod.install_zip(task.game_path, str(dest), backup=True, mods_root=root,
                                   source_meta=source_meta)
    weblogin.dlog("安装结果: %s" % str(res)[:300])
    task.result = res
    try:
        task.installed = [i.get("folder") for i in (res.get("installed") or []) if i.get("folder")]
    except Exception:
        task.installed = []
    if task.cancelled:
        task.status = "cancelled"
        _purge_task_files(task)
        return
    if res.get("ok"):
        task.status = "ok"
        task.step = 5
        _purge_task_files(task)
    else:
        task.status = "error"
        task.error = res.get("error") or "安装失败"


def _run_modpack(task: Task) -> None:
    """导入整合包。带文件的直接解；纯清单的按 Nexus ID 排队下载。"""
    zip_path = str(task.payload.get("zip_path") or "")
    if not zip_path:
        task.status = "error"
        task.error = "整合包路径为空"
        return
    root = task.mods_root or instances.active_mods_root(task.game_path)
    task.set_sub(0, done=0, label="读取整合包")
    res = modpack.import_pack(
        task.game_path, root, zip_path,
        only_missing=bool(task.payload.get("only_missing", True)),
        progress=lambda done, total, label: task.set_sub(total, done=done, label=label),
    )
    task.result = res
    if task.cancelled:
        task.status = "cancelled"
        return
    if not res.get("ok"):
        task.status = "error"
        task.error = res.get("error") or "导入失败"
        return
    task.installed = [i.get("folder") for i in (res.get("installed") or []) if i.get("folder")]
    pending = res.get("pending") or []
    # 清单模式：把缺的丢回队列自己下载（Nexus / CurseForge 各走各的）
    note = f"来自整合包 {res.get('meta', {}).get('name', '')}"
    for p in pending:
        if p.get("source") == "curseforge" and int(p.get("cf_id") or 0) > 0:
            key = config.load().get("cf_api_key") or ""
            if not key.strip():
                res.setdefault("errors", []).append(
                    f"{p.get('name') or '?'}：来自 CurseForge，需要先在设置里填 CF API Key 才能自动下载")
                continue
            try:
                info = curseforge.download_url(
                    int(p["cf_id"]), int(p.get("cf_file_id") or 0), key)
            except curseforge.CFError as e:
                res.setdefault("errors", []).append(f"{p.get('name') or '?'}：{e}")
                continue
            if not info.get("ok"):
                res.setdefault("errors", []).append(
                    f"{p.get('name') or '?'}：{info.get('error') or '拿不到下载地址'}")
                continue
            _new_task(
                "cf",
                p.get("name") or f"CF {p.get('cf_id')}",
                mod_id=int(p["cf_id"]),
                file_id=int(p.get("cf_file_id") or 0),
                url=info.get("url") or "",
                game_path=task.game_path,
                mods_root=root,
                note=note,
            )
        else:
            _new_task(
                "nexus",
                p.get("name") or f"mod {p.get('nexus_id')}",
                mod_id=int(p.get("nexus_id") or 0),
                game_path=task.game_path,
                mods_root=root,
                note=note,
            )
    if pending:
        _start_worker()
    task.step = 5
    task.status = "ok"


def _run_selfupdate(task: Task) -> None:
    """下载更新包，不安装——装由用户点『重启并更新』触发。"""
    fname = _safe_name(task.label) or "StardewModManager-setup.exe"
    if not fname.lower().endswith(".exe"):
        fname += ".exe"
    dest = _task_dest(task, fname)
    dest = _download(task.url, dest, task)
    if task.cancelled:
        task.status = "cancelled"
        return
    task.result = {"path": str(dest), "size": task.done}
    task.step = 5
    task.status = "ok"



def _name_from_url(url: str, fallback: str = "") -> str:
    """Nexus CDN 的 name 字段是 CDN 名字，真文件名在 URL 里。"""
    try:
        from urllib.parse import unquote
        u = str(url).split("?")[0].split("#")[0]
        base = u.rstrip("/").split("/")[-1]
        base = unquote(base)
        if base and "." in base:
            return base[:80]
    except Exception:
        pass
    return fallback or "mod.zip"


def _safe_name(name: str) -> str:
    s = "".join(ch for ch in (name or "mod") if ch not in r'<>:"/\|?*').strip()
    return s[:60] or "mod"


def _task_dest(task: Task, fname: str) -> Path:
    """下载落点：按 来源+mod+文件 定名，不带任务 id。

    这样失败重试（哪怕重启软件后重新点）落到同一个 dest，
    backend.download 才能找到 .part 续传。没有 id 的直链用
    URL 路径的哈希（签名参数会变，不能算进去）。
    """
    if task.mod_id:
        key = f"{task.kind}_{task.mod_id}_{task.file_id}"
    else:
        import hashlib

        path = urllib.parse.urlparse(task.url or "").path
        key = f"{task.kind}_{hashlib.sha1(path.encode()).hexdigest()[:12]}"
    return DOWNLOAD_DIR / f"{key}_{fname}"


def _purge_task_files(task: Task, *, keep_part: bool = False) -> None:
    """删掉任务留下的半截文件和没人要的安装包。

    keep_part=True 用于下载失败：.part + 元数据留着给重试续传；
    用户主动取消时不 keep，清干净。
    """
    targets = [task.src] if keep_part else [task.part, task.src]
    for p in targets:
        if not p:
            continue
        try:
            Path(p).unlink(missing_ok=True)
            if p == task.part:
                # .part 的续传元数据一起清
                Path(p + ".json").unlink(missing_ok=True)
            weblogin.dlog("[task] purge %s" % p)
        except Exception as e:
            weblogin.dlog("[task] purge failed %s: %s" % (p, e))
    if not keep_part:
        task.part = ""
    task.src = ""


def _abort_stream(task: Task) -> None:
    """关掉正在读的响应，让阻塞中的 iter_content 立刻抛错。"""
    r = getattr(task, "_resp", None)
    if r is not None:
        try:
            r.close()
        except Exception:
            pass


def _download(url: str, dest: Path, task: Task) -> Path:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.nexusmods.com/",
        "Origin": "https://www.nexusmods.com",
    }
    weblogin.dlog("下载开始 url=%s" % str(url)[:150])
    task.part = str(download_mod.part_path(dest))

    def _on_progress(done: int, total: int) -> None:
        task.done = done
        if total:
            task.total = total
        task.tick_speed()

    def _on_response(r) -> None:
        task._resp = r
        weblogin.dlog("下载响应 HTTP %s len=%s final=%s" % (
            r.status_code, r.headers.get("Content-Length"), str(r.url)[:120]))

    try:
        out = download_mod.download(
            url, dest, headers=headers, on_progress=_on_progress,
            is_cancelled=lambda: task.cancelled, on_response=_on_response)
    except Exception:
        if task.cancelled:
            _purge_task_files(task)   # 用户取消：半截文件清干净
        # 下载失败：.part + 元数据保留，重试时续传（_run_task 同理 keep）
        raise
    finally:
        task._resp = None
    task.part = ""
    task.src = str(out)
    return out


# ============================ JS API ============================
def _first_window():
    """取当前窗口。不要把它存成 Api 的属性：pywebview 会遍历 js_api 实例的属性做
    introspection，而 Window 对象带循环引用，会导致 maximum recursion depth exceeded。"""
    try:
        return webview.windows[0] if webview.windows else None
    except Exception:
        return None


class Api:
    def __init__(self):
        self._cfg = config.load()
        _sweep_parts()

    # ---------- 基础 ----------
    def get_state(self) -> dict:
        self._cfg = config.load()
        gp = self._cfg.get("game_path") or ""
        detect = gamepath.detect()
        if not gamepath.is_valid_game_dir(gp) and detect["found"]:
            gp = detect["primary"]
            self._cfg["game_path"] = gp
            config.save(self._cfg)
        return {
            "config": {
                "game_path": gp,
                "has_api_key": bool(self._cfg.get("nexus_api_key")),
                "has_cf_key": bool(self._cfg.get("cf_api_key")),
                "update_repo": self._cfg.get("update_repo", ""),
                "auto_backup": bool(self._cfg.get("auto_backup", True)),
                "confirm_delete": bool(self._cfg.get("confirm_delete", True)),
                "theme": self._cfg.get("theme", "dark"),
                "lang": self._cfg.get("lang", "zh-CN"),
                "view_mode": self._cfg.get("view_mode", "grid"),
            },
            "mods_cache": _cache_read(CACHE_MODS),
            "browse_cache": _cache_read(CACHE_BROWSE),
            "detect": detect,
            "game_valid": gamepath.is_valid_game_dir(gp),
            "smapi": smapi.local_version(gp) if gp else {"installed": False, "version": ""},
            "nxm_registered": nxm.is_registered(),
            "app_version": about.APP_VERSION,
            "instances": instances.list_instances(gp) if gp else {"ok": True, "instances": []},
        }

    def detect_game(self) -> dict:
        return gamepath.detect()

    def choose_game_path(self) -> dict:
        win = _first_window()
        if not win:
            return {"ok": False, "error": "窗口未就绪"}
        res = win.create_file_dialog(webview.FOLDER_DIALOG)
        if not res:
            return {"ok": False, "cancelled": True}
        path = res[0] if isinstance(res, (list, tuple)) else res
        if not gamepath.is_valid_game_dir(path):
            return {"ok": False, "error": "这个目录里没有 Stardew Valley.exe"}
        self._cfg = config.load()
        self._cfg["game_path"] = path
        config.save(self._cfg)
        return {"ok": True, "path": path}

    def set_game_path(self, path: str) -> dict:
        if not gamepath.is_valid_game_dir(path):
            return {"ok": False, "error": "这个目录里没有 Stardew Valley.exe"}
        self._cfg = config.load()
        self._cfg["game_path"] = path
        config.save(self._cfg)
        return {"ok": True, "path": path}

    def save_settings(self, patch: dict) -> dict:
        self._cfg = config.load()
        for k, v in (patch or {}).items():
            if k in ("game_path", "nexus_api_key", "cf_api_key", "update_repo", "theme",
                     "auto_backup", "confirm_delete", "lang", "view_mode"):
                self._cfg[k] = v
        config.save(self._cfg)
        return {"ok": True}

    # ---------- Nexus ----------
    def _client(self) -> nexus.NexusClient:
        self._cfg = config.load()
        return nexus.NexusClient(self._cfg.get("nexus_api_key", ""))

    def nexus_validate(self, api_key: str | None = None) -> dict:
        key = api_key if api_key is not None else (config.load().get("nexus_api_key") or "")
        try:
            c = nexus.NexusClient(key)
            info = c.validate_key()
            if api_key:
                cfg = config.load()
                cfg["nexus_api_key"] = key.strip()
                config.save(cfg)
            return {"ok": True, **info}
        except nexus.NexusError as e:
            return {"ok": False, "error": str(e)}

    def nexus_browse(self, query: str = "", sort: str = "downloads",
                     offset: int = 0, count: int = 24, category: str = "") -> dict:
        """v2 GraphQL 浏览：支持搜索、排序、分类筛选、分页，不需要 API Key。

        三层加速：进程内共享连接（省掉 TLS 握手）、结果内存缓存 5 分钟、返回后预取下一页。
        """
        q = (query or "").strip()
        cat = (category or "").strip()
        off = int(offset)
        cnt = int(count)
        key = (q, sort or "downloads", off, cnt, cat)
        hit = _memo_get(key)
        if hit is not None:
            return {"ok": True, **hit, "cached": True}
        try:
            r = _v2().browse(query=q, sort=sort, offset=off, count=cnt, category=cat)
            _memo_put(key, r)
            if off == 0:
                _cache_write(CACHE_BROWSE, {
                    "ts": int(time.time()), "query": q, "sort": sort,
                    "category": cat,
                    "items": r.get("items") or [], "total": r.get("total") or 0,
                    "count": cnt,
                })
            if len(r.get("items") or []) >= cnt:
                _prefetch(q, sort, off + cnt, cnt, cat)
            return {"ok": True, **r}
        except nexus.NexusError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def translate_texts(self, items: list) -> dict:
        """批量翻译（英→中）。长文自动切段，结果永久缓存在本地。"""
        try:
            arr = []
            for x in (items or []):
                s = str(x or "").strip()
                if s and s not in arr:
                    arr.append(s[:8000])
            r = translate_mod.translate_batch(arr[:60], workers=3)
            return {"ok": True, **r}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def translate_status(self) -> dict:
        """翻译引擎状态：离线模型下载进度 / 在线回退是否可用。"""
        try:
            return {"ok": True, **translate_mod.engine_status()}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def translate_prepare(self) -> dict:
        """开始下载离线模型（后台线程，可重复调用看进度）。"""
        try:
            return {"ok": True, **translate_mod.prepare_offline()}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def translate_clear_cache(self) -> dict:
        try:
            return translate_mod.clear_cache()
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def check_updates(self, force: bool = False) -> dict:
        """检查已安装 Mod 是否有新版（结果缓存 6 小时）。"""
        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        try:
            data = mods_mod.scan(gp)
            r = updates_mod.check(data.get("mods") or [],
                                  config.load().get("nexus_api_key", ""), force=bool(force))
            return {"ok": True, **r}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def update_mod(self, folder: str) -> dict:
        """把某个已安装 Mod 更新到 Nexus 上的最新版（走内置浏览器抓 nxm）。"""
        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        data = mods_mod.scan(gp)
        m = next((x for x in (data.get("mods") or []) if x.get("folder") == folder), None)
        if not m:
            return {"ok": False, "error": "找不到这个模组"}
        nid = int(m.get("nexus_id") or 0)
        if not nid:
            return {"ok": False, "error": "这个模组没有声明 Nexus ID，无法自动更新"}
        try:
            r = updates_mod.check([m], config.load().get("nexus_api_key", ""), force=True)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        info = next((u for u in (r.get("updates") or [])), None)
        if not info:
            return {"ok": False, "error": "已经是最新版本"}
        res = self.install_via_browser(nid, m.get("name") or "", int(info.get("file_id") or 0),
                                       str(info.get("file_name") or ""))
        if isinstance(res, dict):
            res["latest"] = info.get("latest")
        return res

    def nexus_detail(self, mod_id: int) -> dict:
        """v2 详情（不需要 API Key）；文件列表仍走 v1，需要 Key。"""
        try:
            c = nexus.NexusV2(config.load().get("nexus_api_key", ""))
            mod = c.detail(int(mod_id))
        except nexus.NexusError as e:
            return {"ok": False, "error": str(e)}

        files: list = []
        try:
            if config.load().get("nexus_api_key"):
                v1 = self._client()
                files = v1.files(int(mod_id))
        except Exception:
            files = []
        return {"ok": True, "mod": mod, "files": files}

    def account_info(self) -> dict:
        """当前 Nexus 账号类型（决定能否 API 直下）。"""
        try:
            c = self._client()
            info = c.validate_key()
            return {"ok": True, **info}
        except nexus.NexusError as e:
            return {"ok": False, "error": str(e)}

    # ---------- 一体化下载（内置浏览器） ----------
    def open_nexus_login(self) -> dict:
        """打开内嵌 Nexus 窗口，让用户登录。"""
        return weblogin.BROWSER.open(weblogin.NEXUS_LOGIN)

    def open_nexus_mod(self, mod_id: int, hidden: bool = True) -> dict:
        """在（默认隐藏的）内置窗口里打开某个 mod 的 Files 页。"""
        url = f"https://www.nexusmods.com/{nexus.GAME}/mods/{int(mod_id)}?tab=files"
        return weblogin.BROWSER.navigate(url, hidden=hidden)

    def show_nexus_window(self) -> dict:
        """把隐藏的窗口显示出来，供用户在验证失败时手动处理。"""
        return weblogin.BROWSER.show()

    def nexus_login_visible(self) -> dict:
        """用户主动点「登录 Nexus」时用的可见窗口。"""
        return weblogin.BROWSER.open(weblogin.NEXUS_LOGIN, hidden=False)

    def nex_diagnose(self) -> dict:
        """排查用：把内置浏览器当前页面的结构写到 debug.log。"""
        return weblogin.diagnose()

    def nex_win_status(self) -> dict:
        b = weblogin.BROWSER
        if not b.is_open():
            return {"ok": True, "open": False}
        p = b.probe()
        return {
            "ok": True,
            "open": True,
            "logged_in": bool(p.get("logged_in")),
            "url": p.get("url", ""),
            "title": p.get("title", ""),
            "link_count": len(p.get("links") or []),
        }

    def install_via_browser(self, mod_id: int, mod_name: str = "", file_id: int = 0,
                            file_name: str = "", timeout: float = 90.0) -> dict:
        """一体化：开窗 → 打开 mod 页 → 等 CF → 取 nxm → 换地址 → 入队。"""
        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}

        mid = int(mod_id)
        label = mod_name or f"mod {mid}"

        # 建占位任务，让下载页立刻有反馈
        task = _new_task(
            "nxm_wait", label, mod_id=mid, file_id=int(file_id or 0), game_path=gp,
            note="正在打开 Nexus 页面（首次需过人机验证）",
        )
        task.status = "waiting"

        task.step = 1
        r = self.open_nexus_mod(mid, hidden=True)
        if not r.get("ok"):
            task.status = "error"
            task.error = r.get("error") or "打开页面失败"
            return {"ok": False, "error": task.error, "task": task.snapshot()}

        task.step = 2
        task.note = "正在获取下载授权"
        p = weblogin.BROWSER.fetch_nxm(file_name or "", timeout=timeout)

        if not p.get("ok"):
            task.status = "error"
            task.error = p.get("error") or "没取到授权链接"
            if p.get("cf"):
                try:
                    weblogin.BROWSER.show()
                except Exception:
                    pass
            return {
                "ok": False,
                "need_verify": bool(p.get("cf")),
                "error": task.error,
                "task": task.snapshot(),
                "title": p.get("title", ""),
            }

        nxm = p.get("nxm") or ""
        parsed = nexus.NexusClient.parse_nxm(nxm)
        if not parsed:
            task.status = "error"
            task.error = "授权链接格式异常"
            return {"ok": False, "error": "授权链接格式异常", "task": task.snapshot()}

        task.note = "换取下载地址"
        try:
            real = self._client().nxm_download_links(parsed)
        except nexus.NexusError as e:
            task.status = "error"
            task.error = str(e)
            return {"ok": False, "error": str(e), "task": task.snapshot()}

        url = (real[0].get("URI") or real[0].get("uri") or "") if real else ""
        if not url:
            task.status = "error"
            task.error = "Nexus 没返回下载地址"
            return {"ok": False, "error": "Nexus 没返回下载地址", "task": task.snapshot()}

        name = _name_from_url(url, label)
        task.url = url
        task.label = name
        task.file_id = parsed["file_id"]
        task.kind = "nxm"
        task.note = "内置浏览器抓取"
        task.cancelled = False
        task.done = 0
        task.total = 0
        task.step = 3
        task.status = "queued"
        _start_worker()
        return {
            "ok": True, "queued": True, "task": task.snapshot(),
            "cf_waited": p.get("cf_waited", 0),
            "total_files": p.get("total_files", 0),
        }

    def grab_from_browser(self, mod_name: str = "", timeout: float = 80.0) -> dict:
        """从当前打开的 Nexus 页面抓链接并下载。"""
        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}

        p = weblogin.BROWSER.fetch_nxm(timeout=timeout)
        if not p.get("ok"):
            return {"ok": False, "error": p.get("error") or "没取到链接",
                    "need_verify": bool(p.get("cf"))}

        parsed = nexus.NexusClient.parse_nxm(p["nxm"])
        if not parsed:
            return {"ok": False, "error": "链接格式不认识"}

        try:
            real = self._client().nxm_download_links(parsed)
        except nexus.NexusError as e:
            return {"ok": False, "error": f"换取下载地址失败：{e}"}

        url = (real[0].get("URI") or real[0].get("uri") or "") if real else ""
        if not url:
            return {"ok": False, "error": "Nexus 没返回下载地址"}

        name = _name_from_url(url, mod_name or f"mod {parsed['mod_id']}")
        with TASKS_LOCK:
            waiter = next(
                (t for t in TASKS.values()
                 if t.status == "waiting" and t.mod_id == parsed["mod_id"]),
                None,
            )
        if waiter:
            waiter.url = url
            waiter.label = name
            waiter.file_id = parsed["file_id"]
            waiter.kind = "nxm"
            waiter.note = "内置浏览器抓取"
            waiter.status = "queued"
            task = waiter
        else:
            task = _new_task(
                "nxm", name, mod_id=parsed["mod_id"], file_id=parsed["file_id"],
                url=url, game_path=gp, note="内置浏览器抓取",
            )
        _start_worker()
        return {"ok": True, "queued": True, "task": task.snapshot(),
                "total_files": p.get("total_files", 0)}

    # ---------- nxm ----------
    def handle_nxm(self, url: str) -> dict:
        parsed = nexus.NexusClient.parse_nxm(url)
        if not parsed:
            return {"ok": False, "error": "nxm 链接格式不正确"}
        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        try:
            c = self._client()
            links = c.nxm_download_links(parsed)
        except nexus.NexusError as e:
            return {"ok": False, "error": str(e)}
        if not links:
            return {"ok": False, "error": "换取下载地址失败"}
        url_dl = links[0].get("URI") or links[0].get("uri") or ""
        name = links[0].get("name") or f"nexus_{parsed['mod_id']}"

        # 把对应的等待任务转成正式下载任务
        with TASKS_LOCK:
            waiter = next(
                (t for t in TASKS.values()
                 if t.kind == "nxm_wait" and t.mod_id == parsed["mod_id"] and t.status == "waiting"),
                None,
            )
        if waiter:
            waiter.url = url_dl
            waiter.label = name
            waiter.file_id = parsed["file_id"]
            waiter.kind = "nxm"
            waiter.note = "浏览器授权下载"
            waiter.status = "queued"
            task = waiter
        else:
            task = _new_task("nxm", name, mod_id=parsed["mod_id"],
                             file_id=parsed["file_id"], url=url_dl, game_path=gp,
                             note="浏览器授权下载")

        _start_worker()
        return {"ok": True, "queued": True, "task": task.snapshot(), "parsed": parsed}

    def register_nxm(self) -> dict:
        return nxm.register()

    def unregister_nxm(self) -> dict:
        return nxm.unregister()

    # ---------- Mod 管理 ----------
    def _game(self) -> str:
        return config.load().get("game_path") or ""

    def _mods_root(self, gp: str = "") -> str:
        """当前激活实例的 Mods 目录；没建实例就是空（=游戏目录下的 Mods）。"""
        gp = gp or self._game()
        try:
            return instances.active_mods_root(gp) or ""
        except Exception:
            return ""

    def scan_mods(self) -> dict:
        gp = self._game()
        root = self._mods_root(gp)
        try:
            data = mods_mod.scan(gp, root)
            _cache_write(CACHE_MODS, {"ts": int(time.time()), "data": data})
            return {"ok": True, **data}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def mods_analyze(self, include_files: bool = False) -> dict:
        """依赖解析 + 冲突检测，独立于扫描再跑一遍（前端『体检』按钮）。"""
        gp = self._game()
        root = self._mods_root(gp)
        try:
            data = mods_mod.scan(gp, root, analyze_files=bool(include_files))
            return {"ok": True, "report": data.get("report") or analysis.analyze([]),
                    "total": data.get("total", 0)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def mods_cache(self) -> dict:
        return {"ok": True, "cache": _cache_read(CACHE_MODS)}

    def browse_cache(self) -> dict:
        return {"ok": True, "cache": _cache_read(CACHE_BROWSE)}

    def toggle_mod(self, folder: str, enabled: bool) -> dict:
        return mods_mod.set_enabled(self._game(), folder, bool(enabled), mods_root=self._mods_root())

    def delete_mod(self, folder: str, to_backup: bool = True) -> dict:
        return mods_mod.delete_mod(self._game(), folder, to_backup=bool(to_backup),
                                   mods_root=self._mods_root())

    def mods_batch(self, folders: list, action: str = "toggle", enabled: bool = False,
                   to_backup: bool = True) -> dict:
        """批量开关 / 批量删除。前端多选后一次调，避免 N 次往返。"""
        gp, root = self._game(), self._mods_root()
        done, failed = [], []
        for f in (folders or []):
            try:
                if action == "toggle":
                    r = mods_mod.set_enabled(gp, f, bool(enabled), mods_root=root)
                elif action == "delete":
                    r = mods_mod.delete_mod(gp, f, to_backup=bool(to_backup), mods_root=root)
                else:
                    r = {"ok": False, "error": f"不认识的批量操作 {action}"}
            except Exception as e:
                r = {"ok": False, "error": str(e)}
            (done if r.get("ok") else failed).append(
                {"folder": f, "error": r.get("error", "")} if not r.get("ok") else {"folder": f}
            )
        return {"ok": not failed, "done": done, "failed": failed,
                "count": len(done), "failed_count": len(failed)}

    def open_mods_folder(self) -> dict:
        gp = self._game()
        if not gp:
            return {"ok": False, "error": "未设置游戏路径"}
        root = self._mods_root(gp)
        d = Path(root) if root else gamepath.ensure_mods_dir(gp)
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return {"ok": mods_mod.open_folder(str(d)), "path": str(d)}

    def open_path(self, path: str) -> dict:
        return {"ok": mods_mod.open_folder(path), "path": path}

    def install_from_file(self) -> dict:
        win = _first_window()
        if not win:
            return {"ok": False, "error": "窗口未就绪"}
        res = win.create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=True, file_types=("Mod 压缩包 (*.zip)", "所有文件 (*.*)")
        )
        if not res:
            return {"ok": False, "cancelled": True }
        gp = self._game()
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        root = self._mods_root(gp)
        results = []
        for f in res:
            if str(f).lower().endswith(".zip"):
                with INSTALL_LOCK:
                    results.append(mods_mod.install_zip(gp, str(f), backup=True, mods_root=root))
            else:
                results.append({"ok": False, "error": f"{Path(f).name} 不是 zip 文件"})
        return {"ok": any(r.get("ok") for r in results), "results": results}

    def install_from_path(self, zip_path: str) -> dict:
        gp = self._game()
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        with INSTALL_LOCK:
            return mods_mod.install_zip(gp, zip_path, backup=True, mods_root=self._mods_root(gp))

    # ---------- 实例 ----------
    def inst_list(self) -> dict:
        return instances.list_instances(self._game())

    def inst_create(self, name: str, clone_from: str = "", note: str = "") -> dict:
        return instances.create(name, clone_from=clone_from, note=note, game_path=self._game())

    def inst_rename(self, inst_id: str, name: str) -> dict:
        return instances.rename(inst_id, name)

    def inst_note(self, inst_id: str, note: str) -> dict:
        return instances.set_note(inst_id, note)

    def inst_switch(self, inst_id: str) -> dict:
        res = instances.activate(inst_id)
        if res.get("ok"):
            _cache_write(CACHE_MODS, {"ts": int(time.time()), "data": {}})
        return res

    def inst_delete(self, inst_id: str, purge: bool = False) -> dict:
        return instances.remove(inst_id, purge=bool(purge))

    def inst_duplicate(self, inst_id: str, name: str = "") -> dict:
        return instances.duplicate(inst_id, name, game_path=self._game())

    def inst_launch(self, inst_id: str = "") -> dict:
        """用当前（或指定）实例的 Mods 启动游戏。"""
        items = (instances.list_instances(self._game()).get("instances") or [])
        target = inst_id or next((i["id"] for i in items if i.get("active")), "")
        return instances.launch(self._game(), target)

    # ---------- 整合包 ----------
    def modpack_export(self, name: str = "", include_files: bool = False,
                       include_disabled: bool = False) -> dict:
        win = _first_window()
        if not win:
            return {"ok": False, "error": "窗口未就绪"}
        res = win.create_file_dialog(
            webview.SAVE_DIALOG, save_filename=f"{name or '整合包'}.smmpack",
            file_types=("整合包 (*.smmpack;*.zip)", "所有文件 (*.*)"),
        )
        if not res:
            return {"ok": False, "cancelled": True}
        out = res if isinstance(res, str) else res[0]
        gp = self._game()
        if not gamepath.is_valid_game_dir(gp) and not self._mods_root(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        t = _new_task("modpack", f"导出 {name or Path(out).stem}", game_path=gp,
                      mods_root=self._mods_root(gp))
        t.status = "running"
        t.started = time.time()
        t.step = 3
        try:
            r = modpack.export_pack(
                gp, self._mods_root(gp), out, name=name, include_files=bool(include_files),
                include_disabled=bool(include_disabled),
            )
            t.result = r
            t.status, t.step = ("ok", 5) if r.get("ok") else ("error", 0)
            t.error = r.get("error", "")
        except Exception as e:
            t.status, t.error = "error", str(e)
        finally:
            t.finished = time.time()
        return {"ok": t.status == "ok", "task": t.snapshot(), **({"error": t.error} if t.error else {})}

    def modpack_pick(self) -> dict:
        win = _first_window()
        if not win:
            return {"ok": False, "error": "窗口未就绪"}
        res = win.create_file_dialog(
            webview.OPEN_DIALOG, file_types=("整合包 (*.smmpack;*.zip)", "所有文件 (*.*)")
        )
        if not res:
            return {"ok": False, "cancelled": True}
        path = res if isinstance(res, str) else res[0]
        return self.modpack_inspect(path)

    def modpack_inspect(self, zip_path: str) -> dict:
        gp = self._game()
        return modpack.inspect_pack(gp, self._mods_root(gp), zip_path)

    def modpack_import(self, zip_path: str, only_missing: bool = True) -> dict:
        gp = self._game()
        if not gamepath.is_valid_game_dir(gp) and not self._mods_root(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        t = _new_task("modpack", f"导入 {Path(zip_path).stem}", game_path=gp,
                      mods_root=self._mods_root(gp),
                      payload={"zip_path": zip_path, "only_missing": bool(only_missing)})
        _start_worker()
        return {"ok": True, "task": t.snapshot()}

    # ---------- CurseForge ----------
    def _cf_key(self) -> str:
        return (config.load().get("cf_api_key") or "")

    def cf_validate(self, api_key: str | None = None) -> dict:
        key = api_key if api_key is not None else self._cf_key()
        if not (key or "").strip():
            return {"ok": False, "error": "还没有填 CurseForge API Key", "need_key": True}
        res = curseforge.validate(key)
        if res.get("ok") and api_key:
            cfg = config.load()
            cfg["cf_api_key"] = key
            config.save(cfg)
        return res

    def cf_search(self, query: str = "", sort: str = "downloads", index: int = 0,
                  page_size: int = 20, category_id: int = 0) -> dict:
        key = self._cf_key()
        if not (key or "").strip():
            return {"ok": False, "error": "还没有填 CurseForge API Key", "need_key": True}
        try:
            return curseforge.search(query, key, index=index, page_size=page_size,
                                     sort=sort, category_id=category_id)
        except curseforge.CFError as e:
            return {"ok": False, "error": str(e)}

    def cf_categories(self) -> dict:
        key = self._cf_key()
        if not (key or "").strip():
            return {"ok": False, "error": "还没有填 CurseForge API Key", "need_key": True}
        try:
            return curseforge.categories(key)
        except curseforge.CFError as e:
            return {"ok": False, "error": str(e)}

    def cf_files(self, mod_id: int, index: int = 0, page_size: int = 30) -> dict:
        key = self._cf_key()
        if not (key or "").strip():
            return {"ok": False, "error": "还没有填 CurseForge API Key", "need_key": True}
        try:
            return curseforge.files(int(mod_id), key, index=index, page_size=page_size)
        except curseforge.CFError as e:
            return {"ok": False, "error": str(e)}

    def cf_install(self, mod_id: int, file_id: int = 0, name: str = "") -> dict:
        key = self._cf_key()
        if not (key or "").strip():
            return {"ok": False, "error": "还没有填 CurseForge API Key", "need_key": True}
        try:
            info = curseforge.download_url(int(mod_id), int(file_id or 0), key)
        except curseforge.CFError as e:
            return {"ok": False, "error": str(e)}
        if not info.get("ok"):
            return info
        gp = self._game()
        t = _new_task("cf", name or info.get("name") or f"CF {mod_id}", mod_id=int(mod_id),
                      file_id=int(file_id or 0), url=info.get("url") or "", game_path=gp,
                      mods_root=self._mods_root(gp),
                      note="CurseForge" + ("" if info.get("direct") else "（作者禁止第三方直链，走 CDN）"))
        _start_worker()
        return {"ok": True, "task": t.snapshot(), "url": info.get("url")}

    # ---------- 自更新 ----------
    def update_check(self) -> dict:
        cfg = config.load()
        repo = cfg.get("update_repo") or selfupdate.DEFAULT_REPO
        return selfupdate.check(repo, current=about.APP_VERSION)

    def update_download(self, url: str, name: str = "") -> dict:
        if not url:
            return {"ok": False, "error": "没有下载地址"}
        try:
            from urllib.parse import urlparse
            u = urlparse(str(url))
            if u.scheme != "https" or u.hostname != "github.com":
                return {"ok": False, "error": "更新包地址无效，请重新检查更新"}
        except Exception:
            return {"ok": False, "error": "更新包地址无效，请重新检查更新"}
        t = _new_task("selfupdate", name or "StardewModManager-update", url=url,
                      game_path=self._game())
        _start_worker()
        return {"ok": True, "task": t.snapshot()}

    def update_apply(self, installer_path: str = "") -> dict:
        """拉起安装包并退出自己。调用后主进程应该马上关。"""
        if not selfupdate.is_frozen():
            return {"ok": False, "error": "开发模式下不自我更新，去跑 build.ps1"}
        try:
            p = Path(installer_path or "").resolve()
            p.relative_to(DOWNLOAD_DIR.resolve())
        except Exception:
            return {"ok": False, "error": "更新包路径无效，请重新下载"}
        if not p.is_file() or p.suffix.lower() != ".exe":
            return {"ok": False, "error": "更新包不存在，可能没下载完"}
        res = selfupdate.schedule_apply(str(p))
        if res.get("ok"):
            # 让前端先收到返回结果并显示「即将关闭」，再把主进程腾出来给安装器
            threading.Timer(0.8, lambda: os._exit(0)).start()
        return res

    # ---------- 任务 ----------
    def task_status(self, task_id: str | None = None) -> dict:
        if task_id:
            with TASKS_LOCK:
                t = TASKS.get(task_id)
            return {"ok": True, "task": t.snapshot() if t else None}
        return {"ok": True, "tasks": _queue_snapshot()}

    def download_queue(self) -> dict:
        items = _queue_snapshot()
        counts = {"queued": 0, "running": 0, "waiting": 0, "ok": 0, "error": 0, "cancelled": 0}
        for t in items:
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        return {"ok": True, "tasks": items, "counts": counts}

    def cancel_task(self, task_id: str) -> dict:
        with TASKS_LOCK:
            t = TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "任务不存在"}
        if t.status in ("ok", "error", "cancelled"):
            return {"ok": True, "task": t.snapshot(), "message": "这条已经结束了"}
        t.cancelled = True
        _abort_stream(t)                     # 正在下载就立刻断流，不用等下一个分片
        if t.status in ("queued", "waiting"):
            t.status = "cancelled"
            t.finished = time.time()
            _purge_task_files(t)
            return {"ok": True, "task": t.snapshot(), "message": "已取消"}
        return {"ok": True, "cancelling": True, "task": t.snapshot(), "message": "正在取消…"}

    def retry_task(self, task_id: str) -> dict:
        with TASKS_LOCK:
            t = TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "任务不存在"}
        if not t.url:
            return {"ok": False, "error": "这个任务没有可重试的下载地址"}
        t.done = 0
        t.total = 0
        t.error = ""
        t.cancelled = False
        t.speed = 0
        t.started = 0
        t.finished = 0
        t.result = {}
        t.created = time.time()
        t.status = "queued"
        _start_worker()
        return {"ok": True, "task": t.snapshot()}

    def task_delete(self, task_id: str, delete_files: bool = False) -> dict:
        """删除一条下载记录；delete_files=True 时同时删掉它装进 Mods 的文件夹。"""
        with TASKS_LOCK:
            t = TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "记录不存在"}
        if t.status in ("queued", "running"):
            return {"ok": False, "error": "任务还在进行，先取消再删"}

        removed = []
        failed = []
        gp = t.game_path or (config.load().get("game_path") or "")
        if delete_files and t.installed and gamepath.is_valid_game_dir(gp):
            import shutil
            mods_root = Path(gp) / "Mods"
            for folder in t.installed:
                p = mods_root / folder
                if p.is_dir():
                    try:
                        shutil.rmtree(p)
                        removed.append(folder)
                    except Exception as e:
                        failed.append(f"{folder}: {e}")

        with TASKS_LOCK:
            TASKS.pop(task_id, None)

        msg = "已删除记录"
        if removed:
            msg += "，并删除了 %d 个文件夹" % len(removed)
        if failed:
            msg += "，%d 个删除失败" % len(failed)
        return {"ok": True, "message": msg, "removed": removed, "failed": failed}

    def task_preview_delete(self, task_id: str) -> dict:
        """确认框用：这条记录删掉会连带删什么。"""
        with TASKS_LOCK:
            t = TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "记录不存在"}
        gp = t.game_path or ""
        exists = []
        if t.installed and gamepath.is_valid_game_dir(gp):
            for folder in t.installed:
                if (Path(gp) / "Mods" / folder).is_dir():
                    exists.append(folder)
        return {
            "ok": True,
            "label": t.label,
            "status": t.status,
            "installed": t.installed or [],
            "existing_files": exists,
        }

    def clear_finished(self) -> dict:
        with TASKS_LOCK:
            kill = [k for k, v in TASKS.items() if v.status in ("ok", "error", "cancelled")]
            for k in kill:
                TASKS.pop(k, None)
        return {"ok": True, "removed": len(kill)}

    # ---------- SMAPI ----------
    def smapi_uninstall(self) -> dict:
        """卸载 SMAPI：只删它自己的文件，不动 Mods 里的模组。"""
        import shutil

        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "游戏路径无效"}
        root = Path(gp)

        targets = [
            "StardewModdingAPI.exe",
            "StardewModdingAPI.dll",
            "StardewModdingAPI.exe.config",
            "StardewModdingAPI.runtimeconfig.json",
            "StardewModdingAPI.deps.json",
            "StardewModdingAPI.xml",
            "StardewModdingAPI.pdb",
            "steam_appid.txt",
        ]
        removed, failed = [], []
        for name in targets:
            p = root / name
            if p.exists():
                try:
                    p.unlink()
                    removed.append(name)
                except Exception as e:
                    failed.append(f"{name}: {e}")

        d = root / "smapi-internal"
        if d.is_dir():
            try:
                shutil.rmtree(d)
                removed.append("smapi-internal/")
            except Exception as e:
                failed.append(f"smapi-internal: {e}")

        ver = smapi.local_version(gp)
        return {
            "ok": True,
            "removed": removed,
            "failed": failed,
            "still_installed": bool(ver.get("installed")),
            "message": "已卸载 SMAPI（Mods 里的模组保留）" if removed else "没找到 SMAPI 文件",
        }

    def smapi_status(self) -> dict:
        gp = config.load().get("game_path") or ""
        try:
            local = smapi.local_version(gp)
            res = {"ok": True, **smapi.status(gp)}
            res["path"] = local.get("path", "")
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------- 关于 / 免责声明 ----------
    def about_info(self) -> dict:
        cfg = config.load()
        return {
            "ok": True,
            "name": about.APP_NAME_ZH,
            "version": about.APP_VERSION,
            "build": about.BUILD_DATE,
            "developer": about.DEVELOPER,
            "homepage": about.HOMEPAGE,
            "disclaimer": [{"title": t, "body": b} for t, b in about.DISCLAIMER],
            "disclaimer_en": [{"title": t, "body": b} for t, b in about.DISCLAIMER_EN],
            "guide_zh": [{"title": t, "body": list(b)} for t, b in about.GUIDE_ZH],
            "guide_en": [{"title": t, "body": list(b)} for t, b in about.GUIDE_EN],
            "acked": cfg.get("disclaimer_ack") or "",
        }

    def open_guide(self) -> dict:
        """使用说明已内置到「关于」的玻璃弹窗里，不再依赖外部文件。"""
        return {"ok": True, "embedded": True,
                "guide_zh": [{"title": t, "body": list(b)} for t, b in about.GUIDE_ZH],
                "guide_en": [{"title": t, "body": list(b)} for t, b in about.GUIDE_EN]}

    def ack_disclaimer(self) -> dict:
        cfg = config.load()
        cfg["disclaimer_ack"] = about.APP_VERSION
        config.save(cfg)
        return {"ok": True, "acked": about.APP_VERSION}

    def open_url(self, url: str) -> dict:
        import webbrowser

        try:
            webbrowser.open(url)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}


# ============================ 单实例 ============================
MUTEX_NAME = "Global\\StardewModManager_SingleInstance"


def _acquire_single_instance() -> bool:
    global _MUTEX
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        _MUTEX = kernel32.CreateMutexW(None, wintypes.BOOL(True), MUTEX_NAME)
        err = kernel32.GetLastError()
        return err != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


_MUTEX = None


def _push_nxm(url: str) -> None:
    config.ensure_dir()
    try:
        with open(NXM_QUEUE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url, "at": time.time()}) + "\n")
    except Exception:
        pass


def _pop_nxm() -> list[str]:
    if not NXM_QUEUE.exists():
        return []
    out: list[str] = []
    try:
        lines = NXM_QUEUE.read_text(encoding="utf-8").splitlines()
        for ln in lines:
            try:
                out.append(json.loads(ln)["url"])
            except Exception:
                pass
        NXM_QUEUE.unlink(missing_ok=True)
    except Exception:
        pass
    return out


# ============================ 启动 ============================
def _purge_webview_cache() -> None:
    """WebView2 会把 index.html/app.js 存进磁盘缓存，pywebview 的内置 http 服务又不发 cache 头，
    升级后仍可能加载旧前端。启动时清掉这三处缓存，保证每次都用当前文件。"""
    root = config.DATA_DIR / "webview"
    if not root.exists():
        return
    for name in ("Cache", "Code Cache", "GPUCache"):
        for p in root.rglob(name):
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)


# ── 自检（--selftest）────────────────────────────────────────────────────
# 打包后最常见的事故是「窗口能开、但前端某个 JS 报错导致按钮全死」，而 pywebview
# 不会把页面里的异常打到 stderr。这个模式在窗口起来之后跑一组探针，把 DOM、
# 桥接、视图切换的实测结果打到 stdout，发版前可以一次性核对。

SELFTEST_PROBE = r"""
(function(){
  function n(s){ return document.querySelectorAll(s).length }
  var api = (window.pywebview && window.pywebview.api) || null;
  function t(m){ return api && typeof api[m] === 'function' ? 'ok' : 'missing' }
  var want = ['v2-instances','v2-packs','v2-health','browse-src','set-cf-key'];
  var miss = [];
  for (var i = 0; i < want.length; i++) {
    if (!document.getElementById(want[i])) miss.push(want[i]);
  }
  return JSON.stringify({
    title: document.title,
    switchView: typeof window.switchView,
    v2: window.__SMM_V2__ || 'not-loaded',
    bridge: api ? 'ok' : 'missing',
    api: {inst_list: t('inst_list'), nexus_browse: t('nexus_browse'),
          cf_search: t('cf_search'), update_check: t('update_check')},
    navs: n('.nav-item'),
    views: n('.view'),
    v2navs: n('.nav-item[data-v2]'),
    missing_containers: miss,
    setCards: n('#view-settings .set-card'),
    setSecs: n('#view-settings .set-sec'),
    setHead: n('#view-settings .set-h')
  })
})()
"""

SELFTEST_SWITCH = r"""
(function(){
  var out = {}, names = ['instances','packs','health','browse'], ttl = document.getElementById('view-title');
  for (var i = 0; i < names.length; i++) {
    var nm = names[i];
    try { switchView(nm); } catch (e) { out[nm] = 'throw: ' + e; continue }
    var el = document.getElementById('view-' + nm);
    out[nm] = (el && el.classList.contains('active'))
      ? ('active:' + (ttl ? ttl.textContent : '?'))
      : 'not-active';
  }
  try { switchView('mods') } catch (e) {}
  return JSON.stringify(out)
})()
"""

SELFTEST_ASYNC = r"""
window.__smmSelftest = 'pending';
(function(){
  try {
    window.pywebview.api.inst_list().then(function(r){
      window.__smmSelftest = JSON.stringify({ok: !!(r && r.ok), count: ((r && r.instances) || []).length});
    }).catch(function(e){ window.__smmSelftest = 'ERR ' + e });
  } catch (e) { window.__smmSelftest = 'THROW ' + e }
})()
"""

# 视图打开后容器里到底有没有东西：长度 0 说明异步渲染挂了（接口报错 / 空数据）
# -1 说明容器本身不存在。这一项比 probe 更能抓到「UI 白屏」。
SELFTEST_RENDER = r"""
window.__smmRender = 'pending';
(function(){
  function len(id){ var e = document.getElementById(id); return e ? e.innerHTML.length : -1 }
  function wait(ms){ return new Promise(function(r){ setTimeout(r, ms) }) }
  (async function(){
    try {
      var out = {};
      switchView('health');    await wait(1600); out.health = len('v2-health');
      switchView('instances'); await wait(1300); out.instances = len('v2-instances');
      switchView('packs');     await wait(700);  out.packs = len('v2-packs');
      switchView('browse');    await wait(500);
      var srcTabs = document.querySelectorAll('#browse-src .src-tab').length;
      var ttl0 = document.getElementById('view-title');
      out.browseSrc = srcTabs + '|' + (ttl0 ? ttl0.textContent : '?');
      out.browseNexus = len('nexus-grid') + '|' + len('cat-bar');
      try { switchBrowseSrc('curseforge'); } catch (e) { out.switchCF = 'throw:' + e }
      await wait(900);
      var act = document.querySelector('#browse-src .src-tab.active');
      var et = document.getElementById('nexus-empty-title');
      out.switchCF = (act ? act.dataset.src : 'none') + '|' + (et ? et.textContent : '?');
      out.cfCats = len('cat-bar');
      try { switchBrowseSrc('nexus'); } catch (e) {}
      await wait(400);
      window.__smmRender = JSON.stringify(out);
    } catch (e) { window.__smmRender = 'ERR ' + e }
  })();
})()
"""


def _run_selftest(win) -> None:
    """窗口起来后跑探针，打印结果并退出。任何一项 ERROR 都说明前端没跑通。

    打包成 --windowed 之后 stdout 是空句柄，所以同一份结果还要落一份到
    DATA_DIR/selftest.log，发版验证时读那个文件。
    """
    last = None
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        print(line, flush=True)

    def js(expr: str, tries: int = 1) -> str:
        nonlocal last
        for _ in range(tries):
            try:
                return str(win.evaluate_js(expr))
            except Exception as e:  # noqa: BLE001 - 探针失败也要打印出来
                last = e
                time.sleep(0.6)
        return "ERROR %r" % (last,)

    try:
        time.sleep(3.0)  # 等 i18n.js / app.js / v2.js 三个脚本和首屏渲染
        say("[selftest] probe  " + js(SELFTEST_PROBE))
        say("[selftest] switch " + js(SELFTEST_SWITCH))
        js(SELFTEST_ASYNC)
        time.sleep(1.5)
        say("[selftest] bridge " + js("window.__smmSelftest", tries=4))
        js(SELFTEST_RENDER)
        time.sleep(6.0)
        say("[selftest] render " + js("window.__smmRender", tries=5))
        say("[selftest] version " + str(getattr(__import__("backend.about", fromlist=["x"]), "APP_VERSION", "?")))
        say("[selftest] done")
    except Exception as e:  # noqa: BLE001
        say("[selftest] fatal %r" % (e,))
    finally:
        try:
            (config.DATA_DIR / "selftest.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    try:
        win.destroy()
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.4)
    os._exit(0)


def main() -> None:
    selftest = "--selftest" in sys.argv
    arg_nxm = ""
    for a in sys.argv[1:]:
        if a.lower().startswith("nxm://"):
            arg_nxm = a
            break

    if not selftest and not _acquire_single_instance():
        # 已有实例在跑，把链接塞进队列让它取
        if arg_nxm:
            _push_nxm(arg_nxm)
        sys.exit(0)

    if arg_nxm:
        _push_nxm(arg_nxm)

    cfg = config.load()
    api = Api()
    _purge_webview_cache()
    win = webview.create_window(
        APP_TITLE,
        str(WEB_DIR / "index.html"),
        js_api=api,
        width=int(cfg.get("window", {}).get("width", 1280)),
        height=int(cfg.get("window", {}).get("height", 820)),
        min_size=(1080, 700),
        background_color="#12100e",
        text_select=True,
    )
    # 注意：不要把 win 存到 api 上（见 _first_window 的说明）

    # nxm 队列轮询线程
    def watch_nxm() -> None:
        while True:
            time.sleep(2.0)
            urls = _pop_nxm()
            for u in urls:
                try:
                    if win and not win.events.closed:
                        win.evaluate_js(
                            "window.__smmOnNxm && window.__smmOnNxm(%s)" % json.dumps(u)
                        )
                except Exception:
                    pass

    threading.Thread(target=watch_nxm, daemon=True).start()

    if selftest:
        webview.start(
            lambda: _run_selftest(win),
            debug=False,
            private_mode=True,
            storage_path=str(config.DATA_DIR / "webview"),
        )
    else:
        webview.start(debug=False, private_mode=False, storage_path=str(config.DATA_DIR / "webview"))


if __name__ == "__main__":
    main()
