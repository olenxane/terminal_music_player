"""WorkerW 探测 + 双分支挂载（对照 desktop.rs / Lively WinDesktopCore）。

分支 A（经典 Win10 布局）：Progman 发 0x052C 让 shell 生成 WorkerW
  → EnumWindows 找含 SHELLDLL_DefView 的顶层窗 → 取其后一个 WorkerW
  → SetParent(our, workerW)
分支 B（Win11 raised desktop）：Progman 带 WS_EX_NOREDIRECTIONBITMAP
  → Progman 子窗里找 WorkerW → 我们加 WS_CHILD → SetParent(our, progman)
  → SetWindowPos 插到 SHELLDLL_DefView 之上 → EnsureWorkerWZOrder

存活监听：WinEventHook(EVENT_OBJECT_DESTROY) + 主循环周期 IsWindow 校验。
"""
from __future__ import annotations

import ctypes
import threading

from . import win32 as w


_remount_flag = threading.Event()


class Desktop:
    def __init__(self):
        self.progman: int = 0
        self.worker_w: int = 0
        self.shell_def_view: int = 0
        self.raised = False
        self.parent: int = 0
        self._hook = 0
        self._winevent_proc = None  # 防 GC

    @classmethod
    def setup(cls) -> "Desktop | None":
        progman = w.user32.FindWindowW("Progman", None)
        if not progman:
            return None
        ex = w.user32.GetWindowLongW(progman, w.GWL_EXSTYLE) & 0xFFFFFFFF
        raised = bool(ex & w.WS_EX_NOREDIRECTIONBITMAP)

        res = ctypes.c_size_t(0)
        w.user32.SendMessageTimeoutW(
            progman, w.MSG_SPAWN_WORKERW, 0xD, 0x1,
            w.SMTO_NORMAL, 1000, ctypes.byref(res))

        # 枚举顶层窗：谁的孩子里有 SHELLDLL_DefView，其后一个 WorkerW 兄弟是目标
        pair = [0, 0]  # [shell_def_view, workerW]

        @w.WNDENUMPROC
        def enum_proc(tophandle, lparam):
            sv = w.user32.FindWindowExW(tophandle, 0, "SHELLDLL_DefView", None)
            if sv:
                pair[0] = sv
                pair[1] = w.user32.FindWindowExW(0, tophandle, "WorkerW", None)
            return True
        w.user32.EnumWindows(enum_proc, 0)

        sv, ww = pair
        if raised:
            ww = w.user32.FindWindowExW(progman, 0, "WorkerW", None) or 0
        d = cls()
        d.progman = progman
        d.worker_w = ww
        d.shell_def_view = sv
        d.raised = raised
        d.parent = progman if raised else ww
        return d

    def attach(self, hwnd: int, pos: w.RECT):
        """把 hwnd 挂载进桌面层；pos = 屏幕坐标目标矩形。"""
        # 统一样式：必须 WS_CHILD、不能留 WS_POPUP（两个位并存时
        # GetParent/zorder 语义都会错）。SWP_FRAMECHANGED 让样式生效。
        style = w.user32.GetWindowLongW(hwnd, w.GWL_STYLE) & 0xFFFFFFFF
        fixed = (style | w.WS_CHILD) & ~w.WS_POPUP & 0xFFFFFFFF
        if fixed != style:
            w.user32.SetWindowLongW(hwnd, w.GWL_STYLE,
                                    ctypes.c_long(fixed).value)
        if self.raised:
            if not w.user32.SetParent(hwnd, self.progman):
                print("[desktop] SetParent(progman) 失败", flush=True)
                return
        else:
            if not w.user32.SetParent(hwnd, self.worker_w):
                print("[desktop] SetParent(workerW) 失败", flush=True)
                return

        # SetParent 之后，把屏幕坐标映射到父窗口客户区坐标。
        # 必须在 SetParent 之后做（此前 hwnd 是顶层窗，其客户区原点
        # 会随窗口位置变化，导致 MapWindowPoints 结果出错）。
        # 用 0 作为源 = 屏幕坐标系（HWND_DESKTOP）。
        pts = (w.POINT * 2)(w.POINT(pos.left, pos.top),
                            w.POINT(pos.right, pos.bottom))
        w.user32.MapWindowPoints(0, self.parent, pts, 2)

        if self.raised:
            flags = (w.SWP_NOMOVE | w.SWP_NOSIZE | w.SWP_NOACTIVATE
                     | w.SWP_FRAMECHANGED)
            w.user32.SetWindowPos(hwnd, self.shell_def_view, 0, 0, 0, 0, flags)
            self._ensure_workerw_zorder()
        w.user32.SetWindowPos(hwnd, 0, pts[0].x, pts[0].y,
                              pos.right - pos.left, pos.bottom - pos.top,
                              w.SWP_NOACTIVATE | w.SWP_NOZORDER
                              | w.SWP_FRAMECHANGED)
        w.user32.ShowWindow(hwnd, w.SW_SHOWNOACTIVATE)
        self._watch_parent()

    def _ensure_workerw_zorder(self):
        """raised 分支：保证 workerW 在 progman 子窗最底（Lively 同款）。"""
        if not self.worker_w:
            return
        GW_CHILD = 5
        GW_HWNDLAST = 1
        first = w.user32.GetWindow(self.progman, GW_CHILD)
        bottom = w.user32.GetWindow(first, GW_HWNDLAST) if first else 0
        if bottom and bottom != self.worker_w:
            w.user32.SetWindowPos(self.worker_w, w.HWND_BOTTOM, 0, 0, 0, 0,
                                  w.SWP_NOMOVE | w.SWP_NOSIZE | w.SWP_NOACTIVATE)

    def _watch_parent(self):
        """WinEventHook 监听父窗口销毁（WINEVENT_OUTOFCONTEXT → 我们的消息循环）。"""
        if self._hook:
            w.user32.UnhookWinEvent(self._hook)
            self._hook = None

        @w.WINEVENTPROC
        def winevent_proc(hook, event, hwnd, id_object, id_child, thread, time_):
            if event == w.EVENT_OBJECT_DESTROY and id_object == w.OBJID_WINDOW:
                _remount_flag.set()
        self._winevent_proc = winevent_proc  # 防 GC
        self._hook = w.user32.SetWinEventHook(
            w.EVENT_OBJECT_DESTROY, w.EVENT_OBJECT_DESTROY,
            0, winevent_proc, 0, 0, w.WINEVENT_OUTOFCONTEXT)

    def parent_alive(self) -> bool:
        return bool(w.user32.IsWindow(self.parent))

    @staticmethod
    def take_remount_flag() -> bool:
        if _remount_flag.is_set():
            _remount_flag.clear()
            return True
        return False

    def close(self):
        if self._hook:
            w.user32.UnhookWinEvent(self._hook)
            self._hook = None
