# -*- mode: python ; coding: utf-8 -*-


from pathlib import Path

# RT_STRING block 7 contains IDs 96..111. Entry 101 is the taskbar name.
title = 'Lanloom Flow'.encode('utf-16le')
name_block = Path(workpath) / 'lanloom-taskbar-name.bin'
name_block.write_bytes(bytes(5 * 2) + (len(title) // 2).to_bytes(2, 'little') + title + bytes(10 * 2))

a = Analysis(
    ['launch_host.py'],
    pathex=[],
    binaries=[('.build/ffmpeg/ffmpeg.exe', 'ffmpeg')],
    datas=[('web/index.html', 'web'), ('web/lanloom.ico', 'web'), ('webview2', 'webview2'),
           ('deliver/Lanloom Flow Android.apk', 'apk'), ('deliver/lanloom-ui.json', 'ui')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Lanloom Flow',
    icon='web/lanloom.ico',
    resources=[f'{name_block},6,7,0'],
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
)
