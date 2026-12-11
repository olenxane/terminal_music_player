"""ISO 226 等响度动态补偿（Adaptive Loudness Compensation）。

根据当前播放音量（相对参考满幅的衰减量），在小音量时自动温和提升
低频（Low Shelf 90Hz）与高频（High Shelf 9kHz），解决小音量干瘪、
大音量轰头的问题；音量接近满幅时补偿平滑归零。

内部采用块内双缓冲 Crossfade，音量变化时零爆音。
"""
from __future__ import annotations
import numpy as np
from scipy.signal import sosfilt

from .equalizer import _low_shelf_sos, _high_shelf_sos


class AdaptiveLoudness:
    """音量联动 ISO 226 等响度动态补偿器。"""

    def __init__(self, fs: int, channels: int = 2,
                 ref_volume: float = 0.85,
                 max_bass_db: float = 7.5,
                 max_treble_db: float = 3.0,
                 bass_hz: float = 90.0,
                 treble_hz: float = 9000.0):
        self.fs = int(fs)
        self.channels = int(channels)
        self.enabled = True
        self.ref_volume = float(min(max(ref_volume, 0.2), 1.0))
        self.max_bass_db = float(min(max(max_bass_db, 0.0), 12.0))
        self.max_treble_db = float(min(max(max_treble_db, 0.0), 6.0))
        self.bass_hz = float(bass_hz)
        self.treble_hz = float(treble_hz)

        self._volume = self.ref_volume
        self._cur_bass_db = 0.0
        self._cur_treble_db = 0.0
        self._sos = None
        self._prev_sos = None
        self._zi = [np.zeros((0, 2), dtype=np.float64) for _ in range(self.channels)]
        self._prev_zi = None
        self._xfade_total = max(1, int(round(self.fs * 0.020)))
        self._xfade_pos = 0

    def set_volume(self, volume: float):
        """更新当前播放音量（0.0~2.0），按 ISO 226 近似曲线计算目标低/高频补偿。"""
        v = float(max(volume, 1e-4))
        self._volume = v
        if v >= self.ref_volume:
            target_bass = 0.0
            target_treble = 0.0
        else:
            # 相对参考音量的衰减 dB（正值，最大按 30dB 映射）
            atten_db = min(30.0, 20.0 * np.log10(self.ref_volume / v))
            ratio = atten_db / 30.0
            target_bass = self.max_bass_db * ratio
            target_treble = self.max_treble_db * ratio

        if abs(target_bass - self._cur_bass_db) < 0.15 and abs(target_treble - self._cur_treble_db) < 0.15:
            return
        self._cur_bass_db = target_bass
        self._cur_treble_db = target_treble
        self._rebuild_filters()

    def _rebuild_filters(self):
        rows = []
        nyq = self.fs / 2.0
        if self._cur_bass_db >= 0.1 and self.bass_hz < nyq:
            rows.append(_low_shelf_sos(self.bass_hz, self._cur_bass_db, 0.707, self.fs))
        if self._cur_treble_db >= 0.1 and self.treble_hz < nyq:
            rows.append(_high_shelf_sos(self.treble_hz, self._cur_treble_db, 0.707, self.fs))
        new_sos = np.vstack(rows) if rows else None

        self._prev_sos = self._sos
        self._prev_zi = self._zi
        self._xfade_pos = 0
        self._sos = new_sos
        n_sec = 0 if new_sos is None else new_sos.shape[0]
        self._zi = [np.zeros((n_sec, 2), dtype=np.float64) for _ in range(self.channels)]

    def _apply_sos(self, inp: np.ndarray, sos, zi_list):
        if sos is None:
            return inp.copy()
        out = inp.copy()
        n_ch = min(out.shape[1], self.channels)
        for ch in range(n_ch):
            out[:, ch], zi_list[ch] = sosfilt(sos, out[:, ch], zi=zi_list[ch])
        return out

    def process(self, data: np.ndarray) -> np.ndarray:
        if not self.enabled:
            return data
        if self._sos is None and self._prev_sos is None:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        inp = data.astype(np.float64, copy=False)
        if single:
            inp = inp.reshape(-1, 1)
        n = inp.shape[0]
        if n == 0:
            return data

        out_new = self._apply_sos(inp, self._sos, self._zi)
        if self._prev_zi is not None and self._xfade_pos < self._xfade_total:
            out_old = self._apply_sos(inp, self._prev_sos, self._prev_zi)
            rem = self._xfade_total - self._xfade_pos
            n_mix = min(n, rem)
            if n_mix > 0:
                t = (np.arange(self._xfade_pos, self._xfade_pos + n_mix, dtype=np.float64) + 1.0) / self._xfade_total
                t = t.reshape(-1, 1)
                out_new[:n_mix] = out_old[:n_mix] * (1.0 - t) + out_new[:n_mix] * t
                self._xfade_pos += n_mix
            if self._xfade_pos >= self._xfade_total:
                self._prev_sos = None
                self._prev_zi = None
                self._xfade_pos = 0

        res = out_new[:, 0] if single else out_new
        return res.astype(in_dtype, copy=False)

    def reset(self):
        n_sec = 0 if self._sos is None else self._sos.shape[0]
        self._zi = [np.zeros((n_sec, 2), dtype=np.float64) for _ in range(self.channels)]
        self._prev_sos = None
        self._prev_zi = None
        self._xfade_pos = 0
