"""SMAPI（Stardew Modding API）检测与安装状态。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import requests

from . import about

SMAPI_EXE = "StardewModdingAPI.exe"
LATEST_API = "https://api.github.com/repos/Pathoschild/SMAPI/releases/latest"
DOWNLOAD_PAGE = "https://smapi.io/"


def local_version(game_path: str) -> dict:
    if not game_path:
        return {"installed": False, "version": "", "path": ""}
    root = Path(game_path)
    exe = root / SMAPI_EXE
    if not exe.exists():
        return {"installed": False, "version": "", "path": ""}

    version = ""
    # 1) 从 exe 文件版本信息里读（L19：utf-8 解码 + 单引号按 PowerShell 规则转义）
    try:
        escaped = str(exe).replace("'", "''")
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                f"(Get-Item -LiteralPath '{escaped}').VersionInfo.FileVersion",
            ],
            capture_output=True,
            # 打包后是 --windowed 无控制台，子进程默认会闪一个终端窗出来；藏掉
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        version = (out.stdout or "").strip()
    except Exception:
        pass
    # 2) 从 smapi-internal 的版本文件兜底（utf-8-sig，旧记事本 BOM）
    if not version:
        for cand in (root / "smapi-internal" / "SMAPI.config.json",):
            if cand.exists():
                try:
                    data = json.loads(cand.read_text(encoding="utf-8-sig", errors="ignore"))
                    if isinstance(data, dict):
                        version = str(data.get("Version") or data.get("version") or "")
                except Exception:
                    pass
    return {"installed": True, "version": version, "path": str(exe)}


def latest_release(timeout: int = 20) -> dict:
    try:
        r = requests.get(
            LATEST_API,
            headers={"User-Agent": f"StardewModManager/{about.APP_VERSION}", "Accept": "application/vnd.github+json"},
            timeout=timeout,
        )
        if not r.ok:
            return {"ok": False, "error": f"GitHub 返回 {r.status_code}"}
        d = r.json()
        tag = (d.get("tag_name") or "").lstrip("v")
        assets = [
            {"name": a.get("name", ""), "url": a.get("browser_download_url", ""), "size": a.get("size", 0)}
            for a in (d.get("assets") or [])
        ]
        installer = next(
            (a for a in assets if "installer" in a["name"].lower() and a["name"].lower().endswith(".zip")),
            None,
        )
        return {
            "ok": True,
            "version": tag,
            "published": d.get("published_at", ""),
            "html_url": d.get("html_url", ""),
            "assets": assets,
            "installer": installer,
        }
    except requests.RequestException as e:
        return {"ok": False, "error": f"网络失败：{e}"}


def status(game_path: str) -> dict:
    local = local_version(game_path)
    latest = latest_release()
    installed_ver = local.get("version") or ""
    latest_ver = latest.get("version", "") if latest.get("ok") else ""
    outdated = False
    if installed_ver and latest_ver:
        try:
            outdated = _cmp_version(installed_ver, latest_ver) < 0
        except Exception:
            outdated = False
    return {
        "installed": local["installed"],
        "version": installed_ver,
        "path": local.get("path", ""),
        "latest": latest_ver,
        "outdated": outdated,
        "download_page": DOWNLOAD_PAGE,
        "installer_url": (latest.get("installer") or {}).get("url", "") if latest.get("ok") else "",
        "release_notes_url": latest.get("html_url", "") if latest.get("ok") else "",
    }


def _cmp_version(a: str, b: str) -> int:
    def parts(v: str) -> list[int]:
        m = re.findall(r"\d+", v)
        return [int(x) for x in m[:4]] or [0]

    pa, pb = parts(a), parts(b)
    n = max(len(pa), len(pb))
    pa += [0] * (n - len(pa))
    pb += [0] * (n - len(pb))
    return (pa > pb) - (pa < pb)
