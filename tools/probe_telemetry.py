"""验证"匿名上传 + 服务端聚合"：同样在本地起真服务，不碰线上。

跑法：
    .venv/Scripts/python.exe tools/probe_telemetry.py

检查八件事：
  1. 上报体里只有 champ / augs / win / gid，没有昵称、装备、KDA
  2. 21 局一次传完，服务端接受的局数和本地一致
  3. 再传一次是"没有新对局"（uploaded.json 生效）
  4. 换一台机器传同一批 → 全部算重复，不重复入库
  5. 库里只有英雄/强化/胜负，没有姓名字段
  6. 聚合出的 community.json 结构正确，且门槛生效
  7. token 错 → 服务端 401，本地不记已传
  8. 关掉上传 → 一条都不发
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import telemetry                     # noqa: E402
from server import app as srvapp, db, publish  # noqa: E402

FILES = ("augments.json", "augment_stats.json", "builds.json", "items.json", "champions.json")
ok = True


def check(cond: bool, msg: str, detail: str = "") -> bool:
    global ok
    print(f"  {'✓' if cond else '✗'} {msg}" + (f" — {detail}" if detail else ""))
    if not cond:
        ok = False
    return cond


class Cfg:
    def __init__(self, url: str, upload: bool = True) -> None:
        self.data_url = url
        self.upload_on = upload
        self.upload_token = ""


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="aram_probe_tel_"))
    src, pub = root / "src", root / "pub"
    src.mkdir(parents=True)
    pub.mkdir()
    for name in FILES:
        shutil.copy2(ROOT / "data" / name, src / name)
    publish.main(["--src", str(src), "--out", str(pub)])

    cfg = {"token": "probe-token", "port": 0, "public": str(pub),
           "db": str(root / "state" / "aram.db"), "min_picks": 5, "min_picks_global": 5,
           "aggregate_every": 3600}
    httpd = srvapp.make_server(cfg, "127.0.0.1", 0, base=root)
    port = httpd.server_port
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    print(f"本地服务：{base}")

    client = root / "client"
    client.mkdir()
    shutil.copy2(ROOT / "data" / "matches.jsonl", client / "matches.jsonl")
    (client / "update_state.json").write_text('{"patch":"16.23.1"}', encoding="utf-8")

    print("\n1) 上报体只有四个字段")
    batch = telemetry.pending(client, patch="16.23.1")
    check(len(batch) == 21, "读到 21 局待传", str(len(batch)))
    first = batch[0]
    check(set(first) == {"gid", "patch", "ts", "players"}, "顶层字段干净", str(sorted(first)))
    fields = set(first["players"][0])
    check(fields == {"champ", "augs", "win"}, "玩家字段干净", str(sorted(fields)))
    raw = json.dumps(batch, ensure_ascii=False)
    check("#" not in raw and "puuid" not in raw, "没有昵称/账号痕迹")

    print("\n2) 首次上传")
    sent, note = telemetry.flush(Cfg(base), data_dir=client, token="probe-token")
    check(sent == 21, "21 局都发出去了", note)

    print("\n3) 重复上传（同一台机器）")
    sent2, note2 = telemetry.flush(Cfg(base), data_dir=client, token="probe-token")
    check(sent2 == 0, "不会重传", note2)

    print("\n4) 另一台机器传同一批")
    client2 = root / "client2"
    client2.mkdir()
    shutil.copy2(ROOT / "data" / "matches.jsonl", client2 / "matches.jsonl")
    (client2 / "update_state.json").write_text('{"patch":"16.23.1"}', encoding="utf-8")
    sent3, note3 = telemetry.flush(Cfg(base), data_dir=client2, token="probe-token")
    check(sent3 == 21, "客户端发出了", note3)
    check("重复 21" in note3, "服务端全部判重", note3)

    print("\n5) 库里的字段")
    conn = db.connect(root / "state" / "aram.db")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(lines)")]
    check(cols == ["patch", "champ", "aug", "win"], "lines 表没有姓名/账号列", str(cols))
    games = conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    lines = conn.execute("SELECT COUNT(*) FROM lines").fetchone()[0]
    check(games == 21, "21 局", str(games))
    check(lines > 600, "每人每强化都拆成了行", str(lines))

    print("\n6) 聚合")
    srvapp.Handler.cfg = cfg
    srvapp.Handler.public = pub
    srvapp.Handler.db_path = root / "state" / "aram.db"
    data = srvapp.publish_community()
    check(data["patch"] == "16.23.1", "版本对", data["patch"])
    check(data["games"] == 21 and data["picks"] == lines, "局数与样本数一致")
    glob = data["champions"].get("__global__", {}).get("augs", {})
    check(len(glob) > 0, "全英雄兜底有条目", str(len(glob)))
    check(all(v["picks"] >= 5 for v in glob.values()), "低于门槛的组合没下发")

    print("\n7) token 错")
    (client2 / "uploaded.json").unlink(missing_ok=True)   # 清掉已传记录，逼它真的发一次
    sent4, note4 = telemetry.flush(Cfg(base), data_dir=client2, token="wrong")
    check(sent4 == 0 and "401" in note4, "服务端拒绝", note4)

    print("\n8) 关掉上传")
    sent5, note5 = telemetry.flush(Cfg(base, upload=False), data_dir=client2, token="probe-token")
    check(sent5 == 0 and "关闭" in note5, "一条都不发", note5)

    conn.close()
    httpd.shutdown()
    shutil.rmtree(root, ignore_errors=True)
    print("\n" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
