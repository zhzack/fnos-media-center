"""媒体库整理域的数据结构、配置读写与常量。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

VIDEO_EXTS = frozenset(
    {".mp4", ".mkv", ".avi", ".wmv", ".mov", ".m4v", ".ts", ".m2ts", ".webm", ".rmvb", ".flv", ".iso", ".mpg", ".mpeg"}
)
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp"})
SUB_EXTS = frozenset({".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup"})
JUNK_EXTS = frozenset(
    {".apk", ".rar", ".zip", ".7z", ".txt", ".url", ".html", ".htm", ".exe", ".lnk", ".torrent", ".ini", ".pdf", ".chm"}
)
# 下载器/浏览器留下的"还没写完"的控制文件后缀；命中即认定未完成。
CONTROL_SUFFIXES = (
    ".aria2", ".part", ".!qb", ".crdownload", ".downloading", ".filepart",
    ".td", ".dl", ".partial", ".tmp", ".!ut", ".bundle",
)
SKIP_DIR_NAMES = frozenset(
    {
        "System Volume Information", "@eaDir", "#recycle", "$RECYCLE.BIN", "lost+found",
        ".spatial_album_trash", ".migrate_backup", ".library_quarantine", ".@#local", ".Trash",
    }
)

# 广告/引流文件名特征（JAV 发布包里常见）；只在"体积远小于正片"时才判广告。
AD_KEYWORDS = (
    "直播", "平台推荐", "地址获取", "地址收藏", "最新地址", "最新位址", "社區最新情報",
    "社区最新情报", "游戏大全", "色中色", "sexinsex", "996gg", "收藏不迷路", "高清影视之家",
    "免费观看", "扫码", "加微信", "福利视频",
)

DEFAULT_MIN_VIDEO_BYTES = 20 * 1024 * 1024  # 小于 20MB 的"视频"不可能是正片
DEFAULT_AD_MAX_BYTES = 300 * 1024 * 1024   # 命中广告关键词且小于 300MB → 隔离
DEFAULT_SETTLE_SECONDS = 180               # 写入静置多久才认为传完


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat(timespec="seconds")


def data_dir_default() -> Path:
    return Path(os.environ.get("SPATIAL_ALBUM_DATA", "/vol1/@appdata/spatial_album"))


def config_path(data_dir: Path | str | None = None) -> Path:
    base = Path(data_dir) if data_dir else data_dir_default()
    return base / "library_organize.json"


def plans_dir(data_dir: Path | str | None = None) -> Path:
    base = Path(data_dir) if data_dir else data_dir_default()
    return base / "library_plans"


def default_config(data_dir: Path | str | None = None) -> dict[str, Any]:
    base = Path(data_dir) if data_dir else data_dir_default()
    return {
        "enabled": False,
        "interval_seconds": 300,
        "settle_seconds": DEFAULT_SETTLE_SECONDS,
        "min_video_bytes": DEFAULT_MIN_VIDEO_BYTES,
        "ad_max_bytes": DEFAULT_AD_MAX_BYTES,
        "check_open_files": True,
        "inboxes": [],
        "quarantine_dir": str(base / "library_quarantine"),
        "backup_dir": str(base / "library_backup"),
        "default_jav_library_id": "",
        "default_movie_library_id": "",
        "default_series_library_id": "",
        "default_anime_library_id": "",
        "last_inbox_run_at": "",
        "last_reconcile_at": "",
    }


def load_config(data_dir: Path | str | None = None) -> dict[str, Any]:
    cfg = default_config(data_dir)
    path = config_path(data_dir)
    if not path.is_file():
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in cfg:
                cfg[key] = value
    return cfg


def save_config(data_dir: Path | str | None, cfg: dict[str, Any]) -> dict[str, Any]:
    """局部更新：以现有配置为底，只覆盖传进来的键（避免 PUT 漏字段把配置清空）。"""
    base = Path(data_dir) if data_dir else data_dir_default()
    base.mkdir(parents=True, exist_ok=True)
    merged = load_config(base)
    for key, value in (cfg or {}).items():
        if key in merged:
            merged[key] = value
    config_path(base).write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


@dataclass
class Action:
    """一条待执行动作。`op` 决定执行器怎么处理。"""

    op: str                     # move | rename | adopt | ingest | quarantine | hold | skip
    src: str
    dst: str = ""
    reason: str = ""
    code: str = ""
    series: str = ""
    movie_id: int = 0
    size: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op,
            "src": self.src,
            "dst": self.dst,
            "reason": self.reason,
            "code": self.code,
            "series": self.series,
            "movie_id": self.movie_id,
            "size": self.size,
            "meta": self.meta,
        }


@dataclass
class Plan:
    """一次 plan 的产物，可落盘后用 plan_id 单独 apply。"""

    plan_id: str
    mode: str                       # reconcile | inbox
    library_id: str = ""
    root: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    actions: list[Action] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for act in self.actions:
            out[act.op] = out.get(act.op, 0) + 1
        return out

    def payload_bytes(self) -> int:
        return sum(a.size for a in self.actions if a.op in ("move", "rename", "adopt", "ingest", "quarantine"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "mode": self.mode,
            "library_id": self.library_id,
            "root": self.root,
            "created_at": self.created_at,
            "counts": self.counts(),
            "payload_bytes": self.payload_bytes(),
            "notes": self.notes,
            "actions": [a.to_dict() for a in self.actions],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Plan":
        plan = cls(
            plan_id=str(raw.get("plan_id") or ""),
            mode=str(raw.get("mode") or ""),
            library_id=str(raw.get("library_id") or ""),
            root=str(raw.get("root") or ""),
            created_at=str(raw.get("created_at") or utc_now_iso()),
        )
        plan.notes = [str(n) for n in raw.get("notes") or []]
        for item in raw.get("actions") or []:
            if not isinstance(item, dict):
                continue
            plan.actions.append(
                Action(
                    op=str(item.get("op") or ""),
                    src=str(item.get("src") or ""),
                    dst=str(item.get("dst") or ""),
                    reason=str(item.get("reason") or ""),
                    code=str(item.get("code") or ""),
                    series=str(item.get("series") or ""),
                    movie_id=int(item.get("movie_id") or 0),
                    size=int(item.get("size") or 0),
                    meta=dict(item.get("meta") or {}),
                )
            )
        return plan
