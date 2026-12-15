"""3 段 Linkwitz-Riley 4 阶（LR4）多段动态处理器（Multiband Dynamics）。

对标商业播放器“臻品母带 / 清亮人声 / 弹性低音”的核心听感算法：
1. 相位对齐 LR4 三段分频（默认 180Hz / 3500Hz）：
   - 先按 low_hz 分为 Low 与 MidHigh；
   - MidHigh 按 high_hz 分为 Mid 与 High；
   - Low 支路补一个 high_hz 二阶全通（All-pass），三路直接相加精确平坦无相位抵消。
2. 分段独立动态压缩与音色塑形：
   - 低频段：慢 Attack（25ms）放过鼓点敲击头、收紧低频拖尾 + 低频弹性补偿；
   - 中频段：中等 Attack（12ms）稳定人声动态 + 可选 Mid 人声清晰度托举；
   - 高频段：快 Attack（4ms）动态压制刺耳齿音尖峰 + 高频空气感补偿，实现“清亮不刺耳”。
3. 内置预设：master_hd（臻品母带）、clear_vocal（清亮人声）、deep_bass（澎湃弹性低音）、custom。
"""
from __future__ import annotations
import math
import numpy as np

try:
    from scipy.signal import butter, sosfilt
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


MULTIBAND_PRESETS = {
    "master_hd": {
        "low_thresh_db": -18.0, "low_ratio": 2.4, "low_gain_db": 2.2,
        "mid_thresh_db": -16.0, "mid_ratio": 1.8, "mid_gain_db": 0.6, "vocal_boost_db": 1.4,
        "high_thresh_db": -15.0, "high_ratio": 2.8, "high_gain_db": 2.0,
    },
    "clear_vocal": {
        "low_thresh_db": -16.0, "low_ratio": 2.0, "low_gain_db": 0.8,
        "mid_thresh_db": -18.0, "mid_ratio": 2.2, "mid_gain_db": 1.2, "vocal_boost_db": 2.4,
        "high_thresh_db": -14.0, "high_ratio": 3.0, "high_gain_db": 2.5,
    },
    "deep_bass": {
        "low_thresh_db": -20.0, "low_ratio": 3.0, "low_gain_db": 3.8,
        "mid_thresh_db": -15.0, "mid_ratio": 1.6, "mid_gain_db": 0.0, "vocal_boost_db": 0.8,
        "high_thresh_db": -15.0, "high_ratio": 2.5, "high_gain_db": 1.5,
    },
    # 透明保真：只在真正过载处轻触动态，不追求二次母带密度；用于 Crystal Hi-Fi 场景
    "transparent_hd": {
        "low_thresh_db": -14.0, "low_ratio": 1.4, "low_gain_db": 0.3,
        "mid_thresh_db": -12.0, "mid_ratio": 1.2, "mid_gain_db": 0.0, "vocal_boost_db": 0.5,
        "high_thresh_db": -12.0, "high_ratio": 1.3, "high_gain_db": 0.3,
    },
}


def _lr4_sos(freq_hz: float, fs: int, btype: str) -> np.ndarray:
    """Linkwitz-Riley 4 阶滤波器 = 两个级联的 Butterworth 2 阶（Q=0.7071）。"""
    nyq = fs / 2.0
    wn = min(max(freq_hz / nyq, 1e-4), 0.99)
    sos2 = butter(2, wn, btype=btype, output="sos")
    return np.vstack([sos2, sos2]).astype(np.float64)


def _allpass2_sos(freq_hz: float, fs: int, q: float = 0.7071067811865476) -> np.ndarray:
    """二阶全通滤波器（用于对齐 Low 支路与 Mid+High 支路的相位）。"""
    w0 = 2.0 * math.pi * freq_hz / fs
    cw = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    return np.array(
        [[(1.0 - alpha) / a0, (-2.0 * cw) / a0, (1.0 + alpha) / a0,
          1.0, (-2.0 * cw) / a0, (1.0 - alpha) / a0]],
        dtype=np.float64,
    )


class _BandCompressor:
    """单频段立体声联动动态压缩器（带软拐点与 Attack/Release 包络）。"""

    def __init__(self, fs: int, thresh_db: float, ratio: float,
                 attack_ms: float, release_ms: float,
                 makeup_db: float = 0.0, knee_db: float = 6.0):
        self.fs = int(fs)
        self.thresh_db = float(thresh_db)
        self.ratio = float(max(ratio, 1.0))
        self.makeup_lin = 10.0 ** (float(makeup_db) / 20.0)
        self.knee_db = float(max(knee_db, 0.0))
        self.att_coeff = math.exp(-1.0 / max(1.0, self.fs * attack_ms / 1000.0))
        self.rel_coeff = math.exp(-1.0 / max(1.0, self.fs * release_ms / 1000.0))
        self.env = 0.0
        # 增益衰减统计：peak_gr_db 为运行以来最大瞬时衰减，avg_gr_db 为按帧平均衰减
        self.peak_gr_db = 0.0
        self._gr_sum_db = 0.0
        self._gr_frames = 0

    def reset(self):
        self.env = 0.0
        self.peak_gr_db = 0.0
        self._gr_sum_db = 0.0
        self._gr_frames = 0

    @property
    def avg_gr_db(self) -> float:
        return self._gr_sum_db / self._gr_frames if self._gr_frames else 0.0

    def process(self, band: np.ndarray) -> np.ndarray:
        """处理单个频段 (n_frames, n_channels) float64。"""
        n = band.shape[0]
        if n == 0:
            return band

        # 立体声联动峰值检波，保证声像不左右漂移
        peak = np.max(np.abs(band), axis=1) if band.ndim > 1 else np.abs(band)

        # 一阶非对称 Attack/Release 包络跟踪
        env = self.env
        att = self.att_coeff
        rel = self.rel_coeff
        env_arr = np.empty(n, dtype=np.float64)
        for i in range(n):
            p = float(peak[i])
            if p > env:
                env = att * env + (1.0 - att) * p
            else:
                env = rel * env + (1.0 - rel) * p
            env_arr[i] = env
        self.env = env

        # 软拐点压缩增益曲线（向量化）
        level_db = 20.0 * np.log10(np.maximum(env_arr, 1e-9))
        over = level_db - self.thresh_db
        half_k = self.knee_db * 0.5
        inv_r = 1.0 - 1.0 / self.ratio

        if self.knee_db > 1e-6:
            gr_db = np.where(
                over <= -half_k,
                0.0,
                np.where(
                    over >= half_k,
                    -over * inv_r,
                    -inv_r * ((over + half_k) ** 2) / (2.0 * self.knee_db),
                ),
            )
        else:
            gr_db = np.where(over > 0.0, -over * inv_r, 0.0)

        # 压缩增益衰减只统计负向压限，不把 makeup 增益误判为失真/衰减
        gr_pos_db = np.maximum(-gr_db, 0.0)
        if gr_pos_db.size:
            self.peak_gr_db = max(self.peak_gr_db, float(np.max(gr_pos_db)))
            self._gr_sum_db += float(np.sum(gr_pos_db))
            self._gr_frames += int(gr_pos_db.size)

        gain = (10.0 ** (gr_db / 20.0)) * self.makeup_lin
        if band.ndim > 1:
            return band * gain[:, None]
        return band * gain


class MultibandDynamics:
    """3 段 LR4 多段动态处理器（低音紧致弹性 + 人声清亮靠前 + 高频通透去齿音）。"""

    def __init__(self, fs: int, channels: int = 2,
                 preset: str = "master_hd",
                 low_hz: float = 180.0,
                 high_hz: float = 3500.0,
                 low_thresh_db: float | None = None,
                 low_ratio: float | None = None,
                 low_gain_db: float | None = None,
                 mid_thresh_db: float | None = None,
                 mid_ratio: float | None = None,
                 mid_gain_db: float | None = None,
                 vocal_boost_db: float | None = None,
                 high_thresh_db: float | None = None,
                 high_ratio: float | None = None,
                 high_gain_db: float | None = None,
                 mix: float = 1.0):
        if not _HAS_SCIPY:
            raise RuntimeError("多段动态处理器需要 scipy")

        self.fs = int(fs)
        self.channels = int(channels)
        self.enabled = True
        self.preset = preset if preset in MULTIBAND_PRESETS else "custom"
        self.mix = float(min(max(mix, 0.0), 1.0))
        self._cur_mix = self.mix

        nyq = self.fs / 2.0
        self.low_hz = float(min(max(low_hz, 60.0), min(500.0, nyq * 0.2)))
        self.high_hz = float(min(max(high_hz, max(self.low_hz * 2.0, 1200.0)), min(8000.0, nyq * 0.6)))

        base = MULTIBAND_PRESETS.get(self.preset, MULTIBAND_PRESETS["master_hd"])
        l_th = base["low_thresh_db"] if low_thresh_db is None else float(low_thresh_db)
        l_ra = base["low_ratio"] if low_ratio is None else float(low_ratio)
        l_gn = base["low_gain_db"] if low_gain_db is None else float(low_gain_db)

        m_th = base["mid_thresh_db"] if mid_thresh_db is None else float(mid_thresh_db)
        m_ra = base["mid_ratio"] if mid_ratio is None else float(mid_ratio)
        m_gn = base["mid_gain_db"] if mid_gain_db is None else float(mid_gain_db)
        v_db = base["vocal_boost_db"] if vocal_boost_db is None else float(vocal_boost_db)

        h_th = base["high_thresh_db"] if high_thresh_db is None else float(high_thresh_db)
        h_ra = base["high_ratio"] if high_ratio is None else float(high_ratio)
        h_gn = base["high_gain_db"] if high_gain_db is None else float(high_gain_db)

        self.vocal_boost_lin = 10.0 ** (float(min(max(v_db, -6.0), 6.0)) / 20.0)

        # LR4 分频与全通相位对齐滤波器
        self._sos_lp1 = _lr4_sos(self.low_hz, self.fs, "low")
        self._sos_hp1 = _lr4_sos(self.low_hz, self.fs, "high")
        self._sos_lp2 = _lr4_sos(self.high_hz, self.fs, "low")
        self._sos_hp2 = _lr4_sos(self.high_hz, self.fs, "high")
        self._sos_ap2 = _allpass2_sos(self.high_hz, self.fs)

        # 三段独立动态压缩器（按频段特性定制 Attack / Release）
        self._comp_low = _BandCompressor(self.fs, l_th, l_ra, attack_ms=25.0, release_ms=120.0, makeup_db=l_gn)
        self._comp_mid = _BandCompressor(self.fs, m_th, m_ra, attack_ms=12.0, release_ms=90.0, makeup_db=m_gn)
        self._comp_high = _BandCompressor(self.fs, h_th, h_ra, attack_ms=4.0, release_ms=60.0, makeup_db=h_gn)

        self.reset()

    def reset(self):
        """清空所有分频滤波器与包络状态（seek / 换曲时调用）。"""
        self._zi_lp1 = [np.zeros((self._sos_lp1.shape[0], 2), dtype=np.float64) for _ in range(self.channels)]
        self._zi_hp1 = [np.zeros((self._sos_hp1.shape[0], 2), dtype=np.float64) for _ in range(self.channels)]
        self._zi_lp2 = [np.zeros((self._sos_lp2.shape[0], 2), dtype=np.float64) for _ in range(self.channels)]
        self._zi_hp2 = [np.zeros((self._sos_hp2.shape[0], 2), dtype=np.float64) for _ in range(self.channels)]
        self._zi_ap2 = [np.zeros((self._sos_ap2.shape[0], 2), dtype=np.float64) for _ in range(self.channels)]
        self._comp_low.reset()
        self._comp_mid.reset()
        self._comp_high.reset()
        self._cur_mix = float(min(max(self.mix, 0.0), 1.0))

    def process(self, data: np.ndarray) -> np.ndarray:
        """处理音频块 (n_frames, n_channels) 或 (n_frames,)，返回同形状同类型数组。"""
        if not self.enabled or not _HAS_SCIPY:
            return data
        target_mix = float(min(max(self.mix, 0.0), 1.0))
        if target_mix <= 0.0 and self._cur_mix <= 0.0:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        inp = data.astype(np.float64, copy=False)
        if single:
            inp = inp.reshape(-1, 1)
        n, n_ch = inp.shape
        if n == 0:
            return data
        use_ch = min(n_ch, self.channels)

        low = np.empty((n, use_ch), dtype=np.float64)
        mid = np.empty((n, use_ch), dtype=np.float64)
        high = np.empty((n, use_ch), dtype=np.float64)

        for ch in range(use_ch):
            x = inp[:, ch]
            lo, self._zi_lp1[ch] = sosfilt(self._sos_lp1, x, zi=self._zi_lp1[ch])
            lo, self._zi_ap2[ch] = sosfilt(self._sos_ap2, lo, zi=self._zi_ap2[ch])
            mh, self._zi_hp1[ch] = sosfilt(self._sos_hp1, x, zi=self._zi_hp1[ch])
            md, self._zi_lp2[ch] = sosfilt(self._sos_lp2, mh, zi=self._zi_lp2[ch])
            hi, self._zi_hp2[ch] = sosfilt(self._sos_hp2, mh, zi=self._zi_hp2[ch])
            low[:, ch] = lo
            mid[:, ch] = md
            high[:, ch] = hi

        # 干湿相位一致基准：参与混合的“干声”必须经过同一个分频/合成网络。
        # 直接把原始 inp 与 wet 混合会在 180Hz/3500Hz 分频点附近产生相位抵消，
        # 尤其自动调音将 mix 降到 0.5~0.9 时会吞掉 2~5kHz 人声清晰度。
        low_dry = low.copy()
        mid_dry = mid.copy()
        high_dry = high.copy()

        # 中频段居中人声清晰度托举（仅对 Mid 通道提升，不把两侧伴奏挤糊）。
        # 这是有意的音色成分，只属于湿声路径；dry copy 保持线性平坦重建基准。
        if use_ch == 2 and abs(self.vocal_boost_lin - 1.0) > 1e-6:
            m_sig = (mid[:, 0] + mid[:, 1]) * 0.5 * self.vocal_boost_lin
            s_sig = (mid[:, 0] - mid[:, 1]) * 0.5
            mid[:, 0] = m_sig + s_sig
            mid[:, 1] = m_sig - s_sig

        low = self._comp_low.process(low)
        mid = self._comp_mid.process(mid)
        high = self._comp_high.process(high)

        wet = low + mid + high
        dry_reconstructed = low_dry + mid_dry + high_dry

        if abs(target_mix - self._cur_mix) > 1e-6:
            m_curve = np.linspace(self._cur_mix, target_mix, n, dtype=np.float64).reshape(-1, 1)
        else:
            m_curve = target_mix
        self._cur_mix = target_mix

        out = inp.copy()
        # 等功率意义不重要，关键是两条路径共享分频相位：mix<1 时不再梳状抵消
        out[:, :use_ch] = dry_reconstructed * (1.0 - m_curve) + wet * m_curve
        res = out[:, 0] if single else out
        return res.astype(in_dtype, copy=False)

    def meter(self) -> dict:
        """三段压缩增益衰减统计（dB），供链路诊断行与测试观测。"""
        comps = {"low": self._comp_low, "mid": self._comp_mid, "high": self._comp_high}
        return {
            name: {
                "peak_gr_db": round(float(c.peak_gr_db), 2),
                "avg_gr_db": round(float(c.avg_gr_db), 3),
            }
            for name, c in comps.items()
        }
