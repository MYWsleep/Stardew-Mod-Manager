"""Mod 扫描、安装、启用/禁用、删除。"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import analysis, atomic, config, gamepath, zipsafe

MANIFEST_CANDIDATES = ("manifest.json",)
DISABLED_DIR_NAME = "Mods.disabled"
BACKUP_DIR_NAME = "Mods.backup"
MAX_MANIFEST_BYTES = 4 * 1024 * 1024

# 解压资源上限（H4）
ZIP_MAX_TOTAL = zipsafe.DEFAULT_MAX_TOTAL
ZIP_MAX_FILES = zipsafe.DEFAULT_MAX_FILES
ZIP_MAX_SINGLE = zipsafe.DEFAULT_MAX_SINGLE


def roots(game_path: str, mods_root: str = "") -> dict:
    """算出这套 Mod 的四个目录。

    默认（默认实例）：全部在游戏目录下，和旧版行为完全一致。
    实例模式：mods_root 指向实例自己的 Mods，禁用/备份目录跟着实例走，
    不往游戏目录里塞任何东西 —— 这样切实例就是换一个 --mods-path。
    """
    if mods_root:
        active = Path(mods_root)
        base = active.parent
        return {
            "mods": active,
            "disabled": base / DISABLED_DIR_NAME,
            "backup": base / BACKUP_DIR_NAME,
            "root": base,
        }
    root = Path(game_path)
    return {
        "mods": root / "Mods",
        "disabled": root / DISABLED_DIR_NAME,
        "backup": root / BACKUP_DIR_NAME,
        "root": root,
    }


def ensure_dirs(game_path: str, mods_root: str = "") -> dict:
    r = roots(game_path, mods_root)
    r["mods"].mkdir(parents=True, exist_ok=True)
    return r


# SMAPI 内置/官方 mod，不参与依赖缺失检查
BUILTIN_IDS = {
    "Pathoschild.SMAPI",
    "Pathoschild.ContentPatcher",
    "Pathoschild.FarmTypeManager",
    "Pathoschild.Automate",
    "Pathoschild.LookupAnything",
}


def _debug_log(msg: str) -> None:
    """debug.log：登记失败等不该打断主流程，但必须留痕（L9）。"""
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.DATA_DIR / "debug.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg + "\n")
    except Exception:
        pass


# --------------------------- 扫描 ---------------------------
MANIFEST_MISSING = "没有 manifest.json，SMAPI 不会加载它"
MANIFEST_BROKEN = "manifest.json 不是合法 JSON（SMAPI 会跳过它）"

# SMAPI 用 Json.NET 读 manifest，属性名不区分大小写（官方 ConsoleCommands 写的是
# "UniqueId" 而不是 "UniqueID"）。统一把常见字段名归一成规范写法，后面所有调用点
# 都能直接 .get("UniqueID")，扫描、体检、更新、整合包导入的行为保持一致。
_MANIFEST_KEY_ALIASES = {
    "name": "Name",
    "author": "Author",
    "version": "Version",
    "description": "Description",
    "uniqueid": "UniqueID",
    "entrydll": "EntryDll",
    "minimumapiversion": "MinimumApiVersion",
    "updatekeys": "UpdateKeys",
    "dependencies": "Dependencies",
    "contentpackfor": "ContentPackFor",
    "conflictresolution": "ConflictResolution",
    "manifestversion": "ManifestVersion",
}
_DEP_KEY_ALIASES = {
    "uniqueid": "UniqueID",
    "isrequired": "IsRequired",
    "minimumversion": "MinimumVersion",
}


def _canon_keys(obj: Any, aliases: dict[str, str]) -> Any:
    if not isinstance(obj, dict):
        return obj
    exact = set(aliases.values())
    out: dict = {}
    # 规范写法优先；同一个对象里同时出现多种大小写时不被后出现的覆盖。
    for k, v in obj.items():
        if k in exact:
            out[k] = v
    for k, v in obj.items():
        canon = aliases.get(str(k).casefold())
        if canon is not None and canon not in out:
            out[canon] = v
        elif k not in out:
            out[k] = v
    return out


def _normalize_manifest_keys(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    out = _canon_keys(data, _MANIFEST_KEY_ALIASES)
    deps = out.get("Dependencies")
    if isinstance(deps, list):
        out["Dependencies"] = [_canon_keys(d, _DEP_KEY_ALIASES) for d in deps]
    cpf = out.get("ContentPackFor")
    if isinstance(cpf, dict):
        out["ContentPackFor"] = _canon_keys(cpf, _DEP_KEY_ALIASES)
    return out


def _strip_json_noise(raw: str) -> str:
    """去掉 manifest.json 里的注释与尾随逗号（SMAPI 用的 Json.NET 能容忍这两种写法）。"""
    out: list[str] = []
    i, n = 0, len(raw)
    in_str = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt == "/":
                j = raw.find("\n", i)
                i = n if j < 0 else j + 1
                continue
            if nxt == "*":
                j = raw.find("*/", i + 2)
                i = n if j < 0 else j + 2
                out.append("\n")
                continue
        out.append(ch)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _loads_json(text: str):
    for candidate in (text, _strip_json_noise(text)):
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return None


def _read_manifest_ex(folder: Path) -> tuple[dict | None, str]:
    for name in MANIFEST_CANDIDATES:
        p = folder / name
        if not p.is_file():
            continue
        try:
            if p.stat().st_size > MAX_MANIFEST_BYTES:
                return None, MANIFEST_BROKEN
            raw = p.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError as e:
            return None, "manifest.json 读不出来：%s" % e
        data = _loads_json(raw)
        if isinstance(data, dict):
            return _normalize_manifest_keys(data), ""
        return None, MANIFEST_BROKEN
    return None, MANIFEST_MISSING


def _read_manifest(folder: Path) -> dict | None:
    data = _read_manifest_ex(folder)[0]
    return data if isinstance(data, dict) else None


def _dir_size(p: Path) -> int:
    total = 0
    try:
        for f in p.rglob("*"):
            if f.is_file():
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _nexus_id(update_keys: Any) -> int | None:
    keys = update_keys if isinstance(update_keys, list) else []
    for k in keys:
        if isinstance(k, str):
            m = re.fullmatch(r"(?i)nexus\s*:\s*(\d+)", k.strip())
            if m:
                return int(m.group(1))
    return None


def _cf_id(update_keys: Any) -> int | None:
    """manifest UpdateKeys 里的 CurseForge:<id>（SMAPI 支持的写法）。"""
    keys = update_keys if isinstance(update_keys, list) else []
    for k in keys:
        if isinstance(k, str):
            m = re.fullmatch(r"(?i)curseforge\s*:\s*(\d+)", k.strip())
            if m:
                return int(m.group(1))
    return None


# --------------------------- 来源登记 ---------------------------
# 键 = mods_root 规范化路径 + UniqueID（M24）：不同实例各自记各自的来源和版本。
# 旧文件的 {uid: {...}} 全局结构仍可读（当作 mods_root 为空的记录）。
SOURCES_FILE = config.DATA_DIR / "mod_sources.json"
_sources_cache: tuple[int, int, dict] | None = None
_SOURCES_LOCK = threading.RLock()


def _root_key(mods_root: str = "") -> str:
    if not mods_root:
        return ""
    try:
        return os.path.normcase(os.path.abspath(str(mods_root)))
    except Exception:
        return str(mods_root).casefold()


def _source_key(mods_root: str, uid: str) -> str:
    return _root_key(mods_root) + "|" + str(uid).strip().casefold()


def _parse_sources(raw) -> dict:
    entries: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return entries
    if isinstance(raw.get("entries"), dict):
        for k, v in raw["entries"].items():
            if isinstance(v, dict):
                entries[str(k)] = dict(v)
        return entries
    # 旧格式：{uid: {source, nexus_id, cf_id, cf_file_id}}
    for k, v in raw.items():
        if isinstance(v, dict) and any(x in v for x in ("source", "nexus_id", "cf_id", "cf_file_id")):
            entries["|" + str(k).strip().casefold()] = dict(v)
    return entries


def _load_sources() -> dict:
    global _sources_cache
    with _SOURCES_LOCK:
        try:
            st = SOURCES_FILE.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            _sources_cache = None
            return {}
        if _sources_cache is not None and _sources_cache[:2] == sig:
            return _sources_cache[2]
        entries = _parse_sources(atomic.read_json(SOURCES_FILE, {}))
        _sources_cache = (sig[0], sig[1], entries)
        return entries


def _save_sources(entries: dict) -> bool:
    global _sources_cache
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        atomic.write_json(SOURCES_FILE, {"version": 2, "entries": entries})
        try:
            st = SOURCES_FILE.stat()
            _sources_cache = (st.st_mtime_ns, st.st_size, entries)
        except OSError:
            _sources_cache = None
        return True
    except Exception as e:
        _debug_log(f"保存来源登记失败: {e}")
        _sources_cache = None
        return False


def _lookup_source(root_key: str, uid: str) -> dict:
    key_uid = str(uid or "").strip().casefold()
    if not key_uid:
        return {}
    entries = _load_sources()
    hit = entries.get((root_key + "|" + key_uid) if root_key else "")
    if isinstance(hit, dict):
        return hit
    # 兼容：调用方没带 mods_root 的旧记录（键为 |uid）
    hit = entries.get("|" + key_uid)
    return hit if isinstance(hit, dict) else {}


def record_source(unique_id: str, *, source: str = "", nexus_id: int = 0,
                  cf_id: int = 0, cf_file_id: int = 0, mods_root: str = "",
                  version: str = "") -> bool:
    """记下某个 mod 是从哪装的。返回是否写成功；失败记 debug.log，不抛异常。"""
    uid = str(unique_id or "").strip().casefold()
    if not uid or not (nexus_id or cf_id):
        return False
    src = str(source or "").strip().lower()
    try:
        with _SOURCES_LOCK:
            entries = dict(_load_sources())
            key = _source_key(mods_root, uid)
            entry = dict(entries.get(key) or {})
            old_source = str(entry.get("source") or "")
            if src:
                if old_source and old_source != src:
                    # 来源切换：清掉另一来源的陈旧 ID（M23）
                    if src == "nexus":
                        entry.pop("cf_id", None)
                        entry.pop("cf_file_id", None)
                    elif src == "curseforge":
                        entry.pop("nexus_id", None)
                entry["source"] = src
            if nexus_id:
                entry["nexus_id"] = int(nexus_id)
            if cf_id:
                entry["cf_id"] = int(cf_id)
            if cf_file_id:
                entry["cf_file_id"] = int(cf_file_id)
            if version:
                entry["version"] = str(version)
            elif "version" not in entry:
                entry["version"] = ""
            entries[key] = entry
            ok = _save_sources(entries)
            if not ok:
                _debug_log(f"登记来源失败 uid={uid} source={src}")
            return ok
    except Exception as e:
        _debug_log(f"登记来源异常 uid={uid}: {e}")
        return False


def forget_source(unique_id: str, mods_root: str = "") -> bool:
    """手工 zip 覆盖/来源不明时清掉旧登记，避免导出时带错 ID（M24）。"""
    uid = str(unique_id or "").strip().casefold()
    if not uid:
        return True
    try:
        with _SOURCES_LOCK:
            entries = dict(_load_sources())
            changed = False
            for key in (_source_key(mods_root, uid) if mods_root else "", "|" + uid):
                if key and key in entries:
                    entries.pop(key, None)
                    changed = True
            if changed:
                return _save_sources(entries)
            return True
    except Exception as e:
        _debug_log(f"清除来源登记失败 uid={uid}: {e}")
        return False


def _norm_mod(manifest: dict, folder: Path, enabled: bool, root_key: str = "") -> dict:
    deps = manifest.get("Dependencies") or []
    dep_list = []
    if isinstance(deps, list):
        for d in deps:
            if isinstance(d, dict) and d.get("UniqueID"):
                dep_list.append(
                    {
                        "unique_id": d.get("UniqueID"),
                        "required": bool(d.get("IsRequired", True)),
                        "minimum_version": d.get("MinimumVersion") or "",
                    }
                )
    nexus_id = _nexus_id(manifest.get("UpdateKeys"))
    cf_id = _cf_id(manifest.get("UpdateKeys"))
    uid = str(manifest.get("UniqueID") or "").strip()
    reg = _lookup_source(root_key, uid)
    if reg:
        # 登记的版本和当前 manifest 版本对不上 → 认为来源不明，不沿用旧 ID
        rv = str(reg.get("version") or "").strip().casefold()
        mv = str(manifest.get("Version") or "").strip().casefold()
        if rv and mv and rv != mv:
            reg = {}
    if not isinstance(reg, dict):
        reg = {}
    if not nexus_id and reg.get("nexus_id"):
        try:
            nexus_id = int(reg["nexus_id"])
        except (TypeError, ValueError):
            nexus_id = None
    if not cf_id and reg.get("cf_id"):
        try:
            cf_id = int(reg["cf_id"])
        except (TypeError, ValueError):
            cf_id = None
    source = str(reg.get("source") or "")
    if source not in ("nexus", "curseforge"):
        source = "nexus" if nexus_id else ("curseforge" if cf_id else "")
    try:
        cf_file_id = int(reg.get("cf_file_id") or 0)
    except (TypeError, ValueError):
        cf_file_id = 0
    return {
        "folder": folder.name,
        "path": str(folder),
        "name": manifest.get("Name") or folder.name,
        "author": manifest.get("Author") or "",
        "version": manifest.get("Version") or "",
        "description": (manifest.get("Description") or "").replace("\n", " ").strip(),
        "unique_id": uid,
        "entry_dll": manifest.get("EntryDll") or "",
        "min_api": manifest.get("MinimumApiVersion") or "",
        "update_keys": manifest.get("UpdateKeys") or [],
        "nexus_id": nexus_id,
        "cf_id": cf_id,
        "cf_file_id": cf_file_id,
        "source": source,
        "dependencies": dep_list,
        "enabled": enabled,
        "size_bytes": _dir_size(folder),
        "has_manifest": True,
    }


def scan(game_path: str, mods_root: str = "", *, analyze_files: bool = False) -> dict:
    """扫描 Mods 与 Mods.disabled，返回列表与统计。

    mods_root 为空时走游戏目录（默认实例）；给了就扫那个实例的 Mods。
    analyze_files=True 会额外做文件级冲突比对（慢，界面上按需触发）。
    """
    if not game_path and not mods_root:
        return {
            "mods": [],
            "broken": [],
            "total": 0,
            "enabled": 0,
            "disabled": 0,
            "issues": [],
            "report": {"issues": [], "counts": {"error": 0, "warn": 0, "info": 0}, "health": 100},
        }

    r = roots(game_path, mods_root)
    active_dir = r["mods"]
    disabled_dir = r["disabled"]
    root_key = _root_key(str(active_dir))

    mods: list[dict] = []
    broken: list[dict] = []

    def walk(base: Path, enabled: bool) -> None:
        if not base.exists():
            return
        for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            if entry.name.startswith("."):
                continue
            manifest, reason = _read_manifest_ex(entry)
            if manifest is None:
                broken.append(
                    {
                        "folder": entry.name,
                        "path": str(entry),
                        "enabled": enabled,
                        "size_bytes": _dir_size(entry),
                        "reason": reason,
                        "kind": "missing_manifest" if reason == MANIFEST_MISSING else "bad_manifest",
                        "has_manifest": False,
                        "unique_id": "",
                        "dependencies": [],
                    }
                )
                continue
            mods.append(_norm_mod(manifest, entry, enabled, root_key))

    walk(active_dir, True)
    walk(disabled_dir, False)

    # broken（缺/坏 manifest）也交给体检，否则 bad_manifest 永远报不出来（M28）
    report = analysis.analyze(mods + broken, include_files=analyze_files)

    # 兼容旧结构：前端和缓存里还在按 type/mod/folder/detail 读
    issues: list[dict] = []
    for it in report["issues"]:
        issues.append(
            {
                "type": it["kind"],
                "severity": it["severity"],
                "mod": (it.get("mods") or [it.get("title", "")])[0] or "",
                "folder": "、".join(it.get("folders") or []),
                "detail": it.get("detail", ""),
            }
        )

    return {
        "mods": mods,
        "broken": broken,
        "total": len(mods) + len(broken),
        "enabled": sum(1 for m in mods if m["enabled"]) + sum(1 for b in broken if b["enabled"]),
        "disabled": sum(1 for m in mods if not m["enabled"]) + sum(1 for b in broken if not b["enabled"]),
        "issues": issues,
        "report": report,
        "mods_root": str(active_dir),
    }


# --------------------------- 安装 ---------------------------
def _find_mod_roots(extracted: Path) -> list[Path]:
    """在解压目录中找到所有含 manifest.json 的文件夹。"""
    roots: list[Path] = []
    if (extracted / "manifest.json").is_file():
        roots.append(extracted)
        return roots
    for manifest in sorted(extracted.rglob("manifest.json")):
        parent = manifest.parent
        # 跳过明显的嵌套重复
        if any(parent != r and r in parent.parents for r in roots):
            continue
        roots.append(parent)
    # 若某个 root 的父级也是 root，只保留最外层
    top: list[Path] = []
    for r in roots:
        if any(other != r and other in r.parents for other in roots):
            continue
        top.append(r)
    return sorted(set(top))


_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def _safe_target_name(mods_root: Path, name: str) -> str:
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ") or "Mod"
    if base.split(".")[0].upper() in _RESERVED_NAMES:
        base = "_" + base
    base = base[:120].rstrip(". ") or "Mod"
    target = base
    i = 2
    while _name_taken(mods_root, target):
        target = f"{base} ({i})"
        i += 1
    return target


def _name_taken(parent: Path, name: str) -> bool:
    cand = parent / name
    try:
        if cand.exists() or cand.is_symlink():
            return True
        if os.name == "nt":
            return False
        # 非 Windows 文件系统大小写敏感：按 casefold 再查一遍，保证可移植
        low = name.casefold()
        return any(p.name.casefold() == low for p in parent.iterdir())
    except OSError:
        return False


def _uid_key(value: Any) -> str:
    return str(value or "").strip().casefold()


def _find_installs_by_uid(r: dict, uid: str) -> list[Path]:
    """在 Mods 与 Mods.disabled 顶层找同一个 UniqueID 的已安装版本。"""
    key = _uid_key(uid)
    if not key:
        return []
    found: list[Path] = []
    seen: set[str] = set()
    for base_key in ("mods", "disabled"):
        base = r[base_key]
        try:
            entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            manifest = _read_manifest(entry)
            if not manifest or _uid_key(manifest.get("UniqueID")) != key:
                continue
            path_key = os.path.normcase(os.path.abspath(str(entry)))
            if path_key in seen:
                continue
            seen.add(path_key)
            found.append(entry)
    return found


def _unique_backup_path(backup_root: Path, name: str, stamp: str) -> Path:
    cand = backup_root / f"{name}_{stamp}"
    i = 2
    while cand.exists() or cand.is_symlink():
        cand = backup_root / f"{name}_{stamp} ({i})"
        i += 1
    return cand


def _backup_existing(folder: Path, backup_root: Path, stamp: str) -> Path:
    backup_root.mkdir(parents=True, exist_ok=True)
    target = _unique_backup_path(backup_root, folder.name, stamp)
    os.replace(folder, target)
    return target


def _install_tree(r: dict, src_dir: Path, uid: str = "", *, preferred_root: Path | None = None,
                  backup: bool = True, folder_hint: str = "", follow_root: bool = False) -> tuple[Path, list[str]]:
    """把 src_dir 原子装成一个 Mod：同 UniqueID 原位替换，多余副本在新版换入成功后再处理（L8）。

    返回 (目标目录, 警告列表)。失败会抛异常，旧版保持原样。
    """
    existing = _find_installs_by_uid(r, uid) if uid else []
    warnings: list[str] = []
    if existing:
        if follow_root and preferred_root is not None:
            # 整合包导入：启用/禁用状态跟清单走；若旧副本在另一个目录，
            # 先装到目标目录，再在同一次操作里把旧目录的副本移走。
            preferred_root.mkdir(parents=True, exist_ok=True)
            dest = preferred_root / existing[0].name
            dest_key = os.path.normcase(os.path.abspath(str(dest)))
            extras = [p for p in existing if os.path.normcase(os.path.abspath(str(p))) != dest_key]
        else:
            dest = existing[0]
            extras = existing[1:]
    else:
        target_root = preferred_root or r["mods"]
        target_root.mkdir(parents=True, exist_ok=True)
        dest = target_root / _safe_target_name(target_root, folder_hint or src_dir.name)
        extras = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dest: Path | None = None
    if backup and dest.exists():
        backup_root = r["backup"]
        backup_root.mkdir(parents=True, exist_ok=True)
        backup_dest = _unique_backup_path(backup_root, dest.name, stamp)
    # 先完整拷到暂存目录，再换入；旧版作为备份保留在 Mods.backup
    atomic.copy_tree_atomic(src_dir, dest, backup_to=backup_dest)
    # 新版已经就位，再处理同一 UniqueID 的多余旧副本
    for extra in extras:
        if not extra.exists():
            continue
        try:
            if backup:
                _backup_existing(extra, r["backup"], stamp)
            else:
                atomic.remove_tree(extra)
                if extra.exists():
                    warnings.append(f"旧副本被占用，删不掉：{extra}")
        except Exception as e:
            warnings.append(f"旧副本处理失败 {extra.name}：{e}")
    return dest, warnings


def install_zip(game_path: str, zip_path: str, *, backup: bool = True, mods_root: str = "",
                source_meta: dict | None = None, enabled: bool = True,
                follow_root: bool = False) -> dict:
    """解压并安装一个 mod zip。返回安装结果。"""
    if not mods_root and not gamepath.is_valid_game_dir(game_path):
        return {"ok": False, "error": "游戏路径无效"}
    src = Path(zip_path)
    if not src.exists():
        return {"ok": False, "error": f"文件不存在：{zip_path}"}

    r = ensure_dirs(game_path, mods_root)
    # enabled=False：按整合包清单把新装/更新的模组装进 Mods.disabled。
    # follow_root=True：已有同 UniqueID 的模组也按目标目录迁移启用状态（整合包导入）；
    # 普通下载/更新保持用户本地的启用/禁用状态不变。
    dest_root = r["mods"] if enabled else r["disabled"]
    meta_root = r["mods"]
    installed: list[dict] = []
    errors: list[str] = []
    warnings: list[str] = []

    with tempfile.TemporaryDirectory(prefix="smm_") as tmp:
        tmpdir = Path(tmp)
        try:
            with zipsafe.open_zip(src) as zf:
                infos = zipsafe.check_zip(
                    zf, max_total=ZIP_MAX_TOTAL, max_files=ZIP_MAX_FILES, max_single=ZIP_MAX_SINGLE)
                zipsafe.extract_members(
                    zf, tmpdir, infos=infos, max_total=ZIP_MAX_TOTAL,
                    max_files=ZIP_MAX_FILES, max_single=ZIP_MAX_SINGLE)
        except zipfile.BadZipFile:
            return {"ok": False, "error": "不是有效的 zip 文件"}
        except (zipsafe.ZipLimitError, zipsafe.ZipUnsafeError) as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"解压失败：{e}"}

        roots_found = _find_mod_roots(tmpdir)
        if not roots_found:
            # 先判断它是不是安装器（SMAPI / 各种 *.exe 安装包）
            installers = []
            for dp, _dn, fn in os.walk(tmpdir):
                depth = dp[len(str(tmpdir)):].count(os.sep)
                if depth > 2:
                    continue
                for f in fn:
                    if f.lower().endswith((".bat", ".exe", ".sh", ".command")):
                        installers.append(f)
            if installers:
                return {
                    "ok": False,
                    "error": (
                        "这是一个安装器（含 %s），不是 mod 包，不能直接装进 Mods。"
                        "请手动运行安装器，或者下载 mod 本体 zip。" % installers[0]
                    ),
                    "installer": installers[:3],
                }
            # 没有 manifest，整体放进一个文件夹（兜底）
            single = _safe_target_name(dest_root, src.stem)
            dest = dest_root / single
            atomic.copy_tree_atomic(tmpdir, dest)
            return {
                "ok": True,
                "installed": [
                    {
                        "folder": single,
                        "name": src.stem,
                        "note": "未检测到 manifest.json，已原样放入 Mods",
                    }
                ],
                "errors": [],
                "warnings": ["这个压缩包里的 mod 没有 manifest.json，需要你手动确认它是否需要手动安装"],
            }

        for root in roots_found:
            manifest = _read_manifest(root)
            display = (manifest or {}).get("Name") or root.name
            uid = (manifest or {}).get("UniqueID") or ""
            try:
                # 已有同 UniqueID：原位置（Mods 或 Mods.disabled）替换，保留启用/禁用状态
                dest, warns = _install_tree(
                    r, root, str(uid), preferred_root=dest_root, backup=backup,
                    folder_hint=root.name, follow_root=follow_root)
                warnings.extend(warns)
                if source_meta and uid:
                    ok_rec = record_source(
                        uid,
                        source=str(source_meta.get("source") or ""),
                        nexus_id=int(source_meta.get("nexus_id") or 0),
                        cf_id=int(source_meta.get("cf_id") or 0),
                        cf_file_id=int(source_meta.get("cf_file_id") or 0),
                        mods_root=str(meta_root),
                        version=str((manifest or {}).get("Version") or ""),
                    )
                    if not ok_rec:
                        warnings.append(f"{display}：来源登记写入失败（导出整合包时可能缺来源 ID）")
                elif uid:
                    # 手工 zip / 来源不明：清掉旧的来源登记，避免导出带错 ID（M24）
                    forget_source(str(uid), str(meta_root))
                installed.append(
                    {
                        "folder": dest.name,
                        "name": display,
                        "unique_id": uid,
                        "version": (manifest or {}).get("Version", ""),
                        "nexus_id": _nexus_id((manifest or {}).get("UpdateKeys")),
                    }
                )
            except Exception as e:
                errors.append(f"{display}：{e}")

    return {
        "ok": bool(installed),
        "installed": installed,
        "errors": errors,
        "warnings": warnings,
    }


# --------------------------- 启用/禁用/删除 ---------------------------
def _valid_folder(folder: Any) -> bool:
    """folder 必须是单段目录名：不允许分隔符、盘符、.. 或控制字符。"""
    if not isinstance(folder, str) or not folder:
        return False
    if folder in (".", ".."):
        return False
    if any(ch in folder for ch in ("/", "\\", "\x00")):
        return False
    if re.match(r"^[A-Za-z]:", folder):
        return False
    if folder != os.path.basename(folder):
        return False
    return True


def _child_of(root: Path, folder: str) -> Path | None:
    """拼接并确认结果就是 root 的直接子项（L17）。"""
    if not _valid_folder(folder):
        return None
    try:
        base = root.resolve()
        cand = (root / folder).resolve()
    except OSError:
        return None
    if cand.parent != base:
        return None
    return root / folder


def set_enabled(game_path: str, folder: str, enabled: bool, mods_root: str = "") -> dict:
    r = roots(game_path, mods_root)
    active = r["mods"]
    disabled = r["disabled"]
    if not _valid_folder(folder):
        return {"ok": False, "error": "非法的 mod 文件夹名"}

    src = _child_of(active, folder) if not enabled else _child_of(disabled, folder)
    dst_root = disabled if not enabled else active
    if src is None:
        return {"ok": False, "error": "非法的 mod 文件夹名"}
    if not src.exists():
        # 兼容：可能在另一边
        alt = _child_of(disabled, folder) if not enabled else _child_of(active, folder)
        if alt is not None and alt.exists():
            return {"ok": True, "changed": False, "folder": folder, "enabled": enabled}
        return {"ok": False, "error": f"找不到 mod 文件夹：{folder}"}

    dst_root.mkdir(parents=True, exist_ok=True)
    dst = _child_of(dst_root, folder)
    if dst is None:
        return {"ok": False, "error": "非法的 mod 文件夹名"}
    if dst.exists():
        return {"ok": False, "error": f"目标已存在：{dst}"}
    try:
        shutil.move(str(src), str(dst))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "changed": True, "folder": folder, "enabled": enabled}


def delete_mod(game_path: str, folder: str, *, to_backup: bool = True, mods_root: str = "") -> dict:
    r = roots(game_path, mods_root)
    if not _valid_folder(folder):
        return {"ok": False, "error": "非法的 mod 文件夹名"}
    for parent in (r["mods"], r["disabled"]):
        p = _child_of(parent, folder)
        if p is None:
            return {"ok": False, "error": "非法的 mod 文件夹名"}
        if p.exists():
            try:
                if to_backup:
                    backup_root = r["backup"]
                    backup_root.mkdir(parents=True, exist_ok=True)
                    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    # 唯一备份名（L7）：同一秒删两次也不会把后一份移进前一份里
                    target = _unique_backup_path(backup_root, folder, stamp)
                    shutil.move(str(p), str(target))
                    return {"ok": True, "moved_to_backup": True, "folder": folder}
                atomic.remove_tree(p)
                if p.exists():
                    return {"ok": False, "error": "文件被占用，删不掉（关掉游戏 / 杀软再试）"}
                return {"ok": True, "deleted": True, "folder": folder}
            except Exception as e:
                return {"ok": False, "error": str(e)}
    return {"ok": False, "error": f"找不到：{folder}"}


def open_folder(path: str) -> bool:
    import os
    import subprocess

    p = Path(path)
    if not p.exists():
        return False
    try:
        os.startfile(str(p))  # type: ignore[attr-defined]
        return True
    except Exception:
        try:
            subprocess.Popen(["explorer", str(p)])
            return True
        except Exception:
            return False
