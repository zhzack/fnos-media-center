"""Contract tests for the *real HTTP* push path of AutoBangumi.

The production incident (57 items with empty gid / ``timed out``) was invisible to
``tests/test_autobangumi.py`` because those tests inject ``push_fn`` and never
touch ``httpx.Client``. These tests pin the timeout, retry and backoff behaviour.
"""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT / "apps" / "album" / "app" / "server"), str(REPO_ROOT / "packages")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spatial_album import autobangumi  # noqa: E402
from spatial_album.autobangumi import AutoBangumiManager  # noqa: E402


class _Resp:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self.status_code = status
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


@pytest.fixture(autouse=True)
def fake_http(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"events": [], "script": [], "slept": []}

    class _Client:
        def __init__(self, *, timeout: Any = None, **_kw: Any) -> None:
            state["events"].append(("client", timeout))

        def __enter__(self) -> _Client:
            return self

        def __exit__(self, *_a: Any) -> bool:
            return False

        def post(self, url: str, json: Any = None) -> _Resp:
            state["events"].append(("post", url, json))
            step = state["script"].pop(0)
            if isinstance(step, Exception):
                raise step
            payload, status = step
            return _Resp(payload, status)

    monkeypatch.setattr(autobangumi.httpx, "Client", _Client)
    monkeypatch.setattr(autobangumi.time, "sleep", lambda s: state["slept"].append(s))
    return state


@pytest.fixture
def mgr(tmp_path: Path) -> AutoBangumiManager:
    obj = object.__new__(AutoBangumiManager)
    obj.store = SimpleNamespace(get_settings=lambda: {"media_hub_url": "http://hub.test:8090"})
    obj.movie_store = SimpleNamespace()
    obj.staging_root = tmp_path
    return obj


def _push(manager: AutoBangumiManager, **overrides: Any) -> tuple[bool, str, str]:
    kwargs: dict[str, Any] = {
        "downloader": "aria2",
        "raw_title": "[LoliHouse] Some Anime - 01",
        "magnet": "magnet:?xt=urn:btih:" + "A" * 40,
        "torrent_url": "https://mikanani.me/Download/x/" + "A" * 40 + ".torrent",
        "info_hash": "A" * 40,
        "staging_dir": manager.staging_root / "stage",
    }
    kwargs.update(overrides)
    return manager._push_to_downloader(**kwargs)


def test_push_timeout_then_success_uses_longer_timeout(mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    fake_http["script"] = [
        httpx.TimeoutException("timed out"),
        ({"success": True, "gid": "gid-123"}, 200),
    ]
    ok, gid, err = _push(mgr)
    assert (ok, gid, err) == (True, "gid-123", "")

    clients = [e for e in fake_http["events"] if e[0] == "client"]
    assert len(clients) == 2
    assert all(e[1] == 30.0 for e in clients)
    posts = [e for e in fake_http["events"] if e[0] == "post"]
    assert len(posts) == 2
    assert all(e[1] == "http://hub.test:8090/api/download" for e in posts)
    payload = posts[0][2]
    assert payload["hash"] == "A" * 40
    assert payload["type"] == "anime" and payload["record_history"] is True
    assert fake_http["slept"] == [0.5]


def test_push_business_rejection_is_not_retried(mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    fake_http["script"] = [({"success": False, "error": "磁力链接不能为空"}, 200)]
    ok, gid, err = _push(mgr)
    assert (ok, gid) == (False, "")
    assert err == "磁力链接不能为空"
    assert len([e for e in fake_http["events"] if e[0] == "post"]) == 1
    assert fake_http["slept"] == []


def test_push_5xx_is_retried_then_reports_attempts(mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    fake_http["script"] = [({}, 503)] * 3
    ok, gid, err = _push(mgr)
    assert (ok, gid) == (False, "")
    assert "503" in err and "重试 3 次" in err
    assert len([e for e in fake_http["events"] if e[0] == "post"]) == 3
    assert fake_http["slept"] == [0.5, 1.5]


def test_push_aria2_transient_error_is_retried(mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    fake_http["script"] = [
        ({"success": False, "error": "Read timed out. (read timeout=5)"}, 200),
        ({"success": True, "gid": "gid-456"}, 200),
    ]
    ok, gid, err = _push(mgr)
    assert (ok, gid, err) == (True, "gid-456", "")
    assert len([e for e in fake_http["events"] if e[0] == "post"]) == 2


def test_push_qb_uses_qb_endpoint_and_retries(mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    fake_http["script"] = [
        httpx.ConnectError("connect failed"),
        ({"success": True}, 200),
    ]
    ok, gid, err = _push(mgr, downloader="qb")
    assert ok is True and gid == "A" * 40 and err == ""
    posts = [e for e in fake_http["events"] if e[0] == "post"]
    assert all(e[1] == "http://hub.test:8090/api/qb_push" for e in posts)
    assert posts[0][2]["category"] == "Bangumi"
    assert posts[0][2]["magnets"] == ["magnet:?xt=urn:btih:" + "A" * 40]


def test_push_attempts_configurable(monkeypatch: pytest.MonkeyPatch, mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    monkeypatch.setattr(autobangumi, "PUSH_MAX_ATTEMPTS", 1)
    fake_http["script"] = [httpx.TimeoutException("timed out")]
    ok, gid, err = _push(mgr)
    assert (ok, gid) == (False, "")
    assert "timed out" in err and "重试 1 次" in err
    assert len([e for e in fake_http["events"] if e[0] == "post"]) == 1
    assert fake_http["slept"] == []


def test_push_without_hub_url_does_not_create_client(
    monkeypatch: pytest.MonkeyPatch, mgr: AutoBangumiManager, fake_http: dict[str, Any]
):
    # _hub_base_url 有 127.0.0.1 兜底，直接模拟「解析不到地址」
    monkeypatch.setattr(mgr, "_hub_base_url", lambda: "")
    ok, gid, err = _push(mgr)
    assert (ok, gid, err) == (False, "", "未配置 Media Hub 地址")
    assert fake_http["events"] == []


def test_push_fn_still_bypasses_http(mgr: AutoBangumiManager, fake_http: dict[str, Any]):
    seen: list[dict[str, Any]] = []

    def push_fn(payload: dict[str, Any]) -> tuple[bool, str, str]:
        seen.append(payload)
        return True, "injected", ""

    ok, gid, err = _push(mgr, push_fn=push_fn)
    assert (ok, gid, err) == (True, "injected", "")
    assert seen[0]["hash"] == "A" * 40
    assert fake_http["events"] == []
