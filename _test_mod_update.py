"""2.0.6 回归测试：按 UniqueID 更新已有 Mod、旧版备份、原子拷贝与中断安全。

用法：用运行时自带 python 运行本文件，退出码 0 = 全过。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="smm_update_test_"))
os.environ["APPDATA"] = str(_TMP / "appdata")

from backend import atomic, mods as mods_mod  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, extra: object = "") -> None:
    (PASS if cond else FAIL).append(name)
    tail = ("  <- " + str(extra)) if extra and not cond else ""
    print(("  ok   " if cond else "  FAIL ") + name + tail)


def mk_game(base: Path) -> Path:
    g = base / "game"
    (g / "Mods").mkdir(parents=True, exist_ok=True)
    (g / "Stardew Valley.exe").write_bytes(b"MZ")
    (g / "StardewModdingAPI.exe").write_bytes(b"MZ")
    return g


def mk_zip(path: Path, folder: str, uid: str, version: str, marker: str, *, manifest: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        if manifest:
            mf = {"Name": "Test Mod", "Author": "Test", "Version": version,
                  "UniqueID": uid, "EntryDll": "TestMod.dll"}
            zf.writestr(f"{folder}/manifest.json", json.dumps(mf, ensure_ascii=False))
        zf.writestr(f"{folder}/marker.txt", marker)
        zf.writestr(f"{folder}/TestMod.dll", "dll-" + marker)
        zf.writestr(f"{folder}/assets/data.txt", "payload-" + marker)
        zf.writestr(f"{folder}/sub/extra.txt", "extra-" + marker)


def read_manifest(p: Path) -> dict:
    try:
        return json.loads((p / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def nonhidden_dirs(p: Path) -> list[Path]:
    if not p.is_dir():
        return []
    return sorted(d for d in p.iterdir() if d.is_dir() and not d.name.startswith("."))


CHILD = """
import shutil, sys, time
from pathlib import Path
root, game, zip_path, marker = sys.argv[1:5]
sys.path.insert(0, root)
def slow_copy(src, dst, *a, **kw):
    d = Path(dst)
    d.mkdir(parents=True, exist_ok=True)
    files = [p for p in Path(src).rglob("*") if p.is_file()]
    for p in files[:1]:
        out = d / p.relative_to(src)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, out)
    Path(marker).write_text("copying", encoding="utf-8")
    time.sleep(300)
shutil.copytree = slow_copy
from backend import mods as mods_mod
mods_mod.install_zip(game, zip_path, backup=True, mods_root="")
"""


def main() -> int:
    tmp = _TMP
    try:
        print("[1] 更新已有 Mod：按 UniqueID 原位替换 + 旧版进备份")
        g = mk_game(tmp / "t1")
        z1, z2, z3 = tmp / "TestMod-1.0.0.zip", tmp / "TestMod-2.0.0.zip", tmp / "TestMod-3.0.0.zip"
        mk_zip(z1, "TestMod-1.0.0", "Author.TestMod", "1.0.0", "old")
        mk_zip(z2, "TestMod-2.0.0", "author.testmod", "2.0.0", "new")
        r1 = mods_mod.install_zip(str(g), str(z1))
        check("首次安装成功", r1.get("ok") and r1["installed"][0]["folder"] == "TestMod-1.0.0", r1)
        r2 = mods_mod.install_zip(str(g), str(z2))
        check("更新成功", r2.get("ok"), r2)
        dirs = nonhidden_dirs(g / "Mods")
        check("更新后 Mods 只剩一个该 Mod 文件夹", len(dirs) == 1, [d.name for d in dirs])
        target = dirs[0] if dirs else g / "Mods" / "TestMod-1.0.0"
        check("保留原文件夹名原位替换", target.name == "TestMod-1.0.0", target.name)
        check("新版 manifest 就位", read_manifest(target).get("Version") == "2.0.0", read_manifest(target))
        files_ok = all((target / name).exists() for name in ("marker.txt", "TestMod.dll", "assets/data.txt", "sub/extra.txt"))
        check("新版文件完整", files_ok and (target / "marker.txt").read_text(encoding="utf-8") == "new")
        backups = nonhidden_dirs(g / "Mods.backup")
        check("旧版进入 Mods.backup 且带时间戳", len(backups) == 1 and backups[0].name.startswith("TestMod-1.0.0_"), [d.name for d in backups])
        if backups:
            check("备份里是完整旧版", read_manifest(backups[0]).get("Version") == "1.0.0" and (backups[0] / "marker.txt").read_text(encoding="utf-8") == "old")
        s = mods_mod.scan(str(g))
        uid_mods = [m for m in s["mods"] if m["unique_id"].lower() == "author.testmod"]
        check("扫描只看到一份该 UniqueID", len(uid_mods) == 1 and uid_mods[0]["version"] == "2.0.0", uid_mods)
        mk_zip(z3, "TestMod-3.0.0", "Author.TestMod", "3.0.0", "newer")
        r3 = mods_mod.install_zip(str(g), str(z3))
        backups = nonhidden_dirs(g / "Mods.backup")
        check("连续更新成功且备份不互相覆盖", r3.get("ok") and len(backups) == 2 and len({p.name for p in backups}) == 2, [d.name for d in backups])

        print("[2] 历史遗留同 UniqueID 多份副本：统一清理进备份")
        g = mk_game(tmp / "t2")
        z1, z2 = tmp / "DupMod-1.zip", tmp / "DupMod-2.zip"
        mk_zip(z1, "DupMod", "Author.Dup", "1.0.0", "old")
        mods_mod.install_zip(str(g), str(z1))
        shutil.copytree(g / "Mods" / "DupMod", g / "Mods" / "DupMod (2)")
        (g / "Mods.disabled").mkdir(exist_ok=True)
        shutil.copytree(g / "Mods" / "DupMod", g / "Mods.disabled" / "DupMod-disabled")
        mk_zip(z2, "DupMod-v2", "Author.Dup", "2.0.0", "new")
        r2 = mods_mod.install_zip(str(g), str(z2))
        active = nonhidden_dirs(g / "Mods")
        disabled = nonhidden_dirs(g / "Mods.disabled")
        check("更新成功", r2.get("ok"), r2)
        check("Mods 只剩一份新版", len(active) == 1 and read_manifest(active[0]).get("Version") == "2.0.0", [(d.name, read_manifest(d)) for d in active])
        check("禁用目录的重复副本也被清掉", len(disabled) == 0, [d.name for d in disabled])
        check("三份旧副本都进 Mods.backup", len(nonhidden_dirs(g / "Mods.backup")) == 3, [d.name for d in nonhidden_dirs(g / "Mods.backup")])
        s = mods_mod.scan(str(g))
        check("scan 不再报重复 UniqueID", len([m for m in s["mods"] if m["unique_id"].lower() == "author.dup"]) == 1, s["mods"])

        print("[3] 已禁用的 Mod：更新后保持禁用并原位替换")
        g = mk_game(tmp / "t3")
        z1, z2 = tmp / "KeepOff-1.zip", tmp / "KeepOff-2.zip"
        mk_zip(z1, "KeepOff", "Author.KeepOff", "1.0.0", "old")
        mods_mod.install_zip(str(g), str(z1))
        sw = mods_mod.set_enabled(str(g), "KeepOff", False)
        check("先禁用成功", sw.get("ok") and (g / "Mods.disabled" / "KeepOff").is_dir(), sw)
        mk_zip(z2, "KeepOff-v2", "Author.KeepOff", "2.0.0", "new")
        r2 = mods_mod.install_zip(str(g), str(z2))
        check("禁用中的 Mod 更新成功", r2.get("ok"), r2)
        check("仍留在 Mods.disabled 且是新版", read_manifest(g / "Mods.disabled" / "KeepOff").get("Version") == "2.0.0" and not (g / "Mods" / "KeepOff").exists())
        backups = nonhidden_dirs(g / "Mods.backup")
        check("旧版备份到 Mods.backup", len(backups) == 1 and read_manifest(backups[0]).get("Version") == "1.0.0", backups)

        print("[4] 无 manifest 兜底分支也走原子拷贝")
        g = mk_game(tmp / "t4")
        zn = tmp / "NoManifest.zip"
        mk_zip(zn, "inner", "", "", "no-manifest", manifest=False)
        orig = mods_mod.atomic.copy_tree_atomic
        calls: list[dict] = []
        def spy(*a, **kw):
            calls.append(dict(kw))
            return orig(*a, **kw)
        mods_mod.atomic.copy_tree_atomic = spy
        try:
            rn = mods_mod.install_zip(str(g), str(zn))
        finally:
            mods_mod.atomic.copy_tree_atomic = orig
        check("无 manifest 安装成功", rn.get("ok"), rn)
        check("兜底分支调用了 copy_tree_atomic", len(calls) == 1 and calls[0].get("backup_to") is None, calls)
        check("无 manifest 内容完整", (g / "Mods" / "NoManifest" / "inner" / "marker.txt").read_text(encoding="utf-8") == "no-manifest")
        rn2 = mods_mod.install_zip(str(g), str(zn))
        check("无 manifest 再次安装用安全新名字", rn2.get("ok") and (g / "Mods" / "NoManifest (2)" / "inner" / "marker.txt").exists(), rn2)

        print("[5] 原子换入失败时回滚旧版")
        g = mk_game(tmp / "t5")
        target = g / "Mods" / "RollMod"
        target.mkdir()
        (target / "marker.txt").write_text("old", encoding="utf-8")
        src = tmp / "RollSrc"
        src.mkdir()
        (src / "marker.txt").write_text("new", encoding="utf-8")
        bak = g / "Mods.backup" / "RollMod_test"
        orig_replace = atomic.os.replace
        seq: list[int] = []
        def flaky(a, b):
            seq.append(1)
            if len(seq) == 2:
                raise OSError("simulated failure during swap")
            return orig_replace(a, b)
        atomic.os.replace = flaky
        err = None
        try:
            atomic.copy_tree_atomic(src, target, backup_to=bak)
        except OSError as e:
            err = e
        finally:
            atomic.os.replace = orig_replace
        check("换入失败会抛错", err is not None, err)
        check("回滚后旧目录完整", target.exists() and (target / "marker.txt").read_text(encoding="utf-8") == "old")
        check("回滚后不残留备份/暂存", (not bak.exists()) and not any(p.name.startswith(".RollMod.") for p in (g / "Mods").iterdir()))

        print("[6] 拷贝中途强杀子进程：目标仍是完整旧版，扫描无半成品")
        g = mk_game(tmp / "t6")
        z1, z2 = tmp / "KillMod-1.zip", tmp / "KillMod-2.zip"
        mk_zip(z1, "KillMod", "Author.Kill", "1.0.0", "old")
        mk_zip(z2, "KillMod-v2", "Author.Kill", "2.0.0", "new")
        mods_mod.install_zip(str(g), str(z1))
        marker = tmp / "child_copying.flag"
        child = tmp / "child_slow_copy.py"
        child.write_text(CHILD, encoding="utf-8")
        proc = subprocess.Popen([sys.executable, "-u", str(child), str(ROOT), str(g), str(z2), str(marker)], cwd=str(ROOT))
        deadline = time.time() + 20
        started = False
        while time.time() < deadline:
            if marker.exists():
                started = True
                break
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        check("子进程已进入暂存拷贝阶段", started, "rc=%r" % proc.poll())
        proc.kill()
        proc.wait(timeout=15)
        target = g / "Mods" / "KillMod"
        check("强杀后目标仍旧版完整内容", read_manifest(target).get("Version") == "1.0.0" and (target / "marker.txt").read_text(encoding="utf-8") == "old")
        s = mods_mod.scan(str(g))
        km = [m for m in s["mods"] if m["unique_id"] == "Author.Kill"]
        check("强杀后扫描只有一份旧版、无半成品 Mod", len(km) == 1 and km[0]["version"] == "1.0.0" and s["total"] == 1, {"mods": km, "broken": s.get("broken"), "total": s.get("total")})
        r2 = mods_mod.install_zip(str(g), str(z2))
        check("强杀后再次更新可正常完成", r2.get("ok") and read_manifest(target).get("Version") == "2.0.0" and len(nonhidden_dirs(g / "Mods.backup")) == 1, r2)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"PASS {len(PASS)}  FAIL {len(FAIL)}")
    if FAIL:
        for item in FAIL:
            print("  ! " + item)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())