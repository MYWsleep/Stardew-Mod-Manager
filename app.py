"""Stardew Mod Manager —— 星露谷物语 Mod 管理器

启动：python app.py
处理 nxm 链接：python app.py "nxm://stardewvalley/mods/123/files/456?key=..&expires=.."
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from collections import OrderedDict
from pathlib import Path

import requests
import webview

from backend import about, atomic, config, gamepath, mods as mods_mod, nexus, nxm, smapi, translate as translate_mod, updates as updates_mod, weblogin
from backend import analysis, curseforge, download as download_mod, instances, modpack, selfupdate

APP_TITLE = "星露谷物语 Mod 管理器"


def _debug_log(msg: str) -> None:
    """诊断日志（L9）：以前静默吞掉的失败写到这里，方便排查。"""
    try:
        config.ensure_dir()
        with open(config.DATA_DIR / "debug.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [app] {msg}\n")
    except Exception:
        pass


if getattr(sys, "frozen", False):
    BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
# 下载缓存放在程序目录旁，用户能直接看到下载的 zip
DOWNLOAD_DIR = Path(os.environ.get("SMM_DOWNLOAD_DIR") or (config.DATA_DIR / "downloads"))
try:
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
except Exception as e:
    _debug_log(f"创建下载目录失败：{type(e).__name__}: {e}")


def _sweep_parts() -> None:
    """启动清理下载残留：无元数据的孤儿 .part 和过期残留删掉，
    有元数据未过期的保留，等同名任务重试时续传。"""
    try:
        download_mod.sweep(DOWNLOAD_DIR)
    except Exception as e:
        _debug_log(f"清理下载残留失败：{type(e).__name__}: {e}")
NXM_QUEUE = config.DATA_DIR / "nxm_queue.jsonl"
CACHE_MODS = config.DATA_DIR / "cache_mods.json"
CACHE_BROWSE = config.DATA_DIR / "cache_browse.json"
# manifest 解析规则变化（大小写不敏感）后，旧版缓存里的 UID/告警是错的；带版本号让旧缓存自动失效。
CACHE_MODS_SCHEMA = 2


def _cache_read(path: Path) -> dict:
    try:
        raw = atomic.read_json(path, None)
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _cache_write(path: Path, data: dict) -> bool:
    """原子写缓存（L5），失败记日志不静默（L9）。"""
    try:
        atomic.write_json(path, data)
        return True
    except Exception as e:
        _debug_log(f"写缓存失败 {path.name}：{type(e).__name__}: {e}")
        return False

def _mods_cache_read(path: Path) -> dict:
    raw = _cache_read(path)
    return raw if raw.get("v") == CACHE_MODS_SCHEMA else {}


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
        self.id = uuid.uuid4().hex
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
            "mods_root": self.mods_root,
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
TASKS_LOCK = threading.RLock()   # 可重入：cancel_task 等要在锁内取快照/清理
WORKER_LOCK = threading.Lock()
WORKER_BUSY = False
MAX_KEEP = 60


def _new_task(kind: str, label: str, **kw) -> Task:
    """建任务并入队。id 用 uuid（L12）；同 (kind, mod_id, file_id) 的进行中任务复用（M6）。"""
    with TASKS_LOCK:
        mod_id = int(kw.get("mod_id") or 0)
        file_id = int(kw.get("file_id") or 0)
        if kind != "nxm_wait" and (mod_id or file_id):
            for t in TASKS.values():
                if (t.kind == kind and t.mod_id == mod_id and t.file_id == file_id
                        and t.status in ("queued", "running")):
                    return t
        t = Task(kind, label, **kw)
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
WORKER_THREADS = 0          # 累计启动过的 worker 线程数（只增，用来给线程命名）
_WORKERS_ALIVE = 0          # 当前存活的 worker 线程数，受 WORKER_LOCK 保护
INSTALL_LOCK = threading.RLock()   # 解压/写 Mods 目录、实例/设置等写操作共用一把可重入锁


def _start_worker() -> None:
    """按需补足下载线程（L11：存活计数、起线程都在 WORKER_LOCK 内完成）。"""
    global WORKER_THREADS, _WORKERS_ALIVE, WORKER_BUSY
    with WORKER_LOCK:
        need = MAX_WORKERS - _WORKERS_ALIVE
        for _ in range(max(0, need)):
            WORKER_THREADS += 1
            _WORKERS_ALIVE += 1
            WORKER_BUSY = True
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
    global WORKER_BUSY, _WORKERS_ALIVE
    try:
        while True:
            task = _take_queued()
            if task is None:
                with WORKER_LOCK:
                    # 拿 WORKER_LOCK 后再确认一次队列：防止刚好在两步之间入队的新任务没人接
                    with TASKS_LOCK:
                        pending = any(t.status == "queued" for t in TASKS.values())
                    if not pending:
                        _WORKERS_ALIVE = max(0, _WORKERS_ALIVE - 1)
                        WORKER_BUSY = _WORKERS_ALIVE > 0
                        return
                continue
            try:
                _run_task(task)
            except Exception:
                traceback.print_exc()
                task.status = "error"
                task.error = task.error or "任务异常中断"
                task.finished = time.time()
    except BaseException:
        with WORKER_LOCK:
            _WORKERS_ALIVE = max(0, _WORKERS_ALIVE - 1)
            WORKER_BUSY = _WORKERS_ALIVE > 0
        raise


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
        # 整合包下载的 Mod 按清单启停：enabled=False 落 Mods.disabled；
        # follow_state=True 时已有同 UniqueID 的模组也迁到清单要求的一侧。
        install_enabled = bool(task.payload.get("enabled", True))
        follow_state = bool(task.payload.get("follow_state", False))
        res = mods_mod.install_zip(task.game_path, str(dest), backup=True, mods_root=root,
                                   source_meta=source_meta, enabled=install_enabled,
                                   follow_root=follow_state)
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


def _queue_nexus_pending(task: Task, root: str, note: str, name: str, nexus_id: int,
                        file_id: int = 0, enabled: bool = True, follow_state: bool = False) -> bool:
    """把一个 Nexus 待下载项排进队列：建 nxm_wait 任务，后台线程走浏览器授权取回真实下载地址（H1）。"""
    if nexus_id <= 0:
        return False
    t2 = _new_task(
        "nxm_wait", name or f"mod {nexus_id}", mod_id=nexus_id, file_id=int(file_id or 0),
        game_path=task.game_path, mods_root=root, note=note,
        payload={"enabled": bool(enabled), "follow_state": bool(follow_state)},
    )
    with TASKS_LOCK:
        t2.status = "waiting"
    threading.Thread(
        target=_authorize_nexus, args=(t2, nexus_id, name, int(file_id or 0), "", 90.0),
        name="smm-nxm-auth", daemon=True,
    ).start()
    return True


def _run_modpack(task: Task) -> None:
    """导入整合包。带文件的直接解；纯清单的排队下载；CF 失败回退 Nexus。"""
    zip_path = str(task.payload.get("zip_path") or "")
    if not zip_path:
        task.status = "error"
        task.error = "整合包路径为空"
        return
    root = task.mods_root or instances.active_mods_root(task.game_path)
    task.set_sub(0, done=0, label="读取整合包")
    with INSTALL_LOCK:
        res = modpack.import_pack(
            task.game_path, root, zip_path,
            only_missing=bool(task.payload.get("only_missing", True)),
            include_disabled=bool(task.payload.get("include_disabled", True)),
            progress=lambda done, total, label: task.set_sub(total, done=done, label=label),
            is_cancelled=lambda: task.cancelled,
        )
    task.result = res
    if task.cancelled or res.get("status") == "cancelled":
        task.status = "cancelled"
        return
    state = str(res.get("status") or ("ok" if res.get("ok") else "error"))
    if state == "error":
        task.status = "error"
        task.error = res.get("error") or next(iter(res.get("errors") or []), "") or "导入失败"
        return
    task.installed = [i.get("folder") for i in (res.get("installed") or []) if i.get("folder")]
    pending = res.get("pending") or []
    errors = res.setdefault("errors", [])
    note = f"来自整合包 {res.get('meta', {}).get('name', '')}"
    queued = 0
    for p in pending:
        if task.cancelled:
            break
        name = str(p.get("name") or p.get("folder") or "?")
        # 审计 #2/#10：纯清单导入后排队的下载任务必须携带清单里的启用状态，
        # 安装时按清单落到 Mods 或 Mods.disabled，不能一律装进 Mods。
        pend_enabled = bool(p.get("enabled", True))
        pend_follow = True
        src = str(p.get("source") or "").strip().lower()
        cf_id = int(p.get("cf_id") or 0)
        nx_id = int(p.get("nexus_id") or 0)
        if src == "curseforge" and cf_id > 0:
            key = str(config.load().get("cf_api_key") or "").strip()
            info = None
            cf_err = ""
            if not key:
                cf_err = "来自 CurseForge，需要先在设置里填 CF API Key 才能自动下载"
            else:
                try:
                    info = curseforge.download_url(cf_id, int(p.get("cf_file_id") or 0), key)
                except curseforge.CFError as e:
                    cf_err = str(e)
                except Exception as e:
                    cf_err = f"{type(e).__name__}: {e}"
                if info is not None and not info.get("ok"):
                    cf_err = str(info.get("error") or "拿不到下载地址")
            if info and info.get("ok") and info.get("url"):
                fid = int(info.get("id") or p.get("cf_file_id") or 0)   # M23：登记实际下载的 file id
                _new_task(
                    "cf", name, mod_id=cf_id, file_id=fid, url=str(info.get("url") or ""),
                    game_path=task.game_path, mods_root=root, note=note,
                    payload={"version": str(info.get("version") or p.get("version") or ""),
                             "enabled": pend_enabled, "follow_state": pend_follow},
                )
                queued += 1
                continue
            # CF 失败：有 Nexus ID 就回退 Nexus（M22）
            if nx_id > 0:
                if _queue_nexus_pending(task, root, note + "（CurseForge 失败，回退 Nexus 授权下载）", name, nx_id,
                                         enabled=pend_enabled, follow_state=pend_follow):
                    queued += 1
                continue
            errors.append(f"{name}：{cf_err or '拿不到下载地址'}")
            continue
        if nx_id > 0:
            if _queue_nexus_pending(task, root, note + "（浏览器授权下载）", name, nx_id,
                                     int(p.get("file_id") or 0), enabled=pend_enabled,
                                     follow_state=pend_follow):
                queued += 1
            continue
        if cf_id > 0:
            # 来源不是 curseforge 但有 CF ID：同样走 CF 下载
            key = str(config.load().get("cf_api_key") or "").strip()
            info = None
            if key:
                try:
                    info = curseforge.download_url(cf_id, int(p.get("cf_file_id") or 0), key)
                except Exception as e:
                    info = None
            if info and info.get("ok") and info.get("url"):
                _new_task(
                    "cf", name, mod_id=cf_id, file_id=int(info.get("id") or p.get("cf_file_id") or 0),
                    url=str(info.get("url") or ""), game_path=task.game_path, mods_root=root, note=note,
                    payload={"version": str(info.get("version") or p.get("version") or ""),
                             "enabled": pend_enabled, "follow_state": pend_follow},
                )
                queued += 1
            else:
                errors.append(f"{name}：来自 CurseForge，需要先在设置里填 CF API Key 才能自动下载")
            continue
        errors.append(f"{name}：缺少 Nexus/CurseForge ID，无法自动下载")
    if queued:
        _start_worker()
    if task.cancelled:
        task.status = "cancelled"
        return
    if state == "ok" and errors:
        state = "partial"
    res["status"] = state
    res["ok"] = state == "ok"
    task.error = "；".join(str(e) for e in errors)[:500] if state == "partial" else ""
    task.step = 5
    task.status = "ok"


def _run_selfupdate(task: Task) -> None:
    """下载更新包，不安装——装由用户点『重启并更新』触发。"""
    fname = _safe_name(task.label) or "StardewModManager-setup.exe"
    if not fname.lower().endswith(".exe"):
        fname += ".exe"
    dest = _task_dest(task, fname)
    dest = _download(
        task.url, dest, task,
        expected_size=int(task.payload.get("expected_size") or 0),
        expected_sha256=str(task.payload.get("sha256") or ""),
    )
    if task.cancelled:
        task.status = "cancelled"
        return
    # M8：至少校验 MZ 头，下载被截断或被换成网页/压缩包时不当作安装包
    try:
        with open(dest, "rb") as fh:
            head = fh.read(2)
    except OSError:
        head = b""
    if head != b"MZ":
        try:
            Path(dest).unlink(missing_ok=True)
        except OSError:
            pass
        task.src = ""
        task.status = "error"
        task.error = "更新包不是有效的 Windows 安装器"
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
    规范化 URL 身份（含 host，去掉签名参数）的哈希（L22/M6）。
    """
    if task.mod_id:
        key = f"{task.kind}_{task.mod_id}_{task.file_id}"
    else:
        ident = download_mod.url_identity(task.url or "")
        key = f"{task.kind}_{hashlib.sha1(ident.encode('utf-8')).hexdigest()[:16]}"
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


def _download(url: str, dest: Path, task: Task, *, expected_size: int = 0,
              expected_sha256: str = "") -> Path:
    """下载到 dest。固定 Accept-Encoding: identity（M7），只给 Nexus 域名带 Referer/Origin（L22），
    把期望大小与 SHA-256 传给统一下载器做校验（M8）。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "identity",
    }
    try:
        host = (urllib.parse.urlparse(str(url)).hostname or "").lower()
    except Exception:
        host = ""
    if host.endswith("nexusmods.com") or host.endswith("nexus-cdn.com"):
        headers["Referer"] = "https://www.nexusmods.com/"
        headers["Origin"] = "https://www.nexusmods.com"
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
            is_cancelled=lambda: task.cancelled, on_response=_on_response,
            expected_size=int(expected_size or 0) or None,
            expected_sha256=str(expected_sha256 or "").strip().lower() or None)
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


def _authorize_nexus(task: Task, mod_id: int, label: str = "", file_id: int = 0,
                     file_name: str = "", timeout: float = 90.0) -> dict:
    """走内置浏览器取回 Nexus 下载地址，并把任务转成 queued（H1）。

    install_via_browser 与整合包的 Nexus 待下载项共用这一条链路。
    所有 task 状态变更都在 TASKS_LOCK 内；失败时 task.status='error' 并写明原因。
    """
    mid = int(mod_id)
    label = label or f"mod {mid}"

    def _fail(msg: str, **extra) -> dict:
        with TASKS_LOCK:
            task.status = "error"
            task.error = msg
            snap = task.snapshot()
        return {"ok": False, "error": msg, "task": snap, **extra}

    with TASKS_LOCK:
        if task.cancelled:
            task.status = "cancelled"
            task.finished = time.time()
            return {"ok": False, "cancelled": True, "error": "已取消", "task": task.snapshot()}
        task.step = 1
    r = weblogin.BROWSER.navigate(
        f"https://www.nexusmods.com/{nexus.GAME}/mods/{mid}?tab=files", hidden=True)
    if not r.get("ok"):
        return _fail(r.get("error") or "打开页面失败")
    with TASKS_LOCK:
        if task.cancelled:
            task.status = "cancelled"
            task.finished = time.time()
            return {"ok": False, "cancelled": True, "error": "已取消", "task": task.snapshot()}
        task.step = 2
        task.note = "正在获取下载授权"
    p = weblogin.BROWSER.fetch_nxm(file_name or "", timeout=timeout)
    if task.cancelled:
        with TASKS_LOCK:
            task.status = "cancelled"
            task.finished = time.time()
            return {"ok": False, "cancelled": True, "error": "已取消", "task": task.snapshot()}
    if not p.get("ok"):
        msg = p.get("error") or "没取到授权链接"
        if p.get("cf"):
            try:
                weblogin.BROWSER.show()
            except Exception as e:
                _debug_log(f"显示 Nexus 窗口失败：{type(e).__name__}: {e}")
        return _fail(msg, need_verify=bool(p.get("cf")), title=p.get("title", ""))
    nxm_url = p.get("nxm") or ""
    parsed = nexus.NexusClient.parse_nxm(nxm_url)
    if not parsed:
        return _fail("授权链接格式异常")
    with TASKS_LOCK:
        task.note = "换取下载地址"
    try:
        key = config.load().get("nexus_api_key", "") or ""
        real = nexus.NexusClient(key).nxm_download_links(parsed)
    except nexus.NexusError as e:
        return _fail(str(e))
    url = (real[0].get("URI") or real[0].get("uri") or "") if real else ""
    if not url:
        return _fail("Nexus 没返回下载地址")
    name = _name_from_url(url, label)
    with TASKS_LOCK:
        if task.cancelled:
            task.status = "cancelled"
            task.finished = time.time()
            return {"ok": False, "cancelled": True, "error": "已取消", "task": task.snapshot()}
        task.url = url
        task.label = name
        task.file_id = int(parsed.get("file_id") or 0)
        task.kind = "nxm"
        task.note = "内置浏览器抓取"
        task.cancelled = False
        task.done = 0
        task.total = 0
        task.step = 3
        task.status = "queued"
        snap = task.snapshot()
    _start_worker()
    return {
        "ok": True, "queued": True, "task": snap,
        "cf_waited": p.get("cf_waited", 0),
        "total_files": p.get("total_files", 0),
    }


# ============================ JS API ============================
def _first_window():
    """取当前窗口。不要把它存成 Api 的属性：pywebview 会遍历 js_api 实例的属性做
    introspection，而 Window 对象带循环引用，会导致 maximum recursion depth exceeded。"""
    try:
        return webview.windows[0] if webview.windows else None
    except Exception:
        return None


def _cfg_set(key: str, value) -> dict:
    """事务式改一个配置项（锁内读-改-写，M10）。值没变就不写盘。"""
    def _fn(cfg: dict):
        if cfg.get(key) == value:
            return False
        cfg[key] = value
        return True

    return config.update(_fn)


def _task_mod_roots(t: Task) -> list[Path]:
    """任务装的 Mod 可能落在的目录：它自己的 mods_root（缺省回退游戏目录）下的 Mods 与 Mods.disabled。"""
    gp = t.game_path or (config.load().get("game_path") or "")
    root = t.mods_root or ""
    if not root and not gamepath.is_valid_game_dir(gp):
        return []
    try:
        rr = mods_mod.roots(gp, root)
        return [rr["mods"], rr["disabled"]]
    except Exception:
        return []


def _task_uses_instance(t: Task, inst_id: str) -> bool:
    """任务是否正在使用某个实例（M30：删实例前检查）。"""
    if not t.mods_root:
        return False
    try:
        mr = os.path.normcase(os.path.abspath(t.mods_root))
    except Exception:
        return False
    try:
        item = instances.get(inst_id)
    except Exception:
        item = None
    if item:
        mp = str(item.get("mods_path") or "")
        if mp:
            try:
                if os.path.normcase(os.path.abspath(mp)) == mr:
                    return True
            except Exception:
                pass
    try:
        d = os.path.normcase(os.path.abspath(str(instances.dir_of(inst_id))))
    except Exception:
        return False
    return mr == d or mr.startswith(d + os.sep)


class Api:
    def __init__(self):
        self._cfg = config.load()
        _sweep_parts()

    # ---------- 基础 ----------
    def get_state(self) -> dict:
        detect = gamepath.detect()

        def _apply(cfg: dict):
            gp0 = cfg.get("game_path") or ""
            if not gamepath.is_valid_game_dir(gp0) and detect["found"]:
                cfg["game_path"] = detect["primary"]
                return True
            return False

        self._cfg = config.update(_apply)
        cfg = self._cfg
        gp = cfg.get("game_path") or ""
        return {
            "config": {
                "game_path": gp,
                "has_api_key": bool(cfg.get("nexus_api_key")),
                "has_cf_key": bool(cfg.get("cf_api_key")),
                "update_repo": cfg.get("update_repo", ""),
                "auto_backup": bool(cfg.get("auto_backup", True)),
                "confirm_delete": bool(cfg.get("confirm_delete", True)),
                "theme": cfg.get("theme", "dark"),
                "lang": cfg.get("lang", "zh-CN"),
                "view_mode": cfg.get("view_mode", "grid"),
            },
            "mods_cache": _mods_cache_read(CACHE_MODS),
            "browse_cache": _cache_read(CACHE_BROWSE),
            "detect": detect,
            "game_valid": gamepath.is_valid_game_dir(gp),
            "smapi": smapi.local_version(gp) if gp else {"installed": False, "version": ""},
            "nxm_registered": nxm.is_registered(),
            "app_version": about.APP_VERSION,
            "instances": instances.list_instances(gp) if gp else {"ok": True, "instances": []},
            # H9：config.json 损坏时已备份为 .broken 并回默认，把提示带给前端
            "config_warning": getattr(config, "LAST_WARNING", "") or "",
            "config_backup": str(getattr(config, "LAST_BACKUP", "") or ""),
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
        self._cfg = _cfg_set("game_path", path)
        return {"ok": True, "path": path}

    def set_game_path(self, path: str) -> dict:
        if not isinstance(path, str) or not gamepath.is_valid_game_dir(path):
            return {"ok": False, "error": "这个目录里没有 Stardew Valley.exe"}
        self._cfg = _cfg_set("game_path", path)
        return {"ok": True, "path": path}

    def save_settings(self, patch: dict) -> dict:
        """保存设置（M10：走 config.update 锁内读改写；L22：game_path 必须有效；密钥只收字符串）。"""
        patch = dict(patch) if isinstance(patch, dict) else {}
        allowed = ("game_path", "nexus_api_key", "cf_api_key", "update_repo", "theme",
                   "auto_backup", "confirm_delete", "lang", "view_mode")
        if "game_path" in patch:
            gv = patch.get("game_path")
            if gv is None:
                gv = ""
            if not isinstance(gv, str):
                return {"ok": False, "error": "游戏目录无效"}
            gv = gv.strip()
            if gv and not gamepath.is_valid_game_dir(gv):
                return {"ok": False, "error": "这个目录里没有 Stardew Valley.exe"}
            patch["game_path"] = gv

        # M11：用户显式提交空 Key = 主动清除；必须走 clear_secret，
        # 否则“解不开的旧密文”会在下一次保存时原样写回（复活）。
        for _sk in ("nexus_api_key", "cf_api_key"):
            if _sk in patch:
                _sv = patch.get(_sk)
                _sv = _sv.strip() if isinstance(_sv, str) else ""
                patch[_sk] = _sv
                if _sv == "":
                    config.clear_secret(_sk)

        def _apply(cfg: dict):
            changed = False
            for k in allowed:
                if k not in patch:
                    continue
                v = patch.get(k)
                if k in ("nexus_api_key", "cf_api_key"):
                    v = v.strip() if isinstance(v, str) else ""
                elif k == "update_repo":
                    v = v.strip() if isinstance(v, str) else ""
                elif k in ("auto_backup", "confirm_delete"):
                    v = bool(v)
                elif k in ("theme", "lang", "view_mode"):
                    v = v if isinstance(v, str) and v else cfg.get(k)
                if cfg.get(k) != v:
                    cfg[k] = v
                    changed = True
            return changed

        self._cfg = config.update(_apply)
        return {"ok": True}

    def clear_api_key(self, which: str = "") -> dict:
        """M11：显式清除已保存的 API Key（含解不开的旧密文），不留复活后门。"""
        w = str(which or "").strip().lower()
        key = {"nexus": "nexus_api_key", "curseforge": "cf_api_key", "cf": "cf_api_key"}.get(w)
        if not key:
            return {"ok": False, "error": "未知的 API Key 类型"}
        try:
            self._cfg = config.clear_secret(key)
            return {"ok": True, "key": key}
        except Exception as e:
            return {"ok": False, "error": str(e)}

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
                self._cfg = _cfg_set("nexus_api_key", key.strip())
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
            root = self._mods_root(gp)   # M30：跟随当前激活实例
            data = mods_mod.scan(gp, root)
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
        try:
            root = self._mods_root(gp)   # M30：跟随当前激活实例
            data = mods_mod.scan(gp, root)
        except Exception as e:
            return {"ok": False, "error": str(e)}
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
                                       str(info.get("file_name") or ""), mods_root=root)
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
                            file_name: str = "", timeout: float = 90.0,
                            mods_root: str | None = None) -> dict:
        """一体化：开窗 → 打开 mod 页 → 等 CF → 取 nxm → 换地址 → 入队。"""
        gp = config.load().get("game_path") or ""
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}

        mid = int(mod_id)
        label = mod_name or f"mod {mid}"
        root = self._mods_root(gp) if mods_root is None else mods_root

        # 建占位任务，让下载页立刻有反馈；mods_root 随任务保存（M30）
        task = _new_task(
            "nxm_wait", label, mod_id=mid, file_id=int(file_id or 0), game_path=gp,
            mods_root=root, note="正在打开 Nexus 页面（首次需过人机验证）",
        )
        with TASKS_LOCK:
            task.status = "waiting"
        return _authorize_nexus(task, mid, label, int(file_id or 0), file_name or "", timeout)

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
        waiter = None
        with TASKS_LOCK:
            waiter = next(
                (t for t in TASKS.values()
                 if t.kind == "nxm_wait" and t.status == "waiting"
                 and t.mod_id == parsed["mod_id"]),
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
        if not waiter:
            # 没有占位任务：mods_root 记为当前激活实例（M30）
            task = _new_task(
                "nxm", name, mod_id=parsed["mod_id"], file_id=parsed["file_id"],
                url=url, game_path=gp, mods_root=self._mods_root(gp), note="内置浏览器抓取",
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

        # 把对应的等待任务转成正式下载任务（保留它建时记录的 mods_root）
        waiter = None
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
        if not waiter:
            task = _new_task("nxm", name, mod_id=parsed["mod_id"],
                             file_id=parsed["file_id"], url=url_dl, game_path=gp,
                             mods_root=self._mods_root(gp), note="浏览器授权下载")

        _start_worker()
        with TASKS_LOCK:
            snap = task.snapshot()
        return {"ok": True, "queued": True, "task": snap, "parsed": parsed}

    def register_nxm(self) -> dict:
        return nxm.register()

    def unregister_nxm(self) -> dict:
        return nxm.unregister()

    # ---------- Mod 管理 ----------
    def _game(self) -> str:
        return config.load().get("game_path") or ""

    def _mods_root(self, gp: str = "") -> str:
        """当前激活实例的 Mods 目录；没建实例就是空（=游戏目录下的 Mods）。

        M17：实例注册表损坏时让它把错误抛给调用方（各 Api 方法自己转成 {"ok": False, "error": ...}），
        不再静默当作「没有实例」去读写默认 Mods。
        """
        gp = gp or self._game()
        return instances.active_mods_root(gp) or ""

    def scan_mods(self) -> dict:
        gp = self._game()
        try:
            root = self._mods_root(gp)
            data = mods_mod.scan(gp, root)
            _cache_write(CACHE_MODS, {"v": CACHE_MODS_SCHEMA, "ts": int(time.time()), "data": data})
            return {"ok": True, **data}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def mods_analyze(self, include_files: bool = False) -> dict:
        """依赖解析 + 冲突检测，独立于扫描再跑一遍（前端『体检』按钮）。"""
        gp = self._game()
        try:
            root = self._mods_root(gp)
            data = mods_mod.scan(gp, root, analyze_files=bool(include_files))
            return {"ok": True, "report": data.get("report") or analysis.analyze([]),
                    "total": data.get("total", 0)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def mods_cache(self) -> dict:
        return {"ok": True, "cache": _mods_cache_read(CACHE_MODS)}

    def browse_cache(self) -> dict:
        return {"ok": True, "cache": _cache_read(CACHE_BROWSE)}

    def toggle_mod(self, folder: str, enabled: bool) -> dict:
        with INSTALL_LOCK:   # M30：与安装共用同一把锁，避免边装边启停
            try:
                return mods_mod.set_enabled(self._game(), folder, bool(enabled), mods_root=self._mods_root())
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def delete_mod(self, folder: str, to_backup: bool = True) -> dict:
        with INSTALL_LOCK:
            try:
                return mods_mod.delete_mod(self._game(), folder, to_backup=bool(to_backup),
                                           mods_root=self._mods_root())
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def mods_batch(self, folders: list, action: str = "toggle", enabled: bool = False,
                   to_backup: bool = True) -> dict:
        """批量开关 / 批量删除。前端多选后一次调，避免 N 次往返。整批持 INSTALL_LOCK（M30）。"""
        done, failed = [], []
        with INSTALL_LOCK:
            try:
                gp, root = self._game(), self._mods_root()
            except Exception as e:
                return {"ok": False, "error": str(e), "done": [], "failed": [], "count": 0, "failed_count": 0}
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
        results = []
        with INSTALL_LOCK:
            try:
                root = self._mods_root(gp)
            except Exception as e:
                return {"ok": False, "error": str(e)}
            for f in res:
                if str(f).lower().endswith(".zip"):
                    try:
                        results.append(mods_mod.install_zip(gp, str(f), backup=True, mods_root=root))
                    except Exception as e:
                        results.append({"ok": False, "error": f"{type(e).__name__}: {e}"})
                else:
                    results.append({"ok": False, "error": f"{Path(f).name} 不是 zip 文件"})
        return {"ok": any(r.get("ok") for r in results), "results": results}

    def install_from_path(self, zip_path: str) -> dict:
        gp = self._game()
        if not gamepath.is_valid_game_dir(gp):
            return {"ok": False, "error": "未设置有效的游戏路径"}
        with INSTALL_LOCK:
            try:
                return mods_mod.install_zip(gp, zip_path, backup=True, mods_root=self._mods_root(gp))
            except Exception as e:
                return {"ok": False, "error": str(e)}

    # ---------- 实例 ----------
    def inst_list(self) -> dict:
        return instances.list_instances(self._game())

    def inst_create(self, name: str, clone_from: str = "", note: str = "") -> dict:
        with INSTALL_LOCK:
            try:
                return instances.create(name, clone_from=clone_from, note=note, game_path=self._game())
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def inst_rename(self, inst_id: str, name: str) -> dict:
        with INSTALL_LOCK:
            try:
                return instances.rename(inst_id, name)
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def inst_note(self, inst_id: str, note: str) -> dict:
        with INSTALL_LOCK:
            try:
                return instances.set_note(inst_id, note)
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def inst_switch(self, inst_id: str) -> dict:
        with INSTALL_LOCK:
            try:
                res = instances.activate(inst_id)
            except Exception as e:
                return {"ok": False, "error": str(e)}
            if res.get("ok"):
                _cache_write(CACHE_MODS, {"ts": int(time.time()), "data": {}})
            return res

    def inst_delete(self, inst_id: str, purge: bool = False) -> dict:
        with INSTALL_LOCK:
            # M30：还有任务在该实例上排队/下载/安装时不允许删
            with TASKS_LOCK:
                busy = any(
                    t.status in ("queued", "running", "waiting") and _task_uses_instance(t, inst_id)
                    for t in TASKS.values()
                )
            if busy:
                return {"ok": False, "error": "还有任务在使用这个实例，请先取消或等待完成"}
            try:
                return instances.remove(inst_id, purge=bool(purge))
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def inst_duplicate(self, inst_id: str, name: str = "") -> dict:
        with INSTALL_LOCK:
            try:
                return instances.duplicate(inst_id, name, game_path=self._game())
            except Exception as e:
                return {"ok": False, "error": str(e)}

    def inst_launch(self, inst_id: str = "") -> dict:
        """用当前（或指定）实例的 Mods 启动游戏。"""
        with INSTALL_LOCK:
            try:
                items = (instances.list_instances(self._game()).get("instances") or [])
                target = inst_id or next((i["id"] for i in items if i.get("active")), "")
                return instances.launch(self._game(), target)
            except Exception as e:
                return {"ok": False, "error": str(e)}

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
            with INSTALL_LOCK:   # M30：导出与安装互斥，避免读到写到一半的 Mods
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
        try:
            gp = self._game()
            return modpack.inspect_pack(gp, self._mods_root(gp), zip_path)
        except Exception as e:
            return {"ok": False, "error": f"读取整合包失败：{e}", "meta": {}, "rows": [],
                    "errors": [str(e)], "stats": {}}

    def modpack_import(self, zip_path: str, only_missing: bool = True) -> dict:
        try:
            gp = self._game()
            if not gamepath.is_valid_game_dir(gp) and not self._mods_root(gp):
                return {"ok": False, "error": "未设置有效的游戏路径"}
            t = _new_task("modpack", f"导入 {Path(zip_path).stem}", game_path=gp,
                          mods_root=self._mods_root(gp),
                          payload={"zip_path": zip_path, "only_missing": bool(only_missing)})
        except Exception as e:
            return {"ok": False, "error": str(e)}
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
            self._cfg = _cfg_set("cf_api_key", str(key).strip())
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
        # M23：登记本次实际下载的 CF file id（没指定文件时 download_url 选的是最新文件）
        fid = int(info.get("id") or file_id or 0)
        try:
            root = self._mods_root(gp)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        t = _new_task("cf", name or info.get("name") or f"CF {mod_id}", mod_id=int(mod_id),
                      file_id=fid, url=info.get("url") or "", game_path=gp,
                      mods_root=root, payload={"version": str(info.get("version") or "")},
                      note="CurseForge" + ("" if info.get("direct") else "（作者禁止第三方直链，走 CDN）"))
        _start_worker()
        return {"ok": True, "task": t.snapshot(), "url": info.get("url")}

    # ---------- 自更新 ----------
    def update_check(self) -> dict:
        cfg = config.load()
        repo = cfg.get("update_repo") or selfupdate.DEFAULT_REPO
        return selfupdate.check(repo, current=about.APP_VERSION)

    def update_download(self, url: str, name: str = "", size: int = 0, sha256: str = "") -> dict:
        """下载自更新安装包（M8）：把 Release 给出的大小与 SHA-256 传到底，下载后校验。"""
        if not url:
            return {"ok": False, "error": "没有下载地址"}
        try:
            from urllib.parse import urlparse
            u = urlparse(str(url))
            if u.scheme != "https" or u.hostname != "github.com":
                return {"ok": False, "error": "更新包地址无效，请重新检查更新"}
        except Exception:
            return {"ok": False, "error": "更新包地址无效，请重新检查更新"}
        try:
            exp_size = max(0, int(size or 0))
        except (TypeError, ValueError):
            exp_size = 0
        sha = str(sha256 or "").strip().lower()
        if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
            sha = ""
        t = _new_task("selfupdate", name or "StardewModManager-update", url=url,
                      game_path=self._game(),
                      payload={"expected_size": exp_size, "sha256": sha})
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
        """取消任务（L10/M5）：判断、改状态、关响应全程持 TASKS_LOCK。

        排队中/等授权的任务直接取消并清理；运行中的只标记取消并断流，
        由 worker 收尾清理，绝不在锁外 purge worker 正在写的文件。
        """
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
        """重试失败/已取消的任务（H8）：状态判断与复位都在锁内，不会并发双跑。"""
        with TASKS_LOCK:
            t = TASKS.get(task_id)
            if not t:
                return {"ok": False, "error": "任务不存在"}
            if t.status not in ("error", "cancelled"):
                return {"ok": False, "error": "只有失败或已取消的任务可以重试"}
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
            t.step = 0
            t.installed = []
            t.part = ""
            t.src = ""
            t._resp = None
            t.sub_total = 0
            t.sub_done = 0
            t.sub_label = ""
            t.status = "queued"
        _start_worker()
        with TASKS_LOCK:
            snap = t.snapshot()
        return {"ok": True, "task": snap}

    def task_delete(self, task_id: str, delete_files: bool = False) -> dict:
        """删除一条下载记录；delete_files=True 时同时删掉它装进 Mods 的文件夹。

        H2：用任务自己的 mods_root（缺省才回退游戏 Mods），同时检查启用目录与 Mods.disabled，
        文件夹名逐个校验且确认是目录直接子项，只用 atomic.remove_tree。
        """
        with TASKS_LOCK:
            t = TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "记录不存在"}
        if t.status in ("queued", "running", "waiting"):
            return {"ok": False, "error": "任务还在进行，先取消再删"}

        removed = []
        failed = []
        if delete_files and t.installed:
            with INSTALL_LOCK:
                for folder in t.installed:
                    if not mods_mod._valid_folder(folder):
                        failed.append(f"{folder}: 非法文件夹名")
                        continue
                    hit = False
                    for root in _task_mod_roots(t):
                        p = mods_mod._child_of(root, folder)
                        if p is None:
                            continue
                        if p.is_dir() or atomic.is_link(p):
                            if atomic.remove_tree(p) and not p.exists():
                                removed.append(folder)
                                hit = True
                            else:
                                failed.append(f"{folder}: 删除失败（可能被占用）")
                    if not hit and folder not in removed and not any(x.startswith(f"{folder}:") for x in failed):
                        pass  # 文件本来就不在了：不报错也不计入已删

        with TASKS_LOCK:
            TASKS.pop(task_id, None)

        msg = "已删除记录"
        if removed:
            msg += "，并删除了 %d 个文件夹" % len(removed)
        if failed:
            msg += "，%d 个删除失败" % len(failed)
        return {"ok": True, "message": msg, "removed": removed, "failed": failed}

    def task_preview_delete(self, task_id: str) -> dict:
        """确认框用：这条记录删掉会连带删什么（与 task_delete 用同一套目录解析，H2）。"""
        with TASKS_LOCK:
            t = TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "记录不存在"}
        exists = []
        if t.installed:
            for folder in t.installed:
                if not mods_mod._valid_folder(folder):
                    continue
                for root in _task_mod_roots(t):
                    p = mods_mod._child_of(root, folder)
                    if p is not None and (p.is_dir() or atomic.is_link(p)):
                        exists.append(folder)
                        break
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
        """卸载 SMAPI：只删它自己的文件，不动 Mods 里的模组。持 INSTALL_LOCK（M30）。"""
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
        with INSTALL_LOCK:
            for name in targets:
                p = root / name
                if p.exists() or p.is_symlink():
                    try:
                        p.unlink()
                        removed.append(name)
                    except Exception as e:
                        failed.append(f"{name}: {e}")

            d = root / "smapi-internal"
            if d.is_dir() or atomic.is_link(d):
                if atomic.remove_tree(d) and not d.exists():
                    removed.append("smapi-internal/")
                else:
                    failed.append("smapi-internal: 删除失败（可能被占用）")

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
            "disclaimer_version": about.DISCLAIMER_VERSION,
            # 旧版把确认记成应用版本号（如 "2.0.10"），一律视为已确认当前条款
            "acked": (about.DISCLAIMER_VERSION
                      if (cfg.get("disclaimer_ack") or "") not in ("",)
                      and (cfg.get("disclaimer_ack") == about.DISCLAIMER_VERSION
                           or "." in str(cfg.get("disclaimer_ack")))
                      else cfg.get("disclaimer_ack") or ""),
        }

    def open_guide(self) -> dict:
        """使用说明已内置到「关于」的玻璃弹窗里，不再依赖外部文件。"""
        return {"ok": True, "embedded": True,
                "guide_zh": [{"title": t, "body": list(b)} for t, b in about.GUIDE_ZH],
                "guide_en": [{"title": t, "body": list(b)} for t, b in about.GUIDE_EN]}

    def ack_disclaimer(self) -> dict:
        def _apply(cfg: dict):
            if cfg.get("disclaimer_ack") == about.DISCLAIMER_VERSION:
                return False
            cfg["disclaimer_ack"] = about.DISCLAIMER_VERSION
            return True

        self._cfg = config.update(_apply)
        return {"ok": True, "acked": about.DISCLAIMER_VERSION}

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
    """第二个实例把 nxm 链接追加进队列；失败写 debug.log（L9）。"""
    try:
        config.ensure_dir()
        with open(NXM_QUEUE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url, "at": time.time()}) + "\n")
    except Exception as e:
        _debug_log(f"写入 nxm 队列失败：{type(e).__name__}: {e}")


def _pop_nxm() -> list[str]:
    """取走 nxm 队列（L16）：先把队列文件 rename 成临时名再读，边写边读也不会漏行或重复。"""
    if not NXM_QUEUE.exists():
        return []
    tmp = NXM_QUEUE.with_name(NXM_QUEUE.name + "." + uuid.uuid4().hex + ".reading")
    try:
        os.replace(NXM_QUEUE, tmp)
    except FileNotFoundError:
        return []
    except OSError as e:
        _debug_log(f"读取 nxm 队列失败：{type(e).__name__}: {e}")
        return []
    out: list[str] = []
    try:
        lines = tmp.read_text(encoding="utf-8", errors="replace").splitlines()
        for ln in lines:
            try:
                u = json.loads(ln).get("url")
                if isinstance(u, str) and u:
                    out.append(u)
            except Exception:
                pass
    except OSError as e:
        _debug_log(f"读取 nxm 队列失败：{type(e).__name__}: {e}")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError as e:
            _debug_log(f"清理 nxm 队列临时文件失败：{type(e).__name__}: {e}")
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
                except Exception as e:
                    _debug_log(f"推送 nxm 链接到页面失败：{type(e).__name__}: {e}")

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
