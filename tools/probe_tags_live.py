"""验证"三贴卡提示"的真窗口行为：位置、等宽、底边对齐、互不重叠。

离屏渲染只能证明"画得对"，证明不了"窗口摆得对"——SetWindowPos 的坐标、
屏幕边界夹紧、DPI 缩放这几处只有真建窗口才暴露。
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
from app.overlay import ASH, GOLD_HOT, TEAL, WHITE  # noqa: E402
from app.tags import CardTags  # noqa: E402

ACCENT = {
    score.VERDICT_INVINCIBLE: GOLD_HOT,
    score.VERDICT_GREAT: TEAL,
    score.VERDICT_OK: WHITE,
    score.VERDICT_BAD: ASH,
}

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL


def rect_of(hwnd) -> tuple[int, int, int, int]:
    rc = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top


def main() -> int:
    capture.set_dpi_aware()
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    print(f"屏幕 {sw}x{sh}")

    cat = Catalog()
    champ = cat.champions.get("Ahri")
    names = ["星界躯体", "仆从大师", "狂徒豪气"]
    offered = [next(a for a in cat.augments if a.name == n) for n in names]
    recs = score.recommend(offered, champ, owned=[], catalog=cat)
    by_api = {r.aug.api: r for r in recs}

    tags = CardTags(scale=None).start()
    if len(tags.hwnds) != 3:
        print("窗口没建起来")
        return 1
    print(f"字号倍数 {tags._tags[0].scale:.2f}")

    # 假想的三张卡：居中、卡顶在屏高 42% 处（和实战接近）
    spacing = sw * 0.194
    box_w = int(spacing * 0.86)
    top_y = int(sh * 0.42)
    # 三张里至少留一块"选了无敌"，否则测不到光晕把窗口撑大的那条路径
    if not any(r.invincible for r in recs):
        max(recs, key=lambda r: r.score).verdict = score.VERDICT_INVINCIBLE
    print("结论：" + "、".join(f"{r.aug.name}={r.verdict}" for r in recs))
    items = []
    for i, aug in enumerate(offered):
        cx = sw / 2 + (i - 1) * spacing
        r = by_api[aug.api]
        lines = score.format_tag_lines(r, "理由示例：和你的流派同路，越早拿收益越高", box_w)
        items.append((cx, top_y, box_w, lines, ACCENT.get(r.verdict, ASH), r.invincible))

    tags.show(items, seconds=30)
    time.sleep(0.6)

    rects = [rect_of(h) for h in tags.hwnds]
    # 带光晕的窗口比内容大一圈，断言必须换算回内容矩形，否则会把
    # "光晕边距"误判成"不等宽、底边不齐"。
    glows = [t._glow_px() for t in tags._tags]
    boxes = [(x + g, y + g, w - 2 * g, h - 2 * g) for (x, y, w, h), g in zip(rects, glows)]
    ok = True
    print("\n窗口矩形（左, 上, 宽, 高）/ 光晕边距：")
    for i, ((x, y, w, h), g) in enumerate(zip(rects, glows)):
        print(f"  第{i + 1}块 ({x}, {y}) {w}x{h}  光晕={g}  内容宽={w - 2 * g}  "
              f"底边={y + h - g}  可见={bool(user32.IsWindowVisible(tags.hwnds[i]))}")
        if not user32.IsWindowVisible(tags.hwnds[i]):
            ok = False
    widths = {w for _, _, w, _ in boxes}
    bottoms = {y + h for _, y, _, h in boxes}
    print(f"\n内容宽度集合 {widths} → {'等宽' if len(widths) == 1 else '不等宽 ✗'}")
    print(f"内容底边集合 {bottoms} → {'底边对齐' if len(bottoms) == 1 else '底边不齐 ✗'}")
    if len(widths) != 1 or len(bottoms) != 1:
        ok = False
    gap = tags._gap(tags._tags[0])
    if max(bottoms) > top_y - gap + 2:
        print(f"底边 {max(bottoms)} 压到卡顶 {top_y} 了（应留 {gap}px）✗")
        ok = False
    else:
        print(f"底边离卡顶 {top_y - max(bottoms)}px（预期 {gap}px）")
    for a, b in zip(rects, rects[1:]):
        if a[0] + a[2] > b[0]:
            print(f"第 {rects.index(a) + 1} 块与下一块重叠 ✗")
            ok = False
    if rects[0][0] < 0 or rects[-1][0] + rects[-1][2] > sw:
        print("有块出屏 ✗")
        ok = False
    # 三块的内容中心应该落在各自卡的中心上（±2px）；光晕对称外扩，不影响中心
    for i, (x, y, w, h) in enumerate(boxes):
        want = items[i][0]
        if abs(x + w / 2 - want) > 2:
            print(f"第{i + 1}块中心 {x + w / 2:.0f} 偏离卡中心 {want:.0f} ✗")
            ok = False

    time.sleep(1.2)

    # ---- 改字号后还能不能贴着卡顶 ----
    # 玩家在 4K 上一定会按 A+/A-。内容是底边对齐卡顶的，字变大后高度增加，
    # 如果只保住左上角（pos），底边就会往下长、压到卡身上。
    for d in (+1, -1):
        base = tags._tags[0].scale
        want_scale = round(base * (1.25 if d > 0 else 0.8), 2)
        tags.set_scale(want_scale)
        time.sleep(0.9)
        glows2 = [t._glow_px() for t in tags._tags]
        rects2 = [rect_of(h) for h in tags.hwnds]
        boxes2 = [(x + g, y + g, w - 2 * g, h - 2 * g)
                  for (x, y, w, h), g in zip(rects2, glows2)]
        bottoms2 = {y + h for _, y, _, h in boxes2}
        widths2 = {w for _, _, w, _ in boxes2}
        got_scale = tags._tags[0].scale
        off = top_y - max(bottoms2)
        print(f"\n字号 {base:.2f}→{got_scale:.2f}：内容高 {boxes2[0][3]}，"
              f"底边离卡顶 {off}px（预期 {gap}px）")
        if got_scale != want_scale:
            print("  缩放没生效 ✗")
            ok = False
        if len(bottoms2) != 1:
            print(f"  底边不齐 {bottoms2} ✗")
            ok = False
        if len(widths2) != 1:
            print(f"  宽度不一致 {widths2} ✗")
            ok = False
        if abs(off - gap) > 2:
            print("  底边没贴住卡顶 ✗")
            ok = False
        for i, (x, y, w, h) in enumerate(boxes2):
            if abs(x + w / 2 - items[i][0]) > 2:
                print(f"  第{i + 1}块中心偏离 {x + w / 2:.0f} vs {items[i][0]:.0f} ✗")
                ok = False

    tags.hide()
    time.sleep(0.3)
    print("\n判定:", "通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
