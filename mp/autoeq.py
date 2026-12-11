"""AutoEq 预设导入：解析 Equalizer APO 配置格式的参量均衡预设。

兼容 AutoEq 项目（github.com/jaakkopasanen/AutoEq）生成的 ParametricEQ.txt：

    Preamp: -6.1 dB
    Filter 1: ON PK Fc 21 Hz Gain -2.0 dB Q 0.70
    Filter 2: ON LSC Fc 105 Hz Gain 3.2 dB Q 0.70
    Filter 3: ON HP Fc 20 Hz

滤波器类型映射：PK→peaking、LSC→lowshelf、HSC→highshelf、HP→highpass、
LP→lowpass；暂不支持的类型（NO/BP/BPQ/AP）会被静默跳过。
返回结构供 config 解析层生成 EqualizerConfig.autoeq_bands，由 Equalizer
按任意频点 + 滤波器类型构建 biquad(SOS)。
"""
from __future__ import annotations
import re
from dataclasses import dataclass


@dataclass
class AutoEqBand:
    """单个参量滤波段：任意中心频率 + 类型 + 增益 + Q"""
    freq: float
    gain_db: float
    q: float
    type: str  
    # peaking / lowshelf / highshelf / highpass / lowpass


# EAPO 类型缩写 → 引擎滤波器类型
_TYPE_MAP = {
    "PK": "peaking",
    "LSC": "lowshelf",
    "HSC": "highshelf",
    "HP": "highpass",
    "LP": "lowpass",
    "NO": "notch",
    "BP": "bandpass",
    "BPQ": "bandpass",
    "AP": "allpass",
}
# 引擎暂不支持的类型：静默跳过
_SKIP_TYPES = set()

_RE_PREAMP = re.compile(r"Preamp\s*:\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)
# Filter N: ON <TYPE> [Fc|Fs] <freq> Hz [Gain <g> dB] [Q <q>]
_RE_FILTER = re.compile(
    r"Filter\s*\d+\s*:\s*ON\s+([A-Za-z]+)"                 # 类型
    r"(?:\s+[A-Za-z]{1,2}\s+(-?\d+(?:\.\d+)?))"            # Fc/Fs 频率数值
    r"(?:\s+[A-Za-z]{1,2})?"                               # 单位（Hz，可选）
    r"(?:\s+Gain\s+(-?\d+(?:\.\d+)?))?"                    # 增益（可选）
    r"(?:\s+[A-Za-z]{1,2})?"                               # 单位（dB，可选）
    r"(?:\s+Q\s+(\d+(?:\.\d+)?))?",                        # Q（可选）
    re.IGNORECASE,
)
# 形如 Filter N: 但整体不匹配有效格式的行（OFF/畸形），用于告警而非静默跳过
_RE_FILTER_LIKE = re.compile(r"Filter\s*\d+\s*:", re.IGNORECASE)


def parse_parametric_eq_text(text: str):
    """解析 EAPO 文本，返回 (preamp_db, [AutoEqBand], warnings)。

    preamp_db：Preamp 行的增益，缺失时为 0.0；
    """
    preamp = 0.0
    bands: list = []
    warnings: list = []
    m = _RE_PREAMP.search(text)
    if m:
        try:
            preamp = float(m.group(1))
        except ValueError:
            pass
    for line in text.splitlines():
        m = _RE_FILTER.search(line)
        if not m:
            if _RE_FILTER_LIKE.search(line):
                warnings.append(f"滤波器行无法解析，已跳过: {line.strip()}")
            continue
        type_raw = m.group(1).strip().upper()
        freq_raw, gain_raw, q_raw = m.group(2), m.group(3), m.group(4)
        try:
            freq = float(freq_raw)
        except (TypeError, ValueError):
            warnings.append(f"频率无法解析，已跳过: {line.strip()}")
            continue
        if freq <= 0:
            warnings.append(f"频率非法，已跳过: {line.strip()}")
            continue
        if type_raw in _SKIP_TYPES:
            warnings.append(f"滤波器类型 {type_raw} 暂不支持，已跳过: {line.strip()}")
            continue
        btype = _TYPE_MAP.get(type_raw)
        if btype is None:
            warnings.append(f"未知滤波器类型 {type_raw}，已跳过: {line.strip()}")
            continue
        try:
            gain = float(gain_raw) if gain_raw is not None else 0.0
            q = float(q_raw) if q_raw is not None else 0.707
        except (TypeError, ValueError):
            warnings.append(f"增益/Q 无法解析，已跳过: {line.strip()}")
            continue
        if q <= 0:
            q = 0.707
        # 高通/低通/陷波/带通/全通固定 0dB 增益
        if btype in ("highpass", "lowpass", "notch", "bandpass", "allpass"):
            gain = 0.0
        bands.append(AutoEqBand(freq=freq, gain_db=gain, q=q, type=btype))
    return preamp, bands, warnings


def parse_parametric_eq_file(path: str):
    """读取并解析 AutoEq 预设文件。

    返回 (preamp_db, bands, warnings)；文件不存在或无有效滤波段返回 None。
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    preamp, bands, warnings = parse_parametric_eq_text(text)
    if not bands:
        return None
    return preamp, bands, warnings
