"""Adapter routing 3D Lab `/api/nas/*` endpoints through Album HTTP API (`8810`) first, with legacy SMB fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class NasPhotoAdapter:
    """Single integration boundary between 3D Lab routes and photo storage backends."""

    def __init__(self, album_client: Any, legacy_manager: Any) -> None:
        self.album_client = album_client
        self.legacy_manager = legacy_manager

    def is_album_api_enabled(self) -> bool:
        return bool(self.album_client.load_config().base_url)

    def get_status(self) -> dict[str, object]:
        if self.is_album_api_enabled():
            h = self.album_client.health()
            stats = h.get("stats") or {}
            return {
                "mode": "album_api",
                "configured": True,
                "reachable": bool(h.get("reachable")),
                "album_api_url": h.get("base_url", ""),
                "auto_publish": bool(h.get("auto_publish", True)),
                "stats": stats,
                "error": h.get("error"),
                "roots": [],
                "album_index": {
                    "synced": bool(h.get("reachable")),
                    "photo_count": stats.get("active_photos", 0),
                    "paired_raw_hidden": stats.get("paired_raw_hidden", 0),
                    "model_3d_count": stats.get("model_3d_count", 0),
                    "video_export_count": stats.get("video_export_count", 0),
                },
            }
        legacy = self.legacy_manager.get_status()
        return {"mode": "legacy_smb", **legacy}

    def list_albums(self, *, hide_paired_raw: bool = True) -> dict[str, object]:
        st = self.get_status()
        if self.is_album_api_enabled():
            res = self.album_client.list_albums(hide_paired_raw=hide_paired_raw)
            return {"status": st, **res}
        return {
            "status": st,
            "albums": self.legacy_manager.list_albums(),
        }

    def list_locations(
        self,
        *,
        album_id: str | None = None,
        hide_paired_raw: bool = True,
    ) -> dict[str, object]:
        if self.is_album_api_enabled():
            return self.album_client.list_locations(
                album_id=(album_id or "all"),
                hide_paired_raw=hide_paired_raw,
            )
        return {"total_with_location": 0, "unknown_count": 0, "locations": []}

    def get_timeline(
        self,
        *,
        album_id: str | None = None,
        location: str | None = None,
        query: str = "",
        only_accessible: bool = True,
        hide_paired_raw: bool = True,
    ) -> dict[str, object]:
        if self.is_album_api_enabled():
            res = self.album_client.get_timeline(
                album_id=(album_id or "all"),
                location=location,
                query=query,
                hide_paired_raw=hide_paired_raw,
            )
            res.setdefault("synced", True)
            res["mode"] = "album_api"
            return res
        legacy_album_id = int(album_id) if album_id and album_id.isdigit() else None
        return self.legacy_manager.list_timeline_buckets(
            album_id=legacy_album_id,
            query=query,
            only_accessible=only_accessible,
        )

    def list_photos(
        self,
        *,
        album_id: str | None = None,
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        query: str = "",
        only_accessible: bool = True,
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        limit: int = 60,
        offset: int = 0,
    ) -> dict[str, object]:
        if self.is_album_api_enabled():
            res = self.album_client.list_photos(
                album_id=(album_id or "all"),
                year_month=year_month,
                photo_day=photo_day,
                location=location,
                query=query,
                hide_paired_raw=hide_paired_raw,
                only_with_3d=only_with_3d,
                offset=offset,
                limit=limit,
            )
            res.setdefault("synced", True)
            res["mode"] = "album_api"
            return res
        legacy_album_id = int(album_id) if album_id and album_id.isdigit() else None
        return self.legacy_manager.list_album_photos(
            album_id=legacy_album_id,
            year_month=year_month,
            photo_day=photo_day,
            query=query,
            only_accessible=only_accessible,
            limit=limit,
            offset=offset,
        )

    def browse(
        self,
        *,
        root_id: str | None = None,
        rel_path: str = "",
        query: str = "",
        limit: int = 60,
        offset: int = 0,
    ) -> dict[str, object]:
        if self.is_album_api_enabled():
            q = query.strip() or rel_path.strip()
            res = self.album_client.list_photos(
                album_id=(root_id or "all"),
                query=q,
                offset=offset,
                limit=limit,
            )
            res["mode"] = "album_api"
            return res
        return self.legacy_manager.browse_folder(
            root_id=root_id,
            rel_path=rel_path,
            query=query,
            limit=limit,
            offset=offset,
        )

    def refresh_accessibility(self) -> dict[str, object]:
        if self.is_album_api_enabled():
            return {"mode": "album_api", "result": self.album_client.health()}
        return {"result": self.legacy_manager.refresh_album_accessibility()}

    def fetch_thumbnail(self, ref: str, max_edge: int = 384) -> tuple[str, bytes | Path]:
        if ref.startswith("album:"):
            pid = int(ref.split(":", 1)[1])
            return "bytes", self.album_client.fetch_thumbnail_bytes(pid, max_edge=max_edge)
        thumb_path = self.legacy_manager.get_or_create_thumbnail(ref, max_edge=max_edge)
        return "path", thumb_path
