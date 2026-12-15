"""播放引擎：基于 ffmpeg 流式解码 + sounddevice 输出。

管线架构（v2）：
    ffmpeg 子进程 → 解码线程（读块 → DSP 链 → 环形缓冲）→ 音频回调（只做拷贝+音量）

DSP 链顺序由 dsp.chain 配置决定（每级可独立关闭），默认：
    EQ → VBE虚拟低音 → 激励器 → 声场展宽 → LUFS响度补偿 → 前瞻限幅
响度/电平匹配增益以块内线性斜坡过渡，避免中途音量跳变。
解码线程持有所有可能阻塞的操作（网络流读取、DSP 计算），
音频回调仅从环形缓冲拷贝数据，欠载时输出静音并计数。

可选增强（均由配置开关控制，默认关闭不影响原行为）：
- output.samplerate_mode=device：解码侧重采样到设备混音率（soxr），
  Windows 共享模式混音器直通，避免系统二次 SRC，且不影响其他应用播放；
- output.exclusive：WASAPI 独占（绕过系统混音器，期间其他应用无法发声），
  打开失败自动回退共享模式并记录原因；output.device 按名称子串选设备；
- playback.gapless：曲尾预启动下一首解码并无缝衔接（预热的边界帧号通过
  环形缓冲的累计读写序号跟踪，跨界瞬间触发 on_track_boundary 回调）。
"""
from __future__ import annotations
import math
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Callable, TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    import sounddevice as sd_type

try:
    import sounddevice as sd
except ImportError:
    sd = None

from .equalizer import Equalizer
from .spectrum import SpectrumAnalyzer
from .ffmpeg_decoder import FFmpegAudioFile, ffmpeg_available, probe_audio_info
from .logging_utils import log_warning
from . import notice

from collections import deque


def probe_exclusive(device_name: str = "") -> tuple[bool, str]:
    """静音打开一次 WASAPI 独占流，返回 (是否成功, 说明)；供配置工具"测试独占"。

    不出声、不依赖播放器实例：按名称子串在 WASAPI 下选设备（空=WASAPI 默认设备），
    依次尝试 48k/44.1k 等常见采样率，立即关闭。
    """
    if sd is None:
        return False, "缺少 sounddevice"
    try:
        apis = sd.query_hostapis()
        devs = sd.query_devices()
    except Exception as e:
        return False, f"枚举音频设备失败: {e}"
    api = next((a for a in apis if "WASAPI" in a["name"]), None)
    if api is None:
        return False, "系统没有 WASAPI（仅 Windows 支持独占）"
    name = (device_name or "").strip().lower()
    if name:
        idx = next((i for i in api["devices"]
                    if devs[i]["max_output_channels"] > 0
                    and name in devs[i]["name"].lower()), None)
        if idx is None:
            return False, f"未找到名称包含「{device_name}」的 WASAPI 输出设备"
    else:
        idx = int(api.get("default_output_device", -1))
        if idx < 0:
            return False, "没有可用的 WASAPI 默认输出设备"
    dev_name = devs[idx]["name"]
    last_err = ""
    for rate in (int(devs[idx]["default_samplerate"] or 0), 48000, 44100,
                 96000, 88200, 192000):
        if rate <= 0:
            continue
        stream = None
        try:
            stream = sd.OutputStream(
                device=idx, samplerate=rate, channels=2, dtype="float32",
                callback=lambda outdata, f, t, s: outdata.fill(0),
                extra_settings=sd.WasapiSettings(exclusive=True))
            stream.start()
            return True, f"独占可用：{dev_name}，{rate} Hz"
        except Exception as e:
            last_err = str(e)
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
    hint = "；请在 Windows 声音设置 → 该设备属性 → 高级，勾选“允许应用程序独占控制该设备”"
    if "-9997" in last_err or "nvalid sample rate" in last_err:
        return False, f"{dev_name} 不接受独占{hint}"
    return False, f"{dev_name} 独占失败: {last_err[:80]}（设备可能被其他程序独占）"


@dataclass
class EqSpec:
    """EQ 完整规格（AutoEq 导入时的频点/类型/前级增益；常规路径三者为空/0）"""
    center_hz: Optional[list] = None
    band_types: Optional[list] = None
    preamp_db: float = 0.0

# ---- 可选 DSP 模块（缺失/不可用不影响主播放链路） ----
try:
    from .loudness import LoudnessAnalyzer
    _HAS_LOUDNESS = True
except ImportError:
    _HAS_LOUDNESS = False

try:
    from .vbe import VirtualBassEnhancer
    _HAS_VBE = True
except ImportError:
    _HAS_VBE = False

try:
    from .limiter import SoftLimiter
    _HAS_LIMITER = True
except ImportError:
    _HAS_LIMITER = False

try:
    from .exciter import Exciter
    _HAS_EXCITER = True
except ImportError:
    _HAS_EXCITER = False

try:
    from .stereo_widener import StereoWidener
    _HAS_WIDENER = True
except ImportError:
    _HAS_WIDENER = False

try:
    from .crossfeed import Crossfeed
    _HAS_CROSSFEED = True
except ImportError:
    _HAS_CROSSFEED = False

try:
    from .adaptive_loudness import AdaptiveLoudness
    _HAS_ADAPTIVE_LOUDNESS = True
except ImportError:
    _HAS_ADAPTIVE_LOUDNESS = False

try:
    from .convolver import Convolver
    _HAS_CONVOLVER = True
except ImportError:
    _HAS_CONVOLVER = False

try:
    from .multiband import MultibandDynamics
    _HAS_MULTIBAND = True
except ImportError:
    _HAS_MULTIBAND = False

try:
    from .dynamic_eq import DynamicEQ
    _HAS_DYNAMIC_EQ = True
except ImportError:
    _HAS_DYNAMIC_EQ = False

try:
    from .transient_shaper import TransientShaper
    _HAS_TRANSIENT = True
except ImportError:
    _HAS_TRANSIENT = False

try:
    from .sbr import SpectralBandReplicator
    _HAS_SBR = True
except ImportError:
    _HAS_SBR = False


class PlayState(Enum):
    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"

_DEFAULT_CLIP_KNEE = float(10 ** (-0.5 / 20.0))


def _soft_clip_inplace(out: np.ndarray, knee: float = _DEFAULT_CLIP_KNEE) -> int:
    """软削波（就地）：|x| ≤ knee 逐样本不变，之上指数渐近饱和趋近 ±1。

    返回进入饱和段的样本数，用于输出保护统计；未越限时一次全块比较即返回。
    """
    knee = float(np.clip(knee, 0.5, 0.999))
    mx = float(np.max(np.abs(out))) if out.size else 0.0
    if mx <= knee:
        return 0
    a = np.abs(out)
    over = a > knee
    count = int(np.count_nonzero(over))
    if count == 0:
        return 0
    x = out[over]
    ax = a[over]
    span = 1.0 - knee
    sat = 1.0 - span * np.exp(-(ax - knee) / span)
    out[over] = np.sign(x) * sat
    return count


class _RingBuffer:
    """预分配环形缓冲（float32），解码线程写、音频回调读，Lock 保护。

    write() 由解码线程在确认空间足够后调用（阻塞策略在线程侧实现），
    read() 只取现有数据、绝不等待，保证回调不阻塞。
    """

    def __init__(self, capacity: int, channels: int):
        self._buf = np.zeros((capacity, channels), dtype=np.float32)
        self._cap = capacity
        self._w = 0
        self._r = 0
        self.count = 0
        self.total_written = 0
        self.total_read = 0

    @property
    def available(self) -> int:
        return self.count

    @property
    def free(self) -> int:
        return self._cap - self.count

    def write(self, block: np.ndarray) -> None:
        n = min(block.shape[0], self.free)  # 越界保护：绝不覆盖未读数据
        if n <= 0:
            return
        end = self._w + n
        if end <= self._cap:
            self._buf[self._w:end] = block
        else:
            first = self._cap - self._w
            self._buf[self._w:] = block[:first]
            self._buf[:n - first] = block[first:]
        self._w = (self._w + n) % self._cap
        self.count += n
        self.total_written += n

    def read(self, frames: int) -> np.ndarray:
        """读取至多 frames 帧（跨环绕段自动拼接），不足时返回全部剩余"""
        n = min(frames, self.count)
        if n <= 0:
            return np.zeros((0, self._buf.shape[1]), dtype=np.float32)
        out = np.empty((n, self._buf.shape[1]), dtype=np.float32)
        end = self._r + n
        if end <= self._cap:
            out[:] = self._buf[self._r:end]
        else:
            first = self._cap - self._r
            out[:first] = self._buf[self._r:]
            out[first:] = self._buf[:n - first]
        self._r = (self._r + n) % self._cap
        self.count -= n
        self.total_read += n
        return out

    def clear(self) -> None:
        self._r = 0
        self._w = 0
        self.count = 0
        self.total_written = 0
        self.total_read = 0

    def fade_out_truncate(self, frames: int) -> None:
        """未读存量只保留前 frames 帧并乘以 1→0 线性淡出斜坡，其余丢弃"""
        n = min(frames, self.count)
        if n <= 0:
            self.count = 0
            self._w = self._r
            return
        ramp = np.linspace(1.0, 0.0, n, dtype=np.float32)[:, np.newaxis]
        # 未读区从读指针开始（环绕分两段处理）
        if self._r + n <= self._cap:
            self._buf[self._r:self._r + n] *= ramp
        else:
            first = self._cap - self._r
            self._buf[self._r:] *= ramp[:first]
            self._buf[:n - first] *= ramp[first:]
        # 丢弃超出部分：收缩有效计数，写指针对齐到截断后的末尾
        self.count = n
        self._w = (self._r + n) % self._cap


class Player:
    # 解码线程每次读取的帧数（约 93ms @44.1kHz，兼顾 DSP 向量化效率与延迟）
    _DECODE_CHUNK = 4096
    # 环形缓冲时长（秒）：1 秒的余量足以吸收 UI/网络造成的短暂 GIL 争抢
    _RING_SECONDS = 1.0

    def __init__(self, spectrum: SpectrumAnalyzer, block_size: int = 1024,
                 volume: float = 0.8, on_track_end: Optional[Callable] = None,
                 dsp_config=None, output_config=None, gapless: bool = False,
                 balance: float = 0.0, mono: bool = False,
                 next_provider: Optional[Callable] = None,
                 on_track_boundary: Optional[Callable] = None,
                 loudness_cache=None, fade_ms: int = 150):
        if sd is None:
            raise RuntimeError(
                "缺少音频依赖，请先安装: pip install sounddevice"
            )
        if not ffmpeg_available():
            raise RuntimeError(
                "未找到 ffmpeg，请安装 ffmpeg 或运行 pip install imageio-ffmpeg"
            )
        self.spectrum = spectrum
        self.block_size = block_size
        self.volume = float(np.clip(volume, 0.0, 1.5))
        self.on_track_end = on_track_end

        # DSP 配置（各模块可独立开关，顺序由 chain 决定）
        self.dsp_config = dsp_config
        self.loudness_enabled = bool(dsp_config and dsp_config.loudness.enabled)
        self.vbe_enabled = bool(dsp_config and dsp_config.vbe.enabled)
        self.limiter_enabled = bool(dsp_config and dsp_config.limiter.enabled)
        self.exciter_enabled = bool(dsp_config and dsp_config.exciter.enabled)
        self.multiband_enabled = bool(dsp_config and getattr(dsp_config, "multiband", None) and dsp_config.multiband.enabled)
        self.sbr_enabled = bool(dsp_config and getattr(dsp_config, "sbr", None) and dsp_config.sbr.enabled)
        self.dynamic_eq_enabled = bool(dsp_config and getattr(dsp_config, "dynamic_eq", None) and dsp_config.dynamic_eq.enabled)
        self.transient_enabled = bool(dsp_config and getattr(dsp_config, "transient", None) and dsp_config.transient.enabled)
        self.widener_enabled = bool(dsp_config and dsp_config.widener.enabled)
        self.convolver_enabled = bool(dsp_config and getattr(dsp_config, "convolver", None) and dsp_config.convolver.enabled)
        self.crossfeed_enabled = bool(dsp_config and getattr(dsp_config, "crossfeed", None) and dsp_config.crossfeed.enabled)
        self.adaptive_loudness_enabled = bool(
            dsp_config and getattr(dsp_config, "adaptive_loudness", None) and dsp_config.adaptive_loudness.enabled
        )
        self.loudness_target_lufs = -16.0
        if dsp_config:
            self.loudness_target_lufs = dsp_config.loudness.target_lufs
        # 链尾软削波直通区与限幅器基础阈值（音量感知缩放前的原始值）
        self._clip_knee = _DEFAULT_CLIP_KNEE
        self._lim_base_threshold = _DEFAULT_CLIP_KNEE
        self._update_clip_knee()

        # 输出链路配置（共享模式下的采样率策略/重采样器）
        self.output_config = output_config
        self._resampler_name = getattr(output_config, "resampler", "swr") or "swr"
        self._device_rate_override = int(getattr(output_config, "device_rate", 0) or 0)
        self._device_rate_mode = (getattr(output_config, "samplerate_mode", "auto")
                                  == "device")
        self._target_rate = 0          # >0 时解码侧重采样到该率（device 模式）
        self._detected_rate = 0        # 探测到的设备混音率（0=未知）
        # 实际生效的输出模式（打开流后写入）：shared / exclusive；
        # 独占失败回退共享时 _exclusive_error 记录原因供 UI 显示
        self._output_mode = "shared"
        self._output_device_name = ""
        self._exclusive_error = ""
        self._device_missing = ""      # 最近一次解析时配置了名称却没匹配到的设备名
        # 声道控制（回调末端应用，不参与 DSP 链测量）
        self.set_balance(balance)
        self._mono_mix = bool(mono)
        # gapless：曲尾预启动下一首解码
        self.gapless_enabled = bool(gapless)
        self.next_provider = next_provider
        self.on_track_boundary = on_track_boundary
        # 响度结果缓存：同文件再次播放增益即时生效（消除起播延迟）
        self.loudness_cache = loudness_cache
        self._content_features_cache: dict = {}  # path -> AudioContentFeatures
        self._last_auto_tune_summary: str = ""

        self.state = PlayState.STOPPED
        self.equalizer: Optional[Equalizer] = None
        self.vbe = None
        self.limiter = None
        self.exciter = None
        self.multiband = None
        self.sbr = None
        self.dynamic_eq = None
        self.transient = None
        self.widener = None
        self.convolver = None
        self.crossfeed = None
        self.adaptive_loudness = None
        self._file: Optional[FFmpegAudioFile] = None
        self._stream: Optional["sd_type.OutputStream"] = None
        self._lock = threading.Lock()
        self._frames_played = 0
        self._frames_listened = 0
        self._samplerate = 44100
        self._channels = 2
        self._duration_frames = 0
        self._path = ""
        self._headers = None
        self._eq_bands = None
        self._eq_q = None
        self._eof_notified = False
        self._seek_target: Optional[int] = None

        self._fade_ms = max(10, int(fade_ms))
        self._gate = 1.0                  # 门控当前增益（回调写）
        self._vol_applied = float(np.clip(volume, 0.0, 1.5))  # 音量斜坡当前值
        self._engine_state = PlayState.STOPPED
        self._engine_fadeout = False      # 用户已暂停、引擎淡出进行中
        self._engine_draining = False     # stop 后存量淡出排空中（流延迟关闭）

        # gapless 预热状态（解码线程写、回调读；主线程 load/stop 时复位）
        self._preloaded_path: Optional[str] = None  # 已预热的下一首路径
        self._boundary_write: Optional[int] = None  # 边界帧号（环形缓冲写入坐标）
        self._boundary_fired = False                # 播放是否已跨过边界
        self._pos_boundary: int = 0                 # 边界点在播放帧坐标下的位置
        self._listened_boundary: int = 0            # 边界点在已听帧坐标下的位置
        self._prev_path: str = ""                   # 上一曲路径（边界回调用）
        self._prev_duration_sec: float = 0.0        # 上一曲时长（边界回调用）
        self._prev_total_frames: int = 0            # 上一曲总帧数（段内 seek 校正边界用）
        self._frames_written_file: int = 0          # 当前文件在写入坐标下的位置（seek/切换时同步）
        self._gapless_failed = False                # 本次会话预热已失败，不再重试

        # 解码线程 / 环形缓冲
        self._ring: Optional[_RingBuffer] = None
        self._decode_thread: Optional[threading.Thread] = None
        self._decode_running = False
        self._decode_session = 0  # 会话号：旧线程发现过期后自行退出，避免双写
        self._decode_wake = threading.Event()
        self._decode_done = False
        self.underruns = 0
        self._dsp_process_errors = 0  # DSP 单级处理失败计数（跳过该级直通）
        self._dsp_stats = {}          # chain 各级能量/峰值统计（按当前播放段累计）
        self.softclip_samples = 0     # 链尾软削波保护实际介入样本数
        # 播放会话代数：stop()/load() 递增；跨界回调 spawn 时捕获，
        # app 端校验失配则放弃簿记（防手动切曲与自动换曲双路径竞态）
        self._playback_generation = 0

        # EQ 规格（AutoEq 频点/类型/前级增益；离线分析副本与热重载共用）
        self._eq_center = None
        self._eq_types = None
        self._eq_preamp = 0.0

        # 响度/电平匹配增益（线性，预处理 worker 写、解码线程读；GIL 下原子）
        self.loudness_gain_db = 0.0
        self._loudness_gain_linear = 1.0
        self._current_gain = 1.0
        self._loudness_generation = 0
        # 统一预处理管线：单 worker 串行测量。队列元素
        self._pp_queue: deque = deque()
        self._pp_cv = threading.Condition()
        self._pp_worker_thread: Optional[threading.Thread] = None
        self._pp_stop = False
        self._pp_cancel_cur: Optional[threading.Event] = None  # 在测任务的取消事件
        self._pp_cur_task: Optional[list] = None               # 在测任务（共享 list，可在测升级）
        self._pp_cur_path: Optional[str] = None                # 在测任务路径
        self._pp_cur_prio: int = -1                            # 在测任务优先级(-1=空闲)

    # ---------- 属性 ----------
    @property
    def position_sec(self) -> float:
        f = self._frames_played
        b = self._pos_boundary
        if b:
            f = max(0, f - b)
        return f / self._samplerate if self._samplerate else 0.0

    @property
    def listened_sec(self) -> float:
        """实际已听秒数：仅正常播放时递增，不含 seek 跳变（统计30秒判定用）"""
        f = self._frames_listened
        b = self._listened_boundary
        if b:
            f = max(0, f - b)
        return f / self._samplerate if self._samplerate else 0.0

    @property
    def duration_sec(self) -> float:
        if (self._boundary_write is not None and not self._boundary_fired
                and self._prev_duration_sec > 0):
            return self._prev_duration_sec
        return self._duration_frames / self._samplerate if self._samplerate else 0.0

    @property
    def path(self) -> str:
        return self._path

    # ---------- 加载/控制 ----------
    def _exclusive_wanted(self) -> bool:
        return bool(getattr(self.output_config, "exclusive", False))

    def _resolve_output_device(self, exclusive: bool) -> Optional[int]:
        """按配置解析输出设备索引；None=使用 PortAudio 默认设备。

        独占只能走 WASAPI：未指定名称时取 WASAPI 的默认输出设备；
        共享模式指定名称时优先在默认 hostapi 下匹配（MME 名称会被截断，
        故用不区分大小写的子串匹配）。
        """
        name = (getattr(self.output_config, "device", "") or "").strip().lower()
        if not name and not exclusive:
            return None
        try:
            apis = sd.query_hostapis()
            devs = sd.query_devices()
            default_api = int(sd.query_devices(kind="output")["hostapi"])
        except Exception:
            return None
        wasapi = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
        if exclusive:
            if wasapi is None:
                return None
            order = [wasapi]
        else:
            order = [default_api] + [i for i in range(len(apis)) if i != default_api]
        for api in order:
            if not name:
                idx = int(apis[api].get("default_output_device", -1))
                return idx if idx >= 0 else None
            for idx in apis[api]["devices"]:
                d = devs[idx]
                if d["max_output_channels"] > 0 and name in d["name"].lower():
                    return int(idx)
        if name:
            self._device_missing = name
        return None

    def _exclusive_settings(self):
        return sd.WasapiSettings(exclusive=True)

    def _detect_target_rate(self, source_rate: int = 0):
        """确定解码输出目标采样率。

        - 共享 auto 模式：返回 0（跟随源采样率）
        - 共享 device 模式：返回设备混音率（避免系统混音器二次 SRC）
        - WASAPI 独占模式：优先直接跟随 source_rate（源码直通，零 SRC）；
          若设备不支持源采样率，则按同族整数倍优先回退（44.1k 族 vs 48k 族）。
        """
        self._target_rate = 0
        exclusive = self._exclusive_wanted()
        if not self._device_rate_mode and not exclusive:
            return
        if self._device_rate_override > 0:
            self._target_rate = self._device_rate_override
            return
        if not exclusive and self._detected_rate:
            self._target_rate = self._detected_rate
            return
        try:
            dev_idx = self._resolve_output_device(exclusive)
            dev = (sd.query_devices(dev_idx) if dev_idx is not None
                   else sd.query_devices(kind="output"))
            default_rate = int(dev.get("default_samplerate") or 0)
            if exclusive and dev_idx is not None:
                # 独占优先尝试跟随源采样率；失败再按同族整数倍回退
                cands = []
                if source_rate > 0:
                    cands.append(source_rate)
                    if source_rate % 44100 == 0:
                        family = [44100, 88200, 176400, 48000, 96000, 192000]
                    elif source_rate % 48000 == 0:
                        family = [48000, 96000, 192000, 44100, 88200, 176400]
                    else:
                        family = [default_rate, 48000, 44100, 96000, 88200, 192000, 176400]
                    for r in family:
                        if r > 0 and r not in cands:
                            cands.append(r)
                else:
                    for r in (default_rate, 48000, 44100, 96000, 88200, 192000, 176400):
                        if r > 0 and r not in cands:
                            cands.append(r)
                for cand in cands:
                    try:
                        sd.check_output_settings(
                            device=dev_idx, channels=2, dtype="float32",
                            samplerate=cand, extra_settings=self._exclusive_settings())
                        # 命中源采样率则保持 target_rate=0（直通零重采样）
                        self._target_rate = 0 if (source_rate > 0 and cand == source_rate) else cand
                        return
                    except Exception:
                        continue
            if default_rate > 0:
                self._detected_rate = default_rate
                self._target_rate = default_rate
        except Exception:
            pass  # 探测失败：回退跟随源采样率

    def load(self, path: str, eq_bands=None, q_values=None, headers=None,
             eq_spec: Optional[EqSpec] = None):
        source_rate = 0
        if self._exclusive_wanted() and self._device_rate_override <= 0:
            try:
                from .ffmpeg_decoder import probe_audio_info
                info = probe_audio_info(path, headers=headers)
                if info:
                    source_rate = int(info.get("samplerate", 0) or 0)
            except Exception:
                source_rate = 0
        self._detect_target_rate(source_rate=source_rate)
        reuse = (self.gapless_enabled and self._preloaded_path == path
                 and self._file is not None
                 and (self._target_rate == 0
                      or self._file.samplerate == self._target_rate))
        keep_file = None
        if reuse:
            keep_file = self._file
            self._file = None  # 避免被随后的 stop() 关闭
        self.stop()
        if keep_file is not None:
            try:
                keep_file.seek(0)  # 重启解码进程到曲头（预热已消费过一部分数据）
                self._file = keep_file
            except Exception:
                try:
                    keep_file.close()
                except Exception:
                    pass
                keep_file = None
        if self._file is None:
            self._file = FFmpegAudioFile(
                path, headers=headers,
                target_samplerate=self._target_rate,
                resampler=self._resampler_name)
        self._samplerate = self._file.samplerate
        self._channels = self._file.channels
        self._duration_frames = len(self._file)
        self._frames_played = 0
        self._frames_listened = 0
        self._path = path
        self._headers = headers
        self._eq_bands = list(eq_bands) if eq_bands else [0.0] * 10
        self._eq_q = list(q_values) if q_values else None
        self._eq_center = list(eq_spec.center_hz) if eq_spec and eq_spec.center_hz else None
        self._eq_types = list(eq_spec.band_types) if eq_spec and eq_spec.band_types else None
        self._eq_preamp = float(eq_spec.preamp_db) if eq_spec else 0.0
        self._eof_notified = False
        self.underruns = 0
        self.equalizer = Equalizer(fs=self._samplerate,
                                    bands_db=self._eq_bands,
                                    q_values=self._eq_q,
                                    channels=self._channels,
                                    center_hz=self._eq_center,
                                    band_types=self._eq_types,
                                    preamp_db=self._eq_preamp)
        self.spectrum.fs = self._samplerate
        # 复用同构环形缓冲：stop() 的淡出排水可能仍在消费旧对象，
        # 盲目重建会让旧流的回调读到新曲数据（或触发形状错位）
        want_cap = int(self._samplerate * self._RING_SECONDS)
        if (self._ring is None or self._ring._cap != want_cap
                or self._ring._buf.shape[1] != self._channels):
            self._ring = _RingBuffer(want_cap, self._channels)

        # 初始化可选 DSP 模块
        self._init_dsp_modules()

        # 响度补偿：入口内部 RG tag 优先（无收敛滞后），缺失时回退整曲分析
        self._start_loudness_analysis(path, headers=headers)

    def _rg_mode_enabled(self) -> bool:
        return bool(self.dsp_config
                    and getattr(self.dsp_config.loudness, "source", "analysis") == "replaygain")

    def _apply_replaygain_tag(self) -> bool:
        """尝试读取当前文件的 ReplayGain tag 并直接设置补偿增益。

        RG tag 的 0dB 基准（89dB SPL）≈ -18 LUFS；叠加 (target - reference)
        偏置后与实时 LUFS 补偿共用同一目标响度口径。命中返回 True。
        只设置目标增益、不覆写 _current_gain：当前块到目标增益之间由
        _apply_loudness_gain 的块内线性斜坡自然过渡，避免采样级硬跳变。
        钳制 ±24dB 比测量模式（+6/-12）宽：tag 值本身范围有限且无测量
        误差叠加，极端 tag 允许全额修正。
        """
        tag = getattr(self._file, "replaygain_track_db", None)
        if tag is None:
            return False
        if not self.loudness_enabled:
            return False  # 响度补偿关闭时 RG 不生效（与 analysis 门控一致）
        ref = -18.0
        if self.dsp_config:
            ref = float(getattr(self.dsp_config.loudness, "rg_reference_lufs", -18.0))
        offset = self.loudness_target_lufs - ref
        gain_db = float(np.clip(tag + offset, -24.0, 24.0))
        self.loudness_gain_db = gain_db
        self._loudness_gain_linear = float(10 ** (gain_db / 20.0))
        return True

    def _update_clip_knee(self):
        """由配置的限幅器天花板推导软削波直通区与限幅基础阈值。

        限幅器在音量之前、音量最高 1.5：链尾软削波的直通区必须完整覆盖
        限幅器合法输出（threshold），否则"紧急兜底"会对正常响段持续染色。
        限幅关闭时上游信号可能直达满幅，直通区保持同一几何意义不变。
        """
        db = -0.5
        if self.dsp_config is not None:
            db = float(getattr(self.dsp_config.limiter, "threshold_db", -0.5))
        self._lim_base_threshold = float(10 ** (db / 20.0))
        self._clip_knee = float(np.clip(self._lim_base_threshold, 0.5, 0.999))

    def _init_dsp_modules(self):
        """按配置初始化各可选 DSP 模块（模块缺失或关闭则置 None）"""
        self.vbe = None
        self.limiter = None
        self.exciter = None
        self.multiband = None
        self.sbr = None
        self.dynamic_eq = None
        self.transient = None
        self.widener = None
        self.convolver = None
        self.crossfeed = None
        self.adaptive_loudness = None
        self._update_clip_knee()
        cfg = self.dsp_config
        if cfg is None:
            return
        if self.vbe_enabled and _HAS_VBE:
            try:
                self.vbe = VirtualBassEnhancer(
                    fs=self._samplerate, channels=self._channels,
                    gain_db=cfg.vbe.gain_db,
                )
            except Exception:
                self.vbe = None
        if self.limiter_enabled and _HAS_LIMITER:
            try:
                self.limiter = SoftLimiter(
                    fs=self._samplerate,
                    threshold_db=cfg.limiter.threshold_db,
                    release_ms=cfg.limiter.release_ms,
                )
            except Exception:
                self.limiter = None
        if self.exciter_enabled and _HAS_EXCITER:
            try:
                self.exciter = Exciter(
                    fs=self._samplerate, channels=self._channels,
                    freq_hz=cfg.exciter.freq_hz, mix=cfg.exciter.mix,
                    drive=getattr(cfg.exciter, "drive", 2.0),
                )
            except Exception:
                self.exciter = None
        if self.multiband_enabled and _HAS_MULTIBAND:
            try:
                mb_cfg = cfg.multiband
                self.multiband = MultibandDynamics(
                    fs=self._samplerate, channels=self._channels,
                    preset=mb_cfg.preset,
                    low_hz=mb_cfg.low_hz,
                    high_hz=mb_cfg.high_hz,
                    mix=mb_cfg.mix,
                )
            except Exception:
                self.multiband = None
        if self.sbr_enabled and _HAS_SBR:
            try:
                sbr_cfg = cfg.sbr
                self.sbr = SpectralBandReplicator(
                    fs=self._samplerate, channels=self._channels,
                    mix=sbr_cfg.mix,
                    auto_detect=sbr_cfg.auto_detect,
                    manual_cutoff_hz=sbr_cfg.manual_cutoff_hz,
                )
            except Exception:
                self.sbr = None
        if self.dynamic_eq_enabled and _HAS_DYNAMIC_EQ:
            try:
                deq_cfg = cfg.dynamic_eq
                self.dynamic_eq = DynamicEQ(
                    fs=self._samplerate, channels=self._channels,
                    deess_freq_hz=deq_cfg.deess_freq_hz,
                    deess_threshold_db=deq_cfg.deess_threshold_db,
                    deess_max_cut_db=deq_cfg.deess_max_cut_db,
                    bass_punch_db=deq_cfg.bass_punch_db,
                    deess_ratio_threshold_db=getattr(deq_cfg, "deess_ratio_threshold_db", 0.0),
                )
            except Exception:
                self.dynamic_eq = None
        if self.transient_enabled and _HAS_TRANSIENT:
            try:
                trn_cfg = cfg.transient
                self.transient = TransientShaper(
                    fs=self._samplerate, channels=self._channels,
                    attack_db=trn_cfg.attack_db,
                    sustain_db=trn_cfg.sustain_db,
                )
            except Exception:
                self.transient = None
        if self.widener_enabled and _HAS_WIDENER:
            try:
                self.widener = StereoWidener(
                    fs=self._samplerate, channels=self._channels,
                    width=cfg.widener.width,
                    hp_freq_hz=cfg.widener.hp_freq_hz,
                    room_mix=cfg.widener.room_mix,
                    room_predelay_ms=getattr(cfg.widener, "room_predelay_ms", 18.0),
                    room_decay=getattr(cfg.widener, "room_decay", 0.45),
                    room_damping=getattr(cfg.widener, "room_damping", 0.5),
                )
            except Exception:
                self.widener = None
        if self.convolver_enabled and _HAS_CONVOLVER:
            try:
                cv_cfg = cfg.convolver
                self.convolver = Convolver(
                    fs=self._samplerate, channels=self._channels,
                    ir_path=cv_cfg.ir_path,
                    mix=cv_cfg.mix,
                    gain_db=cv_cfg.gain_db,
                    auto_normalize=cv_cfg.auto_normalize,
                    block_size=cv_cfg.block_size,
                )
            except Exception:
                self.convolver = None
        if self.crossfeed_enabled and _HAS_CROSSFEED:
            try:
                cf_cfg = cfg.crossfeed
                self.crossfeed = Crossfeed(
                    fs=self._samplerate, channels=self._channels,
                    fcut_hz=cf_cfg.fcut_hz,
                    feed_db=cf_cfg.feed_db,
                    itd_ms=cf_cfg.itd_ms,
                )
            except Exception:
                self.crossfeed = None
        if self.adaptive_loudness_enabled and _HAS_ADAPTIVE_LOUDNESS:
            try:
                al_cfg = cfg.adaptive_loudness
                self.adaptive_loudness = AdaptiveLoudness(
                    fs=self._samplerate, channels=self._channels,
                    ref_volume=al_cfg.ref_volume,
                    max_bass_db=al_cfg.max_bass_db,
                    max_treble_db=al_cfg.max_treble_db,
                )
                self.adaptive_loudness.set_volume(self.volume)
            except Exception:
                self.adaptive_loudness = None

    def apply_dsp_config(self, dsp_config, eq_bands=None, q_values=None,
                         eq_spec: Optional[EqSpec] = None):
        """热重载入口：替换 DSP 配置、重建模块、按新 chain 生效并重新分析电平"""
        self.dsp_config = dsp_config
        self.loudness_enabled = bool(dsp_config.loudness.enabled)
        self.vbe_enabled = bool(dsp_config.vbe.enabled)
        self.limiter_enabled = bool(dsp_config.limiter.enabled)
        self.exciter_enabled = bool(dsp_config.exciter.enabled)
        self.multiband_enabled = bool(getattr(dsp_config, "multiband", None) and dsp_config.multiband.enabled)
        self.sbr_enabled = bool(getattr(dsp_config, "sbr", None) and dsp_config.sbr.enabled)
        self.dynamic_eq_enabled = bool(getattr(dsp_config, "dynamic_eq", None) and dsp_config.dynamic_eq.enabled)
        self.transient_enabled = bool(getattr(dsp_config, "transient", None) and dsp_config.transient.enabled)
        self.widener_enabled = bool(dsp_config.widener.enabled)
        self.convolver_enabled = bool(getattr(dsp_config, "convolver", None) and dsp_config.convolver.enabled)
        self.crossfeed_enabled = bool(getattr(dsp_config, "crossfeed", None) and dsp_config.crossfeed.enabled)
        self.adaptive_loudness_enabled = bool(
            getattr(dsp_config, "adaptive_loudness", None) and dsp_config.adaptive_loudness.enabled
        )
        self.loudness_target_lufs = dsp_config.loudness.target_lufs
        if eq_bands is not None and self.equalizer is not None:
            # 构建全新实例后单引用原子替换：解码线程读到的 self.equalizer
            # 要么是旧实例要么是完整新实例，避免原地改 _sos/_zi 两字段时
            # 与解码线程 process() 并发触发形状不匹配
            new_eq = Equalizer(fs=self._samplerate,
                               bands_db=list(eq_bands),
                               q_values=q_values,
                               channels=self._channels,
                               center_hz=(list(eq_spec.center_hz)
                                          if eq_spec and eq_spec.center_hz else None),
                               band_types=(list(eq_spec.band_types)
                                           if eq_spec and eq_spec.band_types else None),
                               preamp_db=eq_spec.preamp_db if eq_spec else 0.0)
            new_eq.enabled = self.equalizer.enabled  # 保持用户开关状态
            self.equalizer = new_eq
            self._eq_bands = list(eq_bands)
            self._eq_q = list(q_values) if q_values else self._eq_q
            if eq_spec is not None:
                self._eq_center = list(eq_spec.center_hz) if eq_spec.center_hz else None
                self._eq_types = list(eq_spec.band_types) if eq_spec.band_types else None
                self._eq_preamp = float(eq_spec.preamp_db)
        self._init_dsp_modules()
        # 电平匹配依赖效果链构成，重新分析当前曲目（入口内部 RG tag 优先）
        self._start_loudness_analysis(self._path, headers=self._headers)

    # ---------- 响度/电平匹配分析 ----------
    def _fx_signature(self) -> str:
        """效果链签名：影响湿响度(wet)测量结果的全部配置要素。

        作为响度缓存 key 的一部分：链构成/各模块参数/EQ 规格/preamp/
        重采样策略任一变化即换 key，避免热重载后命中旧链路测得的过期 wet。
        target_lufs 与 loudness.enabled 不参与——它们在 _apply_loudness_result
        按 当前配置 现算增益，不影响存盘的干/湿 LUFS 原始值。
        """
        d = self.dsp_config
        parts = [",".join(d.chain) if d else ""]
        if d:
            parts.append(f"vbe={int(d.vbe.enabled)}:{d.vbe.gain_db}")
            parts.append(f"exc={int(d.exciter.enabled)}:{d.exciter.freq_hz}:{d.exciter.mix}:"
                         f"{getattr(d.exciter, 'drive', 2.0)}")
            mb = getattr(d, "multiband", None)
            if mb is not None:
                parts.append(f"mb={int(mb.enabled)}:{mb.preset}:{mb.low_hz}:{mb.high_hz}:{mb.mix}")
            sbr_c = getattr(d, "sbr", None)
            if sbr_c is not None:
                parts.append(f"sbr={int(sbr_c.enabled)}:{sbr_c.mix}:{int(sbr_c.auto_detect)}:{sbr_c.manual_cutoff_hz}")
            deq_c = getattr(d, "dynamic_eq", None)
            if deq_c is not None:
                parts.append(f"deq={int(deq_c.enabled)}:{deq_c.deess_freq_hz}:{deq_c.deess_threshold_db}:"
                             f"{deq_c.deess_max_cut_db}:{deq_c.bass_punch_db}:"
                             f"{getattr(deq_c, 'deess_ratio_threshold_db', 0.0)}")
            trn_c = getattr(d, "transient", None)
            if trn_c is not None:
                parts.append(f"trn={int(trn_c.enabled)}:{trn_c.attack_db}:{trn_c.sustain_db}")
            parts.append(f"wid={int(d.widener.enabled)}:"
                         f"{d.widener.width}:{d.widener.hp_freq_hz}:{d.widener.room_mix}")
            cv = getattr(d, "convolver", None)
            if cv is not None:
                parts.append(f"cv={int(cv.enabled)}:{cv.ir_path}:{cv.mix}:{cv.gain_db}:{int(cv.auto_normalize)}")
            cf = getattr(d, "crossfeed", None)
            if cf is not None:
                parts.append(f"cf={int(cf.enabled)}:{cf.fcut_hz}:{cf.feed_db}:{cf.itd_ms}")
            al = getattr(d, "adaptive_loudness", None)
            if al is not None:
                parts.append(f"al={int(al.enabled)}:{al.ref_volume}:{al.max_bass_db}:{al.max_treble_db}")
            # limiter 参与 _make_offline_fx 离线链，参数变化影响 wet
            parts.append(f"lim={int(d.limiter.enabled)}:{d.limiter.threshold_db}:"
                         f"{d.limiter.release_ms}")
        parts.append("eq={}:{}".format(
            int(bool(self.equalizer and self.equalizer.enabled)),
            repr([self._eq_center, self._eq_types, self._eq_bands,
                  self._eq_q, self._eq_preamp])))
        # rs 分量不含当前曲目采样率：auto 模式下测量按文件自身采样率进行，
        # 缓存条目与"测量时正在播放哪首"无关。若混入 _samplerate，混合采样率
        # 曲库中预处理（在旧曲播放期间入队）与播放（新曲已 load）的签名必然
        # 错位，跨采样率换曲全部 miss 回退实测——响度延迟周期性出现
        parts.append(f"rs={self._resampler_name}:{self._target_rate or 0}")
        return "|".join(parts)

    # ---------- 统一预处理管线 ----------

    def _measurement_useful(self) -> bool:
        """测量是否有意义：响度补偿开启，或关闭但有效果模块（电平匹配需要）"""
        if not _HAS_LOUDNESS:
            return False
        return bool(self.loudness_enabled or self._any_fx_enabled())

    def preprocess(self, path: str, headers=None) -> None:
        """队列前瞻预处理入口（prio 0）：把曲目送入统一测量管线。

        随响度均衡一同开关：loudness.enabled 关闭时整体不工作。
        已缓存（内存/磁盘）的曲目入队后由 worker 命中直接跳过，重复入队
        无副作用（worker 去重判定在测量前）。在线流不参与前瞻——分析需
        完整下载一遍，带宽代价远超收益；会话内重复播放由内存层覆盖。
        """
        if not self.loudness_enabled or not _HAS_LOUDNESS:
            return
        if not path:
            return
        p = str(path)
        if p.startswith("http://") or p.startswith("https://"):
            return
        self._pp_enqueue(p, headers, prio=0)

    def preprocess_ahead(self, count: int = 1) -> None:
        """经 next_provider 预测下一首并送入预处理（lookahead 深度 1）。

        count 参数保留扩展位：当前 next_provider 每次只能给出一个候选，
        深度 >1 的预测需要播放队列侧接口，暂不支持。
        """
        if self.next_provider is None:
            return
        try:
            nxt = self.next_provider()
        except Exception:
            return
        if not nxt:
            return
        path, headers = nxt
        self.preprocess(path, headers=headers)

    def _pp_enqueue(self, path: str, headers, prio: int, gen: int = 0) -> None:
        """入队预处理任务（队列元素为可变 list：[path, headers, prio, gen, sig]）。

        优先级语义：高优先级任务打断正在进行的【其他路径】低优先级测量；
        同路径在测任务不取消而是原地升级优先级/代数（升级后完成即应用），
        避免"预处理刚测一半用户切到该曲"时的取消重测浪费。
        """
        sig = self._fx_signature()
        with self._pp_cv:
            cur = self._pp_cur_task
            if cur is not None and cur[0] == path:
                # 同路径在测：升级而非重入队
                if prio > cur[2]:
                    cur[2] = prio
                if gen:
                    cur[3] = gen
                return
            for item in self._pp_queue:
                if item[0] == path:
                    if prio > item[2]:
                        item[2] = prio
                    if gen:
                        item[3] = gen
                    return
            self._pp_queue.append([path, headers, prio, gen, sig])
            if prio >= 1 and self._pp_cur_prio == 0 and self._pp_cancel_cur is not None:
                self._pp_cancel_cur.set()  # 高优先级到达：打断低优先级测量
            self._pp_cv.notify()
        if self._pp_worker_thread is None or not self._pp_worker_thread.is_alive():
            self._pp_worker_thread = threading.Thread(
                target=self._pp_worker, daemon=True, name="loudness-pipeline")
            self._pp_worker_thread.start()

    def _pp_worker(self):
        """预处理 worker：串行消费队列，每条路径走完整测量链路。

        测量参数按文件实际采样率（probe_audio_info），而非当前播放参数——
        前瞻曲目的采样率可能与当前曲不同，用错采样率会让 K-weighting 与
        实际播放口径不符。device 模式下输出率统一，按目标率测量。
        RG 模式下文件带 RG 标签的条目直接跳过：播放时读标签即可，测量
        纯属浪费（标签缺失的条目照常测量，正是 analysis 回退路径所需）。
        任务为共享 list：完成时重新读取 prio/gen（可能被在测升级）。
        """
        while not self._pp_stop:
            with self._pp_cv:
                while not self._pp_queue and not self._pp_stop:
                    self._pp_cv.wait(timeout=1.0)
                if self._pp_stop:
                    return
                if not self._pp_queue:
                    continue
                # 高优先级优先：队列中取首个 prio 1，否则取队首
                idx = 0
                for i, item in enumerate(self._pp_queue):
                    if item[2] >= 1:
                        idx = i
                        break
                task = self._pp_queue[idx]
                del self._pp_queue[idx]
                cancel = threading.Event()
                self._pp_cancel_cur = cancel
                self._pp_cur_task = task
                self._pp_cur_path = task[0]
                self._pp_cur_prio = task[2]

            try:
                path, headers, _, _, sig = task
                # 缓存再查一次（入队后可能已被并行路径写入）
                cached = self.loudness_cache.get(path, sig=sig) \
                    if self.loudness_cache is not None else None
                measured = None
                if cached is None and self._measurement_useful():
                    pinf = probe_audio_info(path, headers=headers)
                    fs = self._target_rate or self._samplerate
                    channels = self._channels
                    if self._target_rate == 0:
                        if pinf.get("samplerate"):
                            fs = pinf["samplerate"]
                        if pinf.get("channels"):
                            channels = pinf["channels"]
                    # RG 模式且文件带标签且无效果链：测量无意义（播放直接走标签路径）
                    # 若开启了效果链，仍需干湿双路测量以抵消效果链引入的净增益变化
                    if (self._rg_mode_enabled() and pinf.get("rg_track") is not None
                            and not self._any_fx_enabled()):
                        measured = "skip"
                    else:
                        dry, wet = self._measure_track(
                            path, fs, channels, headers=headers, cancel_event=cancel)
                        if math.isfinite(dry):
                            if not math.isfinite(wet) and not self._any_fx_enabled():
                                wet = dry
                            if math.isfinite(wet):
                                measured = (dry, wet)
                elif cached is not None:
                    measured = cached

                if isinstance(measured, tuple) and self.loudness_cache is not None:
                    self.loudness_cache.put(path, measured[0], measured[1], sig=sig)

                if task[2] >= 1 and isinstance(measured, tuple):
                    if task[3] == self._loudness_generation and self._path == path:
                        if (self._rg_mode_enabled() and self._file is not None
                                and getattr(self._file, "replaygain_track_db", None) is not None):
                            self._apply_rg_fx_compensation(measured[0], measured[1])
                        else:
                            self._apply_loudness_result(measured[0], measured[1])
                        self._apply_content_tuning_for_path(path)
            except Exception:
                pass
            finally:
                with self._pp_cv:
                    self._pp_cancel_cur = None
                    self._pp_cur_task = None
                    self._pp_cur_path = None
                    self._pp_cur_prio = -1

    def _auto_tune_enabled(self) -> bool:
        at = getattr(self.dsp_config, "auto_tune", None) if self.dsp_config else None
        return bool(at and at.enabled)

    def _apply_content_tuning_for_path(self, path: str) -> None:
        """若启用内容感知自适应调音，按缓存的单曲音频特征动态微调 DSP 模块参数。"""
        if not self._auto_tune_enabled() or not self.dsp_config:
            self._last_auto_tune_summary = ""
            return
        feats = self._content_features_cache.get(path)
        if feats is None:
            return
        from .content_analyzer import compute_adaptive_tuning
        strength = float(getattr(self.dsp_config.auto_tune, "strength", 0.6))
        offsets = compute_adaptive_tuning(feats, strength=strength)
        self._last_auto_tune_summary = offsets.summary
        # 基于 dsp_config 原始配置做有界微调，不修改原配置值
        if self.exciter is not None and self.exciter.enabled:
            base_mix = float(self.dsp_config.exciter.mix)
            self.exciter.mix = float(min(max(base_mix * offsets.exciter_mix_scale, 0.0), 0.5))
            base_drive = float(getattr(self.dsp_config.exciter, "drive", 2.0))
            self.exciter.drive = float(min(max(base_drive * offsets.exciter_drive_scale, 0.5), 4.0))
        if self.vbe is not None and self.vbe.enabled:
            base_db = float(self.dsp_config.vbe.gain_db)
            adj_db = float(min(max(base_db + offsets.vbe_gain_offset_db, -12.0), 3.0))
            self.vbe.gain = float(10.0 ** (adj_db / 20.0))
        if self.multiband is not None and self.multiband.enabled:
            base_mb = float(self.dsp_config.multiband.mix)
            self.multiband.mix = float(min(max(base_mb * offsets.multiband_mix_scale, 0.0), 1.0))
        if self.widener is not None and self.widener.enabled:
            base_w = float(self.dsp_config.widener.width)
            self.widener.width = float(min(max(base_w + offsets.widener_width_offset, 1.0), 2.0))

    def _measure_track(self, path: str, fs: int, channels: int,
                       headers=None, cancel_event=None) -> tuple:
        """整曲干湿双路测量（预处理管线唯一测量入口）。

        若启用内容感知自适应调音，顺带提取单曲音频特征（零额外解码开销）。
        返回 (dry_lufs, wet_lufs)；失败/被取消返回 (-inf, -inf)。
        """
        analyzer = LoudnessAnalyzer(target_lufs=self.loudness_target_lufs)
        fx_process = self._make_offline_fx(fs=fs, channels=channels) if self._any_fx_enabled() else None
        acc = None
        on_dry = None
        if self._auto_tune_enabled():
            from .content_analyzer import ContentFeatureAccumulator
            acc = ContentFeatureAccumulator(fs=fs, channels=channels)
            on_dry = acc.feed
        res = analyzer.measure_dual(
            path, fs, channels, headers=headers,
            cancel_event=cancel_event, fx_process=fx_process,
            resampler=self._resampler_name,
            on_dry_chunk=on_dry)
        if acc is not None:
            feats = acc.finalize()
            if feats is not None:
                self._content_features_cache[path] = feats
                if len(self._content_features_cache) > 512:
                    self._content_features_cache.pop(next(iter(self._content_features_cache)))
        return res

    def shutdown_pipeline(self):
        """停止预处理 worker（应用退出时调用；幂等）"""
        self._pp_stop = True
        with self._pp_cv:
            if self._pp_cancel_cur is not None:
                self._pp_cancel_cur.set()
            self._pp_cv.notify_all()

    def _start_loudness_analysis(self, path: str, headers=None):
        """当前曲响度入口：缓存命中即应用，未命中入队高优先级测量。

        RG 模式下 tag 优先：命中则直接定增益并使旧分析失效，不入队
        （无收敛滞后；斜坡基准 _current_gain 不重置，新曲增益一步平滑过渡）。
        generation 递增使在测/在队的旧高优先级任务失效，正在进行的测量
        被取消（避免快速切歌时堆积测量任务与 ffmpeg 进程）。
        """
        # 响度补偿关闭且无任何效果模块时，无需测量
        if not (self.loudness_enabled and _HAS_LOUDNESS):
            if not self._any_fx_enabled():
                self._loudness_gain_linear = 1.0
                self.loudness_gain_db = 0.0
                return
            if not _HAS_LOUDNESS:
                return
        if (self._rg_mode_enabled() and self._file is not None
                and self._apply_replaygain_tag()):
            self._loudness_generation += 1  # 使在测/在队的旧高优先级任务失效
            if not self._any_fx_enabled():
                return
            # 开启了效果链：先立即应用干声 RG 增益，再叠加缓存或后台干湿差补偿
            if self.loudness_cache is not None:
                cached = self.loudness_cache.get(path, sig=self._fx_signature())
                if cached is not None and self._apply_rg_fx_compensation(*cached):
                    return
            with self._pp_cv:
                if self._pp_cancel_cur is not None and self._pp_cur_prio >= 1:
                    self._pp_cancel_cur.set()
            self._pp_enqueue(path, headers, prio=1, gen=self._loudness_generation)
            return
        # 缓存命中（内存层 → 磁盘层）：增益即时生效，无需测量
        if self.loudness_cache is not None:
            cached = self.loudness_cache.get(path, sig=self._fx_signature())
            if cached is not None and self._apply_loudness_result(*cached):
                self._loudness_generation += 1
                return
        self._loudness_gain_linear = 1.0
        self.loudness_gain_db = 0.0
        self._current_gain = 1.0
        self._loudness_generation += 1
        # 统一预处理管线：高优先级入队（打断正在进行的低优先级测量）。
        # 正在进行的旧高优先级测量随 generation 失效，结果不再应用；
        # 其测量本身不强行取消——完成后的 dry/wet 仍是有效缓存内容
        with self._pp_cv:
            if self._pp_cancel_cur is not None and self._pp_cur_prio >= 1:
                self._pp_cancel_cur.set()
        self._pp_enqueue(path, headers, prio=1, gen=self._loudness_generation)

    def _any_fx_enabled(self) -> bool:
        """chain 中除 loudness 外是否有启用的效果模块（决定电平匹配分析必要性）"""
        chain = self.dsp_config.chain if self.dsp_config else []
        for name in chain:
            if name == "eq" and self.equalizer and self.equalizer.enabled:
                return True
            if name == "vbe" and self.vbe and self.vbe.enabled:
                return True
            if name == "exciter" and self.exciter and self.exciter.enabled:
                return True
            if name == "multiband" and self.multiband and self.multiband.enabled:
                return True
            if name == "sbr" and self.sbr and self.sbr.enabled:
                return True
            if name == "dynamic_eq" and self.dynamic_eq and self.dynamic_eq.enabled:
                return True
            if name == "transient" and self.transient and self.transient.enabled:
                return True
            if name == "widener" and self.widener and self.widener.enabled:
                return True
            if name == "convolver" and self.convolver and self.convolver.enabled:
                return True
            if name == "crossfeed" and self.crossfeed and self.crossfeed.enabled:
                return True
            if name == "adaptive_loudness" and self.adaptive_loudness and self.adaptive_loudness.enabled:
                return True
            if name == "limiter" and self.limiter and self.limiter.enabled:
                return True
        return False

    def _make_offline_fx(self, fs: int | None = None, channels: int | None = None):
        """构建效果链离线副本（供响度分析的湿路测量，不含响度补偿本身）"""
        chain = self.dsp_config.chain if self.dsp_config else []
        use_fs = int(fs or self._samplerate)
        use_ch = int(channels or self._channels)
        mods = []
        for name in chain:
            if name == "eq" and self.equalizer and self.equalizer.enabled:
                mods.append(Equalizer(fs=use_fs,
                                      bands_db=list(self._eq_bands or [0.0] * 10),
                                      q_values=self._eq_q,
                                      channels=use_ch,
                                      center_hz=self._eq_center,
                                      band_types=self._eq_types,
                                      preamp_db=self._eq_preamp))
            elif name == "vbe" and self.vbe and self.vbe.enabled:
                mods.append(VirtualBassEnhancer(
                    fs=use_fs, channels=use_ch,
                    gain_db=self.dsp_config.vbe.gain_db))
            elif name == "exciter" and self.exciter and self.exciter.enabled:
                mods.append(Exciter(
                    fs=use_fs, channels=use_ch,
                    freq_hz=self.dsp_config.exciter.freq_hz,
                    mix=self.dsp_config.exciter.mix,
                    drive=getattr(self.dsp_config.exciter, "drive", 2.0)))
            elif name == "multiband" and self.multiband and self.multiband.enabled and _HAS_MULTIBAND:
                mb_cfg = self.dsp_config.multiband
                mods.append(MultibandDynamics(
                    fs=use_fs, channels=use_ch,
                    preset=mb_cfg.preset,
                    low_hz=mb_cfg.low_hz,
                    high_hz=mb_cfg.high_hz,
                    mix=mb_cfg.mix))
            elif name == "sbr" and self.sbr and self.sbr.enabled and _HAS_SBR:
                sbr_cfg = self.dsp_config.sbr
                mods.append(SpectralBandReplicator(
                    fs=use_fs, channels=use_ch,
                    mix=sbr_cfg.mix,
                    auto_detect=sbr_cfg.auto_detect,
                    manual_cutoff_hz=sbr_cfg.manual_cutoff_hz))
            elif name == "dynamic_eq" and self.dynamic_eq and self.dynamic_eq.enabled and _HAS_DYNAMIC_EQ:
                deq_cfg = self.dsp_config.dynamic_eq
                mods.append(DynamicEQ(
                    fs=use_fs, channels=use_ch,
                    deess_freq_hz=deq_cfg.deess_freq_hz,
                    deess_threshold_db=deq_cfg.deess_threshold_db,
                    deess_max_cut_db=deq_cfg.deess_max_cut_db,
                    bass_punch_db=deq_cfg.bass_punch_db,
                    deess_ratio_threshold_db=getattr(deq_cfg, "deess_ratio_threshold_db", 0.0)))
            elif name == "transient" and self.transient and self.transient.enabled and _HAS_TRANSIENT:
                trn_cfg = self.dsp_config.transient
                mods.append(TransientShaper(
                    fs=use_fs, channels=use_ch,
                    attack_db=trn_cfg.attack_db,
                    sustain_db=trn_cfg.sustain_db))
            elif name == "widener" and self.widener and self.widener.enabled:
                w_cfg = self.dsp_config.widener
                mods.append(StereoWidener(
                    fs=use_fs, channels=use_ch,
                    width=w_cfg.width,
                    hp_freq_hz=w_cfg.hp_freq_hz,
                    room_mix=w_cfg.room_mix,
                    room_predelay_ms=w_cfg.room_predelay_ms,
                    room_decay=w_cfg.room_decay,
                    room_damping=w_cfg.room_damping))
            elif name == "convolver" and self.convolver and self.convolver.enabled and _HAS_CONVOLVER:
                cv_cfg = self.dsp_config.convolver
                mods.append(Convolver(
                    fs=use_fs, channels=use_ch,
                    ir_path=cv_cfg.ir_path,
                    mix=cv_cfg.mix,
                    gain_db=cv_cfg.gain_db,
                    auto_normalize=cv_cfg.auto_normalize,
                    block_size=cv_cfg.block_size))
            elif name == "crossfeed" and self.crossfeed and self.crossfeed.enabled and _HAS_CROSSFEED:
                cf_cfg = self.dsp_config.crossfeed
                mods.append(Crossfeed(
                    fs=use_fs, channels=use_ch,
                    fcut_hz=cf_cfg.fcut_hz,
                    feed_db=cf_cfg.feed_db,
                    itd_ms=cf_cfg.itd_ms))
            elif name == "adaptive_loudness" and self.adaptive_loudness and self.adaptive_loudness.enabled and _HAS_ADAPTIVE_LOUDNESS:
                al_cfg = self.dsp_config.adaptive_loudness
                al = AdaptiveLoudness(
                    fs=use_fs, channels=use_ch,
                    ref_volume=al_cfg.ref_volume,
                    max_bass_db=al_cfg.max_bass_db,
                    max_treble_db=al_cfg.max_treble_db)
                al.set_volume(self.volume)
                mods.append(al)
            elif name == "limiter" and self.limiter and self.limiter.enabled:
                mods.append(SoftLimiter(
                    fs=use_fs,
                    threshold_db=self.dsp_config.limiter.threshold_db,
                    release_ms=self.dsp_config.limiter.release_ms))

        if not mods:
            return None

        def fx_process(block):
            for m in mods:
                block = m.process(block)
            return block

        return fx_process

    def _apply_rg_fx_compensation(self, dry_lufs: float, wet_lufs: float) -> bool:
        """RG 模式下叠加效果链干湿响度差，防止效果链净增益推爆限幅器。"""
        neg_inf = float("-inf")
        if dry_lufs == neg_inf or wet_lufs == neg_inf:
            return False
        tag = getattr(self._file, "replaygain_track_db", None)
        if tag is None or not self.loudness_enabled:
            return False
        ref = -18.0
        if self.dsp_config:
            ref = float(getattr(self.dsp_config.loudness, "rg_reference_lufs", -18.0))
        offset = self.loudness_target_lufs - ref
        fx_delta = float(np.clip(dry_lufs - wet_lufs, -12.0, 6.0))
        gain_db = float(np.clip(tag + offset + fx_delta, -24.0, 24.0))
        self.loudness_gain_db = gain_db
        self._loudness_gain_linear = float(10 ** (gain_db / 20.0))
        return True

    def _apply_loudness_result(self, dry_lufs: float, wet_lufs: float,
                               max_boost: float = 6.0, max_cut: float = -12.0) -> bool:
        """按当前配置把 (dry, wet) LUFS 结果换算成播放增益并应用。

        与 _analyze_loudness / 缓存命中共用；返回 False 表示结果不可用
        （非有限值/模式不匹配），调用方保持增益 0dB。
        """
        neg_inf = float("-inf")
        if self.loudness_enabled:
            base = wet_lufs if wet_lufs != neg_inf else dry_lufs
            if base == neg_inf:
                return False
            gain_db = float(np.clip(self.loudness_target_lufs - base,
                                    max_cut, max_boost))
        else:
            # 电平匹配：效果链导致的响度变化用增益抵消
            if dry_lufs == neg_inf or wet_lufs == neg_inf:
                return False
            gain_db = float(np.clip(dry_lufs - wet_lufs, -6.0, 6.0))
        self.loudness_gain_db = gain_db
        self._loudness_gain_linear = float(10 ** (gain_db / 20.0))
        return True

    # ---------- 播放控制 ----------
    def play(self):
        if self._file is None:
            return
        if self._stream is not None and self.state == PlayState.PAUSED:
            self.state = PlayState.PLAYING
            self._engine_state = PlayState.PLAYING
            self._engine_fadeout = False
            self._decode_wake.set()
            return
        self._open_stream()
        self.state = PlayState.PLAYING
        self._engine_state = PlayState.PLAYING
        self._decode_wake.set()

    def _open_stream(self):
        # 认领旧流（可能是 stop() 留下的排水流）并在锁外关闭：
        # close 会等回调退出，持锁执行会与回调内的 self._lock 死锁
        with self._lock:
            old_stream = self._stream
            self._stream = None
        if old_stream is not None:
            try:
                old_stream.stop()
                old_stream.close()
            except Exception:
                pass

        # 重置播放会话状态
        with self._lock:
            if self._ring is not None:
                self._ring.clear()
            self._decode_done = False
            self._eof_notified = False
            self._seek_target = None
            self._current_gain = self._loudness_gain_linear
            # 起播/切歌：门控归零后随首块数据淡入（fade_ms 内升到 1），
            # 消除曲目边界的增益阶跃爆音
            self._gate = 0.0
            self._engine_fadeout = False
            self._engine_draining = False

        def callback(outdata, frames, time_info, status):
            # 引擎状态机：用户暂停后先走完淡出斜坡再静默（对照调研 §2.9
            # 增益斜坡防 click/pop——Poweramp v3 日志的 ramping 即同款要求）；
            # stop 后的排空中存量（已被 fade_tail 淡出）也照常消费
            engine = self._engine_state
            if (engine != PlayState.PLAYING and not self._engine_fadeout
                    and not self._engine_draining):
                outdata[:] = 0
                return
            if self._engine_draining:
                if self._ring is None or self._ring.available == 0:
                    outdata[:] = 0
                    return  # 存量排空，延迟关闭线程随时会关掉本流
            boundary_event = False
            prev_listened_sec = 0.0
            with self._lock:
                if self._ring is not None:
                    data = self._ring.read(frames)
                else:
                    data = np.zeros((0, self._channels), dtype=np.float32)
                n_read = data.shape[0]
                if n_read < frames:
                    pad = np.zeros((frames - n_read, self._channels),
                                   dtype=np.float32)
                    data = np.vstack([data, pad]) if n_read > 0 else pad
                    # 真正的曲尾：解码已完成且缓冲排空（仅播放态判定——暂停/排水
                    # 期间不得触发曲尾簿记，否则暂停压线会误报曲终）
                    if (self.state == PlayState.PLAYING
                            and self._decode_done and self._ring is not None
                            and self._ring.available == 0
                            and not self._eof_notified):
                        self._eof_notified = True
                        self.state = PlayState.STOPPED
                        self._engine_state = PlayState.STOPPED
                        end_pending = True
                    else:
                        end_pending = False
                        if n_read == 0:
                            self.underruns += 1
                else:
                    end_pending = False
                if not self._engine_draining:
                    # 排水阶段的读数纯为听觉尾巴，不进播放/已听簿记——
                    # 否则 load() 复位后残留排水会污染新曲的 position 零点
                    self._frames_played += n_read
                    self._frames_listened += n_read
                # gapless 跨界检测：读到预热边界后切换段基准（误差 ≤1 个音频块）；
                # 排空中禁用——手动切曲后旧缓冲里残存的下曲开头不得触发簿记
                if (not self._engine_draining
                        and not self._boundary_fired
                        and self._boundary_write is not None
                        and self._ring is not None
                        and self._ring.total_read >= self._boundary_write):
                    # 上一曲段内已听秒数：已听帧数减去上一边界锚点（原实现未减锚点，
                    # 第二首起累计全部历史，30 秒统计门槛形同虚设）
                    prev_listened_sec = (
                        max(0, self._frames_listened - self._listened_boundary)
                        / self._samplerate if self._samplerate else 0.0)
                    self._boundary_fired = True
                    self._pos_boundary = self._frames_played
                    self._listened_boundary = self._frames_listened
                    boundary_event = True

            # ---- 音量斜坡 + 播放门控（逐帧推进，fade_ms 内收敛）----
            sr = self._samplerate or 44100
            step = 1.0 / max(1.0, sr * self._fade_ms / 1000.0)
            gate = self._gate
            vol = self._vol_applied
            vol_target = self.volume
            if self.state == PlayState.PAUSED:
                gate_target = 0.0
            elif self.state == PlayState.PLAYING:
                gate_target = 1.0
            else:
                gate_target = gate  # STOPPED：不再推进，等曲尾/停止路径处理
            # 块内斜坡近似：fade_ms 远大于一个回调块，逐帧 min/max 步进与
            # 线性插值的偏差低于 float32 分辨率，向量化代替逐帧 Python 循环
            dv = vol_target - vol
            dg = gate_target - gate
            nsteps = float(frames) * step
            vol_end = vol + np.sign(dv) * min(abs(dv), nsteps) if dv else vol
            gate_end = gate + np.sign(dg) * min(abs(dg), nsteps) if dg else gate
            vol_ramp = np.linspace(vol, vol_end, frames, dtype=np.float32)
            gate_ramp = np.linspace(gate, gate_end, frames, dtype=np.float32)
            gains = vol_ramp * gate_ramp
            self._gate = float(gate_end)
            self._vol_applied = float(vol_end)
            # 淡出完成的瞬间落定引擎暂停态（此后回调走首行静默快路径）
            if self._engine_fadeout and gate_end <= 0.0:
                self._engine_fadeout = False
                self._engine_state = PlayState.PAUSED

            out = data * gains[:, np.newaxis]
            n_ch = out.shape[1] if out.ndim > 1 else 1
            if self._mono_mix and n_ch >= 2:
                mid = out.mean(axis=1, keepdims=True)
                out = np.repeat(mid, n_ch, axis=1)
            elif self._balance != 0.0 and n_ch >= 2:
                ch_gains = np.ones(n_ch, dtype=np.float32)
                ch_gains[0] = 1.0 - max(self._balance, 0.0)
                ch_gains[1] = 1.0 + min(self._balance, 0.0)
                out = out * ch_gains
            # 末端紧急保护：音量 >1.0 或限幅关闭时信号可能越过满幅。
            # knee 取自限幅器天花板——限幅器正常工作时其输出全部落在直通
            # 区内，本级零参与；仅真正越限的信号进入渐近饱和段。替代
            # np.clip 硬削：硬削的方波化谐波是最可闻的失真
            self.softclip_samples += _soft_clip_inplace(out, self._clip_knee)
            outdata[:] = out

            mono = out.mean(axis=1) if out.ndim > 1 else out
            self.spectrum.feed(mono.astype(np.float32))

            if boundary_event:
                if self.on_track_boundary:
                    # 捕获播放代数：回调线程启动后用户手动切曲会使代数失配，
                    # app 侧据此放弃簿记（防 playlist 双重前进）
                    gen = self._playback_generation
                    # 诊断日志：切歌失同步排查（确认根因后移除）
                    log_warning(f"[diag] 边界事件spawn gen={gen} "
                                f"preloaded={self._preloaded_path!r} "
                                f"prev={self._prev_path!r}")
                    threading.Thread(
                        target=self.on_track_boundary,
                        args=(self._preloaded_path or self._path,
                              self._prev_path, prev_listened_sec,
                              self._prev_duration_sec, gen),
                        daemon=True).start()
            if end_pending:
                # 诊断日志：切歌失同步排查（确认根因后移除）
                log_warning(f"[diag] EOF触发 gen={self._playback_generation} "
                            f"path={self._path!r} preloaded={self._preloaded_path!r}")
                if self.on_track_end:
                    threading.Thread(target=self.on_track_end,
                                     daemon=True).start()
                raise sd.CallbackStop()
            if status is not None and getattr(status, "output_underflow", False):
                self.underruns += 1

        self._stream = self._create_stream(callback)
        self._start_decode_thread()

    def _create_stream(self, callback):
        """打开输出流并启动：优先按配置走 WASAPI 独占，失败回退共享模式。

        独占失败的常见原因：设备被其他程序独占、系统关闭了"允许应用程序独占
        控制该设备"、设备不接受该采样率/声道数。回退不静默：原因写入日志与
        _exclusive_error，chain_info 会带出，UI 可见。
        """
        self._exclusive_error = ""
        self._device_missing = ""
        if self._exclusive_wanted():
            dev = self._resolve_output_device(True)
            if dev is None:
                self._exclusive_error = (
                    f"未找到 WASAPI 设备「{self._device_missing}」"
                    if self._device_missing else "未找到 WASAPI 输出设备")
            else:
                stream = None
                try:
                    stream = sd.OutputStream(
                        device=dev,
                        samplerate=self._samplerate,
                        channels=self._channels,
                        blocksize=self.block_size,
                        dtype="float32",
                        callback=callback,
                        extra_settings=self._exclusive_settings(),
                    )
                    stream.start()
                    self._output_mode = "exclusive"
                    self._output_device_name = sd.query_devices(dev)["name"]
                    return stream
                except Exception as e:
                    self._exclusive_error = str(e)[:80]
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
            log_warning(f"WASAPI 独占打开失败，回退共享模式: {self._exclusive_error}")
            notice.warn(f"⚠ WASAPI 独占失败，已回退共享模式: {self._exclusive_error}")

        self._device_missing = ""
        dev = self._resolve_output_device(False)
        if self._device_missing:
            msg = f"输出设备「{self._device_missing}」未找到，已使用系统默认设备"
            log_warning(msg)
            if not self._exclusive_error:  # 独占失败的提示已在显示，不覆盖
                notice.warn(f"⚠ {msg}")
        stream = sd.OutputStream(
            device=dev,
            samplerate=self._samplerate,
            channels=self._channels,
            blocksize=self.block_size,
            dtype="float32",
            callback=callback,
        )
        stream.start()
        self._output_mode = "shared"
        try:
            self._output_device_name = sd.query_devices(
                dev if dev is not None else sd.default.device[1])["name"]
        except Exception:
            self._output_device_name = ""
        return stream

    def _start_decode_thread(self):
        if self._decode_thread is not None and self._decode_thread.is_alive():
            # 上一次的线程残留（join 超时）时会话号已递增，旧线程会自行退出，
            # 这里直接另起新线程接管本会话
            pass
        self._decode_session += 1
        session = self._decode_session
        self._decode_running = True
        self._decode_thread = threading.Thread(
            target=self._decode_loop, args=(session,), daemon=True,
            name="dsp-decode")
        self._decode_thread.start()

    def _decode_loop(self, session: int):
        """解码线程：读 ffmpeg → DSP 链 → 环形缓冲。

        所有阻塞操作（含在线流的网络读取）都发生在这里，远离音频回调。
        会话号不匹配说明本线程已被新会话取代，立即退出避免双写环形缓冲。
        """
        while self._decode_running and session == self._decode_session:
            # seek 优先处理（暂停态也响应）
            target = None
            with self._lock:
                if self._seek_target is not None:
                    target = self._seek_target
                    self._seek_target = None
            if target is not None:
                # 预热已提交未跨界：_file 已是下一曲，而 seek 坐标仍是旧曲段内
                # 语义（UI/进度条/duration 均按旧曲展示）。任何 seek 直接作用
                # 在新文件上都会播错曲目且簿记误触发——一律放弃无缝衔接，
                # 重开上一曲恢复段内语义（_gapless_failed 使本曲不再预热）
                abandon = False
                with self._lock:
                    abandon = (self._boundary_write is not None
                               and not self._boundary_fired
                               and self._prev_total_frames > 0)
                if abandon:
                    try:
                        old_file = FFmpegAudioFile(
                            self._prev_path, headers=self._headers,
                            target_samplerate=self._target_rate,
                            resampler=self._resampler_name)
                        new_file = self._file
                        self._file = old_file
                        try:
                            new_file.close()
                        except Exception:
                            pass
                        self._boundary_write = None
                        self._preloaded_path = None
                        self._gapless_failed = True
                        self._file.seek(target)
                        with self._lock:
                            # 回到上一曲段内：播放帧坐标必须叠加段基准（否则
                            # fp < pb 后 position 被钳在 0），写入坐标同步到 seek 点
                            self._frames_played = self._pos_boundary + target
                            self._frames_written_file = target
                            if self._ring is not None:
                                self._ring.clear()
                            self._decode_done = False
                            self._eof_notified = False
                            self._gate = 0.0  # 跳变点淡入（同主 seek 分支）
                        self._reset_fx_states()
                        self._start_loudness_analysis(self._prev_path,
                                                      headers=self._headers)
                    except Exception:
                        pass
                    continue
                try:
                    self._file.seek(target)
                except Exception:
                    continue
                with self._lock:
                    # 走到这里必然是已跨界（或无预热）的段内 seek：
                    # 未跨界+预热在身的 seek 已全部被上方 abandon 分支接管
                    base = self._pos_boundary if self._boundary_fired else 0
                    self._frames_played = base + target
                    self._frames_written_file = target  # 写入坐标同步到 seek 点
                    if self._ring is not None:
                        self._ring.clear()
                    self._decode_done = False
                    self._eof_notified = False
                    # seek 跳变点淡入：门控归零后随新数据斜坡恢复，
                    # 消除波形不连续处的爆音（暂停态下本就为 0，无副作用）
                    self._gate = 0.0
                self._reset_fx_states()
                continue

            if self.state != PlayState.PLAYING:
                self._decode_wake.wait(timeout=0.05)
                self._decode_wake.clear()
                continue

            with self._lock:
                free = self._ring.free if self._ring else 0
            if free < self._DECODE_CHUNK:
                # 缓冲将满，等待回调消费
                self._decode_wake.wait(timeout=0.02)
                self._decode_wake.clear()
                continue

            try:
                data = self._file.read(self._DECODE_CHUNK, dtype="float32",
                                       always_2d=True)
            except Exception:
                with self._lock:
                    self._decode_done = True
                continue
            if data.shape[0] == 0:
                # 曲尾：gapless 开启时尝试预热下一首并续写（成功则无缝衔接）
                if (self.gapless_enabled and not self._gapless_failed
                        and self.next_provider is not None
                        and self._try_preload_next(session)):
                    continue
                with self._lock:
                    self._decode_done = True
                self._decode_wake.wait(timeout=0.05)
                self._decode_wake.clear()
                continue

            # DSP 链（顺序由 dsp.chain 决定，每级独立开关）
            data = self._process_chain(data)
            with self._lock:
                if self._ring is not None:
                    self._ring.write(data)
                # 当前文件写入坐标跟踪（gapless 提交时换算"上一曲实际帧数"用；
                # 环形缓冲 total_written 跨曲累计且 seek 后清零，不能直接复用）
                self._frames_written_file += data.shape[0]

    def _try_preload_next(self, session: int) -> bool:
        """曲尾预热下一首：解码线程内执行。

        probe/启动 ffmpeg 子进程会阻塞本线程约 100~300ms（网络盘/挂起可更久），
        此时环形缓冲仍有约 1s 余量，音频回调不受影响。阻塞点之后、提交之前
        复查解码会话与会话代数：stop()/load()（手动切曲）会使本次预热作废，
        防止"僵尸提交"污染新会话。成功：切换数据源续写环形缓冲，播放跨界时
        触发 on_track_boundary；失败：置 _gapless_failed 走原曲尾路径。
        """
        try:
            nxt = self.next_provider()
        except Exception:
            nxt = None
        if not nxt:
            self._gapless_failed = True
            return False
        path, headers = nxt
        if not path:
            self._gapless_failed = True
            return False
        try:
            new_file = FFmpegAudioFile(path, headers=headers,
                                       target_samplerate=self._target_rate,
                                       resampler=self._resampler_name)
        except Exception:
            self._gapless_failed = True
            return False
        if (new_file.samplerate != self._samplerate
                or new_file.channels != self._channels):
            try:
                new_file.close()
            except Exception:
                pass
            self._gapless_failed = True
            return False
        # 阻塞点结束：复查会话有效性（stop() 递增会话号使本线程过期）
        if session != self._decode_session or not self._decode_running:
            try:
                new_file.close()
            except Exception:
                pass
            return False
        # 预热期间收到 pending seek：放弃无缝衔接，让 seek 作用于当前曲目
        with self._lock:
            pending_seek = self._seek_target is not None
        if pending_seek:
            try:
                new_file.close()
            except Exception:
                pass
            self._gapless_failed = True
            return False
        old_file = self._file
        old_path = self._path
        committed = False
        with self._lock:
            # 提交原子化 + 锁内终检：身份字段与边界序号一次性发布。
            # 920 行的锁外检查与真正提交之间存在窗口，stop()/load() 可在
            # 期间开启新会话并复位状态；旧实现此时仍无条件发布过期
            # boundary_write（新 ring 坐标失配，可能数分钟后误触发跨界簿记），
            # 且 load() 复用分支会因此拿到孤儿 ffmpeg 子进程。
            if session == self._decode_session and self._decode_running:
                # 上一曲实际解码帧数必须用"当前文件写入坐标"（解码循环逐块
                # 累加）。ring.total_written 跨曲累计，第二首起该值虚增，
                # 边界锚定会随之失真
                self._file = new_file
                self._path = path
                self._headers = headers
                self._prev_path = old_path
                self._prev_total_frames = self._frames_written_file
                self._frames_written_file = 0  # 新文件从头开始写
                self._prev_duration_sec = (self._prev_total_frames / self._samplerate
                                           if self._samplerate else 0.0)
                self._duration_frames = len(new_file)
                self._preloaded_path = path
                # 边界序号 = 新曲第一个 PCM 帧在环形缓冲累计写入坐标中的位置；
                # 复位跨界标志：连续无缝换曲时下一次跨界必须重新检测，
                # 否则第二首起簿记与 position 段基准全部失效（时间越走越大）
                self._boundary_write = self._ring.total_written if self._ring else 0
                self._boundary_fired = False
                committed = True
        if not committed:
            # 已被新会话取代：关闭新文件防止子进程泄漏，旧文件的关闭
            # 交给触发 stop() 的路径处理（此处再动 self._file 会踩新会话）
            try:
                new_file.close()
            except Exception:
                pass
            return False
        self._reset_fx_states()
        # 新曲响度/电平匹配分析（入口内部 RG tag 优先，无 tag 回退整曲测量）
        self._start_loudness_analysis(path, headers=headers)
        if old_file is not None:
            try:
                old_file.close()
            except Exception:
                pass
        return True

    def _dsp_stat_update(self, name: str, before: np.ndarray, after: np.ndarray) -> None:
        """按块更新 DSP 单级能量/峰值统计（解码线程内低开销近似诊断）。

        delta_db 是模块输出 RMS 与输入 RMS 的差：正值表示该级净增能，
        负值表示净衰减。它不是严格频响，但足以定位多段压缩、动态 EQ、
        响度补偿或限幅器是否在音乐播放中持续显著介入。
        """
        if before is None or after is None or before.size == 0 or after.size == 0:
            return
        try:
            b64 = before.astype(np.float64, copy=False)
            a64 = after.astype(np.float64, copy=False)
            bsq = float(np.sum(b64 * b64))
            asq = float(np.sum(a64 * a64))
            if bsq <= 1e-12 or asq <= 1e-12:
                return
            st = self._dsp_stats.setdefault(name, {
                "blocks": 0, "delta_sum_db": 0.0, "delta_peak_pos_db": 0.0,
                "delta_peak_neg_db": 0.0, "out_peak_lin": 0.0,
            })
            delta = 10.0 * np.log10(max(asq / bsq, 1e-12))
            st["blocks"] += 1
            st["delta_sum_db"] += float(delta)
            st["delta_peak_pos_db"] = max(st["delta_peak_pos_db"], float(delta))
            st["delta_peak_neg_db"] = min(st["delta_peak_neg_db"], float(delta))
            st["out_peak_lin"] = max(st["out_peak_lin"], float(np.max(np.abs(a64))))
        except Exception:
            pass

    def _dsp_stats_snapshot(self) -> dict:
        out = {}
        for name, st in self._dsp_stats.items():
            blocks = max(1, int(st.get("blocks", 0)))
            out[name] = {
                "avg_delta_db": round(float(st.get("delta_sum_db", 0.0)) / blocks, 2),
                "peak_pos_db": round(float(st.get("delta_peak_pos_db", 0.0)), 2),
                "peak_neg_db": round(float(st.get("delta_peak_neg_db", 0.0)), 2),
                "out_peak_db": round(20.0 * np.log10(max(float(st.get("out_peak_lin", 0.0)), 1e-9)), 2),
            }
        return out

    def _native_dsp_meters(self) -> dict:
        """收集各非线性/动态模块的原生衰减与失真统计。"""
        meters = {}
        if self.limiter is not None:
            meters["limiter"] = {
                "peak_gr_db": round(float(getattr(self.limiter, "peak_gr_db", 0.0)), 2),
                "avg_gr_db": round(float(getattr(self.limiter, "avg_gr_db", 0.0)), 3),
                "true_peak_db": round(float(getattr(self.limiter, "true_peak_db", float("-inf"))), 2),
                "active_samples": int(getattr(self.limiter, "active_samples", 0)),
            }
        if self.multiband is not None and hasattr(self.multiband, "meter"):
            try:
                meters["multiband"] = self.multiband.meter()
            except Exception:
                pass
        if self.dynamic_eq is not None:
            meters["dynamic_eq"] = {
                "peak_gr_db": round(float(getattr(self.dynamic_eq, "peak_gr_db", 0.0)), 2),
                "avg_gr_db": round(float(getattr(self.dynamic_eq, "avg_gr_db", 0.0)), 3),
            }
        if self.exciter is not None:
            meters["exciter"] = {
                "last_nonlinear_db": round(float(getattr(self.exciter, "last_nonlinear_db", float("-inf"))), 2),
                "peak_nonlinear_db": round(float(getattr(self.exciter, "peak_nonlinear_db", float("-inf"))), 2),
                "avg_nonlinear_db": round(float(getattr(self.exciter, "avg_nonlinear_db", float("-inf"))), 2),
                "added_peak_lin": round(float(getattr(self.exciter, "nonlinear_peak_lin", 0.0)), 5),
            }
        if self.softclip_samples:
            meters["output_softclip"] = {"saturated_samples": int(self.softclip_samples)}
        return meters

    def _process_chain(self, data: np.ndarray) -> np.ndarray:
        """按 dsp.chain 顺序执行启用的 DSP 模块（全程 float64，链尾统一转回 float32）。

        逐模块隔离异常：某一级处理失败（如热重载竞态下状态短暂不一致）时
        跳过该级直通，绝不让异常逃出解码线程导致播放永久静音。
        """
        chain = self.dsp_config.chain if self.dsp_config else []
        if not chain:
            return data
        in_dtype = data.dtype
        work = data.astype(np.float64, copy=False)
        for name in chain:
            before = work
            try:
                if name == "eq":
                    if self.equalizer and self.equalizer.enabled:
                        work = self.equalizer.process(work)
                elif name == "vbe":
                    if self.vbe and self.vbe.enabled:
                        work = self.vbe.process(work)
                elif name == "exciter":
                    if self.exciter and self.exciter.enabled:
                        work = self.exciter.process(work)
                elif name == "multiband":
                    if self.multiband and self.multiband.enabled:
                        work = self.multiband.process(work)
                elif name == "sbr":
                    if self.sbr and self.sbr.enabled:
                        work = self.sbr.process(work)
                elif name == "dynamic_eq":
                    if self.dynamic_eq and self.dynamic_eq.enabled:
                        work = self.dynamic_eq.process(work)
                elif name == "transient":
                    if self.transient and self.transient.enabled:
                        work = self.transient.process(work)
                elif name == "widener":
                    if self.widener and self.widener.enabled:
                        work = self.widener.process(work)
                elif name == "convolver":
                    if self.convolver and self.convolver.enabled:
                        work = self.convolver.process(work)
                elif name == "crossfeed":
                    if self.crossfeed and self.crossfeed.enabled:
                        work = self.crossfeed.process(work)
                elif name == "adaptive_loudness":
                    if self.adaptive_loudness and self.adaptive_loudness.enabled:
                        self.adaptive_loudness.set_volume(self.volume)
                        work = self.adaptive_loudness.process(work)
                elif name == "loudness":
                    work = self._apply_loudness_gain(work)
                elif name == "limiter":
                    if self.limiter and self.limiter.enabled:
                        # 仅在音量 > 1.0 时下压阈值保天花板；音量 <= 1.0 时不放宽超过基础阈值，
                        # 避免播放中途调大音量导致环形缓冲内已放宽的数据瞬间削波
                        vol = max(1.0, float(self.volume))
                        self.limiter.set_threshold(self._lim_base_threshold / vol)
                        work = self.limiter.process(work)
                self._dsp_stat_update(name, before, work)
            except Exception:
                # 单级失败：跳过该级（保留原始数据），计数供诊断
                self._dsp_process_errors += 1
                continue
        return work.astype(in_dtype, copy=False)

    def _apply_loudness_gain(self, data: np.ndarray) -> np.ndarray:
        """响度/电平匹配增益，块内线性斜坡过渡，避免音量跳变爆音"""
        target = self._loudness_gain_linear
        current = self._current_gain
        if target == current:
            if target != 1.0:
                data = data * target
            return data
        # 块内从当前增益线性过渡到目标增益（一个解码块 ≈ 93ms）
        n = data.shape[0]
        ramp = np.linspace(current, target, n, dtype=np.float32)
        data = data * ramp[:, np.newaxis]
        self._current_gain = target
        return data

    def _reset_fx_states(self):
        """seek 后清空所有 DSP 模块的流式状态，并复位增益斜坡"""
        if self.equalizer:
            self.equalizer.reset()
        if self.vbe:
            self.vbe.reset()
        if self.exciter:
            self.exciter.reset()
        if self.multiband:
            self.multiband.reset()
        if self.sbr:
            self.sbr.reset()
        if self.dynamic_eq:
            self.dynamic_eq.reset()
        if self.transient:
            self.transient.reset()
        if self.widener:
            self.widener.reset()
        if self.convolver:
            self.convolver.reset()
        if self.crossfeed:
            self.crossfeed.reset()
        if self.adaptive_loudness:
            self.adaptive_loudness.reset()
        if self.limiter:
            self.limiter.reset()
        self._current_gain = self._loudness_gain_linear
        self._dsp_stats.clear()
        self.softclip_samples = 0

    def pause(self):
        if self.state == PlayState.PLAYING:
            # 用户侧立即置暂停（UI/统计同步），引擎侧进入淡出流程：
            # 回调把门控在 fade_ms 内斜坡到 0 后才落 PAUSED 静默，
            # 期间环形缓冲存量照常消费——暂停在听觉上即时且平滑
            self.state = PlayState.PAUSED
            self._engine_fadeout = True

    def resume(self):
        if self.state == PlayState.PAUSED:
            self.state = PlayState.PLAYING
            self._engine_state = PlayState.PLAYING
            self._engine_fadeout = False
            self._decode_wake.set()

    def toggle_pause(self):
        if self.state == PlayState.PLAYING:
            self.pause()
        elif self.state == PlayState.PAUSED:
            self.resume()

    def stop(self):
        # 诊断日志：切歌失同步排查——谁在无切歌时递增播放代数（确认根因后移除）
        import traceback as _tb
        _stk = "".join(_tb.format_stack(limit=6)[:-1])
        log_warning(f"[diag] stop()调用 gen={self._playback_generation} "
                    f"path={self._path!r}\n{_stk.strip()}")
        self.state = PlayState.STOPPED
        # 先停解码线程，再关闭文件（避免线程读到已关闭的管道）。
        # 递增会话号 + 播放代数：预热阻塞中的线程醒来即失效，
        # 已 spawn 的边界回调线程也会因代数失配被 app 侧放弃。
        self._decode_running = False
        self._decode_session += 1
        self._playback_generation += 1
        self._decode_wake.set()
        if self._decode_thread is not None:
            self._decode_thread.join(timeout=2.0)
            self._decode_thread = None
        self._engine_fadeout = False
        if self._stream is not None:
            with self._lock:
                draining = (self._ring is not None
                            and self._ring.available > 0)
                if draining:
                    fade_frames = int(self._samplerate * self._fade_ms / 1000.0)
                    self._ring.fade_out_truncate(fade_frames)
                    self._engine_draining = True
                    stream = self._stream
                    drain_timeout = (self._ring.available / max(self._samplerate, 1)
                                     + 0.3)

                    def _close_later(s=stream, timeout=drain_timeout):
                        time.sleep(min(timeout, 2.0))
                        with self._lock:
                            if self._stream is not s:
                                return  # 已被 _open_stream 认领关闭
                            self._stream = None
                        try:
                            s.stop()
                            s.close()
                        except Exception:
                            pass

                    threading.Thread(target=_close_later, daemon=True).start()
                else:
                    stream = self._stream
                    self._stream = None
            if not draining:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        if self._file is not None:
            try:
                self._file.close()
            except Exception:
                pass
            self._file = None
        # 复位进度，避免加载失败后残留上一首的 position 被统计误读
        self._frames_played = 0
        self._frames_listened = 0
        self._seek_target = None
        # gapless 预热状态复位（load 的复用分支已在 stop 前暂存预热文件）
        self._preloaded_path = None
        self._boundary_write = None
        self._boundary_fired = False
        self._pos_boundary = 0
        self._listened_boundary = 0
        self._prev_path = ""
        self._prev_duration_sec = 0.0
        self._prev_total_frames = 0
        self._frames_written_file = 0
        self._gapless_failed = False
        with self._pp_cv:
            if self._pp_cancel_cur is not None and self._pp_cur_prio >= 1:
                self._pp_cancel_cur.set()

    def seek(self, seconds: float):
        if self._file is None:
            return
        target_frame = int(max(0, min(seconds, self.duration_sec)) * self._samplerate)
        # seek 由解码线程执行（网络流 seek 的阻塞不再影响音频回调）
        with self._lock:
            self._seek_target = target_frame
        self._decode_wake.set()

    def seek_relative(self, delta_seconds: float):
        self.seek(self.position_sec + delta_seconds)

    def set_volume(self, vol: float):
        self.volume = float(np.clip(vol, 0.0, 1.5))

    def volume_relative(self, delta: float):
        self.set_volume(self.volume + delta)

    def set_balance(self, balance: float):
        """声道平衡 -1.0(全左)~+1.0(全右)，0 居中；回调末端应用"""
        self._balance = float(np.clip(balance, -1.0, 1.0))

    def set_mono(self, mono: bool):
        """单声道混音开关（优先于 balance 生效）"""
        self._mono_mix = bool(mono)

    def set_output_config(self, output_config):
        """热重载输出配置（device 模式与重采样器变化在下次 load 生效）。

        自动探测的混音率同时清缓存重探：热重载后可感知设备插拔导致的
        混音率变化（否则 _detected_rate 会一直沿用旧值直到重启）。
        """
        self.output_config = output_config
        self._resampler_name = getattr(output_config, "resampler", "swr") or "swr"
        self._device_rate_override = int(getattr(output_config, "device_rate", 0) or 0)
        self._device_rate_mode = (getattr(output_config, "samplerate_mode", "auto")
                                  == "device")
        self._detected_rate = 0  # 强制重新探测（感知设备插拔）
        self._detect_target_rate()

    def reopen_output_stream(self) -> bool:
        """热重建音频输出流以无缝切换到新的输出设备（保持当前解码与播放进度）。"""
        if self._stream is None:
            self._detected_rate = 0
            return False
        was_playing = self.state == PlayState.PLAYING
        self._detected_rate = 0
        try:
            self._close_stream()
            self._open_stream()
            if not was_playing and self._stream is not None:
                self._stream.stop()
            return True
        except Exception as e:
            log_warning(f"切换输出设备重开音频流失败: {e}")
            return False

    def chain_info(self) -> dict:
        """当前音频链路保真度信息（供 UI 链路状态行 / 诊断）"""
        chain = self.dsp_config.chain if self.dsp_config else []
        active = []
        if "eq" in chain and self.equalizer and self.equalizer.enabled:
            active.append("EQ")
        if "convolver" in chain and self.convolver and self.convolver.enabled:
            active.append("卷积")
        if "vbe" in chain and self.vbe and self.vbe.enabled:
            active.append("VBE")
        if "exciter" in chain and self.exciter and self.exciter.enabled:
            active.append("激励")
        if "multiband" in chain and self.multiband and self.multiband.enabled:
            active.append("多段")
        if "sbr" in chain and self.sbr and self.sbr.enabled:
            active.append("SBR")
        if "dynamic_eq" in chain and self.dynamic_eq and self.dynamic_eq.enabled:
            active.append("动态EQ")
        if "transient" in chain and self.transient and self.transient.enabled:
            active.append("瞬态")
        if "widener" in chain and self.widener and self.widener.enabled:
            active.append("声场")
        if "crossfeed" in chain and self.crossfeed and self.crossfeed.enabled:
            active.append("交叉馈送")
        if "adaptive_loudness" in chain and self.adaptive_loudness and self.adaptive_loudness.enabled:
            active.append("等响")
        if "loudness" in chain and self.loudness_enabled:
            active.append("响度")
        if "limiter" in chain and self.limiter and self.limiter.enabled:
            active.append("限幅")
        src_rate = getattr(self._file, "source_samplerate", 0) or self._samplerate
        resampled = bool(src_rate and self._samplerate and src_rate != self._samplerate)
        return {
            "source_rate": src_rate,
            "out_rate": self._samplerate,
            "channels": self._channels,
            "resampled": resampled,
            "resampler": self._resampler_name if resampled else "",
            "modules": active,
            "eq_preamp_db": self._eq_preamp if self.equalizer and self.equalizer.enabled else None,
            "gain_db": self.loudness_gain_db,
            "balance": self._balance,
            "mono": self._mono_mix,
            "output_mode": self._output_mode,
            "output_device": self._output_device_name,
            "exclusive_error": self._exclusive_error,
            "gapless_ready": self.gapless_enabled and self._preloaded_path is not None,
            "underruns": self.underruns,
            "dsp_stats": self._dsp_stats_snapshot(),
            "dsp_meters": self._native_dsp_meters(),
            "auto_tune": self._last_auto_tune_summary,
        }

    # ---------- DSP 控制接口 ----------
    def set_eq_bands(self, bands_db, q_values=None):
        if self.equalizer:
            self.equalizer.set_bands(bands_db, q_values=q_values)

    def toggle_eq(self):
        if self.equalizer:
            self.equalizer.enabled = not self.equalizer.enabled
            self._start_loudness_analysis(self._path, headers=self._headers)
            return self.equalizer.enabled
        return False

    def toggle_loudness(self):
        self.loudness_enabled = not self.loudness_enabled
        self._start_loudness_analysis(self._path, headers=self._headers)
        return self.loudness_enabled

    def set_loudness_target(self, lufs: float):
        self.loudness_target_lufs = float(lufs)
        self._start_loudness_analysis(self._path, headers=self._headers)

    def toggle_vbe(self):
        self.vbe_enabled = not self.vbe_enabled
        if self.vbe_enabled and self.vbe is None and _HAS_VBE:
            self._init_dsp_modules()
        if self.vbe is not None:
            self.vbe.enabled = self.vbe_enabled
        self._start_loudness_analysis(self._path, headers=self._headers)
        return self.vbe_enabled

    def set_vbe_gain(self, db: float):
        if self.vbe:
            self.vbe.gain = float(10 ** (db / 20.0))

    def toggle_exciter(self):
        self.exciter_enabled = not self.exciter_enabled
        if self.exciter_enabled and self.exciter is None and _HAS_EXCITER:
            self._init_dsp_modules()
        if self.exciter is not None:
            self.exciter.enabled = self.exciter_enabled
        self._start_loudness_analysis(self._path, headers=self._headers)
        return self.exciter_enabled

    def toggle_widener(self):
        self.widener_enabled = not self.widener_enabled
        if self.widener_enabled and self.widener is None and _HAS_WIDENER:
            self._init_dsp_modules()
        if self.widener is not None:
            self.widener.enabled = self.widener_enabled
        self._start_loudness_analysis(self._path, headers=self._headers)
        return self.widener_enabled

    def toggle_limiter(self):
        self.limiter_enabled = not self.limiter_enabled
        if self.limiter_enabled and self.limiter is None and _HAS_LIMITER:
            self._init_dsp_modules()
        if self.limiter is not None:
            self.limiter.enabled = self.limiter_enabled
        self._start_loudness_analysis(self._path, headers=self._headers)
        return self.limiter_enabled
