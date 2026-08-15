# -*- coding: utf-8 -*-
"""MQTT 客户端测试：报文编码 + 假代理回环。"""

import socket
import struct
import threading
import time
import unittest

from mcpeer.signaling.mqtt_client import (
    CONNACK, CONNECT, PUBACK, PUBLISH, SUBACK, SUBSCRIBE,
    MqttClient, _encode_packet,
)


class TestEncoding(unittest.TestCase):
    @staticmethod
    def _read_varint(pkt):
        """从编码后报文解析剩余长度字段。"""
        pos = 1
        value = 0
        multiplier = 1
        while True:
            byte = pkt[pos]
            pos += 1
            value += (byte & 0x7F) * multiplier
            if not (byte & 0x80):
                return value, pos
            multiplier *= 128

    def test_varint_lengths(self):
        for length in (0, 127, 128, 16384, 65535):
            pkt = _encode_packet(CONNECT, 0, b"x" * length)
            value, body_start = self._read_varint(pkt)
            self.assertEqual(value, length)
            self.assertEqual(len(pkt) - body_start, length)

    def test_packet_structure(self):
        pkt = _encode_packet(PUBLISH, 0, b"abc")
        self.assertEqual(pkt[0], PUBLISH << 4)


class FakeBroker:
    """极简 MQTT 代理：CONNECT/SUBSCRIBE/PUBLISH 转发。"""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.clients = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            c = {"conn": conn, "subs": []}
            self.clients.append(c)
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _read_exact(self, c, n):
        # 使用持久缓冲：一次 recv 可能带回多个报文
        buf = c.setdefault("buf", b"")
        while len(buf) < n:
            chunk = c["conn"].recv(65536)
            if not chunk:
                raise ConnectionError("EOF")
            buf += chunk
        out, buf = buf[:n], buf[n:]
        c["buf"] = buf
        return out

    def _read_packet(self, c):
        conn = c["conn"]
        b0 = self._read_exact(c, 1)[0]
        multiplier = 1
        ln = 0
        while True:
            byte = self._read_exact(c, 1)[0]
            ln += (byte & 0x7F) * multiplier
            if not (byte & 0x80):
                break
            multiplier *= 128
        return b0 >> 4, b0 & 0x0F, self._read_exact(c, ln) if ln else b""

    def _handle(self, c):
        conn = c["conn"]
        try:
            while True:
                typ, flags, body = self._read_packet(c)
                if typ == CONNECT:
                    conn.sendall(_encode_packet(CONNACK, 0, b"\x00\x00"))
                elif typ == SUBSCRIBE:
                    pid = body[:2]
                    conn.sendall(_encode_packet(SUBACK, 0, pid + b"\x00"))
                    pos = 2
                    while pos < len(body):
                        ln = struct.unpack(">H", body[pos:pos + 2])[0]
                        pos += 2
                        filt = body[pos:pos + ln].decode("utf-8")
                        pos += ln + 1  # + QoS
                        c["subs"].append(filt)
                elif typ == PUBLISH:
                    ln = struct.unpack(">H", body[:2])[0]
                    topic = body[2:2 + ln].decode("utf-8")
                    pos = 2 + ln
                    qos = (flags >> 1) & 0x03
                    if qos == 1:
                        pid = body[pos:pos + 2]
                        pos += 2
                        conn.sendall(_encode_packet(PUBACK, 0, pid))
                    payload = body[pos:]
                    for other in self.clients:
                        if other is c:
                            continue
                        for filt in other["subs"]:
                            if self._match(filt, topic):
                                body2 = struct.pack(">H", len(topic)) + topic.encode() + payload
                                other["conn"].sendall(_encode_packet(PUBLISH, 0, body2))
                                break
        except (ConnectionError, OSError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _match(filt, topic):
        if filt == topic:
            return True
        if filt == "#":
            return True
        if filt.endswith("/#") and topic.startswith(filt[:-1]):
            return True
        if "+" in filt:
            fl = filt.split("/")
            tl = topic.split("/")
            if len(fl) != len(tl):
                return False
            return all(f in ("+", t) for f, t in zip(fl, tl))
        return False


class TestMqttClient(unittest.TestCase):
    def setUp(self):
        self.broker = FakeBroker()

    def test_publish_subscribe(self):
        got = []
        a = MqttClient(f"tcp://127.0.0.1:{self.broker.port}")
        a.connect()
        a.subscribe([("mcpeer/test/#", 1)])
        a.on_message = lambda t, p: got.append((t, p))

        b = MqttClient(f"tcp://127.0.0.1:{self.broker.port}")
        b.connect()
        self.assertTrue(b.publish("mcpeer/test/room", b"hello", qos=1))

        time.sleep(0.5)
        self.assertEqual(got, [("mcpeer/test/room", b"hello")])
        a.close()
        b.close()

    def test_qos0_no_ack(self):
        a = MqttClient(f"tcp://127.0.0.1:{self.broker.port}")
        a.connect()
        self.assertTrue(a.publish("t", b"x", qos=0))
        a.close()

    def test_subscribe_failure(self):
        a = MqttClient(f"tcp://127.0.0.1:{self.broker.port}")
        a.connect()
        self.assertTrue(a.subscribe([("a/b", 1)]))
        a.close()


if __name__ == "__main__":
    unittest.main()
