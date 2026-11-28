"""注册/注销 nxm:// 协议，让浏览器点「Mod Manager Download」时直接唤起本程序。"""
from __future__ import annotations

import subprocess
import sys

PROTOCOL = "nxm"
CLASS_KEY = rf"Software\Classes\{PROTOCOL}"


def _exe_command() -> str:
    """返回用于注册的命令行。打包后是 exe，源码运行时是 python。"""
    if getattr(sys, "frozen", False):
        exe = sys.executable
    else:
        exe = sys.executable
    script = ""
    if not getattr(sys, "frozen", False):
        from pathlib import Path

        script = str(Path(__file__).resolve().parent.parent / "app.py")
    if script:
        return f'"{exe}" "{script}" "%1"'
    return f'"{exe}" "%1"'


def is_registered() -> bool:
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLASS_KEY):
            return True
    except Exception:
        return False


def register() -> dict:
    try:
        import winreg  # type: ignore

        cmd = _exe_command()
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:NXM Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        # 图标
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\DefaultIcon") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "shell32.dll,13")
        except Exception:
            pass
        return {"ok": True, "command": cmd}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def unregister() -> dict:
    try:
        import winreg  # type: ignore

        def delete_tree(root, path: str) -> None:
            try:
                with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as k:
                    while True:
                        try:
                            sub = winreg.EnumKey(k, 0)
                        except OSError:
                            break
                        delete_tree(root, path + "\\" + sub)
                winreg.DeleteKey(root, path)
            except OSError:
                pass

        delete_tree(winreg.HKEY_CURRENT_USER, CLASS_KEY)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def notify_shell() -> None:
    try:
        import ctypes

        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass
