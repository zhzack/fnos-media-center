"""Movie wall, NFO metadata parser, and watch history store for unified Feiniu Media Center."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from urllib.parse import quote
import uuid
from typing import Any
import xml.etree.ElementTree as ET

from media_clients.tmdb import normalize_country_csv
from media_core.codes import parse_jav_code
from media_core.titles import strip_ad_prefix, suggest_clean_video_filename
from spatial_album import migrations
from spatial_album.thumbs import BROWSER_INCOMPATIBLE_AUDIO_CODECS, VIDEO_EXTS

logger = logging.getLogger("spatial_album.movies")

POSTER_NAMES = ("poster.jpg", "poster.jpeg", "poster.png", "folder.jpg", "cover.jpg")
FANART_NAMES = ("fanart.jpg", "fanart.jpeg", "fanart.png", "backdrop.jpg", "backdrop.png", "landscape.jpg", "landscape.png")
LANDSCAPE_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
SUBTITLE_CLEAN_EXTS = {".vtt", ".srt", ".ass", ".ssa", ".sub"}
IGNORED_DIRS = {
    "@eaDir", "#recycle", "$RECYCLE.BIN", ".Trash", "System Volume Information",
    "Scans", "CDs", "Fonts", "Subs", "Subtitles", "Artwork", "BDMV",
}
_IGNORED_DIRS_LOW = {d.lower() for d in IGNORED_DIRS}

_CN_NUM_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_EN_ORD_MAP = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _natural_key(s: str) -> list[Any]:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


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


def _clean_dir_token(name: str) -> str:
    s = re.sub(r"[\[【][^\]】]*[\]】]", " ", str(name or ""))
    s = re.sub(r"[\W_]+", " ", s.lower()).strip()
    return s


def _to_season_int(tok: str) -> int | None:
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


def _parse_season_dir(name: str, parent_name: str = "") -> int | None:
    clean = str(name or "").strip()
    m = _SEASON_DIR_RE.match(clean)
    if m:
        if m.group(4):
            return 0
        return _to_season_int(m.group(1) or m.group(2) or m.group(3) or "")
    if parent_name:
        p_tok = _clean_dir_token(parent_name)
        c_tok = _clean_dir_token(clean)
        if len(p_tok) >= 3 and p_tok in c_tok:
            nm = _NAMED_SEASON_RE.search(clean)
            if nm:
                return _to_season_int(nm.group(1) or nm.group(2) or nm.group(3) or nm.group(4) or "")
    return None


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


def _parse_episode_info(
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
    # Check bare trailing/standalone episode number like "03" or "[03]" only when allowed (multi-ep/TV/anime),
    # stripping video codec/resolution tokens like `DVH 265`, `H.264`, `1080p` first so they never become "第 265 集".
    if allow_bare:
        cleaned = _CODEC_OR_RES_NUM_RE.sub(" ", stem)
        bare = re.search(r"(?:^|[\s._\-\[\(])(\d{1,3})(?:v\d)?(?:[\s._\-\]\)]|$)", cleaned)
        if bare:
            num = int(bare.group(1))
            if 1 <= num <= 999 and not (1900 <= num <= 2099):
                return (default_season if default_season is not None else 1), num
    return (default_season if default_season is not None else 1), None


def _find_season_poster(show_dir: Path, season_dir: Path | None, season_num: int, fallback_poster: str) -> str:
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


def _parse_nfo(nfo_path: Path) -> dict[str, Any]:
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


def _normalize_collection_name(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    return re.sub(r"[（(]\s*系列\s*[)）]$", "系列", s)


def _extract_sequel_base(title: str) -> str:
    """Extract base series stem for sequel clustering (e.g. `钢铁侠3` / `碟中谍5：神秘国度` / `向山进发 第二季`)."""
    t = str(title or "").strip()
    if not t:
        return ""
    t = re.sub(r"\(\d{4}\)$", "", t).strip()
    t = re.sub(r"^(?:电影|剧场版)\s+", "", t).strip()
    # Strip trailing season / movie / OVA tags first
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
    # Reject short all-caps acronyms like `SPSC` from false sequel clustering
    if len(stripped) < 2 or re.fullmatch(r"[A-Z]{2,4}", stripped):
        return ""
    return stripped


def _compute_movie_collections(title: str, original_title: str, explicit_col: str, category: str = "") -> list[str]:
    if str(category or "").lower() == "jav":
        return []
    out: list[str] = []
    norm_exp = _normalize_collection_name(explicit_col)
    if norm_exp:
        out.append(norm_exp)
    hay = f"{title} {original_title}".lower()
    for fname, keywords in _FRANCHISE_RULES:
        if any(kw in hay for kw in keywords) and fname not in out:
            out.append(fname)
    return out


def _find_sidecar(folder: Path, video_stem: str, candidates: tuple[str, ...], suffix_tag: str) -> str:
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


class MovieStore:
    """Manage dedicated movie/TV libraries, scraped NFO metadata, posters, and watch history."""

    def __init__(self, db_path: Path, thumbs_dir: Path) -> None:
        self.db_path = db_path
        self.thumbs_dir = thumbs_dir / "movies"
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        # Dedicated persistent asset cache folder (posters/fanarts/seasons/actors) & safe video replacement backups
        self.media_cache_dir = self.db_path.parent / "media_cache"
        self.media_cache_dir.mkdir(parents=True, exist_ok=True)
        self.replaced_backup_dir = self.db_path.parent / "replaced_backup"
        self.replaced_backup_dir.mkdir(parents=True, exist_ok=True)
        self.actors_dir = self.media_cache_dir / "actors"
        self.actors_dir.mkdir(parents=True, exist_ok=True)
        self.legacy_actors_dir = self.thumbs_dir / "actors"
        self.actors_cache_file = self.thumbs_dir / "actors_cache.json"
        self.ignored_paths_file = self.db_path.parent / "ignored_movie_paths.json"
        self.search_history_file = self.db_path.parent / "movie_search_history.json"
        self.downloads_file = self.db_path.parent / "movie_downloads.json"
        self.watchlist_file = self.db_path.parent / "movie_watchlist.json"
        self.episode_progress_file = self.db_path.parent / "movie_episode_progress.json"
        self.movie_merges_file = self.db_path.parent / "movie_merges.json"
        self.episode_meta_cache_file = self.thumbs_dir / "episode_meta_cache.json"
        self._lock = threading.RLock()
        self._mediainfo_cache: dict[tuple[str, int, int], dict[str, Any]] = {}
        self._init_schema()

    @staticmethod
    def _norm_path_key(path_str: str) -> str:
        norm = os.path.normpath(str(path_str or "").strip())
        return norm.lower() if os.name == "nt" else norm

    def _load_ignored_paths(self) -> set[str]:
        if not self.ignored_paths_file.is_file():
            return set()
        try:
            raw = json.loads(self.ignored_paths_file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return {self._norm_path_key(x) for x in raw if str(x or "").strip()}
        except Exception:
            pass
        return set()

    def _save_ignored_paths_list(self, entries: list[str]) -> None:
        tmp = self.ignored_paths_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.ignored_paths_file)

    def _add_ignored_path(self, folder_path: str) -> None:
        if not folder_path:
            return
        with self._lock:
            existing: list[str] = []
            if self.ignored_paths_file.is_file():
                try:
                    raw = json.loads(self.ignored_paths_file.read_text(encoding="utf-8"))
                    if isinstance(raw, list):
                        existing = [str(x) for x in raw if str(x or "").strip()]
                except Exception:
                    existing = []
            keys = {self._norm_path_key(x) for x in existing}
            k = self._norm_path_key(folder_path)
            if k not in keys:
                existing.append(os.path.normpath(folder_path))
                self._save_ignored_paths_list(existing)

    def list_ignored_paths(self) -> list[str]:
        with self._lock:
            if not self.ignored_paths_file.is_file():
                return []
            try:
                raw = json.loads(self.ignored_paths_file.read_text(encoding="utf-8"))
                return [str(x) for x in raw if str(x or "").strip()] if isinstance(raw, list) else []
            except Exception:
                return []

    def unignore_path(self, folder_path: str) -> bool:
        target_key = self._norm_path_key(folder_path)
        with self._lock:
            cur = self.list_ignored_paths()
            kept = [x for x in cur if self._norm_path_key(x) != target_key]
            if len(kept) == len(cur):
                return False
            self._save_ignored_paths_list(kept)
            return True

    def clear_ignored_paths(self) -> int:
        with self._lock:
            cur = self.list_ignored_paths()
            if cur:
                self._save_ignored_paths_list([])
            return len(cur)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            migrations.apply(conn, "movies")
            # Auto-seed known movie/anime/download folders if movie_libraries is empty
            cnt = conn.execute("SELECT COUNT(*) FROM movie_libraries").fetchone()[0]
            if cnt == 0:
                defaults = [
                    ("mov_anime", "动漫番剧", "/vol00/WDC WD5000AAKX-603CA0", "anime"),
                    ("mov_cinema", "电影库", "/vol00/ST1000NM0033-9ZM173", "movie"),
                    ("mov_collection", "影视收藏 (Hitachi)", "/vol00/Hitachi HDS721050CLA362", "jav"),
                    ("mov_dl", "Media Hub 下载目录", "/vol1/1000/tools/media-organizer/downloads", "downloads"),
                ]
                now = _utc_now()
                for lid, lbl, rpath, cat in defaults:
                    if Path(rpath).is_dir():
                        conn.execute(
                            "INSERT OR IGNORE INTO movie_libraries (library_id, label, root_path, category, created_at) VALUES (?, ?, ?, ?, ?)",
                            (lid, lbl, rpath, cat, now),
                        )
            conn.execute("UPDATE movie_libraries SET category = 'jav' WHERE library_id = 'mov_collection' AND category = 'movie'")

    def list_library_roots(self) -> list[str]:
        """影视库根目录（已 resolve）。相册扫描据此跳过影视目录，避免两域互相踩。

        相册域不再直接 `SELECT ... FROM movie_libraries`——表是影视域的私有资产，
        跨域要数据就调这个方法。
        """
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT root_path FROM movie_libraries").fetchall()
        return [str(Path(r["root_path"]).resolve()) for r in rows]

    def list_libraries(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        where_sql = "WHERE LOWER(ml.category) != 'jav'" if exclude_jav else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT ml.*, (SELECT COUNT(*) FROM movies m WHERE m.library_id = ml.library_id) AS movie_count
                FROM movie_libraries ml
                {where_sql}
                ORDER BY ml.created_at ASC
                """
            ).fetchall()
        return [
            {**dict(r), "exists": Path(r["root_path"]).is_dir(), "movie_count": int(r["movie_count"] or 0)}
            for r in rows
        ]

    def add_library(self, label: str, root_path: str, category: str = "movie") -> dict[str, Any]:
        target = Path(root_path).resolve()
        if not target.is_dir():
            raise FileNotFoundError(f"影视目录不存在: {root_path}")
        lid = f"mov_{uuid.uuid4().hex[:8]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO movie_libraries (library_id, label, root_path, category, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(root_path) DO UPDATE SET label = excluded.label, category = excluded.category
                """,
                (lid, label.strip() or target.name, str(target), category, now),
            )
            row = conn.execute("SELECT * FROM movie_libraries WHERE root_path = ?", (str(target),)).fetchone()
        return {**dict(row), "exists": True, "movie_count": 0}

    def remove_library(self, library_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM movie_libraries WHERE library_id = ?", (library_id,))
            return cur.rowcount > 0

    def update_library(
        self,
        library_id: str,
        *,
        label: str | None = None,
        root_path: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM movie_libraries WHERE library_id = ?", (library_id,)).fetchone()
            if not row:
                return None
            new_label = row["label"] if label is None else (label.strip() or row["label"])
            new_path = row["root_path"]
            if root_path is not None and root_path.strip():
                target = Path(root_path.strip()).resolve()
                if not target.is_dir():
                    raise FileNotFoundError(f"影视目录不存在: {root_path}")
                new_path = str(target)
            new_cat = row["category"] if category is None else category.strip().lower()
            conn.execute(
                "UPDATE movie_libraries SET label = ?, root_path = ?, category = ? WHERE library_id = ?",
                (new_label, new_path, new_cat, library_id),
            )
            updated = conn.execute(
                "SELECT ml.*, (SELECT COUNT(*) FROM movies m WHERE m.library_id = ml.library_id) AS movie_count FROM movie_libraries ml WHERE ml.library_id = ?",
                (library_id,),
            ).fetchone()
        return {**dict(updated), "exists": Path(new_path).is_dir()} if updated else None

    @staticmethod
    def _extract_tech_specs(vpath: Path, title_hint: str = "") -> tuple[str, str, str]:
        """Extract normalized `(resolution_tier, dynamic_range, audio_spec)` via ffprobe + filename hints."""
        hint = f"{title_hint} {vpath.name}"
        res_tier = ""
        dyn_range = ""
        audio_sp = ""

        if re.search(r"\b(?:2160p|4k|uhd)\b", hint, re.I):
            res_tier = "4K"
        elif re.search(r"\b1080[pi]\b", hint, re.I):
            res_tier = "1080P"
        elif re.search(r"\b720p\b", hint, re.I):
            res_tier = "720P"
        elif re.search(r"\b(?:480p|576p)\b", hint, re.I):
            res_tier = "480P"

        if re.search(r"dolby\s*vision|\bdovi\b|\bdv\b", hint, re.I):
            dyn_range = "DV"
        elif re.search(r"\bhdr10\+?\b|\bhdr\b", hint, re.I):
            dyn_range = "HDR10"

        if re.search(r"atmos", hint, re.I):
            audio_sp = "Atmos"
        elif re.search(r"truehd", hint, re.I):
            audio_sp = "TrueHD"
        elif re.search(r"\bdts\b", hint, re.I):
            audio_sp = "DTS"
        elif re.search(r"\baac\b", hint, re.I):
            audio_sp = "AAC"

        ffprobe_bin = shutil.which("ffprobe")
        if ffprobe_bin and vpath.is_file():
            try:
                proc = subprocess.run(
                    [ffprobe_bin, "-v", "quiet", "-print_format", "json", "-show_streams", str(vpath)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=4,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    streams = json.loads(proc.stdout).get("streams") or []
                    v_stream = next(
                        (s for s in streams if str(s.get("codec_type") or "").lower() == "video" and not (s.get("disposition") or {}).get("attached_pic")),
                        None,
                    )
                    a_stream = next((s for s in streams if str(s.get("codec_type") or "").lower() == "audio"), None)
                    if v_stream:
                        w = int(v_stream.get("width") or 0)
                        h = int(v_stream.get("height") or 0)
                        if w >= 3600 or h >= 2000:
                            res_tier = "4K"
                        elif w >= 1800 or h >= 1000:
                            res_tier = "1080P"
                        elif w >= 1200 or h >= 700:
                            res_tier = "720P"
                        elif h >= 400:
                            res_tier = "480P"
                        elif h > 0:
                            res_tier = "other"

                        transfer = str(v_stream.get("color_transfer") or "").lower()
                        primaries = str(v_stream.get("color_primaries") or "").lower()
                        side_data = json.dumps(v_stream.get("side_data_list") or []).lower()
                        if "dovi" in side_data or "dolby" in side_data:
                            dyn_range = "DV"
                        elif transfer in {"smpte2084", "arib-std-b67"} or "2020" in primaries:
                            dyn_range = dyn_range or "HDR10"
                        else:
                            dyn_range = dyn_range or "SDR"

                    if a_stream and not audio_sp:
                        ac = str(a_stream.get("codec_name") or "").lower()
                        ch = int(a_stream.get("channels") or 0)
                        profile = str(a_stream.get("profile") or "").lower()
                        if "atmos" in profile:
                            audio_sp = "Atmos"
                        elif "truehd" in ac:
                            audio_sp = "TrueHD"
                        elif "dts" in ac:
                            audio_sp = "DTS"
                        elif "ac3" in ac or "eac3" in ac:
                            audio_sp = "DD+" if "eac3" in ac else "DD"
                        elif "aac" in ac:
                            audio_sp = "AAC"
                        elif ch == 2:
                            audio_sp = "Stereo"
                        elif ac:
                            audio_sp = "Other"
            except Exception:
                pass
        return res_tier or "", dyn_range or "", audio_sp or ""

    def rescan(self, library_id: str | None = None, progress_cb: Any = None) -> dict[str, Any]:
        """Scan movie libraries, aggregate TV seasons/episodes, index technical specs, and sync DB."""
        t0 = time.monotonic()
        with self._lock, self._connect() as conn:
            if library_id:
                libs = conn.execute("SELECT * FROM movie_libraries WHERE library_id = ?", (library_id,)).fetchall()
            else:
                libs = conn.execute("SELECT * FROM movie_libraries").fetchall()
            cached_specs = {
                r["folder_path"]: (
                    r["primary_video_path"],
                    int(r["file_size"] or 0),
                    r["resolution_tier"],
                    r["dynamic_range"],
                    r["audio_spec"],
                )
                for r in conn.execute(
                    "SELECT folder_path, primary_video_path, file_size, resolution_tier, dynamic_range, audio_spec FROM movies"
                ).fetchall()
            }

        logger.info("Movie scan started: %d target libraries (library_id=%s)", len(libs), library_id or "all")
        if progress_cb:
            progress_cb(0, max(1, len(libs)), f"准备扫描 {len(libs)} 个影视库...")

        now = _utc_now()
        seen_folders: set[str] = set()
        ignored_paths = self._load_ignored_paths()
        upserted = 0
        scanned_libs: list[str] = []

        def _get_specs(key_path: str, p_video: str, tot_sz: int, hint: str) -> tuple[str, str, str]:
            prev = cached_specs.get(key_path)
            if prev and prev[0] == p_video and prev[1] == tot_sz and prev[2]:
                return prev[2], prev[3], prev[4]
            return self._extract_tech_specs(Path(p_video), hint)

        records: list[tuple[Any, ...]] = []
        for idx_l, lib in enumerate(libs):
            lid = lib["library_id"]
            lib_cat = str(lib["category"] or "movie").lower()
            root = Path(lib["root_path"])
            if not root.is_dir():
                continue
            scanned_libs.append(lid)
            if progress_cb:
                progress_cb(idx_l, len(libs), f"正在扫描影视库 [{lib['label']}] ({root})...")
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d.lower() not in _IGNORED_DIRS_LOW and not d.startswith(".")]
                dpath = Path(dirpath)

                parsed_subs: list[tuple[str, int]] = []
                if dpath != root:
                    for d in dirnames:
                        sn = _parse_season_dir(d, dpath.name)
                        if sn is not None:
                            parsed_subs.append((d, sn))
                    # If parent has named Season 2+ subdirs (e.g. `Yuru Camp/Yuru Camp Season 2`),
                    # also fold a same-name child (`Yuru Camp/Yuru Camp`) as Season 1!
                    if any(s > 0 for _, s in parsed_subs):
                        p_tok = _clean_dir_token(dpath.name)
                        matched_names = {n for n, _ in parsed_subs}
                        for d in dirnames:
                            if d not in matched_names and p_tok and _clean_dir_token(d) == p_tok:
                                parsed_subs.append((d, 1))

                season_subdirs = sorted(parsed_subs, key=lambda x: (x[1], _natural_key(x[0])))
                is_show_root = dpath != root and (
                    (dpath / "tvshow.nfo").is_file() or len(season_subdirs) > 0
                )

                vids = sorted(
                    [f for f in filenames if not f.startswith(".") and Path(f).suffix.lower() in VIDEO_EXTS],
                    key=_natural_key,
                )

                # Decide whether loose video files in `dpath` should be indexed individually by file path
                # instead of collapsing under `dpath.name` (e.g. library root OR category container folders like
                # `/电影/漫威/` holding both `钢铁侠/` subdirs and loose `.mkv` files).
                is_container_dir = False
                if dpath != root and not is_show_root and vids:
                    if dirnames:
                        # Any non-ignored subdirectory containing videos or deeper folders means `dpath` is a container
                        for sub in dirnames:
                            sp = dpath / sub
                            try:
                                for child in sp.iterdir():
                                    if child.is_dir() or child.suffix.lower() in VIDEO_EXTS:
                                        is_container_dir = True
                                        break
                            except OSError:
                                pass
                            if is_container_dir:
                                break
                    if not is_container_dir and lib_cat == "movie" and dpath.name.strip().lower() in _CONTAINER_DIR_NAMES:
                        is_container_dir = True
                    if not is_container_dir and lib_cat == "movie" and len(vids) >= 2:
                        # Multiple distinct non-episode, non-multi-disc movie files dropped in one category folder
                        has_ep_or_part = any(
                            _EP_CODE_RE.search(Path(vf).stem) or _MULTI_DISC_RE.search(Path(vf).stem)
                            for vf in vids
                        )
                        if not has_ep_or_part:
                            is_container_dir = True

                # If video files sit directly in root dir or a container/category dir, key each file individually
                if dpath == root or is_container_dir:
                    for vname in vids:
                        vp = dpath / vname
                        try:
                            sz = vp.stat().st_size
                        except OSError:
                            continue
                        if sz <= 0 or self._norm_path_key(str(vp)) in ignored_paths:
                            continue
                        nfo = dpath / f"{vp.stem}.nfo"
                        meta = _parse_nfo(nfo) if nfo.is_file() else {}
                        poster = _find_sidecar(dpath, vp.stem, (), "poster")
                        fanart = _find_sidecar(dpath, vp.stem, (), "fanart")
                        s_num, ep_num = _parse_episode_info(vname, 1, allow_bare=(lib_cat != "movie"))
                        vf = {"name": vname, "path": str(vp), "size": sz, "season": s_num, "episode": ep_num}
                        res_t, dyn_r, aud_s = _get_specs(str(vp), str(vp), sz, f"{meta.get('title', '')} {vname}")
                        seen_folders.add(str(vp))
                        records.append((
                            lid, str(vp), meta.get("title") or strip_ad_prefix(vp.stem), meta.get("original_title", ""),
                            meta.get("year", ""), meta.get("rating", 0.0), meta.get("runtime_min", 0),
                            meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                            meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                            poster, fanart, str(nfo) if nfo.is_file() else "",
                            json.dumps([vf], ensure_ascii=False), str(vp), sz, now,
                            res_t, dyn_r, aud_s, "[]", _normalize_collection_name(meta.get("collection_name", "")),
                        ))
                    continue

                if is_show_root:
                    if self._norm_path_key(dirpath) in ignored_paths:
                        dirnames[:] = []
                        continue
                    all_vids: list[dict[str, Any]] = []
                    season_dirs_map: dict[int, Path] = {}
                    total_size = 0

                    for vname in vids:
                        vp = dpath / vname
                        try:
                            sz = vp.stat().st_size
                        except OSError:
                            continue
                        if sz > 0:
                            s_num, ep_num = _parse_episode_info(vname, 1)
                            total_size += sz
                            all_vids.append({"name": vname, "path": str(vp), "size": sz, "season": s_num, "episode": ep_num})

                    for sub_name, sub_season in season_subdirs:
                        sdir = dpath / sub_name
                        assert sub_season is not None
                        season_dirs_map.setdefault(sub_season, sdir)
                        for s_root, s_dirs, s_files in os.walk(sdir):
                            s_dirs[:] = [sd for sd in s_dirs if sd.lower() not in _IGNORED_DIRS_LOW and not sd.startswith(".")]
                            cur_s = 0 if (Path(s_root) != sdir and _parse_season_dir(Path(s_root).name) == 0) else sub_season
                            for vf_name in sorted(
                                [f for f in s_files if not f.startswith(".") and Path(f).suffix.lower() in VIDEO_EXTS],
                                key=_natural_key,
                            ):
                                vp = Path(s_root) / vf_name
                                try:
                                    sz = vp.stat().st_size
                                except OSError:
                                    continue
                                if sz > 0:
                                    _, ep_num = _parse_episode_info(vf_name, cur_s)
                                    total_size += sz
                                    all_vids.append({
                                        "name": vf_name,
                                        "path": str(vp),
                                        "size": sz,
                                        "season": cur_s,
                                        "episode": ep_num,
                                    })

                    # Prune consumed season subdirectories so they are never scanned as separate movie cards
                    consumed_subs = {n for n, _ in season_subdirs}
                    dirnames[:] = [d for d in dirnames if d not in consumed_subs]

                    if not all_vids:
                        continue
                    all_vids.sort(key=lambda v: (
                        0 if (1 if v.get("season") is None else int(v["season"])) > 0 else 1,
                        1 if v.get("season") is None else int(v["season"]),
                        99999 if v.get("episode") is None else int(v["episode"]),
                        _natural_key(v["name"]),
                    ))
                    seen_folders.add(dirpath)

                    primary = all_vids[0]
                    p_stem = Path(primary["name"]).stem
                    nfo_path = dpath / "tvshow.nfo"
                    if not nfo_path.is_file():
                        for alt_name in ("movie.nfo", f"{p_stem}.nfo"):
                            alt_nfo = dpath / alt_name
                            if alt_nfo.is_file():
                                nfo_path = alt_nfo
                                break
                    if not nfo_path.is_file() and season_dirs_map:
                        pref_seasons = sorted(season_dirs_map, key=lambda k: (0 if k > 0 else 1, k))
                        for sk in pref_seasons:
                            for alt_name in ("tvshow.nfo", "movie.nfo"):
                                cand_nfo = season_dirs_map[sk] / alt_name
                                if cand_nfo.is_file():
                                    nfo_path = cand_nfo
                                    break
                            if nfo_path.is_file():
                                break
                    meta = _parse_nfo(nfo_path) if nfo_path.is_file() else {}
                    poster = _find_sidecar(dpath, p_stem, POSTER_NAMES, "poster")
                    fanart = _find_sidecar(dpath, p_stem, FANART_NAMES, "fanart")
                    if season_dirs_map and (not poster or not fanart):
                        pref_seasons = sorted(season_dirs_map, key=lambda k: (0 if k > 0 else 1, k))
                        for sk in pref_seasons:
                            if not poster:
                                poster = _find_sidecar(season_dirs_map[sk], p_stem, POSTER_NAMES, "poster")
                            if not fanart:
                                fanart = _find_sidecar(season_dirs_map[sk], p_stem, FANART_NAMES, "fanart")
                            if poster and fanart:
                                break
                    fallback_name = strip_ad_prefix(re.sub(r"\(\d{4}\)$", "", dpath.name).strip()) or strip_ad_prefix(p_stem)
                    clean_title = meta.get("title") or fallback_name
                    yr = meta.get("year") or (re.search(r"\((\d{4})\)", dpath.name).group(1) if re.search(r"\((\d{4})\)", dpath.name) else "")

                    season_buckets: dict[int, list[dict[str, Any]]] = {}
                    for v in all_vids:
                        s_val = 1 if v.get("season") is None else int(v["season"])
                        season_buckets.setdefault(s_val, []).append(v)
                    seasons_meta = []
                    for s_num in sorted(season_buckets, key=lambda s: (0 if s > 0 else 1, s)):
                        sdir = season_dirs_map.get(s_num)
                        s_yr = yr
                        if sdir and (sdir / "season.nfo").is_file():
                            s_nfo_meta = _parse_nfo(sdir / "season.nfo")
                            s_yr = s_nfo_meta.get("year") or s_yr
                        seasons_meta.append({
                            "season": s_num,
                            "title": "特别篇" if s_num == 0 else f"第 {s_num} 季",
                            "episode_count": len(season_buckets[s_num]),
                            "year": s_yr,
                            "poster_path": _find_season_poster(dpath, sdir, s_num, poster),
                        })

                    res_t, dyn_r, aud_s = _get_specs(dirpath, primary["path"], total_size, f"{clean_title} {primary['name']}")
                    records.append((
                        lid, dirpath, clean_title, meta.get("original_title", ""),
                        yr, meta.get("rating", 0.0), meta.get("runtime_min", 0),
                        meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                        meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                        poster, fanart, str(nfo_path) if nfo_path.is_file() else "",
                        json.dumps(all_vids, ensure_ascii=False), primary["path"], total_size, now,
                        res_t, dyn_r, aud_s, json.dumps(seasons_meta, ensure_ascii=False),
                        _normalize_collection_name(meta.get("collection_name", "")),
                    ))
                    continue

                if not vids:
                    continue
                if self._norm_path_key(dirpath) in ignored_paths:
                    continue
                valid_vids = []
                total_size = 0
                allow_bare_ep = len(vids) > 1 or lib_cat in ("anime", "series", "tv")
                for vname in vids:
                    vp = dpath / vname
                    try:
                        sz = vp.stat().st_size
                    except OSError:
                        continue
                    if sz > 0:
                        s_num, ep_num = _parse_episode_info(vname, 1, allow_bare=allow_bare_ep)
                        total_size += sz
                        valid_vids.append({"name": vname, "path": str(vp), "size": sz, "season": s_num, "episode": ep_num})
                if not valid_vids:
                    continue

                seen_folders.add(dirpath)
                valid_vids.sort(key=lambda v: (int(v.get("season") or 1), int(v.get("episode") or 99999), _natural_key(v["name"])))
                primary = valid_vids[0]
                p_stem = Path(primary["name"]).stem
                nfo_path = dpath / "movie.nfo"
                if not nfo_path.is_file():
                    for alt_name in (f"{p_stem}.nfo", "tvshow.nfo"):
                        alt_nfo = dpath / alt_name
                        if alt_nfo.is_file():
                            nfo_path = alt_nfo
                            break
                meta = _parse_nfo(nfo_path) if nfo_path.is_file() else {}
                poster = _find_sidecar(dpath, p_stem, POSTER_NAMES, "poster")
                fanart = _find_sidecar(dpath, p_stem, FANART_NAMES, "fanart")
                fallback_name = strip_ad_prefix(re.sub(r"\(\d{4}\)$", "", dpath.name).strip()) or strip_ad_prefix(p_stem)
                clean_title = meta.get("title") or fallback_name
                yr = meta.get("year") or (re.search(r"\((\d{4})\)", dpath.name).group(1) if re.search(r"\((\d{4})\)", dpath.name) else "")

                seasons_meta = []
                if len(valid_vids) > 1 or lib_cat in ("series", "anime"):
                    s_buckets: dict[int, int] = {}
                    for v in valid_vids:
                        sn = 1 if v.get("season") is None else int(v["season"])
                        s_buckets[sn] = s_buckets.get(sn, 0) + 1
                    for sn in sorted(s_buckets, key=lambda s: (0 if s > 0 else 1, s)):
                        seasons_meta.append({
                            "season": sn,
                            "title": "特别篇" if sn == 0 else f"第 {sn} 季",
                            "episode_count": s_buckets[sn],
                            "year": yr,
                            "poster_path": _find_season_poster(dpath, None, sn, poster),
                        })

                res_t, dyn_r, aud_s = _get_specs(dirpath, primary["path"], total_size, f"{clean_title} {primary['name']}")
                records.append((
                    lid, dirpath, clean_title, meta.get("original_title", ""),
                    yr, meta.get("rating", 0.0), meta.get("runtime_min", 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    poster, fanart, str(nfo_path) if nfo_path.is_file() else "",
                    json.dumps(valid_vids, ensure_ascii=False), primary["path"], total_size, now,
                    res_t, dyn_r, aud_s, json.dumps(seasons_meta, ensure_ascii=False),
                    _normalize_collection_name(meta.get("collection_name", "")),
                ))

        # Apply manual cross-folder show merges (e.g. parallel S01/S02 folders combined into one multi-season card)
        merges = self._read_json_dict(self.movie_merges_file)
        if records and merges:
            by_norm: dict[str, int] = {self._norm_path_key(str(rec[1])): idx for idx, rec in enumerate(records)}
            consumed_idxs: set[int] = set()
            for prim_path, sec_list in merges.items():
                p_key = self._norm_path_key(prim_path)
                p_idx = by_norm.get(p_key)
                if p_idx is None or not isinstance(sec_list, list):
                    continue
                p_rec = list(records[p_idx])
                p_vids: list[dict[str, Any]] = json.loads(p_rec[15] or "[]")
                p_seasons: list[dict[str, Any]] = json.loads(p_rec[22] or "[]")
                p_total_size = int(p_rec[17] or 0)
                existing_seasons = {
                    int(v.get("season")) for v in p_vids if v.get("season") is not None
                }
                next_auto_s = max([s for s in existing_seasons if s > 0], default=1) + 1
                merged_any = False
                for sec_path in sec_list:
                    s_key = self._norm_path_key(str(sec_path))
                    s_idx = by_norm.get(s_key)
                    if s_idx is None or s_idx == p_idx or s_idx in consumed_idxs:
                        continue
                    s_rec = records[s_idx]
                    s_vids: list[dict[str, Any]] = json.loads(s_rec[15] or "[]")
                    if not s_vids:
                        continue
                    # Detect season number from folder name or video metadata; assign next_auto_s if colliding
                    s_folder_name = Path(str(s_rec[1])).name
                    inferred_s = _parse_season_dir(s_folder_name)
                    if inferred_s is None:
                        sm = re.search(r"(?:\bS0?(\d{1,2})\b|Season\s*(\d{1,2})|第\s*([一二三四五六七八九十\d]+)\s*季)", s_folder_name, re.I)
                        if sm:
                            inferred_s = _to_season_int(sm.group(1) or sm.group(2) or sm.group(3) or "")
                    sec_seasons = {int(v.get("season")) for v in s_vids if v.get("season") is not None}
                    reassign_s: int | None = None
                    if inferred_s is not None:
                        reassign_s = inferred_s
                    elif len(sec_seasons) == 1 and next(iter(sec_seasons)) in existing_seasons:
                        reassign_s = next_auto_s
                        next_auto_s += 1
                    for sv in s_vids:
                        item = dict(sv)
                        if reassign_s is not None:
                            item["season"] = reassign_s
                        p_vids.append(item)
                        if item.get("season") is not None:
                            existing_seasons.add(int(item["season"]))
                    p_total_size += int(s_rec[17] or 0)
                    seen_folders.discard(str(s_rec[1]))
                    consumed_idxs.add(s_idx)
                    merged_any = True
                if merged_any:
                    p_vids.sort(key=lambda v: (
                        0 if (1 if v.get("season") is None else int(v["season"])) > 0 else 1,
                        1 if v.get("season") is None else int(v["season"]),
                        99999 if v.get("episode") is None else int(v["episode"]),
                        _natural_key(str(v.get("name") or "")),
                    ))
                    old_s_map = {int(s.get("season", 1)): s for s in p_seasons}
                    sb: dict[int, int] = {}
                    for v in p_vids:
                        sn = 1 if v.get("season") is None else int(v["season"])
                        sb[sn] = sb.get(sn, 0) + 1
                    new_seasons = []
                    for sn in sorted(sb, key=lambda x: (0 if x > 0 else 1, x)):
                        prev_s = old_s_map.get(sn, {})
                        new_seasons.append({
                            "season": sn,
                            "title": prev_s.get("title") or ("特别篇" if sn == 0 else f"第 {sn} 季"),
                            "episode_count": sb[sn],
                            "year": prev_s.get("year") or p_rec[4],
                            "poster_path": prev_s.get("poster_path") or p_rec[12],
                        })
                    p_rec[15] = json.dumps(p_vids, ensure_ascii=False)
                    p_rec[16] = p_vids[0]["path"]
                    p_rec[17] = p_total_size
                    p_rec[22] = json.dumps(new_seasons, ensure_ascii=False)
                    records[p_idx] = tuple(p_rec)
            if consumed_idxs:
                records = [r for i, r in enumerate(records) if i not in consumed_idxs]

        # Infer sequel series (e.g. `钢铁侠` + `钢铁侠2` + `钢铁侠3` -> `钢铁侠系列`) when NFO lacks `<set>`
        if records:
            lib_cat_map = {l["library_id"]: str(l["category"] or "movie").lower() for l in libs}
            base_counts: dict[str, int] = {}
            rec_bases: list[str] = []
            for rec in records:
                is_jav_lib = lib_cat_map.get(str(rec[0])) == "jav"
                b = "" if is_jav_lib else _extract_sequel_base(str(rec[2]))
                rec_bases.append(b)
                if b and not rec[23]:
                    base_counts[b] = base_counts.get(b, 0) + 1
            for idx_r, rec in enumerate(records):
                if not rec[23]:
                    b = rec_bases[idx_r]
                    if b and base_counts.get(b, 0) >= 2:
                        records[idx_r] = (*rec[:23], f"{b}系列")

        with self._lock, self._connect() as conn:
            if records:
                conn.executemany(
                    """
                    INSERT INTO movies (
                        library_id, folder_path, title, original_title, year, rating, runtime_min,
                        plot, genres_json, country, director, actors_json, poster_path, fanart_path, nfo_path,
                        video_files_json, primary_video_path, file_size, updated_at,
                        resolution_tier, dynamic_range, audio_spec, seasons_json, collection_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(folder_path) DO UPDATE SET
                        library_id = excluded.library_id,
                        title = excluded.title,
                        original_title = excluded.original_title,
                        year = excluded.year,
                        rating = excluded.rating,
                        runtime_min = excluded.runtime_min,
                        plot = excluded.plot,
                        genres_json = excluded.genres_json,
                        country = excluded.country,
                        director = excluded.director,
                        actors_json = excluded.actors_json,
                        poster_path = excluded.poster_path,
                        fanart_path = excluded.fanart_path,
                        nfo_path = excluded.nfo_path,
                        video_files_json = excluded.video_files_json,
                        primary_video_path = excluded.primary_video_path,
                        file_size = excluded.file_size,
                        resolution_tier = excluded.resolution_tier,
                        dynamic_range = excluded.dynamic_range,
                        audio_spec = excluded.audio_spec,
                        seasons_json = excluded.seasons_json,
                        collection_name = excluded.collection_name,
                        updated_at = CASE
                            WHEN movies.nfo_path != excluded.nfo_path
                              OR movies.poster_path != excluded.poster_path
                              OR movies.fanart_path != excluded.fanart_path
                              OR movies.title != excluded.title
                              OR movies.seasons_json != excluded.seasons_json
                            THEN excluded.updated_at
                            ELSE movies.updated_at
                        END
                    """,
                    records,
                )
                upserted = len(records)

            if scanned_libs:
                placeholders = ",".join("?" for _ in scanned_libs)
                existing = conn.execute(
                    f"SELECT movie_id, folder_path FROM movies WHERE library_id IN ({placeholders})",
                    tuple(scanned_libs),
                ).fetchall()
                to_del = [(r["movie_id"],) for r in existing if r["folder_path"] not in seen_folders]
                if to_del:
                    conn.executemany("DELETE FROM movies WHERE movie_id = ?", to_del)

            total = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        logger.info(
            "Movie scan finished in %.2fs: libraries=%s upserted=%d total=%d",
            time.monotonic() - t0,
            scanned_libs,
            upserted,
            int(total),
        )
        return {"scanned_libraries": scanned_libs, "upserted": upserted, "total_movies": int(total)}

    def _row_to_movie(self, r: sqlite3.Row) -> dict[str, Any]:
        mid = int(r["movie_id"])
        pos = float(r["position_sec"] or 0) if "position_sec" in r.keys() else 0.0
        dur = float(r["duration_sec"] or 0) if "duration_sec" in r.keys() else 0.0
        pct = round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0
        videos = json.loads(r["video_files_json"] or "[]")
        effective_cat = (
            r["category_override"]
            if ("category_override" in r.keys() and r["category_override"])
            else (r["lib_category"] if "lib_category" in r.keys() else "movie")
        )
        ver = quote(str(r["updated_at"] or ""), safe="")
        keys = set(r.keys())
        raw_seasons = json.loads(r["seasons_json"] or "[]") if "seasons_json" in keys else []
        seasons = []
        for s in raw_seasons:
            sn = int(s.get("season", 1))
            seasons.append({
                "season": sn,
                "title": s.get("title") or ("特别篇" if sn == 0 else f"第 {sn} 季"),
                "episode_count": int(s.get("episode_count") or 0),
                "year": str(s.get("year") or r["year"] or ""),
                "poster_url": f"/api/v1/movies/{mid}/season-poster?season={sn}&v={ver}",
            })
        db_coll = str(r["collection_name"] or "") if "collection_name" in keys else ""
        collections = _compute_movie_collections(str(r["title"] or ""), str(r["original_title"] or ""), db_coll, effective_cat)
        ep_store = self._read_json_dict(self.episode_progress_file)
        ep_map = ep_store.get("episodes") if isinstance(ep_store.get("episodes"), dict) else {}
        skip_map = ep_store.get("skip_intro") if isinstance(ep_store.get("skip_intro"), dict) else {}
        movie_ep_progress: dict[str, Any] = {}
        for v in videos:
            vp = str(v.get("path") or "")
            if vp and vp in ep_map:
                movie_ep_progress[vp] = ep_map[vp]
        merges_map = self._read_json_dict(self.movie_merges_file)
        merged_sources = merges_map.get(r["folder_path"]) or []
        return {
            "movie_id": mid,
            "library_id": r["library_id"],
            "category": effective_cat,
            "folder_path": r["folder_path"],
            "title": r["title"],
            "original_title": r["original_title"],
            "year": r["year"],
            "rating": float(r["rating"] or 0),
            "runtime_min": int(r["runtime_min"] or 0),
            "plot": r["plot"],
            "genres": json.loads(r["genres_json"] or "[]"),
            "country": normalize_country_csv(r["country"]) if "country" in keys else "",
            "collection_name": collections[0] if collections else "",
            "collections": collections,
            "resolution_tier": r["resolution_tier"] if "resolution_tier" in keys else "",
            "dynamic_range": r["dynamic_range"] if "dynamic_range" in keys else "",
            "audio_spec": r["audio_spec"] if "audio_spec" in keys else "",
            "seasons": seasons,
            "season_count": len(seasons),
            "director": r["director"],
            "actors": json.loads(r["actors_json"] or "[]"),
            "has_nfo": bool(r["nfo_path"]),
            "poster_url": f"/api/v1/movies/{mid}/poster?v={ver}",
            "fanart_url": f"/api/v1/movies/{mid}/fanart?v={ver}" if r["fanart_path"] else f"/api/v1/movies/{mid}/poster?v={ver}",
            "videos": videos,
            "episode_count": len(videos),
            "episode_progress": movie_ep_progress,
            "skip_intro_sec": int(skip_map.get(str(mid), 85)),
            "merged_count": len(merged_sources) if isinstance(merged_sources, list) else 0,
            "file_size": int(r["file_size"] or 0),
            "liked": bool(r["liked"]) if "liked" in keys else False,
            "user_rating": float(r["user_rating"] or 0) if "user_rating" in keys else 0.0,
            "watched": bool(r["completed"]) if "completed" in keys else False,
            "watch": {
                "video_path": r["watch_video_path"] if "watch_video_path" in keys else "",
                "position_sec": pos,
                "duration_sec": dur,
                "percent": pct,
                "completed": bool(r["completed"]) if "completed" in keys else False,
                "last_watched_at": r["last_watched_at"] if "last_watched_at" in keys else "",
            },
        }

    def list_movies(
        self,
        *,
        library_id: str = "all",
        category: str = "",
        scrape_status: str = "all",
        genre: str = "",
        year: str = "",
        decade: str = "",
        resolution: str = "",
        dynamic_range: str = "",
        audio_spec: str = "",
        country: str = "",
        collection: str = "",
        query: str = "",
        actor: str = "",
        only_watched: bool = False,
        only_liked: bool = False,
        watch_state: str = "all",
        sort_by: str = "recent",
        exclude_jav: bool = False,
        offset: int = 0,
        limit: int = 40,
    ) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if exclude_jav:
            clauses.append("LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'")
        if library_id and library_id != "all":
            clauses.append("m.library_id = ?")
            params.append(library_id)
        if category and category != "all":
            cats = [c.strip().lower() for c in category.split(",") if c.strip() and c.strip().lower() != "all"]
            if exclude_jav:
                cats = [c for c in cats if c != "jav"]
            if not cats:
                clauses.append("1=0")
            elif len(cats) == 1:
                clauses.append("LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) = ?")
                params.append(cats[0])
            else:
                ph = ",".join("?" for _ in cats)
                clauses.append(f"LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) IN ({ph})")
                params.extend(cats)
        if scrape_status == "scraped":
            clauses.append("m.nfo_path != ''")
        elif scrape_status == "unscraped":
            clauses.append("m.nfo_path = ''")
        if year:
            clauses.append("m.year = ?")
            params.append(year)
        if decade:
            cur_yr = datetime.now(timezone.utc).year
            if decade == "this_year":
                clauses.append("m.year = ?")
                params.append(str(cur_yr))
            elif decade == "2020s":
                clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 2020 AND 2029")
            elif decade == "2010s":
                clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 2010 AND 2019")
            elif decade == "2000s":
                clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 2000 AND 2009")
            elif decade == "1990s":
                clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 1990 AND 1999")
            elif decade == "1980s":
                clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 1980 AND 1989")
            elif decade == "older":
                clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) > 0 AND CAST(m.year AS INTEGER) < 1980")
        if resolution:
            if resolution == "other":
                clauses.append("(m.resolution_tier = '' OR m.resolution_tier = 'other')")
            else:
                clauses.append("UPPER(m.resolution_tier) = ?")
                params.append(resolution.upper())
        if dynamic_range:
            clauses.append("UPPER(m.dynamic_range) = ?")
            params.append(dynamic_range.upper())
        if audio_spec:
            if audio_spec == "Other":
                clauses.append("(m.audio_spec = '' OR m.audio_spec = 'Other')")
            else:
                clauses.append("LOWER(m.audio_spec) = ?")
                params.append(audio_spec.lower())
        if country:
            c_clean = country.strip()
            if c_clean == "欧美":
                western = ("美国", "英国", "法国", "德国", "加拿大", "澳大利亚", "新西兰", "意大利", "西班牙", "荷兰", "芬兰", "捷克")
                clauses.append("(" + " OR ".join("m.country LIKE ?" for _ in western) + ")")
                params.extend(f"%{w}%" for w in western)
            elif c_clean == "华语":
                zh_regions = ("中国大陆", "中国香港", "中国台湾", "中国")
                clauses.append("(" + " OR ".join("m.country LIKE ?" for _ in zh_regions) + ")")
                params.extend(f"%{z}%" for z in zh_regions)
            else:
                clauses.append("m.country LIKE ?")
                params.append(f"%{c_clean}%")
        if genre:
            clauses.append("m.genres_json LIKE ?")
            params.append(f'%"{genre}"%')
        if collection and collection.strip():
            col_q = collection.strip()
            franchise_kw = next((kws for fname, kws in _FRANCHISE_RULES if fname == col_q), ())
            if franchise_kw:
                sub_or = ["LOWER(m.collection_name) = ?"]
                params.append(col_q.lower())
                for kw in franchise_kw:
                    sub_or.append("LOWER(m.title) LIKE ?")
                    params.append(f"%{kw}%")
                    sub_or.append("LOWER(m.original_title) LIKE ?")
                    params.append(f"%{kw}%")
                clauses.append("(" + " OR ".join(sub_or) + ")")
            else:
                base_clean = re.sub(r"系列$", "", col_q)
                clauses.append("(LOWER(m.collection_name) LIKE ? OR m.title LIKE ?)")
                params.extend([f"%{col_q.lower()}%", f"{base_clean}%"])
        if only_watched:
            clauses.append("wh.last_watched_at IS NOT NULL")
        if only_liked:
            clauses.append("COALESCE(m.liked, 0) = 1")
        if watch_state == "watched":
            clauses.append("COALESCE(wh.completed, 0) = 1")
        elif watch_state == "unwatched":
            clauses.append("COALESCE(wh.completed, 0) = 0")
        elif watch_state == "in_progress":
            clauses.append("wh.position_sec > 5 AND COALESCE(wh.completed, 0) = 0")
        if actor.strip():
            like_actor = f"%{actor.strip()}%"
            clauses.append("(m.actors_json LIKE ? OR m.director LIKE ?)")
            params.extend([like_actor, like_actor])
        if query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(m.title LIKE ? OR m.original_title LIKE ? OR m.actors_json LIKE ? OR m.director LIKE ? OR m.folder_path LIKE ?)")
            params.extend([like, like, like, like, like])

        where_sql = "WHERE " + " AND ".join(clauses)
        if only_watched:
            order_sql = "ORDER BY wh.last_watched_at DESC, m.movie_id DESC"
        elif sort_by == "user_rating":
            order_sql = "ORDER BY m.user_rating DESC, m.rating DESC, m.movie_id DESC"
        elif sort_by == "rating":
            order_sql = "ORDER BY m.rating DESC, m.user_rating DESC, m.movie_id DESC"
        elif sort_by == "year":
            order_sql = "ORDER BY m.year DESC, m.rating DESC, m.movie_id DESC"
        elif sort_by == "title":
            order_sql = "ORDER BY m.title COLLATE NOCASE ASC, m.movie_id DESC"
        else:
            order_sql = "ORDER BY m.updated_at DESC, m.rating DESC, m.movie_id DESC"
        clean_limit = max(1, min(limit, 300))
        clean_offset = max(0, offset)

        jav_guard = " AND LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'" if exclude_jav else ""

        with self._lock, self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id {where_sql}",
                tuple(params),
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id
                {where_sql}
                {order_sql}
                LIMIT ? OFFSET ?
                """,
                tuple(params + [clean_limit, clean_offset]),
            ).fetchall()

            continue_rows = conn.execute(
                f"""
                SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
                FROM watch_history wh
                JOIN movies m ON m.movie_id = wh.movie_id
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE wh.position_sec > 5{jav_guard}
                ORDER BY wh.last_watched_at DESC
                LIMIT 12
                """
            ).fetchall()

            genre_rows = conn.execute(
                f"""
                SELECT m.genres_json
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE m.genres_json != '[]'{jav_guard}
                """
            ).fetchall()
            year_rows = conn.execute(
                f"""
                SELECT DISTINCT m.year
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE m.year != ''{jav_guard}
                ORDER BY m.year DESC
                """
            ).fetchall()
            country_rows = (
                conn.execute(
                    f"""
                    SELECT m.country
                    FROM movies m
                    JOIN movie_libraries ml ON ml.library_id = m.library_id
                    WHERE m.country != ''{jav_guard}
                    """
                ).fetchall()
                if clean_offset == 0
                else []
            )
            collection_rows = (
                conn.execute(
                    f"""
                    SELECT m.title, m.original_title, m.collection_name,
                           LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) AS eff_cat
                    FROM movies m
                    JOIN movie_libraries ml ON ml.library_id = m.library_id
                    WHERE 1=1{jav_guard}
                    """
                ).fetchall()
                if clean_offset == 0
                else []
            )
            cat_rows = (
                conn.execute(
                    f"""
                    SELECT LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) AS cat, COUNT(*) AS cnt
                    FROM movies m
                    JOIN movie_libraries ml ON ml.library_id = m.library_id
                    WHERE 1=1{jav_guard}
                    GROUP BY cat
                    """
                ).fetchall()
                if clean_offset == 0
                else []
            )
            liked_count = (
                conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM movies m
                    JOIN movie_libraries ml ON ml.library_id = m.library_id
                    WHERE COALESCE(m.liked, 0) = 1{jav_guard}
                    """
                ).fetchone()[0]
                if clean_offset == 0
                else 0
            )

        genres_set: set[str] = set()
        for gr in genre_rows:
            try:
                genres_set.update(json.loads(gr["genres_json"]))
            except Exception:
                pass

        country_counts: dict[str, int] = {}
        for cr_row in country_rows:
            norm_c = normalize_country_csv(str(cr_row["country"] or ""))
            for part in norm_c.split(","):
                c_part = part.strip()
                if c_part:
                    country_counts[c_part] = country_counts.get(c_part, 0) + 1
        countries_sorted = [k for k, _ in sorted(country_counts.items(), key=lambda kv: (-kv[1], kv[0]))]

        coll_counts: dict[str, int] = {}
        for crow in collection_rows:
            for cname in _compute_movie_collections(
                str(crow["title"] or ""),
                str(crow["original_title"] or ""),
                str(crow["collection_name"] or ""),
                str(crow["eff_cat"] or ""),
            ):
                coll_counts[cname] = coll_counts.get(cname, 0) + 1
        collections_sorted = [k for k, cnt in sorted(coll_counts.items(), key=lambda kv: (-kv[1], kv[0])) if cnt >= 2 or k.endswith("系列")]

        category_counts: dict[str, int] = {}
        total_all = 0
        for cr in cat_rows:
            cat_key = str(cr["cat"] or "movie")
            cnt_val = int(cr["cnt"] or 0)
            category_counts[cat_key] = category_counts.get(cat_key, 0) + cnt_val
            total_all += cnt_val

        items = [self._row_to_movie(r) for r in rows]
        next_offset = clean_offset + len(items)
        return {
            "total": int(total),
            "offset": clean_offset,
            "next_offset": next_offset,
            "has_more": next_offset < int(total),
            "movies": items,
            "continue_watching": [self._row_to_movie(r) for r in continue_rows] if clean_offset == 0 else [],
            "genres": sorted(genres_set) if clean_offset == 0 else [],
            "years": [r["year"] for r in year_rows] if clean_offset == 0 else [],
            "countries": countries_sorted if clean_offset == 0 else [],
            "collections": collections_sorted if clean_offset == 0 else [],
            "category_counts": category_counts if clean_offset == 0 else {},
            "total_all": total_all if clean_offset == 0 else 0,
            "liked_count": int(liked_count or 0) if clean_offset == 0 else 0,
        }

    def get_movie(self, movie_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id
                WHERE m.movie_id = ?
                """,
                (movie_id,),
            ).fetchone()
            if not row:
                return None
            out = self._row_to_movie(row)
            nfo_str = str(row["nfo_path"] or "")
            if nfo_str and Path(nfo_str).is_file():
                nfo_meta = _parse_nfo(Path(nfo_str))
                out["imdb_id"] = nfo_meta.get("imdb_id", "")
                out["tmdb_id"] = nfo_meta.get("tmdb_id", "")
            else:
                out["imdb_id"] = ""
                out["tmdb_id"] = ""
            return out

    def update_movie_metadata(self, movie_id: int, meta: dict[str, Any]) -> dict[str, Any]:
        """Persist freshly scraped NFO/poster/fanart fields back into `movies` row without leaving stale artwork."""
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()
            if not row:
                return {}

            # Drop any cached ffmpeg frame thumbnail so updated artwork is never bypassed
            if row["primary_video_path"]:
                vkey = hashlib.sha1(str(row["primary_video_path"]).encode("utf-8")).hexdigest()
                cached_thumb = self.thumbs_dir / f"{vkey}.jpg"
                if cached_thumb.is_file():
                    try:
                        cached_thumb.unlink()
                    except OSError:
                        pass

            raw_folder = Path(str(row["folder_path"] or ""))
            is_dir = raw_folder.is_dir()
            new_poster = str(meta.get("poster_path") or "")
            new_fanart = str(meta.get("fanart_path") or "")
            new_year = str(meta.get("year") or "")

            seasons_list = []
            try:
                seasons_list = json.loads(row["seasons_json"] or "[]")
            except Exception:
                seasons_list = []
            if seasons_list and is_dir:
                refreshed_seasons = []
                for s in seasons_list:
                    sn = int(s.get("season", 1))
                    sdir = None
                    for entry in raw_folder.iterdir():
                        if entry.is_dir() and _parse_season_dir(entry.name, raw_folder.name) == sn:
                            sdir = entry
                            break
                    refreshed_seasons.append({
                        **s,
                        "year": new_year or s.get("year", ""),
                        "poster_path": _find_season_poster(raw_folder, sdir, sn, new_poster),
                    })
                seasons_json = json.dumps(refreshed_seasons, ensure_ascii=False)
            else:
                seasons_json = row["seasons_json"] or "[]"

            conn.execute(
                """
                UPDATE movies SET
                    title = ?, original_title = ?, year = ?, rating = ?, runtime_min = ?,
                    plot = ?, genres_json = ?, country = ?, director = ?, actors_json = ?,
                    poster_path = ?, fanart_path = ?, nfo_path = ?, seasons_json = ?,
                    collection_name = ?, updated_at = ?
                WHERE movie_id = ?
                """,
                (
                    meta["title"], meta.get("original_title", ""), new_year,
                    float(meta.get("rating") or 0), int(meta.get("runtime_min") or 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    new_poster, new_fanart,
                    meta.get("nfo_path", ""), seasons_json,
                    _normalize_collection_name(meta.get("collection_name", "")), now, movie_id,
                ),
            )
        return self.get_movie(movie_id) or {}

    def patch_movie_extra_metadata(
        self,
        movie_id: int,
        *,
        country: str = "",
        collection_name: str = "",
    ) -> dict[str, Any] | None:
        """Non-destructively backfill `<country>` and `<set><name>` into existing NFO & DB row."""
        clean_country = str(country or "").strip()
        clean_coll = _normalize_collection_name(collection_name)
        if not clean_country and not clean_coll:
            return self.get_movie(movie_id)
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()
            if not row:
                return None
            final_country = clean_country or str(row["country"] or "")
            final_coll = clean_coll or str(row["collection_name"] or "")
            nfo_str = str(row["nfo_path"] or "")
            if nfo_str and Path(nfo_str).is_file():
                try:
                    nfo_p = Path(nfo_str)
                    tree = ET.parse(nfo_p)
                    root = tree.getroot()
                    if clean_country and not root.findall("country"):
                        for part in [c.strip() for c in clean_country.split(",") if c.strip()]:
                            ET.SubElement(root, "country").text = part
                    if clean_coll and root.find("set") is None:
                        set_el = ET.SubElement(root, "set")
                        ET.SubElement(set_el, "name").text = clean_coll
                    tree.write(nfo_p, encoding="utf-8", xml_declaration=True)
                except Exception as exc:
                    logger.debug("Backfill NFO XML patch failed for %s: %s", nfo_str, exc)

            conn.execute(
                "UPDATE movies SET country = ?, collection_name = ?, updated_at = ? WHERE movie_id = ?",
                (final_country, final_coll, now, movie_id),
            )
        return self.get_movie(movie_id)

    def get_raw_movie_row(self, movie_id: int) -> sqlite3.Row | None:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()

    def set_movie_category(self, movie_id: int, category: str) -> dict[str, Any] | None:
        clean = category.strip().lower()
        if clean not in ("", "movie", "series", "anime", "jav"):
            raise ValueError(f"Unsupported category: {category}")
        now = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE movies SET category_override = ?, updated_at = ? WHERE movie_id = ?",
                (clean, now, movie_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_movie(movie_id)

    def delete_movie(self, movie_id: int, *, delete_files: bool = False) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT m.*, ml.root_path AS lib_root
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE m.movie_id = ?
                """,
                (movie_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在")

            folder_str = str(row["folder_path"])
            removed_files: list[str] = []
            if delete_files:
                target = Path(folder_str)
                lib_root = Path(row["lib_root"]).resolve()
                try:
                    resolved = target.resolve()
                except OSError:
                    resolved = target
                if target.is_dir():
                    if resolved == lib_root or lib_root not in resolved.parents:
                        raise PermissionError("拒绝删除影视库根目录")

                    def _on_rm_error(func: Any, p: str, _exc: Any) -> None:
                        os.chmod(p, stat.S_IWRITE)
                        func(p)

                    shutil.rmtree(target, onerror=_on_rm_error)
                    removed_files.append(str(target))
                else:
                    candidates: set[Path] = set()
                    for vf in json.loads(row["video_files_json"] or "[]"):
                        if vf.get("path"):
                            vp = Path(vf["path"])
                            candidates.add(vp)
                            # Companion subtitles and sidecars in root folder
                            if vp.parent.is_dir():
                                stem_low = vp.stem.lower()
                                for sib in vp.parent.iterdir():
                                    if sib.is_file() and sib.stem.lower().startswith(stem_low) and (
                                        sib.suffix.lower() in SUBTITLE_CLEAN_EXTS | LANDSCAPE_IMAGE_EXTS | {".nfo"}
                                    ):
                                        candidates.add(sib)
                    for k in ("poster_path", "fanart_path", "nfo_path", "primary_video_path"):
                        if row[k]:
                            candidates.add(Path(row[k]))
                    for fp in candidates:
                        try:
                            rf = fp.resolve()
                            if fp.is_file() and (lib_root in rf.parents or rf == lib_root):
                                os.chmod(fp, stat.S_IWRITE)
                                fp.unlink()
                                removed_files.append(str(fp))
                        except OSError:
                            continue
            else:
                # 仅从影视墙移除时登记忽略路径，避免下次重新扫描又扫回来
                self._add_ignored_path(folder_str)

            conn.execute("DELETE FROM watch_history WHERE movie_id = ?", (movie_id,))
            conn.execute("DELETE FROM playlist_items WHERE media_kind = 'movie' AND media_id = ?", (movie_id,))
            conn.execute("DELETE FROM movies WHERE movie_id = ?", (movie_id,))
        return {"deleted": True, "movie_id": movie_id, "deleted_files": delete_files, "removed_paths": removed_files}

    def relocate_organized_jav(
        self,
        movie_id: int,
        target_dir: str,
        video_paths: list[str],
        meta: dict[str, Any],
    ) -> dict[str, Any] | None:
        now = _utc_now()
        vlist = []
        total_size = 0
        for vp in video_paths:
            p = Path(vp)
            if p.is_file():
                sz = p.stat().st_size
                total_size += sz
                vlist.append({"name": p.name, "path": str(p), "size": sz})
        primary_vp = vlist[0]["path"] if vlist else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE movies SET
                    folder_path = ?, title = ?, original_title = ?, year = ?, rating = ?,
                    runtime_min = ?, plot = ?, genres_json = ?, director = ?, actors_json = ?,
                    poster_path = COALESCE(NULLIF(?, ''), poster_path),
                    fanart_path = COALESCE(NULLIF(?, ''), fanart_path),
                    nfo_path = ?, video_files_json = ?, primary_video_path = ?, file_size = ?,
                    category_override = 'jav', updated_at = ?
                WHERE movie_id = ?
                """,
                (
                    target_dir,
                    meta.get("title", ""), meta.get("original_title", ""), meta.get("year", ""),
                    float(meta.get("rating") or 0), int(meta.get("runtime_min") or 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    meta.get("poster_path", ""), meta.get("fanart_path", ""),
                    meta.get("nfo_path", ""), json.dumps(vlist, ensure_ascii=False), primary_vp,
                    total_size, now, movie_id,
                ),
            )
        return self.get_movie(movie_id)

    def remove_movie_episode(
        self,
        movie_id: int,
        *,
        video_path: str,
        delete_file: bool = False,
    ) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
                (movie_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在")
            videos = json.loads(row["video_files_json"] or "[]")
            kept = [v for v in videos if v.get("path") != video_path]
            if len(kept) == len(videos):
                raise FileNotFoundError("未找到指定分集文件")

            if delete_file:
                vp = Path(video_path)
                lib_root = Path(row["lib_root"]).resolve()
                if vp.is_file() and (lib_root in vp.resolve().parents):
                    os.chmod(vp, stat.S_IWRITE)
                    vp.unlink()

            conn.execute("DELETE FROM playlist_items WHERE media_kind = 'movie' AND media_id = ? AND video_path = ?", (movie_id, video_path))

            if not kept:
                if not delete_file:
                    self._add_ignored_path(str(row["folder_path"]))
                conn.execute("DELETE FROM watch_history WHERE movie_id = ?", (movie_id,))
                conn.execute("DELETE FROM movies WHERE movie_id = ?", (movie_id,))
                return {"movie_deleted": True, "movie": None}

            total_sz = sum(int(v.get("size") or 0) for v in kept)
            primary_vp = kept[0]["path"]
            now = _utc_now()
            conn.execute(
                "UPDATE movies SET video_files_json = ?, primary_video_path = ?, file_size = ?, updated_at = ? WHERE movie_id = ?",
                (json.dumps(kept, ensure_ascii=False), primary_vp, total_sz, now, movie_id),
            )
        return {"movie_deleted": False, "movie": self.get_movie(movie_id)}

    def list_playlist(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if not exclude_jav:
                rows = conn.execute("SELECT * FROM playlist_items ORDER BY sort_order ASC, created_at ASC").fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT pi.*
                    FROM playlist_items pi
                    LEFT JOIN movies m ON pi.media_kind = 'movie' AND m.movie_id = pi.media_id
                    LEFT JOIN movie_libraries ml ON ml.library_id = m.library_id
                    WHERE pi.media_kind != 'movie'
                       OR m.movie_id IS NULL
                       OR LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category, 'movie')) != 'jav'
                    ORDER BY pi.sort_order ASC, pi.created_at ASC
                    """
                ).fetchall()
        return [dict(r) for r in rows]

    def add_playlist_item(
        self,
        *,
        media_kind: str,
        media_id: int,
        episode_index: int = 0,
        title: str,
        subtitle: str = "",
        video_path: str = "",
        thumb_url: str = "",
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            dup = conn.execute(
                "SELECT * FROM playlist_items WHERE media_kind = ? AND media_id = ? AND episode_index = ?",
                (media_kind, media_id, episode_index),
            ).fetchone()
            if dup:
                return dict(dup)
            max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM playlist_items").fetchone()[0]
            item_id = f"pl_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO playlist_items (item_id, media_kind, media_id, episode_index, title, subtitle, video_path, thumb_url, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (item_id, media_kind, media_id, episode_index, title, subtitle, video_path, thumb_url, int(max_ord) + 1, now),
            )
            row = conn.execute("SELECT * FROM playlist_items WHERE item_id = ?", (item_id,)).fetchone()
        return dict(row) if row else {}

    def remove_playlist_item(self, item_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM playlist_items WHERE item_id = ?", (item_id,))
            return cur.rowcount > 0

    def clear_playlist(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM playlist_items")
            return cur.rowcount

    def save_watch_progress(
        self,
        movie_id: int,
        *,
        video_path: str,
        position_sec: float,
        duration_sec: float,
        completed: bool | None = None,
    ) -> dict[str, Any]:
        is_done = completed if completed is not None else (duration_sec > 0 and position_sec >= duration_sec * 0.92)
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO watch_history (movie_id, video_path, position_sec, duration_sec, completed, last_watched_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(movie_id) DO UPDATE SET
                    video_path = excluded.video_path,
                    position_sec = excluded.position_sec,
                    duration_sec = CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE watch_history.duration_sec END,
                    completed = excluded.completed,
                    last_watched_at = excluded.last_watched_at
                """,
                (movie_id, video_path, max(0.0, position_sec), max(0.0, duration_sec), 1 if is_done else 0, now),
            )
            if video_path:
                ep_store = self._read_json_dict(self.episode_progress_file)
                ep_map = ep_store.get("episodes") if isinstance(ep_store.get("episodes"), dict) else {}
                prev_ep = ep_map.get(video_path) if isinstance(ep_map.get(video_path), dict) else {}
                eff_dur = max(0.0, duration_sec) if duration_sec > 0 else float(prev_ep.get("duration_sec") or 0.0)
                ep_map[video_path] = {
                    "position_sec": round(max(0.0, position_sec), 1),
                    "duration_sec": round(eff_dur, 1),
                    "percent": round(min(100.0, (position_sec / eff_dur) * 100.0), 1) if eff_dur > 0 else (100.0 if is_done else 0.0),
                    "completed": bool(is_done),
                    "updated_at": now,
                }
                ep_store["episodes"] = ep_map
                self._write_json_dict(self.episode_progress_file, ep_store)
        return {"movie_id": movie_id, "position_sec": position_sec, "duration_sec": duration_sec, "completed": is_done, "last_watched_at": now}

    def set_skip_intro(self, movie_id: int, seconds: int) -> int:
        val = max(0, min(int(seconds), 600))
        with self._lock:
            ep_store = self._read_json_dict(self.episode_progress_file)
            skip_map = ep_store.get("skip_intro") if isinstance(ep_store.get("skip_intro"), dict) else {}
            skip_map[str(movie_id)] = val
            ep_store["skip_intro"] = skip_map
            self._write_json_dict(self.episode_progress_file, ep_store)
        return val

    def get_season_poster_file(self, movie_id: int, season: int) -> Path | None:
        """Return season-specific poster file if present, falling back to main show poster."""
        row = self.get_raw_movie_row(movie_id)
        if not row:
            return None
        try:
            seasons = json.loads(row["seasons_json"] or "[]")
        except Exception:
            seasons = []
        for s in seasons:
            if int(s.get("season", -1)) == int(season):
                sp = str(s.get("poster_path") or "")
                if sp and Path(sp).is_file():
                    return Path(sp)
        return self.get_or_build_poster(movie_id, "poster")

    def get_or_build_poster(self, movie_id: int, kind: str = "poster") -> Path | None:
        row = self.get_raw_movie_row(movie_id)
        if not row:
            return None
        field = "fanart_path" if kind == "fanart" else "poster_path"
        img_str = row[field] or row["poster_path"]
        if img_str and Path(img_str).is_file():
            return Path(img_str)

        video_str = row["primary_video_path"]
        if not video_str or not Path(video_str).is_file():
            return None
        key = hashlib.sha1(video_str.encode("utf-8")).hexdigest()
        out = self.thumbs_dir / f"{key}.jpg"
        if out.is_file():
            return out
        for seek in ("15", "2", "0"):
            proc = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", seek, "-i", video_str, "-frames:v", "1", "-vf", "scale=480:-1", str(out)],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and out.is_file() and out.stat().st_size > 100:
                return out
        return None

    def _collect_fanart_paths(self, movie_id: int) -> list[Path]:
        """Collect all landscape/fanart images for a movie in deterministic display order."""
        row = self.get_raw_movie_row(movie_id)
        if not row:
            return []

        raw_folder = Path(str(row["folder_path"] or ""))
        is_root_file = raw_folder.is_file()
        folder = raw_folder.parent if is_root_file else raw_folder
        primary_vp = Path(str(row["primary_video_path"] or ""))
        p_stem = primary_vp.stem.lower() if primary_vp.name else raw_folder.stem.lower()

        found: list[Path] = []
        seen: set[Path] = set()
        seen_hashes: set[bytes] = set()
        seen_sigs: list[tuple[int, tuple[int, int, int]]] = []

        def _compute_sig(p: Path) -> tuple[int, tuple[int, int, int]] | None:
            try:
                from PIL import Image

                with Image.open(p) as im:
                    small = im.convert("RGB").resize((9, 8), Image.Resampling.BILINEAR)
                    rgb_bytes = small.tobytes()
                    gray_bytes = small.convert("L").tobytes()
                val = 0
                for row_idx in range(8):
                    off = row_idx * 9
                    for col_idx in range(8):
                        if gray_bytes[off + col_idx] > gray_bytes[off + col_idx + 1]:
                            val |= 1 << (row_idx * 8 + col_idx)
                n_px = len(rgb_bytes) // 3 or 1
                mean_rgb = (
                    sum(rgb_bytes[0::3]) // n_px,
                    sum(rgb_bytes[1::3]) // n_px,
                    sum(rgb_bytes[2::3]) // n_px,
                )
                return val, mean_rgb
            except Exception:
                return None

        def _add_if_valid(p: Path) -> None:
            if not p.is_file() or p.suffix.lower() not in LANDSCAPE_IMAGE_EXTS:
                return
            try:
                rp = p.resolve()
            except OSError:
                rp = p
            if rp in seen:
                return
            try:
                sha = hashlib.sha1(p.read_bytes()).digest()
            except OSError:
                return
            if sha in seen_hashes:
                return
            sig = _compute_sig(p)
            if sig is not None:
                dhash, mean_rgb = sig
                if dhash.bit_count() >= 4:
                    for prev_dhash, prev_rgb in seen_sigs:
                        if prev_dhash.bit_count() < 4:
                            continue
                        rgb_diff = sum(abs(a - b) for a, b in zip(mean_rgb, prev_rgb))
                        if (dhash ^ prev_dhash).bit_count() <= 4 and rgb_diff <= 24:
                            return
                seen_sigs.append(sig)
            seen.add(rp)
            seen_hashes.add(sha)
            found.append(p)

        if row["fanart_path"]:
            _add_if_valid(Path(row["fanart_path"]))

        if folder.is_dir():
            # Root-file movies only match files sharing their own stem so sibling root movies don't mix
            entries = sorted(folder.iterdir(), key=lambda p: _natural_key(p.name))
            for item in entries:
                if not item.is_file() or item.suffix.lower() not in LANDSCAPE_IMAGE_EXTS:
                    continue
                low = item.name.lower()
                if is_root_file:
                    if low.startswith(f"{p_stem}-") and any(t in low for t in ("fanart", "landscape", "backdrop", "thumb", "banner")):
                        _add_if_valid(item)
                    continue
                if any(
                    low.startswith(pref)
                    for pref in ("fanart", "backdrop", "landscape", "banner", "thumb", f"{p_stem}-fanart", f"{p_stem}-landscape", f"{p_stem}-backdrop")
                ):
                    _add_if_valid(item)

            if not is_root_file:
                for sub_name in ("extrafanart", "backdrops", "fanart", "samples"):
                    sub_dir = folder / sub_name
                    if sub_dir.is_dir():
                        for img in sorted(sub_dir.iterdir(), key=lambda p: _natural_key(p.name)):
                            _add_if_valid(img)

                # Inspect remaining images inside folder for landscape orientation (width > height)
                poster_rp = None
                if row["poster_path"]:
                    try:
                        poster_rp = Path(row["poster_path"]).resolve()
                    except OSError:
                        pass
                for item in entries:
                    if not item.is_file() or item.suffix.lower() not in LANDSCAPE_IMAGE_EXTS:
                        continue
                    try:
                        rp = item.resolve()
                    except OSError:
                        rp = item
                    if rp in seen or (poster_rp and rp == poster_rp):
                        continue
                    low = item.name.lower()
                    if low in POSTER_NAMES or "-poster." in low or "-cover." in low:
                        continue
                    try:
                        from PIL import Image

                        with Image.open(item) as im:
                            w, h = im.size
                        if w > h * 1.15:
                            _add_if_valid(item)
                    except Exception:
                        continue

        if not found:
            fallback = self.get_or_build_poster(movie_id, "fanart")
            if fallback:
                _add_if_valid(fallback)
        return found

    def list_fanarts(self, movie_id: int) -> list[dict[str, Any]]:
        row = self.get_raw_movie_row(movie_id)
        if not row:
            return []
        ver = quote(str(row["updated_at"] or ""), safe="")
        paths = self._collect_fanart_paths(movie_id)
        return [
            {
                "index": idx,
                "name": p.name,
                "url": f"/api/v1/movies/{movie_id}/fanart?index={idx}&v={ver}",
            }
            for idx, p in enumerate(paths)
        ]

    def get_fanart_file(self, movie_id: int, index: int | None = None) -> Path | None:
        if index is None:
            return self.get_or_build_poster(movie_id, "fanart")
        paths = self._collect_fanart_paths(movie_id)
        if 0 <= index < len(paths):
            return paths[index]
        return self.get_or_build_poster(movie_id, "fanart")

    @staticmethod
    def _parse_ffprobe_fps(raw_rate: str) -> float:
        text = str(raw_rate or "").strip()
        if not text or text == "0/0":
            return 0.0
        if "/" in text:
            num, den = text.split("/", 1)
            try:
                d = float(den)
                return round(float(num) / d, 2) if d > 0 else 0.0
            except ValueError:
                return 0.0
        try:
            return round(float(text), 2)
        except ValueError:
            return 0.0

    def get_movie_mediainfo(self, movie_id: int, episode_index: int = 0) -> dict[str, Any] | None:
        """Probe detailed container, video, audio, and file metadata for a movie episode."""
        m = self.get_movie(movie_id)
        if not m:
            return None
        videos = m.get("videos") or []
        if episode_index < 0 or episode_index >= len(videos):
            return None

        vpath = Path(videos[episode_index]["path"])
        ext_container = vpath.suffix.lstrip(".").upper() or "VIDEO"
        base_info: dict[str, Any] = {
            "movie_id": movie_id,
            "episode_index": episode_index,
            "exists": vpath.is_file(),
            "path": str(vpath),
            "file_name": vpath.name,
            "container": ext_container,
            "file_size": int(videos[episode_index].get("size") or 0),
            "modified_at": "",
            "duration_sec": 0.0,
            "bitrate_kbps": 0.0,
            "width": 0,
            "height": 0,
            "resolution": "",
            "video": None,
            "audio": None,
            "audio_tracks": [],
            "subtitle_streams": [],
        }
        if not vpath.is_file():
            return base_info

        st = vpath.stat()
        cache_key = (str(vpath), int(st.st_mtime_ns), int(st.st_size))
        with self._lock:
            cached = self._mediainfo_cache.get(cache_key)
        if cached is not None:
            return {**cached, "movie_id": movie_id, "episode_index": episode_index}

        info: dict[str, Any] = {
            **base_info,
            "file_size": int(st.st_size),
            "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        }

        ffprobe_bin = shutil.which("ffprobe") or "ffprobe"
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(vpath),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                probe = json.loads(proc.stdout)
                fmt = probe.get("format") or {}
                if fmt.get("duration"):
                    info["duration_sec"] = round(float(fmt["duration"]), 2)
                if fmt.get("bit_rate"):
                    info["bitrate_kbps"] = round(float(fmt["bit_rate"]) / 1000.0, 1)

                video_stream: dict[str, Any] | None = None
                audio_tracks: list[dict[str, Any]] = []
                subtitle_streams: list[dict[str, Any]] = []

                for s in probe.get("streams") or []:
                    ctype = str(s.get("codec_type") or "").lower()
                    disp = s.get("disposition") or {}
                    if ctype == "video" and not disp.get("attached_pic") and video_stream is None:
                        w = int(s.get("width") or 0)
                        h = int(s.get("height") or 0)
                        transfer = str(s.get("color_transfer") or "").lower()
                        primaries = str(s.get("color_primaries") or "").lower()
                        pix_fmt = str(s.get("pix_fmt") or "")
                        is_hdr = transfer in {"smpte2084", "arib-std-b67"} or "2020" in primaries
                        bit_rate = round(float(s["bit_rate"]) / 1000.0, 1) if s.get("bit_rate") else info["bitrate_kbps"]
                        fps = self._parse_ffprobe_fps(s.get("avg_frame_rate") or s.get("r_frame_rate") or "")
                        video_stream = {
                            "codec": str(s.get("codec_name") or "").upper(),
                            "profile": str(s.get("profile") or ""),
                            "pix_fmt": pix_fmt,
                            "dynamic_range": "HDR" if is_hdr else "SDR",
                            "bit_depth": 10 if "10" in pix_fmt else 8,
                            "width": w,
                            "height": h,
                            "resolution": f"{w} x {h}" if w and h else "",
                            "fps": fps,
                            "bitrate_kbps": bit_rate,
                        }
                        info["width"] = w
                        info["height"] = h
                        info["resolution"] = f"{w} x {h}" if w and h else ""
                    elif ctype == "audio":
                        tags = s.get("tags") or {}
                        a_codec = str(s.get("codec_name") or "").upper()
                        audio_tracks.append(
                            {
                                "index": len(audio_tracks),
                                "stream_index": int(s.get("index", len(audio_tracks))),
                                "codec": a_codec,
                                "needs_remux": a_codec in BROWSER_INCOMPATIBLE_AUDIO_CODECS,
                                "channels": int(s.get("channels") or 0),
                                "channel_layout": str(s.get("channel_layout") or ""),
                                "sample_rate": int(s.get("sample_rate") or 0),
                                "bitrate_kbps": round(float(s["bit_rate"]) / 1000.0, 1) if s.get("bit_rate") else 0.0,
                                "language": str(tags.get("language") or ""),
                                "title": str(tags.get("title") or ""),
                            }
                        )
                    elif ctype == "subtitle":
                        tags = s.get("tags") or {}
                        subtitle_streams.append(
                            {
                                "index": len(subtitle_streams),
                                "stream_index": int(s.get("index", len(subtitle_streams))),
                                "codec": str(s.get("codec_name") or "").upper(),
                                "language": str(tags.get("language") or ""),
                                "title": str(tags.get("title") or ""),
                            }
                        )

                info["video"] = video_stream
                info["audio_tracks"] = audio_tracks
                info["audio"] = audio_tracks[0] if audio_tracks else None
                info["subtitle_streams"] = subtitle_streams
        except Exception as exc:
            logger.debug("ffprobe mediainfo failed for %s: %s", vpath, exc)

        with self._lock:
            if len(self._mediainfo_cache) >= 256:
                self._mediainfo_cache.clear()
            self._mediainfo_cache[cache_key] = info
        return info

    def set_user_marks(
        self,
        movie_id: int,
        *,
        liked: bool | None = None,
        watched: bool | None = None,
        user_rating: float | None = None,
    ) -> dict[str, Any] | None:
        """Update user preference marks: liked, manual watched flag, and personal rating (0-10)."""
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()
            if not row:
                return None

            sets: list[str] = []
            vals: list[Any] = []
            if liked is not None:
                sets.append("liked = ?")
                vals.append(1 if liked else 0)
            if user_rating is not None:
                clean_score = round(max(0.0, min(10.0, float(user_rating))), 1)
                sets.append("user_rating = ?")
                vals.append(clean_score)
            if sets:
                sets.append("updated_at = ?")
                vals.append(now)
                vals.append(movie_id)
                conn.execute(f"UPDATE movies SET {', '.join(sets)} WHERE movie_id = ?", tuple(vals))

            if watched is not None:
                wh = conn.execute("SELECT * FROM watch_history WHERE movie_id = ?", (movie_id,)).fetchone()
                if wh:
                    conn.execute(
                        "UPDATE watch_history SET completed = ?, last_watched_at = ? WHERE movie_id = ?",
                        (1 if watched else 0, now if watched else wh["last_watched_at"], movie_id),
                    )
                elif watched:
                    vpath = str(row["primary_video_path"] or "")
                    conn.execute(
                        """
                        INSERT INTO watch_history (movie_id, video_path, position_sec, duration_sec, completed, last_watched_at)
                        VALUES (?, ?, 0, 0, 1, ?)
                        """,
                        (movie_id, vpath, now),
                    )
        return self.get_movie(movie_id)

    def clear_scrape_metadata(self, movie_id: int, *, clear_artwork: bool = True) -> dict[str, Any] | None:
        """Remove wrongly scraped NFO/artwork metadata and restore original file-based title/info."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
                (movie_id,),
            ).fetchone()
            if not row:
                return None

            raw_folder = Path(str(row["folder_path"] or ""))
            lib_root = Path(str(row["lib_root"] or "")).resolve()
            primary_vp = Path(str(row["primary_video_path"] or ""))
            is_root_file = raw_folder.is_file() or (primary_vp.name != "" and raw_folder == primary_vp)
            folder = raw_folder.parent if is_root_file else raw_folder
            p_stem = primary_vp.stem if primary_vp.name else raw_folder.stem

            # Remove NFO files safely
            nfo_candidates: list[Path] = []
            if row["nfo_path"]:
                nfo_candidates.append(Path(row["nfo_path"]))
            if folder.is_dir():
                if p_stem:
                    nfo_candidates.append(folder / f"{p_stem}.nfo")
                if not is_root_file:
                    nfo_candidates.extend([folder / "movie.nfo", folder / "tvshow.nfo"])

            for np in nfo_candidates:
                try:
                    rp = np.resolve()
                    if np.is_file() and (lib_root in rp.parents or rp.parent == lib_root):
                        np.unlink()
                except OSError:
                    pass

            if clear_artwork:
                art_candidates: list[Path] = []
                for col in ("poster_path", "fanart_path"):
                    if row[col]:
                        art_candidates.append(Path(row[col]))
                if folder.is_dir():
                    if p_stem:
                        for suffix_tag in ("poster", "fanart"):
                            for ext in (".jpg", ".jpeg", ".png", ".webp"):
                                art_candidates.append(folder / f"{p_stem}-{suffix_tag}{ext}")
                        art_candidates.append(folder / f"{p_stem}.jpg")
                    if not is_root_file:
                        for cname in (*POSTER_NAMES, *FANART_NAMES):
                            art_candidates.append(folder / cname)
                for ap in art_candidates:
                    try:
                        rp = ap.resolve()
                        if ap.is_file() and (lib_root in rp.parents or rp.parent == lib_root):
                            ap.unlink()
                    except OSError:
                        pass

                # Also clear cached ffmpeg video-frame poster so it can rebuild cleanly if desired
                if row["primary_video_path"]:
                    vkey = hashlib.sha1(str(row["primary_video_path"]).encode("utf-8")).hexdigest()
                    cached_poster = self.thumbs_dir / f"{vkey}.jpg"
                    if cached_poster.is_file():
                        try:
                            cached_poster.unlink()
                        except OSError:
                            pass

            if is_root_file:
                raw_title = strip_ad_prefix(raw_folder.stem or primary_vp.stem) or str(movie_id)
                raw_year = re.search(r"\((\d{4})\)", raw_folder.stem).group(1) if re.search(r"\((\d{4})\)", raw_folder.stem) else ""
            else:
                raw_title = strip_ad_prefix(re.sub(r"\(\d{4}\)$", "", raw_folder.name).strip()) or strip_ad_prefix(primary_vp.stem) or raw_folder.name
                raw_year = re.search(r"\((\d{4})\)", raw_folder.name).group(1) if re.search(r"\((\d{4})\)", raw_folder.name) else ""

            now = _utc_now()
            conn.execute(
                """
                UPDATE movies SET
                    title = ?, original_title = '', year = ?, rating = 0, runtime_min = 0,
                    plot = '', genres_json = '[]', country = '', collection_name = '', director = '', actors_json = '[]',
                    poster_path = '', fanart_path = '', nfo_path = '', category_override = '',
                    updated_at = ?
                WHERE movie_id = ?
                """,
                (raw_title, raw_year, now, movie_id),
            )
        return self.get_movie(movie_id)

    def _actor_avatar_path(self, name: str) -> Path:
        key = hashlib.sha1(name.strip().encode("utf-8")).hexdigest()[:16]
        return self.actors_dir / f"{key}.jpg"

    def get_actor_avatar_file(self, name: str) -> Path | None:
        clean = name.strip()
        if not clean:
            return None
        p = self._actor_avatar_path(clean)
        if p.is_file() and p.stat().st_size > 100:
            return p
        legacy = self.legacy_actors_dir / p.name
        return legacy if legacy.is_file() and legacy.stat().st_size > 100 else None

    def _load_actors_cache(self) -> dict[str, dict[str, Any]]:
        if not self.actors_cache_file.is_file():
            return {}
        try:
            raw = json.loads(self.actors_cache_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_actors_cache(self, cache: dict[str, dict[str, Any]]) -> None:
        tmp = self.actors_cache_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.actors_cache_file)

    def get_actor_profile(
        self,
        name: str,
        *,
        exclude_jav: bool = False,
        include_remote: bool = True,
        tmdb_client: Any = None,
        proxy: str | None = None,
    ) -> dict[str, Any]:
        """Return actor/director bio, cached portrait URL, local works, and discoverable remote filmography."""
        clean_name = name.strip()
        if not clean_name:
            return {
                "name": "",
                "original_name": "",
                "biography": "",
                "birthday": "",
                "place_of_birth": "",
                "has_avatar": False,
                "avatar_url": "",
                "total_works": 0,
                "avg_rating": 0.0,
                "genres": [],
                "acted_movies": [],
                "directed_movies": [],
                "remote_works": [],
            }

        jav_guard = " AND LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'" if exclude_jav else ""
        like_pat = f"%{clean_name}%"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id
                WHERE (m.actors_json LIKE ? OR m.director LIKE ?){jav_guard}
                ORDER BY m.year DESC, m.rating DESC, m.movie_id DESC
                """,
                (like_pat, like_pat),
            ).fetchall()
            all_visible_titles = conn.execute(
                f"""
                SELECT m.movie_id, m.title, m.original_title, m.year
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE 1=1{jav_guard}
                """
            ).fetchall()

        acted: list[dict[str, Any]] = []
        directed: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        genre_counts: dict[str, int] = {}
        ratings: list[float] = []
        low_target = clean_name.lower()

        for r in rows:
            item = self._row_to_movie(r)
            in_actors = any(a.strip().lower() == low_target for a in item["actors"])
            in_dirs = any(d.strip().lower() == low_target for d in re.split(r"[,/]", item["director"] or "") if d.strip())
            if not in_actors and not in_dirs:
                continue
            if in_actors:
                acted.append(item)
            if in_dirs:
                directed.append(item)
            if item["movie_id"] not in seen_ids:
                seen_ids.add(item["movie_id"])
                if item["rating"] > 0:
                    ratings.append(float(item["rating"]))
                for g in item["genres"]:
                    genre_counts[g] = genre_counts.get(g, 0) + 1

        db_meta = self.get_scrape_cache("actor", clean_name.lower(), max_age_sec=14 * 86400)
        if isinstance(db_meta, dict) and db_meta:
            meta = dict(db_meta)
        else:
            with self._lock:
                cache = self._load_actors_cache()
                meta = dict(cache.get(clean_name) or {})

        avatar_file = self._actor_avatar_path(clean_name)
        legacy_avatar = self.legacy_actors_dir / avatar_file.name
        if not avatar_file.is_file() and legacy_avatar.is_file() and legacy_avatar.stat().st_size > 100:
            try:
                shutil.copy2(legacy_avatar, avatar_file)
            except OSError:
                pass
        cache_dirty = False
        if tmdb_client is not None and (not meta.get("fetched") or "person_id" not in meta):
            try:
                info = tmdb_client.search_person(clean_name)
                if info:
                    meta = {
                        **meta,
                        "fetched": True,
                        "person_id": info.get("person_id"),
                        "original_name": info.get("original_name") or "",
                        "biography": info.get("biography") or "",
                        "birthday": info.get("birthday") or "",
                        "place_of_birth": info.get("place_of_birth") or "",
                    }
                    purl = str(info.get("profile_url") or "")
                    if purl and not avatar_file.is_file():
                        try:
                            import httpx  # noqa: PLC0415

                            for px in ((proxy, None) if proxy else (None,)):
                                try:
                                    with httpx.Client(timeout=6.0, proxy=px, follow_redirects=True) as cli:
                                        resp = cli.get(purl)
                                        if resp.status_code == 200 and len(resp.content) > 200:
                                            avatar_file.write_bytes(resp.content)
                                            break
                                except Exception:
                                    continue
                        except Exception:
                            pass
                else:
                    meta = {**meta, "fetched": True, "person_id": None, "original_name": "", "biography": "", "birthday": "", "place_of_birth": ""}
                cache_dirty = True
            except Exception as exc:
                logger.debug("Actor lookup failed for %s: %s", clean_name, exc)

        remote_works_raw: list[dict[str, Any]] = []
        if include_remote and tmdb_client is not None and meta.get("person_id"):
            now_ts = time.time()
            cached_credits = meta.get("credits")
            credits_ts = float(meta.get("credits_ts") or 0)
            if isinstance(cached_credits, list) and int(meta.get("credits_v") or 0) == 2 and (now_ts - credits_ts) < 7 * 86400:
                remote_works_raw = cached_credits
            elif hasattr(tmdb_client, "get_person_credits"):
                try:
                    remote_works_raw = tmdb_client.get_person_credits(meta["person_id"], limit=36)
                    meta["credits"] = remote_works_raw
                    meta["credits_ts"] = now_ts
                    meta["credits_v"] = 2
                    cache_dirty = True
                except Exception as exc:
                    logger.debug("Actor credits lookup failed for %s: %s", clean_name, exc)

        if cache_dirty:
            self.set_scrape_cache("actor", clean_name.lower(), meta, query_norm=clean_name.lower(), source="tmdb")
            with self._lock:
                cache = self._load_actors_cache()
                cache[clean_name] = meta
                self._save_actors_cache(cache)

        def _norm_t(val: str) -> str:
            return re.sub(r"[\W_]+", "", str(val or "").lower())

        local_title_map: dict[str, int] = {}
        for vr in all_visible_titles:
            for cand_title in (vr["title"], vr["original_title"]):
                nt = _norm_t(cand_title)
                if nt:
                    local_title_map.setdefault(nt, int(vr["movie_id"]))

        remote_works: list[dict[str, Any]] = []
        for rw in remote_works_raw:
            matched_id = None
            for cand_title in (rw.get("title", ""), rw.get("original_title", "")):
                nt = _norm_t(cand_title)
                if nt and nt in local_title_map:
                    matched_id = local_title_map[nt]
                    break
            remote_works.append({
                **rw,
                "in_library": matched_id is not None,
                "local_movie_id": matched_id,
            })

        has_avatar = avatar_file.is_file() and avatar_file.stat().st_size > 100
        top_genres = [k for k, _ in sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]]
        return {
            "name": clean_name,
            "person_id": meta.get("person_id"),
            "original_name": str(meta.get("original_name") or ""),
            "biography": str(meta.get("biography") or ""),
            "birthday": str(meta.get("birthday") or ""),
            "place_of_birth": str(meta.get("place_of_birth") or ""),
            "has_avatar": has_avatar,
            "avatar_url": f"/api/v1/movies/actor/avatar?name={quote(clean_name)}" if has_avatar else "",
            "total_works": len(seen_ids),
            "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else 0.0,
            "genres": top_genres,
            "acted_movies": acted,
            "directed_movies": directed,
            "remote_works": remote_works,
        }

    def clean_movie_filenames(self, movie_id: int) -> dict[str, Any] | None:
        """Strip ad/domain prefixes from video filenames (and matching subtitles/sidecars) on disk."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
                (movie_id,),
            ).fetchone()
            if not row:
                return None

            lib_root = Path(str(row["lib_root"] or "")).resolve()
            raw_folder = Path(str(row["folder_path"] or ""))
            videos = json.loads(row["video_files_json"] or "[]")
            if not videos:
                return {"renamed_count": 0, "movie": self.get_movie(movie_id)}

            is_root_file = raw_folder.is_file() or (
                len(videos) == 1 and str(raw_folder) == str(videos[0].get("path") or "")
            )
            renamed_count = 0
            new_videos: list[dict[str, Any]] = []
            new_folder_path = str(row["folder_path"])
            new_poster = str(row["poster_path"] or "")
            new_fanart = str(row["fanart_path"] or "")
            new_nfo = str(row["nfo_path"] or "")
            old_to_new: dict[str, str] = {}

            for v in videos:
                vp = Path(str(v.get("path") or ""))
                if not vp.is_file():
                    new_videos.append(v)
                    continue
                try:
                    rvp = vp.resolve()
                    if lib_root not in rvp.parents and rvp.parent != lib_root:
                        new_videos.append(v)
                        continue
                except OSError:
                    new_videos.append(v)
                    continue

                clean_name = suggest_clean_video_filename(vp.name)
                if clean_name == vp.name or not clean_name:
                    new_videos.append(v)
                    continue

                dst_vp = vp.parent / clean_name
                if dst_vp.exists():
                    new_videos.append(v)
                    continue

                old_stem = vp.stem
                new_stem = dst_vp.stem
                vp.rename(dst_vp)
                renamed_count += 1
                old_to_new[str(vp)] = str(dst_vp)
                new_videos.append({**v, "name": dst_vp.name, "path": str(dst_vp), "size": int(v.get("size") or 0)})

                # Rename companion subtitles and root-file sidecars sharing the old stem
                for sibling in list(dst_vp.parent.iterdir()):
                    if not sibling.is_file() or sibling == dst_vp:
                        continue
                    sib_low = sibling.name.lower()
                    if not sib_low.startswith(old_stem.lower()):
                        continue
                    ext_low = sibling.suffix.lower()
                    if ext_low in SUBTITLE_CLEAN_EXTS or (
                        is_root_file and (ext_low == ".nfo" or ext_low in LANDSCAPE_IMAGE_EXTS)
                    ):
                        tail = sibling.stem[len(old_stem) :]
                        dst_sib = dst_vp.parent / f"{new_stem}{tail}{sibling.suffix}"
                        if not dst_sib.exists():
                            try:
                                sibling.rename(dst_sib)
                                if str(sibling) == new_poster:
                                    new_poster = str(dst_sib)
                                if str(sibling) == new_fanart:
                                    new_fanart = str(dst_sib)
                                if str(sibling) == new_nfo:
                                    new_nfo = str(dst_sib)
                            except OSError:
                                pass

                if is_root_file and str(vp) == str(raw_folder):
                    new_folder_path = str(dst_vp)

            if renamed_count > 0:
                primary_vp = new_videos[0]["path"]
                now = _utc_now()
                clean_title = str(row["title"] or "")
                if not new_nfo:
                    clean_title = strip_ad_prefix(clean_title) or Path(primary_vp).stem

                conn.execute(
                    """
                    UPDATE movies SET
                        folder_path = ?, title = ?, video_files_json = ?, primary_video_path = ?,
                        poster_path = ?, fanart_path = ?, nfo_path = ?, updated_at = ?
                    WHERE movie_id = ?
                    """,
                    (
                        new_folder_path,
                        clean_title,
                        json.dumps(new_videos, ensure_ascii=False),
                        primary_vp,
                        new_poster,
                        new_fanart,
                        new_nfo,
                        now,
                        movie_id,
                    ),
                )
                for old_p, new_p in old_to_new.items():
                    conn.execute(
                        "UPDATE watch_history SET video_path = ? WHERE movie_id = ? AND video_path = ?",
                        (new_p, movie_id, old_p),
                    )
                    conn.execute(
                        "UPDATE playlist_items SET video_path = ? WHERE media_kind = 'movie' AND media_id = ? AND video_path = ?",
                        (new_p, movie_id, old_p),
                    )
        return {"renamed_count": renamed_count, "movie": self.get_movie(movie_id)}

    # ================= Search History & Active Movie Downloads =================

    def _read_json_list(self, path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        except Exception:
            return []

    def _write_json_list(self, path: Path, items: list[dict[str, Any]]) -> None:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def list_search_history(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_json_list(self.search_history_file)
        if exclude_jav:
            items = [x for x in items if str(x.get("search_type") or "").lower() != "jav"]
        return items

    def record_search_history(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        q = str(entry.get("query") or "").strip()
        if not q:
            return self.list_search_history()
        stype = str(entry.get("search_type") or "movie").lower()
        key = f"{stype}:{q.lower()}"
        now = _utc_now()
        clean_entry = {
            "id": str(entry.get("id") or hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]),
            "query": q,
            "search_type": stype,
            "result_count": int(entry.get("result_count") or len(entry.get("results") or [])),
            "meta": entry.get("meta") or {},
            "results": list(entry.get("results") or [])[:15],
            "searched_at": str(entry.get("searched_at") or now),
        }
        with self._lock:
            items = self._read_json_list(self.search_history_file)
            items = [x for x in items if f"{str(x.get('search_type') or 'movie').lower()}:{str(x.get('query') or '').strip().lower()}" != key]
            items.insert(0, clean_entry)
            items = items[:30]
            self._write_json_list(self.search_history_file, items)
        return items

    def delete_search_history(self, entry_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            if not entry_id:
                self._write_json_list(self.search_history_file, [])
                return []
            items = [x for x in self._read_json_list(self.search_history_file) if str(x.get("id") or "") != entry_id]
            self._write_json_list(self.search_history_file, items)
            return items

    def upsert_movie_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "").strip() or "未知下载任务"
        dl_id = str(payload.get("id") or payload.get("gid") or hashlib.sha1(title.encode("utf-8")).hexdigest()[:12])
        now = _utc_now()
        item = {
            "id": dl_id,
            "title": title,
            "original_title": str(payload.get("original_title") or ""),
            "poster_url": str(payload.get("poster_url") or ""),
            "year": str(payload.get("year") or ""),
            "media_type": str(payload.get("media_type") or "movie"),
            "category": str(payload.get("category") or "movie"),
            "gid": str(payload.get("gid") or ""),
            "info_hash": str(payload.get("info_hash") or "").upper(),
            "save_dir": str(payload.get("save_dir") or ""),
            "client": str(payload.get("client") or "aria2"),
            "status": str(payload.get("status") or "downloading"),
            "progress": float(payload.get("progress") or 0.0),
            "speed_str": str(payload.get("speed_str") or "准备中"),
            "size_done": str(payload.get("size_done") or "0 B"),
            "size_total": str(payload.get("size_total") or ""),
            "started_at": str(payload.get("started_at") or now),
            "updated_at": now,
        }
        with self._lock:
            items = self._read_json_list(self.downloads_file)
            items = [x for x in items if str(x.get("id") or "") != dl_id and (not item["gid"] or str(x.get("gid") or "") != item["gid"])]
            items.insert(0, item)
            self._write_json_list(self.downloads_file, items[:40])
        return item

    def list_movie_downloads(self, *, exclude_jav: bool = False, hub_base_url: str = "") -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_json_list(self.downloads_file)
        if exclude_jav:
            items = [x for x in items if str(x.get("category") or "").lower() != "jav"]

        live_tasks: list[dict[str, Any]] = []
        base = str(hub_base_url or "").strip().rstrip("/")
        if base:
            try:
                import httpx  # noqa: PLC0415

                with httpx.Client(timeout=1.8) as cli:
                    try:
                        r = cli.get(f"{base}/api/tasks")
                        if r.status_code == 200:
                            data = r.json()
                            for bucket in ("active", "waiting", "stopped"):
                                for t in data.get(bucket) or []:
                                    if isinstance(t, dict):
                                        live_tasks.append({**t, "_client": "aria2", "_bucket": bucket})
                    except Exception:
                        pass
                    try:
                        rq = cli.get(f"{base}/api/qb_tasks")
                        if rq.status_code == 200:
                            qdata = rq.json()
                            for t in qdata.get("tasks") or []:
                                if isinstance(t, dict):
                                    live_tasks.append({**t, "_client": "qb", "_bucket": str(t.get("status") or "")})
                    except Exception:
                        pass
            except Exception:
                pass

        adopted: list[dict[str, Any]] = []
        if live_tasks:
            by_gid = {str(t.get("gid") or ""): t for t in live_tasks if t.get("gid")}
            by_hash = {str(t.get("hash") or "").upper(): t for t in live_tasks if t.get("hash")}
            matched_live_ids: set[int] = set()
            changed = False
            for dl in items:
                matched = by_gid.get(str(dl.get("gid") or ""))
                if not matched and dl.get("info_hash"):
                    matched = by_hash.get(str(dl["info_hash"]).upper())
                if not matched and dl.get("title"):
                    low_t = str(dl["title"]).lower()
                    matched = next(
                        (
                            t
                            for t in live_tasks
                            if low_t[:10] in str(t.get("name") or "").lower()
                            or str(t.get("name") or "").lower()[:10] in low_t
                        ),
                        None,
                    )
                if matched:
                    matched_live_ids.add(id(matched))
                    st_raw = str(matched.get("status") or "").lower()
                    new_status = (
                        "completed"
                        if st_raw == "complete"
                        else ("paused" if st_raw == "paused" else ("error" if st_raw == "error" else "downloading"))
                    )
                    prog = float(matched.get("progress") or dl.get("progress") or 0.0)
                    if (
                        dl.get("progress") != prog
                        or dl.get("status") != new_status
                        or dl.get("speed_str") != matched.get("speed_str", "")
                    ):
                        dl["progress"] = prog
                        dl["status"] = new_status
                        dl["speed_str"] = str(matched.get("speed_str") or dl.get("speed_str") or "")
                        dl["size_done"] = str(matched.get("size_done") or dl.get("size_done") or "")
                        dl["size_total"] = str(matched.get("size_total") or dl.get("size_total") or "")
                        dl["updated_at"] = _utc_now()
                        changed = True
            if changed:
                with self._lock:
                    full = self._read_json_list(self.downloads_file)
                    upd_map = {str(x.get("id")): x for x in items}
                    self._write_json_list(self.downloads_file, [upd_map.get(str(x.get("id")), x) for x in full])

            # Auto-adopt active/waiting/paused external tasks started directly in 8090 or qBittorrent
            for t in live_tasks:
                if id(t) in matched_live_ids:
                    continue
                st_raw = str(t.get("status") or "").lower()
                bucket = str(t.get("_bucket") or "").lower()
                if bucket == "stopped" or st_raw in ("complete", "completed", "removed", "error"):
                    continue
                t_name = str(t.get("name") or "").strip()
                if not t_name:
                    continue
                t_cat = str(t.get("category") or "").lower()
                if exclude_jav and (t_cat == "jav" or "jav" in str(t.get("save_path") or "").lower() or parse_jav_code(t_name)):
                    continue
                client_tag = str(t.get("_client") or "aria2")
                uid = str(t.get("gid") or t.get("hash") or hashlib.sha1(t_name.encode("utf-8")).hexdigest()[:10])
                adopted.append({
                    "id": f"live_{client_tag}_{uid}",
                    "title": strip_ad_prefix(t_name),
                    "original_title": t_name,
                    "poster_url": "",
                    "year": "",
                    "media_type": "movie",
                    "category": "jav" if t_cat == "jav" else "movie",
                    "gid": str(t.get("gid") or ""),
                    "info_hash": str(t.get("hash") or "").upper(),
                    "save_dir": str(t.get("save_path") or ""),
                    "client": client_tag,
                    "status": "paused" if st_raw == "paused" else "downloading",
                    "progress": float(t.get("progress") or 0.0),
                    "speed_str": str(t.get("speed_str") or ("qB 下载中" if client_tag == "qb" else "下载中")),
                    "size_done": str(t.get("size_done") or "0 B"),
                    "size_total": str(t.get("size_total") or ""),
                    "auto_discovered": True,
                })
        return items + adopted

    def remove_movie_download(self, dl_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            if not dl_id:
                self._write_json_list(self.downloads_file, [])
                return []
            items = [x for x in self._read_json_list(self.downloads_file) if str(x.get("id") or "") != dl_id]
            self._write_json_list(self.downloads_file, items)
            return items

    # ================= Dict JSON Helpers, Watchlist, Merges, Episode Meta, Discover & Missing Parts =================

    def _read_json_dict(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _write_json_dict(self, path: Path, data: dict[str, Any]) -> None:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    # --- Watchlist (想看清单) ---

    def list_watchlist(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_json_list(self.watchlist_file)
        if exclude_jav:
            items = [x for x in items if str(x.get("media_type") or "").lower() != "jav"]
        return items

    def add_watchlist_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise ValueError("片名不能为空")
        mtype = str(payload.get("media_type") or "movie").strip().lower()
        tmdb_id = int(payload.get("tmdb_id") or 0)
        wid = str(payload.get("id") or (f"tmdb_{mtype}_{tmdb_id}" if tmdb_id > 0 else hashlib.sha1(f"{mtype}:{title.lower()}".encode("utf-8")).hexdigest()[:12]))
        now = _utc_now()
        item = {
            "id": wid,
            "tmdb_id": tmdb_id,
            "media_type": mtype,
            "title": title,
            "original_title": str(payload.get("original_title") or "").strip(),
            "year": str(payload.get("year") or "").strip(),
            "rating": float(payload.get("rating") or 0.0),
            "poster_url": str(payload.get("poster_url") or "").strip(),
            "overview": str(payload.get("overview") or "").strip(),
            "added_at": str(payload.get("added_at") or now),
        }
        with self._lock:
            items = self._read_json_list(self.watchlist_file)
            items = [x for x in items if str(x.get("id") or "") != wid]
            items.insert(0, item)
            self._write_json_list(self.watchlist_file, items[:200])
        return item

    def remove_watchlist_item(self, item_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = [x for x in self._read_json_list(self.watchlist_file) if str(x.get("id") or "") != item_id]
            self._write_json_list(self.watchlist_file, items)
            return items

    # --- Manual Cross-Folder Show Merge ---

    def list_movie_merges(self) -> dict[str, list[str]]:
        with self._lock:
            raw = self._read_json_dict(self.movie_merges_file)
        return {str(k): [str(x) for x in v] for k, v in raw.items() if isinstance(v, list) and v}

    def merge_movies(self, primary_id: int, secondary_ids: list[int]) -> dict[str, Any]:
        primary = self.get_raw_movie_row(primary_id)
        if not primary:
            raise FileNotFoundError("主作品不存在")
        prim_path = str(primary["folder_path"])
        sec_paths: list[str] = []
        for sid in secondary_ids:
            if int(sid) == int(primary_id):
                continue
            srow = self.get_raw_movie_row(int(sid))
            if srow and str(srow["folder_path"]) != prim_path:
                sec_paths.append(str(srow["folder_path"]))
        if not sec_paths:
            raise ValueError("请选择至少一部不同的作品进行合并")
        with self._lock:
            merges = self._read_json_dict(self.movie_merges_file)
            existing = list(merges.get(prim_path) or [])
            for sp in sec_paths:
                if sp not in existing:
                    existing.append(sp)
                # Fold any transitive merges from secondary into primary
                if sp in merges and isinstance(merges[sp], list):
                    for sub_sp in merges.pop(sp):
                        if sub_sp != prim_path and sub_sp not in existing:
                            existing.append(sub_sp)
            merges[prim_path] = existing
            self._write_json_dict(self.movie_merges_file, merges)
        scan = self.rescan(library_id=str(primary["library_id"]))
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT movie_id FROM movies WHERE folder_path = ?", (prim_path,)).fetchone()
            new_mid = int(row["movie_id"]) if row else primary_id
        return {"ok": True, "movie": self.get_movie(new_mid), "rescan": scan}

    def unmerge_movie(self, primary_id: int) -> dict[str, Any]:
        primary = self.get_raw_movie_row(primary_id)
        if not primary:
            raise FileNotFoundError("主作品不存在")
        prim_path = str(primary["folder_path"])
        with self._lock:
            merges = self._read_json_dict(self.movie_merges_file)
            removed = merges.pop(prim_path, None)
            if removed is not None:
                self._write_json_dict(self.movie_merges_file, merges)
        scan = self.rescan(library_id=str(primary["library_id"]))
        return {"ok": True, "unmerged": bool(removed), "rescan": scan}

    # --- TMDB Episode Titles / Stills / Overviews ---

    def get_episode_metadata(
        self,
        movie_id: int,
        season: int = 1,
        *,
        tmdb_client: Any = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        movie = self.get_movie(movie_id)
        if not movie:
            raise FileNotFoundError("影片不存在")
        s_num = int(season)
        # Key by normalized title + season so rescanning or re-matching shares cached series episode metadata
        t_norm = re.sub(r"[\W_]+", "", str(movie.get("title") or "").lower()) or str(movie_id)
        cache_key = f"{t_norm}:s{s_num}"
        if not refresh:
            cached = self.get_scrape_cache("episodes", cache_key, max_age_sec=30 * 86400)
            if isinstance(cached, dict) and cached.get("episodes"):
                return {**cached, "movie_id": movie_id, "from_cache": True}
            # Fallback to legacy JSON cache
            with self._lock:
                legacy_cache = self._read_json_dict(self.episode_meta_cache_file)
                legacy_hit = legacy_cache.get(f"{movie_id}:s{s_num}")
            if isinstance(legacy_hit, dict) and legacy_hit.get("episodes"):
                self.set_scrape_cache("episodes", cache_key, legacy_hit, query_norm=t_norm, source="tmdb")
                return {**legacy_hit, "movie_id": movie_id, "from_cache": True}
        if tmdb_client is None:
            return {"movie_id": movie_id, "season": s_num, "tmdb_id": 0, "episodes": []}

        # Find TMDB TV ID via title/original_title
        tv_id = 0
        for q in (movie.get("title"), movie.get("original_title")):
            q_clean = str(q or "").strip()
            if not q_clean:
                continue
            cands = tmdb_client.search(q_clean, year=str(movie.get("year") or ""), endpoint="tv", limit=3)
            if not cands:
                cands = tmdb_client.search(q_clean, year="", endpoint="tv", limit=3)
            if cands and cands[0].get("source_id"):
                tv_id = int(cands[0]["source_id"])
                break
        if not tv_id:
            return {"movie_id": movie_id, "season": s_num, "tmdb_id": 0, "episodes": []}

        eps = tmdb_client.get_tv_season_episodes(tv_id, s_num)
        payload = {
            "movie_id": movie_id,
            "season": s_num,
            "tmdb_id": tv_id,
            "episodes": eps,
            "fetched_at": _utc_now(),
        }
        if eps:
            self.set_scrape_cache("episodes", cache_key, payload, query_norm=t_norm, source="tmdb")
        return {**payload, "from_cache": False}

    # --- Library Cross-Reference Helper ---

    def _local_title_index(self, *, exclude_jav: bool = False) -> dict[str, int]:
        jav_guard = " AND LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'" if exclude_jav else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT m.movie_id, m.title, m.original_title FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE 1=1{jav_guard}"
            ).fetchall()
        idx: dict[str, int] = {}
        for r in rows:
            mid = int(r["movie_id"])
            for field in (r["title"], r["original_title"]):
                norm = re.sub(r"[\s:：·\-—!！?？,，.。'\"()（）【】\[\]]+", "", str(field or "").lower())
                if len(norm) >= 2:
                    idx.setdefault(norm, mid)
        return idx

    @staticmethod
    def _match_in_local(title: str, orig_title: str, local_idx: dict[str, int]) -> int | None:
        for t in (title, orig_title):
            norm = re.sub(r"[\s:：·\-—!！?？,，.。'\"()（）【】\[\]]+", "", str(t or "").lower())
            if len(norm) >= 2 and norm in local_idx:
                return local_idx[norm]
        return None

    # --- TMDB Discover / Trending Feed ---

    def get_discover_feed(
        self,
        kind: str = "trending",
        page: int = 1,
        *,
        exclude_jav: bool = False,
        tmdb_client: Any = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        cache_key = f"{kind}:p{page}"
        items: list[dict[str, Any]] = []
        from_cache = False
        if not refresh:
            cached = self.get_scrape_cache("discover", cache_key, max_age_sec=6 * 3600)
            if isinstance(cached, list) and cached:
                items = cached
                from_cache = True
        if not items and tmdb_client:
            items = tmdb_client.get_discover_list(kind=kind, page=page)
            if items:
                self.set_scrape_cache("discover", cache_key, items, query_norm=cache_key, source="tmdb")
        local_idx = self._local_title_index(exclude_jav=exclude_jav)
        wl_ids = {int(x.get("tmdb_id") or 0) for x in self.list_watchlist(exclude_jav=exclude_jav) if x.get("tmdb_id")}
        enriched = []
        for it in items:
            mid = self._match_in_local(it.get("title", ""), it.get("original_title", ""), local_idx)
            tid = int(it.get("tmdb_id") or 0)
            enriched.append({
                **it,
                "in_library": mid is not None,
                "local_movie_id": mid,
                "in_watchlist": tid in wl_ids if tid > 0 else False,
            })
        return {"kind": kind, "page": page, "items": enriched, "from_cache": from_cache}

    # --- Collection Missing-Parts Detector ---

    def get_collection_missing(
        self,
        collection_name: str,
        *,
        exclude_jav: bool = False,
        tmdb_client: Any = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        cname = str(collection_name or "").strip()
        if not cname:
            return {"collection_name": "", "total_parts": 0, "owned_count": 0, "owned": [], "missing": []}

        local_idx = self._local_title_index(exclude_jav=exclude_jav)
        wl_ids = {int(x.get("tmdb_id") or 0) for x in self.list_watchlist(exclude_jav=exclude_jav) if x.get("tmdb_id")}

        cache_key = cname.lower()
        parts: list[dict[str, Any]] = []
        overview = ""
        backdrop_url = ""
        from_cache = False
        if not refresh:
            cached_coll = self.get_scrape_cache("collection", cache_key, max_age_sec=14 * 86400)
            if isinstance(cached_coll, dict) and cached_coll.get("parts"):
                overview = str(cached_coll.get("overview") or "")
                backdrop_url = str(cached_coll.get("backdrop_url") or "")
                parts = list(cached_coll.get("parts") or [])
                from_cache = True

        if not parts and tmdb_client:
            # Special case: Marvel MCU has multiple TMDB sub-collections; query key MCU anchor collections
            if cname == "漫威系列":
                seen_tids: set[int] = set()
                for sub_q in ("复仇者联盟", "钢铁侠", "美国队长", "雷神", "银河护卫队", "蜘蛛侠", "奇异博士"):
                    coll = tmdb_client.search_collection(sub_q)
                    if coll:
                        for p in coll.get("parts") or []:
                            tid = int(p.get("tmdb_id") or 0)
                            if tid and tid not in seen_tids:
                                seen_tids.add(tid)
                                parts.append(p)
                parts.sort(key=lambda x: (x.get("year") or "9999", x.get("title") or ""))
            else:
                q_base = re.sub(r"(?:（系列）|\(系列\)|系列|合集|作品集)$", "", cname).strip()
                coll = tmdb_client.search_collection(cname) or (tmdb_client.search_collection(q_base) if q_base else None)
                if not coll:
                    # Fallback: inspect any local movie in this collection to discover its TMDB belongs_to_collection
                    local_res = self.list_movies(collection=cname, exclude_jav=exclude_jav, limit=5).get("movies", [])
                    for lm in local_res:
                        cands = tmdb_client.search(str(lm.get("title") or ""), year=str(lm.get("year") or ""), endpoint="movie", limit=2)
                        if cands and cands[0].get("source_id"):
                            det = tmdb_client.get_details(cands[0]["source_id"], media_type="movie")
                            btc = (det or {}).get("belongs_to_collection")
                            if isinstance(btc, dict) and btc.get("id"):
                                coll = tmdb_client.get_collection(int(btc["id"]))
                                if coll:
                                    break
                if coll:
                    overview = str(coll.get("overview") or "")
                    backdrop_url = str(coll.get("backdrop_url") or "")
                    parts = list(coll.get("parts") or [])
            if parts:
                self.set_scrape_cache(
                    "collection",
                    cache_key,
                    {"overview": overview, "backdrop_url": backdrop_url, "parts": parts},
                    query_norm=cache_key,
                    source="tmdb",
                )

        owned: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        for p in parts:
            mid = self._match_in_local(p.get("title", ""), p.get("original_title", ""), local_idx)
            tid = int(p.get("tmdb_id") or 0)
            entry = {
                **p,
                "in_library": mid is not None,
                "local_movie_id": mid,
                "in_watchlist": tid in wl_ids if tid > 0 else False,
            }
            if mid is not None:
                owned.append(entry)
            else:
                missing.append(entry)
        return {
            "collection_name": cname,
            "overview": overview,
            "backdrop_url": backdrop_url,
            "total_parts": len(parts),
            "owned_count": len(owned),
            "owned": owned,
            "missing": missing,
            "from_cache": from_cache,
        }

    # ================= Unified SQLite Scrape Cache & Scrape History =================

    @staticmethod
    def _parse_iso_ts(raw: str) -> float:
        try:
            dt = datetime.fromisoformat(str(raw or "").replace("Z", "+00:00"))
            return dt.timestamp()
        except Exception:
            return 0.0

    def get_scrape_cache(self, cache_kind: str, cache_key: str, *, max_age_sec: int = 7 * 86400) -> Any | None:
        ck = str(cache_kind or "").strip()
        key = str(cache_key or "").strip()
        if not ck or not key:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, updated_at FROM scrape_cache WHERE cache_kind = ? AND cache_key = ?",
                (ck, key),
            ).fetchone()
            if not row:
                return None
            if max_age_sec > 0:
                age = time.time() - self._parse_iso_ts(str(row["updated_at"] or ""))
                if age > max_age_sec:
                    return None
            conn.execute(
                "UPDATE scrape_cache SET hit_count = hit_count + 1 WHERE cache_kind = ? AND cache_key = ?",
                (ck, key),
            )
            try:
                return json.loads(row["payload_json"])
            except Exception:
                return None

    def set_scrape_cache(
        self,
        cache_kind: str,
        cache_key: str,
        payload: Any,
        *,
        query_norm: str = "",
        source: str = "auto",
    ) -> None:
        ck = str(cache_kind or "").strip()
        key = str(cache_key or "").strip()
        if not ck or not key:
            return
        now = _utc_now()
        payload_text = json.dumps(payload, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scrape_cache (cache_kind, cache_key, query_norm, source, payload_json, hit_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(cache_kind, cache_key) DO UPDATE SET
                    query_norm = excluded.query_norm,
                    source = excluded.source,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (ck, key, query_norm[:200], source[:40], payload_text, now, now),
            )

    def get_scrape_cache_stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            kind_rows = conn.execute(
                """
                SELECT cache_kind, COUNT(*) AS entries, COALESCE(SUM(hit_count), 0) AS hits
                FROM scrape_cache
                GROUP BY cache_kind
                """
            ).fetchall()
            hist_count = int(conn.execute("SELECT COUNT(*) FROM scrape_history").fetchone()[0] or 0)
            race_count = int(conn.execute("SELECT COUNT(*) FROM download_races").fetchone()[0] or 0)

        def _dir_stats(p: Path) -> dict[str, Any]:
            cnt = 0
            total_b = 0
            if p.is_dir():
                for root_d, _, files in os.walk(p):
                    for fn in files:
                        fp = Path(root_d) / fn
                        try:
                            st = fp.stat()
                            cnt += 1
                            total_b += int(st.st_size)
                        except OSError:
                            pass
            return {"path": str(p), "file_count": cnt, "total_bytes": total_b}

        by_kind = {
            str(r["cache_kind"]): {"entries": int(r["entries"] or 0), "hits": int(r["hits"] or 0)}
            for r in kind_rows
        }
        return {
            "total_cache_entries": sum(v["entries"] for v in by_kind.values()),
            "total_cache_hits": sum(v["hits"] for v in by_kind.values()),
            "by_kind": by_kind,
            "history_count": hist_count,
            "race_count": race_count,
            "media_cache": _dir_stats(self.media_cache_dir),
            "replaced_backup": _dir_stats(self.replaced_backup_dir),
        }

    def clear_scrape_cache(self, *, cache_kind: str = "", clear_assets: bool = False) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            if cache_kind.strip():
                cur = conn.execute("DELETE FROM scrape_cache WHERE cache_kind = ?", (cache_kind.strip(),))
            else:
                cur = conn.execute("DELETE FROM scrape_cache")
            deleted_rows = int(cur.rowcount or 0)
        removed_files = 0
        if clear_assets and self.media_cache_dir.is_dir():
            for sub in ("posters", "fanarts", "seasons"):
                sp = self.media_cache_dir / sub
                if sp.is_dir():
                    for f in list(sp.iterdir()):
                        if f.is_file():
                            try:
                                f.unlink()
                                removed_files += 1
                            except OSError:
                                pass
        return {"deleted_rows": deleted_rows, "removed_files": removed_files}

    def record_scrape_history(
        self,
        *,
        movie_id: int | None = None,
        folder_path: str = "",
        query: str = "",
        year: str = "",
        source: str = "auto",
        action: str = "search",
        matched_title: str = "",
        matched_source: str = "",
        matched_source_id: str = "",
        candidates: list[dict[str, Any]] | None = None,
        is_jav: bool = False,
    ) -> dict[str, Any]:
        clean_q = str(query or "").strip()
        now = _utc_now()
        compact_cands = [
            {
                "source": c.get("source", ""),
                "source_id": c.get("source_id", ""),
                "media_type": c.get("media_type", ""),
                "title": c.get("title", ""),
                "original_title": c.get("original_title", ""),
                "year": c.get("year", ""),
                "rating": c.get("rating", 0),
                "overview": str(c.get("overview") or "")[:240],
                "poster_url": c.get("poster_url", ""),
                "fanart_url": c.get("fanart_url", ""),
                "match_score": c.get("match_score", 0),
                "match_confidence": c.get("match_confidence", ""),
            }
            for c in (candidates or [])[:12]
            if isinstance(c, dict)
        ]
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scrape_history (
                    movie_id, folder_path, query, year, source, action,
                    matched_title, matched_source, matched_source_id,
                    candidate_count, candidates_json, is_jav, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(movie_id) if movie_id is not None else None,
                    str(folder_path or ""),
                    clean_q,
                    str(year or ""),
                    str(source or "auto"),
                    str(action or "search"),
                    str(matched_title or ""),
                    str(matched_source or ""),
                    str(matched_source_id or ""),
                    len(candidates or []),
                    json.dumps(compact_cands, ensure_ascii=False),
                    1 if is_jav else 0,
                    now,
                ),
            )
            hid = int(cur.lastrowid or 0)
            # Keep latest 500 records bounded cleanly
            conn.execute(
                """
                DELETE FROM scrape_history
                WHERE history_id NOT IN (
                    SELECT history_id FROM scrape_history ORDER BY history_id DESC LIMIT 500
                )
                """
            )
        return {
            "history_id": hid,
            "movie_id": movie_id,
            "folder_path": folder_path,
            "query": clean_q,
            "year": year,
            "source": source,
            "action": action,
            "matched_title": matched_title,
            "matched_source": matched_source,
            "matched_source_id": matched_source_id,
            "candidate_count": len(candidates or []),
            "candidates": compact_cands,
            "created_at": now,
        }

    def list_scrape_history(
        self,
        *,
        movie_id: int | None = None,
        query: str = "",
        exclude_jav: bool = False,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = ["1=1"]
        params: list[Any] = []
        if movie_id is not None:
            clauses.append("movie_id = ?")
            params.append(int(movie_id))
        if query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(query LIKE ? OR matched_title LIKE ? OR folder_path LIKE ?)")
            params.extend([like, like, like])
        if exclude_jav:
            clauses.append("is_jav = 0")
        params.append(max(1, min(200, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM scrape_history
                WHERE {' AND '.join(clauses)}
                ORDER BY history_id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                cands = json.loads(r["candidates_json"] or "[]")
            except Exception:
                cands = []
            out.append({
                "history_id": int(r["history_id"]),
                "movie_id": int(r["movie_id"]) if r["movie_id"] is not None else None,
                "folder_path": str(r["folder_path"] or ""),
                "query": str(r["query"] or ""),
                "year": str(r["year"] or ""),
                "source": str(r["source"] or "auto"),
                "action": str(r["action"] or "search"),
                "matched_title": str(r["matched_title"] or ""),
                "matched_source": str(r["matched_source"] or ""),
                "matched_source_id": str(r["matched_source_id"] or ""),
                "candidate_count": int(r["candidate_count"] or 0),
                "candidates": cands,
                "created_at": str(r["created_at"] or ""),
            })
        return out

    # ================= Multi-Source Parallel Download Racing & Safe Local Movie Replacement =================

    @staticmethod
    def _parse_speed_kbps(task: dict[str, Any]) -> float:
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

    @staticmethod
    def _discover_video_files(paths: list[str], fallback_dir: str = "") -> list[Path]:
        found: list[Path] = []
        seen: set[str] = set()

        def _add(p: Path) -> None:
            try:
                if not p.is_file():
                    return
                if p.suffix.lower() not in VIDEO_EXTS or p.name.startswith("."):
                    return
                if p.stat().st_size <= 0:
                    return
                key = str(p.resolve())
                if key not in seen:
                    seen.add(key)
                    found.append(p)
            except OSError:
                pass

        for raw in paths:
            if not raw:
                continue
            p = Path(raw)
            if p.is_file():
                _add(p)
            elif p.is_dir():
                for r, _, fnames in os.walk(p):
                    for fn in fnames:
                        _add(Path(r) / fn)

        if not found and fallback_dir:
            fdir = Path(fallback_dir)
            if fdir.is_dir():
                for r, _, fnames in os.walk(fdir):
                    for fn in fnames:
                        _add(Path(r) / fn)

        found.sort(key=lambda x: x.stat().st_size if x.is_file() else 0, reverse=True)
        return found

    def replace_movie_videos(self, movie_id: int, new_video_paths: list[str | Path]) -> dict[str, Any]:
        """Safely replace an existing movie's video file(s), backing up old files and preserving metadata & watch history."""
        valid_new = self._discover_video_files([str(p) for p in new_video_paths])
        if not valid_new:
            raise FileNotFoundError("未找到可用于替换的有效新视频文件")

        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT m.*, ml.root_path AS lib_root, ml.category AS lib_category FROM movies m "
                "JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
                (movie_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError("目标本地影片不存在")

            raw_folder = Path(str(row["folder_path"] or ""))
            old_videos = json.loads(row["video_files_json"] or "[]")
            is_root_file = raw_folder.is_file() or (
                len(old_videos) == 1 and str(raw_folder) == str(old_videos[0].get("path") or "")
            )
            target_dir = raw_folder.parent if is_root_file else raw_folder
            target_dir.mkdir(parents=True, exist_ok=True)

            ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_dir = self.replaced_backup_dir / f"movie_{movie_id}_{ts_tag}"
            backup_dir.mkdir(parents=True, exist_ok=True)

            # Step 1: Move existing video file(s) safely into replaced_backup/
            backed_up: list[str] = []
            old_primary_stem = Path(str(row["primary_video_path"] or "")).stem
            for ov in old_videos:
                op = Path(str(ov.get("path") or ""))
                if op.is_file():
                    dst_bak = backup_dir / op.name
                    if dst_bak.exists():
                        dst_bak = backup_dir / f"{op.stem}_{uuid.uuid4().hex[:6]}{op.suffix}"
                    shutil.move(str(op), str(dst_bak))
                    backed_up.append(str(dst_bak))

            # Step 2: Move new video file(s) into the movie's target folder
            placed_videos: list[dict[str, Any]] = []
            lib_cat = str(row["category_override"] or row["lib_category"] or "movie").lower()
            allow_bare = len(valid_new) > 1 or lib_cat in ("anime", "series", "tv")
            total_size = 0
            for src_vp in valid_new:
                dst_vp = target_dir / src_vp.name
                if dst_vp.exists() and dst_vp.resolve() != src_vp.resolve():
                    dst_vp = target_dir / f"{src_vp.stem}_{ts_tag}{src_vp.suffix}"
                if dst_vp.resolve() != src_vp.resolve():
                    shutil.move(str(src_vp), str(dst_vp))
                sz = int(dst_vp.stat().st_size)
                total_size += sz
                s_num, ep_num = _parse_episode_info(dst_vp.name, 1, allow_bare=allow_bare)
                placed_videos.append({
                    "name": dst_vp.name,
                    "path": str(dst_vp),
                    "size": sz,
                    "season": s_num,
                    "episode": ep_num,
                })

            placed_videos.sort(key=lambda v: (int(v.get("season") or 1), int(v.get("episode") or 99999), _natural_key(v["name"])))
            new_primary = placed_videos[0]["path"]
            new_primary_stem = Path(new_primary).stem
            new_folder_path = new_primary if (is_root_file and len(placed_videos) == 1) else str(target_dir)
            new_poster = str(row["poster_path"] or "")
            new_fanart = str(row["fanart_path"] or "")
            new_nfo = str(row["nfo_path"] or "")

            # Keep root-file sidecars (.nfo / -poster.jpg / -fanart.jpg) linked to the new video stem
            if is_root_file and old_primary_stem and new_primary_stem != old_primary_stem:
                for col_name, cur_val in (("nfo_path", new_nfo), ("poster_path", new_poster), ("fanart_path", new_fanart)):
                    if not cur_val:
                        continue
                    sp = Path(cur_val)
                    if sp.is_file() and sp.parent == target_dir and sp.stem.lower().startswith(old_primary_stem.lower()):
                        tail = sp.stem[len(old_primary_stem) :]
                        dst_sidecar = target_dir / f"{new_primary_stem}{tail}{sp.suffix}"
                        if not dst_sidecar.exists():
                            try:
                                sp.rename(dst_sidecar)
                                if col_name == "nfo_path":
                                    new_nfo = str(dst_sidecar)
                                elif col_name == "poster_path":
                                    new_poster = str(dst_sidecar)
                                else:
                                    new_fanart = str(dst_sidecar)
                            except OSError:
                                pass

            res_t, dyn_r, aud_s = self._extract_tech_specs(Path(new_primary), f"{row['title']} {Path(new_primary).name}")
            now = _utc_now()
            conn.execute(
                """
                UPDATE movies SET
                    folder_path = ?, video_files_json = ?, primary_video_path = ?, file_size = ?,
                    resolution_tier = ?, dynamic_range = ?, audio_spec = ?,
                    poster_path = ?, fanart_path = ?, nfo_path = ?, updated_at = ?
                WHERE movie_id = ?
                """,
                (
                    new_folder_path,
                    json.dumps(placed_videos, ensure_ascii=False),
                    new_primary,
                    total_size,
                    res_t,
                    dyn_r,
                    aud_s,
                    new_poster,
                    new_fanart,
                    new_nfo,
                    now,
                    movie_id,
                ),
            )
            conn.execute(
                "UPDATE watch_history SET video_path = ? WHERE movie_id = ?",
                (new_primary, movie_id),
            )

        return {
            "ok": True,
            "movie": self.get_movie(movie_id),
            "backup_dir": str(backup_dir),
            "backed_up_files": backed_up,
            "replaced_count": len(placed_videos),
        }

    def _serialize_race_row(self, row: sqlite3.Row) -> dict[str, Any]:
        def _jload(raw: str, default: Any) -> Any:
            try:
                return json.loads(raw or "")
            except Exception:
                return default

        return {
            "race_id": str(row["race_id"]),
            "title": str(row["title"]),
            "original_title": str(row["original_title"] or ""),
            "poster_url": str(row["poster_url"] or ""),
            "year": str(row["year"] or ""),
            "media_type": str(row["media_type"] or "movie"),
            "category": str(row["category"] or "movie"),
            "target_movie_id": int(row["target_movie_id"]) if row["target_movie_id"] is not None else None,
            "replace_mode": str(row["replace_mode"] or "none"),
            "concurrency": int(row["concurrency"] or 2),
            "min_speed_kbps": float(row["min_speed_kbps"] or 150.0),
            "stall_timeout_sec": int(row["stall_timeout_sec"] or 90),
            "auto_cancel_others": bool(row["auto_cancel_others"]),
            "status": str(row["status"] or "racing"),
            "winner_gid": str(row["winner_gid"] or ""),
            "winner_path": str(row["winner_path"] or ""),
            "backup_dir": str(row["backup_dir"] or ""),
            "candidates": _jload(row["candidates_json"], []),
            "active_tasks": _jload(row["active_tasks_json"], []),
            "logs": _jload(row["logs_json"], []),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    @staticmethod
    def _hub_push_candidate(
        hub_base_url: str,
        cand: dict[str, Any],
        save_dir: str,
        media_type: str = "movie",
        *,
        push_fn: Any = None,
    ) -> tuple[bool, str, str]:
        if push_fn is not None:
            return push_fn(cand, save_dir)
        base = str(hub_base_url or "").strip().rstrip("/")
        if not base:
            return False, "", "未配置 Media Hub 地址"
        try:
            import httpx  # noqa: PLC0415

            Path(save_dir).mkdir(parents=True, exist_ok=True)
            payload = {
                "magnet": str(cand.get("magnet") or ""),
                "torrent_url": str(cand.get("torrent_url") or ""),
                "title": str(cand.get("title") or ""),
                "dir": save_dir,
                "type": media_type or "movie",
                "size": str(cand.get("size") or ""),
                "seeders": int(cand.get("seeders") or 0),
                "resolution": str(cand.get("resolution") or ""),
                "source": str(cand.get("source") or ""),
                "hash": str(cand.get("hash") or ""),
                "tags": list(cand.get("tags") or []),
                "record_history": True,
            }
            with httpx.Client(timeout=10.0) as cli:
                r = cli.post(f"{base}/api/download", json=payload)
                data = r.json() if r.status_code == 200 else {}
            if data.get("success") and data.get("gid"):
                return True, str(data["gid"]), ""
            return False, "", str(data.get("error") or f"HTTP {r.status_code}")
        except Exception as exc:
            return False, "", str(exc)

    @staticmethod
    def _hub_cancel_gid(hub_base_url: str, gid: str, *, cancel_fn: Any = None) -> None:
        if not gid:
            return
        if cancel_fn is not None:
            cancel_fn(gid)
            return
        base = str(hub_base_url or "").strip().rstrip("/")
        if not base:
            return
        try:
            import httpx  # noqa: PLC0415

            with httpx.Client(timeout=4.0) as cli:
                for act in ("force_remove", "remove", "remove_result"):
                    try:
                        cli.post(f"{base}/api/task_action", json={"action": act, "gid": gid})
                    except Exception:
                        pass
        except Exception:
            pass

    @staticmethod
    def _hub_fetch_aria2_tasks(hub_base_url: str) -> list[dict[str, Any]]:
        base = str(hub_base_url or "").strip().rstrip("/")
        if not base:
            return []
        try:
            import httpx  # noqa: PLC0415

            with httpx.Client(timeout=2.5) as cli:
                r = cli.get(f"{base}/api/tasks")
                if r.status_code != 200:
                    return []
                data = r.json()
                out: list[dict[str, Any]] = []
                for bucket in ("active", "waiting", "stopped"):
                    for t in data.get(bucket) or []:
                        if isinstance(t, dict):
                            out.append({**t, "_bucket": bucket})
                return out
        except Exception:
            return []

    def create_download_race(
        self,
        payload: dict[str, Any],
        *,
        hub_base_url: str = "",
        push_fn: Any = None,
    ) -> dict[str, Any]:
        raw_cands = [c for c in (payload.get("candidates") or []) if isinstance(c, dict) and (c.get("magnet") or c.get("torrent_url"))]
        if not raw_cands:
            raise ValueError("请至少提供 1 条包含磁力或种子的候选片源")

        # Deduplicate candidates by hash or magnet
        dedup_cands: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for idx, c in enumerate(raw_cands):
            key = str(c.get("hash") or c.get("magnet") or c.get("torrent_url") or idx).strip().lower()
            if key in seen_keys:
                continue
            seen_keys.add(key)
            dedup_cands.append({
                "index": len(dedup_cands),
                "title": str(c.get("title") or payload.get("title") or f"候选源 #{len(dedup_cands) + 1}"),
                "magnet": str(c.get("magnet") or ""),
                "torrent_url": str(c.get("torrent_url") or ""),
                "size": str(c.get("size") or ""),
                "seeders": int(c.get("seeders") or 0),
                "resolution": str(c.get("resolution") or ""),
                "source": str(c.get("source") or ""),
                "hash": str(c.get("hash") or ""),
                "tags": list(c.get("tags") or []),
                "state": "queued",
            })

        race_id = f"race_{uuid.uuid4().hex[:10]}"
        title = str(payload.get("title") or dedup_cands[0]["title"]).strip()
        concurrency = max(1, min(4, int(payload.get("concurrency") or 2)))
        min_speed_kbps = max(10.0, float(payload.get("min_speed_kbps") or 150.0))
        stall_timeout_sec = max(20, int(payload.get("stall_timeout_sec") or 90))
        auto_cancel_others = bool(payload.get("auto_cancel_others", True))
        target_movie_id = int(payload["target_movie_id"]) if payload.get("target_movie_id") is not None else None
        replace_mode = str(payload.get("replace_mode") or ("manual" if target_movie_id is not None else "none")).strip().lower()
        if replace_mode not in ("none", "manual", "auto"):
            replace_mode = "manual" if target_movie_id is not None else "none"

        base_save_dir = str(payload.get("save_dir") or "").strip()
        if not base_save_dir:
            base_save_dir = str(self.media_cache_dir / "race_staging")
        now = _utc_now()

        active_tasks: list[dict[str, Any]] = []
        logs: list[str] = [f"[{now}] 🏁 启动多源竞速「{title}」（并发 {min(concurrency, len(dedup_cands))} 源，共 {len(dedup_cands)} 条候选）"]

        launched = 0
        for cand in dedup_cands:
            if launched >= concurrency:
                break
            slot_dir = str(Path(base_save_dir) / f"{race_id}_s{cand['index']}")
            ok, gid, err = self._hub_push_candidate(
                hub_base_url,
                cand,
                slot_dir,
                media_type=str(payload.get("media_type") or "movie"),
                push_fn=push_fn,
            )
            if ok and gid:
                cand["state"] = "active"
                active_tasks.append({
                    "gid": gid,
                    "candidate_index": cand["index"],
                    "title": cand["title"],
                    "magnet": cand["magnet"],
                    "size": cand["size"],
                    "seeders": cand["seeders"],
                    "resolution": cand["resolution"],
                    "source": cand["source"],
                    "save_dir": slot_dir,
                    "status": "downloading",
                    "progress": 0.0,
                    "speed_kbps": 0.0,
                    "speed_str": "准备中",
                    "size_done": "0 B",
                    "size_total": cand["size"],
                    "started_at": now,
                    "last_fast_at": now,
                    "completed_path": "",
                    "fail_reason": "",
                })
                launched += 1
                logs.append(f"[{now}] ▶️ 已启动源 #{cand['index'] + 1} (GID {gid[:8]}): {cand['title'][:60]}")
            else:
                cand["state"] = "failed"
                logs.append(f"[{now}] ⚠️ 源 #{cand['index'] + 1} 推入失败: {err}")

        if not active_tasks:
            raise RuntimeError("所有候选片源均推送下载失败，请检查 Media Hub / Aria2 服务状态")

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO download_races (
                    race_id, title, original_title, poster_url, year, media_type, category,
                    target_movie_id, replace_mode, concurrency, min_speed_kbps, stall_timeout_sec,
                    auto_cancel_others, status, winner_gid, winner_path, backup_dir,
                    candidates_json, active_tasks_json, logs_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'racing', '', '', '', ?, ?, ?, ?, ?)
                """,
                (
                    race_id,
                    title,
                    str(payload.get("original_title") or ""),
                    str(payload.get("poster_url") or ""),
                    str(payload.get("year") or ""),
                    str(payload.get("media_type") or "movie"),
                    str(payload.get("category") or "movie"),
                    target_movie_id,
                    replace_mode,
                    concurrency,
                    min_speed_kbps,
                    stall_timeout_sec,
                    1 if auto_cancel_others else 0,
                    json.dumps(dedup_cands, ensure_ascii=False),
                    json.dumps(active_tasks, ensure_ascii=False),
                    json.dumps(logs[-40:], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM download_races WHERE race_id = ?", (race_id,)).fetchone()
        return self._serialize_race_row(row)

    def get_download_race(self, race_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM download_races WHERE race_id = ?", (race_id,)).fetchone()
        return self._serialize_race_row(row) if row else None

    def has_active_download_races(self) -> bool:
        with self._lock, self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM download_races WHERE status = 'racing'").fetchone()[0]
        return int(cnt or 0) > 0

    def list_download_races(
        self,
        *,
        exclude_jav: bool = False,
        include_finished: bool = True,
        hub_base_url: str = "",
    ) -> list[dict[str, Any]]:
        if hub_base_url and self.has_active_download_races():
            self.tick_download_races(hub_base_url=hub_base_url)
        clauses = ["1=1"]
        if exclude_jav:
            clauses.append("LOWER(category) != 'jav'")
        if not include_finished:
            clauses.append("status IN ('racing', 'ready_to_replace')")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM download_races WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT 30"
            ).fetchall()
        return [self._serialize_race_row(r) for r in rows]

    def tick_download_races(
        self,
        *,
        hub_base_url: str = "",
        live_tasks_override: list[dict[str, Any]] | None = None,
        push_fn: Any = None,
        cancel_fn: Any = None,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM download_races WHERE status = 'racing' ORDER BY created_at ASC").fetchall()
        if not rows:
            return []

        live_tasks = live_tasks_override if live_tasks_override is not None else self._hub_fetch_aria2_tasks(hub_base_url)
        by_gid = {str(t.get("gid") or ""): t for t in live_tasks if t.get("gid")}
        cur_ts = float(now_ts if now_ts is not None else time.time())
        now_iso = datetime.fromtimestamp(cur_ts, tz=timezone.utc).isoformat(timespec="seconds")

        updated_races: list[dict[str, Any]] = []
        for row in rows:
            race = self._serialize_race_row(row)
            cands: list[dict[str, Any]] = race["candidates"]
            tasks: list[dict[str, Any]] = race["active_tasks"]
            logs: list[str] = race["logs"]
            changed = False
            winner_task: dict[str, Any] | None = None

            for t in tasks:
                if t.get("status") in ("cancelled_by_winner", "switched_slow", "failed"):
                    continue
                live = by_gid.get(str(t.get("gid") or ""))
                # Follow Aria2 magnet metadata -> actual torrent payload GID transition seamlessly
                if live and live.get("followed_by"):
                    next_gid = str(live["followed_by"][0])
                    if next_gid and next_gid != t["gid"]:
                        t["gid"] = next_gid
                        logs.append(f"[{now_iso}] 🔗 源 #{t['candidate_index'] + 1} 元数据解析完成，切换追踪 GID {next_gid[:8]}")
                        live = by_gid.get(next_gid)
                        changed = True
                if not live:
                    continue

                st_raw = str(live.get("status") or "").lower()
                prog = float(live.get("progress") or t.get("progress") or 0.0)
                spd_kbps = self._parse_speed_kbps(live)
                spd_str = str(live.get("speed_str") or t.get("speed_str") or "")
                sz_done = str(live.get("size_done") or t.get("size_done") or "")
                sz_tot = str(live.get("size_total") or t.get("size_total") or "")

                new_st = (
                    "completed"
                    if st_raw == "complete"
                    else ("error" if st_raw == "error" else ("paused" if st_raw == "paused" else "downloading"))
                )
                if (
                    t.get("status") != new_st
                    or t.get("progress") != prog
                    or t.get("speed_kbps") != spd_kbps
                    or t.get("speed_str") != spd_str
                ):
                    t["status"] = new_st
                    t["progress"] = prog
                    t["speed_kbps"] = spd_kbps
                    t["speed_str"] = spd_str
                    t["size_done"] = sz_done
                    t["size_total"] = sz_tot
                    changed = True

                if spd_kbps >= race["min_speed_kbps"] or prog >= 25.0:
                    t["last_fast_at"] = now_iso

                if new_st == "completed":
                    vfiles = self._discover_video_files(list(live.get("files") or []), str(t.get("save_dir") or live.get("dir") or ""))
                    if vfiles:
                        t["completed_path"] = str(vfiles[0])
                        t["completed_files"] = [str(p) for p in vfiles]
                    elif live.get("files"):
                        t["completed_path"] = str(live["files"][0])
                    if winner_task is None:
                        winner_task = t

            if winner_task is not None:
                race["winner_gid"] = str(winner_task["gid"])
                race["winner_path"] = str(winner_task.get("completed_path") or "")
                logs.append(f"[{now_iso}] 🏆 源 #{winner_task['candidate_index'] + 1} 率先下载完成！")
                if race["auto_cancel_others"]:
                    cancelled_cnt = 0
                    for other in tasks:
                        if other["gid"] != winner_task["gid"] and other.get("status") in ("downloading", "paused"):
                            self._hub_cancel_gid(hub_base_url, str(other["gid"]), cancel_fn=cancel_fn)
                            other["status"] = "cancelled_by_winner"
                            other["fail_reason"] = "已有更快的同片任务完成，自动删除"
                            cancelled_cnt += 1
                    if cancelled_cnt:
                        logs.append(f"[{now_iso}] 🧹 已自动取消其余 {cancelled_cnt} 个慢速竞争任务")

                if race["target_movie_id"] is not None:
                    win_files = list(winner_task.get("completed_files") or ([race["winner_path"]] if race["winner_path"] else []))
                    if race["replace_mode"] == "auto" and win_files:
                        try:
                            rep = self.replace_movie_videos(int(race["target_movie_id"]), win_files)
                            race["status"] = "replaced"
                            race["backup_dir"] = str(rep.get("backup_dir") or "")
                            logs.append(f"[{now_iso}] 🔄 已自动替换原片并备份旧文件至 {race['backup_dir']}")
                        except Exception as exc:
                            race["status"] = "ready_to_replace"
                            logs.append(f"[{now_iso}] ⚠️ 自动替换待确认: {exc}")
                    else:
                        race["status"] = "ready_to_replace"
                        logs.append(f"[{now_iso}] ✅ 新片源已就绪，请点击「确认替换原片」完成洗版")
                else:
                    race["status"] = "completed"
                changed = True
            else:
                # Slow-speed / stalled auto-failover: replace slow or errored task with next queued backup candidate
                for t in list(tasks):
                    if t.get("status") not in ("downloading", "error"):
                        continue
                    last_fast_ts = self._parse_iso_ts(str(t.get("last_fast_at") or t.get("started_at") or race["created_at"]))
                    stalled_sec = max(0.0, cur_ts - last_fast_ts)
                    is_slow = (
                        t.get("status") == "error"
                        or (
                            stalled_sec >= race["stall_timeout_sec"]
                            and float(t.get("speed_kbps") or 0.0) < race["min_speed_kbps"]
                            and float(t.get("progress") or 0.0) < 15.0
                        )
                    )
                    if not is_slow:
                        continue
                    next_cand = next((c for c in cands if c.get("state") == "queued"), None)
                    if not next_cand:
                        continue
                    self._hub_cancel_gid(hub_base_url, str(t["gid"]), cancel_fn=cancel_fn)
                    old_spd = t.get("speed_str") or f"{t.get('speed_kbps', 0)} KB/s"
                    t["status"] = "switched_slow"
                    t["fail_reason"] = f"速度过低 ({old_spd})，已自动切换备用源"
                    slot_base = str(Path(str(t.get("save_dir") or self.media_cache_dir / "race_staging")).parent)
                    new_dir = str(Path(slot_base) / f"{race['race_id']}_s{next_cand['index']}")
                    ok, new_gid, err = self._hub_push_candidate(
                        hub_base_url,
                        next_cand,
                        new_dir,
                        media_type=race["media_type"],
                        push_fn=push_fn,
                    )
                    if ok and new_gid:
                        next_cand["state"] = "active"
                        tasks.append({
                            "gid": new_gid,
                            "candidate_index": next_cand["index"],
                            "title": next_cand["title"],
                            "magnet": next_cand["magnet"],
                            "size": next_cand["size"],
                            "seeders": next_cand["seeders"],
                            "resolution": next_cand["resolution"],
                            "source": next_cand["source"],
                            "save_dir": new_dir,
                            "status": "downloading",
                            "progress": 0.0,
                            "speed_kbps": 0.0,
                            "speed_str": "切换启动中",
                            "size_done": "0 B",
                            "size_total": next_cand["size"],
                            "started_at": now_iso,
                            "last_fast_at": now_iso,
                            "completed_path": "",
                            "fail_reason": "",
                        })
                        logs.append(
                            f"[{now_iso}] ⚡ 源 #{t['candidate_index'] + 1} 持续低速 ({old_spd})，自动切换至备用源 #{next_cand['index'] + 1} (GID {new_gid[:8]})"
                        )
                    else:
                        next_cand["state"] = "failed"
                        logs.append(f"[{now_iso}] ⚠️ 备用源 #{next_cand['index'] + 1} 切换失败: {err}")
                    changed = True

            if changed:
                race["updated_at"] = now_iso
                with self._lock, self._connect() as conn:
                    conn.execute(
                        """
                        UPDATE download_races SET
                            status = ?, winner_gid = ?, winner_path = ?, backup_dir = ?,
                            candidates_json = ?, active_tasks_json = ?, logs_json = ?, updated_at = ?
                        WHERE race_id = ?
                        """,
                        (
                            race["status"],
                            race["winner_gid"],
                            race["winner_path"],
                            race["backup_dir"],
                            json.dumps(cands, ensure_ascii=False),
                            json.dumps(tasks, ensure_ascii=False),
                            json.dumps(logs[-40:], ensure_ascii=False),
                            now_iso,
                            race["race_id"],
                        ),
                    )
            updated_races.append(race)
        return updated_races

    def keep_race_winner(
        self,
        race_id: str,
        gid: str,
        *,
        cancel_others: bool = True,
        hub_base_url: str = "",
        cancel_fn: Any = None,
    ) -> dict[str, Any]:
        race = self.get_download_race(race_id)
        if not race:
            raise FileNotFoundError("竞速任务不存在")
        target = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(gid)), None)
        if not target:
            raise FileNotFoundError("指定的子任务不存在")
        now_iso = _utc_now()
        if cancel_others:
            for other in race["active_tasks"]:
                if str(other.get("gid")) != str(gid) and other.get("status") in ("downloading", "paused"):
                    self._hub_cancel_gid(hub_base_url, str(other["gid"]), cancel_fn=cancel_fn)
                    other["status"] = "cancelled_by_winner"
                    other["fail_reason"] = "用户手动保留优胜源，已删除"
        race["winner_gid"] = str(gid)
        if target.get("completed_path"):
            race["winner_path"] = str(target["completed_path"])
        race["logs"].append(f"[{now_iso}] 🎯 用户手动选定保留源 #{target['candidate_index'] + 1} 并清理其余并发任务")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE download_races SET winner_gid = ?, winner_path = ?, active_tasks_json = ?, logs_json = ?, updated_at = ? WHERE race_id = ?",
                (
                    race["winner_gid"],
                    race["winner_path"],
                    json.dumps(race["active_tasks"], ensure_ascii=False),
                    json.dumps(race["logs"][-40:], ensure_ascii=False),
                    now_iso,
                    race_id,
                ),
            )
        return self.get_download_race(race_id) or race

    def switch_race_source(
        self,
        race_id: str,
        gid: str,
        *,
        hub_base_url: str = "",
        push_fn: Any = None,
        cancel_fn: Any = None,
    ) -> dict[str, Any]:
        race = self.get_download_race(race_id)
        if not race:
            raise FileNotFoundError("竞速任务不存在")
        target = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(gid)), None)
        if not target:
            raise FileNotFoundError("指定的子任务不存在")
        next_cand = next((c for c in race["candidates"] if c.get("state") == "queued"), None)
        if not next_cand:
            raise ValueError("已无更多备用片源可切换")

        now_iso = _utc_now()
        self._hub_cancel_gid(hub_base_url, str(gid), cancel_fn=cancel_fn)
        target["status"] = "switched_slow"
        target["fail_reason"] = "用户手动切换至备用片源"
        slot_base = str(Path(str(target.get("save_dir") or self.media_cache_dir / "race_staging")).parent)
        new_dir = str(Path(slot_base) / f"{race_id}_s{next_cand['index']}")
        ok, new_gid, err = self._hub_push_candidate(
            hub_base_url,
            next_cand,
            new_dir,
            media_type=race["media_type"],
            push_fn=push_fn,
        )
        if not ok or not new_gid:
            next_cand["state"] = "failed"
            raise RuntimeError(f"备用片源推送失败: {err}")

        next_cand["state"] = "active"
        race["active_tasks"].append({
            "gid": new_gid,
            "candidate_index": next_cand["index"],
            "title": next_cand["title"],
            "magnet": next_cand["magnet"],
            "size": next_cand["size"],
            "seeders": next_cand["seeders"],
            "resolution": next_cand["resolution"],
            "source": next_cand["source"],
            "save_dir": new_dir,
            "status": "downloading",
            "progress": 0.0,
            "speed_kbps": 0.0,
            "speed_str": "切换启动中",
            "size_done": "0 B",
            "size_total": next_cand["size"],
            "started_at": now_iso,
            "last_fast_at": now_iso,
            "completed_path": "",
            "fail_reason": "",
        })
        race["logs"].append(f"[{now_iso}] ⚡ 手动替换慢源 #{target['candidate_index'] + 1} -> 备用源 #{next_cand['index'] + 1} (GID {new_gid[:8]})")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE download_races SET candidates_json = ?, active_tasks_json = ?, logs_json = ?, updated_at = ? WHERE race_id = ?",
                (
                    json.dumps(race["candidates"], ensure_ascii=False),
                    json.dumps(race["active_tasks"], ensure_ascii=False),
                    json.dumps(race["logs"][-40:], ensure_ascii=False),
                    now_iso,
                    race_id,
                ),
            )
        return self.get_download_race(race_id) or race

    def apply_race_replacement(self, race_id: str, gid: str = "") -> dict[str, Any]:
        race = self.get_download_race(race_id)
        if not race:
            raise FileNotFoundError("竞速任务不存在")
        if race["target_movie_id"] is None:
            raise ValueError("该下载任务未绑定需要替换的本地影片")
        chosen = None
        if gid:
            chosen = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(gid)), None)
        if not chosen and race["winner_gid"]:
            chosen = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(race["winner_gid"])), None)
        if not chosen:
            chosen = next((t for t in race["active_tasks"] if t.get("status") == "completed"), None)
        if not chosen:
            raise ValueError("尚无已下载完成的片源可用于替换")

        cand_paths: list[str] = list(chosen.get("completed_files") or [])
        if chosen.get("completed_path"):
            cand_paths.append(str(chosen["completed_path"]))
        if race["winner_path"]:
            cand_paths.append(str(race["winner_path"]))
        vfiles = self._discover_video_files(cand_paths, str(chosen.get("save_dir") or ""))
        if not vfiles:
            raise FileNotFoundError("下载目录中未找到已完成的视频文件")

        rep = self.replace_movie_videos(int(race["target_movie_id"]), [str(p) for p in vfiles])
        now_iso = _utc_now()
        race["status"] = "replaced"
        race["backup_dir"] = str(rep.get("backup_dir") or "")
        race["logs"].append(f"[{now_iso}] ✅ 已完成洗版替换，旧片备份在 {race['backup_dir']}")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE download_races SET status = 'replaced', backup_dir = ?, logs_json = ?, updated_at = ? WHERE race_id = ?",
                (race["backup_dir"], json.dumps(race["logs"][-40:], ensure_ascii=False), now_iso, race_id),
            )
        return {
            "ok": True,
            "race": self.get_download_race(race_id) or race,
            "movie": rep.get("movie"),
            "backup_dir": race["backup_dir"],
        }

    def cancel_download_race(
        self,
        race_id: str,
        *,
        delete_tasks: bool = True,
        hub_base_url: str = "",
        cancel_fn: Any = None,
    ) -> bool:
        race = self.get_download_race(race_id)
        if not race:
            return False
        if delete_tasks:
            for t in race["active_tasks"]:
                if t.get("status") in ("downloading", "paused"):
                    self._hub_cancel_gid(hub_base_url, str(t.get("gid") or ""), cancel_fn=cancel_fn)
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM download_races WHERE race_id = ?", (race_id,))
        return int(cur.rowcount or 0) > 0
