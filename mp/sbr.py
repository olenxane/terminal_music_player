"""频谱截断检测与轻量级 SBR（Spectral Band Replication）高频重建。

用途：
- 自动检测有损音源（如 128k/192k MP3、B 站低码率音频）在 11~17kHz 处被编码器一刀切的频谱断崖；
- 对无截断的无损音源（16kHz+ 仍有充足自然高频）自动零干预直通；
- 对检测到截断的音源，采用 50% 重叠 Hann 窗 STFT 重叠相加（OLA）将 [fc/2, fc] 的高频谱包络
  按自然高频滚降斜率温和复制到 [fc, min(fc*1.45, nyq*0.95)]，补回缺失的空气感而不发毛。
"""
from __future__ import annotations

import numpy as np


def detect_spectral_cutoff(data: np.ndarray, fs: int, fft_size: int = 2048) -> float:
    """检测音频块是否存在有损编码高频截断。

    返回检测到的截断频率（Hz）；若未发现明显截断（无损或高码率），返回 0.0。
    """
    if data is None or data.size == 0 or fs < 32000:
        return 0.0
    arr = np.asarray(data, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[:, None]
    n = arr.shape[0]
    if n < fft_size:
        return 0.0

    # 取最多 4 帧求平均功率谱（各声道功率求和防反相抵消）
    step = max(fft_size // 2, (n - fft_size) // 3) if n > fft_size else fft_size
    win = np.hanning(fft_size)
    psd = np.zeros(fft_size // 2 + 1, dtype=np.float64)
    frames = 0
    for start in range(0, n - fft_size + 1, max(1, step)):
        if frames >= 4:
            break
        seg = arr[start:start + fft_size]
        if float(np.mean(seg * seg)) < 1e-7:
            continue
        for ch in range(seg.shape[1]):
            psd += np.abs(np.fft.rfft(seg[:, ch] * win)) ** 2
        frames += 1
    if frames == 0:
        return 0.0
    psd /= frames

    freqs = np.fft.rfftfreq(fft_size, 1.0 / fs)
    # 基准中高频参考带：4kHz ~ 9kHz
    ref_mask = (freqs >= 4000.0) & (freqs <= 9000.0)
    ref_e = float(np.mean(psd[ref_mask])) if np.any(ref_mask) else 0.0
    if ref_e < 1e-10:
        return 0.0
    ref_db = 10.0 * np.log10(ref_e + 1e-18)

    # 扫描 10.5kHz ~ min(18kHz, nyq - 1kHz)，每 500Hz 一档寻找能量断崖
    nyq = fs * 0.5
    max_scan = min(18000.0, nyq - 1000.0)
    if max_scan <= 11500.0:
        return 0.0

    band_freqs = np.arange(10000.0, max_scan + 1.0, 500.0)
    band_dbs = []
    for f0 in band_freqs:
        m = (freqs >= f0) & (freqs < f0 + 500.0)
        e = float(np.mean(psd[m])) if np.any(m) else 1e-18
        band_dbs.append(10.0 * np.log10(e + 1e-18))

    # 从高往低看：若某频点以上平均能量比参考带低 35dB 以上，且紧邻下方 1.5kHz 内比上方高至少 18dB，判定为截断
    for i in range(1, len(band_freqs) - 2):
        below_db = float(np.mean(band_dbs[max(0, i - 2):i]))
        above_db = float(np.mean(band_dbs[i + 1:]))
        if (ref_db - above_db) >= 34.0 and (below_db - above_db) >= 18.0:
            return float(band_freqs[i])
    return 0.0


class SpectralBandReplicator:
    """流式频谱截断检测 + OLA STFT 频带复制（SBR）高频重建器。"""

    def __init__(
        self,
        fs: int,
        channels: int = 2,
        mix: float = 0.25,
        auto_detect: bool = True,
        manual_cutoff_hz: float = 15500.0,
        fft_size: int = 1024,
    ):
        self.fs = max(8000, int(fs))
        self.channels = max(1, int(channels))
        self.enabled = True
        self.mix = float(min(max(mix, 0.0), 0.6))
        self.auto_detect = bool(auto_detect)
        self.manual_cutoff_hz = float(min(max(manual_cutoff_hz, 10000.0), 18500.0))
        self.fft_size = int(fft_size)
        self.hop = self.fft_size // 2

        self._win = np.hanning(self.fft_size).astype(np.float64)
        # 50% 重叠 Hann 的逐点重构满足 Σw=1，但能量意义下经过
        # 分析窗×合成窗后随机噪声功率只剩约 Σw²≈0.375。SBR 的 mix 语义是
        # “复制谱包络的功率比例”，因此离线预计算能量补偿因子，防止重建声
        # 在帧边界被 OLA 平方窗再次压低。
        e_norm = 0.0
        pos = 0.0
        while pos < self.fft_size + self.hop:
            i0 = int(round(pos))
            if 0 <= i0 < self.fft_size:
                idx = np.arange(self.fft_size) - i0
                m = (idx >= 0) & (idx < self.fft_size)
                e_norm += float(np.sum(self._win[idx[m]] ** 2)) / self.fft_size
            pos += self.hop
        self._ola_energy_comp = 1.0 / max(e_norm, 1e-3)
        self._freqs = np.fft.rfftfreq(self.fft_size, 1.0 / self.fs)
        self.detected_cutoff_hz: float = 0.0
        self._detect_votes: list[float] = []
        self._detect_locked: bool = False
        self.reset()

    def reset(self):
        self._in_buf = np.zeros((0, self.channels), dtype=np.float64)
        self._ola_buf = np.zeros((self.fft_size, self.channels), dtype=np.float64)
        self._out_fifo = np.zeros((0, self.channels), dtype=np.float64)
        self._detect_votes = []
        self._detect_locked = False
        self.detected_cutoff_hz = 0.0

    def _active_cutoff(self, inp: np.ndarray) -> float:
        if not self.auto_detect:
            return self.manual_cutoff_hz
        if not self._detect_locked:
            fc = detect_spectral_cutoff(inp, self.fs)
            if float(np.mean(inp * inp)) > 1e-6:
                self._detect_votes.append(fc)
                if len(self._detect_votes) >= 3:
                    pos = [v for v in self._detect_votes if v > 0.0]
                    if len(pos) >= 2:
                        self.detected_cutoff_hz = float(np.median(pos))
                    else:
                        self.detected_cutoff_hz = 0.0
                    self._detect_locked = True
                elif fc > 0.0:
                    self.detected_cutoff_hz = fc
        return self.detected_cutoff_hz

    def _synthesize_frame(self, frame: np.ndarray, fc: float) -> np.ndarray:
        """对单帧 (fft_size, ch) 执行频带复制，仅向 [fc, target_hi] 注入高频空气感。"""
        nyq = self.fs * 0.5
        target_hi = min(fc * 1.45, nyq * 0.94)
        if target_hi <= fc + 400.0:
            return frame

        bin_hz = self.fs / self.fft_size
        dst_lo = int(round(fc / bin_hz))
        dst_hi = int(round(target_hi / bin_hz))
        width = dst_hi - dst_lo
        src_lo = max(1, dst_lo - width)
        src_hi = src_lo + width
        if width <= 2 or dst_hi >= len(self._freqs) or src_lo < 1:
            return frame

        # 自然高频滚降包络：随频率上升平滑衰减，避免金属感
        taper = np.linspace(1.0, 0.25, width, dtype=np.float64)
        # 在拼接边界做 4-bin 淡入，防止频域阶跃振铃
        fade_n = min(4, width // 2)
        taper[:fade_n] *= np.linspace(0.0, 1.0, fade_n)
        taper[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)

        win_frame = frame * self._win[:, None]
        spec = np.fft.rfft(win_frame, axis=0)
        # 将次高频复数谱按自然滚降复制到截断带之上
        replicated = spec[src_lo:src_hi, :] * (taper[:, None] * self.mix)
        synth_spec = np.zeros_like(spec)
        synth_spec[dst_lo:dst_hi, :] = replicated
        # 合成仅包含新增高频的时域帧，叠加到原帧上（原 [0, fc] 100% 零改动）。
        # 补偿的是 OLA 平方窗随机功率损失，不是提升 mix 本身。
        hf_time = np.fft.irfft(synth_spec, n=self.fft_size, axis=0) * self._ola_energy_comp
        return frame + hf_time

    def process(self, data: np.ndarray) -> np.ndarray:
        if not self.enabled or data is None or data.size == 0 or self.fs < 32000:
            return data
        if self.mix <= 1e-4:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        inp = data[:, None].astype(np.float64, copy=False) if single else data.astype(np.float64, copy=False)
        n, n_ch = inp.shape
        use_ch = min(n_ch, self.channels)

        fc = self._active_cutoff(inp[:, :use_ch])
        if fc <= 0.0:
            return data

        # OLA STFT 流式处理
        work = inp[:, :use_ch]
        if self._in_buf.shape[1] != use_ch:
            self._in_buf = np.zeros((0, use_ch), dtype=np.float64)
            self._ola_buf = np.zeros((self.fft_size, use_ch), dtype=np.float64)
            self._out_fifo = np.zeros((0, use_ch), dtype=np.float64)

        self._in_buf = np.vstack([self._in_buf, work])
        out_chunks: list[np.ndarray] = []
        H = self.hop
        N = self.fft_size
        # 50% 重叠 Hann 窗合成归一化：w(n) + w(n-H) = 1，直接叠加即可完美重构
        while self._in_buf.shape[0] >= N:
            frame = self._in_buf[:N]
            self._in_buf = self._in_buf[H:]
            # 只对新增的高频做窗加权 OLA，干声直通不引入延迟失配
            hf_added = self._synthesize_frame(frame, fc) - frame
            self._ola_buf += hf_added * self._win[:, None]
            out_chunks.append(self._ola_buf[:H].copy())
            self._ola_buf[:H] = self._ola_buf[H:]
            self._ola_buf[H:] = 0.0

        if out_chunks:
            self._out_fifo = np.vstack([self._out_fifo, *out_chunks])

        # 与当前输入块等长输出新增高频，叠加回原输入
        if self._out_fifo.shape[0] >= n:
            hf_out = self._out_fifo[:n]
            self._out_fifo = self._out_fifo[n:]
        elif self._out_fifo.shape[0] > 0:
            pad = np.zeros((n - self._out_fifo.shape[0], use_ch), dtype=np.float64)
            hf_out = np.vstack([pad, self._out_fifo])
            self._out_fifo = np.zeros((0, use_ch), dtype=np.float64)
        else:
            hf_out = np.zeros((n, use_ch), dtype=np.float64)

        out = inp.copy()
        out[:, :use_ch] += hf_out
        res = out[:, 0] if single else out
        return res.astype(in_dtype, copy=False)
