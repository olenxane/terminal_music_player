"""默认封面：运行时生成黑胶唱片风格 PIL 图（对照 cover.rs）。

设计：径向深蓝紫渐变 + 黑胶同心纹 + 中心标签 + 高光。
失败路径（PIL 不可用）返回 None，渲染端用纯色兜底。
"""
from __future__ import annotations

import io
import math

_default_img = None
_default_bytes = None

S = 512


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def generate_cover_bytes() -> bytes:
    """生成默认封面 PNG 字节。"""
    try:
        from PIL import Image
    except ImportError:
        return b""
    im = Image.new("RGB", (S, S))
    px = im.load()
    c = S / 2.0
    for y in range(S):
        for x in range(S):
            dx = x - c
            dy = y - c
            r = math.sqrt(dx * dx + dy * dy) / c  # 0..~1.41
            theta = math.atan2(dy, dx)
            t = min(r * 0.85, 1.0)
            rr = _lerp(36.0, 14.0, t)
            gg = _lerp(38.0, 13.0, t)
            bb = _lerp(60.0, 24.0, t)
            if 0.20 < r < 0.92:
                groove = (math.sin(r * 160.0) * 0.5 + 0.5) * 8.0
                sector = (abs(math.sin(theta - 0.7)) ** 24.0 +
                          abs(math.sin(theta + 2.4)) ** 24.0)
                light = sector * 14.0 * (1.0 - r * 0.6)
                rr = rr * 0.55 + groove + light
                gg = gg * 0.55 + groove + light
                bb = bb * 0.6 + groove * 1.4 + light * 1.2
            if r <= 0.20:
                lt = r / 0.20
                rr = _lerp(196.0, 168.0, lt)
                gg = _lerp(60.0, 48.0, lt)
                bb = _lerp(80.0, 72.0, lt)
                if r < 0.035:
                    rr, gg, bb = 8.0, 8.0, 10.0
            vig = max(r - 0.75, 0.0) * 0.9
            k = 1.0 - min(vig, 0.7)
            px[x, y] = (int(max(0, min(255, rr * k))),
                        int(max(0, min(255, gg * k))),
                        int(max(0, min(255, bb * k))))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def default_bytes() -> bytes:
    """进程级缓存的默认封面 PNG 字节。"""
    global _default_bytes
    if _default_bytes is None:
        _default_bytes = generate_cover_bytes()
    return _default_bytes


def default_image():
    """进程级缓存的默认封面 PIL 图。"""
    global _default_img
    if _default_img is None:
        try:
            from PIL import Image
            _default_img = Image.open(io.BytesIO(default_bytes())).convert("RGB")
        except Exception:
            _default_img = None
    return _default_img
