"""LRC 歌词解析与匹配。

匹配策略（优先级从高到低）：
 1. 歌词库精确匹配：与歌曲同名的 .lrc 文件在 lyrics_dir 中
 2. 歌词库模糊匹配：lyrics_dir 中文件名最相似的 .lrc
 3. 歌曲目录精确匹配：与歌曲同名的 .lrc 在歌曲同目录
 4. 歌曲目录模糊匹配：歌曲同目录中文件名最相似的 .lrc
"""
from __future__ import annotations
import os
import re
import time
import difflib
from dataclasses import dataclass
from typing import Optional

from .logging_utils import log_warning


LRC_TIME_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")


@dataclass
class LyricLine:
    time_ms: int
    text: str


@dataclass
class LyricsData:
    lines: list
    source_path: Optional[str]
    match_type: str  # "exact" / "fuzzy" / "none"
    similarity: float = 1.0

    def find_index(self, position_ms: int) -> int:
        if not self.lines:
            return -1
        lo, hi = 0, len(self.lines) - 1
        ans = -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if self.lines[mid].time_ms <= position_ms:
                ans = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return ans


def format_lrc_time(time_ms: float) -> str:
    """毫秒 → LRC 时间戳 [mm:ss.xx]（歌词文件导出用）"""
    if time_ms < 0:
        time_ms = 0
    total_cs = int(round(time_ms / 10.0))  # 厘秒
    cs = total_cs % 100
    m, s = divmod(total_cs // 100, 60)
    return f"{m:02d}:{s:02d}.{cs:02d}"


def _parse_lrc_text(text: str) -> list:
    lines = []
    for raw_line in text.splitlines():
        matches = list(LRC_TIME_RE.finditer(raw_line))
        if not matches:
            continue
        content = LRC_TIME_RE.sub("", raw_line).strip()
        for m in matches:
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            frac = m.group(3) or "0"
            frac = frac.ljust(3, "0")[:3]
            millis = int(frac) if len(frac) == 3 else int(frac) * (10 ** (3 - len(frac)))
            time_ms = minutes * 60_000 + seconds * 1000 + millis
            lines.append(LyricLine(time_ms=time_ms, text=content))
    lines.sort(key=lambda l: l.time_ms)
    return lines


# (规范化路径, 错误码) → 上次告警时间：真实读错每 5 分钟至多一条，
# 防止单曲循环或连续命中的坏文件把日志刷爆；只抑制重复日志，不永久禁读
_READ_FAIL_WARN_MIN_INTERVAL = 300.0
_read_fail_warned: dict = {}


def _warn_read_failure(path: str, exc: OSError) -> None:
    key = (os.path.normcase(os.path.abspath(path)), exc.errno)
    now = time.monotonic()
    if now - _read_fail_warned.get(key, -_READ_FAIL_WARN_MIN_INTERVAL) < _READ_FAIL_WARN_MIN_INTERVAL:
        return
    _read_fail_warned[key] = now
    log_warning(f"歌词文件读取失败: {os.path.basename(path)} "
                f"({type(exc).__name__}: errno {exc.errno})，按无歌词处理")


def _read_lrc_file(path: str) -> Optional[list]:
    """读取并解析 .lrc。

    返回歌词行列表；文件可读但没有有效歌词行返回 []；
    打开/读取本身出错（I/O 错误、文件消失等）返回 None，由调用方跳过该候选，
    错误绝不向上传播——歌词故障不应打断正在播放的音频。
    """
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                text = f.read()
            return _parse_lrc_text(text)
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            _warn_read_failure(path, exc)
            return None
        except LookupError:
            continue
    return []


def _try_exact_match(directory: str, base_name: str) -> Optional[str]:
    """在指定目录中精确匹配同名 .lrc 文件"""
    exact_path = os.path.join(directory, base_name + ".lrc")
    if os.path.isfile(exact_path):
        return exact_path
    return None


def _try_fuzzy_match(directory: str, base_name: str,
                     threshold: float, exclude: frozenset = frozenset()) -> tuple:
    """在指定目录中模糊匹配最相似的 .lrc 文件，返回 (path, ratio) 或 (None, 0)

    exclude：规范化绝对路径集合，评分前直接剔除——同一次加载中读取失败的
    候选不再重复尝试（坏文件若恰好是最佳匹配，退回次佳候选而不是死磕）"""
    norm_base = _normalize_name(base_name)
    best_path, best_ratio = None, 0.0
    try:
        entries = os.listdir(directory)
    except OSError:
        return None, 0.0
    for fname in entries:
        if not fname.lower().endswith(".lrc"):
            continue
        full = os.path.join(directory, fname)
        if os.path.normcase(os.path.abspath(full)) in exclude:
            continue
        candidate = os.path.splitext(fname)[0]
        ratio = difflib.SequenceMatcher(
            None, norm_base, _normalize_name(candidate)
        ).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_path = full
    if best_path and best_ratio >= threshold:
        return best_path, best_ratio
    return None, 0.0


def load_lyrics(song_path: str, lyrics_dir: str = "", fuzzy_match: bool = True,
                 fuzzy_threshold: float = 0.75) -> LyricsData:
    base_name = os.path.splitext(os.path.basename(song_path))[0]
    song_dir = os.path.dirname(os.path.abspath(song_path))

    # 候选目录列表，歌词库优先
    search_dirs = []
    if lyrics_dir:
        ld = os.path.abspath(lyrics_dir)
        if os.path.isdir(ld):
            search_dirs.append(ld)
    search_dirs.append(song_dir)

    # 本次加载中读取失败的规范化路径：精确失败的候选不再被模糊匹配重试
    failed = set()

    # 逐目录执行双匹配（精确 → 模糊），第一个命中即返回
    for d in search_dirs:
        # 精确匹配
        exact_path = _try_exact_match(d, base_name)
        if exact_path and os.path.normcase(os.path.abspath(exact_path)) not in failed:
            lines = _read_lrc_file(exact_path)
            if lines is None:
                failed.add(os.path.normcase(os.path.abspath(exact_path)))
            elif lines:
                return LyricsData(lines=lines, source_path=exact_path,
                                   match_type="exact", similarity=1.0)

        # 模糊匹配：读到坏文件时退回次佳候选（限次，避免慢介质反复扫描）
        if not fuzzy_match:
            continue
        for _ in range(3):
            fuzzy_path, ratio = _try_fuzzy_match(d, base_name, fuzzy_threshold,
                                                 exclude=frozenset(failed))
            if not fuzzy_path:
                break
            lines = _read_lrc_file(fuzzy_path)
            if lines is None:
                failed.add(os.path.normcase(os.path.abspath(fuzzy_path)))
                continue
            if lines:
                return LyricsData(lines=lines, source_path=fuzzy_path,
                                   match_type="fuzzy", similarity=ratio)
            # 读到内容但没有有效歌词行：与原行为一致，转下一目录
            break

    return LyricsData(lines=[], source_path=None, match_type="none")


def lyrics_from_lines(lines: list) -> LyricsData:
    """从 [(time_ms, text), ...] 或 [LyricLine, ...] 列表构建 LyricsData"""
    parsed = []
    for item in lines:
        if isinstance(item, LyricLine):
            parsed.append(item)
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            parsed.append(LyricLine(time_ms=int(item[0]), text=str(item[1])))
    parsed.sort(key=lambda l: l.time_ms)
    return LyricsData(lines=parsed, source_path=None, match_type="online")


def _normalize_name(name: str) -> str:
    name = name.lower()
    name = re.sub(r"[\(\[（【][^)\]）】]*[\)\]）】]", "", name)
    name = re.sub(r"[-_·—]", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name
