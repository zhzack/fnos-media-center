"""fnOS (飞牛 NAS) Photos & SMB/local folder adapter.

Supports two complementary, safe ways to browse and select photos from NAS:
1. Direct folder browsing over mounted local paths or Windows SMB UNC shares
   (e.g. configured via UI/API or `SPATIAL_LAB_NAS_ROOTS` in runtime config).
2. Read-only metadata & album index synchronized from fnOS Photos (`trim.photos`
   `photo.db`) into `<project_root>/outputs/catalog/nas_album_index.db`, enabling
   instant album filtering (`猫咪`, `Screenshots`, etc.) and search over tens of
   thousands of photos without requiring SpatiaLite extensions on Windows.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".heif"}
RAW_INFO_EXTS = {".dng", ".orf", ".arw", ".cr2", ".cr3", ".nef", ".raf"}

_EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-/](\d{1,2})[:\-/](\d{1,2})(?:[T\s]+(\d{1,2}:\d{2}:\d{2}))?"
)
_CN_PATH_DATE_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")
_COMPACT_NAME_DATE_RE = re.compile(r"(?:^|[^0-9])(19\d{2}|20\d{2})([01]\d)([0-3]\d)(?:[-_T ]?(\d{6}))?")


def _normalize_photo_date(
    date_time: str | None,
    file_path: str | None = None,
    file_name: str | None = None,
) -> tuple[str, str, str]:
    """Normalize EXIF/folder/filename timestamps into `(year_month, photo_day, sort_key)`."""
    dt = (date_time or "").strip()
    m = _EXIF_DT_RE.match(dt)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1970 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
            tpart = m.group(4) or "00:00:00"
            ym = f"{year:04d}-{month:02d}"
            pday = f"{year:04d}-{month:02d}-{day:02d}"
            return ym, pday, f"{pday}T{tpart}"

    for cand in (file_name or "", file_path or ""):
        cm = _CN_PATH_DATE_RE.search(cand)
        if cm:
            year, month, day = int(cm.group(1)), int(cm.group(2)), int(cm.group(3))
            if 1970 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
                ym = f"{year:04d}-{month:02d}"
                pday = f"{year:04d}-{month:02d}-{day:02d}"
                return ym, pday, f"{pday}T00:00:00"

        nm = _COMPACT_NAME_DATE_RE.search(cand)
        if nm:
            year, month, day = int(nm.group(1)), int(nm.group(2)), int(nm.group(3))
            if 1970 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
                raw_t = nm.group(4)
                tpart = f"{raw_t[0:2]}:{raw_t[2:4]}:{raw_t[4:6]}" if raw_t else "00:00:00"
                ym = f"{year:04d}-{month:02d}"
                pday = f"{year:04d}-{month:02d}-{day:02d}"
                return ym, pday, f"{pday}T{tpart}"

    return "unknown", "unknown", "0000-00-00T00:00:00"


def _format_date_label(photo_day: str) -> str:
    if not photo_day or photo_day == "unknown":
        return "未知日期"
    parts = photo_day.split("-")
    if len(parts) == 3:
        return f"{parts[0]}年{parts[1]}月{parts[2]}日"
    return photo_day


def _format_month_label(year_month: str) -> str:
    if not year_month or year_month == "unknown":
        return "未知日期"
    parts = year_month.split("-")
    if len(parts) == 2:
        return f"{parts[0]}年{parts[1]}月"
    return year_month

_HEIF_REGISTERED = False


def _ensure_heif_support() -> bool:
    global _HEIF_REGISTERED
    if _HEIF_REGISTERED:
        return True
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        _HEIF_REGISTERED = True
        return True
    except Exception:
        return False


def open_image_rgb_with_exif(src_path: Path) -> tuple[Any, bytes | None]:
    """Load JPEG/PNG/WebP/HEIC as an EXIF-oriented RGB PIL Image plus raw EXIF bytes.

    Uses `pillow_heif.open_heif(...).to_pillow()` directly for HEIC/HEIF so Pillow 10.x
    does not hit `HeifImageFile has no attribute '_im'` during EXIF transposition.
    """
    from PIL import Image, ImageOps

    ext = src_path.suffix.lower()
    if ext in (".heic", ".heif"):
        try:
            import pillow_heif
        except ImportError as exc:
            raise RuntimeError(
                "需要安装 pillow-heif 才能解析 .HEIC/.HEIF 照片: pip install pillow-heif"
            ) from exc

        hf = pillow_heif.open_heif(str(src_path), convert_hdr_to_8bit=True)
        exif_bytes = hf.info.get("exif")
        img = hf.to_pillow()
        oriented = ImageOps.exif_transpose(img)
        if oriented.mode != "RGB":
            oriented = oriented.convert("RGB")
        return oriented, exif_bytes

    with Image.open(src_path) as img:
        exif_bytes = img.info.get("exif")
        oriented = ImageOps.exif_transpose(img)
        if oriented.mode != "RGB":
            oriented = oriented.convert("RGB")
        return oriented.copy(), exif_bytes


def save_image_as_jpeg(src_path: Path, dst_path: Path, *, max_edge: int | None = None, quality: int = 95) -> Path:
    """Decode any supported image (including HEIC) and save as EXIF-corrected RGB JPEG."""
    oriented, exif_bytes = open_image_rgb_with_exif(src_path)
    if max_edge is not None:
        oriented.thumbnail((max_edge, max_edge))
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs: dict[str, Any] = {"format": "JPEG", "quality": quality}
    if exif_bytes:
        save_kwargs["exif"] = exif_bytes
    tmp_path = dst_path.with_suffix(".tmp.jpg")
    oriented.save(tmp_path, **save_kwargs)
    tmp_path.replace(dst_path)
    return dst_path


def parse_crop_rect(raw: Any) -> dict[str, float] | None:
    """Validate and normalize `{x, y, w, h}` crop fractions in `[0, 1]`, or None if full-frame."""
    if raw is None or raw == "":
        return None
    data = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"非法的裁剪区域 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("裁剪参数必须为包含 x, y, w, h 的对象。")

    try:
        x = float(data.get("x", 0.0))
        y = float(data.get("y", 0.0))
        w = float(data.get("w", 1.0))
        h = float(data.get("h", 1.0))
    except (TypeError, ValueError) as exc:
        raise ValueError("裁剪坐标 x/y/w/h 必须为数字。") from exc

    x = max(0.0, min(0.98, x))
    y = max(0.0, min(0.98, y))
    w = max(0.02, min(1.0 - x, w))
    h = max(0.02, min(1.0 - y, h))
    if x <= 0.002 and y <= 0.002 and w >= 0.996 and h >= 0.996:
        return None
    return {
        "x": round(x, 5),
        "y": round(y, 5),
        "w": round(w, 5),
        "h": round(h, 5),
    }


def _rewrite_exif_for_crop(
    exif_bytes: bytes | None,
    orig_w: int,
    orig_h: int,
    crop_w: int,
    crop_h: int,
) -> bytes | None:
    """Reset EXIF Orientation=1, update Pixel dims, and scale 35mm focal length after cropping."""
    if not exif_bytes:
        return None
    try:
        import math
        from PIL import ExifTags, Image

        exif = Image.Exif()
        exif.load(exif_bytes)
        # ImageOps.exif_transpose already rotated pixels upright
        exif[0x0112] = 1
        diag_orig = math.hypot(max(1, orig_w), max(1, orig_h))
        diag_crop = math.hypot(max(1, crop_w), max(1, crop_h))
        crop_zoom_ratio = diag_orig / max(1.0, diag_crop)

        ifd = exif.get_ifd(ExifTags.IFD.Exif)
        if isinstance(ifd, dict):
            if 0xA002 in ifd:
                ifd[0xA002] = int(crop_w)
            if 0xA003 in ifd:
                ifd[0xA003] = int(crop_h)
            f35 = ifd.get(0xA405)
            if isinstance(f35, (int, float)) and f35 > 0:
                ifd[0xA405] = max(1, int(round(float(f35) * crop_zoom_ratio)))
            exif[ExifTags.IFD.Exif] = ifd
        return exif.tobytes()
    except Exception:
        return exif_bytes


def apply_normalized_crop_to_file(
    src_path: Path,
    crop_rect: dict[str, float],
    *,
    quality: int = 96,
) -> tuple[Path, int, int]:
    """Crop `src_path` in-place (converting to upright JPEG) preserving scaled EXIF focal tags."""
    oriented, exif_bytes = open_image_rgb_with_exif(src_path)
    ow, oh = oriented.size
    min_dim = min(32, ow, oh)
    x0 = max(0, min(ow - min_dim, int(round(crop_rect["x"] * ow))))
    y0 = max(0, min(oh - min_dim, int(round(crop_rect["y"] * oh))))
    x1 = max(x0 + min_dim, min(ow, int(round((crop_rect["x"] + crop_rect["w"]) * ow))))
    y1 = max(y0 + min_dim, min(oh, int(round((crop_rect["y"] + crop_rect["h"]) * oh))))

    cropped = oriented.crop((x0, y0, x1, y1))
    cw, ch = cropped.size
    new_exif = _rewrite_exif_for_crop(exif_bytes, ow, oh, cw, ch)

    out_path = src_path.with_suffix(".jpg") if src_path.suffix.lower() not in {".jpg", ".jpeg"} else src_path
    tmp_path = out_path.with_suffix(".tmp_crop.jpg")
    save_kw: dict[str, Any] = {"format": "JPEG", "quality": quality, "subsampling": 0}
    if new_exif:
        save_kw["exif"] = new_exif
    cropped.save(tmp_path, **save_kw)
    tmp_path.replace(out_path)
    if out_path != src_path and src_path.exists():
        src_path.unlink(missing_ok=True)
    return out_path, cw, ch


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class NasRoot:
    """Configured accessible folder root backed by SMB UNC or local mount."""

    id: str
    label: str
    local_path: str
    nas_prefix: str = ""
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        exists = False
        try:
            exists = bool(self.local_path) and Path(self.local_path).is_dir()
        except OSError:
            exists = False
        return {
            "id": self.id,
            "label": self.label,
            "local_path": self.local_path,
            "nas_prefix": self.nas_prefix,
            "enabled": self.enabled,
            "reachable": exists,
        }


@dataclass
class NasConfig:
    """Runtime configuration persisted in outputs/catalog/nas_config.json."""

    roots: list[NasRoot] = field(default_factory=list)
    ssh_host: str = ""
    ssh_port: int = 22
    ssh_user: str = ""
    last_album_sync_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "roots": [r.to_dict() for r in self.roots],
            "ssh_host": self.ssh_host,
            "ssh_port": self.ssh_port,
            "ssh_user": self.ssh_user,
            "last_album_sync_at": self.last_album_sync_at,
        }


def _slugify_root_id(text: str, index: int) -> str:
    clean = "".join(ch.lower() if ch.isalnum() else "_" for ch in text).strip("_")
    while "__" in clean:
        clean = clean.replace("__", "_")
    return (clean[:24] if clean else f"root_{index}")


def _parse_env_roots() -> list[NasRoot]:
    raw = os.environ.get("SPATIAL_LAB_NAS_ROOTS", "").strip()
    if not raw:
        return []
    roots: list[NasRoot] = []
    if raw.startswith("["):
        try:
            items = json.loads(raw)
            for idx, item in enumerate(items):
                if not isinstance(item, dict) or not item.get("local_path"):
                    continue
                roots.append(
                    NasRoot(
                        id=str(item.get("id") or _slugify_root_id(item.get("label") or item["local_path"], idx)),
                        label=str(item.get("label") or Path(item["local_path"]).name or f"NAS Root {idx + 1}"),
                        local_path=str(item["local_path"]),
                        nas_prefix=str(item.get("nas_prefix") or ""),
                        enabled=bool(item.get("enabled", True)),
                    )
                )
            return roots
        except json.JSONDecodeError:
            return []

    for idx, chunk in enumerate(raw.split(";")):
        entry = chunk.strip()
        if not entry:
            continue
        if "=" in entry:
            label, path_str = entry.split("=", 1)
        else:
            path_str = entry
            label = Path(path_str).name or f"NAS {idx + 1}"
        roots.append(
            NasRoot(
                id=_slugify_root_id(label, idx),
                label=label.strip(),
                local_path=path_str.strip(),
            )
        )
    return roots


class NasPhotoManager:
    """Manage fnOS / SMB photo roots, cached thumbnails, and optional album DB index."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.catalog_dir = self.project_root / "outputs" / "catalog"
        self.thumbs_dir = self.catalog_dir / "nas_thumbs"
        self.config_path = self.catalog_dir / "nas_config.json"
        self.album_db_path = self.catalog_dir / "nas_album_index.db"
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)

    def load_config(self) -> NasConfig:
        env_roots = _parse_env_roots()
        env_host = os.environ.get("SPATIAL_LAB_NAS_HOST", "").strip()
        env_user = os.environ.get("SPATIAL_LAB_NAS_USER", "").strip()
        env_port = int(os.environ.get("SPATIAL_LAB_NAS_PORT", "22") or 22)

        if self.config_path.is_file():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                roots = [
                    NasRoot(
                        id=str(item["id"]),
                        label=str(item["label"]),
                        local_path=str(item["local_path"]),
                        nas_prefix=str(item.get("nas_prefix") or ""),
                        enabled=bool(item.get("enabled", True)),
                    )
                    for item in data.get("roots", [])
                    if isinstance(item, dict) and item.get("id") and item.get("local_path")
                ]
                return NasConfig(
                    roots=roots or env_roots,
                    ssh_host=str(data.get("ssh_host") or env_host),
                    ssh_port=int(data.get("ssh_port") or env_port),
                    ssh_user=str(data.get("ssh_user") or env_user),
                    last_album_sync_at=data.get("last_album_sync_at"),
                )
            except Exception:
                pass

        return NasConfig(
            roots=env_roots,
            ssh_host=env_host,
            ssh_port=env_port,
            ssh_user=env_user,
        )

    def save_config(self, config: NasConfig) -> NasConfig:
        payload = {
            "roots": [
                {
                    "id": r.id,
                    "label": r.label,
                    "local_path": r.local_path,
                    "nas_prefix": r.nas_prefix,
                    "enabled": r.enabled,
                }
                for r in config.roots
            ],
            "ssh_host": config.ssh_host,
            "ssh_port": config.ssh_port,
            "ssh_user": config.ssh_user,
            "last_album_sync_at": config.last_album_sync_at,
        }
        self.config_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return config

    def add_or_update_root(
        self,
        *,
        label: str,
        local_path: str,
        nas_prefix: str = "",
        root_id: str | None = None,
    ) -> NasConfig:
        cfg = self.load_config()
        clean_local = str(local_path).strip()
        rid = (root_id or _slugify_root_id(label, len(cfg.roots))).strip()
        new_root = NasRoot(
            id=rid,
            label=label.strip() or Path(clean_local).name or rid,
            local_path=clean_local,
            nas_prefix=nas_prefix.strip().rstrip("/"),
            enabled=True,
        )
        existing_idx = next((i for i, r in enumerate(cfg.roots) if r.id == rid), None)
        if existing_idx is not None:
            cfg.roots[existing_idx] = new_root
        else:
            cfg.roots.append(new_root)
        saved = self.save_config(cfg)
        if self.album_db_path.is_file():
            self.refresh_album_accessibility()
        return saved

    def remove_root(self, root_id: str) -> NasConfig:
        cfg = self.load_config()
        cfg.roots = [r for r in cfg.roots if r.id != root_id]
        saved = self.save_config(cfg)
        if self.album_db_path.is_file():
            self.refresh_album_accessibility()
        return saved

    def get_status(self) -> dict[str, Any]:
        cfg = self.load_config()
        heif_ok = _ensure_heif_support()
        album_stats = self._get_album_index_stats()
        roots_info = [r.to_dict() for r in cfg.roots]
        return {
            "configured": bool(roots_info) or album_stats["synced"],
            "roots": roots_info,
            "album_index": album_stats,
            "heif_supported": heif_ok,
            "supported_extensions": sorted(SUPPORTED_IMAGE_EXTS),
            "ssh_configured": bool(cfg.ssh_host and cfg.ssh_user),
            "ssh_host": cfg.ssh_host,
            "ssh_user": cfg.ssh_user,
        }

    def _get_album_index_stats(self) -> dict[str, Any]:
        if not self.album_db_path.is_file():
            return {"synced": False, "album_count": 0, "photo_count": 0, "last_sync_at": None}
        try:
            with sqlite3.connect(str(self.album_db_path), timeout=5.0) as conn:
                album_cnt = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
                photo_cnt = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
                meta = conn.execute("SELECT value FROM meta WHERE key = 'synced_at'").fetchone()
            return {
                "synced": True,
                "album_count": int(album_cnt),
                "photo_count": int(photo_cnt),
                "last_sync_at": meta[0] if meta else None,
            }
        except Exception:
            return {"synced": False, "album_count": 0, "photo_count": 0, "last_sync_at": None}

    def _find_root(self, root_id: str) -> NasRoot:
        cfg = self.load_config()
        for r in cfg.roots:
            if r.id == root_id and r.enabled:
                return r
        raise KeyError(f"Unknown or disabled NAS root: {root_id}")

    def _resolve_root_subpath(self, root: NasRoot, rel_path: str) -> tuple[Path, str]:
        base = Path(root.local_path).resolve()
        if not base.is_dir():
            raise FileNotFoundError(f"NAS root is not accessible: {root.local_path}")
        raw_segments = [p for p in rel_path.replace("\\", "/").split("/") if p not in ("", ".")]
        if ".." in raw_segments:
            raise PermissionError("Path traversal outside NAS root is not allowed.")
        target = base.joinpath(*raw_segments).resolve() if raw_segments else base
        if not target.is_relative_to(base):
            raise PermissionError("Resolved path escapes configured NAS root.")
        return target, "/".join(raw_segments)

    def browse_folder(
        self,
        *,
        root_id: str | None = None,
        rel_path: str = "",
        query: str = "",
        limit: int = 60,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List folders and image files inside an accessible SMB/local NAS root."""
        cfg = self.load_config()
        enabled_roots = [r for r in cfg.roots if r.enabled]
        if not enabled_roots:
            return {
                "mode": "folder",
                "root": None,
                "rel_path": "",
                "breadcrumbs": [],
                "folders": [],
                "photos": [],
                "total_photos": 0,
                "configured": False,
            }

        target_root = (
            self._find_root(root_id) if root_id else enabled_roots[0]
        )
        target_dir, clean_rel = self._resolve_root_subpath(target_root, rel_path)
        if not target_dir.is_dir():
            raise FileNotFoundError(f"Directory not found: {clean_rel}")

        q_lower = query.strip().lower()
        folders: list[dict[str, Any]] = []
        image_entries: list[os.DirEntry[str]] = []

        with os.scandir(target_dir) as it:
            for entry in it:
                name = entry.name
                if name.startswith(".") or name in ("@eaDir", "#recycle", "System Volume Information"):
                    continue
                if q_lower and q_lower not in name.lower():
                    # If filtering by query, still allow folders if their name matches
                    is_dir = entry.is_dir(follow_symlinks=False)
                    if is_dir:
                        continue
                if entry.is_dir(follow_symlinks=False):
                    sub_rel = f"{clean_rel}/{name}".strip("/")
                    folders.append({"name": name, "rel_path": sub_rel})
                elif entry.is_file(follow_symlinks=False):
                    ext = Path(name).suffix.lower()
                    if ext in SUPPORTED_IMAGE_EXTS:
                        if not q_lower or q_lower in name.lower():
                            image_entries.append(entry)

        folders.sort(key=lambda d: d["name"].lower())
        image_entries.sort(key=lambda e: e.name.lower())

        total = len(image_entries)
        page_entries = image_entries[max(0, offset) : max(0, offset) + max(1, min(limit, 200))]
        photos: list[dict[str, Any]] = []
        for entry in page_entries:
            sub_rel = f"{clean_rel}/{entry.name}".strip("/")
            ref = f"smb:{target_root.id}:{sub_rel}"
            try:
                st = entry.stat(follow_symlinks=False)
                size_bytes = st.st_size
                mtime = int(st.st_mtime)
            except OSError:
                size_bytes = 0
                mtime = 0
            nas_posix = (
                f"{target_root.nas_prefix.rstrip('/')}/{sub_rel}"
                if target_root.nas_prefix
                else sub_rel
            )
            photos.append(
                {
                    "ref": ref,
                    "name": entry.name,
                    "rel_path": sub_rel,
                    "nas_path": nas_posix,
                    "root_id": target_root.id,
                    "ext": Path(entry.name).suffix.lower(),
                    "size_bytes": size_bytes,
                    "mtime": mtime,
                    "thumb_url": f"/api/nas/thumbnail?ref={_url_quote(ref)}",
                }
            )

        crumbs: list[dict[str, str]] = [{"name": target_root.label, "rel_path": ""}]
        acc: list[str] = []
        for part in [p for p in clean_rel.split("/") if p]:
            acc.append(part)
            crumbs.append({"name": part, "rel_path": "/".join(acc)})

        next_offset = max(0, offset) + len(photos)
        return {
            "mode": "folder",
            "configured": True,
            "root": target_root.to_dict(),
            "rel_path": clean_rel,
            "breadcrumbs": crumbs,
            "folders": folders,
            "photos": photos,
            "total_photos": total,
            "offset": max(0, offset),
            "next_offset": next_offset,
            "has_more": next_offset < total,
            "limit": limit,
        }

    def list_albums(self) -> list[dict[str, Any]]:
        if not self.album_db_path.is_file():
            return []
        self._ensure_accessibility_ready()
        with sqlite3.connect(str(self.album_db_path), timeout=5.0) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT
                    a.id,
                    a.name,
                    a.category,
                    a.photo_count,
                    SUM(CASE WHEN p.is_supported = 1 AND p.is_accessible = 1 THEN 1 ELSE 0 END) AS accessible_count
                FROM albums a
                LEFT JOIN album_photos ap ON ap.album_id = a.id
                LEFT JOIN photos p ON p.photo_id = ap.photo_id
                GROUP BY a.id
                ORDER BY accessible_count DESC, a.photo_count DESC, a.id ASC
                """
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "category": r["category"],
                    "photo_count": int(r["photo_count"] or 0),
                    "accessible_count": int(r["accessible_count"] or 0),
                }
                for r in rows
            ]

    def _ensure_accessibility_ready(self) -> None:
        if not self.album_db_path.is_file():
            return
        needs_scan = False
        needs_timeline_backfill = False
        with sqlite3.connect(str(self.album_db_path), timeout=30.0) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(photos)")}
            if "is_accessible" not in cols:
                conn.execute("ALTER TABLE photos ADD COLUMN is_accessible INTEGER NOT NULL DEFAULT 0")
                needs_scan = True
            for col_name, col_def in (
                ("year_month", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("photo_day", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("sort_key", "TEXT NOT NULL DEFAULT '0000-00-00T00:00:00'"),
            ):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE photos ADD COLUMN {col_name} {col_def}")
                    needs_timeline_backfill = True
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_nas_photos_accessible ON photos(is_supported, is_accessible, date_time DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_nas_photos_timeline ON photos(is_supported, is_accessible, year_month, sort_key DESC, photo_id DESC)"
            )
            if not needs_scan:
                meta = conn.execute("SELECT value FROM meta WHERE key = 'accessible_checked_at'").fetchone()
                if meta is None:
                    needs_scan = True
            if not needs_timeline_backfill:
                tl_meta = conn.execute("SELECT value FROM meta WHERE key = 'timeline_indexed_at'").fetchone()
                if tl_meta is None:
                    needs_timeline_backfill = True
            if needs_timeline_backfill:
                rows = conn.execute(
                    "SELECT photo_id, date_time, file_path, file_name FROM photos"
                ).fetchall()
                updates = []
                for pid, dt, fpath, fname in rows:
                    ym, pday, skey = _normalize_photo_date(dt, fpath, fname)
                    updates.append((ym, pday, skey, int(pid)))
                if updates:
                    conn.executemany(
                        "UPDATE photos SET year_month = ?, photo_day = ?, sort_key = ? WHERE photo_id = ?",
                        updates,
                    )
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('timeline_indexed_at', ?)",
                    (_utc_now_iso(),),
                )
            conn.commit()
        if needs_scan:
            self.refresh_album_accessibility()

    def refresh_album_accessibility(self) -> dict[str, Any]:
        """Scan distinct NAS directories once via os.scandir and mark existing SMB files."""
        if not self.album_db_path.is_file():
            return {"accessible_count": 0, "supported_count": 0}
        cfg = self.load_config()
        checked_at = _utc_now_iso()

        with sqlite3.connect(str(self.album_db_path), timeout=30.0) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(photos)")}
            if "is_accessible" not in cols:
                conn.execute("ALTER TABLE photos ADD COLUMN is_accessible INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_nas_photos_accessible ON photos(is_supported, is_accessible, date_time DESC)"
            )
            conn.execute(
                "UPDATE photos SET is_supported = 0 WHERE file_path LIKE '%/.@#%' OR file_name LIKE '.%'"
            )
            dir_rows = conn.execute(
                "SELECT DISTINCT file_dir FROM photos WHERE is_supported = 1"
            ).fetchall()

            dir_files_map: dict[str, set[str]] = {}
            for (file_dir,) in dir_rows:
                if not file_dir or "/.@#" in file_dir:
                    continue
                local_dir = self._map_nas_path_to_local(file_dir, cfg.roots, require_exists=False)
                if local_dir is None or not local_dir.is_dir():
                    continue
                try:
                    with os.scandir(local_dir) as it:
                        dir_files_map[file_dir] = {
                            entry.name for entry in it if entry.is_file(follow_symlinks=False)
                        }
                except OSError:
                    continue

            accessible_ids: list[tuple[int]] = []
            supported_count = 0
            for pid, fdir, fname in conn.execute(
                "SELECT photo_id, file_dir, file_name FROM photos WHERE is_supported = 1"
            ):
                supported_count += 1
                files_set = dir_files_map.get(fdir or "")
                if files_set and fname in files_set:
                    accessible_ids.append((int(pid),))

            conn.execute("UPDATE photos SET is_accessible = 0")
            if accessible_ids:
                conn.executemany(
                    "UPDATE photos SET is_accessible = 1 WHERE photo_id = ?",
                    accessible_ids,
                )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('accessible_checked_at', ?)",
                (checked_at,),
            )
            conn.commit()

        return {
            "checked_at": checked_at,
            "accessible_count": len(accessible_ids),
            "supported_count": supported_count,
        }

    def _build_album_photo_filters(
        self,
        *,
        album_id: int | None = None,
        year_month: str | None = None,
        photo_day: str | None = None,
        query: str = "",
        only_accessible: bool = True,
    ) -> tuple[str, str, list[Any]]:
        clauses: list[str] = ["p.is_supported = 1"]
        params: list[Any] = []
        join_sql = ""
        if album_id is not None:
            join_sql = "JOIN album_photos ap ON ap.photo_id = p.photo_id"
            clauses.append("ap.album_id = ?")
            params.append(album_id)
        if only_accessible:
            clauses.append("p.is_accessible = 1")
        if year_month:
            clean_ym = year_month.strip()
            if len(clean_ym) == 4 and clean_ym.isdigit():
                clauses.append("p.year_month LIKE ?")
                params.append(f"{clean_ym}-%")
            else:
                clauses.append("p.year_month = ?")
                params.append(clean_ym)
        if photo_day:
            clauses.append("p.photo_day = ?")
            params.append(photo_day.strip())
        if query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(p.file_name LIKE ? OR p.file_dir LIKE ? OR p.city LIKE ? OR p.model LIKE ?)")
            params.extend([like, like, like, like])
        where_sql = "WHERE " + " AND ".join(clauses)
        return join_sql, where_sql, params

    def list_timeline_buckets(
        self,
        *,
        album_id: int | None = None,
        query: str = "",
        only_accessible: bool = True,
    ) -> dict[str, Any]:
        """Return photo counts grouped by year and year-month for timeline scrubbing."""
        if not self.album_db_path.is_file():
            return {"synced": False, "total_photos": 0, "years": [], "months": []}

        self._ensure_accessibility_ready()
        join_sql, where_sql, params = self._build_album_photo_filters(
            album_id=album_id,
            query=query,
            only_accessible=only_accessible,
        )
        with sqlite3.connect(str(self.album_db_path), timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"""
                SELECT p.year_month, COUNT(DISTINCT p.photo_id) AS cnt
                FROM photos p
                {join_sql}
                {where_sql}
                GROUP BY p.year_month
                """,
                tuple(params),
            ).fetchall()

        dated_months: list[dict[str, Any]] = []
        unknown_bucket: dict[str, Any] | None = None
        years_map: dict[str, dict[str, Any]] = {}
        total = 0

        for r in rows:
            ym = str(r["year_month"] or "unknown")
            cnt = int(r["cnt"] or 0)
            total += cnt
            entry = {
                "year_month": ym,
                "label": _format_month_label(ym),
                "count": cnt,
            }
            if ym == "unknown":
                unknown_bucket = entry
            else:
                dated_months.append(entry)
                yr = ym[:4]
                if yr not in years_map:
                    years_map[yr] = {"year": yr, "label": f"{yr}年", "count": 0, "months": []}
                years_map[yr]["count"] += cnt
                years_map[yr]["months"].append(entry)

        dated_months.sort(key=lambda item: item["year_month"], reverse=True)
        for yr_info in years_map.values():
            yr_info["months"].sort(key=lambda item: item["year_month"], reverse=True)
        years_list = sorted(years_map.values(), key=lambda item: item["year"], reverse=True)
        if unknown_bucket is not None:
            dated_months.append(unknown_bucket)
            years_list.append(
                {
                    "year": "unknown",
                    "label": "未知日期",
                    "count": unknown_bucket["count"],
                    "months": [unknown_bucket],
                }
            )

        return {
            "synced": True,
            "total_photos": total,
            "years": years_list,
            "months": dated_months,
        }

    def list_album_photos(
        self,
        *,
        album_id: int | None = None,
        year_month: str | None = None,
        photo_day: str | None = None,
        query: str = "",
        only_accessible: bool = True,
        limit: int = 60,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Query synced fnOS Photos index (`nas_album_index.db`) ordered cleanly by timeline."""
        if not self.album_db_path.is_file():
            return {
                "mode": "album",
                "synced": False,
                "photos": [],
                "total_photos": 0,
                "accessible_count": 0,
                "offset": offset,
                "next_offset": offset,
                "has_more": False,
                "limit": limit,
            }

        self._ensure_accessibility_ready()
        cfg = self.load_config()
        join_sql, where_sql, params = self._build_album_photo_filters(
            album_id=album_id,
            year_month=year_month,
            photo_day=photo_day,
            query=query,
            only_accessible=only_accessible,
        )

        clean_limit = max(1, min(limit, 200))
        clean_offset = max(0, offset)
        with sqlite3.connect(str(self.album_db_path), timeout=10.0) as conn:
            conn.row_factory = sqlite3.Row
            total = conn.execute(
                f"SELECT COUNT(DISTINCT p.photo_id) FROM photos p {join_sql} {where_sql}",
                tuple(params),
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT DISTINCT p.*
                FROM photos p
                {join_sql}
                {where_sql}
                ORDER BY p.sort_key DESC, p.photo_id DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [clean_limit, clean_offset]),
            ).fetchall()

        photos: list[dict[str, Any]] = []
        for r in rows:
            ref = f"nasdb:{r['photo_id']}"
            row_keys = set(r.keys())
            is_ok = bool(r["is_accessible"]) if "is_accessible" in row_keys else (
                self._map_nas_path_to_local(r["file_path"], cfg.roots, require_exists=True) is not None
            )
            ym = r["year_month"] if "year_month" in row_keys else _normalize_photo_date(
                r["date_time"], r["file_path"], r["file_name"]
            )[0]
            pday = r["photo_day"] if "photo_day" in row_keys else _normalize_photo_date(
                r["date_time"], r["file_path"], r["file_name"]
            )[1]
            photos.append(
                {
                    "ref": ref,
                    "nas_photo_id": r["photo_id"],
                    "name": r["file_name"],
                    "nas_path": r["file_path"],
                    "file_dir": r["file_dir"],
                    "file_type": r["file_type"],
                    "width": r["width"],
                    "height": r["height"],
                    "date_time": r["date_time"],
                    "year_month": ym,
                    "photo_day": pday,
                    "date_label": _format_date_label(pday),
                    "city": r["city"],
                    "model": r["model"],
                    "focal_length": r["focal_length"],
                    "size_bytes": r["file_size"],
                    "local_accessible": is_ok,
                    "thumb_url": f"/api/nas/thumbnail?ref={_url_quote(ref)}",
                }
            )
        next_offset = clean_offset + len(photos)
        return {
            "mode": "album",
            "synced": True,
            "album_id": album_id,
            "year_month": year_month,
            "photo_day": photo_day,
            "only_accessible": only_accessible,
            "photos": photos,
            "total_photos": int(total),
            "offset": clean_offset,
            "next_offset": next_offset,
            "has_more": next_offset < int(total),
            "limit": clean_limit,
        }

    def _map_nas_path_to_local(
        self,
        nas_path: str,
        roots: list[NasRoot],
        *,
        require_exists: bool = True,
    ) -> Path | None:
        clean = nas_path.replace("\\", "/")
        for r in roots:
            if not r.enabled or not r.nas_prefix or not r.local_path:
                continue
            prefix = r.nas_prefix.rstrip("/")
            if clean == prefix or clean.startswith(prefix + "/"):
                rel = clean[len(prefix) :].lstrip("/")
                try:
                    target, _ = self._resolve_root_subpath(r, rel)
                    if require_exists and not target.exists():
                        continue
                    return target
                except Exception:
                    continue
        return None

    def resolve_photo_ref(self, ref: str) -> dict[str, Any]:
        """Resolve a `smb:...` or `nasdb:...` ref to a verified local/SMB Path and metadata."""
        if ref.startswith("smb:"):
            parts = ref.split(":", 2)
            if len(parts) != 3:
                raise ValueError(f"Invalid smb photo ref: {ref}")
            _, root_id, rel_path = parts
            root = self._find_root(root_id)
            local_path, clean_rel = self._resolve_root_subpath(root, rel_path)
            if not local_path.is_file():
                raise FileNotFoundError(f"Photo file not found: {clean_rel}")
            nas_posix = (
                f"{root.nas_prefix.rstrip('/')}/{clean_rel}"
                if root.nas_prefix
                else clean_rel
            )
            return {
                "ref": ref,
                "local_path": local_path,
                "display_name": local_path.name,
                "origin_ref": nas_posix,
                "nas_photo_id": None,
                "album_name": Path(clean_rel).parent.as_posix() if "/" in clean_rel else root.label,
                "taken_at": None,
                "camera_model": None,
                "width": None,
                "height": None,
            }

        if ref.startswith("nasdb:"):
            try:
                photo_id = int(ref.split(":", 1)[1])
            except ValueError as exc:
                raise ValueError(f"Invalid nasdb photo ref: {ref}") from exc
            if not self.album_db_path.is_file():
                raise FileNotFoundError("NAS album index DB has not been synced yet.")
            with sqlite3.connect(str(self.album_db_path), timeout=5.0) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM photos WHERE photo_id = ?", (photo_id,)
                ).fetchone()
                if row is None:
                    raise FileNotFoundError(f"Photo id {photo_id} not found in NAS album index.")
                album_row = conn.execute(
                    """
                    SELECT a.name FROM albums a
                    JOIN album_photos ap ON ap.album_id = a.id
                    WHERE ap.photo_id = ?
                    ORDER BY a.id DESC LIMIT 1
                    """,
                    (photo_id,),
                ).fetchone()
            cfg = self.load_config()
            local_path = self._map_nas_path_to_local(row["file_path"], cfg.roots)
            if local_path is None or not local_path.is_file():
                raise FileNotFoundError(
                    f"Photo '{row['file_path']}' is not mounted under a configured SMB/local root."
                )
            return {
                "ref": ref,
                "local_path": local_path,
                "display_name": row["file_name"],
                "origin_ref": row["file_path"],
                "nas_photo_id": photo_id,
                "album_name": album_row["name"] if album_row else row["file_dir"],
                "taken_at": row["date_time"] or None,
                "camera_model": row["model"] or None,
                "width": row["width"],
                "height": row["height"],
            }

        raise ValueError(f"Unsupported NAS photo reference format: {ref}")

    def get_or_create_thumbnail(self, ref: str, max_edge: int = 384) -> Path:
        """Return a cached JPEG thumbnail for the referenced NAS photo."""
        resolved = self.resolve_photo_ref(ref)
        src_path: Path = resolved["local_path"]
        stat = src_path.stat()
        key = hashlib.sha1(
            f"{ref}|{stat.st_mtime_ns}|{stat.st_size}|{max_edge}".encode("utf-8")
        ).hexdigest()
        thumb_path = self.thumbs_dir / f"{key}.jpg"
        if thumb_path.is_file():
            return thumb_path

        return save_image_as_jpeg(src_path, thumb_path, max_edge=max_edge, quality=84)

    def materialize_photo_for_job(self, ref: str, dest_dir: Path) -> tuple[Path, dict[str, Any]]:
        """Copy (or convert HEIC->JPG preserving EXIF) a NAS photo into a job input folder."""
        meta = self.resolve_photo_ref(ref)
        src_path: Path = meta["local_path"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        ext = src_path.suffix.lower()

        if ext in (".heic", ".heif"):
            target_path = dest_dir / f"{src_path.stem}.jpg"
            save_image_as_jpeg(src_path, target_path, quality=95)
            return target_path, meta

        target_path = dest_dir / src_path.name
        shutil.copy2(src_path, target_path)
        return target_path, meta

    def import_fnos_photo_db_file(self, source_sqlite_path: Path) -> dict[str, Any]:
        """Extract clean read-only album/photo tables from a local copy of fnOS photo.db."""
        src = Path(source_sqlite_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"fnOS photo.db copy not found: {src}")

        src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        src_conn.row_factory = sqlite3.Row
        try:
            albums = [
                dict(r)
                for r in src_conn.execute(
                    """
                    SELECT a.id, a.name, a.category, COUNT(aup.user_photo_id) AS photo_count
                    FROM user_album a
                    LEFT JOIN album_user_photo aup ON aup.album_id = a.id
                    GROUP BY a.id
                    ORDER BY photo_count DESC, a.id ASC
                    """
                )
            ]
            photos = [
                dict(r)
                for r in src_conn.execute(
                    """
                    SELECT
                        p.id AS photo_id,
                        p.file_path,
                        p.file_dir,
                        p.file_name,
                        LOWER(COALESCE(p.file_type, '')) AS file_type,
                        p.file_size,
                        p.width,
                        p.height,
                        p.date_time,
                        p.city,
                        p.model,
                        p.focal_length,
                        p.file_hash
                    FROM photo p
                    WHERE p.file_path IS NOT NULL AND p.file_name IS NOT NULL
                    """
                )
            ]
            links = [
                (int(r["album_id"]), int(r["photo_id"]))
                for r in src_conn.execute(
                    """
                    SELECT DISTINCT aup.album_id, up.photo_id
                    FROM album_user_photo aup
                    JOIN user_photo up ON up.id = aup.user_photo_id
                    WHERE up.photo_id IS NOT NULL
                    """
                )
            ]
        finally:
            src_conn.close()

        return self._write_local_album_index(albums=albums, photos=photos, links=links)

    def sync_fnos_index_via_ssh(
        self,
        *,
        host: str | None = None,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
        sudo_password: str | None = None,
        remote_db_path: str = "/usr/local/apps/@appdata/trim.photos/db/photo.db",
    ) -> dict[str, Any]:
        """Fetch a read-only metadata snapshot from fnOS `photo.db` over Paramiko SSH."""
        import paramiko

        cfg = self.load_config()
        target_host = (host or cfg.ssh_host or os.environ.get("SPATIAL_LAB_NAS_HOST", "")).strip()
        target_user = (username or cfg.ssh_user or os.environ.get("SPATIAL_LAB_NAS_USER", "")).strip()
        target_port = int(port or cfg.ssh_port or 22)
        target_pw = password or os.environ.get("SPATIAL_LAB_NAS_PASSWORD", "")
        sudo_pw = sudo_password if sudo_password is not None else target_pw

        if not target_host or not target_user:
            raise RuntimeError("NAS SSH host/user not configured.")

        remote_py = f"""
import json, sqlite3, zlib, base64
conn = sqlite3.connect("file:{remote_db_path}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
albums = [dict(r) for r in conn.execute('''
    SELECT a.id, a.name, a.category, COUNT(aup.user_photo_id) AS photo_count
    FROM user_album a
    LEFT JOIN album_user_photo aup ON aup.album_id = a.id
    GROUP BY a.id
    ORDER BY photo_count DESC, a.id ASC
''')]
photos = [dict(r) for r in conn.execute('''
    SELECT id AS photo_id, file_path, file_dir, file_name,
           LOWER(COALESCE(file_type, '')) AS file_type,
           file_size, width, height, date_time, city, model, focal_length, file_hash
    FROM photo
    WHERE file_path IS NOT NULL AND file_name IS NOT NULL
''')]
links = [[int(r[0]), int(r[1])] for r in conn.execute('''
    SELECT DISTINCT aup.album_id, up.photo_id
    FROM album_user_photo aup
    JOIN user_photo up ON up.id = aup.user_photo_id
    WHERE up.photo_id IS NOT NULL
''')]
blob = zlib.compress(json.dumps({{"albums": albums, "photos": photos, "links": links}}, ensure_ascii=False).encode("utf-8"), 6)
print(base64.b64encode(blob).decode("ascii"))
"""
        b64_script = base64.b64encode(remote_py.encode("utf-8")).decode("ascii")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            target_host,
            port=target_port,
            username=target_user,
            password=target_pw or None,
            timeout=15,
        )
        try:
            py_cmd = f'python3 -c "import base64; exec(base64.b64decode(\'{b64_script}\').decode())"'
            if sudo_pw:
                escaped = sudo_pw.replace("'", "'\"'\"'")
                full_cmd = f"printf '%s\\n' '{escaped}' | sudo -S {py_cmd}"
            else:
                full_cmd = py_cmd
            _, stdout, stderr = client.exec_command(full_cmd, timeout=60)
            out_text = stdout.read().decode("utf-8", "replace").strip()
            err_text = stderr.read().decode("utf-8", "replace").strip()
            if not out_text:
                raise RuntimeError(f"Failed to read fnOS photo index: {err_text}")
            import zlib

            payload = json.loads(zlib.decompress(base64.b64decode(out_text.splitlines()[-1])).decode("utf-8"))
        finally:
            client.close()

        result = self._write_local_album_index(
            albums=payload["albums"],
            photos=payload["photos"],
            links=[tuple(pair) for pair in payload["links"]],
        )
        cfg.ssh_host = target_host
        cfg.ssh_port = target_port
        cfg.ssh_user = target_user
        cfg.last_album_sync_at = result["synced_at"]
        self.save_config(cfg)
        return result

    def _write_local_album_index(
        self,
        *,
        albums: list[dict[str, Any]],
        photos: list[dict[str, Any]],
        links: list[tuple[int, int]],
    ) -> dict[str, Any]:
        synced_at = _utc_now_iso()
        with tempfile.NamedTemporaryFile(
            dir=str(self.catalog_dir), suffix=".db", delete=False
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)

        try:
            conn = sqlite3.connect(str(tmp_path), timeout=30.0)
            conn.executescript(
                """
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE albums (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    category INTEGER DEFAULT 0,
                    photo_count INTEGER DEFAULT 0
                );
                CREATE TABLE photos (
                    photo_id INTEGER PRIMARY KEY,
                    file_path TEXT NOT NULL,
                    file_dir TEXT,
                    file_name TEXT NOT NULL,
                    file_type TEXT,
                    file_size INTEGER,
                    width INTEGER,
                    height INTEGER,
                    date_time TEXT,
                    city TEXT,
                    model TEXT,
                    focal_length TEXT,
                    file_hash TEXT,
                    is_supported INTEGER NOT NULL DEFAULT 0,
                    is_accessible INTEGER NOT NULL DEFAULT 0,
                    year_month TEXT NOT NULL DEFAULT 'unknown',
                    photo_day TEXT NOT NULL DEFAULT 'unknown',
                    sort_key TEXT NOT NULL DEFAULT '0000-00-00T00:00:00'
                );
                CREATE TABLE album_photos (
                    album_id INTEGER NOT NULL,
                    photo_id INTEGER NOT NULL,
                    PRIMARY KEY (album_id, photo_id)
                );
                CREATE INDEX idx_nas_photos_dt ON photos(date_time DESC);
                CREATE INDEX idx_nas_photos_supported ON photos(is_supported);
                CREATE INDEX idx_nas_photos_accessible ON photos(is_supported, is_accessible, date_time DESC);
                CREATE INDEX idx_nas_photos_timeline ON photos(is_supported, is_accessible, year_month, sort_key DESC, photo_id DESC);
                CREATE INDEX idx_nas_ap_album ON album_photos(album_id);
                """
            )
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('synced_at', ?)", (synced_at,)
            )
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('timeline_indexed_at', ?)", (synced_at,)
            )
            conn.executemany(
                "INSERT INTO albums (id, name, category, photo_count) VALUES (?, ?, ?, ?)",
                [
                    (
                        int(a["id"]),
                        str(a.get("name") or f"Album {a['id']}"),
                        int(a.get("category") or 0),
                        int(a.get("photo_count") or 0),
                    )
                    for a in albums
                ],
            )
            supported_set = {ext.lstrip(".") for ext in SUPPORTED_IMAGE_EXTS} | {"jpg"}
            photo_rows = []
            supported_count = 0
            for p in photos:
                fpath = str(p["file_path"])
                fname = str(p["file_name"])
                dt_raw = str(p.get("date_time") or "")
                ftype = str(p.get("file_type") or "").lower()
                ext = Path(fname).suffix.lower()
                is_hidden = "/.@#" in fpath or fname.startswith(".")
                is_ok = 1 if (not is_hidden and (ftype in supported_set or ext in SUPPORTED_IMAGE_EXTS)) else 0
                if is_ok:
                    supported_count += 1
                ym, pday, skey = _normalize_photo_date(dt_raw, fpath, fname)
                photo_rows.append(
                    (
                        int(p["photo_id"]),
                        fpath,
                        str(p.get("file_dir") or ""),
                        fname,
                        ftype,
                        p.get("file_size"),
                        p.get("width"),
                        p.get("height"),
                        dt_raw,
                        str(p.get("city") or ""),
                        str(p.get("model") or ""),
                        str(p.get("focal_length") or ""),
                        str(p.get("file_hash") or ""),
                        is_ok,
                        0,
                        ym,
                        pday,
                        skey,
                    )
                )
            conn.executemany(
                """
                INSERT INTO photos (
                    photo_id, file_path, file_dir, file_name, file_type,
                    file_size, width, height, date_time, city, model,
                    focal_length, file_hash, is_supported, is_accessible,
                    year_month, photo_day, sort_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                photo_rows,
            )
            conn.executemany(
                "INSERT OR IGNORE INTO album_photos (album_id, photo_id) VALUES (?, ?)",
                links,
            )
            conn.commit()
            conn.close()
            tmp_path.replace(self.album_db_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        access_info = self.refresh_album_accessibility()
        return {
            "synced": True,
            "synced_at": synced_at,
            "album_count": len(albums),
            "photo_count": len(photos),
            "supported_photo_count": supported_count,
            "accessible_photo_count": access_info["accessible_count"],
        }


def _url_quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")
