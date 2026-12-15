"""WS_EX_LAYERED 渲染窗 + 独立托盘窗（对照 window.rs）。

- WS_EX_LAYERED：整窗透明度（LWA_ALPHA）的前提
- WS_EX_TRANSPARENT：鼠标穿透（桌面图标可点）
- WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE：不进任务栏、不抢焦点
- 托盘挂在 message-only 窗口上：WorkerW 重建时渲染窗随之销毁，
  托盘图标不会残留/重复。
"""
from __future__ import annotations

import ctypes

from . import win32 as w

CLASS_NAME = "LyricWallpaperWnd"
TRAY_CLASS = "LyricWallpaperTray"
WM_TRAYICON = w.WM_APP + 1
IDM_QUIT = 1
IDM_SETTINGS = 2
TRAY_UID = 1

_main_tid = 0
_classes_registered = False
_wndproc_refs: list = []  # 防 GC：RegisterClassW 后 wndproc 必须存活


def set_main_tid(tid: int):
    global _main_tid
    _main_tid = tid


def main_thread_id() -> int:
    return _main_tid


def _register(hinst):
    global _classes_registered
    if _classes_registered:
        return
    _classes_registered = True

    @w.WNDPROC
    def wndproc(hwnd, msg, wp, lp):
        if msg == w.WM_ERASEBKGND:
            return 1
        return w.user32.DefWindowProcW(hwnd, msg, wp, lp)

    @w.WNDPROC
    def tray_wndproc(hwnd, msg, wp, lp):
        if msg == WM_TRAYICON:
            ev = lp & 0xFFFF
            if ev in (w.WM_RBUTTONUP, w.WM_CONTEXTMENU):
                _tray_menu(hwnd)
            return 0
        if msg == w.WM_COMMAND:
            cmd = wp & 0xFFFF
            if cmd == IDM_QUIT:
                w.user32.PostQuitMessage(0)
            elif cmd == IDM_SETTINGS:
                # 由主循环在消息泵里真正打开面板（托盘 wndproc 不持状态）
                from . import settings
                w.user32.PostThreadMessageW(_main_tid, settings.WM_OPEN_SETTINGS, 0, 0)
            return 0
        return w.user32.DefWindowProcW(hwnd, msg, wp, lp)

    _wndproc_refs.extend([wndproc, tray_wndproc])
    for cls_name, proc in ((CLASS_NAME, wndproc), (TRAY_CLASS, tray_wndproc)):
        wc = w.WNDCLASSW()
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        w.user32.RegisterClassW(ctypes.byref(wc))


def _tray_menu(hwnd):
    menu = w.user32.CreatePopupMenu()
    if not menu:
        return
    w.user32.AppendMenuW(menu, w.MF_STRING, IDM_SETTINGS, "设置")
    w.user32.AppendMenuW(menu, w.MF_STRING, IDM_QUIT, "退出")
    # 菜单弹出前必须前台，否则点别处不收起
    w.user32.SetForegroundWindow(hwnd)
    pt = w.POINT()
    w.user32.GetCursorPos(ctypes.byref(pt))
    w.user32.TrackPopupMenu(menu, w.TPM_LEFTALIGN | w.TPM_BOTTOMALIGN | w.TPM_LEFTBUTTON,
                            pt.x, pt.y, 0, hwnd, None)
    w.user32.DestroyMenu(menu)


class LayeredWindow:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd

    @classmethod
    def create(cls, width: int, height: int, x: int = 0, y: int = 0
               ) -> "LayeredWindow":
        hinst = w.kernel32.GetModuleHandleW(None)
        _register(hinst)
        ex = (w.WS_EX_LAYERED | w.WS_EX_TRANSPARENT |
              w.WS_EX_TOOLWINDOW | w.WS_EX_NOACTIVATE)
        hwnd = w.user32.CreateWindowExW(
            ex, CLASS_NAME, None, w.WS_POPUP,
            x, y, width, height, 0, 0, hinst, None)
        if not hwnd:
            raise OSError("CreateWindowExW 失败")
        return cls(hwnd)

    def valid(self) -> bool:
        return bool(w.user32.IsWindow(self.hwnd))

    def destroy(self):
        if self.hwnd:
            w.user32.DestroyWindow(self.hwnd)
            self.hwnd = 0


class Tray:
    """系统托盘（退出入口）。调用方保证只建一次。"""

    def __init__(self):
        self._hwnd = 0

    @classmethod
    def create(cls) -> "Tray":
        hinst = w.kernel32.GetModuleHandleW(None)
        set_main_tid(w.kernel32.GetCurrentThreadId())
        _register(hinst)
        hwnd = w.user32.CreateWindowExW(
            0, TRAY_CLASS, None, 0, 0, 0, 0, 0,
            w.HWND_MESSAGE, 0, hinst, None)
        if not hwnd:
            raise OSError("托盘窗口创建失败")
        t = cls()
        t._hwnd = hwnd
        nid = w.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(w.NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = TRAY_UID
        nid.uFlags = w.NIF_MESSAGE | w.NIF_ICON | w.NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = w.user32.LoadIconW(
            0, ctypes.cast(w.IDI_APPLICATION, w.wt.LPCWSTR))
        nid.szTip = "歌词壁纸 lyric-wallpaper"
        w.shell32.Shell_NotifyIconW(w.NIM_ADD, ctypes.byref(nid))
        return t

    def close(self):
        if not self._hwnd:
            return
        nid = w.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(w.NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = TRAY_UID
        w.shell32.Shell_NotifyIconW(w.NIM_DELETE, ctypes.byref(nid))
        w.user32.DestroyWindow(self._hwnd)
        self._hwnd = 0
