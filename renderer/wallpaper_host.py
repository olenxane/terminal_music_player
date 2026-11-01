"""歌词壁纸组件宿主：按需拉起/关闭 lyric_wallpaper 子进程。

壁纸用 ctypes+Win32 自建消息循环，与 Qt 事件循环不兼容，因此始终跑在独立进程里；
本进程只导入轻量的 control 模块，未启用时不加载 PIL/GDI+ 等任何壁纸代码。
"""
from __future__ import annotations

import subprocess

from lyric_wallpaper import control


class WallpaperHost:
    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._panel: subprocess.Popen | None = None

    def running(self) -> bool:
        return control.is_running()

    def start(self) -> bool:
        if control.is_running():
            return True
        try:
            self._proc = control.spawn()
        except Exception as e:
            print(f"[wallpaper] 启动失败: {e}", flush=True)
            self._proc = None
            return False
        return self._proc is not None

    def stop(self, wait: bool = False) -> None:
        """WM_CLOSE 优雅退出；wait=True 时阻塞等待自家进程，超时强杀。"""
        proc, self._proc = self._proc, None
        control.stop(proc if wait else None)

    def open_panel(self) -> None:
        if self._panel is not None and self._panel.poll() is None:
            return
        argv, cwd = control.panel_argv()
        try:
            self._panel = subprocess.Popen(
                argv, cwd=cwd, creationflags=subprocess.CREATE_NO_WINDOW)
        except Exception as e:
            print(f"[wallpaper] 设置面板启动失败: {e}", flush=True)

    def shutdown(self) -> None:
        """渲染器退出：只关自己拉起的实例，不动手动启动或播放器托盘拉起的。"""
        if self._proc is not None and self._proc.poll() is None:
            self.stop(wait=True)
        if self._panel is not None and self._panel.poll() is None:
            self._panel.terminate()
