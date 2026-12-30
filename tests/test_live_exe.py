"""Opt-in Windows desktop end-to-end validation for the packaged EXE.

Run on a signed-in Windows desktop:
    $env:LANLOOM_EXE_SMOKE='1'
    .build\\runtime\\Scripts\\python.exe -m pytest -q -o "addopts=" tests/test_live_exe.py

Set LANLOOM_TEST_EXE to validate a staged build before replacing the delivered one.
The test launches only its own isolated instance, uses an ephemeral localhost port
and a throwaway APPDATA, verifies the in-window WebView UI by CDP, exercises a real
UI toggle, then asks the app to quit. It never sends input to the user's desktop.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get('LANLOOM_TEST_EXE', str(ROOT / 'deliver' / 'Lanloom Flow.exe')))


def _free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def _http_json(url: str, *, headers: dict | None = None, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    request = urllib.request.Request(url, data=data, headers=headers or {},
                                     method='GET' if data is None else 'POST')
    if data is not None:
        request.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


async def _cdp_call(debug_port: int, method: str, params: dict | None = None):
    from aiohttp import ClientSession
    async with ClientSession() as session:
        async with session.get(f'http://127.0.0.1:{debug_port}/json/list', timeout=3) as response:
            targets = await response.json()
        target = next((item for item in targets
                       if item.get('type') == 'page' and '/desktop/' in item.get('url', '')), None)
        if target is None:
            raise AssertionError(f'Embedded WebView page target is missing: {targets}')
        async with session.ws_connect(target['webSocketDebuggerUrl'], timeout=4) as ws:
            await ws.send_json({'id': 1, 'method': method, 'params': params or {}})
            async with asyncio.timeout(8):
                while True:
                    message = await ws.receive_json()
                    if message.get('id') == 1:
                        if 'error' in message:
                            raise AssertionError(message['error'])
                        return message.get('result', {})


async def _evaluate(debug_port: int, expression: str, await_promise: bool = False):
    result = await _cdp_call(debug_port, 'Runtime.evaluate', {
        'expression': expression, 'returnByValue': True, 'awaitPromise': await_promise})
    if 'exceptionDetails' in result:
        raise AssertionError(result['exceptionDetails'])
    return result.get('result', {}).get('value')


@unittest.skipUnless(sys.platform == 'win32' and os.environ.get('LANLOOM_EXE_SMOKE') == '1',
                     'Requires deliberate opt-in on a signed-in Windows desktop.')
class PackagedDesktopSmoke(unittest.TestCase):
    def test_exe_renders_complete_in_window_ui_and_handles_real_controls(self):
        self.assertTrue(EXE.is_file(), str(EXE))
        run_dir = ROOT / '.build' / 'diagnostics' / f'exe-smoke-{os.getpid()}'
        run_dir.mkdir(parents=True, exist_ok=True)
        appdata = run_dir / 'appdata'
        appdata.mkdir(exist_ok=True)
        port = _free_port()
        debug_port = _free_port()
        ready = run_dir / 'ready.txt'
        failure = run_dir / 'failure.txt'
        log = run_dir / 'process.log'
        browser_args = os.environ.get('LANLOOM_SMOKE_WEBVIEW_ARGS', '--no-sandbox --disable-gpu')
        env = os.environ.copy()
        env.update(APPDATA=str(appdata), LANLOOM_PORT=str(port), LANLOOM_LOCAL_ONLY='1',
                   LANLOOM_READY_FILE=str(ready), LANLOOM_FAILURE_FILE=str(failure),
                   LANLOOM_LOG_FILE=str(log),
                   LANLOOM_WEBVIEW_ARGS=f'{browser_args} --remote-debugging-port={debug_port}')
        stdout = (run_dir / 'stdout.txt').open('wb')
        stderr = (run_dir / 'stderr.txt').open('wb')
        launch = [str(EXE)]
        if os.environ.get('LANLOOM_SMOKE_LOGIN') == '1':
            launch.append('--login')
        proc = subprocess.Popen(launch, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                                stdout=stdout, stderr=stderr, shell=False)
        try:
            deadline = time.monotonic() + 45
            desktop_url = ''
            health = {}
            while time.monotonic() < deadline and proc.poll() is None:
                if failure.exists():
                    self.fail('Packaged app startup failed: ' + failure.read_text(encoding='utf-8', errors='replace'))
                if not desktop_url and ready.exists():
                    desktop_url = ready.read_text(encoding='utf-8', errors='replace').strip()
                if desktop_url:
                    try:
                        health = _http_json(f'http://127.0.0.1:{port}/health')
                        if health.get('desktop_page_ready'):
                            break
                    except Exception:
                        pass
                time.sleep(0.15)
            self.assertEqual(proc.poll(), None, 'Packaged app exited during startup: ' + str(
                failure.read_text(encoding='utf-8', errors='replace') if failure.exists() else 'no failure marker'))
            self.assertTrue(desktop_url.startswith(f'http://127.0.0.1:{port}/desktop/'), desktop_url)
            self.assertEqual(health.get('name'), 'Lanloom Flow')
            self.assertEqual(health.get('version'), '0.5.3')
            self.assertTrue(health.get('desktop_page_ready'),
                            'Embedded UI did not report ready; logs: '
                            + (log.read_text(encoding='utf-8', errors='replace')[-1800:] if log.exists() else '(none)'))
            self.assertGreaterEqual(len(health.get('screens', [])), 1)
            token = desktop_url.rstrip('/').rsplit('/', 1)[-1]
            page = urllib.request.urlopen(desktop_url, timeout=5).read().decode('utf-8')
            self.assertIn('id="hostView"', page)
            self.assertIn('id="appTabs"', page)
            self.assertIn('id="hostSleep"', page)
            self.assertIn("hostAction('set_sleep_guard'", page)

            host_headers = {'X-Lanloom-Host-Token': token}
            state = _http_json(f'http://127.0.0.1:{port}/host/state', headers=host_headers)
            self.assertRegex(state['pin'], r'^\d{6}$')
            self.assertTrue(state['sleep_guard'])
            self.assertEqual(state['clients'], 0)

            import win32gui
            titles = []
            def visit(hwnd, output):
                if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == 'Lanloom Flow':
                    output.append((win32gui.GetClassName(hwnd), win32gui.GetWindowRect(hwnd)))
                return True
            win32gui.EnumWindows(visit, titles)
            self.assertTrue(any(cls.startswith('WindowsForms10.Window') for cls, _ in titles),
                            'The app window is missing: ' + repr(titles))

            # Wait for the remote debugger endpoint, then inspect the real rendered page.
            debug_ready = False
            for _ in range(40):
                try:
                    snapshot = asyncio.run(_evaluate(debug_port, """({
                        desktop: document.body.classList.contains('desktop-app'),
                        view: document.body.dataset.view,
                        tabsHidden: document.getElementById('appTabs').hidden,
                        pin: document.getElementById('hostPin').textContent,
                        stateText: document.getElementById('hostStateText').textContent,
                        disconnected: document.getElementById('hostDisconnect').disabled,
                        quitEnabled: !document.getElementById('hostQuit').disabled
                    })"""))
                    debug_ready = True
                    break
                except Exception:
                    time.sleep(0.25)
            self.assertTrue(debug_ready, 'Could not inspect the embedded page through the WebView2 debugger')
            self.assertTrue(snapshot['desktop'])
            self.assertEqual(snapshot['view'], 'host')
            self.assertFalse(snapshot['tabsHidden'])
            self.assertEqual(snapshot['pin'].replace(' ', ''), state['pin'])
            self.assertTrue(snapshot['stateText'])
            self.assertTrue(snapshot['disconnected'])
            self.assertTrue(snapshot['quitEnabled'])

            result = asyncio.run(_evaluate(debug_port, """(async () => {
                const button = document.getElementById('hostSleep');
                const before = window.__lanloomDesktop.state().sleep_guard;
                button.click();
                for (let i = 0; i < 40; i++) {
                    await new Promise(resolve => setTimeout(resolve, 100));
                    const now = window.__lanloomDesktop.state();
                    if (now && now.sleep_guard !== before) break;
                }
                return {
                    before,
                    after: window.__lanloomDesktop.state().sleep_guard,
                    pressed: button.getAttribute('aria-pressed'),
                    toast: document.getElementById('hostToast').textContent
                };
            })()""", await_promise=True))
            self.assertTrue(result['before'])
            self.assertFalse(result['after'])
            self.assertEqual(result['pressed'], 'false')
            self.assertEqual(result['toast'], '设置已保存')
            state = _http_json(f'http://127.0.0.1:{port}/host/state', headers=host_headers)
            self.assertFalse(state['sleep_guard'], 'The UI toggle must reach the real backend')

            tabs = asyncio.run(_evaluate(debug_port, """(() => {
                document.getElementById('tabRemote').click();
                const remote = document.body.dataset.view;
                const remoteSelected = document.getElementById('tabRemote').getAttribute('aria-selected');
                document.getElementById('tabHost').click();
                return {remote, remoteSelected, host: document.body.dataset.view};
            })()"""))
            self.assertEqual(tabs, {'remote': 'remote', 'remoteSelected': 'true', 'host': 'host'})

            shot = asyncio.run(_cdp_call(debug_port, 'Page.captureScreenshot', {'format': 'png'}))
            self.assertTrue(shot.get('data'))
            (run_dir / 'ui.png').write_bytes(base64.b64decode(shot['data']))
            self.assertTrue((run_dir / 'ui.png').stat().st_size > 20_000)

            # Graceful close via the same host action used by the in-app Quit button.
            _http_json(f'http://127.0.0.1:{port}/host/action', headers=host_headers,
                       payload={'action': 'quit'})
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    pass
            stdout.close()
            stderr.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
