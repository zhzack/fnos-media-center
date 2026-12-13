"""Platform-level infrastructure for spatial_album (DB factory, observability, security, unified errors)."""

from spatial_album.platform.db import open_sqlite
from spatial_album.platform.observability import get_request_id, install_observability
from spatial_album.platform.security import install_security, is_origin_allowed

__all__ = ["get_request_id", "install_observability", "install_security", "is_origin_allowed", "open_sqlite"]
