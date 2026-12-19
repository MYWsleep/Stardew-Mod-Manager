"""多实例：一套 Mod 组合 = 一个实例。

SWL 的做法是给每个实例一个独立目录 + 一套配置。星露谷这边更轻：SMAPI 原生支持
`--mods-path` 指定 Mods 目录，所以实例不需要复制游戏本体，只需要换一个路径。

  - default 实例：mods_path 为空，指游戏目录下的 Mods —— 老用户的现有数据原地不动。
  - 其他实例：mods_path = %APPDATA%/StardewModManager/instances/<id>/Mods

切实例 = 改一个 active 字段，启动时把对应路径传给 SMAPI。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import atomic, config

FILE = config.DATA_DIR / "instances.json"
INSTANCES_DIR = config.DATA_DIR / "instances"
TRASH_DIR = INSTANCES_DIR / ".trash"
DEFAULT_ID = "default"

_SLUG_BAD = re.compile(r"[^a-z0-9_-]+")


def _new_id(seed: str = "", taken: set | None = None) -> str:
    base = _SLUG_BAD.sub("-", (seed or "instance").lower()).strip("-")[:18] or "instance"
    stamp = time.strftime("%y%m%d%H%M%S")
    taken = taken or set()
    cand = f"{base}-{stamp}"
    n = 2
    # 中文名 slug 后只剩 "instance"，同一秒建两个就会撞号 —— 撞了就往后加序号
    while cand in taken or dir_of(cand).exists():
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


def _load() -> dict:
    data = atomic.read_json(FILE, None)
    if not isinstance(data, dict):
        data = {"version": 1, "active": DEFAULT_ID, "instances": [_default_instance()]}
    items = data.get("instances")
    if not isinstance(items, list) or not items:
        data["instances"] = [_default_instance()]
    # 保证 default 一定在，且永远排第一
    if not any(str(i.get("id")) == DEFAULT_ID for i in data["instances"] if isinstance(i, dict)):
        data["instances"].insert(0, _default_instance())
    data.setdefault("version", 1)
    if not data.get("active"):
        data["active"] = DEFAULT_ID
    return data


def _save(data: dict) -> None:
    atomic.write_json(FILE, data)


def _clean(item: dict) -> dict:
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or "未命名"),
        "mods_path": str(item.get("mods_path") or ""),
        "note": str(item.get("note") or ""),
        "created": int(item.get("created") or 0),
        "locked": bool(item.get("locked")),
    }


def dir_of(inst_id: str) -> Path:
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
    data = _load()
    items = []
    for raw in data["instances"]:
        if not isinstance(raw, dict):
            continue
        it = _clean(raw)
        it.update(_count_mods(it, game_path))
        it["active"] = it["id"] == data.get("active")
        items.append(it)
    return {"ok": True, "active": data.get("active", DEFAULT_ID), "instances": items}


def get(inst_id: str) -> dict | None:
    for raw in _load()["instances"]:
        if isinstance(raw, dict) and str(raw.get("id")) == inst_id:
            return _clean(raw)
    return None


def active(game_path: str = "") -> dict:
    data = _load()
    aid = data.get("active") or DEFAULT_ID
    for raw in data["instances"]:
        if isinstance(raw, dict) and str(raw.get("id")) == aid:
            return _clean(raw)
    return _clean(_default_instance())


def active_mods_root(game_path: str = "") -> str:
    """当前实例的 Mods 路径；空字符串表示"用游戏目录的 Mods"。"""
    return active(game_path).get("mods_path") or ""


def create(name: str, *, clone_from: str = "", note: str = "", game_path: str = "") -> dict:
    data = _load()
    clean_name = (name or "").strip()
    if not clean_name:
        return {"ok": False, "error": "实例名不能为空"}
    if any(str(i.get("name")) == clean_name for i in data["instances"] if isinstance(i, dict)):
        return {"ok": False, "error": f"已经有叫「{clean_name}」的实例了"}

    inst_id = _new_id(clean_name, {str(i.get("id")) for i in data["instances"] if isinstance(i, dict)})
    target = dir_of(inst_id)
    mods_path = target / "Mods"
    try:
        mods_path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": f"建目录失败：{e}"}

    copied = 0
    if clone_from:
        src = get(clone_from)
        if not src:
            atomic.remove_tree(target)
            return {"ok": False, "error": "找不到要克隆的实例"}
        src_root = mods_dir_of(src)
        if not src_root:
            # 默认实例没有独立目录，源就是游戏目录下的 Mods
            if not game_path:
                atomic.remove_tree(target)
                return {"ok": False, "error": "克隆默认实例需要先设置游戏路径"}
            src_root = Path(game_path) / "Mods"
        if src_root.is_dir():
            try:
                import shutil

                for child in sorted(src_root.iterdir()):
                    # 跳过隐藏目录（暂存/备份之类），只克隆真正的 mod 文件夹
                    if child.is_dir() and not child.name.startswith("."):
                        shutil.copytree(child, mods_path / child.name)
                        copied += 1
            except Exception as e:
                atomic.remove_tree(target)
                return {"ok": False, "error": f"克隆失败：{e}"}

    item = {
        "id": inst_id,
        "name": clean_name,
        "mods_path": str(mods_path),
        "note": note or "",
        "created": int(time.time()),
        "locked": False,
    }
    data["instances"].append(item)
    _save(data)
    return {"ok": True, "instance": _clean(item), "cloned": copied}


def rename(inst_id: str, name: str) -> dict:
    if inst_id == DEFAULT_ID:
        return {"ok": False, "error": "默认实例不能改名"}
    clean_name = (name or "").strip()
    if not clean_name:
        return {"ok": False, "error": "名字不能为空"}
    data = _load()
    if any(
        str(i.get("name")) == clean_name and str(i.get("id")) != inst_id
        for i in data["instances"]
        if isinstance(i, dict)
    ):
        return {"ok": False, "error": "重名了"}
    for i in data["instances"]:
        if isinstance(i, dict) and str(i.get("id")) == inst_id:
            i["name"] = clean_name
            _save(data)
            return {"ok": True, "instance": _clean(i)}
    return {"ok": False, "error": "找不到这个实例"}


def set_note(inst_id: str, note: str) -> dict:
    data = _load()
    for i in data["instances"]:
        if isinstance(i, dict) and str(i.get("id")) == inst_id:
            i["note"] = (note or "")[:400]
            _save(data)
            return {"ok": True, "instance": _clean(i)}
    return {"ok": False, "error": "找不到这个实例"}


def activate(inst_id: str) -> dict:
    data = _load()
    if not any(str(i.get("id")) == inst_id for i in data["instances"] if isinstance(i, dict)):
        return {"ok": False, "error": "找不到这个实例"}
    data["active"] = inst_id
    _save(data)
    return {"ok": True, "active": inst_id}


def remove(inst_id: str, *, purge: bool = False) -> dict:
    if inst_id == DEFAULT_ID:
        return {"ok": False, "error": "默认实例不能删"}
    data = _load()
    keep = [i for i in data["instances"] if not (isinstance(i, dict) and str(i.get("id")) == inst_id)]
    if len(keep) == len(data["instances"]):
        return {"ok": False, "error": "找不到这个实例"}
    target = dir_of(inst_id)
    moved = ""
    if target.exists():
        if purge:
            if not atomic.remove_tree(target):
                return {"ok": False, "error": "删除失败：文件被占用"}
        else:
            TRASH_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            dest = atomic.move_into(target, TRASH_DIR, suffix=f"_{stamp}")
            moved = str(dest)
    data["instances"] = keep
    if data.get("active") == inst_id:
        data["active"] = DEFAULT_ID
    _save(data)
    return {"ok": True, "trashed": moved, "purged": bool(purge)}


def duplicate(inst_id: str, name: str, game_path: str = "") -> dict:
    return create(name or "副本", clone_from=inst_id, game_path=game_path)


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