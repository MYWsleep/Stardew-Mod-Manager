"""依赖解析与冲突检测。

移植 SVL 的 ModConflictAnalyzer 思路，但按 SMAPI manifest 的实际语义重写：

  - 缺失前置（required 才报错，optional 只提示）
  - 版本约束（Dependencies[].MinimumVersion）
  - 循环依赖（迭代 DFS 三色标记，能把环整条列出来）
  - 重复 UniqueID（SMAPI 只会加载先扫到的那个，后一个静默失效；比较不区分大小写）
  - 缺少 UniqueID（SMAPI 会直接跳过）
  - 文件冲突（两个 mod 提供同一个相对路径）
  - 加载顺序（Kahn 拓扑排序，方便排查"谁先加载"导致的问题）

纯函数，不写盘。调用方把 mods.scan() 的列表丢进来就行。
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable

SEV_ERROR = "error"
SEV_WARN = "warn"
SEV_INFO = "info"

_SEV_WEIGHT = {SEV_ERROR: 12, SEV_WARN: 5, SEV_INFO: 1}

# SMAPI 自带、不需要用户安装前置
# 只有 SMAPI 例外：它是外部程序，不在 Mods 目录里，所以依赖它不算「缺前置」。
BUILTIN_IDS = {
    "Pathoschild.SMAPI",
}
_BUILTIN_KEYS = {x.casefold() for x in BUILTIN_IDS}

# 这些文件多个 mod 同时带是正常的，不算冲突
_IGNORE_NAMES = {
    "manifest.json",
    "config.json",
    "config.json.bak",
    "thumbs.db",
    "desktop.ini",
    ".ds_store",
}
_IGNORE_PREFIX = ("i18n/", "assets/i18n/", "assets/data/i18n/")

_MAX_FILES_PER_MOD = 6000


def _ukey(uid: Any) -> str:
    """UniqueID 的比较键：SMAPI 按不区分大小写匹配（M29）。"""
    return str(uid or "").strip().casefold()


# --------------------------- 版本 ---------------------------
def parse_version(text: Any) -> tuple[tuple[int, ...], tuple]:
    """'1.2.3-beta.1' -> ((1,2,3,0), ((0,1),))。超过 4 段的数字全部保留（L22）。"""
    s = str(text or "").strip().lower()
    if s.startswith("v"):
        s = s[1:]
    main, _, pre = s.partition("-")
    nums = [int(x) for x in re.findall(r"\d+", main)]
    while len(nums) < 4:
        nums.append(0)
    # 第 5 段起的尾随 0 无意义（1.2.3.4.0 == 1.2.3.4）
    while len(nums) > 4 and nums[-1] == 0:
        nums.pop()
    pre_parts: list[tuple] = []
    if pre:
        for tok in re.split(r"[.\-+_]", pre):
            if not tok:
                continue
            if tok.isdigit():
                pre_parts.append((0, int(tok)))
            else:
                pre_parts.append((1, tok))
    return tuple(nums), tuple(pre_parts)


def compare_versions(a: Any, b: Any) -> int:
    """a>b 返回 1，a<b 返回 -1，相等 0。空版本视为 0.0.0。"""
    na, pa = parse_version(a)
    nb, pb = parse_version(b)
    n = max(len(na), len(nb))
    na = na + (0,) * (n - len(na))
    nb = nb + (0,) * (n - len(nb))
    if na != nb:
        return 1 if na > nb else -1
    if pa == pb:
        return 0
    # 正式版 > 预发布版
    if not pa:
        return 1
    if not pb:
        return -1
    return 1 if pa > pb else -1


def is_outdated(installed: Any, minimum: Any) -> bool:
    if not minimum or not installed:
        return False
    return compare_versions(installed, minimum) < 0


# --------------------------- 图 ---------------------------
def _enabled(mods: Iterable[dict]) -> list[dict]:
    out = []
    for m in mods or []:
        if not isinstance(m, dict):
            continue
        if m.get("enabled") and str(m.get("unique_id") or "").strip():
            out.append(m)
    return out


def _dep_ids(mod: dict) -> list[tuple[str, str, bool, str]]:
    """返回 (原始 UID, casefold 键, required, minimum_version)；非 dict 条目跳过（L22）。"""
    out: list[tuple[str, str, bool, str]] = []
    deps = mod.get("dependencies")
    if not isinstance(deps, list):
        return out
    for d in deps:
        if not isinstance(d, dict):
            continue
        uid = str(d.get("unique_id") or "").strip()
        if not uid:
            continue
        out.append((uid, _ukey(uid), bool(d.get("required", True)), str(d.get("minimum_version") or "")))
    return out


def _display_map(nodes: list[dict]) -> tuple[dict[str, dict], dict[str, str]]:
    """casefold 键 -> 首个启用实例；键 -> 原始展示 UID。"""
    by_key: dict[str, dict] = {}
    display: dict[str, str] = {}
    for m in nodes:
        uid = str(m.get("unique_id") or "").strip()
        key = _ukey(uid)
        if not key or key in by_key:
            continue
        by_key[key] = m
        display[key] = uid
    return by_key, display


def find_cycles(nodes: list[dict]) -> list[list[str]]:
    """三色 DFS 找回边，返回每个环的 UniqueID 序列（含回到起点的闭合）。

    迭代写法（显式栈），依赖链再深也不会 RecursionError（L22）；内部按 casefold 比较。
    """
    by_key, display = _display_map(nodes)
    deps: dict[str, list[str]] = {}
    for key, mod in by_key.items():
        seen_dep: set[str] = set()
        lst: list[str] = []
        for _orig, dkey, _req, _mv in _dep_ids(mod):
            if dkey not in by_key or dkey in seen_dep:
                continue
            seen_dep.add(dkey)
            lst.append(dkey)
        deps[key] = lst

    WHITE, GREY, BLACK = 0, 1, 2
    color: dict[str, int] = {k: WHITE for k in by_key}
    cycles: list[list[str]] = []
    seen_sig: set[tuple[str, ...]] = set()

    for start in by_key:
        if color[start] != WHITE:
            continue
        color[start] = GREY
        path: list[str] = [start]
        pos: dict[str, int] = {start: 0}
        frames: list[tuple[list[str], int]] = [(deps[start], 0)]
        while frames:
            adj, i = frames[-1]
            if i >= len(adj):
                frames.pop()
                done = path.pop()
                pos.pop(done, None)
                color[done] = BLACK
                continue
            frames[-1] = (adj, i + 1)
            dep = adj[i]
            c = color.get(dep, WHITE)
            if c == GREY:
                idx = pos.get(dep, 0)
                cyc_keys = path[idx:] + [dep]
                sig = tuple(sorted(set(cyc_keys)))
                if sig not in seen_sig:
                    seen_sig.add(sig)
                    cycles.append([display[k] for k in cyc_keys])
            elif c == WHITE:
                color[dep] = GREY
                pos[dep] = len(path)
                path.append(dep)
                frames.append((deps[dep], 0))
    return cycles


def topo_order(nodes: list[dict]) -> list[str]:
    """Kahn 拓扑排序，前置排在被依赖者前面（内部 casefold 键，返回原始展示 UID）。"""
    by_key, display = _display_map(nodes)
    indeg: dict[str, int] = {k: 0 for k in by_key}
    edges: dict[str, list[str]] = {k: [] for k in by_key}
    seen_edge: set[tuple[str, str]] = set()
    for k, mod in by_key.items():
        for _orig, dkey, _req, _mv in _dep_ids(mod):
            if dkey in by_key and dkey != k and (dkey, k) not in seen_edge:
                seen_edge.add((dkey, k))
                edges[dkey].append(k)
                indeg[k] += 1

    ready = sorted([k for k, d in indeg.items() if d == 0], key=lambda k: display[k].lower())
    order: list[str] = []
    while ready:
        k = ready.pop(0)
        order.append(k)
        for nxt in sorted(edges[k], key=lambda x: display[x].lower()):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
        ready.sort(key=lambda x: display[x].lower())

    done = set(order)
    left = [k for k in by_key if k not in done]
    if left:
        order.extend(sorted(left, key=lambda x: display[x].lower()))
    return [display[k] for k in order]


# --------------------------- 文件冲突 ---------------------------
# 文件清单缓存：深度体检每次全量 os.walk 是最慢的一步。
# 签名对整棵子树做内容指纹（相对路径 + 大小 + mtime_ns 的 sha1），嵌套子目录里
# 增删改文件都会变；TTL 用单调时钟（time.monotonic），系统改时间不会让缓存卡住。
# 上限 256 个 mod 且总路径数有界，LRU 淘汰。
_FILE_MAP_CACHE: "OrderedDict[tuple, tuple[float, set[str], bool, int]]" = OrderedDict()
_FILE_MAP_TTL = 120.0
_FILE_MAP_MAX = 256
_FILE_MAP_MAX_PATHS = 200000
_FILE_MAP_LOCK = threading.RLock()


def _root_key(root: Path) -> str:
    try:
        return os.path.normcase(str(root.resolve()))
    except OSError:
        return os.path.normcase(str(root))


def _file_map_sig(mod: dict, root: Path) -> tuple | None:
    try:
        st = root.stat()
    except OSError:
        return None
    h = hashlib.sha1()
    count = 0
    try:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            filenames.sort()
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                try:
                    stf = os.lstat(full)
                except OSError:
                    continue
                rel = os.path.relpath(full, root).replace("\\", "/").lower()
                h.update(rel.encode("utf-8", "surrogatepass"))
                h.update(b"\x00")
                h.update(str((stf.st_size, stf.st_mtime_ns)).encode("ascii"))
                h.update(b"\n")
                count += 1
    except OSError:
        return None
    return (
        _root_key(root),
        st.st_mtime_ns,
        int(mod.get("size_bytes") or 0),
        count,
        h.hexdigest(),
    )


def clear_file_map_cache() -> None:
    with _FILE_MAP_LOCK:
        _FILE_MAP_CACHE.clear()


def _total_paths_locked() -> int:
    return sum(int(v[3]) for v in _FILE_MAP_CACHE.values())


def _mod_file_map(mod: dict) -> tuple[set[str], bool]:
    raw = str(mod.get("path") or "").strip()
    if not raw:
        # 空 path 绝不能变成 Path('.') 去 walk 当前目录（L22）
        return set(), False
    root = Path(raw)
    if not root.is_dir():
        return set(), False
    sig = _file_map_sig(mod, root)
    if sig is not None:
        with _FILE_MAP_LOCK:
            hit = _FILE_MAP_CACHE.get(sig)
            if hit is not None and time.monotonic() - hit[0] < _FILE_MAP_TTL:
                _FILE_MAP_CACHE.move_to_end(sig)
                return set(hit[1]), hit[2]
    files, truncated = _mod_file_map_uncached(mod)
    if sig is not None:
        # walk 之后再算一遍签名，期间有改动就不写缓存（M27）
        sig2 = _file_map_sig(mod, root)
        if sig2 == sig:
            with _FILE_MAP_LOCK:
                _FILE_MAP_CACHE[sig] = (time.monotonic(), set(files), truncated, len(files))
                _FILE_MAP_CACHE.move_to_end(sig)
                while _FILE_MAP_CACHE and (
                    len(_FILE_MAP_CACHE) > _FILE_MAP_MAX
                    or _total_paths_locked() > _FILE_MAP_MAX_PATHS
                ):
                    _FILE_MAP_CACHE.popitem(last=False)
    return files, truncated


def _mod_file_map_uncached(mod: dict) -> tuple[set[str], bool]:
    raw = str(mod.get("path") or "").strip()
    files: set[str] = set()
    if not raw:
        return files, False
    root = Path(raw)
    if not root.is_dir():
        return files, False
    truncated = False
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames):
            if len(files) >= _MAX_FILES_PER_MOD:
                truncated = True
                break
            low = fn.lower()
            if low in _IGNORE_NAMES:
                continue
            rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/").lower()
            if rel.startswith(_IGNORE_PREFIX):
                continue
            files.add(rel)
        if truncated:
            break
    return files, truncated


def file_conflicts(nodes: list[dict], *, limit_paths: int = 6) -> list[dict]:
    """两个 mod 提供同一相对路径 -> file_conflict。反向索引，O(文件总数)。"""
    index: dict[str, list[str]] = {}
    truncated_mods: list[str] = []
    for mod in nodes:
        files, truncated = _mod_file_map(mod)
        if truncated:
            truncated_mods.append(mod.get("name") or mod.get("folder") or mod.get("unique_id"))
        for rel in files:
            index.setdefault(rel, []).append(mod.get("folder") or mod.get("unique_id") or "?")

    pairs: dict[tuple[str, str], list[str]] = {}
    for rel, folders in index.items():
        if len(folders) < 2:
            continue
        uniq = sorted(set(folders))
        for i in range(len(uniq)):
            for j in range(i + 1, len(uniq)):
                pairs.setdefault((uniq[i], uniq[j]), []).append(rel)

    issues: list[dict] = []
    for (a, b), paths in sorted(pairs.items()):
        paths.sort()
        issues.append(
            {
                "severity": SEV_WARN,
                "kind": "file_conflict",
                "title": "文件互相覆盖",
                "detail": "%s 与 %s 有 %d 个同名文件，后加载的会盖掉前一个" % (a, b, len(paths)),
                "folders": [a, b],
                "paths": paths[:limit_paths],
                "more_paths": max(0, len(paths) - limit_paths),
                "action": "disable",
                "action_hint": "确认只需要其中一个后，禁用另一个",
            }
        )
    if truncated_mods:
        issues.append(
            {
                "severity": SEV_INFO,
                "kind": "scan_truncated",
                "title": "部分模组文件太多，未全量比对",
                "detail": "超过 %d 个文件，只比对了前 %d 个：%s"
                % (_MAX_FILES_PER_MOD, _MAX_FILES_PER_MOD, "、".join(truncated_mods[:5])),
                "folders": [],
                "action": "none",
                "action_hint": "",
            }
        )
    return issues


# --------------------------- 主入口 ---------------------------
def analyze(
    mods: list[dict],
    *,
    include_files: bool = False,
    include_disabled: bool = False,
) -> dict:
    """返回 {issues, order, cycles, counts, health}。"""
    all_mods = [m for m in (mods or []) if isinstance(m, dict)]
    nodes = _enabled(all_mods)
    by_id, display = _display_map(nodes)
    issues: list[dict] = []

    # 1) 重复 UniqueID（不区分大小写；禁用的也算——重新启用时会撞）
    seen: "OrderedDict[str, list[dict]]" = OrderedDict()
    for m in all_mods:
        uid = str(m.get("unique_id") or "").strip()
        if not uid:
            continue
        if not include_disabled and not m.get("enabled"):
            continue
        seen.setdefault(_ukey(uid), []).append(m)

    for key, group in seen.items():
        if len(group) < 2:
            continue
        # 第一个是 SMAPI 实际会加载的
        shown_uid = str(group[0].get("unique_id") or "").strip()
        folders = [m.get("folder") or "?" for m in group]
        names = [m.get("name") or "?" for m in group]
        issues.append(
            {
                "severity": SEV_ERROR,
                "kind": "duplicate_id",
                "title": "UniqueID 重复",
                "detail": "%s 被 %d 个模组同时使用（不区分大小写）：%s。SMAPI 只会加载其中一个，另一个静默失效。"
                % (shown_uid, len(group), "、".join(folders)),
                "mods": names,
                "folders": folders,
                "action": "remove_duplicate",
                "action_hint": "保留一个，删除或禁用其余的",
            }
        )

    # 2) 缺失依赖 + 版本约束
    for m in nodes:
        for dep_raw, dep, required, min_ver in _dep_ids(m):
            if dep in _BUILTIN_KEYS:
                continue
            target = by_id.get(dep)
            if target is None:
                if required:
                    issues.append(
                        {
                            "severity": SEV_ERROR,
                            "kind": "missing_dependency",
                            "title": "缺少前置",
                            "detail": "%s 需要 %s，但没装或者被禁用了" % (m.get("name"), dep_raw),
                            "mods": [m.get("name") or ""],
                            "folders": [m.get("folder") or ""],
                            "missing": dep_raw,
                            "action": "install_dependency",
                            "action_hint": "装上 %s 后重新检查" % dep_raw,
                        }
                    )
                else:
                    issues.append(
                        {
                            "severity": SEV_INFO,
                            "kind": "missing_optional",
                            "title": "可选的联动模组没装",
                            "detail": "%s 提到 %s（非必需），没装也能跑" % (m.get("name"), dep_raw),
                            "mods": [m.get("name") or ""],
                            "folders": [m.get("folder") or ""],
                            "missing": dep_raw,
                            "action": "none",
                            "action_hint": "",
                        }
                    )
                continue
            if min_ver and is_outdated(target.get("version"), min_ver):
                issues.append(
                    {
                        "severity": SEV_WARN,
                        "kind": "version_too_old",
                        "title": "前置版本太低",
                        "detail": "%s 要求 %s ≥ %s，当前装的是 %s"
                        % (
                            m.get("name"),
                            display.get(dep, dep_raw),
                            min_ver,
                            target.get("version") or "未知",
                        ),
                        "mods": [m.get("name") or "", target.get("name") or ""],
                        "folders": [m.get("folder") or "", target.get("folder") or ""],
                        "action": "update",
                        "action_hint": "更新到 %s 或更高版本" % min_ver,
                    }
                )

    # 3) 循环依赖
    cycles = find_cycles(nodes)
    for cyc in cycles:
        by_key = {_ukey(u): u for u in cyc}
        targets = [by_id[k] for k in by_key if k in by_id]
        names = [by_id[k].get("name") or by_key[k] for k in by_key if k in by_id]
        issues.append(
            {
                "severity": SEV_ERROR,
                "kind": "circular_dependency",
                "title": "循环依赖",
                "detail": " → ".join(names) + " 互相要求对方先加载，SMAPI 会随机加载其中一个",
                "folders": [t.get("folder") or "" for t in targets],
                "action": "disable",
                "action_hint": "禁用一个打破环",
            }
        )

    # 4) 文件冲突（可选，比较慢）
    if include_files:
        issues.extend(file_conflicts(nodes))

    # 5) 没有 manifest / manifest 损坏的目录也提醒一句（带原因）
    for m in all_mods:
        if m.get("has_manifest") is False:
            folder = m.get("folder") or "?"
            reason = str(m.get("reason") or "")
            detail = reason if reason else "%s 里没有可用的 manifest.json" % folder
            if reason == "manifest.json 不是合法 JSON（SMAPI 会跳过它）":
                detail = "%s 的 %s" % (folder, reason)
            elif reason == "没有 manifest.json，SMAPI 不会加载它":
                detail = "%s 里%s" % (folder, reason)
            elif reason and not reason.startswith(folder):
                detail = "%s：%s" % (folder, reason)
            issues.append(
                {
                    "severity": SEV_WARN,
                    "kind": "bad_manifest",
                    "title": "目录结构不对",
                    "detail": detail,
                    "folders": [m.get("folder") or ""],
                    "action": "none",
                    "action_hint": "",
                }
            )
        # 6) 有 manifest 但没有 UniqueID：SMAPI 不会加载它（M28）
        elif not str(m.get("unique_id") or "").strip():
            folder = m.get("folder") or "?"
            issues.append(
                {
                    "severity": SEV_ERROR,
                    "kind": "missing_unique_id",
                    "title": "缺少 UniqueID",
                    "detail": "%s 的 manifest.json 没有 UniqueID，SMAPI 不会加载它" % folder,
                    "mods": [m.get("name") or folder],
                    "folders": [folder],
                    "action": "none",
                    "action_hint": "联系模组作者补上 UniqueID，或换一个版本",
                }
            )

    counts = {SEV_ERROR: 0, SEV_WARN: 0, SEV_INFO: 0}
    for it in issues:
        counts[it["severity"]] = counts.get(it["severity"], 0) + 1

    penalty = sum(_SEV_WEIGHT.get(it["severity"], 1) for it in issues)
    health = max(0, 100 - penalty)

    order = topo_order(nodes)
    order_rows = []
    for uid_text in order:
        m = by_id.get(_ukey(uid_text))
        if m is None:
            continue
        order_rows.append(
            {
                "unique_id": str(m.get("unique_id") or uid_text),
                "name": m.get("name") or uid_text,
                "folder": m.get("folder") or "",
            }
        )
    return {
        "issues": issues,
        "order": order_rows,
        "cycles": cycles,
        "counts": counts,
        "health": health,
        "mods": len(nodes),
    }
