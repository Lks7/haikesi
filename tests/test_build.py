"""出装解析的离线回归：拿缓存里的真实页面跑一遍，确认三段式还能解出来。

页面改版是这类抓取最容易坏的地方，而且坏得很安静——解析器会返回空字典，
上层只表现为"没有出装建议"。所以这里断言的是"结构还在"，不是具体某件装备。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from app.build import BuildIndex  # noqa: E402
from fetch_builds import parse_build  # noqa: E402

CACHE = ROOT / "data" / "raw" / "build_cache"


def main() -> int:
    pages = sorted(CACHE.glob("*.html"))
    if not pages:
        print("没有缓存页面，先跑 tools/fetch_builds.py")
        return 2

    ok = bad = 0
    empty: list[str] = []
    for page in pages[:20]:
        parsed = parse_build(page.read_text(encoding="utf-8"))
        got = {k: len(v) for k, v in parsed.items()}
        if got["core"] == 0:
            empty.append(page.stem)
            bad += 1
            continue
        # 每条路线都必须是"有 id 有名字"的完整条目
        for slot, routes in parsed.items():
            for route in routes:
                for item in route:
                    if not item["id"] or not item["name"]:
                        bad += 1
                        print(f"  {page.stem} {slot} 有条目不完整：{item}")
        ok += 1

    print(f"页面 {len(pages)} 个，抽查 20 个：{ok} 正常 / {bad} 异常")
    if empty:
        print(f"核心装备解析为空：{', '.join(empty[:6])}")

    idx = BuildIndex()
    if len(idx):
        first = idx._by_api[sorted(idx._by_api)[0]]
        print(f"出装库 {len(idx)} 个英雄，样例 {first.cn}：{' → '.join(i.name for i in first.core[0])}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
