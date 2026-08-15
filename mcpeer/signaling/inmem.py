# -*- coding: utf-8 -*-
"""内存信令后端：进程内路由，用于单元测试与自检。"""

import secrets
import threading

from .. import util
from . import SignalingBackend, SignalingError


class InMemHub:
    """进程内房间表。"""

    _lock = threading.Lock()
    rooms = {}  # code -> {"host": backend, "members": {id: backend}}

    @classmethod
    def create_room(cls, code, host):
        with cls._lock:
            if code in cls.rooms:
                raise SignalingError(f"房间码 {code} 已被占用")
            cls.rooms[code] = {"host": host, "members": {"host": host}}

    @classmethod
    def join_room(cls, code, member):
        with cls._lock:
            room = cls.rooms.get(code)
            if not room or room.get("host") is None:
                raise SignalingError("房间不存在或房主已离开")
            pid = "p" + secrets.token_hex(4)
            room["members"][pid] = member
            return room["host"], pid


class InMemSignaling(SignalingBackend):
    """内存信令后端。"""

    def __init__(self, on_event=None):
        super().__init__(on_event=on_event)
        self._code = None

    def connect(self):
        self.connected = True
        self._emit({"type": "connected"})
        return True

    def create_room(self, code_hint=""):
        code = (code_hint or util.random_code()).upper()
        InMemHub.create_room(code, self)
        self._code = code
        self.my_id = "host"
        self.role = "host"
        self._emit({"type": "room-created", "code": code, "id": "host"})
        return code

    def join_room(self, code):
        code = code.upper().strip()
        host, pid = InMemHub.join_room(code, self)
        self._code = code
        self.my_id = pid
        self.role = "player"
        self._emit({"type": "room-joined", "code": code, "id": pid, "host": "host"})
        host._emit({"type": "peer-joined", "id": pid})

    def send_to_peer(self, peer_id, msg):
        with InMemHub._lock:
            room = InMemHub.rooms.get(self._code)
            if not room:
                return False
            target = room["members"].get(peer_id)
        if target is None:
            return False
        target._emit({"type": "msg", "from": self.my_id, "data": msg})
        return True

    def leave(self):
        if not self._code:
            return
        code = self._code
        with InMemHub._lock:
            room = InMemHub.rooms.get(code)
            if not room:
                self._code = None
                return
            if room.get("host") is self:
                others = [m for i, m in room["members"].items() if i != "host"]
                del InMemHub.rooms[code]
                host_left = True
            else:
                pid = None
                for i, m in list(room["members"].items()):
                    if m is self:
                        pid = i
                        room["members"].pop(i, None)
                        break
                others = [room["host"]] if pid else []
                host_left = False
        self._code = None
        if host_left:
            for m in others:
                m._emit({"type": "host-left"})
        else:
            for m in others:
                m._emit({"type": "peer-left", "id": self.my_id})

    def close(self):
        try:
            self.leave()
        except Exception:
            pass
        self.connected = False
        self._emit({"type": "closed"})

    def gather_public(self, udp_sock, stun_servers=None):
        return {"udp": None, "tcp": None}
