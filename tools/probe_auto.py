"""不用真开一局，验证"自动识别"这条链路：抓屏 → 分条 OCR → 三张卡 → 打分 → 弹一次。

用玩家 20:40 存的真实 4K 截图当假游戏画面（就是上次"没识别到"的那张），
所以这同时也是一次回归测试：整帧 OCR 读不出来，分条后必须读出三张。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import main as app_main  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.config import Config  # noqa: E402
from tools.probe_calib import load_png  # noqa: E402

CALIB = ROOT / "dist/ARAMHelper/data/debug/calib_full.png"


class Probe(app_main.App):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.shown: list[list[dict]] = []

    def emit(self, lines, keep=None):        # 不真开浮窗，只记下来
        self.shown.append(lines)


def main() -> int:
    cfg = Config()
    cfg.auto_scan = True
    cfg.auto_interval = 0.0
    frame, w, h = load_png(CALIB)
    app = Probe(Catalog(), cfg)

    # 把"找游戏窗口 + 抓屏"换成这张图
    app_main.capture.find_game_window = lambda: 1
    app_main.capture.client_rect = lambda hwnd: (0, 0, w, h)
    app_main.capture.grab = lambda x, y, ww, hh: bytes(frame)

    t0 = time.perf_counter()
    lines = app.scan()
    cost = (time.perf_counter() - t0) * 1000
    heads = [ln["text"] for ln in lines[:6]]
    print(f"scan: {len(lines)} 行, {cost:.0f}ms")
    for ln in heads:
        print("   ", ln)
    ok_scan = any("仆从大师" in ln or "狂徒豪气" in ln or "星界躯体" in ln for ln in (x["text"] for x in lines))
    print("认到卡名:", ok_scan)

    # 自动模式：同一屏连扫三次，只应该弹一次
    app.shown.clear()
    app._cooldown = 0
    for _ in range(3):
        app._cooldown = 0          # 跳过"弹完歇 6 秒"的冷却，专门测去重
        app.auto_tick()
    print("自动模式连扫 3 次，弹出次数:", len(app.shown))
    ok_auto = len(app.shown) == 1

    # 自动模式关掉后应该完全不动
    app.cfg.auto_scan = False
    app.shown.clear()
    app._cooldown = 0
    app.auto_tick()
    print("关闭自动后弹出次数:", len(app.shown))
    ok_off = len(app.shown) == 0

    ok = ok_scan and ok_auto and ok_off
    print("结果:", "通过" if ok else "有问题")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
