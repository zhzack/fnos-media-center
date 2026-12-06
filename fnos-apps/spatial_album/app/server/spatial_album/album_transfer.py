"""Cross-disk / cross-library photo & video transfer (move/copy with companions)."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from spatial_album.thumbs import LIVE_VIDEO_EXTS, RAW_EXTS


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def transfer_photos(
    store: Any,
    photo_ids: list[int],
    target_dir: str,
    *,
    mode: str = "move",
    register_target_library: bool = True,
    target_library_label: str = "",
    target_source_kind: str = "album",
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Move or copy selected photos/videos (plus paired RAW/Live companion) to another disk/folder."""
    clean_mode = "copy" if mode == "copy" else "move"
    dest_dir = Path(target_dir.strip()).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    writable, note = store._is_path_writable(dest_dir)
    if not writable:
        raise PermissionError(f"目标目录不可写 ({note}): {dest_dir}")

    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM photos WHERE photo_id IN ({','.join('?' for _ in photo_ids)})" if photo_ids else "SELECT * FROM photos WHERE 1=0",
            tuple(photo_ids),
        ).fetchall()

    target_lib_id: str | None = None
    for lib in store.list_libraries():
        lib_root = Path(lib["root_path"]).resolve()
        if dest_dir == lib_root or lib_root in dest_dir.parents:
            target_lib_id = lib["library_id"]
            break
    if target_lib_id is None and register_target_library:
        created = store.add_library(
            label=target_library_label.strip() or dest_dir.name,
            root_path=str(dest_dir),
            source_kind=target_source_kind,
        )
        target_lib_id = created["library_id"]

    transferred = 0
    errors: list[str] = []
    total = len(rows)
    now = _utc_now_iso()

    for idx, r in enumerate(rows):
        src = Path(r["file_path"])
        if progress_cb:
            progress_cb(idx, total, f"正在{'移动' if clean_mode == 'move' else '复制'} {src.name}...")
        if not src.is_file():
            errors.append(f"源文件不存在: {src.name}")
            continue
        dst = dest_dir / src.name
        if dst.exists():
            dst = dest_dir / f"{src.stem}_{r['photo_id']}{src.suffix}"
        try:
            if clean_mode == "move":
                shutil.move(str(src), str(dst))
            else:
                shutil.copy2(str(src), str(dst))

            for cand in src.parent.iterdir():
                if cand == src or not cand.is_file():
                    continue
                if cand.stem.lower() == src.stem.lower() and cand.suffix.lower() in (RAW_EXTS | LIVE_VIDEO_EXTS):
                    comp_dst = dest_dir / f"{dst.stem}{cand.suffix}"
                    if not comp_dst.exists():
                        if clean_mode == "move":
                            shutil.move(str(cand), str(comp_dst))
                        else:
                            shutil.copy2(str(cand), str(comp_dst))
                        if clean_mode == "move":
                            with store._lock, store._connect() as conn:
                                conn.execute(
                                    "UPDATE photos SET file_path = ?, file_dir = ?, library_id = COALESCE(?, library_id), updated_at = ? WHERE file_path = ?",
                                    (str(comp_dst), str(dest_dir), target_lib_id, now, str(cand)),
                                )

            if clean_mode == "move":
                with store._lock, store._connect() as conn:
                    conn.execute(
                        "UPDATE photos SET file_path = ?, file_dir = ?, library_id = COALESCE(?, library_id), updated_at = ? WHERE photo_id = ?",
                        (str(dst), str(dest_dir), target_lib_id, now, r["photo_id"]),
                    )
            transferred += 1
        except Exception as exc:
            errors.append(f"{src.name}: {exc}")

    if clean_mode == "copy" and target_lib_id and transferred > 0:
        store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)

    return {
        "mode": clean_mode,
        "target_dir": str(dest_dir),
        "target_library_id": target_lib_id,
        "transferred": transferred,
        "total": total,
        "errors": errors,
    }
