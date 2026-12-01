"""Silent child-process launches.

Every external tool Clustriva starts (ffprobe, ffmpeg, fpcalc, installers) goes through `run`. On Windows that
means no console window is created for the child, so the user never sees a terminal. Calls keep shell=False
and pass argument lists, so no shell wrapper or quoting layer is introduced.

Output is captured by the caller with explicit limits; this module does not accumulate output itself.
"""
import os
import subprocess

CREATE_NO_WINDOW = 0x08000000  # Windows: run a console program without creating a console window
SW_HIDE = 0


def silent_kwargs():
    """Keyword arguments that stop a child from opening a console window (empty off Windows)."""
    if os.name != 'nt':
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = SW_HIDE
    return {'creationflags': CREATE_NO_WINDOW, 'startupinfo': startup}


def run(argv, **kwargs):
    """subprocess.run with shell=False and no console window. Caller options apply on top."""
    if 'shell' in kwargs and kwargs['shell']:
        raise ValueError('shell=True is not allowed for Clustriva child processes')
    kwargs.pop('shell', None)
    merged = {**silent_kwargs(), **kwargs}
    if 'creationflags' in kwargs and os.name == 'nt':
        merged['creationflags'] = CREATE_NO_WINDOW | kwargs['creationflags']
    return subprocess.run(argv, shell=False, **merged)
