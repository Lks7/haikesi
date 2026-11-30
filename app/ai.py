"""AI 解释层：告诉玩家"为什么拿这张"，而不是只给一个分数。

边界先说清楚，避免把 AI 当成数据源：
  * op.gg 只给 performance（本英雄表现分）、popular（选取率）、tier（梯队），
    没有一句文字说明，也没有胜率。**这些是唯一的事实来源。**
  * 所以 AI 在这里的职责是"把数字 + 英雄机制 + 强化描述串成人话"，
    prompt 里明确禁止它编造数据里没有的统计量。
  * 调用失败、没配 key、超时——一律静默降级，退回本地规则给的 reason，
    绝不能让浮窗因为网络问题弹不出来。

调用格式走 OpenAI 兼容（/chat/completions），DeepSeek / 通义 / Kimi / 本地
vLLM 都是这一套，用户只要填 base_url + model + key。
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.request
from dataclasses import dataclass

from .config import DATA
from .catalog import Augment, Champion

CACHE_FILE = DATA / "ai_cache.json"
CACHE_LIMIT = 400          # 最多留多少组，超了删最旧的

SYSTEM_PROMPT = (
    "你是一个英雄联盟海克斯大乱斗（ARAM: Mayhem）的老玩家，正在给玩家解释"
    "「这一轮的三个强化该拿哪个、为什么」。\n"
    "规则，必须遵守：\n"
    "1. 只能说给出的数据支持的内容。**绝对不要编造胜率、登场率、对位数据**——"
    "输入里没有的统计量一律不许出现。\n"
    "2. 每条解释控制在一句话，40 个汉字以内，直接说这个英雄为什么需要它"
    "（机制/属性/装备路线怎么配合），不要说「因为数据好」这种空话。\n"
    "3. 如果某张卡标了「效果=未知」，说明数据源没有它的文案：只根据名字、标签和"
    "op.gg 数字给一个保守的判断，**不要描述它的具体效果或数值**，措辞上留有余地。\n"
    "4. 如果某张卡在该英雄身上没有实测样本，就结合全英雄均值和英雄机制判断，"
    "不要假装它有本英雄数据。\n"
    "5. 界面上不显示任何统计口径，所以你**不要提样本量、全英雄均值、百分位、分数**"
    "这些词，也别解释数据是怎么估出来的——玩家要的是结论和理由。\n"
    "6. 输出必须是严格的 JSON，不要 markdown 代码块，不要任何解释性前后缀。\n"
)

JSON_SHAPE = '{"reasons":[{"id":"强化的api字段","why":"一句话解释"}]}'


@dataclass
class AiConfig:
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    api_key: str = ""
    timeout: float = 15.0

    @property
    def ready(self) -> bool:
        return bool(self.api_key.strip() and self.base_url.strip() and self.model.strip())

    @classmethod
    def of(cls, cfg) -> "AiConfig":
        """从主配置里摘出 AI 相关字段。"""
        return cls(
            base_url=str(getattr(cfg, "ai_base_url", "") or "").strip(),
            model=str(getattr(cfg, "ai_model", "") or "").strip(),
            api_key=str(getattr(cfg, "ai_api_key", "") or "").strip(),
            timeout=float(getattr(cfg, "ai_timeout", 15.0) or 15.0),
        )

    def endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"


# ---------------- 缓存 ----------------

def cache_key(champ: Champion | None, offered: list[Augment], model: str) -> str:
    """同一英雄 + 同一组三张卡 + 同一模型，只问一次。"""
    ids = ",".join(sorted(a.api for a in offered if a.api))
    return f"{(champ.key if champ else '?')}|{ids}|{model}"


def _load_cache() -> dict:
    if not CACHE_FILE.exists():
        return {}
    try:
        raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_cache(cache: dict) -> None:
    try:
        if len(cache) > CACHE_LIMIT:
            keep = sorted(cache.items(), key=lambda kv: kv[1].get("ts", 0))[-CACHE_LIMIT:]
            cache = dict(keep)
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def cached(key: str) -> dict[str, str] | None:
    hit = _load_cache().get(key)
    if isinstance(hit, dict) and isinstance(hit.get("reasons"), dict):
        return {str(k): str(v) for k, v in hit["reasons"].items()}
    return None


# ---------------- 组 prompt ----------------

def _champ_block(champ: Champion | None, recs) -> str:
    if champ is None:
        return "英雄：未知（只能给通用强度判断，不要提具体英雄机制）"
    tags = "、".join(champ.tags) or "无标签"
    looks = champ.info or {}
    mech = f"属性倾向 攻击{looks.get('attack', '?')}/防御{looks.get('defense', '?')}/法强{looks.get('magic', '?')}"
    return f"英雄：{champ.cn}（{champ.key}），官方定位：{tags}，{mech}"


def _card_line(i: int, rec, ai_offered: bool) -> str:
    aug = rec.aug
    bits = [
        f"{i}. id={aug.api}",
        f"名称={aug.name}",
        f"稀有度={aug.rarity_cn}",
        f"标签={'、'.join(aug.tags) or '无'}",
    ]
    if rec.perf is not None:
        bits.append(f"本英雄表现分={rec.perf:.0f}（op.gg performance）")
    else:
        bits.append("本英雄无实测样本（op.gg 未覆盖）")
    if rec.pop is not None:
        bits.append(f"选取率={rec.pop:.1f}%")
    bits.append(f"程序综合分={rec.score:.0f}/100")
    if rec.verdict:
        bits.append(f"程序结论={rec.verdict}")
    if rec.reasons:
        bits.append("程序给的理由=" + "；".join(rec.reasons))
    if rec.evidence:
        # 数据口径只用来让模型知道"这条有多可信"，明确告诉它别复述给玩家
        bits.append("数据口径（仅供你判断可信度，不要写进解释）=" + "；".join(rec.evidence))
    desc = (aug.desc or "").strip().replace("\n", " ")
    # 有文案就直说；没有就明确标注，让模型知道这里它是瞎的（而不是自由发挥）
    if desc:
        bits.append(f"效果={desc[:120]}")
    else:
        bits.append("效果=未知（数据源没有这条的文案）")
    return "；".join(bits)


def build_prompt(champ: Champion | None, recs, version: str = "") -> str:
    lines = [
        _champ_block(champ, recs),
        "",
        "这一轮刷出的三张强化（分数是程序用 op.gg 数据算的，仅供参考，不必盲从）：",
    ]
    for i, rec in enumerate(recs, 1):
        lines.append(_card_line(i, rec, champ is not None))
    lines += [
        "",
        f"op.gg 数据版本：{version or '未知'}",
        "",
        "请给每张卡写一句「为什么拿/为什么先别拿」，要具体到这个英雄怎么用它。",
        "只输出 JSON，格式：",
        JSON_SHAPE,
    ]
    return "\n".join(lines)


# ---------------- 请求 ----------------

def _post(cfg: AiConfig, payload: dict) -> dict:
    req = urllib.request.Request(
        cfg.endpoint(),
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.api_key}",
        },
        method="POST",
    )
    # 不验证证书的 ctx 只给 127.0.0.1 用（测试桩），外网一律走正常校验
    ctx = ssl.create_default_context()
    if cfg.base_url.startswith("http://") or "127.0.0.1" in cfg.base_url or "localhost" in cfg.base_url:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, timeout=cfg.timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _extract_json(text: str) -> dict | None:
    """模型有时会裹一层 ```json 或前置一句话，这里尽量把 JSON 抠出来。"""
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[-1]
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    s = s.strip()
    for candidate in (s, s[s.find("{"): s.rfind("}") + 1] if "{" in s else ""):
        if not candidate:
            continue
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:  # noqa: BLE001
            continue
    return None


def probe(cfg: AiConfig) -> str:
    """设置窗"测试连接"用：发一个最小请求，返回模型回的几个字。

    单独抽出来是因为它要暴露真实错误（401 / 404 / 模型名不存在），
    而正常解释流程里这些错误是被吞掉的。
    """
    data = _post(cfg, {
        "model": cfg.model,
        "temperature": 0,
        "max_tokens": 8,
        "messages": [{"role": "user", "content": "只回复 ok 两个字母"}],
    })
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"没有 choices 字段：{str(data)[:180]}")
    return str((choices[0].get("message") or {}).get("content") or "").strip()


def explain(
    cfg: AiConfig, champ: Champion | None, recs, version: str = ""
) -> dict[str, str]:
    """返回 {强化api: 一句话解释}。任何失败都返回空 dict，由调用方降级。"""
    if not cfg.ready or not recs:
        return {}
    valid = {r.aug.api for r in recs if r.aug.api}
    if not valid:
        return {}

    payload = {
        "model": cfg.model,
        "temperature": 0.3,
        "max_tokens": 500,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(champ, recs, version)},
        ],
    }
    data = _post(cfg, payload)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"模型没返回内容：{str(data)[:160]}")
    content = (choices[0].get("message") or {}).get("content") or ""
    obj = _extract_json(content)
    if not obj:
        raise RuntimeError(f"返回的不是 JSON：{content[:120]}")

    out: dict[str, str] = {}
    for item in obj.get("reasons") or []:
        if not isinstance(item, dict):
            continue
        aid = str(item.get("id") or "").strip()
        why = str(item.get("why") or "").strip()
        if aid in valid and why:
            out[aid] = why
    return out


def explain_cached(cfg: AiConfig, champ: Champion | None, recs, version: str = "") -> dict[str, str]:
    """先查缓存，没有再请求；成功写回缓存。**任何异常都降级成空 dict**，
    这样调用方（浮窗、后台线程）永远不用为网络问题写 try。"""
    key = cache_key(champ, [r.aug for r in recs], cfg.model)
    hit = cached(key)
    if hit is not None:
        return hit
    try:
        reasons = explain(cfg, champ, recs, version)
    except Exception:  # noqa: BLE001
        return {}
    if reasons:
        cache = _load_cache()
        cache[key] = {"reasons": reasons, "ts": int(time.time())}
        _save_cache(cache)
    return reasons
