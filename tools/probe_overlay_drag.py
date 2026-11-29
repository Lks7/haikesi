"""验证识别结果浮窗能被鼠标拖动，并且拖完记住位置。

注意：不要用 SetCursorPos 做绝对定位——这台机器上光标会被重定向，
断言会假失败。这里改成"按下后窗口必须跟着光标走"的断言：
期望位置 = 当前光标位置 - 按下时的抓取偏移。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import capture  # noqa: E402
from app.overlay import Overlay  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

WM_LBUTTONDOWN, WM_MOUSEMOVE, WM_LBUTTONUP = 0x0201, 0x0200, 0x0202


def rect_of(hwnd) -> tuple[int, int, int, int]:
    rc = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top


def cursor() -> tuple[int, int]:
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def main() -> int:
    capture.set_dpi_aware()
    moved: list[tuple[int, int]] = []

    ov = Overlay()
    ov.pin = False
    ov.on_move = lambda x, y: moved.append((x, y))
    ov.start()
    if not ov.hwnd:
        print("浮窗创建失败")
        return 2
    ov.show([{"text": "拖动测试", "tone": "title", "size": 16}], seconds=30)
    time.sleep(0.4)

    before = rect_of(ov.hwnd)
    print("初始:", before)

    # 注入光标：按下时 (grip_x, grip_y)，移动后到别处。
    # 不读真实光标是因为这台机器上它会被输入重定向，位置一直在漂。
    grip_pt = (before[0] + 30, before[1] + 18)
    move_pt = (grip_pt[0] - 120, grip_pt[1] + 90)

    ov._cursor = lambda: grip_pt
    user32.PostMessageW(ov.hwnd, WM_LBUTTONDOWN, 1, lparam(30, 18))
    time.sleep(0.25)
    grip = ov._drag
    print("抓取偏移:", grip, "（应为 30,18）")
    if not grip:
        print("没进入拖动态")
        return 2

    ov._cursor = lambda: move_pt
    user32.PostMessageW(ov.hwnd, WM_MOUSEMOVE, 1, lparam(30, 18))
    time.sleep(0.3)
    after = rect_of(ov.hwnd)
    want = (move_pt[0] - grip[0], move_pt[1] - grip[1])
    print("移动后:", after, "期望:", want)

    user32.PostMessageW(ov.hwnd, WM_LBUTTONUP, 0, lparam(30, 18))
    time.sleep(0.3)
    released = rect_of(ov.hwnd)
    print("松开后:", released, "ov.pos:", ov.pos, "回调:", moved)

    ov._cursor = lambda: grip_pt
    ov.show([{"text": "第二次显示", "tone": "title", "size": 16}], seconds=5)
    time.sleep(0.4)
    again = rect_of(ov.hwnd)
    print("重新显示后:", again)

    ok_follow = abs(after[0] - want[0]) <= 2 and abs(after[1] - want[1]) <= 2
    ok_moved = after[:2] == want
    ok_pos = ov.pos == (released[0], released[1]) and bool(moved)
    ok_keep = abs(again[0] - released[0]) <= 2 and abs(again[1] - released[1]) <= 2
    print(f"跟随={ok_follow} 位移生效={ok_moved} 记住={ok_pos} 二次显示守住={ok_keep}")
    print("结果:", "通过" if (ok_follow and ok_moved and ok_pos and ok_keep) else "有问题")
    ov.hide()
    return 0 if (ok_follow and ok_moved and ok_pos and ok_keep) else 2


if __name__ == "__main__":
    raise SystemExit(main())
