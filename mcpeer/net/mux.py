# -*- coding: utf-8 -*-
"""流复用：在 KCP 可靠字节流之上复用多条双向字节流。

帧格式（5 字节头 + 负载）：
    sid(2) | typ(1) | len(2) | payload
typ：1=SYN  2=SYN_ACK  3=DATA  4=FIN  5=FIN_ACK
"""

import logging
import queue
import random
import struct
import threading
import time

log = logging.getLogger("mcpeer.net.mux")

FRAME_SYN = 1
FRAME_SYNACK = 2
FRAME_DATA = 3
FRAME_FIN = 4
FRAME_FINACK = 5
_FRAME_HDR = struct.Struct(">HBH")
_FRAME_HDR_LEN = _FRAME_HDR.size

STREAM_CAP = 4 * 1024 * 1024  # 单流接收缓冲上限（字节），超过则背压


class Stream:
    """一条复用流：send() 发送；read() 阻塞读取；EOF 返回 None。"""

    def __init__(self, mux, sid, opened=False):
        self.mux = mux
        self.sid = sid
        self.opened = opened
        self._chunks = []
        self._size = 0
        self._eof = False
        self._closed_send = False
        self._sent_fin = False   # 本地已发送 FIN
        self._recv_fin = False   # 已收到对端 FIN（EOF 已投递）
        self._cv = threading.Condition()
        self.on_open = None   # callable() 当 SYN_ACK 到达（player 侧）
        self.on_close = None  # callable() 当对端 FIN

    # ---- 发送 ----
    def send(self, data):
        with self._cv:
            if self._closed_send or self._eof:
                raise ConnectionError("流已关闭")
        self.mux._send_frame(self.sid, FRAME_DATA, data)

    def close(self):
        """主动关闭发送方向（发送 FIN）。"""
        with self._cv:
            if self._closed_send:
                return
            self._closed_send = True
            self._sent_fin = True
        try:
            self.mux._send_frame(self.sid, FRAME_FIN, b"")
        except Exception:
            pass
        self.mux._maybe_reap(self)

    # ---- 接收 ----
    def feed(self, payload):
        """送入数据（背压：缓冲超限时阻塞）。"""
        with self._cv:
            while self._size > STREAM_CAP and not self._eof:
                self._cv.wait(0.1)
            self._chunks.append(payload)
            self._size += len(payload)
            self._cv.notify_all()

    def eof(self):
        with self._cv:
            self._eof = True
            self._recv_fin = True
            self._cv.notify_all()
        self.mux._maybe_reap(self)

    def read(self, timeout=1.0):
        """返回一个数据块；EOF 返回 None；超时抛 TimeoutError。"""
        with self._cv:
            while not self._chunks and not self._eof:
                self._cv.wait(timeout)
                if not self._chunks and not self._eof:
                    raise TimeoutError("读取超时")
            if self._chunks:
                chunk = self._chunks.pop(0)
                self._size -= len(chunk)
                self._cv.notify_all()
                return chunk
            return None


class _FrameParser:
    def __init__(self, on_frame):
        self.buf = b""
        self.on_frame = on_frame

    def feed(self, chunk):
        self.buf += chunk
        while len(self.buf) >= _FRAME_HDR_LEN:
            sid, typ, ln = _FRAME_HDR.unpack(self.buf[:_FRAME_HDR_LEN])
            if len(self.buf) < _FRAME_HDR_LEN + ln:
                break
            payload = self.buf[_FRAME_HDR_LEN:_FRAME_HDR_LEN + ln]
            self.buf = self.buf[_FRAME_HDR_LEN + ln:]
            self.on_frame(sid, typ, payload)


class StreamMux:
    """在 KCP 之上复用多条流。"""

    def __init__(self, kcp, on_stream=None):
        self.kcp = kcp
        self.on_stream = on_stream  # callable(stream) 对端打开新流（host 侧）
        self._streams = {}
        self._lock = threading.Lock()
        self._parser = _FrameParser(self._on_frame)
        kcp.on_data = self._feed
        kcp.on_eof = self._eof

    # ---- KCP 回调 ----
    def _feed(self, chunk):
        self._parser.feed(chunk)

    def _eof(self):
        # 隧道 EOF：所有流 EOF
        with self._lock:
            streams = list(self._streams.values())
        for st in streams:
            st.eof()

    # ---- 帧分发 ----
    def _on_frame(self, sid, typ, payload):
        if typ == FRAME_SYN:
            with self._lock:
                st = self._streams.get(sid)
                if st is None:
                    st = Stream(self, sid, opened=True)
                    self._streams[sid] = st
            if self.on_stream:
                try:
                    self.on_stream(st)
                except Exception:
                    log.exception("on_stream 回调异常")
            return
        with self._lock:
            st = self._streams.get(sid)
        if st is None:
            return
        if typ == FRAME_DATA:
            st.feed(payload)
        elif typ == FRAME_SYNACK:
            with self._lock:
                st.opened = True
            if st.on_open:
                try:
                    st.on_open()
                except Exception:
                    log.exception("on_open 回调异常")
        elif typ == FRAME_FIN:
            st.eof()
            if st.on_close:
                try:
                    st.on_close()
                except Exception:
                    log.exception("on_close 回调异常")
            self._send_frame(sid, FRAME_FINACK, b"")
        elif typ == FRAME_FINACK:
            # 仅当双方都已完成 FIN 才回收（支持半关闭）
            self._maybe_reap(st)

    def _maybe_reap(self, st):
        """双向 FIN 完成后回收流。"""
        if st._sent_fin and st._recv_fin:
            with self._lock:
                self._streams.pop(st.sid, None)

    # ---- 对外 ----
    def open_stream(self, on_open=None) -> Stream:
        """player 侧打开新流。"""
        with self._lock:
            sid = self._alloc_sid()
            st = Stream(self, sid, opened=False)
            st.on_open = on_open
            self._streams[sid] = st
        try:
            self._send_frame(sid, FRAME_SYN, b"")
        except Exception:
            self._remove_stream(sid)
            raise
        return st

    def _alloc_sid(self):
        while True:
            sid = random.randint(1, 0xFFFF)
            if sid not in self._streams:
                return sid

    MAX_FRAME_PAYLOAD = 32768  # 帧负载上限（len 字段为 2 字节，预留余量）

    def _send_frame(self, sid, typ, payload):
        if len(payload) <= self.MAX_FRAME_PAYLOAD:
            self.kcp.send(_FRAME_HDR.pack(sid, typ, len(payload)) + payload)
        else:
            for i in range(0, len(payload), self.MAX_FRAME_PAYLOAD):
                chunk = payload[i:i + self.MAX_FRAME_PAYLOAD]
                self.kcp.send(_FRAME_HDR.pack(sid, typ, len(chunk)) + chunk)

    def _remove_stream(self, sid):
        with self._lock:
            self._streams.pop(sid, None)

    def close(self):
        with self._lock:
            streams = list(self._streams.values())
            self._streams.clear()
        for st in streams:
            st.eof()
        try:
            self.kcp.close()
        except Exception:
            pass

    @property
    def stream_count(self):
        with self._lock:
            return len(self._streams)
