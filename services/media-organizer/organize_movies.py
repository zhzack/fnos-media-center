# -*- coding: utf-8 -*-
"""
常规电影与影视智能整理工具 (Movies Organizer)
功能：
1. 深度扫描指定影视目录，自动过滤并清除 macOS `._*` 隐藏文件、迅雷临时文件与种子垃圾；
2. 智能解析电影名称与上映年份（去除压制组、分辨率、编码、音轨等噪音）；
3. 将散落在根目录的松散文件或命名混乱的单片目录规范化为标准影视库结构：
   - 目标格式：`电影名 (年份)/电影名 (年份).扩展名`
4. 同步规范迁移伴随字幕文件（.srt, .ass, .vtt 等）；
5. 保护合集目录（如 变形金刚、碟中谍、指环王 等多部合辑）；
6. 自动清理整理后遗留的无用空目录。
"""

import os
import re
import sys
import shutil
import argparse
from typing import List, Dict, Tuple, Optional, Set
from movie_parser import (
    VIDEO_EXTENSIONS, SUBTITLE_EXTENSIONS, JUNK_EXTENSIONS,
    is_mac_junk, parse_movie_filename, is_movie_file
)

# 默认飞牛 NAS 电影目录 与 Windows 回退测试目录
DEFAULT_NAS_MOVIE_DIR = "/vol00/ST1000NM0033-9ZM173/电影"
DEFAULT_WIN_MOVIE_DIR = r"X:\电影"


def get_actual_target_dir(dir_path: str) -> str:
    """自动兼容路径，检查存在性"""
    if os.path.exists(dir_path):
        return os.path.abspath(dir_path)
    if os.name == 'nt' and dir_path == DEFAULT_NAS_MOVIE_DIR:
        if os.path.exists(DEFAULT_WIN_MOVIE_DIR):
            return DEFAULT_WIN_MOVIE_DIR
    return os.path.abspath(dir_path)


def is_already_standardized(parent_dir: str, filename: str) -> bool:
    """判断一个视频是否已经位于标准电影目录结构中（例如：`奥本海默 (2023)/奥本海默 (2023).mkv`）"""
    folder_name = os.path.basename(parent_dir)
    file_stem, _ = os.path.splitext(filename)
    
    # 检查文件夹是否为 "片名 (年份)" 格式
    folder_match = re.search(r'^(.*?)\s*\(((?:19|20)\d{2})\)$', folder_name)
    if not folder_match:
        return False
        
    # 如果文件名与文件夹名一致，或包含相同的主标题与年份，视为已标准化
    if file_stem == folder_name or folder_name in file_stem:
        return True
    return False


def is_series_collection_dir(dir_path: str) -> bool:
    """判断目录是否为合集系列目录（例如：变形金刚、碟中谍、指环王、漫威等）"""
    bname = os.path.basename(dir_path)
    collection_keywords = {'变形金刚', '碟中谍', '谍影重重', '指环王', '漫威', '三部曲', '系列', '合集', '钢铁侠'}
    for kw in collection_keywords:
        if kw in bname:
            return True
            
    # 或者统计目录下的电影视频数：若直接包含 2 部及以上不同大电影且没有年份标签
    has_year = re.search(r'\b(?:19|20)\d{2}\b', bname) is not None
    if not has_year:
        videos = [f for f in os.listdir(dir_path) if is_movie_file(os.path.join(dir_path, f))]
        if len(videos) >= 2:
            return True
            
    return False


def clean_junk_in_dir(base_dir: str, dry_run: bool = False) -> int:
    """清除 macOS 苹果垃圾 `._*` 以及下载残留垃圾"""
    deleted_count = 0
    for root, dirs, files in os.walk(base_dir, topdown=False):
        for f in files:
            full_path = os.path.join(root, f)
            _, ext = os.path.splitext(f)
            if is_mac_junk(f) or ext.lower() in JUNK_EXTENSIONS or f == 'Thumbs.db':
                deleted_count += 1
                if not dry_run:
                    try:
                        os.remove(full_path)
                    except OSError:
                        pass
        # 清理空目录
        for d in dirs:
            dir_full = os.path.join(root, d)
            try:
                if not os.listdir(dir_full):
                    if not dry_run:
                        os.rmdir(dir_full)
            except OSError:
                pass
    return deleted_count


def organize_movies(base_dir: str, dry_run: bool = False, clean_junk: bool = True):
    """
    执行电影整理核心主流程
    """
    actual_dir = get_actual_target_dir(base_dir)
    print("=" * 70)
    print(f"🎬 常规电影智能整理与规范化工具")
    print(f"📁 目标目录: {actual_dir}")
    print(f"⚙️ 运行模式: {'【预演 (Dry-Run)】不修改任何文件' if dry_run else '【正式执行】正在移动与规范化'}")
    print("=" * 70)

    if not os.path.exists(actual_dir):
        print(f"❌ 错误: 目标目录不存在: {actual_dir}")
        return

    # 1. 垃圾预清理
    if clean_junk:
        junk_count = clean_junk_in_dir(actual_dir, dry_run=dry_run)
        if junk_count > 0:
            print(f"🧹 已{'检测到' if dry_run else '清理'} {junk_count} 个苹果 ._* 隐藏缓存及残留垃圾文件")

    # 2. 收集待处理文件
    # 分两类处理：
    # A) 根目录下的松散电影文件 -> 规范化为专属独立子目录
    # B) 子目录中的非标准文件夹 -> 规范化目录名与内部主视频
    plan_actions = [] # list of (src_path, dst_path, type_str)

    items = os.listdir(actual_dir)
    for it in sorted(items):
        if is_mac_junk(it):
            continue
        full_path = os.path.join(actual_dir, it)

        # 情况 A: 根目录下的松散视频文件
        if os.path.isfile(full_path) and is_movie_file(full_path):
            parsed = parse_movie_filename(it)
            std_title = parsed['primary_title']
            std_year = parsed['year']
            
            target_folder_name = f"{std_title} ({std_year})" if std_year else std_title
            target_file_name = f"{std_title} ({std_year}){parsed['ext']}" if std_year else f"{std_title}{parsed['ext']}"
            
            target_folder_path = os.path.join(actual_dir, target_folder_name)
            target_file_path = os.path.join(target_folder_path, target_file_name)

            plan_actions.append({
                'type': 'FILE_TO_FOLDER',
                'src': full_path,
                'dst': target_file_path,
                'target_dir': target_folder_path,
                'display': f"[新建并归类] {it} -> {target_folder_name}/{target_file_name}"
            })

            # 寻找同名伴随字幕
            base_stem, _ = os.path.splitext(it)
            for other in items:
                other_path = os.path.join(actual_dir, other)
                if os.path.isfile(other_path):
                    _, o_ext = os.path.splitext(other)
                    if o_ext.lower() in SUBTITLE_EXTENSIONS and other.startswith(base_stem):
                        sub_tag = other[len(base_stem):] # 例如 .chi.srt
                        target_sub_name = f"{std_title} ({std_year}){sub_tag}" if std_year else f"{std_title}{sub_tag}"
                        plan_actions.append({
                            'type': 'SUBTITLE',
                            'src': other_path,
                            'dst': os.path.join(target_folder_path, target_sub_name),
                            'target_dir': target_folder_path,
                            'display': f"  └─ [迁移字幕] {other} -> {target_folder_name}/{target_sub_name}"
                        })

        # 情况 B: 子文件夹
        elif os.path.isdir(full_path):
            # 如果是系列合集目录（如 变形金刚/），保持合集目录结构，但规范子集
            if is_series_collection_dir(full_path):
                sub_items = os.listdir(full_path)
                for s_it in sorted(sub_items):
                    s_full = os.path.join(full_path, s_it)
                    if os.path.isfile(s_full) and is_movie_file(s_full):
                        s_parsed = parse_movie_filename(s_it)
                        s_title = s_parsed['primary_title']
                        s_year = s_parsed['year']
                        new_name = f"{s_title} ({s_year}){s_parsed['ext']}" if s_year else f"{s_title}{s_parsed['ext']}"
                        new_path = os.path.join(full_path, new_name)
                        if s_full != new_path:
                            plan_actions.append({
                                'type': 'COLLECTION_VIDEO',
                                'src': s_full,
                                'dst': new_path,
                                'target_dir': full_path,
                                'display': f"[合集单片重命名] {it}/{s_it} -> {it}/{new_name}"
                            })
                continue

            # 检查子目录是否已经是标准目录
            sub_files = [f for f in os.listdir(full_path) if not is_mac_junk(f)]
            sub_videos = [f for f in sub_files if is_movie_file(os.path.join(full_path, f))]

            if len(sub_videos) == 1:
                main_video = sub_videos[0]
                # 检查目录名与视频名是否已经符合标准
                if is_already_standardized(full_path, main_video):
                    continue

                # 优先从目录名与视频名中综合解析标准片名
                parsed_dir = parse_movie_filename(it)
                parsed_video = parse_movie_filename(main_video)

                std_title = parsed_dir['primary_title'] if parsed_dir['primary_title'] != it else parsed_video['primary_title']
                std_year = parsed_dir['year'] or parsed_video['year']

                target_folder_name = f"{std_title} ({std_year})" if std_year else std_title
                target_folder_path = os.path.join(actual_dir, target_folder_name)

                target_video_name = f"{std_title} ({std_year}){parsed_video['ext']}" if std_year else f"{std_title}{parsed_video['ext']}"
                target_video_path = os.path.join(target_folder_path, target_video_name)

                # 重命名/规范化目录与视频
                plan_actions.append({
                    'type': 'FOLDER_RENAME',
                    'src_dir': full_path,
                    'dst_dir': target_folder_path,
                    'main_video_old': os.path.join(full_path, main_video),
                    'main_video_new': target_video_path,
                    'display': f"[规范化目录与影片] {it}/ -> {target_folder_name}/ ({target_video_name})"
                })

    print(f"\n📊 扫描完毕：共规划 {len(plan_actions)} 项规范化操作")
    if not plan_actions:
        print("🎉 恭喜！当前目录下所有电影均已符合标准规范，无需调整！")
        return

    print("\n📋 规划调整清单:")
    for act in plan_actions:
        print(f"  {act['display']}")

    if dry_run:
        print("\n💡 当前处于预演模式，未对磁盘做任何实际改动。如需执行，请去掉 --dry-run 参数。")
        return

    # 执行操作
    print("\n🚀 正在执行整理...")
    success_count = 0
    for act in plan_actions:
        try:
            if act['type'] in ('FILE_TO_FOLDER', 'SUBTITLE'):
                os.makedirs(act['target_dir'], exist_ok=True)
                if act['src'] != act['dst']:
                    shutil.move(act['src'], act['dst'])
                    success_count += 1
            elif act['type'] == 'COLLECTION_VIDEO':
                if act['src'] != act['dst']:
                    os.rename(act['src'], act['dst'])
                    success_count += 1
            elif act['type'] == 'FOLDER_RENAME':
                # 先重命名内部主视频
                src_dir = act['src_dir']
                dst_dir = act['dst_dir']
                v_old = act['main_video_old']
                v_name = os.path.basename(act['main_video_new'])
                
                # 如果目录名需要变更
                if src_dir != dst_dir:
                    # 先在原目录内改名视频
                    temp_v_new = os.path.join(src_dir, v_name)
                    if os.path.exists(v_old) and v_old != temp_v_new:
                        os.rename(v_old, temp_v_new)
                    # 再移动/重命名整个目录
                    os.rename(src_dir, dst_dir)
                else:
                    if os.path.exists(v_old) and v_old != act['main_video_new']:
                        os.rename(v_old, act['main_video_new'])
                success_count += 1
        except Exception as e:
            print(f"⚠️ 处理失败 [{act['display']}]: {e}")

    # 清理遗留的空目录
    clean_junk_in_dir(actual_dir, dry_run=False)

    print(f"\n✅ 整理完毕！成功处理 {success_count} 个影片/目录。")
    print("💡 接下来可直接运行常规电影刮削程序，为规范化后的电影自动下载海报与元数据！")


def get_target_directories(specified_dir: Optional[str] = None) -> List[str]:
    """获取待整理常规电影目录列表，若未显式指定，则在 Linux/NAS 上自动联动飞牛影视数据库获取全部电影目录"""
    if specified_dir and specified_dir != DEFAULT_NAS_MOVIE_DIR:
        return [get_actual_target_dir(specified_dir)]

    if os.name != 'nt':
        try:
            from feiniu_reader import get_movie_directories
            m_dirs = get_movie_directories()
            if m_dirs:
                print(f"📡 已从飞牛影视 APP 自动识别到 {len(m_dirs)} 个关联电影目录:")
                for d in m_dirs:
                    print(f"   • {d}")
                return m_dirs
        except Exception:
            pass

    return [get_actual_target_dir(specified_dir or DEFAULT_NAS_MOVIE_DIR)]


def main():
    parser = argparse.ArgumentParser(description="常规电影智能整理工具")
    parser.add_argument("-d", "--dir", default=DEFAULT_NAS_MOVIE_DIR, help="待整理的电影目录路径")
    parser.add_argument("--dry-run", action="store_true", help="预演模式，仅预览待调整清单，不修改任何文件")
    parser.add_argument("--no-clean", action="store_true", help="不自动清理垃圾文件与空目录")

    args = parser.parse_args()
    target_dirs = get_target_directories(args.dir if args.dir != DEFAULT_NAS_MOVIE_DIR else None)
    for td in target_dirs:
        organize_movies(
            base_dir=td,
            dry_run=args.dry_run,
            clean_junk=not args.no_clean
        )


if __name__ == "__main__":
    main()
