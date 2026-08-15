# -*- coding: utf-8 -*-
"""信令层：统一接口。事件通过 on_event 回调（dict）送达。

事件类型：
    {"type":"connected"}
    {"type":"room-created","code":...}
    {"type":"room-joined","code":...,"host":...}
    {"type":"peer-joined","id":...}
    {"type":"peer-left","id":...}
    {"type":"host-left"}
    {"type":"msg","from":...,"data":{...}}
    {"type":"error","message":...}
    {"type":"closed"}
"""


class SignalingError(Exception):
    """信令错误。"""


class SignalingBackend:
    """信令后端基类。"""

    def __init__(self, on_event=None):
        self.on_event = on_event
        self.my_id = None
        self.role = None   # "host" | "player"
        self.connected = False

    def _emit(self, ev):
        if self.on_event:
            try:
                self.on_event(ev)
            except Exception:  # pragma: no cover
                pass

    # ---------------- 子类实现 ----------------
    def connect(self):  # pragma: no cover
        raise NotImplementedError

    def create_room(self, code_hint=""):  # pragma: no cover
        raise NotImplementedError

    def join_room(self, code):  # pragma: no cover
        raise NotImplementedError

    def send_to_peer(self, peer_id, msg):  # pragma: no cover
        raise NotImplementedError

    def leave(self):  # pragma: no cover
        raise NotImplementedError

    def close(self):  # pragma: no cover
        raise NotImplementedError

    def gather_public(self, udp_sock, stun_servers=None):  # pragma: no cover
        """获取本机公网地址候选：{"udp": (ip,port)|None, "tcp": (ip,port)|None}。"""
        raise NotImplementedError

    def __repr__(self):  # pragma: no cover
        return f"<{type(self).__name__} role={self.role}>"
