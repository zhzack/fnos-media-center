#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JAV 视频多目录比对与智能查重工具
功能：
1. 扫描两个（或多个）根目录，自动按“标准番号”或“文件名”查找重复/多版本视频文件。
2. 详细展示对比信息：文件路径、大小、修改日期，高亮标注体积更大（清晰度更高）的一方。
3. 提供灵活的决策模式：
   - 逐个交互挑选：[1] 保留A删B，[2] 保留B删A，[K] 均保留跳过
   - 自动批量模式：[A] 一键保留体积最大者，清理较小冗余版本
   - 预览报告模式：[D] 仅生成对比清单，不进行任何删除
4. 同步处理外挂字幕（.vtt/.srt 等），并在删除文件后自动清理空的父目录。
"""

import os
import sys
import re
import stat
import argparse
from dataclasses import dataclass
from typing import List, Dict, Optional, Tuple

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.prompt import Prompt
    console = Console(width=max(getattr(Console(), 'width', 110), 110))
    HAS_RICH = True
except ImportError:
    console = None
    HAS_RICH = False

# 视频与字幕后缀
VIDEO_EXTENSIONS = {
    '.mp4', '.mkv', '.avi', '.wmv', '.mov', '.flv', '.rmvb', '.ts', '.m4v'
}
SUBTITLE_EXTENSIONS = {
    '.vtt', '.srt', '.ass', '.ssa', '.sub'
}
METADATA_FILES = {
    'movie.nfo', 'poster.jpg', 'fanart.jpg', 'thumb.jpg', 'banner.jpg',
    'landscape.jpg', 'clearart.png', 'logo.png'
}
SYSTEM_DIRS = {
    "system volume information", "$recycle.bin", ".git", ".idea", ".vscode", "__pycache__"
}

# 常见非番号词汇排除列表
IGNORE_PREFIXES = {
    "HTTP", "HTTPS", "PAGE", "SIZE", "ACTOR", "MODEL", "VIDEO", "VIDEOS",
    "WATCH", "HTML", "INDEX", "HOME", "TAGS", "TYPE", "POST", "DATE",
    "VIEW", "VIEWS", "FULL", "TRUE", "FALSE", "NONE", "NULL", "UTF", "GBK",
    "IPV4", "IPV6", "HASH", "INFO", "UUID", "JSON", "USER", "ADMIN", "1080P", "720P", "4K",
    "NCOP", "NCED", "MENU", "DISC", "TRACK", "EPISODE", "CHAPTER", "VOLUME", "PART", "FLAC", "MA10P",
    "OP", "ED", "SP", "PV", "CM", "BDMV", "STREAM", "CLIP", "BONUS", "SAMPLE", "PREVIEW",
    "MA", "BD", "DBD", "HEVC", "AVC", "AAC", "X264", "X265", "AMZN", "BDRIP", "TV", "OVA",
    "UBUNTU", "WINDOWS", "WIN", "DEBIAN", "LINUX", "ANDROID", "IOS", "MACOS", "SETUP", "INSTALL",
    "RECORD", "REPLAY", "HIGHLIGHT", "CAMERA", "CAM", "ANIM", "PRINT", "RENDER", "PORTA",
    "CAMPAN", "AMANIM", "KISARI", "NTABLE", "RAPI", "UALITY", "YUNA", "YURI", "STL", "GAME",
    "GAMES", "UPDATE", "PATCH", "FINAL", "FANTASY", "NIKKE", "LOST", "CANVAS", "RECORD"
}

CODE_REGEX = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,6})[-_ ]?(\d{2,5})"
    r"(?=$|[^A-Za-z0-9]|(?:ch|chs|cht|zh|cn|uc|un|uncensored|sub|subs|hack|leak|fhd|uhd|4k|hd|vr|cd\d*|pt\d*|part\d*|[cusra])(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
FC2_REGEX = re.compile(r'FC2[-_]?(?:PPV)?[-_]?(\d{5,7})', re.IGNORECASE)
CARIB_REGEX = re.compile(r'(\d{6})[-_](\d{3})', re.IGNORECASE)


@dataclass
class VideoItem:
    path: str
    filename: str
    size: int
    mtime: float
    code: str
    series: str
    root_dir: str


def format_size(bytes_size: int) -> str:
    """人性化文件大小格式化"""
    if bytes_size >= 1024 * 1024 * 1024:
        return f"{bytes_size / (1024 * 1024 * 1024):.2f} GB"
    elif bytes_size >= 1024 * 1024:
        return f"{bytes_size / (1024 * 1024):.1f} MB"
    else:
        return f"{bytes_size / 1024:.1f} KB"


def format_time(ts: float) -> str:
    import time
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def parse_code(filename_without_ext: str) -> Optional[Tuple[str, str]]:
    """提取番号及系列"""
    clean = re.sub(r'^.*?@', '', filename_without_ext).strip()
    clean = re.sub(r'^[\[【][^\]】]*[\]】]', '', clean).strip()

    m_fc2 = FC2_REGEX.search(clean)
    if m_fc2:
        return "FC2", f"FC2-PPV-{m_fc2.group(1)}"

    m_carib = CARIB_REGEX.search(clean)
    if m_carib:
        return "CARIB", f"{m_carib.group(1)}-{m_carib.group(2)}"

    for m in CODE_REGEX.finditer(clean):
        prefix = m.group(1).upper()
        if prefix not in IGNORE_PREFIXES:
            return prefix, f"{prefix}-{m.group(2)}"

    return None


def normalize_dir_path(path_str: str) -> str:
    """规范化目录路径"""
    p = path_str.strip().strip('"').strip("'")
    if re.match(r'^[A-Za-z]:$', p):
        p += "\\"
    return os.path.abspath(p)


def scan_root(root_path: str) -> List[VideoItem]:
    """递归扫描一个根目录下的所有视频文件"""
    results = []
    if not os.path.exists(root_path):
        return results

    for root, dirs, files in os.walk(root_path):
        dirs[:] = [d for d in dirs if d.lower() not in SYSTEM_DIRS]
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in VIDEO_EXTENSIONS:
                fp = os.path.join(root, f)
                try:
                    st = os.stat(fp)
                    sz = st.st_size
                    mt = st.st_mtime
                    raw_name = os.path.splitext(f)[0]
                    res = parse_code(raw_name)
                    if not res:
                        # 尝试从所在文件夹名称解析
                        res = parse_code(os.path.basename(root))
                    if res:
                        series, code = res
                        results.append(VideoItem(
                            path=fp,
                            filename=f,
                            size=sz,
                            mtime=mt,
                            code=code,
                            series=series,
                            root_dir=root_path
                        ))
                except Exception as e:
                    pass
    return results


def safe_delete_file_and_empty_dirs(file_path: str, root_paths: Optional[List[str]] = None):
    """安全删除视频文件，清理其关联字幕、刮削元数据(NFO/海报)以及变空的父目录"""
    base_no_ext = os.path.splitext(file_path)[0]
    base_name = os.path.basename(base_no_ext)
    parent_dir = os.path.dirname(file_path)

    deleted_bytes = 0
    if os.path.exists(file_path):
        deleted_bytes += os.path.getsize(file_path)
        try:
            os.chmod(file_path, stat.S_IWRITE)
            os.remove(file_path)
        except Exception as e:
            print(f"  [错误] 无法删除文件 {file_path}: {e}")

    # 1. 删除伴生字幕
    for sext in SUBTITLE_EXTENSIONS:
        sub_candidate = base_no_ext + sext
        if os.path.exists(sub_candidate):
            try:
                os.chmod(sub_candidate, stat.S_IWRITE)
                os.remove(sub_candidate)
                print(f"  [同步清理字幕] {os.path.basename(sub_candidate)}")
            except Exception:
                pass

    # 2. 检查 parent_dir 是否还包含其他视频文件
    has_other_videos = False
    if os.path.exists(parent_dir):
        for f in os.listdir(parent_dir):
            if os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS:
                has_other_videos = True
                break

    # 3. 如果当前独立影片目录中已无其他视频，清理孤立的刮削元数据 (NFO / 海报 / 缩略图)
    if not has_other_videos and os.path.exists(parent_dir):
        for f in list(os.listdir(parent_dir)):
            fp = os.path.join(parent_dir, f)
            if not os.path.isfile(fp):
                continue
            f_lower = f.lower()
            if f_lower in METADATA_FILES or f.startswith(base_name):
                try:
                    os.chmod(fp, stat.S_IWRITE)
                    os.remove(fp)
                    print(f"  [同步清理元数据] {f}")
                except Exception:
                    pass

    # 4. 向上检查并递归清理变空的父目录（严格防止误删根目录或系统目录）
    try:
        curr = parent_dir
        while curr and os.path.exists(curr) and len(os.listdir(curr)) == 0:
            norm_curr = os.path.abspath(curr)
            # 根路径与保护判定
            if os.path.dirname(norm_curr) == norm_curr or norm_curr == "/" or norm_curr.endswith(":\\"):
                break
            if root_paths:
                if any(norm_curr == os.path.abspath(rp) for rp in root_paths):
                    break
            os.rmdir(curr)
            print(f"  [清理空目录] {curr}")
            curr = os.path.dirname(curr)
    except Exception:
        pass

    return deleted_bytes


def find_duplicate_groups(
    roots: List[str],
    *,
    include_non_jav: bool = True,
    exclude_jav: bool = False,
) -> Dict[str, object]:
    """Scan root folders and return grouped duplicate videos without interactive prompts."""
    norm_roots = [normalize_dir_path(r) for r in roots if r and r.strip()]
    existing_roots = [r for r in norm_roots if os.path.exists(r)]

    grouped: Dict[str, List[VideoItem]] = {}
    scanned_count = 0

    for r in existing_roots:
        for root, dirs, files in os.walk(r):
            dirs[:] = [d for d in dirs if d.lower() not in SYSTEM_DIRS and not d.startswith(".")]
            for f in files:
                if f.startswith("._") or f.startswith("."):
                    continue
                ext = os.path.splitext(f)[1].lower()
                if ext not in VIDEO_EXTENSIONS:
                    continue
                fp = os.path.join(root, f)
                try:
                    st = os.stat(fp)
                    sz = st.st_size
                    mt = st.st_mtime
                except OSError:
                    continue
                if sz <= 0:
                    continue

                raw_name = os.path.splitext(f)[0]
                res = parse_code(raw_name) or parse_code(os.path.basename(root))
                if res:
                    if exclude_jav:
                        continue
                    series, code = res
                    key = f"code:{code}"
                    display_code = code
                elif include_non_jav:
                    # Fallback grouping by normalized movie/video stem (ignore resolution/copy suffixes)
                    clean_stem = re.sub(r"^\d+\.\w+@|\[[^\]]*\]|【[^】]*】", "", raw_name)
                    clean_stem = re.sub(r"(?:2160p|1080p|720p|4k|uhd|bluray|web-dl|x264|x265|hevc|h264|aac|chs|cht|\(\d+\)|_copy|-副本)", "", clean_stem, flags=re.IGNORECASE)
                    norm_key = re.sub(r"[\s._-]+", " ", clean_stem).strip().lower()
                    if len(norm_key) < 2:
                        norm_key = raw_name.strip().lower()
                    key = f"title:{norm_key}"
                    series = "VIDEO"
                    display_code = raw_name
                else:
                    continue

                scanned_count += 1
                grouped.setdefault(key, []).append(
                    VideoItem(
                        path=fp,
                        filename=f,
                        size=sz,
                        mtime=mt,
                        code=display_code,
                        series=series,
                        root_dir=r,
                    )
                )

    duplicate_groups = []
    total_reclaimable = 0
    for key, items in grouped.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: x.size, reverse=True)
        max_sz = items[0].size
        group_reclaim = sum(max(0, it.size) for it in items[1:])
        total_reclaimable += group_reclaim
        duplicate_groups.append(
            {
                "key": key,
                "code": items[0].code,
                "series": items[0].series,
                "count": len(items),
                "reclaimable_bytes": group_reclaim,
                "reclaimable_str": format_size(group_reclaim),
                "items": [
                    {
                        "path": it.path,
                        "filename": it.filename,
                        "size": it.size,
                        "size_str": format_size(it.size),
                        "diff_bytes": max(0, max_sz - it.size) if idx > 0 else 0,
                        "diff_str": format_size(max(0, max_sz - it.size)) if idx > 0 else "",
                        "mtime": it.mtime,
                        "mtime_str": format_time(it.mtime),
                        "root_dir": it.root_dir,
                        "recommended_keep": idx == 0,
                    }
                    for idx, it in enumerate(items)
                ],
            }
        )

    duplicate_groups.sort(key=lambda g: g["reclaimable_bytes"], reverse=True)
    return {
        "roots": existing_roots,
        "scanned_count": scanned_count,
        "group_count": len(duplicate_groups),
        "duplicate_groups": duplicate_groups,
        "total_reclaimable_bytes": total_reclaimable,
        "total_reclaimable_str": format_size(total_reclaimable),
    }


def delete_duplicate_paths(paths: List[str], roots: List[str]) -> Dict[str, object]:
    """Delete selected duplicate paths only if they reside strictly inside `roots`."""
    resolved_roots = [os.path.realpath(normalize_dir_path(r)) for r in roots if r and r.strip()]
    deleted = 0
    freed_bytes = 0
    failed: List[str] = []

    for raw_p in paths:
        if not raw_p:
            continue
        real_p = os.path.realpath(raw_p)
        inside_root = any(
            real_p != rr and real_p.startswith(rr.rstrip(os.sep) + os.sep)
            for rr in resolved_roots
        )
        if not inside_root:
            failed.append(f"{raw_p}: 不在允许的扫描根目录下")
            continue
        if not os.path.isfile(real_p):
            failed.append(f"{raw_p}: 文件不存在")
            continue
        try:
            freed_bytes += int(safe_delete_file_and_empty_dirs(real_p, resolved_roots) or 0)
            deleted += 1
        except Exception as exc:
            failed.append(f"{raw_p}: {exc}")

    return {
        "deleted_count": deleted,
        "freed_bytes": freed_bytes,
        "freed_str": format_size(freed_bytes),
        "failed": failed,
    }


def compare_directories(roots: List[str], auto_keep_larger: bool = False, dry_run: bool = False):
    """对比目录并处理重名/同番号文件"""
    print("=" * 70)
    print("🔍 正在扫描各目录中的视频文件...")
    for idx, r in enumerate(roots, 1):
        print(f"  目录 [{idx}]: {r}")
    print("=" * 70)

    # 收集全部视频
    all_videos: Dict[str, List[VideoItem]] = {}
    for r in roots:
        items = scan_root(r)
        print(f"  📁 {r}: 发现 {len(items)} 部视频文件")
        for it in items:
            all_videos.setdefault(it.code, []).append(it)

    # 筛选出存在重复/多个文件的番号
    duplicates: Dict[str, List[VideoItem]] = {
        code: items for code, items in all_videos.items() if len(items) > 1
    }

    print("\n" + "=" * 70)
    if not duplicates:
        print("🎉 太棒了！在所选目录中未发现任何重复的番号或冲突文件！")
        print("=" * 70)
        return

    print(f"⚠️  共发现 {len(duplicates)} 个番号存在重复文件或多版本共存：")
    print("=" * 70 + "\n")

    # 统计数据
    total_freed_bytes = 0
    resolved_count = 0

    # 如果启用了自动全量模式
    if auto_keep_larger and not dry_run:
        print("⚡ 【全自动模式生效】将自动保留体积最大（画质更优）的一份，清理其他较小副本...\n")

    for idx, (code, items) in enumerate(sorted(duplicates.items()), 1):
        # 按体积降序排列，排在第1位的是最大的
        items.sort(key=lambda x: x.size, reverse=True)
        max_item = items[0]

        if HAS_RICH and console:
            table = Table(
                title=f"【番号 {idx}/{len(duplicates)}】{code} (共 {len(items)} 份副本)",
                show_header=True,
                header_style="bold magenta"
            )
            table.add_column("选项", justify="center", style="bold cyan", width=6)
            table.add_column("状态 / 推荐", justify="center", width=18)
            table.add_column("文件名与完整路径", style="white", min_width=35)
            table.add_column("大小", justify="right", style="green", width=22)
            table.add_column("修改日期", justify="center", style="dim", width=18)

            for i, it in enumerate(items, 1):
                is_max = (i == 1)
                rec_str = "[bold green]★ 体积最大(优)[/bold green]" if is_max else "[dim]较小副本[/dim]"
                # 计算与最大文件的差值
                diff_str = ""
                if not is_max:
                    diff = max_item.size - it.size
                    diff_str = f" [red](-{format_size(diff)})[/red]"

                table.add_row(
                    f"[{i}]",
                    rec_str,
                    f"[bold]{it.filename}[/bold]\n[dim]{it.path}[/dim]",
                    f"{format_size(it.size)}{diff_str}",
                    format_time(it.mtime)
                )
            console.print(table)
        else:
            print(f"--- 【番号 {idx}/{len(duplicates)}】{code} (共 {len(items)} 份副本) ---")
            for i, it in enumerate(items, 1):
                tag = "★ [体积最大/推荐保留]" if i == 1 else "  [较小副本]"
                print(f"  [{i}] {tag} {it.filename} ({format_size(it.size)})")
                print(f"      路径: {it.path} (修改于 {format_time(it.mtime)})")

        # 预演模式直接跳过操作
        if dry_run:
            print("  [Dry-Run 模式] 仅做展示对比，不执行删除。\n")
            continue

        # 决策选择
        chosen_keep_index: Optional[int] = None

        if auto_keep_larger:
            # 自动选择第 1 个（体积最大）
            chosen_keep_index = 1
            print(f"  👉 [自动决策] 保留选项 [1]（体积最大），将删除其他副本。")
        else:
            # 交互模式
            options_prompt = f"请选择要保留的序号 (1-{len(items)}), 或 [K]均保留跳过, [A]后续全部自动保留最大, [Q]退出: "
            while True:
                choice = input(f"\n{options_prompt}").strip().upper()
                if choice == "Q":
                    print("\n🛑 用户中止操作。")
                    return
                elif choice == "K" or choice == "":
                    print("  ⏭️ 已跳过此组，均保留。")
                    break
                elif choice == "A":
                    auto_keep_larger = True
                    chosen_keep_index = 1
                    print("  ⚡ 已开启全局自动模式：将保留选项 [1]，且后续所有重复项均自动保留体积最大者！")
                    break
                elif choice.isdigit() and 1 <= int(choice) <= len(items):
                    chosen_keep_index = int(choice)
                    break
                else:
                    print(f"  ❌ 输入无效，请输入 1-{len(items)}、K、A 或 Q。")

        # 执行删除未被选中的副本
        if chosen_keep_index is not None:
            keep_item = items[chosen_keep_index - 1]
            print(f"\n  ✅ 决定保留: {keep_item.path}")
            for i, it in enumerate(items, 1):
                if i != chosen_keep_index:
                    print(f"  🗑️ 正在删除冗余副本: {it.path} ({format_size(it.size)}) ...")
                    del_bytes = safe_delete_file_and_empty_dirs(it.path, roots)
                    total_freed_bytes += del_bytes
            resolved_count += 1
            print("  ✨ 处理完毕！\n")

    print("\n" + "=" * 70)
    if dry_run:
        print("📋 扫描与对比报告生成完毕！(未修改任何文件)")
    else:
        print(f"🎉 整理完成！共处理了 {resolved_count} 组重复文件，为您释放存储空间: {format_size(total_freed_bytes)}")
    print("=" * 70)


def main():
    parser = argparse.ArgumentParser(description="多目录视频文件比对与去重挑选工具")
    parser.add_argument(
        "dirs",
        nargs="*",
        help="待比对的根目录列表 (例如: X:\\ Y:\\ 或 /vol00/Hitachi...)"
    )
    parser.add_argument(
        "-a", "--auto",
        action="store_true",
        help="自动批量模式：所有重复番号自动保留体积最大的一份，清理较小者"
    )
    parser.add_argument(
        "-n", "--dry-run",
        action="store_true",
        help="预演模式：仅扫描并显示所有重复项对比表格，不进行任何删除"
    )

    args = parser.parse_args()

    # 默认路径根据操作系统自适应
    default_a = r"X:\\" if os.name == 'nt' else "/vol00/Hitachi HDS721050CLA362"
    default_b = r"Y:\\" if os.name == 'nt' else "/vol00/WDC WD5000AAKX-603CA0"

    # 如果命令行未传参数，采用交互式询问输入
    roots = []
    if args.dirs:
        for d in args.dirs:
            norm = normalize_dir_path(d)
            if os.path.exists(norm):
                roots.append(norm)
            else:
                print(f"❌ 目录不存在: {d}")
    else:
        print("=======================================================")
        print("       JAV 视频文件多目录智能比对与去重工具")
        print("=======================================================")
        print("请依次指定要比对的两个根目录（支持本地目录、挂载点或盘符）：")
        
        d1 = input(f"请输入目录 A (默认 {default_a} ): ").strip()
        if not d1:
            d1 = default_a
        d1 = normalize_dir_path(d1)

        d2 = input(f"请输入目录 B (默认 {default_b} ): ").strip()
        if not d2:
            d2 = default_b
        d2 = normalize_dir_path(d2)

        for d in [d1, d2]:
            if os.path.exists(d):
                roots.append(d)
            else:
                print(f"❌ 目录不存在: {d}")

    if len(roots) < 1:
        print("❌ 未提供有效的可比对目录，程序退出。")
        sys.exit(1)

    compare_directories(
        roots=roots,
        auto_keep_larger=args.auto,
        dry_run=args.dry_run
    )


if __name__ == "__main__":
    main()
