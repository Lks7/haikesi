"""把"贴在三张卡上方"的三块写真出来，合到玩家真实截图上检查位置。

为什么不用截屏验证：浮窗带 WDA_EXCLUDEFROMCAPTURE，自己截图拍不到自己
（这正是它该有的行为）。所以走 Overlay.render_png 离屏渲染，再把 PNG 贴回原图，
合成出来的就是玩家眼睛看到的画面。

判据：
  * 三块底边在同一条水平线上，且都在卡顶之上（不压住卡）
  * 三块等宽、互不重叠、也不出屏
  * 字没被截断成怪行
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, detect, ocr, score  # noqa: E402
from app.catalog import Catalog  # noqa: E402
# 颜色必须和主程序同一套：贴卡以前漏了 tone->color 的转换，
# 预览图若自己另配一份，就会"图上好看、实际白字"。
from app.main import paint  # noqa: E402
from app.overlay import ASH, GOLD_HOT, TEAL, WHITE, _norm  # noqa: E402
from app.tags import CardTags, GAP_ABOVE_CARD  # noqa: E402
from tools.diag_cards import load_png  # noqa: E402

OUT = ROOT / "data" / "debug"
CHAMPION = "Veigar"   # 就用日志里正在玩的那个

ACCENT = {
    score.VERDICT_INVINCIBLE: GOLD_HOT,
    score.VERDICT_GREAT: TEAL,
    score.VERDICT_OK: WHITE,
    score.VERDICT_BAD: ASH,
}


def paste(dst: bytearray, dw: int, src: bytearray, sw: int, sh: int, x: int, y: int) -> None:
    """把 src 按 alpha 叠到 dst 的 (x, y)。都是 BGRA。

    光晕区是预乘 alpha 的半透明像素，直接整行拷会变成一块块深色方块，
    所以必须做 over 混合。
    """
    for row in range(sh):
        dy = y + row
        if dy < 0:
            continue
        s = row * sw * 4
        for col in range(sw):
            dx = x + col
            if dx < 0:
                continue
            si = s + col * 4
            a = src[si + 3]
            if a == 0:
                continue
            di = (dy * dw + dx) * 4
            if a == 255:
                dst[di:di + 4] = src[si:si + 4]
                continue
            inv = 255 - a
            dst[di] = src[si] + dst[di] * inv // 255
            dst[di + 1] = src[si + 1] + dst[di + 1] * inv // 255
            dst[di + 2] = src[si + 2] + dst[di + 2] * inv // 255


def main() -> int:
    capture.set_dpi_aware()   # 和主程序一样：不然量到的屏幕高度是 1440 而不是 2160
    frame, w, h = load_png(ROOT / "data" / "debug" / "crop_band.png")
    # 这张截图是紧贴卡组裁的，卡顶上面没有余量。真实全屏里卡上方有一大片空，
    # 所以先垫一段黑边再贴，才不会把"往上顶到屏幕外"当成布局失败。
    pad = 300
    padded = bytearray(w * (h + pad) * 4)
    paste(padded, w, bytearray(frame), w, h, 0, pad)
    frame, h = padded, h + pad
    cat = Catalog()
    cards = detect.find_cards(ocr.recognize_frame(bytes(frame), w, h), cat, w, h)
    print(f"帧 {w}x{h}，认出 {len(cards)} 张")
    if len(cards) < 2:
        print("卡不够，换一张截图")
        return 1

    champ = cat.champions.get(CHAMPION)
    recs = score.recommend([c.aug for c in cards], champ, owned=[], catalog=cat)
    if "--glow" in sys.argv:
        # 维迦这三张都只到"能选"，看不出金光。把最高分那张临时抬成"无敌"，
        # 只用于验证光晕渲染，不代表真实判定。
        top = max(recs, key=lambda r: r.score)
        top.verdict = score.VERDICT_INVINCIBLE
        print(f"演示：把「{top.aug.name}」临时标成无敌以检查光晕")
    by_api = {r.aug.api: r for r in recs}
    print("排序：" + "、".join(f"{i}.{r.aug.name}({r.score:.0f})" for i, r in enumerate(recs, 1)))

    tags = CardTags(scale=None)   # None = 跟屏幕高度自动，就是玩家实际看到的字号
    tags.start()
    if not tags.hwnds:
        print("小窗建不起来")
        return 1

    canvas = bytearray(frame)
    items = []
    gap = tags._gap(tags._tags[0])
    for card, (cx, top_y, box_w) in zip(sorted(cards, key=lambda d: d.box.cx),
                                        detect.tag_slots(cards, w)):
        r = by_api[card.aug.api]
        lines = paint(score.format_tag_lines(r, None, box_w))
        items.append((cx, top_y, box_w, lines, ACCENT.get(r.verdict, ASH), r.invincible))

    print(f"\n卡顶 y / 盒宽 / 字号倍数 {tags._tags[0].scale:.2f}：")
    for item, tag in zip(items, tags._tags):
        cx, top_y, box_w, lines = item[:4]
        tag.set_glow(bool(item[5]))
        tag.set_box_width(box_w)
        tag.accent = item[4] if len(item) > 4 else None
        with tag._lock:
            tag._lines = _norm(lines)
        png = OUT / f"tag_{len(items)}_{int(cx)}.png"
        got = tag.render_png(png)
        if not got:
            print("  渲染失败")
            continue
        tw, th = got
        g = tag._glow_px()
        # 图片比内容大一圈（光晕边距），贴回原图时要把边距减掉，
        # 否则整块会往上、往左各偏 g 像素，底边就对不上卡顶了。
        x = int(cx - (tw - 2 * g) / 2) - g
        y = int(top_y - gap - (th - 2 * g)) - g
        paste(canvas, w, bytearray(load_png(png)[0]), tw, th, max(0, x), max(0, y))
        print(f"  x={cx:6.0f} 卡顶={top_y:6.0f} 盒={tw}x{th} 光晕={g} 贴到 ({x},{y}) "
              f"底边={y + th - g:.0f}（应在卡顶上方 {gap}px）")
        print(f"     首行「{lines[0]['text']}」  末行「{lines[-1]['text'][:26]}」")

    # 输出名可传参：这张图常在预览面板里开着，被占用时换名重跑就行
    name = sys.argv[1] if len(sys.argv) > 1 else "tags_on_cards.png"
    out = OUT / name
    capture.save_bgra_png(str(out), canvas, w, h)
    print(f"\n合成图：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
