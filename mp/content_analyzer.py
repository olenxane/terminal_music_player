"""内容感知音频特征提取与自适应调音（Content-Aware Adaptive Tuning）。

设计目标：
- 在现有整曲响度分析扫描时顺带逐块提取低开销音频特征，不增加额外解码；
- 根据单曲的明暗度（频谱质心）、低频占比、动态余量（Crest Factor）、立体声宽窄，
  温和、有界地微调 exciter / vbe / multiband / widener 强度，解决一套参数不能通吃所有歌的问题。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass
class AudioContentFeatures:
    """单曲内容特征摘要"""
    crest_db: float = 12.0            # 峰值 / RMS（dB），越小说明录音越压缩/动态越扁
    spectral_centroid_hz: float = 2000.0  # 频谱质心（Hz），越高听感越亮
    bass_ratio: float = 0.30          # 20~250Hz 低频能量占比
    high_ratio: float = 0.15          # 6kHz 以上高频能量占比
    stereo_width: float = 0.25        # Side / (Mid + Side) 能量占比（0=纯单声道，0.5=宽立体声）


@dataclass
class AdaptiveTuningOffsets:
    """内容感知调音修正量（作用在基础配置之上，温和且有界）"""
    exciter_mix_scale: float = 1.0    # 乘在基础 exciter.mix 上 [0.3, 1.2]
    exciter_drive_scale: float = 1.0  # 乘在基础 exciter.drive 上 [0.6, 1.1]
    vbe_gain_offset_db: float = 0.0   # 加在基础 vbe.gain_db 上 [-4.0, +2.5]
    multiband_mix_scale: float = 1.0  # 乘在基础 multiband.mix 上 [0.45, 1.0]
    widener_width_offset: float = 0.0 # 加在基础 widener.width 上 [-0.20, +0.10]
    summary: str = ""                 # 人类可读的简短调音说明


class ContentFeatureAccumulator:
    """流式逐块音频特征累积器（每块取 2048 点 FFT 采样，极低 CPU 开销）。"""

    def __init__(self, fs: int, channels: int = 2, fft_size: int = 2048):
        self.fs = max(8000, int(fs))
        self.channels = max(1, int(channels))
        self.fft_size = int(fft_size)
        self._freqs = np.fft.rfftfreq(self.fft_size, 1.0 / self.fs)
        self._window = np.hanning(self.fft_size).astype(np.float64)
        self._bass_mask = (self._freqs >= 20.0) & (self._freqs <= 250.0)
        self._high_mask = self._freqs >= 6000.0
        self._valid_mask = self._freqs >= 20.0

        self._sum_sq = 0.0
        self._total_samples = 0
        self._block_peaks: list[float] = []
        self._centroid_weighted = 0.0
        self._spec_energy_total = 0.0
        self._bass_energy = 0.0
        self._high_energy = 0.0
        self._mid_energy = 0.0
        self._side_energy = 0.0

    def feed(self, block: np.ndarray) -> None:
        if block is None or block.size == 0:
            return
        arr = np.asarray(block, dtype=np.float64)
        if arr.ndim == 1:
            arr = arr[:, None]
        n = arr.shape[0]
        if n == 0:
            return

        # 能量与峰值统计（跳过近乎静音的块，避免前奏静音拉偏统计）
        blk_sq = float(np.mean(arr * arr))
        if blk_sq < 1e-8:
            return
        self._sum_sq += float(np.sum(arr * arr))
        self._total_samples += arr.size
        self._block_peaks.append(float(np.max(np.abs(arr))))

        # 立体声宽窄统计
        if arr.shape[1] >= 2:
            mid = (arr[:, 0] + arr[:, 1]) * 0.5
            side = (arr[:, 0] - arr[:, 1]) * 0.5
            self._mid_energy += float(np.sum(mid * mid))
            self._side_energy += float(np.sum(side * side))

        # 频谱质心与频段能量占比（各声道功率谱求和，避免左右反相成分在单声道混音中抵消）
        mag2 = np.zeros(self.fft_size // 2 + 1, dtype=np.float64)
        for ch in range(arr.shape[1]):
            sig = arr[:, ch]
            if n >= self.fft_size:
                start = (n - self.fft_size) // 2
                seg = sig[start:start + self.fft_size] * self._window
            else:
                seg = np.zeros(self.fft_size, dtype=np.float64)
                seg[:n] = sig * np.hanning(n)
            mag2 += np.abs(np.fft.rfft(seg)) ** 2
        tot = float(np.sum(mag2[self._valid_mask]))
        if tot > 1e-12:
            self._spec_energy_total += tot
            self._centroid_weighted += float(np.sum(self._freqs[self._valid_mask] * mag2[self._valid_mask]))
            self._bass_energy += float(np.sum(mag2[self._bass_mask]))
            self._high_energy += float(np.sum(mag2[self._high_mask]))

    def finalize(self) -> Optional[AudioContentFeatures]:
        if self._total_samples == 0 or self._spec_energy_total <= 1e-12:
            return None
        rms = math.sqrt(max(self._sum_sq / self._total_samples, 1e-12))
        # 用块峰值的 90 分位代表稳态峰值，防止单点爆音拉高 crest
        peak90 = float(np.percentile(self._block_peaks, 90)) if self._block_peaks else rms
        crest_db = 20.0 * math.log10(max(peak90 / rms, 1.0))

        centroid = self._centroid_weighted / self._spec_energy_total
        bass_ratio = self._bass_energy / self._spec_energy_total
        high_ratio = self._high_energy / self._spec_energy_total
        ms_tot = self._mid_energy + self._side_energy
        stereo_width = (self._side_energy / ms_tot) if ms_tot > 1e-12 else 0.0

        return AudioContentFeatures(
            crest_db=round(float(crest_db), 2),
            spectral_centroid_hz=round(float(centroid), 1),
            bass_ratio=round(float(bass_ratio), 4),
            high_ratio=round(float(high_ratio), 4),
            stereo_width=round(float(stereo_width), 4),
        )


def compute_adaptive_tuning(
    features: Optional[AudioContentFeatures],
    strength: float = 0.6,
) -> AdaptiveTuningOffsets:
    """根据单曲音频特征计算温和、有界的 DSP 自适应修正参数。"""
    if features is None or strength <= 0.0:
        return AdaptiveTuningOffsets()
    s = float(min(max(strength, 0.0), 1.0))
    tags: list[str] = []

    # 1. 明暗度 + 动态余量 → 激励器强度与饱和驱动缩放。
    # 亮曲先降 mix，再同步降 drive：高频已经充足时，继续深饱和只会把
    # 编码毛刺/齿音颗粒放大成沙哑感；暗曲只在动态尚未被压扁时少量补光泽，
    # 高压缩母带即使偏暗也不靠增加谐波失真获得“亮”。
    exc_scale = 1.0
    drive_scale = 1.0
    if features.spectral_centroid_hz > 2800.0 or features.high_ratio > 0.22:
        bright_excess = max(
            (features.spectral_centroid_hz - 2800.0) / 2500.0,
            (features.high_ratio - 0.22) / 0.20,
        )
        bright_excess = min(max(bright_excess, 0.0), 1.0)
        exc_scale = 1.0 - 0.70 * bright_excess * s
        drive_scale = 1.0 - 0.35 * bright_excess * s
        tags.append("亮曲降激励")
    elif features.spectral_centroid_hz < 1400.0 and features.high_ratio < 0.08:
        dark_excess = min(max((1400.0 - features.spectral_centroid_hz) / 800.0, 0.0), 1.0)
        # 峰均比低于 10dB 的曲目本身已经很密，激励增强按动态余量收敛
        dynamic_allowance = min(max((features.crest_db - 6.0) / 4.0, 0.0), 1.0)
        exc_scale = 1.0 + 0.20 * dark_excess * dynamic_allowance * s
        drive_scale = 1.0 + 0.08 * dark_excess * dynamic_allowance * s
        if dynamic_allowance > 0.05:
            tags.append("暗曲轻补光泽")
        else:
            tags.append("扁动态免激励")

    # 2. 低频占比 → VBE 增益微调
    vbe_offset = 0.0
    if features.bass_ratio > 0.42:
        excess = min(max((features.bass_ratio - 0.42) / 0.25, 0.0), 1.0)
        vbe_offset = -4.0 * excess * s
        tags.append("低频满降VBE")
    elif features.bass_ratio < 0.20:
        deficit = min(max((0.20 - features.bass_ratio) / 0.15, 0.0), 1.0)
        vbe_offset = 2.5 * deficit * s
        tags.append("低频薄补VBE")

    # 3. 动态余量（Crest）→ 多段压缩干湿比收敛
    mb_scale = 1.0
    if features.crest_db < 9.0:
        flatness = min(max((9.0 - features.crest_db) / 4.5, 0.0), 1.0)
        mb_scale = 1.0 - 0.55 * flatness * s
        tags.append("扁动态降压缩")

    # 4. 原曲声场宽窄 → Widener 宽度微调
    wid_offset = 0.0
    if features.stereo_width > 0.42:
        wide_excess = min(max((features.stereo_width - 0.42) / 0.25, 0.0), 1.0)
        wid_offset = -0.20 * wide_excess * s
        tags.append("宽声场收敛")
    elif features.stereo_width < 0.10:
        wid_offset = 0.08 * s
        tags.append("窄声场微展")

    return AdaptiveTuningOffsets(
        exciter_mix_scale=round(float(min(max(exc_scale, 0.3), 1.2)), 3),
        exciter_drive_scale=round(float(min(max(drive_scale, 0.6), 1.1)), 3),
        vbe_gain_offset_db=round(float(min(max(vbe_offset, -4.0), 2.5)), 2),
        multiband_mix_scale=round(float(min(max(mb_scale, 0.45), 1.0)), 3),
        widener_width_offset=round(float(min(max(wid_offset, -0.20), 0.10)), 3),
        summary=" / ".join(tags) if tags else "均衡原味",
    )
