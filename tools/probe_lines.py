"""启动期回归：不抓屏、不进游戏，直接调 App._lines 走一遍"三张卡出结论"的路径。

为什么单独留一个探针：
  这个函数是自动识别的落点，扫码成功一次就会走一遍。它里面只要有一个属性名
  写错，进程就是在那一瞬间被带走的——玩家那边看到的是"窗口闪一下就没"，
  而 traceback 也跟着窗口一起消失了。之前 augment_round 挂错类就是这么炸的。
  所以这里把整条渲染路径跑通，任何 AttributeError 都会在开发期直接暴露。

跑法：
    .venv/Scripts/python.exe tools/probe_lines.py
退出码 0 才算过。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config as config_mod  # noqa: E402
from app.catalog import Catalog  # noqa: E402
from app.game import SelfState  # noqa: E402
from app.main import App  # noqa: E402


class FakeCard:
    def __init__(self, aug) -> None:
        self.aug = aug


def main() -> int:
    ok = True
    cat = Catalog()
    app = App(cat, config_mod.load())

    for level, want_round in ((1, 1), (7, 2), (11, 3), (15, 4)):
        app.state = SelfState(champion_key="KSante", level=level)
        app._rounds = []
        apis = ("ARAM_FromBeginningToEnd", "ARAM_GiantSlayer", "ARAM_JeweledGauntlet")
        cards = [FakeCard(cat.by_api[a]) for a in apis if a in cat.by_api]
        if len(cards) != 3:
            print(f"  ✗ 测试用的强化 id 不在目录里：{apis}")
            return 1
        try:
            lines = app._lines(cards, 1.0, remember=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  ✗ 等级 {level} 渲染直接抛异常：{exc!r}")
            ok = False
            continue
        head = lines[0]["text"] if lines else ""
        if f"第 {want_round} 轮" not in head:
            print(f"  ✗ 等级 {level} 标题应当第 {want_round} 轮，实际：{head}")
            ok = False
        if [r.get("n") for r in app._rounds] != [want_round]:
            print(f"  ✗ 等级 {level} 轮次记录不对：{app._rounds}")
            ok = False
        if level == 7:
            print(f"  等级 7 渲染出 {len(lines)} 行，标题：{head}")
            for ln in lines[1:4]:
                print(f"    {ln['text']}")

    # 没有 2999 状态时也要能出结论（不在对局里按 F6 的常见情况）
    app.state = None
    app._rounds = []
    try:
        lines = app._lines([FakeCard(cat.by_api["ARAM_FromBeginningToEnd"])] * 3, 1.0, remember=True)
        if not lines:
            print("  ✗ 无对局状态时一行都没出")
            ok = False
    except Exception as exc:  # noqa: BLE001
        print(f"  ✗ 无对局状态时抛异常：{exc!r}")
        ok = False

    print("\n判定:", "通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
