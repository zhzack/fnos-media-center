"""命令行入口：`python -m spatial_album.library <audit|plan|apply|verify|run>`。

设计成不依赖 FastAPI/requests：`audit`/`plan`/`apply`/`verify` 只用标准库，
SSH 上去或 cron 里直接跑都行。真正刮削那步走 HTTP（需要网络与会话配置）。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

from spatial_album.platform.db import open_sqlite

from .apply import apply_plan
from .model import Plan, data_dir_default, load_config, plans_dir
from .planner import plan_inbox, plan_jav_reconcile
from .verify import audit_library, repair_watch_paths, verify_library


def _db_path(explicit: str) -> Path:
    return Path(explicit) if explicit else data_dir_default() / "album_app.db"


def _libraries(db_path: Path) -> list[dict[str, Any]]:
    if not db_path.is_file():
        return []
    conn = open_sqlite(db_path, timeout=20.0)
    try:
        return [dict(row) for row in conn.execute("SELECT library_id, label, root_path, category FROM movie_libraries")]
    finally:
        conn.close()


def _root_of(db_path: Path, library_id: str) -> str:
    for lib in _libraries(db_path):
        if str(lib.get("library_id")) == library_id:
            return str(lib.get("root_path") or "")
    return ""


def _print(obj: Any) -> None:
    json.dump(obj, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def _save_plan(data_dir: Path, plan: Plan) -> Path:
    folder = plans_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{plan.plan_id}.json"
    path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _load_plan(target: str, data_dir: Path) -> Plan:
    path = Path(target)
    if not path.is_file():
        path = plans_dir(data_dir) / f"{target}.json"
    if not path.is_file():
        raise SystemExit(f"计划不存在：{target}")
    return Plan.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _summarize(plan: Plan) -> dict[str, Any]:
    return {
        "plan_id": plan.plan_id,
        "mode": plan.mode,
        "library_id": plan.library_id,
        "root": plan.root,
        "counts": plan.counts(),
        "payload_mb": round(plan.payload_bytes() / 1024 / 1024, 1),
        "notes": plan.notes,
        "actions": [a.to_dict() for a in plan.actions],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spatial_album.library", description="媒体库目录整理")
    parser.add_argument("--data-dir", default=str(data_dir_default()))
    parser.add_argument("--db", default="")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="列出库与整理配置")
    p_audit = sub.add_parser("audit", help="只读审计")
    p_plan = sub.add_parser("plan", help="生成计划（只读）")
    p_apply = sub.add_parser("apply", help="执行计划")
    p_verify = sub.add_parser("verify", help="校验库与磁盘一致性")
    p_run = sub.add_parser("run", help="plan + apply 一步到位")
    p_repair = sub.add_parser("repair-watch", help="修正历史进度里失效的文件路径")
    p_repair.add_argument("--library-id", default="")
    for item in (p_audit, p_plan, p_verify, p_run):
        item.add_argument("--library-id", default="")
        item.add_argument("--root", default="")
        item.add_argument("--mode", default="reconcile", choices=["reconcile", "inbox"])
    p_apply.add_argument("--plan", required=True, help="plan_id 或计划 JSON 路径")
    p_apply.add_argument("--force", action="store_true", help="保留兼容：执行前不再确认")

    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir)
    db_path = _db_path(args.db)
    cfg = load_config(data_dir)
    if not cfg.get("quarantine_dir"):
        cfg["quarantine_dir"] = str(data_dir / "library_quarantine")
    if not cfg.get("backup_dir"):
        cfg["backup_dir"] = str(data_dir / "library_backup")

    if args.cmd == "status":
        _print({"config": cfg, "data_dir": str(data_dir), "db": str(db_path), "libraries": _libraries(db_path)})
        return 0

    if args.cmd == "repair-watch":
        _print(repair_watch_paths(db_path, args.library_id or cfg.get("default_jav_library_id") or ""))
        return 0

    if args.cmd in ("audit", "plan", "verify", "run"):
        library_id = args.library_id or cfg.get("default_jav_library_id") or ""
        root = args.root or _root_of(db_path, library_id)
        if not root:
            raise SystemExit("需要 --root 或已知的 --library-id")
        if args.cmd == "audit":
            _print({**audit_library(root, ad_max_bytes=int(cfg.get("ad_max_bytes") or 0)), "library_id": library_id})
            return 0
        if args.cmd == "verify":
            _print(verify_library(db_path, library_id, root))
            return 0
        plan = (
            plan_inbox(cfg, library_roots={lib["library_id"]: lib["root_path"] for lib in _libraries(db_path)}, libraries=_libraries(db_path))
            if args.mode == "inbox"
            else plan_jav_reconcile(root, library_id=library_id, cfg=cfg)
        )
        plan.library_id = library_id
        path = _save_plan(data_dir, plan)
        if args.cmd == "plan":
            _print({**_summarize(plan), "saved": str(path)})
            return 0
        report = apply_plan(
            plan,
            db_path=db_path,
            backup_dir=cfg.get("backup_dir"),
            quarantine_dir=cfg.get("quarantine_dir"),
            prune_under=root if args.mode == "reconcile" else None,
        )
        _print({"plan": _summarize(plan)["counts"], "report": report, "saved": str(path)})
        return 0

    if args.cmd == "apply":
        plan = _load_plan(args.plan, data_dir)
        report = apply_plan(
            plan,
            db_path=db_path,
            backup_dir=cfg.get("backup_dir"),
            quarantine_dir=cfg.get("quarantine_dir"),
            prune_under=plan.root if plan.mode == "reconcile" else None,
        )
        _print(report)
        return 0

    parser.error(f"未知命令：{args.cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
