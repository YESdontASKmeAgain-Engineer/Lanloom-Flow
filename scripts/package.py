"""Stage only verified artifacts. Test mode cannot produce official filenames."""
import argparse
import hashlib
import importlib.metadata as metadata
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile
from android.build_apk import VERSION_CODE, VERSION_NAME, find_toolchain
from scripts.dependencies import fetch
from PyInstaller.archive.readers import CArchiveReader
from update_feed import trust, read_release, PRODUCTION_CERT, PRODUCTION_KEY
import host


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def notices(target):
    src = fetch('.build/pynput-1.8.2.tar.gz',
        'https://files.pythonhosted.org/packages/86/c6/e2d415610cfbc78308bee44218a46124aaa3301b1df08814df819b2254a1/pynput-1.8.2.tar.gz',
        'f493c87157cd3861b4468f7f896857051762f44ed26f1b641e7cc5840a457087')
    require(metadata.version('pynput') == '1.8.2', 'Update matching pynput source first')
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
        z.write('LICENSE', 'Lanloom/LICENSE')
        z.write(src, 'pynput/pynput-1.8.2.tar.gz')
        z.write(Path(sys.base_prefix) / 'LICENSE.txt', 'Python/LICENSE.txt')
        for name in ('LICENSE.txt', 'NOTICE.txt'):
            z.write(Path('webview2') / name, 'WebView2/' + name)
        z.write(Path('.build/mesh/NOTICE.txt'), 'Tailscale-and-Go/NOTICE.txt')
        manifest = []
        for dist in metadata.distributions():
            if dist.name.lower() in ('pip', 'playwright', 'pywebview', 'imageio-ffmpeg', 'pytest', 'pytest-asyncio'):
                continue
            manifest.append(f'{dist.name} {dist.version}')
            for f in dist.files or []:
                if '..' in f.parts or not any(k in f.name.lower() for k in ('license','copying','notice','copyright')):
                    continue
                if f.suffix.lower() not in ('', '.txt', '.md', '.rst', '.lgpl', '.bsd', '.mit'):
                    continue
                if Path(f.locate()).is_file():
                    z.write(f.locate(), f'packages/{dist.name}/{f.as_posix()}')
        z.writestr('build-environment.txt', '\n'.join(sorted(manifest)) + '\n')
        z.writestr('rebuild.txt', 'Package notices include build-time tools. The unmodified pynput library is LGPLv3. '
                   'You may replace it, modify it, and reverse engineer for debugging such changes. '
                   'See https://github.com/YESdontASKmeAgain-Engineer/Lanloom-Flow/releases for the corresponding '
                   'application source. Follow README.md, install your modified pynput in the build environment '
                   'after installing requirements and rebuild using PyInstaller and the included spec. '
                   'The public Windows build does not redistribute ffmpeg.exe. '
                   'Tailscale/Go notices for the embedded mesh components are in Tailscale-and-Go/. '
                   'See the repository mesh/ directory for the corresponding Go source.\n')


def stage(official):
    folder = Path('deliver')
    apk = folder / 'Lanloom Flow Android.apk'
    exe = folder / 'Lanloom Flow.exe'
    ui = folder / 'lanloom-ui.json'
    jdk, tools, _ = find_toolchain()
    signer = subprocess.check_output([jdk/'bin/java.exe', '-jar', tools/'lib/apksigner.jar',
                                      'verify', '--print-certs', apk]).decode('utf-8', 'replace')
    active_cert, ui_key = trust()
    signer_certs = re.findall(r'Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})', signer)
    require(signer_certs == [active_cert], 'APK signing certificate does not match this workspace identity')
    if official:
        require(active_cert == PRODUCTION_CERT and ui_key == PRODUCTION_KEY,
                'Official packaging requires the maintainer production identities')
    badging = subprocess.check_output([tools/'aapt2.exe', 'dump', 'badging', apk]).decode('utf-8', 'replace')
    require(f"name='com.lanloom.flow' versionCode='{VERSION_CODE}' versionName='{VERSION_NAME}'" in badging,
            'APK package or version mismatch')
    release = read_release(apk)
    require((release.version, release.code) == (VERSION_NAME, int(VERSION_CODE)), 'Signed update manifest version mismatch')
    archive = CArchiveReader(str(exe))
    for entry, path in [('apk\\' + apk.name, apk), ('apk\\lanloom-android.json', apk.with_name('lanloom-android.json')),
                        ('ui\\' + ui.name, ui), ('mesh\\lanloom-node.exe', Path('.build/mesh/lanloom-node.exe'))]:
        require(archive.extract(entry) == path.read_bytes(), 'Embedded asset mismatch: ' + entry)
    trust_path = Path('android/update-trust.json')
    if trust_path.is_file():
        require(archive.extract('update-trust.json') == trust_path.read_bytes(),
                'Embedded update trust identity mismatch')
    with zipfile.ZipFile(apk) as z:
        require(ui_key.encode() in z.read('classes.dex'), 'Unexpected UI public key in APK')
        require('lib/arm64-v8a/liblanloom.so' in set(z.namelist()), 'Missing built-in networking native library')
        require('assets/mesh-NOTICE.txt' in set(z.namelist()), 'Missing networking notices in APK')
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        trust_java = Path(temp) / 'UiTrust.java'
        trust_java.write_text('package com.lanloom.flow; final class UiTrust {static final String PUBLIC_KEY="' + ui_key + '";}', encoding='utf-8')
        dep = '.build/android-test/json.jar'
        subprocess.run([jdk/'bin/javac.exe','-encoding','UTF-8','-cp',dep,'-d',temp,trust_java,
                        'android/app/src/main/java/com/lanloom/flow/UiBundle.java','android/CheckUi.java'], check=True)
        subprocess.run([jdk/'bin/java.exe','-cp',temp+os.pathsep+dep,'com.lanloom.flow.CheckUi',ui], check=True)
    out = Path('.build/official' if official else '.build/out')
    out.mkdir(parents=True, exist_ok=False)
    prefix = 'Lanloom-Flow' if official else 'TEST-ONLY-Lanloom-Flow'
    files = [out/f'{prefix}-Windows-x64-{host.VERSION}.exe', out/f'{prefix}-Android-{VERSION_NAME}.apk',
             out/ui.name, out/'ThirdParty.zip']
    for source, dest in zip((exe, apk, ui), files):
        shutil.copyfile(source, dest)
    notices(files[-1])
    (out/'SHA256SUMS.txt').write_text(''.join(f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n' for f in files), encoding='ascii', newline='\n')
    print('Verified and staged:', out)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--official', action='store_true')
    stage(cli.parse_args().official)
