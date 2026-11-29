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
        """当前该选第几轮强化：开局 / 7 / 11 / 15 级，共 4 轮。"""
        for idx, lv in enumerate((7, 11, 15), start=2):
            if self.level < lv:
                return idx - 1
        return 4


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


def read_self_state() -> SelfState:
    data = _get("allgamedata")
    active = data.get("activePlayer") or {}
    players = data.get("allPlayers") or []
    game = data.get("gameData") or {}

    # 认人：优先 riotId / riotIdGameName，老客户端只有 summonerName
    names = {
        str(active.get(k) or "").lower()
        for k in ("riotId", "riotIdGameName", "summonerName")
    }
    names.discard("")
    me = next(
        (p for p in players if str(p.get("riotId") or "").lower() in names
         or str(p.get("summonerName") or "").lower() in names),
        None,
    )
    if me is None:
        # 兜底：activePlayer 里会带 championName 的旧版本
        me = {"championName": active.get("championName") or ""}

    my_team = me.get("team")
    allies, enemies = [], []
    for p in players:
        key = champion_key_of(p)
        if p.get("team") == my_team:
            allies.append(key)
        else:
            enemies.append(key)

    items = [it.get("itemID") for it in (me.get("items") or []) if it.get("itemID")]

    return SelfState(
        champion=me.get("championName") or "",
        raw_champion=me.get("rawChampionName") or "",
        champion_key=champion_key_of(me),
        level=int(me.get("level") or 0),
        game_time=float(game.get("gameTime") or 0.0),
        items=items,
        allies=allies,
        enemies=enemies,
    )
