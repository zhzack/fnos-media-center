"""命名规范化：剥发布组前缀、解析 JAV 番号、生成规范文件名。

JAV 库的规范形态（与 `docs/22-media-library-layout.md` 一致）：

    <库根>/<片商>/<番号>/
        <番号>.mp4                    主视频（多段：<番号>-A.mp4 / <番号>-B.mp4）
        <番号>.nfo + movie.nfo        同一份元数据，两种命名都兼容
        poster.jpg + fanart.jpg       单数语义，一个夹只有一套

`hhd800.com@`、`4k688.com@`、`[ThZu.Cc]` 这类发布组前缀既破坏 `<stem>.nfo` 匹配，
也会进标题；统一在入库时剥掉。
"""

from __future__ import annotations

import re
from pathlib import Path

# 发布组 / 站点前缀：`hhd800.com@`、`www.abc.com@`、`abc@`、`18bt.net_`、`javbt.net_`
_PREFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*@\s*")
_DOMAIN_SEP_PREFIX_RE = re.compile(
    r"^(?:www\.)?[A-Za-z0-9][A-Za-z0-9-]*\.(?:com|net|org|cc|cn|tv|me|io|xyz|top|vip|info|la|to|gg|su|pw)[_\-\s]+",
    re.IGNORECASE,
)
# 方括号 / 中文书名号包裹的站点标记：[ThZu.Cc]、【高清影视之家发布 ...】
_BRACKET_RE = re.compile(r"^\s*(?:\[[^\]]{1,40}\]|【[^】]{1,60}】)\s*")
_SPACES_RE = re.compile(r"[\s_]+")

_SERIES_RE = re.compile(r"^(?P<series>[A-Z]{2,6})[-_ ]?(?P<rest>.+)$")
_FC2_RE = re.compile(r"^FC2(?:[-_ ]?(?:PPV))?[-_ ]?(?P<num>\d{5,8})$", re.IGNORECASE)
_NUMERIC_RE = re.compile(r"^(?P<num>\d{6})[-_](?P<sub>\d{3})(?:[-_ ](?P<tag>.+))?$")
_AMATEUR_RE = re.compile(r"^(?P<series>1PONDO|CARIB|CARIBBEAN|10MUSUME|HEYZO|TOKYO-HOT)[-_ ]?(?P<num>\d{4,8})$", re.IGNORECASE)

# 只是站点/语言标记，不参与命名
_IGNORED_TAGS = frozenset({"COM", "NET", "CC", "CN", "WWW", "CH", "C", "CHINESE", "中文", "中字"})

# 明确是"分碟 / 分段"的后缀，命名时保持 <番号>-<标记>
_PART_TAGS = frozenset({"A", "B", "C", "D", "CD1", "CD2", "CD3", "CD4", "PART1", "PART2", "PT1", "PT2", "1", "2", "上", "下", "前", "后"})


def strip_release_prefix(name: str) -> str:
    """剥掉文件名/目录名开头的站点与发布组标记，返回干净名字。"""
    out = str(name or "").strip()
    for _ in range(3):
        before = out
        out = _PREFIX_RE.sub("", out)
        out = _DOMAIN_SEP_PREFIX_RE.sub("", out)
        out = _BRACKET_RE.sub("", out)
        if out == before:
            break
    return out.strip()


def normalize_token(text: str) -> str:
    """统一分隔符：`MIDA 137ch` → `MIDA-137CH`。"""
    cleaned = strip_release_prefix(text)
    cleaned = _SPACES_RE.sub(" ", cleaned).strip()
    cleaned = cleaned.replace(" - ", "-").replace(" ", "-")
    return cleaned.strip("-")


def parse_jav(text: str) -> tuple[str, str, str] | None:
    """解析番号，返回 `(片商/series, 规范番号, 版本标记)`；不是番号则 None。

    >>> parse_jav("hhd800.com@MIDA-175.mp4")
    ('MIDA', 'MIDA-175', '')
    >>> parse_jav("MIDA 137ch")[1]
    'MIDA-137'
    >>> parse_jav("SNOS 197 60FPS FHD CH")[1:]
    ('SNOS-197', '60FPS FHD CH')
    """
    stem = Path(str(text or "")).stem if re.search(r"\.[A-Za-z0-9]{2,5}$", str(text or "")) else str(text or "")
    token = normalize_token(stem)
    if not token:
        return None
    token = token.upper()

    fc2 = _FC2_RE.match(token)
    if fc2:
        num = fc2.group("num")
        code = f"FC2-PPV-{num}" if "PPV" in token else f"FC2-{num}"
        return "FC2", code, ""

    numeric = _NUMERIC_RE.match(token)
    if numeric:
        return numeric.group("num"), f"{numeric.group('num')}-{numeric.group('sub')}", (numeric.group("tag") or "").strip("-")

    amateur = _AMATEUR_RE.match(token)
    if amateur:
        series = amateur.group("series").upper().replace("-", "")
        return series, f"{series}-{amateur.group('num')}", ""

    match = _SERIES_RE.match(token)
    if not match:
        return None
    series = match.group("series").upper()
    rest = match.group("rest").strip("- _")
    num_match = re.match(r"^(?P<num>\d{2,5})(?P<tail>.*)$", rest)
    if not num_match:
        return None
    num = num_match.group("num")
    tail = num_match.group("tail").strip("- _")
    # 没有分隔符时必须整串就是「片商+数字」或尾巴是短的纯字母版本标记，
    # 否则 `ST1000DM003-1CH162` 这类磁盘序列号会被误判成番号 ST-1000。
    if token[len(series) : len(series) + 1] not in ("-", "_", " "):
        if tail and (len(token) > 14 or len(tail) > 8 or not tail.isalnum() or tail[:1].isdigit()):
            return None
        if not tail and len(token) > 14:
            return None
    tag = clean_tag(tail)
    if tag.upper() in _IGNORED_TAGS:
        tag = ""
    return series, f"{series}-{num}", tag


def is_valid_code(code: str) -> bool:
    return bool(re.match(r"^[A-Z0-9]{2,10}(?:-[A-Z0-9]{1,6}){1,2}$", str(code or "")))


def clean_tag(tag: str) -> str:
    """把版本标记压成人能读的形式：`60FPS FHD CH` → `60FPS FHD CH`。"""
    out = strip_release_prefix(tag)
    out = re.sub(r"[\s_]+", " ", out).strip(" -")
    if len(out) > 1:
        out = out.replace("-", " ")
    out = re.sub(r"\s+", " ", out).strip()
    return out.upper() if out.isascii() else out


def video_target_name(code: str, tag: str, ext: str) -> str:
    """生成规范视频名：无标记 `<番号>.ext`；分碟 `<番号>-A.ext`；其它版本 `<番号> - 4K.ext`。"""
    ext = ext if ext.startswith(".") else f".{ext}"
    tag_clean = clean_tag(tag)
    if not tag_clean or tag_clean.upper() in {"CH", "C", "中文", "中字"}:
        return f"{code}{ext}"
    if tag_clean.upper() in _PART_TAGS:
        return f"{code}-{tag_clean.upper()}{ext}"
    return f"{code} - {tag_clean}{ext}"


def sidecar_target_name(kind: str, code: str, ext: str = ".jpg") -> str:
    if kind == "poster":
        return "poster.jpg"
    if kind == "fanart":
        return "fanart.jpg"
    if kind == "nfo":
        return f"{code}.nfo"
    if kind == "movie_nfo":
        return "movie.nfo"
    return f"{code}{ext}"


def guess_movie_title(stem: str) -> tuple[str, str]:
    """从发布名猜 `(片名, 年份)`；只用于给 TMDB 搜索打底，不做最终判定。"""
    name = strip_release_prefix(stem)
    match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name)
    if match:
        year = match.group(1)
        name = name[: match.start()].rstrip(" ._-[(")
    else:
        year = ""
    title = re.sub(r"[._]+", " ", name).strip(" -[]()")
    return title, year


def dirs_for_code(root: Path, series: str, code: str) -> Path:
    return Path(root) / series / code
