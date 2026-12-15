"""FFT 分段卷积引擎（Uniformly Partitioned Overlap-Save, UPOLS）。

支持加载 1ch（Mono）、2ch（Stereo）、4ch（True Stereo: LL/LR/RL/RR）脉冲响应（IR），
一次性解锁：
- 线性相位 FIR 耳机校准（AutoEq WAV）
- 真实空间卷积混响（音乐厅 / 录音棚 IR）
- 双耳房间脉冲响应（BRIR / HRTF 虚拟音箱）

流式处理：内部维护 FIFO 适配任意输入块长，干声同步延迟对齐，分块与整段结果一致。
"""
from __future__ import annotations
import math
import os
import wave
import numpy as np

try:
    from scipy.io import wavfile as _wavfile
    from scipy.signal import resample_poly as _resample_poly
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


BUILTIN_IR_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "ir"
)


def list_builtin_irs() -> list[tuple[str, str]]:
    """扫描内置 assets/ir 目录下的 WAV 脉冲响应，返回 [(文件名, 相对路径), ...]。"""
    if not os.path.isdir(BUILTIN_IR_DIR):
        return []
    items = []
    for name in sorted(os.listdir(BUILTIN_IR_DIR)):
        if name.lower().endswith(".wav"):
            items.append((name, os.path.join("assets", "ir", name)))
    return items


def resolve_ir_path(path: str) -> str:
    """解析 IR 路径：支持绝对路径、相对项目根目录路径、或直接传内置文件名。"""
    if not path:
        return ""
    if os.path.isfile(path):
        return path
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cand = os.path.join(root, path)
    if os.path.isfile(cand):
        return cand
    cand2 = os.path.join(BUILTIN_IR_DIR, path)
    if os.path.isfile(cand2):
        return cand2
    return path


def _read_wav_float64(path: str) -> tuple[int, np.ndarray]:
    """读取 WAV 文件为 float64 二维数组 (n_frames, n_channels)，范围 [-1, 1]。"""
    if _HAS_SCIPY:
        sr, data = _wavfile.read(path)
        if data.ndim == 1:
            data = data[:, None]
        if data.dtype == np.int16:
            arr = data.astype(np.float64) / 32768.0
        elif data.dtype == np.int32:
            arr = data.astype(np.float64) / 2147483648.0
        elif data.dtype == np.uint8:
            arr = (data.astype(np.float64) - 128.0) / 128.0
        else:
            arr = data.astype(np.float64)
        return int(sr), arr

    with wave.open(path, "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"不支持的 WAV 位深: {sw * 8}bit")
    return int(sr), arr.reshape(-1, nch)


def _resample_ir(ir: np.ndarray, src_fs: int, dst_fs: int) -> np.ndarray:
    """将 IR 从 src_fs 重采样到 dst_fs。"""
    if src_fs == dst_fs or ir.shape[0] == 0:
        return ir
    g = math.gcd(int(src_fs), int(dst_fs))
    up = int(dst_fs) // g
    down = int(src_fs) // g
    if _HAS_SCIPY:
        return _resample_poly(ir, up, down, axis=0).astype(np.float64)
    # 无 scipy 时的线性插值兜底
    n_out = max(1, int(round(ir.shape[0] * dst_fs / src_fs)))
    x_old = np.linspace(0.0, 1.0, ir.shape[0])
    x_new = np.linspace(0.0, 1.0, n_out)
    out = np.empty((n_out, ir.shape[1]), dtype=np.float64)
    for c in range(ir.shape[1]):
        out[:, c] = np.interp(x_new, x_old, ir[:, c])
    return out


class _PartitionedFir:
    """单路 UPOLS 分段卷积器（块长 B，FFT 长度 2B）。"""

    def __init__(self, ir_1d: np.ndarray, block_size: int):
        self.block_size = int(block_size)
        self.fft_size = self.block_size * 2
        n_bins = self.fft_size // 2 + 1

        ir = np.asarray(ir_1d, dtype=np.float64).ravel()
        if ir.size == 0:
            ir = np.array([1.0], dtype=np.float64)
        n_parts = max(1, int(math.ceil(ir.size / self.block_size)))
        padded = np.zeros(n_parts * self.block_size, dtype=np.float64)
        padded[:ir.size] = ir

        self.n_parts = n_parts
        self._H = np.empty((n_parts, n_bins), dtype=np.complex128)
        buf = np.zeros(self.fft_size, dtype=np.float64)
        for p in range(n_parts):
            buf[:self.block_size] = padded[p * self.block_size:(p + 1) * self.block_size]
            buf[self.block_size:] = 0.0
            self._H[p] = np.fft.rfft(buf)

        self.reset()

    def reset(self):
        n_bins = self.fft_size // 2 + 1
        self._fdl = np.zeros((self.n_parts, n_bins), dtype=np.complex128)
        self._fdl_pos = 0
        self._prev_in = np.zeros(self.block_size, dtype=np.float64)

    def process_block(self, x_block: np.ndarray) -> np.ndarray:
        """处理恰好 block_size 长度的 1D float64 块，返回同长度输出。"""
        B = self.block_size
        fft_in = np.empty(self.fft_size, dtype=np.float64)
        fft_in[:B] = self._prev_in
        fft_in[B:] = x_block
        self._prev_in = x_block.copy()

        X = np.fft.rfft(fft_in)
        self._fdl[self._fdl_pos] = X

        # 频域延迟线乘加
        Y = np.zeros_like(X)
        idx = self._fdl_pos
        for p in range(self.n_parts):
            Y += self._fdl[idx] * self._H[p]
            idx -= 1
            if idx < 0:
                idx = self.n_parts - 1

        self._fdl_pos = (self._fdl_pos + 1) % self.n_parts
        y_full = np.fft.irfft(Y, n=self.fft_size)
        return y_full[B:]


class Convolver:
    """立体声 FFT 分段卷积引擎（支持 1ch / 2ch / 4ch True Stereo IR）。"""

    def __init__(self, fs: int, channels: int = 2,
                 ir_path: str = "",
                 mix: float = 1.0,
                 gain_db: float = 0.0,
                 auto_normalize: bool = True,
                 block_size: int = 1024):
        self.fs = int(fs)
        self.channels = int(channels)
        self.enabled = True
        self.mix = float(min(max(mix, 0.0), 1.0))
        self._cur_mix = self.mix
        self.gain_db = float(min(max(gain_db, -24.0), 24.0))
        self.auto_normalize = bool(auto_normalize)
        self.block_size = int(block_size) if block_size >= 64 else 1024
        self.ir_path = ""
        self.ir_channels = 0
        self.ir_length = 0

        self._firs: dict[str, _PartitionedFir] = {}
        self._in_fifo = np.zeros((0, 2), dtype=np.float64)
        self._out_fifo = np.zeros((0, 2), dtype=np.float64)
        self._dry_fifo = np.zeros((0, 2), dtype=np.float64)

        if ir_path:
            self.load_ir_file(ir_path)

    def load_ir_file(self, path: str) -> bool:
        """从 WAV 文件加载脉冲响应（自动识别内置 assets/ir 目录）。失败返回 False 且保持旁路。"""
        resolved = resolve_ir_path(path)
        if not resolved or not os.path.isfile(resolved):
            self._clear_ir()
            return False
        sr, data = _read_wav_float64(resolved)
        self.ir_path = resolved
        self.load_ir_array(data, ir_fs=sr)
        return True

    def load_ir_array(self, ir: np.ndarray, ir_fs: int | None = None):
        """从内存数组加载脉冲响应（shape 为 (n,) 或 (n, 1|2|4)）。"""
        arr = np.asarray(ir, dtype=np.float64)
        if arr.ndim == 1:
            arr = arr[:, None]
        if arr.shape[0] == 0:
            self._clear_ir()
            return
        if ir_fs is not None and int(ir_fs) > 0 and int(ir_fs) != self.fs:
            arr = _resample_ir(arr, int(ir_fs), self.fs)

        nch = arr.shape[1]
        if nch not in (1, 2, 4):
            arr = arr[:, :2]
            nch = arr.shape[1]

        # 能量与频域峰值联合归一化（防止长混响 IR 造成响度剧变或频域过载削波）
        if self.auto_normalize:
            if nch == 4:
                # True Stereo：左路总能量 = ||LL||^2 + ||RL||^2，右路 = ||LR||^2 + ||RR||^2
                e_l = float(np.sum(arr[:, 0] ** 2) + np.sum(arr[:, 2] ** 2))
                e_r = float(np.sum(arr[:, 1] ** 2) + np.sum(arr[:, 3] ** 2))
                e_norm = math.sqrt(max(e_l, e_r, 1e-18))
                # 检查频域响应峰值，防止窄带共振峰导致局部严重过载
                n_fft = 1 << max(10, (arr.shape[0] - 1).bit_length())
                h_ll = np.abs(np.fft.rfft(arr[:, 0], n=n_fft))
                h_lr = np.abs(np.fft.rfft(arr[:, 1], n=n_fft))
                h_rl = np.abs(np.fft.rfft(arr[:, 2], n=n_fft))
                h_rr = np.abs(np.fft.rfft(arr[:, 3], n=n_fft))
                peak_mag = float(max(np.max(h_ll + h_rl), np.max(h_lr + h_rr), 1e-18))
                # 混响 IR 允许有限峰均比（+6 dB），超出部分压回以留足动态余量
                norm = max(e_norm, peak_mag * 0.5)
            else:
                e_max = float(np.max(np.sum(arr ** 2, axis=0)))
                e_norm = math.sqrt(max(e_max, 1e-18))
                n_fft = 1 << max(10, (arr.shape[0] - 1).bit_length())
                peak_mag = float(max(np.max(np.abs(np.fft.rfft(arr, n=n_fft, axis=0))), 1e-18))
                norm = max(e_norm, peak_mag * 0.5)
            arr = arr / norm

        gain_lin = 10.0 ** (self.gain_db / 20.0)
        if gain_lin != 1.0:
            arr = arr * gain_lin

        self.ir_channels = nch
        self.ir_length = arr.shape[0]
        B = self.block_size
        if nch == 1:
            self._firs = {
                "ll": _PartitionedFir(arr[:, 0], B),
                "rr": _PartitionedFir(arr[:, 0], B),
            }
        elif nch == 2:
            self._firs = {
                "ll": _PartitionedFir(arr[:, 0], B),
                "rr": _PartitionedFir(arr[:, 1], B),
            }
        else:
            # 4ch True Stereo: [LL, LR, RL, RR]
            self._firs = {
                "ll": _PartitionedFir(arr[:, 0], B),
                "lr": _PartitionedFir(arr[:, 1], B),
                "rl": _PartitionedFir(arr[:, 2], B),
                "rr": _PartitionedFir(arr[:, 3], B),
            }
        self.reset()

    def _clear_ir(self):
        self._firs = {}
        self.ir_channels = 0
        self.ir_length = 0
        self.reset()

    def reset(self):
        """清空频域延迟线与 FIFO 状态（seek / 换曲时调用）。"""
        for fir in self._firs.values():
            fir.reset()
        self._in_fifo = np.zeros((0, 2), dtype=np.float64)
        # 预填恰好 block_size 帧零，保证任意输入块长下固定延迟恒为 block_size 帧
        self._out_fifo = np.zeros((self.block_size, 2), dtype=np.float64)
        self._dry_fifo = np.zeros((self.block_size, 2), dtype=np.float64)
        self._cur_mix = float(min(max(self.mix, 0.0), 1.0))

    def _convolve_one_block(self, blk: np.ndarray) -> np.ndarray:
        """对恰好 block_size 帧的立体声块做卷积。"""
        l_in = blk[:, 0]
        r_in = blk[:, 1]
        out = np.empty_like(blk)
        if self.ir_channels == 4:
            out[:, 0] = self._firs["ll"].process_block(l_in) + self._firs["rl"].process_block(r_in)
            out[:, 1] = self._firs["lr"].process_block(l_in) + self._firs["rr"].process_block(r_in)
        else:
            out[:, 0] = self._firs["ll"].process_block(l_in)
            out[:, 1] = self._firs["rr"].process_block(r_in)
        return out

    def process(self, data: np.ndarray) -> np.ndarray:
        """流式处理音频块。未加载 IR 或未启用时直通。"""
        if not self.enabled or not self._firs:
            return data
        if data.shape[0] == 0:
            return data

        target_mix = float(min(max(self.mix, 0.0), 1.0))
        if target_mix <= 0.0 and self._cur_mix <= 0.0:
            return data

        in_dtype = data.dtype
        single = data.ndim == 1
        inp = data.astype(np.float64, copy=False)
        if single:
            inp = np.stack([inp, inp], axis=1)
        elif inp.shape[1] == 1:
            inp = np.repeat(inp, 2, axis=1)
        elif inp.shape[1] > 2:
            inp = inp[:, :2]

        n = inp.shape[0]
        B = self.block_size

        # 凑齐 B 帧执行一次 FFT 分段卷积，干声同步走 _dry_fifo 保证相位对齐
        self._in_fifo = np.vstack([self._in_fifo, inp])
        self._dry_fifo = np.vstack([self._dry_fifo, inp])

        while self._in_fifo.shape[0] >= B:
            blk = self._in_fifo[:B]
            self._in_fifo = self._in_fifo[B:]
            wet_blk = self._convolve_one_block(blk)
            self._out_fifo = np.vstack([self._out_fifo, wet_blk])

        # 首帧尚未凑满 B 帧时，前段以静音填充（总固定延迟 = B 帧）
        if self._out_fifo.shape[0] < n:
            pad = n - self._out_fifo.shape[0]
            self._out_fifo = np.vstack([np.zeros((pad, 2), dtype=np.float64), self._out_fifo])
            self._dry_fifo = np.vstack([np.zeros((pad, 2), dtype=np.float64), self._dry_fifo])

        wet = self._out_fifo[:n]
        self._out_fifo = self._out_fifo[n:]
        dry = self._dry_fifo[:n]
        self._dry_fifo = self._dry_fifo[n:]

        if abs(target_mix - self._cur_mix) > 1e-6:
            m_curve = np.linspace(self._cur_mix, target_mix, n, dtype=np.float64).reshape(-1, 1)
        else:
            m_curve = target_mix
        self._cur_mix = target_mix

        out = dry * (1.0 - m_curve) + wet * m_curve
        if single:
            return out[:, 0].astype(in_dtype, copy=False)
        if data.ndim == 2 and data.shape[1] == 1:
            return out[:, :1].astype(in_dtype, copy=False)
        return out.astype(in_dtype, copy=False)
