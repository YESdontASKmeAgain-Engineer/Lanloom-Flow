"""Sync the local Windows release shortcut. Unrelated links are never silently replaced."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import re
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = 'Lanloom Flow.exe'
LINKS = ('Lanloom Flow.lnk', 'Lanloom Flow - 快捷方式.lnk')


def desktop_directory() -> Path:
    if os.name != 'nt':
        raise OSError('Windows desktop shortcuts require Windows.')
    get_folder = ctypes.WinDLL('shell32', use_last_error=True).SHGetFolderPathW
    get_folder.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR]
    get_folder.restype = ctypes.c_long
    buf = ctypes.create_unicode_buffer(32768)
    if get_folder(None, 0x10, None, 0, buf) != 0 or not buf.value or not Path(buf.value).is_dir():
        raise OSError('Cannot resolve the current desktop')
    return Path(buf.value)


def release_dir() -> str:
    source = (ROOT / 'host.py').read_text(encoding='utf-8')
    match = re.search(r"^VERSION = '(\d+\.\d+\.\d+)'", source, re.M)
    if not match:
        raise ValueError('Unknown host version')
    return 'deliver-' + match[1].replace('.', '')


def shell_link(path=None):
    import pythoncom
    from win32com.shell import shell
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    file = link.QueryInterface(pythoncom.IID_IPersistFile)
    if path:
        file.Load(str(path))
    return link, file


def attributes(link):
    return (link.GetPath(4)[0], link.GetWorkingDirectory(), link.GetIconLocation())


def backup(raw: bytes) -> Path:
    folder = ROOT / '.build' / 'shortcut-backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (hashlib.sha256(raw).hexdigest()[:16] + '.lnk.bak')
    if not path.exists():
        with path.open('xb') as f:
            f.write(raw)
    if path.read_bytes() != raw:
        raise OSError('Shortcut backup failed verification')
    return path


def create_shortcut(delivery: str = 'deliver') -> Path:
    if delivery not in ('deliver', release_dir()):
        raise ValueError('Not a release directory')
    target = ROOT / delivery / APP
    if not target.is_file() or target.resolve() != target:
        raise FileNotFoundError(f'Cannot verify application: {target}')
    desktop = desktop_directory()
    existing = [desktop / name for name in LINKS if os.path.lexists(desktop / name)]
    if len(existing) > 1:
        raise FileExistsError('Two desktop shortcuts found; choose one before updating.')
    shortcut = existing[0] if existing else desktop / LINKS[0]
    expected = str(target), str(target.parent), (str(target), 0)
    raw = None
    if shortcut.is_symlink():
        raise FileExistsError('Refusing to edit a symbolic link')
    if shortcut.exists():
        if not shortcut.is_file() or shortcut.stat().st_nlink != 1:
            raise FileExistsError(str(shortcut))
        raw = shortcut.read_bytes()
        link, file = shell_link(shortcut)
        prior = Path(attributes(link)[0])
        if (prior.name != APP or prior.parent.parent != ROOT or prior.resolve() != prior
                or not re.fullmatch(r'deliver(?:-\d+)?', prior.parent.name) or link.GetArguments()):
            raise FileExistsError(f'Not an unmodified project launch target: {shortcut}')
        if attributes(link) == expected:
            return shortcut
        print('Verified backup:', backup(raw))
    else:
        link, file = shell_link()
        link.SetDescription('Lanloom Flow - Windows remote desktop host')
    link.SetPath(str(target))
    link.SetWorkingDirectory(str(target.parent))
    link.SetIconLocation(str(target), 0)
    if attributes(link) != expected:
        raise OSError('Shortcut preflight verification failed')
    if raw is None:
        if os.path.lexists(shortcut):
            raise FileExistsError(str(shortcut))
    elif shortcut.is_symlink() or shortcut.read_bytes() != raw:
        raise OSError('Desktop shortcut changed during update')
    file.Save(str(shortcut), 1)
    installed, _ = shell_link(shortcut)
    if attributes(installed) != expected or installed.GetArguments():
        raise OSError('Shortcut verification failed; check the verified backup')
    return shortcut


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--delivery', default='deliver')
    args = parser.parse_args()
    if args.delivery not in ('deliver', release_dir()):
        print('Not the current local release; desktop unchanged.')
        return 0
    print('Desktop shortcut:', create_shortcut(args.delivery))
    print('Target:', ROOT / args.delivery / APP)
    return 0


if __name__ == '__main__':
    sys.exit(main())
