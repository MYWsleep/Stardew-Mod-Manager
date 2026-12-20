"""CurseForge 接入（第二条下载源）。

Nexus 之外星露谷的另一大来源。CF 的 API 比 Nexus 简单：一个 key 走 REST，
返回里直接带 downloadUrl —— 不需要像 Nexus 那样过页面、抓 cookie。

需要用户自己去 https://console.curseforge.com/ 申请一个 API Key（免费）。
"""
from __future__ import annotations

from urllib.parse import quote

import requests

from . import about

API = "https://api.curseforge.com/v1"
GAME_ID = 1303          # Stardew Valley
CLASS_ID = 6            # Mods
CDN = "https://mediafilez.forgecdn.net/files"
UA = f"StardewModManager/{about.APP_VERSION} (+local)"

SORT_FIELDS = {
    "downloads": 6,
    "popularity": 2,
    "updated": 3,
    "released": 11,
    "name": 4,
}


class CFError(RuntimeError):
    pass


def _headers(key: str) -> dict:
    return {"x-api-key": (key or "").strip(), "Accept": "application/json", "User-Agent": UA}


def _get(path: str, key: str, params: dict | None = None, timeout: int = 20) -> dict:
    if not (key or "").strip():
        raise CFError("没有配置 CurseForge API Key")
    try:
        r = requests.get(API + path, headers=_headers(key), params=params or {}, timeout=timeout)
    except requests.RequestException as e:
        raise CFError(f"网络失败：{e}") from e
    if r.status_code == 403:
        raise CFError("CurseForge 拒绝了请求：API Key 无效或没有权限")
    if r.status_code == 429:
        raise CFError("请求太频繁，被 CurseForge 限流了，过一会儿再试")
    if not r.ok:
        raise CFError(f"CurseForge 返回 {r.status_code}")
    try:
        return r.json() or {}
    except ValueError as e:
        raise CFError("CurseForge 返回的不是 JSON") from e


def _norm_mod(m: dict) -> dict:
    links = m.get("links") or {}
    logo = m.get("logo") or {}
    authors = m.get("authors") or []
    latest_files = m.get("latestFiles") or []
    return {
        "source": "curseforge",
        "id": int(m.get("id") or 0),
        "name": m.get("name") or "",
        "summary": (m.get("summary") or "").strip(),
        "author": authors[0].get("name", "") if authors else "",
        "downloads": int((m.get("downloadCount") or 0)),
        "updated": (m.get("dateModified") or "")[:10],
        "created": (m.get("dateCreated") or "")[:10],
        "logo": logo.get("thumbnailUrl") or logo.get("url") or "",
        "url": links.get("websiteUrl") or "",
        "latest_file_id": int((latest_files[0] or {}).get("id") or 0) if latest_files else 0,
        "latest_file_name": (latest_files[0] or {}).get("fileName") or "" if latest_files else "",
        "categories": [c.get("name") for c in (m.get("categories") or []) if c.get("name")],
    }


def _norm_file(f: dict, mod_id: int = 0) -> dict:
    return {
        "id": int(f.get("id") or 0),
        "mod_id": int(f.get("modId") or mod_id or 0),
        "name": f.get("displayName") or f.get("fileName") or "",
        "file_name": f.get("fileName") or "",
        "version": f.get("displayName") or "",
        "size": int(f.get("fileLength") or 0),
        "date": (f.get("fileDate") or "")[:10],
        "downloads": int(f.get("downloadCount") or 0),
        "release_type": f.get("releaseType"),
        "download_url": f.get("downloadUrl") or "",
    }


def search(
    query: str,
    key: str,
    *,
    index: int = 0,
    page_size: int = 20,
    sort: str = "downloads",
    category_id: int = 0,
    game_version: str = "",
) -> dict:
    params = {
        "gameId": GAME_ID,
        "classId": CLASS_ID,
        "index": max(0, int(index)),
        "pageSize": min(50, max(1, int(page_size))),
        "sortField": SORT_FIELDS.get(sort, 6),
        "sortOrder": "desc",
        "searchFilter": (query or "").strip(),
    }
    if category_id:
        params["categoryId"] = int(category_id)
    if game_version:
        params["gameVersion"] = game_version

    data = _get("/mods/search", key, params)
    items = [_norm_mod(m) for m in (data.get("data") or []) if isinstance(m, dict)]
    paging = data.get("pagination") or {}
    return {
        "ok": True,
        "items": items,
        "index": int(paging.get("index") or index),
        "page_size": int(paging.get("pageSize") or page_size),
        "total": int(paging.get("totalCount") or 0),
    }


def get_mod(mod_id: int, key: str) -> dict:
    data = _get(f"/mods/{int(mod_id)}", key)
    item = data.get("data")
    if not isinstance(item, dict):
        return {"ok": False, "error": "CurseForge 没有返回这个模组"}
    return {"ok": True, "mod": _norm_mod(item)}


def files(mod_id: int, key: str, *, index: int = 0, page_size: int = 30) -> dict:
    data = _get(
        f"/mods/{int(mod_id)}/files",
        key,
        {"index": max(0, int(index)), "pageSize": min(50, max(1, int(page_size)))},
    )
    rows = [_norm_file(f, int(mod_id)) for f in (data.get("data") or []) if isinstance(f, dict)]
    rows.sort(key=lambda x: (x.get("date") or ""), reverse=True)
    return {"ok": True, "files": rows}


def cdn_url(file_id: int, file_name: str) -> str:
    """downloadUrl 为 null 时（作者禁止第三方分发）的标准 CDN 拼接。"""
    fid = int(file_id)
    return f"{CDN}/{fid // 1000}/{fid % 1000}/{quote(file_name or 'file.zip')}"


def download_url(mod_id: int, file_id: int, key: str, file_name: str = "") -> dict:
    """给一个可下载的直链 + 文件名。"""
    if file_id:
        data = _get(f"/mods/{int(mod_id)}/files/{int(file_id)}", key)
        f = data.get("data") or {}
        if isinstance(f, dict) and f:
            info = _norm_file(f, int(mod_id))
            url = info.get("download_url") or cdn_url(info["id"], info.get("file_name") or file_name)
            return {"ok": True, **info, "url": url, "direct": bool(info.get("download_url"))}
    # 没指定文件就取最新的
    latest = files(mod_id, key, page_size=50)
    if not latest.get("ok") or not latest.get("files"):
        return {"ok": False, "error": "这个模组还没有可用文件"}
    f = latest["files"][0]
    url = f.get("download_url") or cdn_url(f["id"], f.get("file_name") or file_name)
    return {"ok": True, **f, "url": url, "direct": bool(f.get("download_url"))}


def categories(key: str) -> dict:
    data = _get("/categories", key, {"gameId": GAME_ID, "classId": CLASS_ID})
    rows = [
        {"id": int(c.get("id") or 0), "name": c.get("name") or ""}
        for c in (data.get("data") or [])
        if isinstance(c, dict)
    ]
    rows.sort(key=lambda x: x["name"].lower())
    return {"ok": True, "categories": rows}


def validate(key: str) -> dict:
    try:
        data = _get("/games", key, {"index": 0, "pageSize": 1})
        return {"ok": True, "games": len(data.get("data") or [])}
    except CFError as e:
        return {"ok": False, "error": str(e)}