"""离线抓取：生成 data/augments.json 与 data/champions.json。

两层数据，职责完全不同：

  目录层（名称/稀有度/图标/官方标签）—— 官方 LCU 资源，权威且免费
      cherry-augments.json    全部强化条目：id / 中文名 / 稀有度 / 官方流派标签 / 图标
      augment-lists.json      每种模式实际启用的强化池（KIWI = 海克斯大乱斗，243 条）
  统计层（表现分/选取率）—— op.gg，见 fetch_stats.py

注意 ids 命名空间：op.gg 用的是 cherry-augments 里的 id（如 2077 = 贪欲束缚），
和 cdragon/arena 那套小整数 id（1~405）完全不是一回事，不能混用。
"""

from __future__ import annotations

import json
import ssl
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW = DATA / "raw"

CDRAGON = "https://raw.communitydragon.org/latest"
LCU = f"{CDRAGON}/plugins/rcp-be-lol-game-data/global/zh_cn/v1"
AUG_URL = f"{LCU}/cherry-augments.json"
LISTS_URL = f"{LCU}/augment-lists.json"
VER_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
CHAMP_URL = "https://ddragon.leagueoflegends.com/cdn/{ver}/data/zh_CN/champion.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) aram-mayhem-helper/0.2"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

RARITY = {
    "kSilver": "silver",
    "kGold": "gold",
    "kPrismatic": "prismatic",
    "kEventChoice": "event",
}

TAG_MAP = {
    "kDamage": "damage",
    "kResilience": "resilience",
    "kUtility": "utility",
    "kSpeed": "speed",
    "kAlly": "ally",
    "kEconomy": "economy",
    "kGeneral": "general",
    "kClassicish": "classic",
}

DEFAULT_POOLS = ("KIWI", "KIWI_JADE")


def get(url: str, tries: int = 3) -> bytes:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30, context=CTX) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.0 + i)
    raise RuntimeError(f"抓取失败 {url}: {last}")


def build_augments(pools: tuple[str, ...]) -> dict:
    all_aug = json.loads(get(AUG_URL).decode("utf-8"))
    lists = json.loads(get(LISTS_URL).decode("utf-8"))

    by_name_id = {}
    for a in all_aug:
        key = (a.get("augmentNameId") or "").strip()
        if key:
            by_name_id[key] = a

    pool_members: dict[str, str] = {}
    for entry in lists:
        mode = entry.get("modeName")
        if mode not in pools:
            continue
        for path in entry.get("augmentList") or []:
            base = path.rsplit("/", 1)[-1]
            if base in by_name_id:
                pool_members[base] = mode

    # 自我修复：静态池会滞后于线上。fetch_stats 会把"op.gg 有、目录里没有"的 id
    # 记到 augment_extra_ids.json，这里补进目录，否则玩家抽到它就会识别失败。
    extra_ids_path = DATA / "augment_extra_ids.json"
    extra = 0
    if extra_ids_path.exists():
        try:
            extra_ids = set(json.loads(extra_ids_path.read_text(encoding="utf-8")).get("ids") or [])
        except Exception:  # noqa: BLE001
            extra_ids = set()
        for a in all_aug:
            if a.get("id") in extra_ids:
                base = (a.get("augmentNameId") or "").strip()
                if base and base not in pool_members:
                    pool_members[base] = "opgg"
                    extra += 1
        if extra:
            print(f"从统计里补进 {extra} 条池外强化（静态池滞后）")

    items = []
    for name_id, mode in pool_members.items():
        a = by_name_id[name_id]
        name = (a.get("nameTRA") or "").strip()
        if not name:
            continue
        icon = a.get("augmentSmallIconPath") or a.get("augmentLargeIconPath") or ""
        items.append(
            {
                "id": a.get("id"),
                "api": name_id,
                "name": name,
                "rarity": RARITY.get(a.get("rarity"), "silver"),
                "tags": [TAG_MAP[t] for t in (a.get("augmentDisplayTags") or []) if t in TAG_MAP],
                "desc": (a.get("summaryDescription") or "").strip(),
                "icon": f"{CDRAGON}/game{icon}" if icon.startswith("/") else icon,
                "pool": mode,
            }
        )

    items.sort(key=lambda x: x["name"])
    return {
        "source": AUG_URL,
        "pools": list(pools),
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
    }


def build_champions() -> dict:
    ver = json.loads(get(VER_URL).decode("utf-8"))[0]
    raw = json.loads(get(CHAMP_URL.format(ver=ver)).decode("utf-8"))
    champs = {}
    for key, c in raw["data"].items():
        champs[key] = {
            "id": int(c["key"]),
            "cn": c["name"],
            "tags": c.get("tags", []),
            "info": c.get("info", {}),
        }
    return {"version": ver, "items": champs}


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)

    pools = tuple(sys.argv[1].split(",")) if len(sys.argv) > 1 else DEFAULT_POOLS

    aug = build_augments(pools)
    (DATA / "augments.json").write_text(json.dumps(aug, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"强化符文 {len(aug['items'])} 条（池：{','.join(pools)}）-> data/augments.json")

    champs = build_champions()
    (DATA / "champions.json").write_text(json.dumps(champs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"英雄 {len(champs['items'])} 个（{champs['version']}）-> data/champions.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
