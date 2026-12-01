"""Silent child processes.

RED first: a child launched through core.process must not own or see a visible console window. On Windows a
console program started with CREATE_NO_WINDOW reports GetConsoleWindow() == 0, so the child reads that value
to prove it has no window. Also locks the rule that no module launches children outside core.process.
"""
import os
import pathlib
import re
import subprocess
import sys
import unittest

from src.core import process

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'


class SilentProcessTests(unittest.TestCase):
    def test_child_process_has_no_visible_console_window(self):
        if os.name != 'nt':
            self.skipTest('Windows only')
        probe = 'import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())'
        result = process.run([sys.executable, '-c', probe], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '0', 'child process owns a visible console window')

    def test_silent_options_are_applied_on_windows(self):
        if os.name != 'nt':
            self.skipTest('Windows only')
        options = process.silent_kwargs()
        self.assertEqual(options['creationflags'] & process.CREATE_NO_WINDOW, process.CREATE_NO_WINDOW)
        self.assertEqual(options['startupinfo'].wShowWindow, process.SW_HIDE)

    def test_shell_true_is_refused(self):
        with self.assertRaises(ValueError):
            process.run(['cmd', '/c', 'echo hi'], shell=True)

    def test_output_and_exit_status_are_returned_to_the_caller(self):
        result = process.run([sys.executable, '-c', 'import sys; print("ok"); sys.exit(3)'],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout.strip(), 'ok')

    def test_no_module_launches_children_outside_the_helper(self):
        offenders = []
        pattern = re.compile(r'subprocess\.(run|Popen|call|check_output|check_call)\(')
        for path in SRC.rglob('*.py'):
            if path.name == 'process.py':
                continue
            text = path.read_text(encoding='utf-8')
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f'{path.relative_to(ROOT)}:{number}')
        self.assertEqual(offenders, [], 'launch children through core.process.run')


if __name__ == '__main__':
    unittest.main()
