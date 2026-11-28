"""星露谷物语安装路径检测（Steam / GOG / Xbox / 手动）。"""
from __future__ import annotations

import glob
import os
import re
from pathlib import Path

GAME_EXE = "Stardew Valley.exe"
SMAPI_EXE = "StardewModdingAPI.exe"


def _steam_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        import winreg  # type: ignore

        for hive, key in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
        ):
            try:
                with winreg.OpenKey(hive, key) as k:
                    p, _ = winreg.QueryValueEx(k, "SteamPath")
                    if p:
                        roots.append(Path(p))
            except OSError:
                pass
    except ImportError:
        pass
    for guess in (
        r"C:\Program Files (x86)\Steam",
        r"C:\Program Files\Steam",
        r"D:\Steam",
        r"D:\SteamLibrary",
        r"E:\SteamLibrary",
    ):
        roots.append(Path(guess))
    return [r for r in roots if r.exists()]


def _library_folders() -> list[Path]:
    """解析 libraryfolders.vdf，拿到所有 Steam 库位置。"""
    libs: list[Path] = []
    for root in _steam_roots():
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                p = Path(m.group(1).replace("\\\\", "\\"))
                if p.exists():
                    libs.append(p)
        libs.append(root)
    return libs


def candidates() -> list[Path]:
    out: list[Path] = []
    for lib in _library_folders():
        for sub in ("steamapps/common/Stardew Valley", "SteamApps/common/Stardew Valley"):
            p = lib / sub
            if p.exists():
                out.append(p)
    # GOG / 独立安装常见位置
    for pattern in (
        r"C:\Program Files (x86)\GOG Galaxy\Games\Stardew Valley",
        r"C:\Program Files\GOG Galaxy\Games\Stardew Valley",
        r"D:\GOG Games\Stardew Valley",
        r"D:\Games\Stardew Valley",
    ):
        p = Path(pattern)
        if p.exists():
            out.append(p)
    return out


def is_valid_game_dir(p: str | Path | None) -> bool:
    if not p:
        return False
    try:
        return (Path(p) / GAME_EXE).exists()
    except OSError:
        return False


def detect() -> dict:
    found = candidates()
    mods_dir_exists = False
    smapi_installed = False
    if found:
        g = found[0]
        mods_dir_exists = (g / "Mods").exists()
        smapi_installed = (g / SMAPI_EXE).exists()
    return {
        "found": bool(found),
        "paths": [str(p) for p in found],
        "primary": str(found[0]) if found else "",
        "mods_dir_exists": mods_dir_exists,
        "smapi_installed": smapi_installed,
    }


def mods_dir(game_path: str) -> Path:
    return Path(game_path) / "Mods"


def ensure_mods_dir(game_path: str) -> Path:
    d = mods_dir(game_path)
    d.mkdir(parents=True, exist_ok=True)
    return d
