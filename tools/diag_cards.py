"""诊断"为什么只认出两张卡"：把一帧里所有 OCR 文字行、以及每一行被丢掉的原因全打出来。

用法（游戏要在局内、无边框窗口）：
    .venv/Scripts/python.exe tools/diag_cards.py
    .venv/Scripts/python.exe tools/diag_cards.py data/debug/crop_band.png   # 回放存下的截图

输出：
    每行的坐标/字号/文本 + 判定结果 + 行聚类 + 最终张数
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import capture, detect, match, ocr  # noqa: E402
from app.catalog import Catalog  # noqa: E402

OUT = ROOT / "data" / "debug"


def load_png(path: Path) -> tuple[bytearray, int, int]:
    """解我们自己写的那种 PNG（8bit RGB、每行 filter=0）。"""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "不是 PNG"
    pos, idat, w, h, ctype = 8, b"", 0, 0, 0
    while pos < len(data):
        (ln,) = struct.unpack(">I", data[pos:pos + 4])
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", chunk[:10])
            assert depth == 8 and ctype == 2, f"只支持 RGB8，实际 depth={depth} ctype={ctype}"
        elif tag == b"IDAT":
            idat += chunk
        pos += 12 + ln
    raw = zlib.decompress(idat)
    stride = w * 3 + 1
    out = bytearray(w * h * 4)
    for y in range(h):
        row = raw[y * stride + 1:(y + 1) * stride]
        base = y * w * 4
        for x in range(w):
            i, o = x * 3, base + x * 4
            out[o], out[o + 1], out[o + 2], out[o + 3] = row[i + 2], row[i + 1], row[i], 255
    return out, w, h


def main() -> int:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        frame, w, h = load_png(path)
        print(f"回放截图 {path.name}  {w}x{h}")
    else:
        capture.set_dpi_aware()
        hwnd = capture.find_game_window()
        print("游戏窗口 hwnd =", hwnd)
        if not hwnd:
            print("没找到对局窗口（游戏要在局内、无边框窗口模式）")
            return 1
        x, y, w, h = capture.client_rect(hwnd)
        print(f"客户区 {w}x{h} @ ({x},{y})")
        frame = capture.grab(x, y, w, h)
        OUT.mkdir(parents=True, exist_ok=True)
        capture.save_bgra_png(str(OUT / "diag_frame.png"), frame, w, h)

    boxes = ocr.recognize_frame(frame, w, h)
    cat = Catalog()
    print(f"\nOCR 共 {len(boxes)} 行；阈值 MIN_CHARS={detect.MIN_CHARS} "
          f"MAX_CHARS={detect.MAX_CHARS} MAX_W={w * detect.MAX_WIDTH_RATIO:.0f}px "
          f"ACCEPT_SCORE={match.ACCEPT_SCORE} MARGIN={match.ACCEPT_MARGIN}")

    kept: list[detect.Card] = []
    print("\n--- 每个 OCR 行 ---")
    for b in sorted(boxes, key=lambda d: (d.cy, d.cx)):
        text = detect._compact(b.text)
        res = match.match_one(b.text, cat)
        notes = []
        if len(text) < detect.MIN_CHARS:
            notes.append(f"太短({len(text)}字)")
        if len(text) > detect.MAX_CHARS:
            notes.append(f"太长({len(text)}字>{detect.MAX_CHARS})")
        if b.w > w * detect.MAX_WIDTH_RATIO:
            notes.append(f"太宽({b.w}px>{w * detect.MAX_WIDTH_RATIO:.0f})")
        if b.h < 8:
            notes.append(f"太矮({b.h}px)")
        if res.best is None:
            notes.append("无可比条目")
        elif not res.confident:
            notes.append(f"不确定 score={res.score:.2f} margin={res.margin:.2f}"
                         f" 最近={res.best.name}")
        ok = not notes
        verdict = "保留" if ok else "丢弃：" + "、".join(notes)
        print(f"[{verdict}] x={b.x:5d} y={b.y:5d} w={b.w:4d} h={b.h:3d} "
              f"cx={b.cx:6.0f} 「{b.text}」")
        if res.best is not None:
            print(f"          → 最佳 {res.best.name}  score={res.score:.3f} margin={res.margin:.3f}")
        if ok:
            kept.append(detect.Card(res.best, b, res.score))

    print("\n--- 行聚类 ---")
    rows = detect._cluster_rows(kept)
    for i, row in enumerate(rows):
        xs = ", ".join(f"{c.box.cx:.0f}" for c in sorted(row, key=lambda d: d.box.cx))
        print(f"行{i}: {len(row)} 张  cx=[{xs}]  等间距={detect._spread_ok(row)}  "
              f"{[c.aug.name for c in sorted(row, key=lambda d: d.box.cx)]}")

    cards = detect.find_cards(boxes, cat, w, h)
    print(f"\n最终 {len(cards)} 张：{[c.aug.name for c in cards]}")
    if len(cards) < 3:
        print("不足三张 —— 对照上面被丢弃的行，看第三张卡的文字被哪一条挡掉了")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
