"""OCR 速度基准：用一张真实 4K 现场图，对比不同扫描范围/并发方式的耗时。

用法：
    .venv/Scripts/python.exe tools/bench_ocr.py [图片路径]

默认拿 data/debug 里最新的一张 4K 现场图。只跑离线，不抓屏、不弹窗。
"""

from __future__ import annotations

import struct
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import detect, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402


def load_png(path: Path) -> tuple[bytes, int, int]:
    """读我们自己写的 PNG（每行 filter=0、RGB888），转成 BGRA。"""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("不是 PNG")
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        (ln,) = struct.unpack(">I", data[pos : pos + 4])
        tag = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            w, h, _depth, color = struct.unpack(">IIBB", body[:10])
            if color != 2:
                raise SystemExit(f"只支持 RGB PNG（color={color}）")
        elif tag == b"IDAT":
            idat += body
        elif tag == b"IEND":
            break
    raw = zlib.decompress(idat)
    stride = w * 3 + 1
    out = bytearray(w * h * 4)
    white = b"\xff" * w
    for y in range(h):
        row = raw[y * stride + 1 : (y + 1) * stride]
        i = y * w * 4
        out[i : i + w * 4 : 4] = row[0::3]
        out[i + 1 : i + w * 4 : 4] = row[1::3]
        out[i + 2 : i + w * 4 : 4] = row[2::3]
        out[i + 3 : i + w * 4 : 4] = white
    return bytes(out), w, h


def timed(cat: Catalog, label: str, fn, frame: bytes, w: int, h: int) -> tuple[float, list[str]]:
    t0 = time.perf_counter()
    try:
        boxes = fn(frame, w, h)
    except Exception as exc:  # noqa: BLE001
        print(f"{label:22} 失败：{exc!r}")
        return 0.0, []
    t_ocr = time.perf_counter() - t0
    t1 = time.perf_counter()
    cards = detect.find_cards(boxes, cat, w, h)
    t_det = time.perf_counter() - t1
    got = "、".join(c.aug.name for c in cards) or "—"
    print(
        f"{label:22} OCR {t_ocr * 1000:6.0f}ms  匹配 {t_det * 1000:5.1f}ms  "
        f"行 {len(boxes):3d}  卡 {len(cards)}：{got}"
    )
    return t_ocr + t_det, [c.aug.name for c in cards]


def two_phase(cat: Catalog):
    """和 main._detect 现在走的路一样：先卡名带，不够再放宽，最后整帧。"""

    def _fn(frame: bytes, w: int, h: int):
        boxes = ocr.recognize_frame(frame, w, h, band=ocr.TITLE_BAND)
        if len(detect.find_cards(boxes, cat, w, h)) >= 3:
            return boxes
        boxes += ocr.recognize_frame(frame, w, h, band=ocr.CARD_BAND)
        if len(detect.find_cards(boxes, cat, w, h)) >= 3:
            return boxes
        boxes += ocr.recognize_frame(frame, w, h)
        return boxes

    return _fn


def main() -> int:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        cands = [p for p in Path("data/debug").glob("*.png") if p.stat().st_size > 2_000_000]
        if not cands:
            print("没有可用的 4K 现场图")
            return 1
        path = sorted(cands, key=lambda p: p.stat().st_mtime)[-1]
    print(f"样张：{path}")
    frame, w, h = load_png(path)
    print(f"尺寸：{w}x{h}\n")
    cat = Catalog()

    timed(cat, "整帧·串行（旧）", lambda f, a, b: ocr.recognize_frame(f, a, b, parallel=False), frame, w, h)
    timed(cat, "整帧·并行", lambda f, a, b: ocr.recognize_frame(f, a, b), frame, w, h)
    timed(cat, "卡块带·并行", lambda f, a, b: ocr.recognize_frame(f, a, b, band=ocr.CARD_BAND), frame, w, h)
    timed(cat, "卡名带·并行", lambda f, a, b: ocr.recognize_frame(f, a, b, band=ocr.TITLE_BAND), frame, w, h)
    total, names = timed(cat, "两段式（实际）", two_phase(cat), frame, w, h)
    print(f"\n两段式合计 {total * 1000:.0f}ms，结果：{names}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
