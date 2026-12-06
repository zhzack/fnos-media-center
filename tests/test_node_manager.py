"""`NodeManager` 构造时对 `/root/.ssh` 的探测必须是"读不到就当没有"。

背景：原实现用 `(SSH_DIR / "config").is_file()` 判断，非 root 身份下父目录
`/root` 是 0700，`stat()` 抛 `PermissionError` 而不是返回 False。构造函数一炸，
整个相册应用起不来——CI 第一次跑就撞上，连带 24 条用例失败。
"""

from __future__ import annotations

import sys
from pathlib import Path

ALBUM_SERVER_DIR = (
    Path(__file__).resolve().parents[1] / "fnos-apps" / "spatial_album" / "app" / "server"
)
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import nodes  # noqa: E402


def test_read_ssh_config_returns_empty_when_dir_missing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(nodes, "SSH_DIR", tmp_path / "no-such-dir" / ".ssh")
    assert nodes.read_ssh_config() == ""


def test_read_ssh_config_swallows_permission_error(monkeypatch) -> None:
    def boom(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_text", boom)
    assert nodes.read_ssh_config() == ""


def test_node_manager_init_survives_unreadable_ssh_dir(tmp_path: Path, monkeypatch) -> None:
    """构造不能依赖"能读到 /root/.ssh/config"这个前提。"""
    monkeypatch.setattr(nodes, "SSH_DIR", tmp_path / "locked" / ".ssh")
    mgr = nodes.NodeManager(tmp_path / "album_app.db")
    assert mgr.list_nodes() == []
