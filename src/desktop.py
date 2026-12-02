"""Native Windows window for Clustriva (PyWebView on the Edge WebView2 renderer).

Architecture: Clustriva.exe -> launcher -> local backend (127.0.0.1, OS-assigned port) -> PyWebView window that loads
the exact URL of its own backend. The existing frontend is unchanged.

Decisions that matter for safety:

* The renderer is WebView2 only. PyWebView silently falls back to the deprecated MSHTML engine when WebView2 is
  missing, so the shell checks the runtime itself and refuses to start instead.
* No JavaScript bridge (no js_api) is given to the page; the page only talks to the authenticated local API.
* A second launch never starts a backend. It signals the running window through a per-user Windows event named after
  the state folder. The event carries no secret and no URL, and only focuses the window that already exists.
* The window's close button and Exit Clustriva share one policy: the page's existing exit action, which the server
  refuses while operations are active. Nothing is force-killed.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import threading
from pathlib import Path

WEBVIEW2_CLIENT_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
EXIT_WEBVIEW2_MISSING = 5
WEBVIEW2_MESSAGE = ('Clustriva needs the Microsoft Edge WebView2 Runtime to show its window. '
                    'Install it from Microsoft, then start Clustriva again.')
EXIT_SCRIPT = 'window.clustrivaRequestExit && window.clustrivaRequestExit()'
MIN_SIZE = (480, 560)


def webview2_version():
    """Installed WebView2 Runtime version, or None. Reads the same registry keys the runtime installer writes."""
    if sys.platform != 'win32':
        return None
    import winreg
    locations = (
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_CLIENT_GUID),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_CLIENT_GUID),
        (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_CLIENT_GUID),
    )
    for root, path in locations:
        try:
            with winreg.OpenKey(root, path) as key:
                version, _ = winreg.QueryValueEx(key, 'pv')
        except OSError:
            continue
        if isinstance(version, str) and version.strip() and version.strip() != '0.0.0.0':
            return version.strip()
    return None


def webview2_installed() -> bool:
    return webview2_version() is not None


# ---------------------------------------------------------------- single instance (per user session, per state folder)

def instance_event_name(state_dir) -> str:
    resolved = str(Path(state_dir).expanduser().resolve()).lower()
    return 'Local\\Clustriva-' + hashlib.sha256(resolved.encode('utf-8')).hexdigest()[:32]


class FocusOwner:
    """Owns the named event. The running instance waits on it on a background thread and calls on_focus."""

    def __init__(self, state_dir):
        if sys.platform != 'win32':
            raise NotImplementedError('single-instance focus uses a Windows event')
        self.name = instance_event_name(state_dir)
        self._handle = None
        self._stop = threading.Event()
        self._thread = None

    def start(self, on_focus) -> None:
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.CreateEventW.restype = ctypes.c_void_p
        kernel32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        handle = kernel32.CreateEventW(None, 0, 0, self.name)
        if not handle:
            raise OSError(ctypes.get_last_error(), 'could not create the focus event')
        self._handle = handle
        self._kernel32 = kernel32

        def wait_loop():
            while not self._stop.is_set():
                # 0 = signalled, 258 = WAIT_TIMEOUT; the timeout lets the thread notice shutdown.
                if kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 250) == 0:
                    try:
                        on_focus()
                    except Exception:
                        pass

        self._thread = threading.Thread(target=wait_loop, name='clustriva-focus', daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


def signal_existing(state_dir) -> bool:
    """Ask the running instance to focus its window. Returns False when no instance is listening."""
    if sys.platform != 'win32':
        return False
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    EVENT_MODIFY_STATE = 0x0002
    handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, 0, instance_event_name(state_dir))
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(ctypes.c_void_p(handle)))
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


# ---------------------------------------------------------------- close policy

def make_closing_handler(get_window, active_jobs, dispatch=None):
    """Handler for the window's closing event. Returns None to allow the close, False to block it.

    While operations are active the page is asked to run its own Exit action, which the server refuses and answers
    with the blocked panel and a way to Jobs. The window is never closed under an active operation.
    """
    run = dispatch or (lambda fn, *args: threading.Thread(target=fn, args=args, daemon=True).start())

    def on_closing():
        if not active_jobs():
            return None
        window = get_window()
        run(window.evaluate_js, EXIT_SCRIPT)
        return False

    return on_closing


# ---------------------------------------------------------------- window

def close_splash(*_):
    """Close the start-up image of the packaged app. Does nothing when running from source."""
    try:
        import pyi_splash  # provided by PyInstaller only
        pyi_splash.close()
    except Exception:
        pass


def forward_folder_drop(window, url, event):
    """Forward one existing native folder only to the current local page."""
    if window.get_current_url() != url:
        return
    time_stamp = event.get('timeStamp') if isinstance(event, dict) else None
    if type(time_stamp) not in (int, float) or not math.isfinite(time_stamp):
        return
    transfer = event.get('dataTransfer')
    files = transfer.get('files') if isinstance(transfer, dict) else None
    path = None
    if isinstance(files, list) and len(files) == 1 and isinstance(files[0], dict):
        value = files[0].get('pywebviewFullPath')
        if isinstance(value, str) and value:
            try:
                folder = Path(value)
                if folder.is_absolute() and folder.is_dir():
                    path = str(folder)
            except (OSError, ValueError):
                pass
    window.evaluate_js(
        f'if (window.location.href === {json.dumps(url)}) '
        'window.clustrivaNativeFolderDrop?.({token:window.__clustrivaLocalToken,'
        f'folder:{json.dumps(path)},timeStamp:{json.dumps(time_stamp)}}})'
    )


def bind_folder_drop(window, url):
    from webview.dom import DOMEventHandler

    area = window.dom.get_element('body')
    if area is not None and window.get_current_url() == url:
        area.events.drop += DOMEventHandler(
            lambda event: forward_folder_drop(window, url, event), prevent_default=True
        )
        window.evaluate_js(
            f'if (window.location.href === {json.dumps(url)}) window.clustrivaNativeDropEnabled = true'
        )


def run_window(url: str, server, active_jobs, focus_holder=None) -> None:
    """Create the Clustriva window on the exact backend URL and block until it closes.

    Must run on the main thread: PyWebView owns the GUI loop there.
    """
    import webview
    window = webview.create_window('Clustriva', url, width=1200, height=820, min_size=MIN_SIZE,
                                   background_color='#F6F6F4')
    # The packaged app shows a splash image while it starts; it goes away once the page is on screen.
    window.events.loaded += close_splash
    window.events.loaded += lambda *_: bind_folder_drop(window, url)
    holder = {'window': window}
    if focus_holder is not None:
        focus_holder.append(lambda: _bring_to_front(window))
    window.events.closing += make_closing_handler(lambda: holder['window'], active_jobs)
    server.stop_hooks.append(window.destroy)
    webview.start(gui='edgechromium')


def _bring_to_front(window) -> None:
    try:
        window.restore()
        window.show()
        window.on_top = True
        window.on_top = False
    except Exception:
        pass
