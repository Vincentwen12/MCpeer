# -*- coding: utf-8 -*-
"""STUN (RFC 5389) 客户端：获取公网 UDP 地址（XOR-MAPPED-ADDRESS）。"""

import ipaddress
import logging
import os
import socket
import struct

log = logging.getLogger("mcpeer.net.stun")

MAGIC_COOKIE = 0x2112A442
BINDING_REQUEST = 0x0001
ATTR_XOR_MAPPED = 0x0020
ATTR_MAPPED = 0x0001


def stun_mapped_addr(server, sock=None, timeout=3.0):
    """向 STUN 服务器查询本机公网 UDP 地址。

    server: 'host:port' 字符串。
    sock:   可选的 UDP socket；传入时使用该 socket 探测（保持 NAT 映射一致），
            且不关闭它；为 None 时内部创建临时 socket。
    成功返回 (ip, port)，失败返回 None。
    """
    host, _, port_s = server.partition(":")
    port = int(port_s or 3478)
    txid = os.urandom(12)
    msg = struct.pack(">HHI", BINDING_REQUEST, 0, MAGIC_COOKIE) + txid
    own = sock is None
    s = sock or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    old_timeout = None
    try:
        if own:
            s.settimeout(timeout)
        else:
            old_timeout = s.gettimeout()
            s.settimeout(timeout)
        s.sendto(msg, (host, port))
        data, _ = s.recvfrom(2048)
    except OSError:
        return None
    finally:
        if own:
            s.close()
        else:
            try:
                s.settimeout(old_timeout)
            except OSError:
                pass
    return _parse_response(data, txid)


def _parse_response(data, txid):
    if len(data) < 20:
        return None
    typ, _ln, cookie = struct.unpack(">HHI", data[:8])
    if cookie != MAGIC_COOKIE or data[8:20] != txid:
        return None
    pos = 20
    while pos + 4 <= len(data):
        at, alen = struct.unpack(">HH", data[pos:pos + 4])
        pos += 4
        if pos + alen > len(data):
            break
        aval = data[pos:pos + alen]
        pos += alen
        if at == ATTR_XOR_MAPPED and alen >= 8:
            family = aval[1]
            xport = struct.unpack(">H", aval[2:4])[0] ^ (MAGIC_COOKIE >> 16)
            if family == 0x01 and alen >= 8:
                xip = struct.unpack(">I", aval[4:8])[0] ^ MAGIC_COOKIE
                return (str(ipaddress.IPv4Address(xip)), xport)
            if family == 0x02 and alen >= 20:
                xor_key = struct.pack(">I", MAGIC_COOKIE) + txid
                xip = bytes(b ^ k for b, k in zip(aval[4:20], xor_key))
                return (str(ipaddress.IPv6Address(xip)), xport)
        elif at == ATTR_MAPPED and alen >= 8:
            family = aval[1]
            mport = struct.unpack(">H", aval[2:4])[0]
            if family == 0x01 and alen >= 8:
                return (socket.inet_ntoa(aval[4:8]), mport)
    return None
