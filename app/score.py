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

RARITY_BASE = {"silver": 0.50, "gold": 0.62, "prismatic": 0.80, "event": 0.55, "special": 0.55}
TIER_BASE = {0: 1.00, 1: 0.85, 2: 0.70, 3: 0.55, 4: 0.40}

W_BASE, W_FIT, W_SYNERGY = 0.50, 0.30, 0.20

# 分数用"百分位"而不是绝对加权值：三张都不错时绝对分会挤在 45 分附近全是 C，
# 而玩家真正想知道的是"这张在这个英雄的所有强化里算什么水平"。
GRADE_S, GRADE_A, GRADE_B = 90.0, 75.0, 50.0

# op.gg 表现分大致落在 65~95，按经验区间归一化
PERF_LOW, PERF_HIGH = 68.0, 92.0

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

    @property
    def grade(self) -> str:
        if self.score >= GRADE_S:
            return "S"
        if self.score >= GRADE_A:
            return "A"
        if self.score >= GRADE_B:
            return "B"
        return "C"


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
    aug: Augment, champ: Champion | None, stats: dict, gstats: dict, offset: float = 0.0
) -> tuple[float, dict | None]:
    row = _row_for(stats, champ, aug)
    if row:
        return _base_score(aug, row), row
    g = gstats.get(aug.api)
    if g:
        # 全英雄均值要平移到这个英雄的尺度上：不同英雄的 perf 基准本身有高低，
        # 直接拿来用会让没有样本的条目系统性偏强。
        adj = {**g, "perf": float(g.get("perf") or 0) + offset}
        return _base_score(aug, adj) * 0.95, None
    return RARITY_BASE.get(aug.rarity, 0.5), None


def _raw_score(
    aug: Augment, champ: Champion | None, owned: list[Augment],
    stats: dict, gstats: dict, offset: float = 0.0,
) -> float:
    base, _ = _effective_base(aug, champ, stats, gstats, offset)
    fit = _fit_score(aug, champ)
    syn, _ = _synergy_score(aug, owned)
    return W_BASE * base + W_FIT * fit + W_SYNERGY * syn


def _percentiles(
    catalog: Catalog | None, champ: Champion | None, owned: list[Augment],
    stats: dict, gstats: dict, offset: float = 0.0,
) -> list[float]:
    """把这个英雄可选的全部强化都打一遍分，作为百分位基准。"""
    pool = catalog.augments if catalog and catalog.augments else []
    if not pool:
        return []
    return sorted(_raw_score(a, champ, owned, stats, gstats, offset) for a in pool)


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
    cmean = _champion_mean(stats, champ)
    gmean = (gstats.get("__mean__") or {}).get("perf")
    offset = (cmean - gmean) if (cmean is not None and gmean is not None) else 0.0
    sorted_raw = _percentiles(catalog, champ, owned, stats, gstats, offset)

    out: list[Recommendation] = []
    for aug in offered:
        row = _row_for(stats, champ, aug)
        g = gstats.get(aug.api)
        base, _ = _effective_base(aug, champ, stats, gstats, offset)
        fit = _fit_score(aug, champ)
        syn, notes = _synergy_score(aug, owned)
        raw = W_BASE * base + W_FIT * fit + W_SYNERGY * syn
        pct = _percentile(sorted_raw, raw) if sorted_raw else 50.0

        reasons = list(notes)
        if row:
            perf = row.get("perf")
            if isinstance(perf, (int, float)):
                reasons.append(f"本英雄表现分 {perf:.0f}")
            pop = row.get("pop")
            if isinstance(pop, (int, float)) and pop >= 2.0:
                reasons.append(f"热门选择（选取率 {pop:.1f}%）")
        elif g:
            reasons.append(f"本英雄样本不足，全英雄均值 {g.get('perf', 0):.0f}")
        elif champ is not None:
            reasons.append(f"缺 {champ.cn} 的实测数据，按{aug.rarity_cn}档估算")

        if fit >= 0.6 and champ is not None:
            reasons.append(f"契合{champ.cn}的{aug.tag_cn}需求")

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
    """
    ai = ai or {}
    out: list[dict] = []
    for i, r in enumerate(recs, 1):
        hot = r.grade in ("S", "A")
        out.append(
            {
                "text": f"{i}  {r.aug.name}　{r.score:.0f} · {r.grade}",
                "tone": "hot" if hot else "rec",
                "size": 15,
                "icon": r.aug.icon_path,
            }
        )
        if r.reasons:
            out.append({"text": "     " + "；".join(r.reasons[:2]), "tone": "reason", "size": 12})
        why = ai.get(r.aug.api)
        if why:
            out.append({"text": "     " + why, "tone": "ai", "size": 12})
    return out
