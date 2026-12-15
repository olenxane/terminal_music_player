#!/usr/bin/env python3
from __future__ import annotations
import os
import re
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser, simpledialog
import yaml

from mp.logging_utils import log_error

BAND_FREQS = ["31Hz", "62Hz", "125Hz", "250Hz", "500Hz",
              "1kHz", "2kHz", "4kHz", "8kHz", "16kHz"]

DEFAULT_Q_VALUES = [1.0, 1.0, 1.0, 1.0, 2.5, 1.0, 1.0, 1.0, 4.0, 1.0]

EQ_PRESETS = {
    "flat":       [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "bass_boost": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "vocal_boost":[-2,-2, 0, 2, 4, 4, 3, 1, 0,-1],
    "treble_boost":[0, 0, 0, 0, 0, 1, 3, 5, 6, 6],
    "rock":       [4, 3, 0,-2,-3, 0, 2, 3, 4, 5],
    "pop":       [-1, 1, 3, 3, 0,-1,-1, 0, 1, 2],
}

THEME_FIELDS = [
    ("primary", "主色"), ("secondary", "次色"), ("accent", "强调色"),
    ("text", "文本色"), ("dim", "暗淡色"), ("bg_bar", "背景条色"),
    ("lyric_current", "当前歌词色"), ("lyric_context", "上下文歌词色"),
]

# 按键绑定动作：(配置字段, 界面说明, 默认键)
KEYBIND_ACTIONS = [
    ("quit", "退出程序", "q"),
    ("selector", "歌曲选择器", "tab"),
    ("online", "在线音乐", "o"),
    ("play_pause", "播放/暂停", "space"),
    ("next", "下一首", "n"),
    ("prev", "上一首（历史回退）", "p"),
    ("spectrum", "频谱开关", "s"),
    ("theme", "切换主题", "t"),
    ("mode", "切换播放模式", "m"),
    ("reload", "热重载配置", "r"),
    ("download", "下载当前在线歌曲", "d"),
    ("dir_setup", "重新配置音频目录", "u"),
    ("exciter", "激励器开关", "e"),
    ("widener", "声场展宽开关", "w"),
]


def _default_cfg_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")


def _hex_to_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[j:j + 2], 16) for j in (0, 2, 4))


def _rgb_to_hex(rgb):
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _extract_hex(style_str: str) -> str:
    """从 rich 样式字符串中提取十六进制颜色，如 'bold #ffe600' → '#ffe600'"""
    m = re.search(r'#[0-9a-fA-F]{6}', style_str)
    if m:
        return m.group(0)
    return style_str


def _ask_color(initial):
    """弹出系统取色器，返回十六进制色或 None"""
    result = colorchooser.askcolor(color=initial, title="选择颜色")
    if result and result[1]:
        return result[1]
    return None


def _gradient_color(t: float, colors: list) -> str:
    """t in [0,1]，在给定的颜色列表间做线性插值"""
    if len(colors) == 1:
        return colors[0]
    t = max(0.0, min(1.0, t))
    seg = t * (len(colors) - 1)
    i = min(int(seg), len(colors) - 2)
    local_t = seg - i
    c1 = _hex_to_rgb(colors[i])
    c2 = _hex_to_rgb(colors[i + 1])
    rgb = tuple(int(c1[k] + (c2[k] - c1[k]) * local_t) for k in range(3))
    return _rgb_to_hex(rgb)


class ConfigGUI:
    def __init__(self, cfg_path: str | None = None):
        self.cfg_path = cfg_path or _default_cfg_path()
        # cfg_path 始终是主 config.yaml；actual_cfg_path 是当前生效的完整配置组文件
        self.actual_cfg_path = self.cfg_path
        self.active_group = "custom"
        self.raw = self._load_config()

        self.root = tk.Tk()
        self.root.title("终端音乐播放器 — 配置")
        self.root.resizable(True, True)
        self._sliders_eq: list[ttk.Scale] = []
        self._labels_eq: list[ttk.Label] = []
        self._spins_q: list[ttk.Spinbox] = []
        self._theme_preview_canvas = None
        self._dirs_listbox = None
        self._theme_names = []

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- 配置读写 ----------
    def _load_config(self) -> dict:
        if not os.path.exists(self.cfg_path):
            log_error(f"配置文件不存在: {self.cfg_path}")
            sys.exit(1)
        try:
            from mp.config_groups import load_effective_config_raw
            data, gid, path = load_effective_config_raw(self.cfg_path)
            self.active_group = gid
            self.actual_cfg_path = path
            return data
        except Exception:
            pass
        with open(self.cfg_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            log_error("配置文件格式错误")
            sys.exit(1)
        self.active_group = "custom"
        self.actual_cfg_path = self.cfg_path
        return data

    def _collect_all(self):
        self._collect_eq()
        self._collect_theme()
        self._collect_spectrum_lyrics()
        self._collect_dsp()
        self._collect_playout()
        self._collect_dirs()
        self._collect_online()
        self._collect_keybindings()

    def _save_config(self):
        self._collect_all()
        with open(self.actual_cfg_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(self.raw, f, allow_unicode=True,
                           sort_keys=False, default_flow_style=False)
        messagebox.showinfo(
            "保存成功",
            f"配置已写入配置组「{self.active_group}」\n{self.actual_cfg_path}\n播放器中按 r 键热重载。",
        )

    # ---------- UI 构建 ----------
    def _build_ui(self):
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)

        self._build_eq_tab(notebook)
        self._build_group_tab(notebook)
        self._build_theme_tab(notebook)
        self._build_spectrum_tab(notebook)
        self._build_dsp_tab(notebook)
        self._build_playout_tab(notebook)
        self._build_dirs_tab(notebook)
        self._build_online_tab(notebook)
        self._build_keybind_tab(notebook)

        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(btn_frame, text="保存配置", command=self._save_config).pack(side="right", padx=4)
        ttk.Button(btn_frame, text="取消", command=self.root.destroy).pack(side="right", padx=4)

    # --- 配置组 Tab ---
    def _group_display(self, gid: str, name: str) -> str:
        return f"{name} [{gid}]"

    def _group_id_from_display(self, text: str) -> str:
        import re as _re
        m = _re.search(r"\[([a-z0-9_-]+)\]\s*$", text or "")
        return m.group(1) if m else str(text or "").strip().lower()

    def _refresh_group_values(self, select_id: str | None = None):
        try:
            from mp.config_groups import list_config_groups
            groups = list_config_groups(self.cfg_path)
        except Exception:
            groups = []
        self._config_groups = groups
        displays = [self._group_display(g["id"], g.get("name", g["id"])) for g in groups]
        self._group_cb["values"] = displays
        want = select_id or self.active_group
        for disp, g in zip(displays, groups):
            if g["id"] == want:
                self._group_var.set(disp)
                break
        self._group_info.config(
            text=f"当前配置组：{self.active_group} · 实际文件：{os.path.basename(self.actual_cfg_path)}"
        )

    def _build_group_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="配置组")

        top = ttk.LabelFrame(frame, text="完整配置组（每组是一整份配置；播放器按 r 热重载后生效）")
        top.pack(fill="x", padx=8, pady=8)
        ttk.Label(top, text="当前/待切换:").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        self._group_var = tk.StringVar()
        self._group_cb = ttk.Combobox(top, textvariable=self._group_var, state="readonly", width=38)
        self._group_cb.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Button(top, text="切换到此组", command=self._switch_group).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="刷新列表", command=self._refresh_group_values).grid(row=0, column=3, padx=4)
        self._group_info = ttk.Label(top, text="", font=("", 8), wraplength=620, justify="left")
        self._group_info.grid(row=1, column=0, columnspan=4, sticky="w", padx=4, pady=(0, 4))

        ops = ttk.LabelFrame(frame, text="配置组操作")
        ops.pack(fill="x", padx=8, pady=4)
        ttk.Button(ops, text="当前设置另存为新组", command=self._save_group_as).pack(side="left", padx=4, pady=6)
        ttk.Button(ops, text="删除所选自定义组", command=self._delete_group).pack(side="left", padx=4)
        ttk.Button(ops, text="重置所选内置组", command=self._reset_builtin_group).pack(side="left", padx=4)
        ttk.Label(
            ops,
            text="说明：GUI 底部“保存配置”写入当前配置组文件；主 config.yaml 只保存当前组指针。",
            font=("", 8), wraplength=560, justify="left",
        ).pack(side="left", padx=10)
        self._refresh_group_values()

    def _reload_gui_config(self):
        """切换/重置配置组后重建整个窗口，确保所有页签都加载新组完整配置。"""
        self.raw = self._load_config()
        for child in self.root.winfo_children():
            child.destroy()
        self._build_ui()

    def _switch_group(self):
        gid = self._group_id_from_display(self._group_var.get())
        if not gid or gid == self.active_group:
            return
        if not messagebox.askyesno("切换配置组", f"切换到配置组「{gid}」？\n未保存的界面修改将丢弃。"):
            return
        try:
            from mp.config_groups import set_active_config_group
            set_active_config_group(self.cfg_path, gid)
        except Exception as e:
            messagebox.showerror("切换失败", str(e))
            return
        self.active_group = gid
        self._reload_gui_config()

    def _save_group_as(self):
        self._collect_all()
        gid = simpledialog.askstring(
            "另存配置组",
            "新配置组 ID（小写字母/数字/_/-，例如 my_hifi）:",
            parent=self.root,
        )
        if not gid:
            return
        gid = gid.strip().lower()
        name = simpledialog.askstring("另存配置组", "显示名称（可中文）:", parent=self.root) or gid
        try:
            from mp.config_groups import save_config_group_as, set_active_config_group
            path = save_config_group_as(self.cfg_path, self.raw, gid, name=name)
            if messagebox.askyesno("已保存", f"已保存为 {path}\n是否立即切换到该配置组？"):
                set_active_config_group(self.cfg_path, gid)
                self.active_group = gid
                self._reload_gui_config()
            else:
                self._refresh_group_values(select_id=gid)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))

    def _delete_group(self):
        gid = self._group_id_from_display(self._group_var.get())
        if not gid:
            return
        if gid == self.active_group:
            messagebox.showwarning("不能删除", "不能删除当前正在使用的配置组。")
            return
        if not messagebox.askyesno("删除配置组", f"确定删除配置组「{gid}」？此操作不可撤销。"):
            return
        try:
            from mp.config_groups import delete_config_group
            delete_config_group(self.cfg_path, gid)
            self._refresh_group_values(select_id=self.active_group)
        except Exception as e:
            messagebox.showerror("删除失败", str(e))

    def _reset_builtin_group(self):
        gid = self._group_id_from_display(self._group_var.get())
        if not gid:
            return
        if not messagebox.askyesno("重置内置组", f"用当前主配置模板重新生成内置组「{gid}」？\n该组内手动修改会丢失。"):
            return
        try:
            from mp.config_groups import reset_builtin_group
            base = yaml.safe_load(open(self.cfg_path, "r", encoding="utf-8")) or {}
            base.pop("active_config_group", None)
            reset_builtin_group(self.cfg_path, gid, base)
            if gid == self.active_group:
                self._reload_gui_config()
            else:
                self._refresh_group_values(select_id=gid)
        except Exception as e:
            messagebox.showerror("重置失败", str(e))

    # --- 均衡器 Tab ---
    def _build_eq_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="均衡器")

        top = ttk.Frame(frame)
        top.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(top, text="预设:").pack(side="left")
        preset_var = tk.StringVar(value=self.raw.get("equalizer", {}).get("preset", "custom"))
        preset_cb = ttk.Combobox(top, textvariable=preset_var,
                                 values=self._eq_preset_names(),
                                 state="readonly", width=14)
        preset_cb.pack(side="left", padx=4)
        preset_cb.bind("<<ComboboxSelected>>", lambda e: self._apply_preset(preset_var.get()))
        self._preset_var = preset_var
        self._preset_cb = preset_cb

        ttk.Button(top, text="保存配置", command=self._save_eq_preset).pack(side="left", padx=4)
        ttk.Button(top, text="删除配置", command=self._delete_eq_preset).pack(side="left", padx=4)

        eq_enabled = tk.BooleanVar(value=self.raw.get("equalizer", {}).get("enabled", True))
        ttk.Checkbutton(top, text="启用均衡器", variable=eq_enabled).pack(side="left", padx=12)
        self._eq_enabled_var = eq_enabled

        eq_raw = self.raw.get("equalizer", {})

        # 前级增益 + AutoEq 预设导入（可选增强；预设存在时接管下方滑块参数）
        extra = ttk.Frame(frame)
        extra.pack(fill="x", padx=8, pady=(0, 2))
        ttk.Label(extra, text="前级增益 (dB):").pack(side="left")
        self._eq_preamp = tk.DoubleVar(value=float(eq_raw.get("preamp_db", 0.0) or 0.0))
        ttk.Spinbox(extra, from_=-24, to=24, increment=0.5,
                    textvariable=self._eq_preamp, width=7).pack(side="left", padx=4)
        ttk.Label(extra, text="AutoEq 预设 (ParametricEQ.txt):").pack(
            side="left", padx=(14, 0))
        self._eq_autoeq_file = tk.StringVar(
            value=str(eq_raw.get("autoeq_file", "") or ""))
        ttk.Entry(extra, textvariable=self._eq_autoeq_file, width=44).pack(
            side="left", padx=4, fill="x", expand=True)
        ttk.Button(extra, text="浏览…", command=self._pick_autoeq_file).pack(side="left")
        ttk.Label(extra, text="预设存在时覆盖频段/Q/前级，按 r 热重载生效",
                  font=("", 8)).pack(side="left", padx=4)

        # 内置 AutoEq 耳机型号库选择行
        model_row = ttk.Frame(frame)
        model_row.pack(fill="x", padx=8, pady=(2, 2))
        ttk.Label(model_row, text="内置耳机库 (AutoEq):").pack(side="left")
        self._autoeq_model_map: dict[str, str] = {}
        model_labels: list[str] = [""]
        try:
            from mp.autoeq_db import get_autoeq_db
            for p in get_autoeq_db().list_all():
                label = f"{p.name} [{p.brand}]"
                self._autoeq_model_map[label] = p.id
                self._autoeq_model_map[p.id] = label
                model_labels.append(label)
        except Exception:
            pass
        cur_model = str(eq_raw.get("autoeq_model", "") or "")
        cur_label = self._autoeq_model_map.get(cur_model, cur_model)
        self._eq_autoeq_model = tk.StringVar(value=cur_label)
        self._eq_autoeq_combo = ttk.Combobox(
            model_row, textvariable=self._eq_autoeq_model,
            values=model_labels, width=36)
        self._eq_autoeq_combo.pack(side="left", padx=4)
        ttk.Button(model_row, text="自动匹配设备",
                   command=self._auto_match_autoeq).pack(side="left", padx=2)
        ttk.Button(model_row, text="清空",
                   command=lambda: self._eq_autoeq_model.set("")).pack(side="left", padx=2)
        ttk.Label(model_row, text="可输入型号关键词搜索；外部文件为空时生效",
                  font=("", 8)).pack(side="left", padx=4)

        bands_frame = ttk.Frame(frame)
        bands_frame.pack(fill="both", expand=True, padx=8, pady=8)
        preset_name = eq_raw.get("preset", "custom")
        config_presets = eq_raw.get("presets", {})
        if preset_name != "custom" and preset_name in config_presets:
            current_vals = [float(v) for v in config_presets[preset_name]]
        else:
            bands_map = eq_raw.get("bands", {})
            current_vals = [float(bands_map.get(f, 0)) for f in BAND_FREQS]
        q_map = eq_raw.get("q_values", {})
        current_q = [float(q_map.get(f, dq)) for f, dq in zip(BAND_FREQS, DEFAULT_Q_VALUES)]

        for i, freq in enumerate(BAND_FREQS):
            col = ttk.Frame(bands_frame)
            col.grid(row=0, column=i, padx=4, sticky="ns")
            ttk.Label(col, text=freq, font=("", 8)).pack()
            val_label = ttk.Label(col, text=f"{current_vals[i]:+.0f}", width=4)
            val_label.pack()
            slider = ttk.Scale(col, from_=12, to=-12, orient="vertical")
            slider.pack(fill="y", pady=4)
            ttk.Label(col, text="Q", font=("", 7)).pack()
            q_spin = ttk.Spinbox(col, from_=0.1, to=10.0, increment=0.1,
                                 width=4, font=("", 7))
            q_spin.set(current_q[i])
            q_spin.pack()
            self._sliders_eq.append(slider)
            self._labels_eq.append(val_label)
            self._spins_q.append(q_spin)
            slider.set(current_vals[i])
            slider.configure(command=lambda v, idx=i: self._on_eq_slider(v, idx))

    def _on_eq_slider(self, value: str, idx: int):
        val = round(float(value))
        self._labels_eq[idx].config(text=f"{val:+d}")
        # 手动调整滑块后不再属于任何预设，切回自定义
        if self._preset_var.get() != "custom":
            self._preset_var.set("custom")

    def _apply_preset(self, name: str):
        if name == "custom":
            return
        vals = EQ_PRESETS.get(name)
        if vals is None:
            vals = self.raw.get("equalizer", {}).get("presets", {}).get(name)
        if not vals:
            return
        for i, v in enumerate(vals):
            self._sliders_eq[i].set(v)
            self._labels_eq[i].config(text=f"{v:+d}")

    def _eq_preset_names(self) -> list:
        """下拉框可用预设：内置 + 配置文件中已有的自定义预设（去重）"""
        names = ["custom"] + list(EQ_PRESETS.keys())
        config_presets = self.raw.get("equalizer", {}).get("presets", {})
        for key in config_presets:
            if key not in names:
                names.append(key)
        return names

    def _refresh_preset_values(self):
        self._preset_cb["values"] = self._eq_preset_names()

    def _save_eq_preset(self):
        name = simpledialog.askstring("保存均衡器配置", "请输入配置名称：", parent=self.root)
        if not name:
            return
        name = name.strip()
        if not name:
            return
        if name in EQ_PRESETS:
            messagebox.showwarning("无法保存", f"“{name}”是内置预设名称，请换一个名称。")
            return
        eq = self.raw.setdefault("equalizer", {})
        presets = eq.setdefault("presets", {})
        vals = [round(float(self._sliders_eq[i].get())) for i in range(len(BAND_FREQS))]
        presets[name] = vals
        self._refresh_preset_values()
        self._preset_var.set(name)
        messagebox.showinfo("已保存", f"均衡器配置“{name}”已保存。\n点击底部“保存配置”写入 config.yaml 生效。")

    def _delete_eq_preset(self):
        name = self._preset_var.get()
        if name == "custom":
            messagebox.showinfo("提示", "当前没有选中可删除的自定义配置。")
            return
        if name in EQ_PRESETS:
            messagebox.showwarning("无法删除", "内置预设不能删除。")
            return
        eq = self.raw.get("equalizer", {})
        presets = eq.get("presets", {})
        if name not in presets:
            return
        if messagebox.askyesno("确认删除", f"确定删除自定义配置“{name}”吗？"):
            del presets[name]
            self._preset_var.set("custom")
            self._refresh_preset_values()

    def _pick_autoeq_file(self):
        path = filedialog.askopenfilename(
            title="选择 AutoEq 参量均衡预设（ParametricEQ.txt）",
            filetypes=[("AutoEq 预设", "*.txt"), ("所有文件", "*.*")])
        if path:
            self._eq_autoeq_file.set(path)

    def _auto_match_autoeq(self):
        """按当前系统默认输出设备名称自动匹配内置 AutoEq 耳机预设"""
        try:
            from mp.autoeq_db import get_autoeq_db
            from mp.device_profiles import query_default_output_device_name
            dev = (self._out_device.get().strip()
                   if hasattr(self, "_out_device") else "") or query_default_output_device_name()
            matched = get_autoeq_db().match_device_name(dev)
            if matched is None:
                messagebox.showinfo("自动匹配", f"当前设备「{dev or '未知'}」未在内置耳机库中找到匹配型号。")
                return
            label = self._autoeq_model_map.get(matched.id, matched.id)
            self._eq_autoeq_model.set(label)
            self._eq_autoeq_file.set("")
            messagebox.showinfo("自动匹配成功", f"已为「{dev}」匹配预设：{matched.name}")
        except Exception as e:
            messagebox.showwarning("自动匹配失败", str(e))

    def _collect_eq(self):
        eq = self.raw.setdefault("equalizer", {})
        eq["enabled"] = self._eq_enabled_var.get()
        eq["preset"] = self._preset_var.get()
        bands = {}
        q_values = {}
        for i, freq in enumerate(BAND_FREQS):
            bands[freq] = round(float(self._sliders_eq[i].get()))
            q_values[freq] = round(float(self._spins_q[i].get()), 2)
        eq["bands"] = bands
        eq["q_values"] = q_values
        eq["preamp_db"] = round(float(self._eq_preamp.get()), 2)
        eq["autoeq_file"] = self._eq_autoeq_file.get().strip()
        model_val = self._eq_autoeq_model.get().strip()
        eq["autoeq_model"] = self._autoeq_model_map.get(model_val, model_val)

    # --- 主题 Tab ---
    def _build_theme_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="主题")

        left = ttk.Frame(frame)
        left.pack(side="left", fill="y", padx=8, pady=8)

        ttk.Label(left, text="主题列表").pack(anchor="w")
        themes = self.raw.get("themes", {})
        self._theme_names = list(themes.keys())
        current_theme = self.raw.get("theme", "neon")
        listbox = tk.Listbox(left, height=10, width=20)
        listbox.pack(fill="y", pady=4)
        for name in self._theme_names:
            listbox.insert("end", themes[name].get("name", name))
        if current_theme in self._theme_names:
            listbox.selection_set(self._theme_names.index(current_theme))
        self._theme_listbox = listbox
        listbox.bind("<<ListboxSelect>>", self._on_theme_select)

        right = ttk.Frame(frame)
        right.pack(side="left", fill="both", expand=True, padx=8, pady=8)
        self._theme_right = right
        self._theme_color_vars = {}
        self._theme_gradient_vars = {}

        # 预览 Canvas
        self._theme_preview_canvas = tk.Canvas(right, width=300, height=80, bg="#1a1a1a")
        self._theme_preview_canvas.pack(fill="x", pady=(0, 8))

        # 颜色按钮
        colors_frame = ttk.Frame(right)
        colors_frame.pack(fill="x")
        self._color_buttons = []
        self._on_theme_select()

        ttk.Button(right, text="复制当前主题", command=self._duplicate_theme).pack(anchor="w", pady=8)

    def _on_theme_select(self, event=None):
        sel = self._theme_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        key = self._theme_names[idx]
        theme = self.raw.get("themes", {}).get(key, {})
        self._current_theme_key = key
        self.raw["theme"] = key

        for btn in self._color_buttons:
            btn.destroy()
        self._color_buttons.clear()
        self._theme_color_vars.clear()

        for field, label in THEME_FIELDS:
            val = theme.get(field, "#888888")
            var = tk.StringVar(value=val)
            self._theme_color_vars[field] = var
            row = ttk.Frame(self._theme_right)
            row.pack(fill="x", pady=1)
            ttk.Label(row, text=label, width=14).pack(side="left")
            btn = tk.Button(row, textvariable=var, width=10,
                           command=lambda f=field: self._pick_color(f))
            btn.pack(side="left", padx=4)
            self._color_buttons.append(row)

        # 渐变色列表
        grad = theme.get("spectrum_gradient", [])
        for i, color in enumerate(grad):
            var = tk.StringVar(value=color)
            self._theme_gradient_vars[f"grad_{i}"] = var
            row = ttk.Frame(self._theme_right)
            row.pack(fill="x", pady=1)
            ttk.Label(row, text=f"渐变{i+1}", width=14).pack(side="left")
            btn = tk.Button(row, textvariable=var, width=10,
                           command=lambda idx=i: self._pick_gradient(idx))
            btn.pack(side="left", padx=4)
            self._color_buttons.append(row)

        self._draw_theme_preview()

    def _pick_color(self, field: str):
        current = _extract_hex(self._theme_color_vars[field].get())
        new = _ask_color(current)
        if new:
            self._theme_color_vars[field].set(new)
            self._draw_theme_preview()

    def _pick_gradient(self, idx: int):
        key = f"grad_{idx}"
        current = _extract_hex(self._theme_gradient_vars[key].get())
        new = _ask_color(current)
        if new:
            self._theme_gradient_vars[key].set(new)
            self._draw_theme_preview()

    def _draw_theme_preview(self):
        cvs = self._theme_preview_canvas
        cvs.delete("all")
        if not hasattr(self, "_current_theme_key"):
            return

        bg = _extract_hex(self._theme_color_vars.get("bg_bar", tk.StringVar(value="#1a1a1a")).get())
        primary = _extract_hex(self._theme_color_vars.get("primary", tk.StringVar(value="#ff2ec4")).get())
        accent = _extract_hex(self._theme_color_vars.get("accent", tk.StringVar(value="#ffe600")).get())
        text_c = _extract_hex(self._theme_color_vars.get("text", tk.StringVar(value="#e0e0e0")).get())
        lyric_cur = _extract_hex(self._theme_color_vars.get("lyric_current", tk.StringVar(value="#ffffff")).get())

        grad_colors = []
        i = 0
        while f"grad_{i}" in self._theme_gradient_vars:
            grad_colors.append(_extract_hex(self._theme_gradient_vars[f"grad_{i}"].get()))
            i += 1

        w, h = 300, 80
        cvs.config(bg=bg)
        # 标题行
        cvs.create_text(8, 8, anchor="nw", text="▶ 谜底 · 花僮/洛天依  01:35/04:29",
                        fill=text_c, font=("", 9, "bold"))
        # 进度条
        cvs.create_rectangle(8, 28, 200, 30, fill=accent, outline="")
        cvs.create_rectangle(200, 28, 292, 30, fill=text_c, outline="", stipple="gray50")
        # 歌词行
        cvs.create_text(8, 38, anchor="nw", text="♪ 我是真的真的很爱你 期待有天能和你相遇", fill=lyric_cur, font=("", 9))
        # 频谱预览（左右渐变，与终端一致）
        bar_x = 8
        bar_w = 5
        gap = 2
        for col in range(28):
            t = col / 28
            if len(grad_colors) >= 2:
                color = _gradient_color(t, grad_colors)
            else:
                color = primary
            bh = 8 + int(12 * (0.3 + 0.7 * abs(((col * 0.3) % 1.0))))
            cvs.create_rectangle(bar_x, h - bh, bar_x + bar_w, h - 2,
                                 fill=color, outline="")
            bar_x += bar_w + gap

    def _duplicate_theme(self):
        if not hasattr(self, "_current_theme_key"):
            return
        theme = self.raw["themes"][self._current_theme_key].copy()
        new_key = f"{self._current_theme_key}_copy"
        while new_key in self.raw.get("themes", {}):
            new_key += "2"
        theme["name"] = theme.get("name", new_key) + " (副本)"
        self.raw.setdefault("themes", {})[new_key] = theme
        self._theme_names.append(new_key)
        self._theme_listbox.insert("end", theme["name"])

    def _collect_theme(self):
        if not hasattr(self, "_current_theme_key"):
            return
        key = self._current_theme_key
        theme = self.raw["themes"][key]
        for field, _ in THEME_FIELDS:
            theme[field] = self._theme_color_vars[field].get()
        grad = []
        i = 0
        while f"grad_{i}" in self._theme_gradient_vars:
            grad.append(self._theme_gradient_vars[f"grad_{i}"].get())
            i += 1
        if grad:
            theme["spectrum_gradient"] = grad
        self.raw["theme"] = key

    # --- 频谱/歌词/播放 Tab ---
    def _build_spectrum_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="频谱·歌词·播放")
        self._build_spectrum_section(frame)
        self._build_lyrics_section(frame)
        self._build_playback_section(frame)

    def _build_spectrum_section(self, parent):
        grp = ttk.LabelFrame(parent, text="频谱")
        grp.pack(fill="x", padx=8, pady=4)

        spec = self.raw.get("spectrum", {})

        ttk.Label(grp, text="高度 (1~5):").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self._spec_height_var = tk.IntVar(value=spec.get("height", 4))
        ttk.Spinbox(grp, from_=1, to=5, textvariable=self._spec_height_var, width=6).grid(
            row=0, column=1, sticky="w")

        ttk.Label(grp, text="高度缩放 (0.1~5.0):").grid(row=0, column=2, sticky="w", padx=(12, 4), pady=2)
        self._spec_height_scale_var = tk.DoubleVar(value=spec.get("height_scale", 1.0))
        ttk.Spinbox(grp, from_=0.1, to=5.0, increment=0.1,
                    textvariable=self._spec_height_scale_var, width=6).grid(
            row=0, column=3, sticky="w")

        ttk.Label(grp, text="占位符:").grid(row=1, column=2, sticky="w", padx=(12, 4), pady=2)
        self._zhanwei_char = tk.StringVar(value=spec.get("zhanwei_char", "▁"))
        ttk.Entry(grp, textvariable=self._zhanwei_char, width=6).grid(
            row=1, column=3, sticky="w")

        ttk.Label(grp, text="柱数:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._spec_bars_var = tk.IntVar(value=spec.get("bars", 48))
        ttk.Spinbox(grp, from_=8, to=120, textvariable=self._spec_bars_var, width=6).grid(
            row=1, column=1, sticky="w")

        ttk.Label(grp, text="FFT 大小:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._spec_fft_var = tk.IntVar(value=spec.get("fft_size", 2048))
        ttk.Spinbox(grp, from_=256, to=8192, increment=256,
                    textvariable=self._spec_fft_var, width=6).grid(row=2, column=1, sticky="w")

        ttk.Label(grp, text="平滑系数:").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._spec_smooth_var = tk.DoubleVar(value=spec.get("smoothing", 0.6))
        self._spec_smooth_scale = ttk.Scale(grp, from_=0, to=0.97, orient="horizontal",
                  command=lambda v: self._spec_smooth_var.set(round(float(v), 2)))
        self._spec_smooth_scale.set(spec.get("smoothing", 0.6))
        self._spec_smooth_scale.grid(row=3, column=1, sticky="ew")

        self._spec_enabled_var = tk.BooleanVar(value=spec.get("enabled", True))
        ttk.Checkbutton(grp, text="默认显示频谱", variable=self._spec_enabled_var).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=4, pady=2)

    def _build_lyrics_section(self, parent):
        grp = ttk.LabelFrame(parent, text="歌词")
        grp.pack(fill="x", padx=8, pady=4)

        lyr = self.raw.get("lyrics", {})

        self._lyr_fuzzy_var = tk.BooleanVar(value=lyr.get("fuzzy_match", True))
        ttk.Checkbutton(grp, text="模糊匹配", variable=self._lyr_fuzzy_var).grid(
            row=0, column=0, sticky="w", padx=4, pady=2)

        ttk.Label(grp, text="阈值:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._lyr_threshold_var = tk.DoubleVar(value=lyr.get("fuzzy_threshold", 0.55))
        self._lyr_threshold_scale = ttk.Scale(grp, from_=0.3, to=1.0, orient="horizontal",
                  command=lambda v: self._lyr_threshold_var.set(round(float(v), 2)))
        self._lyr_threshold_scale.set(lyr.get("fuzzy_threshold", 0.55))
        self._lyr_threshold_scale.grid(row=1, column=1, sticky="ew")

        ttk.Label(grp, text="偏移(ms):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._lyr_offset_var = tk.IntVar(value=lyr.get("offset_ms", 0))
        ttk.Spinbox(grp, from_=-10000, to=10000, increment=100,
                    textvariable=self._lyr_offset_var, width=8).grid(row=2, column=1, sticky="w")

    def _build_playback_section(self, parent):
        grp = ttk.LabelFrame(parent, text="播放")
        grp.pack(fill="x", padx=8, pady=4)

        pb = self.raw.get("playback", {})

        ttk.Label(grp, text="默认音量:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self._pb_vol_var = tk.DoubleVar(value=pb.get("default_volume", 0.8))
        self._pb_vol_scale = ttk.Scale(grp, from_=0, to=1.0, orient="horizontal",
                  command=lambda v: self._pb_vol_var.set(round(float(v), 2)))
        self._pb_vol_scale.set(pb.get("default_volume", 0.8))
        self._pb_vol_scale.grid(row=0, column=1, sticky="ew")

        ttk.Label(grp, text="播放模式:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._pb_mode_var = tk.StringVar(value=pb.get("playlist_mode", "sequential"))
        ttk.Combobox(grp, textvariable=self._pb_mode_var, state="readonly", width=10,
                     values=["sequential", "shuffle", "random", "repeat_one", "repeat_all"]).grid(
            row=1, column=1, sticky="w")

        ttk.Label(grp, text="UI FPS:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._pb_fps_var = tk.IntVar(value=pb.get("ui_fps", 20))
        ttk.Spinbox(grp, from_=5, to=60, textvariable=self._pb_fps_var, width=6).grid(
            row=2, column=1, sticky="w")

        ttk.Label(grp, text="最大界面宽度:").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._pb_width_var = tk.IntVar(value=pb.get("ui_width", 0))
        ttk.Spinbox(grp, from_=0, to=400, textvariable=self._pb_width_var, width=6).grid(
            row=3, column=1, sticky="w")
        ttk.Label(grp, text="0 = 跟随终端宽度", foreground="#888").grid(
            row=3, column=2, sticky="w", padx=4)

        self._build_marquee_section(parent)

    def _build_marquee_section(self, parent):
        grp = ttk.LabelFrame(parent, text="标题滚动（超长歌名跑马灯）")
        grp.pack(fill="x", padx=8, pady=4)

        mq = self.raw.get("playback", {}).get("marquee", {})

        self._mq_enabled_var = tk.BooleanVar(value=mq.get("enabled", True))
        ttk.Checkbutton(grp, text="开启截断滚动", variable=self._mq_enabled_var).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=2)

        ttk.Label(grp, text="停留秒数:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._mq_hold_var = tk.DoubleVar(value=mq.get("hold_secs", 5.0))
        ttk.Spinbox(grp, from_=0, to=30, increment=0.5,
                    textvariable=self._mq_hold_var, width=6).grid(
            row=1, column=1, sticky="w")

        ttk.Label(grp, text="滚动速度 (秒/列):").grid(row=1, column=2, sticky="w",
                                                     padx=(12, 4), pady=2)
        self._mq_step_var = tk.DoubleVar(value=mq.get("step_interval", 0.3))
        ttk.Spinbox(grp, from_=0.05, to=2.0, increment=0.05,
                    textvariable=self._mq_step_var, width=6).grid(
            row=1, column=3, sticky="w")

        ttk.Label(grp, text="循环间隙 (列):").grid(row=2, column=2, sticky="w",
                                                     padx=(12, 4), pady=2)
        self._mq_gap_var = tk.IntVar(value=mq.get("gap_cols", 4))
        ttk.Spinbox(grp, from_=0, to=20, increment=1,
                    textvariable=self._mq_gap_var, width=6).grid(
            row=2, column=3, sticky="w")

        ttk.Label(grp, text="关闭后超长歌名恢复为静态截断加 …；改完保存后按 r 热重载生效。",
                  foreground="#888").grid(row=2, column=0, columnspan=2,
                                          sticky="w", padx=4, pady=2)

    def _collect_spectrum_lyrics(self):
        spec = self.raw.setdefault("spectrum", {})
        spec["height"] = max(1, min(5, self._spec_height_var.get()))
        spec["height_scale"] = round(max(0.1, float(self._spec_height_scale_var.get())), 2)
        spec["bars"] = self._spec_bars_var.get()
        spec["fft_size"] = self._spec_fft_var.get()
        spec["smoothing"] = round(self._spec_smooth_var.get(), 2)
        spec["enabled"] = self._spec_enabled_var.get()
        spec["zhanwei_char"] = self._zhanwei_char.get()

        lyr = self.raw.setdefault("lyrics", {})
        lyr["fuzzy_match"] = self._lyr_fuzzy_var.get()
        lyr["fuzzy_threshold"] = round(self._lyr_threshold_var.get(), 2)
        lyr["offset_ms"] = self._lyr_offset_var.get()

        pb = self.raw.setdefault("playback", {})
        pb["default_volume"] = round(self._pb_vol_var.get(), 2)
        pb["playlist_mode"] = self._pb_mode_var.get()
        pb["ui_fps"] = self._pb_fps_var.get()
        pb["ui_width"] = self._pb_width_var.get()
        mq = pb.setdefault("marquee", {})
        mq["enabled"] = self._mq_enabled_var.get()
        mq["hold_secs"] = round(max(0.0, float(self._mq_hold_var.get())), 2)
        mq["step_interval"] = round(max(0.05, float(self._mq_step_var.get())), 2)
        mq["gap_cols"] = max(0, int(self._mq_gap_var.get()))

    # --- 音质增强 DSP Tab ---
    def _build_dsp_tab(self, notebook: ttk.Notebook):
        outer = ttk.Frame(notebook)
        notebook.add(outer, text="音质增强")
        canvas = tk.Canvas(outer, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        frame = ttk.Frame(canvas)
        frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_id = canvas.create_window((0, 0), window=frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        dsp = self.raw.get("dsp", {})

        # ---- 场景互斥预设 & 内容感知自适应调音 ----
        scene_box = ttk.LabelFrame(frame, text="智能场景预设 & 内容感知自适应调音")
        scene_box.pack(fill="x", padx=8, pady=4)
        ttk.Label(scene_box, text="场景互斥预设:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self._dsp_scene = tk.StringVar(value=str(dsp.get("scene", "custom") or "custom"))
        scene_cb = ttk.Combobox(
            scene_box, textvariable=self._dsp_scene, state="readonly", width=18,
            values=("custom", "hifi_direct", "master_hd", "clear_vocal", "spatial_cinema", "night_warm"),
        )
        scene_cb.grid(row=0, column=1, sticky="w", padx=4)
        scene_cb.bind("<<ComboboxSelected>>", self._on_dsp_scene_selected)
        ttk.Label(
            scene_box,
            text="hifi_direct=直通 / master_hd=母带 / clear_vocal=人声 / spatial_cinema=空间 / night_warm=深夜",
            font=("", 8),
        ).grid(row=0, column=2, sticky="w", padx=4)
        at_cfg = dsp.get("auto_tune", {}) or {}
        self._dsp_autotune_enabled = tk.BooleanVar(value=bool(at_cfg.get("enabled", False)))
        ttk.Checkbutton(
            scene_box,
            text="启用内容感知自适应调音（按单曲明暗/低频/动态/声场自动微调 DSP）",
            variable=self._dsp_autotune_enabled,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(scene_box, text="自适应强度 (0~1):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_autotune_strength = tk.DoubleVar(value=float(at_cfg.get("strength", 0.6)))
        ttk.Spinbox(
            scene_box, from_=0.0, to=1.0, increment=0.1,
            textvariable=self._dsp_autotune_strength, width=8,
        ).grid(row=2, column=1, sticky="w", padx=4)

        # ---- 响度均衡 ----
        loud = ttk.LabelFrame(frame, text="响度均衡 (LUFS)")
        loud.pack(fill="x", padx=8, pady=4)
        self._dsp_loud_enabled = tk.BooleanVar(value=dsp.get("loudness", {}).get("enabled", False))
        ttk.Checkbutton(loud, text="启用响度均衡", variable=self._dsp_loud_enabled).grid(
            row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(loud, text="目标响度 (LUFS):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_loud_target = tk.DoubleVar(value=dsp.get("loudness", {}).get("target_lufs", -16.0))
        ttk.Spinbox(loud, from_=-30, to=-8, increment=1,
                    textvariable=self._dsp_loud_target, width=8).grid(
            row=1, column=1, sticky="w")
        ttk.Label(loud, text="增益来源:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_loud_source = tk.StringVar(
            value=dsp.get("loudness", {}).get("source", "analysis"))
        ttk.Combobox(loud, textvariable=self._dsp_loud_source, state="readonly",
                     width=14, values=("analysis", "replaygain")).grid(
            row=2, column=1, sticky="w")
        ttk.Label(loud, text="replaygain=优先读文件 RG 标签（无标签自动回退实测）",
                  font=("", 8)).grid(row=2, column=2, sticky="w", padx=4)
        ttk.Label(loud, text="RG 参考响度 (LUFS):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_loud_rg_ref = tk.DoubleVar(
            value=dsp.get("loudness", {}).get("rg_reference_lufs", -18.0))
        ttk.Spinbox(loud, from_=-24, to=-12, increment=1,
                    textvariable=self._dsp_loud_rg_ref, width=8).grid(
            row=3, column=1, sticky="w")
        self._dsp_loud_cache = tk.BooleanVar(
            value=bool(dsp.get("loudness", {}).get("cache", True)))
        ttk.Checkbutton(loud, text="结果缓存（同一首曲子再次播放增益即时生效，消除起播延迟）",
                        variable=self._dsp_loud_cache).grid(
            row=4, column=0, columnspan=3, sticky="w", padx=4, pady=2)

        # ---- 虚拟低音 ----
        vbe = ttk.LabelFrame(frame, text="虚拟低音增强 (VBE)")
        vbe.pack(fill="x", padx=8, pady=4)
        self._dsp_vbe_enabled = tk.BooleanVar(value=dsp.get("vbe", {}).get("enabled", False))
        ttk.Checkbutton(vbe, text="启用虚拟低音", variable=self._dsp_vbe_enabled).grid(
            row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(vbe, text="谐波混合增益 (dB):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_vbe_gain = tk.DoubleVar(value=dsp.get("vbe", {}).get("gain_db", -9.0))
        ttk.Spinbox(vbe, from_=-18, to=3, increment=0.5,
                    textvariable=self._dsp_vbe_gain, width=8).grid(
            row=1, column=1, sticky="w")

        # ---- 软限幅器 ----
        lim = ttk.LabelFrame(frame, text="软限幅器 (Soft Limiter)")
        lim.pack(fill="x", padx=8, pady=4)
        self._dsp_lim_enabled = tk.BooleanVar(value=dsp.get("limiter", {}).get("enabled", False))
        ttk.Checkbutton(lim, text="启用软限幅器", variable=self._dsp_lim_enabled).grid(
            row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(lim, text="阈值 (dBFS):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_lim_threshold = tk.DoubleVar(value=dsp.get("limiter", {}).get("threshold_db", -1.0))
        ttk.Spinbox(lim, from_=-12, to=0, increment=0.5,
                    textvariable=self._dsp_lim_threshold, width=8).grid(
            row=1, column=1, sticky="w")
        ttk.Label(lim, text="释放时间 (ms):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_lim_release = tk.DoubleVar(value=dsp.get("limiter", {}).get("release_ms", 150.0))
        ttk.Spinbox(lim, from_=5, to=500, increment=5,
                    textvariable=self._dsp_lim_release, width=8).grid(
            row=2, column=1, sticky="w")

        # ---- 谐波激励器 ----
        exc = ttk.LabelFrame(frame, text="谐波激励器 (Exciter)")
        exc.pack(fill="x", padx=8, pady=4)
        self._dsp_exc_enabled = tk.BooleanVar(value=dsp.get("exciter", {}).get("enabled", True))
        ttk.Checkbutton(exc, text="启用激励器（高频光泽）", variable=self._dsp_exc_enabled).grid(
            row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(exc, text="起始频率 (Hz):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_exc_freq = tk.DoubleVar(value=dsp.get("exciter", {}).get("freq_hz", 3500.0))
        ttk.Spinbox(exc, from_=1000, to=8000, increment=250,
                    textvariable=self._dsp_exc_freq, width=8).grid(
            row=1, column=1, sticky="w")
        ttk.Label(exc, text="混合比例 (0~0.5):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_exc_mix = tk.DoubleVar(value=dsp.get("exciter", {}).get("mix", 0.15))
        ttk.Spinbox(exc, from_=0.0, to=0.5, increment=0.01,
                    textvariable=self._dsp_exc_mix, width=8).grid(
            row=2, column=1, sticky="w")
        ttk.Label(exc, text="饱和驱动 Drive:").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_exc_drive = tk.DoubleVar(value=float(dsp.get("exciter", {}).get("drive", 2.0)))
        ttk.Spinbox(exc, from_=0.5, to=4.0, increment=0.1,
                    textvariable=self._dsp_exc_drive, width=8).grid(
            row=3, column=1, sticky="w")
        ttk.Label(exc, text="越低越干净；内容自适应会同时收敛 mix/drive",
                  font=("", 8)).grid(row=3, column=2, sticky="w", padx=4)

        # ---- 频谱截断检测 + SBR 高频重建 ----
        sbr_cfg = dsp.get("sbr", {}) or {}
        sbr_box = ttk.LabelFrame(frame, text="频谱截断检测 + SBR 高频重建（有损音源找回空气感）")
        sbr_box.pack(fill="x", padx=8, pady=4)
        self._dsp_sbr_enabled = tk.BooleanVar(value=bool(sbr_cfg.get("enabled", False)))
        ttk.Checkbutton(sbr_box, text="启用 SBR（无损音源自动旁路，仅对检测到高频断崖的曲目介入）",
                        variable=self._dsp_sbr_enabled).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        ttk.Label(sbr_box, text="重建混合量 (0~0.6):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_sbr_mix = tk.DoubleVar(value=float(sbr_cfg.get("mix", 0.25)))
        ttk.Spinbox(sbr_box, from_=0.0, to=0.6, increment=0.05,
                    textvariable=self._dsp_sbr_mix, width=8).grid(row=1, column=1, sticky="w")
        self._dsp_sbr_auto = tk.BooleanVar(value=bool(sbr_cfg.get("auto_detect", True)))
        ttk.Checkbutton(sbr_box, text="自动检测截断频率", variable=self._dsp_sbr_auto).grid(
            row=2, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(sbr_box, text="手动截断频率 (Hz):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_sbr_cutoff = tk.DoubleVar(value=float(sbr_cfg.get("manual_cutoff_hz", 15500.0)))
        ttk.Spinbox(sbr_box, from_=10000, to=18500, increment=500,
                    textvariable=self._dsp_sbr_cutoff, width=8).grid(row=3, column=1, sticky="w")

        # ---- 动态 EQ（De-esser） ----
        deq_cfg = dsp.get("dynamic_eq", {}) or {}
        deq_box = ttk.LabelFrame(frame, text="动态 EQ（齿音抑制 De-esser + 低频动态托举）")
        deq_box.pack(fill="x", padx=8, pady=4)
        self._dsp_deq_enabled = tk.BooleanVar(value=bool(deq_cfg.get("enabled", False)))
        ttk.Checkbutton(deq_box, text="启用动态 EQ（仅在齿音超阈值时衰减，其余零染色）",
                        variable=self._dsp_deq_enabled).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        ttk.Label(deq_box, text="齿音中心频率 (Hz):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_deq_freq = tk.DoubleVar(value=float(deq_cfg.get("deess_freq_hz", 6500.0)))
        ttk.Spinbox(deq_box, from_=3500, to=10000, increment=250,
                    textvariable=self._dsp_deq_freq, width=8).grid(row=1, column=1, sticky="w")
        ttk.Label(deq_box, text="触发阈值 (dB):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_deq_thresh = tk.DoubleVar(value=float(deq_cfg.get("deess_threshold_db", -24.0)))
        ttk.Spinbox(deq_box, from_=-48, to=-6, increment=1,
                    textvariable=self._dsp_deq_thresh, width=8).grid(row=2, column=1, sticky="w")
        ttk.Label(deq_box, text="最大衰减 (dB):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_deq_cut = tk.DoubleVar(value=float(deq_cfg.get("deess_max_cut_db", 6.0)))
        ttk.Spinbox(deq_box, from_=0, to=12, increment=0.5,
                    textvariable=self._dsp_deq_cut, width=8).grid(row=3, column=1, sticky="w")
        ttk.Label(deq_box, text="低频鼓点托举 (dB):").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        self._dsp_deq_bass = tk.DoubleVar(value=float(deq_cfg.get("bass_punch_db", 0.0)))
        ttk.Spinbox(deq_box, from_=0, to=4, increment=0.5,
                    textvariable=self._dsp_deq_bass, width=8).grid(row=4, column=1, sticky="w")
        ttk.Label(deq_box, text="相对频谱门限 (dB):").grid(row=5, column=0, sticky="w", padx=4, pady=2)
        self._dsp_deq_ratio = tk.DoubleVar(value=float(deq_cfg.get("deess_ratio_threshold_db", 6.0)))
        ttk.Spinbox(deq_box, from_=0, to=18, increment=0.5,
                    textvariable=self._dsp_deq_ratio, width=8).grid(row=5, column=1, sticky="w")
        ttk.Label(deq_box, text="0=旧版纯绝对电平；>0 可保留正常镲片/空气感",
                  font=("", 8)).grid(row=5, column=2, sticky="w", padx=4)

        # ---- 瞬态整形 ----
        trn_cfg = dsp.get("transient", {}) or {}
        trn_box = ttk.LabelFrame(frame, text="瞬态整形 (Transient Shaper：鼓点弹性 / 尾音延展)")
        trn_box.pack(fill="x", padx=8, pady=4)
        self._dsp_trn_enabled = tk.BooleanVar(value=bool(trn_cfg.get("enabled", False)))
        ttk.Checkbutton(trn_box, text="启用瞬态整形", variable=self._dsp_trn_enabled).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(trn_box, text="起音 Attack (dB):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_trn_attack = tk.DoubleVar(value=float(trn_cfg.get("attack_db", 1.5)))
        ttk.Spinbox(trn_box, from_=-6, to=6, increment=0.5,
                    textvariable=self._dsp_trn_attack, width=8).grid(row=1, column=1, sticky="w")
        ttk.Label(trn_box, text="延音 Sustain (dB):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_trn_sustain = tk.DoubleVar(value=float(trn_cfg.get("sustain_db", 0.0)))
        ttk.Spinbox(trn_box, from_=-6, to=6, increment=0.5,
                    textvariable=self._dsp_trn_sustain, width=8).grid(row=2, column=1, sticky="w")

        # ---- 3 段多段动态处理 (Multiband Dynamics) ----
        mb_cfg = dsp.get("multiband", {}) or {}
        mb = ttk.LabelFrame(frame, text="3 段多段动态处理 (臻品母带 / 清亮人声 / 弹性低音)")
        mb.pack(fill="x", padx=8, pady=4)
        self._dsp_mb_enabled = tk.BooleanVar(value=mb_cfg.get("enabled", False))
        ttk.Checkbutton(mb, text="启用多段动态（LR4 三段分频：低音收紧弹性 + 人声靠前 + 高频去齿音）",
                        variable=self._dsp_mb_enabled).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(mb, text="听感预设:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_mb_preset = tk.StringVar(value=mb_cfg.get("preset", "master_hd"))
        ttk.Combobox(mb, textvariable=self._dsp_mb_preset, state="readonly", width=16,
                     values=("master_hd", "clear_vocal", "deep_bass", "transparent_hd")).grid(
            row=1, column=1, sticky="w", padx=4)
        ttk.Label(mb, text="低/中分频点 (Hz):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_mb_low = tk.DoubleVar(value=mb_cfg.get("low_hz", 180.0))
        ttk.Spinbox(mb, from_=60, to=500, increment=10,
                    textvariable=self._dsp_mb_low, width=8).grid(row=2, column=1, sticky="w")
        ttk.Label(mb, text="中/高分频点 (Hz):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_mb_high = tk.DoubleVar(value=mb_cfg.get("high_hz", 3500.0))
        ttk.Spinbox(mb, from_=1200, to=8000, increment=100,
                    textvariable=self._dsp_mb_high, width=8).grid(row=3, column=1, sticky="w")
        ttk.Label(mb, text="干湿混合 (0~1):").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        self._dsp_mb_mix = tk.DoubleVar(value=mb_cfg.get("mix", 1.0))
        ttk.Spinbox(mb, from_=0.0, to=1.0, increment=0.05,
                    textvariable=self._dsp_mb_mix, width=8).grid(row=4, column=1, sticky="w")

        # ---- 声场展宽器 ----
        wid = ttk.LabelFrame(frame, text="声场展宽器 (Stereo Widener)")
        wid.pack(fill="x", padx=8, pady=4)
        self._dsp_wid_enabled = tk.BooleanVar(value=dsp.get("widener", {}).get("enabled", True))
        ttk.Checkbutton(wid, text="启用声场展宽（M/S 扩展）", variable=self._dsp_wid_enabled).grid(
            row=0, column=0, sticky="w", padx=4, pady=2)
        ttk.Label(wid, text="展宽系数 (1~2):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_wid_width = tk.DoubleVar(value=dsp.get("widener", {}).get("width", 1.3))
        ttk.Spinbox(wid, from_=1.0, to=2.0, increment=0.1,
                    textvariable=self._dsp_wid_width, width=8).grid(
            row=1, column=1, sticky="w")
        ttk.Label(wid, text="低频保护 (Hz):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_wid_hp = tk.DoubleVar(value=dsp.get("widener", {}).get("hp_freq_hz", 250.0))
        ttk.Spinbox(wid, from_=80, to=500, increment=10,
                    textvariable=self._dsp_wid_hp, width=8).grid(
            row=2, column=1, sticky="w")
        ttk.Label(wid, text="房间混响 (0~1):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_wid_room = tk.DoubleVar(value=dsp.get("widener", {}).get("room_mix", 0.0))
        ttk.Spinbox(wid, from_=0.0, to=1.0, increment=0.02,
                    textvariable=self._dsp_wid_room, width=8).grid(
            row=3, column=1, sticky="w")
        ttk.Label(wid, text="混响预延迟 (ms):").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        self._dsp_wid_predelay = tk.DoubleVar(value=dsp.get("widener", {}).get("room_predelay_ms", 18.0))
        ttk.Spinbox(wid, from_=0.0, to=80.0, increment=2.0,
                    textvariable=self._dsp_wid_predelay, width=8).grid(
            row=4, column=1, sticky="w")
        ttk.Label(wid, text="混响衰减 (0~1):").grid(row=5, column=0, sticky="w", padx=4, pady=2)
        self._dsp_wid_decay = tk.DoubleVar(value=dsp.get("widener", {}).get("room_decay", 0.45))
        ttk.Spinbox(wid, from_=0.0, to=1.0, increment=0.05,
                    textvariable=self._dsp_wid_decay, width=8).grid(
            row=5, column=1, sticky="w")
        ttk.Label(wid, text="高频阻尼 (0.05~0.92):").grid(row=6, column=0, sticky="w", padx=4, pady=2)
        self._dsp_wid_damp = tk.DoubleVar(value=dsp.get("widener", {}).get("room_damping", 0.5))
        ttk.Spinbox(wid, from_=0.05, to=0.92, increment=0.05,
                    textvariable=self._dsp_wid_damp, width=8).grid(
            row=6, column=1, sticky="w")

        # ---- FFT 分段卷积引擎 ----
        cv_cfg = dsp.get("convolver", {}) or {}
        cv = ttk.LabelFrame(frame, text="FFT 分段卷积引擎 (Convolver)")
        cv.pack(fill="x", padx=8, pady=4)
        self._dsp_cv_enabled = tk.BooleanVar(value=cv_cfg.get("enabled", False))
        ttk.Checkbutton(cv, text="启用卷积器（内置预设 / AutoEq FIR / 音乐厅 IR / HRTF）",
                        variable=self._dsp_cv_enabled).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=4, pady=2)

        # 内置目录 assets/ir 自动识别下拉预设
        from mp.convolver import list_builtin_irs
        self._builtin_ir_map = {name: rel for name, rel in list_builtin_irs()}
        ttk.Label(cv, text="内置预设 (assets/ir):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cv_preset = tk.StringVar(value="")
        preset_cb = ttk.Combobox(
            cv, textvariable=self._dsp_cv_preset, state="readonly",
            width=34, values=tuple(self._builtin_ir_map.keys()),
        )
        preset_cb.grid(row=1, column=1, sticky="ew", padx=4, pady=2)
        preset_cb.bind("<<ComboboxSelected>>", self._on_convolver_preset_selected)

        ttk.Label(cv, text="脉冲响应 WAV:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cv_path = tk.StringVar(value=cv_cfg.get("ir_path", ""))
        ttk.Entry(cv, textvariable=self._dsp_cv_path, width=36).grid(
            row=2, column=1, sticky="ew", padx=4)
        ttk.Button(cv, text="浏览...", command=self._browse_convolver_ir).grid(
            row=2, column=2, padx=4)
        ttk.Label(cv, text="干湿混合 (0~1):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cv_mix = tk.DoubleVar(value=cv_cfg.get("mix", 1.0))
        ttk.Spinbox(cv, from_=0.0, to=1.0, increment=0.05,
                    textvariable=self._dsp_cv_mix, width=8).grid(
            row=3, column=1, sticky="w")
        ttk.Label(cv, text="增益微调 (dB):").grid(row=4, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cv_gain = tk.DoubleVar(value=cv_cfg.get("gain_db", 0.0))
        ttk.Spinbox(cv, from_=-24.0, to=24.0, increment=0.5,
                    textvariable=self._dsp_cv_gain, width=8).grid(
            row=4, column=1, sticky="w")
        self._dsp_cv_norm = tk.BooleanVar(value=cv_cfg.get("auto_normalize", True))
        ttk.Checkbutton(cv, text="自动能量归一化（防不同 IR 爆音）",
                        variable=self._dsp_cv_norm).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=4, pady=2)

        # ---- 耳机交叉馈送 (Crossfeed) ----
        cf_cfg = dsp.get("crossfeed", {}) or {}
        cf = ttk.LabelFrame(frame, text="耳机交叉馈送 (Crossfeed BS2B + ITD)")
        cf.pack(fill="x", padx=8, pady=4)
        self._dsp_cf_enabled = tk.BooleanVar(value=cf_cfg.get("enabled", False))
        ttk.Checkbutton(cf, text="启用耳机交叉馈送（缓解头中效应）",
                        variable=self._dsp_cf_enabled).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(cf, text="截止频率 (Hz):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cf_fcut = tk.DoubleVar(value=cf_cfg.get("fcut_hz", 700.0))
        ttk.Spinbox(cf, from_=300.0, to=2000.0, increment=50.0,
                    textvariable=self._dsp_cf_fcut, width=8).grid(
            row=1, column=1, sticky="w")
        ttk.Label(cf, text="串音衰减 (dB):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cf_feed = tk.DoubleVar(value=cf_cfg.get("feed_db", 4.5))
        ttk.Spinbox(cf, from_=1.0, to=15.0, increment=0.5,
                    textvariable=self._dsp_cf_feed, width=8).grid(
            row=2, column=1, sticky="w")
        ttk.Label(cf, text="双耳延迟 ITD (ms):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_cf_itd = tk.DoubleVar(value=cf_cfg.get("itd_ms", 0.25))
        ttk.Spinbox(cf, from_=0.0, to=1.0, increment=0.05,
                    textvariable=self._dsp_cf_itd, width=8).grid(
            row=3, column=1, sticky="w")

        # ---- ISO 226 等响度动态补偿 ----
        al_cfg = dsp.get("adaptive_loudness", {}) or {}
        al = ttk.LabelFrame(frame, text="ISO 226 等响度动态补偿 (Adaptive Loudness)")
        al.pack(fill="x", padx=8, pady=4)
        self._dsp_al_enabled = tk.BooleanVar(value=al_cfg.get("enabled", False))
        ttk.Checkbutton(al, text="启用等响度补偿（小音量自动补低高频，满幅自动归零）",
                        variable=self._dsp_al_enabled).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=2)
        ttk.Label(al, text="参考满幅音量 (0.2~1):").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._dsp_al_ref = tk.DoubleVar(value=al_cfg.get("ref_volume", 0.85))
        ttk.Spinbox(al, from_=0.2, to=1.0, increment=0.05,
                    textvariable=self._dsp_al_ref, width=8).grid(
            row=1, column=1, sticky="w")
        ttk.Label(al, text="最大低频补偿 (dB):").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        self._dsp_al_bass = tk.DoubleVar(value=al_cfg.get("max_bass_db", 7.5))
        ttk.Spinbox(al, from_=0.0, to=12.0, increment=0.5,
                    textvariable=self._dsp_al_bass, width=8).grid(
            row=2, column=1, sticky="w")
        ttk.Label(al, text="最大高频补偿 (dB):").grid(row=3, column=0, sticky="w", padx=4, pady=2)
        self._dsp_al_treble = tk.DoubleVar(value=al_cfg.get("max_treble_db", 3.0))
        ttk.Spinbox(al, from_=0.0, to=6.0, increment=0.5,
                    textvariable=self._dsp_al_treble, width=8).grid(
            row=3, column=1, sticky="w")

        ttk.Label(frame, text="提示: 各模块独立开关，全部关闭时为纯净输出。"
                              "处理顺序 (dsp.chain) 请在 config.yaml 中编辑；保存后按 r 热重载。",
                  foreground="#888").pack(anchor="w", padx=8, pady=4)

    def _on_convolver_preset_selected(self, _event=None):
        name = self._dsp_cv_preset.get()
        rel = getattr(self, "_builtin_ir_map", {}).get(name, "")
        if rel:
            self._dsp_cv_path.set(rel)
            # FIR 音色预设默认 100% 湿声，空间混响预设默认 25% 湿声
            if name.startswith(("01_", "02_")):
                self._dsp_cv_mix.set(1.0)
            else:
                self._dsp_cv_mix.set(0.25)

    def _browse_convolver_ir(self):
        path = filedialog.askopenfilename(
            title="选择脉冲响应 WAV 文件",
            filetypes=[("WAV 脉冲响应", "*.wav"), ("所有文件", "*.*")],
        )
        if path:
            self._dsp_cv_path.set(path)

    def _on_dsp_scene_selected(self, _event=None):
        """选择场景互斥预设后，将互斥开关与参数立即同步到界面控件。"""
        scene_id = self._dsp_scene.get()
        if scene_id == "custom":
            return
        try:
            from mp.dsp_presets import apply_scene_preset_to_raw
            patched = apply_scene_preset_to_raw(self.raw.get("dsp", {}), scene_id)
            self._dsp_vbe_enabled.set(bool(patched.get("vbe", {}).get("enabled", False)))
            if "gain_db" in patched.get("vbe", {}):
                self._dsp_vbe_gain.set(float(patched["vbe"]["gain_db"]))
            self._dsp_exc_enabled.set(bool(patched.get("exciter", {}).get("enabled", False)))
            if "freq_hz" in patched.get("exciter", {}):
                self._dsp_exc_freq.set(float(patched["exciter"]["freq_hz"]))
            if "mix" in patched.get("exciter", {}):
                self._dsp_exc_mix.set(float(patched["exciter"]["mix"]))
            self._dsp_mb_enabled.set(bool(patched.get("multiband", {}).get("enabled", False)))
            if "preset" in patched.get("multiband", {}):
                self._dsp_mb_preset.set(str(patched["multiband"]["preset"]))
            if "mix" in patched.get("multiband", {}):
                self._dsp_mb_mix.set(float(patched["multiband"]["mix"]))
            self._dsp_wid_enabled.set(bool(patched.get("widener", {}).get("enabled", False)))
            if "width" in patched.get("widener", {}):
                self._dsp_wid_width.set(float(patched["widener"]["width"]))
            if "room_mix" in patched.get("widener", {}):
                self._dsp_wid_room.set(float(patched["widener"]["room_mix"]))
            self._dsp_cv_enabled.set(bool(patched.get("convolver", {}).get("enabled", False)))
            if "ir_path" in patched.get("convolver", {}):
                self._dsp_cv_path.set(str(patched["convolver"]["ir_path"]))
            if "mix" in patched.get("convolver", {}):
                self._dsp_cv_mix.set(float(patched["convolver"]["mix"]))
            self._dsp_cf_enabled.set(bool(patched.get("crossfeed", {}).get("enabled", False)))
            self._dsp_al_enabled.set(bool(patched.get("adaptive_loudness", {}).get("enabled", False)))
            self._dsp_lim_enabled.set(bool(patched.get("limiter", {}).get("enabled", True)))
        except Exception:
            pass

    def _collect_dsp(self):
        dsp = self.raw.setdefault("dsp", {})
        dsp["scene"] = self._dsp_scene.get() or "custom"
        at = dsp.setdefault("auto_tune", {})
        at["enabled"] = bool(self._dsp_autotune_enabled.get())
        at["strength"] = round(float(self._dsp_autotune_strength.get()), 2)
        dsp.setdefault("loudness", {})["enabled"] = self._dsp_loud_enabled.get()
        dsp["loudness"]["target_lufs"] = self._dsp_loud_target.get()
        dsp["loudness"]["source"] = self._dsp_loud_source.get()
        dsp["loudness"]["rg_reference_lufs"] = self._dsp_loud_rg_ref.get()
        dsp["loudness"]["cache"] = bool(self._dsp_loud_cache.get())
        dsp.setdefault("vbe", {})["enabled"] = self._dsp_vbe_enabled.get()
        dsp["vbe"]["gain_db"] = self._dsp_vbe_gain.get()
        dsp.setdefault("limiter", {})["enabled"] = self._dsp_lim_enabled.get()
        dsp["limiter"]["threshold_db"] = self._dsp_lim_threshold.get()
        dsp["limiter"]["release_ms"] = self._dsp_lim_release.get()
        exc = dsp.setdefault("exciter", {})
        exc["enabled"] = self._dsp_exc_enabled.get()
        exc["freq_hz"] = self._dsp_exc_freq.get()
        exc["mix"] = round(self._dsp_exc_mix.get(), 3)
        exc["drive"] = round(float(self._dsp_exc_drive.get()), 2)
        mb = dsp.setdefault("multiband", {})
        mb["enabled"] = self._dsp_mb_enabled.get()
        mb["preset"] = self._dsp_mb_preset.get() or "master_hd"
        mb["low_hz"] = self._dsp_mb_low.get()
        mb["high_hz"] = self._dsp_mb_high.get()
        mb["mix"] = round(self._dsp_mb_mix.get(), 2)

        wid = dsp.setdefault("widener", {})
        wid["enabled"] = self._dsp_wid_enabled.get()
        wid["width"] = round(self._dsp_wid_width.get(), 2)
        wid["hp_freq_hz"] = self._dsp_wid_hp.get()
        wid["room_mix"] = round(self._dsp_wid_room.get(), 3)
        wid["room_predelay_ms"] = round(self._dsp_wid_predelay.get(), 1)
        wid["room_decay"] = round(self._dsp_wid_decay.get(), 2)
        wid["room_damping"] = round(self._dsp_wid_damp.get(), 2)

        cv = dsp.setdefault("convolver", {})
        cv["enabled"] = self._dsp_cv_enabled.get()
        cv["ir_path"] = self._dsp_cv_path.get().strip()
        cv["mix"] = round(self._dsp_cv_mix.get(), 3)
        cv["gain_db"] = round(self._dsp_cv_gain.get(), 2)
        cv["auto_normalize"] = bool(self._dsp_cv_norm.get())

        cf = dsp.setdefault("crossfeed", {})
        cf["enabled"] = self._dsp_cf_enabled.get()
        cf["fcut_hz"] = self._dsp_cf_fcut.get()
        cf["feed_db"] = round(self._dsp_cf_feed.get(), 2)
        cf["itd_ms"] = round(self._dsp_cf_itd.get(), 3)

        al = dsp.setdefault("adaptive_loudness", {})
        al["enabled"] = self._dsp_al_enabled.get()
        al["ref_volume"] = round(self._dsp_al_ref.get(), 2)
        al["max_bass_db"] = round(self._dsp_al_bass.get(), 2)
        al["max_treble_db"] = round(self._dsp_al_treble.get(), 2)

        sbr = dsp.setdefault("sbr", {})
        sbr["enabled"] = bool(self._dsp_sbr_enabled.get())
        sbr["mix"] = round(float(self._dsp_sbr_mix.get()), 3)
        sbr["auto_detect"] = bool(self._dsp_sbr_auto.get())
        sbr["manual_cutoff_hz"] = float(self._dsp_sbr_cutoff.get())

        deq = dsp.setdefault("dynamic_eq", {})
        deq["enabled"] = bool(self._dsp_deq_enabled.get())
        deq["deess_freq_hz"] = float(self._dsp_deq_freq.get())
        deq["deess_threshold_db"] = float(self._dsp_deq_thresh.get())
        deq["deess_max_cut_db"] = round(float(self._dsp_deq_cut.get()), 2)
        deq["bass_punch_db"] = round(float(self._dsp_deq_bass.get()), 2)
        deq["deess_ratio_threshold_db"] = round(float(self._dsp_deq_ratio.get()), 2)

        trn = dsp.setdefault("transient", {})
        trn["enabled"] = bool(self._dsp_trn_enabled.get())
        trn["attack_db"] = round(float(self._dsp_trn_attack.get()), 2)
        trn["sustain_db"] = round(float(self._dsp_trn_sustain.get()), 2)

        # 若用户开启了新模块而 chain 尚未包含，自动补齐到 loudness 之前
        chain = dsp.get("chain")
        if isinstance(chain, list):
            for mod, enabled in (
                ("sbr", sbr["enabled"]),
                ("dynamic_eq", deq["enabled"]),
                ("transient", trn["enabled"]),
                ("multiband", mb["enabled"]),
                ("convolver", cv["enabled"]),
                ("crossfeed", cf["enabled"]),
                ("adaptive_loudness", al["enabled"]),
            ):
                if enabled and mod not in chain:
                    ins = chain.index("loudness") if "loudness" in chain else len(chain)
                    chain.insert(ins, mod)

    # --- 播放与输出 Tab ---
    def _build_playout_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="播放与输出")
        pb = self.raw.get("playback", {}) or {}
        out = self.raw.get("output", {}) or {}

        # ---- 输出链路 ----
        of = ttk.LabelFrame(frame, text="输出链路（默认共享模式，不影响其他应用播放）")
        of.pack(fill="x", padx=8, pady=4)
        ttk.Label(of, text="采样率策略:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self._out_mode = tk.StringVar(value=out.get("samplerate_mode", "auto"))
        ttk.Combobox(of, textvariable=self._out_mode, state="readonly",
                     width=10, values=("auto", "device")).grid(
            row=0, column=1, sticky="w")
        ttk.Label(of, text="device=解码侧重采样到设备混音率，混音器直通（避免系统二次 SRC）",
                  font=("", 8)).grid(row=0, column=2, sticky="w", padx=4)
        ttk.Label(of, text="重采样器:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._out_resampler = tk.StringVar(value=out.get("resampler", "swr"))
        ttk.Combobox(of, textvariable=self._out_resampler, state="readonly",
                     width=10, values=("swr", "soxr")).grid(
            row=1, column=1, sticky="w")
        ttk.Label(of, text="soxr 质量更高；ffmpeg 未编译 libsoxr 时自动回退 swr",
                  font=("", 8)).grid(row=1, column=2, sticky="w", padx=4)
        ttk.Label(of, text="设备混音率 (0=自动探测):").grid(
            row=2, column=0, sticky="w", padx=4, pady=2)
        self._out_rate = tk.IntVar(value=int(out.get("device_rate", 0) or 0))
        ttk.Spinbox(of, from_=0, to=768000, increment=1000,
                    textvariable=self._out_rate, width=9).grid(
            row=2, column=1, sticky="w")
        ttk.Label(of, text="输出设备 (空=系统默认):").grid(
            row=3, column=0, sticky="w", padx=4, pady=2)
        self._out_device = tk.StringVar(value=str(out.get("device", "") or ""))
        ttk.Combobox(of, textvariable=self._out_device, width=40,
                     values=self._list_output_devices()).grid(
            row=3, column=1, columnspan=2, sticky="w")
        self._out_exclusive = tk.BooleanVar(value=bool(out.get("exclusive", False)))
        ttk.Checkbutton(
            of, text="WASAPI 独占模式（绕过系统混音器；播放期间其他应用无声；"
                     "失败自动回退共享）",
            variable=self._out_exclusive).grid(
            row=4, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        ttk.Button(of, text="测试独占", command=self._test_exclusive).grid(
            row=5, column=0, sticky="w", padx=4, pady=2)
        self._out_test_label = ttk.Label(of, text="（不出声；检测所选设备能否以独占打开）",
                                         font=("", 8), wraplength=520, justify="left")
        self._out_test_label.grid(row=5, column=1, columnspan=2, sticky="w", padx=4)
        self._out_auto_switch = tk.BooleanVar(value=bool(out.get("auto_switch_device", True)))
        ttk.Checkbutton(
            of, text="自动切换输出设备（插拔耳机/蓝牙切换系统默认输出时无缝重连音频流）",
            variable=self._out_auto_switch).grid(
            row=6, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        self._out_profile_isolation = tk.BooleanVar(value=bool(out.get("profile_isolation", False)))
        ttk.Checkbutton(
            of, text="配置隔离（记忆不同输出设备的独立 EQ/AutoEq/DSP/音量 配置并自动切换）",
            variable=self._out_profile_isolation).grid(
            row=7, column=0, columnspan=3, sticky="w", padx=4, pady=2)

        # ---- 播放 ----
        pf = ttk.LabelFrame(frame, text="播放")
        pf.pack(fill="x", padx=8, pady=4)
        self._pb_gapless = tk.BooleanVar(value=bool(pb.get("gapless", False)))
        ttk.Checkbutton(pf, text="无缝播放（曲尾预启动下一首解码；自动切曲生效，手动 n/p 仍淡入）",
                        variable=self._pb_gapless).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        self._pb_mono = tk.BooleanVar(value=bool(pb.get("mono", False)))
        ttk.Checkbutton(pf, text="单声道混音", variable=self._pb_mono).grid(
            row=1, column=0, sticky="w", padx=4, pady=2)
        self._pb_balance = tk.DoubleVar(value=float(pb.get("balance", 0.0) or 0.0))
        ttk.Label(pf, text="声道平衡:").grid(row=2, column=0, sticky="w", padx=4, pady=2)
        bal_scale = ttk.Scale(pf, from_=-1.0, to=1.0, orient="horizontal",
                              variable=self._pb_balance, length=200)
        bal_scale.grid(row=2, column=1, sticky="w", padx=4)
        self._pb_balance_label = ttk.Label(pf, text=f"{self._pb_balance.get():+.2f}", width=6)
        self._pb_balance_label.grid(row=2, column=2, sticky="w")
        bal_scale.configure(command=self._on_balance_change)
        ttk.Label(pf, text="左 ← 0 → 右", font=("", 8)).grid(
            row=2, column=3, sticky="w", padx=4)
        self._pb_chain_info = tk.BooleanVar(value=bool(pb.get("show_chain_info", False)))
        ttk.Checkbutton(pf, text="界面显示音频链路信息行（采样率/重采样/DSP 模块/增益）",
                        variable=self._pb_chain_info).grid(
            row=3, column=0, columnspan=3, sticky="w", padx=4, pady=2)

    def _test_exclusive(self):
        """静音探测独占能否打开（播放中独占会占用设备，探测可能因此失败）"""
        try:
            from mp.player import probe_exclusive
            ok, msg = probe_exclusive(self._out_device.get())
        except Exception as e:
            ok, msg = False, f"探测失败: {e}"
        self._out_test_label.config(text=("✓ " if ok else "✗ ") + msg)

    @staticmethod
    def _list_output_devices() -> list:
        """枚举 WASAPI 输出设备名（独占只能走 WASAPI；无 sounddevice 时返回空）"""
        try:
            import sounddevice as sd
            devs = sd.query_devices()
            for api in sd.query_hostapis():
                if "WASAPI" in api["name"]:
                    return [devs[i]["name"] for i in api["devices"]
                            if devs[i]["max_output_channels"] > 0]
        except Exception:
            pass
        return []

    def _on_balance_change(self, value):
        try:
            self._pb_balance_label.config(text=f"{float(value):+.2f}")
        except Exception:
            pass

    def _collect_playout(self):
        pb = self.raw.setdefault("playback", {})
        pb["gapless"] = bool(self._pb_gapless.get())
        pb["mono"] = bool(self._pb_mono.get())
        pb["balance"] = round(float(self._pb_balance.get()), 2)
        pb["show_chain_info"] = bool(self._pb_chain_info.get())
        out = self.raw.setdefault("output", {})
        out["samplerate_mode"] = self._out_mode.get()
        out["resampler"] = self._out_resampler.get()
        out["device_rate"] = int(self._out_rate.get())
        out["device"] = self._out_device.get().strip()
        out["exclusive"] = bool(self._out_exclusive.get())
        out["auto_switch_device"] = bool(self._out_auto_switch.get())
        out["profile_isolation"] = bool(self._out_profile_isolation.get())

    # --- 音频目录 Tab ---
    def _build_dirs_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="音频目录")

        top = ttk.Frame(frame)
        top.pack(fill="x", padx=8, pady=8)
        ttk.Button(top, text="添加文件夹", command=self._add_folder).pack(side="left", padx=4)
        ttk.Button(top, text="添加文件", command=self._add_file).pack(side="left", padx=4)
        ttk.Button(top, text="删除选中", command=self._remove_dir).pack(side="left", padx=4)

        ttk.Label(frame, text="音频目录:").pack(anchor="w", padx=8)
        dirs = self.raw.get("music_dirs", [])
        if isinstance(dirs, str):
            dirs = [dirs]
        self._dirs_listbox = tk.Listbox(frame, height=8)
        self._dirs_listbox.pack(fill="both", expand=True, padx=8, pady=4)
        for d in dirs:
            self._dirs_listbox.insert("end", d)

        lyr_frame = ttk.Frame(frame)
        lyr_frame.pack(fill="x", padx=8, pady=(4, 8))
        ttk.Label(lyr_frame, text="歌词目录:").pack(side="left")
        self._lyrics_dir_var = tk.StringVar(value=self.raw.get("lyrics_dir", ""))
        ttk.Entry(lyr_frame, textvariable=self._lyrics_dir_var, width=40).pack(
            side="left", padx=4, fill="x", expand=True)
        ttk.Button(lyr_frame, text="浏览…", command=self._browse_lyrics_dir).pack(side="left")

    def _add_folder(self):
        path = filedialog.askdirectory(title="选择音频文件夹")
        if path:
            self._dirs_listbox.insert("end", path)

    def _add_file(self):
        path = filedialog.askopenfilename(
            title="选择音频文件",
            filetypes=[("音频", "*.mp3 *.wav *.flac *.ogg *.m4a *.aiff *.aif"), ("所有文件", "*.*")])
        if path:
            self._dirs_listbox.insert("end", path)

    def _remove_dir(self):
        sel = self._dirs_listbox.curselection()
        for idx in reversed(sel):
            self._dirs_listbox.delete(idx)

    def _browse_lyrics_dir(self):
        path = filedialog.askdirectory(title="选择歌词目录")
        if path:
            self._lyrics_dir_var.set(path)

    def _collect_dirs(self):
        dirs = list(self._dirs_listbox.get(0, "end"))
        self.raw["music_dirs"] = dirs
        self.raw.pop("music_dir", None)
        self.raw["lyrics_dir"] = self._lyrics_dir_var.get()

    # --- 在线音乐 Tab ---
    def _build_online_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="在线音乐")
        om = self.raw.get("online_music", {})

        grp = ttk.LabelFrame(frame, text="音质设置")
        grp.pack(fill="x", padx=8, pady=8)

        ttk.Label(grp, text="QQ音乐音质:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self._om_qq_quality = tk.IntVar(value=om.get("qq_quality", 320))
        ttk.Combobox(grp, textvariable=self._om_qq_quality, state="readonly",
                     width=8, values=[128, 320]).grid(row=0, column=1, sticky="w")

        ttk.Label(grp, text="网易云音乐音质:").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self._om_wy_quality = tk.StringVar(value=om.get("wy_quality", "exhigh"))
        ttk.Combobox(grp, textvariable=self._om_wy_quality, state="readonly",
                     width=10, values=["standard", "higher", "exhigh",
                                        "lossless", "hires"]).grid(row=1, column=1, sticky="w")

        ttk.Label(frame, text="提示: QQ音乐默认320k，失败自动回退128k。网易云默认exhigh(320k)。",
                  foreground="#888").pack(anchor="w", padx=8, pady=4)
        ttk.Label(frame, text="登录请在播放器中按 o 进入在线模式，选择平台后扫码登录。",
                  foreground="#888").pack(anchor="w", padx=8, pady=2)

        dl = ttk.LabelFrame(frame, text="下载设置")
        dl.pack(fill="x", padx=8, pady=8)
        ttk.Label(dl, text="下载目录:").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self._om_download_dir = tk.StringVar(value=om.get("download_dir", ""))
        ttk.Entry(dl, textvariable=self._om_download_dir, width=44).grid(
            row=0, column=1, sticky="we", padx=4)
        ttk.Button(dl, text="浏览…", command=self._browse_download_dir).grid(
            row=0, column=2, padx=4)
        ttk.Label(dl, text="播放在线歌曲时按 d 下载到该目录，同时保存歌词并写入标签封面；"
                  "默认 download_musics 子目录（相对路径以程序目录为基准）。",
                  foreground="#888").grid(row=1, column=0, columnspan=3,
                                          sticky="w", padx=4, pady=2)

    def _browse_download_dir(self):
        path = filedialog.askdirectory(title="选择在线歌曲下载目录")
        if path:
            self._om_download_dir.set(path)

    def _collect_online(self):
        om = self.raw.setdefault("online_music", {})
        om["qq_quality"] = int(self._om_qq_quality.get())
        om["wy_quality"] = self._om_wy_quality.get()
        om["download_dir"] = self._om_download_dir.get().strip()

    # --- 按键绑定 Tab ---
    def _build_keybind_tab(self, notebook: ttk.Notebook):
        frame = ttk.Frame(notebook)
        notebook.add(frame, text="按键绑定")
        self._keybind_vars = {}

        kb_raw = self.raw.get("keybindings", {}) or {}
        for row, (field, label, default) in enumerate(KEYBIND_ACTIONS):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w",
                                              padx=8, pady=3)
            var = tk.StringVar(value=kb_raw.get(field, default))
            ent = ttk.Entry(frame, textvariable=var, width=10, justify="center")
            ent.grid(row=row, column=1, padx=4, pady=3)
            self._keybind_vars[field] = var
            ttk.Label(frame, text=f"默认: {default}", foreground="#888").grid(
                row=row, column=2, sticky="w")

        ttk.Label(frame, text="输入单个字符；空格请输入 space，Tab 请输入 tab（不区分大小写）。"
                  "\n方向键（音量/快进快退）与选择器/在线模式内部按键不支持自定义。"
                  "\n方向键（音量/快进快退）与选择器/在线模式内部按键不支持自定义。",
                  foreground="#888").grid(row=len(KEYBIND_ACTIONS), column=0,
                                          columnspan=3, sticky="w", padx=8, pady=8)

    def _collect_keybindings(self):
        kb = self.raw.setdefault("keybindings", {})
        for field, _, default in KEYBIND_ACTIONS:
            v = self._keybind_vars[field].get().strip().lower()
            kb[field] = v if v else default

    # ---------- 关闭 ----------
    def _on_close(self):
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    import argparse
    parser = argparse.ArgumentParser(description="终端音乐播放器 GUI 配置工具")
    parser.add_argument("-c", "--config", default=None, help="配置文件路径")
    args = parser.parse_args()
    cfg_path = args.config or _default_cfg_path()
    gui = ConfigGUI(cfg_path)
    gui.run()


if __name__ == "__main__":
    main()
