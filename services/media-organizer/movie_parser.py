# -*- coding: utf-8 -*-
"""
常规电影与影视名称智能解析器
支持从复杂的影视文件名/目录名中去除压制组、分辨率、编码、音轨、字幕等噪音，
精准提取电影名、原名、上映年份，并生成 TMDB / 豆瓣 搜索候选词。
"""

import os
import re
from typing import Dict, List, Optional, Tuple, Any

# 常见视频文件扩展名
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.mov', '.ts', '.wmv', '.iso', '.flv', '.rmvb'}

# 字幕扩展名
SUBTITLE_EXTENSIONS = {'.srt', '.ass', '.ssa', '.vtt', '.sub', '.idx'}

# 垃圾文件扩展名
JUNK_EXTENSIONS = {'.torrent', '.url', '.nfo_bak', '.bt.xltd', '.td', '.cfg'}

# 发布组、压制组、网站前缀及后缀噪音词库
CLEAN_PATTERNS = [
    # 格式与分辨率
    r'\b1080[pPiI]\b', r'\b2160[pP]\b', r'\b4[kK]\b', r'\b720[pP]\b', r'\b576[pP]\b', r'\b480[pP]\b',
    r'\b[bB][dD][rR]ip\b', r'\b[bB]lu[rR]ay\b', r'\b[wW][eE][bB]-[dD][lL]\b', r'\b[wW][eE][bB][rR]ip\b',
    r'\bREMUX\b', r'\bHDTV\b', r'\bHR-HDTV\b', r'\bPROPER\b', r'\bIMAX\b',
    r'\bDoVi\b', r'\bHDR10\+?\b', r'\bHDR\b', r'\bDV\b', r'\b10bit\b', r'\b8bit\b',
    r'\bHEVC\b', r'\bx26[45]\b', r'\bH\.?26[45]\b', r'\bAVC\b', r'\bXVID\b',
    r'\bAAC(?:\d\.\d)?\b', r'\bDTS(?:-HD)?(?:\s*MA(?:\d\.\d)?)?\b', r'\bTrueHD(?:\s*\d\.\d)?\b',
    r'\bAtmos\b', r'\bFLAC(?:x\d)?\b', r'\bAC3\b', r'\bDDP(?:\s*\d\.\d)?\b', r'\bMP3\b',
    r'\b2Audio\b', r'\b4Audio\b', r'\b[Hh][Dd]\b', r'\b[Ff][Hh][Dd]\b', r'\b[Uu][Hh][Dd]\b',

    # 常见发布组、压制组与下载站点
    r'\bYYeTs[_\.]?\b', r'\bRARBG\b', r'\bVXT\b', r'\bMgB\b', r'\bBiTOR\b', r'\bFLUX\b',
    r'\bDreamHD\b', r'\bMiniHD\b', r'\bCnSCG\b', r'\bBTSJ5\b', r'\bAWKN\b', r'\bUUMp4\b',
    r'\bMOMOWEB\b', r'\bGrym\b', r'\bSLOT(?:\[rarbg\])?\b', r'\bDBD-Raws\b', r'\bLoliHouse\b',
    r'\bVCB-Studio\b', r'\bQuickIO\b', r'\bJadoo\b', r'\bWaLMaRT\b', r'\bFLHD\b', r'\bHDS\b',
    r'\bCTRLHD\b', r'\bCMCT\b', r'\bDYGC\b', r'\bMp4Ba\b', r'\bNukeHD\b', r'\bSADPANDA\b',
    r'\bSilence\b', r'\bBONE\b', r'\bFRDS\b', r'\bWiKi\b', r'\bCHD\b', r'\bHDC\b', r'\bTTG\b',
    r'\bADE\b', r'\bbeAst\b', r'\bGeek\b', r'\bZero\b', r'\b99Mp4\b',

    # 中文压制组与站点标签
    r'阳光电影', r'梦幻天堂', r'龙网', r'猪猪乐园', r'ヅ零落の叮ゞ', r'★.*?★',
    r'特效中英双字', r'中英双字', r'中英字幕', r'中文字幕', r'双语字幕', r'双语双字',
    r'国英双语', r'国粤英3语双字', r'国粤英3语', r'国英双字', r'国语双字', r'国语中字',
    r'国英粤台四语', r'国英粤三语', r'国粤双语', r'国台双语', r'国英', r'国粤', r'四语', r'三语', r'双语',
    r'韩语中字', r'韩语双字', r'简繁字幕', r'中英外挂', r'简繁外挂', r'简繁日双语外挂',
    r'英语双字', r'英语中字', r'意大利语中字', r'HD日语中字', r'日语中字',
    r'简体内嵌', r'繁体内嵌', r'内嵌中字', r'精校字幕', r'蓝光', r'高清', r'全高清', r'超清',
    r'导演剪辑加长版', r'导演剪辑版', r'加长版', r'未删减版', r'收藏版',
    r'Director\'?s\.?Cut', r'EXTENDED', r'UNRATED', r'REMASTERED',
    r'60帧率', r'1024X\d+', r'1280X\d+', r'1920X\d+', r'\d+\.\d+GB',
    r'FINNISH', r'ENSUBBEDWEB', r'Mandarin', r'Cantonese', r'CHS-ENG',
    r'CHS', r'ENG', r'CHT', r'AMZN', r'WEB', r'NF', r'Bilibili', r'iTunes'
]

# 编译噪音正则
COMPILED_CLEAN_PATTERNS = [re.compile(p, re.IGNORECASE) for p in CLEAN_PATTERNS]


def is_mac_junk(filename: str) -> bool:
    """判断是否为苹果 macOS 产生的 ._ 隐藏垃圾文件"""
    base = os.path.basename(filename)
    return base.startswith('._') or base == '.DS_Store'


def clean_title_noise(text: str) -> str:
    """清理字符串中的各类噪音标签"""
    cleaned = text
    # 去除方括号前缀如 [DBD-Raws], 【阳光电影】
    cleaned = re.sub(r'^(?:\[.*?\]|【.*?】)', ' ', cleaned)
    
    for pat in COMPILED_CLEAN_PATTERNS:
        cleaned = pat.sub(' ', cleaned)
        
    # 将点号、下划线、括号等特殊符号替换为自然空格
    cleaned = re.sub(r'[\._\-\(\)\[\]【】★☆]+', ' ', cleaned)
    # 去除两端及连续空白
    return ' '.join(cleaned.split()).strip()


def parse_movie_filename(raw_name: str) -> Dict[str, Any]:
    """
    解析电影文件名或目录名，返回结构化元数据：
    - cleaned_title: 纯净标题
    - cn_candidates: 中文候选词
    - en_candidates: 英文候选词
    - year: 上映年份 (如 '2023')
    - search_queries: 推荐的 TMDB/豆瓣 搜索关键词列表 (按优先级排序)
    """
    name, ext = os.path.splitext(raw_name)
    # 假冒扩展名的目录也当作文件名处理
    is_video_ext = ext.lower() in VIDEO_EXTENSIONS
    base = name if is_video_ext else raw_name
    
    # 1. 提取年份 (1900-2035)
    # 优先匹配带分隔符的4位年份
    year_match = re.search(r'(?:^|[\._\s\-\(\[])((?:19|20)\d{2})(?:[\._\s\-\)\]]|$)', base)
    year = year_match.group(1) if year_match else None
    
    # 2. 以年份为锚点拆分前半段 (通常是片名) 与后半段 (通常是压制规格)
    if year_match:
        before_year = base[:year_match.start()]
        after_year = base[year_match.end():]
    else:
        before_year = base
        after_year = ""
        
    # 清理 before_year
    clean_before = clean_title_noise(before_year)
    
    # 提取中文块 (2个及以上字符且必须包含汉字)
    cn_in_before = re.findall(r'(?=.*[\u4e00-\u9fa5])[\u4e00-\u9fa50-9：·！]{2,}', clean_before)
    
    # 提取英文块
    en_in_before = re.findall(r'[A-Za-z0-9\s]{2,}', re.sub(r'[\u4e00-\u9fa5]+', ' ', clean_before))
    en_in_before = [' '.join(e.split()) for e in en_in_before if len(e.strip()) >= 2]
    
    # 检查 after_year 中是否藏有中文片名（例如 Hope.2013.素媛.韩语中字）
    clean_after = clean_title_noise(after_year)
    cn_in_after = re.findall(r'(?=.*[\u4e00-\u9fa5])[\u4e00-\u9fa50-9：·！]{2,}', clean_after)
    
    # 过滤掉属于常见噪音的中文词汇
    ignore_cn_words = {
        '国英双语', '中英双字', '中英字幕', '中文字幕', '双语双字', '双语字幕',
        '韩语中字', '国语中字', '高清', '蓝光', '双字', '中字', '外挂', '字幕', '内嵌',
        '特效中英双字', '简繁字幕', '简繁外挂', '英语双字', '英语中字', '导演剪辑版',
        '国英', '国粤', '四语', '三语', '双语', '国配', '粤英', '台配'
    }
    cn_in_before = [w.strip() for w in cn_in_before if w.strip() not in ignore_cn_words]
    cn_in_after = [w.strip() for w in cn_in_after if w.strip() not in ignore_cn_words]
    
    # 构造搜索候选词列表（去重并保序）
    search_queries = []
    
    # 优先级 1: before_year 中的中文名（如 人工智能、奥本海默、乱世佳人、七宗罪、搏击俱乐部）
    for w in cn_in_before:
        if w not in search_queries:
            search_queries.append(w)
            
    # 优先级 2: 如果 after_year 里有明确中文名（如 Hope.2013.素媛，before无中文），非常关键
    for w in cn_in_after:
        if w not in search_queries:
            search_queries.append(w)
            
    # 优先级 3: before_year 中的英文名（如 John Wick Chapter 4, Oppenheimer, Gone with the Wind）
    for w in en_in_before:
        if w not in search_queries:
            search_queries.append(w)
            
    # 优先级 4: 整个 clean_before
    if clean_before and clean_before not in search_queries:
        search_queries.append(clean_before)
        
    # 主标题判定：优先用 before 中的中文名，次选 after 中的中文名，再选英文名
    if cn_in_before:
        primary_title = cn_in_before[0]
    elif cn_in_after:
        primary_title = cn_in_after[0]
    elif en_in_before:
        primary_title = en_in_before[0]
    else:
        primary_title = clean_before or base

    return {
        'raw_name': raw_name,
        'base_name': base,
        'primary_title': primary_title,
        'year': year,
        'clean_before': clean_before,
        'cn_candidates': cn_in_before + cn_in_after,
        'en_candidates': en_in_before,
        'search_queries': search_queries,
        'is_video_ext': is_video_ext,
        'ext': ext.lower() if is_video_ext else ""
    }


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
