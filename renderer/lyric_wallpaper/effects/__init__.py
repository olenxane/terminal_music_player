"""Effect 接口 + Schema 校验 + 注册表（对照 effects/mod.rs）。

主题文件按 effect 字段选 ID，参数块由动效自己的 Schema 校验/补默认值
（热重载同样走这条路）。
"""
from __future__ import annotations


class ParamTy:
    Number = 0
    Bool = 1
    Str = 2
    Color = 3


def parse_color(s: str):
    """#RRGGBB / #RRGGBBAA → [r,g,b,a] 0..1，失败 None。"""
    if not s or not s.startswith("#"):
        return None
    h = s[1:]

    def p(i):
        return int(h[i:i + 2], 16) / 255.0

    try:
        if len(h) == 6:
            return [p(0), p(2), p(4), 1.0]
        if len(h) == 8:
            return [p(0), p(2), p(4), p(6)]
    except (ValueError, IndexError):
        return None
    return None


class Schema:
    """参数表：json 路径 → (类型, 默认值)。合并时未知键丢弃。"""

    def __init__(self, items):
        # items: [(path, ParamTy, default)]
        self.items = items

    def merge(self, params: dict, errs: list) -> dict:
        out = {}
        for path, ty, default in self.items:
            v = _lookup(params, path)
            if v is None:
                _insert(out, path, default)
                continue
            ok = ((ty == ParamTy.Number and isinstance(v, (int, float)) and
                   not isinstance(v, bool)) or
                  (ty == ParamTy.Bool and isinstance(v, bool)) or
                  (ty == ParamTy.Str and isinstance(v, str)) or
                  (ty == ParamTy.Color and isinstance(v, str) and
                   parse_color(v) is not None))
            if ok:
                _insert(out, path, v)
            else:
                errs.append(f"参数 {path} 类型不符，用默认值 {default}")
                _insert(out, path, default)
        return out


def _lookup(v: dict, path: str):
    cur = v
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _insert(map_: dict, path: str, v):
    parts = path.split(".")
    cur = map_
    for p in parts[:-1]:
        if p not in cur or not isinstance(cur[p], dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = v


def merged_num(merged: dict, path: str) -> float:
    v = _lookup(merged, path)
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def merged_str(merged: dict, path: str) -> str:
    v = _lookup(merged, path)
    return str(v) if v is not None else ""


def merged_bool(merged: dict, path: str) -> bool:
    return bool(_lookup(merged, path))


def create_effect(effect_id: str):
    from . import (aurora_wave, beat_pulse, cover_fade, kinetic_type,
                   list_scroll, stack_flip, starfield, vinyl_spectrum,
                   video_wallpaper)
    if effect_id == "kinetic_type":
        return kinetic_type.KineticType()
    if effect_id == "aurora_wave":
        return aurora_wave.AuroraWave()
    if effect_id == "starfield":
        return starfield.Starfield()
    if effect_id == "stack_flip":
        return stack_flip.StackFlip()
    if effect_id == "list_scroll":
        return list_scroll.ListScroll()
    if effect_id == "beat_pulse":
        return beat_pulse.BeatPulse()
    if effect_id == "vinyl_spectrum":
        return vinyl_spectrum.VinylSpectrum()
    if effect_id == "video_wallpaper":
        return video_wallpaper.VideoWallpaper()
    return cover_fade.CoverFade()
