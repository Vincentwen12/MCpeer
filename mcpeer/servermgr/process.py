# -*- coding: utf-8 -*-
"""MC 服务端进程管理：下载 jar -> 启动 Java 进程 -> 实时日志 -> 停止/重启。"""

import logging
import os
import subprocess
import threading
import time

from .. import util
from . import java as java_mod
from . import mojang

log = logging.getLogger("mcpeer.servermgr.process")


class ServerManager:
    """管理一个本地 MC 服务端进程。"""

    def __init__(self, config, on_log=None, on_status=None):
        self.config = config
        self.on_log = on_log
        self.on_status = on_status
        self.log_buffer = util.RingBuffer(int(config.max_log_lines or 4000))
        self.proc = None
        self.current_version = None
        self.started_at = None
        self._lock = threading.Lock()
        self._last_start = None   # (version, ram_mb, source, eula, custom_jar)

    # ---------------- 日志 ----------------
    def _log(self, line, level="info"):
        self.log_buffer.append(line)
        if self.on_log:
            try:
                self.on_log({"level": level, "line": line})
            except Exception:
                pass

    def _status(self, running):
        if self.on_status:
            try:
                self.on_status({"running": running, "version": self.current_version})
            except Exception:
                pass

    def log_snapshot(self):
        return self.log_buffer.snapshot()

    # ---------------- 启动 ----------------
    def start(self, version, ram_mb, source, eula_consent, custom_jar=""):
        with self._lock:
            if self.proc and self.proc.poll() is None:
                raise RuntimeError("服务端已在运行")
        if not eula_consent:
            raise RuntimeError("请先勾选同意 Minecraft EULA")
        java_path = java_mod.find_java(self.config.java_path)
        if not java_path:
            raise RuntimeError("未找到 Java，请安装 Java 17+ 或在设置中指定 java 路径")
        major = java_mod.java_major_version(java_path)
        if major is None or major < java_mod.MIN_JAVA_MAJOR:
            raise RuntimeError(f"Java 版本过低（检测到 {major}，需要 17+），请安装新版 Java")

        if custom_jar:
            jar = os.path.abspath(custom_jar)
            if not os.path.isfile(jar):
                raise RuntimeError(f"自定义服务端文件不存在: {jar}")
            workdir = os.path.dirname(jar)
            self.current_version = os.path.basename(jar)
        else:
            workdir = os.path.join(self.config.mc_dir_resolved, version)
            os.makedirs(workdir, exist_ok=True)
            jar = os.path.join(workdir, "server.jar")
            if not os.path.isfile(jar):
                self._log(f"正在下载 {version} 服务端 jar…")
                url = mojang.server_jar_url(version, source)
                self._log(f"下载地址: {url}")
                self._download(url, jar)
                self._log("服务端 jar 下载完成")
            self.current_version = version

        # 写入 EULA（用户已在界面确认）
        try:
            with open(os.path.join(workdir, "eula.txt"), "w", encoding="utf-8") as fh:
                fh.write("# 由 MCPeer 依据用户同意写入\n")
                fh.write("eula=true\n")
        except OSError as exc:
            raise RuntimeError(f"无法写入 eula.txt: {exc}") from exc

        ram_mb = max(512, int(ram_mb))
        cmd = [java_path, f"-Xms{min(512, ram_mb)}M", f"-Xmx{ram_mb}M",
               "-jar", jar, "nogui"]
        self._log("启动命令: " + " ".join(cmd))
        self._stopping = False
        self.proc = subprocess.Popen(
            cmd, cwd=workdir, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.started_at = time.time()
        self._last_start = (version, ram_mb, source, eula_consent, custom_jar)
        self._status(True)
        util.run_thread("mc-reader", self._reader_loop)
        util.run_thread("mc-watch", self._watch_loop)
        return True

    def _download(self, url, dest):
        last_pct = -1

        def cb(done, total):
            nonlocal last_pct
            pct = int(done * 100 / total) if total else 0
            if pct >= last_pct + 2 or (total and done >= total):
                last_pct = pct
                self._log(f"下载进度: {pct}% ({util.fmt_bytes(done)}"
                          + (f"/{util.fmt_bytes(total)})" if total else ")"))

        mojang.download(url, dest, progress_cb=cb)

    # ---------------- 日志读取 ----------------
    def _reader_loop(self):
        proc = self.proc
        while proc and proc.poll() is None:
            try:
                line = proc.stdout.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip("\r\n")
            if text:
                self._log(text)
        # 读取剩余输出
        if proc and proc.stdout:
            try:
                for line in proc.stdout:
                    text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if text:
                        self._log(text)
            except (OSError, ValueError):
                pass

    def _watch_loop(self):
        proc = self.proc
        if not proc:
            return
        code = proc.wait()
        self._status(False)
        self._log(f"服务端已退出（退出码 {code}）")

    # ---------------- 停止 / 重启 ----------------
    def stop(self):
        with self._lock:
            proc = self.proc
            if not proc or proc.poll() is not None:
                return
        self._log("正在停止服务端…")
        try:
            if proc.stdin:
                proc.stdin.write(b"stop\n")
                proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        try:
            proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            self._log("停止超时，强制结束进程", "warning")
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()
        self._status(False)

    def restart(self):
        if not self._last_start:
            raise RuntimeError("没有可重启的启动参数")
        self.stop()
        version, ram, source, eula, jar = self._last_start
        time.sleep(1.0)
        self.start(version, ram, source, eula, jar)

    def send_command(self, line):
        with self._lock:
            proc = self.proc
            if not proc or proc.poll() is not None:
                raise RuntimeError("服务端未运行")
        try:
            proc.stdin.write((line + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError(f"命令发送失败: {exc}") from exc

    # ---------------- 状态 ----------------
    def status(self):
        running = self.proc is not None and self.proc.poll() is None
        uptime = int(time.time() - self.started_at) if running and self.started_at else 0
        return {
            "running": running,
            "version": self.current_version,
            "pid": self.proc.pid if running else None,
            "uptime": uptime,
        }

    def shutdown(self):
        try:
            self.stop()
        except Exception:
            pass
