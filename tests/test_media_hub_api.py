"""8090 影视中枢迁移到 FastAPI 后的契约测试。

这套测试要防的不是"代码写错"，而是**前端白屏**：

1. 字段名/类型变了（`web/index.html` 直接读 `results[].seeders` 这类 key）；
2. 业务失败被改成 HTTP 4xx——前端只判断 `success`，收到 4xx 就当网络错误；
3. 非法 JSON body 变成 422——有几处前端直接 `fetch` 不带 body；
4. 未知路径不再回 `{"error":"Not Found"}`；
5. CORS 头丢了——控制台与脚本跨源调用会全线失败。

业务模块（搜索/番号/整理）在这里**用假模块替换**：真跑要连 TMDB、Sukebei，
既慢又不稳定。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
HUB_DIR = REPO_ROOT / "services" / "media-organizer"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import aria2_service  # noqa: E402
import web_handlers as h  # noqa: E402
import web_api  # noqa: E402


@pytest.fixture(autouse=True)
def no_aria2_daemon(monkeypatch):
    """任何用例都不许真去拉 aria2 守护进程。"""
    monkeypatch.setattr(aria2_service.Aria2Manager, "ensure_daemon", staticmethod(lambda: True))


@pytest.fixture
def client() -> TestClient:
    return TestClient(web_api.create_app())


# --------------------------------------------------------------------- HTTP 表面


def test_index_serves_the_real_page(client: TestClient):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert r.text == (HUB_DIR / "web" / "index.html").read_text(encoding="utf-8")


def test_index_html_alias(client: TestClient):
    assert client.get("/index.html").status_code == 200


def test_unknown_path_keeps_legacy_error_shape(client: TestClient):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.json() == {"error": "Not Found"}


def test_cors_headers_present(client: TestClient, monkeypatch):
    monkeypatch.setattr(h, "get_paths", lambda: {"success": True, "paths": []})
    r = client.get("/api/paths", headers={"Origin": "http://example.invalid"})
    assert r.headers["access-control-allow-origin"] == "*"


def test_preflight_allows_post(client: TestClient):
    r = client.options(
        "/api/search",
        headers={
            "Origin": "http://example.invalid",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "*"
    assert "POST" in r.headers["access-control-allow-methods"]


def test_docs_are_disabled_like_before(client: TestClient):
    """旧服务没有 /docs，凭空多出来等于改变对外表面。"""
    assert client.get("/docs").status_code == 404


# --------------------------------------------------------------------- GET 端点


def test_health_reports_version(client: TestClient):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["service"] == "media-hub"
    assert body["version"] == web_api.SERVICE_VERSION


def test_paths_endpoint_passes_through(client: TestClient, monkeypatch):
    monkeypatch.setattr(h, "get_paths", lambda: {"success": True, "paths": [{"name": "x", "path": "/x"}]})
    body = client.get("/api/paths").json()
    assert body["success"] is True
    assert body["paths"][0]["path"] == "/x"


def test_history_reads_csv_recent_first(client: TestClient, monkeypatch, tmp_path: Path):
    """台账可能上万行：只回最近 50 条且倒序，这条约定别被"优化"掉。"""
    hist = tmp_path / "history"
    hist.mkdir()
    rows = ["code,title"] + [f"SSIS-{i:03d},片名{i}" for i in range(60)]
    (hist / "movie_history.csv").write_text("\n".join(rows), encoding="utf-8")
    (hist / "all_history.csv").write_text("\n".join(rows[:3]), encoding="utf-8")

    fake_mgr = types.SimpleNamespace(OrganizeTaskManager=types.SimpleNamespace(
        get_state=lambda: {"history": [{"id": "t1"}]}
    ))
    monkeypatch.setitem(sys.modules, "organize_task_manager", fake_mgr)
    monkeypatch.setattr(h, "HISTORY_DIR", hist)

    body = client.get("/api/history").json()
    assert body["success"] is True
    assert len(body["movies"]) == 50
    assert body["movies"][0]["code"] == "SSIS-059"  # 倒序：最新的在最前
    assert body["javs"][0]["code"] == "SSIS-001"  # 只有 2 行数据，倒序后最新的在前
    assert body["organize_tasks"] == [{"id": "t1"}]


def test_history_tolerates_missing_csv(client: TestClient, monkeypatch, tmp_path: Path):
    fake_mgr = types.SimpleNamespace(OrganizeTaskManager=types.SimpleNamespace(get_state=lambda: {}))
    monkeypatch.setitem(sys.modules, "organize_task_manager", fake_mgr)
    monkeypatch.setattr(h, "HISTORY_DIR", tmp_path)
    body = client.get("/api/history").json()
    assert body["movies"] == [] and body["javs"] == []


def test_task_logs_404_keeps_success_false(client: TestClient, monkeypatch):
    fake_mgr = types.SimpleNamespace(OrganizeTaskManager=types.SimpleNamespace(get_task_logs=lambda tid: None))
    monkeypatch.setitem(sys.modules, "organize_task_manager", fake_mgr)
    r = client.get("/api/organize_tasks/logs", params={"task_id": "nope"})
    assert r.status_code == 404
    assert r.json() == {"success": False, "error": "未找到指定任务"}


def test_task_logs_found(client: TestClient, monkeypatch):
    fake_mgr = types.SimpleNamespace(
        OrganizeTaskManager=types.SimpleNamespace(get_task_logs=lambda tid: {"id": tid, "logs": ["a"]})
    )
    monkeypatch.setitem(sys.modules, "organize_task_manager", fake_mgr)
    r = client.get("/api/organize_tasks/logs", params={"task_id": "t9"})
    assert r.status_code == 200
    assert r.json()["task"]["id"] == "t9"


def test_organize_tasks_state_is_merged(client: TestClient, monkeypatch):
    fake_mgr = types.SimpleNamespace(
        OrganizeTaskManager=types.SimpleNamespace(get_state=lambda: {"running": [], "history": [{"id": 1}]})
    )
    monkeypatch.setitem(sys.modules, "organize_task_manager", fake_mgr)
    body = client.get("/api/organize_tasks").json()
    assert body["success"] is True
    assert body["history"] == [{"id": 1}]


# --------------------------------------------------------------------- POST：搜索


def test_search_empty_query_is_business_failure_not_400(client: TestClient):
    r = client.post("/api/search", json={})
    assert r.status_code == 200
    assert r.json() == {"success": False, "error": "搜索内容不能为空！"}


def test_invalid_json_body_falls_back_to_empty(client: TestClient):
    """旧实现解析失败就当空 body；换成 422 会把"空 query"变成"网络错误"。"""
    r = client.post("/api/search", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 200
    assert r.json()["success"] is False


def test_search_movie_shape(client: TestClient, monkeypatch):
    items = [
        types.SimpleNamespace(
            title="The Matrix 1999 1080p BluRay",
            resolution="1080p",
            size_str="12.3 GB",
            seeders=88,
            leechers=4,
            quality_tags=["BluRay"],
            is_chinese=True,
            source="ThePirateBay",
            magnet="magnet:?xt=urn:btih:aaa",
            info_hash="aaa",
        ),
        types.SimpleNamespace(
            title="The Matrix 1999 2160p",
            resolution="4K",
            size_str="40.0 GB",
            seeders=10,
            leechers=1,
            quality_tags=["中字", "WEB-DL"],
            is_chinese=False,
            source="Nyaa",
            magnet="magnet:?xt=urn:btih:bbb",
            info_hash="bbb",
        ),
    ]

    class FakeEngine:
        def search_all(self, **kwargs):
            assert kwargs["min_seeds"] == 1
            return items, {"elapsed": 0.1}

    fake = types.ModuleType("movie_downloader")
    fake.MovieSearchEngine = FakeEngine
    fake.DEFAULT_MOVIE_TRACKERS = ["udp://tracker.invalid:80"]
    monkeypatch.setitem(sys.modules, "movie_downloader", fake)

    body = client.post("/api/search", json={"query": "matrix"}).json()
    assert body["success"] is True
    assert body["type"] == "movie"
    assert body["count"] == 2
    assert body["has_chinese"] is True
    assert body["meta"] == {"elapsed": 0.1}
    first = body["results"][0]
    assert set(first) == {
        "title", "resolution", "size", "seeders", "leechers", "tags", "source", "magnet", "hash", "is_chinese"
    }
    assert first["tags"][0] == "中字"  # 自动补标签且不重复
    assert body["results"][1]["tags"] == ["中字", "WEB-DL"]  # 已有中字就不再插


def test_search_min_seeds_garbage_does_not_500(client: TestClient, monkeypatch):
    """旧实现 int("") 直接抛异常、连接被重置；现在退回默认值。"""

    class FakeEngine:
        def search_all(self, **kwargs):
            assert kwargs["min_seeds"] == 1
            return [], {}

    fake = types.ModuleType("movie_downloader")
    fake.MovieSearchEngine = FakeEngine
    monkeypatch.setitem(sys.modules, "movie_downloader", fake)
    r = client.post("/api/search", json={"query": "x", "min_seeds": ""})
    assert r.status_code == 200
    assert r.json()["success"] is True


def test_search_jav_shape(client: TestClient, monkeypatch):
    items = [
        types.SimpleNamespace(
            title="SSIS-123 FHD 中文字幕",
            size="6.2GB",
            seeders=12,
            leechers=3,
            is_chinese=True,
            is_uncensored=False,
            magnet="magnet:?xt=urn:btih:ccc",
            info_hash="ccc",
        ),
        types.SimpleNamespace(
            title="SSIS-123 4K uncensored",
            size="20GB",
            seeders=1,
            leechers=0,
            is_chinese=False,
            is_uncensored=True,
            magnet="magnet:?xt=urn:btih:ddd",
            info_hash="ddd",
        ),
    ]

    class FakeSearcher:
        def search_code(self, code):
            assert code == "SSIS-123"
            return items

        def score_and_sort(self, items, prefer_zh=False):
            assert prefer_zh is True
            return items

    fake = types.ModuleType("magnet_downloader")
    fake.MagnetSearcher = FakeSearcher
    monkeypatch.setitem(sys.modules, "magnet_downloader", fake)

    body = client.post("/api/search", json={"query": "SSIS-123", "type": "jav", "chinese": True}).json()
    assert body["type"] == "jav"
    assert body["results"][0]["source"] == "Sukebei"
    assert body["results"][0]["resolution"] == "1080p"  # FHD → 1080p
    assert body["results"][0]["tags"] == ["中字"]
    assert body["results"][1]["resolution"] == "4K"
    assert body["results"][1]["tags"] == ["无码"]


def test_search_auto_detects_jav_by_code(client: TestClient, monkeypatch):
    """auto 模式下靠 classify_input 认番号——这条链路断了会把番号当电影搜。"""
    fake_search = types.ModuleType("search")
    fake_search.classify_input = lambda q: ("jav_batch", ["SSIS-123"])
    monkeypatch.setitem(sys.modules, "search", fake_search)

    class FakeSearcher:
        def search_code(self, code):
            return []

        def score_and_sort(self, items, prefer_zh=False):
            return []

    fake_magnet = types.ModuleType("magnet_downloader")
    fake_magnet.MagnetSearcher = FakeSearcher
    monkeypatch.setitem(sys.modules, "magnet_downloader", fake_magnet)

    body = client.post("/api/search", json={"query": "SSIS-123"}).json()
    assert body["type"] == "jav"
    assert body["count"] == 0


# --------------------------------------------------------------------- POST：下载 / 操作


def test_download_requires_magnet(client: TestClient):
    assert client.post("/api/download", json={}).json() == {"success": False, "error": "磁力链接不能为空"}


def test_download_uses_default_dir_when_absent(client: TestClient, monkeypatch):
    monkeypatch.setattr(aria2_service, "default_download_dir", lambda: "/tmp/fake-dl")
    seen = {}

    def fake_add_uri(magnet, save_dir, title=""):
        seen.update(magnet=magnet, save_dir=save_dir, title=title)
        return {"success": True, "gid": "g1", "dir": save_dir}

    monkeypatch.setattr(aria2_service.Aria2Manager, "add_uri", staticmethod(fake_add_uri))
    body = client.post("/api/download", json={"magnet": "magnet:?xt=urn:btih:eee", "title": "T"}).json()
    assert body["success"] is True
    assert seen["save_dir"] == "/tmp/fake-dl"
    assert seen["title"] == "T"


def test_task_action_unknown(client: TestClient):
    body = client.post("/api/task_action", json={"action": "explode", "gid": "g1"}).json()
    assert body == {"success": False, "error": "未知操作"}


def test_refresh_feiniu_returns_immediately(client: TestClient, monkeypatch):
    called = []
    fake = types.ModuleType("feiniu_refresher")
    fake.trigger_all_libraries = lambda: called.append(1)
    monkeypatch.setitem(sys.modules, "feiniu_refresher", fake)

    body = client.post("/api/refresh_feiniu", json={}).json()
    assert body["success"] is True
    assert "刷新" in body["message"]


def test_organize_rejects_missing_dir(client: TestClient):
    body = client.post("/api/organize_and_scrape", json={"dir": "/definitely/not/here"}).json()
    assert body["success"] is False
    assert "/definitely/not/here" in body["error"]


def test_organize_starts_task_for_existing_dir(client: TestClient, monkeypatch, tmp_path: Path):
    fake_mgr = types.SimpleNamespace(
        OrganizeTaskManager=types.SimpleNamespace(start_task=lambda d, category, action: {"success": True, "task_id": "t1"})
    )
    monkeypatch.setitem(sys.modules, "organize_task_manager", fake_mgr)
    body = client.post("/api/organize_and_scrape", json={"dir": str(tmp_path)}).json()
    assert body == {"success": True, "task_id": "t1"}


# --------------------------------------------------------------------- 配置 / 解析


def test_config_post_rejects_empty(client: TestClient):
    assert client.post("/api/config", json={}).json()["success"] is False


def test_config_post_saves_and_echoes(client: TestClient, monkeypatch):
    fake = types.ModuleType("config_manager")
    fake.save_config = lambda cfg: True
    fake.load_config = lambda: {"tmdb_key": "x"}
    monkeypatch.setitem(sys.modules, "config_manager", fake)
    body = client.post("/api/config", json={"config": {"tmdb_key": "x"}}).json()
    assert body == {"success": True, "config": {"tmdb_key": "x"}}


def test_config_test_reports_reachability(client: TestClient, monkeypatch):
    fake = types.ModuleType("config_manager")
    fake.test_indexer_connection = lambda k, u, p: (True, 42, "ok")
    monkeypatch.setitem(sys.modules, "config_manager", fake)
    body = client.post("/api/config/test", json={"indexer": "tmdb", "url": "https://x", "proxy": ""}).json()
    assert body == {"success": True, "reachable": True, "latency": 42, "msg": "ok"}


def test_parse_codes_real_parser(client: TestClient):
    """这条走真 code_parser（依赖 packages/media_core），验证共享包在 8090 侧也能用。"""
    body = client.post("/api/parse_codes", json={"text": "番号 SSIS-123 和 ABC-456 谢谢"}).json()
    assert body["success"] is True
    assert set(body["codes"]) == {"SSIS-123", "ABC-456"}


def test_parse_codes_empty_text(client: TestClient):
    assert client.post("/api/parse_codes", json={"text": ""}).json()["success"] is False


# --------------------------------------------------------------------- 格式化


@pytest.mark.parametrize(
    "value,expected",
    [(0, "0.00 B"), (1023, "1023.00 B"), (1024, "1.00 KB"), (1536, "1.50 KB"), (1024 ** 3, "1.00 GB")],
)
def test_format_bytes(value: int, expected: str):
    assert aria2_service.format_bytes(value) == expected


@pytest.mark.parametrize("value,expected", [(0, "0.0 B/s"), (2048, "2.0 KB/s"), (1024 ** 2, "1.0 MB/s")])
def test_format_speed(value: int, expected: str):
    assert aria2_service.format_speed(value) == expected
