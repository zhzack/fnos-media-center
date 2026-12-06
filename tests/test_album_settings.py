"""设置读写的往返契约。

M4 拆分 `store.py` 时漏了 `import json`，而 `get_settings()` 只有在「库里已经
存过设置」时才会走到 `json.loads`。测试库都是全新的，那条分支从没被执行，
于是本地 78 条全绿、CI 也绿，生产一启动就 NameError 崩掉。

这个文件把那条分支钉死：写进去 → 读回来。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ALBUM_SERVER_DIR = (
    Path(__file__).resolve().parents[1] / "fnos-apps" / "spatial_album" / "app" / "server"
)
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.store import AlbumStore  # noqa: E402


def _make_store(tmp_path: Path) -> AlbumStore:
    lib = tmp_path / "lib"
    lib.mkdir()
    return AlbumStore(
        tmp_path / "data",
        default_roots=[{"library_id": "main", "label": "图库", "root_path": str(lib)}],
    )


def test_settings_roundtrip_when_meta_is_not_empty(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    # 空库：走 DEFAULT_SETTINGS，不碰 json
    assert store.get_settings()["default_hide_raw"] is True

    updated = store.update_settings({"default_hide_raw": False, "album_exclude_globs": "*.tmp"})
    assert updated["default_hide_raw"] is False

    # 关键一步：meta 里已有 JSON，这条路径以前会 NameError
    again = store.get_settings()
    assert again["default_hide_raw"] is False
    assert again["album_exclude_globs"] == "*.tmp"
    # 没改的键仍取默认值，不是被整份覆盖掉
    assert again["auto_skip_movie_libs"] is True
    assert again["player_shortcuts"] == store.DEFAULT_SETTINGS["player_shortcuts"]


def test_settings_tolerates_corrupt_json_in_meta(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES ('unified_settings', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("{not json",),
        )

    merged = store.get_settings()
    assert merged["default_hide_raw"] is True


def test_settings_nested_player_shortcuts_are_merged_not_replaced(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    defaults = dict(store.DEFAULT_SETTINGS["player_shortcuts"])
    only_key = next(iter(defaults))

    store.update_settings({"player_shortcuts": {only_key: "Ctrl+Shift+X"}})
    merged = store.get_settings()["player_shortcuts"]

    assert merged[only_key] == "Ctrl+Shift+X"
    for k, v in defaults.items():
        if k != only_key:
            assert merged[k] == v, f"嵌套键 {k} 被整份替换掉了"


def test_meta_table_is_shared_by_settings_and_other_keys(tmp_path: Path) -> None:
    """`meta` 是通用 KV，别把设置写死成唯一用途。"""
    store = _make_store(tmp_path)
    store.update_settings({"default_hide_raw": False})

    with sqlite3.connect(store.db_path) as conn:
        keys = {r[0] for r in conn.execute("SELECT key FROM meta")}
    assert "unified_settings" in keys
