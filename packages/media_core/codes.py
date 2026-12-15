"""JAV code parsing, normalization, and text extraction (pure stdlib)."""

from __future__ import annotations

import re

JAV_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]{2,6})[-_ ]?(\d{2,5})"
    r"(?=$|[^A-Za-z0-9]|(?:ch|chs|cht|zh|cn|uc|un|uncensored|sub|subs|hack|leak|fhd|uhd|4k|hd|vr|cd\d*|pt\d*|part\d*|[cusra])(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
FC2_CODE_RE = re.compile(r"FC2[-_]?(?:PPV)?[-_]?(\d{5,7})", re.IGNORECASE)
CARIB_CODE_RE = re.compile(r"(\d{6})[-_](\d{3})")

CODE_REGEX = re.compile(
    r"(?<![A-Za-z0-9])(?:FC2[-_]?(?:PPV)?[-_]?\d{5,7}|\d{6}[-_]\d{3}|[A-Za-z]{2,6}[-_]?\d{2,5})"
    r"(?=$|[^A-Za-z0-9]|(?:ch|chs|cht|zh|cn|uc|un|uncensored|sub|subs|hack|leak|fhd|uhd|4k|hd|vr|cd\d*|pt\d*|part\d*|[cusra])(?![A-Za-z0-9]))",
    re.IGNORECASE,
)

JAV_IGNORE_PREFIXES = {
    "HTTP", "HTTPS", "PAGE", "SIZE", "PART", "DISC", "TRACK", "EP", "CD", "BD", "DVD",
    "DDP", "ATMOS", "H264", "H265", "H266", "X264", "X265", "X266", "HEVC", "AVC", "AAC",
    "FLAC", "WEB", "WEBDL", "WEBRIP", "BDRIP", "BLURAY", "REMUX", "NF", "TV", "OVA", "OP",
    "ED", "SP", "PV", "CM", "MA", "MA10P", "RAW", "FLUX", "PSYCHD", "AMZN", "DV", "DVH",
    "DOVI", "HLG", "HDR", "SDR", "FPS", "MBPS", "KBPS", "MPEG", "DIVX", "XVID", "SHA",
    "USB", "DDR", "WIN", "IOS", "MAC", "FHD", "UHD", "HD", "SD", "JAV", "CHS", "CHT",
    "DTS", "AC", "EAC", "MP", "VP", "AV", "HHD", "SEASON", "MOVIE", "YEAR", "THE", "AND", "FOR",
}

_NON_JAV_CODEC_NUMS = {"264", "265", "266", "480", "576", "720", "1080", "2160"}

IGNORE_WORDS = JAV_IGNORE_PREFIXES | {
    "ACTOR", "MODEL", "VIDEO", "VIDEOS", "WATCH", "HTML", "INDEX", "HOME", "TAGS",
    "TYPE", "POST", "DATE", "VIEW", "VIEWS", "FULL", "TRUE", "FALSE", "NONE", "NULL",
    "UTF", "GBK", "IPV4", "IPV6", "HASH", "INFO", "UUID", "JSON", "USER", "ADMIN",
    "1080P", "720P", "4K",
}


def parse_jav_code(name: str) -> tuple[str, str] | None:
    """Extract `(series_prefix, standard_code)` from filenames or folders, ignoring tech tokens and years."""
    clean = re.sub(r"[\(\[][0-9a-fA-F]{8}[\)\]]", "", name).strip()
    clean = re.sub(r"^.*?@", "", clean).strip()
    clean = re.sub(r"^[\[【][^\]】]*[\]】]", "", clean).strip()
    m_fc2 = FC2_CODE_RE.search(clean)
    if m_fc2:
        return "FC2", f"FC2-PPV-{m_fc2.group(1)}"
    m_carib = CARIB_CODE_RE.search(clean)
    if m_carib:
        return "CARIB", f"{m_carib.group(1)}-{m_carib.group(2)}"
    for m in JAV_CODE_RE.finditer(clean):
        pref = m.group(1).upper()
        num_str = m.group(2)
        if pref in JAV_IGNORE_PREFIXES:
            continue
        raw_match = m.group(0)
        has_space = " " in raw_match
        # Never confuse `Title 2023` or `Title 1999` (space + 4-digit year) with a JAV code!
        if has_space and len(num_str) == 4 and 1920 <= int(num_str) <= 2039:
            continue
        # Never confuse space-separated codec/resolution numbers like `DVH 265` / `HEVC 1080` with JAV codes
        if has_space and num_str in _NON_JAV_CODEC_NUMS:
            continue
        return pref, f"{pref}-{num_str}"
    return None


def normalize_code(raw: str) -> str | None:
    """Normalize raw JAV code token into canonical uppercase format (e.g. `cawd980 -> CAWD-980`)."""
    c = raw.strip().upper()
    if c in IGNORE_WORDS or len(c) < 5:
        return None

    if c.startswith("FC2"):
        m_fc2 = FC2_CODE_RE.fullmatch(c)
        if m_fc2:
            return f"FC2-PPV-{m_fc2.group(1)}"
        return re.sub(r"FC2[-_]?(?:PPV)?[-_]?", "FC2-PPV-", c)

    if re.match(r"^\d{6}[-_]\d{3}$", c):
        return c.replace("_", "-")

    for pat in (
        r"^([A-Z]{2,6})(\d{2,5})(?:CH|CHS|CHT|ZH|CN|UC|UN|C|U|S|R|HD|FHD|UHD|4K)?$",
        r"^([A-Z]{2,6})[-_](\d{2,5})(?:CH|CHS|CHT|ZH|CN|UC|UN|C|U|S|R|HD|FHD|UHD|4K)?$",
    ):
        m = re.match(pat, c)
        if m:
            prefix, num = m.groups()
            if prefix not in IGNORE_WORDS:
                return f"{prefix}-{num}"
    return None


def extract_codes_from_text(text: str) -> list[str]:
    """Extract unique canonical JAV codes from text or HTML in order of appearance."""
    codes: list[str] = []
    seen: set[str] = set()
    for item in CODE_REGEX.findall(text):
        norm = normalize_code(item)
        if norm and norm not in seen:
            seen.add(norm)
            codes.append(norm)
    return codes
