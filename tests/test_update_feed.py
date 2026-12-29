"""Signed Android update manifest, verification, fallback and host delivery."""
import asyncio
import base64
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

import host
from android.build_apk import VERSION_CODE, VERSION_NAME
from update_feed import APK, META, Feed, read_release, trust, verify

ROOT = Path(__file__).resolve().parents[1]
RELEASE_DIR = ROOT / 'deliver'


class UpdateFeedTests(unittest.IsolatedAsyncioTestCase):
    def test_generated_release_matches_identity_and_version(self):
        release = read_release(RELEASE_DIR / APK)
        cert, public_key = trust()
        self.assertEqual((release.version, release.code), (VERSION_NAME, int(VERSION_CODE)))
        self.assertEqual(release.manifest['certificate'], cert)
        self.assertIn(public_key.encode(), (ROOT / 'android/app/src/main/java/com/lanloom/flow/UiTrust.java').read_bytes())
        self.assertEqual(hashlib.sha256(release.data).hexdigest(), release.manifest['sha256'])

    def test_tampered_manifest_and_apk_are_rejected(self):
        entry = json.loads((RELEASE_DIR / META).read_bytes())
        entry['signature'] = 'AAAA'
        with self.assertRaises(Exception):
            verify(entry)
        message = json.loads(base64.b64decode(json.loads((RELEASE_DIR / META).read_bytes())['message']))
        message['version_code'] += 1
        forged = dict(json.loads((RELEASE_DIR / META).read_bytes()))
        forged['message'] = base64.b64encode(json.dumps(message, sort_keys=True, separators=(',', ':')).encode()).decode()
        with self.assertRaises(Exception):
            verify(forged)
        raw = bytearray((RELEASE_DIR / APK).read_bytes())
        raw[-100] ^= 1
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / APK).write_bytes(raw)
            shutil.copyfile(RELEASE_DIR / META, folder / META)
            with self.assertRaises(Exception):
                read_release(folder / APK)

    def test_feed_keeps_last_verified_release_after_bad_external_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            side = Path(tmp) / APK
            feed = Feed()
            first = feed.current(RELEASE_DIR / APK, side)
            self.assertEqual(first.code, int(VERSION_CODE))
            side.write_bytes(b'not an APK')
            shutil.copyfile(RELEASE_DIR / META, side.with_name(META))
            again = feed.current(RELEASE_DIR / APK, side)
            self.assertIs(first, again)
            self.assertEqual(hashlib.sha256(again.data).hexdigest(), again.manifest['sha256'])

    async def test_host_serves_only_the_verified_manifest_and_bytes(self):
        release = read_release(RELEASE_DIR / APK)
        with patch.object(host, 'FEED', Feed()), \
             patch.object(host, 'apk_path', return_value=RELEASE_DIR / APK), \
             patch.object(host, 'update_dir', return_value=RELEASE_DIR):
            server = host.HostServer(host.Settings('123789', discovery=False))
            async with TestClient(TestServer(server.app, host='127.0.0.1')) as client:
                info = await (await client.get('/android-latest')).json()
                self.assertEqual(info['version_name'], VERSION_NAME)
                self.assertEqual(info['version_code'], int(VERSION_CODE))
                self.assertEqual(info['apk_path'], '/install/app.apk')
                self.assertIn('proof', info)
                body = await (await client.get('/install/app.apk')).read()
                self.assertEqual(hashlib.sha256(body).hexdigest(), info['sha256'])
                self.assertEqual(body, release.data)


if __name__ == '__main__':
    unittest.main(verbosity=2)
