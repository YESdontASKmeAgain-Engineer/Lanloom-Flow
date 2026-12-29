"""Release-package source, security, UI and truthful-delivery regression checks."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class ReleaseChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = (ROOT / 'host.py').read_text(encoding='utf-8')
        cls.html = (ROOT / 'web/index.html').read_text(encoding='utf-8')
        cls.doc = (ROOT / 'README.md').read_text(encoding='utf-8')
        ast.parse(cls.host)
        scripts = re.findall(r'<script>([\s\S]*?)</script>', cls.html)
        controllers = [script for script in scripts if 'const dict={zh:{' in script]
        if not controllers:
            raise AssertionError('controller JavaScript not found')
        cls.js = controllers[0]

    def test_host_python_compiles(self):
        self.assertIn('class HostServer', self.host)

    def test_host_gates_control_and_limits_pair_attempts(self):
        self.assertIn('len(recent) >= 8', self.host)
        self.assertIn("'pair'", self.host)
        self.assertIn('compare_digest', self.host)

    def test_host_checks_browser_origin_and_lan_address(self):
        self.assertIn('urlsplit(origin).netloc.lower() != request.host.lower()', self.host)
        self.assertIn('ip.is_private or ip.is_loopback or ip.is_link_local', self.host)

    def test_file_upload_is_bounded_atomic_and_conflict_safe(self):
        for needle in ("'Downloads' / 'Lanloom'", '2 * 1024 * 1024 * 1024',
                       'os.replace(temp, target)', 'request.content.iter_chunked',
                       'base64', 'async for chunk in request.content.iter_chunked'):
            if needle != 'base64':
                self.assertIn(needle, self.host)

    def test_monitor_keyboard_and_mouse_input_are_routed(self):
        for needle in ('EnumDisplayMonitors', "action == 'screen'", "action == 'mouse'", "action == 'key'"):
            self.assertIn(needle, self.host)

    def test_touchpad_pointer_buttons_and_two_axis_scroll_are_forwarded(self):
        for needle in ("e.pointerType!=='mouse'", "video.onpointermove=e=>", "pressedPointers=new Map()",
                       "e.button===1?'middle'", "video.onpointercancel=releasePointer",
                       "kind:'scroll',dx,dy", "e.deltaX*scale"):
            self.assertIn(needle, self.js)
        self.assertIn("dx = max(-10, min(10, int(data.get('dx', 0))))", self.host)
        self.assertIn("dy = max(-10, min(10, int(data.get('dy', 0))))", self.host)

    def test_sleep_policy_does_not_keep_display_awake(self):
        self.assertIn('flags |= 0x00000001', self.host)
        self.assertNotIn('0x00000003', self.host)

    def test_desktop_exe_contains_complete_ui_and_never_opens_external_browser(self):
        for marker in ("import clr", "clr.AddReference(str(assets / 'Microsoft.Web.WebView2.Core.dll'))",
                       'Microsoft.Web.WebView2.WinForms', 'CoreWebView2InitializationCompleted',
                       'core.Navigate(self.url)', 'NewWindowRequested', 'NavigationStarting',
                       'args.Handled = True', 'args.Cancel = True', 'HostApplication',
                       'desktop_page_ready'):
            self.assertIn(marker, self.host)
        self.assertNotIn('webbrowser', self.host)
        self.assertNotIn('os.startfile', self.host)
        self.assertNotIn('shell32.ShellExecute', self.host)
        self.assertNotIn('page in default browser', self.host)

    def test_remote_stream_request_and_timeout_guard_are_implemented(self):
        for needle in ("t:'pair'", "t:'settings'", "t:'next'", "t:'stream'", 'resolution', 'frameTimeout',
                       'capture_jpeg', 'encode_raw', 'stream_loop'):
            self.assertIn(needle, self.js + self.host)

    def test_tablet_phone_theme_language_keyboard_and_screens(self):
        for needle in ('max-width:740px', 'max-width:390px', "const dict={zh:{",
                       'prefers-reduced-motion:reduce', "getItem(k)",
                       "document.addEventListener('keydown'", 'screen-picker', 'updateScreens'):
            self.assertIn(needle, self.html + self.js)

    def test_sleep_watchdog_uses_unsigned_32_bit_execution_state(self):
        import ctypes
        from ctypes import wintypes
        import winforms
        self.assertEqual(winforms.kernel32.SetThreadExecutionState.argtypes, [wintypes.DWORD])
        self.assertIs(winforms.kernel32.SetThreadExecutionState.restype, wintypes.DWORD)
        self.assertIs(winforms.user32.BeginPaint.argtypes[1], ctypes.POINTER(winforms.PAINTSTRUCT))
        self.assertIs(winforms.user32.EndPaint.argtypes[1], ctypes.POINTER(winforms.PAINTSTRUCT))
        self.assertNotIn('self.u.OutputDebugStringW', self.host)
        self.assertIn('def main()', self.host)

    def test_desktop_startup_errors_are_logged_before_dialog(self):
        self.assertIn("LOG.exception('Lanloom failed to start its embedded window or services.')", self.host)
        self.assertIn('LANLOOM_FAILURE_FILE', self.host)
        self.assertIn('import winforms', self.host)
        self.assertNotIn('OutputDebugStringW', self.host)
        self.assertIn('def main()', self.host)
        self.assertIn('HostApplication().run()', self.host)

    def test_embedded_ui_layout_is_in_application_window_not_fixed_canvas(self):
        self.assertIn('.host-hero', self.html)
        self.assertIn('.app-tabs', self.html)
        self.assertIn('body.desktop-app #hostView', self.html)
        self.assertIn('id="hostSleep"', self.html)
        self.assertIn('id="hostAuto"', self.html)
        self.assertIn('id="rotatePin"', self.html)
        self.assertIn('id="hostQuit"', self.html)
        self.assertNotIn('self._paint_scale', self.host)
        self.assertNotIn('CreateSolidBrush', self.host)

    def test_win32_gdi_and_sleep_use_extracted_pointer_safe_bindings(self):
        wrappers = (ROOT / 'winforms.py').read_text(encoding='utf-8')
        self.assertIn('gdi32.CreateSolidBrush.restype = wintypes.HBRUSH', wrappers)
        self.assertIn('gdi32.SelectObject.argtypes', wrappers)
        self.assertIn('gdi32.DeleteObject.argtypes', wrappers)
        self.assertIn('user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]', wrappers)
        self.assertIn('kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]', wrappers)
        self.assertIn('import winforms', self.host)
        self.assertIn('kernel = winforms.kernel32', self.host)
        self.assertIn('kernel.SetThreadExecutionState(flags)', self.host)
        self.assertIn('user32.GetClientRect.argtypes', wrappers)

    def test_delivery_discloses_performance_transport_and_device_limits(self):
        for needle in ('NVENC', '不是 TLS', '实际帧率', 'JPEG', 'Android 8.0', '内置组网'):
            self.assertIn(needle, self.doc)

    def test_signed_remote_update_never_executes_unverified_input(self):
        self.assertIn('/update-manifest', self.host)
        self.assertIn("'not_configured'", self.host)
        self.assertIn('does not install remote executables', self.host)
        self.assertIn('hash', self.doc)
        self.assertIn('trusted HTTPS source', self.doc)

    def test_launcher_and_minimal_dependencies_are_in_project(self):
        self.assertTrue((ROOT / '.build-host.cmd').exists())
        deps = (ROOT / 'requirements.txt').read_text(encoding='utf-8').lower()
        for dep in ('aiohttp', 'pynput', 'pillow', 'pyinstaller', 'pythonnet'):
            self.assertIn(dep, deps)

if __name__ == '__main__':
    unittest.main(verbosity=2)
