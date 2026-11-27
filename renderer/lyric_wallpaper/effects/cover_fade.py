"""cover_fade：封面居中 + 模糊填充背景 + 歌词淡入淡出（对照 cover_fade.rs）。

节点布局（z 序递增）：bg / cover / lyr_old_* / lyr_cur / lyr_next
歌词布局：dual 乒乓双槽 / split 底部上下两行 / joined 底部单行
换行动画：dual 只在退休侧做 ghost 交叉淡入淡出；其余布局双槽交叉。
display 行号 = line_index_at(pos + advance_ms)。
"""
from __future__ import annotations

import sys

from ..anim import Ease, val
from ..scene import Fill, ImageFit, Node, Scene, TextAlign, TextSpec
from ..state import LyricLine, Track, line_index_at
from . import (ParamTy, Schema, merged_bool, merged_num, merged_str,
               parse_color)

ID_BG = "bg"
ID_COVER = "cover"
ID_CUR = "lyr_cur"
ID_NEXT = "lyr_next"
ID_OLD_CUR = "lyr_old_cur"
ID_OLD_NEXT = "lyr_old_next"


class Layout:
    Dual = 0
    Split = 1
    Joined = 2


class Params:
    def __init__(self):
        self.max_size = 420.0
        self.corner_radius = 10.0
        self.shadow = True
        self.x_offset = 0.0
        self.y_offset = -0.04
        self.blur_sigma = 48.0
        self.brightness = 0.55
        self.saturation = 1.15
        self.vignette = 0.35
        self.font_family = ""        # auto
        self.font_size = 32.0
        self.color = [1.0, 1.0, 1.0, 1.0]
        self.cur_weight = 650.0      # 当前行更粗 → 高亮
        self.next_weight = 400.0
        self.bottom_margin = 40.0
        self.layout = Layout.Dual
        self.separator = "  /  "
        self.fade_in_ms = 500.0
        self.fade_out_ms = 400.0
        self.advance_ms = 0
        self.next_opacity = 0.7
        self.next_scale = 0.92
        self.paused_opacity = 0.6
        self.cur_pos = (0.21, 0.78)
        self.next_pos = (0.72, 0.77)
        self.dual_max_width = 0.34


class CoverFade:
    def __init__(self):
        self.p = Params()
        self.w = 0.0
        self.h = 0.0
        self.lyrics: list[LyricLine] = []
        self.cover: bytes | None = None
        self.display_idx = -1
        self.shown_cur = ""
        self.shown_next = ""
        self.cur_on_left = True   # dual 乒乓：当前行在左槽 cur_pos
        self.phase = 0            # 0=Idle 1=FadingIn
        self.paused = False

    # ---------- 内部 ----------

    def _show_next(self) -> bool:
        return self.p.layout != Layout.Joined

    def _lyric_node_w(self) -> float:
        if self.p.layout == Layout.Dual:
            return max(1.0, self.w * self.p.dual_max_width)
        return max(1.0, self.w)

    def _lyric_node(self, text: str, scale: float, opacity: float,
                    weight: float) -> Node:
        return Node.text_node(
            TextSpec(text, self.p.font_size * scale, self.p.font_family,
                     self.p.color, TextAlign.Center, int(weight)),
            0.0, 0.0, self._lyric_node_w(), self.p.font_size * 2.2,
        ).with_opacity(opacity)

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
        side = min(self.p.max_size, w * 0.7, h * 0.55)
        side = max(1.0, side)
        cx = (w - side) / 2.0 + w * self.p.x_offset
        cy = (h - side) / 2.0 + h * self.p.y_offset
        if self.cover:
            cover_node = Node.rect(Fill.IMAGE, self.cover, cx, cy, side, side)
        else:
            cover_node = Node.rect(Fill.COLOR, [0.1, 0.1, 0.13, 1.0],
                                   cx, cy, side, side)
        cover_node.image_fit = ImageFit.Contain
        cover_node.corner_radius = self.p.corner_radius
        cover_node.shadow = self.p.shadow
        ctx.set(ID_COVER, cover_node)
        # ghost 占位（空文本、0 透明度）：保证画在 cur/next 之下
        ctx.set(ID_OLD_CUR, self._lyric_node("", 1.0, 0.0, self.p.cur_weight))
        ctx.set(ID_OLD_NEXT,
                self._lyric_node("", self.p.next_scale, 0.0, self.p.next_weight))
        self._relayout_lyrics(ctx)

    def _relayout_lyrics(self, ctx: Scene):
        fs = self.p.font_size
        if self.p.layout == Layout.Dual:
            nw = self._lyric_node_w()
            for nid, pos in ((ID_CUR, self.p.cur_pos),
                             (ID_NEXT, self.p.next_pos)):
                n = ctx.get(nid)
                if n is None:
                    continue
                line_h = fs * 2.2
                n.w = nw
                n.h = line_h
                n.x = self.w * pos[0] - nw / 2.0
                n.y = self.h * pos[1] - line_h / 2.0
        else:
            line_h = fs * 1.6
            next_h = fs * self.p.next_scale * 1.6
            bottom = self.h - self.p.bottom_margin
            n = ctx.get(ID_NEXT)
            if n is not None:
                n.y = bottom - next_h
                n.w = self.w
            n = ctx.get(ID_CUR)
            if n is not None:
                n.y = (bottom - next_h - line_h * 0.9 if self._show_next()
                       else bottom - line_h)
                n.w = self.w

    def _set_lyric_texts(self, ctx: Scene):
        idx = self.display_idx
        cur, nxt = self._lyric_pair(idx)
        self.shown_cur = cur
        self.shown_next = nxt
        if self._show_next():
            joined = None
        elif nxt:
            joined = f"{cur}{self.p.separator}{nxt}"
        else:
            joined = cur
        ctx.set(ID_CUR, self._lyric_node(
            joined if joined is not None else cur, 1.0, 0.0, self.p.cur_weight))
        if self._show_next():
            n = self._lyric_node(nxt, self.p.next_scale, 0.0, self.p.next_weight)
            n.base_opacity = self.p.next_opacity
            ctx.set(ID_NEXT, n)
        else:
            ctx.set(ID_NEXT,
                    self._lyric_node("", self.p.next_scale, 0.0, self.p.next_weight))
        self._relayout_lyrics(ctx)

    def _lyric_pair(self, idx: int) -> tuple[str, str]:
        def get(i):
            if 0 <= i < len(self.lyrics):
                return self.lyrics[i].text.strip()
            return ""
        if not self.lyrics:
            return "", ""
        if idx < 0:
            return get(0), get(1)
        return get(idx), get(idx + 1)

    def _lyric_dim(self) -> float:
        return self.p.paused_opacity if self.paused else 1.0

    # ---------- 换行 ----------

    def _start_transition(self, ctx: Scene):
        self.phase = 1
        if self.p.layout == Layout.Dual:
            self._start_transition_dual(ctx)
            return
        for src, dst in ((ID_CUR, ID_OLD_CUR), (ID_NEXT, ID_OLD_NEXT)):
            n = ctx.get(src)
            if n is not None:
                ctx.set(dst, n.clone())
        ctx.fade_to(ID_OLD_CUR, 0.0, self.p.fade_out_ms, Ease.InOutCubic)
        ctx.fade_to(ID_OLD_NEXT, 0.0, self.p.fade_out_ms, Ease.InOutCubic)
        self._set_lyric_texts(ctx)
        dim = self._lyric_dim()
        ctx.fade_to(ID_CUR, dim, self.p.fade_in_ms, Ease.OutCubic)
        next_op = self.p.next_opacity * dim if self._show_next() else 0.0
        ctx.fade_to(ID_NEXT, next_op, self.p.fade_in_ms, Ease.OutCubic)

    def _cur_slot(self) -> str:
        return ID_CUR if self.cur_on_left else ID_NEXT

    def _next_slot(self) -> str:
        return ID_NEXT if self.cur_on_left else ID_CUR

    def _apply_dual_slots(self, ctx: Scene):
        cur_t, next_t = self._lyric_pair(self.display_idx)
        self.shown_cur = cur_t
        self.shown_next = next_t

        def mk(t, is_cur):
            if is_cur:
                return self._lyric_node(t, 1.0, 0.0, self.p.cur_weight)
            n = self._lyric_node(t, self.p.next_scale, 0.0, self.p.next_weight)
            n.base_opacity = self.p.next_opacity
            return n

        lt, rt = ((cur_t, next_t) if self.cur_on_left else (next_t, cur_t))
        l_is_cur = self.cur_on_left
        ctx.set(ID_CUR, mk(lt, l_is_cur))
        ctx.set(ID_NEXT, mk(rt, not l_is_cur))
        self._relayout_lyrics(ctx)

    def _start_transition_dual(self, ctx: Scene):
        self.phase = 1
        dim = self._lyric_dim()
        new_cur, new_next = self._lyric_pair(self.display_idx)
        old_left_is_cur = self.cur_on_left
        preview_text = self.shown_next

        if preview_text == new_cur:
            # 正常 +1 推进：乒乓晋升
            self.cur_on_left = not old_left_is_cur
            self.shown_cur = new_cur
            self.shown_next = new_next
            if old_left_is_cur:
                promo_id, retired_id, ghost_id = ID_NEXT, ID_CUR, ID_OLD_CUR
            else:
                promo_id, retired_id, ghost_id = ID_CUR, ID_NEXT, ID_OLD_NEXT
            n = ctx.get(retired_id)
            if n is not None:
                ctx.set(ghost_id, n.clone())
            ctx.fade_to(ghost_id, 0.0, self.p.fade_out_ms, Ease.InOutCubic)
            n = ctx.get(promo_id)
            cur_op = (val(n.anims.opacity, n.base_opacity) if n
                      else self.p.next_opacity)
            node = self._lyric_node(new_cur, 1.0, cur_op, self.p.cur_weight)
            node.base_opacity = cur_op
            ctx.set(promo_id, node)
            ctx.fade_to(promo_id, dim, self.p.fade_in_ms, Ease.OutCubic)
            n2 = self._lyric_node(new_next, self.p.next_scale, 0.0,
                                  self.p.next_weight)
            n2.base_opacity = self.p.next_opacity
            ctx.set(retired_id, n2)
            self._relayout_lyrics(ctx)
            ctx.fade_to(retired_id, self.p.next_opacity * dim,
                        self.p.fade_in_ms, Ease.OutCubic)
        else:
            # 跳变：双槽 ghost 交叉回规范态
            for src, dst in ((ID_CUR, ID_OLD_CUR), (ID_NEXT, ID_OLD_NEXT)):
                n = ctx.get(src)
                if n is not None:
                    ctx.set(dst, n.clone())
                ctx.fade_to(dst, 0.0, self.p.fade_out_ms, Ease.InOutCubic)
            self._apply_dual_slots(ctx)
            ctx.fade_to(self._cur_slot(), dim, self.p.fade_in_ms,
                        Ease.OutCubic)
            ctx.fade_to(self._next_slot(), self.p.next_opacity * dim,
                        self.p.fade_in_ms, Ease.OutCubic)

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "cover_fade"

    def params_schema(self) -> Schema:
        return Schema([
            ("cover.max_size", ParamTy.Number, 420),
            ("cover.corner_radius", ParamTy.Number, 10),
            ("cover.shadow", ParamTy.Bool, True),
            ("cover.x_offset", ParamTy.Number, 0.0),
            ("cover.y_offset", ParamTy.Number, -0.04),
            ("background.blur_radius", ParamTy.Number, 48),
            ("background.brightness", ParamTy.Number, 0.55),
            ("background.saturation", ParamTy.Number, 1.15),
            ("background.vignette", ParamTy.Number, 0.35),
            ("lyric.font_family", ParamTy.Str, "auto"),
            ("lyric.font_size", ParamTy.Number, 32),
            ("lyric.color", ParamTy.Color, "#FFFFFF"),
            ("lyric.cur_weight", ParamTy.Number, 650),
            ("lyric.next_weight", ParamTy.Number, 400),
            ("lyric.bottom_margin", ParamTy.Number, 40),
            ("lyric.layout", ParamTy.Str, "dual"),
            ("lyric.separator", ParamTy.Str, "  /  "),
            ("lyric.fade_in_ms", ParamTy.Number, 500),
            ("lyric.fade_out_ms", ParamTy.Number, 400),
            ("lyric.advance_ms", ParamTy.Number, 0),
            ("lyric.next_opacity", ParamTy.Number, 0.7),
            ("lyric.next_scale", ParamTy.Number, 0.92),
            ("lyric.paused_opacity", ParamTy.Number, 0.6),
            ("lyric.cur_pos_x", ParamTy.Number, 0.21),
            ("lyric.cur_pos_y", ParamTy.Number, 0.78),
            ("lyric.next_pos_x", ParamTy.Number, 0.72),
            ("lyric.next_pos_y", ParamTy.Number, 0.77),
            ("lyric.dual_max_width", ParamTy.Number, 0.34),
        ])

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[cover_fade] {e}", file=sys.stderr)
        num = lambda p: merged_num(merged, p)
        txt = lambda p: merged_str(merged, p)
        boolean = lambda p: merged_bool(merged, p)

        p = Params()
        p.max_size = max(24.0, num("cover.max_size"))
        p.corner_radius = max(0.0, num("cover.corner_radius"))
        p.shadow = boolean("cover.shadow")
        p.x_offset = min(0.5, max(-0.5, num("cover.x_offset")))
        p.y_offset = min(0.5, max(-0.5, num("cover.y_offset")))
        p.blur_sigma = min(250.0, max(0.0, num("background.blur_radius")))
        p.brightness = min(2.0, max(0.0, num("background.brightness")))
        p.saturation = min(2.0, max(0.0, num("background.saturation")))
        p.vignette = min(1.0, max(0.0, num("background.vignette")))
        f = txt("lyric.font_family")
        p.font_family = "" if f == "auto" else f
        p.font_size = min(120.0, max(8.0, num("lyric.font_size")))
        p.color = parse_color(txt("lyric.color")) or [1.0, 1.0, 1.0, 1.0]
        p.cur_weight = min(900.0, max(100.0, num("lyric.cur_weight")))
        p.next_weight = min(900.0, max(100.0, num("lyric.next_weight")))
        p.bottom_margin = max(0.0, num("lyric.bottom_margin"))
        layout = txt("lyric.layout")
        p.layout = {"split": Layout.Split, "joined": Layout.Joined}.get(
            layout, Layout.Dual)
        p.separator = txt("lyric.separator")
        p.fade_in_ms = min(5000.0, max(50.0, num("lyric.fade_in_ms")))
        p.fade_out_ms = min(5000.0, max(50.0, num("lyric.fade_out_ms")))
        p.advance_ms = int(min(2000.0, max(0.0, num("lyric.advance_ms"))))
        p.next_opacity = min(1.0, max(0.0, num("lyric.next_opacity")))
        p.next_scale = min(1.0, max(0.5, num("lyric.next_scale")))
        p.paused_opacity = min(1.0, max(0.0, num("lyric.paused_opacity")))
        p.cur_pos = (min(1.0, max(0.0, num("lyric.cur_pos_x"))),
                     min(1.0, max(0.0, num("lyric.cur_pos_y"))))
        p.next_pos = (min(1.0, max(0.0, num("lyric.next_pos_x"))),
                      min(1.0, max(0.0, num("lyric.next_pos_y"))))
        p.dual_max_width = min(1.0, max(0.1, num("lyric.dual_max_width")))
        self.p = p
        return True

    def resize(self, ctx: Scene, w: float, h: float):
        self.w, self.h = w, h
        self._layout_static(ctx)
        if self.p.layout == Layout.Dual:
            self._apply_dual_slots(ctx)
        else:
            self._set_lyric_texts(ctx)
        if self.phase == 0:
            dim = self._lyric_dim()
            if self.p.layout == Layout.Dual:
                ctx.set_opacity(self._cur_slot(), dim)
                ctx.set_opacity(self._next_slot(),
                                self.p.next_opacity * dim)
            else:
                ctx.set_opacity(ID_CUR, dim)
                next_op = (self.p.next_opacity * dim if self._show_next()
                           else 0.0)
                ctx.set_opacity(ID_NEXT, next_op)

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self.lyrics = list(lyrics)
        self.cover = cover
        self.display_idx = -1
        self.phase = 1
        self._layout_static(ctx)
        dim = self._lyric_dim()
        if self.p.layout == Layout.Dual:
            self.cur_on_left = True
            self._apply_dual_slots(ctx)
            ctx.fade_to(self._cur_slot(), dim, self.p.fade_in_ms,
                        Ease.OutCubic)
            ctx.fade_to(self._next_slot(), self.p.next_opacity * dim,
                        self.p.fade_in_ms, Ease.OutCubic)
        else:
            self._set_lyric_texts(ctx)
            ctx.fade_to(ID_CUR, dim, self.p.fade_in_ms, Ease.OutCubic)
            next_op = (self.p.next_opacity * dim if self._show_next()
                       else 0.0)
            ctx.fade_to(ID_NEXT, next_op, self.p.fade_in_ms, Ease.OutCubic)

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass  # 行号统一在 on_pos 里按 advance_ms 计算

    def on_pos(self, ctx: Scene, pos_ms: int):
        new_idx = line_index_at(self.lyrics, pos_ms + self.p.advance_ms)
        if new_idx == self.display_idx:
            return
        self.display_idx = new_idx
        c, n = self._lyric_pair(new_idx)
        if c == self.shown_cur and n == self.shown_next:
            return
        if self.phase == 0:
            self._start_transition(ctx)

    def on_pause(self, ctx: Scene, paused: bool):
        self.paused = paused
        dim = self._lyric_dim()
        dur = 300.0
        if self.p.layout == Layout.Dual:
            ctx.fade_to(self._cur_slot(), dim, dur, Ease.InOutCubic)
            ctx.fade_to(self._next_slot(), self.p.next_opacity * dim,
                        dur, Ease.InOutCubic)
        else:
            ctx.fade_to(ID_CUR, dim, dur, Ease.InOutCubic)
            next_op = (self.p.next_opacity * dim if self._show_next()
                       else 0.0)
            ctx.fade_to(ID_NEXT, next_op, dur, Ease.InOutCubic)

    def on_disconnect(self, ctx: Scene):
        for nid in (ID_CUR, ID_NEXT, ID_OLD_CUR, ID_OLD_NEXT):
            ctx.fade_to(nid, 0.0, 500.0, Ease.InOutCubic)

    def tick(self, ctx: Scene, dt_ms: float):
        if self.phase != 1:
            return
        watch = self._cur_slot() if self.p.layout == Layout.Dual else ID_CUR
        n = ctx.get(watch)
        done = n is None or n.anims.opacity is None
        if not done:
            return
        self.phase = 0
        c, n2 = self._lyric_pair(self.display_idx)
        if c != self.shown_cur or n2 != self.shown_next:
            self._start_transition(ctx)
