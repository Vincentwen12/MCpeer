#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCPeer 公共信令服务器（可直接运行，也可 python -m mcpeer.servers.signaling）。

部署示例：
  python servers/signaling_server.py --host 0.0.0.0 --ws 9600 --udp 9600 --probe 9601
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcpeer.servers.signaling import main  # noqa: E402

if __name__ == "__main__":
    main()
