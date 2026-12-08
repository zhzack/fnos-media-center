"""Tests for Kazumi-compatible JSON rules, XPath/JSONPath extraction, M3U8 proxy rewrite, and SSRF guard."""

from __future__ import annotations

import base64
from pathlib import Path
import sys
from typing import Any

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
for _p in (str(ALBUM_SERVER_DIR), str(REPO_ROOT / "packages")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spatial_album.acquire import kazumi_engine, kazumi_xpath  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


class _FakeHttpResp:
    def __init__(self, *, status_code: int = 200, text: str = "", json_data: Any = None, url: str = "https://site.test/"):
        self.status_code = status_code
        self.text = text
        self._json = json_data
        self.url = url
        self.content = text.encode("utf-8")
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        return self._json

    def iter_content(self, chunk_size: int = 65536):
        yield self.content

    def close(self) -> None:
        return None


def test_validate_public_url_blocks_private_and_loopback(monkeypatch):
    def _fake_dns(host, port=None, *args, **kwargs):
        ip = "127.0.0.1" if "rebind" in str(host) else "93.184.216.34"
        return [(2, 1, 6, "", (ip, port or 80))]

    monkeypatch.setattr(kazumi_xpath.socket, "getaddrinfo", _fake_dns)
    assert kazumi_xpath.validate_public_http_url("https://example.com/a.m3u8") == "https://example.com/a.m3u8"
    for bad in (
        "file:///etc/passwd",
        "http://127.0.0.1:8095/echo",
        "http://localhost:8810/",
        "http://192.168.68.146:8810/",
        "http://10.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "https://rebind.example.com/payload",
    ):
        with pytest.raises(ValueError):
            kazumi_xpath.validate_public_http_url(bad)


def test_xpath_jsonpath_and_m3u8_rewrite():
    html = """
    <html><body>
      <div>skip</div>
      <div><section><div><div><div>
        <div class="card"><div>pic</div><div><h5><a href="/detail/101">葬送的芙莉莲</a></h5></div></div>
        <div class="card"><div>pic</div><div><h5><a href="/detail/102">芙莉莲 特别篇</a></h5></div></div>
      </div></div></div></section></div>
    </body></html>
    """
    soup = kazumi_xpath.parse_html(html)
    cards = kazumi_xpath.eval_xpath(soup, "//div[2]/section/div/div/div/div")
    assert len(cards) == 2
    assert kazumi_xpath.xpath_first_text(cards[0], "//div/div[2]/h5/a") == "葬送的芙莉莲"
    assert kazumi_xpath.xpath_first_href(cards[0], "//div/div[2]/h5/a", "https://age.example.com/") == "https://age.example.com/detail/101"

    payload = {"info": {"rows": [{"vod_id": 9, "vod_name": "命运石之门"}], "vod_play_from": "主线$$$备用"}}
    assert kazumi_xpath.eval_json_path(payload, "$.info.rows[*].vod_name") == ["命运石之门"]
    assert kazumi_xpath.eval_json_path(payload, "$.info.vod_play_from") == "主线$$$备用"

    m3u8 = (
        "#EXTM3U\n"
        '#EXT-X-KEY:METHOD=AES-128,URI="enc.key"\n'
        "#EXTINF:6.0,\n"
        "seg001.ts\n"
    )
    rewritten = kazumi_engine.rewrite_m3u8_playlist(
        m3u8,
        "https://cdn.example.com/hls/index.m3u8",
        proxy_prefix="/api/v1/acquire/online/proxy",
        referer="https://age.example.com/",
    )
    assert "URI=\"/api/v1/acquire/online/proxy?url=https%3A%2F%2Fcdn.example.com%2Fhls%2Fenc.key&referer=" in rewritten
    assert "/api/v1/acquire/online/proxy?url=https%3A%2F%2Fcdn.example.com%2Fhls%2Fseg001.ts&referer=" in rewritten


def test_kazumi_engine_xpath_api_and_routes(tmp_path: Path, monkeypatch):
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    monkeypatch.setattr(kazumi_xpath.socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 80))])

    xpath_rule = {
        "name": "DemoXPath",
        "version": "1.0",
        "baseURL": "https://demo-anime.example.com/",
        "searchURL": "https://demo-anime.example.com/search?wd=@keyword",
        "searchList": "//ul[@class='list']/li",
        "searchName": "//a[@class='tit']",
        "searchResult": "//a[@class='tit']",
        "chapterRoads": "//div[@class='road']",
        "chapterResult": "//a",
    }
    api_rule = {
        "name": "DemoAPI",
        "version": "2.0",
        "baseURL": "https://api-anime.example.com",
        "searchMode": "api",
        "chapterMode": "api",
        "searchApiConfig": {
            "request": {"method": "GET", "url": "https://api-anime.example.com/list", "query": {"wd": "@keyword"}},
            "listPath": "$.info.rows[*]",
            "namePath": "$.vod_name",
            "sourcePath": "$.vod_id",
        },
        "chapterApiConfig": {
            "request": {"method": "GET", "url": "https://api-anime.example.com/detail", "query": {"id": "@source"}},
            "format": "delimited",
            "roadNamesPath": "$.vod_play_from",
            "roadEpisodesPath": "$.vod_play_url",
            "roadSeparator": "$$$",
            "episodeSeparator": "#",
            "fieldSeparator": "$",
        },
    }

    encoded_b64 = base64.b64encode(b"https://stream.example.com/live/ep1.m3u8").decode("ascii")

    def _mock_http(url: str, **kwargs):
        if "demo-anime.example.com/search" in url:
            return _FakeHttpResp(text="<ul class='list'><li><a class='tit' href='/v/1'>命运石之门</a></li></ul>", url=url)
        if "api-anime.example.com/list" in url:
            return _FakeHttpResp(json_data={"info": {"rows": [{"vod_id": "55", "vod_name": "Steins;Gate"}]}}, url=url)
        if "demo-anime.example.com/v/1" in url:
            return _FakeHttpResp(text="<div class='road'><a href='/play/1-1'>第01集</a></div>", url=url)
        if "api-anime.example.com/detail" in url:
            return _FakeHttpResp(json_data={"vod_play_from": "主线路", "vod_play_url": "第1集$https://cdn.example.com/ep1.m3u8"}, url=url)
        if "demo-anime.example.com/play/1-1" in url:
            return _FakeHttpResp(text="<iframe src='https://player.example.com/embed?id=1'></iframe>", url=url)
        if "player.example.com/embed" in url:
            return _FakeHttpResp(text=f'<script>var player_aaaa={{"encrypt":"2","url":"{encoded_b64}"}};</script>', url=url)
        return _FakeHttpResp(status_code=404, url=url)

    monkeypatch.setattr(app.state.acquire_svc.kazumi_engine, "_http_fetch", _mock_http)

    with TestClient(app) as client:
        imp = client.post("/api/v1/acquire/online/rules/import", json={"rules": [xpath_rule, api_rule]})
        assert imp.status_code == 200 and imp.json()["added"] == 2

        srch = client.post("/api/v1/acquire/online/search", json={"query": "命运石"})
        assert srch.status_code == 200 and len(srch.json()["items"]) == 2

        ch_x = client.post("/api/v1/acquire/online/chapters", json={"rule_name": "DemoXPath", "source_url": "https://demo-anime.example.com/v/1"})
        assert ch_x.status_code == 200 and ch_x.json()["roads"][0]["episodes"][0]["url"] == "https://demo-anime.example.com/play/1-1"

        ch_a = client.post("/api/v1/acquire/online/chapters", json={"rule_name": "DemoAPI", "source_url": "55"})
        assert ch_a.status_code == 200 and ch_a.json()["roads"][0]["name"] == "主线路"

        res_s = client.post("/api/v1/acquire/online/resolve", json={"rule_name": "DemoXPath", "episode_url": "https://demo-anime.example.com/play/1-1"})
        assert res_s.status_code == 200 and res_s.json()["stream_url"] == "https://stream.example.com/live/ep1.m3u8"

        # Proxy SSRF blocked + M3U8 rewrite works
        bad_proxy = client.get("/api/v1/acquire/online/proxy?url=http://127.0.0.1:8080/api/v2/app/version")
        assert bad_proxy.status_code == 400

        class _FakeProxySess:
            trust_env = True

            def get(self, url: str, headers=None, proxies=None, stream=True, timeout=None, allow_redirects=True):
                r = _FakeHttpResp(text="#EXTM3U\n#EXTINF:5.0,\nchunk0.ts\n", url=url)
                r.headers = {"Content-Type": "application/vnd.apple.mpegurl"}
                return r

        monkeypatch.setattr("spatial_album.acquire.online_routes.requests.Session", lambda: _FakeProxySess())
        ok_proxy = client.get("/api/v1/acquire/online/proxy?url=https://stream.example.com/live/ep1.m3u8")
        assert ok_proxy.status_code == 200
        assert "/api/v1/acquire/online/proxy?url=https%3A%2F%2Fstream.example.com%2Flive%2Fchunk0.ts" in ok_proxy.text
