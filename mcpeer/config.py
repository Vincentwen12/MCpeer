# -*- coding: utf-8 -*-
"""配置管理：JSON 配置的加载与保存。"""

import json
import logging
import os

from .util import app_data_dir

log = logging.getLogger("mcpeer.config")

# 公共 STUN 服务器（用于 UDP 打洞时获取公网 UDP 地址）
DEFAULT_STUN_SERVERS = [
    "stun.l.google.com:19302",
    "stun.cloudflare.com:3478",
    "stun.qq.com:3478",
    "stun.miwifi.com:3478",
]

# 默认信令节点列表：
#  - MQTT：使用公共免登录代理（开箱即用，零部署）
#  - WS：自建信令服务器（隐私/可靠性更好，见 docs/部署公共节点.md）
DEFAULT_SIGNALING_NODES = [
    {"name": "EMQX 公共 MQTT 代理（免费免登录）", "type": "mqtt", "url": "tcp://broker.emqx.io:1883"},
    {"name": "HiveMQ 公共 MQTT 代理（免费免登录）", "type": "mqtt", "url": "tcp://broker.hivemq.com:1883"},
    {"name": "本地/自建 WebSocket 信令（默认端口 9600）", "type": "ws", "url": "ws://127.0.0.1:9600/ws"},
]

# 默认中继节点列表（部署方式见 docs/部署公共节点.md）
DEFAULT_RELAY_NODES = [
    {"name": "本地中继（测试/自建，默认端口 12001）", "host": "127.0.0.1", "port": 12001},
]

DEFAULTS = {
    "mc_dir": "",                    # 我的世界服务端目录（空 = 数据目录/servers）
    "java_path": "",                 # Java 可执行文件路径（空 = 自动检测）
    "custom_jar": "",                # 自定义服务端 jar 路径（可选，优先使用）
    "ram_mb": 2048,                  # 服务端内存 (MB)
    "download_source": "official",   # official | bmclapi（国内镜像）
    "server_port": 25565,            # 房主本地服务端端口
    "listen_port": 25565,            # 玩家本地监听端口
    "eula_consent": False,           # 是否同意 Minecraft EULA
    "last_version": "",              # 上次使用的游戏版本
    "stun_servers": DEFAULT_STUN_SERVERS,
    "signaling_nodes": DEFAULT_SIGNALING_NODES,
    "relay_nodes": DEFAULT_RELAY_NODES,
    "max_log_lines": 4000,
}


class Config:
    """MCPeer 配置。字段即属性；save() 写回 JSON。"""

    def __init__(self, path=None):
        self.path = path or os.path.join(app_data_dir(), "mcpeer.json")
        self.data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k in DEFAULTS:
                        self.data[k] = v
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("配置读取失败（使用默认值）: %s", exc)
        # 保证列表字段结构正确
        for key, default in (("stun_servers", DEFAULT_STUN_SERVERS),
                             ("signaling_nodes", DEFAULT_SIGNALING_NODES),
                             ("relay_nodes", DEFAULT_RELAY_NODES)):
            if not isinstance(self.data.get(key), list) or not self.data[key]:
                self.data[key] = list(default)

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("配置保存失败: %s", exc)
            raise

    def __getattr__(self, name):
        # 仅在 data 中存在的键走属性访问
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self.data[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        if name.startswith("_") or name == "path" or name == "data":
            object.__setattr__(self, name, value)
        else:
            self.data[name] = value

    @property
    def mc_dir_resolved(self):
        if self.data.get("mc_dir"):
            return self.data["mc_dir"]
        return os.path.join(app_data_dir(), "servers")

    def ensure_mc_dir(self):
        d = self.mc_dir_resolved
        os.makedirs(d, exist_ok=True)
        return d
