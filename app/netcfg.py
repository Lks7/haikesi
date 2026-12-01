"""网络配置：服务器地址和共享 token。

为什么单独一个文件、而不是塞进 config.json：
  1. config.json 是玩家自己在 F8 里改的东西（热键、字号、AI Key），
     服务器地址和 token 是发版时统一写死的，混在一起玩家一改就可能连不上；
  2. token 是共享口令，不能进 git。data/net.json 已经在 .gitignore 里，
     打包脚本会把 deploy/net.json 拷进 dist，仓库里永远没有真值；
  3. 换地址/换 token 时只替换这一个小文件，不用玩家重填设置。

优先级：config.json 里显式填了就用它（方便玩家自己修），否则用 net.json。
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import DATA

FILE_NAME = "net.json"
DEFAULTS = {"data_url": "", "token": "", "upload": True}


def path_of(data_dir: Path | None = None) -> Path:
    return Path(data_dir or DATA) / FILE_NAME


def load(data_dir: Path | None = None) -> dict:
    out = dict(DEFAULTS)
    p = path_of(data_dir)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return out
    if isinstance(raw, dict):
        for k in out:
            if k in raw and raw[k] is not None:
                out[k] = raw[k]
    return out


def endpoint(cfg=None, data_dir: Path | None = None) -> str:
    """服务器根地址，去掉末尾斜杠。config 里填了优先。"""
    own = str(getattr(cfg, "data_url", "") or "").strip()
    url = own or str(load(data_dir).get("data_url") or "").strip()
    return url.rstrip("/")


def token(cfg=None, data_dir: Path | None = None) -> str:
    own = str(getattr(cfg, "upload_token", "") or "").strip()
    return own or str(load(data_dir).get("token") or "").strip()


def upload_enabled(cfg=None, data_dir: Path | None = None) -> bool:
    flag = getattr(cfg, "upload_on", None)
    if flag is not None:
        return bool(flag)
    return bool(load(data_dir).get("upload", True))
