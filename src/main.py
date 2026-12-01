from __future__ import annotations
import argparse
import json
import os
import sys
import threading
from pathlib import Path
import http.client
import urllib.request
from urllib.parse import urlsplit
import webbrowser
from .core.engine import Engine
from .core.server import create_server
from .core.instance_lock import StateLock, StateLockError


def default_state_dir():
    return Path.home()/'.clustriva'


class _StateAction(argparse.Action):
    """Stores --state and records that it was given explicitly (test runs must always say where)."""
    def __call__(self,parser,namespace,values,option_string=None):
        setattr(namespace,self.dest,values)
        namespace.state_explicit=True


def build_parser():
    parser=argparse.ArgumentParser(description='Clustriva local file manager')
    parser.add_argument('--port',type=int,default=0,help='Localhost port (0 = automatic)')
    parser.add_argument('--no-browser',action='store_true')
    # Native window (PyWebView + WebView2) is the Windows default through the launcher; --window selects it directly.
    parser.add_argument('--window',action='store_true',help='Show Clustriva in its own native window (Windows)')
    parser.add_argument('--browser',action='store_true',help='Development only: open the default browser instead')
    parser.add_argument('--state',type=Path,default=default_state_dir(),action=_StateAction,
                        help='SQLite/quarantine directory (default: ~/.clustriva)')
    return parser


def main(argv=None):
    args=build_parser().parse_args(argv)
    # Test and development runs must name a disposable state folder explicitly.
    if os.environ.get('CLUSTRIVA_TEST_MODE') and not getattr(args,'state_explicit',False):
        print('CLUSTRIVA_TEST_MODE is set: pass --state with a disposable folder. '
              'The default state folder is not used by tests.',file=sys.stderr,flush=True)
        raise SystemExit(4)
    if args.window:
        from . import desktop
        # Checked before anything touches the state folder. The shell never falls back to the old renderer.
        if not desktop.webview2_installed():
            print(desktop.WEBVIEW2_MESSAGE,file=sys.stderr,flush=True)
            raise SystemExit(desktop.EXIT_WEBVIEW2_MISSING)
    # Ownership comes first: nothing may open or migrate the database before this process owns the folder.
    lock=StateLock(args.state)
    try:
        lock.acquire()
    except StateLockError as exc:
        if args.window:
            # The running window is focused through a per-user event. No backend is started and no browser opens.
            from . import desktop
            if desktop.signal_existing(args.state):
                print('Clustriva is already running. Its window was brought to the front.',flush=True)
                raise SystemExit(0)
            print('Clustriva is already running but its window could not be reached.',file=sys.stderr,flush=True)
            raise SystemExit(2)
        # Another live process owns this state folder. Never touch its lock or database: only reopen its window.
        url=_running_session_url(args.state)
        if url:
            print('Clustriva is already running. Showing the open session: '+url,flush=True)
            if not args.no_browser:webbrowser.open(url)
            raise SystemExit(0)
        print('Clustriva is already running and could not be reached. Details: '+str(exc),file=sys.stderr,flush=True)
        raise SystemExit(2)
    try:
        if args.window:_serve_window(args)
        else:_serve(args)
    finally:
        lock.release()


def _serve_window(args):
    """Backend on an OS-assigned loopback port, shown in the native window. Blocks until the window closes or Exit runs."""
    from . import desktop
    engine=Engine(args.state)
    server=create_server(engine,port=0)
    url=f'http://127.0.0.1:{server.server_port}/'
    serving=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.25},name='clustriva-http',daemon=True)
    serving.start()
    focus=desktop.FocusOwner(args.state)
    on_focus=[]
    focus.start(lambda:on_focus and on_focus[0]())
    try:
        desktop.run_window(url,server=server,active_jobs=server.active_jobs,focus_holder=on_focus)
    finally:
        focus.close()
        server.request_stop()
        serving.join(10)
        server.server_close()


ENDPOINT_NAME='clustriva.endpoint'


def _write_endpoint(state,url):
    """Publish the local address (never the session token) so a second launch can reopen this session."""
    path=Path(state)/ENDPOINT_NAME
    path.write_text(json.dumps({'url':url,'pid':os.getpid()}),encoding='utf-8')
    return path


def _remove_endpoint(state):
    try:(Path(state)/ENDPOINT_NAME).unlink()
    except OSError:pass


MAX_ENDPOINT_BYTES=4096


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A published address must answer itself: a redirect is never followed."""
    def redirect_request(self,*args,**kwargs):return None


def loopback_address(value):
    """Canonical http://127.0.0.1:<port>/ for a plain loopback address, else None.

    The endpoint file lives in a user-writable folder, so its content is untrusted input. Only the exact literal host,
    plain http, a valid port and no credentials, path, query or fragment are accepted. The result is rebuilt from the
    parsed port, never copied from the input.
    """
    if not isinstance(value,str) or not value or len(value)>200:return None
    try:
        parts=urlsplit(value)
        port=parts.port
    except ValueError:return None
    if parts.scheme!='http' or parts.hostname!='127.0.0.1':return None
    if parts.username is not None or parts.password is not None or '@' in parts.netloc:return None
    if parts.path not in ('','/') or parts.query or parts.fragment:return None
    if port is None or not 1<=port<=65535 or parts.netloc!=f'127.0.0.1:{port}':return None
    return f'http://127.0.0.1:{port}/'


def _running_session_url(state):
    """The address of a live Clustriva server in this state folder, or None. Never contacts an untrusted address."""
    try:
        raw=(Path(state)/ENDPOINT_NAME).read_bytes()
        if len(raw)>MAX_ENDPOINT_BYTES:return None
        data=json.loads(raw.decode('utf-8'))
        if not isinstance(data,dict):return None
        url=loopback_address(data.get('url'))
        if url is None:return None
        # No proxy and no redirects: the request goes to this loopback port only.
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),_NoRedirect)
        with opener.open(url,timeout=2) as res:
            ok=res.status==200
            body=res.read(4096).decode('utf-8','replace')
        return url if ok and 'Clustriva' in body else None
    except (OSError,ValueError,TypeError,http.client.HTTPException):
        return None


def _serve(args):
    engine=Engine(args.state)
    try:
        server=create_server(engine,port=args.port)
    except OSError as exc:
        print(f'Clustriva could not listen on 127.0.0.1:{args.port}: {exc}. '
              'Choose another port with --port, or use 0 to select a free one.',file=sys.stderr,flush=True)
        raise SystemExit(3)
    url=f'http://127.0.0.1:{server.server_port}/'
    _write_endpoint(args.state,url)
    print('Clustriva local mode · '+url,flush=True)
    print('Files are not changed by scanning. Applying changes requires explicit authorization.',flush=True)
    if not args.no_browser:webbrowser.open(url)
    try:server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:print('\nClustriva stopped.')
    finally:
        server.server_close()
        _remove_endpoint(args.state)


if __name__=='__main__':main()
