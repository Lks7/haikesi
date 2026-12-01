"""静态数据热更新：只换数据，不碰配置和战绩。

为什么值得单独一层：
  op.gg 的统计每个补丁都会变，而 exe 有 28MB，为了 2.9MB 的数据让所有人
  重新下载整个包太蠢。这里只拉 5 个 json + 一个图标包，下完原子替换，
  下次空场时重建 Catalog 就生效。

三条硬规则：
  1. 下载到 `.tmp`，校验 sha256 + 能 json 解析 + 顶层键对，才 os.replace；
     不合格就丢掉，旧文件一个字节都不动。
  2. 只碰白名单里的文件。config.json / matches.jsonl / local_stats.json /
     layout.json 永远不在这里的清单里。
  3. 任何失败都只返回一句说明，不抛异常、不弹窗——游戏里正在打团，
     没人在乎更新失败，下次启动会重试。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import netcfg
from .config import DATA
from .version import VERSION

# 只允许这几个文件被覆盖。加新文件必须同时改 server/publish.py 的 PUBLIC_FILES。
FILES = ("augments.json", "augment_stats.json", "builds.json", "items.json", "champions.json")

# 每个文件"长什么样"的最小校验：顶层要有这个键，且不能是空的。
# 光校验 sha256 不够——服务端发了个空表也能对上哈希，客户端会安静地坏掉。
SHAPE = {
    "augments.json": "items",
    "augment_stats.json": "champions",
    "builds.json": "champions",
    "items.json": "items",
    "champions.json": "items",
}

STATE_FILE = "update_state.json"
CHECK_EVERY = 6 * 3600          # 6 小时内不重复问
CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 30.0
MAX_MANIFEST = 256 * 1024
MAX_FILE = 16 * 1024 * 1024
MAX_ICONS = 64 * 1024 * 1024
UA = f"ARAMHelper/{VERSION}"

# 显式绕开系统代理：玩家的 Clash / 加速器经常把 HTTP_PROXY 设到本地，
# 我们这个地址是国内裸 IP，走代理只会多一跳、还可能被代理回 502。
# 用空 ProxyHandler 建一个专用 opener，比读环境变量再判断稳。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class UpdateError(Exception):
    pass


# ---------------- 网络 ----------------

def _fetch(url: str, token: str, max_bytes: int, timeout: float = READ_TIMEOUT) -> tuple[bytes, dict]:
    # urllib 的 timeout 只能是单个数字（连接和读取共用一个值），
    # 传 (connect, read) 这种 tuple 会在 socket.settimeout 里直接 TypeError。
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            body = resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise UpdateError(f"{url} 超过 {max_bytes // 1024}KB")
            return body, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raise UpdateError(f"HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise UpdateError(f"连不上（{exc.reason}）") from exc
    except OSError as exc:
        raise UpdateError(str(exc)) from exc


def _sign_ok(body: bytes, headers: dict, token: str) -> bool:
    """服务端有 token 时会对每个响应签 HMAC；客户端有 token 时就必须验。

    验的是"这段字节确实是拿共享口令签过的"，能挡运营商插广告和缓存污染。
    防不了拆 exe 的人——token 在客户端里本来就是可见的，这是共享口令的固有限制。
    """
    if not token:
        return True
    got = ""
    for k, v in headers.items():
        if k.lower() == "x-sign":
            got = str(v)
            break
    if not got.startswith("sha256="):
        return False
    want = hmac.new(token.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(got[7:].strip(), want)


# ---------------- 本地文件 ----------------

def _sha(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _state(data_dir: Path) -> dict:
    try:
        raw = json.loads((data_dir / STATE_FILE).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_state(data_dir: Path, state: dict) -> None:
    try:
        path = data_dir / STATE_FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _write_atomic(path: Path, body: bytes, backup: bool) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(body)
    if backup and path.exists():
        bak = path.parent / ".bak"
        try:
            bak.mkdir(exist_ok=True)
            shutil.copy2(path, bak / path.name)
        except OSError:
            pass
    os.replace(tmp, path)


def _shape_ok(name: str, raw: bytes) -> tuple[bool, str]:
    key = SHAPE.get(name)
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return False, "不是合法 JSON"
    if not isinstance(obj, dict):
        return False, "顶层不是对象"
    if key and not obj.get(key):
        return False, f"缺少 {key}"
    return True, ""


# ---------------- 主流程 ----------------

def run(cfg=None, data_dir: Path | None = None, base: str = "", token: str = "",
        force: bool = False) -> dict:
    """检查并应用更新。返回 {ok, updated:[...], patch, note, community}。"""
    data_dir = Path(data_dir or DATA)
    base = (base or netcfg.endpoint(cfg, data_dir)).rstrip("/")
    token = token or netcfg.token(cfg, data_dir)
    out = {"ok": False, "updated": [], "patch": "", "note": "", "community": 0}
    if not base:
        out["note"] = "未配置服务器"
        return out

    state = _state(data_dir)
    if not force and time.time() - float(state.get("checked_at") or 0) < CHECK_EVERY:
        out["note"] = "刚检查过"
        return out

    try:
        body, headers = _fetch(base + "/v1/manifest.json", token, MAX_MANIFEST, CONNECT_TIMEOUT)
    except UpdateError as exc:
        out["note"] = f"取版本清单失败：{exc}"
        return out
    if not _sign_ok(body, headers, token):
        out["note"] = "版本清单签名不对，已忽略"
        return out
    try:
        manifest = json.loads(body.decode("utf-8"))
        files = manifest["files"]
    except Exception:  # noqa: BLE001
        out["note"] = "版本清单格式不对"
        return out

    patch = str(manifest.get("patch") or "")
    out["patch"] = patch
    need = _version_tuple(str(manifest.get("min_client") or "0"))
    if need > _version_tuple(VERSION):
        out["note"] = f"这份数据要客户端 {manifest.get('min_client')}，当前 {VERSION}"
        _write_state(data_dir, {**state, "checked_at": time.time()})
        return out

    # ---- 静态 json ----
    for item in files:
        name = str(item.get("name") or "")
        if name not in FILES:
            continue
        target = data_dir / name
        want = str(item.get("sha256") or "")
        if not want or _sha(target) == want:
            continue
        try:
            _raw, hdrs = _fetch(f"{base}/v1/data/{name}", token, MAX_FILE)
        except UpdateError as exc:
            out["note"] = f"{name} 下载失败：{exc}"
            continue
        raw = _raw
        if hashlib.sha256(raw).hexdigest() != want:
            out["note"] = f"{name} 哈希对不上，已跳过"
            continue
        ok, why = _shape_ok(name, raw)
        if not ok:
            out["note"] = f"{name} 内容不对（{why}），已跳过"
            continue
        try:
            _write_atomic(target, raw, backup=True)
            out["updated"].append(name)
        except OSError as exc:
            out["note"] = f"{name} 写不进去：{exc}"

    # ---- 图标（很少变，单独一层）----
    icons = manifest.get("icons") or {}
    if icons.get("sha256") and icons["sha256"] != state.get("icons_sha"):
        note = _update_icons(base, token, data_dir, icons)
        if note:
            out["note"] = note
        else:
            state["icons_sha"] = icons["sha256"]
            out["updated"].append("icons.zip")

    # ---- 社区统计（不参与版本判断，拿到就换）----
    out["community"] = _fetch_community(base, token, data_dir, patch)

    state.update({"checked_at": time.time(), "patch": patch, "version": manifest.get("schema", 1),
                  "hashes": {f["name"]: f.get("sha256") for f in files if isinstance(f, dict)}})
    _write_state(data_dir, state)
    out["ok"] = bool(out["updated"]) or bool(out["community"])
    if not out["note"] and not out["updated"]:
        out["note"] = "已是最新"
    return out


def _update_icons(base: str, token: str, data_dir: Path, icons: dict) -> str:
    want = str(icons.get("sha256") or "")
    try:
        raw, _ = _fetch(f"{base}/v1/icons.zip", token, MAX_ICONS, 180.0)
    except UpdateError as exc:
        return f"图标包下载失败：{exc}"
    if hashlib.sha256(raw).hexdigest() != want:
        return "图标包哈希对不上，继续用旧的"

    tmp_zip = data_dir / "icons.zip.tmp"
    new_dir = data_dir / ".icons_new"
    old_dir = data_dir / ".icons_old"
    try:
        tmp_zip.write_bytes(raw)
        shutil.rmtree(new_dir, ignore_errors=True)
        with zipfile.ZipFile(tmp_zip) as z:
            for name in z.namelist():
                if not name.startswith("icons/") or ".." in name:
                    raise UpdateError("图标包里有非法路径")
            z.extractall(new_dir)
        if not (new_dir / "icons").is_dir():
            raise UpdateError("图标包里没有 icons/ 目录")
        shutil.rmtree(old_dir, ignore_errors=True)
        if (data_dir / "icons").exists():
            os.replace(data_dir / "icons", old_dir)
        os.replace(new_dir / "icons", data_dir / "icons")
        shutil.rmtree(old_dir, ignore_errors=True)
        return ""
    except (OSError, zipfile.BadZipFile, UpdateError) as exc:
        return f"图标包安装失败：{exc}"
    finally:
        try:
            tmp_zip.unlink(missing_ok=True)
        except OSError:
            pass
        shutil.rmtree(new_dir, ignore_errors=True)


def _fetch_community(base: str, token: str, data_dir: Path, patch: str) -> int:
    """拉聚合统计。返回样本条数；失败返回 0，不影响任何本地功能。"""
    url = base + "/v1/community.json" + (f"?patch={patch}" if patch else "")
    try:
        body, headers = _fetch(url, token, MAX_FILE)
    except UpdateError:
        return 0
    if not _sign_ok(body, headers, token):
        return 0
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return 0
    if not isinstance(data, dict) or not isinstance(data.get("champions"), dict):
        return 0
    if not data["champions"]:
        return 0
    if patch and data.get("patch") and data["patch"] != patch:
        return 0
    try:
        target = data_dir / "community_stats.json"
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        return 0
    return int(data.get("picks") or 0)


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = []
    for piece in str(text).replace("-", ".").split("."):
        parts.append(int(piece) if piece.isdigit() else 0)
    return tuple(parts) or (0,)
