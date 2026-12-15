"""谐波激励器（Harmonic Exciter）。

提取高频段（默认 3.5kHz 以上）信号，经 4× 过采样非线性软饱和产生
奇/偶次谐波，抗混叠低通并降采样后与延迟对齐的干声以低比例混合，
为人声齿音、hi-hat 等高频成分补充光泽且避免高频混叠失真。

流式处理：每声道独立保存滤波器与延迟线状态，分块调用之间连续。
"""
from __future__ import annotations
import numpy as np

try:
    from scipy.signal import butter, lfilter
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


def _kaiser_lpf(numtaps: int, cutoff: float, beta: float = 5.0) -> np.ndarray:
    """设计单位直流增益的 Kaiser 窗低通 FIR（cutoff 为归一化频率 0..1，1=Nyquist）。"""
    mid = (numtaps - 1) / 2.0
    n = np.arange(numtaps, dtype=np.float64) - mid
    h = np.sinc(cutoff * n) * np.kaiser(numtaps, beta)
    s = float(np.sum(h))
    return h / s if s != 0.0 else h


class Exciter:
    """激励器：HPF 提取高频 → 4×过采样软饱和（奇+偶次谐波）→ 抗混叠降采样 → LPF 限带 → 混合。

    enabled 关闭或 scipy 缺失时由调用方旁路；seek 时调用 reset() 清空状态。
    """

    def __init__(self, fs: int, channels: int = 2,
                 freq_hz: float = 3500.0,
                 mix: float = 0.15,
                 drive: float = 2.0,
                 lpf_hz: float = 16000.0,
                 oversample: int = 4,
                 even_bias: float = 0.08):
        if not _HAS_SCIPY:
            raise RuntimeError("激励器需要 scipy")

        self.fs = int(fs)
        self.channels = int(channels)
        self.mix = float(min(max(mix, 0.0), 0.5))
        self._cur_mix = self.mix
        self.drive = float(drive)
        self.even_bias = float(min(max(even_bias, 0.0), 0.5))
        self.oversample = int(oversample) if oversample in (1, 2, 4) else 4
        self.enabled = True

        nyq = self.fs / 2.0
        hp_fc = float(min(max(freq_hz, 1000.0), nyq * 0.45))
        lp_fc = float(min(lpf_hz, nyq * 0.9))

        self._b_hpf, self._a_hpf = butter(2, hp_fc / nyq, btype="high")
        self._b_lpf, self._a_lpf = butter(2, lp_fc / nyq, btype="low")

        # 过采样抗混叠 FIR（升采样和降采样共用同一线性相位半带/四分之一带低通）
        if self.oversample > 1:
            # 抽头数取 8*os + 1（4x 时为 33 抽头），使双程群延迟恰好为整数原样本数
            taps = 8 * self.oversample + 1
            cutoff = 0.85 / self.oversample
            base_fir = _kaiser_lpf(taps, cutoff, beta=5.0)
            self._fir_up = base_fir * self.oversample
            self._fir_dn = base_fir
            self._dry_delay = (taps - 1) // self.oversample
        else:
            self._fir_up = None
            self._fir_dn = None
            self._dry_delay = 0

        self.reset()

    def _init_states(self):
        n_hpf = max(len(self._b_hpf), len(self._a_hpf)) - 1
        n_lpf = max(len(self._b_lpf), len(self._a_lpf)) - 1
        self._zi_hpf = [np.zeros(n_hpf, dtype=np.float64) for _ in range(self.channels)]
        self._zi_lpf = [np.zeros(n_lpf, dtype=np.float64) for _ in range(self.channels)]
        if self.oversample > 1 and self._fir_up is not None:
            n_fir = len(self._fir_up) - 1
            self._zi_up = [np.zeros(n_fir, dtype=np.float64) for _ in range(self.channels)]
            self._zi_dn = [np.zeros(n_fir, dtype=np.float64) for _ in range(self.channels)]
            self._dry_buf = [np.zeros(self._dry_delay, dtype=np.float64)
                             for _ in range(self.channels)]
        else:
            self._zi_up = None
            self._zi_dn = None
            self._dry_buf = None

    def _saturate(self, band: np.ndarray) -> np.ndarray:
        """非对称软饱和：在奇次谐波基础上加入少量偶次谐波并去除直流偏置。"""
        k = self.drive
        if self.even_bias > 0.0:
            dc = np.tanh(k * self.even_bias)
            sat = (np.tanh(k * (band + self.even_bias)) - dc) / k
        else:
            sat = np.tanh(k * band) / k
        return sat - band

    def process(self, data: np.ndarray) -> np.ndarray:
        """处理音频块。data: shape (n, channels) 或 (n,) float32/float64，返回同形状同类型数组。"""
        if not self.enabled:
            return data
        if not _HAS_SCIPY:
            return data

        target_mix = float(min(max(self.mix, 0.0), 0.5))
        if target_mix <= 0.0 and self._cur_mix <= 0.0:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        out = data.astype(np.float64, copy=True)
        if single:
            out = out.reshape(-1, 1)
        n_frames = out.shape[0]
        if n_frames == 0:
            return data
        n_ch = min(out.shape[1], self.channels)

        # 块内斜坡平滑 mix，避免热调参数时出现台阶爆音
        if abs(target_mix - self._cur_mix) > 1e-6:
            mix_curve = np.linspace(self._cur_mix, target_mix, n_frames, dtype=np.float64)
        else:
            mix_curve = target_mix
        self._cur_mix = target_mix

        os_f = self.oversample
        added_sq = 0.0
        dry_sq = 0.0
        added_peak = 0.0
        for ch in range(n_ch):
            x = out[:, ch]
            band, self._zi_hpf[ch] = lfilter(self._b_hpf, self._a_hpf, x, zi=self._zi_hpf[ch])

            if os_f > 1 and self._fir_up is not None and self._fir_dn is not None:
                # 干声延迟对齐，与升/降采样 FIR 的群延迟严格匹配
                d = self._dry_delay
                if d > 0:
                    prev_dry = self._dry_buf[ch]
                    if n_frames >= d:
                        x_aligned = np.concatenate([prev_dry, x[:-d]])
                        self._dry_buf[ch] = x[-d:].copy()
                    else:
                        x_aligned = prev_dry[:n_frames].copy()
                        self._dry_buf[ch] = np.concatenate([prev_dry[n_frames:], x])
                else:
                    x_aligned = x

                # 零填充升采样 → 抗镜像低通 → 非线性饱和 → 抗混叠低通 → 抽取
                up_in = np.zeros(n_frames * os_f, dtype=np.float64)
                up_in[::os_f] = band
                up_band, self._zi_up[ch] = lfilter(self._fir_up, [1.0], up_in, zi=self._zi_up[ch])
                harm_up = self._saturate(up_band)
                dn_out, self._zi_dn[ch] = lfilter(self._fir_dn, [1.0], harm_up, zi=self._zi_dn[ch])
                harm = dn_out[::os_f]
            else:
                x_aligned = x
                harm = self._saturate(band)

            harm, self._zi_lpf[ch] = lfilter(self._b_lpf, self._a_lpf, harm, zi=self._zi_lpf[ch])
            added = harm * mix_curve
            out[:, ch] = x_aligned + added
            # 失真统计口径：实际混入的非线性新增能量 / 延迟对齐干声能量。
            # 这不是严格 THD+N（不分离原频段基频），但足以判断激励器是否在持续制造粗糙感。
            added_sq += float(np.sum(added * added))
            dry_sq += float(np.sum(x_aligned * x_aligned))
            if added.size:
                added_peak = max(added_peak, float(np.max(np.abs(added))))

        if dry_sq > 1e-12:
            ratio_db = 10.0 * np.log10(max(added_sq / dry_sq, 1e-12))
            self.last_nonlinear_db = float(ratio_db)
            self.peak_nonlinear_db = max(self.peak_nonlinear_db, float(ratio_db))
            self._nonlinear_sum_db += float(ratio_db)
            self._nonlinear_blocks += 1
            self.nonlinear_peak_lin = max(self.nonlinear_peak_lin, added_peak)

        res = out[:, 0] if single else out
        return res.astype(in_dtype, copy=False)

    @property
    def avg_nonlinear_db(self) -> float:
        return self._nonlinear_sum_db / self._nonlinear_blocks if self._nonlinear_blocks else float("-inf")

    def reset(self):
        """清空滤波器、延迟线与失真统计状态（seek 时调用）"""
        self._init_states()
        self._cur_mix = float(min(max(self.mix, 0.0), 0.5))
        self.last_nonlinear_db = float("-inf")
        self.peak_nonlinear_db = float("-inf")
        self.nonlinear_peak_lin = 0.0
        self._nonlinear_sum_db = 0.0
        self._nonlinear_blocks = 0

