"""Dependency-probe caching for GET /api/status.

Diagnosis (measured): each status request probed the executable PATH with
shutil.which (62 PATH entries, 6-13 ms per tool) and took 30 ms idle and 65 ms during a preview build.
The probe result is cached briefly and invalidated when an installation completes.
"""
import unittest
from unittest import mock

from src.core import engine as engine_module
from src.core.engine import Engine


class DependencyCacheTests(unittest.TestCase):
    def setUp(self):
        Engine.invalidate_dependencies()

    def tearDown(self):
        Engine.invalidate_dependencies()

    def test_repeated_status_probes_do_not_search_the_path_again(self):
        with mock.patch.object(engine_module.shutil, 'which', return_value=None) as which:
            first = Engine.dependencies()
            calls_after_first = which.call_count
            for _ in range(20):
                self.assertEqual(Engine.dependencies(), first)
        self.assertEqual(which.call_count, calls_after_first, 'cached results must not probe the PATH again')

    def test_cache_expires_after_its_time_to_live(self):
        with mock.patch.object(engine_module.shutil, 'which', return_value=None) as which:
            Engine.dependencies()
            calls = which.call_count
            with mock.patch.object(engine_module.time, 'monotonic',
                                   return_value=engine_module.time.monotonic() + engine_module.DEPENDENCY_TTL_SECONDS + 1):
                Engine.dependencies()
        self.assertGreater(which.call_count, calls)

    def test_invalidation_after_an_installation_reports_the_new_state(self):
        with mock.patch.object(engine_module.shutil, 'which', return_value=None):
            self.assertFalse(Engine.dependencies()['ffmpeg'])
        with mock.patch.object(engine_module.shutil, 'which', return_value='C:/tools/ffmpeg.exe'):
            self.assertFalse(Engine.dependencies()['ffmpeg'], 'still cached before invalidation')
            Engine.invalidate_dependencies()
            self.assertTrue(Engine.dependencies()['ffmpeg'])

    def test_returned_dictionary_is_a_copy(self):
        value = Engine.dependencies()
        value['ffmpeg'] = 'tampered'
        self.assertIn(Engine.dependencies()['ffmpeg'], (True, False))


if __name__ == '__main__':
    unittest.main()
