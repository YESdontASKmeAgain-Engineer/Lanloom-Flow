"""Guards for the delivered native Android controller APK and its sources."""
from __future__ import annotations

import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import os
APK = ROOT / os.environ.get('LANLOOM_DELIVERY', 'deliver') / 'Lanloom Flow Android.apk'
SRC = ROOT / 'android' / 'app' / 'src' / 'main'
JAVA = SRC / 'java' / 'com' / 'lanloom' / 'flow'


class AndroidArtifactTests(unittest.TestCase):
    def test_apk_contains_manifest_dex_resources_and_signature(self):
        self.assertTrue(APK.is_file(), 'delivered Android APK exists')
        data = APK.read_bytes()
        self.assertGreater(len(data), 60_000)
        self.assertIn(b'APK Sig Block 42', data, 'APK Signing Block present (v2/v3)')
        with zipfile.ZipFile(APK) as apk:
            names = set(apk.namelist())
            for required in ('AndroidManifest.xml', 'classes.dex', 'resources.arsc',
                             'lib/arm64-v8a/liblanloom.so', 'assets/mesh-NOTICE.txt'):
                self.assertIn(required, names)
            dex = apk.read('classes.dex')
        for marker in (b'Lcom/lanloom/flow/MainActivity;', b'Lcom/lanloom/flow/LanClient;',
                       b'Lcom/lanloom/flow/RemoteView;', b'Lcom/lanloom/flow/ImeEditText;',
                       b'Lcom/lanloom/flow/MeshService;', b'Lcom/lanloom/flow/Mesh;', b'Lcom/lanloom/flow/FlowPanel;'):
            self.assertIn(marker, dex, f'dex contains {marker.decode()}')

    def test_manifest_requests_lan_internet_and_allows_private_http(self):
        manifest = (SRC / 'AndroidManifest.xml').read_text(encoding='utf-8')
        self.assertIn('android.permission.INTERNET', manifest)
        self.assertIn('android:usesCleartextTraffic="true"', manifest)
        self.assertIn('android:name=".MainActivity"', manifest)

    def test_controller_speaks_same_protocol_as_windows_host(self):
        client = (JAVA / 'LanClient.java').read_text(encoding='utf-8')
        for marker in ('GET /ws HTTP/1.1', 'Sec-WebSocket-Key', '"pair"', '\\"next\\"', '"settings"',
                       '"screen"', '"mouse"', '"key"', '"repeat_text"', 'POST /file HTTP/1.1',
                       'X-Lanloom-Pin', 'X-Filename', '0x9', '0xA'):
            self.assertIn(marker, client, f'protocol marker: {marker}')
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        for marker in ('btnLeft', 'btnRight', 'ACTION_OPEN_DOCUMENT',
                       'typeText', 'dispatchKeyEvent', 'showSettingsDialog'):
            self.assertIn(marker, activity, f'controller marker: {marker}')
        view = (JAVA / 'RemoteView.java').read_text(encoding='utf-8')
        for marker in ('"scroll"', '"move"', '"down"', '"up"', 'ACTION_BUTTON_PRESS', 'ACTION_HOVER_MOVE'):
            self.assertIn(marker, view, f'gesture marker: {marker}')


    def test_h264_requires_complete_au_and_visible_output(self):
        import re
        import xml.etree.ElementTree as ET
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        decoder = (JAVA / 'H264Decoder.java').read_text(encoding='utf-8')
        host = (ROOT / 'host.py').read_text(encoding='utf-8')
        layout = ET.parse(SRC / 'res/layout/activity_main.xml')
        tags = {v.get('{http://schemas.android.com/apk/res/android}id'): v.tag for v in layout.iter()}
        self.assertEqual(tags['@+id/videoTexture'], 'android.view.TextureView')
        self.assertIn('TextureView videoTexture;', activity)
        self.assertIn('h264-au1', activity)
        self.assertIn('h264-au1', host)
        self.assertIn('main.postDelayed(videoTimeout, 3000)', activity)
        self.assertIn('client.startStream("jpeg")', activity)
        self.assertIn('onSurfaceTextureUpdated', activity)
        self.assertEqual(activity.count('remoteView.setRenderFrame(false)'), 1)
        for key in ('csd-0', 'csd-1', 'onOutputBufferAvailable', 'onInputBufferAvailable'):
            self.assertIn(key, decoder)
        build = (ROOT / 'android/build_apk.py').read_text(encoding='utf-8')
        name = re.search(r'VERSION_NAME = "([0-9.]+)"', build)[1]
        code = re.search(r'VERSION_CODE = "(\d+)"', build)[1]
        self.assertIn(f'APP_VERSION_NAME = "{name}";', activity)
        self.assertIn(f'APP_VERSION_CODE = {code};', activity)
        from update_feed import read_release
        published=read_release(APK)
        self.assertEqual((published.version,published.code),(name,int(code)))
        self.assertIn('android_release()',host)

    def test_discovery_is_receive_only_and_last_device_comes_from_pairing(self):
        import xml.etree.ElementTree as ET
        root = ET.parse(SRC / 'res/layout/activity_main.xml')
        tags = {v.get('{http://schemas.android.com/apk/res/android}id'): v.tag for v in root.iter()}
        for name in ('discoverBtn', 'lastDevice'):
            self.assertEqual(tags['@+id/' + name], 'TextView')
        near = (JAVA / 'LanDiscovery.java').read_text(encoding='utf-8')
        self.assertIn('active.receive(packet)', near)
        self.assertNotIn('.send(', near)
        self.assertIn('packet.getAddress().getHostAddress()', near)
        self.assertIn('lanloom-flow/1', near)
        self.assertIn('48765', near)
        main = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        self.assertEqual(main.count('prefs.rememberPaired('), 1)
        self.assertIn('client.pairedId(), client.pairedName()', main)
        self.assertIn('remembered.equals(pc.id)', main)
        self.assertIn('same ? prefs.getPin() : ""', main)
        with zipfile.ZipFile(APK) as apk:
            dex = apk.read('classes.dex')
            for marker in (b'Lcom/lanloom/flow/LanDiscovery;', b'last_device_id', b'lanloom-flow/1'):
                self.assertIn(marker, dex)

    def test_display_switch_is_outside_the_menu_and_needs_one_tap(self):
        import xml.etree.ElementTree as ET
        layout = ET.parse(SRC / 'res/layout/activity_main.xml')
        ns = '{http://schemas.android.com/apk/res/android}'
        ids = {node.get(ns + 'id'): node for node in layout.iter()}
        panel = ids['@+id/remotePanel']
        tools = ids['@+id/floatingTools']
        switch = ids['@+id/switchScreenBtn']
        self.assertIn(tools, list(panel))
        self.assertEqual(list(tools), [switch, ids['@+id/menuFab']])
        self.assertEqual(switch.tag, 'TextView')
        self.assertEqual(switch.get(ns + 'clickable'), 'true')
        self.assertNotIn('@+id/screenSpinner', ids)
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        self.assertIn('switchScreenBtn.setOnClickListener(v -> switchToNextScreen())', activity)
        self.assertNotIn('screenSpinner', activity)
        menu = activity.split('private void applyMenuVisibility()', 1)[1].split('private void setFullscreenImmersive', 1)[0]
        self.assertNotIn('switchScreenBtn', menu)
        self.assertIn('main.removeCallbacks(screenTimeout)', activity)
        with zipfile.ZipFile(APK) as apk:
            dex = apk.read('classes.dex')
            self.assertIn(b'switchToNextScreen', dex)
            self.assertNotIn(b'screenSpinner', dex)

    def test_adaptive_display_and_glass_controls(self):
        import re
        import xml.etree.ElementTree as ET
        root = ET.parse(SRC / 'res/layout/activity_main.xml')
        ns = '{http://schemas.android.com/apk/res/android}'
        ids = {n.get(ns + 'id', '').split('/')[-1]: n for n in root.iter()}
        for name in ('remoteTop', 'bottomScroll'):
            self.assertEqual(ids[name].get(ns + 'background'), '@android:color/transparent')
        self.assertEqual(ids['bottomScroll'].get(ns + 'layout_width'), 'wrap_content')
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        for name, field in re.findall(r'(\w+) = findViewById\(R.id.(\w+)\);', activity):
            self.assertIn(field, ids)
            declaration = re.search(r'private (\w+) ' + re.escape(name) + r';', activity)
            if declaration and declaration[1] != 'View':
                self.assertEqual(declaration[1], ids[field].tag.split('.')[-1], name)
        for name in ('remoteTop', 'bottomScroll', 'remoteBottom'):
            self.assertIn(name + '.setBackground(null)', activity)
        with zipfile.ZipFile(APK) as apk:
            dex = apk.read('classes.dex')
            for marker in (b'Viewport;', b'StreamAdvice;', b'WindowLayout;', b'GlassControls;',
                           b'PixelCopy;', b'display_mode', b'tools_left', b'setTransform'):
                self.assertIn(marker, dex, marker)

    def test_local_controls_do_not_send_desktop_clicks(self):
        import re
        import xml.etree.ElementTree as ET
        ns = '{http://schemas.android.com/apk/res/android}'
        root = ET.parse(SRC / 'res/layout/activity_main.xml')
        panel = next(n for n in root.iter() if n.get(ns+'id') == '@+id/remotePanel')
        buttons = {n.get(ns+'id').split('/')[-1] for n in panel.iter() if n.get(ns+'clickable') == 'true'}
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        controls = re.search(r'new GlassControls\(remoteView,([^;]+)\);', activity).group(1)
        self.assertEqual(buttons, {s.strip() for s in controls.split(',')})
        self.assertIn('remoteView.trackTouch(event)', activity)
        self.assertIn('remoteView.finishOverControl(event)', activity)
        self.assertEqual(activity.count('c.mouseHere("click",'), 2)
        self.assertIn('desktop.setLocalControls(controls)', (JAVA / 'GlassControls.java').read_text(encoding='utf-8'))
        view = (JAVA / 'RemoteView.java').read_text(encoding='utf-8')
        self.assertIn('getGlobalVisibleRect(controlRect)', view)
        self.assertIn('gate.button(', view)
        with zipfile.ZipFile(APK) as apk:
            dex = apk.read('classes.dex')
            for marker in (b'PointerGate;', b'finishOverControl', b'routeButton', b'overControl'):
                self.assertIn(marker, dex, marker)

    def test_dock_and_signed_resources(self):
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        layout = (JAVA / 'WindowLayout.java').read_text(encoding='utf-8')
        self.assertIn('syncUi(false);', activity)
        self.assertIn('syncUi(true)', activity)
        self.assertIn('dragTarget(menu)', layout)
        self.assertIn('dragTarget(cycle)', layout)
        self.assertIn('if (tap) v.performClick()', layout)
        self.assertIn('prefs.saveDock(', layout)
        with zipfile.ZipFile(APK) as apk:
            dex = apk.read('classes.dex')
            for marker in (b'DockPosition;', b'UiBundle;', b'UiSync;', b'SHA256withECDSA',b'interface-prev.json',b'dock_tucked',b'/ui/v1/'):
                self.assertIn(marker,dex,marker)
            self.assertFalse(any(x.endswith(('.pem','.jks','.pk8')) for x in apk.namelist()))

    def test_display_codec_recovery(self):
        activity = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        decoder = (JAVA / 'H264Decoder.java').read_text(encoding='utf-8')
        self.assertIn('videoAfterSwitch(changed);', activity)
        self.assertIn('recovery.scheduleRetry(supportsAvc,prefs.jpegOnly())', activity)
        self.assertIn('main.removeCallbacks(retryAvc)', activity)
        self.assertIn('static final Handler work = startWorker()', decoder)
        self.assertNotIn('thread.quitSafely()', decoder)
        with zipfile.ZipFile(APK) as apk:
            dex = apk.read('classes.dex')
            for marker in (b'VideoRecovery;', b'videoAfterSwitch', b'retryCurrentScreen'):
                self.assertIn(marker,dex,marker)

    def test_one_click_update_sources_are_present(self):
        manifest = (SRC / 'AndroidManifest.xml').read_text(encoding='utf-8')
        self.assertIn('android.permission.REQUEST_INSTALL_PACKAGES', manifest)
        self.assertIn('ApkFileProvider', manifest)
        updater = (JAVA / 'Updater.java').read_text(encoding='utf-8')
        for marker in ('/android-latest', '/install/app.apk', 'version_code', 'HttpURLConnection'):
            self.assertIn(marker, updater, f'updater marker: {marker}')
        main = (JAVA / 'MainActivity.java').read_text(encoding='utf-8')
        for marker in ('APP_VERSION_CODE', 'canRequestPackageInstalls', 'ACTION_VIEW',
                       'application/vnd.android.package-archive', 'checkForUpdates'):
            self.assertIn(marker, main, f'update-flow marker: {marker}')
        provider = (JAVA / 'ApkFileProvider.java').read_text(encoding='utf-8')
        self.assertIn('ParcelFileDescriptor', provider)
        self.assertIn('application/vnd.android.package-archive', provider)


if __name__ == '__main__':
    unittest.main(verbosity=2)
