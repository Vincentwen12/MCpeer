# -*- coding: utf-8 -*-
"""WebSocket (RFC 6455) 编解码 —— 纯标准库实现，供信令客户端与信令服务器共用。"""

import base64
import hashlib
import logging
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlparse

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

log = logging.getLogger("mcpeer.wsproto")


def _mask(payload, key):
    return bytes(b ^ key[i & 3] for i, b in enumerate(payload))


def encode_frame(opcode, payload=b"", mask=False):
    """编码单个 WebSocket 帧。"""
    out = bytearray([0x80 | (opcode & 0x0F)])
    ln = len(payload)
    mbit = 0x80 if mask else 0
    if ln < 126:
        out.append(mbit | ln)
    elif ln < 0x10000:
        out.append(mbit | 126)
        out += struct.pack(">H", ln)
    else:
        out.append(mbit | 127)
        out += struct.pack(">Q", ln)
    if mask:
        key = os.urandom(4)
        out += key
        out += _mask(payload, key)
    else:
        out += payload
    return bytes(out)


class FrameReader:
    """从 socket 读取 WebSocket 帧。"""

    def __init__(self, sock, max_message=16 * 1024 * 1024):
        self.sock = sock
        self.buf = b""
        self.max_message = max_message

    def _read_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def read_frame(self):
        b0, b1 = self._read_exact(2)
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        ln = b1 & 0x7F
        if ln == 126:
            ln = struct.unpack(">H", self._read_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack(">Q", self._read_exact(8))[0]
        if ln > self.max_message:
            raise ValueError("消息过大")
        if masked:
            key = self._read_exact(4)
            payload = _mask(self._read_exact(ln), key)
        else:
            payload = self._read_exact(ln)
        return fin, opcode, payload


class WSConnection:
    """已建立连接之上的 WebSocket 会话（负责分帧、分片、Ping/Pong、Close）。"""

    def __init__(self, sock, on_message=None, on_close=None, name="ws"):
        self.sock = sock
        self.reader = FrameReader(sock)
        self.on_message = on_message          # callable(str) 文本消息
        self.on_close = on_close              # callable()
        self.name = name
        self._send_lock = threading.Lock()
        self.closed = False

    # ---------- 发送 ----------
    def send_text(self, text):
        self._send(OP_TEXT, text.encode("utf-8"))

    def send_binary(self, payload):
        self._send(OP_BINARY, payload)

    def _send(self, opcode, payload):
        with self._send_lock:
            if self.closed:
                raise ConnectionError("连接已关闭")
            self.sock.sendall(encode_frame(opcode, payload, mask=False))

    def ping(self, payload=b""):
        with self._send_lock:
            if not self.closed:
                try:
                    self.sock.sendall(encode_frame(OP_PING, payload, mask=False))
                except OSError:
                    pass

    def close(self, code=1000, reason=""):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.sendall(encode_frame(OP_CLOSE, struct.pack(">H", code) + reason.encode("utf-8")[:120]))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    # ---------- 接收 ----------
    def recv_loop(self):
        """阻塞读取帧并分发（在独立线程中运行）。"""
        try:
            frag_opcode = None
            frag_payload = b""
            while not self.closed:
                fin, opcode, payload = self.reader.read_frame()
                if opcode == OP_PING:
                    self._send(OP_PONG, payload)
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_CLOSE:
                    break
                if opcode == OP_CONT:
                    if frag_opcode is None:
                        frag_opcode = OP_BINARY
                    frag_payload += payload
                    if fin:
                        self._dispatch(frag_opcode, frag_payload)
                        frag_opcode = None
                        frag_payload = b""
                else:
                    if fin:
                        self._dispatch(opcode, payload)
                    else:
                        frag_opcode = opcode
                        frag_payload = payload
        except (ConnectionError, OSError, ValueError) as exc:
            log.debug("[%s] 接收结束: %s", self.name, exc)
        finally:
            self.closed = True
            try:
                self.sock.close()
            except OSError:
                pass
            if self.on_close:
                try:
                    self.on_close()
                except Exception:
                    log.exception("[%s] on_close 回调异常", self.name)

    def _dispatch(self, opcode, payload):
        if opcode == OP_TEXT:
            text = payload.decode("utf-8", errors="replace")
            if self.on_message:
                try:
                    self.on_message(text)
                except Exception:
                    log.exception("[%s] on_message 回调异常", self.name)
        elif opcode == OP_BINARY:
            if self.on_message:
                try:
                    self.on_message(payload)
                except Exception:
                    log.exception("[%s] on_message 回调异常", self.name)


# ---------------- 握手 ----------------

def _read_http_response(sock, max_head=64 * 1024):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("连接已关闭")
        data += chunk
        if len(data) > max_head:
            raise ValueError("HTTP 头过大")
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1", errors="replace").split("\r\n")
    parts = lines[0].split(" ", 2)
    code = int(parts[1]) if len(parts) > 1 else 0
    reason = parts[2] if len(parts) > 2 else ""
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
    return {"status": (code, reason), "headers": headers, "rest": rest}


def ws_handshake_client(sock, host, port, path="/ws", timeout=10):
    """客户端发起 WebSocket 握手；成功后返回响应头 dict。"""
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    )
    sock.sendall(req.encode("latin-1"))
    resp = _read_http_response(sock)
    if resp["status"][0] != 101:
        raise ConnectionError(f"WebSocket 握手失败: {resp['status']}")
    accept = resp["headers"].get("sec-websocket-accept", "")
    expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    if accept != expected:
        raise ConnectionError("Sec-WebSocket-Accept 校验失败")
    sock.settimeout(None)
    return resp


def _send_http_error(sock, code, message):
    reason = {400: "Bad Request", 404: "Not Found", 500: "Internal Server Error"}.get(code, "Error")
    body = f"<h1>{code} {reason}</h1><p>{message}</p>".encode("utf-8")
    resp = (
        f"HTTP/1.1 {code} {reason}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("latin-1") + body
    try:
        sock.sendall(resp)
    except OSError:
        pass


def ws_handshake_server(sock):
    """服务器端处理升级请求；成功返回 {'method','path','headers'}，失败返回 None。"""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            return None
        data += chunk
        if len(data) > 64 * 1024:
            break
    head, _, _ = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1", errors="replace").split("\r\n")
    if not lines:
        return None
    parts = lines[0].split(" ")
    if len(parts) < 2:
        return None
    method, path = parts[0], parts[1]
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
    if method != "GET" or headers.get("upgrade", "").lower() != "websocket":
        _send_http_error(sock, 400, "Not a WebSocket upgrade")
        return None
    key = headers.get("sec-websocket-key", "")
    if not key:
        _send_http_error(sock, 400, "Missing Sec-WebSocket-Key")
        return None
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    )
    sock.sendall(resp.encode("latin-1"))
    return {"method": method, "path": path, "headers": headers}


def connect_ws(url, timeout=10):
    """连接 ws:// 或 wss:// 地址，返回 (sock, host, port, path)。"""
    u = urlparse(url)
    if u.scheme not in ("ws", "wss"):
        raise ValueError(f"不支持的 WebSocket 协议: {u.scheme}")
    secure = u.scheme == "wss"
    host = u.hostname
    port = u.port or (443 if secure else 80)
    path = u.path or "/"
    if u.query:
        path += "?" + u.query
    sock = socket.create_connection((host, port), timeout=timeout)
    if secure:
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(sock, server_hostname=host)
    return sock, host, port, path
