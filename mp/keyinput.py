"""非阻塞键盘输入（Windows 用 ReadConsoleInputW，类 Unix 用 termios/tty）

Windows 不用 msvcrt.getch：控制台输入代码页为 65001 时它按 UTF-8 逐字节吐出，
一个汉字 3 字节，按 GBK 双字节拼会乱码错位；输入法上屏的按下/抬起事件对
还会让 kbhit 与 getch 判断不一致，getch 阻塞主循环。直接读控制台输入事件
拿 UTF-16 字符，与代码页无关，且只在有事件时才读，绝不阻塞。
"""
from __future__ import annotations
import collections
import sys
import select

try:
    import termios
    import tty
    _UNIX = True
except ImportError:
    _UNIX = False

_WINDOWS = sys.platform == "win32"

if _WINDOWS:
    import ctypes
    from ctypes import wintypes as wt

    class _KEY_EVENT_RECORD(ctypes.Structure):
        _fields_ = [("bKeyDown", wt.BOOL), ("wRepeatCount", wt.WORD),
                    ("wVirtualKeyCode", wt.WORD), ("wVirtualScanCode", wt.WORD),
                    ("UnicodeChar", wt.WCHAR), ("dwControlKeyState", wt.DWORD)]

    class _EVENT_UNION(ctypes.Union):
        _fields_ = [("KeyEvent", _KEY_EVENT_RECORD), ("_pad", ctypes.c_byte * 16)]

    class _INPUT_RECORD(ctypes.Structure):
        _fields_ = [("EventType", wt.WORD), ("Event", _EVENT_UNION)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.GetStdHandle.argtypes = [wt.DWORD]
    _k32.GetStdHandle.restype = wt.HANDLE
    _k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                                 wt.DWORD, wt.DWORD, wt.HANDLE]
    _k32.CreateFileW.restype = wt.HANDLE
    _k32.CloseHandle.argtypes = [wt.HANDLE]
    _k32.GetConsoleMode.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    _k32.GetNumberOfConsoleInputEvents.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    _k32.ReadConsoleInputW.argtypes = [wt.HANDLE, ctypes.POINTER(_INPUT_RECORD),
                                       wt.DWORD, ctypes.POINTER(wt.DWORD)]

    _KEY_EVENT = 0x0001
    _VK_MENU = 0x12
    _INVALID_HANDLE = wt.HANDLE(-1).value

# 虚拟键码 → 统一键名
_WIN_VK_MAP = {
    0x26: "UP", 0x28: "DOWN", 0x25: "LEFT", 0x27: "RIGHT",
    0x2E: "DELETE", 0x24: "HOME", 0x23: "END",
    0x21: "PAGEUP", 0x22: "PAGEDOWN",
    0x70: "F1", 0x71: "F2", 0x72: "F3", 0x73: "F4",
    0x74: "F5", 0x75: "F6", 0x76: "F7", 0x77: "F8",
    0x78: "F9", 0x79: "F10",
}


def _win_console_input_handle():
    """stdin 是控制台就用它，否则打开 CONIN$；都不行返回 None。"""
    mode = wt.DWORD()
    h = _k32.GetStdHandle(-10)
    if h and h != _INVALID_HANDLE and _k32.GetConsoleMode(h, ctypes.byref(mode)):
        return h, False
    GENERIC_RW = 0x80000000 | 0x40000000
    SHARE_RW = 0x1 | 0x2
    OPEN_EXISTING = 3
    h = _k32.CreateFileW("CONIN$", GENERIC_RW, SHARE_RW, None, OPEN_EXISTING, 0, None)
    if h and h != _INVALID_HANDLE and _k32.GetConsoleMode(h, ctypes.byref(mode)):
        return h, True
    if h and h != _INVALID_HANDLE:
        _k32.CloseHandle(h)
    return None, False


class KeyReader:
    def __init__(self):
        self._fd = None
        self._old_settings = None
        self._hin = None
        self._own_hin = False
        self._pending: collections.deque[str] = collections.deque()
        self._high_surrogate = ""
        if _WINDOWS:
            self._hin, self._own_hin = _win_console_input_handle()

    def __enter__(self):
        if _UNIX and not _WINDOWS and sys.stdin.isatty():
            self._fd = sys.stdin.fileno()
            self._old_settings = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
        return self

    def __exit__(self, *exc):
        if _UNIX and self._old_settings is not None:
            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_settings)
        if self._own_hin and self._hin:
            _k32.CloseHandle(self._hin)
            self._hin = None
            self._own_hin = False

    def read_key(self, timeout: float = 0.0):
        """非阻塞读取一个按键，若无输入返回 None。
        支持方向键（返回 'UP'/'DOWN'/'LEFT'/'RIGHT'）。"""
        if _WINDOWS:
            return self._read_key_windows()
        if not _UNIX or not sys.stdin.isatty():
            return None
        r, _, _ = select.select([sys.stdin], [], [], timeout)
        if not r:
            return None
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            r2, _, _ = select.select([sys.stdin], [], [], 0.01)
            if r2:
                ch2 = sys.stdin.read(1)
                if ch2 == "[":
                    r3, _, _ = select.select([sys.stdin], [], [], 0.01)
                    if r3:
                        ch3 = sys.stdin.read(1)
                        return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(ch3)
            return "ESC"
        return ch

    def _read_key_windows(self):
        if not self._pending:
            self._fill_windows()
        return self._pending.popleft() if self._pending else None

    def _fill_windows(self) -> None:
        """把当前已到达的控制台事件一次性读完并翻译进待取队列。"""
        if not self._hin:
            return
        n = wt.DWORD()
        if not _k32.GetNumberOfConsoleInputEvents(self._hin, ctypes.byref(n)) or not n.value:
            return
        count = min(n.value, 128)
        buf = (_INPUT_RECORD * count)()
        got = wt.DWORD()
        if not _k32.ReadConsoleInputW(self._hin, buf, count, ctypes.byref(got)):
            return
        for i in range(got.value):
            rec = buf[i]
            if rec.EventType != _KEY_EVENT:
                continue
            self._translate_key(rec.Event.KeyEvent)

    def _translate_key(self, ev) -> None:
        ch = ev.UnicodeChar
        # 只认按下事件；Alt+小键盘输入的字符在 Alt 抬起时才给出
        if not ev.bKeyDown:
            if ev.wVirtualKeyCode == _VK_MENU and ch and ch != "\0":
                self._emit_char(ch, 1)
            return
        repeat = max(1, ev.wRepeatCount)
        if ch and ch != "\0":
            self._emit_char(ch, repeat)
            return
        name = _WIN_VK_MAP.get(ev.wVirtualKeyCode)
        if name:
            self._pending.extend([name] * repeat)

    def _emit_char(self, ch: str, repeat: int) -> None:
        code = ord(ch)
        # emoji 等增补平面字符拆成两条代理对事件到达，拼回一个字符
        if 0xD800 <= code <= 0xDBFF:
            self._high_surrogate = ch
            return
        if 0xDC00 <= code <= 0xDFFF:
            if not self._high_surrogate:
                return
            ch = (self._high_surrogate + ch).encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            self._high_surrogate = ""
        else:
            self._high_surrogate = ""
        if ch == "\x1b":
            key = "ESC"
        elif ch == "\x03":
            key = "q"
        else:
            key = ch
        self._pending.extend([key] * repeat)
