"""One authoritative application version (src/__init__.py), used by the server, the UI and the packaging."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import __version__  # noqa: E402


class VersionConsistencyTests(unittest.TestCase):
    def test_pyproject_matches_package_version(self):
        text = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
        self.assertEqual(match.group(1) if match else None, __version__)

    def test_ui_takes_version_from_server_placeholder_not_a_literal(self):
        html = (ROOT / 'src' / 'public' / 'index.html').read_text(encoding='utf-8')
        self.assertEqual(html.count("const APP_VERSION='__APP_VERSION__';"), 1)
        self.assertNotIn("UX_VERSION", html)
        self.assertNotRegex(html, r"const APP_VERSION='\d")

    def test_server_uses_package_version_and_contains_no_literal(self):
        server = (ROOT / 'src' / 'core' / 'server.py').read_text(encoding='utf-8')
        self.assertIn("from .. import __version__ as APP_VERSION", server)
        self.assertIn("replace('__APP_VERSION__',APP_VERSION)", server)
        self.assertNotIn("'0.6.0'", server)

    def test_packaging_reads_the_same_version(self):
        script = (ROOT / 'packaging' / 'build.ps1').read_text(encoding='utf-8')
        self.assertIn("src/__init__.py", script)


if __name__ == '__main__':
    unittest.main()
