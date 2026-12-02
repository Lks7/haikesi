"""一键打包成 exe。

两个刻意的决定：
  * onedir 而不是 onefile —— onefile 每次启动都要把几十 MB 解压到临时目录，
    首次启动要好几秒，而玩家是按 F6 就要结果的场景，不能忍。
  * data/ 不塞进 exe，而是放在 exe 旁边 —— 玩家要能改配置、能重新抓数据、
    能看标定截图。塞进包里就全变成只读的内部资源了。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
APP_NAME = "ARAMHelper"

# 只带运行必需的；data/raw 是抓取缓存（100MB+），debug 是调试图，都不该进包
DATA_ITEMS = [
    "augments.json",
    "augment_stats.json",
    "champions.json",
    "items.json",
    "builds.json",
    "layout.json",
]
DATA_DIRS = ["icons"]

# 玩家自己攒出来的状态：不随版本走，升级时要原样搬到新包。
STATE_ITEMS = ["matches.jsonl", "local_stats.json"]

# 首次运行时给玩家看的默认配置。字段要和 app/config.py 的 Config 对齐，
# 否则玩家会以为"设置里有的东西这里没有"。
DEFAULT_CONFIG = """{
  "hotkey_scan": "F6",
  "hotkey_hide": "F7",
  "hotkey_setup": "F8",
  "hotkey_calibrate": "F9",
  "show_seconds": 25.0,
  "alpha": 240,
  "frames": 3,
  "panel_x": -1,
  "panel_y": -1,
  "overlay_x": -1,
  "overlay_y": -1,
  "overlay_pin": false,
  "auto_scan": true,
  "auto_interval": 1.0,
  "tags_on": true,
  "font_scale": 0.0,
  "postgame_on": true,
  "postgame_keep": 90.0,
  "auto_update": true,
  "upload_on": true,
  "data_url": "",
  "upload_token": "",
  "ai_base_url": "https://api.deepseek.com/v1",
  "ai_model": "deepseek-chat",
  "ai_api_key": "",
  "ai_timeout": 15.0
}
"""


def _merge_config(path: Path) -> None:
    """把这一版新增的配置项补进旧 config.json，玩家原来的值一个不动。

    不补的后果：升级后新功能开着，但配置文件里找不到开关，
    想关的人只能去猜字段名——上次加 font_scale 就是这么丢的。
    """
    try:
        cur = json.loads(path.read_text(encoding="utf-8"))
        tpl = json.loads(DEFAULT_CONFIG)
    except Exception:  # noqa: BLE001
        return
    if not isinstance(cur, dict):
        return
    missing = {k: v for k, v in tpl.items() if k not in cur}
    if not missing:
        return
    cur.update(missing)
    path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"配置补齐新字段：{', '.join(missing)}")


def trim_backups(keep: int = 3) -> int:
    """只留最近 keep 个 _prev_* 回滚点，返回删掉的个数。

    这些是打包时改名留下的旧产物，一个约 60MB。不清理的话打十几次就 1GB 了
    （实测到过 1.2GB / 21 个）。只动 dist/ 下自己生成的目录，不碰别的东西。
    """
    if not DIST.is_dir():
        return 0
    dirs = sorted(DIST.glob("_prev_*"))
    dropped = 0
    for old in dirs[:-keep] if keep > 0 else dirs:
        try:
            shutil.rmtree(old)
            dropped += 1
        except Exception as exc:  # noqa: BLE001
            # 有的环境会对"一次删几百个文件"做二次确认，删不动就停手，
            # 打不成包的代价比留几个旧目录大得多。
            print(f"  {old.name} 没删掉（{exc}），可以手动清 dist/_prev_*")
            break
    return dropped


def build() -> int:
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--name", APP_NAME,
        "--windowed",              # 双击不弹黑框；日志仍写 data/run.log
        "--onedir",
        "--collect-all", "winrt",  # winrt 是命名空间包，不显式收集会漏掉 OCR 的 DLL
        "--hidden-import", "winrt.windows.media.ocr",
        "--hidden-import", "winrt.windows.graphics.imaging",
        "--hidden-import", "winrt.windows.storage.streams",
        "--hidden-import", "winrt.windows.globalization",
        "--hidden-import", "winrt.windows.foundation",
        "--distpath", str(DIST),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        str(ROOT / "run_helper.py"),
    ]
    # PyInstaller 会先删掉同名输出目录。如果那一步被系统拦下，打包就会整体失败，
    # 所以提前把旧产物改名挪开——只动 dist/ 下自己产生的 _prev_* 目录。
    out_dir = DIST / APP_NAME
    prev_dir = None
    if out_dir.exists():
        prev_dir = DIST / f"_prev_{int(time.time())}"
        out_dir.rename(prev_dir)
        # 不在这里真删：一次删几百个文件会被安全策略直接打断进程，
        # 那时旧包已经改名、新包还没生成，等于把 dist 弄空了。
        # 清理走 `build_exe.py --trim`，由人确认后执行。
        stale = sorted(DIST.glob("_prev_*"))[:-2]
        if stale:
            print(f"提示：dist 下还有 {len(stale)} 个更旧的备份，可用 `build_exe.py --trim` 清理")

    print("正在打包…")
    r = subprocess.run(args, cwd=str(ROOT))
    if r.returncode != 0:
        print("打包失败")
        return r.returncode

    out = DIST / APP_NAME
    data_out = out / "data"
    data_out.mkdir(parents=True, exist_ok=True)
    src_data = ROOT / "data"

    copied = 0
    for name in DATA_ITEMS:
        p = src_data / name
        if p.exists():
            shutil.copy2(p, data_out / name)
            copied += 1
    for d in DATA_DIRS:
        s = src_data / d
        if s.is_dir():
            shutil.copytree(s, data_out / d, dirs_exist_ok=True)

    # 服务器地址与共享 token：来自仓库根目录的 deploy/net.json（不进 git），
    # 没有就沿用上一版包里的。玩家想自己换地址，改 data/config.json 的 data_url 也能覆盖。
    deploy_net = ROOT / "deploy" / "net.json"
    old_net = (prev_dir / "data" / "net.json") if prev_dir else None
    if deploy_net.exists():
        shutil.copy2(deploy_net, data_out / "net.json")
        print(f"已写入联网配置：{deploy_net}")
    elif old_net and old_net.exists():
        shutil.copy2(old_net, data_out / "net.json")
        print("已继承上一版联网配置：data/net.json")

    # config.json：优先接上一版用户配置，没有才写默认。
    # 这里必须迁移——玩家在 F8 里填的 API Key、拖出来的浮窗位置、停留时长
    # 全都只存在于 data/config.json，打包时覆盖掉等于每次升级都让他重填一遍。
    cfg = data_out / "config.json"
    old_cfg = (prev_dir / "data" / "config.json") if prev_dir else None
    if old_cfg and old_cfg.exists():
        shutil.copy2(old_cfg, cfg)
        print(f"已继承上一版配置：{old_cfg}")
    elif not cfg.exists():
        cfg.write_text(DEFAULT_CONFIG, encoding="utf-8")
    _merge_config(cfg)

    # 玩家自己攒出来的数据（战绩、本机样本）同样要接过来。
    # DATA_ITEMS 只放随版本更新的静态数据，这两个是"打出来的"：
    # 不接的话，每次升级 21 局样本清零，推荐要重新攒——玩家会以为程序坏了。
    for name in STATE_ITEMS:
        src = (prev_dir / "data" / name) if prev_dir else None
        if src and src.exists():
            shutil.copy2(src, data_out / name)
            print(f"已继承对局数据：{name}")

    (out / "使用说明.txt").write_text(README_TXT, encoding="utf-8")

    total = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 1024 / 1024
    data_size = sum(f.stat().st_size for f in data_out.rglob("*") if f.is_file()) / 1024 / 1024
    print(f"\n完成：{out}")
    print(f"体积：{total:.1f} MB（其中 data {data_size:.1f} MB，数据 {copied} 个文件）")
    return 0


README_TXT = """海克斯大乱斗助手
================

怎么用
------
1. 双击 ARAMHelper.exe，屏幕顶部会出现一条小横条：识别 / 自动 / 卡上 / 收起 / A- A+ / 截图 / 战报 / 设置 / 退出。
2. 进游戏（显示模式必须是无边框窗口，全屏独占截不到画面）。
3. 什么都不用做：卡一刷出来（开局和 7/11/15 级），浮窗会自己弹出来告诉你拿哪张。
   横条上的【自动】亮着就表示自动模式开着，点它可以关掉/打开。
4. 万一没自动弹，就按 F6 或者点横条上的【识别】手动扫一次。
5. 点【收起】收起来。浮窗 25 秒（可在设置里改）后自己也会消失。

打完一局：战报自己弹出来
------------------------
对局结束后会在屏幕上弹一块战报，四段：

    你的海克斯   这局拿了哪些、每张在本英雄池里排多少（括号里是比平均高几分）
    哪一轮选亏了  实际拿的比同轮最好的低 20 分以上才会点名
    对面最胡     对面整局的强化总账，比本英雄平均高 11 分以上才算"胡"；读不到就说"按装备估"
    出了什么装   最肥那个人的最终装备

战报停留 90 秒。错过了就点横条上的【战报】再看。
同一时间它会把"你拿了什么 + 赢没赢"记成本机样本，攒够 4 次才参与下一局的推荐。
这些只存在你这台机器的 data/matches.jsonl 和 data/local_stats.json 里，删掉就清零。

要结束程序
----------
点横条最右边那个红色的【退出】，连点两下：第一下会变成「确认?」，3 秒内再点一下就退了。
它没有托盘图标、也没有任务栏按钮，所以任务栏里找不到；实在找不到横条，
就在任务管理器里结束 ARAMHelper.exe。

横条可以拖到任意位置，位置会记住。点它不会把游戏切到后台。
识别结果的浮窗也能拖：按住方块里的任意位置往别处拉，松手就记住新位置，
下次还弹在同一个地方。嫌它挡视线就拖到边角。

推荐贴在三张卡上方
------------------
每张卡头顶上会多一块小提示，第一行是结论，四种之一：

    选了无敌    这个英雄最适配的那一档，边框会散出金色光晕，刷到直接锁
    极其适配    和他的打法很搭，清条是青色
    能选        能用，但不是最优
    拉完了      这轮别拿它

结论只看你这个英雄自己的数据——同一张强化在不同英雄身上评价完全不同。
第二行是分数：金色大字加粗，三块并排扫一眼就能比大小；数据不够时后面标「（估算）」。
第三行是一句话理由（配了 AI 就是 AI 写的，没配就按流派标签给一句）。
不想要就点横条上的【卡上】关掉，关掉后只看那块大浮窗。

字太小看不清
------------
浮窗字号默认按屏幕高度自动算：1080p ×1.13、1440p ×1.5、4K ×2.25。
还嫌小就点横条上的【A+】放大一档，【A-】缩回一档，调好的值会记住。
按 F8 打开设置也能精确调（0.1 一档），点【自动】回到跟随屏幕。

关于自动识别
------------
自动模式每 1 秒扫一次屏幕（只扫卡牌所在的那一条横带，4K 约 40~60ms；
认不全才放宽到整块卡区）。认出三张卡后只弹一次，不会反复闪屏。
嫌它有动静就改 data/config.json 里的 auto_interval（单位秒）。
觉得占性能就点横条上的【自动】关掉，改成手动按【识别】。

浮窗会挡住鼠标点击（不然没法拖）。要是你更希望它能穿过去、鼠标直接点到游戏，
把 data\\config.json 里的 "overlay_pin" 改成 true，重启后浮窗就变成点击穿透的，
代价是它又不能拖了。

联网（可以关，不影响识别和战报）
--------------------------------
启动 8 秒后会做两件事，加起来只有几百 KB：

1. 检查数据有没有新版（op.gg 统计随版本更新）。有新数据就自动换掉，不用重装；
2. 把打完的对局匿名上传，用来汇总"这张强化在别人手里表现怎么样"。

上传的只有：英雄、强化编号、胜负、一个对局编号的哈希。
昵称、账号、装备、KDA 都不传，也不会上传任何截图。

不想参与：把 data\\config.json 里的 "upload_on" 改成 false；
不想自动更新：把 "auto_update" 改成 false。改完重启生效。

关于 AI 解释（可选，不填也能用）
--------------------------------
按 F8 打开设置，最下面三栏填上就能开：

  接口地址   OpenAI 兼容的地址，填到 /v1 为止
             例：https://api.deepseek.com/v1
                 https://dashscope.aliyuncs.com/compatible-mode/v1
                 http://127.0.0.1:11434/v1（本地 Ollama）
  模型名     例：deepseek-chat / qwen-plus / llama3.1
  API Key    （只存在本机 data\\config.json 里）

填完点【测试连接】，通过就说明三项都对。保存后，每条强化下面会多一行蓝字，
说明这张卡为什么适合你当前英雄。

它是怎么工作的：
  * 浮窗先用本地规则秒出排序，AI 结果异步到货后再补上那几行，所以不会拖慢识别
  * 同一英雄 + 同一组三张卡只问一次，结果缓存在 data\\ai_cache.json，不重复花钱
  * 没网、超时、返回乱码——一律安静降级，只显示本地理由，浮窗照常弹
  * AI 只被允许解释给出的数字和强化文案，prompt 里明确禁止编造胜率

一个已知的数据缺口：286 条强化里只有 100 条有官方效果文案（Riot 没在公开数据里
给海克斯大乱斗专属的那 186 条）。缺文案的卡，AI 会被要求只根据名字、标签和 op.gg
数字保守判断，不描述具体数值。

关于英雄
--------进对局后程序每 2 秒问一次 Riot 的本地接口（127.0.0.1:2999）当前是谁。
读到英雄才会按"这个英雄适合拿什么"排序；读不到就退化成"全英雄通用强度"，
浮窗第一行会直接写原因。
中文客户端的 championName 返回的是"上古领主"这种中文名，只有 rawChampionName
才带英文 key，程序两个都试，所以正常情况不会再有"未知英雄"。
要是还写着未知英雄，把 data\\run.log 最后 20 行发我，里面有"对局接口：..."那行。

热键按了没反应？
----------------
最常见的原因是游戏以管理员权限启动：这种情况下 Windows 会拦掉普通程序的全局热键，
设置里明明写着 F6，按下去却什么都不会发生。
两个办法：
  * 直接用鼠标点横条上的【识别】——这条路不受权限影响（而且自动模式根本不用按）。
  * 想用热键就右键 ARAMHelper.exe -> 以管理员身份运行，让两边权限一致。

按键不满意？按 F8 打开设置，点一下那个方块，然后按你想要的键就行，
支持 Ctrl / Alt / Shift 组合。改完点保存，立刻生效，不用重启。

认不出卡怎么办
--------------
按 F9 会往 data\\debug 里存几张图：
  calib_full.png    当时的整个游戏画面
  calib_boxes.png   程序以为的卡名位置（画了框）
  card_1~3.png      按那个位置裁出来的三块
把这几张发我，就能看出是位置偏了还是字没识别出来。

只认出两张的话，程序会自己按已知两张的位置反推第三张在哪儿，
把那一小块单独裁出来再认一次（叫"定点补认"）。补认也失败时，
会自动在 data\\debug 里存一份现场：miss_HHMMSS.png + 同名 .txt，
txt 里是整屏每一行识别到的文字、坐标和匹配分。把这两个发我即可。

日志
----
data\\run.log 会记录每次启动、热键注册、识别结果。
程序闪退的话先看这个文件。

数据
----
强化目录来自官方资源，表现分和出装来自 op.gg。
想更新（版本更新后跑一次）：需要有 Python 环境，运行 tools 下的脚本，
见项目里的 README.md。

注意
----
* 只读屏幕，不注入游戏、不读内存、不改任何游戏文件。
* 面板设置了截图排除，不会出现在你的截图和录屏里。
"""


def make_share_package() -> Path:
    """把已打好的包复制成一份能直接发人的干净包，并压成 zip。

    为什么不能直接发 dist/ARAMHelper：
      1. data/config.json 里可能有你自己的 AI Key（别人用会花你的额度）；
      2. matches.jsonl / local_stats.json 是你自己的战绩，含昵称；
      3. 浮窗位置、已上传记录、社区缓存对别人没有意义，还会带出你的使用痕迹。

    net.json 要留着——服务器地址和共享 token 在它里面，这是所有人共用的。
    """
    src = DIST / APP_NAME
    if not src.exists():
        raise SystemExit(f"还没打包：{src} 不存在")
    dst = DIST / f"{APP_NAME}-share"
    # 旧分享目录不直接删（几百个文件，某些环境的安全策略会拦批量删除），
    # 改名挪开即可，下一次 --trim 会连同 _prev_* 一起收掉。
    if dst.exists():
        try:
            dst.rename(DIST / f"_prev_share_{int(time.time())}")
        except OSError:
            shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)

    data = dst / "data"
    for name in ("matches.jsonl", "local_stats.json", "update_state.json",
                 "uploaded.json", "community_stats.json", "run.log"):
        (data / name).unlink(missing_ok=True)

    cfg_path = data / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg.update({
            "ai_api_key": "",
            "overlay_x": -1, "overlay_y": -1,
            "panel_x": -1, "panel_y": -1,
            "data_url": "", "upload_token": "",
        })
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"配置清理失败（自己检查一下 ai_api_key）：{exc}")

    zip_path = Path(shutil.make_archive(str(dst), "zip", root_dir=str(dst.parent), base_dir=dst.name))
    size = zip_path.stat().st_size / 1024 / 1024
    print(f"\n分享包：{zip_path}（{size:.1f} MB）")
    print(f"目录：{dst}")
    print("发这个 zip 就行；AI Key 已清空、你的战绩已移除、net.json 保留。")
    return zip_path


if __name__ == "__main__":
    if "--trim" in sys.argv:
        n = trim_backups(keep=3)
        print(f"清理了 {n} 个旧备份")
        raise SystemExit(0)
    if "--share" in sys.argv:
        make_share_package()
        raise SystemExit(0)
    raise SystemExit(build())
