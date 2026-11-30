"""Tests for ASCII and binary PLY inspection."""

import struct
from pathlib import Path

from spatial_lab.ply_inspector import inspect_ply


def test_inspect_ascii_mesh_ply(tmp_path: Path):
    ply_file = tmp_path / "mesh.ply"
    ply_file.write_text(
        "\n".join(
            [
                "ply",
                "format ascii 1.0",
                "element vertex 3",
                "property float x",
                "property float y",
                "property float z",
                "element face 1",
                "property list uchar int vertex_indices",
                "end_header",
                "-1.0 0.0 2.0",
                "3.0 4.0 -2.0",
                "1.0 2.0 0.0",
                "3 0 1 2",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    report = inspect_ply(ply_file)
    assert report.format == "ascii"
    assert report.kind == "mesh"
    assert report.vertex_count == 3
    assert report.face_count == 1
    assert report.sh_degree is None
    assert report.min_xyz == [-1.0, 0.0, -2.0]
    assert report.max_xyz == [3.0, 4.0, 2.0]
    assert report.center_xyz == [1.0, 2.0, 0.0]
    assert report.extent_xyz == [4.0, 4.0, 4.0]


def test_inspect_binary_3dgs_ply(tmp_path: Path):
    ply_file = tmp_path / "splats.ply"
    props = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2"]
    props.extend(f"f_rest_{i}" for i in range(9))  # SH degree 1
    props.extend(["opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"])

    header_lines = [
        "ply",
        "format binary_little_endian 1.0",
        "element vertex 2",
        *(f"property float {name}" for name in props),
        "end_header\n",
    ]
    row1 = [0.0, 1.0, -1.0] + [0.1] * (len(props) - 3)
    row2 = [2.0, -3.0, 5.0] + [0.2] * (len(props) - 3)
    fmt = "<" + "f" * len(props)
    payload = struct.pack(fmt, *row1) + struct.pack(fmt, *row2)

    ply_file.write_bytes("\n".join(header_lines).encode("ascii") + payload)

    report = inspect_ply(ply_file)
    assert report.format == "binary_little_endian"
    assert report.kind == "3d_gaussian_splat"
    assert report.vertex_count == 2
    assert report.sh_degree == 1
    assert report.min_xyz == [0.0, -3.0, -1.0]
    assert report.max_xyz == [2.0, 1.0, 5.0]
