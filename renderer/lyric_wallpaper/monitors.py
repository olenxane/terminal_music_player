"""显示器枚举与目标显示器解析。

显示器编号约定（对用户暴露）：
- 编号 1..N 按 EnumDisplayMonitors 枚举顺序；Windows 通常把主屏排第一，
  所以「显示器 1」一般就是主屏（符合直觉）。
- 配置里也可写 "primary" 显式锁定主屏（枚举顺序无关）。

配置（lyrics_theme.json → global.monitors）：
- 缺省/"primary"  → 只主屏
- "all"           → 全部枚举到的显示器
- "1"/"2"/...     → 指定编号（数字字符串）
- 数字 1/2/...    → 同上
- [1, 2, ...]     → 指定多个编号
"""
from __future__ import annotations

import ctypes

from . import win32 as w


class Monitor:
    __slots__ = ("index", "device", "primary", "rect")

    def __init__(self, index: int, device: str, primary: bool, rect: w.RECT):
        self.index = index          # 1-based 枚举序号（用户配置用这个）
        self.device = device        # "\\.\DISPLAY1" 等
        self.primary = primary
        self.rect = rect            # 屏幕坐标 rcMonitor

    @property
    def width(self) -> int:
        return self.rect.right - self.rect.left

    @property
    def height(self) -> int:
        return self.rect.bottom - self.rect.top

    def signature(self):
        """用于判断显示器集合/布局是否变化（比较元组）。"""
        r = self.rect
        return (self.index, self.device, self.primary,
                r.left, r.top, r.right, r.bottom)


def enum_monitors() -> list[Monitor]:
    """按枚举顺序列出所有显示器（物理像素）。失败时返回空表。"""
    out: list[Monitor] = []

    @w.MONITORENUMPROC
    def cb(hmon, hdc, lprect, lparam):
        mi = w.MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(w.MONITORINFOEXW)
        if w.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = w.RECT(mi.rcMonitor.left, mi.rcMonitor.top,
                       mi.rcMonitor.right, mi.rcMonitor.bottom)
            out.append(Monitor(len(out) + 1, mi.szDevice,
                               bool(mi.dwFlags & w.MONITORINFOF_PRIMARY), r))
        return True

    # 保留引用，防止枚举过程中 GC 回收回调
    w.user32.EnumDisplayMonitors(None, None, cb, 0)
    return out


def primary_signature() -> tuple | None:
    """主屏的 signature，用作 fallback。"""
    for m in enum_monitors():
        if m.primary:
            return m.signature()
    return None


def resolve_monitors(cfg, all_mons: list[Monitor]) -> list[Monitor]:
    """按配置从 all_mons 中挑出目标显示器；空结果回退主屏。

    cfg 可能是 None/str/int/list。未知/无命中 → 主屏。
    """
    if not all_mons:
        return []
    primary = next((m for m in all_mons if m.primary), all_mons[0])

    # 规范化配置为编号集合；None/""/"primary" → 主屏
    if cfg is None or cfg == "" or cfg == "primary":
        return [primary]
    if cfg == "all":
        return list(all_mons)

    wanted: set[int] = set()
    if isinstance(cfg, int) and not isinstance(cfg, bool):
        wanted.add(cfg)
    elif isinstance(cfg, str):
        try:
            wanted.add(int(cfg.strip()))
        except (TypeError, ValueError):
            return [primary]
    elif isinstance(cfg, (list, tuple)):
        for v in cfg:
            try:
                wanted.add(int(v))
            except (TypeError, ValueError):
                pass
    if not wanted:
        return [primary]

    picked = [m for m in all_mons if m.index in wanted]
    return picked if picked else [primary]


def signature_of(monitors: list[Monitor]) -> tuple:
    """多屏 signature 集合；用于检测布局/配置变化。"""
    return tuple(sorted(m.signature() for m in monitors))


def describe(monitors: list[Monitor]) -> str:
    """简短描述，用于日志。"""
    parts = []
    for m in monitors:
        tag = "主" if m.primary else "副"
        parts.append(f"#{m.index}({tag},{m.width}x{m.height}"
                     f"@{m.rect.left},{m.rect.top})")
    return " ".join(parts)
