"""带断点续传的下载：写 ``<dest>.part`` + ``<dest>.part.json`` 元数据。

语义：
  - 网络失败/进程被杀：.part 和元数据保留，下次同 dest 再下时发
    ``Range: bytes=<已下>-``（带 If-Range 用 ETag/Last-Modified 校验）。
  - 续传前必须核对「文件身份」（规范化 URL：宿主 + 路径 + 非签名查询参数）与
    元数据一致；不一致直接丢弃残留从头下（H7）。
  - 206 响应的 validator（ETag / Last-Modified）与元数据不一致、Content-Range
    不合法或起点对不上 → 丢弃残留并在同一次调用内自动重新从头请求（H7/M3）。
  - 服务器不支持 Range（回 200 不是 206）：先截断 .part 再写本次响应的新元数据（M1/M2）。
  - 416：解析响应里的 ``*/total`` 作为权威大小，只有与本地已下大小相等且身份、
    validator 对得上才视为已下完换入（M4）。
  - 期望大小 / SHA-256 在换入前核对（M8）。
  - 取消：请求前、收到响应头后、每个数据块前都检查；等 per-dest 锁时也可取消（M5）。
  - 固定 Accept-Encoding: identity，避免 gzip 传输导致偏移错位（M7）。
  - 元数据原子写且不保存完整签名 URL（只存去签名的身份）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import requests

from . import atomic

# 同一个 dest 不允许两个下载同时写（整合包重复排队之类）。
# key -> [Lock, 引用计数]；引用归零即移除，_LOCKS 不会只增不减。
_LOCKS: dict[str, list] = {}
_LOCKS_GUARD = threading.Lock()

# 签名/时效类查询参数：每次重新解析下载链接都会变，不参与身份计算
_SIGNATURE_PARAMS = {
    "expires", "expiry", "expire", "exp", "token", "signature", "sig", "hash",
    "user_id", "userid", "key", "policy", "key-pair-id", "x-amz-signature",
    "x-amz-credential", "x-amz-date", "x-amz-expires", "x-amz-security-token",
    "x-amz-signedheaders", "x-amz-algorithm", "response-content-disposition",
    "response-content-type", "downloadtoken", "auth",
}

_META_VERSION = 2


def _safe_int(v, default: int = 0) -> int:
    try:
        if isinstance(v, bool):
            return default
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def url_identity(url: str) -> str:
    """规范化 URL 身份：小写 scheme/host、去默认端口、去签名类查询参数、查询排序。"""
    try:
        sp = urlsplit(str(url).strip())
        scheme = sp.scheme.lower()
        host = (sp.hostname or "").lower()
        port = sp.port
        if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            host = f"{host}:{port}"
        path = unquote(sp.path or "/")
        q = [(k, v) for k, v in parse_qsl(sp.query, keep_blank_values=True)
             if k.lower() not in _SIGNATURE_PARAMS]
        q.sort()
        return urlunsplit((scheme, host, path, urlencode(q), ""))
    except Exception:
        return str(url).strip()


def _lock_key(dest: Path) -> str:
    try:
        resolved = str(dest.resolve())
    except OSError:
        resolved = os.path.abspath(str(dest))
    return os.path.normcase(resolved)


@contextmanager
def _dest_lock(dest: Path, is_cancelled: Callable[[], bool] | None = None):
    key = _lock_key(dest)
    with _LOCKS_GUARD:
        ent = _LOCKS.get(key)
        if ent is None:
            ent = [threading.Lock(), 0]
            _LOCKS[key] = ent
        ent[1] += 1
    try:
        while not ent[0].acquire(timeout=0.2):
            if is_cancelled is not None and is_cancelled():
                raise RuntimeError("已取消")
        try:
            yield
        finally:
            ent[0].release()
    finally:
        with _LOCKS_GUARD:
            ent[1] -= 1
            if ent[1] <= 0 and not ent[0].locked():
                _LOCKS.pop(key, None)


def part_path(dest: Path) -> Path:
    return dest.with_suffix(dest.suffix + ".part")


def meta_path(dest: Path) -> Path:
    return dest.with_suffix(dest.suffix + ".part.json")


def _read_meta(dest: Path) -> dict:
    try:
        data = json.loads(meta_path(dest).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_meta(dest: Path, meta: dict) -> None:
    try:
        atomic.write_bytes(meta_path(dest), json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    except OSError:
        # 元数据写失败：下次续传会因无元数据/身份不符而安全地从头下
        pass


def _log_cleanup_failure(msg: str) -> None:
    try:
        from . import config
        config.ensure_dir()
        with open(config.DATA_DIR / "debug.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def discard(dest: Path) -> bool:
    """删掉 .part 和元数据。返回是否两者都已不存在（删不掉返回 False 并写日志）。"""
    ok = True
    details: list[str] = []
    for p in (part_path(dest), meta_path(dest)):
        try:
            p.unlink(missing_ok=True)
        except OSError as e:
            ok = False
            details.append(f"{p.name}: {e}")
        if p.exists():
            ok = False
            if not any(d.startswith(p.name + ":") for d in details):
                details.append(f"{p.name}: 仍然存在")
    if not ok:
        _log_cleanup_failure("清理下载残留失败：" + "；".join(details))
    return ok


def sweep(download_dir: Path, *, max_age_days: float = 7.0) -> int:
    """启动清理：无元数据的孤儿 .part、过期元数据对应的残留都删。

    过期按 .part 与 meta 中较新的修改时间计算，避免长下载下载到一半被清；
    有元数据且未过期的保留——那是等着续传的。返回删掉的文件数。
    """
    removed = 0
    if not download_dir.is_dir():
        return 0
    now = time.time()
    limit = max_age_days * 86400
    for meta_file in download_dir.glob("*.part.json"):
        dest = Path(str(meta_file)[: -len(".part.json")])
        newest = 0.0
        for p in (meta_file, part_path(dest)):
            try:
                newest = max(newest, p.stat().st_mtime)
            except OSError:
                pass
        if newest and (now - newest) > limit:
            discard(dest)
            removed += 1
    for part in download_dir.glob("*.part"):
        dest = Path(str(part)[: -len(".part")])
        if not meta_path(dest).exists():
            try:
                part.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    return removed


def _parse_content_range(value: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", (value or "").strip(), re.IGNORECASE)
    if not m:
        return None
    total = int(m.group(3)) if m.group(3) != "*" else 0
    return int(m.group(1)), int(m.group(2)), total


def _parse_unsatisfied_range(value: str) -> int:
    """416 的 Content-Range: bytes */<total> → total（无效返回 0）。"""
    m = re.fullmatch(r"bytes\s+\*/(\d+)", (value or "").strip(), re.IGNORECASE)
    return int(m.group(1)) if m else 0


def download(
    url: str,
    dest: Path,
    *,
    headers: dict | None = None,
    session=None,
    on_progress: Callable[[int, int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    on_response: Callable[[object], None] | None = None,
    timeout: tuple[int, int] = (20, 180),
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    identity: str | None = None,
) -> Path:
    """下载 url 到 dest，支持续传。失败抛 RuntimeError，.part 保留待续。

    on_progress(done, total)：done 含续传已下的部分。
    is_cancelled() 为真时中止并抛 RuntimeError("已取消")，.part 保留，
    清不清由调用方决定。
    expected_size / expected_sha256：换入前核对，不符则丢弃并抛 RuntimeError。
    identity：显式文件身份（默认由 url 规范化得出）。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if is_cancelled is not None and is_cancelled():
        raise RuntimeError("已取消")
    ident = str(identity) if identity else url_identity(url)
    with _dest_lock(dest, is_cancelled):
        return _download_locked(
            url, dest, ident, headers=headers or {}, session=session,
            on_progress=on_progress, is_cancelled=is_cancelled,
            on_response=on_response, timeout=timeout,
            expected_size=expected_size, expected_sha256=expected_sha256)


def _cancelled(is_cancelled) -> bool:
    return bool(is_cancelled is not None and is_cancelled())


def _verify_final(dest: Path, expected_size, expected_sha256) -> None:
    """换入前核对大小与哈希；失败删 dest 抛错。"""
    if expected_size is not None:
        try:
            actual = dest.stat().st_size
        except OSError:
            actual = -1
        if actual != int(expected_size):
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError(f"文件大小不符（期望 {expected_size}，实际 {actual}）")
    if expected_sha256:
        h = hashlib.sha256()
        try:
            with open(dest, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
        except OSError as e:
            raise RuntimeError(f"校验文件失败：{e}")
        if h.hexdigest().lower() != str(expected_sha256).strip().lower():
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError("文件 SHA-256 校验不通过")


def _download_locked(url, dest, ident, *, headers, session, on_progress,
                     is_cancelled, on_response, timeout, expected_size,
                     expected_sha256) -> Path:
    part = part_path(dest)
    meta = _read_meta(dest)
    have = part.stat().st_size if part.exists() else 0
    if have:
        usable = bool(meta) and meta.get("url") == ident and meta.get("v") == _META_VERSION
        if usable:
            base = _safe_int(meta.get("have"), -1)
            if base < 0 or have < base:
                usable = False
        if usable and expected_size is not None and have > int(expected_size):
            usable = False
        if not usable:
            # 没有元数据 / 身份不符 / 元数据损坏：不敢续，丢弃从头下
            discard(dest)
            have = 0
            meta = {}
    elif meta:
        # 只有元数据没有 .part：清掉旧 meta 免得误导
        try:
            meta_path(dest).unlink(missing_ok=True)
        except OSError:
            pass
        meta = {}
    if expected_size is not None and have and have > int(expected_size):
        discard(dest)
        have = 0
        meta = {}

    get = session.get if session is not None else requests.get
    attempts = 0
    while True:
        if _cancelled(is_cancelled):
            raise RuntimeError("已取消")
        req_headers = dict(headers)
        # M7：固定 identity，禁用压缩传输；覆盖调用方误设的值
        req_headers["Accept-Encoding"] = "identity"
        if have:
            req_headers["Range"] = f"bytes={have}-"
            validator = meta.get("etag") or meta.get("last_modified")
            if validator:
                req_headers["If-Range"] = str(validator)

        restart = False
        with get(url, headers=req_headers, stream=True, timeout=timeout,
                 allow_redirects=True) as r:
            if on_response is not None:
                on_response(r)
            if _cancelled(is_cancelled):
                raise RuntimeError("已取消")
            status = _safe_int(getattr(r, "status_code", 0))
            resp_headers = getattr(r, "headers", {}) or {}
            resp_etag = str(resp_headers.get("ETag") or "")
            resp_lm = str(resp_headers.get("Last-Modified") or "")
            meta_etag = str(meta.get("etag") or "")
            meta_lm = str(meta.get("last_modified") or "")

            if status == 416 and have:
                # M4：以 416 响应里的 */total 为权威大小；身份（前面已核对）与 validator
                # 都对得上、且与本地大小相等，才视为上次其实下完了
                authoritative = _parse_unsatisfied_range(resp_headers.get("Content-Range", ""))
                meta_total = _safe_int(meta.get("total"))
                validator_ok = not (resp_etag and meta_etag and resp_etag != meta_etag)
                if not validator_ok:
                    discard(dest)
                    have, meta = 0, {}
                    attempts += 1
                    if attempts >= 2:
                        raise RuntimeError("服务器文件已变化，已清理残留，请重试")
                    continue
                if authoritative and authoritative == have and (
                        meta_total in (0, authoritative)) and (
                        expected_size is None or int(expected_size) == have):
                    part.replace(dest)
                    discard(dest)
                    _verify_final(dest, expected_size, expected_sha256)
                    if on_progress:
                        on_progress(have, authoritative)
                    return dest
                # 416 但大小对不上：残留无效，清理后在同一调用内无 Range 重发一次
                discard(dest)
                have, meta = 0, {}
                attempts += 1
                if attempts >= 2:
                    raise RuntimeError("续传位置无效，已清理残留，请重试")
                continue

            if status == 206:
                # M3：没有已下内容却收到 206、区间不合法、CL 与区间不符 → 丢弃重来
                cr = _parse_content_range(resp_headers.get("Content-Range", ""))
                cl_raw = resp_headers.get("Content-Length")
                cl_val = _safe_int(cl_raw, -1) if cl_raw is not None and str(cl_raw).strip() != "" else None
                bad = (not have) or cr is None
                if not bad:
                    c_start, c_end, c_total = cr
                    if c_end < c_start or (c_total and c_end >= c_total):
                        bad = True
                    elif c_start != have:
                        bad = True
                    elif cl_val is not None and cl_val != (c_end - c_start + 1):
                        bad = True
                    elif resp_etag and meta_etag and resp_etag != meta_etag:
                        bad = True
                    elif not (resp_etag and meta_etag) and resp_lm and meta_lm and resp_lm != meta_lm:
                        bad = True
                    else:
                        known_total = _safe_int(meta.get("total"))
                        total = c_total or known_total
                        if c_total and known_total and c_total != known_total:
                            bad = True
                        elif expected_size is not None and total and total != int(expected_size):
                            bad = True
                if bad:
                    discard(dest)
                    have, meta = 0, {}
                    attempts += 1
                    if attempts >= 2:
                        raise RuntimeError("服务器续传位置对不上，已清理残留，请重试")
                    continue
                c_start, c_end, c_total = cr
                known_total = _safe_int(meta.get("total"))
                total = c_total or known_total
                append = True
                range_end = c_end
                # 续传成功时采用响应中的新 validator（没有就保留旧的）
                cur_etag = resp_etag or meta_etag
                cur_lm = resp_lm or meta_lm
            elif status == 200:
                # 服务器不支持 Range / If-Range 未过：从头下，元数据只用本次响应值（M1）
                have = 0
                append = False
                range_end = None
                total = _safe_int(resp_headers.get("Content-Length"))
                cur_etag = resp_etag
                cur_lm = resp_lm
                if expected_size is not None and total and total != int(expected_size):
                    discard(dest)
                    raise RuntimeError(f"文件大小不符（期望 {expected_size}，响应 {total}）")
            else:
                body = ""
                try:
                    body = next(r.iter_content(2048)).decode("utf-8", "ignore")[:200]
                except Exception:
                    pass
                raise RuntimeError(f"下载失败 HTTP {status} {body}")

            if _cancelled(is_cancelled):
                raise RuntimeError("已取消")

            # M2：先把 .part 截断到本次起点（非续传时即清空），再写新元数据。
            # 两步之间被杀：旧 .part 为空/长度小于旧 base，下次因 have<base 丢弃重来。
            if append:
                try:
                    if part.stat().st_size != have:
                        # 锁内不应发生；保守起见丢弃重来
                        discard(dest)
                        have, meta = 0, {}
                        attempts += 1
                        if attempts >= 2:
                            raise RuntimeError("续传文件被外部修改，已清理残留，请重试")
                        continue
                except OSError:
                    discard(dest)
                    have, meta = 0, {}
                    attempts += 1
                    if attempts >= 2:
                        raise RuntimeError("续传文件丢失，已清理残留，请重试")
                    continue
            else:
                try:
                    with open(part, "wb"):
                        pass
                except OSError as e:
                    raise RuntimeError(f"无法写入下载文件：{e}")

            _write_meta(dest, {
                "v": _META_VERSION,
                "url": ident,
                "total": total,
                "etag": cur_etag,
                "last_modified": cur_lm,
                "have": have,
                "ts": int(time.time()),
            })
            meta = _read_meta(dest)

            hasher = None
            if expected_sha256:
                hasher = hashlib.sha256()
                if append and have:
                    try:
                        with open(part, "rb") as f0:
                            for blk in iter(lambda: f0.read(1024 * 1024), b""):
                                hasher.update(blk)
                    except OSError:
                        hasher = None  # 读不了旧内容就让最终校验失败

            done = have
            if on_progress:
                on_progress(done, total)
            try:
                with open(part, "ab" if append else "wb") as f:
                    for chunk in r.iter_content(256 * 1024):
                        if _cancelled(is_cancelled):
                            raise RuntimeError("已取消")
                        if not chunk:
                            continue
                        try:
                            f.write(chunk)
                        except OSError as e:
                            raise RuntimeError(f"写入下载文件失败：{e}")
                        if hasher is not None:
                            hasher.update(chunk)
                        done += len(chunk)
                        if on_progress:
                            on_progress(done, total)
                    try:
                        f.flush()
                        os.fsync(f.fileno())
                    except OSError:
                        pass
            except (requests.RequestException, OSError) as e:
                if isinstance(e, OSError) and _cancelled(is_cancelled):
                    raise RuntimeError("已取消")
                if isinstance(e, RuntimeError):
                    raise
                raise RuntimeError(f"下载中断：{e}") from e
            except RuntimeError:
                raise
            break  # 流正常结束，跳出重试循环

        # 走到这里说明本轮要求重新请求（continue 分支已在 with 内处理）

    # ---- 流结束后的完整性校验 ----
    if total:
        if done != total:
            raise RuntimeError(f"下载不完整（{done}/{total} 字节），可重试续传")
    elif range_end is not None:
        # M3：total 未知（chunked / bytes a-b/*）时要求区间终点 + 1 == done
        if done != range_end + 1:
            raise RuntimeError(f"下载不完整（{done} 字节，区间应到 {range_end + 1}），可重试续传")
    elif expected_size is not None and done != int(expected_size):
        discard(dest)
        raise RuntimeError(f"文件大小不符（期望 {expected_size}，实际 {done}）")

    if expected_sha256:
        if hasher is None:
            h = hashlib.sha256()
            with open(part, "rb") as f:
                for blk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(blk)
            digest = h.hexdigest()
        else:
            digest = hasher.hexdigest()
        if digest.lower() != str(expected_sha256).strip().lower():
            discard(dest)
            raise RuntimeError("文件 SHA-256 校验不通过")

    if expected_size is not None and done != int(expected_size):
        discard(dest)
        raise RuntimeError(f"文件大小不符（期望 {expected_size}，实际 {done}）")

    # 换入：先把 part 换到 dest，再清残留；再用统一的最终校验（大小/哈希）
    try:
        part.replace(dest)
    except OSError as e:
        raise RuntimeError(f"无法保存下载文件：{e}")
    discard(dest)
    try:
        _verify_final(dest, expected_size, expected_sha256)
    except RuntimeError:
        raise
    return dest
