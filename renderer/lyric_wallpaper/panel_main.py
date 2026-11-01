"""独立运行的壁纸设置面板（无渲染器主循环）。

托盘「打开壁纸设置面板」拉起：python -m lyric_wallpaper --panel
直接读写 lyrics_theme.json，渲染器靠热重载拿到改动。
"""
import ctypes

from . import settings
from . import window as _lwwindow
from . import win32 as w
from .config import ThemeFile


def main() -> int:
    # 设置面板 WM_DESTROY 会向主线程回投 WM_SETTINGS_CLOSED，必须先登记
    _lwwindow.set_main_tid(w.kernel32.GetCurrentThreadId())
    w.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

    # 单实例：已开着就拉到前台，不再开第二个
    existing = w.user32.FindWindowW(settings.CLASS, None)
    if existing:
        w.user32.SetForegroundWindow(existing)
        w.user32.BringWindowToTop(existing)
        return 0

    theme = ThemeFile(ThemeFile.default_path())
    panel = settings.Panel()
    panel.open(theme)
    if not panel.hwnd:
        return 1

    msg = w.MSG()
    while w.user32.GetMessageW(ctypes.byref(msg), None, 0, 0):
        if msg.message == settings.WM_SETTINGS_CLOSED:
            break  # 面板已销毁 → 退出进程
        w.user32.TranslateMessage(ctypes.byref(msg))
        w.user32.DispatchMessageW(ctypes.byref(msg))
    return 0
