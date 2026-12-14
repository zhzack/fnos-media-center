#!/usr/bin/env python3
"""本地挂载硬盘 / SMB 共享盘的影片整理与本机网络刮削 CLI 入口。

示例：
  python scripts/local_media_tool.py scan "E:\\Movies"
  python scripts/local_media_tool.py organize "E:\\Movies" --category movie --apply
  python scripts/local_media_tool.py scrape "E:\\Movies" --nas-url http://192.168.68.88:8810 --proxy http://127.0.0.1:7897
  python scripts/local_media_tool.py all "Z:\\JAV" --category jav --apply --nas-url http://192.168.68.88:8810 --notify-nas
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from local_media_core import (  # noqa: E402
    MediaUnit,
    ScrapeSummary,
    build_organize_plan,
    detect_organize_category,
    discover_media_units,
    fetch_nas_settings,
    notify_nas_rescan,
    resolve_scraper_config,
    run_organize,
    run_scrape,
)

__all__ = [
    "MediaUnit",
    "ScrapeSummary",
    "build_arg_parser",
    "build_organize_plan",
    "detect_organize_category",
    "discover_media_units",
    "fetch_nas_settings",
    "main",
    "notify_nas_rescan",
    "resolve_scraper_config",
    "run_organize",
    "run_scrape",
]


def _print_scan(units: list[MediaUnit], root: Path, as_json: bool) -> None:
    if as_json:
        json.dump(
            {
                "root": str(root),
                "total": len(units),
                "complete": sum(1 for u in units if u.has_nfo and u.has_poster),
                "missing": sum(1 for u in units if not (u.has_nfo and u.has_poster)),
                "units": [u.to_summary() for u in units],
            },
            sys.stdout,
            ensure_ascii=False,
            indent=2,
        )
        sys.stdout.write("\n")
        return

    complete = sum(1 for u in units if u.has_nfo and u.has_poster)
    print(f"📂 扫描目录：{root}")
    print(f"   共发现 {len(units)} 个影片单元 | 完整(NFO+海报): {complete} | 待刮削: {len(units) - complete}")
    print("-" * 80)
    for idx, u in enumerate(units, start=1):
        status = "✅" if (u.has_nfo and u.has_poster) else ("🖼️缺图" if u.has_nfo else ("📝缺NFO" if u.has_poster else "⏳待刮削"))
        extra = f" ({u.episode_count}集)" if u.episode_count > 1 else ""
        print(f"{idx:>3}. {status} [{u.category:<6}] {u.query}{extra}  ->  {u.folder.name}")


def _print_organize(res: dict[str, Any], as_json: bool) -> None:
    if as_json:
        json.dump(res, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return

    mode_label = "已执行落盘" if res["apply"] else "预演模式 (dry-run，未改动任何文件)"
    print(f"🧹 目录整理 · {mode_label}")
    print(f"   目录：{res['root']} | 分类：{res['category']} | 动作统计：{res['counts']}")
    for note in res.get("notes") or []:
        print(f"   ℹ️ {note}")
    actions = res.get("actions") or []
    if not actions:
        print("   ✨ 目录已经整洁规范，无需移动或清理。")
        return
    for idx, act in enumerate(actions[:60], start=1):
        arrow = f" -> {act.get('dst')}" if act.get("dst") else ""
        print(f"  {idx:>3}. [{act.get('op', ''):<10}] {act.get('src', '')}{arrow}  ({act.get('reason', '')})")
    if len(actions) > 60:
        print(f"   ... 其余 {len(actions) - 60} 条动作省略（加 --json 查看全部）")
    if res.get("report"):
        rep = res["report"]
        print(
            f"   ✅ 执行完成：moved={rep.get('moved', 0)} renamed={rep.get('renamed', 0)} "
            f"quarantined={rep.get('quarantined', 0)} skipped={rep.get('skipped', 0)} "
            f"failed={len(rep.get('failed') or [])}"
        )
        if rep.get("manifest"):
            print(f"   📋 计划备份清单：{rep['manifest']}")
    elif not res["apply"]:
        print("   💡 确认无误后，请追加 --apply 参数正式执行整理。")


def _add_network_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--proxy", default="", help="本机 HTTP/SOCKS 代理，如 http://127.0.0.1:7897（默认读环境变量）")
    parser.add_argument("--no-proxy", action="store_true", help="强制直连（本机已开 TUN 全局代理时推荐）")
    parser.add_argument("--tmdb-key", default="", help="TMDB v3 API Key（默认读 TMDB_API_KEY 或从 --nas-url 拉取）")
    parser.add_argument("--javinfo-key", default="", help="javinfo.dev API Key（可选，默认读 JAVINFO_API_KEY 或从 --nas-url 拉取）")
    parser.add_argument("--nas-url", default=os.environ.get("SPATIAL_NAS_URL", ""), help="空间相册地址，如 http://192.168.68.88:8810")
    parser.add_argument("--notify-nas", action="store_true", help="完成后通知 NAS /api/v1/movies/rescan 刷新媒体库")
    parser.add_argument("--cache-dir", default="", help="本地图片缓存目录（可选）")


def _add_scrape_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--source",
        default="auto",
        choices=["auto", "tmdb", "bangumi", "tvmaze", "jikan", "douban", "itunes", "jav", "javinfo"],
        help="指定刮削数据源（默认 auto 智能全源）",
    )
    parser.add_argument("--force", action="store_true", help="强制重刮已有 NFO 与海报的影片")
    parser.add_argument("--limit", type=int, default=0, help="最多刮削条数（0 表示不限）")
    parser.add_argument("--workers", type=int, default=1, help="并发刮削线程数（默认 1，建议 1~4）")
    parser.add_argument("--min-score", type=float, default=0.0, help="最低匹配置信分数阈值（默认 0）")
    parser.add_argument("--delay", type=float, default=0.2, help="串行模式下每条间隔秒数（默认 0.2）")
    parser.add_argument("--report", default="", help="将详细刮削报告写入指定 JSON 文件")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="local_media_tool.py", description="本地挂载硬盘 / SMB 共享盘的影片整理与本机网络刮削工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="只读盘点目录内影片、NFO 与海报状态")
    p_scan.add_argument("path", help="挂载硬盘或本地影片目录路径")
    p_scan.add_argument("--category", default="auto", choices=["auto", "movie", "series", "anime", "jav"])
    p_scan.add_argument("--json", action="store_true", help="以 JSON 格式输出")

    p_org = sub.add_parser("organize", help="目录整理（默认 dry-run 预演，加 --apply 正式执行）")
    p_org.add_argument("path", help="挂载硬盘或本地影片目录路径")
    p_org.add_argument("--category", default="auto", choices=["auto", "movie", "series", "anime", "jav"])
    p_org.add_argument("--apply", action="store_true", help="实际执行文件移动/重命名/垃圾隔离")
    p_org.add_argument("--quarantine-dir", default="", help="垃圾与广告视频隔离目录")
    p_org.add_argument("--backup-dir", default="", help="整理计划备份清单目录")
    p_org.add_argument("--nas-url", default=os.environ.get("SPATIAL_NAS_URL", ""), help="空间相册服务地址")
    p_org.add_argument("--notify-nas", action="store_true", help="执行整理后通知 NAS 刷新媒体库")
    p_org.add_argument("--json", action="store_true", help="以 JSON 格式输出")

    p_scrape = sub.add_parser("scrape", help="利用本机网络刮削目录内影片，生成 NFO 与海报")
    p_scrape.add_argument("path", help="挂载硬盘或本地影片目录路径")
    p_scrape.add_argument("--category", default="auto", choices=["auto", "movie", "series", "anime", "jav"])
    p_scrape.add_argument("--dry-run", action="store_true", help="仅联网匹配并打印结果，不写入磁盘")
    p_scrape.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    _add_scrape_args(p_scrape)
    _add_network_args(p_scrape)

    p_all = sub.add_parser("all", help="先整理目录再联网刮削（默认预演，加 --apply 才改动文件）")
    p_all.add_argument("path", help="挂载硬盘或本地影片目录路径")
    p_all.add_argument("--category", default="auto", choices=["auto", "movie", "series", "anime", "jav"])
    p_all.add_argument("--apply", action="store_true", help="正式执行整理与刮削落盘")
    p_all.add_argument("--quarantine-dir", default="", help="垃圾隔离目录")
    p_all.add_argument("--backup-dir", default="", help="整理计划备份目录")
    p_all.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    _add_scrape_args(p_all)
    _add_network_args(p_all)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    target = Path(args.path)

    if args.cmd == "scan":
        _print_scan(discover_media_units(target, category=args.category), target, args.json)
        return 0

    if args.cmd == "organize":
        res = run_organize(target, category=args.category, apply=bool(args.apply), quarantine_dir=args.quarantine_dir, backup_dir=args.backup_dir)
        if args.apply and args.notify_nas:
            res["nas_rescan"] = notify_nas_rescan(args.nas_url)
        _print_organize(res, args.json)
        return 0

    if args.cmd in ("scrape", "all"):
        org_res: dict[str, Any] | None = None
        is_dry_run = bool(getattr(args, "dry_run", False)) if args.cmd == "scrape" else (not bool(args.apply))

        if args.cmd == "all":
            org_res = run_organize(target, category=args.category, apply=bool(args.apply), quarantine_dir=args.quarantine_dir, backup_dir=args.backup_dir)
            if not args.json:
                _print_organize(org_res, False)
                print()

        cfg = resolve_scraper_config(
            proxy=args.proxy,
            no_proxy=bool(args.no_proxy),
            tmdb_key=args.tmdb_key,
            javinfo_key=args.javinfo_key,
            nas_url=args.nas_url,
            asset_cache_dir=args.cache_dir,
        )
        if not args.json:
            print(
                f"🌐 本机网络刮削配置：代理={cfg.http_proxy or '直连'} | "
                f"TMDB Key={'已配置' if cfg.tmdb_api_key else '未配置'} | 模式={'预演' if is_dry_run else '写入'}"
            )

        summary = run_scrape(
            target,
            config=cfg,
            category=args.category,
            source=args.source,
            force=bool(args.force),
            limit=int(args.limit),
            workers=int(args.workers),
            dry_run=is_dry_run,
            min_score=float(args.min_score),
            delay_sec=float(args.delay),
            verbose=not args.json,
        )
        payload: dict[str, Any] = summary.to_dict() if org_res is None else {"organize": org_res, "scrape": summary.to_dict()}
        if not is_dry_run and args.notify_nas:
            payload["nas_rescan"] = notify_nas_rescan(args.nas_url)
        if args.report:
            Path(args.report).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        if args.json:
            json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
            sys.stdout.write("\n")
        else:
            print("-" * 80)
            if is_dry_run:
                print(f"🔎 刮削预演完成：共 {summary.total_units} 项 | 跳过完整 {summary.skipped} | 预演命中 {summary.dry_run_matched} | 未匹配 {len(summary.failed)}")
            else:
                print(f"🎉 刮削完成：共 {summary.total_units} 项 | 跳过完整 {summary.skipped} | 成功 {summary.ok} | 失败 {len(summary.failed)}")
            if payload.get("nas_rescan"):
                nr = payload["nas_rescan"]
                print(f"📡 通知 NAS 刷新：{'✅ 已触发' if nr.get('ok') else '⚠️ 失败: ' + str(nr.get('error'))}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
