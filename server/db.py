"""服务端存储：SQLite 两张表，够用到几百人。

为什么不用 PostgreSQL / MySQL：
  这里每天也就一两万行（100 人 × 5 局 × 30 条），SQLite 单文件读写完全够，
  备份就是 cp 一个文件，机器挂了拷走就能恢复。上数据库服务只会多一个要维护的东西。

表结构刻意分两层：
  matches  一局一行，只用来去重（gid 主键）和统计总量，查不到任何个人信息
  lines    一人一强化一行，聚合直接 GROUP BY，不存对局 id
             —— 想从聚合数据反推"某个人某局拿了什么"是做不到的
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    gid        TEXT PRIMARY KEY,
    patch      TEXT NOT NULL,
    ts         TEXT,
    n_players  INTEGER NOT NULL DEFAULT 0,
    ip_hash    TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lines (
    patch TEXT NOT NULL,
    champ TEXT NOT NULL,
    aug   TEXT NOT NULL,
    win   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_lines_patch_champ ON lines(patch, champ, aug);
CREATE INDEX IF NOT EXISTS ix_matches_patch ON matches(patch);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=8.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def insert_match(conn: sqlite3.Connection, match: dict, ip_hash: str = "") -> bool:
    """写一局。返回 True 表示新入库，False 表示这个 gid 已经有了。

    去重放在主键上而不是先 SELECT 再 INSERT：两个客户端同时传同一局
    （同一台机器重装、或者两个人都在同一局里）也不会写两遍。
    """
    gid = match["gid"]
    players = match.get("players") or []
    try:
        with conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO matches (gid, patch, ts, n_players, ip_hash, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (gid, match["patch"], match.get("ts", ""), len(players), ip_hash, _now()),
            )
            if cur.rowcount == 0:
                return False
            rows = []
            for p in players:
                win = 1 if p.get("win") else 0
                for aug in p.get("augs") or []:
                    rows.append((match["patch"], p["champ"], aug, win))
            if rows:
                conn.executemany("INSERT INTO lines (patch, champ, aug, win) VALUES (?,?,?,?)", rows)
        return True
    except sqlite3.Error:
        return False


def aggregate(conn: sqlite3.Connection, patch: str, min_picks: int = 30,
              min_picks_global: int = 200) -> dict:
    """生成下发给客户端的社区统计。

    两个口径分开：champ+aug 是本英雄实测（样本门槛 30），
    aug 单独一份是全英雄兜底（门槛 200），给冷门英雄用。
    没到门槛的组合直接不出现——宁可让客户端继续用 op.gg，
    也不要把 5 个人的胜负当成"统计"。
    """
    champs: dict[str, dict] = {}
    total_picks = 0
    total_wins = 0
    for champ, aug, picks, wins in conn.execute(
        "SELECT champ, aug, COUNT(*), SUM(win) FROM lines WHERE patch=? "
        "GROUP BY champ, aug HAVING COUNT(*)>=?",
        (patch, min_picks),
    ):
        champs.setdefault(champ, {"augs": {}})["augs"][aug] = {"picks": picks, "wins": wins or 0}
    for aug, picks, wins in conn.execute(
        "SELECT aug, COUNT(*), SUM(win) FROM lines WHERE patch=? GROUP BY aug HAVING COUNT(*)>=?",
        (patch, min_picks_global),
    ):
        champs.setdefault("__global__", {"augs": {}})["augs"][aug] = {"picks": picks, "wins": wins or 0}

    row = conn.execute(
        "SELECT COUNT(*), SUM(win) FROM lines WHERE patch=?", (patch,)
    ).fetchone()
    if row and row[0]:
        total_picks, total_wins = int(row[0]), int(row[1] or 0)

    games = conn.execute("SELECT COUNT(*) FROM matches WHERE patch=?", (patch,)).fetchone()[0]
    return {
        "schema": 1,
        "patch": patch,
        "generated_at": _now(),
        "min_picks": min_picks,
        "min_picks_global": min_picks_global,
        "games": games,
        "picks": total_picks,
        "mean_win": round(total_wins / total_picks, 4) if total_picks else None,
        "champions": champs,
    }


def patches(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for patch, games, lines in conn.execute(
        "SELECT m.patch, COUNT(*), COALESCE((SELECT COUNT(*) FROM lines l WHERE l.patch=m.patch),0)"
        " FROM matches m GROUP BY m.patch ORDER BY m.patch DESC"
    ):
        out.append({"patch": patch, "games": games, "picks": lines})
    return out


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")
