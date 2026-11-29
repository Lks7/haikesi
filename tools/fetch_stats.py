"""抓取 op.gg 的每英雄强化表现数据，生成 data/augment_stats.json。

只取三样东西：
  performance  表现分（op.gg 自己的百分制，越高越强）
  popular      选取率（%）
  tier         op.gg 分档（0 最强）

用途：替换掉"按稀有度给基础分"的土办法。有了每英雄的真实表现分，
"该拿哪个"才不是凭感觉——同一个强化在不同英雄身上的分差可以很大。

用法：
    python tools/fetch_stats.py                  # 全部英雄
    python tools/fetch_stats.py --limit 30       # 只抓前 30 个（先试水）
    python tools/fetch_stats.py --only 266,103   # 指定英雄 id
"""

from __future__ import annotations

import json
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
API = "https://lol-api-champion.op.gg/api/contents/stats/champions/{cid}/aram-augments"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

RATE_LIMIT = 0.35


def get_json(url: str) -> dict:
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json", "Referer": "https://op.gg/"}
    )
    with urllib.request.urlopen(req, timeout=20, context=CTX) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    args = sys.argv[1:]
    only = None
    limit = None
    for i, a in enumerate(args):
        if a == "--only" and i + 1 < len(args):
            only = {int(x) for x in args[i + 1].split(",") if x.strip()}
        if a == "--limit" and i + 1 < len(args):
            limit = int(args[i + 1])

    aug = json.loads((DATA / "augments.json").read_text(encoding="utf-8"))
    champs = json.loads((DATA / "champions.json").read_text(encoding="utf-8"))["items"]

    id2api = {x["id"]: x["api"] for x in aug["items"] if x.get("id") is not None}
    id2name = {x["id"]: x["name"] for x in aug["items"]}

    targets = [(c["id"], key) for key, c in champs.items()]
    if only:
        targets = [(cid, k) for cid, k in targets if cid in only]
    targets.sort()
    if limit:
        targets = targets[:limit]

    stats: dict[str, dict] = {}
    unknown_ids: set[int] = set()
    failed: list[int] = []

    for n, (cid, key) in enumerate(targets, 1):
        try:
            data = get_json(API.format(cid=cid))
        except urllib.error.HTTPError as exc:
            failed.append(cid)
            print(f"[{n}/{len(targets)}] {key} HTTP {exc.code}，跳过")
            time.sleep(RATE_LIMIT)
            continue
        except Exception as exc:  # noqa: BLE001
            failed.append(cid)
            print(f"[{n}/{len(targets)}] {key} 失败：{exc}")
            time.sleep(RATE_LIMIT)
            continue

        bucket: dict[str, dict] = {}
        for row in data.get("data") or []:
            tier = row.get("tier")
            pop = row.get("popular") or 0
            # tier 5 / 选取率 0 是 op.gg 的"样本不足"占位，不是真实排名
            if not isinstance(tier, int) or tier >= 5 or pop <= 0:
                continue
            aid = row.get("id")
            api_name = id2api.get(aid)
            if not api_name:
                unknown_ids.add(aid)
                continue
            bucket[api_name] = {
                "tier": tier,
                "perf": row.get("performance"),
                "pop": pop,
            }
        stats[str(cid)] = bucket
        if n % 20 == 0 or n == len(targets):
            print(f"[{n}/{len(targets)}] 已抓 {key}，累计 {len(stats)} 个英雄")
        time.sleep(RATE_LIMIT)

    out = {
        "source": API,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "champions": stats,
    }
    (DATA / "augment_stats.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    # op.gg 有、目录里没有的 id：说明那条强化已上线但静态池还没更新。
    # 记下来，下次跑 fetch_data.py 会自动补进目录。
    if unknown_ids:
        (DATA / "augment_extra_ids.json").write_text(
            json.dumps({"ids": sorted(unknown_ids), "note": "等你跑一次 fetch_data.py 就会被并入目录"},
                       ensure_ascii=False, indent=1),
            encoding="utf-8",
        )

    total = sum(len(v) for v in stats.values())
    print(f"完成：{len(stats)} 个英雄 / {total} 条记录 -> data/augment_stats.json")
    if unknown_ids:
        preview = [f"{i}({id2name.get(i, '?')})" for i in list(unknown_ids)[:8]]
        print(f"警告：{len(unknown_ids)} 个 id 不在当前强化池里，已忽略：{preview}")
    if failed:
        print(f"失败 {len(failed)} 个：{failed[:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
