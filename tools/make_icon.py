# -*- coding: utf-8 -*-
"""生成 MCPeer 图标（纯标准库，输出 assets/icon.ico）。

图标设计：16x16 像素画「草方块」（Minecraft 风格），放大到 16/32/48 三个尺寸，
以未压缩 BMP 形式写入 ICO 文件（Windows 兼容）。
"""

import os
import struct

ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")

# 16x16 设计（'.' = 透明）
DESIGN = [
    "................",
    ".TTTTTTTTTTTTTT.",
    ".TGGGTGTTGTGGTT.",
    ".TGGTGTGGTGGTGT.",
    ".KKKKKKKKKKKKKK.",
    ".KLBLBLBLBLBLBK.",
    ".KBLLBLLBLLBLBK.",
    ".KLBLBLLBLBLBLK.",
    ".KBLLBLBLLBLLBK.",
    ".KLBLBLBLBLBLBK.",
    ".KBLLBLLBLLBLBK.",
    ".KLBLLBLBLBLBLK.",
    ".KBLLBLBLLBLLBK.",
    ".KLBLBLBLBLBLBK.",
    ".KBBBBBBBBBBBBK.",
    "..KKKKKKKKKKKK..",
]

COLORS = {
    "T": (0x8F, 0xD8, 0x5A, 0xFF),  # 顶部亮绿
    "G": (0x5F, 0xA7, 0x3C, 0xFF),  # 草地绿
    "K": (0x2E, 0x2A, 0x24, 0xFF),  # 描边深色
    "B": (0x8B, 0x5A, 0x2B, 0xFF),  # 泥土棕
    "L": (0xA0, 0x6B, 0x33, 0xFF),  # 泥土亮棕
}


def render(size):
    """渲染 size x size 的 BGRA 像素（自上而下）。"""
    scale = size / 16
    rows = []
    for row in DESIGN:
        for _ in range(int(scale)):
            pixels = []
            for ch in row:
                color = COLORS.get(ch)
                for _ in range(int(scale)):
                    if color is None:
                        pixels.append((0, 0, 0, 0))  # 透明
                    else:
                        pixels.append(color)
            rows.append(pixels)
    return rows


def _bmp_entry(size):
    """生成 32bpp BMP 条目（含 BITMAPINFOHEADER + 像素 + AND 掩码）。"""
    rows = render(size)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         size * size * 4, 0, 0, 0, 0)
    pixels = b""
    for row in reversed(rows):  # BMP 自下而上
        for r, g, b, a in row:
            pixels += struct.pack("<BBBB", b, g, r, a)
    and_mask = b"\x00" * ((size + 31) // 32) * 4 * size
    return header + pixels + and_mask


def build(path):
    sizes = (16, 32, 48)
    entries = []
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        data = _bmp_entry(size)
        entries.append({
            "width": size, "height": size, "size": len(data), "offset": offset,
            "data": data,
        })
        offset += len(data)
    out = struct.pack("<HHH", 0, 1, len(sizes))
    for e in entries:
        out += struct.pack("<BBBBHHII", e["width"], e["height"], 0, 0, 1, 32,
                           e["size"], e["offset"])
    for e in entries:
        out += e["data"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(out)
    print(f"已生成图标: {path} ({len(out)} 字节)")


if __name__ == "__main__":
    build(os.path.join(ASSETS_DIR, "icon.ico"))
