"""配置管理：路径、Nexus API Key、用户偏好。"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "StardewModManager"
DATA_DIR = Path(os.environ.get("APPDATA", ".")) / APP_NAME
CONFIG_FILE = DATA_DIR / "config.json"

DEFAULTS: dict[str, Any] = {
    "game_path": "",
    "nexus_api_key": "",
    "cf_api_key": "",
    "update_repo": "",
    "theme": "dark",
    "auto_backup": True,
    "confirm_delete": True,
    "disclaimer_ack": "",
    "lang": "zh-CN",
    "view_mode": "grid",
    "window": {"width": 1280, "height": 820},
}


def ensure_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load() -> dict[str, Any]:
    ensure_dir()
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    return cfg


def save(cfg: dict[str, Any]) -> None:
    ensure_dir()
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


def get(key: str, default: Any = None) -> Any:
    return load().get(key, default)


def set_value(key: str, value: Any) -> dict[str, Any]:
    cfg = load()
    cfg[key] = value
    save(cfg)
    return cfg
