"""Nexus Mods API 客户端（v1）。

API Key 申请：https://www.nexusmods.com/users/myaccount?tab=api
注意：免费账号无法通过 API 直接下载文件，需要走 nxm:// 协议（用户在网页点击），
或使用 Premium 账号。
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any

import requests

from . import about

BASE = "https://api.nexusmods.com/v1"
GAME = "stardewvalley"
UA = f"StardewModManager/{about.APP_VERSION} (+local desktop app)"
# API 响应缓存上限（条）。按访问顺序淘汰最久未用的条目（L15）。
_CACHE_MAX = 96


class NexusError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class NexusClient:
    def __init__(self, api_key: str = ""):
        self.api_key = (api_key or "").strip()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept": "application/json"})
        self._cache: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
        self._cache_lock = threading.RLock()

    # ---------- 基础 ----------
    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise NexusError("未配置 Nexus API Key，请到设置页填写")
        return {"apikey": self.api_key}

    def _cache_get(self, key: str, ttl: int):
        if ttl <= 0:
            return False, None
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is None:
                return False, None
            ts, val = hit
            if time.monotonic() - ts < ttl:
                self._cache.move_to_end(key)
                return True, val
            self._cache.pop(key, None)
            return False, None

    def _cache_put(self, key: str, val: Any) -> None:
        with self._cache_lock:
            self._cache[key] = (time.monotonic(), val)
            self._cache.move_to_end(key)
            while len(self._cache) > _CACHE_MAX:
                self._cache.popitem(last=False)

    def _get(self, path: str, params: dict | None = None, ttl: int = 120) -> Any:
        url = f"{BASE}{path}"
        cache_key = url + repr(sorted((params or {}).items()))
        hit, val = self._cache_get(cache_key, ttl)
        if hit:
            return val
        try:
            r = self.session.get(url, headers=self._headers(), params=params, timeout=25)
        except requests.RequestException as e:
            raise NexusError(f"网络请求失败：{e}") from e
        if r.status_code == 401:
            raise NexusError("API Key 无效或已过期（401）", 401)
        if r.status_code == 429:
            raise NexusError("请求过于频繁，请稍后再试（429）", 429)
        if r.status_code == 404:
            raise NexusError("资源不存在（404）", 404)
        if not r.ok:
            raise NexusError(f"接口返回 {r.status_code}", r.status_code)
        try:
            data = r.json()
        except ValueError as e:
            raise NexusError("接口返回了非 JSON 内容") from e
        if ttl > 0:
            self._cache_put(cache_key, data)
        return data

    # ---------- 账号 ----------
    def validate_key(self) -> dict:
        d = self._get("/users/validate.json", ttl=0)
        return {
            "ok": True,
            "name": d.get("name", ""),
            "is_premium": bool(d.get("is_premium")),
            "is_supporter": bool(d.get("is_supporter")),
        }

    # ---------- 浏览 ----------
    def trending(self, period: str = "week") -> list[dict]:
        d = self._get(f"/games/{GAME}/mods/trending.json", {"period": period})
        return [self._brief(m) for m in d] if isinstance(d, list) else []

    def latest_added(self) -> list[dict]:
        d = self._get(f"/games/{GAME}/mods/latest_added.json")
        return [self._brief(m) for m in d] if isinstance(d, list) else []

    def latest_updated(self) -> list[dict]:
        d = self._get(f"/games/{GAME}/mods/latest_updated.json")
        return [self._brief(m) for m in d] if isinstance(d, list) else []

    def search(self, query: str, count: int = 20) -> list[dict]:
        """Nexus v1 没有官方搜索接口，用 latest_updated 拉一页再本地过滤。"""
        q = (query or "").strip().lower()
        pool = self.latest_updated()
        if not q:
            return pool[:count]
        hits = [
            m
            for m in pool
            if q in (m.get("name") or "").lower()
            or q in (m.get("summary") or "").lower()
            or q in (m.get("author") or "").lower()
        ]
        return hits[:count]

    def mod_detail(self, mod_id: int) -> dict:
        d = self._get(f"/games/{GAME}/mods/{mod_id}.json")
        return {
            "mod_id": d.get("mod_id"),
            "name": d.get("name", ""),
            "summary": d.get("summary", ""),
            "description": d.get("description", ""),
            "version": d.get("version", ""),
            "author": d.get("author", ""),
            "uploaded_by": d.get("uploaded_by", ""),
            "picture_url": d.get("picture_url", ""),
            "mod_downloads": d.get("mod_downloads", 0),
            "mod_unique_downloads": d.get("mod_unique_downloads", 0),
            "endorsement_count": d.get("endorsement_count", 0),
            "created_time": d.get("created_time", ""),
            "updated_time": d.get("updated_time", ""),
            "category_id": d.get("category_id"),
            "contains_adult_content": bool(d.get("contains_adult_content")),
            "allow_direct_download": bool(d.get("allow_direct_download")),
            "nexus_url": f"https://www.nexusmods.com/{GAME}/mods/{mod_id}",
        }

    def files(self, mod_id: int) -> list[dict]:
        d = self._get(f"/games/{GAME}/mods/{mod_id}/files.json")
        out = []
        for f in (d.get("files") or []):
            out.append(
                {
                    "file_id": f.get("file_id"),
                    "name": f.get("name", ""),
                    "version": f.get("version", ""),
                    "category_name": f.get("category_name", ""),
                    "file_name": f.get("file_name", ""),
                    "size_kb": f.get("size_kb", 0),
                    "uploaded_time": f.get("uploaded_time", ""),
                    "is_primary": bool(f.get("is_primary")),
                    "description": (f.get("description") or "")[:300],
                }
            )
        # 主文件置顶，其余按上传时间倒序（最新的在前）
        out.sort(key=lambda x: x.get("uploaded_time") or "", reverse=True)
        out.sort(key=lambda x: 0 if x.get("is_primary") else 1)
        return out

    # ---------- 下载 ----------
    def download_link(self, mod_id: int, file_id: int) -> list[dict]:
        """仅 Premium 账号可用。返回 [{name, short_name, URI}]。"""
        d = self._get(
            f"/games/{GAME}/mods/{mod_id}/files/{file_id}/download_link.json", ttl=0
        )
        return d if isinstance(d, list) else []

    @staticmethod
    def parse_nxm(url: str) -> dict | None:
        """nxm://stardewvalley/mods/1234/files/5678?key=..&expires=..

        返回 {game, mod_id, file_id, key, expires} 或 None。
        """
        if not url or not url.lower().startswith("nxm://"):
            return None
        try:
            rest = url[len("nxm://"):]
            path_part, _, query = rest.partition("?")
            parts = [p for p in path_part.split("/") if p]
            if len(parts) < 4:
                return None
            game = parts[0]
            mod_id = int(parts[2])
            file_id = int(parts[4]) if len(parts) >= 5 else 0
            params: dict[str, str] = {}
            for kv in query.split("&"):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    params[k] = v
            return {
                "game": game,
                "mod_id": mod_id,
                "file_id": file_id,
                "key": params.get("key", ""),
                "expires": params.get("expires", ""),
            }
        except (ValueError, IndexError):
            return None

    def nxm_download_links(self, parsed: dict) -> list[dict]:
        """用网页点击产生的一次性 key 换取下载地址（免费账号可用）。"""
        if not parsed:
            raise NexusError("nxm 链接无效")
        params = {"key": parsed["key"], "expires": parsed["expires"]}
        d = self._get(
            f"/games/{parsed['game']}/mods/{parsed['mod_id']}/files/{parsed['file_id']}/download_link.json",
            params,
            ttl=0,
        )
        return d if isinstance(d, list) else []

    # ---------- 内部 ----------
    @staticmethod
    def _brief(m: dict) -> dict:
        return {
            "mod_id": m.get("mod_id"),
            "name": m.get("name", ""),
            "summary": m.get("summary", ""),
            "version": m.get("version", ""),
            "author": m.get("author", ""),
            "picture_url": m.get("picture_url", ""),
            "mod_downloads": m.get("mod_downloads", 0),
            "endorsement_count": m.get("endorsement_count", 0),
            "updated_time": m.get("updated_time", ""),
            "nexus_url": f"https://www.nexusmods.com/{GAME}/mods/{m.get('mod_id')}",
        }


# ===================== v2 GraphQL（浏览/搜索，无需 API Key）=====================
GRAPHQL_URL = "https://api.nexusmods.com/v2/graphql"

_MODS_GQL = """
query($filter: ModsFilter, $sort: [ModsSort!], $off: Int, $cnt: Int) {
  mods(filter: $filter, sort: $sort, offset: $off, count: $cnt) {
    totalCount
    nodes {
      modId name summary version author pictureUrl thumbnailUrl thumbnailLargeUrl
      downloads endorsements updatedAt createdAt adultContent category
    }
  }
}
"""

_MOD_DETAIL_GQL = """
query($modId: ID!, $gameId: ID!) {
  mod(modId: $modId, gameId: $gameId) {
    modId name summary description version author pictureUrl thumbnailUrl thumbnailLargeUrl
    downloads endorsements fileSize createdAt updatedAt adultContent category
    uploader { name }
    tags { name }
    status
    directDownloadEnabled
  }
}
"""

SORT_KEYS = {
    "downloads": "downloads",
    "endorsements": "endorsements",
    "updated": "updatedAt",
    "new": "createdAt",
    "name": "name",
}


class NexusV2:
    """Nexus v2 GraphQL 客户端。查询类接口不需要 API Key。"""

    def __init__(self, api_key: str = ""):
        self.api_key = (api_key or "").strip()
        self.session = requests.Session()
        headers = {"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["apikey"] = self.api_key
        self.session.headers.update(headers)
        self._cache: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
        self._cache_lock = threading.RLock()
        self._cache_max = _CACHE_MAX
        self._game_id: int | None = None

    def _post(self, query: str, variables: dict, ttl: int = 120) -> dict:
        ck = hashlib.sha1((query + repr(sorted(variables.items()))).encode("utf-8")).hexdigest()
        if ttl > 0:
            with self._cache_lock:
                hit = self._cache.get(ck)
                if hit is not None:
                    ts, val = hit
                    if time.monotonic() - ts < ttl:
                        self._cache.move_to_end(ck)
                        return val
                    self._cache.pop(ck, None)
        try:
            r = self.session.post(GRAPHQL_URL, json={"query": query, "variables": variables}, timeout=30)
        except requests.RequestException as e:
            raise NexusError(f"网络请求失败：{e}") from e
        if not r.ok:
            raise NexusError(f"GraphQL 接口返回 {r.status_code}", r.status_code)
        try:
            d = r.json()
        except ValueError as e:
            raise NexusError("接口返回了非 JSON 内容") from e
        if isinstance(d.get("errors"), list) and d["errors"]:
            msg = str(d["errors"][0].get("message", ""))[:200]
            raise NexusError(f"Nexus 返回错误：{msg}")
        data = d.get("data") or {}
        if ttl > 0:
            with self._cache_lock:
                self._cache[ck] = (time.monotonic(), data)
                self._cache.move_to_end(ck)
                # 除游戏 ID 那条长 TTL 条目外，其余按条数封顶
                while len(self._cache) > self._cache_max + 1:
                    self._cache.popitem(last=False)
        return data

    def game_id(self) -> int:
        if self._game_id:
            return self._game_id
        with self._cache_lock:
            if self._game_id:
                return self._game_id
        d = self._post(
            '{ game(domainName: "stardewvalley") { id name } }', {}, ttl=86400
        )
        g = d.get("game") or {}
        self._game_id = int(g.get("id") or 1303)
        return self._game_id

    def browse(
        self,
        query: str = "",
        sort: str = "downloads",
        offset: int = 0,
        count: int = 24,
        include_adult: bool = False,
        category: str = "",
    ) -> dict:
        flt: dict[str, Any] = {"gameDomainName": [{"value": GAME, "op": "EQUALS"}]}
        q = (query or "").strip()
        if q:
            flt["nameStemmed"] = [{"value": q, "op": "MATCHES"}]
        if not include_adult:
            flt["adultContent"] = [{"value": False, "op": "EQUALS"}]
        if category:
            flt["categoryName"] = [{"value": category, "op": "EQUALS"}]

        sort_key = SORT_KEYS.get(sort, "downloads")
        sort_arg = [{sort_key: {"direction": "DESC"}}]

        data = self._post(
            _MODS_GQL,
            {"filter": flt, "sort": sort_arg, "off": int(offset), "cnt": int(count)},
            ttl=90,
        )
        m = data.get("mods") or {}
        nodes = m.get("nodes") or []
        return {
            "total": int(m.get("totalCount") or 0),
            "offset": int(offset),
            "count": len(nodes),
            "items": [self._norm(n) for n in nodes],
        }

    def detail(self, mod_id: int) -> dict:
        gid = self.game_id()
        d = self._post(_MOD_DETAIL_GQL, {"modId": str(mod_id), "gameId": str(gid)}, ttl=180)
        m = d.get("mod")
        if not m:
            raise NexusError("找不到这个 mod")
        out = self._norm(m)
        out["description"] = (m.get("description") or "")[:6000]
        out["file_size"] = m.get("fileSize")
        out["status"] = m.get("status")
        out["tags"] = [t.get("name") for t in (m.get("tags") or []) if t.get("name")]
        up = m.get("uploader") or {}
        out["uploader"] = up.get("name") or ""
        return out

    @staticmethod
    def _norm(m: dict) -> dict:
        mid = m.get("modId")
        return {
            "mod_id": int(mid) if mid is not None else 0,
            "name": m.get("name") or "",
            "summary": (m.get("summary") or "").strip(),
            "version": m.get("version") or "",
            "author": m.get("author") or "",
            "picture_url": m.get("thumbnailLargeUrl") or m.get("pictureUrl") or "",
            "thumb_url": m.get("thumbnailUrl") or m.get("pictureUrl") or "",
            "mod_downloads": int(m.get("downloads") or 0),
            "endorsement_count": int(m.get("endorsements") or 0),
            "updated_time": m.get("updatedAt") or "",
            "created_time": m.get("createdAt") or "",
            "adult": bool(m.get("adultContent")),
            "category": m.get("category") or "",
            "nexus_url": f"https://www.nexusmods.com/{GAME}/mods/{mid}",
        }
