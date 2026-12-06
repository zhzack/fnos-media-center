# -*- coding: utf-8 -*-
"""
常规电影与影视名称智能解析器
支持从复杂的影视文件名/目录名中去除压制组、分辨率、编码、音轨、字幕等噪音，
精准提取电影名、原名、上映年份，并生成 TMDB / 豆瓣 搜索候选词。
"""

import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

_REPO_PKG_DIR = Path(__file__).resolve().parents[2] / "packages"
if _REPO_PKG_DIR.is_dir() and str(_REPO_PKG_DIR) not in sys.path:
    sys.path.insert(0, str(_REPO_PKG_DIR))

from media_core.titles import (
    CLEAN_PATTERNS,
    COMPILED_CLEAN_PATTERNS,
    JUNK_EXTENSIONS,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    clean_title_noise,
    is_mac_junk,
    parse_movie_filename,
)


def is_movie_file(filepath: str) -> bool:
    """判断文件是否为常规电影视频文件"""
    if is_mac_junk(filepath):
        return False
    base = os.path.basename(filepath).lower()
    if 'sample' in base:
        return False
        
    # 忽略 Extras / Featurettes 等花絮与字幕附加目录
    norm_path = filepath.replace('\\', '/').lower()
    for extra_kw in ('/extras', '/featurettes', '/subs', '/subtitles', '/menu', '/fonts'):
        if extra_kw in norm_path:
            return False

    _, ext = os.path.splitext(filepath)
    if ext.lower() not in VIDEO_EXTENSIONS:
        return False
    # 排除小于 150MB 的非电影文件（片头、宣传片等）
    try:
        if os.path.getsize(filepath) < 150 * 1024 * 1024:
            return False
    except OSError:
        pass
    return True
