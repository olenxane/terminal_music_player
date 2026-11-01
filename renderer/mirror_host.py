"""attach 外壳模式的数据源：连接播放器的 TUI 镜像端口，喂同一个 TerminalModel。

与 PtyHost 接口对齐（state_changed / start / stop / restart / write / is_alive /
started_at），main.py 的接线代码几乎不变。键盘输入在 attach 模式下无去处，
write() 为空操作（窗口只读）。

协议：4字节LE长度 + payload；首帧/尺寸变化帧为 JSON {"cols":..,"rows":..}，
其余为播放器 stdout 的原始 ANSI 字节。
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time
import codecs

import yaml
from PySide6.QtCore import QObject, Signal

from pty_host import append_log

DEFAULT_PORT = 29718
CONNECT_RETRY_SEC = 2.0


class MirrorHost(QObject):
    """一个 attach 会话。断开后由 main.py 的 auto_restart 逻辑重连。"""

    state_changed = Signal(str)      # running / stopped / exited / error
    size_changed = Signal(int, int)  # 播放器控制台 cols/rows

    def __init__(self, model, player_root: str):
        super().__init__()
        self._model = model
        self._player_root = str(player_root)
        self._sock: socket.socket | None = None
        self._alive = False
        self._stopping = False
        self._gen = 0
        self._reader_thread = None
        self._lock = threading.Lock()
        self.started_at = 0.0
        self._first_attempt = True

    @property
    def is_alive(self) -> bool:
        return self._alive

    def _resolve_port(self) -> int:
        try:
            import os
            cfg_path = os.path.join(self._player_root, "config.yaml")
            with open(cfg_path, "r", encoding="utf-8") as f:
                y = yaml.safe_load(f) or {}
            return int(y.get("ui_mirror_port", DEFAULT_PORT) or DEFAULT_PORT)
        except Exception:
            return DEFAULT_PORT

    def start(self) -> bool:
        with self._lock:
            if self._alive:
                return False
            self._stopping = False
            self._alive = True
            self._gen += 1
            gen = self._gen
        self._reader_thread = threading.Thread(
            target=self._reader, args=(gen,), daemon=True)
        self._reader_thread.start()
        return True

    def _reader(self, gen: int):
        port = self._resolve_port()
        first = self._first_attempt
        self._first_attempt = False
        while True:
            if self._stopping:
                return
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=3.0)
            except OSError as e:
                if first:
                    append_log(f"mirror 连接失败({port}): {e}")
                    first = False
                time.sleep(CONNECT_RETRY_SEC)
                continue
            with self._lock:
                if gen != self._gen or self._stopping:
                    try:
                        sock.close()
                    except OSError:
                        pass
                    return
                self._sock = sock
            self.started_at = time.time()
            self._model.clear()
            self.state_changed.emit("running")
            try:
                self._read_loop(sock)
            except Exception as e:
                append_log(f"mirror 读线程异常: {type(e).__name__}: {e}")
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
                with self._lock:
                    self._sock = None
            if self._stopping:
                return
            self.state_changed.emit("exited")
            return  # 交给 main.py 的 auto_restart 重连

    def _read_loop(self, sock: socket.socket):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        buf = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                return
            buf += chunk
            while True:
                if len(buf) < 4:
                    break
                (n,) = struct.unpack("<I", buf[:4])
                if n > 8 * 1024 * 1024:
                    raise ValueError(f"镜像帧超长: {n}")
                if len(buf) < 4 + n:
                    break
                payload = buf[4:4 + n]
                buf = buf[4 + n:]
                self._dispatch(payload, decoder)

    def _dispatch(self, payload: bytes, decoder):
        # 尺寸头：JSON 且带 cols 键
        if payload[:1] == b"{":
            try:
                head = json.loads(payload.decode("utf-8"))
                if isinstance(head, dict) and "cols" in head:
                    cols = max(30, int(head["cols"]))
                    rows = max(3, int(head["rows"]))
                    self._model.resize(rows, cols)
                    self.size_changed.emit(cols, rows)
                    return
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                pass
        text = decoder.decode(payload)
        if text:
            try:
                self._model.feed(text)
            except Exception as e:
                # 与 PtyHost 同策略：解析异常丢弃数据保住消费循环
                append_log(f"pyte 解析异常(数据已丢弃): {type(e).__name__}: {e}")

    def write(self, text: str) -> None:
        """attach 模式只读，键盘输入无去处。"""

    def stop(self, timeout: float = 3.0) -> None:
        with self._lock:
            if not self._alive:
                return
            self._stopping = True
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        t0 = time.time()
        while (self._reader_thread is not None
               and self._reader_thread.is_alive()
               and time.time() - t0 < timeout):
            time.sleep(0.05)
        with self._lock:
            self._alive = False
            self._sock = None
        self.state_changed.emit("stopped")

    def restart(self) -> bool:
        self.stop()
        return self.start()
