"""验证"静态数据热更新"：本地起一个真服务，走完整 HTTP 链路。

跑法：
    .venv/Scripts/python.exe tools/probe_updater.py

它会在临时目录里复制一份真数据、发布、起服务，然后像客户端那样去拉。
检查七件事：
  1. 哈希一致时不下载（不做无意义流量）
  2. 服务端数据一变，只下那一个文件
  3. 下载后本地内容确实换了
  4. token 不对时整包拒绝（签名校验生效）
  5. 服务端宕机只回一句说明，不抛异常、不破坏本地文件
  6. manifest 里的哈希被改坏时，跳过该文件、旧文件保持原样
  7. 只碰白名单文件：manifest 里塞 config.json / matches.jsonl 也不会被覆盖

不需要外网，也不会碰仓库里真正的 data/。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import updater                      # noqa: E402
from server import app as srvapp             # noqa: E402
from server import db, publish               # noqa: E402

FILES = ("augments.json", "augment_stats.json", "builds.json", "items.json", "champions.json")
ok = True


def check(cond: bool, msg: str, detail: str = "") -> bool:
    global ok
    print(f"  {'✓' if cond else '✗'} {msg}" + (f" — {detail}" if detail else ""))
    if not cond:
        ok = False
    return cond


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="aram_probe_upd_"))
    src, pub, client = root / "src", root / "pub", root / "client"
    for d in (src, pub, client):
        d.mkdir(parents=True)
    for name in FILES:
        shutil.copy2(ROOT / "data" / name, src / name)
    print("发布初始数据")
    publish.main(["--src", str(src), "--out", str(pub)])

    cfg = {"token": "probe-token", "port": 0, "public": str(pub),
           "db": str(root / "state" / "aram.db"), "min_picks": 5, "min_picks_global": 5,
           "aggregate_every": 3600}
    httpd = srvapp.make_server(cfg, "127.0.0.1", 0, base=root)
    port = httpd.server_port
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    print(f"本地服务：{base}")

    for name in FILES:
        shutil.copy2(src / name, client / name)
    (client / "config.json").write_text('{"keep":"me"}', encoding="utf-8")
    (client / "matches.jsonl").write_text('{"keep":"me"}\n', encoding="utf-8")

    print("\n1) 哈希一致")
    r = updater.run(data_dir=client, base=base, token="probe-token", force=True)
    check(r["updated"] == [], "没有要下的文件", str(r.get("note")))

    print("\n2) 只下变化的那一个")
    aug = json.loads((src / "augments.json").read_text(encoding="utf-8"))
    aug["probe_marker"] = 42
    (src / "augments.json").write_text(json.dumps(aug, ensure_ascii=False), encoding="utf-8")
    publish.main(["--src", str(src), "--out", str(pub)])
    r = updater.run(data_dir=client, base=base, token="probe-token", force=True)
    check(r["updated"] == ["augments.json"], "只更新 augments.json", str(r["updated"]))
    local = json.loads((client / "augments.json").read_text(encoding="utf-8"))
    check(local.get("probe_marker") == 42, "本地内容已换新")
    check(sha(client / "builds.json") == sha(src / "builds.json"), "其他文件没被动过")

    print("\n3) token 不对")
    old = sha(client / "augments.json")
    r = updater.run(data_dir=client, base=base, token="wrong", force=True)
    check("签名" in r.get("note", ""), "拒绝并说明原因", r.get("note"))
    check(sha(client / "augments.json") == old, "本地文件没被改")

    print("\n4) 服务端宕机")
    r = updater.run(data_dir=client, base="http://127.0.0.1:9", token="", force=True)
    check(r["ok"] is False and "连不上" in r.get("note", ""), "只返回一句话", r.get("note"))
    check(sha(client / "augments.json") == old, "本地文件没被改")

    print("\n5) 哈希被改坏")
    mf_path = pub / "manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    for f in mf["files"]:
        if f["name"] == "builds.json":
            f["sha256"] = "0" * 64
    mf_path.write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")
    before_builds = sha(client / "builds.json")
    r = updater.run(data_dir=client, base=base, token="probe-token", force=True)
    check("哈希对不上" in r.get("note", ""), "明确说哈希不对", r.get("note"))
    check(sha(client / "builds.json") == before_builds, "旧文件保持原样")

    print("\n6) 白名单之外的文件")
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["files"].append({"name": "config.json", "size": 10, "sha256": "1" * 64})
    mf["files"].append({"name": "matches.jsonl", "size": 10, "sha256": "2" * 64})
    mf_path.write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")
    updater.run(data_dir=client, base=base, token="probe-token", force=True)
    check((client / "config.json").read_text(encoding="utf-8") == '{"keep":"me"}', "config.json 没被覆盖")
    check((client / "matches.jsonl").read_text(encoding="utf-8") == '{"keep":"me"}\n', "战绩没被覆盖")

    httpd.shutdown()
    shutil.rmtree(root, ignore_errors=True)
    print("\n" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
