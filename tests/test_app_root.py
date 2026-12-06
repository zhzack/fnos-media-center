"""8765 应用根目录解析的契约测试（M7b）。

背景：`api_app.main()` 曾用 `parents[2]` 反推根目录，`run_studio3d.sh` 自己算
`APP_ROOT` 但不导出。两边当时都对，靠的是「目录刚好三层」；M7a 搬目录时这类
耦合差点再次埋雷——错位的后果是首页 404 而 API 照常 200，最容易被当成"部署成功"。
所以这里钉死三件事：
1. 环境变量优先；
2. 没设环境变量时按标记文件（viewer/index.html + src/spatial_lab）向上找；
3. runner 必须把 APP_ROOT 导出成 SPATIAL_LAB_ROOT，否则 1、2 都白搭。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from spatial_lab import paths

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER = REPO_ROOT / "scripts" / "studio3d" / "run_studio3d.sh"


def test_env_var_wins(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path))
    assert paths.app_root() == tmp_path.resolve()


def test_env_var_expands_user(monkeypatch):
    monkeypatch.setenv(paths.ENV_VAR, "~")
    assert paths.app_root() == Path.home().resolve()


def test_falls_back_to_marker_scan_in_repo(monkeypatch):
    monkeypatch.delenv(paths.ENV_VAR, raising=False)
    root = paths.app_root()
    assert root.name == "studio3d", f"应定位到 apps/studio3d，实际 {root}"
    assert (root / "viewer" / "index.html").is_file()
    assert (root / "src" / "spatial_lab").is_dir()


def test_last_resort_is_three_parents(monkeypatch, tmp_path: Path):
    """标记文件都不存在时退回旧行为（parents[2]），且不抛异常——服务要能起来。"""
    monkeypatch.delenv(paths.ENV_VAR, raising=False)
    fake = tmp_path / "a" / "b" / "c" / "spatial_lab" / "paths.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("", encoding="utf-8")
    monkeypatch.setattr(paths, "_THIS_FILE", fake.resolve())
    assert paths.app_root() == fake.resolve().parents[2]


def test_no_layer_count_when_markers_present(monkeypatch, tmp_path: Path):
    """只要标记齐全，层数多少都能找到——这才是 M7b 要的效果。"""
    monkeypatch.delenv(paths.ENV_VAR, raising=False)
    app = tmp_path / "任意深" / "层" / "studio3d"
    (app / "viewer").mkdir(parents=True)
    (app / "viewer" / "index.html").write_text("<html></html>", encoding="utf-8")
    (app / "src" / "spatial_lab").mkdir(parents=True)
    fake = app / "src" / "spatial_lab" / "paths.py"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setattr(paths, "_THIS_FILE", fake.resolve())
    assert paths.app_root() == app.resolve()


def test_runner_exports_root():
    """runner 只算不导出时，systemd 下的 8765 又会退回层数推断。"""
    script = RUNNER.read_text(encoding="utf-8")
    assert 'SPATIAL_LAB_ROOT="${APP_ROOT}"' in script, "run_studio3d.sh 必须导出 APP_ROOT"
    assert "exec env" in script
    assert not script.startswith("\ufeff"), "runner 被 Windows 编辑器加了 BOM，sh 会报错"


def test_api_app_does_not_recount_parents():
    """防止有人把 parents[2] 再抄回 api_app/cli。"""
    for rel in ("src/spatial_lab/api_app.py", "src/spatial_lab/cli.py"):
        text = (REPO_ROOT / "apps" / "studio3d" / rel).read_text(encoding="utf-8")
        assert "parents[2]" not in text, f"{rel} 又出现了层数推断，改用 paths.app_root()"
