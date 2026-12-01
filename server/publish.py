#!/usr/bin/env python3
"""把本机抓好的数据发布成服务端目录：文件 + manifest.json。

    python3 server/publish.py                  # 默认取 ../data → ./public
    python3 server/publish.py --src data --out server/public
    python3 server/publish.py --icons          # 连图标一起重新打包（1.9MB）

为什么不把 manifest 手写：
  它里面每个文件的 sha256 是客户端唯一的校验依据，手写一定会和文件对不上。
  这个脚本算完哈希再写，客户端下完校验失败就回滚，两边不会打架。

发布完不用重启服务：manifest 和静态文件都是每次请求现读的。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from time import strftime

PUBLIC_FILES = ("augments.json", "augment_stats.json", "builds.json", "items.json", "champions.json")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def patch_of(src: Path) -> str:
    """版本号取 Data Dragon 的版本（champions.json 里的 version）。

    用它而不是日期：客户端判断"这份统计是不是当前版本的"只看这一个字段，
    日期在跨时区时会莫名其妙地前后颠倒。
    """
    try:
        data = json.loads((src / "champions.json").read_text(encoding="utf-8"))
        v = str(data.get("version") or "").strip()
        if v:
            return v
    except Exception:  # noqa: BLE001
        pass
    return strftime("%Y.%m.%d")


def build_icons(src: Path, out: Path) -> dict | None:
    root = src / "icons"
    if not root.is_dir():
        return None
    tmp = out / "icons.zip.tmp"
    count = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(root.rglob("*.png")):
            z.write(p, arcname=str(Path("icons") / p.relative_to(root)))
            count += 1
    os.replace(tmp, out / "icons.zip")
    return {"name": "icons.zip", "size": (out / "icons.zip").stat().st_size,
            "sha256": sha256(out / "icons.zip"), "count": count}


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="发布数据到服务端 public 目录")
    ap.add_argument("--src", default=str(here.parent / "data"))
    ap.add_argument("--out", default=str(here / "public"))
    ap.add_argument("--patch", default="", help="覆盖版本号，默认取 champions.json 的 version")
    ap.add_argument("--min-client", default="0.9")
    ap.add_argument("--icons", action="store_true", help="重新打包图标（否则沿用已有的 icons.zip）")
    args = ap.parse_args(argv)

    src, out = Path(args.src), Path(args.out)
    if not src.is_dir():
        print(f"源目录不存在：{src}", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)

    files = []
    for name in PUBLIC_FILES:
        p = src / name
        if not p.exists():
            print(f"缺少 {name}，跳过（客户端会继续用旧版）", file=sys.stderr)
            continue
        shutil.copy2(p, out / name)
        files.append({"name": name, "size": p.stat().st_size, "sha256": sha256(p)})
        print(f"  {name:<22} {p.stat().st_size / 1024:8.1f} KB  {files[-1]['sha256'][:12]}")

    if not files:
        print("一个文件都没发出去，检查 --src", file=sys.stderr)
        return 1

    icons = build_icons(src, out) if args.icons else None
    if icons is None:
        old = out / "icons.zip"
        if old.exists():
            icons = {"name": "icons.zip", "size": old.stat().st_size, "sha256": sha256(old)}
    if icons:
        print(f"  icons.zip              {icons['size'] / 1024:8.1f} KB  {icons['sha256'][:12]}")

    manifest = {
        "schema": 1,
        "patch": args.patch or patch_of(src),
        "generated_at": strftime("%Y-%m-%dT%H:%M:%S%z"),
        "min_client": args.min_client,
        "files": files,
    }
    if icons:
        manifest["icons"] = icons
    tmp = out / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out / "manifest.json")
    print(f"manifest 已写：patch={manifest['patch']}  {len(files)} 个文件  {out / 'manifest.json'}")
    print("服务端无需重启，下一次请求就会用新版本。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
