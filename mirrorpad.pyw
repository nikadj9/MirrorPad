"""MirrorPad — дублирование экрана iPad на ПК.

Запускает встроенный приёмник, следит за подключением iPad и разворачивает
окно с картинкой на весь экран. Качество (разрешение, кадры/с, H.265),
звук и способ подключения (Wi-Fi / USB-кабель) настраиваются в панели.
"""

import ctypes
import ctypes.wintypes as wt
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

APP_TITLE = "MirrorPad — экран iPad на ПК"
MUTEX_NAME = "MirrorPad.SingleInstance"

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32
ole32 = ctypes.windll.ole32

CREATE_NO_WINDOW = 0x08000000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
SW_RESTORE = 9
SW_MAXIMIZE = 3
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
GWL_STYLE = -16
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
USB_PORT = 8099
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
# PKEY_Device_FriendlyName (functiondiscoverykeys_devpkey.h) — дружественное имя устройства.
PKEY_DEVICE_FRIENDLY_NAME = "a45c254e-df1c-4efd-8020-67d146a850e0"
PKEY_DEVICE_FRIENDLY_NAME_PID = 14


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = base_dir()
ENGINE_DIR = BASE / "engine"
ENGINE_EXE = ENGINE_DIR / "uxplay-windows.exe"
ENGINE_MAIN = "uxplay-windows.exe"
USB_PYTHON = BASE / "usb-venv" / "Scripts" / "python.exe"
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

kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE, wt.DWORD, ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD)]
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.SetThreadExecutionState.restype = wt.DWORD
kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
user32.ShowWindow.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]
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
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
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


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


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
    ]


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


def _process_path(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _all_pids() -> list[int]:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    pids = []
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pids.append(entry.th32ProcessID)
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return pids


def processes_from(folder: Path) -> list[tuple[int, str]]:
    root = str(folder).lower() + os.sep
    found = []
    for pid in _all_pids():
        path = _process_path(pid)
        if path and path.lower().startswith(root):
            found.append((pid, path))
    return found


def engine_processes() -> list[tuple[int, str]]:
    return processes_from(ENGINE_DIR)


def engine_main_alive() -> bool:
    return any(Path(p).name.lower() == ENGINE_MAIN for _, p in engine_processes())


def kill(pids) -> None:
    for pid in pids:
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if handle:
            kernel32.TerminateProcess(handle, 1)
            kernel32.CloseHandle(handle)


def stop_engine() -> None:
    kill(pid for pid, _ in engine_processes())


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


def find_video_window() -> int | None:
    engine_pids = {pid for pid, _ in engine_processes()}
    for hwnd, pid, _ in visible_windows():
        if pid in engine_pids:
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


def set_fullscreen(hwnd: int, on: bool, monitor_index: int = 0) -> None:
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
    if on and monitor_index > 0:
        monitors = _monitor_rects()
        if 0 < monitor_index <= len(monitors):
            screen = monitors[monitor_index - 1][0]

    if on:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, screen.left, screen.top,
                            screen.right - screen.left,
                            screen.bottom - screen.top,
                            SWP_FRAMECHANGED | SWP_SHOWWINDOW)
        return

    # Снимаем maximize до смены размеров, иначе окно вернётся в развёрнутый вид.
    user32.ShowWindow(hwnd, SW_RESTORE)
    width = int((area.right - area.left) * 0.66)
    height = width * 3 // 4
    max_height = int((area.bottom - area.top) * 0.85)
    if height > max_height:
        height = max_height
        width = height * 4 // 3
    left = area.left + (area.right - area.left - width) // 2
    top = area.top + (area.bottom - area.top - height) // 2
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, left, top, width, height,
                        SWP_FRAMECHANGED | SWP_SHOWWINDOW)


def load_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for key in DEFAULT_SETTINGS:
                if key in saved:
                    data[key] = saved[key]
    except (OSError, ValueError):
        pass
    return data


def save_settings(data: dict) -> None:
    try:
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
    except OSError:
        pass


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
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(engine_arguments(settings) + "\n",
                        encoding="utf-8")
    except OSError:
        pass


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
        self.usb_proc: subprocess.Popen | None = None
        self.usb_browser: subprocess.Popen | None = None
        self.usb_log = BASE / "usb-mode.log"
        self.engine_failures = 0
        self.respawn_at = 0.0
        self._restarting: bool = False
        self._toast: tk.Toplevel | None = None
        self.event_log: list[str] = []
        self.event_log_file = BASE / "mirrorpad-events.log"
        self._log_window: tk.Toplevel | None = None
        self._engine_seen_alive = False
        self._engine_dead_logged = False
        self.frozen = False
        self._freeze_window: tk.Toplevel | None = None
        self._freeze_rect: tuple[int, int, int, int] | None = None
        self._duck_active = False
        self._duck_com_initialized = False
        self._duck_original_volume: float | None = None
        self._duck_endpoint = 0
        self._duck_error_logged = False
        self._loading_settings = False
        self.session_start: float | None = None
        # USB-монтирование: флаг «идёт worker» + счётчик поколений для отбрасывания
        # устаревших колбэков после перезапуска/остановки потока.
        self._usb_mounting = False
        self._usb_gen = 0

        root.title(APP_TITLE)
        root.resizable(False, False)
        root.configure(bg="#f3f4f6")
        root.protocol("WM_DELETE_WINDOW", self.quit)
        # Иконка окна и таскбара; в frozen-режиме BASE — папка exe, где
        # build-скрипт кладёт mirrorpad.ico рядом. Отсутствует — молча пропускаем.
        try:
            root.iconbitmap(str(BASE / "mirrorpad.ico"))
        except Exception:
            pass

        self._build_ui()
        self._sync_widgets()
        self._start()

        self.root.after(300, self._poll)
        self.root.after(1000, self._tick_timer)
        self._log_event("Панель запущена")

    # ---------- интерфейс ----------

    def _build_ui(self) -> None:
        title = tk.Label(self.root, text="MirrorPad", bg="#f3f4f6",
                         fg="#111827", font=("Segoe UI", 12, "bold"))
        title.pack(anchor="w", padx=18, pady=(12, 0))

        header = tk.Frame(self.root, bg="#f3f4f6")
        header.pack(fill="x", padx=18, pady=(2, 2))
        self.dot = tk.Canvas(header, width=14, height=14, bg="#f3f4f6",
                             highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(2, 2, 12, 12, fill="#f59e0b", outline="")
        tk.Label(header, text="  Статус:", bg="#f3f4f6", fg="#374151",
                 font=("Segoe UI", 10)).pack(side="left")
        self.status = tk.Label(header, text="запуск…", bg="#f3f4f6",
                               fg="#111827", font=("Segoe UI", 10, "bold"))
        self.status.pack(side="left")
        # Таймер сессии: прошедшее время трансляции, пусто без трансляции.
        self.timer_label = tk.Label(header, text="", bg="#f3f4f6",
                                    fg="#6b7280", font=("Segoe UI", 10))
        self.timer_label.pack(side="right")

        self.hint = tk.Label(
            self.root, bg="#f3f4f6", fg="#4b5563", justify="left", anchor="w",
            font=("Segoe UI", 9),
            text=(
                "1. На iPad: Пункт управления → «Повтор экрана».\n"
                f"2. Выберите «{socket.gethostname()}».\n"
                "iPad и ПК должны быть в одной сети.\n"
                "Ctrl+Alt+M — панель, Ctrl+Alt+W — окно/полный экран,\n"
                "Ctrl+Alt+P — заморозить / продолжить трансляцию."
            ),
        )
        self.hint.pack(fill="x", padx=18, pady=(6, 0))

        presets = tk.Frame(self.root, bg="#f3f4f6")
        presets.pack(fill="x", padx=18, pady=(8, 0))
        tk.Label(presets, text="Пресеты:", bg="#f3f4f6", fg="#374151",
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 6))
        for name in PRESETS:
            ttk.Button(presets, text=name,
                       command=lambda n=name: self.apply_preset(n)
                       ).pack(side="left", padx=(0, 6))

        box = tk.LabelFrame(self.root, text=" Настройки ", bg="#f3f4f6",
                            fg="#374151", font=("Segoe UI", 9),
                            bd=1, relief="groove")
        box.pack(fill="x", padx=14, pady=(10, 0))
        grid = tk.Frame(box, bg="#f3f4f6")
        grid.pack(fill="x", padx=10, pady=8)
        grid.columnconfigure(1, weight=1)

        def label(row: int, text: str) -> None:
            tk.Label(grid, text=text, bg="#f3f4f6", fg="#374151",
                     font=("Segoe UI", 9)).grid(row=row, column=0, sticky="w",
                                                pady=2, padx=(0, 10))

        label(0, "Разрешение")
        self.cb_res = ttk.Combobox(grid, state="readonly", width=30,
                                   values=[r[0] for r in RESOLUTIONS])
        self.cb_res.grid(row=0, column=1, sticky="w", pady=2)
        self.cb_res.bind("<<ComboboxSelected>>", self._on_setting_changed)

        label(1, "Кадры в секунду")
        self.cb_fps = ttk.Combobox(grid, state="readonly", width=8,
                                   values=FPS_CHOICES)
        self.cb_fps.grid(row=1, column=1, sticky="w", pady=2)
        self.cb_fps.bind("<<ComboboxSelected>>", self._on_setting_changed)

        label(2, "Подключение")
        self.cb_mode = ttk.Combobox(
            grid, state="readonly", width=30,
            values=["Wi-Fi (AirPlay)", "USB-кабель (Developer Mode)"])
        self.cb_mode.grid(row=2, column=1, sticky="w", pady=2)
        self.cb_mode.bind("<<ComboboxSelected>>", self._on_setting_changed)

        label(3, "Монитор")
        self.monitor_options = ["Авто — ближайший"] + [
            text for _, text in monitor_list()]
        self.cb_monitor = ttk.Combobox(grid, state="readonly", width=30,
                                       values=self.monitor_options)
        self.cb_monitor.grid(row=3, column=1, sticky="w", pady=2)
        self.cb_monitor.bind("<<ComboboxSelected>>", self._on_setting_changed)

        label(4, "Аудиоустройство")
        audio_devices = render_devices()
        self._audio_device_names = ["Системное по умолчанию"] + [
            name for name, _ in audio_devices]
        self._audio_device_ids = [""] + [device_id for _, device_id in audio_devices]
        self.cb_audio = ttk.Combobox(grid, state="readonly", width=30,
                                     values=self._audio_device_names)
        self.cb_audio.grid(row=4, column=1, sticky="w", pady=2)
        self.cb_audio.bind("<<ComboboxSelected>>", self._on_setting_changed)

        self.var_h265 = tk.BooleanVar()
        self.var_audio = tk.BooleanVar()
        self.var_full = tk.BooleanVar()
        self.var_lowlat = tk.BooleanVar()
        self.var_ducking = tk.BooleanVar()
        self.var_h265.trace_add("write", lambda *_: self._on_setting_changed())
        self.var_audio.trace_add("write", lambda *_: self._on_setting_changed())
        self.var_full.trace_add("write", lambda *_: self._on_setting_changed())
        self.var_lowlat.trace_add("write", lambda *_: self._on_setting_changed())
        self.var_ducking.trace_add("write", lambda *_: self._on_setting_changed())
        checks = tk.Frame(grid, bg="#f3f4f6")
        checks.grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Checkbutton(checks, text="H.265 (лучше картинка при том же битрейте)",
                        variable=self.var_h265).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(checks, text="Звук iPad", variable=self.var_audio
                        ).grid(row=0, column=1, sticky="w", padx=(14, 0))
        ttk.Checkbutton(checks, text="На весь экран", variable=self.var_full
                        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        ttk.Checkbutton(checks, text="Низкая задержка (без синхронизации A/V)",
                        variable=self.var_lowlat
                        ).grid(row=1, column=1, sticky="w", padx=(14, 0), pady=(2, 0))
        ttk.Checkbutton(checks,
                        text="Приглушать системный звук при трансляции",
                        variable=self.var_ducking).grid(row=2, column=0,
                                                        columnspan=2,
                                                        sticky="w", pady=(2, 0))

        self.note = tk.Label(box, text="", bg="#f3f4f6", fg="#b45309",
                             font=("Segoe UI", 8), justify="left", wraplength=400)
        self.note.pack(fill="x", padx=12, pady=(0, 6))

        # Два ряда: сверху действия с трансляцией, снизу сервисные кнопки.
        buttons = tk.Frame(self.root, bg="#f3f4f6")
        buttons.pack(fill="x", padx=18, pady=(10, 12))
        actions = tk.Frame(buttons, bg="#f3f4f6")
        actions.pack(fill="x")
        service = tk.Frame(buttons, bg="#f3f4f6")
        service.pack(fill="x", pady=(8, 0))
        self.btn_show = ttk.Button(actions, text="Показать окно",
                                   command=self.show_video, state="disabled")
        self.btn_show.pack(side="left")
        self.btn_screenshot = ttk.Button(actions, text="Снимок",
                                         command=self._screenshot,
                                         state="disabled")
        self.btn_screenshot.pack(side="left", padx=(8, 0))
        self.btn_copy = ttk.Button(actions, text="Скриншот в буфер",
                                   command=self._copy_screenshot,
                                   state="disabled")
        self.btn_copy.pack(side="left", padx=(8, 0))
        self.btn_window = ttk.Button(actions, text="Режим окна",
                                     command=self.toggle_window_mode,
                                     state="disabled")
        self.btn_window.pack(side="left", padx=(8, 0))
        self.btn_freeze = ttk.Button(actions, text="Заморозить",
                                     command=self._toggle_freeze,
                                     state="disabled")
        self.btn_freeze.pack(side="left", padx=(8, 0))
        self.btn_apply = ttk.Button(service, text="Применить",
                                    command=self.apply_settings)
        self.btn_apply.pack(side="left")
        self.var_autostart = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(service, text="Автозапуск с Windows",
                        variable=self.var_autostart,
                        command=self._toggle_autostart).pack(side="left",
                                                             padx=(14, 0))
        ttk.Button(service, text="Журнал",
                   command=self._toggle_log_window).pack(side="left", padx=8)
        ttk.Button(service, text="Выход",
                   command=self.quit).pack(side="right")

    def _sync_widgets(self) -> None:
        # Программная установка значений не должна запускать авто-применение.
        self._loading_settings = True
        try:
            s = self.settings
            self.cb_res.current(max(0, min(s["resolution"], len(RESOLUTIONS) - 1)))
            self.cb_fps.set(str(s["fps"]) if str(s["fps"]) in FPS_CHOICES else "60")
            self.cb_mode.current(1 if s["mode"] == "usb" else 0)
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
        """Изменение виджета пользователем: подсказки + мгновенное применение."""
        self._update_note()
        self._on_setting_change()

    def _on_setting_change(self) -> None:
        """Сохранить settings.json и применить изменение сразу (без кнопки)."""
        if self._loading_settings:
            return
        self.apply_settings()

    def _collect_widgets(self) -> dict:
        return {
            "mode": "usb" if self.cb_mode.current() == 1 else "airplay",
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
        s = self._collect_widgets()
        _, width, height = RESOLUTIONS[s["resolution"]]
        text = ""
        if width * height > 1920 * 1080 and not s["h265"]:
            text = "Больше 1080p лучше работает с включённым H.265."
        elif s["mode"] == "usb":
            text = ("USB-режим требует Developer Mode на iPad и установленного "
                    "pymobiledevice3 в папке usb-venv. Developer Mode нельзя "
                    "включить, пока на iPad установлен код-пароль.")
        elif s["fps"] >= 120:
            text = "120 кадров/с поддерживают только iPad Pro — остальные отдадут 60."
        self.note.configure(text=text)

    def _set_status(self, text: str, color: str) -> None:
        self.status.configure(text=text)
        self.dot.itemconfigure(self.dot_id, fill=color)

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
            name = f"ipad-{time.strftime('%Y%m%d-%H%M%S')}.png"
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
        try:
            window = tk.Toplevel(self.root)
            self._freeze_window = window
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            window.configure(bg="black")
            window.geometry(f"{rect.right - rect.left}x{rect.bottom - rect.top}"
                            f"+{rect.left}+{rect.top}")
            label = tk.Label(window, text="Экран на паузе — Ctrl+Alt+P или клик — продолжить",
                             bg="black", fg="white", font=("Segoe UI", 14))
            label.place(relx=0.5, rely=0.5, anchor="center")
            window.bind("<Button-1>", lambda _event: self._unfreeze())
            label.bind("<Button-1>", lambda _event: self._unfreeze())
            self._freeze_rect = (rect.left, rect.top, rect.right - rect.left,
                                 rect.bottom - rect.top)
            self.frozen = True
            self.btn_freeze.configure(text="Продолжить")
            self._log_event("Заморозка вкл")
        except tk.TclError as exc:
            self._freeze_window = None
            self._freeze_rect = None
            self._set_status(f"заморозка не включена: {exc}", "#dc2626")

    def _unfreeze(self) -> None:
        window = self._freeze_window
        self._freeze_window = None
        self._freeze_rect = None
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
        try:
            self.video_hwnd = None
            self.display_done = False
            if self.settings["mode"] == "usb":
                self._start_usb()
            else:
                self._start_airplay()
        finally:
            self._restarting = False

    def _start_airplay(self) -> None:
        if not ENGINE_EXE.exists():
            self._set_status("приёмник не найден", "#dc2626")
            messagebox.showerror(APP_TITLE,
                                 f"Не найден файл приёмника:\n{ENGINE_EXE}\n\n"
                                 "Папка engine должна лежать рядом с MirrorPad.")
            return
        self._apply_audio_device(str(self.settings.get("audio_device", "")))
        write_arguments(self.settings)
        if not engine_main_alive():
            subprocess.Popen([str(ENGINE_EXE)], cwd=str(ENGINE_DIR),
                             creationflags=CREATE_NO_WINDOW, close_fds=True)
            self._log_event("Airplay-приёмник запущен")
            self._set_status("запуск приёмника…", "#f59e0b")
        else:
            self._set_status("ожидание iPad…", "#f59e0b")

    def _start_usb(self) -> None:
        if not USB_PYTHON.exists():
            self._set_status("USB-режим недоступен", "#dc2626")
            self.note.configure(
                text="Для USB-режима нужен pymobiledevice3: "
                     f"положите окружение в {USB_PYTHON.parent.parent}.")
            return
        if not chrome_path():
            self._set_status("не найден браузер", "#dc2626")
            self.note.configure(text="Для USB-режима нужен Chrome или Edge.")
            return
        # На iPadOS 17+ без смонтированного DDI serve-web падает с ошибкой
        # «does not offer the com.apple.coredisplay.displayservice service».
        # Монтируем образ в фоне (первая попытка часто обрывает туннель —
        # при провале делаем один повтор), UI не блокируем.
        # Новый поколения: отложенные колбэки старого worker'а отбрасываются.
        self._usb_gen += 1
        self._usb_mounting = True
        self._set_status("монтирую Developer Disk Image…", "#f59e0b")
        threading.Thread(target=self._mount_ddi_worker, daemon=True).start()

    def _mount_ddi_worker(self) -> None:
        """Фоновый поток: auto-mount DDI, при провале — один повтор."""
        gen = self._usb_gen
        result = None
        for attempt in (1, 2):
            try:
                result = subprocess.run(
                    [str(USB_PYTHON), "-m", "pymobiledevice3",
                     "mounter", "auto-mount"],
                    cwd=str(BASE), capture_output=True, timeout=180,
                    creationflags=CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.root.after(0, lambda g=gen, e=exc: self._ddi_failed(g, str(e)))
                return
            if result.returncode == 0:
                # Образ мог быть смонтирован ранее — auto-mount тогда
                # отрабатывает быстро с кодом 0, это не ошибка.
                self.root.after(0, lambda g=gen: self._finish_ddi_mount(g))
                return
            if attempt == 1:
                time.sleep(2.0)
        output = ((result.stdout or b"") + (result.stderr or b"")).decode(
            "utf-8", errors="replace")
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        error = lines[-1] if lines else "pymobiledevice3 mounter auto-mount"
        self.root.after(0, lambda g=gen: self._ddi_failed(g, error))

    def _finish_ddi_mount(self, gen: int) -> None:
        """Успех монтирования в UI-потоке; устаревший worker — тихо выходим."""
        if gen != self._usb_gen:
            return
        self._launch_usb_stream()

    def _ddi_failed(self, gen: int, error: str) -> None:
        """Провал монтирования в UI-потоке; устаревший worker — тихо выходим."""
        if gen != self._usb_gen:
            return
        self._usb_mounting = False
        self._set_status("не удалось примонтировать Developer Disk Image",
                         "#dc2626")
        self.note.configure(text=error[:400])
        self._log_event(f"Монтирование DDI не удалось: {error}")

    def _launch_usb_stream(self) -> None:
        """Запуск serve-web после успешного монтирования DDI (вызывается в UI-потоке)."""
        if self.usb_proc is not None and self.usb_proc.poll() is None:
            return  # поток уже жив — второй Popen не нужен
        self._usb_mounting = False
        self._patch_usb_viewer()
        self._set_status("запуск USB-потока…", "#f59e0b")
        log = open(self.usb_log, "w", encoding="utf-8", errors="replace")
        self.usb_proc = subprocess.Popen(
            [str(USB_PYTHON), "-m", "pymobiledevice3", "--reconnect",
             "developer", "core-device", "display", "serve-web",
             "--http-port", str(USB_PORT)],
            cwd=str(BASE), creationflags=CREATE_NO_WINDOW,
            stdout=log, stderr=subprocess.STDOUT)
        self._log_event("USB-поток запущен")
        self.session_start = time.monotonic()
        self.root.after(2500, self._open_usb_view)

    def _viewer_resource(self, name: str) -> Path:
        """Путь к ресурсу serve-web от USB_PYTHON — работает в любом окружении."""
        return (USB_PYTHON.parent.parent / "Lib" / "site-packages"
                / "pymobiledevice3" / "resources" / "serve_web" / name)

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
                path.write_text(text, encoding="utf-8")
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
            path.write_text(text, encoding="utf-8")
            self._log_event("viewer.js пропатчен (чистый вид + запись экрана)")
        except OSError as exc:
            self._log_event(f"Патч viewer.js не записан: {exc}")

    def _open_usb_view(self) -> None:
        if self.usb_proc is None or self.usb_proc.poll() is not None:
            self._set_status("USB-поток не запустился", "#dc2626")
            self.note.configure(text=self._usb_error())
            return
        self.usb_browser = subprocess.Popen(
            [chrome_path(), f"--app=http://127.0.0.1:{USB_PORT}/",
             "--start-fullscreen", "--new-window"])
        self._set_status("USB-поток запущен", "#16a34a")

    def _usb_error(self) -> str:
        try:
            text = self.usb_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "USB-поток завершился. Подробности в usb-mode.log."
        lines = [ln for ln in text.splitlines() if "ERROR" in ln or "Error" in ln]
        return (lines[-1][:400] if lines else
                "USB-поток завершился. Подробности в usb-mode.log.")

    def _stop_all(self) -> None:
        self._unfreeze()
        self._duck_off()
        stop_engine()
        # Новое поколение: отложенные колбэки старого DDI-worker'а отбрасываются,
        # иначе его root.after мог запустить serve-web поверх нового цикла.
        self._usb_gen += 1
        self._usb_mounting = False
        if self.usb_proc and self.usb_proc.poll() is None:
            kill([self.usb_proc.pid] + [p for p, _ in processes_from(USB_PYTHON.parent.parent)])
        if self.usb_browser and self.usb_browser.poll() is None:
            self.usb_browser.terminate()
        self.usb_proc = None
        self.usb_browser = None
        self._set_sleep_allowed(False)

    def apply_settings(self) -> None:
        new = self._collect_widgets()
        old = self.settings
        self.settings = new
        save_settings(new)
        self._update_note()
        self._sync_window_button()
        if self.engine_failures >= RESPAWN_MAX_ATTEMPTS:
            # «Применить» всегда оживляет приёмник после 5 неудачных попыток,
            # даже если настройки не менялись.
            self.engine_failures = 0
            self.respawn_at = 0.0
            self._restart()
            return
        if new == old:
            # «Применить» без изменений: повторяем запуск USB-потока, если он
            # не жив и монтирование DDI не идёт (README обещает повтор после
            # ошибки монтирования). Режим уже usb, настройки не меняются —
            # каскада с авто-применением нет.
            if (self.settings["mode"] == "usb" and self.usb_proc is None
                    and not self._usb_mounting):
                self._start_usb()
            return
        # audio_device — не стрим-ключ приёмника: применяется live через
        # IPolicyConfig без рестарта.
        stream_keys = set(new) - {"fullscreen", "monitor", "ducking",
                                  "audio_device"}
        if any(new[k] != old[k] for k in stream_keys):
            self._restart()
        else:
            if new["audio_device"] != old["audio_device"]:
                self._apply_audio_device(new["audio_device"])
            if ((new["fullscreen"] != old["fullscreen"]
                 or new["monitor"] != old["monitor"])
                    and self.video_hwnd and user32.IsWindow(self.video_hwnd)):
                self._apply_fullscreen_live(new)
            if (new["ducking"] != old["ducking"] and self.display_done
                    and self.video_hwnd and user32.IsWindow(self.video_hwnd)):
                if new["ducking"]:
                    self._duck_on()
                else:
                    self._duck_off()

    def _apply_fullscreen_live(self, settings: dict) -> None:
        """Применить fullscreen/monitor к уже показанному окну без рестарта."""
        if (self.video_hwnd is None
                or not user32.IsWindow(self.video_hwnd)):
            return
        set_fullscreen(self.video_hwnd, settings["fullscreen"],
                       settings["monitor"])
        user32.SetForegroundWindow(self.video_hwnd)
        self.display_done = True
        if not self.panel_hidden:
            self._hide_panel()

    def _restart(self) -> None:
        self._restarting = True
        self.video_hwnd = None
        self.display_done = False
        self.session_start = None
        self.engine_failures = 0
        self.respawn_at = 0.0
        self._engine_seen_alive = False
        self._engine_dead_logged = False
        self._restore_panel()
        self.btn_show.configure(state="disabled")
        self.btn_screenshot.configure(state="disabled")
        self.btn_copy.configure(state="disabled")
        self.btn_freeze.configure(state="disabled")
        self._set_status("перезапуск…", "#f59e0b")
        self._stop_all()
        self.root.after(900, self._start)

    def apply_preset(self, name: str) -> None:
        """Пресет одним кликом: мердж с текущими настройками, mode не трогаем."""
        preset = PRESETS.get(name)
        if preset is None:
            return
        old = self.settings
        new = dict(old)
        new.update(preset)
        self.settings = new
        self._sync_widgets()
        save_settings(new)
        if self.engine_failures >= RESPAWN_MAX_ATTEMPTS:
            self.engine_failures = 0
            self.respawn_at = 0.0
            self._restart()
            return
        stream_keys = set(new) - {"fullscreen", "monitor", "ducking",
                                  "audio_device"}
        if any(new[k] != old[k] for k in stream_keys):
            self._restart()
        elif ((new["fullscreen"] != old["fullscreen"]
               or new["monitor"] != old["monitor"])
              and self.video_hwnd and user32.IsWindow(self.video_hwnd)):
            self._apply_fullscreen_live(new)
            self._set_status(f"пресет: {name}", "#16a34a")
        else:
            self._set_status(f"пресет: {name}", "#16a34a")

    def _respawn_engine(self) -> None:
        """Авто-перезапуск приёмника с задержкой и backoff (только airplay)."""
        now = time.monotonic()
        if self.engine_failures >= RESPAWN_MAX_ATTEMPTS:
            self._set_status("приёмник не восстанавливается — нажмите «Применить»",
                             "#dc2626")
            return
        if not ENGINE_EXE.exists():
            self._set_status("приёмник не найден", "#dc2626")
            return
        if now < self.respawn_at:
            self._set_status("приёмник упал — перезапуск…", "#f59e0b")
            return
        self.engine_failures += 1
        if self.engine_failures >= RESPAWN_MAX_ATTEMPTS:
            self._log_event("Приёмник не восстанавливается — нужен ручной рестарт")
        delay = min(RESPAWN_DELAY * 2 ** (self.engine_failures - 1),
                    RESPAWN_BACKOFF_CAP)
        self.respawn_at = now + delay
        # Сначала запуск (он ставит свой статус), затем жёлтый статус падения,
        # чтобы он остался видимым на этом тике.
        self._start_airplay()
        self._set_status(
            f"приёмник упал — перезапуск, попытка "
            f"{self.engine_failures}/{RESPAWN_MAX_ATTEMPTS}", "#f59e0b")

    def restart_receiver(self) -> None:
        self._restart()

    def show_video(self) -> None:
        if self.settings["mode"] == "usb":
            if self.usb_browser and self.usb_browser.poll() is None:
                return
            self._open_usb_view()
            return
        if self.video_hwnd and user32.IsWindow(self.video_hwnd):
            set_fullscreen(self.video_hwnd, self.settings["fullscreen"],
                           self.settings["monitor"])
            user32.SetForegroundWindow(self.video_hwnd)
            self.display_done = True

    def toggle_window_mode(self) -> None:
        """Переключение полноэкранный ↔ оконный без перезапуска потока."""
        if self.settings["mode"] == "usb":
            self.note.configure(
                text="В USB-режиме окно браузера — переключите F11 в нём.")
            return
        self.settings["fullscreen"] = not self.settings["fullscreen"]
        self.var_full.set(self.settings["fullscreen"])
        save_settings(self.settings)
        if self.video_hwnd and user32.IsWindow(self.video_hwnd):
            set_fullscreen(self.video_hwnd, self.settings["fullscreen"],
                           self.settings["monitor"])
            user32.SetForegroundWindow(self.video_hwnd)
        self.display_done = True
        if not self.panel_hidden:
            self._hide_panel()
        self._sync_window_button()

    def _sync_window_button(self) -> None:
        text = ("Вернуть полный экран" if not self.settings["fullscreen"]
                else "Режим окна")
        self.btn_window.configure(text=text)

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
                set_fullscreen(self.video_hwnd, self.settings["fullscreen"],
                           self.settings["monitor"])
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
        else:
            self.timer_label.configure(text="")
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
        mods = ((ctrl | alt) & 0x8000) or ((ctrl | alt) & 0x0001)
        if (key & 0x8000 or key & 0x0001) and mods:
            if not self.hotkey_latch.get(vk):
                self.hotkey_latch[vk] = True
                return True
        else:
            self.hotkey_latch[vk] = False
        return False

    def _update(self) -> None:
        if self.settings["mode"] == "usb":
            self._update_usb()
            return

        if self._restarting:
            # Окно рестарта (до root.after(900, _start)): статус уже «перезапуск…»,
            # логику смерти приёмника не обрабатываем.
            return

        if not engine_main_alive():
            if self._engine_seen_alive and not self._engine_dead_logged:
                self._log_event("Приёмник упал")
                self._engine_dead_logged = True
            self._engine_seen_alive = False
            self.video_hwnd = None
            self.display_done = False
            self.session_start = None
            self._unfreeze()
            self._duck_off()
            self.btn_show.configure(state="disabled")
            self.btn_screenshot.configure(state="disabled")
            self.btn_copy.configure(state="disabled")
            self.btn_freeze.configure(state="disabled")
            self._restore_panel()
            self._set_sleep_allowed(False)
            self._respawn_engine()
            return

        attempts = self.engine_failures
        if self._engine_dead_logged:
            self._log_event(
                f"Приёмник восстановлен (попытка {max(attempts, 1)})")
            self._engine_dead_logged = False
        self._engine_seen_alive = True
        self.engine_failures = 0
        self.respawn_at = 0.0
        prev_hwnd = self.video_hwnd
        hwnd = find_video_window()
        self.video_hwnd = hwnd
        if hwnd:
            self._set_sleep_allowed(True)
            if self.session_start is None:
                self.session_start = time.monotonic()
            self._set_status("iPad подключён — идёт трансляция", "#16a34a")
            self.btn_show.configure(state="normal")
            self.btn_screenshot.configure(state="normal")
            self.btn_copy.configure(state="normal")
            self.btn_window.configure(state="normal")
            self.btn_freeze.configure(state="normal")
            if not self.display_done:
                self.display_done = True
                self._log_event("iPad подключён — идёт трансляция")
                if self.settings["ducking"]:
                    self._duck_on()
                set_fullscreen(hwnd, self.settings["fullscreen"],
                               self.settings["monitor"])
                user32.SetForegroundWindow(hwnd)
                # Тост показываем до iconify: минимизация панели не должна
                # уводить с экрана owned-окно уведомления.
                self._show_toast("iPad подключён — идёт трансляция")
                if self.settings["fullscreen"]:
                    self._hide_panel()
            else:
                self._update_frozen_window()
        else:
            if prev_hwnd:
                self._log_event("iPad отключён")
            self._set_sleep_allowed(False)
            self.display_done = False
            self.session_start = None
            self._unfreeze()
            self._duck_off()
            self.btn_show.configure(state="disabled")
            self.btn_screenshot.configure(state="disabled")
            self.btn_copy.configure(state="disabled")
            self.btn_window.configure(state="disabled")
            self.btn_freeze.configure(state="disabled")
            self._restore_panel()
            self._set_status("ожидание iPad…", "#f59e0b")

    def _update_usb(self) -> None:
        if self.usb_proc is None or self.usb_proc.poll() is not None:
            self._set_sleep_allowed(False)
            self.session_start = None
            self.btn_show.configure(state="disabled")
            self.btn_screenshot.configure(state="disabled")
            self.btn_copy.configure(state="disabled")
            self.btn_freeze.configure(state="disabled")
            if self.usb_proc is not None:
                # Статус «завершился» — только если поток реально был запущен и умер;
                # при usb_proc is None (ещё монтируется DDI и т.п.) не трогаем текущий статус.
                self._set_status("USB-поток завершился", "#dc2626")
                self._log_event("USB-поток завершился")
                self.note.configure(text=self._usb_error())
                self.usb_proc = None
            return
        self._set_sleep_allowed(True)
        self.btn_show.configure(state="normal")
        self.btn_screenshot.configure(state="disabled")
        self.btn_copy.configure(state="disabled")
        self.btn_freeze.configure(state="disabled")
        if self.usb_browser is None or self.usb_browser.poll() is not None:
            self._set_status("USB-поток готов — нажмите «Показать окно»", "#f59e0b")
        else:
            self._set_status("USB-поток — идёт трансляция", "#16a34a")

    def quit(self) -> None:
        self._log_event("Выход")
        try:
            self._unfreeze()
            self._duck_off()
            self._stop_all()
        finally:
            self.root.destroy()


def main() -> None:
    if not acquire_single_instance():
        activate_running_instance()
        sys.exit(0)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    MirrorPad(root)
    root.mainloop()


if __name__ == "__main__":
    main()
