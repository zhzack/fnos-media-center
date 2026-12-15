"""刮削打分、源分流与自动采纳闸门回归测试（全部取材于 NAS 线上真实错刮案例）。"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import scraper_and_subs  # noqa: E402
from spatial_album.scrape_scoring import (  # noqa: E402
    extract_sequel_number,
    extract_year_hint,
    pick_auto_candidate,
    score_scrape_candidate,
)


def _scored(cand: dict, queries: list[str], *, target_year: str = "", media_hint: str = "movie", episode_count: int = 1) -> dict:
    sc = score_scrape_candidate(
        cand,
        queries,
        target_year=target_year,
        media_hint=media_hint,
        episode_count=episode_count,
    )
    return {**cand, "match_score": sc}


def test_extract_sequel_number_and_year_hint():
    assert extract_sequel_number("功夫熊猫2") == "2"
    assert extract_sequel_number("碟中谍4：幽灵协议") == "4"
    assert extract_sequel_number("Mission: Impossible II") == "2"
    assert extract_sequel_number("John Wick Chapter 4 (2023)") == "4"
    assert extract_sequel_number("2001太空漫游") is None
    assert extract_sequel_number("Oppenheimer (2023)") is None
    assert extract_year_hint("Oppenheimer (2023)") == "2023"
    assert extract_year_hint("Pride And Prejudice (2005)") == "2005"


def test_rejects_wrong_year_and_tv_candidates_for_movie_library():
    # 案例 1：Oppenheimer (2023) 拒绝 1980 BBC 老剧
    bad_opp = _scored(
        {"source": "tvmaze", "media_type": "tv", "title": "Oppenheimer", "original_title": "Oppenheimer", "year": "1980", "overview": "x", "poster_url": "p"},
        ["Oppenheimer"],
        target_year="2023",
        media_hint="movie",
    )
    picked, reason = pick_auto_candidate([bad_opp], target_year="2023", media_hint="movie")
    assert picked is None and ("类型冲突" in reason or "年份" in reason)

    # 案例 2：Pride And Prejudice (2005) 拒绝 1940 黑白老版
    bad_pp = _scored(
        {"source": "douban", "media_type": "movie", "title": "傲慢与偏见", "original_title": "Pride and Prejudice", "year": "1940", "poster_url": "p"},
        ["Pride And Prejudice"],
        target_year="2005",
        media_hint="movie",
    )
    picked, reason = pick_auto_candidate([bad_pp], target_year="2005", media_hint="movie")
    assert picked is None and "年份" in reason

    # 案例 3：Paprika (2006) 拒绝 2018 幼儿动画剧
    bad_pap = _scored(
        {"source": "tvmaze", "media_type": "tv", "title": "Paprika", "original_title": "Paprika", "year": "2018", "poster_url": "p"},
        ["Paprika"],
        target_year="2006",
        media_hint="movie",
    )
    picked, _ = pick_auto_candidate([bad_pap], target_year="2006", media_hint="movie")
    assert picked is None

    # 正例：Oppenheimer (2023) 真正电影候选应高分通过
    good_opp = _scored(
        {"source": "tmdb", "media_type": "movie", "title": "奥本海默", "original_title": "Oppenheimer", "year": "2023", "poster_url": "p", "overview": "x"},
        ["Oppenheimer"],
        target_year="2023",
        media_hint="movie",
    )
    picked, reason = pick_auto_candidate([bad_opp, good_opp], target_year="2023", media_hint="movie")
    assert picked is not None and picked["year"] == "2023" and reason == ""


def test_rejects_short_substring_and_wrong_sequel_matches():
    # 案例 4：感官游戏 (1999) 不能被 2 字短标题「游戏」冒充
    bad_game = _scored(
        {"source": "tmdb", "media_type": "movie", "title": "游戏", "original_title": "JEU", "year": "1999", "poster_url": "p"},
        ["感官游戏"],
        target_year="1999",
        media_hint="movie",
    )
    picked, _ = pick_auto_candidate([bad_game], target_year="1999", media_hint="movie")
    assert picked is None

    # 案例 5：小鞋子 (1997) 不能被单字「鞋」冒充
    bad_shoe = _scored(
        {"source": "tmdb", "media_type": "movie", "title": "鞋", "original_title": "Shoes", "year": "1997"},
        ["小鞋子"],
        target_year="1997",
        media_hint="movie",
    )
    picked, _ = pick_auto_candidate([bad_shoe], target_year="1997", media_hint="movie")
    assert picked is None

    # 案例 6：功夫熊猫2 优先选第 2 部；若只返回第 1 部应拒写
    kfp1 = _scored(
        {"source": "tmdb", "media_type": "movie", "title": "功夫熊猫", "original_title": "Kung Fu Panda", "year": "2008", "poster_url": "p"},
        ["功夫熊猫2"],
        media_hint="movie",
    )
    kfp2 = _scored(
        {"source": "tmdb", "media_type": "movie", "title": "功夫熊猫2", "original_title": "Kung Fu Panda 2", "year": "2011", "poster_url": "p"},
        ["功夫熊猫2"],
        media_hint="movie",
    )
    assert kfp2["match_score"] > kfp1["match_score"] + 30
    picked_only_1, _ = pick_auto_candidate([kfp1], media_hint="movie")
    assert picked_only_1 is None
    picked_both, _ = pick_auto_candidate([kfp2, kfp1], media_hint="movie")
    assert picked_both is not None and picked_both["title"] == "功夫熊猫2"

    # 案例 7：碟中谍2 拒绝网大「王牌碟中谍之朝阳群众」
    bad_mi2 = _scored(
        {"source": "tmdb", "media_type": "movie", "title": "王牌碟中谍之朝阳群众", "original_title": "", "year": "2016", "poster_url": "p"},
        ["碟中谍2"],
        media_hint="movie",
    )
    picked_mi2, _ = pick_auto_candidate([bad_mi2], media_hint="movie")
    assert picked_mi2 is None


def test_movie_auto_search_skips_tvmaze_and_bangumi(monkeypatch):
    called: list[str] = []

    def _rec(name: str, result: list[dict] | None = None):
        def _fn(*args, **kwargs):
            called.append(name)
            return list(result or [])
        return _fn

    monkeypatch.setattr(scraper_and_subs, "_search_tmdb", _rec("tmdb"))
    monkeypatch.setattr(scraper_and_subs, "_search_bangumi", _rec("bangumi"))
    monkeypatch.setattr(scraper_and_subs, "_search_tvmaze", _rec("tvmaze"))
    monkeypatch.setattr(scraper_and_subs, "_search_douban", _rec("douban"))
    monkeypatch.setattr(scraper_and_subs, "_search_itunes", _rec("itunes"))
    monkeypatch.setattr(scraper_and_subs, "_search_jikan", _rec("jikan"))

    # 电影库自动搜索不调用 tvmaze / bangumi / jikan
    scraper_and_subs.search_network_candidates("Oppenheimer (2023)", source="auto", media_hint="movie")
    assert "tmdb" in called and "douban" in called
    assert "tvmaze" not in called and "bangumi" not in called and "jikan" not in called

    # 番剧/剧集仍正常调用 bangumi / tvmaze / jikan
    called.clear()
    scraper_and_subs.search_network_candidates("Frieren", source="auto", media_hint="anime", episode_count=12)
    assert "bangumi" in called and "tvmaze" in called and "jikan" in called


def test_jav_candidate_passes_auto_gate():
    jav = {"source": "r18.dev", "media_type": "jav", "code": "SONE-760", "title": "SONE-760 Sample"}
    picked, reason = pick_auto_candidate([jav], media_hint="jav")
    assert picked is not None and reason == ""


def test_shared_cross_language_scrape_scoring_fixture():
    """与前端 Vitest 共用同一份 JSON 夹具，锁死前后端刮削打分与采纳闸门行为一致。"""
    import json

    fixture_path = REPO_ROOT / "tests" / "fixtures" / "scrape_scoring_cases.json"
    data = json.loads(fixture_path.read_text(encoding="utf-8"))

    for item in data["sequel_cases"]:
        assert extract_sequel_number(item["text"]) == item["expected"], item

    for case in data["pick_cases"]:
        scored = [
            _scored(
                cand,
                case["queries"],
                target_year=case.get("target_year", ""),
                media_hint=case.get("media_hint", "movie"),
                episode_count=int(case.get("episode_count", 1)),
            )
            for cand in case["candidates"]
        ]
        scored.sort(key=lambda c: c["match_score"], reverse=True)
        picked, _ = pick_auto_candidate(
            scored,
            target_year=case.get("target_year", ""),
            media_hint=case.get("media_hint", "movie"),
            episode_count=int(case.get("episode_count", 1)),
        )
        expected = case["expected_title"]
        if expected is None:
            assert picked is None, f"Case {case['id']} should reject, got {picked}"
        else:
            assert picked is not None and picked["title"] == expected, f"Case {case['id']} expected {expected}, got {picked}"

    for case in data["ranking_cases"]:
        w = _scored(
            case["winner"],
            case["queries"],
            target_year=case.get("target_year", ""),
            media_hint=case.get("media_hint", "movie"),
            episode_count=int(case.get("episode_count", 1)),
        )
        l = _scored(
            case["loser"],
            case["queries"],
            target_year=case.get("target_year", ""),
            media_hint=case.get("media_hint", "movie"),
            episode_count=int(case.get("episode_count", 1)),
        )
        assert w["match_score"] >= l["match_score"] + case["min_margin"], case["id"]


def test_artwork_referer_headers_douban_hd_and_save_without_touching_nfo(tmp_path: Path):
    import base64
    import sqlite3
    from spatial_album.cinema.art_sync import (
        artwork_candidate_urls,
        artwork_request_headers,
        save_movie_artwork,
    )

    # 1. 豆瓣/DMM/Bangumi 自动补 Referer 与豆瓣高清图升级
    db_hdr = artwork_request_headers("https://img9.doubanio.com/view/photo/s_ratio_poster/public/p123.jpg")
    assert db_hdr["Referer"] == "https://movie.douban.com/"
    urls = artwork_candidate_urls("https://img9.doubanio.com/view/photo/s_ratio_poster/public/p123.jpg")
    assert urls[0].endswith("/l_ratio_poster/public/p123.jpg") and urls[1].endswith("/s_ratio_poster/public/p123.jpg")
    assert artwork_request_headers("https://pics.dmm.co.jp/digital/video/abc/abcpl.jpg")["Referer"] == "https://www.dmm.co.jp/"
    assert artwork_request_headers("https://lain.bgm.tv/pic/cover/l/12/34.jpg")["Referer"] == "https://bgm.tv/"

    # 2. save_movie_artwork 仅写入封面并更新 DB，绝不触碰已有 movie.nfo
    folder = tmp_path / "少数派报告"
    folder.mkdir()
    video = folder / "少数派报告.mkv"
    video.write_bytes(b"0" * 1024)
    nfo = folder / "movie.nfo"
    nfo_orig = "<movie><title>少数派报告</title></movie>"
    nfo.write_text(nfo_orig, encoding="utf-8")

    db = tmp_path / "album_app.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE movies (movie_id INTEGER PRIMARY KEY, poster_path TEXT, fanart_path TEXT, updated_at TEXT)")
    conn.execute("INSERT INTO movies VALUES (78, '', '', '')")
    conn.commit()
    conn.close()

    class _DummyStore:
        db_path = db

    fake_jpg = b"\xff\xd8\xff\xe0" + b"A" * 1024
    res = save_movie_artwork(
        _DummyStore(),
        78,
        folder,
        video,
        is_root_file=False,
        client_assets={"poster_b64": base64.b64encode(fake_jpg).decode("ascii")},
    )
    assert res["poster_ok"] is True
    assert (folder / "poster.jpg").read_bytes() == fake_jpg
    assert nfo.read_text(encoding="utf-8") == nfo_orig

    conn = sqlite3.connect(db)
    p_path = conn.execute("SELECT poster_path FROM movies WHERE movie_id=78").fetchone()[0]
    conn.close()
    assert Path(p_path) == folder / "poster.jpg"


def test_organize_jav_movie_preserves_existing_nfo_when_offline(tmp_path: Path):
    """在线 JAV 查询失败时，organize_jav_movie 必须保留已有 NFO（含演员/完整片名/年份），绝不用空壳覆盖。"""
    from spatial_album.jav_providers import organize_jav_movie

    lib_root = tmp_path / "jav_lib"
    src_dir = lib_root / "ABF" / "ABF-188"
    src_dir.mkdir(parents=True)
    video = src_dir / "ABF-188.mp4"
    video.write_bytes(b"0" * 1024)
    poster = src_dir / "poster.jpg"
    poster.write_bytes(b"\xff\xd8\xff\xe0" + b"P" * 256)
    rich_nfo = """<?xml version="1.0" encoding="utf-8"?>
<movie>
  <title>ABF-188 完整片名测试</title>
  <originaltitle>ABF-188</originaltitle>
  <year>2025</year>
  <actor><name>凉森玲梦</name></actor>
  <genre>单体作品</genre>
</movie>
"""
    nfo = src_dir / "movie.nfo"
    nfo.write_text(rich_nfo, encoding="utf-8")

    res = organize_jav_movie(
        src_dir,
        [video],
        lib_root,
        is_root_file=False,
        organize_inplace=True,
        search_jav_fn=lambda *a, **kw: [],
    )
    assert res["matched_online"] is False
    assert res["series"] == "ABF" and res["code"] == "ABF-188"
    assert nfo.read_text(encoding="utf-8") == rich_nfo
    assert res["meta"]["actors"] == ["凉森玲梦"]
    assert res["meta"]["year"] == "2025"
    assert res["meta"]["title"] == "ABF-188 完整片名测试"


def test_hhd800_ad_domain_not_parsed_as_jav_code():
    from media_core.codes import parse_jav_code

    assert parse_jav_code("hhd800 com.mp4") is None
    assert parse_jav_code("hhd800.com@SONE-560.mp4") == ("SONE", "SONE-560")


def test_health_check_catches_year_conflict_without_cross_script_false_positives(tmp_path: Path):
    import sqlite3
    from spatial_album.library.maintenance import health_check_library

    db = tmp_path / "album_app.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE movie_libraries (library_id TEXT PRIMARY KEY, category TEXT)")
    conn.execute(
        """CREATE TABLE movies (
            movie_id INTEGER PRIMARY KEY, library_id TEXT, title TEXT, original_title TEXT,
            year TEXT, folder_path TEXT, primary_video_path TEXT, poster_path TEXT,
            nfo_path TEXT, file_size INTEGER, resolution_tier TEXT, video_files_json TEXT,
            category_override TEXT
        )"""
    )
    conn.execute("CREATE TABLE watch_history (movie_id INTEGER, position_sec REAL)")
    conn.execute("INSERT INTO movie_libraries VALUES ('mov_cinema', 'movie'), ('mov_anime', 'anime')")

    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"\xff\xd8\xff" + b"0" * 64)
    nfo = tmp_path / "movie.nfo"
    nfo.write_text("<movie/>", encoding="utf-8")

    # 1. 真错刮：目录 2006 vs NFO 2018（同名但年份冲突 -> 必须检出）
    conn.execute(
        "INSERT INTO movies VALUES (1, 'mov_cinema', 'Paprika', 'Paprika', '2018', '/m/Paprika (2006)', '/m/Paprika (2006)/p.mkv', ?, ?, 100, '1080P', '[]', '')",
        (str(poster), str(nfo)),
    )
    # 2. 正常跨语种：罗马音目录 + 日/中文标题与原名 -> 不得误报
    conn.execute(
        "INSERT INTO movies VALUES (2, 'mov_anime', '虚构推理 第二季', '虚構推理 Season2', '2023', '/a/Kyokou Suiri', '/a/Kyokou Suiri/1.mkv', ?, ?, 100, '1080P', '[]', '')",
        (str(poster), str(nfo)),
    )
    conn.execute(
        "INSERT INTO movies VALUES (3, 'mov_cinema', '长安的荔枝', '长安的荔枝', '2025', '/m/The Lychee Road (2025)', '/m/The Lychee Road (2025)/m.mkv', ?, ?, 100, '1080P', '[]', '')",
        (str(poster), str(nfo)),
    )
    # 3. 真错刮：英文片错配成另一部英文片 -> 必须检出
    conn.execute(
        "INSERT INTO movies VALUES (4, 'mov_cinema', '星际穿越', 'Interstellar', '2014', '/m/Inception', '/m/Inception/m.mkv', ?, ?, 100, '1080P', '[]', '')",
        (str(poster), str(nfo)),
    )
    conn.commit()
    conn.close()

    report = health_check_library(db)
    bad_ids = {item["movie_id"]: item.get("reason", "") for item in report["mismatched_nfo"]}
    assert 1 in bad_ids and "年份冲突" in bad_ids[1]
    assert 4 in bad_ids
    assert 2 not in bad_ids
    assert 3 not in bad_ids
