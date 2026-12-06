"""Host disk discovery, directory browsing, and SMB/NFS/bind mount lifecycle for AlbumStore."""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IGNORED_DIR_NAMES = {
    "@eaDir",
    "#recycle",
    "$RECYCLE.BIN",
    "System Volume Information",
    ".spatial_album_trash",
    ".@#local",
    ".Trash",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def list_system_disks() -> list[dict[str, Any]]:
    """List real mounted physical and volume disks on the host."""
    disks: list[dict[str, Any]] = []
    seen_mounts: set[str] = set()

    proc_mounts = Path("/proc/mounts")
    if proc_mounts.is_file():
        try:
            lines = proc_mounts.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines:
                parts = line.split()
                if len(parts) >= 3:
                    dev = parts[0]
                    mnt = parts[1].replace("\\040", " ")
                    fstype = parts[2]
                    if fstype in (
                        "proc", "sysfs", "devpts", "tmpfs", "securityfs", "cgroup",
                        "cgroup2", "pstore", "bpf", "autofs", "mqueue", "tracefs",
                        "hugetlbfs", "configfs", "overlay", "squashfs",
                    ):
                        continue
                    if mnt in seen_mounts:
                        continue
                    if not (
                        mnt.startswith("/vol")
                        or mnt.startswith("/media")
                        or mnt.startswith("/mnt")
                        or mnt == "/"
                        or mnt.startswith("/fs")
                    ):
                        continue
                    p = Path(mnt)
                    if not p.is_dir():
                        continue
                    try:
                        du = shutil.disk_usage(mnt)
                        seen_mounts.add(mnt)
                        model = p.name if mnt.startswith("/vol00/") else mnt.lstrip("/")
                        disks.append({
                            "device": dev,
                            "mount_point": mnt,
                            "fs_type": fstype,
                            "label": model or "系统根卷 (/)",
                            "total_bytes": du.total,
                            "used_bytes": du.used,
                            "free_bytes": du.free,
                            "percent_used": round((du.used / du.total) * 100, 1) if du.total > 0 else 0,
                            "writable": os.access(mnt, os.W_OK),
                        })
                    except OSError:
                        continue
        except Exception:
            pass
    else:
        for letter in "CDEFG":
            root = f"{letter}:\\"
            p = Path(root)
            if p.is_dir():
                try:
                    du = shutil.disk_usage(root)
                    disks.append({
                        "device": root,
                        "mount_point": root,
                        "fs_type": "NTFS",
                        "label": f"本地磁盘 ({letter}:)",
                        "total_bytes": du.total,
                        "used_bytes": du.used,
                        "free_bytes": du.free,
                        "percent_used": round((du.used / du.total) * 100, 1) if du.total > 0 else 0,
                        "writable": True,
                    })
                except OSError:
                    pass
    return disks


def browse_directory(store: Any, target_path: str | None = None) -> dict[str, Any]:
    """List subdirectories of target_path for visual folder picker."""
    if not target_path:
        disks = store.list_system_disks()
        items = []
        for d in disks:
            items.append({
                "name": d["label"],
                "path": d["mount_point"],
                "is_dir": True,
                "has_children": True,
                "writable": d.get("writable", True),
                "is_disk_root": True,
            })
        return {"current_path": "", "parent_path": "", "folders": items}

    p = Path(target_path).resolve()
    if not p.is_dir():
        raise FileNotFoundError(f"目录不存在或无访问权限: {target_path}")

    parent_path = str(p.parent) if p.parent != p else ""
    folders = []
    try:
        for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if not child.is_dir():
                continue
            cname = child.name
            if cname.startswith(".") or cname in IGNORED_DIR_NAMES:
                continue
            has_sub = False
            try:
                for sub in child.iterdir():
                    if sub.is_dir() and not sub.name.startswith("."):
                        has_sub = True
                        break
            except OSError:
                pass
            folders.append({
                "name": cname,
                "path": str(child),
                "is_dir": True,
                "has_children": has_sub,
                "writable": os.access(str(child), os.W_OK),
                "is_disk_root": False,
            })
    except OSError as exc:
        raise PermissionError(f"读取目录失败: {exc}") from exc

    return {
        "current_path": str(p),
        "parent_path": parent_path,
        "folders": folders,
        "writable": os.access(str(p), os.W_OK),
    }


def list_mounts(store: Any) -> list[dict[str, Any]]:
    """List all configured network and disk mounts with active status."""
    with store._lock, store._connect() as conn:
        rows = conn.execute("SELECT * FROM mounts ORDER BY created_at DESC").fetchall()
    mounts = []
    for r in rows:
        d = dict(r)
        mp = Path(d["mount_point"])
        is_mounted = mp.is_dir() and os.path.ismount(str(mp))
        du_info = {}
        if is_mounted:
            try:
                du = shutil.disk_usage(str(mp))
                du_info = {
                    "total_bytes": du.total,
                    "used_bytes": du.used,
                    "free_bytes": du.free,
                    "percent_used": round((du.used / du.total) * 100, 1) if du.total > 0 else 0,
                }
            except OSError:
                pass
        d["is_mounted"] = is_mounted
        d["disk_usage"] = du_info
        if d.get("password"):
            d["password"] = "******"
        mounts.append(d)
    return mounts


def get_mount(store: Any, mount_id: str) -> dict[str, Any] | None:
    mounts = [m for m in store.list_mounts() if m["mount_id"] == mount_id]
    return mounts[0] if mounts else None


def create_mount(
    store: Any,
    *,
    label: str,
    mount_type: str,
    remote_target: str,
    username: str = "",
    password: str = "",
    options: str = "",
    auto_mount: bool = True,
    perform_mount_now: bool = True,
) -> dict[str, Any]:
    mount_id = f"mnt_{uuid.uuid4().hex[:8]}"
    mount_point = store.mounts_dir / mount_id
    mount_point.mkdir(parents=True, exist_ok=True)
    now = _utc_now_iso()

    with store._lock, store._connect() as conn:
        conn.execute(
            """
            INSERT INTO mounts (
                mount_id, label, mount_type, remote_target, mount_point,
                username, password, options, status, error_msg, auto_mount,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unmounted', '', ?, ?, ?)
            """,
            (
                mount_id, label.strip() or mount_id, mount_type.strip().lower(),
                remote_target.strip(), str(mount_point),
                username.strip(), password, options.strip(),
                1 if auto_mount else 0, now, now,
            ),
        )

    if perform_mount_now:
        try:
            return store.mount_target(mount_id)
        except Exception:
            pass

    return store.get_mount(mount_id) or {"mount_id": mount_id}


def update_mount(
    store: Any,
    mount_id: str,
    *,
    label: str | None = None,
    mount_type: str | None = None,
    remote_target: str | None = None,
    username: str | None = None,
    password: str | None = None,
    options: str | None = None,
    auto_mount: bool | None = None,
    remount: bool = False,
) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f"未找到挂载配置: {mount_id}")
        new_label = row["label"] if label is None else (label.strip() or row["label"])
        new_type = row["mount_type"] if mount_type is None else mount_type.strip().lower()
        new_target = row["remote_target"] if remote_target is None else remote_target.strip()
        new_user = row["username"] if username is None else username.strip()
        new_pass = row["password"] if password is None or password == "__KEEP__" else password
        new_opts = row["options"] if options is None else options.strip()
        new_auto = row["auto_mount"] if auto_mount is None else (1 if auto_mount else 0)
        now = _utc_now_iso()
        conn.execute(
            """
            UPDATE mounts
            SET label = ?, mount_type = ?, remote_target = ?, username = ?, password = ?,
                options = ?, auto_mount = ?, updated_at = ?
            WHERE mount_id = ?
            """,
            (new_label, new_type, new_target, new_user, new_pass, new_opts, new_auto, now, mount_id),
        )
    if remount:
        try:
            store.unmount_target(mount_id)
        except Exception:
            pass
        try:
            return store.mount_target(mount_id)
        except Exception:
            pass
    return store.get_mount(mount_id) or {"mount_id": mount_id}


def mount_target(store: Any, mount_id: str) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
        if not row:
            raise ValueError(f"未找到挂载配置: {mount_id}")
        m = dict(row)

    mp = Path(m["mount_point"])
    mp.mkdir(parents=True, exist_ok=True)
    if os.path.ismount(str(mp)):
        with store._lock, store._connect() as conn:
            conn.execute(
                "UPDATE mounts SET status = 'mounted', error_msg = '', updated_at = ? WHERE mount_id = ?",
                (_utc_now_iso(), mount_id),
            )
        return store.get_mount(mount_id) or m

    mtype = m["mount_type"].lower()
    target = m["remote_target"].strip()
    opts = m.get("options", "").strip()

    cmd: list[str] = []
    if mtype == "smb":
        if target.startswith("smb://"):
            target = "//" + target[len("smb://"):]
        opt_list = ["iocharset=utf8"]
        if m.get("username"):
            opt_list.append(f"username={m['username']}")
        else:
            opt_list.append("guest")
        if m.get("password"):
            opt_list.append(f"password={m['password']}")
        if opts:
            opt_list.append(opts)
        cmd = ["mount", "-t", "cifs", target, str(mp), "-o", ",".join(opt_list)]
    elif mtype == "nfs":
        opt_list = ["nolock"]
        if opts:
            opt_list.append(opts)
        cmd = ["mount", "-t", "nfs", target, str(mp), "-o", ",".join(opt_list)]
    elif mtype == "local_bind":
        cmd = ["mount", "--bind", target, str(mp)]
    else:
        raise ValueError(f"不支持的挂载类型: {mtype}")

    status = "unmounted"
    error_msg = ""
    try:
        full_cmd = ["sudo"] + cmd if os.name != "nt" else cmd
        res = subprocess.run(full_cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0 and os.path.ismount(str(mp)):
            status = "mounted"
            error_msg = ""
        else:
            status = "error"
            error_msg = (res.stderr or res.stdout or f"挂载退出码 {res.returncode}").strip()
    except Exception as exc:
        status = "error"
        error_msg = str(exc)

    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE mounts SET status = ?, error_msg = ?, updated_at = ? WHERE mount_id = ?",
            (status, error_msg, _utc_now_iso(), mount_id),
        )

    if status == "error":
        raise RuntimeError(f"挂载失败: {error_msg}")

    return store.get_mount(mount_id) or m


def unmount_target(store: Any, mount_id: str) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
        if not row:
            raise ValueError(f"未找到挂载配置: {mount_id}")
        m = dict(row)

    mp = Path(m["mount_point"])
    error_msg = ""
    if os.path.ismount(str(mp)):
        cmd = ["sudo", "umount", "-l", str(mp)] if os.name != "nt" else ["umount", str(mp)]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if res.returncode != 0:
                error_msg = (res.stderr or res.stdout).strip()
        except Exception as exc:
            error_msg = str(exc)

    status = "error" if error_msg else "unmounted"
    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE mounts SET status = ?, error_msg = ?, updated_at = ? WHERE mount_id = ?",
            (status, error_msg, _utc_now_iso(), mount_id),
        )

    if status == "error":
        raise RuntimeError(f"卸载失败: {error_msg}")

    return store.get_mount(mount_id) or m


def delete_mount(store: Any, mount_id: str) -> bool:
    try:
        store.unmount_target(mount_id)
    except Exception:
        pass

    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT mount_point FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
        if row:
            mp = Path(row["mount_point"])
            try:
                if mp.is_dir() and not os.path.ismount(str(mp)):
                    mp.rmdir()
            except OSError:
                pass
        cur = conn.execute("DELETE FROM mounts WHERE mount_id = ?", (mount_id,))
        return cur.rowcount > 0


def add_mount_as_library(store: Any, mount_id: str, label: str | None = None) -> dict[str, Any]:
    m = store.get_mount(mount_id)
    if not m:
        raise ValueError(f"未找到挂载配置: {mount_id}")
    lib_label = label or m["label"]
    return store.add_library(label=lib_label, root_path=m["mount_point"])


def remount_saved_mounts(store: Any) -> None:
    """On startup, attempt to remount active auto_mount mounts."""
    try:
        with store._lock, store._connect() as conn:
            rows = conn.execute("SELECT mount_id FROM mounts WHERE auto_mount = 1").fetchall()
            for r in rows:
                try:
                    store.mount_target(str(r["mount_id"]))
                except Exception:
                    pass
    except Exception:
        pass
