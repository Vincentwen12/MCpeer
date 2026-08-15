# -*- coding: utf-8 -*-
"""控制器：串联配置、服务端管理、隧道引擎与 UI 事件。"""

import logging
import os
import queue
import threading

from . import util
from .config import Config
from .net.tunnel import TunnelEngine
from .servermgr import java as java_mod
from .servermgr import mojang
from .servermgr.process import ServerManager

log = logging.getLogger("mcpeer.controller")


class Controller:
    """应用控制器。所有耗时操作在后台线程执行，事件经 post() 投递。"""

    def __init__(self, config=None, data_dir=None):
        self.data_dir = data_dir or util.app_data_dir()
        self.config = config or Config()
        self.events = queue.Queue()
        self.sink = None
        self.servers = ServerManager(
            self.config,
            on_log=self._server_log,
            on_status=self._server_status,
        )
        self.engine = None
        self.versions_cache = None
        self._lock = threading.Lock()

    # ---------------- 事件 ----------------
    def set_sink(self, fn):
        self.sink = fn

    def post(self, ev):
        self.events.put(ev)

    def _server_log(self, ev):
        self.post({"type": "server-log", "level": ev["level"], "line": ev["line"]})

    def _server_status(self, ev):
        self.post({"type": "server-status", "running": ev["running"],
                   "version": ev.get("version")})

    # ---------------- 版本 ----------------
    def fetch_versions(self):
        def work():
            try:
                lst = mojang.fetch_version_list(self.config.download_source)
                with self._lock:
                    self.versions_cache = lst
                self.post({"type": "versions", "list": lst,
                           "source": self.config.download_source})
            except Exception as exc:
                self.post({"type": "versions-error", "message": str(exc)})

        util.run_thread("fetch-versions", work)

    # ---------------- 服务端 ----------------
    def start_server(self, version, ram_mb, eula_consent):
        def work():
            try:
                self.servers.start(version, ram_mb, self.config.download_source,
                                   eula_consent, self.config.custom_jar or "")
                if version and not self.config.custom_jar:
                    self.config.last_version = version
                    self.config.save()
            except Exception as exc:
                self.post({"type": "server-log", "level": "error",
                           "line": f"启动失败: {exc}"})

        util.run_thread("start-server", work)

    def stop_server(self):
        util.run_thread("stop-server", lambda: self.servers.stop())

    def restart_server(self):
        def work():
            try:
                self.servers.restart()
            except Exception as exc:
                self.post({"type": "server-log", "level": "error",
                           "line": f"重启失败: {exc}"})

        util.run_thread("restart-server", work)

    def server_status(self):
        return self.servers.status()

    # ---------------- 隧道 ----------------
    def create_room(self):
        if self._engine_active():
            return
        self.engine = self._new_engine("host")
        self.engine.create_room()

    def join_room(self, code):
        if not code or not code.strip():
            return
        if self._engine_active():
            return
        self.engine = self._new_engine("player")
        self.engine.join_room(code.strip())

    def leave_room(self):
        if self.engine:
            self.engine.leave()

    def _engine_active(self):
        return self.engine is not None and self.engine.state not in ("idle", "error")

    def _new_engine(self, role):
        cfg = {
            "server_host": "127.0.0.1",
            "server_port": int(self.config.server_port or 25565),
            "listen_host": "127.0.0.1",
            "listen_port": int(self.config.listen_port or 25565),
            "signaling_nodes": list(self.config.signaling_nodes),
            "relay_nodes": list(self.config.relay_nodes),
            "stun_servers": list(self.config.stun_servers),
        }
        return TunnelEngine(role, cfg, on_event=self.post)

    def engine_status(self):
        return self.engine.status if self.engine else None

    # ---------------- Java 检测 ----------------
    def detect_java(self):
        path, major, ok = java_mod.check_java(self.config.java_path)
        return {"path": path, "major": major, "ok": ok}

    # ---------------- 设置 ----------------
    def save_settings(self, patch):
        for k, v in patch.items():
            if k in self.config.data:
                self.config.data[k] = v
        self.config.save()

    def server_log_snapshot(self):
        return self.servers.log_snapshot()

    # ---------------- 生命周期 ----------------
    def shutdown(self):
        try:
            if self.engine:
                self.engine.leave()
        except Exception:
            pass
        try:
            self.servers.shutdown()
        except Exception:
            pass
