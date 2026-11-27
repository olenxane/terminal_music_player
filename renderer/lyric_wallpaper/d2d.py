"""Direct2D 1.1 / DirectWrite 的纯 ctypes COM 绑定。

只声明渲染器用到的接口方法；vtable 下标按 d2d1.h / d2d1_1.h / dwrite.h 的声明顺序。
COM 方法按 (vtable 地址, 下标) 缓存成 WINFUNCTYPE，同类对象共享。
返回结构体的方法（GetSize 等）在 x64 上走隐藏指针，这里一律不用。
"""
from __future__ import annotations

import ctypes
from ctypes import (POINTER, Structure, WINFUNCTYPE, byref, c_float, c_int,
                    c_long, c_uint, c_ulong, c_ulonglong, c_ushort, c_ubyte,
                    c_void_p, c_wchar_p)

# ---------- 结构体 ----------


class GUID(Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort),
                ("Data4", c_ubyte * 8)]

    @classmethod
    def parse(cls, s: str) -> "GUID":
        h = s.replace("-", "")
        g = cls(int(h[0:8], 16), int(h[8:12], 16), int(h[12:16], 16))
        for i in range(8):
            g.Data4[i] = int(h[16 + i * 2:18 + i * 2], 16)
        return g


class COLOR_F(Structure):
    _fields_ = [("r", c_float), ("g", c_float), ("b", c_float), ("a", c_float)]


class POINT_2F(Structure):
    _fields_ = [("x", c_float), ("y", c_float)]


class RECT_F(Structure):
    _fields_ = [("left", c_float), ("top", c_float), ("right", c_float),
                ("bottom", c_float)]


class SIZE_U(Structure):
    _fields_ = [("width", c_uint), ("height", c_uint)]


class SIZE_F(Structure):
    _fields_ = [("width", c_float), ("height", c_float)]


class MATRIX_3X2_F(Structure):
    _fields_ = [("_11", c_float), ("_12", c_float), ("_21", c_float),
                ("_22", c_float), ("_31", c_float), ("_32", c_float)]


class ROUNDED_RECT(Structure):
    _fields_ = [("rect", RECT_F), ("radiusX", c_float), ("radiusY", c_float)]


class ELLIPSE(Structure):
    _fields_ = [("point", POINT_2F), ("radiusX", c_float), ("radiusY", c_float)]


class PIXEL_FORMAT(Structure):
    _fields_ = [("format", c_uint), ("alphaMode", c_uint)]


class RENDER_TARGET_PROPERTIES(Structure):
    _fields_ = [("type", c_uint), ("pixelFormat", PIXEL_FORMAT),
                ("dpiX", c_float), ("dpiY", c_float), ("usage", c_uint),
                ("minLevel", c_uint)]


class BITMAP_PROPERTIES(Structure):
    _fields_ = [("pixelFormat", PIXEL_FORMAT), ("dpiX", c_float),
                ("dpiY", c_float)]


class GRADIENT_STOP(Structure):
    _fields_ = [("position", c_float), ("color", COLOR_F)]


class RADIAL_GRADIENT_BRUSH_PROPERTIES(Structure):
    _fields_ = [("center", POINT_2F), ("gradientOriginOffset", POINT_2F),
                ("radiusX", c_float), ("radiusY", c_float)]


class LINEAR_GRADIENT_BRUSH_PROPERTIES(Structure):
    _fields_ = [("startPoint", POINT_2F), ("endPoint", POINT_2F)]


class FACTORY_OPTIONS(Structure):
    _fields_ = [("debugLevel", c_uint)]


class BITMAP_PROPERTIES1(Structure):
    _fields_ = [("pixelFormat", PIXEL_FORMAT), ("dpiX", c_float),
                ("dpiY", c_float), ("bitmapOptions", c_uint),
                ("colorContext", c_void_p)]


class DXGI_SAMPLE_DESC(Structure):
    _fields_ = [("Count", c_uint), ("Quality", c_uint)]


class D3D11_TEXTURE2D_DESC(Structure):
    _fields_ = [("Width", c_uint), ("Height", c_uint), ("MipLevels", c_uint),
                ("ArraySize", c_uint), ("Format", c_uint),
                ("SampleDesc", DXGI_SAMPLE_DESC), ("Usage", c_uint),
                ("BindFlags", c_uint), ("CPUAccessFlags", c_uint),
                ("MiscFlags", c_uint)]


class D3D11_MAPPED_SUBRESOURCE(Structure):
    _fields_ = [("pData", c_void_p), ("RowPitch", c_uint),
                ("DepthPitch", c_uint)]


class DWRITE_TEXT_METRICS(Structure):
    _fields_ = [("left", c_float), ("top", c_float), ("width", c_float),
                ("widthIncludingTrailingWhitespace", c_float),
                ("height", c_float), ("layoutWidth", c_float),
                ("layoutHeight", c_float), ("maxBidiReorderingDepth", c_uint),
                ("lineCount", c_uint)]


# ---------- 常量 ----------

IID_ID2D1Factory1 = GUID.parse("bb12d362-daee-4b9a-aa1d-14ba401cfa1f")
IID_ID2D1DeviceContext = GUID.parse("e8f7fe7a-191c-466d-ad95-975678bda998")
IID_IDWriteFactory = GUID.parse("b859ee5a-d838-4b5b-a2e8-1adc7d93db48")
IID_IDXGIDevice = GUID.parse("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
IID_IDXGISurface = GUID.parse("cafcb56c-6ac3-4889-bf47-9e23bbd260ec")
CLSID_D2D1GaussianBlur = GUID.parse("1feb6d69-2fe6-4ac9-8c58-1d7f93e7a6a5")
CLSID_D2D1ColorMatrix = GUID.parse("921f03d6-641c-47df-852d-b4bb6153ae11")
CLSID_D2D1Border = GUID.parse("2a2d49c0-4acf-43c7-8c6a-7c4a27874d27")

FACTORY_TYPE_SINGLE_THREADED = 0
DXGI_FORMAT_B8G8R8A8_UNORM = 87
ALPHA_MODE_PREMULTIPLIED = 1
BITMAP_OPTIONS_TARGET = 1
BITMAP_OPTIONS_CANNOT_DRAW = 2
DEVICE_CONTEXT_OPTIONS_NONE = 0

D3D_DRIVER_TYPE_HARDWARE = 1
D3D_DRIVER_TYPE_WARP = 5
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
D3D11_SDK_VERSION = 7
D3D11_USAGE_DEFAULT = 0
D3D11_USAGE_STAGING = 3
D3D11_BIND_RENDER_TARGET = 0x20
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
E_INVALIDARG = 0x80070057 - (1 << 32)
_FEATURE_LEVELS = (0xB100, 0xB000, 0xA100, 0xA000)
BITMAP_INTERPOLATION_LINEAR = 1
INTERPOLATION_LINEAR = 1
COMPOSITE_SOURCE_OVER = 0
ANTIALIAS_PER_PRIMITIVE = 0
TEXT_ANTIALIAS_GRAYSCALE = 2
GAMMA_2_2 = 0
EXTEND_CLAMP = 0
FIGURE_BEGIN_FILLED = 0
FIGURE_END_CLOSED = 1
FILL_MODE_WINDING = 1
DRAW_TEXT_OPTIONS_NONE = 0
DRAW_TEXT_OPTIONS_NO_SNAP = 1
BORDER_MODE_SOFT = 0
PROPERTY_TYPE_FLOAT = 5
PROPERTY_TYPE_ENUM = 11
PROPERTY_TYPE_MATRIX_5X4 = 17
GAUSSIANBLUR_PROP_STANDARD_DEVIATION = 0
GAUSSIANBLUR_PROP_BORDER_MODE = 2
BORDER_MODE_HARD = 1
COLORMATRIX_PROP_COLOR_MATRIX = 0
D2DERR_RECREATE_TARGET = 0x8899000C - (1 << 32)

DWRITE_FACTORY_TYPE_SHARED = 0
DWRITE_FONT_STYLE_NORMAL = 0
DWRITE_FONT_STRETCH_NORMAL = 5
DWRITE_TEXT_ALIGNMENT_LEADING = 0
DWRITE_TEXT_ALIGNMENT_CENTER = 2
DWRITE_PARAGRAPH_ALIGNMENT_CENTER = 2
DWRITE_WORD_WRAPPING_NO_WRAP = 1

_d2d1 = ctypes.WinDLL("d2d1")
_dwrite = ctypes.WinDLL("dwrite")
_d3d11 = ctypes.WinDLL("d3d11")
_d3d11.D3D11CreateDevice.argtypes = [c_void_p, c_uint, c_void_p, c_uint,
                                     POINTER(c_uint), c_uint, c_uint,
                                     POINTER(c_void_p), POINTER(c_uint),
                                     POINTER(c_void_p)]
_d3d11.D3D11CreateDevice.restype = c_long
_d2d1.D2D1CreateFactory.argtypes = [c_uint, POINTER(GUID),
                                    POINTER(FACTORY_OPTIONS),
                                    POINTER(c_void_p)]
_d2d1.D2D1CreateFactory.restype = c_long
_dwrite.DWriteCreateFactory.argtypes = [c_uint, POINTER(GUID),
                                        POINTER(c_void_p)]
_dwrite.DWriteCreateFactory.restype = c_long


def check(hr: int, what: str):
    if hr < 0:
        raise OSError(f"{what} 失败 hr=0x{hr & 0xFFFFFFFF:08X}")


# ---------- 3x2 仿射矩阵 ----------
# (m11, m12, m21, m22, dx, dy)，行向量右乘：x' = x*m11 + y*m21 + dx

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(a, b):
    """先做 a 再做 b。"""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4],
            a[4] * b[1] + a[5] * b[3] + b[5])


def mat_scale(sx: float, sy: float | None = None, cx: float = 0.0,
              cy: float = 0.0):
    sy = sx if sy is None else sy
    return (sx, 0.0, 0.0, sy, cx - sx * cx, cy - sy * cy)


def mat_rotate(deg: float, cx: float = 0.0, cy: float = 0.0):
    """y 轴向下，正角度为顺时针。"""
    import math
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (c, s, -s, c, cx - cx * c + cy * s, cy - cx * s - cy * c)


# ---------- COM 包装 ----------

_fn_cache: dict = {}


def _m(idx: int, restype, *argtypes):
    proto = WINFUNCTYPE(restype, c_void_p, *argtypes)

    def call(self, *args):
        key = (self.vt, idx, id(proto))
        f = _fn_cache.get(key)
        if f is None:
            f = proto(ctypes.cast(self.vt, POINTER(c_void_p))[idx])
            _fn_cache[key] = f
        return f(self.ptr, *args)
    return call


def _out(fn, what: str, *args) -> int:
    p = c_void_p()
    check(fn(*args, byref(p)), what)
    if not p.value:
        raise OSError(f"{what} 返回空指针")
    return p.value


class Unknown:
    __slots__ = ("ptr", "vt")

    _QueryInterface = _m(0, c_long, POINTER(GUID), POINTER(c_void_p))
    _Release = _m(2, c_ulong)

    def __init__(self, ptr: int):
        self.ptr = ptr
        self.vt = ctypes.cast(ptr, POINTER(c_void_p))[0]

    def query(self, iid: GUID, cls):
        p = c_void_p()
        if self._QueryInterface(byref(iid), byref(p)) < 0 or not p.value:
            return None
        return cls(p.value)

    def release(self):
        if self.ptr:
            self._Release()
            self.ptr = 0

    def __del__(self):
        try:
            self.release()
        except Exception:
            pass


class Brush(Unknown):
    __slots__ = ()
    SetOpacity = _m(4, None, c_float)
    SetTransform = _m(5, None, POINTER(MATRIX_3X2_F))


class BitmapBrush(Brush):
    __slots__ = ()

    def set_transform(self, m):
        self.SetTransform(byref(MATRIX_3X2_F(*m)))


class SolidBrush(Brush):
    __slots__ = ()
    _SetColor = _m(8, None, POINTER(COLOR_F))

    def set_color(self, r, g, b, a):
        self._SetColor(byref(COLOR_F(r, g, b, a)))


class RadialBrush(Brush):
    __slots__ = ()
    SetCenter = _m(8, None, POINT_2F)
    SetRadiusX = _m(10, None, c_float)
    SetRadiusY = _m(11, None, c_float)


class LinearBrush(Brush):
    __slots__ = ()
    SetStartPoint = _m(8, None, POINT_2F)
    SetEndPoint = _m(9, None, POINT_2F)


class Bitmap(Unknown):
    # owner 持有生成它的位图渲染目标，brush 是按需创建的位图画刷
    __slots__ = ("w", "h", "owner", "brush")

    def __init__(self, ptr: int, width: int = 0, height: int = 0):
        super().__init__(ptr)
        self.w = width
        self.h = height
        self.owner = None
        self.brush = None


class GeometrySink(Unknown):
    __slots__ = ()
    SetFillMode = _m(3, None, c_uint)
    BeginFigure = _m(5, None, POINT_2F, c_uint)
    AddLines = _m(6, None, POINTER(POINT_2F), c_uint)
    EndFigure = _m(8, None, c_uint)
    Close = _m(9, c_long)


class PathGeometry(Unknown):
    __slots__ = ()
    _Open = _m(17, c_long, POINTER(c_void_p))

    def open(self) -> GeometrySink:
        return GeometrySink(_out(self._Open, "PathGeometry.Open"))


class Effect(Unknown):
    __slots__ = ()
    _SetValue = _m(9, c_long, c_uint, c_uint, c_void_p, c_uint)
    SetInput = _m(14, None, c_uint, c_void_p, c_int)
    _GetOutput = _m(18, None, POINTER(c_void_p))

    def set_float(self, index: int, v: float):
        f = c_float(v)
        check(self._SetValue(index, PROPERTY_TYPE_FLOAT, byref(f), 4),
              "Effect.SetValue")

    def set_enum(self, index: int, v: int):
        u = c_uint(v)
        check(self._SetValue(index, PROPERTY_TYPE_ENUM, byref(u), 4),
              "Effect.SetValue")

    def set_matrix_5x4(self, index: int, values):
        arr = (c_float * 20)(*values)
        check(self._SetValue(index, PROPERTY_TYPE_MATRIX_5X4, arr, 80),
              "Effect.SetValue")

    def output(self) -> Unknown:
        p = c_void_p()
        self._GetOutput(byref(p))
        return Unknown(p.value)


class RenderTarget(Unknown):
    """ID2D1RenderTarget 公共部分，DC / Bitmap 渲染目标共用。"""
    __slots__ = ()
    _CreateBitmap = _m(4, c_long, SIZE_U, c_void_p, c_uint,
                       POINTER(BITMAP_PROPERTIES), POINTER(c_void_p))
    _CreateBitmapBrush = _m(7, c_long, c_void_p, c_void_p, c_void_p,
                            POINTER(c_void_p))
    _CreateSolidColorBrush = _m(8, c_long, POINTER(COLOR_F), c_void_p,
                                POINTER(c_void_p))
    _CreateGradientStopCollection = _m(9, c_long, POINTER(GRADIENT_STOP),
                                       c_uint, c_uint, c_uint,
                                       POINTER(c_void_p))
    _CreateLinearGradientBrush = _m(10, c_long,
                                    POINTER(LINEAR_GRADIENT_BRUSH_PROPERTIES),
                                    c_void_p, c_void_p, POINTER(c_void_p))
    _CreateRadialGradientBrush = _m(11, c_long,
                                    POINTER(RADIAL_GRADIENT_BRUSH_PROPERTIES),
                                    c_void_p, c_void_p, POINTER(c_void_p))
    _CreateCompatibleRenderTarget = _m(12, c_long, POINTER(SIZE_F),
                                       POINTER(SIZE_U), POINTER(PIXEL_FORMAT),
                                       c_uint, POINTER(c_void_p))
    DrawLine = _m(15, None, POINT_2F, POINT_2F, c_void_p, c_float, c_void_p)
    FillRectangle = _m(17, None, POINTER(RECT_F), c_void_p)
    FillRoundedRectangle = _m(19, None, POINTER(ROUNDED_RECT), c_void_p)
    DrawEllipse = _m(20, None, POINTER(ELLIPSE), c_void_p, c_float, c_void_p)
    FillEllipse = _m(21, None, POINTER(ELLIPSE), c_void_p)
    FillGeometry = _m(23, None, c_void_p, c_void_p, c_void_p)
    DrawBitmap = _m(26, None, c_void_p, POINTER(RECT_F), c_float, c_uint,
                    POINTER(RECT_F))
    DrawTextLayout = _m(28, None, POINT_2F, c_void_p, c_void_p, c_uint)
    SetTransform = _m(30, None, POINTER(MATRIX_3X2_F))
    SetAntialiasMode = _m(32, None, c_uint)
    SetTextAntialiasMode = _m(34, None, c_uint)
    PushAxisAlignedClip = _m(45, None, POINTER(RECT_F), c_uint)
    PopAxisAlignedClip = _m(46, None)
    Clear = _m(47, None, POINTER(COLOR_F))
    BeginDraw = _m(48, None)
    _EndDraw = _m(49, c_long, POINTER(c_ulonglong), POINTER(c_ulonglong))

    def end_draw(self) -> int:
        return self._EndDraw(None, None)

    def set_transform(self, m):
        self.SetTransform(byref(MATRIX_3X2_F(*m)))

    def create_bitmap(self, width: int, height: int, data, pitch: int) -> Bitmap:
        props = BITMAP_PROPERTIES(
            PIXEL_FORMAT(DXGI_FORMAT_B8G8R8A8_UNORM, ALPHA_MODE_PREMULTIPLIED),
            96.0, 96.0)
        return Bitmap(_out(self._CreateBitmap, "CreateBitmap",
                           SIZE_U(width, height), data, pitch, byref(props)),
                      width, height)

    def create_bitmap_brush(self, bmp: Bitmap) -> BitmapBrush:
        return BitmapBrush(_out(self._CreateBitmapBrush, "CreateBitmapBrush",
                                bmp.ptr, None, None))

    def create_solid_brush(self) -> SolidBrush:
        return SolidBrush(_out(self._CreateSolidColorBrush,
                               "CreateSolidColorBrush",
                               byref(COLOR_F(1, 1, 1, 1)), None))

    def _stops(self, stops) -> Unknown:
        arr = (GRADIENT_STOP * len(stops))(
            *[GRADIENT_STOP(p, COLOR_F(*c)) for p, c in stops])
        return Unknown(_out(self._CreateGradientStopCollection,
                            "CreateGradientStopCollection",
                            arr, len(stops), GAMMA_2_2, EXTEND_CLAMP))

    def create_radial_brush(self, stops) -> RadialBrush:
        coll = self._stops(stops)
        props = RADIAL_GRADIENT_BRUSH_PROPERTIES(
            POINT_2F(0, 0), POINT_2F(0, 0), 1.0, 1.0)
        try:
            return RadialBrush(_out(self._CreateRadialGradientBrush,
                                    "CreateRadialGradientBrush",
                                    byref(props), None, coll.ptr))
        finally:
            coll.release()

    def create_linear_brush(self, stops) -> LinearBrush:
        coll = self._stops(stops)
        props = LINEAR_GRADIENT_BRUSH_PROPERTIES(POINT_2F(0, 0),
                                                 POINT_2F(0, 1))
        try:
            return LinearBrush(_out(self._CreateLinearGradientBrush,
                                    "CreateLinearGradientBrush",
                                    byref(props), None, coll.ptr))
        finally:
            coll.release()

    def create_compatible(self, width: int, height: int) -> "BitmapRenderTarget":
        fmt = PIXEL_FORMAT(DXGI_FORMAT_B8G8R8A8_UNORM, ALPHA_MODE_PREMULTIPLIED)
        rt = BitmapRenderTarget(_out(
            self._CreateCompatibleRenderTarget, "CreateCompatibleRenderTarget",
            byref(SIZE_F(width, height)), byref(SIZE_U(width, height)),
            byref(fmt), 0))
        rt.w, rt.h = width, height
        return rt


class BitmapRenderTarget(RenderTarget):
    __slots__ = ("w", "h")
    _GetBitmap = _m(57, c_long, POINTER(c_void_p))

    def __init__(self, ptr: int):
        super().__init__(ptr)
        self.w = self.h = 0

    def bitmap(self) -> Bitmap:
        return Bitmap(_out(self._GetBitmap, "GetBitmap"), self.w, self.h)


class DeviceContext(RenderTarget):
    """ID2D1DeviceContext；主目标由 D2D 设备创建，离屏目标经 QI 取得。"""
    __slots__ = ()
    _CreateBitmapFromDxgiSurface = _m(62, c_long, c_void_p,
                                      POINTER(BITMAP_PROPERTIES1),
                                      POINTER(c_void_p))
    _CreateEffect = _m(63, c_long, POINTER(GUID), POINTER(c_void_p))
    SetTarget = _m(74, None, c_void_p)
    _DrawImage = _m(83, None, c_void_p, POINTER(POINT_2F), POINTER(RECT_F),
                    c_uint, c_uint)

    def target_from_surface(self, surface: Unknown, width: int,
                            height: int) -> Bitmap:
        props = BITMAP_PROPERTIES1(
            PIXEL_FORMAT(DXGI_FORMAT_B8G8R8A8_UNORM, ALPHA_MODE_PREMULTIPLIED),
            96.0, 96.0, BITMAP_OPTIONS_TARGET | BITMAP_OPTIONS_CANNOT_DRAW,
            None)
        return Bitmap(_out(self._CreateBitmapFromDxgiSurface,
                           "CreateBitmapFromDxgiSurface", surface.ptr,
                           byref(props)), width, height)

    def create_effect(self, clsid: GUID) -> Effect:
        return Effect(_out(self._CreateEffect, "CreateEffect", byref(clsid)))

    def draw_image(self, image: Unknown, dx: float = 0.0, dy: float = 0.0,
                   src: RECT_F | None = None):
        off = POINT_2F(dx, dy)
        self._DrawImage(image.ptr, byref(off),
                        byref(src) if src is not None else None,
                        INTERPOLATION_LINEAR, COMPOSITE_SOURCE_OVER)


class D2DDevice(Unknown):
    __slots__ = ()
    _CreateDeviceContext = _m(4, c_long, c_uint, POINTER(c_void_p))

    def create_context(self) -> DeviceContext:
        return DeviceContext(_out(self._CreateDeviceContext,
                                  "CreateDeviceContext",
                                  DEVICE_CONTEXT_OPTIONS_NONE))


class D3DDevice(Unknown):
    __slots__ = ()
    _CreateTexture2D = _m(5, c_long, POINTER(D3D11_TEXTURE2D_DESC), c_void_p,
                          POINTER(c_void_p))

    def create_texture(self, width: int, height: int,
                       staging: bool) -> Unknown:
        desc = D3D11_TEXTURE2D_DESC(
            width, height, 1, 1, DXGI_FORMAT_B8G8R8A8_UNORM,
            DXGI_SAMPLE_DESC(1, 0),
            D3D11_USAGE_STAGING if staging else D3D11_USAGE_DEFAULT,
            0 if staging else D3D11_BIND_RENDER_TARGET,
            D3D11_CPU_ACCESS_READ if staging else 0, 0)
        return Unknown(_out(self._CreateTexture2D, "CreateTexture2D",
                            byref(desc), None))


class D3DContext(Unknown):
    __slots__ = ()
    _Map = _m(14, c_long, c_void_p, c_uint, c_uint, c_uint,
              POINTER(D3D11_MAPPED_SUBRESOURCE))
    _Unmap = _m(15, None, c_void_p, c_uint)
    _CopyResource = _m(47, None, c_void_p, c_void_p)

    def copy(self, dst: Unknown, src: Unknown):
        self._CopyResource(dst.ptr, src.ptr)

    def map_read(self, res: Unknown) -> tuple[int, D3D11_MAPPED_SUBRESOURCE]:
        m = D3D11_MAPPED_SUBRESOURCE()
        hr = self._Map(res.ptr, 0, D3D11_MAP_READ, 0, byref(m))
        return hr, m

    def unmap(self, res: Unknown):
        self._Unmap(res.ptr, 0)


def create_d3d_device(hardware: bool) -> tuple[D3DDevice, D3DContext]:
    """硬件失败时由调用方改用 WARP；旧运行时不认 11_1 时去掉它重试。"""
    driver = D3D_DRIVER_TYPE_HARDWARE if hardware else D3D_DRIVER_TYPE_WARP
    for levels in (_FEATURE_LEVELS, _FEATURE_LEVELS[1:]):
        arr = (c_uint * len(levels))(*levels)
        dev, ctx = c_void_p(), c_void_p()
        hr = _d3d11.D3D11CreateDevice(None, driver, None,
                                      D3D11_CREATE_DEVICE_BGRA_SUPPORT, arr,
                                      len(levels), D3D11_SDK_VERSION,
                                      byref(dev), None, byref(ctx))
        if hr != E_INVALIDARG:
            break
    check(hr, "D3D11CreateDevice")
    return D3DDevice(dev.value), D3DContext(ctx.value)


class Factory(Unknown):
    __slots__ = ()
    _CreatePathGeometry = _m(10, c_long, POINTER(c_void_p))
    _CreateDevice = _m(17, c_long, c_void_p, POINTER(c_void_p))

    @classmethod
    def create(cls) -> "Factory":
        p = c_void_p()
        check(_d2d1.D2D1CreateFactory(FACTORY_TYPE_SINGLE_THREADED,
                                      byref(IID_ID2D1Factory1),
                                      byref(FACTORY_OPTIONS(0)), byref(p)),
              "D2D1CreateFactory")
        return cls(p.value)

    def create_device(self, d3d: D3DDevice) -> D2DDevice:
        dxgi = d3d.query(IID_IDXGIDevice, Unknown)
        if dxgi is None:
            raise OSError("QueryInterface(IDXGIDevice) 失败")
        try:
            return D2DDevice(_out(self._CreateDevice, "CreateDevice",
                                  dxgi.ptr))
        finally:
            dxgi.release()

    def create_path(self) -> PathGeometry:
        return PathGeometry(_out(self._CreatePathGeometry,
                                 "CreatePathGeometry"))


# ---------- DirectWrite ----------


class TextFormat(Unknown):
    __slots__ = ()
    SetTextAlignment = _m(3, c_long, c_uint)
    SetParagraphAlignment = _m(4, c_long, c_uint)
    SetWordWrapping = _m(5, c_long, c_uint)


class DWRITE_TEXT_RANGE(Structure):
    _fields_ = [("startPosition", c_uint), ("length", c_uint)]


class TextLayout(Unknown):
    __slots__ = ()
    _SetDrawingEffect = _m(38, c_long, c_void_p, DWRITE_TEXT_RANGE)
    _GetMetrics = _m(60, c_long, POINTER(DWRITE_TEXT_METRICS))

    def set_brush(self, brush: Brush, start: int, length: int):
        """给一段文字指定画刷；start/length 按 UTF-16 码元计。"""
        check(self._SetDrawingEffect(brush.ptr,
                                     DWRITE_TEXT_RANGE(start, length)),
              "TextLayout.SetDrawingEffect")

    def metrics(self) -> DWRITE_TEXT_METRICS:
        m = DWRITE_TEXT_METRICS()
        check(self._GetMetrics(byref(m)), "TextLayout.GetMetrics")
        return m


class DWriteFactory(Unknown):
    __slots__ = ()
    _CreateTextFormat = _m(15, c_long, c_wchar_p, c_void_p, c_uint, c_uint,
                           c_uint, c_float, c_wchar_p, POINTER(c_void_p))
    _CreateTextLayout = _m(18, c_long, c_wchar_p, c_uint, c_void_p, c_float,
                           c_float, POINTER(c_void_p))

    @classmethod
    def create(cls) -> "DWriteFactory":
        p = c_void_p()
        check(_dwrite.DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED,
                                          byref(IID_IDWriteFactory), byref(p)),
              "DWriteCreateFactory")
        return cls(p.value)

    def create_format(self, family: str, size: float, weight: int) -> TextFormat:
        return TextFormat(_out(self._CreateTextFormat, "CreateTextFormat",
                               family, None, weight, DWRITE_FONT_STYLE_NORMAL,
                               DWRITE_FONT_STRETCH_NORMAL, size, "zh-cn"))

    def create_layout(self, text: str, fmt: TextFormat, max_w: float,
                      max_h: float) -> TextLayout:
        n = len(text.encode("utf-16-le")) // 2
        return TextLayout(_out(self._CreateTextLayout, "CreateTextLayout",
                               text, n, fmt.ptr, max_w, max_h))
