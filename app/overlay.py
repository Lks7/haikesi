"""纯 Win32 分层浮窗，不依赖 tkinter（很多 Python 发行版根本没带）。

为什么不用 Tk：
  * 目标机器的 venv 里就没有 tkinter
  * Tk 做不了逐像素透明、点击穿透和"不抢焦点"三件事同时成立
  * 这里只需要"画几行字 + 贴几个图标"，Win32 + GDI+ 已经够了

窗口风格：WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOPMOST
  -> 半透明、鼠标穿透、不抢游戏焦点、永远在最上层
再叠加 WDA_EXCLUDEFROMCAPTURE：自己看得见，截图/录屏拍不到。

图标走 GDI+（GdipCreateBitmapFromFile），因为它能直接把 PNG 画到 HDC 上，
而 GDI 的 LoadImage 读不了 PNG。贴图失败会被 try/except 吞掉退化成纯文字，
不会让整块浮窗挂掉。
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from pathlib import Path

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


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", ctypes.c_int),
        ("SuppressExternalCodecs", ctypes.c_int),
    ]


WM_PAINT = 0x000F
WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_SETCURSOR = 0x0020
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEMOVE = 0x0200
WM_APP = 0x8000
WM_REFRESH = WM_APP + 1
WM_HIDE = WM_APP + 2
WM_RESCALE = WM_APP + 3

IDC_ARROW = 32512
IDC_SIZEALL = 32646
MK_LBUTTON = 0x0001

SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002

DT_LEFT = 0x0000
DT_SINGLELINE = 0x0020
DT_NOPREFIX = 0x0800
DT_CALCRECT = 0x0400
DT_WORDBREAK = 0x0010

BG_COLOR = 0x00100E0E   # COLORREF 是 BGR
# 下面这几个都是 1080p 下的设计值，实际用的时候一律乘 self.scale
PAD_X, PAD_Y, LINE_GAP = 14, 12, 5
ICON = 26               # 装备/强化图标边长
ICON_GAP = 8            # 图标与文字的间距
WRAP = 520              # 单行折行的最大宽度（1080p 基准）

# 字号的设计基准分辨率。取 960 而不是 1080 是有意的：按 1080 算，
# 4K 上的自动倍数刚好等于"1080p 的 1.0×"——而玩家抱怨的正是 1.0× 太小，
# 等于把老问题原样搬到高分辨率上。960 让 1080p 出 1.13×、1440p 1.5×、4K 2.25×。
BASE_H = 960
SCALE_MIN, SCALE_MAX = 1.0, 2.6


def auto_scale() -> float:
    """按屏幕高度推算字号倍数：1080p ≈ 1.13，1440p = 1.5，4K = 2.25。

    为什么要这么做：游戏画的是物理像素，1080p 上看着正好的 16px 搬到 4K 上
    只占四分之一的视觉大小，不放大就是"有字但看不清"。上限夹在 2.6，
    免得带鱼屏把浮窗撑成半屏。
    """
    try:
        h = int(user32.GetSystemMetrics(1)) or BASE_H
    except Exception:  # noqa: BLE001
        h = BASE_H
    return max(SCALE_MIN, min(SCALE_MAX, h / float(BASE_H)))


user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH

# 句柄在 64 位下是指针宽度，不声明 argtypes 会被截成 int 而报 OverflowError
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.BeginPaint.restype = wintypes.HDC
user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.DrawTextW.argtypes = [
    wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
    ctypes.POINTER(wintypes.RECT), wintypes.UINT,
]
user32.DrawTextW.restype = ctypes.c_int
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.PostQuitMessage.argtypes = [ctypes.c_int]

gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
]
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wintypes.BOOL
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.SetCursor.restype = wintypes.HANDLE
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.PostMessageW.restype = wintypes.BOOL


class _GdiPlus:
    """只封装"把 PNG 贴到 HDC 上"这一件事。任何一步失败都静默降级为不贴图。"""

    def __init__(self) -> None:
        self.ok = False
        self._lib = None
        self._token = ctypes.c_void_p()
        self._cache: dict[str, ctypes.c_void_p] = {}
        self._lock = threading.Lock()
        try:
            lib = ctypes.WinDLL("gdiplus")
            lib.GdiplusStartup.argtypes = [
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(GdiplusStartupInput),
                ctypes.c_void_p,
            ]
            lib.GdipCreateBitmapFromFile.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
            lib.GdipCreateFromHDC.argtypes = [wintypes.HDC, ctypes.POINTER(ctypes.c_void_p)]
            lib.GdipDrawImageRectI.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            lib.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
            lib.GdipDisposeImage.argtypes = [ctypes.c_void_p]
            buf = GdiplusStartupInput(1, None, 0, 0)
            if lib.GdiplusStartup(ctypes.byref(self._token), ctypes.byref(buf), None) != 0:
                return
            self._lib = lib
            self.ok = True
        except Exception:  # noqa: BLE001
            self.ok = False

    def _image(self, path: Path):
        key = str(path)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        bmp = ctypes.c_void_p()
        try:
            if self._lib.GdipCreateBitmapFromFile(str(path), ctypes.byref(bmp)) != 0:
                return None
        except Exception:  # noqa: BLE001
            return None
        with self._lock:
            self._cache[key] = bmp
        return bmp

    def draw(self, hdc, path: Path, x: int, y: int, size: int) -> bool:
        if not self.ok:
            return False
        img = self._image(path)
        if not img:
            return False
        g = ctypes.c_void_p()
        try:
            if self._lib.GdipCreateFromHDC(hdc, ctypes.byref(g)) != 0:
                return False
            self._lib.GdipDrawImageRectI(g, img, x, y, size, size)
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            if g:
                self._lib.GdipDeleteGraphics(g)


def _norm(lines) -> list[dict]:
    """兼容老写法 (文本, 颜色, 字号)，同时支持带图标的 dict。"""
    out = []
    for ln in lines:
        if isinstance(ln, dict):
            out.append(
                {
                    "text": ln.get("text", ""),
                    "color": ln.get("color", 0xE8E8EC),
                    "size": ln.get("size", 14),
                    "icon": Path(ln["icon"]) if ln.get("icon") else None,
                }
            )
        else:
            text, color, size = ln
            out.append({"text": text, "color": color, "size": size, "icon": None})
    return out


class Overlay:
    def __init__(
        self, font_name: str = "Microsoft YaHei UI", scale: float | None = None
    ) -> None:
        self.font_name = font_name
        # scale=None 走自动（按屏幕高度），命令行/演示里可以显式给一个值
        self.scale = max(0.8, min(3.2, float(scale) if scale else auto_scale()))
        self.alpha = 240          # 不透明度，可在 start 之前改
        self.pin = False          # True = 鼠标穿透（不可拖动）；默认可拖
        self.pos: tuple[int, int] | None = None   # 用户拖到的位置；None = 顶部居中
        self.on_move = None       # 拖完回调 (x, y)，用来写进 config
        self._lines: list[dict] = []
        self._lock = threading.Lock()
        self._hwnd = None
        self._gp = _GdiPlus()
        self._hide_at = 0.0
        self._drag: tuple[int, int] | None = None
        self._ready = threading.Event()
        self._fonts: dict[tuple[int, int], int] = {}
        self._font_lock = threading.Lock()
        self._pending_scale: float | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    # ---------- 对外 ----------
    def start(self) -> "Overlay":
        self._thread.start()
        self._ready.wait(2.0)
        return self

    @property
    def hwnd(self):
        return self._hwnd

    @property
    def visible(self) -> bool:
        """AI 结果到货时用它判断要不要刷新——用户已经收起了就别再弹出来。"""
        return bool(self._hwnd and user32.IsWindowVisible(self._hwnd))

    @property
    def icons_ok(self) -> bool:
        return self._gp.ok

    def show(self, lines, seconds: float = 25.0) -> bool:
        if not self._hwnd:
            return False
        with self._lock:
            self._lines = _norm(lines)
            self._hide_at = time.time() + seconds
        self._place()
        user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(
            self._hwnd, HWND_TOPMOST, 0, 0, 0, 0,
            SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOMOVE,
        )
        user32.InvalidateRect(self._hwnd, None, True)
        return True

    def hide(self) -> None:
        if self._hwnd:
            user32.ShowWindow(self._hwnd, 0)

    # ---------- 内部 ----------
    def _s(self, v: float) -> int:
        """设计值 -> 实际像素。所有边距、图标、字号都过这一层。"""
        return int(round(v * self.scale))

    def _px(self, size: int) -> int:
        """单个 line 的 size 是 1080p 基准字号，这里换算成实际像素。
        下限 11 是为了 4K 上很小的 footnote 也不至于缩成一条线。"""
        return max(11, self._s(size))

    def _font(self, size: int, weight: int = 400):
        """按像素字号缓存 HFONT。标题用 600 加粗，比单纯放大更容易读。"""
        px = max(9, int(size))
        key = (px, weight)
        hf = self._fonts.get(key)
        if hf is not None:
            return hf
        with self._font_lock:
            hf = self._fonts.get(key)
            if hf is None:
                hf = gdi32.CreateFontW(
                    -px, 0, 0, 0, weight, 0, 0, 0, 134, 0, 0, 0, 0, self.font_name
                )
                self._fonts[key] = hf
        return hf

    def _line_font(self, line: dict):
        px = self._px(line["size"])
        # 15 号以上（标题、推荐主行）加一档字重，扫一眼就能分出主次
        return self._font(px, 600 if px >= self._s(15) else 400)

    def set_scale(self, value: float) -> float:
        """改字号倍数。可以在任意线程调，返回夹紧后的值。

        为什么要投消息而不是直接改：换倍数要销毁旧 HFONT 重建，
        如果绘制线程此刻正把那批字体选进 DC，删掉就是画到野指针上。
        把"销毁 + 重建 + 重排"整段交给窗口线程最稳。
        """
        value = max(0.8, min(3.2, float(value)))
        self._pending_scale = value
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_RESCALE, 0, 0)
        else:
            self.scale = value
        return value

    def _apply_scale(self) -> None:
        """只在窗口线程里跑：换字体、重新量尺寸、重画。"""
        value = self._pending_scale
        self._pending_scale = None
        if value is None:
            return
        self.scale = value
        with self._font_lock:
            old = list(self._fonts.values())
            self._fonts.clear()
        for hf in old:
            try:
                gdi32.DeleteObject(hf)
            except Exception:  # noqa: BLE001
                pass
        if self._hwnd and self.visible:
            self._place()
            user32.InvalidateRect(self._hwnd, None, True)

    def _text_x(self, line: dict) -> int:
        return self._s(PAD_X) + (self._s(ICON) + self._s(ICON_GAP) if line["icon"] else 0)

    def _measure(self, hdc) -> tuple[int, int]:
        with self._lock:
            lines = list(self._lines)
        width = 0
        height = self._s(PAD_Y) * 2
        for line in lines:
            gdi32.SelectObject(hdc, self._line_font(line))
            tx = self._text_x(line)
            rc = wintypes.RECT(tx, 0, tx + self._s(WRAP), 0)
            user32.DrawTextW(hdc, line["text"], -1, ctypes.byref(rc), DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
            text_w = rc.right - rc.left
            if line["icon"]:
                text_w += self._s(ICON) + self._s(ICON_GAP)   # 图标占的宽度也要算进去，否则文字会被挤到换行
            width = max(width, text_w)
            height += max(rc.bottom - rc.top, self._s(ICON) if line["icon"] else 0) + self._s(LINE_GAP)
        return width + self._s(PAD_X) * 2, height + self._s(PAD_Y)

    def _place(self) -> None:
        """定位 + 定尺寸。用户拖过就守住他的位置，没拖过才居中。"""
        if not self._hwnd:
            return
        hdc = user32.GetDC(self._hwnd)
        try:
            w, h = self._measure(hdc)
        finally:
            user32.ReleaseDC(self._hwnd, hdc)
        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)
        if self.pos is None:
            x = max(0, (screen_w - w) // 2)
            y = int(screen_h * 0.08)
        else:
            # 内容变长/变短都可能把窗口顶出屏幕外，夹一下
            x = max(0, min(self.pos[0], max(0, screen_w - w)))
            y = max(0, min(self.pos[1], max(0, screen_h - h)))
        user32.SetWindowPos(self._hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE)

    def _paint(self, hwnd) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            rc = wintypes.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(rc))
            self._draw(hdc, rc.right, rc.bottom)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))

    def _draw(self, hdc, width: int, height: int) -> None:
        """把当前内容画到任意 HDC。离屏渲染与屏幕上绘制走同一段代码。"""
        rc = wintypes.RECT(0, 0, width, height)
        user32.FillRect(hdc, ctypes.byref(rc), self._brush)
        with self._lock:
            lines = list(self._lines)

        # 先贴图（GDI+ 与 GDI 混用时，先画完图形再设文字状态更稳）
        y = self._s(PAD_Y)
        rows: list[tuple[int, dict]] = []
        for line in lines:
            gdi32.SelectObject(hdc, self._line_font(line))
            box = wintypes.RECT(self._text_x(line), y, width - self._s(PAD_X), 0)
            user32.DrawTextW(hdc, line["text"], -1, ctypes.byref(box), DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
            text_h = box.bottom - box.top
            icon = self._s(ICON)
            if line["icon"]:
                self._gp.draw(hdc, line["icon"], self._s(PAD_X), y + max(0, (text_h - icon) // 2), icon)
            rows.append((y, line))
            y = y + max(text_h, icon if line["icon"] else 0) + self._s(LINE_GAP)

        # 再写字
        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        for y, line in rows:
            gdi32.SelectObject(hdc, self._line_font(line))
            gdi32.SetTextColor(hdc, line["color"])
            box = wintypes.RECT(self._text_x(line), y, width - self._s(PAD_X), height)
            user32.DrawTextW(hdc, line["text"], -1, ctypes.byref(box), DT_LEFT | DT_WORDBREAK | DT_NOPREFIX)

    def render_png(self, path: Path, extra_width: int = 0) -> tuple[int, int] | None:
        """离屏渲染成 PNG，用于不进游戏就看效果。返回 (宽, 高)。"""
        from .capture import BITMAPINFO, BITMAPINFOHEADER, save_bgra_png

        # 位图相关调用在这里才声明签名：句柄在 64 位下是指针宽度，
        # 不声明 argtypes 会被 ctypes 当成 c_int 传，直接 OverflowError。
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        gdi32.GetDIBits.argtypes = [
            wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
            ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
        ]
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        user32.GetDC.restype = wintypes.HDC
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]

        if not self._hwnd:
            return None
        hdc_win = user32.GetDC(self._hwnd)
        try:
            w, h = self._measure(hdc_win)
        finally:
            user32.ReleaseDC(self._hwnd, hdc_win)
        w += extra_width
        hdc_screen = user32.GetDC(None)
        dc = gdi32.CreateCompatibleDC(hdc_screen)
        bmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        old = gdi32.SelectObject(dc, bmp)
        try:
            self._draw(dc, w, h)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0
            buf = ctypes.create_string_buffer(w * h * 4)
            if gdi32.GetDIBits(dc, bmp, 0, h, buf, ctypes.byref(bmi), 0) == 0:
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            save_bgra_png(str(path), buf.raw, w, h)
            return w, h
        finally:
            gdi32.SelectObject(dc, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(dc)
            user32.ReleaseDC(None, hdc_screen)

    def _cursor(self) -> tuple[int, int]:
        """当前光标屏幕坐标。单列出来是为了测试时能注入固定值——
        这台机器上光标会被输入重定向，直接读会导致拖动断言假失败。"""
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_PAINT:
            self._paint(hwnd)
            return 0
        # 拖动：分层窗口只要不带 WS_EX_TRANSPARENT 就能收到鼠标消息，
        # 按住左键挪动整块浮窗，松手写回位置。
        if msg == WM_LBUTTONDOWN and not self.pin:
            cx, cy = self._cursor()
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            self._drag = (cx - rc.left, cy - rc.top)
            user32.SetCapture(hwnd)
            return 0
        if msg == WM_MOUSEMOVE and self._drag:
            cx, cy = self._cursor()
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, cx - self._drag[0], cy - self._drag[1],
                0, 0, SWP_NOSIZE | SWP_NOACTIVATE,
            )
            return 0
        if msg == WM_LBUTTONUP and self._drag:
            self._drag = None
            user32.ReleaseCapture()
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            self.pos = (rc.left, rc.top)
            if self.on_move:
                try:
                    self.on_move(rc.left, rc.top)
                except Exception:  # noqa: BLE001
                    pass
            return 0
        if msg == WM_SETCURSOR:
            cid = IDC_SIZEALL if (self._drag or not self.pin) else IDC_ARROW
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(cid)))
            return 1
        if msg == WM_TIMER:
            if self._hide_at and time.time() > self._hide_at:
                user32.ShowWindow(hwnd, 0)
                self._hide_at = 0.0
            return 0
        if msg == WM_HIDE:
            user32.ShowWindow(hwnd, 0)
            return 0
        if msg == WM_RESCALE:
            self._apply_scale()
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"ARAMMayhemOverlay{id(self)}"
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hbrBackground = None
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        ex = 0x00080000 | 0x08000000 | 0x00000008  # LAYERED|NOACTIVATE|TOPMOST
        if self.pin:
            ex |= 0x00000020                       # +TRANSPARENT：鼠标穿透，收不到点击
        self._hwnd = user32.CreateWindowExW(
            ex, class_name, "aram-helper", 0x80000000,  # WS_POPUP
            100, 72, 320, 120, None, None, hinst, None,
        )
        if not self._hwnd:
            self._ready.set()
            return

        user32.SetLayeredWindowAttributes(self._hwnd, 0, max(60, min(255, int(self.alpha))), 0x00000002)  # LWA_ALPHA
        try:
            user32.SetWindowDisplayAffinity(self._hwnd, 0x00000011)  # 截图排除
        except Exception:  # noqa: BLE001
            pass

        self._brush = gdi32.CreateSolidBrush(BG_COLOR)
        user32.SetTimer(self._hwnd, 1, 400, None)
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def color(r: int, g: int, b: int) -> int:
    return r | (g << 8) | (b << 16)


GOLD = color(255, 215, 110)
TEAL = color(159, 225, 203)
WHITE = color(232, 232, 236)
GREY = color(160, 160, 170)
DIM = color(120, 120, 132)
RED = color(240, 130, 120)
BLUE = color(138, 195, 255)   # AI 解释行：和金色标题、青色高分区分开
