"""Pure media domain utilities shared across spatial-album, spatial-lab, and CLI organizers."""

from media_core.bangumi_parser import (
    ParsedBangumiRelease,
    build_standard_anime_path,
    parse_bangumi_title,
    sanitize_filename_component,
)
from media_core.codes import (
    CARIB_CODE_RE,
    CODE_REGEX,
    FC2_CODE_RE,
    IGNORE_WORDS,
    JAV_CODE_RE,
    JAV_IGNORE_PREFIXES,
    extract_codes_from_text,
    normalize_code,
    parse_jav_code,
)
from media_core.dates import (
    format_date_label,
    format_month_label,
    normalize_photo_date,
)
from media_core.nfo import (
    build_movie_nfo,
    build_movie_nfo_bytes,
)
from media_core.titles import (
    CLEAN_PATTERNS,
    COMPILED_CLEAN_PATTERNS,
    JUNK_EXTENSIONS,
    NOISE_RE,
    SEASON_RE,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    clean_release_title,
    clean_title_noise,
    is_mac_junk,
    parse_movie_filename,
    split_query_variants,
)

__all__ = [
    "CARIB_CODE_RE",
    "CLEAN_PATTERNS",
    "CODE_REGEX",
    "COMPILED_CLEAN_PATTERNS",
    "FC2_CODE_RE",
    "IGNORE_WORDS",
    "JAV_CODE_RE",
    "JAV_IGNORE_PREFIXES",
    "JUNK_EXTENSIONS",
    "NOISE_RE",
    "SEASON_RE",
    "SUBTITLE_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "build_movie_nfo",
    "build_movie_nfo_bytes",
    "clean_release_title",
    "clean_title_noise",
    "extract_codes_from_text",
    "format_date_label",
    "format_month_label",
    "is_mac_junk",
    "normalize_code",
    "normalize_photo_date",
    "parse_jav_code",
    "parse_movie_filename",
    "split_query_variants",
]
