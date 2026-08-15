# -*- coding: utf-8 -*-
"""端到端自检：在本地完整跑一遍「房主创建房间 → 玩家加入 → 打洞建隧道
→ 本地端口转发 → 数据回环」，验证工具核心链路可用。"""

import logging
import os
import socket
import threading
import time

log = logging.getLogger("mcpeer.selftest")


class EchoServer:
    """回显 TCP 服务（模拟本地 MC 服务端）。"""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                break
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    @staticmethod
    def _echo(conn):
        try:
            while True:
                data = conn.recv(65536)
                if not data:
                    break
                conn.sendall(data)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass


def _wait_event(engine, etype, timeout=15.0):
    """等待引擎事件。返回 (ok, event)。"""
    q = []
    done = threading.Event()
    orig = engine.on_event

    def wrap(ev):
        if orig:
            try:
                orig(ev)
            except Exception:
                pass
        if ev.get("type") == etype:
            q.append(ev)
            done.set()

    engine.on_event = wrap
    done.wait(timeout)
    return (True, q[0]) if q else (False, None)


def _wait_log(engine, text, timeout=20.0):
    q = []
    done = threading.Event()
    orig = engine.on_event

    def wrap(ev):
        if orig:
            try:
                orig(ev)
            except Exception:
                pass
        if ev.get("type") == "log" and text in ev.get("message", ""):
            q.append(ev)
            done.set()

    engine.on_event = wrap
    done.wait(timeout)
    return bool(q)


def run_selftest(force_relay=False):
    """运行自检。force_relay=True 时强制走中继（需要本地中继服务器，测试环境使用）。"""
    from .net.tunnel import TunnelEngine
    from .signaling.inmem import InMemSignaling

    results = []
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        results.append((name, bool(cond), detail))
        if not cond:
            ok = False
        print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")

    echo = EchoServer()
    try:
        # 1. 房主创建房间
        host = TunnelEngine("host", {
            "server_host": "127.0.0.1",
            "server_port": echo.port,
            "signaling_nodes": [{"type": "inmem", "url": ""}],
            "relay_nodes": [],
            "stun_servers": [],
            "force_relay": force_relay,
        })
        host.create_room()
        ok1, ev = _wait_event(host, "room", 15)
        check("房主创建房间", ok1, ev.get("code", "") if ev else "")

        # 2. 玩家加入
        player = TunnelEngine("player", {
            "listen_host": "127.0.0.1",
            "listen_port": 0,
            "signaling_nodes": [{"type": "inmem", "url": ""}],
            "relay_nodes": [],
            "stun_servers": [],
            "force_relay": force_relay,
        })
        player.join_room(ev["code"])
        ok2, ev2 = _wait_event(player, "local-address", 20)
        check("玩家加入并建立隧道", ok2, f"本地地址 {ev2.get('host')}:{ev2.get('port')}" if ev2 else "")

        if ok2:
            # 3. 数据回环测试
            addr = (ev2["host"], ev2["port"])
            payload = os.urandom(256 * 1024)
            try:
                conn = socket.create_connection(addr, timeout=10)
                conn.settimeout(15)
                conn.sendall(payload)
                got = b""
                while len(got) < len(payload):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    got += chunk
                conn.close()
                check("隧道数据回环（256KB）", got == payload,
                      f"收到 {len(got)}/{len(payload)} 字节")
            except OSError as exc:
                check("隧道数据回环（256KB）", False, str(exc))

            # 4. 短数据
            try:
                conn = socket.create_connection(addr, timeout=10)
                conn.settimeout(10)
                conn.sendall(b"MCPeer-test")
                got = conn.recv(64)
                conn.close()
                check("隧道短数据回环", got == b"MCPeer-test", got.decode(errors="replace"))
            except OSError as exc:
                check("隧道短数据回环", False, str(exc))

        # 5. 玩家离开，房主感知
        player.leave()
        time.sleep(1.5)
        check("玩家离开后房主会话清理", len(host.sessions) == 0)
        host.leave()
    finally:
        echo.close()

    print(f"\n自检结果: {'全部通过 ✓' if ok else '存在失败项 ✗'}")
    return ok


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(0 if run_selftest() else 1)
