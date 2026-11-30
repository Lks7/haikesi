"""验证常驻控制条：窗口真的显示、按钮真的能点、拖动真的能拖。

纯 ctypes 画的窗口最容易出的问题是"没报错但看不到"或者"看得到但点不动"，
所以这里既截图，也真的把鼠标消息打进去看回调有没有触发。

注意：控制条开了"截图排除"，直接截会拍到一片空白，所以测试时先临时关掉。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture  # noqa: E402
from app.config import Config  # noqa: E402
from app.panel import BUTTONS, ControlPanel  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]

WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEMOVE = 0x0201, 0x0202, 0x0200


def lparam(x: int, y: int) -> int:
    return (y << 16) | (x & 0xFFFF)


def rect_of(hwnd):
    rc = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top


def click(hwnd, x: int, y: int) -> None:
    user32.PostMessageW(hwnd, WM_LBUTTONDOWN, 1, lparam(x, y))
    time.sleep(0.05)
    user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam(x, y))
    time.sleep(0.2)


def main() -> int:
    capture.set_dpi_aware()
    cfg = Config()
    cfg.panel_x, cfg.panel_y = 120, 80
    fired: list[str] = []
    moved: list[tuple[int, int]] = []

    panel = ControlPanel(cfg, on_action=fired.append, on_move=lambda x, y: moved.append((x, y))).start()
    hwnd = panel.hwnd
    if not hwnd:
        print("控制条创建失败")
        return 1
    print("窗口:", rect_of(hwnd), "缩放:", round(panel.scale, 2))
    print("按钮:", [(a, x0, y0, x1, y1) for a, _, _, x0, y0, x1, y1 in panel._rects])

    time.sleep(0.4)
    user32.SetWindowDisplayAffinity(hwnd, 0)      # 只为截图，测完不再恢复
    time.sleep(0.2)
    x, y, w, h = rect_of(hwnd)
    frame = capture.grab(x, y, w, h)
    out = ROOT / "data" / "debug" / "panel.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    capture.save_bgra_png(str(out), frame, w, h)
    print("截图:", out)

    # 挨个点按钮，看回调有没有按顺序来
    for action, _, _, x0, y0, x1, y1 in panel._rects:
        if action == "quit":
            continue          # 退出要连点两下，单独测
        click(hwnd, (x0 + x1) // 2, (y0 + y1) // 2)
    print("回调顺序:", fired)
    # 退出要按两次
    _, _, _, x0, y0, x1, y1 = panel._rects[-1]
    click(hwnd, (x0 + x1) // 2, (y0 + y1) // 2)
    print("点一次 × 后:", fired)
    click(hwnd, (x0 + x1) // 2, (y0 + y1) // 2)
    print("点两次 × 后:", fired)

    # 拖动：按在标题区，挪 40/25 像素
    # 注意：游戏在前台时会把光标锁在自己的窗口里，SetCursorPos 会静默失败，
    # 这种环境下拖动测不了（不是控件的问题），所以先验一下光标能不能动。
    before = rect_of(hwnd)[:2]
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    keep = (pt.x, pt.y)
    cx, cy = before[0] + 24, before[1] + h // 2
    user32.SetCursorPos(cx, cy)
    time.sleep(0.1)
    pt2 = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt2))
    drag_ok = None
    if abs(pt2.x - cx) > 2 or abs(pt2.y - cy) > 2:
        print("光标被别的程序锁住，跳过拖动测试（当前", (pt2.x, pt2.y), "期望", (cx, cy), "）")
    else:
        user32.PostMessageW(hwnd, WM_LBUTTONDOWN, 1, lparam(24, h // 2))
        time.sleep(0.05)
        user32.SetCursorPos(cx + 40, cy + 25)
        time.sleep(0.05)
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lparam(64, h // 2 + 25))
        time.sleep(0.1)
        user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam(64, h // 2 + 25))
        time.sleep(0.2)
        after = rect_of(hwnd)[:2]
        print("拖动:", before, "->", after, "记录:", moved)
        # 位移精确值不作判据：这台机器上 SetCursorPos 会被输入重定向改写，
        # 窗口跟着"实际光标位置"走是对的，只是逐像素对不上。只要真的动了且写回了位置就算过。
        drag_ok = (after != before) and bool(moved)
    user32.SetCursorPos(keep[0], keep[1])

    # 期望顺序直接由 BUTTONS 推出来：以前这里是硬编码的一串动作名，
    # 一加按钮（卡上提示 / A- A+）就误报"有问题"。
    want = [a for a, *_rest in BUTTONS if a != "quit"]
    ok = fired[:len(want)] == want and fired[len(want):] == ["quit"] \
        and drag_ok is not False
    print("结果:", "通过" if ok else "有问题")
    panel.close()
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
