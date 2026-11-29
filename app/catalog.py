"""数据层：加载强化符文表、英雄表。

标签不再靠关键词猜——官方强化表自带流派标签（kDamage / kResilience / kUtility ...），
比从描述里正则匹配准得多，也不受中英文差异影响。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .config import DATA, ROOT  # noqa: F401  data/ 跟着 exe 走，见 config.app_root

JUNK_WORDS = ("未找到", "TBD", "占位", "PLACEHOLDER")

RARITY_CN = {
    "silver": "白银",
    "gold": "黄金",
    "prismatic": "棱彩",
    "event": "事件",
    "special": "特殊",
}

TAG_CN = {
    "damage": "输出",
    "resilience": "坦度",
    "utility": "功能",
    "speed": "机动",
    "ally": "团队",
    "economy": "经济",
    "general": "通用",
    "classic": "常规",
}

# 英雄职业 -> 它真正需要的标签权重
CHAMP_NEEDS: dict[str, dict[str, float]] = {
    "Tank": {"resilience": 1.0, "ally": 0.4},
    "Fighter": {"damage": 0.8, "resilience": 0.8},
    "Mage": {"damage": 0.9, "utility": 0.5},
    "Marksman": {"damage": 1.0, "speed": 0.3},
    "Assassin": {"damage": 0.9, "speed": 0.5},
    "Support": {"ally": 1.0, "utility": 0.8, "resilience": 0.4},
}

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\u4e00-\u9fff]+")


def normalize(text: str) -> str:
    """OCR 后文本的清洗：去空格、去标点、全角转半角、统一大小写。

    Windows OCR 会在汉字之间插空格（实测「回 收 立 占」），这一步是必须的。
    """
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = _WS.sub("", text)
    text = _PUNCT.sub("", text)
    return text.lower()


@dataclass
class Augment:
    id: int
    api: str
    name: str
    rarity: str
    desc: str
    icon: str
    tags: list[str] = field(default_factory=list)
    pool: str = ""
    norm: str = ""

    @property
    def rarity_cn(self) -> str:
        return RARITY_CN.get(self.rarity, self.rarity)

    @property
    def tag_cn(self) -> str:
        names = [TAG_CN.get(t, t) for t in self.tags if t not in ("general", "classic")]
        return "＋".join(names) if names else "通用"

    @property
    def icon_path(self) -> Path | None:
        """本地图标（tools/fetch_icons.py 负责下载）。没有就返回 None，浮窗退化成纯文字。"""
        p = DATA / "icons" / "augments" / f"{self.api}.png"
        return p if p.exists() else None


@dataclass
class Champion:
    key: str          # DDragon 英文 key，2999 里就是这个
    id: int
    cn: str
    tags: list[str]
    info: dict

    def needs(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for tag in self.tags:
            for k, v in CHAMP_NEEDS.get(tag, {}).items():
                out[k] = max(out.get(k, 0.0), v)
        info = self.info or {}
        if info.get("defense", 0) >= 6:
            out["resilience"] = max(out.get("resilience", 0.0), 0.7)
        if info.get("attack", 0) >= 8:
            out["damage"] = max(out.get("damage", 0.0), 0.9)
        return out


class Catalog:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or DATA
        self.augments: list[Augment] = []
        self.by_norm: dict[str, Augment] = {}
        self.by_id: dict[int, Augment] = {}
        self.by_api: dict[str, Augment] = {}
        self.champions: dict[str, Champion] = {}
        self.champion_by_id: dict[int, Champion] = {}
        self.by_cn: dict[str, Champion] = {}
        self.by_lower: dict[str, Champion] = {}
        self.pools: list[str] = []
        self.data_version = ""
        self._load()

    def _load(self) -> None:
        aug_path = self.data_dir / "augments.json"
        if not aug_path.exists():
            raise FileNotFoundError(f"{aug_path} 不存在，先跑 tools/fetch_data.py")
        raw = json.loads(aug_path.read_text(encoding="utf-8"))
        self.pools = raw.get("pools") or []

        for item in raw.get("items", []):
            name = (item.get("name") or "").strip()
            if not name or any(w in name for w in JUNK_WORDS):
                continue
            aug = Augment(
                id=item.get("id") or 0,
                api=item.get("api") or "",
                name=name,
                rarity=item.get("rarity") or "silver",
                desc=item.get("desc") or "",
                icon=item.get("icon") or "",
                tags=list(item.get("tags") or []),
                pool=item.get("pool") or "",
            )
            aug.norm = normalize(aug.name)
            self.augments.append(aug)
            self.by_norm.setdefault(aug.norm, aug)
            if aug.id:
                self.by_id.setdefault(aug.id, aug)
            if aug.api:
                self.by_api.setdefault(aug.api, aug)

        champ_path = self.data_dir / "champions.json"
        if champ_path.exists():
            craw = json.loads(champ_path.read_text(encoding="utf-8"))
            self.data_version = craw.get("version", "")
            for key, c in craw.get("items", {}).items():
                champ = Champion(
                    key=key,
                    id=int(c.get("id") or 0),
                    cn=c.get("cn") or key,
                    tags=list(c.get("tags") or []),
                    info=dict(c.get("info") or {}),
                )
                self.champions[key] = champ
                self.champion_by_id[champ.id] = champ
                # 中文客户端里 2999 的 championName 是本地化名（"上古领主"），
                # 只有 rawChampionName 才一定带英文 key，所以两套都要能反查。
                self.by_cn.setdefault(champ.cn, champ)
                self.by_lower.setdefault(key.lower(), champ)

    def champion_by_any(self, value: str) -> Champion | None:
        if not value:
            return None
        value = value.strip()
        if value in self.champions:
            return self.champions[value]
        # 2999 的 rawChampionName 形如 game_character_displayname_Aatrox
        tail = value.rsplit("_", 1)[-1]
        for probe in (value, tail):
            if probe in self.champions:
                return self.champions[probe]
            if probe in self.by_cn:
                return self.by_cn[probe]
            hit = self.by_lower.get(probe.lower())
            if hit is not None:
                return hit
        return None
