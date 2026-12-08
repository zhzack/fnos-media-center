"""Tests for P1 multi-source routing/failover and P2 qBittorrent full lifecycle integration."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

from fastapi.testclient import TestClient
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
for _p in (str(ALBUM_SERVER_DIR), str(REPO_ROOT / "packages")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spatial_album.acquire import qb_client, routing  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.autobangumi import AutoBangumiManager, parse_rss_xml  # noqa: E402
from spatial_album.bangumi import catalog_search, failover  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


ACGNX_XML = """<?xml version="1.0" encoding="utf-8" ?>
<rss version="2.0"><channel><title>ACGNX</title>
<item>
  <title><![CDATA[【喵萌奶茶屋】[葬送的芙莉莲 / Sousou no Frieren][01][1080p][繁日雙語]]]></title>
  <link>https://share.acgnx.se/show-1111.html</link>
  <description><![CDATA[test | 650MB | 動畫 | <a href="magnet:?xt=urn:btih:1111111111111111111111111111111111111111">hash</a>]]></description>
  <enclosure url="magnet:?xt=urn:btih:1111111111111111111111111111111111111111" length="1" type="application/x-bittorrent" />
  <pubDate>Sat, 17 Oct 2026 23:42:46 +0800</pubDate>
</item>
</channel></rss>"""

MIKAN_SEARCH_XML = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Mikan Search</title>
<item>
  <title>[LoliHouse] 葬送的芙莉莲 - 02 [1080p][简繁内封]</title>
  <link>https://mikanani.me/Home/Episode/2222</link>
  <torrent xmlns="https://mikanani.me/0.1/">
    <contentLength>429916160</contentLength>
  </torrent>
  <enclosure type="application/x-bittorrent" length="429916160" url="https://mikanani.me/Download/20261208/2222222222222222222222222222222222222222.torrent" />
</item>
</channel></rss>"""


class _FakeResp:
    def __init__(self, *, status_code: int = 200, content: bytes = b"", text: str = "", json_data: Any = None):
        self.status_code = status_code
        self.content = content
        self.text = text or content.decode("utf-8", errors="replace")
        self._json = json_data

    def json(self) -> Any:
        if self._json is not None:
            return self._json
        return json.loads(self.text)


def test_routing_presets_and_rss_adapters(monkeypatch):
    presets_full = routing.list_routing_presets(hide_jav=False)
    assert any(p["key"] == "anime_archive" for p in presets_full["presets"])
    assert any(p["key"] == "anime_adult" for p in presets_full["presets"])

    presets_clean = routing.list_routing_presets(hide_jav=True)
    assert all(not p.get("adult") for p in presets_clean["presets"])
    assert all(s["key"] != "sukebei" for s in presets_clean["sources"])

    resolved = routing.resolve_active_sources("anime_adult", ["sukebei", "acgnx"], {}, hide_jav=True)
    assert resolved == ["acgnx"]

    sess = requests.Session()
    monkeypatch.setattr(sess, "get", lambda url, timeout=9: _FakeResp(content=ACGNX_XML.encode("utf-8")))
    acgnx_items = routing.fetch_acgnx_rss(sess, "Frieren")
    assert len(acgnx_items) == 1
    assert acgnx_items[0]["info_hash"] == "1" * 40
    assert acgnx_items[0]["size_bytes"] == 650 * 1024 * 1024

    monkeypatch.setattr(sess, "get", lambda url, timeout=9: _FakeResp(content=MIKAN_SEARCH_XML.encode("utf-8")))
    mikan_items = routing.fetch_mikan_rss(sess, "Frieren")
    assert len(mikan_items) == 1
    assert mikan_items[0]["info_hash"] == "2" * 40
    assert "2" * 40 in mikan_items[0]["torrent_url"]

    parsed_acgnx = parse_rss_xml(ACGNX_XML)
    assert parsed_acgnx[0]["file_size"] == "650MB"
    assert parsed_acgnx[0]["parsed"]["episode"] == 1


def test_qb_client_sequential_push_and_v5_v4_actions(monkeypatch):
    captured: list[tuple[str, str, dict[str, Any]]] = []

    class _FakeSess:
        trust_env = True

        def post(self, url: str, data=None, files=None, timeout=5):
            captured.append(("POST", url, {"data": data, "has_files": bool(files)}))
            if url.endswith("/auth/login"):
                return _FakeResp(text="Ok.")
            if url.endswith("/torrents/stop"):
                return _FakeResp(status_code=404, text="Not Found")
            return _FakeResp(status_code=200, text="Ok.")

        def get(self, url: str, timeout=5):
            captured.append(("GET", url, {}))
            if url.endswith("/app/version"):
                return _FakeResp(text="v5.0.3")
            return _FakeResp(
                json_data=[
                    {
                        "hash": "abc123",
                        "name": "Frieren E01",
                        "state": "downloading",
                        "progress": 0.42,
                        "dlspeed": 2048000,
                        "upspeed": 1024,
                        "num_seeds": 15,
                        "num_leechs": 3,
                        "completed": 4200,
                        "size": 10000,
                        "save_path": "/vol1/1000/bt",
                        "category": "Bangumi",
                        "seq_dl": True,
                        "f_l_piece_prio": True,
                    }
                ]
            )

    monkeypatch.setattr(qb_client.requests, "Session", lambda: _FakeSess())
    ok = qb_client.push_to_qbittorrent(
        ["magnet:?xt=urn:btih:" + "A" * 40],
        host="http://127.0.0.1:8080",
        category="Bangumi",
        savepath="/vol1/1000/bt",
        sequential=True,
        first_last_prio=True,
        tags="autobangumi",
    )
    assert ok is True
    add_call = next(c for c in captured if c[1].endswith("/torrents/add"))
    assert add_call[2]["data"]["sequentialDownload"] == "true"
    assert add_call[2]["data"]["firstLastPiecePrio"] == "true"
    assert add_call[2]["data"]["tags"] == "autobangumi"

    tasks_res = qb_client.fetch_qb_tasks({"host": "http://127.0.0.1:8080"})
    assert tasks_res["connected"] is True
    assert len(tasks_res["tasks"]) == 1
    assert tasks_res["tasks"][0]["sequential"] is True
    assert tasks_res["tasks"][0]["client"] == "qb"

    # Pause tries v5 /stop then falls back to v4 /pause
    act_res = qb_client.qb_task_action({"host": "http://127.0.0.1:8080"}, "pause", "ABC123")
    assert act_res["success"] is True
    assert any(c[1].endswith("/torrents/stop") for c in captured)
    assert any(c[1].endswith("/torrents/pause") for c in captured)

    ok_conn, _, msg = qb_client.test_qb_connection({"host": "http://127.0.0.1:8080"})
    assert ok_conn is True and "v5.0.3" in msg

    # Verify qBittorrent v5.3+ HTTP 204 empty-body login also succeeds
    class _V53Sess(_FakeSess):
        def post(self, url: str, data=None, files=None, timeout=5):
            if url.endswith("/auth/login"):
                return _FakeResp(status_code=204, text="")
            return super().post(url, data=data, files=files, timeout=timeout)

    monkeypatch.setattr(qb_client.requests, "Session", lambda: _V53Sess())
    ok_53, _, _ = qb_client.test_qb_connection({"host": "http://127.0.0.1:8080"})
    assert ok_53 is True


def test_bangumi_all_era_search_cross_rule_dedup_and_failover(tmp_path: Path):
    anime_root = tmp_path / "anime"
    anime_root.mkdir(parents=True)
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    mgr: AutoBangumiManager = app.state.bangumi_mgr
    mgr.update_config({"default_save_root": str(anime_root), "default_downloader": "aria2"})

    # 1. All-era search
    found = catalog_search.search_all_era_anime(
        "命运石之门",
        http_get_json=lambda _u: {
            "list": [
                {
                    "id": 10380,
                    "name": "Steins;Gate",
                    "name_cn": "命运石之门",
                    "air_date": "2011-04-06",
                    "air_weekday": 3,
                    "rating": {"score": 8.8},
                    "images": {"large": "https://img/sg.jpg"},
                }
            ]
        },
        subscribed_bangumi_ids=set(),
        subscribed_title_keys=set(),
        match_in_local=lambda _t, _o: None,
    )
    assert len(found) == 1 and found[0]["year"] == "2011" and found[0]["title"] == "命运石之门"

    # 2. Cross-rule episode dedup + failover switch source
    sub1 = mgr.quick_subscribe_anime(title="葬送的芙莉莲", official_title="葬送的芙莉莲", source="mikan", resolution="1080p")
    sub2 = mgr.quick_subscribe_anime(title="葬送的芙莉莲", official_title="葬送的芙莉莲", source="acgnx", resolution="1080p")

    pushed_calls: list[str] = []

    def _fake_push(p: dict[str, Any]):
        pushed_calls.append(p["hash"])
        return True, f"gid_{p['hash'][:6]}", ""

    res1 = mgr.poll_feeds(
        feed_id=sub1["feed"]["feed_id"],
        fetch_rss_fn=lambda _u: ACGNX_XML,
        push_fn=_fake_push,
    )
    assert res1["pushed_count"] == 1

    # Second feed rule targeting same anime & E01 must skip via cross-rule dedup
    res2 = mgr.poll_feeds(
        feed_id=sub2["feed"]["feed_id"],
        fetch_rss_fn=lambda _u: ACGNX_XML.replace("1" * 40, "3" * 40),
        push_fn=_fake_push,
    )
    assert res2["pushed_count"] == 0

    items = mgr.list_items(rule_id=sub1["rule"]["rule_id"])
    assert len(items) == 1
    orig_id = items[0]["item_id"]

    # Failover from failing E01 to alternate hash on ACGNX/Nyaa
    alt_xml = ACGNX_XML.replace("1" * 40, "4" * 40).replace("喵萌奶茶屋", "LoliHouse")
    fo = mgr.retry_item(orig_id, switch_source=True, fetch_rss_fn=lambda _u: alt_xml, push_fn=_fake_push)
    assert fo["ok"] is True and fo["replaced_item_id"] == orig_id
    all_items = mgr.list_items(rule_id=sub1["rule"]["rule_id"])
    by_id = {x["item_id"]: x for x in all_items}
    assert by_id[orig_id]["status"] == "replaced"
    assert by_id[fo["item_id"]]["status"] == "downloading"


def test_p1_p2_http_routes_with_testclient(tmp_path: Path, monkeypatch):
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    with TestClient(app) as client:
        r_route = client.get("/api/v1/acquire/routing")
        assert r_route.status_code == 200
        assert r_route.json()["success"] is True
        assert any(p["key"] == "anime_archive" for p in r_route.json()["presets"])

        monkeypatch.setattr(app.state.acquire_svc, "qb_task_action", lambda act, h, delete_files=False: {"success": True, "action": act, "hash": h})
        r_qb = client.post("/api/v1/acquire/qb_action", json={"action": "toggle_sequential", "hash": "deadbeef"})
        assert r_qb.status_code == 200 and r_qb.json()["success"] is True

        monkeypatch.setattr(app.state.bangumi_mgr, "search_anime_catalog", lambda q, limit=20: [{"title": q, "year": "2011"}])
        r_bgm = client.get("/api/v1/bangumi/search?q=Steins")
        assert r_bgm.status_code == 200 and r_bgm.json()["items"][0]["year"] == "2011"


def test_find_stalled_items_orphan_respects_healthy_clients():
    stale_ts = "2025-01-01T00:00:00+00:00"
    rows = [
        {
            "item_id": "it_aria",
            "status": "downloading",
            "episode": 3,
            "downloader": "aria2",
            "gid": "gid_aria_gone",
            "info_hash": "A" * 40,
            "staging_dir": "/tmp/s1",
            "updated_at": stale_ts,
        },
        {
            "item_id": "it_qb",
            "status": "downloading",
            "episode": 5,
            "downloader": "qb",
            "gid": "B" * 40,
            "info_hash": "B" * 40,
            "staging_dir": "/tmp/s2",
            "updated_at": stale_ts,
        },
    ]
    res_qb_only = failover.find_stalled_items(rows, {}, {}, healthy_clients={"qb"})  # type: ignore[arg-type]
    assert [r["item_id"] for r in res_qb_only] == ["it_qb"]
    assert res_qb_only[0].get("_orphan") is True

    res_both = failover.find_stalled_items(rows, {}, {}, healthy_clients={"aria2", "qb"})  # type: ignore[arg-type]
    assert {r["item_id"] for r in res_both} == {"it_aria", "it_qb"}

    res_playable = failover.find_stalled_items(
        rows, {}, {}, healthy_clients={"qb"}, has_playable_staging_fn=lambda _sd: True  # type: ignore[arg-type]
    )
    assert res_playable == []


def test_backfill_missing_episodes_cleans_orphans_and_recovers_gaps(tmp_path: Path):
    anime_root = tmp_path / "anime"
    anime_root.mkdir(parents=True)
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    mgr: AutoBangumiManager = app.state.bangumi_mgr
    mgr.update_config({"default_save_root": str(anime_root), "default_downloader": "qb"})

    rule = mgr.create_rule(
        {"official_title": "葬送的芙莉莲", "raw_title": "葬送的芙莉莲", "season": 1, "resolution": "1080p", "downloader": "qb"},
        auto_enrich=False,
    )
    rid = rule["rule_id"]
    now = "2026-12-08T10:00:00+00:00"
    with mgr._lock, mgr._connect() as conn:
        for iid, ep, st, dl, gid in (
            ("it_e02_arch", 2, "archived", "aria2", "g2"),
            ("it_e03_orphan", 3, "downloading", "aria2", "g3_missing"),
            ("it_e04_arch", 4, "archived", "aria2", "g4"),
            ("it_e04_dup_orphan", 4, "downloading", "aria2", "g4_dup"),
        ):
            conn.execute(
                """
                INSERT INTO bangumi_items (
                    item_id, rule_id, feed_id, raw_title, torrent_url, magnet, info_hash,
                    season, episode, version, downloader, gid, staging_dir, target_path,
                    status, error_msg, created_at, updated_at
                ) VALUES (?, ?, '', ?, '', '', ?, 1, ?, 1, ?, ?, ?, '', ?, '', ?, ?)
                """,
                (iid, rid, f"Frieren E{ep:02d}", iid[-4:].upper() * 10, ep, dl, gid, str(tmp_path / iid), st, now, now),
            )

    dry = mgr.backfill_missing(dry_run=True, live_snapshot_override=([], {"aria2", "qb"}))
    assert dry["ok"] is True and dry["dry_run"] is True
    assert dry["orphans_cleaned"] == 2
    assert dry["missing_found"] == 2 and dry["pushed_count"] == 0
    assert dry["details"][0]["missing_episodes"] == [1, 3]
    assert {x["item_id"]: x["status"] for x in mgr.list_items(rule_id=rid)}["it_e04_dup_orphan"] == "downloading"

    pushed_reqs: list[dict[str, Any]] = []

    def _fake_rss(url: str) -> str:
        # Simulate E01 only surfacing on targeted `<title> 01` search, E03 on base title search
        if "01" in url:
            return ACGNX_XML
        return MIKAN_SEARCH_XML.replace("- 02 ", "- 03 ").replace("2" * 40, "5" * 40)

    def _fake_push(p: dict[str, Any]):
        pushed_reqs.append(p)
        return True, f"qb_{p['hash'][:8]}", ""

    res = mgr.backfill_missing(
        dry_run=False,
        live_snapshot_override=([], {"aria2", "qb"}),
        fetch_rss_fn=_fake_rss,
        push_fn=_fake_push,
    )
    assert res["pushed_count"] == 2 and res["unresolved"] == []
    assert len(pushed_reqs) == 2 and all(p["downloader"] == "qb" for p in pushed_reqs)

    items_by_ep_status = [(x["episode"], x["status"], x["downloader"], x["item_id"]) for x in mgr.list_items(rule_id=rid)]
    assert (4, "replaced", "aria2", "it_e04_dup_orphan") in items_by_ep_status
    assert (4, "archived", "aria2", "it_e04_arch") in items_by_ep_status
    assert (3, "replaced", "aria2", "it_e03_orphan") in items_by_ep_status
    assert any(ep == 1 and st == "downloading" and dl == "qb" for ep, st, dl, _ in items_by_ep_status)
    assert any(ep == 3 and st == "downloading" and dl == "qb" for ep, st, dl, _ in items_by_ep_status)


def test_bangumi_backfill_and_switch_downloader_routes(tmp_path: Path):
    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    mgr: AutoBangumiManager = app.state.bangumi_mgr
    mgr.create_rule({"official_title": "A番", "raw_title": "A番", "downloader": "aria2"}, auto_enrich=False)
    mgr.create_rule({"official_title": "B番", "raw_title": "B番", "downloader": "aria2"}, auto_enrich=False)

    with TestClient(app) as client:
        sw = client.post("/api/v1/bangumi/rules/switch-downloader", json={"downloader": "qb"})
        assert sw.status_code == 200 and sw.json()["updated_rules"] == 2
        assert all(r["downloader"] == "qb" for r in mgr.list_rules())

        cfg_res = client.put(
            "/api/v1/bangumi/config",
            json={"default_downloader": "aria2", "apply_downloader_to_rules": True},
        )
        assert cfg_res.status_code == 200 and cfg_res.json()["config"]["default_downloader"] == "aria2"
        assert all(r["downloader"] == "aria2" for r in mgr.list_rules())

        bf = client.post("/api/v1/bangumi/backfill", json={"dry_run": True})
        assert bf.status_code == 200 and bf.json()["ok"] is True and bf.json()["dry_run"] is True
