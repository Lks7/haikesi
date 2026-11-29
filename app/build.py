"""出装层：读 data/builds.json，把 op.gg 的三段式出装整理成可以直接念出来的几行。

op.gg 的页面结构是"路线"——出门装/鞋子各有 2 条常用路线，核心装备通常 3 条。
这里统一取第一条（页面本身是按使用率排的），并在有多条时注明"另有 N 种"，
不假装那几条之间的差别无关紧要。

一个刻意的取舍：这里不做"根据已买装备动态改动建议"。原因有两个——
  * 2999 的 items 字段只给 id 一次，装备合成路径要靠 Data Dragon 现算，
    一旦算错就会告诉玩家"再买一次已有装备"，比不提示更糟；
  * op.gg 的路线本身就是整局统计出来的，拆开后每段的样本会骤降。
所以这里只回答一件事：这个英雄这局大概要买哪几件。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import DATA, ROOT  # noqa: F401  data/ 跟着 exe 走，见 config.app_root

ICON_DIR = DATA / "icons" / "items"


@dataclass
class Item:
    id: int
    name: str
    gold: int = 0

    @property
    def icon_path(self) -> Path | None:
        p = ICON_DIR / f"{self.id}.png"
        return p if p.exists() else None


@dataclass
class ChampionBuild:
    api: str
    cn: str
    start: list[list[Item]] = field(default_factory=list)
    boots: list[list[Item]] = field(default_factory=list)
    core: list[list[Item]] = field(default_factory=list)

    def lines(self) -> list[str]:
        """给浮窗用的短行，尽量控制在 22 个汉字以内。"""
        out: list[str] = []
        if self.start:
            names = " + ".join(i.name for i in self.start[0])
            more = f"（另有 {len(self.start) - 1} 种）" if len(self.start) > 1 else ""
            out.append(f"出门 {names}{more}")
        if self.boots:
            names = " / ".join(i.name for route in self.boots for i in route)
            out.append(f"鞋 {names}")
        for n, route in enumerate(self.core[:2], 1):
            chain = " → ".join(i.name for i in route)
            tag = "核心" if n == 1 else "备选"
            out.append(f"{tag} {chain}")
        return out

    def panel_lines(self, version: str) -> list[dict]:
        """结构化版本：主路线带图标，鞋/出门/备选做小字。"""
        if not self.core:
            return []
        out: list[dict] = [{"text": f"出装 · op.gg {version}", "tone": "label", "size": 12}]
        core = self.core[0]
        out.append(
            {
                "text": " → ".join(i.name for i in core),
                "tone": "core",
                "size": 14,
                "icon": core[0].icon_path,
            }
        )
        if self.boots:
            out.append({"text": "鞋　" + " / ".join(i.name for i in self.boots[0]), "tone": "sub", "size": 12})
        if self.start:
            out.append({"text": "出门　" + " + ".join(i.name for i in self.start[0]), "tone": "sub", "size": 12})
        if len(self.core) > 1:
            alt = " → ".join(i.name for i in self.core[1])
            out.append({"text": f"备选　{alt}", "tone": "faint", "size": 12})
        return out


class BuildIndex:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DATA / "builds.json"
        self.version = ""
        self.fetched_at = ""
        self._by_api: dict[str, ChampionBuild] = {}
        self._by_id: dict[int, ChampionBuild] = {}
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.version = raw.get("version", "")
        self.fetched_at = raw.get("fetched_at", "")
        for api, row in (raw.get("champions") or {}).items():
            def conv(rows: list[list[dict]]) -> list[list[Item]]:
                return [[Item(int(i["id"]), i["name"]) for i in route] for route in rows or []]

            b = ChampionBuild(
                api=api,
                cn=row.get("cn", api),
                start=conv(row.get("start")),
                boots=conv(row.get("boots")),
                core=conv(row.get("core")),
            )
            self._by_api[api.lower()] = b
            self._by_id[int(row.get("id", 0))] = b

    def __len__(self) -> int:
        return len(self._by_api)

    def get(self, key: str | int | None) -> ChampionBuild | None:
        if key is None:
            return None
        if isinstance(key, int) or str(key).isdigit():
            return self._by_id.get(int(key))
        k = str(key).lower()
        if k in self._by_api:
            return self._by_api[k]
        # op.gg 的 slug 与 api 名偶有差异，用去符号再试一次
        squeezed = "".join(ch for ch in k if ch.isalnum())
        for api, b in self._by_api.items():
            if "".join(ch for ch in api if ch.isalnum()) == squeezed:
                return b
        return None


if __name__ == "__main__":
    idx = BuildIndex()
    print(f"出装库 {len(idx)} 个英雄，版本 {idx.version}")
    for key in ("Aatrox", "Ahri", "Jinx", 266):
        b = idx.get(key)
        if not b:
            print(key, "无数据")
            continue
        print(f"--- {b.cn} ({b.api}) ---")
        for ln in b.lines():
            print("  ", ln)
