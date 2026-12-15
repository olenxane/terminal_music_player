"""瞬态整形器（Transient Shaper）：快/慢双包络差分离起音（Attack）与延音（Sustain）。

原理：
- 快包络（~1.5ms 起 / ~20ms 释）紧贴瞬态起音；
- 慢包络（~25ms 起 / ~180ms 释）跟踪音符延音体；
- diff_db = 20*log10((fast + eps) / (slow + eps))：
  - diff_db > 0 对应起音瞬间（鼓点、拨弦），施加 attack_db；
  - diff_db < 0 对应延音尾韵，施加 sustain_db；
- 立体声联动包络检测，声像居中不偏移，增益平滑无喀哒声。
"""
from __future__ import annotations

import math
import numpy as np


class TransientShaper:
    """双包络瞬态整形器（Attack + Sustain 独立可调）。"""

    def __init__(
        self,
        fs: int,
        channels: int = 2,
        attack_db: float = 1.5,
        sustain_db: float = 0.0,
    ):
        self.fs = max(8000, int(fs))
        self.channels = max(1, int(channels))
        self.enabled = True
        self.attack_db = float(min(max(attack_db, -6.0), 6.0))
        self.sustain_db = float(min(max(sustain_db, -6.0), 6.0))

        self._fast_atk = math.exp(-1.0 / max(1.0, self.fs * 0.0015))
        self._fast_rel = math.exp(-1.0 / max(1.0, self.fs * 0.020))
        self._slow_atk = math.exp(-1.0 / max(1.0, self.fs * 0.025))
        self._slow_rel = math.exp(-1.0 / max(1.0, self.fs * 0.180))
        self._gain_smooth = math.exp(-1.0 / max(1.0, self.fs * 0.003))
        self.reset()

    def reset(self):
        self._env_fast = 0.0
        self._env_slow = 0.0
        self._cur_gain = 1.0

    def process(self, data: np.ndarray) -> np.ndarray:
        if not self.enabled or data is None or data.size == 0:
            return data
        if abs(self.attack_db) < 1e-3 and abs(self.sustain_db) < 1e-3:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        inp = data[:, None].astype(np.float64, copy=False) if single else data.astype(np.float64, copy=False)
        n = inp.shape[0]

        # 立体声联动幅度包络
        lvl = np.max(np.abs(inp), axis=1)
        step = 8
        n_sub = max(1, (n + step - 1) // step)
        fa = self._fast_atk ** step
        fr = self._fast_rel ** step
        sa = self._slow_atk ** step
        sr = self._slow_rel ** step
        gs = self._gain_smooth ** step

        ef = self._env_fast
        es = self._env_slow
        cg = self._cur_gain
        gains_sub = np.empty(n_sub, dtype=np.float64)
        atk_db = self.attack_db
        sus_db = self.sustain_db

        for i in range(n_sub):
            p = float(np.max(lvl[i * step:min(n, (i + 1) * step)]))
            ef = (fa if p > ef else fr) * ef + (1.0 - (fa if p > ef else fr)) * p
            es = (sa if p > es else sr) * es + (1.0 - (sa if p > es else sr)) * p

            # 静音底噪区不做放大，避免抬高噪声底
            if max(ef, es) < 1e-4:
                target_g = 1.0
            else:
                diff = (ef - es) / (ef + es + 1e-6)  # [-1, +1]
                if diff > 0.0:
                    # 起音区：按归一化瞬态强度映射至 attack_db
                    g_db = atk_db * min(1.0, diff * 2.2)
                else:
                    # 延音区：按归一化尾音强度映射至 sustain_db
                    g_db = sus_db * min(1.0, (-diff) * 2.2)
                target_g = 10.0 ** (g_db / 20.0)

            cg = gs * cg + (1.0 - gs) * target_g
            gains_sub[i] = cg

        self._env_fast = ef
        self._env_slow = es
        self._cur_gain = cg

        if n_sub == 1:
            g_curve = np.full(n, gains_sub[0], dtype=np.float64)
        else:
            xs = np.linspace(0, n - 1, n_sub)
            g_curve = np.interp(np.arange(n, dtype=np.float64), xs, gains_sub)

        out = inp * g_curve[:, None]
        res = out[:, 0] if single else out
        return res.astype(in_dtype, copy=False)
