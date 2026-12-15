"""Tests for online-watch v2: Kazumi nested chapter API, api-first ranking, and Bangumi subject detail route."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
for _p in (str(ALBUM_SERVER_DIR), str(REPO_ROOT / "packages")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spatial_album.acquire import kazumi_xpath  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.bangumi import catalog_search  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


class _Resp:
    def __init__(self, *, status_code: int = 200, text: str = "", json_data: Any = None, url: str = "https://site.test/"):
        self.status_code = status_code
        self.text = text
        self._json = json_data
        self.url = url

    def json(self) -> Any:
        return self._json


def test_nested_chapter_api_and_api_first_ranking(tmp_path: Path, monkeypatch):
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    monkeypatch.setattr(kazumi_xpath.socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 80))])

    nested_rule = {
        "name": "NestedAPI",
        "baseURL": "https://nested.example.com",
        "searchMode": "api",
        "chapterMode": "api",
        "searchApiConfig": {
            "request": {"method": "GET", "url": "https://nested.example.com/search", "query": {"q": "@keyword"}},
            "listPath": "$.list[*]",
            "namePath": "$.name",
            "sourcePath": "$.id",
        },
        "chapterApiConfig": {
            "request": {"method": "GET", "url": "https://nested.example.com/detail/@source"},
            "format": "nested",
            "roadsPath": "$.data.sources[*]",
            "roadNamePath": "$.sourceName",
            "episodesPath": "$.episodes[*]",
            "episodeNamePath": "$.name",
            "episodeUrlPath": "$.url",
        },
    }
    xpath_rule = {
        "name": "HtmlSite",
        "baseURL": "https://html.example.com/",
        "searchURL": "https://html.example.com/s?wd=@keyword",
        "searchList": "//ul/li",
        "searchName": "//a",
        "searchResult": "//a",
    }

    def _mock_http(url: str, **kwargs):
        if "nested.example.com/search" in url:
            return _Resp(json_data={"list": [{"id": "7", "name": "葬送的芙莉莲 第二季"}]}, url=url)
        if "nested.example.com/detail/7" in url:
            return _Resp(
                json_data={
                    "data": {
                        "sources": [
                            {"sourceName": "A线", "episodes": [{"name": "第01集", "url": "https://cdn.example.com/a1.mp4"}]},
                            {"sourceName": "B线", "episodes": [{"name": "第01集", "url": "https://cdn.example.com/b1.mp4"}, {"name": "第02集", "url": "https://cdn.example.com/b2.mp4"}]},
                        ]
                    }
                },
                url=url,
            )
        if "html.example.com/s" in url:
            return _Resp(text="<ul><li><a href='/v/1'>葬送的芙莉莲</a></li></ul>", url=url)
        return _Resp(status_code=404, url=url)

    monkeypatch.setattr(app.state.acquire_svc.kazumi_engine, "_http_fetch", _mock_http)

    with TestClient(app) as client:
        assert client.post("/api/v1/acquire/online/rules/import", json={"rules": [xpath_rule, nested_rule]}).status_code == 200

        items = client.post("/api/v1/acquire/online/search", json={"query": "葬送的芙莉莲"}).json()["items"]
        assert [it["rule_name"] for it in items] == ["NestedAPI", "HtmlSite"], "api 直链规则应排在 xpath 规则之前"

        ch = client.post("/api/v1/acquire/online/chapters", json={"rule_name": "NestedAPI", "source_url": "7"}).json()
        assert [r["name"] for r in ch["roads"]] == ["A线", "B线"]
        assert ch["roads"][1]["episodes"][1] == {"index": 2, "title": "第02集", "url": "https://cdn.example.com/b2.mp4"}


def test_fetch_subject_detail_formats_and_caches():
    calls: list[str] = []
    cache: dict[tuple[str, str], Any] = {}
    raw = {
        "id": 400602,
        "name": "葬送のフリーレン",
        "name_cn": "葬送的芙莉莲",
        "summary": "勇者一行打倒魔王之后的故事。",
        "date": "2023-09-29",
        "platform": "TV",
        "eps": 28,
        "total_episodes": 28,
        "images": {"large": "https://lain.bgm.tv/l/frieren.jpg"},
        "rating": {"score": 8.53, "total": 30000, "rank": 12},
        "tags": [{"name": "奇幻"}, {"name": "治愈"}],
        "infobox": [
            {"key": "导演", "value": "斋藤圭一郎"},
            {"key": "别名", "value": [{"v": "Frieren"}, {"v": "芙莉莲"}]},
            {"key": "官方网站", "value": "https://example.com"},
        ],
    }

    def _get(url: str):
        calls.append(url)
        return raw

    kwargs = dict(
        http_get_json=_get,
        cache_get=lambda ns, key, age: cache.get((ns, key)),
        cache_set=lambda ns, key, val, qn, src: cache.__setitem__((ns, key), val),
        rules=[{"rule_id": "r1", "bangumi_id": "", "official_title": "葬送的芙莉莲"}],
        movie_store=None,
    )
    d = catalog_search.fetch_subject_detail("400602", **kwargs)
    assert d["title"] == "葬送的芙莉莲" and d["rating"] == 8.5 and d["rank"] == 12
    assert d["subscribed"] is True and d["rule_id"] == "r1"
    assert d["tags"] == ["奇幻", "治愈"]
    assert {"key": "别名", "value": "Frieren / 芙莉莲"} in d["infobox"]
    assert all(row["key"] != "官方网站" for row in d["infobox"])

    catalog_search.fetch_subject_detail("400602", **kwargs)
    assert len(calls) == 1, "第二次应命中缓存"

    try:
        catalog_search.fetch_subject_detail("abc", **kwargs)
    except ValueError:
        pass
    else:
        raise AssertionError("非数字 ID 必须拒绝")


def test_bangumi_subject_route(tmp_path: Path, monkeypatch):
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    mgr = app.state.bangumi_mgr
    monkeypatch.setattr(
        mgr,
        "_http_get_json",
        lambda url, **kw: {"id": 1, "name": "Steins;Gate", "name_cn": "命运石之门", "eps": 24, "rating": {"score": 9.1}} if url.endswith("/1") else None,
    )
    with TestClient(app) as client:
        ok = client.get("/api/v1/bangumi/subject/1")
        assert ok.status_code == 200
        body = ok.json()["subject"]
        assert body["title"] == "命运石之门" and body["total_episodes"] == 24 and body["in_library"] is False
        assert client.get("/api/v1/bangumi/subject/2").status_code == 502
        assert client.get("/api/v1/bangumi/subject/xyz").status_code == 400


def test_remote_movie_detail_caches_and_validates(tmp_path: Path, monkeypatch):
    from spatial_album.cinema import actors_and_discover

    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    calls: list[dict[str, Any]] = []

    class _FakeTmdb:
        def enrich_candidate(self, cand: dict[str, Any]):
            assert cand.get("source") == "tmdb" and cand.get("source_id") == "27205"
            calls.append(cand)
            return {
                "title": "盗梦空间",
                "original_title": "Inception",
                "year": "2010",
                "rating": 8.4,
                "runtime_min": 148,
                "overview": "造梦师团队潜入梦境植入想法。",
                "genres": ["科幻", "动作"],
                "country": "美国",
                "directors": ["克里斯托弗·诺兰"],
                "actors": ["莱昂纳多·迪卡普里奥", "约瑟夫·高登-莱维特"],
                "poster_url": "https://image.tmdb.org/t/p/w500/p.jpg",
                "fanart_url": "https://image.tmdb.org/t/p/w1280/b.jpg",
            }

    d1 = actors_and_discover.get_remote_detail(app.state.movie_store, 27205, media_type="movie", tmdb_client=_FakeTmdb())
    assert d1["title"] == "盗梦空间" and d1["director"] == "克里斯托弗·诺兰" and len(d1["actors"]) == 2
    assert d1["in_library"] is False
    d2 = actors_and_discover.get_remote_detail(app.state.movie_store, 27205, media_type="movie", tmdb_client=_FakeTmdb())
    assert d2["title"] == "盗梦空间" and len(calls) == 1, "第二次应命中 SQLite 缓存"

    with TestClient(app) as client:
        ok = client.get("/api/v1/movies/remote-detail?tmdb_id=27205&media_type=movie")
        assert ok.status_code == 200 and ok.json()["detail"]["title"] == "盗梦空间"
        assert client.get("/api/v1/movies/remote-detail?tmdb_id=0").status_code == 422


def test_online_watch_history_and_resolve_local(tmp_path: Path):
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    lib_dir = tmp_path / "anime_lib"
    show_dir = lib_dir / "葬送的芙莉莲"
    show_dir.mkdir(parents=True)
    (show_dir / "葬送的芙莉莲 S01E01.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom" + b"0" * 1024)
    app.state.movie_store.add_library("动漫库", str(lib_dir), category="anime")
    app.state.movie_store.rescan()

    with TestClient(app) as client:
        assert client.post("/api/v1/movies/online-history", json={"media_key": "", "title": ""}).status_code == 400
        sv = client.post(
            "/api/v1/movies/online-history",
            json={
                "media_key": "bgm:400602",
                "title": "葬送的芙莉莲",
                "original_title": "葬送のフリーレン",
                "media_type": "anime",
                "bangumi_id": "400602",
                "engine": "kazumi",
                "rule_name": "giriGiriLove",
                "episode_index": 0,
                "episode_number": 1,
                "episode_key": "ep1",
                "position_sec": 320.5,
                "duration_sec": 1440.0,
            },
        )
        assert sv.status_code == 200 and sv.json()["item"]["percent"] == 22.3

        hist = client.get("/api/v1/movies/online-history").json()["items"]
        assert len(hist) == 1
        assert hist[0]["in_library"] is True and isinstance(hist[0]["local_movie_id"], int)
        assert hist[0]["episode_progress"]["ep1"]["position_sec"] == 320.5

        res = client.get("/api/v1/movies/resolve-local?title=葬送的芙莉莲").json()
        assert res["found"] is True and res["movie"]["title"] == "葬送的芙莉莲"
        assert client.get("/api/v1/movies/resolve-local?title=不存在的影片XYZ").json()["found"] is False

        dl = client.delete("/api/v1/movies/online-history?media_key=bgm:400602")
        assert dl.status_code == 200 and dl.json()["items"] == []


def test_mkv_mime_hvc1_remux_and_incomplete_scanner_guard(tmp_path: Path, monkeypatch):
    from media_asset import video as ma_video
    from spatial_album.cinema import scanner

    monkeypatch.setattr(ma_video.shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)

    cmd_hevc = ma_video._build_remux_cmd("/tmp/a.mkv", transcode_video=False, source_vcodec="hevc", start_sec=120.0)
    assert "-tag:v" in cmd_hevc and "hvc1" in cmd_hevc
    assert "-noaccurate_seek" not in cmd_hevc and "-avoid_negative_ts" in cmd_hevc and "-af" in cmd_hevc
    cmd_h264 = ma_video._build_remux_cmd("/tmp/a.mkv", transcode_video=False, source_vcodec="h264")
    assert "-tag:v" not in cmd_h264 and "-noaccurate_seek" not in cmd_h264
    cmd_x264 = ma_video._build_remux_cmd("/tmp/a.mkv", transcode_video=True, start_sec=120.0)
    assert "ultrafast" in cmd_x264 and "scale=trunc(iw/2)*2:trunc(ih/2)*2" in cmd_x264 and "-noaccurate_seek" not in cmd_x264

    # Large MKV (>150MB) must return video/x-matroska, never application/octet-stream
    big_mkv = tmp_path / "big.mkv"
    with big_mkv.open("wb") as fh:
        fh.write(b"\x1a\x45\xdf\xa3")
        fh.truncate(160 * 1024 * 1024)
    _, mtype = ma_video.get_or_build_video_stream(big_mkv, tmp_path / "cache")
    assert mtype == "video/x-matroska"

    # Scanner guard: .aria2 sidecar and >=10MB all-zero sparse file must be flagged incomplete
    dl_mkv = tmp_path / "movie.mkv"
    dl_mkv.write_bytes(b"\x1a\x45\xdf\xa3" + b"1" * 100)
    assert scanner._is_incomplete_video(dl_mkv) is False
    (tmp_path / "movie.mkv.aria2").write_bytes(b"ctrl")
    assert scanner._is_incomplete_video(dl_mkv) is True

    sparse = tmp_path / "sparse.mkv"
    with sparse.open("wb") as fh:
        fh.truncate(12 * 1024 * 1024)
    assert scanner._is_incomplete_video(sparse) is True
