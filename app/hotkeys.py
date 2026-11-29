"""全局热键。

比原来硬编码 F6/F7 多做了两件事：
  * 支持任意键与修饰键组合（F1~F24、A~Z、0~9、小键盘、方向键等），见 config.parse
  * 支持运行时改键 —— 设置窗保存后调 reload()，线程会把旧热键注销再重新注册，
    不用重启程序

用 PeekMessage 轮询而不是 GetMessage 阻塞，是为了让 reload() 能立刻生效。
40ms 一轮的代价约等于零，但换来"改完键马上能用"。
"""

from __future__ import annotations

import ctypes
import queue
import threading
import time
from ctypes import wintypes

from . import config as cfgmod

WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
]

# 动作名必须在配置里存在；顺序决定热键 ID
ACTIONS = ("scan", "hide", "setup", "calibrate")
LABELS = {
    "scan": "识别三张卡",
    "hide": "收起面板",
    "setup": "打开设置",
    "calibrate": "标定截图",
}


class Hotkeys:
    def __init__(self, cfg: cfgmod.Config, events: queue.Queue) -> None:
        self.cfg = cfg
        self.events = events
        self.registered: dict[str, str] = {}
        self._lock = threading.Lock()
        self._reload = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Hotkeys":
        self._thread.start()
        return self

    def reload(self, cfg: cfgmod.Config | None = None) -> None:
        """设置窗保存后调用。换配置 + 通知线程重注册。"""
        if cfg is not None:
            with self._lock:
                self.cfg = cfg
        self._reload.set()

    def stop(self) -> None:
        self._stop.set()

    # ---------- 内部 ----------
    def _unregister_all(self) -> None:
        for action in list(self.registered):
            user32.UnregisterHotKey(None, ACTIONS.index(action) + 1)
            self.registered.pop(action, None)

    def _register_all(self) -> None:
        with self._lock:
            cfg = self.cfg
        self._unregister_all()
        errors: list[str] = []
        for action in ACTIONS:
            spec = cfg.bindings.get(action) or ""
            try:
                mods, vk = cfgmod.parse(spec)
            except ValueError as exc:
                errors.append(f"{LABELS[action]}：{exc}")
                continue
            if user32.RegisterHotKey(None, ACTIONS.index(action) + 1, mods | cfgmod.MOD_NOREPEAT, vk):
                self.registered[action] = spec
            else:
                # 最常见原因：被游戏或其他工具占了。要说清是哪个键，不然玩家只会觉得"按了没反应"
                errors.append(f"{spec}（{LABELS[action]}）被其他程序占用，换个键试试")
        if errors:
            self.events.put(("log", "；".join(errors)))
        self.events.put(("ready", dict(self.registered)))

    def _run(self) -> None:
        self._register_all()
        msg = wintypes.MSG()
        while not self._stop.is_set():
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_HOTKEY:
                    idx = int(msg.wParam) - 1
                    if 0 <= idx < len(ACTIONS):
                        self.events.put(("hotkey", ACTIONS[idx]))
            if self._reload.is_set():
                self._reload.clear()
                self._register_all()
            time.sleep(0.04)
