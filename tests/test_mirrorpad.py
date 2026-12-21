import ctypes
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from mirrorpad_runtime import AndroidDevice, ManagedProcess, android_devices, fit_viewport, save_json


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "MirrorPad requires Windows")
class MirrorPadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        loader = importlib.machinery.SourceFileLoader(
            "mirrorpad_test_subject", str(ROOT / "mirrorpad.pyw"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cls.app = importlib.util.module_from_spec(spec)
        loader.exec_module(cls.app)

    def test_settings_validate_values_before_generating_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            save_json(path, {
                "mode": "android", "fps": "60", "resolution": 99,
                "monitor": -1, "h265": "false", "audio": False,
            })
            with patch.object(self.app, "SETTINGS_FILE", path):
                settings = self.app.load_settings()
            self.assertEqual(settings["mode"], "android")
            for name in ("fps", "resolution", "monitor", "h265"):
                self.assertEqual(settings[name], self.app.DEFAULT_SETTINGS[name])
            self.assertFalse(settings["audio"])
            self.assertIn("-as 0", self.app.engine_arguments(settings))

    def test_atomic_save_preserves_previous_file_on_replace_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            save_json(path, {"fps": 30})
            previous = path.read_bytes()
            with patch("mirrorpad_runtime.os.replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    save_json(path, {"fps": 60})
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_fast_mode_changes_leave_only_one_pending_start(self):
        panel = self.app.MirrorPad.__new__(self.app.MirrorPad)
        panel.root = Mock()
        panel.root.after.side_effect = ("old", "new")
        panel._start_callback = None
        panel._set_status = Mock()
        panel._stop_all = Mock()
        panel._update_video = Mock()
        panel._restart()
        panel._restart()
        panel.root.after_cancel.assert_called_once_with("old")
        self.assertEqual(panel._start_callback, "new")

    def test_usb_opens_viewer_after_http_is_ready(self):
        panel = self.app.MirrorPad.__new__(self.app.MirrorPad)
        panel.usb_retry_at = 0
        panel.usb_mount = None
        panel.usb_proc = Mock()
        panel.usb_proc.poll.return_value = None
        panel.usb_browser = None
        panel.usb_view_hwnd = None
        panel.usb_ready = False
        panel.usb_deadline = time.monotonic() + 60
        panel.btn_show = Mock()
        panel.session_start = None
        panel._log_event = Mock()
        panel._set_sleep_allowed = Mock()
        panel._set_status = Mock()
        panel._open_usb_view = Mock()
        panel._usb_http_ready = Mock(side_effect=(False, True))
        panel._update_usb()
        panel._open_usb_view.assert_not_called()
        panel._update_usb()
        panel._open_usb_view.assert_called_once_with()

    def test_airplay_only_clears_backoff_after_stable_runtime(self):
        panel = self.app.MirrorPad.__new__(self.app.MirrorPad)
        panel.engine = Mock()
        panel.engine.poll.return_value = None
        panel.engine_started = 100
        panel.engine_failures = 3
        panel.respawn_at = 130
        panel._engine_dead_logged = True
        panel._update_video = Mock(return_value=False)
        panel._log_event = Mock()
        panel._set_status = Mock()
        with patch.object(self.app, "find_video_window", return_value=None):
            with patch.object(self.app.time, "monotonic", return_value=101):
                panel._update_airplay()
            self.assertEqual(panel.engine_failures, 3)
            with patch.object(self.app.time, "monotonic", return_value=130):
                panel._update_airplay()
        self.assertEqual(panel.engine_failures, 0)

    def test_hotkey_requires_ctrl_and_alt(self):
        panel = self.app.MirrorPad.__new__(self.app.MirrorPad)
        panel.hotkey_latch = {}
        keys = {self.app.VK_CONTROL: 0x8000, self.app.VK_M: 0x8000}
        with patch.object(self.app.user32, "GetAsyncKeyState",
                          side_effect=lambda vk: keys.get(vk, 0)):
            self.assertFalse(panel._hotkey_pressed(self.app.VK_M))
            keys[self.app.VK_MENU] = 0x8000
            self.assertTrue(panel._hotkey_pressed(self.app.VK_M))
            self.assertFalse(panel._hotkey_pressed(self.app.VK_M))

    def test_external_window_uses_mirrorpad_taskbar_identity(self):
        source = (
            "import ctypes, tkinter; "
            "root=tkinter.Tk(); root.geometry('+18000+18000'); root.update(); "
            "print(ctypes.windll.user32.GetAncestor(root.winfo_id(), 2), flush=True); "
            "root.after(10000, root.destroy); root.mainloop()"
        )
        child = subprocess.Popen([sys.executable, "-c", source],
                                 stdout=subprocess.PIPE, text=True)
        branding = self.app.TaskbarBranding()
        hwnd = None
        try:
            with child.stdout as output:
                hwnd = int(output.readline())
            branding.apply(hwnd)
            self.assertGreaterEqual(self.app.ole32.CoInitializeEx(None, 2), 0)
            store = ctypes.c_void_p()
            try:
                iid = self.app._guid(self.app.IID_PROPERTY_STORE)
                self.assertEqual(self.app.shell32.SHGetPropertyStoreForWindow(
                    hwnd, ctypes.byref(iid), ctypes.byref(store)), 0)
                key = self.app.PROPERTYKEY(self.app._guid(self.app.APP_USER_MODEL_KEY),
                                           self.app.APP_USER_MODEL_ID_PID)
                value = self.app.PROPVARIANT()
                get_value = ctypes.WINFUNCTYPE(
                    ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(self.app.PROPERTYKEY),
                    ctypes.POINTER(self.app.PROPVARIANT))(self.app._com_method(store.value, 5))
                self.assertEqual(get_value(store, ctypes.byref(key), ctypes.byref(value)), 0)
                try:
                    self.assertEqual(value.vt, self.app.VT_LPWSTR)
                    self.assertEqual(ctypes.wstring_at(value.value), self.app.APP_USER_MODEL_ID)
                finally:
                    self.app.ole32.PropVariantClear(ctypes.byref(value))
            finally:
                self.app._com_release(store.value)
                self.app.ole32.CoUninitialize()
        finally:
            branding.remove(hwnd)
            child.terminate()
            child.wait(timeout=3)
            branding.close()

    def test_closing_job_cleans_up_descendants_and_keeps_unrelated_process(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
        parent = None
        child_handle = None
        try:
            code = ("import subprocess,sys,time; "
                    "child=subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); "
                    "print(child.pid, flush=True); time.sleep(20)")
            parent = ManagedProcess(
                [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
            with parent.process.stdout as output:
                child = int(output.readline())
            child_handle = kernel.OpenProcess(0x00100000, False, child)
            self.assertTrue(child_handle)
            parent.close()
            self.assertEqual(kernel.WaitForSingleObject(child_handle, 3000), 0)
            parent.process.wait(timeout=3)
            self.assertIsNone(unrelated.poll())
        finally:
            if parent:
                parent.close()
                parent.process.wait(timeout=3)
            unrelated.terminate()
            unrelated.wait(timeout=3)
            if child_handle:
                kernel.CloseHandle(child_handle)


class AndroidDeviceTest(unittest.TestCase):
    def test_adb_usb_device_states(self):
        output = ("List of devices attached\n"
                  "Phone1\tdevice usb:4-2 model:Pixel\n"
                  "Phone2\tunauthorized usb:4-3\n"
                  "192.168.1.12:5555 device\n"
                  "adb-foo._adb-tls-connect._tcp. device\n"
                  "emulator-5554 device\n")
        self.assertEqual(android_devices(output), {
            "Phone1": AndroidDevice("device", "Pixel"),
            "Phone2": AndroidDevice("unauthorized", ""),
        })

    def test_portrait_and_landscape_fit_within_the_work_area(self):
        self.assertEqual(fit_viewport(1000, 800, 1272 / 2768), (368, 800))
        self.assertEqual(fit_viewport(1000, 800, 16 / 9), (1000, 562))


if __name__ == "__main__":
    unittest.main()
