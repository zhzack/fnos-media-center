#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JAV 视频文件智能整理与归类脚本
功能：
1. 递归扫描指定目录中的所有视频文件与下载文件夹。
2. 剥离下载发布站的网址前缀（如 489155.com@、4k2.me@、ccc11.cc@ 等）及修饰后缀（如 -C, -UC, -AI 等）。
3. 规范化为全大写标准番号（如 CAWD-949.mp4、SONE-860.mp4）。
4. 相同系列/前缀的文件自动归入对应的系列文件夹（如 CAWD/、SONE/）。
5. 智能支持字幕文件（.vtt, .srt, .ass 等）自动随视频同步归类至系列目录。
6. 智能多版本冲突保护：同一番号若存在多个不同版本（如普通版与 -UC 无码破解版），均自动安全归入同一系列文件夹，保留版本后缀防止覆盖。
7. 自动清理 .torrent、.nfo、.url 等冗余垃圾文件，并自动移除清理后的空文件夹。
8. 支持 --dry-run 预演模式，避免误操作。
"""

import os
import sys
import re
import stat
import shutil
import argparse
from typing import List, Tuple, Set, Optional

# 默认整理目录（网络共享路径）
if os.name == 'nt':
    DEFAULT_DIR = r"H:\hh"
    FALLBACK_DIR = r"X:\\"
else:
    DEFAULT_DIR = "/vol00/Hitachi HDS721050CLA362"
    FALLBACK_DIR = "/vol00"

# 视频后缀集合 (剔除 .iso 避免误碰系统光盘镜像)
VIDEO_EXTENSIONS = {
    '.mp4', '.mkv', '.avi', '.wmv', '.mov', '.flv', '.rmvb', '.ts', '.m4v'
}

# 关联字幕后缀集合（自动随视频归入系列目录，避免遗留空广告文件夹）
SUBTITLE_EXTENSIONS = {
    '.vtt', '.srt', '.ass', '.ssa', '.sub'
}

# 伴生影视元数据文件（刮削生成的海报与NFO，自动伴随视频移动，绝不误删）
METADATA_NAMES = {
    'movie.nfo', 'poster.jpg', 'fanart.jpg', 'thumb.jpg', 'banner.jpg',
    'landscape.jpg', 'clearart.png', 'logo.png'
}

# 自动清理的非视频垃圾文件后缀 (绝不误删有效的元数据)
JUNK_EXTENSIONS = {
    '.torrent', '.url', '.html', '.htm'
}

# 常见非番号词汇排除列表 (防止动画、3D建模、系统镜像、字幕组标签或日常词汇被误识别为番号)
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
    "GAMES", "UPDATE", "PATCH", "FINAL", "FANTASY", "NIKKE", "LOST", "CANVAS", "RECORD",
    "EP", "IV", "CRC", "POPGO", "VCB", "DDP", "ATMOS", "WEB", "DL", "RAW", "RAWS", "NEKOMOE",
    "SAKURATO", "LOHI", "LOLIHOUSE", "AIROTA", "FLUX"
}

# 系统与受保护目录（严格忽略不触碰）
SYSTEM_DIRS = {
    "system volume information", "$recycle.bin", ".git", ".idea", ".vscode", "__pycache__"
}

# 标准番号正则：匹配常规字母前缀+数字番号，或 FC2 系列（兼容 MIDA-573ch / MIDA-573UC / MIDA-573中字）
CODE_REGEX = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,6})[-_ ]?(\d{2,5})"
    r"(?=$|[^A-Za-z0-9]|(?:ch|chs|cht|zh|cn|uc|un|uncensored|sub|subs|hack|leak|fhd|uhd|4k|hd|vr|cd\d*|pt\d*|part\d*|[cusra])(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
FC2_REGEX = re.compile(r'FC2[-_]?(?:PPV)?[-_]?(\d{5,7})', re.IGNORECASE)
CARIB_REGEX = re.compile(r'(\d{6})[-_](\d{3})', re.IGNORECASE)


def remove_readonly(func, path, excinfo):
    """处理 Windows 只读文件的删除异常"""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception as e:
        print(f"  [ERROR] 无法移除 {path}: {e}")


def parse_code_and_prefix(filename_without_ext: str) -> Optional[Tuple[str, str]]:
    """
    从文件名中提取标准番号及系列前缀
    返回: (series_prefix, standard_code)
    例如: '489155.com@CAWD-949-U' -> ('CAWD', 'CAWD-949')
         'ccc11.cc@MIDA-609'     -> ('MIDA', 'MIDA-609')
         '4k2.me@cawd-980'       -> ('CAWD', 'CAWD-980')
         'SSIS586S'              -> ('SSIS', 'SSIS-586')
    """
    # 0. 剔除常见的 8 位十六进制 CRC32 校验码，如 (0AC80496) 或 [175BB214]
    clean = re.sub(r'[\(\[][0-9a-fA-F]{8}[\)\]]', '', filename_without_ext).strip()

    # 1. 剥离广告网址前缀 (如 xxx.com@, xxx.me@, xxx.cc@)
    clean = re.sub(r'^.*?@', '', clean).strip()
    
    # 2. 剥离中括号前缀或常见标签 (如 [中文字幕], 【无码】)
    clean = re.sub(r'^[\[【][^\]】]*[\]】]', '', clean).strip()

    # 3. 匹配 FC2
    m_fc2 = FC2_REGEX.search(clean)
    if m_fc2:
        return "FC2", f"FC2-PPV-{m_fc2.group(1)}"

    # 4. 匹配 一本道 / 加勒比 (6位日期-3位序号)
    m_carib = CARIB_REGEX.search(clean)
    if m_carib:
        return "CARIB", f"{m_carib.group(1)}-{m_carib.group(2)}"

    # 5. 匹配常规标准番号 (字母前缀 + 数字)，跳过技术标签前缀继续向后查找
    for m in CODE_REGEX.finditer(clean):
        prefix = m.group(1).upper()
        if prefix not in IGNORE_PREFIXES:
            number = m.group(2)
            return prefix, f"{prefix}-{number}"

    return None


def get_actual_target_dir(base_dir: str) -> str:
    """确认目标目录是否存在，支持任意网络 UNC 路径、本地盘符、相对路径无缝切换"""
    b = base_dir.strip().strip('"').strip("'")
    
    # 针对单一盘符输入 (如 "Y:" 或 "D:"，自动规范化为带反斜杠的根目录 "Y:\")
    if re.match(r'^[A-Za-z]:$', b):
        b = b + "\\"

    if os.path.exists(b):
        return os.path.abspath(b)
    if b == DEFAULT_DIR and os.path.exists(FALLBACK_DIR):
        return FALLBACK_DIR
    return b


def scan_directory(base_dir: str):
    """扫描目录，收集视频与字幕移动任务、垃圾文件删除任务与空目录"""
    # 安全防护：严格禁止对动漫库、常规电影库误执行 JAV 番号整理
    abs_dir = os.path.abspath(base_dir).lower()
    if any(k in abs_dir for k in ["动漫", "anime", "wdc wd5000aakx-603ca0"]):
        print(f"🛑 [安全保护] 检测到目标目录 '{base_dir}' 为动漫专用库，已自动拒绝执行 JAV 番号整理！")
        return [], [], []

    moves = []          # (src_file, target_dir, target_file, prefix, new_name)
    junk_deletions = [] # (file_path)
    old_dirs = []       # (dir_path)

    entries = sorted(os.listdir(base_dir))

    for entry in entries:
        entry_lower = entry.lower()
        if entry_lower in SYSTEM_DIRS:
            continue

        entry_path = os.path.join(base_dir, entry)

        if os.path.isdir(entry_path):
            old_dirs.append(entry_path)
            for root, dirs, files in os.walk(entry_path):
                dirs[:] = [d for d in dirs if d.lower() not in SYSTEM_DIRS]
                for f in files:
                    file_path = os.path.join(root, f)
                    ext = os.path.splitext(f)[1].lower()
                    raw_name = os.path.splitext(f)[0]
                    f_lower = f.lower()

                    if ext in VIDEO_EXTENSIONS or ext in SUBTITLE_EXTENSIONS:
                        res = parse_code_and_prefix(raw_name)
                        # 如果文件名未解析出番号，尝试从父级目录名解析 (如 ccc11.cc@MIDA-609/...)
                        if not res:
                            res = parse_code_and_prefix(os.path.basename(root))
                        if res:
                            prefix, code = res
                            new_name = f"{code}{ext}"
                            tdir = os.path.join(base_dir, prefix, code)
                            tfile = os.path.join(tdir, new_name)
                            
                            # 如果该文件已经在目标独立文件夹内，无需重复移动
                            if os.path.abspath(os.path.dirname(file_path)) == os.path.abspath(tdir):
                                continue

                            moves.append((file_path, tdir, tfile, prefix, new_name))
                        else:
                            print(f"  [WARN] 无法识别番号的文件: {file_path}")
                    elif f_lower in METADATA_NAMES or (ext == '.nfo' and (f_lower == 'movie.nfo' or parse_code_and_prefix(raw_name))):
                        # 保留刮削元数据，若父目录正在被迁移，元数据也跟随迁移
                        res = parse_code_and_prefix(os.path.basename(root)) or parse_code_and_prefix(raw_name)
                        if res:
                            prefix, code = res
                            tdir = os.path.join(base_dir, prefix, code)
                            tfile = os.path.join(tdir, f)
                            if os.path.abspath(os.path.dirname(file_path)) != os.path.abspath(tdir):
                                moves.append((file_path, tdir, tfile, prefix, f))
                    elif ext in JUNK_EXTENSIONS or ext == '.nfo':
                        junk_deletions.append(file_path)
        else:
            ext = os.path.splitext(entry)[1].lower()
            raw_name = os.path.splitext(entry)[0]
            if ext in VIDEO_EXTENSIONS or ext in SUBTITLE_EXTENSIONS:
                res = parse_code_and_prefix(raw_name)
                if res:
                    prefix, code = res
                    new_name = f"{code}{ext}"
                    tdir = os.path.join(base_dir, prefix, code)
                    tfile = os.path.join(tdir, new_name)
                    moves.append((entry_path, tdir, tfile, prefix, new_name))
                else:
                    print(f"  [WARN] 无法识别番号的文件: {entry_path}")
            elif ext in JUNK_EXTENSIONS or ext == '.nfo':
                junk_deletions.append(entry_path)

    return moves, junk_deletions, old_dirs


def organize(base_dir: str, dry_run: bool = False, clean_junk: bool = True):
    base_dir = get_actual_target_dir(base_dir)
    if not os.path.exists(base_dir):
        print(f"❌ 目标目录不存在: {base_dir}")
        return

    print("=" * 65)
    print(f"📁 目标目录: {base_dir}")
    print(f"⚙️  运行模式: {'【预演 (Dry-Run)】不修改任何文件' if dry_run else '【正式执行】开始重命名与整理'}")
    print(f"🧹 垃圾清理: {'启用 (清理种子/nfo并删除空目录)' if clean_junk else '禁用'}")
    print("=" * 65)

    moves, junk_deletions, old_dirs = scan_directory(base_dir)

    real_moves = []
    for src, tdir, tfile, prefix, new_name in moves:
        if os.path.abspath(src) != os.path.abspath(tfile):
            real_moves.append((src, tdir, tfile, prefix, new_name))

    print(f"\n📊 扫描结果:")
    print(f"  • 待归类与重命名的文件: {len(real_moves)} 部/份")
    print(f"  • 已归类符合规范的文件: {len(moves) - len(real_moves)} 部/份")
    print(f"  • 待清理的非视频垃圾文件: {len(junk_deletions)} 个")
    print(f"  • 待检查的旧文件夹: {len(old_dirs)} 个\n")

    if real_moves:
        print("🎬 整理移动清单:")
        for src, tdir, tfile, prefix, new_name in sorted(real_moves, key=lambda x: x[3]):
            rel_src = os.path.relpath(src, base_dir)
            rel_dst = os.path.relpath(tfile, base_dir)
            print(f"  [移动] {rel_src} -> {rel_dst}")

    if clean_junk and junk_deletions:
        print(f"\n🗑️  待清理垃圾文件 ({len(junk_deletions)} 个):")
        for jf in junk_deletions[:10]:
            print(f"  [删除] {os.path.relpath(jf, base_dir)}")
        if len(junk_deletions) > 10:
            print(f"  ... 以及其他 {len(junk_deletions) - 10} 个文件")

    if dry_run:
        print("\n💡 当前处于预演模式，未对磁盘做任何实际改动。如需执行，请去掉 --dry-run 参数。")
        return

    if not real_moves and not junk_deletions:
        print("\n✨ 所有文件已是最新规整状态，无需任何操作！")
        return

    # 正式执行
    print("\n🚀 正在执行操作...")
    
    # 1. 创建系列文件夹
    target_dirs = set(m[1] for m in real_moves)
    for td in target_dirs:
        os.makedirs(td, exist_ok=True)

    # 2. 移动并重命名视频与字幕
    success_move = 0
    for src, tdir, tfile, prefix, new_name in real_moves:
        try:
            final_tfile = tfile
            # 多版本冲突解决逻辑：如果目标同名文件已存在，安全保留区分后缀并放入同系列目录
            if os.path.exists(final_tfile) and os.path.abspath(src) != os.path.abspath(final_tfile):
                src_fname, src_ext = os.path.splitext(os.path.basename(src))
                base_target, target_ext = os.path.splitext(tfile)
                
                # 检查原文件名是否包含特殊版本标识 (如 -UC, -AI, -CH, ch, -C, -4K 等)
                diff_match = re.search(r'(?:[-_]|(?<=\d))(UC|AI|CHS|CHT|CH|ZH|C|4K|FHD|HD)\b', src_fname, re.IGNORECASE)
                if diff_match:
                    tag = diff_match.group(1).upper()
                    candidate = f"{base_target}-{tag}{target_ext}"
                    if not os.path.exists(candidate):
                        final_tfile = candidate

                counter = 2
                while os.path.exists(final_tfile) and os.path.abspath(src) != os.path.abspath(final_tfile):
                    final_tfile = f"{base_target}_{counter}{target_ext}"
                    counter += 1

                print(f"  [多版本归并] 检测到已有同番号文件，更名为: {os.path.basename(final_tfile)}")

            shutil.move(src, final_tfile)
            success_move += 1
        except Exception as e:
            print(f"  [错误] 移动失败 {src} -> {e}")

    # 3. 清理垃圾文件
    if clean_junk:
        for jf in junk_deletions:
            try:
                if os.path.exists(jf):
                    os.remove(jf)
            except Exception as e:
                print(f"  [错误] 删除文件失败 {jf} -> {e}")

        # 4. 清理旧空目录（由深到浅）
        all_dirs = []
        for d in old_dirs:
            if os.path.exists(d):
                for root, dirs, _ in os.walk(d, topdown=False):
                    for sub in dirs:
                        all_dirs.append(os.path.join(root, sub))
                all_dirs.append(d)

        protected_dirs = {os.path.abspath(base_dir)}
        for td in target_dirs:
            protected_dirs.add(os.path.abspath(td))
            protected_dirs.add(os.path.abspath(os.path.dirname(td)))

        for d in all_dirs:
            if os.path.abspath(d) in protected_dirs:
                continue
            if os.path.exists(d) and not os.listdir(d):
                try:
                    os.rmdir(d)
                except Exception:
                    pass

    print(f"\n✅ 整理完毕！成功移动/重命名 {success_move} 个文件。")


def get_target_directories(specified_dir: Optional[str] = None) -> List[str]:
    """获取待整理目录列表，若未显式指定，则在 Linux/NAS 上自动联动飞牛影视数据库获取全部配置目录"""
    if specified_dir and specified_dir != DEFAULT_DIR:
        return [get_actual_target_dir(specified_dir)]

    if os.name != 'nt':
        try:
            from feiniu_reader import get_configured_directories
            feiniu_dirs = get_configured_directories(library_names=["aaa"])
            if not feiniu_dirs:
                feiniu_dirs = get_configured_directories()
            if feiniu_dirs:
                print(f"📡 已从飞牛影视 APP 自动识别到 {len(feiniu_dirs)} 个关联影视目录:")
                for d in feiniu_dirs:
                    print(f"   • {d}")
                return feiniu_dirs
        except Exception:
            pass

    return [get_actual_target_dir(specified_dir or DEFAULT_DIR)]


def main():
    parser = argparse.ArgumentParser(description="JAV 视频智能归类与规范化工具")
    parser.add_argument(
        "-d", "--dir",
        default=DEFAULT_DIR,
        help=f"指定要整理的目标文件夹 (默认在 NAS 上自动联动飞牛影视配置，本地默认: {DEFAULT_DIR})"
    )
    parser.add_argument(
        "-n", "--dry-run",
        action="store_true",
        help="仅预演显示操作清单，不实际修改磁盘"
    )
    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="不删除非视频垃圾文件与空目录"
    )

    args = parser.parse_args()
    target_dirs = get_target_directories(args.dir if args.dir != DEFAULT_DIR else None)
    for td in target_dirs:
        organize(
            base_dir=td,
            dry_run=args.dry_run,
            clean_junk=not args.no_clean
        )


if __name__ == "__main__":
    main()
