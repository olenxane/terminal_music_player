"""音乐文件扫描与播放列表管理"""
from __future__ import annotations
import os
import random
from dataclasses import dataclass, field
from typing import Optional

SUPPORTED_EXTS = {".mp3",".wav",".flac",".ogg",".m4a",".aac"}


def scan_music_dir(path: str) -> list:
    path = os.path.expanduser(path)
    results = []
    if os.path.isfile(path):
        if os.path.splitext(path)[1].lower() in SUPPORTED_EXTS:
            return [os.path.abspath(path)]
        return []
    if not os.path.isdir(path):
        return []
    for root, _dirs, files in os.walk(path):
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in SUPPORTED_EXTS:
                results.append(os.path.abspath(os.path.join(root, fn)))
    return results


def scan_music_dirs(paths: list) -> list:
    """扫描多个目录/文件，合并结果并去重（保留首次出现的顺序）"""
    seen = set()
    results = []
    for p in paths:
        for f in scan_music_dir(p):
            if f not in seen:
                seen.add(f)
                results.append(f)
    return results


@dataclass
class Playlist:
    tracks: list = field(default_factory=list)
    index: int = 0
    mode: str = "sequential"  # sequential / shuffle / random / repeat_one / repeat_all
    _shuffle_order: list = field(default_factory=list)
    _random_history: list = field(default_factory=list)  # 真·随机模式的播放历史（供 prev 回退）
    _queue: list = field(default_factory=list)  # FIFO 播放队列（存储 track 索引或 OnlineTrack）
    _buffer_stack: list = field(default_factory=list)  # LIFO 播放历史缓冲栈
    _from_queue: bool = False  # 当前是否处于队列/缓冲栈模式
    _peek_cache: Optional[int] = field(default=None, repr=False)  # peek_next 候选缓存（gapless 预热一致性）
    _peek_fingerprint: tuple = field(default=(), repr=False)  # 缓存时的状态指纹（index/mode/队列/曲库）

    def load_dir(self, path: str):
        self.tracks = scan_music_dir(path)
        self.index = 0
        self._peek_cache = None
        self._rebuild_shuffle()
        self._random_history.clear()

    def load_dirs(self, paths: list):
        self.tracks = scan_music_dirs(paths)
        self.index = 0
        self._peek_cache = None
        self._rebuild_shuffle()
        self._random_history.clear()

    def _rebuild_shuffle(self):
        self._shuffle_order = list(range(len(self.tracks)))
        random.shuffle(self._shuffle_order)

    @property
    def current(self):
        if not self.tracks:
            return None
        return self.tracks[self.index]

    def set_mode(self, mode: str):
        self.mode = mode
        self._peek_cache = None
        if mode == "shuffle":
            self._rebuild_shuffle()
        elif mode == "random":
            self._random_history.clear()

    def _peek_state_fingerprint(self) -> tuple:
        """影响下一首预测的状态指纹（index 被外部修改时也能检出缓存过期）"""
        return (self.index, self.mode, len(self._queue), len(self.tracks))

    def peek_next(self):
        """预演下一首（不移动指针、不改历史、不弹队列）。

        返回本地曲目索引；无法预测（队列首是在线曲目、shuffle 轮末、
        sequential 到达列表末尾等）返回 None。gapless 预热依赖本方法保证
        "预热曲目 == 实际播放曲目"。缓存非 None 候选避免随机模式重复抽取，
        并用状态指纹防止外部修改 index/队列后返回过期候选。
        """
        fp = self._peek_state_fingerprint()
        if self._peek_cache is not None and self._peek_fingerprint == fp:
            return self._peek_cache
        if not self.tracks:
            return None
        cand = None
        if self._queue:
            item = self._queue[0]
            if isinstance(item, int) and 0 <= item < len(self.tracks):
                cand = item
            # 队列首是在线曲目：不参与本地预演，由上层走原换曲路径
        elif self.mode == "repeat_one":
            cand = self.index
        elif self.mode == "random":
            cand = random.randrange(len(self.tracks))
        elif self.mode == "shuffle":
            pos = (self._shuffle_order.index(self.index)
                   if self.index in self._shuffle_order else -1)
            pos += 1
            if pos < len(self._shuffle_order):
                cand = self._shuffle_order[pos]
            # 轮末要重洗新一轮，结果不可预演 → None
        else:
            # sequential / repeat_all
            if not (self.mode == "sequential"
                    and self.index == len(self.tracks) - 1):
                cand = (self.index + 1) % len(self.tracks)
        if cand is not None:
            self._peek_cache = cand
            self._peek_fingerprint = fp
        return cand

    def peek_ahead(self, count: int = 3) -> list:
        """预演接下来 count 首本地曲目索引（不移动指针、不改历史、不弹队列）。

        与 peek_next 同源：队列/模式语义一致。用于响度预处理的多级前瞻——
        深度 1 只能盖住"完整听完当前曲"的场景，短曲目或偶尔手动跳歌时
        来不及测量；深度 3 给 worker 留出数倍曲长的测量窗口。

        不可预测的位置（shuffle 轮末、队列中在线曲目之后、random 模式深度
        >1）直接截断返回已确定的部分；去重保序（repeat_one 只出现一次）。
        预测不准的代价仅为多测几首最终也会播到的歌（缓存命中即跳过），
        不影响正确性。
        """
        out = []
        if not self.tracks or count <= 0:
            return out
        n = len(self.tracks)

        def _push(cand):
            if cand is not None and isinstance(cand, int) \
                    and 0 <= cand < n and cand not in out:
                out.append(cand)

        # 1) 队列中的本地曲目（FIFO 连续段；遇在线曲目终止——其后顺序不定）
        for item in self._queue:
            if len(out) >= count:
                return out
            if isinstance(item, int):
                _push(item)
            else:
                return out
        if len(out) >= count:
            return out

        # 2) 队列之后的模式内预测
        if self.mode == "repeat_one":
            _push(self.index)
            return out
        if self.mode == "random":
            if not out:
                _push(self.peek_next())
            return out  # 随机模式深度 1 之后不可预测
        if self.mode == "shuffle":
            pos = (self._shuffle_order.index(self.index)
                   if self.index in self._shuffle_order else -1)
            while len(out) < count:
                pos += 1
                if pos >= len(self._shuffle_order):
                    break  # 轮末重洗不可预测
                _push(self._shuffle_order[pos])
            return out
        # sequential / repeat_all
        if self.mode == "sequential" and self.index == n - 1 and not self._queue:
            return out
        idx = self.index
        while len(out) < count:
            idx += 1
            if self.mode == "sequential" and idx >= n:
                break
            _push(idx % n)
        return out

    def consume_next(self):
        """消费 peek_next 的候选（结果与预演一致），无有效缓存时退回 next()。

        仅用于 gapless 自动换曲路径；手动切曲仍走 next()。
        """
        if (self._peek_cache is not None
                and self._peek_fingerprint == self._peek_state_fingerprint()):
            cand = self._peek_cache
        else:
            cand = None
        self._peek_cache = None
        self._peek_fingerprint = ()
        if cand is None or not self.tracks:
            return self.next()
        if self._queue:
            # peek 后用户又加了队列：按队列语义正常弹出，忽略旧候选
            return self.next_from_queue()
        if self.mode == "random":
            self._random_history.append(self.index)
        self.index = cand
        return self.current

    def next(self):
        self._peek_cache = None  # 手动前进使预演缓存失效
        if not self.tracks:
            return None
        if self.mode == "repeat_one":
            return self.current
        if self.mode == "random":
            # 真·随机播放：独立抽取，允许重复（可能抽到刚播完的同一首）
            self._random_history.append(self.index)
            self.index = random.randrange(len(self.tracks))
        elif self.mode == "shuffle":
            if self.index in self._shuffle_order:
                pos = self._shuffle_order.index(self.index)
            else:
                pos = -1
            pos += 1
            if pos >= len(self._shuffle_order):
                # 一轮播完后重洗新一轮；新一轮首曲不与刚播完的重复
                prev_index = self.index
                self._rebuild_shuffle()
                if len(self._shuffle_order) > 1 and self._shuffle_order[0] == prev_index:
                    self._shuffle_order[0], self._shuffle_order[-1] = \
                        self._shuffle_order[-1], self._shuffle_order[0]
                pos = 0
            self.index = self._shuffle_order[pos]
        else:
            self.index = (self.index + 1) % len(self.tracks)
        return self.current

    def prev(self):
        self._peek_cache = None  # 手动后退使预演缓存失效
        if not self.tracks:
            return None
        if self.mode == "random":
            # 真·随机按历史回退；丢弃失效索引，无历史时退化为随机抽
            while self._random_history:
                i = self._random_history.pop()
                if 0 <= i < len(self.tracks):
                    self.index = i
                    return self.current
            self.index = random.randrange(len(self.tracks))
        elif self.mode == "shuffle" and self._shuffle_order:
            pos = self._shuffle_order.index(self.index) if self.index in self._shuffle_order else 0
            pos = (pos - 1) % len(self._shuffle_order)
            self.index = self._shuffle_order[pos]
        else:
            self.index = (self.index - 1) % len(self.tracks)
        return self.current

    def jump_to(self, i: int):
        self._peek_cache = None
        if 0 <= i < len(self.tracks):
            self.index = i
        return self.current

    # ---------------- 播放队列（FIFO） ----------------
    def add_to_queue(self, i: int):
        """添加歌曲索引到播放队列末尾"""
        self._peek_cache = None  # 队列变化影响下一首预演
        if 0 <= i < len(self.tracks):
            self._queue.append(i)

    def has_queue(self) -> bool:
        return len(self._queue) > 0

    def queue_len(self) -> int:
        return len(self._queue)

    def is_in_queue(self, i: int) -> bool:
        return i in self._queue

    def is_online_in_queue(self, track) -> bool:
        """检查在线歌曲是否已在队列中（按 platform + song_id 比对）"""
        for item in self._queue:
            if hasattr(item, "platform") and hasattr(item, "song_id"):
                if item.platform == track.platform and item.song_id == track.song_id:
                    return True
        return False

    def add_online_to_queue(self, track):
        """添加在线歌曲到播放队列末尾"""
        self._peek_cache = None
        self._queue.append(track)

    def next_from_queue(self):
        """弹出队列首项（纯弹出，不入缓冲栈），返回 int（本地索引）或 OnlineTrack（在线歌曲）。

        缓冲栈由调用方维护：前进时先把当前曲目压栈（push_buffer），
        后退时把当前曲目插回队首（push_queue_front），保证 n/p 对称无丢失。
        """
        if not self._queue:
            return None
        self._peek_cache = None
        item = self._queue.pop(0)
        self._from_queue = True
        if isinstance(item, int):
            self.index = item
            return self.current
        return item

    def pop_queue_skip(self):
        """弹出队列首项但不推入缓冲栈（用于跳过不可用歌曲）"""
        if not self._queue:
            return None
        item = self._queue.pop(0)
        return item

    def push_buffer(self, item):
        """把离开的当前曲目压入历史缓冲栈（n/p 前进时调用）"""
        self._buffer_stack.append(item)

    def push_queue_front(self, item):
        """把离开的当前曲目插回队列首部（p 后退时调用，保证 n 可返回）"""
        self._queue.insert(0, item)

    def prev_from_buffer(self):
        """从缓冲栈弹出末项（上一首），返回 int 或 OnlineTrack"""
        if not self._buffer_stack:
            return None
        self._peek_cache = None
        item = self._buffer_stack.pop()
        if isinstance(item, int):
            self.index = item
            return self.current
        return item

    def has_buffer(self) -> bool:
        return len(self._buffer_stack) > 0

    def buffer_len(self) -> int:
        return len(self._buffer_stack)

    def clear_buffer(self):
        """清空缓冲栈并退出队列模式"""
        self._buffer_stack.clear()
        self._from_queue = False

    def clear_queue(self):
        self._peek_cache = None
        self._queue.clear()
