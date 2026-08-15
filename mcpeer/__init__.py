# -*- coding: utf-8 -*-
"""MCPeer —— 我的世界 Java 版跨省联机工具。

纯 Python 标准库实现，无任何第三方运行时依赖（打包使用 PyInstaller）。
P2P 打洞（UDP 打洞 + TCP 同时打开）+ 中继降级，信令支持公共 MQTT 代理与自建 WebSocket。
"""

from .version import APP_NAME, __version__

__all__ = ["APP_NAME", "__version__"]
