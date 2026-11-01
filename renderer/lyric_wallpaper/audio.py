"""频谱状态：接收播放器推来的频段能量，做平滑、过期回落与节拍检测。

播放器约 20fps 推 spectrum，渲染端 30fps；显示值按快升慢降追目标值，
超过 STALE_MS 没收到新帧就把目标归零，暂停/断连时自然落下。
"""
from __future__ import annotations

import math
import time

STALE_MS = 300.0
ATTACK_MS = 45.0
RELEASE_MS = 200.0
PULSE_DECAY_MS = 240.0
BEAT_MIN_GAP_MS = 200.0


class AudioState:
    def __init__(self, bands: int = 32):
        self.n = bands
        self.target = [0.0] * bands
        self.bands = [0.0] * bands
        self.energy = 0.0
        self.bass = 0.0
        self.mid = 0.0
        self.treble = 0.0
        self.pulse = 0.0          # 节拍脉冲，命中时置 1 后指数衰减
        self.beat_count = 0
        self._last_feed = -1e9
        self._bass_avg = 0.0
        self._since_beat = 1e9

    def feed(self, bands: list[float]):
        if not bands:
            return
        if len(bands) != self.n:
            bands = resample(bands, self.n)
        self.target = list(bands)
        self._last_feed = time.monotonic() * 1000.0
        self._detect_beat()

    def _detect_beat(self):
        k = max(1, self.n // 8)
        bass = sum(self.target[:k]) / k
        # 长期均值约 1s 时间常数；超出均值一截且间隔足够才算一拍
        if (bass > 0.18 and bass > self._bass_avg * 1.18 + 0.04 and
                self._since_beat > BEAT_MIN_GAP_MS):
            self.pulse = 1.0
            self.beat_count += 1
            self._since_beat = 0.0
        self._bass_avg += (bass - self._bass_avg) * 0.06

    def fresh(self) -> bool:
        return time.monotonic() * 1000.0 - self._last_feed < STALE_MS

    def active(self) -> bool:
        return self.fresh() or self.energy > 0.003 or self.pulse > 0.003

    def tick(self, dt_ms: float):
        if not self.fresh():
            self.target = [0.0] * self.n
        up = 1.0 - math.exp(-dt_ms / ATTACK_MS)
        down = 1.0 - math.exp(-dt_ms / RELEASE_MS)
        b = self.bands
        for i, t in enumerate(self.target):
            v = b[i]
            b[i] = v + (t - v) * (up if t > v else down)
            if b[i] < 0.002:
                b[i] = 0.0
        n = self.n
        k1, k2 = max(1, n // 8), max(2, n // 2)
        self.bass = sum(b[:k1]) / k1
        self.mid = sum(b[k1:k2]) / max(1, k2 - k1)
        self.treble = sum(b[k2:]) / max(1, n - k2)
        self.energy = sum(b) / n
        self.pulse *= math.exp(-dt_ms / PULSE_DECAY_MS)
        if self.pulse < 0.002:
            self.pulse = 0.0
        self._since_beat += dt_ms


def resample(src: list[float], n: int) -> list[float]:
    """线性插值把频段数组重采样到 n 个。"""
    m = len(src)
    if m == 0:
        return [0.0] * n
    if m == n:
        return list(src)
    if m == 1 or n == 1:
        return [src[0]] * n
    out = []
    for i in range(n):
        x = i * (m - 1) / (n - 1)
        a = int(x)
        b = min(a + 1, m - 1)
        f = x - a
        out.append(src[a] * (1.0 - f) + src[b] * f)
    return out
