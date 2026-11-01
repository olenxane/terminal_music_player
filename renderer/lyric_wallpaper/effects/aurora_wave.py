"""aurora_wave：频谱驱动的极光波带。

深色渐变底上叠几条半透明正弦波带，振幅分别跟随低/中/高频能量，
颜色取封面主色及其色相偏移。波带在 1/4 分辨率上绘制并模糊后放大，
逐帧开销很小。歌词为当前句 + 下一句两行。
"""
from __future__ import annotations

import io
import math
import sys

from PIL import Image, ImageDraw, ImageFilter

from .. import viz
from ..scene import Fill, Node, Scene
from ..state import LyricLine, Track
from . import ParamTy, Schema, merged_num, merged_str, parse_color
from ._lyric_pair import LyricCfg, LyricPair, schema_items

ID_DRAW = "aurora_draw"
DOWN = 4


class Params:
    def __init__(self):
        self.bg_top = [0.02, 0.03, 0.07, 1.0]
        self.bg_bottom = [0.05, 0.04, 0.10, 1.0]
        self.color = None            # None = 取封面主色
        self.bands = 4
        self.amplitude = 0.12
        self.thickness = 0.16
        self.speed = 0.25
        self.center_y = 0.38
        self.opacity = 0.75
        self.blur = 18.0
        self.lyric_y = 0.68


class AuroraWave:
    uses_audio = True

    def __init__(self):
        self.p = Params()
        self.lyr = LyricPair()
        self.w = 0.0
        self.h = 0.0
        self.accent = [0.45, 0.9, 0.75, 1.0]
        self.paused = False
        self.clock = 0.0
        self.flow = 1.0              # 0..1 流动系数，暂停时缓停
        self._bg_key = None
        self._bg: Image.Image | None = None
        self._ctx: Scene | None = None

    # ---------- 绘制 ----------

    def _background(self, W: int, H: int) -> Image.Image:
        key = (W, H, tuple(self.p.bg_top), tuple(self.p.bg_bottom))
        if key != self._bg_key:
            col = Image.new("RGBA", (1, 256))
            for y in range(256):
                col.putpixel((0, y), viz.rgba255(
                    viz.lerp_color(self.p.bg_top, self.p.bg_bottom, y / 255.0)))
            self._bg = col.resize((W, H), Image.BILINEAR)
            self._bg_key = key
        return self._bg

    def _band_colors(self):
        base = self.p.color or self.accent
        n = self.p.bands
        return [viz.shift_hue(base, (i - (n - 1) / 2.0) * 0.07)
                for i in range(n)]

    def _draw(self, r, frame, x0, y0, w, h, s, alpha):
        W, H = frame.size
        frame.alpha_composite(self._background(W, H))
        au = self._ctx.audio if self._ctx is not None else None
        levels = ([au.bass, au.mid, au.treble] if au else [0.0, 0.0, 0.0])
        energy = au.energy if au else 0.0
        pulse = au.pulse if au else 0.0

        sw, sh = max(8, W // DOWN), max(8, H // DOWN)
        layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        n = self.p.bands
        cols = self._band_colors()
        t = self.clock / 1000.0 * self.p.speed
        steps = 64
        for i in range(n):
            lv = levels[min(2, i * 3 // max(1, n))]
            amp = sh * self.p.amplitude * (0.35 + 1.4 * lv + 0.4 * pulse)
            thick = sh * self.p.thickness * (0.6 + 0.8 * energy)
            cy = sh * self.p.center_y + (i - (n - 1) / 2.0) * sh * 0.06
            ph = i * 1.7
            top, bot = [], []
            for k in range(steps + 1):
                x = sw * k / steps
                u = k / steps
                y = cy + amp * (math.sin(u * 5.0 + t * 2.0 + ph) * 0.6 +
                                math.sin(u * 11.0 - t * 1.3 + ph * 2.0) * 0.4)
                th = thick * (0.55 + 0.45 * math.sin(u * 3.0 + t + ph))
                top.append((x, y - th * 0.5))
                bot.append((x, y + th * 0.5))
            a = self.p.opacity * (0.45 + 0.4 * lv) * alpha
            ImageDraw.Draw(layer).polygon(top + bot[::-1],
                                          fill=viz.rgba255(cols[i], a))
        layer = layer.filter(ImageFilter.GaussianBlur(
            radius=max(1.0, self.p.blur * s / DOWN)))
        frame.alpha_composite(layer.resize((W, H), Image.BILINEAR))

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "aurora_wave"

    def params_schema(self) -> Schema:
        return Schema([
            ("background.top", ParamTy.Color, "#05070F"),
            ("background.bottom", ParamTy.Color, "#0C0A1A"),
            ("wave.color", ParamTy.Str, "auto"),
            ("wave.bands", ParamTy.Number, 4),
            ("wave.amplitude", ParamTy.Number, 0.12),
            ("wave.thickness", ParamTy.Number, 0.16),
            ("wave.speed", ParamTy.Number, 0.25),
            ("wave.center_y", ParamTy.Number, 0.38),
            ("wave.opacity", ParamTy.Number, 0.75),
            ("wave.blur", ParamTy.Number, 18),
            ("lyric.center_y", ParamTy.Number, 0.68),
        ] + schema_items(36))

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[aurora_wave] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        p = Params()
        p.bg_top = parse_color(txt("background.top")) or p.bg_top
        p.bg_bottom = parse_color(txt("background.bottom")) or p.bg_bottom
        wc = txt("wave.color")
        p.color = None if wc == "auto" else parse_color(wc)
        p.bands = int(clamp(num("wave.bands"), 1, 8))
        p.amplitude = clamp(num("wave.amplitude"), 0.0, 0.5)
        p.thickness = clamp(num("wave.thickness"), 0.02, 0.6)
        p.speed = clamp(num("wave.speed"), 0.0, 3.0)
        p.center_y = clamp(num("wave.center_y"), 0.1, 0.9)
        p.opacity = clamp(num("wave.opacity"), 0.0, 1.0)
        p.blur = clamp(num("wave.blur"), 0.0, 80.0)
        p.lyric_y = clamp(num("lyric.center_y"), 0.1, 0.95)
        self.p = p
        self.lyr.cfg = LyricCfg(merged)
        self._bg_key = None
        return True

    def _layout(self, ctx: Scene):
        ctx.set(ID_DRAW, Node.rect(Fill.DRAW, self._draw, 0.0, 0.0,
                                   self.w, self.h))
        top = self.h * self.p.lyric_y - self.lyr.height() / 2.0
        self.lyr.place(self.w * 0.08, top, self.w * 0.84)
        self.lyr.ensure_ghosts(ctx)

    def resize(self, ctx: Scene, w: float, h: float):
        self._ctx = ctx
        self.w, self.h = w, h
        self._layout(ctx)
        self.lyr.build(ctx, False)

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self._ctx = ctx
        img = None
        if cover:
            try:
                img = Image.open(io.BytesIO(cover)).convert("RGB")
            except Exception:
                img = None
        self.accent = viz.accent_from(img)
        self._layout(ctx)
        self.lyr.on_track(ctx, lyrics)

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass

    def on_pos(self, ctx: Scene, pos_ms: int):
        self.lyr.on_pos(ctx, pos_ms)

    def on_pause(self, ctx: Scene, paused: bool):
        self.paused = paused
        self.lyr.on_pause(ctx, paused)

    def on_disconnect(self, ctx: Scene):
        self.lyr.on_disconnect(ctx)
        self.paused = True

    def tick(self, ctx: Scene, dt_ms: float):
        self._ctx = ctx
        target = 0.0 if self.paused else 1.0
        self.flow += (target - self.flow) * (1.0 - math.exp(-dt_ms / 800.0))
        if self.flow < 0.002:
            self.flow = 0.0
        self.clock += dt_ms * self.flow
        ctx.continuous = self.flow > 0.0 and self.p.speed > 0.0
