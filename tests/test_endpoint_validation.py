"""The reopen endpoint file is untrusted input: only a plain loopback Clustriva address may ever be contacted or opened."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import main as app  # noqa: E402


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _serve(handler):
    server = HTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class EndpointValidationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, payload):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        (self.state / app.ENDPOINT_NAME).write_text(text, encoding='utf-8')

    def test_untrusted_addresses_are_never_contacted(self):
        hits = []

        class Recorder(_Quiet):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'Clustriva')

        server = _serve(Recorder)
        port = server.server_port
        try:
            bad = [
                f'http://127.0.0.1:{port}@evil.example/',      # userinfo trick: the real host is evil.example
                f'http://user:pass@127.0.0.1:{port}/',          # credentials in the URL
                f'http://localhost:{port}/',                    # only the literal loopback address is accepted
                f'http://[::1]:{port}/',
                f'http://127.0.0.2:{port}/',
                f'https://127.0.0.1:{port}/',
                f'http://127.0.0.1:{port}/path',
                f'http://127.0.0.1:{port}/?token=1',
                f'http://127.0.0.1:{port}/#frag',
                'http://evil.example:80/',
                'file:///C:/Windows/win.ini',
                'javascript:alert(1)',
                'http://127.0.0.1:0/',
                'http://127.0.0.1:99999/',
                'http://127.0.0.1:/',
                '', 'x',
            ]
            for url in bad:
                with self.subTest(url=url):
                    self._write({'url': url, 'pid': 1})
                    self.assertIsNone(app._running_session_url(self.state))
            self.assertEqual(hits, [], 'an untrusted endpoint caused a request to the local test server')
        finally:
            server.shutdown()
            server.server_close()

    def test_malformed_endpoint_files_are_ignored(self):
        for payload in ['not json', '[]', '"text"', '{}', '{"url": 5}', '{"url": null}', '{"url": ["http://127.0.0.1:1/"]}']:
            with self.subTest(payload=payload):
                self._write(payload)
                self.assertIsNone(app._running_session_url(self.state))
        (self.state / app.ENDPOINT_NAME).write_text('{"url": "http://127.0.0.1:1/", "pad": "' + 'x' * 100000 + '"}', encoding='utf-8')
        self.assertIsNone(app._running_session_url(self.state), 'an oversized endpoint file must be refused')

    def test_missing_endpoint_file_is_ignored(self):
        self.assertIsNone(app._running_session_url(self.state))

    def test_redirects_are_never_followed(self):
        target_hits = []

        class Target(_Quiet):
            def do_GET(self):
                target_hits.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'Clustriva')

        target = _serve(Target)

        class Redirector(_Quiet):
            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', f'http://127.0.0.1:{target.server_port}/stolen')
                self.end_headers()

        redirector = _serve(Redirector)
        try:
            self._write({'url': f'http://127.0.0.1:{redirector.server_port}/', 'pid': 1})
            self.assertIsNone(app._running_session_url(self.state))
            self.assertEqual(target_hits, [])
        finally:
            for s in (target, redirector):
                s.shutdown()
                s.server_close()

    def test_a_loopback_server_that_is_not_clustriva_is_refused(self):
        class Other(_Quiet):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'some other local service')

        other = _serve(Other)
        try:
            self._write({'url': f'http://127.0.0.1:{other.server_port}/', 'pid': 1})
            self.assertIsNone(app._running_session_url(self.state))
        finally:
            other.shutdown()
            other.server_close()

    def test_a_real_clustriva_address_is_accepted_and_returned_in_canonical_form(self):
        class Page(_Quiet):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'<html><title>Clustriva</title></html>')

        page = _serve(Page)
        try:
            port = page.server_port
            for given in (f'http://127.0.0.1:{port}/', f'http://127.0.0.1:{port}'):
                with self.subTest(given=given):
                    self._write({'url': given, 'pid': 1})
                    self.assertEqual(app._running_session_url(self.state), f'http://127.0.0.1:{port}/')
        finally:
            page.shutdown()
            page.server_close()


if __name__ == '__main__':
    unittest.main()
