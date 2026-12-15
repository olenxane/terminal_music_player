"""内置 AutoEq 耳机型号库：检索、模糊匹配与输出设备自动推荐。

数据源：
1. 内置 assets/autoeq/presets.json（30 款常见耳机/音箱 Harman 目标补偿曲线）；
2. 用户可扩展放入 assets/autoeq/*.txt（标准 Equalizer APO ParametricEQ.txt）。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from .autoeq import AutoEqBand, parse_parametric_eq_file


@dataclass
class AutoEqPreset:
    """单条 AutoEq 耳机预设"""
    id: str
    name: str
    brand: str
    category: str
    preamp_db: float
    bands: list[AutoEqBand]
    source: str = ""
    aliases: list[str] = field(default_factory=list)


def default_autoeq_dir() -> str:
    """返回内置 AutoEq 目录路径 assets/autoeq"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "assets", "autoeq")


def normalize_model_text(text: str) -> str:
    """归一化型号/设备名：转小写、去标点与多余空白，便于稳健匹配"""
    s = (text or "").lower()
    s = re.sub(r"[\(\)\[\]\{\}_\-:/\\.,]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


class AutoEqDatabase:
    """内置 + 自定义目录 AutoEq 预设数据库"""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or default_autoeq_dir()
        self._presets: list[AutoEqPreset] = []
        self._by_id: dict[str, AutoEqPreset] = {}
        self._by_name_norm: dict[str, AutoEqPreset] = {}
        self.reload()

    def reload(self) -> None:
        self._presets = []
        self._by_id = {}
        self._by_name_norm = {}

        json_path = os.path.join(self.data_dir, "presets.json")
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                for item in raw.get("presets", []) or []:
                    preset = self._parse_json_item(item)
                    if preset is not None:
                        self._register(preset)
            except Exception:
                pass

        # 扫描用户额外放入的 ParametricEQ.txt
        if os.path.isdir(self.data_dir):
            for fn in sorted(os.listdir(self.data_dir)):
                if not fn.lower().endswith(".txt"):
                    continue
                full = os.path.join(self.data_dir, fn)
                parsed = parse_parametric_eq_file(full)
                if parsed is None:
                    continue
                preamp, bands, _ = parsed
                stem = os.path.splitext(fn)[0]
                pid = "custom_" + re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")
                preset = AutoEqPreset(
                    id=pid,
                    name=stem,
                    brand="Custom",
                    category="custom",
                    preamp_db=preamp,
                    bands=bands,
                    source=fn,
                    aliases=[stem.lower()],
                )
                self._register(preset)

    def _parse_json_item(self, item: dict) -> Optional[AutoEqPreset]:
        pid = str(item.get("id", "") or "").strip()
        name = str(item.get("name", "") or "").strip()
        if not pid or not name:
            return None
        bands: list[AutoEqBand] = []
        for flt in item.get("filters", []) or []:
            try:
                bands.append(AutoEqBand(
                    freq=float(flt["freq"]),
                    gain_db=float(flt.get("gain_db", 0.0)),
                    q=float(flt.get("q", 0.707)),
                    type=str(flt.get("type", "peaking")),
                ))
            except (KeyError, TypeError, ValueError):
                continue
        if not bands:
            return None
        return AutoEqPreset(
            id=pid,
            name=name,
            brand=str(item.get("brand", "") or ""),
            category=str(item.get("category", "over_ear") or "over_ear"),
            preamp_db=float(item.get("preamp_db", 0.0) or 0.0),
            bands=bands,
            source=str(item.get("source", "") or ""),
            aliases=[str(a) for a in (item.get("aliases") or []) if str(a).strip()],
        )

    def _register(self, preset: AutoEqPreset) -> None:
        self._presets.append(preset)
        self._by_id[preset.id.lower()] = preset
        self._by_name_norm[normalize_model_text(preset.name)] = preset

    def list_all(self) -> list[AutoEqPreset]:
        return list(self._presets)

    def get(self, key: str) -> Optional[AutoEqPreset]:
        """按 id 或完整名称精确查找"""
        if not key:
            return None
        k = key.strip().lower()
        if k in self._by_id:
            return self._by_id[k]
        norm = normalize_model_text(key)
        return self._by_name_norm.get(norm)

    def search(self, query: str, limit: int = 10) -> list[AutoEqPreset]:
        """模糊搜索耳机型号（支持多词、品牌+型号、别名）"""
        q_norm = normalize_model_text(query)
        if not q_norm:
            return self._presets[:limit]
        tokens = q_norm.split()
        scored: list[tuple[float, AutoEqPreset]] = []
        for p in self._presets:
            name_norm = normalize_model_text(p.name)
            brand_norm = normalize_model_text(p.brand)
            alias_norms = [normalize_model_text(a) for a in p.aliases]
            haystack = " ".join([name_norm, brand_norm, *alias_norms])

            score = 0.0
            if q_norm == name_norm or q_norm in alias_norms or q_norm == p.id.lower():
                score = 100.0
            elif q_norm in name_norm:
                score = 80.0 - abs(len(name_norm) - len(q_norm)) * 0.1
            elif any(q_norm in a for a in alias_norms):
                score = 75.0
            elif all(t in haystack for t in tokens):
                score = 60.0 + len(tokens) * 3.0
            else:
                hits = sum(1 for t in tokens if t in haystack)
                if hits > 0:
                    score = 30.0 * (hits / len(tokens))
            if score > 0:
                scored.append((score, p))

        scored.sort(key=lambda x: (-x[0], x[1].name))
        return [p for _, p in scored[:limit]]

    def match_device_name(self, device_name: str) -> Optional[AutoEqPreset]:
        """根据系统音频输出设备名自动匹配最佳 AutoEq 预设。

        优先匹配具体耳机型号/别名（长度优先防误匹配），不强行兜底通用音箱。
        """
        dev_norm = normalize_model_text(device_name)
        if not dev_norm:
            return None
        best: Optional[AutoEqPreset] = None
        best_score = 0.0
        for p in self._presets:
            if p.category == "speaker":
                continue
            candidates = [normalize_model_text(p.name)] + [
                normalize_model_text(a) for a in p.aliases
            ]
            for cand in candidates:
                if not cand or len(cand) < 3:
                    continue
                if cand in dev_norm:
                    score = 100.0 + len(cand)
                    if score > best_score:
                        best_score = score
                        best = p
        return best


_DEFAULT_DB: Optional[AutoEqDatabase] = None


def get_autoeq_db() -> AutoEqDatabase:
    """获取进程级单例 AutoEqDatabase"""
    global _DEFAULT_DB
    if _DEFAULT_DB is None:
        _DEFAULT_DB = AutoEqDatabase()
    return _DEFAULT_DB
