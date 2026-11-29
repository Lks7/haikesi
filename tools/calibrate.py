"""标定卡名区域：抓一张局内截图，把三个"卡名框"裁出来存成 PNG。

步骤：
  1. 进对局，等到强化卡出现（开局就会刷第一轮）
  2. 运行：.venv/Scripts/python.exe tools/calibrate.py
  3. 打开 data/debug/ 下的 card_1.png ~ card_3.png，看是不是正好框住了卡名文字
  4. 不对就改 data/layout.json 里的比例，重复 2~3 步

layout.json 的字段含义（全部是相对客户区的比例）：
  row.cx / row.cy   整行卡片的中心位置
  row.w  / row.h    整行总宽 / 卡片高
  row.gap           卡与卡之间的间隙
  name.y  / name.h  卡名文字在卡片内的高度起点 / 高度
  name.pad          卡名左右内缩
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture  # noqa: E402
from app.layout import DEFAULT, load_layout, name_rects  # noqa: E402

LAYOUT_FILE = ROOT / "data" / "layout.json"
DEBUG = ROOT / "data" / "debug"


def main() -> int:
    capture.set_dpi_aware()
    hwnd = capture.find_game_window()
    if not hwnd:
        print("没找到对局窗口。请先进对局，并把游戏显示模式设为【无边框】。")
        return 2

    x, y, w, h = capture.client_rect(hwnd)
    print(f"对局窗口客户区：{w}x{h} @ ({x},{y})")

    layout = load_layout(LAYOUT_FILE)
    frame = capture.grab(x, y, w, h)

    DEBUG.mkdir(parents=True, exist_ok=True)
    full = DEBUG / "full.png"
    capture.save_bgra_png(str(full), frame, w, h)
    print(f"整屏：{full}")

    for i, rect in enumerate(name_rects(w, h, layout), 1):
        sub = capture.crop(frame, w, rect.x, rect.y, rect.w, rect.h)
        path = DEBUG / f"card_{i}.png"
        capture.save_bgra_png(str(path), sub, rect.w, rect.h)
        print(f"  卡 {i}：{rect.w}x{rect.h} @ ({rect.x},{rect.y}) -> {path}")

    LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not LAYOUT_FILE.exists():
        LAYOUT_FILE.write_text(json.dumps(DEFAULT, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写入默认布局：{LAYOUT_FILE}")
    else:
        print(f"当前布局：{LAYOUT_FILE}")
        print(json.dumps(layout, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
