"""主界面提示行：全局唯一的临时提示信息通道。

任何模块（含播放线程、下载线程、托盘线程）都通过本模块的函数投递提示，
主界面每帧用 current() 读取并渲染；提示行始终占一行，无消息时为空，
避免内容出现/消失造成界面行数跳动。

    notice.info("♪ 激励器: 开")
    notice.warn("WASAPI 独占失败，已回退共享模式")
    notice.error("✗ 下载失败: xxx")

新消息覆盖旧消息；但高优先级消息（warn/error）在保护期内不会被
低优先级消息（info）冲掉，防止警告被紧随其后的普通提示淹没。
"""
from __future__ import annotations
import threading
import time
from typing import Tuple

INFO = 0
WARN = 1
ERROR = 2

# 各级别默认显示时长（秒）
_TTL = {INFO: 5.0, WARN: 12.0, ERROR: 12.0}

_lock = threading.Lock()
_text = ""
_level = INFO
_expire = 0.0


def _post(level: int, text: str, ttl) -> None:
    global _text, _level, _expire
    text = " ".join(str(text).split())  # 折叠换行与多余空白，保证单行
    if not text:
        return
    now = time.time()
    with _lock:
        if level < _level and now < _expire:
            return  # 高优先级消息保护期内，丢弃低优先级消息
        _text = text
        _level = level
        _expire = now + (ttl if ttl is not None else _TTL[level])


def info(text: str, ttl: float | None = None) -> None:
    _post(INFO, text, ttl)


def warn(text: str, ttl: float | None = None) -> None:
    _post(WARN, text, ttl)


def error(text: str, ttl: float | None = None) -> None:
    _post(ERROR, text, ttl)


def current() -> Tuple[str, int]:
    """返回 (文本, 级别)；无消息或已过期返回 ("", INFO)"""
    with _lock:
        if not _text or time.time() >= _expire:
            return "", INFO
        return _text, _level


def clear() -> None:
    global _text, _expire
    with _lock:
        _text = ""
        _expire = 0.0
