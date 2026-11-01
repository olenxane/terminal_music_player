"""频谱可视化绘制：底部频谱条、环形频谱、颜色插值。

全部画在局部 RGBA 图层上再 alpha_composite，避免整帧遍历像素。
颜色按柱逐根插值，相邻柱色差很小，不会出现分离色块。
"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .audio import resample


def lerp_color(a, b, t: float):
    t = max(0.0, min(1.0, t))
    return [a[i] + (b[i] - a[i]) * t for i in range(4)]


def gradient_at(stops, t: float):
    """多段渐变取色；stops 为 [r,g,b,a] 0..1 列表。"""
    if len(stops) == 1:
        return stops[0]
    t = max(0.0, min(1.0, t)) * (len(stops) - 1)
    i = min(int(t), len(stops) - 2)
    return lerp_color(stops[i], stops[i + 1], t - i)


def accent_from(img: Image.Image | None):
    """从封面取主题色：缩略图里挑饱和度×亮度最高的像素，再提亮。"""
    import colorsys
    if img is None:
        return [0.55, 0.65, 1.0, 1.0]
    small = img.convert("RGB").resize((24, 24), Image.BILINEAR)
    best, best_score = (140, 160, 255), -1.0
    for r, g, b in small.getdata():
        h, s_, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if v < 0.2:
            continue
        score = s_ * (0.4 + v)
        if score > best_score:
            best, best_score = (r, g, b), score
    h, s_, v = colorsys.rgb_to_hsv(*(c / 255 for c in best))
    if best_score < 0.08:
        h, s_ = 0.62, 0.35
    r, g, b = colorsys.hsv_to_rgb(h, max(0.45, min(0.85, s_)), max(0.9, v))
    return [r, g, b, 1.0]


def shift_hue(c, dh: float):
    import colorsys
    h, s_, v = colorsys.rgb_to_hsv(c[0], c[1], c[2])
    r, g, b = colorsys.hsv_to_rgb((h + dh) % 1.0, s_, v)
    return [r, g, b, c[3]]


def glow_sprite(color, size: int = 256) -> Image.Image:
    """柔和径向光斑：中心不透明，边缘平滑到 0。"""
    m = Image.radial_gradient("L").resize((size, size), Image.BILINEAR)
    m = m.point(lambda p: int(255 * max(0.0, 1.0 - p / 180.0) ** 2))
    spr = Image.new("RGBA", (size, size), rgba255(color))
    spr.putalpha(m)
    return spr


def draw_glow(frame: Image.Image, sprite: Image.Image, cx: float, cy: float,
              rw: float, rh: float, alpha: float):
    if alpha <= 0.004 or rw < 2 or rh < 2:
        return
    a = sprite.getchannel("A").point(lambda p: int(p * min(1.0, alpha)))
    spr = sprite.copy()
    spr.putalpha(a)
    w_, h_ = int(rw * 2), int(rh * 2)
    big = spr.resize((w_, h_), Image.BILINEAR)
    paste_layer(frame, big, int(cx - rw), int(cy - rh))


def paste_layer(frame: Image.Image, layer: Image.Image, x: int, y: int):
    """alpha_composite 不接受负坐标/越界，这里先裁剪。"""
    W, H = frame.size
    lw, lh = layer.size
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + lw), min(H, y + lh)
    if x1 <= x0 or y1 <= y0:
        return
    if (x0, y0, x1, y1) != (x, y, x + lw, y + lh):
        layer = layer.crop((x0 - x, y0 - y, x1 - x, y1 - y))
    frame.alpha_composite(layer, (x0, y0))


def rgba255(c, alpha: float = 1.0):
    return (int(c[0] * 255), int(c[1] * 255), int(c[2] * 255),
            int(max(0.0, min(1.0, c[3] * alpha)) * 255))


def draw_bottom_bar(frame: Image.Image, bands: list[float], cfg, s: float):
    """屏幕底部横向频谱条，左右镜像，中间低频。"""
    if cfg.opacity <= 0.001 or max(bands, default=0.0) < 0.004:
        return
    W, H = frame.size
    bar_h = max(2, int(cfg.height * s))
    margin = int(cfg.bottom_margin * s)
    half = max(2, cfg.bars // 2)
    vals = resample(bands, half)
    vals = list(reversed(vals)) + vals if cfg.mirror else resample(bands, cfg.bars)
    n = len(vals)
    slot = W / n
    bw = max(1.0, slot * (1.0 - cfg.gap))
    layer = Image.new("RGBA", (W, bar_h + 2), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    # 半径须严格小于半宽，否则 Pillow 10.x rounded_rectangle 会抛 y1<y0
    radius = int(max(0.0, min(bw / 2.0 - 1.0, 4.0 * s)))
    for i, v in enumerate(vals):
        h = v * bar_h
        if h < 1.0:
            continue
        x0 = i * slot + (slot - bw) / 2.0
        t = abs(i - (n - 1) / 2.0) / max(1.0, (n - 1) / 2.0) if cfg.mirror else i / max(1, n - 1)
        c = lerp_color(cfg.color_low, cfg.color_high, t)
        a = cfg.opacity * (0.55 + 0.45 * v)
        box = (int(x0), int(bar_h - h), int(x0 + bw), bar_h + 1)
        if radius >= 1 and box[3] - box[1] > radius * 2 + 2:
            dr.rounded_rectangle(box, radius=radius, fill=rgba255(c, a))
        else:
            dr.rectangle(box, fill=rgba255(c, a))
    frame.alpha_composite(layer, (0, H - bar_h - margin - 1))


def draw_ring(layer: Image.Image, cx: float, cy: float, r_in: float,
              length: float, bands: list[float], count: int, width: float,
              stops, alpha: float, rotate: float = 0.0):
    """环形频谱：count 根放射线段，左右对称，长度随能量变化。"""
    half = max(2, count // 2)
    vals = resample(bands, half)
    vals = vals + list(reversed(vals))
    dr = ImageDraw.Draw(layer)
    n = len(vals)
    for i, v in enumerate(vals):
        ang = rotate + (i / n) * 2.0 * math.pi - math.pi / 2.0
        ca, sa = math.cos(ang), math.sin(ang)
        r1 = r_in + length * (0.06 + 0.94 * v)
        t = min(1.0, i / half) if i < half else (n - i) / half
        c = gradient_at(stops, 0.15 + 0.85 * v * 0.7 + t * 0.15)
        dr.line((cx + ca * r_in, cy + sa * r_in, cx + ca * r1, cy + sa * r1),
                fill=rgba255(c, alpha * (0.45 + 0.55 * v)), width=max(1, int(width)))
