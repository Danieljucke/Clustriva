"""Windows entry used by Clustriva.pyw (run by pythonw.exe, so no console window is ever created).

pythonw has no stdout or stderr, so both are redirected to the application log. A startup failure shows a
plain-language message box (never silent) and is logged. Test mode never opens a dialog and never writes to
the default state folder.
"""
from __future__ import annotations

import ctypes
import io
import os
import sys

from . import main as app
from .core import logs

MESSAGES = {
    2: 'Clustriva is already running. Switch to the open Clustriva window, or close it and start again.',
    3: 'Clustriva did not start: the port is unavailable. Use another --port, or 0 for an automatic port.',
    4: 'Clustriva did not start: test mode requires an explicit --state folder.',
    5: 'Clustriva needs the Microsoft Edge WebView2 Runtime to show its window. Install it from Microsoft, then start Clustriva again.',
}
MB_ICONERROR = 0x10


def explain(code):
    """Plain-language text for an exit code ('' for success)."""
    if not code:
        return ''
    return MESSAGES.get(code, f'Clustriva stopped with an error (code {code}). See the log file in the state folder.')


class _LogStream(io.TextIOBase):
    """Text stream that sends each non-empty line to the logger and keeps a small tail for the dialog."""

    def __init__(self, logger, level='info'):
        self.logger = logger
        self.level = level
        self.tail = ''

    def write(self, text):
        self.tail = (self.tail + text)[-4000:]
        for line in text.splitlines():
            if line.strip():
                getattr(self.logger, self.level)(line)
        return len(text)

    def flush(self):
        return None


def dialog(text):
    """Show an error dialog on Windows. Suppressed in tests (CLUSTRIVA_NO_DIALOG or CLUSTRIVA_TEST_MODE)."""
    if os.name != 'nt' or os.environ.get('CLUSTRIVA_NO_DIALOG') or os.environ.get('CLUSTRIVA_TEST_MODE'):
        return False
    from .desktop import close_splash
    close_splash()  # an error message must not hide behind the start-up image
    ctypes.windll.user32.MessageBoxW(None, text, 'Clustriva', MB_ICONERROR)
    return True


def start(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    test_mode = bool(os.environ.get('CLUSTRIVA_TEST_MODE'))
    # Normal Windows use shows the native window. The browser is only for explicit development runs.
    # --no-browser means a headless backend (automated tests and scripts): it never opens a window.
    if not test_mode and not {'--browser', '--window', '--no-browser'} & set(argv):
        argv.append('--window')
    logger = None
    # Test mode without an explicit --state must not create logs in the default folder.
    if not (test_mode and '--state' not in argv):
        try:
            logger = logs.configure(app.build_parser().parse_args(argv).state)
        except (SystemExit, OSError):
            logger = None
    if logger is None:
        logger = logs.null_logger()
    stdout = _LogStream(logger, 'info')
    stderr = _LogStream(logger, 'error')
    sys.stdout, sys.stderr = stdout, stderr
    code = 0
    try:
        app.main(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    except Exception:
        logger.exception('Clustriva stopped unexpectedly')
        code = 1
    if code:
        message = explain(code)
        logger.error('exit code %s: %s', code, message)
        dialog(message or 'Clustriva stopped with an error. See the log file in the state folder.')
    sys.exit(code)
