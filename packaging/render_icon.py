"""用纯标准库把 SVG 图标光栅化为 PNG 与 ICO，不依赖 Pillow/cairosvg。

图标是简单几何图形（圆角底 + 四个趾垫 + 掌垫 + 对勾），逐像素判定填充即可。
抗锯齿用 4x 超采样：每个逻辑像素取 4x4 子样本，按比例混色。
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIZE = 256
SS = 4  # 超采样倍数
BG = (30, 58, 95)
BG_INNER = (36, 72, 111)
GOLD = (245, 196, 81)


def _rounded_rect(x: float, y: float, w: float, h: float, r: float) -> bool:
    """(x,y) 是否在圆角矩形内（局部坐标由调用方平移）。"""
    cx = min(max(x, r), w - r)
    cy = min(max(y, r), h - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _ellipse(
    x: float, y: float, cx: float, cy: float, rx: float, ry: float, angle: float
) -> bool:
    import math

    dx, dy = x - cx, y - cy
    c, s = math.cos(-angle), math.sin(-angle)
    rx_t, ry_t = dx * c - dy * s, dx * s + dy * c
    return (rx_t / rx) ** 2 + (ry_t / ry) ** 2 <= 1.0


def _main_pad(x: float, y: float) -> bool:
    """掌垫（256 空间）：上半椭圆 + 下半椭圆拼接的圆润水滴形。"""
    in_upper = ((x - 128) / 46) ** 2 + ((y - 145) / 34) ** 2 <= 1.0 and y <= 145
    in_lower = ((x - 128) / 39) ** 2 + ((y - 161) / 30) ** 2 <= 1.0 and y > 145
    return in_upper or in_lower


def _check_mark(x: float, y: float) -> bool:
    """对勾：三段折线，用点到线段距离判定。"""
    import math

    points = [(104, 150), (121, 166), (155, 130)]
    for (x1, y1), (x2, y2) in zip(points, points[1:], strict=False):
        vx, vy = x2 - x1, y2 - y1
        wx, wy = x - x1, y - y1
        t = max(0.0, min(1.0, (wx * vx + wy * vy) / (vx * vx + vy * vy)))
        px, py = x1 + t * vx, y1 + t * vy
        if math.hypot(x - px, y - py) <= 11:
            return True
    return False


def _sample(px: float, py: float) -> tuple[int, int, int]:
    """单子样本返回颜色。"""
    if not _rounded_rect(px, py, SIZE, SIZE, 56):
        return (0, 0, 0)  # 透明
    if _rounded_rect(px - 12, py - 12, SIZE - 24, SIZE - 24, 46):
        base = BG_INNER
    else:
        base = BG

    import math

    toes = [
        (83, 100, 20, 26, -22),
        (111, 76, 19, 27, -8),
        (145, 76, 19, 27, 8),
        (173, 100, 20, 26, 22),
    ]
    for cx, cy, rx, ry, angle in toes:
        if _ellipse(px, py, cx, cy, rx, ry, math.radians(angle)):
            return GOLD
    if _main_pad(px, py):
        if _check_mark(px, py):
            return BG_INNER
        return GOLD
    return base


def _pixel(x: int, y: int) -> tuple[int, int, int, int]:
    r = g = b = a = 0
    for sy in range(SS):
        for sx in range(SS):
            cr, cg, cb = _sample((x + (sx + 0.5) / SS), (y + (sy + 0.5) / SS))
            if (cr, cg, cb) == (0, 0, 0):
                continue
            r += cr
            g += cg
            b += cb
            a += 255
    n = SS * SS
    if a == 0:
        return (0, 0, 0, 0)
    return (r * 255 // a, g * 255 // a, b * 255 // a, a // n)


def render_png(path: Path, size: int = SIZE) -> None:
    """渲染 PNG（按 size 缩放输出）。"""
    scale = size / SIZE
    rows: list[bytes] = []
    for y in range(size):
        row = bytearray([0])
        sy = int(y / scale)
        for x in range(size):
            sx = int(x / scale)
            r, g, b, a = _pixel(sx, sy)
            row.extend((r, g, b, a))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def render_ico(png_path: Path, ico_path: Path) -> None:
    """把 PNG 封装成 ICO（ICO 支持内嵌 PNG）。"""
    data = png_path.read_bytes()
    header = struct.pack("<HHH", 0, 1, 1)
    dimension = 0 if SIZE == 256 else SIZE
    entry = struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(data), 22)
    ico_path.write_bytes(header + entry + data)


def render_icns(png_path: Path, icns_path: Path) -> None:
    """把 256×256 PNG 封装成 ICNS（ic08 类型内嵌 PNG，macOS .app 图标）。"""
    data = png_path.read_bytes()
    # ICNS: 'icns' + 文件总长度 + 若干 (4 字节类型 + 4 字节长度含头 + 数据)
    # ic08 对应 256×256 PNG；应用 Dock 图标够用。
    item = b"ic08" + struct.pack(">I", len(data) + 8) + data
    icns_path.write_bytes(b"icns" + struct.pack(">I", len(item) + 8) + item)


def main() -> None:
    assets = Path(__file__).resolve().parents[1] / "src" / "app" / "assets"
    png = assets / "icon.png"
    render_png(png)
    render_ico(png, assets / "app.ico")
    render_icns(png, assets / "app.icns")
    print(f"Icons generated: {png} / {assets / 'app.ico'} / {assets / 'app.icns'}")


if __name__ == "__main__":
    main()
