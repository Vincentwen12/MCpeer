# -*- coding: utf-8 -*-
"""隧道引擎：信令接入 -> 候选交换 -> NAT 打洞/中继降级 -> KCP 可靠流
-> 流复用 -> 本地端口转发。

房主（host）：把本地 MC 服务端（127.0.0.1:<server_port>）暴露给房间内的玩家。
玩家（player）：在本地监听 127.0.0.1:<listen_port>，把流量转发给房主。
"""

import logging
import socket
import threading
import time

from .. import util
from ..relay import client as relay_client
from ..relay.client import RelayError
from ..signaling import SignalingError
from ..signaling.inmem import InMemSignaling
from ..signaling.mqtt import MqttSignaling
from ..signaling.ws import WsSignaling
from .channels import TcpFramedChannel, UdpChannel
from .kcp import Kcp
from .mux import StreamMux
from .punch import Punch

log = logging.getLogger("mcpeer.net.tunnel")

MTU_UDP = 1200
MTU_TCP = 32768
RTT_REPORT_INTERVAL = 2.0


class Session:
    """一对对端之间的隧道会话。"""

    def __init__(self, peer_id):
        self.peer_id = peer_id
        self.channel = None
        self.kcp = None
        self.mux = None
        self.mode = None           # "p2p" | "relay"
        self.udp_sock = None
        self.tcp_listener = None
        self.streams = {}          # sid -> stream（host 侧）
        self._lock = threading.Lock()

    def add_stream(self, stream):
        with self._lock:
            self.streams[stream.sid] = stream

    def remove_stream(self, stream):
        with self._lock:
            self.streams.pop(stream.sid, None)


class TunnelEngine:
    """隧道引擎。on_event 回调接收事件 dict（见模块文档）。"""

    def __init__(self, role, cfg, on_event=None):
        assert role in ("host", "player")
        self.role = role
        self.cfg = cfg
        self.on_event = on_event
        self.log = logging.getLogger("mcpeer.net.tunnel")

        self.backend = None
        self.code = None
        self.state = "idle"
        self.mode = None
        self.rtt_ms = None
        self.sessions = {}           # peer_id -> Session（host）
        self.session = None          # player 的单个 Session
        self.listener = None         # player 本地监听
        self._lock = threading.Lock()
        self._rtt_stop = threading.Event()

    # ---------------- 事件 ----------------
    def _emit(self, ev):
        if self.on_event:
            try:
                self.on_event(ev)
            except Exception:
                self.log.exception("on_event 回调异常")

    def _log(self, message, level="info"):
        self._emit({"type": "log", "level": level, "message": message})
        getattr(self.log, level, self.log.info)(message)

    # ---------------- 对外操作 ----------------
    def create_room(self):
        util.run_thread("tunnel-create", self._create_room_worker)

    def join_room(self, code):
        util.run_thread("tunnel-join", lambda: self._join_room_worker(code))

    def leave(self):
        util.run_thread("tunnel-leave", self._leave_worker)

    # ---------------- 信令 ----------------
    def _connect_signaling(self):
        last_err = "无可用信令节点"
        for node in self.cfg.get("signaling_nodes", []):
            typ = node.get("type")
            url = node.get("url")
            try:
                if typ == "mqtt":
                    b = MqttSignaling(url, on_event=self._on_backend_event, timeout=6)
                elif typ == "ws":
                    b = WsSignaling(url, on_event=self._on_backend_event, timeout=6)
                elif typ == "inmem":
                    b = InMemSignaling(on_event=self._on_backend_event)
                else:
                    continue
                b.connect()
                self.backend = b
                self._log(f"已连接信令节点: {node.get('name') or url}")
                return b
            except SignalingError as exc:
                last_err = str(exc)
                self._log(f"信令节点 {node.get('name') or url} 连接失败: {exc}", "warning")
        raise SignalingError(last_err)

    def _on_backend_event(self, ev):
        t = ev.get("type")
        if t == "room-created":
            self.code = ev.get("code")
            self.state = "room-created"
            self._emit({"type": "room", "code": self.code})
            self._emit({"type": "state", "state": "room-created", "detail": "房间已创建，等待玩家加入…"})
        elif t == "room-joined":
            self.code = ev.get("code")
            self.state = "room-joined"
            self._emit({"type": "state", "state": "room-joined", "detail": "已加入房间，正在打洞…"})
            self._player_start(ev.get("host", "host"))
        elif t == "peer-joined":
            self._host_on_peer_joined(ev.get("id"))
        elif t == "peer-left":
            self._host_on_peer_left(ev.get("id"))
        elif t == "host-left":
            self._teardown("房主已离开房间")
        elif t == "msg":
            self._on_peer_msg(ev.get("from"), ev.get("data"))
        elif t == "error":
            self._emit({"type": "error", "message": ev.get("message", "信令错误")})
        elif t == "closed":
            if self.state not in ("idle",):
                self._teardown("信令连接已断开")

    # ---------------- 候选收集 ----------------
    def _new_sockets(self):
        udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        udp_sock.bind(("0.0.0.0", 0))
        tcp_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp_listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        tcp_listener.bind(("0.0.0.0", 0))
        tcp_listener.listen(16)
        return udp_sock, tcp_listener

    def _gather_candidates(self, udp_sock, tcp_listener):
        local_ips = util.local_ipv4s() + ["127.0.0.1"]
        cands = {
            "local_udp": [(ip, udp_sock.getsockname()[1]) for ip in local_ips],
            "local_tcp": [(ip, tcp_listener.getsockname()[1]) for ip in local_ips],
            "udp_public": None,
            "tcp_public": None,
        }
        try:
            pub = self.backend.gather_public(udp_sock, self.cfg.get("stun_servers"))
            cands["udp_public"] = pub.get("udp")
            cands["tcp_public"] = pub.get("tcp")
        except Exception as exc:
            self._log(f"公网地址探测失败: {exc}", "warning")
        return cands

    def _send_candidates(self, peer_id, cands):
        self.backend.send_to_peer(peer_id, {"kind": "candidates", "candidates": cands})

    def _on_peer_msg(self, peer_id, data):
        if not data or not isinstance(data, dict):
            return
        if data.get("kind") == "candidates":
            if self.role == "host":
                self._host_on_candidates(peer_id, data.get("candidates") or {})
            else:
                self._player_on_candidates(data.get("candidates") or {})

    # ---------------- 房主 ----------------
    def _create_room_worker(self):
        try:
            self._connect_signaling()
            code = self.backend.create_room()
            self.code = code
        except SignalingError as exc:
            self._emit({"type": "error", "message": str(exc)})
            self.state = "error"

    def _host_on_peer_joined(self, pid):
        if not pid or pid == "host":
            return
        with self._lock:
            if pid in self.sessions:
                return
            session = Session(pid)
            self.sessions[pid] = session
        self._log(f"玩家 {pid} 已加入房间，开始打洞…")
        self._emit({"type": "state", "state": "punching", "detail": f"玩家 {pid} 加入，正在打洞…"})
        self._emit({"type": "peers", "count": len(self.sessions)})
        util.run_thread("host-prep", lambda: self._host_prepare(session))

    def _host_prepare(self, session):
        try:
            udp_sock, tcp_listener = self._new_sockets()
            session.udp_sock = udp_sock
            session.tcp_listener = tcp_listener
            cands = self._gather_candidates(udp_sock, tcp_listener)
            session.candidates = cands
            self._send_candidates(session.peer_id, cands)
        except Exception as exc:
            self._log(f"房主准备失败: {exc}", "error")
            self._host_cleanup_session(session)

    def _host_on_candidates(self, pid, peer_cands):
        with self._lock:
            session = self.sessions.get(pid)
        if not session:
            return
        # 等待本端 socket 就绪（对方候选可能先于 prepare 到达）
        deadline = time.monotonic() + 8.0
        while session.udp_sock is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if session.udp_sock is None:
            self._log("socket 准备超时，取消打洞", "warning")
            return
        util.run_thread("host-punch", lambda: self._host_punch(session, peer_cands))

    def _host_punch(self, session, peer_cands):
        if self.cfg.get("force_relay"):
            channel = None
        else:
            self._log(f"正在与 {session.peer_id} 打洞（UDP + TCP 同时打开）…")
            try:
                channel = Punch(peer_cands, session.udp_sock, session.tcp_listener).run(
                    udp_timeout=self.cfg.get("punch_udp_timeout", 9.0),
                    tcp_timeout=self.cfg.get("punch_tcp_timeout", 8.0))
            except Exception as exc:
                self._log(f"打洞异常: {exc}", "warning")
                channel = None
        if channel is None:
            self._log("直连打洞失败，降级到中继节点…")
            channel = self._relay_as_host()
            mode = "relay"
        else:
            mode = "p2p"
        if channel is None:
            self._emit({"type": "error", "message": "打洞与中继均失败，玩家无法连接"})
            self._host_cleanup_session(session)
            return
        self._setup_session(session, channel, mode)
        self._log(f"与 {session.peer_id} 建立连接（{mode}）")

    def _relay_as_host(self):
        for node in self.cfg.get("relay_nodes", []):
            try:
                sock = relay_client.connect_as_host(node, self.code, wait_timeout=900)
                return TcpFramedChannel(sock)
            except RelayError as exc:
                self._log(f"中继节点 {node.get('name') or node.get('host')} 失败: {exc}", "warning")
        return None

    # ---------------- 玩家 ----------------
    def _join_room_worker(self, code):
        try:
            self._connect_signaling()
            self.backend.join_room(code)
        except SignalingError as exc:
            self._emit({"type": "error", "message": str(exc)})
            self.state = "error"

    def _player_start(self, host_id):
        util.run_thread("player-prep", lambda: self._player_prepare(host_id))

    def _player_prepare(self, host_id):
        try:
            udp_sock, tcp_listener = self._new_sockets()
            session = Session(host_id)
            session.udp_sock = udp_sock
            session.tcp_listener = tcp_listener
            with self._lock:
                self.session = session
            cands = self._gather_candidates(udp_sock, tcp_listener)
            session.candidates = cands
            self._send_candidates(host_id, cands)
        except Exception as exc:
            self._log(f"玩家准备失败: {exc}", "error")

    def _player_on_candidates(self, peer_cands):
        # 等待本端 socket 就绪（对方候选可能先于 prepare 到达）
        deadline = time.monotonic() + 8.0
        session = self.session
        while (session is None or session.udp_sock is None) and time.monotonic() < deadline:
            time.sleep(0.05)
            session = self.session
        if session is None or session.udp_sock is None:
            self._log("socket 准备超时，取消打洞", "warning")
            return
        if self.cfg.get("force_relay"):
            channel = None
        else:
            self._log("正在打洞（UDP + TCP 同时打开）…")
            try:
                session = self.session
                channel = Punch(peer_cands, session.udp_sock, session.tcp_listener).run(
                    udp_timeout=self.cfg.get("punch_udp_timeout", 9.0),
                    tcp_timeout=self.cfg.get("punch_tcp_timeout", 8.0))
            except Exception as exc:
                self._log(f"打洞异常: {exc}", "warning")
                channel = None
        if channel is None:
            self._log("直连打洞失败，降级到中继节点…")
            channel = self._relay_as_player()
            mode = "relay"
        else:
            mode = "p2p"
        if channel is None:
            self._emit({"type": "error", "message": "打洞与中继均失败，请检查网络或信令/中继节点配置"})
            return
        self._setup_session(self.session, channel, mode)
        self._log(f"隧道已建立（{mode}），正在启动本地监听…")
        self._start_listener()

    def _relay_as_player(self):
        for node in self.cfg.get("relay_nodes", []):
            try:
                sock = relay_client.connect_as_player(node, self.code)
                return TcpFramedChannel(sock)
            except RelayError as exc:
                self._log(f"中继节点 {node.get('name') or node.get('host')} 失败: {exc}", "warning")
        return None

    # ---------------- 会话建立 ----------------
    def _setup_session(self, session, channel, mode):
        mtu = MTU_UDP if isinstance(channel, UdpChannel) else MTU_TCP
        kcp = Kcp(channel, mtu=mtu)
        mux = StreamMux(kcp, on_stream=lambda st: self._on_stream(session, st))
        session.channel = channel
        session.kcp = kcp
        session.mux = mux
        session.mode = mode
        self.mode = mode
        self.state = "connected"
        kcp.on_dead = lambda: self._on_session_dead(session)
        self._emit({"type": "mode", "mode": mode})
        self._emit({"type": "state", "state": "connected",
                    "detail": "P2P 直连" if mode == "p2p" else "中继模式"})
        self._start_rtt_reporter()

    def _start_rtt_reporter(self):
        if self._rtt_stop.is_set():
            self._rtt_stop = threading.Event()
        if getattr(self, "_rtt_thread_alive", False):
            return
        self._rtt_thread_alive = True

        def report():
            while not self._rtt_stop.is_set():
                time.sleep(RTT_REPORT_INTERVAL)
                kcps = [s.kcp for s in self.sessions.values() if s.kcp]
                if self.session and self.session.kcp:
                    kcps.append(self.session.kcp)
                kcps = [k for k in kcps if k and not k.is_closed]
                if kcps:
                    ms = min(k.rtt_ms for k in kcps)
                    self.rtt_ms = ms
                    self._emit({"type": "rtt", "ms": ms})

        util.run_thread("tunnel-rtt", report)

    # ---------------- 流处理 ----------------
    def _on_stream(self, session, stream):
        """收到对端打开的流（host 侧拨号本地服务端；player 侧一般不会收到）。"""
        if self.role == "host":
            self._host_dial(session, stream)
        else:
            stream.close()

    def _host_dial(self, session, stream):
        host = self.cfg.get("server_host", "127.0.0.1")
        port = int(self.cfg.get("server_port", 25565))
        try:
            conn = socket.create_connection((host, port), timeout=5.0)
        except OSError as exc:
            self._log(f"无法连接本地服务端 {host}:{port}: {exc}", "error")
            stream.close()
            return
        session.add_stream(stream)
        self._pipe(stream, conn)
        self._emit({"type": "streams", "count": len(session.streams)})

    def _pipe(self, stream, conn):
        session = None
        for s in list(self.sessions.values()):
            if stream.sid in s.streams:
                session = s
                break
        if session is None and self.session is not None:
            session = self.session

        def tcp_to_stream():
            while True:
                try:
                    data = conn.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    try:
                        stream.close()
                    except Exception:
                        pass
                    break
                try:
                    stream.send(data)
                except Exception:
                    break
            try:
                conn.close()
            except OSError:
                pass

        def stream_to_tcp():
            while True:
                try:
                    chunk = stream.read(timeout=1.0)
                except TimeoutError:
                    continue
                if chunk is None:
                    try:
                        conn.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    break
                try:
                    conn.sendall(chunk)
                except OSError:
                    break
            try:
                conn.close()
            except OSError:
                pass

        util.run_thread("pipe-t2s", tcp_to_stream)
        util.run_thread("pipe-s2t", stream_to_tcp)

        def cleanup():
            time.sleep(0.5)
            if session:
                session.remove_stream(stream)
            self._emit({"type": "streams", "count": len(session.streams) if session else 0})

        util.run_thread("pipe-cleanup", cleanup)

    # ---------------- 玩家本地监听 ----------------
    def _start_listener(self):
        if self.listener is not None:
            return
        host = self.cfg.get("listen_host", "127.0.0.1")
        port = int(self.cfg.get("listen_port", 25565))
        actual = None
        listener = None
        for attempt in range(30):
            p = port if attempt == 0 else port + attempt
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((host, p))
                s.listen(16)
                listener = s
                actual = s.getsockname()[1]
                break
            except OSError:
                continue
        if listener is None:
            self._emit({"type": "error", "message": "无法绑定本地监听端口"})
            return
        self.listener = listener
        self._emit({"type": "local-address", "host": host, "port": actual})
        self._log(f"本地监听已启动: {host}:{actual} —— 在游戏里连接此地址即可加入")
        util.run_thread("player-listen", lambda: self._accept_loop(listener, actual))

    def _accept_loop(self, listener, port):
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                break
            session = self.session
            if session is None or session.mux is None:
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            try:
                stream = session.mux.open_stream()
                self._pipe(stream, conn)
            except Exception:
                try:
                    conn.close()
                except OSError:
                    pass

    # ---------------- 清理 ----------------
    def _on_session_dead(self, session):
        self._log("隧道连接已断开", "warning")
        if self.role == "player":
            self._teardown("与房主的连接已断开")
        else:
            self._host_cleanup_session(session)
            self._emit({"type": "peers", "count": len(self.sessions)})

    def _host_on_peer_left(self, pid):
        with self._lock:
            session = self.sessions.pop(pid, None)
        if session:
            self._close_session(session)
            self._log(f"玩家 {pid} 已离开")
            self._emit({"type": "peers", "count": len(self.sessions)})

    def _host_cleanup_session(self, session):
        with self._lock:
            self.sessions.pop(session.peer_id, None)
        self._close_session(session)

    def _close_session(self, session):
        try:
            if session.mux:
                session.mux.close()
            elif session.channel:
                session.channel.close()
        except Exception:
            pass
        for sock in (session.udp_sock, session.tcp_listener):
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass

    def _teardown(self, reason):
        with self._lock:
            sessions = list(self.sessions.values())
            self.sessions.clear()
            session = self.session
            self.session = None
        for s in sessions:
            self._close_session(s)
        if session:
            self._close_session(session)
        if self.listener:
            try:
                self.listener.close()
            except OSError:
                pass
            self.listener = None
        self._rtt_stop.set()
        self._rtt_thread_alive = False
        self.state = "idle"
        self.mode = None
        self._emit({"type": "disconnected", "reason": reason})

    def _leave_worker(self):
        reason = "已主动断开"
        if self.backend:
            try:
                self.backend.leave()
            except Exception:
                pass
        self._teardown(reason)
        if self.backend:
            try:
                self.backend.close()
            except Exception:
                pass
        self._emit({"type": "state", "state": "idle", "detail": "已断开"})

    # ---------------- 状态 ----------------
    @property
    def status(self):
        peers = len(self.sessions) + (1 if self.session else 0)
        return {
            "state": self.state,
            "role": self.role,
            "code": self.code,
            "mode": self.mode,
            "rtt_ms": self.rtt_ms,
            "peers": peers,
            "local_port": (self.listener.getsockname()[1]
                           if self.listener else None),
        }
