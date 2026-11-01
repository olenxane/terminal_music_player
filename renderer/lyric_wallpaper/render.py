"""PIL 离屏合成 + GDI BitBlt 呈现（对照 render/mod.rs）。

内存结构（对照 Rust 版）：
  surface   surf_w × surf_h（= 窗口 × surface_scale）—— PIL.Image
  dib_small 同尺寸 DIBSection —— 呈现缓冲
  呈现      SetLayeredWindowAttributes(LWA_ALPHA) + GetDC + BitBlt/StretchBlt
           （child 窗口下 ULW 是 no-op，Lively 同理）

缓存：解码位图按 bytes id 缓存；模糊背景按 (bytes id + 参数) 缓存；
文本 tile 由 TextLayouter 缓存。
"""
from __future__ import annotations

import ctypes
import io
import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import cover as _cover
from . import viz as _viz
from . import win32 as w
from .anim import val
from .scene import Fill, ImageFit, Node, Scene
from .text import TextLayouter

CLEAR_COLOR = (8, 8, 13, 255)  # Rust {0.03, 0.03, 0.05, 1.0}


class _Dib:
    """同尺寸 DIBSection（top-down 32bpp），呈现用的 CPU 缓冲。"""

    def __init__(self, width: int, height: int):
        self.dc = 0
        self.bmp = 0
        self.bits = 0
        self.w = width
        self.h = height
        dc = w.gdi32.CreateCompatibleDC(None)
        if not dc:
            return
        bmi = w.BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(w.BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = w.BI_RGB
        bits = ctypes.c_void_p()
        bmp = w.gdi32.CreateDIBSection(dc, ctypes.byref(bmi), w.DIB_RGB_COLORS,
                                       ctypes.byref(bits), None, 0)
        if not bmp:
            w.gdi32.DeleteDC(dc)
            return
        w.gdi32.SelectObject(dc, bmp)
        self.dc, self.bmp, self.bits = dc, bmp, bits.value

    def write(self, data: bytes):
        ctypes.memmove(self.bits, data, min(len(data), self.w * self.h * 4))

    def close(self):
        if self.dc:
            w.gdi32.DeleteDC(self.dc)
            self.dc = 0
        if self.bmp:
            w.gdi32.DeleteObject(self.bmp)
            self.bmp = 0


class Renderer:
    def __init__(self):
        self.layouter = TextLayouter()
        self.win_w = self.win_h = 0
        self.surf_w = self.surf_h = 0
        self.scale = 1.0
        self._dib: _Dib | None = None
        self._bmp_cache: dict[int, Image.Image] = {}   # id(bytes) -> 解码图
        self._decode_failed: set[int] = set()
        self._blur_key = None
        self._blur_img: Image.Image | None = None
        self._bg_src_cache: dict[int, Image.Image] = {}  # id -> cover-fit 底图
        self._vignette_mask: Image.Image | None = None
        self.spectrum_bar = None   # config.SpectrumBarCfg，主循环按主题设置

    # ---------- 尺寸 ----------

    def resize(self, win_w: int, win_h: int, scale: float):
        scale = max(0.25, min(1.0, scale))
        sw = max(1, round(win_w * scale))
        sh = max(1, round(win_h * scale))
        if (sw, sh) == (self.surf_w, self.surf_h) and \
                (win_w, win_h) == (self.win_w, self.win_h):
            return
        self.win_w, self.win_h = win_w, win_h
        self.scale = scale
        self.surf_w, self.surf_h = sw, sh
        self._dib = _Dib(sw, sh)
        self._blur_key = None
        self._vignette_mask = None

    # ---------- 解码缓存 ----------

    def _bitmap(self, data: bytes) -> Image.Image | None:
        key = id(data)
        if key in self._bmp_cache:
            return self._bmp_cache[key]
        if key in self._decode_failed:
            return None
        try:
            img = Image.open(io.BytesIO(data)).convert("RGB")
            img.load()
        except Exception as e:
            print(f"[render] 封面解码失败 len={len(data)}: {e}", flush=True)
            if len(self._decode_failed) > 64:
                self._decode_failed.clear()
            self._decode_failed.add(key)
            return None
        if len(self._bmp_cache) > 16:
            self._bmp_cache.clear()
        self._bmp_cache[key] = img
        return img

    def _bitmap_or_default(self, data: bytes | None) -> Image.Image | None:
        if data:
            img = self._bitmap(data)
            if img is not None:
                return img
        return _cover.default_image()

    # ---------- 模糊背景（缓存） ----------

    def _color_matrix(self, img: Image.Image,
                      brightness: float, saturation: float) -> Image.Image:
        """对照 D2D ColorMatrix 5x4：亮度+饱和度，alpha 直通。"""
        lr, lg, lb = 0.2126, 0.7152, 0.0722
        s, b = saturation, brightness
        r, g, bl = img.split()[:3]
        ar = (s + (1 - s) * lr) * b
        ag = (1 - s) * lg * b
        ab = (1 - s) * lb * b
        # R' = ar*R + ag_lr*G + ab_lb*B  …按矩阵系数
        cr = (s + (1 - s) * lr) * b
        cg = (1 - s) * lg * b
        cb = (1 - s) * lb * b
        r2 = Image.eval(r, lambda p: min(255, int(p * cr)))
        g2 = Image.eval(g, lambda p: min(255, int(p * cg)))
        b2 = Image.eval(bl, lambda p: min(255, int(p * cb)))
        # 完整矩阵是跨通道的；用 ImageChops 分步：lum = lrR+lgG+lbB
        lum = ImageChops.add(
            ImageChops.add(
                Image.eval(r, lambda p: int(p * lr)),
                Image.eval(g, lambda p: int(p * lg))),
            Image.eval(bl, lambda p: int(p * lb)))
        # R' = b*(s*R + (1-s)*lum)
        def ch(cimg):
            return ImageChops.add(
                Image.eval(cimg, lambda p: int(p * s * b)),
                Image.eval(lum, lambda p: int(p * (1 - s) * b)),
                scale=1.0)
        out = Image.merge("RGB", (ch(r), ch(g), ch(bl)))
        return out.point(lambda p: min(255, p))

    def _vignette(self, img: Image.Image, strength: float) -> Image.Image:
        """椭圆暗角（近似 D2D1Vignette）：中心 0 → 边缘 strength 的黑色遮罩。"""
        if self._vignette_mask is None:
            w_, h_ = img.size
            # 径向渐变：Image.radial_gradient 是 256 圆，拉伸成屏幕比例的椭圆
            m = Image.radial_gradient("L").resize((w_, h_))
            self._vignette_mask = m
        m = self._vignette_mask.point(lambda p: int(p * strength))
        black = Image.new("RGB", img.size, (0, 0, 0))
        return Image.composite(black, img, m)

    def _blurred_bg(self, data: bytes, sigma: float, brightness: float,
                    saturation: float, vignette: float) -> Image.Image | None:
        key = (id(data), sigma, brightness, saturation, vignette,
               self.surf_w, self.surf_h)
        if key == self._blur_key:
            return self._blur_img
        src = self._bitmap_or_default(data)
        if src is None:
            return None
        W, H = self.surf_w, self.surf_h
        # cover-fit 铺满
        sw, sh = src.size
        k = max(W / sw, H / sh)
        nw, nh = int(sw * k + 0.5), int(sh * k + 0.5)
        base = src.resize((nw, nh), Image.LANCZOS)
        x0 = (nw - W) // 2
        y0 = (nh - H) // 2
        base = base.crop((x0, y0, x0 + W, y0 + H))
        # 模糊：1/4 分辨率提速（视觉差异可忽略）
        small = base.resize((max(1, W // 4), max(1, H // 4)), Image.BILINEAR)
        blurred = small.filter(
            ImageFilter.GaussianBlur(radius=max(1.0, sigma * 0.25 * self.scale)))
        blurred = blurred.resize((W, H), Image.BILINEAR)
        out = self._color_matrix(blurred, brightness, saturation)
        out = self._vignette(out, vignette)
        self._blur_key = key
        self._blur_img = out
        return out

    # ---------- 场景渲染 ----------

    def render_frame(self, scene: Scene) -> Image.Image:
        """合成一帧到 surf 尺寸的 PIL 图。"""
        s = self.scale
        W, H = self.surf_w, self.surf_h
        frame = Image.new("RGBA", (W, H), CLEAR_COLOR)
        for node in scene.nodes:
            if not node.visible:
                continue
            self._draw_node(frame, node, s)
        bar = self.spectrum_bar
        if bar is not None and bar.enabled and scene.audio is not None:
            _viz.draw_bottom_bar(frame, scene.audio.bands, bar, s)
        return frame

    def _draw_node(self, frame: Image.Image, node: Node, s: float):
        alpha = val(node.anims.opacity, node.base_opacity)
        if alpha <= 0.001:
            return
        dy = val(node.anims.offset_y, node.base_offset_y)
        x = node.x * s
        y = (node.y + dy) * s
        nw = max(1, int(node.w * s))
        nh = max(1, int(node.h * s))
        ix, iy = int(x), int(y)

        if node.fill_type == Fill.DRAW:
            node.fill(self, frame, ix, iy, nw, nh, s, alpha)
            return

        if node.text is not None:
            tile = self.layouter.raster(node.text, nw, nh)
            if tile is None:
                return
            sc = val(node.anims.scale, node.base_scale)
            if abs(sc - 1.0) > 0.005 and sc > 0.01:
                tw, th = tile.size
                sw_, sh_ = max(1, int(tw * sc)), max(1, int(th * sc))
                tile = tile.resize((sw_, sh_), Image.BILINEAR)
                ix += (tw - sw_) // 2
                iy += (th - sh_) // 2
            # 文字投影：黑色副本偏移 +1.5px，alpha*0.45
            self._paste_with_alpha(frame, _tint(tile, 0, 0, 0),
                                   ix, int(iy + 1.5 * s), 0.45 * alpha)
            self._paste_with_alpha(frame, tile, ix, iy, alpha)
            return

        if node.fill_type == Fill.COLOR:
            c = node.fill
            color = (int(c[0] * 255), int(c[1] * 255),
                     int(c[2] * 255), int(c[3] * 255 * alpha))
            layer = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
            dr = ImageDraw.Draw(layer)
            r = node.corner_radius * s
            if r > 0:
                dr.rounded_rectangle((0, 0, nw - 1, nh - 1), radius=r, fill=color)
            else:
                dr.rectangle((0, 0, nw - 1, nh - 1), fill=color)
            frame.paste(layer, (ix, iy), layer)
            return

        if node.fill_type == Fill.IMAGE:
            bmp = self._bitmap_or_default(node.fill)
            if bmp is None:
                return
            if node.shadow:
                self._draw_shadow(frame, ix, iy, nw, nh,
                                  node.corner_radius * s, alpha)
            # 缩放（cover/contain）
            sw_, sh_ = bmp.size
            k = (max(nw / sw_, nh / sh_) if node.image_fit == ImageFit.Cover
                 else min(nw / sw_, nh / sh_))
            dw = max(1, int(sw_ * k))
            dh = max(1, int(sh_ * k))
            scaled = bmp.resize((dw, dh), Image.LANCZOS)
            dx = ix + (nw - dw) // 2
            dy_ = iy + (nh - dh) // 2
            tile = scaled.convert("RGBA")
            if node.corner_radius > 0:
                mask = Image.new("L", (nw, nh), 0)
                ImageDraw.Draw(mask).rounded_rectangle(
                    (0, 0, nw - 1, nh - 1),
                    radius=node.corner_radius * s, fill=255)
                # contain 时图片可能比节点小：mask 也要对齐图片区域
                am = Image.new("L", (nw, nh), 0)
                cx = max(0, (nw - dw) // 2)
                cy = max(0, (nh - dh) // 2)
                am.paste(mask.crop((cx, cy, min(cx + dw, nw),
                                    min(cy + dh, nh))),
                         (cx, cy))
                a = tile.getchannel("A").point(
                    lambda p: int(p * alpha))
                tile.putalpha(a)
                full = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
                full.paste(tile, ((nw - dw) // 2, (nh - dh) // 2),
                           tile.crop((0, 0, min(dw, nw - max(0, (nw - dw) // 2)),
                                      min(dh, nh - max(0, (nh - dh) // 2)))))
                # 简化：直接按节点 rect 圆角合成
                tmp = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
                tmp.paste(tile, ((nw - dw) // 2, (nh - dh) // 2), tile)
                a2 = tmp.getchannel("A")
                a2 = ImageChops.multiply(a2, am if (dw < nw or dh < nh) else mask)
                a2 = a2.point(lambda p: int(p * alpha))
                tmp.putalpha(a2)
                frame.paste(tmp, (ix, iy), tmp)
            else:
                a = tile.getchannel("A").point(lambda p: int(p * alpha))
                tile.putalpha(a)
                frame.paste(tile, (dx, dy_), tile)
            return

        if node.fill_type == Fill.IMAGE_BLURRED:
            f = node.fill  # dict
            bg = self._blurred_bg(f["bytes"], f["sigma"], f["brightness"],
                                  f["saturation"], f["vignette"])
            if bg is None:
                c = (13, 13, 18, int(255 * alpha))
                layer = Image.new("RGBA", (nw, nh), c)
                frame.paste(layer, (ix, iy), layer)
                return
            # bg 已是 surf 尺寸；取节点对应区域
            sx0 = int(node.x * s)
            sy0 = int((node.y + 0) * s)
            region = bg.crop((sx0, sy0, min(sx0 + nw, W := self.surf_w),
                              min(sy0 + nh, self.surf_h)))
            tile = region.convert("RGBA")
            a = tile.getchannel("A").point(lambda p: int(p * alpha))
            tile.putalpha(a)
            frame.paste(tile, (ix, iy), tile)

    def _draw_shadow(self, frame, x, y, nw, nh, radius, alpha):
        """圆角矩形黑影，向下偏移并略微外扩（对照 draw_shadow）。"""
        grow = 6.0
        layer = Image.new("RGBA", (nw + int(grow * 2), nh + int(grow * 2) + 12),
                          (0, 0, 0, 0))
        dr = ImageDraw.Draw(layer)
        dr.rounded_rectangle(
            (grow * 0.5, grow * 0.5 + 10,
             nw + grow * 1.5, nh + grow * 1.5 + 10),
            radius=radius + grow, fill=(0, 0, 0, int(0.38 * alpha * 255)))
        frame.paste(layer, (int(x - grow * 0.5), int(y - grow * 0.5 - 10)),
                    layer)

    @staticmethod
    def _paste_with_alpha(frame: Image.Image, tile: Image.Image,
                          x: int, y: int, alpha: float):
        if alpha <= 0.001:
            return
        if alpha >= 0.999:
            frame.paste(tile, (x, y), tile)
            return
        t = tile.copy()
        a = t.getchannel("A").point(lambda p: int(p * alpha))
        t.putalpha(a)
        frame.paste(t, (x, y), t)

    # ---------- 呈现 ----------

    def render_and_present(self, hwnd: int, scene: Scene, window_alpha: float):
        frame = self.render_frame(scene)
        self.present(hwnd, frame, window_alpha)

    def present(self, hwnd: int, frame: Image.Image, window_alpha: float):
        if self._dib is None or not self._dib.dc:
            return
        # PIL RGBA → DIB BGRA
        data = frame.tobytes("raw", "BGRA")
        self._dib.write(data)
        # 窗口级透明度（连接/断开淡出）：child layered 支持 LWA_ALPHA
        a = int(max(0.0, min(1.0, window_alpha)) * 255 + 0.5)
        w.user32.SetLayeredWindowAttributes(hwnd, 0, a, w.LWA_ALPHA)
        hdc = w.user32.GetDC(hwnd)
        if not hdc:
            print("[render] GetDC 失败", flush=True)
            return
        if abs(self.scale - 1.0) > 0.01:
            w.gdi32.SetStretchBltMode(hdc, w.HALFTONE)
            w.gdi32.StretchBlt(hdc, 0, 0, self.win_w, self.win_h,
                               self._dib.dc, 0, 0, self.surf_w, self.surf_h,
                               w.SRCCOPY)
        else:
            w.gdi32.BitBlt(hdc, 0, 0, self.win_w, self.win_h,
                           self._dib.dc, 0, 0, w.SRCCOPY)
        w.user32.ReleaseDC(hwnd, hdc)


def _tint(tile: Image.Image, r: int, g: int, b: int) -> Image.Image:
    """把 RGBA tile 染成纯色（保留 alpha），做文字阴影用。"""
    a = tile.getchannel("A")
    black = Image.new("RGBA", tile.size, (r, g, b, 0))
    black.putalpha(a)
    return black
