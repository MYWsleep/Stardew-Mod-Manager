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
import base64
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

from .about import APP_VERSION

UA = f"StardewModManager/{APP_VERSION} (+local)"
DEFAULT_REPO = "MYWsleep/Stardew-Mod-Manager"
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
            "sha256": str(asset.get("digest") or "").removeprefix("sha256:").strip().lower(),
        }
        if asset
        else None,
    }


def _looks_like_exe(p: Path) -> bool:
    """MZ 头 + 非空（M8）：下载被截断/被替换成网页或压缩包的安装器不拉起。"""
    try:
        if not p.is_file() or p.stat().st_size < 64:
            return False
        with open(p, "rb") as fh:
            return fh.read(2) == b"MZ"
    except OSError:
        return False


def apply(installer_path: str, *, silent: bool = True) -> dict:
    """拉起安装包并让主程序退出。调用方负责先把未完成的下载/安装收尾。"""
    p = Path(installer_path)
    if not p.exists():
        return {"ok": False, "error": "安装包不存在，可能没下载完"}
    if p.suffix.lower() != ".exe":
        return {"ok": False, "error": "更新包必须是 .exe 安装器"}
    if not _looks_like_exe(p):
        return {"ok": False, "error": "更新包不是有效的 Windows 安装器"}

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


def schedule_apply(installer_path: str, *, silent: bool = True, delay: float = 2.5) -> dict:
    """安排退出后的静默更新：由系统自带的 PowerShell 延时拉起安装器。

    不能在主进程里直接启动安装器再延迟退出：NSIS 覆盖正在运行的 exe 会失败，
    而主进程退出后又没人能启动安装器。也不能拿自身的 exe 当助手——one-dir
    打包的 exe 只要在运行就会锁住安装目录里的文件，安装器照样覆盖不了。
    所以助手用系统目录里的 PowerShell：它不占用安装目录，延时可调，拉起后即退。
    """
    p = Path(installer_path)
    if not p.is_file():
        return {"ok": False, "error": "安装包不存在，可能没下载完"}
    if p.suffix.lower() != ".exe":
        return {"ok": False, "error": "更新包必须是 .exe 安装器"}
    if not _looks_like_exe(p):
        return {"ok": False, "error": "更新包不是有效的 Windows 安装器"}
    if not is_frozen():
        return {"ok": False, "error": "开发模式下不自我更新，去跑 build.ps1"}
    if os.name != "nt":
        return {"ok": False, "error": "自动更新只支持 Windows"}
    q = str(p).replace("'", "''")
    ms = max(0, int(float(delay) * 1000))
    # 用 .NET Process.StartInfo + UseShellExecute=$false 直接 CreateProcess，
    # 不走 ShellExecute，避免未签名安装包弹出「打开文件 - 安全警告」卡住静默更新。
    argsLine = "$psi.Arguments='/S'" if silent else "$psi.Arguments=''"
    script = (
        f"Start-Sleep -Milliseconds {ms}; "
        "$psi=New-Object System.Diagnostics.ProcessStartInfo; "
        f"$psi.FileName='{q}'; "
        f"{argsLine}; "
        "$psi.UseShellExecute=$false; "
        "$psi.WorkingDirectory=[System.IO.Path]::GetTempPath(); "
        "[System.Diagnostics.Process]::Start($psi) | Out-Null"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not ps.is_file():
        found = shutil.which("powershell.exe") or shutil.which("powershell")
        if not found:
            return {"ok": False, "error": "找不到 PowerShell，无法启动更新助手"}
        ps = Path(found)
    try:
        flags = 0
        if os.name == "nt":
            # 不能用 DETACHED_PROCESS：PowerShell 5.1 在这种无控制台方式下会直接退出，
            # 导致编码脚本根本没执行。CREATE_NO_WINDOW 无窗口但能正常跑。
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        subprocess.Popen(
            [str(ps), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
             "-EncodedCommand", encoded],
            close_fds=True, creationflags=flags, cwd=tempfile.gettempdir(),
        )
    except Exception as e:
        return {"ok": False, "error": f"启动更新助手失败：{e}"}
    return {"ok": True, "scheduled": True, "path": str(p), "delay": delay}

def app_dir() -> str:
    """当前运行位置：打包后是 exe 所在目录，开发时是项目根。"""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).parent)
    return str(Path(__file__).resolve().parent.parent)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
