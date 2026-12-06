"""8090 部署脚本的契约测试。

这个脚本的价值和风险都在同一处：它**写线上目录**。所以两条约束要钉住：

1. 同步清单是白名单——`config.json`、`history/`、`downloads/`、`fnos_tool.sh`
   绝不能进包，否则一次部署就覆盖掉线上配置、台账，或把 NAS 上那份含明文
   sudo 密码的脚本换成仓库版；
2. 远端落点与仓库结构解耦——`packages/media_core` 必须落到服务目录下的
   `packages/media_core`，`pkg_path.py` 才找得到（否则 code_parser import 失败）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "deploy_media_hub.py"
SERVICE_DIR = REPO_ROOT / "services" / "media-organizer"


@pytest.fixture(scope="module")
def deploy_hub():
    spec = importlib.util.spec_from_file_location("deploy_media_hub", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_payload_covers_service_code(deploy_hub):
    members = {m for _, m in deploy_hub.payload()}
    for required in (
        "web_app.py",
        "web_api.py",
        "web_handlers.py",
        "aria2_service.py",
        "pkg_path.py",
        "code_parser.py",
        "requirements.txt",
        "web/index.html",
    ):
        assert required in members, f"{required} 没进同步清单"


def test_payload_includes_shared_package_at_remote_layout(deploy_hub):
    members = {m for _, m in deploy_hub.payload()}
    assert "packages/media_core/__init__.py" in members
    assert "packages/media_core/codes.py" in members
    # 仓库结构不能被透传：远端是服务目录下的 packages/，不是 services/... 那一套
    assert not any(m.startswith("services/") for m in members)


def test_payload_never_contains_runtime_data(deploy_hub):
    members = {m for _, m in deploy_hub.payload()}
    forbidden = {"config.json", "input_codes.txt", "fnos_tool.sh"}
    assert not (members & forbidden), f"运行时文件混进清单：{members & forbidden}"
    assert not any(m.startswith(("history/", "downloads/", "logs/")) for m in members)


def test_payload_has_no_duplicates(deploy_hub):
    members = [m for _, m in deploy_hub.payload()]
    assert len(members) == len(set(members))


def test_payload_paths_exist_and_are_files(deploy_hub):
    for local, member in deploy_hub.payload():
        assert local.is_file(), f"{member} 的来源不存在：{local}"


def test_remote_root_matches_runbook(deploy_hub):
    """路径写错的话部署会"成功"到一个没人读的目录。"""
    assert deploy_hub.REMOTE_ROOT == "/vol1/1000/tools/media-organizer"
    assert deploy_hub.SERVICE == "fnos-media-hub"
    assert deploy_hub.PORT == 8090


def test_backup_dir_is_outside_service_dir(deploy_hub):
    """备份放在服务目录里会被下次同步带上去，也占服务目录空间。"""
    assert not deploy_hub.BACKUP_ROOT.startswith(deploy_hub.REMOTE_ROOT)


def test_payload_bytes_normalizes_crlf(deploy_hub, tmp_path: Path):
    """Windows 检出是 CRLF，上传与 md5 比对必须用同一份归一化字节。"""
    py = tmp_path / "x.py"
    py.write_bytes(b"a = 1\r\nb = 2\r\n")
    assert deploy_hub.payload_bytes(py) == b"a = 1\nb = 2\n"
    binary = tmp_path / "x.bin"
    binary.write_bytes(b"a\r\nb")
    assert deploy_hub.payload_bytes(binary) == b"a\r\nb"


def test_script_does_not_touch_unit_files(deploy_hub):
    """unit 的 ExecStart 仍是 python3 web_app.py，改 unit 要 root，脚本不该碰。"""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "ExecStart" not in text
    assert "/etc/systemd/system" not in text
