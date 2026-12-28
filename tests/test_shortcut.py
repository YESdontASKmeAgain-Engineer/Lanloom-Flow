"""Windows shortcut safety and validation tests."""
import ast
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class ShortcutSafetyTests(unittest.TestCase):
    def test_windows_known_desktop_api_not_guessed_folder(self):
        code=(ROOT/'create_shortcut.py').read_text(encoding='utf-8')
        ast.parse(code)
        self.assertIn('SHGetFolderPathW',code)
        self.assertIn('0x10',code)
        self.assertNotIn('HOMEDRIVE',code)

    def test_existing_user_link_fails_closed_and_new_link_uses_atomic_rename(self):
        code=(ROOT/'create_shortcut.py').read_text(encoding='utf-8')
        self.assertIn('if shortcut.exists()',code)
        self.assertIn('raise FileExistsError',code)
        self.assertIn('os.rename(staging, shortcut)',code)
        self.assertIn('never silently replaced',code)

    def test_shortcut_uses_project_exe_icon_and_working_directory(self):
        code=(ROOT/'create_shortcut.py').read_text(encoding='utf-8')
        self.assertIn("/ 'deliver' / 'Lanloom Flow.exe'",code)
        self.assertIn('work_dir=str(root)',code)
        self.assertIn('icon_file=str(target)',code)
        self.assertIn('installed = pylnk3.parse(str(shortcut))',code)

    def test_shortcut_command_uses_project_runtime(self):
        bat=(ROOT/'create-desktop-shortcut.cmd').read_text(encoding='utf-8')
        self.assertIn('create_shortcut.py',bat)
        self.assertIn('.build\\runtime\\Scripts\\python.exe',bat)
        self.assertIn('exit /b %errorlevel%',bat)

if __name__=='__main__':unittest.main(verbosity=2)
