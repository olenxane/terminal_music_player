"""lyrics_theme.json 加载 + mtime 轮询热重载（对照 config.rs）。

结构：{ "global": {...}, "effect": "cover_fade", "cover_fade": {...}, ... }
"""
from __future__ import annotations

import json
import os
import sys
import time


def default_global() -> dict:
    return {
        "fps_cap": 30,
        "surface_scale": 1.0,
        "opacity": 1.0,
        "visibility_fade_ms": 400,
        "paused_opacity": 0.6,
        "monitors": "primary",
    }


class GlobalCfg:
    __slots__ = ("fps_cap", "surface_scale", "opacity",
                 "visibility_fade_ms", "paused_opacity", "monitors")

    def __init__(self, d: dict):
        try:
            fps = int(float(d.get("fps_cap", 30) or 30))
        except (TypeError, ValueError):
            fps = 30
        self.fps_cap = max(1, min(240, fps))
        self.surface_scale = float(d.get("surface_scale", 1.0) or 1.0)
        self.opacity = float(d.get("opacity", 1.0) or 1.0)
        self.visibility_fade_ms = int(d.get("visibility_fade_ms", 400) or 400)
        self.paused_opacity = float(d.get("paused_opacity", 0.6) or 0.6)
        # 目标显示器：None/"primary"=主屏；"all"=全部；"1"/"2"/int=指定编号；
        # list[int]=多个。原样保留给 monitors.resolve_monitors 解析。
        v = d.get("monitors", "primary")
        if isinstance(v, bool):
            v = "primary"
        elif isinstance(v, (list, tuple)):
            v = [int(x) for x in v
                 if isinstance(x, (int, float)) and not isinstance(x, bool)]
            if not v:
                v = "primary"
        elif isinstance(v, (int, float)):
            v = int(v)
        elif isinstance(v, str):
            v = v.strip() or "primary"
        else:
            v = "primary"
        self.monitors = v


def _num(d: dict, k: str, default: float, lo: float, hi: float) -> float:
    v = d.get(k, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        v = default
    return max(lo, min(hi, float(v)))


class SpectrumBarCfg:
    """底部频谱条：global.spectrum_bar 块，对所有动效生效。"""

    def __init__(self, d: dict):
        from .effects import parse_color
        d = d if isinstance(d, dict) else {}
        self.enabled = bool(d.get("enabled", False))
        self.height = _num(d, "height", 70, 4, 600)
        self.bars = int(_num(d, "bars", 64, 8, 256))
        self.gap = _num(d, "gap", 0.35, 0.0, 0.9)
        self.opacity = _num(d, "opacity", 0.75, 0.0, 1.0)
        self.bottom_margin = _num(d, "bottom_margin", 0, 0, 2000)
        self.mirror = bool(d.get("mirror", True))
        self.color_low = (parse_color(str(d.get("color_low", "")))
                          or [1.0, 1.0, 1.0, 1.0])
        self.color_high = (parse_color(str(d.get("color_high", "")))
                           or [0.55, 0.75, 1.0, 1.0])


def _script_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


class ThemeFile:
    """与脚本同级的 lyrics_theme.json；不存在则回退内置默认。"""

    def __init__(self, path: str):
        self.path = path
        self.root: dict = {}
        self.global_ = GlobalCfg(default_global())
        self.spectrum_bar = SpectrumBarCfg({})
        self.effect_id = "cover_fade"
        self._last_mtime: float | None = None
        self._last_check = 0.0
        self.reload()

    @classmethod
    def default_path(cls) -> str:
        return os.path.join(_script_dir(), "lyrics_theme.json")

    def _read(self) -> tuple[dict, float | None]:
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            mtime = None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                root = json.load(f)
            if not isinstance(root, dict):
                root = {}
        except (OSError, json.JSONDecodeError) as e:
            print(f"[theme] 解析失败，使用默认值: {e}", file=sys.stderr)
            root = {}
        return root, mtime

    def reload(self):
        root, mtime = self._read()
        self.root = root
        self.global_ = GlobalCfg(root.get("global") or {})
        self.spectrum_bar = SpectrumBarCfg(
            (root.get("global") or {}).get("spectrum_bar"))
        self.effect_id = str(root.get("effect", "cover_fade"))
        self._last_mtime = mtime
        self._last_check = time.monotonic()

    def poll_reload(self) -> bool:
        """轮询（每秒至多一次）；变化则重解析。失败保留旧配置。"""
        if time.monotonic() - self._last_check < 1.0:
            return False
        self._last_check = time.monotonic()
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            mtime = None
        if mtime == self._last_mtime:
            return False
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                root = json.load(f)
            if not isinstance(root, dict):
                root = {}
        except (OSError, json.JSONDecodeError) as e:
            print(f"[theme] 热重载解析失败，保留旧配置: {e}", file=sys.stderr)
            self._last_mtime = mtime
            return True
        self._last_mtime = mtime
        self.root = root
        self.global_ = GlobalCfg(root.get("global") or {})
        self.spectrum_bar = SpectrumBarCfg(
            (root.get("global") or {}).get("spectrum_bar"))
        self.effect_id = str(root.get("effect", "cover_fade"))
        return True

    def effect_params(self) -> dict:
        return self.root.get(self.effect_id) or {}


def write_theme_atomic(path: str, root: dict) -> None:
    """先写临时文件再替换，避免热重载读到半截 JSON。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(root, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
