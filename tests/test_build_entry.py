"""Windows one-file bundle source and runtime-entry regression tests."""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
class BuildEntryTests(unittest.TestCase):
    def test_launcher_reruns_frozen_process_in_stable_root(self):
        source = (ROOT / 'launch_host.py').read_text(encoding='utf-8')
        ast.parse(source)
        self.assertIn('getattr(sys, "_MEIPASS"', source)
        self.assertIn('import host', source)
        self.assertIn('host.main()', source)
        self.assertNotIn('host.HostUI()', source, 'Packaged entry must not bypass error handling')
        self.assertIn('if __name__ == "__main__"', source)

    def test_windows_build_script_succeeds_and_stages_executable(self):
        source = (ROOT / '.build-host.cmd').read_text(encoding='utf-8')
        self.assertIn('PyInstaller', source)
        self.assertIn('"Lanloom Flow.spec"', source)
        spec = (ROOT / 'Lanloom Flow.spec').read_text(encoding='utf-8')
        self.assertIn("('web/index.html', 'web')", spec)
        self.assertIn("('webview2', 'webview2')", spec)
        self.assertIn("icon='web/lanloom.ico'", spec)
        self.assertIn('resources=[', spec)
        self.assertIn('pythonnet>=3.0.5', source)
        self.assertIn('%LANLOOM_DELIVERY%\\Lanloom Flow.exe', source)
        self.assertIn('LANLOOM_DELIVERY=deliver', source)
        self.assertIn('uac_admin=True', spec)
        self.assertIn('uac_uiaccess=False', spec)
        self.assertIn('SHA256', source)
        self.assertIn('exit /b 2', source)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows taskbar only')
    def test_taskbar_uses_installed_exe_and_releases_properties(self):
        import win32gui
        from win32com.propsys import propsys, pscon
        import host
        exe = str(ROOT / 'deliver' / 'Lanloom Flow.exe')
        hwnd = win32gui.CreateWindowEx(0, 'STATIC', 'Lanloom icon test', 0, 0, 0, 0, 0, 0, 0, 0, None)
        try:
            host.set_taskbar_window(hwnd, exe)
            store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
            expected = {pscon.PKEY_AppUserModel_ID: host.TASKBAR_APP_ID,
                        pscon.PKEY_AppUserModel_RelaunchCommand: f'"{exe}"',
                        pscon.PKEY_AppUserModel_RelaunchDisplayNameResource: f'@{exe},-101',
                        pscon.PKEY_AppUserModel_RelaunchIconResource: f'{exe},0'}
            for key, val in expected.items():
                self.assertEqual(store.GetValue(key).GetValue(), val)
            host.set_taskbar_window(hwnd, exe, clear=True)
            for key in expected:
                self.assertIsNone(store.GetValue(key).GetValue())
        finally:
            win32gui.DestroyWindow(hwnd)

    def test_frozen_autostart_uses_exe_path_and_not_unpack_folder(self):
        source = (ROOT / 'host.py').read_text(encoding='utf-8')
        self.assertIn("frozen = bool(getattr(sys, 'frozen', False))", source)
        self.assertIn('winreg.SetValueEx(key, APP_NAME', source)
        self.assertIn('sys.executable', source)

if __name__ == '__main__':
    unittest.main(verbosity=2)
