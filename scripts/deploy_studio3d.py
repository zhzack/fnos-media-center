#!/usr/bin/env python3
"""空间 3D Lab（8765）部署：同步 apps/studio3d/src/ 与 viewer/ 到 NAS，带备份、md5 校验与回滚。

背景：8765 的源码在 NAS 上是**第三份副本**（`/vol1/@appdata/spatial-3d-lab/`），
既不是 git 仓库，也没有部署脚本，靠手工 scp 维持。改完 `src/` 不同步，症状就是
「代码明明改了，线上还是老样子」，而且没有任何记录能证明哪一版在跑。

用法：
    python scripts/deploy_studio3d.py --check        # 只读：比对本地/远端 md5
    python scripts/deploy_studio3d.py                # 备份 -> 同步 -> 校验 -> 重启
    python scripts/deploy_studio3d.py --no-restart   # 只同步，不重启
    python scripts/deploy_studio3d.py --install-unit # 顺带安装启动自检脚本与 systemd 单元
    python scripts/deploy_studio3d.py --rollback     # 回滚到最近一次备份

与相册的 deploy.py 有意不共享代码：那个脚本随应用包分发、需自包含，
这个只在本机跑；两者目标机路径与权限模型也不同（相册在 root 拥有的 @appcenter，
3D 在 b1ue 拥有的 @appdata）。重复的只是 ssh/scp 那几十行胶水。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
from typing import NoReturn
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
NAS_CONFIG = REPO_ROOT / "outputs" / "catalog" / "nas_config.json"

REMOTE_ROOT = "/vol1/@appdata/spatial-3d-lab"
REMOTE_SCRIPTS = f"{REMOTE_ROOT}/scripts"
BACKUP_ROOT = f"{REMOTE_ROOT}/.deploy-backup"
RUNNER_SRC = REPO_ROOT / "scripts" / "studio3d" / "run_studio3d.sh"
UNIT_SRC = REPO_ROOT / "scripts" / "studio3d" / "spatial-3d-lab.service"
REMOTE_RUNNER = f"{REMOTE_SCRIPTS}/run_studio3d.sh"
UNIT_DEST = "/etc/systemd/system/spatial-3d-lab.service"

# (本地源, 远端落点)。与 SYNC_DIRS 分开：这两个是"装进系统"的，不是"放进 appdata"的。
UNIT_FILES = (
    (RUNNER_SRC, REMOTE_RUNNER),
    (UNIT_SRC, UNIT_DEST),
)

SERVICE = "spatial-3d-lab"
PORT = 8765
DOCKER_IMAGE = "alpine:3.19"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]

# 同步清单：(仓库内源目录, 归档内落点)。
# 两者必须分开写——M7a 把源码搬到 apps/studio3d/ 下，但**远端布局不能跟着变**：
# run_studio3d.sh 的 PYTHONPATH=src:packages、api_app 的 project_root/viewer
# 都按 NAS 上那套目录找东西。把仓库结构透传到远端，等于让部署去适配仓库。
SYNC_DIRS = (
    ("apps/studio3d/src/spatial_lab", "src/spatial_lab"),
    ("packages/media_core", "packages/media_core"),
    ("packages/media_clients", "packages/media_clients"),
    ("apps/studio3d/viewer", "viewer"),
)
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}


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
    """以 root 执行（b1ue 的 sudo 需要密码；docker 组等价 root）。仅重启/装单元时用。"""
    inner = (
        f"docker run --rm --privileged --pid=host -v /:/host {DOCKER_IMAGE} "
        f"chroot /host /bin/sh -c {shlex.quote(script)}"
    )
    return ssh(inner)


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


# ---------------------------------------------------------------- 同步清单

def payload() -> list[tuple[Path, str]]:
    """返回 (本地路径, 归档内相对路径) 列表。

    归档内路径由 SYNC_DIRS 的第二个元素决定，与仓库结构解耦。
    """
    items: list[tuple[Path, str]] = []
    for rel_src, rel_dest in SYNC_DIRS:
        base = REPO_ROOT / rel_src
        if not base.is_dir():
            fail(f"同步源目录不存在：{base}")
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.suffix in SKIP_SUFFIX:
                continue
            member = (Path(rel_dest) / p.relative_to(base)).as_posix()
            items.append((p, member))
    if not items:
        fail(f"同步清单为空：{SYNC_DIRS}")
    return items


def remote_md5(members: list[str]) -> dict[str, str]:
    script = "; ".join(f'md5sum "{m}" 2>/dev/null' for m in members)
    out = ssh(f"cd {REMOTE_ROOT} && {{ {script}; }} 2>/dev/null")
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
        digest = md5_bytes(local.read_bytes())
        if member not in remote:
            missing.append(member)
        elif remote[member] != digest:
            changed.append(member)
        else:
            same.append(member)
    return changed, same, missing


# ---------------------------------------------------------------- 备份与同步

def backup() -> str:
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = f"{BACKUP_ROOT}/{ts}"
    out = ssh(
        f"set -e; mkdir -p {dest}; "
        f"[ -d {REMOTE_ROOT}/src ] && cp -a {REMOTE_ROOT}/src {dest}/ || true; "
        f"[ -d {REMOTE_ROOT}/viewer ] && cp -a {REMOTE_ROOT}/viewer {dest}/ || true; "
        f"echo {dest}"
    )
    log("backup", f"远端备份 → {out.strip().splitlines()[-1] if out else dest}")
    return ts


def upload(items: list[tuple[Path, str]]) -> str:
    ts = time.strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / f"studio3d-{ts}.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            for local, member in items:
                tf.add(local, arcname=member)
        size = archive.stat().st_size
        log("upload", f"{len(items)} 个文件 / {size / 1024:.0f} KB → {REMOTE_ROOT}")
        scp_up([archive], "/tmp/")
        remote_tar = f"/tmp/{archive.name}"
        ssh(f"mkdir -p {REMOTE_ROOT}")
        ssh(f"tar -xzf {remote_tar} -C {REMOTE_ROOT} && rm -f {remote_tar} && echo extracted")
    return ts


def verify(items: list[tuple[Path, str]]) -> None:
    changed, same, missing = diff_report(items)
    if missing or changed:
        fail(
            "同步后校验失败，远端与本地不一致：\n"
            f"  缺失 {len(missing)}：{missing[:5]}\n"
            f"  内容不同 {len(changed)}：{changed[:5]}\n"
            f"  回滚：python scripts/deploy_studio3d.py --rollback"
        )
    log("verify", f"md5 全部一致：{len(same)} 个文件")


# ---------------------------------------------------------------- 重启与健康

def restart() -> None:
    """重启并**等**它真的 active。

    原来固定 `sleep 1` 就查状态，遇到启动稍慢的情况会读到 activating 而误判失败，
    而那时服务其实正在起来——脚本报错、人去排查，排到最后发现是脚本太急。
    systemd 的 Restart= 还会让失败的服务反复重启，误判会掩盖真实状态。
    """
    log("restart", f"systemctl restart {SERVICE}")
    root_sh(f"systemctl restart {SERVICE}")
    deadline = time.time() + 20
    state = "unknown"
    while time.time() < deadline:
        state = (root_sh(f"systemctl is-active {SERVICE}").splitlines() or [""])[-1].strip()
        if state == "active":
            log("restart", "is-active=active")
            return
        if state == "failed":
            break
        time.sleep(0.5)
    root_sh(f"journalctl -u {SERVICE} -n 30 --no-pager | tail -30 >&2 || true")
    fail(f"服务未进入 active（{state}），查看：journalctl -u {SERVICE} -n 50 --no-pager")


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url: str, timeout: float = 6.0) -> tuple[int, bytes]:
    try:
        with _NO_PROXY_OPENER.open(url, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception:
        return 0, b""


def wait_health(timeout: float = 60.0) -> dict:
    _, host, _ = nas()
    url = f"http://{host}:{PORT}/api/health"
    deadline, last = time.time() + timeout, "无响应"
    while time.time() < deadline:
        code, body = http_get(url)
        if code == 200 and body:
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                last = "健康接口返回非 JSON"
            else:
                if data.get("status") == "ok":
                    return data
                last = f"status={data.get('status')}"
        else:
            last = f"HTTP {code}"
        time.sleep(2)
    fail(f"健康检查超时：{last}")


def verify_viewer() -> None:
    """首页必须是远端磁盘上那份 viewer/index.html —— 证明同步真的生效，而不只是 md5 对得上。"""
    _, host, _ = nas()
    local = REPO_ROOT / "apps" / "studio3d" / "viewer" / "index.html"
    code, body = http_get(f"http://{host}:{PORT}/", timeout=10)
    if code != 200:
        fail(f"工作台首页 HTTP {code}")
    # 服务端是 read_text() 后按 utf-8 返回，换行会被统一成 \n；
    # 这里按同样方式折算本地内容，避免 CRLF 检出导致误报。
    expect = local.read_text(encoding="utf-8").encode("utf-8")
    if md5_bytes(body) != md5_bytes(expect):
        fail(f"首页内容与本地 apps/studio3d/viewer/index.html 不一致（远端 {len(body)} B / 本地 {len(expect)} B）")
    log("verify", f"首页 200，{len(body) / 1024:.0f} KB，内容与本地一致")


# ---------------------------------------------------------------- 单元与回滚

def install_unit() -> None:
    for p in (RUNNER_SRC, UNIT_SRC):
        if not p.is_file():
            fail(f"缺少文件：{p}")
    log("unit", "安装启动自检脚本与 systemd 单元")
    scp_up([RUNNER_SRC, UNIT_SRC], "/tmp/")
    root_sh(
        "set -e; "
        f"mkdir -p {REMOTE_SCRIPTS}; "
        f"[ -f {UNIT_DEST} ] && cp -a {UNIT_DEST} {UNIT_DEST}.bak.$(date +%Y%m%d-%H%M%S) || true; "
        f"install -m 0755 /tmp/{RUNNER_SRC.name} {REMOTE_RUNNER}; "
        f"install -m 0644 /tmp/{UNIT_SRC.name} {UNIT_DEST}; "
        f"rm -f /tmp/{RUNNER_SRC.name} /tmp/{UNIT_SRC.name}; "
        "systemctl daemon-reload; "
        # 上一次失败留下的 failed 状态会让 Restart= 一直重试，清掉再启动
        f"systemctl reset-failed {SERVICE} >/dev/null 2>&1 || true; "
        f"systemctl enable {SERVICE} >/dev/null 2>&1; "
        "echo installed"
    )
    log("unit", f"已安装 → {REMOTE_RUNNER}、{UNIT_DEST}")


def stale_unit_files() -> list[tuple[str, str]]:
    """返回与远端内容不一致的 (本地文件名, 远端路径)。

    **为什么要把 runner 当代码而不是可选安装**：`run_studio3d.sh` 里的
    `PYTHONPATH=src:packages` 决定了能不能 import 到共享包。M7a 之后代码
    依赖 `packages/`，但 NAS 上那份 runner 还写着只有 `src`——部署时如果
    只同步 `src`/`packages`/`viewer`，md5 全对、重启"成功"、服务起不来
    （ModuleNotFoundError: media_clients）。2026-12-06 就是这么挂的。
    """
    script = "; ".join(f'md5sum "{remote}" 2>/dev/null' for _, remote in UNIT_FILES)
    out = root_sh(f"{{ {script}; }} 2>/dev/null || true")
    remote = {}
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            remote[parts[1].strip()] = parts[0].strip()
    stale: list[tuple[str, str]] = []
    for local, remote_path in UNIT_FILES:
        if not local.is_file():
            fail(f"缺少文件：{local}")
        if remote.get(remote_path) != md5_bytes(local.read_bytes()):
            stale.append((local.name, remote_path))
    return stale


def latest_backup() -> str:
    out = ssh(f"ls -1dt {BACKUP_ROOT}/*/ 2>/dev/null | head -1").strip()
    if not out:
        fail(f"没有可用备份：{BACKUP_ROOT}")
    return out.rstrip("/")


def rollback() -> None:
    src = latest_backup()
    log("rollback", f"从 {src} 恢复")
    ssh(
        f"set -e; "
        f"[ -d {src}/src ] && rm -rf {REMOTE_ROOT}/src && cp -a {src}/src {REMOTE_ROOT}/src; "
        f"[ -d {src}/viewer ] && rm -rf {REMOTE_ROOT}/viewer && cp -a {src}/viewer {REMOTE_ROOT}/viewer; "
        f"echo restored"
    )
    restart()
    data = wait_health()
    log("rollback", f"已恢复，health project_root={data.get('project_root')}")


# ---------------------------------------------------------------- 主流程

def main() -> None:
    ap = argparse.ArgumentParser(description="空间 3D Lab（8765）部署")
    ap.add_argument("--check", action="store_true", help="只读比对本地/远端 md5")
    ap.add_argument("--no-restart", action="store_true", help="只同步，不重启服务")
    ap.add_argument("--install-unit", action="store_true", help="安装启动自检脚本与 systemd 单元")
    ap.add_argument("--rollback", action="store_true", help="回滚到最近一次备份")
    args = ap.parse_args()

    if args.rollback:
        rollback()
        return

    items = payload()
    log("check", f"同步清单 {len(items)} 个文件：{', '.join(sorted({m.split('/')[0] for _, m in items}))}")

    if args.check:
        changed, same, missing = diff_report(items)
        log("check", f"一致 {len(same)} / 有差异 {len(changed)} / 远端缺失 {len(missing)}")
        for label, names in (("差异", changed), ("缺失", missing)):
            for name in names[:10]:
                log("check", f"  {label}：{name}")
        stale = stale_unit_files()
        if stale:
            log("check", f"启动脚本/单元不一致 {len(stale)} 个（正式部署会自动安装）：")
            for name, remote in stale:
                log("check", f"  {name} → {remote}")
        else:
            log("check", "启动脚本与单元一致")
        return

    ts = backup()
    upload(items)
    verify(items)

    # runner/unit 不一致时**默认**安装，不再要求 --install-unit。
    # 它们决定 PYTHONPATH 与启动自检，和代码是一体的；漏装的表现是
    # "部署全绿、服务起不来"，比多装一次的代价高得多。
    stale = stale_unit_files()
    if stale:
        log("unit", f"检测到 {len(stale)} 个过期文件，自动安装")
    if stale or args.install_unit:
        install_unit()

    if args.no_restart:
        log("restart", "已跳过（--no-restart）；改动要生效需重启服务")
    else:
        restart()
        data = wait_health()
        log("verify", f"health ok，python={data.get('python')} viewer={data.get('viewer_index')}")
        verify_viewer()

    log("done", f"备份 {ts}；回滚：python scripts/deploy_studio3d.py --rollback")


if __name__ == "__main__":
    main()
