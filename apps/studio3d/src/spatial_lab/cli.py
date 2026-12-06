"""Unified command-line interface for spatial-3d-lab."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Sequence

from spatial_lab.dataset_prep import (
    extract_frames_from_video,
    init_scene_workspace,
    prepare_image_folder,
)
from spatial_lab.env_check import inspect_environment
from spatial_lab.gaussian_preview import generate_parallax_previews
from spatial_lab.ply_inspector import inspect_ply


def _print_environment_report(as_json: bool) -> int:
    report = inspect_environment()
    if as_json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return 0

    print("=== Spatial 3D Lab 环境检测报告 ===")
    print(f"系统架构 : {report.os_name} {report.os_release} ({report.machine})")
    print(f"CPU 核心 : {report.cpu_count} 逻辑核心")
    print(f"系统内存 : {report.ram_gb if report.ram_gb is not None else '未知'} GB")
    print(f"Python   : {report.python_version} (Pillow: {'已安装' if report.pillow_installed else '未安装'})")

    if report.torch.installed:
        vram = f", VRAM={report.torch.vram_gb}GB" if report.torch.vram_gb is not None else ""
        print(f"PyTorch  : {report.torch.version} | backend={report.torch.backend} ({report.torch.device_name}{vram})")
    else:
        print("PyTorch  : 未安装")

    print("\n--- 外部工具检测 ---")
    for name, path in report.tools.items():
        print(f"  {name:<16}: {path or '未检测到'}")

    print("\n--- 六大方案本机适配评估 ---")
    for sol in report.solutions:
        print(f"  [{sol.status.upper():<11}] {sol.name}")
        print(f"               {sol.reason}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="spatial-lab",
        description="Spatial 3D Lab: cross-platform workbench for single-image 3D and multi-view 3D reconstruction.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check_p = sub.add_parser("check", help="Inspect hardware, PyTorch backend, and scheme readiness.")
    check_p.add_argument("--json", action="store_true", help="Output JSON report.")

    init_p = sub.add_parser("init-scene", help="Initialize a dataset workspace under datasets/<name>.")
    init_p.add_argument("name", help="Scene name (e.g. sneaker-01).")
    init_p.add_argument("--base-dir", default="datasets", help="Parent directory (default: datasets).")

    prep_p = sub.add_parser("prepare-images", help="Fix EXIF orientation and resize photos for 3D reconstruction.")
    prep_p.add_argument("input_dir", help="Directory containing raw photos.")
    prep_p.add_argument("output_dir", help="Destination directory for normalized photos.")
    prep_p.add_argument("--max-edge", type=int, default=1600, help="Max longest edge in pixels (default: 1600).")
    prep_p.add_argument("--quality", type=int, default=95, help="Output JPEG quality (default: 95).")

    frames_p = sub.add_parser("extract-frames", help="Extract evenly spaced frames from a video via ffmpeg.")
    frames_p.add_argument("video_path", help="Input video file (.mp4 / .mov).")
    frames_p.add_argument("output_dir", help="Destination directory for extracted frames.")
    frames_p.add_argument("--fps", type=float, default=2.0, help="Frames per second to sample (default: 2.0).")
    frames_p.add_argument("--max-edge", type=int, default=1600, help="Max longest edge in pixels (default: 1600).")

    ply_p = sub.add_parser("inspect-ply", help="Inspect header, 3DGS properties, and bounds of a .ply file.")
    ply_p.add_argument("ply_path", help="Path to .ply model.")
    ply_p.add_argument("--json", action="store_true", help="Output JSON report.")

    prev_p = sub.add_parser("render-preview", help="Render parallax views and wobble GIF from a 3DGS .ply.")
    prev_p.add_argument("ply_path", help="Path to 3DGS .ply file.")
    prev_p.add_argument("-o", "--output-dir", default="outputs/previews", help="Output directory.")
    prev_p.add_argument("--device", default="auto", choices=["auto", "cuda", "mps", "cpu"], help="PyTorch device.")
    prev_p.add_argument("--max-edge", type=int, default=720, help="Preview image max edge (default: 720).")

    srv_p = sub.add_parser("serve", help="Start unified FastAPI upload API + WebGL2 3DGS viewer.")
    srv_p.add_argument("--host", default=os.environ.get("SPATIAL_LAB_HOST", "0.0.0.0"), help="Bind address (default: 0.0.0.0).")
    srv_p.add_argument("--port", type=int, default=int(os.environ.get("SPATIAL_LAB_PORT", "8765")), help="Port (default: 8765).")

    api_p = sub.add_parser("api", help="Alias for `serve`: start FastAPI 3D generation API + Web UI.")
    api_p.add_argument("--host", default=os.environ.get("SPATIAL_LAB_HOST", "0.0.0.0"), help="Bind address (default: 0.0.0.0).")
    api_p.add_argument("--port", type=int, default=int(os.environ.get("SPATIAL_LAB_PORT", "8765")), help="Port (default: 8765).")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        return _print_environment_report(as_json=args.json)

    if args.command == "init-scene":
        root = init_scene_workspace(args.name, base_dir=args.base_dir)
        print(f"已初始化场景目录: {root.resolve()}")
        return 0

    if args.command == "prepare-images":
        manifest = prepare_image_folder(
            args.input_dir,
            args.output_dir,
            max_edge=args.max_edge,
            jpeg_quality=args.quality,
        )
        print(
            f"预处理完成：共输出 {manifest.total_processed} 张图像到 {manifest.output_dir}"
            + (f"（跳过 {len(manifest.skipped_files)} 个文件）" if manifest.skipped_files else "")
        )
        return 0

    if args.command == "extract-frames":
        frames = extract_frames_from_video(
            args.video_path,
            args.output_dir,
            fps=args.fps,
            max_edge=args.max_edge,
        )
        print(f"抽帧完成：共生成 {len(frames)} 帧到 {args.output_dir}")
        return 0

    if args.command == "inspect-ply":
        report = inspect_ply(args.ply_path)
        if args.json:
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            return 0
        print(f"文件     : {report.path}")
        print(f"大小     : {report.file_size_bytes / (1024 * 1024):.2f} MB")
        print(f"格式     : {report.format} | 类型: {report.kind}")
        print(f"顶点/高斯: {report.vertex_count:,} | 面片数: {report.face_count:,}")
        if report.sh_degree is not None:
            print(f"球谐阶数 : SH Degree {report.sh_degree}")
        if report.min_xyz and report.max_xyz:
            print(f"空间范围 : min={report.min_xyz} max={report.max_xyz}")
            print(f"中心/尺寸: center={report.center_xyz} extent={report.extent_xyz}")
        return 0

    if args.command == "render-preview":
        artifacts = generate_parallax_previews(
            args.ply_path,
            args.output_dir,
            device=args.device,
            preview_max_edge=args.max_edge,
        )
        print(json.dumps(artifacts, ensure_ascii=False, indent=2))
        return 0

    if args.command in {"serve", "api"}:
        from spatial_lab.api_app import run_api_server

        project_root = Path(__file__).resolve().parents[2]
        run_api_server(project_root, host=args.host, port=args.port)
        return 0

    parser.print_help()
    return 1
