"""从整屏 OCR 结果里找出"这一轮刷出的三张卡"。

为什么不按固定坐标裁三个框：
  固定坐标要玩家先标定，且换个分辨率、改个 UI 缩放就全废。
  而卡名本身就是文字 —— 直接把整屏的字读出来，谁能匹配上强化表，
  谁就是候选。三张卡的卡名必然在同一水平线上、间距接近、互不重叠，
  拿这三条当约束，比猜坐标可靠得多。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import match
from .catalog import Augment, Catalog
from .ocr import OcrBox

# 卡名最长 9 个字（"升级：兹若特传送门"、"属性叠属性叠属性！"）。
# 定成 10 是给 OCR 多认出一个标点的余量：效果说明是 15~25 字，
# 差这么几个字不会把说明误当卡名，但卡名多读一个字就整张丢掉，代价不对称。
MIN_CHARS, MAX_CHARS = 2, 10
# 单个卡名不会超过屏宽的这个比例（实测约 8~11%）
MAX_WIDTH_RATIO = 0.24
# 实测：三张卡中心间距 ≈ 屏宽的 19%，卡名文字宽度 ≈ 屏宽的 6%
SLOT_SPACING = 0.194
NAME_WIDTH = 0.06

# 卡名在整张卡的中上部。实测（4K 原生像素、真实对局截图）：
# 卡名中心到卡顶边 ≈ 500px，相邻卡中心距 ≈ 715px，所以比例是 0.70。
# 为什么用"卡间距"而不是"卡名高度"当尺子：卡名框的高度是 OCR 出来的，
# 差 1px 乘以 12 就成了 12px 误差（三块底边一高一低）；卡间距是三个卡名中心
# 的坐标差，稳定得多，而且同样是纯比例、跟着 UI 缩放走。
NAME_CY_TO_CARD_TOP = 0.70
# 只有一张卡、量不出间距时的退路
CARD_TOP_IN_NAME_H = 12.0
# 卡宽约等于相邻卡中心距的 0.93；贴卡提示只占 0.86，留出缝隙免得三块连成一条。
TAG_W_IN_SPACING = 0.86


@dataclass
class Card:
    aug: Augment
    box: OcrBox
    score: float


def _compact(text: str) -> str:
    return "".join(text.split())


def _cluster_rows(hits: list[Card]) -> list[list[Card]]:
    """按 y 聚类。卡名高度接近，同一行的中心线不会差太多。"""
    rows: list[list[Card]] = []
    for h in sorted(hits, key=lambda d: d.box.cy):
        for row in rows:
            ref = row[0].box
            tol = max(10.0, min(ref.h, h.box.h) * 1.1)
            if abs(ref.cy - h.box.cy) <= tol:
                row.append(h)
                break
        else:
            rows.append([h])
    return rows


def _spread_ok(row: list[Card]) -> bool:
    """三张卡是等间距横排：中心点间距不该一大一小。"""
    if len(row) < 3:
        return True
    centers = sorted(c.box.cx for c in row)
    gaps = [b - a for a, b in zip(centers, centers[1:])]
    if not gaps or max(gaps) <= 0:
        return False
    return min(gaps) / max(gaps) >= 0.45


def _dedupe_by_slot(items: list[Card]) -> list[Card]:
    """同一张卡上的文字（卡名、上方的"类别"标签、下面的效果说明）cx 几乎重合，
    只留分最高的一条。

    为什么必须做：万一某个短语碰巧匹配上了强化表，它会白占一个名额，
    把真正的第三张卡挤到 [:3] 之外——表现就是"只认出两个"。
    """
    if len(items) < 2:
        return items
    xs = sorted(c.box.cx for c in items)
    gaps = [b - a for a, b in zip(xs, xs[1:]) if b - a > 0]
    # 卡间距是这里面最大的那个量级，取一半当"同一张卡"的判定半径：
    # 卡上的两段文字相距不会超过半个卡间距，两张真卡相距约一个卡间距。
    min_gap = 0.5 * max(gaps) if gaps else 0.0
    kept: list[Card] = []
    for c in sorted(items, key=lambda d: -d.score):
        if all(abs(c.box.cx - k.box.cx) >= min_gap for k in kept):
            kept.append(c)
    return kept


def card_top(card: Card, spacing: float | None = None) -> float:
    """这张卡的顶边在图里的 y。靠卡名反推，不需要标定。

    spacing = 相邻卡中心距（像素）。给了就用它当尺子，没给就退回"卡名高度 ×12"。
    """
    if spacing:
        return card.box.cy - NAME_CY_TO_CARD_TOP * spacing
    return card.box.y - CARD_TOP_IN_NAME_H * card.box.h


def tag_slots(cards: list[Card], img_w: int) -> list[tuple[float, float, int]]:
    """每张卡该把提示贴在哪儿：[(中心x, 卡顶y, 盒宽), ...]，按从左到右。

    卡间距优先用"这一帧真实量到的"，退不出来才用屏宽比例——三张卡的中心距
    在实战里会因 UI 缩放略变，用真值比用常量稳。
    """
    if not cards:
        return []
    ordered = sorted(cards, key=lambda d: d.box.cx)
    xs = [c.box.cx for c in ordered]
    gaps = [b - a for a, b in zip(xs, xs[1:]) if b - a > 0]
    spacing = sorted(gaps)[len(gaps) // 2] if gaps else img_w * SLOT_SPACING
    box_w = int(max(120.0, spacing * TAG_W_IN_SPACING))
    # 同一排三张卡的顶边在同一条线上，所以只取一个 y（取中位数）。
    tops = sorted(card_top(c, spacing) for c in ordered)
    top = tops[len(tops) // 2]
    return [(c.box.cx, top, box_w) for c in ordered]


def expected_rects(cards: list[Card], img_w: int, img_h: int) -> list[tuple[int, int, int, int]]:
    """已知认出了几张卡，推出缺的那张"大概在哪儿"，返回一串候选裁剪框。

    这一步解决的是最阴的那个 bug：整屏 OCR 是横着切成几条竖条分别识别的
    （见 ocr.recognize_frame），如果某张卡名正好压在两条竖条的切割线上，
    而且名字比重叠区还宽，那么左边那条丢掉尾字、右边那条丢掉首字，
    **两边都读不全**，这张卡就凭空消失了。按已知卡的间距反推位置、
    只把那一小块单独裁出来识别，就没有切割线这回事，字相对也更大。

    候选按"最可能的先试"排序，宽的放后面：名字被拆成两行时窄框会漏掉下半行。
    """
    if not cards or len(cards) >= 3:
        return []
    pts = sorted(((c.box.cx, c.box.cy) for c in cards), key=lambda p: p[0])
    cy = sum(p[1] for p in pts) / len(pts)
    cands: list[float] = []

    if len(pts) == 2:
        (x1, _), (x2, _) = pts
        d = x2 - x1
        # 两张隔得很远 → 它们是左右两张，缺的就是中间那张
        if d >= img_w * 0.30:
            cands.append((x1 + x2) / 2)
        # 不管哪种情况，缺的也可能是外侧那张
        cands.extend([x1 - d, x2 + d])
    else:
        # 只认出一张：卡组整体是居中的，缺的按卡间距往两边找
        cx = pts[0][0]
        d = img_w * SLOT_SPACING
        for k in (1, 2):
            cands.extend([cx - d * k, cx + d * k])

    w_narrow = max(160, int(img_w * (NAME_WIDTH * 2.2)))
    w_wide = max(260, int(img_w * (NAME_WIDTH * 2.8)))
    rects: list[tuple[int, int, int, int]] = []
    for cx in cands:
        if not (0 <= cx <= img_w):
            continue
        for bw, bh in ((w_narrow, int(img_h * 0.075)), (w_wide, int(img_h * 0.13))):
            x = int(max(0, min(img_w - bw, cx - bw / 2)))
            y = int(max(0, min(img_h - bh, cy - bh / 2)))
            rect = (x, y, bw, bh)
            if rect not in rects:
                rects.append(rect)
    return rects


def find_cards(boxes: list[OcrBox], catalog: Catalog, img_w: int, img_h: int) -> list[Card]:
    """返回 0~3 张卡，按屏幕从左到右排序。"""
    hits: list[Card] = []
    for b in boxes:
        text = _compact(b.text)
        if not (MIN_CHARS <= len(text) <= MAX_CHARS):
            continue
        if b.w > img_w * MAX_WIDTH_RATIO or b.h < 8:
            continue
        res = match.match_one(b.text, catalog)
        if res.confident and res.best is not None:
            hits.append(Card(res.best, b, res.score))
    if not hits:
        return []

    rows = _cluster_rows(hits)
    # 优先选"张数最多且在等间距上说得通"的那一行
    rows.sort(key=lambda r: (len(r), _spread_ok(r)), reverse=True)
    row = rows[0]

    # 同一条强化可能被 OCR 成两行（比如带"升级："前缀被切开），只留分高的
    uniq: dict[str, Card] = {}
    for c in sorted(row, key=lambda d: -d.score):
        uniq.setdefault(c.aug.api, c)
    picked = sorted(_dedupe_by_slot(list(uniq.values())), key=lambda d: d.box.cx)
    return picked[:3]
