# -*- coding: utf-8 -*-
"""WebSocket 信令后端：连接自建/公共 WebSocket 信令服务器。

服务端协议见 servers/signaling_server.py 与 docs/协议说明.md。
"""

import json
import logging
import socket
import threading
from urllib.parse import urlparse

from .. import util
from .. import wsproto
from . import SignalingBackend, SignalingError

log = logging.getLogger("mcpeer.signaling.ws")


class WsSignaling(SignalingBackend):
    def __init__(self, url, on_event=None, timeout=10.0):
        super().__init__(on_event=on_event)
        self.url = url
        self.timeout = timeout
        self._conn = None
        self._sock = None
        self._code = None
        self._pending = threading.Event()
        self._pending_ok = False
        self._pending_error = None

    # ---------------- 连接 ----------------
    def connect(self):
        try:
            sock, host, port, path = wsproto.connect_ws(self.url, timeout=self.timeout)
            wsproto.ws_handshake_client(sock, host, port, path, timeout=self.timeout)
        except (OSError, ValueError, ConnectionError) as exc:
            raise SignalingError(f"WebSocket 信令连接失败: {exc}") from exc
        self._sock = sock
        conn = wsproto.WSConnection(sock, on_message=self._on_text, on_close=self._on_close,
                                    name="signaling")
        self._conn = conn
        util.run_thread("ws-signaling-recv", conn.recv_loop)
        self.connected = True
        self._emit({"type": "connected"})
        return True

    def _send(self, msg):
        if not self._conn:
            raise SignalingError("信令未连接")
        self._conn.send_text(json.dumps(msg, ensure_ascii=False))

    def _on_text(self, text):
        try:
            msg = json.loads(text)
        except ValueError:
            return
        t = msg.get("type")
        if t == "created":
            self._pending_ok = bool(msg.get("ok", True))
            if self._pending_ok:
                self.my_id = msg.get("id")
                self.role = msg.get("role")
                self._code = msg.get("code")
            else:
                self._pending_error = msg.get("error", "创建房间失败")
            self._pending.set()
        elif t == "joined":
            self._pending_ok = bool(msg.get("ok", False))
            if self._pending_ok:
                self.my_id = msg.get("id")
                self.role = msg.get("role")
                self._code = msg.get("code")
            else:
                self._pending_error = msg.get("error", "加入房间失败")
            self._pending.set()
        elif t == "msg":
            self._emit({"type": "msg", "from": msg.get("from"), "data": msg.get("data", {})})
        elif t == "peer-joined":
            self._emit({"type": "peer-joined", "id": msg.get("id")})
        elif t == "peer-left":
            self._emit({"type": "peer-left", "id": msg.get("id")})
        elif t == "host-left":
            self._emit({"type": "host-left"})
        elif t == "error":
            self._pending_error = msg.get("message", "信令错误")
            self._pending_ok = False
            self._pending.set()
            self._emit({"type": "error", "message": self._pending_error})

    def _on_close(self):
        self.connected = False
        self._pending_ok = False
        self._pending_error = "信令连接断开"
        self._pending.set()
        self._emit({"type": "closed"})

    # ---------------- 房间 ----------------
    def create_room(self, code_hint=""):
        self._reset_pending()
        self._send({"type": "create", "code": code_hint})
        if not self._pending.wait(self.timeout + 3):
            raise SignalingError("信令响应超时")
        if not self._pending_ok:
            raise SignalingError(self._pending_error or "创建房间失败")
        self._emit({"type": "room-created", "code": self._code, "id": self.my_id})
        return self._code

    def join_room(self, code):
        self._reset_pending()
        self._send({"type": "join", "code": code.upper().strip()})
        if not self._pending.wait(self.timeout + 3):
            raise SignalingError("信令响应超时")
        if not self._pending_ok:
            raise SignalingError(self._pending_error or "加入房间失败")
        self._emit({"type": "room-joined", "code": self._code,
                    "id": self.my_id, "host": "host"})

    def _reset_pending(self):
        self._pending = threading.Event()
        self._pending_ok = False
        self._pending_error = None

    def send_to_peer(self, peer_id, msg):
        try:
            self._send({"type": "msg", "to": peer_id, "data": msg})
            return True
        except SignalingError:
            return False

    def leave(self):
        try:
            self._send({"type": "leave"})
        except SignalingError:
            pass
        self._code = None

    def close(self):
        try:
            self.leave()
        except Exception:
            pass
        if self._conn:
            try:
                self._conn.close()
            except Exception:
                pass
        self.connected = False
        self._emit({"type": "closed"})

    def gather_public(self, udp_sock, stun_servers=None):
        """通过信令服务器的 UDP 回声 / TCP 探测端口获取公网地址。"""
        u = urlparse(self.url)
        host = u.hostname
        base = u.port or (443 if u.scheme == "wss" else 80)
        res = {"udp": None, "tcp": None}
        if not host:
            return res
        # UDP 回声（与打洞 UDP socket 同源，保证 NAT 映射一致）
        old_timeout = None
        try:
            old_timeout = udp_sock.gettimeout()
            udp_sock.settimeout(3.0)
            udp_sock.sendto(b"P", (host, base))
            data, _ = udp_sock.recvfrom(2048)
            j = json.loads(data.decode("utf-8"))
            res["udp"] = (str(j["ip"]), int(j["port"]))
        except Exception:
            pass
        finally:
            try:
                udp_sock.settimeout(old_timeout)
            except OSError:
                pass
        # TCP 探测（信令端口 +1）
        try:
            s = socket.create_connection((host, base + 1), timeout=3.0)
            s.sendall(b"P")
            data = s.recv(2048)
            s.close()
            j = json.loads(data.decode("utf-8"))
            res["tcp"] = (str(j["ip"]), int(j["port"]))
        except Exception:
            pass
        return res
