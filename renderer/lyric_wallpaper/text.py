"""GDI+ 文本光栅化封装（替代 DirectWrite，行为对照 render/text.rs）。

GDI+ 不支持 DWrite 那种系统级自动回退，用显式候选字体链：
指定字体 → Microsoft YaHei UI → Microsoft YaHei → SimSun → Segoe UI → Arial。
字重只分粗/细（GDI+ FontStyle），weight >= 600 按 Bold 处理（近似 650/700）。

光栅化路径：GdipCreateBitmapFromScan0(PARGB) → GetImageGraphicsContext
→ GraphicsClear(transparent) → DrawString → 直读共享像素缓冲。
必须画在 GDI+ 自己的 32bpp Bitmap 上——画到 GDI DC/DIB 上 alpha 会丢。
"""
from __future__ import annotations

import ctypes

from PIL import Image

from . import win32 as w
from .scene import TextAlign, TextSpec

_gdiplus_token = None

# 字体候选链：auto 模式下依次尝试，直到 GdipCreateFontFamilyFromName 成功
_FONT_FALLBACK = ["Microsoft YaHei UI", "Microsoft YaHei", "SimSun",
                  "Segoe UI", "Arial"]


def gdiplus_init() -> bool:
    """进程级 GDI+ 初始化（幂等）。"""
    global _gdiplus_token
    if _gdiplus_token is not None:
        return True
    tok = w.wt.ULONG()
    si = w.GdiplusStartupInput(1, None, False, False)
    so = w.GdiplusStartupOutput()
    if w.gdiplus.GdiplusStartup(ctypes.byref(tok), ctypes.byref(si),
                                ctypes.byref(so)) != w.GP_OK:
        return False
    _gdiplus_token = tok
    return True


def gdiplus_shutdown():
    global _gdiplus_token
    if _gdiplus_token is not None:
        w.gdiplus.GdiplusShutdown(_gdiplus_token)
        _gdiplus_token = None


def _resolve_family(font_family: str):
    """按回退链创建 FontFamily；返回 (handle, 实际名)。"""
    candidates = ([font_family] + _FONT_FALLBACK) if font_family else _FONT_FALLBACK
    for name in candidates:
        fam = ctypes.c_void_p()
        if w.gdiplus.GdipCreateFontFamilyFromName(name, None,
                                                  ctypes.byref(fam)) == w.GP_OK:
            return fam, name
    return None, ""


class TextLayouter:
    """按 (内容, 排版参数) 缓存光栅化 PIL 图像（对照 TextLayouter）。"""

    MAX_CACHE = 320

    def __init__(self):
        self._formats: dict = {}   # (family, size*10, bold) -> font handle
        self._families: dict = {}  # family name -> FontFamily handle
        self._tiles: dict = {}     # key -> PIL.Image (RGBA)
        self._sf = ctypes.c_void_p()
        if w.gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(self._sf)) == w.GP_OK:
            # 歌词一行内折行裁剪，不显示省略号
            w.gdiplus.GdipSetStringFormatFlags(self._sf, 0x1000 | 0x4000)
            w.gdiplus.GdipSetStringFormatLineAlign(self._sf,
                                                   w.StringAlignmentCenter)
            self._sf_center = self._clone_sf(w.StringAlignmentCenter)
            self._sf_left = self._clone_sf(w.StringAlignmentNear)
        else:
            self._sf_center = self._sf_left = ctypes.c_void_p()

    def _clone_sf(self, align: int):
        sf = ctypes.c_void_p()
        if w.gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(sf)) == w.GP_OK:
            w.gdiplus.GdipSetStringFormatFlags(sf, 0x1000 | 0x4000)
            w.gdiplus.GdipSetStringFormatAlign(sf, align)
            w.gdiplus.GdipSetStringFormatLineAlign(sf, w.StringAlignmentCenter)
        return sf

    def _font(self, family: str, size: float, weight: int):
        key = (family, int(size * 10), 1 if weight >= 600 else 0)
        if key in self._formats:
            return self._formats[key]
        fam, actual = _resolve_family(family)
        if not fam:
            return None
        style = w.FontStyleBold if weight >= 600 else w.FontStyleRegular
        font = ctypes.c_void_p()
        if w.gdiplus.GdipCreateFont(fam, ctypes.c_float(size), style,
                                    w.UnitPixel, ctypes.byref(font)) != w.GP_OK:
            w.gdiplus.GdipDeleteFontFamily(fam)
            return None
        self._families[actual] = fam
        self._formats[key] = font
        return font

    def raster(self, spec: TextSpec, w_px: float, h_px: float) -> Image.Image | None:
        """光栅化一段文本为 PIL RGBA tile（缓存命中直接返回）。"""
        key = (spec.content, int(spec.font_size * 10), spec.font_family,
               spec.weight, int(w_px * 10), int(h_px * 10),
               tuple(spec.color), spec.align)
        img = self._tiles.pop(key, None)
        if img is not None:
            self._tiles[key] = img
            return img
        img = self._raster_new(spec, max(1, int(w_px)), max(1, int(h_px)))
        if img is None:
            return None
        # 按最近使用淘汰；逐字动效同屏 tile 多，整表清空会导致每帧重复光栅化
        while len(self._tiles) >= self.MAX_CACHE:
            self._tiles.pop(next(iter(self._tiles)))
        self._tiles[key] = img
        return img

    def _raster_new(self, spec: TextSpec, iw: int, ih: int) -> Image.Image | None:
        font = self._font(spec.font_family, spec.font_size, spec.weight)
        if not font:
            return None
        color = w.rgba_to_argb(spec.color)
        brush = ctypes.c_void_p()
        if w.gdiplus.GdipCreateSolidFill(color, ctypes.byref(brush)) != w.GP_OK:
            return None
        # 共享像素缓冲（PARGB=BGRA，生命周期挂在 self._bufs）
        stride = iw * 4
        buf = (ctypes.c_ubyte * (stride * ih))()
        ctypes.memset(buf, 0, len(buf))
        bmp = ctypes.c_void_p()
        st = w.gdiplus.GdipCreateBitmapFromScan0(
            iw, ih, stride, w.PixelFormat32bppPARGB, buf, ctypes.byref(bmp))
        if st != w.GP_OK:
            w.gdiplus.GdipDeleteBrush(brush)
            return None
        g = ctypes.c_void_p()
        st = w.gdiplus.GdipGetImageGraphicsContext(bmp, ctypes.byref(g))
        if st == w.GP_OK:
            w.gdiplus.GdipSetTextRenderingHint(
                g, w.TextRenderingHintAntiAliasGridFit)
            w.gdiplus.GdipGraphicsClear(g, 0x00000000)
            sf = self._sf_center if spec.align == TextAlign.Center else self._sf_left
            rc = w.RECTF(0, 0, float(iw), float(ih))
            w.gdiplus.GdipDrawString(g, spec.content, -1, font,
                                     ctypes.byref(rc), sf, brush)
            w.gdiplus.GdipDeleteGraphics(g)
        w.gdiplus.GdipDisposeImage(bmp)
        w.gdiplus.GdipDeleteBrush(brush)
        raw = bytes(buf)
        return Image.frombuffer("RGBA", (iw, ih), raw, "raw", "BGRA", 0, 1).copy()

    def clear_cache(self):
        self._tiles.clear()

    def close(self):
        for f in self._formats.values():
            w.gdiplus.GdipDeleteFont(f)
        self._formats.clear()
        for fam in self._families.values():
            w.gdiplus.GdipDeleteFontFamily(fam)
        self._families.clear()
        for sf in (self._sf, self._sf_center, self._sf_left):
            if sf:
                w.gdiplus.GdipDeleteStringFormat(sf)
