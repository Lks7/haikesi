#!/usr/bin/env python3
"""海克斯大乱斗助手的数据服务：静态数据 + 战绩收集 + 聚合下发。

只依赖标准库（http.server + sqlite3 + hmac），Ubuntu 22.04 自带 python3.10
直接就能跑，不用 pip、不用 Docker、不用数据库服务。裸 IP + 8787 端口即可，
不依赖域名和备案。

    python3 server/app.py --init           # 第一次：生成 token 和 config.json
    python3 server/app.py                  # 启动（默认 0.0.0.0:8787）
    python3 server/app.py --port 9000

接口（全部 JSON，带 X-Sign 签名）：
    GET  /healthz               探活 + 当前 patch + 已收局数
    GET  /v1/manifest.json      数据版本清单（含每个文件的 sha256）
    GET  /v1/data/<name>        静态数据文件（只允许 manifest 里列出的名字）
    GET  /v1/icons.zip          图标整包
    GET  /v1/community.json     社区聚合统计
    POST /v1/matches            上传脱敏对局（gzip + Bearer token）

签名只在有这个共享 token 时才做，客户端也只在配了 token 时校验。
它防的是运营商插广告、半路改包，不防把 exe 拆开的人——那类人最多能伪造上传，
服务端还有结构校验、gid 去重和每 IP 限流。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    from . import db
except ImportError:  # 直接用 python server/app.py 跑
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import db  # type: ignore[no-redef]

SCHEMA = 1
PUBLIC_FILES = ("augments.json", "augment_stats.json", "builds.json", "items.json", "champions.json")
MAX_DECOMPRESSED = 4 * 1024 * 1024
MAX_MATCHES_PER_POST = 60

DEFAULT_CONFIG = {
    "token": "",
    "port": 8787,
    "public": "public",
    "db": "state/aram.db",
    "min_picks": 30,
    "min_picks_global": 200,
    "max_body": 1024 * 1024,
    "aggregate_every": 900,
}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------- 配置 ----------------

def load_config(path: Path, create: bool = False) -> dict:
    if not path.exists():
        if not create:
            raise SystemExit(f"找不到配置文件 {path}，先跑一次 --init")
        cfg = dict(DEFAULT_CONFIG)
        cfg["token"] = secrets.token_hex(16)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"已生成 {path}")
        log(f"共享 token：{cfg['token']}")
        log("把这个 token 填进客户端 data/net.json 的 token 字段（随包发，不要提交到 git）")
        return cfg
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(json.loads(path.read_text(encoding="utf-8")))
    return cfg


def resolve(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (base / p)


# ---------------- 请求校验 ----------------

def clean_match(raw) -> dict | None:
    """只保留协议里约定的字段，多一个都不要。

    这不只是"防脏数据"：上传端将来改字段、或者有人手工构造请求，
    都不该让服务端多存下任何东西——库里只该有英雄、强化、胜负。
    """
    if not isinstance(raw, dict):
        return None
    gid = raw.get("gid")
    patch = raw.get("patch")
    if not isinstance(gid, str) or not (4 <= len(gid) <= 64):
        return None
    if not isinstance(patch, str) or not (2 <= len(patch) <= 24):
        return None
    players_raw = raw.get("players")
    if not isinstance(players_raw, list) or not players_raw:
        return None
    players = []
    for p in players_raw[:10]:
        if not isinstance(p, dict):
            continue
        champ = p.get("champ")
        augs = p.get("augs")
        win = p.get("win")
        if not isinstance(champ, str) or not (1 <= len(champ) <= 40):
            continue
        if not isinstance(augs, list) or not isinstance(win, bool):
            continue
        clean_augs = [a for a in augs[:8] if isinstance(a, str) and 1 <= len(a) <= 64]
        if not clean_augs:
            continue
        players.append({"champ": champ, "augs": clean_augs, "win": win})
    if not players:
        return None
    ts = raw.get("ts")
    return {
        "gid": gid,
        "patch": patch,
        "ts": ts[:32] if isinstance(ts, str) else "",
        "players": players,
    }


# ---------------- HTTP ----------------

class Handler(BaseHTTPRequestHandler):
    server_version = "ARAMData/1"
    protocol_version = "HTTP/1.1"

    # 由 make_server() 注入
    cfg: dict = {}
    public: Path = Path("public")
    token: str = ""
    db_path: Path = Path("state/aram.db")
    manifest_cache: dict = {"mtime": 0.0, "data": None}
    rate: dict[str, deque] = {}
    rate_lock = threading.Lock()
    dirty = threading.Event()

    # ---- 基础 ----
    def log_message(self, fmt, *args):  # 默认日志太吵，只留错误
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json",
              extra: dict | None = None, etag: str = "") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        if etag:
            self.send_header("ETag", etag)
        if self.token:
            self.send_header("X-Sign", "sha256=" + hmac.new(
                self.token.encode(), body, hashlib.sha256).hexdigest())
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code: int, obj: dict, etag: str = "") -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(), "application/json", etag=etag)

    def _err(self, code: int, msg: str) -> None:
        self._json(code, {"ok": False, "error": msg})

    def _allowed(self) -> bool:
        """每 IP 每分钟 60 次。内存里的滑动窗口，重启即清零，够用。"""
        ip = self.client_address[0]
        t = time.time()
        with self.rate_lock:
            q = self.rate.setdefault(ip, deque())
            while q and t - q[0] > 60:
                q.popleft()
            if len(q) >= 60:
                return False
            q.append(t)
        return True

    # ---- GET ----
    def do_GET(self) -> None:  # noqa: N802
        if not self._allowed():
            return self._err(429, "too many requests")
        path = urlparse(self.path).path
        if path == "/healthz":
            return self._health()
        if path == "/v1/manifest.json":
            return self._manifest()
        if path.startswith("/v1/data/"):
            return self._data(path[len("/v1/data/"):])
        if path == "/v1/icons.zip":
            return self._file(self.public / "icons.zip", "application/zip")
        if path == "/v1/community.json":
            return self._community()
        return self._err(404, "not found")

    def _health(self) -> None:
        m = self._manifest_data()
        games = 0
        try:
            conn = db.connect(self.db_path)
            games = conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        self._json(200, {"ok": True, "patch": (m or {}).get("patch", ""), "games": games,
                         "now": now(), "schema": SCHEMA})

    def _manifest_data(self) -> dict | None:
        p = self.public / "manifest.json"
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return None
        cache = Handler.manifest_cache
        if cache["data"] is None or cache["mtime"] != mtime:
            try:
                cache["data"] = json.loads(p.read_text(encoding="utf-8"))
                cache["mtime"] = mtime
            except Exception:  # noqa: BLE001
                return None
        return cache["data"]

    def _manifest(self) -> None:
        p = self.public / "manifest.json"
        if not p.exists():
            return self._err(404, "manifest 还没发布，先跑 server/publish.py")
        body = p.read_bytes()
        etag = '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send(200, body, etag=etag)

    def _data(self, name: str) -> None:
        if name not in PUBLIC_FILES:
            return self._err(404, "unknown file")
        m = self._manifest_data() or {}
        allowed = {f["name"] for f in m.get("files", [])}
        if name not in allowed:
            return self._err(404, "not in manifest")
        return self._file(self.public / name)

    def _file(self, path: Path, ctype: str = "application/json") -> None:
        try:
            body = path.read_bytes()
        except OSError:
            return self._err(404, "not found")
        etag = '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send(200, body, ctype, etag=etag)

    def _community(self) -> None:
        q = parse_qs(urlparse(self.path).query)
        want = (q.get("patch") or [""])[0]
        p = self.public / "community.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return self._json(200, {"schema": SCHEMA, "patch": "", "champions": {},
                                    "note": "还没有足够的样本"})
        if want and data.get("patch") != want:
            return self._json(200, {"schema": SCHEMA, "patch": data.get("patch", ""),
                                    "champions": {}, "note": "版本不匹配"})
        return self._json(200, data)

    # ---- POST ----
    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/v1/matches":
            return self._err(404, "not found")
        if not self._allowed():
            return self._err(429, "too many requests")
        if self.token and not self._auth_ok():
            return self._err(401, "bad token")
        try:
            body = self._read_body()
        except ValueError as exc:
            return self._err(413, str(exc))
        if body is None:
            return self._err(400, "empty body")
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return self._err(400, "bad json")
        matches = payload.get("matches") if isinstance(payload, dict) else None
        if not isinstance(matches, list) or not matches:
            return self._err(400, "no matches")
        ip_hash = hashlib.sha256(self.client_address[0].encode()).hexdigest()[:12]
        accepted = dups = rejected = 0
        try:
            conn = db.connect(self.db_path)
        except Exception as exc:  # noqa: BLE001
            log(f"数据库打不开：{exc}")
            return self._err(500, "db unavailable")
        try:
            for raw in matches[:MAX_MATCHES_PER_POST]:
                m = clean_match(raw)
                if m is None:
                    rejected += 1
                    continue
                if db.insert_match(conn, m, ip_hash):
                    accepted += 1
                else:
                    dups += 1
        finally:
            conn.close()
        if accepted:
            Handler.dirty.set()
        log(f"上传 {self.client_address[0]}：新 {accepted} 重复 {dups} 丢弃 {rejected}")
        self._json(200, {"ok": True, "accepted": accepted, "dups": dups, "rejected": rejected})

    def _auth_ok(self) -> bool:
        got = self.headers.get("Authorization", "")
        if not got.startswith("Bearer "):
            return False
        return hmac.compare_digest(got[7:].strip(), self.token)

    def _read_body(self) -> bytes | None:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("bad content-length")
        limit = int(Handler.cfg.get("max_body", 1024 * 1024))
        if n <= 0:
            return None
        if n > limit:
            raise ValueError("body too large")
        raw = self.rfile.read(n)
        if (self.headers.get("Content-Encoding") or "").lower() == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:  # noqa: BLE001
                raise ValueError("bad gzip")
            if len(raw) > MAX_DECOMPRESSED:
                raise ValueError("body too large after decompress")
        return raw


# ---------------- 启动 ----------------

def make_server(cfg: dict, host: str = "0.0.0.0", port: int | None = None,
                base: Path | None = None) -> ThreadingHTTPServer:
    base = base or Path(__file__).resolve().parent
    Handler.cfg = cfg
    Handler.token = str(cfg.get("token") or "")
    Handler.public = resolve(base, str(cfg.get("public") or "public"))
    Handler.db_path = resolve(base, str(cfg.get("db") or "state/aram.db"))
    Handler.db_path.parent.mkdir(parents=True, exist_ok=True)
    db.connect(Handler.db_path).close()
    # 注意用 is None 判断：port=0 是"随便给个空闲端口"，测试要用，不能被 or 吃掉
    listen = int(port) if port is not None else int(cfg.get("port") or 8787)
    srv = ThreadingHTTPServer((host, listen), Handler)
    srv.daemon_threads = True
    return srv


def aggregate_loop(stop: threading.Event, interval: float) -> None:
    """有脏数据就每 15 分钟重算一次，没脏数据就跳过。

    放后台线程是因为聚合要扫全表，不能让上传请求等它。
    """
    while not stop.wait(interval):
        if not Handler.dirty.is_set():
            continue
        Handler.dirty.clear()
        try:
            publish_community()
        except Exception as exc:  # noqa: BLE001
            log(f"聚合失败：{exc}")


def publish_community() -> dict:
    # 直接读文件，不用 manifest_cache：发版后缓存可能还是旧的 patch，
    # 拿旧版本号聚合出来的 community.json 会被所有客户端按版本不符丢掉。
    p = Handler.public / "manifest.json"
    m = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    patch = str(m.get("patch") or "")
    conn = db.connect(Handler.db_path)
    try:
        data = db.aggregate(conn, patch, int(Handler.cfg.get("min_picks", 30)),
                            int(Handler.cfg.get("min_picks_global", 200)))
    finally:
        conn.close()
    out = Handler.public / "community.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out)
    log(f"社区统计已更新：{patch} {data['games']} 局 / {data['picks']} 条样本")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="海克斯大乱斗助手数据服务")
    ap.add_argument("--config", default=str(Path(__file__).resolve().parent / "config.json"))
    ap.add_argument("--init", action="store_true", help="生成 config.json 和 token")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--aggregate", action="store_true", help="只跑一次聚合就退出")
    args = ap.parse_args(argv)

    cfg_path = Path(args.config)
    cfg = load_config(cfg_path, create=args.init)
    if args.init:
        return 0
    srv = make_server(cfg, args.host, args.port or None, base=cfg_path.parent)
    if args.aggregate:
        print(json.dumps(publish_community(), ensure_ascii=False)[:400])
        return 0
    stop = threading.Event()
    threading.Thread(target=aggregate_loop,
                     args=(stop, float(cfg.get("aggregate_every", 900))), daemon=True).start()
    log(f"监听 http://{args.host}:{srv.server_port}  public={Handler.public}  db={Handler.db_path}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("收到 Ctrl-C，退出")
    finally:
        stop.set()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
