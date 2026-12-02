"""Loopback-only authenticated web interface for Clustriva.

The local HTTP API never enables cross-origin requests and requires an unpredictable
per-process CSRF/session header. The process does not bind to LAN interfaces.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import urllib.parse

from .. import __version__ as APP_VERSION
from .engine import Engine, ValidationError
from . import cleanup, error_codes, holding, locate, process
from .media import detect_video_parts, merge_videos
from .installers import InstallManager, availability as install_availability
from .schedules import ScheduleManager

def pick_folder():
    """Show a native local folder dialog; never trust text typed by a webpage."""
    try:
        downloads = Path.home() / 'Downloads'
        initial = downloads if downloads.is_dir() else Path.home()
        if sys.platform == 'darwin':
            # Tk on macOS can abort the process when created in an HTTP worker.
            script = """on run argv
    try
        set startFolder to POSIX file (item 1 of argv) as alias
        set pickedFolder to choose folder with prompt "Choose Clustriva folder" default location startFolder
        return POSIX path of pickedFolder
    on error number -128
        return ""
    end try
end run"""
            result = process.run(
                ['/usr/bin/osascript', '-e', script, str(initial)],
                capture_output=True, check=True,
            )
            return result.stdout.decode('utf-8').removesuffix('\n') or None

        import tkinter as tk
        from tkinter import filedialog
        root=tk.Tk()
        root.withdraw()
        root.attributes('-topmost',True)
        try:
            picked=filedialog.askdirectory(parent=root,title='Choose Clustriva folder',mustexist=True,initialdir=initial)
        finally:
            root.destroy()
        return picked or None
    except Exception as exc:
        raise ValidationError('Native folder chooser unavailable. Enter an absolute folder path.') from exc

MAX_BODY=32768
INDEX=Path(__file__).resolve().parents[1] / 'public' / 'index.html'
# Extra interface files, added to the page when it is served so that features can live outside index.html.
EXTRAS=(('style',INDEX.parent/'css'/'features.css'),('script',INDEX.parent/'js'/'features.js'))


def extras() -> str:
    return ''.join(f'<{tag}>\n{path.read_text("utf-8")}\n</{tag}>\n' for tag,path in EXTRAS if path.is_file())


def quick_folders():
    home = Path.home()
    names = ('Downloads', 'Documents', 'Desktop', 'Pictures', 'Music')
    names += ('Movies', 'Videos') if sys.platform == 'darwin' else ('Videos',)
    return [
        {'name': name, 'path': str(home / name)}
        for name in names
        if (home / name).is_dir()
    ]


def suggested_destination(source):
    folder = Path(source).expanduser().resolve()
    if not folder.is_dir() or folder == Path(folder.anchor):
        raise ValidationError('Choose an existing folder')
    destination = Path.home().resolve() / 'Organized' / folder.name
    if destination == folder or destination.is_relative_to(folder) or folder.is_relative_to(destination):
        destination = folder.with_name(folder.name + ' - Organized')
    if destination.resolve() != destination:
        raise ValidationError('The suggested folder was redirected. Choose a destination under More options.')
    return str(destination)


def open_job_folder(job):
    destination = job['destination'] if job['kind'] == 'organize' else job['source']
    if not destination or not Path(destination).is_dir():
        raise ValidationError('This folder is no longer available')
    if sys.platform == 'win32':
        os.startfile(destination)
    else:
        opener = 'open' if sys.platform == 'darwin' else 'xdg-open'
        process.run([opener, destination], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=True)


def capabilities_for(deps: dict) -> dict:
    """Feature flags derived from detected tools. A media feature is reported only when its tools are present."""
    return {
        'organizer': True,
        'exact_duplicates': True,
        'reversible_quarantine': True,
        'image_similarity_review': True,
        'picture_subject_ai': False,
        'acoustic_similarity': bool(deps.get('chromaprint_fpcalc')),
        'video_merging': bool(deps.get('ffmpeg') and deps.get('ffprobe')),
        'automatic_authorized_rules': True,
    }


def status_info(engine: Engine) -> dict:
    deps = engine.dependencies()
    return {'ok': True, 'version': APP_VERSION, 'local': True, 'platform': sys.platform,
            'capabilities': capabilities_for(deps), 'dependencies': deps,
            'installers': install_availability()}


def create_server(engine: Engine,port:int=0):
    installer=InstallManager()
    schedules=ScheduleManager(engine)
    synchronous_kinds={'/api/video-merge':'video','/api/restore':'restore','/api/recovery/run':'recovery'}
    disk=cleanup.ScanService()
    active_requests={}
    active_lock=threading.Lock()

    def active_jobs():
        with active_lock:
            requests=list(active_requests.values())
        removing=[{'id':'removal','kind':'cleanup','status':'running'}] if disk.removal_running() else []
        return engine.active_jobs()+requests+removing

    class Handler(BaseHTTPRequestHandler):
        server_version='Clustriva/0.6'
        sys_version=''

        def log_message(self, format, *args):
            # Do not log user file paths or query strings to stdout.
            pass

        def _secure(self):
            host=self.headers.get('Host','')
            expected=f'127.0.0.1:{self.server.server_port}'
            if host != expected:return False
            origin=self.headers.get('Origin')
            if origin and origin!=f'http://{expected}':return False
            return True

        def _json(self,obj,status=200):
            self._send(json.dumps(obj,ensure_ascii=False).encode('utf-8'),'application/json; charset=utf-8',status)

        def _send(self,content,mime,status=200):
            self.send_response(status)
            self.send_header('Content-Type',mime)
            self.send_header('Content-Length',str(len(content)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Cross-Origin-Resource-Policy','same-origin')
            self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
            self.end_headers()
            self.wfile.write(content)

        def _api_auth(self):
            return self._secure() and secrets.compare_digest(self.headers.get('X-Clustriva-Token',''),self.server.session_token)

        def _param(self,params,key,default=None):
            return params.get(key,[default])[0]

        def do_GET(self):
            if not self._secure():self._json({'error':'Forbidden host or origin'},403);return
            route=urllib.parse.urlsplit(self.path)
            if route.path in ('/','/index.html'):
                html=INDEX.read_text('utf-8').replace('</head>',
                    '<script>window.__clustrivaLocalToken='+json.dumps(self.server.session_token)+';</script></head>',1).replace('__APP_VERSION__',APP_VERSION)
                head,end,tail=html.rpartition('</body>')
                html=head+extras()+end+tail
                self._send(html.encode('utf-8'),'text/html; charset=utf-8');return
            if not route.path.startswith('/api/'):
                self._json({'error':'Not found'},404);return
            if not self._api_auth():self._json({'error':'Session authorization required'},403);return
            params=urllib.parse.parse_qs(route.query)
            try:
                if route.path=='/api/status':
                    self._json(status_info(engine))
                elif route.path=='/api/jobs':self._json({'jobs':engine.recent_jobs(),
                    'latest_reversible':engine.latest_reversible_job(),'interrupted_scans':engine.interrupted_scans()})
                elif route.path=='/api/cleanup':
                    self._json(disk.status())
                elif route.path=='/api/holding':
                    self._json(holding.summary(engine))
                elif route.path=='/api/removal':
                    self._json(disk.removal_status())
                elif route.path=='/api/videos':
                    self._json(engine.video_groups(self._param(params,'job'),self._param(params,'page','1'),
                                                   self._param(params,'limit','15')))
                elif route.path=='/api/folders':self._json({'folders':quick_folders()})
                elif route.path=='/api/media-preview':
                    from .preview_media import preview_media
                    content, mime = preview_media(
                        engine, self._param(params, 'job'), self._param(params, 'page', '1'),
                        self._param(params, 'item'), self._param(params, 'member'),
                        limit=self._param(params, 'limit', '30'),
                    )
                    self._send(content, mime)
                elif route.path=='/api/organizer-summary':
                    self._json(engine.organizer_summary(self._param(params,'job')))
                elif route.path=='/api/rules':self._json({'rules':engine.list_rules()})
                elif route.path=='/api/schedules':self._json({'schedules':schedules.list()})
                elif route.path.startswith('/api/installation/'):
                    job=installer.get(route.path[len('/api/installation/'):])
                    if job.get('status')=='completed':Engine.invalidate_dependencies()  # the new tool must show at once
                    self._json({'job':job})
                elif route.path.startswith('/api/jobs/'):
                    self._json({'job':engine.get_job(route.path[len('/api/jobs/'):])})
                elif route.path=='/api/plan':
                    self._json(engine.list_plan(self._param(params,'job'),self._param(params,'page','1'),
                                                self._param(params,'limit','50'),self._param(params,'status'),
                                                self._param(params,'q'),self._param(params,'sort','order')))
                elif route.path=='/api/audio':
                    self._json(engine.audio_matches(self._param(params,'job'),self._param(params,'page','1'),
                                                        self._param(params,'limit','30')))
                elif route.path=='/api/images':
                    self._json(engine.image_groups(self._param(params,'job'),self._param(params,'page','1'),
                                                        self._param(params,'limit','30')))
                elif route.path=='/api/duplicates':
                    self._json(engine.duplicate_groups(self._param(params,'job'),self._param(params,'page','1'),
                                                       self._param(params,'limit','30')))
                elif route.path=='/api/rule/preview':
                    self._json(engine.get_preview(self._param(params,'preview',''),self._param(params,'page','1'),
                                                  self._param(params,'limit','50')))
                elif route.path=='/api/recovery':
                    # Read-only: reports unfinished operations and what reconciliation would do.
                    self._json(engine.recovery_status(self._param(params,'job'),self._param(params,'page','1'),
                                                      self._param(params,'limit','50')))
                else:self._json({'error':'Not found'},404)
            except (ValidationError,ValueError,TypeError) as exc:self._json({'error':str(exc)},400)
            except Exception:self._json({'error':'Unexpected server error'},500)

        def do_POST(self):
            if not self._api_auth():self._json({'error':'Session authorization required'},403);return
            if self.headers.get('Content-Type','').split(';')[0].strip()!='application/json':
                self._json({'error':'JSON required'},415);return
            operation=None
            try:
                count=int(self.headers.get('Content-Length','0'))
                if not 0<count<=MAX_BODY:raise ValidationError('Request too large or empty')
                data=json.loads(self.rfile.read(count))
                if not isinstance(data,dict):raise ValidationError('Expected a JSON object')
                route=urllib.parse.urlsplit(self.path).path
                if route in synchronous_kinds:
                    operation=secrets.token_hex(8)
                    with active_lock:
                        active_requests[operation]={'id':operation,'kind':synchronous_kinds[route],'status':'running'}
                if route=='/api/scan':
                    source=data['source']
                    destination=data['destination'] if 'destination' in data else suggested_destination(source)
                    out={'job':engine.start_scan(source,destination,data.get('options',{}))}
                elif route=='/api/scan-duplicates':out={'job':engine.start_duplicates(data['source'])}
                elif route=='/api/scan-videos':out={'job':engine.start_videos(data['source'])}
                elif route=='/api/cleanup/scan':
                    disk.start(data.get('root') or str(Path.home()),home=Path.home(),temp=Path(tempfile.gettempdir()),
                               state=engine.state_dir)
                    out={'started':True}
                elif route=='/api/cleanup/cancel':
                    disk.cancel();out={'cancelled':True}
                elif route=='/api/cleanup/delete':
                    disk.start_delete(data.get('items'),data.get('mode'),data.get('confirmation',''),
                                      home=Path.home(),state=engine.state_dir)
                    out={'started':True}
                elif route=='/api/holding/empty':
                    jobs,mode,phrase=data.get('jobs'),data.get('mode'),data.get('confirmation','')
                    if mode not in holding.PHRASES:raise ValidationError('Choose what to empty')
                    count=holding.count_held(engine,jobs)
                    if phrase!=holding.PHRASES[mode]%count:raise ValidationError('Removal confirmation mismatch')
                    disk.remover.start('holding',mode,len(jobs),count,
                        lambda progress,keep_going:holding.purge(engine,jobs,mode,phrase,progress=progress,keep_going=keep_going))
                    out={'started':True}
                elif route=='/api/removal/cancel':
                    disk.cancel_removal();out={'cancelled':True}
                elif route=='/api/removal/dismiss':
                    disk.remover.dismiss();out={'dismissed':True}
                elif route=='/api/scan-images':out={'job':engine.start_images(data['source'])}
                elif route=='/api/scan-audio':out={'job':engine.start_audio(data['source'])}
                elif route=='/api/pick-folder':out={'folder':pick_folder()}
                elif route=='/api/locate-folder':out={'folder':locate.locate_folder(data.get('name'),data.get('children'),Path.home())}
                elif route=='/api/open-job-folder':
                    open_job_folder(engine.get_job(data['job']))
                    out={'opened':True}
                elif route=='/api/install':out={'job':installer.start(data['tool'],data.get('confirmation',''))}
                elif route=='/api/video-detect':out={'groups':[{**g,'parts':[str(p) for p in g['parts']]} for g in detect_video_parts(data['source'])]}
                elif route=='/api/video-merge':out={'result':merge_videos(data['parts'],data['output'],data.get('confirmation',''))}
                elif route=='/api/rule/save':out={'rule':engine.save_rule(data['job'],data.get('confirmation',''))}
                elif route=='/api/rule/run':out={'job':engine.run_rule(data['rule'],data.get('preview',''),data.get('confirmation',''))}
                elif route=='/api/rule/preview':
                    # Compatible contract: waits briefly (default 2 s, max 30 s) for small previews to finish;
                    # large previews return 'building' at once and are polled with GET.
                    wait=min(max(float(data.get('wait',2.0)),0.0),30.0)
                    pv=engine.start_preview(data['rule'])['preview']
                    out=engine.wait_for_preview(pv['id'],timeout=wait)
                elif route=='/api/rule/preview/cancel':out={'preview':engine.cancel_preview(data['preview'])['preview']}
                elif route=='/api/rule/revoke':out={'rule':engine.revoke_rule(data['rule'])}
                elif route=='/api/schedules/save':
                    out={'schedule':schedules.save(data['rule'],data.get('cadence'),
                                                   enabled=data.get('enabled'),schedule_id=data.get('schedule'),
                                                   upsert_rule=True)}
                elif route=='/api/schedules/delete':out={'deleted':schedules.delete(data['schedule'])}
                elif route=='/api/scan/resume':out={'job':engine.resume_interrupted_scan(data['job'])}
                elif route=='/api/command':out={'job':engine.command(data['job'],data['action'])}
                elif route=='/api/authorize':out={'job':engine.authorize(data['job'],data.get('confirmation',''))}
                elif route=='/api/apply':out={'result':engine.apply_plan(data['job'],data.get('confirmation',''))}
                elif route=='/api/restore':
                    job=engine.get_job(data['job'])
                    result=engine.restore(data['job'],data.get('confirmation','')) if job['kind']=='organize' else engine.restore_duplicates(data['job'],data.get('confirmation',''))
                    out={'result':result}
                elif route=='/api/set-aside-similar':
                    out={'result':engine.set_aside_similar(data['job'],data.get('confirmation',''),data.get('choices'))}
                elif route=='/api/quarantine':
                    out={'result':engine.quarantine_exact(data['job'],data.get('confirmation',''),data.get('digests'),
                                                         excluded_digests=data.get('excluded_digests'),keepers=data.get('keepers'))}
                elif route=='/api/recovery/run':out={'result':engine.recover(data['job'],data.get('confirmation',''),data['action'])}
                elif route=='/api/shutdown':
                    active=active_jobs()
                    if active:
                        self._json({'error':'Clustriva has active operations. Cancel them or wait for them to finish before exiting.','active':active},409);return
                    self._json({'stopping':True})
                    threading.Thread(target=self.server.request_stop,daemon=True).start()
                    return
                else:self._json({'error':'Not found'},404);return
                self._json(out)
            except (KeyError,ValueError,TypeError,ValidationError) as exc:self._json({'error':str(exc),'code':error_codes.classify(str(exc))},400)
            except Exception:self._json({'error':'Unexpected server error'},500)
            finally:
                if operation:
                    with active_lock:
                        active_requests.pop(operation,None)

        def do_OPTIONS(self):self._json({'error':'CORS disabled'},405)

    class Server(ThreadingHTTPServer):
        def serve_forever(self, poll_interval=0.5):
            schedules.start()
            try:
                super().serve_forever(poll_interval)
            finally:
                schedules.stop()

    server=Server(('127.0.0.1',port),Handler)
    server.session_token=secrets.token_urlsafe(32)
    server.active_jobs=active_jobs
    # Callbacks run before the server stops (the native window registers its destroy here). Exit and the
    # window's close button both reach request_stop, so there is one shutdown path.
    server.stop_hooks=[]
    def request_stop():
        for hook in list(server.stop_hooks):
            try:hook()
            except Exception:pass
        server.shutdown()
    server.request_stop=request_stop
    return server
