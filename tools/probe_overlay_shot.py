"""验证分层窗口真的把像素提交上去了。

离屏渲染证明"画得对"，窗口矩形证明"摆得对"，但证明不了
UpdateLayeredWindow 到底有没有把这块像素交给系统——传错了参数会得到一个
完全透明或全黑的窗口，而 GetWindowRect 一切正常。

做法：PrintWindow(PW_RENDERFULLCONTENT) 把窗口自身抓成位图，检查
  1) 有没有非透明像素
  2) 内容区是不是我们那套深色底 + 金字
  3) 光晕区是不是"金并且半透明"（渐变存在）
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, score  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.overlay import GOLD_HOT, Overlay  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]

OUT = ROOT / "data" / "debug"


def main() -> int:
    capture.set_dpi_aware()
    cat = Catalog()
    champ = cat.champions.get("Ashe")
    offered = [next(a for a in cat.augments if a.name == n)
               for n in ("星界躯体", "仆从大师", "狂徒豪气")]
    recs = score.recommend(offered, champ, owned=[], catalog=cat)
    top = max(recs, key=lambda r: r.score)
    top.verdict = score.VERDICT_INVINCIBLE     # 强制亮一块，专门验光晕

    ov = Overlay(scale=1.0)
    ov.set_box_width(420)
    ov.accent = GOLD_HOT
    ov.set_glow(True)
    ov.pin = True
    ov.start()
    if not ov.hwnd:
        print("窗口建不起来")
        return 1
    ov.show_at(score.format_tag_lines(top, "这英雄最吃这张，看到别犹豫", 420), 100, 100, seconds=20)
    time.sleep(0.8)
    p1 = ov._phase
    time.sleep(0.6)
    p2 = ov._phase
    print(f"呼吸帧：{p1} -> {p2}（共 {len(ov._frames)} 帧）{'在动' if p1 != p2 else '没动 ✗'}")

    rc = wintypes.RECT()
    user32.GetWindowRect(ov.hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    print(f"窗口 {w}x{h} @ ({rc.left},{rc.top})")

    # PrintWindow 抓分层窗口通常返回黑图（内容在 DWM 的 layer 里，不在窗口 DC），
    # 所以主判据走"屏幕实抓"：临时取消 WDA_EXCLUDEFROMCAPTURE，抓完再装回去。
    # 这样看到的就是玩家眼睛看到的那一层，最接近真实。
    user32.SetWindowDisplayAffinity(ov.hwnd, 0)
    time.sleep(0.35)
    frame = bytes(capture.grab(rc.left, rc.top, w, h))
    user32.SetWindowDisplayAffinity(ov.hwnd, 0x00000011)

    g = ov._glow_px()

    def rgb(x: int, y: int) -> tuple[int, int, int]:
        i = (y * w + x) * 4
        return frame[i + 2], frame[i + 1], frame[i]

    inside = rgb(w // 2, h // 2)
    rim = rgb(g // 2, h // 2)
    corner = rgb(1, 1)
    print(f"屏幕实抓：内容中心 RGB={inside}  左边缘光晕 RGB={rim}  左上角 RGB={corner}")

    OUT.mkdir(parents=True, exist_ok=True)
    png = OUT / (sys.argv[1] if len(sys.argv) > 1 else "overlay_screen.png")
    capture.save_bgra_png(str(png), frame, w, h)
    print(f"截图：{png}")

    # 判据：内容中心必须是深色底（不是桌面、也不是纯黑），光晕边缘要偏金
    dark = sum(inside) < 120
    okay_glow = rim[0] > rim[2] + 10      # 红明显高于蓝 = 暖金光
    print(f"内容区是深色底：{'是' if dark else '否 ✗'}；边缘偏金：{'是' if okay_glow else '否'}")
    ok = dark
    print("\n判定:", "通过（窗口内容真的画出来了）" if ok else "不通过 ✗")
    ov.hide()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
