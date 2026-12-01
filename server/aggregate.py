#!/usr/bin/env python3
"""手动跑一次聚合：把库里收到的对局压成 public/community.json。

服务进程本身每 15 分钟会自动跑（有脏数据才跑），这个脚本是给"想立刻看结果"
和"排查口径"用的：

    python3 server/aggregate.py                       # 默认 server/public + server/state/aram.db
    python3 server/aggregate.py --min-picks 50        # 提高门槛看看还剩多少
    python3 server/aggregate.py --stats               # 只打印各版本收了多少局

为什么门槛是 30：
  一个强化在一个英雄上 30 次选择，胜率的标准误约 9%，还只能看出大方向；
  低于这个数发给客户端，等于把几个人的运气写进推荐里。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

try:
    from . import db
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import db  # type: ignore[no-redef]


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="生成社区统计 community.json")
    ap.add_argument("--public", default=str(here / "public"))
    ap.add_argument("--db", default=str(here / "state" / "aram.db"))
    ap.add_argument("--patch", default="", help="默认取 manifest 里的 patch")
    ap.add_argument("--min-picks", type=int, default=0)
    ap.add_argument("--min-picks-global", type=int, default=0)
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args(argv)

    public, db_path = Path(args.public), Path(args.db)
    if not db_path.exists():
        print(f"数据库还不存在：{db_path}（还没人上传过）", file=sys.stderr)
        return 1

    cfg = {}
    cfg_path = here / "config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cfg = {}

    patch = args.patch
    if not patch:
        mf = public / "manifest.json"
        if mf.exists():
            patch = str(json.loads(mf.read_text(encoding="utf-8")).get("patch") or "")
    if not patch:
        print("不知道当前版本：先跑 publish.py 或传 --patch", file=sys.stderr)
        return 1

    conn = db.connect(db_path)
    try:
        if args.stats:
            print("各版本：")
            for row in db.patches(conn):
                print(f"  {row['patch']:<10} {row['games']:>6} 局  {row['picks']:>8} 条样本")
            return 0
        data = db.aggregate(
            conn,
            patch,
            args.min_picks or int(cfg.get("min_picks", 30)),
            args.min_picks_global or int(cfg.get("min_picks_global", 200)),
        )
    finally:
        conn.close()

    out = public / "community.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out)

    champs = {k: v for k, v in data["champions"].items() if k != "__global__"}
    augs = sum(len(v) for v in champs.values())
    print(f"patch {patch}：{data['games']} 局 / {data['picks']} 条样本 / "
          f"{len(champs)} 个英雄 / {augs} 个组合达标"
          f"（门槛 {data['min_picks']}）")
    print(f"已写 {out}（{out.stat().st_size / 1024:.1f} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
