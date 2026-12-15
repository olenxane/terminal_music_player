"""前瞻软限幅器

5ms 前瞻延迟线：增益在瞬态到达输出端之前已经压下，瞬态不被硬削。
检测路径为 4 倍过采样真峰值（True Peak）：采样峰值会漏掉样间过冲
（DAC 重建后可能越过满幅，BS.1770 据此定义真峰值并建议 -1 dBTP 上限），
故检测信号先经多相插值升采样再取滑动窗峰值；音频本体不经过采样
峰值 → 软膝增益 → 瞬时攻击 / 平滑释放
（min(目标增益, 释放平滑) 技巧向量化实现，无逐采样 Python 循环）。

块间一致性设计：
  插值 FIR（81 阶）在某输入位置处的精确输出需要其前后各 10 个输入样本
  的上下文。检测因此不在块边界处截断卷积，而是每块携带 D+10 个输入样本
  的滚动历史、本地完成卷积；同时音频延迟线在前瞻长度基础上额外延长
  20 样本（约 0.45ms），使本块所需全部检测位置的双侧上下文在处理
  时刻均已到达——流末端之外的每个位置都与整段处理逐位相同。

增益为全声道共享（取各声道最大包络），不破坏立体声平衡。
Seek 时调用 reset() 清空延迟线与包络状态；
前瞻延迟会在流起点引入约 5.5ms 静音。
"""
from __future__ import annotations
import numpy as np

try:
    from scipy.signal import lfilter, firwin, upfirdn
    from scipy.ndimage import maximum_filter1d
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


def _tp_fir() -> np.ndarray:
    """4× 插值低通 FIR（resample_poly 同源设计：81 阶 Kaiser β=5，增益补偿）。

    中心系数归一使原采样点在插值网格上近似精确重现；
    输入位置 c 对齐输出索引 4c+40（中心抽头），影响半径 ±10 个输入样本。
    """
    h = firwin(81, 1.0 / 4.0, window=("kaiser", 5.0))
    return h * 4.0


class SoftLimiter:
    """前瞻软限幅器。

    threshold_db: 输出天花板（默认 -0.5dB，true_peak 模式下口径为 dBTP）
    release_ms:   增益恢复时间常数
    knee_db:      软膝宽度（threshold ~ threshold·10^(knee/20) 之间平滑过渡）
    true_peak:    检测路径 4× 过采样（True Peak）；False 回退采样峰值检测
    """

    # 插值 FIR 半宽（输入样本）：位置 c 的精确输出需要 [c-10, c+10] 上下文
    _FIR_HALF_IN = 10
    # 音频延迟线在前瞻之上额外延长的样本数：保证本块全部检测位置的
    # 右侧上下文在处理时刻已经到达
    _EXTRA_DELAY = 20
    _TP_UP = 4
    _TP_CENTER = 40  # 81 阶 FIR 中心抽头在过采样输出中的相位对齐偏移

    def __init__(self, fs: int,
                 threshold_db: float = -0.5,
                 release_ms: float = 150.0,
                 knee_db: float = 3.0,
                 true_peak: bool = True):
        if not _HAS_SCIPY:
            raise RuntimeError("限幅器需要 scipy")

        self.fs = fs
        self.threshold = float(10 ** (threshold_db / 20.0))
        self.knee = float(knee_db)
        self.release_coeff = float(np.exp(-1.0 / (fs * release_ms / 1000.0)))
        self.enabled = True
        self.true_peak = bool(true_peak)

        # 前瞻长度（样本数）；真峰值模式下音频延迟线额外延长 _EXTRA_DELAY
        self._delay = max(1, int(fs * 0.005))
        self._line = self._delay + (self._EXTRA_DELAY if self.true_peak else 0)
        # maximum_filter1d 的 origin：窗口起点偏移 s = -(origin + size//2)，
        # 前向窗口 [o, o+size) 需 origin = -size//2（实测验证）。
        # 真峰值模式在 4× 网格上取同一时间跨度的窗
        win = self._delay * (self._TP_UP if true_peak else 1)
        self._win_size = win
        self._max_origin = -(win // 2)
        self._fir = _tp_fir() if true_peak else None
        # 滚动输入历史（ detection 上下文用，比音频延迟线多 _FIR_HALF_IN ）
        self._hist_len = self._line + self._FIR_HALF_IN
        self._hist = np.zeros((0, 0))
        self._channels = 0
        # 释放平滑的一极滤波器状态
        self._zi_release = np.zeros(1)
        # 增益衰减/真峰值统计（reset 清零）
        self.last_gr_db = 0.0
        self.peak_gr_db = 0.0
        self.true_peak_lin = 0.0
        self.true_peak_db = float("-inf")
        self.active_samples = 0
        self._gr_sum_db = 0.0
        self._gr_frames = 0

    @property
    def avg_gr_db(self) -> float:
        return self._gr_sum_db / self._gr_frames if self._gr_frames else 0.0

    def set_threshold(self, linear: float) -> None:
        """运行时更新线性阈值（音量感知限幅用）。

        只改判定基准，不动包络/延迟线状态——阈值跳变本身不引入增益阶跃：
        目标增益序列变化后经同一个瞬时攻击/平滑释放级输出，释放平滑
        天然吸收了突变沿。
        """
        self.threshold = max(1e-3, float(linear))

    def process(self, data: np.ndarray) -> np.ndarray:
        """处理音频块。data: float32, (n,) 或 (n, channels)。返回同形状数组。"""
        if not self.enabled:
            return data
        if not _HAS_SCIPY:
            return data

        single = data.ndim == 1
        x = data.reshape(-1, 1) if single else data
        n, n_ch = x.shape
        if self._channels != n_ch:
            self._channels = n_ch
            self._hist = np.zeros((self._hist_len, n_ch))

        # 滚动历史 + 当前块：x 在 ext 中的起始索引为 hist_len
        ext = np.vstack([self._hist, x]) if n > 0 else self._hist

        # 延迟后的输出块：x 流位置 base+i 延迟 line 个样本后发射，
        # 即 ext 索引 (hist_len - line) + i = _FIR_HALF_IN + i
        off = self._hist_len - self._line  # = _FIR_HALF_IN（TP）或 delay 差（非TP）
        delayed = ext[off:off + n, :] if n > 0 else ext[:0, :]

        # 前瞻峰值：输出样本 i（发射 x 位置 base+i-line）的增益须覆盖
        # 输入窗口 [base+i-line, base+i-line+delay)，即 ext 索引
        # [off+i, off+i+delay)；真峰值模式在 4× 网格上取窗后按相位对齐抽取
        if n > 0:
            if self.true_peak:
                abs_os = self._tp_detect(ext)
                win = maximum_filter1d(
                    abs_os, size=self._win_size,
                    origin=self._max_origin, mode="nearest")
                # ext 输入位置 c ↔ 过采样输出索引 4c+40（中心抽头对齐）
                idx = (np.arange(n) + off) * self._TP_UP + self._TP_CENTER
                idx = np.clip(idx, 0, win.size - 1)
                lookahead_peak = win[idx]
            else:
                abs_comb = np.max(np.abs(ext), axis=1)
                lookahead_peak = maximum_filter1d(
                    abs_comb, size=self._win_size,
                    origin=self._max_origin, mode="nearest")[off:off + n]
        else:
            lookahead_peak = np.zeros(0)

        # 软膝目标增益
        gain = _soft_knee_gain(lookahead_peak, self.threshold, self.knee)

        # 瞬时攻击 + 平滑释放：min(目标, 释放平滑)
        if n > 0:
            smoothed, self._zi_release = lfilter(
                [1.0 - self.release_coeff], [1.0, -self.release_coeff],
                gain, zi=self._zi_release)
            gain = np.minimum(gain, smoothed)

        out = delayed * gain[:, np.newaxis]

        # 增益衰减与真峰值统计：诊断限幅器是否频繁介入，而不是只凭输出电平猜测
        if n > 0:
            gr_pos = -20.0 * np.log10(np.maximum(gain, 1e-9))
            self.last_gr_db = float(np.max(gr_pos)) if gr_pos.size else 0.0
            self.peak_gr_db = max(self.peak_gr_db, self.last_gr_db)
            self._gr_sum_db += float(np.sum(gr_pos))
            self._gr_frames += int(gr_pos.size)
            tp = float(np.max(lookahead_peak)) if lookahead_peak.size else 0.0
            self.true_peak_lin = max(self.true_peak_lin, tp)
            self.true_peak_db = max(self.true_peak_db, 20.0 * np.log10(max(tp, 1e-9)))
            self.active_samples += int(np.count_nonzero(gr_pos > 0.05))

        # 更新滚动历史为最近 hist_len 个输入样本
        if n > 0:
            self._hist = ext[-self._hist_len:, :].copy() \
                if ext.shape[0] >= self._hist_len else ext.copy()

        return out[:, 0] if single else out

    def _tp_detect(self, ext: np.ndarray) -> np.ndarray:
        """4× 过采样真峰值序列（跨声道最大值），输入位置 c ↔ 输出索引 4c+40。

        每声道独立过采样（保留样间峰），再取绝对值跨声道最大。
        卷积在本地完整数据上进行，无跨块状态——所需上下文全部由
        滚动历史与延迟线余量保证（流首尾的截断效应在任意分块下一致）。
        """
        peaks = None
        for ch in range(ext.shape[1]):
            y = upfirdn(self._fir, np.ascontiguousarray(ext[:, ch]),
                        self._TP_UP, 1)
            ay = np.abs(y)
            peaks = ay if peaks is None else np.maximum(peaks, ay)
        return peaks if peaks is not None else np.zeros(0)

    def reset(self):
        """清空延迟线、历史、包络与统计状态（Seek 时调用）"""
        self._hist = np.zeros((self._hist_len, max(self._channels, 1)))
        self._zi_release = np.zeros(1)
        self.last_gr_db = 0.0
        self.peak_gr_db = 0.0
        self.true_peak_lin = 0.0
        self.true_peak_db = float("-inf")
        self.active_samples = 0
        self._gr_sum_db = 0.0
        self._gr_frames = 0


def _soft_knee_gain(peak: np.ndarray, threshold: float, knee_db: float) -> np.ndarray:
    """由前瞻峰值计算下置软膝目标增益（≤1），确保输出严格不超过 threshold。

    - peak <= knee_lower (threshold - knee_db): 直通，gain = 1
    - knee_lower < peak < threshold: 在对数域二次平滑压限，输出平缓逼近 threshold
    - peak >= threshold: 严格压至 threshold / peak，不向链尾泄漏过冲
    """
    gain = np.ones_like(peak, dtype=np.float64)
    if peak.size == 0:
        return gain

    if knee_db <= 0.0:
        above = peak > threshold
        if above.any():
            gain[above] = threshold / peak[above]
        return gain

    knee_lower = threshold * (10.0 ** (-knee_db / 20.0))
    above_lower = peak > knee_lower
    if not above_lower.any():
        return gain

    p = peak[above_lower]
    g = np.empty_like(p, dtype=np.float64)

    # 软膝过渡区 [threshold - knee_db, threshold)：对数域二次柔和压限
    # x_db = 20*log10(p / threshold) ∈ (-W, 0)，gr_db = -(x_db + W)^2 / (4W)
    # 在 x_db = -W 处 C1 衔接直通段（gain=1）；在 x_db = 0 处 C1 衔接指数渐近段，
    # 保证全段单调且输出严格不超过 threshold
    hard = p >= threshold
    soft = ~hard
    if soft.any():
        ps = p[soft]
        x_db = 20.0 * np.log10(ps / threshold)
        gr_db = -((x_db + knee_db) ** 2) / (4.0 * knee_db)
        g[soft] = 10.0 ** (gr_db / 20.0)

    if hard.any():
        ph = p[hard]
        x_db = 20.0 * np.log10(ph / threshold)
        y_db = -(knee_db * 0.25) * np.exp(-2.0 * x_db / knee_db)
        g[hard] = 10.0 ** ((y_db - x_db) / 20.0)

    gain[above_lower] = g
    return gain
