"""本地视频解码器：ffmpeg.exe 子进程 → 原始 BGRA 帧（对照无；新功能）。

daemon 线程按视频帧率节拍从 stdout 读帧，最新帧放单槽 mailbox 供渲染层取用；
字节格式 bgra 与 D2D 预乘位图兼容（不透明源 alpha=255），Python 侧零转换。

生命周期：configure() 原子替换 _Cfg（对象身份即代号），线程发现变化即重启进程；
EOF 按 loop 循环；暂停只是停读——管道背压让 ffmpeg 自然阻塞，恢复后续读，
累计帧号即播放位置，无需 seek。找不到 ffmpeg / 文件 / 解码失败 → error 状态
（渲染层显示提示文字）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque

DEFAULT_FPS = 30.0
_OPEN_RETRY = 3        # 进程打不开的最大重试次数
_CREATE_NO_WINDOW = 0x08000000


def _module_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def find_ffmpeg(configured: str = "") -> str:
    """ffmpeg.exe 查找：配置路径 → 与脚本同目录 → PATH。"""
    cands = []
    if configured:
        cands.append(configured)
    cands.append(os.path.join(_module_dir(), "ffmpeg.exe"))
    which = shutil.which("ffmpeg")
    if which:
        cands.append(which)
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ""


def _find_ffprobe(ffmpeg: str) -> str:
    if ffmpeg:
        cand = os.path.join(os.path.dirname(ffmpeg), "ffprobe.exe")
        if os.path.isfile(cand):
            return cand
    cand = os.path.join(_module_dir(), "ffprobe.exe")
    if os.path.isfile(cand):
        return cand
    return shutil.which("ffprobe") or ""


def probe_fps(ffprobe: str, path: str) -> float:
    """r_frame_rate → fps；失败返回 0（调用方回退默认）。"""
    if not ffprobe:
        return 0.0
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", path],
            capture_output=True, timeout=5.0,
            creationflags=_CREATE_NO_WINDOW)
        for line in (out.stdout or b"").decode("ascii", "ignore").splitlines():
            frac = line.strip()
            if not frac:
                continue
            if "/" in frac:
                a, _, b = frac.partition("/")
                fa, fb = float(a or 0), float(b or 0)
                fps = fa / fb if fb > 0 else 0.0
            else:
                fps = float(frac)
            if fps > 0:
                return max(1.0, min(240.0, fps))
    except Exception:
        pass
    return 0.0


class _Cfg:
    """一次解码配置；对象身份作为代号，线程据此感知变化。"""
    __slots__ = ("path", "ffmpeg", "loop", "fps", "width", "height", "gen")

    def __init__(self, path, ffmpeg, loop, fps, width, height, gen):
        self.path = path
        self.ffmpeg = ffmpeg
        self.loop = loop
        self.fps = fps
        self.width = width
        self.height = height
        self.gen = gen


class FFmpegDecoder:
    """单实例管理一个视频文件的解码线程；configure 可换文件/参数。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._wake = threading.Event()     # 配置变化 / 恢复 / 停止时唤醒
        self._stop = False
        self._paused = False
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._cfg: _Cfg | None = None
        self._gen = 0
        self._seq = 0
        self._frame: bytes | None = None
        self._fw = 0
        self._fh = 0
        self._errbuf: deque = deque(maxlen=16)
        self.error = ""                    # 非空 = 供渲染层显示的提示
        self.producing = False             # 线程正在产帧

    # ---------- 渲染层接口 ----------

    def frame(self) -> tuple[int, bytes | None, int, int]:
        """(帧序号, bgra 数据, 宽, 高)；尚无帧时 seq=0、data=None。"""
        with self._lock:
            return self._seq, self._frame, self._fw, self._fh

    # ---------- 配置 ----------

    def configure(self, path: str, ffmpeg_hint: str, loop: bool,
                  fps_override: float, width: int, height: int):
        """参数原样传入；与当前配置完全一致时不做任何事。"""
        ffmpeg = find_ffmpeg(ffmpeg_hint) if path else ""
        width = max(2, int(width))
        height = max(2, int(height))
        with self._lock:
            cur = self._cfg
            if (cur is not None and cur.path == path and cur.ffmpeg == ffmpeg
                    and cur.loop == loop and cur.fps == fps_override
                    and cur.width == width and cur.height == height):
                return
            self._gen += 1
            self._cfg = _Cfg(path, ffmpeg, bool(loop), float(fps_override),
                             width, height, self._gen)
            proc = self._proc
        self._wake.set()
        # 线程可能阻塞在旧进程 stdout 读上，杀掉旧进程让它及时醒来
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        self._ensure_thread()

    def set_paused(self, paused: bool):
        with self._lock:
            if self._paused == paused:
                return
            self._paused = paused
        self._wake.set()

    def stop(self):
        with self._lock:
            self._stop = True
            proc = self._proc
            self._proc = None
        self._wake.set()
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        t = self._thread
        if (t is not None and t is not threading.current_thread()
                and t.is_alive()):
            t.join(timeout=2.0)

    def __del__(self):
        try:
            self.stop()
        except Exception:
            pass

    # ---------- 内部 ----------

    def _ensure_thread(self):
        with self._lock:
            if self._stop:
                return
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="video-decode")
            self._thread.start()

    def _set_proc(self, proc: subprocess.Popen | None):
        with self._lock:
            self._proc = proc

    def _publish(self, data: bytes, w: int, h: int):
        with self._lock:
            self._seq += 1
            self._frame = data
            self._fw = w
            self._fh = h
            self.producing = True

    def _wait_wake(self, timeout: float) -> None:
        """空转等待；返回后由调用方重新检查状态。"""
        self._wake.clear()
        # clear 与 wait 之间的 set 不会丢：wait 立即返回
        self._wake.wait(timeout)
        self._wake.clear()

    @staticmethod
    def _read_exact(stream, n: int) -> bytes | None:
        buf = bytearray(n)
        got = 0
        while got < n:
            try:
                chunk = stream.read(n - got)
            except (OSError, ValueError):
                return None
            if not chunk:
                return None
            buf[got:got + len(chunk)] = chunk
            got += len(chunk)
        return bytes(buf)

    def _idle(self, msg: str, cfg: _Cfg, gen_open: int) -> int:
        """驻留状态（无路径/找不到 ffmpeg/文件缺失/重试耗尽/播完不循环）。

        返回新的 gen_open：驻留期间配置变化即返回 -1 触发重开。"""
        self.error = msg
        self.producing = False
        if cfg is not None:
            return -1 if cfg.gen != gen_open else gen_open
        return gen_open

    def _run(self):
        gen_open = -1            # 已打开（或判定失败）的配置代号
        retries = 0
        while not self._stop:
            cfg = self._cfg
            if cfg is None or not cfg.path:
                gen_open = self._idle("未配置视频文件", cfg, gen_open)
                self._wait_wake(0.5)
                continue
            if not cfg.ffmpeg:
                gen_open = self._idle(
                    "未找到 ffmpeg.exe（放在 lyric_wallpaper 目录或 PATH）",
                    cfg, gen_open)
                self._wait_wake(0.5)
                continue
            if gen_open != cfg.gen:
                self._close_proc()
                if not os.path.isfile(cfg.path):
                    gen_open = self._idle(f"视频文件不存在: {cfg.path}",
                                          cfg, cfg.gen)
                    self._wait_wake(0.5)
                    continue
                proc, err = self._open(cfg)
                if proc is None:
                    retries += 1
                    if retries >= _OPEN_RETRY:
                        gen_open = self._idle(err or "ffmpeg 启动失败",
                                              cfg, cfg.gen)
                        self._wait_wake(0.5)
                    else:
                        time.sleep(1.0)
                    continue
                retries = 0
                gen_open = cfg.gen
                self._set_proc(proc)
                self.error = ""
                seq_before = self._seq
                status, err = self._produce_loop(cfg, proc)
                self._close_proc()
                if self._stop or status == "stop":
                    break
                if status == "cfg":       # 配置已换：立即重开
                    gen_open = -1
                    continue
                if status == "error":
                    # 产出过帧 → 属偶发中断，重试清零；从没产出 → 计数直到放弃
                    if self._seq > seq_before:
                        retries = 0
                    retries += 1
                    self.error = err or "解码失败"
                    if retries >= _OPEN_RETRY:
                        self.producing = False
                        self._wait_wake(0.5)
                    else:
                        time.sleep(1.0)
                        gen_open = -1     # 同配置重开
                    continue
                # eof：循环则重开；不循环则驻留在末帧
                if cfg.loop:
                    gen_open = -1
                    time.sleep(0.05)   # 零帧/极短视频防快速重开循环
                    continue
                gen_open = self._idle("播放结束", cfg, cfg.gen)
                self._wait_wake(0.5)
                continue
            # settled 状态兜底驻留，防止空转
            self._wait_wake(0.5)

    def _open(self, cfg: _Cfg) -> tuple[subprocess.Popen | None, str]:
        w, h = cfg.width, cfg.height
        cmd = [cfg.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
               "-i", cfg.path,
               "-f", "rawvideo", "-pix_fmt", "bgra",
               "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                      f"crop={w}:{h}",
               "-an", "-sn", "-dn", "-"]
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
        except OSError as e:
            return None, f"ffmpeg 启动失败: {e}"
        self._errbuf = deque(maxlen=16)

        def drain():
            try:
                for line in iter(proc.stderr.readline, b""):
                    self._errbuf.append(line)
            except Exception:
                pass
        threading.Thread(target=drain, daemon=True).start()
        return proc, ""

    def _produce_loop(self, cfg: _Cfg, proc: subprocess.Popen) -> tuple[str, str]:
        """逐帧读取直到 stop / 配置变化 / EOF / 读帧失败。

        返回 (status, err)：status ∈ "eof"|"error"|"cfg"|"stop"。"""
        n = cfg.width * cfg.height * 4
        fps = cfg.fps if cfg.fps > 0 else 0.0
        if fps <= 0:
            fps = probe_fps(_find_ffprobe(cfg.ffmpeg), cfg.path) or DEFAULT_FPS
        interval = 1.0 / fps
        out = proc.stdout
        while True:
            if self._stop:
                return "stop", ""
            if self._cfg is not cfg:
                return "cfg", ""
            # 暂停：停读即可，ffmpeg 被管道背压阻塞；恢复后接着读
            if self._paused:
                self.producing = False
                self._wait_wake(0.1)
                continue
            t0 = time.monotonic()
            data = self._read_exact(out, n)
            if data is None:
                self.producing = False
                if proc.poll() is not None and proc.returncode != 0:
                    tail = b"".join(self._errbuf).decode("utf-8", "ignore")
                    return "error", (f"解码失败: {tail.strip()[-300:] or proc.returncode}")
                return "eof", ""
            self._publish(data, cfg.width, cfg.height)
            # 按视频帧率节拍（解码慢于帧率时全速跑）
            delay = t0 + interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)

    def _close_proc(self):
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
        try:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        except Exception:
            pass
        self.producing = False
