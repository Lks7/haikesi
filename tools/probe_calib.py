"""拿玩家按 F9 存下的真实对局截图，复现"没识别到"。

自动定位失败时最需要回答的是：是字没读出来，还是读出来了但被过滤/匹配掉了。
所以这里把整屏 OCR 的每一行、每个候选、匹配分数全打出来。

PNG 是我们自己写的（每行 filter=0 + RGB），所以这里自己解，不引 Pillow。
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import detect, match, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402


def load_png(path: Path) -> tuple[bytearray, int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        (ln,) = struct.unpack(">I", data[pos:pos + 4])
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", chunk[:10])
            assert depth == 8 and ctype == 2, (depth, ctype)
        elif tag == b"IDAT":
            idat += chunk
        pos += 12 + ln
    raw = zlib.decompress(idat)
    stride = w * 3 + 1
    out = bytearray(w * h * 4)
    for y in range(h):
        row = raw[y * stride + 1:(y + 1) * stride]      # 跳过 filter byte
        base = y * w * 4
        for x in range(w):
            i = x * 3
            o = base + x * 4
            out[o] = row[i + 2]
            out[o + 1] = row[i + 1]
            out[o + 2] = row[i]
            out[o + 3] = 255
    return out, w, h


def shrink(bgra: bytearray, w: int, h: int, n: int) -> tuple[bytearray, int, int]:
    """最简单的 n 倍面积平均缩小。4K 屏上的 UI 文字对 OCR 来说偏小，缩反而更准？先试试。"""
    nw, nh = w // n, h // n
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        for x in range(nw):
            r = g = b = 0
            for dy in range(n):
                base = ((y * n + dy) * w + x * n) * 4
                for dx in range(n):
                    i = base + dx * 4
                    b += bgra[i]
                    g += bgra[i + 1]
                    r += bgra[i + 2]
            c = n * n
            o = (y * nw + x) * 4
            out[o] = b // c
            out[o + 1] = g // c
            out[o + 2] = r // c
            out[o + 3] = 255
    return out, nw, nh


def dump(boxes, catalog: Catalog, w: int, h: int) -> None:
    print(f"共 {len(boxes)} 行：")
    for b in sorted(boxes, key=lambda d: (d.y, d.x)):
        res = match.match_one(b.text, catalog)
        tag = f"-> {res.best.name} ({res.score:.2f})" if res.best else "(无)"
        print(f"  ({b.x:4d},{b.y:4d}) {b.w:4d}x{b.h:3d} | {b.text!r:34s} {tag}")
    cards = detect.find_cards(boxes, catalog, w, h)
    print("自动定位结果：", [c.aug.name for c in cards] or "无")


def main() -> int:
    paths = sys.argv[1:] or [str(ROOT / "dist/ARAMHelper/data/debug/calib_full.png")]
    catalog = Catalog()
    frame, w, h = load_png(Path(paths[0]))
    print(f"图 {w}x{h}")

    for n in (1, 2):
        if n > 1:
            f2, w2, h2 = shrink(frame, w, h, n)
        else:
            f2, w2, h2 = frame, w, h
        print(f"\n===== 缩放 1/{n} -> {w2}x{h2} =====")
        boxes = ocr.recognize_boxes(bytes(f2), w2, h2)
        dump(boxes, catalog, w2, h2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
