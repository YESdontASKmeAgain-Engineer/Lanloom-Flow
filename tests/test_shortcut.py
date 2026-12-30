"""Test actual Windows links in a temporary project, never on the desktop."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import create_shortcut as sc


@unittest.skipUnless(sys.platform == 'win32', 'Windows shell')
class ShortcutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=sc.ROOT / '.build')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.desktop = self.root / 'mock desktop'
        self.desktop.mkdir()
        self.enterContext(patch.object(sc, 'ROOT', self.root))
        self.enterContext(patch.object(sc, 'desktop_directory', return_value=self.desktop))
        self.old = self.release('0.5.2')

    def release(self, version):
        (self.root / 'host.py').write_text(f"VERSION = '{version}'\n")
        exe = self.root / sc.release_dir() / sc.APP
        exe.parent.mkdir()
        exe.touch()
        return exe

    def test_preserve_name_update_backup_and_repeat(self):
        first = sc.create_shortcut(sc.release_dir())
        old = first.read_bytes()
        named = first.rename(self.desktop / sc.LINKS[1])
        new = self.release('0.5.3')
        self.assertEqual(sc.create_shortcut(sc.release_dir()), named)
        self.assertFalse(first.exists())
        self.assertEqual(sc.attributes(sc.shell_link(named)[0]),(str(new), str(new.parent), (str(new),0)))
        self.assertEqual(next((self.root/'.build'/'shortcut-backups').iterdir()).read_bytes(),old)
        stamp = named.stat().st_mtime_ns
        sc.create_shortcut(sc.release_dir())
        self.assertEqual(stamp,named.stat().st_mtime_ns)

    def test_default_public_release(self):
        exe = self.root / 'deliver' / sc.APP
        exe.parent.mkdir()
        exe.touch()
        shortcut = sc.create_shortcut()
        self.assertEqual(sc.attributes(sc.shell_link(shortcut)[0]), (str(exe), str(exe.parent), (str(exe), 0)))

    def test_foreign_target_is_preserved(self):
        p = self.desktop / sc.LINKS[0]
        link, file = sc.shell_link()
        link.SetPath(sys.executable)
        file.Save(str(p),1)
        raw = p.read_bytes()
        with self.assertRaises(FileExistsError):sc.create_shortcut(sc.release_dir())
        self.assertEqual(raw,p.read_bytes())

    def test_test_build_ignored(self):
        with patch.object(sys,'argv',['create_shortcut.py','--delivery','deliver-test']):
            self.assertEqual(sc.main(),0)
        self.assertFalse(list(self.desktop.iterdir()))

    def test_release_hook(self):
        cmd = (Path(__file__).resolve().parents[1]/'.build-host.cmd').read_text(encoding='utf-8')
        self.assertGreater(cmd.index('create_shortcut.py --delivery'), cmd.index('copy /Y'))
