"""动画系统：easing + 属性 tween（对照 anim.rs）。

每个属性一个 Tween；节点持有 Anims，tick(dt_ms) 推进。
"""
from __future__ import annotations

import math


class Ease:
    Linear = 0
    OutCubic = 1       # 起步快收尾缓，淡入淡出/上浮常用
    InOutCubic = 2
    OutBack = 3        # 冲过终点再回弹，弹出缩放用


def eval_ease(ease: int, t: float) -> float:
    t = max(0.0, min(1.0, t))
    if ease == Ease.Linear:
        return t
    if ease == Ease.OutCubic:
        return 1.0 - (1.0 - t) ** 3
    if ease == Ease.OutBack:
        c1 = 1.70158
        return 1.0 + (c1 + 1.0) * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2
    # InOutCubic
    return 4.0 * t * t * t if t < 0.5 else 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


class Tween:
    __slots__ = ("from_", "to", "elapsed", "dur", "ease")

    def __init__(self, from_: float, to: float, dur_ms: float, ease: int):
        self.from_ = from_
        self.to = to
        self.elapsed = 0.0
        self.dur = max(1.0, dur_ms)
        self.ease = ease

    def value(self) -> float:
        t = max(0.0, min(1.0, self.elapsed / self.dur))
        return self.from_ + (self.to - self.from_) * eval_ease(self.ease, t)

    def tick(self, dt_ms: float) -> bool:
        self.elapsed += dt_ms
        return self.elapsed < self.dur

    def finished(self) -> bool:
        return self.elapsed >= self.dur


class Anims:
    """节点的可动画属性集：None=静止（取 base）。"""

    __slots__ = ("opacity", "offset_y", "scale")

    def __init__(self):
        self.opacity: Tween | None = None
        self.offset_y: Tween | None = None
        self.scale: Tween | None = None

    def active(self) -> bool:
        return self.opacity is not None or self.offset_y is not None or self.scale is not None


def val(anim: Tween | None, base: float) -> float:
    """取属性当前值：有动画取动画值，无动画取 base。"""
    if anim is None:
        return base
    return anim.to if anim.finished() else anim.value()
