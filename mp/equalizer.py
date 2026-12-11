"""均衡器：Matched Biquad / RBJ biquad 级联（SOS 结构 + float64 内部运算）。

支持：
- Peaking 采用 Vicanek Matched Biquad，消除传统双线性变换在高频（10k~20kHz）的频率挤压；
- LowShelf / HighShelf 完整支持用户 Q 值；
- 完整滤波器类型：peaking / lowshelf / highshelf / highpass / lowpass / notch / bandpass / allpass；
- 声道作用域（scope）：lr（双声道）/ left / right / mid / side；
- 热切换双缓冲 Crossfade，修改 EQ 参数或重载 AutoEq 时无缝淡入淡出无爆音；
- 内部全程 float64 运算，支持 float64 链直通或 float32 兼容返回。
"""
from __future__ import annotations
import numpy as np
from scipy.signal import sosfilt

from .config import BAND_CENTER_HZ, BAND_CENTER_HZ_30

SUPPORTED_BAND_TYPES = (
    "peaking", "lowshelf", "highshelf",
    "highpass", "lowpass", "notch", "bandpass", "allpass",
)
SUPPORTED_SCOPES = ("lr", "left", "right", "mid", "side")


def _rbj_sos(b0, b1, b2, a0, a1, a2):
    """系数 → 单二阶节 SOS 行 [b0,b1,b2,1,a1',a2']（a0 归一化）"""
    return np.array([b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0],
                    dtype=np.float64)


def _peaking_sos(freq, gain_db, q, fs):
    """Vicanek Matched Peaking Biquad（高频无双线性挤压，保持模拟原型形状）。"""
    q = max(float(q), 0.05)
    g = 10.0 ** (gain_db / 20.0)
    if abs(g - 1.0) < 1e-9:
        return np.array([1.0, 0.0, 0.0, 1.0, 0.0, 0.0], dtype=np.float64)

    w0 = 2.0 * np.pi * freq / fs
    if w0 <= 1e-6 or w0 >= np.pi - 1e-4:
        return np.array([1.0, 0.0, 0.0, 1.0, 0.0, 0.0], dtype=np.float64)

    # 极点映射（Impulse Invariant 极点位置）
    sqrt_g = np.sqrt(g)
    inv_2q_g = 1.0 / (2.0 * q * sqrt_g)
    a2 = np.exp(-w0 / (q * sqrt_g))
    if inv_2q_g <= 1.0:
        a1 = -2.0 * np.exp(-w0 * inv_2q_g) * np.cos(w0 * np.sqrt(max(0.0, 1.0 - inv_2q_g * inv_2q_g)))
    else:
        a1 = -2.0 * np.exp(-w0 * inv_2q_g) * np.cosh(w0 * np.sqrt(inv_2q_g * inv_2q_g - 1.0))

    # 频率点基函数 phi0, phi1, phi2
    half_sin = np.sin(w0 * 0.5)
    phi1 = half_sin * half_sin
    phi0 = 1.0 - phi1
    phi2 = 4.0 * phi0 * phi1

    # 分母在 DC / Nyquist / w0 处的功率系数
    A0 = (1.0 + a1 + a2) ** 2
    A1 = (1.0 - a1 + a2) ** 2
    A2 = -4.0 * a2

    # 分子在 DC 处单位增益 B0 = A0；在 w0 处匹配目标增益 G^2
    R1 = (A0 * phi0 + A1 * phi1 + A2 * phi2) * (g * g)
    B0 = A0
    # 模拟原型在 Nyquist (w = pi) 处的精确幅值平方，避免被强制压回 1.0
    r_nyq = np.pi / w0
    num_nyq = (1.0 - r_nyq * r_nyq) ** 2 + (g * r_nyq / (q * sqrt_g)) ** 2
    den_nyq = (1.0 - r_nyq * r_nyq) ** 2 + (r_nyq / (q * sqrt_g)) ** 2
    g_nyq_sq = num_nyq / den_nyq if den_nyq > 1e-18 else 1.0
    B1 = A1 * g_nyq_sq
    B2 = (R1 - B0 * phi0 - B1 * phi1) / max(phi2, 1e-18)

    # 从 B0, B1, B2 反解最小相位分子系数 b0, b1, b2（Vicanek 2016 Eq. 20-23）
    sqrt_b0 = np.sqrt(max(B0, 0.0))
    sqrt_b1 = np.sqrt(max(B1, 0.0))
    W = 0.5 * (sqrt_b0 + sqrt_b1)
    disc = W * W + B2 * 0.25
    if disc < 0.0:
        alpha = np.sin(w0) / (2.0 * q)
        cw = np.cos(w0)
        return _rbj_sos(1.0 + alpha * sqrt_g, -2.0 * cw, 1.0 - alpha * sqrt_g,
                        1.0 + alpha / sqrt_g, -2.0 * cw, 1.0 - alpha / sqrt_g)
    b0 = 0.5 * (W + np.sqrt(disc))
    b1 = 0.5 * (sqrt_b0 - sqrt_b1)
    b2 = -B2 / (4.0 * b0) if abs(b0) > 1e-18 else 0.0
    # 校验：确保 DC 增益 (b0+b1+b2)/(1+a1+a2) 精确等于 1.0（消除符号分支偏差）
    dc_num = b0 + b1 + b2
    dc_den = 1.0 + a1 + a2
    if abs(dc_num) < 1e-12 or abs(dc_num / dc_den - 1.0) > 1e-4:
        # 使用标准 Vicanek 闭式解：B0=(b0+b1+b2)^2, B1=(b0-b1+b2)^2, B2=-4*b0*b2
        # 令 s = b0 + b2 = W, p = b0 * b2 = -B2/4
        disc2 = W * W + B2
        if disc2 >= 0.0:
            b0 = 0.5 * (W + np.sqrt(disc2))
            b2 = 0.5 * (W - np.sqrt(disc2))
            b1 = 0.5 * (sqrt_b0 - sqrt_b1)
        else:
            alpha = np.sin(w0) / (2.0 * q)
            cw = np.cos(w0)
            return _rbj_sos(1.0 + alpha * sqrt_g, -2.0 * cw, 1.0 - alpha * sqrt_g,
                            1.0 + alpha / sqrt_g, -2.0 * cw, 1.0 - alpha / sqrt_g)
    return np.array([b0, b1, b2, 1.0, a1, a2], dtype=np.float64)


def _shelf_alpha(A, w0, q):
    """RBJ shelf 公共量：完整使用用户 Q 值（Q=1/sqrt(2)≈0.7071 时等价 S=1）。"""
    q = max(float(q), 0.1)
    alpha = np.sin(w0) / (2.0 * q)
    return alpha, 2.0 * np.sqrt(A) * alpha


def _low_shelf_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - low shelf（支持自定义 Q）"""
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha, sa = _shelf_alpha(A, w0, q)
    b0 = A * ((A + 1) - (A - 1) * cw + sa)
    b1 = 2 * A * ((A - 1) - (A + 1) * cw)
    b2 = A * ((A + 1) - (A - 1) * cw - sa)
    a0 = (A + 1) + (A - 1) * cw + sa
    a1 = -2 * ((A - 1) + (A + 1) * cw)
    a2 = (A + 1) + (A - 1) * cw - sa
    return _rbj_sos(b0, b1, b2, a0, a1, a2)


def _high_shelf_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - high shelf（支持自定义 Q）"""
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha, sa = _shelf_alpha(A, w0, q)
    b0 = A * ((A + 1) + (A - 1) * cw + sa)
    b1 = -2 * A * ((A - 1) + (A + 1) * cw)
    b2 = A * ((A + 1) + (A - 1) * cw - sa)
    a0 = (A + 1) - (A - 1) * cw + sa
    a1 = 2 * ((A - 1) - (A + 1) * cw)
    a2 = (A + 1) - (A - 1) * cw - sa
    return _rbj_sos(b0, b1, b2, a0, a1, a2)


def _lowpass_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - 2nd order lowpass（增益固定 0dB）"""
    q = max(float(q), 0.1)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2 * q)
    b0 = (1 - cw) / 2
    b1 = 1 - cw
    b2 = (1 - cw) / 2
    a0 = 1 + alpha
    a1 = -2 * cw
    a2 = 1 - alpha
    return _rbj_sos(b0, b1, b2, a0, a1, a2)


def _highpass_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - 2nd order highpass（增益固定 0dB）"""
    q = max(float(q), 0.1)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2 * q)
    b0 = (1 + cw) / 2
    b1 = -(1 + cw)
    b2 = (1 + cw) / 2
    a0 = 1 + alpha
    a1 = -2 * cw
    a2 = 1 - alpha
    return _rbj_sos(b0, b1, b2, a0, a1, a2)


def _notch_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - notch（陷波滤波器）"""
    q = max(float(q), 0.1)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2 * q)
    return _rbj_sos(1.0, -2.0 * cw, 1.0, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)


def _bandpass_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - bandpass（0dB 峰值增益带通）"""
    q = max(float(q), 0.1)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2 * q)
    return _rbj_sos(alpha, 0.0, -alpha, 1.0 + alpha, -2.0 * cw, 1.0 - alpha)


def _allpass_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - 2nd order allpass（相位调节全通）"""
    q = max(float(q), 0.1)
    w0 = 2 * np.pi * freq / fs
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2 * q)
    return _rbj_sos(1.0 - alpha, -2.0 * cw, 1.0 + alpha,
                    1.0 + alpha, -2.0 * cw, 1.0 - alpha)


_BAND_BUILDERS = {
    "peaking": _peaking_sos,
    "lowshelf": _low_shelf_sos,
    "highshelf": _high_shelf_sos,
    "highpass": _highpass_sos,
    "lowpass": _lowpass_sos,
    "notch": _notch_sos,
    "bandpass": _bandpass_sos,
    "allpass": _allpass_sos,
}


class _EqBank:
    """内部滤波组快照：保存各声道作用域的 SOS 与滤波器状态，用于无爆音 Crossfade 切换。"""

    def __init__(self, channels: int, preamp_linear: float,
                 sos_lr, sos_left, sos_right, sos_mid, sos_side):
        self.channels = channels
        self.preamp_linear = preamp_linear
        self.sos_lr = sos_lr
        self.sos_left = sos_left
        self.sos_right = sos_right
        self.sos_mid = sos_mid
        self.sos_side = sos_side
        self.reset()

    def reset(self):
        self.zi_lr = [self._zero_zi(self.sos_lr) for _ in range(self.channels)]
        self.zi_left = self._zero_zi(self.sos_left)
        self.zi_right = self._zero_zi(self.sos_right)
        self.zi_mid = self._zero_zi(self.sos_mid)
        self.zi_side = self._zero_zi(self.sos_side)

    @staticmethod
    def _zero_zi(sos):
        n = 0 if sos is None else sos.shape[0]
        return np.zeros((n, 2), dtype=np.float64)

    def has_filters(self) -> bool:
        return any(s is not None for s in (
            self.sos_lr, self.sos_left, self.sos_right, self.sos_mid, self.sos_side
        ))

    def process(self, block_f64: np.ndarray) -> np.ndarray:
        """处理 2D float64 数组 (n_frames, n_channels)，返回新数组。"""
        out = block_f64.copy()
        if self.preamp_linear != 1.0:
            out *= self.preamp_linear

        n_ch = out.shape[1]
        if self.sos_lr is not None:
            for ch in range(min(n_ch, self.channels)):
                out[:, ch], self.zi_lr[ch] = sosfilt(self.sos_lr, out[:, ch], zi=self.zi_lr[ch])

        if n_ch >= 2:
            if self.sos_left is not None:
                out[:, 0], self.zi_left = sosfilt(self.sos_left, out[:, 0], zi=self.zi_left)
            if self.sos_right is not None:
                out[:, 1], self.zi_right = sosfilt(self.sos_right, out[:, 1], zi=self.zi_right)
            if self.sos_mid is not None or self.sos_side is not None:
                mid = (out[:, 0] + out[:, 1]) * 0.5
                side = (out[:, 0] - out[:, 1]) * 0.5
                if self.sos_mid is not None:
                    mid, self.zi_mid = sosfilt(self.sos_mid, mid, zi=self.zi_mid)
                if self.sos_side is not None:
                    side, self.zi_side = sosfilt(self.sos_side, side, zi=self.zi_side)
                out[:, 0] = mid + side
                out[:, 1] = mid - side
        elif n_ch == 1:
            if self.sos_left is not None:
                out[:, 0], self.zi_left = sosfilt(self.sos_left, out[:, 0], zi=self.zi_left)
            if self.sos_mid is not None:
                out[:, 0], self.zi_mid = sosfilt(self.sos_mid, out[:, 0], zi=self.zi_mid)
        return out


class Equalizer:
    """多段级联 EQ，支持逐块流式处理、M/S 与左右独立声道、以及双缓冲 Crossfade 无爆音热切换。"""

    def __init__(self, fs: int, bands_db=None, q_values=None, channels: int = 2,
                 center_hz=None, band_types=None, preamp_db: float = 0.0,
                 band_scopes=None, crossfade_ms: float = 20.0):
        self.fs = int(fs)
        self.channels = int(channels)
        self.enabled = True
        self.bands_db = list(bands_db) if bands_db else [0.0] * 10
        self.q_values = list(q_values) if q_values else [1.0] * len(self.bands_db)
        if center_hz is not None:
            self.center_hz = list(center_hz)
        elif len(self.bands_db) == len(BAND_CENTER_HZ_30):
            self.center_hz = list(BAND_CENTER_HZ_30)
        else:
            self.center_hz = list(BAND_CENTER_HZ)
        if band_types is not None:
            self.band_types = [t if t in SUPPORTED_BAND_TYPES else "peaking"
                               for t in band_types]
        else:
            self.band_types = ["peaking"] * len(self.center_hz)
        if band_scopes is not None:
            self.band_scopes = [s if s in SUPPORTED_SCOPES else "lr"
                                for s in band_scopes]
        else:
            self.band_scopes = ["lr"] * len(self.center_hz)

        n = len(self.bands_db)
        self.center_hz = (self.center_hz + [1000.0] * n)[:n]
        self.band_types = (self.band_types + ["peaking"] * n)[:n]
        self.band_scopes = (self.band_scopes + ["lr"] * n)[:n]
        if len(self.q_values) < n:
            self.q_values = self.q_values + [1.0] * (n - len(self.q_values))

        self._preamp_db = float(np.clip(preamp_db, -24.0, 24.0))
        self._preamp_linear = 10.0 ** (self._preamp_db / 20.0)
        self._xfade_total = max(0, int(round(self.fs * crossfade_ms / 1000.0)))
        self._xfade_pos = 0
        self._prev_bank: _EqBank | None = None
        self._bank: _EqBank | None = None
        self._sos = None
        self._build_filters(crossfade=False)

    @property
    def preamp_db(self) -> float:
        return self._preamp_db

    @preamp_db.setter
    def preamp_db(self, value: float):
        self._preamp_db = float(np.clip(value, -24.0, 24.0))
        self._preamp_linear = 10.0 ** (self._preamp_db / 20.0)
        if self._bank is not None:
            self._bank.preamp_linear = self._preamp_linear

    def set_preamp(self, preamp_db: float):
        self.preamp_db = preamp_db

    def _build_filters(self, crossfade: bool = True):
        nyq = self.fs / 2.0
        buckets = {k: [] for k in SUPPORTED_SCOPES}
        for freq, gain, q, btype, scope in zip(
            self.center_hz, self.bands_db, self.q_values,
            self.band_types, self.band_scopes
        ):
            if freq <= 0 or freq >= nyq:
                continue
            if btype in ("peaking", "lowshelf", "highshelf") and abs(gain) < 1e-9:
                continue
            builder = _BAND_BUILDERS.get(btype)
            if builder is None:
                continue
            sc = scope if scope in SUPPORTED_SCOPES else "lr"
            buckets[sc].append(builder(float(freq), float(gain), float(q), self.fs))

        def _stack(rows):
            return np.vstack(rows) if rows else None

        new_bank = _EqBank(
            channels=self.channels,
            preamp_linear=self._preamp_linear,
            sos_lr=_stack(buckets["lr"]),
            sos_left=_stack(buckets["left"]),
            sos_right=_stack(buckets["right"]),
            sos_mid=_stack(buckets["mid"]),
            sos_side=_stack(buckets["side"]),
        )
        if crossfade and self._bank is not None and self._xfade_total > 0:
            self._prev_bank = self._bank
            self._xfade_pos = 0
        else:
            self._prev_bank = None
            self._xfade_pos = 0
        self._bank = new_bank
        self._sos = new_bank.sos_lr

    def set_bands(self, bands_db, q_values=None):
        """更新频段增益；长度与当前频点表不一致时回退默认频段表（peaking）"""
        self.bands_db = list(bands_db)
        if q_values is not None:
            self.q_values = list(q_values)
        if len(self.bands_db) != len(self.center_hz) or len(self.bands_db) != len(self.band_types):
            if len(self.bands_db) == len(BAND_CENTER_HZ_30):
                self.center_hz = list(BAND_CENTER_HZ_30)
            else:
                self.center_hz = list(BAND_CENTER_HZ)
            self.band_types = ["peaking"] * len(self.bands_db)
            self.band_scopes = ["lr"] * len(self.bands_db)
            if len(self.q_values) < len(self.bands_db):
                self.q_values = self.q_values + [1.0] * (len(self.bands_db) - len(self.q_values))
        self._build_filters(crossfade=True)

    def set_spec(self, center_hz, band_types, bands_db, q_values=None,
                 preamp_db: float | None = None, band_scopes=None):
        """完整重建频点/类型/增益/声道作用域（AutoEq 热重载入口，无爆音 Crossfade）"""
        self.center_hz = list(center_hz)
        self.band_types = [t if t in SUPPORTED_BAND_TYPES else "peaking"
                           for t in band_types]
        self.bands_db = list(bands_db)
        if q_values is not None:
            self.q_values = list(q_values)
        if band_scopes is not None:
            self.band_scopes = [s if s in SUPPORTED_SCOPES else "lr"
                                for s in band_scopes]
        else:
            self.band_scopes = ["lr"] * len(self.bands_db)
        if preamp_db is not None:
            self.preamp_db = preamp_db
        n = len(self.bands_db)
        self.center_hz = (self.center_hz + [1000.0] * n)[:n]
        self.band_types = (self.band_types + ["peaking"] * n)[:n]
        self.band_scopes = (self.band_scopes + ["lr"] * n)[:n]
        if len(self.q_values) < n:
            self.q_values = self.q_values + [1.0] * (n - len(self.q_values))
        self._build_filters(crossfade=True)

    def set_band(self, index: int, gain_db: float, q: float | None = None):
        if not (0 <= index < len(self.bands_db)):
            return
        self.bands_db[index] = gain_db
        if q is not None and 0 <= index < len(self.q_values):
            self.q_values[index] = q
        self._build_filters(crossfade=True)

    def process(self, block: np.ndarray) -> np.ndarray:
        """block: shape (n_frames, n_channels) 或 (n_frames,) float32/float64"""
        if not self.enabled or self._bank is None:
            return block
        if not self._bank.has_filters() and self._prev_bank is None:
            if self._preamp_linear == 1.0:
                return block
            out = block.astype(np.float64) * self._preamp_linear
            return out.astype(block.dtype)

        in_dtype = block.dtype
        single = block.ndim == 1
        inp = block.astype(np.float64, copy=False)
        if single:
            inp = inp.reshape(-1, 1)
        n_frames = inp.shape[0]
        if n_frames == 0:
            return block

        out_new = self._bank.process(inp)

        if self._prev_bank is not None and self._xfade_total > 0:
            out_old = self._prev_bank.process(inp)
            rem = self._xfade_total - self._xfade_pos
            n_mix = min(n_frames, rem)
            if n_mix > 0:
                t = (np.arange(self._xfade_pos, self._xfade_pos + n_mix, dtype=np.float64) + 1.0) / self._xfade_total
                t = t.reshape(-1, 1)
                out_new[:n_mix] = out_old[:n_mix] * (1.0 - t) + out_new[:n_mix] * t
                self._xfade_pos += n_mix
            if self._xfade_pos >= self._xfade_total:
                self._prev_bank = None
                self._xfade_pos = 0

        result = out_new[:, 0] if single else out_new
        return result.astype(in_dtype, copy=False)

    def reset(self):
        """清空所有声道/所有段的滤波器状态（seek/换曲时调用）"""
        if self._bank is not None:
            self._bank.reset()
        self._prev_bank = None
        self._xfade_pos = 0
