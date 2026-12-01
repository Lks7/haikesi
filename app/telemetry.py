"""匿名上传对局：只传"英雄 + 强化 + 胜负"，昵称和 puuid 永远不出本机。

为什么不直接传 matches.jsonl：
  那份文件里有十个人的昵称（`xxx#12345`）、队伍、装备、KDA。聚合统计只需要
  「谁拿了哪几张强化、这局赢没赢」，其余字段多传一个就多一份泄露风险。
  所以这里是白名单式重建：只从记录里挑 champ / augs / win 三个字段。

上传是"可缺席"的：
  断网、服务端挂了、token 错了，都不影响本地战报和推荐。传不上去就留在
  matches.jsonl 里，下次启动再试；已传过的 gid 记在 uploaded.json，不会重复。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

from . import netcfg
from .config import DATA
from .version import VERSION

# 只用于把 game_id 变成不可逆的短 id，方便服务端去重。
# 不是密钥——它只保证"同一局算出来一样、和别人算出来不一样"，不承担保密职责。
SALT = "aram-helper/gid/v1"

UPLOADED = "uploaded.json"
BATCH = 50
KEEP_UPLOADED = 5000
MAX_BODY = 1024 * 1024
UA = f"ARAMHelper/{VERSION}"

# 和 updater 一样绕开系统代理：这是国内裸 IP，走玩家的代理没有好处
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def gid_of(game_id: str) -> str:
    return hashlib.sha256((SALT + str(game_id)).encode("utf-8")).hexdigest()[:16]


def sanitize(rec) -> dict | None:
    """MatchRecord → 最小上报体。不够完整就返回 None，宁可不传。"""
    game_id = getattr(rec, "game_id", "")
    win = getattr(rec, "win", None)
    me = getattr(rec, "me", None)
    if not game_id or win is None or me is None:
        return None
    my_team = getattr(me, "team", "")
    if not my_team:
        return None                     # 不知道队伍就没法把胜负分给每个人
    players = []
    for p in getattr(rec, "players", []) or []:
        augs = list(getattr(p, "augments", []) or [])[:8]
        team = getattr(p, "team", "")
        champ = getattr(p, "champion_key", "")
        if not augs or not team or not champ:
            continue
        players.append({
            "champ": champ,
            "augs": augs,
            # 每个人自己的胜负：同队跟 rec.win，对面反过来
            "win": bool(win) if team == my_team else (not bool(win)),
        })
    if len(players) < 2:                # 只读到一两个人，说明这局数据不全
        return None
    ts = str(getattr(rec, "ts", "") or "")
    return {"gid": gid_of(game_id), "patch": "", "ts": ts[:32], "players": players}


def _uploaded_path(data_dir: Path) -> Path:
    return data_dir / UPLOADED


def _load_uploaded(data_dir: Path) -> dict:
    try:
        raw = json.loads(_uploaded_path(data_dir).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_uploaded(data_dir: Path, seen: dict) -> None:
    items = list(seen.items())[-KEEP_UPLOADED:]      # 只留最近 5000 条，别无限长
    path = _uploaded_path(data_dir)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(dict(items), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def pending(data_dir: Path | None = None, limit: int = 400,
            patch: str = "") -> list[dict]:
    """从 matches.jsonl 里挑还没传过的局。"""
    data_dir = Path(data_dir or DATA)
    seen = _load_uploaded(data_dir)
    path = data_dir / "matches.jsonl"
    if not path.exists():
        return []
    out: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            lines = deque(f, maxlen=limit)
    except OSError:
        return []
    for line in lines:
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        snap = _Snapshot(obj)
        rec = sanitize(snap)
        if rec is None or rec["gid"] in seen:
            continue
        if patch:
            rec["patch"] = patch
        out.append(rec)
    return out


class _Snapshot:
    """把 dict 包成 sanitize 认识的样子。

    为什么不直接 import postgame.MatchRecord 再 from_dict：
    上传是可选功能，不该为了它把整个解析层拖进来（也会形成 import 环）。
    """

    def __init__(self, raw: dict) -> None:
        self.game_id = str(raw.get("game_id") or "")
        self.ts = str(raw.get("ts") or "")
        self.win = raw.get("win")
        me = None
        players = []
        for p in raw.get("players") or []:
            if not isinstance(p, dict):
                continue
            line = _Line(p)
            players.append(line)
            if line.is_me:
                me = line
        self.players = players
        self.me = me


class _Line:
    def __init__(self, raw: dict) -> None:
        self.champion_key = str(raw.get("champion_key") or "")
        self.augments = [str(a) for a in (raw.get("augments") or [])]
        self.team = raw.get("team")
        self.is_me = bool(raw.get("is_me"))


def flush(cfg=None, data_dir: Path | None = None, base: str = "", token: str = "",
          timeout: float = 15.0) -> tuple[int, str]:
    """上传一批。返回 (成功局数, 说明)。任何失败都只返回说明，不抛。"""
    data_dir = Path(data_dir or DATA)
    base = (base or netcfg.endpoint(cfg, data_dir)).rstrip("/")
    token = token or netcfg.token(cfg, data_dir)
    if not base:
        return 0, "未配置服务器"
    if not netcfg.upload_enabled(cfg, data_dir):
        return 0, "已关闭上传"

    patch = ""
    try:
        manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
        patch = str(manifest.get("patch") or "")
    except Exception:  # noqa: BLE001
        try:
            patch = str(json.loads((data_dir / "update_state.json").read_text(encoding="utf-8")).get("patch") or "")
        except Exception:  # noqa: BLE001
            patch = ""

    if not patch:
        # 不知道是哪个版本就先别传：服务端按 patch 分区统计，混版本的数据没有意义
        return 0, "还不知道版本号（等数据更新跑一次）"
    batch = pending(data_dir, patch=patch)[:BATCH]
    if not batch:
        return 0, "没有新对局"

    body = json.dumps({"schema": 1, "client": VERSION, "matches": batch},
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_BODY:
        batch = batch[:20]
        body = json.dumps({"schema": 1, "client": VERSION, "matches": batch},
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json", "Content-Encoding": "gzip",
               "User-Agent": UA}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + "/v1/matches", data=gzip.compress(body),
                                 headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(64 * 1024)
    except urllib.error.HTTPError as exc:
        return 0, f"服务端拒绝（HTTP {exc.code}）"
    except urllib.error.URLError as exc:
        return 0, f"连不上（{exc.reason}）"
    except OSError as exc:
        return 0, str(exc)

    try:
        reply = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return 0, "服务端回了个看不懂的东西"
    if not reply.get("ok"):
        return 0, str(reply.get("error") or "服务端说不行")

    seen = _load_uploaded(data_dir)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    for rec in batch:
        seen[rec["gid"]] = now
    _save_uploaded(data_dir, seen)
    return len(batch), f"新 {reply.get('accepted', 0)} 重复 {reply.get('dups', 0)}"
