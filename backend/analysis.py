"""依赖解析与冲突检测。

移植 SVL 的 ModConflictAnalyzer 思路，但按 SMAPI manifest 的实际语义重写：

  - 缺失前置（required 才报错，optional 只提示）
  - 版本约束（Dependencies[].MinimumVersion）
  - 循环依赖（DFS 三色标记，能把环整条列出来）
  - 重复 UniqueID（SMAPI 只会加载先扫到的那个，后一个静默失效）
  - 文件冲突（两个 mod 提供同一个相对路径）
  - 加载顺序（Kahn 拓扑排序，方便排查"谁先加载"导致的问题）

纯函数，不写盘。调用方把 mods.scan() 的列表丢进来就行。
"""
from __future__ import annotations

import os
import re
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
# 早先这里把手抖一并列了 ContentPatcher 等常见前置，结果所有「CP 版本太低」都被静默跳过，
# 那才是玩家最常踩的坑，必须检查。
BUILTIN_IDS = {
    "Pathoschild.SMAPI",
}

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


# --------------------------- 版本 ---------------------------
def parse_version(text: Any) -> tuple[tuple[int, ...], tuple]:
    """'1.2.3-beta.1' -> ((1,2,3,0), ((0,1),))。release 的 prerelease 段为空。"""
    s = str(text or "").strip().lower()
    if s.startswith("v"):
        s = s[1:]
    main, _, pre = s.partition("-")
    nums = [int(x) for x in re.findall(r"\d+", main)][:4]
    while len(nums) < 4:
        nums.append(0)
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
    return [m for m in mods if m.get("enabled") and m.get("unique_id")]


def _dep_ids(mod: dict) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []
    for d in mod.get("dependencies") or []:
        uid = str(d.get("unique_id") or "").strip()
        if not uid:
            continue
        out.append((uid, bool(d.get("required", True)), str(d.get("minimum_version") or "")))
    return out


def find_cycles(nodes: list[dict]) -> list[list[str]]:
    """三色 DFS 找回边，返回每个环的 UniqueID 序列（含回到起点的闭合）。"""
    by_id = {m["unique_id"]: m for m in nodes}
    WHITE, GREY, BLACK = 0, 1, 2
    color: dict[str, int] = {uid: WHITE for uid in by_id}
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_sig: set[tuple[str, ...]] = set()

    def visit(uid: str) -> None:
        color[uid] = GREY
        stack.append(uid)
        for dep, _req, _mv in _dep_ids(by_id[uid]):
            if dep not in by_id:
                continue
            if color[dep] == GREY:
                idx = stack.index(dep)
                cyc = stack[idx:] + [dep]
                # 同一个环从不同起点会重复命中，用排序后的签名去重
                sig = tuple(sorted(set(cyc)))
                if sig not in seen_sig:
                    seen_sig.add(sig)
                    cycles.append(cyc)
            elif color[dep] == WHITE:
                visit(dep)
        stack.pop()
        color[uid] = BLACK

    for uid in by_id:
        if color[uid] == WHITE:
            visit(uid)
    return cycles


def topo_order(nodes: list[dict]) -> list[str]:
    """Kahn 拓扑排序，前置排在被依赖者前面。有环时环上节点按名字补在末尾。"""
    by_id = {m["unique_id"]: m for m in nodes}
    indeg: dict[str, int] = {uid: 0 for uid in by_id}
    edges: dict[str, list[str]] = {uid: [] for uid in by_id}
    for uid, mod in by_id.items():
        for dep, _req, _mv in _dep_ids(mod):
            if dep in by_id and dep != uid:
                edges[dep].append(uid)
                indeg[uid] += 1

    ready = sorted([uid for uid, d in indeg.items() if d == 0], key=str.lower)
    order: list[str] = []
    while ready:
        uid = ready.pop(0)
        order.append(uid)
        for nxt in sorted(edges[uid], key=str.lower):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
        ready.sort(key=str.lower)

    left = [uid for uid in by_id if uid not in set(order)]
    if left:
        order.extend(sorted(left, key=str.lower))
    return order


# --------------------------- 文件冲突 ---------------------------
# 文件清单缓存：深度体检每次全量 os.walk 是最慢的一步。签名用
# (路径, 根目录 mtime, scan 给的 size_bytes)：增删文件会动根目录 mtime
# 或总大小；只改文件内容不改大小/根 mtime 的情况靠 TTL 兜底（2 分钟）。
# 上限 256 个 mod，LRU 淘汰，内存有界。
_FILE_MAP_CACHE: "OrderedDict[tuple, tuple[float, set[str], bool]]" = OrderedDict()
_FILE_MAP_TTL = 120.0
_FILE_MAP_MAX = 256


def _file_map_sig(mod: dict, root: Path) -> tuple | None:
    try:
        return (str(root), root.stat().st_mtime_ns, int(mod.get("size_bytes") or 0))
    except OSError:
        return None


def clear_file_map_cache() -> None:
    _FILE_MAP_CACHE.clear()


def _mod_file_map(mod: dict) -> tuple[set[str], bool]:
    root = Path(str(mod.get("path") or ""))
    sig = _file_map_sig(mod, root) if root.is_dir() else None
    if sig is not None:
        hit = _FILE_MAP_CACHE.get(sig)
        if hit is not None and time.time() - hit[0] < _FILE_MAP_TTL:
            _FILE_MAP_CACHE.move_to_end(sig)
            return set(hit[1]), hit[2]
    files, truncated = _mod_file_map_uncached(mod)
    if sig is not None:
        _FILE_MAP_CACHE[sig] = (time.time(), set(files), truncated)
        _FILE_MAP_CACHE.move_to_end(sig)
        while len(_FILE_MAP_CACHE) > _FILE_MAP_MAX:
            _FILE_MAP_CACHE.popitem(last=False)
    return files, truncated


def _mod_file_map_uncached(mod: dict) -> tuple[set[str], bool]:
    root = Path(str(mod.get("path") or ""))
    files: set[str] = set()
    if not root.is_dir():
        return files, False
    truncated = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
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
    all_mods = list(mods or [])
    nodes = _enabled(all_mods)
    by_id: dict[str, dict] = {}
    issues: list[dict] = []

    # 1) 重复 UniqueID（全量查，禁用的也算——重新启用时会撞）
    seen: dict[str, list[dict]] = {}
    for m in all_mods:
        uid = str(m.get("unique_id") or "").strip()
        if not uid:
            continue
        if not include_disabled and not m.get("enabled"):
            continue
        seen.setdefault(uid, []).append(m)

    for uid, group in seen.items():
        if len(group) < 2:
            continue
        # 第一个是 SMAPI 实际会加载的
        folders = [m.get("folder") or "?" for m in group]
        names = [m.get("name") or "?" for m in group]
        issues.append(
            {
                "severity": SEV_ERROR,
                "kind": "duplicate_id",
                "title": "UniqueID 重复",
                "detail": "%s 被 %d 个模组同时使用：%s。SMAPI 只会加载其中一个，另一个静默失效。"
                % (uid, len(group), "、".join(folders)),
                "mods": names,
                "folders": folders,
                "action": "remove_duplicate",
                "action_hint": "保留一个，删除或禁用其余的",
            }
        )

    # 建立 id -> 首个启用实例
    for m in nodes:
        by_id.setdefault(m["unique_id"], m)

    # 2) 缺失依赖 + 版本约束
    for m in nodes:
        for dep, required, min_ver in _dep_ids(m):
            if dep in BUILTIN_IDS:
                continue
            target = by_id.get(dep)
            if target is None:
                if required:
                    issues.append(
                        {
                            "severity": SEV_ERROR,
                            "kind": "missing_dependency",
                            "title": "缺少前置",
                            "detail": "%s 需要 %s，但没装或者被禁用了" % (m.get("name"), dep),
                            "mods": [m.get("name") or ""],
                            "folders": [m.get("folder") or ""],
                            "missing": dep,
                            "action": "install_dependency",
                            "action_hint": "装上 %s 后重新检查" % dep,
                        }
                    )
                else:
                    issues.append(
                        {
                            "severity": SEV_INFO,
                            "kind": "missing_optional",
                            "title": "可选的联动模组没装",
                            "detail": "%s 提到 %s（非必需），没装也能跑" % (m.get("name"), dep),
                            "mods": [m.get("name") or ""],
                            "folders": [m.get("folder") or ""],
                            "missing": dep,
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
                            dep,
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
        names = [by_id[u].get("name") or u for u in cyc if u in by_id]
        issues.append(
            {
                "severity": SEV_ERROR,
                "kind": "circular_dependency",
                "title": "循环依赖",
                "detail": " → ".join(names) + " 互相要求对方先加载，SMAPI 会随机加载其中一个",
                "folders": [by_id[u].get("folder") or "" for u in cyc if u in by_id],
                "action": "disable",
                "action_hint": "禁用一个打破环",
            }
        )

    # 4) 文件冲突（可选，比较慢）
    if include_files:
        issues.extend(file_conflicts(nodes))

    # 5) 无 manifest 的目录也提醒一句
    for m in all_mods:
        if m.get("has_manifest") is False:
            issues.append(
                {
                    "severity": SEV_WARN,
                    "kind": "bad_manifest",
                    "title": "目录结构不对",
                    "detail": "%s 里没有可用的 manifest.json" % (m.get("folder") or "?"),
                    "folders": [m.get("folder") or ""],
                    "action": "none",
                    "action_hint": "",
                }
            )

    counts = {SEV_ERROR: 0, SEV_WARN: 0, SEV_INFO: 0}
    for it in issues:
        counts[it["severity"]] = counts.get(it["severity"], 0) + 1

    penalty = sum(_SEV_WEIGHT.get(it["severity"], 1) for it in issues)
    health = max(0, 100 - penalty)

    order = topo_order(nodes)
    return {
        "issues": issues,
        "order": [
            {
                "unique_id": uid,
                "name": by_id[uid].get("name") or uid,
                "folder": by_id[uid].get("folder") or "",
            }
            for uid in order
            if uid in by_id
        ],
        "cycles": cycles,
        "counts": counts,
        "health": health,
        "mods": len(nodes),
    }