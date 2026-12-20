"""原子文件操作。

借鉴 SVL 的 AtomicFileWriter：任何写入都先落到临时文件、fsync、再 rename 覆盖。
中途崩溃（断电、进程被杀）只会留下一个 .tmp，目标文件要么是旧的完整内容，要么是新的
完整内容，不会出现"写了一半的 config.json"这种把用户配置搞坏的情况。

目录替换比文件麻烦：Windows 上不能 rename 到已存在的目录，所以是
「拷到 .part → 旧目录改名 .old → .part 改名目标 → 删 .old」，失败时回滚。
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any


def _replace(src: str | Path, dst: str | Path, *, attempts: int = 8) -> None:
    """os.replace 的瞬时错误重试版。

    Windows 上杀毒软件实时扫描刚写完的目录/文件时，rename 可能短暂报
    PermissionError（WinError 5/32/33）。这类错误通常几十毫秒后自愈，
    这里退避重试几次；其他 OSError 原样抛出。
    """
    last: OSError | None = None
    for i in range(max(1, attempts)):
        try:
            os.replace(src, dst)
            return
        except OSError as e:
            transient = isinstance(e, PermissionError) or getattr(e, "winerror", None) in (5, 32, 33)
            if not transient or i + 1 >= attempts:
                raise
            last = e
            time.sleep(min(0.05 * (2 ** i), 0.8))
    if last is not None:
        raise last


# --------------------------- 文件 ---------------------------
def write_bytes(path: str | Path, data: bytes) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix="." + p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return p


def write_text(path: str | Path, text: str, encoding: str = "utf-8") -> Path:
    return write_bytes(path, text.encode(encoding))


def write_json(path: str | Path, data: Any, *, indent: int = 2) -> Path:
    return write_text(
        path,
        json.dumps(data, ensure_ascii=False, indent=indent, sort_keys=False),
    )


def read_json(path: str | Path, default: Any = None) -> Any:
    """读 JSON；文件不存在或者坏掉都返回 default，不抛异常。

    编码：UTF-8（含 BOM）优先，失败回退 GBK（旧版记事本另存的注册表文件）。
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return default
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            raw = data.decode("gbk")
        except UnicodeDecodeError:
            raw = None
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except Exception:
        # 被写坏的情况：留个副本方便排查，然后当没有
        try:
            Path(path).with_suffix(Path(path).suffix + ".broken").write_bytes(
                Path(path).read_bytes()
            )
        except Exception:
            pass
        return default


# --------------------------- 目录 ---------------------------
def _unique_side(p: Path, tag: str) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    # 以 . 开头：Mods 扫描会跳过这类临时目录，进程被杀后留下的暂存目录不会被当成 mod
    cand = p.parent / f".{p.name}.{tag}.{stamp}"
    i = 2
    while cand.exists() or cand.is_symlink():
        cand = p.parent / f".{p.name}.{tag}.{stamp}_{i}"
        i += 1
    return cand


def copy_tree_atomic(
    src: str | Path,
    dst: str | Path,
    *,
    backup_to: str | Path | None = None,
) -> Path:
    """把 src 目录完整拷到 dst；dst 已存在则整体替换（先换出旧目录，失败回滚）。

    backup_to 不为空且 dst 已存在时，旧目录会移动到该路径保留下来（例如 Mods.backup），
    而不是替换成功后删除；新目录仍然只在完整拷贝完成后才换入 dst。
    """
    s, d = Path(src), Path(dst)
    if not s.is_dir():
        raise NotADirectoryError(str(s))
    d.parent.mkdir(parents=True, exist_ok=True)
    staging = _unique_side(d, "part")
    try:
        shutil.copytree(s, staging)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    old: Path | None = None
    keep_old = False
    if d.exists():
        if backup_to is not None:
            old = Path(backup_to)
            old.parent.mkdir(parents=True, exist_ok=True)
            if old.exists() or old.is_symlink():
                shutil.rmtree(staging, ignore_errors=True)
                raise FileExistsError(str(old))
            keep_old = True
        else:
            old = _unique_side(d, "old")
        try:
            _replace(d, old)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    try:
        _replace(staging, d)
    except OSError:
        # 回滚：把旧的换回去
        if old is not None:
            try:
                _replace(old, d)
            except OSError:
                pass
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if old is not None and not keep_old:
        shutil.rmtree(old, ignore_errors=True)
    return d


def is_link(path: str | Path) -> bool:
    """符号链接或 Windows 目录联接（junction）。"""
    p = Path(path)
    try:
        if p.is_symlink():
            return True
    except OSError:
        pass
    try:
        return bool(os.path.isjunction(p))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False


def _unlink_link(p: Path) -> None:
    """只删链接本身，绝不进入链接目标。"""
    if p.is_symlink():
        try:
            p.unlink()
            return
        except OSError:
            pass
    try:
        os.rmdir(p)  # junction / 空目录
    except OSError:
        p.unlink()


def remove_tree(path: str | Path) -> bool:
    """删目录，只读文件也能删掉（Windows 上常见）。返回是否真的没了。

    目标是符号链接/junction 时只删链接本身，不 walk 进目标改权限（L22）。
    """
    p = Path(path)
    if is_link(p):
        try:
            _unlink_link(p)
        except OSError:
            pass
        return not p.exists()
    if not p.exists():
        return True
    if is_link(p):
        try:
            _unlink_link(p)
        except OSError:
            pass
        return not p.exists()
    shutil.rmtree(p, ignore_errors=True)
    if p.exists() and not is_link(p):
        # 去掉只读属性再试一次；不跟随目录链接
        try:
            for root, dirs, files in os.walk(p, followlinks=False):
                dirs[:] = [d for d in dirs if not is_link(os.path.join(root, d))]
                for name in files:
                    fp = os.path.join(root, name)
                    if is_link(fp):
                        continue
                    try:
                        os.chmod(fp, 0o666)
                    except OSError:
                        pass
            shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass
    return not p.exists()


def move_into(src: str | Path, dst_dir: str | Path, *, suffix: str = "") -> Path:
    """把 src 移进 dst_dir（同名时自动加序号）。返回新路径。"""
    s = Path(src)
    d = Path(dst_dir)
    d.mkdir(parents=True, exist_ok=True)
    name = s.name + suffix
    target = d / name
    i = 2
    while target.exists():
        target = d / f"{name} ({i})"
        i += 1
    try:
        _replace(s, target)
    except OSError:
        # 跨盘移动等 os.replace 不支持的情况退回 shutil.move
        shutil.move(str(s), str(target))
    return target
