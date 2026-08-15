# -*- coding: utf-8 -*-
"""隧道引擎端到端测试：内存信令 + 本地打洞 / 中继，验证完整链路。"""

import os
import socket
import threading
import time
import unittest

from mcpeer.net.tunnel import TunnelEngine
from mcpeer.signaling.inmem import InMemHub


class EchoServer:
    """回显 TCP 服务（模拟本地 MC 服务端）。"""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                break
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    @staticmethod
    def _echo(conn):
        try:
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                conn.sendall(data)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass


class EventCollector:
    """收集引擎事件，并可等待指定事件。"""

    def __init__(self, engine):
        self.engine = engine
        self.events = []
        self.waiters = []
        engine.on_event = self._on_event

    def _on_event(self, ev):
        self.events.append(ev)
        for w in list(self.waiters):
            etype, done = w
            if etype == ev.get("type"):
                done.set()

    def wait(self, etype, timeout=15.0):
        done = threading.Event()
        self.waiters.append((etype, done))
        if any(e.get("type") == etype for e in self.events):
            done.set()
        done.wait(timeout)
        self.waiters = [w for w in self.waiters if w[1] is not done]
        for e in self.events:
            if e.get("type") == etype:
                return e
        return None


def make_engine(role, **overrides):
    cfg = {
        "server_host": "127.0.0.1",
        "server_port": 25565,
        "listen_host": "127.0.0.1",
        "listen_port": 0,
        "signaling_nodes": [{"type": "inmem", "url": ""}],
        "relay_nodes": [],
        "stun_servers": [],
        "punch_udp_timeout": 4.0,
        "punch_tcp_timeout": 3.0,
    }
    cfg.update(overrides)
    return TunnelEngine(role, cfg)


class TestTunnelP2P(unittest.TestCase):
    def setUp(self):
        InMemHub.rooms.clear()

    def test_roundtrip(self):
        echo = EchoServer()
        try:
            host = make_engine("host", server_port=echo.port)
            host_c = EventCollector(host)
            host.create_room()
            room_ev = host_c.wait("room")
            self.assertIsNotNone(room_ev, "房主未创建房间")

            player = make_engine("player")
            player_c = EventCollector(player)
            player.join_room(room_ev["code"])
            addr_ev = player_c.wait("local-address", timeout=20)
            self.assertIsNotNone(addr_ev, "玩家未建立隧道")
            mode_ev = player_c.wait("mode")
            self.assertEqual(mode_ev.get("mode"), "p2p")

            # 数据回环
            addr = (addr_ev["host"], addr_ev["port"])
            payload = os.urandom(200 * 1024)
            conn = socket.create_connection(addr, timeout=10)
            conn.settimeout(20)
            conn.sendall(payload)
            got = b""
            while len(got) < len(payload):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                got += chunk
            conn.close()
            self.assertEqual(got, payload, "256KB 回环数据不一致")

            # 第二条连接（多流）
            conn2 = socket.create_connection(addr, timeout=10)
            conn2.settimeout(10)
            conn2.sendall(b"second-session")
            self.assertEqual(conn2.recv(64), b"second-session")
            conn2.close()

            # 玩家离开，房主清理
            player.leave()
            time.sleep(1.5)
            self.assertEqual(len(host.sessions), 0)
            host.leave()
        finally:
            echo.close()

    def test_join_nonexistent(self):
        player = make_engine("player")
        player_c = EventCollector(player)
        player.join_room("ZZZZZZ")
        err = player_c.wait("error", timeout=10)
        self.assertIsNotNone(err, "应返回错误事件")


class TestTunnelRelay(unittest.TestCase):
    def setUp(self):
        InMemHub.rooms.clear()

    def test_relay_roundtrip(self):
        from mcpeer.servers.relay import RelayServer

        echo = EchoServer()
        relay = RelayServer()
        threading.Thread(target=relay.serve, args=("127.0.0.1", 0), daemon=True).start()
        time.sleep(0.3)
        relay_node = {"name": "测试中继", "host": "127.0.0.1", "port": relay.actual_port}
        try:
            host = make_engine("host", server_port=echo.port,
                               relay_nodes=[relay_node], force_relay=True)
            host_c = EventCollector(host)
            host.create_room()
            room_ev = host_c.wait("room")
            self.assertIsNotNone(room_ev)

            player = make_engine("player", relay_nodes=[relay_node], force_relay=True)
            player_c = EventCollector(player)
            player.join_room(room_ev["code"])
            addr_ev = player_c.wait("local-address", timeout=20)
            self.assertIsNotNone(addr_ev, "中继模式未建立隧道")
            mode_ev = player_c.wait("mode")
            self.assertEqual(mode_ev.get("mode"), "relay")

            conn = socket.create_connection((addr_ev["host"], addr_ev["port"]), timeout=10)
            conn.settimeout(15)
            payload = os.urandom(64 * 1024)
            conn.sendall(payload)
            got = b""
            while len(got) < len(payload):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                got += chunk
            conn.close()
            self.assertEqual(got, payload, "中继回环数据不一致")

            player.leave()
            time.sleep(1.0)
            host.leave()
        finally:
            echo.close()


if __name__ == "__main__":
    unittest.main()
