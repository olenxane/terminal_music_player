"""主程序系统托盘（仅 Windows）：播放控制 + 管理渲染器子进程 + 常用参数调节。

独立守护线程持有 message-only 窗口 + 托盘图标；菜单每次右键按当前
状态重建。播放控制命令经 on_command 回调交回主程序，由主循环队列
执行（播放状态只在主线程修改）。所有子进程（壁纸渲染器 / 窗口渲染
器 / 各面板）由托盘拉起、由托盘关闭；播放器正常退出时统一清理
（stop_children），异常退出时由 KILL_ON_JOB_CLOSE 的 Job 对象兜底结束。

调节「壁纸参数」直接改 renderer/lyric_wallpaper/lyrics_theme.json，
渲染器靠 mtime 热重载（≤1s 生效）。
"""
from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

from . import win32 as w

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RENDERER_DIR = os.path.join(PROJECT_ROOT, "renderer")
LW_DIR = os.path.join(RENDERER_DIR, "lyric_wallpaper")
LW_THEME = os.path.join(LW_DIR, "lyrics_theme.json")


def _load_lw_control():
    """按文件加载壁纸控制模块；不把 renderer/ 加进 sys.path，避免同名模块遮蔽。"""
    spec = importlib.util.spec_from_file_location(
        "_lw_control", os.path.join(LW_DIR, "control.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lw_control = _load_lw_control()

WM_TRAYICON = w.WM_APP + 1
TRAY_UID = 1

# 菜单命令 ID
ID_WALLPAPER_TOGGLE = 1
ID_WALLPAPER_PANEL = 2
ID_WINRENDERER_TOGGLE = 3
ID_GUI_CONFIG = 4
ID_EFFECT_BASE = 10        # +i → EFFECTS[i]，最多 10 个
ID_OPACITY_BASE = 20       # +0..3 → 25/50/75/100
ID_FONT_PLUS = 30
ID_FONT_MINUS = 31
ID_PAUSED_DIM = 32
ID_EXIT = 40
ID_PLAY_PAUSE = 50
ID_PREV = 51
ID_NEXT = 52
ID_VOL_UP = 53
ID_VOL_DOWN = 54

# 播放控制菜单项 → 发给主程序的命令串（on_command 回调 → 主循环队列执行）
PLAYBACK_COMMANDS = {
    ID_PLAY_PAUSE: "play_pause",
    ID_PREV: "prev",
    ID_NEXT: "next",
    ID_VOL_UP: "vol_up",
    ID_VOL_DOWN: "vol_down",
}

# 与 renderer/lyric_wallpaper 动效注册表对齐：新增动效须同步此列表
EFFECTS = ["cover_fade", "list_scroll", "stack_flip", "beat_pulse",
           "vinyl_spectrum", "aurora_wave", "starfield", "kinetic_type",
           "video_wallpaper"]
OPACITIES = [0.25, 0.5, 0.75, 1.0]

CREATE_NO_WINDOW = 0x08000000
_CREATEFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW)


def _make_hicon(size: int = 32) -> int:
    """程序化托盘图标（对照 renderer/tray.py make_icon）：圆角深色底 + 音符。

    PIL 画 → PNG 字节 → CreateIconFromResourceEx（Vista+ 支持 PNG 图标），
    无需二进制资源文件。失败返回 0，调用方回落系统默认图标。
    """
    try:
        import io
        from PIL import Image, ImageDraw, ImageFont
        im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((1, 1, size - 2, size - 2), radius=size // 5,
                            fill=(16, 20, 26, 255),
                            outline=(61, 220, 151, 255), width=2)
        drew_note = False
        for name in ("seguisym.ttf", "seguiemj.ttf"):
            try:
                f = ImageFont.truetype(name, int(size * 0.62))
                d.text((size / 2, size / 2), "♪", font=f,
                       fill=(61, 220, 151, 255), anchor="mm")
                drew_note = True
                break
            except OSError:
                continue
        if not drew_note:
            # 手绘极简音符：符头圆 + 符干
            r = size * 0.18
            d.ellipse((size * 0.28 - r, size * 0.66 - r,
                       size * 0.28 + r, size * 0.66 + r),
                      fill=(61, 220, 151, 255))
            d.line((size * 0.44, size * 0.20, size * 0.44, size * 0.64),
                   fill=(61, 220, 151, 255), width=max(2, size // 16))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        png = buf.getvalue()
        hicon = w.user32.CreateIconFromResourceEx(
            png, len(png), True, 0x00030000, size, size, 0)
        return int(hicon) if hicon else 0
    except Exception:
        return 0


class TrayController:
    """app.py 持有；start() 起守护线程，stop()/stop_children() 在退出时调用。"""

    def __init__(self, tray_cfg: dict | None = None, on_quit=None,
                 on_command=None, state_fn=None):
        tray_cfg = tray_cfg or {}
        self._enabled = bool(tray_cfg.get("enabled", True))
        # 只通知主循环退出，清理由 app 的退出流程统一完成
        self._on_quit = on_quit
        # 播放控制：on_command(cmd) 把命令交回主程序（主循环队列执行）；
        # state_fn() 返回 (状态名, 音量) 供菜单动态标签，托盘线程只读。
        # 注意存回调的名字不能叫 _on_command——会遮蔽同名分发方法
        self._cmd_cb = on_command
        self._state_fn = state_fn
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._tid = 0
        self._icon_added = False
        self._hwnd = 0
        self._proc_refs: list = []      # wndproc 闭包防 GC
        self._children: list[subprocess.Popen] = []
        self._children_lock = threading.Lock()
        self._wallpaper: subprocess.Popen | None = None
        self._winrenderer: subprocess.Popen | None = None
        self._panel: subprocess.Popen | None = None
        self._hicon = 0
        self._job = 0

    # ---------- 生命周期 ----------

    def start(self) -> bool:
        if not self._enabled or sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="mp-tray")
        self._thread.start()
        return True

    def stop(self) -> None:
        """移除图标并结束托盘线程（不杀子进程，另有 stop_children）。"""
        if not self._thread:
            return
        self._stop_evt.set()
        if self._tid:
            w.user32.PostThreadMessageW(self._tid, w.WM_QUIT, 0, 0)
        self._thread.join(timeout=2.0)
        self._thread = None

    def stop_children(self) -> None:
        """播放器退出：关掉由托盘拉起的所有子进程。"""
        with self._children_lock:
            kids = list(self._children)
            self._children.clear()
            wallpaper = self._wallpaper
            self._wallpaper = None
            self._winrenderer = None
            self._panel = None
        # 壁纸先走优雅退出，让其摘掉 WorkerW 子窗
        if self._alive(wallpaper):
            lw_control.stop(wallpaper)
        for p in kids:
            try:
                if p.poll() is None:
                    p.terminate()
            except Exception:
                pass
        for p in kids:
            try:
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    # ---------- 子进程 ----------

    def _spawn(self, argv, cwd, log_name: str) -> subprocess.Popen | None:
        try:
            log = open(os.path.join(tempfile.gettempdir(), log_name),
                       "ab", buffering=0)
            log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode())
            p = subprocess.Popen(
                argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                creationflags=_CREATEFLAGS)
        except Exception as e:
            print(f"[tray] 启动失败 {argv}: {e}", flush=True)
            return None
        self._bind_to_job(p)
        with self._children_lock:
            self._children.append(p)
        return p

    def _ensure_job(self) -> int:
        """懒创建 KILL_ON_JOB_CLOSE 的 Job；句柄不关闭，随播放器进程退出由系统回收。"""
        if self._job:
            return self._job
        job = w.kernel32.CreateJobObjectW(None, None)
        if not job:
            return 0
        info = w.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = w.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not w.kernel32.SetInformationJobObject(
                job, w.JobObjectExtendedLimitInformation,
                ctypes.byref(info), ctypes.sizeof(info)):
            w.kernel32.CloseHandle(job)
            return 0
        self._job = job
        return job

    def _bind_to_job(self, p: subprocess.Popen) -> None:
        """子进程挂进 Job：播放器被强杀或终端被关时，系统会一并结束它们。"""
        job = self._ensure_job()
        if not job:
            print("[tray] 创建 Job 失败，子进程不会随播放器异常退出而结束",
                  flush=True)
            return
        h = w.kernel32.OpenProcess(
            w.PROCESS_SET_QUOTA | w.PROCESS_TERMINATE, False, p.pid)
        if not h:
            return
        try:
            if not w.kernel32.AssignProcessToJobObject(job, h):
                print(f"[tray] 子进程 {p.pid} 加入 Job 失败 "
                      f"err={ctypes.GetLastError()}", flush=True)
        finally:
            w.kernel32.CloseHandle(h)

    @staticmethod
    def _alive(p: subprocess.Popen | None) -> bool:
        return p is not None and p.poll() is None

    # ---------- 壁纸组件（单实例互斥量 + 控制窗口，含手动/其他托盘拉起的实例） ----------

    def _wallpaper_running(self) -> bool:
        return self._alive(self._wallpaper) or lw_control.is_running()

    def _toggle_wallpaper(self):
        if self._wallpaper_running():
            proc = self._wallpaper
            self._wallpaper = None
            # 等待退出放后台，不阻塞托盘消息线程
            def stop_then_sync():
                lw_control.stop(proc)
                self._sync_tip()
            threading.Thread(target=stop_then_sync, daemon=True,
                             name="lw-stop").start()
            return
        argv, cwd = lw_control.launch_argv()
        self._wallpaper = self._spawn(argv, cwd, "lw_renderer.log")
        self._sync_tip()

    def _sync_tip(self):
        """tooltip 跟随壁纸渲染器状态（对照 renderer 托盘的 _on_state）。"""
        if not self._icon_added or not self._hwnd:
            return
        running = self._wallpaper_running()
        nid = w.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(w.NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = TRAY_UID
        nid.uFlags = w.NIF_TIP
        nid.szTip = ("终端音乐播放器 — 壁纸渲染器运行中（左键切换，右键菜单）"
                     if running else
                     "终端音乐播放器（左键开壁纸渲染器，右键菜单）")
        w.shell32.Shell_NotifyIconW(w.NIM_MODIFY, ctypes.byref(nid))

    def _toggle_winrenderer(self):
        if self._alive(self._winrenderer):
            try:
                self._winrenderer.terminate()
            except Exception:
                pass
            self._winrenderer = None
            return
        self._winrenderer = self._spawn(
            [sys.executable, "-u", "main.py", "--attach"],
            RENDERER_DIR, "renderer_attached.log")

    def _open_wallpaper_panel(self):
        if self._alive(self._panel):
            return  # 已开着不重复弹
        argv, cwd = lw_control.panel_argv()
        self._panel = self._spawn(argv, cwd, "lw_panel.log")

    def _open_gui_config(self):
        self._spawn([sys.executable, "configure_gui.py"],
                    PROJECT_ROOT, "configure_gui.log")

    # ---------- 播放控制（命令发回主程序，主循环线程执行） ----------

    def _playback_state(self):
        """读播放器状态/音量供菜单标签；未接入或读取失败时给安全默认。"""
        if self._state_fn is None:
            return ("STOPPED", 1.0)
        try:
            return self._state_fn()
        except Exception:
            return ("STOPPED", 1.0)

    def _emit_command(self, cmd: str):
        if self._cmd_cb is None:
            return
        try:
            self._cmd_cb(cmd)
        except Exception:
            pass

    # ---------- 壁纸参数（直接改 lyrics_theme.json） ----------

    @staticmethod
    def _read_theme() -> dict:
        try:
            with open(LW_THEME, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _write_theme(theme: dict) -> None:
        # 原子替换，避免渲染器热重载读到半截文件
        tmp = LW_THEME + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(theme, f, ensure_ascii=False, indent=2)
            os.replace(tmp, LW_THEME)
        except OSError:
            pass

    def _set_effect(self, eff: str):
        theme = self._read_theme()
        if theme:
            theme["effect"] = eff
            self._write_theme(theme)

    def _set_opacity(self, v: float):
        theme = self._read_theme()
        if theme:
            theme.setdefault("global", {})["opacity"] = v
            self._write_theme(theme)

    def _bump_font(self, delta: float):
        theme = self._read_theme()
        if not theme:
            return
        eff = theme.get("effect", "cover_fade")
        block = theme.setdefault(eff, {}).setdefault("lyric", {})
        size = float(block.get("font_size", 32)) + delta
        block["font_size"] = round(min(120.0, max(8.0, size)), 1)
        self._write_theme(theme)

    def _toggle_paused_dim(self):
        theme = self._read_theme()
        if not theme:
            return
        g = theme.setdefault("global", {})
        cur = float(g.get("paused_opacity", 0.6))
        g["paused_opacity"] = 1.0 if cur < 0.99 else 0.6
        self._write_theme(theme)

    # ---------- 托盘线程 ----------

    def _run(self):
        self._tid = w.kernel32.GetCurrentThreadId()
        hinst = w.kernel32.GetModuleHandleW(None)

        @w.WNDPROC
        def wndproc(hwnd, msg, wp, lp):
            if msg == WM_TRAYICON:
                ev = lp & 0xFFFF
                if ev in (w.WM_RBUTTONUP, w.WM_CONTEXTMENU):
                    self._popup_menu(hwnd)
                elif ev == w.WM_LBUTTONUP:
                    # 对照 renderer 托盘：左键单击 = 快捷开关壁纸渲染器
                    self._on_command(ID_WALLPAPER_TOGGLE)
                return 0
            if msg == w.WM_COMMAND:
                self._on_command(wp & 0xFFFF)
                return 0
            return w.user32.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc_refs.append(wndproc)
        wc = w.WNDCLASSW()
        wc.lpfnWndProc = wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "MPTitleTrayWnd"
        w.user32.RegisterClassW(ctypes.byref(wc))

        self._hwnd = w.user32.CreateWindowExW(
            0, "MPTitleTrayWnd", None, 0, 0, 0, 0, 0,
            w.HWND_MESSAGE, 0, hinst, None)
        if not self._hwnd:
            return

        nid = w.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(w.NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = TRAY_UID
        nid.uFlags = w.NIF_MESSAGE | w.NIF_ICON | w.NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        self._hicon = _make_hicon(32)
        nid.hIcon = (self._hicon if self._hicon else
                     w.user32.LoadIconW(0, ctypes.cast(w.IDI_APPLICATION,
                                                       w.wt.LPCWSTR)))
        nid.szTip = "终端音乐播放器"
        if w.shell32.Shell_NotifyIconW(w.NIM_ADD, ctypes.byref(nid)):
            self._icon_added = True
            self._sync_tip()

        msg = w.MSG()
        while w.user32.GetMessageW(ctypes.byref(msg), None, 0, 0):
            w.user32.TranslateMessage(ctypes.byref(msg))
            w.user32.DispatchMessageW(ctypes.byref(msg))
        # WM_QUIT：摘图标退出
        if self._icon_added:
            rm = w.NOTIFYICONDATAW()
            rm.cbSize = ctypes.sizeof(w.NOTIFYICONDATAW)
            rm.hWnd = self._hwnd
            rm.uID = TRAY_UID
            w.shell32.Shell_NotifyIconW(w.NIM_DELETE, ctypes.byref(rm))

    def _build_menu(self) -> int:
        """按当前状态重建菜单（每次右键重建，无状态残留）。返回 HMENU。"""
        menu = w.user32.CreatePopupMenu()
        if not menu:
            return 0
        MF = w.MF_STRING
        wallpaper_on = self._wallpaper_running()
        winrenderer_on = self._alive(self._winrenderer)

        # 播放控制（最常用，放最上面；标签按当前播放状态/音量重建）
        state_name, volume = self._playback_state()
        w.user32.AppendMenuW(menu, MF, ID_PLAY_PAUSE,
                             "⏸ 暂停" if state_name == "PLAYING" else "▶ 播放")
        w.user32.AppendMenuW(menu, MF, ID_PREV, "⏮ 上一首")
        w.user32.AppendMenuW(menu, MF, ID_NEXT, "⏭ 下一首")
        vol_menu = w.user32.CreatePopupMenu()
        w.user32.AppendMenuW(vol_menu, MF, ID_VOL_UP, "增大 +5%")
        w.user32.AppendMenuW(vol_menu, MF, ID_VOL_DOWN, "减小 -5%")
        w.user32.AppendMenuW(menu, w.MF_POPUP, vol_menu,
                             f"音量（当前 {int(volume * 100)}%）")
        w.user32.AppendMenuW(menu, w.MF_SEPARATOR, 0, None)

        w.user32.AppendMenuW(
            menu, MF | (w.MF_CHECKED if wallpaper_on else 0),
            ID_WALLPAPER_TOGGLE, "歌词壁纸渲染器")
        w.user32.AppendMenuW(menu, w.MF_SEPARATOR, 0, None)

        # 壁纸参数（子菜单）
        theme = self._read_theme()
        cur_effect = str(theme.get("effect", "cover_fade"))
        cur_op = float((theme.get("global") or {}).get("opacity", 1.0))
        paused_dim_on = float((theme.get("global") or {}).get(
            "paused_opacity", 0.6)) < 0.99
        eff_menu = w.user32.CreatePopupMenu()
        for i, e in enumerate(EFFECTS):
            w.user32.AppendMenuW(
                eff_menu, MF | (w.MF_CHECKED if e == cur_effect else 0),
                ID_EFFECT_BASE + i, e)
        op_menu = w.user32.CreatePopupMenu()
        for i, v in enumerate(OPACITIES):
            w.user32.AppendMenuW(
                op_menu, MF | (w.MF_CHECKED if abs(v - cur_op) < 0.02 else 0),
                ID_OPACITY_BASE + i, f"{int(v * 100)}%")
        font_menu = w.user32.CreatePopupMenu()
        w.user32.AppendMenuW(font_menu, MF, ID_FONT_PLUS, "增大 +2")
        w.user32.AppendMenuW(font_menu, MF, ID_FONT_MINUS, "减小 -2")
        w.user32.AppendMenuW(menu, w.MF_POPUP, eff_menu, "动效方案")
        w.user32.AppendMenuW(menu, w.MF_POPUP, op_menu, "整体不透明度")
        w.user32.AppendMenuW(menu, w.MF_POPUP, font_menu, "歌词字号")
        w.user32.AppendMenuW(
            menu, MF | (w.MF_CHECKED if paused_dim_on else 0),
            ID_PAUSED_DIM, "暂停时歌词变暗")
        w.user32.AppendMenuW(menu, w.MF_STRING, ID_WALLPAPER_PANEL,
                             "打开壁纸设置面板…")
        w.user32.AppendMenuW(menu, w.MF_SEPARATOR, 0, None)

        w.user32.AppendMenuW(
            menu, MF | (w.MF_CHECKED if winrenderer_on else 0),
            ID_WINRENDERER_TOGGLE, "桌面窗口渲染器")
        w.user32.AppendMenuW(menu, w.MF_STRING, ID_GUI_CONFIG, "GUI 配置面板…")
        if self._on_quit is not None:
            w.user32.AppendMenuW(menu, w.MF_SEPARATOR, 0, None)
            w.user32.AppendMenuW(menu, w.MF_STRING, ID_EXIT, "退出")
        return menu

    def _popup_menu(self, hwnd):
        menu = self._build_menu()
        if not menu:
            return
        # 菜单弹出前必须前台，否则点别处不收起
        w.user32.SetForegroundWindow(hwnd)
        pt = w.POINT()
        w.user32.GetCursorPos(ctypes.byref(pt))
        w.user32.TrackPopupMenu(
            menu, w.TPM_LEFTALIGN | w.TPM_BOTTOMALIGN | w.TPM_LEFTBUTTON,
            pt.x, pt.y, 0, hwnd, None)
        w.user32.DestroyMenu(menu)

    def _on_command(self, cmd: int):
        if cmd == ID_WALLPAPER_TOGGLE:
            self._toggle_wallpaper()
        elif cmd == ID_WALLPAPER_PANEL:
            self._open_wallpaper_panel()
        elif cmd == ID_WINRENDERER_TOGGLE:
            self._toggle_winrenderer()
        elif cmd == ID_GUI_CONFIG:
            self._open_gui_config()
        elif ID_EFFECT_BASE <= cmd < ID_EFFECT_BASE + len(EFFECTS):
            self._set_effect(EFFECTS[cmd - ID_EFFECT_BASE])
        elif ID_OPACITY_BASE <= cmd < ID_OPACITY_BASE + len(OPACITIES):
            self._set_opacity(OPACITIES[cmd - ID_OPACITY_BASE])
        elif cmd == ID_FONT_PLUS:
            self._bump_font(+2.0)
        elif cmd == ID_FONT_MINUS:
            self._bump_font(-2.0)
        elif cmd == ID_PAUSED_DIM:
            self._toggle_paused_dim()
        elif cmd in PLAYBACK_COMMANDS:
            self._emit_command(PLAYBACK_COMMANDS[cmd])
        elif cmd == ID_EXIT and self._on_quit is not None:
            self._on_quit()
