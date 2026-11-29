"""验证打包后的 exe：浮窗有没有出来、热键能不能触发。

浮窗设置了"截图不可见"（WDA_EXCLUDEFROMCAPTURE），所以不能靠截屏判断，
改为直接枚举窗口，看它是否可见、尺寸是否合理。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE_DIR = ROOT / "dist" / "ARAMHelper"
EXE = EXE_DIR / "ARAMHelper.exe"
LOG = EXE_DIR / "data" / "run.log"

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_size_t]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [ENUMPROC, wintypes.LPARAM]

VK_F6, UP = 0x75, 0x0002


def find_overlay() -> list[tuple[int, int, int, int]]:
    found: list[tuple[int, int, int, int]] = []

    def cb(hwnd, _):
        cls = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls, 128)
        if "ARAMMayhemOverlay" in cls.value:
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            vis = bool(user32.IsWindowVisible(hwnd))
            found.append((vis, rc.left, rc.top, rc.right - rc.left))
        return True

    user32.EnumWindows(ENUMPROC(cb), 0)
    return found


def main() -> int:
    if not EXE.exists():
        print("没找到 exe，先跑 build_exe.py")
        return 1
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if LOG.exists():
        LOG.unlink()

    proc = subprocess.Popen([str(EXE)], cwd=str(EXE_DIR))
    try:
        time.sleep(4.5)
        wins = find_overlay()
        print("浮窗窗口:", wins or "没找到")
        visible = [w for w in wins if w[0]]
        print("可见的浮窗:", visible or "无")

        user32.keybd_event(VK_F6, 0, 0, 0)
        time.sleep(0.1)
        user32.keybd_event(VK_F6, 0, UP, 0)
        time.sleep(3.0)

        lines = LOG.read_text(encoding="utf-8", errors="ignore").splitlines() if LOG.exists() else []
        print("--- 日志 ---")
        for ln in lines[-10:]:
            print(" ", ln)
        ok_win = bool(visible)
        ok_key = any("没找到对局窗口" in ln for ln in lines)
        print("浮窗显示:", "OK" if ok_win else "失败")
        print("F6 生效:", "OK" if ok_key else "失败")
        return 0 if (ok_win and ok_key) else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
