"""本地客户端接口（LCU）：对局结束后取整局的真实数据。

为什么非要有这一层：2999（游戏内接口）只有"现在"的阵容和装备，没有强化符文，
而且对局一结束它立刻关掉。谁拿了哪些海克斯、最后出了什么装、谁赢了——
这些只在客户端的结算数据里。没有它，"对面谁胡了"就只能靠猜。

认证方式：客户端把自己监听的端口和一枚临时令牌写在安装目录的 lockfile 里，
格式 `LeagueClient:pid:port:password:protocol`。请求时带
`Authorization: Basic base64("riot:" + password)`。证书是自签的，必须跳过校验。

这个模块的所有失败都必须是"静默的"——LCU 没开、路径不对、字段变了，
都不能影响主功能（识别卡牌）。调用方拿到 None 就退回降级路径。
"""

from __future__ import annotations

import base64
import json
import os
import re
import ssl
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

try:  # 打包后没有控制台，起子进程不能闪黑框
    _NO_WINDOW = 0x08000000
except Exception:  # noqa: BLE001
    _NO_WINDOW = 0

_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE

_PORT_RE = re.compile(r"--app-port=(\d+)")
_TOKEN_RE = re.compile(r"--remoting-auth-token=([\w\-]+)")


class LcuDown(RuntimeError):
    """客户端没开、lockfile 过期、请求被拒 —— 都是正常情况。"""


@dataclass
class Creds:
    port: int
    token: str
    protocol: str = "https"

    @property
    def base(self) -> str:
        return f"{self.protocol}://127.0.0.1:{self.port}"


def _from_lockfile(path: Path) -> Creds | None:
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None
    parts = raw.split(":")
    if len(parts) < 5:
        return None
    try:
        port = int(parts[2])
    except ValueError:
        return None
    token = parts[3]
    if not token or not port:
        return None
    return Creds(port=port, token=token, protocol=parts[4] or "https")


def _common_paths(extra_dir: str = "") -> list[Path]:
    """常见安装位置。按"先本盘后其他盘"排，命中即返回，不走完整个列表。"""
    out: list[Path] = []
    if extra_dir:
        out.append(Path(extra_dir) / "lockfile")
    env = os.environ.get("LCU_LOCKFILE")
    if env:
        out.append(Path(env))
    rels = [
        Path("Riot Games/League of Legends/lockfile"),
        Path("Program Files/Riot Games/League of Legends/lockfile"),
        Path("WeGameApps/英雄联盟/lockfile"),
        Path("WeGameApps/League of Legends/lockfile"),
        Path("Games/League of Legends/lockfile"),
        Path("英雄联盟/lockfile"),
        Path("League of Legends/lockfile"),
    ]
    for letter in "CDEFGH":
        root = Path(f"{letter}:/")
        for rel in rels:
            out.append(root / rel)
    return out


def _from_process() -> Creds | None:
    """最后手段：从 LeagueClientUx 的命令行里抠端口和令牌。

    只在这种情况下才启动 PowerShell（约 0.5 秒），而且是局末一次，不在热路径上。
    """
    cmd = (
        "(Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\")"
        ".CommandLine"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=_NO_WINDOW,
        )
    except Exception:  # noqa: BLE001
        return None
    line = (proc.stdout or "").strip()
    port = _PORT_RE.search(line)
    token = _TOKEN_RE.search(line)
    if not port or not token:
        return None
    return Creds(port=int(port.group(1)), token=token.group(1))


def find(extra_dir: str = "") -> Creds | None:
    for path in _common_paths(extra_dir):
        creds = _from_lockfile(path)
        if creds is not None:
            return creds
    return _from_process()


def request(creds: Creds, path: str, timeout: float = 3.0):
    """GET 一个 LCU 端点。404 / 连接失败都抛 LcuDown，调用方统一降级。"""
    url = f"{creds.base}{path}"
    auth = base64.b64encode(f"riot:{creds.token}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as resp:
            body = resp.read()
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError) as exc:
        raise LcuDown(str(exc)) from exc
    if not body:
        return None
    try:
        return json.loads(body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise LcuDown(f"返回的不是 JSON：{exc}") from exc


# 结算数据的候选端点。不同版本/模式里字段名换过好几次，所以按顺序试，
# 哪个能返回非空就用哪个——多问几个比死守一个稳。
EOG_ENDPOINTS = (
    "/lol-end-of-game/v1/eog-stats-block",
    "/lol-end-of-game/v2/eog-stats-block",
    "/lol-gameflow/v1/session",
)


def fetch_postgame(creds: Creds | None = None, extra_dir: str = "") -> tuple[dict | None, str]:
    """拿一局结算数据，返回 (原始 JSON, 命中的端点)。拿不到就是 (None, 原因)。"""
    creds = creds or find(extra_dir)
    if creds is None:
        return None, "没找到客户端 lockfile"
    errors: list[str] = []
    for path in EOG_ENDPOINTS:
        try:
            data = request(creds, path)
        except LcuDown as exc:
            errors.append(f"{path}: {exc}")
            continue
        if isinstance(data, (dict, list)) and data:
            return data, path
        errors.append(f"{path}: 空")
    return None, "；".join(errors) or "客户端没有可用的结算数据"
