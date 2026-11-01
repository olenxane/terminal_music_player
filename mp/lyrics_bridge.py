"""歌词壁纸 IPC 桥：TCP loopback + NDJSON 服务端。

渲染器（lyric-wallpaper.exe）连 127.0.0.1:port；连接后立即推 snapshot，
之后事件推送 + 3s 心跳。任何一处异常都不允许影响播放线程。

用法：
    bridge = LyricsBridge(port, snapshot_provider)
    bridge.start()
    bridge.broadcast(msg_dict)
    bridge.close()
"""
from __future__ import annotations

import base64
import json
import os
import socket
import tempfile
import threading
import time

DEFAULT_PORT = 29717
PORT_FILE = os.path.join(tempfile.gettempdir(), "tmp_lyrics_port")
HEARTBEAT_SEC = 3.0


def b64(data: bytes | None) -> str | None:
    if not data:
        return None
    return base64.b64encode(data).decode("ascii")


def wic_safe_cover(data: bytes | None) -> bytes | None:
    """封面转码成 Windows WIC 一定能解的格式。

    渲染器用 WIC 解码；JPEG/PNG/BMP 原样放行，webp/gif/其他用 PIL
    转 JPEG（无透明）或 PNG（有透明）。PIL 不可用/转码失败返回原数据。
    """
    if not data or len(data) < 12:
        return data
    if data[:2] == b"\xff\xd8" or data[:8] == b"\x89PNG\r\n\x1a\n" \
            or data[:2] == b"BM":
        return data  # JPEG / PNG / BMP，WIC 原生支持
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        has_alpha = im.mode in ("RGBA", "LA", "PA") or \
            "transparency" in im.info
        buf = io.BytesIO()
        if has_alpha:
            im.save(buf, "PNG")
        else:
            im.convert("RGB").save(buf, "JPEG", quality=88)
        return buf.getvalue()
    except Exception:
        return data


class LyricsBridge:
    def __init__(self, port: int = DEFAULT_PORT, snapshot_provider=None):
        self.port = port or DEFAULT_PORT
        # snapshot_provider() -> dict|None：新客户端连接时立即推送的全量状态
        self._snapshot_provider = snapshot_provider
        self._clients: set[socket.socket] = set()
        self._lock = threading.Lock()
        self._srv: socket.socket | None = None
        self._closed = False

    # ---------- 生命周期 ----------

    def start(self) -> None:
        """起监听 + 心跳线程；bind 失败退避随机端口并写兜底文件。"""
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
        # 实际端口写兜底文件，渲染器侧优先读它
        try:
            with open(PORT_FILE, "w", encoding="ascii") as f:
                f.write(str(self.port))
        except OSError:
            pass
        threading.Thread(target=self._accept_loop, daemon=True,
                         name="lyrics-bridge-accept").start()
        threading.Thread(target=self._heartbeat_loop, daemon=True,
                         name="lyrics-bridge-hb").start()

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

    def has_clients(self) -> bool:
        with self._lock:
            return bool(self._clients)

    def broadcast_spectrum(self, levels, bands: int = 32) -> None:
        """推一帧频谱：按 bands 段取均值，量化成 0..100 整数减小包体。"""
        if self._closed or not self.has_clients():
            return
        try:
            n = len(levels)
            if n == 0:
                return
            out = []
            for i in range(bands):
                a = i * n // bands
                b = max(a + 1, (i + 1) * n // bands)
                seg = levels[a:b]
                out.append(int(max(0.0, min(1.0, float(sum(seg)) / len(seg))) * 100))
        except (TypeError, ValueError):
            return
        self.broadcast({"type": "spectrum", "bands": out})

    def broadcast(self, msg: dict) -> None:
        """向全部客户端推一条 NDJSON；发不出去的客户端丢弃。"""
        if self._closed:
            return
        try:
            payload = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        except (TypeError, ValueError):
            return
        with self._lock:
            clients = list(self._clients)
        dead = []
        for c in clients:
            try:
                c.sendall(payload)
            except OSError:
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

    # ---------- 内部 ----------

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
            with self._lock:
                self._clients.add(conn)
            # 新客户端立即补一份全量 snapshot
            snap = self._safe_snapshot()
            if snap is not None:
                try:
                    conn.sendall(
                        (json.dumps(snap, ensure_ascii=False) + "\n").encode("utf-8")
                    )
                except OSError:
                    with self._lock:
                        self._clients.discard(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass

    def _heartbeat_loop(self) -> None:
        while not self._closed:
            time.sleep(HEARTBEAT_SEC)
            self.broadcast({"type": "heartbeat", "ts": int(time.time() * 1000)})

    def _safe_snapshot(self):
        try:
            return self._snapshot_provider() if self._snapshot_provider else None
        except Exception:
            return None
