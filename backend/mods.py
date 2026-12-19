"""Mod 扫描、安装、启用/禁用、删除。"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import analysis, atomic, config, gamepath

MANIFEST_CANDIDATES = ("manifest.json",)
DISABLED_DIR_NAME = "Mods.disabled"
BACKUP_DIR_NAME = "Mods.backup"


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


# --------------------------- 扫描 ---------------------------
MANIFEST_MISSING = "没有 manifest.json，SMAPI 不会加载它"
MANIFEST_BROKEN = "manifest.json 不是合法 JSON（SMAPI 会跳过它）"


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
            raw = p.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError as e:
            return None, "manifest.json 读不出来：%s" % e
        data = _loads_json(raw)
        if isinstance(data, dict):
            return data, ""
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
            m = re.match(r"(?i)nexus\s*:\s*(\d+)", k.strip())
            if m:
                return int(m.group(1))
    return None


def _cf_id(update_keys: Any) -> int | None:
    """manifest UpdateKeys 里的 CurseForge:<id>（SMAPI 支持的写法）。"""
    keys = update_keys if isinstance(update_keys, list) else []
    for k in keys:
        if isinstance(k, str):
            m = re.match(r"(?i)curseforge\s*:\s*(\d+)", k.strip())
            if m:
                return int(m.group(1))
    return None


# --------------------------- 来源登记 ---------------------------
# manifest 里不一定有 CurseForge ID（很多 CF 上的 mod 只写 Nexus 的
# UpdateKey 甚至不写）。从本软件装的 mod 把来源记在
# %APPDATA%/StardewModManager/mod_sources.json（按 UniqueID 索引），
# 导出整合包时带上，别人导入才能自动下回来。不往 mod 文件夹里塞文件，
# 免得污染体检的文件冲突比对。
SOURCES_FILE = config.DATA_DIR / "mod_sources.json"
_sources_cache: tuple[int, int, dict] | None = None


def _load_sources() -> dict:
    global _sources_cache
    try:
        st = SOURCES_FILE.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _sources_cache is not None and _sources_cache[:2] == sig:
        return _sources_cache[2]
    data = atomic.read_json(SOURCES_FILE, {})
    if not isinstance(data, dict):
        data = {}
    _sources_cache = (sig[0], sig[1], data)
    return data


def record_source(unique_id: str, *, source: str = "", nexus_id: int = 0,
                  cf_id: int = 0, cf_file_id: int = 0) -> None:
    """记下某个 mod 是从哪装的。失败静默——登记不上不该让安装算失败。"""
    uid = str(unique_id or "").strip().casefold()
    if not uid or not (nexus_id or cf_id):
        return
    try:
        data = dict(_load_sources())
        entry = dict(data.get(uid) or {})
        if source:
            entry["source"] = source
        if nexus_id:
            entry["nexus_id"] = int(nexus_id)
        if cf_id:
            entry["cf_id"] = int(cf_id)
        if cf_file_id:
            entry["cf_file_id"] = int(cf_file_id)
        data[uid] = entry
        atomic.write_json(SOURCES_FILE, data)
    except Exception:
        pass


def _norm_mod(manifest: dict, folder: Path, enabled: bool) -> dict:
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
    reg = _load_sources().get(str(manifest.get("UniqueID") or "").strip().casefold()) or {}
    if not nexus_id and reg.get("nexus_id"):
        nexus_id = int(reg["nexus_id"])
    if not cf_id and reg.get("cf_id"):
        cf_id = int(reg["cf_id"])
    source = str(reg.get("source") or "")
    if source not in ("nexus", "curseforge"):
        source = "nexus" if nexus_id else ("curseforge" if cf_id else "")
    return {
        "folder": folder.name,
        "path": str(folder),
        "name": manifest.get("Name") or folder.name,
        "author": manifest.get("Author") or "",
        "version": manifest.get("Version") or "",
        "description": (manifest.get("Description") or "").replace("\n", " ").strip(),
        "unique_id": manifest.get("UniqueID") or "",
        "entry_dll": manifest.get("EntryDll") or "",
        "min_api": manifest.get("MinimumApiVersion") or "",
        "update_keys": manifest.get("UpdateKeys") or [],
        "nexus_id": nexus_id,
        "cf_id": cf_id,
        "cf_file_id": int(reg.get("cf_file_id") or 0),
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
            "total": 0,
            "enabled": 0,
            "disabled": 0,
            "issues": [],
            "report": {"issues": [], "counts": {"error": 0, "warn": 0, "info": 0}, "health": 100},
        }

    r = roots(game_path, mods_root)
    active_dir = r["mods"]
    disabled_dir = r["disabled"]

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
            mods.append(_norm_mod(manifest, entry, enabled))

    walk(active_dir, True)
    walk(disabled_dir, False)

    report = analysis.analyze(mods, include_files=analyze_files)

    # 兼容旧结构：前端和缓存里还在按 type/mod/folder/detail 读
    issues: list[dict] = []
    for it in report["issues"]:
        issues.append(
            {
                "type": it["kind"],
                "severity": it["severity"],
                "mod": (it.get("mods") or [""])[0] or it.get("title", ""),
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
    for manifest in extracted.rglob("manifest.json"):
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


def _safe_target_name(mods_root: Path, name: str) -> str:
    base = re.sub(r'[<>:"/\\|?*]', "_", name).strip() or "Mod"
    target = base
    i = 2
    while (mods_root / target).exists():
        target = f"{base} ({i})"
        i += 1
    return target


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


def install_zip(game_path: str, zip_path: str, *, backup: bool = True, mods_root: str = "",
                source_meta: dict | None = None) -> dict:
    """解压并安装一个 mod zip。返回安装结果。"""
    if not mods_root and not gamepath.is_valid_game_dir(game_path):
        return {"ok": False, "error": "游戏路径无效"}
    src = Path(zip_path)
    if not src.exists():
        return {"ok": False, "error": f"文件不存在：{zip_path}"}

    r = ensure_dirs(game_path, mods_root)
    dest_root = r["mods"]
    backup_root = r["backup"]
    installed: list[dict] = []
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix="smm_") as tmp:
        tmpdir = Path(tmp)
        try:
            with zipfile.ZipFile(src) as zf:
                # 防路径穿越
                for member in zf.namelist():
                    if member.startswith("/") or ".." in member.split("/"):
                        return {"ok": False, "error": "压缩包包含非法路径，已中止"}
                zf.extractall(tmpdir)
        except zipfile.BadZipFile:
            return {"ok": False, "error": "不是有效的 zip 文件"}
        except Exception as e:
            return {"ok": False, "error": f"解压失败：{e}"}

        roots = _find_mod_roots(tmpdir)
        if not roots:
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
                "warnings": ["这个压缩包里的 mod 没有 manifest.json，需要你手动确认它是否需要手动安装"],
            }

        for root in roots:
            manifest = _read_manifest(root)
            display = (manifest or {}).get("Name") or root.name
            uid = (manifest or {}).get("UniqueID") or ""
            existing = _find_installs_by_uid(r, uid)
            if existing:
                # 更新已有 Mod：原位置（Mods 或 Mods.disabled）替换，保留启用/禁用状态
                dest = existing[0]
                target_name = dest.name
            else:
                target_name = _safe_target_name(dest_root, root.name)
                dest = dest_root / target_name
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            try:
                # 旧版本按同名加序号时可能已经留下多份同 UniqueID 的副本，一并收进备份
                for extra in existing[1:]:
                    if backup:
                        _backup_existing(extra, backup_root, stamp)
                    else:
                        atomic.remove_tree(extra)
                        if extra.exists():
                            raise OSError(f"旧副本被占用，删不掉：{extra}")
                backup_dest: Path | None = None
                if backup and dest.exists():
                    backup_root.mkdir(parents=True, exist_ok=True)
                    backup_dest = _unique_backup_path(backup_root, dest.name, stamp)
                # 先完整拷到暂存目录，再换入；旧版作为备份保留在 Mods.backup
                atomic.copy_tree_atomic(root, dest, backup_to=backup_dest)
                if source_meta:
                    record_source(
                        (manifest or {}).get("UniqueID", ""),
                        source=str(source_meta.get("source") or ""),
                        nexus_id=int(source_meta.get("nexus_id") or 0),
                        cf_id=int(source_meta.get("cf_id") or 0),
                        cf_file_id=int(source_meta.get("cf_file_id") or 0),
                    )
                installed.append(
                    {
                        "folder": target_name,
                        "name": display,
                        "unique_id": (manifest or {}).get("UniqueID", ""),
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
        "warnings": [],
    }


# --------------------------- 启用/禁用/删除 ---------------------------
def set_enabled(game_path: str, folder: str, enabled: bool, mods_root: str = "") -> dict:
    r = roots(game_path, mods_root)
    active = r["mods"]
    disabled = r["disabled"]

    src = (active / folder) if not enabled else (disabled / folder)
    dst_root = disabled if not enabled else active
    if not src.exists():
        # 兼容：可能在另一边
        alt = (disabled / folder) if not enabled else (active / folder)
        if alt.exists():
            return {"ok": True, "changed": False, "folder": folder, "enabled": not enabled}
        return {"ok": False, "error": f"找不到 mod 文件夹：{folder}"}

    dst_root.mkdir(parents=True, exist_ok=True)
    dst = dst_root / folder
    if dst.exists():
        return {"ok": False, "error": f"目标已存在：{dst}"}
    try:
        shutil.move(str(src), str(dst))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "changed": True, "folder": folder, "enabled": enabled}


def delete_mod(game_path: str, folder: str, *, to_backup: bool = True, mods_root: str = "") -> dict:
    r = roots(game_path, mods_root)
    for parent in (r["mods"], r["disabled"]):
        p = parent / folder
        if p.exists():
            try:
                if to_backup:
                    backup_root = r["backup"]
                    backup_root.mkdir(parents=True, exist_ok=True)
                    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    shutil.move(str(p), str(backup_root / f"{folder}_{stamp}"))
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
