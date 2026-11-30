"""本机实测样本：把每局"我拿了什么、赢没赢"攒起来，反补 op.gg 的缺口。

为什么单独一层：op.gg 对「英雄 × 强化」有收录门槛，平均只有 44% 的组合有数据，
冷门英雄更少；而你自己打出来的对局正好补的就是这块空白。但单局胜负噪声极大
（队友、操作、阵容都算），所以这里的数字绝不能直接当排名用——只在样本够多时
做小幅修正，权重封顶 35%。

存储刻意做成"只增不改"的扁平结构，坏了手删一个文件就回到初始状态：
    data/local_stats.json
    {"version": 1, "champions": {"136": {"games": 3, "wins": 2,
                                        "augs": {"Arena_...": {"picks": 2, "wins": 1}}}}}
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .config import DATA

FILE_NAME = "local_stats.json"
VERSION = 1

# 这几个常量决定"本机数据能有多大话语权"，改动前先想清楚：
#   MIN_PICKS 太小 → 打两局就开始改排名，纯噪声；
#   PRIOR 是先验局数，picks = PRIOR 时本地权重才到 0.5；
#   MAX_W 封顶，保证 op.gg 的大样本永远是主导。
MIN_PICKS = 4
PRIOR = 10.0
MAX_W = 0.35

_CACHE: dict[str, tuple[float, dict]] = {}


def path_of(data_dir: Path | None = None) -> Path:
    return Path(data_dir or DATA) / FILE_NAME


def load(data_dir: Path | None = None) -> dict:
    p = path_of(data_dir)
    key = str(p)
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {"version": VERSION, "champions": {}}
    hit = _CACHE.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict) or "champions" not in data:
        data = {"version": VERSION, "champions": {}}
    _CACHE[key] = (mtime, data)
    return data


def save(data: dict, data_dir: Path | None = None) -> Path:
    p = path_of(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    data["version"] = VERSION
    data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    _CACHE.pop(str(p), None)
    return p


def apply_game(
    champion_id: int | str,
    augments: list[str],
    win: bool | None,
    data_dir: Path | None = None,
) -> tuple[dict, bool]:
    """记一局。返回 (更新后的数据, 是否真的写入了)。

    没读到实际拿的强化、或者不知道胜负时**不写**——宁缺勿滥，
    否则"拿了但没记胜"的条目会把胜率往下拽。
    """
    if not augments or win is None:
        return load(data_dir), False
    data = load(data_dir)
    ch = data.setdefault("champions", {}).setdefault(str(champion_id), {})
    ch["games"] = int(ch.get("games") or 0) + 1
    ch["wins"] = int(ch.get("wins") or 0) + (1 if win else 0)
    bucket = ch.setdefault("augs", {})
    for api in augments:
        row = bucket.setdefault(api, {"picks": 0, "wins": 0})
        row["picks"] = int(row.get("picks") or 0) + 1
        row["wins"] = int(row.get("wins") or 0) + (1 if win else 0)
    save(data, data_dir)
    return data, True


def row(data: dict, champion_id: int | str, api: str) -> dict | None:
    ch = (data.get("champions") or {}).get(str(champion_id)) or {}
    got = (ch.get("augs") or {}).get(api)
    if not isinstance(got, dict):
        return None
    picks = int(got.get("picks") or 0)
    if picks <= 0:
        return None
    return {"picks": picks, "wins": int(got.get("wins") or 0)}


def champion_games(data: dict, champion_id: int | str) -> int:
    ch = (data.get("champions") or {}).get(str(champion_id)) or {}
    return int(ch.get("games") or 0)


def totals(data: dict) -> tuple[int, int]:
    games = wins = 0
    for ch in (data.get("champions") or {}).values():
        games += int(ch.get("games") or 0)
        wins += int(ch.get("wins") or 0)
    return games, wins


def win_rate(data: dict) -> float | None:
    games, wins = totals(data)
    if games < 5:          # 少于 5 局算出来的胜率没有意义，别拿去中心化
        return None
    return wins / games


def weight(picks: int) -> float:
    return min(MAX_W, picks / (picks + PRIOR))


def blend(perf: float, row_: dict | None, base_wr: float | None) -> tuple[float, float]:
    """把本机胜率混进 op.gg 的表现分。返回 (新 perf, 实际权重)。

    用"相对我自己平均胜率的偏差"而不是绝对胜率：大乱斗胜率长期会贴近 50%，
    但如果你这几局整体偏输，绝对胜率会把所有强化一起压低，那不是卡的问题。
    """
    if not row_ or row_["picks"] < MIN_PICKS:
        return perf, 0.0
    wr = row_["wins"] / row_["picks"]
    center = base_wr if base_wr is not None else 0.5
    w = weight(row_["picks"])
    # 胜率偏差换算到 perf 的尺度：10 个百分点 ≈ 6 分（op.gg 的 perf 标准差约 6~8）
    local_perf = perf + (wr - center) * 100 * 0.6
    return perf * (1 - w) + local_perf * w, w
