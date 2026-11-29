"""抓 op.gg 的每英雄出装（海克斯大乱斗模式），生成 data/builds.json。

op.gg 没有公开的出装 JSON 接口——出装只在页面 HTML 里。所以这里解析
https://op.gg/zh-cn/lol/modes/aram-mayhem/{champion}/build 的三张表格：

    出门装   起始几件，可能有多种路线
    鞋子     首件鞋子，可能有多种
    核心装备 三件套顺序（图标之间用箭头连），通常 2~3 条路线

每个英雄的页面只在 data/raw/build_cache/ 里缓存 24 小时，避免反复抓同一页。
页面改版会让解析失效；失效时脚本会明确报"某英雄解析到 0 条"，而不是静默写入空数据。

用法：
    python tools/fetch_builds.py                 # 全部英雄（约 173 页，串行约 4 分钟）
    python tools/fetch_builds.py --limit 12      # 先抓前 12 个
    python tools/fetch_builds.py --only 266,103  # 指定英雄 id
    python tools/fetch_builds.py --refresh       # 忽略缓存重抓
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = DATA / "raw" / "build_cache"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

RATE_LIMIT = 1.0  # op.gg 没有公开配额，串行 1 秒见效于礼貌
CACHE_TTL = 24 * 3600
MAX_ROWS = 3  # 每个分组最多保留几条路线

SECTION_RE = re.compile(
    r'<th scope="col" colSpan="3" align="left">([^<]{1,12})</th></tr></thead>(.*?)</table>',
    re.S,
)
ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
ITEM_RE = re.compile(r'alt="([^"]*)"[^>]*item/(\d+)\.png')
SKILL_RE = re.compile(r'<caption>SkillOrder Table</caption>')


def get(url: str, referer: str = "https://op.gg/") -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/json",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": referer,
        },
    )
    with urllib.request.urlopen(req, timeout=30, context=CTX) as f:
        return f.read().decode("utf-8", "ignore")


def slug_of(api: str) -> str:
    """op.gg 的英雄 slug 基本就是 api 名小写去符号。"""
    return re.sub(r"[^a-z0-9]", "", api.lower())


def cached_page(slug: str, refresh: bool) -> tuple[str, bool]:
    """返回 (html, 是否来自缓存)。第二项用来决定要不要等 1 秒。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f"{slug}.html"
    if not refresh and p.exists() and time.time() - p.stat().st_mtime < CACHE_TTL:
        return p.read_text(encoding="utf-8"), True
    html = get(f"https://op.gg/zh-cn/lol/modes/aram-mayhem/{slug}/build")
    if len(html) < 50_000:
        raise ValueError(f"页面过短（{len(html)} 字节），可能被反爬或路径失效")
    p.write_text(html, encoding="utf-8")
    return html, False


def parse_build(html: str) -> dict:
    """把三个表格拆成 {start:[...], boots:[...], core:[...]}，每项是一条路线的 item 列表。"""
    out: dict[str, list[list[dict]]] = {"start": [], "boots": [], "core": []}
    key = {"出门装": "start", "鞋子": "boots", "核心装备": "core"}
    for title, body in SECTION_RE.findall(html):
        slot = key.get(title.strip())
        if not slot:
            continue
        for row in ROW_RE.findall(body):
            items = [{"id": int(i), "name": n} for n, i in ITEM_RE.findall(row)]
            if not items:
                continue
            if items not in out[slot]:
                out[slot].append(items)
            if len(out[slot]) >= MAX_ROWS:
                break
    return out


def load_items(version: str) -> dict[str, dict]:
    """Data Dragon 的装备表：中文名 + 图标 + 金币，用来给出装页做图。"""
    path = DATA / "items.json"
    if path.exists():
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("version") == version:
            return d["items"]
    raw = json.loads(
        get(f"https://ddragon.leagueoflegends.com/cdn/{version}/data/zh_CN/item.json", "https://ddragon.leagueoflegends.com/")
    )["data"]
    items = {}
    for iid, row in raw.items():
        items[iid] = {
            "name": row.get("name", ""),
            "icon": f"https://ddragon.leagueoflegends.com/cdn/{version}/img/item/{iid}.png",
            "gold": (row.get("gold") or {}).get("total", 0),
            "tags": row.get("tags") or [],
            "desc": re.sub(r"<[^>]+>", "", row.get("description") or "")[:200],
        }
    path.write_text(
        json.dumps({"version": version, "items": items}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"装备表 {len(items)} 条（{version}）")
    return items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    champs = json.loads((DATA / "champions.json").read_text(encoding="utf-8"))
    version = champs["version"]
    items = load_items(version)

    wanted = [s.strip() for s in args.only.split(",") if s.strip()]
    champs_list = list(champs["items"].items())
    if wanted:
        targets = [(k, v) for k, v in champs_list if str(v["id"]) in wanted]
    else:
        targets = champs_list
    if args.limit:
        targets = targets[: args.limit]

    builds: dict[str, dict] = {}
    failed: list[str] = []
    empty: list[str] = []
    for n, (api, meta) in enumerate(targets, 1):
        slug = slug_of(api)
        try:
            html, from_cache = cached_page(slug, args.refresh)
            parsed = parse_build(html)
        except Exception as e:  # noqa: BLE001
            print(f"[{n}/{len(targets)}] {api:<14} 失败 {type(e).__name__}: {e}")
            failed.append(api)
            continue
        got = sum(len(v) for v in parsed.values())
        if got == 0:
            print(f"[{n}/{len(targets)}] {api:<14} 解析到 0 条（页面结构可能变了）")
            empty.append(api)
            continue
        builds[api] = {"id": meta["id"], "cn": meta["cn"], **parsed}
        print(
            f"[{n}/{len(targets)}] {api:<14} 出门{len(parsed['start'])} 鞋{len(parsed['boots'])} 核心{len(parsed['core'])}"
        )
        if not from_cache:
            time.sleep(RATE_LIMIT)

    out = {
        "source": "https://op.gg/zh-cn/lol/modes/aram-mayhem/{champion}/build",
        "version": version,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
        "champions": builds,
    }
    (DATA / "builds.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"\n写入 data/builds.json：{len(builds)} 个英雄，{len(items)} 件装备")
    if failed:
        print(f"失败 {len(failed)}：{', '.join(failed[:12])}")
    if empty:
        print(f"解析为空 {len(empty)}：{', '.join(empty[:12])}")
    return 0 if builds else 1


if __name__ == "__main__":
    sys.exit(main())
