"""完整配置组管理（Config Groups）。

设计约束：
- 每个配置组都是一份完整 YAML 配置，存放在主配置同级的 config_groups/ 目录；
- 主 config.yaml 中的 active_config_group 只保存“当前使用哪一份”的指针；
- 内置组只在首次缺失时从当前配置生成，之后绝不覆盖用户手动修改；
- 文件名只允许安全 slug，防止通过配置写入任意路径。
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any, Optional

import yaml

_SAFE_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")


def _norm_group_id(group_id: str) -> str:
    gid = str(group_id or "").strip().lower()
    return gid if _SAFE_SLUG.fullmatch(gid) else ""


def config_groups_dir(root_config_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(root_config_path)), "config_groups")


def config_group_path(root_config_path: str, group_id: str) -> str:
    gid = _norm_group_id(group_id)
    if not gid:
        raise ValueError(f"非法配置组名: {group_id!r}")
    return os.path.join(config_groups_dir(root_config_path), f"{gid}.yaml")


def _load_yaml_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def _write_yaml_file(path: str, data: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False,
                       default_flow_style=False)
    os.replace(tmp, path)


def _merge_patch(dst: dict, patch: dict) -> dict:
    """递归合并配置补丁；叶子值替换，缺失节点自动创建。"""
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            _merge_patch(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)
    return dst


# 内置完整配置组场景。这里保存的是“从当前配置出发的完整差异”，首次生成时展开成完整 YAML。
BUILTIN_CONFIG_GROUPS: dict[str, dict[str, Any]] = {
    "custom": {
        "name": "当前自定义",
        "description": "保留当前主配置原样作为初始配置组",
        "patch": {},
    },
    "crystal_hifi": {
        "name": "Crystal Hi-Fi 清透原音",
        "description": "低失真清亮人声：轻低频、相位安全多段、轻激励、温和去齿音",
        "patch": {
            "equalizer": {
                "enabled": True,
                "preset": "custom",
                "preamp_db": 0.0,
                "bands": {
                    "31Hz": 1.0, "62Hz": 1.0, "125Hz": 0.5, "250Hz": -0.8,
                    "500Hz": -0.5, "1kHz": 0.0, "2kHz": 0.5, "4kHz": 0.5,
                    "8kHz": 0.0, "16kHz": 0.5,
                },
            },
            "dsp": {
                "scene": "custom",
                "auto_tune": {"enabled": False},
                "chain": [
                    "loudness", "eq", "convolver", "exciter", "dynamic_eq",
                    "transient", "multiband", "widener", "adaptive_loudness", "limiter",
                ],
                "vbe": {"enabled": False, "gain_db": -9.0},
                "convolver": {
                    "enabled": True,
                    "ir_path": "assets/ir/01_crystal_clear.wav",
                    "mix": 1.0,
                    "gain_db": 0.0,
                    "auto_normalize": True,
                },
                "exciter": {"enabled": True, "freq_hz": 6000.0, "mix": 0.04, "drive": 1.3},
                "sbr": {"enabled": False},
                "dynamic_eq": {
                    "enabled": True,
                    "deess_freq_hz": 7200.0,
                    "deess_threshold_db": -19.0,
                    "deess_max_cut_db": 2.0,
                    "deess_ratio_threshold_db": 6.0,
                    "bass_punch_db": 0.0,
                },
                "transient": {"enabled": True, "attack_db": 0.3, "sustain_db": 0.0},
                "multiband": {"enabled": True, "preset": "transparent_hd", "mix": 0.85},
                "widener": {"enabled": True, "width": 1.08, "room_mix": 0.0},
                "crossfeed": {"enabled": False},
                "adaptive_loudness": {"enabled": True, "max_bass_db": 3.0, "max_treble_db": 1.5},
                "limiter": {"enabled": True, "threshold_db": -1.0, "release_ms": 150.0},
            },
        },
    },
    "original_direct": {
        "name": "原音直通",
        "description": "关闭音色染色，仅保留响度归一化与真峰值保护",
        "patch": {
            "dsp": {
                "scene": "hifi_direct",
                "auto_tune": {"enabled": False},
                "chain": ["loudness", "eq", "limiter"],
            },
            "equalizer": {"enabled": False, "preset": "flat"},
        },
    },
    "bass_energy": {
        "name": "低音氛围",
        "description": "适度低频存在感与宽声场；VBE 保持低强度避免浑浊",
        "patch": {
            "dsp": {
                "scene": "spatial_cinema",
                "auto_tune": {"enabled": True, "strength": 0.5},
                "vbe": {"enabled": True, "gain_db": -9.0},
                "multiband": {"enabled": False},
                "widener": {"enabled": True, "width": 1.18, "room_mix": 0.08},
                "crossfeed": {"enabled": False},
                "adaptive_loudness": {"enabled": True, "max_bass_db": 3.0, "max_treble_db": 1.5},
            },
            "equalizer": {
                "enabled": True,
                "preset": "custom",
                "bands": {
                    "31Hz": 1.5, "62Hz": 1.2, "125Hz": 0.8, "250Hz": 0.0,
                    "500Hz": 0.0, "1kHz": 0.0, "2kHz": 0.2, "4kHz": 0.2,
                    "8kHz": 0.0, "16kHz": 0.0,
                },
            },
        },
    },
    "night_headphone": {
        "name": "夜间耳机",
        "description": "小音量等响补偿 + 耳机交叉馈送，柔和不刺耳",
        "patch": {
            "dsp": {
                "scene": "night_warm",
                "auto_tune": {"enabled": False},
                "vbe": {"enabled": False, "gain_db": -9.0},
                "exciter": {"enabled": False},
                "widener": {"enabled": False},
                "crossfeed": {"enabled": True, "fcut_hz": 700.0, "feed_db": 4.5, "itd_ms": 0.25},
                "multiband": {"enabled": True, "preset": "transparent_hd", "mix": 0.65},
                "adaptive_loudness": {"enabled": True, "ref_volume": 0.85, "max_bass_db": 3.0, "max_treble_db": 1.5},
                "limiter": {"enabled": True, "threshold_db": -1.0, "release_ms": 150.0},
            },
        },
    },
}

BUILTIN_GROUP_ORDER = tuple(BUILTIN_CONFIG_GROUPS.keys())


def list_config_groups(root_config_path: str) -> list[dict[str, str]]:
    """列出磁盘上的完整配置组（含中文显示名，若文件内有 config_group_name）。"""
    groups = []
    directory = config_groups_dir(root_config_path)
    if not os.path.isdir(directory):
        return groups
    for fn in sorted(os.listdir(directory)):
        if not fn.endswith(".yaml"):
            continue
        gid = fn[:-5]
        if not _norm_group_id(gid):
            continue
        path = os.path.join(directory, fn)
        name = gid
        try:
            raw = _load_yaml_file(path)
            name = str(raw.get("config_group_name") or gid)
        except Exception:
            pass
        groups.append({"id": gid, "name": name, "path": path})
    return groups


def builtin_group_names() -> dict[str, str]:
    return {gid: str(meta.get("name") or gid) for gid, meta in BUILTIN_CONFIG_GROUPS.items()}


def materialize_builtin_groups(root_config_path: str, base_raw: dict) -> None:
    """首次启动时生成缺失的内置完整配置组；已存在的用户组绝不覆盖。"""
    directory = config_groups_dir(root_config_path)
    os.makedirs(directory, exist_ok=True)
    base = copy.deepcopy(base_raw or {})
    base.pop("active_config_group", None)
    for gid, meta in BUILTIN_CONFIG_GROUPS.items():
        path = config_group_path(root_config_path, gid)
        if os.path.exists(path):
            continue
        full = copy.deepcopy(base)
        _merge_patch(full, meta.get("patch") or {})
        full["config_group_name"] = str(meta.get("name") or gid)
        full["config_group_description"] = str(meta.get("description") or "")
        full.pop("active_config_group", None)
        _write_yaml_file(path, full)


def resolve_active_config_path(root_config_path: str) -> tuple[str, str]:
    """解析实际生效配置路径，返回 (group_id, path)。

    只有主配置显式写了 active_config_group 时才启用组跳转；否则把传入
    文件视为一份完整配置原样加载。这一点对 `python main.py -c myconfig.yaml`
    和测试用临时配置很重要：不能让不同用途的配置文件因为同目录而共享
    config_groups/custom.yaml。指针存在但组文件缺失时才回退 custom，
    并用主配置内容初始化，保证旧版本迁移不丢配置。
    """
    root_config_path = os.path.abspath(root_config_path)
    root_raw = _load_yaml_file(root_config_path) if os.path.exists(root_config_path) else {}
    if "active_config_group" not in root_raw:
        return "", root_config_path
    materialize_builtin_groups(root_config_path, root_raw)
    gid = _norm_group_id(str(root_raw.get("active_config_group") or "custom"))
    if not gid:
        gid = "custom"
    path = config_group_path(root_config_path, gid)
    if not os.path.exists(path):
        gid = "custom"
        path = config_group_path(root_config_path, gid)
    if not os.path.exists(path):
        initial = copy.deepcopy(root_raw)
        initial.pop("active_config_group", None)
        initial.setdefault("config_group_name", "当前自定义")
        _write_yaml_file(path, initial)
    return gid, path


def load_effective_config_raw(root_config_path: str) -> tuple[dict, str, str]:
    """读取生效配置组完整 raw，返回 (raw, group_id, path)。"""
    gid, path = resolve_active_config_path(root_config_path)
    raw = _load_yaml_file(path)
    raw.pop("active_config_group", None)
    return raw, gid, path


def set_active_config_group(root_config_path: str, group_id: str) -> str:
    """切换当前配置组；只改主配置中的指针，不复制/覆盖组文件。"""
    gid = _norm_group_id(group_id)
    if not gid:
        raise ValueError(f"非法配置组名: {group_id!r}")
    path = config_group_path(root_config_path, gid)
    if not os.path.exists(path):
        raise FileNotFoundError(f"配置组不存在: {gid}")
    root_raw = _load_yaml_file(root_config_path)
    root_raw["active_config_group"] = gid
    _write_yaml_file(root_config_path, root_raw)
    return path


def save_config_group_as(root_config_path: str, raw: dict, group_id: str,
                         name: str = "", overwrite: bool = False) -> str:
    """把一份完整配置保存为配置组并返回文件路径。"""
    gid = _norm_group_id(group_id)
    if not gid:
        raise ValueError(f"非法配置组名（仅限小写字母/数字/_/-）: {group_id!r}")
    path = config_group_path(root_config_path, gid)
    if os.path.exists(path) and not overwrite:
        raise FileExistsError(f"配置组已存在: {gid}")
    data = copy.deepcopy(raw or {})
    data.pop("active_config_group", None)
    if name:
        data["config_group_name"] = str(name)
    _write_yaml_file(path, data)
    return path


def delete_config_group(root_config_path: str, group_id: str) -> None:
    gid = _norm_group_id(group_id)
    if not gid:
        raise ValueError(f"非法配置组名: {group_id!r}")
    if gid in BUILTIN_CONFIG_GROUPS:
        raise ValueError("内置配置组不可删除；可用“重置内置组”恢复默认")
    path = config_group_path(root_config_path, gid)
    if os.path.exists(path):
        os.remove(path)


def reset_builtin_group(root_config_path: str, group_id: str, base_raw: dict) -> str:
    """按当前主配置模板重新生成指定内置组（用户确认后才应调用）。"""
    gid = _norm_group_id(group_id)
    meta = BUILTIN_CONFIG_GROUPS.get(gid)
    if meta is None:
        raise ValueError(f"不是内置配置组: {group_id!r}")
    full = copy.deepcopy(base_raw or {})
    full.pop("active_config_group", None)
    _merge_patch(full, meta.get("patch") or {})
    full["config_group_name"] = str(meta.get("name") or gid)
    full["config_group_description"] = str(meta.get("description") or "")
    path = config_group_path(root_config_path, gid)
    _write_yaml_file(path, full)
    return path
