"""局末评价：把一局打完的真实数据翻成"这局怎么样"。

三个问题、三条证据链：
  1. 你的海克斯如何   —— 每张在本英雄池内的百分位（和选卡时同一套算法）
  2. 对面谁胡了       —— 对面整局的强化总账（比本英雄平均高多少）；读不到就退回"装备最肥"
  3. 出了什么装       —— 十个人的最终装备，按总价排序

数据来源有两条，字段名在版本之间换过好几次，所以解析一律"宽松"：
  * LCU 结算块（首选，通常带 augments）
  * 2999 游戏内最后一帧（只有装备/KDA/等级，没有强化）

任何一条缺失都不该让整个功能失效——评价会自己降级，并如实说明缺了什么。
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import local, score as scoring
from .catalog import Catalog
from .config import DATA

MATCH_FILE = "matches.jsonl"
MAX_MATCHES = 500          # 超过就滚动，jsonl 不该无限长
RAW_DIR = "debug"

# 局末"胡没胡"的尺子：比本英雄平均表现分高多少（见 score.champion_scale）。
#
# 为什么不用池内百分位：池子里三分之二的强化在本英雄身上根本没有样本，
# 它们按稀有度估值、天然排在下面，于是任何一张有数据的卡都能轻松进前 10%。
# 实测 Xerath：有数据的 94 张里，中位数就落在全池第 78 百分位，珠光护手
# （只比平均高 2 分）都能显示 93 分。拿这个当"胡"的证据，会出现
# "我明明啥也没胡，战报说我胡穿了"。
# 换成绝对分差后：叠角龙 +12、亮出你的剑 +24 才算断层，普通好卡 +2~+8。
HU_EDGE = 11.0       # 断层：比本英雄平均高出 11 分以上，一局里很少见
GOOD_EDGE = 4.0      # 明显高于平均
FLAT_EDGE = 1.0      # 跟平均差不多

# 对面整局算总账时，第二、第三张的权重。只看单张最高，会让
# "一张 +24 + 两张 +4" 跟 "一张 +24 + 两张 -3" 一样胡，玩家不认。
ENEMY_W2, ENEMY_W3 = 0.4, 0.2

_ITEM_NAMES: dict[int, str] | None = None


# ---------------------------------------------------------------- 数据结构


@dataclass
class PlayerLine:
    name: str = ""
    champion_key: str = ""
    champion_cn: str = ""
    team: str = ""
    level: int = 0
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    items: list[int] = field(default_factory=list)
    item_names: list[str] = field(default_factory=list)
    item_gold: int = 0
    augments: list[str] = field(default_factory=list)   # 强化 api
    is_me: bool = False

    @property
    def kda(self) -> str:
        return f"{self.kills}/{self.deaths}/{self.assists}"


@dataclass
class MatchRecord:
    ts: str = ""
    source: str = ""                 # "lcu" / "live" / "history"
    game_id: str = ""                # 客户端对局 id，用来去重（同一局别记两遍）
    mode: str = ""
    duration: int = 0                # 秒
    win: bool | None = None
    my_champion: str = ""            # 英文 key
    my_champion_cn: str = ""
    players: list[PlayerLine] = field(default_factory=list)
    rounds: list[dict] = field(default_factory=list)
    note: str = ""                   # 采集时遇到的问题，给日志看

    @property
    def me(self) -> PlayerLine | None:
        return next((p for p in self.players if p.is_me), None)

    @property
    def enemies(self) -> list[PlayerLine]:
        """真正的对手。按队伍筛，不能只按"是不是我"——
        10 人局里有 4 个队友，混进来会让他们抢走"对面最胡"的名额。
        """
        me = self.me
        if me is not None and me.team:
            foes = [p for p in self.players if not p.is_me and p.team != me.team]
            if foes:
                return foes
        return [p for p in self.players if not p.is_me]

    @property
    def allies(self) -> list[PlayerLine]:
        me = self.me
        if me is None or not me.team:
            return []
        return [p for p in self.players if not p.is_me and p.team == me.team]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "MatchRecord":
        players = [PlayerLine(**p) for p in raw.get("players") or []]
        data = {k: v for k, v in raw.items() if k != "players"}
        return cls(players=players, **data)


# ---------------------------------------------------------------- 宽松解析


def _lower_keys(obj: dict) -> dict[str, object]:
    return {str(k).lower(): v for k, v in obj.items()}


def _first(obj: dict, *names, default=None):
    low = _lower_keys(obj)
    for n in names:
        if n.lower() in low and low[n.lower()] not in (None, "", []):
            return low[n.lower()]
    return default


def _find_value(obj, *names):
    """自身找不到就下探一层 stats/score —— 两个接口对 KDA 的摆法不一样。"""
    got = _first(obj, *names)
    if got is not None:
        return got
    for sub in ("stats", "scores", "playerStats"):
        inner = _first(obj, sub)
        if isinstance(inner, dict):
            got = _first(inner, *names)
            if got is not None:
                return got
    return None


def _as_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _player_list(raw) -> list[dict]:
    """在结算块里找"玩家列表"。字段名各版本不同，靠内容特征认。"""
    if isinstance(raw, list):
        return [p for p in raw if isinstance(p, dict)]
    if not isinstance(raw, dict):
        return []
    for key in ("players", "participants", "teamStats"):
        got = raw.get(key)
        if isinstance(got, list) and got and isinstance(got[0], dict):
            return got
    # 兜底：任意一个元素像玩家的列表
    for value in raw.values():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            first = value[0]
            if _find_value(first, "championId", "championName", "summonerName", "riotId") is not None:
                return value
    return []


def _augment_values(player: dict) -> list:
    out: list = []
    for key, value in player.items():
        if "augment" in str(key).lower():
            if isinstance(value, list):
                out.extend(value)
            elif value not in (None, ""):
                out.append(value)
    # Arena 的老结构把强化塞在 stats 里
    stats = _first(player, "stats")
    if isinstance(stats, dict):
        for key, value in stats.items():
            if "augment" in str(key).lower() and isinstance(value, list):
                out.extend(value)
    return out


def _to_api(value, catalog: Catalog) -> str:
    """强化标识 -> api。id 最可靠（LCU 用 cherry id，和词表同一命名空间）。"""
    if isinstance(value, dict):
        for key in ("id", "augmentId", "augmentID", "augment_id"):
            if key in value or key.lower() in {k.lower() for k in value}:
                got = _first(value, key)
                if isinstance(got, (int, str)) and str(got).isdigit():
                    return _to_api(int(got), catalog)
        for key in ("api", "augmentName", "name", "displayName"):
            got = _first(value, key)
            if isinstance(got, str) and got:
                return _to_api(got, catalog)
        return ""
    if isinstance(value, (int, float)):
        hit = catalog.by_id.get(int(value))
        return hit.api if hit else ""
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            return _to_api(int(s), catalog)
        hit = catalog.by_api.get(s)
        if hit:
            return hit.api
        hit = catalog.by_norm.get(s.lower())
        return hit.api if hit else ""
    return ""


def _item_ids(player: dict) -> tuple[list[int], int]:
    """返回 (装备 id 列表, 总价)。总价优先用接口给的，没有就按 item0..6 累加。"""
    ids: list[int] = []
    gold = 0
    slot = [_first(player, f"item{i}") for i in range(7)]
    if any(v is not None for v in slot):
        for v in slot:
            iid = _as_int(v, -1)
            if iid > 0:
                ids.append(iid)
    else:
        raw = _first(player, "items")
        if isinstance(raw, list):
            for it in raw:
                if isinstance(it, dict):
                    iid = _as_int(_first(it, "itemID", "itemId", "id"), -1)
                    gold += _as_int(_first(it, "price", "totalGold"), 0)
                else:
                    iid = _as_int(it, -1)
                if iid > 0:
                    ids.append(iid)
    return ids, gold


def parse_lcu(raw: dict, catalog: Catalog, my_name: str = "",
              my_champion: str = "", my_puuid: str = "") -> MatchRecord:
    """把 LCU 结算块翻成统一结构。认不出玩家就返回一条带 note 的空记录。"""
    players = _player_list(raw)
    rec = MatchRecord(
        ts=time.strftime("%Y-%m-%d %H:%M:%S"),
        source="lcu",
        mode=str(_first(raw, "gameMode", "gameModeName", "queueType") or ""),
    )
    length = _as_int(_first(raw, "gameLength", "gameDuration"), 0)
    if length > 100_000:      # 有的接口给毫秒
        length //= 1000
    rec.duration = length

    winning = _first(raw, "winningTeam", "winningTeamId")
    me_team = None
    name_low = (my_name or "").lower()
    champ_low = (my_champion or "").lower()

    for p in players:
        pname = str(_first(p, "summonerName", "riotId", "riotIdGameName", "displayName") or "")
        cid = _first(p, "championId", "championID")
        cname = str(_first(p, "championName", "championKey") or "")
        champ = catalog.champion_by_id.get(_as_int(cid, -1)) if cid is not None else None
        if champ is None and cname:
            champ = catalog.champion_by_any(cname)
        key = champ.key if champ else cname
        # puuid 最可靠：历史战绩里 participants 根本没有名字，只有 participantId，
        # 名字在另一个数组里。按名字认会在改名/同名时抓错人。
        pid = str(_first(p, "puuid", "currentAccountId") or "")
        is_me = bool(my_puuid and pid and pid == my_puuid) or bool(
            name_low and pname.lower() == name_low
        ) or bool(not name_low and not my_puuid and champ_low and key.lower() == champ_low)
        team = str(_first(p, "teamId", "team") or "")
        ids, gold = _item_ids(p)
        if not gold:
            gold = sum(item_gold(i) for i in ids)
        line = PlayerLine(
            name=pname,
            champion_key=key,
            champion_cn=champ.cn if champ else cname,
            team=team,
            level=_as_int(_find_value(p, "level", "champLevel")),
            kills=_as_int(_find_value(p, "kills")),
            deaths=_as_int(_find_value(p, "deaths")),
            assists=_as_int(_find_value(p, "assists")),
            items=ids,
            item_names=[item_name(i) for i in ids],
            item_gold=gold,
            augments=[a for a in (_to_api(v, catalog) for v in _augment_values(p)) if a],
            is_me=is_me,
        )
        if is_me:
            me_team = team
            rec.my_champion = key
            rec.my_champion_cn = line.champion_cn
        rec.players.append(line)

    if rec.me is None and players:
        # 名字对不上（改名、LCU 里没有名字字段）时按英雄认——总比没有强，
        # 但要在 note 里说清楚，免得把别人的数据记成自己的
        guess = next((p for p in rec.players if champ_low and p.champion_key.lower() == champ_low), None)
        if guess is not None:
            guess.is_me = True
            me_team = guess.team
            rec.my_champion = guess.champion_key
            rec.my_champion_cn = guess.champion_cn
            rec.note = "按英雄名认出的自己，结算里没有匹配到召唤师名"

    if winning is not None and me_team not in (None, ""):
        rec.win = str(winning) == str(me_team)
    elif _first(raw, "win") is not None:
        rec.win = bool(_first(raw, "win"))

    if rec.me is None:
        rec.note = "结算数据里没找到自己"
    return rec


def from_live(full, rounds: list[dict], catalog: Catalog) -> MatchRecord:
    """2999 的最后一帧：没有强化，但装备和阵容是全的。"""
    rec = MatchRecord(
        ts=time.strftime("%Y-%m-%d %H:%M:%S"),
        source="live",
        mode=getattr(full, "mode", ""),
        duration=int(getattr(full, "game_time", 0) or 0),
        rounds=list(rounds or []),
    )
    result = getattr(full, "result", "") or ""
    if result in ("Win", "Loss"):
        rec.win = result == "Win"
    for p in getattr(full, "players", []) or []:
        champ = catalog.champion_by_any(p.champion_key)
        items = list(p.items or [])
        ids = [int(i["id"]) for i in items if i.get("id")]
        names = [i.get("name") or item_name(i["id"]) for i in items if i.get("id")]
        gold = sum(int(i.get("price") or 0) for i in items) or sum(item_gold(i) for i in ids)
        rec.players.append(
            PlayerLine(
                name=p.name,
                champion_key=p.champion_key,
                champion_cn=champ.cn if champ else p.champion,
                team=str(p.team or ""),
                level=p.level,
                kills=p.kills,
                deaths=p.deaths,
                assists=p.assists,
                items=ids,
                item_names=names,
                item_gold=gold,
                is_me=p.is_me,
            )
        )
    me = rec.me
    if me is not None:
        rec.my_champion = me.champion_key
        rec.my_champion_cn = me.champion_cn
    if not rec.players:
        rec.note = "对局结束得太快，没抓到最后一帧"
    return rec


# ---------------------------------------------------------------- 装备


_TABLE: dict[int, tuple[str, int]] | None = None


def _item_table() -> dict[int, tuple[str, int]]:
    """data/items.json 是 Data Dragon 抓下来的，带中文名和总价。"""
    path = DATA / "items.json"
    table: dict[int, tuple[str, int]] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for iid, info in (raw.get("items") or {}).items():
                try:
                    table[int(iid)] = (info.get("name") or "", int(info.get("gold") or 0))
                except (TypeError, ValueError):
                    continue
        except Exception:  # noqa: BLE001
            table = {}
    return table


def item_name(item_id: int) -> str:
    global _TABLE
    if _TABLE is None:
        _TABLE = _item_table()
    return (_TABLE.get(int(item_id)) or ("", 0))[0] or f"#{item_id}"


def item_gold(item_id: int) -> int:
    global _TABLE
    if _TABLE is None:
        _TABLE = _item_table()
    return (_TABLE.get(int(item_id)) or ("", 0))[1]


# ---------------------------------------------------------------- 落盘


def match_path(data_dir: Path | None = None) -> Path:
    return Path(data_dir or DATA) / MATCH_FILE


def save(rec: MatchRecord, data_dir: Path | None = None, raw: dict | None = None) -> Path:
    """追加一行 JSON；顺带把原始结算块存一份，字段变了以后还能回头修解析。"""
    root = Path(data_dir or DATA)
    root.mkdir(parents=True, exist_ok=True)
    path = match_path(root)
    try:
        if path.exists() and sum(1 for _ in path.open("r", encoding="utf-8")) >= MAX_MATCHES:
            lines = path.read_text(encoding="utf-8").splitlines()[-MAX_MATCHES // 2 :]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
    if raw:
        dbg = root / RAW_DIR
        try:
            dbg.mkdir(parents=True, exist_ok=True)
            (dbg / f"eog_{time.strftime('%m%d_%H%M%S')}.json").write_text(
                json.dumps(raw, ensure_ascii=False, indent=1)[:400_000], encoding="utf-8"
            )
        except OSError:
            pass
    return path


def load_recent(n: int = 1, data_dir: Path | None = None) -> list[MatchRecord]:
    path = match_path(data_dir)
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-n:]
    except OSError:
        return []
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            out.append(MatchRecord.from_dict(json.loads(line)))
        except Exception:  # noqa: BLE001
            continue
    return out


# ---------------------------------------------------------------- 评价


def _fmt_duration(sec: int) -> str:
    if sec <= 0:
        return ""
    return f"{sec // 60}:{sec % 60:02d}"


def _edge_tone(edge: float | None) -> str:
    if edge is None:
        return "sub"
    if edge >= HU_EDGE:
        return "win"
    if edge >= GOOD_EDGE:
        return "great"
    if edge >= FLAT_EDGE:
        return "ok"
    return "bad"


def _game_verdict(best: float | None) -> str:
    """整局结论只看"最好那张离断层有多远"。

    平均分会被三张普通好卡抬高（96 分照样可能是"啥也没胡"），
    而玩家判胡只看有没有一张能改变对局的。所以结论由最好的那张决定。
    """
    if best is None:
        return "客户端数据不全，这局评不了"
    if best >= HU_EDGE:
        return "这局真的胡了"
    if best >= GOOD_EDGE:
        return "都很适配，但没有断层卡"
    if best >= FLAT_EDGE:
        return "一半好一半凑数，靠装备和操作补"
    return "这局海克斯基本白给"


def _short(text: str, limit: int = 14) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def evaluate(
    rec: MatchRecord,
    catalog: Catalog,
    data_dir: Path | None = None,
    max_lines: int = 14,
) -> tuple[list[dict], dict]:
    """生成战报行 + 一份给日志/未来的摘要。"""
    champ = catalog.champion_by_any(rec.my_champion) if rec.my_champion else None
    cn = rec.my_champion_cn or (champ.cn if champ else "未知英雄")
    out: list[dict] = []
    summary: dict = {"champion": cn, "source": rec.source}

    head = f"本局战报 · {cn}"
    dur = _fmt_duration(rec.duration)
    if dur:
        head += f"　{dur}"
    head += "　胜利" if rec.win is True else ("　失败" if rec.win is False else "　结果未记录")
    out.append({"text": head, "tone": "title", "size": 16})

    # ---- 1. 我这局的强化 ----
    mine = [catalog.by_api[a] for a in (rec.me.augments if rec.me else []) if a in catalog.by_api]
    rounds = rec.rounds or []
    chosen_by_round = _match_rounds(rounds, [a.api for a in mine])

    if mine:
        scores: list[scoring.Recommendation] = []
        owned = []
        for aug in mine[:6]:
            r = scoring.recommend([aug], champ, owned=owned, catalog=catalog, data_dir=data_dir)[0]
            scores.append(r)
            owned.append(aug)
        avg = sum(r.score for r in scores) / len(scores)
        # 每张"比本英雄平均强多少"。这才是判胡的尺子：分数只说明排第几，
        # 分差才说明这张到底把对局改变了多少（对面亮出你的剑 +24，你那三张 +8/+6/+2）。
        edges: dict[str, float] = {}
        for aug in mine[:6]:
            got = scoring.strength(champ, aug, data_dir)
            if got is not None:
                edges[aug.api] = got[0]
        best_api = max(edges, key=lambda k: edges[k]) if edges else ""
        best_edge = edges[best_api] if best_api else None
        avg_edge = sum(edges.values()) / len(edges) if edges else None
        summary["avg"] = round(avg, 1)
        summary["best_edge"] = round(best_edge, 1) if best_edge is not None else None
        summary["picked"] = [
            {"name": r.aug.name, "score": r.score, "edge": round(edges[r.aug.api], 1) if r.aug.api in edges else None}
            for r in scores
        ]

        lead = f"你的 {len(scores)} 个海克斯"
        if avg_edge is not None:
            lead += f"　平均高出 {avg_edge:.0f} 分" if avg_edge >= 0 else f"　平均低 {abs(avg_edge):.0f} 分"
        if best_edge is not None and best_edge >= HU_EDGE:
            # 有断层卡就别再念结论了：黑体一句 + 下面那颗星就够了
            out.append({"text": lead, "tone": "win", "size": 15})
        else:
            out.append(
                {
                    "text": f"{lead}　{_game_verdict(best_edge)}",
                    "tone": _edge_tone(best_edge),
                    "size": 15,
                }
            )
        # 两行放完，别占太多屏幕。按分数排——玩家关心的是哪张最好、哪张拖后腿。
        # 括号里是"比本英雄平均高几分"，跟卡片上的名次分数一起看就知道份量。
        ranked = sorted(scores, key=lambda r: -r.score)
        for i in range(0, len(ranked), 2):
            chunk = ranked[i : i + 2]
            parts = []
            for r in chunk:
                e = edges.get(r.aug.api)
                parts.append(f"{r.aug.name} {r.score:.0f}" + (f"({e:+.0f})" if e is not None else ""))
            out.append({"text": "　".join(parts), "tone": "sub", "size": 13})
        # 只有真断层才点星。以前这里写"N 张在池子前 5%"，但池子里三分之二没数据，
        # 普通好卡也能排进前 5%，等于把"不错"说成"胡了"。
        if best_api and best_edge is not None and best_edge >= HU_EDGE:
            name = catalog.by_api[best_api].name if best_api in catalog.by_api else best_api
            out.append(
                {
                    "text": f"★ {name} 比{cn}平均高 {best_edge:.0f} 分，这局胡在它身上",
                    "tone": "win",
                    "size": 13,
                }
            )

    else:
        out.append(
            {
                "text": "没读到你这局实际拿的海克斯（客户端结算数据没拿到）",
                "tone": "faint",
                "size": 13,
            }
        )
        summary["picked"] = []

    # ---- 2. 哪一轮本可以更好 ----
    regret = _regret_line(rounds, chosen_by_round, catalog)
    if regret:
        out.append({"text": regret["text"], "tone": regret["tone"], "size": 13})
        summary["regret"] = regret["text"]

    # ---- 3. 对面谁胡了 ----
    enemy_lines = _enemy_lines(rec, catalog, data_dir)
    out.extend(enemy_lines)
    if enemy_lines:
        summary["enemy_top"] = enemy_lines[0]["text"]

    # ---- 4. 样本 ----
    data = local.load(data_dir)
    games = local.champion_games(data, champ.id) if champ else 0
    total = local.totals(data)[0]
    wr = local.win_rate(data)
    if games:
        bits = [f"本机 {cn} {games} 局"]
        if total:
            bits.append(f"全部 {total} 局" + (f"（胜率 {wr * 100:.0f}%）" if wr is not None else ""))
        out.append({"text": " · ".join(bits), "tone": "faint", "size": 12})
    else:
        out.append(
            {
                "text": f"本机还没有 {cn} 的样本：打几局后会自动参与推荐",
                "tone": "faint",
                "size": 12,
            }
        )

    if rec.note:
        out.append({"text": rec.note, "tone": "faint", "size": 12})
    return out[:max_lines], summary


def _match_rounds(rounds: list[dict], picked_apis: list[str]) -> dict[int, str]:
    """把"实际拿到的强化"归到第几轮。

    不假设计算顺序等于获取顺序——每轮的三张是已知的，从里面找命中项更稳。
    """
    used: set[str] = set()
    out: dict[int, str] = {}
    for r in rounds:
        offered = [a for a in (r.get("offered") or []) if a]
        hit = next((a for a in offered if a in picked_apis and a not in used), None)
        if hit:
            out[int(r.get("n") or 0)] = hit
            used.add(hit)
    return out


def _regret_line(rounds: list[dict], chosen: dict[int, str], catalog: Catalog) -> dict | None:
    """挑一条"当时有更好的却没拿"的证据，只说最明显的那一轮。"""
    worst = None
    for r in rounds:
        n = int(r.get("n") or 0)
        got = chosen.get(n)
        scores = r.get("scores") or {}
        if not got or not scores:
            continue
        got_score = float(scores.get(got) or 0)
        best_api = max(scores, key=lambda k: float(scores[k] or 0))
        best_score = float(scores[best_api] or 0)
        gap = best_score - got_score
        if best_api == got or gap < 20:
            continue
        if worst is None or gap > worst[0]:
            worst = (gap, n, got, got_score, best_api, best_score)
    if worst is None:
        return None
    _, n, got, got_score, best_api, best_score = worst
    got_name = catalog.by_api[got].name if got in catalog.by_api else got
    best_name = catalog.by_api[best_api].name if best_api in catalog.by_api else best_api
    return {
        "text": f"第 {n} 轮拿了 {got_name}（{got_score:.0f}），当时 {best_name} 有 {best_score:.0f} 分",
        "tone": "warn",
    }


def _enemy_lines(rec: MatchRecord, catalog: Catalog, data_dir: Path | None) -> list[dict]:
    """对面谁最胡。

    两点和以前不一样：
      1. 看整局的总账，不看单张最高。只比单张最高时，"一张 +24、另外两张凑数"
         和"三张都很肥"会并列，排序就取决于列表里谁在前面——上一局就是这样
         把戏命师（鼓声暴起 +11.8）排到了法外狂徒（亮出你的剑 +24）前面。
      2. 用"比本英雄平均高多少分"排序，不用池内百分位。百分位在数据稀疏的
         池子里会把好卡吹成顶级卡（对面三个人的最高一张全都是 99.7 分）。
    完全读不到强化时，还是退回装备总价那套。
    """
    if not rec.players:
        return []
    enemies = rec.enemies
    if not enemies:
        return []

    rows: list[tuple[float, float, object, list[tuple[str, float, float | None]]]] = []
    for p in enemies:
        champ = catalog.champion_by_any(p.champion_key)
        detail: list[tuple[str, float, float | None]] = []
        for api in p.augments[:6]:
            aug = catalog.by_api.get(api)
            if aug is None:
                continue
            r = scoring.recommend([aug], champ, owned=[], catalog=catalog, data_dir=data_dir)[0]
            got = scoring.strength(champ, aug, data_dir) if champ is not None else None
            detail.append((r.aug.name, r.score, got[0] if got else None))
        measured = sorted((d for d in detail if d[2] is not None), key=lambda d: -(d[2] or 0))
        if measured:
            total = measured[0][2] or 0.0
            for i, d in enumerate(measured[1:3], start=1):
                total += (ENEMY_W2 if i == 1 else ENEMY_W3) * max(0.0, d[2] or 0.0)
            rows.append((total, measured[0][2] or 0.0, p, detail))
        else:
            # 这个对手没有强化数据：先记着，真没人有数据时才用装备估
            fat = p.item_gold / 1000 + p.level * 0.8
            rows.append((fat, -999.0, p, detail))

    if not rows:
        return []

    has_edge = any(r[1] > -999.0 for r in rows)
    if has_edge:
        # 有真数据的人里比，别让"装备总价 20 万"混进"分差 -3"的排序里
        rows = [r for r in rows if r[1] > -999.0]
    rows.sort(key=lambda x: (-x[0], -x[1]))
    top_score, top_edge, top, detail = rows[0]
    top_name = top.champion_cn or top.champion_key or "对面某个"
    measured = sorted((d for d in detail if d[2] is not None), key=lambda d: -(d[2] or 0))

    if has_edge and measured:
        if top_edge >= HU_EDGE:
            # 顺手把带飞它的第二张也点上——玩家说"他胡了"通常指两三张一起肥
            names = [d[0] for d in measured if (d[2] or 0) >= HU_EDGE * 0.35][:2]
            tag = " + ".join(names) if names else measured[0][0]
            tone = "warn"
            text = f"对面最胡　{top_name}　{tag}"
        elif top_edge >= GOOD_EDGE:
            tone = "great"
            text = f"对面最狠　{top_name}　{measured[0][0]} 比平均高 {top_edge:.0f} 分"
        else:
            tone = "sub"
            text = f"对面最肥　{top_name}　最高一张 {measured[0][0]} {top_edge:+.0f} 分"
        lines = [
            {"text": text, "tone": tone, "size": 14},
            {
                "text": "　" + " · ".join(f"{d[0]} {d[2]:+.0f}" for d in measured[:3]),
                "tone": "sub",
                "size": 12,
            },
        ]
        if top.item_names:
            lines.append(
                {
                    "text": f"　出装 {' / '.join(_short(x, 7) for x in top.item_names[:4])}　{top.kda}",
                    "tone": "faint",
                    "size": 12,
                }
            )
        return lines

    # 完全读不到对面强化：如实说"按装备估"
    gold = top.item_gold
    money = f"{gold / 10000:.1f} 万" if gold >= 10000 else f"{gold} 金"
    lines = [
        {
            "text": f"对面最肥　{top_name}　装备 {money}　{top.kda}",
            "tone": "warn" if top_score > 16 else "sub",
            "size": 14,
        }
    ]
    if top.item_names:
        lines.append(
            {
                "text": "　出装 " + " / ".join(_short(x, 7) for x in top.item_names[:4]) + "　没读到对面强化，按装备估",
                "tone": "faint",
                "size": 12,
            }
        )
    return lines
