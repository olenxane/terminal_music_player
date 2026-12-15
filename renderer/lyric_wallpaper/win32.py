"""Win32/GDI+ ctypes 绑定与常量集中定义。

只声明本项目用到的 API；ctypes.windll 惰性加载，模块导入零开销。
argtypes 统一在此声明，避免 float/指针参数被 ctypes 默认转换坑。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
# 需要读 GetLastError 的调用走这个句柄
kernel32_le = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.windll.shell32
gdiplus = ctypes.windll.gdiplus
ole32 = ctypes.windll.ole32
winmm = ctypes.windll.winmm
# 设置面板「浏览…」文件对话框
comdlg32 = ctypes.windll.comdlg32
comdlg32.GetOpenFileNameW.argtypes = [ctypes.c_void_p]
comdlg32.GetOpenFileNameW.restype = wt.BOOL

# ---------- 常用常量 ----------
WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_VSCROLL = 0x00200000
WS_TABSTOP = 0x00010000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_CLIENTEDGE = 0x00000200
WS_EX_NOREDIRECTIONBITMAP = 0x00200000

GWL_STYLE = -16
GWL_EXSTYLE = -20
GWLP_USERDATA = -21

HWND_MESSAGE = wt.HWND(-3)
HWND_BOTTOM = wt.HWND(1)

SM_CXSCREEN = 0
SM_CYSCREEN = 1

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5

WM_QUIT = 0x0012
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_ERASEBKGND = 0x0014
WM_CREATE = 0x0001
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
WM_GETTEXT = 0x000D
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000

PM_REMOVE = 0x0001
QS_ALLINPUT = 0x04FF
MWMO_INPUTAVAILABLE = 0x0004

SMTO_NORMAL = 0x0000
MSG_SPAWN_WORKERW = 0x052C

EVENT_OBJECT_DESTROY = 0x8001
OBJID_WINDOW = 0
WINEVENT_OUTOFCONTEXT = 0x0000

LWA_ALPHA = 0x00000002
SRCCOPY = 0x00CC0020
HALFTONE = 4
BI_RGB = 0
DIB_RGB_COLORS = 0

MF_STRING = 0x0000
MF_POPUP = 0x0010
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0008
TPM_LEFTBUTTON = 0x0000

NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04

IDI_APPLICATION = 32512

BS_AUTOCHECKBOX = 0x0003
BS_PUSHBUTTON = 0x0000
BM_SETCHECK = 0x00F1
BM_GETCHECK = 0x00F0
ES_AUTOHSCROLL = 0x0080
ES_LEFT = 0x0000
CBS_DROPDOWNLIST = 0x0003
CB_ADDSTRING = 0x0143
CB_SETCURSEL = 0x014E
CB_GETCURSEL = 0x0147
MB_OK = 0x0000
MB_ICONWARNING = 0x0030
COLOR_WINDOW = 5
DEFAULT_CHARSET = 1
CLEARTYPE_QUALITY = 5
OUT_DEFAULT_PRECIS = 0
CLIP_DEFAULT_PRECIS = 0
FW_NORMAL = 400
FW_BOLD = 700

# GetOpenFileNameW
OFN_READONLY = 0x0001
OFN_HIDEREADONLY = 0x0004
OFN_FILEMUSTEXIST = 0x1000
OFN_PATHMUSTEXIST = 0x0800

# GDI+
GP_OK = 0
PixelFormat32bppPARGB = 0xE200B
UnitPixel = 2
FontStyleRegular = 0
FontStyleBold = 1
StringAlignmentNear = 0
StringAlignmentCenter = 1
StringAlignmentFar = 2
TextRenderingHintAntiAliasGridFit = 5
ImageLockModeRead = 1
ImageLockModeUserInputBuf = 4


# ---------- 结构体 ----------
class POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                ("right", wt.LONG), ("bottom", wt.LONG)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("message", wt.UINT),
                ("wParam", wt.WPARAM), ("lParam", wt.LPARAM),
                ("time", wt.DWORD), ("pt", POINT)]


class RECTF(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float),
                ("w", ctypes.c_float), ("h", ctypes.c_float)]


class GpRect(ctypes.Structure):
    _fields_ = [("X", ctypes.c_int), ("Y", ctypes.c_int),
                ("W", ctypes.c_int), ("H", ctypes.c_int)]


class BitmapData(ctypes.Structure):
    _fields_ = [("Width", wt.UINT), ("Height", wt.UINT),
                ("Stride", ctypes.c_int), ("PixelFormat", ctypes.c_int),
                ("Scan0", ctypes.c_void_p), ("Reserved", ctypes.c_void_p)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG),
                ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class RGBQUAD(ctypes.Structure):
    _fields_ = [("rgbBlue", wt.BYTE), ("rgbGreen", wt.BYTE),
                ("rgbRed", wt.BYTE), ("rgbReserved", wt.BYTE)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", RGBQUAD * 1)]


class OPENFILENAMEW(ctypes.Structure):
    """comdlg32 文件对话框参数；lpstrFilter/lpstrFile 用 c_void_p 以支持内嵌 NUL。"""
    _fields_ = [("lStructSize", wt.DWORD), ("hwndOwner", wt.HWND),
                ("hInstance", wt.HINSTANCE),
                ("lpstrFilter", ctypes.c_void_p),
                ("lpstrCustomFilter", ctypes.c_void_p),
                ("nMaxCustFilter", wt.DWORD), ("nFilterIndex", wt.DWORD),
                ("lpstrFile", ctypes.c_void_p), ("nMaxFile", wt.DWORD),
                ("lpstrFileTitle", ctypes.c_void_p),
                ("nMaxFileTitle", wt.DWORD),
                ("lpstrInitialDir", ctypes.c_void_p),
                ("lpstrTitle", ctypes.c_void_p),
                ("Flags", wt.DWORD), ("nFileOffset", wt.WORD),
                ("nFileExtension", wt.WORD), ("lpstrDefExt", wt.LPCWSTR),
                ("lCustData", wt.LPARAM), ("lpfnHook", ctypes.c_void_p),
                ("lpTemplateName", ctypes.c_void_p),
                ("pvReserved", ctypes.c_void_p), ("dwReserved", wt.DWORD),
                ("FlagsEx", wt.DWORD)]


WNDPROC = ctypes.WINFUNCTYPE(wt.LPARAM, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND,
                                  wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HANDLE, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wt.DWORD),
                ("szDevice", wt.WCHAR * 32)]


MONITORINFOF_PRIMARY = 1


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
                ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT),
                ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                ("szInfo", wt.WCHAR * 256), ("uVersion", wt.UINT),
                ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", wt.UINT),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", wt.BOOL),
                ("SuppressExternalCodecs", wt.BOOL)]


class GdiplusStartupOutput(ctypes.Structure):
    _fields_ = [("NotificationHook", ctypes.c_void_p),
                ("NotificationUnhook", ctypes.c_void_p)]


class CREATESTRUCTW(ctypes.Structure):
    _fields_ = [("lpCreateParams", ctypes.c_void_p),
                ("hInstance", wt.HINSTANCE), ("hMenu", wt.HMENU),
                ("hwndParent", wt.HWND), ("cy", ctypes.c_int),
                ("cx", ctypes.c_int), ("y", ctypes.c_int),
                ("x", ctypes.c_int), ("style", wt.LONG),
                ("lpszName", wt.LPCWSTR), ("lpszClass", wt.LPCWSTR),
                ("dwExStyle", wt.DWORD)]


# ---------- argtypes 声明 ----------
def _p():
    return ctypes.POINTER(ctypes.c_void_p)


user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowExW.restype = wt.HWND
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.EnumChildWindows.argtypes = [wt.HWND, WNDENUMPROC, wt.LPARAM]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wt.LONG
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, wt.LONG]
user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetParent.argtypes = [wt.HWND, wt.HWND]
user32.SetParent.restype = wt.HWND
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.MapWindowPoints.argtypes = [wt.HWND, wt.HWND, ctypes.c_void_p, wt.UINT]
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
                                       wt.UINT, wt.UINT,
                                       ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SendMessageW.restype = wt.LPARAM
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.PeekMessageW.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.MsgWaitForMultipleObjectsEx.argtypes = [wt.DWORD, ctypes.c_void_p,
                                               wt.DWORD, wt.DWORD, wt.DWORD]
user32.MsgWaitForMultipleObjectsEx.restype = wt.DWORD
user32.MsgWaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.c_void_p,
                                             wt.BOOL, wt.DWORD, wt.DWORD]
user32.MsgWaitForMultipleObjects.restype = wt.DWORD
user32.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, WINEVENTPROC,
                                   wt.DWORD, wt.DWORD, wt.DWORD]
user32.SetWinEventHook.restype = wt.HANDLE
user32.UnhookWinEvent.argtypes = [wt.HANDLE]
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, wt.BYTE, wt.DWORD]
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wt.HWND, wt.HMENU,
                                   wt.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wt.HWND
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = wt.LPARAM
user32.DestroyWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(RECT), wt.DWORD, wt.BOOL, wt.DWORD]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
user32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
user32.LoadIconW.restype = wt.HICON
user32.GetDpiForSystem.argtypes = []
user32.GetDpiForSystem.restype = wt.UINT
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wt.BOOL
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p,
                                        MONITORENUMPROC, wt.LPARAM]
user32.EnumDisplayMonitors.restype = wt.BOOL
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wt.BOOL

kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.CreateEventW.restype = wt.HANDLE
kernel32.SetEvent.argtypes = [wt.HANDLE]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32_le.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32_le.CreateMutexW.restype = wt.HANDLE
kernel32_le.CloseHandle.argtypes = [wt.HANDLE]
ERROR_ALREADY_EXISTS = 183

winmm.timeBeginPeriod.argtypes = [wt.UINT]
winmm.timeBeginPeriod.restype = wt.UINT
winmm.timeEndPeriod.argtypes = [wt.UINT]
winmm.timeEndPeriod.restype = wt.UINT

gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                   _p(), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int,
                         wt.DWORD]
gdi32.StretchBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.CreateFontW.argtypes = ([ctypes.c_int] * 13) + [wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HFONT

shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
ole32.CoUninitialize.argtypes = []

# GDI+ argtypes
gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(wt.ULONG),
                                   ctypes.POINTER(GdiplusStartupInput),
                                   ctypes.POINTER(GdiplusStartupOutput)]
gdiplus.GdiplusShutdown.argtypes = [wt.ULONG]
gdiplus.GdipCreateFontFamilyFromName.argtypes = [wt.LPCWSTR, ctypes.c_void_p, _p()]
gdiplus.GdipDeleteFontFamily.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateFont.argtypes = [ctypes.c_void_p, ctypes.c_float,
                                   ctypes.c_int, ctypes.c_int, _p()]
gdiplus.GdipDeleteFont.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateSolidFill.argtypes = [wt.DWORD, _p()]
gdiplus.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateStringFormat.argtypes = [ctypes.c_int, wt.LANGID, _p()]
gdiplus.GdipDeleteStringFormat.argtypes = [ctypes.c_void_p]
gdiplus.GdipSetStringFormatAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipSetStringFormatLineAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipSetStringFormatFlags.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int,
                                            ctypes.c_void_p, _p()]
gdiplus.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, _p()]
gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, wt.DWORD]
gdiplus.GdipSetTextRenderingHint.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipDrawString.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.c_int,
                                   ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_void_p, ctypes.c_void_p]
gdiplus.GdipMeasureString.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.c_int,
                                      ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p]
gdiplus.GdipBitmapLockBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       wt.UINT, ctypes.c_int,
                                       ctypes.POINTER(BitmapData)]
gdiplus.GdipBitmapUnlockBits.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(BitmapData)]


def argb(a: int, r: int, g: int, b: int) -> int:
    """打包 ARGB（GDI+ 颜色格式）。"""
    return ((a & 0xFF) << 24) | ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (b & 0xFF)


def rgba_to_argb(c) -> int:
    """[r,g,b,a] 0..1 浮点 → ARGB int。"""
    return argb(int(c[3] * 255 + 0.5), int(c[0] * 255 + 0.5),
                int(c[1] * 255 + 0.5), int(c[2] * 255 + 0.5))
