# -*- coding: utf-8 -*-
"""信令服务器测试：WebSocket 房间流程 + UDP 回声 + TCP 探测。"""

import json
import socket
import threading
import time
import unittest

from mcpeer import wsproto
from mcpeer.servers.signaling import (
    RoomServer, serve_tcp_probe, serve_udp_echo, serve_ws,
)


class TestSignalingServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = RoomServer()
        cls.ws_port = []
        cls.udp_port = []
        cls.probe_port = []
        threading.Thread(target=serve_ws, args=(
            cls.server, "127.0.0.1", 0, lambda p: cls.ws_port.append(p)), daemon=True).start()
        threading.Thread(target=serve_udp_echo, args=(
            "127.0.0.1", 0, lambda p: cls.udp_port.append(p)), daemon=True).start()
        threading.Thread(target=serve_tcp_probe, args=(
            "127.0.0.1", 0, lambda p: cls.probe_port.append(p)), daemon=True).start()
        deadline = time.time() + 5
        while (not cls.ws_port or not cls.udp_port or not cls.probe_port) and time.time() < deadline:
            time.sleep(0.05)

    def _connect(self):
        sock, host, port, path = wsproto.connect_ws(
            f"ws://127.0.0.1:{self.ws_port[0]}/ws")
        wsproto.ws_handshake_client(sock, host, port, path)
        conn = wsproto.WSConnection(sock, name="test")
        received = []
        conn.on_message = received.append
        threading.Thread(target=conn.recv_loop, daemon=True).start()
        return conn, received

    @staticmethod
    def _send(conn, msg):
        conn.send_text(json.dumps(msg))

    def test_create_join_msg(self):
        host, host_msgs = self._connect()
        self._send(host, {"type": "create", "code": ""})
        deadline = time.time() + 5
        while not host_msgs and time.time() < deadline:
            time.sleep(0.05)
        created = json.loads(host_msgs[0])
        self.assertTrue(created["ok"])
        code = created["code"]
        self.assertEqual(created["role"], "host")

        player, player_msgs = self._connect()
        self._send(player, {"type": "join", "code": code})
        deadline = time.time() + 5
        while not player_msgs and time.time() < deadline:
            time.sleep(0.05)
        joined = json.loads(player_msgs[0])
        self.assertTrue(joined["ok"])
        pid = joined["id"]
        self.assertEqual(joined["role"], "player")

        # 房主应收到 peer-joined
        deadline = time.time() + 5
        while not any("peer-joined" in m for m in host_msgs) and time.time() < deadline:
            time.sleep(0.05)
        # 房主发消息给玩家（等待玩家收到 msg 事件）
        self._send(host, {"type": "msg", "to": pid, "data": {"hello": 1}})
        deadline = time.time() + 5
        forwarded = None
        while time.time() < deadline:
            for m in player_msgs:
                try:
                    obj = json.loads(m)
                except ValueError:
                    continue
                if obj.get("type") == "msg" and obj.get("data") == {"hello": 1}:
                    forwarded = obj
                    break
            if forwarded:
                break
            time.sleep(0.05)
        self.assertIsNotNone(forwarded, "玩家未收到转发消息")
        self.assertEqual(forwarded["from"], "host")

        # 玩家离开 -> 房主收到 peer-left
        player.close()
        deadline = time.time() + 5
        while not any("peer-left" in m for m in host_msgs) and time.time() < deadline:
            time.sleep(0.05)
        host.close()

    def test_join_missing_room(self):
        conn, msgs = self._connect()
        self._send(conn, {"type": "join", "code": "XXXXXX"})
        deadline = time.time() + 5
        while not msgs and time.time() < deadline:
            time.sleep(0.05)
        resp = json.loads(msgs[0])
        self.assertFalse(resp["ok"])
        conn.close()

    def test_udp_echo(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(5)
        s.sendto(b"P", ("127.0.0.1", self.udp_port[0]))
        data, _ = s.recvfrom(2048)
        j = json.loads(data.decode("utf-8"))
        self.assertEqual(j["ip"], "127.0.0.1")
        self.assertGreater(j["port"], 0)
        s.close()

    def test_tcp_probe(self):
        s = socket.create_connection(("127.0.0.1", self.probe_port[0]), timeout=5)
        s.sendall(b"P")
        data = s.recv(2048)
        s.close()
        j = json.loads(data.decode("utf-8"))
        self.assertEqual(j["ip"], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
