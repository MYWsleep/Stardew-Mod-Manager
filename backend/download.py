"""带断点续传的下载：写 ``<dest>.part`` + ``<dest>.part.json`` 元数据。

语义：
  - 网络失败/进程被杀：.part 和元数据保留，下次同 dest 再下时发
    ``Range: bytes=<已下>-``（带 If-Range 用 ETag/Last-Modified 校验）。
  - 服务器不支持 Range（回 200 不是 206）：截断从头下。
  - 服务器回 416 且已下大小 == 总大小：视为已下完，直接换入。
  - 总大小对不上（文件换版了）：丢弃 .part 从头下。
  - 用户取消：由调用方决定清不清（app.py 取消时清，失败时留）。

不依赖 webview，session 可注入，方便离线测试。
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Callable

import requests

# 同一个 dest 不允许两个下载同时写（整合包重复排队之类）
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(dest: Path) -> threading.Lock:
    key = str(dest.resolve()) if dest.parent.exists() else str(dest)
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def part_path(dest: Path) -> Path:
    return dest.with_suffix(dest.suffix + ".part")


def meta_path(dest: Path) -> Path:
    return dest.with_suffix(dest.suffix + ".part.json")


def _read_meta(dest: Path) -> dict:
    try:
        data = json.loads(meta_path(dest).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_meta(dest: Path, meta: dict) -> None:
    try:
        meta_path(dest).write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def discard(dest: Path) -> None:
    """删掉 .part 和元数据（取消/放弃续传时用）。"""
    for p in (part_path(dest), meta_path(dest)):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def sweep(download_dir: Path, *, max_age_days: float = 7.0) -> int:
    """启动清理：无元数据的孤儿 .part、过期元数据对应的残留都删。

    有元数据且未过期的保留——那是等着续传的。返回删掉的文件数。
    """
    removed = 0
    if not download_dir.is_dir():
        return 0
    now = time.time()
    for meta_file in download_dir.glob("*.part.json"):
        dest = Path(str(meta_file)[: -len(".part.json")])
        try:
            age = now - meta_file.stat().st_mtime
        except OSError:
            age = 0
        if age > max_age_days * 86400:
            discard(dest)
            removed += 1
    for part in download_dir.glob("*.part"):
        dest = Path(str(part)[: -len(".part")])
        if not meta_path(dest).exists():
            try:
                part.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    return removed


def _parse_content_range(value: str) -> tuple[int, int, int] | None:
    m = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", (value or "").strip())
    if not m:
        return None
    total = int(m.group(3)) if m.group(3) != "*" else 0
    return int(m.group(1)), int(m.group(2)), total


def download(
    url: str,
    dest: Path,
    *,
    headers: dict | None = None,
    session=None,
    on_progress: Callable[[int, int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    on_response: Callable[[object], None] | None = None,
    timeout: tuple[int, int] = (20, 180),
) -> Path:
    """下载 url 到 dest，支持续传。失败抛 RuntimeError，.part 保留待续。

    on_progress(done, total)：done 含续传已下的部分。
    is_cancelled() 为真时中止并抛 RuntimeError("已取消")，.part 保留，
    清不清由调用方决定。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(dest):
        return _download_locked(
            url, dest, headers=headers or {}, session=session,
            on_progress=on_progress, is_cancelled=is_cancelled,
            on_response=on_response, timeout=timeout)


def _download_locked(url, dest, *, headers, session, on_progress,
                     is_cancelled, on_response, timeout) -> Path:
    part = part_path(dest)
    meta = _read_meta(dest)
    have = part.stat().st_size if part.exists() else 0
    if have and not meta:
        # 没有元数据的 .part 不知道是哪来的，不敢续
        discard(dest)
        have = 0
        meta = {}

    get = session.get if session is not None else requests.get
    req_headers = dict(headers)
    if have:
        req_headers["Range"] = f"bytes={have}-"
        validator = meta.get("etag") or meta.get("last_modified")
        if validator:
            req_headers["If-Range"] = str(validator)

    with get(url, headers=req_headers, stream=True, timeout=timeout,
             allow_redirects=True) as r:
        if on_response is not None:
            on_response(r)
        status = int(getattr(r, "status_code", 0) or 0)
        resp_headers = getattr(r, "headers", {}) or {}

        if status == 416 and have:
            # 已下大小正好等于总大小：上次其实下完了，只是没来得及换入
            total = int(meta.get("total") or 0)
            if total and have == total:
                part.replace(dest)
                discard(dest)
                if on_progress:
                    on_progress(have, total)
                return dest
            discard(dest)
            raise RuntimeError("续传位置无效，已清理残留，请重试")

        if status not in (200, 206):
            body = ""
            try:
                body = next(r.iter_content(2048)).decode("utf-8", "ignore")[:200]
            except Exception:
                pass
            raise RuntimeError(f"下载失败 HTTP {status} {body}")

        total = 0
        append = False
        if status == 206 and have:
            cr = _parse_content_range(resp_headers.get("Content-Range", ""))
            if cr is None or cr[0] != have:
                # 服务器续的位置不对，内容拼起来必坏 —— 丢弃重下
                discard(dest)
                raise RuntimeError("服务器续传位置对不上，已清理残留，请重试")
            total = cr[2] or int(meta.get("total") or 0)
            append = True
        else:
            # 200：服务器不支持 Range 或 If-Range 校验没过，从头下
            have = 0
            total = int(resp_headers.get("Content-Length") or 0)

        known_total = int(meta.get("total") or 0)
        if append and known_total and total and known_total != total:
            discard(dest)
            raise RuntimeError("文件大小变了（可能换版），已清理残留，请重试")

        _write_meta(dest, {
            "url": url,
            "total": total or known_total,
            "etag": resp_headers.get("ETag") or meta.get("etag") or "",
            "last_modified": resp_headers.get("Last-Modified")
                             or meta.get("last_modified") or "",
            "ts": int(time.time()),
        })

        done = have
        if on_progress:
            on_progress(done, total)
        with open(part, "ab" if append else "wb") as f:
            for chunk in r.iter_content(256 * 1024):
                if is_cancelled is not None and is_cancelled():
                    raise RuntimeError("已取消")
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)

    if total and done != total:
        # 流提前结束（断网常见）：留 .part，下次续
        raise RuntimeError(f"下载不完整（{done}/{total} 字节），可重试续传")
    part.replace(dest)
    discard(dest)
    return dest
