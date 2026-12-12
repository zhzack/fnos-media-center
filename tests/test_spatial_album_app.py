from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

ALBUM_SERVER_DIR = (
    Path(__file__).resolve().parents[1] / "apps" / "album" / "app" / "server"
)
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402
from spatial_lab.api_app import create_api_app  # noqa: E402
from spatial_lab.job_manager import JobManager  # noqa: E402
from spatial_lab.methods import MethodSpec  # noqa: E402

# 构建产物已移出版本控制，全新检出时 static/ 里只有手写的 splat_viewer.html。
# 需要真实 index.html 的用例在缺产物时跳过，而不是报一个看起来像代码坏了的错。
_ALBUM_STATIC = ALBUM_SERVER_DIR / "spatial_album" / "static"
requires_built_ui = pytest.mark.skipif(
    not (_ALBUM_STATIC / "index.html").is_file(),
    reason="需要前端构建产物：先跑 `cd apps/album/frontend && npm run build`",
)


def _make_jpg(path: Path, color: tuple[int, int, int] = (120, 170, 210)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 90), color).save(path, format="JPEG", quality=92)


def _wait_job(
    client: Any,
    job_id: str,
    *,
    need_album_artifact: bool = False,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """等任务终结；需要回传时再等 `album_artifact_id` 落地。

    不能只等 `status == "completed"`：`_run_job_wrapper` 先写状态、后调
    `publish_job_to_album`，两者之间有个窗口。轮询快的机器会抢在回传前读到
    "completed"，然后 `outputs["album_artifact_id"]` 直接 KeyError——CI 上
    就是这么挂的（Windows 本地恰好总是赢）。
    """
    deadline = time.monotonic() + timeout
    job: dict[str, Any] = {}
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()["job"]
        if job["status"] == "failed":
            return job
        if job["status"] == "completed" and (
            not need_album_artifact or job["outputs"].get("album_artifact_id")
        ):
            return job
        time.sleep(0.05)
    return job


def test_album_raw_pair_hiding_timeline_batch_delete_and_artifacts(tmp_path: Path) -> None:
    lib_dir = tmp_path / "nas_photos"
    data_dir = tmp_path / "album_data"

    # Paired JPG + ORF, standalone ORF, and another JPG in dated folders
    _make_jpg(lib_dir / "2025" / "2025年04月02日" / "P4020001.JPG", (200, 100, 60))
    (lib_dir / "2025" / "2025年04月02日" / "P4020001.ORF").write_bytes(b"fake-orf-paired")
    (lib_dir / "2025" / "2025年04月02日" / "P4020002_only_raw.ORF").write_bytes(b"fake-orf-solo")
    _make_jpg(lib_dir / "2026" / "IMG_20260918_100000.jpg", (50, 180, 120))

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "测试图库", "root_path": str(lib_dir)}],
    )
    scan_res = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=True)
    assert scan_res["total_active"] == 4
    assert scan_res["paired_raw_hidden"] == 1

    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        # 1. Health & albums
        hp = client.get("/api/v1/health").json()
        assert hp["stats"]["active_photos"] == 3  # paired ORF hidden
        assert hp["stats"]["paired_raw_hidden"] == 1

        albums = client.get("/api/v1/albums").json()["albums"]
        assert albums[0]["album_id"] == "all"
        assert albums[0]["photo_count"] == 3

        # 2. Default photo listing hides paired RAW (.ORF), keeps solo RAW and sets paired_raw_count=1 on P4020001.JPG
        photos_default = client.get("/api/v1/albums/all/photos").json()
        names_default = [p["file_name"] for p in photos_default["photos"]]
        assert names_default == ["IMG_20260918_100000.jpg", "P4020001.JPG", "P4020002_only_raw.ORF"] or set(names_default) == {
            "IMG_20260918_100000.jpg",
            "P4020001.JPG",
            "P4020002_only_raw.ORF",
        }
        p1 = next(p for p in photos_default["photos"] if p["file_name"] == "P4020001.JPG")
        assert p1["paired_raw_count"] == 1
        assert p1["year_month"] == "2025-04"

        # 3. Turning hide_paired_raw=false reveals P4020001.ORF
        photos_all = client.get("/api/v1/albums/all/photos", params={"hide_paired_raw": False}).json()
        assert photos_all["total_photos"] == 4

        # 4. Timeline endpoint & year_month filter
        tl = client.get("/api/v1/timeline").json()
        assert tl["total_photos"] == 3
        assert [y["year"] for y in tl["years"]] == ["2026", "2025"]

        # 5. Thumbnail & original download
        tr = client.get(p1["thumb_url"])
        assert tr.status_code == 200 and tr.headers["content-type"].startswith("image/jpeg")
        orr = client.get(p1["original_url"])
        assert orr.status_code == 200 and len(orr.content) > 500

        # 6. Create custom virtual album & add photo
        ca = client.post("/api/v1/albums", json={"name": "精选3D素材"}).json()["album"]
        client.post(f"/api/v1/albums/{ca['album_id']}/items", json={"photo_ids": [p1["photo_id"]], "action": "add"})
        in_alb = client.get(f"/api/v1/albums/{ca['album_id']}/photos").json()
        assert in_alb["total_photos"] == 1

        # 7. Save 3D model artifact + derived video artifact linked to p1
        center_png = tmp_path / "p1_center.png"
        _make_jpg(center_png, (10, 20, 200))
        art_res = client.post(
            "/api/v1/artifacts",
            data={
                "artifact_kind": "model_3d",
                "method": "sharp-mac-m4",
                "title": "P4020001 空间 3D",
                "notes": "测试回传",
                "job_id": "job_test_01",
                "source_photo_id": str(p1["photo_id"]),
                "metrics_json": json.dumps({"inference_sec": 10.1}),
            },
            files=[
                ("files", ("p1.ply", b"ply\nformat binary_little_endian 1.0\nend_header\n", "application/octet-stream")),
                ("files", ("p1_center.png", center_png.read_bytes(), "image/png")),
            ],
        )
        assert art_res.status_code == 201
        art = art_res.json()["artifact"]
        assert art["source_photo_id"] == p1["photo_id"]
        assert len(art["files"]) == 2
        assert client.get(art["files"][0]["url"]).status_code == 200

        vid_res = client.post(
            "/api/v1/artifacts",
            data={
                "artifact_kind": "video_export",
                "method": "ply-script-render",
                "title": "P4020001 运镜特写",
                "parent_artifact_id": art["artifact_id"],
                "source_photo_id": str(p1["photo_id"]),
            },
            files=[("files", ("p1_script.mp4", b"ftypmp42mock", "video/mp4"))],
        )
        assert vid_res.status_code == 201
        assert client.get("/api/v1/artifacts", params={"source_photo_id": p1["photo_id"]}).json()["total"] == 2

        # 8. Batch delete p1 with delete_paired_raw=True -> moves both JPG & ORF to trash!
        del_res = client.post(
            "/api/v1/photos/batch-delete",
            json={"photo_ids": [p1["photo_id"]], "delete_paired_raw": True, "permanent": False},
        ).json()
        assert del_res["result"]["processed"] == 2
        assert del_res["result"]["deleted_raw_companions"] == 1
        assert not (lib_dir / "2025" / "2025年04月02日" / "P4020001.JPG").exists()
        assert not (lib_dir / "2025" / "2025年04月02日" / "P4020001.ORF").exists()

        # Trash listing & restore brings both back cleanly!
        trash = client.get("/api/v1/trash").json()
        assert trash["total_photos"] == 2
        trash_ids = [t["photo_id"] for t in trash["photos"]]
        client.post("/api/v1/trash/restore", json={"photo_ids": trash_ids})
        assert (lib_dir / "2025" / "2025年04月02日" / "P4020001.JPG").is_file()
        assert (lib_dir / "2025" / "2025年04月02日" / "P4020001.ORF").is_file()


class _ProxiedHttpxResponse:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.status_code = inner.status_code
        self.headers = inner.headers
        self.content = inner.content

    def json(self) -> Any:
        return self._inner.json()

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("GET", "http://mock-album:8810"),
                response=httpx.Response(self.status_code),
            )


def test_spatial_3d_lab_pure_album_api_integration(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify spatial-3d-lab accesses NAS photos and archives 3D + MP4 strictly via Album HTTP API."""
    nas_photos_dir = tmp_path / "nas_photos"
    album_data_dir = tmp_path / "album_data"
    tool_root = tmp_path / "tool_root"
    (tool_root / "viewer").mkdir(parents=True)
    (tool_root / "viewer" / "index.html").write_text("<html></html>", encoding="utf-8")

    _make_jpg(nas_photos_dir / "2026" / "IMG_20260402_090000.JPG", (210, 140, 80))
    (nas_photos_dir / "2026" / "IMG_20260402_090000.ORF").write_bytes(b"paired-raw")

    store = AlbumStore(
        album_data_dir,
        default_roots=[{"library_id": "main", "label": "主图库", "root_path": str(nas_photos_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    album_app = create_album_app(store, auto_scan_on_startup=False)

    fake_methods = [
        MethodSpec(
            id="mock-3d",
            name="Mock 3D Generator",
            category="single-image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="local",
            estimated_time="1s",
            output_formats=[".ply", ".png"],
            description="mock method",
        ),
        MethodSpec(
            id="ply-script-render",
            name="Script Render",
            category="edit_export",
            input_kind="ply",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="local",
            estimated_time="1s",
            output_formats=[".mp4"],
            description="mock script export",
        ),
    ]

    def _custom_runner(record: Any, input_dir: Path, output_dir: Path) -> dict[str, Any]:
        if record.method == "ply-script-render":
            mp4 = output_dir / "demo_script.mp4"
            poster = output_dir / "demo_script_poster.png"
            script_json = output_dir / "demo_script.json"
            mp4.write_bytes(b"ftypmp42mockvideo")
            _make_jpg(poster, (40, 180, 220))
            script_json.write_text('{"duration_sec": 3.0}', encoding="utf-8")
            return {
                "outputs": {
                    "video_url": f"/files/{mp4.relative_to(tool_root).as_posix()}",
                    "poster_url": f"/files/{poster.relative_to(tool_root).as_posix()}",
                    "script_url": f"/files/{script_json.relative_to(tool_root).as_posix()}",
                },
                "metrics": {"render_sec": 0.4, "frame_count": 24},
            }

        stem = Path(record.input_files[0]).stem
        ply = output_dir / f"{stem}.ply"
        center = output_dir / f"{stem}_center.png"
        ply.write_bytes(b"ply\nformat binary_little_endian 1.0\nelement vertex 1\nend_header\n")
        _make_jpg(center, (90, 200, 120))
        return {
            "outputs": {
                "ply_url": f"/files/{ply.relative_to(tool_root).as_posix()}",
                "center_url": f"/files/{center.relative_to(tool_root).as_posix()}",
            },
            "metrics": {"inference_sec": 0.5, "ply_report": {"vertex_count": 1}},
        }

    with TestClient(album_app) as album_tc:
        base_prefix = "http://mock-album:8810"

        def _fake_get(url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> Any:
            assert url.startswith(base_prefix)
            path = url[len(base_prefix) :]
            return _ProxiedHttpxResponse(album_tc.get(path, params=params))

        def _fake_post(
            url: str,
            data: dict[str, Any] | None = None,
            files: list[Any] | None = None,
            **kwargs: Any,
        ) -> Any:
            assert url.startswith(base_prefix)
            path = url[len(base_prefix) :]
            return _ProxiedHttpxResponse(album_tc.post(path, data=data, files=files))

        monkeypatch.setattr(httpx, "get", _fake_get)
        monkeypatch.setattr(httpx, "post", _fake_post)

        jm = JobManager(
            tool_root,
            methods_provider=lambda _root, _refresh=False: fake_methods,
            custom_runner=_custom_runner,
        )
        tool_app = create_api_app(tool_root, job_manager=jm)
        with TestClient(tool_app) as tool_tc:
            # 1. Connect tool strictly to standalone Album App URL
            cfg_res = tool_tc.post(
                "/api/album/config",
                json={"base_url": base_prefix, "auto_publish": True},
            )
            assert cfg_res.status_code == 200
            assert cfg_res.json()["config"]["reachable"] is True

            st = tool_tc.get("/api/nas/status").json()
            assert st["mode"] == "album_api"
            assert st["album_index"]["photo_count"] == 1
            assert st["album_index"]["paired_raw_hidden"] == 1

            # 2. Browse albums, photos (paired RAW hidden vs shown), and thumbnail via HTTP proxy
            albs = tool_tc.get("/api/nas/albums").json()["albums"]
            assert albs[0]["album_id"] == "all" and albs[0]["photo_count"] == 1

            photos_hidden = tool_tc.get("/api/nas/photos", params={"hide_paired_raw": True}).json()
            assert photos_hidden["total_photos"] == 1
            p0 = photos_hidden["photos"][0]
            assert p0["ref"] == f"album:{p0['photo_id']}"
            assert p0["paired_raw_count"] == 1

            photos_unhidden = tool_tc.get("/api/nas/photos", params={"hide_paired_raw": False}).json()
            assert photos_unhidden["total_photos"] == 2

            tb = tool_tc.get("/api/nas/thumbnail", params={"ref": p0["ref"]})
            assert tb.status_code == 200 and tb.headers["content-type"].startswith("image/jpeg")

            # 3. Generate 3D model from Album App ref -> auto-publishes back to Album App!
            sub = tool_tc.post(
                "/api/jobs/from-source",
                json={"method": "mock-3d", "nas_refs": [p0["ref"]], "publish_to_album": True},
            )
            assert sub.status_code == 202
            jid = sub.json()["job"]["job_id"]
            jr = _wait_job(tool_tc, jid, need_album_artifact=True)
            assert jr["status"] == "completed", jr["message"]
            model_art_id = jr["outputs"].get("album_artifact_id")
            assert model_art_id, f"回传相册未落地：{jr['message']}"

            hist = tool_tc.get(f"/api/history/{jid}").json()["item"]
            assert hist["album_artifact_id"] == model_art_id

            # 4. Non-destructive camera script export -> auto-publishes video linked to parent 3D model!
            exp = tool_tc.post(
                "/api/exports/camera-script",
                json={
                    "ply_url_or_path": jr["outputs"]["ply_url"],
                    "parent_job_id": jid,
                    "publish_to_album": True,
                    "script": {
                        "duration_sec": 3.0,
                        "fps": 24,
                        "output_format": "mp4",
                        "keyframes": [
                            {"t": 0.0, "zoom": 1.0},
                            {"t": 3.0, "zoom": 1.6},
                        ],
                    },
                },
            )
            assert exp.status_code == 202
            ejid = exp.json()["job"]["job_id"]
            ejr = _wait_job(tool_tc, ejid, need_album_artifact=True)
            assert ejr["status"] == "completed", ejr["message"]
            assert ejr["outputs"].get("album_artifact_id"), f"回传相册未落地：{ejr['message']}"

            # 5. Album App API now holds both model_3d and child video_export!
            arts = tool_tc.get("/api/album/artifacts", params={"source_photo_id": p0["photo_id"]}).json()
            assert arts["total"] == 2
            vid_art = next(a for a in arts["items"] if a["artifact_kind"] == "video_export")
            assert vid_art["parent_artifact_id"] == model_art_id
            assert album_tc.get(vid_art["files"][0]["url"]).status_code == 200


def test_live_photo_pairing_and_readonly_delete_fallback(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify Apple Live Photo (.MOV) pairing/streaming and read-only mount safe trash fallback."""
    import errno
    import shutil

    lib_dir = tmp_path / "nas_photos"
    data_dir = tmp_path / "album_data"

    _make_jpg(lib_dir / "2026" / "IMG_7923.JPG", (90, 140, 210))
    (lib_dir / "2026" / "IMG_7923.MOV").write_bytes(b"ftypqt  mock-mov-payload")
    _make_jpg(lib_dir / "2026" / "IMG_8001.JPG", (210, 90, 90))

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "手机图库", "root_path": str(lib_dir)}],
    )
    rescan = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert rescan["live_photo_count"] == 1

    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        hp = client.get("/api/v1/health").json()
        assert hp["stats"]["active_photos"] == 2
        assert hp["stats"]["live_photo_count"] == 1

        only_live = client.get("/api/v1/albums/all/photos", params={"only_live": True}).json()
        assert only_live["total_photos"] == 1
        lp = only_live["photos"][0]
        assert lp["file_name"] == "IMG_7923.JPG"
        assert lp["has_live_photo"] is True
        assert lp["live_video_url"] == f"/api/v1/photos/{lp['photo_id']}/live"

        # Streaming live video falls back cleanly when ffmpeg isn't transcoding a mock file
        live_res = client.get(lp["live_video_url"])
        assert live_res.status_code == 200
        assert live_res.content == b"ftypqt  mock-mov-payload"
        view_res = client.get(lp["view_url"])
        assert view_res.status_code == 200 and view_res.headers["content-type"].startswith("image/")

        # Simulate Read-Only filesystem (EROFS) on delete -> never HTTP 500, moves logically + keeps after rescan
        orig_move = shutil.move

        def _ro_move(*args: Any, **kwargs: Any) -> Any:
            raise OSError(errno.EROFS, "Read-only file system")

        monkeypatch.setattr(shutil, "move", _ro_move)
        del_res = client.post(
            "/api/v1/photos/batch-delete",
            json={"photo_ids": [lp["photo_id"]], "delete_paired_raw": True, "permanent": False},
        )
        assert del_res.status_code == 200
        body = del_res.json()["result"]
        assert body["processed"] == 2
        assert body["deleted_live_companions"] == 1
        assert body["logical_only_ro"] == 2
        assert body["warnings"]

        # Re-scanning while file still sits on RO disk must keep it in Trash!
        monkeypatch.setattr(shutil, "move", orig_move)
        store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
        assert client.get("/api/v1/albums/all/photos").json()["total_photos"] == 1
        trash = client.get("/api/v1/trash").json()
        assert trash["total_photos"] == 1
        assert trash["photos"][0]["trash_reason"] == "readonly_logical"

        # Undo/Restore brings back both photo & Live status cleanly
        client.post("/api/v1/trash/restore", json={"photo_ids": [lp["photo_id"]]})
        restored = client.get("/api/v1/albums/all/photos", params={"only_live": True}).json()
        assert restored["total_photos"] == 1
        assert restored["photos"][0]["has_live_photo"] is True

        # Now simulate RO soft-delete followed by Purge on RO -> queued in ro_pending_deletes!
        monkeypatch.setattr(shutil, "move", _ro_move)
        client.post(
            "/api/v1/photos/batch-delete",
            json={"photo_ids": [lp["photo_id"]], "delete_paired_raw": True, "permanent": False},
        )
        monkeypatch.setattr(shutil, "move", orig_move)

        orig_unlink = Path.unlink

        def _ro_unlink(self: Path, missing_ok: bool = False) -> None:
            raise OSError(errno.EROFS, "Read-only file system")

        monkeypatch.setattr(Path, "unlink", _ro_unlink)
        purge_res = client.post("/api/v1/trash/purge", json={"photo_ids": []}).json()["result"]
        assert purge_res["queued_ro"] == 2
        pending = client.get("/api/v1/trash/pending-ro").json()
        assert pending["total"] == 2

        # Rescan while files still exist on RO disk must NOT re-import pending RO deletes
        store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
        assert client.get("/api/v1/albums/all/photos").json()["total_photos"] == 1

        # Once disk becomes writable again, execute pending RO deletes cleans them physically!
        monkeypatch.setattr(Path, "unlink", orig_unlink)
        exec_res = client.post("/api/v1/trash/pending-ro/execute").json()["result"]
        assert exec_res["deleted"] == 2
        assert not (lib_dir / "2026" / "IMG_7923.JPG").exists()
        assert not (lib_dir / "2026" / "IMG_7923.MOV").exists()
        assert client.get("/api/v1/trash/pending-ro").json()["total"] == 0


def test_magic_byte_mismatch_decoding_and_zero_byte_guard(tmp_path: Path) -> None:
    """Sniff magic bytes when extension disagrees; 0-byte files are skipped, corrupt files degrade safely."""
    import io

    lib_dir = tmp_path / "nas_mismatch"
    lib_dir.mkdir(parents=True, exist_ok=True)
    data_dir = tmp_path / "album_data"

    # 1. JPEG payload stored in .PNG and .HEIC extensions
    jpg_buf = io.BytesIO()
    Image.new("RGB", (160, 120), (200, 90, 60)).save(jpg_buf, format="JPEG", quality=90)
    (lib_dir / "misnamed_jpg.PNG").write_bytes(jpg_buf.getvalue())
    (lib_dir / "misnamed_jpg.HEIC").write_bytes(jpg_buf.getvalue())

    # 2. PNG payload stored inside RAW (.ORF) extension (e.g. Olympus converted file keeping .ORF suffix)
    png_buf = io.BytesIO()
    Image.new("RGB", (140, 100), (50, 180, 110)).save(png_buf, format="PNG")
    (lib_dir / "misnamed_png.ORF").write_bytes(png_buf.getvalue())

    # 3. Zero-byte and unrecognizable-header files (both kept out by the scanner)
    (lib_dir / "empty.jpg").write_bytes(b"")
    (lib_dir / "corrupt.heic").write_bytes(b"\x11\x22\x33\x44corrupt_sector" * 20)

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "混杂图库", "root_path": str(lib_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=True)
    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        rows = {
            p["file_name"]: p
            for p in client.get("/api/v1/albums/all/photos", params={"hide_paired_raw": False}).json()["photos"]
        }
        # The scanner keeps unusable files out of the library entirely: 0-byte
        # files (st_size <= 0) and files whose container header is unrecognizable
        # (album_scanner._unreadable_media). Only decodable media is imported.
        assert set(rows.keys()) == {"misnamed_jpg.PNG", "misnamed_jpg.HEIC", "misnamed_png.ORF"}

        for good_name, expected_view_ct in (
            ("misnamed_jpg.PNG", "image/jpeg"),
            ("misnamed_jpg.HEIC", "image/jpeg"),
            ("misnamed_png.ORF", "image/png"),
        ):
            p = rows[good_name]
            t_res = client.get(p["thumb_url"])
            assert t_res.status_code == 200 and t_res.headers["content-type"].startswith("image/jpeg")
            v_res = client.get(p["view_url"])
            assert v_res.status_code == 200 and v_res.headers["content-type"].startswith(expected_view_ct)
            o_res = client.get(f"{p['original_url']}?convert_for_3d=true")
            assert o_res.status_code == 200

        # No broken entry lingers in the gallery, so there is nothing to 400 on.
        assert "empty.jpg" not in rows and "corrupt.heic" not in rows


def test_gps_exif_location_filtering_path_lookup_and_3d_lab_integration(tmp_path: Path, monkeypatch: Any) -> None:
    """Verify EXIF/GPS extraction, trim.photos location backfill, city filter, path/album:ID search, and 3D Lab forwarding."""
    import sqlite3
    from PIL import ExifTags

    lib_dir = tmp_path / "nas_geo"
    lib_dir.mkdir(parents=True, exist_ok=True)
    album_data = tmp_path / "album_data"
    trim_db = tmp_path / "trim_photo.db"
    tool_root = tmp_path / "tool_root"
    (tool_root / "viewer").mkdir(parents=True)
    (tool_root / "viewer" / "index.html").write_text("<html></html>", encoding="utf-8")

    # Photo 1: JPEG with embedded EXIF camera + exposure + GPS (Shanghai coords)
    p1 = lib_dir / "2026" / "IMG_SH_EXIF.jpg"
    p1.parent.mkdir(parents=True, exist_ok=True)
    img1 = Image.new("RGB", (200, 150), (30, 120, 210))
    exif1 = Image.Exif()
    exif1[ExifTags.Base.Make] = "Apple"
    exif1[ExifTags.Base.Model] = "iPhone 15 Pro"
    exif1[ExifTags.Base.DateTimeOriginal] = "2026:06:01 12:34:56"
    exif1[ExifTags.IFD.Exif] = {
        ExifTags.Base.FNumber: (18, 10),
        ExifTags.Base.ExposureTime: (1, 125),
        ExifTags.Base.ISOSpeedRatings: 160,
        ExifTags.Base.FocalLength: (24, 1),
    }
    exif1[ExifTags.IFD.GPSInfo] = {
        1: "N",
        2: (31.0, 14.0, 0.0),
        3: "E",
        4: (121.0, 28.0, 0.0),
    }
    img1.save(p1, format="JPEG", quality=92, exif=exif1.tobytes())

    # Photo 2 & 3: Plain JPEGs enriched later from fnOS trim.photos DB (Suzhou vs no location)
    p2 = lib_dir / "2026" / "IMG_SUZHOU.jpg"
    p3 = lib_dir / "2026" / "IMG_NOLOC.jpg"
    _make_jpg(p2, (200, 160, 80))
    _make_jpg(p3, (120, 120, 120))

    # Build mock trim.photos DB matching fnOS schema
    with sqlite3.connect(trim_db) as tconn:
        tconn.executescript(
            """
            CREATE TABLE photo (
                id INTEGER PRIMARY KEY,
                file_path TEXT, width INTEGER, height INTEGER, date_time TEXT,
                make TEXT, model TEXT, fumber TEXT, exposure_time TEXT,
                ISO_speed_ratings TEXT, focal_length TEXT,
                country_code TEXT, city TEXT, geo TEXT, latitude TEXT, longitude TEXT
            );
            CREATE TABLE user_album (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE user_photo (id INTEGER PRIMARY KEY, photo_id INTEGER);
            CREATE TABLE album_user_photo (album_id INTEGER, user_photo_id INTEGER);
            """
        )
        tconn.execute(
            """
            INSERT INTO photo VALUES (1, ?, 4032, 3024, '2026:06:01 12:34:56',
              'Apple', 'iPhone 15 Pro', '1.8', '1/125', '160', '24',
              'CN', '上海市', '中国,上海市,嘉定区,安亭镇', '31.233333', '121.466667')
            """,
            (str(p1.resolve()),),
        )
        tconn.execute(
            """
            INSERT INTO photo VALUES (2, ?, 4000, 3000, '2026:06:02 15:00:00',
              'SONY', 'ILCE-7M4', '2.8', '1/500', '100', '35',
              'CN', '苏州市', '中国,江苏省,苏州市,姑苏区', '31.300000', '120.620000')
            """,
            (str(p2.resolve()),),
        )

    store = AlbumStore(
        album_data,
        default_roots=[{"library_id": "main", "label": "旅拍库", "root_path": str(lib_dir)}],
        trim_photos_db=trim_db,
    )
    # First scan WITHOUT trim metadata so we test EXIF probing + later SQL backfill!
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=True)
    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        # Lazy detail & probed EXIF/GPS work even before trim backfill
        all_rows = {p["file_name"]: p for p in client.get("/api/v1/albums/all/photos").json()["photos"]}
        r1 = all_rows["IMG_SH_EXIF.jpg"]
        assert r1["camera_make"] == "Apple"
        assert r1["f_number"] == "1.8"
        assert r1["exposure_time"] == "1/125"
        assert r1["iso"] == "160"
        assert r1["latitude"].startswith("31.233")
        det = client.get(f"/api/v1/photos/{r1['photo_id']}/detail").json()["photo"]
        assert det["longitude"].startswith("121.466")

        # Run fast trim metadata backfill & verify geo/location + filters
        sync_res = store.sync_trim_metadata_only()
        assert sync_res["updated"] == 2

        locs = client.get("/api/v1/locations").json()
        assert locs["total_with_location"] == 2
        assert locs["unknown_count"] == 1
        assert {item["city"]: item["count"] for item in locs["locations"]} == {"上海市": 1, "苏州市": 1}

        sh_only = client.get("/api/v1/albums/all/photos", params={"location": "上海市"}).json()
        assert sh_only["total_photos"] == 1
        assert sh_only["photos"][0]["geo_text"] == "中国,上海市,嘉定区,安亭镇"

        no_loc = client.get("/api/v1/albums/all/photos", params={"location": "__none__"}).json()
        assert no_loc["total_photos"] == 1 and no_loc["photos"][0]["file_name"] == "IMG_NOLOC.jpg"

        # Exact NAS file path & `album:<id>` query lookup for 3D Lab copy-paste UX
        by_path = client.get("/api/v1/albums/all/photos", params={"query": str(p2.resolve())}).json()
        assert by_path["total_photos"] == 1 and by_path["photos"][0]["file_name"] == "IMG_SUZHOU.jpg"
        p2_id = by_path["photos"][0]["photo_id"]
        by_ref = client.get("/api/v1/albums/all/photos", params={"query": f"album:{p2_id}"}).json()
        assert by_ref["total_photos"] == 1 and by_ref["photos"][0]["photo_id"] == p2_id

        # Wire Spatial 3D Lab API to verify /api/nas/locations & /api/nas/photos?location=...
        base_prefix = "http://mock-album:8810"
        monkeypatch.setattr(httpx, "get", lambda url, params=None, **kw: _ProxiedHttpxResponse(client.get(url[len(base_prefix):], params=params)))
        monkeypatch.setattr(httpx, "post", lambda url, data=None, files=None, **kw: _ProxiedHttpxResponse(client.post(url[len(base_prefix):], data=data, files=files)))

        jm = JobManager(tool_root, methods_provider=lambda _r, _rf=False: [])
        tool_app = create_api_app(tool_root, job_manager=jm)
        with TestClient(tool_app) as tool_tc:
            tool_tc.post("/api/album/config", json={"base_url": base_prefix, "auto_publish": False})
            nas_locs = tool_tc.get("/api/nas/locations").json()
            assert {item["city"] for item in nas_locs["locations"]} == {"上海市", "苏州市"}

            sz = tool_tc.get("/api/nas/photos", params={"location": "苏州市"}).json()
            assert sz["total_photos"] == 1
            assert sz["photos"][0]["city"] == "苏州市"
            assert sz["photos"][0]["f_number"] == "2.8"
            assert sz["photos"][0]["nas_path"] == str(p2.resolve())

            tl_sz = tool_tc.get("/api/nas/timeline", params={"location": "苏州市"}).json()
            assert tl_sz["total_photos"] == 1


def test_permanent_direct_delete_and_viewer_camera_presets(tmp_path: Path) -> None:
    """Verify permanent=True directly unlinks files without creating trash, and viewer presets validate against CameraScript."""
    import re
    import shutil
    import subprocess
    from spatial_lab.gaussian_preview import CameraScript

    lib_dir = tmp_path / "nas_perm"
    data_dir = tmp_path / "album_data"
    jpg = lib_dir / "2026" / "IMG_PERM.JPG"
    orf = lib_dir / "2026" / "IMG_PERM.ORF"
    mov = lib_dir / "2026" / "IMG_PERM.MOV"
    _make_jpg(jpg, (180, 90, 60))
    orf.write_bytes(b"orf-payload")
    mov.write_bytes(b"ftypqt  mov-payload")

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "读写测试", "root_path": str(lib_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        rows = client.get("/api/v1/albums/all/photos").json()["photos"]
        assert len(rows) == 1
        pid = rows[0]["photo_id"]

        res = client.post(
            "/api/v1/photos/batch-delete",
            json={"photo_ids": [pid], "delete_paired_raw": True, "permanent": True},
        )
        assert res.status_code == 200
        body = res.json()["result"]
        assert body["permanent"] is True
        assert body["processed"] == 3
        assert body["deleted_raw_companions"] == 1
        assert body["deleted_live_companions"] == 1
        assert body["logical_only_ro"] == 0
        assert not jpg.exists() and not orf.exists() and not mov.exists()
        assert not (lib_dir / ".spatial_album_trash").exists()
        assert client.get("/api/v1/trash").json()["total_photos"] == 0
        assert client.get("/api/v1/albums/all/photos").json()["total_photos"] == 0

    viewer_html = (
        Path(__file__).resolve().parents[1] / "apps" / "studio3d" / "viewer" / "index.html"
    ).read_text(encoding="utf-8")
    m = re.search(r"const EDIT_PRESETS = (\[[\s\S]*?\n\s*\]);", viewer_html)
    assert m is not None
    node_bin = shutil.which("node")
    assert node_bin is not None
    out = subprocess.check_output(
        [node_bin, "-e", f"console.log(JSON.stringify({m.group(1)}))"],
        text=True,
        encoding="utf-8",
    )
    presets = json.loads(out)
    assert len(presets) >= 13
    assert presets[0]["id"] == "visionpro_breathing"
    assert presets[0]["wobble_amp"] == 1.0
    assert any(p["group"] == "showcase" for p in presets)
    for p in presets:
        script = CameraScript.from_dict(
            {
                "duration_sec": p["duration"],
                "easing": p["easing"],
                "wobble_amp": p.get("wobble_amp", 0.0),
                "keyframes": p["keyframes"],
                "output_format": "mp4",
            }
        )
        assert len(script.keyframes) >= 2
        assert script.keyframes[-1].t <= script.duration_sec + 1e-6

    # Verify default Vision Pro preset produces exact closed-loop forward breathing trajectory
    from spatial_lab.gaussian_preview import _vision_pro_wobble_offset, evaluate_camera_pose

    vp = presets[0]
    vp_script = CameraScript.from_dict(
        {
            "duration_sec": vp["duration"],
            "easing": vp["easing"],
            "wobble_amp": vp["wobble_amp"],
            "keyframes": vp["keyframes"],
            "output_format": "mp4",
        }
    )
    ext_0, zoom_0, _ = evaluate_camera_pose(vp_script, 0.0, near_dist=1.5, focus_dist=2.0, fov_diag=1.8)
    ext_mid, zoom_mid, _ = evaluate_camera_pose(vp_script, vp["duration"] / 2.0, near_dist=1.5, focus_dist=2.0, fov_diag=1.8)
    ext_end, _, _ = evaluate_camera_pose(vp_script, vp["duration"], near_dist=1.5, focus_dist=2.0, fov_diag=1.8)
    assert zoom_0 == zoom_mid == 1.0
    # Halfway through cycle (phase=pi), forward breathing reaches +max_z toward target so z translation shrinks relative to t=0
    assert float(ext_mid[2, 3]) < float(ext_0[2, 3])
    assert abs(float(ext_0[2, 3]) - float(ext_end[2, 3])) < 1e-4
    off_q = _vision_pro_wobble_offset(1.5707963, 1.5, fov_diag=1.8, amp=1.0)
    assert off_q[0] > 0.15  # 0.07 * 1.8 * 1.5 = 0.189 (authentic SHARP/Vision Pro FOV-scaled sway)

    # Verify wobble_speed scaling + per-parameter custom bezier curves & overshoot in CameraScript
    custom_script = CameraScript.from_dict(
        {
            "duration_sec": 4.0,
            "easing": "linear",
            "wobble_amp": 1.0,
            "wobble_speed": 2.0,
            "param_curves": {
                "zoom": [0.34, 1.4, 0.64, 1.0],  # overshoot bezier
                "yaw_deg": [0.16, 1.0, 0.30, 1.0],  # fast out ease
            },
            "keyframes": [
                {"t": 0.0, "yaw_deg": 0.0, "zoom": 1.0},
                {"t": 4.0, "yaw_deg": 20.0, "zoom": 2.0},
            ],
        }
    )
    assert custom_script.wobble_speed == 2.0
    assert "zoom" in (custom_script.param_curves or {})
    # At t=2.0 (50%), zoom uses overshoot bezier (> linear 1.5, yaw fast-out > linear 10 deg), and wobble completed 1 full cycle (2.0 * 0.5)
    _, zoom_50, kf_50 = evaluate_camera_pose(custom_script, 2.0, near_dist=1.5, focus_dist=2.0, fov_diag=1.8)
    _, zoom_75, _ = evaluate_camera_pose(custom_script, 3.0, near_dist=1.5, focus_dist=2.0, fov_diag=1.8)
    assert kf_50.yaw_deg > 12.0
    assert zoom_50 > 1.5
    assert zoom_75 > 1.9  # fast approach / overshoot near end
    ser = custom_script.to_dict()
    assert ser["wobble_speed"] == 2.0 and ser["param_curves"]["zoom"] == [0.34, 1.4, 0.64, 1.0]


def test_pre_crop_upload_source_exif_scaling_and_preview_endpoint(tmp_path: Path) -> None:
    """Verify normalized pre-crop on upload/reuse keeps sources intact, scales EXIF 35mm focal length, and decodes previews."""
    import io
    from PIL import ExifTags

    tool_root = tmp_path / "tool_crop"
    (tool_root / "viewer").mkdir(parents=True)
    (tool_root / "viewer" / "index.html").write_text("<html></html>", encoding="utf-8")

    # Build 400x300 JPEG with FocalLengthIn35mmFilm = 24
    img = Image.new("RGB", (400, 300), (60, 140, 210))
    ex = Image.Exif()
    ex[ExifTags.Base.Orientation] = 1
    ex[ExifTags.IFD.Exif] = {ExifTags.Base.FocalLengthIn35mmFilm: 24, 0xA002: 400, 0xA003: 300}
    raw_buf = io.BytesIO()
    img.save(raw_buf, format="JPEG", quality=95, exif=ex.tobytes())
    raw_bytes = raw_buf.getvalue()

    captured_dims: list[tuple[int, int, int | None]] = []

    def _inspect_runner(record: Any, input_dir: Path, output_dir: Path) -> dict[str, Any]:
        inp = input_dir / record.input_files[0]
        with Image.open(inp) as im:
            ex_out = im.getexif()
            ifd = ex_out.get_ifd(ExifTags.IFD.Exif) or {}
            f35 = ifd.get(ExifTags.Base.FocalLengthIn35mmFilm)
            captured_dims.append((im.size[0], im.size[1], int(f35) if f35 else None))
        ply = output_dir / f"{inp.stem}.ply"
        ply.write_bytes(b"ply\nformat binary_little_endian 1.0\nelement vertex 1\nend_header\n")
        return {"outputs": {"ply_url": f"/files/{ply.relative_to(tool_root).as_posix()}"}, "metrics": {}}

    fake_methods = [
        MethodSpec(
            id="mock-crop-3d",
            name="Mock Crop 3D",
            category="single-image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="local",
            estimated_time="1s",
            output_formats=[".ply"],
            description="mock",
        )
    ]
    jm = JobManager(tool_root, methods_provider=lambda _r, _rf=False: fake_methods, custom_runner=_inspect_runner)
    app = create_api_app(tool_root, job_manager=jm)
    with TestClient(app) as client:
        # 1. Preview endpoint returns oriented JPEG
        prev_res = client.post(
            "/api/preview-image",
            files={"file": ("scene.jpg", raw_bytes, "image/jpeg")},
        )
        assert prev_res.status_code == 200 and prev_res.headers["content-type"].startswith("image/jpeg")

        # 2. Submit upload WITH 50% x 50% center crop -> 200x150 output & 35mm focal scaled 24 -> 48
        job_res = client.post(
            "/api/jobs",
            data={
                "method": "mock-crop-3d",
                "render_preview": "false",
                "publish_to_album": "false",
                "crop_json": json.dumps({"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}),
            },
            files={"files": ("scene.jpg", raw_bytes, "image/jpeg")},
        )
        assert job_res.status_code == 202
        job = job_res.json()["job"]
        assert job["options"]["crop"] == {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}
        for _ in range(30):
            cur = client.get(f"/api/jobs/{job['job_id']}").json()["job"]
            if cur["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert cur["status"] == "completed"
        assert captured_dims[0] == (200, 150, 48)

        # 3. Upload uncropped original once so we can test non-destructive from-source re-crop
        full_res = client.post(
            "/api/jobs",
            data={"method": "mock-crop-3d", "render_preview": "false", "publish_to_album": "false"},
            files={"files": ("full.jpg", raw_bytes, "image/jpeg")},
        )
        assert full_res.status_code == 202
        full_job = full_res.json()["job"]
        orig_sid = full_job["options"]["source_ids"][0]
        cached_orig = jm.catalog.get_source_cached_file(orig_sid)
        assert cached_orig is not None

        # Submit from-source with left-half crop (200x300)
        recrop_res = client.post(
            "/api/jobs/from-source",
            json={
                "method": "mock-crop-3d",
                "source_ids": [orig_sid],
                "render_preview": False,
                "publish_to_album": False,
                "crop": {"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0},
            },
        )
        assert recrop_res.status_code == 202
        recrop_job = recrop_res.json()["job"]
        for _ in range(30):
            cur2 = client.get(f"/api/jobs/{recrop_job['job_id']}").json()["job"]
            if cur2["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert cur2["status"] == "completed"
        assert captured_dims[-1][:2] == (200, 300)
        # Cached original remains completely untouched 400x300!
        with Image.open(cached_orig) as orig_im:
            assert orig_im.size == (400, 300)


@requires_built_ui
def test_album_splat_viewer_route_and_inline_ply_serving(tmp_path: Path) -> None:
    """Verify spatial_album serves built-in WebGL2 3DGS viewer and caches .ply artifact streams inline."""
    lib_dir = tmp_path / "nas_3d"
    data_dir = tmp_path / "album_data"
    jpg = lib_dir / "2026" / "IMG_SCENE.JPG"
    _make_jpg(jpg, (120, 180, 220))

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "主图库", "root_path": str(lib_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        sv = client.get("/splat-viewer")
        assert sv.status_code == 200 and "gl.drawArraysInstanced" in sv.text
        assert "Vision Pro" in sv.text

        # Verify frontend UI index.html and assets mounting
        ui_res = client.get("/")
        assert ui_res.status_code == 200
        assert '<div id="app"></div>' in ui_res.text
        import re
        js_match = re.search(r'src=["\']\./assets/([^"\']+\.js)["\']', ui_res.text)
        assert js_match is not None
        js_res = client.get(f"/assets/{js_match.group(1)}")
        assert js_res.status_code == 200
        css_match = re.search(r'href=["\']\./assets/([^"\']+\.css)["\']', ui_res.text)
        assert css_match is not None
        css_res = client.get(f"/assets/{css_match.group(1)}")
        assert css_res.status_code == 200

        pid = client.get("/api/v1/albums/all/photos").json()["photos"][0]["photo_id"]
        up = client.post(
            "/api/v1/artifacts",
            data={"artifact_kind": "model_3d", "method": "sharp-mac-m4", "title": "scene", "source_photo_id": str(pid)},
            files=[("files", ("scene.ply", b"ply\nformat binary_little_endian 1.0\n", "application/octet-stream"))],
        )
        assert up.status_code == 201
        ply_url = up.json()["artifact"]["files"][0]["url"]

        inline_res = client.get(ply_url)
        assert inline_res.status_code == 200
        assert "attachment" not in inline_res.headers.get("content-disposition", "")
        assert "max-age=86400" in inline_res.headers.get("cache-control", "")

        dl_res = client.get(f"{ply_url}?download=1")
        assert dl_res.status_code == 200
        assert "attachment" in dl_res.headers.get("content-disposition", "")


def test_duplicate_detection_hash_matching_name_variants_and_batch_resolve(tmp_path: Path) -> None:
    lib_dir = tmp_path / "nas_photos"
    data_dir = tmp_path / "album_data"

    # 1. Exact hash duplicates (same file_size and bytes).
    # A real JPEG payload keeps the scanner's container guard happy.
    import io

    jpg_buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 100, 50)).save(jpg_buf, format="JPEG", quality=90)
    exact_bytes = jpg_buf.getvalue()
    (lib_dir / "2024").mkdir(parents=True, exist_ok=True)
    (lib_dir / "backup").mkdir(parents=True, exist_ok=True)
    (lib_dir / "2024" / "IMG_1001.JPG").write_bytes(exact_bytes)
    (lib_dir / "2024" / "IMG_1001_copy.JPG").write_bytes(exact_bytes)
    (lib_dir / "backup" / "IMG_1001.JPG").write_bytes(exact_bytes)

    # 2. Name-variant copies with different sizes (e.g. re-saved/cropped copies)
    _make_jpg(lib_dir / "2024" / "PHOTO_2025.JPG", (100, 150, 200))
    _make_jpg(lib_dir / "2024" / "PHOTO_2025_2.JPG", (110, 160, 210))
    _make_jpg(lib_dir / "2024" / "PHOTO_2025 - 副本.JPG", (120, 170, 220))

    # 3. Legitimate sequence numbers (no base DSC exists, different sizes).
    # Use real JPEG payloads: the scanner now rejects unrecognizable headers.
    _make_jpg(lib_dir / "2024" / "DSC_0001.JPG", (15, 25, 35))
    _make_jpg(lib_dir / "2024" / "DSC_0002.JPG", (40, 50, 60))

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "主图库", "root_path": str(lib_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=True)

    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        # A. Trigger duplicate scan
        scan_res = client.post("/api/v1/duplicates/scan").json()
        assert "scanned" in scan_res
        assert scan_res["scanned"] >= 3

        # B. Check summary
        summary = client.get("/api/v1/duplicates/summary").json()
        assert summary["exact_group_count"] >= 1
        assert summary["name_copy_group_count"] >= 1
        assert summary["total_reclaimable_bytes"] > 0
        assert summary["total_reclaimable_photos"] >= 2

        # C. List exact duplicates
        exact_res = client.get("/api/v1/duplicates", params={"kind": "exact"}).json()
        assert exact_res["total_groups"] >= 1
        grp = exact_res["groups"][0]
        assert grp["kind"] == "exact"
        assert len(grp["photos"]) == 3
        # Exactly one kept, rest redundant
        kept = [p for p in grp["photos"] if p["is_suggested_keep"]]
        redundant = [p for p in grp["photos"] if not p["is_suggested_keep"]]
        assert len(kept) == 1
        assert len(redundant) == 2

        # D. List name_copy duplicates
        name_res = client.get("/api/v1/duplicates", params={"kind": "name_copy"}).json()
        assert name_res["total_groups"] >= 1
        name_grp = next(g for g in name_res["groups"] if g["base_stem"] == "photo_2025")
        assert len(name_grp["photos"]) == 3
        # Clean stem PHOTO_2025.JPG is preferred keep
        clean_p = next(p for p in name_grp["photos"] if p["file_name"] == "PHOTO_2025.JPG")
        assert clean_p["is_suggested_keep"] is True
        assert clean_p["copy_tag"] == ""
        # Suffix copies have non-empty copy_tag
        copy_p = next(p for p in name_grp["photos"] if p["file_name"] == "PHOTO_2025_2.JPG")
        assert copy_p["copy_tag"] == "_2"
        assert copy_p["is_suggested_keep"] is False

        # E. Batch resolve: move redundant copies to trash
        to_delete = [p["photo_id"] for p in redundant]
        del_res = client.post(
            "/api/v1/duplicates/batch-resolve",
            json={"photo_ids": to_delete, "permanent": False},
        ).json()
        assert del_res["result"]["physical_moved"] == 2

        # Post-delete summary
        new_summary = client.get("/api/v1/duplicates/summary").json()
        assert new_summary["exact_group_count"] == 0


def test_storage_disks_browse_and_mounts_management(tmp_path: Path) -> None:
    lib_dir = tmp_path / "nas_photos"
    data_dir = tmp_path / "album_data"
    sub1 = lib_dir / "2024" / "trip"
    sub2 = lib_dir / "2025"
    sub1.mkdir(parents=True, exist_ok=True)
    sub2.mkdir(parents=True, exist_ok=True)
    _make_jpg(sub1 / "photo1.jpg")

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "主图库", "root_path": str(lib_dir)}],
    )
    app = create_album_app(store, auto_scan_on_startup=False)

    with TestClient(app) as client:
        # 1. System disks list
        disks_res = client.get("/api/v1/storage/disks").json()
        assert "disks" in disks_res
        assert len(disks_res["disks"]) >= 1

        # 2. Browse directory
        browse_root = client.get("/api/v1/storage/browse").json()
        assert "folders" in browse_root

        browse_lib = client.get("/api/v1/storage/browse", params={"path": str(lib_dir)}).json()
        names = [f["name"] for f in browse_lib["folders"]]
        assert "2024" in names and "2025" in names

        browse_2024 = client.get("/api/v1/storage/browse", params={"path": str(lib_dir / "2024")}).json()
        assert any(f["name"] == "trip" for f in browse_2024["folders"])

        # 3. Mounts CRUD
        create_res = client.post(
            "/api/v1/mounts",
            json={
                "label": "远端相册备份",
                "mount_type": "smb",
                "remote_target": "//192.168.1.100/photos",
                "username": "nas_user",
                "password": "secret_password",
                "options": "vers=3.0",
                "perform_mount_now": False,  # skip real network mount during test
            },
        ).json()
        assert "mount" in create_res
        mnt_id = create_res["mount"]["mount_id"]
        assert create_res["mount"]["label"] == "远端相册备份"
        assert create_res["mount"]["password"] == "******"

        # List mounts
        mounts_list = client.get("/api/v1/mounts").json()["mounts"]
        assert any(m["mount_id"] == mnt_id for m in mounts_list)

        # Add mount as library
        add_lib = client.post(f"/api/v1/mounts/{mnt_id}/add-library", json={"label": "挂载图库"}).json()
        assert add_lib["library"]["label"] == "挂载图库"

        # Delete mount
        del_res = client.delete(f"/api/v1/mounts/{mnt_id}").json()
        assert del_res["deleted"] is True
        assert not any(m["mount_id"] == mnt_id for m in client.get("/api/v1/mounts").json()["mounts"])


def test_album_rescan_skips_movie_libraries_without_reading_their_table(tmp_path: Path) -> None:
    """相册扫描要跳过影视库目录，但不能自己去查 `movie_libraries` 表。

    这条用例同时钉住两件事：
    1. 装配层确实把影视域的方法注入给了相册（`bind_movie_roots_provider`）；
    2. 行为没变——影视目录里的 jpg 不会被当照片索引。
    """
    photos_dir = tmp_path / "photos"
    movies_dir = tmp_path / "movies"
    _make_jpg(photos_dir / "IMG_1000.jpg")
    _make_jpg(movies_dir / "some_movie" / "poster.jpg")

    store = AlbumStore(
        tmp_path / "data",
        default_roots=[{"library_id": "main", "label": "图库", "root_path": str(photos_dir)}],
    )
    app = create_album_app(store, auto_scan_on_startup=False)

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/movies/libraries",
            json={"label": "影视库", "root_path": str(movies_dir), "category": "movie"},
        )
        assert created.status_code == 200, created.text

        assert store._movie_roots_provider is not None, "装配层没有注入影视库根目录来源"
        assert str(movies_dir.resolve()) in store._movie_roots()

        stats = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
        assert stats["total_active"] == 1

        names = [p["file_name"] for p in client.get("/api/v1/albums/all/photos").json()["photos"]]
        assert names == ["IMG_1000.jpg"], "影视库目录被当成相册索引了"
