r"""离线翻译引擎：本机 opus-mt(en→zh) 模型，CTranslate2 推理。

模型第一次使用时下载到 %APPDATA%\StardewModManager\models\，之后完全离线、
没有每日额度。不依赖 argostranslate 包，只用 ctranslate2 + sentencepiece。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path

from . import about, config, zipsafe
from . import download as dl_mod

MODEL_VERSION = "translate-en_zh-1_9"
MODEL_URLS = (
    "https://argos-net.com/v1/translate-en_zh-1_9.argosmodel",
)
REQUIRED = ("model/model.bin", "model/config.json", "sentencepiece.model")
# 模型包固定 SHA-256（M9）。空串表示尚未固定：此时只做大小/结构校验，不校验哈希。
# 官方 translate-en_zh-1_9.argosmodel（https://argos-net.com/v1/translate-en_zh-1_9.argosmodel）
# 的 SHA-256：70,743,021 字节，2026-12-20 实测下载计算。换了模型版本/地址必须同步更新。
ARCHIVE_SHA256 = "433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab"
MODEL_ARCHIVE_MAX_TOTAL = 2 * 1024 ** 3
MODEL_ARCHIVE_MAX_FILES = 4000

BEAM = 5
CHUNK = 400
MODELS_ROOT = config.DATA_DIR / "models"
MODEL_DIR = MODELS_ROOT / MODEL_VERSION
ARCHIVE = MODELS_ROOT / (MODEL_VERSION + ".part")

_ST_LOCK = threading.Lock()
_ENG_LOCK = threading.Lock()
_ST: dict[str, object] = {"state": "idle", "got": 0, "total": 0, "error": ""}
_DL: threading.Thread | None = None
_TRANS = None
_SPM = None


def model_ready() -> bool:
    return all((MODEL_DIR / p).is_file() for p in REQUIRED)


def _dir_size() -> int:
    try:
        return sum(f.stat().st_size for f in MODEL_DIR.rglob("*") if f.is_file())
    except OSError:
        return 0


def status() -> dict:
    with _ST_LOCK:
        st = dict(_ST)
    ready = model_ready()
    got = int(st.get("got") or 0)
    total = int(st.get("total") or 0)
    if ready:
        st["state"] = "ready"
    st.update({
        "ready": ready,
        "version": MODEL_VERSION,
        "dir": str(MODEL_DIR),
        "size_mb": round(_dir_size() / 1048576, 1),
        "pct": 100 if ready else (int(got * 100 / total) if total else 0),
    })
    return st


def start_download() -> dict:
    """开始下载模型。状态赋值、建线程、登记 _DL 全程在 _ST_LOCK 内（L13）。"""
    global _DL
    with _ST_LOCK:
        if model_ready():
            ready = True
        else:
            ready = False
            if not (_DL is not None and _DL.is_alive()):
                _ST.update({"state": "downloading", "got": 0, "total": 0, "error": ""})
                try:
                    MODELS_ROOT.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    _ST.update({"state": "error", "error": f"{type(e).__name__}: {e}"})
                else:
                    t = threading.Thread(target=_download, name="smm-model-download", daemon=True)
                    _DL = t
                    t.start()
    return status()


def _download() -> None:
    last = "下载失败"
    for url in MODEL_URLS:
        for attempt in range(3):
            try:
                _fetch(url)
                _unpack()
                with _ST_LOCK:
                    _ST.update({"state": "ready", "error": ""})
                return
            except Exception as e:  # noqa: BLE001 网络与解压错误都重试
                last = f"{type(e).__name__}: {e}"
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
    with _ST_LOCK:
        _ST.update({"state": "error", "error": last})


def _on_progress(done: int, total: int) -> None:
    with _ST_LOCK:
        _ST["got"] = int(done)
        if total:
            _ST["total"] = int(total)


def _fetch(url: str) -> None:
    """下载模型包。交给统一下载器：断点续传校验 ETag/206/416、原子写 meta、fsync、大小与哈希校验。"""
    headers = {"User-Agent": f"StardewModManager/{about.APP_VERSION} (+local)"}
    dl_mod.download(
        url,
        ARCHIVE,
        headers=headers,
        on_progress=_on_progress,
        timeout=(15, 60),
        expected_sha256=(ARCHIVE_SHA256 or None),
    )
    if not ARCHIVE.exists() or ARCHIVE.stat().st_size < 1024:
        try:
            ARCHIVE.unlink()
        except OSError:
            pass
        raise RuntimeError("下载内容为空")


def _unpack() -> None:
    """解开模型包并原子换入。任何失败都会删掉 ARCHIVE，下次重试重新完整下载（M9）。"""
    tmp = MODELS_ROOT / ("_unpack_" + MODEL_VERSION + "_" + str(time.time_ns()))
    staging: Path | None = None
    old: Path | None = None
    try:
        try:
            with zipsafe.open_zip(ARCHIVE) as z:
                infos = zipsafe.check_zip(
                    z, max_total=MODEL_ARCHIVE_MAX_TOTAL, max_files=MODEL_ARCHIVE_MAX_FILES,
                    max_single=MODEL_ARCHIVE_MAX_TOTAL)
                zipsafe.extract_members(
                    z, tmp, infos=infos, max_total=MODEL_ARCHIVE_MAX_TOTAL,
                    max_files=MODEL_ARCHIVE_MAX_FILES, max_single=MODEL_ARCHIVE_MAX_TOTAL)
        except zipsafe.ZipLimitError as e:
            raise RuntimeError(f"模型包超过安全上限：{e}")
        except zipsafe.ZipUnsafeError as e:
            raise RuntimeError(f"模型包不安全：{e}")
        except Exception as e:
            raise RuntimeError(f"模型包解压失败：{e}")

        src = tmp / MODEL_VERSION
        if not src.is_dir():
            dirs = [p for p in tmp.iterdir() if p.is_dir()]
            if not dirs:
                raise RuntimeError("模型包结构异常")
            src = dirs[0]
        for rel in REQUIRED:
            f = src / rel
            if not f.is_file() or f.stat().st_size <= 0:
                raise RuntimeError(f"模型包结构异常：缺少 {rel}")

        # 原子换入：先挪到同盘暂存，再换出旧目录、换入新目录；失败恢复旧目录（L6）
        staging = MODELS_ROOT / f".new-{MODEL_VERSION}-{time.time_ns()}"
        os.replace(src, staging)
        old = MODELS_ROOT / f".old-{MODEL_VERSION}-{time.time_ns()}"
        moved_old = False
        if MODEL_DIR.exists():
            os.replace(MODEL_DIR, old)
            moved_old = True
        try:
            os.replace(staging, MODEL_DIR)
            staging = None
        except Exception:
            if moved_old:
                try:
                    os.replace(old, MODEL_DIR)
                    old = None
                except OSError:
                    pass
            raise
        if old is not None:
            from . import atomic
            atomic.remove_tree(old)
            old = None
        try:
            ARCHIVE.unlink()
        except OSError:
            pass
        if not model_ready():
            raise RuntimeError("模型文件不完整")
    except Exception:
        # 坏包/不完整的包不留给下次续传（M9）
        try:
            ARCHIVE.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        from . import atomic
        if staging is not None and staging.exists():
            atomic.remove_tree(staging)
        if old is not None and old.exists():
            atomic.remove_tree(old)
        if tmp.exists():
            atomic.remove_tree(tmp)


def _engine():
    global _TRANS, _SPM
    if _TRANS is not None:
        return _TRANS, _SPM
    with _ENG_LOCK:
        if _TRANS is None:
            import ctranslate2
            import sentencepiece as spm

            sp = spm.SentencePieceProcessor(model_file=str(MODEL_DIR / "sentencepiece.model"))
            n = max(1, min(4, os.cpu_count() or 4))
            tr = ctranslate2.Translator(
                str(MODEL_DIR / "model"),
                device="cpu",
                compute_type="int8",
                inter_threads=1,
                intra_threads=n,
            )
            _SPM, _TRANS = sp, tr
    return _TRANS, _SPM


_SENT = re.compile(r"(?<=[.!?])\s+")


def _chunks(text: str, limit: int = CHUNK) -> list[str]:
    text = " ".join(str(text or "").split())
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    out: list[str] = []
    buf = ""
    for sent in _SENT.split(text):
        if not sent:
            continue
        while len(sent) > limit:
            out.append(sent[:limit])
            sent = sent[limit:]
        if not buf:
            buf = sent
        elif len(buf) + 1 + len(sent) <= limit:
            buf = buf + " " + sent
        else:
            out.append(buf)
            buf = sent
    if buf:
        out.append(buf)
    return out


_CJK = re.compile(r"[\u4e00-\u9fff]")

# 模型小，专有名词与个别常用词会翻歪，这里事后纠正（顺序有意义，长的在前）
_TERMS: tuple[tuple[str, str], ...] = (
    (r"Stardew\s*(?:山谷|谷|Valley)", "星露谷物语"),
    (r"渔地", "钓鱼点"),
    (r"可塑胸|胸围|胸口", "箱子"),
    (r"或稍后", "或更新版本"),
    (r"(?<=\d)号(?=[\s。，,.]|$)", ""),
)


def _polish(s: str) -> str:
    t = (s or "").strip()
    if not t:
        return ""
    t = re.sub(r"(?<=\d)\.\s+(?=\d)", ".", t)
    t = re.sub(r"(?<![A-Za-z])mods?(?![A-Za-z])", "模组", t, flags=re.IGNORECASE)
    t = re.sub(r"(?<=[\u4e00-\u9fff]),(?=\s|$|[\u4e00-\u9fff])", "，", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])\.(?=\s|$)", "。", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])\?(?=\s|$)", "？", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])!(?=\s|$)", "！", t)
    t = re.sub(r"\s+(?=[，。！？；：、）」])", "", t)
    t = re.sub(r"(?<=[（「])\s+", "", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", t)
    for pat, rep in _TERMS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    if _CJK.search(t):
        t = re.sub(r"\s+([,.;:?!])", r"\1", t)
    return t.strip()


def translate(texts) -> list[str]:
    """批量英→中。返回与输入等长的译文列表（失败项为空串）。"""
    items = [str(t or "") for t in texts]
    if not model_ready():
        raise RuntimeError("离线模型还没有下载完成")
    tr, sp = _engine()
    jobs: list[tuple[int, str]] = []
    for i, t in enumerate(items):
        for c in _chunks(t):
            jobs.append((i, c))
    if not jobs:
        return ["" for _ in items]
    toks = [sp.encode(c, out_type=str) for _, c in jobs]
    with _ENG_LOCK:
        res = tr.translate_batch(
            toks,
            beam_size=BEAM,
            max_batch_size=32,
            batch_type="examples",
            replace_unknowns=True,
            length_penalty=0.2,
        )
    parts: list[list[str]] = [[] for _ in items]
    for (i, _c), r in zip(jobs, res):
        hyp = r.hypotheses[0] if r.hypotheses else []
        piece = sp.decode(hyp).replace("▁", " ").replace("_", " ").strip()
        parts[i].append(piece)
    return [_polish(" ".join(p)) for p in parts]


def clear() -> dict:
    global _TRANS, _SPM
    with _ENG_LOCK:
        _TRANS = None
        _SPM = None
    if MODEL_DIR.exists():
        shutil.rmtree(MODEL_DIR, ignore_errors=True)
    with _ST_LOCK:
        _ST.update({"state": "idle", "got": 0, "total": 0, "error": ""})
    return status()
