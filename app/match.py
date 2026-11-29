"""把 OCR 出来的脏文本，匹配回强化符文表里的唯一一条。

核心难点不是"识别率"，而是"识别错了还能不能对上"：
卡名一般 3–6 个汉字，OCR 常丢一个字或混一个形近字，
所以用编辑距离 + 字符集重合度做模糊匹配，并且要求"第一名明显领先第二名"，
宁可不给答案也不要给错答案——给错答案比不给更伤信任。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .catalog import Augment, Catalog, normalize

_RUN = re.compile(r"[\u4e00-\u9fff\w]{2,}")

ACCEPT_SCORE = 0.62
ACCEPT_MARGIN = 0.05


@dataclass
class Candidate:
    aug: Augment
    score: float


@dataclass
class MatchResult:
    raw_text: str
    query: str
    best: Augment | None
    score: float
    margin: float
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def confident(self) -> bool:
        return (
            self.best is not None
            and self.score >= ACCEPT_SCORE
            and self.margin >= ACCEPT_MARGIN
        )

    @property
    def reason(self) -> str:
        if self.best is None:
            return "没匹配到任何条目"
        if self.confident:
            return "匹配成功"
        if self.score < ACCEPT_SCORE:
            return f"相似度过低（{self.score:.2f}）"
        return f"与第二名太接近（差 {self.margin:.2f}），可能是形近字"


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _similarity(q: str, n: str) -> float:
    if q == n:
        return 1.0
    ratio = SequenceMatcher(None, q, n).ratio()
    jac = _jaccard(q, n)
    contain = 0.0
    if q and n and (q in n or n in q):
        short, long = (q, n) if len(q) <= len(n) else (n, q)
        if len(short) >= 2:
            contain = len(short) / len(long)
    return 0.6 * ratio + 0.25 * jac + 0.15 * contain


def _queries(raw_text: str) -> list[str]:
    """整段 + 每行 + 每个连续中文串，都能当查询，取最好的那个。"""
    out: list[str] = []
    whole = normalize(raw_text)
    if whole:
        out.append(whole)
    for run in _RUN.findall(normalize_keep_spaces(raw_text)):
        out.append(normalize(run))
    # 去重保序
    seen, uniq = set(), []
    for q in out:
        if q and q not in seen:
            seen.add(q)
            uniq.append(q)
    return uniq


def normalize_keep_spaces(text: str) -> str:
    return text.replace("\r", "\n")


MIN_QUERY_LEN = 3  # 两个字以下的中文串歧义太大（如「去质」vs「去质器」），一律不猜


def match_one(raw_text: str, catalog: Catalog, limit: int = 3) -> MatchResult:
    queries = [q for q in _queries(raw_text) if len(q) >= MIN_QUERY_LEN]
    if not queries:
        return MatchResult(raw_text, "", None, 0.0, 0.0, [])

    best_query = ""
    scored: list[tuple[float, Augment]] = []
    for q in queries:
        pool = []
        for aug in catalog.augments:
            s = _similarity(q, aug.norm)
            pool.append((s, aug))
        pool.sort(key=lambda x: -x[0])
        if not scored or pool[0][0] > scored[0][0]:
            scored = pool
            best_query = q

    top = scored[:limit]
    margin = top[0][0] - top[1][0] if len(top) > 1 else 1.0
    return MatchResult(
        raw_text=raw_text,
        query=best_query,
        best=top[0][1] if top else None,
        score=top[0][0] if top else 0.0,
        margin=margin,
        candidates=[Candidate(a, s) for s, a in top],
    )


def match_many(raw_texts: list[str], catalog: Catalog) -> list[MatchResult]:
    results = [match_one(t, catalog) for t in raw_texts]
    # 三张卡不可能重复，逐张去重：后出现的重复项降级为次优候选
    used: set[int] = set()
    for res in results:
        if res.best is not None and res.best.id in used:
            for cand in res.candidates[1:]:
                if cand.aug.id not in used:
                    res.best = cand.aug
                    res.score = cand.score
                    break
        if res.best is not None:
            used.add(res.best.id)
    return results
