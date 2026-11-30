"""把局末战报真的弹到屏幕上，看看排版会不会出问题。

离线单元只证明"文字算对了"，证明不了"这块东西摆在 4K 屏幕上会不会顶出屏幕、
字号放大后会不会挤成一片"。这里用一份合成的对局记录走完整条评价链路，
再按主程序同样的方式显示、抓屏、量尺寸。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, postgame  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.main import TONE  # noqa: E402
from app.overlay import GREY, Overlay, auto_scale  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

OUT = ROOT / "data" / "debug"


def _fake(cat: Catalog) -> dict:
    """造一局：我方四张有强有弱，对面一个人胡了，其余没有强化数据。"""
    dragon = cat.champions["AurelionSol"]
    darius = cat.champions["Darius"]
    garen = cat.champions["Garen"]
    jinx = cat.champions["Jinx"]
    lee = cat.champions["LeeSin"]

    def aid(name: str) -> int:
        return next(a.id for a in cat.augments if a.name == name)

    def p(champ, name, team, k, d, a, items, augs):
        return {
            "championId": champ.id,
            "championName": champ.key,
            "summonerName": name,
            "teamId": team,
            "level": 18,
            "stats": {"kills": k, "deaths": d, "assists": a},
            "items": [{"itemID": i} for i in items],
            **({"augments": [{"id": x} for x in augs]} if augs else {}),
        }

    return {
        "gameMode": "KIWI",
        "gameLength": 1523,
        "winningTeam": 200,
        "players": [
            p(dragon, "测试玩家#0001", 100, 8, 7, 11, [6655, 3157, 3089], [aid("叠角龙"), aid("侵蚀"), aid("巨人杀手")]),
            p(garen, "队友甲", 100, 3, 9, 14, [3075, 3111], []),
            p(darius, "对手甲", 200, 15, 3, 8, [3074, 3053, 6333, 3050], [aid("叠角龙"), aid("巨人杀手"), aid("大师铸就")]),
            p(jinx, "对手乙", 200, 11, 5, 12, [6672, 3006, 3031], []),
            p(lee, "对手丙", 200, 4, 8, 19, [6610, 3117], []),
        ],
    }


def main() -> int:
    capture.set_dpi_aware()
    cat = Catalog()
    # --real：用本地记下的最近一局真打的对局来渲染，比对合成数据更接近实况
    real = "--real" in sys.argv
    if real:
        got = postgame.load_recent(1)
        if not got:
            print("本地还没有真实战绩，先跑一次 tools/probe_history.py 或 --history")
            return 1
        rec = got[-1]
        print(f"用真实对局：{rec.ts} {rec.my_champion_cn} {rec.duration}s")
    else:
        rec = postgame.parse_lcu(_fake(cat), cat, my_name="测试玩家#0001", my_champion="AurelionSol")
    if not rec.rounds:
        rec.rounds = [
            {"n": 1, "offered": [], "scores": {}},
            {"n": 2, "offered": [], "scores": {}},
        ]
    lines, summary = postgame.evaluate(rec, cat)
    print(f"战报 {len(lines)} 行，综合 {summary.get('avg')} 分")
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
            "icon": None,
        }
        for ln in lines
    ]
    ov.show(payload, seconds=float(os.environ.get("REPORT_SECS", "40")))
    time.sleep(0.9)

    rc = wintypes.RECT()
    user32.GetWindowRect(ov.hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    print(f"屏幕 {sw}x{sh}　战报窗 {w}x{h} @ ({rc.left},{rc.top})　字号 {scale:.2f}×")

    user32.SetWindowDisplayAffinity(ov.hwnd, 0)
    time.sleep(0.3)
    frame = bytes(capture.grab(rc.left, rc.top, w, h))
    user32.SetWindowDisplayAffinity(ov.hwnd, 0x00000011)

    i = (h // 2 * w + w // 2) * 4
    inside = (frame[i + 2], frame[i + 1], frame[i])
    OUT.mkdir(parents=True, exist_ok=True)
    plain = [a for a in sys.argv[1:] if not a.startswith("--")]
    png = OUT / (plain[0] if plain else "report_screen.png")
    capture.save_bgra_png(str(png), frame, w, h)
    print(f"内容中心 RGB={inside}　截图：{png}")

    ok = True
    if w > sw - 20:
        print("  ✗ 宽度超出屏幕")
        ok = False
    if h > sh * 0.85:
        print("  ✗ 高度占到屏幕 85% 以上，结算界面会被挡死")
        ok = False
    if rc.left < 0 or rc.top < 0 or rc.right > sw or rc.bottom > sh:
        print("  ✗ 有部分在屏幕外")
        ok = False
    if sum(inside) > 120:
        print("  ✗ 内容区不是深色底")
        ok = False
    if not 6 <= len(lines) <= 14:
        print(f"  ✗ 行数 {len(lines)} 不在 6~14 之间")
        ok = False

    print("\n判定:", "通过" if ok else "不通过")
    ov.hide()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
