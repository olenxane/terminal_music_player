"""video_wallpaper：本地视频循环播放作为壁纸底图。

ffmpeg 子进程解码原始 BGRA 帧（见 ../video.py），cover-fit 铺满全屏，
可叠加黑色压暗层与当前句+下一句双行歌词（复用 LyricPair）。
视频完全独立于音乐播放状态（keeps_visible），循环播放、恒静音。
"""
from __future__ import annotations

import sys

from ..scene import Fill, Node, Scene, TextAlign
from ..state import LyricLine, Track
from ..video import FFmpegDecoder
from . import ParamTy, Schema, merged_bool, merged_num, merged_str
from ._lyric_pair import (ID_CUR, ID_NEXT, ID_OLD_CUR, ID_OLD_NEXT,
                          LyricCfg, LyricPair, schema_items)

ID_DRAW = "video_draw"

# 无帧时的提示文字：未配置时给指引，其余透传解码器错误
HINT_NO_PATH = ("视频壁纸未配置：托盘「打开壁纸设置面板…」→ 方案选 "
                "video_wallpaper →「视频」组「浏览…」选择本地视频文件")


class Params:
    def __init__(self):
        self.path = ""
        self.ffmpeg_path = ""
        self.loop = True
        self.dim = 0.25
        self.fps = 0.0
        self.lyric_enabled = True


class VideoWallpaper:
    keeps_visible = True      # 音乐停止/未播放时壁纸不淡出（main.py 识别）
    uses_audio = False

    def __init__(self):
        self.p = Params()
        self.lyr = LyricPair()
        self.w = 0.0
        self.h = 0.0
        self.dec = FFmpegDecoder()
        self._bmp = None         # 当前帧位图，新帧到了就换旧放
        self._bmp_seq = 0
        self._ctx: Scene | None = None

    def __del__(self):
        try:
            self.dec.stop()
        except Exception:
            pass

    # ---------- Effect 接口 ----------

    def id(self) -> str:
        return "video_wallpaper"

    def params_schema(self) -> Schema:
        return Schema([
            ("video.path", ParamTy.Str, ""),
            ("video.ffmpeg_path", ParamTy.Str, ""),
            ("video.loop", ParamTy.Bool, True),
            ("video.dim", ParamTy.Number, 0.25),
            ("video.fps", ParamTy.Number, 0),
            # 键名必须与 lyrics_theme.json / 设置面板一致：video.lyric_enabled
            # （曾误写 lyric.enabled，导致面板「歌词显示」开关永不生效）
            ("video.lyric_enabled", ParamTy.Bool, True),
        ] + schema_items(38))

    def configure(self, params: dict) -> bool:
        errs = []
        merged = self.params_schema().merge(params, errs)
        for e in errs:
            print(f"[video_wallpaper] {e}", file=sys.stderr)
        num = lambda k: merged_num(merged, k)
        txt = lambda k: merged_str(merged, k)
        p = Params()
        p.path = txt("video.path").strip().strip('"')
        p.ffmpeg_path = txt("video.ffmpeg_path").strip().strip('"')
        p.loop = merged_bool(merged, "video.loop")
        p.dim = max(0.0, min(1.0, num("video.dim")))
        p.fps = max(0.0, min(240.0, num("video.fps")))
        p.lyric_enabled = merged_bool(merged, "video.lyric_enabled")
        self.p = p
        self.lyr.cfg = LyricCfg(merged)
        if self._ctx is not None:
            self._sync_decoder()
        return True

    def _sync_decoder(self):
        """按当前参数与画布尺寸启动/更新解码器（参数未变时解码器自动跳过）。"""
        self.dec.configure(self.p.path, self.p.ffmpeg_path, self.p.loop,
                           self.p.fps, int(self.w), int(self.h))

    def _layout(self, ctx: Scene):
        self._ctx = ctx
        ctx.set(ID_DRAW, Node.rect(Fill.DRAW, self._draw, 0.0, 0.0,
                                   self.w, self.h))
        show = self.p.lyric_enabled
        if show:
            top = self.h - self.lyr.height() - max(24.0, self.h * 0.045)
            self.lyr.place(self.w * 0.1, top, self.w * 0.8)
            self.lyr.ensure_ghosts(ctx)
            self.lyr.build(ctx, False)
        for nid in (ID_CUR, ID_NEXT, ID_OLD_CUR, ID_OLD_NEXT):
            n = ctx.get(nid)
            if n is not None:
                n.visible = show

    def _hint_text(self) -> str:
        err = self.dec.error
        if not self.p.path:
            return HINT_NO_PATH
        if err:
            return err
        return "视频加载中…"

    def _draw(self, r, canvas, x0, y0, w, h, s, alpha):
        W, H = canvas.size
        seq, data, fw, fh = self.dec.frame()
        if data is not None:
            if seq != self._bmp_seq or self._bmp is None:
                self._release_bmp()
                self._bmp = r.upload_bytes(data, fw, fh)
                self._bmp_seq = seq
            if self._bmp is not None:
                canvas.draw_bitmap(self._bmp, 0.0, 0.0, W, H, alpha)
            else:
                canvas.fill_rect(0.0, 0.0, W, H, (0.0, 0.0, 0.0, 1.0), alpha)
        else:
            self._release_bmp()
            canvas.fill_rect(0.0, 0.0, W, H, (0.0, 0.0, 0.0, 1.0), alpha)
        if self.p.dim > 0.0:
            canvas.fill_rect(0.0, 0.0, W, H, (0.0, 0.0, 0.0, 1.0),
                             self.p.dim * alpha)
        # 无画面（或上一帧之后出错）时给提示；decode 出错但末帧仍在则一并显示
        if data is None or self.dec.error:
            hint = self._hint_text()
            if hint:
                size = max(16.0, H * 0.022)
                canvas.draw_text(hint, W * 0.1, H * 0.5 - size, W * 0.8,
                                 size * 2.0, size, color=(1.0, 1.0, 1.0, 1.0),
                                 alpha=0.8 * alpha, align=TextAlign.Center,
                                 shadow=(2.0, 0.6))

    def _release_bmp(self):
        if self._bmp is not None:
            try:
                self._bmp.release()
            except Exception:
                pass
            self._bmp = None

    def resize(self, ctx: Scene, w: float, h: float):
        self.w, self.h = w, h
        self._layout(ctx)
        self._sync_decoder()

    def on_track(self, ctx: Scene, track: Track, lyrics: list[LyricLine],
                 cover):
        self._ctx = ctx
        self.lyr.on_track(ctx, lyrics)

    def on_line(self, ctx: Scene, index: int, pos_ms: int):
        pass

    def on_pos(self, ctx: Scene, pos_ms: int):
        self.lyr.on_pos(ctx, pos_ms)

    def on_pause(self, ctx: Scene, paused: bool):
        self.lyr.on_pause(ctx, paused)

    def on_disconnect(self, ctx: Scene):
        self.lyr.on_disconnect(ctx)

    def tick(self, ctx: Scene, dt_ms: float):
        self._ctx = ctx
        # 解码器在产帧 → 逐帧重画；否则交给歌词补间驱动
        ctx.continuous = self.dec.producing
