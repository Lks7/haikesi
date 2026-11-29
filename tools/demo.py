"""不启动游戏，直接用真实数据跑一遍推荐链路，产出可看的成品。

做三件事：
  1. 选一个英雄，从它的实测强化池里抽三张（模拟"这局刷出的三张卡"）
  2. 调 app.score 打分 + app.build 出装，得到和游戏里一模一样的面板行
  3. 用真正的浮窗渲染器离屏画出来存成 PNG，同时生成一份 HTML 预览页

为什么值得这么做：OCR 和抓屏必须进游戏才能验证，但"推荐得对不对"
"面板长什么样"不需要。把这两件事拆开，就不用为了看一眼效果开一局。

用法：
    python tools/demo.py                        # 默认英雄，产出 PNG + HTML
    python tools/demo.py --champion Ahri
    python tools/demo.py --champion Jinx --seed 12 --html demo/preview.html
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import build as build_data  # noqa: E402
from app import score as scoring  # noqa: E402
from app.catalog import Catalog  # noqa: E402

DEMO_DIR = ROOT / "demo"
DEBUG_DIR = ROOT / "data" / "debug"

# 覆盖不同职业，用来证明"同一个强化在别的英雄身上分数会变"
SHOWCASE = ["Aatrox", "Ahri", "Jinx", "Malphite", "Sona", "Zed"]  # 覆盖战士/法师/射手/坦克/辅助/刺客


def sample_offers(catalog: Catalog, champ, seed: int, k: int = 3) -> list:
    """从该英雄真实出现过的强化里抽三张，保证有样本支撑，而不是随机拼。"""
    rng = random.Random(seed)
    stats = scoring.load_stats()
    bucket = stats.get(str(champ.id)) or {}
    pool = [catalog.by_api[api] for api, row in bucket.items() if api in catalog.by_api and (row.get("pop") or 0) >= 0.5]
    if len(pool) < k:
        pool = list(catalog.augments)
    # 演示只挑有本地图标的，免得预览页出现空白方块；真实对局里没图会自动退化成纯文字
    with_icon = [a for a in pool if a.icon_path]
    if len(with_icon) >= k:
        pool = with_icon
    # 故意混入一张最热的和一张最冷门的，让排序有区分度
    hot = sorted(pool, key=lambda a: -((bucket.get(a.api) or {}).get("perf") or 0))[:5]
    cold = sorted(pool, key=lambda a: ((bucket.get(a.api) or {}).get("perf") or 0))[:5]
    picks = [rng.choice(hot), rng.choice(cold)]
    rest = [a for a in pool if a not in picks]
    picks.append(rng.choice(rest))
    rng.shuffle(picks)
    return picks


def scenario(catalog: Catalog, builds: build_data.BuildIndex, key: str, seed: int) -> dict | None:
    champ = catalog.champion_by_any(key)
    if champ is None:
        return None
    offered = sample_offers(catalog, champ, seed)
    recs = scoring.recommend(offered, champ, owned=[], catalog=catalog)
    bl = builds.get(champ.key) or builds.get(champ.id)

    rows = [{"text": f"{champ.cn} · 第 2 轮强化", "tone": "title", "size": 17}]
    rows.extend(scoring.format_panel_lines(recs))
    if bl:
        rows.extend(bl.panel_lines(builds.version))

    def icon_rel(p: Path | None) -> str:
        return f"../{p.relative_to(ROOT).as_posix()}" if p else ""

    return {
        "champion": champ.cn,
        "api": champ.key,
        "tags": champ.tags,
        "needs": "＋".join(sorted(champ.needs().keys())) or "通用",
        "round": 2,
        "cards": [
            {
                "name": a.name,
                "rarity": a.rarity_cn,
                "icon": icon_rel(a.icon_path),
                "score": next((r.score for r in recs if r.aug.api == a.api), 0.0),
                "grade": next((r.grade for r in recs if r.aug.api == a.api), "?"),
                "rank": next((i for i, r in enumerate(recs, 1) if r.aug.api == a.api), 0),
            }
            for a in offered
        ],
        "rows": [
            {
                "text": r["text"].rstrip(),
                "tone": r.get("tone", "sub"),
                "size": r.get("size", 14),
                "icon": icon_rel(r.get("icon")),
            }
            for r in rows
        ],
        "recommended": recs[0].aug.name if recs else "",
        "build": [i.name for i in (bl.core[0] if bl else [])],
        "build_icons": [icon_rel(i.icon_path) for i in (bl.core[0] if bl else [])],
    }


def render_panel(catalog: Catalog, key: str, seed: int, out_png: Path) -> Path | None:
    """用真实浮窗渲染器画一张面板图（不是画饼，是同一段绘制代码）。"""
    from app.overlay import DIM, GOLD, GREY, TEAL, WHITE, Overlay
    from app import capture

    capture.set_dpi_aware()
    sc = scenario(catalog, build_data.BuildIndex(), key, seed)
    if not sc:
        return None
    tone = {"title": GOLD, "hot": TEAL, "rec": WHITE, "reason": GREY, "label": DIM, "sub": GREY, "faint": DIM}

    ov = Overlay().start()
    if not ov.hwnd:
        return None
    ov.show(
        [
            {
                "text": r["text"],
                "color": tone.get(r["tone"], GREY),
                "size": r["size"],
                "icon": (ROOT / r["icon"][3:]) if r["icon"] else None,
            }
            for r in sc["rows"]
        ],
        seconds=1,
    )
    size = ov.render_png(out_png, extra_width=24)
    ov.hide()
    return out_png if size else None


def inline_icons(scenes: list[dict]) -> int:
    """把 "../data/..." 换成 data:image/png;base64，让 HTML 变成单文件自包含。

    为什么必须这么做：预览面板是把 HTML 塞进沙箱 iframe 打开的，
    向上跳一级目录（../data/icons/）会被拦掉，页面里所有 <img> 就全裂。
    内联之后双击、预览、发给别人都不可能再裂。
    """
    cache: dict[str, str] = {}

    def fix(rel: str) -> str:
        if not rel or not rel.startswith("../"):
            return rel
        if rel in cache:
            return cache[rel]
        p = ROOT / rel[3:]
        # 太小基本就是下载来的 404 页面，宁可不显示也不要裂图
        if not p.is_file() or p.stat().st_size < 200:
            cache[rel] = ""
            return ""
        cache[rel] = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii")
        return cache[rel]

    for s in scenes:
        for c in s["cards"]:
            c["icon"] = fix(c["icon"])
        for r in s["rows"]:
            r["icon"] = fix(r["icon"])
        s["build_icons"] = [fix(x) for x in s.get("build_icons") or []]
    return len(cache)


HTML_HEAD = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>海克斯大乱斗助手 · 效果预览</title>
<style>
  :root{
    --bg:#0b1116; --panel:#0e1418f2; --gold:#ffd76e; --teal:#9fe1cb; --white:#e8e8ec;
    --grey:#a0a0aa; --dim:#787882; --line:#ffffff14;
  }
  *{box-sizing:border-box}
  body{margin:0;background:radial-gradient(120% 90% at 50% 0%,#16232b 0%,#0a0f13 60%,#070a0d 100%);
       color:var(--white);font-family:"Microsoft YaHei UI","PingFang SC",system-ui,sans-serif;
       min-height:100vh;padding:28px 20px 48px}
  .wrap{max-width:1080px;margin:0 auto}
  h1{font-size:19px;font-weight:600;margin:0 0 4px;letter-spacing:.3px}
  .sub{color:var(--dim);font-size:12.5px;margin-bottom:18px;line-height:1.7}
  .chips{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}
  .chip{padding:6px 13px;border-radius:999px;border:1px solid var(--line);background:#ffffff08;
        color:var(--grey);font-size:13px;cursor:pointer;transition:.15s;user-select:none}
  .chip:hover{background:#ffffff12;color:var(--white)}
  .chip.on{background:linear-gradient(180deg,#ffe6a8,#e8bd58);color:#20180a;border-color:#e8bd58;font-weight:600}
  .stage{position:relative;aspect-ratio:16/9;border-radius:14px;overflow:hidden;
         border:1px solid var(--line);box-shadow:0 24px 60px -30px #000}
  .game{position:absolute;inset:0;background:
        radial-gradient(70% 60% at 50% 78%,#1d3a3a 0%,transparent 70%),
        linear-gradient(180deg,#0d1a22 0%,#132a2e 45%,#0a1418 100%)}
  .ice{position:absolute;inset:0;opacity:.5;
       background:repeating-linear-gradient(115deg,#ffffff06 0 2px,transparent 2px 26px)}
  .hud{position:absolute;left:50%;bottom:14px;transform:translateX(-50%);display:flex;gap:7px}
  .slot{width:34px;height:34px;border-radius:7px;background:#00000066;border:1px solid #ffffff1f}
  .cards{position:absolute;left:50%;bottom:66px;transform:translateX(-50%);display:flex;gap:16px}
  .card{position:relative;width:150px;border-radius:10px;overflow:hidden;background:#0b1114ee;border:1px solid #ffffff26;
        box-shadow:0 16px 34px -18px #000;transition:.18s}
  .rank{position:absolute;left:8px;top:8px;width:20px;height:20px;border-radius:6px;display:flex;
        align-items:center;justify-content:center;font-size:11px;font-weight:700;color:#20180a;
        background:linear-gradient(180deg,#ffe6a8,#e8bd58)}
  .card:not(.pick) .rank{background:#ffffff1f;color:var(--grey)}
  .card.pick{border-color:var(--gold);box-shadow:0 0 0 1px var(--gold),0 18px 40px -18px #000}
  .card .art{height:66px;display:flex;align-items:center;justify-content:center;
             background:linear-gradient(180deg,#182a33,#0d161b)}
  .card .art img{width:44px;height:44px;border-radius:8px;object-fit:cover}
  .card .nm{padding:8px 10px 3px;font-size:13px;font-weight:600;text-align:center}
  .card .meta{padding:0 10px 9px;font-size:11px;color:var(--dim);text-align:center}
  .overlay{position:absolute;left:50%;top:22px;transform:translateX(-50%);width:390px;
           background:var(--panel);border:1px solid #ffffff1a;border-radius:10px;padding:12px 14px;
           backdrop-filter:blur(2px);box-shadow:0 18px 44px -20px #000}
  .row{display:flex;align-items:center;gap:8px;line-height:1.35;padding:1px 0}
  .row img{width:26px;height:26px;border-radius:6px;flex:none;object-fit:cover}
  .row.title{font-size:15px;font-weight:700;color:var(--gold);margin-bottom:4px}
  .row.hot{font-size:13.5px;color:var(--teal)}
  .row.rec{font-size:13.5px;color:var(--white)}
  .row.reason{font-size:11.5px;color:var(--grey);padding-left:34px}
  .row.label{font-size:11.5px;color:var(--dim);margin-top:9px;border-top:1px solid var(--line);padding-top:8px}
  .row.sub{font-size:11.5px;color:var(--grey)}
  .row.faint{font-size:11.5px;color:var(--dim)}
  .note{margin-top:16px;font-size:12px;color:var(--dim);line-height:1.9}
  .note b{color:var(--grey);font-weight:600}
  .kbd{display:inline-block;padding:1px 6px;border:1px solid #ffffff26;border-radius:4px;
       background:#ffffff0a;font-size:11px;color:var(--grey)}
</style></head><body><div class="wrap">
<h1>海克斯大乱斗助手 · 浮窗效果预览</h1>
<div class="sub">数据：强化目录与表现分来自 op.gg / 官方资源（16.23.1），出装为 op.gg 该英雄的主路线。
下面这张面板是逐行复刻游戏内浮窗的排版，灰底处是模拟的对局画面。
图标已内联进本页，单独拷走或双击打开也不会缺图。</div>
<div class="chips" id="chips"></div>
<div class="stage">
  <div class="game"></div><div class="ice"></div>
  <div class="overlay" id="panel"></div>
  <div class="cards" id="cards"></div>
  <div class="hud" id="hud"></div>
</div>
<div class="note">
  <b>游戏内怎么用：</b>开局或升级到 7/11/15 级弹出三张卡时按 <span class="kbd">F6</span>，
  工具截取屏幕上的三张卡名做 OCR，认出后立刻在这个位置弹出推荐；<span class="kbd">F7</span> 收起，25 秒后自动消失。<br>
  <b>为什么出装和强化要一起看：</b>拿到"焚天"这类依赖普攻/技能循环的强化，核心装的选择会变；
  反过来，如果这局三张卡都偏防守，出装就该往坦度倾斜。两段放在同一块面板里，才不用来回切页面。
</div>
</div>
<script>
const DATA = __DATA__;
const chips = document.getElementById('chips');
const panel = document.getElementById('panel');
const cards = document.getElementById('cards');
const hud = document.getElementById('hud');
hud.innerHTML = Array.from({length:6},()=>'<div class="slot"></div>').join('');
let cur = 0;
function draw(i){
  cur = i;
  const d = DATA[i];
  chips.querySelectorAll('.chip').forEach((c,j)=>c.classList.toggle('on', j===i));
  panel.innerHTML = d.rows.map(r=>{
    const img = r.icon ? `<img src="${r.icon}" alt="" onerror="this.remove()">` : '';
    const txt = r.text.replace(/^[ ]+/, '');
    return `<div class="row ${r.tone}" style="font-size:${r.size}px">${img}<span>${txt}</span></div>`;
  }).join('');
  cards.innerHTML = d.cards.map(c=>{
    const pick = c.name === d.recommended ? ' pick' : '';
    const art = c.icon ? `<img src="${c.icon}" alt="" onerror="this.remove()">` : '';
    return `<div class="card${pick}"><div class="rank">${c.rank}</div><div class="art">${art}</div>
      <div class="nm">${c.name}</div><div class="meta">${c.rarity} · ${c.score.toFixed(0)} 分 · ${c.grade}</div></div>`;
  }).join('');
}
DATA.forEach((d,i)=>{
  const b = document.createElement('div');
  b.className = 'chip'; b.textContent = d.champion;
  b.onclick = ()=>draw(i);
  chips.appendChild(b);
});
draw(0);
</script></body></html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--champion", default="Aatrox")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--html", default=str(DEMO_DIR / "preview.html"))
    ap.add_argument("--png", default=str(DEBUG_DIR / "panel.png"))
    args = ap.parse_args()

    catalog = Catalog()
    builds = build_data.BuildIndex()
    if not len(builds):
        print("data/builds.json 为空，先跑 tools/fetch_builds.py")

    print(f"目录 {len(catalog.augments)} 条强化 / 出装库 {len(builds)} 个英雄（op.gg {builds.version}）")
    sc = scenario(catalog, builds, args.champion, args.seed)
    if not sc:
        print(f"找不到英雄 {args.champion}")
        return 2
    print(f"\n=== {sc['champion']}（{sc['tags'][0]}） 三张卡 ===")
    for c in sc["cards"]:
        print(f"  {c['name']:<10} {c['rarity']:<3} {c['score']:5.1f} 分  {c['grade']}")
    print("\n=== 浮窗内容 ===")
    for r in sc["rows"]:
        print("  " + r["text"])

    png = render_panel(catalog, args.champion, args.seed, Path(args.png))
    print(f"\n面板渲染：{png}")

    scenes = []
    for n, key in enumerate(SHOWCASE):
        s = scenario(catalog, builds, key, args.seed * 31 + n * 13)
        if s:
            scenes.append(s)
    inlined = inline_icons(scenes)
    html = HTML_HEAD.replace("__DATA__", json.dumps(scenes, ensure_ascii=False))
    out = Path(args.html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    kb = out.stat().st_size // 1024
    print(f"HTML 预览：{out}（{len(scenes)} 个英雄可切换，{inlined} 张图标已内联，{kb} KB 单文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
