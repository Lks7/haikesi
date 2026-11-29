"""卡片区域布局。

三张强化卡是等宽横排、整行水平居中的，所以只需要"一行 + 卡内卡名带"几个相对比例，
不需要手工框三个盒子。所有数值都相对客户区，换分辨率不用改。

第一次进对局必须跑 tools/calibrate.py 把这三个框调准——这是唯一躲不掉的人工步骤。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DEFAULT = {
    "row": {"cx": 0.5, "cy": 0.42, "w": 0.62, "h": 0.30, "gap": 0.015},
    "name": {"y": 0.52, "h": 0.20, "pad": 0.05},
}


@dataclass
class Rect:
    x: int
    y: int
    w: int
    h: int

    def clamp(self, max_w: int, max_h: int) -> "Rect":
        x = max(0, min(self.x, max_w - 1))
        y = max(0, min(self.y, max_h - 1))
        w = max(1, min(self.w, max_w - x))
        h = max(1, min(self.h, max_h - y))
        return Rect(x, y, w, h)


def load_layout(path: Path | None = None) -> dict:
    if path is not None and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            merged = json.loads(json.dumps(DEFAULT))
            for k in ("row", "name"):
                merged[k].update(data.get(k) or {})
            return merged
        except Exception:  # noqa: BLE001
            pass
    return json.loads(json.dumps(DEFAULT))


def card_rects(client_w: int, client_h: int, layout: dict) -> list[Rect]:
    row, name = layout["row"], layout["name"]
    total_w = row["w"] * client_w
    gap = row["gap"] * client_w
    card_w = (total_w - 2 * gap) / 3
    card_h = row["h"] * client_h
    left = row["cx"] * client_w - total_w / 2
    top = row["cy"] * client_h - card_h / 2

    pad = name["pad"] * card_w
    rects = []
    for i in range(3):
        cx = left + i * (card_w + gap)
        rects.append(
            Rect(
                int(cx + pad),
                int(top + name["y"] * card_h),
                int(card_w - 2 * pad),
                int(name["h"] * card_h),
            )
        )
    return rects


def name_rects(client_w: int, client_h: int, layout: dict) -> list[Rect]:
    return [r.clamp(client_w, client_h) for r in card_rects(client_w, client_h, layout)]
