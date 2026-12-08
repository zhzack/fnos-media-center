"""Acquire domain application service unifying search, download, config, history, and library tools."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

from media_core.codes import extract_codes_from_text
from spatial_album.acquire.aria2_client import Aria2Client, default_download_dir
from spatial_album.acquire.config import AcquireConfigStore, test_indexer_connection
from spatial_album.acquire.kazumi_engine import KazumiEngine, KazumiRuleStore
from spatial_album.acquire.qb_client import fetch_qb_tasks, push_to_qbittorrent, qb_task_action, test_qb_connection
from spatial_album.acquire.routing import list_routing_presets
from spatial_album.acquire.torrserver_client import (
    build_torrserver_stream_url,
    drop_torrserver_torrent,
    get_torrserver_info,
    list_torrserver_torrents,
    prepare_torrserver_stream,
    test_torrserver_connection,
)
from spatial_album.acquire.search_jav import (
    JavMagnetSearcher,
    TrackerVerifier,
    classify_input,
    fetch_url_html,
    serialize_jav_torrent,
    verify_trackers_batch,
)
from spatial_album.acquire.search_movie import MovieSearchEngine, serialize_movie_torrent
from spatial_album.acquire.tools import (
    append_download_history,
    clean_junk_dir,
    compare_videos_delete,
    compare_videos_scan,
    get_storage_paths,
    read_history_csv,
)
from spatial_album.cinema.contract import CinemaQuery

logger = logging.getLogger("spatial_album.acquire.service")


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class AcquireService:
    """In-process Media Hub service replacing standalone 8090 endpoints."""

    def __init__(
        self,
        data_dir: Path,
        *,
        settings_getter: Callable[[], dict[str, Any]] | None = None,
        settings_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        cinema_query: CinemaQuery | None = None,
        task_mgr: Any = None,
        legacy_dir: Path | None = None,
        rescan_fn: Callable[[], Any] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self._settings_getter = settings_getter or (lambda: {})
        self._settings_updater = settings_updater or (lambda patch: dict(patch))
        self._cinema_query = cinema_query
        self._task_mgr = task_mgr
        self._rescan_fn = rescan_fn
        self.config_store = AcquireConfigStore(self.data_dir, legacy_dir=legacy_dir)
        self.history_dir = self.config_store.history_dir
        self.downloads_dir = self.data_dir / "acquire_downloads"
        self.aria2 = Aria2Client(
            torrents_dir=self.data_dir / "acquire_torrents",
            fallback_download_dir=self.downloads_dir,
        )
        self.kazumi_store = KazumiRuleStore(self.data_dir)
        self.kazumi_engine = KazumiEngine(self.kazumi_store, proxy_getter=self._resolve_search_proxy)
        self._org_lock = threading.Lock()
        self._org_history_file = self.history_dir / "organize_tasks.json"
        self.config_store.import_legacy_if_needed()

    def _is_hide_jav(self, override: bool | None = None) -> bool:
        if override is not None:
            return bool(override)
        try:
            return bool(self._settings_getter().get("hide_jav", False))
        except Exception as exc:
            logger.debug("Failed reading hide_jav setting: %s", exc)
            return False

    def _resolve_search_proxy(self) -> str:
        cfg = self.config_store.load()
        return str((cfg.get("search") or {}).get("proxy") or self._app_settings().get("http_proxy") or "").strip()

    def _app_settings(self) -> dict[str, Any]:
        try:
            res = self._settings_getter()
            return res if isinstance(res, dict) else {}
        except Exception as exc:
            logger.debug("Failed reading app settings: %s", exc)
            return {}

    def get_paths(self, *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        roots = self._cinema_query.list_library_roots() if self._cinema_query is not None else []
        return {"success": True, "paths": get_storage_paths(roots, self.downloads_dir, exclude_jav=hide_jav)}

    def get_aria2_tasks(self) -> dict[str, Any]:
        return self.aria2.get_tasks()

    def get_qb_tasks(self, *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        cfg = self.config_store.load(hide_jav=hide_jav)
        return fetch_qb_tasks(cfg.get("qbittorrent", {}), exclude_jav=hide_jav)

    def get_history(self, *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        org_state = self.get_organize_tasks(exclude_jav=hide_jav)
        return {
            "success": True,
            "movies": read_history_csv(self.history_dir / "movie_history.csv")[-50:][::-1],
            "javs": [] if hide_jav else read_history_csv(self.history_dir / "all_history.csv")[-50:][::-1],
            "organize_tasks": org_state.get("history", []),
        }

    def get_history_magnets(self, *, exclude_jav: bool | None = None) -> dict[str, Any]:
        if self._is_hide_jav(exclude_jav):
            return {"success": True, "current_magnets": [], "all_magnets": [], "count": 0}

        def _lines(p: Path) -> list[str]:
            if not p.is_file():
                return []
            return [ln.strip() for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]

        cur = _lines(self.history_dir / "magnets.txt")
        all_m = _lines(self.history_dir / "all_magnets_history.txt")
        return {"success": True, "current_magnets": cur, "all_magnets": all_m[-200:][::-1], "count": len(all_m)}

    def history_archive(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        item_type = str(payload.get("type", "movie") or "movie").lower()
        items = payload.get("items") or []
        if not isinstance(items, list) or not items:
            return {"success": False, "error": "没有可归档的磁力条目"}
        if item_type == "jav" and hide_jav:
            return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
        for it in items:
            if isinstance(it, dict):
                append_download_history(self.history_dir, {**it, "type": item_type}, exclude_jav=hide_jav)
        magnets = [str(it.get("magnet", "")).strip() for it in items if isinstance(it, dict) and it.get("magnet")]
        if magnets:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            (self.history_dir / "magnets.txt").write_text("\n".join(magnets) + "\n", encoding="utf-8")
        return {"success": True, "archived": len(items), "magnets_count": len(magnets)}

    def get_config(self) -> dict[str, Any]:
        return {"success": True, "config": self.config_store.load(hide_jav=self._is_hide_jav())}

    def get_routing(self, *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        cfg = self.config_store.load(hide_jav=hide_jav)
        return {
            "success": True,
            **list_routing_presets(hide_jav=hide_jav),
            "default_downloader": str((cfg.get("downloader") or {}).get("default") or "aria2"),
        }

    def save_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        patch = payload.get("patch")
        if isinstance(patch, dict) and patch:
            if "hide_jav" in patch:
                self._settings_updater({"hide_jav": bool(patch["hide_jav"])})
            updated = self.config_store.patch(patch)
            updated["hide_jav"] = self._is_hide_jav()
            return {"success": True, "config": updated}
        new_cfg = payload.get("config")
        if isinstance(new_cfg, dict) and new_cfg:
            if "hide_jav" in new_cfg:
                self._settings_updater({"hide_jav": bool(new_cfg["hide_jav"])})
            saved = self.config_store.save(new_cfg)
            saved["hide_jav"] = self._is_hide_jav()
            return {"success": True, "config": saved}
        return {"success": False, "error": "无效的配置参数"}

    def test_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(payload.get("indexer", "")).strip().lower()
        if key == "qbittorrent":
            ok, latency, msg = test_qb_connection(
                {
                    "host": str(payload.get("url") or payload.get("host") or ""),
                    "username": str(payload.get("username") or "admin"),
                    "password": str(payload.get("password") or ""),
                }
            )
            return {"success": True, "reachable": ok, "latency": latency, "msg": msg}
        if key == "torrserver":
            ok, latency, msg = test_torrserver_connection({"host": str(payload.get("url") or payload.get("host") or "")})
            return {"success": True, "reachable": ok, "latency": latency, "msg": msg}
        ok, latency, msg = test_indexer_connection(
            key,
            str(payload.get("url", "")),
            str(payload.get("proxy", "")),
            api_key=str(payload.get("api_key", "") or "").strip(),
        )
        return {"success": True, "reachable": ok, "latency": latency, "msg": msg}

    def search(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        if not query:
            return {"success": False, "error": "搜索内容不能为空！"}

        hide_jav = self._is_hide_jav(exclude_jav)
        search_type = str(payload.get("type", "auto") or "auto").strip().lower()
        explicit_sources = payload.get("sources") if isinstance(payload.get("sources"), list) else None
        prefer_zh = bool(payload.get("chinese", False))
        prefer_un = bool(payload.get("uncensored", False))
        res_filter = payload.get("res")
        min_seeds = _as_int(payload.get("min_seeds", 1), 1)
        sort_mode = str(payload.get("sort", "smart") or "smart")
        verify_trackers = bool(payload.get("verify_trackers", False))

        cfg = self.config_store.load(hide_jav=hide_jav)
        app_cfg = self._app_settings()
        proxy = str(cfg.get("search", {}).get("proxy") or app_cfg.get("http_proxy") or "")

        if hide_jav and search_type in ("jav", "anime_adult"):
            return {"success": False, "error": "当前已开启隐藏 JAV/成人向内容"}

        detected_type = "movie"
        routing_category = search_type if search_type in ("anime_airing", "anime_archive", "anime_adult", "movie", "audio_other") else "movie"
        extracted_codes: list[str] = []
        if search_type == "jav":
            detected_type = "jav"
        elif search_type in ("movie", "anime_airing", "anime_archive", "anime_adult", "audio_other"):
            detected_type = "movie"
        else:
            cat, tokens = classify_input(query)
            if cat == "url":
                if hide_jav:
                    return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
                html, status = fetch_url_html(tokens[0], proxy=proxy or None)
                if status == 403 or (html and ("Just a moment..." in html or "challenges.cloudflare.com" in html)):
                    return {
                        "success": False,
                        "blocked": True,
                        "error": "目标网页开启了 Cloudflare 人机验证 (HTTP 403)，请使用「番号嗅探」粘贴网页文本或控制台脚本提取",
                    }
                if not html:
                    return {"success": False, "error": "网页请求失败，未获取到有效内容"}
                extracted_codes = extract_codes_from_text(html)[:15]
                if not extracted_codes:
                    return {"success": False, "error": "未能从该网页提取到有效番号"}
                detected_type = "jav"
            elif cat in ("jav", "jav_batch"):
                detected_type = "jav"
            else:
                routing_category = "auto"

        if detected_type == "jav":
            if hide_jav:
                return {"success": False, "error": "当前已开启隐藏 JAV 内容，已屏蔽番号检索"}
            searcher = JavMagnetSearcher(cfg, proxy=proxy or None)
            codes = extracted_codes or [t.strip().upper() for t in re.split(r"[\s,;]+", query) if t.strip()]
            raw_items = []
            for code in (codes[:15] or [query]):
                raw_items.extend(searcher.search_code(code))
            sorted_items = searcher.score_and_sort(raw_items, prefer_zh=prefer_zh, prefer_un=prefer_un)
            if verify_trackers and sorted_items:
                for it in sorted_items[:5]:
                    res = TrackerVerifier.scrape_hash(it.info_hash)
                    if res:
                        it.verified_seeds, _, it.verified_leechers = res
            results = [serialize_jav_torrent(it) for it in sorted_items]
            out: dict[str, Any] = {"success": True, "type": "jav", "query": query, "count": len(results), "results": results}
            if extracted_codes:
                out["extracted_codes"] = extracted_codes
            return out

        tmdb_key = str(app_cfg.get("tmdb_api_key") or os.environ.get("TMDB_API_KEY", "")).strip()
        engine = MovieSearchEngine(cfg, proxy=proxy or None, tmdb_api_key=tmdb_key)
        items, meta = engine.search_all(
            query=query,
            prefer_zh=prefer_zh,
            resolution_filter=res_filter,
            min_seeds=min_seeds,
            sort_mode=sort_mode,
            category=routing_category,
            sources=explicit_sources,
            hide_jav=hide_jav,
        )
        results = [serialize_movie_torrent(it) for it in items]
        return {
            "success": True,
            "type": "movie",
            "query": query,
            "meta": meta,
            "count": len(results),
            "has_chinese": any(it.is_chinese for it in items),
            "prefer_chinese": prefer_zh,
            "results": results,
        }

    def verify_trackers(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_hashes = payload.get("hashes") or []
        if not isinstance(raw_hashes, list) or not raw_hashes:
            return {"success": False, "error": "缺少待校验的 info_hash 列表"}
        return {"success": True, "stats": verify_trackers_batch(raw_hashes)}

    def download(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        magnet = str(payload.get("magnet", "")).strip()
        title = str(payload.get("title", "")).strip()
        save_dir = str(payload.get("dir", "")).strip() or default_download_dir(self.downloads_dir)
        torrent_url = str(payload.get("torrent_url", "") or "").strip()
        if not magnet and not torrent_url:
            return {"success": False, "error": "磁力链接不能为空"}
        if hide_jav and str(payload.get("type", "") or "").lower() == "jav":
            return {"success": False, "error": "当前已开启隐藏 JAV 内容"}

        cfg = self.config_store.load(hide_jav=hide_jav)
        proxy = str(cfg.get("search", {}).get("proxy") or self._app_settings().get("http_proxy") or "")
        explicit_client = str(payload.get("client") or "").strip().lower()
        target_client = explicit_client or str((cfg.get("downloader") or {}).get("default") or "aria2").strip().lower()
        res: dict[str, Any] = {}

        if target_client in ("qb", "qbittorrent"):
            qb_cfg = cfg.get("qbittorrent", {})
            raw_cat = str(payload.get("type") or qb_cfg.get("category") or "Movie")
            qb_cat = "Bangumi" if raw_cat.lower() == "anime" else ("Movie" if hide_jav and raw_cat.lower() == "jav" else raw_cat)
            ok_qb = push_to_qbittorrent(
                [magnet] if magnet else [],
                host=str(qb_cfg.get("host") or "http://127.0.0.1:8080"),
                username=str(qb_cfg.get("username") or "admin"),
                password=str(qb_cfg.get("password") or "adminadmin"),
                category=qb_cat,
                savepath=save_dir,
                sequential=bool(payload.get("sequential", True)),
                first_last_prio=True,
                torrent_url=torrent_url,
                proxy=proxy,
            )
            if ok_qb:
                gid_val = str(payload.get("hash") or "").upper() or f"qb_{int(time.time() * 1000)}"
                res = {"success": True, "gid": gid_val, "client": "qb", "dir": save_dir}
            elif explicit_client:
                return {"success": False, "error": "推送至 qBittorrent 失败，请检查 WebUI 连通性与配置"}
            else:
                logger.warning("Default qBittorrent push failed for %s, falling back to Aria2", title or magnet[:48])

        if not res:
            if torrent_url:
                res = self.aria2.add_torrent_or_uri(
                    magnet=magnet,
                    save_dir=save_dir,
                    title=title,
                    torrent_url=torrent_url,
                    code=str(payload.get("code", "") or ""),
                    proxy=proxy,
                )
            else:
                res = self.aria2.add_uri(magnet=magnet, save_dir=save_dir, title=title)
            if isinstance(res, dict) and "client" not in res:
                res["client"] = "aria2"

        if res.get("success") and (payload.get("type") or payload.get("record_history")):
            append_download_history(self.history_dir, payload, exclude_jav=hide_jav)
        return res

    def qb_push(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        magnets = payload.get("magnets")
        if isinstance(magnets, str):
            magnets = [magnets]
        elif not isinstance(magnets, list):
            single = str(payload.get("magnet", "") or "").strip()
            magnets = [single] if single else []
        clean_magnets = [str(m).strip() for m in magnets if str(m).strip()]
        if not clean_magnets:
            return {"success": False, "error": "磁力链接不能为空"}

        qb_cfg = self.config_store.load(hide_jav=hide_jav).get("qbittorrent", {})
        host = str(payload.get("host") or qb_cfg.get("host") or "http://127.0.0.1:8080").strip()
        username = str(payload.get("username") or qb_cfg.get("username") or "admin")
        password = str(payload.get("password") or qb_cfg.get("password") or "adminadmin")
        default_cat = "Movie" if hide_jav else str(qb_cfg.get("category") or "Movie")
        category = str(payload.get("category") or default_cat)
        if hide_jav and category.lower() == "jav":
            category = "Movie"
        savepath = str(payload.get("savepath") or payload.get("dir") or "").strip()
        torrent_url = str(payload.get("torrent_url") or "").strip()
        tags = str(payload.get("tags") or "").strip()
        seq = bool(payload.get("sequential", True))
        proxy = str(self.config_store.load(hide_jav=hide_jav).get("search", {}).get("proxy") or self._app_settings().get("http_proxy") or "")

        ok = push_to_qbittorrent(
            clean_magnets,
            host=host,
            username=username,
            password=password,
            category=category,
            savepath=savepath,
            sequential=seq,
            first_last_prio=True,
            tags=tags,
            torrent_url=torrent_url,
            proxy=proxy,
        )
        if ok:
            return {"success": True, "count": len(clean_magnets), "host": host, "category": category}
        return {"success": False, "error": f"推送 qBittorrent ({host}) 失败，请检查 WebUI 地址与账号密码"}

    def task_action(self, action: str, gid: str) -> dict[str, Any]:
        return self.aria2.task_action(str(action or ""), str(gid or ""))

    def qb_task_action(self, action: str, torrent_hash: str, *, delete_files: bool = False) -> dict[str, Any]:
        cfg = self.config_store.load()
        return qb_task_action(cfg.get("qbittorrent", {}), action, torrent_hash, delete_files=delete_files)

    def clean_junk(self, payload: dict[str, Any]) -> dict[str, Any]:
        return clean_junk_dir(str(payload.get("dir", "")).strip(), dry_run=bool(payload.get("dry_run", True)))

    def compare_videos_scan(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        dirs = payload.get("dirs") or []
        if not isinstance(dirs, list) or not dirs:
            return {"success": False, "error": "请至少选择一个要扫描查重的目录"}
        clean_dirs = [str(d).strip() for d in dirs if str(d).strip()]
        missing = [d for d in clean_dirs if not os.path.exists(d)]
        if missing:
            return {"success": False, "error": f"目录不存在: {', '.join(missing)}"}
        return compare_videos_scan(
            clean_dirs,
            include_non_jav=bool(payload.get("include_non_jav", True)),
            exclude_jav=self._is_hide_jav(exclude_jav),
        )

    def compare_videos_delete(self, payload: dict[str, Any]) -> dict[str, Any]:
        paths = payload.get("paths") or []
        roots = payload.get("roots") or []
        if not isinstance(paths, list) or not paths:
            return {"success": False, "error": "未选择待清理的视频文件"}
        if not isinstance(roots, list) or not roots:
            return {"success": False, "error": "缺少根目录边界参数 roots"}
        return compare_videos_delete([str(p) for p in paths], [str(r) for r in roots])

    def parse_codes(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        if self._is_hide_jav(exclude_jav):
            return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
        text = str(payload.get("text", "") or "")
        url = str(payload.get("url", "") or "").strip()
        if not text and not url:
            return {"success": False, "error": "文本或内容不能为空"}
        if not url and text.strip().startswith(("http://", "https://")) and "\n" not in text.strip() and " " not in text.strip():
            url = text.strip()
        if url:
            proxy = str(self.config_store.load().get("search", {}).get("proxy") or self._app_settings().get("http_proxy") or "")
            html, status = fetch_url_html(url, proxy=proxy or None)
            if status == 403 or (html and ("Just a moment..." in html or "challenges.cloudflare.com" in html)):
                return {
                    "success": False,
                    "blocked": True,
                    "error": "目标网页开启了 Cloudflare 验证盾 (HTTP 403)，请在浏览器 Ctrl+A / Ctrl+C 或运行控制台脚本后粘贴到上方文本框",
                }
            if not html:
                return {"success": False, "error": f"抓取网页失败 (HTTP {status or '超时'})"}
            text = html
        codes = extract_codes_from_text(text)
        return {"success": True, "count": len(codes), "codes": codes}

    def refresh_feiniu(self) -> dict[str, Any]:
        if self._rescan_fn is not None:
            if self._task_mgr is not None:
                self._task_mgr.submit("movie_scan", "刷新影视库索引", lambda _ctx: self._rescan_fn() or {"ok": True}, total=1)
            else:
                threading.Thread(target=self._rescan_fn, daemon=True).start()
        return {"success": True, "message": "影视库重新扫描任务已下发"}

    def _load_org_history(self) -> list[dict[str, Any]]:
        if not self._org_history_file.is_file():
            return []
        try:
            data = json.loads(self._org_history_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception as exc:
            logger.debug("Failed loading organize history %s: %s", self._org_history_file, exc)
            return []

    def get_organize_tasks(self, *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        with self._org_lock:
            hist = self._load_org_history()
        if hide_jav:
            hist = [t for t in hist if t.get("category") != "jav"]
        return {"success": True, "active_task": None, "history": hist[-30:][::-1]}

    def get_organize_task_logs(self, task_id: str) -> tuple[dict[str, Any], int]:
        for t in self._load_org_history():
            if t.get("task_id") == task_id:
                return {"success": True, "task": t}, 200
        return {"success": False, "error": "未找到指定整理任务"}, 404

    def organize_and_scrape(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        hide_jav = self._is_hide_jav(exclude_jav)
        target_dir = str(payload.get("dir", "")).strip()
        cat = str(payload.get("category", "movie") or "movie")
        if hide_jav and cat.lower() == "jav":
            return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
        if not target_dir or not os.path.exists(target_dir):
            return {"success": False, "error": f"目标目录不存在: {target_dir}"}
        task_id = f"org_{int(time.time() * 1000)}"
        if self._rescan_fn is not None and not bool(payload.get("dry_run", False)):
            if self._task_mgr is not None:
                res = self._task_mgr.submit(
                    "jav_organize" if cat.lower() == "jav" else "movie_scan",
                    f"整理扫描 {target_dir}",
                    lambda _ctx: self._rescan_fn() or {"ok": True},
                    total=1,
                )
                task_id = str(res.get("task_id") or task_id)
            else:
                threading.Thread(target=self._rescan_fn, daemon=True).start()
        return {"success": True, "task_id": task_id, "message": f"已触发目录 {target_dir} 入库刷新任务"}

    def cron_organize(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        mode = str(payload.get("mode", "all") or "all").lower()
        if self._is_hide_jav(exclude_jav) and mode == "jav":
            return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
        return self.refresh_feiniu()

    def get_torrserver_status(self) -> dict[str, Any]:
        cfg = self.config_store.load()
        return list_torrserver_torrents(cfg.get("torrserver", {}))

    def torrserver_prepare(self, payload: dict[str, Any], *, exclude_jav: bool | None = None) -> dict[str, Any]:
        if self._is_hide_jav(exclude_jav) and str(payload.get("type", "") or "").lower() in ("jav", "anime_adult"):
            return {"success": False, "error": "当前已开启隐藏成人向内容"}
        cfg = self.config_store.load()
        app_cfg = self._app_settings()
        proxy = str((cfg.get("search") or {}).get("proxy") or app_cfg.get("http_proxy") or "")
        return prepare_torrserver_stream(
            cfg.get("torrserver", {}),
            magnet=str(payload.get("magnet") or "").strip(),
            torrent_url=str(payload.get("torrent_url") or "").strip(),
            title=str(payload.get("title") or "").strip(),
            poster=str(payload.get("poster") or "").strip(),
            proxy=proxy,
        )

    def torrserver_info(self, info_hash: str) -> dict[str, Any]:
        cfg = self.config_store.load()
        return get_torrserver_info(cfg.get("torrserver", {}), info_hash)

    def torrserver_drop(self, info_hash: str) -> dict[str, Any]:
        cfg = self.config_store.load()
        return drop_torrserver_torrent(cfg.get("torrserver", {}), info_hash)

    def torrserver_stream_url(self, info_hash: str, file_index: int = 1) -> str:
        cfg = self.config_store.load()
        return build_torrserver_stream_url(cfg.get("torrserver", {}), info_hash, file_index)
