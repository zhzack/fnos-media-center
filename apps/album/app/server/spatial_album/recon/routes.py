"""3D Compute Nodes & Remote Provisioning HTTP routes."""

from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Annotated, Any, Callable

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel


class BootstrapTokenReq(BaseModel):
    node_name: str = "GPU-Worker"
    platform: str = "auto"
    work_dir: str = "~/spatial-3d-lab"


class SshProvisionReq(BaseModel):
    name: str
    host: str
    ssh_port: int = 22
    username: str
    password: str
    platform: str = "linux-cuda"
    work_dir: str = "~/spatial-3d-lab"
    auto_install_deps: bool = False


class Run3dFromPhotoReq(BaseModel):
    photo_id: int
    title: str = ""


def register_recon_routes(
    app: FastAPI,
    *,
    node_mgr: Any,
    store: Any,
    build_worker_bundle_fn: Callable[[], bytes],
) -> None:
    """Register `/api/v1/nodes/*` routes."""

    @app.get("/api/v1/nodes")
    def list_nodes() -> dict[str, Any]:
        return {"nodes": node_mgr.list_nodes(), "jobs": node_mgr.list_jobs()}

    @app.post("/api/v1/nodes/bootstrap-token")
    def create_node_token(req: BootstrapTokenReq, request: Request) -> dict[str, Any]:
        tok = node_mgr.create_bootstrap_token(req.node_name, req.platform, req.work_dir)
        host_hdr = request.headers.get("host") or f"{request.url.hostname or '192.168.68.146'}:8810"
        scheme = request.url.scheme or "http"
        base_url = f"{scheme}://{host_hdr}"
        t = tok["token"]
        return {
            **tok,
            "base_url": base_url,
            "bash_cmd": f"curl -sSL '{base_url}/api/v1/nodes/bootstrap.sh?token={t}' | bash",
            "ps1_cmd": f"irm '{base_url}/api/v1/nodes/bootstrap.ps1?token={t}' | iex",
        }

    @app.get("/api/v1/nodes/bootstrap.sh")
    def get_bootstrap_sh(token: str, request: Request) -> PlainTextResponse:
        host_hdr = request.headers.get("host") or "192.168.68.146:8810"
        base_url = f"{request.url.scheme or 'http'}://{host_hdr}"
        return PlainTextResponse(node_mgr.render_bootstrap_sh(token, base_url), media_type="text/x-shellscript")

    @app.get("/api/v1/nodes/bootstrap.ps1")
    def get_bootstrap_ps1(token: str, request: Request) -> PlainTextResponse:
        host_hdr = request.headers.get("host") or "192.168.68.146:8810"
        base_url = f"{request.url.scheme or 'http'}://{host_hdr}"
        return PlainTextResponse(node_mgr.render_bootstrap_ps1(token, base_url), media_type="text/plain")

    @app.get("/api/v1/nodes/worker-bundle.tar.gz")
    def get_worker_bundle() -> Response:
        data = build_worker_bundle_fn()
        return Response(content=data, media_type="application/gzip")

    @app.post("/api/v1/nodes/register")
    async def register_node_callback(request: Request) -> dict[str, Any]:
        payload = await request.json()
        try:
            node = node_mgr.register_from_callback(payload)
            return {"ok": True, "node": node}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/v1/nodes/provision")
    def provision_node_ssh(req: SshProvisionReq) -> dict[str, Any]:
        try:
            return node_mgr.provision_via_ssh(
                name=req.name,
                host=req.host,
                ssh_port=req.ssh_port,
                username=req.username,
                password=req.password,
                platform=req.platform,
                work_dir=req.work_dir,
                auto_install_deps=req.auto_install_deps,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/nodes/{node_id}/probe")
    def probe_compute_node(node_id: str) -> dict[str, Any]:
        try:
            return {"node": node_mgr.probe_node(node_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/v1/nodes/{node_id}")
    def remove_compute_node(node_id: str) -> dict[str, Any]:
        if not node_mgr.delete_node(node_id):
            raise HTTPException(status_code=404, detail="节点不存在")
        return {"deleted": True}

    @app.post("/api/v1/nodes/{node_id}/run-3d-photo")
    def run_3d_from_photo(node_id: str, req: Run3dFromPhotoReq) -> dict[str, Any]:
        rec = store.get_photo(req.photo_id)
        if not rec or rec["trashed"]:
            raise HTTPException(status_code=404, detail="照片不存在")
        src = Path(rec["file_path"])
        if not src.is_file():
            raise HTTPException(status_code=404, detail="源文件不存在")
        job = node_mgr.submit_remote_3d_job(
            node_id=node_id,
            input_path=src,
            title=req.title or Path(rec["file_name"]).stem,
            source_photo_id=req.photo_id,
            store=store,
        )
        return {"job": job}

    @app.post("/api/v1/nodes/{node_id}/run-3d-upload")
    async def run_3d_from_upload(
        node_id: str,
        file: Annotated[UploadFile, File()],
        title: Annotated[str, Form()] = "",
    ) -> dict[str, Any]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="fnos3d_up_"))
        safe_name = Path(file.filename or "input.jpg").name
        dst = tmp_dir / safe_name
        dst.write_bytes(await file.read())
        job = node_mgr.submit_remote_3d_job(
            node_id=node_id,
            input_path=dst,
            title=title or dst.stem,
            source_photo_id=None,
            store=store,
        )
        return {"job": job}
