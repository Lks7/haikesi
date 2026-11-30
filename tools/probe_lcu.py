"""检查本机客户端能不能读（局末评价的数据源）。

不用进对局也能跑：只要英雄联盟客户端开着就行。它会告诉你
  1. 有没有找到 lockfile
  2. 认证能不能过（端口 / 令牌是否还有效）
  3. 当前客户端阶段（大厅 / 选人 / 对局中 / 结算）
  4. 如果正好在结算界面，把结算数据的顶层字段名打出来

第 4 条最有用：各版本字段名换过好几次，真实结构以这里打出来的为准。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import lcu  # noqa: E402


def main() -> int:
    creds = lcu.find()
    if creds is None:
        print("没找到客户端 lockfile。")
        print("  先确认英雄联盟客户端已启动；国服 WeGame 版请确认路径在常见位置，")
        print("  或者设环境变量 LCU_LOCKFILE 指向 lockfile（例如 D:/WeGameApps/英雄联盟/lockfile）。")
        return 1

    masked = creds.token[:4] + "…" + creds.token[-2:]
    print(f"找到客户端：端口 {creds.port}，令牌 {masked}")

    try:
        phase = lcu.request(creds, "/lol-gameflow/v1/gameflow-phase")
    except lcu.LcuDown as exc:
        print(f"连不上：{exc}")
        print("  客户端可能已经关了，或者 lockfile 是上次残留的（重启客户端会重写）。")
        return 1
    print(f"客户端阶段：{phase}")

    raw, why = lcu.fetch_postgame(creds)
    if raw is None:
        print(f"暂时没有结算数据：{why}")
        print("  这很正常——只有刚打完一局、停在结算界面时才拿得到。")
        return 0

    print(f"拿到结算数据，顶层字段：{', '.join(list(raw)[:14])}")
    players = raw.get("players") or raw.get("participants") or []
    if isinstance(players, list) and players and isinstance(players[0], dict):
        p = players[0]
        print(f"玩家字段：{', '.join(list(p)[:18])}")
        for key in p:
            if "augment" in str(key).lower():
                print(f"  强化字段 {key} = {json.dumps(p[key], ensure_ascii=False)[:300]}")
        for key in p:
            if "item" in str(key).lower():
                print(f"  装备字段 {key} = {json.dumps(p[key], ensure_ascii=False)[:200]}")
        if not any("augment" in str(k).lower() for k in p):
            print("  ⚠ 玩家对象里没有 augment 字段：这局评价会降级为「按装备估」")
    print("原始数据已由主程序在局末自动存到 data/debug/eog_*.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
