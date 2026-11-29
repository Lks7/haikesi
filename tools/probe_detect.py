"""用 GDI 造一张"三张强化卡"的模拟画面，验证自动定位能认出卡名。

为什么要造图：真实游戏画面得进对局才有，但"OCR 出来的一堆文字里能不能挑出
那三张卡"这件事可以离线验。造图用的是游戏同款的中文字体和类似的排版，
所以能把 OCR 误差、同行聚类、等间距判断一起测到。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, detect, ocr  # noqa: E402
from app.catalog import Catalog, normalize  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

W, H = 1280, 720

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.POINTER(capture.BITMAPINFO), wintypes.UINT,
]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]

user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
user32.DrawTextW.argtypes = [
    wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT,
]
user32.DrawTextW.restype = ctypes.c_int

DT_CENTER, DT_SINGLELINE, DT_NOPREFIX = 0x0001, 0x0020, 0x0800
CARD_NAMES = ("装甲冲击", "歌利亚巨人", "飞升仪式")
DECOYS = ("选择你的强化", "剩余 18 秒", "金币 1240")


def render(names: tuple[str, ...]) -> bytes:
    hdc_screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(hdc_screen)
    bmp = gdi32.CreateCompatibleBitmap(hdc_screen, W, H)
    old = gdi32.SelectObject(dc, bmp)
    brush = gdi32.CreateSolidBrush(0x00202020)
    rc = wintypes.RECT(0, 0, W, H)
    user32.FillRect(dc, ctypes.byref(rc), brush)

    font = gdi32.CreateFontW(-30, 0, 0, 0, 400, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei UI")
    small = gdi32.CreateFontW(-20, 0, 0, 0, 400, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei UI")
    gdi32.SelectObject(dc, font)
    gdi32.SetBkMode(dc, 1)          # TRANSPARENT：否则每段文字都会带一块白底
    gdi32.SetTextColor(dc, 0x00E8E8EC)

    # 三张卡名：等宽横排，居中在 400 / 630 / 860
    for i, name in enumerate(names):
        cx = 400 + i * 230
        box = wintypes.RECT(cx - 120, 400, cx + 120, 450)
        user32.DrawTextW(dc, name, -1, ctypes.byref(box), DT_CENTER | DT_SINGLELINE | DT_NOPREFIX)

    # 干扰文字：标题和倒计时，确保它们不会被误认成强化
    gdi32.SelectObject(dc, small)
    gdi32.SetTextColor(dc, 0x00C0C0C0)
    for i, txt in enumerate(DECOYS):
        box = wintypes.RECT(80, 120 + i * 34, 380, 160 + i * 34)
        user32.DrawTextW(dc, txt, -1, ctypes.byref(box), DT_SINGLELINE | DT_NOPREFIX)

    bmi = capture.BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(capture.BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = W
    bmi.bmiHeader.biHeight = -H
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    buf = ctypes.create_string_buffer(W * H * 4)
    gdi32.GetDIBits(dc, bmp, 0, H, buf, ctypes.byref(bmi), 0)

    gdi32.SelectObject(dc, old)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteObject(brush)
    gdi32.DeleteObject(font)
    gdi32.DeleteObject(small)
    gdi32.DeleteDC(dc)
    user32.ReleaseDC(None, hdc_screen)
    return buf.raw


def main() -> int:
    catalog = Catalog()
    frame = render(CARD_NAMES)
    out = ROOT / "data" / "debug" / "sim_cards.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    capture.save_bgra_png(str(out), frame, W, H)
    print("模拟画面:", out)

    boxes = ocr.recognize_boxes(frame, W, H)
    print(f"OCR 读到 {len(boxes)} 行：")
    for b in boxes:
        print(f"  ({b.x:4d},{b.y:4d}) {b.w:3d}x{b.h:2d}  {b.text}")

    cards = detect.find_cards(boxes, catalog, W, H)
    got = [c.aug.name for c in cards]
    print("定位结果:", got)

    want = [catalog.by_norm[normalize(n)].name for n in CARD_NAMES if normalize(n) in catalog.by_norm]
    print("期望:", want)
    ok = got == want
    print("判定:", "通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
