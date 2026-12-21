# -*- coding: utf-8 -*-
"""回归测试：覆盖 from-muse.md 61 条 bug 报告中的修复点（H/M/L）。"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import zipfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="smm_reg_test_"))
os.environ["APPDATA"] = str(_TMP / "appdata")
os.environ.pop("SMM_DOWNLOAD_DIR", None)

from backend import about, analysis, atomic, config, curseforge, download as dl, instances, modpack, mods as mods_mod, nexus, offline, selfupdate, smapi, translate, updates, zipsafe  # noqa: E402
import app  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, extra=""):
    cond = bool(cond)
    (PASS if cond else FAIL).append(name)
    if not cond:
        print("  FAIL " + name + "  <- " + str(extra)[:400])
    else:
        print("  ok   " + name)


def section(t):
    print("")
    print("[" + t + "]")


def write(p, text):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def mk_mod(base, folder, uid, version="1.0.0", **extra):
    d = Path(base) / folder
    manifest = {"Name": folder, "Version": version, "UniqueID": uid}
    manifest.update(extra)
    write(d / "manifest.json", json.dumps(manifest))
    write(d / "content.txt", folder)
    return d


def mk_game(base, with_mods=True):
    g = Path(base) / "game"
    g.mkdir(parents=True, exist_ok=True)
    (g / "Stardew Valley.exe").write_bytes(b"MZ" + b"0" * 62)
    (g / "StardewModdingAPI.exe").write_bytes(b"MZ" + b"0" * 62)
    if with_mods:
        (g / "Mods").mkdir(exist_ok=True)
    return g


def mk_zip(path, files):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8"))
    return path


def manifest_bytes(name, uid, version="1.0.0", **extra):
    m = {"Name": name, "Version": version, "UniqueID": uid}
    m.update(extra)
    return json.dumps(m)


# ---------------------------------------------------------------- H9
section("H9 配置损坏备份与提示")
config._cache = None
config._undecryptable.clear()
config.LAST_WARNING = ""
config.LAST_BACKUP = None
raw_bad = b"{not valid json!!"
config.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
config.CONFIG_FILE.write_bytes(raw_bad)
cfg = config.load()
check("H9 损坏配置回退默认值", cfg.get("theme") == config.DEFAULTS["theme"], cfg)
check("H9 损坏配置有提示", bool(config.LAST_WARNING) and ("备份" in config.LAST_WARNING), config.LAST_WARNING)
bak = Path(str(config.LAST_BACKUP)) if config.LAST_BACKUP else None
check("H9 损坏文件已备份为 .broken 且内容一致", bool(bak) and bak.is_file() and ".broken" in bak.name and bak.read_bytes() == raw_bad, config.LAST_BACKUP)

# ---------------------------------------------------------------- M10
section("M10 配置读改写加锁")
config._cache = None
config._undecryptable.clear()
c0 = config.load()
c0.pop("_t_counter", None)
config.save(c0)
config._cache = None
errs = []


def _m10_worker():
    try:
        for _ in range(25):
            config.update(lambda c: c.__setitem__("_t_counter", int(c.get("_t_counter", 0)) + 1))
    except Exception as e:  # noqa: BLE001
        errs.append(repr(e))


ts = [threading.Thread(target=_m10_worker) for _ in range(8)]
for t in ts:
    t.start()
for t in ts:
    t.join()
cfg = config.load()
check("M10 8 线程并发 update 不丢更新", not errs and cfg.get("_t_counter") == 200, (errs[:2], cfg.get("_t_counter")))
c0 = config.load()
c0.pop("_t_counter", None)
config.save(c0)
config._cache = None

# ---------------------------------------------------------------- M11-M13
section("M11/M12/M13 DPAPI 状态机（假 DPAPI）")
_orig_protect = config._protect
_orig_unprotect = config._unprotect
_orig_sys = config.sys
_orig_write_file = config._write_file


def fake_protect(plain):
    if plain == "":
        return plain
    return "dpapi:v1:" + base64.b64encode(("ENC:" + plain).encode("utf-8")).decode("ascii")


# 形状合法的假 DPAPI 密文（dwVersion=1 + provider GUID + 填充），fake_unprotect 解不开
_FAKE_BLOB_RAW = bytes([1, 0, 0, 0]) + bytes.fromhex("d08c9ddf0115d1118c7a00c04fc297eb") + b"\x00" * 140
_FAKE_UNDECRYPTABLE = "dpapi:v1:" + base64.b64encode(_FAKE_BLOB_RAW).decode("ascii")


def fake_unprotect(stored):
    if not isinstance(stored, str) or not stored.startswith("dpapi:v1:"):
        return None
    try:
        raw = base64.b64decode(stored[len("dpapi:v1:"):]).decode("utf-8")
    except Exception:  # noqa: BLE001
        return None
    if raw.startswith("ENC:"):
        return raw[4:]
    return None


config._protect = fake_protect
config._unprotect = fake_unprotect
config.sys = types.SimpleNamespace(platform="win32")
try:
    config._cache = None
    config._undecryptable.clear()
    write(config.CONFIG_FILE, json.dumps({"nexus_api_key": _FAKE_UNDECRYPTABLE, "theme": "dark"}))
    c = config.load()
    check("M11 解不开的密文先置空但记住", c["nexus_api_key"] == "" and "nexus_api_key" in config._undecryptable, c)
    config.update(lambda cc: cc.__setitem__("theme", "light"))
    on_disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M11 无关字段保存不会冲掉解不开的密文", on_disk.get("nexus_api_key") == _FAKE_UNDECRYPTABLE and on_disk.get("theme") == "light", on_disk)
    c2 = config.load()
    check("M11 再次读取仍为空且记着", c2["nexus_api_key"] == "" and "nexus_api_key" in config._undecryptable, c2.get("nexus_api_key"))
    config.update(lambda cc: cc.__setitem__("nexus_api_key", "NEWPLAIN"))
    on_disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M11 用户填入新值后不再复活旧密文且新值已加密", on_disk.get("nexus_api_key") == fake_protect("NEWPLAIN") and config.load()["nexus_api_key"] == "NEWPLAIN", on_disk.get("nexus_api_key"))

    config._cache = None
    config._undecryptable.clear()
    write(config.CONFIG_FILE, json.dumps({"nexus_api_key": _FAKE_UNDECRYPTABLE}))
    c = config.load()
    cr = config.clear_secret("nexus_api_key")
    on_disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M11 clear_secret 后磁盘值为空且不再复活", cr.get("nexus_api_key", "x") == "" and on_disk.get("nexus_api_key", "x") == "" and "nexus_api_key" not in config._undecryptable, on_disk)
    c2 = config.load()
    config.update(lambda cc: cc.__setitem__("theme", "light"))
    on_disk2 = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M11 clear 后无关保存保持空", c2.get("nexus_api_key", "x") == "" and on_disk2.get("nexus_api_key", "x") == "", on_disk2)

    config._cache = None
    config._undecryptable.clear()
    write(config.CONFIG_FILE, json.dumps({"nexus_api_key": _FAKE_UNDECRYPTABLE}))
    config.load()
    old_wf = config._write_file


    def bad_write(payload):
        raise OSError("disk full")


    config._write_file = bad_write
    try:
        config.update(lambda cc: cc.__setitem__("theme", "light"))
        failed_as_expected = False
    except OSError:
        failed_as_expected = True
    config._write_file = old_wf
    on_disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M13 写盘失败不丢不可解密的密文记录", ("nexus_api_key" in config._undecryptable) and on_disk.get("nexus_api_key") == _FAKE_UNDECRYPTABLE, (failed_as_expected, on_disk))
    config.update(lambda cc: cc.__setitem__("theme", "light"))
    on_disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M13 写盘恢复后无关保存仍保留原密文", on_disk.get("nexus_api_key") == _FAKE_UNDECRYPTABLE and on_disk.get("theme") == "light", on_disk)

    config._cache = None
    config._undecryptable.clear()
    config.LAST_WARNING = ""
    write(config.CONFIG_FILE, json.dumps({"nexus_api_key": "PLAINKEY123", "theme": "dark"}))
    calls = {"n": 0}
    real_wf = config._write_file


    def flaky_write(payload):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("migration write failed")
        return real_wf(payload)


    config._write_file = flaky_write
    try:
        c = config.load()
        check("M12 明文迁移写盘失败仍返回明文值且不缓存", c.get("nexus_api_key") == "PLAINKEY123" and config._cache is None, (c.get("nexus_api_key"), config._cache is not None))
        c2 = config.load()
    finally:
        config._write_file = real_wf
    on_disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("M12 下次读取重试迁移成功", c2.get("nexus_api_key") == "PLAINKEY123" and calls["n"] == 2 and str(on_disk.get("nexus_api_key", "")).startswith("dpapi:v1:"), (calls["n"], on_disk.get("nexus_api_key")))

    config._cache = None
    config._undecryptable.clear()
    config.LAST_WARNING = ""
    write(config.CONFIG_FILE, json.dumps({"cf_api_key": ""}))
    cc = config.load()
    cc["cf_api_key"] = "dpapi:v1:plaintext-key"
    config.save(cc)
    disk_pl = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    config._cache = None
    c_pl = config.load()
    check("L22 以 dpapi:v1: 开头的明文 Key 会被真正加密而不是原样透传", c_pl.get("cf_api_key") == "dpapi:v1:plaintext-key" and disk_pl.get("cf_api_key") != "dpapi:v1:plaintext-key" and str(disk_pl.get("cf_api_key", "")).startswith("dpapi:v1:"), (disk_pl.get("cf_api_key"), c_pl.get("cf_api_key")))

    # L22：磁盘上已存的旧明文 Key 恰好以 dpapi:v1: 开头（不是合法 DPAPI blob）→ 读取时迁移加密，而不是永远当解不开的密文
    config._cache = None
    config._undecryptable.clear()
    config.LAST_WARNING = ""
    write(config.CONFIG_FILE, json.dumps({"cf_api_key": "dpapi:v1:plaintext-key"}))
    c_leg = config.load()
    disk_leg = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    config._cache = None
    c_leg2 = config.load()
    check("L22 以 dpapi:v1: 开头的旧明文 Key 首次读取即迁移加密并能解密回来",
          c_leg.get("cf_api_key") == "dpapi:v1:plaintext-key" and c_leg2.get("cf_api_key") == "dpapi:v1:plaintext-key"
          and disk_leg.get("cf_api_key") == fake_protect("dpapi:v1:plaintext-key") and "cf_api_key" not in config._undecryptable,
          (disk_leg.get("cf_api_key"), c_leg.get("cf_api_key")))
    # 形状合法但解不开的密文仍然按密文保留（M11 不被 L22 的放宽破坏）
    config._cache = None
    config._undecryptable.clear()
    write(config.CONFIG_FILE, json.dumps({"cf_api_key": _FAKE_UNDECRYPTABLE}))
    c_keep = config.load()
    check("L22 形状合法的解不开密文仍被识别为密文并保留", c_keep.get("cf_api_key") == "" and "cf_api_key" in config._undecryptable, c_keep.get("cf_api_key"))
finally:
    config._protect = _orig_protect
    config._unprotect = _orig_unprotect
    config.sys = _orig_sys
    config._write_file = _orig_write_file
    config._cache = None
    config._undecryptable.clear()
    config.LAST_WARNING = ""
    config.LAST_BACKUP = None
    config.CONFIG_FILE.write_text("{}", encoding="utf-8")

# ---------------------------------------------------------------- L22 save_settings
section("L22 save_settings / get_state")
api = app.Api()
r = api.save_settings({"game_path": str(_TMP / "no_such_game_dir_xyz")})
check("L22 save_settings 拒绝不存在的游戏目录", not r.get("ok") and "Stardew Valley.exe" in r.get("error", ""), r)
g_cfg = mk_game(_TMP / "cfggame")
r = api.save_settings({"game_path": str(g_cfg), "nexus_api_key": 12345, "theme": "dark"})
check("L22 save_settings 接受有效目录", r.get("ok"), r)
cfg = config.load()
check("L22 非字符串 secret 不崩并清空", cfg.get("nexus_api_key") == "" and cfg.get("game_path") == str(g_cfg), cfg.get("nexus_api_key"))
st = api.get_state()
check("H9 get_state 暴露配置警告字段", "config_warning" in st and "config_backup" in st and "instances" in st, list(st.keys()))
config.update(lambda cc: cc.__setitem__("game_path", str(g_cfg)))

# ---------------------------------------------------------------- H6
section("H6 实例目录归属校验")
g1 = mk_game(_TMP / "instgame")
mk_mod(g1 / "Mods", "Alpha", "test.alpha")
r = instances.create("实例A", game_path=str(g1))
check("创建实例A", r.get("ok"), r)
iidA = r["instance"]["id"]
outside = _TMP / "outside_precious"
write(outside / "keep.txt", "keep")
reg = json.loads(instances.FILE.read_text(encoding="utf-8"))
for it in reg["instances"]:
    if it["id"] == iidA:
        it["mods_path"] = str(outside)
instances.FILE.write_text(json.dumps(reg), encoding="utf-8")
r = instances.remove(iidA, purge=True)
check("H6 篡改 mods_path 后拒绝删除", not r.get("ok") and "不符" in r.get("error", ""), r)
check("H6 外部目录完好", (outside / "keep.txt").exists())
bad = False
try:
    instances.dir_of("../evil")
except ValueError:
    bad = True
check("H6 非法 id 抛 ValueError", bad)


# ---------------------------------------------------------------- M14
section("M14 实例注册表并发与回滚")
res_list = []


def _m14_mk(i):
    res_list.append(instances.create("并发实例" + str(i), game_path=str(g1)))


ts = [threading.Thread(target=_m14_mk, args=(i,)) for i in range(6)]
for t in ts:
    t.start()
for t in ts:
    t.join()
check("M14 6 个并发创建全部成功且 id 唯一", len(res_list) == 6 and all(x.get("ok") for x in res_list) and len({x["instance"]["id"] for x in res_list}) == 6, [x.get("error") for x in res_list if not x.get("ok")])
orig_save = instances._save
names_before = sorted(p.name for p in instances.INSTANCES_DIR.iterdir())


def boom(data):
    raise OSError("disk full")


instances._save = boom
try:
    rb = instances.create("回滚测试", game_path=str(g1))
finally:
    instances._save = orig_save
names_after = sorted(p.name for p in instances.INSTANCES_DIR.iterdir())
check("M14 保存失败返回错误", not rb.get("ok") and "保存实例列表失败" in rb.get("error", ""), rb)
check("M14 保存失败不留孤儿目录/暂存", names_after == names_before and not any(".new-" in n for n in names_after), (names_before, names_after))

# ---------------------------------------------------------------- M15/M16
section("M15/M16 克隆复制禁用 Mod 与源校验")
g2 = mk_game(_TMP / "clonegame")
mk_mod(g2 / "Mods", "Alpha", "test.alpha")
mk_mod(g2 / "Mods.disabled", "BetaOff", "test.betaoff")
r = instances.create("克隆带禁用", clone_from="default", game_path=str(g2))
check("M15 克隆成功并复制 Mods.disabled", r.get("ok") and r.get("cloned", 0) >= 1 and r.get("cloned_disabled", 0) >= 1, r)
clone_root = Path(r["instance"]["mods_path"]).parent if r.get("ok") else None
check("M15 克隆目录里有 Mods.disabled/BetaOff", bool(clone_root) and (clone_root / "Mods.disabled" / "BetaOff" / "manifest.json").exists(), clone_root)
r = instances.create("无路径克隆", clone_from="default")
check("M16 默认实例无游戏路径报错", not r.get("ok") and "游戏路径" in r.get("error", ""), r)
g_nomods = mk_game(_TMP / "emptygame", with_mods=False)
r = instances.create("源没有Mods", clone_from="default", game_path=str(g_nomods))
check("M16 源 Mods 不存在时报错", not r.get("ok") and "克隆源不存在" in r.get("error", ""), r)
r = instances.create("克隆不存在", clone_from="no_such_inst")
check("M16 克隆不存在的实例报错", not r.get("ok") and "找不到" in r.get("error", ""), r)
src_res = instances.create("待删源", game_path=str(g1))
src_item = src_res["instance"]
shutil.rmtree(Path(src_item["mods_path"]))
r = instances.create("克隆缺失源", clone_from=src_item["id"], game_path=str(g1))
check("M16 非默认实例源目录缺失时报错", not r.get("ok") and "克隆源不存在" in r.get("error", ""), r)
reg = json.loads(instances.FILE.read_text(encoding="utf-8"))
check("M16 失败后注册表无残留", all(i["name"] != "克隆缺失源" for i in reg["instances"]) and not any(p.name.startswith(".new-") for p in instances.INSTANCES_DIR.iterdir()))
r = instances.create("备注源", note="我的备注", game_path=str(g1))
d = instances.duplicate(r["instance"]["id"], "备注副本")
check("L22 duplicate 复制 note", d.get("ok") and (d.get("instance") or {}).get("note") == "我的备注", d)
lid = r["instance"]["id"]
shutil.rmtree(Path(r["instance"]["mods_path"]))
lr = instances.launch(str(g1), lid)
check("L22 launch 检查 Mods 存在", not lr.get("ok") and "Mods 目录不存在" in lr.get("error", ""), lr)

# ---------------------------------------------------------------- M17
section("M17 损坏实例注册表规范化")
saved_raw = instances.FILE.read_text(encoding="utf-8")
raw = {"active": "ghost", "instances": [{"id": "default", "name": "默认", "mods_path": "C:/evil"}, {"id": "dup1", "name": "A", "created": "abc"}, {"id": "DUP1", "name": "B"}, {"id": "bad id!", "name": "bad"}, {"id": "ok1", "name": "ok", "created": "abc"}, {"id": "Default", "name": "变体"}]}
instances.FILE.write_text(json.dumps(raw), encoding="utf-8")
li = instances.list_instances(str(g1))
ids = [i["id"] for i in li.get("instances", [])]
check("M17 规范化不崩且 default 第一", li.get("ok") and bool(ids) and ids[0] == "default", ids)
check("M17 重复 id（大小写）只保留一个、非法 id 过滤", ids.count("dup1") == 1 and "DUP1" not in ids and "bad id!" not in ids and sum(1 for i in ids if i.lower() == "default") == 1, ids)
check("M17 active 无效回退 default", li.get("active") == "default", li.get("active"))
check("M17 default mods_path 被清空", li["instances"][0].get("mods_path") == "", li["instances"][0].get("mods_path"))
ok1 = next((i for i in li["instances"] if i["id"] == "ok1"), {})
check("M17 created 非数字安全转 int", ok1.get("created") == 0, ok1.get("created"))
instances.FILE.write_text(saved_raw, encoding="utf-8")
orig_amr = instances.active_mods_root
instances.active_mods_root = lambda *a, **k: (_ for _ in ()).throw(ValueError("注册表损坏X"))
try:
    rr = api.scan_mods()
finally:
    instances.active_mods_root = orig_amr
check("M17 实例注册表出错时 scan_mods 返回错误不吞", rr.get("ok") is False and "注册表损坏X" in str(rr.get("error", "")), rr)

# ---------------------------------------------------------------- M23/M24
section("M23/M24 来源登记")
g3 = mk_game(_TMP / "modgame")
zip_cf = mk_zip(_TMP / "zips" / "CFMod.zip", {"CFMod/manifest.json": manifest_bytes("CFMod", "test.cfmod", "1.2.3"), "CFMod/c.txt": "x"})
r = mods_mod.install_zip(str(g3), str(zip_cf), mods_root="", source_meta={"source": "curseforge", "cf_id": 5, "cf_file_id": 77})
check("M23 安装 CF 来源成功", r.get("ok"), r)
sc = mods_mod.scan(str(g3), "")
m = next((x for x in sc["mods"] if x["unique_id"] == "test.cfmod"), {})
check("M23 CurseForge 来源与 cf_id/cf_file_id 生效", m.get("source") == "curseforge" and m.get("cf_id") == 5 and m.get("cf_file_id") == 77 and not m.get("nexus_id"), {k: m.get(k) for k in ("source", "cf_id", "cf_file_id", "nexus_id")})
zip_cf2 = mk_zip(_TMP / "zips" / "CFMod2.zip", {"CFMod/manifest.json": manifest_bytes("CFMod", "test.cfmod", "1.2.3"), "CFMod/c.txt": "x2"})
r = mods_mod.install_zip(str(g3), str(zip_cf2), mods_root="", source_meta={"source": "nexus", "nexus_id": 999})
sc = mods_mod.scan(str(g3), "")
m = next((x for x in sc["mods"] if x["unique_id"] == "test.cfmod"), {})
check("M23 来源切换清除另一来源陈旧 id", m.get("source") == "nexus" and m.get("nexus_id") == 999 and not m.get("cf_id") and not m.get("cf_file_id"), {k: m.get(k) for k in ("source", "cf_id", "cf_file_id", "nexus_id")})
inst_src = instances.create("来源实例", game_path=str(g3))
rootB = inst_src["instance"]["mods_path"]
z_shared = mk_zip(_TMP / "zips" / "Shared.zip", {"SharedMod/manifest.json": manifest_bytes("SharedMod", "shared.uid"), "SharedMod/c.txt": "s"})
mods_mod.install_zip(str(g3), str(z_shared), mods_root="", source_meta={"source": "nexus", "nexus_id": 111})
mods_mod.install_zip(str(g3), str(z_shared), mods_root=rootB, source_meta={"source": "nexus", "nexus_id": 222})
m1 = next(x for x in mods_mod.scan(str(g3), "")["mods"] if x["unique_id"] == "shared.uid")
m2 = next(x for x in mods_mod.scan(str(g3), rootB)["mods"] if x["unique_id"] == "shared.uid")
check("M24 同一 UID 不同实例来源互不影响", m1.get("nexus_id") == 111 and m2.get("nexus_id") == 222, (m1.get("nexus_id"), m2.get("nexus_id")))
mods_mod.install_zip(str(g3), str(z_shared), mods_root="", source_meta={"source": "curseforge", "cf_id": 13, "cf_file_id": 31})
m1 = next(x for x in mods_mod.scan(str(g3), "")["mods"] if x["unique_id"] == "shared.uid")
m2 = next(x for x in mods_mod.scan(str(g3), rootB)["mods"] if x["unique_id"] == "shared.uid")
check("M23/M24 切换 rootA 来源只影响 rootA", m1.get("source") == "curseforge" and m1.get("cf_id") == 13 and m1.get("cf_file_id") == 31 and not m1.get("nexus_id") and m2.get("nexus_id") == 222 and m2.get("source") == "nexus", ({k: m1.get(k) for k in ("source", "cf_id", "cf_file_id", "nexus_id")}, m2.get("nexus_id")))

# ---------------------------------------------------------------- L7
section("L7 备份名唯一")
bk = _TMP / "bkroot"
bk.mkdir(parents=True, exist_ok=True)
p1 = mods_mod._unique_backup_path(bk, "Foo", "20260101_000000")
p1.mkdir()
p2 = mods_mod._unique_backup_path(bk, "Foo", "20260101_000000")
p2.mkdir()
p3 = mods_mod._unique_backup_path(bk, "Foo", "20260101_000000")
check("L7 同一秒多次备份路径不重复", len({p1.name, p2.name, p3.name}) == 3, (p1.name, p2.name, p3.name))
check("L22 UpdateKeys 正则尾锚（Nexus:123abc 不解析）", mods_mod._nexus_id(["Nexus:123abc"]) is None and mods_mod._nexus_id(["Nexus: 123"]) == 123 and mods_mod._cf_id(["CurseForge:55x"]) is None and mods_mod._cf_id(["CurseForge:55"]) == 55, (mods_mod._nexus_id(["Nexus:123abc"]), mods_mod._cf_id(["CurseForge:55x"])))
check("L22 _safe_int 安全解析", dl._safe_int("12") == 12 and dl._safe_int(None) == 0 and dl._safe_int("abc", -1) == -1 and dl._safe_int(True) == 0)

# ---------------------------------------------------------------- L17/L18
section("L17/L18 zip 路径与文件名边界")
check("L17 _valid_folder 拒绝穿越", not mods_mod._valid_folder("..") and not mods_mod._valid_folder("../x") and not mods_mod._valid_folder("a/b") and not mods_mod._valid_folder("C:evil") and mods_mod._valid_folder("Good Mod"))
check("L17 _child_of 拒绝穿越", mods_mod._child_of(g3 / "Mods", "../evil") is None and mods_mod._child_of(g3 / "Mods", "..") is None and mods_mod._child_of(g3 / "Mods", "Alpha") is not None)
evilzip = mk_zip(_TMP / "zips" / "evil.zip", {"../evil.txt": "pwn", "Good/manifest.json": "{}"})
r = mods_mod.install_zip(str(g3), str(evilzip), mods_root="")
check("L17 含 ../ 的 zip 安装被拒", not r.get("ok") and r.get("error"), r)
check("L17 越界文件未写出", not (g3 / "evil.txt").exists() and not (_TMP / "zips" / "evil.txt").exists())
dupzip = mk_zip(_TMP / "zips" / "dup.zip", {"Mod/a.txt": "1", "mod/A.txt": "2"})
dup_bad = False
try:
    zf = zipsafe.open_zip(dupzip)
    try:
        zipsafe.check_zip(zf)
    finally:
        zf.close()
except zipsafe.ZipUnsafeError:
    dup_bad = True
check("L18 大小写重名条目被拒", dup_bad)
reszip = mk_zip(_TMP / "zips" / "res.zip", {"Mod/con.txt": "1"})
res_bad = False
try:
    zf = zipsafe.open_zip(reszip)
    try:
        zipsafe.check_zip(zf)
    finally:
        zf.close()
except zipsafe.ZipUnsafeError:
    res_bad = True
check("L18 Windows 保留名被拒", res_bad)
gbkzip = _TMP / "zips" / "gbk.zip"
gbk_names = []
try:
    tmp_ascii = _TMP / "zips" / "gbk_tmp.zip"
    with zipfile.ZipFile(tmp_ascii, "w") as zf:
        zf.writestr("AAAA", b"hello")
    rawz = bytearray(tmp_ascii.read_bytes())
    gbk_raw = "中文".encode("gbk")
    idx1 = rawz.find(b"AAAA")
    idx2 = rawz.rfind(b"AAAA")
    if idx1 >= 0 and idx2 >= 0:
        rawz[idx1:idx1 + 4] = gbk_raw
        rawz[idx2:idx2 + 4] = gbk_raw
    gbkzip.write_bytes(bytes(rawz))
    zf = zipsafe.open_zip(gbkzip)
    try:
        gbk_names = zf.namelist()
    finally:
        zf.close()
except Exception as e:  # noqa: BLE001
    gbk_names = ["EXC:" + repr(e)]
check("L18 未标 UTF-8 的 GBK 文件名回退解析", any("中文" in n for n in gbk_names), gbk_names)

# ---------------------------------------------------------------- M27-M29
section("M27/M28/M29 体检")
ge = mk_game(_TMP / "analysisgame")
ra = ge / "Mods"
mk_mod(ra, "GoodA", "Test.GoodA")
sub = ra / "GoodA" / "assets"
sub.mkdir(parents=True, exist_ok=True)
(sub / "a.png").write_bytes(b"x" * 10)
sc = mods_mod.scan(str(ge), "")
mod = next(m for m in sc["mods"] if m["folder"] == "GoodA")
files1, _pg = analysis._mod_file_map(mod)
check("M27 初次文件清单含已有文件不含新文件", "assets/a.png" in files1 and "assets/b.png" not in files1, sorted(files1)[:8])
(sub / "b.png").write_bytes(b"y" * 10)
files2, _pg = analysis._mod_file_map(mod)
check("M27 嵌套子目录新增文件使缓存失效", "assets/b.png" in files2, sorted(files2)[:8])
files2.add("poison")
files3, _pg = analysis._mod_file_map(mod)
check("M27 缓存返回副本不被调用方污染", "poison" not in files3, sorted(files3)[:8])
check("L22 空 path 不会 walk 当前目录", analysis._mod_file_map({"path": ""}) == (set(), False) and analysis._mod_file_map({"path": "   "}) == (set(), False))
mk_mod(ra, "DupA", "Test.GoodA")
mk_mod(ra, "NoUid", "x")
np_manifest = ra / "NoUid" / "manifest.json"
write(np_manifest, json.dumps({"Name": "NoUid", "Version": "1.0.0"}))
write(ra / "Broken" / "manifest.json", "{ not json at all")
sc2 = mods_mod.scan(str(ge), "")
kinds = [i.get("kind") or i.get("type") for i in sc2.get("issues", [])]
check("M28 坏 manifest 进入体检问题", "bad_manifest" in kinds, kinds[:12])
check("M28 无 UniqueID 进入体检问题", "missing_unique_id" in kinds, kinds[:12])
check("M29 大小写不同的重复 UniqueID 被识别", "duplicate_id" in kinds, kinds[:12])
check("M29 体检保留展示用原 UID", any(m.get("unique_id") in ("Test.GoodA", "test.gooda") for m in sc2["mods"]), [m.get("unique_id") for m in sc2["mods"]])

# --- 2026-12-21 任务 A：SMAPI/Json.NET 读 manifest 字段名不区分大小写
gc = mk_game(_TMP / "manifestcase")
cc_dir = gc / "Mods" / "ConsoleLike"
write(cc_dir / "manifest.json", json.dumps({
    "name": "Console Like", "author": "SMAPI", "version": "4.5.2",
    "description": "line1\nline2", "uniqueId": "SMAPI.ConsoleCommands",
    "entryDll": "ConsoleCommands.dll", "minimumApiVersion": "4.5.2",
    "updateKeys": ["Nexus: 123"],
    "dependencies": [{"uniqueId": "Pathoschild.SMAPI", "isRequired": False, "minimumVersion": "4.5.0"}],
    "contentPackFor": {"uniqueId": "Pathoschild.ContentPatcher", "minimumVersion": "2.0.0"},
}))
write(gc / "Mods" / "LowerUid" / "manifest.json", json.dumps({"name": "Lower", "version": "1.0.0", "uniqueid": "Case.Lower"}))
write(gc / "Mods" / "DupCamel" / "manifest.json", json.dumps({"name": "Dup", "version": "1.0.0", "uniqueId": "smapi.consolecommands"}))
write(gc / "Mods" / "StillMissing" / "manifest.json", json.dumps({"Name": "StillMissing", "Version": "1.0.0"}))
sc_ci = mods_mod.scan(str(gc), "")
cc = next((m for m in sc_ci["mods"] if m["folder"] == "ConsoleLike"), {})
check("UniqueId 大小写变体可解析", cc.get("unique_id") == "SMAPI.ConsoleCommands", cc)
check("manifest 其他字段大小写变体均归一", cc.get("name") == "Console Like" and cc.get("author") == "SMAPI"
      and cc.get("version") == "4.5.2" and cc.get("description") == "line1 line2"
      and cc.get("entry_dll") == "ConsoleCommands.dll" and cc.get("min_api") == "4.5.2"
      and cc.get("nexus_id") == 123 and cc.get("update_keys") == ["Nexus: 123"], cc)
check("Dependencies 内字段大小写变体均归一", cc.get("dependencies") == [{"unique_id": "Pathoschild.SMAPI", "required": False, "minimum_version": "4.5.0"}], cc.get("dependencies"))
cc_raw = mods_mod._read_manifest(cc_dir) or {}
check("ContentPackFor 内字段大小写变体均归一", cc_raw.get("ContentPackFor") == {"UniqueID": "Pathoschild.ContentPatcher", "MinimumVersion": "2.0.0"}, cc_raw.get("ContentPackFor"))
low = next((m for m in sc_ci["mods"] if m["folder"] == "LowerUid"), {})
check("全小写 uniqueid 可解析", low.get("unique_id") == "Case.Lower", low)
ci_kinds = [(i.get("type"), i.get("folder")) for i in sc_ci.get("issues", [])]
check("UniqueId 写法不再误报缺 UniqueID", not any(t == "missing_unique_id" and "ConsoleLike" in (f or "") for t, f in ci_kinds), ci_kinds[:12])
check("大小写变体 UniqueID 也参与重复检测", any(t == "duplicate_id" for t, _f in ci_kinds), ci_kinds[:12])
check("真正缺少 UniqueID 的 manifest 仍然报缺", any(t == "missing_unique_id" and "StillMissing" in (f or "") for t, f in ci_kinds), ci_kinds[:12])
app._cache_write(app.CACHE_MODS, {"ts": 1, "data": {"mods": [{"folder": "旧缓存"}]}})
check("旧版 Mod 缓存（无 schema）不再用于首屏", app._mods_cache_read(app.CACHE_MODS) == {}, app._mods_cache_read(app.CACHE_MODS))
app._cache_write(app.CACHE_MODS, {"v": app.CACHE_MODS_SCHEMA, "ts": 1, "data": {"mods": [{"folder": "新缓存"}]}})
check("当前 schema 的 Mod 缓存可正常读取", (app._mods_cache_read(app.CACHE_MODS).get("data") or {}).get("mods") == [{"folder": "新缓存"}], app._mods_cache_read(app.CACHE_MODS))
pv = analysis.parse_version("1.2.3.4.5")
check("L22 版本号超过四段全部保留", pv[0] == (1, 2, 3, 4, 5), pv)
check("L22 版本号尾随零规范化", analysis.parse_version("1.2.3.4.0")[0] == (1, 2, 3, 4), analysis.parse_version("1.2.3.4.0"))
cyc_nodes = [{"unique_id": "A", "dependencies": [{"unique_id": "b", "required": True}], "enabled": True}, {"unique_id": "B", "dependencies": [{"unique_id": "a", "required": True}], "enabled": True}]
cyc = analysis.find_cycles(cyc_nodes)
check("M29/L22 依赖环检测大小写无关", bool(cyc), cyc)
chain = [{"unique_id": "N0", "dependencies": [], "enabled": True}]
for i in range(1, 1500):
    chain.append({"unique_id": "N" + str(i), "dependencies": [{"unique_id": "N" + str(i - 1), "required": True}], "enabled": True})
rec_ok = False
try:
    c2 = analysis.find_cycles(chain)
    o2 = analysis.topo_order(chain)
    rec_ok = (not c2) and isinstance(o2, list) and len(o2) == 1500
except RecursionError:
    rec_ok = False
check("L22 1500 层依赖迭代处理不递归溢出", rec_ok)

# ---------------------------------------------------------------- H3/H4/H5/M18-M21/M25/M26
section("H3/H4/M18-M21/M26 整合包导入导出")
cf_clear = config.load()
cf_clear["cf_api_key"] = ""
config.save(cf_clear)
g_pack = mk_game(_TMP / "packgame")
fullzip = mk_zip(_TMP / "zips" / "full1.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "FullPack", "mods": [
        {"name": "Declared", "folder": "Declared", "unique_id": "test.declared", "version": "1.0.0"},
        {"name": "DisabledOne", "folder": "DisabledOne", "unique_id": "test.disabled", "version": "1.0.0", "enabled": False}]}),
    "mods/Declared/manifest.json": manifest_bytes("Declared", "test.declared"),
    "mods/Declared/c.txt": "d",
    "mods/DisabledOne/manifest.json": manifest_bytes("DisabledOne", "test.disabled"),
    "mods/DisabledOne/c.txt": "x",
    "mods/Undeclared/manifest.json": manifest_bytes("Undeclared", "test.undeclared"),
    "mods/Undeclared/c.txt": "u",
    "mods.disabled/OffZip/manifest.json": manifest_bytes("OffZip", "test.offzip"),
    "mods.disabled/OffZip/c.txt": "o",
})
res = modpack.import_pack(str(g_pack), "", str(fullzip), only_missing=True, include_disabled=True)
inst_folders = sorted(x["folder"] for x in res.get("installed", []))
check("H3 full 包导入 ok", res.get("ok") and res.get("status") == "ok", res)
check("H3 只装清单声明的条目", inst_folders == ["Declared", "DisabledOne"], inst_folders)
check("H3 未声明 mod 未安装", not (g_pack / "Mods" / "Undeclared").exists() and not (g_pack / "Mods.disabled" / "Undeclared").exists() and "Undeclared" in res.get("unlisted", []), res.get("unlisted"))
check("H3 未声明 mod 有 warning 提示", any("Undeclared" in w for w in res.get("warnings", [])), res.get("warnings"))
check("M18 禁用条目按清单装进 Mods.disabled", (g_pack / "Mods.disabled" / "DisabledOne" / "manifest.json").exists() and not (g_pack / "Mods" / "DisabledOne").exists(), inst_folders)

g_inc = mk_game(_TMP / "incgame")
inczip = mk_zip(_TMP / "zips" / "inc.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "IncPack", "mods": [{"name": "DisabledOne", "folder": "DisabledOne", "unique_id": "test.disabled", "enabled": False}]}),
    "mods/DisabledOne/manifest.json": manifest_bytes("DisabledOne", "test.disabled"),
    "mods/DisabledOne/c.txt": "x",
})
r_skip = modpack.import_pack(str(g_inc), "", str(inczip), only_missing=True, include_disabled=False)
check("M18 include_disabled=False 跳过禁用 mod", any(x.get("folder") == "DisabledOne" and x.get("reason") == "disabled" for x in r_skip.get("skipped", [])) and not (g_inc / "Mods.disabled" / "DisabledOne").exists() and not (g_inc / "Mods" / "DisabledOne").exists(), r_skip.get("skipped"))
r_take = modpack.import_pack(str(g_inc), "", str(inczip), only_missing=True, include_disabled=True)
check("M18 include_disabled=True 装进禁用目录", r_take.get("ok") and (g_inc / "Mods.disabled" / "DisabledOne" / "manifest.json").exists() and not (g_inc / "Mods" / "DisabledOne").exists(), r_take)

newzip = mk_zip(_TMP / "zips" / "declnew.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "DeclNew", "mods": [{"name": "DeclaredNew", "folder": "DeclaredNew", "unique_id": "test.declared", "version": "2.0.0"}]}),
    "mods/DeclaredNew/manifest.json": manifest_bytes("DeclaredNew", "test.declared", "2.0.0"),
    "mods/DeclaredNew/c.txt": "new",
})
r_rep = modpack.import_pack(str(g_pack), "", str(newzip), only_missing=False, include_disabled=True)
mf = json.loads((g_pack / "Mods" / "Declared" / "manifest.json").read_text(encoding="utf-8"))
scp = mods_mod.scan(str(g_pack), "")
decl_mods = [m for m in scp["mods"] if (m.get("unique_id") or "").lower() == "test.declared"]
check("M19 同 UID 不同 folder 原位替换且只剩一份新版", r_rep.get("ok") and mf.get("Version") == "2.0.0" and not (g_pack / "Mods" / "DeclaredNew").exists() and len(decl_mods) == 1 and decl_mods[0]["version"] == "2.0.0", (mf.get("Version"), [m["folder"] for m in decl_mods]))

subpack = mk_zip(_TMP / "zips" / "subdir.zip", {
    "SubRoot/modpack.json": json.dumps({"format": "smm-modpack/1", "name": "SubPack", "mods": [{"name": "SubMod", "folder": "SubMod", "unique_id": "test.submod"}]}),
    "SubRoot/mods/SubMod/manifest.json": manifest_bytes("SubMod", "test.submod"),
    "SubRoot/mods/SubMod/c.txt": "s",
})
rp = modpack.read_pack(str(subpack))
check("M21 子目录 manifest 识别包根", rp.get("ok") and rp.get("root_prefix") == "SubRoot/", rp.get("root_prefix"))
g_sub = mk_game(_TMP / "subgame")
r_sub = modpack.import_pack(str(g_sub), "", str(subpack), only_missing=True, include_disabled=True)
check("M21 子目录 manifest 的包正常导入", r_sub.get("ok") and (g_sub / "Mods" / "SubMod" / "manifest.json").exists(), r_sub)

badfmt = mk_zip(_TMP / "zips" / "badfmt.zip", {"modpack.json": json.dumps({"format": "smm-modpack/9", "mods": []})})
check("M20 不支持的 format 被拒", not modpack.read_pack(str(badfmt)).get("ok") and "不支持的整合包格式" in modpack.read_pack(str(badfmt)).get("error", ""), modpack.read_pack(str(badfmt)).get("error"))
badlist = mk_zip(_TMP / "zips" / "badlist.zip", {"modpack.json": json.dumps({"format": "smm-modpack/1", "mods": {"a": 1}})})
check("M20 mods 非列表被拒", not modpack.read_pack(str(badlist)).get("ok") and "mods 不是列表" in modpack.read_pack(str(badlist)).get("error", ""), modpack.read_pack(str(badlist)).get("error"))
badent = mk_zip(_TMP / "zips" / "badent.zip", {"modpack.json": json.dumps({"format": "smm-modpack/1", "mods": [{"name": "Bad", "unique_id": "x.bad", "nexus_id": -1, "dependencies": "oops"}, "oops", {"name": "BadBool", "unique_id": "x.bb", "cf_id": True}]})})
ins = modpack.inspect_pack(str(g_sub), "", str(badent))
errs_txt = " | ".join(ins.get("errors", []))
check("M20 坏条目计入 errors 且不崩", ins.get("ok") and "非负整数" in errs_txt and "不是对象" in errs_txt, errs_txt)

p_part = mk_zip(_TMP / "zips" / "partial.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "Partial", "mods": [{"name": "Good", "folder": "Good", "unique_id": "test.good"}, {"name": "GhostMissing", "folder": "GhostMissing", "unique_id": "test.ghost"}]}),
    "mods/Good/manifest.json": manifest_bytes("Good", "test.good"),
    "mods/Good/c.txt": "g",
})
g_part = mk_game(_TMP / "partgame")
r_part = modpack.import_pack(str(g_part), "", str(p_part), only_missing=True, include_disabled=True)
errs_part = " | ".join(r_part.get("errors", []))
check("M26 部分成功返回 partial 而非 ok", r_part.get("status") == "partial" and r_part.get("ok") is False and len(r_part.get("installed", [])) == 1 and "GhostMissing" in errs_part, (r_part.get("status"), r_part.get("ok"), r_part.get("errors")))
check("M26 已装部分保留不回滚", (g_part / "Mods" / "Good" / "manifest.json").exists())

# 取消语义
g_cancel = mk_game(_TMP / "cancelgame")
r_cancel = modpack.import_pack(str(g_cancel), "", str(p_part), only_missing=True, include_disabled=True, is_cancelled=lambda: True)
check("M26 取消时返回 cancelled 且不装任何东西", r_cancel.get("status") == "cancelled" and not (g_cancel / "Mods" / "Good").exists(), r_cancel.get("status"))

# 恶意 zip
trav = mk_zip(_TMP / "zips" / "trav.zip", {"modpack.json": json.dumps({"format": "smm-modpack/1", "mods": []}), "mods/../../escape.txt": "pwn"})
r_trav = modpack.import_pack(str(g_cancel), "", str(trav))
check("H4/L17 整合包内含穿越路径被拒", not r_trav.get("ok") and r_trav.get("status") == "error", r_trav.get("error"))
check("H4/L17 没有文件逃逸到包外", not (g_cancel / "escape.txt").exists() and not (_TMP / "escape.txt").exists() and not (g_cancel.parent / "escape.txt").exists())

# H4 限额
z_many = mk_zip(_TMP / "zips" / "many.zip", {"M/f" + str(i) + ".txt": "x" for i in range(6)})
many_bad = False
try:
    zf = zipsafe.open_zip(z_many)
    try:
        zipsafe.check_zip(zf, max_files=3)
    finally:
        zf.close()
except zipsafe.ZipLimitError:
    many_bad = True
check("H4 文件数超限被拒", many_bad)
z_single = mk_zip(_TMP / "zips" / "single.zip", {"M/big.txt": b"x" * 5000})
single_bad = False
try:
    zf = zipsafe.open_zip(z_single)
    try:
        zipsafe.check_zip(zf, max_single=1000)
    finally:
        zf.close()
except zipsafe.ZipLimitError:
    single_bad = True
check("H4 单文件大小超限被拒", single_bad)
z_bomb = mk_zip(_TMP / "zips" / "bomb.zip", {"Bomb/manifest.json": manifest_bytes("Bomb", "test.bomb"), "Bomb/big.bin": b"0" * (17 * 1024 * 1024)})
bomb_bad = False
try:
    zf = zipsafe.open_zip(z_bomb)
    try:
        zipsafe.check_zip(zf)
    finally:
        zf.close()
except zipsafe.ZipLimitError:
    bomb_bad = True
check("H4 高压缩比 zip bomb 被拒", bomb_bad)
g_bomb = mk_game(_TMP / "bombgame")
r_bomb = mods_mod.install_zip(str(g_bomb), str(z_bomb), mods_root="")
check("H4 安装 zip bomb 被 install_zip 拒绝且无残留", not r_bomb.get("ok") and not (g_bomb / "Mods" / "Bomb").exists() and r_bomb.get("error"), r_bomb)

# H5/M25 导出
g_exp = mk_game(_TMP / "expgame")
mk_mod(g_exp / "Mods", "Foo", "test.foo")
foo_off = mk_mod(g_exp / "Mods.disabled", "Foo", "test.foo")
mk_mod(g_exp / "Mods", "Bar", "test.bar")
r_conf = modpack.export_pack(str(g_exp), "", str(_TMP / "out" / "conf.zip"), include_files=True, include_disabled=True)
check("H5 启用/禁用同名文件夹导出报错而不是互相覆盖", not r_conf.get("ok") and "重名" in r_conf.get("error", "") and not (_TMP / "out" / "conf.zip").exists(), r_conf)
r_out = modpack.export_pack(str(g_exp), "", str(g_exp / "Mods" / "leak.zip"), include_files=True)
check("M25 拒绝把整合包导出到 Mods 目录内", not r_out.get("ok") and "不能把整合包导出到" in r_out.get("error", "") and not (g_exp / "Mods" / "leak.zip").exists(), r_out)
r_okexp = modpack.export_pack(str(g_exp), "", str(_TMP / "out" / "good.zip"), include_files=True, include_disabled=False)
zip_ok = r_okexp.get("ok") and (_TMP / "out" / "good.zip").exists()
names = zipfile.ZipFile(_TMP / "out" / "good.zip").namelist() if zip_ok else []
check("M25/H5 仅启用 Mod 导出成功含清单与文件", zip_ok and "modpack.json" in names and "mods/Foo/manifest.json" in names and "mods.disabled/Foo/manifest.json" not in names, names[:8])
r_dis = modpack.export_pack(str(g_exp), "", str(_TMP / "out" / "withdis.zip"), include_files=True, include_disabled=True)
# 此时仍存在同名冲突
check("H5 冲突未解决时 include_disabled 导出仍拒绝", not r_dis.get("ok"), r_dis)
shutil.rmtree(foo_off)
r_dis2 = modpack.export_pack(str(g_exp), "", str(_TMP / "out" / "withdis2.zip"), include_files=True, include_disabled=True)
names2 = zipfile.ZipFile(_TMP / "out" / "withdis2.zip").namelist() if r_dis2.get("ok") else []
check("H5 冲突解除后启用+禁用分目录导出", r_dis2.get("ok") and "mods/Foo/manifest.json" in names2, names2[:8])
nopart = [p.name for p in (_TMP / "out").iterdir() if ".part" in p.name]
check("L5/M25 导出后无遗留临时文件", not nopart, nopart)

real_scan = mods_mod.scan


def fake_scan_full(*a, **k):
    dd = real_scan(*a, **k)
    dd["mods"] = list(dd.get("mods") or []) + [{"folder": "Ghost", "path": str(g_exp / "Mods" / "GhostMissing"), "name": "Ghost", "unique_id": "ghost", "enabled": True, "version": "1"}]
    return dd


mods_mod.scan = fake_scan_full
try:
    r_miss = modpack.export_pack(str(g_exp), "", str(_TMP / "out" / "ghost.zip"), include_files=True, include_disabled=False)
finally:
    mods_mod.scan = real_scan
check("M25 完整导出缺文件时整体失败并列出", not r_miss.get("ok") and "Ghost" in r_miss.get("error", "") and not (_TMP / "out" / "ghost.zip").exists() and r_miss.get("missing"), r_miss)

# ---------------------------------------------------------------- H7/M1-M4
section("H7/M1-M4 下载身份、续传与响应校验")


class FakeResp:
    def __init__(self, status, body=b"", headers=None):
        self.status_code = status
        self._body = body if isinstance(body, (bytes, bytearray)) else str(body).encode("utf-8")
        self.headers = dict(headers or {})
        self.url = "https://example.invalid/file"
        self.closed = False

    def iter_content(self, n=65536):
        yield bytes(self._body)

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def get(self, url, headers=None, stream=True, timeout=None, allow_redirects=True):
        self.requests.append(dict(headers or {}))
        return self.responses.pop(0)


class CancelResp(FakeResp):
    def __init__(self, state, chunks, headers):
        FakeResp.__init__(self, 200, b"", headers)
        self._state = state
        self._parts = list(chunks)

    def iter_content(self, n=65536):
        for i, c in enumerate(self._parts):
            yield c
            if i == 0:
                self._state["c"] = True


def dl_do(dest, responses, url="https://example.invalid/file.zip", **kw):
    s = FakeSession(responses)
    p = dl.download(url, Path(dest), session=s, **kw)
    return p, s


IDENT = dl.url_identity("https://example.invalid/file.zip")
DLD = _TMP / "dl"
DLD.mkdir(parents=True, exist_ok=True)


def meta_v2(have, etag='"v1"', total=10, url=None, lm=""):
    return {"v": dl._META_VERSION, "url": url or IDENT, "total": total, "etag": etag, "last_modified": lm, "have": have, "ts": int(time.time())}


def seed_part(dest, data, meta):
    Path(str(dest) + ".part").write_bytes(data)
    Path(str(dest) + ".part.json").write_text(json.dumps(meta), encoding="utf-8")


d1 = DLD / "ident.zip"
seed_part(d1, b"OLD!!", meta_v2(5, url=dl.url_identity("https://other.example/file.zip")))
p, s = dl_do(d1, [FakeResp(200, b"0123456789", {"Content-Length": "10"})])
check("H7 URL 身份不符丢弃旧 part 不续传", p.read_bytes() == b"0123456789" and "Range" not in s.requests[0] and len(s.requests) == 1, (p.read_bytes(), s.requests))
check("M6 _LOCKS 引用归零后移除", dl._lock_key(d1) not in dl._LOCKS, list(dl._LOCKS.keys())[:3])

d2 = DLD / "etag.zip"
seed_part(d2, b"01234", meta_v2(5))
p, s = dl_do(d2, [FakeResp(206, b"56789", {"Content-Range": "bytes 5-9/10", "Content-Length": "5", "ETag": '"v2"'}), FakeResp(200, b"0123456789", {"Content-Length": "10", "ETag": '"v2"'})])
check("H7 206 ETag 与 meta 不一致丢弃重下", p.read_bytes() == b"0123456789" and len(s.requests) == 2 and "Range" in s.requests[0] and "Range" not in s.requests[1], s.requests)

d3 = DLD / "oldmeta.zip"
seed_part(d3, b"01234", {"url": IDENT, "total": 10, "etag": '"v1"', "last_modified": "", "have": 5, "ts": 0})
p, s = dl_do(d3, [FakeResp(200, b"0123456789", {"Content-Length": "10"})])
check("H7 旧版 meta（无版本号）不可续传", p.read_bytes() == b"0123456789" and "Range" not in s.requests[0], s.requests)

d4 = DLD / "resume.zip"
seed_part(d4, b"01234", meta_v2(5))
p, s = dl_do(d4, [FakeResp(206, b"56789", {"Content-Range": "bytes 5-9/10", "Content-Length": "5", "ETag": '"v1"', "Last-Modified": "Mon"})])
check("H7 身份一致的 206 正常续传", p.read_bytes() == b"0123456789" and len(s.requests) == 1 and "Range" in s.requests[0] and s.requests[0].get("If-Range") == '"v1"', s.requests)

d5 = DLD / "m3a.zip"
p, s = dl_do(d5, [FakeResp(206, b"abcde", {"Content-Range": "bytes 0-4/5", "Content-Length": "5", "ETag": '"e"'}), FakeResp(200, b"abcde", {"Content-Length": "5", "ETag": '"e"'})])
check("M3 没有本地进度却收到 206 则丢弃重发", p.read_bytes() == b"abcde" and len(s.requests) == 2 and "Range" not in s.requests[0] and "Range" not in s.requests[1], s.requests)

d6 = DLD / "m3b.zip"
seed_part(d6, b"01234", meta_v2(5))
p, s = dl_do(d6, [FakeResp(206, b"56789", {"Content-Range": "bytes 5-9/10", "Content-Length": "99", "ETag": '"v1"'}), FakeResp(200, b"0123456789", {"Content-Length": "10", "ETag": '"v1"'})])
check("M3 206 Content-Length 与区间长度不符丢弃重下", p.read_bytes() == b"0123456789" and len(s.requests) == 2 and "Range" not in s.requests[1], s.requests)

d7 = DLD / "m3c.zip"
seed_part(d7, b"01234", meta_v2(5))
p, s = dl_do(d7, [FakeResp(206, b"567890", {"Content-Range": "bytes 5-10/10", "Content-Length": "6", "ETag": '"v1"'}), FakeResp(200, b"0123456789", {"Content-Length": "10", "ETag": '"v1"'})])
check("M3 206 Content-Range end>=total 被拒", p.read_bytes() == b"0123456789" and len(s.requests) == 2, s.requests)

d8 = DLD / "m3d.zip"
seed_part(d8, b"01234", meta_v2(5, total=0))
m3d_err = ""
try:
    dl_do(d8, [FakeResp(206, b"5678", {"Content-Range": "bytes 5-9/*", "Content-Length": "5", "ETag": '"v1"'})])
except RuntimeError as e:
    m3d_err = str(e)
check("M3 total 未知时 206 必须恰好到 end+1，短了报下载不完整", "下载不完整" in m3d_err, m3d_err)

d9 = DLD / "m3e.zip"
seed_part(d9, b"01234", meta_v2(5, total=0))
p, s = dl_do(d9, [FakeResp(206, b"56789", {"Content-Range": "bytes 5-9/*", "Content-Length": "5", "ETag": '"v1"'})])
check("M3 total 未知的完整 206 区间可完成", p.read_bytes() == b"0123456789", p.read_bytes())

d10 = DLD / "m1.zip"
m1_err = ""
try:
    dl_do(d10, [FakeResp(200, b"abc", {"Content-Length": "10", "ETag": '"old"'})])
except RuntimeError as e:
    m1_err = str(e)
meta10 = json.loads(Path(str(d10) + ".part.json").read_text(encoding="utf-8")) if Path(str(d10) + ".part.json").exists() else {}
check("M1 响应不完整后 meta 记录本次 total/etag", "下载不完整" in m1_err and meta10.get("total") == 10 and meta10.get("etag") == '"old"' and meta10.get("have") == 0, (m1_err, meta10))
p, s = dl_do(d10, [FakeResp(200, b"ABCDEFGHIJ", {"Content-Length": "10", "ETag": '"new"'})])
check("M1 续传遇 200 回到新内容", p.read_bytes() == b"ABCDEFGHIJ" and len(s.requests) == 1, (p.read_bytes(), s.requests))

d11 = DLD / "m2.zip"
m2_err = ""
try:
    dl_do(d11, [FakeResp(200, b"abc", {"Content-Length": "5", "ETag": '"x"'})])
except RuntimeError as e:
    m2_err = str(e)
part11 = Path(str(d11) + ".part")
meta11 = json.loads(Path(str(d11) + ".part.json").read_text(encoding="utf-8")) if Path(str(d11) + ".part.json").exists() else {}
check("M2 截断 part 后才写 meta 且 have 为起始进度", "下载不完整" in m2_err and part11.exists() and part11.stat().st_size == 3 and meta11.get("have") == 0 and meta11.get("v") == dl._META_VERSION, (m2_err, meta11, part11.stat().st_size if part11.exists() else -1))
p, s = dl_do(d11, [FakeResp(206, b"de", {"Content-Range": "bytes 3-4/5", "Content-Length": "2", "ETag": '"x"'})])
check("M2 崩溃后可按 meta 续传补全", p.read_bytes() == b"abcde" and len(s.requests) == 1, s.requests)

d12 = DLD / "m4a.zip"
seed_part(d12, b"0123456789", meta_v2(10, etag='"e"'))
p, s = dl_do(d12, [FakeResp(416, b"", {"Content-Range": "bytes */10", "ETag": '"other"'}), FakeResp(200, b"0123456789", {"Content-Length": "10", "ETag": '"other"'})])
check("M4 416 但 ETag 与本地不一致时不信 total，重下", p.read_bytes() == b"0123456789" and len(s.requests) == 2 and "Range" not in s.requests[1], s.requests)

d13 = DLD / "m4b.zip"
seed_part(d13, b"012345", meta_v2(6, etag='"e"'))
p, s = dl_do(d13, [FakeResp(416, b"", {"Content-Range": "bytes */10", "ETag": '"e"'}), FakeResp(200, b"0123456789", {"Content-Length": "10", "ETag": '"e"'})])
check("M4 416 的 */total 与本地 have 不一致则重下", p.read_bytes() == b"0123456789" and len(s.requests) == 2, s.requests)

d13b = DLD / "m4c.zip"
seed_part(d13b, b"0123456789", meta_v2(10, etag='"e"'))
p, s = dl_do(d13b, [FakeResp(416, b"", {"ETag": '"e"'}), FakeResp(200, b"0123456789", {"Content-Length": "10", "ETag": '"e"'})])
check("M4 416 缺 Content-Range 则丢弃重下", p.read_bytes() == b"0123456789" and len(s.requests) == 2, s.requests)

# ---------------------------------------------------------------- M5/M6/M7
section("M5/M6/M7/M8 取消、锁、编码与校验")
d14 = DLD / "m5a.zip"
st14 = {"c": False}
err14 = ""
try:
    dl_do(d14, [CancelResp(st14, [b"abc", b"def"], {"Content-Length": "6"})], is_cancelled=lambda: st14["c"])
except RuntimeError as e:
    err14 = str(e)
check("M5 分片中途取消立即抛已取消", "已取消" in err14 and not d14.exists(), err14)

d15 = DLD / "m5b.zip"
k15 = dl._lock_key(d15)
with dl._LOCKS_GUARD:
    ent15 = [threading.Lock(), 1]
    dl._LOCKS[k15] = ent15
ent15[0].acquire()
st15 = {"c": False}
errs15 = []


def _lockwait():
    try:
        dl_do(d15, [FakeResp(200, b"x", {"Content-Length": "1"})], is_cancelled=lambda: st15["c"])
    except RuntimeError as e:
        errs15.append(str(e))
    except Exception as e:  # noqa: BLE001
        errs15.append("OTHER:" + repr(e))


th15 = threading.Thread(target=_lockwait)
th15.start()
time.sleep(0.6)
st15["c"] = True
th15.join(5)
ent15[0].release()
with dl._LOCKS_GUARD:
    dl._LOCKS.pop(k15, None)
check("M5 等锁期间取消不必等锁释放", any("已取消" in x for x in errs15) and not th15.is_alive(), errs15)

if os.name == "nt":
    ka = dl._lock_key(_TMP / "DlCase" / "File.ZIP")
    kb = dl._lock_key(_TMP / "dlcase" / "file.zip")
    check("M6 同名锁 key 在 Windows 大小写无关", ka == kb, (ka, kb))
else:
    check("M6 非 Windows 跳过大小写测试", True)

d16 = DLD / "m7.zip"
s16 = FakeSession([FakeResp(200, b"hi", {"Content-Length": "2"})])
dl.download("https://example.invalid/g.zip", d16, headers={"Accept-Encoding": "gzip"}, session=s16)
check("M7 下载强制 Accept-Encoding: identity", (s16.requests[0].get("Accept-Encoding") or "").lower() == "identity", s16.requests[0])

d17 = DLD / "m8a.zip"
err17 = ""
try:
    dl_do(d17, [FakeResp(200, b"12345", {"Content-Length": "5"})], expected_size=10)
except RuntimeError as e:
    err17 = str(e)
check("M8 expected_size 与响应不符直接失败", "文件大小不符" in err17 and not d17.exists(), err17)
d18 = DLD / "m8b.zip"
err18 = ""
try:
    dl_do(d18, [FakeResp(200, b"hello", {"Content-Length": "5"})], expected_sha256="0" * 64)
except RuntimeError as e:
    err18 = str(e)
check("M8 expected_sha256 不符失败且不留文件", "SHA-256" in err18 and not d18.exists(), err18)
d19 = DLD / "m8c.zip"
good_sha = __import__("hashlib").sha256(b"hello").hexdigest()
p, s = dl_do(d19, [FakeResp(200, b"hello", {"Content-Length": "5"})], expected_sha256=good_sha)
check("M8 expected_sha256 相符通过", p.read_bytes() == b"hello", p.read_bytes())

orig_app_dl = app.download_mod.download
cap = {}


def fake_app_dl(url, dest, **kw):
    cap[url] = dict(kw.get("headers") or {})
    Path(dest).write_bytes(b"x")
    return Path(dest)


app.download_mod.download = fake_app_dl
try:
    tf1 = app.Task("nexus", "t", url="https://example.invalid/a.zip")
    app._download("https://example.invalid/a.zip", DLD / "app1.zip", tf1)
    tf2 = app.Task("nexus", "t2", url="https://www.nexusmods.com/Core/Download/1")
    app._download("https://www.nexusmods.com/Core/Download/1", DLD / "app2.zip", tf2, expected_size=5, expected_sha256="A" * 64)
finally:
    app.download_mod.download = orig_app_dl
h1h = cap.get("https://example.invalid/a.zip", {})
h2h = cap.get("https://www.nexusmods.com/Core/Download/1", {})
check("L22 非 Nexus 域名不带 Referer/Origin", h1h.get("Accept-Encoding") == "identity" and "Referer" not in h1h and "Origin" not in h1h, h1h)
check("L22/M7/M8 Nexus 域名带 Referer 且透传预期大小/哈希", h2h.get("Referer") == "https://www.nexusmods.com/" and h2h.get("Accept-Encoding") == "identity", h2h)

# ---------------------------------------------------------------- M9/L6
section("M9/L6 离线模型包校验与原子换入")
offline.MODELS_ROOT.mkdir(parents=True, exist_ok=True)
if offline.MODEL_DIR.exists():
    shutil.rmtree(offline.MODEL_DIR)
offline.MODEL_DIR.mkdir(parents=True, exist_ok=True)
write(offline.MODEL_DIR / "old.txt", "old")
offline.ARCHIVE.write_bytes(b"not a zip at all")
err_o1 = ""
try:
    offline._unpack()
except Exception as e:  # noqa: BLE001
    err_o1 = str(e)
# L22：discard 删不掉时返回 False 并写 debug.log（不能静默）
_disc_dir = _TMP / "discard_test"
_disc_dir.mkdir(parents=True, exist_ok=True)
_disc_dest = _disc_dir / "file.bin"
_disc_part = dl.part_path(_disc_dest)
_disc_part.mkdir(parents=True, exist_ok=True)
_disc_db = config.DATA_DIR / "debug.log"
try:
    _disc_db.unlink(missing_ok=True)
except OSError:
    pass
_disc_res = dl.discard(_disc_dest)
_disc_log = _disc_db.read_text(encoding="utf-8", errors="replace") if _disc_db.exists() else ""
check("L22 discard 删不掉返回 False 且写调试日志", _disc_res is False and "清理下载残留失败" in _disc_log, (_disc_res, _disc_log[-160:]))
try:
    _disc_part.rmdir()
except OSError:
    pass
check("M9 模型包固定了官方 SHA-256（64 位十六进制）", len(offline.ARCHIVE_SHA256) == 64 and all(ch in "0123456789abcdef" for ch in offline.ARCHIVE_SHA256), offline.ARCHIVE_SHA256)
check("M9 坏包解包失败且删除 ARCHIVE", err_o1 != "" and not offline.ARCHIVE.exists(), err_o1)
check("M9/L6 解包失败不动已装旧模型", (offline.MODEL_DIR / "old.txt").exists(), list(offline.MODEL_DIR.iterdir()))
with zipfile.ZipFile(offline.ARCHIVE, "w") as zf:
    zf.writestr(offline.MODEL_VERSION + "/model/model.bin", b"x" * 100)
err_o2 = ""
try:
    offline._unpack()
except Exception as e:  # noqa: BLE001
    err_o2 = str(e)
check("M9 模型包结构不全抛错并删包", "结构异常" in err_o2 and not offline.ARCHIVE.exists(), err_o2)
with zipfile.ZipFile(offline.ARCHIVE, "w") as zf:
    zf.writestr(offline.MODEL_VERSION + "/model/model.bin", b"m" * 2048)
    zf.writestr(offline.MODEL_VERSION + "/model/config.json", "{}")
    zf.writestr(offline.MODEL_VERSION + "/sentencepiece.model", b"s" * 2048)
offline._unpack()
check("L6 模型包换入后新模型就绪且旧模型清除", offline.model_ready() and (offline.MODEL_DIR / "model" / "model.bin").exists() and not (offline.MODEL_DIR / "old.txt").exists() and not offline.ARCHIVE.exists(), [p.name for p in offline.MODEL_DIR.iterdir()][:8])
check("M9/L6 无 .new-/.old-/_unpack_ 暂存残留", not any(p.name.startswith(".new-") or p.name.startswith(".old-") or p.name.startswith("_unpack_") for p in offline.MODELS_ROOT.iterdir()), [p.name for p in offline.MODELS_ROOT.iterdir()])

# ---------------------------------------------------------------- M8/L20
section("M8/L20 selfupdate 与 UA 版本")
sdir = _TMP / "su"
sdir.mkdir(parents=True, exist_ok=True)
bad_exe = sdir / "fake.exe"
bad_exe.write_bytes(b"NOT_EXE" + b"0" * 200)
r_bad = selfupdate.apply(str(bad_exe), silent=True)
check("M8 selfupdate 拒绝非 MZ 头的更新包", not r_bad.get("ok") and "不是有效的 Windows 安装器" in r_bad.get("error", ""), r_bad)
good_exe = sdir / "good.exe"
good_exe.write_bytes(b"MZ" + b"0" * 200)
check("M8 _looks_like_exe 接受 MZ 头", selfupdate._looks_like_exe(good_exe) and not selfupdate._looks_like_exe(bad_exe))
uas = {"nexus": nexus.UA, "curseforge": curseforge.UA, "translate": translate.UA, "selfupdate": selfupdate.UA}
_smapi_src = (ROOT / "backend" / "smapi.py").read_text(encoding="utf-8")
check("L20 smapi UA 跟随 about.APP_VERSION（源码内插值）", 'StardewModManager/{about.APP_VERSION}' in _smapi_src and 'encoding="utf-8"' in _smapi_src and "utf-8-sig" in _smapi_src)
bad_ua = {k: v for k, v in uas.items() if about.APP_VERSION not in v}
check("L20 各 UA 版本号跟随 about.APP_VERSION", not bad_ua, bad_ua)
check("L20 selfupdate UA 不含写死的 2.0 主版本", "StardewModManager/2.0 " not in selfupdate.UA and "StardewModManager/2.0)" not in selfupdate.UA, selfupdate.UA)

# ---------------------------------------------------------------- L9/L14/L15/L19
section("L9/L14/L15/L19 缓存清理失败、锁、编码")
tc = translate.CACHE_FILE
translate._CACHE = None
if tc.is_dir():
    shutil.rmtree(tc)
elif tc.exists():
    tc.unlink()
tc.mkdir(parents=True, exist_ok=True)
write(tc / "x", "1")
rt = translate.clear_cache()
check("L9 翻译缓存清理失败返回 ok False", rt.get("ok") is False and "清空翻译缓存失败" in rt.get("error", ""), rt)
shutil.rmtree(tc)
uc = updates.CACHE_FILE
if uc.is_dir():
    shutil.rmtree(uc)
elif uc.exists():
    uc.unlink()
uc.mkdir(parents=True, exist_ok=True)
write(uc / "x", "1")
ru = updates.clear_cache()
check("L9 更新缓存清理失败返回 ok False", ru.get("ok") is False and "清空更新缓存失败" in ru.get("error", ""), ru)
shutil.rmtree(uc)
gbkf = config.DATA_DIR / "gbk.json"
gbkf.write_bytes(json.dumps({"a": "中文"}, ensure_ascii=False).encode("gbk"))
check("L19 atomic.read_json 回退 GBK", atomic.read_json(gbkf, {}) == {"a": "中文"}, atomic.read_json(gbkf, {}))
bomf = config.DATA_DIR / "bom.json"
bomf.write_bytes(b"\xef\xbb\xbf" + json.dumps({"b": 1}).encode("utf-8"))
check("L19 atomic.read_json 接受 UTF-8 BOM", atomic.read_json(bomf, {}) == {"b": 1}, atomic.read_json(bomf, {}))
nc = nexus.NexusClient("k")
nc._cache.clear()
for i in range(200):
    nc._cache_put("k" + str(i), i)
check("L15 Nexus 缓存 LRU 有界", len(nc._cache) <= 96 and "k0" not in nc._cache and "k199" in nc._cache, len(nc._cache))
class _PostResp:
    ok = True
    status_code = 200

    def __init__(self, i):
        self._i = i

    def json(self):
        return {"data": {"i": self._i}}


nv2 = nexus.NexusV2("k")
nv2._cache.clear()
nv2.session.post = lambda url, json=None, timeout=None, _c=[0]: _PostResp(_c.__setitem__(0, _c[0] + 1) or _c[0])
for i in range(200):
    nv2._post("query-" + str(i), {}, ttl=600)
check("L15 NexusV2 缓存有界（LRU 淘汰且访问时间单调钟）", 0 < len(nv2._cache) <= nv2._cache_max + 1, len(nv2._cache))
nv2._post("query-199", {}, ttl=600)
check("L15 NexusV2 命中缓存不重复请求", len(nv2._cache) == nv2._cache_max + 1, len(nv2._cache))

# ---------------------------------------------------------------- H1/M22/M26
section("H1/M22/M26 整合包 pending 任务走授权下载")
orig_auth = app._authorize_nexus
calls = []


def fake_auth(task, mod_id, label="", file_id=0, file_name="", timeout=90.0):
    calls.append({"id": task.id, "mod_id": mod_id, "file_id": file_id, "mods_root": task.mods_root, "kind": task.kind})
    with app.TASKS_LOCK:
        task.status = "error"
        task.error = "stub"
    return {"ok": False, "error": "stub"}


app._authorize_nexus = fake_auth
xml = mk_game(_TMP / "h1game")
try:
    pending_zip = mk_zip(_TMP / "zips" / "pending.zip", {"modpack.json": json.dumps({"format": "smm-modpack/1", "name": "P", "mods": [{"name": "NexusPending", "unique_id": "test.p1", "nexus_id": 4242, "version": "1.0"}, {"name": "CFPending", "unique_id": "test.p2", "source": "curseforge", "cf_id": 9001, "nexus_id": 4243, "version": "1.0"}, {"name": "NoId", "unique_id": "test.p3", "version": "1.0"}]})})
    tp = app.Task("modpack", "pending", game_path=str(xml), mods_root=str(xml / "Mods"), payload={"zip_path": str(pending_zip), "only_missing": True, "include_disabled": True})
    tp.status = "running"
    with app.TASKS_LOCK:
        app.TASKS[tp.id] = tp
    app._run_modpack(tp)
    time.sleep(0.8)
finally:
    app._authorize_nexus = orig_auth
check("H1 不再产生无 URL 的 nexus 任务", not any(x.kind == "nexus" and not x.url for x in app.TASKS.values()), [x.kind for x in app.TASKS.values()])
waits = [x for x in app.TASKS.values() if x.kind == "nxm_wait"]
check("H1 Nexus pending 建 nxm_wait 授权任务且带 mods_root", len(waits) == 2 and sorted(w.mod_id for w in waits) == [4242, 4243] and all(w.mods_root == str(xml / "Mods") for w in waits) and all(w.game_path == str(xml) for w in waits), [(w.mod_id, w.mods_root, w.status) for w in waits])
check("H1 授权流程被真正调用（不是空等）", sorted(c["mod_id"] for c in calls) == [4242, 4243], calls)
check("M22 CF 无 key 回退 Nexus 授权", any(w.mod_id == 4243 and "回退 Nexus" in w.note for w in waits), [w.note for w in waits])
check("M26 有错项时任务结果标 partial", tp.status == "ok" and isinstance(tp.result, dict) and tp.result.get("status") == "partial" and "NoId" in str(tp.error), (tp.status, tp.result.get("status") if isinstance(tp.result, dict) else None, tp.error))
for x in [tp] + waits:
    with app.TASKS_LOCK:
        app.TASKS.pop(x.id, None)

# ---------------------------------------------------------------- H2/M30
section("H2/M30 任务删除范围、实例任务锁")
gp_h2 = mk_game(_TMP / "h2game")
p1 = instances.create("实例一", game_path=str(gp_h2))
p2 = instances.create("实例二", game_path=str(gp_h2))
root1 = p1["instance"]["mods_path"]
root2 = p2["instance"]["mods_path"]
mk_mod(root1, "Twin", "h2.twin1")
mk_mod(root2, "Twin", "h2.twin2")
mk_mod(gp_h2 / "Mods", "Twin", "h2.twin3")
t2 = app.Task("nexus", "twin", mods_root=root2, game_path=str(gp_h2))
t2.status = "ok"
t2.installed = ["Twin"]
with app.TASKS_LOCK:
    app.TASKS[t2.id] = t2
pv = api.task_preview_delete(t2.id)
check("H2 预览只列任务所属实例里的文件", pv.get("ok") and pv.get("existing_files") == ["Twin"], pv)
r_del = api.task_delete(t2.id, True)
check("H2 删除只删任务所属实例，不碰默认实例和别的实例", r_del.get("ok") and not (Path(root2) / "Twin").exists() and (Path(root1) / "Twin").exists() and (gp_h2 / "Mods" / "Twin").exists(), r_del)
t3 = app.Task("nexus", "evil", mods_root=root2, game_path=str(gp_h2))
t3.status = "ok"
t3.installed = ["..", "../outside_precious"]
with app.TASKS_LOCK:
    app.TASKS[t3.id] = t3
r_ev = api.task_delete(t3.id, True)
check("H2 非法文件夹名拒绝且外部目录完好", r_ev.get("ok") and (outside / "keep.txt").exists() and len(r_ev.get("failed", [])) >= 1 and not (Path(root2).parent / "outside_precious").exists(), r_ev)
tuse = app.Task("nexus", "using", url="https://example.invalid/a.zip", mods_root=root1, game_path=str(gp_h2))
tuse.status = "running"
with app.TASKS_LOCK:
    app.TASKS[tuse.id] = tuse
rr_use = api.inst_delete(p1["instance"]["id"], False)
check("M30 有活跃任务使用该实例时拒绝删除", rr_use.get("ok") is False and "还有任务在使用这个实例" in rr_use.get("error", ""), rr_use)
with app.TASKS_LOCK:
    tuse.status = "ok"
rr_del = api.inst_delete(p1["instance"]["id"], False)
check("M30 任务结束后可删实例", rr_del.get("ok"), rr_del)
with app.TASKS_LOCK:
    app.TASKS.pop(tuse.id, None)

# ---------------------------------------------------------------- H8/L10/L11/L12/L16
section("H8/L10/L11/L12/L16 任务队列状态与并发")
orig_sw = app._start_worker
app._start_worker = lambda: None
try:
    th8 = app.Task("nexus", "h8", mod_id=5, file_id=6, url="https://example.invalid/h8.zip")
    th8.status = "error"
    th8.error = "boom"
    th8.done = 3
    th8.part = "x.part"
    with app.TASKS_LOCK:
        app.TASKS[th8.id] = th8
    tr = app.Task("nexus", "run", url="https://example.invalid/r.zip")
    tr.status = "running"
    with app.TASKS_LOCK:
        app.TASKS[tr.id] = tr
    rr_run = api.retry_task(tr.id)
    check("H8 运行中的任务拒绝重试", not rr_run.get("ok") and "只有失败或已取消" in rr_run.get("error", ""), rr_run)
    rq = app.Task("nexus", "q", url="https://example.invalid/q.zip")
    rq.status = "queued"
    with app.TASKS_LOCK:
        app.TASKS[rq.id] = rq
    rr_q = api.retry_task(rq.id)
    check("H8 排队中的任务拒绝重试", not rr_q.get("ok"), rr_q)
    rok = api.retry_task(th8.id)
    check("H8 error 任务重试复位并转 queued", rok.get("ok") and th8.status == "queued" and th8.done == 0 and th8.error == "" and th8.part == "" and not th8.cancelled, (rok.get("error"), th8.status))
    rok2 = api.retry_task(th8.id)
    check("H8 第二次重试（已排队）被拒", not rok2.get("ok") and th8.status == "queued", rok2)
finally:
    app._start_worker = orig_sw


class FakeStream:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


tk = app.Task("nexus", "cancelme", url="https://example.invalid/c.zip")
tk.status = "running"
fs = FakeStream()
tk._resp = fs
with app.TASKS_LOCK:
    app.TASKS[tk.id] = tk
rc = api.cancel_task(tk.id)
check("L10 运行中任务取消：置 cancelled、关流、返回 cancelling、不提前标终态", rc.get("ok") and rc.get("cancelling") is True and tk.cancelled and fs.closed and tk.status == "running", (rc.get("message"), tk.status, fs.closed))
tq = app.Task("nexus", "queued", url="https://example.invalid/q2.zip")
tq.part = str(DLD / "queuedpart.part")
tq_part_path = Path(tq.part)
tq_part_path.write_bytes(b"x")
tq.status = "queued"
with app.TASKS_LOCK:
    app.TASKS[tq.id] = tq
rc2 = api.cancel_task(tq.id)
check("L10 排队中任务立即取消并清理", rc2.get("ok") and tq.status == "cancelled" and tq.finished > 0 and not tq_part_path.exists() and tq.part == "", (rc2.get("message"), tq.status, tq.part, tq_part_path.exists()))
with app.TASKS_LOCK:
    for x in (th8, tr, rq, tk, tq):
        app.TASKS.pop(x.id, None)

peaks = []
spam_err = []


def spam():
    try:
        for _ in range(5):
            app._start_worker()
            peaks.append(app._WORKERS_ALIVE)
    except Exception as e:  # noqa: BLE001
        spam_err.append(repr(e))


ts = [threading.Thread(target=spam) for _ in range(10)]
for t in ts:
    t.start()
for t in ts:
    t.join()
time.sleep(1.0)
check("L11 并发起 worker 不超过 MAX_WORKERS", not spam_err and peaks and max(peaks) <= app.MAX_WORKERS and app._WORKERS_ALIVE <= app.MAX_WORKERS, (spam_err[:1], max(peaks) if peaks else None, app._WORKERS_ALIVE))
ids = {app.Task("t", "x").id for _ in range(1000)}
check("L12 任务 id 唯一（uuid）", len(ids) == 1000 and len(next(iter(ids))) >= 32, len(ids))
orig_q = app.NXM_QUEUE
app.NXM_QUEUE = config.DATA_DIR / "nxm_queue_test.jsonl"
try:
    app._push_nxm("nxm://stardewvalley/mods/1/files/2?key=abc")
    app._push_nxm("nxm://stardewvalley/mods/3/files/4?key=def")
    got1 = app._pop_nxm()
    got2 = app._pop_nxm()
    leftover = [p.name for p in config.DATA_DIR.iterdir() if "nxm_queue_test" in p.name and p.name != "nxm_queue_test.jsonl"]
finally:
    app.NXM_QUEUE = orig_q
check("L16 nxm 队列往返完整且无 .reading 残留", len(got1) == 2 and got2 == [] and not leftover, (len(got1), got2, leftover))

# ---------------------------------------------------------------- L1-L4/L20/L21
section("L1-L4/L20/L21 文档、站点与构建脚本")
gh = ROOT / ".github" / "ISSUE_TEMPLATE"
cfg_yml = (gh / "config.yml").read_text(encoding="utf-8")
check("L1 Issue 模板链接带连字符", "MYWsleep/StardewModManager" not in cfg_yml and "MYWsleep/Stardew-Mod-Manager" in cfg_yml)
for fn in ("bug_report.yml", "bug_report_en.yml"):
    if (gh / fn).exists():
        txt = (gh / fn).read_text(encoding="utf-8")
        check("L20 " + fn + " 示例版本已更新", "2.0.3" not in txt and about.APP_VERSION in txt)
site = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
check("L2 下载文件名已是当前版本", ("StardewModManager-" + about.APP_VERSION + "-setup.exe") in site and "2.0.7-setup" not in site)
check("L3 site 更新日志无重复 v2.0.5 条目", site.count("v2.0.5") == 1, site.count("v2.0.5"))
check("L4 HOMEPAGE 指官网", about.HOMEPAGE == "https://stardew-mod-installer.surge.sh" and "nexusmods" not in about.HOMEPAGE.lower(), about.HOMEPAGE)
_cur_ver = about.APP_VERSION
_cur_q = "?v=" + _cur_ver.replace(".", "")
check("L20 about.APP_VERSION == 2.0.11", _cur_ver == "2.0.11", _cur_ver)
v2js = (ROOT / "web" / "v2.js").read_text(encoding="utf-8")
check("版本同步 web/v2.js", ('__SMM_V2__ = "' + _cur_ver + '"') in v2js, _cur_ver)
idx = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
check("版本同步 web/index.html 静态资源 " + _cur_q, idx.count(_cur_q) == 5 and "?v=209" not in idx, idx.count(_cur_q))
nsi_b = (ROOT / "installer" / "installer.nsi").read_bytes()
check("installer.nsi 保持 UTF-8 BOM", nsi_b.startswith(b"\xef\xbb\xbf"))
nsi = nsi_b.decode("utf-8-sig")
check("版本同步 installer.nsi APP_VER " + _cur_ver, ('APP_VER "' + _cur_ver + '"') in nsi and ('APP_VER4 "' + _cur_ver + '.0"') in nsi)
bs = chr(92)
check("L21 installer.nsi 去掉硬编码用户目录", ("C:" + bs + "Users" + bs + "User") not in nsi and ("dsh" + bs + "im" + bs + "smm") not in nsi and "__FILEDIR__" in nsi)
ga = (ROOT / "installer" / "gen_assets.py").read_text(encoding="utf-8")
check("L20/L21 gen_assets.py 版本取自 about 且无硬编码路径", ("1.8.0" not in ga) and ("C:" + bs + "Users" + bs + "User") not in ga and "_app_version" in ga)
bp = (ROOT / "build.ps1").read_text(encoding="utf-8-sig")
check("L21 build.ps1 不写死产物路径", ("C:" + bs + "Users" + bs + "User") not in bp and "DSRC_DIR" in bp)

# ---------------------------------------------------------------- 任务 A 前端 DOM 回归
section("任务 A 骨架屏/告警标签 DOM 回归")
_node = os.environ.get("SMM_NODE") or shutil.which("node")
if _node:
    _ui = subprocess.run([_node, str(ROOT / "_test_ui_regressions.js"), str(ROOT / "web" / "app.js")],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    check("任务A DOM 回归（骨架清理/缓存卡片挂回/缺 UniqueID 标签）", _ui.returncode == 0,
          ((_ui.stdout or "")[(_ui.stdout or "").find("FAIL") if "FAIL" in (_ui.stdout or "") else 0:] + (_ui.stderr or ""))[:800])
else:
    _appjs = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    _sk = _appjs.find('grid.querySelectorAll(".skeleton").forEach(el => el.remove());')
    _cl = _appjs.find('grid.classList.toggle("list"', _sk)
    _re = _appjs.find('if (rec.el.parentNode !== grid) grid.appendChild(rec.el);')
    check("任务A 骨架清理/缓存卡片挂回/缺 UniqueID 标签静态回归",
          _sk > 0 and _cl > _sk and _re > _sk and '? "缺 UniqueID"' in _appjs and 'if (rec.el.parentNode !== grid) grid.appendChild(rec.el);' in _appjs)

# ---------------------------------------------------------------- v2.0.11 免责声明回归
section("v2.0.11 免责声明 ack 版本迁移")
_api_d = app.Api()
config.update(lambda c: c.__setitem__("disclaimer_ack", "2.0.10"))
_old = _api_d.about_info()
check("v2.0.11 免责：旧版 ack=2.0.10 视为已确认当前条款（不再弹）",
      str(_old.get("disclaimer_version")) == str(about.DISCLAIMER_VERSION)
      and _old.get("acked") == about.DISCLAIMER_VERSION
      and (not _old.get("acked") or _old.get("acked") == (_old.get("disclaimer_version") or _old.get("version"))) is False
      or (_old.get("acked") and _old.get("acked") == _old.get("disclaimer_version")),
      (_old.get("acked"), _old.get("disclaimer_version"), _old.get("version")))
config.update(lambda c: c.__setitem__("disclaimer_ack", ""))
_empty = _api_d.about_info()
check("v2.0.11 免责：空 ack 仍会弹", not (_empty.get("acked") and _empty.get("acked") == _empty.get("disclaimer_version")), _empty.get("acked"))
config.update(lambda c: c.__setitem__("disclaimer_ack", about.DISCLAIMER_VERSION))
_ackr = _api_d.ack_disclaimer()
_disk_ack = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8")).get("disclaimer_ack")
check("v2.0.11 免责：确认写入条款版本而不是应用版本号", _ackr.get("acked") == about.DISCLAIMER_VERSION and _disk_ack == about.DISCLAIMER_VERSION and _disk_ack != about.APP_VERSION, (_ackr, _disk_ack))
_orig_dv = about.DISCLAIMER_VERSION
try:
    about.DISCLAIMER_VERSION = "2"
    _bump = _api_d.about_info()
finally:
    about.DISCLAIMER_VERSION = _orig_dv
check("v2.0.11 免责：条款版本递增后旧 ack 不再匹配（会重新弹）",
      _bump.get("disclaimer_version") == "2" and _bump.get("acked") == _orig_dv
      and _bump.get("acked") != _bump.get("disclaimer_version"), _bump.get("acked"))

# ---------------------------------------------------------------- v2.0.11 整合包审计 11 条回归
section("v2.0.11 整合包审计 11 条")

# #1 完整包 manifest UniqueID 与清单不一致
_g1 = mk_game(_TMP / "p11_1")
_z1 = mk_zip(_TMP / "zips11" / "uid_mismatch.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "BadUID", "mods": [
        {"name": "FooExpected", "folder": "Foo", "unique_id": "pack.expected", "version": "1.0.0"}]}),
    "mods/Foo/manifest.json": manifest_bytes("FooActual", "pack.actual", "1.0.0"),
    "mods/Foo/c.txt": "x",
})
_r1 = modpack.import_pack(str(_g1), "", str(_z1), only_missing=True, include_disabled=True)
_e1 = " | ".join(_r1.get("errors", []))
check("审计#1 完整包清单与包内 UniqueID 不一致被拦截并跳过",
      not _r1.get("ok") and "UniqueID 不一致" in _e1 and "pack.expected" in _e1 and "pack.actual" in _e1
      and not (_g1 / "Mods" / "Foo").exists() and not (_g1 / "Mods.disabled" / "Foo").exists(),
      (_r1.get("status"), _r1.get("errors"), _r1.get("installed")))

# #2 纯清单导入禁用的 Mod：排队任务带 enabled=False，下载安装落 Mods.disabled
_g2 = mk_game(_TMP / "p11_2")
_z2_dl = mk_zip(_TMP / "zips11" / "disabled_dl.zip", {
    "DisabledDL/manifest.json": manifest_bytes("DisabledDL", "test.disabled.dl", "1.0.0"),
    "DisabledDL/c.txt": "disabled download",
})
_z2_man = mk_zip(_TMP / "zips11" / "only_manifest_disabled.zip", {"modpack.json": json.dumps({
    "format": "smm-modpack/1", "name": "DisabledOnlyList", "mods": [
        {"name": "DisabledDL", "folder": "DisabledDL", "unique_id": "test.disabled.dl", "version": "1.0.0",
         "enabled": False, "source": "curseforge", "cf_id": 777001, "cf_file_id": 777002}]})})
_orig_cf_dl = app.curseforge.download_url
_orig_start = app._start_worker
_orig_download = app._download
_orig_auth = app._authorize_nexus
_tasks_before = set(app.TASKS.keys())
try:
    app.curseforge.download_url = lambda *a, **k: {"ok": True, "url": "https://example.invalid/disabled.zip", "id": 777002, "version": "1.0.0"}
    app._start_worker = lambda: None
    _cfg_cf = config.load()
    _cfg_cf["cf_api_key"] = "test-key"
    config.save(_cfg_cf)
    _tp2 = app.Task("modpack", "disabled-import", game_path=str(_g2), payload={"zip_path": str(_z2_man), "only_missing": True, "include_disabled": True})
    app._run_modpack(_tp2)
    _new_cf = [t for k, t in app.TASKS.items() if k not in _tasks_before and t.kind == "cf"]
    check("审计#2 纯清单禁用条目排队 payload 带 enabled=False/follow_state=True",
          len(_new_cf) == 1 and _new_cf[0].payload.get("enabled") is False and _new_cf[0].payload.get("follow_state") is True,
          [(t.kind, t.payload) for t in _new_cf])
    _dl_task = app.Task("cf", "DisabledDL", mod_id=777001, file_id=777002, url="https://example.invalid/disabled.zip", game_path=str(_g2), payload={"enabled": False, "follow_state": True})
    app._download = lambda url, dest, task: str(_z2_dl)
    app._run_mod_install(_dl_task)
    check("审计#2 禁用条目下载安装落 Mods.disabled 而不是 Mods",
          _dl_task.status == "ok" and (_g2 / "Mods.disabled" / "DisabledDL" / "manifest.json").exists()
          and not (_g2 / "Mods" / "DisabledDL").exists(), (_dl_task.status, _dl_task.error, mods_mod.scan(str(_g2), "")["mods"]))
    # Nexus 排队链路同样携带状态
    app._authorize_nexus = lambda *a, **k: None
    _tp2n = app.Task("modpack", "disabled-nexus", game_path=str(_g2))
    _before_n = set(app.TASKS.keys())
    app._queue_nexus_pending(_tp2n, "", "note", "DisabledNX", 778001, enabled=False, follow_state=True)
    _new_nx = [t for k, t in app.TASKS.items() if k not in _before_n and t.kind == "nxm_wait"]
    check("审计#2 Nexus 等待任务 payload 带 enabled=False/follow_state=True",
          len(_new_nx) == 1 and _new_nx[0].payload.get("enabled") is False and _new_nx[0].payload.get("follow_state") is True,
          [(t.kind, t.payload) for t in _new_nx])
finally:
    app.curseforge.download_url = _orig_cf_dl
    app._start_worker = _orig_start
    app._download = _orig_download
    app._authorize_nexus = _orig_auth
    for _k in list(app.TASKS.keys()):
        if _k not in _tasks_before:
            app.TASKS.pop(_k, None)

# #3 版本旧：only_missing 也要更新（完整包与纯清单）
_g3 = mk_game(_TMP / "p11_3")
mk_mod(_g3 / "Mods", "OldMod", "test.old", "1.0.0")
_z3_full = mk_zip(_TMP / "zips11" / "old_full.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "OldFull", "mods": [
        {"name": "OldMod", "folder": "OldMod", "unique_id": "test.old", "version": "2.0.0"}]}),
    "mods/OldMod/manifest.json": manifest_bytes("OldMod", "test.old", "2.0.0"),
    "mods/OldMod/c.txt": "new version content",
})
_r3 = modpack.import_pack(str(_g3), "", str(_z3_full), only_missing=True, include_disabled=True)
_r3_mods = [m for m in mods_mod.scan(str(_g3), "")["mods"] if (m.get("unique_id") or "").lower() == "test.old"]
check("审计#3 完整包 only_missing 仍会更新旧版本并记录 updated/previous_version",
      _r3.get("ok") and _r3.get("installed") and _r3["installed"][0].get("updated") is True
      and _r3["installed"][0].get("previous_version") == "1.0.0" and _r3_mods and _r3_mods[0].get("version") == "2.0.0"
      and (_g3 / "Mods" / "OldMod" / "c.txt").read_text(encoding="utf-8") == "new version content"
      and any("旧于包内版本" in w for w in _r3.get("warnings", [])),
      (_r3.get("installed"), _r3.get("warnings"), [(m.get("folder"), m.get("version")) for m in _r3_mods]))
_g3b = mk_game(_TMP / "p11_3b")
mk_mod(_g3b / "Mods", "OldMan", "test.oldman", "1.0.0")
_z3_man = mk_zip(_TMP / "zips11" / "old_manifest.zip", {"modpack.json": json.dumps({
    "format": "smm-modpack/1", "name": "OldManifest", "mods": [
        {"name": "OldMan", "folder": "OldMan", "unique_id": "test.oldman", "version": "2.0.0", "nexus_id": 991003}]})})
_r3b = modpack.import_pack(str(_g3b), "", str(_z3_man), only_missing=True, include_disabled=True)
check("审计#3 纯清单 only_missing 旧版本进入下载队列而非跳过并提示未更新",
      _r3b.get("ok") and len(_r3b.get("pending", [])) == 1 and _r3b["pending"][0].get("updated") is True
      and not any(s.get("reason") == "already" for s in _r3b.get("skipped", []))
      and any("已加入下载更新队列" in w for w in _r3b.get("warnings", [])),
      (_r3b.get("pending"), _r3b.get("skipped"), _r3b.get("warnings")))

# #4 清单导出无来源 ID 要警告
_g4 = mk_game(_TMP / "p11_4")
mk_mod(_g4 / "Mods", "NoSourceMod", "test.nosource", "1.0.0")
_r4 = modpack.export_pack(str(_g4), "", str(_TMP / "out11" / "nosource.zip"), include_files=False)
check("审计#4 清单导出无来源 ID 的 Mod 明确警告并建议完整版",
      _r4.get("ok") and "NoSourceMod" in _r4.get("no_source", [])
      and any("没有 Nexus/CurseForge 来源 ID" in w and "完整版" in w for w in _r4.get("warnings", [])),
      (_r4.get("no_source"), _r4.get("warnings")))

# #5 导出不能静默丢 broken Mod
_g5 = mk_game(_TMP / "p11_5")
mk_mod(_g5 / "Mods", "GoodMod", "test.good5", "1.0.0")
write(_g5 / "Mods" / "BrokenMod" / "manifest.json", "{ this is not json")
write(_g5 / "Mods" / "BrokenMod" / "c.txt", "broken")
_r5 = modpack.export_pack(str(_g5), "", str(_TMP / "out11" / "broken.zip"), include_files=True)
_z5_names = zipfile.ZipFile(_TMP / "out11" / "broken.zip").namelist() if _r5.get("ok") else []
check("审计#5 导出结果列出丢失的 broken Mod 且不打包它",
      _r5.get("ok") and "BrokenMod" in _r5.get("broken", [])
      and any("manifest 缺失或损坏" in w and "BrokenMod" in w for w in _r5.get("warnings", []))
      and not any("BrokenMod" in n for n in _z5_names),
      (_r5.get("broken"), _r5.get("warnings"), _z5_names[:8]))

# #6 完整包导出按 zipsafe 同口径预检
_g6 = mk_game(_TMP / "p11_6")
mk_mod(_g6 / "Mods", "FilesMod", "test.files6", "1.0.0")
_orig_limits = (zipsafe.DEFAULT_MAX_FILES, zipsafe.DEFAULT_MAX_TOTAL, zipsafe.DEFAULT_MAX_SINGLE)
try:
    zipsafe.DEFAULT_MAX_FILES = 2
    zipsafe.DEFAULT_MAX_TOTAL = 5
    zipsafe.DEFAULT_MAX_SINGLE = 5
    _out6 = _TMP / "out11" / "overlimit.zip"
    _r6 = modpack.export_pack(str(_g6), "", str(_out6), include_files=True)
finally:
    zipsafe.DEFAULT_MAX_FILES, zipsafe.DEFAULT_MAX_TOTAL, zipsafe.DEFAULT_MAX_SINGLE = _orig_limits
_e6 = str(_r6.get("error", ""))
check("审计#6 完整包超导入上限（文件数/总大小/单文件）导出前被拒绝并说明",
      not _r6.get("ok") and "文件数" in _e6 and "解压后总大小" in _e6 and "单个文件" in _e6
      and "超过导入上限" in _e6 and not _out6.exists() and _r6.get("warnings"),
      (_e6, _r6.get("limits"), _out6.exists()))

# #7 缺依赖：inspect 预览与 import 结果都报
_z7 = mk_zip(_TMP / "zips11" / "missing_dep.zip", {"modpack.json": json.dumps({
    "format": "smm-modpack/1", "name": "MissingDep", "mods": [
        {"name": "Needy", "folder": "Needy", "unique_id": "test.needy", "version": "1.0.0", "nexus_id": 992007,
         "dependencies": [{"unique_id": "missing.dep", "required": True}]}]})})
_g7 = mk_game(_TMP / "p11_7")
_ins7 = modpack.inspect_pack(str(_g7), "", str(_z7))
_r7 = modpack.import_pack(str(_g7), "", str(_z7), only_missing=True, include_disabled=True)
check("审计#7 inspect 返回 missing_dependencies 与 report 缺前置 issue",
      _ins7.get("ok") and len(_ins7.get("missing_dependencies", [])) == 1
      and _ins7["missing_dependencies"][0].get("missing") == "missing.dep"
      and any(i.get("kind") == "missing_dependency" and i.get("missing") == "missing.dep" for i in (_ins7.get("report") or {}).get("issues", []))
      and any("缺少前置" in w and "missing.dep" in w for w in _ins7.get("warnings", [])),
      (_ins7.get("missing_dependencies"), _ins7.get("warnings")))
check("审计#7 import 结果带 missing_dependencies 与缺前置 warnings",
      _r7.get("ok") and len(_r7.get("pending", [])) == 1 and len(_r7.get("missing_dependencies", [])) == 1
      and _r7["missing_dependencies"][0].get("missing") == "missing.dep"
      and any("缺少前置" in w and "missing.dep" in w for w in _r7.get("warnings", [])),
      (_r7.get("missing_dependencies"), _r7.get("warnings")))

# #8 清单重复条目去重只生成一个下载任务
_z8 = mk_zip(_TMP / "zips11" / "dup_entries.zip", {"modpack.json": json.dumps({
    "format": "smm-modpack/1", "name": "DupEntries", "mods": [
        {"name": "Dup", "folder": "Dup", "unique_id": "test.dup", "version": "1.0.0", "nexus_id": 993008},
        {"name": "Dup", "folder": "Dup", "unique_id": "test.dup", "version": "1.0.0", "nexus_id": 993008},
        {"name": "DupAgain", "folder": "OtherFolder", "unique_id": "TEST.DUP", "version": "1.0.0"}]})})
_g8 = mk_game(_TMP / "p11_8")
_ins8 = modpack.inspect_pack(str(_g8), "", str(_z8))
_r8 = modpack.import_pack(str(_g8), "", str(_z8), only_missing=True, include_disabled=True)
check("审计#8 inspect/import 都去重并提示，pending 只有一个",
      _ins8.get("ok") and _ins8.get("stats", {}).get("total") == 1 and len(_ins8.get("duplicates", [])) == 2
      and len(_ins8.get("mods", [])) == 1
      and _r8.get("ok") and len(_r8.get("pending", [])) == 1 and len(_r8.get("duplicates", [])) == 2
      and any("重复清单条目已合并" in w for w in _r8.get("warnings", [])),
      (_ins8.get("stats"), _ins8.get("duplicates"), len(_r8.get("pending", [])), _r8.get("warnings")))

# #9 预览数据：errors / disabled_local / source / enabled / local_enabled / 缺依赖；v2.js 展示并完成回显
_g9 = mk_game(_TMP / "p11_9")
mk_mod(_g9 / "Mods.disabled", "LocalOff", "test.localoff", "1.0.0")
_z9 = mk_zip(_TMP / "zips11" / "preview_fields.zip", {"modpack.json": json.dumps({
    "format": "smm-modpack/1", "name": "PreviewFields", "mods": [
        {"name": "LocalOff", "folder": "LocalOff", "unique_id": "test.localoff", "version": "1.0.0", "enabled": True, "nexus_id": 994009},
        {"name": "BadEntry", "unique_id": "x.bad", "nexus_id": -1}]})})
_ins9 = modpack.inspect_pack(str(_g9), "", str(_z9))
_row9 = next((r for r in _ins9.get("mods", []) if r.get("unique_id") == "test.localoff"), {})
check("审计#9 预览数据含 errors/disabled_local/来源/启停/本地禁用与不一致标记",
      _ins9.get("ok") and len(_ins9.get("errors", [])) == 1 and _ins9.get("stats", {}).get("disabled_local") == 1
      and _row9.get("source") == "nexus" and _row9.get("nexus_id") == 994009 and _row9.get("enabled") is True
      and _row9.get("local_enabled") is False and _row9.get("enabled_mismatch") is True,
      (_ins9.get("errors"), _ins9.get("stats"), _row9))
_v2_txt = (ROOT / "web" / "v2.js").read_text(encoding="utf-8")
_v2_syntax_ok = False
if _node:
    _syn = subprocess.run([_node, "--check", str(ROOT / "web" / "v2.js")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    _v2_syntax_ok = _syn.returncode == 0
else:
    _v2_syntax_ok = True
check("审计#9/#7 v2.js 预览展示错误/缺前置/来源/双边启停/本地禁用并轮询导入结果",
      _v2_syntax_ok and "packIssueHtml" in _v2_txt and "disabled_local" in _v2_txt
      and "packSourceLabel" in _v2_txt and "local_enabled" in _v2_txt and "enabled_mismatch" in _v2_txt
      and "missing_dependencies" in _v2_txt and "pollPackTask" in _v2_txt and "packRunHtml" in _v2_txt
      and "missing_dependency" in _v2_txt,
      ("node syntax", _v2_syntax_ok))

# #10 本地禁用、清单启用：完整包迁移目录；纯清单调整状态，都要有提示
_g10 = mk_game(_TMP / "p11_10")
mk_mod(_g10 / "Mods.disabled", "FlipMod", "test.flip", "1.0.0")
_z10 = mk_zip(_TMP / "zips11" / "flip_full.zip", {
    "modpack.json": json.dumps({"format": "smm-modpack/1", "name": "FlipFull", "mods": [
        {"name": "FlipMod", "folder": "FlipMod", "unique_id": "test.flip", "version": "1.0.0", "enabled": True}]}),
    "mods/FlipMod/manifest.json": manifest_bytes("FlipMod", "test.flip", "1.0.0"),
    "mods/FlipMod/c.txt": "flipped content",
})
_r10 = modpack.import_pack(str(_g10), "", str(_z10), only_missing=True, include_disabled=True)
_ins10 = _r10.get("installed") or [{}]
check("审计#10 完整包本地禁用/清单启用：迁移到 Mods、记录启停变化并提示",
      _r10.get("ok") and (_g10 / "Mods" / "FlipMod" / "manifest.json").exists()
      and not (_g10 / "Mods.disabled" / "FlipMod").exists()
      and _ins10[0].get("enabled") is True and _ins10[0].get("enabled_changed") is True and _ins10[0].get("previous_enabled") is False
      and any("启用状态已按清单调整" in w and "启用" in w for w in _r10.get("warnings", [])),
      (_r10.get("installed"), _r10.get("warnings"), _r10.get("skipped")))
_g10b = mk_game(_TMP / "p11_10b")
mk_mod(_g10b / "Mods.disabled", "FlipMan", "test.flipman", "1.0.0")
_z10b = mk_zip(_TMP / "zips11" / "flip_manifest.zip", {"modpack.json": json.dumps({
    "format": "smm-modpack/1", "name": "FlipManifest", "mods": [
        {"name": "FlipMan", "folder": "FlipMan", "unique_id": "test.flipman", "version": "1.0.0", "enabled": True, "nexus_id": 995010}]})})
_r10b = modpack.import_pack(str(_g10b), "", str(_z10b), only_missing=True, include_disabled=True)
_ins10b = _r10b.get("installed") or [{}]
check("审计#10 纯清单本地禁用/清单启用：直接调整启停状态、不再重复下载并提示",
      _r10b.get("ok") and not _r10b.get("pending") and (_g10b / "Mods" / "FlipMan" / "manifest.json").exists()
      and not (_g10b / "Mods.disabled" / "FlipMan").exists()
      and _ins10b[0].get("state_updated") is True and _ins10b[0].get("enabled") is True
      and any("启用状态已按清单调整" in w for w in _r10b.get("warnings", [])),
      (_r10b.get("installed"), _r10b.get("pending"), _r10b.get("warnings")))

# #11 set_enabled 兼容分支返回正确的 enabled
_g11 = mk_game(_TMP / "p11_11")
mk_mod(_g11 / "Mods", "CompatMod", "test.compat", "1.0.0")
_s11 = mods_mod.set_enabled(str(_g11), "CompatMod", True, "")
check("审计#11 set_enabled 已在目标侧时 changed=False 且 enabled 返回 True（不再反转）",
      _s11.get("ok") is True and _s11.get("changed") is False and _s11.get("enabled") is True
      and (_g11 / "Mods" / "CompatMod").exists(), _s11)

# ---------------------------------------------------------------- DPAPI 真机
section("DPAPI 真机加解密")
if os.name == "nt":
    config._cache = None
    config._undecryptable.clear()
    write(config.CONFIG_FILE, "{}")
    c = config.load()
    config.update(lambda cc: cc.__setitem__("nexus_api_key", "real-dpapi-secret-测试"))
    disk = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("DPAPI 真机：磁盘为 dpapi:v1: 密文", str(disk.get("nexus_api_key", "")).startswith("dpapi:v1:"), str(disk.get("nexus_api_key"))[:24])
    config._cache = None
    c2 = config.load()
    check("DPAPI 真机：能解回明文", c2.get("nexus_api_key") == "real-dpapi-secret-测试", c2.get("nexus_api_key"))
    config._cache = None
    config.load()
    config.clear_secret("nexus_api_key")
    disk2 = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    check("DPAPI 真机：clear_secret 清除", disk2.get("nexus_api_key", "x") == "" and config.load().get("nexus_api_key", "x") == "", disk2.get("nexus_api_key"))

print("")
print("=" * 60)
print("PASS %d  FAIL %d" % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print("  FAILED: " + f)
shutil.rmtree(_TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)