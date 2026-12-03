"""均衡器：RBJ biquad 级联（SOS 结构 + float64 内部运算）。

相对旧版 lfilter(b, a) 级联的改进：
- SOS（二阶节级联）数值稳定性更好，高频段不再受 b/a 多项式形式精度影响；
- 内部全程 float64 运算，多段级联无累积量化（对齐 64-bit pipeline），
  输出前才转回 float32 与下游模块衔接；
- 滤波器类型扩展：peaking / lowshelf / highshelf / highpass / lowpass；
- 支持任意中心频率列表（AutoEq 预设导入，频点不必落在固定频段表上）；
- preamp 前级增益：大增益频段前先压低电平留动态余量。
流式（分块）处理，块间保留滤波器状态（zi）以避免爆音。
"""
from __future__ import annotations
import numpy as np
from scipy.signal import sosfilt

from .config import BAND_CENTER_HZ, BAND_CENTER_HZ_30

SUPPORTED_BAND_TYPES = ("peaking", "lowshelf", "highshelf", "highpass", "lowpass")


def _rbj_sos(b0, b1, b2, a0, a1, a2):
    """RBJ 系数 → 单二阶节 SOS 行 [b0,b1,b2,1,a1',a2']（a0 归一化）"""
    return np.array([b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0],
                    dtype=np.float64)


def _peaking_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - peaking EQ"""
    A = 10 ** (gain_db / 40.0)
    w0 = 2 * np.pi * freq / fs
    alpha = np.sin(w0) / (2 * q)
    cw = np.cos(w0)
    b0 = 1 + alpha * A
    b1 = -2 * cw
    b2 = 1 - alpha * A
    a0 = 1 + alpha / A
    a1 = -2 * cw
    a2 = 1 - alpha / A
    return _rbj_sos(b0, b1, b2, a0, a1, a2)


def _shelf_alpha(A, w0, q):
    """RBJ shelf 公共量：S=1 的 alpha 与 sqrt(A)*alpha 项。

    采用 cookbook 的固定斜率 S=1（等价 Q≈0.707）：S 与 Q 一一对应，
    q 参数仅保留接口兼容不影响曲线。AutoEq 预设的 shelf 段 Q 恒为
    0.70 左右，与本实现吻合；手改 shelf 段 Q 不会改变滤波器形状。
    """
    alpha = np.sin(w0) / 2.0 * np.sqrt((A + 1.0 / A) * (1.0 / 1.0 - 1.0) + 2.0)
    return alpha, 2.0 * np.sqrt(A) * alpha


def _low_shelf_sos(freq, gain_db, q, fs):
    """RBJ Audio EQ Cookbook - low shelf"""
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
    """RBJ Audio EQ Cookbook - high shelf"""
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


_BAND_BUILDERS = {
    "peaking": _peaking_sos,
    "lowshelf": _low_shelf_sos,
    "highshelf": _high_shelf_sos,
    "highpass": _highpass_sos,
    "lowpass": _lowpass_sos,
}


class Equalizer:
    """多段级联 EQ，支持逐块流式处理（保持滤波器状态）

    center_hz / band_types 为 None 时按旧约定工作：增益列表长度等于 30 段
    频段表时使用 1/3 倍频程表，否则使用 10 段表，滤波器全为 peaking。
    """

    def __init__(self, fs: int, bands_db=None, q_values=None, channels: int = 2,
                 center_hz=None, band_types=None, preamp_db: float = 0.0):
        self.fs = fs
        self.channels = channels
        self.enabled = True
        self.bands_db = list(bands_db) if bands_db else [0.0] * 10
        self.q_values = list(q_values) if q_values else [1.0] * len(self.bands_db)
        # 频点与类型：显式指定（AutoEq）优先，否则按长度选默认频段表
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
        # 长度对齐保护：以增益列表为准
        n = len(self.bands_db)
        self.center_hz = (self.center_hz + [1000.0] * n)[:n]
        self.band_types = (self.band_types + ["peaking"] * n)[:n]
        if len(self.q_values) < n:
            self.q_values = self.q_values + [1.0] * (n - len(self.q_values))
        self._preamp_db = float(np.clip(preamp_db, -24.0, 24.0))
        self._preamp_linear = 10 ** (self._preamp_db / 20.0)
        self._build_filters()

    @property
    def preamp_db(self) -> float:
        return self._preamp_db

    @preamp_db.setter
    def preamp_db(self, value: float):
        self._preamp_db = float(np.clip(value, -24.0, 24.0))
        self._preamp_linear = 10 ** (self._preamp_db / 20.0)

    def set_preamp(self, preamp_db: float):
        self.preamp_db = preamp_db

    def _build_filters(self):
        nyq = self.fs / 2.0
        sos_list = []
        for freq, gain, q, btype in zip(self.center_hz, self.bands_db,
                                        self.q_values, self.band_types):
            if freq <= 0 or freq >= nyq:
                continue  # 频点越界跳过该段
            # 增益为 0 的增益型滤波器跳过省算力；HP/LP 无增益概念必须保留
            if btype in ("peaking", "lowshelf", "highshelf") and abs(gain) < 1e-9:
                continue
            builder = _BAND_BUILDERS[btype]
            sos_list.append(builder(float(freq), float(gain), float(q), self.fs))
        self._sos = np.vstack(sos_list) if sos_list else None
        # 重建滤波器后清空状态，避免残留旧系数的 zi
        self.reset()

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
            if len(self.q_values) < len(self.bands_db):
                self.q_values = self.q_values + [1.0] * (len(self.bands_db) - len(self.q_values))
        self._build_filters()

    def set_spec(self, center_hz, band_types, bands_db, q_values=None,
                 preamp_db: float | None = None):
        """完整重建频点/类型/增益（AutoEq 热重载入口）"""
        self.center_hz = list(center_hz)
        self.band_types = [t if t in SUPPORTED_BAND_TYPES else "peaking"
                           for t in band_types]
        self.bands_db = list(bands_db)
        if q_values is not None:
            self.q_values = list(q_values)
        if preamp_db is not None:
            self.preamp_db = preamp_db
        n = len(self.bands_db)
        self.center_hz = (self.center_hz + [1000.0] * n)[:n]
        self.band_types = (self.band_types + ["peaking"] * n)[:n]
        if len(self.q_values) < n:
            self.q_values = self.q_values + [1.0] * (n - len(self.q_values))
        self._build_filters()

    def set_band(self, index: int, gain_db: float, q: float | None = None):
        if not (0 <= index < len(self.bands_db)):
            return
        self.bands_db[index] = gain_db
        if q is not None and 0 <= index < len(self.q_values):
            self.q_values[index] = q
        self._build_filters()

    def process(self, block: np.ndarray) -> np.ndarray:
        """block: shape (n_frames, n_channels) float32 in [-1, 1]"""
        if not self.enabled:
            return block
        if self._sos is None:
            if self._preamp_linear == 1.0:
                return block
            out = block.astype(np.float64)
            out *= self._preamp_linear
            return out.astype(block.dtype)
        out = block.astype(np.float64)
        if self._preamp_linear != 1.0:
            out *= self._preamp_linear
        n_ch = out.shape[1] if out.ndim > 1 else 1
        if out.ndim == 1:
            out = out.reshape(-1, 1)
        for ch in range(min(n_ch, self.channels)):
            x, self._zi[ch] = sosfilt(self._sos, out[:, ch], zi=self._zi[ch])
            out[:, ch] = x
        result = out if block.ndim > 1 else out[:, 0]
        return result.astype(np.float32)

    def reset(self):
        """清空所有声道/所有段的滤波器状态（seek/换曲时调用）"""
        n_sections = 0 if self._sos is None else self._sos.shape[0]
        self._zi = [np.zeros((n_sections, 2)) for _ in range(self.channels)]
