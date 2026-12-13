"""Unified SQLite connection factory for spatial_album.

All domains share ``album_app.db`` in WAL mode. Opening connections through this
helper guarantees consistent PRAGMA configuration (``journal_mode=WAL``,
``foreign_keys=ON``, ``busy_timeout``, ``synchronous=NORMAL``) and ``sqlite3.Row``
without pulling in FastAPI or third-party dependencies (safe for CLI scripts).
"""

from __future__ import annotations

from pathlib import Path
import sqlite3


def open_sqlite(
    db_path: str | Path,
    *,
    timeout: float = 30.0,
    check_same_thread: bool = False,
    foreign_keys: bool = True,
    wal: bool = True,
    busy_timeout_ms: int = 15000,
    row_factory: bool = True,
) -> sqlite3.Connection:
    """Open a configured SQLite connection with consistent WAL / FK / busy_timeout pragmas."""
    conn = sqlite3.connect(str(db_path), timeout=timeout, check_same_thread=check_same_thread)
    if row_factory:
        conn.row_factory = sqlite3.Row
    if busy_timeout_ms > 0:
        conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys=ON")
    return conn
