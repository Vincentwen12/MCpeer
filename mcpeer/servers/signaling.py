# -*- coding: utf-8 -*-
"""MCPeer 公共信令服务器（免登录、无状态、轻量）。

提供三类服务（端口可用命令行参数调整）：
  - WebSocket 信令（默认 9600/ws）：房间创建、加入、消息转发
  - UDP 回声（默认 9600/udp）：客户端获取公网 UDP 地址（打洞候选）
  - TCP 探测（默认 9601）：客户端获取公网 TCP 地址（TCP 同时打开候选）

部署示例：
  python -m mcpeer.servers.signaling --host 0.0.0.0 --ws 9600 --udp 9600 --probe 9601
"""

import argparse
import json
import logging
import secrets
import socket
import threading

from ..util import random_code
from ..wsproto import WSConnection, ws_handshake_server

log = logging.getLogger("mcpeer.servers.signaling")


class RoomServer:
    """房间表 + 消息路由。"""

    def __init__(self):
        self.rooms = {}        # code -> {"host": ws, "members": {id: ws}}
        self.lock = threading.Lock()

    def _gen_code(self):
        for _ in range(20):
            code = random_code()
            if code not in self.rooms:
                return code
        return None

    def on_message(self, conn, text):
        try:
            msg = json.loads(text)
        except ValueError:
            return
        t = msg.get("type")
        if t == "create":
            self._create(conn, msg)
        elif t == "join":
            self._join(conn, msg)
        elif t == "msg":
            self._msg(conn, msg)
        elif t == "leave":
            self._drop(conn)
        elif t == "ping":
            conn.send_text(json.dumps({"type": "pong"}))

    def _create(self, conn, msg):
        hint = str(msg.get("code") or "").strip().upper()
        with self.lock:
            if hint and hint in self.rooms:
                conn.send_text(json.dumps({"type": "created", "ok": False,
                                           "error": "房间码已被占用"}))
                return
            code = hint or self._gen_code()
            if code is None:
                conn.send_text(json.dumps({"type": "created", "ok": False,
                                           "error": "无法分配房间码，请重试"}))
                return
            self.rooms[code] = {"host": conn, "members": {"host": conn}}
            conn.member = ("host", code)
        conn.send_text(json.dumps({"type": "created", "ok": True, "code": code,
                                   "id": "host", "role": "host"}))
        log.info("房间 %s 已创建（%s）", code, conn.peer)

    def _join(self, conn, msg):
        code = str(msg.get("code") or "").strip().upper()
        with self.lock:
            room = self.rooms.get(code)
            if not room or room.get("host") is None:
                conn.send_text(json.dumps({"type": "joined", "ok": False,
                                           "error": "房间不存在或房主已离开"}))
                return
            pid = "p" + secrets.token_hex(4)
            room["members"][pid] = conn
            conn.member = (pid, code)
            host = room["host"]
        conn.send_text(json.dumps({"type": "joined", "ok": True, "id": pid,
                                   "role": "player", "host": "host", "code": code}))
        host.send_text(json.dumps({"type": "peer-joined", "id": pid}))
        log.info("玩家 %s 加入房间 %s（%s）", pid, code, conn.peer)

    def _msg(self, conn, msg):
        member = getattr(conn, "member", None)
        if not member:
            return
        fid, code = member
        to = msg.get("to")
        data = msg.get("data")
        with self.lock:
            room = self.rooms.get(code)
            target = room["members"].get(to) if room and to else None
        if target:
            target.send_text(json.dumps({"type": "msg", "from": fid, "data": data}))

    def _drop(self, conn):
        member = getattr(conn, "member", None)
        if not member:
            return
        fid, code = member
        with self.lock:
            room = self.rooms.get(code)
            if not room:
                return
            if fid == "host":
                others = [m for i, m in room["members"].items() if i != "host"]
                del self.rooms[code]
                room = None
            else:
                room["members"].pop(fid, None)
                host = room["host"]
        if room is None:
            log.info("房间 %s 已关闭", code)
            for m in others:
                try:
                    m.send_text(json.dumps({"type": "host-left"}))
                except Exception:
                    pass
        else:
            try:
                host.send_text(json.dumps({"type": "peer-left", "id": fid}))
            except Exception:
                pass

    def cleanup(self, conn):
        self._drop(conn)


def serve_ws(server, host, port, on_ready=None):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(256)
    if on_ready:
        on_ready(srv.getsockname()[1])
    log.info("WebSocket 信令监听 %s:%s/ws", host, srv.getsockname()[1])

    def handle(conn, addr):
        try:
            info = ws_handshake_server(conn)
        except OSError:
            conn.close()
            return
        if info is None:
            try:
                conn.close()
            except OSError:
                pass
            return
        ws = WSConnection(conn, on_message=lambda t: server.on_message(ws, t),
                          on_close=lambda: server.cleanup(ws), name=f"conn-{addr[0]}")
        ws.peer = f"{addr[0]}:{addr[1]}"
        try:
            ws.recv_loop()
        except Exception:
            pass
        finally:
            server.cleanup(ws)

    while True:
        try:
            conn, addr = srv.accept()
        except OSError:
            break
        threading.Thread(target=handle, args=(conn, addr), daemon=True).start()


def serve_udp_echo(host, port, on_ready=None):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((host, port))
    if on_ready:
        on_ready(s.getsockname()[1])
    log.info("UDP 回声监听 %s:%s/udp", host, s.getsockname()[1])
    while True:
        try:
            data, addr = s.recvfrom(2048)
        except OSError:
            break
        reply = json.dumps({"ip": addr[0], "port": addr[1]}).encode("utf-8")
        try:
            s.sendto(reply, addr)
        except OSError:
            pass


def serve_tcp_probe(host, port, on_ready=None):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(64)
    if on_ready:
        on_ready(srv.getsockname()[1])
    log.info("TCP 探测监听 %s:%s", host, srv.getsockname()[1])

    def handle(conn, addr):
        try:
            conn.recv(16)
            conn.sendall(json.dumps({"ip": addr[0], "port": addr[1]}).encode("utf-8"))
        except OSError:
            pass
        finally:
            conn.close()

    while True:
        try:
            conn, addr = srv.accept()
        except OSError:
            break
        threading.Thread(target=handle, args=(conn, addr), daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description="MCPeer 公共信令服务器")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--ws", type=int, default=9600, help="WebSocket 信令端口")
    ap.add_argument("--udp", type=int, default=9600, help="UDP 回声端口（公网地址探测）")
    ap.add_argument("--probe", type=int, default=9601, help="TCP 探测端口")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    server = RoomServer()
    threads = [
        threading.Thread(target=serve_ws, args=(server, args.host, args.ws), daemon=True),
        threading.Thread(target=serve_udp_echo, args=(args.host, args.udp), daemon=True),
        threading.Thread(target=serve_tcp_probe, args=(args.host, args.probe), daemon=True),
    ]
    for t in threads:
        t.start()
    log.info("MCPeer 信令服务器已启动（ws:%s udp:%s probe:%s）", args.ws, args.udp, args.probe)
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
