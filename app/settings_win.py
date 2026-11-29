"""按键设置窗口 —— 纯 Win32 控件，不依赖 tkinter。

为什么不给个命令行参数就完事：
  改键的对象是玩家，不是开发者。要求玩家编辑 JSON 或记参数名，等于没做。
  这里给一个真窗口：点一下"F6"那个方块，然后按你想要的键，就绑上了。

窗口必须是普通可激活窗口（不能像浮窗那样 NOACTIVATE），因为要收键盘输入。
所以它会在游戏外弹出、抢焦点——这是设置该有的行为。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from . import config as cfgmod
from .overlay import auto_scale

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
    ]


WM_DESTROY, WM_COMMAND, WM_CLOSE = 0x0002, 0x0111, 0x0010
WM_KEYDOWN, WM_SYSKEYDOWN, WM_SETFONT = 0x0100, 0x0104, 0x0030
WM_CTLCOLORSTATIC, WM_ERASEBKGND = 0x0138, 0x0014

WS_CAPTION, WS_SYSMENU = 0x00C00000, 0x00080000
WS_CHILD, WS_VISIBLE = 0x40000000, 0x10000000
BS_PUSHBUTTON, BS_DEFPUSHBUTTON = 0x00000000, 0x00000001
WS_BORDER = 0x00800000
ES_AUTOHSCROLL, ES_PASSWORD = 0x0080, 0x0020

SW_SHOW, SWP_NOZORDER = 5, 0x0004
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LWIN, VK_RWIN, VK_ESCAPE = 0x5B, 0x5C, 0x1B
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN = 0x0001, 0x0002, 0x0004, 0x0008

# 改键时用低级键盘钩子收键，而不是等 WM_KEYDOWN。
# 原因：点了方块之后焦点在 BUTTON 上，键盘消息发给按钮，父窗口根本收不到，
# 于是"请按键…"会一直挂着——这是纯 Win32 手写控件最常见的坑。
WH_KEYBOARD_LL = 13
WM_KEYUP_CONST = 0x0101
WM_SYSKEYUP_CONST = 0x0105
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

# 左手/右手修饰键都映射到同一个修饰位
_MOD_OF_VK = {
    0x11: MOD_CONTROL, 0xA2: MOD_CONTROL, 0xA3: MOD_CONTROL,
    0x12: MOD_ALT, 0xA4: MOD_ALT, 0xA5: MOD_ALT,
    0x10: MOD_SHIFT, 0xA0: MOD_SHIFT, 0xA1: MOD_SHIFT,
    0x5B: MOD_WIN, 0x5C: MOD_WIN,
}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

ROWS = (
    ("scan", "识别三张卡"),
    ("hide", "收起面板"),
    ("setup", "打开设置"),
    ("calibrate", "标定截图"),
)

BG = 0x00F7F6F4          # COLORREF 是 BGR，浅灰底
FG = 0x00202028
FG_DIM = 0x00909098

BTN_BASE = 2000
ID_SAVE, ID_CANCEL, ID_RESET = 2100, 2101, 2102
ID_SEC_UP, ID_SEC_DOWN = 2110, 2111
ID_SEC_LABEL, ID_HINT1, ID_HINT2, ID_HINT3 = 1921, 1900, 1901, 1930
ID_FONT_UP, ID_FONT_DOWN, ID_FONT_LABEL, ID_FONT_AUTO = 2120, 2121, 2122, 2123
ID_FONT_HINT = 1941
ID_AI_URL, ID_AI_MODEL, ID_AI_KEY = 2200, 2201, 2202
ID_AI_TEST, ID_AI_RESULT = 2210, 2211

FONT_STEP = 0.1
FONT_MIN, FONT_MAX = 0.8, 3.0

user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetFocus.argtypes = [wintypes.HWND]
user32.GetKeyState.argtypes = [ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
user32.SendMessageW.restype = LRESULT
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
]
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, WPARAM, LPARAM]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

# 客户区基准尺寸（未缩放）
# 高度里要给"浮窗字号"这一行留位置，460 宽放不下"字号 + − 1.20× + 自动"以外的内容，
# 所以只留一组加减和一个数值，自动档单独一个按钮。
CLIENT_W, CLIENT_H = 460, 680


class SettingsWindow:
    """show_blocking() 一直跑到窗口关闭，返回新配置（取消返回 None）。"""

    def __init__(self, cfg: cfgmod.Config) -> None:
        self.cfg = cfg
        self.scale = 1.0
        self.result: cfgmod.Config | None = None
        self._pending: dict[str, str] = dict(cfg.bindings)
        self._seconds = float(cfg.show_seconds)
        self._font_scale = float(getattr(cfg, "font_scale", 0.0) or 0.0)   # 0 = 自动
        self._capture: str | None = None
        self._hwnd = None
        self._font = None
        self._font_small = None
        self._brush = None
        self._controls: dict[int, wintypes.HWND] = {}
        self._hook = None
        self._hook_proc = None
        self._mods: set[int] = set()

    def _s(self, v: float) -> int:
        return int(round(v * self.scale))

    # ---------- 对外 ----------
    def show_blocking(self) -> cfgmod.Config | None:
        hinst = kernel32.GetModuleHandleW(None)

        # 必须先把进程标成 DPI 感知再算尺寸：--setup 这条路径不走 main.run()，
        # 少了这一步，150% 缩放下窗口会被系统再放大一次，字全是糊的，
        # GetDeviceCaps 也只会老实回答 96，所有 s() 缩放都白算。
        from .capture import set_dpi_aware

        set_dpi_aware()

        hdc = user32.GetDC(None)
        dpi = gdi32.GetDeviceCaps(hdc, 88) or 96      # LOGPIXELSX
        user32.ReleaseDC(None, hdc)
        self.scale = dpi / 96.0

        self._brush = gdi32.CreateSolidBrush(BG)
        self._font = gdi32.CreateFontW(
            -self._s(15), 0, 0, 0, 400, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei UI"
        )
        self._font_small = gdi32.CreateFontW(
            -self._s(12), 0, 0, 0, 400, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei UI"
        )

        class_name = f"ARAMMayhemSettings{id(self)}"
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))   # IDC_ARROW
        wc.hbrBackground = self._brush
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        style = WS_CAPTION | WS_SYSMENU
        rc = wintypes.RECT(0, 0, self._s(CLIENT_W), self._s(CLIENT_H))
        user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, 0)
        w, h = rc.right - rc.left, rc.bottom - rc.top

        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        self._hwnd = user32.CreateWindowExW(
            0, class_name, "海克斯大乱斗助手 · 设置", style,
            max(0, (sw - w) // 2), max(0, (sh - h) // 2 - self._s(30)), w, h,
            None, None, hinst, None,
        )
        if not self._hwnd:
            return None

        self._build_controls()
        user32.ShowWindow(self._hwnd, SW_SHOW)
        user32.SetForegroundWindow(self._hwnd)
        user32.SetFocus(self._hwnd)

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        return self.result

    # ---------- 控件 ----------
    def _mk(self, cls: str, text: str, x: int, y: int, w: int, h: int, cid: int, style: int = 0):
        hwnd = user32.CreateWindowExW(
            0, cls, text, WS_CHILD | WS_VISIBLE | style,
            x, y, w, h, self._hwnd, cid, kernel32.GetModuleHandleW(None), None,
        )
        if hwnd:
            font = self._font_small if cls == "STATIC" else self._font
            user32.SendMessageW(hwnd, WM_SETFONT, ctypes.c_size_t(font), 1)
            self._controls[cid] = hwnd
        return hwnd

    def _build_controls(self) -> None:
        s = self._s
        self._mk("STATIC", "点右侧方块，然后按下你想用的键（可配合 Ctrl / Alt / Shift）。",
                 s(26), s(18), s(408), s(22), ID_HINT1)
        self._mk("STATIC", "按 Esc 取消这一次修改。", s(26), s(40), s(408), s(22), ID_HINT2)

        y = s(78)
        for i, (action, label) in enumerate(ROWS):
            self._mk("STATIC", label, s(28), y + s(7), s(116), s(24), 1910 + i)
            self._mk("BUTTON", self._pending.get(action, ""), s(150), y, s(196), s(32),
                     BTN_BASE + i, BS_PUSHBUTTON)
            y += s(44)

        y += s(4)
        self._mk("STATIC", "面板停留（秒）", s(28), y + s(9), s(116), s(24), 1920)
        self._mk("BUTTON", "－", s(150), y + s(2), s(46), s(32), ID_SEC_DOWN, BS_PUSHBUTTON)
        self._mk("STATIC", f"{self._seconds:.0f}", s(206), y + s(9), s(56), s(24), ID_SEC_LABEL)
        self._mk("BUTTON", "＋", s(272), y + s(2), s(46), s(32), ID_SEC_UP, BS_PUSHBUTTON)
        y += s(48)

        # 浮窗字号：游戏里字看不清是最常见的抱怨，这里给精确调整，
        # 常驻控制条上也有 A-/A+ 可以先粗调（不用进这个窗口）。
        self._mk("STATIC", "浮窗字号", s(28), y + s(9), s(116), s(24), 1940)
        self._mk("BUTTON", "－", s(150), y + s(2), s(46), s(32), ID_FONT_DOWN, BS_PUSHBUTTON)
        self._mk("STATIC", self._font_text(), s(206), y + s(9), s(56), s(24), ID_FONT_LABEL)
        self._mk("BUTTON", "＋", s(272), y + s(2), s(46), s(32), ID_FONT_UP, BS_PUSHBUTTON)
        self._mk("BUTTON", "自动", s(324), y + s(2), s(108), s(32), ID_FONT_AUTO, BS_PUSHBUTTON)
        y += s(44)
        self._mk("STATIC", self._font_hint(), s(28), y, s(404), s(22), ID_FONT_HINT)
        y += s(30)

        self._mk("STATIC", "保存后立刻生效，不用重启程序。", s(28), y, s(408), s(22), ID_HINT3)

        # ---- AI 解释（可选）----
        # 只做 OpenAI 兼容格式：base_url + model + key 三件套，
        # DeepSeek / 通义 / Kimi / 本地 vLLM 都是这套。
        y += s(26)
        self._mk("STATIC", "AI 解释（可选）—— 填了 Key 才启用，每条强化下面多一句「为什么拿」",
                 s(26), y, s(414), s(22), 1931)
        y += s(26)
        self._mk("STATIC", "接口地址", s(28), y + s(5), s(116), s(24), 1932)
        self._mk("EDIT", self.cfg.ai_base_url, s(150), y, s(286), s(30), ID_AI_URL,
                 WS_BORDER | ES_AUTOHSCROLL)
        y += s(32)
        self._mk("STATIC", "模型名", s(28), y + s(5), s(116), s(24), 1933)
        self._mk("EDIT", self.cfg.ai_model, s(150), y, s(286), s(30), ID_AI_MODEL,
                 WS_BORDER | ES_AUTOHSCROLL)
        y += s(32)
        self._mk("STATIC", "API Key", s(28), y + s(5), s(116), s(24), 1934)
        self._mk("EDIT", self.cfg.ai_api_key, s(150), y, s(286), s(30), ID_AI_KEY,
                 WS_BORDER | ES_AUTOHSCROLL | ES_PASSWORD)
        y += s(36)
        self._mk("BUTTON", "测试连接", s(150), y, s(92), s(30), ID_AI_TEST, BS_PUSHBUTTON)
        self._mk("STATIC", "", s(252), y + s(6), s(184), s(22), ID_AI_RESULT)
        y += s(30)
        # 拆成两行：这一整句在一行里放不下，换行后第二行会被下面的按钮压住
        self._mk("STATIC", "OpenAI 兼容格式。地址填到 /v1 为止，例如：",
                 s(28), y, s(404), s(22), 1935)
        y += s(22)
        self._mk("STATIC", "https://api.deepseek.com/v1", s(28), y, s(404), s(22), 1936)

        by = s(CLIENT_H) - s(58)
        self._mk("BUTTON", "恢复默认", s(26), by, s(98), s(34), ID_RESET, BS_PUSHBUTTON)
        self._mk("BUTTON", "取消", s(CLIENT_W) - s(26) - s(200), by, s(94), s(34), ID_CANCEL, BS_PUSHBUTTON)
        self._mk("BUTTON", "保存", s(CLIENT_W) - s(26) - s(98), by, s(98), s(34), ID_SAVE, BS_DEFPUSHBUTTON)

    def _font_value(self) -> float:
        """当前实际倍数：手动就是存的值，自动就现算。"""
        if self._font_scale > 0:
            return self._font_scale
        try:
            return auto_scale()
        except Exception:  # noqa: BLE001
            return 1.0

    def _font_text(self) -> str:
        return f"{self._font_value():.2f}×"

    def _font_hint(self) -> str:
        """一行说明当前是自动还是手动，免得"点了自动怎么数字还在"的困惑。"""
        if self._font_scale <= 0:
            return "自动：按屏幕高度算（1080p ×1.13，1440p ×1.5，4K ×2.25）"
        return "手动档。点【自动】可以回到跟随屏幕分辨率。"

    def _set_text(self, cid: int, text: str) -> None:
        hwnd = self._controls.get(cid)
        if hwnd:
            user32.SetWindowTextW(hwnd, str(text))

    def _text(self, cid: int) -> str:
        """读 EDIT 控件里的内容。"""
        hwnd = self._controls.get(cid)
        if not hwnd:
            return ""
        n = max(0, user32.GetWindowTextLengthW(hwnd))
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _test_ai(self) -> None:
        """点一下发一个最小请求，确认 base_url / model / key 三者都对得上。

        同步阻塞（最长 10 秒）——只在用户主动点按钮时发生，可接受；
        真要异步还得处理窗口消息循环，代价不值。
        """
        from . import ai as aimod

        cfg = aimod.AiConfig(
            base_url=self._text(ID_AI_URL).strip(),
            model=self._text(ID_AI_MODEL).strip(),
            api_key=self._text(ID_AI_KEY).strip(),
            timeout=10.0,
        )
        if not cfg.ready:
            self._set_text(ID_AI_RESULT, "三项都要填")
            return
        self._set_text(ID_AI_RESULT, "正在连接…")
        try:
            reply = aimod.probe(cfg)
            self._set_text(ID_AI_RESULT, f"通了：{reply[:14] or '空回复'}")
        except Exception as exc:  # noqa: BLE001
            self._set_text(ID_AI_RESULT, "失败，详情见弹窗")
            user32.MessageBoxW(self._hwnd, f"{type(exc).__name__}: {exc}", "连接失败", 0x00000030)

    def _close(self) -> None:
        if self._hwnd:
            user32.DestroyWindow(self._hwnd)

    # ---------- 保存 ----------
    def _save(self) -> None:
        new = cfgmod.Config(**dict(self.cfg.__dict__))
        new.hotkey_scan = self._pending["scan"]
        new.hotkey_hide = self._pending["hide"]
        new.hotkey_setup = self._pending["setup"]
        new.hotkey_calibrate = self._pending["calibrate"]
        new.show_seconds = self._seconds
        new.font_scale = float(self._font_scale or 0.0)
        new.ai_base_url = self._text(ID_AI_URL).strip()
        new.ai_model = self._text(ID_AI_MODEL).strip()
        new.ai_api_key = self._text(ID_AI_KEY).strip()
        problems = new.validate()
        if problems:
            user32.MessageBoxW(self._hwnd, "\n".join(problems), "这几个键还不能用", 0x00000030)
            return
        self.result = new
        self._close()

    # ---------- 交互 ----------
    def _on_command(self, cid: int) -> None:
        if BTN_BASE <= cid < BTN_BASE + len(ROWS):
            self._start_capture(ROWS[cid - BTN_BASE][0])
        elif cid == ID_SAVE:
            self._save()
        elif cid == ID_CANCEL:
            self.result = None
            self._close()
        elif cid == ID_RESET:
            d = cfgmod.Config()
            self._pending = dict(d.bindings)
            self._seconds = float(d.show_seconds)
            self._font_scale = float(getattr(d, "font_scale", 0.0) or 0.0)
            self._sync_font_row()
            for i, (action, _) in enumerate(ROWS):
                self._set_text(BTN_BASE + i, self._pending[action])
            self._set_text(ID_SEC_LABEL, f"{self._seconds:.0f}")
            self._set_text(ID_AI_URL, d.ai_base_url)
            self._set_text(ID_AI_MODEL, d.ai_model)
            self._set_text(ID_AI_KEY, "")
        elif cid == ID_SEC_UP:
            self._seconds = min(600.0, self._seconds + 5)
            self._set_text(ID_SEC_LABEL, f"{self._seconds:.0f}")
        elif cid == ID_SEC_DOWN:
            self._seconds = max(5.0, self._seconds - 5)
            self._set_text(ID_SEC_LABEL, f"{self._seconds:.0f}")
        elif cid == ID_FONT_UP:
            # 从"自动"起步时先落到当前自动值，再往上加，避免第一次点就跳一大截
            base = self._font_value()
            self._font_scale = round(min(FONT_MAX, base + FONT_STEP), 2)
            self._sync_font_row()
        elif cid == ID_FONT_DOWN:
            base = self._font_value()
            self._font_scale = round(max(FONT_MIN, base - FONT_STEP), 2)
            self._sync_font_row()
        elif cid == ID_FONT_AUTO:
            self._font_scale = 0.0
            self._sync_font_row()
        elif cid == ID_AI_TEST:
            self._test_ai()

    def _sync_font_row(self) -> None:
        self._set_text(ID_FONT_LABEL, self._font_text())
        self._set_text(ID_FONT_HINT, self._font_hint())

    @staticmethod
    def _row_index(action: str) -> int:
        return [a for a, _ in ROWS].index(action)

    def _start_capture(self, action: str) -> None:
        if self._capture:
            self._set_text(BTN_BASE + self._row_index(self._capture), self._pending[self._capture])
        self._capture = action
        self._mods.clear()
        idx = self._row_index(action)
        self._set_text(BTN_BASE + idx, "请按键…")
        user32.SetFocus(self._hwnd)
        if not self._hook:
            self._hook_proc = HOOKPROC(self._hook_proc_fn)
            try:
                self._hook = user32.SetWindowsHookExW(
                    WH_KEYBOARD_LL, self._hook_proc, kernel32.GetModuleHandleW(None), 0
                )
            except Exception:  # noqa: BLE001
                self._hook = None
            if not self._hook:
                # 钩子没装上也能用：焦点已给主窗口，WM_KEYDOWN 走得通
                self._set_text(BTN_BASE + idx, "请按键…")

    def _stop_capture(self) -> None:
        if self._hook:
            try:
                user32.UnhookWindowsHookEx(self._hook)
            except Exception:  # noqa: BLE001
                pass
            self._hook = None

    def _cancel_capture(self) -> None:
        if self._capture:
            self._set_text(BTN_BASE + self._row_index(self._capture), self._pending[self._capture])
            self._capture = None
        self._stop_capture()

    def _hook_proc_fn(self, n_code, wparam, lparam):
        """低级键盘钩子：不管焦点在哪个控件上都先到这里。

        修饰键状态自己维护：GetAsyncKeyState 在钩子回调里查 Ctrl/Alt 经常拿不到
        （合成按键、以及事件处理时序都会影响），实测会退化成只拿到主键。
        """
        try:
            if n_code == 0:
                msg = int(wparam)
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = int(kb.vkCode)
                down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
                up = msg in (WM_KEYUP_CONST, WM_SYSKEYUP_CONST)
                if vk in _MOD_OF_VK:
                    if down:
                        self._mods.add(_MOD_OF_VK[vk])
                    elif up:
                        self._mods.discard(_MOD_OF_VK[vk])
                if self._capture and down:
                    if vk == VK_ESCAPE:
                        self._cancel_capture()
                    elif vk not in MODIFIER_VKS:
                        self._apply_key(vk)
                    return 1      # 吞掉，免得同时触发按钮的默认行为
        except Exception:  # noqa: BLE001
            pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    def _on_key(self, vk: int) -> bool:
        """钩子装不上时的兜底路径（焦点在主窗口上，WM_KEYDOWN 可达）。"""
        if not self._capture:
            return False
        if vk in MODIFIER_VKS:
            return True
        if vk == VK_ESCAPE:
            self._cancel_capture()
            return True
        self._apply_key(vk)
        return True

    def _apply_key(self, vk: int) -> None:
        if not self._capture:
            return
        # 钩子里自己追踪的修饰键状态优先；再并上一次异步查询兜住"钩子装晚了"的情况
        mods = sum(self._mods)
        if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
            mods |= MOD_CONTROL
        if user32.GetAsyncKeyState(VK_MENU) & 0x8000:
            mods |= MOD_ALT
        if user32.GetAsyncKeyState(VK_SHIFT) & 0x8000:
            mods |= MOD_SHIFT
        if (user32.GetAsyncKeyState(VK_LWIN) | user32.GetAsyncKeyState(VK_RWIN)) & 0x8000:
            mods |= MOD_WIN
        action = self._capture
        spec = cfgmod.normalize(mods, vk)
        self._pending[action] = spec
        self._set_text(BTN_BASE + self._row_index(action), spec)
        self._capture = None
        self._stop_capture()

    # ---------- 消息 ----------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND:
            self._on_command(int(wparam) & 0xFFFF)
            return 0
        if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
            if self._on_key(int(wparam) & 0xFFFF):
                return 0
        if msg == WM_ERASEBKGND:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            user32.FillRect(wintypes.HDC(wparam), ctypes.byref(rc), self._brush)
            return 1
        if msg == WM_CTLCOLORSTATIC:
            hdc = wintypes.HDC(wparam)
            gdi32.SetBkMode(hdc, 1)          # TRANSPARENT
            gdi32.SetTextColor(hdc, FG)
            return int(self._brush) if self._brush else 0
        if msg == WM_CLOSE:
            self._stop_capture()      # 钩子是全局的，窗口关掉必须解掉
            self.result = None
            self._close()
            return 0
        if msg == WM_DESTROY:
            self._stop_capture()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
