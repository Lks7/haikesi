"""把强化符文的「效果描述」补进 data/augments.json。

为什么需要这一步：
    LCU 的 cherry-augments.json 里 summaryDescription 是**空字符串**（286 条全空），
    所以目录里只有名字、稀有度、流派标签。对人的影响是"看不出这卡干嘛"，
    对 AI 的影响更严重——没有效果原文，解释只能靠名字猜，必然编。

数据从哪来：
    cdragon 的 arena/zh_cn.json（225 条）带 desc + dataValues，
    形如 "获得@Health@生命值，但你造成的伤害降低@DamageReduction*100@%。"
    把 @Key@ 用 dataValues[Key][0]（第一档数值）代进去，就成了人话。

匹配方式：
    ARAM_CelestialBody -> 去掉 ARAM_ 前缀 -> CelestialBody，与 arena 的 apiName 对齐；
    对不上再按中文名兜底。只补空 desc，不覆盖已有内容。

用法：
    python tools/fetch_augment_desc.py
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
AUG_FILE = DATA / "augments.json"
CACHE = DATA / "raw" / "arena_augments_zh_cn.json"

URL = "https://raw.communitydragon.org/latest/cdragon/arena/zh_cn.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) aram-mayhem-helper/0.3"

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

TAG_RE = re.compile(r"<[^>]+>")
VAL_RE = re.compile(r"@([^@]+)@")


def fmt(x: float) -> str:
    if abs(x - round(x)) < 1e-6:
        return str(int(round(x)))
    return f"{x:.1f}"


def render(desc: str, values: dict) -> str:
    """把 @Key@ / @Key*100@ 换成第一档数值，并剥掉富文本标签。"""
    def sub(m: re.Match) -> str:
        expr = m.group(1).strip()
        key, mul = expr, 1.0
        if "*" in expr:
            head, _, tail = expr.partition("*")
            key = head.strip()
            try:
                mul = float(tail)
            except ValueError:
                mul = 1.0
        raw = values.get(key)
        if not isinstance(raw, list) or not raw:
            return m.group(0)
        try:
            return fmt(float(raw[0]) * mul)
        except (TypeError, ValueError):
            return m.group(0)

    out = VAL_RE.sub(sub, desc)
    out = TAG_RE.sub("", out)
    out = out.replace("<br>", "\n")
    return " ".join(out.split()).strip()


def norm_api(s: str) -> str:
    return str(s or "").replace("ARAM_", "").replace("aram_", "").strip().lower()


def fetch() -> list[dict]:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(URL, headers={"User-Agent": UA})
    payload = urllib.request.urlopen(req, timeout=40, context=CTX).read()
    CACHE.write_bytes(payload)
    data = json.loads(payload.decode("utf-8"))
    # cdragon 的 arena 文件是 {"augments": [...]}，不是裸数组
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("augments") or data.get("items") or []
    return []


def main() -> int:
    arena = fetch()
    print(f"arena 表 {len(arena)} 条")

    by_api: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    for a in arena:
        desc = render(a.get("desc") or a.get("tooltip") or "", a.get("dataValues") or {})
        if not desc:
            continue
        item = {"desc": desc, "api": a.get("apiName"), "name": a.get("name")}
        if a.get("apiName"):
            by_api.setdefault(norm_api(a["apiName"]), item)
        if a.get("name"):
            by_name.setdefault(a["name"], item)

    raw = json.loads(AUG_FILE.read_text(encoding="utf-8"))
    items = raw.get("items") or []
    filled = kept = miss = 0
    missing_names: list[str] = []

    for it in items:
        if (it.get("desc") or "").strip():
            kept += 1
            continue
        hit = by_api.get(norm_api(it.get("api"))) or by_name.get(it.get("name") or "")
        if hit:
            it["desc"] = hit["desc"]
            filled += 1
        else:
            miss += 1
            missing_names.append(it.get("name") or it.get("api") or "?")

    AUG_FILE.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"补上描述 {filled} 条；原本就有 {kept} 条；仍未覆盖 {miss} 条")
    if missing_names:
        print("没覆盖到的（前 15 个）：", "、".join(missing_names[:15]))

    # 抽样看一眼渲染结果对不对
    for name in ("星界躯体", "仆从大师", "狂徒豪气"):
        for it in items:
            if it["name"] == name:
                print(f"  {name}: {it['desc'][:80] or '（仍为空）'}")
                break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
