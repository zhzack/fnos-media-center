"""媒体库整理域：目录规范、整理流水线的分步入口（解耦，可单步执行）。

流水线（每一步都能单独跑）：

    audit     只读：清点磁盘与库的偏差（不合规目录、孤儿附属文件、广告、半截文件）
    plan      只读：把偏差翻译成动作列表（move / rename / adopt / quarantine / hold）
    apply     写入：执行动作，并在同一事务里同步 movies / watch_history 路径
    verify    只读：磁盘与库的一致性校验
    scrape    写入：给缺 nfo/海报的条目补刮削（可选，慢，依赖网络）
    inbox     只增：把上传/BT 落地目录里"已经稳定"的新文件归入库

约定：
- `reconcile`（存量修正）永远手动触发；`inbox`（增量）才允许自动轮询。
- 已合规的目录只允许"新增"，不改名、不移动既有文件。
"""

from __future__ import annotations

from .model import (
    Action,
    Plan,
    config_path,
    default_config,
    load_config,
    save_config,
)

__all__ = [
    "Action",
    "Plan",
    "config_path",
    "default_config",
    "load_config",
    "save_config",
]
