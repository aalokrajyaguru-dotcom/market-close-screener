#!/usr/bin/env python3
"""Generate icon-192.png / icon-512.png (pure stdlib PNG writer, so the
Actions workflow can create them without extra dependencies — binary
files cannot be pushed through the Muse GitHub connector)."""
import pathlib, struct, zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent

def png(size):
    # dark rounded-square-ish background, teal bars, white polyline (approx)
    px = bytearray()
    bars = [(0.25, 0.41, 0.64), (0.50, 0.29, 0.70), (0.75, 0.21, 0.59)]
    line = [(0.19, 0.70), (0.44, 0.53), (0.69, 0.59), (0.84, 0.33)]
    def near_line(x, y):
        for (x1, y1), (x2, y2) in zip(line, line[1:]):
            t = max(0, min(1, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) /
                           ((x2 - x1) ** 2 + (y2 - y1) ** 2)))
            dx, dy = x - (x1 + t * (x2 - x1)), y - (y1 + t * (y2 - y1))
            if dx * dx + dy * dy < 0.0016:
                return True
        return False
    for j in range(size):
        px.append(0)
        for i in range(size):
            x, y = i / size, j / size
            r, g, b = 0x0b, 0x11, 0x20
            for bx, top, bot in bars:
                if abs(x - bx) < 0.028 and top < y < bot:
                    r, g, b = 0x14, 0xb8, 0xa6
            if near_line(x, y):
                r, g, b = 0xf1, 0xf5, 0xf9
            px += bytes((r, g, b, 255))
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(px), 9)) + chunk(b"IEND", b""))

if __name__ == "__main__":
    for size in (192, 512):
        (ROOT / f"icon-{size}.png").write_bytes(png(size))
        print(f"icon-{size}.png")
