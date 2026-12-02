"""离屏渲染一张"大浮窗 + 贴卡块"的图，专门检查分数那行的字号/颜色/层次。

为什么要单独一个探针：分数是跨两层（format_panel_lines / format_tag_lines）
拼出来的，改样式时两边都得看一眼，光看日志里的纯文本看不出效果。

用法：python tools/probe_score_style.py [英雄Key]
产物：data/debug/score_style_panel.png、data/debug/score_style_tag.png
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import score  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.main import paint  # noqa: E402  tone->颜色只有一套，别再抄一份
from app.overlay import (  # noqa: E402
    ASH,
    GOLD_HOT,
    TEAL,
    WHITE,
    Overlay,
    _norm,
)

OUT = ROOT / "data" / "debug"

ACCENT = {
    score.VERDICT_INVINCIBLE: GOLD_HOT,
    score.VERDICT_GREAT: TEAL,
    score.VERDICT_OK: WHITE,
    score.VERDICT_BAD: ASH,
}

# 挑三张有代表性的：无敌 / 很合适 / 别拿，方便同时看四档配色
DEFAULT_APIS = [
    "ARAM_Adamant",
    "ARAM_Archmage",
    "ARAM_Dashing",
]


def main() -> int:
    cat = Catalog()
    key = sys.argv[1] if len(sys.argv) > 1 else "Veigar"
    champ = cat.champions.get(key)
    apis = [a for a in DEFAULT_APIS if a in cat.by_api]
    if len(apis) < 3:
        apis = [a.api for a in cat.augments[:3]]
    recs = score.recommend([cat.by_api[a] for a in apis], champ, owned=[], catalog=cat)
    # 让三档都出现，否则截图里全是同一个颜色，看不出层次
    if len(recs) >= 3:
        recs[0].verdict = score.VERDICT_INVINCIBLE
        recs[-1].verdict = score.VERDICT_BAD
    ai = {recs[0].aug.api: "和你现在的流派同路，越早拿收益越高。"} if recs else {}

    OUT.mkdir(parents=True, exist_ok=True)

    panel_lines = score.format_panel_lines(recs, ai)
    panel_lines.insert(0, {"text": f"{champ.cn if champ else key} · 第 2 轮强化", "tone": "title", "size": 17})
    panel_lines.append({"text": "识别用时 48ms　·　分数＝本英雄强化里的百分位", "tone": "faint", "size": 11})
    payload = paint(panel_lines)

    ov = Overlay(scale=1.6)   # 固定倍数，出图不受当前屏幕影响
    ov.start()
    with ov._lock:
        ov._lines = _norm(payload)
    got = ov.render_png(OUT / "score_style_panel.png")
    print("panel:", got)

    tag = Overlay(scale=1.6)
    tag.pin = True
    tag.start()
    top = max(recs, key=lambda r: r.score)
    tag.accent = ACCENT.get(top.verdict, ASH)
    tag.set_box_width(tag.px(300))
    with tag._lock:
        tag._lines = _norm(score.format_tag_lines(top, ai.get(top.aug.api), tag.px(300)))
    print("tag:", tag.render_png(OUT / "score_style_tag.png"))
    for ln in panel_lines:
        print(f"  [{ln.get('size')}] {ln['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
