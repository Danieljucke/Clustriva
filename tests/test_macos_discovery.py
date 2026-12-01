from pathlib import Path
import tempfile
import unittest
from unittest import mock

from src.core import audio_matching
from src.core import engine
from src.core.server import quick_folders, status_info


class MacOSDiscoveryTests(unittest.TestCase):
    def test_quick_folders_use_movies_on_macos(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            (home / 'Movies').mkdir()
            (home / 'Videos').mkdir()
            with mock.patch('src.core.server.sys.platform', 'darwin'), \
                    mock.patch('src.core.server.Path.home', return_value=home):
                folders = quick_folders()
        self.assertEqual(folders, [
            {'name': 'Movies', 'path': str(home / 'Movies')},
            {'name': 'Videos', 'path': str(home / 'Videos')},
        ])

    def test_bare_fpcalc_falls_back_to_standard_macos_locations(self):
        def which(value):
            return value if value == '/opt/homebrew/bin/fpcalc' else None
        with mock.patch.object(audio_matching.sys, 'platform', 'darwin'), \
                mock.patch.object(audio_matching.shutil, 'which', side_effect=which):
            self.assertEqual(audio_matching.find_fpcalc('fpcalc'), '/opt/homebrew/bin/fpcalc')

    def test_bare_fpcalc_does_not_resolve_from_the_working_directory(self):
        with mock.patch.object(audio_matching.sys, 'platform', 'linux'), \
                mock.patch.object(audio_matching.shutil, 'which', return_value=None), \
                mock.patch.object(Path, 'is_file', side_effect=AssertionError('CWD lookup')):
            with self.assertRaises(RuntimeError):
                audio_matching.find_fpcalc('fpcalc')

    def test_explicit_fpcalc_path_does_not_switch_to_macos_fallback(self):
        with mock.patch.object(audio_matching.sys, 'platform', 'darwin'), \
                mock.patch.object(audio_matching.shutil, 'which', return_value=None), \
                mock.patch.object(Path, 'is_file', return_value=False):
            with self.assertRaises(RuntimeError):
                audio_matching.find_fpcalc('/custom/missing/fpcalc')

    def test_dependency_probe_uses_runtime_fpcalc_resolution(self):
        with mock.patch.object(audio_matching, 'find_fpcalc', return_value='/opt/local/bin/fpcalc'):
            self.assertTrue(engine._probe_dependencies()['chromaprint_fpcalc'])
        with mock.patch.object(audio_matching, 'find_fpcalc', side_effect=RuntimeError('missing')):
            self.assertFalse(engine._probe_dependencies()['chromaprint_fpcalc'])

    def test_status_exposes_the_runtime_platform(self):
        fake_engine = mock.Mock()
        fake_engine.dependencies.return_value = {}
        with mock.patch('src.core.server.sys.platform', 'darwin'), \
                mock.patch('src.core.server.install_availability', return_value={}):
            self.assertEqual(status_info(fake_engine)['platform'], 'darwin')


if __name__ == '__main__':
    unittest.main()
