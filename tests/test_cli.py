"""Tests for unified CLI subcommands."""

import json
from pathlib import Path

from PIL import Image

from spatial_lab.cli import main


def test_cli_check_json(capsys):
    exit_code = main(["check", "--json"])
    assert exit_code == 0
    data = json.loads(capsys.readouterr().out)
    assert "solutions" in data
    assert len(data["solutions"]) == 6


def test_cli_init_and_prepare_and_inspect(tmp_path: Path, capsys):
    exit_code = main(["init-scene", "toy", "--base-dir", str(tmp_path)])
    assert exit_code == 0
    capsys.readouterr()

    raw_dir = tmp_path / "toy" / "raw"
    out_dir = tmp_path / "toy" / "images"
    Image.new("RGB", (640, 480), (50, 100, 150)).save(raw_dir / "img.jpg")

    exit_code = main(["prepare-images", str(raw_dir), str(out_dir), "--max-edge", "320"])
    assert exit_code == 0
    assert (out_dir / "frame_0001.jpg").is_file()
    capsys.readouterr()

    ply_path = tmp_path / "toy" / "outputs" / "cloud.ply"
    ply_path.write_text(
        "ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\n1.0 2.0 3.0\n",
        encoding="ascii",
    )
    exit_code = main(["inspect-ply", str(ply_path), "--json"])
    assert exit_code == 0
    ply_data = json.loads(capsys.readouterr().out)
    assert ply_data["vertex_count"] == 1
    assert ply_data["kind"] == "point_cloud"
