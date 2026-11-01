"""歌词壁纸组件的进程外控制：单实例探测、优雅关闭、启动命令。

供 renderer 托盘与播放器托盘共用；只用私有 WinDLL 句柄，
不改写调用方进程里 ctypes.windll 上的 argtypes。
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes as wt

MUTEX_NAME = "Local\\TerminalMusicPlayer.LyricWallpaper"
CTL_CLASS = "LyricWallpaperCtl"
RENDERER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_CREATE_NO_WINDOW = 0x08000000
_WM_CLOSE = 0x0010
_SYNCHRONIZE = 0x00100000
_HWND_MESSAGE = wt.HWND(-3)

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
_k32.OpenMutexW.restype = wt.HANDLE
_k32.CloseHandle.argtypes = [wt.HANDLE]
_u32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
_u32.FindWindowExW.restype = wt.HWND
_u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.PostMessageW.restype = wt.BOOL


def is_running() -> bool:
    """单实例互斥量存在即视为运行中；进程退出后系统自动释放，不会残留。"""
    h = _k32.OpenMutexW(_SYNCHRONIZE, False, MUTEX_NAME)
    if not h:
        return False
    _k32.CloseHandle(h)
    return True


def request_quit() -> bool:
    """向壁纸进程的控制窗口投递 WM_CLOSE；找不到窗口返回 False。"""
    hwnd = _u32.FindWindowExW(_HWND_MESSAGE, None, CTL_CLASS, None)
    if not hwnd:
        return False
    return bool(_u32.PostMessageW(hwnd, _WM_CLOSE, 0, 0))


def stop(proc=None, timeout: float = 3.0) -> None:
    """优雅关闭：先 WM_CLOSE，超时再强杀自家拉起的进程。"""
    request_quit()
    if proc is None:
        return
    try:
        proc.wait(timeout=timeout)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def spawn(python: str | None = None, log_name: str = "lw_renderer.log"):
    """无控制台拉起壁纸进程，输出追加到 %TEMP% 日志；已在运行返回 None。"""
    if is_running():
        return None
    argv, cwd = launch_argv(python)
    log = open(os.path.join(tempfile.gettempdir(), log_name), "ab", buffering=0)
    try:
        log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode())
        return subprocess.Popen(argv, cwd=cwd, stdout=log,
                                stderr=subprocess.STDOUT,
                                creationflags=_CREATE_NO_WINDOW)
    finally:
        log.close()


def launch_argv(python: str | None = None) -> tuple[list[str], str]:
    """返回 (argv, cwd)：独立进程按需加载组件，Qt 进程不导入任何壁纸代码。"""
    return ([python or sys.executable, "-X", "utf8", "-u", "-m", "lyric_wallpaper"],
            RENDERER_DIR)


def panel_argv(python: str | None = None) -> tuple[list[str], str]:
    return ([python or sys.executable, "-X", "utf8", "-u", "-m", "lyric_wallpaper",
             "--panel"], RENDERER_DIR)
