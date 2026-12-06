"""Date normalization and Chinese date label formatters (pure stdlib)."""

from __future__ import annotations

import re
from datetime import datetime

_EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-/](\d{1,2})[:\-/](\d{1,2})(?:[T\s]+(\d{1,2}:\d{2}:\d{2}))?"
)
_CN_PATH_DATE_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")
_COMPACT_NAME_DATE_RE = re.compile(
    r"(?:^|[^0-9])(19\d{2}|20\d{2})([01]\d)([0-3]\d)(?:[-_T ]?(\d{6}))?"
)


def normalize_photo_date(
    date_time: str | None,
    file_path: str | None = None,
    file_name: str | None = None,
    mtime_epoch: float | None = None,
) -> tuple[str, str, str]:
    """Return `(year_month, photo_day, sort_key)` from EXIF, folder/file patterns, or mtime."""
    dt = (date_time or "").strip()
    m = _EXIF_DT_RE.match(dt)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1970 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            t = m.group(4) or "00:00:00"
            return f"{y:04d}-{mo:02d}", f"{y:04d}-{mo:02d}-{d:02d}", f"{y:04d}-{mo:02d}-{d:02d}T{t}"

    for cand in (file_name or "", file_path or ""):
        cm = _CN_PATH_DATE_RE.search(cand)
        if cm:
            y, mo, d = int(cm.group(1)), int(cm.group(2)), int(cm.group(3))
            if 1970 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                pday = f"{y:04d}-{mo:02d}-{d:02d}"
                return f"{y:04d}-{mo:02d}", pday, f"{pday}T00:00:00"

        nm = _COMPACT_NAME_DATE_RE.search(cand)
        if nm:
            y, mo, d = int(nm.group(1)), int(nm.group(2)), int(nm.group(3))
            if 1970 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                rt = nm.group(4)
                t = f"{rt[0:2]}:{rt[2:4]}:{rt[4:6]}" if rt else "00:00:00"
                pday = f"{y:04d}-{mo:02d}-{d:02d}"
                return f"{y:04d}-{mo:02d}", pday, f"{pday}T{t}"

    if mtime_epoch:
        dobj = datetime.fromtimestamp(mtime_epoch)
        pday = dobj.strftime("%Y-%m-%d")
        return dobj.strftime("%Y-%m"), pday, dobj.strftime("%Y-%m-%dT%H:%M:%S")

    return "unknown", "unknown", "0000-00-00T00:00:00"


def format_date_label(photo_day: str) -> str:
    """Format `YYYY-MM-DD` as `YYYY年MM月DD日`, returning `未知日期` when unknown."""
    if not photo_day or photo_day == "unknown":
        return "未知日期"
    parts = photo_day.split("-")
    return f"{parts[0]}年{parts[1]}月{parts[2]}日" if len(parts) == 3 else photo_day


def format_month_label(year_month: str) -> str:
    """Format `YYYY-MM` as `YYYY年MM月`, returning `未知日期` when unknown."""
    if not year_month or year_month == "unknown":
        return "未知日期"
    parts = year_month.split("-")
    return f"{parts[0]}年{parts[1]}月" if len(parts) == 2 else year_month
