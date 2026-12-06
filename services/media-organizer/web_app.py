#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞牛 NAS 影视全能中枢 Web 服务（8090 入口）。

功能没变，实现换成了 FastAPI（见 `web_api.py` / `web_handlers.py`）。
**这里保留原来的调用方式**：systemd 的 `ExecStart` 是
`/usr/bin/python3 /vol1/1000/tools/media-organizer/web_app.py --port 8090`，
入口文件名与参数一旦改了，unit 得跟着改，而改 unit 要 root——能不改就不改。

        python3 web_app.py [-p 8090] [-b 0.0.0.0]

依赖缺失时的处理沿用 8765 的思路：把"该装什么"直接打出来再退出，
而不是抛一串 Traceback 让人去猜。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 服务在 NAS 上是一堆平铺的 .py，兄弟模块靠脚本目录进 sys.path 才能 import。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

try:
    import uvicorn  # noqa: F401
    from fastapi import FastAPI  # noqa: F401
except ImportError as exc:  # pragma: no cover - 只在依赖没装时触发
    print(f"[media-hub] FATAL 缺少依赖：{exc}", file=sys.stderr)
    print(
        "[media-hub] 修复：python3 -m pip install --user --break-system-packages fastapi uvicorn\n"
        "            （飞牛 NAS 的 /usr/bin/python3 受 PEP 668 管理，必须带 --break-system-packages）",
        file=sys.stderr,
    )
    sys.exit(78)  # EX_CONFIG，与崩溃区分

from web_api import create_app  # noqa: E402
from aria2_service import ARIA2_RPC_PORT, Aria2Manager, format_bytes, format_speed  # noqa: E402,F401


def main() -> None:
    parser = argparse.ArgumentParser(description="飞牛 NAS 影视中枢 Web 服务")
    parser.add_argument("-p", "--port", type=int, default=8090, help="Web 服务监听端口 (默认 8090)")
    parser.add_argument("-b", "--bind", type=str, default="0.0.0.0", help="监听 IP (默认 0.0.0.0)")
    parser.add_argument("--no-aria2", action="store_true", help="启动时不检查/拉起 aria2 RPC（排查用）")
    args = parser.parse_args()

    if not args.no_aria2:
        print("🚀 正在检查并启动 Aria2 RPC 核心...")
        Aria2Manager.ensure_daemon()

    print("=" * 56)
    print("  🐮 飞牛 NAS 影视全能中枢 Web 服务已启动！")
    print("=" * 56)
    print(f"  • 本地访问: http://127.0.0.1:{args.port}")
    print(f"  • 局域网访问: http://<飞牛NAS-IP>:{args.port}")
    print(f"  • Aria2 RPC: http://127.0.0.1:{ARIA2_RPC_PORT}/jsonrpc")
    print("=" * 56, flush=True)

    uvicorn.run(create_app(), host=args.bind, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
