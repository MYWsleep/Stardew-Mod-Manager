"""Modpack：把一套 Mod 组合导出成一个 .smmpack（就是 zip），也能装回来。

格式（smm-modpack/1）：

    modpack.json          # 清单
    mods/<folder>/...     # 启用的 mod（仅 full 模式带）
    mods.disabled/<folder>/...  # 禁用的 mod（仅 full 模式且 include_disabled 时带）

manifest 模式体积几百 KB —— 靠 Nexus 的 mod_id/file_id 重新下载，适合分享。
full 模式把所有 mod 文件打进包里 —— 几 GB，适合给自己备份或者给没有 Nexus 账号的人。

清单里每个 mod 记录 unique_id + 来源（source/nexus_id/cf_id/cf_file_id），
导入时 unique_id 判断"已经有了"，来源字段用来自动下载缺的。旧包没有
source/cf 字段时按 nexus_id 兜底，向后兼容。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from . import analysis, atomic, gamepath, zipsafe
from . import mods as mods_mod

FORMAT = "smm-modpack/1"
MANIFEST_NAME = "modpack.json"
MODS_PREFIX = "mods/"
DISABLED_PREFIX = "mods.disabled/"
MAX_MANIFEST_BYTES = 8 * 1024 * 1024


# --------------------------- 导出 ---------------------------
def _pack_meta(name: str, author: str, note: str, *, include_files: bool) -> dict:
    return {
        "format": FORMAT,
        "name": name or "未命名整合包",
        "author": author or "",
        "note": note or "",
        "created": int(time.time()),
        "created_text": time.strftime("%Y-%m-%d %H:%M:%S"),
        "full": bool(include_files),
        "app": "StardewModManager",
    }


def _mod_entry(m: dict) -> dict:
    return {
        "unique_id": m.get("unique_id") or "",
        "name": m.get("name") or "",
        "author": m.get("author") or "",
        "version": m.get("version") or "",
        "folder": m.get("folder") or "",
        "nexus_id": int(m.get("nexus_id") or 0),
        "source": str(m.get("source") or ""),
        "cf_id": int(m.get("cf_id") or 0),
        "cf_file_id": int(m.get("cf_file_id") or 0),
        "enabled": bool(m.get("enabled")),
        "size_bytes": int(m.get("size_bytes") or 0),
        "dependencies": [
            {
                "unique_id": d.get("unique_id"),
                "required": bool(d.get("required", True)),
                "minimum_version": d.get("minimum_version") or "",
            }
            for d in (m.get("dependencies") or [])
            if isinstance(d, dict) and d.get("unique_id")
        ],
    }


def export_pack(
    game_path: str,
    mods_root: str,
    out_path: str,
    *,
    name: str = "",
    author: str = "",
    note: str = "",
    include_files: bool = False,
    include_disabled: bool = False,
) -> dict:
    """导出整合包。include_files=True 时把 mod 目录也打进去（很大）。"""
    if not str(out_path or "").strip():
        return {"ok": False, "error": "没有指定导出路径"}
    scan = mods_mod.scan(game_path, mods_root)
    picked = [
        m
        for m in (scan.get("mods") or [])
        if include_disabled or m.get("enabled")
    ]
    # 审计 #5：manifest 缺失/损坏的 Mod 不在 scan['mods'] 里，导出时不能静默丢掉，
    # 要明确列出跳过了哪些（是否包含禁用项跟 picked 的口径保持一致）。
    broken = [
        b for b in (scan.get("broken") or [])
        if include_disabled or b.get("enabled")
    ]
    broken_names = [
        str(b.get("folder") or b.get("name") or "?") for b in broken
    ]
    warnings: list[str] = []
    if broken_names:
        warnings.append(
            "%d 个 Mod 的 manifest 缺失或损坏，未包含在整合包里：%s"
            % (len(broken_names), "、".join(broken_names))
        )
    if not picked:
        err = "这个实例里没有可导出的 Mod"
        if broken_names:
            err += "（%d 个 Mod 的 manifest 缺失或损坏：%s）" % (
                len(broken_names), "、".join(broken_names))
        return {"ok": False, "error": err, "warnings": warnings, "broken": broken_names}

    r = mods_mod.roots(game_path, mods_root)
    out = Path(out_path)
    try:
        out_abs = os.path.normcase(os.path.abspath(str(out)))
    except OSError:
        out_abs = os.path.normcase(str(out))

    # 目标不能落在任何源 Mod 目录里（否则打包时把自己打进去）
    def _inside_src(p: str) -> bool:
        try:
            pn = os.path.normcase(os.path.abspath(p))
        except OSError:
            return False
        return out_abs == pn or out_abs.startswith(pn.rstrip("\\/") + os.sep)

    guarded = [str(r["mods"]), str(r["disabled"])]
    for m in picked:
        if m.get("path"):
            guarded.append(str(m["path"]))
    if any(_inside_src(g) for g in guarded):
        return {"ok": False, "error": "不能把整合包导出到 Mods / Mods.disabled / mod 自己的目录里，请换一个位置"}

    # 同名/大小写不同的文件夹会写进同一个 zip 路径互相覆盖（H5）：直接拒绝
    seen_folders: dict[str, str] = {}
    conflicts: list[str] = []
    for m in picked:
        folder = str(m.get("folder") or "").strip()
        key = folder.casefold()
        if key in seen_folders:
            conflicts.append("%s / %s" % (seen_folders[key], folder))
        else:
            seen_folders[key] = folder
    if conflicts:
        return {
            "ok": False,
            "error": "以下 Mod 文件夹重名（不区分大小写），打包会互相覆盖，请先重命名或移除其中一个："
            + "；".join(conflicts),
        }

    # full 模式：缺任何一个 mod 的源文件都整体失败，不做"少装一个还报成功"的包（M25）
    if include_files:
        missing = []
        for m in picked:
            raw = str(m.get("path") or "").strip()
            if not raw or not Path(raw).is_dir():
                missing.append(str(m.get("folder") or m.get("name") or "?"))
        if missing:
            return {
                "ok": False,
                "error": "以下 Mod 的文件夹不存在，完整导出已中止（没有生成整合包）：" + "、".join(missing),
                "missing": missing,
            }

    meta = _pack_meta(name or Path(out_path).stem, author, note, include_files=include_files)
    payload = dict(meta)
    payload["mods"] = [_mod_entry(m) for m in picked]
    payload["total_mods"] = len(picked)

    # 审计 #4：纯清单靠来源 ID 重新下载；没有来源 ID 的 Mod 别人导入时下不了，
    # 导出时就提醒并建议改用完整包，不再静默放行。
    no_source: list[str] = []
    if not include_files:
        for e in payload["mods"]:
            if not (int(e.get("nexus_id") or 0) > 0 or int(e.get("cf_id") or 0) > 0):
                no_source.append(str(e.get("name") or e.get("folder") or e.get("unique_id") or "?"))
        if no_source:
            warnings.append(
                "%d 个 Mod 没有 Nexus/CurseForge 来源 ID，别人导入纯清单时无法自动下载：%s。"
                "建议勾选「连文件一起打包」导出完整版"
                % (len(no_source), "、".join(no_source))
            )

    manifest_json = json.dumps(payload, ensure_ascii=False, indent=2)
    manifest_bytes = len(manifest_json.encode("utf-8"))
    limits: dict = {}
    if include_files:
        # 审计 #6：完整包导出前按 zipsafe 导入上限同口径预检，别导出一个自己都导不回来的包。
        manifest_size = len(manifest_json.encode("utf-8"))
        pre_files = 1
        pre_total = manifest_size
        largest = 0
        largest_name = ""
        for m in picked:
            src = Path(str(m.get("path") or ""))
            if not src.is_dir():
                continue
            for f in src.rglob("*"):
                if not f.is_file() or f.is_symlink():
                    continue
                try:
                    fsize = f.stat().st_size
                except OSError:
                    fsize = 0
                pre_files += 1
                pre_total += fsize
                if fsize > largest:
                    largest = fsize
                    largest_name = f.relative_to(src).as_posix()
        limits = {
            "max_files": zipsafe.DEFAULT_MAX_FILES,
            "max_total": zipsafe.DEFAULT_MAX_TOTAL,
            "max_single": zipsafe.DEFAULT_MAX_SINGLE,
            "files": pre_files,
            "total_bytes": pre_total,
            "largest_file": largest,
            "largest_file_name": largest_name,
        }
        over: list[str] = []
        if pre_files > zipsafe.DEFAULT_MAX_FILES:
            over.append("文件数 %d 超过上限 %d" % (pre_files, zipsafe.DEFAULT_MAX_FILES))
        if pre_total > zipsafe.DEFAULT_MAX_TOTAL:
            over.append("解压后总大小 %d 字节超过上限 %d 字节" % (pre_total, zipsafe.DEFAULT_MAX_TOTAL))
        if largest > zipsafe.DEFAULT_MAX_SINGLE:
            over.append("单个文件 %s（%d 字节）超过上限 %d 字节" % (
                largest_name or "?", largest, zipsafe.DEFAULT_MAX_SINGLE))
        if over:
            msg = "完整包超过导入上限，已中止导出（否则导出的包无法再导入）：" + "；".join(over)
            warnings.append(msg)
            return {
                "ok": False,
                "error": msg,
                "warnings": warnings,
                "limits": limits,
                "broken": broken_names,
            }

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": f"无法创建输出目录：{e}"}
    tmp = out.parent / (".%s.%s.part" % (out.name, uuid.uuid4().hex))

    written = 0
    try:
        with open(tmp, "wb") as fh:
            with zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                zf.writestr(
                    MANIFEST_NAME,
                    manifest_json,
                )
                if include_files:
                    for m in picked:
                        src = Path(str(m.get("path") or ""))
                        if not src.is_dir():
                            raise RuntimeError(f"源文件夹不存在：{src.name}")
                        prefix = MODS_PREFIX if m.get("enabled") else DISABLED_PREFIX
                        base = prefix + (m.get("folder") or src.name) + "/"
                        for f in sorted(src.rglob("*")):
                            if not f.is_file() or f.is_symlink():
                                continue
                            rel = f.relative_to(src).as_posix()
                            zf.write(f, base + rel)
                            written += 1
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, out)
    except Exception as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": f"打包失败：{e}"}

    size = out.stat().st_size if out.exists() else 0
    return {
        "ok": True,
        "path": str(out),
        "size": size,
        "mods": len(picked),
        "files": written,
        "full": bool(include_files),
        "warnings": warnings,
        "broken": broken_names,
        "no_source": no_source,
        "limits": limits,
    }


# --------------------------- 检查 ---------------------------
def read_pack(zip_path: str) -> dict:
    p = Path(zip_path)
    if not p.exists():
        return {"ok": False, "error": "文件不存在"}
    try:
        with zipsafe.open_zip(p) as zf:
            names = zf.namelist()
            prefix = ""
            hit = ""
            if MANIFEST_NAME in names:
                hit = MANIFEST_NAME
            else:
                # 兼容：有人把整个包又套了一层文件夹 —— 以 manifest 所在目录为包根（M21）
                cands = sorted(
                    {
                        n[: -len(MANIFEST_NAME)]
                        for n in names
                        if n.endswith("/" + MANIFEST_NAME) and not n.startswith("__MACOSX/")
                    }
                )
                if not cands:
                    return {"ok": False, "error": "这个 zip 里没有 modpack.json，不像是整合包"}
                if len(cands) > 1:
                    return {"ok": False, "error": "这个 zip 里有多个 modpack.json，无法确定整合包根目录"}
                prefix = cands[0]
                hit = prefix + MANIFEST_NAME
            info = zf.getinfo(hit)
            if int(info.file_size or 0) > MAX_MANIFEST_BYTES:
                return {"ok": False, "error": "整合包清单 modpack.json 过大，已拒绝读取"}
            with zf.open(hit) as f:
                raw_bytes = f.read(MAX_MANIFEST_BYTES + 1)
            if len(raw_bytes) > MAX_MANIFEST_BYTES:
                return {"ok": False, "error": "整合包清单 modpack.json 过大，已拒绝读取"}
            has_mods = any(
                (n.startswith(prefix + MODS_PREFIX) or n.startswith(prefix + DISABLED_PREFIX))
                and not n.endswith("/")
                for n in names
            )
    except zipfile.BadZipFile:
        return {"ok": False, "error": "不是有效的 zip"}
    except OSError as e:
        return {"ok": False, "error": str(e)}

    raw = None
    for enc in ("utf-8-sig", "gbk"):
        try:
            raw = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if raw is None:
        raw = raw_bytes.decode("utf-8", "replace")

    try:
        data = json.loads(raw)
    except Exception as e:
        return {"ok": False, "error": f"modpack.json 解析失败：{e}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "modpack.json 结构不对"}

    fmt = str(data.get("format") or "")
    if fmt != FORMAT:
        return {"ok": False, "error": f"不支持的整合包格式：{fmt or '未知'}"}
    mods = data.get("mods")
    if not isinstance(mods, list):
        return {"ok": False, "error": "modpack.json 里的 mods 不是列表"}

    return {
        "ok": True,
        "meta": {k: v for k, v in data.items() if k != "mods"},
        "mods": mods,
        "has_files": has_mods,
        "path": str(p),
        "root_prefix": prefix,
    }


def _nonneg_int(value, field: str, idx: int) -> int:
    """非负整数校验（M20）：bool、负数、小数、非数字字符串都拒绝。"""
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError(f"第 {idx} 条：{field} 不是非负整数")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"第 {idx} 条：{field} 不是非负整数")
        return value
    if isinstance(value, str):
        s = value.strip()
        if s == "":
            return 0
        if s.isdigit():
            return int(s)
    raise ValueError(f"第 {idx} 条：{field} 不是非负整数")


def _clean_folder_hint(value) -> str:
    if not isinstance(value, str):
        return ""
    s = value.replace("\\", "/").strip()
    s = s.rstrip("/").split("/")[-1] if s else ""
    if s in (".", ".."):
        return ""
    return s.strip()


def _norm_entry(raw, idx: int) -> tuple[dict | None, str]:
    """把清单里的一条规范成内部结构；坏条目返回 (None, 错误信息)，不抛异常。"""
    if not isinstance(raw, dict):
        return None, f"第 {idx} 条不是对象"
    try:
        nexus_id = _nonneg_int(raw.get("nexus_id"), "nexus_id", idx)
        cf_id = _nonneg_int(raw.get("cf_id"), "cf_id", idx)
        cf_file_id = _nonneg_int(raw.get("cf_file_id"), "cf_file_id", idx)
        size_bytes = _nonneg_int(raw.get("size_bytes"), "size_bytes", idx)
    except ValueError as e:
        return None, str(e)
    try:
        enabled = bool(raw.get("enabled", True))
    except Exception:
        enabled = True
    deps = []
    raw_deps = raw.get("dependencies")
    if isinstance(raw_deps, list):
        for d in raw_deps:
            if not isinstance(d, dict):
                continue
            duid = str(d.get("unique_id") or "").strip()
            if not duid:
                continue
            deps.append(
                {
                    "unique_id": duid,
                    "required": bool(d.get("required", True)),
                    "minimum_version": str(d.get("minimum_version") or ""),
                }
            )
    source = str(raw.get("source") or "").strip().lower()
    if source not in ("nexus", "curseforge"):
        source = ""
    if not source:
        # 清单可只写数字 ID；预览里也要能看出下载来源
        source = "curseforge" if cf_id > 0 else ("nexus" if nexus_id > 0 else "")
    return {
        "unique_id": str(raw.get("unique_id") or "").strip(),
        "name": str(raw.get("name") or "").strip(),
        "author": str(raw.get("author") or "").strip(),
        "version": str(raw.get("version") or "").strip(),
        "folder": _clean_folder_hint(raw.get("folder")),
        "source": source,
        "nexus_id": nexus_id,
        "cf_id": cf_id,
        "cf_file_id": cf_file_id,
        "enabled": enabled,
        "size_bytes": size_bytes,
        "dependencies": deps,
    }, ""


def _dedupe_entries(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    """审计 #8：清单里重复的条目只保留第一条，避免生成重复下载任务。"""
    kept: list[dict] = []
    duplicates: list[dict] = []
    seen: dict[tuple, dict] = {}
    for entry in entries:
        uid = str(entry.get("unique_id") or "").strip().casefold()
        folder = str(entry.get("folder") or "").strip().casefold()
        nexus_id = int(entry.get("nexus_id") or 0)
        cf_id = int(entry.get("cf_id") or 0)
        cf_file_id = int(entry.get("cf_file_id") or 0)
        tokens: list[tuple] = []
        if uid:
            tokens.append(("uid", uid))
        if folder:
            tokens.append(("folder", folder))
        if nexus_id > 0:
            tokens.append(("nexus", nexus_id))
        if cf_id > 0:
            tokens.append(("cf", cf_id, cf_file_id))
        first = None
        for tok in tokens:
            if tok in seen:
                first = seen[tok]
                break
        if first is not None:
            duplicates.append(
                {
                    "name": entry.get("name") or entry.get("folder") or entry.get("unique_id") or "?",
                    "duplicate_of": first.get("name") or first.get("folder") or first.get("unique_id") or "?",
                }
            )
            continue
        kept.append(entry)
        for tok in tokens:
            seen[tok] = entry
    return kept, duplicates


def _analyze_entries(entries: list[dict]) -> tuple[dict, list[dict]]:
    report = analysis.analyze(
        [
            {
                "unique_id": e["unique_id"],
                "name": e["name"] or e["folder"],
                "folder": e["folder"],
                "version": e["version"],
                "enabled": True,
                "dependencies": e["dependencies"],
            }
            for e in entries
            if e["unique_id"]
        ]
    )
    missing: list[dict] = []
    for issue in report.get("issues") or []:
        if issue.get("kind") != "missing_dependency":
            continue
        mods = issue.get("mods") or []
        folders = issue.get("folders") or []
        missing.append(
            {
                "mod": mods[0] if mods else "",
                "folder": folders[0] if folders else "",
                "missing": issue.get("missing") or "",
                "detail": issue.get("detail") or "",
            }
        )
    return report, missing

def inspect_pack(game_path: str, mods_root: str, zip_path: str) -> dict:
    """读整合包，和本地对比出：已装 / 版本不同 / 缺哪些。"""
    pack = read_pack(zip_path)
    if not pack.get("ok"):
        return pack

    local = mods_mod.scan(game_path, mods_root)
    by_uid: dict[str, dict] = {}
    by_folder: dict[str, dict] = {}
    for m in local.get("mods") or []:
        if m.get("unique_id"):
            by_uid[m["unique_id"].strip().casefold()] = m
        if m.get("folder"):
            by_folder[m["folder"].strip().casefold()] = m

    raw_entries: list[dict] = []
    errors: list[str] = []
    for i, raw in enumerate(pack["mods"], 1):
        entry, err = _norm_entry(raw, i)
        if entry is None:
            errors.append(err)
            continue
        raw_entries.append(entry)
    entries, duplicates = _dedupe_entries(raw_entries)
    warnings: list[str] = []
    if duplicates:
        warnings.append(
            "%d 条重复清单条目已合并为一条：%s"
            % (len(duplicates), "、".join(str(d.get("name") or "?") for d in duplicates))
        )
    rows = []
    stats = {"total": 0, "installed": 0, "outdated": 0, "missing": 0, "disabled_local": 0}
    for entry in entries:
        uid = entry["unique_id"].casefold()
        folder = entry["folder"].casefold()
        # 有 UniqueID 就只按 UniqueID 精确匹配；没有才退回文件夹名（L22）
        hit = by_uid.get(uid) if uid else (by_folder.get(folder) if folder else None)
        version = entry["version"]
        if hit:
            state = "installed"
            if version and analysis.compare_versions(hit.get("version"), version) < 0:
                state = "outdated"
            if not hit.get("enabled"):
                stats["disabled_local"] += 1
        else:
            state = "missing"
        stats["total"] += 1
        stats[state] += 1
        enabled_mismatch = bool(hit) and bool(hit.get("enabled")) != bool(entry["enabled"])
        rows.append(
            {
                **{
                    k: entry.get(k)
                    for k in ("name", "unique_id", "version", "folder",
                              "nexus_id", "source", "cf_id", "cf_file_id", "enabled", "dependencies")
                },
                "state": state,
                "local_version": (hit or {}).get("version") or "",
                "local_enabled": bool((hit or {}).get("enabled")),
                "local_found": bool(hit),
                "enabled_mismatch": enabled_mismatch,
            }
        )

    report, missing_dependencies = _analyze_entries(entries)
    for md in missing_dependencies:
        warnings.append("缺少前置：" + (md.get("detail") or md.get("missing") or ""))
    return {
        "ok": True,
        "path": pack["path"],
        "meta": pack["meta"],
        "has_files": pack["has_files"],
        "stats": stats,
        "mods": rows,
        "errors": errors,
        "duplicates": duplicates,
        "warnings": warnings,
        "missing_dependencies": missing_dependencies,
        "report": report,
    }


# --------------------------- 导入 ---------------------------
def _call_progress(progress, done: int, total: int, label: str) -> None:
    if not progress:
        return
    try:
        progress(done, total, label)
    except Exception:  # noqa: BLE001 - 进度回调不该影响安装
        pass


def _pending_from_entry(entry: dict) -> dict:
    return {
        "name": entry["name"],
        "folder": entry["folder"],
        "unique_id": entry["unique_id"],
        "source": entry["source"],
        "nexus_id": entry["nexus_id"],
        "cf_id": entry["cf_id"],
        "cf_file_id": entry["cf_file_id"],
        "version": entry["version"],
        "enabled": entry["enabled"],
    }


def import_pack(
    game_path: str,
    mods_root: str,
    zip_path: str,
    *,
    only_missing: bool = True,
    include_disabled: bool = True,
    progress=None,
    is_cancelled=None,
) -> dict:
    """导入整合包。

    带文件的整合包：以 zip 里实际存在的 mod 文件夹为准，只安装清单里明确声明过的条目
    （H3：未声明的不会被装上，清单声明了却找不到的会进 pending 或记错误）。
    只有清单的：返回 pending 列表，由调用方（app.py）丢进下载队列。

    返回 status ∈ ok / partial / error / cancelled（M26）。
    """
    def _cancelled() -> bool:
        if not is_cancelled:
            return False
        try:
            return bool(is_cancelled())
        except Exception:
            return False

    pack = read_pack(zip_path)
    if not pack.get("ok"):
        return pack

    if not mods_root and not gamepath.is_valid_game_dir(game_path):
        return {"ok": False, "error": "游戏路径无效"}
    r = mods_mod.ensure_dirs(game_path, mods_root)

    local = mods_mod.scan(game_path, mods_root)
    have_uid = {str(m.get("unique_id") or "").strip().casefold() for m in local.get("mods") or [] if m.get("unique_id")}
    have_folder = {str(m.get("folder") or "").strip().casefold() for m in local.get("mods") or [] if m.get("folder")}
    have_folder |= {str(b.get("folder") or "").strip().casefold() for b in local.get("broken") or [] if b.get("folder")}
    local_by_uid = {
        str(m.get("unique_id") or "").strip().casefold(): m
        for m in local.get("mods") or [] if m.get("unique_id")
    }
    local_by_folder = {
        str(m.get("folder") or "").strip().casefold(): m
        for m in local.get("mods") or [] if m.get("folder")
    }

    installed: list[dict] = []
    skipped: list[dict] = []
    pending: list[dict] = []
    errors: list[str] = []
    warnings: list[str] = []
    unlisted: list[str] = []
    cancelled = False

    raw_entries: list[dict] = []
    for i, raw in enumerate(pack["mods"], 1):
        entry, err = _norm_entry(raw, i)
        if entry is None:
            errors.append(err)
        else:
            raw_entries.append(entry)
    entries, duplicates = _dedupe_entries(raw_entries)
    if duplicates:
        warnings.append(
            "%d 条重复清单条目已合并为一条：%s"
            % (len(duplicates), "、".join(str(d.get("name") or "?") for d in duplicates))
        )
    report, missing_dependencies = _analyze_entries(entries)
    for md in missing_dependencies:
        warnings.append("缺少前置：" + (md.get("detail") or md.get("missing") or ""))

    if pack.get("has_files"):
        prefix = str(pack.get("root_prefix") or "")
        with tempfile.TemporaryDirectory(prefix="smmpack_") as tmp:
            tmpdir = Path(tmp)
            try:
                with zipsafe.open_zip(pack["path"]) as zf:
                    infos = zipsafe.check_zip(zf)
                    zipsafe.extract_members(zf, tmpdir, prefix=prefix, infos=infos)
            except (zipsafe.ZipLimitError, zipsafe.ZipUnsafeError) as e:
                return {"ok": False, "status": "error", "error": str(e), "errors": [str(e)],
                        "installed": [], "skipped": [], "pending": [], "warnings": [], "unlisted": []}
            except Exception as e:
                return {"ok": False, "status": "error", "error": f"解压失败：{e}", "errors": [str(e)],
                        "installed": [], "skipped": [], "pending": [], "warnings": [], "unlisted": []}

            root = tmpdir / prefix if prefix else tmpdir
            src_mods = root / "mods"
            src_disabled = root / "mods.disabled"
            if not src_mods.is_dir() and not src_disabled.is_dir():
                return {"ok": False, "status": "error", "error": "整合包里没有 mods/ 目录", "errors": ["整合包里没有 mods/ 目录"],
                        "installed": [], "skipped": [], "pending": [], "warnings": [], "unlisted": []}

            # 以 zip 实际目录为准建索引；"在不在 zip 里"不能作为"装不装"的依据（H3）
            actual_folder: dict[str, tuple[Path, bool]] = {}
            actual_uid: dict[str, tuple[Path, bool]] = {}
            actual_children: list[tuple[Path, bool]] = []
            for base, region_enabled in ((src_mods, True), (src_disabled, False)):
                if not base.is_dir():
                    continue
                for child in sorted(base.iterdir(), key=lambda p: p.name.casefold()):
                    if not child.is_dir() or child.name.startswith("."):
                        continue
                    actual_children.append((child, region_enabled))
                    actual_folder.setdefault(child.name.casefold(), (child, region_enabled))
                    mf = mods_mod._read_manifest(child) or {}
                    a_uid = str(mf.get("UniqueID") or "").strip().casefold()
                    if a_uid:
                        actual_uid.setdefault(a_uid, (child, region_enabled))

            declared_folders = {e["folder"].casefold() for e in entries if e["folder"]}
            declared_uids = {e["unique_id"].casefold() for e in entries if e["unique_id"]}
            consumed: set[str] = set()
            total = len(entries)
            for idx, entry in enumerate(entries):
                if _cancelled():
                    cancelled = True
                    break
                folder = entry["folder"]
                uid_key = entry["unique_id"].casefold()
                hit = actual_folder.get(folder.casefold()) if folder else None
                if hit is None and uid_key:
                    hit = actual_uid.get(uid_key)
                if hit is None:
                    if entry["nexus_id"] or entry["cf_id"]:
                        pending.append(_pending_from_entry(entry))
                    else:
                        errors.append(
                            "缺失：%s（整合包里没有这个 mod，清单也没写可下载的来源 ID）"
                            % (entry["name"] or folder or "?")
                        )
                    continue
                child, _region_enabled = hit
                consumed.add(os.path.normcase(os.path.abspath(str(child))))
                manifest = mods_mod._read_manifest(child) or {}
                manifest_uid = str(manifest.get("UniqueID") or "").strip()
                entry_uid = str(entry.get("unique_id") or "").strip()
                # 审计 #1：清单写的 UniqueID 必须和包内 manifest.json 一致（不区分大小写），
                # 不一致就报错跳过，不能把别的 Mod 当清单里那个装上。
                if entry_uid and entry_uid.casefold() != manifest_uid.casefold():
                    errors.append(
                        "UniqueID 不一致：%s 的清单 ID 是 %s，包内 manifest.json 是 %s，已跳过未安装"
                        % (entry.get("name") or folder or child.name, entry_uid, manifest_uid or "（空）")
                    )
                    continue
                uid = manifest_uid or entry_uid
                uid_key = uid.casefold()
                name = manifest.get("Name") or entry["name"] or child.name
                fkey = child.name.casefold()
                already = (uid_key in have_uid) or bool(folder and folder.casefold() in have_folder) or (fkey in have_folder)
                enabled = bool(entry.get("enabled", True))
                if not enabled and not include_disabled:
                    skipped.append({"folder": child.name, "name": name, "reason": "disabled"})
                    continue
                local_m = local_by_uid.get(uid_key) if uid_key else None
                if local_m is None and not uid_key:
                    local_m = local_by_folder.get(fkey) or (local_by_folder.get(folder.casefold()) if folder else None)
                target_version = str(manifest.get("Version") or entry["version"] or "").strip()
                local_ver = str((local_m or {}).get("version") or "").strip()
                # 审计 #3：only_missing 不能把「本地版本旧」当「已经装了」跳过，要按包内版本更新。
                outdated = bool(
                    local_m and target_version and local_ver
                    and analysis.compare_versions(local_ver, target_version) < 0
                )
                # 审计 #10：启停状态跟清单走；本地禁用/启用与清单不一致时也要处理，不能静默跳过。
                state_changed = bool(
                    local_m and bool(local_m.get("enabled")) != enabled
                )
                if only_missing and already and not outdated and not state_changed:
                    skipped.append({"folder": child.name, "name": name, "reason": "already"})
                    continue
                if outdated:
                    warnings.append(
                        "%s 本地版本 %s 旧于包内版本 %s，已按包内版本更新"
                        % (name, local_ver or "未知", target_version)
                    )
                if state_changed:
                    warnings.append(
                        "%s 的启用状态已按清单调整：%s" % (name, "启用" if enabled else "禁用")
                    )
                target_root = r["mods"] if enabled else r["disabled"]
                _call_progress(progress, idx, total, name)
                try:
                    dest, warns = mods_mod._install_tree(
                        r, child, uid, preferred_root=target_root, backup=True,
                        folder_hint=folder or child.name, follow_root=True)
                    warnings.extend(warns)
                    rec = {
                        "folder": dest.name,
                        "name": name,
                        "unique_id": uid,
                        "version": target_version,
                        "enabled": enabled,
                    }
                    if outdated:
                        rec["updated"] = True
                        rec["previous_version"] = local_ver
                    if state_changed:
                        rec["enabled_changed"] = True
                        rec["previous_enabled"] = bool(local_m.get("enabled"))
                    installed.append(rec)
                    if uid_key:
                        have_uid.add(uid_key)
                    have_folder.add(dest.name.casefold())
                    if folder:
                        have_folder.add(folder.casefold())
                except Exception as e:
                    errors.append(f"{name}：{e}")
            _call_progress(progress, min(len(installed) + len(skipped) + len(pending) + len(errors), total), total, "")

            # zip 里有、清单没声明的目录：不安装，但要明确告诉用户
            for child, _region_enabled in actual_children:
                ckey = os.path.normcase(os.path.abspath(str(child)))
                if ckey in consumed:
                    continue
                mf = mods_mod._read_manifest(child) or {}
                a_uid = str(mf.get("UniqueID") or "").strip().casefold()
                if child.name.casefold() in declared_folders and ckey in consumed:
                    continue
                if a_uid and a_uid in declared_uids and ckey in consumed:
                    continue
                unlisted.append(child.name)
                warnings.append("整合包里的 %s 没有在清单中声明，未安装" % child.name)
    else:
        total = len(entries)
        for idx, entry in enumerate(entries):
            if _cancelled():
                cancelled = True
                break
            uid_key = entry["unique_id"].casefold()
            folder_key = entry["folder"].casefold()
            if not entry["enabled"] and not include_disabled:
                skipped.append({"folder": entry["folder"], "name": entry["name"], "reason": "disabled"})
                continue
            local_m = local_by_uid.get(uid_key) if uid_key else None
            if local_m is None and not uid_key:
                local_m = local_by_folder.get(folder_key) if folder_key else None
            target_version = str(entry.get("version") or "").strip()
            local_ver = str((local_m or {}).get("version") or "").strip()
            outdated = bool(
                local_m and target_version and local_ver
                and analysis.compare_versions(local_ver, target_version) < 0
            )
            state_changed = bool(
                local_m and bool(local_m.get("enabled")) != bool(entry["enabled"])
            )
            if only_missing and local_m and not outdated:
                if not state_changed:
                    skipped.append({"folder": entry["folder"], "name": entry["name"], "reason": "already"})
                    continue
                # 审计 #10 + #2：本地已禁用、清单要求启用（或反过来）时按清单调整启停，
                # 不重新下载也能把状态改对，并在结果里明确说明。
                res = mods_mod.set_enabled(game_path, local_m["folder"], bool(entry["enabled"]), mods_root)
                if not res.get("ok"):
                    errors.append("%s：调整启用状态失败：%s" % (entry["name"] or entry["folder"] or "?", res.get("error") or "未知错误"))
                    continue
                installed.append(
                    {
                        "folder": local_m["folder"],
                        "name": entry["name"] or local_m.get("name") or local_m["folder"],
                        "unique_id": entry["unique_id"] or local_m.get("unique_id") or "",
                        "version": local_ver or target_version,
                        "enabled": bool(entry["enabled"]),
                        "state_updated": True,
                        "enabled_changed": True,
                        "previous_enabled": bool(local_m.get("enabled")),
                    }
                )
                warnings.append(
                    "%s 的启用状态已按清单调整：%s"
                    % (entry["name"] or local_m["folder"], "启用" if entry["enabled"] else "禁用")
                )
                continue
            if outdated:
                warnings.append(
                    "%s 本地版本 %s 旧于清单版本 %s，已加入下载更新队列"
                    % (entry["name"] or entry["folder"] or "?", local_ver or "未知", target_version)
                )
            nexus_id = entry["nexus_id"]
            cf_id = entry["cf_id"]
            source = entry["source"]
            fallback = ""
            if source == "curseforge" and cf_id > 0:
                use_cf = True
                if nexus_id > 0:
                    fallback = "nexus"
            elif nexus_id > 0:
                use_cf = False
            elif cf_id > 0:
                use_cf = True
            else:
                errors.append(
                    f"{entry['name'] or entry['folder'] or '?'}：清单里没有 Nexus/CurseForge ID，也不是带文件的整合包，装不了"
                )
                continue
            p = _pending_from_entry(entry)
            p["source"] = "curseforge" if use_cf else "nexus"
            p["fallback_source"] = fallback
            if outdated:
                p["updated"] = True
                p["previous_version"] = local_ver
            pending.append(p)
            _call_progress(progress, idx, total, entry["name"] or entry["folder"])

    if cancelled:
        status = "cancelled"
    elif errors and (installed or pending):
        status = "partial"
    elif errors:
        status = "error"
    else:
        status = "ok"

    return {
        "ok": status == "ok",
        "status": status,
        "cancelled": cancelled,
        "meta": pack["meta"],
        "installed": installed,
        "skipped": skipped,
        "pending": pending,
        "errors": errors,
        "warnings": warnings,
        "unlisted": unlisted,
        "duplicates": duplicates,
        "missing_dependencies": missing_dependencies,
        "report": report,
    }
