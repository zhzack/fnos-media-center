"""AutoBangumi-grade anime fansub release title parser and standard Emby/Feiniu renamer (pure stdlib)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import re
from typing import Any

_CN_SEASON_MAP = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
_ROMAN_SEASON_MAP = {"II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6}

_NOISE_TAG_RE = re.compile(
    r"^(?:1080[pi]?|2160[pi]?|720[pi]?|480[pi]?|4k|uhd|web[-_. ]?dl|webrip|bdrip|bluray|remux|baha|bilibili|"
    r"hevc|avc|h\.?26[456]|x26[456]|10bit|8bit|ma10p|aac|flac|opus|ddp|ac3|mp4|mkv|ass|srt|"
    r"chs|cht|gb|big5|jp|jpsc|jptc|sc|tc|sub|subs|v\d+|fin|end|complete|new|招募.*|★.*★|"
    r"简繁.*|简日.*|繁日.*|简中.*|繁中.*|简体.*|繁体.*|双语.*|内封.*|内嵌.*|外挂.*|中文.*|国语.*|"
    r"[0-9a-f]{8})$",
    re.IGNORECASE,
)

_PROMO_PREFIX_RE = re.compile(r"^[★☆]\s*\d{1,2}月新番\s*[★☆]\s*", re.IGNORECASE)

_SEASON_PATTERNS = [
    re.compile(r"(?:^|[\s._\-\[\(])(?:Season|S)[\s._-]*0?(\d{1,2})(?=$|[\s._\-\]\)/])", re.IGNORECASE),
    re.compile(r"(?:^|[\s._\-\[\(])(\d)(?:st|nd|rd|th)\s+Season(?=$|[\s._\-\]\)/])", re.IGNORECASE),
    re.compile(r"第\s*([一二三四五六七八九十\d]{1,2})\s*[季期部]"),
    re.compile(r"(?:^|[\s._-])Part[\s._-]*(\d)(?=$|[\s._\-\]\)/])", re.IGNORECASE),
]

_COLLECTION_RE = re.compile(
    r"(?:[\[\(【\s_-]\d{1,3}\s*[-~～]\s*\d{1,3}(?:\s*(?:Fin|END|完|全))?[\]\)】\s_-]|全\s*\d{1,3}\s*[集话話]|合集|全集|\bComplete\b)",
    re.IGNORECASE,
)

_RES_RE = re.compile(r"(?<![A-Za-z0-9])(2160p|4k|1080p|720p|480p)(?![A-Za-z0-9])", re.IGNORECASE)

_SUB_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"简繁日内封|简繁内封|CHS[_&+\- ]?CHT|JPSC[_&+\- ]?JPTC", re.I), "简繁内封"),
    (re.compile(r"简日双语|简日|JPSC|CHS[_&+\- ]?JP", re.I), "简日双语"),
    (re.compile(r"繁日双语|繁日|JPTC|CHT[_&+\- ]?JP", re.I), "繁日双语"),
    (re.compile(r"简体内嵌|简中|简体|\bCHS\b|\bGB\b|\bSC\b", re.I), "简中"),
    (re.compile(r"繁体内嵌|繁中|繁体|\bCHT\b|\bBIG5\b|\bTC\b", re.I), "繁中"),
    (re.compile(r"双语|中字|内嵌|内封", re.I), "中字"),
]

_EP_EXPLICIT_PATTERNS = [
    # S01E05 or S01E05v2
    re.compile(r"\bS(\d{1,2})[\s._-]*E(\d{1,3})(?:v(\d))?\b", re.IGNORECASE),
    # 第05话 / 第05集 / EP05
    re.compile(r"(?:第\s*(\d{1,3})\s*[话話集回]|(?<![A-Za-z])E[Pp][\s._-]*(\d{1,3}))(?:v(\d))?", re.IGNORECASE),
    # " - 05 " or " - 05v2 [" or " - 05 (1080p)"
    re.compile(r"\s-\s*(\d{1,3})(?:v(\d))?(?=\s*(?:[\[\(【]|END|Fin|完|$))", re.IGNORECASE),
    # Bracketed episode like "[05]" or "[05v2]" or "【05】"
    re.compile(r"[\[【]\s*(\d{1,3})(?:v(\d))?\s*(?:END|Fin|完)?\s*[\]】]", re.IGNORECASE),
]

_TECH_NUMS = {264, 265, 266, 480, 576, 720, 1080, 2160}
_ILLEGAL_FS_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass
class ParsedBangumiRelease:
    raw: str
    group_name: str
    title: str
    alt_title: str
    season: int
    season_raw: str
    episode: int | None
    version: int
    resolution: str
    subtitle_lang: str
    is_collection: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _season_tok_to_int(tok: str) -> int | None:
    t = str(tok or "").strip()
    if not t:
        return None
    if t.isdigit():
        return int(t)
    if t in _CN_SEASON_MAP:
        return _CN_SEASON_MAP[t]
    if t.upper() in _ROMAN_SEASON_MAP:
        return _ROMAN_SEASON_MAP[t.upper()]
    return None


def _extract_season(text: str) -> tuple[int, str, str]:
    """Return `(season_num, season_raw, text_without_season)`."""
    for pat in _SEASON_PATTERNS:
        m = pat.search(text)
        if m:
            s_num = _season_tok_to_int(m.group(1))
            if s_num and 1 <= s_num <= 20:
                s_raw = m.group(0).strip(" []()_-")
                cleaned = (text[: m.start()] + " " + text[m.end() :]).strip()
                return s_num, s_raw, cleaned
    # Trailing Roman numeral (e.g. `Overlord II`)
    rm = re.search(r"\s+(II|III|IV|V)\s*$", text)
    if rm:
        s_num = _ROMAN_SEASON_MAP[rm.group(1)]
        return s_num, rm.group(1), text[: rm.start()].strip()
    return 1, "", text


def _pick_bilingual_titles(raw_segment: str) -> tuple[str, str]:
    """Split `中文名 / English Name` -> `(primary_cjk_or_first, alt_title)`."""
    parts = [p.strip(" -_.") for p in re.split(r"\s*/\s*|\s*｜\s*|\s*\|\s*", raw_segment) if p.strip(" -_.")]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    cjk_parts = [p for p in parts if re.search(r"[\u4e00-\u9fff]", p)]
    non_cjk = [p for p in parts if p not in cjk_parts]
    if cjk_parts:
        primary = cjk_parts[0]
        alt = non_cjk[0] if non_cjk else (cjk_parts[1] if len(cjk_parts) > 1 else "")
        return primary, alt
    return parts[0], parts[1]


def parse_bangumi_title(raw_title: str) -> ParsedBangumiRelease:
    """Parse an anime RSS / fansub filename into structured group, title, season, episode, version & tech tags."""
    raw = str(raw_title or "").strip()
    # Strip trailing video extension if present
    text = re.sub(r"\.(?:mkv|mp4|avi|ts|mov|flv|wmv)$", "", raw, flags=re.IGNORECASE).strip()

    # 1. Extract resolution & subtitle hints across full raw string
    res_m = _RES_RE.search(text)
    resolution = ""
    if res_m:
        r_low = res_m.group(1).lower()
        resolution = "2160p" if r_low in ("4k", "2160p") else r_low

    subtitle_lang = ""
    for spat, label in _SUB_PATTERNS:
        if spat.search(text):
            subtitle_lang = label
            break

    is_collection = bool(_COLLECTION_RE.search(text))

    # 2. Extract leading fansub group `[LoliHouse]` / `【喵萌奶茶屋】`
    group_name = ""
    rest = text
    gm = re.match(r"^(?:\[([^\]]{1,48})\]|【([^】]{1,48})】)\s*", rest)
    if gm:
        cand_grp = (gm.group(1) or gm.group(2) or "").strip()
        if cand_grp and not _NOISE_TAG_RE.match(cand_grp) and not cand_grp.isdigit():
            group_name = cand_grp
            rest = rest[gm.end() :].strip()

    # Strip promotional banners like `★10月新番★`
    rest = _PROMO_PREFIX_RE.sub("", rest).strip()

    # 3. Extract episode & version (skip if batch collection pack)
    season_from_ep: int | None = None
    episode: int | None = None
    version = 1
    ep_cut_pos: int | None = None

    if not is_collection:
        # Remove codec/resolution tokens before matching bare bracketed episode numbers
        scan_text = re.sub(r"\b(?:H\.?|x)?26[456]\b|\b(?:2160|1080|720|576|480)[pi]?\b|\b10bit\b|\b8bit\b", lambda m: " " * len(m.group(0)), rest, flags=re.I)
        for idx_pat, pat in enumerate(_EP_EXPLICIT_PATTERNS):
            for m in pat.finditer(scan_text):
                if idx_pat == 0:
                    s_val = int(m.group(1))
                    e_val = int(m.group(2))
                    v_val = int(m.group(3) or 1)
                elif idx_pat == 1:
                    s_val = None
                    e_val = int(m.group(1) or m.group(2))
                    v_val = int(m.group(3) or 1)
                else:
                    s_val = None
                    e_val = int(m.group(1))
                    v_val = int(m.group(2) or 1)
                if e_val in _TECH_NUMS or (1900 <= e_val <= 2099) or e_val < 0 or e_val > 2000:
                    continue
                season_from_ep = s_val
                episode = e_val
                version = v_val
                ep_cut_pos = m.start()
                break
            if episode is not None:
                break

    # 4. Extract clean title segment
    title_area = rest[:ep_cut_pos].strip() if (ep_cut_pos is not None and ep_cut_pos > 1) else rest

    # Check if title_area is bracket-structured like `[推子 / Oshi no Ko][Season 2]` or `[胆大党]`
    bracket_tokens = re.findall(r"[\[【]([^\]】]+)[\]】]", title_area)
    unbracketed = re.sub(r"[\[【][^\]】]*[\]】]", " ", title_area)
    unbracketed = re.sub(r"\([^)]*\)", " ", unbracketed)
    unbracketed = re.sub(r"\s+", " ", unbracketed).strip(" -_/")

    season_num = 1
    season_raw = ""

    if len(unbracketed) >= 2 and not _NOISE_TAG_RE.match(unbracketed):
        # Scan both unbracketed title AND any brackets inside title_area for Season hints
        s_num, s_raw, unbracketed = _extract_season(unbracketed)
        season_num, season_raw = s_num, s_raw
        if season_num == 1:
            for bt in bracket_tokens:
                bs, braw, _ = _extract_season(bt)
                if bs > 1:
                    season_num, season_raw = bs, braw
                    break
        title_source = unbracketed
    else:
        # All-bracketed format: pick the first meaningful non-noise, non-season bracket as title
        title_source = ""
        for bt in bracket_tokens:
            bt_clean = bt.strip()
            if not bt_clean or _NOISE_TAG_RE.match(bt_clean) or bt_clean.isdigit():
                continue
            bs, braw, bt_wo_s = _extract_season(bt_clean)
            if bs > 1 and not bt_wo_s.strip():
                season_num, season_raw = bs, braw
                continue
            if not title_source:
                if bs > 1:
                    season_num, season_raw = bs, braw
                    title_source = bt_wo_s.strip() or bt_clean
                else:
                    title_source = bt_clean
            elif bs > 1 and season_num == 1:
                season_num, season_raw = bs, braw

    if season_from_ep is not None and season_from_ep > 0:
        season_num = season_from_ep
        if not season_raw:
            season_raw = f"S{season_from_ep:02d}"

    # Also check remaining tail after ep_cut_pos for Season if still Season 1
    if season_num == 1 and ep_cut_pos is not None:
        tail_s, tail_raw, _ = _extract_season(rest[ep_cut_pos:])
        if tail_s > 1:
            season_num, season_raw = tail_s, tail_raw

    # Clean up lingering trailing release noise from title_source
    title_source = re.sub(r"\s*(?:1080p|2160p|720p|4K|WEB[-_. ]?DL|WEBRip|BDRip|HEVC|x26[45]|10bit|AAC|FLAC).*$", "", title_source, flags=re.I)
    title_source = re.sub(r"\s+", " ", title_source).strip(" -_.")

    primary_title, alt_title = _pick_bilingual_titles(title_source)
    if primary_title:
        # Also strip trailing season phrase from primary & alt titles independently
        s_p, raw_p, primary_clean = _extract_season(primary_title)
        if s_p > 1:
            if season_num == 1:
                season_num, season_raw = s_p, raw_p
            primary_title = primary_clean or primary_title
    if alt_title:
        s_a, raw_a, alt_clean = _extract_season(alt_title)
        if s_a > 1:
            if season_num == 1:
                season_num, season_raw = s_a, raw_a
            alt_title = alt_clean or alt_title

    return ParsedBangumiRelease(
        raw=raw,
        group_name=group_name,
        title=primary_title or title_source or rest or raw,
        alt_title=alt_title,
        season=season_num,
        season_raw=season_raw,
        episode=episode,
        version=version,
        resolution=resolution,
        subtitle_lang=subtitle_lang,
        is_collection=is_collection,
    )


def sanitize_filename_component(name: str) -> str:
    """Make an anime title safe as a cross-platform directory/file component."""
    cleaned = str(name or "").strip()
    cleaned = cleaned.replace(":", "：").replace("/", " ").replace("\\", " ")
    cleaned = _ILLEGAL_FS_CHARS_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Unknown Anime"


def build_standard_anime_path(
    save_root: str | Path,
    official_title: str,
    season: int,
    episode: int | None,
    ext: str,
    *,
    ep_offset: int = 0,
    suffix_tag: str = "",
) -> Path:
    """Build Emby/Jellyfin/Feiniu standard path: `<save_root>/<Title>/Season 01/<Title> S01E01<suffix_tag><ext>`."""
    safe_title = sanitize_filename_component(official_title)
    s_num = max(0, int(season))
    season_dir_name = "Specials" if s_num == 0 else f"Season {s_num:02d}"
    clean_ext = ext if ext.startswith(".") else f".{ext}"

    if episode is not None:
        adj_ep = max(1, int(episode) + int(ep_offset or 0))
        ep_code = f"E{adj_ep:03d}" if adj_ep >= 100 else f"E{adj_ep:02d}"
        fname = f"{safe_title} S{s_num:02d}{ep_code}{suffix_tag}{clean_ext}"
    else:
        fname = f"{safe_title}{suffix_tag}{clean_ext}"

    return Path(save_root) / safe_title / season_dir_name / fname
