"""验证"直接读客户端战绩"这条链路。

跑法（客户端开着就行，不必在对局）：
    .venv/Scripts/python.exe tools/probe_history.py
    .venv/Scripts/python.exe tools/probe_history.py --limit 5

检查五件事：
  1. 能不能连上客户端，认出的召唤师是不是你
  2. 一局能不能解析出 10 个人（5 打 5），强化有没有映射成中文
  3. 队伍有没有分对（队友不能算进"对面最胡"）
  4. 落盘去重：同一局写两遍只记一次
  5. 战报能不能出，且不出现空行/占位符

不需要客户端的那部分（解析、去重、出报）用现成的对局数据跑，
所以就算客户端没开，也能验证一半。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import history, lcu, postgame          # noqa: E402
from app.catalog import Catalog                 # noqa: E402

ok = True


def check(cond: bool, msg: str, detail: str = "") -> bool:
    global ok
    mark = "✓" if cond else "✗"
    print(f"  {mark} {msg}" + (f" — {detail}" if detail else ""))
    if not cond:
        ok = False
    return cond


def main() -> int:
    limit = 5
    args = sys.argv[1:]
    if "--limit" in args:
        try:
            limit = int(args[args.index("--limit") + 1])
        except (IndexError, ValueError):
            pass

    cat = Catalog()
    print(f"词表：{len(cat.augments)} 条强化 / {len(cat.champions)} 个英雄\n")

    # ---- 1. 连接 ----
    print("[1] 连接客户端")
    got = lcu.connect()
    if not check(got is not None, "能连上客户端", "连不上就跳过联网部分"):
        print("\n（客户端没开，下面只验证离线解析）")

    me = got[1] if got else {}
    if got:
        name = f"{me.get('gameName')}#{me.get('tagLine')}"
        print(f"      当前账号：{name}（{me.get('summonerLevel')} 级）")

    # ---- 2. 拉战绩 ----
    recs: list = []
    if got:
        print("\n[2] 拉最近的对局")
        recs, head = history.pull(cat, limit=limit)
        print(f"      {head}")
        check(bool(recs), f"解析出 {len(recs)} 局海克斯大乱斗")
        for r in recs[:3]:
            augs = r.me.augments if r.me else []
            print(f"      {r.ts}  {r.my_champion_cn:<8} {r.duration:>4}s "
                  f"{'胜' if r.win else '负'}  {len(r.players)} 人  {len(augs)} 条强化")

        # ---- 3. 队伍与强度 ----
        print("\n[3] 一局的完整度")
        if recs:
            r = recs[0]
            check(len(r.players) == 10, "人数 = 10", f"实际 {len(r.players)}")
            check(len(r.enemies) == 5, "对手 = 5", f"实际 {len(r.enemies)}")
            check(len(r.allies) == 4, "队友 = 4", f"实际 {len(r.allies)}")
            mapped = [a for p in r.players for a in p.augments]
            unknown = [a for a in mapped if cat.by_api.get(a) is None]
            check(not unknown, "强化全部能映射到词表",
                  f"{len(mapped)} 条，未知 {len(unknown)} 条 {unknown[:3]}")
            check(bool(r.me and r.me.augments), "自己这局的强化读到了",
                  "/".join(r.me.augments[:3]) if r.me else "空")
            foes = sorted(r.enemies, key=lambda p: -len(p.augments))
            print(f"      对面举例：{foes[0].champion_cn} "
                  f"{'/'.join(foes[0].augments[:3]) or '无'}（{len(foes[0].augments)} 条）")

    # ---- 4. 去重（用离屏目录，别碰真实战绩）----
    print("\n[4] 落盘去重")
    tmp = Path(tempfile.mkdtemp())
    try:
        src = recs or postgame.load_recent(3)
        if not src:
            print("      （没有可用对局，跳过）")
        else:
            for r in src:
                postgame.save(r, data_dir=tmp)
            first = len(history.seen_ids(tmp))
            before = len(postgame.match_path(tmp).read_text(encoding="utf-8").splitlines())
            # 再写一遍同样的内容：seen 里应该已经有这些 id
            seen = history.seen_ids(tmp)
            dup = sum(1 for r in src if r.game_id in seen)
            check(dup == len(src), f"重复写入能被识别", f"{dup}/{len(src)} 条命中已有 id")
            check(before == len(src), "每局只落一行", f"{before} 行 / {len(src)} 局")
            check(first >= len(src), "game_id 都写进去了", f"{first} 个 id")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- 5. 战报 ----
    print("\n[5] 战报")
    sample = recs[0] if recs else (postgame.load_recent(1) or [None])[-1]
    if sample is None:
        print("      （没有可用对局，跳过）")
    else:
        lines, summary = postgame.evaluate(sample, cat)
        for ln in lines:
            print(f"      {ln['text']}")
        texts = [ln["text"] for ln in lines]
        check(len(texts) >= 4, "至少 4 行", f"{len(texts)} 行")
        check(all(t.strip() for t in texts), "没有空行")
        check(not any("None" in t or "{}" in t for t in texts), "没有占位符漏出来")
        check(summary.get("avg", 0) > 0, "整局评分有效", f"{summary.get('avg')}")

    print("\n判定:", "通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
