# 海克斯大乱斗助手（v0.4 可直接玩）

进对局后**什么都不用按**：卡一刷出来，浮窗自己弹出来告诉你拿哪张强化 + 这个英雄的出门/鞋/核心装。

**热键不灵就点它**：屏幕顶部常驻一条小横条（识别 / 自动 / 收起 / A- A+ / 截图 / 设置），鼠标点就行——点它不会把游戏切到后台，拖动可换位置，位置会记住。

**字太小就点 A+**：浮窗字号默认按屏幕高度自动算（1080p ×1.13、1440p ×1.5、4K ×2.25），看不清就在控制条上点一下 **A+** 放大一档、**A-** 缩回一档，调好的值会记住；F8 里也有精确档位和「自动」。

**按键可以改**：按 F8 打开设置窗，点一下方块再按你想要的键（支持 Ctrl/Alt/Shift 组合），保存后立刻生效。

**每条强化下面多一句「为什么拿」**：在 F8 里填 OpenAI 兼容的接口地址 / 模型 / Key 即可开启。AI 只负责解释，排序仍然是本地算的——所以它慢、断网、报错都不会影响浮窗弹出来。

**不用标定了**：现在直接整屏 OCR，靠"三个卡名在同一水平线上、间距接近"自动定位三张卡。分辨率、UI 缩放都不影响。

不想开一局也能先看效果，两种看法：

```bash
# ① 在桌面上弹出真正的那块浮窗（内容用真实数据，不抓屏、不读对局）
.venv/Scripts/python.exe -m app.main --demo --champion=Ahri

# ② 生成静态预览：模拟对局画面 + 可切换 6 个英雄的网页
.venv/Scripts/python.exe tools/demo.py      # -> demo/preview.html
```

## 现在什么能用

| 模块 | 状态 |
|---|---|
| 抓屏 + OCR 中文 | ✅ 已在本机验证（抓图 15ms，OCR 171ms） |
| 卡名 → 强化条目匹配 | ✅ 离线评测：**作答准确率 99.6%**（1084 次自信作答，错 4 次） |
| 强化目录（286 条 / 中文名 / 稀有度 / 官方标签） | ✅ 官方 LCU 数据，含海克斯大乱斗专属池 |
| 每英雄强度统计 | ✅ 来自 op.gg，按英雄给表现分与选取率 |
| 打分排序 + 理由 | ✅ 三段式 + 池内百分位 |
| **AI 解释「为什么选这个」** | ✅ OpenAI 兼容，异步 + 缓存 + 失败静默降级 |
| 浮窗（纯 Win32 + GDI+ 图标） | ✅ 已验证渲染，可拖动 + 记住位置 + 截图不可见 + 不抢焦点 |
| 出装推荐（op.gg 每英雄主路线） | ✅ 出门 / 鞋 / 核心三件 + 备选，带图标 |
| 2999 读英雄 / 等级 / 阵容 | ✅ 局内实测通过（中文客户端靠 `rawChampionName` 取英文 key） |
| **卡牌自动定位** | ✅ 整屏 OCR + 同行/等间距约束，不需要标定 |
| **自定义热键 + 设置窗** | ✅ 纯 Win32 手写（无 tkinter），改完即时生效 |
| **常驻控制条（点击识别）** | ✅ 置顶、不抢焦点、可拖动、截图不可见；热键被拦时的兜底入口 |
| **自动识别（不用按任何键）** | ✅ 每 2 秒扫一次，三张认全才弹，同一组只弹一次 |
| **打包 exe** | ✅ onedir，双击即用，数据外置可改 |
| 已拿强化的协同 | ❌ 2999 读不到，当前按"空"计算 |

## 数据从哪来（两层，职责不同）

```
目录层  官方 LCU 资源（免费、无 key、权威）
        cherry-augments.json   286 条：id / 中文名 / 稀有度 / 官方流派标签 / 图标
        augment-lists.json     模式池：KIWI + KIWI_JADE = 海克斯大乱斗实际启用的强化
统计层  op.gg（每英雄）
        /api/contents/stats/champions/{id}/aram-augments
        -> performance 表现分 / popular 选取率 / tier 全局梯队
出装层  op.gg 网页（没有 JSON 接口，只能解析 HTML 表格）
        /zh-cn/lol/modes/aram-mayhem/{champion}/build
        -> 出门装 / 鞋子 / 核心装备 三张表，每张 2~3 条路线
        item 中文名与图标另从 Data Dragon 取（863 件）
```

**关键坑**：op.gg 用的是 `cherry-augments` 里的 id（如 2077 = 贪欲束缚），
和 CommunityDragon `arena/zh_cn.json` 那套小整数 id（1~405）**完全不是同一个命名空间**，
混用会得到满屏错误推荐。项目里所有地方只认前者。

`tier` 是全局梯队、`performance` 才是"这个英雄身上"的表现，所以打分时 perf 权重 0.75、tier 0.25。

更新数据（版本更新后跑一次，约 15 分钟）：

```bash
.venv/Scripts/python.exe tools/fetch_data.py             # 目录 + 英雄表（秒级）
.venv/Scripts/python.exe tools/fetch_stats.py            # op.gg 强化统计，173 个英雄（约 7 分钟）
.venv/Scripts/python.exe tools/fetch_data.py             # 再跑一次：把统计里发现的池外强化补进目录
.venv/Scripts/python.exe tools/fetch_builds.py           # op.gg 出装，173 页（约 12 分钟）
.venv/Scripts/python.exe tools/fetch_icons.py            # 装备/强化图标，已存在会跳过
```

`fetch_builds.py` 会把页面缓存到 `data/raw/build_cache/`（24 小时），重跑不会重复请求；
解析到 0 条时会明确报「页面结构可能变了」，不会静默写进空数据。


## 跑起来

```bash
cd aram-mayhem-helper
.venv/Scripts/python.exe tools/fetch_data.py      # 强化表 + 英雄表（秒级）
.venv/Scripts/python.exe tools/fetch_stats.py     # op.gg 每英雄强化统计（约 7 分钟）
.venv/Scripts/python.exe tools/fetch_builds.py    # op.gg 每英雄出装（约 12 分钟）
.venv/Scripts/python.exe tools/fetch_icons.py     # 图标
.venv/Scripts/python.exe tools/demo.py            # 不进游戏先看效果 → demo/preview.html
.venv/Scripts/python.exe -m app.main              # 启动，等 F6
```

依赖已装在 `.venv` 里（只有 5 个 winrt 包，没有 OpenCV、没有 torch、没有 Electron）。

## 打包成 exe

```bash
.venv/Scripts/python.exe build_exe.py
```

产物在 `dist/ARAMHelper/`：`ARAMHelper.exe` + `data/` + `使用说明.txt`，约 28MB。

两个刻意的决定：

- **onedir 不是 onefile**：onefile 每次启动都要解压几十 MB 到临时目录，首次要好几秒；而这是"按 F6 就要结果"的场景。
- **`data/` 放在 exe 旁边，不塞进包里**：玩家要能改配置、看标定截图、重新抓数据。塞进包内就全成只读资源了。

`data/raw/`（100MB+ 的抓取缓存）和 `data/debug/` 不打进包。

## 认不出卡怎么办

现在的定位是自动的，一般不需要调。万一认不出，按 **F9**，会往 `data/debug/` 存：

| 文件 | 用来看什么 |
|---|---|
| `calib_full.png` | 当时的整个游戏画面 —— 首先确认卡确实刷出来了、没被挡住 |
| `calib_boxes.png` | 程序以为的卡名位置（画了框） |
| `card_1~3.png` | 按那个位置裁出来的三块 |

同时浮窗上会写出"自动定位到了哪几张"，日志里也有一行。如果框明显偏了，仍然可以用 `tools/calibrate.py` + `data/layout.json` 手工微调那条回退路径：

```json
{
 "row":  {"cx": 0.5, "cy": 0.42, "w": 0.62, "h": 0.30, "gap": 0.015},
 "name": {"y": 0.52, "h": 0.20, "pad": 0.05}
}
```

### 只认出两张

整屏识别是横着切成几条竖条分别喂给 OCR 的（4K 整帧一次喂进去一个字都读不出来，见下节）。
代价是**卡名有可能压在两条竖条的切割线上被切坏**——左边那条少尾字、右边那条少首字，
两边都读不全，这张卡就丢了。

所以 `_detect()` 在只凑到两张时会走一次"定点补认"：用已知两张的位置反推第三张的中心
（`detect.expected_rects()`：两张离得远就是缺中间，否则往两侧找），只把那一小块
（约屏宽 13%，宽一档 17%）裁出来单独识别。小图里没有切割线、字相对更大，实测补回率 3/3。

还有一层保险：`find_cards()` 末尾会按 cx 去重（`_dedupe_by_slot()`）——同一张卡上的
卡名、类别标签、效果说明 cx 几乎重合，只留分最高的那条，免得某个误匹配把真卡挤到 `[:3]` 之外。

补认也失败时就存现场：`data/debug/miss_HHMMSS.png` + 同名 `.txt`（整屏每一行 OCR 的文字、
坐标、匹配分全在里面）。下次再只出两张，把这两个文件发过来就能直接定位。

`cy` 往下调卡名框就往下走，`h` 是框高，`pad` 是左右内缩。整行水平居中这件事一般不用改。

## 热键

默认 F6 识别 / F7 收起 / F8 设置 / F9 标定。按 **F8** 打开设置窗，点方块再按键即可改（支持 Ctrl/Alt/Shift，也支持小键盘和方括号这类键）。配置存在 `data/config.json`，改完即时生效、不用重启。

设置窗是纯 Win32 手写的 —— 这台机器的 Python 没带 tkinter，而且改键时必须能收到真实键盘输入，用系统控件最可靠。捕获键盘用的是 `WH_KEYBOARD_LL` 低级钩子，因为焦点落在按钮上时父窗口收不到 `WM_KEYDOWN`。

### 热键为什么不保证能用

`RegisterHotKey` 注册成功只代表"这个组合键归我了"，不代表游戏在前台时能收到 `WM_HOTKEY`。游戏进程的完整性级别比本工具高时（以管理员启动、带反作弊的客户端常见），Windows 会把这条消息拦掉，表现就是"设置里写着 F6，按了没反应"。

所以有个不依赖热键的入口：屏幕顶部那条常驻控制条。它用 `WS_EX_NOACTIVATE` 创建 —— 点它不会把游戏切到后台、不会打断操作；再叠加 `WDA_EXCLUDEFROMCAPTURE`，抓屏时它不存在，不会干扰自己的 OCR。按钮全是自己画的矩形 + 命中测试，没有子窗口，也就没有焦点问题。

想彻底解决热键：右键 `ARAMHelper.exe` → 以管理员身份运行（两边权限一致，消息就穿得过去）。代价是每次启动都要过 UAC。

### 浮窗为什么原本拖不动，现在怎么做的

浮窗原来是 `WS_EX_TRANSPARENT`（鼠标穿透）——好处是鼠标能直接点到下面的游戏，代价是它收不到任何鼠标消息，所以拖不动。

现在的取舍是：**默认不穿透**，于是能按住拖动，松手把坐标写回 `config.overlay_x/y`，下次还弹在原处；布局变了（内容变长）也只会夹进屏幕内，不会跳回居中。想恢复穿透就在 `config.json` 里把 `overlay_pin` 设成 `true`，浮窗改回穿透模式，但也就不能拖了。

拖动的鼠标坐标走 `Overlay._cursor()` 而不是直接调 `GetCursorPos`：这台机器上光标会被输入重定向，只有把读光标这一步单独抽出来，测试才能注入固定值、做出确定性的断言（`tools/probe_overlay_drag.py`）。

## 英雄为什么不认识（中文客户端的 championName）

2999 的 `allPlayers[].championName` 在中文客户端返回的是**本地化名**（`上古领主`），而 Data Dragon 的表里只有英文 key（`Skarner`）。原来代码优先用 `championName` 去查表，查不到就一路退化成"未知英雄"，排序也退回全英雄均值。

修法是三层都放开：

1. `game.champion_key_of()` 从 `rawChampionName`（`game_character_displayname_Skarner`）剥出英文 key，这是唯一稳定的字段；
2. `SelfState` 多存一个 `champion_key`，`_champion()` 按 key → raw → 中文名 依次试；
3. `Catalog` 建了 `by_cn` / `by_lower` 两张反查表，中文名、大小写、raw 全名都能命中。

顺带把 `allies/enemies` 也统一成英文 key，免得协同评分拿到的是中文名。

还有一个空窗：自动识别可能赶在 `poll_game` 第一次轮询之前触发，那时 `state` 还是 `None`。所以 `_champion()` 发现 `state` 为空时会同步补读一次。`--once` 模式也会先写一行"对局接口：英雄 Skarner / 上古领主 等级 16"到日志，排查时先看这行。

## 自动识别，以及 4K 屏为什么"什么都没识别到"

自动模式每 `auto_interval`（默认 2 秒）抓一帧、识别、出结论；认出三张才弹，用强化 id 的集合做指纹去重，同一组只弹一次，弹完歇 6 秒不重复 OCR。

真正的坑不在自动模式，在 OCR 的**喂图尺寸**：

> 3840×2160 整帧丢给 Windows OCR，三张卡的名字**一个字都读不出来**——只捡到右上角的 FPS、金币这些数字。
> 同一张图切成 3 条 1280 宽的竖条再逐条识别，`仆从大师 / 狂徒豪气 / 星界躯体` 全部读出，相似度 1.00。

不是参数问题，是引擎的行检测在"宽图 + 花哨卡面背景 + 小字"这个组合下会整片放弃。切窄之后字相对视野变大，就正常了。所以 `ocr.recognize_frame()` 是所有整屏识别的唯一入口，别再用 `recognize_boxes()` 直接喂整帧。

竖条宽度定在 1280 是实测的：960 太窄也开始漏（最左那条读到 0 行），1280 稳定。4K 三条约 210~350ms。

## 目录

```
app/
  capture.py     抓屏（GDI BitBlt）、找对局窗口、点击穿透、截图排除、画框
  ocr.py         Windows OCR 后端（zh-Hans），带文字位置
  detect.py      整屏 OCR 结果 → 这一轮的三张卡（同行 + 等间距约束）
  layout.py      卡片区域 → 三个卡名矩形（自动定位失败时的回退路径）
  match.py       脏文本 → 唯一强化条目（编辑距离 + 字符集，宁可不答）
  catalog.py     强化表 / 英雄表 / 流派标签
  score.py       打分与理由
  ai.py          AI 解释（OpenAI 兼容 + 缓存 + 降级）
  build.py       出装：op.gg 三段式 → 浮窗行
  overlay.py     纯 Win32 分层浮窗（GDI 文字 + GDI+ 图标 + 可拖动）
  panel.py       常驻控制条（自绘按钮 + 命中测试，点击不抢焦点）
  config.py      配置与虚拟键码换算
  hotkeys.py     全局热键（可运行时改键）
  settings_win.py 设置窗（纯 Win32 控件 + 低级键盘钩子）
  game.py        2999 只读接口
  main.py        主流程
build_exe.py     一键打包成 exe
run_helper.py    打包入口
tools/
  fetch_data.py    抓强化目录与英雄表
  fetch_stats.py   抓 op.gg 每英雄强化统计
  fetch_builds.py  抓 op.gg 每英雄出装（解析 HTML 表格）
  fetch_icons.py   下载装备与强化图标
  fetch_augment_desc.py 从 cdragon arena 表补强化效果文案（100/286）
  demo.py          不开游戏跑通整条链路，产出 PNG + HTML 预览
  calibrate.py     卡名区域标定（回退路径，一般用不到）
  probe_ocr.py     OCR 冒烟测试
  probe_settings.py 验证设置窗能打开
  probe_keys.py     验证改键链路（真实键盘事件）
  probe_save.py     验证保存与读回
  probe_hotkey.py   验证全局热键能触发
  probe_exe.py      验证打包产物（浮窗 + 热键）
  probe_panel.py    验证控制条：8 个按钮 + 拖动位移
  probe_overlay_drag.py 验证浮窗可拖动、位置能记住、二次显示不跳位
  probe_overlay_scale.py 验证字号倍数真的改了窗口尺寸、能存能读、越界会夹紧
  diag_cards.py     回放一帧（活捉或 data/debug 里的 png），逐行打印为什么留/为什么丢
  probe_slot_rescue.py  只认出两张时的定点补认：逐张抽掉再补、模拟卡名压在竖条切割线上
  probe_font_scale.py 离屏渲染 1.0×/自动/2.0× 三张字号对比图
  probe_settings_shot.py 用 PrintWindow 抓设置窗（被游戏盖住也能看）
  probe_auto.py     验证自动识别只弹一次、关掉后不弹
  probe_calib.py    用真实对局截图复现 OCR 与定位
  probe_ai.py       用本地假服务验 AI 链路（格式/缓存/两种失败降级）
  probe_settings_layout.py 静态校验设置窗坐标（不弹窗、不干扰对局）
tests/
  test_match.py   匹配器离线评测
```

## AI 解释：它到底能说什么，不能说什么

先说数据边界，这是整个设计的出发点：

| 字段 | 来源 | 有没有 |
|---|---|---|
| `performance` 本英雄表现分 | op.gg | ✅ |
| `popular` 选取率 | op.gg | ✅ |
| `tier` 梯队 | op.gg | ✅ |
| 强化效果文案 | cdragon arena 表 | ⚠️ 只有 100/286 条 |
| 胜率 | 谁都没有 | ❌ |

**op.gg 不给胜率，只给 performance。** 所以 AI 的职责被刻意限制成"把数字 + 英雄机制 + 效果文案串成一句人话"，prompt 里写死了三条禁令：不许出现输入里没有的统计量、不许在标注「效果=未知」时描述具体效果、不许假装某条有本英雄样本。这三条比"写得漂亮"重要得多——编出来的胜率玩家是会信的。

### 缺的那 186 条文案

LCU 的 `cherry-augments.json` 里 `summaryDescription` **286 条全空**（中英文都空），所以目录一开始只有名字。`tools/fetch_augment_desc.py` 从 cdragon 的 `arena/zh_cn.json` 补上了 100 条，做法是把 `@Health@` 这类占位符用 `dataValues` 的第一档数值代进去：

```
"获得@Health@生命值，但你造成的伤害降低@DamageReduction*100@%。"
  -> 获得1000生命值，但你造成的伤害降低10%。
```

剩下 186 条是海克斯大乱斗专属、竞技场没有的，Riot 没在任何公开 JSON 里给文案（op.gg 的 HTML、DDragon、cdragon 的 hovertips/lobby 都翻过）。所以对这 186 条，`_card_line()` 会写「效果=未知（数据源没有这条的文案）」，把模型的盲点直接告诉它，而不是让它自由发挥。

### 为什么必须异步 + 缓存

自动识别每 2 秒扫一次，一次 LLM 调用要 1~3 秒还花钱。所以：

- 浮窗先用本地规则**立刻**出排序，AI 单独在线程里跑，到货后只重画一次
- 指纹 = `英雄key + 三张卡 api 排序`，命中 `data/ai_cache.json` 就不再发请求
- 模型返回的不是 JSON、超时、连不上——`explain_cached()` 一律返回空 dict，浮窗退回只显示数据理由

`tools/probe_ai.py` 用本地假服务把这四条全测了（含"模型返回一句废话"和"端口不通"两种失败），不需要真 key、不产生费用。

## 三个刻意的设计取舍

**1. 为什么用 OCR 而不是读接口**
2999（Live Client Data）里**没有**强化符文字段，本地接口只能拿到英雄、等级、装备、事件。想拿到"现在刷的是哪三张卡"，只有两条路：OCR 自己的屏幕，或接 Overwolf GEP。选了前者——不引入额外运行时，也不碰游戏进程。

**2. 为什么宁可不答**
卡名一般 3–6 个汉字，OCR 错一个字就可能撞上另一条形近的卡名（`去质` vs `去质器`）。所以设了双重门槛：相似度 ≥0.62 **且** 领先第二名 ≥0.05 才算自信；不达标就显示"未识别 + 最接近的候选"，让你自己判断。给错答案比不给更伤信任。

**3. 为什么浮窗不抢焦点、还拍不到**
`WS_EX_TRANSPARENT` 让鼠标穿透（v0.1 浮窗没有任何可点的东西，穿透是纯收益）；`WS_EX_NOACTIVATE` 不抢焦点；`WDA_EXCLUDEFROMCAPTURE` 让自己截图/录屏都拍不到它——顺带保证抓屏时不会抓到自己画的卡片。

## 已知限制

- **已拿强化读不到**：2999 只有部分"授予召唤师技能"的强化会在 `summonerSpells[].rawDisplayName` 留 `Augment_ARAM__` 前缀，覆盖不全，所以协同项暂时不生效。
- **op.gg 样本不全**：每个英雄只有 94~173 条（中位 126），而池子有 286 条。缺样本的条目用"全英雄均值 + 尺度平移"兜底并扣 5%，理由里会写明"本英雄样本不足"，不会假装是实测值。
- **没有描述文本**：官方 LCU 的 `summaryDescription` 字段是空的，强化效果描述藏在游戏二进制资源里，暂时不展示——只显示名字、稀有度、流派标签。
- **赛季之星没建模**：26.21 起每局开局有一个改写规则的"赛季之星"（四选一、阵亡复活等），会影响该拿什么。数据结构里留了位置，逻辑没做。
- **出装不做动态调整**：只按 op.gg 的主路线给，不因为"你已经买了暴风之剑"而改口。装备合成路径要靠 Data Dragon 现算，算错就会让你重复购买，比不提示更糟。
- **强化图标缺 30%**：op.gg 的 CDN 只覆盖大部分强化，少数（事件/占位类）没有图，浮窗会自动退化成纯文字。
- **匹配覆盖率**：合成噪声下自信作答率 63%。真实对局字体清晰，应该高不少；如果实测偏低，先调 `layout.json` 把框框准。

## 下一步（按性价比排序）

1. 真人对局验证自动定位的命中率（认不出就把 F9 截图发我）
2. 补已拿强化：OCR 选完卡后屏幕上的"已获得"提示，或读 `summonerSpells` 的窄口径信号
3. 出装与强化联动：例如拿到"焚天"后核心装往技能循环偏
4. 商店打开时（F7）单独弹一个只显示出装的短面板
5. 托盘图标（右键菜单：设置 / 退出），现在只能任务管理器结束

## 路线图（v2 方向）

**1. 桌面宠物形态**
把现在的"顶部横条 + 浮窗"换成一个挂在游戏画面上的小宠物：宠物本体常驻（置顶、不抢焦点、录屏不可见，
这三点现在的控制条已经验证过），强化刷新时由宠物**说话/弹出气泡**把三张卡的推荐讲出来，选完自己缩回去。
技术上是在现有 `panel.py`（Win32 分层窗口 + 拖动）和 `overlay.py`（GDI+ 逐行绘制）之上加一层动画导演：
待机、说话、指向某个选项、收起，四个状态足以表达"该选哪张"。
ARAM 大乱斗的节奏是"打一波 → 选卡 → 再打一波"，宠物最好只在选卡那几秒出现，其余时间缩到角落不挡视野。

**2. 按对面阵容算出装**
现在 `builds.py` 的推荐完全来自 op.gg 的全局统计（该英雄最常出什么），没有"对面是谁"这个维度。
要做的是：从 2999 的 `allPlayers` 拿对面五个英雄 → 归类威胁类型（回复 / 重甲 / 高爆发 / 强控 / 突进）
→ 在 op.gg 的候选装备里按标签重排（重伤克制回复、穿甲克制重甲、秒表/护盾克制爆发），
并在面板上写出**改判理由**（"对面有 2 个回复英雄，把小件换成 湮灭宝珠"），而不是只给一串装备名。
数据侧要先补一层装备标签（`data/items.json` 里已有官方 tags，但缺"克制什么"这一维），
再在 `score.py` 的排序里加一个可解释的加权项。

> 这两条都会动到现在的"纯本地规则 + OCR"结构，所以先把 v1 的识别稳定性和命中率打在公屏上（见"已知限制"），
> 再往上叠功能。
