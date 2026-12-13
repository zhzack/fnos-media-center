"""收件箱剧集 / 番剧自动归并：离线匹配已有剧集优先，新剧高置信识别后按 Season XX 落盘。

设计原则（与电影/番号收件箱一致）：
- 优先离线匹配库内已存在的剧集/番剧目录（`series_index`），即使 TMDB 代理不可达也能自动追加新集；
- 新剧集/番剧走候选识别，分数 >= 72 才建 `<剧名 (年份)>/Season XX/<剧名> - SxxExx.ext`；
- 识别不确定或目标已存在同季同集时一律 `hold`，绝不覆盖既有文件、绝不瞎猜。
"""

from __future__ import annotations

import inspect
from pathlib import Path
import re
from typing import Any

from .model import Action, Plan
from .naming import strip_release_prefix
from .scan import FileRec

_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\n\r\t]+')
_LEADING_TAG_RE = re.compile(r"^\s*(?:\[[^\]]{1,40}\]|【[^】]{1,60}】)")
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_SXXEXX_RE = re.compile(r"(?:^|[\s._\-\[\(])S(?P<s>\d{1,2})[\s._\-]?E(?P<e>\d{1,3})(?![0-9A-Za-z])", re.I)
_CN_EP_RE = re.compile(r"第\s*(?P<e>\d{1,3})\s*[集话話期]")
_EP_ONLY_RE = re.compile(r"(?:^|[\s._\-\[\(])(?:EP|E)(?P<e>\d{1,3})(?![0-9A-Za-z])", re.I)
_FANSUB_BRACKET_EP_RE = re.compile(r"[\[\(](?P<e>\d{2,3})(?:v\d)?[\]\)]")
_FANSUB_DASH_EP_RE = re.compile(r"\s[-–—]\s*(?P<e>\d{2,3})(?:v\d)?(?:\s|$|\[|\()", re.I)
_SEASON_HINT_RE = re.compile(
    r"(?:Season\s*(?P<s1>\d{1,2})|(?:\b|_)S(?P<s2>\d{1,2})(?:\b|_)|第\s*(?P<s3>\d{1,2}|[一二三四五六七八九十])\s*季|(?P<s4>2nd|3rd|4th|5th)\s*Season|Second\s+Season|Third\s+Season)",
    re.I,
)
_TECH_TAIL_RE = re.compile(
    r"\b(?:2160p|1080p|720p|480p|4K|UHD|WEB[-._ ]?DL|WEBRip|BluRay|BDRip|HDTV|x264|x265|HEVC|H\.?264|H\.?265|AAC|FLAC|DDP|DTS|Atmos|10bit|Ma10p|HDR|DV)\b.*$",
    re.I,
)
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def safe_dirname(title: str, year: str = "") -> str:
    name = _BAD_NAME_CHARS.sub(" ", str(title or "")).strip(" .-_")
    name = re.sub(r"\s+", " ", name)
    if year:
        name = f"{name} ({year})"
    return name[:120].strip(" .-_")


def normalize_show_key(text: str) -> str:
    """将剧名标准化为匹配键：去发布组前缀、括号年份、季号与标点，全小写。"""
    s = strip_release_prefix(str(text or ""))
    s = re.sub(r"\s*[\(\[（【](?:19|20)\d{2}[\)\]）】]\s*", " ", s)
    s = _SEASON_HINT_RE.sub(" ", s)
    s = _TECH_TAIL_RE.sub("", s)
    s = re.sub(r"[\[\(（【][^\]\)）】]{1,40}[\]\)）】]", " ", s)
    s = re.sub(r"[\s._\-:：!！?？,，'\"`~·/\\]+", "", s)
    return s.lower().strip()


def _detect_season(*texts: str) -> int:
    for text in texts:
        if not text:
            continue
        m = _SEASON_HINT_RE.search(text)
        if not m:
            continue
        if m.group("s1"):
            return int(m.group("s1"))
        if m.group("s2"):
            return int(m.group("s2"))
        if m.group("s3"):
            raw = m.group("s3")
            return int(raw) if raw.isdigit() else _CN_NUM.get(raw, 1)
        if m.group("s4"):
            return int(m.group("s4")[0])
        low = m.group(0).lower()
        if "second" in low:
            return 2
        if "third" in low:
            return 3
    return 1


def _clean_show_title(raw: str) -> tuple[str, str]:
    s = strip_release_prefix(raw)
    year = ""
    ym = _YEAR_RE.search(s)
    if ym:
        year = ym.group(1)
        s = (s[: ym.start()] + " " + s[ym.end() :]).strip()
    s = _SEASON_HINT_RE.sub(" ", s)
    s = _TECH_TAIL_RE.sub("", s)
    s = re.sub(r"\[[^\]]*\]|【[^】]*】", " ", s)
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -–—[]()（）")
    return s, year


def parse_episode(stem: str, parent_name: str = "") -> tuple[str, str, int, int, bool] | None:
    """解析剧集/番剧文件名，返回 `(剧名, 年份, 季号, 集号, 是否字幕组番剧风格)`；非剧集返回 None。"""
    raw = str(stem or "").strip()
    if not raw:
        return None
    is_anime_style = bool(_LEADING_TAG_RE.match(raw)) or bool(_LEADING_TAG_RE.match(parent_name or ""))
    cleaned = strip_release_prefix(raw)

    # 1. 标准 SxxExx
    m = _SXXEXX_RE.search(cleaned)
    if m:
        season = int(m.group("s"))
        episode = int(m.group("e"))
        title_part = cleaned[: m.start()].strip() or parent_name
        title, year = _clean_show_title(title_part)
        if not title and parent_name:
            title, year = _clean_show_title(parent_name)
        if title:
            return title, year, season, episode, is_anime_style

    # 2. 中文「第XX集/话」或 EPxx / Exx
    for pat in (_CN_EP_RE, _EP_ONLY_RE):
        m = pat.search(cleaned)
        if m:
            episode = int(m.group("e"))
            title_part = cleaned[: m.start()].strip() or parent_name
            season = _detect_season(cleaned, parent_name)
            title, year = _clean_show_title(title_part)
            if not title and parent_name:
                title, year = _clean_show_title(parent_name)
            if title:
                return title, year, season, episode, is_anime_style

    # 3. 字幕组番剧命名：`[Sub] Title - 05 [1080p]` / `[Sub][Title][05][1080p]`
    if is_anime_style:
        m = _FANSUB_DASH_EP_RE.search(cleaned)
        if m:
            episode = int(m.group("e"))
            title_part = cleaned[: m.start()].strip()
            season = _detect_season(cleaned, parent_name)
            title, year = _clean_show_title(title_part)
            if title and 0 < episode <= 999:
                return title, year, season, episode, True
        # `[Sub][Title][05][1080p]`：剥离第一个字幕组标签后，形如 `[Title][05]...`
        after_sub = _LEADING_TAG_RE.sub("", raw, count=1).strip()
        m_br = re.match(r"^\[([^\]]{1,80})\]\s*\[(\d{2,3})(?:v\d)?\]", after_sub)
        if m_br:
            title, year = _clean_show_title(m_br.group(1))
            episode = int(m_br.group(2))
            season = _detect_season(raw, parent_name)
            if title and 0 < episode <= 999:
                return title, year, season, episode, True
        m_ep = _FANSUB_BRACKET_EP_RE.search(cleaned)
        if m_ep:
            episode = int(m_ep.group("e"))
            title_part = cleaned[: m_ep.start()].strip()
            title, year = _clean_show_title(title_part)
            season = _detect_season(cleaned, parent_name)
            if title and 0 < episode <= 999:
                return title, year, season, episode, True
    return None


def _call_search(search_fn: Any, title: str, year: str, cache: dict[tuple[str, str], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    key = (title.lower(), year)
    if key in cache:
        return cache[key]
    sig = inspect.signature(search_fn)
    params = list(sig.parameters.values())
    accepts_hint = len(params) >= 3 or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    res = list((search_fn(title, year, media_hint="tv") if accepts_hint else search_fn(title, year)) or [])
    cache[key] = res
    return res


def _season_dir_name(season: int) -> str:
    return "Specials" if season == 0 else f"Season {season:02d}"


def _clean_base_title(dir_name: str) -> str:
    return re.sub(r"\s*\((?:19|20)\d{2}\)\s*$", "", dir_name).strip() or dir_name


def plan_series_ingest(
    plan: Plan,
    rec: FileRec,
    *,
    inbox_base: Path,
    series_root: Path | None,
    anime_root: Path | None,
    series_index: dict[str, Path],
    search_fn: Any,
    search_cache: dict[tuple[str, str], list[dict[str, Any]]],
    seen_targets: set[str],
    rule: str = "auto",
) -> bool:
    """尝试按剧集/番剧规划入库。命中剧集命名返回 True（已写动作或 hold），否则返回 False。"""
    in_subdir = rec.path.parent.resolve() != Path(inbox_base).resolve()
    parent_name = rec.path.parent.name if in_subdir else ""
    parsed = parse_episode(rec.path.stem, parent_name)
    if not parsed:
        return False

    show_title, year, season, episode, is_anime_style = parsed
    ep_code = f"S{season:02d}E{episode:02d}"
    sdir = _season_dir_name(season)

    # 1. 优先离线匹配库内已有剧集/番剧目录
    existing_dir: Path | None = None
    for cand_text in (show_title, parent_name):
        key = normalize_show_key(cand_text)
        if key and key in series_index:
            existing_dir = series_index[key]
            break

    if existing_dir is not None:
        base_title = safe_dirname(_clean_base_title(existing_dir.name))
        dst = existing_dir / sdir / f"{base_title} - {ep_code}{rec.ext}"
        if str(dst) in seen_targets or dst.exists():
            plan.actions.append(
                Action(
                    op="hold",
                    src=str(rec.path),
                    reason=f"剧集 {existing_dir.name} 已存在 {ep_code}，跳过防覆盖",
                    series=existing_dir.name,
                    size=rec.size,
                )
            )
            return True
        seen_targets.add(str(dst))
        plan.actions.append(
            Action(
                op="move",
                src=str(rec.path),
                dst=str(dst),
                reason=f"归入已有剧集 {existing_dir.name} {ep_code}",
                series=existing_dir.name,
                size=rec.size,
            )
        )
        return True

    # 2. 新剧集/番剧：需要目标根 + 高置信识别（>=72分）
    if rule == "anime" or (rule == "auto" and is_anime_style and anime_root is not None):
        target_root = anime_root or series_root
    else:
        target_root = series_root or anime_root
    if target_root is None:
        plan.actions.append(
            Action(op="hold", src=str(rec.path), reason=f"识别到剧集 {show_title} {ep_code}，但未配置剧集/番剧目标库", size=rec.size)
        )
        return True

    cands: list[dict[str, Any]] = []
    if callable(search_fn):
        try:
            cands = _call_search(search_fn, show_title, year, search_cache)
        except Exception as exc:  # noqa: BLE001
            plan.actions.append(
                Action(op="hold", src=str(rec.path), reason=f"剧集识别失败：{exc.__class__.__name__}", size=rec.size)
            )
            return True

    top = cands[0] if cands else None
    score = float((top or {}).get("match_score") or 0)
    if not top or score < 72:
        best = f"{top.get('title')} / {top.get('year')} = {score:.0f}分" if top else "无候选"
        plan.actions.append(
            Action(
                op="hold",
                src=str(rec.path),
                reason=f"剧集识别不确定（{show_title} {ep_code} → {best}），请人工确认或补 TMDB 代理",
                size=rec.size,
            )
        )
        return True

    cand_title = str(top.get("title") or show_title)
    cand_year = str(top.get("year") or year or "")
    show_dir_name = safe_dirname(cand_title, cand_year)
    clean_title = safe_dirname(cand_title)
    if not show_dir_name or not clean_title:
        plan.actions.append(Action(op="hold", src=str(rec.path), reason="识别出的剧名不可用", size=rec.size))
        return True

    show_dir = target_root / show_dir_name
    dst = show_dir / sdir / f"{clean_title} - {ep_code}{rec.ext}"
    if str(dst) in seen_targets or dst.exists():
        plan.actions.append(
            Action(op="hold", src=str(rec.path), reason=f"目标已存在同季同集 {show_dir_name} {ep_code}", series=show_dir_name, size=rec.size)
        )
        return True

    seen_targets.add(str(dst))
    plan.actions.append(
        Action(
            op="ingest",
            src=str(rec.path),
            dst=str(dst),
            reason=f"识别剧集 {show_dir_name} {ep_code}（{score:.0f}分 / {top.get('source')}）",
            series=show_dir_name,
            size=rec.size,
            meta={"candidate": top, "media_type": "tv", "show_dir": str(show_dir)},
        )
    )
    return True
