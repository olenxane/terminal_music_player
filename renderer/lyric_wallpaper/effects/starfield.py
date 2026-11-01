"""starfield：随节奏穿梭的星空。

星点从画面中心向外飞散，飞行速度随整体能量提升、节拍时短暂冲刺，
冲刺时星点拉出拖尾。中心有一团取封面主色的星云，亮度随低频起伏。
歌词为当前句 + 下一句两行。暂停时星空缓慢减速到漂浮。
"""
from __future__ import annotations

import io
import math
import random
import sys

from PIL import Image, ImageDraw

from .. import viz
from ..scene import Fill, Node, Scene
from ..state import LyricLine, Track
from . import ParamTy, Schema, merged_num, merged_str, parse_color
from ._lyric_pair import LyricCfg, LyricPair, schema_items

ID_DRAW = "star_draw"
DEPTH = 1000.0
NEAR = 40.0
# 最远处 |x|=1 的星点投影到距中心 0.35 个长边，近处飞出屏幕
FOCAL = 0.35 * DEPTH


class Params:
    def __init__(self):
        self.bg_color = [0.02, 0.025, 0.06, 1.0]
        self.count = 260
        self.speed = 0.25
        self.boost = 2.5
        self.star_size = 2.4
        self.trail = 0.8
        self.nebula = 0.45
        self.nebula_color = None     # None = 取封面主色
        self.idle_speed = 0.05
        self.lyric_y = 0.5


class _Star:
    __slots__ = ("x", "y", "z", "pz")

    def __init__(self, rng: random.Random, z: float):
        self.x = rng.uniform(-1.0, 1.0)
        self.y = rng.uniform(-1.0, 1.0)
        self.z = z
        self.pz = z


class Starfield:
    uses_audio = True

    def __init__(self):
        self.p = Params()
        self.lyr = LyricPair()
        self.w = 0.0
        self.h = 0.0
        self.accent = [0.55, 0.65, 1.0, 1.0]
        self.paused = False
        self.rng = random.Random(7)
        self.stars: list[_Star] = []
        self.vel = 0.0
        self._glow_key = None
        self._glow: Image.Image | None = None
        self._ctx: Scene | None = None

    def _reset_stars(self):
        self.stars = [_Star(self.rng, self.rng.uniform(NEAR, DEPTH))
                      for _ in range(self.p.count)]

    # ---------- 绘制 ----------

    def _draw(self, r, frame, x0, y0, w, h, s, alpha):
        W, H = frame.size
        bg = Image.new("RGBA", (W, H), viz.rgba255(self.p.bg_color, alpha))
        frame.alpha_composite(bg)
        au = self._ctx.audio if self._ctx is not None else None
        bass = au.bass if au else 0.0
        cx, cy = W / 2.0, H / 2.0

        if self.p.nebula > 0.0:
            col = self.p.nebula_color or self.accent
            key = tuple(col)
            if key != self._glow_key:
                self._glow = viz.glow_sprite(col)
                self._glow_key = key
            rad = min(W, H) * (0.42 + 0.08 * bass)
            viz.draw_glow(frame, self._glow, cx, cy, rad * 1.5, rad,
                          self.p.nebula * (0.55 + 0.45 * bass) * alpha)

        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dr = ImageDraw.Draw(layer)
        f = max(W, H) * FOCAL
        streak = self.p.trail * min(1.0, self.vel / max(0.001, self.p.speed * 3))
        for st in self.stars:
            k = f / st.z
            sx, sy = cx + st.x * k, cy + st.y * k
            if not (0 <= sx < W and 0 <= sy < H):
                continue
            near = 1.0 - st.z / DEPTH
            a = alpha * min(1.0, near * 1.3)
            size = max(1.0, self.p.star_size * s * (0.3 + near * 1.2))
            c = viz.lerp_color([0.75, 0.8, 1.0, 1.0], [1, 1, 1, 1], near)
            fill = viz.rgba255(c, a)
            if streak > 0.05:
                pk = f / max(NEAR, st.pz)
                tx = cx + st.x * pk
                ty = cy + st.y * pk
                ex = sx + (tx - sx) * streak
                ey = sy + (ty - sy) * streak
                dr.line((ex, ey, sx, sy), fill=fill, width=max(1, int(size)))
            rr = size / 2.0
            dr.ellipse((sx - rr, sy - rr, sx + rr, sy + rr), fill=fill)
        frame.alpha_composite(layer)

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "starfield"

    def params_schema(self) -> Schema:
        return Schema([
            ("background.color", ParamTy.Color, "#05060F"),
            ("background.nebula", ParamTy.Number, 0.45),
            ("background.nebula_color", ParamTy.Str, "auto"),
            ("stars.count", ParamTy.Number, 260),
            ("stars.speed", ParamTy.Number, 0.25),
            ("stars.boost", ParamTy.Number, 2.5),
            ("stars.size", ParamTy.Number, 2.4),
            ("stars.trail", ParamTy.Number, 0.8),
            ("stars.idle_speed", ParamTy.Number, 0.05),
            ("lyric.center_y", ParamTy.Number, 0.5),
        ] + schema_items(38))

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[starfield] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        p = Params()
        p.bg_color = parse_color(txt("background.color")) or p.bg_color
        p.nebula = clamp(num("background.nebula"), 0.0, 1.0)
        nc = txt("background.nebula_color")
        p.nebula_color = None if nc == "auto" else parse_color(nc)
        p.count = int(clamp(num("stars.count"), 20, 1500))
        p.speed = clamp(num("stars.speed"), 0.0, 3.0)
        p.boost = clamp(num("stars.boost"), 0.0, 10.0)
        p.star_size = clamp(num("stars.size"), 0.5, 10.0)
        p.trail = clamp(num("stars.trail"), 0.0, 1.0)
        p.idle_speed = clamp(num("stars.idle_speed"), 0.0, 1.0)
        p.lyric_y = clamp(num("lyric.center_y"), 0.1, 0.95)
        count_changed = p.count != self.p.count or not self.stars
        self.p = p
        self.lyr.cfg = LyricCfg(merged)
        if count_changed:
            self._reset_stars()
        return True

    def _layout(self, ctx: Scene):
        ctx.set(ID_DRAW, Node.rect(Fill.DRAW, self._draw, 0.0, 0.0,
                                   self.w, self.h))
        top = self.h * self.p.lyric_y - self.lyr.height() / 2.0
        self.lyr.place(self.w * 0.1, top, self.w * 0.8)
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
        au = ctx.audio
        energy = au.energy if au else 0.0
        pulse = au.pulse if au else 0.0
        if self.paused:
            target = self.p.idle_speed
        else:
            target = self.p.speed * (1.0 + 2.0 * energy + self.p.boost * pulse)
        self.vel += (target - self.vel) * (1.0 - math.exp(-dt_ms / 250.0))
        dz = self.vel * dt_ms
        # 屏幕宽高比下的可见边界，按 x/z 判断是否已飞出画面
        lim_x = self.w / 2.0 / max(1.0, max(self.w, self.h) * FOCAL)
        lim_y = self.h / 2.0 / max(1.0, max(self.w, self.h) * FOCAL)
        for st in self.stars:
            st.pz = st.z
            st.z -= dz
            if (st.z < NEAR or abs(st.x) / st.z > lim_x or
                    abs(st.y) / st.z > lim_y):
                st.x = self.rng.uniform(-1.0, 1.0)
                st.y = self.rng.uniform(-1.0, 1.0)
                st.z = st.pz = DEPTH
        ctx.continuous = self.vel > 0.001
