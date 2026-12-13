"""Pure parsing, NFO extraction, episode/season, and collection normalization helpers."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

from media_asset import parse_ffprobe_fps as _parse_ffprobe_fps
from media_clients.tmdb import normalize_country_csv

logger = logging.getLogger("spatial_album.movies")

POSTER_NAMES = ("poster.jpg", "poster.jpeg", "poster.png", "folder.jpg", "cover.jpg")
FANART_NAMES = ("fanart.jpg", "fanart.jpeg", "fanart.png", "backdrop.jpg", "backdrop.png", "landscape.jpg", "landscape.png")
LANDSCAPE_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
SUBTITLE_CLEAN_EXTS = {".vtt", ".srt", ".ass", ".ssa", ".sub"}
IGNORED_DIRS = {
    "@eaDir", "#recycle", "$RECYCLE.BIN", ".Trash", "System Volume Information",
    "Scans", "CDs", "Fonts", "Subs", "Subtitles", "Artwork", "BDMV",
    # 正片之外的附属内容：花絮、样片、预告。留在片夹里是合理的，但绝不能变成一张影片卡片。
    "Extras", "Extra", "Featurettes", "Featurette", "Bonus", "Trailers", "Trailer",
    "Sample", "Samples", "Proof", "Screens", "Behind The Scenes",
}
IGNORED_DIRS_LOW = {d.lower() for d in IGNORED_DIRS}

_CN_NUM_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_EN_ORD_MAP = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8}

_SEASON_DIR_RE = re.compile(
    r"^(?:season[\s._-]*(\d+)|s(\d{1,2})|第\s*([一二三四五六七八九十\d]+)\s*季|"
    r"(specials?|sps?|ova|oad|extras?|bonus|menu|ncop|nced|pv|cm))$",
    re.I,
)
_NAMED_SEASON_RE = re.compile(
    r"(?:\bseason[\s._-]*(\d+)|\bs(\d{1,2})\b|\b(first|second|third|fourth|fifth|sixth)\s+season\b|"
    r"第\s*([一二三四五六七八九十\d]+)\s*季)",
    re.I,
)
_EP_CODE_RE = re.compile(
    r"(?:S(\d{1,2})[\s._-]*E(\d{1,3})|[\s._\-\[]E[Pp]?(\d{1,3})(?=[\s._\-\]]|$)|第\s*(\d{1,3})\s*[集话話])",
    re.I,
)
_CODEC_OR_RES_NUM_RE = re.compile(
    r"(?:(?:H\.?|x|DVH|AV|MPEG|VP)[\s._-]*26[456]|"
    r"(?:2160|1080|720|576|480)[pi]?|"
    r"\b(?:264|265|266|480|576|720|1080|2160)\b|"
    r"\b[57]\.[10]\b|\b(?:8|10|12)bit\b|\b(?:24|25|30|50|60|120)fps\b)",
    re.I,
)
_CONTAINER_DIR_NAMES = {
    "电影", "movies", "movie", "漫威", "marvel", "dc", "动画", "动画电影", "动漫",
    "合集", "系列", "4k", "hdr", "经典", "华语", "欧美", "日韩", "科幻", "动作",
    "喜剧", "剧情", "恐怖", "纪录片", "downloads", "download", "下载", "新片", "未整理", "其他",
}
_MULTI_DISC_RE = re.compile(
    r"(?:cd|disc|disk|part|pt)[\s._-]*\d+|[\s._-][上下中]$",
    re.I,
)

_FRANCHISE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("漫威系列", ("钢铁侠", "iron man", "复仇者联盟", "avengers", "美国队长", "captain america", "雷神", "thor",
                  "蜘蛛侠", "spider-man", "spiderman", "银河护卫队", "guardians of the galaxy", "奇异博士", "doctor strange",
                  "黑豹", "black panther", "蚁人", "ant-man", "惊奇队长", "captain marvel", "尚气", "永恒族",
                  "黑寡妇", "black widow", "毒液", "venom", "死侍", "deadpool", "x战警", "x-men", "金刚狼", "wolverine", "绿巨人")),
    ("DC系列", ("超人", "superman", "蝙蝠侠", "batman", "黑暗骑士", "dark knight", "神奇女侠", "wonder woman",
                "海王", "aquaman", "闪电侠", "正义联盟", "justice league", "自杀小队", "suicide squad", "小丑", "joker")),
    ("哈利波特系列", ("哈利·波特", "哈利波特", "harry potter", "神奇动物", "fantastic beasts")),
    ("星球大战系列", ("星球大战", "star wars")),
    ("007系列", ("007", "james bond")),
    ("碟中谍系列", ("碟中谍", "mission: impossible", "mission impossible")),
    ("速度与激情系列", ("速度与激情", "fast & furious", "fast and furious")),
    ("变形金刚系列", ("变形金刚", "transformers")),
    ("指环王系列", ("指环王", "魔戒", "霍比特人", "lord of the rings", "hobbit")),
    ("谍影重重系列", ("谍影重重", "bourne")),
    ("新海诚作品集", ("你的名字", "天气之子", "铃芽之旅", "秒速5厘米", "言叶之庭")),
    ("攻壳机动队系列", ("攻壳机动队", "ghost in the shell")),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def natural_key(s: str) -> list[Any]:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


def clean_dir_token(name: str) -> str:
    s = re.sub(r"[\[【][^\]】]*[\]】]", " ", str(name or ""))
    s = re.sub(r"[\W_]+", " ", s.lower()).strip()
    return s


def to_season_int(tok: str) -> int | None:
    t = str(tok or "").strip().lower()
    if not t:
        return None
    if t.isdigit():
        return int(t)
    if t in _CN_NUM_MAP:
        return _CN_NUM_MAP[t]
    if t in _EN_ORD_MAP:
        return _EN_ORD_MAP[t]
    return None


def parse_season_dir(name: str, parent_name: str = "") -> int | None:
    clean = str(name or "").strip()
    m = _SEASON_DIR_RE.match(clean)
    if m:
        if m.group(4):
            return 0
        return to_season_int(m.group(1) or m.group(2) or m.group(3) or "")
    if parent_name:
        p_tok = clean_dir_token(parent_name)
        c_tok = clean_dir_token(clean)
        if len(p_tok) >= 3 and p_tok in c_tok:
            nm = _NAMED_SEASON_RE.search(clean)
            if nm:
                return to_season_int(nm.group(1) or nm.group(2) or nm.group(3) or nm.group(4) or "")
    return None


def parse_episode_info(
    filename: str,
    default_season: int | None = None,
    *,
    allow_bare: bool = True,
) -> tuple[int, int | None]:
    stem = Path(filename).stem
    m = _EP_CODE_RE.search(stem)
    if m:
        s = int(m.group(1)) if m.group(1) else (default_season if default_season is not None else 1)
        ep = int(m.group(2) or m.group(3) or m.group(4))
        return s, ep
    if allow_bare:
        cleaned = _CODEC_OR_RES_NUM_RE.sub(" ", stem)
        bare = re.search(r"(?:^|[\s._\-\[\(])(\d{1,3})(?:v\d)?(?:[\s._\-\]\)]|$)", cleaned)
        if bare:
            num = int(bare.group(1))
            if 1 <= num <= 999 and not (1900 <= num <= 2099):
                return (default_season if default_season is not None else 1), num
    return (default_season if default_season is not None else 1), None


def find_season_poster(show_dir: Path, season_dir: Path | None, season_num: int, fallback_poster: str) -> str:
    if season_dir and season_dir.is_dir():
        for cname in POSTER_NAMES:
            p = season_dir / cname
            if p.is_file():
                return str(p)
    cands = (
        [show_dir / "season-specials-poster.jpg", show_dir / "season00-poster.jpg"]
        if season_num == 0
        else [show_dir / f"season{season_num:02d}-poster.jpg", show_dir / f"season{season_num}-poster.jpg"]
    )
    for p in cands:
        if p.is_file():
            return str(p)
    return fallback_poster


def parse_nfo(nfo_path: Path) -> dict[str, Any]:
    """Parse standard Kodi/Emby/fnOS movie.nfo XML safely."""
    try:
        tree = ET.parse(nfo_path)
        root = tree.getroot()
    except Exception as exc:
        logger.warning("Failed parsing NFO %s: %s", nfo_path, exc)
        return {}

    def txt(tag: str) -> str:
        el = root.find(tag)
        return el.text.strip() if el is not None and el.text else ""

    genres = [el.text.strip() for el in root.findall("genre") if el.text and el.text.strip()]
    countries = [el.text.strip() for el in root.findall("country") if el.text and el.text.strip()]
    directors = [el.text.strip() for el in root.findall("director") if el.text and el.text.strip()]
    actors = []
    for act in root.findall("actor"):
        name_el = act.find("name")
        if name_el is not None and name_el.text and name_el.text.strip():
            actors.append(name_el.text.strip())
        if len(actors) >= 12:
            break

    rating_val = 0.0
    try:
        r_str = txt("rating") or txt("userrating")
        if r_str:
            rating_val = round(float(r_str), 1)
    except ValueError:
        pass

    runtime_min = 0
    try:
        rt_str = txt("runtime")
        if rt_str:
            runtime_min = int(float(rt_str))
    except ValueError:
        pass

    year_str = txt("year")
    if not year_str and txt("premiered"):
        year_str = txt("premiered")[:4]

    set_el = root.find("set")
    collection_name = ""
    if set_el is not None:
        name_el = set_el.find("name")
        if name_el is not None and name_el.text and name_el.text.strip():
            collection_name = name_el.text.strip()
        elif set_el.text and set_el.text.strip():
            collection_name = set_el.text.strip()

    imdb_id = txt("imdbid")
    tmdb_id = txt("tmdbid")
    if not imdb_id:
        raw_id = txt("id")
        if raw_id.lower().startswith("tt"):
            imdb_id = raw_id
    for uid in root.findall("uniqueid"):
        utype = str(uid.attrib.get("type") or "").strip().lower()
        uval = (uid.text or "").strip()
        if not uval:
            continue
        if utype == "imdb" and not imdb_id:
            imdb_id = uval
        elif utype == "tmdb" and not tmdb_id:
            tmdb_id = uval

    return {
        "title": txt("title"),
        "original_title": txt("originaltitle"),
        "year": year_str,
        "rating": rating_val,
        "runtime_min": runtime_min,
        "plot": txt("plot") or txt("outline"),
        "genres": genres,
        "country": normalize_country_csv(", ".join(countries)),
        "collection_name": collection_name,
        "director": ", ".join(directors),
        "actors": actors,
        "imdb_id": imdb_id,
        "tmdb_id": tmdb_id,
    }


def normalize_collection_name(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    return re.sub(r"[（(]\s*系列\s*[)）]$", "系列", s)


def extract_sequel_base(title: str) -> str:
    """Extract base series stem for sequel clustering."""
    t = str(title or "").strip()
    if not t:
        return ""
    t = re.sub(r"\(\d{4}\)$", "", t).strip()
    t = re.sub(r"^(?:电影|剧场版)\s+", "", t).strip()
    t = re.sub(
        r"\s*(?:第\s*[一二三四五六七八九十\d]+\s*[季部辑]|Season\s*\d+|S0?\d+|(?:First|Second|Third|Fourth)\s+Season|剧场版|OVA|OAD)$",
        "",
        t,
        flags=re.I,
    ).strip(" -_.")
    m_colon = re.match(r"^([^\d:：]{2,}?)\s*(?:\d{1,2}|[IVX]{1,4}|[上中下])?\s*[:：]\s*.+$", t)
    if m_colon:
        base = re.sub(r"\s*(?:\d{1,2}|[IVX]{1,4}|第[一二三四五六七八九十\d]+[部辑集季])$", "", m_colon.group(1)).strip(" -_.")
        if len(base) >= 2 and not re.fullmatch(r"[A-Z]{2,4}", base):
            return base
    stripped = re.sub(r"\s*(?:[IVX]{2,4}|(?<!\d)\d{1,2}|第[一二三四五六七八九十\d]+[部季])$", "", t).strip(" -_.")
    if len(stripped) < 2 or re.fullmatch(r"[A-Z]{2,4}", stripped):
        return ""
    return stripped


def compute_movie_collections(title: str, original_title: str, explicit_col: str, category: str = "") -> list[str]:
    if str(category or "").lower() == "jav":
        return []
    out: list[str] = []
    norm_exp = normalize_collection_name(explicit_col)
    if norm_exp:
        out.append(norm_exp)
    hay = f"{title} {original_title}".lower()
    for fname, keywords in _FRANCHISE_RULES:
        if any(kw in hay for kw in keywords) and fname not in out:
            out.append(fname)
    return out


def find_sidecar(folder: Path, video_stem: str, candidates: tuple[str, ...], suffix_tag: str) -> str:
    """Find sidecar image file matching stem or standard names inside `folder`."""
    for stem_try in (f"{video_stem}-{suffix_tag}.jpg", f"{video_stem}-{suffix_tag}.png", f"{video_stem}.jpg"):
        p = folder / stem_try
        if p.is_file():
            return str(p)
    for cname in candidates:
        p = folder / cname
        if p.is_file():
            return str(p)
    return ""


def parse_iso_ts(val: Any) -> float:
    s = str(val or "").strip()
    if not s:
        return 0.0
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def parse_speed_kbps(task: dict[str, Any]) -> float:
    """Normalize aria2/qb speed dict fields (`download_speed` or `speed_str`) into KB/s."""
    raw_bps = task.get("download_speed")
    if isinstance(raw_bps, (int, float)) and raw_bps >= 0:
        return round(float(raw_bps) / 1024.0, 2)
    s = str(task.get("speed_str") or "").strip().upper()
    m = re.search(r"([\d.]+)\s*(GB|MB|KB|B)\s*/?\s*S", s)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2)
    if unit == "GB":
        return round(val * 1024.0 * 1024.0, 2)
    if unit == "MB":
        return round(val * 1024.0, 2)
    if unit == "KB":
        return round(val, 2)
    return round(val / 1024.0, 2)


def parse_ffprobe_fps(rate_str: str) -> float | None:
    return _parse_ffprobe_fps(rate_str)


# Backwards-compatible underscore aliases used by movies.py facade and tests
_utc_now = utc_now
_natural_key = natural_key
_clean_dir_token = clean_dir_token
_to_season_int = to_season_int
_parse_season_dir = parse_season_dir
_parse_episode_info = parse_episode_info
_find_season_poster = find_season_poster
_parse_nfo = parse_nfo
_normalize_collection_name = normalize_collection_name
_extract_sequel_base = extract_sequel_base
_compute_movie_collections = compute_movie_collections
_find_sidecar = find_sidecar
_parse_iso_ts = parse_iso_ts
_parse_speed_kbps = parse_speed_kbps
_IGNORED_DIRS_LOW = IGNORED_DIRS_LOW
