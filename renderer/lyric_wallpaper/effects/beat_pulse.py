"""beat_pulse：纯歌词节奏动效。

当前句逐字弹出，弹出时刻按本句时长均分；刚弹出的字带主题色余温，
低频命中节拍时整句轻跳并整体闪一下主题色。上一句上浮淡出，
下一句以小字预览在下方。背景是深色底加两团跟随封面主色的光斑，
亮度随低频起伏。整个画面由一个 DRAW 节点逐帧绘制。
"""
from __future__ import annotations

import io
import math
import re
import sys

from PIL import Image

from .. import viz
from ..anim import Ease, eval_ease
from ..render import _tint
from ..scene import Fill, Node, Scene, TextAlign, TextSpec
from ..state import LyricLine, Track, line_index_at
from . import (ParamTy, Schema, merged_bool, merged_num, merged_str,
               parse_color)

ID_BG = "bg"
ID_DRAW = "beat_draw"
_TOKEN = re.compile(r"[A-Za-z0-9'’\-]+|\s+|.")
HEAT_MS = 520.0
NEXT_FADE_MS = 420.0


class Params:
    def __init__(self):
        self.bg_color = [0.043, 0.043, 0.07, 1.0]
        self.glow = 0.55
        self.glow_size = 0.75
        self.font_family = ""
        self.font_size = 64.0
        self.color = [1.0, 1.0, 1.0, 1.0]
        self.accent = None          # None = 取封面主色
        self.weight = 700
        self.center_y = 0.48
        self.max_width = 0.8
        self.letter_spacing = 0.06
        self.line_gap = 1.3
        self.pop_ms = 260.0
        self.reveal_ratio = 0.6
        self.max_reveal_ms = 2500.0
        self.rise = 0.35
        self.beat_scale = 0.06
        self.exit_ms = 450.0
        self.show_next = True
        self.next_opacity = 0.38
        self.next_scale = 0.5
        self.advance_ms = 0
        self.paused_opacity = 0.6
        self.empty_text = "纯音乐 · 请欣赏"


class _Glyph:
    __slots__ = ("ch", "x", "cy", "t", "left")

    def __init__(self, ch, x, cy, t, left):
        self.ch = ch
        self.x = x          # 墨迹左缘
        self.cy = cy        # 行中心
        self.t = t          # 弹出时刻 ms；空格为 None
        self.left = left    # tile 内墨迹左偏移


class _Laid:
    """一句歌词按当前字号/缩放排好的字形表。"""
    __slots__ = ("key", "glyphs", "cx", "cy", "bottom", "t_last")

    def __init__(self, key, glyphs, cx, cy, bottom, t_last):
        self.key = key
        self.glyphs = glyphs
        self.cx = cx
        self.cy = cy
        self.bottom = bottom
        self.t_last = t_last


class BeatPulse:
    uses_audio = True

    def __init__(self):
        self.p = Params()
        self.w = 0.0
        self.h = 0.0
        self.lyrics: list[LyricLine] = []
        self.track = Track()
        self.accent = [0.55, 0.65, 1.0, 1.0]
        self.cur_idx = -2
        self.pos_ms = 0
        self.paused = False
        self.clock = 0.0
        self.next_since = 0.0
        self.exits: list[tuple[_Laid, float]] = []
        self._laid: _Laid | None = None
        self._metrics: dict = {}
        self._glow_key = None
        self._glows: tuple = ()
        self._ctx: Scene | None = None

    # ---------- 歌词时序 ----------

    def _line_info(self, idx: int) -> tuple[str, int, int]:
        """(文本, 开始 ms, 时长 ms)；idx<0 用曲名做开场。"""
        lyr = self.lyrics
        if idx < 0:
            text = self.track.title if lyr else self.p.empty_text
            first = lyr[0].time_ms if lyr else 4000
            return text, 0, max(600, first)
        text = lyr[idx].text.strip()
        start = lyr[idx].time_ms
        end = lyr[idx + 1].time_ms if idx + 1 < len(lyr) else start + 4000
        return text, start, max(300, end - start)

    def _next_text(self) -> str:
        i = self.cur_idx + 1
        if 0 <= i < len(self.lyrics):
            return self.lyrics[i].text.strip()
        return ""

    # ---------- 排版 ----------

    def _glyph_tile(self, r, ch: str, fs: float, color):
        spec = TextSpec(ch, fs, self.p.font_family, color, TextAlign.Left,
                        self.p.weight)
        return r.layouter.raster(spec, fs * 1.7, fs * 1.5)

    def _metric(self, r, ch: str, fs: float):
        key = (ch, int(fs * 10))
        m = self._metrics.get(key)
        if m is not None:
            return m
        if ch.isspace():
            m = (0, fs * 0.3)
        else:
            tile = self._glyph_tile(r, ch, fs, self.p.color)
            box = tile.getchannel("A").getbbox() if tile is not None else None
            m = (box[0], box[2] - box[0]) if box else (0, fs * 0.3)
        if len(self._metrics) > 2000:
            self._metrics.clear()
        self._metrics[key] = m
        return m

    def _layout(self, r, s: float) -> _Laid | None:
        text, start, dur = self._line_info(self.cur_idx)
        fs = self.p.font_size * s
        key = (self.cur_idx, text, int(fs * 10), int(self.w * s))
        if self._laid is not None and self._laid.key == key:
            return self._laid
        W, H = self.w * s, self.h * s
        max_w = W * self.p.max_width
        sp = fs * self.p.letter_spacing
        rows: list[list] = [[]]
        widths = [0.0]

        def push(ch):
            left, adv = self._metric(r, ch, fs)
            rows[-1].append((ch, left, adv))
            widths[-1] += adv + sp

        for tok in _TOKEN.findall(text):
            if tok.isspace():
                if rows[-1]:
                    push(" ")
                continue
            tw = sum(self._metric(r, c, fs)[1] + sp for c in tok)
            if rows[-1] and widths[-1] + tw > max_w:
                rows.append([])
                widths.append(0.0)
            for c in tok:
                if rows[-1] and widths[-1] + self._metric(r, c, fs)[1] > max_w:
                    rows.append([])
                    widths.append(0.0)
                push(c)
        while rows and not rows[-1]:
            rows.pop()
            widths.pop()
        if not rows:
            self._laid = _Laid(key, [], W / 2, H * self.p.center_y,
                               H * self.p.center_y, start)
            return self._laid

        n_chars = sum(1 for row in rows for c in row if not c[0].isspace())
        span = min(dur * self.p.reveal_ratio, self.p.max_reveal_ms)
        row_h = fs * self.p.line_gap
        top = H * self.p.center_y - row_h * len(rows) / 2.0
        glyphs = []
        k = 0
        t_last = start
        for ri, row in enumerate(rows):
            while row and row[-1][0].isspace():
                widths[ri] -= row[-1][2] + sp
                row.pop()
            x = (W - (widths[ri] - sp)) / 2.0
            cy = top + row_h * (ri + 0.5)
            for ch, left, adv in row:
                if ch.isspace():
                    t = None
                else:
                    t = start + span * k / max(1, n_chars)
                    t_last = t
                    k += 1
                glyphs.append(_Glyph(ch, x, cy, t, left))
                x += adv + sp
        self._laid = _Laid(key, glyphs, W / 2.0, H * self.p.center_y,
                           top + row_h * len(rows), t_last)
        return self._laid

    # ---------- 绘制 ----------

    def _draw_glyph(self, r, frame, g: _Glyph, fs, gx, gy, sc, a, heat):
        if a <= 0.004:
            return
        tile = self._glyph_tile(r, g.ch, fs, self.p.color)
        if tile is None:
            return
        hot = self._glyph_tile(r, g.ch, fs, self.accent) if heat > 0.01 else None
        tw, th = tile.size
        if abs(sc - 1.0) > 0.01:
            nw, nh = max(1, int(tw * sc)), max(1, int(th * sc))
            tile = tile.resize((nw, nh), Image.BILINEAR)
            if hot is not None:
                hot = hot.resize((nw, nh), Image.BILINEAR)
        else:
            nw, nh = tw, th
        _, adv = self._metric(r, g.ch, fs)
        px = int(gx - (g.left + adv / 2.0) * sc)
        py = int(gy - nh / 2.0)
        r._paste_with_alpha(frame, _tint(tile, 0, 0, 0), px,
                            int(py + 2 * fs / 64.0), 0.4 * a)
        r._paste_with_alpha(frame, tile, px, py, a)
        if hot is not None:
            r._paste_with_alpha(frame, hot, px, py, a * heat)

    def _glyph_center(self, r, g: _Glyph, fs):
        _, adv = self._metric(r, g.ch, fs)
        return g.x + adv / 2.0, g.cy, adv

    def _ensure_glows(self, s: float):
        size = max(32, int(self.h * s * self.p.glow_size))
        key = (tuple(self.accent), size)
        if key == self._glow_key:
            return
        self._glow_key = key
        a = viz.glow_sprite(self.accent, 256).resize((size, size),
                                                     Image.BILINEAR)
        b = viz.glow_sprite(viz.shift_hue(self.accent, 0.12), 256).resize(
            (size, size), Image.BILINEAR)
        self._glows = (a, b)

    def _draw_glows(self, frame, s, alpha):
        if self.p.glow <= 0.001 or not self._glows:
            return
        au = self._ctx.audio if self._ctx is not None else None
        bass = au.bass if au else 0.0
        pulse = au.pulse if au else 0.0
        level = self.p.glow * (0.32 + 0.68 * bass) + 0.3 * pulse
        level = min(1.0, level) * alpha * self._dim()
        W, H = frame.size
        c = self.clock
        spots = ((0.30 + 0.05 * math.sin(c * 0.00021),
                  0.42 + 0.06 * math.cos(c * 0.00017)),
                 (0.70 + 0.05 * math.cos(c * 0.00019),
                  0.60 + 0.05 * math.sin(c * 0.00023)))
        for spr, (fx, fy) in zip(self._glows, spots):
            m = spr.getchannel("A").point(lambda v: int(v * level))
            layer = spr.copy()
            layer.putalpha(m)
            sw_, sh_ = layer.size
            viz.paste_layer(frame, layer, int(W * fx - sw_ / 2),
                            int(H * fy - sh_ / 2))

    def _dim(self) -> float:
        return self.p.paused_opacity if self.paused else 1.0

    def _draw(self, r, frame, x0, y0, w, h, s, alpha):
        self._ensure_glows(s)
        self._draw_glows(frame, s, alpha)
        fs = self.p.font_size * s
        au = self._ctx.audio if self._ctx is not None else None
        pulse = au.pulse if au else 0.0
        dim = self._dim() * alpha
        t_now = self.pos_ms + self.p.advance_ms

        for laid, t0 in self.exits:
            e = min(1.0, (self.clock - t0) / self.p.exit_ms)
            ee = eval_ease(Ease.OutCubic, e)
            a = (1.0 - e) ** 3 * dim
            for g in laid.glyphs:
                if g.t is None:
                    continue
                gx, gy, _ = self._glyph_center(r, g, fs)
                self._draw_glyph(r, frame, g, fs, gx,
                                 gy - ee * fs * 0.9, 1.0 - 0.12 * ee, a, 0.0)

        laid = self._layout(r, s)
        if laid is None:
            return
        line_sc = 1.0 + pulse * self.p.beat_scale
        for g in laid.glyphs:
            if g.t is None:
                continue
            dt = t_now - g.t
            p = max(0.0, min(1.0, dt / self.p.pop_ms))
            if p <= 0.0:
                continue
            sc = eval_ease(Ease.OutBack, p) * line_sc
            a = min(1.0, p * 1.8) * dim
            rise = (1.0 - eval_ease(Ease.OutCubic, p)) * self.p.rise * fs
            heat = max(0.0, min(1.0, 1.0 - (dt - self.p.pop_ms * 0.4) / HEAT_MS))
            heat = max(heat, pulse * 0.22)
            gx, gy, _ = self._glyph_center(r, g, fs)
            gx = laid.cx + (gx - laid.cx) * line_sc
            gy = laid.cy + (gy - laid.cy) * line_sc + rise
            self._draw_glyph(r, frame, g, fs, gx, gy, sc, a, heat)

        if self.p.show_next:
            nt = self._next_text()
            if nt:
                k = min(1.0, (self.clock - self.next_since) / NEXT_FADE_MS)
                nfs = fs * self.p.next_scale
                spec = TextSpec(nt, nfs, self.p.font_family, self.p.color,
                                TextAlign.Center, 400)
                bw, bh = frame.size[0] * self.p.max_width, nfs * 1.8
                tile = r.layouter.raster(spec, bw, bh)
                if tile is not None:
                    ty = laid.bottom + fs * 0.35 + (1.0 - k) * nfs * 0.6
                    r._paste_with_alpha(frame, tile,
                                        int((frame.size[0] - bw) / 2),
                                        int(ty), self.p.next_opacity * k * dim)

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "beat_pulse"

    def params_schema(self) -> Schema:
        return Schema([
            ("background.color", ParamTy.Color, "#0B0B12"),
            ("background.glow", ParamTy.Number, 0.55),
            ("background.glow_size", ParamTy.Number, 0.75),
            ("lyric.font_family", ParamTy.Str, "auto"),
            ("lyric.font_size", ParamTy.Number, 64),
            ("lyric.color", ParamTy.Color, "#FFFFFF"),
            ("lyric.accent_color", ParamTy.Str, "auto"),
            ("lyric.weight", ParamTy.Number, 700),
            ("lyric.center_y", ParamTy.Number, 0.48),
            ("lyric.max_width", ParamTy.Number, 0.8),
            ("lyric.letter_spacing", ParamTy.Number, 0.06),
            ("lyric.line_gap", ParamTy.Number, 1.3),
            ("lyric.pop_ms", ParamTy.Number, 260),
            ("lyric.reveal_ratio", ParamTy.Number, 0.6),
            ("lyric.max_reveal_ms", ParamTy.Number, 2500),
            ("lyric.rise", ParamTy.Number, 0.35),
            ("lyric.beat_scale", ParamTy.Number, 0.06),
            ("lyric.exit_ms", ParamTy.Number, 450),
            ("lyric.show_next", ParamTy.Bool, True),
            ("lyric.next_opacity", ParamTy.Number, 0.38),
            ("lyric.next_scale", ParamTy.Number, 0.5),
            ("lyric.advance_ms", ParamTy.Number, 0),
            ("lyric.paused_opacity", ParamTy.Number, 0.6),
            ("lyric.empty_text", ParamTy.Str, "纯音乐 · 请欣赏"),
        ])

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[beat_pulse] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        p = Params()
        p.bg_color = parse_color(txt("background.color")) or p.bg_color
        p.glow = clamp(num("background.glow"), 0.0, 1.0)
        p.glow_size = clamp(num("background.glow_size"), 0.1, 2.0)
        f = txt("lyric.font_family")
        p.font_family = "" if f == "auto" else f
        p.font_size = clamp(num("lyric.font_size"), 12.0, 200.0)
        p.color = parse_color(txt("lyric.color")) or p.color
        acc = txt("lyric.accent_color")
        p.accent = None if acc == "auto" else parse_color(acc)
        p.weight = int(clamp(num("lyric.weight"), 100, 900))
        p.center_y = clamp(num("lyric.center_y"), 0.1, 0.9)
        p.max_width = clamp(num("lyric.max_width"), 0.2, 1.0)
        p.letter_spacing = clamp(num("lyric.letter_spacing"), -0.2, 1.0)
        p.line_gap = clamp(num("lyric.line_gap"), 0.8, 3.0)
        p.pop_ms = clamp(num("lyric.pop_ms"), 40.0, 2000.0)
        p.reveal_ratio = clamp(num("lyric.reveal_ratio"), 0.0, 1.0)
        p.max_reveal_ms = clamp(num("lyric.max_reveal_ms"), 0.0, 10000.0)
        p.rise = clamp(num("lyric.rise"), 0.0, 2.0)
        p.beat_scale = clamp(num("lyric.beat_scale"), 0.0, 0.3)
        p.exit_ms = clamp(num("lyric.exit_ms"), 50.0, 3000.0)
        p.show_next = merged_bool(merged, "lyric.show_next")
        p.next_opacity = clamp(num("lyric.next_opacity"), 0.0, 1.0)
        p.next_scale = clamp(num("lyric.next_scale"), 0.2, 1.0)
        p.advance_ms = int(clamp(num("lyric.advance_ms"), 0.0, 2000.0))
        p.paused_opacity = clamp(num("lyric.paused_opacity"), 0.0, 1.0)
        p.empty_text = txt("lyric.empty_text")
        self.p = p
        self._laid = None
        self._metrics.clear()
        self._apply_accent(None)
        return True

    def _apply_accent(self, cover_img):
        if self.p.accent is not None:
            self.accent = list(self.p.accent)
        elif cover_img is not None:
            self.accent = viz.accent_from(cover_img)

    def resize(self, ctx: Scene, w: float, h: float):
        self._ctx = ctx
        self.w, self.h = w, h
        ctx.set(ID_BG, Node.rect(Fill.COLOR, self.p.bg_color, 0.0, 0.0, w, h))
        ctx.set(ID_DRAW, Node.rect(Fill.DRAW, self._draw, 0.0, 0.0, w, h))
        self._laid = None

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self._ctx = ctx
        self.track = track.clone()
        self.lyrics = list(lyrics)
        img = None
        if cover:
            try:
                img = Image.open(io.BytesIO(cover)).convert("RGB")
            except Exception:
                img = None
        self._apply_accent(img)
        if self._laid is not None and self._laid.glyphs:
            self.exits = [(self._laid, self.clock)]
        self.cur_idx = -2
        self._laid = None
        self.next_since = self.clock

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass

    def on_pos(self, ctx: Scene, pos_ms: int):
        self.pos_ms = pos_ms
        idx = line_index_at(self.lyrics, pos_ms + self.p.advance_ms)
        if idx == self.cur_idx:
            return
        if self._laid is not None and self._laid.glyphs:
            self.exits = (self.exits + [(self._laid, self.clock)])[-2:]
        self.cur_idx = idx
        self._laid = None
        self.next_since = self.clock

    def on_pause(self, ctx: Scene, paused: bool):
        self.paused = paused

    def on_disconnect(self, ctx: Scene):
        pass

    def tick(self, ctx: Scene, dt_ms: float):
        self._ctx = ctx
        self.clock += dt_ms
        self.exits = [(l, t0) for l, t0 in self.exits
                      if self.clock - t0 < self.p.exit_ms]
        t_now = self.pos_ms + self.p.advance_ms
        revealing = (not self.paused and self._laid is not None and
                     t_now < self._laid.t_last + self.p.pop_ms + HEAT_MS)
        ctx.continuous = (bool(self.exits) or revealing or self._laid is None
                          or self.clock - self.next_since < NEXT_FADE_MS)
