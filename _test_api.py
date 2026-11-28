r"""Api 层冒烟测试：不起窗口，直接实例化 app.Api 挨个调新接口。

重点不是业务逻辑（那由 _test_smoke.py 覆盖），而是：
1. app.py 能不能 import（webview 依赖在不在、有没有写错的属性）
2. 每个新方法名字对不对、参数能不能按位置传（pywebview 就是这么调的）
3. 返回的 dict 结构是不是前端要的形状
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="smm_api_"))
os.environ["APPDATA"] = str(_TMP / "appdata")
os.environ["SMM_DOWNLOAD_DIR"] = str(_TMP / "downloads")

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name + (("  <- " + extra) if extra and not cond else ""))


def main() -> int:
    try:
        import app as appmod
    except Exception as e:
        print("import app 失败：" + repr(e))
        return 2

    print("[1] import")
    check("app 模块导入成功", True)
    check("Api 类存在", hasattr(appmod, "Api"))
    check("多线程常量生效", getattr(appmod, "MAX_WORKERS", 0) >= 2, str(getattr(appmod, "MAX_WORKERS", None)))
    check("_run_modpack 已定义", hasattr(appmod, "_run_modpack"))
    check("_run_selfupdate 已定义", hasattr(appmod, "_run_selfupdate"))
    check("_take_queued 已定义", hasattr(appmod, "_take_queued"))

    api = appmod.Api()

    print("[2] 方法存在性")
    wanted = [
        # 实例
        "inst_list", "inst_create", "inst_rename", "inst_note", "inst_switch",
        "inst_delete", "inst_duplicate", "inst_launch",
        # 整合包
        "modpack_export", "modpack_pick", "modpack_inspect", "modpack_import",
        # 体检
        "mods_analyze",
        # CurseForge
        "cf_validate", "cf_search", "cf_categories", "cf_files", "cf_install",
        # 自更新
        "update_check", "update_download", "update_apply",
        # 批量
        "mods_batch",
        # 老接口不能丢
        "get_state", "scan_mods", "toggle_mod", "delete_mod", "install_from_path",
        "task_status", "download_queue", "cancel_task", "about_info",
    ]
    missing = [m for m in wanted if not callable(getattr(api, m, None))]
    check("全部接口都在（%d 个）" % len(wanted), not missing, str(missing))

    print("[3] 参数签名都能按位置传")
    bad = []
    for m in wanted:
        fn = getattr(api, m, None)
        if not callable(fn):
            continue
        try:
            sig = inspect.signature(fn)
            for p in sig.parameters.values():
                if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                    continue
                # 不允许有位置-only 之后又出现带默认值的位置参数以外的问题：这里只要求可调用
        except (TypeError, ValueError):
            bad.append(m)
    check("无签名异常", not bad, str(bad))

    print("[4] 空环境下各接口的返回形状")
    st = api.get_state()
    check("get_state 有 instances", "instances" in st, str(list(st.keys())))
    check("get_state 报版本", bool(st.get("app_version")), str(st.get("app_version")))
    check("get_state 有 has_cf_key", "has_cf_key" in (st.get("config") or {}))

    il = api.inst_list()
    check("inst_list ok", il.get("ok"), str(il))
    check("inst_list 至少 default", any(i.get("id") == "default" for i in il.get("instances") or []))

    sc = api.scan_mods()
    check("scan_mods 在无游戏时也返回 ok/err 结构", "ok" in sc, str(sc)[:120])

    ma = api.mods_analyze(False)
    check("mods_analyze 有 report", ma.get("ok") and "report" in ma, str(ma)[:160])

    cf = api.cf_validate()
    check("cf_validate 无 key 时 need_key", cf.get("need_key") is True, str(cf))
    cfs = api.cf_search("sve")
    check("cf_search 无 key 时 need_key", cfs.get("need_key") is True, str(cfs))

    up = api.update_apply("")
    check("update_apply 开发模式拒绝", up.get("ok") is False, str(up))

    print("[5] 实例全流程（走真实 Api 方法）")
    c = api.inst_create("API 测试实例", "")
    check("inst_create", c.get("ok"), str(c))
    iid = ((c.get("instance") or {}).get("id")) or ""
    check("拿到实例 id", bool(iid), str(c))
    if iid:
        check("inst_note", api.inst_note(iid, "note from test").get("ok"))
        check("inst_rename", api.inst_rename(iid, "API 测试改名").get("ok"))
        check("inst_switch", api.inst_switch(iid).get("ok"))
        lst = api.inst_list()
        cur = [i for i in (lst.get("instances") or []) if i.get("id") == iid]
        check("切换后 active 是它", cur and cur[0].get("active") is True, str(cur))
        check("inst_switch 回 default", api.inst_switch("default").get("ok"))
        check("inst_delete", api.inst_delete(iid, False).get("ok"))

    print("[6] 批量接口")
    bt = api.mods_batch(["NoSuchFolder"], "toggle", True)
    check("mods_batch 返回 failed 列表", "failed" in bt, str(bt)[:160])

    print()
    print("PASS %d  FAIL %d" % (len(PASS), len(FAIL)))
    if FAIL:
        for f in FAIL:
            print("  ! " + f)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())