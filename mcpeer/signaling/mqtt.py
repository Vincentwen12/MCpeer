# -*- coding: utf-8 -*-
"""MQTT 信令后端：使用公共免登录 MQTT 代理（零部署、开箱即用）。

主题约定（TOPIC_BASE 可配置以避免与社区冲突）：
    <base>/<code>/meta            房主在线标记（retained，带时间戳）
    <base>/<code>/host            玩家 -> 房主
    <base>/<code>/players/<pid>   房主 -> 指定玩家

消息负载为 JSON：{"ev": "hello|welcome|bye|host-bye|msg", "pid"/"data": ...}
"""

import json
import logging
import secrets
import threading
import time

from .. import util
from . import SignalingBackend, SignalingError
from .mqtt_client import MqttClient, MqttError

log = logging.getLogger("mcpeer.signaling.mqtt")

TOPIC_BASE = "mcpeer/v1"
META_FRESH_SECONDS = 120


class MqttSignaling(SignalingBackend):
    def __init__(self, url, on_event=None, timeout=10.0):
        super().__init__(on_event=on_event)
        self.url = url
        self.timeout = timeout
        self._client = None
        self._code = None
        self._pid = None
        self._refresh_stop = threading.Event()

    # ---------------- 连接 ----------------
    def connect(self):
        try:
            client = MqttClient(self.url)
            client.connect(self.timeout)
        except MqttError as exc:
            raise SignalingError(str(exc)) from exc
        client.on_message = self._on_message
        self._client = client
        self.connected = True
        self._emit({"type": "connected"})
        return True

    # ---------------- 房间 ----------------
    def create_room(self, code_hint=""):
        client = self._client
        for _ in range(8):
            code = (code_hint or util.random_code()).upper()
            meta = f"{TOPIC_BASE}/{code}/meta"
            # 订阅 meta，检查是否已有留存（房主在线）
            client.subscribe([(meta, 0)], timeout=self.timeout)
            occupied = self._check_meta_occupied(meta)
            if occupied:
                continue
            # 抢占：发布留存 meta
            client.publish(meta, json.dumps({"host": 1, "ts": int(time.time())}).encode(),
                           qos=0, retain=True)
            time.sleep(0.3)
            # 再次确认（降低并发冲突概率）
            if self._check_meta_occupied(meta):
                client.publish(meta, b"", retain=True)
                continue
            self._code = code
            self.my_id = "host"
            self.role = "host"
            client.subscribe([(f"{TOPIC_BASE}/{code}/players/+", 1)], timeout=self.timeout)
            util.run_thread("mqtt-meta-refresh", self._meta_refresh_loop)
            self._emit({"type": "room-created", "code": code, "id": "host"})
            return code
        raise SignalingError("无法分配房间码，请重试")

    def _check_meta_occupied(self, meta):
        """订阅后等待留存消息；返回 True 表示房间已被占用。"""
        result = {}

        def on_msg(topic, payload):
            if topic == meta:
                try:
                    j = json.loads(payload.decode("utf-8"))
                    ts = int(j.get("ts", 0))
                    if time.time() - ts < META_FRESH_SECONDS:
                        result["occupied"] = True
                except (ValueError, KeyError):
                    pass

        old = self._client.on_message
        self._client.on_message = lambda t, p: (on_msg(t, p), old(t, p))[1]
        time.sleep(1.0)
        self._client.on_message = old
        return bool(result.get("occupied"))

    def _meta_refresh_loop(self):
        while not self._refresh_stop.is_set() and self.connected:
            time.sleep(20)
            try:
                self._client.publish(
                    f"{TOPIC_BASE}/{self._code}/meta",
                    json.dumps({"host": 1, "ts": int(time.time())}).encode(),
                    qos=0, retain=True,
                )
            except Exception:
                break

    def join_room(self, code):
        client = self._client
        code = code.upper().strip()
        meta = f"{TOPIC_BASE}/{code}/meta"
        host_topic = f"{TOPIC_BASE}/{code}/host"
        pid = "p" + secrets.token_hex(4)
        self._pid = pid
        my_topic = f"{TOPIC_BASE}/{code}/players/{pid}"
        client.subscribe([(meta, 0), (my_topic, 1)], timeout=self.timeout)
        # 检查房主在线
        host_online = self._wait_host_online(meta)
        if not host_online:
            raise SignalingError("房间不存在或房主不在线")
        # 订阅房主话题（房主 -> 玩家消息从这里收）并打招呼
        client.subscribe([(host_topic, 1)], timeout=self.timeout)
        client.publish(host_topic, json.dumps({"ev": "hello", "pid": pid}).encode(), qos=1)
        self._code = code
        self.my_id = pid
        self.role = "player"
        # 等待房主 welcome
        self._welcome = threading.Event()
        if not self._welcome.wait(self.timeout):
            raise SignalingError("房主未响应，请重试")
        self._emit({"type": "room-joined", "code": code, "id": pid, "host": "host"})

    def _wait_host_online(self, meta, wait=3.0):
        result = {"online": False}

        def on_msg(topic, payload):
            if topic == meta and payload:
                try:
                    j = json.loads(payload.decode("utf-8"))
                    ts = int(j.get("ts", 0))
                    if time.time() - ts < META_FRESH_SECONDS:
                        result["online"] = True
                except (ValueError, KeyError):
                    pass

        old = self._client.on_message
        self._client.on_message = lambda t, p: (on_msg(t, p), old(t, p))[1]
        time.sleep(wait)
        self._client.on_message = old
        return result["online"]

    # ---------------- 消息路由 ----------------
    def _on_message(self, topic, payload):
        try:
            j = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        ev = j.get("ev")
        if ev == "hello":
            pid = j.get("pid")
            if pid and self.role == "host" and self._code:
                self._emit({"type": "peer-joined", "id": pid})
                self._client.publish(
                    f"{TOPIC_BASE}/{self._code}/players/{pid}",
                    json.dumps({"ev": "welcome"}).encode(), qos=1)
        elif ev == "welcome":
            if self._welcome and not self._welcome.is_set():
                self._welcome.set()
        elif ev == "bye":
            pid = j.get("pid")
            if pid:
                self._emit({"type": "peer-left", "id": pid})
        elif ev == "host-bye":
            self._emit({"type": "host-left"})
        elif ev == "msg":
            frm = j.get("from", "host")
            self._emit({"type": "msg", "from": frm, "data": j.get("data", {})})

    def send_to_peer(self, peer_id, msg):
        if not self._code or not self._client:
            return False
        try:
            if self.role == "host":
                topic = f"{TOPIC_BASE}/{self._code}/players/{peer_id}"
            else:
                topic = f"{TOPIC_BASE}/{self._code}/host"
            self._client.publish(
                topic,
                json.dumps({"ev": "msg", "from": self.my_id, "data": msg}).encode(),
                qos=1)
            return True
        except MqttError:
            return False

    # ---------------- 离开 ----------------
    def leave(self):
        if not self._code:
            return
        code = self._code
        try:
            if self.role == "host":
                self._client.publish(f"{TOPIC_BASE}/{code}/meta", b"", retain=True)
                self._client.publish(
                    f"{TOPIC_BASE}/{code}/host",
                    json.dumps({"ev": "host-bye"}).encode(), qos=1)
            else:
                self._client.publish(
                    f"{TOPIC_BASE}/{code}/host",
                    json.dumps({"ev": "bye", "pid": self._pid}).encode(), qos=1)
        except MqttError:
            pass
        self._code = None

    def close(self):
        self._refresh_stop.set()
        try:
            self.leave()
        except Exception:
            pass
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
        self.connected = False
        self._emit({"type": "closed"})

    def gather_public(self, udp_sock, stun_servers=None):
        from ..net import stun as stun_mod
        for srv in (stun_servers or []):
            r = stun_mod.stun_mapped_addr(srv, sock=udp_sock)
            if r:
                return {"udp": r, "tcp": None}
        return {"udp": None, "tcp": None}
