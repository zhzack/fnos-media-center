#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能万能磁力检索器 (Universal Smart Search)
根据用户输入的任意关键词，自动判断并调用不同检索方式：
1. JAV 番号 (如 CAWD-980, cawd980, FC2-PPV-1234567, 112220-001) -> 自动调度 JAV 专属磁力引擎 (Sukebei/防死种/UDP Tracker)
2. 常规电影/影视 (如 奥本海默, 流浪地球, 周处除三害, Inception, Dune) -> 自动调度 TMDB + 全球电影多源引擎 (SolidTorrents + ThePirateBay + Nyaa)
3. 网页链接 (如 https://x18r.com/... 或 https://jable.tv/...) -> 自动提取网页所有番号并检索
"""

import os
import sys
import re
import argparse
from typing import List, Tuple

try:
    from rich.console import Console
    from rich.panel import Panel
    console = Console()
    HAS_RICH = True
except ImportError:
    console = None
    HAS_RICH = False

JAV_PATTERN = re.compile(
    r'^(?:'
    r'fc2(?:[-_]?ppv)?[-_]?\d{5,8}|'
    r'[a-zA-Z]{2,6}[-_]?\d{3,5}|'
    r'\d{6}[-_]\d{3}|'
    r'(?:1pondo|carib(?:bean)?|10musume|heyzo)[-_]?\d{4,8}'
    r')$',
    re.IGNORECASE
)


def print_msg(msg: str, style: str = ""):
    if HAS_RICH and console:
        console.print(msg, style=style)
    else:
        print(msg)


def is_jav_code(text: str) -> bool:
    return bool(JAV_PATTERN.match(text.strip()))


def classify_input(text: str) -> Tuple[str, List[str]]:
    """
    判断输入类型:
    返回 (type, normalized_tokens)
    type: 'url', 'jav', 'jav_batch', 'movie'
    """
    s = text.strip()
    if s.startswith(('http://', 'https://')):
        return "url", [s]

    tokens = s.split()
    if len(tokens) > 1 and all(is_jav_code(t) for t in tokens):
        return "jav_batch", tokens

    if is_jav_code(s):
        return "jav", [s]

    return "movie", [s]


def run_jav_search(codes: List[str], args: argparse.Namespace):
    """调度 JAV 检索引擎"""
    import magnet_downloader
    script_dir = os.path.dirname(os.path.abspath(__file__))

    # 规范化番号
    clean_codes = []
    for c in codes:
        clean = c.strip().upper()
        m = re.match(r'^([A-Z]{2,6})(\d{3,5})$', clean)
        if m:
            clean = f"{m.group(1)}-{m.group(2)}"
        clean_codes.append(clean)

    code_str = ", ".join(clean_codes)
    print_msg(f"\n[cyan]🤖 智能识别结果: [bold yellow]JAV 番号[/bold yellow] ({code_str})[/cyan]")
    print_msg(f"[dim]正在调度 JAV 专属磁力引擎 (Sukebei + 防死种算法 + Tracker健康校验)...[/dim]\n")

    searcher = magnet_downloader.MagnetSearcher(proxy=args.proxy)
    all_results = []
    best_results = []

    for code in clean_codes:
        items = searcher.search_code(code)
        if not items:
            print_msg(f"[yellow]未检索到番号 {code} 的磁力链接[/yellow]")
            continue

        sorted_items = searcher.score_and_sort(items, prefer_zh=args.chinese, prefer_un=args.uncensored)
        all_results.extend(sorted_items)
        best = sorted_items[0]
        if args.verbose and best.verified_seeds is None:
            res = magnet_downloader.TrackerVerifier.scrape_hash(best.info_hash)
            if res:
                best.verified_seeds, _, best.verified_leechers = res

        best_results.append(best)
        magnet_downloader.render_table(code, sorted_items[:5])

    if not best_results:
        return

    # 保存历史并写入 magnets.txt
    magnet_downloader.HistoryManager.save_history(
        script_dir=script_dir,
        items=best_results,
        append_to_current=args.append
    )

    print_msg(f"\n[green]✓ 已将 {len(best_results)} 个番号的最佳磁力链接写入 magnets.txt！[/green]")

    # 执行下载动作
    if args.download:
        magnet_downloader.Downloader.run_aria2_cli(
            magnets_file=os.path.join(script_dir, "magnets.txt"),
            download_dir=args.dir,
            items=best_results
        )
    elif args.launch:
        for it in best_results:
            magnet_downloader.Downloader.launch_system_default(it.magnet)
    elif args.qb:
        magnet_downloader.Downloader.push_to_qbittorrent([it.magnet for it in best_results])


def run_movie_search(query: str, args: argparse.Namespace):
    """调度常规电影多源引擎"""
    import movie_downloader
    script_dir = os.path.dirname(os.path.abspath(__file__))

    print_msg(f"\n[cyan]🤖 智能识别结果: [bold yellow]电影 / 影视作品[/bold yellow] (《{query}》)[/cyan]")
    print_msg(f"[dim]正在联动 TMDB 电影库识别中英文原名，并聚合 SolidTorrents + ThePirateBay + Nyaa 全网多源检索...[/dim]\n")

    engine = movie_downloader.MovieSearchEngine(proxy=args.proxy)
    results, meta = engine.search_all(
        query=query,
        prefer_zh=args.chinese,
        resolution_filter=args.res,
        min_seeds=args.min_seeds,
        sort_mode=args.sort
    )

    movie_downloader.display_results_table(results, query)

    if not results:
        return

    # 默认进入交互模式或按参数直接选种
    if args.top > 0 or args.download or args.launch or args.qb:
        top_n = args.top if args.top > 0 else 1
        selected = results[:top_n]
        movie_downloader.MovieHistoryManager.save_history(
            script_dir=script_dir,
            query=query,
            items=selected,
            meta=meta,
            append_to_current=args.append
        )
        print_msg(f"\n[green]✓ 已将 Top {len(selected)} 条磁力链接写入 magnets.txt！[/green]")

        if args.download:
            movie_downloader.MovieDownloaderHelper.run_aria2_cli(os.path.join(script_dir, "magnets.txt"), download_dir=args.dir)
        elif args.launch:
            for it in selected:
                movie_downloader.MovieDownloaderHelper.launch_system_default(it.magnet)
        elif args.qb:
            movie_downloader.MovieDownloaderHelper.push_to_qbittorrent([it.magnet for it in selected])
    else:
        movie_downloader.interactive_pick(results, query, script_dir, meta=meta)


def run_url_search(url: str, args: argparse.Namespace):
    """调度网页番号解析与检索"""
    import code_parser
    print_msg(f"\n[cyan]🤖 智能识别结果: [bold yellow]网页 URL[/bold yellow] ({url})[/cyan]")
    print_msg(f"[dim]正在自动抓取网页并提取页面番号...[/dim]\n")
    codes = code_parser.fetch_codes_from_url(url)
    if not codes:
        print_msg("[yellow]未能从该网页提取到有效番号。[/yellow]")
        return
    print_msg(f"[green]✓ 成功从网页提取到 {len(codes)} 个番号: {', '.join(codes[:8])}{'...' if len(codes) > 8 else ''}[/green]")
    run_jav_search(codes, args)


def main():
    parser = argparse.ArgumentParser(description="智能万能磁力检索器 (自动识别番号/电影/网页)")
    parser.add_argument("query", nargs="*", help="搜索关键词 (如: CAWD-980 / 奥本海默 / 流浪地球 / Inception / 网页URL)")
    parser.add_argument("-q", "--query-opt", type=str, help="显式指定搜索内容")
    parser.add_argument("-t", "--type", choices=["auto", "jav", "movie"], default="auto", help="强制指定搜索类型 (默认 auto 自动判断)")
    parser.add_argument("-zh", "--chinese", action="store_true", help="优先匹配中文字幕/国语音轨版本")
    parser.add_argument("-un", "--uncensored", action="store_true", help="优先匹配无码/破解版 (仅番号有效)")
    parser.add_argument("--res", type=str, choices=["4k", "1080p", "720p"], help="限定分辨率筛选 (仅电影有效)")
    parser.add_argument("--min-seeds", type=int, default=1, help="最低做种数过滤 (仅电影有效，默认 1)")
    parser.add_argument("--sort", type=str, choices=["smart", "seeds", "size"], default="smart", help="电影排序模式")
    parser.add_argument("--top", type=int, default=0, help="自动选取前 N 条结果")
    parser.add_argument("-v", "--verbose", action="store_true", help="开启实时 Tracker 探测 (仅番号有效)")
    parser.add_argument("--download", action="store_true", help="检索后直接调用内置 aria2c 启动下载")
    parser.add_argument("--launch", action="store_true", help="检索后直接唤醒本地系统默认BT客户端")
    parser.add_argument("--qb", action="store_true", help="推送到本地 qBittorrent WebUI")
    parser.add_argument("--dir", type=str, default="downloads", help="下载保存目录 (默认 ./downloads)")
    parser.add_argument("--append", action="store_true", help="追加到 magnets.txt 而不是覆盖")
    parser.add_argument("--proxy", type=str, help="HTTP/HTTPS 代理")

    args = parser.parse_args()

    # 提取搜索内容
    raw_query = ""
    if args.query_opt:
        raw_query = args.query_opt.strip()
    elif args.query:
        raw_query = " ".join(args.query).strip()

    if not raw_query:
        print_msg("========================================================", "cyan")
        print_msg("         🔍 智能万能磁力检索系统 (番号/电影双引擎)       ", "bold yellow")
        print_msg("========================================================", "cyan")
        print_msg("💡 支持直接输入：", "green")
        print_msg("   1. JAV番号 (如: CAWD-980, cawd069, FC2-PPV-1234567)")
        print_msg("   2. 电影片名 (如: 奥本海默, 流浪地球, 周处除三害, Inception)")
        print_msg("   3. 网页链接 (如: https://x18r.com/browse?actor=...)")
        print_msg("系统将自动识别类型并调用最适合的检索方式！\n", "dim")
        try:
            raw_query = input("请输入番号、电影名或网址: ").strip()
        except KeyboardInterrupt:
            print_msg("\n已退出。")
            return

    if not raw_query:
        print_msg("[red]输入内容不能为空！[/red]")
        return

    # 类型判断
    if args.type == "jav":
        tokens = raw_query.split()
        run_jav_search(tokens, args)
    elif args.type == "movie":
        run_movie_search(raw_query, args)
    else:
        # 自动识别
        cat, tokens = classify_input(raw_query)
        if cat == "url":
            run_url_search(tokens[0], args)
        elif cat in ("jav", "jav_batch"):
            run_jav_search(tokens, args)
        else: # movie
            run_movie_search(raw_query, args)


if __name__ == "__main__":
    main()
