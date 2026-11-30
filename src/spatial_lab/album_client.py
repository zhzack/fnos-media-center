"""HTTP client connecting spatial-3d-lab exclusively via the standalone fnOS Album API."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx


@dataclass
class AlbumApiConfig:
    """Configuration for connecting to the standalone fnOS Spatial Album App."""

    base_url: str = ""
    auto_publish: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _filename_from_cd(header_val: str | None, fallback: str) -> str:
    if not header_val:
        return fallback
    m_star = re.search(r"filename\*=(?:UTF-8|utf-8)''([^;\s]+)", header_val)
    if m_star:
        return Path(unquote(m_star.group(1))).name
    m = re.search(r'filename="?([^";]+)"?', header_val)
    if m:
        return Path(m.group(1)).name
    return fallback


class RemoteAlbumClient:
    """Consume the standalone fnOS Spatial Album App purely over HTTP API."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.catalog_dir = self.project_root / "outputs" / "catalog"
        self.config_path = self.catalog_dir / "album_config.json"
        self.catalog_dir.mkdir(parents=True, exist_ok=True)

    def load_config(self) -> AlbumApiConfig:
        env_url = os.environ.get("SPATIAL_LAB_ALBUM_API", "").strip().rstrip("/")
        if self.config_path.is_file():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                return AlbumApiConfig(
                    base_url=(raw.get("base_url") or env_url).strip().rstrip("/"),
                    auto_publish=bool(raw.get("auto_publish", True)),
                )
            except Exception:
                pass
        return AlbumApiConfig(base_url=env_url, auto_publish=True)

    def save_config(self, cfg: AlbumApiConfig) -> AlbumApiConfig:
        clean = AlbumApiConfig(
            base_url=cfg.base_url.strip().rstrip("/"),
            auto_publish=bool(cfg.auto_publish),
        )
        self.config_path.write_text(
            json.dumps(clean.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return clean

    def _require_url(self) -> str:
        url = self.load_config().base_url
        if not url:
            raise RuntimeError("尚未配置飞牛独立相册 App 接口地址 (album_api_url)。")
        return url

    def health(self) -> dict[str, Any]:
        cfg = self.load_config()
        if not cfg.base_url:
            return {"configured": False, "reachable": False, "base_url": "", "auto_publish": cfg.auto_publish}
        try:
            r = httpx.get(f"{cfg.base_url}/api/v1/health", timeout=4.0)
            r.raise_for_status()
            payload = r.json()
            payload.update({"configured": True, "reachable": True, "base_url": cfg.base_url, "auto_publish": cfg.auto_publish})
            return payload
        except Exception as exc:
            return {
                "configured": True,
                "reachable": False,
                "base_url": cfg.base_url,
                "auto_publish": cfg.auto_publish,
                "error": str(exc),
            }

    def list_albums(self, *, hide_paired_raw: bool = True) -> dict[str, Any]:
        base = self._require_url()
        r = httpx.get(
            f"{base}/api/v1/albums",
            params={"hide_paired_raw": hide_paired_raw},
            timeout=10.0,
        )
        r.raise_for_status()
        return r.json()

    def list_locations(
        self,
        *,
        album_id: str = "all",
        hide_paired_raw: bool = True,
    ) -> dict[str, Any]:
        base = self._require_url()
        r = httpx.get(
            f"{base}/api/v1/locations",
            params={"album_id": album_id, "hide_paired_raw": hide_paired_raw},
            timeout=15.0,
        )
        r.raise_for_status()
        return r.json()

    def get_timeline(
        self,
        *,
        album_id: str = "all",
        location: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
    ) -> dict[str, Any]:
        base = self._require_url()
        params: dict[str, Any] = {"album_id": album_id, "query": query, "hide_paired_raw": hide_paired_raw}
        if location:
            params["location"] = location
        r = httpx.get(
            f"{base}/api/v1/timeline",
            params=params,
            timeout=15.0,
        )
        r.raise_for_status()
        return r.json()

    def list_photos(
        self,
        *,
        album_id: str = "all",
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        offset: int = 0,
        limit: int = 48,
    ) -> dict[str, Any]:
        base = self._require_url()
        params: dict[str, Any] = {
            "hide_paired_raw": hide_paired_raw,
            "only_with_3d": only_with_3d,
            "offset": offset,
            "limit": limit,
        }
        if year_month:
            params["year_month"] = year_month
        if photo_day:
            params["photo_day"] = photo_day
        if location:
            params["location"] = location
        if query:
            params["query"] = query
        r = httpx.get(f"{base}/api/v1/albums/{album_id}/photos", params=params, timeout=15.0)
        r.raise_for_status()
        data = r.json()
        # Rewrite thumb_url to proxy cleanly through spatial-3d-lab API
        for p in data.get("photos", []):
            pid = p["photo_id"]
            p["ref"] = f"album:{pid}"
            p["name"] = p["file_name"]
            p["nas_path"] = p["file_path"]
            p["local_accessible"] = True
            p["model"] = p.get("camera_model") or ""
            p["thumb_url"] = f"/api/nas/thumbnail?ref=album:{pid}"
        return data

    def fetch_thumbnail_bytes(self, photo_id: int, max_edge: int = 384) -> bytes:
        base = self._require_url()
        r = httpx.get(
            f"{base}/api/v1/photos/{photo_id}/thumb",
            params={"max_edge": max_edge},
            timeout=20.0,
        )
        r.raise_for_status()
        return r.content

    def download_photo_for_job(self, photo_id: int, dest_dir: Path) -> tuple[Path, dict[str, Any]]:
        """Download EXIF-preserved image via Album App HTTP API for 3D generation."""
        base = self._require_url()
        dest_dir.mkdir(parents=True, exist_ok=True)
        r = httpx.get(
            f"{base}/api/v1/photos/{photo_id}/original",
            params={"convert_for_3d": True},
            timeout=60.0,
        )
        r.raise_for_status()
        fname = _filename_from_cd(r.headers.get("content-disposition"), f"album_{photo_id}.jpg")
        target = dest_dir / fname
        target.write_bytes(r.content)
        meta = {
            "ref": f"album:{photo_id}",
            "display_name": fname,
            "origin_ref": f"{base}/api/v1/photos/{photo_id}/original",
            "nas_photo_id": photo_id,
            "album_name": "飞牛空间相册",
            "taken_at": None,
            "camera_model": None,
            "width": None,
            "height": None,
        }
        return target, meta

    def publish_artifact(
        self,
        *,
        file_paths: list[tuple[Path, str]],
        artifact_kind: str,
        method: str,
        title: str,
        notes: str = "",
        job_id: str | None = None,
        source_photo_id: int | None = None,
        parent_artifact_id: str | None = None,
        metrics: dict[str, Any] | None = None,
        script: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Upload generated `.ply`/previews or `.mp4`/`.gif` back to the NAS Album App."""
        base = self._require_url()
        roles = {p.name: role for p, role in file_paths}
        data: dict[str, str] = {
            "artifact_kind": artifact_kind,
            "method": method,
            "title": title,
            "notes": notes,
            "roles_json": json.dumps(roles, ensure_ascii=False),
            "metrics_json": json.dumps(metrics or {}, ensure_ascii=False),
            "script_json": json.dumps(script or {}, ensure_ascii=False),
        }
        if job_id:
            data["job_id"] = job_id
        if source_photo_id is not None:
            data["source_photo_id"] = str(source_photo_id)
        if parent_artifact_id:
            data["parent_artifact_id"] = parent_artifact_id

        opened = []
        try:
            multipart = []
            for path, _role in file_paths:
                fh = path.open("rb")
                opened.append(fh)
                multipart.append(("files", (path.name, fh, "application/octet-stream")))
            r = httpx.post(
                f"{base}/api/v1/artifacts",
                data=data,
                files=multipart,
                timeout=180.0,
            )
            r.raise_for_status()
            return r.json()["artifact"]
        finally:
            for fh in opened:
                fh.close()

    def list_artifacts(self, **params: Any) -> dict[str, Any]:
        base = self._require_url()
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        r = httpx.get(f"{base}/api/v1/artifacts", params=clean, timeout=15.0)
        r.raise_for_status()
        payload = r.json()
        for item in payload.get("items", []):
            for f in item.get("files", []):
                if f.get("url", "").startswith("/"):
                    f["remote_url"] = f"{base}{f['url']}"
            if item.get("thumb_url", "").startswith("/"):
                item["remote_thumb_url"] = f"{base}{item['thumb_url']}"
        return payload

    def fetch_artifact_file_bytes(self, artifact_id: str, filename: str) -> bytes:
        base = self._require_url()
        r = httpx.get(f"{base}/api/v1/artifacts/{artifact_id}/files/{filename}", timeout=120.0)
        r.raise_for_status()
        return r.content
