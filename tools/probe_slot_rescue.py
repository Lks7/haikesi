"""验证"只认出两张"的修复：定点补认 + 卡名压在竖条切割线。

两个场景都基于玩家真实截图 data/debug/crop_band.png（仆从大师/狂徒豪气/星界躯体）：
  A. 人为把某一张的 OCR 框抽掉，看 detect.expected_rects 能不能算出它该在哪儿、
     再裁一小块重新识别能不能补回来。逐张轮一遍，三张都得能补。
  B. 把整帧左右平移，让中间那张卡的卡名正好落在竖条切割线上，
     复现"两边竖条各切一半"的真实现象，看整屏识别会不会漏、定点补认能不能救。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, detect, match, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from tools.diag_cards import load_png  # noqa: E402


def shift(bgra: bytearray, w: int, h: int, dx: int, new_w: int) -> tuple[bytearray, int, int]:
    """把图整体横向平移 dx，放进 new_w 宽的新画布（背景填黑）。"""
    out = bytearray(new_w * h * 4)
    for y in range(h):
        src = y * w * 4
        dst = y * new_w * 4
        for x in range(w):
            nx = x + dx
            if 0 <= nx < new_w:
                s, d = src + x * 4, dst + nx * 4
                out[d:d + 4] = bgra[s:s + 4]
    return out, new_w, h


def rescue(frame: bytes, w: int, h: int, cards: list, catalog: Catalog) -> list:
    """和 main._rescan_slots 同一套逻辑的离线版。"""
    out, seen = [], {c.aug.api for c in cards}
    for x, y, rw, rh in detect.expected_rects(cards, w, h):
        if len(cards) + len(out) >= 3:
            break
        sub = capture.crop(frame, w, x, y, rw, rh)
        try:
            text = ocr.recognize(sub, rw, rh)
        except Exception as exc:  # noqa: BLE001
            print("    OCR 失败", exc)
            continue
        res = match.match_one(text, catalog)
        if not res.confident or res.best is None or res.best.api in seen:
            continue
        seen.add(res.best.api)
        out.append(res.best)
        print(f"    补回：{res.best.name}（score={res.score:.2f} 框 {rw}x{rh}）")
    return out


def main() -> int:
    catalog = Catalog()
    frame, w, h = load_png(ROOT / "data" / "debug" / "crop_band.png")
    boxes = ocr.recognize_frame(bytes(frame), w, h)
    full = detect.find_cards(boxes, catalog, w, h)
    print(f"原始帧 {w}x{h}：认出 {len(full)} 张 {[c.aug.name for c in full]}")
    if len(full) != 3:
        print("基线就不对，先别测补认")
        return 1

    fails = 0
    print("\n=== A. 逐张抽掉，看能不能补回 ===")
    for victim in full:
        kept = [b for b in boxes if detect._compact(b.text) != detect._compact(victim.box.text)]
        two = detect.find_cards(kept, catalog, w, h)
        names = [c.aug.name for c in two]
        print(f"抽掉「{victim.aug.name}」→ 只剩 {len(two)} 张 {names}")
        if len(two) != 2:
            print("  抽完不是两张，说明抽了不止一张，跳过")
            continue
        got = rescue(bytes(frame), w, h, two, catalog)
        ok = any(a.api == victim.aug.api for a in got)
        print(f"  {'通过' if ok else '不通过'}：期望补回 {victim.aug.name}，实得 {[a.name for a in got]}")
        fails += 0 if ok else 1

    print("\n=== B. 让中间卡名压在竖条切割线上 ===")
    mid = full[1]
    # 目标：中间卡名中心落在 new_w/2 处，而 n=2 时切割线正好在 new_w/2
    new_w = 2560
    dx = int(new_w / 2 - mid.box.cx)
    shifted, sw, sh = shift(bytearray(frame), w, h, dx, new_w)
    print(f"平移 dx={dx}，新帧 {sw}x{sh}（切割线在 {sw // 2}，卡名中心 {mid.box.cx + dx:.0f}）")
    sboxes = ocr.recognize_frame(bytes(shifted), sw, sh)
    near = [(b.text, b.cx) for b in sboxes if abs(b.cx - sw / 2) < sw * 0.12]
    print("  切割线附近的 OCR 结果：", near)
    sfull = detect.find_cards(sboxes, catalog, sw, sh)
    print(f"  整屏认出 {len(sfull)} 张 {[c.aug.name for c in sfull]}")
    if len(sfull) < 3:
        got = rescue(bytes(shifted), sw, sh, sfull, catalog)
        ok = len(sfull) + len(got) >= 3
        print(f"  {'补认通过' if ok else '补认失败'}：{len(sfull) + len(got)} 张")
        fails += 0 if ok else 1
    else:
        print("  这一帧没被切坏（重叠区够用），换个位移再试")
        for extra in (20, 40, 60):
            s2, w2, h2 = shift(bytearray(frame), w, h, dx + extra, new_w)
            b2 = ocr.recognize_frame(bytes(s2), w2, h2)
            f2 = detect.find_cards(b2, catalog, w2, h2)
            print(f"    位移+{extra}: {len(f2)} 张 {[c.aug.name for c in f2]}")
            if len(f2) < 3:
                got = rescue(bytes(s2), w2, h2, f2, catalog)
                print(f"      补认后 {len(f2) + len(got)} 张 {[a.name for a in got]}")
                fails += 0 if len(f2) + len(got) >= 3 else 1
                break

    print("\n判定:", "通过" if fails == 0 else f"有 {fails} 项不通过")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
