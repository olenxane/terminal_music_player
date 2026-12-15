"""配置文件加载与解析"""
from __future__ import annotations
import os
import copy
from dataclasses import dataclass, field
from typing import Any

try:
    import yaml
except ImportError:
    yaml = None

from .autoeq import parse_parametric_eq_file


DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.yaml")

BAND_FREQS = ["31Hz", "62Hz", "125Hz", "250Hz", "500Hz", "1kHz",
              "2kHz", "4kHz", "8kHz", "16kHz"]
BAND_CENTER_HZ = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
DEFAULT_Q_VALUES = [1.0, 1.0, 1.0, 1.0, 2.5, 1.0, 1.0, 1.0, 4.0, 1.0]

# 30 段 1/3 倍频程（ISO 中心频率，20Hz~16kHz），peaking EQ 对应 Q≈4.32
BAND_FREQS_30 = ["20Hz", "25Hz", "31.5Hz", "40Hz", "50Hz", "63Hz", "80Hz",
                 "100Hz", "125Hz", "160Hz", "200Hz", "250Hz", "315Hz", "400Hz",
                 "500Hz", "630Hz", "800Hz", "1kHz", "1.25kHz", "1.6kHz",
                 "2kHz", "2.5kHz", "3.15kHz", "4kHz", "5kHz", "6.3kHz",
                 "8kHz", "10kHz", "12.5kHz", "16kHz"]
BAND_CENTER_HZ_30 = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250,
                     315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500,
                     3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000]
DEFAULT_Q_VALUES_30 = [4.32] * 30


def band_table(band_count: int):
    """按段数返回 (频段标签, 中心频率, 默认Q) 三元组；未知段数回退 10 段"""
    if band_count == 30:
        return BAND_FREQS_30, BAND_CENTER_HZ_30, DEFAULT_Q_VALUES_30
    return BAND_FREQS, BAND_CENTER_HZ, DEFAULT_Q_VALUES


def interp_bands(vals, src_freqs, dst_freqs):
    """把频段增益按对数频率线性插值到新频段表（预设跨段数复用用）"""
    import math
    if len(vals) != len(src_freqs):
        return [0.0] * len(dst_freqs)
    out = []
    for f in dst_freqs:
        lf = math.log10(max(f, 1e-1))
        if lf <= math.log10(src_freqs[0]):
            out.append(float(vals[0]))
            continue
        if lf >= math.log10(src_freqs[-1]):
            out.append(float(vals[-1]))
            continue
        for i in range(len(src_freqs) - 1):
            f0, f1 = src_freqs[i], src_freqs[i + 1]
            l0, l1 = math.log10(f0), math.log10(f1)
            if l0 <= lf <= l1:
                t = (lf - l0) / (l1 - l0) if l1 > l0 else 0.0
                out.append(float(vals[i] + t * (vals[i + 1] - vals[i])))
                break
    return out

class ConfigError(Exception):
    pass


def _minimal_yaml_load(text: str) -> dict:
    """极简 YAML 兜底解析器（仅当 PyYAML 不可用时使用）。
    """
    raise ConfigError(
        "未安装 PyYAML，无法解析配置文件。请先运行: pip install pyyaml"
    )


def load_raw_config(path: str) -> dict:
    if not os.path.exists(path):
        raise ConfigError(f"配置文件不存在: {path}")
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    if yaml is not None:
        data = yaml.safe_load(text)
    else:
        data = _minimal_yaml_load(text)
    if not isinstance(data, dict):
        raise ConfigError("配置文件格式错误：根节点必须是一个映射(dict)")
    return data


@dataclass
class ThemeColors:
    key: str
    name: str
    primary: str
    secondary: str
    accent: str
    text: str
    dim: str
    bg_bar: str
    spectrum_gradient: list
    lyric_current: str
    lyric_context: str


@dataclass
class EqualizerConfig:
    enabled: bool
    bands_db: list  # 频段增益, 单位 dB, 顺序与 band_table(band_count) 一致
    q_values: list  # 每个频段的 Q 值
    preset: str = "custom"
    band_count: int = 10  # 10 段或 30 段（1/3 倍频程）
    preamp_db: float = 0.0  # EQ 前级增益 ±24dB，给大增益频段留动态余量
    autoeq_file: str = ""  # AutoEq 预设文件
    autoeq_model: str = ""  # 内置 AutoEq 耳机型号 ID 或名称（autoeq_file 为空时生效）
    autoeq_bands: list = field(default_factory=list)  # AutoEq 解析产物
    autoeq_preamp_db: float = 0.0  # AutoEq 预设自带的 Preamp
    warnings: list = field(default_factory=list)


@dataclass
class LyricsConfig:
    fuzzy_match: bool = True
    fuzzy_threshold: float = 0.55
    offset_ms: int = 0
    context_lines: int = 2
    lyrics_dir: str = ""


@dataclass
class SpectrumConfig:
    bars: int = 48
    fft_size: int = 2048
    smoothing: float = 0.6
    min_db: float = -60
    max_db: float = 0
    style: str = "blocks"
    height: int = 4  # 频谱行数，1~5
    height_scale: float = 1.0  # 高度缩放因子，<1 变矮 >1 变高
    zhanwei_char: str = "▁"  # 未填充格位的占位字符，默认 ▁
    enabled: bool = True  # 是否默认显示频谱


@dataclass
class MarqueeConfig:
    enabled: bool = True          # 标题超宽时是否开启截断滚动（关闭则静态截断加 …）
    hold_secs: float = 5.0        # 每轮滚动前截断态停留秒数
    step_interval: float = 0.3    # 每滚动一列的秒数
    gap_cols: int = 4             # 两轮滚动之间的空隙列数


@dataclass
class PlaybackConfig:
    default_volume: float = 0.8
    fade_ms: int = 150
    playlist_mode: str = "sequential"
    ui_fps: int = 20
    ui_width: int = 0             # 最大宽度，0 为不限制、跟随终端宽度
    marquee: MarqueeConfig = field(default_factory=MarqueeConfig)
    gapless: bool = False          # 曲尾预启动下一首解码，无缝衔接
    balance: float = 0.0           # 声道平衡 -1.0(全左)~+1.0(全右)，0 居中
    mono: bool = False             # 单声道混音
    show_chain_info: bool = False  # 在界面显示音频链路保真度信息行


@dataclass
class LoudnessConfig:
    enabled: bool = False
    target_lufs: float = -16.0
    source: str = "analysis"       # analysis=整曲实时测量(原行为) / replaygain=优先读文件 RG tag，缺失回退测量
    rg_reference_lufs: float = -18.0  # ReplayGain tag 的参考响度（RG 标准 89dB ≈ -18 LUFS）
    cache: bool = True             # 磁盘缓存


@dataclass
class VbeConfig:
    enabled: bool = False
    gain_db: float = -9.0   # 默认显著收敛：低频谐波只做小扬声器补偿，避免二次母带浑浊


@dataclass
class LimiterConfig:
    enabled: bool = False
    threshold_db: float = -1.0
    release_ms: float = 50.0


@dataclass
class ExciterConfig:
    """谐波激励器：对高频段做软饱和，增加人声/高频光泽"""
    enabled: bool = True
    freq_hz: float = 3500.0   # 激励起始频率
    mix: float = 0.15         # 谐波混合比例 0~0.5
    drive: float = 2.0        # 软饱和驱动 0.5~4.0，越低越干净


@dataclass
class WidenerConfig:
    """声场展宽器：M/S 立体声扩展，低频自动保持居中；8×8 Hadamard FDN 混响"""
    enabled: bool = True
    width: float = 1.3        # 展宽系数 1.0(原始)~2.0
    hp_freq_hz: float = 250.0  # 侧通道高通截止，低于此频率保持单声道
    room_mix: float = 0.0     # 房间混响湿量 0~1，默认关闭
    room_predelay_ms: float = 18.0
    room_decay: float = 0.45
    room_damping: float = 0.5


@dataclass
class ConvolverConfig:
    """FFT 分段卷积引擎：支持 1ch / 2ch / 4ch True Stereo WAV 脉冲响应"""
    enabled: bool = False
    ir_path: str = ""
    mix: float = 1.0
    gain_db: float = 0.0
    auto_normalize: bool = True
    block_size: int = 1024


@dataclass
class CrossfeedConfig:
    """耳机交叉馈送：BS2B 互补网络 + ITD 微延迟，缓解耳机头中效应"""
    enabled: bool = False
    fcut_hz: float = 700.0
    feed_db: float = 4.5
    itd_ms: float = 0.25


@dataclass
class AdaptiveLoudnessConfig:
    """ISO 226 等响度动态补偿：小音量自动补低高频，大音量自动归零"""
    enabled: bool = False
    ref_volume: float = 0.85
    max_bass_db: float = 3.0    # 默认温和补偿，避免与 VBE/EQ 低频增强叠加轰头
    max_treble_db: float = 1.5


@dataclass
class MultibandConfig:
    """3 段 LR4 多段动态处理器（低音紧致弹性 + 人声清亮靠前 + 高频通透去齿音）"""
    enabled: bool = False
    preset: str = "master_hd"   # master_hd / clear_vocal / deep_bass / custom
    low_hz: float = 180.0
    high_hz: float = 3500.0
    mix: float = 1.0


@dataclass
class DynamicEqConfig:
    """动态 EQ（De-esser 齿音动态抑制 + 可选低频动态托举）"""
    enabled: bool = False
    deess_freq_hz: float = 6500.0
    deess_threshold_db: float = -20.0
    deess_max_cut_db: float = 3.0
    bass_punch_db: float = 0.0
    deess_ratio_threshold_db: float = 6.0  # 齿音/人声主体相对频谱门限；0=旧版纯绝对电平


@dataclass
class TransientShaperConfig:
    """双包络瞬态整形器（Attack 起音 + Sustain 延音）"""
    enabled: bool = False
    attack_db: float = 1.5
    sustain_db: float = 0.0


@dataclass
class SbrConfig:
    """频谱截断检测 + 轻量级 SBR 高频重建"""
    enabled: bool = False
    mix: float = 0.25
    auto_detect: bool = True
    manual_cutoff_hz: float = 15500.0


# DSP 链默认顺序：先响度归一化留出动态余量，再依次整形/高频重建/动态/瞬态/声场，末端限幅兜底
DEFAULT_DSP_CHAIN = [
    "loudness", "eq", "convolver", "vbe", "exciter", "sbr",
    "dynamic_eq", "transient", "multiband", "widener", "crossfeed",
    "adaptive_loudness", "limiter",
]
# 合法模块名集合（chain 校验用）
DSP_CHAIN_MODULES = set(DEFAULT_DSP_CHAIN)


@dataclass
class OutputConfig:
    """输出链路配置（Windows 共享模式，与系统其他音频播放共存）。

    device 模式的意义：源采样率(如 44.1k)与混音率(如 48k)不一致时，
    系统混音器会做一次质量未知的 SRC；device 模式改为在解码侧用高质量
    重采样器(soxr)一步到位，混音器直通不再二次重采样。
    """
    samplerate_mode: str = "auto"  # auto=输出流跟随源采样率(原行为) / device=解码侧重采样到设备混音率
    resampler: str = "swr"         # 重采样器: soxr(高质量) / swr(ffmpeg 默认)；soxr 不可用时自动回退
    device_rate: int = 0           # 设备混音率，0=自动探测默认输出设备；>0=手动指定
    device: str = ""               # 输出设备名称子串（不区分大小写），空=系统默认设备
    exclusive: bool = False        # WASAPI 独占模式：绕过系统混音器，期间其他应用无法发声
    auto_switch_device: bool = True  # 系统默认输出设备变化时自动无缝切换输出流
    profile_isolation: bool = False  # 配置隔离开关：开启后记忆不同输出设备的独立音质配置并自动切换


@dataclass
class AutoTuneConfig:
    """内容感知自适应调音：根据单曲明暗度/低频占比/动态/声场自动微调 DSP"""
    enabled: bool = False
    strength: float = 0.6  # 自适应介入强度 0.0~1.0


@dataclass
class DspConfig:
    scene: str = "custom"  # 场景互斥预设: custom/hifi_direct/master_hd/clear_vocal/spatial_cinema/night_warm
    auto_tune: AutoTuneConfig = field(default_factory=AutoTuneConfig)
    loudness: LoudnessConfig = field(default_factory=LoudnessConfig)
    vbe: VbeConfig = field(default_factory=VbeConfig)
    limiter: LimiterConfig = field(default_factory=LimiterConfig)
    exciter: ExciterConfig = field(default_factory=ExciterConfig)
    sbr: SbrConfig = field(default_factory=SbrConfig)
    dynamic_eq: DynamicEqConfig = field(default_factory=DynamicEqConfig)
    transient: TransientShaperConfig = field(default_factory=TransientShaperConfig)
    multiband: MultibandConfig = field(default_factory=MultibandConfig)
    widener: WidenerConfig = field(default_factory=WidenerConfig)
    convolver: ConvolverConfig = field(default_factory=ConvolverConfig)
    crossfeed: CrossfeedConfig = field(default_factory=CrossfeedConfig)
    adaptive_loudness: AdaptiveLoudnessConfig = field(default_factory=AdaptiveLoudnessConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    chain: list = field(default_factory=lambda: list(DEFAULT_DSP_CHAIN))
    chain_invalid: list = field(default_factory=list)  # chain 中被丢弃的非法项，供上层告警


@dataclass
class OnlineMusicConfig:
    qq_quality: int = 320          # 128 或 320
    wy_quality: str = "exhigh"     # standard/higher/exhigh/lossless/hires
    bi_quality: int = 320          # B站音频音质上限：320=尽力最高(实际192K)/192/132/64
    download_dir: str = "download_musics"  # 在线歌曲下载目录；相对路径以程序目录为基准，空 = 当前工作目录


def _norm_bind_key(value, default: str) -> str:
    """归一化按键绑定：space→空格，tab→\\t，其余取小写单字符"""
    v = str(value or "").strip().lower()
    if not v:
        return default
    if v == "space":
        return " "
    if v == "tab":
        return "\t"
    return v[0]


@dataclass
class KeyBindingsConfig:
    quit: str = "q"
    selector: str = "\t"
    online: str = "o"
    play_pause: str = " "
    next: str = "n"
    prev: str = "p"
    spectrum: str = "s"
    theme: str = "t"
    mode: str = "m"
    reload: str = "r"
    download: str = "d"
    dir_setup: str = "u"
    exciter: str = "e"   # 切换谐波激励器
    widener: str = "w"   # 切换声场展宽器


def _load_keybindings(raw: dict) -> KeyBindingsConfig:
    kb_raw = raw.get("keybindings", {}) or {}
    defaults = KeyBindingsConfig()
    kb = KeyBindingsConfig()
    for field_name in vars(defaults):
        setattr(kb, field_name,
                _norm_bind_key(kb_raw.get(field_name),
                               getattr(defaults, field_name)))
    return kb


@dataclass
class AppConfig:
    music_dirs: list
    equalizer: EqualizerConfig
    lyrics: LyricsConfig
    spectrum: SpectrumConfig
    playback: PlaybackConfig
    dsp: DspConfig
    theme: ThemeColors
    all_themes: dict
    raw: dict
    path: str
    online_music: OnlineMusicConfig = field(default_factory=OnlineMusicConfig)
    keybindings: KeyBindingsConfig = field(default_factory=KeyBindingsConfig)
    config_group: str = "custom"          # 当前完整配置组 id（custom 表示主配置/自定义组）
    root_path: str = ""                    # 主 config.yaml 路径；path 是当前生效的完整配置文件

    def theme_names(self):
        return list(self.all_themes.keys())


def _build_theme(key: str, raw: dict) -> ThemeColors:
    return ThemeColors(
        key=key,
        name=raw.get("name", key),
        primary=raw.get("primary", "#ffffff"),
        secondary=raw.get("secondary", "#cccccc"),
        accent=raw.get("accent", "#ffcc00"),
        text=raw.get("text", "#e0e0e0"),
        dim=raw.get("dim", "#666666"),
        bg_bar=raw.get("bg_bar", "#202020"),
        spectrum_gradient=raw.get("spectrum_gradient", ["#666666", "#aaaaaa", "#ffffff"]),
        lyric_current=raw.get("lyric_current", "bold #ffffff"),
        lyric_context=raw.get("lyric_context", "#888888"),
    )


def _resolve_eq_bands(eq_raw: dict) -> list:
    band_count = int(eq_raw.get("band_count", 10) or 10)
    freqs, _, _ = band_table(band_count)
    preset = eq_raw.get("preset", "custom")
    presets = eq_raw.get("presets", {})
    if preset != "custom" and preset in presets:
        vals = presets[preset]
        # 预设段数与目标段数不一致时，按对数频率插值迁移
        if len(vals) != band_count:
            src_freqs = BAND_CENTER_HZ if len(vals) == 10 else BAND_CENTER_HZ_30
            vals = interp_bands(vals, src_freqs, freqs)
    else:
        bands_map = eq_raw.get("bands", {})
        vals = [float(bands_map.get(f, 0)) for f in freqs]
    vals = [float(v) for v in vals]
    if len(vals) != band_count:
        raise ConfigError(f"均衡器必须恰好包含 {band_count} 个频段的数值")
    return vals


def _resolve_eq_q_values(eq_raw: dict) -> list:
    band_count = int(eq_raw.get("band_count", 10) or 10)
    freq_labels, _, default_q = band_table(band_count)
    q_map = eq_raw.get("q_values", {})
    vals = [float(q_map.get(f, dq)) for f, dq in zip(freq_labels, default_q)]
    return vals


def _resolve_music_dirs(raw: dict) -> list:
    """兼容新旧两种写法：
    - 新版: music_dirs: [路径1, 路径2, ...]
    - 旧版: music_dir: "单个路径"（字符串）
    返回去重后的路径列表（原始顺序保留，不在此处校验是否存在）"""
    dirs = []
    multi = raw.get("music_dirs")
    if isinstance(multi, list):
        dirs.extend(str(d).strip() for d in multi if str(d).strip())
    single = raw.get("music_dir")
    if isinstance(single, str) and single.strip():
        dirs.append(single.strip())
    # 去重，保留顺序
    seen = set()
    result = []
    for d in dirs:
        key = os.path.abspath(os.path.expanduser(d))
        if key not in seen:
            seen.add(key)
            result.append(d)
    return result


def save_music_dirs(path: str, music_dirs: list) -> None:
    """把音频目录列表写回配置文件，仅更新 music_dirs 字段（保留其余配置和注释无法完全保留，
    因为 yaml.safe_load 不保留注释；此函数用最小侵入方式重写整份配置）。
    """
    if yaml is None:
        raise ConfigError("未安装 PyYAML，无法写入配置文件。请先运行: pip install pyyaml")
    raw = load_raw_config(path) if os.path.exists(path) else {}
    raw["music_dirs"] = list(music_dirs)
    raw.pop("music_dir", None)  # 迁移到新字段，避免新旧同时存在造成混淆
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False, default_flow_style=False)


def _inside_config_groups_dir(path: str) -> bool:
    try:
        parent = os.path.basename(os.path.dirname(os.path.abspath(path))).lower()
        return parent == "config_groups"
    except Exception:
        return False


def load_config(path: str = DEFAULT_CONFIG_PATH) -> AppConfig:
    """加载生效配置。

    path 指向主 config.yaml 时，会先按 active_config_group 解析到
    config_groups/<组>.yaml；返回的 AppConfig.path 是这份完整配置文件，
    因而热重载、GUI 保存和设备配置快照都以“当前组”为准。测试或外部
    工具直接传入 config_groups 内文件时按原样解析，不再二次跳转。
    """
    root_path = os.path.abspath(path)
    effective_path = os.path.abspath(path)
    group_id = ""
    if not _inside_config_groups_dir(path):
        try:
            from .config_groups import resolve_active_config_path
            group_id, effective_path = resolve_active_config_path(path)
            effective_path = os.path.abspath(effective_path)
        except Exception:
            # 配置组机制异常不能导致播放器完全无法启动：回退主配置原样加载
            group_id = ""
            effective_path = os.path.abspath(path)
    raw = load_raw_config(effective_path)
    cfg = build_config_from_raw(raw, effective_path)
    cfg.config_group = group_id or os.path.splitext(os.path.basename(effective_path))[0]
    cfg.root_path = root_path
    return cfg


def build_config_from_raw(raw: dict, path: str = DEFAULT_CONFIG_PATH) -> AppConfig:
    """由已解析的配置字典构造 AppConfig（供磁盘加载与设备配置隔离热切换共用）。"""
    eq_raw = raw.get("equalizer", {}) or {}
    eq_warnings: list = []
    autoeq_bands: list = []
    autoeq_preamp = 0.0
    # AutoEq 预设导入：外部文件优先，其次内置型号库（解析成功时覆盖手动均衡参数）。
    autoeq_path = str(eq_raw.get("autoeq_file", "") or "").strip()
    autoeq_model = str(eq_raw.get("autoeq_model", "") or "").strip()
    if autoeq_path:
        autoeq_path = os.path.expanduser(autoeq_path)
        if not os.path.isabs(autoeq_path):
            autoeq_path = os.path.join(os.path.dirname(os.path.abspath(path)),
                                       autoeq_path)
        parsed = parse_parametric_eq_file(autoeq_path)
        if parsed is None:
            eq_warnings.append(f"AutoEq 预设解析失败（文件不存在或无有效滤波段）: {autoeq_path}")
        else:
            autoeq_preamp, autoeq_bands, parse_warns = parsed
            eq_warnings.extend(parse_warns)
    elif autoeq_model:
        from .autoeq_db import get_autoeq_db
        preset_obj = get_autoeq_db().get(autoeq_model)
        if preset_obj is None:
            matches = get_autoeq_db().search(autoeq_model, limit=1)
            preset_obj = matches[0] if matches else None
        if preset_obj is None:
            eq_warnings.append(f"内置 AutoEq 耳机型号未找到: {autoeq_model}")
        else:
            autoeq_preamp = preset_obj.preamp_db
            autoeq_bands = list(preset_obj.bands)
    equalizer = EqualizerConfig(
        enabled=bool(eq_raw.get("enabled", True)),
        bands_db=_resolve_eq_bands(eq_raw),
        q_values=_resolve_eq_q_values(eq_raw),
        preset=eq_raw.get("preset", "custom"),
        band_count=int(eq_raw.get("band_count", 10) or 10),
        preamp_db=float(min(max(eq_raw.get("preamp_db", 0.0), -24.0), 24.0)),
        autoeq_file=autoeq_path,
        autoeq_model=autoeq_model,
        autoeq_bands=autoeq_bands,
        autoeq_preamp_db=autoeq_preamp,
        warnings=eq_warnings,
    )

    lyr_raw = raw.get("lyrics", {}) or {}
    lyrics = LyricsConfig(
        fuzzy_match=bool(lyr_raw.get("fuzzy_match", True)),
        fuzzy_threshold=float(lyr_raw.get("fuzzy_threshold", 0.55)),
        offset_ms=int(lyr_raw.get("offset_ms", 0)),
        context_lines=int(lyr_raw.get("context_lines", 2)),
        lyrics_dir=raw.get("lyrics_dir", "") or "",
    )

    spec_raw = raw.get("spectrum", {}) or {}
    spectrum = SpectrumConfig(
        bars=int(spec_raw.get("bars", 48)),
        fft_size=int(spec_raw.get("fft_size", 2048)),
        smoothing=float(spec_raw.get("smoothing", 0.6)),
        min_db=float(spec_raw.get("min_db", -60)),
        max_db=float(spec_raw.get("max_db", 0)),
        style=spec_raw.get("style", "blocks"),
        height=max(1, min(5, int(spec_raw.get("height", 4)))),
        height_scale=max(0.1, float(spec_raw.get("height_scale", 1.0))),
        zhanwei_char=spec_raw.get("zhanwei_char", "▁") or "▁",
        enabled=bool(spec_raw.get("enabled", True)),
    )

    pb_raw = raw.get("playback", {}) or {}
    mq_raw = pb_raw.get("marquee", {}) or {}
    ui_width = int(pb_raw.get("ui_width", 0) or 0)
    playback = PlaybackConfig(
        default_volume=float(pb_raw.get("default_volume", 0.8)),
        fade_ms=int(pb_raw.get("fade_ms", 150)),
        playlist_mode=pb_raw.get("playlist_mode", "sequential"),
        ui_fps=int(pb_raw.get("ui_fps", 20)),
        ui_width=0 if ui_width <= 0 else max(30, ui_width),
        marquee=MarqueeConfig(
            enabled=bool(mq_raw.get("enabled", True)),
            hold_secs=max(0.0, float(mq_raw.get("hold_secs", 5.0))),
            step_interval=max(0.05, float(mq_raw.get("step_interval", 0.3))),
            gap_cols=max(0, int(mq_raw.get("gap_cols", 4))),
        ),
        gapless=bool(pb_raw.get("gapless", False)),
        balance=float(min(max(pb_raw.get("balance", 0.0), -1.0), 1.0)),
        mono=bool(pb_raw.get("mono", False)),
        show_chain_info=bool(pb_raw.get("show_chain_info", False)),
    )

    dsp_raw_orig = raw.get("dsp", {}) or {}
    scene_id = str(dsp_raw_orig.get("scene", "custom") or "custom").strip().lower()
    from .dsp_presets import apply_scene_preset_to_raw, resolve_dsp_conflicts
    dsp_raw = apply_scene_preset_to_raw(dsp_raw_orig, scene_id)
    at_raw = dsp_raw.get("auto_tune", {}) or {}
    loud_raw = dsp_raw.get("loudness", {}) or {}
    vbe_raw = dsp_raw.get("vbe", {}) or {}
    lim_raw = dsp_raw.get("limiter", {}) or {}
    exc_raw = dsp_raw.get("exciter", {}) or {}
    sbr_raw = dsp_raw.get("sbr", {}) or {}
    deq_raw = dsp_raw.get("dynamic_eq", {}) or {}
    trn_raw = dsp_raw.get("transient", {}) or {}
    mb_raw = dsp_raw.get("multiband", {}) or {}
    wid_raw = dsp_raw.get("widener", {}) or {}
    conv_raw = dsp_raw.get("convolver", {}) or {}
    cf_raw = dsp_raw.get("crossfeed", {}) or {}
    al_raw = dsp_raw.get("adaptive_loudness", {}) or {}

    # chain：有序模块列表；非法/重复项丢弃并记录，空缺用默认顺序
    chain = []
    chain_invalid = []
    for name in (dsp_raw.get("chain") or DEFAULT_DSP_CHAIN):
        name = str(name).strip().lower()
        if name not in DSP_CHAIN_MODULES:
            chain_invalid.append(name)
            continue
        if name not in chain:
            chain.append(name)

    exc_mix = float(exc_raw.get("mix", 0.15))
    wid_width = float(wid_raw.get("width", 1.3))
    out_raw = raw.get("output", {}) or {}
    out_mode = str(out_raw.get("samplerate_mode", "auto") or "auto").strip().lower()
    out_resampler = str(out_raw.get("resampler", "swr") or "swr").strip().lower()
    dsp = DspConfig(
        scene=dsp_raw.get("scene", "custom"),
        auto_tune=AutoTuneConfig(
            enabled=bool(at_raw.get("enabled", False)),
            strength=float(min(max(at_raw.get("strength", 0.6), 0.0), 1.0)),
        ),
        loudness=LoudnessConfig(
            enabled=bool(loud_raw.get("enabled", False)),
            target_lufs=float(loud_raw.get("target_lufs", -16.0)),
            source=str(loud_raw.get("source", "analysis") or "analysis").strip().lower(),
            rg_reference_lufs=float(loud_raw.get("rg_reference_lufs", -18.0)),
            cache=bool(loud_raw.get("cache", True)),
        ),
        vbe=VbeConfig(
            enabled=bool(vbe_raw.get("enabled", False)),
            gain_db=float(vbe_raw.get("gain_db", -3.0)),
        ),
        limiter=LimiterConfig(
            enabled=bool(lim_raw.get("enabled", False)),
            threshold_db=float(lim_raw.get("threshold_db", -1.0)),
            release_ms=float(lim_raw.get("release_ms", 50.0)),
        ),
        exciter=ExciterConfig(
            enabled=bool(exc_raw.get("enabled", True)),
            freq_hz=float(min(max(exc_raw.get("freq_hz", 3500.0), 1000.0), 8000.0)),
            mix=float(min(max(exc_mix, 0.0), 0.5)),
            drive=float(min(max(exc_raw.get("drive", 2.0), 0.5), 4.0)),
        ),
        sbr=SbrConfig(
            enabled=bool(sbr_raw.get("enabled", False)),
            mix=float(min(max(sbr_raw.get("mix", 0.25), 0.0), 0.6)),
            auto_detect=bool(sbr_raw.get("auto_detect", True)),
            manual_cutoff_hz=float(min(max(sbr_raw.get("manual_cutoff_hz", 15500.0), 10000.0), 18500.0)),
        ),
        dynamic_eq=DynamicEqConfig(
            enabled=bool(deq_raw.get("enabled", False)),
            deess_freq_hz=float(min(max(deq_raw.get("deess_freq_hz", 6500.0), 3500.0), 10000.0)),
            deess_threshold_db=float(min(max(deq_raw.get("deess_threshold_db", -20.0), -48.0), -6.0)),
            deess_max_cut_db=float(min(max(deq_raw.get("deess_max_cut_db", 3.0), 0.0), 12.0)),
            bass_punch_db=float(min(max(deq_raw.get("bass_punch_db", 0.0), 0.0), 4.0)),
            deess_ratio_threshold_db=float(min(max(deq_raw.get("deess_ratio_threshold_db", 6.0), 0.0), 18.0)),
        ),
        transient=TransientShaperConfig(
            enabled=bool(trn_raw.get("enabled", False)),
            attack_db=float(min(max(trn_raw.get("attack_db", 1.5), -6.0), 6.0)),
            sustain_db=float(min(max(trn_raw.get("sustain_db", 0.0), -6.0), 6.0)),
        ),
        multiband=MultibandConfig(
            enabled=bool(mb_raw.get("enabled", False)),
            preset=str(mb_raw.get("preset", "master_hd") or "master_hd").strip(),
            low_hz=float(min(max(mb_raw.get("low_hz", 180.0), 60.0), 500.0)),
            high_hz=float(min(max(mb_raw.get("high_hz", 3500.0), 1200.0), 8000.0)),
            mix=float(min(max(mb_raw.get("mix", 1.0), 0.0), 1.0)),
        ),
        widener=WidenerConfig(
            enabled=bool(wid_raw.get("enabled", True)),
            width=float(min(max(wid_width, 1.0), 2.0)),
            hp_freq_hz=float(min(max(wid_raw.get("hp_freq_hz", 250.0), 80.0), 500.0)),
            room_mix=float(min(max(wid_raw.get("room_mix", 0.0), 0.0), 1.0)),
            room_predelay_ms=float(min(max(wid_raw.get("room_predelay_ms", 18.0), 0.0), 80.0)),
            room_decay=float(min(max(wid_raw.get("room_decay", 0.45), 0.0), 1.0)),
            room_damping=float(min(max(wid_raw.get("room_damping", 0.5), 0.05), 0.92)),
        ),
        convolver=ConvolverConfig(
            enabled=bool(conv_raw.get("enabled", False)),
            ir_path=str(conv_raw.get("ir_path", "") or "").strip(),
            mix=float(min(max(conv_raw.get("mix", 1.0), 0.0), 1.0)),
            gain_db=float(min(max(conv_raw.get("gain_db", 0.0), -24.0), 24.0)),
            auto_normalize=bool(conv_raw.get("auto_normalize", True)),
            block_size=max(64, int(conv_raw.get("block_size", 1024) or 1024)),
        ),
        crossfeed=CrossfeedConfig(
            enabled=bool(cf_raw.get("enabled", False)),
            fcut_hz=float(min(max(cf_raw.get("fcut_hz", 700.0), 300.0), 2000.0)),
            feed_db=float(min(max(cf_raw.get("feed_db", 4.5), 1.0), 15.0)),
            itd_ms=float(min(max(cf_raw.get("itd_ms", 0.25), 0.0), 1.0)),
        ),
        adaptive_loudness=AdaptiveLoudnessConfig(
            enabled=bool(al_raw.get("enabled", False)),
            ref_volume=float(min(max(al_raw.get("ref_volume", 0.85), 0.2), 1.0)),
            max_bass_db=float(min(max(al_raw.get("max_bass_db", 3.0), 0.0), 12.0)),
            max_treble_db=float(min(max(al_raw.get("max_treble_db", 1.5), 0.0), 6.0)),
        ),
        output=OutputConfig(
            samplerate_mode=out_mode if out_mode in ("auto", "device") else "auto",
            resampler=out_resampler if out_resampler in ("soxr", "swr") else "swr",
            device_rate=max(0, int(out_raw.get("device_rate", 0) or 0)),
            device=str(out_raw.get("device", "") or "").strip(),
            exclusive=bool(out_raw.get("exclusive", False)),
            auto_switch_device=bool(out_raw.get("auto_switch_device", True)),
            profile_isolation=bool(out_raw.get("profile_isolation", False)),
        ),
        chain=chain or list(DEFAULT_DSP_CHAIN),
        chain_invalid=chain_invalid,
    )
    if dsp.scene != "custom":
        resolve_dsp_conflicts(dsp)

    themes_raw = raw.get("themes", {}) or {}
    all_themes = {k: _build_theme(k, v) for k, v in themes_raw.items()}
    theme_key = raw.get("theme", "neon")
    if theme_key not in all_themes:
        if all_themes:
            theme_key = list(all_themes.keys())[0]
        else:
            raise ConfigError("配置文件中未定义任何主题(themes)")

    music_dirs = _resolve_music_dirs(raw)

    om_raw = raw.get("online_music", {}) or {}
    online_music = OnlineMusicConfig(
        qq_quality=int(om_raw.get("qq_quality", 320)),
        wy_quality=om_raw.get("wy_quality", "exhigh"),
        bi_quality=int(om_raw.get("bi_quality", 320)),
        download_dir=str(om_raw.get("download_dir", "download_musics") or ""),
    )
    keybindings = _load_keybindings(raw)

    return AppConfig(
        music_dirs=music_dirs,
        equalizer=equalizer,
        lyrics=lyrics,
        spectrum=spectrum,
        playback=playback,
        dsp=dsp,
        theme=all_themes[theme_key],
        all_themes=all_themes,
        raw=raw,
        path=path,
        online_music=online_music,
        keybindings=keybindings,
    )


def reload_config(cfg: AppConfig) -> AppConfig:
    """重新从磁盘加载配置（用于运行时热重载均衡器/主题）"""
    return load_config(cfg.path)
