"""局末评价的离线探针：不需要真的打一局，也不碰真实战绩。

合成一份"结算数据"，跑完整条链路：
    解析 -> 认出自己/胜负/强化 -> 生成战报 -> 落盘 -> 读回 -> 累加本机样本
重点检查三件容易悄悄错的事：
    * 对面强化读不到时，是否老实退回"按装备估"而不是假装知道
    * 战报里"第几轮本可以更好"只在真有 20 分以上差距时才出现
    * 本机样本要样本够了才进打分，别打两局就把排序带偏
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import local, postgame, score  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.config import DATA  # noqa: E402


def _copy_data(dst: Path) -> None:
    for name in ("augment_stats.json", "augments.json", "champions.json", "items.json"):
        src = DATA / name
        if src.exists():
            shutil.copy(src, dst / name)


def _aug_id(cat: Catalog, name: str) -> int:
    return next(a.id for a in cat.augments if a.name == name)


def build_fake(cat: Catalog, with_enemy_augments: bool = True) -> dict:
    dragon = cat.champions["AurelionSol"]
    darius = cat.champions["Darius"]
    garen = cat.champions["Garen"]
    lee = cat.champions["LeeSin"]

    me_augs = [_aug_id(cat, n) for n in ("叠角龙", "侵蚀", "巨人杀手", "大师铸就")]
    enemy_hu = _aug_id(cat, "叠角龙")
    enemy_fat = _aug_id(cat, "巨人杀手")

    def p(champ, name, team, k, d, a, items, augs):
        return {
            "championId": champ.id,
            "championName": champ.key,
            "summonerName": name,
            "teamId": team,
            "level": 18,
            "stats": {"kills": k, "deaths": d, "assists": a},
            "items": [{"itemID": i} for i in items],
            **({"augments": [{"id": x} for x in augs]} if augs else {}),
        }

    return {
        "gameId": 123456,
        "gameMode": "KIWI",
        "gameLength": 1420,
        "winningTeam": 100,
        "players": [
            p(dragon, "测试玩家#0001", 100, 9, 3, 12, [6655, 3157, 3089], me_augs),
            p(garen, "队友甲", 100, 4, 8, 9, [3075], []),
            p(darius, "对手甲", 200, 14, 4, 6, [3074, 3053, 6333], [enemy_hu, enemy_fat] if with_enemy_augments else []),
            p(lee, "对手乙", 200, 3, 9, 15, [6610], []),
        ],
    }


def _enemy_case(cat: Catalog, data_dir: Path) -> str:
    """真实一局（11-30 22:11，远古巫灵）的对面阵容，只留关键几张：

    戏命师：鼓声暴起(+12) 全能龙魂(+6) 潘朵拉的盒子(-4)
    法外狂徒：亮出你的剑(+24) 大腕(+4) 升级无尽(+0)

    以前两人的最高一张都落在同一个百分位（99.7），排序全靠列表先后，
    于是"对面最胡"写成了戏命师——玩家一看就知道不对。
    """

    def aug(name: str):
        got = next((a for a in cat.augments if a.name == name), None)
        if got is None:
            raise SystemExit(f"探针数据里没有这张强化：{name}")
        return got

    def line(champ_key, team, k, d, a, augs, me=False):
        ch = cat.champion_by_any(champ_key)
        return postgame.PlayerLine(
            name=champ_key,
            champion_key=ch.key,
            champion_cn=ch.cn,
            team=team,
            level=18,
            kills=k,
            deaths=d,
            assists=a,
            items=[3031],
            item_names=["无尽之刃"],
            item_gold=3000,
            augments=[x.api for x in augs],
            is_me=me,
        )

    rec = postgame.MatchRecord(
        ts="", source="probe", mode="KIWI", duration=602, win=False,
        my_champion="Xerath", my_champion_cn="远古巫灵",
        players=[
            line("Xerath", "200", 5, 4, 21, [aug("有始有终"), aug("巨人杀手"), aug("珠光护手")], me=True),
            line("Jhin", "100", 10, 6, 13, [aug("鼓声暴起 低音轰鸣"), aug("全能龙魂"), aug("潘朵拉的盒子")]),
            line("Graves", "100", 8, 7, 12, [aug("亮出你的剑"), aug("大腕"), aug("升级：无尽之刃")]),
        ],
    )
    lines = postgame._enemy_lines(rec, cat, data_dir)
    return lines[0]["text"].split("　")[1] if lines else ""


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pg_"))
    _copy_data(tmp)
    cat = Catalog(tmp)
    ok = True

    # 0) 启动路径回归：augment_round 曾经挂错在 FullState 上，而调用方拿的是
    #    SelfState，一进对局扫到三张卡就 AttributeError，把整个进程带走——
    #    玩家看到的就是"窗口闪一下就没了"。这里把字段归属和轮次规则锁死。
    from app.game import FullState, SelfState

    round_cases = [(1, 1), (6, 1), (7, 2), (10, 2), (11, 3), (15, 4), (18, 4)]
    bad_rounds = [
        (lv, SelfState(level=lv).augment_round, exp)
        for lv, exp in round_cases
        if SelfState(level=lv).augment_round != exp
    ]
    if bad_rounds:
        print(f"  ✗ 轮次推算不对（等级, 实际, 应有）：{bad_rounds}")
        ok = False
    if FullState(me=SelfState(level=12)).augment_round != 3:
        print("  ✗ FullState 没转发 augment_round")
        ok = False

    # 1) 有对面强化
    raw = build_fake(cat, with_enemy_augments=True)
    rec = postgame.parse_lcu(raw, cat, my_name="测试玩家#0001", my_champion="AurelionSol")
    print(f"自己：{rec.my_champion_cn} / augs={len(rec.me.augments)} / win={rec.win} / 时长={rec.duration}s")
    if rec.me is None or rec.win is not True or len(rec.me.augments) != 4:
        print("  ✗ 解析失败")
        ok = False

    # 造一轮记录：这一轮当时有 99 分的，却拿了池子最差的之一
    champ = cat.champions["AurelionSol"]
    pool = score.recommend(list(cat.augments), champ, owned=[], catalog=cat, data_dir=tmp)
    best = pool[0].aug
    worst = pool[-1].aug
    mid = pool[len(pool) // 2].aug
    offered = [worst, best, mid]
    recs = score.recommend(offered, champ, owned=[], catalog=cat, data_dir=tmp)
    scores = {r.aug.api: r.score for r in recs}
    print("这一轮：" + "，".join(f"{r.aug.name} {r.score:.0f}" for r in recs))
    # 让"实际拿到的"包含那张最差的，才能复现"选亏了"
    rec.me.augments = [x for x in rec.me.augments if x not in (best.api, mid.api)]
    if worst.api not in rec.me.augments:
        rec.me.augments.append(worst.api)
    rec.rounds = [{"n": 3, "offered": [a.api for a in offered], "scores": scores}]

    lines, summary = postgame.evaluate(rec, cat, data_dir=tmp)
    print("\n--- 战报 ---")
    for ln in lines:
        print(f"  [{ln['tone']}] {ln['text']}")
    texts = " ".join(ln["text"] for ln in lines)
    if "对面最" not in texts:
        print("  ✗ 没给出对面谁最横")
        ok = False
    if "第 3 轮" not in texts:
        print("  ✗ 没有指出明显选亏的那一轮")
        ok = False
    if summary.get("avg", 0) < 40:
        print(f"  ✗ 整局评分异常：{summary.get('avg')}")
        ok = False
    if summary.get("best_edge") is None:
        print(f"  ✗ 没算出'比本英雄平均高多少'：{summary.get('best_edge')}")
        ok = False

    # 1b) 判胡的口径：只看最好那张离"断层"有多远，不看三张的平均分
    #     （三张都 +6 的普通好牌，平均分很漂亮，但不是胡；一张 +12 才是）
    if postgame._game_verdict(8.2) == "这局真的胡了":
        print("  ✗ 普通好卡被说成胡了")
        ok = False
    if postgame._game_verdict(12.0) != "这局真的胡了":
        print("  ✗ 断层卡没被认成胡")
        ok = False

    # 1c) 对面排序要比整局总账，不能只看单张最高：
    #     戏命师(鼓声暴起 +12 + 全能龙魂 +6 + 潘朵拉 -4) vs 法外狂徒(亮出你的剑 +24 + 大腕 +4)
    #     单张最高其实是法外狂徒，但以前两者都显示 99.7 分并列，靠列表顺序就选中了戏命师。
    hu = _enemy_case(cat, tmp)
    if hu != "法外狂徒":
        print(f"  ✗ 对面最胡算错：应该是法外狂徒，实际 {hu}")
        ok = False

    # 2) 对面没有强化 -> 必须降级成"按装备估"
    raw2 = build_fake(cat, with_enemy_augments=False)
    rec2 = postgame.parse_lcu(raw2, cat, my_name="测试玩家#0001", my_champion="AurelionSol")
    lines2, _ = postgame.evaluate(rec2, cat, data_dir=tmp)
    print("\n--- 降级（对面无强化数据）---")
    for ln in lines2:
        print(f"  [{ln['tone']}] {ln['text']}")
    t2 = " ".join(ln["text"] for ln in lines2)
    if "按装备估" not in t2:
        print("  ✗ 缺数据时没有说明是估的")
        ok = False
    if "对面最胡" in t2:
        print("  ✗ 没有强化数据却写了'最胡'")
        ok = False

    # 3) 落盘 / 读回
    path = postgame.save(rec, data_dir=tmp, raw=raw)
    back = postgame.load_recent(1, data_dir=tmp)
    print(f"\n落盘：{path.name} 共 {len(path.read_text(encoding='utf-8').splitlines())} 行")
    if not back or back[0].my_champion != "AurelionSol" or len(back[0].players) != 4:
        print("  ✗ 读回来不完整")
        ok = False

    # 4) 累加本机样本：一次不该改变分数，够 4 次才生效
    dragon = cat.champions["AurelionSol"]
    augs = list(rec.me.augments)
    data, wrote = local.apply_game(dragon.id, augs, True, tmp)
    print(f"累加：{wrote}，龙王 {local.champion_games(data, dragon.id)} 局")
    before = score.recommend([cat.by_api[rec.me.augments[0]]], cat.champions["AurelionSol"], owned=[], catalog=cat, data_dir=tmp)[0]
    for _ in range(4):
        local.apply_game(cat.champions["AurelionSol"].id, [rec.me.augments[0]], True, tmp)
    after = score.recommend([cat.by_api[rec.me.augments[0]]], cat.champions["AurelionSol"], owned=[], catalog=cat, data_dir=tmp)[0]
    print(f"样本够了之后分数 {before.score} -> {after.score}（应只小幅变化）")
    if abs(after.score - before.score) > 8:
        print("  ✗ 本机样本影响过大")
        ok = False

    # 5) 2999 快照兜底：结算拿不到时也要能出装备和阵容
    from app import game  # noqa: E402

    active = {"riotId": "测试玩家#0001"}
    all_players = [
        {
            "riotId": "测试玩家#0001",
            "championName": "铸星龙王",
            "rawChampionName": "game_character_displayname_AurelionSol",
            "team": "ORDER",
            "level": 18,
            "scores": {"kills": 9, "deaths": 3, "assists": 12},
            "items": [{"itemID": 6655, "displayName": "卢登的伙伴", "price": 3200}],
        },
        {
            "riotId": "对手甲",
            "championName": "诺克萨斯之手",
            "rawChampionName": "game_character_displayname_Darius",
            "team": "CHAOS",
            "level": 17,
            "scores": {"kills": 14, "deaths": 4, "assists": 6},
            "items": [{"itemID": 3074, "displayName": "黑色切割者", "price": 3000}],
        },
    ]
    snaps = [game._snap(p, active) for p in all_players]
    full = game.FullState(
        me=game.SelfState(champion="铸星龙王", champion_key="AurelionSol", level=18, game_time=1300),
        players=snaps,
        game_time=1300,
        mode="KIWI",
        result="Win",
    )
    rec5 = postgame.from_live(full, [], cat)
    print(
        f"\n快照兜底：{rec5.my_champion_cn} / win={rec5.win} / 人数={len(rec5.players)}"
        f" / 装备={rec5.me.item_names if rec5.me else []} / 总价={rec5.me.item_gold if rec5.me else 0}"
    )
    if rec5.my_champion != "AurelionSol" or rec5.win is not True or rec5.me is None:
        print("  ✗ 快照兜底解析失败")
        ok = False
    if rec5.me and rec5.me.item_gold != 3200:
        print("  ✗ 装备总价没算对")
        ok = False
    lines5, _ = postgame.evaluate(rec5, cat, data_dir=tmp)
    if "按装备估" not in " ".join(x["text"] for x in lines5):
        print("  ✗ 快照兜底时应说明是按装备估的")
        ok = False

    # 6) 端到端：走 main 的那条事件链（离开对局 -> 采集 -> 战报事件）
    from app import lcu as lcu_mod
    from app.main import App
    import app.local as local_mod

    local_mod.DATA = tmp
    postgame.DATA = tmp
    postgame._TABLE = None
    lcu_mod.fetch_postgame = lambda creds=None, extra_dir="": (raw2_for_e2e(cat), "/fake")

    app = App(cat)
    app.cfg.postgame_on = True
    app._rounds = [
        {"n": 2, "offered": [a.api for a in (best, worst, mid)],
         "scores": {best.api: 100.0, worst.api: 0.0, mid.api: 50.0}}
    ]
    full2 = game.FullState(
        me=game.SelfState(champion="铸星龙王", champion_key="AurelionSol", level=18, game_time=1300),
        players=snaps,
        game_time=1300,
        mode="KIWI",
        result="Win",
    )
    app._handle_gameover(full2)
    kind, payload = app.events.get(timeout=30)
    print(f"\n端到端：收到事件 {kind}，{len(payload)} 行")
    if kind != "postgame" or not payload:
        print("  ✗ 事件链没通")
        ok = False
    else:
        print("  " + payload[0]["text"])
        print("  " + payload[1]["text"])
    saved = postgame.load_recent(5, data_dir=tmp)
    print(f"tmp 里现在 {len(saved)} 局，最后一局：{saved[-1].my_champion_cn if saved else '无'}")
    if len(saved) < 2:
        print("  ✗ 端到端这局没落盘")
        ok = False
    games = local_mod.totals(local_mod.load(tmp))[0]
    print(f"本机总局数：{games}")
    if games < 1:
        print("  ✗ 本机样本没累加")
        ok = False

    shutil.rmtree(tmp, ignore_errors=True)
    print("\n判定:", "通过" if ok else "不通过")
    return 0 if ok else 1


def raw2_for_e2e(cat: Catalog) -> dict:
    """端到端再要一份结算数据（前面那份被 rec.me.augments 改过，这里重新生成）。"""
    return build_fake(cat, with_enemy_augments=True)


if __name__ == "__main__":
    raise SystemExit(main())
