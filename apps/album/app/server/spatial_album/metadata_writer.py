"""Standalone NFO + poster/fanart sidecar writer with stale-file cleanup and client-asset support."""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
from pathlib import Path
import re
from typing import Any, Callable

from media_core.nfo import build_movie_nfo_bytes
from spatial_album.cinema.art_sync import sync_art

logger = logging.getLogger("spatial_album.metadata_writer")


def _cfg_attr(config: Any | None, name: str, default: Any = "") -> Any:
    return getattr(config, name, default) if config is not None else default


def is_valid_image_bytes(data: bytes) -> bool:
    if not data:
        return False
    if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")):
        return len(data) >= 32
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return len(data) >= 32
    return len(data) > 1024


def decode_client_image_b64(raw: str, *, max_bytes: int = 16 * 1024 * 1024) -> bytes | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1].strip()
    if len(text) > (max_bytes * 4) // 3 + 16:
        return None
    try:
        data = base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError):
        return None
    if len(data) > max_bytes or not is_valid_image_bytes(data):
        return None
    return data


def write_client_image(
    raw_b64: str,
    dst: Path,
    *,
    url: str = "",
    config: Any | None = None,
    cache_subdir: str = "posters",
) -> bool:
    data = decode_client_image_b64(raw_b64)
    if not data:
        return False
    asset_cache_dir = str(_cfg_attr(config, "asset_cache_dir", "") or "")
    if asset_cache_dir and url:
        try:
            url_clean = url.split("?", 1)[0].lower()
            ext = ".png" if url_clean.endswith(".png") else (".webp" if url_clean.endswith(".webp") else ".jpg")
            cdir = Path(asset_cache_dir) / (cache_subdir or "posters")
            cdir.mkdir(parents=True, exist_ok=True)
            cache_file = cdir / f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}{ext}"
            tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(cache_file)
        except OSError:
            pass
    if dst.is_file() and hashlib.sha1(dst.read_bytes()).digest() == hashlib.sha1(data).digest():
        return True
    dst.write_bytes(data)
    return True


def _purge_stale_sidecars(
    folder: Path,
    stem: str,
    is_root_file: bool,
    *,
    nfo_file: Path,
    poster_file: Path,
    fanart_file: Path,
    previous_nfo: str = "",
) -> None:
    keep_paths: set[Path] = set()
    try:
        keep_paths.add(nfo_file.resolve())
    except OSError:
        keep_paths.add(nfo_file)

    if is_root_file:
        for stale in (
            folder / f"{stem}.nfo",
            Path(previous_nfo) if previous_nfo else None,
            *(folder / f"{stem}-{tag}{ext}" for tag in ("poster", "fanart") for ext in (".jpg", ".jpeg", ".png", ".webp")),
            folder / f"{stem}.jpg",
        ):
            if stale and stale.is_file():
                try:
                    if stale.resolve() not in keep_paths and stale.resolve() not in {poster_file.resolve(), fanart_file.resolve()}:
                        stale.unlink()
                except OSError:
                    pass
        return

    stale_nfo_names = {"movie.nfo", "tvshow.nfo", f"{stem}.nfo"}
    if previous_nfo:
        stale_nfo_names.add(Path(previous_nfo).name)
    for entry in list(folder.iterdir()):
        if not entry.is_file():
            continue
        low = entry.name.lower()
        try:
            rp = entry.resolve()
        except OSError:
            rp = entry
        if low.endswith(".nfo") and (entry.name in stale_nfo_names or rp != nfo_file.resolve()):
            if rp != nfo_file.resolve():
                try:
                    entry.unlink()
                except OSError:
                    pass
            continue
        if low.endswith((".jpg", ".jpeg", ".png", ".webp")):
            is_old_art = (
                low in {
                    "poster.jpg", "poster.jpeg", "poster.png", "poster.webp", "folder.jpg", "cover.jpg",
                    "fanart.jpg", "fanart.jpeg", "fanart.png", "fanart.webp", "backdrop.jpg", "backdrop.png",
                    "landscape.jpg", "landscape.png",
                }
                or low.startswith(("fanart-", "landscape-", "backdrop-", "banner-", "thumb-", "season"))
                or low.endswith(("-poster.jpg", "-poster.png", "-fanart.jpg", "-fanart.png"))
                or entry.name == f"{stem}.jpg"
            )
            if is_old_art and rp not in {poster_file.resolve(), fanart_file.resolve()}:
                try:
                    entry.unlink()
                except OSError:
                    pass


def apply_candidate_to_folder(
    folder: Path,
    primary_video: Path,
    candidate: dict[str, Any],
    is_root_file: bool = False,
    *,
    previous_nfo: str = "",
    config: Any | None = None,
    skip_enrich: bool = False,
    client_assets: dict[str, Any] | None = None,
    enrich_fn: Callable[..., dict[str, Any]] | None = None,
    http_download_fn: Callable[..., bool] | None = None,
) -> dict[str, Any]:
    """Download poster/fanart, purge stale NFO/artwork sidecars, write fresh metadata, and return saved fields."""
    if skip_enrich or enrich_fn is None:
        meta = dict(candidate)
    else:
        meta = enrich_fn(candidate, config=config)

    c_assets = client_assets if isinstance(client_assets, dict) else None
    allow_server_dl = True if c_assets is None else bool(c_assets.get("fallback_server_download", False))
    folder.mkdir(parents=True, exist_ok=True)
    stem = primary_video.stem

    has_season_subdirs = False
    if not is_root_file and folder.is_dir():
        has_season_subdirs = any(
            entry.is_dir() and re.match(r"^(?:season[\s._-]*\d+|s\d{1,2}|第\s*\d+\s*季|specials?)$", entry.name.strip(), re.I)
            for entry in folder.iterdir()
        )
    use_tvshow_nfo = not is_root_file and (has_season_subdirs or (folder / "tvshow.nfo").is_file() and meta.get("media_type") == "tv")

    poster_file = folder / (f"{stem}-poster.jpg" if is_root_file else "poster.jpg")
    fanart_file = folder / (f"{stem}-fanart.jpg" if is_root_file else "fanart.jpg")
    nfo_file = folder / (f"{stem}.nfo" if is_root_file else ("tvshow.nfo" if use_tvshow_nfo else "movie.nfo"))

    # 清理发生在下载之前，所以先攥住现有图片：图片通道不通时，旧海报不能白白丢掉。
    kept_art = {p: p.read_bytes() for p in (poster_file, fanart_file) if p.is_file()}
    _purge_stale_sidecars(
        folder,
        stem,
        is_root_file,
        nfo_file=nfo_file,
        poster_file=poster_file,
        fanart_file=fanart_file,
        previous_nfo=previous_nfo,
    )

    poster_url = str(meta.get("poster_url") or "")
    fanart_url = str(meta.get("fanart_url") or "")
    client_poster_b64 = str(c_assets.get("poster_b64") or "") if c_assets else ""
    client_fanart_b64 = str(c_assets.get("fanart_b64") or "") if c_assets else ""
    client_season_map = c_assets.get("season_posters_b64") if c_assets and isinstance(c_assets.get("season_posters_b64"), dict) else {}

    def _fetch(url: str, dest: Path, sub: str) -> bool:
        b64_payload = client_poster_b64 if sub == "posters" else (client_fanart_b64 if sub == "fanarts" else "")
        if b64_payload and write_client_image(b64_payload, dest, url=url, config=config, cache_subdir=sub):
            return True
        if not allow_server_dl or http_download_fn is None:
            return False
        return http_download_fn(url, dest, config=config, cache_subdir=sub)

    poster_key = poster_url or ("client:poster" if client_poster_b64 else "")
    fanart_key = fanart_url or ("client:fanart" if client_fanart_b64 else "")
    poster_ok = sync_art(poster_key, poster_file, fetch=_fetch, kept=kept_art, cache_subdir="posters")

    if (
        fanart_key
        and not client_fanart_b64
        and fanart_url
        and fanart_url == poster_url
        and poster_ok
        and poster_file.is_file()
    ):
        fanart_bytes = poster_file.read_bytes()
        if not fanart_file.is_file() or fanart_file.read_bytes() != fanart_bytes:
            fanart_file.write_bytes(fanart_bytes)
        fanart_ok = True
    else:
        fanart_ok = sync_art(fanart_key, fanart_file, fetch=_fetch, kept=kept_art, cache_subdir="fanarts")

    if meta.get("media_type") == "jav" and poster_ok:
        try:
            from PIL import Image

            with Image.open(poster_file) as im:
                w, h = im.size
                if w > h * 1.2:
                    if not fanart_ok:
                        im.save(fanart_file, quality=95)
                        fanart_ok = True
                    front_w = int(h * 0.697)
                    im.crop((w - front_w, 0, w, h)).save(poster_file, quality=95)
        except Exception as exc:  # noqa: BLE001
            logger.debug("JAV cover crop skipped for %s: %s", poster_file, exc)

    xml_bytes = build_movie_nfo_bytes(
        meta,
        poster_name=poster_file.name if poster_file.is_file() else "",
        fanart_name=fanart_file.name if fanart_file.is_file() else "",
        stem_fallback=stem,
        include_extended=False,
    )
    nfo_file.write_bytes(xml_bytes)

    if not is_root_file and meta.get("tmdb_seasons"):
        for ts in meta["tmdb_seasons"][:12]:
            s_num = ts.get("season")
            s_url = str(ts.get("poster_url") or "")
            if s_num is None:
                continue
            s_b64 = str(client_season_map.get(str(int(s_num))) or "")
            if not s_b64 and not s_url:
                continue
            sp_file = folder / (f"season{int(s_num):02d}-poster.jpg" if int(s_num) > 0 else "season-specials-poster.jpg")
            if s_b64 and write_client_image(s_b64, sp_file, url=s_url, config=config, cache_subdir="seasons"):
                continue
            if allow_server_dl and s_url and http_download_fn is not None:
                http_download_fn(s_url, sp_file, config=config, cache_subdir="seasons")

    logger.info(
        "Applied scrape metadata title=%r source=%s nfo=%s poster=%s fanart=%s",
        meta.get("title") or stem,
        candidate.get("source"),
        nfo_file.name,
        poster_file.is_file(),
        fanart_file.is_file(),
    )

    return {
        "title": meta.get("title") or stem,
        "original_title": meta.get("original_title", ""),
        "year": meta.get("year", ""),
        "rating": float(meta.get("rating") or 0),
        "runtime_min": int(meta.get("runtime_min") or 0),
        "plot": meta.get("overview", ""),
        "genres": meta.get("genres", []),
        "country": meta.get("country", ""),
        "collection_name": meta.get("collection_name", ""),
        "director": ", ".join(meta.get("directors", [])),
        "actors": meta.get("actors", []),
        "poster_path": str(poster_file) if poster_file.is_file() else "",
        "fanart_path": str(fanart_file) if fanart_file.is_file() else "",
        "nfo_path": str(nfo_file),
    }
