"""list_scroll：播放器式纵向滚动歌词列表（对照 list_scroll.rs）。

布局（z 序递增）：bg / cover / info_* / grow_* / row_*
底部频谱条由渲染器统一叠画，与其余动效共用 global.spectrum_bar。
滚动模型：槽位 = 相对当前行的偏移 p（-A-1..B+1，各多一圈边缘槽）。
换行 Δ 行时所有槽位原地重排文本，再把 offset_y 从 Δ*gap 缓动到 0。
|Δ|>max_slide（seek）改走 ghost 交叉淡入淡出。
"""
from __future__ import annotations

import sys

from ..anim import Ease, Tween, val
from ..scene import Fill, ImageFit, Node, Scene, TextAlign, TextSpec
from ..state import LyricLine, Track, line_index_at
from . import (ParamTy, Schema, merged_bool, merged_num, merged_str,
               parse_color)

ID_BG = "bg"
ID_COVER = "cover"
ID_INFO_0 = "info_0"
ID_INFO_1 = "info_1"
ID_INFO_2 = "info_2"


def _row_id(p: int) -> str:
    return f"row_{p}"


def _ghost_id(p: int) -> str:
    return f"grow_{p}"


class Params:
    def __init__(self):
        self.max_size = 380.0
        self.cover_fill = 0.62
        self.corner_radius = 12.0
        self.shadow = True
        self.x_offset = 0.0
        self.y_offset = -0.06
        self.blur_sigma = 48.0
        self.brightness = 0.55
        self.saturation = 1.15
        self.vignette = 0.35
        self.panel_w = 0.36
        self.list_x = 0.40
        self.list_w = 0.54
        self.center_y = 0.50
        self.gap = 64.0
        self.font_family = ""
        self.font_size = 30.0
        self.cur_scale = 1.35
        self.color = [1.0, 1.0, 1.0, 1.0]
        self.cur_weight = 700.0
        self.other_weight = 400.0
        self.dim_step = 0.22
        self.cur_opacity = 1.0
        self.rows_above = 3
        self.rows_below = 3
        self.scroll_ms = 600.0
        self.max_slide = 4.0
        self.fade_ms = 450.0
        self.advance_ms = 0
        self.paused_opacity = 0.6
        self.empty_text = "纯音乐 · 请欣赏"
        self.info_scale = 0.52
        self.info_alpha = 0.62
        self.info_gap = 18.0


class ListScroll:
    def __init__(self):
        self.p = Params()
        self.w = 0.0
        self.h = 0.0
        self.lyrics: list[LyricLine] = []
        self.track = Track()
        self.cover = None
        self.cur = 0
        self.live_ids: list[str] = []
        self.paused = False
        self.has_track = False

    def _disp(self) -> int:
        return max(0, self.cur)

    def _span(self) -> tuple[int, int]:
        return -(self.p.rows_above + 1), self.p.rows_below + 1

    def _base_op(self, p: int) -> float:
        if p == 0:
            return self.p.cur_opacity
        return max(0.0, self.p.cur_opacity - abs(p) * self.p.dim_step)

    def _target_op(self, p: int) -> float:
        return self._base_op(p) * (self.p.paused_opacity if self.paused else 1.0)

    def _line_text(self, p: int) -> str:
        if not self.lyrics:
            return self.p.empty_text if p == 0 else ""
        i = self._disp() + p
        if i < 0 or i >= len(self.lyrics):
            return ""
        return self.lyrics[i].text.strip()

    def _list_rect(self) -> tuple[float, float, float]:
        return (self.w * self.p.list_x, max(1.0, self.w * self.p.list_w),
                self.h * self.p.center_y)

    def _row_node(self, p: int) -> Node:
        lx, lw, cy = self._list_rect()
        text = self._line_text(p)
        is_cur = p == 0 and text and self._disp() < len(self.lyrics)
        size = self.p.font_size * (self.p.cur_scale if p == 0 else 1.0)
        weight = self.p.cur_weight if is_cur else self.p.other_weight
        gap = self.p.gap
        return Node.text_node(
            TextSpec(text, size, self.p.font_family, self.p.color,
                     TextAlign.Center, int(weight)),
            lx, cy + p * gap - gap / 2.0, lw, gap)

    def _info_node(self, text: str, y: float) -> Node:
        pw = self.w * self.p.panel_w
        fs = min(22.0, max(10.0, self.p.font_size * self.p.info_scale))
        return Node.text_node(
            TextSpec(text, fs, self.p.font_family,
                     [self.p.color[0], self.p.color[1], self.p.color[2],
                      self.p.info_alpha],
                     TextAlign.Center, 400),
            self.w * self.p.x_offset, y, max(1.0, pw), fs * 1.7)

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
        panel_w = w * self.p.panel_w
        side = max(1.0, min(panel_w * self.p.cover_fill,
                            self.p.max_size, h * 0.45))
        cx = (panel_w - side) / 2.0 + w * self.p.x_offset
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
        y = cy + side + self.p.info_gap
        step = min(22.0, max(10.0, self.p.font_size * self.p.info_scale)) * 1.7 + 6.0
        fields = [
            (ID_INFO_0, f"歌曲名：{self.track.title}"),
            (ID_INFO_1, f"艺术家：{self.track.artist}"),
            (ID_INFO_2, f"专辑名：{self.track.album}"),
        ]
        for nid, text in fields:
            ctx.set(nid, self._info_node(text if self.has_track else "", y)
                    .with_opacity(0.0))
            y += step

    def _build_rows(self, ctx: Scene, instant: bool):
        p_lo, p_hi = self._span()
        ids = []
        for p in range(p_lo, p_hi + 1):
            rid = _row_id(p)
            n = self._row_node(p)
            n.base_opacity = self._target_op(p) if instant else 0.0
            n.base_offset_y = 0.0
            ctx.set(rid, n)
            ids.append(rid)
        # 槽位数量变化 → 旧 id 退休到 0（含 ghost）
        for old in self.live_ids:
            if old not in ids:
                ctx.set_opacity(old, 0.0)
        self.live_ids = ids

    def _slide(self, ctx: Scene, delta: int):
        gap = self.p.gap
        dur = self.p.scroll_ms
        p_lo, p_hi = self._span()
        for p in range(p_lo, p_hi + 1):
            rid = _row_id(p)
            cur_off = 0.0
            cur_op = 0.0
            n = ctx.get(rid)
            if n is not None:
                cur_off = val(n.anims.offset_y, n.base_offset_y)
                cur_op = val(n.anims.opacity, n.base_opacity)
            node = self._row_node(p)
            node.base_opacity = cur_op
            node.base_offset_y = 0.0
            ctx.set(rid, node)
            node.anims.offset_y = Tween(cur_off + delta * gap, 0.0, dur,
                                        Ease.InOutCubic)
            node.anims.opacity = Tween(cur_op, self._target_op(p), dur,
                                       Ease.InOutCubic)

    def _crossfade(self, ctx: Scene, fade_in: bool):
        p_lo, p_hi = self._span()
        ids = []
        for p in range(p_lo, p_hi + 1):
            rid, gid = _row_id(p), _ghost_id(p)
            n = ctx.get(rid)
            if n is not None:
                ctx.set(gid, n.clone())
            ctx.fade_to(gid, 0.0, self.p.fade_ms, Ease.InOutCubic)
            ids.append(gid)
        self._build_rows(ctx, False)
        for p in range(p_lo, p_hi + 1):
            rid = _row_id(p)
            if fade_in:
                ctx.fade_to(rid, self._target_op(p), self.p.fade_ms,
                            Ease.OutCubic)
            else:
                ctx.set_opacity(rid, self._target_op(p))
        self.live_ids.extend(ids)

    def _refade_rows(self, ctx: Scene):
        p_lo, p_hi = self._span()
        for p in range(p_lo, p_hi + 1):
            ctx.fade_to(_row_id(p), self._target_op(p), 300.0, Ease.InOutCubic)

    def _fade_in_meta(self, ctx: Scene):
        ctx.fade_to(ID_COVER, 1.0, self.p.fade_ms, Ease.OutCubic)
        for nid in (ID_INFO_0, ID_INFO_1, ID_INFO_2):
            ctx.fade_to(nid, 1.0, self.p.fade_ms, Ease.OutCubic)

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "list_scroll"

    def params_schema(self) -> Schema:
        return Schema([
            ("cover.max_size", ParamTy.Number, 380),
            ("cover.fill", ParamTy.Number, 0.62),
            ("cover.corner_radius", ParamTy.Number, 12),
            ("cover.shadow", ParamTy.Bool, True),
            ("cover.x_offset", ParamTy.Number, 0.0),
            ("cover.y_offset", ParamTy.Number, -0.06),
            ("background.blur_radius", ParamTy.Number, 48),
            ("background.brightness", ParamTy.Number, 0.55),
            ("background.saturation", ParamTy.Number, 1.15),
            ("background.vignette", ParamTy.Number, 0.35),
            ("lyric.panel_w", ParamTy.Number, 0.36),
            ("lyric.list_x", ParamTy.Number, 0.40),
            ("lyric.list_w", ParamTy.Number, 0.54),
            ("lyric.center_y", ParamTy.Number, 0.50),
            ("lyric.gap", ParamTy.Number, 64),
            ("lyric.font_family", ParamTy.Str, "auto"),
            ("lyric.font_size", ParamTy.Number, 30),
            ("lyric.cur_scale", ParamTy.Number, 1.35),
            ("lyric.color", ParamTy.Color, "#FFFFFF"),
            ("lyric.cur_weight", ParamTy.Number, 700),
            ("lyric.other_weight", ParamTy.Number, 400),
            ("lyric.dim_step", ParamTy.Number, 0.22),
            ("lyric.cur_opacity", ParamTy.Number, 1.0),
            ("lyric.rows_above", ParamTy.Number, 3),
            ("lyric.rows_below", ParamTy.Number, 3),
            ("lyric.scroll_ms", ParamTy.Number, 600),
            ("lyric.max_slide", ParamTy.Number, 4),
            ("lyric.fade_ms", ParamTy.Number, 450),
            ("lyric.advance_ms", ParamTy.Number, 0),
            ("lyric.paused_opacity", ParamTy.Number, 0.6),
            ("lyric.empty_text", ParamTy.Str, "纯音乐 · 请欣赏"),
            ("info.scale", ParamTy.Number, 0.52),
            ("info.alpha", ParamTy.Number, 0.62),
            ("info.gap", ParamTy.Number, 18),
        ])

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[list_scroll] {e}", file=sys.stderr)
        num = lambda p: merged_num(merged, p)
        txt = lambda p: merged_str(merged, p)
        boolean = lambda p: merged_bool(merged, p)

        p = Params()
        p.max_size = max(24.0, num("cover.max_size"))
        p.cover_fill = min(1.0, max(0.2, num("cover.fill")))
        p.corner_radius = max(0.0, num("cover.corner_radius"))
        p.shadow = boolean("cover.shadow")
        p.x_offset = min(0.5, max(-0.5, num("cover.x_offset")))
        p.y_offset = min(0.5, max(-0.5, num("cover.y_offset")))
        p.blur_sigma = min(250.0, max(0.0, num("background.blur_radius")))
        p.brightness = min(2.0, max(0.0, num("background.brightness")))
        p.saturation = min(2.0, max(0.0, num("background.saturation")))
        p.vignette = min(1.0, max(0.0, num("background.vignette")))
        p.panel_w = min(0.6, max(0.15, num("lyric.panel_w")))
        p.list_x = min(1.0, max(0.0, num("lyric.list_x")))
        p.list_w = min(1.0, max(0.1, num("lyric.list_w")))
        p.center_y = min(0.9, max(0.1, num("lyric.center_y")))
        p.gap = min(400.0, max(16.0, num("lyric.gap")))
        f = txt("lyric.font_family")
        p.font_family = "" if f == "auto" else f
        p.font_size = min(120.0, max(8.0, num("lyric.font_size")))
        p.cur_scale = min(2.5, max(1.0, num("lyric.cur_scale")))
        p.color = parse_color(txt("lyric.color")) or [1.0, 1.0, 1.0, 1.0]
        p.cur_weight = min(900.0, max(100.0, num("lyric.cur_weight")))
        p.other_weight = min(900.0, max(100.0, num("lyric.other_weight")))
        p.dim_step = min(1.0, max(0.0, num("lyric.dim_step")))
        p.cur_opacity = min(1.0, max(0.0, num("lyric.cur_opacity")))
        p.rows_above = int(min(8.0, max(0.0, num("lyric.rows_above"))))
        p.rows_below = int(min(8.0, max(0.0, num("lyric.rows_below"))))
        p.scroll_ms = min(3000.0, max(80.0, num("lyric.scroll_ms")))
        p.max_slide = min(30.0, max(1.0, num("lyric.max_slide")))
        p.fade_ms = min(3000.0, max(50.0, num("lyric.fade_ms")))
        p.advance_ms = int(min(2000.0, max(0.0, num("lyric.advance_ms"))))
        p.paused_opacity = min(1.0, max(0.0, num("lyric.paused_opacity")))
        p.empty_text = txt("lyric.empty_text")
        p.info_scale = min(1.5, max(0.3, num("info.scale")))
        p.info_alpha = min(1.0, max(0.0, num("info.alpha")))
        p.info_gap = min(200.0, max(0.0, num("info.gap")))
        self.p = p
        return True

    def resize(self, ctx: Scene, w: float, h: float):
        self.w, self.h = w, h
        self._layout_static(ctx)
        self._build_rows(ctx, True)
        for nid in (ID_COVER, ID_INFO_0, ID_INFO_1, ID_INFO_2):
            ctx.set_opacity(nid, 1.0)
        p_lo, p_hi = self._span()
        for p in range(p_lo, p_hi + 1):
            ctx.set_opacity(_row_id(p), self._target_op(p))

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self.lyrics = list(lyrics)
        self.track = track.clone()
        self.has_track = bool(track.title)
        self.cover = cover
        self.cur = 0
        self._layout_static(ctx)
        self._crossfade(ctx, True)
        self._fade_in_meta(ctx)

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass

    def on_pos(self, ctx: Scene, pos_ms: int):
        new = max(0, line_index_at(self.lyrics,
                                   pos_ms + self.p.advance_ms))
        if new == self.cur:
            return
        delta = new - self.cur
        self.cur = new
        if abs(delta) > self.p.max_slide:
            self._crossfade(ctx, True)
        else:
            self._slide(ctx, delta)

    def on_pause(self, ctx: Scene, paused: bool):
        if self.paused == paused:
            return
        self.paused = paused
        self._refade_rows(ctx)

    def on_disconnect(self, ctx: Scene):
        ids = list(self.live_ids) + [ID_COVER, ID_INFO_0, ID_INFO_1, ID_INFO_2]
        for nid in ids:
            ctx.fade_to(nid, 0.0, 500.0, Ease.InOutCubic)

    def tick(self, ctx: Scene, dt_ms: float):
        pass  # 行槽位动画全在 scene tick 结算
