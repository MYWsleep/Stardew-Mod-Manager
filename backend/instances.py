"""多实例：一套 Mod 组合 = 一个实例。

SWL 的做法是给每个实例一个独立目录 + 一套配置。星露谷这边更轻：SMAPI 原生支持
`--mods-path` 指定 Mods 目录，所以实例不需要复制游戏本体，只需要换一个路径。

  - default 实例：mods_path 为空，指游戏目录下的 Mods —— 老用户的现有数据原地不动。
  - 其他实例：mods_path = %APPDATA%/StardewModManager/instances/<id>/Mods

切实例 = 改一个 active 字段，启动时把对应路径传给 SMAPI。
所有读-改-写都在模块级 _LOCK 内完成；实例目录只允许 INSTANCES_DIR 的直接子目录，
删除前会核对注册表里的 mods_path 归属（H6/M14）。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path

from . import atomic, config

FILE = config.DATA_DIR / "instances.json"
INSTANCES_DIR = config.DATA_DIR / "instances"
TRASH_DIR = INSTANCES_DIR / ".trash"
DEFAULT_ID = "default"
MAX_NAME_LEN = 60

_SLUG_BAD = re.compile(r"[^a-z0-9_-]+")
_ID_OK = re.compile(r"^[a-z0-9_-]{1,64}$")
_LOCK = threading.RLock()


def _valid_id(inst_id: str) -> bool:
    return bool(isinstance(inst_id, str) and _ID_OK.fullmatch(inst_id))


def _new_id(seed: str = "", taken: set | None = None) -> str:
    base = _SLUG_BAD.sub("-", (seed or "instance").lower()).strip("-")[:18] or "instance"
    stamp = time.strftime("%y%m%d%H%M%S")
    taken_l = {str(t).lower() for t in (taken or set())}
    cand = f"{base}-{stamp}"
    n = 2
    # 中文名 slug 后只剩 "instance"，同一秒建两个就会撞号 —— 撞了就往后加序号。
    # NTFS 大小写不敏感：撞号判断不分大小写，并避开同名文件/目录。
    while cand.lower() in taken_l or cand.lower() == DEFAULT_ID or dir_of(cand).exists():
        cand = f"{base}-{stamp}-{n}"
        n += 1
    return cand


def _default_instance() -> dict:
    return {
        "id": DEFAULT_ID,
        "name": "默认（游戏目录）",
        "mods_path": "",
        "note": "",
        "created": 0,
        "locked": True,
    }


def _safe_created(v) -> int:
    try:
        if isinstance(v, bool):
            return 0
        return max(0, int(float(v)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _clean(item: dict) -> dict:
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or "未命名"),
        "mods_path": str(item.get("mods_path") or ""),
        "note": str(item.get("note") or ""),
        "created": _safe_created(item.get("created")),
        "locked": bool(item.get("locked")),
    }


def _normalize(raw) -> dict:
    """把注册表规范成可信结构：坏条目隔离掉、重复 id 去重、default 唯一且第一、active 有效。"""
    if not isinstance(raw, dict):
        raw = {}
    items_in = raw.get("instances")
    if not isinstance(items_in, list):
        items_in = []
    out: list[dict] = []
    seen: set[str] = set()
    default_raw = None
    for it in items_in:
        if not isinstance(it, dict):
            continue
        iid = it.get("id")
        if not isinstance(iid, str) or not _valid_id(iid):
            continue
        iid = iid.strip()
        if iid == DEFAULT_ID:
            if default_raw is None:
                default_raw = it
            continue
        if iid.lower() in seen:
            continue
        seen.add(iid.lower())
        c = _clean(it)
        c["id"] = iid
        c["locked"] = False
        out.append(c)
    # default 永远在，且排第一；它的 mods_path 必须是空（游戏目录）
    d = _default_instance()
    if isinstance(default_raw, dict):
        d["name"] = str(default_raw.get("name") or d["name"])
        d["note"] = str(default_raw.get("note") or "")
        d["created"] = _safe_created(default_raw.get("created"))
    # 若 default 之外的条目误用了 "default" 的大小写变体（Default），按无效处理
    out = [i for i in out if i["id"].lower() != DEFAULT_ID]
    ids = {DEFAULT_ID} | {i["id"] for i in out}
    active = raw.get("active")
    if not isinstance(active, str) or active not in ids:
        active = DEFAULT_ID
    version = raw.get("version")
    try:
        version = int(version) if version is not None else 1
    except (TypeError, ValueError):
        version = 1
    return {"version": version, "active": active, "instances": [d] + out}


def _load() -> dict:
    data = atomic.read_json(FILE, None)
    return _normalize(data)


def _save(data: dict) -> None:
    atomic.write_json(FILE, data)


def dir_of(inst_id: str) -> Path:
    if not _valid_id(inst_id):
        raise ValueError(f"非法的实例 id: {inst_id!r}")
    return INSTANCES_DIR / inst_id


def mods_dir_of(item: dict):
    """实例的 Mods 目录；没有独立目录（default 实例）时返回 None。"""
    p = (item.get("mods_path") or "").strip()
    return Path(p) if p else None


def _count_mods(item: dict, game_path: str) -> dict:
    from . import mods as mods_mod

    mp = (item.get("mods_path") or "").strip()
    if mp:
        root = Path(mp)
        if not root.exists():
            return {"enabled": 0, "disabled": 0, "exists": False, "total": 0}
        res = mods_mod.scan(str(root.parent), mods_root=str(root))
    else:
        if not game_path:
            return {"enabled": 0, "disabled": 0, "exists": False, "total": 0}
        res = mods_mod.scan(game_path)
    # 只统计真正解析出 mod 的目录：Mods 下可能还有日志夹、临时目录之类
    return {
        "enabled": res.get("enabled", 0),
        "disabled": res.get("disabled", 0),
        "exists": True,
        "total": res.get("total", 0),
    }


def list_instances(game_path: str = "") -> dict:
    with _LOCK:
        data = _load()
        items = []
        for raw in data["instances"]:
            it = _clean(raw)
            it.update(_count_mods(it, game_path))
            it["active"] = it["id"] == data.get("active")
            items.append(it)
        return {"ok": True, "active": data.get("active", DEFAULT_ID), "instances": items}


def get(inst_id: str) -> dict | None:
    with _LOCK:
        for raw in _load()["instances"]:
            if str(raw.get("id")) == inst_id:
                return _clean(raw)
        return None


def active(game_path: str = "") -> dict:
    with _LOCK:
        data = _load()
        aid = data.get("active") or DEFAULT_ID
        for raw in data["instances"]:
            if str(raw.get("id")) == aid:
                return _clean(raw)
        return _clean(_default_instance())


def active_mods_root(game_path: str = "") -> str:
    """当前实例的 Mods 路径；空字符串表示"用游戏目录的 Mods"。"""
    return active(game_path).get("mods_path") or ""


def _copy_mod_tree(src_root: Path, dst_mods: Path, dst_disabled: Path) -> tuple[int, int, int]:
    """把源 Mods/ 与源 Mods.disabled/ 的内容复制到目标暂存目录。

    只复制非隐藏子目录（真正的 mod 文件夹）。返回 (启用数, 禁用数, 未复制的顶层散文件数)。
    """
    copied = 0
    copied_disabled = 0
    skipped_files = 0
    for child in sorted(src_root.iterdir()):
        if child.name.startswith("."):
            continue
        if child.is_dir():
            shutil.copytree(child, dst_mods / child.name)
            copied += 1
        else:
            skipped_files += 1
    src_disabled = src_root.parent / "Mods.disabled"
    if src_disabled.is_dir():
        dst_disabled.mkdir(parents=True, exist_ok=True)
        for child in sorted(src_disabled.iterdir()):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                shutil.copytree(child, dst_disabled / child.name)
                copied_disabled += 1
            else:
                skipped_files += 1
    return copied, copied_disabled, skipped_files


def create(name: str, *, clone_from: str = "", note: str = "", game_path: str = "") -> dict:
    clean_name = (name or "").strip()
    if not clean_name:
        return {"ok": False, "error": "实例名不能为空"}
    if len(clean_name) > MAX_NAME_LEN:
        return {"ok": False, "error": f"实例名过长（最多 {MAX_NAME_LEN} 个字符）"}
    with _LOCK:
        data = _load()
        if any(str(i.get("name")) == clean_name for i in data["instances"]):
            return {"ok": False, "error": f"已经有叫「{clean_name}」的实例了"}

        inst_id = _new_id(clean_name, {str(i.get("id")) for i in data["instances"]})
        target = dir_of(inst_id)
        staging = INSTANCES_DIR / f".new-{inst_id}-{time.time_ns()}"
        mods_staging = staging / "Mods"
        try:
            INSTANCES_DIR.mkdir(parents=True, exist_ok=True)
            # 先独占建暂存目录：同名/同 id 并发不会共用目录
            mods_staging.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return {"ok": False, "error": "实例目录已存在，请重试"}
        except OSError as e:
            return {"ok": False, "error": f"建目录失败：{e}"}

        copied = 0
        copied_disabled = 0
        skipped_files = 0
        try:
            if clone_from:
                src = get(clone_from)
                if not src:
                    atomic.remove_tree(staging)
                    return {"ok": False, "error": "找不到要克隆的实例"}
                src_root = mods_dir_of(src)
                if not src_root:
                    # 默认实例没有独立目录，源就是游戏目录下的 Mods
                    if not game_path:
                        atomic.remove_tree(staging)
                        return {"ok": False, "error": "克隆默认实例需要先设置游戏路径"}
                    try:
                        from . import gamepath
                        if not gamepath.is_valid_game_dir(game_path):
                            raise ValueError
                    except Exception:
                        atomic.remove_tree(staging)
                        return {"ok": False, "error": "游戏路径无效，无法克隆默认实例"}
                    src_root = Path(game_path) / "Mods"
                if not src_root.is_dir():
                    atomic.remove_tree(staging)
                    return {"ok": False, "error": f"克隆源不存在：{src_root}"}
                copied, copied_disabled, skipped_files = _copy_mod_tree(
                    src_root, mods_staging, staging / "Mods.disabled")

            # 整个实例目录原子换入（同一卷 rename）
            try:
                atomic._replace(staging, target)
            except OSError as e:
                atomic.remove_tree(staging)
                return {"ok": False, "error": f"实例目录落盘失败：{e}"}
        except Exception as e:
            atomic.remove_tree(staging)
            return {"ok": False, "error": f"克隆失败：{e}"}

        item = {
            "id": inst_id,
            "name": clean_name,
            "mods_path": str(target / "Mods"),
            "note": note or "",
            "created": int(time.time()),
            "locked": False,
        }
        data["instances"].append(item)
        try:
            _save(data)
        except Exception as e:
            # 回滚：注册表没写成功，不能留下孤儿目录
            atomic.remove_tree(target)
            return {"ok": False, "error": f"保存实例列表失败：{e}"}
        res = {"ok": True, "instance": _clean(item), "cloned": copied,
               "cloned_disabled": copied_disabled}
        if skipped_files:
            res["warning"] = f"{skipped_files} 个散落在 Mods 根目录的文件未复制"
            res["skipped_files"] = skipped_files
        return res


def rename(inst_id: str, name: str) -> dict:
    if inst_id == DEFAULT_ID:
        return {"ok": False, "error": "默认实例不能改名"}
    clean_name = (name or "").strip()
    if not clean_name:
        return {"ok": False, "error": "名字不能为空"}
    if len(clean_name) > MAX_NAME_LEN:
        return {"ok": False, "error": f"实例名过长（最多 {MAX_NAME_LEN} 个字符）"}
    with _LOCK:
        data = _load()
        if any(
            str(i.get("name")) == clean_name and str(i.get("id")) != inst_id
            for i in data["instances"]
        ):
            return {"ok": False, "error": "重名了"}
        for i in data["instances"]:
            if str(i.get("id")) == inst_id:
                old = i.get("name")
                i["name"] = clean_name
                try:
                    _save(data)
                except Exception as e:
                    i["name"] = old
                    return {"ok": False, "error": f"保存失败：{e}"}
                return {"ok": True, "instance": _clean(i)}
        return {"ok": False, "error": "找不到这个实例"}


def set_note(inst_id: str, note: str) -> dict:
    with _LOCK:
        data = _load()
        for i in data["instances"]:
            if str(i.get("id")) == inst_id:
                old = i.get("note")
                i["note"] = (note or "")[:400]
                try:
                    _save(data)
                except Exception as e:
                    i["note"] = old
                    return {"ok": False, "error": f"保存失败：{e}"}
                return {"ok": True, "instance": _clean(i)}
        return {"ok": False, "error": "找不到这个实例"}


def activate(inst_id: str) -> dict:
    with _LOCK:
        data = _load()
        if not any(str(i.get("id")) == inst_id for i in data["instances"]):
            return {"ok": False, "error": "找不到这个实例"}
        old = data.get("active")
        data["active"] = inst_id
        try:
            _save(data)
        except Exception as e:
            data["active"] = old
            return {"ok": False, "error": f"保存失败：{e}"}
        return {"ok": True, "active": inst_id}


def _owned_dir(inst_id: str, item: dict) -> tuple[Path | None, str]:
    """校验实例目录确实归注册表里这条记录所有：INSTANCES_DIR 的直接子目录 + mods_path 对得上。"""
    if not _valid_id(inst_id) or inst_id == DEFAULT_ID:
        return None, "非法的实例 id"
    target = INSTANCES_DIR / inst_id
    try:
        base = INSTANCES_DIR.resolve()
        resolved = target.resolve()
    except OSError as e:
        return None, f"无法解析实例目录：{e}"
    if resolved.parent != base:
        return None, "实例目录不在实例根目录下，已拒绝操作"
    stored = (item.get("mods_path") or "").strip()
    if not stored:
        return None, "实例记录缺少 mods_path，已拒绝操作"
    try:
        stored_resolved = Path(stored).resolve()
    except OSError:
        stored_resolved = Path(stored)
    expected = (resolved / "Mods").resolve()
    # Windows 大小写不敏感：用 normcase 比较
    if os.path.normcase(str(stored_resolved)) != os.path.normcase(str(expected)):
        return None, "实例 mods_path 与目录不符，已拒绝操作"
    return target, ""


def remove(inst_id: str, *, purge: bool = False) -> dict:
    if inst_id == DEFAULT_ID:
        return {"ok": False, "error": "默认实例不能删"}
    if not _valid_id(inst_id):
        return {"ok": False, "error": "非法的实例 id"}
    with _LOCK:
        data = _load()
        item = next((i for i in data["instances"] if str(i.get("id")) == inst_id), None)
        if item is None:
            return {"ok": False, "error": "找不到这个实例"}
        target, why = _owned_dir(inst_id, item)
        if target is None:
            return {"ok": False, "error": why}

        old_data = {"version": data.get("version", 1), "active": data.get("active"),
                    "instances": [dict(i) for i in data["instances"]]}
        data["instances"] = [i for i in data["instances"] if str(i.get("id")) != inst_id]
        if data.get("active") == inst_id:
            data["active"] = DEFAULT_ID
        # 先落注册表；落盘失败时磁盘上的实例目录原封不动
        try:
            _save(data)
        except Exception as e:
            return {"ok": False, "error": f"保存实例列表失败：{e}"}

        moved = ""
        # 防止目录在校验后被换成链接：移入垃圾桶前再看一眼
        if atomic.is_link(target):
            _save(old_data)
            return {"ok": False, "error": "实例目录是链接，已拒绝操作"}
        if target.exists():
            if purge:
                if not atomic.remove_tree(target):
                    _save(old_data)
                    return {"ok": False, "error": "删除失败：文件被占用"}
            else:
                try:
                    TRASH_DIR.mkdir(parents=True, exist_ok=True)
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    dest = atomic.move_into(target, TRASH_DIR, suffix=f"_{stamp}")
                    moved = str(dest)
                except Exception as e:
                    try:
                        _save(old_data)
                    except Exception:
                        pass
                    return {"ok": False, "error": f"移入回收站失败：{e}"}
        return {"ok": True, "trashed": moved, "purged": bool(purge)}


def duplicate(inst_id: str, name: str, game_path: str = "", note: str | None = None) -> dict:
    src = get(inst_id)
    if note is None:
        note = (src or {}).get("note", "") or ""
    return create(name or "副本", clone_from=inst_id, note=note, game_path=game_path)


# --------------------------- 启动游戏 ---------------------------
def launch(game_path: str, inst_id: str = "", *, extra_args: list[str] | None = None) -> dict:
    """用 SMAPI 启动，并把实例的 Mods 路径传进去。

    SMAPI 支持 `--mods-path <dir>`。没装 SMAPI 时直接起原版游戏（没有 Mod）。
    """
    import subprocess
    from pathlib import Path as _P

    if not game_path or not (_P(game_path) / "Stardew Valley.exe").exists():
        return {"ok": False, "error": "游戏路径无效"}

    item = get(inst_id) if inst_id else active(game_path)
    if not item:
        return {"ok": False, "error": "找不到这个实例"}
    mods_root = item.get("mods_path") or ""
    if mods_root and not _P(mods_root).is_dir():
        return {"ok": False, "error": f"实例的 Mods 目录不存在：{mods_root}"}

    root = _P(game_path)
    smapi_exe = root / "StardewModdingAPI.exe"
    if not smapi_exe.exists():
        return {
            "ok": False,
            "error": "没装 SMAPI，装了才有 Mod。现在启动会是原版游戏。",
            "need_smapi": True,
            "plain_exe": str(root / "Stardew Valley.exe"),
        }

    cmd = [str(smapi_exe)]
    if mods_root and _P(mods_root) != (root / "Mods"):
        cmd += ["--mods-path", mods_root]
    if extra_args:
        cmd += [str(a) for a in extra_args]

    try:
        subprocess.Popen(cmd, cwd=str(root))
    except Exception as e:
        return {"ok": False, "error": f"启动失败：{e}"}
    return {
        "ok": True,
        "cmd": " ".join(cmd),
        "instance": item.get("name"),
        "mods_root": mods_root or str(root / "Mods"),
    }
