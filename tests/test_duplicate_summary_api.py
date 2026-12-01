"""Smart Groups read API: keeper recommendation, recoverable-byte estimates and whole-result summary.

RED first: these tests describe the additive contract before the implementation exists. All files live in
temporary folders; no real library or default state database is used.
"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src.core import keeper
from src.core.engine import Engine
from src.core.server import create_server


class KeeperPolicyTests(unittest.TestCase):
    def test_keeper_order_is_deterministic_and_follows_neutral_policy(self):
        # Policy neutral-v1 (see tests/test_keeper_policy.py): a numeric name ranks last, a Music folder gives
        # no advantage, and the remaining order is the deterministic full-path tie-break.
        base = Path(tempfile.gettempdir()) / 'clustriva-keeper-unit'
        descriptive = base / 'Holiday beach photo.jpg'
        numbered = base / '12345.jpg'
        in_music = base / 'Music' / 'Holiday beach photo.jpg'
        longer = base / 'folder-with-a-much-longer-name' / 'Holiday beach photo.jpg'
        ranked = keeper.rank([numbered, in_music, longer, descriptive])
        self.assertEqual(ranked[-1], numbered)
        self.assertNotEqual(ranked[0], in_music)
        self.assertEqual(keeper.recommend([numbered, descriptive]), descriptive)
        self.assertEqual(keeper.rank([descriptive, numbered]), keeper.rank([numbered, descriptive]))
        self.assertIsNone(keeper.recommend([]))


class DuplicateSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-dupsum-')
        base = Path(self.tmp.name)
        self.src, self.state = base / 'in', base / 'state'
        self.src.mkdir()
        self.engine = Engine(self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def _copies(self, name, count, size=2048, folder_prefix='c'):
        paths = []
        for index in range(count):
            folder = self.src / f'{folder_prefix}{index}'
            folder.mkdir(exist_ok=True)
            path = folder / f'{name}.bin'
            path.write_bytes((name.encode() * (size // len(name) + 1))[:size])
            paths.append(path)
        return paths

    def _duplicate_job(self):
        return self.engine.duplicates_sync(self.src)['id']

    def test_items_report_keeper_copy_count_and_recoverable_bytes(self):
        self._copies('alpha', 3, size=1000)
        jid = self._duplicate_job()
        page = self.engine.duplicate_groups(jid, 1, 30)
        self.assertEqual(len(page['items']), 1)
        item = page['items'][0]
        self.assertEqual(item['copies'], 3)
        self.assertEqual(item['recoverable_bytes'], 2000)
        self.assertIsNotNone(item['keeper'])
        self.assertIn(item['keeper'], item['files'])
        self.assertEqual(item['missing'], 0)
        self.assertEqual(item['tier'], 'exact')

    def test_quarantine_keeps_exactly_the_recommended_keeper(self):
        paths = self._copies('beta', 3, size=500)
        jid = self._duplicate_job()
        recommended = keeper.recommend(paths)
        item = self.engine.duplicate_groups(jid, 1, 30)['items'][0]
        # macOS may expose the same temporary path through /var and /private/var.
        self.assertEqual(Path(item['keeper']).resolve(), recommended.resolve())
        self.engine.quarantine_exact(jid, 'QUARANTINE ' + jid)
        remaining = [p for p in paths if p.exists()]
        self.assertEqual(remaining, [recommended])

    def test_hard_links_are_counted_once(self):
        first = self._copies('gamma', 1, size=800)[0]
        extra_dir = self.src / 'linked'
        extra_dir.mkdir()
        try:
            os.link(first, extra_dir / 'gamma.bin')
        except OSError as exc:
            self.skipTest(f'hard links unavailable: {exc}')
        separate = self._copies('gamma', 2, size=800, folder_prefix='d')[1]
        jid = self._duplicate_job()
        item = self.engine.duplicate_groups(jid, 1, 30)['items'][0]
        # Four paths (c0, linked, d0, d1) but three distinct file identities: the hard-linked pair counts once.
        self.assertEqual(item['copies'], 4)
        self.assertEqual(item['identities'], 3)
        self.assertEqual(item['recoverable_bytes'], 1600)
        self.assertTrue(separate.exists())

    def test_missing_copies_are_reported_and_not_counted(self):
        paths = self._copies('delta', 3, size=600)
        jid = self._duplicate_job()
        paths[1].unlink()
        item = self.engine.duplicate_groups(jid, 1, 30)['items'][0]
        self.assertEqual(item['missing'], 1)
        self.assertEqual(item['recoverable_bytes'], 600)

    def test_summary_covers_every_group_not_only_the_visible_page(self):
        for index in range(7):
            self._copies(f'group{index:02d}', 2, size=100 * (index + 1), folder_prefix=f'g{index}_')
        jid = self._duplicate_job()
        page = self.engine.duplicate_groups(jid, 1, 2)
        self.assertEqual(len(page['items']), 2)
        summary = page['summary']
        self.assertEqual(summary['groups'], 7)
        self.assertEqual(summary['recoverable_bytes'], sum(100 * (i + 1) for i in range(7)))
        self.assertFalse(summary['guaranteed_free_space'])
        self.assertEqual(summary['basis'], 'exact_sha256_groups_identity_checked')

    def test_reading_the_summary_changes_no_file_or_job(self):
        paths = self._copies('epsilon', 2, size=300)
        jid = self._duplicate_job()
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
        status_before = self.engine.get_job(jid)['status']
        self.engine.duplicate_groups(jid, 1, 30)
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in paths], before)
        self.assertEqual(self.engine.get_job(jid)['status'], status_before)

    def test_large_result_set_is_summarised_in_bounded_batches(self):
        jid = self.engine._new_job('duplicates', self.src, None, {})
        self.engine._set(jid, status='completed')
        rows = [(jid, f'{i:064x}', 1000, json.dumps([str(self.src / f'missing{i}-a.bin'), str(self.src / f'missing{i}-b.bin')]))
                for i in range(3000)]
        with self.engine._db() as db:
            db.executemany('INSERT INTO dup_groups(job_id,digest,size,files) VALUES(?,?,?,?)', rows)
        started = time.perf_counter()
        page = self.engine.duplicate_groups(jid, 1, 100)
        elapsed = time.perf_counter() - started
        self.assertEqual(page['total'], 3000)
        self.assertEqual(len(page['items']), 100)
        self.assertEqual(page['summary']['groups'], 3000)
        self.assertEqual(page['summary']['missing_files'], 6000)
        self.assertEqual(page['summary']['recoverable_bytes'], 0)
        self.assertLess(elapsed, 30, f'summary took {elapsed:.1f}s for 3000 groups')

    def test_duplicates_endpoint_refuses_requests_without_the_session_token(self):
        self._copies('zeta', 2, size=100)
        jid = self._duplicate_job()
        server = create_server(self.engine, port=0)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/api/duplicates?job={jid}'
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(url, timeout=10)
            self.assertEqual(caught.exception.code, 403)
            request = urllib.request.Request(url, headers={'X-Clustriva-Token': server.session_token})
            with urllib.request.urlopen(request, timeout=10) as response:
                body = json.loads(response.read())
            self.assertIn('summary', body)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    unittest.main()
