"""Modpack：把一套 Mod 组合导出成一个 .smmpack（就是 zip），也能装回来。

格式（smm-modpack/1）：

    modpack.json          # 清单
    mods/<folder>/...     # 仅 full 模式带，manifest 模式没有

manifest 模式体积几百 KB —— 靠 Nexus 的 mod_id/file_id 重新下载，适合分享。
full 模式把所有 mod 文件打进包里 —— 几 GB，适合给自己备份或者给没有 Nexus 账号的人。

清单里每个 mod 记录 unique_id + 来源（source/nexus_id/cf_id/cf_file_id），
导入时 unique_id 判断"已经有了"，来源字段用来自动下载缺的。旧包没有
source/cf 字段时按 nexus_id 兜底，向后兼容。
"""
from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

from . import analysis, atomic, gamepath
from . import mods as mods_mod

FORMAT = "smm-modpack/1"
MANIFEST_NAME = "modpack.json"
MODS_PREFIX = "mods/"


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
    scan = mods_mod.scan(game_path, mods_root)
    picked = [
        m
        for m in (scan.get("mods") or [])
        if include_disabled or m.get("enabled")
    ]
    if not picked:
        return {"ok": False, "error": "这个实例里没有可导出的 Mod"}

    meta = _pack_meta(name or Path(out_path).stem, author, note, include_files=include_files)
    payload = dict(meta)
    payload["mods"] = [_mod_entry(m) for m in picked]
    payload["total_mods"] = len(picked)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".part")

    written = 0
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr(
                MANIFEST_NAME,
                json.dumps(payload, ensure_ascii=False, indent=2),
            )
            if include_files:
                for m in picked:
                    src = Path(str(m.get("path") or ""))
                    if not src.is_dir():
                        continue
                    base = MODS_PREFIX + (m.get("folder") or src.name) + "/"
                    for f in src.rglob("*"):
                        if not f.is_file():
                            continue
                        rel = f.relative_to(src).as_posix()
                        zf.write(f, base + rel)
                        written += 1
        tmp.replace(out)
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
    }


# --------------------------- 检查 ---------------------------
def read_pack(zip_path: str) -> dict:
    p = Path(zip_path)
    if not p.exists():
        return {"ok": False, "error": "文件不存在"}
    try:
        with zipfile.ZipFile(p) as zf:
            names = zf.namelist()
            if MANIFEST_NAME not in names:
                # 兼容：有人会把清单放在子目录里
                hit = next((n for n in names if n.endswith("/" + MANIFEST_NAME)), "")
                if not hit:
                    return {"ok": False, "error": "这个 zip 里没有 modpack.json，不像是整合包"}
                raw = zf.read(hit).decode("utf-8", "replace")
            else:
                raw = zf.read(MANIFEST_NAME).decode("utf-8", "replace")
            has_mods = any(n.startswith(MODS_PREFIX) and not n.endswith("/") for n in names)
    except zipfile.BadZipFile:
        return {"ok": False, "error": "不是有效的 zip"}
    except OSError as e:
        return {"ok": False, "error": str(e)}

    try:
        data = json.loads(raw)
    except Exception as e:
        return {"ok": False, "error": f"modpack.json 解析失败：{e}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "modpack.json 结构不对"}

    fmt = str(data.get("format") or "")
    if not fmt.startswith("smm-modpack/"):
        return {"ok": False, "error": f"不支持的整合包格式：{fmt or '未知'}"}

    return {
        "ok": True,
        "meta": {k: v for k, v in data.items() if k != "mods"},
        "mods": data.get("mods") or [],
        "has_files": has_mods,
        "path": str(p),
    }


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
            by_uid[m["unique_id"].lower()] = m
        if m.get("folder"):
            by_folder[m["folder"].lower()] = m

    rows = []
    stats = {"total": 0, "installed": 0, "outdated": 0, "missing": 0, "disabled_local": 0}
    for raw in pack["mods"]:
        if not isinstance(raw, dict):
            continue
        uid = str(raw.get("unique_id") or "").lower()
        folder = str(raw.get("folder") or "").lower()
        hit = by_uid.get(uid) or by_folder.get(folder)
        version = str(raw.get("version") or "")
        if hit:
            state = "installed"
            if version and analysis.compare_versions(hit.get("version"), version) < 0:
                state = "outdated"
            if not hit.get("enabled"):
                stats["disabled_local"] += 1
        else:
            state = "missing"
        stats["total"] += 1
        stats[state if state != "disabled_local" else "installed"] += 1
        rows.append(
            {
                **{k: raw.get(k) for k in ("name", "unique_id", "version", "folder",
                                           "nexus_id", "source", "cf_id", "cf_file_id")},
                "state": state,
                "local_version": (hit or {}).get("version") or "",
                "local_enabled": bool((hit or {}).get("enabled")),
            }
        )

    return {
        "ok": True,
        "path": pack["path"],
        "meta": pack["meta"],
        "has_files": pack["has_files"],
        "stats": stats,
        "mods": rows,
        "report": analysis.analyze(
            [
                # 用清单里的依赖关系预演一遍：装完会不会撞车
                {
                    "unique_id": r["unique_id"],
                    "name": r["name"],
                    "folder": r["folder"],
                    "version": r["version"],
                    "enabled": True,
                    "dependencies": next(
                        (
                            m.get("dependencies") or []
                            for m in pack["mods"]
                            if m.get("unique_id") == r["unique_id"]
                        ),
                        [],
                    ),
                }
                for r in rows
                if r.get("unique_id")
            ]
        ),
    }


# --------------------------- 导入 ---------------------------
def import_pack(
    game_path: str,
    mods_root: str,
    zip_path: str,
    *,
    only_missing: bool = True,
    include_disabled: bool = True,
    progress=None,
) -> dict:
    """导入整合包。

    带文件的整合包：直接解开装进目标 Mods。
    只有清单的：返回 pending 列表，由调用方（app.py）丢进下载队列。

    progress(done, total, label) 可选，用于把逐个解包的过程报给下载队列；
    解包是纯磁盘操作，没有字节进度，只能按「第几个模组」报。
    """
    pack = read_pack(zip_path)
    if not pack.get("ok"):
        return pack

    if not mods_root and not gamepath.is_valid_game_dir(game_path):
        return {"ok": False, "error": "游戏路径无效"}
    r = mods_mod.ensure_dirs(game_path, mods_root)

    local = mods_mod.scan(game_path, mods_root)
    have_uid = {str(m.get("unique_id") or "").lower() for m in local.get("mods") or []}
    have_folder = {str(m.get("folder") or "").lower() for m in local.get("mods") or []}

    installed: list[dict] = []
    skipped: list[dict] = []
    pending: list[dict] = []
    errors: list[str] = []

    if pack.get("has_files"):
        import tempfile

        with tempfile.TemporaryDirectory(prefix="smmpack_") as tmp:
            tmpdir = Path(tmp)
            try:
                with zipfile.ZipFile(pack["path"]) as zf:
                    for member in zf.namelist():
                        if member.startswith("/") or ".." in member.split("/"):
                            return {"ok": False, "error": "整合包里有非法路径，已中止"}
                    zf.extractall(tmpdir)
            except Exception as e:
                return {"ok": False, "error": f"解压失败：{e}"}

            src_mods = tmpdir / "mods"
            if not src_mods.is_dir():
                return {"ok": False, "error": "整合包里没有 mods/ 目录"}

            kids = [c for c in sorted(src_mods.iterdir()) if c.is_dir()]
            for i, child in enumerate(kids):
                if progress:
                    try:
                        progress(i, len(kids), child.name)
                    except Exception:  # noqa: BLE001 - 进度回调不该影响安装
                        pass
                manifest = mods_mod._read_manifest(child) or {}
                uid = str(manifest.get("UniqueID") or "").lower()
                name = manifest.get("Name") or child.name
                if only_missing and (uid in have_uid or child.name.lower() in have_folder):
                    skipped.append({"folder": child.name, "name": name, "reason": "already"})
                    continue
                target = r["mods"] / mods_mod._safe_target_name(r["mods"], child.name)
                try:
                    atomic.copy_tree_atomic(child, target)
                    installed.append(
                        {
                            "folder": target.name,
                            "name": name,
                            "unique_id": manifest.get("UniqueID") or "",
                            "version": manifest.get("Version") or "",
                        }
                    )
                except Exception as e:
                    errors.append(f"{name}：{e}")
    else:
        for raw in pack["mods"]:
            if not isinstance(raw, dict):
                continue
            uid = str(raw.get("unique_id") or "").lower()
            folder = str(raw.get("folder") or "").lower()
            if only_missing and (uid in have_uid or folder in have_folder):
                skipped.append(
                    {"folder": raw.get("folder") or "", "name": raw.get("name") or "", "reason": "already"}
                )
                continue
            nexus_id = int(raw.get("nexus_id") or 0)
            cf_id = int(raw.get("cf_id") or 0)
            # 来源以清单记录为准；旧包没记 source 时有哪个 ID 用哪个
            source = str(raw.get("source") or "")
            if source == "curseforge" and cf_id > 0:
                use_cf = True
            elif nexus_id > 0:
                use_cf = False
            else:
                use_cf = cf_id > 0
            if nexus_id > 0 or cf_id > 0:
                pending.append(
                    {
                        "name": raw.get("name") or "",
                        "folder": raw.get("folder") or "",
                        "unique_id": raw.get("unique_id") or "",
                        "source": "curseforge" if use_cf else "nexus",
                        "nexus_id": nexus_id,
                        "cf_id": cf_id,
                        "cf_file_id": int(raw.get("cf_file_id") or 0),
                        "version": raw.get("version") or "",
                    }
                )
            else:
                errors.append(
                    f"{raw.get('name') or '?'}：清单里没有 Nexus/CurseForge ID，也不是带文件的整合包，装不了"
                )

    return {
        "ok": bool(installed or pending) or not errors,
        "meta": pack["meta"],
        "installed": installed,
        "skipped": skipped,
        "pending": pending,
        "errors": errors,
    }