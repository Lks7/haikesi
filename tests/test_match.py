"""离线评测：模拟 OCR 常见错误，看匹配器还能不能对上正确答案。

模拟的错误类型（都是实测见过的）：
  1. 汉字之间被插入空格（Windows OCR 的典型行为）
  2. 丢掉一个字
  3. 混进一个形近/无关字
  4. 前后粘连了别的 UI 文本
判定标准：只统计"自信匹配"的准确率——宁可不答，不能答错。
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.catalog import Catalog  # noqa: E402
from app.match import match_one  # noqa: E402

SAMPLE_CHARS = "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞"

CJK = [chr(c) for c in range(0x4E00, 0x4E00 + 400)]


def corrupt(name: str, rng: random.Random) -> str:
    """按真实 OCR 的行为弄脏一个名字。"""
    chars = list(name)
    mode = rng.choice(["space", "drop", "swap", "concat", "space_drop"])
    if mode in ("space", "space_drop"):
        out = " ".join(chars)
        if mode == "space_drop" and len(chars) > 2:
            i = rng.randrange(len(chars))
            chars.pop(i)
            out = " ".join(chars)
        return out
    if mode == "drop" and len(chars) > 2:
        chars.pop(rng.randrange(len(chars)))
        return "".join(chars)
    if mode == "swap":
        i = rng.randrange(len(chars))
        chars[i] = rng.choice(CJK)
        return "".join(chars)
    # 粘连别的 UI 文本
    return rng.choice(["选择", "强化", "确认"]) + name + rng.choice(["白银", "棱彩阶", ""])


def main() -> int:
    catalog = Catalog()
    print(f"词表 {len(catalog.augments)} 条")

    rng = random.Random(20261129)
    trials = 0
    answered = 0
    correct = 0
    wrong_examples: list[tuple[str, str, str]] = []

    for aug in catalog.augments:
        for _ in range(6):
            noisy = corrupt(aug.name, rng)
            res = match_one(noisy, catalog)
            trials += 1
            if not res.confident:
                continue
            answered += 1
            if res.best is not None and res.best.api == aug.api:
                correct += 1
            elif len(wrong_examples) < 12:
                wrong_examples.append((noisy, aug.name, res.best.name if res.best else "?"))

    acc = correct / answered * 100 if answered else 0.0
    print(f"总样本 {trials}，自信作答 {answered}（{answered / trials * 100:.1f}%）")
    print(f"作答准确率 {acc:.2f}%（{correct}/{answered}）")
    print(f"整体覆盖+正确率 {correct / trials * 100:.2f}%")
    if wrong_examples:
        print("---- 错例 ----")
        for noisy, want, got in wrong_examples:
            print(f"  OCR「{noisy}」应为「{want}」，答成「{got}」")
    # 准确率低于 98% 视为不可用：宁可少答，不能答错
    return 0 if acc >= 98.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
