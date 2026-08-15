# -*- coding: utf-8 -*-
"""数据报通道：KCP 运行在任意数据报通道之上。

- UdpChannel：UDP 打洞通道（对端地址可为空，首个来包者即对端）。
- TcpFramedChannel：TCP 成帧通道（4 字节大端长度前缀），用于 TCP 打洞与中继链路。
"""

import logging
import socket
import struct
import threading

from .. import util

log = logging.getLogger("mcpeer.net.channels")


class DatagramChannel:
    """接口：send(data)；回调 on_datagram(data)、on_dead()。"""

    def __init__(self):
        self.on_datagram = None
        self.on_dead = None

    def send(self, data):  # pragma: no cover - 接口
        raise NotImplementedError

    def close(self):  # pragma: no cover - 接口
        raise NotImplementedError

    @property
    def name(self):
        return type(self).__name__


class UdpChannel(DatagramChannel):
    """UDP 通道：从给定 socket 收发。"""

    def __init__(self, sock, peer_addr=None):
        super().__init__()
        self.sock = sock
        self.peer_addr = peer_addr
        self.closed = False
        util.run_thread("udp-recv", self._recv_loop)

    def _recv_loop(self):
        while not self.closed:
            try:
                data, addr = self.sock.recvfrom(65535)
            except OSError:
                break
            if self.closed:
                break
            if self.peer_addr is None:
                self.peer_addr = addr
            if self.on_datagram:
                try:
                    self.on_datagram(data)
                except Exception:
                    log.exception("UDP 数据分发异常")
        if not self.closed and self.on_dead:
            self.on_dead()

    def send(self, data):
        if self.closed or self.peer_addr is None:
            return False
        try:
            self.sock.sendto(data, self.peer_addr)
            return True
        except OSError:
            return False

    def set_peer(self, addr):
        self.peer_addr = addr

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


class TcpFramedChannel(DatagramChannel):
    """TCP 成帧通道。"""

    MAX_FRAME = 1 << 20

    def __init__(self, sock):
        super().__init__()
        self.sock = sock
        self.closed = False
        self._send_lock = threading.Lock()
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        util.run_thread("tcp-recv", self._recv_loop)

    def _recv_loop(self):
        buf = b""
        try:
            while not self.closed:
                while len(buf) < 4:
                    chunk = self.sock.recv(65536)
                    if not chunk:
                        raise ConnectionError("EOF")
                    buf += chunk
                ln = struct.unpack(">I", buf[:4])[0]
                buf = buf[4:]
                if ln > self.MAX_FRAME:
                    raise ValueError("帧过大")
                while len(buf) < ln:
                    chunk = self.sock.recv(65536)
                    if not chunk:
                        raise ConnectionError("EOF")
                    buf += chunk
                frame, buf = buf[:ln], buf[ln:]
                if self.on_datagram:
                    try:
                        self.on_datagram(frame)
                    except Exception:
                        log.exception("TCP 帧分发异常")
        except (ConnectionError, OSError, ValueError):
            pass
        finally:
            self.closed = True
            try:
                self.sock.close()
            except OSError:
                pass
            if self.on_dead:
                self.on_dead()

    def send(self, data):
        if self.closed:
            return False
        try:
            with self._send_lock:
                self.sock.sendall(struct.pack(">I", len(data)) + data)
            return True
        except OSError:
            return False

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass
