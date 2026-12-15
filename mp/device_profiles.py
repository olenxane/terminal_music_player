"""输出设备配置隔离管理器（Per-Device Audio Profile Isolation）。

功能：
1. 归一化输出设备名称作为隔离键（兼容 Windows WASAPI/DirectSound/MME 括号后缀差异）；
2. 开启「配置隔离」后，为每个输出设备独立保存和恢复音质配置快照（EQ/AutoEq、DSP 参数、音量）；
3. 新设备首次接入时，结合 AutoEqDatabase 按设备名自动推荐匹配的耳机校准预设。
"""
from __future__ import annotations

import copy
import json
import os
import re
from typing import Any, Optional

from .autoeq_db import AutoEqDatabase, get_autoeq_db


def normalize_device_key(device_name: str) -> str:
    """将输出设备名称归一化为稳定配置键。

    去除常见驱动前缀与多余空白，保留设备主体型号名称，
    防止同一设备在 WASAPI / DirectSound 枚举下产生重复配置。
    """
    s = (device_name or "").strip()
    if not s:
        return "default"
    # 去掉尾部常见驱动标记，如 "(WASAPI)"、"[Default]"
    s = re.sub(r"\s*\((wasapi|directsound|mme|wdm-ks)\)\s*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s or "default"


def query_default_output_device_name() -> str:
    """查询系统当前默认音频输出设备名称（无 sounddevice 或失败时返回空串）。"""
    try:
        import sounddevice as sd
        info = sd.query_devices(kind="output")
        if isinstance(info, dict):
            return str(info.get("name", "") or "").strip()
    except Exception:
        pass
    return ""


def list_output_device_names() -> list[str]:
    """列出当前系统所有去重后的输出设备名称（优先 WASAPI）。"""
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        apis = sd.query_hostapis()
        wasapi_idx = next((i for i, a in enumerate(apis) if "WASAPI" in a.get("name", "")), None)
        names: list[str] = []
        seen: set[str] = set()
        # 先收 WASAPI，再收其他 API，按归一化键去重
        order = ([wasapi_idx] if wasapi_idx is not None else []) + [
            i for i in range(len(apis)) if i != wasapi_idx
        ]
        for api_i in order:
            for d in devs:
                if d.get("max_output_channels", 0) <= 0:
                    continue
                if d.get("hostapi") != api_i:
                    continue
                n = str(d.get("name", "") or "").strip()
                k = normalize_device_key(n)
                if n and k not in seen:
                    seen.add(k)
                    names.append(n)
        return names
    except Exception:
        return []


def extract_audio_profile(raw_cfg: dict, volume: Optional[float] = None) -> dict:
    """从完整 config.yaml 字典中提取可按设备隔离保存的音质配置快照。"""
    eq = copy.deepcopy(raw_cfg.get("equalizer", {}) or {})
    # 剔除静态预设表，避免每个设备配置膨胀
    eq.pop("presets", None)
    dsp = copy.deepcopy(raw_cfg.get("dsp", {}) or {})
    snap: dict[str, Any] = {
        "equalizer": eq,
        "dsp": dsp,
    }
    if volume is not None:
        snap["volume"] = round(float(volume), 3)
    return snap


def merge_profile_into_raw(raw_cfg: dict, profile: dict) -> dict:
    """将设备配置快照合并到 config.yaml 原始字典副本中并返回新字典。"""
    merged = copy.deepcopy(raw_cfg)
    if not isinstance(profile, dict):
        return merged

    if isinstance(profile.get("equalizer"), dict):
        eq_dst = merged.setdefault("equalizer", {})
        presets_keep = eq_dst.get("presets")
        for k, v in profile["equalizer"].items():
            eq_dst[k] = copy.deepcopy(v)
        if presets_keep is not None:
            eq_dst["presets"] = presets_keep

    if isinstance(profile.get("dsp"), dict):
        dsp_dst = merged.setdefault("dsp", {})
        for k, v in profile["dsp"].items():
            if isinstance(v, dict) and isinstance(dsp_dst.get(k), dict):
                dsp_dst[k] = {**dsp_dst[k], **copy.deepcopy(v)}
            else:
                dsp_dst[k] = copy.deepcopy(v)

    if "volume" in profile and profile["volume"] is not None:
        merged.setdefault("playback", {})["default_volume"] = float(profile["volume"])

    return merged


class DeviceProfileStore:
    """基于 JSON 文件的输出设备配置隔离存储。"""

    def __init__(self, store_path: str, autoeq_db: Optional[AutoEqDatabase] = None):
        self.store_path = store_path
        self.autoeq_db = autoeq_db or get_autoeq_db()
        self._data: dict[str, Any] = {"version": 1, "profiles": {}}
        self.load()

    def load(self) -> None:
        if not os.path.isfile(self.store_path):
            self._data = {"version": 1, "profiles": {}}
            return
        try:
            with open(self.store_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("profiles"), dict):
                self._data = raw
            else:
                self._data = {"version": 1, "profiles": {}}
        except Exception:
            self._data = {"version": 1, "profiles": {}}

    def save(self) -> None:
        parent = os.path.dirname(os.path.abspath(self.store_path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        tmp = self.store_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.store_path)

    def has_profile(self, device_name: str) -> bool:
        key = normalize_device_key(device_name)
        return key in self._data.get("profiles", {})

    def get_profile(self, device_name: str) -> Optional[dict]:
        key = normalize_device_key(device_name)
        entry = self._data.get("profiles", {}).get(key)
        if not isinstance(entry, dict):
            return None
        return copy.deepcopy(entry.get("config"))

    def set_profile(self, device_name: str, profile: dict, persist: bool = True) -> None:
        key = normalize_device_key(device_name)
        self._data.setdefault("profiles", {})[key] = {
            "display_name": (device_name or key).strip(),
            "config": copy.deepcopy(profile),
        }
        if persist:
            self.save()

    def delete_profile(self, device_name: str, persist: bool = True) -> bool:
        key = normalize_device_key(device_name)
        profiles = self._data.get("profiles", {})
        if key in profiles:
            del profiles[key]
            if persist:
                self.save()
            return True
        return False

    def list_devices(self) -> list[dict[str, str]]:
        """返回已记忆的所有设备列表 [{"key", "display_name", "autoeq_model"}]"""
        result: list[dict[str, str]] = []
        for k, entry in sorted(self._data.get("profiles", {}).items()):
            if not isinstance(entry, dict):
                continue
            cfg = entry.get("config") or {}
            eq = cfg.get("equalizer") or {}
            result.append({
                "key": k,
                "display_name": str(entry.get("display_name") or k),
                "autoeq_model": str(eq.get("autoeq_model") or ""),
            })
        return result

    def resolve_or_create_profile(
        self,
        device_name: str,
        template_raw: dict,
        volume: Optional[float] = None,
        auto_match_autoeq: bool = True,
    ) -> tuple[dict, bool, Optional[str]]:
        """获取指定设备的配置快照；若首次出现则基于当前模板创建。

        返回 (profile_dict, is_new, matched_autoeq_name)。
        """
        existing = self.get_profile(device_name)
        if existing is not None:
            return existing, False, None

        snap = extract_audio_profile(template_raw, volume=volume)
        matched_name: Optional[str] = None
        if auto_match_autoeq:
            preset = self.autoeq_db.match_device_name(device_name)
            if preset is not None:
                eq = snap.setdefault("equalizer", {})
                eq["enabled"] = True
                eq["autoeq_model"] = preset.id
                eq["autoeq_file"] = ""
                matched_name = preset.name
        self.set_profile(device_name, snap, persist=True)
        return snap, True, matched_name
