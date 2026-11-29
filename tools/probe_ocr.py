"""冒烟测试：抓一块屏幕 -> 走 OCR -> 打印文本。用来确认引擎在这台机器上真的能出中文。

用法：
    .venv/Scripts/python.exe tools/probe_ocr.py
    .venv/Scripts/python.exe tools/probe_ocr.py 200 200 800 400   # 自定义区域
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, ocr  # noqa: E402


def main() -> int:
    capture.set_dpi_aware()
    ok, msg = ocr.available()
    print(msg)
    if not ok:
        return 1

    if len(sys.argv) >= 5:
        x, y, w, h = (int(v) for v in sys.argv[1:5])
    else:
        x, y, w, h = 0, 0, 1280, 720

    t0 = time.perf_counter()
    frame = capture.grab(x, y, w, h)
    t1 = time.perf_counter()
    text = ocr.recognize(frame, w, h)
    t2 = time.perf_counter()

    out = ROOT / "data" / "debug" / "probe.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    capture.save_bgra_png(str(out), frame, w, h)

    print(f"抓图 {w}x{h} 用时 {(t1 - t0) * 1000:.1f}ms，OCR 用时 {(t2 - t1) * 1000:.1f}ms")
    print(f"调试图：{out}")
    print("---- OCR 文本 ----")
    print(text if text.strip() else "(空)")
    return 0 if text.strip() else 2


if __name__ == "__main__":
    raise SystemExit(main())
