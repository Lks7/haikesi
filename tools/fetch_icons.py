"""把装备与强化的图标抓到本地，供浮窗直接贴图。

为什么不每次现下载：浮窗要在对局中 0.2 秒内弹出来，网络请求不可接受；
而且 Riot/op.gg 的 CDN 在国服网络下并不稳定。

只下载真正用到的那部分：出装表里出现过的装备 + 强化目录里的全部强化。
已存在的文件跳过，所以重复跑是幂等的。

用法：
    python tools/fetch_icons.py
    python tools/fetch_icons.py --force   # 重新下载
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
ITEM_DIR = DATA / "icons" / "items"
AUG_DIR = DATA / "icons" / "augments"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"
OPGG_AUG = (
    "https://opgg-static.akamaized.net/meta/images/lol/latest/aram-augment/{api}_large.png"
    "?image=q_auto:good,f_png,w_64,h_64"
)
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def augment_icon_map() -> dict[str, str]:
    """从 op.gg 的强化列表页建「中文名 -> 图标 URL」。页面改版时返回空字典，调用方会退回直连猜测。"""
    url = "https://op.gg/zh-cn/lol/modes/aram-mayhem/aatrox/augments"
    cache = DATA / "raw" / "op_augments.html"
    cache.parent.mkdir(parents=True, exist_ok=True)
    try:
        if cache.exists() and time.time() - cache.stat().st_mtime < 12 * 3600:
            html = cache.read_text(encoding="utf-8")
        else:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
            with urllib.request.urlopen(req, timeout=30, context=CTX) as f:
                html = f.read().decode("utf-8", "ignore")
            cache.write_text(html, encoding="utf-8")
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, str] = {}
    for name, src in re.findall(
        r'alt="([^"]{1,16})"[^>]*src="(https://opgg-static[^"]*?/aram-augment/[^"?]+)', html
    ):
        out.setdefault(name, src + "?image=q_auto:good,f_png,w_64,h_64")
    return out


def download(url: str, dest: Path) -> tuple[Path, bool, str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25, context=CTX) as f:
            blob = f.read()
        if len(blob) < 200:
            return dest, False, "太小，可能不是图片"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)
        return dest, True, ""
    except Exception as e:  # noqa: BLE001
        return dest, False, f"{type(e).__name__}: {e}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    version = json.loads((DATA / "champions.json").read_text(encoding="utf-8"))["version"]
    jobs: list[tuple[str, Path]] = []

    builds_path = DATA / "builds.json"
    if builds_path.exists():
        try:
            builds = json.loads(builds_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("builds.json 正在被写入，跳过装备图标（稍后重跑即可）")
            builds = None
    else:
        builds = None
    if builds:
        ids = {
            int(i["id"])
            for b in builds["champions"].values()
            for slot in ("start", "boots", "core")
            for route in b.get(slot) or []
            for i in route
        }
        for iid in sorted(ids):
            jobs.append(
                (f"https://ddragon.leagueoflegends.com/cdn/{version}/img/item/{iid}.png", ITEM_DIR / f"{iid}.png")
            )
        print(f"装备图标 {len(ids)} 个")

    # 强化图标：官方 cdragon 的路径在本版本大量 404（图标挪了目录），
    # 改用 op.gg 的 CDN。文件名不一定等于目录里的 api（有的叫 UpgradeHubris），
    # 所以先抓一次强化列表页，用「中文名 -> 图标地址」建映射，再逐个下载。
    icon_by_name = augment_icon_map()
    print(f"op.gg 强化列表拿到 {len(icon_by_name)} 条图标映射")
    augs = json.loads((DATA / "augments.json").read_text(encoding="utf-8"))["items"]
    for a in augs:
        api = a.get("api") or ""
        if not api:
            continue
        url = icon_by_name.get(a.get("name", "")) or OPGG_AUG.format(api=api)
        jobs.append((url, AUG_DIR / f"{api}.png"))
    print(f"强化图标 {len(augs)} 个")

    pending = [(u, p) for u, p in jobs if args.force or not p.exists()]
    print(f"待下载 {len(pending)} / 共 {len(jobs)}（已存在的跳过）")
    if not pending:
        return 0

    ok = bad = 0
    t0 = time.perf_counter()
    with ThreadPoolExecutor(16) as ex:
        for dest, success, err in ex.map(lambda j: download(*j), pending):
            if success:
                ok += 1
            else:
                bad += 1
                print(f"  失败 {dest.name}: {err}")
    print(f"完成 {ok} 成功 / {bad} 失败，用时 {time.perf_counter() - t0:.1f}s")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
