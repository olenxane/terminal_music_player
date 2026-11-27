"""动态歌词壁纸渲染器 — 入口与主循环（对照 main.rs）。

单线程渲染：Win32 消息泵 + MsgWaitForMultipleObjectsEx（IPC 事件唤醒）
+ 按需渲染（动画中按 fps_cap，静止时挂起 ≈0 开销）。
一个 IPC 线程负责 TCP 重连 + NDJSON 读行。
"""
from __future__ import annotations

import ctypes
import math
import queue
import sys
import time

from . import control
from . import cover as _cover
from . import effects
from . import ipc
from . import settings
from . import window as _window
from .config import ThemeFile
from .desktop import Desktop
from .render import Renderer
from .scene import Scene
from .audio import AudioState
from .state import IpcMsg, PlayKind, PlayerState, parse_line
from . import win32 as w


_ctl_proc_ref = None


def _create_ctl_window() -> int:
    """message-only 控制窗：外部托盘投递 WM_CLOSE 即优雅退出。"""
    global _ctl_proc_ref

    @w.WNDPROC
    def ctl_proc(hwnd, msg, wp, lp):
        if msg == w.WM_CLOSE:
            w.user32.PostQuitMessage(0)
            return 0
        return w.user32.DefWindowProcW(hwnd, msg, wp, lp)

    _ctl_proc_ref = ctl_proc
    hinst = w.kernel32.GetModuleHandleW(None)
    wc = w.WNDCLASSW()
    wc.lpfnWndProc = ctl_proc
    wc.hInstance = hinst
    wc.lpszClassName = control.CTL_CLASS
    w.user32.RegisterClassW(ctypes.byref(wc))
    return w.user32.CreateWindowExW(
        0, control.CTL_CLASS, None, 0, 0, 0, 0, 0,
        w.HWND_MESSAGE, 0, hinst, None) or 0


def main() -> int:
    # 单实例：互斥量随进程消亡自动释放，替代易残留的 PID 文件
    mutex = w.kernel32_le.CreateMutexW(None, False, control.MUTEX_NAME)
    if ctypes.get_last_error() == w.ERROR_ALREADY_EXISTS:
        print("[init] 歌词壁纸已在运行，退出", flush=True)
        if mutex:
            w.kernel32_le.CloseHandle(mutex)
        return 0
    # DPI 感知：全屏定位/渲染都用物理像素
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
    w.user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    w.ole32.CoInitializeEx(None, 0)  # COINIT_APARTMENTTHREADED
    _window.set_main_tid(w.kernel32.GetCurrentThreadId())
    ctl = _create_ctl_window()
    # 默认 15.6ms 计时粒度下 16ms 等待会被拉长，帧率上限达不到
    w.winmm.timeBeginPeriod(1)
    try:
        code = _run()
    finally:
        w.winmm.timeEndPeriod(1)
        if ctl:
            w.user32.DestroyWindow(ctl)
        w.ole32.CoUninitialize()
        if mutex:
            w.kernel32_le.CloseHandle(mutex)
    return code


def _run() -> int:
    theme = ThemeFile(ThemeFile.default_path())
    effect = effects.create_effect(theme.effect_id)
    effect.configure(theme.effect_params())

    sw = w.user32.GetSystemMetrics(w.SM_CXSCREEN)
    sh = w.user32.GetSystemMetrics(w.SM_CYSCREEN)

    desktop = Desktop.setup()
    if desktop is None:
        print("[desktop] WorkerW 探测失败", file=sys.stderr)
        return 2
    try:
        win = _window.LayeredWindow.create(sw, sh)
    except OSError as e:
        print(f"[window] 创建失败: {e}", file=sys.stderr)
        return 3
    pos = w.RECT(0, 0, sw, sh)
    desktop.attach(win.hwnd, pos)
    # DWM 采纳窗口期（实测 Win11）：新挂上的 progman/WorkerW 子窗需
    # ~1–2s 的 ≥15fps 持续提交才被纳入桌面合成，采纳后停画也保持可见。
    # 因此 attach/remount 后强制 15fps 暖机重画 ~2s。
    _WARMUP_SECONDS = 2.0
    _WARMUP_FPS = 15.0
    warmup_until = time.monotonic() + _WARMUP_SECONDS
    tray = None
    if "--tray" in sys.argv:
        # 独立托盘为可选旧行为；默认由主程序托盘统一管理
        try:
            tray = _window.Tray.create()
        except OSError as e:
            print(f"[tray] 创建失败（不影响渲染）: {e}", file=sys.stderr)

    settings_panel = settings.Panel()

    renderer = Renderer()
    renderer.resize(sw, sh, theme.global_.surface_scale)
    renderer.spectrum_bar = theme.spectrum_bar

    audio = AudioState()
    scene = Scene()
    scene.audio = audio
    effect.resize(scene, float(sw), float(sh))

    msg_q: queue.Queue[str] = queue.Queue()
    wake = ipc.WakeEvent()
    ipc.spawn(msg_q, wake)

    player = PlayerState()
    visibility = 0.0
    # keeps_visible 动效（视频壁纸）不随音乐状态淡出
    vis_target = 1.0 if getattr(effect, "keeps_visible", False) else 0.0
    vis_fade_ms = max(1, theme.global_.visibility_fade_ms)

    last_frame = time.monotonic()
    last_line = -1
    last_kind = player.kind
    dirty = True
    parent_check = time.monotonic()

    print(f"[init] {sw}x{sh} scale={theme.global_.surface_scale} "
          f"effect={theme.effect_id} port={ipc.DEFAULT_PORT} "
          f"raised={desktop.raised}", flush=True)

    msg = w.MSG()
    harr = (w.wt.HANDLE * 1)(wake.raw())
    # 按截止时间排帧：渲染耗时计入帧间隔，IPC 唤醒也不能突破上限
    next_frame = time.monotonic()

    while True:
        # 1) 抽干 Win32 消息
        while w.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, w.PM_REMOVE):
            if msg.message == w.WM_QUIT:
                _shutdown(win, tray, desktop)
                return 0
            if msg.message == settings.WM_OPEN_SETTINGS:
                settings_panel.open(theme)
                continue
            if msg.message == settings.WM_SETTINGS_CLOSED:
                settings_panel.mark_closed(msg.lParam)
                continue
            w.user32.TranslateMessage(ctypes.byref(msg))
            w.user32.DispatchMessageW(ctypes.byref(msg))

        # 2) 抽干 IPC 消息
        while True:
            try:
                line = msg_q.get_nowait()
            except queue.Empty:
                break
            m = parse_line(line)
            if m is None:
                continue
            if m.type == "snapshot":
                changed = player.apply(m)
                print(f"[ipc] snapshot track={m.track.title} "
                      f"lyrics={len(m.lyrics)} "
                      f"cover={len(m.cover) if m.cover else 0} "
                      f"changed={changed}", flush=True)
                if changed:
                    cover = m.cover or _cover.default_bytes()
                    effect.on_track(scene, m.track, m.lyrics, cover)
                    vis_target = 1.0
                    dirty = True
            elif m.type == "pos":
                player.apply(m)
                dirty = True
            elif m.type == "line":
                player.apply(m)
            elif m.type == "spectrum":
                player.apply(m)
                audio.feed(m.bands)
            elif m.type == "heartbeat":
                player.apply(m)
            elif m.type == "stop":
                player.apply(m)
                effect.on_disconnect(scene)
                if not getattr(effect, "keeps_visible", False):
                    vis_target = 0.0
                dirty = True

        # 3) 心跳超时 → 淡出
        if player.heartbeat_expired():
            player.mark_dead()
            effect.on_disconnect(scene)
            if not getattr(effect, "keeps_visible", False):
                vis_target = 0.0
            dirty = True
        # 重连成功 → 淡入
        if player.connected and vis_target < 1.0 and player.track is not None:
            vis_target = 1.0

        # 4) 主题热重载
        if theme.poll_reload():
            params = theme.effect_params()
            if theme.effect_id != effect.id():
                new_eff = effects.create_effect(theme.effect_id)
                try:
                    new_eff.configure(params)
                except Exception:
                    pass
                scene.clear()
                new_eff.resize(scene, float(sw), float(sh))
                if player.track is not None:
                    cover = player.cover or _cover.default_bytes()
                    new_eff.on_track(scene, player.track, player.lyrics, cover)
                effect = new_eff
                # 切动效时按新动效的可见性语义重置（视频壁纸独立于音乐）
                if getattr(effect, "keeps_visible", False):
                    vis_target = 1.0
                elif player.track is None:
                    vis_target = 0.0
            else:
                effect.configure(params)
                effect.resize(scene, float(sw), float(sh))
            renderer.resize(sw, sh, theme.global_.surface_scale)
            renderer.spectrum_bar = theme.spectrum_bar
            dirty = True

        # 5) WorkerW 存活校验（每 2s；hook 标志位即时消费）
        if (time.monotonic() - parent_check > 2.0 or
                Desktop.take_remount_flag()):
            parent_check = time.monotonic()
            nsw = w.user32.GetSystemMetrics(w.SM_CXSCREEN)
            nsh = w.user32.GetSystemMetrics(w.SM_CYSCREEN)
            if (nsw, nsh) != (sw, sh) and nsw > 0 and nsh > 0:
                print(f"[desktop] 分辨率变化 {sw}x{sh} → {nsw}x{nsh}", flush=True)
                sw, sh = nsw, nsh
                pos = w.RECT(0, 0, sw, sh)
                desktop.attach(win.hwnd, pos)
                renderer.resize(sw, sh, theme.global_.surface_scale)
                effect.resize(scene, float(sw), float(sh))
                dirty = True
                warmup_until = time.monotonic() + _WARMUP_SECONDS
            if not desktop.parent_alive() or not win.valid():
                print("[desktop] 父窗口已销毁，重新挂载", flush=True)
                d2 = Desktop.setup()
                if d2 is not None:
                    desktop.close()
                    desktop = d2
                    try:
                        win.destroy()
                        win = _window.LayeredWindow.create(sw, sh)
                        desktop.attach(win.hwnd, pos)
                        dirty = True
                        warmup_until = time.monotonic() + _WARMUP_SECONDS
                    except OSError as e:
                        print(f"[window] 重建失败: {e}", file=sys.stderr)

        # 6) 推进外推 + 驱动效果
        now = time.monotonic()
        dt_ms = (now - last_frame) * 1000.0
        last_frame = now

        player.tick_line()
        pos_ms = player.pos_ms()
        effect.on_pos(scene, pos_ms)
        if player.line_index != last_line:
            last_line = player.line_index
            effect.on_line(scene, last_line, pos_ms)
            dirty = True
        if player.kind != last_kind:
            last_kind = player.kind
            effect.on_pause(scene, player.kind == PlayKind.Paused)
            if getattr(effect, "keeps_visible", False):
                vis_target = 1.0
            else:
                vis_target = 0.0 if player.kind == PlayKind.Stopped else 1.0
            dirty = True
        audio_on = audio.active()
        if audio_on:
            audio.tick(dt_ms)
        effect.tick(scene, dt_ms)
        scene.tick(dt_ms)
        # 有频谱可视化时音频活跃即逐帧重画；仅歌词动效不受影响
        if audio_on and (theme.spectrum_bar.enabled or
                         getattr(effect, "uses_audio", False)):
            dirty = True

        # visibility 缓动
        if abs(visibility - vis_target) > 0.001:
            direction = 1.0 if vis_target > visibility else -1.0
            visibility += direction * dt_ms / vis_fade_ms
            visibility = max(0.0, min(1.0, visibility))
            dirty = True

        # 7) 按需渲染（暖机期内无条件逐帧提交，让 DWM 采纳子窗）
        interval = 1.0 / theme.global_.fps_cap
        now = time.monotonic()
        in_warmup = now < warmup_until
        need_render = (dirty or scene.animating() or in_warmup or
                       abs(visibility - vis_target) > 0.001)
        frame_due = now >= next_frame
        if need_render and frame_due:
            if visibility > 0.001 or in_warmup:
                renderer.render_and_present(
                    win.hwnd, scene, visibility * theme.global_.opacity)
            elif dirty:
                renderer.render_and_present(win.hwnd, scene, 0.0)
            dirty = False
            next_frame += interval
            # 落后超过一帧时不补帧，从当前时刻重新排
            if next_frame < now:
                next_frame = now + interval

        # 8) 等下一帧 / 消息 / IPC 事件
        if need_render or scene.animating():
            timeout_ms = max(0, math.ceil(
                (next_frame - time.monotonic()) * 1000.0))
        else:
            timeout_ms = 500
        w.user32.MsgWaitForMultipleObjectsEx(
            1, harr, timeout_ms, w.QS_ALLINPUT, w.MWMO_INPUTAVAILABLE)


def _shutdown(win, tray, desktop):
    """托盘退出时的清理。"""
    try:
        if tray is not None:
            tray.close()
    except Exception:
        pass
    try:
        desktop.close()
    except Exception:
        pass
    try:
        win.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
