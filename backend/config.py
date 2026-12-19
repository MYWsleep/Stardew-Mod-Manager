"""配置管理：路径、Nexus API Key、用户偏好。

API Key 存储：Windows 上用 DPAPI（CryptProtectData，绑定当前用户）加密后
带 ``dpapi:v1:`` 前缀存进 config.json；旧版明文在首次读取时自动迁移。
非 Windows 平台没有 DPAPI，保持明文（开发/测试环境）。解密失败（换了
用户/机器）时该 Key 回退为空，但保存时保留原密文不覆盖，避免把还能
在原机器上解开的密文冲掉。
"""
from __future__ import annotations

import base64
import copy
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

APP_NAME = "StardewModManager"
DATA_DIR = Path(os.environ.get("APPDATA", ".")) / APP_NAME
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

_LOCK = threading.Lock()
# (mtime_ns, size, 已解密的配置) —— load() 每次只 stat 一下，没变就用缓存。
_cache: tuple[int, int, dict[str, Any]] | None = None
# 解不开的密文原文：save() 时若对应 Key 仍为空，把原密文写回去不覆盖。
_undecryptable: dict[str, str] = {}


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


def _decode_secrets(cfg: dict[str, Any]) -> bool:
    """把 cfg 里的密钥字段就地解密。返回是否发现旧明文（需要迁移落盘）。"""
    legacy_plain = False
    for key in _SECRET_KEYS:
        val = cfg.get(key)
        if not isinstance(val, str) or not val:
            continue
        if val.startswith(_DPAPI_PREFIX):
            plain = _unprotect(val)
            if plain is None:
                _undecryptable[key] = val
                cfg[key] = ""
            else:
                _undecryptable.pop(key, None)
                cfg[key] = plain
        elif sys.platform == "win32":
            # 旧版明文：标记迁移，load() 读完会加密写回
            legacy_plain = True
    return legacy_plain


def _encode_secrets(cfg: dict[str, Any]) -> dict[str, Any]:
    """生成落盘用的副本：密钥加密；解不开的原密文在 Key 为空时保留。"""
    out = copy.deepcopy(cfg)
    for key in _SECRET_KEYS:
        val = out.get(key)
        if isinstance(val, str) and val and not val.startswith(_DPAPI_PREFIX):
            _undecryptable.pop(key, None)
            enc = _protect(val)
            if enc is not None:
                out[key] = enc
            # DPAPI 不可用（非 Windows / 调用失败）：保持明文，应用照常工作
        elif not val and key in _undecryptable:
            out[key] = _undecryptable[key]
    return out


# --------------------------- 读写 ---------------------------
def _stat_sig() -> tuple[int, int] | None:
    try:
        st = CONFIG_FILE.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _write_file(payload: dict[str, Any]) -> None:
    ensure_dir()
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


def load() -> dict[str, Any]:
    """读配置（带 mtime 缓存）。返回深拷贝，调用方随便改不污染缓存。"""
    global _cache
    ensure_dir()
    sig = _stat_sig()
    with _LOCK:
        if sig is not None and _cache is not None and _cache[:2] == sig:
            return copy.deepcopy(_cache[2])

        cfg = copy.deepcopy(DEFAULTS)
        if sig is not None:
            try:
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg.update(raw)
            except Exception:
                pass
        if _decode_secrets(cfg):
            # 旧明文迁移：加密写回（写失败不影响本次使用，下次再试）
            try:
                _write_file(_encode_secrets(cfg))
                sig = _stat_sig()
            except Exception:
                pass
        if sig is not None:
            _cache = (sig[0], sig[1], copy.deepcopy(cfg))
        return cfg


def save(cfg: dict[str, Any]) -> None:
    global _cache
    with _LOCK:
        _write_file(_encode_secrets(cfg))
        sig = _stat_sig()
        # 缓存存明文版（load 的语义），与文件 sig 对齐
        _cache = (sig[0], sig[1], copy.deepcopy(cfg)) if sig else None


def get(key: str, default: Any = None) -> Any:
    return load().get(key, default)


def set_value(key: str, value: Any) -> dict[str, Any]:
    cfg = load()
    cfg[key] = value
    save(cfg)
    return cfg
