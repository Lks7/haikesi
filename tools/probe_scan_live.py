"""把"扫到三张卡"的结果渲染出来并截屏，专门用来肉眼检查文案与排版。

为什么不肉眼直接看游戏：改的是理由/分数说明这类文字，得能反复重放同一组
数据、还能把窗口抓成图存下来比对。这里用真实英雄（纳祖芒荣耀）+ 真实强化 id，
走的是 App._lines 的同一条代码路径，不是另写一份排版。

跑法：
    .venv/Scripts/python.exe tools/probe_scan_live.py [英雄key]
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, config as config_mod  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.game import SelfState  # noqa: E402
from app.main import App, TONE, GREY  # noqa: E402
from app.overlay import Overlay, auto_scale  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

OUT = ROOT / "data" / "debug"


class FakeCard:
    def __init__(self, aug) -> None:
        self.aug = aug


def main() -> int:
    capture.set_dpi_aware()
    key = next((a for a in sys.argv[1:] if not a.startswith("--")), "KSante")
    cat = Catalog()
    champ = cat.champion_by_any(key)
    if champ is None:
        print(f"没有这个英雄：{key}")
        return 1

    app = App(cat, config_mod.load())
    app.state = SelfState(champion_key=champ.key, champion=champ.cn, level=7)

    # 拿三张"有本英雄数据""只有全服数据""数据很差"的卡，正好覆盖三种理由写法
    stats = __import__("app.score", fromlist=["x"]).load_stats()
    bucket = stats.get(str(champ.id)) or {}
    pool = list(cat.augments)
    good = [a for a in pool if (bucket.get(a.api) or {}).get("perf")]
    good.sort(key=lambda a: -bucket[a.api]["perf"])
    picked = []
    if good:
        picked.append(good[0])
    no_data = [a for a in pool if not (bucket.get(a.api) or {}).get("perf")]
    if no_data:
        picked.append(no_data[0])
    if len(good) > 1:
        picked.append(good[-1])
    while len(picked) < 3:
        picked.append(pool[len(picked)])

    cards = [FakeCard(a) for a in picked[:3]]
    lines = app._lines(cards, 62.0, remember=True)
    print(f"{champ.cn} · {len(lines)} 行")
    for ln in lines:
        print(f"  [{ln['tone']:5}] {ln['text']}")

    scale = auto_scale()
    ov = Overlay(scale=scale)
    ov.alpha = 255
    ov.pin = True
    ov.start()
    if not ov.hwnd:
        print("窗口建不起来")
        return 1
    payload = [
        {
            "text": ln["text"],
            "color": TONE.get(ln.get("tone", "sub"), GREY),
            "size": ln.get("size", 14),
            "icon": ln.get("icon"),
        }
        for ln in lines
    ]
    ov.show(payload, seconds=30)
    time.sleep(0.9)

    rc = wintypes.RECT()
    user32.GetWindowRect(ov.hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    # 浮窗默认设了"截图排除"（0x11），不先放开抓到的是它背后的桌面
    user32.SetWindowDisplayAffinity(ov.hwnd, 0)
    time.sleep(0.25)
    frame = bytes(capture.grab(rc.left, rc.top, w, h))
    user32.SetWindowDisplayAffinity(ov.hwnd, 0x00000011)
    OUT.mkdir(parents=True, exist_ok=True)
    png = OUT / "scan_panel.png"
    capture.save_bgra_png(str(png), frame, w, h)
    print(f"浮窗 {w}x{h}，截图：{png}")
    ov.hide()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
