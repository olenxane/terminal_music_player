"""场景互斥预设体系（Scene-based Mutually-Exclusive DSP Presets）。

面向听感场景封装底层 DSP 模块组合，并在配置层自动处理冲突互斥：
- widener 与 crossfeed 互斥（防止声场拉宽与收窄互相抵消及梳状滤波）；
- multiband 开启时自动收敛 exciter / vbe 强度，避免谐波与增益多重堆叠。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ScenePresetMeta:
    id: str
    name: str
    description: str


SCENE_PRESETS: dict[str, ScenePresetMeta] = {
    "custom": ScenePresetMeta(
        id="custom",
        name="自定义",
        description="按手动配置逐项控制所有 DSP 模块",
    ),
    "hifi_direct": ScenePresetMeta(
        id="hifi_direct",
        name="Hi-Fi 源码直通",
        description="关闭所有音色染色模块，仅保留响度归一化与防削波限幅",
    ),
    "master_hd": ScenePresetMeta(
        id="master_hd",
        name="臻品母带",
        description="三段动态母带增强 + 轻度高频光泽 + 严格真峰值限幅",
    ),
    "clear_vocal": ScenePresetMeta(
        id="clear_vocal",
        name="清澈人声",
        description="人声中频托举 + 晶莹 FIR 音色卷积 + 轻度声场微展",
    ),
    "spatial_cinema": ScenePresetMeta(
        id="spatial_cinema",
        name="全景空间",
        description="M/S 声场展宽 + FDN 空间残响 + 温和虚拟低音（互斥关闭交叉馈送）",
    ),
    "night_warm": ScenePresetMeta(
        id="night_warm",
        name="深夜低音量",
        description="ISO 226 等响度补偿 + 耳机交叉馈送 + 柔和动态压缩（关闭激励与展宽）",
    ),
}

SCENE_ORDER = (
    "custom",
    "hifi_direct",
    "master_hd",
    "clear_vocal",
    "spatial_cinema",
    "night_warm",
)


def _scene_patch(scene_id: str) -> dict[str, dict[str, Any]]:
    """返回指定场景预设对应的 DSP 参数覆盖表。"""
    if scene_id == "hifi_direct":
        return {
            "vbe": {"enabled": False},
            "exciter": {"enabled": False},
            "multiband": {"enabled": False},
            "widener": {"enabled": False},
            "convolver": {"enabled": False},
            "crossfeed": {"enabled": False},
            "adaptive_loudness": {"enabled": False},
            "limiter": {"enabled": True, "threshold_db": -1.0},
        }
    if scene_id == "master_hd":
        return {
            "vbe": {"enabled": False},
            "exciter": {"enabled": True, "freq_hz": 4500.0, "mix": 0.06},
            "multiband": {"enabled": True, "preset": "master_hd", "mix": 0.85},
            "widener": {"enabled": True, "width": 1.15, "room_mix": 0.0},
            "convolver": {"enabled": False},
            "crossfeed": {"enabled": False},
            "adaptive_loudness": {"enabled": False},
            "limiter": {"enabled": True, "threshold_db": -1.0},
        }
    if scene_id == "clear_vocal":
        return {
            "vbe": {"enabled": False},
            "exciter": {"enabled": False},
            "multiband": {"enabled": True, "preset": "vocal_clear", "mix": 0.85},
            "widener": {"enabled": True, "width": 1.15, "room_mix": 0.0},
            "convolver": {
                "enabled": True,
                "ir_path": "assets/ir/01_crystal_clear.wav",
                "mix": 0.75,
                "auto_normalize": True,
            },
            "crossfeed": {"enabled": False},
            "adaptive_loudness": {"enabled": False},
            "limiter": {"enabled": True, "threshold_db": -1.0},
        }
    if scene_id == "spatial_cinema":
        return {
            "vbe": {"enabled": True, "gain_db": -5.0},
            "exciter": {"enabled": True, "freq_hz": 4000.0, "mix": 0.08},
            "multiband": {"enabled": False},
            "widener": {
                "enabled": True,
                "width": 1.35,
                "hp_freq_hz": 250.0,
                "room_mix": 0.18,
            },
            "convolver": {"enabled": False},
            "crossfeed": {"enabled": False},
            "adaptive_loudness": {"enabled": False},
            "limiter": {"enabled": True, "threshold_db": -1.0},
        }
    if scene_id == "night_warm":
        return {
            "vbe": {"enabled": False},
            "exciter": {"enabled": False},
            "multiband": {"enabled": True, "preset": "night_warm", "mix": 0.75},
            "widener": {"enabled": False},
            "convolver": {"enabled": False},
            "crossfeed": {"enabled": True, "fcut_hz": 700.0, "feed_db": 4.5, "itd_ms": 0.25},
            "adaptive_loudness": {"enabled": True, "ref_volume": 0.85, "max_bass_db": 7.5, "max_treble_db": 2.5},
            "limiter": {"enabled": True, "threshold_db": -1.0},
        }
    return {}


def apply_scene_preset_to_raw(dsp_raw: dict, scene_id: str) -> dict:
    """将指定场景预设合并到 raw['dsp'] 字典副本并返回。

    scene_id == 'custom' 或未知值时原样返回副本。
    """
    out = copy.deepcopy(dsp_raw or {})
    sid = (scene_id or "custom").strip().lower()
    if sid not in SCENE_PRESETS:
        sid = "custom"
    out["scene"] = sid
    patch = _scene_patch(sid)
    for mod, vals in patch.items():
        cur = out.setdefault(mod, {})
        if isinstance(cur, dict):
            cur.update(vals)
        else:
            out[mod] = dict(vals)
    return out


def resolve_dsp_conflicts(dsp_cfg) -> list[str]:
    """检查并收敛 DspConfig 中易导致失真/抵消的冲突组合，返回提示列表。

    仅在显式互斥场景或极端叠加时做温和收敛：
    1. widener 与 crossfeed 同时开启：自动抑制 crossfeed（保留 widener）；
    2. multiband 开启且 exciter.mix > 0.12：将 exciter.mix 收敛到 0.10 以防高频过曝。
    """
    notes: list[str] = []
    if getattr(dsp_cfg, "widener", None) and getattr(dsp_cfg, "crossfeed", None):
        if dsp_cfg.widener.enabled and dsp_cfg.crossfeed.enabled:
            dsp_cfg.crossfeed.enabled = False
            notes.append("widener 与 crossfeed 互斥，已自动关闭 crossfeed")
    if getattr(dsp_cfg, "multiband", None) and getattr(dsp_cfg, "exciter", None):
        if dsp_cfg.multiband.enabled and dsp_cfg.exciter.enabled and dsp_cfg.exciter.mix > 0.12:
            dsp_cfg.exciter.mix = 0.10
            notes.append("multiband 已开启，exciter.mix 已收敛至 0.10 防高频过曝")
    return notes
