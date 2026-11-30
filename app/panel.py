"""常驻控制条：屏幕顶部一条小横条，用鼠标点就能识别。

为什么非要有它：
  RegisterHotKey 注册成功，不等于按下去能收到 WM_HOTKEY。国服客户端带反作弊，
  有些机器上游戏进程的完整性级别比本工具高，系统会把热键消息拦在半路——
  表现就是"设置里明明写着 F6，按了没反应"。与其让玩家去猜环境，
  不如给一个肉眼可见、鼠标点得到的入口：点击一定能送到。

窗口风格：WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED
  -> 永远在最上层；点它不会把游戏切到后台（NOACTIVATE 是关键）；
     不进任务栏；半透明。
再叠加 WDA_EXCLUDEFROMCAPTURE：抓屏时看不到它，否则它会被自己的 OCR 读进去。

控件全部自己画（没有子窗口、没有 tkinter）：按钮只是几个矩形 + 命中测试，
这条路径上没有焦点、没有 Tab 顺序、没有主题，反而最不容易出问题。
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND),
        ("dwHoverTime", wintypes.DWORD),
    ]


WM_PAINT, WM_DESTROY, WM_CLOSE, WM_TIMER = 0x000F, 0x0002, 0x0010, 0x0113
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSELEAVE = 0x0200, 0x0201, 0x0202, 0x02A3
WM_SETCURSOR, WM_MOUSEACTIVATE, WM_ERASEBKGND, WM_CAPTURECHANGED = 0x0020, 0x0021, 0x0014, 0x0215
MA_NOACTIVATE = 3
TME_LEAVE = 0x0002

WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000008, 0x00000080, 0x08000000
WS_EX_LAYERED = 0x00080000
SW_SHOWNOACTIVATE, SW_HIDE = 4, 0
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
LWA_ALPHA = 0x00000002
WDA_EXCLUDEFROMCAPTURE = 0x00000011

DT_CENTER, DT_VCENTER, DT_SINGLELINE, DT_NOPREFIX = 0x0001, 0x0004, 0x0020, 0x0800
TRANSPARENT_BK = 1
LOGPIXELSX = 88
IDC_ARROW, IDC_HAND, IDC_SIZEALL = 32512, 32649, 32646
NULL_PEN = 8

# 客户区基准尺寸（96 DPI 下），实际会按系统缩放放一遍
BAR_H, PAD, GAP, TITLE_W = 42, 5, 4, 56
ALPHA = 236


def color(r: int, g: int, b: int) -> int:
    """COLORREF 是 BGR 顺序，别直接写 0xRRGGBB。"""
    return r | (g << 8) | (b << 16)


BG = color(24, 24, 29)
BORDER = color(54, 54, 64)
BTN = color(37, 37, 45)
BTN_HOT = color(52, 52, 62)
BTN_DOWN = color(70, 70, 82)
PRIMARY = color(30, 56, 52)
PRIMARY_HOT = color(39, 73, 67)
PRIMARY_DOWN = color(48, 90, 82)
CLOSE_HOT = color(120, 46, 46)
# 退出按钮的常态底色：暗红而不是普通灰，扫一眼就知道这里是"关掉它"。
CLOSE_IDLE = color(56, 32, 38)
TEXT = color(228, 228, 234)
TEXT_DIM = color(138, 138, 150)
ACCENT = color(126, 222, 198)
GOLD = color(255, 205, 108)
RED = color(238, 128, 120)

# (动作, 文案, 宽度, 样式) —— 顺序即从左到右
# A- / A+ 是给"游戏里发现浮窗字太小"准备的：不用退出来改配置，点一下就放大一档。
BUTTONS = (
    ("scan", "识别", 54, "primary"),
    ("auto", "自动", 44, "toggle"),
    ("tags", "卡上", 44, "toggle"),
    ("hide", "收起", 44, "normal"),
    ("smaller", "A-", 34, "normal"),
    ("bigger", "A+", 34, "normal"),
    ("calibrate", "截图", 44, "normal"),
    # 战报：局末自动弹，但错过了（或想再看）就点这里。比翻日志现实。
    ("report", "战报", 44, "normal"),
    ("setup", "设置", 44, "normal"),
    # 原来这里只有一个 26px 宽的「×」，灰字藏在最右边，玩家根本认不出那是退出，
    # 只能去任务管理器结束进程。改成常显的红字「退出」，点两下才真的退。
    ("quit", "退出", 44, "close"),
)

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
user32.SetCursor.restype = wintypes.HANDLE
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.BeginPaint.restype = wintypes.HDC
user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
user32.DrawTextW.restype = ctypes.c_int
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.SetCapture.restype = wintypes.HWND
user32.SetCapture.argtypes = [wintypes.HWND]
user32.ReleaseCapture.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.FillRgn.argtypes = [wintypes.HDC, wintypes.HRGN, wintypes.HBRUSH]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
gdi32.Ellipse.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.GetStockObject.restype = wintypes.HGDIOBJ
gdi32.GetStockObject.argtypes = [ctypes.c_int]
gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


def _xy(lparam: int) -> tuple[int, int]:
    """从 lparam 拆鼠标坐标；鼠标拖到屏幕外时会变成负数，得按有符号读。"""
    return ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value


class ControlPanel:
    """一条常驻控制条。start() 之后窗口就在自己线程里跑消息循环了。"""

    def __init__(self, cfg, on_action=None, on_move=None) -> None:
        self.cfg = cfg
        self.on_action = on_action or (lambda action: None)
        self.on_move = on_move or (lambda x, y: None)
        self.scale = 1.0
        self._hwnd = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

        self._busy = False
        self._auto = bool(getattr(cfg, "auto_scan", True))
        # 每个 toggle 按钮各自的开关状态，别再共用一个 _auto：
        # 加了第二个开关（卡上提示）之后共用就会出现"开一个另一个也亮"
        self._toggles = {
            "auto": self._auto,
            "tags": bool(getattr(cfg, "tags_on", True)),
        }
        self._hover: str | None = None
        self._pressed: str | None = None
        self._drag: tuple[int, int] | None = None     # 抓鼠标时，光标相对窗口左上角的偏移
        self._tracking = False
        self._quit_armed = 0.0
        self._rects: list[tuple] = []
        self._brushes: dict[int, int] = {}
        self._fonts: dict[int, int] = {}

    # ---------- 对外 ----------
    @property
    def hwnd(self):
        return self._hwnd

    def start(self) -> "ControlPanel":
        self._thread.start()
        self._ready.wait(2.0)
        return self

    def set_busy(self, flag: bool) -> None:
        """识别时把主按钮改成"识别中"，让人知道点了有反应。"""
        flag = bool(flag)
        if flag == self._busy:
            return
        self._busy = flag
        self._redraw()

    def set_auto(self, flag: bool) -> None:
        self.set_toggle("auto", flag)

    def set_toggle(self, action: str, flag: bool) -> None:
        flag = bool(flag)
        if self._toggles.get(action) == flag:
            return
        self._toggles[action] = flag
        if action == "auto":
            self._auto = flag
        self._redraw()

    def show(self) -> None:
        if self._hwnd:
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)

    def hide(self) -> None:
        if self._hwnd:
            user32.ShowWindow(self._hwnd, SW_HIDE)

    def close(self) -> None:
        # 窗口属于面板自己的线程，跨线程 DestroyWindow 是无效的（会静默失败），
        # 只能发消息让它自己销毁。
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    # ---------- 尺寸 ----------
    def _s(self, v: float) -> int:
        return int(round(v * self.scale))

    def _measure(self) -> tuple[int, int]:
        s = self._s
        w = s(PAD) + s(TITLE_W) + s(GAP)
        for _, _, bw, _ in BUTTONS:
            w += s(bw) + s(GAP)
        return w - s(GAP) + s(PAD), s(BAR_H)

    def _layout(self, w: int, h: int) -> list[tuple]:
        s = self._s
        x = s(PAD) + s(TITLE_W) + s(GAP)
        y0, y1 = s(PAD), h - s(PAD)
        rects = []
        for action, label, bw, kind in BUTTONS:
            rects.append((action, label, kind, x, y0, x + s(bw), y1))
            x += s(bw) + s(GAP)
        return rects

    # ---------- GDI 小工具 ----------
    def _brush(self, col: int):
        hbr = self._brushes.get(col)
        if hbr is None:
            hbr = gdi32.CreateSolidBrush(col)
            self._brushes[col] = hbr
        return hbr

    def _font(self, px: int, weight: int = 400):
        key = (px, weight)
        hf = self._fonts.get(key)
        if hf is None:
            hf = gdi32.CreateFontW(-px, 0, 0, 0, weight, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei UI")
            self._fonts[key] = hf
        return hf

    def _round(self, hdc, box, col: int, radius: int) -> None:
        rgn = gdi32.CreateRoundRectRgn(box[0], box[1], box[2] + 1, box[3] + 1, radius, radius)
        if rgn:
            gdi32.FillRgn(hdc, rgn, self._brush(col))
            gdi32.DeleteObject(rgn)

    def _text(self, hdc, text: str, box, col: int, px: int, weight: int = 400) -> None:
        gdi32.SelectObject(hdc, self._font(px, weight))
        gdi32.SetBkMode(hdc, TRANSPARENT_BK)
        gdi32.SetTextColor(hdc, col)
        rc = wintypes.RECT(*box)
        user32.DrawTextW(hdc, text, -1, ctypes.byref(rc), DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)

    # ---------- 绘制 ----------
    def _redraw(self) -> None:
        if self._hwnd:
            user32.InvalidateRect(self._hwnd, None, False)

    def _draw(self, hdc, w: int, h: int) -> None:
        s = self._s
        self._round(hdc, (0, 0, w, h), BORDER, s(11))
        self._round(hdc, (s(1), s(1), w - s(1), h - s(1)), BG, s(10))

        # 标题区：一个状态点 + "海克斯"。整块都是拖动区。
        # 退出确认时这里换成一个红字提示——但那时不画点，得把整块宽度让给字，
        # 不然"确认退出?"五个字会被右边第一个按钮挤掉最后一位。
        armed = bool(self._quit_armed)
        cy = h // 2
        if armed:
            title_box = (s(PAD), 0, s(PAD) + s(TITLE_W), h)
            self._text(hdc, "再点一次", title_box, RED, s(10), 600)
        else:
            dot = GOLD if self._busy else ACCENT
            r = s(3)
            cx = s(PAD) + s(9)
            gdi32.SelectObject(hdc, self._brush(dot))
            gdi32.SelectObject(hdc, gdi32.GetStockObject(NULL_PEN))
            gdi32.Ellipse(hdc, cx - r, cy - r, cx + r + 1, cy + r + 1)
            title_box = (s(PAD) + s(16), 0, s(PAD) + s(TITLE_W), h)
            self._text(hdc, "海克斯", title_box, TEXT_DIM, s(11))

        for action, label, kind, x0, y0, x1, y1 in self._rects:
            hot = self._hover == action and not self._drag
            down = self._pressed == action
            if kind == "primary":
                bgc = PRIMARY_DOWN if down else (PRIMARY_HOT if hot else PRIMARY)
                fg = ACCENT
            elif kind == "toggle":
                # 常亮 = 这个开关开着。不用开关样式，颜色一眼就够
                if self._toggles.get(action):
                    bgc = PRIMARY_DOWN if down else (PRIMARY_HOT if hot else PRIMARY)
                    fg = ACCENT
                else:
                    bgc = BTN_DOWN if down else (BTN_HOT if hot else BTN)
                    fg = TEXT_DIM
            elif kind == "close":
                # 常态就是红字 + 暗红底：它是常驻窗口唯一能退出的地方，
                # 不能只在鼠标悬停时才变得像个关闭键。
                bgc = CLOSE_HOT if (hot or armed) else CLOSE_IDLE
                fg = color(255, 150, 140) if (hot or armed) else RED
            else:
                bgc = BTN_DOWN if down else (BTN_HOT if hot else BTN)
                fg = TEXT
            self._round(hdc, (x0, y0, x1, y1), bgc, s(7))
            text = "识别中" if (action == "scan" and self._busy) else label
            if action == "quit" and armed:
                # 第一下点完就地变成"确认?"，眼睛不用从右边跑回左边标题区找提示
                text = "确认?"
            # 退出是两个字，字号跟其他按钮一致就塞不进 44 宽的格子
            px = s(11) if kind == "close" else s(12)
            self._text(hdc, text, (x0, y0, x1, y1), fg, px, 600 if kind in ("primary", "close") else 400)

    def _paint(self, hwnd) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            self._draw(hdc, rc.right, rc.bottom)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    # ---------- 命中 ----------
    def _hit(self, x: int, y: int) -> str | None:
        for action, _, _, x0, y0, x1, y1 in self._rects:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return action
        return "drag"

    def _fire(self, action: str) -> None:
        if action == "quit":
            # 面板常驻又没任务栏图标，误点一下直接退出会很难受：两下才算数
            if not self._quit_armed:
                self._quit_armed = time.time()
                user32.SetTimer(self._hwnd, 2, 2600, None)
                self._redraw()
                return
            self._quit_armed = 0.0
        try:
            self.on_action(action)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 消息 ----------
    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_PAINT:
            self._paint(hwnd)
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE        # 点面板不许把游戏切到后台
        if msg == WM_LBUTTONDOWN:
            x, y = _xy(lparam)
            hit = self._hit(x, y)
            if hit == "drag":
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                rc = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rc))
                self._drag = (pt.x - rc.left, pt.y - rc.top)
                user32.SetCapture(hwnd)
            else:
                self._pressed = hit
            self._redraw()
            return 0
        if msg == WM_MOUSEMOVE:
            if self._drag:
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetWindowPos(hwnd, HWND_TOPMOST, pt.x - self._drag[0], pt.y - self._drag[1],
                                    0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
                return 0
            x, y = _xy(lparam)
            hit = self._hit(x, y)
            if hit != self._hover:
                self._hover = hit
                self._redraw()
            if not self._tracking:
                tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                user32.TrackMouseEvent(ctypes.byref(tme))
                self._tracking = True
            return 0
        if msg == WM_MOUSELEAVE:
            self._tracking = False
            self._hover = None
            self._redraw()
            return 0
        if msg == WM_LBUTTONUP:
            # 先把状态取出来再 ReleaseCapture：释放捕获会同步发 WM_CAPTURECHANGED，
            # 那个分支会把 _drag 清掉，晚一步读就永远是 None，拖动位置也就存不下来。
            drag = self._drag
            self._drag = None
            user32.ReleaseCapture()
            if drag is not None:
                rc = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rc))
                x = max(0, min(rc.left, user32.GetSystemMetrics(0) - (rc.right - rc.left)))
                y = max(0, min(rc.top, user32.GetSystemMetrics(1) - (rc.bottom - rc.top)))
                if (x, y) != (rc.left, rc.top):
                    user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
                try:
                    self.on_move(x, y)
                except Exception:  # noqa: BLE001
                    pass
                self._redraw()
                return 0
            x, y = _xy(lparam)
            hit = self._hit(x, y)
            action = self._pressed
            self._pressed = None
            self._redraw()
            if action and action == hit:
                self._fire(action)
            return 0
        if msg == WM_CAPTURECHANGED:
            self._drag = None
            self._pressed = None
            self._redraw()
            return 0
        if msg == WM_SETCURSOR:
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            hit = self._hit(pt.x - rc.left, pt.y - rc.top)
            cid = IDC_HAND if hit != "drag" else IDC_SIZEALL
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(cid)))
            return 1
        if msg == WM_TIMER and int(wparam) == 2:
            user32.KillTimer(hwnd, 2)
            self._quit_armed = 0.0
            self._redraw()
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ---------- 线程 ----------
    def _run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)

        hdc = user32.GetDC(None)
        dpi = gdi32.GetDeviceCaps(hdc, LOGPIXELSX) or 96
        user32.ReleaseDC(None, hdc)
        self.scale = dpi / 96.0

        w, h = self._measure()
        class_name = f"ARAMMayhemBar{id(self)}"
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.hbrBackground = None
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        # 位置：存过就用存的，没存过就贴顶部居中（浮窗在 8% 高度，不会打架）
        px, py = int(getattr(self.cfg, "panel_x", -1)), int(getattr(self.cfg, "panel_y", -1))
        if px < 0 or py < 0:
            px = max(0, (user32.GetSystemMetrics(0) - w) // 2)
            py = self._s(6)
        px = max(0, min(px, user32.GetSystemMetrics(0) - w))
        py = max(0, min(py, user32.GetSystemMetrics(1) - h))

        self._hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED,
            class_name, "aram-helper-bar", WS_POPUP,
            px, py, w, h, None, None, hinst, None,
        )
        if not self._hwnd:
            self._ready.set()
            return

        self._rects = self._layout(w, h)
        user32.SetLayeredWindowAttributes(self._hwnd, 0, ALPHA, LWA_ALPHA)
        try:
            user32.SetWindowDisplayAffinity(self._hwnd, WDA_EXCLUDEFROMCAPTURE)
        except Exception:  # noqa: BLE001
            pass
        user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
