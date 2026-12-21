"""MirrorPad — дублирование экрана iPad на ПК.

Запускает встроенный приёмник, следит за подключением iPad и разворачивает
окно с картинкой на весь экран. Качество (разрешение, кадры/с, H.265),
звук и способ подключения (Wi-Fi / USB-кабель) настраиваются в панели.
"""

import ctypes
import ctypes.wintypes as wt
import http.client
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zlib
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

from mirrorpad_runtime import (
    MODES, AndroidDevice, ManagedProcess, android_devices, fit_viewport,
    loopback_port, normalize_settings, save_json, write_atomic,
)
from mirrorpad_ui import CARD_BG, MUTED, PANEL_BG, TEXT, TRACK, card, configure_styles


APP_TITLE = "MirrorPad — трансляция экрана на ПК"
MUTEX_NAME = "MirrorPad.SingleInstance"
MODE_LABELS = {
    "airplay": "AirPlay",
    "usb": "iPhone / iPad · USB",
    "android": "Android · USB",
}


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32
ole32 = ctypes.windll.ole32
shell32 = ctypes.windll.shell32

CREATE_NO_WINDOW = 0x08000000
SW_RESTORE = 9
SW_MAXIMIZE = 3
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
GWL_STYLE = -16
GWL_EXSTYLE = -20
GA_ROOT = 2
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_MAXIMIZEBOX = 0x00010000
WS_MAXIMIZE = 0x02000000
MONITOR_DEFAULTTONEAREST = 2
HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
HWND_TOP = ctypes.c_void_p(0)
ERROR_ALREADY_EXISTS = 183
VK_CONTROL, VK_MENU, VK_M, VK_W, VK_P = 0x11, 0x12, 0x4D, 0x57, 0x50
PW_RENDERFULLCONTENT = 2
COINIT_APARTMENTTHREADED = 2
CLSCTX_ALL = 23
USB_START_TIMEOUT = 60.0
USB_MOUNT_TIMEOUT = 180.0
RECEIVER_STABLE_TIME = 15.0
CF_DIB = 8
GMEM_MOVEABLE = 0x0002
ES_CONTINUOUS = 0x80000000
ES_DISPLAY_REQUIRED = 0x00000002
ES_SYSTEM_REQUIRED = 0x00000001
RESPAWN_DELAY = 3.0
RESPAWN_BACKOFF_CAP = 30.0
RESPAWN_MAX_ATTEMPTS = 5
EVENT_LOG_LIMIT = 200
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "MirrorPad"
E_RENDER = 0
DEVICE_STATE_ACTIVE = 1
STGM_READ = 0
VT_BSTR = 8
VT_LPWSTR = 31
APP_USER_MODEL_ID = "MirrorPad.ScreenMirroring"
APP_USER_MODEL_KEY = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"
APP_USER_MODEL_ID_PID = 5
WINDOW_RELAUNCH_COMMAND_PID = 2
WINDOW_RELAUNCH_ICON_PID = 3
WINDOW_RELAUNCH_NAME_PID = 4
IID_PROPERTY_STORE = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON, SM_CYSMICON, SM_CXICON, SM_CYICON = 49, 50, 11, 12
# PKEY_Device_FriendlyName (functiondiscoverykeys_devpkey.h) — дружественное имя устройства.
PKEY_DEVICE_FRIENDLY_NAME = "a45c254e-df1c-4efd-8020-67d146a850e0"
PKEY_DEVICE_FRIENDLY_NAME_PID = 14


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = base_dir()
ICON_ICO = BASE / "mirrorpad.ico"
ICON_PNG = BASE / "mirrorpad.png"
ENGINE_DIR = BASE / "engine"
ENGINE_EXE = ENGINE_DIR / "uxplay-windows.exe"
USB_RUNTIME = BASE / "usb-runtime"
USB_PYTHON = USB_RUNTIME / "python.exe"
USB_VENV = BASE / "usb-venv"
ANDROID_DIR = BASE / "android-tools"
SCRCPY_EXE = ANDROID_DIR / "scrcpy.exe"
ADB_EXE = ANDROID_DIR / "adb.exe"
SETTINGS_FILE = BASE / "settings.json"

RESOLUTIONS = [
    ("Авто — 1920×1080", 1920, 1080),
    ("Высокое — 2360×1640", 2360, 1640),
    ("Нативное iPad — 2732×2048", 2732, 2048),
    ("4K — 3840×2160 (нужен H.265)", 3840, 2160),
]
FPS_CHOICES = ["30", "60", "120"]

DEFAULT_SETTINGS = {
    "mode": "airplay",
    "resolution": 2,
    "fps": 60,
    "h265": False,
    "audio": True,
    "fullscreen": True,
    "low_latency": True,
    "monitor": 0,
    "ducking": False,
    "audio_device": "",
}

# Пресеты одним кликом: режим подключения (mode) намеренно не трогаем.
PRESETS = {
    "Рисование": {"resolution": 0, "fps": 60, "h265": False, "audio": True,
                  "fullscreen": True, "low_latency": True},
    "Текст": {"resolution": 2, "fps": 60, "h265": True, "audio": False,
              "fullscreen": True, "low_latency": True},
    "Кино": {"resolution": 3, "fps": 60, "h265": True, "audio": True,
             "fullscreen": True, "low_latency": False},
}

kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.SetThreadExecutionState.restype = wt.DWORD
kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
user32.ShowWindow.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromRect.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD]
user32.MonitorFromRect.restype = wt.HANDLE
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.restype = wt.BOOL
user32.LoadImageW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.UINT, ctypes.c_int,
                             ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.DestroyIcon.argtypes = [wt.HANDLE]
user32.SendMessageTimeoutW.argtypes = [
    wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
    ctypes.POINTER(ctypes.c_size_t),
]
user32.SendMessageTimeoutW.restype = wt.LPARAM
if hasattr(user32, "GetDpiForWindow"):
    user32.GetDpiForWindow.argtypes = [wt.HWND]
    user32.GetDpiForWindow.restype = wt.UINT
if hasattr(user32, "GetSystemMetricsForDpi"):
    user32.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, wt.UINT]
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD]
user32.AdjustWindowRectEx.restype = wt.BOOL
user32.PrintWindow.restype = wt.BOOL
user32.PrintWindow.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_uint]
user32.GetWindowDC.restype = ctypes.c_void_p
user32.GetWindowDC.argtypes = [wt.HWND]
user32.ReleaseDC.restype = ctypes.c_int
user32.ReleaseDC.argtypes = [wt.HWND, ctypes.c_void_p]

gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                         ctypes.c_int]
gdi32.GetObjectW.restype = ctypes.c_int
gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                            ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_uint]

ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint]
ole32.CoUninitialize.restype = None
ole32.CoCreateInstance.restype = ctypes.c_long
ole32.CoCreateInstance.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p)]
kernel32.lstrlenW.restype = ctypes.c_int
kernel32.lstrlenW.argtypes = [ctypes.c_wchar_p]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                ("rcWork", wt.RECT), ("dwFlags", wt.DWORD),
                ("szDevice", wt.WCHAR * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 1)]


class PROPERTYKEY(ctypes.Structure):
    """PROPERTYKEY: fmtid (GUID, mixed-endian bytes) + pid."""

    _fields_ = [("fmtid", ctypes.c_byte * 16), ("pid", wt.DWORD)]


class PROPVARIANT(ctypes.Structure):
    """PROPVARIANT (x64): vt + 3 reserved WORD на смещении 0, значение на 8."""

    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("w_reserved1", ctypes.c_ushort),
        ("w_reserved2", ctypes.c_ushort),
        ("w_reserved3", ctypes.c_ushort),
        ("value", ctypes.c_void_p),
        ("union_tail", ctypes.c_size_t),
    ]


shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wt.LPCWSTR]
shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
shell32.SHGetPropertyStoreForWindow.argtypes = [
    wt.HWND, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHGetPropertyStoreForWindow.restype = ctypes.c_long


class _COM_VTABLE(ctypes.Structure):
    """Достаточно первых слотов IUnknown/указательных методов COM-интерфейса."""

    _fields_ = [(f"method_{index}", ctypes.c_void_p) for index in range(32)]


MONITOR_ENUM_PROC = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(wt.RECT),
    ctypes.c_void_p)


def _com_method(pointer: int, index: int):
    """Вернуть указатель на слот vtable COM-объекта.

    pointer — указатель на COM-интерфейс; сначала разыменовываем его в
    указатель на vtable, потом берём слот (иначе прочли бы поля объекта).
    """
    if not pointer:
        raise OSError("COM-объект не создан")
    vtable = ctypes.cast(ctypes.c_void_p(pointer),
                         ctypes.POINTER(ctypes.c_void_p)).contents.value
    if not vtable:
        raise OSError("COM-объект без vtable")
    table = ctypes.cast(vtable, ctypes.POINTER(_COM_VTABLE)).contents
    return getattr(table, f"method_{index}")


def _com_release(pointer: int) -> None:
    """Освободить COM-объект через IUnknown::Release, если он ещё жив."""
    if not pointer:
        return
    try:
        release = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(
            _com_method(pointer, 2))
        release(pointer)
    except Exception:
        pass


def _guid(text: str) -> ctypes.Array:
    """GUID из строки в виде ctypes.Array(c_byte) для COM-вызовов.

    Сериализация через uuid.UUID.bytes_le даёт mixed-endian layout,
    который ожидает COM (Data1/Data2/Data3 little-endian, Data4 как есть).
    """
    return (ctypes.c_byte * 16)(*uuid.UUID(text).bytes_le)


def _set_window_taskbar_properties(hwnd: int, properties: dict[int, str | None]) -> None:
    apartment = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    if apartment < 0 and apartment & 0xFFFFFFFF != 0x80010106:  # RPC_E_CHANGED_MODE
        raise OSError(f"COM 0x{apartment & 0xFFFFFFFF:08X}")
    store = ctypes.c_void_p()
    try:
        result = shell32.SHGetPropertyStoreForWindow(
            hwnd, ctypes.byref(_guid(IID_PROPERTY_STORE)), ctypes.byref(store))
        if result < 0:
            raise OSError(f"SHGetPropertyStoreForWindow 0x{result & 0xFFFFFFFF:08X}")
        set_value = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
            ctypes.POINTER(PROPVARIANT))(_com_method(store.value, 6))
        for pid, text in properties.items():
            key = PROPERTYKEY(_guid(APP_USER_MODEL_KEY), pid)
            variant = PROPVARIANT()
            if text is not None:
                buffer = ctypes.create_unicode_buffer(text)
                variant.vt = VT_LPWSTR
                variant.value = ctypes.addressof(buffer)
            result = set_value(store, ctypes.byref(key), ctypes.byref(variant))
            if result < 0:
                raise OSError(f"IPropertyStore::SetValue({pid}) 0x{result & 0xFFFFFFFF:08X}")
    finally:
        _com_release(store.value)
        if apartment >= 0:
            ole32.CoUninitialize()


class TaskbarBranding:
    """Share one taskbar group and DPI-sized icons across MirrorPad's windows."""

    def __init__(self) -> None:
        self.windows: dict[int, int] = {}
        self.icons: dict[tuple[int, int], int] = {}
        self.properties = {
            WINDOW_RELAUNCH_COMMAND_PID: autostart_command(),
            WINDOW_RELAUNCH_NAME_PID: "MirrorPad",
            WINDOW_RELAUNCH_ICON_PID: (
                f"{sys.executable},-1" if getattr(sys, "frozen", False) else f"{ICON_ICO},0"),
            # Explorer refreshes the group as soon as the AppID is set.
            APP_USER_MODEL_ID_PID: APP_USER_MODEL_ID,
        }

    def apply(self, hwnd: int) -> None:
        dpi = user32.GetDpiForWindow(hwnd) if hasattr(user32, "GetDpiForWindow") else 96
        dpi = dpi or 96
        previous = self.windows.get(hwnd)
        if dpi == previous:
            return
        for kind, x_metric, y_metric in (
            (ICON_SMALL, SM_CXSMICON, SM_CYSMICON),
            (ICON_BIG, SM_CXICON, SM_CYICON),
        ):
            if hasattr(user32, "GetSystemMetricsForDpi"):
                size = tuple(user32.GetSystemMetricsForDpi(metric, dpi)
                             for metric in (x_metric, y_metric))
            else:
                size = tuple(user32.GetSystemMetrics(metric) for metric in (x_metric, y_metric))
            if size not in self.icons:
                icon = user32.LoadImageW(None, str(ICON_ICO), IMAGE_ICON, *size, LR_LOADFROMFILE)
                if icon:
                    self.icons[size] = icon
            icon = self.icons.get(size)
            if icon:
                user32.SendMessageTimeoutW(hwnd, WM_SETICON, kind, icon, 0x0002, 200, None)
        if previous is None:
            _set_window_taskbar_properties(hwnd, self.properties)
        self.windows[hwnd] = dpi

    def remove(self, hwnd: int | None) -> None:
        if hwnd not in self.windows:
            return
        del self.windows[hwnd]
        if user32.IsWindow(hwnd):
            try:
                _set_window_taskbar_properties(hwnd, dict.fromkeys(reversed(self.properties)))
            except OSError:
                pass

    def close(self) -> None:
        for icon in self.icons.values():
            user32.DestroyIcon(icon)
        self.icons.clear()


def _save_png(path: Path, width: int, height: int, pixels: bytes) -> None:
    """Сохранить BGRA-буфер в PNG через stdlib zlib, без внешних зависимостей."""
    stride = width * 4
    raw = bytearray()
    for top in range(0, height * stride, stride):
        row = bytearray(stride)
        row[0::4] = pixels[top + 2:top + stride:4]
        row[1::4] = pixels[top + 1:top + stride:4]
        row[2::4] = pixels[top:top + stride:4]
        row[3::4] = pixels[top + 3:top + stride:4]
        raw.append(0)
        raw.extend(row)

    def chunk(kind: bytes, data: bytes) -> bytes:
        checksum = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))
    path.write_bytes(png)


def _capture_window(hwnd: int) -> tuple[int, int, bytes]:
    """Захватить окно PrintWindow и вернуть (ширину, высоту, BGRA-пиксели)."""
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError("не удалось получить размеры окна")
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise OSError("нулевой размер окна")

    screen_dc = user32.GetWindowDC(hwnd)
    if not screen_dc:
        raise OSError("не удалось получить DC окна")
    try:
        memory_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not memory_dc:
            raise OSError("не удалось создать memory DC")
        bitmap = None
        try:
            bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
            if not bitmap:
                raise OSError("не удалось создать bitmap")
            old_bitmap = gdi32.SelectObject(memory_dc, bitmap)
            if not old_bitmap:
                raise OSError("не удалось выбрать bitmap в DC")
            try:
                if not user32.PrintWindow(hwnd, memory_dc, PW_RENDERFULLCONTENT):
                    raise OSError("PrintWindow не вернул изображение")
            finally:
                gdi32.SelectObject(memory_dc, old_bitmap)

            info = BITMAPINFOHEADER()
            info.biSize = ctypes.sizeof(info)
            if not gdi32.GetObjectW(bitmap, ctypes.sizeof(info),
                                    ctypes.byref(info)):
                raise OSError("не удалось получить размеры bitmap")
            width, height = info.biWidth, info.biHeight
            if width <= 0 or height <= 0:
                raise OSError("bitmap имеет нулевой размер")

            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = width
            bmi.bmiHeader.biHeight = -height
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0
            bmi.bmiHeader.biSizeImage = width * height * 4
            pixels = (ctypes.c_ubyte * (width * height * 4))()
            lines = gdi32.GetDIBits(memory_dc, bitmap, 0, height, pixels,
                                    ctypes.byref(bmi), 0)
            if lines <= 0:
                raise OSError("не удалось прочитать пиксели bitmap")
            return width, height, bytes(pixels)
        finally:
            if bitmap:
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory_dc)
    finally:
        user32.ReleaseDC(hwnd, screen_dc)


def _make_dib(width: int, height: int, pixels: bytes) -> bytes:
    """BGRA-кадр (сверху вниз) → CF_DIB: BITMAPINFOHEADER + bottom-up пиксели.

    PrintWindow отдаёт строки сверху вниз; классический DIB в буфере — снизу
    вверх, поэтому разворачиваем. Альфа-байт выставляем непрозрачным: часть
    программ трактует 32-битный DIB как BGRA с альфой.
    """
    header = BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(header)
    header.biWidth = width
    header.biHeight = height  # положительная высота = строки снизу вверх
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    header.biSizeImage = width * height * 4
    stride = width * 4
    body = bytearray(stride * height)
    opaque = b"\xff" * width
    for top in range(height):
        src = pixels[top * stride:(top + 1) * stride]
        dst = (height - 1 - top) * stride
        body[dst:dst + stride:4] = src[0::4]
        body[dst + 1:dst + stride:4] = src[1::4]
        body[dst + 2:dst + stride:4] = src[2::4]
        body[dst + 3:dst + stride:4] = opaque
    return bytes(header) + bytes(body)


def _set_clipboard_dib(dib: bytes) -> bool:
    """Положить DIB в буфер обмена Windows (ctypes, без pip-зависимостей)."""
    user32.OpenClipboard.restype = wt.BOOL
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.EmptyClipboard.restype = wt.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.SetClipboardData.restype = wt.HANDLE
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.CloseClipboard.restype = wt.BOOL
    user32.CloseClipboard.argtypes = []
    kernel32.GlobalAlloc.restype = wt.HANDLE
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [wt.HANDLE]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalUnlock.argtypes = [wt.HANDLE]
    kernel32.GlobalFree.restype = wt.HANDLE
    kernel32.GlobalFree.argtypes = [wt.HANDLE]
    if not user32.OpenClipboard(None):
        return False  # буфер занят другим приложением
    try:
        if not user32.EmptyClipboard():
            return False
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib))
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            return False
        try:
            ctypes.memmove(pointer, dib, len(dib))
        finally:
            kernel32.GlobalUnlock(handle)
        if user32.SetClipboardData(CF_DIB, handle):
            return True  # владение handle перешло буферу обмена
        kernel32.GlobalFree(handle)
        return False
    finally:
        user32.CloseClipboard()


# ---------- патч ресурсов USB-вьюера (serve-web из usb-venv) ----------
# Файлы лежат в site-packages (gitignore) и переживут переустановку только
# через рантайм-патч при старте USB-потока. Все патчи идемпотентны: маркер
# в файле означает «уже применено»; отсутствующие якоря — тихий пропуск.

MIRRORPAD_PATCH_MARKER = "mirrorpad-patch v2"
# Старый маркер: файлы с v1-патчем вычищаем и накладываем v2 заново.
MIRRORPAD_OLD_MARKER = "mirrorpad-patch v1"

# Пункт «не обрезать углы»: радиус canvas/оверлея = 12.5% короткой стороны —
# заметно больше скругления реального iPad. Обнуляем только border-radius.
_CSS_CORNERS = (
    ("body.frame-on canvas{border-radius:var(--screen-r)}",
     "body.frame-on canvas{border-radius:0}"),
    ("body.frame-on #offline-overlay{border-radius:var(--screen-r);"
     "inset:var(--bezel)}",
     "body.frame-on #offline-overlay{border-radius:0;inset:var(--bezel)}"),
)

# Чистый вид (скрывает траи/топбар/нижний ряд) + умеренная полировка панелей.
_CSS_APPEND = """
/* mirrorpad-patch v2 — MirrorPad: чистый вид + полировка панелей */
body.mp-clean{padding:0;gap:0}
body.mp-clean #topbar,body.mp-clean .tray,body.mp-clean #bottom-row{display:none}
body.mp-clean #stage-wrap{padding:0}
button.btn:hover{border-color:var(--blue-deep)}
.tray .tray-content > .btn{padding:6px 10px}
.mp-recording.active{background:#3a2530;border-color:#b45309;color:#fbbf24}
"""

# Кнопки «Clean view» (View) и «Record» (Device) + логика. Вставляется в
# viewer.js после инициализации canvas/log/downloadBlob (якорь ниже).
_JS_ANCHOR = "applyTrayState('left'); applyTrayState('right');"

_JS_APPEND = """
// mirrorpad-patch v2 — MirrorPad: чистый вид + запись экрана (только видео).
(function () {
    const tray = document.querySelector('#left-tray .tray-content');
    const frameBtn = document.getElementById('frame-toggle');
    const shotBtn = document.getElementById('screenshot');
    if (!tray || !frameBtn || !shotBtn) { log('mirrorpad: tray anchors missing'); return; }

    // Чистый вид: остаётся только устройство; повтор или Esc возвращает панели.
    const cleanBtn = document.createElement('button');
    cleanBtn.className = 'btn';
    cleanBtn.id = 'mp-clean-toggle';
    cleanBtn.type = 'button';
    cleanBtn.title = 'MirrorPad: hide all panels (press again or Esc to restore)';
    cleanBtn.textContent = 'Clean view';
    function setClean(on) {
        document.body.classList.toggle('mp-clean', on);
        cleanBtn.textContent = on ? 'Show panels' : 'Clean view';
        cleanBtn.classList.toggle('active', on);
        fitCanvasToViewport();
    }
    cleanBtn.addEventListener('click', () => {
        setClean(!document.body.classList.contains('mp-clean'));
    });
    frameBtn.insertAdjacentElement('afterend', cleanBtn);
    window.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        if (typeof helpIsOpen === 'function' && helpIsOpen()) return;
        if (document.body.classList.contains('mp-clean')) setClean(false);
    });

    // Запись: canvas.captureStream(30) → MediaRecorder → WebM-скачивание.
    // Только видео, без звука (аудио идёт отдельным потоком /audio.bin).
    const recBtn = document.createElement('button');
    recBtn.className = 'btn mp-recording';
    recBtn.id = 'mp-record';
    recBtn.type = 'button';
    recBtn.title = 'MirrorPad: record the screen as WebM (video only, no audio)';
    recBtn.textContent = 'Record';
    shotBtn.insertAdjacentElement('afterend', recBtn);
    let recorder = null;
    let chunks = [];
    recBtn.addEventListener('click', () => {
        if (recorder && recorder.state === 'recording') {
            // Ссылку обнуляем и кнопку возвращаем СРАЗУ, до onstop: иначе
            // повторный клик до асинхронного onstop создал бы второй
            // рекордер, а onstop первого потерял бы ссылку на новый.
            const r = recorder;
            recorder = null;
            recBtn.textContent = 'Record';
            recBtn.classList.remove('active');
            r.stop();
            return;
        }
        if (typeof canvas.captureStream !== 'function'
                || typeof MediaRecorder === 'undefined') {
            log('record: unsupported in this browser');
            return;
        }
        const types = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8',
                       'video/webm'];
        const mimeType = types.find((t) => MediaRecorder.isTypeSupported(t)) || '';
        try {
            const stream = canvas.captureStream(30);
            chunks = [];
            recorder = mimeType ? new MediaRecorder(stream, { mimeType })
                                : new MediaRecorder(stream);
            recorder.ondataavailable = (e) => {
                if (e.data && e.data.size) chunks.push(e.data);
            };
            recorder.onstop = () => {
                // recorder уже обнулён в stop-ветке клика — здесь только скачивание.
                if (!chunks.length) { log('record: empty recording'); return; }
                downloadBlob(new Blob(chunks, { type: mimeType || 'video/webm' }),
                             `ipad-${tsStamp()}.webm`);
                log('saved recording');
            };
            recorder.start(1000);
            recBtn.textContent = 'Stop';
            recBtn.classList.add('active');
            log('recording started');
        } catch (e) {
            recorder = null;
            log('record err: ' + e.message);
        }
    });
})();
"""


def _create_audio_endpoint_volume() -> int:
    """Создать IAudioEndpointVolume для default render device через ctypes COM."""
    result = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    if result != 0:
        raise OSError(f"CoInitializeEx вернул 0x{result & 0xFFFFFFFF:08X}")

    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    endpoint = ctypes.c_void_p()
    try:
        clsid = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        result = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid_enum),
            ctypes.byref(enumerator))
        if result != 0:
            raise OSError(f"CoCreateInstance вернул 0x{result & 0xFFFFFFFF:08X}")

        get_default = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p))(_com_method(enumerator.value, 4))
        result = get_default(enumerator.value, 0, 0, ctypes.byref(device))
        if result != 0:
            raise OSError(f"нет default render device: 0x{result & 0xFFFFFFFF:08X}")

        activate = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                _com_method(device.value, 3))
        iid_volume = _guid("5CDF2C82-841E-4546-9722-0CF74078229A")
        result = activate(device.value, ctypes.byref(iid_volume), CLSCTX_ALL,
                          None, ctypes.byref(endpoint))
        if result != 0:
            raise OSError(f"Activate вернул 0x{result & 0xFFFFFFFF:08X}")
        return endpoint.value
    except Exception:
        _com_release(endpoint.value)
        _com_release(device.value)
        _com_release(enumerator.value)
        ole32.CoUninitialize()
        raise


def _device_id(pointer: int) -> str:
    """IMMDevice::GetId (vtable-слот 5 по mmdeviceapi.h)."""
    get_id = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)
    )(_com_method(pointer, 5))
    text = ctypes.c_wchar_p()
    if get_id(pointer, ctypes.byref(text)) != 0 or not text.value:
        return ""
    return text.value


def _device_friendly_name(pointer: int) -> str:
    """Имя устройства: IMMDevice::OpenPropertyStore (слот 4) +
    IPropertyStore::GetValue(PKEY_Device_FriendlyName) (слот 5)."""
    store = ctypes.c_void_p()
    open_store = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p))(_com_method(pointer, 4))
    if open_store(pointer, STGM_READ, ctypes.byref(store)) != 0 or not store.value:
        return ""
    try:
        get_value = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
            ctypes.POINTER(PROPVARIANT))(_com_method(store.value, 5))
        key = PROPERTYKEY()
        ctypes.memmove(key.fmtid,
                       uuid.UUID(PKEY_DEVICE_FRIENDLY_NAME).bytes_le, 16)
        key.pid = PKEY_DEVICE_FRIENDLY_NAME_PID
        variant = PROPVARIANT()
        if get_value(store.value, ctypes.byref(key), ctypes.byref(variant)) != 0:
            return ""
        # Читаем строку без oleaut32 (PropVariantClear/SysStringLenW
        # нет во всех сборках Windows): BSTR начинается с 4-байтной
        # длины в байтах, LPWSTR — обычная NUL-terminated строка.
        # Выданный GetValue BSTR не освобождаем: перечисление devices
        # происходит один раз за запуск, утечка ничтожна.
        if not variant.value:
            return ""
        if variant.vt == VT_BSTR:
            length = ctypes.cast(variant.value,
                                 ctypes.POINTER(ctypes.c_int))[0]
            if length > 0:
                return ctypes.wstring_at(variant.value + 4, length // 2)
        if variant.vt == VT_LPWSTR:
            length = kernel32.lstrlenW(
                ctypes.cast(variant.value, ctypes.c_wchar_p))
            if length > 0:
                return ctypes.wstring_at(variant.value, length)
        return ""
    finally:
        _com_release(store.value)


def render_devices() -> list[tuple[str, str]]:
    """Активные render-устройства: [(дружественное имя, ID устройства), ...].

    IMMDeviceEnumerator::EnumAudioEndpoints (eRender, DEVICE_STATE_ACTIVE)
    по mmdeviceapi.h. Любая ошибка COM — пустой список.
    """
    devices: list[tuple[str, str]] = []
    com_initialized = False
    enumerator = ctypes.c_void_p()
    collection = ctypes.c_void_p()
    try:
        result = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        if result == 0:
            com_initialized = True
        elif result != 1:  # S_FALSE — COM уже инициализирован в потоке
            raise OSError(f"CoInitializeEx вернул 0x{result & 0xFFFFFFFF:08X}")

        clsid = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        result = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid_enum),
            ctypes.byref(enumerator))
        if result != 0:
            raise OSError(f"CoCreateInstance вернул 0x{result & 0xFFFFFFFF:08X}")

        enum_audio = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_int, wt.DWORD,
            ctypes.POINTER(ctypes.c_void_p))(_com_method(enumerator.value, 3))
        result = enum_audio(enumerator.value, E_RENDER, DEVICE_STATE_ACTIVE,
                            ctypes.byref(collection))
        if result != 0:
            raise OSError(f"EnumAudioEndpoints вернул 0x{result & 0xFFFFFFFF:08X}")

        count_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p,
            ctypes.POINTER(wt.UINT))(_com_method(collection.value, 3))
        count = wt.UINT()
        if count_fn(collection.value, ctypes.byref(count)) != 0:
            raise OSError("IMMDeviceCollection::GetCount не сработал")

        item_fn = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wt.UINT,
            ctypes.POINTER(ctypes.c_void_p))(_com_method(collection.value, 4))
        for index in range(count.value):
            device = ctypes.c_void_p()
            if item_fn(collection.value, index, ctypes.byref(device)) != 0:
                continue
            try:
                name = _device_friendly_name(device.value)
                device_id = _device_id(device.value)
                if device_id:
                    devices.append((name or device_id, device_id))
            finally:
                _com_release(device.value)
    except Exception:
        return []
    finally:
        _com_release(collection.value)
        _com_release(enumerator.value)
        if com_initialized:
            ole32.CoUninitialize()
    return devices


def set_default_render_device(device_id: str) -> None:
    """Сделать device_id дефолтным render-устройством воспроизведения.

    Небезопасный для поддержки COM-интерфейс IPolicyConfig
    (CPolicyConfigClient {870af99c-171d-4f9e-af0d-e63df40c2bc9},
    IPolicyConfig {f8679f50-850a-41cf-9c72-430f290290c8}).
    SetDefaultEndpoint — vtable-слот 13, аргументы (pszDeviceId, eRole);
    eMultimedia = 1 — дефолтная роль воспроизведения. Пустой device_id — no-op:
    «системное по умолчанию» через этот интерфейс не возвращается.
    """
    if not device_id:
        return
    com_initialized = False
    policy = ctypes.c_void_p()
    try:
        result = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        if result == 0:
            com_initialized = True
        elif result != 1:
            raise OSError(f"CoInitializeEx вернул 0x{result & 0xFFFFFFFF:08X}")

        clsid = _guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")
        iid_policy = _guid("f8679f50-850a-41cf-9c72-430f290290c8")
        result = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid_policy),
            ctypes.byref(policy))
        if result != 0:
            raise OSError(
                f"IPolicyConfig недоступен: 0x{result & 0xFFFFFFFF:08X}")

        set_default = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_wchar_p,
            ctypes.c_int)(_com_method(policy.value, 13))
        result = set_default(policy.value, device_id, 1)
        if result != 0:
            raise OSError(
                f"SetDefaultEndpoint вернул 0x{result & 0xFFFFFFFF:08X}")
    finally:
        _com_release(policy.value)
        if com_initialized:
            ole32.CoUninitialize()


def visible_windows() -> list[tuple[int, int, str]]:
    result = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                pid = wt.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                result.append((hwnd, pid.value, buf.value))
        return True

    user32.EnumWindows(callback, 0)
    return result


def find_video_window(pid: int, title: str | None = None) -> int | None:
    for hwnd, owner, caption in visible_windows():
        if owner == pid and (title is None or title == caption):
            return hwnd
    return None


def _monitor_rects() -> list[tuple[wt.RECT, str]]:
    """Список (RECT монитора, имя устройства) через EnumDisplayMonitors."""
    monitors: list[tuple[wt.RECT, str]] = []

    @MONITOR_ENUM_PROC
    def callback(monitor, _dc, _rect, _data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            monitors.append((info.rcMonitor, info.szDevice))
        return True

    user32.EnumDisplayMonitors(None, None, callback, None)
    return monitors


def monitor_list() -> list[tuple[int, str]]:
    """Номера и подписи мониторов для выпадающего списка панели."""
    result = []
    for index, (rect, _device) in enumerate(_monitor_rects(), start=1):
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        result.append((index, f"Монитор {index} — {width}x{height}"))
    return result


def set_fullscreen(hwnd: int, on: bool, monitor_index: int = 0,
                   aspect: float | None = None) -> None:
    """on: рамка без заголовка на весь монитор; off: обычное окно по центру."""
    style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    if on:
        style &= ~WS_CAPTION & ~WS_THICKFRAME
    else:
        # Окно приёмника может приходить развёрнутым (WS_MAXIMIZE) — без снятия
        # флага maximize и SW_RESTORE SetWindowPos с меньшим размером
        # игнорируется, и окно остаётся на весь экран.
        style |= WS_CAPTION | WS_THICKFRAME
        style &= ~(WS_MAXIMIZE | WS_MAXIMIZEBOX)
    user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style)

    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(info)
    monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if monitor:
        user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        screen, area = info.rcMonitor, info.rcWork
    else:
        screen = area = wt.RECT(0, 0, user32.GetSystemMetrics(0),
                                user32.GetSystemMetrics(1))
    if monitor_index > 0 and (on or aspect is not None):
        monitors = _monitor_rects()
        if 0 < monitor_index <= len(monitors):
            screen = monitors[monitor_index - 1][0]
            target = user32.MonitorFromRect(ctypes.byref(screen), MONITOR_DEFAULTTONEAREST)
            if target and user32.GetMonitorInfoW(target, ctypes.byref(info)):
                area = info.rcWork

    if on:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, screen.left, screen.top,
                            screen.right - screen.left,
                            screen.bottom - screen.top,
                            SWP_FRAMECHANGED | SWP_SHOWWINDOW)
        return

    # Снимаем maximize до смены размеров, иначе окно вернётся в развёрнутый вид.
    user32.ShowWindow(hwnd, SW_RESTORE)
    width = int((area.right - area.left) * 0.66)
    max_height = int((area.bottom - area.top) * 0.85)
    if aspect is None:
        width, height = fit_viewport(width, max_height, 4 / 3)
    else:
        frame = wt.RECT(0, 0, 0, 0)
        ex_style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.AdjustWindowRectEx(ctypes.byref(frame), style, False, ex_style)
        frame_width = frame.right - frame.left
        frame_height = frame.bottom - frame.top
        width, height = fit_viewport(max(1, width - frame_width),
                                     max(1, max_height - frame_height), aspect)
        width += frame_width
        height += frame_height
    left = area.left + (area.right - area.left - width) // 2
    top = area.top + (area.bottom - area.top - height) // 2
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, left, top, width, height,
                        SWP_FRAMECHANGED | SWP_SHOWWINDOW)


def load_settings() -> dict:
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = None
    return normalize_settings(saved, DEFAULT_SETTINGS, len(RESOLUTIONS), FPS_CHOICES)


def usb_python() -> Path:
    if USB_PYTHON.is_file():
        return USB_PYTHON
    return USB_VENV / "Scripts" / "python.exe"


def autostart_command() -> str:
    """Значение для HKCU\\...\\Run: в exe — сам exe, иначе MirrorPad.cmd
    или pythonw + скрипт."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    cmd = BASE / "MirrorPad.cmd"
    if cmd.exists():
        return f'"{cmd}"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe") if exe.stem.lower() == "python" else exe
    script = BASE / "mirrorpad.pyw"
    return f'"{pythonw}" "{script}"'


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
        return True
    except OSError:
        return False


def set_autostart(enable: bool) -> None:
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY)
    try:
        if enable:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ,
                              autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)


def arguments_file() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "leapbtw" / "uxplay-windows" / "arguments.txt"


def engine_arguments(settings: dict) -> str:
    _, width, height = RESOLUTIONS[settings["resolution"]]
    fps = int(settings["fps"])
    name = socket.gethostname()
    parts = ["-n", name, "-nh",
             "-s", f"{width}x{height}@{fps}", "-fps", str(fps)]
    if settings["h265"]:
        parts.append("-h265")
    if not settings["audio"]:
        parts += ["-as", "0"]
    if settings["low_latency"]:
        parts += ["-vsync", "no"]
    return " ".join(parts)


def write_arguments(settings: dict) -> None:
    path = arguments_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, engine_arguments(settings) + "\n")


def acquire_single_instance() -> bool:
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    return kernel32.GetLastError() != ERROR_ALREADY_EXISTS


def activate_running_instance() -> None:
    for hwnd, _, title in visible_windows():
        if title == APP_TITLE:
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return


def chrome_path() -> str | None:
    candidates = [
        Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


class MirrorPad:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.settings = load_settings()
        self.video_hwnd: int | None = None
        self.display_done = False
        self.panel_hidden = False
        self.hotkey_latch: dict[int, bool] = {}
        self.engine: ManagedProcess | None = None
        self.engine_started = 0.0
        self.usb_proc: ManagedProcess | None = None
        self.usb_browser: ManagedProcess | None = None
        self.usb_view_hwnd: int | None = None
        self.usb_mount: ManagedProcess | None = None
        self.usb_port = 0
        self.usb_deadline = 0.0
        self.usb_ready = False
        self.usb_mount_attempts = 0
        self.usb_retry_at = 0.0
        self.adb_server: ManagedProcess | None = None
        self.adb_query: ManagedProcess | None = None
        self.adb_output = None
        self.adb_env: dict | None = None
        self.adb_port = 0
        self.adb_deadline = 0.0
        self.adb_ready = False
        self.android: ManagedProcess | None = None
        self.android_log = BASE / "android-mode.log"
        self.android_devices: dict[str, AndroidDevice] = {}
        self.android_choices: tuple[str, ...] = ()
        self.android_size: tuple[int, int] | None = None
        self._next_android_size_check = 0.0
        self._android_log_offset = 0
        self.android_title = "MirrorPad — Android"
        self.android_deadline = 0.0
        self.android_failed = False
        self.android_selected = ""
        self._start_callback: str | None = None
        self._closing = False
        self.usb_log = BASE / "usb-mode.log"
        self.engine_failures = 0
        self.respawn_at = 0.0
        self._restarting: bool = False
        self._toast: tk.Toplevel | None = None
        self.event_log: list[str] = []
        self.event_log_file = BASE / "mirrorpad-events.log"
        self._log_window: tk.Toplevel | None = None
        self._engine_dead_logged = False
        self.frozen = False
        self._freeze_window: tk.Toplevel | None = None
        self._freeze_rect: tuple[int, int, int, int] | None = None
        self._freeze_image: tk.PhotoImage | None = None
        self._duck_active = False
        self._duck_com_initialized = False
        self._duck_original_volume: float | None = None
        self._duck_endpoint = 0
        self._duck_error_logged = False
        self._loading_settings = False
        self.session_start: float | None = None
        self._taskbar = TaskbarBranding()
        self._taskbar_failed: set[int] = set()

        root.title(APP_TITLE)
        root.resizable(True, False)
        root.configure(bg=PANEL_BG)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        # Иконка окна и таскбара; в frozen-режиме BASE — папка exe, где
        # build-скрипт кладёт mirrorpad.ico рядом. Отсутствует — молча пропускаем.
        try:
            root.iconbitmap(default=str(ICON_ICO))
        except Exception:
            pass

        self._build_ui()
        self._sync_widgets()
        root.update_idletasks()
        self._brand_window(self._panel_hwnd())
        self._start()

        self.root.after(300, self._poll)
        self.root.after(1000, self._tick_timer)
        self._log_event("Панель запущена")

    # ---------- интерфейс ----------

    def _build_ui(self) -> None:
        self.root.minsize(round(self.root.winfo_fpixels("1i") * 6.4), 1)
        self._ui_images = configure_styles(self.root)

        def label(parent, text="", *, size=10, color=TEXT, bg=CARD_BG, bold=False):
            return tk.Label(parent, text=text, bg=bg, fg=color, anchor="w", justify="left",
                            font=("Segoe UI Semibold" if bold else "Segoe UI", size))

        def field(parent, caption, values=()):
            frame = tk.Frame(parent, bg=CARD_BG)
            label(frame, caption, size=9, color=MUTED, bold=True).pack(fill="x", pady=(0, 3))
            combo = ttk.Combobox(frame, values=values, width=17, state="readonly",
                                 font=("Segoe UI", 10), style="Pad.TCombobox")
            combo.pack(fill="x")
            return frame, combo

        def button(parent, text, command, style_name="Pad.TButton", disabled=False):
            return ttk.Button(parent, text=text, command=command, style=style_name, width=0,
                              state="disabled" if disabled else "normal")

        header = tk.Frame(self.root, bg=PANEL_BG)
        header.pack(fill="x", padx=23, pady=(18, 14))
        if ICON_PNG.is_file():
            artwork = tk.PhotoImage(master=self.root, file=str(ICON_PNG))
            scale = max(1, round(4 * 96 / self.root.winfo_fpixels("1i")))
            self._brand_image = artwork.subsample(scale)
            tk.Label(header, image=self._brand_image, bg=PANEL_BG, bd=0
                     ).pack(side="left", padx=(0, 10))
        label(header, "MirrorPad", size=22, bg=PANEL_BG, bold=True).pack(side="left")

        nav = tk.Frame(self.root, bg=TRACK)
        nav.pack(fill="x", padx=23, pady=(0, 12), ipadx=4, ipady=4)
        self.mode = tk.StringVar(value=self.settings["mode"])
        for column, mode in enumerate(MODES):
            nav.grid_columnconfigure(column, weight=1, uniform="mode")
            ttk.Radiobutton(nav, text=MODE_LABELS[mode], value=mode, variable=self.mode,
                            command=self._on_setting_changed, style="Mode.TRadiobutton"
                            ).grid(row=0, column=column, sticky="ew", padx=3, pady=3)

        session = card(self.root, (0, 10))
        status_row = tk.Frame(session, bg=CARD_BG)
        status_row.pack(fill="x", pady=(5, 12))
        self.dot = tk.Canvas(status_row, width=40, height=40, bg=CARD_BG, highlightthickness=0)
        self.dot_halo = self.dot.create_oval(2, 2, 38, 38, fill="#FFF2DC", outline="")
        self.dot_id = self.dot.create_oval(15, 15, 25, 25, fill="#B56B09", outline="")
        self.dot.pack(side="left", anchor="n", padx=(0, 11))
        self.timer_label = label(status_row, color="#5743BA", bg="#F0ECFB", bold=True)
        status_text = tk.Frame(status_row, bg=CARD_BG)
        status_text.pack(side="left", fill="x", expand=True)
        self.status = label(status_text, "Запуск…", size=14, bold=True)
        self.status.configure(wraplength=415)
        self.status.pack(fill="x")
        self.hint = label(status_text, color=MUTED, size=9)
        self.hint.configure(wraplength=402)
        self.hint.pack(fill="x", pady=(2, 0))

        device_row, self.cb_android = field(session, "Телефон")
        self.android_device_row = device_row
        self.cb_android.bind("<<ComboboxSelected>>", self._select_android)
        self.cb_android.set("Ожидание телефона")
        self.cb_android.configure(state="disabled")

        actions = tk.Frame(session, bg=CARD_BG)
        actions.pack(fill="x", pady=(0, 4))
        self.btn_show = button(actions, "Показать экран", self.show_video,
                               "Primary.Pad.TButton", disabled=True)
        self.btn_show.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        actions.grid_columnconfigure(0, weight=1)
        self.btn_screenshot = button(actions, "Снимок", self._screenshot, disabled=True)
        self.btn_copy = button(actions, "В буфер", self._copy_screenshot, disabled=True)
        self.btn_window = button(actions, "На весь экран", self.toggle_window_mode, disabled=True)
        self.btn_freeze = button(actions, "Заморозить", self._toggle_freeze, disabled=True)
        self.native_actions = (self.btn_screenshot, self.btn_copy, self.btn_window, self.btn_freeze)
        for column, widget in enumerate(self.native_actions, 1):
            widget.grid(row=0, column=column, padx=(4, 0))

        settings = card(self.root, (0, 6))
        self.btn_settings = button(settings, "Настройки трансляции  ▾", self._toggle_settings,
                                   "Disclosure.Pad.TButton")
        self.btn_settings.pack(fill="x")
        self.settings_body = tk.Frame(settings, bg=CARD_BG)
        self.fields_grid = tk.Frame(self.settings_body, bg=CARD_BG)
        self.fields_grid.pack(fill="x")
        self.fields_grid.columnconfigure((0, 1), weight=1, uniform="field")

        self.res_field, self.cb_res = field(self.fields_grid, "Разрешение", [r[0] for r in RESOLUTIONS])
        self.fps_field, self.cb_fps = field(self.fields_grid, "Кадры в секунду", FPS_CHOICES)
        self.monitor_options = ["Авто — ближайший"] + [text for _, text in monitor_list()]
        self.monitor_field, self.cb_monitor = field(self.fields_grid, "Монитор", self.monitor_options)
        audio_devices = render_devices()
        self._audio_device_names = ["Системное по умолчанию"] + [name for name, _ in audio_devices]
        self._audio_device_ids = [""] + [device_id for _, device_id in audio_devices]
        self.audio_field, self.cb_audio = field(self.fields_grid, "Вывод звука", self._audio_device_names)
        for combo in (self.cb_res, self.cb_fps, self.cb_monitor, self.cb_audio):
            combo.bind("<<ComboboxSelected>>", self._on_setting_changed)

        self.var_h265 = tk.BooleanVar(self.root)
        self.var_audio = tk.BooleanVar(self.root)
        self.var_full = tk.BooleanVar(self.root)
        self.var_lowlat = tk.BooleanVar(self.root)
        self.var_ducking = tk.BooleanVar(self.root)
        self.check_row = tk.Frame(self.settings_body, bg=CARD_BG)
        self.check_row.pack(fill="x", pady=(5, 0))
        checks = (
            ("На весь экран", self.var_full),
            ("Звук устройства", self.var_audio),
            ("H.265", self.var_h265),
            ("Низкая задержка", self.var_lowlat),
            ("Приглушать звук ПК", self.var_ducking),
        )
        self.options = []
        for index, (caption, variable) in enumerate(checks):
            variable.trace_add("write", lambda *_: self._on_setting_changed())
            option = ttk.Checkbutton(self.check_row, text=caption,
                                     variable=variable, style="Pad.TCheckbutton")
            option.grid(row=index // 3, column=index % 3, sticky="w", padx=(0, 15))
            self.options.append(option)

        self.presets_row = tk.Frame(self.settings_body, bg=CARD_BG)
        label(self.presets_row, "Профили", color=MUTED, size=9).pack(side="left", padx=(0, 7))
        for name in PRESETS:
            button(self.presets_row, name, lambda name=name: self.apply_preset(name)
                   ).pack(side="left", padx=(0, 5))

        self.note = label(settings, color="#855110", size=9)
        self.note.configure(wraplength=480)

        footer = tk.Frame(self.root, bg=PANEL_BG)
        footer.pack(fill="x", padx=23, pady=(0, 10))
        self.btn_apply = button(footer, "Переподключить", self.restart_receiver, "Quiet.Pad.TButton")
        self.btn_apply.pack(side="left")
        button(footer, "Журнал", self._toggle_log_window, "Quiet.Pad.TButton").pack(side="left", padx=5)
        self.var_autostart = tk.BooleanVar(self.root, value=autostart_enabled())
        ttk.Checkbutton(footer, text="Автозапуск", variable=self.var_autostart,
                        command=self._toggle_autostart, style="Footer.TCheckbutton"
                        ).pack(side="right")

    def _toggle_settings(self) -> None:
        if self.settings_body.winfo_manager():
            self.settings_body.pack_forget()
            self.btn_settings.configure(text="Настройки трансляции  ▾")
        else:
            self.settings_body.pack(fill="x", padx=6, pady=(8, 3), before=self.note
                                    if self.note.winfo_manager() else None)
            self.btn_settings.configure(text="Настройки трансляции  ▴")

    def _sync_widgets(self, settings: dict | None = None) -> None:
        # Программная установка значений не должна запускать авто-применение.
        self._loading_settings = True
        try:
            s = self.settings if settings is None else settings
            self.cb_res.current(max(0, min(s["resolution"], len(RESOLUTIONS) - 1)))
            self.cb_fps.set(str(s["fps"]) if str(s["fps"]) in FPS_CHOICES else "60")
            self.mode.set(s["mode"])
            self.cb_monitor.current(max(0, min(int(s["monitor"]),
                                               len(self.monitor_options) - 1)))
            audio_id = str(s.get("audio_device", ""))
            self.cb_audio.current(
                self._audio_device_ids.index(audio_id)
                if audio_id in self._audio_device_ids else 0)
            self.var_h265.set(bool(s["h265"]))
            self.var_audio.set(bool(s["audio"]))
            self.var_full.set(bool(s["fullscreen"]))
            self.var_lowlat.set(bool(s["low_latency"]))
            self.var_ducking.set(bool(s["ducking"]))
        finally:
            self._loading_settings = False
        self._sync_window_button()
        self._update_note()

    def _on_setting_changed(self, _event=None) -> None:
        if not self._loading_settings:
            self.apply_settings()

    def _collect_widgets(self) -> dict:
        return {
            "mode": self.mode.get(),
            "resolution": self.cb_res.current(),
            "fps": int(self.cb_fps.get()),
            "h265": self.var_h265.get(),
            "audio": self.var_audio.get(),
            "fullscreen": self.var_full.get(),
            "low_latency": self.var_lowlat.get(),
            "monitor": self.cb_monitor.current(),
            "ducking": self.var_ducking.get(),
            "audio_device": (self._audio_device_ids[self.cb_audio.current()]
                             if self.cb_audio.current() >= 0 else ""),
        }

    def _update_note(self) -> None:
        mode = self.mode.get()
        for frame in (self.res_field, self.fps_field, self.monitor_field, self.audio_field):
            frame.grid_forget()
        fields = {
            "airplay": (self.res_field, self.fps_field, self.monitor_field, self.audio_field),
            "android": (self.fps_field, self.monitor_field),
            "usb": (),
        }
        available_fields = fields[mode]
        if available_fields:
            self.fields_grid.pack(fill="x", before=self.check_row)
        else:
            self.fields_grid.pack_forget()
        for index, frame in enumerate(available_fields):
            frame.grid(row=index // 2, column=index % 2, sticky="ew", pady=(0, 7),
                       padx=(0, 6) if index % 2 == 0 else (6, 0))
        for index, option in enumerate(self.options):
            if index < {"usb": 1, "android": 3, "airplay": 5}[mode]:
                option.grid()
            else:
                option.grid_remove()
        if mode == "airplay":
            self.presets_row.pack(fill="x", pady=(6, 0))
        else:
            self.presets_row.pack_forget()
        if mode == "android":
            self.android_device_row.pack(fill="x", pady=(0, 12), before=self.btn_show.master)
        else:
            self.android_device_row.pack_forget()
        for widget in self.native_actions:
            if mode == "usb":
                widget.grid_remove()
            else:
                widget.grid()
        self._set_note("")
        self._update_hint()

    def _set_note(self, text: str) -> None:
        self.note.configure(text=text)
        if text:
            self.note.pack(fill="x", padx=6, pady=(5, 4))
        else:
            self.note.pack_forget()

    def _update_hint(self) -> None:
        mode = self.mode.get()
        if mode == "android" and self.android_size and self.video_hwnd is not None:
            device = self.android_devices.get(self._selected_android_serial())
            width, height = self.android_size
            name = device.model if device and device.model else "Android"
            text = f"{name}  ·  {width} × {height}"
        elif mode == "android" and self.video_hwnd is not None:
            text = "Телефон подключён по USB."
        elif mode == "android":
            if "USB-отладку" in self.status.cget("text"):
                text = "Разблокируйте телефон и нажмите «Разрешить»."
            else:
                text = "Подключите телефон кабелем и разрешите USB-отладку."
        elif mode == "usb":
            text = ("Просмотр в Chrome или Edge · F11 — полный экран."
                    if self.usb_ready else
                    "Подключите и разблокируйте устройство. При запросе нажмите «Доверять».")
        elif self.video_hwnd is not None:
            text = "Ctrl+Alt+W — размер окна. Ctrl+Alt+P — заморозить кадр."
        else:
            text = f"В меню «Повтор экрана» выберите «{socket.gethostname()}»."
        self.hint.configure(text=text)

    def _save_settings(self) -> None:
        try:
            save_json(SETTINGS_FILE, self.settings)
        except OSError as exc:
            self._set_note(f"Настройки не сохранены: {exc}")
            self._log_event(f"Ошибка записи настроек: {exc}")

    def _set_status(self, text: str, color: str) -> None:
        foreground, tint = {
            "#dc2626": ("#B12431", "#FCE9EC"),
            "#16a34a": ("#16724A", "#E1F5EC"),
            "#f59e0b": ("#A85E08", "#FFF2DC"),
        }.get(color, (color, "#E4ECFC"))
        self.status.configure(text=text[:1].upper() + text[1:])
        self.dot.itemconfigure(self.dot_halo, fill=tint)
        self.dot.itemconfigure(self.dot_id, fill=foreground)
        self._update_hint()

    def _toggle_autostart(self) -> None:
        enable = self.var_autostart.get()
        try:
            set_autostart(enable)
        except OSError as exc:
            self.var_autostart.set(not enable)
            self._set_status(f"автозапуск: ошибка — {exc}", "#dc2626")
            return
        if enable:
            self._set_status("автозапуск включён", "#16a34a")
        else:
            self._set_status("автозапуск выключен", "#f59e0b")

    # ---------- скриншот и заморозка ----------

    def _screenshot(self) -> None:
        if (self.video_hwnd is None
                or not user32.IsWindow(self.video_hwnd)):
            self._set_status("снимок недоступен — нет трансляции", "#f59e0b")
            return
        try:
            width, height, pixels = _capture_window(self.video_hwnd)
            directory = BASE / "screenshots"
            directory.mkdir(parents=True, exist_ok=True)
            name = f"mirrorpad-{time.strftime('%Y%m%d-%H%M%S')}.png"
            _save_png(directory / name, width, height, pixels)
        except (OSError, ValueError) as exc:
            self._set_status(f"снимок не сохранён: {exc}", "#dc2626")
            return
        self._set_status(f"снимок сохранён: {name}", "#16a34a")
        self._log_event(f"Скриншот сохранён: {name}")

    def _copy_screenshot(self) -> None:
        """Кадр видео-окна в буфер обмена Windows (CF_DIB, без pip-зависимостей)."""
        if (self.video_hwnd is None
                or not user32.IsWindow(self.video_hwnd)):
            self._set_status("скриншот в буфер недоступен — нет трансляции",
                             "#f59e0b")
            return
        try:
            width, height, pixels = _capture_window(self.video_hwnd)
            dib = _make_dib(width, height, pixels)
        except (OSError, ValueError) as exc:
            self._set_status(f"скриншот не скопирован: {exc}", "#dc2626")
            return
        if not _set_clipboard_dib(dib):
            self._set_status("буфер обмена занят — повторите позже", "#dc2626")
            return
        self._set_status("скриншот в буфере обмена", "#16a34a")
        self._log_event("Скриншот скопирован в буфер обмена")

    def _toggle_freeze(self) -> None:
        if self.frozen:
            self._unfreeze()
            return
        if (self.video_hwnd is None
                or not user32.IsWindow(self.video_hwnd)):
            self._set_status("заморозка недоступна — нет трансляции",
                             "#f59e0b")
            return
        rect = wt.RECT()
        if not user32.GetWindowRect(self.video_hwnd, ctypes.byref(rect)):
            self._set_status("не удалось получить размеры окна", "#dc2626")
            return
        window = None
        try:
            width, height, pixels = _capture_window(self.video_hwnd)
            rgb = bytearray(width * height * 3)
            rgb[0::3] = pixels[2::4]
            rgb[1::3] = pixels[1::4]
            rgb[2::3] = pixels[0::4]
            ppm = f"P6\n{width} {height}\n255\n".encode() + rgb
            image = tk.PhotoImage(master=self.root, data=ppm, format="PPM")
            window = tk.Toplevel(self.root)
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            label = tk.Label(window, image=image, bg="black", bd=0, highlightthickness=0)
            label.pack(fill="both", expand=True)
            window.bind("<Button-1>", lambda _event: self._unfreeze())
            window.update_idletasks()
            overlay = user32.GetAncestor(window.winfo_id(), GA_ROOT)
            if not user32.SetWindowPos(overlay, HWND_TOPMOST, rect.left, rect.top,
                                       width, height, SWP_SHOWWINDOW):
                raise OSError("не удалось разместить окно заморозки")
            self._freeze_window = window
            self._freeze_image = image
            self._freeze_rect = (rect.left, rect.top, width, height)
            self.frozen = True
            self.btn_freeze.configure(text="Продолжить")
            self._log_event("Заморозка вкл")
        except (OSError, tk.TclError) as exc:
            if window is not None:
                window.destroy()
            self._set_status(f"заморозка не включена: {exc}", "#dc2626")

    def _unfreeze(self) -> None:
        window = self._freeze_window
        self._freeze_window = None
        self._freeze_rect = None
        self._freeze_image = None
        self.frozen = False
        self.btn_freeze.configure(text="Заморозить")
        if window is not None and window.winfo_exists():
            try:
                window.destroy()
            except tk.TclError:
                pass
            self._log_event("Заморозка выкл")

    def _update_frozen_window(self) -> None:
        if not self.frozen or self._freeze_window is None:
            return
        if (self.video_hwnd is None
                or not user32.IsWindow(self.video_hwnd)):
            self._unfreeze()
            return
        rect = wt.RECT()
        if not user32.GetWindowRect(self.video_hwnd, ctypes.byref(rect)):
            self._unfreeze()
            return
        bounds = (rect.left, rect.top, rect.right - rect.left,
                  rect.bottom - rect.top)
        if bounds == self._freeze_rect:
            return
        hwnd = user32.GetAncestor(self._freeze_window.winfo_id(), GA_ROOT)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, rect.left, rect.top,
                            rect.right - rect.left, rect.bottom - rect.top,
                            SWP_SHOWWINDOW)
        self._freeze_rect = bounds

    # ---------- ducking звука ----------

    def _duck_error(self, text: str) -> None:
        if not self._duck_error_logged:
            self._log_event(f"Ducking недоступен: {text}")
            self._duck_error_logged = True

    def _duck_on(self) -> None:
        if self._duck_active or self.settings["mode"] != "airplay":
            return
        com_initialized = False
        try:
            endpoint = _create_audio_endpoint_volume()
            com_initialized = True
            self._duck_endpoint = endpoint
            get_volume = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float))(_com_method(endpoint, 9))
            volume = ctypes.c_float()
            result = get_volume(endpoint, ctypes.byref(volume))
            if result != 0:
                raise OSError(f"чтение громкости: 0x{result & 0xFFFFFFFF:08X}")
            original = float(volume.value)
            if not 0.0 <= original <= 1.0:
                raise OSError("некорректная громкость устройства")
            set_volume = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_float,
                ctypes.c_void_p)(_com_method(endpoint, 7))
            result = set_volume(endpoint, ctypes.c_float(original * 0.2),
                                None)
            if result != 0:
                raise OSError(f"установка громкости: 0x{result & 0xFFFFFFFF:08X}")
            self._duck_original_volume = original
            self._duck_com_initialized = com_initialized
            self._duck_active = True
            self._duck_error_logged = False
        except (OSError, ValueError) as exc:
            _com_release(self._duck_endpoint)
            self._duck_endpoint = 0
            if com_initialized:
                ole32.CoUninitialize()
            self._duck_com_initialized = False
            self._duck_original_volume = None
            self._duck_error(str(exc))

    def _duck_off(self) -> None:
        if not self._duck_active:
            self._duck_original_volume = None
            return
        self._duck_active = False
        try:
            if (self._duck_endpoint
                    and self._duck_original_volume is not None):
                set_volume = ctypes.WINFUNCTYPE(
                    ctypes.c_long, ctypes.c_void_p, ctypes.c_float,
                    ctypes.c_void_p)(_com_method(self._duck_endpoint, 7))
                result = set_volume(self._duck_endpoint,
                                    ctypes.c_float(self._duck_original_volume),
                                    None)
                if result != 0:
                    raise OSError(
                        f"восстановление громкости: 0x{result & 0xFFFFFFFF:08X}")
        except (OSError, ValueError) as exc:
            self._duck_error(str(exc))
        finally:
            _com_release(self._duck_endpoint)
            self._duck_endpoint = 0
            if self._duck_com_initialized:
                ole32.CoUninitialize()
            self._duck_com_initialized = False
            self._duck_original_volume = None

    # ---------- аудиоустройство ----------

    def _audio_device_name(self, device_id: str) -> str:
        """Подпись устройства по ID для журнала (и наоборот — не нужна)."""
        if device_id and device_id in self._audio_device_ids:
            return self._audio_device_names[self._audio_device_ids.index(device_id)]
        return device_id or "системное по умолчанию"

    def _apply_audio_device(self, device_id: str) -> None:
        """Сменить дефолтное render-устройство; ошибки COM — в журнал, без падения."""
        if not device_id:
            # «Системное по умолчанию» через IPolicyConfig не возвращается —
            # устройство не трогаем (сброс — в Параметрах звука Windows).
            return
        name = self._audio_device_name(device_id)
        try:
            set_default_render_device(device_id)
            self._log_event(f"Аудиоустройство переключено на: {name}")
        except (OSError, ValueError) as exc:
            self._log_event(f"Смена аудиоустройства недоступна: {exc}")

    # ---------- журнал событий ----------

    def _log_event(self, text: str) -> None:
        """Запись в память (до 200 строк) и в файл; ошибки диска игнорируем."""
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        self.event_log.append(f"{stamp} | {text}")
        del self.event_log[:-EVENT_LOG_LIMIT]
        try:
            with open(self.event_log_file, "a", encoding="utf-8",
                      errors="replace") as handle:
                handle.write(f"{stamp} | {text}\n")
        except OSError:
            pass

    def _toggle_log_window(self) -> None:
        window = self._log_window
        if window is not None and window.winfo_exists():
            window.destroy()
            self._log_window = None
            return
        window = tk.Toplevel(self.root)
        self._log_window = window
        window.title("Журнал событий MirrorPad")
        window.geometry("640x360")
        view = scrolledtext.ScrolledText(window, wrap="none", state="disabled",
                                         font=("Consolas", 9))
        view.pack(fill="both", expand=True)
        view.insert("1.0", "\n".join(self.event_log) if self.event_log
                    else "Журнал пуст.")

        def close() -> None:
            self._log_window = None
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", close)

    # ---------- запуск / остановка ----------

    def _start(self) -> None:
        self._start_callback = None
        self._restarting = False
        if self._closing:
            return
        try:
            mode = self.settings["mode"]
            if mode == "usb":
                self._start_usb()
            elif mode == "android":
                self._start_android()
            else:
                self._start_airplay()
        except OSError as exc:
            self._report_start_error(exc)

    def _report_start_error(self, error: Exception) -> None:
        self._set_status("не удалось запустить трансляцию", "#dc2626")
        self._set_note(str(error))
        self._log_event(f"Ошибка запуска: {error}")

    def _start_airplay(self) -> None:
        if not ENGINE_EXE.is_file():
            raise FileNotFoundError(f"Не найден приёмник AirPlay: {ENGINE_EXE}")
        self._apply_audio_device(str(self.settings.get("audio_device", "")))
        write_arguments(self.settings)
        self.engine = ManagedProcess(
            [str(ENGINE_EXE)], cwd=ENGINE_DIR, creationflags=CREATE_NO_WINDOW)
        self.engine_started = time.monotonic()
        self._log_event("Приёмник AirPlay запущен")
        if not self.engine_failures:
            self._set_status("запуск приёмника…", "#f59e0b")

    def _start_usb(self) -> None:
        python = usb_python()
        if not python.is_file():
            raise FileNotFoundError(f"Не найден Python для USB: {python}")
        if not chrome_path():
            raise FileNotFoundError("Для просмотра USB-потока нужен Chrome или Edge.")
        self.usb_mount_attempts = 0
        self.usb_retry_at = 0.0
        self._launch_ddi_mount()

    def _launch_ddi_mount(self) -> None:
        self.usb_mount_attempts += 1
        self._set_status("монтирование Developer Disk Image…", "#f59e0b")
        with self.usb_log.open("w", encoding="utf-8") as log:
            self.usb_mount = ManagedProcess(
                [str(usb_python()), "-m", "pymobiledevice3", "mounter", "auto-mount"],
                cwd=BASE, stdout=log, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW)
        self.usb_deadline = time.monotonic() + USB_MOUNT_TIMEOUT

    def _launch_usb_stream(self) -> None:
        self._patch_usb_viewer()
        self.usb_port = loopback_port()
        self.usb_ready = False
        self._set_status("запуск USB-потока…", "#f59e0b")
        with self.usb_log.open("a", encoding="utf-8") as log:
            self.usb_proc = ManagedProcess(
                [str(usb_python()), "-m", "pymobiledevice3", "--reconnect",
                 "developer", "core-device", "display", "serve-web",
                 "--bind", "127.0.0.1", "--http-port", str(self.usb_port)],
                cwd=BASE, stdout=log, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW)
        self.usb_deadline = time.monotonic() + USB_START_TIMEOUT

    def _viewer_resource(self, name: str) -> Path:
        python = usb_python()
        root = python.parent if python == USB_PYTHON else python.parent.parent
        return root / "Lib" / "site-packages" / "pymobiledevice3" / "resources" / "serve_web" / name

    def _patch_usb_viewer(self) -> None:
        """Пропатчить ресурсы serve-web в usb-venv под MirrorPad.

        Файлы лежат в site-packages (gitignore) и переживут переустановку
        только через рантайм-патч. Идемпотентно (маркер в файле), при
        отсутствующих якорях — тихий пропуск конкретного патча с записью
        в журнал; USB-режим должен работать в любом случае.
        """
        self._patch_viewer_css()
        self._patch_viewer_js()

    def _patch_viewer_css(self) -> None:
        path = self._viewer_resource("viewer.css")
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self._log_event(f"Патч viewer.css пропущен: {exc}")
            return
        # Старый v1-блок дорисовывался в конец файла — срезаем до него.
        old_at = text.find(MIRRORPAD_OLD_MARKER)
        if old_at != -1:
            text = text[:old_at].rstrip() + "\n"
        changed = False
        corners_found = False
        for old, new in _CSS_CORNERS:
            if old in text:
                text = text.replace(old, new)
                corners_found = True
                changed = True
            elif new in text:
                corners_found = True  # уже применено раньше — это не ошибка
        if MIRRORPAD_PATCH_MARKER not in text:
            if not corners_found:
                self._log_event("Патч viewer.css: правила скругления углов "
                                "не найдены (другая версия serve-web) — пропущено")
            text += _CSS_APPEND
            changed = True
        if changed:
            try:
                write_atomic(path, text)
                self._log_event("viewer.css пропатчен (углы + чистый вид)")
            except OSError as exc:
                self._log_event(f"Патч viewer.css не записан: {exc}")

    def _patch_viewer_js(self) -> None:
        path = self._viewer_resource("viewer.js")
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self._log_event(f"Патч viewer.js пропущен: {exc}")
            return
        if MIRRORPAD_PATCH_MARKER in text:
            return  # уже применено
        # Старый v1-блок стоял прямо перед якорем — вырезаем его целиком.
        old_at = text.find("// " + MIRRORPAD_OLD_MARKER)
        if old_at != -1:
            anchor_at = text.find(_JS_ANCHOR, old_at)
            if anchor_at != -1:
                text = text[:old_at] + text[anchor_at:]
        if _JS_ANCHOR not in text:
            self._log_event("Патч viewer.js: якорь не найден (другая версия "
                            "serve-web) — пропущено")
            return
        text = text.replace(_JS_ANCHOR, _JS_APPEND + "\n" + _JS_ANCHOR, 1)
        try:
            write_atomic(path, text)
            self._log_event("viewer.js пропатчен (чистый вид + запись экрана)")
        except OSError as exc:
            self._log_event(f"Патч viewer.js не записан: {exc}")

    def _usb_http_ready(self) -> bool:
        connection = http.client.HTTPConnection("127.0.0.1", self.usb_port, timeout=0.15)
        try:
            connection.request("GET", "/")
            return connection.getresponse().status == 200
        except (OSError, http.client.HTTPException):
            return False
        finally:
            connection.close()

    def _open_usb_view(self) -> None:
        if not self.usb_ready or self.usb_proc is None or self.usb_proc.poll() is not None:
            return
        if self.usb_browser and self.usb_browser.poll() is None:
            hwnd = find_video_window(self.usb_browser.pid)
            if hwnd:
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetForegroundWindow(hwnd)
            return
        self._clear_process("usb_browser")
        browser = chrome_path()
        if not browser:
            raise FileNotFoundError("Для просмотра USB-потока нужен Chrome или Edge.")
        profile = Path(os.environ.get("LOCALAPPDATA", str(BASE))) / "MirrorPad" / "USBViewer"
        args = [browser, f"--app=http://127.0.0.1:{self.usb_port}/",
                f"--user-data-dir={profile}", "--no-first-run", "--new-window"]
        if self.settings["fullscreen"]:
            args.append("--start-fullscreen")
        self.usb_browser = ManagedProcess(args, cwd=Path(browser).parent)

    def _log_tail(self, path: Path, default: str) -> str:
        try:
            with path.open("rb") as handle:
                handle.seek(max(0, path.stat().st_size - 8192))
                lines = handle.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            return default
        errors = [line for line in lines if "error" in line.lower()]
        return (errors or [line for line in lines if line.strip()] or [default])[-1][:350]

    def _clear_process(self, name: str) -> None:
        if name == "usb_browser" and self.usb_view_hwnd:
            self._unbrand_window(self.usb_view_hwnd)
            self.usb_view_hwnd = None
        process = getattr(self, name)
        if process is not None:
            process.close()
            setattr(self, name, None)

    def _stop_all(self) -> None:
        self._unfreeze()
        self._duck_off()
        self._unbrand_window(self.video_hwnd)
        for name in ("engine", "usb_browser", "usb_proc", "usb_mount", "android",
                     "adb_query", "adb_server"):
            self._clear_process(name)
        if self.adb_output is not None:
            self.adb_output.close()
            self.adb_output = None
        self.usb_ready = False
        self.usb_retry_at = 0.0
        self.adb_ready = False
        self.android_failed = False
        self.android_devices = {}
        self.android_choices = ()
        self.android_size = None
        self.cb_android.configure(values=(), state="disabled")
        self.cb_android.set("Ожидание телефона")
        self._set_sleep_allowed(False)

    def _start_android(self) -> None:
        if not SCRCPY_EXE.is_file() or not ADB_EXE.is_file():
            raise FileNotFoundError(f"Не найдены scrcpy и ADB: {ANDROID_DIR}")
        self.adb_port = loopback_port()
        self.adb_env = {
            **os.environ,
            "ADB": str(ADB_EXE),
            "ADB_SERVER_SOCKET": f"tcp:127.0.0.1:{self.adb_port}",
            "ADB_MDNS_AUTO_CONNECT": "0",
            "SCRCPY_SERVER_PATH": str(ANDROID_DIR / "scrcpy-server"),
        }
        if ICON_PNG.is_file():
            self.adb_env["SCRCPY_ICON_PATH"] = str(ICON_PNG)
        self.adb_ready = False
        with self.android_log.open("w", encoding="utf-8") as log:
            self.adb_server = ManagedProcess(
                [str(ADB_EXE), "-L", f"tcp:{self.adb_port}", "server", "nodaemon"],
                env=self.adb_env, cwd=ANDROID_DIR, stdout=log,
                stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
        self.adb_deadline = time.monotonic() + 8.0
        self._set_status("запуск подключения Android…", "#f59e0b")

    def _query_android_devices(self) -> None:
        with tempfile.TemporaryFile() as output:
            query = ManagedProcess(
                [str(ADB_EXE), "devices", "-l"], env=self.adb_env, cwd=ANDROID_DIR,
                stdout=output, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
            try:
                self.adb_output = os.fdopen(os.dup(output.fileno()), "rb")
            except OSError:
                query.close()
                raise
        self.adb_query = query
        self.adb_deadline = time.monotonic() + 5.0

    def _select_android(self, _event=None) -> None:
        self.android_selected = self._selected_android_serial()
        self.android_failed = False
        self._clear_process("android")
        self._update_video(None)

    def _selected_android_serial(self) -> str:
        index = self.cb_android.current()
        return self.android_choices[index] if 0 <= index < len(self.android_choices) else ""

    def _android_connected(self, serial: str) -> bool:
        device = self.android_devices.get(serial)
        return device is not None and device.state == "device"

    def _launch_android(self, serial: str) -> None:
        args = [str(SCRCPY_EXE), "--serial", serial, "--no-control",
                "--window-title", self.android_title,
                "--video-codec", "h265" if self.settings["h265"] else "h264",
                "--max-fps", str(self.settings["fps"])]
        if not self.settings["audio"]:
            args.append("--no-audio")
        self.android_size = None
        self._next_android_size_check = 0.0
        with self.android_log.open("a", encoding="utf-8") as log:
            log.seek(0, os.SEEK_END)
            self._android_log_offset = log.tell()
            self.android = ManagedProcess(
                args, env=self.adb_env, cwd=ANDROID_DIR, stdout=log,
                stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
        self.android_deadline = time.monotonic() + 15.0
        self._set_status("запуск экрана Android…", "#f59e0b")

    def _apply_android_devices(self, devices: dict[str, AndroidDevice]) -> None:
        if devices != self.android_devices:
            selected = self._selected_android_serial() or self.android_selected
            self.android_devices = devices
            self.android_failed = False
            self.android_choices = tuple(devices)
            models = [device.model or "Android" for device in devices.values()]
            names = [
                f"{model} · {serial[-6:]}" if models.count(model) > 1 else model
                for serial, model in zip(devices, models)
            ]
            self.cb_android.configure(values=names, state="readonly" if devices else "disabled")
            if selected in devices:
                self.cb_android.current(self.android_choices.index(selected))
            else:
                self.cb_android.set("Выберите телефон" if devices else "Ожидание телефона")
            self._set_note("")
        selected = self._selected_android_serial()
        if not selected and len(devices) == 1:
            selected = next(iter(devices))
            self.cb_android.current(0)
        if self._android_connected(selected):
            if self.android is None and not self.android_failed:
                self._launch_android(selected)
            return
        self._clear_process("android")
        self._update_video(None)
        if not devices:
            text = "подключите Android-телефон по USB"
        elif not selected:
            text = "выберите телефон"
        elif devices[selected].state in ("unauthorized", "authorizing"):
            text = "подтвердите USB-отладку на телефоне"
        else:
            text = "устройство недоступно — переподключите кабель"
        self._set_status(text, "#f59e0b")

    def _read_android_size(self, now: float) -> None:
        if now < self._next_android_size_check:
            return
        self._next_android_size_check = now + 1.0
        try:
            with self.android_log.open("rb") as log:
                end = log.seek(0, os.SEEK_END)
                log.seek(max(self._android_log_offset, end - 8192))
                sizes = re.findall(rb"Texture: (\d{1,5})x(\d{1,5})", log.read())
        except OSError:
            return
        if sizes:
            width, height = map(int, sizes[-1])
            if width and height:
                self.android_size = width, height

    def apply_settings(self) -> None:
        self._apply_settings(self._collect_widgets())

    def _apply_settings(self, new: dict) -> None:
        old = self.settings
        self.settings = new
        self._update_note()
        self._sync_window_button()
        self._save_settings()
        mode = new["mode"]
        if new == old and not self._restarting:
            if ((mode == "airplay" and self.engine is None)
                    or (mode == "usb" and not any((self.usb_proc, self.usb_mount, self.usb_retry_at)))
                    or (mode == "android" and (self.adb_server is None or self.android_failed))):
                self._restart()
            return
        stream_keys = {
            "airplay": {"resolution", "fps", "h265", "audio", "low_latency"},
            "usb": set(),
            "android": {"fps", "h265", "audio"},
        }
        if new["mode"] != old["mode"] or any(new[k] != old[k] for k in stream_keys[mode]):
            self._restart()
            return
        if mode == "airplay" and new["audio_device"] != old["audio_device"]:
            self._apply_audio_device(new["audio_device"])
        if self.video_hwnd and user32.IsWindow(self.video_hwnd):
            if (new["fullscreen"], new["monitor"]) != (old["fullscreen"], old["monitor"]):
                self._apply_fullscreen_live(new)
            if new["ducking"] != old["ducking"]:
                if new["ducking"]:
                    self._duck_on()
                else:
                    self._duck_off()

    def _apply_fullscreen_live(self, settings: dict) -> None:
        """Применить fullscreen/monitor к уже показанному окну без рестарта."""
        if (self.video_hwnd is None
                or not user32.IsWindow(self.video_hwnd)):
            return
        self._place_video(self.video_hwnd)
        user32.SetForegroundWindow(self.video_hwnd)
        self.display_done = True
        if settings["fullscreen"]:
            self._hide_panel()
        else:
            self._restore_panel()

    def _restart(self) -> None:
        if self._start_callback is not None:
            self.root.after_cancel(self._start_callback)
        self._restarting = True
        self._stop_all()
        self._update_video(None)
        self.engine_failures = 0
        self.respawn_at = 0.0
        self._engine_dead_logged = False
        self._set_status("перезапуск…", "#f59e0b")
        self._start_callback = self.root.after(900, self._start)

    def apply_preset(self, name: str) -> None:
        if name in PRESETS:
            new = {**self.settings, **PRESETS[name]}
            self._sync_widgets(new)
            self._apply_settings(new)

    def _respawn_engine(self) -> None:
        now = time.monotonic()
        if not ENGINE_EXE.is_file():
            self._set_status("приёмник не найден", "#dc2626")
            return
        if self.engine_failures >= RESPAWN_MAX_ATTEMPTS:
            self._set_status("приёмник не восстановился", "#dc2626")
            self._set_note("Нажмите «Переподключить», чтобы попробовать снова.")
            return
        if now < self.respawn_at:
            return
        self.engine_failures += 1
        self.respawn_at = now + min(
            RESPAWN_DELAY * 2 ** (self.engine_failures - 1), RESPAWN_BACKOFF_CAP)
        try:
            self._start_airplay()
        except OSError as exc:
            self._report_start_error(exc)
        else:
            self._set_status(
                f"восстановление приёмника ({self.engine_failures}/{RESPAWN_MAX_ATTEMPTS})",
                "#f59e0b")

    def restart_receiver(self) -> None:
        self._restart()

    def show_video(self) -> None:
        mode = self.settings["mode"]
        if mode == "usb":
            try:
                self._open_usb_view()
            except OSError as exc:
                self._report_start_error(exc)
            return
        if mode == "android" and self.android is None:
            serial = self._selected_android_serial()
            if self._android_connected(serial):
                try:
                    self._launch_android(serial)
                    self.android_failed = False
                except OSError as exc:
                    self._report_start_error(exc)
            return
        if self.video_hwnd and user32.IsWindow(self.video_hwnd):
            if user32.IsIconic(self.video_hwnd):
                user32.ShowWindow(self.video_hwnd, SW_RESTORE)
            user32.SetForegroundWindow(self.video_hwnd)
            self.display_done = True

    def toggle_window_mode(self) -> None:
        """Переключение полноэкранный ↔ оконный без перезапуска потока."""
        if self.settings["mode"] == "usb":
            self._set_note("В окне Apple USB полноэкранный режим переключается клавишей F11.")
            return
        if self.video_hwnd and user32.IsWindow(self.video_hwnd):
            self.var_full.set(not self.settings["fullscreen"])

    def _sync_window_button(self) -> None:
        text = "В окно" if self.var_full.get() else "На весь экран"
        self.btn_window.configure(text=text)

    def _place_video(self, hwnd: int) -> None:
        aspect = None
        if self.settings["mode"] == "android":
            if self.android_size:
                width, height = self.android_size
                aspect = width / height
            else:
                client = wt.RECT()
                if user32.GetClientRect(hwnd, ctypes.byref(client)) and client.bottom:
                    aspect = client.right / client.bottom
        set_fullscreen(hwnd, self.settings["fullscreen"], self.settings["monitor"], aspect)

    # ---------- панель ----------

    def _hide_panel(self) -> None:
        if not self.panel_hidden:
            self.panel_hidden = True
            self.root.iconify()

    def _restore_panel(self) -> None:
        if self.panel_hidden:
            self.panel_hidden = False
            self.root.deiconify()
            self.root.lift()

    def _panel_hwnd(self) -> int:
        return user32.GetAncestor(self.root.winfo_id(), GA_ROOT)

    def _brand_window(self, hwnd: int | None) -> None:
        if hwnd and hwnd not in self._taskbar_failed:
            try:
                self._taskbar.apply(hwnd)
            except OSError as exc:
                self._taskbar_failed.add(hwnd)
                self._log_event(f"Группировка на панели задач недоступна: {exc}")

    def _unbrand_window(self, hwnd: int | None) -> None:
        self._taskbar_failed.discard(hwnd)
        self._taskbar.remove(hwnd)

    def _raise_panel(self) -> None:
        hwnd = self._panel_hwnd()
        user32.SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetForegroundWindow(hwnd)

    def _toggle_panel(self) -> None:
        if self.panel_hidden:
            if self.video_hwnd and user32.IsWindow(self.video_hwnd):
                user32.SetWindowPos(self.video_hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED)
            self._restore_panel()
            self._raise_panel()
        else:
            if self.video_hwnd and user32.IsWindow(self.video_hwnd):
                if self.settings["fullscreen"]:
                    self._place_video(self.video_hwnd)
                user32.SetForegroundWindow(self.video_hwnd)
            self._hide_panel()

    # ---------- энергосбережение и уведомления ----------

    def _set_sleep_allowed(self, allow: bool) -> None:
        """Запрет/разрешение сна Windows; идемпотентно (ES_CONTINUOUS)."""
        flags = (ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED
                 if allow else ES_CONTINUOUS)
        kernel32.SetThreadExecutionState(flags)

    def _show_toast(self, text: str) -> None:
        """Всплывающее уведомление в правом нижнем углу, исчезает через 4 с."""
        self._dismiss_toast()
        toast = tk.Toplevel(self.root)
        self._toast = toast
        toast.overrideredirect(True)
        toast.attributes("-topmost", True)
        toast.attributes("-alpha", 0.95)
        frame = tk.Frame(toast, bg="#111827", padx=16, pady=10)
        frame.pack()
        tk.Label(frame, text=text, bg="#111827", fg="#f9fafb",
                 font=("Segoe UI", 10)).pack()
        toast.update_idletasks()
        x = self.root.winfo_screenwidth() - toast.winfo_reqwidth() - 16
        y = self.root.winfo_screenheight() - toast.winfo_reqheight() - 16
        toast.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        toast.bind("<Button-1>", lambda _e: self._dismiss_toast(toast))
        toast.after(4000, lambda: self._dismiss_toast(toast))

    def _dismiss_toast(self, toast: tk.Toplevel | None = None) -> None:
        target = toast if toast is not None else self._toast
        if target is not None and self._toast is target:
            self._toast = None
            target.destroy()

    # ---------- цикл ----------

    def _tick_timer(self) -> None:
        """Таймер сессии: прошедшее время трансляции, обновление раз в секунду."""
        if self.session_start is not None:
            seconds = int(time.monotonic() - self.session_start)
            hours, rest = divmod(seconds, 3600)
            minutes, secs = divmod(rest, 60)
            text = (f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours
                    else f"{minutes:02d}:{secs:02d}")
            self.timer_label.configure(text=text)
            if not self.timer_label.winfo_manager():
                self.timer_label.pack(side="right", anchor="n", ipadx=8, ipady=3,
                                      before=self.status.master)
        else:
            self.timer_label.pack_forget()
        self.root.after(1000, self._tick_timer)

    def _poll(self) -> None:
        try:
            if self._hotkey_pressed(VK_M):
                self._toggle_panel()
            elif self._hotkey_pressed(VK_P):
                self._toggle_freeze()
            elif self._hotkey_pressed(VK_W) and not self.frozen:
                self.toggle_window_mode()
            self.poll_tick = getattr(self, "poll_tick", 0) + 1
            if self.poll_tick % 6 == 0:
                self._update()
        except Exception as exc:
            self._set_status(f"ошибка: {exc}", "#dc2626")
        self.root.after(100, self._poll)

    def _hotkey_pressed(self, vk: int) -> bool:
        ctrl = user32.GetAsyncKeyState(VK_CONTROL)
        alt = user32.GetAsyncKeyState(VK_MENU)
        key = user32.GetAsyncKeyState(vk)
        mods = (ctrl & 0x8000) and (alt & 0x8000)
        if (key & 0x8000 or key & 0x0001) and mods:
            if not self.hotkey_latch.get(vk):
                self.hotkey_latch[vk] = True
                return True
        else:
            self.hotkey_latch[vk] = False
        return False

    def _update(self) -> None:
        if self._restarting or self._closing:
            return
        self._brand_window(self._panel_hwnd())
        mode = self.settings["mode"]
        if mode == "usb":
            self._update_usb()
        elif mode == "android":
            self._update_android()
        else:
            self._update_airplay()

    def _update_airplay(self) -> None:
        if self.engine is None or self.engine.poll() is not None:
            if self.engine is not None:
                code = self.engine.poll()
                self._clear_process("engine")
                self._log_event(f"Приёмник AirPlay завершился (код {code})")
                self._engine_dead_logged = True
                self.respawn_at = max(self.respawn_at, time.monotonic() + RESPAWN_DELAY)
                self._set_status("приёмник остановился — перезапуск…", "#f59e0b")
            self._update_video(None)
            self._respawn_engine()
            return
        if time.monotonic() - self.engine_started >= RECEIVER_STABLE_TIME:
            if self._engine_dead_logged:
                self._log_event(f"Приёмник восстановлен (попытка {self.engine_failures})")
                self._engine_dead_logged = False
            self.engine_failures = 0
            self.respawn_at = 0.0
        if not self._update_video(find_video_window(self.engine.pid)):
            if not self.engine_failures:
                self._set_status("ожидание подключения AirPlay…", "#f59e0b")

    def _update_video(self, hwnd: int | None) -> bool:
        previous = self.video_hwnd
        if previous != hwnd:
            self._unbrand_window(previous)
        self.video_hwnd = hwnd
        for button in (self.btn_show, self.btn_screenshot, self.btn_copy,
                       self.btn_window, self.btn_freeze):
            button.configure(state="normal" if hwnd else "disabled")
        self._set_sleep_allowed(bool(hwnd))
        if hwnd:
            self._brand_window(hwnd)
            if hwnd != previous or not self.display_done:
                self.display_done = True
                self.session_start = time.monotonic()
                self._log_event("Началась трансляция")
                if self.settings["ducking"]:
                    self._duck_on()
                self._place_video(hwnd)
                user32.SetForegroundWindow(hwnd)
                self._show_toast("Началась трансляция")
                if self.settings["fullscreen"]:
                    self._hide_panel()
            else:
                self._update_frozen_window()
            self._set_status("идёт трансляция", "#16a34a")
            return True
        if previous:
            self._log_event("Трансляция завершилась")
            self._show_toast("Трансляция завершилась")
        self.display_done = False
        self.session_start = None
        self._unfreeze()
        self._duck_off()
        self._restore_panel()
        return False

    def _update_usb(self) -> None:
        now = time.monotonic()
        if self.usb_retry_at and now >= self.usb_retry_at:
            self.usb_retry_at = 0.0
            try:
                self._launch_ddi_mount()
            except OSError as exc:
                self._report_start_error(exc)
            return
        if self.usb_mount is not None:
            code = self.usb_mount.poll()
            if code is None and now < self.usb_deadline:
                return
            self._clear_process("usb_mount")
            if code == 0:
                try:
                    self._launch_usb_stream()
                except OSError as exc:
                    self._report_start_error(exc)
            elif self.usb_mount_attempts == 1:
                self.usb_retry_at = now + 2.0
                self._set_status("повтор монтирования Developer Disk Image…", "#f59e0b")
            else:
                details = self._log_tail(self.usb_log, "Проверьте Developer Mode и USB-подключение.")
                if code is None:
                    details = f"Истекло время монтирования. {details}"
                self._report_start_error(OSError(details))
            return
        if self.usb_proc is None:
            return
        if self.usb_proc.poll() is not None or (not self.usb_ready and now >= self.usb_deadline):
            self._clear_process("usb_proc")
            self._clear_process("usb_browser")
            self.usb_ready = False
            self.session_start = None
            self.btn_show.configure(state="disabled")
            self._set_sleep_allowed(False)
            self._report_start_error(OSError(self._log_tail(
                self.usb_log, "USB-поток недоступен. Подробности в usb-mode.log.")))
            return
        if not self.usb_ready:
            if not self._usb_http_ready():
                return
            self.usb_ready = True
            self._log_event("USB-сервер готов")
            self.btn_show.configure(state="normal")
            try:
                self._open_usb_view()
            except OSError as exc:
                self._report_start_error(exc)
                return
        active = self.usb_browser is not None and self.usb_browser.poll() is None
        if active:
            hwnd = find_video_window(self.usb_browser.pid)
            if hwnd != self.usb_view_hwnd:
                self._unbrand_window(self.usb_view_hwnd)
                self.usb_view_hwnd = hwnd
            self._brand_window(hwnd)
        elif self.usb_view_hwnd:
            self._unbrand_window(self.usb_view_hwnd)
            self.usb_view_hwnd = None
        self._set_sleep_allowed(active)
        self.session_start = (self.session_start or now) if active else None
        if active:
            self._set_status("USB-трансляция открыта", "#16a34a")
        else:
            self._set_status("USB-поток готов — нажмите «Показать окно»", "#f59e0b")

    def _update_android(self) -> None:
        if self.adb_server is None:
            return
        if self.adb_server.poll() is not None:
            self._stop_all()
            self._update_video(None)
            self._report_start_error(OSError(self._log_tail(self.android_log, "ADB завершился.")))
            return
        now = time.monotonic()
        if not self.adb_ready:
            try:
                with socket.create_connection(("127.0.0.1", self.adb_port), timeout=0.1):
                    self.adb_ready = True
            except OSError:
                if now >= self.adb_deadline:
                    self._clear_process("adb_server")
                    self._report_start_error(OSError("ADB не открыл локальный порт."))
                return
        try:
            if self.adb_query is None:
                self._query_android_devices()
            else:
                code = self.adb_query.poll()
                if code is not None or now >= self.adb_deadline:
                    self._clear_process("adb_query")
                    with self.adb_output as output:
                        output.seek(0)
                        devices = android_devices(output.read().decode("utf-8", errors="replace"))
                    self.adb_output = None
                    if code == 0:
                        self._apply_android_devices(devices)
            if self.android is not None:
                code = self.android.poll()
                hwnd = find_video_window(self.android.pid, self.android_title)
                if code is not None or (not hwnd and now >= self.android_deadline):
                    self._clear_process("android")
                    self._update_video(None)
                    self.android_failed = True
                    if self._android_connected(self._selected_android_serial()):
                        self.btn_show.configure(state="normal")
                    if code == 0:
                        self._set_status("окно Android закрыто", "#f59e0b")
                    else:
                        self._report_start_error(OSError(self._log_tail(
                            self.android_log, "Окно scrcpy не открылось.")))
                else:
                    self._read_android_size(now)
                    self._update_video(hwnd)
        except OSError as exc:
            self.android_failed = True
            self._report_start_error(exc)

    def quit(self) -> None:
        self._closing = True
        if self._start_callback is not None:
            self.root.after_cancel(self._start_callback)
            self._start_callback = None
        self._log_event("Выход")
        try:
            self._stop_all()
        finally:
            self._unbrand_window(self._panel_hwnd())
            self.root.destroy()
            self._taskbar.close()


def main() -> None:
    if not acquire_single_instance():
        activate_running_instance()
        sys.exit(0)
    shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    MirrorPad(root)
    root.mainloop()


if __name__ == "__main__":
    main()
