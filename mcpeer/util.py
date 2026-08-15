# -*- coding: utf-8 -*-
"""通用工具：数据目录、日志、环形缓冲、端口/IP 工具等。"""

import logging
import os
import random
import socket
import sys
import threading
from collections import deque

_log = logging.getLogger("mcpeer.util")


def app_data_dir():
    """数据目录。

    优先使用可执行文件所在目录（便携模式）；不可写时退回系统应用数据目录。
    """
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        try:
            probe = os.path.join(base, ".mcpeer_write_probe")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(probe)
            return base
        except OSError:
            pass
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "MCPeer")
    elif sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "MCPeer")
    else:
        d = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "mcpeer")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        pass
    # 兜底：当前目录
    d = os.path.join(os.getcwd(), "MCPeer-data")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return os.getcwd()


def setup_logging(data_dir):
    """配置日志：文件 + 控制台（无控制台时仅文件）。"""
    handlers = []
    try:
        handlers.append(logging.FileHandler(os.path.join(data_dir, "mcpeer.log"), encoding="utf-8"))
    except OSError as exc:  # pragma: no cover
        print(f"无法创建日志文件: {exc}")
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )
    return logging.getLogger("mcpeer")


class RingBuffer:
    """线程安全的定长环形缓冲。"""

    def __init__(self, maxlen):
        self._d = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def append(self, item):
        with self._lock:
            self._d.append(item)

    def extend(self, items):
        with self._lock:
            self._d.extend(items)

    def snapshot(self):
        with self._lock:
            return list(self._d)

    def __len__(self):
        with self._lock:
            return len(self._d)


def run_thread(name, fn, daemon=True):
    """启动一个守护线程。"""
    t = threading.Thread(target=fn, name=name, daemon=daemon)
    t.start()
    return t


def fmt_bytes(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return f"{n:.1f} TB"


def random_code(length=6, alphabet="ABCDEFGHJKMNPQRSTUVWXYZ23456789"):
    """生成房间码（去除易混淆字符）。"""
    return "".join(random.choice(alphabet) for _ in range(length))


def free_port(preferred=None):
    """找一个空闲端口；优先 preferred。"""
    if preferred:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", preferred))
            s.close()
            return preferred
        except OSError:
            s.close()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def local_ipv4s():
    """获取本机 IPv4 地址列表（尽量真实网卡地址）。"""
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                addrs.add(ip)
    except OSError:
        pass
    # 兜底：通过 UDP 连接技巧获取默认出口 IP（不发送数据）
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            addrs.add(ip)
    except OSError:
        pass
    return sorted(addrs)


def now_ms():
    import time

    return int(time.time() * 1000)
