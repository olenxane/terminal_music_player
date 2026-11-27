"""kinetic_type：快闪字幕排版动效。

纯黑底粗体白字。当前句横排压在左侧左对齐堆叠的底部，整列向上推；
堆叠满 side.stack_rows 行后，下一句到来时整块转 90° 并放大移到右侧（顺逆时针随机），
左侧从新句重新堆叠，右侧上一块滑出淡出。镜头随鼓点在 camera.min~max 间随机缩放。
行字号按文本哈希在大/小两档间切换，过宽自动缩小。每句按哈希挑一个词
染强调色。整行交给 DirectWrite 排版，英文字距与字偶间距由字体决定。
"""
from __future__ import annotations

import io
import math
import random
import re
import sys
import zlib

from PIL import Image

from .. import d2d, viz
from ..anim import Ease, eval_ease
from ..scene import Fill, Node, Scene, TextAlign
from ..state import LyricLine, Track, line_index_at
from . import ParamTy, Schema, merged_bool, merged_num, merged_str, parse_color

ID_BG = "bg"
ID_DRAW = "kinetic_draw"
_TOKEN = re.compile(r"[A-Za-z0-9'’\-]+|\s+|.")
_PUNCT = set("，。、！？；：,.!?;:\"“”‘’（）()…—·~～《》「」")
CLEAR_MS = 350.0
BOX_H = 1.5         # 排版框高度 / 字号


def _is_cjk(ch: str) -> bool:
    return "\u2e80" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff"


def _red_span(text: str, chance: float, h: int):
    """按哈希挑一个词作强调，CJK 单字尽量向后并一个字。"""
    if (h % 1000) / 1000.0 >= chance:
        return None
    spans = []
    pos = 0
    for tok in _TOKEN.findall(text):
        if not tok.isspace() and tok not in _PUNCT:
            spans.append((pos, pos + len(tok)))
        pos += len(tok)
    if not spans:
        return None
    i = (h // 1000) % len(spans)
    a, b = spans[i]
    if (b - a == 1 and len(spans) > 3 and i + 1 < len(spans)
            and spans[i + 1][0] == b and _is_cjk(text[a]) and _is_cjk(text[b])):
        b = spans[i + 1][1]
    return a, b


def _translate(x: float, y: float):
    return (1.0, 0.0, 0.0, 1.0, x, y)


class Params:
    def __init__(self):
        self.bg_color = [0.0, 0.0, 0.0, 1.0]
        self.font_family = ""
        self.font_size = 96.0
        self.color = [1.0, 1.0, 1.0, 1.0]
        self.accent = [0.82, 0.07, 0.07, 1.0]   # None = 取封面主色
        self.weight = 800
        self.col_x = 0.22
        self.max_width = 0.46
        self.anchor_y = 0.62
        self.small_scale = 0.5
        self.small_chance = 0.4
        self.line_gap = 1.12
        self.red_chance = 0.5
        self.dim_step = 0.0
        self.enter_ms = 260.0
        self.scroll_ms = 260.0
        self.stack_rows = 5
        self.flip_ms = 650.0
        self.side_len = 0.85
        self.side_max_scale = 3.0
        self.side_gap = 0.03
        self.side_center_y = 0.48
        self.cam_enabled = True
        self.cam_min = 0.93
        self.cam_max = 1.1
        self.cam_ease_ms = 280.0
        self.cam_cx = 0.5
        self.cam_cy = 0.44
        self.advance_ms = 0
        self.paused_opacity = 0.6
        self.empty_text = "纯音乐 · 请欣赏"


class _Row:
    __slots__ = ("text", "red", "small", "born", "fs", "tw", "y", "h", "sy",
                 "out_t")

    def __init__(self, text, red, small, born):
        self.text = text
        self.red = red
        self.small = small
        self.born = born
        self.fs = 0.0       # 逻辑字号，首次绘制时按宽度定
        self.tw = 0.0       # 逻辑宽度
        self.y = 0.0        # 堆叠内的行顶
        self.h = 0.0
        self.sy = 0.0       # 上次绘制的屏幕行顶，清屏淡出时冻结用
        self.out_t = None


class _Block:
    """转成竖排的一整块堆叠。"""
    __slots__ = ("rows", "bw", "bh", "born", "out_t", "cam", "x0", "y0",
                 "x1", "y1", "k", "dir")

    def __init__(self, rows, born, cam, direction: int):
        self.rows = rows
        self.born = born
        self.out_t = None
        self.cam = cam      # 起转时左侧列的滚动位置，None 表示已落定
        self.dir = direction    # 1 = 顺时针，-1 = 逆时针
        self.bw = 0.0       # 横排时整块逻辑尺寸，0 表示待测量
        self.bh = 0.0
        self.x0 = self.y0 = 0.0   # 起点中心（左侧横排位置）
        self.x1 = self.y1 = 0.0   # 终点中心（右侧竖排位置）
        self.k = 1.0


class KineticType:
    uses_audio = True

    def __init__(self):
        self.p = Params()
        self.w = 0.0
        self.h = 0.0
        self.lyrics: list[LyricLine] = []
        self.track = Track()
        self.accent = list(self.p.accent)
        self.cur_idx = -2
        self.paused = False
        self.clock = 0.0
        self.rows: list[_Row] = []
        self.fading: list[_Row] = []
        self.block: _Block | None = None
        self.block_out: list[_Block] = []
        self.cam = None
        self.rng = random.Random()
        self.zoom = 1.0
        self.zoom_target = 1.0
        self._beat_seen = 0
        self._last_draw = 0.0
        self._busy = True

    # ---------- 排版 ----------

    def _spans(self, red):
        if red is None:
            return None
        return ((red[0], red[1] - red[0], tuple(self.accent)),)

    def _text(self, canvas, s, it: _Row, cx, cy, a):
        """以逻辑中心 (cx, cy) 排一行。"""
        bw, bh = it.tw + it.fs, it.fs * BOX_H
        canvas.draw_text(it.text, (cx - bw / 2.0) * s, (cy - bh / 2.0) * s,
                         bw * s, bh * s, it.fs * s, self.p.font_family,
                         self.p.weight, self.p.color, a, TextAlign.Center,
                         spans=self._spans(it.red))

    def _ensure_row(self, canvas, it: _Row, s: float):
        if it.fs > 0.0:
            return
        fs = self.p.font_size * (self.p.small_scale if it.small else 1.0)
        tw = canvas.text_width(it.text, fs * s, self.p.font_family,
                               self.p.weight) / s
        max_w = self.w * self.p.max_width
        if tw > max_w > 0:
            fs *= max_w / tw
            tw = max_w
        it.fs = max(8.0, fs)
        it.tw = tw
        it.h = it.fs * self.p.line_gap

    def _stack(self, canvas, rows, s) -> float:
        """测量并按顺序排好行顶，返回总高度。"""
        y = 0.0
        for it in rows:
            self._ensure_row(canvas, it, s)
            it.y = y
            y += it.h
        return y

    def _ensure_block(self, canvas, b: _Block, s: float):
        if b.bw > 0.0:
            return
        b.bh = self._stack(canvas, b.rows, s)
        b.bw = max((it.tw for it in b.rows), default=1.0)
        cam = b.cam if b.cam is not None else b.bh
        b.x0 = self.w * self.p.col_x + b.bw / 2.0
        b.y0 = self.h * self.p.anchor_y - cam + b.bh / 2.0
        side_x = (self.p.col_x + self.p.max_width + self.p.side_gap) * self.w
        # 按镜头放大的上限预留右缘，且留出翻转中途旋转外扩的余量
        zmax = max(1.0, self.p.cam_max) if self.p.cam_enabled else 1.0
        cx = self.w * self.p.cam_cx
        limit = cx + (self.w * 0.93 - cx) / zmax
        room = max(1.0, limit - side_x)
        b.k = min(self.h * self.p.side_len / max(1.0, b.bw),
                  room / max(1.0, b.bh), self.p.side_max_scale)
        b.x1 = side_x + b.bh * b.k / 2.0
        b.y1 = self.h * self.p.side_center_y

    def _draw_block(self, canvas, s, b: _Block, cx, cy, k, deg, a):
        if a <= 0.004:
            return
        m = d2d.mat_mul(_translate(-b.bw / 2.0 * s, -b.bh / 2.0 * s),
                        d2d.mat_scale(k))
        m = d2d.mat_mul(m, d2d.mat_rotate(deg))
        m = d2d.mat_mul(m, _translate(cx * s, cy * s))
        canvas.push(m)
        for it in b.rows:
            self._text(canvas, s, it, it.tw / 2.0, it.y + it.h / 2.0, a)
        canvas.pop()

    # ---------- 绘制 ----------

    def _draw(self, r, canvas, x0, y0, w, h, s, alpha):
        dt = max(0.0, self.clock - self._last_draw)
        self._last_draw = self.clock
        dim = (self.p.paused_opacity if self.paused else 1.0) * alpha
        busy = False

        z = self.zoom
        if abs(z - 1.0) > 0.0005:
            canvas.push(d2d.mat_scale(z, z, self.w * self.p.cam_cx * s,
                                      self.h * self.p.cam_cy * s))

        if self.rows:
            target = self._stack(canvas, self.rows, s)
            if self.cam is None:
                self.cam = target
            k = 1.0 - math.exp(-dt / max(1.0, self.p.scroll_ms / 3.0))
            self.cam += (target - self.cam) * k
            if abs(target - self.cam) > 0.5:
                busy = True
            else:
                self.cam = target

        col_x = self.w * self.p.col_x
        anchor = self.h * self.p.anchor_y

        for it in self.fading:
            e = min(1.0, (self.clock - it.out_t) / CLEAR_MS)
            self._text(canvas, s, it, col_x + it.tw / 2.0,
                       it.sy + it.h / 2.0, (1.0 - e) * dim)

        n = len(self.rows)
        for i, it in enumerate(self.rows):
            it.sy = anchor - (self.cam - it.y)
            e = min(1.0, (self.clock - it.born) / self.p.enter_ms)
            if e < 1.0:
                busy = True
            a = (1.0 - (n - 1 - i) * self.p.dim_step) * min(1.0, e) * dim
            self._text(canvas, s, it, col_x + it.tw / 2.0,
                       it.sy + it.h / 2.0, max(0.0, a))

        for b in self.block_out:
            self._ensure_block(canvas, b, s)
            t = eval_ease(Ease.OutCubic,
                          min(1.0, (self.clock - b.out_t) / self.p.flip_ms))
            self._draw_block(canvas, s, b, b.x1 + t * b.bh * b.k * 0.5, b.y1,
                             b.k, 90.0 * b.dir, (1.0 - t) * dim)
            busy = True

        b = self.block
        if b is not None:
            self._ensure_block(canvas, b, s)
            e = min(1.0, (self.clock - b.born) / self.p.flip_ms)
            ee = eval_ease(Ease.InOutCubic, e)
            if e < 1.0:
                busy = True
            self._draw_block(canvas, s, b, b.x0 + (b.x1 - b.x0) * ee,
                             b.y0 + (b.y1 - b.y0) * ee,
                             1.0 + (b.k - 1.0) * ee, 90.0 * b.dir * ee, dim)
        if abs(z - 1.0) > 0.0005:
            canvas.pop()
        self._busy = busy

    # ---------- 歌词时序 ----------

    def _line_text(self, idx: int) -> str:
        if idx < 0:
            return self.track.title if self.lyrics else self.p.empty_text
        return self.lyrics[idx].text.strip()

    def _retire_block(self):
        if self.block is not None:
            self.block.out_t = self.clock
            self.block_out = (self.block_out + [self.block])[-2:]
            self.block = None

    def _clear(self):
        for it in self.rows:
            it.out_t = self.clock
        self.fading = [it for it in self.rows if it.fs > 0.0]
        self.rows = []
        self.cam = None
        self._retire_block()

    def _flip(self):
        """左侧整块堆叠转成右侧竖排，旋转方向随机。"""
        self._retire_block()
        self.block = _Block(self.rows, self.clock, self.cam,
                            self.rng.choice((1, -1)))
        self.rows = []
        self.cam = None

    def _push(self, idx: int):
        text = self._line_text(idx)
        if not text:
            return
        born = self.clock
        if len(self.rows) >= self.p.stack_rows:
            self._flip()
            # 等翻转的块让出左侧再入场，避免与旋转中的文字重叠
            born += self.p.flip_ms * 0.5
        hv = zlib.crc32(text.encode("utf-8")) ^ (max(idx, 0) * 2654435761)
        hv &= 0xFFFFFFFF
        red = _red_span(text, self.p.red_chance, hv)
        small = ((hv >> 20) % 1000) / 1000.0 < self.p.small_chance
        if self.rows and self.rows[-1].small:
            small = False
        self.rows.append(_Row(text, red, small, born))

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "kinetic_type"

    def params_schema(self) -> Schema:
        return Schema([
            ("background.color", ParamTy.Color, "#000000"),
            ("lyric.font_family", ParamTy.Str, "auto"),
            ("lyric.font_size", ParamTy.Number, 96),
            ("lyric.color", ParamTy.Color, "#FFFFFF"),
            ("lyric.accent_color", ParamTy.Str, "#D01212"),
            ("lyric.weight", ParamTy.Number, 800),
            ("lyric.col_x", ParamTy.Number, 0.22),
            ("lyric.max_width", ParamTy.Number, 0.46),
            ("lyric.anchor_y", ParamTy.Number, 0.62),
            ("lyric.small_scale", ParamTy.Number, 0.5),
            ("lyric.small_chance", ParamTy.Number, 0.4),
            ("lyric.line_gap", ParamTy.Number, 1.12),
            ("lyric.red_chance", ParamTy.Number, 0.5),
            ("lyric.dim_step", ParamTy.Number, 0.0),
            ("lyric.enter_ms", ParamTy.Number, 260),
            ("lyric.scroll_ms", ParamTy.Number, 260),
            ("lyric.advance_ms", ParamTy.Number, 0),
            ("lyric.paused_opacity", ParamTy.Number, 0.6),
            ("lyric.empty_text", ParamTy.Str, "纯音乐 · 请欣赏"),
            ("side.stack_rows", ParamTy.Number, 5),
            ("side.flip_ms", ParamTy.Number, 650),
            ("side.length", ParamTy.Number, 0.85),
            ("side.max_scale", ParamTy.Number, 3.0),
            ("side.gap", ParamTy.Number, 0.03),
            ("side.center_y", ParamTy.Number, 0.48),
            ("camera.enabled", ParamTy.Bool, True),
            ("camera.min", ParamTy.Number, 0.93),
            ("camera.max", ParamTy.Number, 1.1),
            ("camera.ease_ms", ParamTy.Number, 280),
            ("camera.center_x", ParamTy.Number, 0.5),
            ("camera.center_y", ParamTy.Number, 0.44),
        ])

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[kinetic_type] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        p = Params()
        p.bg_color = parse_color(txt("background.color")) or p.bg_color
        f = txt("lyric.font_family")
        p.font_family = "" if f == "auto" else f
        p.font_size = clamp(num("lyric.font_size"), 12.0, 300.0)
        p.color = parse_color(txt("lyric.color")) or p.color
        acc = txt("lyric.accent_color")
        p.accent = None if acc == "auto" else (parse_color(acc) or p.accent)
        p.weight = int(clamp(num("lyric.weight"), 100, 900))
        p.col_x = clamp(num("lyric.col_x"), 0.0, 0.9)
        p.max_width = clamp(num("lyric.max_width"), 0.1, 1.0)
        p.anchor_y = clamp(num("lyric.anchor_y"), 0.1, 0.95)
        p.small_scale = clamp(num("lyric.small_scale"), 0.2, 1.0)
        p.small_chance = clamp(num("lyric.small_chance"), 0.0, 1.0)
        p.line_gap = clamp(num("lyric.line_gap"), 0.8, 3.0)
        p.red_chance = clamp(num("lyric.red_chance"), 0.0, 1.0)
        p.dim_step = clamp(num("lyric.dim_step"), 0.0, 0.3)
        p.enter_ms = clamp(num("lyric.enter_ms"), 40.0, 3000.0)
        p.scroll_ms = clamp(num("lyric.scroll_ms"), 30.0, 3000.0)
        p.advance_ms = int(clamp(num("lyric.advance_ms"), 0.0, 2000.0))
        p.paused_opacity = clamp(num("lyric.paused_opacity"), 0.0, 1.0)
        p.empty_text = txt("lyric.empty_text")
        p.stack_rows = int(clamp(num("side.stack_rows"), 1, 20))
        p.flip_ms = clamp(num("side.flip_ms"), 60.0, 4000.0)
        p.side_len = clamp(num("side.length"), 0.1, 1.5)
        p.side_max_scale = clamp(num("side.max_scale"), 0.2, 10.0)
        p.side_gap = clamp(num("side.gap"), -0.2, 0.5)
        p.side_center_y = clamp(num("side.center_y"), 0.0, 1.0)
        p.cam_enabled = merged_bool(merged, "camera.enabled")
        p.cam_min = clamp(num("camera.min"), 0.3, 2.5)
        p.cam_max = clamp(num("camera.max"), 0.3, 2.5)
        p.cam_ease_ms = clamp(num("camera.ease_ms"), 40.0, 3000.0)
        p.cam_cx = clamp(num("camera.center_x"), 0.0, 1.0)
        p.cam_cy = clamp(num("camera.center_y"), 0.0, 1.0)
        self.p = p
        self._apply_accent(None)
        self._invalidate()
        return True

    def _invalidate(self):
        blocks = self.block_out + ([self.block] if self.block else [])
        for b in blocks:
            b.bw = 0.0
        for it in self.rows + self.fading + [r for b in blocks for r in b.rows]:
            it.fs = 0.0

    def _apply_accent(self, cover_img):
        if self.p.accent is not None:
            self.accent = list(self.p.accent)
        elif cover_img is not None:
            self.accent = viz.accent_from(cover_img)

    def resize(self, ctx: Scene, w: float, h: float):
        self.w, self.h = w, h
        ctx.set(ID_BG, Node.rect(Fill.COLOR, self.p.bg_color, 0.0, 0.0, w, h))
        ctx.set(ID_DRAW, Node.rect(Fill.DRAW, self._draw, 0.0, 0.0, w, h))
        self._invalidate()

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self.track = track.clone()
        self.lyrics = list(lyrics)
        img = None
        if cover:
            try:
                img = Image.open(io.BytesIO(cover)).convert("RGB")
            except Exception:
                img = None
        self._apply_accent(img)
        self._clear()
        self.cur_idx = -2

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass

    def on_pos(self, ctx: Scene, pos_ms: int):
        idx = line_index_at(self.lyrics, pos_ms + self.p.advance_ms)
        if idx == self.cur_idx:
            return
        if self.cur_idx == -2 or idx != self.cur_idx + 1:
            self._clear()
        self.cur_idx = idx
        self._push(idx)
        self._busy = True

    def on_pause(self, ctx: Scene, paused: bool):
        self.paused = paused

    def on_disconnect(self, ctx: Scene):
        pass

    def tick(self, ctx: Scene, dt_ms: float):
        self.clock += dt_ms
        self.fading = [it for it in self.fading
                       if self.clock - it.out_t < CLEAR_MS]
        self.block_out = [b for b in self.block_out
                          if self.clock - b.out_t < self.p.flip_ms]
        moving = self._camera(ctx, dt_ms)
        ctx.continuous = (self._busy or moving or bool(self.fading)
                          or bool(self.block_out))

    def _camera(self, ctx: Scene, dt_ms: float) -> bool:
        """鼓点命中时在 camera.min~max 间随机换一个缩放目标。"""
        au = ctx.audio
        if not self.p.cam_enabled or au is None:
            self.zoom = self.zoom_target = 1.0
            return False
        if au.beat_count != self._beat_seen:
            self._beat_seen = au.beat_count
            self.zoom_target = self._pick_zoom()
        elif not au.active():
            self.zoom_target = 1.0
        if abs(self.zoom_target - self.zoom) < 0.0005:
            self.zoom = self.zoom_target
            return False
        k = 1.0 - math.exp(-dt_ms / max(1.0, self.p.cam_ease_ms / 3.0))
        self.zoom += (self.zoom_target - self.zoom) * k
        return True

    def _pick_zoom(self) -> float:
        lo, hi = sorted((self.p.cam_min, self.p.cam_max))
        if hi - lo < 0.001:
            return lo
        # 避开与当前值太接近的取值，让每次鼓点的变化都看得出来
        for _ in range(4):
            z = self.rng.uniform(lo, hi)
            if abs(z - self.zoom) > (hi - lo) * 0.25:
                return z
        return self.rng.uniform(lo, hi)
