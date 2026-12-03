"""歌词壁纸设置面板 — tkinter 实现（替代原裸 Win32 面板）。

只运行在独立进程（python -m lyric_wallpaper --panel），直接读写
lyrics_theme.json，渲染器靠 mtime 热重载生效。字段描述表与配置语义
全部复用 settings.py（Field/Ctrl/F_*），这里只管界面与读写。

布局：顶部「方案」下拉 + 可滚动双列参数区 + 底部「保存并应用/关闭」。
切换方案立即重建参数组（先把当前控件值收割进内存，未保存编辑不丢）。
"""
from __future__ import annotations

import ctypes
import json
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .config import write_theme_atomic
from .effects import parse_color
from .settings import (Ctrl, F_EFFECT, Field, _cols_for, _field_value,
                       _set_path)

TITLE = "歌词壁纸设置"
_MUTEX_NAME = "Local\\TerminalMusicPlayer.LyricWallpaperSettings"
_ERROR_ALREADY_EXISTS = 183

_VIDEO_EXTS = ("*.mp4", "*.mkv", "*.avi", "*.webm", "*.mov", "*.flv",
               "*.m4v", "*.wmv", "*.ts", "*.m2ts")


def _acquire_single_instance() -> bool:
    """互斥量单实例；已存在则把旧窗口拉到前台并返回 False。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.CreateMutexW(None, False, _MUTEX_NAME)
    if not handle:
        return True  # 拿不到互斥量也别挡用户开面板
    if ctypes.get_last_error() != _ERROR_ALREADY_EXISTS:
        return True
    k32.CloseHandle(handle)
    # 已开着的实例拉到前台：tk 顶层窗口类名固定为 TkTopLevel
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = u32.FindWindowW("TkTopLevel", TITLE) or \
        u32.FindWindowW("TkTopLevel", f"{TITLE} — 已保存 ✓")
    if hwnd:
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE（可能最小化）
        u32.SetForegroundWindow(hwnd)
    return False


def _fmt_num(v: float) -> str:
    if abs(v - round(v)) < 1e-9 and abs(v) < 1e15:
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".")


class PanelApp:
    def __init__(self, theme):
        # theme: config.ThemeFile（已加载 json）
        self.path = theme.path
        self.root_data = json.loads(json.dumps(theme.root))
        self.effect_id = theme.effect_id
        self.vars: list[tuple[Field, object]] = []   # [(field, tk.Var)]

        self.tk = tk.Tk()
        self.tk.title(TITLE)
        self.tk.minsize(660, 480)

        top = ttk.Frame(self.tk)
        top.pack(fill="x", padx=10, pady=(10, 0))
        ttk.Label(top, text="方案:").pack(side="left")
        eff_field = F_EFFECT[0]
        self.effect_var = tk.StringVar(value=self.effect_id)
        combo = ttk.Combobox(top, textvariable=self.effect_var,
                             values=eff_field.opts, state="readonly", width=18)
        combo.pack(side="left", padx=6)
        combo.bind("<<ComboboxSelected>>", self._on_effect_change)
        ttk.Label(top, text="切换后立即显示对应参数组，「保存并应用」才生效",
                  foreground="#888").pack(side="left", padx=8)

        # 可滚动参数区
        wrap = ttk.Frame(self.tk)
        wrap.pack(fill="both", expand=True, padx=4, pady=6)
        self._canvas = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self._body = ttk.Frame(self._canvas)
        self._body_id = self._canvas.create_window((0, 0), window=self._body,
                                                   anchor="nw")
        self._body.bind("<Configure>", self._on_body_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        # 滚轮滚动（Windows 鼠标滚轮事件只在悬停控件上派发，绑到全体）
        self.tk.bind_all("<MouseWheel>", self._on_wheel)

        btns = ttk.Frame(self.tk)
        btns.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(btns, text="关闭", command=self.tk.destroy).pack(
            side="right", padx=4)
        ttk.Button(btns, text="保存并应用", command=self._do_save).pack(
            side="right", padx=4)

        self._rebuild()
        sw = self.tk.winfo_screenwidth()
        sh = self.tk.winfo_screenheight()
        self.tk.update_idletasks()
        w = min(720, sw - 80)
        h = min(self.tk.winfo_reqheight() + 20, int(sh * 0.85))
        self.tk.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 3}")

    # ---------- 布局 ----------

    def _on_body_configure(self, _e):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, e):
        self._canvas.itemconfigure(self._body_id, width=e.width)

    def _on_wheel(self, e):
        self._canvas.yview_scroll(int(-e.delta / 120), "units")

    def _rebuild(self):
        """按 self.effect_id 重建参数区（收割逻辑在调用方）。"""
        for child in self._body.winfo_children():
            child.destroy()
        self.vars.clear()
        for ci, groups in enumerate(_cols_for(self.effect_id)):
            col = ttk.Frame(self._body)
            col.grid(row=0, column=ci, sticky="nw", padx=8, pady=4)
            for head, fields in groups:
                # 「动效」组的方案下拉在顶部，不进参数区，跳过避免空壳
                if all(f.seg == "@effect" for f in fields):
                    continue
                self._build_group(col, head, fields)

    def _build_group(self, col, head: str, fields):
        grp = ttk.LabelFrame(col, text=head)
        grp.pack(fill="x", pady=4, anchor="nw")
        for row, f in enumerate(fields):
            if f.seg == "@effect":
                continue  # 方案下拉在顶部，不进参数区
            ttk.Label(grp, text=f.label, width=18).grid(
                row=row, column=0, sticky="w", padx=4, pady=2)
            val = _field_value(self.root_data, self.effect_id, f)
            if f.ctrl == Ctrl.Bool:
                on = bool(val) if val is not None else f.default_bool
                var = tk.BooleanVar(value=on)
                ttk.Checkbutton(grp, variable=var).grid(
                    row=row, column=1, sticky="w", padx=4)
            elif f.ctrl == Ctrl.Choice:
                var = tk.StringVar(
                    value=str(val) if val is not None else f.disp_default)
                ttk.Combobox(grp, textvariable=var, values=f.opts,
                             state="readonly", width=16).grid(
                    row=row, column=1, sticky="w", padx=4)
            elif f.ctrl == Ctrl.Path:
                var = tk.StringVar(
                    value=str(val) if isinstance(val, str) else f.disp_default)
                cell = ttk.Frame(grp)
                cell.grid(row=row, column=1, sticky="w", padx=4)
                ttk.Entry(cell, textvariable=var, width=22).pack(side="left")
                ttk.Button(cell, text="浏览…", width=6,
                           command=lambda v=var, k=f.key:
                           self._browse(v, k)).pack(side="left", padx=(4, 0))
            else:
                if isinstance(val, bool):
                    text = str(val).lower()
                elif isinstance(val, (int, float)):
                    text = _fmt_num(float(val))
                elif isinstance(val, str):
                    text = val
                else:
                    text = f.disp_default
                var = tk.StringVar(value=text)
                ttk.Entry(grp, textvariable=var, width=26).grid(
                    row=row, column=1, sticky="w", padx=4)
            self.vars.append((f, var))

    # ---------- 交互 ----------

    def _browse(self, var: tk.StringVar, key: str):
        if key == "ffmpeg_path":
            path = filedialog.askopenfilename(
                parent=self.tk, title="选择 ffmpeg 可执行文件",
                initialfile=var.get() or "",
                filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")])
        else:
            path = filedialog.askopenfilename(
                parent=self.tk, title="选择视频文件",
                initialfile=var.get() or "",
                filetypes=[("视频文件", " ".join(_VIDEO_EXTS)),
                           ("所有文件", "*.*")])
        if path:
            var.set(path)

    def _on_effect_change(self, _e=None):
        new_id = self.effect_var.get()
        if new_id == self.effect_id:
            return
        self._harvest()          # 收割未保存编辑进内存（不落盘）
        self.effect_id = new_id
        self.root_data["effect"] = new_id
        self._rebuild()

    # ---------- 读写 ----------

    def _read_var(self, f: Field, var):
        """控件值 → 配置值；非法输入抛 ValueError。"""
        if f.ctrl == Ctrl.Bool:
            return bool(var.get())
        if f.ctrl == Ctrl.Choice:
            return str(var.get())
        text = str(var.get()).strip()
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
                raise ValueError(
                    f"「{f.label}」需要 #RRGGBB 或 #RRGGBBAA，当前是 {text!r}")
            return text
        return text

    def _keys_for(self, f: Field, effect_id: str) -> list:
        if f.global_:
            return (["global", f.key] if f.seg == "global"
                    else ["global", f.seg, f.key])
        return [effect_id, f.seg, f.key]

    def _harvest(self):
        """把控件当前值写进 root_data（内存）。非法输入的字段保留原值。"""
        for f, var in self.vars:
            if f.seg == "@effect":
                continue
            try:
                v = self._read_var(f, var)
            except ValueError:
                continue
            _set_path(self.root_data, self._keys_for(f, self.effect_id), v)

    def _do_save(self):
        root = json.loads(json.dumps(self.root_data))
        for f, var in self.vars:
            if f.seg == "@effect":
                continue
            try:
                v = self._read_var(f, var)
            except ValueError as e:
                messagebox.showwarning("无法保存", str(e), parent=self.tk)
                return
            _set_path(root, self._keys_for(f, self.effect_id), v)
        root["effect"] = self.effect_var.get()
        try:
            write_theme_atomic(self.path, root)
        except OSError as e:
            messagebox.showwarning("设置", f"写文件失败: {e}", parent=self.tk)
            return
        self.root_data = root
        self.tk.title(f"{TITLE} — 已保存 ✓")
        self.tk.after(1500, lambda: self.tk.title(TITLE))

    def run(self) -> int:
        self.tk.mainloop()
        return 0


def run_panel(theme) -> int:
    """独立进程入口：单实例检查后跑面板。返回进程退出码。"""
    if not _acquire_single_instance():
        return 0
    # DPI 感知必须在创建 Tk 之前设置，否则高分屏整体模糊
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (OSError, AttributeError):
        pass
    return PanelApp(theme).run()
