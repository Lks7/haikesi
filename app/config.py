"""用户配置：热键、显示时长。

为什么单独一层：热键原来硬编码成 F6/F7，玩家换不了；而 F6 和很多游戏内键冲突
（比如绑定到语音/观战）。这里把"按键名"和"Windows 虚拟键码"的换算集中起来，
设置窗和主程序都用同一套，不会出现"设置里显示 F8、实际注册的是别的键"。

配置文件放在 exe 同级的 data/config.json，纯文本，坏了也能手改。
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

# ---------------- 路径 ----------------

def app_root() -> Path:
    """打包成 exe 后，data/ 要跟着 exe 走，不能指向临时解包目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


ROOT = app_root()
DATA = ROOT / "data"
CONFIG_FILE = DATA / "config.json"


# ---------------- 虚拟键码 ----------------

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MOD_NAMES = [("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT), ("Shift", MOD_SHIFT), ("Win", MOD_WIN)]

_NAMED = {
    "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
    "PageUp": 0x21, "PageDown": 0x22, "Tab": 0x09, "Space": 0x20,
    "Backspace": 0x08, "Enter": 0x0D, "Esc": 0x1B, "Esc ": 0x1B,
    "Pause": 0x13, "ScrollLock": 0x91, "CapsLock": 0x14,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "Numpad0": 0x60, "Numpad1": 0x61, "Numpad2": 0x62, "Numpad3": 0x63,
    "Numpad4": 0x64, "Numpad5": 0x65, "Numpad6": 0x66, "Numpad7": 0x67,
    "Numpad8": 0x68, "Numpad9": 0x69, "NumpadAdd": 0x6B, "NumpadSub": 0x6D,
    "NumpadMul": 0x6A, "NumpadDiv": 0x6F, "NumpadDot": 0x6E,
}
for _i in range(1, 25):
    _NAMED[f"F{_i}"] = 0x6F + _i


def vk_of(name: str) -> int | None:
    """单个按键名 -> 虚拟键码。认不出返回 None。"""
    n = name.strip()
    if len(n) == 1 and (n.isalpha() or n.isdigit()):
        return ord(n.upper())
    if n in _NAMED:
        return _NAMED[n]
    if n[:1].upper() == "F" and n[1:].isdigit():
        num = int(n[1:])
        if 1 <= num <= 24:
            return 0x6F + num
    return None


def name_of(vk: int) -> str:
    """虚拟键码 -> 可读按键名（用于把捕获到的键显示出来）。"""
    for name, code in _NAMED.items():
        if code == vk and name != "Esc ":
            return name
    if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        return chr(vk)
    return f"VK{vk:02X}"


def parse(spec: str) -> tuple[int, int]:
    """"Ctrl+Alt+F6" -> (修饰符, 虚拟键码)。格式不对抛 ValueError。"""
    parts = [p.strip() for p in str(spec or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("按键为空")
    mods = 0
    for p in parts[:-1]:
        hit = next((m for n, m in _MOD_NAMES if n.lower() == p.lower()), None)
        if hit is None:
            raise ValueError(f"不认识的修饰键：{p}")
        mods |= hit
    vk = vk_of(parts[-1])
    if vk is None:
        raise ValueError(f"不认识的按键：{parts[-1]}")
    return mods, vk


def combo_of(spec: str) -> int:
    """给 RegisterHotKey 用：修饰符 | MOD_NOREPEAT。"""
    mods, _ = parse(spec)
    return mods | MOD_NOREPEAT


def normalize(mods: int, vk: int) -> str:
    """捕获到的键拼成 "Ctrl+F6" 这种规范写法。"""
    names = [n for n, m in _MOD_NAMES if mods & m]
    # 固定按 Ctrl/Alt/Shift/Win 的顺序，避免同一次按键两种显示
    order = {"Ctrl": 0, "Alt": 1, "Shift": 2, "Win": 3}
    names.sort(key=lambda n: order[n])
    names.append(name_of(vk))
    return "+".join(names)


# ---------------- 配置 ----------------

@dataclass
class Config:
    hotkey_scan: str = "F6"        # 识别三张卡
    hotkey_hide: str = "F7"        # 收起浮窗
    hotkey_setup: str = "F8"       # 打开设置
    hotkey_calibrate: str = "F9"   # 存一张标定用的截图
    show_seconds: float = 25.0     # 浮窗自动收起
    alpha: int = 255               # 浮窗不透明度 60~255；255 = 实心，调低会透出游戏画面
    frames: int = 3                # 连拍帧数（投票用）
    panel_x: int = -1              # 常驻控制条位置；-1 = 顶部居中
    panel_y: int = -1
    overlay_x: int = -1            # 识别结果浮窗位置；-1 = 顶部居中，拖动后自动记住
    overlay_y: int = -1
    overlay_pin: bool = False      # True = 浮窗鼠标穿透（能拖会把点击吃掉，只在不需要拖时开）
    auto_scan: bool = True         # 自动识别：卡一刷出来就自己弹，不用按/点
    auto_interval: float = 1.0     # 自动识别的间隔（秒）。一轮扫描现在是 40~60ms，
                                   # 2 秒一轮会让"卡刷出来"这件事最多迟 2 秒才被看见
    font_scale: float = 0.0        # 浮窗字号倍数；0 = 按屏幕高度自动（1080p→1.0，4K→2.0）
    tags_on: bool = True           # 把推荐拆成三块贴在三张卡上方
    # ---- 局末评价 ----
    postgame_on: bool = True       # 打完一局自动生成战报（读结算数据 + 累加本机样本）
    postgame_keep: float = 90.0    # 战报浮窗停留秒数（结算界面通常看得完）
    # ---- 联网（可选；地址和 token 默认从 data/net.json 读，见 netcfg.py）----
    auto_update: bool = True       # 启动后检查一次数据更新（6 小时最多查一次）
    upload_on: bool = True         # 匿名上传对局：只有英雄/强化/胜负，不含昵称
    data_url: str = ""             # 服务器地址，空 = 用 data/net.json 里的
    upload_token: str = ""         # 共享口令，空 = 用 data/net.json 里的
    # ---- AI 解释（可选；api_key 为空就整块不启用）----
    ai_base_url: str = "https://api.deepseek.com/v1"
    ai_model: str = "deepseek-chat"
    ai_api_key: str = ""
    ai_timeout: float = 15.0

    @property
    def ai_ready(self) -> bool:
        return bool(self.ai_api_key.strip() and self.ai_base_url.strip() and self.ai_model.strip())

    @property
    def bindings(self) -> dict[str, str]:
        """动作名 -> 按键。动作名同时是热键 ID 的前缀，见 hotkeys.py。"""
        return {
            "scan": self.hotkey_scan,
            "hide": self.hotkey_hide,
            "setup": self.hotkey_setup,
            "calibrate": self.hotkey_calibrate,
        }

    def validate(self) -> list[str]:
        """返回问题清单，空列表表示可用。"""
        problems: list[str] = []
        seen: dict[int, str] = {}
        for action, spec in self.bindings.items():
            try:
                mods, vk = parse(spec)
            except ValueError as exc:
                problems.append(f"{action}：{exc}")
                continue
            key = mods * 1000 + vk
            if key in seen:
                problems.append(f"{action} 与 {seen[key]} 冲突（都是 {spec}）")
            seen[key] = action
        if not 5 <= float(self.show_seconds) <= 600:
            problems.append("显示时长要在 5~600 秒之间")
        if not 60 <= int(self.alpha) <= 255:
            problems.append("不透明度要在 60~255 之间")
        if not 1 <= int(self.frames) <= 5:
            problems.append("连拍帧数要在 1~5 之间")
        if not 0.8 <= float(self.auto_interval) <= 10:
            problems.append("自动识别间隔要在 0.8~10 秒之间")
        if not 0.0 <= float(self.font_scale) <= 3.2:
            problems.append("字号倍数要在 0~3.2 之间（0 = 自动）")
        if not 10 <= float(self.postgame_keep) <= 600:
            problems.append("战报停留时间要在 10~600 秒之间")
        return problems


def load(path: Path | None = None) -> Config:
    p = path or CONFIG_FILE
    cfg = Config()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return cfg
        for k, v in raw.items():
            if hasattr(cfg, k) and v is not None:
                try:
                    setattr(cfg, k, type(getattr(cfg, k))(v))
                except Exception:  # noqa: BLE001
                    pass
        # 旧版默认 alpha=240，会让浮窗透出 6% 的游戏画面（在黑底上能看见桌面图标
        # 轮廓，很像窗口漏了）。240 是没人会主动设的值，直接当成新默认 255。
        if int(raw.get("alpha") or 0) == 240:
            cfg.alpha = 255
        # 同理：老版本默认每 2 秒扫一次，那时候一轮要 430ms，所以必须拉长。
        # 现在一轮只要 40~60ms，2 秒的轮询反而成了"识别慢"的主因。
        # 2.0 是旧默认、没人会特意填这个数，直接跟到新默认 1.0。
        if abs(float(raw.get("auto_interval") or 0.0) - 2.0) < 1e-6:
            cfg.auto_interval = 1.0
    return cfg


def save(cfg: Config, path: Path | None = None) -> Path:
    p = path or CONFIG_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(asdict(cfg), ensure_ascii=False, indent=2), encoding="utf-8")
    return p
