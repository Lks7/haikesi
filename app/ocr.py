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

# 卡牌只占屏幕中间一条。OCR 的耗时几乎完全跟像素数成正比，而卡名一定在
# 这一条里（4K 原生实测：卡名中心 ≈ 0.40h，卡顶 ≈ 0.17h，卡底 ≈ 0.61h）。
# 只扫这一条，像素少一半多，同样的结果快一倍以上。
# CARD_BAND 给宽一点当兜底：UI 缩放、不同分辨率下卡块会上下浮，宁多扫不漏。
CARD_BAND = (0.10, 0.78)
# TITLE_BAND 只罩住卡名那一行。先扫它，凑齐三张就结束——绝大多数情况
# 40~60ms 就能出结果，不用等整块卡区。
TITLE_BAND = (0.30, 0.52)

# 同一个 OcrEngine 实例不允许并发（Second RecognizeAsync 会直接抛
# "Another RecognizeAsync operation is already running"），所以竖条并行
# 必须每个线程一个实例。建实例有开销，缓存起来复用。
_ENGINES: list = []


def _engine_pool(n: int) -> list:
    """拿 n 个可用的引擎实例；建不出来就退回主引擎（串行也能跑）。"""
    global _ENGINES
    main = _load()
    if main is None:
        return []
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        while len(_ENGINES) < n:
            eng = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
            if eng is None:
                break
            _ENGINES.append(eng)
    except Exception:  # noqa: BLE001
        return [main] * n
    return _ENGINES[:n] or [main] * n


async def _recognize_many_async(engines: list, jobs: list[tuple[bytes, int, int]]):
    return await asyncio.gather(
        *[recognize_async_one(engines[i % len(engines)], data, sw, sh) for i, (data, sw, sh) in enumerate(jobs)]
    )


async def recognize_async_one(engine, bgra: bytes, w: int, h: int):
    return await _recognize_async(engine, bgra, w, h)


def _band(frame: bytes, w: int, h: int, band: tuple[float, float] | None):
    """按比例裁出中间一条，返回 (子图, 子图高, y 偏移)。"""
    if not band:
        return frame, h, 0
    from .capture import crop

    y0 = max(0, int(h * band[0]))
    y1 = min(h, int(h * band[1]))
    if y1 - y0 < h * 0.1:      # 比例写错了就老老实实扫整帧，别越裁越糟
        return frame, h, 0
    return crop(frame, w, 0, y0, w, y1 - y0), y1 - y0, y0


def recognize_frame(
    bgra: bytes,
    w: int,
    h: int,
    band: tuple[float, float] | None = None,
    parallel: bool = True,
) -> list[OcrBox]:
    """整屏识别：横向切成竖条，逐条识别后把坐标拼回去。

    Windows 的 OCR 在"整屏游戏画面"上表现很差——卡名是白色小字贴在花哨的
    卡面图标上，引擎的行检测会整片放弃，只捡到几个 HUD 数字。切成竖条后，
    同样的字相对视野变大了，行检测就正常了。这不是调参能解决的，是尺寸问题。

    重叠一小段是为了避免一张卡正好落在切割线上被切成两半：
    重叠区的重复行由 detect 按强化 id 去重，不会重复推荐。

    band 给了就只扫那一条横带（比例，0~1）。竖条之间用不同引擎实例并发，
    4K 三条约 120ms，串行约 430ms。
    """
    engine = _load()
    if engine is None:
        raise RuntimeError(_IMPORT_ERROR or "OCR 不可用")

    sub, sh, y_off = _band(bgra, w, h, band)
    n = 1 if w <= STRIP_W * 1.35 else max(2, min(4, int(round(w / STRIP_W))))
    if n == 1:
        return [
            OcrBox(text=b.text, x=b.x, y=b.y + y_off, w=b.w, h=b.h)
            for b in _run_sync(engine, sub, w, sh)[1]
        ]

    from .capture import crop

    step = w / n
    jobs: list[tuple[int, bytes, int]] = []
    for i in range(n):
        x0 = max(0, int(i * step) - (STRIP_OVERLAP if i else 0))
        x1 = min(w, int((i + 1) * step) + (STRIP_OVERLAP if i < n - 1 else 0))
        if x1 - x0 < 32:
            continue
        jobs.append((x0, crop(sub, w, x0, 0, x1 - x0, sh), x1 - x0))

    out: list[OcrBox] = []
    if parallel and len(jobs) > 1:
        pool = _engine_pool(len(jobs))
        try:
            results = asyncio.run(
                _recognize_many_async(pool, [(data, sw, sh) for _x0, data, sw in jobs])
            )
        except Exception:  # noqa: BLE001
            # 并发这条路不靠谱（某些系统上引擎不能多实例）就老实串行，
            # 慢一点但不会整个识别失败。
            results = [_run_sync(engine, data, sw, sh) for _x0, data, sw in jobs]
        for (x0, _data, _sw), (_text, boxes) in zip(jobs, results):
            for b in boxes:
                out.append(OcrBox(text=b.text, x=b.x + x0, y=b.y + y_off, w=b.w, h=b.h))
        return out

    for x0, data, sw in jobs:
        for b in _run_sync(engine, data, sw, sh)[1]:
            out.append(OcrBox(text=b.text, x=b.x + x0, y=b.y + y_off, w=b.w, h=b.h))
    return out


def recognize_lines(bgra: bytes, w: int, h: int) -> list[str]:
    text = recognize(bgra, w, h)
    return [ln.strip() for ln in text.replace("\r", "\n").split("\n") if ln.strip()]
