"""TUI 镜像广播器：把播放器终端输出（rich 的 ANSI 流）实时转发给外部渲染器。

协议（TCP loopback，默认 :29718，帧 = 4字节LE长度 + payload）：
  首帧  JSON: {"cols":..,"rows":..}  —— 播放器控制台当前尺寸（连接时/尺寸变化时推）
  后续  播放器 stdout 的原始 ANSI 字节（truecolor 已开，rich 整帧写入）

非阻塞发送：慢客户端直接丢弃（渲染器侧有重连循环），绝不阻塞 UI 线程。
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time

DEFAULT_PORT = 29718


class UiMirror:
    def __init__(self, port: int = DEFAULT_PORT):
        self.port = port or DEFAULT_PORT
        self._srv: socket.socket | None = None
        self._clients: set[socket.socket] = set()
        self._lock = threading.Lock()
        self._closed = False
        self._size = (0, 0)  # (cols, rows)

    # ---------- 生命周期 ----------

    def start(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("127.0.0.1", self.port))
        except OSError:
            try:
                srv.bind(("127.0.0.1", 0))
            except OSError:
                srv.close()
                return
            self.port = srv.getsockname()[1]
        srv.listen(4)
        self._srv = srv
        threading.Thread(target=self._accept_loop, daemon=True,
                         name="ui-mirror-accept").start()

    def close(self) -> None:
        self._closed = True
        try:
            if self._srv:
                self._srv.close()
        except OSError:
            pass
        with self._lock:
            clients = list(self._clients)
            self._clients.clear()
        for c in clients:
            try:
                c.close()
            except OSError:
                pass

    # ---------- 发送 ----------

    def set_size(self, cols: int, rows: int) -> None:
        """控制台尺寸变化时推送新的 header（渲染器据此调整 pyte 网格）。"""
        if cols <= 0 or rows <= 0:
            return
        with self._lock:
            changed = (cols, rows) != self._size
            self._size = (cols, rows)
        if changed:
            self._send_header_all()

    def broadcast_text(self, text: str) -> None:
        """转发一段终端输出（\n 结尾不做假设，原样转发字节）。"""
        self._broadcast(text.encode("utf-8", errors="replace"))

    # ---------- 内部 ----------

    def _frame(self, payload: bytes) -> bytes:
        return struct.pack("<I", len(payload)) + payload

    def _header_payload(self) -> bytes:
        return json.dumps({"cols": self._size[0], "rows": self._size[1]},
                          ensure_ascii=False).encode("utf-8")

    def _send_header_all(self) -> None:
        with self._lock:
            size = self._size
        if size[0] <= 0:
            return
        self._broadcast(self._header_payload(), is_header=True)

    def _broadcast(self, payload: bytes, is_header: bool = False) -> None:
        if self._closed or not payload:
            return
        frame = self._frame(payload)
        with self._lock:
            clients = list(self._clients)
        dead = []
        for c in clients:
            try:
                c.setblocking(False)
                c.sendall(frame)  # 非阻塞：缓冲满抛 BlockingIOError → 丢弃
            except (BlockingIOError, OSError):
                dead.append(c)
        if dead:
            with self._lock:
                for c in dead:
                    self._clients.discard(c)
            for c in dead:
                try:
                    c.close()
                except OSError:
                    pass

    def _accept_loop(self) -> None:
        while not self._closed:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                break
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            # 新客户端先发尺寸头，再收后续流
            with self._lock:
                size = self._size
                self._clients.add(conn)
            if size[0] > 0:
                try:
                    conn.setblocking(True)
                    conn.settimeout(1.0)
                    conn.sendall(self._frame(self._header_payload()))
                except OSError:
                    with self._lock:
                        self._clients.discard(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass


class MirrorWriter:
    """rich Console.file 的替身：写真实 stdout 的同时把内容镜像给 UiMirror。

    缓冲策略：write 只追加缓冲；两个触发点外发——
      1) flush() 时（console.print 路径）
      2) 20ms 定时线程（live.update 路径不 flush，定时兜底保证延迟有界）
    """

    def __init__(self, inner, mirror: UiMirror, max_buffer: int = 65536):
        self._inner = inner
        self._mirror = mirror
        self._buf: list[str] = []
        self._buf_len = 0
        self._max_buffer = max_buffer
        self._lock = threading.Lock()
        self._closing = False
        self._flusher = threading.Thread(target=self._flush_loop, daemon=True,
                                         name="mirror-flusher")
        self._flusher.start()

    def _flush_loop(self):
        while not self._closing:
            time.sleep(0.02)
            self._drain()

    def _drain(self):
        with self._lock:
            if not self._buf:
                return
            text = "".join(self._buf)
            self._buf.clear()
            self._buf_len = 0
        try:
            self._mirror.broadcast_text(text)
        except Exception:
            pass

    def write(self, s: str) -> int:
        r = self._inner.write(s)
        with self._lock:
            self._buf.append(s)
            self._buf_len += len(s)
            overflow = self._buf_len >= self._max_buffer
        if overflow:
            self._drain()
        return r

    def flush(self) -> None:
        self._inner.flush()
        self._drain()

    # ---- 代理 rich 会探测的属性 ----
    def isatty(self) -> bool:
        try:
            return bool(self._inner.isatty())
        except Exception:
            return False

    @property
    def encoding(self):
        return getattr(self._inner, "encoding", "utf-8")

    def fileno(self) -> int:
        return self._inner.fileno()

    def writable(self) -> bool:
        return True

    def close(self) -> None:  # 不真正关闭（所有权在真实 stdout）
        self._closing = True
        self._drain()

    @property
    def closed(self) -> bool:
        return getattr(self._inner, "closed", False)
