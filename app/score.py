"""推荐打分：给定英雄 + 已拿的强化 + 现在刷出的三张，排出该拿的顺序。

三段式，权重可解释：
  基础强度（50%）  优先用 op.gg 的本英雄真实表现分；没有数据才退回稀有度估算
  英雄契合（30%）  官方流派标签 vs 该英雄的职业需求
  协同（20%）      和已拿强化是否同路（同方向叠第三次开始递减）

分开算而不是一把梭的好处：推荐看起来不对时，能立刻定位是哪一段判断歪了。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import Augment, Catalog, Champion
from .config import DATA

from . import community  # noqa: E402  社区样本（别人打出来的局），补 op.gg 的空白
from . import local  # noqa: E402  本机实测样本，用来补 op.gg 的缺口

RARITY_BASE = {"silver": 0.50, "gold": 0.62, "prismatic": 0.80, "event": 0.55, "special": 0.55}
TIER_BASE = {0: 1.00, 1: 0.85, 2: 0.70, 3: 0.55, 4: 0.40}

W_BASE, W_FIT, W_SYNERGY = 0.50, 0.30, 0.20

# 分数用"百分位"而不是绝对加权值：三张都不错时绝对分会挤在 45 分附近全是 C，
# 而玩家真正想知道的是"这张在这个英雄的所有强化里算什么水平"。
GRADE_S, GRADE_A, GRADE_B = 90.0, 75.0, 50.0

# ---- 四档评价 ----
# 为什么不用"首推/次选/备选"：那只是相对排序，三张都烂时第二名照样叫"次选"，
# 玩家看不出"这张到底行不行"。改成绝对档位，每张卡自己承担一个结论。
#
# 判定只看"这个英雄自己的统计"：分数 = 这张强化在该英雄全部强化里的百分位，
# 也就是"对他有多适配"。每个英雄最适配的那批不一样，所以不掺任何全英雄均值——
# 全英雄强不强，跟这个英雄合不合手是两件事。
VERDICT_INVINCIBLE = "选了无敌"
VERDICT_GREAT = "极其适配"
VERDICT_OK = "能选"
VERDICT_BAD = "拉完了"

# 无敌 = 该英雄全池前 5%（每轮三张里出现一次约 13%，够稀有才配得上金光）。
# 但只给"有本英雄实测数据"的卡：没数据时分数是全英雄均值推的，
# 那时候说"这就是他最适配的"属于硬编。
INVINCIBLE_PCT = 95.0
GREAT_PCT = 78.0
OK_PCT = 30.0


# op.gg 表现分实际落在 66~97 之间（龙王身上最高 96.9、最低 66 左右）。
# 原来上限定在 92，等于把 92~97 这一整段"顶级区间"压成同一个 1.0——
# 叠角龙 96.9 和侵蚀 96.56 算出来一样高，谁排前面就全看 30% 的标签契合了。
PERF_LOW, PERF_HIGH = 64.0, 98.0

_STATS_CACHE: dict[str, dict] = {}


@dataclass
class Recommendation:
    aug: Augment
    score: float
    base: float
    fit: float
    synergy: float
    perf: float | None = None
    pop: float | None = None
    reasons: list[str] = field(default_factory=list)
    # evidence 是"数据是怎么来的"（样本够不够、用了什么均值），只给 AI 和日志看。
    # 界面上不显示：玩家要的是结论，不是统计口径。
    evidence: list[str] = field(default_factory=list)
    verdict: str = ""            # 四档评价，recommend() 里填

    @property
    def grade(self) -> str:
        if self.score >= GRADE_S:
            return "S"
        if self.score >= GRADE_A:
            return "A"
        if self.score >= GRADE_B:
            return "B"
        return "C"

    @property
    def invincible(self) -> bool:
        """金光只在"选了无敌"时亮，所以做成属性方便各处判断。"""
        return self.verdict == VERDICT_INVINCIBLE


def load_stats(data_dir: Path | None = None) -> dict[str, dict]:
    """返回 {champion_id: {api: {tier, perf, pop}}}，带缓存。"""
    path = Path(data_dir or DATA) / "augment_stats.json"
    if not path.exists():
        return {}
    key = str(path)
    if key in _STATS_CACHE:
        return _STATS_CACHE[key]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        data = raw.get("champions") or {}
    except Exception:  # noqa: BLE001
        data = {}
    _STATS_CACHE[key] = data
    return data


def load_global_stats(data_dir: Path | None = None) -> dict[str, dict]:
    """每个强化在全部英雄上的均值，用于补"这个英雄没有样本"的空缺。

    直接退回稀有度估算会让冷门英雄的推荐明显偏斜（缺数据的一律排后面），
    用全英雄均值当兜底，再打个 5% 折扣表示不确定，排序会稳得多。
    """
    path = Path(data_dir or DATA) / "augment_stats.json"
    key = f"global::{path}"
    if key in _STATS_CACHE:
        return _STATS_CACHE[key]
    data = load_stats(data_dir)
    acc: dict[str, list[float]] = {}
    tiers: dict[str, list[int]] = {}
    for bucket in data.values():
        for api, row in bucket.items():
            perf = row.get("perf")
            if isinstance(perf, (int, float)):
                acc.setdefault(api, []).append(float(perf))
            tier = row.get("tier")
            if isinstance(tier, int):
                tiers.setdefault(api, []).append(tier)
    out = {
        api: {
            "perf": sum(v) / len(v),
            "tier": round(sum(tiers.get(api, [2])) / len(tiers.get(api, [2]))),
            "samples": len(v),
        }
        for api, v in acc.items()
    }
    if out:
        out["__mean__"] = {"perf": sum(x["perf"] for x in out.values()) / len(out)}
    _STATS_CACHE[key] = out
    return out


def _champion_mean(stats: dict, champ: Champion | None) -> float | None:
    if champ is None:
        return None
    bucket = stats.get(str(champ.id)) or {}
    vals = [r["perf"] for r in bucket.values() if isinstance(r.get("perf"), (int, float))]
    return sum(vals) / len(vals) if vals else None


# ---------------------------------------------------------------- 强度尺子

_SCALE_CACHE: dict[str, tuple[float, float] | None] = {}
_MIN_SCALE_ROWS = 8


def champion_scale(champ: Champion | None, data_dir: Path | None = None) -> tuple[float, float] | None:
    """本英雄全部"有实测数据"的强化的 (均值, 标准差)。

    为什么要有这把尺子：百分位只回答"排第几"，回答不了"强多少"。
    op.gg 对一个英雄通常只覆盖 1/3 的强化（Xerath 94/286），池子里剩下
    那些没有样本的条目按稀有度估值、天然排在下面，于是任何一张有数据的卡
    都能轻松排进池子前 10%——"池子前 5%"这句话同时成立在真正的断层级强化
    （亮出你的剑，比本英雄平均高 24 分）和普普通通的好卡（珠光护手，高 2 分）。
    局末要说"这局胡没胡"，需要一个能跨英雄比大小的量，所以用"比本英雄
    平均值高几分 / 几个标准差"。
    """
    if champ is None:
        return None
    path = Path(data_dir or DATA) / "augment_stats.json"
    key = f"{path}::{champ.id}"
    if key in _SCALE_CACHE:
        return _SCALE_CACHE[key]
    stats = load_stats(data_dir)
    vals = [
        float(r["perf"])
        for r in (stats.get(str(champ.id)) or {}).values()
        if isinstance(r.get("perf"), (int, float))
    ]
    got: tuple[float, float] | None = None
    if len(vals) >= _MIN_SCALE_ROWS:
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        got = (mean, var ** 0.5 or 1.0)
    _SCALE_CACHE[key] = got
    return got


def strength(
    champ: Champion | None, aug: Augment, data_dir: Path | None = None
) -> tuple[float, float] | None:
    """这张强化"比本英雄平均强多少" → (分差, 标准差倍数)。没实测返回 None。

    分差是给人看的（"高 24 分"），标准差倍数是给程序判定用的（跨英雄可比）。
    """
    row = _row_for(load_stats(data_dir), champ, aug)
    perf = row.get("perf") if row else None
    if not isinstance(perf, (int, float)):
        return None
    scale = champion_scale(champ, data_dir)
    if scale is None:
        return None
    mean, sd = scale
    return float(perf) - mean, (float(perf) - mean) / sd


def _row_for(stats: dict[str, dict], champ: Champion | None, aug: Augment) -> dict | None:
    if champ is None:
        return None
    bucket = stats.get(str(champ.id)) or {}
    return bucket.get(aug.api)


def _base_score(aug: Augment, row: dict | None) -> float:
    if not row:
        return RARITY_BASE.get(aug.rarity, 0.5)
    perf = row.get("perf")
    tier = row.get("tier")
    # tier 是全局梯队，perf 才是"这个英雄身上"的表现，所以 perf 权重更高
    tier_part = TIER_BASE.get(tier, 0.5) if isinstance(tier, int) else 0.5
    if isinstance(perf, (int, float)):
        perf_part = max(0.0, min(1.0, (float(perf) - PERF_LOW) / (PERF_HIGH - PERF_LOW)))
        return 0.75 * perf_part + 0.25 * tier_part
    return tier_part


def _fit_score(aug: Augment, champ: Champion | None) -> float:
    if champ is None:
        return 0.5
    needs = champ.needs()
    if not needs or not aug.tags:
        return 0.5
    total = sum(sorted(needs.values(), reverse=True)[:3]) or 1.0
    got = sum(needs.get(t, 0.0) for t in aug.tags)
    if got <= 0:
        return 0.5  # 通用/常规类标签，谈不上契合也谈不上不契合
    return max(0.0, min(1.0, got / total))


def _synergy_score(aug: Augment, owned: list[Augment]) -> tuple[float, list[str]]:
    if not owned:
        return 0.4, []
    overlap = [o for o in owned if set(aug.tags) & set(o.tags)]
    if not overlap:
        return 0.25, []
    score = min(1.0, 0.45 + 0.2 * len(overlap))
    notes = [f"与已拿的「{overlap[0].name}」同走{aug.tag_cn}路线"]
    same_dir = sum(1 for o in owned if set(aug.tags) == set(o.tags))
    if same_dir >= 2:
        score *= 0.75
        notes.append("同方向已叠两层，边际收益下降")
    return score, notes


def _effective_base(
    aug: Augment,
    champ: Champion | None,
    stats: dict,
    gstats: dict,
    offset: float = 0.0,
    ldata: dict | None = None,
    lwr: float | None = None,
) -> tuple[float, dict | None]:
    """基础强度。第三层数据是"你自己打出来的局"，只在样本够时轻轻推一把。"""
    row = _row_for(stats, champ, aug)
    lrow = local.row(ldata, champ.id, aug.api) if (ldata and champ is not None) else None

    if row:
        base = _base_score(aug, row)
        perf = row.get("perf")
        if isinstance(perf, (int, float)) and lrow:
            # 有 op.gg 数据时，本机胜率只做小幅修正（权重封顶 35%）
            mixed, w = local.blend(float(perf), lrow, lwr)
            if w > 0:
                base = _base_score(aug, {**row, "perf": mixed})
        return _apply_community(base, champ, aug), row

    g = gstats.get(aug.api)
    if g:
        # 全英雄均值要平移到这个英雄的尺度上：不同英雄的 perf 基准本身有高低，
        # 直接拿来用会让没有样本的条目系统性偏强。
        adj = {**g, "perf": float(g.get("perf") or 0) + offset}
        base = _base_score(aug, adj) * 0.95
    else:
        base = RARITY_BASE.get(aug.rarity, 0.5)

    if lrow:
        # 没有 op.gg 数据、只有本机样本：这才是"自己补数据"真正有价值的地方。
        # 池均值按 78 分算，胜率偏差换算成 0~1 的强度，再按样本量混合。
        wr = lrow["wins"] / lrow["picks"]
        center = lwr if lwr is not None else 0.5
        perf_local = 78.0 + (wr - center) * 100 * 0.6
        base_local = max(0.0, min(1.0, (perf_local - PERF_LOW) / (PERF_HIGH - PERF_LOW)))
        w = local.weight(lrow["picks"])
        base = base * (1 - w) + base_local * w
    return _apply_community(base, champ, aug), None


def _apply_community(base: float, champ: Champion | None, aug: Augment) -> float:
    """社区样本：别人打出来的胜率，按样本量轻轻混进来。

    放在最后而不是替代 op.gg：op.gg 是几万局的聚合，社区是几十到几百局，
    后者只该在"op.gg 没有这个英雄的这条强化"时补位，以及做小幅修正。
    """
    if champ is None:
        return base
    hit = community.perf_for(champ.key, aug.api)
    if not hit:
        return base
    perf, picks = hit
    w = community.weight(picks)
    if w <= 0:
        return base
    scaled = max(0.0, min(1.0, (perf - PERF_LOW) / (PERF_HIGH - PERF_LOW)))
    return base * (1 - w) + scaled * w


def _raw_score(
    aug: Augment,
    champ: Champion | None,
    owned: list[Augment],
    stats: dict,
    gstats: dict,
    offset: float = 0.0,
    ldata: dict | None = None,
    lwr: float | None = None,
) -> float:
    base, row = _effective_base(aug, champ, stats, gstats, offset, ldata, lwr)
    fit = _fit_score(aug, champ)
    syn, _ = _synergy_score(aug, owned)
    if row is not None:
        # 有本英雄实测：分数只认实测表现。
        #
        # 为什么不让"契合"参与：它只看官方标签猜，是估算不是数据。叠角龙在龙王身上
        # op.gg 表现分 96.9（全池第一），但官方只给了 utility 一个标签，按原来 30%
        # 的权重一压，百分位直接掉到 34/286，永远拿不到"无敌"——而玩家凭直觉就知道
        # "获得技能永久层数多 75%" 对靠叠层的龙王意味着什么。
        # 协同仍然加分：它是"你已经拿了什么"的确定信息，不是猜的。
        return base + 0.03 * syn
    return W_BASE * base + W_FIT * fit + W_SYNERGY * syn


def _percentiles(
    catalog: Catalog | None,
    champ: Champion | None,
    owned: list[Augment],
    stats: dict,
    gstats: dict,
    offset: float = 0.0,
    ldata: dict | None = None,
    lwr: float | None = None,
) -> list[float]:
    """把这个英雄可选的全部强化都打一遍分，作为百分位基准。"""
    pool = catalog.augments if catalog and catalog.augments else []
    if not pool:
        return []
    return sorted(
        _raw_score(a, champ, owned, stats, gstats, offset, ldata, lwr) for a in pool
    )


def _percentile(sorted_raw: list[float], value: float) -> float:
    if not sorted_raw:
        return 50.0
    lo, hi = 0, len(sorted_raw)
    while lo < hi:
        mid = (lo + hi) // 2
        if sorted_raw[mid] < value:
            lo = mid + 1
        else:
            hi = mid
    return lo / len(sorted_raw) * 100


def _verdict(pct: float, has_own_data: bool) -> str:
    """把百分位压成一个结论词。

    百分位本身就是"这张强化对这个英雄有多适配"——池子是这一个英雄的全部强化，
    所以 95 分位 = 他最适配的那一小批。每个英雄的这批都不一样，这正是要的。

    has_own_data=False 时封顶"极其适配"：没有本英雄样本时，分数是用全英雄均值
    平移推出来的，方向大致对但没有实测支撑，不能拿来说"这就是他最适配的"。
    """
    if pct >= INVINCIBLE_PCT and has_own_data:
        return VERDICT_INVINCIBLE
    if pct >= GREAT_PCT:
        return VERDICT_GREAT
    if pct >= OK_PCT:
        return VERDICT_OK
    return VERDICT_BAD


def recommend(
    offered: list[Augment],
    champ: Champion | None,
    owned: list[Augment] | None = None,
    catalog: Catalog | None = None,
    data_dir: Path | None = None,
) -> list[Recommendation]:
    owned = owned or []
    stats = load_stats(data_dir)
    gstats = load_global_stats(data_dir)
    # 本机样本：局末自动累加，样本够（≥ local.MIN_PICKS）才会真的影响分数
    ldata = local.load(data_dir)
    lwr = local.win_rate(ldata)
    cmean = _champion_mean(stats, champ)
    gmean = (gstats.get("__mean__") or {}).get("perf")
    offset = (cmean - gmean) if (cmean is not None and gmean is not None) else 0.0
    sorted_raw = _percentiles(catalog, champ, owned, stats, gstats, offset, ldata, lwr)

    out: list[Recommendation] = []
    for aug in offered:
        row = _row_for(stats, champ, aug)
        g = gstats.get(aug.api)
        base, row = _effective_base(aug, champ, stats, gstats, offset, ldata, lwr)
        fit = _fit_score(aug, champ)
        syn, notes = _synergy_score(aug, owned)
        # 必须和 _percentiles 用同一个公式，否则"分数"和"排名基准"两套算法，
        # 会出现"第 15 名却显示 79 分"这种事（之前就是这么错的）。
        raw = _raw_score(aug, champ, owned, stats, gstats, offset, ldata, lwr)
        pct = _percentile(sorted_raw, raw) if sorted_raw else 50.0

        # 理由要能直接回答"凭什么"。原来只在"契合度够高"时补一句话，
        # 其余情况整行空着，玩家只看到一个 57 分——既不知道 57 是什么，
        # 也不知道为什么它排在另外两张前面。
        # 现在按数据来源给一句定量的话，再说契合，最后才是协同备注。
        reasons: list[str] = []
        perf_val = row.get("perf") if row else None
        baseline = cmean if cmean is not None else None
        if isinstance(perf_val, (int, float)) and baseline is not None:
            d = float(perf_val) - baseline
            # 不带英雄名：标题那行已经写了是谁，这里重复一遍会把理由挤成两行
            if d >= 6:
                reasons.append(f"实测比本英雄平均高 {d:.0f} 分")
            elif d >= 2:
                reasons.append(f"实测略高，+{d:.0f} 分")
            elif d <= -6:
                reasons.append(f"实测比本英雄平均低 {abs(d):.0f} 分")
            elif d <= -2:
                reasons.append(f"实测略低，{d:.0f} 分")
            else:
                reasons.append("实测和平均持平，看契合")
        elif g:
            reasons.append("这英雄少人拿，按全服均值估")
        elif champ is not None:
            reasons.append(f"全服都没数据，按{aug.rarity_cn}档估")

        if fit >= 0.6 and champ is not None:
            reasons.append(f"契合{aug.tag_cn}需求")
        reasons.extend(notes)
        evidence: list[str] = []
        if row:
            perf = row.get("perf")
            if isinstance(perf, (int, float)):
                evidence.append(f"本英雄表现分 {perf:.0f}")
            pop = row.get("pop")
            if isinstance(pop, (int, float)) and pop >= 2.0:
                evidence.append(f"选取率 {pop:.1f}%")
        elif g:
            # "样本不足"太容易读成"程序坏了"。真实含义是：这英雄玩这张的人太少，
            # op.gg 够不到收录门槛（tier 5 / 选取率 0 是它的占位），所以退回全英雄均值。
            evidence.append(f"这英雄少有人拿它，按全英雄均值 {g.get('perf', 0):.0f} 估")
        elif champ is not None:
            evidence.append(f"全服都没有它的数据，按{aug.rarity_cn}档估")

        if champ is not None:
            lrow = local.row(ldata, champ.id, aug.api)
            if lrow:
                evidence.append(f"本机 {lrow['picks']} 次拿了它，赢 {lrow['wins']} 次")

        out.append(
            Recommendation(
                aug=aug,
                score=round(pct, 1),
                base=round(base, 3),
                fit=round(fit, 3),
                synergy=round(syn, 3),
                perf=row.get("perf") if row else None,
                pop=row.get("pop") if row else None,
                reasons=reasons,
                evidence=evidence,
                verdict=_verdict(pct, row is not None),
            )
        )

    out.sort(key=lambda r: -r.score)
    return out


def format_lines(recs: list[Recommendation]) -> list[str]:
    lines = []
    for i, r in enumerate(recs, 1):
        head = f"{i}. [{r.grade}] {r.aug.name}（{r.aug.rarity_cn}）  {r.score:.0f}分"
        lines.append(head)
        if r.reasons:
            lines.append(f"     {'；'.join(r.reasons[:3])}")
    return lines


def format_panel_lines(recs: list[Recommendation], ai: dict[str, str] | None = None) -> list[dict]:
    """浮窗用的结构化行：不带颜色，只带语义（tone），配色交给渲染层。

    ai 给 {强化api: 一句话解释} 时，会挂到对应条目下面；没到货就只显示数据理由，
    这样 AI 慢或失败都不影响主内容出来。

    理由一行最多两条，用" · "隔开：分号在窄屏上容易被看成句子的一部分，
    圆点更像并列关系，扫一眼就知道是"两个独立的依据"。
    """
    ai = ai or {}
    out: list[dict] = []
    for r in recs:
        out.append(
            {
                "text": f"{r.verdict}　{r.aug.name}",
                "tone": VERDICT_TONE.get(r.verdict, "rec"),
                "size": 15,
                "icon": r.aug.icon_path,
            }
        )
        # 分数单开一行：混在结论词后面当 15 号白字，三块并排时根本比不出大小。
        # 金色 + 加粗 + 大字号，视觉上先看到分，再回头看理由。
        out.append({"text": f"{r.score:.0f} 分", "tone": "score", "size": 21, "bold": True})
        if r.reasons:
            out.append({"text": "     " + " · ".join(r.reasons[:2]), "tone": "reason", "size": 12})
        why = ai.get(r.aug.api)
        if why:
            out.append({"text": "     " + why, "tone": "ai", "size": 12})
    return out


RANK_CN = {1: "首推", 2: "次选", 3: "备选"}   # 已停用：保留只为老代码/老日志可读

# 档位 -> 渲染层的语义色。金 = 无敌（还会额外加光晕），青 = 很合适，
# 白 = 能用，暗灰 = 别拿。
VERDICT_TONE = {
    VERDICT_INVINCIBLE: "win",
    VERDICT_GREAT: "great",
    VERDICT_OK: "ok",
    VERDICT_BAD: "bad",
}

# 没有 AI、也算不出契合/协同时的兜底第三行。必须是人话——
# "本英雄样本不足"那种统计口径玩家看不懂，也没法据此做决定。
# 带上流派标签，否则三块会显示完全相同的句子，看着像复制粘贴。
VERDICT_FALLBACK = {
    VERDICT_INVINCIBLE: "刷到就直接锁它",
    VERDICT_GREAT: "这个{tag}正好补你的短板",
    VERDICT_OK: "{tag}路线，能用但不是最优",
    VERDICT_BAD: "{tag}路线，能不拿就不拿",
}


def format_tag_lines(rec: Recommendation, ai: str | None = None, width_hint: int = 0) -> list[dict]:
    """贴在某一张卡上方的那几行。

    空间只有一张卡那么宽（4K 上约 615px），所以只放三件事：
      结论词 + 卡名、分数、一句最短的理由。
    第一行不是"首推/次选"——三张牌都烂时"次选"照样是错的，改成绝对结论词
    （选了无敌 / 极其适配 / 能选 / 拉完了），每张卡自己承担一个结论。
    理由优先用 AI 那句话（人对人话更容易信），没有 AI 就用契合/协同，
    再没有就用档位自带的兜底句，保证三块内容行数一致、看着整齐。
    """
    invincible = rec.invincible
    out: list[dict] = [
        {
            "text": f"{rec.verdict}　{rec.aug.name}",
            "tone": VERDICT_TONE.get(rec.verdict, "rec"),
            "size": 16 if invincible else 15,
        }
    ]

    # 分数独占一行、金色加粗放大：贴卡块只有一张卡那么宽，这行是唯一
    # "不用读字就能比大小"的地方，比塞在理由里当 12 号小字有用得多。
    # 数据不足直接标在分数后面——单开一行会把三块撑高，底边虽然齐，
    # 顶边就跟着参差不齐了。
    mark = "（估算）" if rec.perf is None else ""
    out.append(
        {"text": f"{rec.score:.0f} 分{mark}", "tone": "score", "size": 23, "bold": True}
    )

    why = _brief_reason(rec, ai, width_hint)
    out.append({"text": why, "tone": "ai" if ai else "faint", "size": 12})
    return out


def _brief_reason(rec: Recommendation, ai: str | None, width_hint: int) -> str:
    """一句话理由，按可用宽度截断。宁可断在标点处，也别把句子截成半个词。"""
    # 4K/615px 下 12 号字一行约 20 个汉字；按宽度换算，最少给 10 个字
    cols = max(10, int(width_hint / 30)) if width_hint else 16
    limit = cols * 2          # 允许折两行
    text = (ai or "").strip()
    if not text:
        # 数据口径（样本够不够、用了哪个均值）不进界面，只给 AI 和日志看。
        # 这里挑最像"人话"的那条：契合 > 协同，都没有就用档位兜底句。
        pool = [r for r in rec.reasons if "契合" in r] or rec.reasons
        if pool:
            text = pool[0]
        else:
            tpl = VERDICT_FALLBACK.get(rec.verdict, "")
            text = tpl.format(tag=rec.aug.tag_cn or "这条") if "{tag}" in tpl else tpl
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("，", "；", "。", "、", " "):
        if sep in cut[limit // 2:]:
            return cut[: cut.rfind(sep)]
    return cut + "…"
