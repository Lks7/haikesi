"""静态校验设置窗布局：不创建真实窗口，只把 _build_controls 的坐标录下来。

为什么不用截图验证：截图得真把窗口显示出来，而玩家可能正在对局，
弹一个可激活窗口会把他切出游戏。坐标是纯算术，离线就能查。

查三件事：
  1. 控件不越出客户区（越界就是被裁掉，用户根本点不到）
  2. 输入框之间不重叠（重叠会互相盖住）
  3. 底部按钮区上方没有控件压上来
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config as cfgmod  # noqa: E402
from app.settings_win import CLIENT_H, CLIENT_W, SettingsWindow  # noqa: E402

RECTS: list[tuple] = []


class LayoutProbe(SettingsWindow):
    """把 _mk 变成"只记录不创建"。"""

    def _mk(self, cls, text, x, y, w, h, cid, style=0):  # noqa: D102
        RECTS.append({"cls": cls, "text": text, "x": x, "y": y, "w": w, "h": h, "cid": cid})
        return None


def overlap(a: dict, b: dict) -> bool:
    return not (
        a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
        or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"]
    )


def main() -> int:
    scale = 1.5          # 150% 缩放，这台机器的实际情况
    probe = LayoutProbe(cfgmod.Config())
    probe.scale = scale
    probe._build_controls()

    cw, ch = CLIENT_W * scale, CLIENT_H * scale
    print(f"客户区 {cw:.0f}x{ch:.0f}，控件 {len(RECTS)} 个")

    out_of_bounds = [r for r in RECTS if r["x"] < 0 or r["y"] < 0
                     or r["x"] + r["w"] > cw or r["y"] + r["h"] > ch]
    for r in out_of_bounds:
        print(f"  越界: {r['text']!r} cid={r['cid']} @ ({r['x']},{r['y']},{r['w']}x{r['h']})")

    # 只查"输入类"控件互相重叠；STATIC 标签和按钮并排是正常的
    inputs = [r for r in RECTS if r["cls"] in ("EDIT", "BUTTON")]
    clashes = []
    for i, a in enumerate(inputs):
        for b in inputs[i + 1:]:
            if overlap(a, b):
                clashes.append((a, b))
    for a, b in clashes:
        print(f"  重叠: {a['text']!r}(cid={a['cid']}) 与 {b['text']!r}(cid={b['cid']})")

    # 底部按钮行（y 最大的三条）不能被别的东西压住
    bottom = sorted(RECTS, key=lambda r: -r["y"])[:3]
    by = min(r["y"] for r in bottom)
    pressed = [r for r in RECTS if r not in bottom and r["y"] + r["h"] > by]
    for r in pressed:
        print(f"  压到按钮区: {r['text']!r} cid={r['cid']} y={r['y']} h={r['h']}")

    ai_fields = [r for r in RECTS if r["cid"] in (2200, 2201, 2202)]
    print("AI 输入框:", [(r["text"][:20] or "(空)", r["x"], r["y"], r["w"]) for r in ai_fields])

    ok = not out_of_bounds and not clashes and not pressed and len(ai_fields) == 3
    print("结果:", "通过" if ok else "有问题")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
