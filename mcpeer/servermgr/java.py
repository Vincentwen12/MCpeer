# -*- coding: utf-8 -*-
"""Java 检测：查找 java 可执行文件并解析版本。"""

import glob
import logging
import os
import re
import shutil
import subprocess
import sys

log = logging.getLogger("mcpeer.servermgr.java")

MIN_JAVA_MAJOR = 17  # 现代 MC 版本需要 Java 17+（1.20.5+ 建议 21）


def _java_bin_name():
    return "java.exe" if sys.platform == "win32" else "java"


def _system_candidates():
    cands = []
    if sys.platform == "win32":
        bases = [
            r"C:\Program Files\Java",
            r"C:\Program Files\Eclipse Adoptium",
            r"C:\Program Files\Microsoft",
            r"C:\Program Files\Zulu",
            r"C:\Program Files\BellSoft",
        ]
        for base in bases:
            for p in glob.glob(os.path.join(base, "*", "bin", "java.exe")):
                cands.append(p)
        common = r"C:\Program Files\Common Files\Oracle\Java\javapath\java.exe"
        if os.path.isfile(common):
            cands.append(common)
    else:
        p = shutil.which("java")
        if p:
            cands.append(p)
    return cands


def find_java(explicit=None):
    """按优先级查找 java：显式路径 > JAVA_HOME > PATH > 常见安装位置。"""
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        p = shutil.which(explicit)
        if p:
            return p
    env = os.environ.get("JAVA_HOME")
    if env:
        p = os.path.join(env, "bin", _java_bin_name())
        if os.path.isfile(p):
            return p
    p = shutil.which("java")
    if p:
        return p
    for c in _system_candidates():
        if os.path.isfile(c):
            return c
    return None


def parse_version(text):
    """从 java -version 输出解析主版本号。如 "1.8.0_392" -> 8；"21.0.5+9" -> 21。"""
    m = re.search(r'version\s+"([^"]+)"', text)
    if not m:
        return None
    ver = m.group(1)
    if ver.startswith("1."):
        try:
            return int(ver.split(".")[1])
        except (ValueError, IndexError):
            return None
    try:
        return int(ver.split(".")[0])
    except (ValueError, IndexError):
        return None


def java_major_version(java_path):
    """返回 java 主版本号；失败返回 None。"""
    try:
        out = subprocess.run([java_path, "-version"], capture_output=True, timeout=15)
        text = (out.stderr or out.stdout or b"").decode("utf-8", errors="replace")
        return parse_version(text)
    except (OSError, subprocess.SubprocessError):
        return None


def check_java(explicit=None):
    """返回 (java_path, major_version, ok)。"""
    path = find_java(explicit)
    if not path:
        return None, None, False
    major = java_major_version(path)
    return path, major, (major is not None and major >= MIN_JAVA_MAJOR)
