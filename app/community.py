"""社区统计：别人打出来的对局汇总。

和 local（自己）是同一类东西，只是样本来自所有开了上传的人。服务端已经卡过
"每个组合至少 30 次选择"，这里再按样本量收缩一次——20 个人和 200 个人
说话的分量不该一样。

口径和 local 保持一致：把胜率换算成"这个英雄身上的表现分"，再用
n/(n+60) 权重混进基础强度，封顶 25%。这样 op.gg 的大样本永远是主导，
社区数据只在它没覆盖到的地方（44% 覆盖率）补空白。
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import DATA

FILE_NAME = "community_stats.json"
PRIOR = 60.0          # picks = 60 时权重才到 0.5
MAX_W = 0.25          # 封顶，别让几十个朋友压过 op.gg
BASE_PERF = 78.0      # 胜率 50% 时的表现分基准（和 local 一致）
SPREAD = 60.0         # 胜率每差 1 个百分点，表现分差 0.6

_CACHE: dict[str, tuple[float, dict]] = {}


def path_of(data_dir: Path | None = None) -> Path:
    return Path(data_dir or DATA) / FILE_NAME


def load(data_dir: Path | None = None) -> dict | None:
    p = path_of(data_dir)
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return None
    key = str(p)
    hit = _CACHE.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict) or not isinstance(data.get("champions"), dict):
        return None
    _CACHE[key] = (mtime, data)
    return data


def row(champ_key: str, aug_api: str, data_dir: Path | None = None) -> tuple[int, int] | None:
    """返回 (picks, wins)；本英雄没有就退到全英雄兜底。"""
    data = load(data_dir)
    if not data:
        return None
    champs = data["champions"]
    bucket = champs.get(champ_key) or {}
    cell = (bucket.get("augs") if isinstance(bucket, dict) else None) or {}
    hit = (cell or {}).get(aug_api) if isinstance(cell, dict) else None
    if not hit:
        glob = champs.get("__global__") or {}
        cell = glob.get("augs") if isinstance(glob, dict) else None
        hit = (cell or {}).get(aug_api) if isinstance(cell, dict) else None
    if not isinstance(hit, dict):
        return None
    try:
        return int(hit.get("picks") or 0), int(hit.get("wins") or 0)
    except (TypeError, ValueError):
        return None


def mean_win(data_dir: Path | None = None) -> float:
    data = load(data_dir)
    try:
        v = float((data or {}).get("mean_win"))
        if 0.2 <= v <= 0.8:
            return v
    except (TypeError, ValueError):
        pass
    return 0.5


def perf_for(champ_key: str, aug_api: str, data_dir: Path | None = None) -> tuple[float, int] | None:
    """社区胜率 → 表现分。样本太少返回 None。"""
    hit = row(champ_key, aug_api, data_dir)
    if not hit:
        return None
    picks, wins = hit
    if picks < 30:
        return None
    wr = wins / picks
    perf = BASE_PERF + (wr - mean_win(data_dir)) * 100 * 0.6
    return max(0.0, min(120.0, perf)), picks


def weight(picks: int) -> float:
    if picks <= 0:
        return 0.0
    return min(MAX_W, picks / (picks + PRIOR))


def summary(data_dir: Path | None = None) -> str:
    data = load(data_dir)
    if not data:
        return ""
    patch = data.get("patch") or "?"
    games = data.get("games") or 0
    picks = data.get("picks") or 0
    return f"{patch} {games} 局 / {picks} 条样本"
