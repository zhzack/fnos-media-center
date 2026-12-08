"""Media acquisition domain: torrent search, Aria2/qBittorrent download, history, and tools."""

from __future__ import annotations

from spatial_album.acquire.contract import AcquirePort, is_inproc_hub_url
from spatial_album.acquire.routes import register_acquire_routes
from spatial_album.acquire.service import AcquireService

__all__ = ["AcquirePort", "AcquireService", "is_inproc_hub_url", "register_acquire_routes"]
