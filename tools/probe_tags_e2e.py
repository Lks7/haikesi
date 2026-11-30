"""端到端验证：伪造一屏游戏画面，走完整的"抓屏 → 识别 → 排序 → 贴三块"链路。

前面的探针各自只测一段（离屏渲染测版式、真窗口测摆放），这个测的是它们之间：
`_detect` 算出的卡位置，经 `_tag_items` 换算成屏幕坐标，最后窗口真的落在卡上方。

不截图看效果的原因：浮窗带 WDA_EXCLUDEFROMCAPTURE，截屏拍不到自己（这是设计如此），
所以只能量窗口矩形来断言。
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, detect, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.overlay import Overlay, auto_scale  # noqa: E402
from app.tags import CardTags  # noqa: E402
from tools.diag_cards import load_png  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

# 伪造的客户区：整块 4K，卡组贴在 y=700 处（真实对局里卡组大约就在这个高度）
W, H, CARD_Y = 3840, 2160, 700


def build_screen() -> bytes:
    band, bw, bh = load_png(ROOT / "data" / "debug" / "crop_band.png")
    canvas = bytearray(W * H * 4)
    x0 = (W - bw) // 2
    for row in range(bh):
        d = ((CARD_Y + row) * W + x0) * 4
        s = row * bw * 4
        canvas[d:d + bw * 4] = band[s:s + bw * 4]
    return bytes(canvas)


def rect_of(hwnd) -> tuple[int, int, int, int]:
    rc = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top


def main() -> int:
    capture.set_dpi_aware()
    screen = build_screen()
    cat = Catalog()

    # 期望值必须用"同一块屏幕、同一段识别代码"算出来，否则比的是两次不同的 OCR
    screen_cards = detect.find_cards(ocr.recognize_frame(screen, W, H), cat, W, H)
    if len(screen_cards) < 3:
        print(f"整屏识别只认出 {len(screen_cards)} 张，换个位置再试")
        return 1
    slots = detect.tag_slots(screen_cards, W)
    want_cx = [s[0] for s in slots]
    want_top = slots[0][1]
    print(f"伪屏幕 {W}x{H}，卡组贴到 y={CARD_Y}，程序算出的卡顶 y={want_top:.0f}")
    print("程序算出的卡心 x:", [f"{v:.0f}" for v in want_cx])

    # 让 App 用这块伪屏幕代替真游戏窗口
    capture.find_game_window = lambda: 1                      # 非零即"找到窗口"
    capture.client_rect = lambda hwnd: (0, 0, W, H)           # type: ignore[assignment]
    capture.grab = lambda x, y, w, h: screen                  # type: ignore[assignment]

    import app.main as m

    app = m.App(cat)
    app.cfg.tags_on = True
    scale = float(app.cfg.font_scale) or auto_scale()
    app.overlay = Overlay(scale=scale).start()
    app.tags = CardTags(scale=app.overlay.scale, alpha=200).start()
    if not app.tags.hwnds:
        print("小窗建不起来")
        return 1
    print(f"字号倍数 {app.overlay.scale:.2f}")

    app.scan_once()
    time.sleep(0.5)

    rects = [rect_of(h) for h in app.tags.hwnds]
    ok = True
    print("\n三块窗口：")
    for i, (x, y, w, h) in enumerate(rects):
        print(f"  第{i + 1}块 ({x},{y}) {w}x{h} 中心x={x + w / 2:.0f} 底边={y + h}")
        if not user32.IsWindowVisible(app.tags.hwnds[i]):
            print("    不可见 ✗")
            ok = False

    if len(rects) != 3:
        print(f"块数 {len(rects)} ≠ 3 ✗")
        ok = False
    else:
        bottoms = {y + h for _, y, _, h in rects}
        widths = {w for _, _, w, _ in rects}
        if len(widths) != 1:
            print(f"不等宽 {widths} ✗")
            ok = False
        if len(bottoms) != 1:
            print(f"底边不齐 {bottoms} ✗")
            ok = False
        gap = app.tags._gap(app.tags._tags[0])
        if abs(max(bottoms) - (want_top - gap)) > 3:
            print(f"底边 {max(bottoms)} 与预期 {want_top - gap:.0f} 差太多 ✗")
            ok = False
        for i, (x, y, w, h) in enumerate(rects):
            if abs(x + w / 2 - want_cx[i]) > 3:
                print(f"第{i + 1}块中心 {x + w / 2:.0f} 没对准卡心 {want_cx[i]:.0f} ✗")
                ok = False

    # 内容对不对：首行应当是"名次 + 卡名"，且三块名次各不相同
    heads = [item[3][0]["text"] for item in app._last_tags]
    print("\n三块首行：", heads)
    if len(set(heads)) != len(heads):
        print("有重复的首行 ✗")
        ok = False

    # 卡选完之后要自己收掉：换成一块黑屏连扫两次，三块必须消失
    black = bytes(W * H * 4)
    capture.grab = lambda x, y, w, h: black   # type: ignore[assignment]
    app.cfg.auto_scan = True
    for _ in range(2):
        app._cooldown = 0.0
        app._last_auto = 0.0
        app.auto_tick()
        time.sleep(0.2)
    still = [i for i, h in enumerate(app.tags.hwnds) if user32.IsWindowVisible(h)]
    print(f"\n卡消失后仍可见的块: {still or '无'}")
    if still:
        print("卡都没了还挂着 ✗")
        ok = False

    print("\n判定:", "通过" if ok else "不通过")
    app.tags.hide()
    app.overlay.hide()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
