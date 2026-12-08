"""Cross-domain contract exposed by the acquire domain."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

_INPROC_HUB_SENTINELS = frozenset({"", "internal", "inproc"})


def is_inproc_hub_url(hub_base_url: str) -> bool:
    """Return True when caller targets the built-in 8810 acquire engine rather than an external URL."""
    cleaned = str(hub_base_url or "").strip().rstrip("/").lower()
    return cleaned in _INPROC_HUB_SENTINELS


@runtime_checkable
class AcquirePort(Protocol):
    """In-process acquisition capability exposed to cinema and bangumi domains."""

    def get_aria2_tasks(self) -> dict[str, Any]: ...
    def get_qb_tasks(self, *, exclude_jav: bool = False) -> dict[str, Any]: ...
    def download(self, payload: dict[str, Any], *, exclude_jav: bool = False) -> dict[str, Any]: ...
    def qb_push(self, payload: dict[str, Any], *, exclude_jav: bool = False) -> dict[str, Any]: ...
    def qb_task_action(self, action: str, torrent_hash: str, *, delete_files: bool = False) -> dict[str, Any]: ...
    def task_action(self, action: str, gid: str) -> dict[str, Any]: ...
    def search(self, payload: dict[str, Any], *, exclude_jav: bool = False) -> dict[str, Any]: ...
