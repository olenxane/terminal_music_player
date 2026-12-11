"""耳机交叉馈送（Headphone Crossfeed）：BS2B 互补网络 + ITD 微延迟。

将对侧声道经低通（模拟头部声影效应）与微延迟（模拟双耳时间差 ITD）后
适度混入本侧声道，并对直通支路做高频搁架补偿，缓解耳机听音的"头中效应"。

流式处理：每声道独立保存滤波器与延迟线状态，分块调用之间连续。
"""
from __future__ import annotations
import numpy as np

try:
    from scipy.signal import lfilter
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


class Crossfeed:
    """BS2B 风格耳机交叉馈送 + 可选 ITD 延迟。

    预设参考（fcut_hz, feed_db）：
    - 默认（自然）：700 Hz, -4.5 dB, itd_ms=0.25
    - Chu Moy：700 Hz, -6.0 dB
    - Jan Meier：650 Hz, -9.5 dB
    """

    def __init__(self, fs: int, channels: int = 2,
                 fcut_hz: float = 700.0,
                 feed_db: float = 4.5,
                 itd_ms: float = 0.25):
        self.fs = int(fs)
        self.channels = int(channels)
        self.enabled = True
        self.fcut_hz = float(min(max(fcut_hz, 300.0), 2000.0))
        self.feed_db = float(min(max(feed_db, 1.0), 15.0))
        self.itd_ms = float(min(max(itd_ms, 0.0), 1.0))

        self._build()

    def _build(self):
        # BS2B 一阶互补滤波器系数（精确对齐 Bauer stereophonic-to-binaural DSP）
        # low_gain: 交叉支路直流增益；high_gain: 直通支路高频补偿
        feed_lin = 10.0 ** (-self.feed_db / 20.0)
        # 保持单声道总响度恒定：direct_dc + cross_dc = 1
        cross_dc = feed_lin / (1.0 + feed_lin)
        direct_dc = 1.0 / (1.0 + feed_lin)

        # 一阶低通：x = exp(-2*pi*fc/fs)
        x_lp = float(np.exp(-2.0 * np.pi * self.fcut_hz / self.fs))
        self._b_lp = np.array([cross_dc * (1.0 - x_lp)], dtype=np.float64)
        self._a_lp = np.array([1.0, -x_lp], dtype=np.float64)

        # 直通高频搁架：低频增益 direct_dc，高频增益 1.0（在 fcut 处过渡）
        # H_hs(z) = direct_dc + (1 - direct_dc) * (1 - H_lp_unit(z))
        #         = 1 - (1 - direct_dc) * (1 - x) / (1 - x z^-1)
        #         = [direct_dc + (1 - direct_dc)*x, -x] / [1, -x]
        b0_hs = direct_dc + (1.0 - direct_dc) * x_lp
        b1_hs = -x_lp
        self._b_hs = np.array([b0_hs, b1_hs], dtype=np.float64)
        self._a_hs = np.array([1.0, -x_lp], dtype=np.float64)

        self._delay_samples = max(0, int(round(self.fs * self.itd_ms / 1000.0)))
        self.reset()

    def reset(self):
        self._zi_lp = [np.zeros(1, dtype=np.float64) for _ in range(2)]
        self._zi_hs = [np.zeros(1, dtype=np.float64) for _ in range(2)]
        self._delay_buf = [np.zeros(self._delay_samples, dtype=np.float64) for _ in range(2)]

    def process(self, data: np.ndarray) -> np.ndarray:
        """处理立体声音频块。非立体声或未启用时直通。"""
        if not self.enabled or not _HAS_SCIPY:
            return data
        if data.ndim < 2 or data.shape[1] != 2 or data.shape[0] == 0:
            return data

        in_dtype = data.dtype
        inp = data.astype(np.float64, copy=False)
        n = inp.shape[0]
        l_in = inp[:, 0]
        r_in = inp[:, 1]

        # 直通支路高频搁架
        l_dir, self._zi_hs[0] = lfilter(self._b_hs, self._a_hs, l_in, zi=self._zi_hs[0])
        r_dir, self._zi_hs[1] = lfilter(self._b_hs, self._a_hs, r_in, zi=self._zi_hs[1])

        # 交叉支路低通
        l_cross, self._zi_lp[0] = lfilter(self._b_lp, self._a_lp, l_in, zi=self._zi_lp[0])
        r_cross, self._zi_lp[1] = lfilter(self._b_lp, self._a_lp, r_in, zi=self._zi_lp[1])

        # ITD 微延迟
        d = self._delay_samples
        if d > 0:
            for idx, sig in ((0, l_cross), (1, r_cross)):
                prev = self._delay_buf[idx]
                if n >= d:
                    delayed = np.concatenate([prev, sig[:-d]])
                    self._delay_buf[idx] = sig[-d:].copy()
                else:
                    delayed = prev[:n].copy()
                    self._delay_buf[idx] = np.concatenate([prev[n:], sig])
                if idx == 0:
                    l_cross = delayed
                else:
                    r_cross = delayed

        out = np.empty_like(inp)
        out[:, 0] = l_dir + r_cross
        out[:, 1] = r_dir + l_cross
        return out.astype(in_dtype, copy=False)
