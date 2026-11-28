"""已安装 Mod 的更新检查。

思路：
1. 用 v2 GraphQL 的别名一次问清所有 mod 的最新 version（不需要 API Key）；
2. 只有确实有新版的，才用 v1 files.json（需要 Key）取最新文件，供 nxm 流程下载；
3. 结果缓存在 %APPDATA%\\StardewModManager\\update_cache.json，单条 6 小时有效。
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from . import config, nexus

CACHE_FILE = config.DATA_DIR / "update_cache.json"
TTL = 6 * 3600
MAX_ALIAS = 60
_LOCK = threading.Lock()

_VER_SPLIT = re.compile(r"[^0-9A-Za-z]+")


def _ver_tuple(v: str) -> tuple:
    """把版本号拆成可比较的元组：数字按数值比，字母按字典序排在数字后面。"""
    out: list[Any] = []
    for part in _VER_SPLIT.split(str(v or "").strip()):
        if not part:
            continue
        out.append((0, int(part)) if part.isdigit() else (1, part.lower()))
    return tuple(out)


def is_newer(latest: str, installed: str) -> bool:
    """latest 是否比 installed 新。解析不了就退回字符串比较。"""
    a, b = _ver_tuple(latest), _ver_tuple(installed)
    if not a or not b:
        la, lb = str(latest or "").strip().lower(), str(installed or "").strip().lower()
        return bool(la) and la != lb
    return a > b


def _read() -> dict:
    try:
        raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _write(data: dict) -> None:
    try:
        config.ensure_dir()
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE_FILE)
    except Exception:
        pass


def latest_versions(mod_ids: list[int], api_key: str = "") -> dict[int, dict]:
    """一次 GraphQL 请求取多个 mod 的最新版本。返回 {mod_id: {"latest":..,"updated":..}}。"""
    out: dict[int, dict] = {}
    ids = [int(i) for i in mod_ids if int(i) > 0]
    client = nexus.NexusV2(api_key)
    try:
        gid = client.game_id()
    except nexus.NexusError:
        return out
    for start in range(0, len(ids), MAX_ALIAS):
        chunk = ids[start:start + MAX_ALIAS]
        parts = []
        for i, mid in enumerate(chunk):
            parts.append(
                'm%d: mod(modId:"%d", gameId:"%d"){ modId version updatedAt }' % (i, mid, gid)
            )
        try:
            data = client._post("{ " + " ".join(parts) + " }", {}, ttl=0)
        except nexus.NexusError:
            continue
        for i, mid in enumerate(chunk):
            m = data.get("m%d" % i)
            if isinstance(m, dict):
                out[mid] = {"latest": str(m.get("version") or ""), "updated": m.get("updatedAt") or ""}
    return out


def _latest_file(mod_id: int, api_key: str, want_version: str) -> dict | None:
    """从 v1 files.json 里挑一个最合适的文件：版本匹配优先，其次主文件，其次最新上传。"""
    if not api_key:
        return None
    try:
        files = nexus.NexusClient(api_key).files(int(mod_id))
    except Exception:
        return None
    if not files:
        return None
    want = str(want_version or "").strip().lower()

    def score(f: dict) -> tuple:
        v = str(f.get("version") or "").strip().lower()
        return (
            1 if (want and v == want) else 0,
            1 if f.get("is_primary") else 0,
            str(f.get("uploaded_time") or ""),
        )

    best = max(files, key=score)
    return {
        "file_id": int(best.get("file_id") or 0),
        "file_name": str(best.get("name") or best.get("file_name") or ""),
        "file_version": str(best.get("version") or ""),
    }


def check(installed_mods: list[dict], api_key: str = "", force: bool = False) -> dict:
    """检查已安装 Mod 的更新。返回 updates 列表（只含确实有新版的）。"""
    started = time.time()
    mods = [m for m in (installed_mods or []) if int(m.get("nexus_id") or 0) > 0]
    with _LOCK:
        cache = _read()
    entries: dict[str, dict] = cache.get("mods") or {}
    now = time.time()

    stale_ids: list[int] = []
    for m in mods:
        nid = str(int(m.get("nexus_id")))
        e = entries.get(nid)
        if force or not isinstance(e, dict) or now - float(e.get("ts") or 0) > TTL or not e.get("latest"):
            stale_ids.append(int(m.get("nexus_id")))

    errors: list[str] = []
    if stale_ids:
        vers = latest_versions(stale_ids, api_key)
        if not vers:
            errors.append("Nexus 没有返回版本信息")
        for nid, info in vers.items():
            old = entries.get(str(nid)) or {}
            entries[str(nid)] = {
                "ts": now,
                "latest": info.get("latest") or old.get("latest") or "",
                "updated": info.get("updated") or old.get("updated") or "",
                "file_id": old.get("file_id") or 0,
                "file_name": old.get("file_name") or "",
                "file_version": old.get("file_version") or "",
            }

    updates: list[dict] = []
    for m in mods:
        nid = int(m.get("nexus_id"))
        e = entries.get(str(nid)) or {}
        latest = str(e.get("latest") or "")
        inst = str(m.get("version") or "")
        if not latest or not is_newer(latest, inst):
            continue
        if not e.get("file_id"):
            f = _latest_file(nid, api_key, latest)
            if f:
                e.update(f)
                entries[str(nid)] = e
        updates.append({
            "folder": m.get("folder") or "",
            "name": m.get("name") or "",
            "nexus_id": nid,
            "installed": inst,
            "latest": latest,
            "file_id": int(e.get("file_id") or 0),
            "file_name": str(e.get("file_name") or ""),
            "file_version": str(e.get("file_version") or ""),
            "updated": str(e.get("updated") or ""),
            "nexus_url": "https://www.nexusmods.com/%s/mods/%d" % (nexus.GAME, nid),
        })

    with _LOCK:
        cache = _read()
        merged = cache.get("mods") or {}
        for nid in stale_ids:
            if str(nid) in entries:
                merged[str(nid)] = entries[str(nid)]
        for m in mods:
            nid = str(int(m.get("nexus_id")))
            if nid in entries:
                merged[nid] = entries[nid]
        _write({"ts": int(now), "mods": merged})

    return {
        "ok": True,
        "checked": len(mods),
        "refreshed": len(stale_ids),
        "updates": updates,
        "errors": errors,
        "elapsed": round(time.time() - started, 2),
    }


def clear_cache() -> dict:
    try:
        CACHE_FILE.unlink()
    except Exception:
        pass
    return {"ok": True}
