"""stack_flip：歌词块散布堆叠 + 顶点旋转沉淀。

每唱到一句就生成一张歌词卡片，卡片绕上方一角从倾斜状态甩入，
回弹后以小角度落在堆叠区里离最近几张卡最远的位置。旧卡片逐层变暗，
超过 max_cards 的淡出移除。seek 或倒退时整堆淡出重新开始。
背景为模糊封面。卡片全部在一个 DRAW 节点里绘制，静止后不再逐帧重画。
"""
from __future__ import annotations

import math
import random
import sys

from ..anim import Ease, eval_ease
from ..scene import Fill, Node, Scene, TextAlign
from ..state import LyricLine, Track, line_index_at
from . import (ParamTy, Schema, merged_bool, merged_num, merged_str,
               parse_color)

ID_BG = "bg"
ID_DRAW = "stack_draw"


class Params:
    def __init__(self):
        self.blur_sigma = 48.0
        self.brightness = 0.5
        self.saturation = 1.1
        self.vignette = 0.4
        self.max_cards = 6
        self.area = (0.1, 0.16, 0.8, 0.66)
        self.max_width = 0.5
        self.max_tilt = 9.0
        self.flip_deg = 80.0
        self.flip_ms = 700.0
        self.fade_ms = 500.0
        self.dim_step = 0.16
        self.bg = [1.0, 1.0, 1.0, 0.12]
        self.cur_bg = [1.0, 1.0, 1.0, 0.22]
        self.radius = 14.0
        self.shadow = True
        self.font_family = ""
        self.font_size = 34.0
        self.color = [1.0, 1.0, 1.0, 1.0]
        self.weight = 700
        self.advance_ms = 0
        self.paused_opacity = 0.6
        self.empty_text = "纯音乐 · 请欣赏"


def _text_units(text: str) -> float:
    """按字宽估算文本长度，单位为字号；CJK 记 1，其余记 0.56。"""
    return sum(1.0 if ord(c) >= 0x2E80 else 0.56 for c in text)


class _Card:
    __slots__ = ("text", "cx", "cy", "w", "h", "fs", "tilt", "side",
                 "age", "dim", "dim_target", "leaving", "leave_age")

    def __init__(self, text, cx, cy, w, h, fs, tilt, side):
        self.text = text
        self.cx, self.cy = cx, cy          # 落定后的中心，逻辑像素
        self.w, self.h = w, h
        self.fs = fs
        self.tilt = tilt                   # 落定角度，度
        self.side = side                   # +1 绕左上角甩入，-1 绕右上角
        self.age = 0.0
        self.dim = 1.0
        self.dim_target = 1.0
        self.leaving = False
        self.leave_age = 0.0


class StackFlip:
    def __init__(self):
        self.p = Params()
        self.w = 0.0
        self.h = 0.0
        self.lyrics: list[LyricLine] = []
        self.track = Track()
        self.cover: bytes | None = None
        self.cards: list[_Card] = []
        self.idx = -2
        self.paused = False
        self.rng = random.Random(1)

    # ---------- 卡片生成与布局 ----------

    def _text_for(self, idx: int) -> str:
        if not self.lyrics:
            return self.p.empty_text
        if idx < 0:
            return self.track.title.strip()
        return self.lyrics[idx].text.strip()

    def _spawn(self, text: str):
        p = self.p
        if not text:
            return
        max_w = self.w * p.max_width
        units = max(1.0, _text_units(text))
        fs = min(p.font_size, (max_w - p.font_size * 1.6) / units)
        fs = max(10.0, fs)
        cw = units * fs + p.font_size * 1.6
        ch = fs * 2.1
        ax, ay, aw, ah = (p.area[0] * self.w, p.area[1] * self.h,
                          p.area[2] * self.w, p.area[3] * self.h)
        lo_x, hi_x = ax + cw / 2, ax + aw - cw / 2
        lo_y, hi_y = ay + ch / 2, ay + ah - ch / 2
        if hi_x < lo_x:
            lo_x = hi_x = ax + aw / 2
        if hi_y < lo_y:
            lo_y = hi_y = ay + ah / 2
        recent = [c for c in self.cards if not c.leaving][-3:]
        best, best_d = None, -1.0
        for _ in range(14):
            x = self.rng.uniform(lo_x, hi_x)
            y = self.rng.uniform(lo_y, hi_y)
            if not recent:
                best = (x, y)
                break
            d = min(math.hypot((x - c.cx) / (c.w + cw) * 2,
                               (y - c.cy) / (c.h + ch) * 2) for c in recent)
            if d > best_d:
                best, best_d = (x, y), d
        tilt = self.rng.uniform(-p.max_tilt, p.max_tilt)
        side = 1 if self.rng.random() < 0.5 else -1
        self.cards.append(_Card(text, best[0], best[1], cw, ch, fs, tilt, side))
        self._restack()

    def _restack(self):
        live = [c for c in self.cards if not c.leaving]
        excess = len(live) - self.p.max_cards
        for c in live[:max(0, excess)]:
            c.leaving = True
        live = [c for c in self.cards if not c.leaving]
        n = len(live)
        for i, c in enumerate(live):
            depth = n - 1 - i
            c.dim_target = max(0.15, 1.0 - depth * self.p.dim_step)

    def _clear_pile(self):
        for c in self.cards:
            c.leaving = True

    # ---------- 绘制 ----------

    def _draw_card(self, canvas, c: _Card, cx: float, cy: float, ang: float,
                   op: float, s: float, is_top: bool):
        """以 (cx, cy) 为中心、ang 度绘制一张卡片，坐标为 surf 像素。"""
        p = self.p
        cw, ch = max(4.0, c.w * s), max(4.0, c.h * s)
        x, y = cx - cw / 2.0, cy - ch / 2.0
        rad = p.radius * s
        pushed = canvas.push_scale_rotate(1.0, ang, cx, cy)
        if p.shadow:
            # 多层外扩圆角矩形近似柔和投影
            black = (0.0, 0.0, 0.0, 1.0)
            dy = 6 * s
            for grow, a in ((8.0, 0.10), (4.0, 0.14), (0.0, 0.18)):
                g = grow * s
                canvas.fill_round_rect(x - g, y + dy - g, cw + g * 2,
                                       ch + g * 2, rad + g, black, a * op)
        canvas.fill_round_rect(x, y, cw, ch, rad,
                               p.cur_bg if is_top else p.bg, op)
        canvas.draw_text(c.text, x, y, cw, ch, c.fs * s, p.font_family,
                         p.weight, p.color, op, TextAlign.Center)
        if pushed:
            canvas.pop()

    def _pose(self, c: _Card) -> tuple[float, float, float, float]:
        """当前 (中心 x, 中心 y, 角度, 不透明度)，逻辑像素。"""
        p = self.p
        t = min(1.0, c.age / p.flip_ms)
        e = eval_ease(Ease.OutBack, t)
        ang = c.tilt + c.side * p.flip_deg * (1.0 - e)
        op = min(1.0, t / 0.35) * c.dim
        if c.leaving:
            op *= max(0.0, 1.0 - c.leave_age / p.fade_ms)
        # 绕上方一角旋转：pivot 为落定姿态下的卡片上角
        a0 = math.radians(c.tilt)
        hx, hy = -c.side * c.w / 2.0, -c.h / 2.0
        px = c.cx + hx * math.cos(a0) - hy * math.sin(a0)
        py = c.cy + hx * math.sin(a0) + hy * math.cos(a0)
        d = math.radians(ang - c.tilt)
        vx, vy = c.cx - px, c.cy - py
        cx = px + vx * math.cos(d) - vy * math.sin(d)
        cy = py + vx * math.sin(d) + vy * math.cos(d)
        return cx, cy, ang, op

    def _draw(self, r, canvas, x0, y0, w, h, s, alpha):
        if not self.cards:
            return
        dim = self.p.paused_opacity if self.paused else 1.0
        live = [c for c in self.cards if not c.leaving]
        top = live[-1] if live else None
        for c in self.cards:
            cx, cy, ang, op = self._pose(c)
            op *= alpha * dim
            if op <= 0.004:
                continue
            self._draw_card(canvas, c, cx * s, cy * s, ang, op, s, c is top)

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "stack_flip"

    def params_schema(self) -> Schema:
        return Schema([
            ("background.blur_radius", ParamTy.Number, 48),
            ("background.brightness", ParamTy.Number, 0.5),
            ("background.saturation", ParamTy.Number, 1.1),
            ("background.vignette", ParamTy.Number, 0.4),
            ("card.max_cards", ParamTy.Number, 6),
            ("card.area_x", ParamTy.Number, 0.1),
            ("card.area_y", ParamTy.Number, 0.16),
            ("card.area_w", ParamTy.Number, 0.8),
            ("card.area_h", ParamTy.Number, 0.66),
            ("card.max_width", ParamTy.Number, 0.5),
            ("card.max_tilt", ParamTy.Number, 9),
            ("card.flip_deg", ParamTy.Number, 80),
            ("card.flip_ms", ParamTy.Number, 700),
            ("card.fade_ms", ParamTy.Number, 500),
            ("card.dim_step", ParamTy.Number, 0.16),
            ("card.bg", ParamTy.Color, "#FFFFFF1F"),
            ("card.cur_bg", ParamTy.Color, "#FFFFFF38"),
            ("card.radius", ParamTy.Number, 14),
            ("card.shadow", ParamTy.Bool, True),
            ("lyric.font_family", ParamTy.Str, "auto"),
            ("lyric.font_size", ParamTy.Number, 34),
            ("lyric.color", ParamTy.Color, "#FFFFFF"),
            ("lyric.weight", ParamTy.Number, 700),
            ("lyric.advance_ms", ParamTy.Number, 0),
            ("lyric.paused_opacity", ParamTy.Number, 0.6),
            ("lyric.empty_text", ParamTy.Str, "纯音乐 · 请欣赏"),
        ])

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[stack_flip] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        p = Params()
        p.blur_sigma = clamp(num("background.blur_radius"), 0.0, 250.0)
        p.brightness = clamp(num("background.brightness"), 0.0, 2.0)
        p.saturation = clamp(num("background.saturation"), 0.0, 2.0)
        p.vignette = clamp(num("background.vignette"), 0.0, 1.0)
        p.max_cards = int(clamp(num("card.max_cards"), 1, 20))
        ax = clamp(num("card.area_x"), 0.0, 0.9)
        ay = clamp(num("card.area_y"), 0.0, 0.9)
        p.area = (ax, ay, clamp(num("card.area_w"), 0.1, 1.0 - ax),
                  clamp(num("card.area_h"), 0.1, 1.0 - ay))
        p.max_width = clamp(num("card.max_width"), 0.15, 1.0)
        p.max_tilt = clamp(num("card.max_tilt"), 0.0, 45.0)
        p.flip_deg = clamp(num("card.flip_deg"), 0.0, 180.0)
        p.flip_ms = clamp(num("card.flip_ms"), 50.0, 3000.0)
        p.fade_ms = clamp(num("card.fade_ms"), 50.0, 3000.0)
        p.dim_step = clamp(num("card.dim_step"), 0.0, 0.5)
        p.bg = parse_color(txt("card.bg")) or p.bg
        p.cur_bg = parse_color(txt("card.cur_bg")) or p.cur_bg
        p.radius = clamp(num("card.radius"), 0.0, 60.0)
        p.shadow = merged_bool(merged, "card.shadow")
        f = txt("lyric.font_family")
        p.font_family = "" if f == "auto" else f
        p.font_size = clamp(num("lyric.font_size"), 8.0, 120.0)
        p.color = parse_color(txt("lyric.color")) or p.color
        p.weight = int(clamp(num("lyric.weight"), 100, 900))
        p.advance_ms = int(clamp(num("lyric.advance_ms"), 0.0, 2000.0))
        p.paused_opacity = clamp(num("lyric.paused_opacity"), 0.0, 1.0)
        p.empty_text = txt("lyric.empty_text")
        self.p = p
        self._rebuild_pile()
        return True

    def _rebuild_pile(self):
        """参数或尺寸变化后按当前句重新排一张，避免旧卡片尺寸错位。"""
        if self.w <= 0:
            return
        self.cards.clear()
        if self.idx > -2:
            self._spawn(self._text_for(self.idx))
            for c in self.cards:
                c.age = self.p.flip_ms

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

    def resize(self, ctx: Scene, w: float, h: float):
        resized = (w, h) != (self.w, self.h)
        self.w, self.h = w, h
        self._layout_static(ctx)
        if resized:
            self._rebuild_pile()

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self.track = track
        self.lyrics = list(lyrics)
        self.cover = cover
        self.rng = random.Random(hash(track.title) & 0xFFFF)
        self._layout_static(ctx)
        self._clear_pile()
        self.idx = line_index_at(self.lyrics, 0)
        self._spawn(self._text_for(self.idx))

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass

    def on_pos(self, ctx: Scene, pos_ms: int):
        if not self.lyrics:
            return
        idx = line_index_at(self.lyrics, pos_ms + self.p.advance_ms)
        if idx == self.idx:
            return
        if idx < self.idx or idx > self.idx + 1:
            self._clear_pile()
        self.idx = idx
        self._spawn(self._text_for(idx))

    def on_pause(self, ctx: Scene, paused: bool):
        self.paused = paused

    def on_disconnect(self, ctx: Scene):
        self._clear_pile()

    def tick(self, ctx: Scene, dt_ms: float):
        moving = False
        k = 1.0 - math.exp(-dt_ms / 300.0)
        for c in self.cards:
            if c.age < self.p.flip_ms:
                moving = True
            c.age += dt_ms
            if abs(c.dim - c.dim_target) > 0.003:
                c.dim += (c.dim_target - c.dim) * k
                moving = True
            else:
                c.dim = c.dim_target
            if c.leaving:
                c.leave_age += dt_ms
                moving = True
        self.cards = [c for c in self.cards
                      if not (c.leaving and c.leave_age >= self.p.fade_ms)]
        ctx.continuous = moving
