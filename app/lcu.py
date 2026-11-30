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
import time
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


# 客户端根目录（lockfile 和日志都在这下面找）
_INSTALL_RELS = (
    "Riot Games/League of Legends",
    "Program Files/Riot Games/League of Legends",
    "WeGameApps/英雄联盟",
    "WeGameApps/League of Legends",
    "Games/League of Legends",
    "英雄联盟",
    "League of Legends",
)

# lockfile 的两层位置：直营版在根目录，国服/新版在 LeagueClient 子目录。
# 国服实测根目录和 LeagueClient/ 下都是 0 字节的占位文件，真正可用的是
# Riot Client Data 那份（但那是 Riot Client 的端口，不是 LOL 的），
# 所以国服必须靠 _from_ux_log 兜底。
_LOCK_RELS = ("lockfile", "LeagueClient/lockfile",
              "Riot Client Data/User Data/Config/lockfile")


def _roots(extra_dir: str = "") -> list[Path]:
    out: list[Path] = []
    if extra_dir:
        out.append(Path(extra_dir))
    for letter in "CDEFGH":
        root = Path(f"{letter}:/")
        for rel in _INSTALL_RELS:
            out.append(root / rel)
    return out


def _common_paths(extra_dir: str = "") -> list[Path]:
    """常见安装位置。命中即返回，不走完整个列表。"""
    out: list[Path] = []
    env = os.environ.get("LCU_LOCKFILE")
    if env:
        out.append(Path(env))
    for root in _roots(extra_dir):
        for rel in _LOCK_RELS:
            out.append(root / rel)
    return out


def _pid_alive(pid: int) -> bool:
    """日志文件名里带 pid —— 用它排除上次残留的旧令牌。"""
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, timeout=3, creationflags=_NO_WINDOW,
        )
    except Exception:  # noqa: BLE001
        return True  # 查不了就当活的，后面请求失败会自然降级
    return str(pid) in (proc.stdout or "")


def _from_ux_log(extra_dir: str = "") -> Creds | None:
    """从 LeagueClientUx 日志的启动命令行里抠端口和令牌。

    为什么需要这一步：国服客户端不写（或只写空）lockfile，但它在
    `LeagueClient/` 下留了 `<时间>_<pid>_<pid>_LeagueClientUx.log`，
    第一行就是完整命令行，含 `--app-port` 和 `--remoting-auth-token`。
    日志按 pid 校验，避免拿上一进程的令牌去连新的客户端。
    """
    for root in _roots(extra_dir):
        client_dir = root / "LeagueClient"
        if not client_dir.is_dir():
            continue
        try:
            logs = sorted(client_dir.glob("*LeagueClientUx.log"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for log in logs[:3]:
            m_pid = re.match(r"^\S+?_(\d+)_", log.name)
            if m_pid and not _pid_alive(int(m_pid.group(1))):
                continue
            try:
                # 命令行在第一行，读开头就够，不用把几 MB 日志都读进来
                with log.open("r", encoding="utf-8", errors="ignore") as fh:
                    head = fh.read(8192)
            except OSError:
                continue
            port = _PORT_RE.search(head)
            token = _TOKEN_RE.search(head)
            if port and token:
                return Creds(port=int(port.group(1)), token=token.group(1))
    return None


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
    return _from_ux_log(extra_dir) or _from_process()


def candidates(extra_dir: str = "") -> list[Creds]:
    """所有可能可用的凭据，按可靠性排序（去重）。"""
    out: list[Creds] = []
    seen: set[int] = set()
    for path in _common_paths(extra_dir):
        creds = _from_lockfile(path)
        if creds and creds.port not in seen:
            seen.add(creds.port)
            out.append(creds)
    for creds in (_from_ux_log(extra_dir), _from_process()):
        if creds and creds.port not in seen:
            seen.add(creds.port)
            out.append(creds)
    return out


_ME_CACHE: tuple[float, Creds, dict] | None = None
_ME_TTL = 60.0


def connect(extra_dir: str = "", force: bool = False) -> tuple[Creds, dict] | None:
    """找一个真正能应答 LOL 接口的凭据，顺便拿到当前召唤师。

    候选里可能混着 Riot Client 的端口（它对 /lol-summoner 返回 404），
    所以必须打一次真实请求才算数。结果缓存 60 秒，别在热路径上反复试探。
    """
    global _ME_CACHE
    now = time.time()
    if not force and _ME_CACHE and now - _ME_CACHE[0] < _ME_TTL:
        return _ME_CACHE[1], _ME_CACHE[2]
    for creds in candidates(extra_dir):
        try:
            me = request(creds, "/lol-summoner/v1/current-summoner", timeout=3.0)
        except LcuDown:
            continue
        if isinstance(me, dict) and me.get("puuid"):
            _ME_CACHE = (now, creds, me)
            return creds, me
    return None


def my_puuid(extra_dir: str = "") -> str:
    got = connect(extra_dir)
    return str((got[1] if got else {}).get("puuid") or "")


def list_games(puuid: str, beg: int = 0, end: int = 20,
               creds: Creds | None = None, extra_dir: str = "") -> list[dict]:
    """最近对局列表（含 gameId / queueId / 时长），新的在前。

    注意 `begIndex` / `endIndex` 在国服实测**不生效**：传 5、20、100 都返回同样的条数，
    数量由客户端本地缓存决定（实测同一台机器上见过 6 局，也见过 21 局——
    客户端战绩页加载多少，这里就有多少）。所以调用方不能假设"要多少给多少"，
    拿到几局就用几局；想要更多，让用户在客户端里把战绩页往下滚。
    """
    creds = creds or (connect(extra_dir) or (None,))[0]
    if creds is None:
        raise LcuDown("连不上客户端")
    data = request(
        creds,
        f"/lol-match-history/v1/products/lol/{puuid}/matches?begIndex={beg}&endIndex={end}",
        timeout=12.0,
    )
    games = ((data or {}).get("games") or {}).get("games") or []
    return [g for g in games if isinstance(g, dict)]


def get_game(game_id: int | str, creds: Creds | None = None,
             extra_dir: str = "") -> dict | None:
    """一局的完整详情：10 个人的英雄/装备/KDA/胜负/强化全在里面。"""
    creds = creds or (connect(extra_dir) or (None,))[0]
    if creds is None:
        raise LcuDown("连不上客户端")
    data = request(creds, f"/lol-match-history/v1/games/{game_id}", timeout=12.0)
    return data if isinstance(data, dict) else None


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
