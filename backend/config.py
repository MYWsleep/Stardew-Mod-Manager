"""配置管理：路径、Nexus API Key、用户偏好。

API Key 存储：Windows 上用 DPAPI（CryptProtectData，绑定当前用户）加密后
带 ``dpapi:v1:`` 前缀存进 config.json；旧版明文在首次读取时自动迁移。
非 Windows 平台没有 DPAPI，保持明文（开发/测试环境）。解密失败（换了
用户/机器）时该 Key 回退为空，但保存时保留原密文不覆盖（仅当配置文件未被
别人改动、且用户没有显式清除该 Key 时），避免把还能在原机器上解开的密文
冲掉。所有「读-改-写」应通过 update() 在同一把锁内完成，避免并发丢更新。
"""
from __future__ import annotations

import base64
import copy
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import atomic

APP_NAME = "StardewModManager"


def _default_data_dir() -> Path:
    appdata = (os.environ.get("APPDATA") or "").strip()
    if appdata:
        return Path(appdata) / APP_NAME
    if sys.platform == "win32":
        # APPDATA 缺失时不能退化成相对路径（会随 cwd 飘）
        return Path.home() / "AppData" / "Roaming" / APP_NAME
    return Path.home() / ".config" / APP_NAME


DATA_DIR = _default_data_dir()
CONFIG_FILE = DATA_DIR / "config.json"

DEFAULTS: dict[str, Any] = {
    "game_path": "",
    "nexus_api_key": "",
    "cf_api_key": "",
    "update_repo": "",
    "theme": "dark",
    "auto_backup": True,
    "confirm_delete": True,
    "disclaimer_ack": "",
    "lang": "zh-CN",
    "view_mode": "grid",
    "window": {"width": 1280, "height": 820},
}

_SECRET_KEYS = ("nexus_api_key", "cf_api_key")
_DPAPI_PREFIX = "dpapi:v1:"

_LOCK = threading.RLock()
# (mtime_ns, size, 已解密的配置) —— load() 每次只 stat 一下，没变就用缓存。
_cache: tuple[int, int, dict[str, Any]] | None = None
# 解不开的密文原文 -> (密文, 读到它时的文件签名)。save() 时若对应 Key 仍为空、
# 且文件没被别人改过（签名一致），把原密文写回去不覆盖；否则丢弃，不再「复活」。
_undecryptable: dict[str, tuple[str, tuple[int, int] | None]] = {}
# 最近一次 load/save 给用户看的提示（配置损坏已备份、DPAPI 迁移失败等）。
LAST_WARNING: str = ""
# 最近一次因损坏而备份的路径
LAST_BACKUP: str = ""


def ensure_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


# --------------------------- DPAPI ---------------------------
def _dpapi(data: bytes, protect: bool) -> bytes | None:
    """调 crypt32 做 DPAPI 加/解密。非 Windows 或失败返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        buf = ctypes.create_string_buffer(data, len(data))
        src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        dst = _Blob()
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1：不弹任何 UI
        if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(dst)):
            return None
        try:
            return ctypes.string_at(dst.pbData, dst.cbData)
        finally:
            kernel32.LocalFree(dst.pbData)
    except Exception:
        return None


def _protect(plain: str) -> str | None:
    """明文 -> 带前缀的密文字符串；不支持/失败返回 None。"""
    if not plain:
        return plain
    blob = _dpapi(plain.encode("utf-8"), True)
    if blob is None:
        return None
    return _DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")


def _unprotect(stored: str) -> str | None:
    """带前缀的密文 -> 明文；失败返回 None。"""
    try:
        blob = base64.b64decode(stored[len(_DPAPI_PREFIX):].encode("ascii"))
    except Exception:
        return None
    plain = _dpapi(blob, False)
    if plain is None:
        return None
    try:
        return plain.decode("utf-8")
    except Exception:
        return None


# 真正的 DPAPI blob 以 dwVersion=1 + 固定 provider GUID 开头（小端 GUID 字节序）。
# 用来区分「别处/别的用户加密、当前解不开的密文」与「明文 Key 恰好以 dpapi:v1: 开头」。
_DPAPI_BLOB_GUID = bytes.fromhex("d08c9ddf0115d1118c7a00c04fc297eb")


def _looks_like_dpapi_blob(stored: str) -> bool:
    try:
        raw = base64.b64decode(stored[len(_DPAPI_PREFIX):].encode("ascii"), validate=True)
    except Exception:
        return False
    return len(raw) >= 64 and raw[:4] == b"\x01\x00\x00\x00" and raw[4:20] == _DPAPI_BLOB_GUID


def _decode_secrets(cfg: dict[str, Any], sig: tuple[int, int] | None) -> bool:
    """把 cfg 里的密钥字段就地解密。返回是否发现旧明文（需要迁移落盘）。"""
    legacy_plain = False
    for key in _SECRET_KEYS:
        val = cfg.get(key)
        if not isinstance(val, str):
            if val not in (None, ""):
                # 非字符串（手工改坏的 config）：当空处理，别让 .strip() 之类炸掉
                cfg[key] = ""
            val = ""
        ent = _undecryptable.get(key)
        if ent is not None and (ent[1] != sig or ent[0] != val):
            # 文件签名变了或字段值已变：旧的「解不开」绑定过期，不再回写
            _undecryptable.pop(key, None)
        if not val:
            continue
        if val.startswith(_DPAPI_PREFIX):
            plain = _unprotect(val)
            if plain is None:
                if _looks_like_dpapi_blob(val):
                    # 真是 DPAPI 密文但当前解不开：先隐藏，保存时按签名保留原密文（M11）
                    _undecryptable[key] = (val, sig)
                    cfg[key] = ""
                elif sys.platform == "win32":
                    # 不是合法的 DPAPI blob：是恰好以 dpapi:v1: 开头的旧版明文 Key，
                    # 按普通明文迁移加密（L22），不再永远当成解不开的密文
                    legacy_plain = True
            else:
                _undecryptable.pop(key, None)
                cfg[key] = plain
        elif sys.platform == "win32":
            # 旧版明文：标记迁移，load() 读完会加密写回
            legacy_plain = True
    return legacy_plain


def _encode_secrets(cfg: dict[str, Any], sig: tuple[int, int] | None) -> tuple[dict[str, Any], list[str], list[str]]:
    """生成落盘用的副本。

    返回 (落盘字典, 写盘成功后应清掉的 _undecryptable 键, DPAPI 加密失败的键)。
    本函数不改全局 _undecryptable —— 清理由写盘成功后调用方执行（M13）。
    cfg 是明文域：新值无论长什么样（哪怕以 dpapi:v1: 开头）都要真正加密。
    """
    out = copy.deepcopy(cfg)
    cleared: list[str] = []
    failed: list[str] = []
    for key in _SECRET_KEYS:
        val = out.get(key)
        if not isinstance(val, str):
            out[key] = ""
            val = ""
        if val:
            enc = _protect(val)
            if enc is not None:
                out[key] = enc
                cleared.append(key)
            else:
                # DPAPI 不可用（非 Windows / 调用失败）：保持明文，应用照常工作
                if sys.platform == "win32":
                    failed.append(key)
        else:
            ent = _undecryptable.get(key)
            if ent is not None and ent[1] == sig and sig is not None:
                out[key] = ent[0]
            else:
                out[key] = ""
                if ent is not None:
                    cleared.append(key)
    return out, cleared, failed


# --------------------------- 读写 ---------------------------
def _stat_sig() -> tuple[int, int] | None:
    try:
        st = CONFIG_FILE.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _write_file(payload: dict[str, Any]) -> None:
    ensure_dir()
    atomic.write_bytes(CONFIG_FILE, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))


def _backup_corrupt(raw: bytes) -> Path | None:
    """把损坏的 config.json 原样留一份备份，返回备份路径。"""
    global LAST_BACKUP
    try:
        ensure_dir()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dest = CONFIG_FILE.with_name(CONFIG_FILE.name + f".broken.{stamp}")
        i = 2
        while dest.exists():
            dest = CONFIG_FILE.with_name(CONFIG_FILE.name + f".broken.{stamp}_{i}")
            i += 1
        atomic.write_bytes(dest, raw)
        LAST_BACKUP = str(dest)
        return dest
    except Exception:
        return None


def _parse_config_bytes(raw: bytes) -> Any:
    """UTF-8（含 BOM）优先，失败再试 GBK（旧版记事本另存）。都不行抛 ValueError。"""
    text = None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("gbk")
        except UnicodeDecodeError as e:
            raise ValueError("配置文件编码无法识别") from e
    return json.loads(text)


def load() -> dict[str, Any]:
    """读配置（带 mtime 缓存）。返回深拷贝，调用方随便改不污染缓存。

    config.json 解析失败时：先把原文件备份成 config.json.broken.<时间>，回退默认值，
    并在 LAST_WARNING 里留下提示；下一次保存不会无声无息把用户的旧配置冲掉。
    """
    global _cache, LAST_WARNING
    ensure_dir()
    with _LOCK:
        sig = _stat_sig()
        if sig is not None and _cache is not None and _cache[:2] == sig:
            return copy.deepcopy(_cache[2])

        cfg = copy.deepcopy(DEFAULTS)
        corrupt = False
        if sig is not None:
            try:
                raw_bytes = CONFIG_FILE.read_bytes()
                parsed = _parse_config_bytes(raw_bytes)
                if isinstance(parsed, dict):
                    cfg.update(parsed)
                else:
                    corrupt = True
            except Exception:
                corrupt = True
                try:
                    raw_bytes = CONFIG_FILE.read_bytes()
                except OSError:
                    raw_bytes = b""
            if corrupt:
                bak = _backup_corrupt(raw_bytes)
                if bak is not None:
                    LAST_WARNING = f"配置文件损坏，已备份到 {bak.name} 并恢复默认设置"
                else:
                    LAST_WARNING = "配置文件损坏，已恢复默认设置（备份失败）"

        migrated = _decode_secrets(cfg, sig) if not corrupt else False
        if corrupt:
            # 损坏文件里没有可信密文，旧绑定一并作废
            _undecryptable.clear()
        if migrated and sys.platform == "win32":
            # 旧明文迁移：加密写回。写失败不缓存，下次 load 再试（M12）。
            try:
                payload, cleared, failed = _encode_secrets(cfg, sig)
                _write_file(payload)
                for k in cleared:
                    _undecryptable.pop(k, None)
                if failed:
                    LAST_WARNING = "DPAPI 加密失败，API Key 暂以明文保存"
                    _cache = None
                    return cfg
                sig = _stat_sig()
            except Exception:
                _cache = None
                return cfg
        if sig is not None:
            _cache = (sig[0], sig[1], copy.deepcopy(cfg))
        else:
            _cache = None
        return cfg


def save(cfg: dict[str, Any]) -> None:
    global _cache, LAST_WARNING
    with _LOCK:
        cur_sig = _stat_sig()
        payload, cleared, failed = _encode_secrets(cfg, cur_sig)
        _write_file(payload)
        # M13：只有真正写盘成功后才丢弃旧的「解不开」记录
        for k in cleared:
            _undecryptable.pop(k, None)
        if failed:
            LAST_WARNING = "DPAPI 加密失败，API Key 暂以明文保存"
        sig = _stat_sig()
        # 缓存存明文版（load 的语义），与文件 sig 对齐
        clean = copy.deepcopy(cfg)
        for k in _SECRET_KEYS:
            if not isinstance(clean.get(k), str):
                clean[k] = ""
        _cache = (sig[0], sig[1], clean) if sig else None


def update(fn: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    """事务式读-改-写：整段持锁，fn(cfg) 返回 False 表示放弃保存。

    返回修改后的配置（明文域）。并发调用不会互相丢更新（M10）。
    """
    with _LOCK:
        cfg = load()
        res = fn(cfg)
        if res is False:
            return cfg
        save(cfg)
        return cfg


def clear_secret(key: str) -> dict[str, Any]:
    """显式清除一个密钥（即使它原本解不开、被保留为原密文）。"""
    if key not in _SECRET_KEYS:
        raise KeyError(key)
    with _LOCK:
        _undecryptable.pop(key, None)
        cfg = load()
        cfg[key] = ""
        save(cfg)
        return cfg


def get(key: str, default: Any = None) -> Any:
    return load().get(key, default)


def set_value(key: str, value: Any) -> dict[str, Any]:
    return update(lambda cfg: cfg.__setitem__(key, value))
