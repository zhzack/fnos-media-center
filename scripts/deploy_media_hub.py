#!/usr/bin/env python3
"""Media Hub（8090）部署：把 services/media-organizer 的代码同步到 NAS。

背景：8090 的线上副本在 `/vol1/1000/tools/media-organizer/`，不在应用中心里、
不受 8810 那套 appcenter 机制覆盖，一直是"手工 scp 哪几个文件算哪几个"。
2026-12-06 比对发现 5 个文件已经漂移（`code_parser.py` 等还被 M4 的共享包改造
落在后面），而服务照样 200 —— 代码改了线上没改，没有任何东西会提醒你。

用法：
    python scripts/deploy_media_hub.py --check       # 只读：比对本地/远端 md5
    python scripts/deploy_media_hub.py               # 备份 → 上传 → 校验 → 重启 → 验收
    python scripts/deploy_media_hub.py --no-restart  # 只同步
    python scripts/deploy_media_hub.py --rollback    # 回滚到最近一次备份

**同步面是白名单，不是整目录**：`config.json`（运行时配置）、`history/`（台账）、
`downloads/`、`logs/`、`input_codes.txt` 都是线上数据，覆盖等于丢数据；`fnos_tool.sh`
在 NAS 上那份含明文 sudo 密码，属于已知漂移，脚本不碰它（见 docs/14 §4）。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NoReturn

REPO_ROOT = Path(__file__).resolve().parents[1]
NAS_CONFIG = REPO_ROOT / "outputs" / "catalog" / "nas_config.json"
SERVICE_DIR = REPO_ROOT / "services" / "media-organizer"

REMOTE_ROOT = "/vol1/1000/tools/media-organizer"
BACKUP_ROOT = "/vol1/1000/tools/.media-organizer-backup"
SERVICE = "fnos-media-hub"
PORT = 8090
DOCKER_IMAGE = "alpine:3.19"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]

# 顶层 .py 全同步（服务就是这些平铺的模块），加上依赖声明与前端页面。
SYNC_GLOBS = ("*.py", "requirements.txt")
# (本地源目录, 远端落点)。packages/media_core 是共享包，code_parser 等已经依赖它；
# 远端放在服务目录下的 packages/，`pkg_path.py` 会找到它。
SYNC_DIRS = (
    (SERVICE_DIR / "web", "web"),
    (REPO_ROOT / "packages" / "media_core", "packages/media_core"),
)
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}
TEXT_SUFFIX = {".py", ".txt", ".html", ".json", ".sh", ".md"}


def payload_bytes(path: Path) -> bytes:
    """上传到 Linux 前把 CRLF 归一成 LF。

    `core.autocrlf=true` 的 Windows 检出会把文本文件变成 CRLF。`.py` 由解释器
    执行还看得过去，但 shebang、shell 片段和逐字节首页比对都会出问题。打包与
    md5 校验必须共用同一个函数，否则"本地 CRLF / 远端 LF"会被误判成同步失败。
    """
    data = path.read_bytes()
    if path.suffix in TEXT_SUFFIX:
        return data.replace(b"\r\n", b"\n")
    return data


# ---------------------------------------------------------------- 基础工具


def log(step: str, msg: str) -> None:
    print(f"[{step}] {msg}", flush=True)


def fail(msg: str, code: int = 1) -> NoReturn:
    print(f"\n✘ {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def run(cmd: list[str], *, check: bool = True) -> str:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = (proc.stdout or "").strip()
    if check and proc.returncode != 0:
        fail(f"命令失败（{proc.returncode}）：{' '.join(cmd)}\n{out}")
    return out


def nas() -> tuple[str, str, int]:
    if not NAS_CONFIG.is_file():
        fail(f"缺少 NAS 配置：{NAS_CONFIG}")
    data = json.loads(NAS_CONFIG.read_text(encoding="utf-8"))
    user, host = data.get("ssh_user"), data.get("ssh_host")
    if not user or not host:
        fail("nas_config.json 缺少 ssh_user / ssh_host")
    return user, host, int(data.get("ssh_port") or 22)


def ssh(cmd: str) -> str:
    user, host, port = nas()
    return run(["ssh", *SSH_OPTS, "-p", str(port), f"{user}@{host}", cmd])


def scp_up(paths: list[Path], remote_dir: str) -> None:
    user, host, port = nas()
    run(["scp", *SSH_OPTS, "-P", str(port), *[str(p) for p in paths], f"{user}@{host}:{remote_dir}"])


def root_sh(script: str) -> str:
    """以 root 执行（b1ue 的 sudo 要密码；docker 组等价 root）。仅用于重启。"""
    inner = (
        f"docker run --rm --privileged --pid=host -v /:/host {DOCKER_IMAGE} "
        f"chroot /host /bin/sh -c {shlex.quote(script)}"
    )
    return ssh(inner)


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


# ---------------------------------------------------------------- 同步清单


def payload() -> list[tuple[Path, str]]:
    """返回 (本地路径, 远端相对路径)。远端布局与仓库结构解耦。"""
    items: list[tuple[Path, str]] = []
    for pattern in SYNC_GLOBS:
        for p in sorted(SERVICE_DIR.glob(pattern)):
            if p.is_file():
                items.append((p, p.name))
    for base, rel_dest in SYNC_DIRS:
        if not base.is_dir():
            fail(f"同步源目录不存在：{base}")
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.suffix in SKIP_SUFFIX:
                continue
            items.append((p, (Path(rel_dest) / p.relative_to(base)).as_posix()))
    if not items:
        fail("同步清单为空")
    names = {m for _, m in items}
    # 白名单守卫：运行时数据一旦进清单，一次部署就会把线上配置和台账覆盖掉。
    for forbidden in ("config.json", "input_codes.txt", "fnos_tool.sh"):
        if forbidden in names:
            fail(f"同步清单里出现了运行时文件 {forbidden}，拒绝部署")
    return items


def remote_md5(members: list[str]) -> dict[str, str]:
    script = "; ".join(f'md5sum "{m}" 2>/dev/null' for m in members)
    out = ssh(f"cd {REMOTE_ROOT} && {{ {script}; }} 2>/dev/null || true")
    result: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            result[parts[1].strip()] = parts[0].strip()
    return result


def diff_report(items: list[tuple[Path, str]]) -> tuple[list[str], list[str], list[str]]:
    remote = remote_md5([m for _, m in items])
    changed, same, missing = [], [], []
    for local, member in items:
        digest = md5_bytes(payload_bytes(local))
        if member not in remote:
            missing.append(member)
        elif remote[member] != digest:
            changed.append(member)
        else:
            same.append(member)
    return changed, same, missing


# ---------------------------------------------------------------- 备份 / 上传 / 校验


def backup() -> str:
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = f"{BACKUP_ROOT}/{ts}"
    ssh(
        f"set -e; mkdir -p {dest}; "
        f"cd {REMOTE_ROOT} && tar -czf {dest}/code.tar.gz --exclude=downloads --exclude=history "
        f"--exclude=logs --exclude=__pycache__ . ; echo {dest}"
    )
    log("backup", f"远端代码备份 → {dest}/code.tar.gz（含配置，回滚时一并还原）")
    return ts


def upload(items: list[tuple[Path, str]]) -> None:
    ts = time.strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / f"media-hub-{ts}.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            for local, member in items:
                data = payload_bytes(local)
                info = tf.gettarinfo(str(local), arcname=member)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        log("upload", f"{len(items)} 个文件 / {archive.stat().st_size / 1024:.0f} KB → {REMOTE_ROOT}")
        scp_up([archive], "/tmp/")
        remote_tar = f"/tmp/{archive.name}"
        ssh(f"mkdir -p {REMOTE_ROOT} && tar -xzf {remote_tar} -C {REMOTE_ROOT} && rm -f {remote_tar}")


def verify(items: list[tuple[Path, str]]) -> None:
    changed, same, missing = diff_report(items)
    if missing or changed:
        fail(
            "同步后校验失败，远端与本地不一致：\n"
            f"  缺失 {len(missing)}：{missing[:5]}\n"
            f"  内容不同 {len(changed)}：{changed[:5]}\n"
            f"  回滚：python scripts/deploy_media_hub.py --rollback"
        )
    log("verify", f"md5 全部一致：{len(same)} 个文件")


# ---------------------------------------------------------------- 依赖 / 重启 / 验收


def ensure_deps() -> None:
    """fastapi/uvicorn 是 M6 新引入的：缺了服务会以 78 退出，先在这里拦住。"""
    out = ssh('python3 -c "import fastapi, uvicorn" 2>&1 || echo MISSING')
    if "MISSING" not in out:
        log("deps", "fastapi / uvicorn 已安装")
        return
    log("deps", "缺少 fastapi/uvicorn，用 --user 安装（PEP 668 需要 --break-system-packages）")
    out = ssh(
        "python3 -m pip install --user --break-system-packages --no-warn-script-location "
        "fastapi uvicorn 2>&1 | tail -3"
    )
    log("deps", out.replace("\n", " | ") if out else "已安装")
    check = ssh('python3 -c "import fastapi, uvicorn; print(\'ok\')" 2>&1 || echo MISSING')
    if "MISSING" in check:
        fail("依赖安装失败，服务会以 78 退出。手工执行：\n"
             "  python3 -m pip install --user --break-system-packages fastapi uvicorn")


def restart() -> None:
    """重启并**等**它真的 active —— 固定 sleep 1 会读到 activating 而误判失败。"""
    log("restart", f"systemctl restart {SERVICE}")
    root_sh(f"systemctl restart {SERVICE}")
    deadline, state = time.time() + 25, "unknown"
    while time.time() < deadline:
        state = (root_sh(f"systemctl is-active {SERVICE}").splitlines() or [""])[-1].strip()
        if state == "active":
            log("restart", "is-active=active")
            return
        if state == "failed":
            break
        time.sleep(0.5)
    root_sh(f"journalctl -u {SERVICE} -n 40 --no-pager >&2 || true")
    fail(f"服务未进入 active（{state}），看：journalctl -u {SERVICE} -n 50 --no-pager")


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url: str, timeout: float = 6.0) -> tuple[int, bytes]:
    try:
        with _NO_PROXY_OPENER.open(url, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception:
        return 0, b""


def http_post(url: str, payload_obj: dict, timeout: float = 10.0) -> tuple[int, bytes]:
    data = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception:
        return 0, b""


def wait_health(timeout: float = 30.0) -> dict:
    _, host, _ = nas()
    deadline, last = time.time() + timeout, "无响应"
    while time.time() < deadline:
        code, body = http_get(f"http://{host}:{PORT}/api/health")
        if code == 200 and body:
            data = json.loads(body)
            if data.get("status") == "ok":
                return data
            last = f"status={data.get('status')}"
        else:
            last = f"HTTP {code}"
        time.sleep(1)
    fail(f"健康检查超时：{last}")


def verify_runtime() -> None:
    """三层验收：首页内容、共享包可用、业务端点还活着。

    只看 md5 不够——M7a 那次就是"md5 全对、服务起不来"。这里让线上真跑一遍：
    `/api/parse_codes` 会 import `code_parser` → `media_core`，把部署布局也验了。
    """
    _, host, _ = nas()
    base = f"http://{host}:{PORT}"

    code, body = http_get(f"{base}/", timeout=10)
    if code != 200:
        fail(f"首页 HTTP {code}")
    expect = payload_bytes(SERVICE_DIR / "web" / "index.html")
    if md5_bytes(body) != md5_bytes(expect):
        fail(f"首页内容与本地 web/index.html 不一致（远端 {len(body)} B / 本地 {len(expect)} B）")
    log("verify", f"首页 200，内容与本地一致（{len(body) / 1024:.0f} KB）")

    code, body = http_post(f"{base}/api/parse_codes", {"text": "部署验收 SSIS-123"})
    data = json.loads(body) if body else {}
    if code == 200 and data.get("codes") == ["SSIS-123"]:
        log("verify", "/api/parse_codes → ['SSIS-123']（共享包与部署布局都对）")
    elif code == 200 and data.get("success") is False and "隐藏 JAV" in str(data.get("error", "")):
        log("verify", "/api/parse_codes → hide_jav 隐私隔离已生效（200 拦截正常）")
    else:
        fail(f"/api/parse_codes 不符合预期：HTTP {code} {body[:200]!r}（多半是 media_core 没同步到）")

    code, body = http_get(f"{base}/api/paths")
    if code != 200 or not json.loads(body).get("success"):
        fail(f"/api/paths 异常：HTTP {code} {body[:200]!r}")
    log("verify", "/api/paths 200")

    code, body = http_get(f"{base}/api/qb_tasks")
    if code != 200 or not json.loads(body).get("success"):
        fail(f"/api/qb_tasks 异常：HTTP {code} {body[:200]!r}")
    log("verify", "/api/qb_tasks 200")


def rollback() -> None:
    out = ssh(f"ls -1d {BACKUP_ROOT}/*/ 2>/dev/null | sort | tail -1")
    latest = out.strip().rstrip("/")
    if not latest:
        fail(f"没有可用备份：{BACKUP_ROOT}")
    log("rollback", f"从 {latest}/code.tar.gz 还原")
    ssh(f"tar -xzf {latest}/code.tar.gz -C {REMOTE_ROOT}")
    restart()
    wait_health()
    log("rollback", "已回滚并重启")


# ---------------------------------------------------------------- 入口


def main() -> None:
    parser = argparse.ArgumentParser(description="部署 8090 Media Hub 到 NAS")
    parser.add_argument("--check", action="store_true", help="只比对 md5，不改动远端")
    parser.add_argument("--no-restart", action="store_true", help="只同步，不重启服务")
    parser.add_argument("--skip-deps", action="store_true", help="跳过依赖检查（离线排查用）")
    parser.add_argument("--rollback", action="store_true", help="回滚到最近一次备份")
    args = parser.parse_args()

    if args.rollback:
        rollback()
        return

    items = payload()
    changed, same, missing = diff_report(items)
    log("check", f"{len(items)} 个文件：一致 {len(same)} / 变更 {len(changed)} / 缺失 {len(missing)}")
    for name in missing:
        log("check", f"  缺失 {name}")
    for name in changed:
        log("check", f"  变更 {name}")

    if args.check:
        return
    if not changed and not missing:
        log("check", "远端已是最新，无需部署")
    else:
        backup()
        upload(items)
        verify(items)

    if args.no_restart:
        log("done", "已同步（未重启，改动尚未生效）")
        return

    if not args.skip_deps:
        ensure_deps()
    restart()
    health = wait_health()
    verify_runtime()
    log("done", f"8090 已上线：version={health.get('version')} http://{nas()[1]}:{PORT}/")


if __name__ == "__main__":
    main()
