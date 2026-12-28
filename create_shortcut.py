"""Create a standard Windows .lnk without COM, shell subprocesses or system writes.

PyInstaller bundles the optional pure-Python pylnk3 library. Destination is the
current user's conventional Desktop folder and the target is the release EXE in
this project. A pre-existing shortcut is verified and never silently replaced.
"""
from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

# Dynamically scoped optional dependency: the workspace's unmodified standalone
# test runtime need not install pylnk3; the Windows portable build installs it.
def _shortcut_api():
    try:
        import pylnk3
        return pylnk3
    except ImportError:
        from importlib.util import module_from_spec, spec_from_file_location
        candidate = Path(__file__).resolve().parent / '.build' / 'shortcutlib' / 'pylnk3.py'
        spec = spec_from_file_location('lanloom_pylnk3', candidate)
        if not spec or not spec.loader:
            raise RuntimeError('标准 Windows 快捷方式支持库未找到，请从项目内双击 create-desktop-shortcut.cmd。')
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


def desktop_directory() -> Path:
    if os.name != 'nt':
        raise OSError('Windows desktop shortcuts require Windows.')
    # CSIDL_DESKTOPDIRECTORY avoids assuming that Desktop lives under USERPROFILE
    # (which is false when Known Folder redirection or OneDrive is configured).
    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    get_folder = shell32.SHGetFolderPathW
    get_folder.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE,
                           wintypes.DWORD, wintypes.LPWSTR]
    get_folder.restype = ctypes.c_long
    buf = ctypes.create_unicode_buffer(32768)
    hr = get_folder(None, 0x10, None, 0, buf)
    if hr != 0 or not buf.value:
        raise OSError(f'Cannot resolve this Windows user desktop folder (HRESULT=0x{hr & 0xffffffff:08X}).')
    folder = Path(buf.value)
    if not folder.is_dir():
        raise NotADirectoryError(str(folder))
    return folder


def create_shortcut() -> Path:
    root = Path(__file__).resolve().parent
    pylnk3 = _shortcut_api()
    target = root / 'deliver' / 'Lanloom Flow.exe'
    if not target.is_file():
        raise FileNotFoundError(f'Windows portable program not found: {target}')
    desktop = desktop_directory()
    shortcut = desktop / 'Lanloom Flow.lnk'
    if shortcut.exists():
        # Never overwrite or delete an existing user's file. An identical valid
        # target is an idempotent success; any other link must be reviewed first.
        try:
            linked = pylnk3.parse(str(shortcut))
            text = str(linked)
            if target.name not in text or root.name not in text:
                raise FileExistsError(f'The desktop shortcut already exists and is not verified for this project: {shortcut}')
            return shortcut
        except (OSError, ValueError, AssertionError) as exc:
            raise FileExistsError(f'The existing desktop shortcut could not be safely verified: {shortcut}. {exc}') from exc

    staging = desktop / f'.Lanloom Flow-{os.getpid()}.lnk'
    link = pylnk3.for_file(str(target), description='Lanloom Flow - Windows remote desktop host',
                           icon_file=str(target), work_dir=str(root),
                           window_mode=pylnk3.WINDOW_NORMAL)
    try:
        link.save(str(staging), force_ext=True)
        # Parse the temporary standard .lnk before publishing it; assert its
        # Unicode description and working directory survive round-trip.
        verify = pylnk3.parse(str(staging))
        if verify.description != 'Lanloom Flow - Windows remote desktop host':
            raise OSError('The shortcut description failed verification.')
        if not verify.work_dir or Path(verify.work_dir).resolve() != root.resolve():
            raise OSError('The shortcut working directory failed verification.')
        # Atomic same-volume rename will fail rather than replace a shortcut
        # that appeared after the initial absence check.
        os.rename(staging, shortcut)
        installed = pylnk3.parse(str(shortcut))
        if installed.description != verify.description or installed.work_dir != verify.work_dir:
            raise OSError('The installed shortcut failed final verification.')
        return shortcut
    finally:
        # Only remove the exact staging file this invocation created.
        try:
            staging.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> int:
    try:
        result = create_shortcut()
    except (OSError, RuntimeError, ValueError) as exc:
        print(f'创建快捷方式失败 / Shortcut creation failed: {exc}', file=sys.stderr)
        return 1
    print(f'桌面快捷方式已创建 / Shortcut created: {result}')
    print('目标 / Target: ' + str(Path(__file__).resolve().parent / 'deliver' / 'Lanloom Flow.exe'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
