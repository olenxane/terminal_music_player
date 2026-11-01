"""vinyl_spectrum：频谱驱动的黑胶场景。

模糊封面背景上居中一张旋转黑胶，封面作圆形标签；唱片外圈是环形频谱，
低频命中节拍时唱片轻微放大、外圈扩散一道光环。下方当前句 + 下一句
交叉淡入淡出。暂停时唱片缓停，频谱自然回落。
"""
from __future__ import annotations

import io
import math
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .. import viz
from ..scene import Fill, Node, Scene
from ..state import LyricLine, Track
from . import (ParamTy, Schema, merged_bool, merged_num, merged_str,
               parse_color)
from ._lyric_pair import LyricCfg, LyricPair, schema_items

ID_BG = "bg"
ID_DRAW = "vinyl_draw"
ROT_STEPS = 180


class Params:
    def __init__(self):
        self.blur_sigma = 60.0
        self.brightness = 0.42
        self.saturation = 1.2
        self.vignette = 0.45
        self.disc_size = 0.36
        self.center_y = 0.42
        self.label_ratio = 0.62
        self.rpm = 12.0
        self.beat_zoom = 0.035
        self.ring_bars = 120
        self.ring_length = 0.32
        self.ring_width = 4.0
        self.ring_opacity = 0.9
        self.ring_color = None       # None = 取封面主色
        self.ripple = True
        self.lyric_gap = 0.07


class VinylSpectrum:
    uses_audio = True

    def __init__(self):
        self.p = Params()
        self.lyr = LyricPair()
        self.w = 0.0
        self.h = 0.0
        self.cover: bytes | None = None
        self.cover_img: Image.Image | None = None
        self.accent = [0.55, 0.65, 1.0, 1.0]
        self.paused = False
        self.angle = 0.0
        self.spin = 1.0           # 0..1 转速系数，暂停时缓停
        self.ripples: list[float] = []
        self._last_beat = 0
        self._disc_key = None
        self._disc: Image.Image | None = None
        self._rot_cache: dict[int, Image.Image] = {}
        self._ctx: Scene | None = None

    # ---------- 唱片 ----------

    def _disc_px(self, s: float) -> int:
        return max(32, int(min(self.w, self.h) * self.p.disc_size * s))

    def _build_disc(self, size: int) -> Image.Image:
        """黑胶本体 + 同心纹 + 圆形封面标签，一次生成后只做旋转。"""
        disc = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        dr = ImageDraw.Draw(disc)
        dr.ellipse((0, 0, size - 1, size - 1), fill=(12, 12, 15, 255))
        c = size / 2.0
        label_r = c * self.p.label_ratio
        step = max(2.0, size / 160.0)
        r = c - step
        k = 0
        while r > label_r + step:
            g = 26 + (k % 3) * 5
            dr.ellipse((c - r, c - r, c + r, c + r),
                       outline=(g, g, g + 4, 255), width=1)
            r -= step
            k += 1
        # 斜向高光，旋转时形成扫光
        hl = Image.new("L", (size, size), 0)
        hd = ImageDraw.Draw(hl)
        hd.pieslice((0, 0, size - 1, size - 1), -62, -32, fill=34)
        hd.pieslice((0, 0, size - 1, size - 1), 118, 148, fill=22)
        hl = hl.filter(ImageFilter.GaussianBlur(radius=size * 0.035))
        white = Image.new("RGBA", (size, size), (255, 255, 255, 0))
        white.putalpha(hl)
        disc.alpha_composite(white)
        lp = int(label_r * 2)
        src = self.cover_img
        if src is not None:
            sw, sh = src.size
            side = min(sw, sh)
            src = src.crop(((sw - side) // 2, (sh - side) // 2,
                            (sw - side) // 2 + side, (sh - side) // 2 + side))
            label = src.resize((lp, lp), Image.LANCZOS).convert("RGBA")
        else:
            label = Image.new("RGBA", (lp, lp), viz.rgba255(self.accent))
        mask = Image.new("L", (lp * 4, lp * 4), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, lp * 4 - 1, lp * 4 - 1), fill=255)
        label.putalpha(mask.resize((lp, lp), Image.LANCZOS))
        off = int(c - lp / 2)
        disc.alpha_composite(label, (off, off))
        hole = max(3, int(size * 0.018))
        dr = ImageDraw.Draw(disc)
        dr.ellipse((c - hole, c - hole, c + hole, c + hole),
                   fill=(10, 10, 12, 255))
        # 外缘 4x 超采样抗锯齿
        edge = Image.new("L", (size * 4, size * 4), 0)
        ImageDraw.Draw(edge).ellipse((2, 2, size * 4 - 3, size * 4 - 3),
                                     fill=255)
        a = disc.getchannel("A")
        disc.putalpha(ImageChops.multiply(a, edge.resize((size, size),
                                                         Image.LANCZOS)))
        return disc

    def _rotated_disc(self, size: int) -> Image.Image:
        key = (id(self.cover), size, tuple(self.accent))
        if key != self._disc_key:
            self._disc_key = key
            self._disc = self._build_disc(size)
            self._rot_cache.clear()
        step = int(self.angle / (360.0 / ROT_STEPS)) % ROT_STEPS
        img = self._rot_cache.get(step)
        if img is None:
            img = self._disc.rotate(-step * 360.0 / ROT_STEPS,
                                    Image.BICUBIC)
            if len(self._rot_cache) >= ROT_STEPS:
                self._rot_cache.clear()
            self._rot_cache[step] = img
        return img

    # ---------- 绘制 ----------

    def _draw(self, r, frame, x0, y0, w, h, s, alpha):
        au = self._ctx.audio if self._ctx is not None else None
        bands = au.bands if au else []
        bass = au.bass if au else 0.0
        pulse = au.pulse if au else 0.0
        W, H = frame.size
        cx, cy = W / 2.0, H * self.p.center_y
        size = self._disc_px(s)
        base_r = size / 2.0
        zoom = 1.0 + self.p.beat_zoom * (0.6 * pulse + 0.4 * bass)
        ring_col = self.p.ring_color or self.accent
        stops = [viz.shift_hue(ring_col, -0.06),
                 ring_col,
                 viz.lerp_color(ring_col, [1, 1, 1, 1], 0.55)]

        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if self.p.ripple:
            dr = ImageDraw.Draw(layer)
            for age in self.ripples:
                t = age / 900.0
                rr = base_r * (1.02 + 0.55 * t)
                a = (1.0 - t) ** 2 * 0.45 * alpha
                dr.ellipse((cx - rr, cy - rr, cx + rr, cy + rr),
                           outline=viz.rgba255(ring_col, a),
                           width=max(1, int(3 * s * (1.0 - t) + 1)))
        if bands:
            viz.draw_ring(layer, cx, cy, base_r * zoom * 1.04,
                          base_r * self.p.ring_length, bands,
                          self.p.ring_bars, self.p.ring_width * s, stops,
                          self.p.ring_opacity * alpha,
                          rotate=math.radians(self.angle * 0.15))
        frame.alpha_composite(layer)

        disc = self._rotated_disc(size)
        if abs(zoom - 1.0) > 0.003:
            zs = max(8, int(size * zoom))
            disc = disc.resize((zs, zs), Image.BILINEAR)
        dw = disc.size[0]
        # 投影
        sh_r = dw / 2.0
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).ellipse(
            (cx - sh_r, cy - sh_r + 10 * s, cx + sh_r, cy + sh_r + 10 * s),
            fill=(0, 0, 0, int(90 * alpha)))
        frame.alpha_composite(shadow)
        if alpha < 0.999:
            a = disc.getchannel("A").point(lambda v: int(v * alpha))
            disc = disc.copy()
            disc.putalpha(a)
        viz.paste_layer(frame, disc, int(cx - dw / 2), int(cy - dw / 2))

    # ---------- 歌词 ----------

    def _place_lyrics(self):
        disc_r = min(self.w, self.h) * self.p.disc_size / 2.0
        ring = disc_r * (1.04 + self.p.ring_length)
        y = self.h * self.p.center_y + ring + self.h * self.p.lyric_gap
        self.lyr.place(self.w * 0.08, y, self.w * 0.84)

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "vinyl_spectrum"

    def params_schema(self) -> Schema:
        return Schema([
            ("background.blur_radius", ParamTy.Number, 60),
            ("background.brightness", ParamTy.Number, 0.42),
            ("background.saturation", ParamTy.Number, 1.2),
            ("background.vignette", ParamTy.Number, 0.45),
            ("disc.size", ParamTy.Number, 0.36),
            ("disc.center_y", ParamTy.Number, 0.42),
            ("disc.label_ratio", ParamTy.Number, 0.62),
            ("disc.rpm", ParamTy.Number, 12),
            ("disc.beat_zoom", ParamTy.Number, 0.035),
            ("ring.bars", ParamTy.Number, 120),
            ("ring.length", ParamTy.Number, 0.32),
            ("ring.width", ParamTy.Number, 4),
            ("ring.opacity", ParamTy.Number, 0.9),
            ("ring.color", ParamTy.Str, "auto"),
            ("ring.ripple", ParamTy.Bool, True),
            ("lyric.gap", ParamTy.Number, 0.07),
        ] + schema_items(34))

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[vinyl_spectrum] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        p = Params()
        p.blur_sigma = clamp(num("background.blur_radius"), 0.0, 250.0)
        p.brightness = clamp(num("background.brightness"), 0.0, 2.0)
        p.saturation = clamp(num("background.saturation"), 0.0, 2.0)
        p.vignette = clamp(num("background.vignette"), 0.0, 1.0)
        p.disc_size = clamp(num("disc.size"), 0.1, 0.8)
        p.center_y = clamp(num("disc.center_y"), 0.2, 0.8)
        p.label_ratio = clamp(num("disc.label_ratio"), 0.2, 0.95)
        p.rpm = clamp(num("disc.rpm"), 0.0, 60.0)
        p.beat_zoom = clamp(num("disc.beat_zoom"), 0.0, 0.2)
        p.ring_bars = int(clamp(num("ring.bars"), 16, 360))
        p.ring_length = clamp(num("ring.length"), 0.0, 1.5)
        p.ring_width = clamp(num("ring.width"), 1.0, 20.0)
        p.ring_opacity = clamp(num("ring.opacity"), 0.0, 1.0)
        rc = txt("ring.color")
        p.ring_color = None if rc == "auto" else parse_color(rc)
        p.ripple = merged_bool(merged, "ring.ripple")
        p.lyric_gap = clamp(num("lyric.gap"), 0.0, 0.5)
        self.p = p
        self.lyr.cfg = LyricCfg(merged)
        self._disc_key = None
        return True

    def _layout_static(self, ctx: Scene):
        w, h = self.w, self.h
        if self.cover:
            ctx.set(ID_BG, Node.rect(
                Fill.IMAGE_BLURRED,
                {"bytes": self.cover, "sigma": self.p.blur_sigma,
                 "brightness": self.p.brightness,
                 "saturation": self.p.saturation,
                 "vignette": self.p.vignette},
                0.0, 0.0, w, h))
        else:
            ctx.set(ID_BG, Node.rect(Fill.COLOR, [0.05, 0.05, 0.07, 1.0],
                                     0.0, 0.0, w, h))
        ctx.set(ID_DRAW, Node.rect(Fill.DRAW, self._draw, 0.0, 0.0, w, h))
        self._place_lyrics()
        self.lyr.ensure_ghosts(ctx)

    def resize(self, ctx: Scene, w: float, h: float):
        self._ctx = ctx
        self.w, self.h = w, h
        self._layout_static(ctx)
        self.lyr.build(ctx, False)

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self._ctx = ctx
        self.cover = cover
        self.cover_img = None
        if cover:
            try:
                self.cover_img = Image.open(io.BytesIO(cover)).convert("RGB")
            except Exception:
                self.cover_img = None
        self.accent = viz.accent_from(self.cover_img)
        self._layout_static(ctx)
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
        self.spin += (target - self.spin) * (1.0 - math.exp(-dt_ms / 600.0))
        if self.spin < 0.002:
            self.spin = 0.0
        self.angle = (self.angle + self.p.rpm * 6.0 * dt_ms / 1000.0
                      * self.spin) % 360.0
        au = ctx.audio
        if au is not None and au.beat_count != self._last_beat:
            self._last_beat = au.beat_count
            if self.p.ripple and not self.paused:
                self.ripples.append(0.0)
        self.ripples = [a + dt_ms for a in self.ripples if a + dt_ms < 900.0][-4:]
        ctx.continuous = (self.spin > 0.0 and self.p.rpm > 0.0) or bool(self.ripples)
