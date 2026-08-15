# -*- coding: utf-8 -*-
"""MCPeer 公共中继服务器（免登录 TCP 中继）。

协议（换行分隔文本）：
  房主:  REG <房间码>   ->  OK   ->  （等待玩家） ->  LINKED -> 双向字节流
  玩家:  JOIN <房间码>  ->  OK   ->  LINKED -> 双向字节流
错误:  BUSY（房间已有房主） / NO_HOST（没有等待的房主） / TIMEOUT / INVALID

部署示例：
  python -m mcpeer.servers.relay --host 0.0.0.0 --port 12001
"""

import argparse
import logging
import select
import socket
import threading
import time

log = logging.getLogger("mcpeer.servers.relay")

HOST_WAIT_TIMEOUT = 900   # 房主等待玩家的最长时间（秒）
PLAYER_WAIT_TIMEOUT = 60  # 玩家等待链接的最长时间（秒）


class RelayRoom:
    def __init__(self, code, host_conn):
        self.code = code
        self.host_conn = host_conn
        self.player_conn = None
        self.created = time.time()


class RelayServer:
    def __init__(self):
        self.rooms = {}          # code -> RelayRoom
        self.lock = threading.Lock()
        self.actual_port = None

    def _send(self, conn, line):
        try:
            conn.sendall((line + "\n").encode("utf-8"))
        except OSError:
            pass

    def handle(self, conn, addr):
        conn.settimeout(PLAYER_WAIT_TIMEOUT)
        try:
            line = conn.recv(256).decode("utf-8", errors="replace").strip()
        except OSError:
            conn.close()
            return
        if not line:
            conn.close()
            return
        parts = line.split()
        if len(parts) != 2:
            self._send(conn, "INVALID")
            conn.close()
            return
        cmd, code = parts[0].upper(), parts[1].upper()
        log.info("%s %s (from %s)", cmd, code, addr[0])
        if cmd == "REG":
            self._handle_reg(conn, code, addr)
        elif cmd == "JOIN":
            self._handle_join(conn, code, addr)
        else:
            self._send(conn, "INVALID")
            conn.close()

    # ---------------- 房主 ----------------
    def _handle_reg(self, conn, code, addr):
        with self.lock:
            if code in self.rooms:
                self._send(conn, "BUSY")
                conn.close()
                return
            self.rooms[code] = RelayRoom(code, conn)
        self._send(conn, "OK")
        # 等待玩家（同时用 MSG_PEEK 监测房主连接是否断开，不消费数据）
        deadline = time.time() + HOST_WAIT_TIMEOUT
        player = None
        while time.time() < deadline:
            r, _, _ = select.select([conn], [], [], 0.5)
            if r:
                try:
                    peeked = conn.recv(1, socket.MSG_PEEK)
                except OSError:
                    peeked = b""
                if peeked == b"":
                    break  # 房主断开
            with self.lock:
                room = self.rooms.get(code)
                if room and room.player_conn:
                    player = room.player_conn
                    break
        if player is None:
            with self.lock:
                self.rooms.pop(code, None)
            self._send(conn, "TIMEOUT")
            conn.close()
            log.info("房主 %s 等待超时，房间 %s 已清理", addr[0], code)
            return
        # 玩家侧 _handle_join 已负责 LINK 并启动泵线程；这里仅确认，不再重复 LINK
        log.info("房主 %s 确认玩家已接入房间 %s", addr[0], code)

    # ---------------- 玩家 ----------------
    def _handle_join(self, conn, code, addr):
        with self.lock:
            room = self.rooms.get(code)
            if not room:
                self._send(conn, "NO_HOST")
                conn.close()
                return
            room.player_conn = conn
        self._send(conn, "OK")
        self._link(room.host_conn, conn, code)

    # ---------------- 链接 ----------------
    def _link(self, host_conn, player_conn, code):
        self._send(host_conn, "LINKED")
        self._send(player_conn, "LINKED")
        log.info("房间 %s 链接成功", code)

        def pump(src, dst):
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        t1 = threading.Thread(target=pump, args=(host_conn, player_conn), daemon=True)
        t2 = threading.Thread(target=pump, args=(player_conn, host_conn), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        with self.lock:
            self.rooms.pop(code, None)
        for c in (host_conn, player_conn):
            try:
                c.close()
            except OSError:
                pass
        log.info("房间 %s 已断开", code)

    # ---------------- 主循环 ----------------
    def serve(self, host, port):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((host, port))
        self.actual_port = srv.getsockname()[1]
        srv.listen(256)
        log.info("中继服务器监听 %s:%s", host, self.actual_port)
        while True:
            try:
                conn, addr = srv.accept()
            except OSError:
                break
            threading.Thread(target=self.handle, args=(conn, addr), daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description="MCPeer 公共中继服务器")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=12001)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    RelayServer().serve(args.host, args.port)


if __name__ == "__main__":
    main()
