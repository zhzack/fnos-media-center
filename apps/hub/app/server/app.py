#!/usr/bin/env python3
"""Feiniu NAS unified control hub backend: system ops, Clash/Mihomo manager, and reverse proxy."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse
import urllib.error
import urllib.request

APP_ROOT = Path(os.environ.get("TRIM_APPDEST", Path(__file__).resolve().parent.parent))
DATA_DIR = Path(os.environ.get("FNOS_HUB_DATA_DIR", os.environ.get("TRIM_PKGVAR", "/vol1/@appdata/fnos_hub")))
STATIC_DIR = Path(__file__).resolve().parent / "static"
BOOKMARKS_FILE = DATA_DIR / "bookmarks.json"
MIHOMO_CONFIG = Path(os.environ.get("MIHOMO_CONFIG", "/home/b1ue/mihomo/config.yaml"))
HOST = os.environ.get("FNOS_HUB_HOST", "0.0.0.0")
PORT = int(os.environ.get("FNOS_HUB_PORT", "8899"))

SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.@-]+$")
NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

PROTECTED_SYSTEMD = {
    "sshd.service",
    "docker.service",
    "trim_main.service",
    "trim_app_center.service",
    "trim_nginx.service",
    "network_service.service",
}
PROTECTED_APPS = {"fnos_hub"}

PROXY_TARGETS: dict[str, tuple[str, int]] = {
    "album": ("127.0.0.1", 8810),
    "3d": ("127.0.0.1", 8765),
}

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "content-encoding",
}

CUSTOM_SERVICE_META: dict[str, dict[str, Any]] = {
    "fnos-media-hub.service": {
        "title": "Media Hub（已并入 8810 /api/v1/acquire）", "desc": "原 8090 服务已并入空间相册 8810 进程内运行，验收后可停止",
        "port": 8810, "path": "/", "tab": "album",
    },
    "spatial-3d-lab.service": {
        "title": "Spatial 3D Lab 工作台", "desc": "单图 3D 视角与三维重建 Studio（联动空间相册与 Mac mini）",
        "port": 8765, "path": "/", "tab": "3d",
    },
    "pc-controller-mqtt.service": {"title": "PC 控制器 MQTT 桥接", "desc": "NAS MQTT 与 ESP32-S3 台式机免驱硬件控制桥接守护进程", "port": None, "path": ""},
    "mosquitto.service": {"title": "Mosquitto MQTT 中枢", "desc": "局域网智能家居与 IoT 设备核心 MQTT Broker", "port": 1883, "path": ""},
    "mihomo-forward.service": {"title": "Mihomo 旁路由转发规则", "desc": "Meta 虚拟网卡 iptables FORWARD 放行守护", "port": None, "path": "", "tab": "clash"},
}

KNOWN_APP_LINKS: dict[str, dict[str, Any]] = {
    "spatial_album": {"port": 8810, "path": "/", "tab": "album", "desc": "飞牛独立相册、视频管理与 3D 产物浏览中心"},
    "alist3": {"port": 5244, "path": "/", "desc": "AList 多网盘聚合挂载"},
    "Docker-Copilot": {"port": 12712, "path": "/", "desc": "Docker 镜像更新与容器面板"},
    "xunlei": {"port": 21603, "path": "/", "desc": "迅雷远程下载服务"},
    "docker-chromium": {"port": 3000, "path": "/", "desc": "容器化 Chrome 远程浏览器"},
    "trim.media": {"port": 8005, "path": "/", "desc": "飞牛影视媒体库"},
    "homeassistant": {"port": 8123, "path": "/", "desc": "Home Assistant 智能家居中枢"},
    "mihomo": {"port": 9090, "path": "/ui", "tab": "clash", "desc": "Mihomo / Clash 旁路由代理核心"},
    "chromium": {"port": 3000, "path": "/", "desc": "Chromium 远程桌面浏览器"},
}

DEFAULT_BOOKMARKS = [
    {"id": "fnos-admin", "title": "飞牛 fnOS 桌面", "port": 5666, "path": "/", "desc": "官方 NAS 管理控制台"},
    {"id": "aria2-rpc", "title": "Aria2 RPC (6800)", "port": 6800, "path": "/jsonrpc", "desc": "Media Hub 后台高速下载引擎"},
]


def run_cmd(cmd: list[str], timeout: int = 8) -> tuple[int, str, str]:
    """Run subprocess without shell and return (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def read_mihomo_settings() -> dict[str, Any]:
    """Parse external-controller port, secret, and mixed-port from Mihomo config.yaml."""
    cfg = {"host": "127.0.0.1", "port": 9090, "secret": os.environ.get("MIHOMO_SECRET", ""), "mixed_port": 7897, "tun": False}
    if not MIHOMO_CONFIG.is_file():
        return cfg
    try:
        text = MIHOMO_CONFIG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return cfg

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("external-controller:"):
            val = stripped.split(":", 1)[1].strip().strip("'\"")
            if ":" in val:
                port_s = val.rsplit(":", 1)[1]
                if port_s.isdigit():
                    cfg["port"] = int(port_s)
        elif stripped.startswith("secret:"):
            cfg["secret"] = stripped.split(":", 1)[1].strip().strip("'\"")
        elif stripped.startswith("mixed-port:"):
            val = stripped.split(":", 1)[1].strip()
            if val.isdigit():
                cfg["mixed_port"] = int(val)
        elif stripped == "tun:":
            cfg["tun"] = True
    return cfg


def clash_api(path: str, method: str = "GET", payload: Any = None, timeout: int = 6) -> tuple[bool, Any]:
    """Call local Clash/Mihomo external-controller REST API."""
    cfg = read_mihomo_settings()
    url = f"http://{cfg['host']}:{cfg['port']}{path}"
    headers = {"Content-Type": "application/json"}
    if cfg["secret"]:
        headers["Authorization"] = f"Bearer {cfg['secret']}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw:
                return True, {}
            return True, json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return False, f"HTTP {exc.code}: {err_body}"
    except Exception as exc:
        return False, str(exc)


def collect_clash_summary() -> dict[str, Any]:
    """Aggregate Clash configs, groups/nodes, memory, traffic, and active connections."""
    cfg_local = read_mihomo_settings()
    ok_cfg, configs = clash_api("/configs")
    if not ok_cfg:
        return {"online": False, "error": configs, "local": cfg_local}

    ok_prx, proxies_data = clash_api("/proxies")
    ok_conn, conn_data = clash_api("/connections")
    ok_rules, rules_data = clash_api("/rules")

    all_proxies = proxies_data.get("proxies", {}) if ok_prx and isinstance(proxies_data, dict) else {}
    groups: list[dict[str, Any]] = []
    for name, info in all_proxies.items():
        if info.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance"):
            nodes = []
            for n_name in info.get("all", []):
                n_info = all_proxies.get(n_name, {})
                hist = n_info.get("history") or []
                delay = hist[-1].get("delay") if hist else None
                nodes.append({
                    "name": n_name,
                    "type": n_info.get("type", ""),
                    "delay": delay,
                })
            groups.append({
                "name": name,
                "type": info.get("type"),
                "now": info.get("now", ""),
                "nodes": nodes,
            })

    conns = conn_data.get("connections") or [] if ok_conn and isinstance(conn_data, dict) else []
    mem_bytes = conn_data.get("memory", 0) if ok_conn and isinstance(conn_data, dict) else 0
    return {
        "online": True,
        "local": cfg_local,
        "mode": configs.get("mode", "rule"),
        "allow_lan": configs.get("allow-lan", True),
        "mixed_port": configs.get("mixed-port") or cfg_local["mixed_port"],
        "tun_enable": (configs.get("tun") or {}).get("enable", cfg_local["tun"]),
        "memory_mb": round(mem_bytes / (1024 * 1024), 1),
        "rules_count": len(rules_data.get("rules", [])) if ok_rules and isinstance(rules_data, dict) else 0,
        "upload_total": conn_data.get("uploadTotal", 0) if ok_conn and isinstance(conn_data, dict) else 0,
        "download_total": conn_data.get("downloadTotal", 0) if ok_conn and isinstance(conn_data, dict) else 0,
        "connections_count": len(conns),
        "connections": conns[:80],
        "groups": groups,
    }


def collect_system_metrics() -> dict[str, Any]:
    """Read host load, uptime, memory, and disk usage."""
    load1, load5, load15 = os.getloadavg()
    uptime_sec = 0
    try:
        uptime_sec = int(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]))
    except (OSError, ValueError):
        pass

    meminfo: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                val = parts[1].strip().split()[0]
                if val.isdigit():
                    meminfo[parts[0]] = int(val)
    except OSError:
        pass
    mem_total_mb = round(meminfo.get("MemTotal", 0) / 1024)
    mem_avail_mb = round(meminfo.get("MemAvailable", 0) / 1024)
    mem_used_mb = max(0, mem_total_mb - mem_avail_mb)

    disks = []
    for label, mount in [("系统盘 /", "/"), ("主存储 /vol1", "/vol1")]:
        if Path(mount).exists():
            du = shutil.disk_usage(mount)
            disks.append({
                "label": label,
                "mount": mount,
                "total_gb": round(du.total / (1024**3), 1),
                "used_gb": round(du.used / (1024**3), 1),
                "free_gb": round(du.free / (1024**3), 1),
                "percent": round((du.used / du.total) * 100, 1) if du.total else 0,
            })

    return {
        "hostname": os.uname().nodename,
        "kernel": os.uname().release,
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "uptime_hours": round(uptime_sec / 3600, 1),
        "mem_total_mb": mem_total_mb,
        "mem_used_mb": mem_used_mb,
        "mem_percent": round((mem_used_mb / mem_total_mb) * 100, 1) if mem_total_mb else 0,
        "disks": disks,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def discover_custom_services() -> list[dict[str, Any]]:
    """Collect custom and key infrastructure systemd services."""
    unit_names = list(CUSTOM_SERVICE_META.keys())
    systemd_dir = Path("/etc/systemd/system")
    if systemd_dir.exists():
        for f in sorted(systemd_dir.glob("*.service")):
            if f.name not in CUSTOM_SERVICE_META and f.name.startswith(("fnos-", "spatial-", "pc-", "ha-", "esp-")):
                unit_names.append(f.name)

    services: list[dict[str, Any]] = []
    for unit in unit_names:
        rc, state, _ = run_cmd(["systemctl", "is-active", unit])
        rc_en, enabled, _ = run_cmd(["systemctl", "is-enabled", unit])
        meta = CUSTOM_SERVICE_META.get(unit, {})
        services.append({
            "unit": unit,
            "title": meta.get("title", unit.removesuffix(".service")),
            "desc": meta.get("desc", "自定义 systemd 服务"),
            "state": state if state else ("active" if rc == 0 else "inactive"),
            "enabled": enabled if rc_en == 0 else (enabled or "unknown"),
            "port": meta.get("port"),
            "path": meta.get("path", ""),
            "tab": meta.get("tab", ""),
            "protected": unit in PROTECTED_SYSTEMD,
        })

    rc_aria, aria_pid, _ = run_cmd(["pgrep", "-f", "aria2c.*6800"])
    services.append({
        "unit": "aria2c",
        "title": "Aria2 RPC 下载引擎",
        "desc": "Media Hub 磁力/BT 下载后台进程 (6800)",
        "state": "active" if rc_aria == 0 and aria_pid else "inactive",
        "enabled": "daemon",
        "port": 6800,
        "path": "",
        "tab": "album",
        "protected": True,
    })
    return services


def collect_docker() -> list[dict[str, Any]]:
    """Collect Docker container states."""
    rc, out, _ = run_cmd(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}\t{{.Ports}}"])
    if rc != 0 or not out:
        return []
    containers: list[dict[str, Any]] = []
    for line in out.splitlines():
        cols = (line.split("\t") + ["", "", "", "", ""])[:5]
        name, image, state, status_text, ports = cols
        link = KNOWN_APP_LINKS.get(name, {})
        containers.append({
            "name": name,
            "image": image,
            "state": state,
            "status": status_text,
            "ports": ports,
            "web_port": link.get("port"),
            "web_path": link.get("path", "/"),
            "tab": link.get("tab", ""),
            "desc": link.get("desc", ""),
        })
    return containers


def collect_appcenter() -> list[dict[str, Any]]:
    """Parse `appcenter-cli list` output table cleanly."""
    rc, out, _ = run_cmd(["appcenter-cli", "list"])
    if rc != 0 or not out:
        return []
    apps: list[dict[str, Any]] = []
    for line in out.splitlines():
        stripped = line.strip()
        if not stripped.startswith("│") or "APP NAME" in stripped:
            continue
        cells = [c.strip() for c in stripped.strip("│").split("│")]
        if len(cells) < 4:
            continue
        app_name, display_name, version, status = cells[0], cells[1], cells[2], cells[3]
        link = KNOWN_APP_LINKS.get(app_name, {})
        apps.append({
            "name": app_name,
            "display_name": display_name,
            "version": version,
            "status": status,
            "web_port": link.get("port") or (8899 if app_name == "fnos_hub" else None),
            "web_path": link.get("path", "/"),
            "tab": link.get("tab", ""),
            "desc": link.get("desc", ""),
            "protected": app_name in PROTECTED_APPS,
        })
    return apps


def collect_ports() -> list[dict[str, Any]]:
    """Collect active TCP listening ports and process names."""
    rc, out, _ = run_cmd(["ss", "-tlnp"])
    if rc != 0 or not out:
        return []
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        local = parts[3]
        if ":" not in local:
            continue
        addr, port_str = local.rsplit(":", 1)
        if not port_str.isdigit():
            continue
        proc_match = re.search(r'users:\(\("([^"]+)",pid=(\d+)', line)
        proc = proc_match.group(1) if proc_match else "-"
        pid = proc_match.group(2) if proc_match else "-"
        key = (port_str, proc)
        if key not in seen:
            seen[key] = {"port": int(port_str), "addr": addr, "process": proc, "pid": pid}
    return sorted(seen.values(), key=lambda x: x["port"])


def collect_esp_env() -> dict[str, Any]:
    """Inspect ESP-IDF remote compiler workspace and ccache stats."""
    projects_dir = Path("/vol1/esp/projects")
    projects = []
    if projects_dir.exists():
        for d in sorted(projects_dir.iterdir(), key=lambda p: p.name.lower()):
            if not d.is_dir():
                continue
            rc_du, du_out, _ = run_cmd(["du", "-sh", str(d)], timeout=4)
            size = du_out.split()[0] if rc_du == 0 and du_out else "?"
            mtime = datetime.fromtimestamp(d.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            projects.append({"name": d.name, "size": size, "updated": mtime})

    ccache_summary = ""
    rc_cc, cc_out, _ = run_cmd(["bash", "-lc", "CCACHE_DIR=/vol1/esp/.ccache ccache -s 2>/dev/null || ccache -s 2>/dev/null"])
    if rc_cc == 0 and cc_out:
        ccache_summary = "\n".join(cc_out.splitlines()[:10])
    return {
        "idf_ready": Path("/vol1/esp/esp-idf-v5.4.1").exists(),
        "projects": projects,
        "ccache": ccache_summary,
    }


def load_bookmarks() -> list[dict[str, Any]]:
    """Load custom shortcut bookmarks from persistent app data."""
    if not BOOKMARKS_FILE.exists():
        return list(DEFAULT_BOOKMARKS)
    try:
        data = json.loads(BOOKMARKS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else list(DEFAULT_BOOKMARKS)
    except (OSError, json.JSONDecodeError):
        return list(DEFAULT_BOOKMARKS)


def save_bookmarks(items: list[dict[str, Any]]) -> None:
    """Persist custom shortcut bookmarks."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOOKMARKS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fetch_logs(kind: str, target: str, lines: int) -> tuple[bool, str]:
    """Fetch recent log lines for systemd, docker, or appcenter services."""
    if not SAFE_NAME_RE.match(target):
        return False, "非法目标名称"
    lines = max(20, min(lines, 500))
    if kind == "systemd":
        rc, out, err = run_cmd(["journalctl", "-u", target, "-n", str(lines), "--no-pager"], timeout=8)
        return rc == 0, out or err or "暂无日志"
    if kind == "docker":
        rc, out, err = run_cmd(["docker", "logs", "--tail", str(lines), target], timeout=8)
        combined = "\n".join(x for x in (out, err) if x)
        return rc == 0, combined or "暂无日志"
    if kind == "app":
        log_file = Path(f"/vol1/@appdata/{target}/info.log")
        if log_file.exists():
            rc, out, err = run_cmd(["tail", "-n", str(lines), str(log_file)], timeout=5)
            return rc == 0, out or err or "日志文件为空"
        return False, f"未找到日志文件: {log_file}"
    return False, "未知日志类型"


def perform_action(kind: str, target: str, action: str) -> tuple[bool, str]:
    """Execute start/stop/restart safely for allowed services, containers, or apps."""
    if not SAFE_NAME_RE.match(target):
        return False, "非法目标名称"
    if action not in ("start", "stop", "restart"):
        return False, "不支持的操作"

    if kind == "systemd":
        if target in PROTECTED_SYSTEMD or target == "aria2c":
            return False, f"{target} 受保护，禁止通过面板启停"
        rc, out, err = run_cmd(["systemctl", action, target], timeout=15)
        return rc == 0, out or err or f"{target} {action} 完成"

    if kind == "docker":
        rc, out, err = run_cmd(["docker", action, target], timeout=25)
        return rc == 0, out or err or f"容器 {target} {action} 完成"

    if kind == "app":
        if target in PROTECTED_APPS:
            return False, f"{target} 为当前控制台自身，请在飞牛应用中心操作"
        if action == "restart":
            run_cmd(["appcenter-cli", "stop", target], timeout=20)
            rc, out, err = run_cmd(["appcenter-cli", "start", target], timeout=25)
        else:
            rc, out, err = run_cmd(["appcenter-cli", action, target], timeout=25)
        return rc == 0, out or err or f"应用 {target} {action} 完成"

    return False, "未知目标类型"


def build_proxy_shim(prefix: str) -> str:
    """Inject lightweight client-side URL rewriter so root-relative API calls work under /p/<app>/."""
    return (
        "<script>(function(){"
        f"const P='{prefix}';"
        "function rw(u){if(typeof u==='string'&&u.startsWith('/')&&!u.startsWith('//')&&!u.startsWith('/p/')){return P+u;}return u;}"
        "const _f=window.fetch;window.fetch=function(i,n){if(typeof i==='string'){i=rw(i);}else if(i&&i.url){try{const u=new URL(i.url);if(u.origin===location.origin){i=new Request(rw(u.pathname+u.search),i);}}catch(e){}}return _f.call(this,i,n);};"
        "const _xo=XMLHttpRequest.prototype.open;XMLHttpRequest.prototype.open=function(m,u){const a=Array.prototype.slice.call(arguments);a[1]=rw(u);return _xo.apply(this,a);};"
        "if(window.EventSource){const _ES=window.EventSource;window.EventSource=function(u,o){return new _ES(rw(u),o);};}"
        "})();</script>"
    )


class HubHandler(BaseHTTPRequestHandler):
    """HTTP request handler for Hub UI, Clash API, and reverse proxy to integrated NAS services."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_body_bytes(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length) if length > 0 else b""

    def read_json_body(self) -> dict[str, Any]:
        raw = self.read_body_bytes().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}

    def _detect_proxy_target(self, raw_path: str) -> tuple[str, str] | None:
        """Match /p/<target>/... directly or infer from Referer for root-relative subresource requests."""
        if raw_path.startswith("/p/media/api/"):
            return "album", "/api/v1/acquire/" + raw_path[len("/p/media/api/"):]
        for key in PROXY_TARGETS:
            prefix = f"/p/{key}"
            if raw_path == prefix:
                return key, "/"
            if raw_path.startswith(prefix + "/"):
                return key, raw_path[len(prefix):] or "/"

        # Do not hijack fnos_hub's own API endpoints
        hub_own = ("/api/overview", "/api/logs", "/api/action", "/api/bookmarks", "/api/clash/")
        if any(raw_path.startswith(p) for p in hub_own) or raw_path in ("/", "/index.html"):
            return None

        ref = self.headers.get("Referer", "")
        if ref:
            ref_path = urlparse(ref).path
            for key in PROXY_TARGETS:
                if ref_path.startswith(f"/p/{key}/") or ref_path == f"/p/{key}":
                    return key, raw_path
        return None

    def _proxy_request(self, target_key: str, backend_path: str) -> None:
        host, port = PROXY_TARGETS[target_key]
        prefix = f"/p/{target_key}"
        req_body = self.read_body_bytes()

        fwd_headers: dict[str, str] = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in HOP_BY_HOP_HEADERS or kl in ("host", "accept-encoding"):
                continue
            fwd_headers[k] = v
        fwd_headers["Host"] = f"{host}:{port}"
        if req_body:
            fwd_headers["Content-Length"] = str(len(req_body))

        conn = http.client.HTTPConnection(host, port, timeout=300)
        try:
            conn.request(self.command, backend_path, body=req_body if req_body else None, headers=fwd_headers)
            resp = conn.getresponse()
            ctype = resp.getheader("Content-Type", "")

            if "text/html" in ctype.lower() and self.command == "GET":
                raw_html = resp.read().decode("utf-8", errors="replace")
                shim = build_proxy_shim(prefix)
                if "<head>" in raw_html:
                    raw_html = raw_html.replace("<head>", f"<head>{shim}", 1)
                elif "<HEAD>" in raw_html:
                    raw_html = raw_html.replace("<HEAD>", f"<HEAD>{shim}", 1)
                else:
                    raw_html = shim + raw_html
                raw_html = raw_html.replace('src="/assets/', f'src="{prefix}/assets/').replace('href="/assets/', f'href="{prefix}/assets/')
                body_bytes = raw_html.encode("utf-8")
                self.send_response(resp.status)
                for hk, hv in resp.getheaders():
                    if hk.lower() not in HOP_BY_HOP_HEADERS and hk.lower() != "content-type":
                        self.send_header(hk, hv)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body_bytes)))
                self.end_headers()
                self.wfile.write(body_bytes)
                return

            self.send_response(resp.status)
            clen = resp.getheader("Content-Length")
            for hk, hv in resp.getheaders():
                if hk.lower() not in HOP_BY_HOP_HEADERS:
                    self.send_header(hk, hv)
            if clen is not None:
                self.send_header("Content-Length", clen)
            else:
                self.send_header("Connection", "close")
            self.end_headers()

            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except Exception as exc:
            self.send_json({"ok": False, "error": f"上游服务 {target_key} ({host}:{port}) 不可达: {exc}"}, HTTPStatus.BAD_GATEWAY)
        finally:
            conn.close()

    def _dispatch(self) -> None:
        parsed = urlparse(self.path)
        if self.path in ("/p/media", "/p/media/", "/p/album", "/p/3d"):
            status, loc = (
                (HTTPStatus.FOUND, "/p/album/")
                if self.path.startswith("/p/media")
                else (HTTPStatus.MOVED_PERMANENTLY, self.path + "/")
            )
            self.send_response(status)
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        proxy_match = self._detect_proxy_target(self.path)
        if proxy_match:
            self._proxy_request(*proxy_match)
            return

        if self.command == "GET":
            self._handle_get(parsed)
        elif self.command == "POST":
            self._handle_post(parsed)
        else:
            self.send_json({"ok": False, "error": "Method not allowed"}, HTTPStatus.METHOD_NOT_ALLOWED)

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def do_PUT(self) -> None:
        self._dispatch()

    def do_DELETE(self) -> None:
        self._dispatch()

    def do_OPTIONS(self) -> None:
        self._dispatch()

    def _handle_get(self, parsed: Any) -> None:
        if parsed.path in ("/", "/index.html"):
            html = (STATIC_DIR / "index.html").read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if parsed.path == "/api/overview":
            self.send_json({
                "system": collect_system_metrics(),
                "services": discover_custom_services(),
                "docker": collect_docker(),
                "apps": collect_appcenter(),
                "ports": collect_ports(),
                "esp": collect_esp_env(),
                "bookmarks": load_bookmarks(),
                "clash": collect_clash_summary(),
            })
            return

        if parsed.path == "/api/clash/summary":
            self.send_json(collect_clash_summary())
            return

        if parsed.path == "/api/logs":
            qs = parse_qs(parsed.query)
            kind = qs.get("kind", [""])[0]
            target = qs.get("target", [""])[0]
            lines = int(qs.get("lines", ["120"])[0])
            ok, text = fetch_logs(kind, target, lines)
            self.send_json({"ok": ok, "logs": text}, HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/bookmarks":
            self.send_json({"ok": True, "bookmarks": load_bookmarks()})
            return

        self.send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)

    def _handle_post(self, parsed: Any) -> None:
        try:
            body = self.read_json_body()
        except json.JSONDecodeError:
            self.send_json({"ok": False, "error": "Invalid JSON"}, HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/action":
            ok, msg = perform_action(
                str(body.get("kind", "")),
                str(body.get("target", "")),
                str(body.get("action", "")),
            )
            self.send_json({"ok": ok, "message": msg}, HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/clash/mode":
            mode = str(body.get("mode", "rule"))
            if mode not in ("rule", "global", "direct"):
                self.send_json({"ok": False, "error": "无效的代理模式"}, HTTPStatus.BAD_REQUEST)
                return
            ok, res = clash_api("/configs", method="PATCH", payload={"mode": mode})
            self.send_json({"ok": ok, "result": res}, HTTPStatus.OK if ok else HTTPStatus.BAD_GATEWAY)
            return

        if parsed.path == "/api/clash/select":
            group = str(body.get("group", ""))
            node = str(body.get("node", ""))
            if not group or not node:
                self.send_json({"ok": False, "error": "缺少 group 或 node"}, HTTPStatus.BAD_REQUEST)
                return
            ok, res = clash_api(f"/proxies/{quote(group, safe='')}", method="PUT", payload={"name": node})
            self.send_json({"ok": ok, "result": res}, HTTPStatus.OK if ok else HTTPStatus.BAD_GATEWAY)
            return

        if parsed.path == "/api/clash/delay":
            nodes = body.get("nodes") or ([] if not body.get("node") else [body["node"]])
            test_url = str(body.get("url") or "http://www.gstatic.com/generate_204")
            timeout_ms = int(body.get("timeout") or 4000)

            def probe(n: str) -> tuple[str, int | None]:
                qs = urlencode({"timeout": timeout_ms, "url": test_url})
                ok, res = clash_api(f"/proxies/{quote(str(n), safe='')}/delay?{qs}", timeout=6)
                if ok and isinstance(res, dict) and isinstance(res.get("delay"), int):
                    return str(n), int(res["delay"])
                return str(n), None

            results: dict[str, int | None] = {}
            with ThreadPoolExecutor(max_workers=10) as pool:
                for n, d in pool.map(probe, nodes[:60]):
                    results[n] = d
            self.send_json({"ok": True, "delays": results})
            return

        if parsed.path == "/api/clash/connections/close":
            cid = str(body.get("id", "")).strip()
            path = f"/connections/{quote(cid, safe='')}" if cid else "/connections"
            ok, res = clash_api(path, method="DELETE")
            self.send_json({"ok": ok, "result": res}, HTTPStatus.OK if ok else HTTPStatus.BAD_GATEWAY)
            return

        if parsed.path == "/api/clash/reload":
            ok, res = clash_api("/configs?force=true", method="PUT", payload={})
            self.send_json({"ok": ok, "result": res}, HTTPStatus.OK if ok else HTTPStatus.BAD_GATEWAY)
            return

        if parsed.path == "/api/bookmarks":
            op = body.get("op", "add")
            items = load_bookmarks()
            if op == "delete":
                bid = str(body.get("id", ""))
                items = [x for x in items if x.get("id") != bid]
            else:
                title = str(body.get("title", "")).strip()
                port = body.get("port")
                path = str(body.get("path", "/")).strip() or "/"
                desc = str(body.get("desc", "")).strip()
                if not title or not str(port).isdigit():
                    self.send_json({"ok": False, "error": "标题和端口不能为空"}, HTTPStatus.BAD_REQUEST)
                    return
                items.append({
                    "id": f"bm-{int(datetime.now().timestamp())}",
                    "title": title,
                    "port": int(port),
                    "path": path if path.startswith("/") else "/" + path,
                    "desc": desc,
                })
            save_bookmarks(items)
            self.send_json({"ok": True, "bookmarks": items})
            return

        self.send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), HubHandler)
    print(f"Feiniu Hub listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
