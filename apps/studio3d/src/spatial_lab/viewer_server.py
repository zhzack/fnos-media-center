"""Local HTTP server for the offline WebGL2 3D Gaussian Splatting viewer."""

from __future__ import annotations

import functools
import json
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote


def list_ply_models(project_root: Path) -> list[dict[str, Any]]:
    """Discover generated .ply files under outputs/ and datasets/."""
    results: list[dict[str, Any]] = []
    for base_name in ("outputs", "datasets"):
        base_dir = project_root / base_name
        if not base_dir.is_dir():
            continue
        for ply_path in sorted(base_dir.rglob("*.ply")):
            rel = ply_path.relative_to(project_root).as_posix()
            results.append(
                {
                    "name": rel,
                    "url": f"/files/{rel}",
                    "size_mb": round(ply_path.stat().st_size / (1024 * 1024), 2),
                }
            )
    return results


class ViewerRequestHandler(SimpleHTTPRequestHandler):
    """Serve static viewer HTML and project .ply outputs safely."""

    def __init__(self, *args: Any, project_root: Path, **kwargs: Any) -> None:
        self.project_root = project_root.resolve()
        super().__init__(*args, directory=str(self.project_root / "viewer"), **kwargs)

    def do_GET(self) -> None:
        clean_path = unquote(self.path.split("?", 1)[0])
        if clean_path == "/api/models":
            models = list_ply_models(self.project_root)
            body = json.dumps({"models": models}, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if clean_path.startswith("/files/"):
            rel_str = clean_path[len("/files/") :].lstrip("/")
            target = (self.project_root / rel_str).resolve()
            if not target.is_file() or not target.is_relative_to(self.project_root):
                self.send_error(HTTPStatus.NOT_FOUND, "Model file not found")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(target.stat().st_size))
            self.end_headers()
            with target.open("rb") as fh:
                while chunk := fh.read(1024 * 1024):
                    self.wfile.write(chunk)
            return

        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def create_viewer_server(
    project_root: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Instantiate a ThreadingHTTPServer serving viewer/ and /files/."""
    handler = functools.partial(ViewerRequestHandler, project_root=project_root)
    return ThreadingHTTPServer((host, port), handler)


def serve_viewer(project_root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start the local WebGL2 viewer server until interrupted."""
    server = create_viewer_server(project_root, host=host, port=port)
    print(f"3DGS 本地交互查看器已启动: http://{host}:{port}/")
    print("按 Ctrl+C 退出。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
