"""Windows 系统托盘驻留（纯 stdlib ctypes，不引入第三方依赖）。

桌面启动器勾选「后台运行」并选择「最小化到托盘」时，用 Shell_NotifyIconW
在系统托盘创建图标：左键双击恢复面板，右键菜单支持「打开面板 / 立即补跑 /
退出」。任何平台或 API 不可用时 ``start()`` 返回 False，调用方回退到任务栏最小化。
"""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0201
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

MF_STRING = 0x00000000
MF_UNCHECKED = 0x00000000
TPM_LEFTALIGN = 0x0000
TPM_RETURNCMD = 0x0100

MENU_OPEN = 1
MENU_CATCHUP = 2
MENU_QUIT = 3

TIP_MAX = 128
INFO_MAX = 256
TITLE_MAX = 64


@dataclass(frozen=True)
class TrayCallbacks:
    """托盘交互回调（由调用方负责切回 Tk 主线程）。"""

    on_open: Callable[[], None]
    on_catchup: Callable[[], None]
    on_quit: Callable[[], None]


def tray_supported() -> bool:
    """当前平台是否具备托盘实现所需条件。"""
    return sys.platform == "win32"


def _build_types() -> dict[str, object]:
    """构造 Windows API 所需的 ctypes 类型（仅在 win32 调用）。"""
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * TIP_MAX),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * INFO_MAX),
            ("uTimeout", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * TITLE_MAX),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(
        LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HICON),
            ("hBrush", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.DefWindowProcW.restype = LRESULT
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_size_t,
        wintypes.LPCWSTR,
    ]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.LPVOID,
    ]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    return {
        "wintypes": wintypes,
        "GUID": GUID,
        "NOTIFYICONDATAW": NOTIFYICONDATAW,
        "WNDPROC": WNDPROC,
        "WNDCLASSW": WNDCLASSW,
        "kernel32": kernel32,
        "user32": user32,
        "shell32": shell32,
    }


class TrayIcon:
    """管理单个托盘图标及隐藏消息窗口；所有 Win32 调用限制在专用线程。"""

    def __init__(
        self,
        callbacks: TrayCallbacks,
        *,
        tooltip: str = "阿拉德小管家",
        class_name: str = "DnfHelperTrayWindow",
    ) -> None:
        self._callbacks = callbacks
        self._tooltip = tooltip[: TIP_MAX - 1]
        self._class_name = class_name
        self._thread: threading.Thread | None = None
        self._hwnd: int = 0
        self._ready = threading.Event()
        self._started = False
        self._lock = threading.Lock()

    @property
    def started(self) -> bool:
        return self._started

    def start(self) -> bool:
        """启动托盘；不可用或失败时返回 False，不影响主流程。"""
        if not tray_supported():
            return False
        with self._lock:
            if self._started:
                return True
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._run_loop, name="dnf-helper-tray", daemon=True
            )
            self._thread.start()
            self._ready.wait(timeout=3.0)
            return self._started

    def stop(self) -> None:
        """移除托盘图标并结束消息循环。"""
        with self._lock:
            if not self._started:
                return
            self._started = False
            hwnd = self._hwnd
        if hwnd:
            try:
                types = _build_types()
                types["user32"].PostMessageW(hwnd, WM_DESTROY, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None

    def update_tooltip(self, text: str) -> None:
        if not self._started:
            return
        try:
            types = _build_types()
            data = self._make_data(types)
            data.uFlags = NIF_TIP
            data.szTip = text[: TIP_MAX - 1]
            types["shell32"].Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data))
        except Exception:  # noqa: BLE001
            pass

    def notify(self, message: str, *, title: str = "阿拉德小管家") -> None:
        if not self._started:
            return
        try:
            types = _build_types()
            data = self._make_data(types)
            data.uFlags = NIF_INFO
            data.szInfo = message[: INFO_MAX - 1]
            data.szInfoTitle = title[: TITLE_MAX - 1]
            data.uTimeout = 5000
            types["shell32"].Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data))
        except Exception:  # noqa: BLE001
            pass

    def _make_data(self, types: dict[str, object]) -> object:
        data = types["NOTIFYICONDATAW"]()  # type: ignore[operator]
        data.cbSize = ctypes.sizeof(data)
        data.hWnd = self._hwnd
        data.uID = 1
        data.uCallbackMessage = WM_TRAY
        data.szTip = self._tooltip
        return data

    def _run_loop(self) -> None:
        try:
            types = _build_types()
            wintypes = types["wintypes"]
            user32 = types["user32"]
            shell32 = types["shell32"]
            wndproc_type = types["WNDPROC"]
            wndclass_type = types["WNDCLASSW"]

            h_instance = types["kernel32"].GetModuleHandleW(None)

            def wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
                try:
                    if msg == WM_TRAY:
                        event = int(lparam) & 0xFFFF
                        if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                            self._callbacks.on_open()
                        elif event == WM_RBUTTONUP:
                            self._show_menu(hwnd)
                    elif msg == WM_DESTROY:
                        user32.PostQuitMessage(0)
                        return 0
                except Exception:  # noqa: BLE001  回调不应使消息循环崩溃
                    pass
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            proc = wndproc_type(wndproc)
            cls = wndclass_type()
            cls.lpfnWndProc = proc
            cls.hInstance = h_instance
            cls.lpszClassName = self._class_name
            user32.RegisterClassW(ctypes.byref(cls))
            hwnd = user32.CreateWindowExW(
                0, self._class_name, self._tooltip, 0, 0, 0, 0, 0, 0, 0, h_instance, 0
            )
            if not hwnd:
                return
            self._hwnd = int(hwnd)
            icon = user32.LoadIconW(None, 32512)  # IDI_APPLICATION
            data = self._make_data(types)
            data.hIcon = icon
            data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)):
                user32.DestroyWindow(hwnd)
                return
            self._started = True
            self._ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
            user32.DestroyWindow(hwnd)
            user32.UnregisterClassW(self._class_name, h_instance)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._started = False
            self._hwnd = 0
            self._ready.set()

    def _show_menu(self, hwnd: int) -> None:
        types = _build_types()
        user32 = types["user32"]
        wintypes = types["wintypes"]
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            user32.AppendMenuW(menu, MF_STRING | MF_UNCHECKED, MENU_OPEN, "打开面板")
            user32.AppendMenuW(
                menu, MF_STRING | MF_UNCHECKED, MENU_CATCHUP, "立即补跑（今天）"
            )
            user32.AppendMenuW(menu, MF_STRING | MF_UNCHECKED, MENU_QUIT, "退出")
            pos = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pos))
            user32.SetForegroundWindow(hwnd)
            choice = user32.TrackPopupMenu(
                menu,
                TPM_LEFTALIGN | TPM_RETURNCMD,
                pos.x,
                pos.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)
            if choice == MENU_OPEN:
                self._callbacks.on_open()
            elif choice == MENU_CATCHUP:
                self._callbacks.on_catchup()
            elif choice == MENU_QUIT:
                self._callbacks.on_quit()
        finally:
            user32.DestroyMenu(menu)
