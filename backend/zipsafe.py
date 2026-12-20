"""Zip 安全解压：资源上限（H4）、路径净化（L17）、文件名边界（L18）。

三处解包（Mod 安装、整合包、离线模型）统一走这里：
  - 解压前按 ZipInfo 累计总大小 / 文件数 / 单文件大小 / 压缩比，超限中止；
  - 成员名逐段校验（拒绝盘符、UNC、反斜杠、..、NUL、Windows 保留名、尾随点空格）；
  - 拒绝符号链接与加密条目；重名（大小写不敏感）拒绝；
  - 解压时按实际写出字节再过一次上限，防止伪造的 file_size；
  - 未置 UTF-8 标志的 zip 若名字含非 ASCII 字节，回退 GBK 元数据编码。
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import zipfile
from pathlib import Path

DEFAULT_MAX_TOTAL = 4 * 1024 ** 3      # 4 GiB
DEFAULT_MAX_FILES = 20000
DEFAULT_MAX_SINGLE = 2 * 1024 ** 3     # 2 GiB
DEFAULT_MAX_RATIO = 200
_RATIO_MIN_SIZE = 16 * 1024 * 1024     # 只看大于 16MB 的条目，避免小文本误伤

_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
_BAD_CHARS = set('<>:"|?*') | {chr(i) for i in range(32)}


class ZipLimitError(Exception):
    """超过资源上限。"""


class ZipUnsafeError(Exception):
    """成员名/类型不安全。"""


def _truthy_utf8(zi: zipfile.ZipInfo) -> bool:
    return bool(zi.flag_bits & 0x800)


def open_zip(path) -> zipfile.ZipFile:
    """打开 zip；对未标 UTF-8 的非 ASCII 名字尝试按 GBK 重新解析。"""
    zf = zipfile.ZipFile(path)
    try:
        need_gbk = False
        for zi in zf.infolist():
            if _truthy_utf8(zi):
                continue
            try:
                raw = zi.filename.encode("cp437")
            except UnicodeEncodeError:
                continue
            if any(b >= 0x80 for b in raw):
                need_gbk = True
                break
        if not need_gbk:
            return zf
        zf.close()
        try:
            return zipfile.ZipFile(path, metadata_encoding="gbk")
        except (UnicodeDecodeError, LookupError, TypeError, zipfile.BadZipFile):
            return zipfile.ZipFile(path)
    except Exception:
        try:
            zf.close()
        except Exception:
            pass
        raise


def _check_part(part: str) -> None:
    if not part or part in (".", ".."):
        raise ZipUnsafeError(f"压缩包包含非法路径：{part!r}")
    if any(ch in _BAD_CHARS for ch in part):
        raise ZipUnsafeError(f"压缩包包含非法文件名：{part!r}")
    if part.endswith(".") or part.endswith(" "):
        raise ZipUnsafeError(f"压缩包包含尾随点/空格的非法名字：{part!r}")
    stem = part.split(".")[0].upper()
    if stem in _RESERVED:
        raise ZipUnsafeError(f"压缩包包含 Windows 保留名：{part!r}")


def normalize_member_name(raw: str) -> str:
    """把 zip 成员名规范为安全的相对 posix 路径；不合法抛 ZipUnsafeError。"""
    if not isinstance(raw, str) or not raw:
        raise ZipUnsafeError("压缩包包含空的成员名")
    if "\x00" in raw:
        raise ZipUnsafeError("压缩包成员名含 NUL")
    s = raw.replace("\\", "/")
    if s.startswith("/"):
        raise ZipUnsafeError(f"压缩包包含绝对路径：{raw!r}")
    if re.match(r"^[A-Za-z]:", s):
        raise ZipUnsafeError(f"压缩包包含盘符路径：{raw!r}")
    is_dir = s.endswith("/")
    parts = s.rstrip("/").split("/")
    if not parts or any(p == "" for p in parts):
        raise ZipUnsafeError(f"压缩包包含非法路径：{raw!r}")
    for p in parts:
        _check_part(p)
    norm = "/".join(parts) + ("/" if is_dir else "")
    return norm


def check_zip(
    zf: zipfile.ZipFile,
    *,
    max_total: int = DEFAULT_MAX_TOTAL,
    max_files: int = DEFAULT_MAX_FILES,
    max_single: int = DEFAULT_MAX_SINGLE,
    max_ratio: float = DEFAULT_MAX_RATIO,
) -> list[zipfile.ZipInfo]:
    """校验 zip 全部条目，返回 infolist。超限/不安全抛 ZipLimitError / ZipUnsafeError。"""
    seen: set[str] = set()
    total = 0
    files = 0
    infos = zf.infolist()
    if len(infos) > max_files * 2 + 100:
        raise ZipLimitError(f"压缩包条目过多（{len(infos)}），已中止")
    for zi in infos:
        name = normalize_member_name(zi.filename)
        key = name.rstrip("/").casefold()
        if key in seen:
            raise ZipUnsafeError(f"压缩包里有重名条目（大小写不敏感）：{zi.filename!r}")
        seen.add(key)
        mode = (zi.external_attr >> 16) & 0xFFFF
        if mode and stat.S_ISLNK(mode):
            raise ZipUnsafeError(f"压缩包包含符号链接：{zi.filename!r}")
        if zi.flag_bits & 0x1:
            raise ZipUnsafeError("压缩包包含加密条目，已中止")
        if zi.is_dir() or name.endswith("/"):
            continue
        files += 1
        if files > max_files:
            raise ZipLimitError(f"压缩包文件数超过上限（{max_files}），已中止")
        size = int(zi.file_size or 0)
        if size < 0:
            raise ZipLimitError("压缩包条目大小异常")
        if size > max_single:
            raise ZipLimitError(f"压缩包里有单个文件超过上限（{zi.filename}），已中止")
        total += size
        if total > max_total:
            raise ZipLimitError(f"解压后总大小超过上限（{max_total} 字节），已中止")
        comp = int(zi.compress_size or 0)
        if size >= _RATIO_MIN_SIZE:
            if comp <= 0 or size / max(1, comp) > max_ratio:
                raise ZipLimitError(f"压缩包压缩比异常（{zi.filename}），疑似 zip bomb，已中止")
    return infos


def extract_members(
    zf: zipfile.ZipFile,
    dest: Path,
    *,
    prefix: str = "",
    infos: list[zipfile.ZipInfo] | None = None,
    max_total: int = DEFAULT_MAX_TOTAL,
    max_files: int = DEFAULT_MAX_FILES,
    max_single: int = DEFAULT_MAX_SINGLE,
    max_ratio: float = DEFAULT_MAX_RATIO,
) -> int:
    """安全解压到 dest；prefix 非空时只解出该前缀下的成员。返回写出的文件数。"""
    infos = infos if infos is not None else check_zip(
        zf, max_total=max_total, max_files=max_files, max_single=max_single, max_ratio=max_ratio)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_real = os.path.normcase(os.path.realpath(str(dest)))
    written = 0
    total_written = 0
    pref = (prefix or "").replace("\\", "/")
    for zi in infos:
        name = normalize_member_name(zi.filename)
        if pref and not name.startswith(pref):
            continue
        if name.endswith("/"):
            rel = name.rstrip("/")
            if not rel:
                continue
            target = dest / rel
            if not _inside(target, dest_real):
                raise ZipUnsafeError(f"压缩包成员路径越界：{zi.filename!r}")
            target.mkdir(parents=True, exist_ok=True)
            continue
        target = dest / name
        if not _inside(target, dest_real):
            raise ZipUnsafeError(f"压缩包成员路径越界：{zi.filename!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if written >= max_files:
            raise ZipLimitError(f"压缩包文件数超过上限（{max_files}），已中止")
        size = 0
        with zf.open(zi) as src, open(target, "wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                total_written += len(chunk)
                if size > max_single:
                    raise ZipLimitError(f"压缩包里的文件实际大小超过上限（{zi.filename}），已中止")
                if total_written > max_total:
                    raise ZipLimitError(f"解压后总大小超过上限（{max_total} 字节），已中止")
                dst.write(chunk)
        written += 1
    return written


def _inside(target: Path, dest_real_normcase: str) -> bool:
    # 不要求目标已存在：用 realpath（解析已存在的父级链接）后做前缀比较
    real = os.path.normcase(os.path.realpath(str(target)))
    if real == dest_real_normcase:
        return True
    return real.startswith(dest_real_normcase.rstrip("\\/") + os.sep)
