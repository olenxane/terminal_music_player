"""声场展宽器（Stereo Widener）：M/S 矩阵 + 低频单声道保护 + 8×8 Hadamard FDN 空间混响。

原理：
1. M/S 分离：Mid = (L + R)/2，Side = (L - R)/2；
2. 侧通道高通（Butterworth 2阶，默认 250Hz）：低频保持单声道居中，
   避免低频展宽导致相位抵消与混浊；
3. 侧通道放大（width 1.0~2.0），再重构回 L/R；
4. 可选房间混响（room_mix > 0）：
   - 150Hz 输入高通（防低频浑浊）
   - Pre-delay 预延迟（默认 18ms，保持人声贴耳清晰）
   - 早期反射（左右非对称多抽头短延迟，建立空间轮廓）
   - 8×8 Hadamard FDN 晚混响（互质延迟线 + 环内一阶高频阻尼 + 能量守恒正交矩阵混合）
"""
from __future__ import annotations
import math
import numpy as np

try:
    from scipy.signal import butter, sosfilt
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


# 8 根互质基础延迟长度（44.1kHz 参考，覆盖 22ms ~ 59ms，避免规则共振峰）
_FDN_BASE_DELAYS = (977, 1181, 1367, 1559, 1783, 2017, 2269, 2591)
# 早期反射抽头（44.1kHz 参考，左右非对称，覆盖 5ms ~ 34ms）
_ER_TAPS_L = ((223, 0.35), (467, -0.28), (881, 0.22), (1321, -0.16))
_ER_TAPS_R = ((271, 0.35), (541, -0.28), (953, 0.22), (1487, -0.16))


class _FdnReverb:
    """8×8 Hadamard FDN 立体声空间混响（含 Pre-delay + 早反射 + 环内高频阻尼）。"""

    def __init__(self, fs: int, predelay_ms: float = 18.0,
                 decay: float = 0.45, damping: float = 0.5):
        self.fs = int(fs)
        scale = self.fs / 44100.0
        self.predelay_len = max(1, int(round(self.fs * min(max(predelay_ms, 0.0), 80.0) / 1000.0)))
        # 衰减系数（每轮反馈增益 0.65~0.94，对应自然 RT60，严格 < 1 保证能量稳定）
        self.feedback = float(0.65 + 0.29 * min(max(decay, 0.0), 1.0))
        self.damp = float(min(max(damping, 0.05), 0.92))

        self._delays = [max(16, int(round(d * scale))) for d in _FDN_BASE_DELAYS]
        self._er_l = [(max(1, int(round(d * scale))), g) for d, g in _ER_TAPS_L]
        self._er_r = [(max(1, int(round(d * scale))), g) for d, g in _ER_TAPS_R]
        self._er_max = max(max(d for d, _ in self._er_l), max(d for d, _ in self._er_r)) + 1

        # 输入 150Hz 一阶高通，防止低频泥泞
        nyq = self.fs / 2.0
        hp_fc = min(150.0, nyq * 0.4)
        self._hp_a = float(math.exp(-2.0 * math.pi * hp_fc / self.fs))

        self.reset()

    def reset(self):
        self._hp_x1_l = 0.0
        self._hp_y1_l = 0.0
        self._hp_x1_r = 0.0
        self._hp_y1_r = 0.0

        self._pre_l = np.zeros(self.predelay_len, dtype=np.float64)
        self._pre_r = np.zeros(self.predelay_len, dtype=np.float64)
        self._pre_pos = 0

        self._er_buf_l = np.zeros(self._er_max, dtype=np.float64)
        self._er_buf_r = np.zeros(self._er_max, dtype=np.float64)
        self._er_pos = 0

        self._lines = [np.zeros(d, dtype=np.float64) for d in self._delays]
        self._pos = [0] * 8
        self._lp_state = np.zeros(8, dtype=np.float64)

    def process(self, left: np.ndarray, right: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """输入立体声 1D float64 数组，返回纯湿声 (wet_l, wet_r)。"""
        n = left.shape[0]
        wet_l = np.empty(n, dtype=np.float64)
        wet_r = np.empty(n, dtype=np.float64)

        hp_a = self._hp_a
        hp_g = 0.5 * (1.0 + hp_a)
        fb = self.feedback
        d1 = self.damp
        d2 = 1.0 - d1
        inv_sqrt8 = 0.35355339059327373  # 1 / sqrt(8)

        pre_l = self._pre_l
        pre_r = self._pre_r
        pre_len = self.predelay_len
        pre_pos = self._pre_pos

        er_buf_l = self._er_buf_l
        er_buf_r = self._er_buf_r
        er_max = self._er_max
        er_pos = self._er_pos
        er_l_taps = self._er_l
        er_r_taps = self._er_r

        lines = self._lines
        delays = self._delays
        pos = self._pos
        lp = self._lp_state

        hx_l = self._hp_x1_l
        hy_l = self._hp_y1_l
        hx_r = self._hp_x1_r
        hy_r = self._hp_y1_r

        for i in range(n):
            # 1. 输入一阶高通
            xl = float(left[i])
            xr = float(right[i])
            yl = hp_g * (xl - hx_l) + hp_a * hy_l
            hx_l = xl
            hy_l = yl
            yr = hp_g * (xr - hx_r) + hp_a * hy_r
            hx_r = xr
            hy_r = yr

            # 2. Pre-delay
            in_l = pre_l[pre_pos]
            in_r = pre_r[pre_pos]
            pre_l[pre_pos] = yl
            pre_r[pre_pos] = yr
            pre_pos += 1
            if pre_pos >= pre_len:
                pre_pos = 0

            # 3. 早期反射
            er_buf_l[er_pos] = in_l
            er_buf_r[er_pos] = in_r
            er_out_l = 0.0
            for tap_d, tap_g in er_l_taps:
                er_out_l += er_buf_l[(er_pos - tap_d) % er_max] * tap_g
            er_out_r = 0.0
            for tap_d, tap_g in er_r_taps:
                er_out_r += er_buf_r[(er_pos - tap_d) % er_max] * tap_g
            er_pos += 1
            if er_pos >= er_max:
                er_pos = 0

            # 4. 读取 8 根 FDN 延迟线并做环内一阶高频阻尼
            s0 = lines[0][pos[0]]; lp[0] = s0 * d2 + lp[0] * d1; x0 = lp[0]
            s1 = lines[1][pos[1]]; lp[1] = s1 * d2 + lp[1] * d1; x1 = lp[1]
            s2 = lines[2][pos[2]]; lp[2] = s2 * d2 + lp[2] * d1; x2 = lp[2]
            s3 = lines[3][pos[3]]; lp[3] = s3 * d2 + lp[3] * d1; x3 = lp[3]
            s4 = lines[4][pos[4]]; lp[4] = s4 * d2 + lp[4] * d1; x4 = lp[4]
            s5 = lines[5][pos[5]]; lp[5] = s5 * d2 + lp[5] * d1; x5 = lp[5]
            s6 = lines[6][pos[6]]; lp[6] = s6 * d2 + lp[6] * d1; x6 = lp[6]
            s7 = lines[7][pos[7]]; lp[7] = s7 * d2 + lp[7] * d1; x7 = lp[7]

            # 5. 8×8 Fast Walsh-Hadamard 蝶形正交变换（零乘法耦合）
            a0 = x0 + x1; a1 = x0 - x1; a2 = x2 + x3; a3 = x2 - x3
            a4 = x4 + x5; a5 = x4 - x5; a6 = x6 + x7; a7 = x6 - x7
            b0 = a0 + a2; b1 = a1 + a3; b2 = a0 - a2; b3 = a1 - a3
            b4 = a4 + a6; b5 = a5 + a7; b6 = a4 - a6; b7 = a5 - a7
            h0 = (b0 + b4) * inv_sqrt8
            h1 = (b1 + b5) * inv_sqrt8
            h2 = (b2 + b6) * inv_sqrt8
            h3 = (b3 + b7) * inv_sqrt8
            h4 = (b0 - b4) * inv_sqrt8
            h5 = (b1 - b5) * inv_sqrt8
            h6 = (b2 - b6) * inv_sqrt8
            h7 = (b3 - b7) * inv_sqrt8

            # 6. 写回延迟线（交错注入左右声道，带反馈衰减）
            inj_l = in_l * 0.5
            inj_r = in_r * 0.5
            lines[0][pos[0]] = inj_l + h0 * fb
            lines[1][pos[1]] = inj_r + h1 * fb
            lines[2][pos[2]] = inj_l + h2 * fb
            lines[3][pos[3]] = inj_r + h3 * fb
            lines[4][pos[4]] = inj_l + h4 * fb
            lines[5][pos[5]] = inj_r + h5 * fb
            lines[6][pos[6]] = inj_l + h6 * fb
            lines[7][pos[7]] = inj_r + h7 * fb

            for k in range(8):
                pk = pos[k] + 1
                pos[k] = 0 if pk >= delays[k] else pk

            # 7. 立体声去相关输出（早反射 + 晚混响）
            late_l = (x0 + x2 - x4 + x6) * 0.5
            late_r = (x1 - x3 + x5 - x7) * 0.5
            wet_l[i] = er_out_l * 0.35 + late_l * 0.65
            wet_r[i] = er_out_r * 0.35 + late_r * 0.65

        self._hp_x1_l = hx_l
        self._hp_y1_l = hy_l
        self._hp_x1_r = hx_r
        self._hp_y1_r = hy_r
        self._pre_pos = pre_pos
        self._er_pos = er_pos
        return wet_l, wet_r


class StereoWidener:
    """立体声场展宽器：M/S 展宽 + 侧通道低频单声道保护 + 8×8 Hadamard FDN 混响。"""

    def __init__(self, fs: int, channels: int = 2,
                 width: float = 1.3,
                 hp_freq_hz: float = 250.0,
                 room_mix: float = 0.0,
                 room_predelay_ms: float = 18.0,
                 room_decay: float = 0.45,
                 room_damping: float = 0.5):
        self.fs = int(fs)
        self.channels = int(channels)
        self.enabled = True
        self.width = float(min(max(width, 1.0), 2.0))
        self._cur_width = self.width
        self.room_mix = float(min(max(room_mix, 0.0), 1.0))
        self._cur_room_mix = self.room_mix
        self._hp_freq_hz = float(min(max(hp_freq_hz, 80.0), 500.0))

        self._side_zi = None
        self._mid_lp_zi = None
        self._mid_hp_zi = None
        self._sos_hp = None
        self._sos_lp = None
        if _HAS_SCIPY:
            nyq = self.fs / 2.0
            fc = min(self._hp_freq_hz, nyq * 0.45)
            # LR4 互补分频（两级 2 阶 Butterworth 串联）：
            # Mid 走 LP + HP 保持幅频 0dB 平直且与 Side 高通相位完全对齐，消除分频点相位染色
            b2_hp = butter(2, fc / nyq, btype="high", output="sos")
            b2_lp = butter(2, fc / nyq, btype="low", output="sos")
            self._sos_hp = np.vstack([b2_hp, b2_hp])
            self._sos_lp = np.vstack([b2_lp, b2_lp])
            self._side_zi = np.zeros((self._sos_hp.shape[0], 2), dtype=np.float64)
            self._mid_lp_zi = np.zeros((self._sos_lp.shape[0], 2), dtype=np.float64)
            self._mid_hp_zi = np.zeros((self._sos_hp.shape[0], 2), dtype=np.float64)

        self._reverb: _FdnReverb | None = None
        if self.channels == 2:
            self._reverb = _FdnReverb(
                self.fs,
                predelay_ms=room_predelay_ms,
                decay=room_decay,
                damping=room_damping,
            )

    def process(self, data: np.ndarray) -> np.ndarray:
        """处理音频块。单声道输入直接旁路；立体声按 width/room_mix 处理。"""
        if not self.enabled:
            return data
        if data.ndim < 2 or data.shape[1] != 2 or not _HAS_SCIPY:
            return data
        target_w = float(min(max(self.width, 1.0), 2.0))
        target_r = float(min(max(self.room_mix, 0.0), 1.0))
        if target_w <= 1.001 and self._cur_width <= 1.001 and target_r <= 0.0 and self._cur_room_mix <= 0.0:
            return data

        in_dtype = data.dtype
        out = data.astype(np.float64, copy=True)
        n = out.shape[0]
        if n == 0:
            return data

        if abs(target_w - self._cur_width) > 1e-6:
            w_curve = np.linspace(self._cur_width, target_w, n, dtype=np.float64)
        else:
            w_curve = target_w
        self._cur_width = target_w

        if abs(target_r - self._cur_room_mix) > 1e-6:
            r_curve = np.linspace(self._cur_room_mix, target_r, n, dtype=np.float64)
        else:
            r_curve = target_r
        self._cur_room_mix = target_r

        mid = (out[:, 0] + out[:, 1]) * 0.5
        side = (out[:, 0] - out[:, 1]) * 0.5

        if target_w > 1.001 or isinstance(w_curve, np.ndarray):
            # 侧通道 LR4 高通（低频单声道保护）
            side_hp, self._side_zi = sosfilt(self._sos_hp, side, zi=self._side_zi)
            # 仅在存在侧信号或滤波状态非零时对 Mid 做 LR4 相位对齐（纯单声道输入直通零改动）
            if np.any(side != 0.0) or np.any(self._mid_lp_zi != 0.0) or np.any(self._mid_hp_zi != 0.0):
                mid_lo, self._mid_lp_zi = sosfilt(self._sos_lp, mid, zi=self._mid_lp_zi)
                mid_hi, self._mid_hp_zi = sosfilt(self._sos_hp, mid, zi=self._mid_hp_zi)
                mid = mid_lo + mid_hi
            side = side_hp * w_curve
            out[:, 0] = mid + side
            out[:, 1] = mid - side

        if (target_r > 0.0 or isinstance(r_curve, np.ndarray)) and self._reverb is not None:
            wet_l, wet_r = self._reverb.process(
                np.ascontiguousarray(out[:, 0]),
                np.ascontiguousarray(out[:, 1]),
            )
            out[:, 0] += wet_l * r_curve
            out[:, 1] += wet_r * r_curve

        return out.astype(in_dtype, copy=False)

    def reset(self):
        """清空所有状态（seek 时调用）"""
        if self._side_zi is not None:
            self._side_zi[:] = 0
        if self._mid_lp_zi is not None:
            self._mid_lp_zi[:] = 0
        if self._mid_hp_zi is not None:
            self._mid_hp_zi[:] = 0
        if self._reverb is not None:
            self._reverb.reset()
        self._cur_width = float(min(max(self.width, 1.0), 2.0))
        self._cur_room_mix = float(min(max(self.room_mix, 0.0), 1.0))
