"""`RemoteAlbumClient` 与相册服务之间的 HTTP 契约测试。

为什么值得单独写：`album_client` 是文档唯一认可的 3D Lab ↔ 相册集成方式，
但此前零覆盖——URL 拼错、参数名改掉、返回字段重命名，都要等线上 3D 生成失败
才会发现。

做法是把真实 FastAPI 应用挂到 `TestClient` 上，再让 `httpx.get/post` 指向它。
这样断言的是**真契约**：客户端拼的 URL 由真实路由解析，真实 store 返回真实数据。
不是 mock 一个"我以为的响应"。
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "fnos-apps" / "spatial_album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402
from spatial_lab.album_client import AlbumApiConfig, RemoteAlbumClient  # noqa: E402

BASE_URL = "http://album.test"

# TestClient 会对显式 timeout 参数发弃用警告；而"每个请求都带超时"正是本文件要断言的契约，
# 所以只在这一处静音，避免把真正的信号一起淹掉。
pytestmark = [
    pytest.mark.filterwarnings("ignore:You should not use the 'timeout' argument with the TestClient"),
    pytest.mark.filterwarnings("ignore:Using `httpx` with `starlette.testclient` is deprecated"),
]


class _RecordingHttp:
    """把模块级 `httpx.get/post` 换成走 ASGI 应用、并记录调用参数的替身。"""

    def __init__(self, client: TestClient) -> None:
        self._client = client
        self.calls: list[dict[str, object]] = []

    def get(self, url: str, **kwargs):
        self.calls.append({"method": "GET", "url": url, **kwargs})
        return self._client.get(url, **kwargs)

    def post(self, url: str, **kwargs):
        self.calls.append({"method": "POST", "url": url, **kwargs})
        return self._client.post(url, **kwargs)

    # -- 断言辅助 --

    @property
    def last(self) -> dict[str, object]:
        assert self.calls, "客户端没有发出任何请求"
        return self.calls[-1]

    def paths(self) -> list[str]:
        return [str(c["url"]).removeprefix(BASE_URL) for c in self.calls]


@pytest.fixture()
def album_app(tmp_path: Path):
    """真实相册应用：两个图库文件、一次索引，走 create_album_app 完整装配。"""
    lib_dir = tmp_path / "photos"
    lib_dir.mkdir()
    for name, color in (("IMG_0001.jpg", (200, 120, 80)), ("IMG_0002.jpg", (60, 140, 200))):
        Image.new("RGB", (160, 120), color).save(lib_dir / name, format="JPEG", quality=90)
    store = AlbumStore(
        tmp_path / "data",
        default_roots=[{"library_id": "main", "label": "契约测试库", "root_path": str(lib_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def http(album_app: TestClient, monkeypatch: pytest.MonkeyPatch) -> _RecordingHttp:
    recorder = _RecordingHttp(album_app)
    monkeypatch.setattr(httpx, "get", recorder.get)
    monkeypatch.setattr(httpx, "post", recorder.post)
    return recorder


@pytest.fixture()
def client(tmp_path: Path, http: _RecordingHttp) -> RemoteAlbumClient:
    c = RemoteAlbumClient(tmp_path)
    c.save_config(AlbumApiConfig(base_url=BASE_URL))
    return c


# ------------------------------------------------------------------ 列表

def test_list_photos_maps_fields_for_3d_workbench(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    data = client.list_photos(limit=1)

    assert http.last["method"] == "GET"
    assert http.paths()[-1] == "/api/v1/albums/all/photos"
    params = http.last["params"]
    assert params["limit"] == 1
    assert params["offset"] == 0
    assert params["hide_paired_raw"] is True
    assert params["only_with_3d"] is False

    photos = data["photos"]
    assert len(photos) == 1
    photo = photos[0]
    # 客户端在返回前补的字段，3D 工作台全靠它们定位文件
    assert photo["ref"] == f"album:{photo['photo_id']}"
    assert photo["name"] == photo["file_name"]
    assert photo["nas_path"] == photo["file_path"]
    assert photo["thumb_url"] == f"/api/nas/thumbnail?ref=album:{photo['photo_id']}"
    assert photo["local_accessible"] is True
    assert photo["model"] == photo["camera_model"]


def test_list_photos_omits_empty_filters(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    client.list_photos()
    params = http.last["params"]
    for key in ("year_month", "photo_day", "location", "query"):
        assert key not in params, f"空筛选条件不应出现在请求里：{key}"


def test_list_photos_passes_all_filters(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    client.list_photos(
        album_id="7",
        year_month="2026-04",
        photo_day="2026-04-02",
        location="杭州",
        query="日落",
        only_with_3d=True,
        offset=24,
        limit=12,
    )
    assert http.paths()[-1] == "/api/v1/albums/7/photos"
    params = http.last["params"]
    assert params["year_month"] == "2026-04"
    assert params["photo_day"] == "2026-04-02"
    assert params["location"] == "杭州"
    assert params["query"] == "日落"
    assert params["only_with_3d"] is True
    assert (params["offset"], params["limit"]) == (24, 12)


def test_albums_and_timeline_share_the_same_contract(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    albums = client.list_albums()
    assert http.paths()[-1] == "/api/v1/albums"
    assert http.last["params"] == {"hide_paired_raw": True}
    assert albums["albums"][0]["album_id"] == "all"

    timeline = client.get_timeline(album_id="all", query="")
    assert http.paths()[-1] == "/api/v1/timeline"
    assert set(timeline) >= {"total_photos", "years", "months"}
    assert timeline["total_photos"] == 2


def test_locations_endpoint(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    client.list_locations(album_id="all")
    assert http.paths()[-1] == "/api/v1/locations"
    assert http.last["params"]["album_id"] == "all"


# ------------------------------------------------------------------ 单张

def test_thumbnail_bytes_are_real_jpeg(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    pid = client.list_photos()["photos"][0]["photo_id"]
    blob = client.fetch_thumbnail_bytes(pid, max_edge=128)

    assert http.paths()[-1] == f"/api/v1/photos/{pid}/thumb"
    assert http.last["params"] == {"max_edge": 128}
    assert blob[:2] == b"\xff\xd8", "缩略图应是 JPEG（magic FFD8）"


def test_download_original_keeps_filename_and_meta(
    client: RemoteAlbumClient, http: _RecordingHttp, tmp_path: Path
) -> None:
    photo = client.list_photos()["photos"][0]
    dest = tmp_path / "job"
    path, meta = client.download_photo_for_job(photo["photo_id"], dest)

    assert http.paths()[-1] == f"/api/v1/photos/{photo['photo_id']}/original"
    assert http.last["params"] == {"convert_for_3d": True}
    assert path.is_file() and path.parent == dest
    assert path.name == photo["file_name"], "文件名取自 Content-Disposition，不能被改写"
    assert meta["ref"] == f"album:{photo['photo_id']}"
    assert meta["nas_photo_id"] == photo["photo_id"]
    assert meta["origin_ref"].endswith(f"/api/v1/photos/{photo['photo_id']}/original")


def test_missing_photo_surfaces_404(client: RemoteAlbumClient) -> None:
    with pytest.raises(httpx.HTTPStatusError) as thumb_err:
        client.fetch_thumbnail_bytes(9_999_999)
    assert thumb_err.value.response.status_code == 404

    with pytest.raises(httpx.HTTPStatusError) as orig_err:
        client.download_photo_for_job(9_999_999, Path("."))
    assert orig_err.value.response.status_code == 404


# ------------------------------------------------------------------ 超时与配置

def test_unconfigured_client_refuses_to_guess(client: RemoteAlbumClient) -> None:
    client.save_config(AlbumApiConfig(base_url=""))
    with pytest.raises(RuntimeError, match="尚未配置"):
        client.list_photos()


def test_every_call_sets_an_explicit_timeout(client: RemoteAlbumClient, http: _RecordingHttp) -> None:
    """不允许"没有超时的请求"——那会让 3D 工作台在相册失联时永久挂住。"""
    pid = client.list_photos()["photos"][0]["photo_id"]
    client.list_albums()
    client.get_timeline()
    client.list_locations()
    client.fetch_thumbnail_bytes(pid)

    assert len(http.calls) >= 5
    for call in http.calls:
        timeout = call.get("timeout")
        assert isinstance(timeout, (int, float)), f"{call['url']} 未设置超时"
        assert 0 < timeout <= 300


def test_timeout_is_not_swallowed(client: RemoteAlbumClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(url: str, **kwargs):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(httpx, "get", _boom)
    with pytest.raises(httpx.TimeoutException):
        client.get_timeline()


def test_health_degrades_instead_of_raising(tmp_path: Path) -> None:
    """health 是"探活"，不能因为对端挂了就抛异常——调用方要能显示"不可达"。

    这条用例刻意不用 `http` 替身：要的就是真实网络栈连不上的结果。
    """
    c = RemoteAlbumClient(tmp_path)
    c.save_config(AlbumApiConfig(base_url="http://127.0.0.1:9"))  # 必定连不上
    payload = c.health()
    assert payload["configured"] is True
    assert payload["reachable"] is False
    assert "error" in payload


def test_nas_adapter_routes_all_reads_via_album_api(
    album_app: TestClient,
    client: RemoteAlbumClient,
    tmp_path: Path,
) -> None:
    """开启 album_api 时，status/albums/locations/timeline/photos/browse 都走 8810 HTTP，不碰直连。"""
    from spatial_lab.nas_adapter import NasPhotoAdapter

    class _FailLegacy:
        def __getattr__(self, name: str):
            raise AssertionError(f"启用 album_api 后不应再调用 legacy_manager.{name}")

    adapter = NasPhotoAdapter(client, _FailLegacy())
    assert adapter.is_album_api_enabled() is True
    assert adapter.get_status()["mode"] == "album_api"
    albums = adapter.list_albums()
    assert albums["status"]["mode"] == "album_api"
    assert len(albums["albums"]) >= 1
    locs = adapter.list_locations()
    assert locs["unknown_count"] == 2
    assert isinstance(locs["locations"], list)
    assert adapter.get_timeline()["mode"] == "album_api"
    photos = adapter.list_photos(limit=10)
    assert photos["mode"] == "album_api"
    browsed = adapter.browse(limit=10)
    assert browsed["mode"] == "album_api"
    assert len(browsed["photos"]) == len(photos["photos"])
    assert adapter.refresh_accessibility()["mode"] == "album_api"
    kind, content = adapter.fetch_thumbnail(photos["photos"][0]["ref"])
    assert kind == "bytes"
    assert bytes(content).startswith(b"\xff\xd8")
