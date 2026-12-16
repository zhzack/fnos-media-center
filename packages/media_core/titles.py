"""Release title noise cleanup and movie filename parsing (pure stdlib)."""

from __future__ import annotations

import os
import re
from typing import Any

from media_core.codes import JAV_CODE_RE, parse_jav_code

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".ts", ".wmv", ".iso", ".flv", ".rmvb"}
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx"}
JUNK_EXTENSIONS = {".torrent", ".url", ".nfo_bak", ".bt.xltd", ".td", ".cfg"}

NOISE_RE = re.compile(
    r"\b(?:2160p|1080[pi]|720p|576p|480p|4k|8k|uhd|3d|hsbs|hou|sbs|web[-_. ]?dl|webdl|webrip|bluray|bdrip|bdremux|remux|hdr10\+?|"
    r"hdr10|hdr|hlg|dovi|dvh|dv|dolby|atmos|ddp?[57](?:[. ]?1)?|dts[-_. ]?hd|ma|aac|flac|av1|vp9|"
    r"h[. ]?26[456]|x26[456]|hevc|avc|10bit|8bit|ma10p|sdr|"
    r"nf|amzn|dsnp|hmax|atvp|flux|psychd|vcb[-_. ]?studio|varyg|yts|rarbg|chd|wiki|hdc|dual|multi|"
    r"proper|repack|extended|uncut|unrated|directors?[-_. ]?cut|imax)\b",
    re.IGNORECASE,
)

SEASON_RE = re.compile(
    r"\bS\d{1,2}(?:NF|E\d{1,3})?\b|\bE\d{1,3}\b|\bSeason\s*\d+\b|第[一二三四五六七八九十\d]+季",
    re.IGNORECASE,
)

CLEAN_PATTERNS = [
    r"\b1080[pPiI]\b", r"\b2160[pP]\b", r"\b4[kK]\b", r"\b720[pP]\b", r"\b576[pP]\b", r"\b480[pP]\b",
    r"\b[bB][dD][rR]ip\b", r"\b[bB]lu[rR]ay\b", r"\b[wW][eE][bB]-[dD][lL]\b", r"\b[wW][eE][bB][rR]ip\b",
    r"\bREMUX\b", r"\bHDTV\b", r"\bHR-HDTV\b", r"\bPROPER\b", r"\bIMAX\b",
    r"\bDoVi\b", r"\bDVH\b", r"\bHDR10\+?\b", r"\bHDR\b", r"\bHLG\b", r"\bDV\b", r"\b10bit\b", r"\b8bit\b",
    r"\bHEVC\b", r"\bx26[456]\b", r"\bH[\s.]?26[456]\b", r"\bAVC\b", r"\bAV1\b", r"\bXVID\b",
    r"(?:^|[\s._-])(?:DVH|H|x)[\s._-]*26[456]\b",
    r"\bAAC(?:\d\.\d)?\b", r"\bDTS(?:-HD)?(?:\s*MA(?:\d\.\d)?)?\b", r"\bTrueHD(?:\s*\d\.\d)?\b",
    r"\bAtmos\b", r"\bFLAC(?:x\d)?\b", r"\bAC3\b", r"\bDDP(?:\s*\d\.\d)?\b", r"\bMP3\b",
    r"\b2Audio\b", r"\b4Audio\b", r"\b[Hh][Dd]\b", r"\b[Ff][Hh][Dd]\b", r"\b[Uu][Hh][Dd]\b",
    r"\bYYeTs[_\.]?\b", r"\bRARBG\b", r"\bVXT\b", r"\bMgB\b", r"\bBiTOR\b", r"\bFLUX\b",
    r"\bDreamHD\b", r"\bMiniHD\b", r"\bCnSCG\b", r"\bBTSJ5\b", r"\bAWKN\b", r"\bUUMp4\b",
    r"\bMOMOWEB\b", r"\bGrym\b", r"\bSLOT(?:\[rarbg\])?\b", r"\bDBD-Raws\b", r"\bLoliHouse\b",
    r"\bVCB-Studio\b", r"\bQuickIO\b", r"\bJadoo\b", r"\bWaLMaRT\b", r"\bFLHD\b", r"\bHDS\b",
    r"\bCTRLHD\b", r"\bCMCT\b", r"\bDYGC\b", r"\bMp4Ba\b", r"\bNukeHD\b", r"\bSADPANDA\b",
    r"\bSilence\b", r"\bBONE\b", r"\bFRDS\b", r"\bWiKi\b", r"\bCHD\b", r"\bHDC\b", r"\bTTG\b",
    r"\bADE\b", r"\bbeAst\b", r"\bGeek\b", r"\bZero\b", r"\b99Mp4\b",
    r"阳光电影", r"梦幻天堂", r"龙网", r"猪猪乐园", r"ヅ零落の叮ゞ", r"★.*?★",
    r"特效中英双字", r"中英双字", r"中英字幕", r"中文字幕", r"双语字幕", r"双语双字",
    r"国英双语", r"国粤英3语双字", r"国粤英3语", r"国英双字", r"国语双字", r"国语中字",
    r"国英粤台四语", r"国英粤三语", r"国粤双语", r"国台双语", r"国英", r"国粤", r"四语", r"三语", r"双语",
    r"韩语中字", r"韩语双字", r"简繁字幕", r"中英外挂", r"简繁外挂", r"简繁日双语外挂",
    r"英语双字", r"英语中字", r"意大利语中字", r"HD日语中字", r"日语中字",
    r"简体内嵌", r"繁体内嵌", r"内嵌中字", r"精校字幕", r"蓝光", r"高清", r"全高清", r"超清",
    r"导演剪辑加长版", r"导演剪辑版", r"加长版", r"未删减版", r"收藏版",
    r"Director\'?s\.?Cut", r"EXTENDED", r"UNRATED", r"REMASTERED",
    r"60帧率", r"1024X\d+", r"1280X\d+", r"1920X\d+", r"\d+\.\d+GB",
    r"FINNISH", r"ENSUBBEDWEB", r"Mandarin", r"Cantonese", r"CHS-ENG",
    r"CHS", r"ENG", r"CHT", r"AMZN", r"WEB", r"NF", r"Bilibili", r"iTunes",
]

COMPILED_CLEAN_PATTERNS = [re.compile(p, re.IGNORECASE) for p in CLEAN_PATTERNS]

_IGNORE_CN_WORDS = {
    "国英双语", "中英双字", "中英字幕", "中文字幕", "双语双字", "双语字幕",
    "韩语中字", "国语中字", "高清", "蓝光", "双字", "中字", "外挂", "字幕", "内嵌",
    "特效中英双字", "简繁字幕", "简繁外挂", "英语双字", "英语中字", "导演剪辑版",
    "国英", "国粤", "四语", "三语", "双语", "国配", "粤英", "台配",
}


_AD_PREFIX_DOMAIN_RE = re.compile(
    r"^(?:www\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+){1,3}\s*@\s*",
    re.IGNORECASE,
)
_AD_PREFIX_BRACKET_RE = re.compile(
    r"^(?:\[[^\]]*(?:\.[A-Za-z]{2,6}|@\w+|4k\d+|hd\d+|98t|thzu|sis\d+|1024)[^\]]*\]"
    r"|【[^】]*(?:\.[A-Za-z]{2,6}|@\w+|4k\d+|hd\d+|98t|thzu|sis\d+|1024)[^】]*】)\s*[-_.@]?\s*",
    re.IGNORECASE,
)
_AD_PREFIX_SITE_SEP_RE = re.compile(
    r"^(?:www\.[A-Za-z0-9-]+\.[A-Za-z]{2,6}|[A-Za-z0-9-]+\.(?:com|net|org|cc|cn|tv|me|io|vip|xyz|top|info|club))\s*[-_＠@]\s*",
    re.IGNORECASE,
)
_PROMO_BRACKET_DOMAIN_RE = re.compile(
    r"(?:\[[^\]]*(?:www\.|\.(?:com|net|org|cc|cn|tv|me|io|vip|xyz|top|info|club))[^\]]*\]"
    r"|【[^】]*(?:www\.|\.(?:com|net|org|cc|cn|tv|me|io|vip|xyz|top|info|club))[^】]*】)",
    re.IGNORECASE,
)

# 广告/引流文件名特征（BT 搬运站与 JAV 发布包常见）；仅含纯引流词，避免误伤带站点前缀的正片
PROMO_AD_KEYWORDS: tuple[str, ...] = (
    "直播", "平台推荐", "地址获取", "地址收藏", "最新地址", "最新位址", "社區最新情報",
    "社区最新情报", "游戏大全", "色中色", "sexinsex", "996gg", "收藏不迷路",
    "免费观看", "扫码", "加微信", "福利视频",
    "更多无水印", "无水印蓝光", "无水印高清", "蓝光原盘请访问", "请访问 www.",
    "请访问www.", "关注公众号", "微信公众号", "宣传视频", "广告片",
)


def is_promo_ad_filename(filename: str, *, keywords: tuple[str, ...] = PROMO_AD_KEYWORDS) -> bool:
    """Return True if a filename is clearly a BT/pirate-site promo stub or AppleDouble junk."""
    name = os.path.basename(str(filename or "").strip())
    if not name:
        return False
    if name.startswith("._"):
        return True
    low = name.lower()
    if any(kw.lower() in low for kw in keywords):
        return True
    stem, _ = os.path.splitext(name)
    # Filenames composed *entirely* of domain-bearing brackets like `【... www.example.com】`
    if _PROMO_BRACKET_DOMAIN_RE.search(stem):
        remainder = _PROMO_BRACKET_DOMAIN_RE.sub("", stem).strip(" ._-!~")
        if not remainder:
            return True
    return False


def strip_ad_prefix(raw: str) -> str:
    """Remove leading site/domain advertisement tags like `4k688.com@` or `[thzu.cc]`."""
    text = str(raw or "").strip()
    for _ in range(3):
        updated = _AD_PREFIX_DOMAIN_RE.sub("", text)
        updated = _AD_PREFIX_BRACKET_RE.sub("", updated)
        updated = _AD_PREFIX_SITE_SEP_RE.sub("", updated)
        updated = updated.strip(" _-") if updated != text else updated
        if updated == text:
            break
        text = updated
    return text or str(raw or "").strip()


def suggest_clean_video_filename(filename: str) -> str:
    """Return a clean video/subtitle filename with site-ad prefixes removed cleanly."""
    base, ext = os.path.splitext(str(filename or "").strip())
    if not base:
        return filename
    cleaned_stem = strip_ad_prefix(base)
    parsed = parse_jav_code(cleaned_stem)
    if parsed and cleaned_stem != base:
        _, code = parsed
        # If cleaning left extra non-code ad chatter around the JAV code, preserve clean code + suffix
        idx = cleaned_stem.upper().find(code.upper())
        if idx >= 0:
            tail = cleaned_stem[idx + len(code) :].strip(" ._-")
            # Keep meaningful subtitle/part suffixes like ch, C, UC, CD1, -1, 4K
            if tail and re.fullmatch(r"(?:ch|c|u|uc|cd\d+|pt\d+|\d+)", tail, re.IGNORECASE):
                suffix = f"-{tail}" if tail.upper() in {"C", "U", "UC"} or tail.upper().startswith(("CD", "PT")) else tail
                return f"{code}{suffix}{ext}"
            if not tail:
                return f"{code}{ext}"
    return f"{cleaned_stem}{ext}"


def is_mac_junk(filename: str) -> bool:
    """Return True for macOS AppleDouble (`._*`) or `.DS_Store` junk files."""
    base = os.path.basename(filename)
    return base.startswith("._") or base == ".DS_Store"


def clean_release_title(raw: str) -> tuple[str, str, str]:
    """Strip release tags and extract `(clean_title, year, inferred_kind)`."""
    text = strip_ad_prefix(raw.strip())
    stem_part, ext_part = os.path.splitext(text)
    if ext_part.lower() in VIDEO_EXTENSIONS and stem_part.strip():
        text = stem_part.strip()
    inferred_kind = ""
    if parse_jav_code(text):
        inferred_kind = "jav"
    if SEASON_RE.search(text):
        inferred_kind = inferred_kind or "tv"

    # Extract year BEFORE stripping bracketed tokens like `[2024]` or `(2022)` or glued `1983DTS`
    year_found = ""
    raw_sp = re.sub(r"[._\[\]【】()（）]+", " ", text)
    raw_sp = re.sub(r"\b(19[4-9]\d|20[0-2]\d)(?=[A-Za-z])", r"\1 ", raw_sp)
    ym = re.findall(r"\b(19[4-9]\d|20[0-2]\d)\b", raw_sp)
    if ym:
        year_found = ym[-1]

    cleaned = re.sub(r"[\[【][^\]】]*[\]】]", " ", text)
    cleaned = re.sub(r"\((?!\d{4}\))[^)]*\)", " ", cleaned)
    cleaned = re.sub(r"\b(19[4-9]\d|20[0-2]\d)(?=[A-Za-z])", r"\1 ", cleaned)
    cleaned = re.sub(r"[._]+", " ", cleaned)

    # Handle all-bracketed fansub folder names like `[POPGO][Hagaren_FA][BDRip]` or `[KTXP][SLOW LOOP][01-12][1080p]`
    if not cleaned.strip():
        brackets = re.findall(r"[\[【]([^\]】]+)[\]】]", text)
        tech_or_group_re = re.compile(
            r"^(?:\d{1,3}(?:\s*-\s*\d{1,3})?|\d{3,4}[pi]|4k|bdrip|webrip|web-dl|hevc|avc|x26[45]|10bit|"
            r"gb|big5|chs|cht|jp|jpsc|jptc|sub|ass|flac|aac|mp4|mkv|fin|complete|popgo|ktxp|vcb-studio|"
            r"nekomoe\s*kissaten|lolihouse|sakurato|dbd-raws|dmhy|ank-raws|airota|sweetSub)$",
            re.I,
        )
        for seg in brackets[1:] if len(brackets) > 1 else brackets:
            s_clean = re.sub(r"[._]+", " ", seg).strip()
            if s_clean and len(s_clean) >= 2 and not tech_or_group_re.match(s_clean):
                cleaned = s_clean
                break

    cut_m = re.search(
        r"(?:^|[\s._])(?:S\d{1,2}(?:NF|E\d{1,3})?|Season\s*\d+|第\s*[一二三四五六七八九十\d]+\s*季|"
        r"2160p|1080[pi]|720p|480p|4K|UHD|WEB[-_. ]?DL|WEBRip|BluRay|BDRip|REMUX|HDR10?\+?|DoVi|DVH|"
        r"x26[456]|H[\s.]?26[456]|HEVC|AVC|AV1|10bit|AAC|DTS|TrueHD|Atmos|DDP|CHS|CHT|Complete|全集)(?:$|[\s._-])",
        cleaned,
        re.I,
    )
    if cut_m and cut_m.start() > 2:
        cleaned = cleaned[: cut_m.start()]
    # Strip trailing codec number left right after year/release tags (e.g. "2023 MA 265")
    if year_found:
        cleaned = re.sub(rf"\b{year_found}\b(?:\s+(?:MA|DV|DVH|HDR|SDR|H|x|264|265|266|10bit|8bit|4K|UHD))+\b", " ", cleaned, flags=re.I)
    cleaned = SEASON_RE.sub(" ", cleaned)
    cleaned = NOISE_RE.sub(" ", cleaned)
    for pat in COMPILED_CLEAN_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    if year_found:
        cleaned = re.sub(rf"\b{year_found}\b", " ", cleaned)
    cleaned = re.sub(r"\s*-\s*[A-Za-z0-9]*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    return (cleaned or text, year_found, inferred_kind)


def split_query_variants(clean_q: str, raw_q: str) -> list[str]:
    """Generate clean search variants, prioritizing CJK-only & English-only slices over noisy raw text."""
    variants: list[str] = []
    cq = clean_q.strip()
    if cq:
        variants.append(cq)
    cjk = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]+", cq)
    ascii_words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'&: -]*", cq)
    cjk_str = " ".join(cjk).strip()
    ascii_str = " ".join(w.strip() for w in ascii_words if len(w.strip()) >= 2).strip()
    for extra in (cjk_str, ascii_str):
        if extra and len(extra) >= 2 and extra not in variants:
            variants.append(extra)
    rq = raw_q.strip()
    if not variants and rq:
        variants.append(rq)
    return variants[:4]


def clean_title_noise(text: str) -> str:
    """Remove release group/codec/subtitle noise tokens and punctuation from a filename."""
    cleaned = strip_ad_prefix(text)
    cleaned = re.sub(r"^(?:\[.*?\]|【.*?】)", " ", cleaned)
    for pat in COMPILED_CLEAN_PATTERNS:
        cleaned = pat.sub(" ", cleaned)
    cleaned = re.sub(r"[\._\-\(\)\[\]【】★☆]+", " ", cleaned)
    return " ".join(cleaned.split()).strip()


def parse_movie_filename(raw_name: str) -> dict[str, Any]:
    """Parse movie filename/folder into structured title, year, and prioritized search queries."""
    name, ext = os.path.splitext(raw_name)
    is_video_ext = ext.lower() in VIDEO_EXTENSIONS
    base = name if is_video_ext else raw_name

    year_match = re.search(r"(?:^|[\._\s\-\(\[])((?:19|20)\d{2})(?:[\._\s\-\)\]]|$)", base)
    year = year_match.group(1) if year_match else None

    if year_match:
        before_year = base[: year_match.start()]
        after_year = base[year_match.end() :]
    else:
        before_year = base
        after_year = ""

    clean_before = clean_title_noise(before_year)
    cn_in_before = re.findall(r"(?=.*[\u4e00-\u9fa5])[\u4e00-\u9fa50-9：·！]{2,}", clean_before)

    en_in_before = re.findall(r"[A-Za-z0-9\s]{2,}", re.sub(r"[\u4e00-\u9fa5]+", " ", clean_before))
    en_in_before = [" ".join(e.split()) for e in en_in_before if len(e.strip()) >= 2]

    clean_after = clean_title_noise(after_year)
    cn_in_after = re.findall(r"(?=.*[\u4e00-\u9fa5])[\u4e00-\u9fa50-9：·！]{2,}", clean_after)

    cn_in_before = [w.strip() for w in cn_in_before if w.strip() not in _IGNORE_CN_WORDS]
    cn_in_after = [w.strip() for w in cn_in_after if w.strip() not in _IGNORE_CN_WORDS]

    search_queries: list[str] = []
    for w in (*cn_in_before, *cn_in_after, *en_in_before):
        if w not in search_queries:
            search_queries.append(w)
    if clean_before and clean_before not in search_queries:
        search_queries.append(clean_before)

    if cn_in_before:
        primary_title = cn_in_before[0]
    elif cn_in_after:
        primary_title = cn_in_after[0]
    elif en_in_before:
        primary_title = en_in_before[0]
    else:
        primary_title = clean_before or base

    return {
        "raw_name": raw_name,
        "base_name": base,
        "primary_title": primary_title,
        "year": year,
        "clean_before": clean_before,
        "cn_candidates": cn_in_before + cn_in_after,
        "en_candidates": en_in_before,
        "search_queries": search_queries,
        "is_video_ext": is_video_ext,
        "ext": ext.lower() if is_video_ext else "",
    }
