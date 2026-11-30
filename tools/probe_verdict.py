"""定四档评价的分界：选了无敌 / 极其适配 / 能选 / 拉完了。

原来的"首推/次选/备选"只是相对排序，三张里最烂也可能被叫"次选"，
没有边界感。改成绝对档位后，必须先知道分数分布长什么样，
否则"无敌"会满屏出现，反而不稀奇。

跑法：.venv/Scripts/python.exe tools/probe_verdict.py
"""

from __future__ import annotations

import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import score  # noqa: E402
from app.catalog import Catalog  # noqa: E402


def main() -> int:
    cat = Catalog()
    stats = score.load_stats()
    gstats = score.load_global_stats()
    pool = cat.augments
    print(f"英雄 {len(cat.champions)}，强化池 {len(pool)}")

    if not stats:
        print("没有 augment_stats.json，先跑 tools/fetch_stats.py")
        return 1

    # 每个英雄把整池打一遍分，看百分位分布
    percents: list[float] = []
    for champ in list(cat.champions.values())[:60]:
        owned: list = []
        cmean = score._champion_mean(stats, champ)
        gmean = (gstats.get("__mean__") or {}).get("perf")
        offset = (cmean - gmean) if (cmean is not None and gmean is not None) else 0.0
        raw = score._percentiles(cat, champ, owned, stats, gstats, offset)
        for a in pool:
            r = score._raw_score(a, champ, owned, stats, gstats, offset)
            percents.append(score._percentile(raw, r))

    print(f"百分位：中位 {statistics.median(percents):.0f}，"
          f"90分位 {sorted(percents)[int(len(percents) * 0.9)]:.0f}，"
          f"最高 {max(percents):.0f}")

    for th in (88, 90, 92, 95, 97):
        share = sum(1 for p in percents if p >= th) / len(percents) * 100
        # 一轮三张里至少出现一张的概率
        trio = (1 - (1 - share / 100) ** 3) * 100
        print(f"  >={th:2d} 分：占全池 {share:4.1f}%  →  每轮三张里出现 {trio:4.1f}%")

    # 真实场景模拟：随机英雄随机抽三张，看四档各占多少
    random.seed(7)
    champs = list(cat.champions.values())
    picks: list[tuple] = []
    for _ in range(3000):
        champ = random.choice(champs)
        offered = random.sample(pool, 3)
        recs = score.recommend(offered, champ, [], catalog=cat)
        picks.extend(recs)

    print("\n抽 3000 轮 × 3 张的四档占比（阈值 95/80/50）：")
    for lo, hi, name in ((95, 101, "无敌"), (80, 95, "极其适配"), (50, 80, "能选"), (0, 50, "拉完了")):
        n = sum(1 for r in picks if lo <= r.score < hi)
        print(f"  {name:6s} {n / len(picks) * 100:5.1f}%")
    trio_best = sum(1 for i in range(0, len(picks), 3) if max(r.score for r in picks[i:i + 3]) >= 95)
    print(f"每轮至少一张无敌：{trio_best / (len(picks) / 3) * 100:.1f}%")

    # 判定只看本英雄：百分位 = 这张在"他全部强化里"的适配度排名。
    # 唯一额外条件是必须有本英雄实测，否则分数是全英雄均值推的，不配叫无敌。
    print("\n不同阈值下「无敌」的命中（只算有本英雄数据的卡）：")
    own = [r for r in picks if r.perf is not None]
    print(f"  有本英雄数据的卡占比 {len(own) / len(picks) * 100:.1f}%")
    for th in (93, 95, 97, 99):
        rate = sum(1 for r in own if r.score >= th) / len(picks) * 100
        print(f"  >={th} 分位：占全部卡 {rate:4.1f}%，每轮三张至少一张 {1 - (1 - rate / 100) ** 3 and (1 - (1 - rate / 100) ** 3) * 100:4.1f}%")

    print("\n按 recommend() 实际给出的结论统计：")
    for name in (score.VERDICT_INVINCIBLE, score.VERDICT_GREAT,
                 score.VERDICT_OK, score.VERDICT_BAD):
        n = sum(1 for r in picks if r.verdict == name)
        print(f"  {name:6s} {n / len(picks) * 100:5.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
