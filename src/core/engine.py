"""Filesystem engines: explicit preview, authorization, copy-safe move, restore.

No destructive cleanup action is inferred from a filename or perceptual match.
All paths and plans are local; no external APIs.
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
import uuid
from collections import defaultdict
from typing import Any

from . import journal as jnl
from . import keeper
from . import process
from . import transfer
from . import windows_names
from .media_cache import MediaCache


class ValidationError(ValueError):
    pass


REGISTRY_FILE = Path(__file__).resolve().parents[1] / 'assets' / 'extension_registry_v0.5.json'
REGISTRY = json.loads(REGISTRY_FILE.read_text(encoding='utf-8'))
AMBIGUOUS = set(REGISTRY['ambiguous_extensions'])
EXTENSIONS = {}
for item in REGISTRY['groups']:
    for ext in item['extensions']:
        # Ambiguous extensions must never silently assume first match.
        if ext not in EXTENSIONS:
            EXTENSIONS[ext] = (item['root_folder'], item['subfolder_name'])

CONFIG_DEFAULT = {
    'orgDocs':'flat', 'orgVideoLength':'off', 'orgVideoDate':'off',
    'orgVideoOrder':'length', 'orgPictureDate':'off',
    'orgPictureCategory':'off', 'orgPictureOrder':'category',
    'orgShortSeconds':60, 'orgClassifyConfidence':80,
    'orgAcceptFsDates':'off',
}
ENUMS = {
    'orgDocs': {'flat','bytype'}, 'orgVideoLength':{'off','on'},
    'orgVideoDate':{'off','year','month'}, 'orgVideoOrder':{'length','date'},
    'orgPictureDate':{'off','year','month'}, 'orgPictureCategory':{'off','on'},
    'orgPictureOrder':{'category','date'}, 'orgAcceptFsDates':{'off','on'},
}


def Config(values: dict | None = None) -> dict:
    """Return a validated configuration with defaults, rejecting unknown keys."""
    ret = CONFIG_DEFAULT.copy()
    for k, v in (values or {}).items():
        if k not in ret:
            raise ValidationError('Unknown configuration: '+str(k))
        if k in ENUMS and v not in ENUMS[k]:
            raise ValidationError('Invalid configuration: '+k)
        ret[k] = v
    for key, lo, hi in [('orgShortSeconds',1,86400),('orgClassifyConfidence',50,100)]:
        if type(ret[key]) is not int or not lo <= ret[key] <= hi:
            raise ValidationError(f'{key} must be between {lo} and {hi}')
    return ret


def classify(filename: str) -> tuple[str,str,bool]:
    ext = Path(filename).suffix.casefold()
    if ext in AMBIGUOUS:
        return 'Other','Ambiguous',True
    folder, subtype = EXTENSIONS.get(ext,('Other','Other'))
    return folder, subtype, False


def plan_destination(filename: str, values: dict, meta: dict, destination: Path) -> Path:
    cfg = Config(values)
    name=Path(filename).name
    if not name or name in ('.','..') or '/' in filename or '\\' in filename:
        raise ValidationError('Expected a filename, not a path')
    root,subtype,_=classify(filename)
    parts=[root]
    if root=='Documents' and cfg['orgDocs']=='bytype':
        parts.append(subtype)
    def date_parts(which):
        if which=='off':return []
        year,month=meta.get('year'),meta.get('month')
        if not year or not (str(year).isdigit() and len(str(year))==4):return ['Unknown date']
        if which=='year':return [str(year)]
        if not month or not (str(month).isdigit() and 1<=int(month)<=12):return ['Unknown date']
        return [str(year),str(month).zfill(2)]
    if root=='Videos':
        d=date_parts(cfg['orgVideoDate'])
        if cfg['orgVideoLength']=='on':
            duration=meta.get('duration')
            length=['Unknown duration'] if duration is None else ['Short' if duration<=cfg['orgShortSeconds'] else 'Long']
        else:length=[]
        parts.extend((d+length) if cfg['orgVideoOrder']=='date' else (length+d))
    elif root=='Pictures':
        d=date_parts(cfg['orgPictureDate'])
        c=[] if cfg['orgPictureCategory']=='off' else [meta.get('category') or 'Uncategorized']
        parts.extend((d+c) if cfg['orgPictureOrder']=='date' else (c+d))
    return destination.joinpath(*parts,name)


def _is_inside(a: Path, b: Path) -> bool:
    return a==b or b in a.parents


def _check_roots(source, destination=None):
    s=Path(source).expanduser()
    if not s.is_dir() or s.is_symlink():raise ValidationError('Source must be an existing ordinary folder')
    s=s.resolve(strict=True)
    if destination is None:return s, None
    d=Path(destination).expanduser()
    if not d.is_absolute():raise ValidationError('Destination must be an absolute path')
    if d.is_symlink() or _is_junction(str(d)):
        raise ValidationError('Invalid destination directory')
    d=d.resolve()
    if _is_inside(s,d) or _is_inside(d,s):
        raise ValidationError('Source and destination must be distinct and not nested')
    if d.exists() and (not d.is_dir() or d.is_symlink()):raise ValidationError('Invalid destination directory')
    if s == Path(s.anchor) or d == Path(d.anchor):
        raise ValidationError('Choose a folder, not an entire disk root')
    return s,d


def _is_junction(path: str) -> bool:
    checker = getattr(os.path, 'isjunction', None)
    return bool(checker and checker(path))


def _safe_walk(root: Path, excluded: Path | tuple[Path, ...] | None = None):
    """Yield (path, stat) for ordinary files under root, one directory listing at a time.

    Symlinks, junctions and anything that resolves outside root are skipped. Entries carry cached
    stat data, so no extra filesystem call is needed per file. Memory is bounded by the largest
    directory listing, never by the whole library.
    """
    root = root.resolve(strict=True)
    if excluded is None:
        exclusions=()
    elif isinstance(excluded,Path):
        exclusions=(excluded.resolve(),)
    else:
        exclusions=tuple(path.resolve() for path in excluded)
    stack = [str(root)]
    while stack:
        directory = stack.pop()
        if any(_is_inside(Path(directory).resolve(), item) for item in exclusions):
            continue  # decided once per directory, not once per file
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            continue
        subdirectories = []
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if _is_junction(entry.path):
                        continue
                    child = Path(entry.path).resolve()
                    if not _is_inside(child, root) or any(_is_inside(child, item) for item in exclusions):
                        continue
                    subdirectories.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                yield Path(entry.path), entry.stat(follow_symlinks=False)
            except OSError:
                continue
        stack.extend(reversed(subdirectories))


def _media_probe(path: Path) -> dict:
    if not shutil.which('ffprobe'):return {}
    try:
        p=process.run(['ffprobe','-v','error','-show_entries','format=duration:format_tags=creation_time','-of','json',str(path)],
                         capture_output=True,text=True,timeout=20,check=True)
        obj=json.loads(p.stdout or '{}').get('format',{})
        data={}
        raw=obj.get('duration')
        if raw is not None and float(raw)>=0 and float(raw)<86400*365:
            data['duration']=float(raw)
        data['timestamp']=obj.get('tags',{}).get('creation_time')
        return data
    except (ValueError,subprocess.SubprocessError,OSError,KeyError,TypeError):return {}


def _photo_capture_time(path: Path):
    """Return (raw EXIF text, provenance) or (None, None). Reads the Exif sub-IFD where capture dates live."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            exif=im.getexif()
            sub=exif.get_ifd(0x8769)  # Exif IFD: DateTimeOriginal (36867) and DateTimeDigitized (36868)
            for source,tag,provenance in ((sub,36867,'exif_capture'),(sub,36868,'exif_capture'),(exif,306,'exif_datetime')):
                value=source.get(tag)
                if value:
                    return str(value),provenance
    except (ImportError,OSError,ValueError,TypeError,AttributeError):pass
    return None,None


def _date_parts(value):
    if not value:return None
    try:
        raw=str(value).strip().replace('Z','+00:00')
        if len(raw)>=10 and raw[4]==':' and raw[7]==':':raw=raw[:10].replace(':','-')
        parsed=dt.date.fromisoformat(raw[:10])
        if 1970<=parsed.year<=dt.date.today().year+1:
            return {'year':str(parsed.year),'month':f'{parsed.month:02d}'}
    except (ValueError,OverflowError):pass
    return None


def _filesystem_date(st):
    """Modification time as year/month, only when it is plausible. Never a capture date."""
    try:
        mtime=dt.datetime.fromtimestamp(st.st_mtime,tz=dt.timezone.utc).date()
    except (OverflowError,ValueError,OSError):return None
    if 1970<=mtime.year<=dt.date.today().year+1:
        return {'year':str(mtime.year),'month':f'{mtime.month:02d}'}
    return None


def _apply_filesystem_fallback(meta,notes,st,cfg):
    """Only an explicit user opt-in lets filesystem time organize a file by date. Otherwise: review."""
    fs_date=_filesystem_date(st)
    if fs_date and cfg['orgAcceptFsDates']=='on':
        meta.update(fs_date);meta['date_source']='filesystem_mtime'
        notes.append('Date from filesystem modification time (accepted by user)')
        return
    meta['date_source']='unknown'
    notes.append('Missing reliable date; filesystem modification time not accepted' if fs_date else 'Missing reliable date')


MEDIA_PARSER_VERSION=1


def _probe_video(path: Path):
    """(raw FFprobe fields, cacheable). Cacheable only when ffprobe exists, so a missing tool is never stored."""
    import shutil
    return _media_probe(path), shutil.which('ffprobe') is not None


def _probe_photo(path: Path):
    """(raw EXIF capture fields, cacheable). Cacheable only when Pillow is importable."""
    import importlib.util
    capture, provenance = _photo_capture_time(path)
    return {'capture': capture, 'provenance': provenance}, importlib.util.find_spec('PIL') is not None


def _cached_probe(cache, path: Path, st, kind: str, probe):
    if cache is not None:
        hit = cache.get(path, st, kind)
        if hit is not None:
            return hit
    data, cacheable = probe(path)
    if cache is not None and cacheable:
        cache.put(path, st, kind, data)
    return data


def _metadata(path: Path, st, folder: str, cfg: dict, cache=None) -> tuple[dict,list[str]]:
    meta={}; notes=[]
    needs_date=(folder=='Videos' and cfg['orgVideoDate']!='off') or (folder=='Pictures' and cfg['orgPictureDate']!='off')
    needs_length=folder=='Videos' and cfg['orgVideoLength']=='on'
    probed={}
    if folder=='Videos' and (needs_date or needs_length):
        probed=_cached_probe(cache,path,st,'video',_probe_video)
    if needs_length:
        if 'duration' in probed:meta['duration']=probed['duration']
        else:notes.append('Duration unavailable; verify manually')
    if needs_date:
        photo=_cached_probe(cache,path,st,'photo',_probe_photo) if folder=='Pictures' else {}
        capture=photo.get('capture');provenance=photo.get('provenance')
        embedded=_date_parts(capture)
        container=_date_parts(probed.get('timestamp')) if folder=='Videos' else None
        if embedded:
            meta.update(embedded);meta['date_source']=provenance
        elif container:
            meta.update(container);meta['date_source']='video_container'
        else:
            _apply_filesystem_fallback(meta,notes,st,cfg)
    if folder=='Pictures' and cfg['orgPictureCategory']=='on':
        # Rules on file details and pixels only. Unsure pictures are filed plainly, never guessed.
        from . import photo_categories
        found=_cached_probe(cache,path,st,'category',lambda p:(photo_categories.classify(p),photo_categories.available()))
        sure=found.get('category') and found.get('confidence',0)>=cfg['orgClassifyConfidence']
        meta['category']=found['category'] if sure else photo_categories.OTHER
        meta['category_reason']=found.get('reason')
    return meta,notes


PARTIAL_BYTES=64*1024


def _partial_fingerprint(path: Path, size: int) -> str:
    """Rejection filter only: first and last 64 KiB plus size. Never proof of equality.

    Files up to 128 KiB are read entirely, so for them the fingerprint is the whole content.
    """
    digest=hashlib.sha256(str(size).encode())
    with path.open('rb') as handle:
        if size<=2*PARTIAL_BYTES:
            digest.update(handle.read())
        else:
            digest.update(handle.read(PARTIAL_BYTES))
            handle.seek(max(0,size-PARTIAL_BYTES))
            digest.update(handle.read(PARTIAL_BYTES))
    return digest.hexdigest()


def _sha(path: Path):
    hashobj=hashlib.sha256()
    with path.open('rb') as fh:
        for block in iter(lambda:fh.read(1024*1024),b''):
            hashobj.update(block)
    return hashobj.hexdigest()


DEPENDENCY_TTL_SECONDS=10.0
_DEPENDENCY_LOCK=threading.Lock()
_DEPENDENCY_CACHE={'at':0.0,'value':None}


def _probe_dependencies():
    import importlib.util
    from . import audio_matching
    try:
        audio_matching.find_fpcalc('fpcalc')
        fpcalc_available=True
    except RuntimeError:
        fpcalc_available=False
    return {'ffmpeg':bool(shutil.which('ffmpeg')),'ffprobe':bool(shutil.which('ffprobe')),
            'chromaprint_fpcalc':fpcalc_available,
            'pillow':importlib.util.find_spec('PIL') is not None,
            'imagehash':importlib.util.find_spec('imagehash') is not None,
            'opencv':importlib.util.find_spec('cv2') is not None}


def _test_preview_hold():
    """Seconds a preview stays 'building' before its scan starts. Test runs only.

    Honoured only when CLUSTRIVA_TEST_MODE is set. It is read from the process environment, so no API
    request, page or stored rule can enable it.
    """
    if not os.environ.get('CLUSTRIVA_TEST_MODE'):return 0.0
    try:return max(0.0,min(60.0,float(os.environ.get('CLUSTRIVA_TEST_PREVIEW_DELAY','0'))))
    except ValueError:return 0.0


def _test_audio_delay():
    """Seconds an audio scan waits between files, so a test can pause or cancel a live scan. Test runs only.

    Honoured only when CLUSTRIVA_TEST_MODE is set; capped at 10 seconds per file.
    """
    if not os.environ.get('CLUSTRIVA_TEST_MODE'):return 0.0
    try:return max(0.0,min(10.0,float(os.environ.get('CLUSTRIVA_TEST_AUDIO_DELAY','0'))))
    except ValueError:return 0.0


class Engine:
    def __init__(self, state_dir: Path):
        self.state_dir=Path(state_dir).expanduser().resolve()
        self.state_dir.mkdir(parents=True,exist_ok=True)
        self.database=self.state_dir/'clustriva.sqlite3'
        self.lock=threading.RLock()
        self.controls={}
        self.workers={}
        self._local=threading.local()
        self._init_db()

    def _connect(self):
        db=sqlite3.connect(self.database,timeout=30)
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA busy_timeout=30000')
        # Journal durability: a committed phase must survive power loss, not only process exit.
        db.execute('PRAGMA synchronous=FULL')
        return db

    @contextmanager
    def _db(self):
        """One transaction: committed when the block ends, rolled back if it raises."""
        shared=getattr(self._local,'idle',None)
        if shared is not None:
            # Inside a batch, reuse its connection. A nested block finds it taken and opens its own,
            # so it still commits independently, exactly as outside a batch.
            self._local.idle=None
            try:
                with shared:
                    yield shared
            finally:
                self._local.idle=shared
            return
        db=self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def _batch(self):
        """Reuse one connection on this thread while many files are moved.

        Each journal step used to open its own connection, which cost far more than the step itself.
        Every block is still its own synchronous=FULL commit, so durability is unchanged.
        """
        if getattr(self._local,'idle',None) is not None:
            yield
            return
        db=self._connect()
        self._local.idle=db
        try:
            yield
        finally:
            self._local.idle=None
            db.close()

    def _init_db(self):
        with self._db() as db:
            # WAL is stored in the database file, so it is set once here and not on every connection
            # (re-sending it cost about 7 ms per journal step on Windows).
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT NOT NULL,status TEXT NOT NULL,source TEXT NOT NULL,destination TEXT,options TEXT,scanned INTEGER DEFAULT 0,ready INTEGER DEFAULT 0,review INTEGER DEFAULT 0,error TEXT,authorized INTEGER DEFAULT 0,created REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS plan(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id TEXT NOT NULL,source TEXT NOT NULL,destination TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,status TEXT NOT NULL,reason TEXT,metadata TEXT,UNIQUE(job_id,source));
              CREATE INDEX IF NOT EXISTS plan_job ON plan(job_id,id);
              CREATE TABLE IF NOT EXISTS operations(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id TEXT NOT NULL,source TEXT NOT NULL,destination TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,status TEXT NOT NULL,reason TEXT,UNIQUE(job_id,source));
              CREATE TABLE IF NOT EXISTS dup_files(job_id TEXT NOT NULL,source TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,digest TEXT);
              CREATE INDEX IF NOT EXISTS dup_size ON dup_files(job_id,size);
              CREATE TABLE IF NOT EXISTS dup_groups(job_id TEXT NOT NULL,digest TEXT NOT NULL,size INTEGER NOT NULL,files TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS image_groups(job_id TEXT NOT NULL,files TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS video_groups(job_id TEXT NOT NULL,files TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS audio_matches(job_id TEXT NOT NULL,file_a TEXT NOT NULL,file_b TEXT NOT NULL,kind TEXT NOT NULL,similarity REAL NOT NULL,duration_a REAL,duration_b REAL);
              CREATE INDEX IF NOT EXISTS dup_job ON dup_groups(job_id);
              CREATE INDEX IF NOT EXISTS img_job ON image_groups(job_id);
              CREATE INDEX IF NOT EXISTS audio_job ON audio_matches(job_id);
              CREATE TABLE IF NOT EXISTS rule_previews(preview_id TEXT PRIMARY KEY,rule_id TEXT NOT NULL,job_id TEXT NOT NULL,rule_fingerprint TEXT NOT NULL,plan_fingerprint TEXT NOT NULL,operation_count INTEGER NOT NULL,total_bytes INTEGER NOT NULL,review_count INTEGER NOT NULL,summary TEXT NOT NULL,created REAL NOT NULL,expires REAL NOT NULL,status TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS rule_previews_job ON rule_previews(job_id);
              CREATE TABLE IF NOT EXISTS rules(id TEXT PRIMARY KEY,source TEXT NOT NULL,destination TEXT NOT NULL,options TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL,last_run TEXT);
            ''')
            jnl.migrate(db)
            # Schema additions (idempotent, additive; existing rows keep NULL).
            if 'dest_key' not in {r[1] for r in db.execute('PRAGMA table_info(plan)')}:
                db.execute('ALTER TABLE plan ADD COLUMN dest_key TEXT')
            if 'stage' not in {r[1] for r in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN stage TEXT')
            # Audio files that look like audio but could not be fingerprinted (additive; existing rows read as 0).
            if 'unreadable' not in {r[1] for r in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN unreadable INTEGER NOT NULL DEFAULT 0')
            db.execute('CREATE INDEX IF NOT EXISTS plan_dest ON plan(job_id,dest_key)')
            # Set-aside of similar songs re-checks each file against what the scan saw (additive; old rows keep NULL).
            audio_columns={r[1] for r in db.execute('PRAGMA table_info(audio_matches)')}
            for column in ('size_a','mtime_a','size_b','mtime_b'):
                if column not in audio_columns:db.execute(f'ALTER TABLE audio_matches ADD COLUMN {column} INTEGER')
            # Folders an organization created, so that Undo can remove the ones it leaves empty.
            db.execute('CREATE TABLE IF NOT EXISTS created_dirs(job_id TEXT NOT NULL,path TEXT NOT NULL,UNIQUE(job_id,path))')
            db.execute('CREATE TABLE IF NOT EXISTS media_cache(path TEXT NOT NULL,kind TEXT NOT NULL,parser INTEGER NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,data TEXT NOT NULL,PRIMARY KEY(path,kind,parser))')
            db.execute("UPDATE jobs SET status='interrupted' WHERE status IN ('queued','running','paused')")
            # Filesystem-changing jobs are never left as an unusable 'interrupted' state: they need
            # explicit reconciliation. Jobs with unfinished journal rows also need it (e.g. restores).
            db.execute("UPDATE jobs SET status='needs_recovery' WHERE status IN ('applying','quarantining')")
            db.execute('UPDATE jobs SET status=\'needs_recovery\' WHERE id IN (SELECT DISTINCT job_id FROM journal WHERE phase IN (%s))'
                       % ','.join("'%s'" % p for p in jnl.UNFINISHED))

    def _new_job(self,kind,source,destination,options):
        jid=uuid.uuid4().hex[:12]
        with self._db() as db:
            db.execute('INSERT INTO jobs(id,kind,status,source,destination,options,created) VALUES(?,?,?,?,?,?,?)',
                       (jid,kind,'queued',str(source),str(destination) if destination else None,json.dumps(options),time.time()))
        self.controls[jid]={'pause':threading.Event(),'cancel':threading.Event()}
        return jid

    def _mark_running(self,jid,**fields):
        """Start a worker without overwriting a pause or cancel that arrived while the job was still queued."""
        control=self.controls.get(jid)
        if control and control['cancel'].is_set():status='cancelled'
        elif control and control['pause'].is_set():status='paused'
        else:status='running'
        self._set(jid,status=status,**fields)

    def _set(self,jid,**fields):
        if not fields:return
        with self._db() as db:
            db.execute('UPDATE jobs SET '+','.join(f'{k}=?' for k in fields)+' WHERE id=?',(*fields.values(),jid))

    def get_job(self,jid):
        with self._db() as db:
            r=db.execute('''SELECT jobs.*, EXISTS(SELECT 1 FROM rule_previews WHERE job_id=jobs.id) AS rule_preview
                FROM jobs WHERE id=?''',(jid,)).fetchone()
        if r is None:raise ValidationError('Unknown job')
        return {**dict(r),'options':json.loads(r['options'] or '{}')}

    def command(self,jid,action):
        if action not in ('pause','resume','cancel'):raise ValidationError('Unknown job command')
        job=self.get_job(jid)
        control=self.controls.get(jid)
        if not control or job['status'] not in ('queued','running','paused'):
            raise ValidationError('Job is no longer running')
        if action=='pause':control['pause'].set();self._set(jid,status='paused')
        if action=='resume':control['pause'].clear();self._set(jid,status='running')
        if action=='cancel':control['cancel'].set();control['pause'].clear();self._set(jid,status='cancelled')
        return self.get_job(jid)

    def resume_interrupted_scan(self,jid):
        """Restart an interrupted read-only scan from the beginning, retaining its job id.

        Scan tables are incremental work products, not checkpoints: keeping them would either
        duplicate results or make collision checks depend on an incomplete pre-crash view.  The
        claim, cleanup and progress reset therefore happen in one transaction before a new worker
        is exposed.  Filesystem-changing states are deliberately ineligible for this path; those
        continue to use journal recovery.
        """
        job=self.get_job(jid)
        if job['status']!='interrupted':
            raise ValidationError('Only an interrupted scan may be resumed')
        if job['kind'] not in ('organize','duplicates','images','audio','videos'):
            raise ValidationError('This interrupted job is not a resumable read-only scan')

        if job['kind']=='organize':
            options=Config(job['options'])
            source,destination=_check_roots(job['source'],job['destination'])
        else:
            options=job['options']
            source,_=_check_roots(job['source'])
            destination=None

        preview_id=None
        result_tables={
            'organize':('plan',),
            'duplicates':('dup_files','dup_groups'),
            'images':('image_groups',),
            'audio':('audio_matches',),
            'videos':('video_groups',),
        }
        with self._db() as db:
            claimed=db.execute('''UPDATE jobs SET status='queued',stage=NULL,scanned=0,ready=0,
                                  review=0,unreadable=0,error=NULL,authorized=0
                                  WHERE id=? AND status='interrupted' ''',(jid,)).rowcount
            if claimed!=1:
                raise ValidationError('Only an interrupted scan may be resumed')
            if job['rule_preview']:
                previews=db.execute("""SELECT p.preview_id FROM rule_previews p
                    JOIN rules r ON r.id=p.rule_id
                    WHERE p.job_id=? AND p.status='building' AND r.status='authorized'""",(jid,)).fetchall()
                if job['kind']!='organize' or len(previews)!=1:
                    raise ValidationError('Interrupted rule preview is no longer building and cannot be resumed')
                preview_id=previews[0]['preview_id']
            for table in result_tables[job['kind']]:
                db.execute(f'DELETE FROM {table} WHERE job_id=?',(jid,))

            self.controls[jid]={'pause':threading.Event(),'cancel':threading.Event()}
        if preview_id is not None:
            target=self._preview_worker
            args=(preview_id,jid,source,destination,options)
        elif job['kind']=='organize':
            target=self._scan_worker;args=(jid,source,destination,options)
        elif job['kind']=='duplicates':
            target=self._duplicates_worker;args=(jid,source)
        elif job['kind']=='images':
            target=self._images_worker;args=(jid,source)
        elif job['kind']=='videos':
            target=self._videos_worker;args=(jid,source)
        else:
            target=self._audio_worker;args=(jid,source)
        worker=threading.Thread(target=self._resumed_worker,args=(jid,target,args),daemon=True)
        self.workers[jid]=worker
        try:
            worker.start()
        except Exception as exc:
            self.workers.pop(jid,None)
            self.controls.pop(jid,None)
            error=f'Could not resume scan: {str(exc)[:400]}'
            self._set(jid,status='failed',stage='failed',error=error)
            if preview_id is not None:self._finish_preview(preview_id,'failed',{'error':error})
            raise
        return self.get_job(jid)

    def _resumed_worker(self,jid,target,args):
        """Settle unexpected worker escapes so a resumed job never remains queued forever."""
        try:
            target(*args)
        except Exception as exc:
            self._set(jid,status='failed',stage='failed',error=f'Unexpected error: {type(exc).__name__}: {str(exc)[:400]}')

    def _checkpoint(self,jid):
        control=self.controls[jid]
        while control['pause'].is_set() and not control['cancel'].is_set():time.sleep(.15)
        return not control['cancel'].is_set()

    def start_scan(self,source,destination,options):
        opts=Config(options);src,dst=_check_roots(source,destination)
        jid=self._new_job('organize',src,dst,opts)
        threading.Thread(target=self._scan_worker,args=(jid,src,dst,opts),daemon=True).start()
        return self.get_job(jid)

    def scan_sync(self,source,destination,options):
        opts=Config(options);src,dst=_check_roots(source,destination)
        jid=self._new_job('organize',src,dst,opts)
        self._scan_worker(jid,src,dst,opts)
        return self.get_job(jid)

    def _scan_worker(self,jid,src,dst,opts):
        """Incremental organizer scan. Destination collisions are checked through the indexed
        plan.dest_key column, so no set of all planned destinations is held in memory."""
        self._mark_running(jid,stage='scanning')
        count=ready=review=0
        try:
            with self._db() as db:
                cache=MediaCache(db,MEDIA_PARSER_VERSION)
                for path,st in _safe_walk(src,self.state_dir):
                    if not self._checkpoint(jid):break
                    root,_,ambiguous=classify(path.name)
                    meta,notes=_metadata(path,st,root,opts,cache)
                    target=plan_destination(path.name,opts,meta,dst)
                    manual=ambiguous or any(note.startswith(('Duration unavailable','Missing reliable','Visual categorization unavailable')) for note in notes)
                    if ambiguous:notes.append('Ambiguous extension: verify content')
                    unsafe=windows_names.target_problem(target)
                    if unsafe:
                        manual=True;notes.append('Unsafe destination name: '+unsafe)
                    dest_key=windows_names.collision_key(target)
                    earlier=db.execute('SELECT 1 FROM plan WHERE job_id=? AND dest_key=? LIMIT 1',(jid,dest_key)).fetchone()
                    if earlier is not None or target.exists() or target.is_symlink():
                        manual=True;notes.append('Destination collision')
                    status='review' if manual else 'ready'
                    db.execute('INSERT INTO plan(job_id,source,destination,size,mtime_ns,status,reason,metadata,dest_key) VALUES(?,?,?,?,?,?,?,?,?)',
                               (jid,str(path),str(target),st.st_size,st.st_mtime_ns,status,'; '.join(notes),json.dumps(meta),dest_key))
                    count+=1;ready+=int(not manual);review+=int(manual)
                    if count%500==0:
                        db.commit();self._set(jid,scanned=count,ready=ready,review=review)
                db.commit()
            final='cancelled' if self.controls[jid]['cancel'].is_set() else 'completed'
            self._set(jid,status=final,stage=final,scanned=count,ready=ready,review=review)
        except Exception as e:
            self._set(jid,status='failed',stage='failed',scanned=count,ready=ready,review=review,error=str(e)[:500])

    PLAN_SORTS={'order':'id','size_desc':'size DESC, id','path':'source COLLATE NOCASE, id'}
    PLAN_SEARCH_LIMIT=200

    def list_plan(self,jid,page=1,limit=50,status=None,q=None,sort='order'):
        """Paged organizer results. Optional read-only filters: status, q (source path substring) and sort.

        q is matched case-insensitively for ASCII text and treats LIKE wildcards (% and _) literally.
        """
        self.get_job(jid)
        page=int(page);limit=int(limit)
        if page<1 or not 1<=limit<=200:raise ValidationError('Invalid pagination')
        if status and status not in ('ready','review','moved','failed','restored'):raise ValidationError('Invalid filter')
        if sort not in self.PLAN_SORTS:raise ValidationError('Invalid sort')
        if q is not None:
            if not isinstance(q,str) or len(q)>self.PLAN_SEARCH_LIMIT:raise ValidationError('Search text is too long')
            q=q.strip()
        clauses=['job_id=?'];args=[jid]
        if status:clauses.append('status=?');args.append(status)
        if q:
            escaped=q.lower().replace(chr(92),chr(92)*2).replace('%',chr(92)+'%').replace('_',chr(92)+'_')
            clauses.append("lower(source) LIKE ? ESCAPE '"+chr(92)+"'");args.append(f'%{escaped}%')
        where=' WHERE '+' AND '.join(clauses)
        order=self.PLAN_SORTS[sort]
        with self._db() as db:
            total=db.execute('SELECT count(*) FROM plan'+where,args).fetchone()[0]
            rows=db.execute('SELECT id,source,destination,size,status,reason,metadata FROM plan'+where+f' ORDER BY {order} LIMIT ? OFFSET ?',args+[limit,(page-1)*limit]).fetchall()
        return {'total':total,'page':page,'limit':limit,'items':[{**dict(r),'metadata':json.loads(r['metadata'] or '{}')} for r in rows]}

    def organizer_summary(self,jid,sample_limit=3):
        """Return a compact organizer preview grouped by destination and review reason.

        Counts and byte totals are calculated by SQLite. Samples are deliberately bounded so a
        large library cannot turn the summary response into another per-file listing.
        """
        job=self.get_job(jid)
        if job['kind']!='organize':raise ValidationError('Organizer summary requires an organization job')
        sample_limit=int(sample_limit)
        if not 1<=sample_limit<=10:raise ValidationError('Invalid sample limit')
        destination_root=Path(job['destination'])

        def folder_for(value):
            try:
                relative=Path(value).relative_to(destination_root)
                return relative.parent.as_posix() if relative.parent!=Path('.') else '.'
            except (TypeError,ValueError):
                return '(outside destination)'

        def category_for(value):
            folder=folder_for(value)
            return folder.split('/',1)[0] if folder not in ('.','(outside destination)') else folder

        def basename(value):
            return Path(value).name

        with self._db() as db:
            db.create_function('summary_folder',1,folder_for,deterministic=True)
            db.create_function('summary_category',1,category_for,deterministic=True)
            db.create_function('summary_basename',1,basename,deterministic=True)
            ready_totals=db.execute('SELECT count(*) count,coalesce(sum(size),0) bytes FROM plan WHERE job_id=? AND status="ready"',(jid,)).fetchone()
            folders=db.execute('''SELECT summary_category(destination) category,summary_folder(destination) folder,
                count(*) count,coalesce(sum(size),0) bytes FROM plan
                WHERE job_id=? AND status="ready" GROUP BY category,folder ORDER BY category COLLATE NOCASE,folder COLLATE NOCASE''',(jid,)).fetchall()
            ready_samples=db.execute('''SELECT folder,sample FROM (SELECT summary_folder(destination) folder,
                summary_basename(source) sample,row_number() OVER (PARTITION BY summary_folder(destination) ORDER BY id) rank
                FROM plan WHERE job_id=? AND status="ready") WHERE rank<=? ORDER BY folder COLLATE NOCASE,rank''',(jid,sample_limit)).fetchall()
            review_totals=db.execute('SELECT count(*) count,coalesce(sum(size),0) bytes FROM plan WHERE job_id=? AND status="review"',(jid,)).fetchone()
            reasons=db.execute('''SELECT coalesce(nullif(reason,''),'Needs review') reason,count(*) count,
                coalesce(sum(size),0) bytes FROM plan WHERE job_id=? AND status="review"
                GROUP BY coalesce(nullif(reason,''),'Needs review') ORDER BY count DESC,reason COLLATE NOCASE''',(jid,)).fetchall()
            review_samples=db.execute('''SELECT reason,sample FROM (SELECT coalesce(nullif(reason,''),'Needs review') reason,
                summary_basename(source) sample,row_number() OVER (PARTITION BY coalesce(nullif(reason,''),'Needs review') ORDER BY id) rank
                FROM plan WHERE job_id=? AND status="review") WHERE rank<=? ORDER BY reason COLLATE NOCASE,rank''',(jid,sample_limit)).fetchall()
        samples_by_folder=defaultdict(list)
        for row in ready_samples:samples_by_folder[row['folder']].append(row['sample'])
        samples_by_reason=defaultdict(list)
        for row in review_samples:samples_by_reason[row['reason']].append(row['sample'])
        categories=[]
        for row in folders:
            if not categories or categories[-1]['category']!=row['category']:
                categories.append({'category':row['category'],'count':0,'bytes':0,'folders':[]})
            folder={'folder':row['folder'],'count':row['count'],'bytes':row['bytes'],
                    'samples':samples_by_folder[row['folder']]}
            categories[-1]['folders'].append(folder)
            categories[-1]['count']+=row['count'];categories[-1]['bytes']+=row['bytes']
        return {'ready':{'count':ready_totals['count'],'bytes':ready_totals['bytes'],'categories':categories},
                'review':{'count':review_totals['count'],'bytes':review_totals['bytes'],
                          'reasons':[{**dict(row),'samples':samples_by_reason[row['reason']]} for row in reasons]}}

    def authorize(self,jid,confirmation):
        job=self.get_job(jid)
        if job['kind']!='organize' or job['status']!='completed' or job['rule_preview']:
            raise ValidationError('Only a completed ordinary organization plan may be authorized')
        if confirmation!='AUTHORIZE '+jid:raise ValidationError('Authorization phrase mismatch')
        self._set(jid,authorized=1)
        return self.get_job(jid)

    def apply_plan(self,jid,confirmation,rule_id=None):
        with self.lock, self._batch():
            job=self.get_job(jid)
            if job['kind']!='organize' or job['status']!='completed' or not job['authorized']:
                raise ValidationError('Plan not authorized or not completed')
            if confirmation!='APPLY '+jid:raise ValidationError('Apply confirmation mismatch')
            if job['rule_preview']:
                with self._db() as db:
                    claimed=db.execute('SELECT 1 FROM rule_previews WHERE job_id=? AND rule_id=? AND status="consumed"',
                                       (jid,rule_id)).fetchone()
                if claimed is None:raise ValidationError('Run saved rule previews from Rules')
            # Revalidate root relationship before mutations, and never modify review entries.
            src_root,dst_root=_check_roots(job['source'],job['destination'])
            if (src_root,dst_root)!=(Path(job['source']),Path(job['destination'])):
                raise ValidationError('A folder changed after the preview. Scan again before moving files.')
            self._set(jid,status='applying')
            moved=failed=0
            try:
                last_id=0
                while True:
                    with self._db() as db:
                        rows=db.execute('SELECT * FROM plan WHERE job_id=? AND status="ready" AND id>? ORDER BY id LIMIT 250',(jid,last_id)).fetchall()
                    if not rows:break
                    last_id=rows[-1]['id']
                    for row in rows:
                        path,target=Path(row['source']),Path(row['destination'])
                        try:
                            if not _is_inside(path,src_root) or not _is_inside(target,dst_root):
                                raise ValidationError('Path left its authorized scope')
                            if path.is_symlink() or not path.is_file() or target.exists() or target.is_symlink():
                                raise ValidationError('Source disappeared or destination already exists')
                            st=path.stat(follow_symlinks=False)
                            if (st.st_size,st.st_mtime_ns)!=(row['size'],row['mtime_ns']):
                                raise ValidationError('Source changed after scan')
                            # Revalidate resolved parents to avoid silently following malicious symlink folders.
                            if not _is_inside(path.resolve(),src_root) or not _is_inside(target.parent.resolve(),dst_root):
                                raise ValidationError('Symlink or scope conflict')
                            self._execute_journaled(jid,'organize',path,target,st,rule_id=rule_id)
                            moved+=1
                        except Exception as exc:
                            failed+=1
                            with self._db() as db:
                                db.execute('UPDATE plan SET status="failed",reason=? WHERE id=? AND status="ready"',(str(exc)[:300],row['id']))
                                db.execute('UPDATE operations SET status="attention",reason=? WHERE job_id=? AND source=? AND status!="moved"',(str(exc)[:300],jid,str(path)))
            finally:
                self._settle_job(jid,'applied')
            return {'moved':moved,'failed':failed,'review':job['review'],'job_id':jid}

    # ----- Journal, reconciliation and recovery -----------------------------------
    # Concurrency model: every filesystem-changing public method holds self.lock (an RLock) for
    # its whole duration, so apply, quarantine, restore and recovery are serialized per process.
    # Read-only methods (status, pages, job listings) never take the lock.

    _UNFINISHED_SQL = ','.join("'%s'" % p for p in jnl.UNFINISHED)

    def _unfinished_count(self,db,jid):
        journal_rows=db.execute(f'SELECT count(*) FROM journal WHERE job_id=? AND phase IN ({self._UNFINISHED_SQL})',(jid,)).fetchone()[0]
        return journal_rows+self._legacy_count(db,jid)

    def _legacy_count(self,db,jid):
        # Operations left 'pending' by v0.6 have no journal row: they cannot be verified automatically.
        return db.execute('''SELECT count(*) FROM operations o WHERE o.job_id=? AND o.status="pending"
            AND NOT EXISTS (SELECT 1 FROM journal j WHERE j.job_id=o.job_id AND j.source=o.source AND j.destination=o.destination)''',(jid,)).fetchone()[0]

    def _refuse_if_unresolved(self,jid):
        with self._db() as db:
            if self._unfinished_count(db,jid):
                raise ValidationError('This job has unresolved operations. Run recovery first.')

    def _settle_job(self,jid,clean_status):
        with self._db() as db:
            status='needs_recovery' if self._unfinished_count(db,jid) else clean_status
            db.execute('UPDATE jobs SET status=? WHERE id=?',(status,jid))

    def _execute_journaled(self,jid,kind,source,destination,st,rule_id=None,expected_digest=None):
        """Commit a 'prepared' journal row, then run the verified no-clobber transfer."""
        op_id=uuid.uuid4().hex
        jnl.checkpoint('before_journal_commit')
        digest=transfer.sha256_file(source)
        if expected_digest is not None and (digest!=expected_digest or source.resolve()!=source):
            raise ValidationError('File changed after duplicate verification')
        now=time.time()
        op={'op_id':op_id,'source':str(source),'destination':str(destination),'size':st.st_size,
            'digest':digest,'src_identity':transfer.identity_from_stat(st),'attempt':1}
        with self._db() as db:
            if kind in ('organize','quarantine'):
                # The user-visible operation row is keyed by the moved file; it is written in the same
                # transaction as the journal row, so both exist or neither does.
                db.execute('''INSERT INTO operations(job_id,source,destination,size,mtime_ns,status) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(job_id,source) DO UPDATE SET destination=excluded.destination,size=excluded.size,
                    mtime_ns=excluded.mtime_ns,status="pending",reason=NULL''',
                           (jid,op['source'],op['destination'],st.st_size,st.st_mtime_ns,'pending'))
            db.execute('INSERT INTO journal(op_id,job_id,kind,phase,source,destination,size,digest,src_identity,attempt,rule_id,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (op_id,jid,kind,'prepared',op['source'],op['destination'],op['size'],digest,op['src_identity'],1,rule_id,now,now))
        jnl.checkpoint('after_prepare')
        if kind=='organize':self._note_new_folders(jid,destination.parent)
        transfer.execute_move(op,self._recorder(op_id),force_copy=transfer.forced_copy_requested())
        return op_id

    def _note_new_folders(self,jid,folder):
        missing=[]
        while not os.path.lexists(folder) and folder!=folder.parent:
            missing.append((jid,str(folder)));folder=folder.parent
        if missing:
            with self._db() as db:
                db.executemany('INSERT OR IGNORE INTO created_dirs(job_id,path) VALUES(?,?)',missing)

    def _remove_created_folders(self,jid):
        """After Undo: remove folders this job created, only when they are now empty (deepest first)."""
        with self._db() as db:
            paths=[r['path'] for r in db.execute('SELECT path FROM created_dirs WHERE job_id=?',(jid,))]
        for path in sorted(paths,key=len,reverse=True):
            try:
                if not os.path.islink(path) and not _is_junction(path):os.rmdir(path)  # refuses a non-empty folder
            except OSError:pass

    def _recorder(self,op_id):
        def record(phase,detail=None,temp=None):
            self._journal_record(op_id,phase,detail=detail,temp=temp)
        return record

    def _journal_record(self,op_id,phase,detail=None,temp=None):
        """Persist one phase. 'completed' and 'failed_safe' also update user-visible rows atomically."""
        if phase not in jnl.PHASES:raise ValueError('Unknown journal phase')
        with self._db() as db:
            db.execute('UPDATE journal SET phase=?,detail=COALESCE(?,detail),temp=COALESCE(?,temp),updated=? WHERE op_id=?',
                       (phase,detail,temp,time.time(),op_id))
            row=db.execute('SELECT * FROM journal WHERE op_id=?',(op_id,)).fetchone()
            if row is None:raise ValidationError('Unknown journal operation')
            if phase=='completed':self._apply_completion(db,row)
            if phase=='failed_safe':self._apply_failure(db,row,detail)

    @staticmethod
    def _apply_completion(db,row):
        if row['kind'] in ('organize','quarantine'):
            db.execute('UPDATE operations SET status="moved",reason=NULL WHERE job_id=? AND source=?',(row['job_id'],row['source']))
            if row['kind']=='organize':
                db.execute('UPDATE plan SET status="moved",reason=NULL WHERE job_id=? AND source=?',(row['job_id'],row['source']))
        else:
            # A restore moves the file back to its original path, which is the operation's destination.
            db.execute('UPDATE operations SET status="restored",reason=NULL WHERE job_id=? AND source=?',(row['job_id'],row['destination']))
            db.execute('UPDATE plan SET status="restored" WHERE job_id=? AND source=?',(row['job_id'],row['destination']))

    @staticmethod
    def _apply_failure(db,row,detail):
        if row['kind']=='organize':
            db.execute('UPDATE plan SET status="failed",reason=? WHERE job_id=? AND source=?',((detail or '')[:300],row['job_id'],row['source']))
            db.execute('UPDATE operations SET status="attention",reason=? WHERE job_id=? AND source=?',((detail or '')[:300],row['job_id'],row['source']))
        elif row['kind']=='quarantine':
            db.execute('UPDATE operations SET status="attention",reason=? WHERE job_id=? AND source=?',((detail or '')[:300],row['job_id'],row['source']))
        else:
            db.execute('UPDATE operations SET reason=? WHERE job_id=? AND source=?',((detail or '')[:300],row['job_id'],row['destination']))

    @staticmethod
    def _op_from_row(row,attempt=None):
        return {'op_id':row['op_id'],'source':row['source'],'destination':row['destination'],'size':row['size'],
                'digest':row['digest'],'src_identity':row['src_identity'],'attempt':attempt or row['attempt']}

    def _unfinished_page(self,jid,after_seq,limit):
        with self._db() as db:
            rows=db.execute(f'SELECT * FROM journal WHERE job_id=? AND phase IN ({self._UNFINISHED_SQL}) AND seq>? ORDER BY seq LIMIT ?',
                            (jid,after_seq,limit)).fetchall()
        return [dict(r) for r in rows]

    def recovery_status(self,jid,page=1,limit=50):
        """Read-only report with paged verification.

        * ``unresolved`` and ``counts_by_phase`` come from the journal index and are NOT verified
          against the filesystem (``counts_verified`` is False).
        * ``items`` contains one page only. Only those rows are classified, which reads and hashes
          their files at request time; each item carries ``verified: True``.
        * Nothing here changes files or the journal.
        """
        job=self.get_job(jid)
        page=int(page);limit=int(limit)
        if page<1 or not 1<=limit<=200:raise ValidationError('Invalid pagination')
        with self._db() as db:
            phase_rows=db.execute(f'SELECT phase,count(*) AS n FROM journal WHERE job_id=? AND phase IN ({self._UNFINISHED_SQL}) GROUP BY phase',(jid,)).fetchall()
            page_rows=db.execute(f'SELECT * FROM journal WHERE job_id=? AND phase IN ({self._UNFINISHED_SQL}) ORDER BY seq LIMIT ? OFFSET ?',
                                 (jid,limit,(page-1)*limit)).fetchall()
            legacy_total=self._legacy_count(db,jid)
            legacy=[dict(r) for r in db.execute('''SELECT source,destination,size,status FROM operations o WHERE o.job_id=? AND o.status="pending"
                AND NOT EXISTS (SELECT 1 FROM journal j WHERE j.job_id=o.job_id AND j.source=o.source AND j.destination=o.destination)
                ORDER BY id LIMIT 200''',(jid,)).fetchall()]
        counts={r['phase']:r['n'] for r in phase_rows}
        items=[]
        for row in page_rows:
            info=transfer.classify(dict(row))
            items.append({'op_id':row['op_id'],'kind':row['kind'],'phase':row['phase'],'attempt':row['attempt'],
                          'source':row['source'],'destination':row['destination'],'verified':True,**info})
        return {'api_version':2,'job':jid,'status':job['status'],'unresolved':sum(counts.values()),
                'counts_by_phase':counts,'counts':counts,'counts_verified':False,  # 'counts' is a deprecated alias of counts_by_phase (v1 meaning was per category)
                'page':page,'limit':limit,'items':items,
                'legacy_unjournaled':legacy_total,'legacy':legacy}

    def _retry(self,row):
        attempt=row['attempt']+1
        with self._db() as db:
            db.execute('UPDATE journal SET attempt=?,phase="prepared",updated=? WHERE op_id=?',(attempt,time.time(),row['op_id']))
        transfer.execute_move(self._op_from_row(row,attempt),self._recorder(row['op_id']),
                              force_copy=transfer.forced_copy_requested())

    def recover(self,jid,confirmation,action):
        """Explicit, confirmed reconciliation. Each action touches only what its classification allows.

        reconcile - journal-only completion where the destination verifies and the source is gone
        retry     - repeat a move whose source is intact and whose destination does not exist
        complete  - remove a source whose verified destination already exists (explicit consent)
        accept_legacy - mark v0.6 'pending' operations (no journal) as needing manual review
        Running an action twice is safe: finished rows are no longer unfinished.
        """
        with self.lock, self._batch():
            self.get_job(jid)
            if action not in ('reconcile','retry','complete','accept_legacy'):raise ValidationError('Unknown recovery action')
            if confirmation!='RECOVER '+jid:raise ValidationError('Recovery confirmation mismatch')
            summary={'reconciled':0,'retried':0,'completed':0,'accepted_legacy':0,'failed':0,'skipped':0}
            after=0
            while action!='accept_legacy':
                batch=self._unfinished_page(jid,after,200)
                if not batch:break
                for row in batch:
                    after=row['seq']
                    info=transfer.classify(row)
                    if info['action']!=action:
                        summary['skipped']+=1;continue
                    try:
                        if action=='reconcile':
                            self._journal_record(row['op_id'],'completed',detail='reconciled from filesystem state')
                            summary['reconciled']+=1
                        elif action=='retry':
                            self._retry(row);summary['retried']+=1
                        else:
                            transfer.complete_pending(self._op_from_row(row),self._recorder(row['op_id']))
                            summary['completed']+=1
                    except Exception:
                        summary['failed']+=1
            if action=='accept_legacy':
                with self._db() as db:
                    cur=db.execute('''UPDATE operations SET status="attention",reason="v0.6 interrupted operation: verify manually"
                        WHERE job_id=? AND status="pending"
                        AND NOT EXISTS (SELECT 1 FROM journal j WHERE j.job_id=operations.job_id AND j.source=operations.source AND j.destination=operations.destination)''',(jid,))
                    summary['accepted_legacy']=cur.rowcount
            status=self._settle_after_recovery(jid)
            with self._db() as db:
                remaining=self._unfinished_count(db,jid)
            return {'job':jid,'status':status,'remaining':remaining,**summary}

    def _settle_after_recovery(self,jid):
        job=self.get_job(jid)
        with self._db() as db:
            if self._unfinished_count(db,jid):
                status='needs_recovery'
            else:
                def count(sql):return db.execute(sql,(jid,)).fetchone()[0]
                ready=count('SELECT count(*) FROM plan WHERE job_id=? AND status="ready"')
                moved=count('SELECT count(*) FROM operations WHERE job_id=? AND status="moved"')
                restored=count('SELECT count(*) FROM operations WHERE job_id=? AND status="restored"')
                if job['kind']=='organize':
                    if ready:status='completed'
                    elif moved:status='applied'
                    elif restored:status='restored'
                    else:status='completed'
                else:
                    if moved:status='quarantined'
                    elif restored:status='restored'
                    else:status='completed'
            db.execute('UPDATE jobs SET status=? WHERE id=?',(status,jid))
        return status

    def restore(self,jid,confirmation):
        with self.lock, self._batch():
            job=self.get_job(jid)
            if job['kind']!='organize' or job['status'] not in ('applied','restored'):
                raise ValidationError('Job cannot be restored')
            if confirmation!='RESTORE '+jid:raise ValidationError('Restore phrase mismatch')
            self._refuse_if_unresolved(jid)
            root,destination_root=_check_roots(job['source'],job['destination'])
            if (root,destination_root)!=(Path(job['source']),Path(job['destination'])):
                raise ValidationError('A folder changed after the move. Restore cannot continue.')
            restored=failed=0
            with self._db() as db:
                rows=db.execute('SELECT * FROM operations WHERE job_id=? AND status="moved" ORDER BY id DESC',(jid,)).fetchall()
            for row in rows:
                source,target=Path(row['source']),Path(row['destination'])
                try:
                    if not target.is_file() or target.is_symlink() or source.exists() or source.is_symlink():
                        raise ValidationError('Restore collision or missing target')
                    st=target.stat(follow_symlinks=False)
                    if (st.st_size,st.st_mtime_ns)!=(row['size'],row['mtime_ns']):
                        raise ValidationError('Target changed after moving')
                    if (not _is_inside(source,root) or not _is_inside(target,destination_root)
                        or not _is_inside(source.parent.resolve(),root)
                        or not _is_inside(target.parent.resolve(),destination_root)):
                        raise ValidationError('Restore path outside its authorized folder')
                    self._execute_journaled(jid,'restore',target,source,st)
                    restored+=1
                except Exception as exc:
                    failed+=1
                    with self._db() as db:
                        db.execute('UPDATE operations SET reason=? WHERE id=?',(str(exc)[:300],row['id']))
            self._settle_job(jid,'restored' if failed==0 else 'applied')
            self._remove_created_folders(jid)
            return {'restored':restored,'failed':failed,'job_id':jid}

    def start_duplicates(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('duplicates',src,None,{'keeper_policy':keeper.POLICY_VERSION})
        threading.Thread(target=self._duplicates_worker,args=(jid,src),daemon=True).start()
        return self.get_job(jid)

    def duplicates_sync(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('duplicates',src,None,{'keeper_policy':keeper.POLICY_VERSION})
        self._duplicates_worker(jid,src)
        return self.get_job(jid)

    def _duplicates_worker(self,jid,source):
        """Exact duplicates in three filters: size, partial fingerprint, full SHA-256.

        The partial fingerprint (first and last 64 KiB plus size) is a rejection filter only. Groups
        are created only from equal full SHA-256 digests. Files are read one at a time (no parallel
        I/O), and size buckets are streamed by keyset pagination instead of being loaded at once.
        """
        self._mark_running(jid,stage='scanning')
        count=groups=0
        try:
            with self._db() as db:
                for path,st in _safe_walk(source,self.state_dir):
                    if not self._checkpoint(jid):break
                    db.execute('INSERT INTO dup_files(job_id,source,size,mtime_ns) VALUES(?,?,?,?)',(jid,str(path),st.st_size,st.st_mtime_ns))
                    count+=1
                    if count%500==0:db.commit();self._set(jid,scanned=count)
                db.commit()
            if self.controls[jid]['cancel'].is_set():self._set(jid,status='cancelled',scanned=count);return
            self._set(jid,stage='comparing')
            last=-1;cancelled=False
            with self._db() as db:  # one connection for the whole comparison phase
                while not cancelled:
                    sizes=[r['size'] for r in db.execute(
                        'SELECT size FROM dup_files WHERE job_id=? AND size>? GROUP BY size HAVING count(*)>1 ORDER BY size LIMIT 100',
                        (jid,last)).fetchall()]
                    if not sizes:break
                    for sz in sizes:
                        last=sz
                        found,cancelled=self._compare_size_bucket(db,jid,sz)
                        groups+=found
                        db.commit()
                        if cancelled:break
                    self._set(jid,ready=groups)
            final='cancelled' if self.controls[jid]['cancel'].is_set() else 'completed'
            self._set(jid,status=final,stage=final,scanned=count,ready=groups)
        except Exception as exc:self._set(jid,status='failed',stage='failed',error=str(exc)[:500])

    def _compare_size_bucket(self,db,jid,size):
        """Return (groups_created, cancelled) for one size bucket."""
        rows=db.execute('SELECT source,mtime_ns FROM dup_files WHERE job_id=? AND size=?',(jid,size)).fetchall()
        by_partial=defaultdict(list)
        for row in rows:
            if not self._checkpoint(jid):return 0,True
            path=Path(row['source'])
            try:
                st=path.stat(follow_symlinks=False)
                if path.is_symlink() or (st.st_size,st.st_mtime_ns)!=(size,row['mtime_ns']):continue
                by_partial[_partial_fingerprint(path,size)].append((str(path),row['mtime_ns']))
            except OSError:continue
        groups=0
        for candidates in by_partial.values():
            if len(candidates)<2:continue  # the partial fingerprint already separates this file
            by_full=defaultdict(list)
            for text,mtime in candidates:
                if not self._checkpoint(jid):return groups,True
                path=Path(text)
                try:
                    before=path.stat(follow_symlinks=False)
                    if path.is_symlink() or (before.st_size,before.st_mtime_ns)!=(size,mtime):continue
                    digest=_sha(path)
                    after=path.stat(follow_symlinks=False)
                    if (after.st_size,after.st_mtime_ns)!=(before.st_size,before.st_mtime_ns):continue  # changed while hashing
                    by_full[digest].append(text)
                except OSError:continue
            for digest,paths in by_full.items():
                if len(paths)>1:
                    db.execute('INSERT INTO dup_groups(job_id,digest,size,files) VALUES(?,?,?,?)',(jid,digest,size,json.dumps(paths)))
                    groups+=1
        return groups,False

    def duplicate_groups(self,jid,page=1,limit=30):
        job=self.get_job(jid)
        if job['kind']!='duplicates':raise ValidationError('Not a duplicate scan')
        page=int(page);limit=int(limit)
        if page<1 or not 1<=limit<=100:raise ValidationError('Invalid pagination')
        with self._db() as db:
            total=db.execute('SELECT count(*) FROM dup_groups WHERE job_id=?',(jid,)).fetchone()[0]
            rows=db.execute('SELECT digest,size,files FROM dup_groups WHERE job_id=? ORDER BY size DESC LIMIT ? OFFSET ?',
                            (jid,limit,(page-1)*limit)).fetchall()
        items=[self._duplicate_item(r['digest'],r['size'],json.loads(r['files']),Path(job['source'])) for r in rows]
        return {'total':total,'page':page,'limit':limit,'items':items,'summary':self._duplicate_summary(jid)}

    @staticmethod
    def _duplicate_item(digest,size,files,source_root):
        """One exact group, checked against the disk. Read-only: only stat() is called.

        Recoverable bytes are estimates: one file identity (device and inode) is one copy, so hard-linked
        paths are not counted twice; a file whose size no longer matches the scan is not counted at all.
        """
        identities=set();eligible=[];present=missing=changed=0
        for name in files:
            path=Path(name)
            try:
                st=path.stat(follow_symlinks=False)
            except OSError:
                missing+=1;continue
            present+=1
            try:
                valid=stat.S_ISREG(st.st_mode) and st.st_size==size and path.resolve()==path and _is_inside(path,source_root)
            except (OSError,RuntimeError):
                valid=False
            if not valid:
                changed+=1;continue
            eligible.append(path)
            identities.add((st.st_dev,st.st_ino))
        keeper_path=keeper.recommend(eligible)
        recoverable=max(0,len(identities)-1)*size if identities else 0
        actionable_extra_copies=max(0,len(eligible)-1)
        return {'digest':digest,'size':size,'files':files,'tier':'exact','copies':len(files),
                'present':present,'missing':missing,'changed':changed,'identities':len(identities),
                'actionable_extra_copies':actionable_extra_copies,'eligible_files':[str(path) for path in eligible],
                'recoverable_bytes':recoverable,'keeper':str(keeper_path) if keeper_path else None}

    def _duplicate_summary(self,jid):
        """Totals over every group of the job, streamed in bounded batches (never the whole result in memory)."""
        groups=copies=missing=changed=recoverable=actionable_extra_copies=0;last=0
        job=self.get_job(jid)
        source_root=Path(job['source'])
        keeper_current=job['options'].get('keeper_policy')==keeper.POLICY_VERSION
        while True:
            with self._db() as db:
                rows=db.execute('SELECT rowid,digest,size,files FROM dup_groups WHERE job_id=? AND rowid>? ORDER BY rowid LIMIT 500',
                                (jid,last)).fetchall()
            if not rows:break
            for r in rows:
                last=r['rowid']
                item=self._duplicate_item(r['digest'],r['size'],json.loads(r['files']),source_root)
                groups+=1;copies+=item['copies'];missing+=item['missing'];changed+=item['changed']
                recoverable+=item['recoverable_bytes']
                actionable_extra_copies+=item['actionable_extra_copies']
        return {'groups':groups,'files':copies,'missing_files':missing,'changed_files':changed,
                'actionable_extra_copies':actionable_extra_copies,
                'recoverable_bytes':recoverable,'basis':'exact_sha256_groups_identity_checked',
                'guaranteed_free_space':False,'keeper_policy':keeper.POLICY_VERSION,
                'keeper_policy_current':keeper_current,
                'note':'Estimate from the last scan, checked against the disk now. Freed space is not guaranteed.'}

    def start_audio(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('audio',src,None,{})
        threading.Thread(target=self._audio_worker,args=(jid,src),daemon=True).start()
        return self.get_job(jid)

    def audio_sync(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('audio',src,None,{})
        self._audio_worker(jid,src)
        return self.get_job(jid)

    def _audio_worker(self,jid,source):
        """Use the user's MeloShelf acoustic fingerprint engine, read-only.

        fpcalc/Chromaprint is optional. Matches are review hints, not proof for deletion.
        Unexpected errors settle the job as failed; cancellation is honoured inside the comparison.
        """
        from . import audio_matching as acoustic
        self._mark_running(jid)
        cache=None;scanned=0;tracks=[];unreadable=0;seen={}
        try:
            executable=acoustic.find_fpcalc('fpcalc')
            cache=acoustic.FingerprintCache(self.state_dir/'audio_fingerprint_cache.sqlite3')
            for path,st in _safe_walk(source,self.state_dir):
                if not self._checkpoint(jid):break
                pace=_test_audio_delay()
                if pace:time.sleep(pace)
                if path.suffix.casefold() not in acoustic.AUDIO_EXTENSIONS:continue
                scanned+=1
                seen[str(path)]=(st.st_size,st.st_mtime_ns)
                if scanned>20000:
                    raise ValidationError('Audio scan safety limit: 20,000 candidate files. Split the scan into subfolders.')
                if not acoustic.looks_like_audio(path):
                    unreadable+=1;continue
                try:
                    cached=cache.get(path,120)
                    track=cached or acoustic.calculate_fingerprint(executable,path,120,timeout=180)
                    if not cached:cache.put(track,120)
                    tracks.append(track)
                except (OSError,RuntimeError,ValueError):
                    unreadable+=1;continue
                if scanned%25==0:self._set(jid,scanned=scanned)
            if self.controls[jid]['cancel'].is_set():
                self._set(jid,status='cancelled',scanned=scanned);return
            too_short=sum(1 for t in tracks if len(t.fingerprint)<acoustic.MIN_FRAMES)
            # Original algorithm compares only tracks with similar durations.
            matches=acoustic.find_matches(tracks,threshold=acoustic.DEFAULT_THRESHOLD,duration_gap=3.0,max_shift=30,
                                          cross_folder_only=False,keep_going=lambda:self._checkpoint(jid))
            with self._db() as db:
                for m in matches:
                    size_a,mtime_a=seen.get(m['file_a'],(None,None));size_b,mtime_b=seen.get(m['file_b'],(None,None))
                    db.execute('INSERT INTO audio_matches(job_id,file_a,file_b,kind,similarity,duration_a,duration_b,size_a,mtime_a,size_b,mtime_b) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                               (jid,m['file_a'],m['file_b'],m['kind'],m['similarity'],m['duration_a'],m['duration_b'],size_a,mtime_a,size_b,mtime_b))
            self._set(jid,status='completed',scanned=scanned,ready=len(matches),review=too_short,unreadable=unreadable)
        except acoustic.AnalysisCancelled:
            self._set(jid,status='cancelled',scanned=scanned)
        except (RuntimeError,ValidationError,OSError) as exc:
            self._set(jid,status='failed',scanned=scanned,error=str(exc)[:500])
        except Exception as exc:  # unexpected: record it and settle; the job must never stay 'running'
            self._set(jid,status='failed',scanned=scanned,error=f'Unexpected error: {type(exc).__name__}: {str(exc)[:400]}')
        finally:
            if cache:cache.close()

    def audio_matches(self,jid,page=1,limit=30):
        job=self.get_job(jid)
        if job['kind']!='audio':raise ValidationError('Not an audio fingerprint job')
        page=int(page);limit=int(limit)
        if page<1 or not 1<=limit<=100:raise ValidationError('Invalid pagination')
        with self._db() as db:
            total=db.execute('SELECT count(*) FROM audio_matches WHERE job_id=?',(jid,)).fetchone()[0]
            rows=db.execute('SELECT rowid AS id,file_a,file_b,kind,similarity,duration_a,duration_b,size_a,size_b FROM audio_matches WHERE job_id=? ORDER BY kind DESC, similarity DESC, rowid LIMIT ? OFFSET ?',
                            (jid,limit,(page-1)*limit)).fetchall()
        items=[{**dict(r),'present_a':os.path.isfile(r['file_a']),'present_b':os.path.isfile(r['file_b'])} for r in rows]
        return {'total':total,'page':page,'limit':limit,'items':items}

    def save_rule(self,jid,confirmation):
        job=self.get_job(jid)
        if job['kind']!='organize' or job['status']!='completed' or not job['authorized'] or job['rule_preview']:
            raise ValidationError('Authorize a completed organization preview first')
        if confirmation!='SAVE RULE '+jid:raise ValidationError('Save rule confirmation mismatch')
        source,destination=_check_roots(job['source'],job['destination'])
        rid=uuid.uuid4().hex[:12]
        with self._db() as db:
            db.execute('INSERT INTO rules(id,source,destination,options,status,created) VALUES(?,?,?,?,?,?)',
                       (rid,str(source),str(destination),json.dumps(Config(job['options'])),'authorized',time.time()))
        return self.get_rule(rid)

    def get_rule(self,rid):
        with self._db() as db:
            row=db.execute('SELECT * FROM rules WHERE id=?',(rid,)).fetchone()
        if row is None:raise ValidationError('Unknown rule')
        return {**dict(row),'options':json.loads(row['options'])}

    def list_rules(self):
        with self._db() as db:
            rows=db.execute('SELECT id FROM rules ORDER BY created DESC').fetchall()
        return [self.get_rule(row['id']) for row in rows]

    def revoke_rule(self,rid):
        self.get_rule(rid)
        with self._db() as db:
            db.execute('UPDATE rules SET status="revoked" WHERE id=?',(rid,))
            building=[r[0] for r in db.execute("SELECT job_id FROM rule_previews WHERE rule_id=? AND status='building'",(rid,))]
            db.execute("UPDATE rule_previews SET status='invalidated' WHERE rule_id=? AND status IN ('building','open')",(rid,))
        for jid in building:  # stop the scan of a building preview of the revoked rule
            control=self.controls.get(jid)
            if control is not None:control['cancel'].set()
        return self.get_rule(rid)

    # ----- Authorized rules: preview, then execution bound to the reviewed plan -----
    PREVIEW_TTL_SECONDS=1800

    @staticmethod
    def _rule_fingerprint(rule):
        """Digest of the rule configuration a preview was generated from (any change invalidates it)."""
        canonical=json.dumps({'source':rule['source'],'destination':rule['destination'],
                              'options':rule['options'],'status':rule['status']},sort_keys=True)
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def _summarize_plan(self,jid,keep_going=None):
        """Stream the ready operations once: digest, counts, bytes and destination folders (bounded)."""
        job=self.get_job(jid)
        dst_root=Path(job['destination'])
        digest=hashlib.sha256();count=total=0;last=0;folders=defaultdict(int)
        while True:
            with self._db() as db:
                rows=db.execute('SELECT id,source,destination,size,mtime_ns FROM plan WHERE job_id=? AND status="ready" AND id>? ORDER BY id LIMIT 500',
                                (jid,last)).fetchall()
            if not rows:break
            if keep_going is not None and not keep_going():return None
            for row in rows:
                last=row['id'];count+=1;total+=row['size']
                digest.update(f"{row['source']}\t{row['destination']}\t{row['size']}\t{row['mtime_ns']}\n".encode('utf-8'))
                try:
                    parts=Path(row['destination']).relative_to(dst_root).parts
                    key='/'.join(parts[:-1]) if len(parts)>1 else '(top level)'
                except ValueError:
                    key='(outside destination)'
                if key in folders or len(folders)<200:folders[key]+=1
        with self._db() as db:
            def count_review(pattern=None):
                if pattern is None:
                    return db.execute('SELECT count(*) FROM plan WHERE job_id=? AND status="review"',(jid,)).fetchone()[0]
                return db.execute('SELECT count(*) FROM plan WHERE job_id=? AND status="review" AND reason LIKE ?',(jid,pattern)).fetchone()[0]
            risks=[]
            ambiguous=count_review('%Ambiguous%')
            collisions=count_review('%collision%')
            unavailable=count_review('%unavailable%')+count_review('%Missing reliable%')
            if ambiguous:risks.append({'code':'ambiguous_extensions','count':ambiguous})
            if collisions:risks.append({'code':'destination_collisions','count':collisions})
            if unavailable:risks.append({'code':'metadata_unavailable','count':unavailable})
            if count>5000:risks.append({'code':'large_batch','count':count})
            review=count_review()
        return {'plan_fingerprint':digest.hexdigest(),'operation_count':count,'total_bytes':total,
                'review_count':review,'destination_folders':dict(sorted(folders.items())),'risk_conditions':risks}

    def start_preview(self,rid,preview_id=None):
        """Begin a plan-only preview in the background. Returns at once with status 'building'.

        The preview scan runs in its own worker thread and never holds the engine lock, so read-only
        requests stay responsive. The stored status moves to 'open' only when the plan is complete
        and the rule still matches; otherwise it becomes 'failed', 'cancelled' or 'invalidated'.
        """
        rule=self.get_rule(rid)
        if rule['status']!='authorized':raise ValidationError('Rule is revoked')
        if preview_id is not None and (not isinstance(preview_id,str) or len(preview_id)!=12 or
                                       any(char not in '0123456789abcdef' for char in preview_id)):
            raise ValidationError('Invalid preview id')
        options=Config(rule['options'])
        source,destination=_check_roots(rule['source'],rule['destination'])
        jid=uuid.uuid4().hex[:12]
        pid=preview_id or uuid.uuid4().hex[:12];now=time.time()
        try:
            with self._db() as db:
                db.execute('PRAGMA fullfsync=ON')
                db.execute('BEGIN IMMEDIATE')
                current=db.execute('SELECT * FROM rules WHERE id=?',(rid,)).fetchone()
                if current is None:raise ValidationError('Unknown rule')
                current={**dict(current),'options':json.loads(current['options'])}
                if current['status']!='authorized':raise ValidationError('Rule is revoked')
                if self._rule_fingerprint(current)!=self._rule_fingerprint(rule):
                    raise ValidationError('Rule changed while preview was starting')
                db.execute('INSERT INTO jobs(id,kind,status,source,destination,options,created) VALUES(?,?,?,?,?,?,?)',
                           (jid,'organize','queued',str(source),str(destination),json.dumps(options),now))
                self.controls[jid]={'pause':threading.Event(),'cancel':threading.Event()}
                db.execute('INSERT INTO rule_previews(preview_id,rule_id,job_id,rule_fingerprint,plan_fingerprint,operation_count,total_bytes,review_count,summary,created,expires,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                           (pid,rid,jid,self._rule_fingerprint(current),'',0,0,0,'{}',now,now+self.PREVIEW_TTL_SECONDS,'building'))
        except sqlite3.IntegrityError as exc:
            self.controls.pop(jid,None)
            raise ValidationError('Preview id already exists') from exc
        except Exception:
            self.controls.pop(jid,None)
            raise
        worker=threading.Thread(target=self._preview_worker,args=(pid,jid,source,destination,options),daemon=True)
        self.workers[jid]=worker
        try:
            worker.start()
        except Exception as exc:
            self.workers.pop(jid,None)
            self.controls.pop(jid,None)
            error=f'Could not start preview: {str(exc)[:400]}'
            self._set(jid,status='failed',stage='failed',error=error)
            self._finish_preview(pid,'failed',{'error':error})
            raise
        return self.get_preview(pid)

    def _preview_worker(self,pid,jid,source,destination,options):
        try:
            hold=_test_preview_hold()
            if hold:  # test seam: keep the preview in 'building' while cancel/revoke are exercised
                end=time.time()+hold
                while time.time()<end:
                    control=self.controls.get(jid)
                    if control is not None and control['cancel'].is_set():break
                    time.sleep(0.05)
            self._scan_worker(jid,source,destination,options)
            job=self.get_job(jid)
            if job['status']=='cancelled':
                self._finish_preview(pid,'cancelled');return
            if job['status']!='completed':
                self._finish_preview(pid,'failed',{'error':str(job['error'] or job['status'])});return
            summary=self._summarize_plan(jid,keep_going=lambda:self._checkpoint(jid))
            if summary is None:
                self._finish_preview(pid,'cancelled');return
            self._finish_preview(pid,'open',summary)
        except Exception as exc:
            self._finish_preview(pid,'failed',{'error':f'{type(exc).__name__}: {str(exc)[:300]}'})

    def _finish_preview(self,pid,status,summary=None):
        """Settle a building preview. Only a 'building' row is updated, so cancel or revoke wins."""
        pv=self._load_preview(pid)
        if status=='open':
            rule=self.get_rule(pv['rule_id'])
            if rule['status']!='authorized' or self._rule_fingerprint(rule)!=pv['rule_fingerprint']:
                status='invalidated';summary={'error':'rule changed or was revoked while the preview was building'}
        summary=summary or {}
        expires=time.time()+self.PREVIEW_TTL_SECONDS if status=='open' else pv['expires']
        with self._db() as db:
            db.execute('PRAGMA fullfsync=ON')
            db.execute("UPDATE rule_previews SET status=?,plan_fingerprint=?,operation_count=?,total_bytes=?,review_count=?,summary=?,expires=? WHERE preview_id=? AND status='building'",
                       (status,summary.get('plan_fingerprint',''),summary.get('operation_count',0),summary.get('total_bytes',0),
                        summary.get('review_count',0),json.dumps(summary),expires,pid))

    def wait_for_preview(self,pid,timeout=None):
        pv=self._load_preview(pid)
        worker=self.workers.get(pv['job_id'])
        if worker is not None:worker.join(timeout)
        return self.get_preview(pid)

    def cancel_preview(self,pid):
        """Stop a building preview, or invalidate an open one. Other previews are unaffected."""
        pv=self._load_preview(pid)
        if pv['status'] not in ('building','open'):raise ValidationError(f"Preview is {pv['status']} and cannot be cancelled")
        with self._db() as db:
            db.execute("UPDATE rule_previews SET status='cancelled' WHERE preview_id=? AND status IN ('building','open')",(pid,))
        control=self.controls.get(pv['job_id'])
        if control is not None:control['cancel'].set()
        return self.get_preview(pid)

    def preview_rule(self,rid,timeout=None):
        """Blocking convenience wrapper over start_preview (kept for existing callers and tests)."""
        pv=self.start_preview(rid)['preview']
        done=self.wait_for_preview(pv['id'],timeout)
        if done['preview']['status']!='open':
            raise ValidationError(f"Preview {done['preview']['status']}: {done['preview'].get('error','')}".rstrip(': '))
        return done

    def _load_preview(self,pid):
        with self._db() as db:
            row=db.execute('SELECT * FROM rule_previews WHERE preview_id=?',(pid,)).fetchone()
        if row is None:raise ValidationError('Unknown preview')
        return dict(row)

    def _set_preview_status(self,pid,status):
        with self._db() as db:
            db.execute('UPDATE rule_previews SET status=? WHERE preview_id=? AND status IN ("building","open")',(status,pid))

    def _preview_view(self,pv):
        summary=json.loads(pv['summary'] or '{}')
        return {'id':pv['preview_id'],'rule_id':pv['rule_id'],'job_id':pv['job_id'],'status':pv['status'],
                'configuration_version':pv['rule_fingerprint'][:16],'rule_fingerprint':pv['rule_fingerprint'],
                'plan_fingerprint':pv['plan_fingerprint'],'operation_count':pv['operation_count'],
                'total_bytes':pv['total_bytes'],'review_count':pv['review_count'],'skipped_count':pv['review_count'],
                'destination_folders':summary.get('destination_folders',{}),'risk_conditions':summary.get('risk_conditions',[]),
                'error':summary.get('error',''),'expires':pv['expires'],
                'confirmation':f"RUN {pv['rule_id']} {pv['operation_count']}"}

    def get_preview(self,pid,page=1,limit=50):
        """Preview summary plus one page of planned operations (read-only, works while building)."""
        pv=self._load_preview(pid)
        listing=self.list_plan(pv['job_id'],page,limit,status='ready')
        return {**listing,'preview':self._preview_view(pv)}

    def rule_preview_page(self,pid,page=1,limit=50):
        return self.get_preview(pid,page,limit)

    def _authorize_preview_run(self,rule,pv,confirmation):
        """Every check that must pass before a preview's plan may execute. Raises on the first failure."""
        if rule['status']!='authorized':raise ValidationError('Rule is revoked')
        if pv['rule_id']!=rule['id']:raise ValidationError('This preview belongs to a different rule')
        if pv['status']!='open':raise ValidationError(f"Preview is {pv['status']} and cannot be used")
        if time.time()>pv['expires']:
            self._set_preview_status(pv['preview_id'],'expired')
            raise ValidationError('Preview expired. Generate a new preview.')
        if self._rule_fingerprint(rule)!=pv['rule_fingerprint']:
            self._set_preview_status(pv['preview_id'],'invalidated')
            raise ValidationError('The rule changed after the preview. Generate a new preview.')
        expected=f"RUN {rule['id']} {pv['operation_count']}"
        if confirmation!=expected:raise ValidationError(f'Confirmation must be exactly: {expected}')

    def run_rule(self,rid,preview_id,confirmation):
        """Execute exactly the plan that was reviewed. Returns at once; use wait_for_job to block.

        The complete planned set is revalidated without holding the engine lock; the claim that
        consumes the preview is then repeated under the lock together with all authorization checks.
        """
        with self.lock:
            self._authorize_preview_run(self.get_rule(rid),self._load_preview(preview_id),confirmation)
        current=self._summarize_plan(self._load_preview(preview_id)['job_id'])
        pv=self._load_preview(preview_id)
        if current['plan_fingerprint']!=pv['plan_fingerprint'] or current['operation_count']!=pv['operation_count']:
            self._set_preview_status(preview_id,'invalidated')
            raise ValidationError('The planned operations changed since the preview. Generate a new preview.')
        with self.lock:
            self._authorize_preview_run(self.get_rule(rid),self._load_preview(preview_id),confirmation)
            with self._db() as db:
                claimed=db.execute("UPDATE rule_previews SET status='consumed' WHERE preview_id=? AND status='open'",(preview_id,)).rowcount
            if claimed!=1:raise ValidationError('Preview is no longer open')
            jobid=pv['job_id']
            self._set(jobid,authorized=1)
            worker=threading.Thread(target=self._apply_rule_worker,args=(jobid,rid),daemon=True)
            self.workers[jobid]=worker
            worker.start()
            return self.get_job(jobid)

    def _apply_rule_worker(self,jobid,ruleid):
        try:
            self.apply_plan(jobid,'APPLY '+jobid,rule_id=ruleid)
            with self._db() as db:db.execute('UPDATE rules SET last_run=? WHERE id=?',(jobid,ruleid))
        except Exception as exc:
            self._set(jobid,error=str(exc)[:500])

    def wait_for_job(self,jid,timeout=None):
        worker=self.workers.get(jid)
        if worker is not None:worker.join(timeout)
        return self.get_job(jid)

    def run_rule_sync(self,rid,preview_id,confirmation):
        job=self.run_rule(rid,preview_id,confirmation)
        return self.wait_for_job(job['id'])

    def start_videos(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('videos',src,None,{})
        threading.Thread(target=self._videos_worker,args=(jid,src),daemon=True).start()
        return self.get_job(jid)

    def videos_sync(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('videos',src,None,{})
        self._videos_worker(jid,src)
        return self.get_job(jid)

    def _videos_worker(self,jid,source):
        """Read-only. A match is a suggestion from sampled frames, never proof (see core/video_similarity.py)."""
        from . import video_similarity as sim
        ffmpeg,ffprobe=shutil.which('ffmpeg'),shutil.which('ffprobe')
        if not ffmpeg or not ffprobe:
            self._set(jid,status='failed',error='FFmpeg and ffprobe are required to compare videos.');return
        self._mark_running(jid)
        videos=[];count=unreadable=0
        try:
            for path,st in _safe_walk(source,self.state_dir):
                if not self._checkpoint(jid):break
                if path.suffix.casefold() not in sim.VIDEO_EXTENSIONS:continue
                count+=1
                if count>5000:
                    raise ValidationError('Video scan safety limit: 5,000 videos. Split the scan into subfolders.')
                try:
                    duration,width,height=sim.probe(ffprobe,path)
                    hashes=sim.sample_hashes(ffmpeg,path,duration,lambda:self._checkpoint(jid))
                    videos.append({'path':str(path),'size_bytes':st.st_size,'mtime_ns':st.st_mtime_ns,'duration':duration,
                                   'width':width,'height':height,'hashes':hashes,'sha256':_sha(path)})
                except (OSError,ValueError,subprocess.SubprocessError):
                    unreadable+=1
                self._set(jid,scanned=count)
            if self.controls[jid]['cancel'].is_set():self._set(jid,status='cancelled',scanned=count);return
            groups=sim.group(videos)
            with self._db() as db:
                for members in groups:
                    files=[{k:v for k,v in member.items() if k not in ('hashes','sha256')} for member in members]
                    db.execute('INSERT INTO video_groups(job_id,files) VALUES(?,?)',(jid,json.dumps(files)))
            self._set(jid,status='completed',scanned=count,ready=len(groups),review=unreadable)
        except Exception as exc:self._set(jid,status='failed',scanned=count,error=str(exc)[:500])

    def video_groups(self,jid,page=1,limit=15):
        job=self.get_job(jid)
        if job['kind']!='videos':raise ValidationError('Not a video similarity job')
        page=int(page);limit=int(limit)
        if page<1 or not 1<=limit<=100:raise ValidationError('Invalid pagination')
        with self._db() as db:
            total=db.execute('SELECT count(*) FROM video_groups WHERE job_id=?',(jid,)).fetchone()[0]
            rows=db.execute('SELECT rowid AS id,files FROM video_groups WHERE job_id=? ORDER BY rowid LIMIT ? OFFSET ?',
                            (jid,limit,(page-1)*limit)).fetchall()
        items=[]
        for r in rows:
            files=[{**f,'present':os.path.isfile(f['path'])} for f in json.loads(r['files'])]
            items.append({'id':r['id'],'files':files,'review_required':True})
        return {'total':total,'page':page,'limit':limit,'items':items}

    def start_images(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('images',src,None,{})
        threading.Thread(target=self._images_worker,args=(jid,src),daemon=True).start()
        return self.get_job(jid)

    def images_sync(self,source):
        src,_=_check_roots(source)
        jid=self._new_job('images',src,None,{})
        self._images_worker(jid,src)
        return self.get_job(jid)

    def _images_worker(self,jid,source):
        """Perceptual similarity is a REVIEW SUGGESTION, never deletion proof (see core/image_similarity.py).

        Unreadable pictures are counted in the job's review field. Low-information images are excluded
        from grouping. Groups are anchor-based, so a chain A~B~C never merges A and C.
        """
        from . import image_similarity as sim
        try:
            from PIL import Image, ImageOps
        except ImportError:
            self._set(jid,status='failed',error='Pillow not installed. Image similarity unavailable.');return
        self._mark_running(jid)
        entries=[];count=unreadable=uniform=0
        try:
            for path,st in _safe_walk(source,self.state_dir):
                if not self._checkpoint(jid):break
                if classify(path.name)[0]!='Pictures':continue
                count+=1
                try:
                    with Image.open(path) as image:
                        fmt=image.format or ''
                        image=ImageOps.exif_transpose(image)
                        w,h=image.size
                        if w<1 or h<1:raise ValueError('empty picture')
                        value,samples=sim.dhash(image)
                    if sim.is_low_information(samples):
                        uniform+=1;continue
                    entries.append({'path':str(path),'width':w,'height':h,'size_bytes':st.st_size,'mtime_ns':st.st_mtime_ns,
                                    'format':fmt,'hash':value,'aspect':w/h})
                    if count%100==0:self._set(jid,scanned=count)
                except (OSError,ValueError,Image.DecompressionBombError,SyntaxError):
                    unreadable+=1
            if self.controls[jid]['cancel'].is_set():self._set(jid,status='cancelled',scanned=count);return
            result=sim.group_by_anchor([(e['hash'],e['aspect']) for e in entries])
            found=0
            with self._db() as db:
                for group in result.groups:
                    files=[]
                    for index in group.members:
                        entry=entries[index];distance=group.distances[index]
                        files.append({'path':entry['path'],'width':entry['width'],'height':entry['height'],
                                      'size_bytes':entry['size_bytes'],'mtime_ns':entry['mtime_ns'],'format':entry['format'],
                                      'distance':distance,'tier':sim.tier_for(distance),
                                      'role':'anchor' if index==group.anchor else 'variant'})
                    db.execute('INSERT INTO image_groups(job_id,files) VALUES(?,?)',(jid,json.dumps(files)))
                    found+=1
            self._set(jid,status='completed',scanned=count,ready=found,review=unreadable)
        except Exception as exc:self._set(jid,status='failed',scanned=count,error=str(exc)[:500])

    def image_groups(self,jid,page=1,limit=30):
        job=self.get_job(jid)
        if job['kind']!='images':raise ValidationError('Not an image similarity job')
        page=int(page);limit=int(limit)
        if page<1 or not 1<=limit<=100:raise ValidationError('Invalid pagination')
        with self._db() as db:
            total=db.execute('SELECT count(*) FROM image_groups WHERE job_id=?',(jid,)).fetchone()[0]
            rows=db.execute('SELECT rowid AS id,files FROM image_groups WHERE job_id=? ORDER BY rowid LIMIT ? OFFSET ?',
                            (jid,limit,(page-1)*limit)).fetchall()
        items=[]
        for r in rows:
            files=[{**f,'present':os.path.isfile(f['path'])} for f in json.loads(r['files'])]
            items.append({'id':r['id'],'files':files,'review_required':True})
        return {'total':total,'page':page,'limit':limit,'items':items}

    @staticmethod
    def _duplicate_identity(st):
        return st.st_dev,st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns,st.st_ctime_ns

    def quarantine_exact(self,jid,confirmation,digests=None,*,excluded_digests=None,keepers=None):
        """Move only byte-identical verified copies to a recoverable quarantine.

        The copy kept is the keeper.keeper_key ordering (policy neutral-v2), which is the same ordering the
        read API recommends. A job scanned under another policy must be scanned again before it is quarantined.
        No perceptual or acoustic match is ever quarantined here.
        """
        with self.lock, self._batch():
            job=self.get_job(jid)
            if job['kind']!='duplicates' or job['status'] not in ('completed','quarantined'):
                raise ValidationError('Only completed exact-duplicate jobs may be quarantined')
            if confirmation!='QUARANTINE '+jid:raise ValidationError('Confirmation phrase mismatch')
            if (job.get('options') or {}).get('keeper_policy')!=keeper.POLICY_VERSION:
                raise ValidationError('This duplicate scan used an older keeper policy. Run a new duplicate scan to review the keeper before quarantining.')
            self._refuse_if_unresolved(jid)
            def checked_digests(value):
                if not isinstance(value,list) or len(value)>1000 or any(not isinstance(x,str) or len(x)!=64 for x in value):
                    raise ValidationError('Invalid selected groups')
                return set(value)
            if digests is not None and excluded_digests is not None:
                raise ValidationError('Choose selected groups or excluded groups, not both')
            selected=checked_digests(digests) if digests is not None else None
            excluded=checked_digests(excluded_digests) if excluded_digests is not None else set()
            if keepers is None:
                requested_keepers={}
            elif (not isinstance(keepers,dict) or len(keepers)>1000 or
                  any(not isinstance(digest,str) or len(digest)!=64 or not isinstance(path,str) or not path
                      for digest,path in keepers.items())):
                raise ValidationError('Invalid keeper choices')
            else:
                requested_keepers=keepers
            quarantined=failed=0
            quarantine=self.state_dir/'quarantine'/jid
            source_root,_=_check_roots(job['source'])
            def selected_group(digest):
                return (selected is None or digest in selected) and digest not in excluded

            verified_choices={}
            with self._db() as db:
                for digest,choice in requested_keepers.items():
                    if not selected_group(digest):
                        raise ValidationError('Keeper choice is not in the selected duplicate groups')
                    row=db.execute('SELECT files FROM dup_groups WHERE job_id=? AND digest=?',(jid,digest)).fetchone()
                    chosen=Path(choice)
                    if not row or chosen not in map(Path,json.loads(row['files'])):
                        raise ValidationError('Keeper choice is not a member of its duplicate group')
                    verified_choices[digest]=chosen

            self._set(jid,status='quarantining')
            try:
                last=0
                while True:
                    with self._db() as db:
                        records=db.execute('''SELECT rowid,digest,size,files FROM dup_groups
                            WHERE job_id=? AND rowid>? ORDER BY rowid LIMIT 250''',(jid,last)).fetchall()
                    if not records:break
                    last=records[-1]['rowid']
                    for group in records:
                        digest=group['digest']
                        if not selected_group(digest):continue
                        confirmed={}
                        members=[Path(value) for value in json.loads(group['files'])]
                        slots={path:index for index,path in enumerate(members,1)}
                        for path in members:
                            try:
                                before=path.stat(follow_symlinks=False)
                                if not stat.S_ISREG(before.st_mode) or path.resolve()!=path or not _is_inside(path,source_root):continue
                                if before.st_size!=group['size'] or _sha(path)!=digest:continue
                                after=path.stat(follow_symlinks=False)
                                if self._duplicate_identity(before)==self._duplicate_identity(after):
                                    confirmed[path]=after
                            except (OSError,RuntimeError):continue
                        kept=verified_choices.get(digest)
                        if kept is not None and kept not in confirmed:
                            failed+=1
                            continue
                        if len(confirmed)<2:continue
                        if kept is None:kept=keeper.recommend(confirmed)
                        extras=keeper.rank(path for path in confirmed if path!=kept)
                        identities=defaultdict(set)
                        for path,info in confirmed.items():identities[info.st_dev,info.st_ino].add(path)
                        for path in extras:
                            target=quarantine/digest/f'{slots[path]:04d}_{path.name}'
                            # If an older release already occupied this slot, choose another filename.
                            if target.exists() or target.is_symlink():
                                target=quarantine/digest/f'{slots[path]:04d}-{uuid.uuid4().hex[:8]}_{path.name}'
                            try:
                                kept_now=kept.stat(follow_symlinks=False)
                                current=path.stat(follow_symlinks=False)
                                if (self._duplicate_identity(kept_now)!=self._duplicate_identity(confirmed[kept])
                                    or self._duplicate_identity(current)!=self._duplicate_identity(confirmed[path])
                                    or kept.resolve()!=kept or path.resolve()!=path):
                                    raise ValidationError('File changed after duplicate verification')
                                self._execute_journaled(jid,'quarantine',path,target,current,expected_digest=digest)
                                quarantined+=1
                                # Moving a hard-linked name updates the ctime of its siblings too.
                                siblings=identities[current.st_dev,current.st_ino]
                                siblings.discard(path)
                                for linked in siblings:
                                    try:confirmed[linked]=linked.stat(follow_symlinks=False)
                                    except OSError:pass
                            except (OSError,RuntimeError,ValidationError) as exc:
                                failed+=1
                                with self._db() as opdb:
                                    opdb.execute('UPDATE operations SET status="attention",reason=? WHERE job_id=? AND source=? AND status!="moved"',
                                                 (str(exc)[:300],jid,str(path)))
            finally:
                self._settle_job(jid,'quarantined')
            return {'quarantined':quarantined,'failed':failed,'job_id':jid}

    def _similar_members(self,db,job,group_id):
        """{path: (size, mtime_ns)} for one stored result group of this job, or None."""
        if job['kind'] in ('images','videos'):
            table='image_groups' if job['kind']=='images' else 'video_groups'
            row=db.execute(f'SELECT files FROM {table} WHERE job_id=? AND rowid=?',(job['id'],group_id)).fetchone()
            if row is None:return None
            return {f['path']:(f.get('size_bytes'),f.get('mtime_ns')) for f in json.loads(row['files'])}
        row=db.execute('SELECT file_a,file_b,size_a,mtime_a,size_b,mtime_b FROM audio_matches WHERE job_id=? AND rowid=?',
                       (job['id'],group_id)).fetchone()
        if row is None:return None
        return {row['file_a']:(row['size_a'],row['mtime_a']),row['file_b']:(row['size_b'],row['mtime_b'])}

    @staticmethod
    def _unchanged_since_scan(path,seen,source_root):
        """The file's current stat when it is still the ordinary in-scope file the scan saw, else None."""
        size,mtime_ns=seen
        if size is None or mtime_ns is None:return None
        try:
            st=path.stat(follow_symlinks=False)
            if (not stat.S_ISREG(st.st_mode) or path.resolve()!=path or not _is_inside(path,source_root)
                or (st.st_size,st.st_mtime_ns)!=(size,mtime_ns)):return None
        except (OSError,RuntimeError):return None
        return st

    def set_aside_similar(self,jid,confirmation,choices):
        """Move the non-kept files of user-chosen similar groups to the recoverable quarantine.

        Similarity is only a suggestion, so nothing is chosen automatically here: ``choices`` maps a result
        group id to the position of the file the user keeps in that group (0 = first). A file kept in any chosen group is never moved, a group whose
        kept file is missing or changed is skipped, and each moved file must be unchanged since the scan.
        """
        with self.lock, self._batch():
            job=self.get_job(jid)
            if job['kind'] not in ('images','audio','videos') or job['status'] not in ('completed','quarantined','restored'):
                raise ValidationError('Only completed similarity scans can be set aside')
            if confirmation!='SET ASIDE '+jid:raise ValidationError('Set aside confirmation mismatch')
            self._refuse_if_unresolved(jid)
            if (not isinstance(choices,dict) or not 1<=len(choices)<=1000 or
                any(not key.isdigit() or type(value) is not int or value<0 for key,value in choices.items())):
                raise ValidationError('Choose at least one group')
            source_root,_=_check_roots(job['source'])
            groups=[]
            with self._db() as db:
                for key,keep in choices.items():
                    members=self._similar_members(db,job,int(key))
                    if members is None or keep>=len(members):
                        raise ValidationError('The chosen file is not part of that group')
                    keep=list(members)[keep]
                    if any(mtime is None for _,mtime in members.values()):
                        raise ValidationError('This scan is from an older version. Run a new scan first.')
                    groups.append((int(key),keep,members))
            kept={keep for _,keep,_ in groups}
            quarantine=self.state_dir/'quarantine'/jid/'similar'
            quarantined=failed=0;handled=set()
            self._set(jid,status='quarantining')
            try:
                for group_id,keep,members in groups:
                    keeper_path=Path(keep)
                    for index,(name,seen) in enumerate(members.items(),1):
                        if name in kept or name in handled:continue
                        path=Path(name)
                        if not os.path.lexists(path):continue  # already set aside or removed by the user
                        handled.add(name)
                        if self._unchanged_since_scan(keeper_path,members[keep],source_root) is None:
                            failed+=1;continue
                        current=self._unchanged_since_scan(path,seen,source_root)
                        if current is None:
                            failed+=1;continue
                        target=quarantine/str(group_id)/f'{index:04d}_{path.name}'
                        if os.path.lexists(target):
                            target=target.with_name(f'{index:04d}-{uuid.uuid4().hex[:8]}_{path.name}')
                        try:
                            self._execute_journaled(jid,'quarantine',path,target,current)
                            quarantined+=1
                        except Exception as exc:
                            failed+=1
                            with self._db() as db:
                                db.execute('UPDATE operations SET status="attention",reason=? WHERE job_id=? AND source=? AND status!="moved"',
                                           (str(exc)[:300],jid,str(path)))
            finally:
                with self._db() as db:
                    held=db.execute('SELECT count(*) FROM operations WHERE job_id=? AND status="moved"',(jid,)).fetchone()[0]
                self._settle_job(jid,'quarantined' if held else 'completed')
            return {'quarantined':quarantined,'failed':failed,'job_id':jid}

    def restore_duplicates(self,jid,confirmation):
        with self.lock, self._batch():
            job=self.get_job(jid)
            if job['kind'] not in ('duplicates','images','audio','videos') or job['status'] not in ('quarantined','restored'):
                raise ValidationError('Not a quarantined duplicate job')
            if confirmation!='RESTORE '+jid:raise ValidationError('Confirmation phrase mismatch')
            self._refuse_if_unresolved(jid)
            restored=failed=0
            with self._db() as db:
                rows=db.execute('SELECT * FROM operations WHERE job_id=? AND status="moved" ORDER BY id DESC',(jid,)).fetchall()
            for op in rows:
                path,target=Path(op['source']),Path(op['destination'])
                try:
                    if not target.is_file() or target.is_symlink() or path.exists() or path.is_symlink():
                        raise ValidationError('Original exists or quarantined copy missing')
                    st=target.stat(follow_symlinks=False)
                    if (st.st_size,st.st_mtime_ns)!=(op['size'],op['mtime_ns']):
                        raise ValidationError('Quarantined file changed')
                    root,_=_check_roots(job['source'])
                    if not _is_inside(path.resolve(),root):raise ValidationError('Restoration path out of scope')
                    self._execute_journaled(jid,'restore',target,path,st)
                    restored+=1
                except Exception as exc:
                    failed+=1
                    with self._db() as db:
                        db.execute('UPDATE operations SET reason=? WHERE id=?',(str(exc)[:300],op['id']))
            self._settle_job(jid,'restored' if not failed else 'quarantined')
            return {'restored':restored,'failed':failed,'job_id':jid}

    def active_jobs(self):
        """Unfinished jobs, used by the authenticated shutdown check (never interrupts them)."""
        statuses=('queued','running','paused','applying','quarantining')
        marks=','.join('?'*len(statuses))
        with self._db() as db:
            rows=db.execute(f'SELECT id,kind,status,source FROM jobs WHERE status IN ({marks}) ORDER BY created',statuses).fetchall()
        return [dict(r) for r in rows]

    def latest_reversible_job(self):
        """Find the most recent completed move, independent of scan creation and history limits."""
        with self._db() as db:
            row=db.execute("""SELECT jobs.id FROM jobs
                WHERE status IN ('applied','quarantined')
                  AND EXISTS (SELECT 1 FROM operations WHERE job_id=jobs.id AND status='moved')
                ORDER BY COALESCE((SELECT MAX(updated) FROM journal
                    WHERE job_id=jobs.id AND phase='completed' AND kind IN ('organize','quarantine')),
                    jobs.created) DESC, jobs.rowid DESC LIMIT 1""").fetchone()
        return self.get_job(row['id']) if row else None

    def recent_jobs(self,limit=15):
        with self._db() as db:
            rows=db.execute('SELECT id FROM jobs ORDER BY created DESC LIMIT ?',(min(int(limit),50),)).fetchall()
        return [self.get_job(r['id']) for r in rows]

    def interrupted_scans(self):
        with self._db() as db:
            rows=db.execute("""SELECT id FROM jobs WHERE status='interrupted'
                AND kind IN ('organize','duplicates','images','audio','videos')
                AND NOT EXISTS(SELECT 1 FROM rule_previews WHERE job_id=jobs.id)
                ORDER BY created DESC, rowid DESC LIMIT 50""").fetchall()
        return [self.get_job(row['id']) for row in rows]

    @staticmethod
    def dependencies():
        """Installed tools and Python libraries, cached for DEPENDENCY_TTL_SECONDS.

        Probing the executable PATH is filesystem work done on every status poll; caching it removes that
        cost. Installation completion invalidates the cache at once (see invalidate_dependencies).
        """
        now=time.monotonic()
        with _DEPENDENCY_LOCK:
            if _DEPENDENCY_CACHE['value'] is not None and now-_DEPENDENCY_CACHE['at']<DEPENDENCY_TTL_SECONDS:
                return dict(_DEPENDENCY_CACHE['value'])
        value=_probe_dependencies()
        with _DEPENDENCY_LOCK:
            _DEPENDENCY_CACHE.update(at=time.monotonic(),value=value)
        return dict(value)

    @staticmethod
    def invalidate_dependencies():
        with _DEPENDENCY_LOCK:
            _DEPENDENCY_CACHE.update(at=0.0,value=None)
