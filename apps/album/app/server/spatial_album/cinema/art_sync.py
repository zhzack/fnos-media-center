"""海报/背景图的"取新不丢旧"同步、防盗链请求头与仅补封面保存逻辑。

- `sync_art`：能下就下，下不下来就把已有的那份写回去，绝不让失败刮削删掉旧图；
- `artwork_request_headers` / `artwork_candidate_urls`：为豆瓣 / DMM / Bangumi 自动补齐
  `Referer` 防盗链头并优先拉豆瓣高清图 `l_ratio_poster`；
- `save_movie_artwork`：仅写入 `poster.jpg` / `fanart.jpg` 并刷新 DB 封面字段，**绝不改动已有 NFO**。
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from media_asset import extract_video_frame_jpeg
from spatial_album.platform.db import open_sqlite

_DEFAULT_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36"


def unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def artwork_request_headers(url: str) -> dict[str, str]:
    """按图床域名自动补充防盗链 Referer，避免豆瓣/DMM/Bangumi 返回 403。"""
    headers = {"User-Agent": _DEFAULT_UA}
    host = (urlparse(str(url or "")).hostname or "").lower()
    if host.endswith("doubanio.com") or host.endswith("douban.com"):
        headers["Referer"] = "https://movie.douban.com/"
    elif host.endswith("dmm.co.jp") or host.endswith("r18.dev"):
        headers["Referer"] = "https://www.dmm.co.jp/"
    elif host.endswith("bgm.tv"):
        headers["Referer"] = "https://bgm.tv/"
    return headers


def artwork_candidate_urls(url: str) -> list[str]:
    """生成下载候选 URL：豆瓣 `s_ratio_poster` 优先尝试升级为高清 `l_ratio_poster`。"""
    raw = str(url or "").strip()
    if not raw:
        return []
    urls: list[str] = []
    if "doubanio.com" in raw and "/s_ratio_poster/" in raw:
        urls.append(raw.replace("/s_ratio_poster/", "/l_ratio_poster/"))
    urls.append(raw)
    return urls


def sync_art(
    url: str,
    dest: Path,
    *,
    fetch: Callable[[str, Path, str], bool],
    kept: dict[Path, bytes],
    cache_subdir: str,
) -> bool:
    """`fetch(url, dest, cache_subdir)` 成功即 True；失败则回填 `kept[dest]`。"""
    ok = fetch(url, dest, cache_subdir) if url else False
    if ok:
        return True
    if dest.is_file():
        unlink_quiet(dest)
    if dest in kept:
        dest.write_bytes(kept[dest])
        return True
    return False


def _decode_b64_image(payload: str) -> bytes:
    raw = str(payload or "").strip()
    if not raw:
        return b""
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=False)
    except (ValueError, OSError):
        return b""
    return data if len(data) > 512 else b""


def save_movie_artwork(
    movie_store: Any,
    movie_id: int,
    folder: Path,
    video_path: Path,
    *,
    is_root_file: bool,
    poster_url: str = "",
    fanart_url: str = "",
    client_assets: dict[str, Any] | None = None,
    fallback_video_frame: bool = False,
    download_fn: Callable[[str, Path, str], bool] | None = None,
    frame_poster_fn: Callable[[Path, Path], bool] | None = None,
) -> dict[str, Any]:
    """仅保存 poster/fanart 并更新数据库封面路径，不覆盖已有 NFO 与元数据。"""
    folder.mkdir(parents=True, exist_ok=True)
    stem = video_path.stem
    poster_file = folder / (f"{stem}-poster.jpg" if is_root_file else "poster.jpg")
    fanart_file = folder / (f"{stem}-fanart.jpg" if is_root_file else "fanart.jpg")
    c_assets = client_assets if isinstance(client_assets, dict) else {}
    allow_server_dl = True if not client_assets else bool(c_assets.get("fallback_server_download", False))

    poster_ok = False
    fanart_ok = False

    pb = _decode_b64_image(str(c_assets.get("poster_b64") or ""))
    if pb:
        poster_file.write_bytes(pb)
        poster_ok = True
    elif poster_url and allow_server_dl and callable(download_fn):
        poster_ok = bool(download_fn(poster_url, poster_file, "posters"))

    fb = _decode_b64_image(str(c_assets.get("fanart_b64") or ""))
    if fb:
        fanart_file.write_bytes(fb)
        fanart_ok = True
    elif fanart_url and allow_server_dl and callable(download_fn):
        if fanart_url == poster_url and poster_ok and poster_file.is_file():
            fanart_file.write_bytes(poster_file.read_bytes())
            fanart_ok = True
        else:
            fanart_ok = bool(download_fn(fanart_url, fanart_file, "fanarts"))

    if not poster_ok and fallback_video_frame and video_path.is_file():
        if callable(frame_poster_fn):
            poster_ok = bool(frame_poster_fn(video_path, poster_file))
        else:
            raw_frame = extract_video_frame_jpeg(video_path, max_edge=720)
            if raw_frame and len(raw_frame) > 1024:
                poster_file.write_bytes(raw_frame)
                poster_ok = True

    new_poster = str(poster_file) if poster_file.is_file() else ""
    new_fanart = str(fanart_file) if fanart_file.is_file() else ""
    db_path = getattr(movie_store, "db_path", None)
    if db_path and Path(str(db_path)).is_file() and (new_poster or new_fanart):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn = open_sqlite(db_path, timeout=20.0)
        try:
            with conn:
                if new_poster and new_fanart:
                    conn.execute(
                        "UPDATE movies SET poster_path=?, fanart_path=?, updated_at=? WHERE movie_id=?",
                        (new_poster, new_fanart, now, movie_id),
                    )
                elif new_poster:
                    conn.execute(
                        "UPDATE movies SET poster_path=?, updated_at=? WHERE movie_id=?",
                        (new_poster, now, movie_id),
                    )
                elif new_fanart:
                    conn.execute(
                        "UPDATE movies SET fanart_path=?, updated_at=? WHERE movie_id=?",
                        (new_fanart, now, movie_id),
                    )
        finally:
            conn.close()
    return {
        "poster_ok": poster_ok,
        "fanart_ok": fanart_ok,
        "poster_path": new_poster,
        "fanart_path": new_fanart,
    }
