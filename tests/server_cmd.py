"""Server launch command for the journey tests.

By default the tests start the development server with the current Python. When CLUSTRIVA_PACKAGED_EXE names a built
executable, the same journeys run against that packaged program instead, so the packaged build is tested with the
same browser evidence. Only the command changes; arguments, state folders and checks are identical.
"""
import os
import sys


def server_command(port, state):
    executable = os.environ.get('CLUSTRIVA_PACKAGED_EXE')
    base = [executable] if executable else [sys.executable, '-u', '-m', 'src']
    return base + ['--port', str(port), '--no-browser', '--state', str(state)]
