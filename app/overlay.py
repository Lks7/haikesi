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
import math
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


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


# UpdateLayeredWindow 用的常量
AC_SRC_OVER, AC_SRC_ALPHA, ULW_ALPHA = 0, 1, 2
DIB_RGB_COLORS = 0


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
WM_GLOW = WM_APP + 4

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
# 不声明 argtypes 的话，HBRUSH 这种指针宽度句柄会被当成 c_int 传，直接 OverflowError。
# 这个坑在画顶色条（每次重画都 CreateSolidBrush/DeleteObject）时才暴露出来。
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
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
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
user32.SendMessageW.restype = LRESULT
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL

# 逐像素 alpha 提交（外发光要靠它）：SetLayeredWindowAttributes 只能整窗一个透明度，
# 那样画出来的"光晕"会是一圈不透明的实心方块，反而更难看。
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
    ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
    wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.DeleteDC.argtypes = [wintypes.HDC]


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
                    "bold": bool(ln.get("bold")),
                }
            )
        else:
            text, color, size = ln
            out.append({"text": text, "color": color, "size": size, "icon": None, "bold": False})
    return out


class Overlay:
    def __init__(
        self, font_name: str = "Microsoft YaHei UI", scale: float | None = None
    ) -> None:
        self.font_name = font_name
        # scale=None 走自动（按屏幕高度），命令行/演示里可以显式给一个值
        self.scale = max(0.8, min(3.2, float(scale) if scale else auto_scale()))
        self.alpha = 255          # 内容区不透明度。255 = 实心，低于 240 会透出游戏画面
        self.pin = False          # True = 鼠标穿透（不可拖动）；默认可拖
        self.pos: tuple[int, int] | None = None   # 用户拖到的位置；None = 顶部居中
        # 由 show_at 记录的"贴附点"：(中心x, y, 是否按底边)。改字号后内容高度会变，
        # 只靠 pos（内容左上角）会往下长、压到卡身上；有锚点就在 _apply_scale 里
        # 按新高度重新贴回同一条底边。
        self._anchor: tuple[int, int, bool] | None = None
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
        # 贴卡上方那三块必须一样宽，否则参差不齐；定了盒宽就按盒宽折行。
        self._box_w: int | None = None
        # 顶部的色条颜色（None = 不画）。贴卡提示用它标四档结论。
        self.accent: int | None = None
        # 外发光：只有"选了无敌"那张会开。开了之后窗口四边各留 glow 边距，
        # 光晕画在边距里、向外渐隐，所以必须走逐像素 alpha（见 _paint_layered）。
        self.glow = False
        self.glow_rgb = (255, 206, 96)
        self._surf = None          # (尺寸, memdc, dib, bits, 旧位图)
        self._frames: list[bytes] = []   # 呼吸用的若干帧，切换只做 memmove
        self._phase = 0
        self._layered_ok = True
        self._breathing = False   # 呼吸定时器是否已开，避免重复 SetTimer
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
        self._anchor = None       # 大浮窗自己管位置，不该被贴卡锚点牵着走
        self._place()
        self._show_now()
        return True

    def show_at(
        self, lines, x: int, y: int, seconds: float = 25.0, anchor_bottom: bool = False
    ) -> bool:
        """按屏幕坐标显示：x 是左边缘；y 默认是上边缘，anchor_bottom=True 时当下边缘。

        为什么需要"底边对齐"：三块提示的字数不一样高，如果都按上边缘对齐，
        底下那排参差不齐地飘在卡上方；按底边贴住卡顶，看上去是齐的一条线。
        """
        if not self._hwnd:
            return False
        with self._lock:
            self._lines = _norm(lines)
            self._hide_at = time.time() + seconds
        w, h = self.measure()
        left = int(x)
        # 记下贴附点：改字号后 _apply_scale 会按新的内容高度重新落位，
        # 否则 pos（内容左上角）不动，内容变高就一路往下压到卡上。
        self._anchor = (left + w // 2, int(y), bool(anchor_bottom))
        self.pos = (left, int(y - h if anchor_bottom else y))
        self._place()
        self._show_now()
        return True

    def _show_now(self) -> None:
        # 先画再显示：分层窗口内容没提交前是"无 layer"状态，
        # 反过来做会闪一下空窗，贴在卡上方那三块尤其明显。
        self._refresh()
        user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(
            self._hwnd, HWND_TOPMOST, 0, 0, 0, 0,
            SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOMOVE,
        )

    def _refresh(self) -> None:
        """同步让窗口线程重画。Send 而不是 Post：要显示的内容必须已经画好。"""
        if self._hwnd:
            user32.SendMessageW(self._hwnd, WM_REFRESH, 0, 0)

    def set_box_width(self, px: int | None) -> None:
        """固定盒子宽度。None = 按文字自适应（原来的行为）。"""
        self._box_w = int(px) if px else None

    def set_glow(self, flag: bool) -> None:
        """开/关外发光。会改变窗口尺寸，所以要在 show 之前调。"""
        flag = bool(flag)
        if flag == self.glow:
            return
        self.glow = flag
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_GLOW, 0, 0)

    def measure(self) -> tuple[int, int]:
        """量一下当前内容要占多大。不显示，纯测量（贴卡定位要先知道自己的高）。"""
        hdc = user32.GetDC(self._hwnd)
        try:
            return self._measure(hdc)
        finally:
            user32.ReleaseDC(self._hwnd, hdc)

    def measure_lines(self, lines, box_w: int | None = None) -> tuple[int, int]:
        """量"如果要显示这些行"需要多大，量完恢复原内容。

        贴卡的三块要按底边贴在卡顶上方，就必须在显示前先知道各自的高度。
        """
        with self._lock:
            keep_lines, keep_w = self._lines, self._box_w
            self._lines = _norm(lines)
            self._box_w = int(box_w) if box_w else keep_w
        try:
            return self.measure()
        finally:
            with self._lock:
                self._lines, self._box_w = keep_lines, keep_w

    def px(self, design_value: float) -> int:
        """设计值（1080p 基准）→ 实际像素。给外层算间距用。"""
        return self._s(design_value)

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
        # 15 号以上（标题、推荐主行）加一档字重，扫一眼就能分出主次；
        # 标了 bold 的（分数）再上一档，大字号下才不显得虚。
        if line.get("bold"):
            return self._font(px, 700)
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
        if self._hwnd:
            # 先按锚点把位置换算到新尺寸，再让 _place 夹进屏幕。
            # 只改 y 是不够的：盒宽固定时宽度基本不变，但字大了内边距也跟着变。
            if self._anchor:
                cx, ay, bottom = self._anchor
                cw, ch = self._measure_win()
                self.pos = (int(cx - cw / 2), int(ay - ch) if bottom else int(ay))
            self._place()
            if self.visible:
                self._render()

    def _text_x(self, line: dict) -> int:
        return self._s(PAD_X) + (self._s(ICON) + self._s(ICON_GAP) if line["icon"] else 0)

    def _wrap(self) -> int:
        """折行宽度。定了盒宽就按"盒宽 - 左右内边距"折，否则用默认值。"""
        if self._box_w:
            return max(self._s(70), self._box_w - self._s(PAD_X) * 2)
        return self._s(WRAP)

    def _measure(self, hdc) -> tuple[int, int]:
        with self._lock:
            lines = list(self._lines)
        width = 0
        height = self._s(PAD_Y) * 2
        for line in lines:
            gdi32.SelectObject(hdc, self._line_font(line))
            tx = self._text_x(line)
            rc = wintypes.RECT(tx, 0, tx + self._wrap(), 0)
            user32.DrawTextW(hdc, line["text"], -1, ctypes.byref(rc), DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
            text_w = rc.right - rc.left
            if line["icon"]:
                text_w += self._s(ICON) + self._s(ICON_GAP)   # 图标占的宽度也要算进去，否则文字会被挤到换行
            width = max(width, text_w)
            height += max(rc.bottom - rc.top, self._s(ICON) if line["icon"] else 0) + self._s(LINE_GAP)
        # 定了盒宽就无视内容宽度：三块贴卡的提示得一样宽才好看
        return (self._box_w or width + self._s(PAD_X) * 2), height + self._s(PAD_Y)

    def _place(self) -> None:
        """定位 + 定尺寸。

        self.pos 记的是**内容**左上角，不是窗口左上角：开着光晕时窗口比内容大一圈，
        如果按窗口坐标存，换个档位（无敌 <-> 其他）整块会跳 13px。
        """
        if not self._hwnd:
            return
        cw, ch = self._measure_win()
        g = self._glow_px()
        w, h = cw + 2 * g, ch + 2 * g
        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)
        if self.pos is None:
            x = (screen_w - cw) // 2 - g
            y = int(screen_h * 0.08) - g
        else:
            x, y = self.pos[0] - g, self.pos[1] - g
        # 内容至少留一点在屏内；光晕溢出屏幕无所谓
        x = max(-g, min(x, max(-g, screen_w - cw - g)))
        y = max(-g, min(y, max(-g, screen_h - ch - g)))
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

    def _draw(self, hdc, width: int, height: int, ox: int = 0, oy: int = 0) -> None:
        """把当前内容画到任意 HDC。离屏渲染与屏幕上绘制走同一段代码。

        ox/oy 是内容矩形的左上角。开着光晕时窗口比内容大一圈，内容要整体内缩，
        所以这里不能写死从 (0,0) 开始。
        """
        rc = wintypes.RECT(ox, oy, ox + width, oy + height)
        user32.FillRect(hdc, ctypes.byref(rc), self._brush)
        if self.accent is not None:
            # 顶部一条细色条。三块并排时，这是最快分出档位的办法，
            # 比让整块换个底色省事，也不会在游戏画面上晃眼。
            strip = wintypes.RECT(ox, oy, ox + width, oy + max(2, self._s(3)))
            brush = gdi32.CreateSolidBrush(self.accent)
            user32.FillRect(hdc, ctypes.byref(strip), brush)
            try:
                gdi32.DeleteObject(brush)
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            lines = list(self._lines)

        # 先贴图（GDI+ 与 GDI 混用时，先画完图形再设文字状态更稳）
        y = oy + self._s(PAD_Y)
        rows: list[tuple[int, dict]] = []
        for line in lines:
            gdi32.SelectObject(hdc, self._line_font(line))
            box = wintypes.RECT(ox + self._text_x(line), y, ox + width - self._s(PAD_X), 0)
            user32.DrawTextW(hdc, line["text"], -1, ctypes.byref(box), DT_LEFT | DT_WORDBREAK | DT_NOPREFIX | DT_CALCRECT)
            text_h = box.bottom - box.top
            icon = self._s(ICON)
            if line["icon"]:
                self._gp.draw(hdc, line["icon"], ox + self._s(PAD_X), y + max(0, (text_h - icon) // 2), icon)
            rows.append((y, line))
            y = y + max(text_h, icon if line["icon"] else 0) + self._s(LINE_GAP)

        # 再写字
        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        for y, line in rows:
            gdi32.SelectObject(hdc, self._line_font(line))
            gdi32.SetTextColor(hdc, line["color"])
            box = wintypes.RECT(ox + self._text_x(line), y, ox + width - self._s(PAD_X), oy + height)
            user32.DrawTextW(hdc, line["text"], -1, ctypes.byref(box), DT_LEFT | DT_WORDBREAK | DT_NOPREFIX)

    # ---------- 逐像素 alpha + 外发光 ----------
    def _glow_px(self) -> int:
        """光晕在窗口四边各占多少像素。窗口因此比内容大一圈。"""
        return max(8, self._s(16)) if self.glow else 0

    def _destroy_surface(self) -> None:
        if not self._surf:
            return
        _, memdc, dib, _, old = self._surf
        try:
            if old:
                gdi32.SelectObject(memdc, old)
            gdi32.DeleteObject(dib)
            gdi32.DeleteDC(memdc)
        except Exception:  # noqa: BLE001
            pass
        self._surf = None

    def _ensure_surface(self, w: int, h: int):
        """建一块带 alpha 通道的 DIB。尺寸没变就复用，呼吸时只换像素。

        为什么要 DIB 而不是 CreateCompatibleBitmap：后者没有 alpha 通道，
        GetDIBits 出来全是 0，交给 UpdateLayeredWindow 就是整窗不可见。
        """
        if self._surf and self._surf[0] == (w, h):
            return self._surf
        self._destroy_surface()
        from .capture import BITMAPINFO, BITMAPINFOHEADER

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h      # 负数 = 自上而下，和像素循环方向一致
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        screen = user32.GetDC(None)
        try:
            memdc = gdi32.CreateCompatibleDC(screen)
            bits = ctypes.c_void_p()
            dib = gdi32.CreateDIBSection(
                screen, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
            )
        finally:
            user32.ReleaseDC(None, screen)
        if not memdc or not dib or not bits.value:
            return None
        old = gdi32.SelectObject(memdc, dib)
        self._surf = ((w, h), memdc, dib, bits, old)
        return self._surf

    def _glow_frames(self, base: bytearray, w: int, h: int, g: int) -> list[bytes]:
        """预生成几档亮度的整帧，呼吸时只做一次 memmove。

        为什么预生成：光晕环在 4K 上有五万多个像素，每 150ms 重算一遍纯烧 CPU。
        只有内容变化才会重建（一轮对局也就几次）。

        像素要预乘 alpha：UpdateLayeredWindow 用 AC_SRC_ALPHA 时要求
        RGB 已经乘过 alpha，否则光晕会发白、边缘发脏。
        """
        if g <= 0:
            return [bytes(base)]
        r, gg, b = self.glow_rgb
        rad = g + 1
        # 先把"距离 -> 衰减系数"算成表，像素循环里只查表，不再调 hypot。
        # 最内 2px 保持满亮：否则光晕从边缘就开始掉，看着是一圈毛边而不是
        # "边框在发光"。再往外按平方衰减，过渡才够柔。
        inner = max(2, g // 8)
        fall = [[0.0] * rad for _ in range(rad)]
        for dy in range(rad):
            for dx in range(rad):
                d = math.hypot(dx, dy)
                if d <= inner:
                    fall[dy][dx] = 1.0
                elif d <= g:
                    fall[dy][dx] = (1.0 - (d - inner) / (g + 1 - inner)) ** 2.2

        frames: list[bytes] = []
        steps = 6
        x0, y0, x1, y1 = g, g, w - g, h - g
        for s in range(steps):
            k = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(2 * math.pi * s / steps))
            buf = bytearray(base)
            peak = 225 * k * (max(0, min(255, int(self.alpha))) / 255.0)
            for y in range(h):
                if y0 <= y < y1:
                    dy = 0
                    spans = ((0, x0), (x1, w))       # 中间整行是内容，只处理两侧
                else:
                    dy = y0 - y if y < y0 else y - y1 + 1
                    spans = ((0, w),)
                for xs, xe in spans:
                    for x in range(xs, xe):
                        if x < x0:
                            dx = x0 - x
                        elif x >= x1:
                            dx = x - x1 + 1
                        else:
                            dx = 0
                        f = fall[dy][dx]
                        if f <= 0:
                            continue
                        a = int(peak * f)
                        if a <= 0:
                            continue
                        i = (y * w + x) * 4
                        buf[i] = b * a // 255
                        buf[i + 1] = gg * a // 255
                        buf[i + 2] = r * a // 255
                        buf[i + 3] = a
            frames.append(bytes(buf))
        return frames

    def _submit(self, data: bytes, w: int, h: int) -> bool:
        surf = self._surf
        if not surf or not self._hwnd:
            return False
        ctypes.memmove(surf[3], data, min(len(data), w * h * 4))
        # SourceConstantAlpha 恒为 255：逐像素 alpha 已经在帧里算好了。
        # 如果这里再乘一遍 self.alpha，光晕内圈会被压暗、整块还会透出 6% 的游戏画面
        # （在黑底上能看见桌面图标的轮廓，很像"窗口漏了"）。
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        size = wintypes.SIZE(w, h)
        src = wintypes.POINT(0, 0)
        return bool(
            user32.UpdateLayeredWindow(
                self._hwnd, None, None, ctypes.byref(size), surf[1],
                ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA,
            )
        )

    def _render(self) -> None:
        """画内容 + 生成光晕帧 + 提交。只在窗口线程里跑。"""
        if not self._hwnd:
            return
        cw, ch = self._measure_win()
        g = self._glow_px()
        w, h = cw + 2 * g, ch + 2 * g
        surf = self._ensure_surface(w, h)
        if not surf:
            return
        ctypes.memset(surf[3], 0, w * h * 4)
        self._draw(surf[1], cw, ch, g, g)
        raw = (ctypes.c_ubyte * (w * h * 4)).from_address(surf[3].value)
        base = bytearray(raw)
        # GDI 画到 32bpp DIB 会把 alpha 留在 0（它当不透明位图看），
        # 这里统一按 self.alpha 填上：255 就是实心，低于它才透出游戏画面。
        # 光晕区随后由 _glow_frames 覆盖成自己的渐隐值。
        base[3::4] = bytes([max(0, min(255, int(self.alpha)))]) * (w * h)
        self._frames = self._glow_frames(base, w, h, g) if g else [bytes(base)]
        self._phase = 0
        # 定时器在这里兜底校对：set_glow 可能在窗口还没建好时就被调用
        # （比如贴卡块先配好参数再 start），那时 PostMessage 没地方可投。
        self._sync_breath()
        if not self._submit(self._frames[0], w, h) and self._layered_ok:
            # 极少数环境（某些远程桌面驱动）不允许 UpdateLayeredWindow，
            # 退回整窗 alpha：没有光晕，但浮窗至少还看得见。
            self._layered_ok = False
            user32.SetLayeredWindowAttributes(
                self._hwnd, 0, max(60, min(255, int(self.alpha))), 0x00000002
            )
            user32.InvalidateRect(self._hwnd, None, True)

    def _sync_breath(self) -> None:
        """开/关呼吸定时器，按当前 glow 与帧数自动判断。只在窗口线程调用。"""
        want = bool(self.glow and len(self._frames) > 1)
        if want and not self._breathing:
            user32.SetTimer(self._hwnd, 2, 150, None)
            self._breathing = True
        elif not want and self._breathing:
            user32.KillTimer(self._hwnd, 2)
            self._breathing = False

    def _measure_win(self) -> tuple[int, int]:
        hdc = user32.GetDC(self._hwnd)
        try:
            return self._measure(hdc)
        finally:
            user32.ReleaseDC(self._hwnd, hdc)

    def render_png(self, path: Path, extra_width: int = 0) -> tuple[int, int] | None:
        """离屏渲染成带 alpha 的 PNG，用于不进游戏就看效果。返回 (宽, 高)。

        和屏幕上的做法完全一致：同一块 DIB、同一套光晕帧。所以图里看到什么，
        屏幕上就是什么——浮窗带 WDA_EXCLUDEFROMCAPTURE，截屏是拍不到它的。
        """
        from .capture import save_bgra_png

        if not self._hwnd:
            return None
        cw, ch = self._measure_win()
        g = self._glow_px()
        w, h = cw + 2 * g + extra_width, ch + 2 * g
        surf = self._ensure_surface(w, h)
        if not surf:
            return None
        ctypes.memset(surf[3], 0, w * h * 4)
        self._draw(surf[1], cw, ch, g, g)
        raw = (ctypes.c_ubyte * (w * h * 4)).from_address(surf[3].value)
        base = bytearray(raw)
        base[3::4] = b"\xff" * (w * h)
        frames = self._glow_frames(base, w, h, g) if g else [bytes(base)]
        path.parent.mkdir(parents=True, exist_ok=True)
        save_bgra_png(str(path), frames[0], w, h)
        return w, h

    def _cursor(self) -> tuple[int, int]:
        """当前光标屏幕坐标。单列出来是为了测试时能注入固定值——
        这台机器上光标会被输入重定向，直接读会导致拖动断言假失败。"""
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_PAINT:
            if self._layered_ok:
                # 内容由 UpdateLayeredWindow 提交，这里只要把更新区域清掉，
                # 不然窗口会一直被判定为"脏"而反复来画。
                ps = PAINTSTRUCT()
                user32.BeginPaint(hwnd, ctypes.byref(ps))
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            self._paint(hwnd)
            return 0
        if msg == WM_REFRESH:
            self._render()
            return 0
        if msg == WM_GLOW:
            # 只切呼吸定时器；尺寸与重画交给调用方随后的 show_at，
            # 免得一次显示走两遍渲染（每遍都要重算光晕帧）。
            self._sync_breath()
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
            g = self._glow_px()
            # pos 存内容坐标，窗口坐标要往回加光晕边距
            self.pos = (rc.left + g, rc.top + g)
            if self.on_move:
                try:
                    self.on_move(rc.left + g, rc.top + g)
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
            # id 2 是呼吸：只换一帧像素 + 一次提交，几十微秒
            if wparam == 2 and self.glow and len(self._frames) > 1 and self._surf:
                if self.visible:
                    self._phase = (self._phase + 1) % len(self._frames)
                    self._submit(self._frames[self._phase], *self._surf[0])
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

        # 不要在这里 SetLayeredWindowAttributes：它和 UpdateLayeredWindow 是互斥的，
        # 设了之后逐像素 alpha 会失效，光晕就成了一块硬边方块。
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
GOLD_HOT = color(255, 233, 158)  # "选了无敌"：比 GOLD 更亮，配上光晕才够抓眼
TEAL = color(159, 225, 203)
WHITE = color(232, 232, 236)
GREY = color(160, 160, 170)
DIM = color(120, 120, 132)
RED = color(240, 130, 120)
ASH = color(176, 124, 118)   # "拉完了"：暗暖灰，明显弱化但不刺眼
BLUE = color(138, 195, 255)   # AI 解释行：和金色标题、青色高分区分开
# 分数专用金：比标题的 GOLD 更饱和，配大字号，扫一眼最先落在它上面。
# 不用 GOLD_HOT——那个偏白，放大后发飘，反而不像"金"。
SCORE_GOLD = color(255, 198, 46)
