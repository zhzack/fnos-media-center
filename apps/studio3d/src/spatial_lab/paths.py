"""应用根目录解析（M7b）。

8765 的「根」是同时包含 `src/` 与 `viewer/` 的那一层：

    仓库内   apps/studio3d/{src,viewer,platforms}
    NAS 上   /vol1/@appdata/spatial-3d-lab/{src,viewer,packages}

历史上两边各自推算：`api_app.main()` 用 `parents[2]` 反推，`run_studio3d.sh`
用 `$APP_ROOT` 自己算但不导出。两处当时都指向正确位置，但正确性来自
「目录刚好三层」这个巧合——再挪一次目录，`root/viewer/index.html` 就取不到，
首页 404，而 API 仍然可用、测试也不会红（见 AGENTS.md 铁律 4）。

这里把约定写成一处：

1. `SPATIAL_LAB_ROOT` 环境变量优先（systemd / runner 显式给出，最可靠）；
2. 否则从本文件向上找「同时有 viewer/index.html 与 src/spatial_lab」的目录；
3. 都没有才退回 `parents[2]`——只为保持旧行为兜底，不是推荐路径。

宁可退回旧值也不抛异常：根定位失败时服务仍应起来（退化到 API 可用、首页 404），
而不是整个进程起不来。
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_VAR = "SPATIAL_LAB_ROOT"

_THIS_FILE = Path(__file__).resolve()


def _looks_like_app_root(path: Path) -> bool:
    return (path / "viewer" / "index.html").is_file() and (path / "src" / "spatial_lab").is_dir()


def app_root() -> Path:
    """返回 8765 的应用根目录（含 src/ 与 viewer/ 的那一层）。"""
    root_str = os.environ.get(ENV_VAR)
    if root_str:
        return Path(root_str).expanduser().resolve()
    for parent in _THIS_FILE.parents:
        if _looks_like_app_root(parent):
            return parent
    return _THIS_FILE.parents[2]
