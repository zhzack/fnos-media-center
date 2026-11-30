"""Pure-Python ASCII and binary .ply inspector for 3DGS splats and point clouds."""

from __future__ import annotations

import math
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, BinaryIO

PLY_TYPE_MAP: dict[str, tuple[str, int]] = {
    "char": ("b", 1),
    "int8": ("b", 1),
    "uchar": ("B", 1),
    "uint8": ("B", 1),
    "short": ("h", 2),
    "int16": ("h", 2),
    "ushort": ("H", 2),
    "uint16": ("H", 2),
    "int": ("i", 4),
    "int32": ("i", 4),
    "uint": ("I", 4),
    "uint32": ("I", 4),
    "float": ("f", 4),
    "float32": ("f", 4),
    "double": ("d", 8),
    "float64": ("d", 8),
}

SH_REST_COUNT_TO_DEGREE: dict[int, int] = {
    0: 0,
    9: 1,
    24: 2,
    45: 3,
}


@dataclass(frozen=True)
class PlyProperty:
    """Single PLY element property definition."""

    name: str
    dtype: str
    is_list: bool = False
    count_dtype: str | None = None


@dataclass(frozen=True)
class PlyElement:
    """PLY element schema block."""

    name: str
    count: int
    properties: list[PlyProperty]


@dataclass(frozen=True)
class PlyInspectionReport:
    """Parsed metadata and spatial extent summary of a PLY file."""

    path: str
    file_size_bytes: int
    format: str
    kind: str  # "3d_gaussian_splat", "mesh", "point_cloud"
    vertex_count: int
    face_count: int
    sh_degree: int | None
    properties: list[str]
    min_xyz: list[float] | None
    max_xyz: list[float] | None
    center_xyz: list[float] | None
    extent_xyz: list[float] | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize inspection report into a JSON-compatible dict."""
        return asdict(self)


def _parse_header(stream: BinaryIO) -> tuple[str, list[PlyElement]]:
    magic = stream.readline().decode("ascii", errors="strict").strip()
    if magic != "ply":
        raise ValueError("Not a valid PLY file (missing 'ply' header)")

    ply_format: str | None = None
    elements: list[PlyElement] = []
    current_element: PlyElement | None = None

    while True:
        raw_line = stream.readline()
        if not raw_line:
            raise ValueError("Unexpected EOF while reading PLY header")
        line = raw_line.decode("ascii", errors="strict").strip()
        if not line or line.startswith("comment ") or line.startswith("obj_info "):
            continue
        if line == "end_header":
            break

        parts = line.split()
        keyword = parts[0]
        if keyword == "format" and len(parts) >= 3:
            ply_format = parts[1]
        elif keyword == "element" and len(parts) == 3:
            current_element = PlyElement(name=parts[1], count=int(parts[2]), properties=[])
            elements.append(current_element)
        elif keyword == "property" and current_element is not None:
            if len(parts) == 5 and parts[1] == "list":
                current_element.properties.append(
                    PlyProperty(name=parts[4], dtype=parts[3], is_list=True, count_dtype=parts[2])
                )
            elif len(parts) == 3:
                current_element.properties.append(PlyProperty(name=parts[2], dtype=parts[1]))
            else:
                raise ValueError(f"Unsupported PLY property line: {line}")

    if ply_format not in {"ascii", "binary_little_endian", "binary_big_endian"}:
        raise ValueError(f"Unsupported PLY format: {ply_format}")
    return ply_format, elements


def _infer_kind_and_sh(elements: list[PlyElement]) -> tuple[str, int, int, list[str], int | None]:
    vertex_el = next((el for el in elements if el.name == "vertex"), None)
    face_el = next((el for el in elements if el.name == "face"), None)
    vertex_count = vertex_el.count if vertex_el else 0
    face_count = face_el.count if face_el else 0
    prop_names = [p.name for p in vertex_el.properties] if vertex_el else []
    prop_set = set(prop_names)

    is_3dgs = {"f_dc_0", "opacity", "scale_0", "rot_0"}.issubset(prop_set)
    if is_3dgs:
        f_rest_count = sum(1 for name in prop_names if name.startswith("f_rest_"))
        sh_degree = SH_REST_COUNT_TO_DEGREE.get(f_rest_count)
        return "3d_gaussian_splat", vertex_count, face_count, prop_names, sh_degree

    if face_count > 0:
        return "mesh", vertex_count, face_count, prop_names, None
    return "point_cloud", vertex_count, face_count, prop_names, None


def _update_bounds(
    bounds: list[list[float]],
    x: float,
    y: float,
    z: float,
) -> None:
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return
    mins, maxs = bounds
    if x < mins[0]:
        mins[0] = x
    if y < mins[1]:
        mins[1] = y
    if z < mins[2]:
        mins[2] = z
    if x > maxs[0]:
        maxs[0] = x
    if y > maxs[1]:
        maxs[1] = y
    if z > maxs[2]:
        maxs[2] = z


def _read_ascii_bounds(stream: BinaryIO, elements: list[PlyElement]) -> list[list[float]] | None:
    bounds = [[math.inf, math.inf, math.inf], [-math.inf, -math.inf, -math.inf]]
    found = False

    for el in elements:
        if el.name == "vertex":
            names = [p.name for p in el.properties]
            if not {"x", "y", "z"}.issubset(names):
                return None
            ix, iy, iz = names.index("x"), names.index("y"), names.index("z")
            for _ in range(el.count):
                line = stream.readline()
                if not line:
                    raise ValueError("Unexpected EOF while reading ASCII PLY vertices")
                cols = line.decode("ascii", errors="strict").split()
                _update_bounds(bounds, float(cols[ix]), float(cols[iy]), float(cols[iz]))
                found = True
            break
        for _ in range(el.count):
            if not stream.readline():
                raise ValueError("Unexpected EOF while skipping ASCII PLY element")

    return bounds if found else None


def _skip_binary_element(stream: BinaryIO, el: PlyElement, endian: str) -> None:
    if all(not p.is_list for p in el.properties):
        stride = sum(PLY_TYPE_MAP[p.dtype][1] for p in el.properties)
        stream.seek(stride * el.count, 1)
        return

    for _ in range(el.count):
        for prop in el.properties:
            if not prop.is_list:
                stream.seek(PLY_TYPE_MAP[prop.dtype][1], 1)
            else:
                cnt_fmt, cnt_size = PLY_TYPE_MAP[prop.count_dtype or "uchar"]
                raw_cnt = stream.read(cnt_size)
                if len(raw_cnt) != cnt_size:
                    raise ValueError("Unexpected EOF in binary PLY list count")
                (item_count,) = struct.unpack(endian + cnt_fmt, raw_cnt)
                item_size = PLY_TYPE_MAP[prop.dtype][1]
                stream.seek(item_count * item_size, 1)


def _read_binary_bounds(
    stream: BinaryIO,
    elements: list[PlyElement],
    endian: str,
) -> list[list[float]] | None:
    bounds = [[math.inf, math.inf, math.inf], [-math.inf, -math.inf, -math.inf]]
    found = False

    for el in elements:
        if el.name != "vertex":
            _skip_binary_element(stream, el, endian)
            continue

        if any(p.is_list for p in el.properties):
            return None
        names = [p.name for p in el.properties]
        if not {"x", "y", "z"}.issubset(names):
            return None

        ix, iy, iz = names.index("x"), names.index("y"), names.index("z")
        fmt = endian + "".join(PLY_TYPE_MAP[p.dtype][0] for p in el.properties)
        record_struct = struct.Struct(fmt)
        chunk_records = 65536
        remaining = el.count

        while remaining > 0:
            batch = min(remaining, chunk_records)
            raw = stream.read(batch * record_struct.size)
            if len(raw) != batch * record_struct.size:
                raise ValueError("Unexpected EOF while reading binary PLY vertices")
            for row in record_struct.iter_unpack(raw):
                _update_bounds(bounds, float(row[ix]), float(row[iy]), float(row[iz]))
                found = True
            remaining -= batch
        break

    return bounds if found else None


def inspect_ply(ply_path: Path | str) -> PlyInspectionReport:
    """Inspect header schema, 3DGS properties, and XYZ bounding box of a .ply file."""
    path = Path(ply_path)
    if not path.is_file():
        raise FileNotFoundError(f"PLY file not found: {path}")

    with path.open("rb") as fh:
        ply_format, elements = _parse_header(fh)
        kind, vertex_count, face_count, prop_names, sh_degree = _infer_kind_and_sh(elements)
        if ply_format == "ascii":
            bounds = _read_ascii_bounds(fh, elements)
        else:
            endian = "<" if ply_format == "binary_little_endian" else ">"
            bounds = _read_binary_bounds(fh, elements, endian)

    if bounds is not None:
        mins, maxs = bounds
        min_xyz = [round(v, 5) for v in mins]
        max_xyz = [round(v, 5) for v in maxs]
        center_xyz = [round((a + b) * 0.5, 5) for a, b in zip(mins, maxs)]
        extent_xyz = [round(b - a, 5) for a, b in zip(mins, maxs)]
    else:
        min_xyz = max_xyz = center_xyz = extent_xyz = None

    return PlyInspectionReport(
        path=str(path.resolve()),
        file_size_bytes=path.stat().st_size,
        format=ply_format,
        kind=kind,
        vertex_count=vertex_count,
        face_count=face_count,
        sh_degree=sh_degree,
        properties=prop_names,
        min_xyz=min_xyz,
        max_xyz=max_xyz,
        center_xyz=center_xyz,
        extent_xyz=extent_xyz,
    )
