"""贴在三张卡上方的三块小提示。

为什么不沿用那块大浮窗：玩家的动作是"扫一眼三张卡 → 点一张"，眼睛已经落在卡上，
把推荐挪到卡的正上方，就不用在大浮窗和三张卡之间来回对。大浮窗留着看细节
（出装、AI 长解释），这两块互不干扰。

为什么是三个窗口而不是一个大窗口切三栏：
  * 每个 Overlay 已经解决了分层透明、不抢焦点、录屏不可见、字号缩放这几件事，复用最省事
  * 三块各自按"卡中心 x"定位，卡组整体偏移或只剩两张时不用重算别人的坐标
  * 盒宽统一、内容自适应高度，三块看起来才是整齐的一排

三块都 pin=True：位置是算出来的，不给拖；顺便让鼠标能穿过去（它们压在卡上方，
万一那一片有可点的东西，别被我们吃掉点击）。
"""

from __future__ import annotations

from .overlay import Overlay

# 三张卡，最多三块
SLOTS = 3
# 提示底边离卡顶留多少（1080p 基准），太贴会像卡的一部分
GAP_ABOVE_CARD = 10


class CardTags:
    def __init__(self, scale: float | None = None, alpha: int = 255) -> None:
        self._tags: list[Overlay] = []
        for _ in range(SLOTS):
            ov = Overlay(scale=scale)
            ov.pin = True        # 必须建窗前设好：WS_EX_TRANSPARENT 是创建时定的
            ov.alpha = alpha
            self._tags.append(ov)
        self._visible = 0

    @property
    def hwnds(self) -> list:
        return [t.hwnd for t in self._tags if t.hwnd]

    @property
    def visible(self) -> int:
        return self._visible

    def start(self) -> "CardTags":
        for t in self._tags:
            t.start()
        return self

    def set_scale(self, value: float) -> None:
        for t in self._tags:
            t.set_scale(value)

    def hide(self) -> None:
        for t in self._tags:
            t.hide()
        self._visible = 0

    def show(self, items, seconds: float = 25.0) -> int:
        """items: [(卡中心x, 卡顶y, 盒宽px, lines[, 顶部色条颜色[, 是否发光]]), ...]。

        屏幕坐标，从左到右。"是否发光"只在"选了无敌"那张为 True。
        """
        items = list(items)[:SLOTS]
        self._visible = len(items)
        for i, tag in enumerate(self._tags):
            if i >= len(items):
                tag.hide()
                continue
            item = items[i]
            cx, top_y, box_w, lines = item[:4]
            tag.accent = item[4] if len(item) > 4 else None
            # 光晕会改窗口尺寸，必须赶在定位之前设
            tag.set_glow(bool(item[5]) if len(item) > 5 else False)
            # 先量再定位：要按底边贴住卡顶，得先知道这块内容有多高
            w, h = tag.measure_lines(lines, box_w=box_w)
            tag.set_box_width(box_w)
            x = int(round(cx - w / 2))
            gap = self._gap(tag)
            bottom = int(round(top_y - gap))
            if bottom - h >= 0:
                # 底边对齐：字数不同的三块看起来是齐的一条线。
                # 同时把底边作为锚点交给 Overlay，玩家调大字号后内容变高，
                # 它会按新高度重新往上长，而不是往下压到卡面上。
                tag.show_at(lines, x, bottom, seconds=seconds, anchor_bottom=True)
            else:
                # 卡顶太高、上面放不下（窄屏或 UI 放得很大），就压在卡身上沿：
                # 盖住一点插画，总比跑到屏幕外看不见好
                tag.show_at(lines, x, int(round(top_y + gap)), seconds=seconds)
        return self._visible

    @staticmethod
    def _gap(tag: Overlay) -> int:
        return tag.px(GAP_ABOVE_CARD)
