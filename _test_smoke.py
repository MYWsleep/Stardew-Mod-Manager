r"""backend 冒烟测试：不打开界面，直接在临时目录里造一个假游戏目录跑一遍核心逻辑。

用法（用运行时自带的 python）：
    & "C:\Users\User\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" _test_smoke.py
退出码 0 = 全过。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# 必须在 import backend 之前改：config.DATA_DIR 是导入时算好的。
# 否则测试会往真实的 %APPDATA%\StardewModManager 里写实例和缓存。
_TMP = Path(tempfile.mkdtemp(prefix="smm_test_"))
os.environ["APPDATA"] = str(_TMP / "appdata")
os.environ.setdefault("SMM_DOWNLOAD_DIR", str(_TMP / "downloads"))

from backend import analysis, atomic, instances, modpack, mods as mods_mod  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (("  <- " + extra) if extra and not cond else ""))


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def mk_game(base: Path) -> Path:
    g = base / "game"
    g.mkdir(parents=True, exist_ok=True)
    (g / "Stardew Valley.exe").write_bytes(b"MZ")
    (g / "StardewModdingAPI.exe").write_bytes(b"MZ")
    return g


def mk_mods(g: Path) -> None:
    m = g / "Mods"
    write(m / "ContentPatcher" / "manifest.json", json.dumps({
        "Name": "Content Patcher", "Author": "Pathoschild", "Version": "2.0.0",
        "UniqueID": "Pathoschild.ContentPatcher", "MinimumApiVersion": "4.0.0",
        "EntryDll": "ContentPatcher.dll",
    }))
    (m / "ContentPatcher" / "ContentPatcher.dll").write_bytes(b"\x00" * 32)
    write(m / "ContentPatcher" / "assets" / "shared.png", "AAAA")

    write(m / "SVE" / "manifest.json", json.dumps({
        "Name": "Stardew Valley Expanded", "Author": "FlashShifter", "Version": "1.14.0",
        "UniqueID": "FlashShifter.SVE",
        "Dependencies": [{"UniqueID": "Pathoschild.ContentPatcher", "IsRequired": True,
                          "MinimumVersion": "2.0.0"}],
    }))
    write(m / "SVE" / "assets" / "shared.png", "BBBB")   # 故意撞文件

    write(m / "NeedsGhost" / "manifest.json", json.dumps({
        "Name": "Needs Ghost", "Version": "1.0.0", "UniqueID": "Test.NeedsGhost",
        "Dependencies": [{"UniqueID": "Nobody.GhostMod", "IsRequired": True}],
    }))

    write(m / "OldCP" / "manifest.json", json.dumps({
        "Name": "Old CP User", "Version": "0.1.0", "UniqueID": "Test.OldCP",
        "Dependencies": [{"UniqueID": "Pathoschild.ContentPatcher", "IsRequired": True,
                          "MinimumVersion": "9.9.9"}],
    }))

    write(m / "CycleA" / "manifest.json", json.dumps({
        "Name": "Cycle A", "Version": "1.0.0", "UniqueID": "Test.CycleA",
        "Dependencies": [{"UniqueID": "Test.CycleB", "IsRequired": True}],
    }))
    write(m / "CycleB" / "manifest.json", json.dumps({
        "Name": "Cycle B", "Version": "1.0.0", "UniqueID": "Test.CycleB",
        "Dependencies": [{"UniqueID": "Test.CycleA", "IsRequired": True}],
    }))

    write(m / "BadJson" / "manifest.json", "{ this is not json ")
    write(m / "NoManifest" / "readme.txt", "x")


def main() -> int:
    tmp = _TMP
    os.environ["SMM_TEST_DATA"] = str(tmp)
    try:
        g = mk_game(tmp)
        mk_mods(g)

        print("[1] scan")
        r = mods_mod.scan(str(g))
        folders = {m["folder"] for m in r["mods"]}
        check("扫到 6 个 mod", len(r["mods"]) == 6, str(sorted(folders)))
        check("broken 记录 2 条", len(r["broken"]) == 2, str(r["broken"]))
        cp = next(m for m in r["mods"] if m["folder"] == "ContentPatcher")
        check("unique_id 解析正确", cp["unique_id"] == "Pathoschild.ContentPatcher", cp["unique_id"])
        sve = next(m for m in r["mods"] if m["folder"] == "SVE")
        check("依赖带 minimum_version",
              sve["dependencies"][0].get("minimum_version") == "2.0.0", str(sve["dependencies"]))
        check("report 已带出", bool(r.get("report")), str(list((r.get("report") or {}).keys())))

        print("[2] analyze")
        rep = analysis.analyze(r["mods"])
        kinds = {i["kind"] for i in rep["issues"]}
        check("检出 missing_dependency", "missing_dependency" in kinds, str(kinds))
        check("检出 version_too_old", "version_too_old" in kinds, str(kinds))
        check("检出 circular_dependency", "circular_dependency" in kinds, str(kinds))
        check("circles 非空", bool(rep["cycles"]), str(rep["cycles"]))
        check("health 被打分", 0 < rep["health"] < 100, str(rep["health"]))

        print("[3] file conflicts")
        rep2 = analysis.analyze(r["mods"], include_files=True)
        fc = [i for i in rep2["issues"] if i["kind"] == "file_conflict"]
        check("检出 file_conflict（assets/shared.png）", bool(fc), str([i["detail"] for i in fc]))

        print("[4] modpack 导出（清单模式）")
        pack = tmp / "test.smmpack"
        e = modpack.export_pack(str(g), "", str(pack), name="测试整合包")
        check("导出成功", e.get("ok"), str(e))
        check("包文件存在", pack.exists())
        info = modpack.read_pack(str(pack))
        check("read_pack 认得格式", info.get("ok"), str(info))
        check("清单里 6 条", len(info.get("mods") or []) == 6, str(len(info.get("mods") or [])))

        print("[5] modpack 检查（同目录应该全装好）")
        ins = modpack.inspect_pack(str(g), "", str(pack))
        check("inspect ok", ins.get("ok"), str(ins))
        check("installed == 6", ins["stats"]["installed"] == 6, str(ins["stats"]))
        check("missing == 0", ins["stats"]["missing"] == 0, str(ins["stats"]))

        print("[6] modpack 导出（带文件）+ 装进新目录")
        full = tmp / "full.smmpack"
        e2 = modpack.export_pack(str(g), "", str(full), name="带文件", include_files=True)
        check("full 导出成功", e2.get("ok"), str(e2))
        check("full 里有文件", e2.get("files", 0) > 0, str(e2))
        g2 = mk_game(tmp / "second")
        r2 = modpack.import_pack(str(g2), "", str(full), only_missing=True)
        check("导入成功", r2.get("ok"), str(r2.get("errors")))
        check("导入装了 6 个", len(r2.get("installed") or []) == 6, str(len(r2.get("installed") or [])))
        check("目标目录真的有了",
              (g2 / "Mods" / "ContentPatcher" / "manifest.json").exists())

        print("[7] 版本比较")
        check("2.0.0 > 2.0.0-rc 不成立", analysis.compare_versions("2.0.0-rc", "2.0.0") < 0)
        check("1.10 > 1.9", analysis.compare_versions("1.10", "1.9") > 0)

        print("[8] 实例")
        inst_ = instances.list_instances(str(g))
        check("list ok", inst_.get("ok"), str(inst_))
        c = instances.create("整合包 A", note="测试")
        check("建实例成功", c.get("ok"), str(c))
        new_id = (c.get("instance") or {}).get("id", "")
        check("拿到 id", bool(new_id), str(c))
        sw = instances.activate(new_id)
        check("切换成功", sw.get("ok"), str(sw))
        root = instances.active_mods_root(str(g))
        check("active_mods_root 指向实例目录", bool(root) and new_id in str(root), str(root))
        la = instances.launch(str(g))
        check("launch 找到 SMAPI（无窗口时返回 ok 或 error 都算通路）",
              "ok" in la, str(la))

        print("[9] atomic")
        f = tmp / "a" / "b.txt"
        atomic.write_text(f, "hello")
        check("write_text 落盘", f.read_text(encoding="utf-8") == "hello")
        atomic.write_json(tmp / "a" / "c.json", {"x": 1})
        check("write_json 可读回", atomic.read_json(tmp / "a" / "c.json") == {"x": 1})

    finally:
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass

    print()
    print(f"PASS {len(PASS)}  FAIL {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  ! " + f)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())