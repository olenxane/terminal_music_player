"""播放状态机 + NDJSON 解析（对照 state.rs）。

进度外推：pos = anchor_pos_ms + (now - anchor_at)（playing 时），暂停冻结。
心跳超时（>6s）→ 判定播放器死亡。
"""
from __future__ import annotations

import base64
import bisect
import json
import time


class PlayKind:
    Playing = 0
    Paused = 1
    Stopped = 2


HEARTBEAT_TIMEOUT = 6.0  # 秒


class Track:
    __slots__ = ("title", "artist", "album", "duration_ms")

    def __init__(self, title="", artist="", album="", duration_ms=0):
        self.title = title
        self.artist = artist
        self.album = album
        self.duration_ms = duration_ms

    def clone(self) -> "Track":
        return Track(self.title, self.artist, self.album, self.duration_ms)


class LyricLine:
    __slots__ = ("time_ms", "text")

    def __init__(self, time_ms: int, text: str):
        self.time_ms = time_ms
        self.text = text


# ---------- IpcMsg ----------
class IpcMsg:
    """type: snapshot|pos|line|heartbeat|stop"""
    __slots__ = ("type", "state", "pos_ms", "ts_ms", "seq", "track",
                 "lyrics", "cover", "index", "bands")

    def __init__(self, type_: str):
        self.type = type_
        self.state = PlayKind.Stopped
        self.pos_ms = 0
        self.ts_ms = 0
        self.seq = 0
        self.track: Track | None = None
        self.lyrics: list[LyricLine] = []
        self.cover: bytes | None = None
        self.index = 0
        self.bands: list[float] = []


def _parse_state(s) -> int:
    return {"playing": PlayKind.Playing, "paused": PlayKind.Paused}.get(s, PlayKind.Stopped)


def parse_line(line: str) -> IpcMsg | None:
    try:
        v = json.loads(line)
    except (json.JSONDecodeError, ValueError):
        return None
    ty = v.get("type")
    if ty in ("snapshot", "track"):
        m = IpcMsg("snapshot")
        m.state = _parse_state(v.get("state", "stopped"))
        m.pos_ms = int(v.get("pos_ms", 0) or 0)
        m.ts_ms = int(v.get("ts", 0) or 0)
        m.seq = int(v.get("seq", 0) or 0)
        t = v.get("track") or {}
        m.track = Track(
            title=str(t.get("title", "")),
            artist=str(t.get("artist", "")),
            album=str(t.get("album", "")),
            duration_ms=int(t.get("duration_ms", 0) or 0),
        )
        raw_lyrics = v.get("lyrics") or []
        lyrics = []
        for e in raw_lyrics:
            if isinstance(e, (list, tuple)) and len(e) >= 2:
                try:
                    lyrics.append(LyricLine(int(e[0]), str(e[1])))
                except (TypeError, ValueError):
                    continue
        m.lyrics = lyrics
        cov = v.get("cover_b64")
        m.cover = base64.b64decode(cov) if cov else None
        return m
    if ty == "pos":
        m = IpcMsg("pos")
        m.state = _parse_state(v.get("state", "stopped"))
        m.pos_ms = int(v.get("pos_ms", 0) or 0)
        m.ts_ms = int(v.get("ts", 0) or 0)
        return m
    if ty == "line":
        m = IpcMsg("line")
        m.index = int(v.get("line_index", 0) or 0)
        return m
    if ty == "spectrum":
        m = IpcMsg("spectrum")
        raw = v.get("bands")
        if isinstance(raw, list):
            for b in raw:
                if isinstance(b, (int, float)) and not isinstance(b, bool):
                    m.bands.append(max(0.0, min(1.0, b / 100.0)))
        return m
    if ty == "heartbeat":
        return IpcMsg("heartbeat")
    if ty == "stop":
        return IpcMsg("stop")
    return None


def line_index_at(lyrics: list[LyricLine], pos_ms: int) -> int:
    """最后一个 time_ms <= pos 的下标（partition_point - 1）。"""
    times = [l.time_ms for l in lyrics]
    return bisect.bisect_right(times, pos_ms) - 1


class PlayerState:
    def __init__(self):
        self.track: Track | None = None
        self.lyrics: list[LyricLine] = []
        self.cover: bytes | None = None
        self.kind = PlayKind.Stopped
        self._anchor_pos_ms = 0
        self._anchor_at = time.monotonic()
        self._last_msg_at = time.monotonic() - HEARTBEAT_TIMEOUT
        self.connected = False
        self.line_index = -1
        self._seq = 0

    def apply(self, m: IpcMsg) -> bool:
        """处理一条消息；返回是否有结构性变化（需重触发 on_track）。"""
        self._last_msg_at = time.monotonic()
        if m.type == "snapshot":
            structure_changed = (m.seq != self._seq or
                                 (self.track.title if self.track else None) != m.track.title)
            self._seq = m.seq
            self.track = m.track
            self.lyrics = m.lyrics
            self.cover = m.cover
            self._set_anchor(m.state, m.pos_ms)
            self.connected = True
            self._recompute_line()
            return structure_changed
        if m.type == "pos":
            was = self.kind
            self._set_anchor(m.state, m.pos_ms)
            self._recompute_line()
            return was != m.state
        if m.type == "line":
            self.line_index = m.index
            return False
        if m.type == "heartbeat":
            return False
        if m.type == "stop":
            self.connected = False
            self.kind = PlayKind.Stopped
            return True
        return False

    def _set_anchor(self, kind: int, pos_ms: int):
        self.kind = kind
        self._anchor_pos_ms = pos_ms
        self._anchor_at = time.monotonic()

    def pos_ms(self) -> int:
        if self.kind == PlayKind.Playing:
            return self._anchor_pos_ms + int((time.monotonic() - self._anchor_at) * 1000)
        return self._anchor_pos_ms

    def heartbeat_expired(self) -> bool:
        return self.connected and (time.monotonic() - self._last_msg_at) > HEARTBEAT_TIMEOUT

    def mark_dead(self):
        self.connected = False

    def _recompute_line(self):
        self.line_index = line_index_at(self.lyrics, self.pos_ms())

    def tick_line(self):
        self._recompute_line()
