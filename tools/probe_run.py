"""端到端：真跑主程序，确认常驻控制条出现，且"点按钮"能真的传到主循环。

两个细节：
  * 互斥体：用户可能已经开着一个旧实例，这里把它绕过去（只影响本次测试）。
  * 热键：测试里不注册，免得跟用户正在用的那份抢 F6，屏幕上还会弹"键被占用"。

点击只点【收起】——它只调浮窗.hide()，不抓屏、不碰游戏，是验证
"面板 -> 队列 -> 主循环 -> 动作"这条链路最干净的按钮。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
ENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [ENUMPROC, wt.LPARAM]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202

CHILD = r'''
import sys
sys.path.insert(0, r"{root}")

import app.hotkeys as hk


class _NoHotkeys:                 # 不注册全局热键，避免和已经开着的实例抢
    def __init__(self, *a, **k):
        pass
    def start(self):
        return self
    def reload(self, cfg=None):
        pass
    def stop(self):
        pass


hk.Hotkeys = _NoHotkeys

import app.main as m
m.claim_single_instance = lambda *a, **k: True
sys.argv = ["ARAMHelper"]
raise SystemExit(m.main())
'''


def find_all(prefix: str) -> list[int]:
    found: list[int] = []

    @ENUMPROC
    def cb(h, _l):
        buf = ctypes.create_unicode_buffer(160)
        user32.GetClassNameW(h, buf, 160)
        if buf.value.startswith(prefix):
            found.append(h)
        return True

    user32.EnumWindows(cb, 0)
    return found


def lp(x: int, y: int) -> int:
    return (y << 16) | (x & 0xFFFF)


def main() -> int:
    capture.set_dpi_aware()
    code = CHILD.format(root=str(ROOT))
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=str(ROOT))

    bar = overlay = 0
    for _ in range(50):
        time.sleep(0.2)
        bars = find_all("ARAMMayhemBar")
        ovs = find_all("ARAMMayhemOverlay")
        bar = bars[0] if bars else 0
        overlay = ovs[0] if ovs else 0
        if bar and overlay:
            break
    print("控制条:", bar, " 浮窗:", overlay, " 进程存活:", proc.poll() is None)
    if not bar:
        proc.terminate()
        return 1

    time.sleep(1.0)
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    hh = min(sh, 320)
    frame = capture.grab(0, 0, sw, hh)
    out = ROOT / "data" / "debug" / "live_top.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    capture.save_bgra_png(str(out), frame, sw, hh)
    print("顶部截图:", out)

    rc = wt.RECT()
    user32.GetWindowRect(bar, ctypes.byref(rc))
    print("控制条位置:", (rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top))
    print("浮窗可见(点收起前):", bool(user32.IsWindowVisible(overlay)))

    # 【收起】：按 panel.py 的同一套布局算坐标，不写死像素——
    # 这里最容易写成"看起来对、其实点歪了"，按钮加一个就会错位。
    from app.panel import BUTTONS, GAP, PAD, TITLE_W

    base_w = 2 * PAD + TITLE_W + GAP + sum(b[2] for b in BUTTONS) + len(BUTTONS) * GAP
    scale = (rc.right - rc.left) / base_w
    sx = lambda v: int(round(v * scale))          # noqa: E731
    x = sx(PAD + TITLE_W + GAP)
    centers = {}
    for action, _label, bw, _kind in BUTTONS:
        centers[action] = (x + sx(bw) / 2, sx(42) / 2)
        x += sx(bw) + sx(GAP)
    cx, cy = int(centers["hide"][0]), int(centers["hide"][1])
    print("点【收起】于客户区:", cx, cy)
    user32.PostMessageW(bar, WM_LBUTTONDOWN, 1, lp(cx, cy))
    time.sleep(0.06)
    user32.PostMessageW(bar, WM_LBUTTONUP, 0, lp(cx, cy))
    time.sleep(0.6)
    visible_after = bool(user32.IsWindowVisible(overlay))
    print("浮窗可见(点收起后):", visible_after)

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    ok = bool(bar) and not visible_after
    print("结果:", "通过" if ok else "有问题")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
