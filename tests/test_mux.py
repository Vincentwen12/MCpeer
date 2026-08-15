# -*- coding: utf-8 -*-
"""流复用测试：单 KCP 上多路流的收发与关闭。"""

import threading
import time
import unittest

from mcpeer.net.kcp import Kcp
from mcpeer.net.mux import StreamMux
from tests.test_kcp import MemChannel, make_pair


def _echo(stream):
    """回显线程：读到的内容原样发回；EOF 时关闭流（发送 FIN 回对端）。"""
    while True:
        try:
            chunk = stream.read(timeout=0.5)
        except TimeoutError:
            continue
        if chunk is None:
            try:
                stream.close()
            except Exception:
                pass
            break
        try:
            stream.send(chunk)
        except Exception:
            break


class TestMux(unittest.TestCase):
    def test_two_streams_echo(self):
        ch_a, ch_b = make_pair()
        ka, kb = Kcp(ch_a, mtu=1200), Kcp(ch_b, mtu=1200)
        ma = StreamMux(ka)
        mb = StreamMux(kb, on_stream=lambda st: threading.Thread(
            target=_echo, args=(st,), daemon=True).start())

        s1 = ma.open_stream()
        s2 = ma.open_stream()
        s1.send(b"stream-one-data")
        s2.send(b"stream-two-data")

        self.assertEqual(s1.read(timeout=5), b"stream-one-data")
        self.assertEqual(s2.read(timeout=5), b"stream-two-data")
        self.assertEqual(ma.stream_count, 2)

        # 关闭一条流
        s1.close()
        time.sleep(0.5)
        self.assertEqual(s1.read(timeout=2), None)

        ma.close()

    def test_backpressure_no_crash(self):
        ch_a, ch_b = make_pair()
        ka, kb = Kcp(ch_a, mtu=1200), Kcp(ch_b, mtu=1200)
        ma = StreamMux(ka)
        mb = StreamMux(kb, on_stream=lambda st: threading.Thread(
            target=_echo, args=(st,), daemon=True).start())

        st = ma.open_stream()
        payload = b"z" * 4096
        for _ in range(200):  # 800KB 数据
            st.send(payload)
        total = 0
        while total < 200 * 4096:
            chunk = st.read(timeout=5)
            if chunk is None:
                break
            total += len(chunk)
        self.assertEqual(total, 200 * 4096)
        ma.close()


if __name__ == "__main__":
    unittest.main()
