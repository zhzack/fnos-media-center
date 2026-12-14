"""Scrape candidate scoring and auto-acceptance guard.

Kept as a focused, pure-logic module so ``scraper_and_subs.py`` stays within
the file-size gate and every scoring rule can be unit-tested offline against
real mis-scraped cases (e.g. ``Oppenheimer (2023)`` vs 1980 BBC TV series,
``功夫熊猫2`` vs part 1, ``感官游戏`` vs ``游戏``, ``小鞋子`` vs ``鞋``).
"""

from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Any

AUTO_SCRAPE_MIN_SCORE = 62.0

_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_TECH_NOISE_RE = re.compile(
    r"\b(?:2160p|1080p|720p|480p|4k|x264|x265|h\.?264|h\.?265|hevc|10bit|ma10p|60fps|ddp?5\.?1|dts|aac|flac)\b",
    re.I,
)
_ROMAN_MAP = {"II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9"}
_CN_SEQ_MAP = {"二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}
_SEQ_EXPLICIT_RE = re.compile(
    r"(?:chapter|part|vol\.?|episode|season|第)\s*(\d{1,2}|[二三四五六七八九])\s*[部季集]?",
    re.I,
)
_SEQ_ROMAN_RE = re.compile(r"(?:[\s:：\-–—]+)(II|III|IV|VI|VII|VIII|IX)(?:$|[\s:：\-–—\(\[])")
_SEQ_DIGIT_RE = re.compile(
    r"(?:[\u4e00-\u9fffA-Za-z]{2,}[\s:：\-–—]*)([2-9])(?:$|[\s:：\-–—\(\[（【])"
)
_JAV_SOURCES = frozenset({"r18.dev", "javinfo.dev", "dmm"})


def norm_compare(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text or "").lower())


def extract_sequel_number(text: str) -> str | None:
    """提取续集编号（2..9），忽略 4 位年份与画质/音轨参数；原片/第 1 部返回 None。"""
    s = str(text or "").strip()
    if not s:
        return None
    s = _YEAR_RE.sub(" ", s)
    s = _TECH_NOISE_RE.sub(" ", s)
    # 去掉括号里的年份/附加信息
    s = re.sub(r"[\(\[（【][^\]\)）】]{0,40}[\]\)）】]", " ", s).strip()
    m = _SEQ_EXPLICIT_RE.search(s)
    if m:
        raw = m.group(1)
        val = _CN_SEQ_MAP.get(raw, raw)
        return None if val == "1" else val
    m = _SEQ_ROMAN_RE.search(s)
    if m:
        return _ROMAN_MAP.get(m.group(1))
    # 若存在副标题冒号（如 `变形金刚2：卷土重来`），优先检查主标题段
    head = re.split(r"[:：\-–—]", s, maxsplit=1)[0].strip()
    m = _SEQ_DIGIT_RE.search(head) or _SEQ_DIGIT_RE.search(s)
    if m:
        return m.group(1)
    return None


def score_scrape_candidate(
    cand: dict[str, Any],
    query_variants: list[str],
    *,
    target_year: str = "",
    media_hint: str = "",
    episode_count: int = 1,
) -> float:
    """Rank scrape candidates by title similarity, sequel/media/year alignment, and source quality."""
    c_title = str(cand.get("title") or "").strip()
    c_orig = str(cand.get("original_title") or "").strip()
    norm_cands = [norm_compare(x) for x in (c_title, c_orig) if norm_compare(x)]

    best_title_score = 0.0
    for q in query_variants:
        nq = norm_compare(q)
        if not nq:
            continue
        for nc in norm_cands:
            if nq == nc:
                best_title_score = max(best_title_score, 65.0)
                continue
            min_len = min(len(nq), len(nc))
            max_len = max(len(nq), len(nc))
            ratio = min_len / max_len if max_len else 0.0
            # 防止单字/超短词（如 `鞋` 命中 `小鞋子`、`游戏` 命中 `感官游戏`）借子串拿高分
            if min_len >= 2 and (nq in nc or nc in nq):
                if ratio >= 0.45 and not (len(nc) <= 2 and len(nq) >= 4):
                    best_title_score = max(best_title_score, 28.0 + 28.0 * ratio)
                else:
                    sm = SequenceMatcher(None, nq, nc).ratio()
                    best_title_score = max(best_title_score, 26.0 * sm)
            else:
                sm = SequenceMatcher(None, nq, nc).ratio()
                best_title_score = max(best_title_score, 34.0 * sm)

    score = best_title_score

    # 续集编号一致性校验（防止 `功夫熊猫2` 刮成第 1 部，或 `碟中谍4` 刮成 1996 第 1 部）
    q_seqs = {extract_sequel_number(q) for q in query_variants if q}
    q_seqs.discard(None)
    c_seqs = {extract_sequel_number(x) for x in (c_title, c_orig) if x}
    c_seqs.discard(None)
    if q_seqs:
        if q_seqs & c_seqs:
            score += 12.0
        elif c_seqs:
            score -= 35.0
        else:
            score -= 28.0
    elif c_seqs:
        score -= 18.0

    hint = media_hint.strip().lower()
    mtype = str(cand.get("media_type") or "").strip().lower()
    src = str(cand.get("source") or "").strip().lower()
    want_tv = hint in ("series", "tv") or episode_count > 1
    want_movie = hint == "movie" and episode_count <= 1

    if want_tv:
        if mtype in ("tv", "series", "anime"):
            score += 22.0
        elif mtype == "movie":
            score -= 26.0
    elif want_movie:
        if mtype == "movie":
            score += 20.0
        elif mtype == "tv":
            score -= 30.0

    if hint == "anime":
        if mtype in ("anime", "tv"):
            score += 10.0
        if src in ("bangumi", "jikan"):
            score += 12.0

    # 年份强约束：差 3~4 年重罚，差 >=5 年直接拉垮，防止 `Oppenheimer (2023)` 中标 1980 老剧
    cy = str(cand.get("year") or "").strip()[:4]
    ty = str(target_year or "").strip()[:4]
    if cy.isdigit() and ty.isdigit():
        diff = abs(int(cy) - int(ty))
        if diff == 0:
            score += 20.0
        elif diff == 1:
            score += 10.0
        elif diff == 2:
            score -= 6.0
        elif diff <= 4:
            score -= 24.0
        else:
            score -= 48.0

    source_bonus = {
        "javinfo.dev": 16.0,
        "r18.dev": 15.0,
        "dmm": 13.0,
        "tmdb": 12.0,
        "bangumi": 10.0,
        "douban": 7.0,
        "tvmaze": 6.0,
        "jikan": 5.0,
        "itunes": 4.0,
    }.get(src, 0.0)
    score += source_bonus

    if cand.get("poster_url"):
        score += 5.0
    if cand.get("fanart_url"):
        score += 3.0
    if cand.get("overview"):
        score += 3.0
    if float(cand.get("rating") or 0) > 0:
        score += 2.0
    if cand.get("actors"):
        score += 2.0
    # 弱标题保护：标题本身相似度很低（<28，如 2 字短词「游戏」撞「感官游戏」或单字「鞋」撞「小鞋子」）时，
    # 不允许靠“同年份 + 有海报 + TMDB 来源”的元数据加分硬抬过自动采纳门槛。
    if best_title_score < 28.0:
        score = min(score, best_title_score + 25.0)
    return round(score, 2)


def is_acceptable_auto_candidate(
    cand: dict[str, Any] | None,
    *,
    target_year: str = "",
    media_hint: str = "",
    episode_count: int = 1,
    min_score: float = AUTO_SCRAPE_MIN_SCORE,
) -> tuple[bool, str]:
    """自动/批量刮削采纳闸门：宁缺毋滥，拒绝低置信度、年份硬冲突或电影库误中剧集。"""
    if not isinstance(cand, dict) or not cand:
        return False, "无候选结果"
    src = str(cand.get("source") or "").strip().lower()
    mtype = str(cand.get("media_type") or "").strip().lower()
    if src in _JAV_SOURCES or mtype == "jav":
        return True, ""

    hint = media_hint.strip().lower()
    if hint == "movie" and episode_count <= 1 and mtype == "tv":
        return False, f"类型冲突（电影库拒绝自动采纳剧集候选「{cand.get('title') or ''}」）"

    cy = str(cand.get("year") or "").strip()[:4]
    ty = str(target_year or "").strip()[:4]
    if cy.isdigit() and ty.isdigit() and abs(int(cy) - int(ty)) >= 3:
        return False, f"年份严重冲突（目标 {ty}，候选「{cand.get('title') or ''}」为 {cy}）"

    score = float(cand.get("match_score") or 0.0)
    if score < min_score:
        return False, f"匹配置信度过低（候选「{cand.get('title') or ''}」仅 {score:.0f} 分 < {min_score:.0f} 分）"

    return True, ""


def extract_year_hint(text: str) -> str:
    """从目录名或文件名提取 4 位年份（1900~2099），无则返回空串。"""
    matches = _YEAR_RE.findall(str(text or ""))
    return matches[-1] if matches else ""


def pick_auto_candidate(
    cands: list[dict[str, Any]],
    *,
    target_year: str = "",
    media_hint: str = "",
    episode_count: int = 1,
    min_score: float = AUTO_SCRAPE_MIN_SCORE,
) -> tuple[dict[str, Any] | None, str]:
    """从已排序候选列表中选出首个通过自动采纳闸门的候选；全部不达标时返回 (None, 首条拒绝原因)。"""
    if not cands:
        return None, "无候选结果"
    first_reason = ""
    for cand in cands:
        ok, reason = is_acceptable_auto_candidate(
            cand,
            target_year=target_year,
            media_hint=media_hint,
            episode_count=episode_count,
            min_score=min_score,
        )
        if ok:
            return cand, ""
        if not first_reason:
            first_reason = reason
    return None, first_reason or "无高置信度候选"
