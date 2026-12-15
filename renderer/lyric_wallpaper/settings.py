"""壁纸设置面板的共享配置语义：字段描述表 + 子进程面板管理。

界面实现已迁到 settings_tk.py（tkinter，独立进程运行）；
本模块只保留双方共用的 Field/Ctrl/F_* 描述表与读写路径工具。
settings_win32.py 是旧裸 Win32 面板的留档备份，不再被引用。
"""
from __future__ import annotations

import subprocess

WM_OPEN_SETTINGS = 0x8000 + 0x100   # WM_APP + 0x100，托盘 → 渲染器主循环
WM_SETTINGS_CLOSED = 0x8000 + 0x101  # 保留兼容；tkinter 面板独立进程后不再使用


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
    Field("显示器", "global", "monitors", True, Ctrl.Choice,
          ["primary", "1", "2", "all"], "primary"),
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


def _set_path(obj: dict, keys: list, v):
    cur = obj
    for k in keys[:-1]:
        if not isinstance(cur.get(k), dict):
            cur[k] = {}
        cur = cur[k]
    cur[keys[-1]] = v


class Panel:
    """设置面板的进程管理壳：面板永远在独立进程（tkinter）里跑。

    渲染器主循环持有一个实例；open() 幂等——已开着不重复拉起，
    面板进程自身也有互斥量兜底（重复拉起会自动激活旧窗口并退出）。
    """

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self.hwnd = 0  # 兼容旧接口；tkinter 面板不暴露 hwnd，恒为 0

    def mark_closed(self, hwnd: int):
        """兼容旧 WM_SETTINGS_CLOSED 路径；tkinter 面板独立进程后不会触发。"""

    def open(self, theme=None):
        if self._proc is not None and self._proc.poll() is None:
            return  # 自己拉起的还在跑
        from .control import panel_argv, RENDERER_DIR
        argv, cwd = panel_argv()
        try:
            self._proc = subprocess.Popen(
                argv, cwd=cwd,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x08000000)  # CREATE_NO_WINDOW
        except OSError as e:
            print(f"[settings] 面板启动失败: {e}", flush=True)
