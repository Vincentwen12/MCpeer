# -*- coding: utf-8 -*-
"""中继服务器协议测试。"""

import socket
import threading
import time
import unittest

from mcpeer.servers.relay import RelayServer


class LineReader:
    """带残留缓冲的行读取器。"""

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def read_line(self, timeout=10):
        self.sock.settimeout(timeout)
        while b"\n" not in self.buf:
            chunk = self.sock.recv(256)
            if not chunk:
                raise ConnectionError("EOF")
            self.buf += chunk
        line, _, rest = self.buf.partition(b"\n")
        self.buf = rest
        return line.decode("utf-8").strip()


class TestRelay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = RelayServer()
        threading.Thread(target=cls.server.serve, args=("127.0.0.1", 0), daemon=True).start()
        time.sleep(0.3)
        cls.port = cls.server.actual_port

    def _conn(self):
        return socket.create_connection(("127.0.0.1", self.port), timeout=10)

    def test_roundtrip(self):
        host = self._conn()
        hl = LineReader(host)
        host.sendall(b"REG TEST1\n")
        self.assertEqual(hl.read_line(), "OK")
        player = self._conn()
        pl = LineReader(player)
        player.sendall(b"JOIN TEST1\n")
        self.assertEqual(pl.read_line(), "OK")
        self.assertEqual(hl.read_line(), "LINKED")
        self.assertEqual(pl.read_line(), "LINKED")

        host.sendall(b"hello-from-host")
        player.settimeout(5)
        data = player.recv(32)
        self.assertEqual(data, b"hello-from-host")
        player.sendall(b"hello-from-player")
        host.settimeout(5)
        data = host.recv(32)
        self.assertEqual(data, b"hello-from-player")
        host.close()
        player.close()

    def test_no_host(self):
        player = self._conn()
        player.sendall(b"JOIN NOSUCH\n")
        self.assertEqual(LineReader(player).read_line(), "NO_HOST")
        player.close()

    def test_busy(self):
        h1 = self._conn()
        h1.sendall(b"REG BUSY1\n")
        self.assertEqual(LineReader(h1).read_line(), "OK")
        h2 = self._conn()
        h2.sendall(b"REG BUSY1\n")
        self.assertEqual(LineReader(h2).read_line(), "BUSY")
        h1.close()
        h2.close()

    def test_invalid(self):
        c = self._conn()
        c.sendall(b"GARBAGE\n")
        self.assertEqual(LineReader(c).read_line(), "INVALID")
        c.close()


if __name__ == "__main__":
    unittest.main()
