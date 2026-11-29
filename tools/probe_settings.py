"""验证设置窗能真的打开：启动 --setup，找到窗口，截一张图，然后关掉。

纯 ctypes 写的窗口最容易出的问题是"没报错但根本没显示"（class 注册失败、
控件尺寸算错、窗口在屏幕外）。所以必须眼见为实。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

TITLE = "海克斯大乱斗助手 · 设置"


def main() -> int:
    capture.set_dpi_aware()
    proc = subprocess.Popen([sys.executable, "-m", "app.main", "--setup"], cwd=str(ROOT))
    hwnd = None
    for _ in range(40):
        time.sleep(0.15)
        hwnd = user32.FindWindowW(None, TITLE)
        if hwnd:
            break
    if not hwnd:
        print("没找到设置窗 —— 窗口创建失败")
        proc.terminate()
        return 1

    time.sleep(0.5)
    rc = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    print(f"窗口 {w}x{h} @ ({rc.left},{rc.top})")
    frame = capture.grab(rc.left, rc.top, w, h)
    out = ROOT / "data" / "debug" / "settings.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    capture.save_bgra_png(str(out), frame, w, h)
    print("截图:", out)

    user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.terminate()
    print("已关闭，退出码", proc.returncode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
