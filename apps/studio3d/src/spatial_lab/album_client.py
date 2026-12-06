"""Compatibility re-export of shared `media_clients.album_client`."""

from __future__ import annotations

from media_clients.album_client import AlbumApiConfig, RemoteAlbumClient, _filename_from_cd

__all__ = ["AlbumApiConfig", "RemoteAlbumClient", "_filename_from_cd"]
