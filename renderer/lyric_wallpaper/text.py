"""DirectWrite 文本排版缓存（对照 render/text.rs）。

TextFormat 按字体、字号、字重、对齐缓存，TextLayout 按内容与排版框缓存。
DirectWrite 自带系统字体回退，指定字体里缺的字形会自动换成能显示的字体。
字重直接用 100..900 的数值，不再像 GDI+ 那样只分粗细两档。
DWrite 对象与 D2D 设备无关，设备丢失重建时不用清。
"""
from __future__ import annotations

from . import d2d
from .scene import TextAlign

DEFAULT_FAMILY = "Microsoft YaHei UI"


class TextCache:
    MAX_FORMATS = 128
    MAX_LAYOUTS = 512

    def __init__(self):
        self.factory = d2d.DWriteFactory.create()
        self._formats: dict = {}
        self._layouts: dict = {}

    def _format(self, family: str, size: float, weight: int, align: int):
        key = (family, round(size, 2), weight, align)
        f = self._formats.get(key)
        if f is not None:
            return f
        if len(self._formats) >= self.MAX_FORMATS:
            for old in self._formats.values():
                old.release()
            self._formats.clear()
        f = self.factory.create_format(family or DEFAULT_FAMILY, size,
                                       max(1, min(999, int(weight))))
        f.SetTextAlignment(d2d.DWRITE_TEXT_ALIGNMENT_CENTER
                           if align == TextAlign.Center
                           else d2d.DWRITE_TEXT_ALIGNMENT_LEADING)
        f.SetParagraphAlignment(d2d.DWRITE_PARAGRAPH_ALIGNMENT_CENTER)
        # 歌词一行显示，不折行；超出排版框的部分照常绘制
        f.SetWordWrapping(d2d.DWRITE_WORD_WRAPPING_NO_WRAP)
        self._formats[key] = f
        return f

    def layout(self, content: str, size: float, family: str, weight: int,
               align: int, w: float, h: float) -> d2d.TextLayout:
        key = (content, round(size, 2), family, weight, align,
               round(w, 1), round(h, 1))
        lay = self._layouts.pop(key, None)
        if lay is None:
            fmt = self._format(family, size, weight, align)
            lay = self.factory.create_layout(content, fmt, max(1.0, w),
                                             max(1.0, h))
            # 按最近使用淘汰；逐字动效同屏布局多，整表清空会每帧重建
            while len(self._layouts) >= self.MAX_LAYOUTS:
                self._layouts.pop(next(iter(self._layouts))).release()
        self._layouts[key] = lay
        return lay

    def width(self, content: str, size: float, family: str,
              weight: int) -> float:
        lay = self.layout(content, size, family, weight, TextAlign.Left,
                          100000.0, size * 2.0)
        return lay.metrics().widthIncludingTrailingWhitespace
