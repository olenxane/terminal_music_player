"""TCP loopback 客户端 + NDJSON 读行 → Queue → 渲染线程（对照 ipc.rs）。

渲染线程用 MsgWaitForMultipleObjectsEx 等本模块 SetEvent 的事件，
消息到达时立即唤醒，无需轮询。
"""
from __future__ import annotations

import os
import queue
import socket
import tempfile
import threading
import time

from .win32 import kernel32

DEFAULT_PORT = 29717
RECONNECT_DELAY = 1.0
READ_TIMEOUT = 2.0


def resolve_port() -> int:
    """%TEMP%/tmp_lyrics_port 兜底文件优先，其次默认端口。"""
    p = os.path.join(tempfile.gettempdir(), "tmp_lyrics_port")
    try:
        with open(p, "r", encoding="ascii") as f:
            port = int(f.read().strip())
            if port > 0:
                return port
    except (OSError, ValueError):
        pass
    return DEFAULT_PORT


class WakeEvent:
    """新消息到达时置位的 Win32 事件（auto-reset）。"""

    def __init__(self):
        self._h = kernel32.CreateEventW(None, False, False, None)

    def raw(self) -> int:
        return self._h

    def close(self):
        if self._h:
            kernel32.CloseHandle(self._h)
            self._h = 0


def spawn(msg_queue: "queue.Queue[str]", wake: WakeEvent) -> threading.Thread:
    """启动 IPC 线程。msg_queue 收到每一行 NDJSON（未解析），到达即 SetEvent。"""
    def loop():
        while True:
            port = resolve_port()
            try:
                conn = socket.create_connection(("127.0.0.1", port), timeout=3.0)
                print(f"[ipc] 已连接 127.0.0.1:{port}", flush=True)
                conn.settimeout(READ_TIMEOUT)
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                _run_conn(conn, msg_queue, wake)
                print("[ipc] 连接断开，1s 后重连", flush=True)
            except OSError as e:
                print(f"[ipc] 连接失败({port}): {e}", flush=True)
            time.sleep(RECONNECT_DELAY)

    t = threading.Thread(target=loop, daemon=True, name="lw-ipc")
    t.start()
    return t


def _run_conn(conn: socket.socket, msg_queue: "queue.Queue[str]",
              wake: WakeEvent):
    buf = b""
    while True:
        try:
            chunk = conn.recv(65536)
        except socket.timeout:
            continue  # 读超时：回环检查连接还活着
        except OSError:
            return
        if not chunk:
            return  # EOF：服务端关闭
        buf += chunk
        while True:
            idx = buf.find(b"\n")
            if idx < 0:
                break
            line = buf[:idx].decode("utf-8", errors="replace").rstrip("\r")
            buf = buf[idx + 1:]
            if line:
                try:
                    msg_queue.put_nowait(line)
                    kernel32.SetEvent(wake.raw())
                except queue.Full:
                    pass
