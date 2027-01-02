"""Verify the staged portable Windows release bundle in place."""
import hashlib
import os
import types
import unittest
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]


class ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = Path(os.environ.get('LANLOOM_TEST_EXE', str(ROOT / os.environ.get('LANLOOM_DELIVERY','deliver') / 'Lanloom Flow.exe')))
        cls.archive = CArchiveReader(str(cls.exe))
        cls.entries = cls.archive.toc
        cls.python_archive = cls.archive.open_embedded_archive('PYZ.pyz')

    def test_exe_is_valid_native_windows_pe(self):
        raw = self.exe.read_bytes()
        self.assertGreater(len(raw), 1_000_000)
        self.assertEqual(raw[:2], b'MZ')
        self.assertEqual(raw[256:260], b'PE\0\0')

    def test_exe_requests_administrator_via_windows_manifest(self):
        import pefile
        import xml.etree.ElementTree as ET
        with pefile.PE(str(self.exe), fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
            manifests = [lang.data.struct for kind in pe.DIRECTORY_ENTRY_RESOURCE.entries if kind.id == 24
                         for resource in kind.directory.entries if resource.id == 1
                         for lang in resource.directory.entries]
            self.assertTrue(manifests)
            for item in manifests:
                xml = ET.fromstring(pe.get_data(item.OffsetToData, item.Size).rstrip(b'\x00'))
                requested = xml.findall('.//{*}requestedExecutionLevel')
                self.assertEqual(len(requested), 1)
                self.assertEqual(requested[0].get('level'), 'requireAdministrator')
                self.assertEqual(requested[0].get('uiAccess'), 'false')
        self.assertIn('meshhost', self.python_archive.toc)

    def test_real_embedded_html_is_present_and_identical(self):
        entry = self.entries.get('web\\index.html')
        self.assertIsNotNone(entry, 'one-file bundle contains web/index.html')
        _, _, length, compression, _kind = entry
        original = (ROOT / 'web/index.html').read_bytes()
        self.assertEqual(length, len(original))
        self.assertEqual(compression, 1)
        packed = self.archive.extract('web\\index.html')
        self.assertEqual(hashlib.sha256(packed).digest(), hashlib.sha256(original).digest())

    def test_host_server_and_pointer_safe_windows_bindings_are_in_bundle(self):
        self.assertIn('host', self.python_archive.toc)
        self.assertIn('winforms', self.python_archive.toc)
        self.assertIn('clr', self.python_archive.toc)
        self.assertIn('launch_host', self.archive.toc)
        self.assertIn('web\\index.html', self.archive.toc)
        self.assertTrue(any(name.startswith('aiohttp') for name in self.python_archive.toc))
        self.assertTrue(any(name.startswith('pynput') for name in self.python_archive.toc))

    def test_bundle_contains_webview2_runtime_components_and_pythonnet_runtime(self):
        for entry in (
            'webview2\\Microsoft.Web.WebView2.Core.dll',
            'webview2\\Microsoft.Web.WebView2.WinForms.dll',
            'webview2\\WebView2Loader.dll',
            'pythonnet\\runtime\\Python.Runtime.dll',
        ):
            self.assertIn(entry, self.archive.toc, entry)

    def test_exe_bundles_embedded_window_events_without_external_browser(self):
        host_code = self.python_archive.extract('host')
        pending = [host_code]
        methods = {}
        names = set()
        while pending:
            code = pending.pop()
            if isinstance(code, types.CodeType):
                methods[code.co_name] = code
                names.update(code.co_names)
                pending.extend(item for item in code.co_consts if isinstance(item, types.CodeType))
        self.assertIn('EmbeddedWebView', names)
        self.assertIn('HostPowerGuard', names)
        self.assertNotIn('webbrowser', names)
        self.assertNotIn('OutputDebugStringW', names)
        self.assertIn('Navigate', methods['_on_init_completed'].co_names)
        self.assertIn('ProcessFailed', methods['_on_init_completed'].co_names)
        self.assertIn('_on_process_failed', methods)
        self.assertIn('NewWindowRequested', methods['_on_init_completed'].co_names)
        self.assertIn('NavigationStarting', methods['_on_init_completed'].co_names)
        self.assertIn('Cancel', methods['_on_navigation_starting'].co_names)
        wrappers = self.python_archive.extract('winforms')
        self.assertIn('SetThreadExecutionState', wrappers.co_names)

    def test_bundle_contains_android_apk_for_qr_install(self):
        entry = self.entries.get('apk\\Lanloom Flow Android.apk')
        self.assertIsNotNone(entry, 'one-file bundle contains the Android controller APK')
        _, _, length, compression, _kind = entry
        original = (ROOT / os.environ.get('LANLOOM_DELIVERY', 'deliver') / 'Lanloom Flow Android.apk').read_bytes()
        self.assertEqual(length, len(original))
        packed = self.archive.extract('apk\\Lanloom Flow Android.apk')
        self.assertEqual(hashlib.sha256(packed).digest(), hashlib.sha256(original).digest())
        self.assertTrue(any(name.startswith('qrcode') for name in self.python_archive.toc),
                        'qrcode module is bundled for the install QR')

    def test_bundle_contains_verified_update_identity_and_mesh_sidecar(self):
        for entry in ('mesh\\lanloom-node.exe', 'mesh\\NOTICE.txt', 'apk\\lanloom-android.json',
                      'update-trust.json'):
            self.assertIn(entry, self.archive.toc, entry)
        self.assertEqual(self.archive.extract('update-trust.json'),
                         (ROOT / 'android/update-trust.json').read_bytes())
        self.assertEqual(self.archive.extract('apk\\lanloom-android.json'),
                         (ROOT / os.environ.get('LANLOOM_DELIVERY', 'deliver') / 'lanloom-android.json').read_bytes())
        self.assertNotIn('ffmpeg\\ffmpeg.exe', self.archive.toc,
                         'public build does not redistribute FFmpeg')

    def test_build_output_has_exactly_a_hash_and_positive_size(self):
        self.assertTrue(hashlib.sha256(self.exe.read_bytes()).hexdigest())
        self.assertGreater(self.exe.stat().st_size, 1_000_000)


if __name__ == '__main__':
    unittest.main(verbosity=2)
