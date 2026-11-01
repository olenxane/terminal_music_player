"""当前句 + 下一句两行歌词：换行时旧句上浮淡出、新句下方升入。

vinyl_spectrum / aurora_wave / starfield 共用；各动效只决定两行的纵向位置。
"""
from __future__ import annotations

from ..anim import Ease
from ..scene import Node, Scene, TextAlign, TextSpec
from ..state import LyricLine, line_index_at
from . import ParamTy, merged_num, merged_str, parse_color

ID_CUR = "lyr_cur"
ID_NEXT = "lyr_next"
ID_OLD_CUR = "lyr_old_cur"
ID_OLD_NEXT = "lyr_old_next"


def schema_items(font_size: float = 34) -> list:
    return [
        ("lyric.font_family", ParamTy.Str, "auto"),
        ("lyric.font_size", ParamTy.Number, font_size),
        ("lyric.color", ParamTy.Color, "#FFFFFF"),
        ("lyric.cur_weight", ParamTy.Number, 700),
        ("lyric.next_opacity", ParamTy.Number, 0.5),
        ("lyric.next_scale", ParamTy.Number, 0.72),
        ("lyric.fade_ms", ParamTy.Number, 450),
        ("lyric.advance_ms", ParamTy.Number, 0),
        ("lyric.paused_opacity", ParamTy.Number, 0.6),
        ("lyric.empty_text", ParamTy.Str, "纯音乐 · 请欣赏"),
    ]


class LyricCfg:
    def __init__(self, merged: dict | None = None):
        num = lambda k: merged_num(merged or {}, k)
        txt = lambda k: merged_str(merged or {}, k)
        clamp = lambda v, lo, hi: max(lo, min(hi, v))
        f = txt("lyric.font_family")
        self.font_family = "" if f in ("", "auto") else f
        self.font_size = clamp(num("lyric.font_size") or 34.0, 8.0, 120.0)
        self.color = parse_color(txt("lyric.color")) or [1.0, 1.0, 1.0, 1.0]
        self.cur_weight = int(clamp(num("lyric.cur_weight") or 700, 100, 900))
        self.next_opacity = clamp(num("lyric.next_opacity"), 0.0, 1.0)
        self.next_scale = clamp(num("lyric.next_scale") or 0.72, 0.3, 1.0)
        self.fade_ms = clamp(num("lyric.fade_ms") or 450.0, 50.0, 3000.0)
        self.advance_ms = int(clamp(num("lyric.advance_ms"), 0.0, 2000.0))
        self.paused_opacity = clamp(num("lyric.paused_opacity"), 0.0, 1.0)
        self.empty_text = txt("lyric.empty_text")


class LyricPair:
    def __init__(self):
        self.cfg = LyricCfg()
        self.lyrics: list[LyricLine] = []
        self.idx = -2
        self.paused = False
        self.x = 0.0
        self.y = 0.0
        self.w = 1.0

    def place(self, x: float, top_y: float, width: float):
        """当前句顶边位置与可用宽度；下一句紧接其下。"""
        self.x, self.y, self.w = x, top_y, max(1.0, width)

    def height(self) -> float:
        c = self.cfg
        return c.font_size * 2.0 * 0.9 + c.font_size * c.next_scale * 2.0

    def _pair(self, idx: int) -> tuple[str, str]:
        def get(i):
            if 0 <= i < len(self.lyrics):
                return self.lyrics[i].text.strip()
            return ""
        if not self.lyrics:
            return self.cfg.empty_text, ""
        if idx < 0:
            return "", get(0)
        return get(idx), get(idx + 1)

    def _node(self, text: str, is_cur: bool) -> Node:
        c = self.cfg
        fs = c.font_size * (1.0 if is_cur else c.next_scale)
        cur_h = c.font_size * 2.0
        h = cur_h if is_cur else c.font_size * c.next_scale * 2.0
        y = self.y if is_cur else self.y + cur_h * 0.9
        return Node.text_node(
            TextSpec(text, fs, c.font_family, c.color, TextAlign.Center,
                     c.cur_weight if is_cur else 400),
            self.x, y, self.w, h)

    def _dim(self) -> float:
        return self.cfg.paused_opacity if self.paused else 1.0

    def ensure_ghosts(self, ctx: Scene):
        for nid in (ID_OLD_CUR, ID_OLD_NEXT):
            if ctx.get(nid) is None:
                ctx.set(nid, self._node("", True).with_opacity(0.0))

    def build(self, ctx: Scene, fade: bool):
        c = self.cfg
        cur, nxt = self._pair(self.idx)
        if fade:
            for src, dst in ((ID_CUR, ID_OLD_CUR), (ID_NEXT, ID_OLD_NEXT)):
                n = ctx.get(src)
                if n is not None:
                    ctx.set(dst, n.clone())
                    ctx.fade_to(dst, 0.0, c.fade_ms * 0.45, Ease.OutCubic)
                    ctx.slide_to(dst, -c.font_size * 0.9, c.fade_ms * 0.6,
                                 Ease.OutCubic)
        dim = self._dim()
        for nid, text, is_cur, op in ((ID_CUR, cur, True, 1.0),
                                      (ID_NEXT, nxt, False, c.next_opacity)):
            n = self._node(text, is_cur)
            if fade:
                n.base_opacity = 0.0
                n.base_offset_y = c.font_size * 0.5
                ctx.set(nid, n)
                ctx.fade_to(nid, op * dim, c.fade_ms, Ease.OutCubic)
                ctx.slide_to(nid, 0.0, c.fade_ms, Ease.OutCubic)
            else:
                n.base_opacity = op * dim
                ctx.set(nid, n)

    def on_track(self, ctx: Scene, lyrics: list[LyricLine]):
        self.lyrics = list(lyrics)
        self.ensure_ghosts(ctx)
        self.idx = line_index_at(self.lyrics, 0)
        self.build(ctx, True)

    def on_pos(self, ctx: Scene, pos_ms: int):
        idx = line_index_at(self.lyrics, pos_ms + self.cfg.advance_ms)
        if idx == self.idx:
            return
        old = self._pair(self.idx)
        self.idx = idx
        if self._pair(idx) != old:
            self.build(ctx, True)

    def on_pause(self, ctx: Scene, paused: bool):
        if self.paused == paused:
            return
        self.paused = paused
        dim = self._dim()
        ctx.fade_to(ID_CUR, dim, 300.0, Ease.InOutCubic)
        ctx.fade_to(ID_NEXT, self.cfg.next_opacity * dim, 300.0, Ease.InOutCubic)

    def on_disconnect(self, ctx: Scene):
        for nid in (ID_CUR, ID_NEXT, ID_OLD_CUR, ID_OLD_NEXT):
            ctx.fade_to(nid, 0.0, 500.0, Ease.InOutCubic)
