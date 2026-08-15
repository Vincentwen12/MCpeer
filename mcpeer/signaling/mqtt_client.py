# -*- coding: utf-8 -*-
"""MQTT 3.1.1 客户端 —— 纯标准库实现（无 paho 依赖）。

支持：CONNECT/CONNACK、SUBSCRIBE/SUBACK、PUBLISH(QoS0/1)、PUBACK、
PINGREQ/PINGRESP、DISCONNECT。用于接入公共免登录 MQTT 代理（如 broker.emqx.io）。
"""

import logging
import secrets
import socket
import struct
import threading
import time
from urllib.parse import urlparse

from .. import util

log = logging.getLogger("mcpeer.signaling.mqtt")

# 报文类型
CONNECT = 1
CONNACK = 2
PUBLISH = 3
PUBACK = 4
SUBSCRIBE = 8
SUBACK = 9
PINGREQ = 12
PINGRESP = 13
DISCONNECT = 14


def _pack_string(s):
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def _encode_packet(typ, flags, body):
    b0 = (typ << 4) | flags
    ln = len(body)
    varint = bytearray()
    while True:
        byte = ln % 128
        ln //= 128
        if ln:
            byte |= 0x80
        varint.append(byte)
        if not ln:
            break
    return bytes([b0]) + bytes(varint) + body


class MqttError(Exception):
    pass


class MqttClient:
    """最小 MQTT 客户端（单连接、单订阅会话）。"""

    def __init__(self, url, client_id=None, keepalive=30):
        u = urlparse(url)
        scheme = u.scheme.lower()
        if scheme not in ("tcp", "mqtt"):
            raise MqttError(f"不支持的 MQTT 地址: {url}")
        self.host = u.hostname
        self.port = u.port or 1883
        self.client_id = client_id or f"mcpeer-{secrets.token_hex(8)}"
        self.keepalive = keepalive
        self._sock = None
        self._rbuf = b""
        self._pid = 0
        self._lock = threading.Lock()
        self._pending = {}        # pid -> threading.Event
        self._pending_result = {} # pid -> 结果
        self._connack = threading.Event()
        self._connack_rc = None
        self.connected = False
        self.on_message = None    # cb(topic: str, payload: bytes)

    # ---------------- 连接 ----------------
    def connect(self, timeout=10.0):
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=timeout)
        except OSError as exc:
            raise MqttError(f"无法连接 MQTT 代理 {self.host}:{self.port}: {exc}") from exc
        self._sock.settimeout(timeout)
        body = (
            _pack_string("MQTT")
            + bytes([4, 0x02])                       # 协议级别 4，clean session
            + struct.pack(">H", self.keepalive)
            + _pack_string(self.client_id)
        )
        self._send(CONNECT, 0, body)
        # 同步读取 CONNACK（接收循环尚未启动，需自行解析）
        try:
            b0 = self._read_exact(1)[0]
            ln = self._read_varint()
            resp = self._read_exact(ln) if ln else b""
        except (ConnectionError, OSError) as exc:
            self._sock.close()
            raise MqttError(f"MQTT 连接失败: {exc}") from exc
        if b0 >> 4 != CONNACK:
            self._sock.close()
            raise MqttError(f"MQTT 服务器响应异常: type={b0 >> 4}")
        self._connack_rc = resp[1] if len(resp) >= 2 else 0xFF
        if self._connack_rc != 0:
            self._sock.close()
            raise MqttError(f"MQTT 连接被拒绝: rc={self._connack_rc}")
        self._sock.settimeout(None)
        self.connected = True
        util.run_thread("mqtt-recv", self._recv_loop)
        util.run_thread("mqtt-ping", self._ping_loop)
        return True

    # ---------------- 订阅 / 发布 ----------------
    def subscribe(self, topics, timeout=10.0):
        """topics: [(filter, qos), ...]"""
        with self._lock:
            self._pid = (self._pid + 1) & 0xFFFF
            pid = self._pid
        body = struct.pack(">H", pid)
        for filt, qos in topics:
            body += _pack_string(filt) + bytes([qos])
        ev = threading.Event()
        with self._lock:
            self._pending[pid] = ev
        try:
            self._send(SUBSCRIBE, 0x02, body)
            ev.wait(timeout)
            return self._pending_result.pop(pid, None) is not None
        finally:
            with self._lock:
                self._pending.pop(pid, None)

    def publish(self, topic, payload, qos=0, retain=False, timeout=10.0):
        flags = (0x02 if qos == 1 else 0x00) | (0x01 if retain else 0x00)
        pid = None
        if qos == 1:
            with self._lock:
                self._pid = (self._pid + 1) & 0xFFFF
                pid = self._pid
            body = _pack_string(topic) + struct.pack(">H", pid) + payload
            ev = threading.Event()
            with self._lock:
                self._pending[pid] = ev
        else:
            body = _pack_string(topic) + payload
        try:
            self._send(PUBLISH, flags, body)
            if qos == 1:
                ev.wait(timeout)
                with self._lock:
                    ok = self._pending_result.pop(pid, None) is not None
                return ok
            return True
        finally:
            if qos == 1:
                with self._lock:
                    self._pending.pop(pid, None)

    def _send(self, typ, flags, body):
        with self._lock:
            if self._sock is None:
                raise MqttError("MQTT 未连接")
            self._sock.sendall(_encode_packet(typ, flags, body))

    # ---------------- 接收循环 ----------------
    def _recv_loop(self):
        try:
            while True:
                b0 = self._read_exact(1)[0]
                typ = b0 >> 4
                flags = b0 & 0x0F
                ln = self._read_varint()
                body = self._read_exact(ln) if ln else b""
                self._dispatch(typ, flags, body)
        except (ConnectionError, OSError, MqttError):
            pass
        finally:
            self.connected = False
            try:
                self._sock.close()
            except OSError:
                pass

    def _read_exact(self, n):
        # 使用持久缓冲：一次 recv 可能带回多个报文，不能丢弃多余部分
        while len(self._rbuf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("EOF")
            self._rbuf += chunk
        out, self._rbuf = self._rbuf[:n], self._rbuf[n:]
        return out

    def _read_varint(self):
        multiplier = 1
        value = 0
        while True:
            byte = self._read_exact(1)[0]
            value += (byte & 0x7F) * multiplier
            if not (byte & 0x80):
                return value
            multiplier *= 128
            if multiplier > 128 * 128 * 128 * 128:
                raise MqttError("剩余长度溢出")

    def _dispatch(self, typ, flags, body):
        if typ == CONNACK:
            self._connack_rc = body[1] if len(body) >= 2 else 0xFF
            self._connack.set()
        elif typ == PUBLISH:
            topic_len = struct.unpack(">H", body[:2])[0]
            topic = body[2:2 + topic_len].decode("utf-8", errors="replace")
            pos = 2 + topic_len
            qos = (flags >> 1) & 0x03
            if qos == 1:
                pid = struct.unpack(">H", body[pos:pos + 2])[0]
                pos += 2
                self._send(PUBACK, 0, struct.pack(">H", pid))
            payload = body[pos:]
            if self.on_message:
                try:
                    self.on_message(topic, payload)
                except Exception:
                    log.exception("on_message 回调异常")
        elif typ == PUBACK:
            pid = struct.unpack(">H", body[:2])[0]
            with self._lock:
                self._pending_result[pid] = True
                ev = self._pending.get(pid)
                if ev:
                    ev.set()
        elif typ == SUBACK:
            pid = struct.unpack(">H", body[:2])[0]
            with self._lock:
                self._pending_result[pid] = True
                ev = self._pending.get(pid)
                if ev:
                    ev.set()
        elif typ == PINGREQ:
            self._send(PINGRESP, 0, b"")
        elif typ == PINGRESP:
            pass
        elif typ == DISCONNECT:
            raise ConnectionError("服务器断开")

    def _ping_loop(self):
        interval = max(5, self.keepalive // 2)
        while self.connected:
            time.sleep(interval)
            try:
                self._send(PINGREQ, 0, b"")
            except MqttError:
                break

    def close(self):
        try:
            if self._sock is not None:
                self._send(DISCONNECT, 0, b"")
        except (MqttError, OSError):
            pass
        try:
            if self._sock is not None:
                self._sock.close()
        except OSError:
            pass
        self.connected = False
