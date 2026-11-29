"""AI 解释链路的离线验证：本地起一个假 OpenAI 服务，不碰真 key。

验四件事：
  1. 请求体格式对不对（model / messages / temperature 都在位）
  2. 正常返回时能解析出 {强化api: 一句话}
  3. 缓存生效——同一组第二次不再发请求
  4. 模型返回垃圾时降级成空 dict，不炸调用方
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import ai as aimod  # noqa: E402
from app import score as scoring  # noqa: E402
from app.catalog import Catalog  # noqa: E402

CALLS: list[dict] = []
MODE = {"bad": False}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # 静音
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        CALLS.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if MODE["bad"]:
            content = "我觉得这卡挺好用的，你随便选吧。"
        else:
            content = json.dumps({
                "reasons": [
                    {"id": "ARAM_CelestialBody", "why": "斯卡纳靠生命值堆伤害，这 1000 血直接变成清线和扛塔的资本"},
                    {"id": "ARAM_Minionmancer", "why": "召唤物变大变强，但你这套只打人不带线，收益一般"},
                    {"id": "ARAM_OutlawsGrit", "why": "要位移后才触发，斯卡纳进场手段少，先别急着拿"},
                ]
            }, ensure_ascii=False)
        payload = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"total_tokens": 123},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> int:
    srv = HTTPServer(("127.0.0.1", 8765), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cat = Catalog()
    champ = cat.champion_by_any("Skarner")
    want = {"星界躯体", "仆从大师", "狂徒豪气"}
    offered = [a for a in cat.augments if a.name in want]
    recs = scoring.recommend(offered, champ, owned=[], catalog=cat)
    print("三张:", [r.aug.name for r in recs])

    cfg = aimod.AiConfig(base_url="http://127.0.0.1:8765/v1", model="mock-1", api_key="sk-test", timeout=8)

    # ---- 1. 正常返回（走 explain_cached：请求一次 + 写缓存）----
    aimod.CACHE_FILE.unlink(missing_ok=True)
    CALLS.clear()
    reasons = aimod.explain_cached(cfg, champ, recs, "16.23.1")
    first_calls = len(CALLS)
    print("解析结果:", json.dumps(reasons, ensure_ascii=False)[:160])
    ok_parse = len(reasons) == 3 and "ARAM_CelestialBody" in reasons and first_calls == 1

    first = CALLS[0] if CALLS else {}
    body = first.get("body") or {}
    prompt = json.dumps(body.get("messages") or [], ensure_ascii=False)
    ok_format = (
        first.get("path") == "/v1/chat/completions"
        and (first.get("auth") or "").startswith("Bearer ")
        and body.get("model") == "mock-1"
        and "效果=" in prompt
    )
    print("请求路径:", first.get("path"), "| 鉴权:", (first.get("auth") or "")[:14])
    print("prompt 里有「效果=」:", "效果=" in prompt)

    # ---- 2. 缓存：同一组不再发请求 ----
    CALLS.clear()
    again = aimod.explain_cached(cfg, champ, recs, "16.23.1")
    ok_cache = (not CALLS) and len(again) == 3
    print("第二次请求数:", len(CALLS), "（应为 0，走缓存）")

    # ---- 3. 垃圾返回要降级 ----
    MODE["bad"] = True
    aimod.CACHE_FILE.unlink(missing_ok=True)
    cfg2 = aimod.AiConfig(base_url="http://127.0.0.1:8765/v1", model="mock-bad", api_key="sk-test", timeout=8)
    bad = aimod.explain_cached(cfg2, champ, recs, "16.23.1")
    ok_bad = bad == {}
    print("垃圾返回时:", bad, "-> 降级", "OK" if ok_bad else "失败")
    MODE["bad"] = False

    # ---- 4. 连不上要降级 ----
    cfg3 = aimod.AiConfig(base_url="http://127.0.0.1:9/v1", model="x", api_key="k", timeout=3)
    dead = aimod.explain_cached(cfg3, champ, recs, "16.23.1")
    ok_dead = dead == {}
    print("连不上时:", dead, "-> 降级", "OK" if ok_dead else "失败")

    srv.shutdown()
    ok = ok_parse and ok_format and ok_cache and ok_bad and ok_dead
    print(f"解析={ok_parse} 请求格式={ok_format} 缓存={ok_cache} 垃圾降级={ok_bad} 断网降级={ok_dead}")
    print("结果:", "通过" if ok else "有问题")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
