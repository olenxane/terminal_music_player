"""响度分析结果缓存：内存层 + 可选磁盘层的统一缓存。

链路（预处理与在线播放在线分析共用同一条解析链）：
  内存命中 → 直接用
  磁盘命中（文件存在即加载，与写开关无关）→ 提拔进内存后用
  双 miss → 后台实测（预处理管线），结果写内存；磁盘写开关打开时且为本地文件才落盘。
"""
from __future__ import annotations
import json
import math
import os
import threading
from collections import OrderedDict

_MEMORY_CAP = 4096


class LoudnessCache:
    """线程安全：预处理 worker 写、播放加载路径读，单实例全进程共享。

    write_enabled=False 时磁盘层只读不写（读取总是开启——文件存在即加载）。
    """

    def __init__(self, path: str, write_enabled: bool = True):
        self._path = path
        self._write_enabled = bool(write_enabled)
        self._lock = threading.Lock()
        self._mem: OrderedDict = OrderedDict()
        self._disk: OrderedDict = self._load_disk()

    # ---------- key ----------
    def _key(self, path: str, sig: str = "") -> str | None:
        """本地文件 → 规范化路径|大小|mtime|效果链签名；在线流 → url 键"""
        p = str(path or "")
        if not p:
            return None
        if p.startswith("http://") or p.startswith("https://"):
            return f"url|{p}|{sig}"
        try:
            st = os.stat(p)
            return (f"{os.path.normcase(os.path.abspath(p))}"
                    f"|{st.st_size}|{int(st.st_mtime)}|{sig}")
        except OSError:
            return None

    @staticmethod
    def _is_url_key(key: str) -> bool:
        return key.startswith("url|")

    # ---------- 磁盘层 ----------
    def _load_disk(self) -> OrderedDict:
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return OrderedDict(data)
        except Exception:
            pass
        return OrderedDict()

    def _flush_disk_locked(self) -> None:
        """整表落盘（须持锁调用）。失败静默——缓存丢失只影响性能。"""
        tmp = self._path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(self._disk), f, ensure_ascii=False)
            os.replace(tmp, self._path)
        except Exception:
            pass

    # ---------- 内存层 ----------
    def _mem_put_locked(self, key: str, dry: float, wet: float) -> None:
        self._mem[key] = {"dry": dry, "wet": wet}
        self._mem.move_to_end(key)
        while len(self._mem) > _MEMORY_CAP:
            self._mem.popitem(last=False)

    # ---------- 对外接口 ----------
    def get(self, path: str, sig: str = ""):
        """返回 (dry_lufs, wet_lufs)；未命中返回 None（含签名不匹配）。

        内存优先；磁盘命中提拔进内存（后续同会话访问不再走字典查找之外的
        任何开销，且关闭写开关的会话内同样受益）。
        """
        key = self._key(path, sig)
        if key is None:
            return None
        with self._lock:
            for src, promote in ((self._mem, False), (self._disk, True)):
                item = src.get(key)
                if not isinstance(item, dict):
                    continue
                dry, wet = item.get("dry"), item.get("wet")
                if not (isinstance(dry, (int, float))
                        and isinstance(wet, (int, float))):
                    continue
                if not (math.isfinite(dry) and math.isfinite(wet)):
                    continue
                if promote:
                    self._mem_put_locked(key, float(dry), float(wet))
                return float(dry), float(wet)
        return None

    def put(self, path: str, dry_lufs: float, wet_lufs: float,
            sig: str = "") -> None:
        """写入结果：内存层无条件；磁盘层需写开关打开且为本地文件。

        非有限值（无声/分析失败/被取消）不缓存，下次播放重新分析。
        """
        if not (math.isfinite(dry_lufs) and math.isfinite(wet_lufs)):
            return
        key = self._key(path, sig)
        if key is None:
            return
        with self._lock:
            self._mem_put_locked(key, float(dry_lufs), float(wet_lufs))
            if self._write_enabled and not self._is_url_key(key):
                self._disk[key] = {"dry": float(dry_lufs),
                                   "wet": float(wet_lufs)}
                self._flush_disk_locked()

    def clear(self) -> None:
        """清空内存与磁盘两层（诊断/调试用；正常链路不调用）"""
        with self._lock:
            self._mem.clear()
            self._disk.clear()
        try:
            os.remove(self._path)
        except OSError:
            pass
