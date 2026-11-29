"""屏幕捕获：纯 ctypes + GDI，不注入游戏、不读游戏内存。

只抓"自己显示器上的一块矩形"，也就是玩家肉眼能看到的东西，
等价于自己按 PrintScreen 截自己的屏，合规上最安全的一档。
"""

from __future__ import annotations

import ctypes
import struct
import zlib
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]


def set_dpi_aware() -> None:
    """必须在任何窗口/坐标计算之前调用，否则 125%/150% 缩放下坐标全错。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def find_game_window() -> int:
    """找对局窗口。国际服与国服的窗口类名都是 RiotWindowClass，标题兜底。"""
    hwnd = user32.FindWindowW("RiotWindowClass", None)
    if hwnd:
        return hwnd
    for title in ("League of Legends (TM) Client", "英雄联盟", "League of Legends"):
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            return hwnd
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(h, _l):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, buf, 256)
        if buf.value == "RiotWindowClass":
            found.append(h)
            return False
        return True

    user32.EnumWindows(_cb, 0)
    return found[0] if found else 0


def make_click_through(hwnd: int) -> None:
    """整窗鼠标穿透。只读浮窗没有可点元素时，这是最干净的做法。"""
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_NOACTIVATE = 0x08000000
    try:
        get = user32.GetWindowLongPtrW
        setl = user32.SetWindowLongPtrW
    except AttributeError:
        get = user32.GetWindowLongW
        setl = user32.SetWindowLongW
    style = get(hwnd, GWL_EXSTYLE)
    setl(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)


def exclude_from_capture(hwnd: int) -> bool:
    """WDA_EXCLUDEFROMCAPTURE：自己能看见，任何截图/录屏都拍不到。

    这既是隐私保护，也顺带保证自己抓屏时不会抓到自己画的浮窗。
    需要 Win10 2004+。
    """
    WDA_EXCLUDEFROMCAPTURE = 0x00000011
    try:
        return bool(user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False



def client_rect(hwnd: int) -> tuple[int, int, int, int]:
    """返回窗口客户区在屏幕上的物理像素区域 (x, y, w, h)。"""
    rc = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        raise OSError("GetClientRect 失败")
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top


def grab(x: int, y: int, w: int, h: int) -> bytes:
    """抓取屏幕上一块矩形，返回 BGRA 字节流（自上而下，alpha 恒为 0，用 IGNORE 模式读）。"""
    if w <= 0 or h <= 0:
        raise ValueError("区域为空")
    hdc_screen = user32.GetDC(None)
    if not hdc_screen:
        raise OSError("GetDC 失败")
    hdc_mem = None
    hbmp = None
    old = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        old = gdi32.SelectObject(hdc_mem, hbmp)
        if not gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, x, y, SRCCOPY | CAPTUREBLT):
            raise OSError("BitBlt 失败")
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # 负数 = 自上而下
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        buf = ctypes.create_string_buffer(w * h * 4)
        lines = gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if lines == 0:
            raise OSError("GetDIBits 失败")
        return buf.raw
    finally:
        if old:
            gdi32.SelectObject(hdc_mem, old)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)


def crop(bgra: bytes, stride_w: int, x: int, y: int, w: int, h: int) -> bytes:
    """从整帧 BGRA 里切一块出来。"""
    out = bytearray(w * h * 4)
    for row in range(h):
        src = ((y + row) * stride_w + x) * 4
        out[row * w * 4:(row + 1) * w * 4] = bgra[src:src + w * 4]
    return bytes(out)


def save_bgra_png(path: str, bgra: bytes, w: int, h: int) -> None:
    """写一张 RGB PNG，仅用于调试/标定，不参与运行时。"""
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        base = y * w * 4
        row = bytearray(w * 3)
        for x in range(w):
            i = base + x * 4
            row[x * 3] = bgra[i + 2]
            row[x * 3 + 1] = bgra[i + 1]
            row[x * 3 + 2] = bgra[i]
        raw += row

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(
        b"IDAT", zlib.compress(bytes(raw), 6)
    ) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def draw_rect(bgra: bytes, stride_w: int, x: int, y: int, w: int, h: int,
              rgb: tuple[int, int, int] = (80, 200, 255), thick: int = 2) -> bytearray:
    """在 BGRA 缓冲上描一个矩形边框，返回新缓冲。

    标定时要把"程序以为的卡名区域"画在截图上看，光给四个数字没法判断对不对。
    """
    buf = bytearray(bgra)
    r, g, b = rgb
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(stride_w - 1, x + w - 1), min(len(buf) // (stride_w * 4) - 1, y + h - 1)
    if x1 <= x0 or y1 <= y0:
        return buf

    def put(px: int, py: int) -> None:
        i = (py * stride_w + px) * 4
        if 0 <= i <= len(buf) - 4:
            buf[i] = b
            buf[i + 1] = g
            buf[i + 2] = r
            buf[i + 3] = 255

    for t in range(max(1, thick)):
        for px in range(x0, x1 + 1):
            put(px, y0 + t)
            put(px, y1 - t)
        for py in range(y0, y1 + 1):
            put(x0 + t, py)
            put(x1 - t, py)
    return buf
