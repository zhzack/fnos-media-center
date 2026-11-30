"""Tests for FastAPI 3D generation API, job queue, validation, and file serving."""

import json
import struct
import time
from pathlib import Path

from fastapi.testclient import TestClient

from spatial_lab.api_app import create_api_app
from spatial_lab.job_manager import JobManager, JobRecord, sanitize_filename
from spatial_lab.methods import MethodSpec


def _fake_methods(_root: Path, _refresh: bool) -> list[MethodSpec]:
    return [
        MethodSpec(
            id="sharp-auto",
            name="Auto",
            category="single_image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="Mock",
            estimated_time="1s",
            output_formats=[".ply"],
            description="Auto",
        ),
        MethodSpec(
            id="sharp-mac-m4",
            name="Mac M4",
            category="single_image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="Mac",
            estimated_time="1s",
            output_formats=[".ply"],
            description="Mac MPS",
        ),
        MethodSpec(
            id="ply-preview",
            name="PLY Preview",
            category="preview",
            input_kind="ply",
            min_files=1,
            max_files=1,
            available=True,
            platform_target="CPU",
            estimated_time="1s",
            output_formats=[".png"],
            description="Preview",
        ),
        MethodSpec(
            id="object-capture-mac",
            name="Object Capture",
            category="multi_view",
            input_kind="image",
            min_files=10,
            max_files=200,
            available=False,
            platform_target="Mac",
            estimated_time="3m",
            output_formats=[".usdz"],
            description="Photogrammetry",
            unavailable_reason="CLI not installed",
        ),
    ]


def _write_mini_ply(path: Path) -> None:
    props = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2", "opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"]
    header = [
        "ply",
        "format binary_little_endian 1.0",
        "element vertex 2",
        *(f"property float {p}" for p in props),
        "element intrinsic 9",
        "property float intrinsic",
        "element image_size 2",
        "property uint image_size",
        "element color_space 1",
        "property uchar color_space",
        "end_header\n",
    ]
    buf = bytearray("\n".join(header).encode("ascii"))
    fmt = "<" + "f" * len(props)
    buf.extend(struct.pack(fmt, 0.0, 0.0, 2.0, 0.5, 0.5, 0.5, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0))
    buf.extend(struct.pack(fmt, 0.2, 0.1, 2.5, -0.5, 0.5, 0.5, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0))
    buf.extend(struct.pack("<9f", 120.0, 0.0, 64.0, 0.0, 120.0, 48.0, 0.0, 0.0, 1.0))
    buf.extend(struct.pack("<2I", 128, 96))
    buf.extend(struct.pack("<B", 1))
    path.write_bytes(bytes(buf))


def test_sanitize_filename():
    assert sanitize_filename("../../evil/../photo name!.jpg") == "photo_name_.jpg"
    assert sanitize_filename("...") == "upload.bin"


def test_api_methods_and_validation(tmp_path: Path):
    (tmp_path / "viewer").mkdir()
    (tmp_path / "viewer" / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    manager = JobManager(tmp_path, methods_provider=_fake_methods)
    app = create_api_app(tmp_path, job_manager=manager)

    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        methods = client.get("/api/methods").json()["methods"]
        assert len(methods) == 4

        # Unknown method -> 404
        r = client.post(
            "/api/jobs",
            data={"method": "unknown-mode"},
            files=[("files", ("a.jpg", b"123", "image/jpeg"))],
        )
        assert r.status_code == 404

        # Unavailable method -> 409
        r = client.post(
            "/api/jobs",
            data={"method": "object-capture-mac"},
            files=[("files", ("a.jpg", b"123", "image/jpeg"))],
        )
        assert r.status_code == 409

        # Too many files for single-image method -> 400
        r = client.post(
            "/api/jobs",
            data={"method": "sharp-auto"},
            files=[
                ("files", ("a.jpg", b"123", "image/jpeg")),
                ("files", ("b.jpg", b"456", "image/jpeg")),
            ],
        )
        assert r.status_code == 400

        # Invalid extension -> 400
        r = client.post(
            "/api/jobs",
            data={"method": "sharp-auto"},
            files=[("files", ("script.exe", b"MZ", "application/octet-stream"))],
        )
        assert r.status_code == 400
    manager.shutdown()


def test_api_job_lifecycle_and_file_download(tmp_path: Path):
    (tmp_path / "viewer").mkdir()
    (tmp_path / "viewer" / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    def stub_runner(record: JobRecord, input_dir: Path, output_dir: Path) -> dict:
        stem = Path(record.input_files[0]).stem
        ply_path = output_dir / f"{stem}.ply"
        _write_mini_ply(ply_path)
        (output_dir / f"{stem}_center.png").write_bytes(b"png-bytes")
        return {
            "outputs": {
                "ply_url": f"/files/outputs/api_jobs/{record.job_id}/outputs/{stem}.ply",
                "center_url": f"/files/outputs/api_jobs/{record.job_id}/outputs/{stem}_center.png",
            },
            "metrics": {"inference_sec": 0.42},
        }

    manager = JobManager(tmp_path, methods_provider=_fake_methods, custom_runner=stub_runner)
    app = create_api_app(tmp_path, job_manager=manager)

    with TestClient(app) as client:
        resp = client.post(
            "/api/jobs",
            data={"method": "sharp-auto", "render_preview": "true"},
            files=[("files", ("../test photo.jpg", b"fake-jpeg-data", "image/jpeg"))],
        )
        assert resp.status_code == 202
        job = resp.json()["job"]
        job_id = job["job_id"]
        assert "/" not in job["input_files"][0]

        for _ in range(50):
            polled = client.get(f"/api/jobs/{job_id}").json()["job"]
            if polled["status"] == "completed":
                break
            time.sleep(0.05)

        assert polled["status"] == "completed"
        assert polled["metrics"]["inference_sec"] == 0.42

        ply_resp = client.get(polled["outputs"]["ply_url"])
        assert ply_resp.status_code == 200
        assert ply_resp.content.startswith(b"ply\n")

        models = client.get("/api/models").json()["models"]
        assert any(job_id in m["name"] for m in models)

        # Delete job and verify cleanup
        del_resp = client.delete(f"/api/jobs/{job_id}")
        assert del_resp.status_code == 200
        assert client.get(f"/api/jobs/{job_id}").status_code == 404
    manager.shutdown()


def test_job_manager_recovers_interrupted_jobs_on_restart(tmp_path: Path):
    job_dir = tmp_path / "outputs" / "api_jobs" / "aborted123"
    job_dir.mkdir(parents=True)
    (job_dir / "job.json").write_text(
        json.dumps(
            {
                "job_id": "aborted123",
                "method": "sharp-auto",
                "status": "running",
                "created_at": "2026-11-28T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )

    manager = JobManager(tmp_path, methods_provider=_fake_methods)
    rec = manager.get_job("aborted123")
    assert rec is not None
    assert rec.status == "failed"
    assert "重启" in (rec.error or "")
    manager.shutdown()
