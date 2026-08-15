# -*- coding: utf-8 -*-
"""KCP：在数据报通道之上提供可靠、有序的字节流（自研迷你版）。

协议头（10 字节，大端序）：
    magic(1) | flags(1) | seq(2) | ack(2) | win(2) | len(2)
flags 位：ACK=0x02  DATA=0x04  FIN=0x08  PING=0x10  PONG=0x20

机制：滑动窗口 + 累计 ACK + RTO 超时重传 + 快速重传 + 保活探测。
seq 为 16 位循环序号；窗口远小于 65536，因此循环空间内无歧义。
"""

import logging
import struct
import threading
import time

from .. import util

log = logging.getLogger("mcpeer.net.kcp")

MAGIC = 0x4D
FLAG_ACK = 0x02
FLAG_DATA = 0x04
FLAG_FIN = 0x08
FLAG_PING = 0x10
FLAG_PONG = 0x20
_HDR = struct.Struct(">BBHHHH")
HDR_LEN = _HDR.size


class Kcp:
    """可靠有序字节流。使用方式：

        kcp = Kcp(channel)
        kcp.on_data = lambda chunk: ...   # 收到有序数据
        kcp.on_eof  = lambda: ...         # 对端 FIN
        kcp.on_dead = lambda: ...         # 通道死亡
        kcp.send(b"...")                  # 发送（可能阻塞做流控）
    """

    def __init__(self, channel, mtu=1200, window=64, rto_base=0.2):
        self.channel = channel
        self.mtu = mtu
        self.max_payload = max(64, mtu - HDR_LEN)
        self.window = window
        self.rto_base = rto_base

        # 发送状态
        self.snd_next = 0            # 下一个待发 seq
        self.unacked = {}            # seq -> [payload, last_sent, retransmits]
        self.rto = rto_base
        self.srtt = None             # 平滑 RTT（秒）

        # 接收状态
        self.rcv_next = 0
        self.rcv_buf = {}            # seq -> payload（乱序缓存）
        self.peer_win = window       # 对端通告窗口
        self.eof_recv = False
        self._eof_notified = False

        self.closed = False
        self._cv = threading.Condition()
        self._last_send = 0.0
        self._last_recv = time.monotonic()
        self._last_ack = -1
        self._dup_acks = 0
        self._ping_out = False

        self.on_data = None
        self.on_eof = None
        self.on_dead = None

        channel.on_datagram = self._on_datagram
        channel.on_dead = self._on_channel_dead
        util.run_thread("kcp-pump", self._pump)

    # ---------------- 发送 ----------------

    def send(self, data):
        """发送字节（可能因窗口满而阻塞）。对端已 FIN 或本地已关闭时拒绝。"""
        if self.closed or self.eof_recv:
            raise ConnectionError("KCP 已关闭")
        while data:
            chunk, data = data[: self.max_payload], data[self.max_payload:]
            self._send_packet(chunk)

    def _send_packet(self, payload):
        with self._cv:
            while (len(self.unacked) >= self.window
                   or len(self.unacked) >= self.peer_win):
                if self.closed:
                    raise ConnectionError("KCP 已关闭")
                self._cv.wait(0.05)
            seq = self.snd_next
            self.snd_next = (seq + 1) & 0xFFFF
            self.unacked[seq] = [payload, time.monotonic(), 0]
            pkt = self._build(FLAG_DATA | FLAG_ACK, seq, payload)
        self._emit(pkt)

    def _emit(self, pkt):
        """统一的发送出口：更新最近发送时间并交给通道。"""
        self._last_send = time.monotonic()
        try:
            self.channel.send(pkt)
        except Exception:
            pass

    def _build(self, flags, seq, payload=b""):
        ack = (self.rcv_next - 1) & 0xFFFF
        win = max(0, self.window - len(self.rcv_buf))
        return _HDR.pack(MAGIC, flags, seq, ack, win, len(payload)) + payload

    # ---------------- 接收 ----------------

    def _on_datagram(self, data):
        if len(data) < HDR_LEN:
            return
        magic, flags, seq, ack, win, ln = _HDR.unpack(data[:HDR_LEN])
        if magic != MAGIC:
            return
        payload = data[HDR_LEN:HDR_LEN + ln]
        to_send = []
        to_deliver = []
        with self._cv:
            if self.closed:
                return
            self._last_recv = time.monotonic()
            self.peer_win = max(1, win)
            if flags & FLAG_ACK:
                self._process_ack(ack, to_send)
            if flags & FLAG_DATA:
                self._process_data(seq, payload, to_send, to_deliver)
            if flags & FLAG_PING:
                self._ping_out = False
                to_send.append(self._build(FLAG_PONG | FLAG_ACK, self.snd_next))
            if flags & FLAG_PONG:
                self._ping_out = False
            if flags & FLAG_FIN:
                self.eof_recv = True
            self._maybe_eof()
        for pkt in to_send:
            self._emit(pkt)
        for chunk in to_deliver:
            if self.on_data:
                try:
                    self.on_data(chunk)
                except Exception:
                    log.exception("on_data 回调异常")
        if self._eof_notified:
            self._eof_notified = False
            if self.on_eof:
                try:
                    self.on_eof()
                except Exception:
                    log.exception("on_eof 回调异常")

    def _process_ack(self, ack, to_send):
        now = time.monotonic()
        for seq in list(self.unacked.keys()):
            if (ack - seq) & 0xFFFF < 0x8000:
                _, ts, _ = self.unacked.pop(seq)
                sample = now - ts
                if self.srtt is None:
                    self.srtt = max(0.01, sample)
                else:
                    self.srtt = 0.875 * self.srtt + 0.125 * sample
                self.rto = min(3.0, max(0.1, self.srtt * 1.5 + 0.05))
        if self.unacked:
            self._cv.notify_all()
        # 快速重传：累计 ack 重复 ≥3 次且距离上次发送 >50ms
        if ack == self._last_ack and self.unacked:
            self._dup_acks += 1
            if self._dup_acks >= 3:
                seq0 = min(self.unacked)
                entry = self.unacked[seq0]
                if now - entry[1] > 0.05:
                    entry[1] = now
                    entry[2] = entry[2] + 1
                    to_send.append(self._build(FLAG_DATA | FLAG_ACK, seq0, entry[0]))
                self._dup_acks = 0
        else:
            self._last_ack = ack
            self._dup_acks = 0

    def _process_data(self, seq, payload, to_send, to_deliver):
        diff = (seq - self.rcv_next) & 0xFFFF
        if diff == 0:
            to_deliver.append(payload)
            self.rcv_next = (self.rcv_next + 1) & 0xFFFF
            while self.rcv_next in self.rcv_buf:
                to_deliver.append(self.rcv_buf.pop(self.rcv_next))
                self.rcv_next = (self.rcv_next + 1) & 0xFFFF
        elif diff < self.window:
            if seq not in self.rcv_buf:
                self.rcv_buf[seq] = payload
        # 收到数据立即回 ACK（否则发送端只能等超时重传）
        to_send.append(self._build(FLAG_ACK, self.snd_next))

    def _maybe_eof(self):
        # 对端 FIN：只通知 EOF，不置 closed（避免杀死 pump 导致本端
        # 未确认数据无法重传——支持半关闭语义）
        if self.eof_recv and not self.rcv_buf:
            self._eof_notified = True
            self._cv.notify_all()

    # ---------------- 生命周期 ----------------

    def _pump(self):
        while True:
            time.sleep(0.02)
            now = time.monotonic()
            to_send = []
            dead = False
            with self._cv:
                if self.closed:
                    break
                # 超时重传（队头优先，一次一个）
                if self.unacked:
                    seq0 = min(self.unacked)
                    entry = self.unacked[seq0]
                    if now - entry[1] > self.rto * (1 + 0.5 * min(entry[2], 4)):
                        entry[1] = now
                        entry[2] = entry[2] + 1
                        to_send.append(self._build(FLAG_DATA | FLAG_ACK, seq0, entry[0]))
                # 保活 / NAT 映射保活
                if now - self._last_send > 4.0 and not self._ping_out:
                    self._ping_out = True
                    to_send.append(self._build(FLAG_PING, self.snd_next))
                # 活跃性超时
                if now - self._last_recv > 30.0:
                    self.closed = True
                    dead = True
            for pkt in to_send:
                self._emit(pkt)
            if dead:
                self._on_channel_dead()
                break
        with self._cv:
            self._cv.notify_all()

    def _on_channel_dead(self):
        with self._cv:
            if self.closed:
                return
            self.closed = True
            self._cv.notify_all()
        if self.on_dead:
            try:
                self.on_dead()
            except Exception:
                log.exception("on_dead 回调异常")

    def close(self, drain_timeout=3.0):
        """优雅关闭：先排空未确认的发送缓冲，再发 FIN。"""
        deadline = time.monotonic() + drain_timeout
        while time.monotonic() < deadline:
            with self._cv:
                if not self.unacked or self.closed:
                    break
            time.sleep(0.02)
        with self._cv:
            if self.closed:
                return
            self.closed = True
            self._cv.notify_all()
        self._emit(self._build(FLAG_FIN | FLAG_ACK, self.snd_next))
        try:
            self.channel.close()
        except Exception:
            pass

    @property
    def rtt_ms(self):
        return int((self.srtt or self.rto) * 1000)

    @property
    def is_closed(self):
        return self.closed or self.eof_recv
