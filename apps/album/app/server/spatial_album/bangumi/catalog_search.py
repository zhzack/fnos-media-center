"""All-era Bangumi.tv catalog search and multi-source RSS URL builder."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Callable
from urllib.parse import quote
import xml.etree.ElementTree as ET

from media_core.bangumi_parser import ParsedBangumiRelease, parse_bangumi_title

logger = logging.getLogger("spatial_album.autobangumi")

_BTIH_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})", re.IGNORECASE)
_MIKAN_HASH_RE = re.compile(r"/Download/[^/]+/([A-Fa-f0-9]{40})\.torrent", re.IGNORECASE)


def norm_title_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text or "").lower())


def detect_feed_type(url: str) -> str:
    low = str(url or "").lower()
    if "acgnx" in low:
        return "acgnx"
    if "sukebei" in low:
        return "sukebei"
    if "mikan" in low:
        return "mikan"
    if "nyaa" in low:
        return "nyaa"
    if "dmhy" in low:
        return "dmhy"
    return "custom"


def build_source_rss_url(source: str, query: str, *, hide_jav: bool = False) -> tuple[str, str]:
    """Build normalized `(source_type, rss_url)` for Mikan, ACGNX, Nyaa, Sukebei, or DMHY."""
    q = str(query or "").strip()
    if not q:
        raise ValueError("番剧名称不能为空")
    src = str(source or "mikan").strip().lower()
    if src == "sukebei":
        if hide_jav:
            raise ValueError("当前已开启隐藏成人向内容，无法订阅 Sukebei")
        return "sukebei", f"https://sukebei.nyaa.si/?page=rss&q={quote(q)}&c=1_1&f=0"
    if src == "acgnx":
        return "acgnx", f"https://share.acgnx.se/rss.xml?keyword={quote(q)}"
    if src == "nyaa":
        return "nyaa", f"https://nyaa.si/?page=rss&q={quote(q)}&c=1_0&f=0"
    if src == "dmhy":
        return "dmhy", f"https://share.dmhy.org/topics/rss/rss.xml?keyword={quote(q)}"
    return "mikan", f"https://mikanani.me/RSS/Search?searchstr={quote(q)}"


def extract_desc_file_size(description_text: str) -> str:
    """Extract fallback file size like `7.6GB` from ACGNX RSS description HTML."""
    m = re.search(r"\|\s*([\d.]+\s*[KMGT]?i?B)\s*\|", str(description_text or ""), re.IGNORECASE)
    return m.group(1).upper() if m else ""


def _fmt_size_bytes(raw: Any) -> str:
    try:
        n = int(str(raw or "").strip())
    except ValueError:
        return str(raw or "").strip()
    if n <= 0:
        return ""
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{n / (1024 * 1024 * 1024):.2f} GB"


def parse_rss_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse Mikan, ACGNX, Nyaa, Sukebei, DMHY, and standard RSS XML into normalized torrent dicts."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as exc:
        raise ValueError(f"RSS XML 解析失败: {exc}") from exc

    items: list[dict[str, Any]] = []
    for el in root.findall(".//item"):
        raw_title = (el.findtext("title") or "").strip()
        if not raw_title:
            continue
        link = (el.findtext("link") or "").strip()
        guid = (el.findtext("guid") or "").strip()
        pub_date = (el.findtext("pubDate") or "").strip()
        torrent_url = ""
        magnet = ""
        file_size = ""
        info_hash = ""

        enc = el.find("enclosure")
        if enc is not None:
            e_url = (enc.attrib.get("url") or "").strip()
            e_len = (enc.attrib.get("length") or "").strip()
            if e_url.lower().startswith("magnet:"):
                magnet = e_url
            elif e_url:
                torrent_url = e_url
            if e_len and (not e_len.isdigit() or int(e_len) > 1024):
                file_size = _fmt_size_bytes(e_len)
        if not file_size:
            file_size = extract_desc_file_size(el.findtext("description") or "")

        for child in el:
            tag_low = child.tag.split("}", 1)[-1].lower()
            if tag_low == "torrent":
                for sub in child:
                    st = sub.tag.split("}", 1)[-1].lower()
                    if st == "contentlength" and not file_size and sub.text:
                        file_size = _fmt_size_bytes(sub.text)
                    elif st == "pubdate" and not pub_date and sub.text:
                        pub_date = sub.text.strip()
                    elif st == "link" and not torrent_url and sub.text:
                        torrent_url = sub.text.strip()
            elif tag_low == "infohash" and child.text:
                info_hash = child.text.strip().upper()
            elif tag_low == "size" and child.text and not file_size:
                file_size = child.text.strip()

        if not magnet and link.lower().startswith("magnet:"):
            magnet = link
        elif not torrent_url and link.lower().endswith(".torrent"):
            torrent_url = link

        if not info_hash:
            hm = _BTIH_RE.search(magnet) or _MIKAN_HASH_RE.search(torrent_url) or _MIKAN_HASH_RE.search(link)
            if hm:
                info_hash = hm.group(1).upper()
        if info_hash and not magnet and len(info_hash) in (32, 40):
            magnet = f"magnet:?xt=urn:btih:{info_hash}&dn={quote(raw_title)}"

        parsed: ParsedBangumiRelease = parse_bangumi_title(raw_title)
        dedup_seed = info_hash or torrent_url or magnet or guid or raw_title
        item_id = hashlib.sha1(dedup_seed.encode("utf-8")).hexdigest()[:16]
        items.append({
            "item_id": item_id,
            "raw_title": raw_title,
            "link": link,
            "torrent_url": torrent_url,
            "magnet": magnet,
            "info_hash": info_hash,
            "file_size": file_size,
            "published_at": pub_date,
            "parsed": parsed.to_dict(),
        })
    return items


def search_all_era_anime(
    query: str,
    *,
    http_get_json: Callable[[str], Any | None],
    subscribed_bangumi_ids: set[str],
    subscribed_title_keys: set[str],
    match_in_local: Callable[[str, str], int | None],
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Search Bangumi.tv subject API across all years/eras (completed, OVA, movies, and airing)."""
    clean_q = str(query or "").strip()
    if not clean_q:
        return []
    lim = max(1, min(25, int(limit or 20)))
    url = f"https://api.bgm.tv/search/subject/{quote(clean_q)}?type=2&responseGroup=small&max_results={lim}"
    data = http_get_json(url)
    raw_list = data.get("list") if isinstance(data, dict) else None
    if not isinstance(raw_list, list):
        return []

    out: list[dict[str, Any]] = []
    for it in raw_list:
        if not isinstance(it, dict):
            continue
        bid = str(it.get("id") or "")
        cn_name = str(it.get("name_cn") or "").strip()
        orig_name = str(it.get("name") or "").strip()
        display = cn_name or orig_name
        if not display:
            continue
        imgs = it.get("images") if isinstance(it.get("images"), dict) else {}
        poster = str(imgs.get("large") or imgs.get("common") or imgs.get("medium") or "")
        air_date = str(it.get("air_date") or "").strip()
        year_m = re.match(r"(\d{4})", air_date)
        year = year_m.group(1) if year_m else ""
        rating = float(((it.get("rating") or {}).get("score")) or 0.0) if isinstance(it.get("rating"), dict) else 0.0
        sub = (
            (bid and bid in subscribed_bangumi_ids)
            or norm_title_key(display) in subscribed_title_keys
            or (bool(orig_name) and norm_title_key(orig_name) in subscribed_title_keys)
        )
        local_mid = match_in_local(display, orig_name)
        out.append({
            "bangumi_id": bid,
            "title": display,
            "original_title": orig_name,
            "air_date": air_date,
            "year": year,
            "air_weekday": int(it.get("air_weekday") or 0),
            "rating": round(rating, 1),
            "poster_url": poster,
            "summary": str(it.get("summary") or "")[:180],
            "subscribed": bool(sub),
            "in_library": local_mid is not None,
            "local_movie_id": local_mid,
        })
    return out


def annotate_rules_with_library(rules: list[dict[str, Any]], movie_store: Any) -> list[dict[str, Any]]:
    """Attach `local_movie_id` and `in_library` to each serialized bangumi rule via movie store title index."""
    if not rules or movie_store is None:
        return rules
    try:
        local_idx = movie_store._local_title_index(exclude_jav=True)
    except Exception as exc:
        logger.debug("Build local movie index for bangumi rules skipped: %s", exc)
        return [{**r, "local_movie_id": None, "in_library": False} for r in rules]

    out: list[dict[str, Any]] = []
    for r in rules:
        mid = movie_store._match_in_local(
            str(r.get("official_title") or ""),
            str(r.get("raw_title") or ""),
            local_idx,
        )
        out.append({**r, "local_movie_id": mid, "in_library": mid is not None})
    return out


_INFOBOX_KEYS = (
    "中文名",
    "话数",
    "放送开始",
    "放送星期",
    "导演",
    "原作",
    "动画制作",
    "人物设定",
    "音乐",
    "别名",
)


def _format_infobox(raw_box: Any) -> list[dict[str, str]]:
    if not isinstance(raw_box, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_box:
        if not isinstance(item, dict):
            continue
        k = str(item.get("key") or "").strip()
        if not k or k in seen or k not in _INFOBOX_KEYS:
            continue
        val = item.get("value")
        if isinstance(val, list):
            parts = [str(x.get("v") if isinstance(x, dict) else x).strip() for x in val]
            v_str = " / ".join([p for p in parts if p][:4])
        else:
            v_str = str(val or "").strip()
        if v_str:
            seen.add(k)
            out.append({"key": k, "value": v_str})
    return out


def fetch_subject_detail(
    bangumi_id: str,
    *,
    http_get_json: Callable[[str], Any | None],
    cache_get: Callable[[str, str, int], Any | None],
    cache_set: Callable[[str, str, Any, str, str], None],
    rules: list[dict[str, Any]],
    movie_store: Any,
) -> dict[str, Any]:
    """Fetch and cache full Bangumi.tv subject metadata (synopsis, tags, staff, eps) with live local links."""
    bid = str(bangumi_id or "").strip()
    if not bid.isdigit():
        raise ValueError("无效的 Bangumi 条目 ID")

    raw = cache_get("bangumi_subject", bid, 24 * 3600)
    if not isinstance(raw, dict) or not raw.get("id"):
        fetched = http_get_json(f"https://api.bgm.tv/v0/subjects/{bid}")
        if not isinstance(fetched, dict) or not fetched.get("id"):
            raise RuntimeError(f"未能从 Bangumi.tv 获取条目 {bid} 详情")
        raw = fetched
        cache_set("bangumi_subject", bid, raw, str(raw.get("name_cn") or raw.get("name") or bid).lower(), "bangumi")

    cn_name = str(raw.get("name_cn") or "").strip()
    orig_name = str(raw.get("name") or "").strip()
    title = cn_name or orig_name or f"Bangumi #{bid}"
    imgs = raw.get("images") if isinstance(raw.get("images"), dict) else {}
    poster = str(imgs.get("large") or imgs.get("common") or imgs.get("medium") or "")
    rating_obj = raw.get("rating") if isinstance(raw.get("rating"), dict) else {}
    tags_raw = raw.get("tags") if isinstance(raw.get("tags"), list) else []
    tags = [str(t.get("name") or "").strip() for t in tags_raw if isinstance(t, dict) and t.get("name")][:10]
    infobox = _format_infobox(raw.get("infobox"))

    sub_rule_id = ""
    t_key = norm_title_key(title)
    o_key = norm_title_key(orig_name)
    for r in rules:
        if str(r.get("bangumi_id") or "") == bid:
            sub_rule_id = str(r.get("rule_id") or "")
            break
        rk = norm_title_key(str(r.get("official_title") or ""))
        if rk and (rk == t_key or (o_key and rk == o_key)):
            sub_rule_id = str(r.get("rule_id") or "")
            break

    local_mid: int | None = None
    if movie_store is not None:
        try:
            local_idx = movie_store._local_title_index(exclude_jav=True)
            local_mid = movie_store._match_in_local(title, orig_name, local_idx)
        except Exception:
            local_mid = None

    return {
        "bangumi_id": bid,
        "title": title,
        "original_title": orig_name,
        "poster_url": poster,
        "summary": str(raw.get("summary") or "").strip(),
        "air_date": str(raw.get("date") or "").strip(),
        "platform": str(raw.get("platform") or "").strip(),
        "eps": int(raw.get("eps") or 0),
        "total_episodes": int(raw.get("total_episodes") or raw.get("eps") or 0),
        "rating": round(float(rating_obj.get("score") or 0.0), 1),
        "rating_total": int(rating_obj.get("total") or 0),
        "rank": int(rating_obj.get("rank") or 0),
        "tags": tags,
        "infobox": infobox,
        "bgm_url": f"https://bgm.tv/subject/{bid}",
        "subscribed": bool(sub_rule_id),
        "rule_id": sub_rule_id,
        "in_library": local_mid is not None,
        "local_movie_id": local_mid,
    }
