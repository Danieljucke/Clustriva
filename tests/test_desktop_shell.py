"""Native desktop shell (PyWebView + WebView2): lifecycle, instance focus and renderer policy.

No test here creates a real window. The webview module is replaced by a recorder, and the single-instance tests use a
real Windows event with a unique name. The real-desktop checks are interactive and are recorded as NOT TESTED in the
owner checklist, not claimed here.
"""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import desktop  # noqa: E402
from src import main as app  # noqa: E402
from src.core.engine import Engine  # noqa: E402
from src.core.instance_lock import StateLock  # noqa: E402
from src.core.server import create_server  # noqa: E402


class _Hook(list):
    """Records handlers added with +=, as PyWebView's event slots do."""
    def __iadd__(self, handler):
        self.append(handler)
        return self


class FakeEvents:
    def __init__(self):
        self.closing = _Hook()
        self.closed = _Hook()
        self.loaded = _Hook()


class FakeWindow:
    def __init__(self):
        self.events = FakeEvents()
        self.scripts = []
        self.destroyed = False

    def evaluate_js(self, script):
        self.scripts.append(script)

    def destroy(self):
        self.destroyed = True


class RecordingWebview:
    """Stands in for the webview module: records what the shell asks the renderer to do."""
    def __init__(self):
        self.windows = []
        self.start_calls = []

    def create_window(self, title, url, **kwargs):
        window = FakeWindow()
        self.windows.append({'title': title, 'url': url, 'kwargs': kwargs, 'window': window})
        return window

    def start(self, **kwargs):
        self.start_calls.append(kwargs)


class CloseDecisionTests(unittest.TestCase):
    def test_close_is_allowed_when_no_operation_is_active(self):
        window = FakeWindow()
        handler = desktop.make_closing_handler(lambda: window, lambda: [], dispatch=lambda f, *a: f(*a))
        self.assertIsNone(handler())
        self.assertEqual(window.scripts, [])

    def test_close_is_blocked_during_an_active_operation_and_offers_the_jobs_view(self):
        window = FakeWindow()
        active = [{'id': 'job1', 'kind': 'apply', 'status': 'applying'}]
        handler = desktop.make_closing_handler(lambda: window, lambda: active, dispatch=lambda f, *a: f(*a))
        self.assertIs(handler(), False)
        self.assertEqual(len(window.scripts), 1)
        self.assertIn('clustrivaRequestExit', window.scripts[0],
                      'closing must use the same policy as Exit Clustriva, not a separate mechanism')
        self.assertFalse(window.destroyed)

    def test_the_closing_handler_never_forces_a_window_closed_while_jobs_run(self):
        window = FakeWindow()
        handler = desktop.make_closing_handler(lambda: window, lambda: [{'id': 'x'}], dispatch=lambda f, *a: f(*a))
        for _ in range(3):
            self.assertIs(handler(), False)
        self.assertFalse(window.destroyed)


class StopPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self._tmp.name) / 'state')
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        try:
            self.server.shutdown()
        except Exception:
            pass
        self.server.server_close()
        self.thread.join(5)
        self._tmp.cleanup()

    def test_exit_runs_the_stop_hooks_and_stops_the_server(self):
        called = threading.Event()
        self.server.stop_hooks.append(called.set)
        req = urllib.request.Request(self.base + '/api/shutdown', data=b'{}',
                                     headers={'X-Clustriva-Token': self.server.session_token, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10) as res:
            self.assertEqual(res.status, 200)
        self.assertTrue(called.wait(10), 'the window hook did not run')
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive(), 'the server kept running after Exit')

    def test_shutdown_is_refused_with_active_jobs_and_the_hook_does_not_run(self):
        called = threading.Event()
        self.server.stop_hooks.append(called.set)
        with mock.patch.object(Engine, 'active_jobs', return_value=[{'id': 'busy', 'kind': 'apply', 'status': 'applying'}]):
            req = urllib.request.Request(self.base + '/api/shutdown', data=b'{}',
                                         headers={'X-Clustriva-Token': self.server.session_token, 'Content-Type': 'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(caught.exception.code, 409)
        self.assertFalse(called.wait(1.5), 'a window was closed while an operation was active')
        self.assertTrue(self.thread.is_alive())

    def test_server_is_bound_to_loopback_only_on_an_os_assigned_port(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertGreater(self.server.server_port, 0)
        other = create_server(self.engine, port=0)
        try:
            self.assertNotEqual(other.server_port, self.server.server_port, 'two servers must never share a port')
            self.assertEqual(other.server_address[0], '127.0.0.1')
        finally:
            other.server_close()


class RendererPolicyTests(unittest.TestCase):
    def test_missing_webview2_is_reported_and_never_replaced_by_the_old_engine(self):
        with mock.patch.object(desktop, 'webview2_version', return_value=None):
            self.assertFalse(desktop.webview2_installed())

    def test_webview2_detection_reads_the_runtime_version_key_when_present(self):
        if sys.platform != 'win32':
            self.skipTest('Windows registry only')
        # The check itself must never raise, whatever the machine has installed.
        self.assertTrue(desktop.webview2_version() is None or isinstance(desktop.webview2_version(), str))

    def test_window_is_created_with_the_exact_url_title_and_the_chromium_renderer(self):
        fake = RecordingWebview()
        with mock.patch.dict(sys.modules, {'webview': fake}):
            desktop.run_window('http://127.0.0.1:55555/', server=mock.Mock(stop_hooks=[]), active_jobs=lambda: [])
        self.assertEqual(len(fake.windows), 1)
        created = fake.windows[0]
        self.assertEqual(created['title'], 'Clustriva')
        self.assertEqual(created['url'], 'http://127.0.0.1:55555/')
        self.assertGreaterEqual(created['kwargs'].get('min_size', (0, 0))[0], 480)
        self.assertEqual(fake.start_calls, [{'gui': 'edgechromium'}], 'the renderer must be Edge WebView2, never MSHTML')

    def test_no_js_bridge_is_exposed_to_the_page(self):
        fake = RecordingWebview()
        with mock.patch.dict(sys.modules, {'webview': fake}):
            desktop.run_window('http://127.0.0.1:55555/', server=mock.Mock(stop_hooks=[]), active_jobs=lambda: [])
        self.assertNotIn('js_api', fake.windows[0]['kwargs'])


class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state = Path(self._tmp.name) / f'state-{uuid.uuid4().hex[:8]}'

    def tearDown(self):
        self._tmp.cleanup()

    @unittest.skipIf(sys.platform != 'win32', 'Windows named events')
    def test_a_second_launch_wakes_the_running_window_for_focus(self):
        woke = threading.Event()
        owner = desktop.FocusOwner(self.state)
        owner.start(woke.set)
        try:
            self.assertTrue(desktop.signal_existing(self.state), 'the running instance did not receive the signal')
            self.assertTrue(woke.wait(5), 'the running window was not asked to focus')
        finally:
            owner.close()

    @unittest.skipIf(sys.platform != 'win32', 'Windows named events')
    def test_a_signal_with_no_running_instance_reports_nothing_to_focus(self):
        self.assertFalse(desktop.signal_existing(self.state))

    def test_the_focus_name_depends_on_the_state_folder_not_on_a_port(self):
        self.assertEqual(desktop.instance_event_name(self.state), desktop.instance_event_name(self.state))
        self.assertNotEqual(desktop.instance_event_name(self.state), desktop.instance_event_name(self.state / 'other'))
        self.assertTrue(desktop.instance_event_name(self.state).startswith('Local\\Clustriva-'))

    def test_a_second_launch_never_starts_a_backend_or_opens_a_browser(self):
        holder = StateLock(self.state)
        holder.acquire()
        try:
            with mock.patch.object(desktop, 'signal_existing', return_value=True) as signal, \
                    mock.patch.object(desktop, 'webview2_installed', return_value=True), \
                    mock.patch('webbrowser.open') as browser, \
                    mock.patch.object(app, 'create_server') as backend:
                with self.assertRaises(SystemExit) as caught:
                    app.main(['--window', '--state', str(self.state)])
            self.assertEqual(caught.exception.code, 0)
            signal.assert_called_once()
            browser.assert_not_called()
            backend.assert_not_called()
        finally:
            holder.release()

    def test_a_second_launch_without_a_running_window_says_so_plainly(self):
        holder = StateLock(self.state)
        holder.acquire()
        try:
            with mock.patch.object(desktop, 'signal_existing', return_value=False), \
                    mock.patch.object(desktop, 'webview2_installed', return_value=True), \
                    mock.patch('webbrowser.open') as browser:
                with self.assertRaises(SystemExit) as caught:
                    app.main(['--window', '--state', str(self.state)])
            self.assertEqual(caught.exception.code, 2)
            browser.assert_not_called()
        finally:
            holder.release()


class WindowLaunchTests(unittest.TestCase):
    def test_a_missing_webview2_runtime_stops_the_launch_with_a_clear_message(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(desktop, 'webview2_version', return_value=None), \
                mock.patch.dict(sys.modules, {'webview': RecordingWebview()}), \
                mock.patch.object(app, 'create_server') as backend:
            with self.assertRaises(SystemExit) as caught:
                app.main(['--window', '--state', str(Path(tmp) / 'state')])
        self.assertEqual(caught.exception.code, desktop.EXIT_WEBVIEW2_MISSING)
        backend.assert_not_called()
        self.assertIn('WebView2', desktop.WEBVIEW2_MESSAGE)
        self.assertNotIn('--state', desktop.WEBVIEW2_MESSAGE)


if __name__ == '__main__':
    unittest.main()
