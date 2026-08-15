# -*- coding: utf-8 -*-
"""KCP 可靠流测试：丢包/重复场景下的完整性、有序性、EOF。"""

import os
import random
import threading
import time
import unittest

from mcpeer.net.kcp import Kcp


class MemChannel:
    """进程内数据报通道（可注入丢包与重复）。"""

    def __init__(self, drop=0.0, dup=0.0):
        self.peer = None
        self.on_datagram = None
        self.on_dead = None
        self.drop = drop
        self.dup = dup
        self.sent = 0
        self.received = 0

    def send(self, data):
        self.sent += 1
        if random.random() < self.drop:
            return False
        if self.peer and self.peer.on_datagram:
            self.peer.on_datagram(data)
        if self.dup and random.random() < self.dup:
            if self.peer and self.peer.on_datagram:
                self.peer.on_datagram(data)
        return True

    def close(self):
        if self.on_dead:
            self.on_dead()


def make_pair(drop=0.0, dup=0.0):
    a, b = MemChannel(drop=drop, dup=dup), MemChannel(drop=drop, dup=dup)
    a.peer, b.peer = b, a
    return a, b


class TestKcp(unittest.TestCase):
    def _wait_len(self, recv, n, timeout=20.0):
        deadline = time.monotonic() + timeout
        while len(recv) < n and time.monotonic() < deadline:
            time.sleep(0.05)
        return len(recv)

    def test_reliable_stream_with_loss(self):
        random.seed(1234)
        ch_a, ch_b = make_pair(drop=0.03, dup=0.02)
        recv = bytearray()
        eof = threading.Event()

        kb = Kcp(ch_b, mtu=1200)
        kb.on_data = lambda d: recv.extend(d)
        kb.on_eof = eof.set

        ka = Kcp(ch_a, mtu=1200)
        payload = os.urandom(128 * 1024)
        t0 = time.monotonic()
        ka.send(payload)
        elapsed = time.monotonic() - t0
        got = self._wait_len(recv, len(payload))
        self.assertEqual(got, len(payload), f"只收到 {got}/{len(payload)} 字节")
        self.assertEqual(bytes(recv), payload, "数据不完整或不一致")
        ka.close()
        self.assertTrue(eof.wait(3.0), "未收到 EOF")
        print(f"\n  [kcp] 128KB 含 3% 丢包 + 2% 重复，耗时 {elapsed:.2f}s, "
              f"发送 {ch_a.sent} 包")

    def test_order_preserved(self):
        ch_a, ch_b = make_pair()
        recv = bytearray()
        kb = Kcp(ch_b, mtu=1200)
        kb.on_data = lambda d: recv.extend(d)
        ka = Kcp(ch_a, mtu=1200)
        for i in range(300):
            ka.send(f"msg-{i:04d}-".encode() + b"x" * 500)
        ka.close()
        data = bytes(recv)
        for i in range(300):
            self.assertIn(f"msg-{i:04d}-".encode(), data)

    def test_fin_and_dead(self):
        ch_a, ch_b = make_pair()
        eof = threading.Event()
        kb = Kcp(ch_b, mtu=1200)
        kb.on_eof = eof.set
        ka = Kcp(ch_a, mtu=1200)
        ka.send(b"hello")
        ka.close()
        self.assertTrue(eof.wait(3.0))
        self.assertTrue(kb.is_closed)

    def test_bidirectional(self):
        ch_a, ch_b = make_pair(drop=0.01)
        got_a, got_b = bytearray(), bytearray()
        ka = Kcp(ch_a, mtu=1200)
        kb = Kcp(ch_b, mtu=1200)
        ka.on_data = lambda d: got_a.extend(d)
        kb.on_data = lambda d: got_b.extend(d)

        def send_b():
            for i in range(50):
                kb.send(b"B" * 800)

        t = threading.Thread(target=send_b, daemon=True)
        t.start()
        for i in range(50):
            ka.send(b"A" * 800)
        t.join(timeout=15)   # 双方都发完
        # 先等待数据全部到达（pump 仍在运行，可重传丢包），再关闭
        self._wait_len(got_a, 50 * 800)
        self._wait_len(got_b, 50 * 800)
        kb.close()
        ka.close()
        self.assertEqual(len(got_a), 50 * 800)
        self.assertEqual(len(got_b), 50 * 800)
        self.assertTrue(all(b == 65 for b in got_b))
        self.assertTrue(all(b == 66 for b in got_a))


if __name__ == "__main__":
    unittest.main()
