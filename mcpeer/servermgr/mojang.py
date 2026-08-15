# -*- coding: utf-8 -*-
"""Mojang 版本清单与服务端 jar 下载。

支持两种下载源：
  - official：Mojang 官方源（全球）
  - bmclapi ：BmclAPI 国内镜像（中国大陆更快）
"""

import json
import logging
import os
import ssl
import urllib.request

log = logging.getLogger("mcpeer.servermgr.mojang")

MANIFEST_URLS = {
    "official": "https://launchermeta.mojang.com/mc/game/version_manifest_v2.json",
    "bmclapi": "https://bmclapi2.bangbang93.com/mc/game/version_manifest_v2.json",
}
BMCLAPI_BASE = "https://bmclapi2.bangbang93.com"

USER_AGENT = "MCPeer/1.0 (+https://github.com/mcpeer)"


def _http_get(url, timeout=30, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read()


def fetch_version_list(source="official", url=None, timeout=30):
    """获取版本列表（最新优先）。返回 [{"id", "type"}]，type: release|snapshot。"""
    target = url or MANIFEST_URLS.get(source, MANIFEST_URLS["official"])
    data = json.loads(_http_get(target, timeout).decode("utf-8"))
    out = []
    for v in data.get("versions", []):
        if v.get("type") in ("release", "snapshot"):
            out.append({"id": v["id"], "type": v["type"]})
    return out


def server_jar_url(version_id, source="official", manifest_url=None, timeout=30):
    """获取指定版本 server.jar 的下载地址。"""
    if source == "bmclapi":
        return f"{BMCLAPI_BASE}/version/{version_id}/server"
    target = manifest_url or MANIFEST_URLS["official"]
    data = json.loads(_http_get(target, timeout).decode("utf-8"))
    for v in data.get("versions", []):
        if v["id"] == version_id:
            vjson = json.loads(_http_get(v["url"], timeout).decode("utf-8"))
            server = vjson.get("downloads", {}).get("server", {})
            url = server.get("url")
            if not url:
                raise ValueError(f"版本 {version_id} 没有 server 下载地址")
            return url
    raise ValueError(f"未找到版本 {version_id}")


def download(url, dest, progress_cb=None, timeout=60):
    """下载文件到 dest（带进度回调 progress_cb(done, total)）。"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    ctx = ssl.create_default_context()
    tmp = dest + ".part"
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done, total)
    os.replace(tmp, dest)
    return dest
