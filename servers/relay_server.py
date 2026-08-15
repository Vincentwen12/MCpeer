#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCPeer 公共中继服务器（可直接运行，也可 python -m mcpeer.servers.relay）。

部署示例：
  python servers/relay_server.py --host 0.0.0.0 --port 12001
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcpeer.servers.relay import main  # noqa: E402

if __name__ == "__main__":
    main()
