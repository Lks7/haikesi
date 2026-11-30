"""量卡牌几何：卡名框 → 卡顶边、卡宽，用真实截图反推比例。

自动定位只拿到"卡名那一行字"的框（`OcrBox`），但"贴在三张卡上方"需要知道
整张卡的上边缘在哪。两者的相对关系是游戏 UI 的固定版式，量一次就能当常量用。

做法：在真实帧上横向/纵向扫亮度跳变，找出卡的左右边界和上边缘，
再和卡名框的 (y, h, w, cx) 做除法，得到与分辨率无关的比例。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, detect, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from tools.diag_cards import load_png  # noqa: E402


def lum(bgra: bytearray, w: int, x: int, y: int) -> int:
    i = (y * w + x) * 4
    return (bgra[i] + bgra[i + 1] + bgra[i + 2]) // 3


def edges_along_x(bgra, w, h, y, thr=18):
    """沿一行扫，返回亮度跳变点（卡牌的左右边界会明显跳一下）。"""
    out, prev = [], None
    for x in range(0, w):
        v = lum(bgra, w, x, y)
        if prev is not None and abs(v - prev) >= thr:
            out.append(x)
        prev = (prev + v) // 2 if prev is not None else v
    return out


def edges_along_y(bgra, w, h, x, thr=14):
    out, prev = [], None
    for y in range(0, h):
        v = lum(bgra, w, x, y)
        if prev is not None and abs(v - prev) >= thr:
            out.append(y)
        prev = (prev + v) // 2 if prev is not None else v
    return out


def main() -> int:
    frame, w, h = load_png(ROOT / "data" / "debug" / "crop_band.png")
    cat = Catalog()
    cards = detect.find_cards(ocr.recognize_frame(bytes(frame), w, h), cat, w, h)
    print(f"帧 {w}x{h}，认出 {len(cards)} 张")
    for c in cards:
        b = c.box
        print(f"  卡名「{b.text}」x={b.x} y={b.y} {b.w}x{b.h} cx={b.cx:.0f} cy={b.cy:.0f}")

    mid = cards[len(cards) // 2].box
    # 卡身上部（卡名以上、卡图内）扫一行，看左右边界
    y_probe = int(mid.y - mid.h * 2.0)
    xs = edges_along_x(frame, w, h, y_probe)
    print(f"\n在 y={y_probe}（卡名上方 {((mid.y - y_probe) / mid.h):.1f} 个字高）横向跳变点：")
    print("  ", xs[:40])

    # 沿卡中心往上扫，找卡的上边缘
    x_probe = int(mid.cx)
    ys = edges_along_y(frame, w, h, x_probe)
    print(f"\n沿 x={x_probe}（卡中心）纵向跳变点：{ys[:40]}")

    above = [y for y in ys if y < mid.y]
    if above:
        top = above[-1]
        print(f"\n卡名 y={mid.y}，最近的纵向跳变（卡顶/卡内元素）在 y={top}")
        print(f"  卡名上方 {(mid.y - top) / mid.h:.2f} 个字高处")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
