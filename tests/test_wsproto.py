# -*- coding: utf-8 -*-
"""WebSocket 编解码与握手测试。"""

import socket
import threading
import time
import unittest

from mcpeer import wsproto


class TestFrames(unittest.TestCase):
    def _roundtrip(self, payload, mask):
        a, b = socket.socketpair()
        try:
            a.sendall(wsproto.encode_frame(wsproto.OP_TEXT, payload, mask=mask))
            reader = wsproto.FrameReader(b)
            fin, op, got = reader.read_frame()
            self.assertTrue(fin)
            self.assertEqual(op, wsproto.OP_TEXT)
            self.assertEqual(got, payload)
        finally:
            a.close()
            b.close()

    def test_roundtrip_small(self):
        for payload in (b"", b"hi", b"x" * 125):
            self._roundtrip(payload, False)
            self._roundtrip(payload, True)

    def test_roundtrip_16bit_len(self):
        self._roundtrip(b"x" * 126, True)
        self._roundtrip(b"x" * 65535, True)

    def test_roundtrip_64bit_len(self):
        self._roundtrip(b"x" * 70000, True)


class TestHandshake(unittest.TestCase):
    def test_client_server(self):
        server_sock, client_sock = socket.socketpair()
        result = {}

        def server():
            try:
                info = wsproto.ws_handshake_server(server_sock)
                result["info"] = info
            except Exception as exc:  # pragma: no cover
                result["err"] = exc

        t = threading.Thread(target=server)
        t.start()
        resp = wsproto.ws_handshake_client(client_sock, "127.0.0.1", 9999, "/ws")
        t.join(timeout=5)
        self.assertEqual(resp["status"][0], 101)
        info = result.get("info")
        self.assertIsNotNone(info)
        self.assertEqual(info["path"], "/ws")
        server_sock.close()
        client_sock.close()

    def test_bad_request(self):
        server_sock, client_sock = socket.socketpair()
        client_sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        info = wsproto.ws_handshake_server(server_sock)
        self.assertIsNone(info)
        server_sock.close()
        client_sock.close()


class TestConnection(unittest.TestCase):
    def test_message_exchange(self):
        s1, s2 = socket.socketpair()
        got1, got2 = [], []
        c1 = wsproto.WSConnection(s1, on_message=got1.append, name="c1")
        c2 = wsproto.WSConnection(s2, on_message=got2.append, name="c2")
        threading.Thread(target=c1.recv_loop, daemon=True).start()
        threading.Thread(target=c2.recv_loop, daemon=True).start()
        c1.send_text("hello-from-1")
        c2.send_text("hello-from-2")
        time.sleep(0.3)
        self.assertEqual(got2, ["hello-from-1"])
        self.assertEqual(got1, ["hello-from-2"])
        c1.close()
        c2.close()

    def test_ping_pong(self):
        s1, s2 = socket.socketpair()
        got = []
        c1 = wsproto.WSConnection(s1, name="c1")
        c2 = wsproto.WSConnection(s2, on_message=got.append, name="c2")
        threading.Thread(target=c1.recv_loop, daemon=True).start()
        threading.Thread(target=c2.recv_loop, daemon=True).start()
        c1.ping(b"ping-data")
        time.sleep(0.3)
        # 对端应自动回 PONG（不触发 on_message）
        self.assertEqual(got, [])
        c1.close()
        c2.close()


if __name__ == "__main__":
    unittest.main()
