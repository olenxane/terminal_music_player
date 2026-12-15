"""托盘「设置」弹出的原生 Win32 配置面板（对照 settings.rs）。

零 GUI 框架：面板直接读写 lyrics_theme.json，生效靠主循环 mtime 热重载（≤1s）。
布局：左右两列；左列 = 动效/全局/封面/背景，右列 = 当前动效的歌词参数
（list_scroll 额外有「曲目信息」组）。
控件：数字/字符串/颜色 → EDIT；布尔 → AUTOCHECKBOX；layout/effect → COMBOBOX。
"""
from __future__ import annotations

import ctypes
import json

from . import win32 as w
from .config import write_theme_atomic
from .effects import parse_color
from .window import main_thread_id

WM_OPEN_SETTINGS = w.WM_APP + 0x100
WM_SETTINGS_CLOSED = w.WM_APP + 0x101

CLASS = "LyricWallpaperSettings"
IDC_SAVE = 100
IDC_CLOSE = 101
IDCTL_BASE = 200
IDC_BROWSE_BASE = 300     # Ctrl.Path 的「浏览…」按钮：基址 + 控件序号
CBN_SELCHANGE = 1         # 组合框通知码（HIWORD(wParam)）：选中项已改变

# ---------- 字段描述表 ----------

class Ctrl:
    Num = 0
    Bool = 1
    Color = 2
    Str = 3
    Choice = 4
    Path = 5   # 文本框 + 「浏览…」按钮（视频文件选择）


class Field:
    __slots__ = ("label", "seg", "key", "global_", "ctrl", "opts",
                 "disp_default", "default_bool")

    def __init__(self, label, seg, key, global_, ctrl, opts=None,
                 disp_default="", default_bool=False):
        self.label = label
        self.seg = seg            # "global"|"cover"|"background"|"lyric"|"@effect"
        self.key = key
        self.global_ = global_
        self.ctrl = ctrl
        self.opts = opts or []
        self.disp_default = disp_default
        self.default_bool = default_bool


F_EFFECT = [
    Field("方案", "@effect", "effect", False, Ctrl.Choice,
          ["cover_fade", "list_scroll", "stack_flip", "beat_pulse",
           "vinyl_spectrum", "aurora_wave", "starfield", "kinetic_type",
           "video_wallpaper"],
          "cover_fade"),
]
F_GLOBAL = [
    Field("帧率上限 fps", "global", "fps_cap", True, Ctrl.Num, disp_default="30"),
    Field("渲染分辨率比例", "global", "surface_scale", True, Ctrl.Num, disp_default="1.0"),
    Field("整体不透明度", "global", "opacity", True, Ctrl.Num, disp_default="1.0"),
    Field("淡入淡出时长 ms", "global", "visibility_fade_ms", True, Ctrl.Num, disp_default="400"),
    Field("暂停时歌词亮度", "global", "paused_opacity", True, Ctrl.Num, disp_default="0.6"),
]
F_SPECTRUM_BAR = [
    Field("显示底部频谱条", "spectrum_bar", "enabled", True, Ctrl.Bool, default_bool=False),
    Field("频谱条高度 px", "spectrum_bar", "height", True, Ctrl.Num, disp_default="70"),
    Field("频谱条不透明度", "spectrum_bar", "opacity", True, Ctrl.Num, disp_default="0.75"),
    Field("低频色", "spectrum_bar", "color_low", True, Ctrl.Color, disp_default="#FFFFFF"),
    Field("高频色", "spectrum_bar", "color_high", True, Ctrl.Color, disp_default="#8CBFFF"),
]
F_COVER = [
    Field("封面最大边长 px", "cover", "max_size", False, Ctrl.Num, disp_default="420"),
    Field("封面圆角 px", "cover", "corner_radius", False, Ctrl.Num, disp_default="10"),
    Field("封面投影", "cover", "shadow", False, Ctrl.Bool, default_bool=True),
    Field("封面横向偏移", "cover", "x_offset", False, Ctrl.Num, disp_default="0"),
    Field("封面纵向偏移", "cover", "y_offset", False, Ctrl.Num, disp_default="-0.04"),
]
F_BG = [
    Field("背景模糊半径", "background", "blur_radius", False, Ctrl.Num, disp_default="48"),
    Field("背景亮度", "background", "brightness", False, Ctrl.Num, disp_default="0.55"),
    Field("背景饱和度", "background", "saturation", False, Ctrl.Num, disp_default="1.15"),
    Field("背景暗角强度", "background", "vignette", False, Ctrl.Num, disp_default="0.35"),
]
F_LYRIC = [
    Field("歌词布局", "lyric", "layout", False, Ctrl.Choice,
          ["dual", "split", "joined"], "dual"),
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="32"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("当前行字重", "lyric", "cur_weight", False, Ctrl.Num, disp_default="650"),
    Field("预览行字重", "lyric", "next_weight", False, Ctrl.Num, disp_default="400"),
    Field("左侧锚点 X", "lyric", "cur_pos_x", False, Ctrl.Num, disp_default="0.21"),
    Field("左侧锚点 Y", "lyric", "cur_pos_y", False, Ctrl.Num, disp_default="0.78"),
    Field("右侧锚点 X", "lyric", "next_pos_x", False, Ctrl.Num, disp_default="0.72"),
    Field("右侧锚点 Y", "lyric", "next_pos_y", False, Ctrl.Num, disp_default="0.77"),
    Field("歌词行最大宽", "lyric", "dual_max_width", False, Ctrl.Num, disp_default="0.34"),
    Field("预览行不透明度", "lyric", "next_opacity", False, Ctrl.Num, disp_default="0.7"),
    Field("预览行缩放", "lyric", "next_scale", False, Ctrl.Num, disp_default="0.92"),
    Field("底部边距 px", "lyric", "bottom_margin", False, Ctrl.Num, disp_default="40"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
    Field("淡入 ms", "lyric", "fade_in_ms", False, Ctrl.Num, disp_default="500"),
    Field("淡出 ms", "lyric", "fade_out_ms", False, Ctrl.Num, disp_default="400"),
]
F_LYRIC_SCROLL = [
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="30"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("当前行缩放", "lyric", "cur_scale", False, Ctrl.Num, disp_default="1.35"),
    Field("当前行字重", "lyric", "cur_weight", False, Ctrl.Num, disp_default="700"),
    Field("其他行字重", "lyric", "other_weight", False, Ctrl.Num, disp_default="400"),
    Field("行距 px", "lyric", "gap", False, Ctrl.Num, disp_default="64"),
    Field("上方行数", "lyric", "rows_above", False, Ctrl.Num, disp_default="3"),
    Field("下方行数", "lyric", "rows_below", False, Ctrl.Num, disp_default="3"),
    Field("列表左缘", "lyric", "list_x", False, Ctrl.Num, disp_default="0.4"),
    Field("列表宽", "lyric", "list_w", False, Ctrl.Num, disp_default="0.54"),
    Field("中心高度", "lyric", "center_y", False, Ctrl.Num, disp_default="0.5"),
    Field("每行透明度衰减", "lyric", "dim_step", False, Ctrl.Num, disp_default="0.22"),
    Field("滚动时长 ms", "lyric", "scroll_ms", False, Ctrl.Num, disp_default="600"),
    Field("跳变阈值(行)", "lyric", "max_slide", False, Ctrl.Num, disp_default="4"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
    Field("暂停时歌词亮度", "lyric", "paused_opacity", False, Ctrl.Num, disp_default="0.6"),
]
F_INFO = [
    Field("信息字号比例", "info", "scale", False, Ctrl.Num, disp_default="0.52"),
    Field("信息透明度", "info", "alpha", False, Ctrl.Num, disp_default="0.62"),
    Field("信息上边距 px", "info", "gap", False, Ctrl.Num, disp_default="18"),
]

F_BEAT_BG = [
    Field("底色", "background", "color", False, Ctrl.Color, disp_default="#0B0B12"),
    Field("光斑强度", "background", "glow", False, Ctrl.Num, disp_default="0.55"),
    Field("光斑大小", "background", "glow_size", False, Ctrl.Num, disp_default="0.75"),
]
F_BEAT_LYRIC = [
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="64"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("强调色(auto=封面)", "lyric", "accent_color", False, Ctrl.Str, disp_default="auto"),
    Field("字重", "lyric", "weight", False, Ctrl.Num, disp_default="700"),
    Field("中心高度", "lyric", "center_y", False, Ctrl.Num, disp_default="0.48"),
    Field("最大行宽", "lyric", "max_width", False, Ctrl.Num, disp_default="0.8"),
    Field("字间距", "lyric", "letter_spacing", False, Ctrl.Num, disp_default="0.06"),
    Field("单字弹出 ms", "lyric", "pop_ms", False, Ctrl.Num, disp_default="260"),
    Field("逐字占句时长比", "lyric", "reveal_ratio", False, Ctrl.Num, disp_default="0.6"),
    Field("逐字最长 ms", "lyric", "max_reveal_ms", False, Ctrl.Num, disp_default="2500"),
    Field("弹出上浮量", "lyric", "rise", False, Ctrl.Num, disp_default="0.35"),
    Field("节拍跳动幅度", "lyric", "beat_scale", False, Ctrl.Num, disp_default="0.06"),
    Field("退场 ms", "lyric", "exit_ms", False, Ctrl.Num, disp_default="450"),
    Field("显示下一句", "lyric", "show_next", False, Ctrl.Bool, default_bool=True),
    Field("下一句不透明度", "lyric", "next_opacity", False, Ctrl.Num, disp_default="0.38"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
    Field("暂停时歌词亮度", "lyric", "paused_opacity", False, Ctrl.Num, disp_default="0.6"),
]
F_VINYL_BG = [
    Field("背景模糊半径", "background", "blur_radius", False, Ctrl.Num, disp_default="60"),
    Field("背景亮度", "background", "brightness", False, Ctrl.Num, disp_default="0.42"),
    Field("背景饱和度", "background", "saturation", False, Ctrl.Num, disp_default="1.2"),
    Field("背景暗角强度", "background", "vignette", False, Ctrl.Num, disp_default="0.45"),
]
F_VINYL_DISC = [
    Field("唱片大小", "disc", "size", False, Ctrl.Num, disp_default="0.36"),
    Field("唱片中心高度", "disc", "center_y", False, Ctrl.Num, disp_default="0.42"),
    Field("封面标签比例", "disc", "label_ratio", False, Ctrl.Num, disp_default="0.62"),
    Field("转速 rpm", "disc", "rpm", False, Ctrl.Num, disp_default="12"),
    Field("节拍缩放", "disc", "beat_zoom", False, Ctrl.Num, disp_default="0.035"),
    Field("环形频谱柱数", "ring", "bars", False, Ctrl.Num, disp_default="120"),
    Field("环形频谱长度", "ring", "length", False, Ctrl.Num, disp_default="0.32"),
    Field("环形线宽", "ring", "width", False, Ctrl.Num, disp_default="4"),
    Field("环形不透明度", "ring", "opacity", False, Ctrl.Num, disp_default="0.9"),
    Field("环形颜色(auto)", "ring", "color", False, Ctrl.Str, disp_default="auto"),
    Field("节拍光环", "ring", "ripple", False, Ctrl.Bool, default_bool=True),
]
F_VINYL_LYRIC = [
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="34"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("下一句不透明度", "lyric", "next_opacity", False, Ctrl.Num, disp_default="0.5"),
    Field("淡入淡出 ms", "lyric", "fade_ms", False, Ctrl.Num, disp_default="450"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
]

F_PAIR_LYRIC = [
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="36"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("歌词中心高度", "lyric", "center_y", False, Ctrl.Num, disp_default="0.6"),
    Field("下一句不透明度", "lyric", "next_opacity", False, Ctrl.Num, disp_default="0.5"),
    Field("淡入淡出 ms", "lyric", "fade_ms", False, Ctrl.Num, disp_default="450"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
]
F_AURORA = [
    Field("顶部底色", "background", "top", False, Ctrl.Color, disp_default="#05070F"),
    Field("底部底色", "background", "bottom", False, Ctrl.Color, disp_default="#0C0A1A"),
    Field("波带颜色(auto)", "wave", "color", False, Ctrl.Str, disp_default="auto"),
    Field("波带条数", "wave", "bands", False, Ctrl.Num, disp_default="4"),
    Field("振幅", "wave", "amplitude", False, Ctrl.Num, disp_default="0.12"),
    Field("厚度", "wave", "thickness", False, Ctrl.Num, disp_default="0.16"),
    Field("流动速度", "wave", "speed", False, Ctrl.Num, disp_default="0.25"),
    Field("波带中心高度", "wave", "center_y", False, Ctrl.Num, disp_default="0.38"),
    Field("不透明度", "wave", "opacity", False, Ctrl.Num, disp_default="0.75"),
    Field("模糊", "wave", "blur", False, Ctrl.Num, disp_default="18"),
]
F_STARS = [
    Field("底色", "background", "color", False, Ctrl.Color, disp_default="#05060F"),
    Field("星云强度", "background", "nebula", False, Ctrl.Num, disp_default="0.45"),
    Field("星云颜色(auto)", "background", "nebula_color", False, Ctrl.Str, disp_default="auto"),
    Field("星点数量", "stars", "count", False, Ctrl.Num, disp_default="260"),
    Field("飞行速度", "stars", "speed", False, Ctrl.Num, disp_default="0.25"),
    Field("节拍冲刺", "stars", "boost", False, Ctrl.Num, disp_default="2.5"),
    Field("星点大小", "stars", "size", False, Ctrl.Num, disp_default="2.4"),
    Field("拖尾", "stars", "trail", False, Ctrl.Num, disp_default="0.8"),
    Field("暂停漂浮速度", "stars", "idle_speed", False, Ctrl.Num, disp_default="0.05"),
]

F_STACK_CARD = [
    Field("最多卡片数", "card", "max_cards", False, Ctrl.Num, disp_default="6"),
    Field("卡片最大宽", "card", "max_width", False, Ctrl.Num, disp_default="0.5"),
    Field("最大倾角", "card", "max_tilt", False, Ctrl.Num, disp_default="9"),
    Field("甩入角度", "card", "flip_deg", False, Ctrl.Num, disp_default="80"),
    Field("甩入时长 ms", "card", "flip_ms", False, Ctrl.Num, disp_default="700"),
    Field("淡出时长 ms", "card", "fade_ms", False, Ctrl.Num, disp_default="500"),
    Field("每层变暗", "card", "dim_step", False, Ctrl.Num, disp_default="0.16"),
    Field("卡片底色", "card", "bg", False, Ctrl.Color, disp_default="#FFFFFF1F"),
    Field("当前卡底色", "card", "cur_bg", False, Ctrl.Color, disp_default="#FFFFFF38"),
    Field("圆角 px", "card", "radius", False, Ctrl.Num, disp_default="14"),
    Field("卡片投影", "card", "shadow", False, Ctrl.Bool, default_bool=True),
]
F_STACK_LYRIC = [
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="34"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("字重", "lyric", "weight", False, Ctrl.Num, disp_default="700"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
    Field("暂停时歌词亮度", "lyric", "paused_opacity", False, Ctrl.Num, disp_default="0.6"),
]

F_KINETIC_LYRIC = [
    Field("底色", "background", "color", False, Ctrl.Color, disp_default="#000000"),
    Field("字号", "lyric", "font_size", False, Ctrl.Num, disp_default="96"),
    Field("字体(auto=系统)", "lyric", "font_family", False, Ctrl.Str, disp_default="auto"),
    Field("颜色 #RRGGBB(AA)", "lyric", "color", False, Ctrl.Color, disp_default="#FFFFFF"),
    Field("强调色(auto=封面)", "lyric", "accent_color", False, Ctrl.Str, disp_default="#D01212"),
    Field("字重", "lyric", "weight", False, Ctrl.Num, disp_default="800"),
    Field("堆叠左缘", "lyric", "col_x", False, Ctrl.Num, disp_default="0.22"),
    Field("堆叠最大宽", "lyric", "max_width", False, Ctrl.Num, disp_default="0.46"),
    Field("当前句高度", "lyric", "anchor_y", False, Ctrl.Num, disp_default="0.62"),
    Field("小字缩放", "lyric", "small_scale", False, Ctrl.Num, disp_default="0.5"),
    Field("小字概率", "lyric", "small_chance", False, Ctrl.Num, disp_default="0.4"),
    Field("强调词概率", "lyric", "red_chance", False, Ctrl.Num, disp_default="0.5"),
    Field("旧行逐行变暗", "lyric", "dim_step", False, Ctrl.Num, disp_default="0"),
    Field("入场 ms", "lyric", "enter_ms", False, Ctrl.Num, disp_default="260"),
    Field("提前量 ms", "lyric", "advance_ms", False, Ctrl.Num, disp_default="0"),
    Field("暂停时歌词亮度", "lyric", "paused_opacity", False, Ctrl.Num, disp_default="0.6"),
]
F_KINETIC_SIDE = [
    Field("堆满几行后竖排", "side", "stack_rows", False, Ctrl.Num, disp_default="5"),
    Field("翻转 ms", "side", "flip_ms", False, Ctrl.Num, disp_default="650"),
    Field("竖排长度(屏高)", "side", "length", False, Ctrl.Num, disp_default="0.85"),
    Field("竖排最大放大", "side", "max_scale", False, Ctrl.Num, disp_default="3"),
    Field("与堆叠间距", "side", "gap", False, Ctrl.Num, disp_default="0.03"),
    Field("竖排中心高度", "side", "center_y", False, Ctrl.Num, disp_default="0.48"),
]
F_KINETIC_CAM = [
    Field("鼓点镜头缩放", "camera", "enabled", False, Ctrl.Bool,
          default_bool=True),
    Field("最缩小", "camera", "min", False, Ctrl.Num, disp_default="0.93"),
    Field("最放大", "camera", "max", False, Ctrl.Num, disp_default="1.1"),
    Field("镜头跟随 ms", "camera", "ease_ms", False, Ctrl.Num, disp_default="280"),
    Field("镜头中心 X", "camera", "center_x", False, Ctrl.Num, disp_default="0.5"),
    Field("镜头中心 Y", "camera", "center_y", False, Ctrl.Num, disp_default="0.44"),
]

F_VIDEO = [
    Field("视频文件", "video", "path", False, Ctrl.Path, disp_default=""),
    Field("ffmpeg 路径(空=自动)", "video", "ffmpeg_path", False, Ctrl.Path,
          disp_default=""),
    Field("循环播放", "video", "loop", False, Ctrl.Bool, default_bool=True),
    Field("歌词显示", "video", "lyric_enabled", False, Ctrl.Bool,
          default_bool=True),
    Field("画面压暗", "video", "dim", False, Ctrl.Num, disp_default="0.25"),
    Field("帧率覆盖(0=自动)", "video", "fps", False, Ctrl.Num, disp_default="0"),
]

_L_LEFT_BASE = [("动效", F_EFFECT), ("全局", F_GLOBAL), ("底部频谱条", F_SPECTRUM_BAR)]
_L_COVER_FADE = [("歌词", F_LYRIC)]
_L_LIST_SCROLL = [("歌词", F_LYRIC_SCROLL), ("曲目信息", F_INFO)]


def _cols_for(effect_id: str):
    if effect_id == "beat_pulse":
        return [_L_LEFT_BASE, [("背景", F_BEAT_BG), ("歌词", F_BEAT_LYRIC)]]
    if effect_id == "vinyl_spectrum":
        return [_L_LEFT_BASE + [("背景", F_VINYL_BG)],
                [("唱片与频谱", F_VINYL_DISC), ("歌词", F_VINYL_LYRIC)]]
    if effect_id == "stack_flip":
        return [_L_LEFT_BASE + [("背景", F_BG)],
                [("卡片", F_STACK_CARD), ("歌词", F_STACK_LYRIC)]]
    if effect_id == "aurora_wave":
        return [_L_LEFT_BASE, [("极光", F_AURORA), ("歌词", F_PAIR_LYRIC)]]
    if effect_id == "starfield":
        return [_L_LEFT_BASE, [("星空", F_STARS), ("歌词", F_PAIR_LYRIC)]]
    if effect_id == "kinetic_type":
        return [_L_LEFT_BASE + [("竖排巨字", F_KINETIC_SIDE),
                                ("鼓点镜头", F_KINETIC_CAM)],
                [("歌词", F_KINETIC_LYRIC)]]
    if effect_id == "video_wallpaper":
        return [_L_LEFT_BASE, [("视频", F_VIDEO), ("歌词", F_PAIR_LYRIC)]]
    left = [("动效", F_EFFECT), ("全局", F_GLOBAL), ("封面", F_COVER),
            ("背景", F_BG), ("底部频谱条", F_SPECTRUM_BAR)]
    return [left, _L_LIST_SCROLL if effect_id == "list_scroll" else _L_COVER_FADE]


def _content_height(effect_id: str) -> int:
    rows = max(sum(len(f) * 30 + 24 for _, f in groups)
               for groups in _cols_for(effect_id))
    return 14 + rows


def _content_width() -> int:
    return 14 * 2 + 2 * 308 + 28


def _fmt_num(v: float) -> str:
    if abs(v - round(v)) < 1e-9 and abs(v) < 1e15:
        return str(int(v))
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s


def _field_value(root: dict, effect_id: str, f: Field):
    if f.seg == "@effect":
        return root.get("effect")
    if f.global_:
        base = root.get("global")
        if f.seg != "global":
            base = (base or {}).get(f.seg)
    else:
        base = (root.get(effect_id) or {}).get(f.seg)
    return (base or {}).get(f.key)


# ---------- 面板状态（按 hwnd 注册，替代 Rust 的 GWLP_USERDATA 裸指针） ----------

class PanelState:
    def __init__(self, path, effect_id, root):
        self.path = path
        self.effect_id = effect_id
        self.root = root
        self.ctrls = []          # [(field, hwnd)]
        self.font = 0
        self.font_bold = 0


_panels: dict[int, PanelState] = {}
# CreateWindow lpCreateParams 传入 id(ps)，WM_CREATE 时按此取回（避免 py_object 指针段错误）
_pending_panels: dict[int, PanelState] = {}
_panel_wndproc_ref = None
_panel_class_registered = False


class Panel:
    """单例管理器：已开着就只拉到前台。"""

    def __init__(self):
        self.hwnd = 0

    def mark_closed(self, hwnd: int):
        if self.hwnd == hwnd:
            self.hwnd = 0

    def open(self, theme):
        if self.hwnd and w.user32.IsWindow(self.hwnd):
            _bring_front(self.hwnd)
            return
        h = _create_window(theme)
        if h:
            self.hwnd = h
            _bring_front(h)
        else:
            print("[settings] 面板创建失败", flush=True)


def _bring_front(hwnd):
    w.user32.ShowWindow(hwnd, w.SW_SHOW)
    w.user32.SetForegroundWindow(hwnd)
    w.user32.BringWindowToTop(hwnd)


def _scale(v: int, dpi: int) -> int:
    return v * dpi // 96


def _make_font(dpi: int, weight: int) -> int:
    px = -(9 * dpi // 72)
    return w.gdi32.CreateFontW(px, 0, 0, 0, weight, 0, 0, 0,
                               w.DEFAULT_CHARSET, 0, 0,
                               w.CLEARTYPE_QUALITY, 0, "Microsoft YaHei UI")


def _register_class(hinst):
    global _panel_class_registered, _panel_wndproc_ref
    if _panel_class_registered:
        return
    _panel_class_registered = True

    @w.WNDPROC
    def panel_wndproc(hwnd, msg, wp, lp):
        if msg == w.WM_CREATE:
            cs = ctypes.cast(lp, ctypes.POINTER(w.CREATESTRUCTW)).contents
            ps = _pending_panels.pop(cs.lpCreateParams, None)
            if ps is None:
                return 0
            _panels[hwnd] = ps
            dpi = w.user32.GetDpiForSystem()
            _build_controls(hwnd, ps, dpi, hinst_holder[0])
            _add_buttons(hwnd, ps)
            return 0
        if msg == w.WM_COMMAND:
            cid = wp & 0xFFFF
            notify = (wp >> 16) & 0xFFFF
            ps = _panels.get(hwnd)
            if cid == IDC_SAVE and ps is not None:
                _do_save(hwnd, ps)
                return 0
            if cid == IDC_CLOSE:
                w.user32.DestroyWindow(hwnd)
                return 0
            if (ps is not None and notify == CBN_SELCHANGE and
                    IDCTL_BASE <= cid < IDCTL_BASE + len(ps.ctrls)):
                f, h = ps.ctrls[cid - IDCTL_BASE]
                if f.seg == "@effect":
                    _on_effect_change(hwnd, ps, h)
                return 0
            if (ps is not None and
                    IDC_BROWSE_BASE <= cid <
                    IDC_BROWSE_BASE + len(ps.ctrls)):
                _browse_for(ps, hwnd, cid - IDC_BROWSE_BASE)
                return 0
            return w.user32.DefWindowProcW(hwnd, msg, wp, lp)
        if msg == w.WM_CLOSE:
            w.user32.DestroyWindow(hwnd)
            return 0
        if msg == w.WM_DESTROY:
            ps = _panels.pop(hwnd, None)
            if ps is not None:
                if ps.font:
                    w.gdi32.DeleteObject(ps.font)
                if ps.font_bold:
                    w.gdi32.DeleteObject(ps.font_bold)
            w.user32.PostThreadMessageW(main_thread_id(), WM_SETTINGS_CLOSED,
                                        0, hwnd)
            return 0
        return w.user32.DefWindowProcW(hwnd, msg, wp, lp)

    _panel_wndproc_ref = panel_wndproc
    wc = w.WNDCLASSW()
    wc.lpfnWndProc = panel_wndproc
    wc.hInstance = hinst
    wc.lpszClassName = CLASS
    wc.hbrBackground = w.COLOR_WINDOW + 1
    w.user32.RegisterClassW(ctypes.byref(wc))


# hinst 全局保存：panel_wndproc 闭包引用
hinst_holder = [0]


def _mk(parent, cls, text, style, ex, x, y, cw, ch, cid, hinst, font):
    hwnd = w.user32.CreateWindowExW(ex, cls, text, style, x, y, cw, ch,
                                    parent, cid, hinst, None)
    if hwnd and font:
        w.user32.SendMessageW(hwnd, w.WM_SETFONT, font, 1)
    return hwnd


def _build_controls(hwnd, ps: PanelState, dpi: int, hinst: int):
    s = lambda v: _scale(v, dpi)
    label_w = s(136)
    ctrl_x = s(140)
    ctrl_w = s(168)
    row_h = s(30)
    head_h = s(24)
    col_w = s(308)
    col_gap = s(28)
    margin = s(14)
    child_style = w.WS_CHILD | w.WS_VISIBLE | w.WS_TABSTOP

    for ci, groups in enumerate(_cols_for(ps.effect_id)):
        col_x = margin + ci * (col_w + col_gap)
        y = margin
        for head, fields in groups:
            _mk(hwnd, "STATIC", head, w.WS_CHILD | w.WS_VISIBLE, 0,
                col_x, y + s(2), col_w, s(18), 0, hinst, ps.font_bold)
            y += head_h
            for f in fields:
                _mk(hwnd, "STATIC", f.label, w.WS_CHILD | w.WS_VISIBLE, 0,
                    col_x, y + s(4), label_w, s(18), 0, hinst, ps.font)
                cid = IDCTL_BASE + len(ps.ctrls)
                val = _field_value(ps.root, ps.effect_id, f)
                if f.ctrl == Ctrl.Bool:
                    on = bool(val) if val is not None else f.default_bool
                    h = _mk(hwnd, "BUTTON", "",
                            child_style | w.BS_AUTOCHECKBOX, 0,
                            col_x + ctrl_x, y, s(20), s(20), cid, hinst, ps.font)
                    w.user32.SendMessageW(h, w.BM_SETCHECK, 1 if on else 0, 0)
                elif f.ctrl == Ctrl.Choice:
                    h = _mk(hwnd, "COMBOBOX", "",
                            child_style | w.CBS_DROPDOWNLIST | w.WS_VSCROLL, 0,
                            col_x + ctrl_x, y, ctrl_w, s(120), cid, hinst, ps.font)
                    cur = str(val) if val is not None else f.disp_default
                    sel = 0
                    for i, o in enumerate(f.opts):
                        if o == cur:
                            sel = i
                        buf = ctypes.c_wchar_p(o)
                        w.user32.SendMessageW(h, w.CB_ADDSTRING, 0,
                                              ctypes.cast(buf, ctypes.c_void_p).value)
                    w.user32.SendMessageW(h, w.CB_SETCURSEL, sel, 0)
                elif f.ctrl == Ctrl.Path:
                    # 文本框缩短，右侧留「浏览…」按钮
                    btn_w = s(52)
                    text = str(val) if isinstance(val, str) else f.disp_default
                    h = _mk(hwnd, "EDIT", text,
                            child_style | w.ES_AUTOHSCROLL | w.ES_LEFT,
                            w.WS_EX_CLIENTEDGE,
                            col_x + ctrl_x, y, ctrl_w - btn_w - s(6), s(22),
                            cid, hinst, ps.font)
                    _mk(hwnd, "BUTTON", "浏览…",
                        child_style | w.BS_PUSHBUTTON, 0,
                        col_x + ctrl_x + ctrl_w - btn_w, y, btn_w, s(22),
                        IDC_BROWSE_BASE + len(ps.ctrls), hinst, ps.font)
                else:
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        text = _fmt_num(float(val))
                    elif isinstance(val, str):
                        text = val
                    elif isinstance(val, bool):
                        text = str(val).lower()
                    else:
                        text = f.disp_default
                    h = _mk(hwnd, "EDIT", text,
                            child_style | w.ES_AUTOHSCROLL | w.ES_LEFT,
                            w.WS_EX_CLIENTEDGE,
                            col_x + ctrl_x, y, ctrl_w, s(22), cid, hinst, ps.font)
                ps.ctrls.append((f, h))
                y += row_h


def _read_ctrl(f: Field, hwnd: int):
    if f.ctrl == Ctrl.Bool:
        return w.user32.SendMessageW(hwnd, w.BM_GETCHECK, 0, 0) == 1
    if f.ctrl == Ctrl.Choice:
        i = w.user32.SendMessageW(hwnd, w.CB_GETCURSEL, 0, 0)
        i = max(0, min(int(i), len(f.opts) - 1))
        return f.opts[i]
    buf = (ctypes.c_wchar * 256)()
    w.user32.SendMessageW(hwnd, w.WM_GETTEXT, 256, ctypes.addressof(buf))
    text = buf.value.strip()
    if f.ctrl == Ctrl.Path:
        # 容忍「复制文件地址」带上的引号；留空即清除
        return text.strip('"').strip()
    if f.ctrl == Ctrl.Num:
        try:
            v = float(text)
        except ValueError:
            raise ValueError(f"「{f.label}」需要数字，当前是 {text!r}")
        return int(v) if abs(v - round(v)) < 1e-9 and abs(v) < 9e15 else v
    if f.ctrl == Ctrl.Color:
        if parse_color(text) is None:
            raise ValueError(f"「{f.label}」需要 #RRGGBB 或 #RRGGBBAA，当前是 {text!r}")
        return text
    return text


_VIDEO_FILTER = (
    "视频文件\x00*.mp4;*.mkv;*.avi;*.webm;*.mov;*.flv;*.m4v;*.wmv;"
    "*.ts;*.m2ts\x00所有文件\x00*.*\x00\x00")


_EXE_FILTER = "可执行文件\x00*.exe\x00所有文件\x00*.*\x00\x00"


def _browse_for(ps: PanelState, parent: int, idx: int):
    """「浏览…」按钮：弹出文件对话框，选中后回填对应文本框。"""
    if not (0 <= idx < len(ps.ctrls)):
        return
    f, h_edit = ps.ctrls[idx]
    # ffmpeg 路径选 .exe，其余按视频文件过滤
    is_exe = f.key == "ffmpeg_path"
    filter_buf = ctypes.create_unicode_buffer(
        _EXE_FILTER if is_exe else _VIDEO_FILTER)
    file_buf = ctypes.create_unicode_buffer(1024)
    # 以当前文本框内容为初始值（路径含目录时对话框直接落在该目录）
    cur = (ctypes.c_wchar * 1024)()
    w.user32.SendMessageW(h_edit, w.WM_GETTEXT, 1024,
                          ctypes.addressof(cur))
    if cur.value:
        file_buf.value = cur.value
    ofn = w.OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(w.OPENFILENAMEW)
    ofn.hwndOwner = parent
    ofn.hInstance = hinst_holder[0]
    ofn.lpstrFilter = ctypes.cast(filter_buf, ctypes.c_void_p)
    ofn.lpstrFile = ctypes.cast(file_buf, ctypes.c_void_p)
    ofn.nMaxFile = len(file_buf)
    # c_void_p 字段不能接受 Python str（抛 TypeError，ctypes 回调会静默吞掉，
    # 曾导致浏览按钮点击无效）；必须与 filter/file 一样用显式缓冲区传指针
    title_buf = ctypes.create_unicode_buffer(
        "选择 ffmpeg 可执行文件" if is_exe else "选择视频文件")
    ofn.lpstrTitle = ctypes.cast(title_buf, ctypes.c_void_p)
    ofn.Flags = (w.OFN_FILEMUSTEXIST | w.OFN_PATHMUSTEXIST |
                 w.OFN_HIDEREADONLY)
    if w.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        w.user32.SetWindowTextW(h_edit, file_buf.value)


def _set_path(obj: dict, keys: list, v):
    cur = obj
    for k in keys[:-1]:
        if not isinstance(cur.get(k), dict):
            cur[k] = {}
        cur = cur[k]
    cur[keys[-1]] = v


def _on_effect_change(hwnd, ps: PanelState, combo: int):
    """方案下拉切换：立即按新方案重建参数组（不必先保存）。

    先把控件当前值收割进 ps.root，保证其他字段的未保存编辑不丢；
    收割只进内存不落盘，「保存并应用」才写文件。
    """
    i = w.user32.SendMessageW(combo, w.CB_GETCURSEL, 0, 0)
    opts = F_EFFECT[0].opts
    i = max(0, min(int(i), len(opts) - 1))
    new_id = opts[i]
    if new_id == ps.effect_id:
        return
    # 收割未保存编辑（跳过非法输入的字段，保留原值）
    for f, h in ps.ctrls:
        if f.seg == "@effect":
            continue  # 方案本身由新选择决定
        try:
            v = _read_ctrl(f, h)
        except ValueError:
            continue
        if f.global_:
            keys = (["global", f.key] if f.seg == "global"
                    else ["global", f.seg, f.key])
        else:
            keys = [ps.effect_id, f.seg, f.key]
        _set_path(ps.root, keys, v)
    ps.root["effect"] = new_id
    ps.effect_id = new_id
    _repopulate(hwnd, ps)


def _do_save(hwnd, ps: PanelState):
    # 深拷贝：root 是嵌套 dict
    root = json.loads(json.dumps(ps.root))
    for f, h in ps.ctrls:
        try:
            v = _read_ctrl(f, h)
        except ValueError as e:
            w.user32.MessageBoxW(hwnd, str(e), "无法保存",
                                 w.MB_OK | w.MB_ICONWARNING)
            return
        if f.global_:
            keys = (["global", f.key] if f.seg == "global"
                    else ["global", f.seg, f.key])
        elif f.seg == "@effect":
            keys = ["effect"]
        else:
            keys = [ps.effect_id, f.seg, f.key]
        _set_path(root, keys, v)
    try:
        write_theme_atomic(ps.path, root)
    except OSError as e:
        w.user32.MessageBoxW(hwnd, f"写文件失败: {e}", "设置",
                             w.MB_OK | w.MB_ICONWARNING)
        return
    ps.root = root
    new_id = str(root.get("effect", "cover_fade"))
    w.user32.SetWindowTextW(hwnd, "歌词壁纸设置 — 已保存 ✓")
    if new_id != ps.effect_id:
        ps.effect_id = new_id
        _repopulate(hwnd, ps)


def _add_buttons(hwnd, ps: PanelState):
    dpi = w.user32.GetDpiForSystem()
    s = lambda v: _scale(v, dpi)
    bw = s(110)
    bh = s(26)
    by = s(_content_height(ps.effect_id) + 10)
    cw = s(_content_width()) + s(28)
    hinst = w.kernel32.GetModuleHandleW(None)
    _mk(hwnd, "BUTTON", "保存并应用",
        w.WS_CHILD | w.WS_VISIBLE | w.WS_TABSTOP | w.BS_PUSHBUTTON, 0,
        cw - s(14) - bw * 2 - s(10), by, bw, bh, IDC_SAVE, hinst, ps.font)
    _mk(hwnd, "BUTTON", "关闭",
        w.WS_CHILD | w.WS_VISIBLE | w.WS_TABSTOP | w.BS_PUSHBUTTON, 0,
        cw - s(14) - bw, by, bw, bh, IDC_CLOSE, hinst, ps.font)


def _resize_panel(hwnd, effect_id: str):
    dpi = w.user32.GetDpiForSystem()
    s = lambda v: _scale(v, dpi)
    rc = w.RECT(0, 0, s(_content_width()),
                s(_content_height(effect_id) + 46))
    w.user32.AdjustWindowRectEx(ctypes.byref(rc),
                                w.WS_CAPTION | w.WS_SYSMENU | w.WS_MINIMIZEBOX,
                                False, w.WS_EX_TOOLWINDOW)
    cur = w.RECT()
    w.user32.GetWindowRect(hwnd, ctypes.byref(cur))
    w.user32.SetWindowPos(hwnd, 0, cur.left, cur.top,
                          rc.right - rc.left, rc.bottom - rc.top,
                          w.SWP_NOZORDER | w.SWP_NOACTIVATE)


def _repopulate(hwnd, ps: PanelState):
    kids = []

    @w.WNDENUMPROC
    def collect(h, lp):
        kids.append(h)
        return True
    w.user32.EnumChildWindows(hwnd, collect, 0)
    for k in kids:
        w.user32.DestroyWindow(k)
    ps.ctrls.clear()
    dpi = w.user32.GetDpiForSystem()
    _build_controls(hwnd, ps, dpi, hinst_holder[0])
    _add_buttons(hwnd, ps)
    _resize_panel(hwnd, ps.effect_id)


def _create_window(theme) -> int:
    global hinst_holder
    hinst = w.kernel32.GetModuleHandleW(None)
    hinst_holder[0] = hinst
    _register_class(hinst)
    dpi = w.user32.GetDpiForSystem()

    ps = PanelState(theme.path, theme.effect_id,
                    json.loads(json.dumps(theme.root)))
    ps.font = _make_font(dpi, w.FW_NORMAL)
    ps.font_bold = _make_font(dpi, 650)

    style = w.WS_CAPTION | w.WS_SYSMENU | w.WS_MINIMIZEBOX
    ex = w.WS_EX_TOOLWINDOW
    s = lambda v: _scale(v, dpi)
    client_w = s(_content_width())
    client_h = s(_content_height(ps.effect_id) + 46)
    rc = w.RECT(0, 0, client_w, client_h)
    w.user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, ex)
    sw = w.user32.GetSystemMetrics(w.SM_CXSCREEN)
    sh = w.user32.GetSystemMetrics(w.SM_CYSCREEN)
    ww = rc.right - rc.left
    wh = rc.bottom - rc.top
    x = max(0, (sw - ww) // 2)
    y = max(0, (sh - wh) // 3)

    _pending_panels[id(ps)] = ps
    hwnd = w.user32.CreateWindowExW(
        ex, CLASS, "歌词壁纸设置", style, x, y, ww, wh,
        0, 0, hinst, ctypes.c_void_p(id(ps)))
    if not hwnd:
        _pending_panels.pop(id(ps), None)
        return 0
    return hwnd
