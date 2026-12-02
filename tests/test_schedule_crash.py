"""Exercise schedule recovery with a separate process that exits without cleanup."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from src.core.engine import Engine
from src.core.schedules import ScheduleManager


class ScheduleCrashTests(unittest.TestCase):
    def test_recovers_building_preview_after_tick_returned_then_process_exited(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'Downloads'
            source.mkdir()
            (source / 'after-tick.pdf').write_bytes(b'disposable file')
            destination = root / 'Organized'
            state = root / 'state'
            engine = Engine(state)
            job = engine.scan_sync(source, destination, {})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            rule = engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
            child_code = """
import os, sys
from pathlib import Path
from src.core.engine import Engine
from src.core.schedules import ScheduleManager

manager = ScheduleManager(Engine(Path(sys.argv[1])))
schedule = manager.save(sys.argv[2], {'type':'interval','seconds':60}, now=1000)
event = manager.tick(now=schedule['next_run'])[0]
assert event['status'] == 'preview_started'
with manager.engine._db() as db:
    db.execute('UPDATE rule_previews SET expires=0 WHERE preview_id=?', (event['preview_id'],))
os._exit(24)
"""
            env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_TEST_PREVIEW_DELAY': '30'}
            result = subprocess.run([sys.executable, '-c', child_code, str(state), rule['id']],
                                    env=env, check=False, timeout=20)
            self.assertEqual(result.returncode, 24)

            reopened = Engine(state)
            manager = ScheduleManager(reopened)
            events = manager.tick(now=1061)
            self.assertEqual(events[0]['status'], 'preview_resumed')
            scheduled = manager.list()[0]
            preview = reopened.wait_for_preview(scheduled['last_preview_id'], timeout=10)['preview']
            self.assertEqual(preview['status'], 'open')
            self.assertGreater(preview['expires'], time.time())
            with reopened._db() as db:
                count = db.execute('SELECT count(*) FROM rule_previews WHERE rule_id=?',
                                   (rule['id'],)).fetchone()[0]
            self.assertEqual(count, 1)
            self.assertTrue((source / 'after-tick.pdf').is_file())
            self.assertFalse(destination.exists())

    def test_recovers_after_preview_is_committed_but_before_receipt_is_recorded(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'Downloads'
            source.mkdir()
            (source / 'example.pdf').write_bytes(b'disposable file')
            destination = root / 'Organized'
            state = root / 'state'
            engine = Engine(state)
            job = engine.scan_sync(source, destination, {})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            rule = engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
            child_code = """
import os, sys
from pathlib import Path
from src.core.engine import Engine
from src.core.schedules import ScheduleManager

manager = ScheduleManager(Engine(Path(sys.argv[1])))
manager.save(sys.argv[2], {'type':'interval','seconds':60}, now=1000)
manager._finish = lambda *args, **kwargs: os._exit(23)
manager.tick(now=1060)
"""
            env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_TEST_PREVIEW_DELAY': '30'}
            result = subprocess.run([sys.executable, '-c', child_code, str(state), rule['id']],
                                    env=env, check=False, timeout=20)
            self.assertEqual(result.returncode, 23)

            reopened = Engine(state)
            manager = ScheduleManager(reopened)
            events = manager.tick(now=1061)
            self.assertEqual(len(events), 1)
            scheduled = manager.list()[0]
            self.assertEqual(scheduled['next_run'], 1120)
            preview = reopened.wait_for_preview(scheduled['last_preview_id'], timeout=10)['preview']
            self.assertEqual(preview['status'], 'open')
            with reopened._db() as db:
                count = db.execute('SELECT count(*) FROM rule_previews WHERE rule_id=?', (rule['id'],)).fetchone()[0]
            self.assertEqual(count, 1)
            self.assertEqual(manager.tick(now=1061), [])
            self.assertTrue((source / 'example.pdf').is_file())
            self.assertFalse(destination.exists())
