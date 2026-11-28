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
import zipfile
from pathlib import Path

from . import config

MODEL_VERSION = "translate-en_zh-1_9"
MODEL_URLS = (
    "https://argos-net.com/v1/translate-en_zh-1_9.argosmodel",
)
REQUIRED = ("model/model.bin", "model/config.json", "sentencepiece.model")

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
    global _DL
    with _ST_LOCK:
        if model_ready():
            return status()
        if _DL is not None and _DL.is_alive():
            return status()
        _ST.update({"state": "downloading", "got": 0, "total": 0, "error": ""})
    try:
        MODELS_ROOT.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        with _ST_LOCK:
            _ST.update({"state": "error", "error": f"{type(e).__name__}: {e}"})
        return status()
    _DL = threading.Thread(target=_download, name="smm-model-download", daemon=True)
    _DL.start()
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
                time.sleep(1.5 * (attempt + 1))
    with _ST_LOCK:
        _ST.update({"state": "error", "error": last})


def _fetch(url: str) -> None:
    import requests

    pos = ARCHIVE.stat().st_size if ARCHIVE.exists() else 0
    headers = {"Range": f"bytes={pos}-"} if pos else {}
    with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as r:
        if pos and r.status_code == 200:
            pos = 0  # 服务器不支持断点续传，从头写
        elif r.status_code not in (200, 206):
            raise RuntimeError(f"HTTP {r.status_code}")
        total = int(r.headers.get("content-length") or 0) + pos
        with open(ARCHIVE, "ab" if pos else "wb") as f:
            for chunk in r.iter_content(262144):
                if not chunk:
                    continue
                f.write(chunk)
                pos += len(chunk)
                with _ST_LOCK:
                    _ST["got"] = pos
                    if total:
                        _ST["total"] = total
    if not ARCHIVE.exists() or ARCHIVE.stat().st_size < 1024:
        raise RuntimeError("下载内容为空")


def _unpack() -> None:
    tmp = MODELS_ROOT / ("_unpack_" + MODEL_VERSION)
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(ARCHIVE) as z:
        z.extractall(tmp)
    src = tmp / MODEL_VERSION
    if not src.is_dir():
        dirs = [p for p in tmp.iterdir() if p.is_dir()]
        if not dirs:
            raise RuntimeError("模型包结构异常")
        src = dirs[0]
    if MODEL_DIR.exists():
        shutil.rmtree(MODEL_DIR, ignore_errors=True)
    shutil.move(str(src), str(MODEL_DIR))
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        ARCHIVE.unlink()
    except OSError:
        pass
    if not model_ready():
        raise RuntimeError("模型文件不完整")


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
