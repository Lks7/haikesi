"""验证全局热键真的注册上了：启动主程序 → 发真实 F6 → 看日志有没有反应。

RegisterHotKey 传错参数不会报错，只会"按了没反应"，所以必须发真实按键验证。
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "run.log"

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.keybd_event.argtypes = [wintypes_byte := ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_size_t]

VK_F6 = 0x75
UP = 0x0002


def tail(n: int = 30) -> list[str]:
    if not LOG.exists():
        return []
    return LOG.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]


def main() -> int:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if LOG.exists():
        LOG.unlink()

    proc = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=str(ROOT),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(3.0)
        user32.keybd_event(VK_F6, 0, 0, 0)
        time.sleep(0.1)
        user32.keybd_event(VK_F6, 0, UP, 0)
        time.sleep(2.5)

        lines = tail()
        hit_reg = any("热键已注册" in ln for ln in lines)
        hit_scan = any("没找到对局窗口" in ln for ln in lines) or any("强化卡" in ln for ln in lines)
        print("--- 日志 ---")
        for ln in lines[-12:]:
            print(" ", ln)
        print("热键注册:", "OK" if hit_reg else "没看到")
        print("F6 触发扫描:", "OK" if hit_scan else "没反应")
        return 0 if (hit_reg and hit_scan) else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
