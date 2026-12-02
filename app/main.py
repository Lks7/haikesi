"""主程序：进对局后按热键，识别当前刷出的三张强化卡，给出该拿的顺序 + 出装。

运行：
    python -m app.main                # 带浮窗，等热键
    python -m app.main --setup        # 只打开按键设置
    python -m app.main --once         # 识别一次就退出（调试用）
    python -m app.main --demo         # 不进游戏，直接弹一块真浮窗看效果
    python -m app.main --history      # 只补一次历史战绩，然后退出

默认热键（可在设置窗里改，也可用 F8 随时打开设置）：
    F6 识别三张卡    F7 收起    F8 设置    F9 标定截图
"""

from __future__ import annotations

import ctypes
import json
import queue
import random
import sys
import threading
import time
import traceback

from . import build as build_data
from . import capture, detect, game
from . import ai as ai_mod
from . import config as config_mod
from . import lcu, local, history, match, netcfg, ocr, postgame, telemetry, updater
from . import score as scoring
from .catalog import Catalog
from .config import Config
from .hotkeys import Hotkeys
from .layout import load_layout, name_rects
from .overlay import (
    ASH,
    BLUE,
    DIM,
    GOLD,
    GOLD_HOT,
    GREY,
    RED,
    SCORE_GOLD,
    TEAL,
    WHITE,
    Overlay,
    auto_scale,
)
from .tags import CardTags
from .panel import ControlPanel

DATA = config_mod.DATA
ROOT = config_mod.ROOT
LAYOUT_FILE = DATA / "layout.json"
DEBUG_DIR = DATA / "debug"
LOG_FILE = DATA / "run.log"

HIDE_AFTER = 25.0   # 浮窗自动收起时间（配置里可改）

# 语义 tone -> 颜色。渲染层只认 tone，换配色时不用改业务代码。
TONE = {
    "title": GOLD,
    # 四档结论词：金 = 无敌（贴卡块还会亮光晕），青 = 很合适，白 = 能用，暗 = 别拿
    "win": GOLD_HOT,
    "great": TEAL,
    "ok": WHITE,
    "bad": ASH,
    "hot": TEAL,
    "rec": WHITE,
    "score": SCORE_GOLD,   # 分数：大字号 + 金色，优先级高于结论词
    "reason": GREY,
    "ai": BLUE,
    "label": DIM,
    "sub": GREY,
    "faint": DIM,
    "warn": RED,
}

# 贴卡块顶部色条：按四档结论着色（比原来按名次着色更直觉）
TAG_ACCENT = {
    scoring.VERDICT_INVINCIBLE: GOLD_HOT,
    scoring.VERDICT_GREAT: TEAL,
    scoring.VERDICT_OK: WHITE,
    scoring.VERDICT_BAD: ASH,
}


def paint(lines: list[dict]) -> list[dict]:
    """语义 tone -> 颜色。渲染层只认 color，业务层只写 tone。

    贴卡块以前漏了这一步：`format_tag_lines` 给的是 tone，而 `Overlay._norm`
    只认 color，结果三行全是默认白字，结论词分不出档、分数也点不出来。
    大浮窗和贴卡走同一个函数，就不会再各写一套。
    """
    return [
        {
            "text": ln["text"],
            "color": TONE.get(ln.get("tone", "sub"), GREY),
            "size": ln.get("size", 14),
            "icon": ln.get("icon"),
            "bold": bool(ln.get("bold")),
        }
        for ln in lines
    ]


def log(msg: str) -> None:
    """打包成无控制台程序后 stdout 是 None，print 会炸，日志必须落盘。"""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 400_000:
            LOG_FILE.replace(LOG_FILE.with_name("run.old.log"))
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def _install_crash_log() -> None:
    """未捕获异常先落一份到 data/run.log 再退出。

    双击 exe / 双击 run.bat 时控制台一闪就没了，traceback 只留在屏幕上零点几秒，
    等于什么都没留下。写进日志至少事后能查——上次那个 augment_round 的
    AttributeError 就是靠这个思路才定位到的。
    """

    def hook(exc_type, exc, tb):  # noqa: ANN001
        try:
            if _CONSOLE_MIN:
                set_console_minimized(False)   # 崩了就还原窗口，否则报错也看不见
            log("".join(traceback.format_exception(exc_type, exc, tb)).rstrip())
        except Exception:  # noqa: BLE001
            pass
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook


def alert(text: str, title: str = "海克斯大乱斗助手") -> None:
    """没有控制台时，出问题必须能让人看见。"""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x00000010)
    except Exception:  # noqa: BLE001
        pass


_MUTEX = None
_CONSOLE_MIN = False


def set_console_minimized(on: bool) -> None:
    """把 run.bat 那个控制台窗口最小化 / 还原。

    为什么必须做：run.bat 的控制台默认浮在屏幕左上，正好盖住左边两张卡的卡名——
    OCR 读不到被盖住的部分，表现就是"有时候只认出 1 张卡"。这不是识别算法的问题，
    是把日志窗口开在了取景框里。启动时最小化、退出或崩溃时还原，既不挡卡也不影响看报错。
    """
    global _CONSOLE_MIN
    try:
        hwnd = int(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:  # noqa: BLE001
        return
    if not hwnd:
        return
    try:
        ctypes.windll.user32.ShowWindow(hwnd, 6 if on else 9)  # SW_MINIMIZE / SW_RESTORE
        _CONSOLE_MIN = on
    except Exception:  # noqa: BLE001
        pass


def is_admin() -> bool:
    """游戏以管理员启动时，普通权限进程注册的热键会被系统拦掉——要先知道自己几斤几两。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def claim_single_instance(name: str = "ARAMMayhemHelper") -> bool:
    """双击两次会起两个进程，第二个注册热键必然失败——不如直接拦住。

    互斥体句柄要一直持有，所以存在模块级变量里；进程退出时系统自动释放。
    """
    global _MUTEX
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        _MUTEX = k32.CreateMutexW(None, False, f"Local\\{name}")
        return ctypes.get_last_error() != 183    # ERROR_ALREADY_EXISTS
    except Exception:  # noqa: BLE001
        return True


class App:
    def __init__(self, catalog: Catalog, cfg: Config | None = None) -> None:
        self.catalog = catalog
        self.cfg = cfg or config_mod.load()
        self.builds = build_data.BuildIndex()
        self.layout = load_layout(LAYOUT_FILE)
        self.overlay: Overlay | None = None
        self.tags = None                     # CardTags：贴三张卡上方的那三块
        self.hotkeys: Hotkeys | None = None
        self.panel: ControlPanel | None = None
        self.events: queue.Queue = queue.Queue()
        self.state: game.SelfState | None = None
        self.busy = False
        self._last_auto = 0.0
        self._last_shown = 0.0
        self._cooldown = 0.0
        self._last_keys: frozenset | None = None
        # 这一组卡已经"缺张"重试了几次。卡牌有入场/重随动画，中途那一帧经常只有
        # 两个卡名、第三张还是个空框（4K 实测现场图就是这样），等半秒再扫就齐了。
        self._partial = 0
        # ---- AI 解释 ----
        self._ai_mem: dict[str, dict[str, str]] = {}   # 指纹 -> {api: 解释}
        self._ai_flying = ""                           # 正在问的那一组
        self._ai_fp = ""                               # 当前浮窗是哪一组
        self._last_cards: list = []
        self._last_cost = 0.0
        self._last_pass = 1            # 这一帧扫了几遍（1=只扫卡名带，>1=退回宽带了）
        self._miss_saved = 0.0
        self._last_payload: list[dict] | None = None   # 改字号后原样重画用
        self._frame_origin = (0, 0)   # 客户区在屏幕上的左上角，贴卡提示要用它换算
        self._frame_size = (0, 0)
        self._last_tags: list = []    # 三张卡上方的三块内容，收起/重画时要用
        self._empty_scans = 0          # 连续几次没扫到卡（卡选完就收掉贴卡提示）
        # ---- 局末评价 ----
        self._rounds: list[dict] = []  # 本局每一轮刷了哪三张、当时各多少分
        self._last_full = None         # 2999 最后一帧（全员装备），局末兜底用
        self._report: list[dict] = []  # 最近一次战报，控制条【战报】要能重看
        self._pg_busy = False
        # ---- 联网：数据热更新 + 匿名上传。都可关，失败不影响任何本地功能 ----
        self._data_stale = False       # 拉到新版数据，等空场再重建 Catalog
        self._last_push = 0.0

    # ---------- 小工具 ----------
    @staticmethod
    def _msg(text: str, tone: str = "sub") -> list[dict]:
        return [{"text": text, "tone": tone, "size": 14}]

    def _refresh_state(self) -> None:
        """同步补读一次对局数据。

        自动识别可能在 poll_game 第一次轮询之前就触发，那时 state 还是 None，
        结果就会写成"未知英雄"——补读一次能消掉这个空窗。
        """
        try:
            self.state = game.read_self_state()
        except game.NotInGame:
            self.state = None
        except Exception:  # noqa: BLE001
            self.state = None

    def _champion(self):
        if self.state is None:
            self._refresh_state()
        if self.state is None:
            return None
        # 顺序很重要：中文客户端的 championName 是"上古领主"这种本地化名，
        # 而表里只有英文 key，所以优先用 rawChampionName 剥出来的 key。
        for cand in (self.state.champion_key, self.state.raw_champion, self.state.champion):
            champ = self.catalog.champion_by_any(cand)
            if champ is not None:
                return champ
        return None

    def _state_line(self) -> str:
        """给日志用的一行对局摘要，排查"没读到英雄"时看这个。"""
        s = self.state
        if s is None:
            return "2999 未连上（不在对局或客户端未开放本地接口）"
        return f"英雄 {s.champion_key or '?'} / {s.champion or '?'} 等级 {s.level}"

    def _grab_client(self):
        hwnd = capture.find_game_window()
        if not hwnd:
            return None
        x, y, w, h = capture.client_rect(hwnd)
        return capture.grab(x, y, w, h), w, h

    # ---------- 识别 ----------
    def _scan_layout(self, frame: bytes, w: int, h: int) -> list:
        """按已标定的三个框分别识别。只在自动定位凑不齐时用。"""
        found = []
        for rect in name_rects(w, h, self.layout):
            try:
                sub = capture.crop(frame, w, rect.x, rect.y, rect.w, rect.h)
                text = ocr.recognize(sub, rect.w, rect.h)
            except Exception:  # noqa: BLE001
                continue
            res = match.match_one(text, self.catalog)
            if res.confident and res.best is not None:
                found.append(res.best)
        return found

    def _rescan_slots(self, frame: bytes, w: int, h: int, cards) -> list:
        """凑不齐三张时，把缺的那张所在的区域单独裁出来重新识别。

        整屏识别失败的那张，往往是卡名压在竖条切割线上被切成了两半
        （左边那条少尾字、右边那条少首字），整屏再扫一遍结果只会一模一样。
        而单独裁一小块：框里没有切割线、字相对视野更大，识别率明显更高。
        代价只在失败路径上——正常认出三张时完全不跑这段。
        """
        from .detect import Card
        from .ocr import OcrBox

        out: list = []
        seen = {c.aug.api for c in cards}
        for x, y, rw, rh in detect.expected_rects(cards, w, h):
            if len(cards) + len(out) >= 3:
                break
            try:
                sub = capture.crop(frame, w, x, y, rw, rh)
                text = ocr.recognize(sub, rw, rh)
            except Exception as exc:  # noqa: BLE001
                log(f"补认失败（{x},{y} {rw}x{rh}）：{exc}")
                continue
            res = match.match_one(text, self.catalog)
            if not res.confident or res.best is None or res.best.api in seen:
                continue
            seen.add(res.best.api)
            out.append(Card(res.best, OcrBox(text, x, y, rw, rh), res.score))
            log(f"定点补认：{res.best.name}（相似度 {res.score:.2f}，框 {rw}x{rh}）")
        return out

    def _detect(self, thorough: bool = False):
        """抓一帧 → 找出这一轮的三张卡。返回 (cards, cost_ms, 错误文案)。

        thorough=True 是手动按【识别】时走的：认不全就一路放宽到整帧，慢但尽量给结果。
        自动模式只走"卡名带 → 卡块带"，因为它在局内每 2 秒跑一次：
          1) 卡名带命中就完事，4K 约 40ms；
          2) 没凑齐三张才放宽一档（约 220ms）；
          3) 一张都没认出来 = 这会儿没在选卡，直接返回，别再花 400ms 扫整屏——
             自动识别每 2 秒跑一次，扫整屏会让游戏掉帧、控制条点着也发木。
        """
        hwnd = capture.find_game_window()
        if not hwnd:
            return None, 0.0, "没找到对局窗口。确认游戏是【无边框】窗口模式，并且已经在局内。"
        try:
            x, y, w, h = capture.client_rect(hwnd)
            frame = capture.grab(x, y, w, h)
            self._frame_origin = (x, y)
            self._frame_size = (w, h)
        except Exception as exc:  # noqa: BLE001
            return None, 0.0, f"抓屏失败：{exc}"

        t0 = time.perf_counter()
        passes = 0
        boxes: list = []
        try:
            # 一定是 recognize_frame（分竖条），不是 recognize_boxes：4K 整帧一次喂进去，
            # 卡名一个字都读不出来。原因见 ocr.py 里的注释。
            #
            # 第一遍只扫卡名所在的那一条横带：像素只有整帧的三成，
            # 实测 4K 240ms→37ms。绝大多数情况这一遍就够了。
            boxes = ocr.recognize_frame(frame, w, h, band=ocr.TITLE_BAND)
            passes = 1
            cards = detect.find_cards(boxes, self.catalog, w, h)
            if 0 < len(cards) < 3 or (thorough and not cards):
                # 认到 1~2 张：缺的那张可能是卡名被 UI 缩放带出了窄带，铺开再扫一次。
                boxes += ocr.recognize_frame(frame, w, h, band=ocr.CARD_BAND)
                passes += 1
                cards = detect.find_cards(boxes, self.catalog, w, h)
            if thorough and len(cards) < 3:
                # 手动点【识别】才值得整帧兜底（极端缩放、卡块贴边）。
                boxes += ocr.recognize_frame(frame, w, h)
                passes += 1
                cards = detect.find_cards(boxes, self.catalog, w, h)
        except Exception as exc:  # noqa: BLE001
            return None, 0.0, f"OCR 出错：{exc}"

        # 只有一两张时定点补认：按已知卡的位置反推缺的那张在哪，只把那一小块
        # 重新识别一次。整屏再扫一遍是没用的——切坏它的就是竖条切割线。
        if 0 < len(cards) < 3:
            got = self._rescan_slots(frame, w, h, cards)
            if got:
                cards = sorted(list(cards) + got, key=lambda c: c.box.cx)[:3]
        cost = (time.perf_counter() - t0) * 1000
        self._last_pass = passes

        # 自动定位凑不齐时，退回"按标定框逐块识别"——小块识别更准，但要先标定过。
        # 定点补认已经试过还不行才走这条，并且张数封顶三张（多出来的一定是误认）。
        if len(cards) < 3 and LAYOUT_FILE.exists():
            extra = [a for a in self._scan_layout(frame, w, h) if a.api not in {c.aug.api for c in cards}]
            if extra:
                from .detect import Card
                from .ocr import OcrBox

                dummy = OcrBox("", 0, 0, 1, 1)
                cards = (list(cards) + [Card(a, dummy, 1.0) for a in extra])[:3]
        if 0 < len(cards) < 3:
            self._dump_miss(frame, w, h, boxes, cards)
        return cards, cost, None

    def _dump_miss(self, frame: bytes, w: int, h: int, boxes, cards) -> None:
        """凑不齐三张时，把这一帧和整屏 OCR 结果一起存下来。

        "只认出两张"靠猜是猜不出来的：可能是字没读出、可能是读出来被过滤、
        也可能是匹配分不够。只有图和框才能分辨，所以留一份现场。
        一分钟最多存一份，免得对着一屏卡刷几十张图。
        """
        now = time.time()
        if now - self._miss_saved < 60:
            return
        self._miss_saved = now
        try:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%H%M%S")
            png = DEBUG_DIR / f"miss_{stamp}.png"
            capture.save_bgra_png(str(png), frame, w, h)
            lines = [
                f"图像 {w}x{h}　认出 {len(cards)} 张："
                f"{'、'.join(c.aug.name for c in cards)}",
                f"阈值 MIN_CHARS={detect.MIN_CHARS} MAX_CHARS={detect.MAX_CHARS} "
                f"MAX_W={w * detect.MAX_WIDTH_RATIO:.0f}",
                "--- 整屏 OCR 的每一行 ---",
            ]
            for b in sorted(boxes, key=lambda d: (d.cy, d.cx)):
                res = match.match_one(b.text, self.catalog)
                best = f"→ {res.best.name} {res.score:.2f}/{res.margin:.2f}" if res.best else "→ 无"
                lines.append(f"[{b.x},{b.y} {b.w}x{b.h}] 「{b.text}」 {best}")
            png.with_suffix(".txt").write_text("\n".join(lines), encoding="utf-8")
            log(f"只认出 {len(cards)} 张，现场已存 data/debug/{png.name}（附同名 .txt）")
        except Exception as exc:  # noqa: BLE001
            log(f"存现场失败：{exc}")

    @staticmethod
    def _ai_fingerprint(champ, offered) -> str:
        ids = ",".join(sorted(a.api for a in offered if a.api))
        return f"{champ.key if champ else '?'}|{ids}"

    def _kick_ai(self, fp: str, champ, recs) -> None:
        """把"问 AI"扔到后台线程，绝不阻塞识别与浮窗。"""
        if not self.cfg.ai_ready or not recs:
            return
        if fp in self._ai_mem or fp == self._ai_flying:
            return
        self._ai_flying = fp
        threading.Thread(target=self._ai_worker, args=(fp, champ, recs), daemon=True).start()

    def _ai_worker(self, fp: str, champ, recs) -> None:
        cfg = ai_mod.AiConfig.of(self.cfg)
        try:
            reasons = ai_mod.explain_cached(cfg, champ, recs, self.builds.version)
        except Exception as exc:  # noqa: BLE001
            log(f"AI 解释失败：{exc}")
            reasons = {}
        self.events.put(("ai", (fp, reasons)))

    def _handle_ai(self, fp: str, reasons: dict[str, str]) -> None:
        """AI 结果回到主线程：存下来，如果这一组还在显示就原地刷新。"""
        self._ai_flying = ""
        if not reasons:
            log("AI 没有返回解释（检查 key / 模型名 / 网络，上面一行是具体错误）")
            return
        self._ai_mem[fp] = reasons
        if len(self._ai_mem) > 60:
            for k in list(self._ai_mem)[:20]:
                self._ai_mem.pop(k, None)
        log(f"AI 解释到了：{len(reasons)} 条")
        if fp == self._ai_fp and self._last_cards and self.overlay and self.overlay.visible:
            self.emit(self._lines(self._last_cards, self._last_cost, reasons))

    def _current_round(self) -> int:
        """按等级推第几轮：1~6 级第 1 轮，7 / 11 / 15 级各来一轮。

        为什么不用"第几次扫到卡"：玩家会重随，同一轮能连刷三次，
        按次数数会把重随记成第 3 轮。等级是游戏自己的规则，重随不会变它。
        """
        st = self.state
        if st is not None and st.level > 0:
            return st.augment_round
        return max(1, min(4, len(self._rounds) + 1))

    def _remember_round(self, cards, recs) -> None:
        """记下这一轮刷了哪三张、当时各多少分。局末"哪一轮选亏了"全靠它。"""
        n = self._current_round()
        item = {
            "n": n,
            "offered": [c.aug.api for c in cards],
            "scores": {r.aug.api: round(r.score, 1) for r in recs},
        }
        # 同一轮重随：覆盖而不是追加，保留最后决定的那一组
        self._rounds = [r for r in self._rounds if r.get("n") != n]
        self._rounds.append(item)
        self._rounds.sort(key=lambda r: r.get("n") or 0)

    def _lines(
        self,
        cards,
        cost: float,
        ai: dict[str, str] | None = None,
        remember: bool = False,
    ) -> list[dict]:
        champ = self._champion()
        offered = [c.aug for c in cards]
        recs = scoring.recommend(offered, champ, owned=[], catalog=self.catalog)
        fp = self._ai_fingerprint(champ, offered)
        self._ai_fp = fp
        self._last_cards, self._last_cost = cards, cost
        # 只在"真的扫到了一轮新卡"时记，重画（改字号、开关贴卡）不记，
        # 否则同一轮的分数会被反复覆盖成重画时的状态。
        if remember:
            self._remember_round(cards, recs)
        reasons = ai if ai is not None else self._ai_mem.get(fp, {})
        rnd = self.state.augment_round if self.state else "?"
        title = f"{champ.cn if champ else '未知英雄'} · 第 {rnd} 轮强化"
        lines: list[dict] = [{"text": title, "tone": "title", "size": 17}]
        if champ is None:
            why = (
                "2999 没连上（不在对局，或客户端没开放本地接口）"
                if self.state is None
                else f"英雄名对不上表：{self.state.champion or self.state.raw_champion or '空'}"
            )
            lines.append({"text": f"未识别英雄：{why}", "tone": "warn", "size": 12})
            lines.append({"text": "排序只能按全英雄通用强度", "tone": "faint", "size": 11})
        elif len(cards) < 3:
            lines.append({
                "text": f"只认出 {len(cards)} 张：另 {3 - len(cards)} 张字没读全，已定点补认一次仍失败，点【识别】可再试",
                "tone": "faint", "size": 12,
            })
        lines.extend(scoring.format_panel_lines(recs, reasons))
        # 分数是什么，必须写在脸上。原来只给"57分"，玩家既不知道分怎么来的，
        # 也没法判断 57 和 62 差得值不值。这行和耗时合并，不多占高度。
        extra = f"，扫了 {self._last_pass} 遍" if self._last_pass > 1 else ""
        pool = f"本英雄 {len(self.catalog.augments)} 张强化" if champ else "全英雄通用"
        lines.append({
            "text": f"识别用时 {cost:.0f}ms{extra}　·　分数＝{pool}里的百分位",
            "tone": "faint",
            "size": 11,
        })
        # 出装必须挂在英雄上，没有英雄就没有这条数据源。
        # 但"整块消失"会让人以为功能坏了，所以缺的时候也写清楚缺什么。
        if champ is not None:
            bl = self.builds.get(champ.key) or self.builds.get(champ.id)
            if bl:
                lines.extend(bl.panel_lines(self.builds.version))
            else:
                lines.append({"text": "出装　op.gg 没有这个英雄的数据", "tone": "faint", "size": 12})
        else:
            lines.append({"text": "出装　要先认出英雄才能给", "tone": "faint", "size": 12})
        self._kick_ai(fp, champ, recs)
        self._last_tags = self._tag_items(cards, recs, reasons)
        return lines

    def _tag_items(self, cards, recs, reasons: dict[str, str]) -> list:
        """把推荐拆成三份，配到三张卡上。坐标换成屏幕坐标（+客户区原点）。

        只给"有真实位置"的卡贴：布局回退路径造出来的假卡 box 是 (0,0,1,1)，
        贴上去三块会堆在屏幕左上角。
        """
        if not self.tags or not self.cfg.tags_on:
            return []
        real = [c for c in cards if c.box.w > 8 and c.box.h > 8]
        if not real:
            return []
        by_api = {r.aug.api: r for r in recs}
        ox, oy = self._frame_origin
        img_w = self._frame_size[0] or 1920
        out = []
        # tag_slots 按 cx 从左到右返回，和 real 的排序保持一一对应
        for card, (cx, top_y, box_w) in zip(sorted(real, key=lambda d: d.box.cx),
                                           detect.tag_slots(real, img_w)):
            r = by_api.get(card.aug.api)
            if r is None:
                continue
            lines = paint(scoring.format_tag_lines(r, reasons.get(card.aug.api), box_w))
            # 顶部色条跟着结论走：金色 = 无敌（还会亮光晕），青 = 很合适，
            # 白 = 能用，暗 = 别拿。三块并排时一眼分出高下。
            accent = TAG_ACCENT.get(r.verdict, ASH)
            out.append((ox + cx, oy + top_y, box_w, lines, accent, r.invincible))
        return out

    def toggle_tags(self) -> None:
        """控制条上的【卡上】：临时关掉贴卡提示，只看大浮窗。"""
        self.cfg.tags_on = not self.cfg.tags_on
        if self.panel:
            self.panel.set_toggle("tags", self.cfg.tags_on)
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"设置没存上：{exc}")
        log(f"卡上提示：{'开' if self.cfg.tags_on else '关'}")
        if not self.cfg.tags_on:
            if self.tags:
                self.tags.hide()
            return
        # 现在屏幕上还摆着上一轮的内容，直接按新设置重画，不用等下次识别
        if self._last_cards:
            self.emit(self._lines(self._last_cards, self._last_cost))

    def scan(self) -> list[dict]:
        # 手动触发（F6 / 点【识别】）值得多花时间：认不全就一路放宽到整帧。
        cards, cost, err = self._detect(thorough=True)
        if err:
            self._last_tags = []      # 报错时不能让上一轮的三块还挂在卡上方
            return self._msg(err, "warn")
        if not cards:
            self._last_tags = []
            hint = "没看到强化卡。确认三张卡已经刷出来（还没选），且游戏在无边框窗口模式下。"
            if not LAYOUT_FILE.exists():
                hint += f"\n还认不出来就按 {self.cfg.hotkey_calibrate} 存一张截图，把图发我调定位。"
            return self._msg(hint, "warn")
        self._partial = 0
        return self._lines(cards, cost, remember=True)

    def auto_tick(self) -> None:
        """自动模式：隔一会儿扫一次，三张都认出来且跟上次不同才弹。

        为什么不是"一有字就弹"：卡面会停留好几秒，同一个组合会被反复扫到十几次，
        每次都弹一遍等于屏幕一直在闪。用强化 id 的集合做指纹，同一组只弹一次。
        """
        if not self.cfg.auto_scan or self.busy:
            return
        now = time.time()
        if now < self._cooldown:
            return
        if now - self._last_auto < max(0.8, float(self.cfg.auto_interval)):
            return
        self._last_auto = now
        if not capture.find_game_window():
            return

        self.busy = True
        try:
            cards, cost, err = self._detect()
        finally:
            self.busy = False
        # 两张也弹：只认出两张时什么都不弹，人会以为功能坏了。
        # 一张都不认才是真的没看到卡（或者不在选卡界面）。
        if err or not cards:
            self._empty_scans += 1
            self._partial = 0
            # 连扫两次都看不到卡 = 已经选完了。三块贴卡提示立刻收掉：
            # 它们贴在屏幕中上部，卡没了还挂着会一直挡着看地图；
            # 大浮窗留在角落，玩家可能还要看出装，不动它。
            if self._empty_scans >= 2 and self.tags and self._last_tags:
                self._last_tags = []
                self.tags.hide()
                log("卡已选完，贴卡提示收起")
            return
        self._empty_scans = 0
        if len(cards) < 2:
            # 只认出一张时连卡组中心都定不准，不显示；也不重试，等下一轮整屏扫
            self._partial = 0
            return

        key = frozenset(c.aug.api for c in cards)
        if key == self._last_keys and now - self._last_shown < 120:
            return

        if len(cards) < 3 and self._partial < 3:
            # 卡牌有入场/重随动画，中途那一帧经常只读到两个卡名，第三张还是个空框
            # （4K 实测现场图就是这样：卡框在、标题和描述都还没渲染）。
            # 这一轮先别弹"缺一张"的结果，0.5 秒后重扫，通常就齐了。
            # 连试 4 次还不齐才认命，按已认出的张数显示。
            self._partial += 1
            self._cooldown = now + 0.5
            self._last_auto = 0.0      # 绕开 auto_interval 的 2 秒节拍，半秒后就重来
            return

        self._partial = 0
        self._last_keys = key
        self._last_shown = now
        # 卡面会停留好几秒，弹过之后歇一下，别对着同一屏反复 OCR 白烧 CPU。
        # 原来是 6 秒——玩家重随完一组卡要干等 6 秒才看到新提示，这就是"识别慢"。
        # 同一组本来就靠 key 去重，不会重复弹，所以这里只留一轮 OCR 的余量。
        self._cooldown = now + 2.0
        log(f"自动认出 {len(cards)} 张：{'、'.join(c.aug.name for c in cards)}（{cost:.0f}ms）")
        self.emit(self._lines(cards, cost, remember=True))

    # ---------- 输出 ----------
    def emit(self, lines: list[dict], keep: float | None = None, with_tags: bool = True) -> None:
        for ln in lines:
            log(ln["text"])
        if self.overlay is None:
            return
        payload = paint(lines)
        self._last_payload = payload
        seconds = keep if keep is not None else float(self.cfg.show_seconds)
        self.overlay.show(payload, seconds)
        # 三块贴卡提示跟着主浮窗一起出现、一起收起，时长为同一个值。
        # 但状态提示（with_tags=False）不能带它们：那句话只活 4~8 秒，
        # 顺手把三块的倒计时也压短，卡还在屏幕上它们就先消失了。
        if self.tags and with_tags:
            if self._last_tags and self.cfg.tags_on:
                self.tags.show(self._last_tags, seconds)
            else:
                self.tags.hide()

    def say(self, text: str, tone: str = "sub", keep: float = 6.0) -> None:
        self.emit([{"text": text, "tone": tone, "size": 13}], keep=keep, with_tags=False)

    # ---------- 字号 ----------
    def bump_scale(self, delta: float) -> None:
        """游戏里字太小/太大时的即时调节：改倍数 → 存盘 → 原地重画。

        为什么要存盘：调好的值下次启动还得是它。写 0 表示回到自动。
        """
        if self.overlay is None:
            return
        cur = float(getattr(self.overlay, "scale", 1.0))
        new = round(max(0.8, min(3.0, cur + delta)), 2)
        if abs(new - cur) < 0.005:
            return
        self.cfg.font_scale = new
        got = self.overlay.set_scale(new)
        if self.tags:
            # 三块贴卡提示必须跟着一起换字号，否则字变大了它们还是老尺寸，
            # 盒宽不变会把字挤成三行
            self.tags.set_scale(new)
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"字号没存上：{exc}")
        log(f"浮窗字号 {got:.2f}×")
        # 把刚才那块内容按新字号重画一遍，让人立刻看到差别。
        # 三块贴卡提示不用在这里重放：它们记着"底边贴着卡顶"的锚点，
        # 收到 WM_RESCALE 后会自己按新高度重新落位（重放反而会把倒计时压到 6 秒）。
        if self._last_payload:
            self.overlay.show(self._last_payload, 6)
        else:
            self.say(f"字号 {got:.2f}×", "hot", 4)

    # ---------- 标定 ----------
    def calibrate(self) -> None:
        """把当前画面和"程序以为的卡名框"存成图，用来判断定位准不准。"""
        got = self._grab_client()
        if got is None:
            self.say("没找到对局窗口，标定需要先进对局", "warn", 8)
            return
        frame, w, h = got
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        try:
            capture.save_bgra_png(str(DEBUG_DIR / "calib_full.png"), frame, w, h)
            rects = name_rects(w, h, self.layout)
            marked = frame
            for r in rects:
                marked = capture.draw_rect(marked, w, r.x, r.y, r.w, r.h)
            capture.save_bgra_png(str(DEBUG_DIR / "calib_boxes.png"), marked, w, h)
            for i, r in enumerate(rects, 1):
                sub = capture.crop(frame, w, r.x, r.y, r.w, r.h)
                capture.save_bgra_png(str(DEBUG_DIR / f"card_{i}.png"), sub, r.w, r.h)
        except Exception as exc:  # noqa: BLE001
            self.say(f"存图失败：{exc}", "warn", 8)
            return

        # 顺手报一下这次自动定位认出了什么，比看图更直观
        try:
            cards = detect.find_cards(ocr.recognize_frame(frame, w, h), self.catalog, w, h)
            names = "、".join(c.aug.name for c in cards) or "无"
        except Exception:  # noqa: BLE001
            names = "（OCR 失败）"
        log(f"标定截图已存，自动定位到：{names}")
        self.say(f"截图已存 data/debug（自动定位：{names}）", "sub", 8)

    # ---------- 常驻控制条 ----------
    def _panel_action(self, action: str) -> None:
        """控制条在自己的线程里跑消息循环，动作统一丢回主循环处理。

        直接在这里调 scan() 会跨线程动浮窗和 OCR，出问题很难查；
        排队进 events 就跟热键走同一条路径了。
        """
        self.events.put(("panel", action))

    def _save_panel_pos(self, x: int, y: int) -> None:
        self.cfg.panel_x, self.cfg.panel_y = int(x), int(y)
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"控制条位置没存上：{exc}")

    def _save_overlay_pos(self, x: int, y: int) -> None:
        self.cfg.overlay_x, self.cfg.overlay_y = int(x), int(y)
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"浮窗位置没存上：{exc}")
        log(f"浮窗已移动到 {x},{y}（已记住）")

    # ---------- 设置 ----------
    def _drain_events(self) -> None:
        """设置窗是阻塞的，期间按的键全堆在队列里，不清掉关窗后会连续触发一串动作。"""
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "log":
                log(payload)

    def open_settings(self) -> None:
        if self.overlay:
            self.overlay.hide()
        if self.panel:
            self.panel.hide()          # 控制条是置顶的，盖在设置窗上会挡住按钮
        from .settings_win import SettingsWindow

        try:
            new = SettingsWindow(self.cfg).show_blocking()
        except Exception as exc:  # noqa: BLE001
            log(f"设置窗打不开：{exc}")
            alert(f"设置窗打不开：{exc}")
            if self.panel:
                self.panel.show()
            return
        if self.panel:
            self.panel.show()
        self._drain_events()
        if new is None:
            self.show_ready("设置未修改")
            return
        self.cfg = new
        try:
            config_mod.save(new)
            log(f"配置已保存：{new.bindings}")
        except Exception as exc:  # noqa: BLE001
            log(f"配置保存失败：{exc}")
        if self.hotkeys:
            self.hotkeys.reload(new)
        self.show_ready("设置已保存")

    def toggle_auto(self) -> None:
        self.cfg.auto_scan = not bool(self.cfg.auto_scan)
        if self.panel:
            self.panel.set_auto(self.cfg.auto_scan)
        try:
            config_mod.save(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"自动识别开关没存上：{exc}")
        if self.cfg.auto_scan:
            self._last_keys = None       # 重新打开时允许同一组再弹一次
            self.say("自动识别：开（卡刷出来自己弹）", "hot", 6)
        else:
            self.say("自动识别：关（只在你点【识别】时扫）", "sub", 6)
        log(f"自动识别 = {self.cfg.auto_scan}")

    def show_ready(self, extra: str = "") -> None:
        if self.overlay is None:
            return
        b = self.cfg.bindings
        auto = "自动识别：开（卡一刷出来就弹）" if self.cfg.auto_scan else "自动识别：关（点【识别】才扫）"
        lines = [
            {"text": "海克斯大乱斗助手 · 已就绪", "tone": "title", "size": 16},
            {
                "text": f"{b['scan']} 识别　{b['hide']} 收起　{b['setup']} 设置　{b['calibrate']} 标定",
                "tone": "sub",
                "size": 13,
            },
            {"text": auto, "tone": "hot", "size": 12},
            {"text": "热键没反应就点顶部横条；这块结果浮窗可以直接拖动，位置会记住", "tone": "faint", "size": 12},
        ]
        if netcfg.endpoint(self.cfg):
            # 上传是默认开的，第一次启动就得让人看见，不能等他自己去翻文档
            lines.append(
                {
                    "text": "联网：自动更新数据 + 匿名上传对局（只有英雄/强化/胜负，不含昵称）",
                    "tone": "faint",
                    "size": 11,
                }
            )
        if extra:
            lines.append({"text": extra, "tone": "hot", "size": 12})
        self.emit(lines, keep=7)

    # ---------- 局末评价 ----------
    def _handle_gameover(self, full) -> None:
        """离开对局时先筛一遍：只扫了一两张卡、或者明显是秒退，就不值得记。"""
        if not self.cfg.postgame_on or self._pg_busy:
            return
        duration = int(getattr(full, "game_time", 0) or 0) if full else 0
        if duration and duration < 240:
            log(f"局末：只打了 {duration} 秒（秒退或重连），不记录")
            return
        if not self._rounds and not duration:
            # 既没扫到过卡、也没抓到对局时长，说明这局什么都没读到，写出来也是空的
            log("局末：这局没扫到强化卡，也没拿到对局时长，跳过战报")
            return
        self._pg_busy = True
        champ_key = full.me.champion_key if (full and full.me) else ""
        me_name = next((p.name for p in (full.players if full else []) if p.is_me), "")
        # 结算数据要等客户端切到结算界面，会阻塞几秒到几十秒，不能卡主循环
        threading.Thread(
            target=self._collect_postgame,
            args=(full, list(self._rounds), champ_key, me_name),
            daemon=True,
        ).start()

    def _collect_postgame(self, full, rounds, champ_key, me_name) -> None:
        """后台采集 + 评价。任何一步炸了都必须把事件发回去，否则 _pg_busy 永远卡住。"""
        try:
            lines = self._build_report(full, rounds, champ_key, me_name)
        except Exception as exc:  # noqa: BLE001
            log(f"局末评价失败：{exc}")
            lines = []
        self.events.put(("postgame", lines))

    def _wait_history(self, champ_key: str, wait: float = 55.0):
        """等这一局进战绩库。拿到就直接返回，拿不到返回 None 让调用方降级。

        怎么确认"是这一局"：战绩里的 game_id 必须还没记过，并且英雄对得上。
        对局刚结束时战绩可能还没写进去，所以要轮询；一旦入库，10 个人的
        强化、装备、胜负、队伍全都是官方数据。
        """
        before = history.seen_ids()
        deadline = time.time() + wait
        tries = 0
        while time.time() < deadline:
            tries += 1
            try:
                recs, why = history.pull(self.catalog, limit=3)
            except Exception as exc:  # noqa: BLE001
                log(f"读战绩失败：{exc}")
                return None
            for rec in recs:            # pull 返回新的在前
                if rec.game_id and rec.game_id in before:
                    continue
                if champ_key and rec.my_champion.lower() != champ_key.lower():
                    continue
                log(f"战绩命中：{rec.game_id} {rec.my_champion_cn}，{len(rec.players)} 人")
                return rec
            if not recs and why:
                log(f"战绩：{why}")
                if "连不上" in why:
                    return None
            time.sleep(8)
        log(f"等了 {wait:.0f} 秒战绩还没入库（试了 {tries} 次）")
        return None

    def _wait_eog(self, me_name: str, champ_key: str, wait: float = 35.0):
        """退路：老的结算块。字段名各版本不一样，所以只当备份用。"""
        reason = ""
        deadline = time.time() + wait
        while time.time() < deadline:
            raw, why = lcu.fetch_postgame()
            if raw:
                try:
                    cand = postgame.parse_lcu(
                        raw, self.catalog, my_name=me_name, my_champion=champ_key
                    )
                except Exception as exc:  # noqa: BLE001
                    reason = f"结算数据解析失败：{exc}"
                else:
                    if cand.me is not None or len(cand.players) >= 2:
                        return cand, raw, ""
                    reason = cand.note or "结算里没认出自己"
            else:
                reason = why
            time.sleep(5)
        return None, None, reason

    def sync_history(self, quiet: bool = True) -> tuple[int, int, str]:
        """把最近的对局补进本地。启动时跑一次，也能手动触发。"""
        added, total, msg = history.sync(self.catalog, limit=20)
        log(f"补历史：{msg}")
        if added and not quiet:
            self.say(f"补进 {added} 局战绩", "great", 6)
        return added, total, msg

    def _startup_sync(self) -> None:
        time.sleep(6)
        if not self.cfg.postgame_on:
            return
        try:
            self.sync_history(quiet=True)
        except Exception as exc:  # noqa: BLE001
            log(f"补历史失败：{exc}")

    # ---------- 联网：数据更新 / 匿名上传 ----------
    def _net_boot(self) -> None:
        """晚 8 秒再联网：先让 OCR、浮窗、热键站稳，别抢启动那点时间。"""
        time.sleep(8)
        self._pull_data()
        self._push_matches()

    def _pull_data(self) -> None:
        if not self.cfg.auto_update:
            return
        try:
            res = updater.run(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"数据更新失败：{exc}")
            return
        if res.get("updated"):
            self._data_stale = True
            log(
                f"数据已更新（{res.get('patch') or '?'}）：{'、'.join(res['updated'])}"
                "，空场后自动生效"
            )
        elif res.get("note") and res["note"] not in ("已是最新", "刚检查过"):
            log(f"数据更新：{res['note']}")
        if res.get("community"):
            log(f"社区统计：{res['community']} 条样本")

    def _push_matches(self) -> None:
        if not self.cfg.upload_on:
            return
        try:
            sent, note = telemetry.flush(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"上传失败：{exc}")
            return
        if sent:
            log(f"已上传 {sent} 局匿名战绩（{note}）")

    def _tick_net(self) -> None:
        now = time.time()
        if self.cfg.upload_on and now - self._last_push > 1800:
            self._last_push = now
            threading.Thread(target=self._push_matches, daemon=True).start()
        # 换数据只在"不在对局、没在识别"时做：同一轮里换表会让分数突然跳变
        if self._data_stale and not self.busy and self.state is None and not self._pg_busy:
            self._reload_data()

    def _reload_data(self) -> None:
        self._data_stale = False
        try:
            old = len(self.catalog.augments)
            self.catalog = Catalog()
            self.builds = build_data.BuildIndex()
            log(
                f"数据已重载：{old} → {len(self.catalog.augments)} 条强化，"
                f"出装 {len(self.builds)} 个英雄"
            )
        except Exception as exc:  # noqa: BLE001
            log(f"数据重载失败，继续用旧的：{exc}")

    def _build_report(self, full, rounds, champ_key, me_name) -> list[dict]:
        rec = None
        raw = None
        reason = ""
        # 第一优先：客户端的历史战绩。10 个人的强化都是官方数据，
        # 不用等结算界面、也不用从截图上猜，唯一代价是它要等战绩入库。
        rec = self._wait_history(champ_key, wait=55.0)
        if rec is not None:
            rec.rounds = rounds
            rec.note = (rec.note + "；" if rec.note else "") + "取自客户端战绩"
        else:
            rec, raw, reason = self._wait_eog(me_name, champ_key, wait=35.0)

        if rec is None:
            # 降级：用局内最后一帧。装备和阵容是全的，只是没有强化。
            rec = postgame.from_live(full, rounds, self.catalog)
            tail = f"（{reason}）" if reason else ""
            rec.note = (rec.note + "；" if rec.note else "") + f"用局内快照兜底{tail}"
        else:
            rec.rounds = rounds

        try:
            postgame.save(rec, raw=raw if isinstance(raw, dict) else None)
        except Exception as exc:  # noqa: BLE001
            log(f"战绩没存上：{exc}")

        # 只有"读到了实际拿的强化"才累加样本——否则会把没拿的卡算成拿了
        if rec.me is not None and rec.me.augments and rec.win is not None:
            champ = self.catalog.champion_by_any(rec.my_champion)
            if champ is not None:
                try:
                    _, added = local.apply_game(champ.id, rec.me.augments, rec.win)
                    if added:
                        log(f"本机样本 +1：{champ.cn} {'胜' if rec.win else '负'}，{len(rec.me.augments)} 张强化")
                except Exception as exc:  # noqa: BLE001
                    log(f"本机样本没写上：{exc}")

        lines, summary = postgame.evaluate(rec, self.catalog)
        for ln in lines:
            log(f"[战报] {ln['text']}")
        # 浮窗只放得下"最胡的那个"，其余对手留在日志里，排查时不用重开一局
        for p in rec.players:
            if p.is_me:
                continue
            log(
                f"[战报] 对手 {p.champion_cn or p.champion_key} {p.kda}"
                f" 装备 {len(p.items)} 件/{(p.item_gold or 0)} 金"
                f" 强化 {len(p.augments)} 条"
            )
        log(f"局末评价摘要：{summary}")
        return lines

    def show_report(self) -> None:
        """控制条【战报】：重看上一局；没有就直说。"""
        lines = self._report
        if not lines:
            recent = postgame.load_recent(1)
            if not recent:
                self.say("还没有战绩：打完一局会自动记一份", "sub", 6)
                return
            lines, _ = postgame.evaluate(recent[0], self.catalog)
            self._report = lines
        self.emit(lines, keep=float(self.cfg.postgame_keep), with_tags=False)

    # ---------- 主循环 ----------
    def poll_game(self) -> None:
        prev_in, prev_key = None, ""
        while True:
            try:
                # 用 read_full 而不是 read_self_state：局末评价要十个人的装备，
                # 而对局一结束 2999 就关了，只能在局内一直留着最后一帧。
                full = game.read_full()
                self._last_full = full
                self.state = full.me
            except game.NotInGame:
                self.state = None
            except Exception as exc:  # noqa: BLE001
                if self.state is not None:
                    log(f"读对局数据出错：{exc}")
                self.state = None
            in_game = self.state is not None
            key = self.state.champion_key if self.state else ""
            if in_game != prev_in:
                log(("进入对局。" if in_game else "离开对局。") + self._state_line())
                if in_game:
                    # 新一局：清掉上一局的轮次，否则只扫了两轮时会把上局的
                    # 第 3、4 轮混进这局战报里
                    self._rounds = []
                    self._last_full = None
                if not in_game and prev_in:
                    # 离开对局 = 打完了（或中途退了）。真打没打完由后面的
                    # "有没有四轮记录 / 时长够不够"判断，这里只负责通知。
                    self.events.put(("gameover", self._last_full))
                prev_in = in_game
            if key and key != prev_key:
                champ = self._champion()
                if champ is None:
                    log(f"英雄名对不上表：{self.state.champion!r} / {self.state.raw_champion!r}")
                else:
                    log(f"识别到英雄：{champ.cn}（{champ.key}）等级 {self.state.level}")
                prev_key = key
            time.sleep(2.0)

    def scan_once(self) -> None:
        if self.busy:
            return
        self.busy = True
        if self.panel:
            self.panel.set_busy(True)
        try:
            self.emit(self.scan())
        except Exception as exc:  # noqa: BLE001
            log(f"扫描出错：{exc}")
            self.say(f"扫描出错：{exc}", "warn", 8)
        finally:
            self.busy = False
            if self.panel:
                self.panel.set_busy(False)

    # ---------- 演示 ----------
    def demo(self, key: str = "Aatrox", seconds: int = 600) -> int:
        capture.set_dpi_aware()
        champ = self.catalog.champion_by_any(key)
        if champ is None:
            log(f"找不到英雄 {key}")
            return 2
        stats = scoring.load_stats().get(str(champ.id)) or {}
        cand = [a for a in self.catalog.augments if a.api in stats]
        if len(cand) < 3:
            cand = self.catalog.augments
        offered = random.sample(cand, 3)
        recs = scoring.recommend(offered, champ, owned=[], catalog=self.catalog)

        self.overlay = Overlay().start()
        if not self.overlay.hwnd:
            log("浮窗创建失败")
            return 1
        lines: list[dict] = [{"text": f"{champ.cn} · 第 2 轮强化（演示）", "tone": "title", "size": 17}]
        lines.extend(scoring.format_panel_lines(recs))
        bl = self.builds.get(champ.key) or self.builds.get(champ.id)
        if bl:
            lines.extend(bl.panel_lines(self.builds.version))
        self.emit(lines, keep=seconds)
        log(f"浮窗已显示，{seconds} 秒后收起。Ctrl+C 退出。")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    # ---------- 运行 ----------
    def run(self, once: bool = False, use_ui: bool = True) -> int:
        capture.set_dpi_aware()
        ok, msg = ocr.available()
        log(msg)
        if not ok:
            alert(msg)
            return 1
        log(f"词表 {len(self.catalog.augments)} 条强化 / {len(self.catalog.champions)} 个英雄")
        log(f"出装库 {len(self.builds)} 个英雄（op.gg {self.builds.version or '未抓取'}）")
        if self.cfg.ai_ready:
            log(f"AI 解释：开（{self.cfg.ai_model} @ {self.cfg.ai_base_url}）")
        else:
            log("AI 解释：关（F8 里填接口地址 / 模型 / API Key 后自动启用）")
        if not self.builds.version:
            log("提示：data/builds.json 缺失，先跑 tools/fetch_builds.py")

        if once:
            t0 = time.perf_counter()
            self._refresh_state()          # --once 不跑轮询线程，这里补读一次
            log("对局接口：" + self._state_line())
            self.emit(self.scan())
            log(f"耗时 {(time.perf_counter() - t0) * 1000:.0f}ms")
            return 0

        threading.Thread(target=self.poll_game, daemon=True).start()
        # 启动后补一次历史战绩：客户端一开就能把过去十几局的强化/出装收进来，
        # 不用等每一局打完。延迟几秒，别和 OCR 初始化抢那点时间。
        threading.Thread(target=self._startup_sync, daemon=True).start()
        # 数据更新 + 匿名上传：同一个后台线程，晚 8 秒再开始（见 _net_boot）
        threading.Thread(target=self._net_boot, daemon=True).start()

        if not use_ui:
            log("控制台模式：回车识别一次，q 退出。")
            while True:
                try:
                    if input().strip().lower() == "q":
                        return 0
                except (EOFError, KeyboardInterrupt):
                    return 0
                self.scan_once()

        # 字号：配置里 0 = 自动（按屏幕高度推）。4K 上不放大就是"有字但看不清"，
        # 所以默认给一个跟分辨率匹配的倍数，玩家还能用控制条 A-/A+ 现场微调。
        scale = float(self.cfg.font_scale) or auto_scale()
        self.overlay = Overlay(scale=scale)
        try:
            sw, sh = ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
        except Exception:  # noqa: BLE001
            sw, sh = 0, 0
        log(f"浮窗字号 {self.overlay.scale:.2f}×（屏幕 {sw}×{sh}）")
        self.overlay.alpha = int(self.cfg.alpha)
        # 浮窗默认可拖（不穿透），位置记住；config 里 overlay_pin=true 才恢复穿透。
        self.overlay.pin = bool(self.cfg.overlay_pin)
        if self.cfg.overlay_x >= 0 and self.cfg.overlay_y >= 0:
            self.overlay.pos = (int(self.cfg.overlay_x), int(self.cfg.overlay_y))
        self.overlay.on_move = self._save_overlay_pos
        self.overlay.start()
        if not self.overlay.hwnd:
            log("浮窗创建失败，改用控制台模式")
            alert("浮窗创建失败，请改用命令行模式查看日志")
            return 1

        # 贴卡的三块小窗：和主浮窗同一套字号、同透明度，位置每次按卡算
        self.tags = CardTags(scale=self.overlay.scale, alpha=int(self.cfg.alpha))
        self.tags.start()
        log(
            "卡上提示：%s（三块贴在三张卡上方）"
            % ("开" if self.cfg.tags_on else "关")
        )

        self.hotkeys = Hotkeys(self.cfg, self.events).start()
        log("已启动，等待热键")

        # 常驻控制条：热键在游戏里不一定收得到（游戏进程权限更高时会被系统拦），
        # 所以必须有一条"看得见、点得到"的路。
        self.panel = ControlPanel(self.cfg, on_action=self._panel_action, on_move=self._save_panel_pos).start()
        if self.panel.hwnd:
            log("控制条已显示：屏幕顶部，可拖动，点【识别】就能用")
        else:
            log("控制条创建失败，只能靠热键")
        if not is_admin():
            log("当前以普通权限运行；若游戏是管理员启动的，热键可能被拦，用控制条点【识别】")

        self.show_ready()

        running = True
        while running:
            try:
                kind, payload = self.events.get(timeout=0.25)
            except queue.Empty:
                pass
            else:
                if kind in ("hotkey", "panel"):
                    if payload == "scan":
                        self.scan_once()
                    elif payload == "auto":
                        self.toggle_auto()
                    elif payload == "tags":
                        self.toggle_tags()
                    elif payload == "hide":
                        self.overlay.hide()
                        if self.tags:
                            self.tags.hide()
                    elif payload == "setup":
                        self.open_settings()
                    elif payload == "calibrate":
                        self.calibrate()
                    elif payload == "report":
                        self.show_report()
                    elif payload == "bigger":
                        self.bump_scale(0.15)
                    elif payload == "smaller":
                        self.bump_scale(-0.15)
                    elif payload == "quit":
                        running = False
                elif kind == "log":
                    log(payload)
                    self.say(payload, "warn", 10)
                elif kind == "ready":
                    log(f"热键已注册：{payload}")
                elif kind == "gameover":
                    self._handle_gameover(payload)
                elif kind == "postgame":
                    self._pg_busy = False
                    if payload:
                        self._report = payload
                        # 战报在结算界面停留得久一点：玩家这时候正好在看数据
                        self.emit(
                            payload,
                            keep=float(self.cfg.postgame_keep),
                            with_tags=False,
                        )
                elif kind == "ai":
                    self._handle_ai(*payload)
            # 自动识别走同一轮循环：主循环本来就每 0.25 秒醒一次，
            # 再开一个线程去抢 OCR 只会让两边打架，节流交给 auto_tick 自己判断。
            # 这里必须兜住异常：主线程一旦抛出去，进程直接没了——玩家看到的就是
            # "窗口闪一下就退"。捕捉到就记一行日志，下一轮接着跑。
            try:
                self.auto_tick()
            except Exception as exc:  # noqa: BLE001
                self._tick_errors = getattr(self, "_tick_errors", 0) + 1
                if self._tick_errors <= 3:
                    log(f"识别出错（第 {self._tick_errors} 次，已跳过）：{exc!r}")
            try:
                self._tick_net()
            except Exception as exc:  # noqa: BLE001
                log(f"联网任务出错（已跳过）：{exc!r}")

        log("收到退出请求，正在关闭")
        if self.hotkeys:
            self.hotkeys.stop()
        if self.panel:
            self.panel.close()
        if self.overlay:
            self.overlay.hide()
        return 0


def main() -> int:
    args = sys.argv[1:]
    _install_crash_log()
    cfg = config_mod.load()

    # 单实例检查放在最前面，而且必须在控制台也喊一声：
    # 从 run.bat 双击进来时，弹窗常被游戏盖住，控制台一关就什么都看不见，
    # 玩家只会觉得"闪退"。这里打完字再弹窗，窗口关了也有据可查。
    headless = any(a in args for a in ("--setup", "--history", "--net-check", "--demo", "--once"))
    if not headless and not claim_single_instance():
        msg = (
            "已经有一个实例在跑，这次启动直接退出。\n"
            "控制条就在屏幕上方，按 F8 能打开设置。\n"
            "想重开：点控制条最右的【退出】，或在任务管理器里结束 ARAMHelper.exe / python.exe。"
        )
        print(f"[!] {msg}")
        try:
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            pass
        log("已有实例在运行，忽略这次启动")
        # 有控制台就只用文字（run.bat 会在末尾 pause，看得见）；
        # 没有控制台（exe 双击）才弹窗，否则这个模态框会把脚本卡住。
        try:
            has_console = bool(ctypes.windll.kernel32.GetConsoleWindow())
        except Exception:  # noqa: BLE001
            has_console = True
        if not has_console:
            alert(msg)
        return 3

    try:
        catalog = Catalog()
    except FileNotFoundError as exc:
        log(str(exc))
        alert(f"{exc}\n\n数据文件没跟程序放在一起，确认 data 目录和 exe 在同一层。")
        return 2

    if "--setup" in args:
        from .settings_win import SettingsWindow

        new = SettingsWindow(cfg).show_blocking()
        if new is not None:
            config_mod.save(new)
            log(f"已保存：{new.bindings}")
        return 0

    if "--history" in args:
        # 命令行补一次历史战绩：给"只想把过去几十局收进来、不想开界面"的场景
        added, total, msg = history.sync(catalog, limit=20)
        log(msg)
        print(msg)
        return 0

    if "--net-check" in args:
        # 控制台默认是 GBK，中文会变成乱码，先切成 UTF-8
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        # 排查联网用的：不走界面、不抓屏，只打一次服务器就退出。
        # 朋友装完说"数据不更新"，让他跑这个，把输出发过来就行。
        res = updater.run(cfg, force=True)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        sent, note = telemetry.flush(cfg)
        print(f"上传：{sent} 局（{note}）")
        print(f"服务器：{netcfg.endpoint(cfg) or '（未配置 data/net.json）'}")
        return 0

    app = App(catalog, cfg)
    if "--demo" in args:
        key = next((a.split("=", 1)[1] for a in args if a.startswith("--champion=")), "Aatrox")
        return app.demo(key)
    if "--min-console" in args:
        # run.bat 传进来的：先把日志窗口收进任务栏，别盖住卡名
        set_console_minimized(True)
    try:
        return app.run(once="--once" in args, use_ui="--console" not in args)
    finally:
        if _CONSOLE_MIN:
            set_console_minimized(False)


if __name__ == "__main__":
    raise SystemExit(main())
