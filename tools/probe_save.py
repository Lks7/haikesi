"""端到端验证：改键 → 保存 → 落到 config.json → 程序重启后能读回来。

跑完会自动还原原来的配置，不会把你已经设好的键冲掉。
"""

from __future__ import annotations

import ctypes
import json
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
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]

TITLE = "海克斯大乱斗助手 · 设置"
CFG = ROOT / "data" / "config.json"
BTN_SCAN, ID_SAVE = 2000, 2100
VK_CONTROL, VK_MENU, VK_K = 0x11, 0x12, 0x4B
UP = 0x0002


def main() -> int:
    backup = CFG.read_text(encoding="utf-8") if CFG.exists() else None
    capture.set_dpi_aware()
    try:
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
        user32.PostMessageW(hwnd, 0x0111, BTN_SCAN, 0)
        time.sleep(0.25)
        user32.SetForegroundWindow(hwnd)
        for vk in (VK_CONTROL, VK_MENU):
            user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.05)
        user32.keybd_event(VK_K, 0, 0, 0)
        user32.keybd_event(VK_K, 0, UP, 0)
        for vk in (VK_MENU, VK_CONTROL):
            user32.keybd_event(vk, 0, UP, 0)
        time.sleep(0.3)

        user32.PostMessageW(hwnd, 0x0111, ID_SAVE, 0)     # 点保存
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            print("保存后窗口没关，可能校验没过")
            proc.terminate()
            return 1

        if not CFG.exists():
            print("config.json 没生成")
            return 1
        data = json.loads(CFG.read_text(encoding="utf-8"))
        print("写入的内容:", {k: data[k] for k in ("hotkey_scan", "hotkey_hide", "show_seconds")})

        # 读回来再验一遍，模拟下次启动
        from app import config as cfgmod

        cfg = cfgmod.load()
        print("读回:", cfg.bindings, "| 校验:", cfg.validate() or "通过")
        ok = cfg.hotkey_scan == "Ctrl+Alt+K" and not cfg.validate()
        print("结果:", "通过" if ok else "失败")
        return 0 if ok else 1
    finally:
        if backup is None:
            CFG.unlink(missing_ok=True)
            print("已删除测试产生的 config.json")
        else:
            CFG.write_text(backup, encoding="utf-8")
            print("已还原原配置")


if __name__ == "__main__":
    raise SystemExit(main())
