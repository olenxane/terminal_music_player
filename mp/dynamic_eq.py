"""动态 EQ（Dynamic EQ / De-esser）：侧链包络追踪的齿音动态抑制 + 可选低频动态托举。

与静态 EQ 的区别：
- 仅在齿音（默认 5~8.5kHz）能量超过阈值时动态衰减该频段，非齿音与安静段落零染色直通；
- 立体声联动侧链包络检测，保证声像中心不左右漂移。
"""
from __future__ import annotations

import math
import numpy as np

try:
    from scipy.signal import butter, sosfilt
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


class DynamicEQ:
    """动态 EQ：齿音抑制（De-esser）+ 可选动态低频托举。"""

    def __init__(
        self,
        fs: int,
        channels: int = 2,
        deess_freq_hz: float = 6500.0,
        deess_threshold_db: float = -24.0,
        deess_max_cut_db: float = 6.0,
        bass_punch_db: float = 0.0,
        attack_ms: float = 2.0,
        release_ms: float = 45.0,
        deess_ratio_threshold_db: float = 6.0,
    ):
        self.fs = max(8000, int(fs))
        self.channels = max(1, int(channels))
        self.enabled = True
        self.deess_freq_hz = float(min(max(deess_freq_hz, 3500.0), 10000.0))
        self.deess_threshold_db = float(min(max(deess_threshold_db, -48.0), -6.0))
        self.deess_max_cut_db = float(min(max(deess_max_cut_db, 0.0), 12.0))
        self.bass_punch_db = float(min(max(bass_punch_db, 0.0), 4.0))
        # 相对频谱门限：齿音频段不仅要绝对超阈，还必须比 1~5kHz 人声主体异常突出。
        # 0 表示关闭相对门限，退化为旧版纯绝对电平检测。
        self.deess_ratio_threshold_db = float(min(max(deess_ratio_threshold_db, 0.0), 18.0))

        self._thresh_lin = 10.0 ** (self.deess_threshold_db / 20.0)
        self._min_gain = 10.0 ** (-self.deess_max_cut_db / 20.0)
        self._atk_a = math.exp(-1.0 / max(1.0, self.fs * max(0.5, attack_ms) / 1000.0))
        self._rel_a = math.exp(-1.0 / max(1.0, self.fs * max(5.0, release_ms) / 1000.0))
        self._bass_fast_a = math.exp(-1.0 / max(1.0, self.fs * 0.004))
        self._bass_slow_a = math.exp(-1.0 / max(1.0, self.fs * 0.080))
        self._ratio_thresh_lin = 10.0 ** (self.deess_ratio_threshold_db / 20.0)

        # 齿音实际衰减统计（正值 dB）
        self.peak_gr_db = 0.0
        self._gr_sum_db = 0.0
        self._gr_frames = 0

        self._sos_sib = None
        self._sos_body = None
        self._sos_bass = None
        if _HAS_SCIPY:
            nyq = self.fs * 0.5
            lo = max(2500.0, self.deess_freq_hz * 0.72)
            hi = min(nyq * 0.92, self.deess_freq_hz * 1.32)
            if hi > lo + 200.0:
                self._sos_sib = butter(2, [lo / nyq, hi / nyq], btype="bandpass", output="sos")
            body_hi = min(nyq * 0.45, 5000.0)
            if body_hi > 1200.0:
                self._sos_body = butter(2, [1000.0 / nyq, body_hi / nyq], btype="bandpass", output="sos")
            b_lo = max(35.0, 55.0)
            b_hi = min(nyq * 0.45, 115.0)
            if b_hi > b_lo + 10.0:
                self._sos_bass = butter(2, [b_lo / nyq, b_hi / nyq], btype="bandpass", output="sos")

        self.reset()

    @property
    def avg_gr_db(self) -> float:
        return self._gr_sum_db / self._gr_frames if self._gr_frames else 0.0

    def reset(self):
        self._env_sib = 0.0
        self._env_body = 0.0
        self._env_sib_prev = 0.0
        self._env_body_prev = 0.0
        self._env_bass_fast = 0.0
        self._env_bass_slow = 0.0
        self.peak_gr_db = 0.0
        self._gr_sum_db = 0.0
        self._gr_frames = 0
        if self._sos_sib is not None:
            self._zi_sib = [np.zeros((self._sos_sib.shape[0], 2), dtype=np.float64)
                            for _ in range(self.channels)]
        else:
            self._zi_sib = []
        if self._sos_body is not None:
            self._zi_body = [np.zeros((self._sos_body.shape[0], 2), dtype=np.float64)
                             for _ in range(self.channels)]
        else:
            self._zi_body = []
        if self._sos_bass is not None:
            self._zi_bass = [np.zeros((self._sos_bass.shape[0], 2), dtype=np.float64)
                             for _ in range(self.channels)]
        else:
            self._zi_bass = []

    def process(self, data: np.ndarray) -> np.ndarray:
        if not self.enabled or not _HAS_SCIPY:
            return data
        if data is None or data.size == 0:
            return data
        if self.deess_max_cut_db <= 0.01 and self.bass_punch_db <= 0.01:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        inp = data[:, None].astype(np.float64, copy=False) if single else data.astype(np.float64, copy=False)
        n, n_ch = inp.shape
        use_ch = min(n_ch, self.channels)
        out = inp.copy()

        # 1. 动态齿音抑制（De-esser）
        if self._sos_sib is not None and self.deess_max_cut_db > 0.01:
            sib = np.empty((n, use_ch), dtype=np.float64)
            body = None
            if self._sos_body is not None and self.deess_ratio_threshold_db > 0.01:
                body = np.empty((n, use_ch), dtype=np.float64)
            for ch in range(use_ch):
                sib[:, ch], self._zi_sib[ch] = sosfilt(
                    self._sos_sib, inp[:, ch], zi=self._zi_sib[ch]
                )
                if body is not None:
                    body[:, ch], self._zi_body[ch] = sosfilt(
                        self._sos_body, inp[:, ch], zi=self._zi_body[ch]
                    )
            # 立体声联动侧链幅度包络
            peak = np.max(np.abs(sib), axis=1)
            body_peak = np.max(np.abs(body), axis=1) if body is not None else None
            # 帧精确分段包络：每个样本最多只递推一次指数平滑（可整段向量化），
            # 齿音包络沿用 8 帧降采样网格，但跨块携带上一网格值做连续线性插值。
            step = 8
            n_sub = max(1, (n + step - 1) // step)
            env_sub = np.empty(n_sub, dtype=np.float64)
            body_env_sub = np.zeros(n_sub, dtype=np.float64)
            e = self._env_sib
            eb = self._env_body
            k = 0
            pos = 0
            while pos < n:
                end = min(n, pos + step)
                frac = end - pos
                atk_f = self._atk_a ** frac
                rel_f = self._rel_a ** frac
                p = float(np.max(peak[pos:end]))
                a = atk_f if p > e else rel_f
                e = a * e + (1.0 - a) * p
                env_sub[k] = e
                if body_peak is not None:
                    pb = float(np.max(body_peak[pos:end]))
                    ab = atk_f if pb > eb else rel_f
                    eb = ab * eb + (1.0 - ab) * pb
                    body_env_sub[k] = eb
                pos = end
                k += 1
            self._env_sib = e
            self._env_body = eb

            # 连续插值网格：起点为上一块尾部包络，终点为本块各 8 帧节点。
            # 避免了“每块首样本直接跳到新包络”的台阶，也让分块与整块在数学上对齐。
            nodes = np.concatenate(([self._env_sib_prev], env_sub))
            starts = (np.arange(n_sub, dtype=np.float64) - 1.0) * step
            frame_idx = np.arange(n, dtype=np.float64)
            seg = np.minimum((frame_idx // step).astype(np.int64), n_sub - 1)
            tt = (frame_idx - starts[seg]) / float(step)
            env = nodes[seg] + (nodes[seg + 1] - nodes[seg]) * tt
            self._env_sib_prev = float(env_sub[-1])
            if body_peak is not None:
                nodes_b = np.concatenate(([self._env_body_prev], body_env_sub))
                body_env = nodes_b[seg] + (nodes_b[seg + 1] - nodes_b[seg]) * tt
                self._env_body_prev = float(body_env_sub[-1])
            else:
                body_env = np.zeros(n, dtype=np.float64)

            # 绝对电平给出基础衰减；相对频谱门限负责区分“刺耳齿音”与
            # 正常镲片/气声。主体很强时，相同高频绝对能量不再被过度处理。
            gain = np.ones(n, dtype=np.float64)
            abs_ratio = env / self._thresh_lin
            abs_over = env > self._thresh_lin
            if body is not None and self.deess_ratio_threshold_db > 0.01:
                rel_ratio = env / np.maximum(body_env, 1e-6)
                rel_over = rel_ratio > self._ratio_thresh_lin
                trigger = abs_over & rel_over
            else:
                trigger = abs_over
            if np.any(trigger):
                ratio = abs_ratio[trigger]
                # 3:1 压缩映射：gain = ratio^(-2/3)
                g_over = np.power(ratio, -2.0 / 3.0)
                gain[trigger] = np.maximum(g_over, self._min_gain)

            # 只减掉被衰减的齿音分量，其余频段 100% 保持原样
            cut_amount = (1.0 - gain)[:, None]
            out[:, :use_ch] -= sib * cut_amount
            gr_pos_db = -20.0 * np.log10(np.maximum(gain, 1e-9))
            self.peak_gr_db = max(self.peak_gr_db, float(np.max(gr_pos_db)))
            self._gr_sum_db += float(np.sum(gr_pos_db))
            self._gr_frames += int(gr_pos_db.size)

        # 2. 可选低频动态托举（仅在鼓点瞬态高出稳态包络时温和提升）
        if self._sos_bass is not None and self.bass_punch_db > 0.01:
            bass = np.empty((n, use_ch), dtype=np.float64)
            for ch in range(use_ch):
                bass[:, ch], self._zi_bass[ch] = sosfilt(
                    self._sos_bass, inp[:, ch], zi=self._zi_bass[ch]
                )
            b_peak = np.max(np.abs(bass), axis=1)
            step = 8
            n_sub = max(1, (n + step - 1) // step)
            af = self._bass_fast_a ** step
            as_ = self._bass_slow_a ** step
            boost_sub = np.zeros(n_sub, dtype=np.float64)
            ef = self._env_bass_fast
            es = self._env_bass_slow
            max_add = (10.0 ** (self.bass_punch_db / 20.0)) - 1.0
            for i in range(n_sub):
                p = float(np.max(b_peak[i * step:min(n, (i + 1) * step)]))
                ef = af * ef + (1.0 - af) * p
                es = as_ * es + (1.0 - as_) * p
                if ef > es + 1e-4:
                    ratio = min(1.0, (ef - es) / (es + 0.05))
                    boost_sub[i] = max_add * ratio
            self._env_bass_fast = ef
            self._env_bass_slow = es
            if n_sub == 1:
                boost = np.full(n, boost_sub[0], dtype=np.float64)
            else:
                xs = np.linspace(0, n - 1, n_sub)
                boost = np.interp(np.arange(n, dtype=np.float64), xs, boost_sub)
            out[:, :use_ch] += bass * boost[:, None]

        res = out[:, 0] if single else out
        return res.astype(in_dtype, copy=False)
