"""自更新：查 GitHub Release、下载安装包、静默替换。

只做「查 + 下载 + 拉起安装器」三件事：
- 查：GitHub API /releases/latest，比版本号
- 下载：交给 app.py 的下载队列（复用进度条和取消）
- 替换：拉起安装包的静默模式，然后让主进程退出

打包是 PyInstaller one-dir，自我覆盖 exe 会被占用，所以走安装器而不是原地替换。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import requests

from .about import APP_VERSION

UA = "StardewModManager/2.0 (+local)"
DEFAULT_REPO = "MYW-Studio/StardewModManager"
TIMEOUT = 15


def _ver_tuple(v: str) -> tuple:
    """从 'v2.0.1-beta3' 里刮出 (2,0,1) 这种可比值。"""
    nums = re.findall(r"\d+", v or "")
    out = []
    for n in nums[:4]:
        try:
            out.append(int(n))
        except ValueError:
            out.append(0)
    while len(out) < 3:
        out.append(0)
    return tuple(out)


def is_newer(latest: str, current: str) -> bool:
    return _ver_tuple(latest) > _ver_tuple(current)


def _pick_asset(assets: list, prefer: str = "setup") -> dict:
    """优先挑名字里带 setup/exe 的那个。"""
    if not assets:
        return {}
    exe = [a for a in assets if str(a.get("name", "")).lower().endswith(".exe")]
    if not exe:
        exe = assets
    for a in exe:
        if prefer and prefer in str(a.get("name", "")).lower():
            return a
    return exe[0]


def check(repo: str = "", *, current: str = "") -> dict:
    """查最新版本。repo 形如 owner/name，空则用默认。"""
    repo = (repo or DEFAULT_REPO).strip().strip("/")
    cur = current or APP_VERSION
    if not repo or "/" not in repo:
        return {"ok": False, "error": "没有配置更新仓库（形如 owner/repo）", "need_repo": True}

    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        r = requests.get(
            url,
            headers={"User-Agent": UA, "Accept": "application/vnd.github+json"},
            timeout=TIMEOUT,
        )
    except requests.RequestException as e:
        return {"ok": False, "error": f"连不上 GitHub：{e}"}

    if r.status_code == 404:
        return {"ok": False, "error": f"{repo} 没有发布过 Release（或者仓库名写错了）"}
    if r.status_code == 403:
        return {"ok": False, "error": "GitHub 限流了，等一会儿再试"}
    if not r.ok:
        return {"ok": False, "error": f"GitHub 返回 {r.status_code}"}

    try:
        data = r.json()
    except ValueError:
        return {"ok": False, "error": "GitHub 返回的不是 JSON"}

    tag = str(data.get("tag_name") or "").strip()
    asset = _pick_asset(data.get("assets") or [])
    return {
        "ok": True,
        "current": cur,
        "latest": tag,
        "has_update": bool(tag) and is_newer(tag, cur),
        "name": data.get("name") or tag,
        "notes": (data.get("body") or "")[:4000],
        "published": (data.get("published_at") or "")[:10],
        "page": data.get("html_url") or "",
        "asset": {
            "name": asset.get("name") or "",
            "url": asset.get("browser_download_url") or "",
            "size": int(asset.get("size") or 0),
        }
        if asset
        else None,
    }


def apply(installer_path: str, *, silent: bool = True) -> dict:
    """拉起安装包并让主程序退出。调用方负责先把未完成的下载/安装收尾。"""
    p = Path(installer_path)
    if not p.exists():
        return {"ok": False, "error": "安装包不存在，可能没下载完"}
    if p.suffix.lower() != ".exe":
        return {"ok": False, "error": "更新包必须是 .exe 安装器"}

    args = [str(p)]
    if silent:
        args.append("/S")          # NSIS 静默；Inno Setup 用 /SILENT
    try:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        subprocess.Popen(args, close_fds=True, creationflags=flags)
    except Exception as e:
        return {"ok": False, "error": f"拉起安装器失败：{e}"}

    return {"ok": True, "started": True, "path": str(p), "silent": bool(silent)}


def app_dir() -> str:
    """当前运行位置：打包后是 exe 所在目录，开发时是项目根。"""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).parent)
    return str(Path(__file__).resolve().parent.parent)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))