"""Regression and contract tests for shared `media_core` and `media_clients` packages."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES_DIR = REPO_ROOT / "packages"
ALBUM_SERVER_DIR = REPO_ROOT / "fnos-apps" / "spatial_album" / "app" / "server"
ORGANIZER_DIR = REPO_ROOT / "services" / "media-organizer"

for extra_dir in (PACKAGES_DIR, ALBUM_SERVER_DIR):
    if str(extra_dir) not in sys.path:
        sys.path.insert(0, str(extra_dir))

from media_clients.tmdb import TmdbClient  # noqa: E402
from media_core.codes import extract_codes_from_text, normalize_code, parse_jav_code  # noqa: E402
from media_core.dates import format_date_label, format_month_label, normalize_photo_date  # noqa: E402
from media_core.nfo import build_movie_nfo  # noqa: E402
from media_core.titles import clean_release_title, parse_movie_filename  # noqa: E402
from spatial_album import album_scanner, scraper_and_subs  # noqa: E402
from spatial_lab import nas_photos  # noqa: E402


def _load_organizer_module(filename: str, mod_name: str):
    path = ORGANIZER_DIR / filename
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    old_sys_path = list(sys.path)
    if str(ORGANIZER_DIR) not in sys.path:
        sys.path.insert(0, str(ORGANIZER_DIR))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = old_sys_path
    return mod


def test_media_core_imports_without_web_or_http_dependencies():
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(PACKAGES_DIR)!r}); "
        "import media_core, media_core.dates, media_core.codes, media_core.titles, media_core.nfo; "
        "forbidden = {'fastapi', 'starlette', 'httpx', 'requests', 'sqlite3', 'uvicorn'}; "
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in forbidden); "
        "assert not loaded, f'Unexpected heavy imports in media_core: {loaded}'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_no_hardcoded_tmdb_key_anywhere_in_repo():
    """全仓扫描：不允许出现「看起来像 TMDB key 的 32 位十六进制字面量」。

    这里刻意不写密钥原文——哨兵测试自己带着密钥，轮换就等于没轮换。
    改为两条规则，任何一条命中即失败：

    1. 一行里同时出现 `tmdb`（不分大小写）和 32 位十六进制字面量；
    2. 读 `TMDB_API_KEY` 时，`environ.get` 的第二个参数是非空字符串
       （环境变量可以有兜底，但不能兜一个真 key 进去）。

    扫描范围是仓库里的文本源码，跳过依赖、构建产物与数据目录。
    """
    hex32 = re.compile(r"['\"]([0-9a-fA-F]{32})['\"]")
    tmdb_hint = re.compile(r"tmdb", re.IGNORECASE)
    env_with_default = re.compile(
        r"environ\.get\(\s*['\"]TMDB_API_KEY['\"]\s*,\s*['\"][^'\"]+['\"]"
    )
    skip_dirs = {
        ".git", "node_modules", "__pycache__", ".venv", "_venv-s3l",
        "outputs", "models", "dist", "build", ".mypy_cache", ".pytest_cache",
    }
    suffixes = {".py", ".json", ".sh", ".yml", ".yaml", ".ts", ".js", ".vue", ".md"}

    problems: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if any(part in skip_dirs for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            if hex32.search(line) and tmdb_hint.search(line):
                problems.append(f"{rel}:{lineno} 疑似明文 TMDB key")
            if env_with_default.search(line):
                problems.append(f"{rel}:{lineno} TMDB_API_KEY 的默认值不是空串")

    assert not problems, "发现明文密钥或非空兜底：\n" + "\n".join(problems)


@pytest.mark.parametrize(
    ("date_time", "file_path", "file_name", "expected"),
    [
        ("2024:05:06 12:30:00", "/lib/a.jpg", "a.jpg", ("2024-05", "2024-05-06", "2024-05-06T12:30:00")),
        (None, "/photos/2025年03月09日/IMG_01.jpg", "IMG_01.jpg", ("2025-03", "2025-03-09", "2025-03-09T00:00:00")),
        ("", "/photos/VID_20250606_183045.mp4", "VID_20250606_183045.mp4", ("2025-06", "2025-06-06", "2025-06-06T18:30:45")),
        ("", "/photos/misc/readme.jpg", "readme.jpg", ("unknown", "unknown", "0000-00-00T00:00:00")),
    ],
)
def test_date_normalization_parity_across_modules(date_time, file_path, file_name, expected):
    core_res = normalize_photo_date(date_time, file_path=file_path, file_name=file_name)
    album_res = album_scanner.normalize_photo_date(date_time, file_path=file_path, file_name=file_name)
    lab_res = nas_photos._normalize_photo_date(date_time, file_path=file_path, file_name=file_name)
    assert core_res == expected
    assert album_res == core_res
    assert lab_res == core_res

    assert album_scanner.format_date_label(core_res[1]) == format_date_label(core_res[1])
    assert nas_photos._format_date_label(core_res[1]) == format_date_label(core_res[1])
    assert album_scanner.format_month_label(core_res[0]) == format_month_label(core_res[0])
    assert nas_photos._format_month_label(core_res[0]) == format_month_label(core_res[0])


def test_jav_code_parsing_parity_across_modules():
    code_parser = _load_organizer_module("code_parser.py", "organizer_code_parser_test")

    samples = [
        ("[1080p]CAWD-980.mp4", ("CAWD", "CAWD-980")),
        ("snos477.mkv", ("SNOS", "SNOS-477")),
        ("FC2-PPV-1234567.mp4", ("FC2", "FC2-PPV-1234567")),
        ("112214-123 uncensored.mp4", ("CARIB", "112214-123")),
        ("Inception.2010.1080p.WEB-DL.x265-FLUX.mkv", None),
    ]
    for raw, expected in samples:
        assert parse_jav_code(raw) == expected
        assert scraper_and_subs.parse_jav_code(raw) == expected
        if expected:
            extracted = code_parser.extract_codes_from_text(raw)
            assert expected[1] in extracted
            if expected[0] == "CARIB":
                assert code_parser.normalize_code(expected[1].replace("-", "_")) == expected[1]
            else:
                assert code_parser.normalize_code(expected[1].replace("-", "").lower()) == expected[1]

    blob = "CAWD-980 H265 1080P cawd980 fc2-ppv-7654321 112214-123 HTTP"
    assert extract_codes_from_text(blob) == code_parser.extract_codes_from_text(blob) == [
        "CAWD-980",
        "FC2-PPV-7654321",
        "112214-123",
    ]
    assert normalize_code("http") is None


def test_title_cleanup_and_movie_parser_parity():
    movie_parser = _load_organizer_module("movie_parser.py", "organizer_movie_parser_test")

    title, year, kind = clean_release_title("Love.Death.and.Robots.S01E01.1080p.WEB-DL.x265-FLUX.mkv")
    assert title == "Love Death and Robots"
    assert year == ""
    assert kind == "tv"
    assert scraper_and_subs._clean_search_query("Oppenheimer.2023.2160p.BluRay.x265-WiKi.mkv") == (
        "Oppenheimer",
        "2023",
        "",
    )

    sample_file = "Hope.2013.素媛.韩语中字.1080p.BluRay.mkv"
    parsed_core = parse_movie_filename(sample_file)
    parsed_org = movie_parser.parse_movie_filename(sample_file)
    assert parsed_core == parsed_org
    assert parsed_core["primary_title"] == "素媛"
    assert parsed_core["year"] == "2013"


def test_nfo_generation_parity_and_xml_escaping():
    scrape_movies = _load_organizer_module("scrape_movies.py", "organizer_scrape_movies_test")
    sample_meta = {
        "tmdb_id": 603,
        "title": "Love, Death & Robots <Special>",
        "original_title": "Love, Death & Robots",
        "year": "2019",
        "release_date": "2019-03-15",
        "rating": 8.3,
        "runtime": 15,
        "overview": "Sci-fi anthology & stories <v1>.",
        "genres": ["科幻", "动画"],
        "directors": ["Tim Miller"],
        "actors": ["Scott Whyte", "Nolan North"],
    }
    xml_org = scrape_movies.build_movie_nfo(sample_meta, poster_name="p.jpg", fanart_name="f.jpg")
    xml_core = build_movie_nfo(sample_meta, poster_name="p.jpg", fanart_name="f.jpg", include_extended=True)
    assert xml_org == xml_core

    root = ET.fromstring(xml_org)
    assert root.findtext("title") == "Love, Death & Robots <Special>"
    assert root.findtext("tmdbid") == "603"
    assert [el.text for el in root.findall("genre")] == ["科幻", "动画"]
    assert [el.text for el in root.findall("actor/name")] == ["Scott Whyte", "Nolan North"]


def test_tmdb_client_injection_and_mocked_responses():
    # Empty API key never triggers network and cleanly returns empty results
    calls: list[str] = []

    def fail_if_called(url: str):
        calls.append(url)
        raise AssertionError("network callable must not run when api_key is empty")

    empty_cli = TmdbClient(api_key="", get_json=fail_if_called)
    assert empty_cli.search("Oppenheimer") == []
    assert empty_cli.search_raw_movie("Oppenheimer") is None
    assert empty_cli.get_details(872585) is None
    assert calls == []

    # Mocked TMDB endpoints
    def fake_get(url: str):
        calls.append(url)
        if "/search/multi?" in url:
            return {
                "results": [
                    {
                        "id": 872585,
                        "media_type": "movie",
                        "title": "奥本海默",
                        "original_title": "Oppenheimer",
                        "release_date": "2023-07-21",
                        "vote_average": 8.12,
                        "overview": "Biography",
                        "poster_path": "/p.jpg",
                        "backdrop_path": "/b.jpg",
                    }
                ]
            }
        if "/movie/872585?" in url:
            return {
                "id": 872585,
                "title": "奥本海默",
                "original_title": "Oppenheimer",
                "release_date": "2023-07-21",
                "vote_average": 8.15,
                "runtime": 180,
                "overview": "Detailed overview",
                "genres": [{"name": "历史"}],
                "credits": {
                    "crew": [{"name": "Christopher Nolan", "job": "Director"}],
                    "cast": [{"name": "Cillian Murphy"}],
                },
                "poster_path": "/p2.jpg",
                "backdrop_path": "/b2.jpg",
            }
        return None

    client = TmdbClient(api_key="test-key-123", get_json=fake_get)
    cands = client.search("Oppenheimer", year="2023")
    assert len(cands) == 1
    assert cands[0]["source_id"] == 872585
    assert "api_key=test-key-123" in calls[0]

    enriched = client.enrich_candidate(cands[0])
    assert enriched["runtime_min"] == 180
    assert enriched["directors"] == ["Christopher Nolan"]
    assert enriched["actors"] == ["Cillian Murphy"]
    assert enriched["poster_url"].endswith("/p2.jpg")


def test_scraper_config_isolation_over_globals(monkeypatch: pytest.MonkeyPatch):
    captured: list[str] = []

    def fake_search_tmdb(q: str, year: str = "", endpoint: str = "multi", *, config=None):
        cfg = scraper_and_subs._resolve_config(config)
        captured.append(f"{cfg.tmdb_api_key}:{cfg.http_proxy}:{q}")
        return []

    monkeypatch.setattr(scraper_and_subs, "_search_tmdb", fake_search_tmdb)
    cfg_a = scraper_and_subs.ScraperConfig(tmdb_api_key="key-A", http_proxy="http://127.0.0.1:7897")
    cfg_b = scraper_and_subs.ScraperConfig(tmdb_api_key="key-B", http_proxy="")
    scraper_and_subs.search_network_candidates("Inception", source="tmdb", config=cfg_a)
    scraper_and_subs.search_network_candidates("Inception", source="tmdb", config=cfg_b)
    assert captured == [
        "key-A:http://127.0.0.1:7897:Inception",
        "key-B::Inception",
    ]
