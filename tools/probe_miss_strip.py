"""定位"第三张卡读不到"到底卡在哪一步。

现象：4K 实战帧里，三张卡的卡名在 y≈870，但整屏 OCR 只返回左边两张，
x>2100 一条都没有。怀疑 3840 宽切成三条竖条时，第 3 条（2496-3840）
整条识别失败，或那一条里卡名被右侧 HUD 噪声压掉了。

这个探针把同一帧按三条切、逐条打印，再单独裁第三张卡名的小块识别，
最后跑一遍 match，确认是"OCR 没读到"还是"读到了但匹配不上"。

用法：
    python tools/probe_miss_strip.py dist/ARAMHelper/data/debug/miss_212858.png
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from app import capture, match, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from diag_cards import load_png  # noqa: E402


def show(tag: str, boxes, ox: int = 0) -> None:
    print(f"\n--- {tag}：{len(boxes)} 行 ---")
    for b in boxes:
        if 780 <= b.y <= 1000 or "角" in b.text or "龙" in b.text:
            print(f"  [{b.x + ox},{b.y} {b.w}x{b.h}] 「{b.text}」")


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "data/debug/miss_212858.png")
    bgra, w, h = load_png(path)
    print(f"图像 {w}x{h}  {path.name}")

    n = max(2, min(4, int(round(w / ocr.STRIP_W))))
    step = w / n
    print(f"条数 {n}，step={step:.0f}，重叠 {ocr.STRIP_OVERLAP}")
    for i in range(n):
        x0 = max(0, int(i * step) - (ocr.STRIP_OVERLAP if i else 0))
        x1 = min(w, int((i + 1) * step) + (ocr.STRIP_OVERLAP if i < n - 1 else 0))
        sub = capture.crop(bgra, w, x0, 0, x1 - x0, h)
        boxes = ocr.recognize_boxes(sub, x1 - x0, h)
        show(f"第{i}条 x={x0}..{x1}（宽 {x1 - x0}）", boxes, x0)

    # 第三张卡名应该在 2635 附近（前两张 cx 1184 / 1910，间距 726）
    cat = Catalog()
    print("\n=== 定点补认的两种框（模拟 expected_rects）===")
    for label, bw, bh in (("窄", 633, 162), ("宽", 806, 280)):
        x = int(max(0, min(w - bw, 2635 - bw / 2)))
        y = int(max(0, min(h - bh, 890 - bh / 2)))
        sub = capture.crop(bgra, w, x, y, bw, bh)
        boxes = ocr.recognize_boxes(sub, bw, bh)
        print(f"\n--- {label}框 ({x},{y}) {bw}x{bh}：{len(boxes)} 行 ---")
        for b in boxes:
            res = match.match_one(b.text, cat)
            best = f"→ {res.best.name} {res.score:.2f}/{res.margin:.2f}" if res.best else "→ 无"
            print(f"  [{b.x + x},{b.y + y} {b.w}x{b.h}] 「{b.text}」 {best}")

    # 只框卡名那一行，确认"字本身能不能认出来"
    print("\n=== 只裁卡名一行（2400,840 400x70）===")
    sub = capture.crop(bgra, w, 2400, 840, 400, 70)
    boxes = ocr.recognize_boxes(sub, 400, 70)
    for b in boxes:
        res = match.match_one(b.text, cat)
        best = f"→ {res.best.name} {res.score:.2f}/{res.margin:.2f}" if res.best else "→ 无"
        print(f"  「{b.text}」 {best}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
