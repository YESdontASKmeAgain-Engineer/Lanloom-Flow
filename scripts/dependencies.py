"""Fetch only pinned build inputs. No production credentials required."""
import hashlib
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile


def fetch(path, url, digest):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with urlopen(url, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'Download checksum mismatch: {path}')
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f'Cached checksum mismatch: {path}')
    return path


def prepare():
    fetch('.build/android-test/json.jar',
          'https://repo.maven.apache.org/maven2/org/json/json/20240303/json-20240303.jar',
          '3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed')
    package = fetch('.build/webview.zip',
        'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3856.49/microsoft.web.webview2.1.0.3856.49.nupkg',
        'bc0f76eb911b569838dc4aa8f8d325269b966bedb592863d26211aef3a099f1a')
    folder = Path('webview2')
    folder.mkdir(exist_ok=True)
    with ZipFile(package) as z:
        for member in ['lib/net462/Microsoft.Web.WebView2.Core.dll',
                       'lib/net462/Microsoft.Web.WebView2.WinForms.dll',
                       'runtimes/win-x64/native/WebView2Loader.dll', 'LICENSE.txt', 'NOTICE.txt']:
            (folder / Path(member).name).write_bytes(z.read(member))


if __name__ == '__main__':
    prepare()
