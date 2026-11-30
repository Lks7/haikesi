"""量一下生成光晕帧要多久。

贴卡提示是在"卡刚刷出来"那一刻弹的，如果这一下卡 300ms，玩家会觉得程序迟钝。
6 帧 × 五万多个像素的 Python 循环，得知道真实代价。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture  # noqa: E402
from app.overlay import Overlay  # noqa: E402


def main() -> int:
    capture.set_dpi_aware()
    for scale in (1.0, 1.35, 2.25):
        ov = Overlay(scale=scale)
        ov.set_box_width(int(600 * scale))
        ov.set_glow(True)
        ov.start()
        ov._lines = [{"text": "选了无敌　星界躯体", "color": 0xFFFFFF, "size": 16, "icon": None},
                     {"text": "54分 · 数据估", "color": 0xAAAAAA, "size": 12, "icon": None},
                     {"text": "刷到就直接锁它", "color": 0x88CCFF, "size": 12, "icon": None}]
        t0 = time.perf_counter()
        ov._render()
        cost = (time.perf_counter() - t0) * 1000
        g = ov._glow_px()
        print(f"scale {scale:.2f}  光晕 {g}px  帧 {len(ov._frames)} 张  首次渲染 {cost:.0f}ms")
        t0 = time.perf_counter()
        ov._submit(ov._frames[1], *ov._surf[0])
        print(f"    切一帧（memmove + 提交）{(time.perf_counter() - t0) * 1000:.2f}ms")
        ov.hide()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
