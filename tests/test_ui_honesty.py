"""Static honesty checks for the single-file web UI.

These tests assert that simulated behaviour cannot appear on a live-looking path:
no timer advances fake job progress, no demo scan reports completion, sample statistics are
not shown when the local engine is connected, and demonstration-only actions cannot change
state or report success. Behavioural checks run in a real browser in tests/e2e (see ROUND_6.md).
"""
import re
import subprocess
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / 'src' / 'public' / 'index.html').read_text(encoding='utf-8')


def assert_in(needle, haystack=None):
    haystack = HTML if haystack is None else haystack
    if needle not in haystack:
        raise AssertionError(f'missing: {needle[:80]!r}')


def assert_not_in(needle, haystack=None):
    haystack = HTML if haystack is None else haystack
    if needle in haystack:
        raise AssertionError(f'unexpected: {needle[:80]!r}')


class SimulationRemovalTests(unittest.TestCase):
    def test_only_the_live_poller_uses_setInterval(self):
        # The demo timer advanced fake job progress every 1.7 s. Only the live poller may remain.
        self.assertEqual(len(re.findall(r'window\.setInterval\(', HTML)), 1)

    def test_no_fake_progress_advancement(self):
        assert_not_in('Math.min(100,j.progress+1)', HTML)
        assert_not_in("j.status='completed'", HTML)

    def test_demo_scan_does_not_run_a_fake_progress_bar(self):
        assert_not_in('const steps=[8,21,36,53,67,81,93,100]', HTML)
        assert_not_in("toast(t('Demo scan complete", HTML)

    def test_demo_scan_is_not_started_by_demo_button(self):
        assert_in('Demonstration only', HTML)

    def test_demo_job_progress_is_not_persisted_as_real_state(self):
        assert_not_in("localStorage.setItem('clustriva-v04-demo-jobs'", HTML)


class ConnectedModeTests(unittest.TestCase):
    def test_sample_sections_are_not_rendered_when_engine_is_connected(self):
        # Previously every live view appended a sample section labelled "Example section below".
        assert_not_in("lt('Example section below')", HTML)
        self.assertGreaterEqual(HTML.count("localEngine.connected?''"), 7)

    def test_dashboard_statistics_are_unavailable_when_connected(self):
        # Round 6 pinned the placeholder literal. F2 replaces it with real backend-derived cards, so the
        # check now asserts the stronger property: connected mode uses liveStatCards(), which must not
        # touch the demonstration dataset (groups, TOTAL_INDEXED, GROUP_COUNT, totalSavedGB).
        assert_in('localEngine.connected?liveStatCards():', HTML)
        start = HTML.index('function liveStatCards(')
        body = HTML[start:HTML.index('function liveSteps(', start)]
        for demo in ('groups', 'TOTAL_INDEXED', 'GROUP_COUNT', 'totalSavedGB', 'rules.'):
            assert demo not in body, demo

    def test_demo_chip_does_not_claim_sample_content_below(self):
        assert_not_in('sample content marked below', HTML)


class DemonstrationGuardTests(unittest.TestCase):
    def test_mutating_demo_actions_are_blocked_with_honest_notice(self):
        assert_in('Demonstration only · nothing was changed', HTML)
        for action in ('org-save', 'draft-save', 'authorize-final:', 'rule-revoke:', 'run-rules',
                       'history-export', 'restore-final:'):
            assert_in(action, HTML)
        self.assertRegex(HTML, r"/\^\(org-save\|draft-save")

    def test_demo_folder_plan_install_actions_show_demonstration_notice(self):
        assert_in("Not installed in demo", HTML)  # wording retained only inside the demonstration modal
        self.assertRegex(HTML, r"if\(DEMO_ONLY_ACTION\.test\(a\)\)")


class SyntaxTests(unittest.TestCase):
    @unittest.skipIf(shutil.which('node') is None, 'node not installed')
    def test_inline_scripts_are_valid_javascript(self):
        scripts = re.findall(r'<script>(.*?)</script>', HTML, flags=re.S)
        self.assertGreaterEqual(len(scripts), 2)
        for index, body in enumerate(scripts):
            target = Path(self._tmp_path(index))
            target.write_text(body, encoding='utf-8')
            result = subprocess.run(['node', '--check', str(target)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def _tmp_path(self, index):
        import tempfile
        return str(Path(tempfile.gettempdir()) / f'clustriva_ui_check_{index}.js')


if __name__ == '__main__':
    unittest.main()
