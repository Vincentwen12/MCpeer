# -*- coding: utf-8 -*-
"""中继客户端：打洞失败时通过公共中继节点转发流量。"""

import logging
import socket
import time

log = logging.getLogger("mcpeer.relay.client")

RELAY_HANDSHAKE_TIMEOUT = 20.0


class RelayError(Exception):
    pass


class _LineReader:
    """带残留缓冲的行读取器（避免同批到达的多行被丢弃）。"""

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def read_line(self, timeout):
        self.sock.settimeout(timeout)
        while b"\n" not in self.buf:
            chunk = self.sock.recv(256)
            if not chunk:
                raise RelayError("中继连接被关闭")
            self.buf += chunk
        line, _, rest = self.buf.partition(b"\n")
        self.buf = rest
        return line.decode("utf-8", errors="replace").strip()


def _dial(node, timeout):
    host = node.get("host")
    port = int(node.get("port", 12001))
    try:
        return socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise RelayError(f"无法连接中继节点 {host}:{port}: {exc}") from exc


def connect_as_host(node, code, wait_timeout=900.0, retries=3, retry_delay=0.6):
    """房主接入中继：注册房间码并等待玩家；返回已连接的 socket（LINKED 后）。

    房主与玩家可能竞争到达，BUSY 时重试几次。
    """
    last = None
    for attempt in range(retries):
        try:
            return _reg_once(node, code, wait_timeout)
        except RelayError as exc:
            last = exc
            if "BUSY" in str(exc) and attempt < retries - 1:
                time.sleep(retry_delay)
                continue
            raise
    raise last  # pragma: no cover


def _reg_once(node, code, wait_timeout):
    sock = _dial(node, RELAY_HANDSHAKE_TIMEOUT)
    reader = _LineReader(sock)
    try:
        sock.sendall(f"REG {code}\n".encode("utf-8"))
        resp = reader.read_line(RELAY_HANDSHAKE_TIMEOUT)
        if resp != "OK":
            sock.close()
            raise RelayError(f"中继注册失败: {resp}")
        resp = reader.read_line(wait_timeout)
        if resp != "LINKED":
            sock.close()
            raise RelayError(f"中继等待超时: {resp}")
        sock.settimeout(None)
        return sock
    except RelayError:
        try:
            sock.close()
        except OSError:
            pass
        raise


def connect_as_player(node, code, wait_timeout=RELAY_HANDSHAKE_TIMEOUT,
                      retries=8, retry_delay=0.6):
    """玩家接入中继：加入房间；返回已连接的 socket（LINKED 后）。

    房主可能尚未注册，NO_HOST 时重试，避免竞态导致失败。
    """
    last = None
    for attempt in range(retries):
        try:
            return _join_once(node, code, wait_timeout)
        except RelayError as exc:
            last = exc
            if "NO_HOST" in str(exc) and attempt < retries - 1:
                time.sleep(retry_delay)
                continue
            raise
    raise last  # pragma: no cover


def _join_once(node, code, wait_timeout):
    sock = _dial(node, RELAY_HANDSHAKE_TIMEOUT)
    reader = _LineReader(sock)
    try:
        sock.sendall(f"JOIN {code}\n".encode("utf-8"))
        resp = reader.read_line(wait_timeout)
        if resp != "OK":
            sock.close()
            raise RelayError(f"中继加入失败: {resp}")
        resp = reader.read_line(wait_timeout)
        if resp != "LINKED":
            sock.close()
            raise RelayError(f"中继链接失败: {resp}")
        sock.settimeout(None)
        return sock
    except RelayError:
        try:
            sock.close()
        except OSError:
            pass
        raise
