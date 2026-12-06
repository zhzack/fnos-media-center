#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把共享包目录（`media_core` / `media_clients`）挂到 sys.path。

M4/M5 把日期、番号、片名、NFO 抽到了仓库根的 `packages/`，`code_parser.py`、
`movie_parser.py`、`scrape_movies.py` 都改成从那里 import。但 8090 在 NAS 上是
**一堆平铺的 .py**（`/vol1/1000/tools/media-organizer/`），没有 `parents[2]/packages`
这个目录，于是这三个模块 import 时就 ModuleNotFoundError —— 而 `web_app.py`
在模块级 import `code_parser`，整个服务直接起不来。

这里把"去哪儿找包"写成一处，按可靠性排序：

1. `MEDIA_HUB_PACKAGES` 环境变量（排查/非常规布局用）；
2. `parents[2]/packages`：仓库内 `services/media-organizer/` 的三层上级；
3. 本目录下的 `packages/`：部署时把 `packages/media_core` 一起拷过去就落在这里。

找到第一个真的含有 `media_core/__init__.py` 的目录才挂，避免把空目录塞进
sys.path 之后出现更难查的"同名模块遮蔽"。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

_HERE = Path(__file__).resolve().parent


def _candidates() -> list[Path]:
    cands = []
    env = os.environ.get("MEDIA_HUB_PACKAGES")
    if env:
        cands.append(Path(env).expanduser())
    cands.append(_HERE.parents[1] / "packages")  # 仓库根 packages/
    cands.append(_HERE / "packages")  # NAS 部署布局
    return cands


def packages_dir() -> Optional[Path]:
    for cand in _candidates():
        if (cand / "media_core" / "__init__.py").is_file():
            return cand.resolve()
    return None


def ensure_packages_on_path() -> Optional[Path]:
    found = packages_dir()
    if found and str(found) not in sys.path:
        sys.path.insert(0, str(found))
    return found
