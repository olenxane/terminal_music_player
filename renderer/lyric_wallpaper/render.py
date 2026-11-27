"""D3D11 → D2D1 → 离屏 surface → CPU 回读 → GDI BitBlt 呈现（对照 render/mod.rs）。

内存结构：
  surface   surf_w × surf_h（= 窗口 × surface_scale），premult BGRA，GPU 渲染面
  staging   同尺寸，CPU 回读
  dib       同尺寸 DIBSection
  rt        D2D 设备创建的 ID2D1DeviceContext，目标为 surface；D3D 优先硬件，失败用 WARP
  呈现      CopyResource + Map 拷进 dib，SetLayeredWindowAttributes(LWA_ALPHA)
           + GetDC + BitBlt/StretchBlt；child 窗口下 ULW 不生效，Lively 同理

坐标：场景节点用逻辑像素，整体再乘 surface_scale；DRAW 节点回调与 overlay
拿到的 Canvas 是 surf 像素坐标、单位变换，和旧 PIL 版一致。
缓存：解码图按 bytes id 缓存；设备位图、画刷、离屏目标挂在 _res 上，
设备丢失（D2DERR_RECREATE_TARGET）时整体丢弃重建。
"""
from __future__ import annotations

import ctypes
import io
import math
from ctypes import byref

from PIL import Image

from . import cover as _cover
from . import d2d
from . import viz as _viz
from . import win32 as w
from .anim import val
from .scene import Fill, ImageFit, Node, Scene, TextAlign
from .text import TextCache

CLEAR_COLOR = (0.03, 0.03, 0.05, 1.0)
_RES_MAX = 192
_LUM = (0.2126, 0.7152, 0.0722)


class _Dib:
    """同尺寸 DIBSection（top-down 32bpp），D2D 渲染目标绑定在它的 DC 上。"""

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

    def to_image(self) -> Image.Image:
        raw = ctypes.string_at(self.bits, self.w * self.h * 4)
        return Image.frombuffer("RGBX", (self.w, self.h), raw, "raw",
                                "BGRX", 0, 1).convert("RGB")

    def close(self):
        if self.dc:
            w.gdi32.DeleteDC(self.dc)
            self.dc = 0
        if self.bmp:
            w.gdi32.DeleteObject(self.bmp)
            self.bmp = 0


def pil_to_bgra(img: Image.Image) -> tuple[bytes, int, int]:
    """PIL 图转预乘 BGRA 字节，供 CreateBitmap 使用。"""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    r, g, b, a = img.convert("RGBa").split()
    data = Image.merge("RGBA", (b, g, r, a)).tobytes()
    return data, img.size[0], img.size[1]


def _rect(x, y, w_, h_) -> d2d.RECT_F:
    return d2d.RECT_F(x, y, x + w_, y + h_)


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


class Canvas:
    """一个渲染目标上的绘制接口；颜色一律 [r,g,b,a] 0..1，alpha 再乘到 a 上。

    变换用 push/pop 叠加，矩阵见 d2d.mat_*；所有尺寸是当前坐标系下的像素。
    """

    def __init__(self, r: "Renderer", rt: d2d.RenderTarget, width: int,
                 height: int, dc: d2d.DeviceContext | None = None):
        self.r = r
        self.rt = rt
        self.dc = dc
        self.w = width
        self.h = height
        self._tf = [d2d.IDENTITY]

    @property
    def size(self) -> tuple[int, int]:
        return self.w, self.h

    # ---------- 变换 ----------

    def push(self, m):
        m = d2d.mat_mul(m, self._tf[-1])
        self._tf.append(m)
        self.rt.set_transform(m)

    def pop(self):
        if len(self._tf) > 1:
            self._tf.pop()
        self.rt.set_transform(self._tf[-1])

    def push_scale_rotate(self, scale: float, deg: float, cx: float,
                          cy: float) -> bool:
        """绕 (cx, cy) 先缩放后旋转；无需变换时返回 False，调用方不用 pop。"""
        if abs(scale - 1.0) < 1e-4 and abs(deg) < 1e-4:
            return False
        m = d2d.mat_scale(scale, scale, cx, cy)
        if abs(deg) >= 1e-4:
            m = d2d.mat_mul(m, d2d.mat_rotate(deg, cx, cy))
        self.push(m)
        return True

    def clip(self, x, y, w_, h_):
        self.rt.PushAxisAlignedClip(byref(_rect(x, y, w_, h_)),
                                    d2d.ANTIALIAS_PER_PRIMITIVE)

    def unclip(self):
        self.rt.PopAxisAlignedClip()

    # ---------- 画刷 ----------

    def _solid(self, c, alpha: float = 1.0) -> int:
        b = self.r._solid
        b.set_color(c[0], c[1], c[2], _clamp01(c[3] * alpha))
        return b.ptr

    # ---------- 图元 ----------

    def clear(self, c=CLEAR_COLOR):
        self.rt.Clear(byref(d2d.COLOR_F(*c)))

    def fill_rect(self, x, y, w_, h_, color, alpha: float = 1.0):
        if alpha <= 0.0 or w_ <= 0 or h_ <= 0:
            return
        self.rt.FillRectangle(byref(_rect(x, y, w_, h_)),
                              self._solid(color, alpha))

    def fill_round_rect(self, x, y, w_, h_, radius, color, alpha: float = 1.0):
        if alpha <= 0.0 or w_ <= 0 or h_ <= 0:
            return
        radius = max(0.0, min(radius, w_ / 2.0, h_ / 2.0))
        if radius <= 0.0:
            self.fill_rect(x, y, w_, h_, color, alpha)
            return
        rr = d2d.ROUNDED_RECT(_rect(x, y, w_, h_), radius, radius)
        self.rt.FillRoundedRectangle(byref(rr), self._solid(color, alpha))

    def fill_ellipse(self, cx, cy, rx, ry, color, alpha: float = 1.0):
        if alpha <= 0.0 or rx <= 0 or ry <= 0:
            return
        e = d2d.ELLIPSE(d2d.POINT_2F(cx, cy), rx, ry)
        self.rt.FillEllipse(byref(e), self._solid(color, alpha))

    def draw_ellipse(self, cx, cy, rx, ry, color, width: float = 1.0,
                     alpha: float = 1.0):
        if alpha <= 0.0 or rx <= 0 or ry <= 0:
            return
        e = d2d.ELLIPSE(d2d.POINT_2F(cx, cy), rx, ry)
        self.rt.DrawEllipse(byref(e), self._solid(color, alpha), width, None)

    def draw_line(self, x0, y0, x1, y1, color, width: float = 1.0,
                  alpha: float = 1.0):
        if alpha <= 0.0:
            return
        self.rt.DrawLine(d2d.POINT_2F(x0, y0), d2d.POINT_2F(x1, y1),
                         self._solid(color, alpha), width, None)

    def fill_polygon(self, pts, color, alpha: float = 1.0):
        """pts 为 [(x, y), ...]，自动闭合。"""
        if alpha <= 0.0 or len(pts) < 3:
            return
        path = self.r.factory.create_path()
        sink = path.open()
        sink.SetFillMode(d2d.FILL_MODE_WINDING)
        sink.BeginFigure(d2d.POINT_2F(*pts[0]), d2d.FIGURE_BEGIN_FILLED)
        n = len(pts) - 1
        arr = (d2d.POINT_2F * n)(*[d2d.POINT_2F(x, y) for x, y in pts[1:]])
        sink.AddLines(arr, n)
        sink.EndFigure(d2d.FIGURE_END_CLOSED)
        d2d.check(sink.Close(), "GeometrySink.Close")
        sink.release()
        self.rt.FillGeometry(path.ptr, self._solid(color, alpha), None)
        path.release()

    def fill_glow(self, cx, cy, rx, ry, color, alpha: float = 1.0):
        """柔和径向光斑：中心为 color，约 0.7 半径处平滑衰减到 0。"""
        if alpha <= 0.004 or rx < 1 or ry < 1:
            return
        key = ("glow", tuple(round(v, 3) for v in color[:3]))
        brush = self.r._res_get(key)
        if brush is None:
            stops = []
            for i in range(9):
                t = i / 8.0
                k = max(0.0, 1.0 - t / 0.706) ** 2
                stops.append((t, (color[0] * k, color[1] * k, color[2] * k, k)))
            brush = self.r._res_put(key, self.rt.create_radial_brush(stops))
        brush.SetCenter(d2d.POINT_2F(cx, cy))
        brush.SetRadiusX(rx)
        brush.SetRadiusY(ry)
        brush.SetOpacity(_clamp01(alpha))
        e = d2d.ELLIPSE(d2d.POINT_2F(cx, cy), rx, ry)
        self.rt.FillEllipse(byref(e), brush.ptr)

    def fill_vgradient(self, x, y, w_, h_, top, bottom, alpha: float = 1.0):
        """竖直线性渐变矩形。"""
        if alpha <= 0.0 or w_ <= 0 or h_ <= 0:
            return
        key = ("lin", tuple(top), tuple(bottom))
        brush = self.r._res_get(key)
        if brush is None:
            brush = self.r._res_put(key, self.rt.create_linear_brush(
                [(0.0, tuple(top)), (1.0, tuple(bottom))]))
        brush.SetStartPoint(d2d.POINT_2F(x, y))
        brush.SetEndPoint(d2d.POINT_2F(x, y + h_))
        brush.SetOpacity(_clamp01(alpha))
        self.rt.FillRectangle(byref(_rect(x, y, w_, h_)), brush.ptr)

    # ---------- 位图 ----------

    def bitmap(self, key, build) -> d2d.Bitmap | None:
        """按 key 缓存的设备位图；build() 返回 PIL 图（None 表示失败）。"""
        bmp = self.r._res_get(("bmp", key))
        if bmp is not None:
            return bmp
        img = build()
        if img is None:
            return None
        return self.r._res_put(("bmp", key), self.r.upload(img, self.rt))

    def draw_bitmap(self, bmp: d2d.Bitmap, x, y, w_, h_, alpha: float = 1.0,
                    src: tuple | None = None):
        """src 为位图内像素矩形 (x, y, w, h)。"""
        if bmp is None or alpha <= 0.0 or w_ <= 0 or h_ <= 0:
            return
        s = _rect(*src) if src is not None else None
        self.rt.DrawBitmap(bmp.ptr, byref(_rect(x, y, w_, h_)),
                           _clamp01(alpha), d2d.BITMAP_INTERPOLATION_LINEAR,
                           byref(s) if s is not None else None)

    def fill_round_bitmap(self, bmp: d2d.Bitmap, img_x, img_y, img_w, img_h,
                          clip: tuple, radius: float, alpha: float = 1.0):
        """位图铺在 (img_x, img_y, img_w, img_h)，只画 clip 圆角矩形内的部分。"""
        if bmp is None or alpha <= 0.0:
            return
        if bmp.brush is None:
            bmp.brush = self.rt.create_bitmap_brush(bmp)
        br = bmp.brush
        br.set_transform((img_w / max(1, bmp.w), 0.0, 0.0,
                          img_h / max(1, bmp.h), img_x, img_y))
        br.SetOpacity(_clamp01(alpha))
        cx, cy, cw, ch = clip
        radius = max(0.0, min(radius, cw / 2.0, ch / 2.0))
        rr = d2d.ROUNDED_RECT(_rect(cx, cy, cw, ch), radius, radius)
        self.rt.FillRoundedRectangle(byref(rr), br.ptr)

    # ---------- 离屏 + 模糊 ----------

    def offscreen(self, key, width: int, height: int) -> "Canvas":
        """按 key 复用的离屏画布；调用方 begin()/end() 之间绘制，end() 返回位图。"""
        width, height = max(1, int(width)), max(1, int(height))
        k = ("off", key, width, height)
        c = self.r._res_get(k)
        if c is None:
            rt = self.r.rt.create_compatible(width, height)
            rt.SetTextAntialiasMode(d2d.TEXT_ANTIALIAS_GRAYSCALE)
            c = self.r._res_put(k, _Offscreen(self.r, rt, width, height))
        return c

    def draw_blurred(self, bmp: d2d.Bitmap, sigma: float, x: float, y: float,
                     scale: float = 1.0, alpha: float = 1.0, key=None):
        """高斯模糊后画到 (x, y)，scale 为放大倍数（离屏常按 1/N 分辨率绘制）。

        key 用来复用效果对象；同一帧内多次调用必须传不同 key。
        """
        if bmp is None or alpha <= 0.0 or self.dc is None:
            return
        fk = ("blur", key)
        fx = self.r._res_get(fk)
        if fx is None:
            fx = self.dc.create_effect(d2d.CLSID_D2D1GaussianBlur)
            fx.set_enum(d2d.GAUSSIANBLUR_PROP_BORDER_MODE,
                        d2d.BORDER_MODE_SOFT)
            self.r._res_put(fk, fx)
        fx.SetInput(0, bmp.ptr, 1)
        fx.set_float(d2d.GAUSSIANBLUR_PROP_STANDARD_DEVIATION, max(0.0, sigma))
        out = fx.output()
        m = (scale, 0.0, 0.0, scale, x, y)
        self.push(m)
        if alpha < 0.999:
            # DrawImage 没有不透明度参数，经一层不透明度为 alpha 的颜色矩阵
            cm = self.r._res_get(("blur_a", key))
            if cm is None:
                cm = self.r._res_put(("blur_a", key), self.dc.create_effect(
                    d2d.CLSID_D2D1ColorMatrix))
            cm.SetInput(0, out.ptr, 1)
            a = _clamp01(alpha)
            cm.set_matrix_5x4(d2d.COLORMATRIX_PROP_COLOR_MATRIX,
                              [a, 0, 0, 0, 0, a, 0, 0, 0, 0, a, 0,
                               0, 0, 0, a, 0, 0, 0, 0])
            out2 = cm.output()
            self.dc.draw_image(out2)
            out2.release()
        else:
            self.dc.draw_image(out)
        self.pop()
        out.release()

    # ---------- 文本 ----------

    def text_width(self, text: str, size: float, family: str = "",
                   weight: int = 400) -> float:
        """单行排版宽度（含尾部空白），可用作字符前进宽度。"""
        if not text:
            return 0.0
        return self.r.text.width(text, size, family, weight)

    def draw_text(self, text: str, x: float, y: float, w_: float, h_: float,
                  size: float, family: str = "", weight: int = 400,
                  color=(1.0, 1.0, 1.0, 1.0), alpha: float = 1.0,
                  align: int = TextAlign.Left, scale: float = 1.0,
                  rotate: float = 0.0, shadow: tuple | None = None,
                  spans: tuple | None = None):
        """在 (x, y, w, h) 框内单行排版绘制，竖直居中，align 控制水平对齐。

        scale/rotate 绕框中心；shadow=(dy, opacity) 先画一层黑色投影；
        spans=((start, length, color), ...) 给部分文字换色，下标按 Python 字符计。
        """
        if not text or alpha <= 0.004 or size <= 0.5:
            return
        lay, span_brushes = self.r._layout(text, size, family, weight, align,
                                           w_, h_, spans)
        pushed = self.push_scale_rotate(scale, rotate, x + w_ / 2.0,
                                        y + h_ / 2.0)
        if shadow is not None and shadow[1] > 0.0:
            sa = color[3] * alpha * shadow[1]
            for b, _ in span_brushes:
                b.set_color(0.0, 0.0, 0.0, _clamp01(sa))
            self.rt.DrawTextLayout(d2d.POINT_2F(x, y + shadow[0]), lay.ptr,
                                   self._solid((0.0, 0.0, 0.0, 1.0), sa),
                                   d2d.DRAW_TEXT_OPTIONS_NO_SNAP)
        for b, c in span_brushes:
            b.set_color(c[0], c[1], c[2], _clamp01(c[3] * alpha))
        self.rt.DrawTextLayout(d2d.POINT_2F(x, y), lay.ptr,
                               self._solid(color, alpha),
                               d2d.DRAW_TEXT_OPTIONS_NO_SNAP)
        if pushed:
            self.pop()


class _Offscreen(Canvas):
    def __init__(self, r, rt: d2d.BitmapRenderTarget, width, height):
        super().__init__(r, rt, width, height,
                         rt.query(d2d.IID_ID2D1DeviceContext,
                                  d2d.DeviceContext))
        self._bmp: d2d.Bitmap | None = None

    def begin(self, clear=(0.0, 0.0, 0.0, 0.0)):
        self.rt.BeginDraw()
        self._tf = [d2d.IDENTITY]
        self.rt.set_transform(d2d.IDENTITY)
        self.rt.Clear(byref(d2d.COLOR_F(*clear)))

    def end(self) -> d2d.Bitmap:
        hr = self.rt.end_draw()
        if hr == d2d.D2DERR_RECREATE_TARGET:
            self.r._lost = True
        if self._bmp is None:
            self._bmp = self.rt.bitmap()
        return self._bmp


class Renderer:
    def __init__(self):
        self.factory = d2d.Factory.create()
        self.text = TextCache()
        self.win_w = self.win_h = 0
        self.surf_w = self.surf_h = 0
        self.scale = 1.0
        self.hardware = True
        self._dib: _Dib | None = None
        self._d3d: d2d.D3DDevice | None = None
        self._d3d_ctx: d2d.D3DContext | None = None
        self._d2d_dev: d2d.D2DDevice | None = None
        self._surface: d2d.Unknown | None = None
        self._staging: d2d.Unknown | None = None
        self._target: d2d.Bitmap | None = None
        # rt 与 dc 是同一个 ID2D1DeviceContext，前者用于绘制，后者用于效果
        self.rt: d2d.DeviceContext | None = None
        self.dc: d2d.DeviceContext | None = None
        self._solid: d2d.SolidBrush | None = None
        self._last_alpha = None
        self._res: dict = {}
        self._span_layouts: dict = {}
        self._lost = False
        self._pil_cache: dict[int, Image.Image] = {}   # id(bytes) -> 解码图
        self._decode_failed: set[int] = set()
        self._blur_key = None
        self.spectrum_bar = None   # config.SpectrumBarCfg，主循环按主题设置

    # ---------- 设备资源 ----------

    def _create_device(self):
        dev = None
        if self.hardware:
            try:
                dev = d2d.create_d3d_device(True)
            except OSError as e:
                print(f"[render] D3D11 硬件设备创建失败，改用 WARP: {e}",
                      flush=True)
                self.hardware = False
        if dev is None:
            dev = d2d.create_d3d_device(False)
        self._d3d, self._d3d_ctx = dev
        self._d2d_dev = self.factory.create_device(self._d3d)
        ctx = self._d2d_dev.create_context()
        ctx.SetTextAntialiasMode(d2d.TEXT_ANTIALIAS_GRAYSCALE)
        ctx.SetAntialiasMode(d2d.ANTIALIAS_PER_PRIMITIVE)
        self.rt = self.dc = ctx
        self._solid = ctx.create_solid_brush()
        self._create_targets()

    def _create_targets(self):
        """GPU 渲染面 + CPU 回读用的 staging 纹理，尺寸为 surf。"""
        self._target = None
        self._surface = self._d3d.create_texture(self.surf_w, self.surf_h,
                                                 False)
        self._staging = self._d3d.create_texture(self.surf_w, self.surf_h,
                                                 True)
        dxgi = self._surface.query(d2d.IID_IDXGISurface, d2d.Unknown)
        if dxgi is None:
            raise OSError("QueryInterface(IDXGISurface) 失败")
        try:
            self._target = self.rt.target_from_surface(dxgi, self.surf_w,
                                                       self.surf_h)
        finally:
            dxgi.release()

    def _drop_device(self):
        self._res.clear()
        self._span_layouts.clear()
        self._blur_key = None
        self._last_alpha = None
        self._solid = None
        self._target = None
        self._surface = None
        self._staging = None
        self.dc = None
        self.rt = None
        self._d2d_dev = None
        self._d3d_ctx = None
        self._d3d = None

    def _res_get(self, key):
        v = self._res.pop(key, None)
        if v is not None:
            self._res[key] = v
        return v

    def _res_put(self, key, v):
        while len(self._res) >= _RES_MAX:
            self._res.pop(next(iter(self._res)))
        self._res[key] = v
        return v

    def upload(self, img: Image.Image, rt=None) -> d2d.Bitmap:
        data, iw, ih = pil_to_bgra(img)
        return (rt or self.rt).create_bitmap(iw, ih, data, iw * 4)

    def upload_bytes(self, data: bytes, w: int, h: int,
                     rt=None) -> d2d.Bitmap | None:
        """原始 BGRA 字节直传位图（视频帧用，不经 LRU 缓存，调用方自管释放）。"""
        if not data or w <= 0 or h <= 0:
            return None
        try:
            return (rt or self.rt).create_bitmap(w, h, data, w * 4)
        except Exception as e:
            print(f"[render] 视频帧上传失败 {w}x{h}: {e}", flush=True)
            return None

    def _layout(self, text, size, family, weight, align, w_, h_, spans):
        if not spans:
            return self.text.layout(text, size, family, weight, align,
                                    w_, h_), ()
        key = (text, round(size, 2), family, weight, align, round(w_, 1),
               round(h_, 1), tuple((a, b, tuple(c)) for a, b, c in spans))
        hit = self._span_layouts.pop(key, None)
        if hit is None:
            fmt = self.text._format(family, size, weight, align)
            lay = self.text.factory.create_layout(text, fmt, max(1.0, w_),
                                                  max(1.0, h_))
            brushes = []
            for start, length, color in spans:
                # DWrite 区间按 UTF-16 码元计
                u0 = len(text[:start].encode("utf-16-le")) // 2
                u1 = len(text[:start + length].encode("utf-16-le")) // 2
                b = self.rt.create_solid_brush()
                lay.set_brush(b, u0, u1 - u0)
                brushes.append((b, tuple(color)))
            hit = (lay, tuple(brushes))
            while len(self._span_layouts) >= 256:
                self._span_layouts.pop(next(iter(self._span_layouts)))
        self._span_layouts[key] = hit
        return hit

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
        if self._dib is not None:
            self._dib.close()
        self._dib = _Dib(sw, sh)
        # 离屏目标和模糊背景都按 surf 尺寸生成，换尺寸时一并丢掉
        self._res.clear()
        self._blur_key = None
        if self._d3d is not None:
            self._create_targets()

    # ---------- 解码缓存 ----------

    def _pil(self, data: bytes) -> Image.Image | None:
        key = id(data)
        if key in self._pil_cache:
            return self._pil_cache[key]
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
        if len(self._pil_cache) > 16:
            self._pil_cache.clear()
        self._pil_cache[key] = img
        return img

    def _pil_or_default(self, data: bytes | None) -> Image.Image | None:
        if data:
            img = self._pil(data)
            if img is not None:
                return img
        return _cover.default_image()

    # ---------- 模糊背景（缓存） ----------

    @staticmethod
    def _sat_matrix(brightness: float, saturation: float) -> list[float]:
        """D2D ColorMatrix 5x4：行是输入 R,G,B,A,常量，列是输出 R,G,B,A。"""
        s, b = saturation, brightness
        m = []
        for i in range(3):
            m += [b * ((1 - s) * _LUM[i] + (s if j == i else 0.0))
                  for j in range(3)] + [0.0]
        return m + [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0]

    def _blurred_bg(self, data: bytes, sigma: float, brightness: float,
                    saturation: float, vignette: float) -> d2d.Bitmap | None:
        key = (id(data), sigma, brightness, saturation, vignette,
               self.surf_w, self.surf_h)
        if key == self._blur_key:
            hit = self._res_get(("blurbg",))
            if hit is not None:
                return hit
        src = self._pil_or_default(data)
        if src is None:
            return None
        W, H = self.surf_w, self.surf_h
        sw, sh = src.size
        k = max(W / sw, H / sh)
        dw, dh = sw * k, sh * k
        canvas = Canvas(self, self.rt, W, H, self.dc)
        # 先 cover-fit 画进离屏，再整张模糊；边界用 HARD 免得四周发黑
        step = canvas.offscreen("bg_step", W, H)
        srcbmp = self.upload(src, self.rt)
        step.begin((0.0, 0.0, 0.0, 1.0))
        step.draw_bitmap(srcbmp, (W - dw) / 2.0, (H - dh) / 2.0, dw, dh)
        stepbmp = step.end()
        out = canvas.offscreen("bg_out", W, H)
        odc = out.dc
        blur = odc.create_effect(d2d.CLSID_D2D1GaussianBlur)
        blur.SetInput(0, stepbmp.ptr, 1)
        blur.set_float(d2d.GAUSSIANBLUR_PROP_STANDARD_DEVIATION,
                       max(0.0, sigma * self.scale))
        blur.set_enum(d2d.GAUSSIANBLUR_PROP_BORDER_MODE, d2d.BORDER_MODE_HARD)
        blur_out = blur.output()
        cm = odc.create_effect(d2d.CLSID_D2D1ColorMatrix)
        cm.SetInput(0, blur_out.ptr, 1)
        cm.set_matrix_5x4(d2d.COLORMATRIX_PROP_COLOR_MATRIX,
                          self._sat_matrix(brightness, saturation))
        cm_out = cm.output()
        out.begin((0.0, 0.0, 0.0, 1.0))
        odc.draw_image(cm_out)
        if vignette > 0.0:
            # 椭圆暗角：中心透明，屏幕边中点处达到 vignette，角落钳在同值
            vb = out.rt.create_radial_brush(
                [(0.0, (0.0, 0.0, 0.0, 0.0)),
                 (1.0, (0.0, 0.0, 0.0, min(1.0, vignette)))])
            vb.SetCenter(d2d.POINT_2F(W / 2.0, H / 2.0))
            vb.SetRadiusX(W / 2.0)
            vb.SetRadiusY(H / 2.0)
            out.rt.FillRectangle(byref(_rect(0, 0, W, H)), vb.ptr)
            vb.release()
        result = out.end()
        for o in (cm_out, blur_out, cm, blur, srcbmp):
            o.release()
        self._blur_key = key
        self._res_put(("blurbg",), result)
        return result

    # ---------- 场景渲染 ----------

    def _begin(self) -> Canvas | None:
        if self._dib is None or not self._dib.dc:
            return None
        if self.rt is None:
            self._create_device()
        self.rt.SetTarget(self._target.ptr)
        self.rt.BeginDraw()
        self.rt.set_transform(d2d.IDENTITY)
        self.rt.Clear(byref(d2d.COLOR_F(*CLEAR_COLOR)))
        return Canvas(self, self.rt, self.surf_w, self.surf_h, self.dc)

    def _end(self) -> bool:
        hr = self.rt.end_draw()
        if hr == d2d.D2DERR_RECREATE_TARGET or self._lost:
            print("[render] D2D 设备丢失，重建渲染目标", flush=True)
            self._lost = False
            self._drop_device()
            return False
        if hr < 0:
            print(f"[render] EndDraw 失败 hr=0x{hr & 0xFFFFFFFF:08X}",
                  flush=True)
            return False
        return True

    def render_frame(self, scene: Scene) -> bool:
        """合成一帧到 GPU 渲染面；成功返回 True，回读在 present/snapshot 时做。"""
        canvas = self._begin()
        if canvas is None:
            return False
        s = self.scale
        try:
            for node in scene.nodes:
                if node.visible:
                    self._draw_node(canvas, node, s)
            canvas._tf = [d2d.IDENTITY]
            self.rt.set_transform(d2d.IDENTITY)
            if scene.overlay is not None:
                scene.overlay(canvas, s)
            else:
                bar = self.spectrum_bar
                if bar is not None and bar.enabled and scene.audio is not None:
                    _viz.draw_bottom_bar(canvas, scene.audio.bands, bar, s)
        finally:
            ok = self._end()
        return ok

    def snapshot(self) -> Image.Image | None:
        """最近一帧的 RGB 拷贝（离屏测试用）。"""
        if not self._readback():
            return None
        return self._dib.to_image()

    def _readback(self) -> bool:
        """GPU 渲染面 → staging → DIB。"""
        if self._dib is None or not self._dib.bits or self._staging is None:
            return False
        ctx = self._d3d_ctx
        ctx.copy(self._staging, self._surface)
        hr, m = ctx.map_read(self._staging)
        if hr < 0:
            print(f"[render] Map 失败 hr=0x{hr & 0xFFFFFFFF:08X}", flush=True)
            return False
        try:
            row = self.surf_w * 4
            if m.RowPitch == row:
                ctypes.memmove(self._dib.bits, m.pData, row * self.surf_h)
            else:
                for y in range(self.surf_h):
                    ctypes.memmove(self._dib.bits + y * row,
                                   m.pData + y * m.RowPitch, row)
        finally:
            ctx.unmap(self._staging)
        return True

    def _draw_node(self, canvas: Canvas, node: Node, s: float):
        alpha = val(node.anims.opacity, node.base_opacity)
        if alpha <= 0.001:
            return
        dy = val(node.anims.offset_y, node.base_offset_y)

        if node.fill_type == Fill.DRAW:
            canvas._tf = [d2d.IDENTITY]
            self.rt.set_transform(d2d.IDENTITY)
            node.fill(self, canvas, int(node.x * s), int((node.y + dy) * s),
                      max(1, int(node.w * s)), max(1, int(node.h * s)),
                      s, alpha)
            return

        # 其余节点在逻辑坐标下绘制，整体乘 surface_scale
        canvas._tf = [d2d.mat_scale(s)]
        self.rt.set_transform(canvas._tf[0])
        x, y, nw, nh = node.x, node.y + dy, max(1.0, node.w), max(1.0, node.h)

        if node.text is not None:
            t = node.text
            canvas.draw_text(t.content, x, y, nw, nh, t.font_size,
                             t.font_family, t.weight, t.color, alpha,
                             t.align,
                             scale=val(node.anims.scale, node.base_scale),
                             shadow=(1.5, 0.45))
            return

        if node.fill_type == Fill.COLOR:
            canvas.fill_round_rect(x, y, nw, nh, node.corner_radius,
                                   node.fill, alpha)
            return

        if node.fill_type == Fill.IMAGE:
            src = self._pil_or_default(node.fill)
            if src is None:
                return
            sw_, sh_ = src.size
            k = (max(nw / sw_, nh / sh_) if node.image_fit == ImageFit.Cover
                 else min(nw / sw_, nh / sh_))
            dw, dh = sw_ * k, sh_ * k
            ix, iy = x + (nw - dw) / 2.0, y + (nh - dh) / 2.0
            cx0, cy0 = max(x, ix), max(y, iy)
            clip = (cx0, cy0, min(x + nw, ix + dw) - cx0,
                    min(y + nh, iy + dh) - cy0)
            if node.shadow:
                self._draw_shadow(canvas, *clip, node.corner_radius, alpha)
            # 预缩放到目标像素尺寸再上传，避免 GPU 线性缩小时的锯齿
            pw, ph = max(1, round(dw * s)), max(1, round(dh * s))
            bmp = canvas.bitmap(
                ("img", id(node.fill), pw, ph),
                lambda: src.resize((pw, ph), Image.LANCZOS))
            canvas.fill_round_bitmap(bmp, ix, iy, dw, dh, clip,
                                     node.corner_radius, alpha)
            return

        if node.fill_type == Fill.IMAGE_BLURRED:
            f = node.fill
            bg = self._blurred_bg(f["bytes"], f["sigma"], f["brightness"],
                                  f["saturation"], f["vignette"])
            if bg is None:
                canvas.fill_rect(x, y, nw, nh, (0.05, 0.05, 0.07, 1.0), alpha)
                return
            # bg 是 surf 尺寸，按节点静止位置取对应区域
            canvas.draw_bitmap(bg, x, y, nw, nh, alpha,
                               src=(node.x * s, node.y * s, nw * s, nh * s))

    def _draw_shadow(self, canvas: Canvas, x, y, nw, nh, radius, alpha):
        """圆角矩形黑影，向下偏移并略微外扩（对照 draw_shadow）。"""
        grow = 6.0
        canvas.fill_round_rect(x, y, nw + grow, nh + grow, radius + grow,
                               (0.0, 0.0, 0.0, 1.0), 0.38 * alpha)

    # ---------- 呈现 ----------

    def render_and_present(self, hwnd: int, scene: Scene, window_alpha: float):
        if self.render_frame(scene):
            self.present(hwnd, window_alpha)

    def present(self, hwnd: int, window_alpha: float):
        if self._dib is None or not self._dib.dc or not self._readback():
            return
        # 窗口级透明度（连接/断开淡出）：child layered 支持 LWA_ALPHA
        a = int(max(0.0, min(1.0, window_alpha)) * 255 + 0.5)
        if self._last_alpha != (hwnd, a):
            w.user32.SetLayeredWindowAttributes(hwnd, 0, a, w.LWA_ALPHA)
            self._last_alpha = (hwnd, a)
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
