"""部署脚本的契约测试。

这两个脚本的价值全在「别静默出错」：
- 相册 deploy.py 曾经用白名单列模块，新增模块漏登记时上传成功、远端没变；
- 仓库根的定位曾经写死 `parents[1]`，目录一挪就静默指错。
所以这里把这两条约束钉住，避免以后有人「顺手改回去」。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_PY = REPO_ROOT / "apps" / "album" / "scripts" / "deploy.py"
DEPLOY_3D_PY = REPO_ROOT / "scripts" / "deploy_studio3d.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def deploy():
    return _load(DEPLOY_PY, "album_deploy")


@pytest.fixture(scope="module")
def deploy3d():
    return _load(DEPLOY_3D_PY, "studio3d_deploy")


# ------------------------------------------------------------ 相册 deploy.py

def test_local_modules_comes_from_directory_not_whitelist(deploy, tmp_path, monkeypatch):
    """目录里新增一个模块，就必须出现在上传清单里（白名单时代会漏掉）。"""
    for name in ("app.py", "__init__.py", "brand_new_module.py"):
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignore me", encoding="utf-8")
    monkeypatch.setattr(deploy, "SERVER_DIR", tmp_path)

    names = [p.name for p in deploy.local_modules()]

    assert "brand_new_module.py" in names
    assert names == ["__init__.py", "app.py", "brand_new_module.py"]


def test_local_modules_rejects_empty_dir(deploy, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy, "SERVER_DIR", tmp_path)
    with pytest.raises(SystemExit):
        deploy.local_modules()


def test_local_modules_rejects_zero_byte_module(deploy, tmp_path, monkeypatch):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "half_written.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(deploy, "SERVER_DIR", tmp_path)
    with pytest.raises(SystemExit):
        deploy.local_modules()


def test_lab_root_is_found_by_markers_not_depth(deploy):
    """从 app 目录向上找，结果必须是仓库根——与目录层数无关。"""
    assert deploy.lab_root() == REPO_ROOT


def test_lab_root_honours_env(deploy, monkeypatch):
    monkeypatch.setenv("SPATIAL_LAB_ROOT", str(REPO_ROOT))
    assert deploy.lab_root() == REPO_ROOT


def test_lab_root_rejects_bad_env(deploy, monkeypatch, tmp_path):
    monkeypatch.setenv("SPATIAL_LAB_ROOT", str(tmp_path))
    with pytest.raises(SystemExit):
        deploy.lab_root()


def test_nas_config_lives_at_repo_root(deploy):
    assert deploy.nas_config_path() == REPO_ROOT / "outputs" / "catalog" / "nas_config.json"


# ------------------------------------------------------------ deploy_studio3d.py

def test_studio3d_payload_covers_src_and_viewer(deploy3d):
    members = [m for _, m in deploy3d.payload()]
    assert any(m.startswith("src/spatial_lab/") for m in members)
    assert "viewer/index.html" in members


def test_studio3d_payload_keeps_remote_layout_out_of_repo_structure(deploy3d):
    """仓库搬到 apps/studio3d/ 后，远端落点必须还是 src/ + packages/ + viewer/。

    NAS 上的 run_studio3d.sh 用 `PYTHONPATH=src:packages`，api_app 用
    `project_root/viewer` 找首页。如果 payload 把仓库结构原样透传，
    解压后源码会落到 REMOTE_ROOT/apps/studio3d/src/...，服务起来就是
    ModuleNotFoundError——而 md5 校验、备份、重启全都"成功"。
    """
    members = [m for _, m in deploy3d.payload()]
    assert not [m for m in members if m.startswith("apps/")], (
        "归档内出现了仓库结构前缀 apps/，远端布局会被打乱"
    )
    assert all(
        m.startswith(("src/", "packages/", "viewer/")) for m in members
    ), f"归档内存在未知落点：{sorted({m.split('/')[0] for m in members})}"


def test_studio3d_payload_skips_caches(deploy3d):
    members = [m for _, m in deploy3d.payload()]
    assert not [m for m in members if "__pycache__" in m or m.endswith(".pyc")]


def test_studio3d_payload_uses_posix_paths(deploy3d):
    """tar 归档里必须是 / 分隔；反斜杠会在 Linux 上解出一个名字带 \\ 的文件。"""
    assert all("\\" not in m for _, m in deploy3d.payload())


def test_studio3d_unit_points_at_selfcheck_runner():
    unit = (REPO_ROOT / "scripts" / "studio3d" / "spatial-3d-lab.service").read_text(encoding="utf-8")
    assert "ExecStart=/vol1/@appdata/spatial-3d-lab/scripts/run_studio3d.sh" in unit
    # 解释器不写死在 unit 里，由 runner 用 SPATIAL_LAB_PYTHON 解析——
    # 写死会让"换个 venv"变成改 systemd 文件。
    assert "spatial_album/.venv/bin/python" not in unit


def test_studio3d_runner_is_part_of_deploy_contract(deploy3d):
    """runner 决定 PYTHONPATH，必须与代码一起部署，不能是"可选安装"。

    2026-12-06：代码已经依赖 packages/，NAS 上那份 runner 还写着只有 src。
    部署脚本只同步 src/packages/viewer，于是 md5 全对、重启"成功"、
    服务起不来（ModuleNotFoundError: media_clients）。
    """
    names = [local.name for local, _ in deploy3d.UNIT_FILES]
    assert "run_studio3d.sh" in names, "runner 必须进 UNIT_FILES，否则改了 PYTHONPATH 不会生效"
    assert "spatial-3d-lab.service" in names


def test_studio3d_stale_unit_files_reports_missing_remote(deploy3d, monkeypatch):
    """远端读不到 md5（文件不存在 / 权限不足）时，必须判定为"过期"而不是"一致"。"""
    monkeypatch.setattr(deploy3d, "root_sh", lambda *a, **k: "")
    stale = deploy3d.stale_unit_files()
    assert len(stale) == len(deploy3d.UNIT_FILES)
    assert {name for name, _ in stale} == {p.name for p, _ in deploy3d.UNIT_FILES}


def test_studio3d_runner_pythonpath_covers_packages():
    """runner 的 PYTHONPATH 必须同时含 src 与 packages。

    只含 src 时，`from media_clients.album_client import ...` 会 ModuleNotFoundError，
    而自检脚本恰好会在这一步报"模块导入失败"，所以这条断言等价于"服务能起来"。
    """
    runner = (REPO_ROOT / "scripts" / "studio3d" / "run_studio3d.sh").read_text(encoding="utf-8")
    assert "PKG_DIR" in runner, "runner 里没有 packages 目录变量"
    assert 'PY_PATH="${SRC_DIR}:${PKG_DIR}"' in runner


def test_runner_script_is_lf_and_has_shebang():
    """CRLF 会让 shebang 变成 `/bin/sh\\r`，报错是 bad interpreter，极难定位。"""
    raw = (REPO_ROOT / "scripts" / "studio3d" / "run_studio3d.sh").read_bytes()
    assert raw.startswith(b"#!/bin/sh\n")
    assert b"\r\n" not in raw
