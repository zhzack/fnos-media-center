"""Cross-domain contract exposed by the cinema domain."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class CinemaQuery(Protocol):
    """Read-only interface exported by cinema to peer domains (e.g., bangumi, acquire)."""

    def list_library_roots(self) -> list[str]: ...
    def get_movie(self, movie_id: int) -> dict[str, Any] | None: ...
    def movie_exists(self, movie_id: int) -> bool: ...
