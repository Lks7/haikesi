"""验证字号倍数改动能真正生效：窗口变宽、字体变高、不崩。

检查四件事：
  1. 自动倍数与屏幕高度对得上（4K/150% 应该是 2.25）
  2. set_scale 之后，窗口实际尺寸确实变大（不是只改了变量）
  3. 连续加减十几档不炸（HFONT 重建/销毁路径）
  4. font_scale 能存进配置再读回来（0 表示自动）

用法：python tools/probe_overlay_scale.py
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config as cfgmod  # noqa: E402
from app.capture import set_dpi_aware  # noqa: E402
from app.overlay import BLUE, GOLD, GREY, Overlay, auto_scale  # noqa: E402

LINES = [
    {"text": "上古领主 · 第 4 轮强化", "color": GOLD, "size": 17},
    {"text": "1  巨像余威　93 · S", "color": GOLD, "size": 15},
    {"text": "     本英雄表现分 91；热门选择（选取率 12.4%）", "color": GREY, "size": 12},
    {"text": "     血量堆高后这套强化直接把承伤换成分伤。", "color": BLUE, "size": 12},
]


def win_size(hwnd) -> tuple[int, int]:
    rc = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.right - rc.left, rc.bottom - rc.top


def wait_scale(ov: Overlay, want: float, timeout: float = 2.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if abs(ov.scale - want) < 0.001:
            return True
        time.sleep(0.02)
    return False


def main() -> int:
    set_dpi_aware()
    auto = auto_scale()
    print(f"auto_scale = {auto:.2f}（屏幕 {ctypes.windll.user32.GetSystemMetrics(0)}"
          f"x{ctypes.windll.user32.GetSystemMetrics(1)}）")
    bad = []

    ov = Overlay(scale=auto).start()
    if not ov.hwnd:
        print("浮窗创建失败")
        return 1
    ov.show(LINES, 30)
    time.sleep(0.45)
    w0, h0 = win_size(ov.hwnd)
    print(f"初始 {w0}x{h0}  scale={ov.scale:.2f}")

    # ---- 放大 ----
    want = round(auto + 0.3, 2)
    got = ov.set_scale(want)
    ok = wait_scale(ov, want)
    time.sleep(0.35)
    w1, h1 = win_size(ov.hwnd)
    print(f"放大后 {w1}x{h1}  scale={ov.scale:.2f}（set_scale 返回 {got:.2f}）")
    if not ok:
        bad.append("窗口线程没有应用新倍数")
    if not (w1 > w0 and h1 > h0):
        bad.append(f"放大后尺寸没变大：{w0}x{h0} -> {w1}x{h1}")

    # ---- 缩小 ----
    want = round(auto - 0.4, 2)
    ov.set_scale(want)
    wait_scale(ov, want)
    time.sleep(0.3)
    w2, h2 = win_size(ov.hwnd)
    print(f"缩小后 {w2}x{h2}  scale={ov.scale:.2f}")
    if not (w2 < w1 and h2 < h1):
        bad.append(f"缩小后尺寸没变小：{w1}x{h1} -> {w2}x{h2}")

    # ---- 连续猛调（压测字体销毁路径）----
    for i in range(16):
        ov.set_scale(1.0 + (i % 8) * 0.2)
        time.sleep(0.03)
    ov.set_scale(auto)
    wait_scale(ov, auto, 3.0)
    time.sleep(0.3)
    w3, h3 = win_size(ov.hwnd)
    print(f"猛调 16 次后 {w3}x{h3}  scale={ov.scale:.2f}")
    if abs(ov.scale - auto) > 0.01:
        bad.append("压测后倍数没回到自动值")
    if (w3, h3) != (w0, h0):
        bad.append(f"回到自动值后尺寸不一致：{w0}x{h0} vs {w3}x{h3}")

    # ---- 越界夹紧 ----
    print("夹紧: set_scale(999) ->", ov.set_scale(999.0), " set_scale(0.1) ->", ov.set_scale(0.1))
    ov.set_scale(auto)
    wait_scale(ov, auto, 2.0)

    # ---- 配置往返 ----
    tmp = ROOT / "data" / "debug" / "cfg_fontscale.json"
    cfg = cfgmod.Config()
    cfg.font_scale = 1.75
    cfgmod.save(cfg, tmp)
    back = cfgmod.load(tmp)
    print(f"配置往返 font_scale: {cfg.font_scale} -> {back.font_scale}")
    if abs(back.font_scale - 1.75) > 1e-6:
        bad.append("font_scale 没能存/读回来")
    cfg.font_scale = 9.0
    if not any("字号" in p for p in cfg.validate()):
        bad.append("font_scale 越界没有被 validate 拦住")

    ctypes.windll.user32.PostMessageW(ov.hwnd, 0x0010, 0, 0)
    time.sleep(0.2)

    print("结果:", "通过" if not bad else "有问题")
    for b in bad:
        print("  -", b)
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
