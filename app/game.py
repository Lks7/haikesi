"""本地对局接口（Live Client Data，127.0.0.1:2999）。

只读。这是 Riot 官方文档里公开的本地接口，玩家需要在客户端里允许第三方访问。
重要事实：这个接口里没有强化符文（海克斯）的任何字段——
所以"刷出哪三张卡"必须靠屏幕 OCR，这是本项目的核心取舍。
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field

BASE = "https://127.0.0.1:2999/liveclientdata"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
TIMEOUT = 2.5


class NotInGame(RuntimeError):
    """2999 连不上 —— 正常情况，说明现在不在对局里。"""


def _get(path: str) -> dict | list:
    url = f"{BASE}/{path}"
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT, context=CTX) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
        raise NotInGame(str(exc)) from exc


@dataclass
class SelfState:
    champion: str = ""          # championName，中文客户端里是本地化名（"上古领主"）
    raw_champion: str = ""      # rawChampionName：game_character_displayname_Skarner
    champion_key: str = ""      # 从 raw 里剥出来的英文 key（Skarner），最可靠
    level: int = 0
    game_time: float = 0.0
    items: list[int] = field(default_factory=list)
    allies: list[str] = field(default_factory=list)
    enemies: list[str] = field(default_factory=list)

    @property
    def augment_round(self) -> int:
        """当前该选第几轮强化：开局 / 7 / 11 / 15 级，共 4 轮。

        这条属性属于"我自己"的状态，所以挂在 SelfState 上（它才有 level）。
        之前误挂在 FullState 上又照着 SelfState 的字段写，一进对局就抛
        AttributeError 把整个进程带走。
        """
        for idx, lv in enumerate((7, 11, 15), start=2):
            if self.level < lv:
                return idx - 1
        return 4


@dataclass
class PlayerSnap:
    """结算用的单名玩家快照。装备带名字和单价，省得局末再去查表。"""

    name: str = ""
    champion: str = ""          # 本地化名，给人看
    champion_key: str = ""      # 英文 key，查表用
    raw_champion: str = ""      # 原始 rawChampionName，中文客户端只有它带英文 key
    team: str = ""
    level: int = 0
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    gold: int = 0
    items: list[dict] = field(default_factory=list)   # [{"id","name","price"}]
    is_me: bool = False

    @property
    def item_ids(self) -> list[int]:
        return [int(i["id"]) for i in self.items if i.get("id")]

    @property
    def item_names(self) -> list[str]:
        return [i.get("name") or str(i.get("id")) for i in self.items if i.get("id")]

    @property
    def item_gold(self) -> int:
        """装备总价。用来在没有强化数据时判断"谁最肥"，比 KDA 稳。"""
        return sum(int(i.get("price") or 0) for i in self.items)


@dataclass
class FullState:
    me: SelfState
    players: list[PlayerSnap] = field(default_factory=list)
    game_time: float = 0.0
    mode: str = ""
    result: str = ""            # "Win" / "Loss" / ""（没读到 GameEnd 事件）

    @property
    def augment_round(self) -> int:
        """转发到本人状态，留着给"拿到整局快照"的调用方用。"""
        return self.me.augment_round


def champion_key_of(player: dict) -> str:
    """从 2999 的玩家对象里取出英文英雄 key。

    中文客户端的 championName 是"上古领主"这种本地化名，直接拿去查
    Data Dragon 的表一定查不到；rawChampionName 才是 game_character_displayname_Skarner。
    """
    raw = str(player.get("rawChampionName") or "")
    if raw:
        return raw.rsplit("_", 1)[-1]
    return str(player.get("championName") or "")


def in_game() -> bool:
    try:
        _get("gamestats")
        return True
    except NotInGame:
        return False


def _is_me(player: dict, active: dict) -> bool:
    """认人：优先 riotId / riotIdGameName，老客户端只有 summonerName。"""
    names = {
        str(active.get(k) or "").lower()
        for k in ("riotId", "riotIdGameName", "summonerName")
    }
    names.discard("")
    if not names:
        return False
    return (
        str(player.get("riotId") or "").lower() in names
        or str(player.get("summonerName") or "").lower() in names
    )


def _snap(player: dict, active: dict) -> PlayerSnap:
    scores = player.get("scores") or {}
    items = []
    for it in player.get("items") or []:
        iid = it.get("itemID") or it.get("itemId")
        if not iid:
            continue
        items.append(
            {
                "id": int(iid),
                "name": str(it.get("displayName") or ""),
                # 2999 的 price 是"当前总价"；查不到就记 0，别让它把估算带偏
                "price": int(it.get("price") or 0),
            }
        )
    return PlayerSnap(
        name=str(player.get("riotId") or player.get("summonerName") or ""),
        champion=str(player.get("championName") or ""),
        champion_key=champion_key_of(player),
        raw_champion=str(player.get("rawChampionName") or ""),
        team=str(player.get("team") or ""),
        level=int(player.get("level") or 0),
        kills=int(scores.get("kills") or 0),
        deaths=int(scores.get("deaths") or 0),
        assists=int(scores.get("assists") or 0),
        gold=int(player.get("gold") or 0),
        items=items,
        is_me=_is_me(player, active),
    )


def read_full() -> FullState:
    """一次读全：自己 + 十个人。局末评价要用全员装备，只有这个接口有。"""
    data = _get("allgamedata")
    active = data.get("activePlayer") or {}
    raw_players = data.get("allPlayers") or []
    game = data.get("gameData") or {}

    snaps = [_snap(p, active) for p in raw_players]
    me = next((p for p in snaps if p.is_me), None)
    if me is None:
        # 兜底：activePlayer 里会带 championName 的旧版本
        me = PlayerSnap(champion=str(active.get("championName") or ""), is_me=True)

    my_team = me.team
    allies = [p.champion_key for p in snaps if my_team and p.team == my_team]
    enemies = [p.champion_key for p in snaps if my_team and p.team != my_team]

    result = ""
    for ev in (data.get("events") or {}).get("Events") or []:
        if str(ev.get("EventName") or "") == "GameEnd":
            # Result 是相对"我"的："Win"/"Loss"，不是队伍编号
            result = str(ev.get("Result") or "")
            break

    return FullState(
        me=SelfState(
            champion=me.champion,
            raw_champion=me.raw_champion,
            champion_key=me.champion_key,
            level=me.level,
            game_time=float(game.get("gameTime") or 0.0),
            items=me.item_ids,
            allies=allies,
            enemies=enemies,
        ),
        players=snaps,
        game_time=float(game.get("gameTime") or 0.0),
        mode=str(game.get("gameMode") or ""),
        result=result,
    )


def read_self_state() -> SelfState:
    return read_full().me
