"""Multi-device 3D compute node manager: bootstrap scripts, active SSH provisioning, and job runner."""

from __future__ import annotations

from datetime import datetime, timezone
import base64
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import uuid
from typing import Any

SSH_DIR = Path("/root/.ssh")
SSH_PRIV_KEY = SSH_DIR / "id_ed25519"
SSH_PUB_KEY = SSH_DIR / "id_ed25519.pub"
LAB_ROOT = Path(os.environ.get("SPATIAL_LAB_ROOT", "/vol1/@appdata/spatial-3d-lab"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_nas_ssh_key() -> str:
    """Return NAS root SSH public key, generating an ed25519 keypair if absent."""
    SSH_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(SSH_DIR, 0o700)
    if not SSH_PUB_KEY.is_file():
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "fnos-nas-media-center", "-f", str(SSH_PRIV_KEY)],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    return SSH_PUB_KEY.read_text(encoding="utf-8").strip()


def build_worker_bundle_bytes() -> bytes:
    """Create a tar.gz bundle containing Spatial 3D Lab platform runner scripts."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        if LAB_ROOT.is_dir():
            for sub in ("platforms", "src"):
                p = LAB_ROOT / sub
                if p.is_dir():
                    tar.add(p, arcname=sub, filter=lambda ti: None if "__pycache__" in ti.name else ti)
            req = LAB_ROOT / "requirements.txt"
            if req.is_file():
                tar.add(req, arcname="requirements.txt")
    return buf.getvalue()


class NodeManager:
    """Manage remote 3D compute nodes, bootstrap tokens, SSH setup, and remote 3D jobs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS compute_nodes (
                    node_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    host TEXT NOT NULL,
                    ssh_port INTEGER NOT NULL DEFAULT 22,
                    username TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'linux-cuda',
                    work_dir TEXT NOT NULL DEFAULT '~/spatial-3d-lab',
                    status TEXT NOT NULL DEFAULT 'pending',
                    capabilities_json TEXT NOT NULL DEFAULT '{}',
                    last_seen_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS node_tokens (
                    token TEXT PRIMARY KEY,
                    node_name TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'auto',
                    work_dir TEXT NOT NULL DEFAULT '~/spatial-3d-lab',
                    created_at TEXT NOT NULL,
                    used_at TEXT NOT NULL DEFAULT ''
                );
                """
            )
            cnt = conn.execute("SELECT COUNT(*) FROM compute_nodes").fetchone()[0]
            if cnt == 0 and (SSH_DIR / "config").is_file():
                cfg_txt = (SSH_DIR / "config").read_text(encoding="utf-8", errors="replace")
                if "192.168.68.97" in cfg_txt:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO compute_nodes (
                            node_id, name, host, ssh_port, username, platform, work_dir, status, capabilities_json, last_seen_at, created_at
                        ) VALUES (?, ?, ?, 22, ?, ?, ?, 'configured', '{}', '', ?)
                        """,
                        ("node_mac_m4", "Mac mini M4", "192.168.68.97", "greyblue", "macos-m4", "~/spatial-3d-lab", _utc_now()),
                    )

    def list_nodes(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM compute_nodes ORDER BY created_at ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["capabilities"] = json.loads(d.pop("capabilities_json") or "{}")
            except Exception:
                d["capabilities"] = {}
            out.append(d)
        return out

    def get_node(self, node_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM compute_nodes WHERE node_id = ?", (node_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        try:
            d["capabilities"] = json.loads(d.pop("capabilities_json") or "{}")
        except Exception:
            d["capabilities"] = {}
        return d

    def delete_node(self, node_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM compute_nodes WHERE node_id = ?", (node_id,))
            return cur.rowcount > 0

    def upsert_node(
        self,
        *,
        name: str,
        host: str,
        ssh_port: int,
        username: str,
        platform: str,
        work_dir: str,
        status: str,
        capabilities: dict[str, Any] | None = None,
        node_id: str | None = None,
    ) -> dict[str, Any]:
        nid = node_id or f"node_{uuid.uuid4().hex[:8]}"
        now = _utc_now()
        caps_json = json.dumps(capabilities or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT node_id FROM compute_nodes WHERE host = ? AND username = ?",
                (host, username),
            ).fetchone()
            if existing and not node_id:
                nid = existing["node_id"]
            conn.execute(
                """
                INSERT INTO compute_nodes (node_id, name, host, ssh_port, username, platform, work_dir, status, capabilities_json, last_seen_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    name = excluded.name,
                    host = excluded.host,
                    ssh_port = excluded.ssh_port,
                    username = excluded.username,
                    platform = excluded.platform,
                    work_dir = excluded.work_dir,
                    status = excluded.status,
                    capabilities_json = excluded.capabilities_json,
                    last_seen_at = excluded.last_seen_at
                """,
                (nid, name, host, ssh_port, username, platform, work_dir, status, caps_json, now, now),
            )
        return self.get_node(nid) or {}

    def create_bootstrap_token(self, node_name: str, platform: str = "auto", work_dir: str = "~/spatial-3d-lab") -> dict[str, Any]:
        token = secrets.token_urlsafe(18)
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO node_tokens (token, node_name, platform, work_dir, created_at) VALUES (?, ?, ?, ?, ?)",
                (token, node_name.strip() or "3D-Worker", platform, work_dir.strip() or "~/spatial-3d-lab", now),
            )
        return {"token": token, "node_name": node_name, "platform": platform, "work_dir": work_dir}

    def get_token(self, token: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM node_tokens WHERE token = ?", (token,)).fetchone()
            return dict(row) if row else None

    def register_from_callback(self, payload: dict[str, Any]) -> dict[str, Any]:
        token = str(payload.get("token", "")).strip()
        tok = self.get_token(token)
        if not tok:
            raise PermissionError("无效或已失效的安装 Token")
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE node_tokens SET used_at = ? WHERE token = ?", (_utc_now(), token))
        return self.upsert_node(
            name=str(payload.get("name") or tok["node_name"]),
            host=str(payload.get("host") or "").strip(),
            ssh_port=int(payload.get("ssh_port") or 22),
            username=str(payload.get("username") or "").strip(),
            platform=str(payload.get("platform") or tok["platform"] or "linux-cpu"),
            work_dir=str(payload.get("work_dir") or tok["work_dir"] or "~/spatial-3d-lab"),
            status="ready" if payload.get("torch_ok") else "needs_deps",
            capabilities=payload.get("capabilities") or {},
        )

    def render_bootstrap_sh(self, token: str, base_url: str) -> str:
        tok = self.get_token(token)
        if not tok:
            return "#!/bin/bash\necho 'Invalid token' >&2\nexit 1\n"
        pub_key = ensure_nas_ssh_key()
        work_dir = tok["work_dir"] or "~/spatial-3d-lab"
        node_name = tok["node_name"].replace("'", "")
        return f"""#!/usr/bin/env bash
set -e
NAS_URL="{base_url.rstrip('/')}"
TOKEN="{token}"
NODE_NAME="{node_name}"
WORK_DIR_RAW="{work_dir}"
WORK_DIR="${{WORK_DIR_RAW/#\\~/$HOME}}"
PUB_KEY="{pub_key}"

echo ">>> [1/4] 写入飞牛 NAS SSH 公钥到 ~/.ssh/authorized_keys ..."
mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
touch "$HOME/.ssh/authorized_keys" && chmod 600 "$HOME/.ssh/authorized_keys"
grep -qxF "$PUB_KEY" "$HOME/.ssh/authorized_keys" || echo "$PUB_KEY" >> "$HOME/.ssh/authorized_keys"

echo ">>> [2/4] 准备推理工作目录: $WORK_DIR ..."
mkdir -p "$WORK_DIR"
curl -sSL "$NAS_URL/api/v1/nodes/worker-bundle.tar.gz" -o /tmp/fnos_3d_bundle.tar.gz || true
if [ -s /tmp/fnos_3d_bundle.tar.gz ]; then
  tar -xzf /tmp/fnos_3d_bundle.tar.gz -C "$WORK_DIR"
  rm -f /tmp/fnos_3d_bundle.tar.gz
fi

echo ">>> [3/4] 检测 Python 与 GPU/MPS 环境 ..."
PY_BIN=""
if [ -x "$WORK_DIR/.venv/bin/python" ]; then
  PY_BIN="$WORK_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  if [ ! -d "$WORK_DIR/.venv" ]; then
    python3 -m venv "$WORK_DIR/.venv" || true
  fi
  [ -x "$WORK_DIR/.venv/bin/python" ] && PY_BIN="$WORK_DIR/.venv/bin/python" || PY_BIN="$(command -v python3)"
fi

CAPS_JSON='{{"python": false, "torch": false, "backend": "none"}}'
TORCH_OK=false
PLAT="linux-cpu"
if [ "$(uname -s)" = "Darwin" ]; then PLAT="macos-m4"; fi
if [ -n "$PY_BIN" ]; then
  INFO="$($PY_BIN -c "import json, platform; d={{'python': True, 'py_ver': platform.python_version(), 'machine': platform.machine(), 'torch': False, 'backend': 'cpu'}}
try:
 import torch; d['torch']=True; d['torch_ver']=torch.__version__
 if torch.cuda.is_available(): d['backend']='cuda'; d['gpu']=torch.cuda.get_device_name(0)
 elif hasattr(torch.backends,'mps') and torch.backends.mps.is_available(): d['backend']='mps'; d['gpu']='Apple Silicon MPS'
except Exception as e:
 d['torch_err']=str(e)
print(json.dumps(d))" 2>/dev/null || echo "$CAPS_JSON")"
  CAPS_JSON="$INFO"
  echo "$INFO" | grep -q '"torch": true' && TORCH_OK=true || true
  echo "$INFO" | grep -q '"backend": "cuda"' && PLAT="linux-cuda" || true
fi

LOCAL_IP="$(python3 -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('192.168.68.146',80)); print(s.getsockname()[0]); s.close()" 2>/dev/null || hostname -I 2>/dev/null | awk '{{print $1}}')"
USER_NAME="$(whoami)"

echo ">>> [4/4] 向飞牛媒体中心注册算力节点 ($USER_NAME@$LOCAL_IP) ..."
curl -sSL -X POST "$NAS_URL/api/v1/nodes/register" \
  -H "Content-Type: application/json" \
  -d "{{\\"token\\":\\"$TOKEN\\",\\"name\\":\\"$NODE_NAME\\",\\"host\\":\\"$LOCAL_IP\\",\\"ssh_port\\":22,\\"username\\":\\"$USER_NAME\\",\\"platform\\":\\"$PLAT\\",\\"work_dir\\":\\"$WORK_DIR_RAW\\",\\"torch_ok\\":$TORCH_OK,\\"capabilities\\":$CAPS_JSON}}"
echo ""
echo "✅ 节点接入完成！如尚未安装 PyTorch / sharp，请在 $WORK_DIR/.venv 中补充对应平台依赖。"
"""

    def render_bootstrap_ps1(self, token: str, base_url: str) -> str:
        tok = self.get_token(token)
        if not tok:
            return "Write-Error 'Invalid token'; exit 1"
        pub_key = ensure_nas_ssh_key()
        node_name = tok["node_name"].replace("'", "")
        work_dir = tok["work_dir"] if tok["work_dir"] != "~/spatial-3d-lab" else r"$env:USERPROFILE\spatial-3d-lab"
        return f"""$ErrorActionPreference = "Stop"
$NasUrl = "{base_url.rstrip('/')}"
$Token = "{token}"
$NodeName = "{node_name}"
$WorkDir = "{work_dir}"
$PubKey = "{pub_key}"

Write-Host ">>> [1/4] 配置飞牛 NAS SSH 免密公钥..." -ForegroundColor Cyan
$sshDir = Join-Path $env:USERPROFILE ".ssh"
New-Item -ItemType Directory -Force -Path $sshDir | Out-Null
$authFile = Join-Path $sshDir "authorized_keys"
if (-not (Test-Path $authFile) -or -not ((Get-Content $authFile -Raw) -contains $PubKey)) {{
    Add-Content -Path $authFile -Value $PubKey -Encoding ascii
}}
$adminAuth = "C:\\ProgramData\\ssh\\administrators_authorized_keys"
if (Test-Path "C:\\ProgramData\\ssh") {{
    try {{
        if (-not (Test-Path $adminAuth) -or -not ((Get-Content $adminAuth -Raw) -match [regex]::Escape($PubKey))) {{
            Add-Content -Path $adminAuth -Value $PubKey -Encoding ascii
        }}
    }} catch {{}}
}}

Write-Host ">>> [2/4] 下载 3D 推理工作区脚本至 $WorkDir..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$bundle = Join-Path $env:TEMP "fnos_3d_bundle.tar.gz"
Invoke-WebRequest -Uri "$NasUrl/api/v1/nodes/worker-bundle.tar.gz" -OutFile $bundle
tar -xzf $bundle -C $WorkDir
Remove-Item $bundle -Force -ErrorAction SilentlyContinue

Write-Host ">>> [3/4] 检测 Python 与 GPU 环境..." -ForegroundColor Cyan
$py = Join-Path $WorkDir ".venv\\Scripts\\python.exe"
if (-not (Test-Path $py)) {{
    if (Get-Command python -ErrorAction SilentlyContinue) {{
        python -m venv (Join-Path $WorkDir ".venv")
    }}
}}
$capsJson = '{{"python":false,"torch":false,"backend":"none"}}'
$torchOk = $false
$plat = "windows-cpu"
if (Test-Path $py) {{
    $capsJson = & $py -c "import json, platform; d={{'python':True,'py_ver':platform.python_version(),'torch':False,'backend':'cpu'}}
try:
 import torch; d['torch']=True; d['torch_ver']=torch.__version__
 if torch.cuda.is_available(): d['backend']='cuda'; d['gpu']=torch.cuda.get_device_name(0)
except Exception as e:
 d['torch_err']=str(e)
print(json.dumps(d))"
    $capsObj = $capsJson | ConvertFrom-Json
    $torchOk = [bool]$capsObj.torch
    if ($capsObj.backend -eq "cuda") {{ $plat = "windows-cuda" }}
}}

$localIp = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {{ $_.IPAddress -like "192.168.*" }} | Select-Object -First 1 -ExpandProperty IPAddress)
$body = @{{
    token = $Token
    name = $NodeName
    host = $localIp
    ssh_port = 22
    username = $env:USERNAME
    platform = $plat
    work_dir = $WorkDir
    torch_ok = $torchOk
    capabilities = ($capsJson | ConvertFrom-Json)
}} | ConvertTo-Json -Depth 5

Write-Host ">>> [4/4] 向飞牛媒体中心注册算力节点 ($($env:USERNAME)@$localIp)..." -ForegroundColor Cyan
Invoke-RestMethod -Uri "$NasUrl/api/v1/nodes/register" -Method Post -ContentType "application/json; charset=utf-8" -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) | Out-Null
Write-Host "✅ 节点接入完成！请在 Windows 中确认 OpenSSH Server 已启动。" -ForegroundColor Green
"""

    def _ssh_exec(self, host: str, port: int, user: str, cmd: str, password: str = "", timeout: int = 30) -> tuple[int, str, str]:
        base = ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8", "-p", str(port)]
        env = os.environ.copy()
        if password:
            env["SSHPASS"] = password
            full = ["sshpass", "-e", *base, f"{user}@{host}", cmd]
        else:
            full = [*base, "-o", "BatchMode=yes", "-i", str(SSH_PRIV_KEY), f"{user}@{host}", cmd]
        proc = subprocess.run(full, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def provision_via_ssh(
        self,
        *,
        name: str,
        host: str,
        ssh_port: int,
        username: str,
        password: str,
        platform: str,
        work_dir: str,
        auto_install_deps: bool = False,
    ) -> dict[str, Any]:
        """Actively connect via SSH password, install NAS key, sync worker scripts, and probe GPU/Torch."""
        logs: list[str] = []
        pub_key = ensure_nas_ssh_key()
        logs.append(f"[1/4] 使用 SSH 连接 {username}@{host}:{ssh_port} 并写入飞牛免密公钥...")

        if platform.startswith("windows"):
            key_cmd = (
                f'powershell -NoProfile -Command "'
                f"$d=Join-Path $env:USERPROFILE '.ssh'; New-Item -ItemType Directory -Force -Path $d | Out-Null; "
                f"$f=Join-Path $d 'authorized_keys'; Add-Content -Path $f -Value '{pub_key}' -Encoding ascii\""
            )
        else:
            key_cmd = (
                f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && "
                f"(grep -qxF '{pub_key}' ~/.ssh/authorized_keys || echo '{pub_key}' >> ~/.ssh/authorized_keys)"
            )
        rc, out, err = self._ssh_exec(host, ssh_port, username, key_cmd, password=password, timeout=20)
        if rc != 0:
            raise RuntimeError(f"SSH 登录或写入公钥失败: {err or out}")
        logs.append("✓ 公钥配置成功，后续可使用免密调度")

        logs.append(f"[2/4] 同步 3D 工作台脚本至目标目录 {work_dir} ...")
        bundle_bytes = build_worker_bundle_bytes()
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tf:
            tf.write(bundle_bytes)
            tmp_bundle = Path(tf.name)
        try:
            remote_tar = "/tmp/fnos_3d_bundle.tar.gz"
            if platform.startswith("windows"):
                self._ssh_exec(host, ssh_port, username, f'powershell -NoProfile -Command "New-Item -ItemType Directory -Force -Path \'{work_dir}\' | Out-Null"')
                scp_cmd = ["scp", "-o", "StrictHostKeyChecking=no", "-P", str(ssh_port), "-i", str(SSH_PRIV_KEY), str(tmp_bundle), f"{username}@{host}:{work_dir}/bundle.tar.gz"]
                subprocess.run(scp_cmd, check=True, capture_output=True, text=True, timeout=30)
                self._ssh_exec(host, ssh_port, username, f'powershell -NoProfile -Command "tar -xzf \'{work_dir}\\bundle.tar.gz\' -C \'{work_dir}\'; Remove-Item \'{work_dir}\\bundle.tar.gz\' -Force"')
            else:
                self._ssh_exec(host, ssh_port, username, f"mkdir -p {work_dir}")
                scp_cmd = ["scp", "-o", "StrictHostKeyChecking=no", "-P", str(ssh_port), "-i", str(SSH_PRIV_KEY), str(tmp_bundle), f"{username}@{host}:{remote_tar}"]
                subprocess.run(scp_cmd, check=True, capture_output=True, text=True, timeout=30)
                self._ssh_exec(host, ssh_port, username, f"tar -xzf {remote_tar} -C {work_dir} && rm -f {remote_tar}")
            logs.append("✓ 脚本包同步完成")
        finally:
            tmp_bundle.unlink(missing_ok=True)

        logs.append("[3/4] 探测目标设备 Python / PyTorch / GPU 环境...")
        if auto_install_deps and not platform.startswith("windows"):
            self._ssh_exec(
                host, ssh_port, username,
                f"cd {work_dir} && ([ -d .venv ] || python3 -m venv .venv) && ./.venv/bin/pip install -q pillow numpy plyfile",
                timeout=120,
            )
            logs.append("✓ 已完成基础依赖检查与 venv 初始化")

        node = self.upsert_node(
            name=name,
            host=host,
            ssh_port=ssh_port,
            username=username,
            platform=platform,
            work_dir=work_dir,
            status="configured",
        )
        probed = self.probe_node(node["node_id"])
        logs.append(f"[4/4] 环境探测结果: status={probed['status']}, capabilities={json.dumps(probed.get('capabilities', {}), ensure_ascii=False)}")
        return {"node": probed, "logs": "\n".join(logs)}

    def probe_node(self, node_id: str) -> dict[str, Any]:
        """Probe a configured node via passwordless SSH for Python, Torch, and GPU/MPS."""
        node = self.get_node(node_id)
        if not node:
            raise KeyError("节点不存在")
        py_snippet = (
            "import json, platform; "
            "d={'python':True,'py_ver':platform.python_version(),'os':platform.system(),'arch':platform.machine(),'torch':False,'backend':'cpu'}; "
            "\ntry:\n import torch; d['torch']=True; d['torch_ver']=torch.__version__\n"
            " if torch.cuda.is_available(): d['backend']='cuda'; d['gpu']=torch.cuda.get_device_name(0)\n"
            " elif hasattr(torch.backends,'mps') and torch.backends.mps.is_available(): d['backend']='mps'; d['gpu']='Apple Silicon MPS'\n"
            "except Exception as e:\n d['torch_err']=str(e)\n"
            "print(json.dumps(d))"
        )
        b64 = base64.b64encode(py_snippet.encode("utf-8")).decode("ascii")
        if node["platform"].startswith("windows"):
            cmd = f'powershell -NoProfile -Command "$p=Join-Path \'{node["work_dir"]}\' \'.venv\\Scripts\\python.exe\'; if (!(Test-Path $p)) {{ $p=\'python\' }}; & $p -c \'import base64,sys; exec(base64.b64decode(sys.argv[1]))\' {b64}"'
        else:
            wdir = node["work_dir"]
            cmd = f"bash -lc 'PY={wdir}/.venv/bin/python; [ -x \"$PY\" ] || PY=$(command -v python3); \"$PY\" -c \"import base64,sys; exec(base64.b64decode(sys.argv[1]))\" {b64}'"
        rc, out, err = self._ssh_exec(node["host"], int(node["ssh_port"]), node["username"], cmd, timeout=15)
        caps: dict[str, Any] = {}
        status = "offline"
        if rc == 0 and out.strip().startswith("{"):
            try:
                caps = json.loads(out.strip().splitlines()[-1])
                status = "ready" if caps.get("torch") else "needs_deps"
            except Exception:
                caps = {"raw": out}
                status = "needs_deps"
        else:
            caps = {"error": err or out or f"SSH exit {rc}"}
            status = "offline"

        return self.upsert_node(
            node_id=node["node_id"],
            name=node["name"],
            host=node["host"],
            ssh_port=int(node["ssh_port"]),
            username=node["username"],
            platform=node["platform"],
            work_dir=node["work_dir"],
            status=status,
            capabilities=caps,
        )

    def submit_remote_3d_job(self, *, node_id: str, input_path: Path, title: str, source_photo_id: int | None, store: Any) -> dict[str, Any]:
        """Run 3D Gaussian generation on the selected remote compute node and archive artifact into album."""
        node = self.get_node(node_id)
        if not node:
            raise KeyError("算力节点不存在")
        job_id = f"job3d_{uuid.uuid4().hex[:8]}"
        job = {
            "job_id": job_id,
            "node_id": node_id,
            "node_name": node["name"],
            "title": title,
            "status": "running",
            "message": f"正在上传图片至 {node['name']} ({node['host']})...",
            "created_at": _utc_now(),
            "artifact_id": None,
        }
        self._jobs[job_id] = job

        def worker() -> None:
            tmp_out = Path(tempfile.mkdtemp(prefix=f"fnos3d_{job_id}_"))
            try:
                wdir = node["work_dir"]
                r_tmp = f"{wdir}/.fnos_jobs/{job_id}"
                r_in = f"{r_tmp}/in/{input_path.name}"
                r_out = f"{r_tmp}/out"
                self._ssh_exec(node["host"], int(node["ssh_port"]), node["username"], f"mkdir -p {r_tmp}/in {r_out}")
                subprocess.run(
                    ["scp", "-o", "StrictHostKeyChecking=no", "-P", str(node["ssh_port"]), "-i", str(SSH_PRIV_KEY), str(input_path), f"{node['username']}@{node['host']}:{r_in}"],
                    check=True, capture_output=True, text=True, timeout=60,
                )
                job["message"] = f"正在 {node['name']} 上运行 3D 高斯推理..."
                if node["platform"].startswith("macos"):
                    run_cmd = f"cd {wdir} && {wdir}/.venv/bin/python ./platforms/macos-m4/run_sharp_mps.py -i {r_in} -o {r_out} -c ./models/sharp_2572gikvuh.pt"
                else:
                    run_cmd = f"cd {wdir} && {wdir}/.venv/bin/python ./platforms/windows-rocm/run_sharp_rocm.py -i {r_in} -o {r_out} -c ./models/sharp_2572gikvuh.pt"
                rc, out, err = self._ssh_exec(node["host"], int(node["ssh_port"]), node["username"], run_cmd, timeout=420)
                if rc != 0:
                    raise RuntimeError(err or out or f"远程推理失败 (exit {rc})")

                subprocess.run(
                    ["scp", "-o", "StrictHostKeyChecking=no", "-P", str(node["ssh_port"]), "-i", str(SSH_PRIV_KEY), "-r", f"{node['username']}@{node['host']}:{r_out}/.", str(tmp_out)],
                    check=True, capture_output=True, text=True, timeout=120,
                )
                files_payload = []
                for p in sorted(tmp_out.iterdir()):
                    if p.is_file():
                        files_payload.append((p.name, p.read_bytes()))
                if not files_payload:
                    raise RuntimeError("未收到远程生成产物")
                art = store.save_artifact(
                    files=files_payload,
                    artifact_kind="model_3d",
                    method=f"remote:{node['name']}",
                    title=title,
                    job_id=job_id,
                    source_photo_id=source_photo_id,
                )
                job["status"] = "succeeded"
                job["artifact_id"] = art["artifact_id"]
                job["message"] = "3D 生成完成并已归档到作品库！"
            except Exception as exc:
                job["status"] = "failed"
                job["message"] = str(exc)
            finally:
                shutil.rmtree(tmp_out, ignore_errors=True)
                try:
                    self._ssh_exec(node["host"], int(node["ssh_port"]), node["username"], f"rm -rf {node['work_dir']}/.fnos_jobs/{job_id}", timeout=10)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()
        return job

    def list_jobs(self) -> list[dict[str, Any]]:
        return sorted(self._jobs.values(), key=lambda x: x["created_at"], reverse=True)[:30]
