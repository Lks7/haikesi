"""OCR 后端：优先用 Windows 自带识别引擎（零模型、离线、中文质量够认卡名）。

选它的理由：不引入 Tesseract 的安装负担，也不需要下载模型；
卡名是短文本 + 固定字体，系统引擎在游戏 UI 上的准确率足够高。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

_ENGINE = None
_IMPORT_ERROR: str | None = None


@dataclass
class OcrLine:
    text: str
    score: float


@dataclass
class OcrBox:
    """一段文字 + 它在图里的像素位置。自动定位卡牌全靠这个框。"""

    text: str
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


def _load():
    global _ENGINE, _IMPORT_ERROR
    if _ENGINE is not None or _IMPORT_ERROR is not None:
        return _ENGINE
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        engine = None
        for tag in ("zh-Hans-CN", "zh-Hans", "en-US"):
            try:
                lang = Language(tag)
                if OcrEngine.is_language_supported(lang):
                    engine = OcrEngine.try_create_from_language(lang)
                    if engine is not None:
                        break
            except Exception:
                continue
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            _IMPORT_ERROR = "系统没有可用的 OCR 语言包（需在 Windows 设置里安装中文 OCR）"
        _ENGINE = engine
    except Exception as exc:  # noqa: BLE001
        _IMPORT_ERROR = f"winrt OCR 不可用：{exc}（pip install winrt-Windows.Media.Ocr）"
    return _ENGINE


def available() -> tuple[bool, str]:
    eng = _load()
    if eng is None:
        return False, _IMPORT_ERROR or "OCR 不可用"
    return True, f"OCR 就绪：{eng.recognizer_language.language_tag}"


async def _recognize_async(engine, bgra: bytes, w: int, h: int):
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    writer = DataWriter()
    writer.write_bytes(bgra)
    buf = writer.detach_buffer()

    bitmap = None
    for alpha in (BitmapAlphaMode.IGNORE, BitmapAlphaMode.PREMULTIPLIED):
        try:
            bitmap = SoftwareBitmap.create_copy_from_buffer(
                buf, BitmapPixelFormat.BGRA8, w, h, alpha
            )
            break
        except Exception:
            continue
    if bitmap is None:
        raise RuntimeError("SoftwareBitmap 创建失败")

    result = await engine.recognize_async(bitmap)

    boxes: list[OcrBox] = []
    for line in result.lines or []:
        # 按行合并单词：中文会被切成一个个词，单独看没意义，整行才像卡名
        words = list(line.words or [])
        if not words:
            continue
        text = "".join(w.text for w in words)
        x0 = min(int(w.bounding_rect.x) for w in words)
        y0 = min(int(w.bounding_rect.y) for w in words)
        x1 = max(int(w.bounding_rect.x + w.bounding_rect.width) for w in words)
        y1 = max(int(w.bounding_rect.y + w.bounding_rect.height) for w in words)
        boxes.append(OcrBox(text=text, x=x0, y=y0, w=max(1, x1 - x0), h=max(1, y1 - y0)))
    return (result.text or ""), boxes


def _run_sync(engine, bgra: bytes, w: int, h: int):
    return asyncio.run(_recognize_async(engine, bgra, w, h))


def recognize(bgra: bytes, w: int, h: int) -> str:
    """识别一小块图，返回原始文本（可能含换行）。"""
    engine = _load()
    if engine is None:
        raise RuntimeError(_IMPORT_ERROR or "OCR 不可用")
    return _run_sync(engine, bgra, w, h)[0]


def recognize_boxes(bgra: bytes, w: int, h: int) -> list[OcrBox]:
    """整帧识别，返回每一行的文字与位置。"""
    engine = _load()
    if engine is None:
        raise RuntimeError(_IMPORT_ERROR or "OCR 不可用")
    return _run_sync(engine, bgra, w, h)[1]


# 竖条目标宽度。1280 是实测出来的：4K 全屏丢给引擎，卡名一个字都读不出来；
# 切成 1280 宽的竖条就能稳定读出三张卡。窄到 960 又开始漏（左边那条读到 0 行），
# 所以这个值别往下调。
STRIP_W = 1280
STRIP_OVERLAP = 64


def recognize_frame(bgra: bytes, w: int, h: int) -> list[OcrBox]:
    """整屏识别：横向切成竖条，逐条识别后把坐标拼回去。

    Windows 的 OCR 在"整屏游戏画面"上表现很差——卡名是白色小字贴在花哨的
    卡面图标上，引擎的行检测会整片放弃，只捡到几个 HUD 数字。切成竖条后，
    同样的字相对视野变大了，行检测就正常了。这不是调参能解决的，是尺寸问题。

    重叠一小段是为了避免一张卡正好落在切割线上被切成两半：
    重叠区的重复行由 detect 按强化 id 去重，不会重复推荐。
    """
    engine = _load()
    if engine is None:
        raise RuntimeError(_IMPORT_ERROR or "OCR 不可用")

    n = 1 if w <= STRIP_W * 1.35 else max(2, min(4, int(round(w / STRIP_W))))
    if n == 1:
        return _run_sync(engine, bgra, w, h)[1]

    from .capture import crop

    step = w / n
    out: list[OcrBox] = []
    for i in range(n):
        x0 = max(0, int(i * step) - (STRIP_OVERLAP if i else 0))
        x1 = min(w, int((i + 1) * step) + (STRIP_OVERLAP if i < n - 1 else 0))
        sw = x1 - x0
        if sw < 32:
            continue
        sub = crop(bgra, w, x0, 0, sw, h)
        for b in _run_sync(engine, sub, sw, h)[1]:
            out.append(OcrBox(text=b.text, x=b.x + x0, y=b.y, w=b.w, h=b.h))
    return out


def recognize_lines(bgra: bytes, w: int, h: int) -> list[str]:
    text = recognize(bgra, w, h)
    return [ln.strip() for ln in text.replace("\r", "\n").split("\n") if ln.strip()]
