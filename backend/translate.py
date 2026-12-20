"""翻译服务：把 Nexus 上的英文 mod 名称/简介转成中文。

引擎：MyMemory（免费、无需 key）。带本地缓存，避免重复请求。
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable

import requests

from . import about, atomic, config, offline

CACHE_FILE = config.DATA_DIR / "translate_cache.json"
MAX_CACHE = 8000
# RLock：_save/_load/_translate_offline 会重入（L14）
_CACHE_LOCK = threading.RLock()
_CACHE: dict[str, str] | None = None

MYMEMORY = "https://api.mymemory.translated.net/get"
UA = f"StardewModManager/{about.APP_VERSION} (+local desktop app)"

# 常见游戏/AI 术语，直接映射，比机翻准
GLOSSARY = {
    "SMAPI": "SMAPI",
    "Content Patcher": "内容包（Content Patcher）",
    "Stardew Valley": "星露谷物语",
    "Stardew": "星露谷",
    "mod": "模组",
    "Mods": "模组",
    "fishing": "钓鱼",
    "Fishing": "钓鱼",
    "Farm": "农场",
    "NPC": "NPC",
    "GMCM": "通用模组配置菜单",
}

_CJK = re.compile(r"[\u4e00-\u9fff]")
QUOTA_PAUSE = 1800
SHORT_PAUSE = 60
_QUOTA_UNTIL = 0.0
_LAST_ERR = ""

# 全局节流：MyMemory 免费额度按 IP 计，突如其来的并发会被 429
MIN_INTERVAL = 0.28
_RL_LOCK = threading.Lock()
_LAST_CALL = 0.0


def _throttle() -> None:
    global _LAST_CALL
    with _RL_LOCK:
        wait = MIN_INTERVAL - (time.time() - _LAST_CALL)
        if wait > 0:
            time.sleep(wait)
        _LAST_CALL = time.time()


def _load() -> dict[str, str]:
    global _CACHE
    with _CACHE_LOCK:
        if _CACHE is not None:
            return _CACHE
        data: dict[str, str] = {}
        try:
            raw = atomic.read_json(CACHE_FILE, None)
            if isinstance(raw, dict):
                data = {str(k): str(v) for k, v in raw.items()}
        except Exception:
            data = {}
        _CACHE = data
        return data


def _debug(msg: str) -> None:
    try:
        config.ensure_dir()
        with open(config.DATA_DIR / "debug.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [translate] {msg}\n")
    except Exception:
        pass


def _save() -> bool:
    """把缓存原子写盘（L5）。失败记日志并返回 False，不静默吞掉（L9）。"""
    with _CACHE_LOCK:
        data = _load()
        try:
            if len(data) > MAX_CACHE:
                for k in list(data)[: len(data) - MAX_CACHE]:
                    data.pop(k, None)
            config.ensure_dir()
            atomic.write_json(CACHE_FILE, data)
            return True
        except Exception as e:
            _debug(f"保存翻译缓存失败：{type(e).__name__}: {e}")
            return False


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


def has_cjk(text: str) -> bool:
    """已经有足够中文就不用翻了。"""
    if not text:
        return True
    cjk = len(_CJK.findall(text))
    return cjk >= max(2, len(text) * 0.25)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _hard_split(s: str, limit: int = 380) -> list[str]:
    out: list[str] = []
    buf = ""
    for ch in s:
        buf += ch
        if len(buf.encode("utf-8")) >= limit:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def _split_chunks(text: str, limit: int = 420) -> list[str]:
    """MyMemory 单次上限约 500 字节，长文按句子切开再翻。"""
    src = _clean(text)
    if not src:
        return []
    if len(src.encode("utf-8")) <= limit:
        return [src]
    chunks: list[str] = []
    cur = ""
    for part in re.split(r"(?<=[.!?;:])\s+", src):
        if len(part.encode("utf-8")) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.extend(_hard_split(part, limit))
            continue
        cand = (cur + " " + part).strip() if cur else part
        if len(cand.encode("utf-8")) > limit:
            chunks.append(cur)
            cur = part
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return chunks


def _fetch(src: str) -> str:
    """请求一段（不超过 480 字节）的翻译。

    429/503 先短暂退避重试，三次仍失败才进 60 秒冷却；配额警告进长冷却。
    """
    global _QUOTA_UNTIL
    if not src:
        return ""
    cache = _load()
    k = _key(src)
    with _CACHE_LOCK:
        if k in cache:
            return cache[k]

    for attempt in range(3):
        if time.time() < _QUOTA_UNTIL:
            return ""
        _throttle()
        try:
            r = requests.get(
                MYMEMORY,
                params={"q": src, "langpair": "en|zh-CN"},
                headers={"User-Agent": UA},
                timeout=12,
            )
        except requests.RequestException:
            time.sleep(0.6 * (attempt + 1))
            continue

        if r.status_code in (429, 503):
            if attempt == 2:
                _QUOTA_UNTIL = time.time() + SHORT_PAUSE
                return ""
            time.sleep(1.2 * (attempt + 1))
            continue
        if r.status_code >= 500:
            time.sleep(0.6 * (attempt + 1))
            continue
        if not r.ok:
            return ""

        try:
            d = r.json()
        except ValueError:
            return ""
        cand = (d.get("responseData") or {}).get("translatedText") or ""
        if cand.upper().startswith("MYMEMORY WARNING"):
            _QUOTA_UNTIL = time.time() + QUOTA_PAUSE
            return ""
        if not cand:
            return ""
        if d.get("quotaFinished"):
            _QUOTA_UNTIL = time.time() + QUOTA_PAUSE
            return ""
        with _CACHE_LOCK:
            cache[k] = cand
        return cand
    return ""


def _translate_one(text: str) -> str:
    """翻一条（长文自动切段）。失败返回原文。"""
    src = _clean(text)
    if not src or has_cjk(src):
        return text

    cache = _load()
    k = _key(src)
    with _CACHE_LOCK:
        if k in cache:
            return cache[k]

    chunks = _split_chunks(src)
    if len(chunks) > 1:
        with ThreadPoolExecutor(max_workers=min(2, len(chunks))) as ex:
            outs = list(ex.map(_fetch, chunks))
    else:
        outs = [_fetch(c) for c in chunks]
    if not outs or any(not o for o in outs):
        return text
    joined = "".join(o.strip() for o in outs) if len(outs) > 1 else outs[0]
    with _CACHE_LOCK:
        cache[k] = joined
    return joined


def translate(text: str, target: str = "zh-CN") -> str:
    return _translate_one(text)


def _translate_offline(items: list[str]) -> dict:
    """走本机模型：命中缓存的不再翻，其余一次批量推理。缓存读写都在 _CACHE_LOCK 内（L14）。"""
    global _LAST_ERR
    started = time.time()
    with _CACHE_LOCK:
        cache = _load()
        cached_hits = sum(1 for t in items if _key(_clean(t)) in cache)
        todo = list(dict.fromkeys(t for t in items if _key(_clean(t)) not in cache))
    failed = 0
    if todo:
        try:
            got = offline.translate([_clean(t) for t in todo])
            with _CACHE_LOCK:
                cache = _load()
                for src, zh in zip(todo, got):
                    if zh and has_cjk(zh):
                        cache[_key(_clean(src))] = zh
                _save()
        except Exception as e:  # noqa: BLE001 模型异常不该让整个界面卡住
            failed = len(todo)
            _LAST_ERR = f"{type(e).__name__}: {e}"
    out: dict[str, str] = {}
    with _CACHE_LOCK:
        cache = _load()
        for t in items:
            k = _key(_clean(t))
            if k in cache:
                out[t] = cache[k]
    return {
        "ok": True,
        "map": out,
        "cached": cached_hits,
        "translated": len(todo) - failed,
        "failed": failed,
        "engine": "offline",
        "elapsed": round(time.time() - started, 2),
    }


def translate_batch(texts: Iterable[str], workers: int = 4) -> dict:
    """批量翻译。返回 {原文: 译文}。离线模型就绪时优先用它。"""
    items = [t for t in texts if t and not has_cjk(t)]
    if not items:
        return {"ok": True, "map": {}, "cached": 0, "translated": 0, "engine": "none"}

    if offline.model_ready():
        return _translate_offline(items)

    cache = _load()
    cached_hits = 0
    todo: list[str] = []
    with _CACHE_LOCK:
        for t in items:
            k = _key(_clean(t))
            if k in cache:
                cached_hits += 1
            else:
                todo.append(t)

    started = time.time()
    # 去重，避免同一句翻多次
    todo = list(dict.fromkeys(todo))

    if todo:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 3))) as ex:
            list(ex.map(_translate_one, todo[:60]))
        _save()

    out: dict[str, str] = {}
    with _CACHE_LOCK:
        cache = _load()
        for t in items:
            k = _key(_clean(t))
            if k in cache:
                out[t] = cache[k]
    return {
        "ok": True,
        "map": out,
        "cached": cached_hits,
        "translated": len(todo),
        "engine": "mymemory",
        "elapsed": round(time.time() - started, 2),
    }


def engine_status() -> dict:
    """翻译引擎总体状态：离线模型 + 在线回退。"""
    st = offline.status()
    st["online_ready"] = time.time() >= _QUOTA_UNTIL
    st["online_wait"] = max(0, round(_QUOTA_UNTIL - time.time()))
    st["last_error"] = _LAST_ERR
    return st


def prepare_offline() -> dict:
    return offline.start_download()


def clear_cache() -> dict:
    """清空翻译缓存。删文件失败要如实报错，不能假装成功（L9）。"""
    global _CACHE
    with _CACHE_LOCK:
        try:
            if CACHE_FILE.exists():
                CACHE_FILE.unlink()
        except OSError as e:
            _debug(f"清空翻译缓存失败：{type(e).__name__}: {e}")
            return {"ok": False, "error": f"清空翻译缓存失败：{e}"}
        _CACHE = {}
        return {"ok": True}


def stats() -> dict:
    with _CACHE_LOCK:
        data = _load()
        return {"ok": True, "entries": len(data), "file": str(CACHE_FILE)}
