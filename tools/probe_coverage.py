"""看 op.gg 数据覆盖率：一个英雄到底有多少条强化是有实测样本的。

用户看到"本英雄样本不足"时，最想知道的是"缺多少、是不是普遍现象"。
这个探针把 data/augment_stats.json 摊开统计，顺便按英雄列一下最缺的。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.catalog import Catalog  # noqa: E402
from app.config import DATA  # noqa: E402


def main() -> int:
    path = Path(DATA) / "augment_stats.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    champs = raw.get("champions") or {}
    cat = Catalog()
    total_augs = len(cat.augments)

    counts = [len(v) for v in champs.values()]
    print(f"数据文件：{path.name}  生成时间标记：{raw.get('fetched_at', '未记录')}")
    print(f"强化总数 {total_augs}，英雄数 {len(champs)}，样本组合 {sum(counts)}")
    if counts:
        print(
            f"每个英雄有样本的强化数：最少 {min(counts)} / 中位 {statistics.median(counts):.0f}"
            f" / 最多 {max(counts)}"
        )
        print(f"覆盖率中位 {statistics.median(counts) / total_augs * 100:.1f}%")

    # 哪些强化最常"没样本"：统计它在多少个英雄上出现过
    seen: dict[str, int] = {}
    for bucket in champs.values():
        for api in bucket:
            seen[api] = seen.get(api, 0) + 1
    missing = [(a.api, a.name, seen.get(a.api, 0)) for a in cat.augments if seen.get(a.api, 0) == 0]
    rare = sorted(((a.name, seen.get(a.api, 0)) for a in cat.augments if seen.get(a.api, 0) > 0),
                  key=lambda t: t[1])[:12]
    print(f"\n全英雄都没样本的强化：{len(missing)} 条")
    for api, name, _ in missing[:8]:
        print(f"   - {name}  ({api})")
    print("\n样本最少的强化（出现在几个英雄上）：")
    for name, n in rare:
        print(f"   {n:3d} 个英雄  {name}")

    # 抽两个英雄看具体缺哪张
    for cid in list(champs)[:2]:
        bucket = champs[cid]
        name = next((c.cn for c in cat.champions.values() if str(c.id) == cid), cid)
        print(f"\n英雄 {name}（id={cid}）有样本 {len(bucket)} 条，缺 {total_augs - len(bucket)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
