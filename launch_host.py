"""Windows single-file bundle entry point. Static imports must be visible to PyInstaller."""
import sys
from pathlib import Path
import host


def run() -> int:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    host.HTML_PATH = root / "web" / "index.html"
    return host.main()


if __name__ == "__main__":
    run()
