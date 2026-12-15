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
from .monitors import describe, enum_monitors, resolve_monitors, signature_of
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


class _MonitorView:
    """一台显示器上的壁纸实例：win + renderer + scene + effect。

    effect 持有内部状态（动画进度、视频解码器、缓存位图等），按屏独立；
    所有屏共享同一份 PlayerState/AudioState，状态变更由主循环广播。
    """

    def __init__(self, mon, theme, desktop):
        self.mon = mon
        r = mon.rect
        self.win = _window.LayeredWindow.create(
            r.right - r.left, r.bottom - r.top, r.left, r.top)
        pos = w.RECT(r.left, r.top, r.right, r.bottom)
        desktop.attach(self.win.hwnd, pos)

        self.renderer = Renderer()
        w_px = r.right - r.left
        h_px = r.bottom - r.top
        self.renderer.resize(w_px, h_px, theme.global_.surface_scale)
        self.renderer.spectrum_bar = theme.spectrum_bar

        self.scene = Scene()
        self.effect = effects.create_effect(theme.effect_id)
        self.effect.configure(theme.effect_params())
        self.effect.resize(self.scene, float(w_px), float(h_px))

    def close(self):
        try:
            self.win.destroy()
        except Exception:
            pass
        # ffmpeg 子进程退出、缓存位图等由 effect 的 __del__/释放逻辑兜底
        self.effect = None
        self.renderer = None
        self.scene = None

    def valid(self) -> bool:
        return self.win.valid()


def _run() -> int:
    theme = ThemeFile(ThemeFile.default_path())

    desktop = Desktop.setup()
    if desktop is None:
        print("[desktop] WorkerW 探测失败", file=sys.stderr)
        return 2

    # 初始目标显示器集合
    all_mons = enum_monitors()
    targets = resolve_monitors(theme.global_.monitors, all_mons)
    if not targets:
        print("[monitors] 未检测到任何显示器", file=sys.stderr)
        return 4

    # 每台目标显示器一个 view；mon.index 作为 key
    views: dict[int, _MonitorView] = {}
    for mon in targets:
        try:
            views[mon.index] = _MonitorView(mon, theme, desktop)
        except OSError as e:
            print(f"[monitors] 显示器{mon.index} 创建失败: {e}",
                  file=sys.stderr)
    if not views:
        print("[monitors] 没有可用的渲染窗", file=sys.stderr)
        return 5

    # 当前生效的显示器签名：用于检测插拔/分辨率/配置变化
    cur_sig = signature_of(targets)
    cur_monitors_cfg = repr(theme.global_.monitors)

    # DWM 采纳窗口期（实测 Win11）：新挂上的 progman/WorkerW 子窗需
    # ~1–2s 的 ≥15fps 持续提交才被纳入桌面合成，采纳后停画也保持可见。
    # 因此 attach/remount 后强制 15fps 暖机重画 ~2s。
    _WARMUP_SECONDS = 2.0
    warmup_until = time.monotonic() + _WARMUP_SECONDS

    tray = None
    if "--tray" in sys.argv:
        # 独立托盘为可选旧行为；默认由主程序托盘统一管理
        try:
            tray = _window.Tray.create()
        except OSError as e:
            print(f"[tray] 创建失败（不影响渲染）: {e}", file=sys.stderr)

    settings_panel = settings.Panel()

    audio = AudioState()
    for v in views.values():
        v.scene.audio = audio

    msg_q: queue.Queue[str] = queue.Queue()
    wake = ipc.WakeEvent()
    ipc.spawn(msg_q, wake)

    player = PlayerState()
    visibility = 0.0
    # keeps_visible 动效（视频壁纸）不随音乐状态淡出
    any_keeps_visible = any(
        getattr(v.effect, "keeps_visible", False) for v in views.values())
    vis_target = 1.0 if any_keeps_visible else 0.0
    vis_fade_ms = max(1, theme.global_.visibility_fade_ms)

    last_frame = time.monotonic()
    last_line = -1
    last_kind = player.kind
    dirty = True
    parent_check = time.monotonic()

    print(f"[init] monitors={describe(targets)} "
          f"scale={theme.global_.surface_scale} "
          f"effect={theme.effect_id} port={ipc.DEFAULT_PORT} "
          f"raised={desktop.raised}", flush=True)

    msg = w.MSG()
    harr = (w.wt.HANDLE * 1)(wake.raw())
    # 按截止时间排帧：渲染耗时计入帧间隔，IPC 唤醒也不能突破上限
    next_frame = time.monotonic()

    def _for_each_effect(fn):
        """对所有屏的 effect 广播一个动作（lambda effect, scene）。"""
        for v in views.values():
            if v.effect is not None:
                try:
                    fn(v.effect, v.scene)
                except Exception as e:
                    print(f"[effect#{v.mon.index}] {e}", file=sys.stderr)

    def _rebuild_views():
        """按当前 theme.global_.monitors 重建目标显示器集合。"""
        nonlocal cur_sig, cur_monitors_cfg, dirty, warmup_until
        nonlocal any_keeps_visible, vis_target
        new_all = enum_monitors()
        new_targets = resolve_monitors(theme.global_.monitors, new_all)
        for v in views.values():
            v.close()
        views.clear()
        for mon in new_targets:
            try:
                views[mon.index] = _MonitorView(mon, theme, desktop)
                views[mon.index].scene.audio = audio
            except OSError as e:
                print(f"[monitors] 显示器{mon.index} 创建失败: {e}",
                      file=sys.stderr)
        cur_sig = signature_of(new_targets)
        cur_monitors_cfg = repr(theme.global_.monitors)
        any_keeps_visible = any(
            getattr(v.effect, "keeps_visible", False)
            for v in views.values())
        if any_keeps_visible:
            vis_target = 1.0
        # 重建后需要把当前播放状态推给新 effect
        if player.track is not None:
            cover = player.cover or _cover.default_bytes()
            _for_each_effect(
                lambda eff, sc: eff.on_track(sc, player.track,
                                             player.lyrics, cover))
        print(f"[monitors] 目标集重建: {describe(new_targets)}", flush=True)
        dirty = True
        warmup_until = time.monotonic() + _WARMUP_SECONDS

    while True:
        # 1) 抽干 Win32 消息
        while w.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, w.PM_REMOVE):
            if msg.message == w.WM_QUIT:
                _shutdown(list(views.values()), tray, desktop)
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
                    _for_each_effect(
                        lambda eff, sc, c=cover, mm=m:
                        eff.on_track(sc, mm.track, mm.lyrics, c))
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
                _for_each_effect(lambda eff, sc: eff.on_disconnect(sc))
                if not any_keeps_visible:
                    vis_target = 0.0
                dirty = True

        # 3) 心跳超时 → 淡出
        if player.heartbeat_expired():
            player.mark_dead()
            _for_each_effect(lambda eff, sc: eff.on_disconnect(sc))
            if not any_keeps_visible:
                vis_target = 0.0
            dirty = True
        # 重连成功 → 淡入
        if player.connected and vis_target < 1.0 and player.track is not None:
            vis_target = 1.0

        # 4) 主题热重载
        if theme.poll_reload():
            params = theme.effect_params()
            cur_effect_id = next(
                (v.effect.id() for v in views.values() if v.effect), "")
            if theme.effect_id != cur_effect_id:
                # 换动效：清 scene、换新 effect、重放当前曲目
                for v in views.values():
                    if v.effect is None:
                        continue
                    new_eff = effects.create_effect(theme.effect_id)
                    try:
                        new_eff.configure(params)
                    except Exception:
                        pass
                    v.scene.clear()
                    mon = v.mon
                    w_px = mon.rect.right - mon.rect.left
                    h_px = mon.rect.bottom - mon.rect.top
                    new_eff.resize(v.scene, float(w_px), float(h_px))
                    if player.track is not None:
                        cover = player.cover or _cover.default_bytes()
                        new_eff.on_track(v.scene, player.track,
                                         player.lyrics, cover)
                    v.effect = new_eff
                any_keeps_visible = any(
                    getattr(v.effect, "keeps_visible", False)
                    for v in views.values())
                if any_keeps_visible:
                    vis_target = 1.0
                elif player.track is None:
                    vis_target = 0.0
            else:
                _for_each_effect(lambda eff, sc: eff.configure(params))
                for v in views.values():
                    if v.effect is None:
                        continue
                    mon = v.mon
                    w_px = mon.rect.right - mon.rect.left
                    h_px = mon.rect.bottom - mon.rect.top
                    v.effect.resize(v.scene, float(w_px), float(h_px))
            for v in views.values():
                if v.renderer is not None:
                    mon = v.mon
                    w_px = mon.rect.right - mon.rect.left
                    h_px = mon.rect.bottom - mon.rect.top
                    v.renderer.resize(w_px, h_px,
                                      theme.global_.surface_scale)
                    v.renderer.spectrum_bar = theme.spectrum_bar
            # monitors 配置变化 → 重建目标显示器集
            if repr(theme.global_.monitors) != cur_monitors_cfg:
                print(f"[monitors] 配置变化 {cur_monitors_cfg} → "
                      f"{repr(theme.global_.monitors)}", flush=True)
                _rebuild_views()
            dirty = True

        # 5) WorkerW 存活校验（每 2s；hook 标志位即时消费）
        if (time.monotonic() - parent_check > 2.0 or
                Desktop.take_remount_flag()):
            parent_check = time.monotonic()
            # 显示器集合/布局/分辨率变化 → 重建目标集
            new_all = enum_monitors()
            new_targets = resolve_monitors(theme.global_.monitors, new_all)
            new_sig = signature_of(new_targets)
            if new_sig != cur_sig:
                print(f"[monitors] 显示器集合/布局变化: "
                      f"{describe(new_targets)}", flush=True)
                _rebuild_views()
            elif not desktop.parent_alive() or any(
                    not v.valid() for v in views.values()):
                print("[desktop] 父窗口已销毁，重新挂载", flush=True)
                d2 = Desktop.setup()
                if d2 is not None:
                    desktop.close()
                    desktop = d2
                    for mon_idx, v in list(views.items()):
                        try:
                            v.win.destroy()
                            mon = v.mon
                            r = mon.rect
                            v.win = _window.LayeredWindow.create(
                                r.right - r.left, r.bottom - r.top,
                                r.left, r.top)
                            pos = w.RECT(r.left, r.top, r.right, r.bottom)
                            desktop.attach(v.win.hwnd, pos)
                        except OSError as e:
                            print(f"[window#{mon_idx}] 重建失败: {e}",
                                  file=sys.stderr)
                    dirty = True
                    warmup_until = time.monotonic() + _WARMUP_SECONDS

        # 6) 推进外推 + 驱动效果
        now = time.monotonic()
        dt_ms = (now - last_frame) * 1000.0
        last_frame = now

        player.tick_line()
        pos_ms = player.pos_ms()
        _for_each_effect(lambda eff, sc: eff.on_pos(sc, pos_ms))
        if player.line_index != last_line:
            last_line = player.line_index
            _for_each_effect(
                lambda eff, sc: eff.on_line(sc, last_line, pos_ms))
            dirty = True
        if player.kind != last_kind:
            last_kind = player.kind
            paused = player.kind == PlayKind.Paused
            _for_each_effect(lambda eff, sc: eff.on_pause(sc, paused))
            if any_keeps_visible:
                vis_target = 1.0
            else:
                vis_target = 0.0 if player.kind == PlayKind.Stopped else 1.0
            dirty = True
        audio_on = audio.active()
        if audio_on:
            audio.tick(dt_ms)
        for v in views.values():
            if v.effect is not None:
                v.effect.tick(v.scene, dt_ms)
            v.scene.tick(dt_ms)
        # 有频谱可视化时音频活跃即逐帧重画；仅歌词动效不受影响
        if audio_on and (theme.spectrum_bar.enabled or any(
                getattr(v.effect, "uses_audio", False)
                for v in views.values())):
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
        any_animating = any(v.scene.animating() for v in views.values())
        need_render = (dirty or any_animating or in_warmup or
                       abs(visibility - vis_target) > 0.001)
        frame_due = now >= next_frame
        if need_render and frame_due:
            alpha = visibility * theme.global_.opacity
            for v in views.values():
                if v.renderer is None:
                    continue
                if visibility > 0.001 or in_warmup:
                    v.renderer.render_and_present(v.win.hwnd, v.scene, alpha)
                elif dirty:
                    v.renderer.render_and_present(v.win.hwnd, v.scene, 0.0)
            dirty = False
            next_frame += interval
            # 落后超过一帧时不补帧，从当前时刻重新排
            if next_frame < now:
                next_frame = now + interval

        # 8) 等下一帧 / 消息 / IPC 事件
        if need_render or any_animating:
            timeout_ms = max(0, math.ceil(
                (next_frame - time.monotonic()) * 1000.0))
        else:
            timeout_ms = 500
        w.user32.MsgWaitForMultipleObjectsEx(
            1, harr, timeout_ms, w.QS_ALLINPUT, w.MWMO_INPUTAVAILABLE)


def _shutdown(views, tray, desktop):
    """托盘退出时的清理。views 为 _MonitorView 列表（可能为空）。"""
    try:
        if tray is not None:
            tray.close()
    except Exception:
        pass
    try:
        desktop.close()
    except Exception:
        pass
    for v in views or []:
        try:
            v.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
