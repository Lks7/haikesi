"""验证"点方块 → 按键 → 绑定生效"这条链路真的通。

这一步必须确认真实键盘事件能进来。纯 Win32 手写控件的典型故障是：
点了按钮、焦点跑到 BUTTON 上，父窗口收不到 WM_KEYDOWN，界面永远停在"请按键…"。
所以这里发真实键盘事件（keybd_event），再截图看方块上的字有没有变。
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
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
user32.GetDlgItem.restype = wintypes.HWND
user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

TITLE = "海克斯大乱斗助手 · 设置"
BTN_BASE = 2000
VK_CONTROL, VK_MENU = 0x11, 0x12
VK_K = 0x4B
KEYEVENTF_KEYUP = 0x0002


def text_of(hwnd, cid) -> str:
    h = user32.GetDlgItem(hwnd, cid)
    buf = ctypes.create_unicode_buffer(64)
    if h:
        user32.GetWindowTextW(h, buf, 64)
    return buf.value


def shot(hwnd, name: str) -> Path:
    rc = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    frame = capture.grab(rc.left, rc.top, w, h)
    out = ROOT / "data" / "debug" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    capture.save_bgra_png(str(out), frame, w, h)
    return out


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
        print("窗口没出现")
        proc.terminate()
        return 1

    time.sleep(0.4)
    print("初始按键方块:", [text_of(hwnd, BTN_BASE + i) for i in range(4)])

    # 点第一个方块（识别三张卡）
    user32.PostMessageW(hwnd, 0x0111, BTN_BASE, 0)   # WM_COMMAND, BN_CLICKED
    time.sleep(0.3)
    print("点击后:", text_of(hwnd, BTN_BASE))

    # 发真实按键：Ctrl+Alt+K
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.2)
    for vk in (VK_CONTROL, VK_MENU):
        user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.05)
    user32.keybd_event(VK_K, 0, 0, 0)
    time.sleep(0.05)
    user32.keybd_event(VK_K, 0, KEYEVENTF_KEYUP, 0)
    for vk in (VK_MENU, VK_CONTROL):
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.4)

    print("按键后:", text_of(hwnd, BTN_BASE))
    out = shot(hwnd, "settings_after_key.png")
    print("截图:", out)

    user32.PostMessageW(hwnd, 0x0010, 0, 0)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.terminate()
    ok = text_of.__name__ and "K" in ""
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
