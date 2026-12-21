"""Settings and child-process ownership shared by the connection modes."""

import ctypes
import ctypes.wintypes as wt
import json
import os
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass


MODES = ("airplay", "usb", "android")


def normalize_settings(saved, defaults, resolution_count, fps_choices):
    settings = defaults.copy()
    if not isinstance(saved, dict):
        return settings
    for key, default in defaults.items():
        value = saved.get(key)
        if type(value) is type(default):
            settings[key] = value
    if settings["mode"] not in MODES:
        settings["mode"] = defaults["mode"]
    if not 0 <= settings["resolution"] < resolution_count:
        settings["resolution"] = defaults["resolution"]
    if str(settings["fps"]) not in fps_choices:
        settings["fps"] = defaults["fps"]
    if settings["monitor"] < 0:
        settings["monitor"] = defaults["monitor"]
    return settings


def write_atomic(path, text):
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(text)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            os.unlink(temporary_path)


def save_json(path, settings):
    write_atomic(path, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")


def loopback_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@dataclass(frozen=True)
class AndroidDevice:
    state: str
    model: str


def android_devices(output):
    """Parse ADB devices, omitting emulators and network transports."""
    devices = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 2:
            continue
        serial, state = fields[:2]
        if state not in {"device", "unauthorized", "offline", "authorizing",
                         "connecting", "bootloader", "recovery", "sideload", "no"}:
            continue
        if ":" in serial or serial.startswith("emulator-") or "._adb-" in serial:
            continue
        model = next((field[6:].replace("_", " ") for field in fields[2:]
                      if field.startswith("model:")), "")
        devices[serial] = AndroidDevice(state, model)
    return devices


def fit_viewport(width, height, aspect):
    """Fit a client area of the source's aspect ratio inside the given bounds."""
    if width / height > aspect:
        width = round(height * aspect)
    else:
        height = round(width / aspect)
    return max(1, width), max(1, height)


class _BasicJobLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_longlong),
        ("job_time", ctypes.c_longlong),
        ("flags", wt.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_process_limit", wt.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wt.DWORD),
        ("scheduling", wt.DWORD),
    ]


class _ExtendedJobLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicJobLimits),
        ("io_counters", ctypes.c_ulonglong * 6),
        ("memory_limits", ctypes.c_size_t * 4),
    ]


class _ThreadEntry(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("usage", wt.DWORD),
        ("thread_id", wt.DWORD),
        ("owner_pid", wt.DWORD),
        ("base_priority", wt.LONG),
        ("delta_priority", wt.LONG),
        ("flags", wt.DWORD),
    ]


class ManagedProcess:
    """Keep the Windows job open for the lifetime of a process and its children."""

    def __init__(self, args, **kwargs):
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
        self._kernel.CreateJobObjectW.restype = wt.HANDLE
        self._kernel.SetInformationJobObject.argtypes = [
            wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD
        ]
        self._kernel.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        self._kernel.CloseHandle.argtypes = [wt.HANDLE]
        self._job = self._kernel.CreateJobObjectW(None, None)
        if not self._job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedJobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        process = None
        try:
            if not self._kernel.SetInformationJobObject(
                self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            # CREATE_SUSPENDED prevents even fast helpers from spawning a child
            # before the process has been assigned to the job.
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x4
            bundle = getattr(sys, "_MEIPASS", None)
            self._kernel.SetDllDirectoryW.argtypes = [wt.LPCWSTR]
            if bundle and not self._kernel.SetDllDirectoryW(None):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                process = subprocess.Popen(args, **kwargs)
            finally:
                if bundle:
                    self._kernel.SetDllDirectoryW(bundle)
            if not self._kernel.AssignProcessToJobObject(self._job, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            self._resume_initial_thread(process.pid)
        except BaseException:
            self.close()
            if process is not None:
                process.kill()
                process.wait()
            raise
        self.process = process

    def _resume_initial_thread(self, pid):
        kernel = self._kernel
        kernel.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        kernel.CreateToolhelp32Snapshot.restype = wt.HANDLE
        kernel.Thread32First.argtypes = [wt.HANDLE, ctypes.POINTER(_ThreadEntry)]
        kernel.Thread32Next.argtypes = [wt.HANDLE, ctypes.POINTER(_ThreadEntry)]
        kernel.OpenThread.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenThread.restype = wt.HANDLE
        kernel.ResumeThread.argtypes = [wt.HANDLE]
        kernel.ResumeThread.restype = wt.DWORD
        snapshot = kernel.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = _ThreadEntry(ctypes.sizeof(_ThreadEntry))
            found = kernel.Thread32First(snapshot, ctypes.byref(entry))
            while found:
                if entry.owner_pid == pid:
                    thread = kernel.OpenThread(0x2, False, entry.thread_id)
                    if not thread:
                        raise ctypes.WinError(ctypes.get_last_error())
                    try:
                        if kernel.ResumeThread(thread) == 0xFFFFFFFF:
                            raise ctypes.WinError(ctypes.get_last_error())
                    finally:
                        kernel.CloseHandle(thread)
                    return
                entry.size = ctypes.sizeof(_ThreadEntry)
                found = kernel.Thread32Next(snapshot, ctypes.byref(entry))
            raise OSError(f"Initial thread not found for process {pid}")
        finally:
            kernel.CloseHandle(snapshot)

    @property
    def pid(self):
        return self.process.pid

    def poll(self):
        return self.process.poll()

    def close(self):
        if self._job:
            self._kernel.CloseHandle(self._job)
            self._job = None
