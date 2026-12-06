#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
影视与番号视频智能整理与刮削任务管理器 (Organize & Scrape Task Manager)
负责管理后台整理/刮削子进程、实时捕获输出日志、跟踪百分比进度、记录运行台账与持久化存储。
"""

import os
import sys
import time
import json
import threading
import subprocess
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORY_DIR = os.path.join(SCRIPT_DIR, "history")
TASKS_FILE = os.path.join(HISTORY_DIR, "organize_tasks.json")


class OrganizeTaskManager:
    _lock = threading.Lock()
    _active_task: Optional[Dict[str, Any]] = None
    _tasks_history: List[Dict[str, Any]] = []

    @classmethod
    def init(cls):
        """初始化管理器并载入历史任务"""
        os.makedirs(HISTORY_DIR, exist_ok=True)
        if os.path.exists(TASKS_FILE):
            try:
                with open(TASKS_FILE, "r", encoding="utf-8") as f:
                    cls._tasks_history = json.load(f)
            except Exception:
                cls._tasks_history = []

    @classmethod
    def _save_history(cls):
        """保存历史任务到 JSON"""
        try:
            with open(TASKS_FILE, "w", encoding="utf-8") as f:
                json.dump(cls._tasks_history[-50:], f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"保存整理任务历史失败: {e}")

    @classmethod
    def get_state(cls) -> Dict[str, Any]:
        """获取当前活跃任务与历史记录摘要"""
        with cls._lock:
            active = None
            if cls._active_task:
                # 复制一份浅拷贝，防止并发修改
                active = dict(cls._active_task)
                # 限制日志返回条数，避免数据过大
                active["logs"] = active.get("logs", [])[-60:]

            history_summary = []
            for t in reversed(cls._tasks_history[-30:]):
                item = dict(t)
                item["logs"] = item.get("logs", [])[-20:]
                history_summary.append(item)

            return {
                "active_task": active,
                "history": history_summary
            }

    @classmethod
    def get_task_logs(cls, task_id: str) -> Optional[Dict[str, Any]]:
        """获取指定任务的全部日志与详情"""
        with cls._lock:
            if cls._active_task and cls._active_task.get("task_id") == task_id:
                return dict(cls._active_task)

            for t in cls._tasks_history:
                if t.get("task_id") == task_id:
                    return dict(t)
        return None

    @classmethod
    def start_task(
        cls,
        target_dir: str,
        category: str = "movie",
        action: str = "all",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        启动新的整理与刮削任务
        category: 'movie' (常规电影) | 'jav' (番号视频)
        action: 'all' (整理+刮削) | 'organize' (仅整理) | 'scrape' (仅刮削)
        """
        with cls._lock:
            if cls._active_task and cls._active_task.get("status") == "running":
                return {
                    "success": False,
                    "error": f"已有正在运行的整理刮削任务 (ID: {cls._active_task['task_id']})，请等待其执行完毕！",
                    "task_id": cls._active_task['task_id']
                }

            task_id = f"task_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{int(time.time()*1000)%1000:03d}"
            base_desc = "视频整理与元数据刮削" if action == "all" else ("视频目录规范化整理" if action == "organize" else "元数据与海报刮削")
            action_desc = f"[预演] {base_desc}" if dry_run else base_desc
            cat_desc = "常规电影" if category == "movie" else "番号影片"

            task: Dict[str, Any] = {
                "task_id": task_id,
                "target_dir": target_dir,
                "category": category,
                "category_desc": cat_desc,
                "action": action,
                "dry_run": bool(dry_run),
                "action_desc": action_desc,
                "status": "running",
                "progress": 5,
                "step": "准备启动任务环境...",
                "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "end_time": None,
                "duration_sec": 0,
                "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] 任务创建成功: {cat_desc} {action_desc} -> {target_dir}"],
                "stats": {"organized": 0, "scraped": 0, "failed": 0},
                "error": None
            }

            cls._active_task = task

        # 后台线程执行
        thread = threading.Thread(target=cls._run_worker, args=(task,), daemon=True)
        thread.start()

        return {
            "success": True,
            "task_id": task_id,
            "message": f"已在后台启动【{target_dir}】的{cat_desc}{action_desc}任务！"
        }

    @classmethod
    def start_cron_task(cls, mode: str = "all", hide_jav: bool = False) -> Dict[str, Any]:
        """自动联动飞牛影视全库目录并按分类执行批量整理与刮削（对应 cron_organize_and_scrape.sh）。"""
        import feiniu_reader

        eff_mode = "movie" if (hide_jav and mode == "all") else mode
        if hide_jav and eff_mode == "jav":
            return {"success": False, "error": "当前已开启隐藏 JAV 内容"}

        targets: List[Tuple[str, str]] = []
        if eff_mode in ("all", "movie"):
            m_dirs = feiniu_reader.get_configured_directories(category="movie", existing_only=True)
            if not m_dirs and os.path.isdir("/vol00/ST1000NM0033-9ZM173/电影"):
                m_dirs = ["/vol00/ST1000NM0033-9ZM173/电影"]
            targets.extend((d, "movie") for d in m_dirs)

        if not hide_jav and eff_mode in ("all", "jav"):
            j_dirs = feiniu_reader.get_configured_directories(category="jav", existing_only=True)
            if not j_dirs and os.path.isdir("/vol00/Hitachi HDS721050CLA362"):
                j_dirs = ["/vol00/Hitachi HDS721050CLA362"]
            for jd in j_dirs:
                low = jd.lower()
                if any(k in low for k in ("动漫", "anime", "wdc wd5000aakx-603ca0")):
                    continue
                targets.append((jd, "jav"))

        if not targets:
            return {"success": False, "error": "未检测到可执行的飞牛媒体库目录"}

        with cls._lock:
            if cls._active_task and cls._active_task.get("status") == "running":
                return {
                    "success": False,
                    "error": f"已有正在运行的整理刮削任务 (ID: {cls._active_task['task_id']})，请等待其执行完毕！",
                    "task_id": cls._active_task["task_id"],
                }

            task_id = f"cron_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{int(time.time()*1000)%1000:03d}"
            mode_label = {"all": "全库定时计划流", "movie": "电影库计划流", "jav": "JAV库计划流"}.get(eff_mode, "全库计划流")
            task: Dict[str, Any] = {
                "task_id": task_id,
                "target_dir": ", ".join(d for d, _ in targets),
                "category": "movie" if eff_mode == "movie" else ("jav" if eff_mode == "jav" else "mixed"),
                "category_desc": mode_label,
                "action": "cron",
                "action_desc": f"多库联动整理与刮削 ({len(targets)} 个目录)",
                "dry_run": False,
                "targets": targets,
                "status": "running",
                "progress": 5,
                "step": f"准备处理 {len(targets)} 个飞牛媒体库...",
                "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "end_time": None,
                "duration_sec": 0,
                "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] 已发现 {len(targets)} 个媒体库目录"],
                "stats": {"organized": 0, "scraped": 0, "failed": 0},
                "error": None,
            }
            cls._active_task = task

        threading.Thread(target=cls._run_cron_worker, args=(task,), daemon=True).start()
        return {
            "success": True,
            "task_id": task_id,
            "message": f"已启动「{mode_label}」，共 {len(targets)} 个目录在后台依次整理刮削！",
        }

    @classmethod
    def _run_cron_worker(cls, task: Dict[str, Any]):
        start_ts = time.time()
        task_id = task["task_id"]
        targets = task.get("targets") or []

        def append_log(line: str, step: Optional[str] = None, progress: Optional[int] = None):
            line_str = line.strip()
            if not line_str:
                return
            with cls._lock:
                if task.get("task_id") == task_id:
                    task["logs"].append(line_str)
                    if len(task["logs"]) > 300:
                        task["logs"] = task["logs"][-300:]
                    if step:
                        task["step"] = step
                    if progress is not None:
                        task["progress"] = min(progress, 99)
                    task["duration_sec"] = int(time.time() - start_ts)

        try:
            python_bin = sys.executable
            tot = max(1, len(targets))
            for idx, (target_dir, cat) in enumerate(targets):
                base_pct = int((idx / tot) * 85) + 5
                append_log(f"📁 [{idx + 1}/{tot}] 开始处理 ({cat}): {target_dir}", step=f"处理 {os.path.basename(target_dir) or target_dir}...", progress=base_pct)
                org_script = os.path.join(SCRIPT_DIR, "organize_videos.py" if cat == "jav" else "organize_movies.py")
                scrape_script = os.path.join(SCRIPT_DIR, "scrape_feiniu.py" if cat == "jav" else "scrape_movies.py")
                for tag, script_path in [("整理", org_script), ("刮削", scrape_script)]:
                    proc = subprocess.Popen(
                        [python_bin, script_path, "-d", target_dir],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                    )
                    if proc.stdout:
                        for line in iter(proc.stdout.readline, ""):
                            cleaned = line.rstrip()
                            if cleaned:
                                append_log(f"  [{tag}] {cleaned}")
                        proc.stdout.close()
                    proc.wait()

            append_log("🔄 正在通知飞牛影视 APP 重新加载全部媒体库...", step="正在刷新飞牛媒体库...", progress=92)
            try:
                import feiniu_refresher
                feiniu_refresher.trigger_all_libraries()
                append_log("✓ 飞牛影视刷新指令已下发！", progress=98)
            except Exception as exc:
                append_log(f"⚠️ 触发飞牛刷新异常: {exc}")

            with cls._lock:
                task["status"] = "completed"
                task["progress"] = 100
                task["step"] = "多库联动整理与刮削全部完成！"
                task["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task["duration_sec"] = int(time.time() - start_ts)
                task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] 🎉 计划任务全部完成，总耗时 {task['duration_sec']} 秒。")
                cls._tasks_history.append(dict(task))
                cls._active_task = None
                cls._save_history()
        except Exception as e:
            with cls._lock:
                task["status"] = "failed"
                task["error"] = str(e)
                task["step"] = f"任务执行出错: {e}"
                task["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task["duration_sec"] = int(time.time() - start_ts)
                task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] ❌ 异常终止: {e}")
                cls._tasks_history.append(dict(task))
                cls._active_task = None
                cls._save_history()

    @classmethod
    def _run_worker(cls, task: Dict[str, Any]):
        start_ts = time.time()
        task_id = task["task_id"]
        target_dir = task["target_dir"]
        cat = task["category"]
        action = task["action"]

        def append_log(line: str, step: Optional[str] = None, progress: Optional[int] = None):
            line_str = line.strip()
            if not line_str:
                return
            with cls._lock:
                if task.get("task_id") == task_id:
                    task["logs"].append(line_str)
                    if len(task["logs"]) > 300:
                        task["logs"] = task["logs"][-300:]
                    if step:
                        task["step"] = step
                    if progress is not None:
                        task["progress"] = min(progress, 99)
                    task["duration_sec"] = int(time.time() - start_ts)

        try:
            python_bin = sys.executable
            dry_run = bool(task.get("dry_run", False))
            extra_flags = ["--dry-run"] if dry_run else []

            # 阶段 1：视频整理与规范化命名
            if action in ("all", "organize"):
                append_log("🚀 [1/3] 开始执行目录规范化与命名整理...", step="正在规范化视频目录结构与命名...", progress=15)
                org_script = os.path.join(SCRIPT_DIR, "organize_videos.py" if cat == "jav" else "organize_movies.py")
                
                cmd = [python_bin, org_script, "-d", target_dir, *extra_flags]
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1
                )

                if proc.stdout:
                    for line in iter(proc.stdout.readline, ''):
                        cleaned = line.rstrip()
                        if cleaned:
                            append_log(f"  [整理] {cleaned}")
                    proc.stdout.close()
                proc.wait()

                append_log("✓ 规范化整理阶段执行完成！", progress=45)

            # 阶段 2：元数据与海报刮削
            if action in ("all", "scrape"):
                append_log("🎨 [2/3] 开始联网抓取电影元数据与中文高清海报...", step="正在联网抓取海报与生成 NFO 元数据...", progress=50)
                scrape_script = os.path.join(SCRIPT_DIR, "scrape_feiniu.py" if cat == "jav" else "scrape_movies.py")

                cmd = [python_bin, scrape_script, "-d", target_dir, *extra_flags]
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1
                )

                if proc.stdout:
                    for line in iter(proc.stdout.readline, ''):
                        cleaned = line.rstrip()
                        if cleaned:
                            append_log(f"  [刮削] {cleaned}")
                    proc.stdout.close()
                proc.wait()

                append_log("✓ 元数据与海报刮削阶段执行完成！", progress=85)

            # 阶段 3：通知飞牛影视刷新媒体库（预演模式跳过）
            if not dry_run:
                append_log("🔄 [3/3] 正在通知飞牛影视 (fnOS) 重新加载媒体库...", step="正在刷新飞牛媒体库...", progress=90)
                try:
                    import feiniu_refresher
                    if hasattr(feiniu_refresher, "trigger_refresh_for_path") and target_dir:
                        feiniu_refresher.trigger_refresh_for_path(target_dir)
                    elif hasattr(feiniu_refresher, "trigger_all_libraries"):
                        feiniu_refresher.trigger_all_libraries()
                    else:
                        feiniu_refresher.trigger_refresh_for_category("all")
                    append_log("✓ 飞牛影视媒体库刷新指令已下发！", progress=98)
                except Exception as ref_e:
                    append_log(f"⚠️ 触发飞牛刷新异常: {ref_e}")
            else:
                append_log("👁️ [预演模式] 未对磁盘与飞牛媒体库做任何实际改动。", progress=98)

            # 任务圆满完成
            with cls._lock:
                task["status"] = "completed"
                task["progress"] = 100
                task["step"] = "所有整理与刮削任务圆满完成！"
                task["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task["duration_sec"] = int(time.time() - start_ts)
                task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] 🎉 任务成功完成，总耗时 {task['duration_sec']} 秒。")

                cls._tasks_history.append(dict(task))
                cls._active_task = None
                cls._save_history()

        except Exception as e:
            with cls._lock:
                task["status"] = "failed"
                task["error"] = str(e)
                task["step"] = f"任务执行出错: {e}"
                task["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task["duration_sec"] = int(time.time() - start_ts)
                task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] ❌ 异常终止: {e}")

                cls._tasks_history.append(dict(task))
                cls._active_task = None
                cls._save_history()


# 初始化
OrganizeTaskManager.init()
