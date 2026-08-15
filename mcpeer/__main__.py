# -*- coding: utf-8 -*-
"""MCPeer 入口。运行方式：

    python -m mcpeer            # 启动图形界面
    python -m mcpeer --selftest # 运行端到端自检（无需界面）
"""

import argparse
import os
import sys


def main():
    ap = argparse.ArgumentParser(prog="mcpeer", description="MCPeer — 我的世界跨省联机工具")
    ap.add_argument("--data-dir", help="数据目录（配置/日志/服务端，默认在程序目录旁）")
    ap.add_argument("--selftest", action="store_true", help="运行端到端自检后退出")
    args = ap.parse_args()

    from . import util
    data_dir = args.data_dir or util.app_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    util.setup_logging(data_dir)

    if args.selftest:
        from .selftest import run_selftest
        ok = run_selftest()
        sys.exit(0 if ok else 1)

    from .config import Config
    from .controller import Controller
    from .ui.app import App

    config = Config(os.path.join(data_dir, "mcpeer.json"))
    controller = Controller(config=config, data_dir=data_dir)
    app = App(controller)
    app.run()


if __name__ == "__main__":
    main()
