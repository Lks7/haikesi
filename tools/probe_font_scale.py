"""离屏渲染一份"和真实对局同样内容"的浮窗，用来核对字号改完是不是真的看得清。

不走游戏、不建可见窗口：Overlay.render_png 会把同样的行画进内存位图再存 PNG。
输出三张：
  font_auto.png  当前屏幕的自动倍数字号
  font_1x.png    旧的固定 16px（用来对比"之前有多小"）
  font_2x.png    4K 上的自动倍数（把 scale 直接设成 2.0）

用法：python tools/probe_font_scale.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.overlay import BLUE, DIM, GOLD, GREY, TEAL, WHITE, Overlay, auto_scale  # noqa: E402

OUT = ROOT / "data" / "debug"

# 和 main._lines() 同构：标题 / 三张卡 + 理由 + AI 解释 / 出装
LINES = [
    {"text": "上古领主 · 第 4 轮强化", "color": GOLD, "size": 17},
    {"text": "1  巨像余威　93 · S", "color": TEAL, "size": 15},
    {"text": "     本英雄表现分 91；热门选择（选取率 12.4%）", "color": GREY, "size": 12},
    {"text": "     血量堆高后这套强化直接把承伤换成分伤，前排站得住才敢开团。", "color": BLUE, "size": 12},
    {"text": "2  双重施法　78 · A", "color": TEAL, "size": 15},
    {"text": "     本英雄表现分 84；契合上古领主的技能急速需求", "color": GREY, "size": 12},
    {"text": "3  超频回路　61 · B", "color": WHITE, "size": 15},
    {"text": "     缺 上古领主 的实测数据，按棱彩档估算", "color": GREY, "size": 12},
    {"text": "识别用时 186ms", "color": DIM, "size": 11},
    {"text": "出装 · op.gg 16.23", "color": DIM, "size": 12},
    {"text": "心之钢 → 石像鬼石板甲 → 巨型九头蛇", "color": WHITE, "size": 14},
    {"text": "鞋　铁板靴", "color": GREY, "size": 12},
]


def shoot(name: str, scale: float) -> tuple[int, int]:
    ov = Overlay(scale=scale).start()
    try:
        size = ov.render_png(OUT / name)
        print(f"{name:16s} scale={scale:.2f}  -> {size[0]}x{size[1]}")
        return size
    finally:
        if ov.hwnd:
            import ctypes

            ctypes.windll.user32.PostMessageW(ov.hwnd, 0x0010, 0, 0)  # WM_CLOSE


def main() -> int:
    # 必须先声明 DPI 感知：否则 4K + 150% 的机器上 GetSystemMetrics 只会返回
    # 虚拟化的 2560x1440，自动倍数算出来是 1.5，而真实运行时是 2.25。
    from app.capture import set_dpi_aware

    set_dpi_aware()
    OUT.mkdir(parents=True, exist_ok=True)
    auto = auto_scale()
    print(f"屏幕 {sys.platform} 自动倍数：{auto:.2f}×")
    ov = Overlay(scale=auto).start()
    try:
        ov._lines = [
            {
                "text": ln["text"],
                "color": ln["color"],
                "size": ln["size"],
                "icon": None,
            }
            for ln in LINES
        ]
        size = ov.render_png(OUT / "font_auto.png")
        print(f"font_auto.png    scale={auto:.2f} -> {size}")
    finally:
        if ov.hwnd:
            import ctypes

            ctypes.windll.user32.PostMessageW(ov.hwnd, 0x0010, 0, 0)

    for name, sc in (("font_1x.png", 1.0), ("font_2x.png", 2.0)):
        ov = Overlay(scale=sc).start()
        try:
            ov._lines = [
                {"text": ln["text"], "color": ln["color"], "size": ln["size"], "icon": None}
                for ln in LINES
            ]
            size = ov.render_png(OUT / name)
            print(f"{name:16s} scale={sc:.2f} -> {size}")
        finally:
            if ov.hwnd:
                import ctypes

                ctypes.windll.user32.PostMessageW(ov.hwnd, 0x0010, 0, 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
