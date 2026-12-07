"""Platform-level infrastructure for spatial_album (observability, request context, unified errors)."""

from spatial_album.platform.observability import get_request_id, install_observability

__all__ = ["get_request_id", "install_observability"]
