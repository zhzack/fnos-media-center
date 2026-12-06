from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from spatial_lab.api_app import create_api_app
from spatial_lab.catalog import CatalogStore
from spatial_lab.job_manager import JobManager
from spatial_lab.methods import MethodSpec
from spatial_lab.nas_photos import NasPhotoManager


def _render_available() -> bool:
    """运镜导出要真的渲染：要么本机有 torch + plyfile，要么能 ssh 到局域网 Mac mini。

    两个都没有时（比如 GitHub runner）任务会落进远程分支并必然失败——那是环境
    缺失，不是代码回归，所以显式 skip。探测只做一次，失败按 2 秒超时收口。
    """
    if JobManager._can_render_locally():
        return True
    host = os.environ.get("SPATIAL_LAB_MAC_HOST", "mac").strip()
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", host, "true"],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


requires_render = pytest.mark.skipif(
    not _render_available(),
    reason="运镜导出需要本地 torch+plyfile，或可 ssh 的局域网 Mac mini；两者都没有则跳过",
)


def _make_sample_image(path: Path, color: tuple[int, int, int] = (80, 140, 210)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (96, 64), color)
    img.save(path, format="JPEG", quality=92)


def _create_fake_fnos_photo_db(db_path: Path, nas_photo_path: str) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE user_album (id INTEGER PRIMARY KEY, name TEXT, category INTEGER);
        CREATE TABLE photo (
            id INTEGER PRIMARY KEY,
            file_path TEXT,
            file_dir TEXT,
            file_name TEXT,
            file_type TEXT,
            file_size INTEGER,
            width INTEGER,
            height INTEGER,
            date_time TEXT,
            city TEXT,
            model TEXT,
            focal_length TEXT,
            file_hash TEXT
        );
        CREATE TABLE user_photo (id INTEGER PRIMARY KEY, photo_id INTEGER);
        CREATE TABLE album_user_photo (id INTEGER PRIMARY KEY, album_id INTEGER, user_photo_id INTEGER);
        """
    )
    conn.execute("INSERT INTO user_album (id, name, category) VALUES (8, '猫咪', 0)")
    conn.execute(
        """
        INSERT INTO photo (id, file_path, file_dir, file_name, file_type, file_size, width, height, date_time, city, model, focal_length, file_hash)
        VALUES (101, ?, '/vol00/nas_mock/2026', 'cat_sun.jpg', 'jpeg', 12345, 96, 64, '2026:05:01 12:00:00', 'Shanghai', 'iPhone 16 Pro Max', '24.0', 'abc123')
        """,
        (nas_photo_path,),
    )
    conn.execute(
        """
        INSERT INTO photo (id, file_path, file_dir, file_name, file_type, file_size, width, height, date_time, city, model, focal_length, file_hash)
        VALUES (102, '/vol00/nas_mock/2026/deleted.jpg', '/vol00/nas_mock/2026', 'deleted.jpg', 'jpeg', 999, 96, 64, '2026:10:01 12:00:00', 'Shanghai', 'iPhone 16 Pro Max', '24.0', 'def456')
        """
    )
    conn.execute(
        """
        INSERT INTO photo (id, file_path, file_dir, file_name, file_type, file_size, width, height, date_time, city, model, focal_length, file_hash)
        VALUES (103, '/vol00/nas_mock/.@#local/tmp.jpg', '/vol00/nas_mock/.@#local', 'tmp.jpg', 'jpeg', 500, 96, 64, '2026:10:02 12:00:00', '', '', '', 'ghi789')
        """
    )
    conn.execute("INSERT INTO user_photo (id, photo_id) VALUES (501, 101)")
    conn.execute("INSERT INTO user_photo (id, photo_id) VALUES (502, 102)")
    conn.execute("INSERT INTO album_user_photo (id, album_id, user_photo_id) VALUES (1, 8, 501)")
    conn.execute("INSERT INTO album_user_photo (id, album_id, user_photo_id) VALUES (2, 8, 502)")
    conn.commit()
    conn.close()


def _fake_methods(_root: Path, _refresh: bool) -> list[MethodSpec]:
    return [
        MethodSpec(
            id="sharp-auto",
            name="方案 1：SHARP（自动调度）",
            category="single-image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="Mock",
            estimated_time="1s",
            output_formats=[".ply", "_parallax_strip.png"],
            description="mock auto",
        ),
        MethodSpec(
            id="sharp-mac-m4",
            name="方案 1：SHARP（Mac mini M4 MPS）",
            category="single-image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="Mac M4",
            estimated_time="1s",
            output_formats=[".ply"],
            description="mock mac",
        ),
        MethodSpec(
            id="sharp-win-rocm",
            name="方案 1：SHARP（Win RX 9070 XT ROCm）",
            category="single-image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="Win ROCm",
            estimated_time="2s",
            output_formats=[".ply"],
            description="mock win",
        ),
    ]


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = client.get(f"/api/jobs/{job_id}")
        assert res.status_code == 200
        job = res.json()["job"]
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


def test_nas_manager_browse_thumbs_security_and_album_index(tmp_path: Path) -> None:
    nas_dir = tmp_path / "mock_nas_share"
    _make_sample_image(nas_dir / "2026" / "cat_sun.jpg", (200, 120, 60))
    _make_sample_image(nas_dir / "2026" / "sofa.png", (60, 180, 140))
    (nas_dir / "2026" / "ignore.txt").write_text("not an image", encoding="utf-8")
    (tmp_path / "secret.jpg").write_bytes(b"outside")

    nas = NasPhotoManager(tmp_path)
    nas.add_or_update_root(
        label="Mock SMB Share",
        local_path=str(nas_dir),
        nas_prefix="/vol00/nas_mock",
        root_id="mock_share",
    )

    top = nas.browse_folder(root_id="mock_share")
    assert top["configured"] is True
    assert [f["name"] for f in top["folders"]] == ["2026"]

    sub = nas.browse_folder(root_id="mock_share", rel_path="2026")
    assert [p["name"] for p in sub["photos"]] == ["cat_sun.jpg", "sofa.png"]
    cat_ref = sub["photos"][0]["ref"]
    assert cat_ref == "smb:mock_share:2026/cat_sun.jpg"

    thumb = nas.get_or_create_thumbnail(cat_ref, max_edge=128)
    assert thumb.is_file()
    with Image.open(thumb) as im:
        assert max(im.size) <= 128

    try:
        nas.browse_folder(root_id="mock_share", rel_path="..")
    except PermissionError:
        pass
    else:
        raise AssertionError("Expected PermissionError for directory traversal")

    # Import mock fnOS photo.db snapshot
    fake_db = tmp_path / "photo.db"
    _create_fake_fnos_photo_db(fake_db, "/vol00/nas_mock/2026/cat_sun.jpg")
    sync_res = nas.import_fnos_photo_db_file(fake_db)
    assert sync_res["album_count"] == 1
    assert sync_res["supported_photo_count"] == 2
    assert sync_res["accessible_photo_count"] == 1

    albums = nas.list_albums()
    assert len(albums) == 1
    assert albums[0]["name"] == "猫咪"
    assert albums[0]["accessible_count"] == 1

    album_photos = nas.list_album_photos(album_id=8)
    assert album_photos["total_photos"] == 1
    assert album_photos["photos"][0]["ref"] == "nasdb:101"
    assert album_photos["photos"][0]["local_accessible"] is True

    all_album_photos = nas.list_album_photos(album_id=8, only_accessible=False)
    assert all_album_photos["total_photos"] == 2
    by_name = {p["name"]: p for p in all_album_photos["photos"]}
    assert by_name["cat_sun.jpg"]["local_accessible"] is True
    assert by_name["deleted.jpg"]["local_accessible"] is False


def test_nas_timeline_buckets_normalization_and_lazy_pagination(tmp_path: Path) -> None:
    nas_dir = tmp_path / "mock_nas"
    _make_sample_image(nas_dir / "photo" / "2026" / "sep_a.jpg", (210, 100, 50))
    _make_sample_image(nas_dir / "photo" / "2026" / "sep_b.jpg", (180, 120, 70))
    _make_sample_image(nas_dir / "photo" / "导出" / "2023年7月17日" / "export_1.jpg", (60, 160, 200))
    _make_sample_image(nas_dir / "photo" / "VirtualDesktop.Android-20250402-101112.jpg", (90, 90, 220))

    raw_db = tmp_path / "raw_photo.db"
    conn = sqlite3.connect(str(raw_db))
    conn.executescript(
        """
        CREATE TABLE user_album (id INTEGER PRIMARY KEY, name TEXT, category INTEGER);
        CREATE TABLE photo (
            id INTEGER PRIMARY KEY, file_path TEXT, file_dir TEXT, file_name TEXT, file_type TEXT,
            file_size INTEGER, width INTEGER, height INTEGER, date_time TEXT,
            city TEXT, model TEXT, focal_length TEXT, file_hash TEXT
        );
        CREATE TABLE user_photo (id INTEGER PRIMARY KEY, photo_id INTEGER);
        CREATE TABLE album_user_photo (id INTEGER PRIMARY KEY, album_id INTEGER, user_photo_id INTEGER);
        """
    )
    conn.execute("INSERT INTO user_album (id, name, category) VALUES (1, '时间测试', 0)")
    rows = [
        (1, "/vol00/mock/photo/2026/sep_a.jpg", "/vol00/mock/photo/2026", "sep_a.jpg", "jpeg", "2026:09:20 10:00:00"),
        (2, "/vol00/mock/photo/2026/sep_b.jpg", "/vol00/mock/photo/2026", "sep_b.jpg", "jpeg", "2026:09:18 09:00:00"),
        (3, "/vol00/mock/photo/导出/2023年7月17日/export_1.jpg", "/vol00/mock/photo/导出/2023年7月17日", "export_1.jpg", "jpeg", ""),
        (4, "/vol00/mock/photo/VirtualDesktop.Android-20250402-101112.jpg", "/vol00/mock/photo", "VirtualDesktop.Android-20250402-101112.jpg", "jpeg", ""),
    ]
    for pid, fpath, fdir, fname, ftype, dt in rows:
        conn.execute(
            "INSERT INTO photo (id, file_path, file_dir, file_name, file_type, date_time) VALUES (?, ?, ?, ?, ?, ?)",
            (pid, fpath, fdir, fname, ftype, dt),
        )
        conn.execute("INSERT INTO user_photo (id, photo_id) VALUES (?, ?)", (pid, pid))
        conn.execute("INSERT INTO album_user_photo (id, album_id, user_photo_id) VALUES (?, 1, ?)", (pid, pid))
    conn.commit()
    conn.close()

    mgr = JobManager(tmp_path, methods_provider=_fake_methods)
    mgr.nas_manager.add_or_update_root(
        label="Mock Time Root",
        local_path=str(nas_dir),
        nas_prefix="/vol00/mock",
        root_id="time_root",
    )
    mgr.nas_manager.import_fnos_photo_db_file(raw_db)

    app = create_api_app(tmp_path, job_manager=mgr)
    with TestClient(app) as client:
        tl = client.get("/api/nas/timeline").json()
        assert tl["synced"] is True
        assert tl["total_photos"] == 4
        assert [y["year"] for y in tl["years"]] == ["2026", "2025", "2023"]
        assert [m["year_month"] for m in tl["months"]] == ["2026-09", "2025-04", "2023-07"]

        # Lazy pagination batch 1 + batch 2
        b1 = client.get("/api/nas/photos", params={"limit": 2, "offset": 0}).json()
        assert b1["total_photos"] == 4
        assert b1["has_more"] is True
        assert b1["next_offset"] == 2
        assert [p["name"] for p in b1["photos"]] == ["sep_a.jpg", "sep_b.jpg"]
        assert b1["photos"][0]["date_label"] == "2026年09月20日"

        b2 = client.get("/api/nas/photos", params={"limit": 2, "offset": b1["next_offset"]}).json()
        assert b2["has_more"] is False
        assert [p["name"] for p in b2["photos"]] == ["VirtualDesktop.Android-20250402-101112.jpg", "export_1.jpg"]
        assert [p["date_label"] for p in b2["photos"]] == ["2025年04月02日", "2023年07月17日"]

        # Filter by year only ('2025') and exact month ('2023-07')
        y25 = client.get("/api/nas/photos", params={"year_month": "2025"}).json()
        assert [p["name"] for p in y25["photos"]] == ["VirtualDesktop.Android-20250402-101112.jpg"]

        m23 = client.get("/api/nas/photos", params={"year_month": "2023-07"}).json()
        assert [p["name"] for p in m23["photos"]] == ["export_1.jpg"]


def _write_mini_ply(path: Path) -> None:
    import struct

    props = [
        "x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2", "opacity",
        "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3",
    ]
    header = [
        "ply",
        "format binary_little_endian 1.0",
        "element vertex 3",
        *(f"property float {p}" for p in props),
        "element intrinsic 9",
        "property float intrinsic",
        "element image_size 2",
        "property uint image_size",
        "element color_space 1",
        "property uchar color_space",
        "end_header\n",
    ]
    rows = [
        [-0.2, 0.0, 2.0, 1.0, -0.5, -0.5, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 2.5, -0.5, 1.0, -0.5, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0],
        [0.2, 0.1, 3.5, -0.5, -0.5, 1.0, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0],
    ]
    buf = bytearray("\n".join(header).encode("ascii"))
    fmt = "<" + "f" * len(props)
    for r in rows:
        buf.extend(struct.pack(fmt, *r))
    buf.extend(struct.pack("<9f", 120.0, 0.0, 64.0, 0.0, 120.0, 48.0, 0.0, 0.0, 1.0))
    buf.extend(struct.pack("<2I", 128, 96))
    buf.extend(struct.pack("<B", 1))
    path.write_bytes(bytes(buf))


@requires_render
def test_gallery_and_nondestructive_camera_script_export(tmp_path: Path) -> None:
    import hashlib

    src_img = tmp_path / "samples" / "mini_scene.jpg"
    _make_sample_image(src_img, (40, 180, 220))
    job_dir = tmp_path / "outputs" / "api_jobs" / "basejob01" / "outputs"
    job_dir.mkdir(parents=True)
    ply_path = job_dir / "mini_scene.ply"
    _write_mini_ply(ply_path)
    orig_sha = hashlib.sha256(ply_path.read_bytes()).hexdigest()

    mgr = JobManager(tmp_path, methods_provider=_fake_methods)
    src_rec = mgr.catalog.register_source_file(
        src_img, display_name="mini_scene.jpg", origin_type="upload"
    )
    mgr.catalog.upsert_generation(
        job_id="basejob01",
        requested_method="sharp-mac-m4",
        resolved_method="sharp-mac-m4",
        category="single-image",
        status="completed",
        output_dir_rel="outputs/api_jobs/basejob01",
        source_ids=[src_rec["source_id"]],
        outputs={"ply_url": "/files/outputs/api_jobs/basejob01/outputs/mini_scene.ply"},
    )

    app = create_api_app(tmp_path, job_manager=mgr)
    with TestClient(app) as client:
        gal = client.get("/api/gallery").json()
        assert gal["total"] == 1
        assert gal["items"][0]["job_id"] == "basejob01"
        ply_url = gal["items"][0]["ply_url"]

        exp_res = client.post(
            "/api/exports/camera-script",
            json={
                "ply_url_or_path": ply_url,
                "parent_job_id": "basejob01",
                "script": {
                    "duration_sec": 0.5,
                    "fps": 8,
                    "max_edge": 128,
                    "easing": "ease_in_out",
                    "output_format": "both",
                    "keyframes": [
                        {"t": 0.0, "yaw_deg": -5.0, "pitch_deg": 0.0, "dolly": 0.0, "zoom": 1.0},
                        {"t": 0.5, "yaw_deg": 5.0, "pitch_deg": 2.0, "dolly": 0.15, "zoom": 1.8},
                    ],
                },
            },
        )
        assert exp_res.status_code == 202
        exp_job_id = exp_res.json()["job"]["job_id"]
        finished = _wait_for_job(client, exp_job_id, timeout=30.0)
        assert finished["status"] == "completed"
        outs = finished["outputs"]
        assert outs["video_url"].endswith(".mp4")
        assert outs["gif_url"].endswith(".gif")
        assert outs["script_url"].endswith("_script.json")

        # Download & check non-empty MP4 and GIF, and verify source .ply is completely untouched
        mp4_resp = client.get(outs["video_url"])
        gif_resp = client.get(outs["gif_url"])
        assert mp4_resp.status_code == 200 and len(mp4_resp.content) > 500
        assert gif_resp.status_code == 200 and gif_resp.content.startswith(b"GIF8")
        assert hashlib.sha256(ply_path.read_bytes()).hexdigest() == orig_sha

        # Gallery item now links the derived MP4/GIF exports non-destructively
        gal_after = client.get("/api/gallery").json()
        assert len(gal_after["items"][0]["derived_exports"]) == 1
        assert gal_after["items"][0]["derived_exports"][0]["job_id"] == exp_job_id


def test_api_nas_pick_cross_method_mapping_and_history_lifecycle(tmp_path: Path) -> None:
    nas_dir = tmp_path / "nas_photos"
    img_path = nas_dir / "living_room.jpg"
    _make_sample_image(img_path, (30, 120, 220))

    def fake_runner(record, input_dir: Path, output_dir: Path) -> dict:
        in_file = input_dir / record.input_files[0]
        stem = in_file.stem
        ply = output_dir / f"{stem}.ply"
        strip = output_dir / f"{stem}_parallax_strip.png"
        ply.write_bytes(b"ply\nformat binary_little_endian 1.0\nend_header\n")
        _make_sample_image(strip, (10, 200, 120))
        rel_ply = ply.relative_to(tmp_path).as_posix()
        rel_strip = strip.relative_to(tmp_path).as_posix()
        return {
            "outputs": {"ply_url": f"/files/{rel_ply}", "strip_url": f"/files/{rel_strip}"},
            "metrics": {"inference_sec": 1.25, "platform": record.options["resolved_method"]},
        }

    mgr = JobManager(tmp_path, methods_provider=_fake_methods, custom_runner=fake_runner)
    app = create_api_app(tmp_path, job_manager=mgr)

    with TestClient(app) as client:
        # 1. Configure NAS SMB root via API
        cfg_res = client.post(
            "/api/nas/config",
            json={
                "action": "add",
                "root_id": "test_nas",
                "label": "测试相册",
                "local_path": str(nas_dir),
                "nas_prefix": "/vol00/test_nas",
            },
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["status"]["roots"][0]["reachable"] is True

        # 2. Browse folder & fetch thumbnail
        browse_res = client.get("/api/nas/browse", params={"root_id": "test_nas"})
        assert browse_res.status_code == 200
        photos = browse_res.json()["photos"]
        assert len(photos) == 1
        ref = photos[0]["ref"]

        thumb_res = client.get("/api/nas/thumbnail", params={"ref": ref})
        assert thumb_res.status_code == 200
        assert thumb_res.headers["content-type"].startswith("image/jpeg")

        # 3. Generate via method 1 (sharp-mac-m4) directly from NAS photo
        job1_res = client.post(
            "/api/jobs/from-source",
            json={"method": "sharp-mac-m4", "nas_refs": [ref], "notes": "客厅 Mac 测试"},
        )
        assert job1_res.status_code == 202
        job1_id = job1_res.json()["job"]["job_id"]
        job1 = _wait_for_job(client, job1_id)
        assert job1["status"] == "completed"
        source_id = job1["options"]["source_ids"][0]

        # 4. Re-run exact same source_id with method 2 (sharp-win-rocm)
        job2_res = client.post(
            "/api/jobs/from-source",
            json={"method": "sharp-win-rocm", "source_ids": [source_id], "notes": "客厅 Win 对比"},
        )
        assert job2_res.status_code == 202
        job2_id = job2_res.json()["job"]["job_id"]
        job2 = _wait_for_job(client, job2_id)
        assert job2["status"] == "completed"

        # 5. Verify Source -> Methods -> Artifacts mapping
        map_res = client.get("/api/catalog/sources", params={"origin_type": "nas_photos"})
        assert map_res.status_code == 200
        items = map_res.json()["items"]
        assert len(items) == 1
        src_item = items[0]
        assert src_item["source_id"] == source_id
        assert src_item["run_count"] == 2
        assert src_item["artifact_count"] == 4
        assert set(src_item["methods_used"]) == {"sharp-mac-m4", "sharp-win-rocm"}

        # 6. Verify History list, filter, PATCH pin/notes, and DELETE cleanup
        hist_res = client.get("/api/history", params={"source_id": source_id})
        assert hist_res.status_code == 200
        assert hist_res.json()["total"] == 2

        patch_res = client.patch(
            f"/api/history/{job1_id}",
            json={"pinned": True, "notes": "最优版本", "tags": ["showcase"]},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["item"]["pinned"] is True
        assert patch_res.json()["item"]["notes"] == "最优版本"

        del_res = client.delete(f"/api/history/{job2_id}")
        assert del_res.status_code == 200
        assert del_res.json()["deleted"] is True
        assert not (tmp_path / "outputs" / "api_jobs" / job2_id).exists()

        # Verify persistent CatalogStore survives reload from SQLite
        reopened = CatalogStore(tmp_path)
        after_hist = reopened.list_history(source_id=source_id)
        assert after_hist["total"] == 1
        assert after_hist["items"][0]["job_id"] == job1_id


def test_heic_thumbnail_and_materialization_uses_open_heif(tmp_path: Path, monkeypatch) -> None:
    nas_dir = tmp_path / "nas_heic"
    nas_dir.mkdir(parents=True)
    heic_file = nas_dir / "cat.HEIC"
    heic_file.write_bytes(b"fake-heic-bytes")

    class _FakeHeifFile:
        info = {"exif": b"Exif\x00\x00"}

        def to_pillow(self) -> Image.Image:
            return Image.new("RGB", (600, 400), (180, 90, 60))

    import pillow_heif

    called: list[str] = []

    def _fake_open_heif(path: str, convert_hdr_to_8bit: bool = True):
        called.append(f"{path}:{convert_hdr_to_8bit}")
        return _FakeHeifFile()

    monkeypatch.setattr(pillow_heif, "open_heif", _fake_open_heif)

    nas = NasPhotoManager(tmp_path)
    nas.add_or_update_root(
        label="HEIC Share",
        local_path=str(nas_dir),
        root_id="heic_share",
    )

    thumb = nas.get_or_create_thumbnail("smb:heic_share:cat.HEIC", max_edge=256)
    assert thumb.is_file()
    with Image.open(thumb) as im:
        assert max(im.size) <= 256

    mat_path, _ = nas.materialize_photo_for_job("smb:heic_share:cat.HEIC", tmp_path / "job_in")
    assert mat_path.name == "cat.jpg"
    assert mat_path.is_file()
    assert len(called) == 2

