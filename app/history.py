"""直接从客户端战绩里读对局——不截图、不等结算界面。

为什么这条比 OCR 和 eog-stats-block 都靠谱：

- `participants[].stats.playerAugment1..6` 就是这一局**实际拿到**的强化，
  是官方数据，不是从画面上猜出来的。
- 全场 10 个人都有，所以"对面谁胡了"有据可查，不用拿装备总价去估。
- 对局打完很久以后还能翻。客户端一开就能把过去 20 局一次性收进来，
  不用守着每一局打完。
- 队列 2400 / `gameMode=KIWI` 就是海克斯大乱斗，不用靠 UI 特征猜模式。

战绩里没有的东西也要说清楚：它只记"最终拿了什么"，不记"当时三张卡是哪三张"，
所以"这轮有没有选亏"仍然要靠局内 OCR 的三张卡记录，两者互补。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import lcu, local
from .catalog import Catalog
from .postgame import MatchRecord, match_path, parse_lcu, save

# 海克斯大乱斗：queueId 2400、gameMode KIWI（实测国服 21 局全是这个）
QUEUE_MAYHEM = 2400
MODE_MAYHEM = "KIWI"


def is_mayhem(game: dict) -> bool:
    try:
        if int(game.get("queueId") or 0) == QUEUE_MAYHEM:
            return True
    except (TypeError, ValueError):
        pass
    return str(game.get("gameMode") or "").upper() == MODE_MAYHEM


def flatten(raw: dict) -> dict:
    """把战绩详情摊平成"每个玩家一层"的形状，好复用结算块那套解析。

    战绩把数据拆在两个数组里：`participants` 只有 participantId / championId / stats，
    名字在 `participantIdentities`，胜负藏在 `stats.win`。摊平一次就能直接喂给
    `parse_lcu`，不用维护两份解析逻辑（两份迟早会走岔）。
    """
    if not isinstance(raw, dict):
        return {}
    ident = {
        i.get("participantId"): (i.get("player") or {})
        for i in raw.get("participantIdentities") or []
        if isinstance(i, dict)
    }
    players: list[dict] = []
    for p in raw.get("participants") or []:
        if not isinstance(p, dict):
            continue
        who = ident.get(p.get("participantId")) or {}
        stats = p.get("stats") or {}
        merged = {k: v for k, v in p.items() if k != "stats"}
        for k, v in stats.items():
            merged.setdefault(k, v)      # 顶层优先，stats 兜底
        name = who.get("gameName") or who.get("summonerName") or ""
        tag = who.get("tagLine") or ""
        merged["summonerName"] = f"{name}#{tag}" if tag else name
        merged["puuid"] = who.get("puuid") or ""
        merged["summonerId"] = who.get("summonerId") or 0
        players.append(merged)

    winning = next((p.get("teamId") for p in players if p.get("win")), None)
    return {
        "gameId": raw.get("gameId"),
        "gameMode": raw.get("gameMode"),
        "gameDuration": raw.get("gameDuration"),
        "gameCreation": raw.get("gameCreation"),
        "winningTeam": winning,
        "players": players,
    }


def parse_game(raw: dict, catalog: Catalog, my_puuid: str = "") -> MatchRecord:
    """一局战绩 -> 统一的对局记录。"""
    rec = parse_lcu(flatten(raw), catalog, my_puuid=my_puuid)
    rec.source = "history"
    rec.game_id = str(raw.get("gameId") or "")
    created = raw.get("gameCreation")
    if isinstance(created, (int, float)) and created > 1e11:
        # 毫秒时间戳；早期接口也有给秒的，都按量级判一下
        sec = created / 1000 if created > 1e12 else created
        rec.ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(sec))
    return rec


def _complete(game: dict) -> bool:
    """列表项本身带不带全场数据——带就不用再请求详情。

    注意：战绩列表的 participants 常常只有"我自己"一个人（为了省流量），
    所以必须连人数一起判，否则会把一局解析成"10 人里只剩我一个"，
    "对面谁胡了"直接变成空。
    """
    ps = game.get("participants") or []
    if len(ps) < 2 or not isinstance(ps[0], dict):
        return False
    return "playerAugment1" in (ps[0].get("stats") or {})


def pull(
    catalog: Catalog,
    limit: int = 20,
    my_puuid: str = "",
    extra_dir: str = "",
) -> tuple[list[MatchRecord], str]:
    """拉最近 limit 局海克斯大乱斗。返回 (记录列表, 说明)。

    连不上客户端不抛异常——这是可选功能，不能因为它把主流程带崩。
    """
    got = lcu.connect(extra_dir)
    if got is None:
        return [], "连不上客户端（要先把游戏客户端开起来）"
    creds, me = got
    puuid = my_puuid or str(me.get("puuid") or "")
    if not puuid:
        return [], "客户端没给出 puuid"

    try:
        games = lcu.list_games(puuid, 0, max(limit, 1), creds=creds)
    except lcu.LcuDown as exc:
        return [], f"读战绩列表失败：{exc}"

    mayhem = [g for g in games if is_mayhem(g)]
    out: list[MatchRecord] = []
    for g in mayhem:
        raw = g if _complete(g) else None
        if raw is None:
            try:
                raw = lcu.get_game(g.get("gameId"), creds=creds)
            except lcu.LcuDown:
                continue
        if not raw:
            continue
        rec = parse_game(raw, catalog, puuid)
        if rec.me is None:
            continue          # 认不出自己的那局不要，宁可少记
        out.append(rec)

    head = f"客户端本地存了 {len(games)} 局，其中 {len(mayhem)} 局是海克斯大乱斗"
    if len(mayhem) < len(games):
        head += f"，另外 {len(games) - len(mayhem)} 局不是这个模式（跳过）"
    return out, head


def seen_ids(data_dir: Path | None = None) -> set[str]:
    """已经记过的对局 id，用来去重（同一局被记两遍会污染胜率）。"""
    path = match_path(data_dir)
    ids: set[str] = set()
    if not path.exists():
        return ids
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ids
    for line in lines:
        if not line.strip():
            continue
        try:
            got = str(json.loads(line).get("game_id") or "")
        except Exception:  # noqa: BLE001
            continue
        if got:
            ids.add(got)
    return ids


def sync(
    catalog: Catalog,
    limit: int = 20,
    data_dir: Path | None = None,
    extra_dir: str = "",
) -> tuple[int, int, str]:
    """拉一次战绩，只写没见过的，并把本机样本回补上。

    返回 (新写入局数, 扫到的对局数, 说明)。
    """
    recs, head = pull(catalog, limit=limit, extra_dir=extra_dir)
    if not recs:
        return 0, 0, head

    seen = seen_ids(data_dir)
    added = 0
    # 倒序写：matches.jsonl 的顺序要符合"越往后越新"，战报最近一局才是对的
    for rec in reversed(recs):
        if rec.game_id and rec.game_id in seen:
            continue
        try:
            save(rec, data_dir=data_dir)
        except OSError:
            continue
        if rec.game_id:
            seen.add(rec.game_id)
        added += 1
        champ = catalog.champion_by_any(rec.my_champion)
        me = rec.me
        if champ is not None and me is not None and me.augments and rec.win is not None:
            try:
                local.apply_game(champ.id, me.augments, rec.win, data_dir=data_dir)
            except Exception:  # noqa: BLE001
                pass

    tail = f"，新记 {added} 局" if added else "，没有新对局"
    return added, len(recs), head + tail
