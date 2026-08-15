# -*- coding: utf-8 -*-
"""NAT 打洞：UDP 打洞 + TCP 同时打开（Simultaneous Open）。

流程：
1. 向对端的所有候选地址（局域网地址 + 公网地址）持续发送 UDP 探测包；
   一旦收到来自对端的任何数据报，即视为 UDP 打洞成功。
2. 并行尝试 TCP 同时打开：本端监听 + 主动连接对端候选地址，任一成功即用 TCP 通道。
3. 全部失败返回 None，由上层降级到中继。
"""

import logging
import random
import socket
import threading
import time

from .. import util
from .channels import TcpFramedChannel, UdpChannel

log = logging.getLogger("mcpeer.net.punch")

PROBE_INTERVAL = 0.1


class Punch:
    """一次打洞过程。udp_sock 与 tcp_listener 由调用方创建（以获取端口候选）。"""

    def __init__(self, peer_cands, udp_sock, tcp_listener, log=None):
        self.peer_cands = peer_cands
        self.udp_sock = udp_sock
        self.tcp_listener = tcp_listener
        self.log = log or logging.getLogger("mcpeer.net.punch")

        self.udp_targets = []
        for addr in peer_cands.get("local_udp", []):
            self._add_target(self.udp_targets, addr)
        pub = peer_cands.get("udp_public")
        if pub:
            self._add_target(self.udp_targets, pub)

        self.tcp_targets = []
        for addr in peer_cands.get("local_tcp", []):
            self._add_target(self.tcp_targets, addr)
        tpub = peer_cands.get("tcp_public")
        if tpub:
            self._add_target(self.tcp_targets, tpub)

    @staticmethod
    def _add_target(lst, addr):
        try:
            host, port = addr
            host = str(host)
            port = int(port)
            if (host, port) not in lst:
                lst.append((host, port))
        except (TypeError, ValueError):
            pass

    def run(self, udp_timeout=9.0, tcp_timeout=8.0):
        """返回 DatagramChannel 或 None。"""
        udp = UdpChannel(self.udp_sock)
        stop = threading.Event()
        established = threading.Event()
        result = {}

        def udp_probe():
            while not stop.is_set():
                for target in self.udp_targets:
                    if stop.is_set():
                        break
                    try:
                        self.udp_sock.sendto(b"MCP", target)
                    except OSError:
                        pass
                stop.wait(PROBE_INTERVAL)

        def udp_watch():
            t0 = time.monotonic()
            while not established.is_set():
                if udp.peer_addr is not None:
                    result["channel"] = udp
                    established.set()
                    return
                if time.monotonic() - t0 > udp_timeout:
                    return
                time.sleep(0.03)

        util.run_thread("punch-udp-probe", udp_probe)
        util.run_thread("punch-udp-watch", udp_watch)
        util.run_thread("punch-tcp", lambda: self._tcp_phase(stop, established, result))

        established.wait(udp_timeout + tcp_timeout)
        stop.set()
        ch = result.get("channel")
        if ch is udp:
            try:
                self.tcp_listener.close()
            except OSError:
                pass
        elif ch is None:
            udp.close()
        return ch

    # ---------------- TCP 同时打开 ----------------

    def _tcp_phase(self, stop, established, result):
        # 给 UDP 一点机会
        established.wait(1.0)
        if established.is_set():
            return
        try:
            self.tcp_listener.settimeout(0.5)
        except OSError:
            return

        def accept_loop():
            while not stop.is_set() and not established.is_set():
                try:
                    conn, _ = self.tcp_listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                if established.is_set():
                    try:
                        conn.close()
                    except OSError:
                        pass
                    break
                result["channel"] = TcpFramedChannel(conn)
                established.set()
                break

        util.run_thread("punch-tcp-accept", accept_loop)

        deadline = time.monotonic() + 8.0
        while not established.is_set() and not stop.is_set() and time.monotonic() < deadline:
            for target in self.tcp_targets:
                if established.is_set() or stop.is_set():
                    break
                try:
                    conn = socket.create_connection(target, timeout=1.0)
                    result["channel"] = TcpFramedChannel(conn)
                    established.set()
                    break
                except OSError:
                    continue
            if not established.is_set():
                stop.wait(0.4)
        stop.set()
        try:
            self.tcp_listener.close()
        except OSError:
            pass
