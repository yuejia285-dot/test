"""一键启动「人生伴侣 · Core v0.1」本地离线验收台。

用法：
    python run_workbench.py
    python run_workbench.py --port 8765 --no-open
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import threading
import webbrowser

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import uvicorn  # noqa: E402

from companion_core.api.app import create_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="启动人生伴侣本地离线记忆验收台")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--no-open", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    app = create_app(data_dir=ROOT_DIR / "data")

    print(f"\n=== 人生伴侣 · Core v0.1 本地离线验收台 ===")
    print(f"访问地址: {url}")
    print(f"数据目录: {ROOT_DIR / 'data'}")
    print(f"导出目录: {ROOT_DIR / 'exports'}")
    print("按 Ctrl+C 停止服务。\n")

    if not args.no_open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
