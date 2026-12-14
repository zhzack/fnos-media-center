#!/usr/bin/env python3
"""空间相册（fnOS 应用）一键部署：Git Tag 版本 -> 构建 -> 远端注入上传 -> 官方重启 -> 校验 -> 打 Tag。

用法：
    python apps/album/scripts/deploy.py                 # 默认 patch +1，远端注入版本，验证通过后打 vX.Y.Z tag（不改脏本地文件）
    python apps/album/scripts/deploy.py --bump minor
    python apps/album/scripts/deploy.py --bump none     # 不升版本、不打 tag，只重新部署
    python apps/album/scripts/deploy.py --no-tag        # 临时部署，不创建 Git Tag
    python apps/album/scripts/deploy.py --sync-files    # 仅重新打 .fpk 时顺带写回本地 VERSION/manifest/package.json
    python apps/album/scripts/deploy.py --check-only    # 只读：枚举模块、比对远端、试导入
    python apps/album/scripts/deploy.py --no-restart
    python apps/album/scripts/deploy.py --install-autostart   # 顺带安装/更新开机自启单元

流程严格走 fnOS 应用中心：
    停用/启动都调用 appcenter-cli（官方入口），不直接 kill、不直接起 python。
    后端 .py 与前端静态资源都可以直接上传，改完后必须重启应用才生效。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import NoReturn

APP_DIR = Path(__file__).resolve().parents[1]              # apps/album
FRONTEND = APP_DIR / "frontend"
SERVER_DIR = APP_DIR / "app" / "server" / "spatial_album"
STATIC_DIR = SERVER_DIR / "static"
VERSION_FILE = APP_DIR / "VERSION"
MANIFEST = APP_DIR / "manifest"
APP_PY = SERVER_DIR / "app.py"
PKG_JSON = FRONTEND / "package.json"
AUTOSTART_DIR = APP_DIR / "scripts" / "autostart"

APP_ID = "spatial_album"
APP_PORT = 8810
REMOTE_APP = "/vol1/@appcenter/spatial_album"
REMOTE_SERVER = f"{REMOTE_APP}/server/spatial_album"
REMOTE_STATIC = f"{REMOTE_SERVER}/static"
REMOTE_DATA = "/vol1/@appdata/spatial_album"
APPCENTER_CLI = "/usr/trim/bin/appcenter-cli"
DOCKER_IMAGE = "alpine:3.19"
SKIP_DIRS = {"__pycache__", ".pytest_cache", "static"}

# 仓库根标记：同时具备这些条目才认为是 spatial-3d-lab 根目录。
# 用「向上查找」代替 `APP_DIR.parents[N]`，因为后者把目录层数当成契约：
# M7a 把包从 fnos-apps/spatial_album 搬到 apps/album 时层数没变是运气，
# 下次搬到 apps/<group>/<app> 就会静默指向错误位置，
# 表现为「部署成功但 nas_config 读不到」。
_LAB_MARKERS = ("pyproject.toml", "AGENTS.md")


# ---------------------------------------------------------------- 基础工具

def log(step: str, msg: str) -> None:
    print(f"[{step}] {msg}", flush=True)


def fail(msg: str, code: int = 1) -> NoReturn:
    print(f"\n✘ {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def lab_root() -> Path:
    """定位仓库根：优先环境变量，否则从本文件向上找标记目录。

    找不到就报错，不再靠层数猜——猜错的代价是静默读到错误配置。
    """
    env = os.environ.get("SPATIAL_LAB_ROOT")
    if env:
        cand = Path(env).expanduser().resolve()
        if all((cand / m).exists() for m in _LAB_MARKERS):
            return cand
        fail(f"SPATIAL_LAB_ROOT 不是仓库根（缺 {', '.join(_LAB_MARKERS)}）：{cand}")

    for cand in (APP_DIR, *APP_DIR.parents):
        if all((cand / m).exists() for m in _LAB_MARKERS):
            return cand
    fail(f"无法从 {APP_DIR} 向上定位仓库根（需同时存在 {', '.join(_LAB_MARKERS)}）")


def nas_config_path() -> Path:
    return lab_root() / "outputs" / "catalog" / "nas_config.json"


def run(cmd: list[str], *, capture: bool = True, check: bool = True, cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE if capture else None, stderr=subprocess.STDOUT if capture else None, text=True, shell=False)
    out = (proc.stdout or "").strip() if capture else ""
    if check and proc.returncode != 0:
        fail(f"命令失败（{proc.returncode}）：{' '.join(cmd)}\n{out}")
    return out


def nas() -> tuple[str, str, int]:
    cfg = nas_config_path()
    if not cfg.is_file():
        fail(f"缺少 NAS 配置：{cfg}")
    data = json.loads(cfg.read_text(encoding="utf-8"))
    user, host = data.get("ssh_user"), data.get("ssh_host")
    if not user or not host:
        fail("nas_config.json 缺少 ssh_user / ssh_host")
    return user, host, int(data.get("ssh_port") or 22)


SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]


def ssh(cmd: str) -> str:
    user, host, port = nas()
    return run(["ssh", *SSH_OPTS, "-p", str(port), f"{user}@{host}", cmd])


def scp_down_up(paths: list[Path], remote_dir: str) -> None:
    user, host, port = nas()
    run(["scp", *SSH_OPTS, "-P", str(port), *[str(p) for p in paths], f"{user}@{host}:{remote_dir}"], capture=True)


def root_sh(script: str) -> str:
    """通过 NAS 上的一次性特权容器以 root 执行命令（b1ue 的 sudo 需要密码，docker 组等价 root）。"""
    return ssh(f"docker run --rm --privileged --pid=host -v /:/host {DOCKER_IMAGE} chroot /host /bin/sh -c {shlex.quote(script)}")


# ---------------------------------------------------------------- 版本号（Git Tag 单一真相源）

TAG_PREFIX = "v"
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _parse_semver(v: str) -> tuple[int, int, int]:
    return tuple(int(x) for x in v.split("."))  # type: ignore[return-value]


def latest_git_tag_version() -> str | None:
    """读取仓库内所有 vX.Y.Z Git Tag，返回语义版本最大者；非 Git 环境或无 Tag 返回 None。"""
    proc = subprocess.run(["git", "tag", "--list", f"{TAG_PREFIX}*"], cwd=str(lab_root()), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, shell=False)
    if proc.returncode != 0:
        return None
    versions = [n[len(TAG_PREFIX):] for raw in (proc.stdout or "").splitlines() if (n := raw.strip()).startswith(TAG_PREFIX) and _SEMVER_RE.fullmatch(n[len(TAG_PREFIX):])]
    return max(versions, key=_parse_semver) if versions else None


def git_tag_exists(tag_name: str) -> bool:
    proc = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag_name}"], cwd=str(lab_root()), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False)
    return proc.returncode == 0


def create_release_tag(v: str) -> str:
    """部署校验通过后给当前 HEAD 创建附注 Tag（vX.Y.Z），避免多余的版本号提交。"""
    tag = f"{TAG_PREFIX}{v}"
    if git_tag_exists(tag):
        fail(f"Git Tag 已存在：{tag}")
    if run(["git", "status", "--porcelain"], cwd=lab_root(), check=False):
        log("tag", f"⚠ 当前工作区有未提交修改，{tag} 将标记在当前 HEAD 上")
    run(["git", "tag", "-a", tag, "-m", f"Release {APP_ID} {tag}"], cwd=lab_root())
    return tag


def read_version() -> str:
    """取最新 Git Tag 与本地 VERSION 文件中的较大语义版本（平滑兼容历史 VERSION 基线）。"""
    cands = [v for v in (latest_git_tag_version(), VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.is_file() else "") if v and _SEMVER_RE.fullmatch(v)]
    if not cands:
        fail("未找到有效的 Git Tag (vX.Y.Z) 或 VERSION 文件")
    return max(cands, key=_parse_semver)


def bump_version(v: str, part: str) -> str:
    major, minor, patch = _parse_semver(v)
    return f"{major + 1}.0.0" if part == "major" else (f"{major}.{minor + 1}.0" if part == "minor" else f"{major}.{minor}.{patch + 1}")


def sync_version(v: str) -> list[str]:
    """可选：打包 .fpk 时将版本号写回本地 VERSION / manifest / package.json（app.py 运行期读 VERSION）。"""
    changed: list[str] = []

    def write(path: Path, text: str, name: str) -> None:
        if path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(name)

    write(VERSION_FILE, f"{v}\n", "VERSION")
    m2, n = re.subn(r"(?m)^version\s*=.*$", f"version               = {v}", MANIFEST.read_text(encoding="utf-8"))
    if n != 1:
        fail("manifest 里没找到唯一的 version 行")
    write(MANIFEST, m2, "manifest")
    pkg2, n3 = re.subn(r'(?m)^(\s*)"version": "\d+\.\d+\.\d+"', rf'\1"version": "{v}"', PKG_JSON.read_text(encoding="utf-8"), count=1)
    if n3 != 1:
        fail("package.json 版本号替换失败")
    write(PKG_JSON, pkg2, "package.json")
    return changed


# ---------------------------------------------------------------- 构建

def build_frontend() -> None:
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        fail("找不到 npm，无法构建前端")
    log("build", "npm run build")
    proc = subprocess.run(
        [npm, "run", "build"],
        cwd=str(FRONTEND),
        shell=(os.name == "nt"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    tail = "\n".join((proc.stdout or "").strip().splitlines()[-12:])
    print(tail, flush=True)
    if proc.returncode != 0:
        fail("前端构建失败")
    if not (STATIC_DIR / "index.html").is_file():
        fail(f"构建产物缺失：{STATIC_DIR / 'index.html'}")


def referenced_assets() -> set[str]:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return set(re.findall(r"assets/([A-Za-z0-9_.\-]+\.(?:js|css))", html))


def collect_assets() -> tuple[list[Path], list[str]]:
    """只保留 index.html 引用 + chunk 依赖闭包内的产物，历史 hash 文件就地删除。"""
    assets = STATIC_DIR / "assets"
    if not assets.is_dir():
        fail("构建产物缺少 assets 目录")
    files = {p.name: p for p in assets.iterdir() if p.suffix in {".js", ".css"} and p.is_file()}
    keep = {n for n in referenced_assets() if n in files}
    queue = [files[n] for n in keep]
    while queue:
        target = queue.pop()
        text = target.read_text(encoding="utf-8", errors="ignore")
        for name, path in files.items():
            if name not in keep and name in text:
                keep.add(name)
                queue.append(path)
    removed = sorted(set(files) - keep)
    for name in removed:
        files[name].unlink()
    return [files[n] for n in sorted(keep)], removed


# ---------------------------------------------------------------- 上传

def _is_skipped(rel_parts: tuple[str, ...]) -> bool:
    return any(part in SKIP_DIRS or part.startswith(".") for part in rel_parts)


def module_relpath(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def payload_bytes(path: Path) -> bytes:
    """上传到 Linux 前把 .py 的 CRLF 归一成 LF，避免跨平台行尾差异。"""
    data = path.read_bytes()
    if path.suffix == ".py":
        return data.replace(b"\r\n", b"\n")
    return data


def packages_root() -> Path:
    return lab_root() / "packages"


def local_modules() -> list[Path]:
    """递归枚举待发布的后端模块（含子包，跳过缓存与 static 目录）。"""
    mods = sorted((p for p in SERVER_DIR.rglob("*.py") if p.is_file() and not _is_skipped(p.relative_to(SERVER_DIR).parts)), key=lambda p: module_relpath(p, SERVER_DIR))
    if not mods:
        fail(f"后端模块目录为空：{SERVER_DIR}")
    empty = [module_relpath(p, SERVER_DIR) for p in mods if p.stat().st_size == 0]
    if empty:
        fail(f"存在空模块，拒绝发布：{', '.join(empty)}")
    return mods


def local_shared_packages() -> dict[str, list[Path]]:
    """自动发现并递归收集需随相册后端同步到 REMOTE_APP/server/ 的共享包。"""
    pkg_root = packages_root()
    if not pkg_root.is_dir():
        fail(f"缺少共享包目录：{pkg_root}")
    pkg_dirs = sorted(p for p in pkg_root.iterdir() if p.is_dir() and not _is_skipped((p.name,)) and (p / "__init__.py").is_file())
    if not pkg_dirs:
        fail(f"未发现任何共享包（需含 __init__.py）：{pkg_root}")
    out: dict[str, list[Path]] = {}
    for pkg_dir in pkg_dirs:
        files = sorted((p for p in pkg_dir.rglob("*.py") if p.is_file() and not _is_skipped(p.relative_to(pkg_dir).parts)), key=lambda p: module_relpath(p, pkg_dir))
        if not files:
            fail(f"共享包目录为空：{pkg_dir}")
        empty = [module_relpath(p, pkg_dir) for p in files if p.stat().st_size == 0]
        if empty:
            fail(f"共享包 {pkg_dir.name} 存在空模块，拒绝发布：{', '.join(empty)}")
        out[pkg_dir.name] = files
    return out


def _shared_pkg_relpath(path: Path, pkg: str, pkg_root: Path) -> str:
    candidate_dir = pkg_root / pkg
    try:
        return module_relpath(path, candidate_dir)
    except ValueError:
        parts = path.parts
        for idx in range(len(parts) - 1, -1, -1):
            if parts[idx] == pkg:
                return Path(*parts[idx + 1 :]).as_posix()
        return path.name


def build_payload_archive(
    keep: list[Path],
    mods: list[Path],
    shared_pkgs: dict[str, list[Path]],
    *,
    version: str | None = None,
) -> tuple[bytes, list[str]]:
    """把静态产物、后端模块（含子包）、共享包及远端 VERSION 打成单一 .tar.gz，保持 POSIX 路径与 0664 权限。"""
    buf = io.BytesIO()
    members: list[str] = []
    pkg_root = packages_root()
    now = int(time.time())

    def add_entry(arcname: str, data: bytes) -> None:
        assert "\\" not in arcname, f"归档路径含反斜杠：{arcname}"
        info = tarfile.TarInfo(name=arcname)
        info.size, info.mode, info.mtime = len(data), 0o664, now
        tf.addfile(info, io.BytesIO(data))
        members.append(arcname)

    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        index_html = STATIC_DIR / "index.html"
        if index_html.is_file():
            add_entry("spatial_album/static/index.html", payload_bytes(index_html))
        for p in keep:
            add_entry(f"spatial_album/static/assets/{p.name}", payload_bytes(p))
        for p in mods:
            rel = module_relpath(p, SERVER_DIR)
            add_entry(f"spatial_album/{rel}", payload_bytes(p))
        if version:
            add_entry("spatial_album/VERSION", f"{version.strip()}\n".encode("utf-8"))
        for pkg, files in sorted(shared_pkgs.items()):
            for p in files:
                rel = _shared_pkg_relpath(p, pkg, pkg_root)
                add_entry(f"{pkg}/{rel}", payload_bytes(p))

    return buf.getvalue(), members


def upload(keep: list[Path], mods: list[Path], *, version: str | None = None) -> None:
    shared_pkgs = local_shared_packages()
    shared_count = sum(len(v) for v in shared_pkgs.values())
    archive_bytes, members = build_payload_archive(keep, mods, shared_pkgs, version=version)
    static_count = sum(1 for m in members if m.startswith("spatial_album/static/"))
    log(
        "upload",
        f"打包 {len(members)} 项（静态 {static_count} · 后端 {len(mods)} · 共享包 {shared_count}）→ {REMOTE_APP}/server",
    )

    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
        tmp.write(archive_bytes)
        tmp_path = Path(tmp.name)

    try:
        scp_down_up([tmp_path], "/tmp/_spatial_album_payload.tar.gz")
    finally:
        tmp_path.unlink(missing_ok=True)

    root_sh(
        f"set -e; umask 0022; "
        f"mkdir -p {REMOTE_APP}/server {REMOTE_STATIC}/assets; "
        f"tar -xzf /tmp/_spatial_album_payload.tar.gz -C {REMOTE_APP}/server; "
        f"rm -f /tmp/_spatial_album_payload.tar.gz; find {REMOTE_APP}/server -type d -name __pycache__ -exec rm -rf {{}} +; echo uploaded"
    )


def _list_remote_py(remote_dir: str) -> set[str]:
    out = root_sh(
        f"cd {remote_dir} 2>/dev/null && find . -type f -name '*.py' | sed 's|^\\./||' | sort || true"
    )
    rels: set[str] = set()
    for ln in out.splitlines():
        rel = ln.strip()
        if rel.startswith("./"):
            rel = rel[2:]
        if not rel.endswith(".py"):
            continue
        if _is_skipped(PurePosixPath(rel).parts):
            continue
        rels.add(rel)
    return rels


def remote_module_names() -> set[str]:
    return _list_remote_py(REMOTE_SERVER)


def compare_shared_packages(*, strict: bool = True) -> None:
    """比对本地 packages/* 与远端 REMOTE_APP/server/* 的递归模块集合。"""
    step = "verify" if strict else "check"
    pkg_root = packages_root()
    for pkg, files in local_shared_packages().items():
        local = {module_relpath(p, pkg_root / pkg) for p in files}
        remote = _list_remote_py(f"{REMOTE_APP}/server/{pkg}")
        missing = sorted(local - remote)
        if missing:
            msg = f"远端共享包 {pkg} 缺少模块：{missing}（本地 {len(local)} / 远端 {len(remote)}）"
            if strict:
                fail(msg)
            log(step, "待上传 —— " + msg)
        else:
            log(step, f"共享包 {pkg} 一致：{len(local)} 个（本地 = 远端）")


def compare_modules(mods: list[Path], *, strict: bool = True) -> None:
    """比对本地与远端的模块集合（按 POSIX 相对路径）。strict=False 时只报告差异（用于 --check-only）。"""
    local = {module_relpath(p, SERVER_DIR) for p in mods}
    remote = remote_module_names()
    missing = sorted(local - remote)
    extra = sorted(remote - local)
    step = "verify" if strict else "check"

    if missing:
        msg = f"远端缺少模块：{missing}（本地 {len(local)} / 远端 {len(remote)}）"
        if strict:
            fail(msg)
        log(step, "待上传 —— " + msg)
    if extra:
        log(step, f"⚠ 远端存在本地没有的模块（不会自动删除，需人工确认）：{extra}")
    if not missing:
        log(step, f"模块集合一致：{len(local)} 个（本地 = 远端）")


def verify_remote_import() -> None:
    """在 NAS 上执行全包编译检查与真实 import：语法错、循环导入、漏传文件都会在这里暴露。

    必须在重启之前做：此时旧进程仍在内存里跑旧代码，导入失败只会让本次部署中止，
    不会把服务换成起不来的版本。
    """
    py = f"{REMOTE_DATA}/.venv/bin/python"
    probe = (
        f"cd {REMOTE_APP}/server && "
        f"PYTHONPATH=. SPATIAL_ALBUM_DATA_DIR=$(mktemp -d) timeout 60 {py} "
        f"-c 'import compileall, sys; "
        f"sys.exit(0 if compileall.compile_dir(\"spatial_album\", quiet=1, force=True) else 1)' && "
        f"PYTHONPATH=. SPATIAL_ALBUM_DATA_DIR=$(mktemp -d) timeout 60 {py} "
        f"-c 'import spatial_album.app'"
    )
    out = root_sh(
        f"if [ ! -x {py} ]; then echo NO_VENV; exit 0; fi; "
        f"out=$({probe} 2>&1) && echo IMPORT_OK || {{ printf '%s\\n' \"$out\" | tail -10; echo IMPORT_FAIL; }}"
    )
    if "NO_VENV" in out:
        log("verify", f"⚠ 未找到 {py}，跳过远端导入自检")
        return
    if "IMPORT_OK" not in out:
        fail(f"远端导入自检失败，已中止（未重启，旧进程仍在服务）：\n{out}")
    log("verify", "远端 compileall + import spatial_album.app 通过")


def cleanup_remote_assets(keep: list[Path]) -> list[str]:
    names = {p.name for p in keep} | referenced_assets()
    remote = root_sh(f"ls {REMOTE_STATIC}/assets").split()
    stale = sorted(n for n in remote if n not in names)
    if stale:
        root_sh("rm -f " + " ".join(f"{REMOTE_STATIC}/assets/{n}" for n in stale))
    return stale


# ---------------------------------------------------------------- 重启与校验

def restart_app() -> None:
    log("restart", f"appcenter-cli stop/start {APP_ID}")
    out = root_sh(f"{APPCENTER_CLI} stop {APP_ID} 2>&1 | tr '\\r' '\\n' | tail -2; "
                  f"{APPCENTER_CLI} start {APP_ID} 2>&1 | tr '\\r' '\\n' | tail -2")
    print("\n".join(l for l in out.splitlines() if l.strip()), flush=True)


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url: str, timeout: float = 6.0) -> tuple[int, str]:
    try:
        with _NO_PROXY_OPENER.open(url, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:
        return 0, ""


def wait_health(expect: str, timeout: float = 90.0) -> dict:
    _, host, _ = nas()
    url = f"http://{host}:{APP_PORT}/api/v1/health"
    deadline = time.time() + timeout
    last = "无响应"
    while time.time() < deadline:
        code, body = http_get(url)
        if code == 200 and body:
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                last = "健康接口返回非 JSON"
            else:
                if data.get("version") == expect:
                    return data
                last = f"版本仍是 {data.get('version')}（期望 {expect}）"
        else:
            last = f"HTTP {code}"
        time.sleep(2)
    fail(f"健康检查超时：{last}")


def verify_assets() -> None:
    _, host, _ = nas()
    html_code, html = http_get(f"http://{host}:{APP_PORT}/")
    if html_code != 200:
        fail(f"首页 HTTP {html_code}")
    missing = [n for n in referenced_assets() if f"assets/{n}" not in html]
    if missing:
        fail(f"首页未引用构建产物：{missing}")
    for name in sorted(referenced_assets()):
        code, _ = http_get(f"http://{host}:{APP_PORT}/assets/{name}", timeout=10)
        if code != 200:
            fail(f"资源不可访问：assets/{name} → HTTP {code}")
    log("verify", f"首页 200，{len(referenced_assets())} 个资源全部 200")


# ---------------------------------------------------------------- 开机自启

def install_autostart() -> None:
    unit = AUTOSTART_DIR / "fnos-apps-autostart.service"
    script = AUTOSTART_DIR / "fnos-apps-autostart.sh"
    for p in (unit, script):
        if not p.is_file():
            fail(f"缺少自启文件：{p}")
    log("autostart", "上传并安装 fnos-apps-autostart")
    scp_down_up([unit, script], "/tmp/")
    root_sh(
        "set -e; "
        "install -m 0755 /tmp/fnos-apps-autostart.sh /usr/local/sbin/fnos-apps-autostart; "
        "install -m 0644 /tmp/fnos-apps-autostart.service /etc/systemd/system/fnos-apps-autostart.service; "
        "rm -f /tmp/fnos-apps-autostart.sh /tmp/fnos-apps-autostart.service; "
        "systemctl daemon-reload; "
        "systemctl enable fnos-apps-autostart >/dev/null 2>&1; "
        "echo installed"
    )
    state = root_sh("systemctl is-enabled fnos-apps-autostart").strip()
    log("autostart", f"已安装，is-enabled={state}")


# ---------------------------------------------------------------- 主流程

def main() -> None:
    ap = argparse.ArgumentParser(description="空间相册一键部署（走 fnOS 应用中心）")
    ap.add_argument("--bump", choices=["patch", "minor", "major", "none"], default="patch", help="版本号递增方式，默认 patch")
    ap.add_argument("--no-tag", action="store_true", help="部署后不创建 Git Tag")
    ap.add_argument("--sync-files", action="store_true", help="顺带把版本号写回本地 VERSION/manifest/package.json（仅打 .fpk 时需要）")
    ap.add_argument("--skip-build", action="store_true", help="跳过前端构建（只发布后端）")
    ap.add_argument("--no-restart", action="store_true", help="只上传不重启应用")
    ap.add_argument("--check-only", action="store_true", help="只读检查：枚举模块、比对远端、试导入，不上传不重启")
    ap.add_argument("--install-autostart", action="store_true", help="同时安装/更新开机自启单元")
    args = ap.parse_args()

    started = time.time()
    mods = local_modules()
    log("check", f"仓库根 {lab_root()}")
    log("check", f"后端模块 {len(mods)} 个：{', '.join(module_relpath(p, SERVER_DIR) for p in mods)}")

    if args.check_only:
        compare_modules(mods, strict=False)
        compare_shared_packages(strict=False)
        verify_remote_import()
        log("check", "只读检查完成：未上传、未改版本号、未重启")
        return

    old = read_version()
    new = old if args.bump == "none" else bump_version(old, args.bump)
    will_tag = args.bump != "none" and not args.no_tag
    if will_tag and git_tag_exists(f"{TAG_PREFIX}{new}"):
        fail(f"目标 Git Tag 已存在：{TAG_PREFIX}{new}（可先检查 git tag 或使用 --bump none）")
    log("version", f"{old} → {new}（远端注入，不改脏本地文件）" if not args.sync_files else f"{old} → {new}")
    if args.sync_files:
        changed = sync_version(new)
        if changed:
            log("version", "已同步本地文件：" + "、".join(changed))

    if not args.skip_build:
        build_frontend()
        log("build", "构建完成")

    keep, pruned = collect_assets()
    if pruned:
        log("cleanup", f"本地清理历史产物 {len(pruned)} 个：{', '.join(pruned[:4])}" + ("…" if len(pruned) > 4 else ""))
    upload(keep, mods, version=new)
    compare_modules(mods)
    compare_shared_packages(strict=True)
    stale = cleanup_remote_assets(keep)
    log("cleanup", f"远端清理过期资源 {len(stale)} 个" if stale else "远端无过期资源")

    verify_remote_import()

    if args.no_restart:
        log("restart", "已跳过（--no-restart）")
    else:
        restart_app()
        data = wait_health(new)
        log("verify", f"health version={data.get('version')} data_dir={data.get('data_dir')}")
        verify_assets()

    if args.install_autostart:
        install_autostart()

    if will_tag:
        tag = create_release_tag(new)
        log("tag", f"已创建 Git Tag：{tag}（可用 git push origin {tag} 推送）")

    log("done", f"{new} 部署完成，用时 {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
