"""优化批回归测试：克隆默认实例、整合包 CF 来源、配置缓存/密钥、
体检缓存、下载断点续传。

用法：python _test_optimize.py（纯标准库 + requests，Windows/Linux 都能跑）
退出码 0 = 全过。DPAPI 真机加解密不在这里测（Linux 无 DPAPI），
这里用假的 _protect/_unprotect 验证迁移与保留密文的逻辑。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="smm_opt_test_"))
os.environ["APPDATA"] = str(_TMP / "appdata")

from backend import analysis, config, download as dl, instances, modpack  # noqa: E402
from backend import mods as mods_mod  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, extra: object = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(("  ok   " if cond else "  FAIL ") + name
          + (("  <- " + str(extra)) if extra and not cond else ""))


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def mk_mod(base: Path, folder: str, uid: str, **extra) -> Path:
    d = base / folder
    manifest = {"Name": folder, "Version": "1.0.0", "UniqueID": uid, **extra}
    write(d / "manifest.json", json.dumps(manifest))
    write(d / "content.txt", folder)
    return d


def mk_game(base: Path) -> Path:
    g = base / "game"
    g.mkdir(parents=True, exist_ok=True)
    (g / "Stardew Valley.exe").write_bytes(b"MZ")
    (g / "StardewModdingAPI.exe").write_bytes(b"MZ")
    return g


# --------------------------- 假下载 session ---------------------------
class FakeResp:
    def __init__(self, status: int, body: bytes, headers: dict | None = None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.url = "https://example.invalid/file.zip"

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def iter_content(self, _n: int):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    """按脚本依次返回响应，并记录请求头。"""

    def __init__(self, responses: list[FakeResp]):
        self.responses = list(responses)
        self.requests: list[dict] = []

    def get(self, url, headers=None, stream=True, timeout=None, allow_redirects=True):
        self.requests.append(dict(headers or {}))
        return self.responses.pop(0)


def main() -> int:
    tmp = _TMP
    try:
        g = mk_game(tmp)
        mk_mod(g / "Mods", "CFMod", "Test.CFMod")
        mk_mod(g / "Mods", "NexusMod", "Test.NexusMod",
               UpdateKeys=["Nexus:4242"])
        mk_mod(g / "Mods", "CFKeyMod", "Test.CFKeyMod",
               UpdateKeys=["CurseForge:777"])

        print("[1] 克隆默认实例")
        r = instances.create("克隆体", clone_from="default", game_path=str(g))
        check("克隆默认实例成功", r.get("ok"), r)
        check("克隆了 3 个 mod", r.get("cloned") == 3, r)
        cloned_root = Path((r.get("instance") or {}).get("mods_path") or "")
        check("克隆目录里有文件", (cloned_root / "CFMod" / "manifest.json").exists())
        r2 = instances.create("没路径克隆", clone_from="default")
        check("无游戏路径克隆报错", not r2.get("ok"), r2)
        leftovers = [p for p in instances.INSTANCES_DIR.iterdir()
                     if p.is_dir() and p.name not in (cloned_root.parent.name, ".trash")]
        check("失败克隆不留空目录", not leftovers, leftovers)
        r3 = instances.duplicate("default", "副本体", game_path=str(g))
        check("duplicate 默认实例成功", r3.get("ok") and r3.get("cloned") == 3, r3)

        print("[2] 来源登记 + 整合包 CF 字段")
        mods_mod.record_source("Test.CFMod", source="curseforge",
                               cf_id=12345, cf_file_id=678)
        scan = mods_mod.scan(str(g))
        by_uid = {m["unique_id"]: m for m in scan["mods"]}
        check("登记表带出 cf_id", by_uid["Test.CFMod"].get("cf_id") == 12345, by_uid["Test.CFMod"])
        check("登记表带出 source", by_uid["Test.CFMod"].get("source") == "curseforge")
        check("UpdateKeys 解析 cf_id", by_uid["Test.CFKeyMod"].get("cf_id") == 777)
        check("nexus 来源识别", by_uid["Test.NexusMod"].get("source") == "nexus")

        pack = tmp / "cf.smmpack"
        e = modpack.export_pack(str(g), "", str(pack), name="CF包")
        check("导出成功", e.get("ok"), e)
        info = modpack.read_pack(str(pack))
        entries = {m["unique_id"]: m for m in info["mods"]}
        check("清单带 cf_id/cf_file_id",
              entries["Test.CFMod"].get("cf_id") == 12345
              and entries["Test.CFMod"].get("cf_file_id") == 678, entries["Test.CFMod"])
        check("清单带 source", entries["Test.CFMod"].get("source") == "curseforge")

        g2 = mk_game(tmp / "second")
        ins = modpack.inspect_pack(str(g2), "", str(pack))
        row = next(m for m in ins["mods"] if m["unique_id"] == "Test.CFMod")
        check("inspect 带出 cf 字段", row.get("cf_id") == 12345 and row.get("source") == "curseforge", row)
        imp = modpack.import_pack(str(g2), "", str(pack), only_missing=True)
        pend = {p["unique_id"]: p for p in imp.get("pending") or []}
        check("CF mod 进 pending 且 source=curseforge",
              pend.get("Test.CFMod", {}).get("source") == "curseforge", pend)
        check("Nexus mod 进 pending 且 source=nexus",
              pend.get("Test.NexusMod", {}).get("source") == "nexus", pend)
        check("无 ID 的 mod 不误报 pending", "Test.CFKeyMod" in pend, pend)

        print("[3] 旧格式整合包向后兼容")
        old_pack = tmp / "old.smmpack"
        with zipfile.ZipFile(old_pack, "w") as zf:
            zf.writestr("modpack.json", json.dumps({
                "format": "smm-modpack/1", "name": "旧包", "full": False,
                "mods": [{"unique_id": "Old.Mod", "name": "Old", "version": "1.0",
                          "folder": "Old", "nexus_id": 999, "enabled": True}],
            }))
        imp_old = modpack.import_pack(str(g2), "", str(old_pack), only_missing=True)
        check("旧包 pending 走 nexus",
              (imp_old.get("pending") or [{}])[0].get("source") == "nexus", imp_old)

        print("[4] config 缓存与密钥")
        config.save({**config.load(), "theme": "light", "nexus_api_key": "plain-key"})
        c1 = config.load()
        c1["theme"] = "dark"
        c1["window"]["width"] = 1
        c2 = config.load()
        check("load 返回拷贝不污染缓存",
              c2["theme"] == "light" and c2["window"]["width"] != 1, c2)
        raw = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
        if sys.platform == "win32":
            check("Windows 落盘是密文", str(raw.get("nexus_api_key", "")).startswith("dpapi:v1:"), raw)
            check("Windows 读回明文", c2.get("nexus_api_key") == "plain-key")
        else:
            check("非 Windows 明文回退", raw.get("nexus_api_key") == "plain-key", raw)

        # 用假加解密验证迁移/保留逻辑（平台无关）
        orig_protect, orig_unprotect = config._protect, config._unprotect
        orig_platform = sys.platform
        try:
            config._protect = lambda s: ("dpapi:v1:FAKE:" + s) if s else s
            config._unprotect = lambda s: s[len("dpapi:v1:FAKE:"):] \
                if s.startswith("dpapi:v1:FAKE:") else None
            sys.platform = "win32"  # type: ignore[misc]
            config._cache = None
            write(config.CONFIG_FILE, json.dumps(
                {"nexus_api_key": "legacy-plain", "theme": "dark"}))
            migrated = config.load()
            raw2 = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
            check("旧明文自动迁移为密文",
                  raw2.get("nexus_api_key") == "dpapi:v1:FAKE:legacy-plain", raw2)
            check("迁移后读回明文", migrated.get("nexus_api_key") == "legacy-plain")

            # 解不开的密文：回退为空，保存不覆盖
            # （形状合法的 DPAPI blob：dwVersion=1 + provider GUID + 填充；否则会被当成
            #   恰好以 dpapi:v1: 开头的旧明文 Key 迁移加密——L22）
            fake_cipher = "dpapi:v1:" + base64.b64encode(
                bytes([1, 0, 0, 0]) + bytes.fromhex("d08c9ddf0115d1118c7a00c04fc297eb") + b"\x00" * 140
            ).decode("ascii")
            config._cache = None
            write(config.CONFIG_FILE, json.dumps(
                {"nexus_api_key": fake_cipher, "theme": "dark"}))
            broken = config.load()
            check("解不开回退为空不崩", broken.get("nexus_api_key") == "", broken)
            broken["theme"] = "light"
            config.save(broken)
            raw3 = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
            check("保存保留原密文不覆盖",
                  raw3.get("nexus_api_key") == fake_cipher, raw3)
            check("其它字段正常保存", raw3.get("theme") == "light", raw3)
        finally:
            config._protect, config._unprotect = orig_protect, orig_unprotect
            sys.platform = orig_platform  # type: ignore[misc]
            config._cache = None
            config._undecryptable.clear()

        print("[5] 体检文件清单缓存")
        analysis.clear_file_map_cache()
        mod_dir = mk_mod(tmp / "health", "HMod", "Test.HMod")
        write(mod_dir / "assets" / "a.png", "x")
        mod = {"path": str(mod_dir), "folder": "HMod", "size_bytes": 100}
        files1, _ = analysis._mod_file_map(mod)
        check("首次扫描有文件", "assets/a.png" in files1, files1)
        # M27：嵌套目录里新增文件（mod dict 的 size_bytes 不变）也必须失效重扫
        write(mod_dir / "assets" / "b.png", "y")
        files2, _ = analysis._mod_file_map(mod)
        check("嵌套新增文件失效重扫", "assets/b.png" in files2, files2)
        # 什么都没变：命中缓存（内容一致、返回副本不污染缓存）
        files2b, _ = analysis._mod_file_map(mod)
        check("无变化命中缓存返回一致", files2b == files2, files2b)
        files2b.add("poison")
        files2c, _ = analysis._mod_file_map(mod)
        check("返回副本不污染缓存", "poison" not in files2c, files2c)
        # 嵌套文件大小变化（同名）也要失效；只看目录 mtime 是发现不了的
        write(mod_dir / "assets" / "a.png", "longer-content")
        files2d, _ = analysis._mod_file_map(mod)
        check("嵌套文件变更失效重扫", "assets/a.png" in files2d and len(files2d) == len(files2),
              files2d)
        # size 变了（scan 重扫后 size_bytes 会变）→ 失效重扫
        mod2 = dict(mod, size_bytes=101)
        files3, _ = analysis._mod_file_map(mod2)
        check("签名变化失效重扫", "assets/b.png" in files3, files3)
        check("缓存有界", len(analysis._FILE_MAP_CACHE) <= analysis._FILE_MAP_MAX)

        print("[6] 下载断点续传")
        dest = tmp / "dl" / "mod.zip"
        body = b"0123456789"
        # 第一次：只下到一半就断（流提前结束）
        s1 = FakeSession([FakeResp(200, body[:4], {"Content-Length": "10",
                                                   "ETag": '"v1"'})])
        try:
            dl.download("https://x/mod.zip", dest, session=s1)
            check("不完整下载抛错", False)
        except RuntimeError:
            check("不完整下载抛错", True)
        check(".part 保留待续", dl.part_path(dest).exists()
              and dl.part_path(dest).stat().st_size == 4)
        # 第二次：206 续传
        s2 = FakeSession([FakeResp(206, body[4:], {
            "Content-Range": "bytes 4-9/10", "ETag": '"v1"'})])
        out = dl.download("https://x/mod.zip", dest, session=s2)
        check("续传发了 Range 头", s2.requests[0].get("Range") == "bytes=4-", s2.requests)
        check("续传带 If-Range", s2.requests[0].get("If-Range") == '"v1"', s2.requests)
        check("续传拼完整", out.read_bytes() == body)
        check("成功后 .part/元数据清理",
              not dl.part_path(dest).exists() and not dl.meta_path(dest).exists())

        # 服务器不支持 Range 回 200：从头下
        dest2 = tmp / "dl" / "mod2.zip"
        dl.part_path(dest2).parent.mkdir(parents=True, exist_ok=True)
        dl.part_path(dest2).write_bytes(b"junk")
        dl._write_meta(dest2, {"url": "https://x/mod2.zip", "total": 10})
        s3 = FakeSession([FakeResp(200, body, {"Content-Length": "10"})])
        out2 = dl.download("https://x/mod2.zip", dest2, session=s3)
        check("200 时从头下不拼旧数据", out2.read_bytes() == body)

        # 416 且大小正好：响应带 Content-Range: bytes */10 才视为已下完（M4）
        dest3 = tmp / "dl" / "mod3.zip"
        dl.part_path(dest3).write_bytes(body)
        dl._write_meta(dest3, {"v": dl._META_VERSION, "url": dl.url_identity("https://x/mod3.zip"),
                               "total": 10, "etag": '"v1"', "last_modified": "", "have": 0})
        s4 = FakeSession([FakeResp(416, b"", {"Content-Range": "bytes */10"})])
        out3 = dl.download("https://x/mod3.zip", dest3, session=s4)
        check("416 且完整直接换入", out3.read_bytes() == body)
        # 416 但没有 Content-Range：不轻信旧 meta，丢弃残留后无 Range 重发一次
        dest3b = tmp / "dl" / "mod3b.zip"
        dl.part_path(dest3b).write_bytes(body)
        dl._write_meta(dest3b, {"v": dl._META_VERSION, "url": dl.url_identity("https://x/mod3b.zip"),
                                "total": 10, "etag": '"v1"', "last_modified": "", "have": 0})
        s4b = FakeSession([FakeResp(416, b"", {}), FakeResp(200, body, {"Content-Length": "10"})])
        out3b = dl.download("https://x/mod3b.zip", dest3b, session=s4b)
        check("416 无 Content-Range 丢弃重下", out3b.read_bytes() == body and len(s4b.requests) == 2
              and "Range" not in s4b.requests[1], s4b.requests)
        # 416 的 */total 与本地大小对不上：丢弃重下
        dest3c = tmp / "dl" / "mod3c.zip"
        dl.part_path(dest3c).write_bytes(body[:6])
        dl._write_meta(dest3c, {"v": dl._META_VERSION, "url": dl.url_identity("https://x/mod3c.zip"),
                                "total": 10, "etag": '"v1"', "last_modified": "", "have": 0})
        s4c = FakeSession([FakeResp(416, b"", {"Content-Range": "bytes */10"}),
                           FakeResp(200, body, {"Content-Length": "10"})])
        out3c = dl.download("https://x/mod3c.zip", dest3c, session=s4c)
        check("416 大小对不上丢弃重下", out3c.read_bytes() == body and len(s4c.requests) == 2, s4c.requests)

        # 取消：抛错且 .part 保留（清不清由调用方决定）
        dest4 = tmp / "dl" / "mod4.zip"
        s5 = FakeSession([FakeResp(200, body, {"Content-Length": "10"})])
        try:
            dl.download("https://x/mod4.zip", dest4, session=s5,
                        is_cancelled=lambda: True)
            check("取消抛错", False)
        except RuntimeError as e:
            check("取消抛错", "取消" in str(e), e)
        dl.discard(dest4)
        check("discard 清干净", not dl.part_path(dest4).exists()
              and not dl.meta_path(dest4).exists())

        # sweep：孤儿 .part 删，有元数据的留
        orphan = tmp / "dl" / "orphan.zip.part"
        orphan.write_bytes(b"x")
        keep = tmp / "dl" / "keep.zip"
        dl.part_path(keep).write_bytes(b"1234")
        dl._write_meta(keep, {"url": "https://x/keep.zip", "total": 10})
        dl.sweep(tmp / "dl")
        check("sweep 删孤儿留续传", not orphan.exists() and dl.part_path(keep).exists())

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(f"PASS {len(PASS)}  FAIL {len(FAIL)}")
    for f in FAIL:
        print("  ! " + f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
