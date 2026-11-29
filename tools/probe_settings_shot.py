"""把设置窗按"窗口自身内容"抓下来，用于核对字号/间距。

为什么不用抓屏：游戏在这台机器上是置顶的，普通 BitBlt 截到的是游戏画面，
窗口就算开着也看不见。PrintWindow(PW_RENDERFULLCONTENT) 让窗口把自己重画到
一张内存位图上，被盖住也照样能看。

用法：python tools/probe_settings_shot.py [输出名]
"""

from __future__ import annotations

import ctypes
import struct
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]

TITLE = "海克斯大乱斗助手 · 设置"
PW_RENDERFULLCONTENT = 0x00000002


def shoot(hwnd, path: Path) -> tuple[int, int]:
    rc = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    old = gdi32.SelectObject(dc, bmp)
    try:
        user32.PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT)

        bmi = capture.BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(capture.BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits.argtypes = [
            wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
            ctypes.c_void_p, ctypes.POINTER(capture.BITMAPINFO), wintypes.UINT,
        ]
        if gdi32.GetDIBits(dc, bmp, 0, h, buf, ctypes.byref(bmi), 0) == 0:
            raise RuntimeError("GetDIBits 失败")
        path.parent.mkdir(parents=True, exist_ok=True)
        capture.save_bgra_png(str(path), buf.raw, w, h)
        return w, h
    finally:
        gdi32.SelectObject(dc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(dc)
        user32.ReleaseDC(None, screen)


def main() -> int:
    capture.set_dpi_aware()
    name = sys.argv[1] if len(sys.argv) > 1 else "settings_shot.png"
    proc = subprocess.Popen([sys.executable, "-m", "app.main", "--setup"], cwd=str(ROOT))
    hwnd = None
    for _ in range(40):
        time.sleep(0.15)
        hwnd = user32.FindWindowW(None, TITLE)
        if hwnd:
            break
    if not hwnd:
        print("没找到设置窗")
        proc.terminate()
        return 1
    time.sleep(0.6)
    out = ROOT / "data" / "debug" / name
    print("窗口", shoot(hwnd, out), "->", out)
    user32.PostMessageW(hwnd, 0x0010, 0, 0)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
