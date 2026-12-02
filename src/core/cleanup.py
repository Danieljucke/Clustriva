"""Free space on disk: a read-only scan, then deletion of only what the scan listed and the user confirmed.

Nothing here follows links. Settings and credentials of other tools are never listed.
Risk: low (rebuilt or disposable), medium (costs a download or a rebuild), high (personal data or history),
blocked (system or a main folder: never deletable from the app).
"""
from __future__ import annotations

import heapq
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

from . import trash
from .engine import ValidationError

DAY = 86400
IN_USE_SECONDS = DAY            # touched this recently: treated as possibly in use
TEMP_AGE = DAY
PARTIAL_AGE = 7 * DAY
TOP = 25

PERSONAL = ('Desktop', 'Documents', 'Downloads', 'Pictures', 'Music', 'Videos', 'Movies')
LITTER = {'thumbs.db', '.ds_store'}
PARTIAL = ('.crdownload', '.part', '.partial')

# folder name -> project files that must sit beside it ('*.x' = any file with that suffix)
BUILD_FOLDERS = {
    'node_modules': (('package.json',), 'medium', 'JavaScript packages. Reinstalled with npm install.'),
    'dist': (('package.json', 'pyproject.toml', 'setup.py'), 'low', 'Build output. Rebuilt from the source.'),
    'build': (('package.json', 'pyproject.toml', 'setup.py', 'pubspec.yaml', 'CMakeLists.txt', 'build.gradle'),
              'low', 'Build output. Rebuilt from the source.'),
    'target': (('Cargo.toml', 'pom.xml'), 'low', 'Build output. Rebuilt from the source.'),
    '.next': (('package.json',), 'low', 'Web build cache.'),
    '.dart_tool': (('pubspec.yaml',), 'low', 'Dart and Flutter tool cache.'),
    '.gradle': (('build.gradle', 'build.gradle.kts', 'settings.gradle', 'settings.gradle.kts'), 'low', 'Gradle cache.'),
    'bin': (('*.csproj', '*.vcxproj'), 'low', '.NET or C++ build output.'),
    'obj': (('*.csproj', '*.vcxproj'), 'low', '.NET or C++ build output.'),
    'Pods': (('Podfile',), 'medium', 'CocoaPods packages. Reinstalled with pod install.'),
}
ALWAYS_BUILD = {'__pycache__': ('low', 'Python cache.'), '.pytest_cache': ('low', 'Test cache.'),
                'DerivedData': ('low', 'Xcode build cache.')}

# Only these places inside the AI coding tools' folders. Settings, keys and memory files elsewhere are never listed.
AI_LEFTOVERS = (
    ('.claude/debug', 'low', 'Claude Code debug logs.'),
    ('.claude/shell-snapshots', 'low', 'Claude Code shell snapshots.'),
    ('.claude/paste-cache', 'low', 'Claude Code pasted-text cache.'),
    ('.claude/telemetry', 'low', 'Claude Code telemetry cache.'),
    ('.claude/file-history', 'medium', 'Claude Code copies of files before edits.'),
    ('.claude/projects', 'high', 'Claude Code conversation history and project memory.'),
    ('.codex/log', 'low', 'Codex logs.'),
    ('.codex/tmp', 'low', 'Codex temporary files.'),
    ('.codex/sessions', 'high', 'Codex conversation history.'),
)
AI_TEMP = ('claude', 'codex')


class Cancelled(Exception):
    pass


def _norm(path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _inside(path, parent) -> bool:
    path, parent = _norm(path), _norm(parent)
    return path == parent or path.startswith(parent.rstrip(os.sep) + os.sep)


def _system_roots():
    if os.name == 'nt':
        drive = os.environ.get('SystemDrive', 'C:') + os.sep
        return [os.environ.get('SystemRoot', drive + 'Windows'), os.environ.get('ProgramFiles', drive + 'Program Files'),
                os.environ.get('ProgramFiles(x86)', drive + 'Program Files (x86)'),
                os.environ.get('ProgramData', drive + 'ProgramData'), drive + '$Recycle.Bin',
                drive + 'System Volume Information']
    if sys.platform == 'darwin':
        return ['/System', '/Library', '/Applications', '/usr', '/bin', '/sbin', '/private/etc']
    return ['/usr', '/bin', '/sbin', '/etc', '/boot', '/lib', '/lib64', '/opt']


def classify_risk(path, home) -> str:
    """How risky deleting this path would be, from its location alone."""
    path, home = Path(path), Path(home)
    if _norm(path) == _norm(path.anchor) or _inside(home, path):
        return 'blocked'                       # a drive root, the home folder or anything that contains it
    if any(_inside(path, root) for root in _system_roots()):
        return 'blocked'
    if any(_norm(path) == _norm(home / name) for name in (*PERSONAL, 'AppData', 'Library', '.ssh', '.claude', '.codex')):
        return 'blocked'
    if any(_inside(path, home / name) for name in (*PERSONAL, '.ssh')):
        return 'high'
    if any(_inside(path, home / name) for name in ('AppData', 'Library', '.config', '.local')):
        return 'high'
    return 'medium'


def _has_marker(names: set, markers) -> bool:
    for marker in markers:
        if marker.startswith('*'):
            if any(name.endswith(marker[1:]) for name in names):
                return True
        elif marker in names:
            return True
    return False


class _Walker:
    def __init__(self, home, temp, state, keep_going, progress, now):
        self.home, self.temp, self.state = Path(home), Path(temp), Path(state)
        self.keep_going, self.progress, self.now = keep_going, progress, now
        self.items = []
        self.files = []          # heap of (size, path)
        self.folders = {}        # path -> size
        self.seen_files = 0
        self.skipped = 0

    def add(self, path, category, risk, size, files, reason, newest=0):
        in_use = bool(newest) and self.now - newest < IN_USE_SECONDS and category == 'ai'
        self.items.append({'id': uuid.uuid4().hex[:12], 'path': str(path), 'category': category,
                           'risk': 'high' if in_use else risk, 'size': size, 'files': files,
                           'reason': reason, 'in_use': in_use})

    def walk(self, folder: str):
        """Return (bytes, file count, newest modification time) of a folder, collecting as it goes."""
        if self.keep_going and not self.keep_going():
            raise Cancelled()
        total = count = newest = 0
        try:
            with os.scandir(folder) as iterator:
                entries = list(iterator)
        except OSError:
            self.skipped += 1
            return 0, 0, 0
        names = {entry.name for entry in entries if not entry.is_dir(follow_symlinks=False)}
        for entry in entries:
            if trash.is_link(entry.path) or _norm(entry.path) == _norm(self.state):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                self.skipped += 1
                continue
            if is_dir:
                before = len(self.items)
                size, files, latest = self.walk(entry.path)
                latest = max(latest, info.st_mtime) if not files else latest
                self.folders[entry.path] = size
                found = self._build_folder(entry, names)
                if found:
                    del self.items[before:]            # nothing inside it is listed separately
                    self.add(entry.path, 'build', found[0], size, files, found[1], latest)
                total, count, newest = total + size, count + files, max(newest, latest)
                continue
            size = info.st_size
            total, count, newest = total + size, count + 1, max(newest, info.st_mtime)
            self.seen_files += 1
            if self.progress and self.seen_files % 500 == 0:
                self.progress(self.seen_files)
            if len(self.files) < TOP:
                heapq.heappush(self.files, (size, entry.path))
            elif size > self.files[0][0]:
                heapq.heapreplace(self.files, (size, entry.path))
            lower = entry.name.casefold()
            if lower in LITTER:
                self.add(entry.path, 'junk', 'low', size, 1, 'Folder view cache made by the system.')
            elif lower.endswith(PARTIAL) and self.now - info.st_mtime > PARTIAL_AGE:
                self.add(entry.path, 'junk', 'low', size, 1, 'A download that stopped more than a week ago.')
        return total, count, newest

    def _build_folder(self, entry, siblings):
        name = entry.name
        if name in ALWAYS_BUILD:
            return ALWAYS_BUILD[name]
        if name in ('venv', '.venv') and os.path.isfile(os.path.join(entry.path, 'pyvenv.cfg')):
            return 'medium', 'Python virtual environment. Recreated with pip install.'
        rule = BUILD_FOLDERS.get(name)
        if rule and _has_marker(siblings, rule[0]):
            return rule[1], rule[2]
        return None

    def measure(self, path: Path):
        """(bytes, files, newest) of a folder without adding items for what is inside."""
        items, files = len(self.items), list(self.files)
        folders = dict(self.folders)
        seen = self.seen_files
        result = self.walk(str(path))
        del self.items[items:]
        self.files, self.folders, self.seen_files = files, folders, seen
        return result

    def temp_files(self):
        if not self.temp.is_dir():
            return
        try:
            with os.scandir(self.temp) as iterator:
                entries = list(iterator)
        except OSError:
            return
        for entry in entries:
            if trash.is_link(entry.path):
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if is_dir:
                size, files, newest = self.measure(Path(entry.path))
                newest = newest or entry.stat(follow_symlinks=False).st_mtime
            else:
                info = entry.stat(follow_symlinks=False)
                size, files, newest = info.st_size, 1, info.st_mtime
            lower = entry.name.casefold()
            if is_dir and (lower in AI_TEMP or lower.startswith(tuple(n + '-' for n in AI_TEMP))):
                self.add(entry.path, 'ai', 'medium', size, files, 'Temporary working files of an AI coding tool.', newest)
            elif self.now - newest > TEMP_AGE:
                self.add(entry.path, 'junk', 'low', size, files, 'Temporary files not used for a day or more.')

    def ai_leftovers(self):
        for relative, risk, reason in AI_LEFTOVERS:
            folder = self.home / relative
            if folder.is_dir() and not trash.is_link(folder) and not trash.is_link(folder.parent):
                size, files, newest = self.measure(folder)
                if files:
                    self.add(folder, 'ai', risk, size, files, reason, newest)


def scan(root, *, home, temp, state, keep_going=None, progress=None, now=None):
    """Read-only. Return cleanup suggestions and the biggest files and folders under ``root``."""
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise ValidationError('Choose an existing folder')
    home, temp = Path(home).resolve(), Path(temp)
    walker = _Walker(home, temp, state, keep_going, progress, now or time.time())
    # Temporary and AI-tool places are listed by their own rules, so the general walk must not list them again.
    total, count, _ = walker.walk(str(root))
    special = [temp] + [home / relative for relative, _, _ in AI_LEFTOVERS]
    walker.items = [i for i in walker.items if not any(_inside(i['path'], place) for place in special if place.exists())]
    if _inside(home, root) or _inside(root, home):
        walker.ai_leftovers()
    walker.temp_files()
    usage = shutil.disk_usage(root)
    biggest_files = [{'path': path, 'size': size, 'risk': classify_risk(path, home)}
                     for size, path in sorted(walker.files, reverse=True)]
    build = {i['path']: i['risk'] for i in walker.items if i['category'] == 'build'}
    biggest_folders = [{'path': path, 'size': size, 'risk': build.get(path) or classify_risk(path, home)}
                       for path, size in heapq.nlargest(TOP, walker.folders.items(), key=lambda pair: pair[1])]
    top_level = []
    with os.scandir(root) as iterator:
        for entry in iterator:
            if trash.is_link(entry.path) or _norm(entry.path) == _norm(state):
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            size = walker.folders.get(entry.path, 0) if is_dir else entry.stat(follow_symlinks=False).st_size
            top_level.append({'path': entry.path, 'size': size, 'is_dir': is_dir, 'risk': classify_risk(entry.path, home)})
    top_level.sort(key=lambda part: part['size'], reverse=True)
    walker.items.sort(key=lambda item: item['size'], reverse=True)
    return {'root': str(root), 'scanned_bytes': total, 'scanned_files': count, 'unreadable': walker.skipped,
            'disk': {'total': usage.total, 'used': usage.used, 'free': usage.free},
            'items': walker.items, 'top_level': top_level, 'biggest_files': biggest_files, 'biggest_folders': biggest_folders,
            'created': time.time()}


PHRASES = {'recycle': 'RECYCLE %d', 'permanent': 'DELETE FOREVER %d'}


def _plan(report, item_ids, mode, confirmation):
    """Check the request and return the chosen suggestions, in order. Nothing is removed here."""
    if mode not in PHRASES or not isinstance(item_ids, list) or not item_ids:
        raise ValidationError('Choose at least one item to remove')
    known = {item['id']: item for item in (report or {}).get('items', [])}
    if any(not isinstance(key, str) or key not in known for key in item_ids) or len(set(item_ids)) != len(item_ids):
        raise ValidationError('This list is out of date. Look again before removing anything.')
    if confirmation != PHRASES[mode] % len(item_ids):
        raise ValidationError('Removal confirmation mismatch')
    return [known[key] for key in item_ids]


def delete(report, item_ids, mode, confirmation, *, home, state, progress=None, keep_going=None):
    """Remove the chosen suggestions of ``report``. Every path is checked again just before removal.

    ``progress(current=, done_files=, total_files=, done_items=, total_items=)`` is called as work advances;
    ``keep_going()`` returning False stops before the next item (what is already gone stays gone).
    """
    chosen = _plan(report, item_ids, mode, confirmation)
    total_files = sum(max(1, item.get('files', 1)) for item in chosen)
    deleted = failed = freed = base = 0
    errors = []
    stopped = False

    def report_progress(item, done):
        if progress:
            progress(current=item['path'], done_files=min(done, total_files), total_files=total_files,
                     done_items=deleted + failed, total_items=len(chosen))

    for item in chosen:
        if keep_going and not keep_going():
            stopped = True
            break
        path = Path(item['path'])
        weight = max(1, item.get('files', 1))
        ticks = [0]

        def tick(item=item, weight=weight, ticks=ticks, base=base):
            ticks[0] = min(ticks[0] + 1, weight)
            report_progress(item, base + ticks[0])

        report_progress(item, base)
        try:
            if not os.path.lexists(path) or trash.is_link(path):
                raise OSError('It is no longer there, or it became a link')
            if os.path.normcase(os.path.realpath(path)) != os.path.normcase(os.path.abspath(path)):
                raise OSError('A folder above it now points somewhere else')
            if classify_risk(path, home) == 'blocked' or _inside(path, state) or _inside(state, path):
                raise OSError('This place is protected')
            if mode == 'recycle':
                trash.move_to_trash(path)
            else:
                trash.delete_permanently(path, on_file=tick)
            deleted += 1
            freed += item.get('size', 0)
        except OSError as exc:
            failed += 1
            errors.append({'path': item['path'], 'error': str(exc)[:200]})
        base += weight
        report_progress(item, base)
    return {'deleted': deleted, 'failed': failed, 'bytes': freed, 'mode': mode, 'errors': errors[:20], 'stopped': stopped}


class Remover:
    """One removal at a time, in the background, with progress, cancel and a summary at the end."""

    IDLE = {'status': 'idle'}

    def __init__(self):
        import threading
        self._threading = threading
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.state = dict(self.IDLE)

    def start(self, kind, mode, total_items, total_files, work, after=None):
        """``work(progress, keep_going)`` returns the summary; ``after(summary)`` runs once it is done."""
        with self._lock:
            if self.state['status'] == 'running':
                raise ValidationError('A removal is already running')
            self._cancel = cancel = self._threading.Event()
            self.state = {'status': 'running', 'kind': kind, 'mode': mode, 'total_items': total_items,
                          'done_items': 0, 'total_files': total_files, 'done_files': 0, 'current': '',
                          'started': time.time(), 'result': None, 'error': None}
        self._threading.Thread(target=self._run, args=(work, cancel, after), daemon=True).start()

    def _run(self, work, cancel, after):
        def progress(**step):
            self.state.update(step)
        try:
            result = work(progress, lambda: not cancel.is_set())
            if after:
                after(result)
            final = {'status': 'done', 'result': result, 'current': ''}
            total = self.state.get('total_files', 0)
            final['done_files'] = total if not result.get('stopped') else self.state.get('done_files', 0)
            final['done_items'] = result.get('deleted', self.state.get('done_items', 0)) + result.get('failed', 0) \
                if 'deleted' in result else self.state.get('done_items', 0)
            self.state = {**self.state, **final}
        except Exception as exc:  # the state must always settle
            self.state = {**self.state, 'status': 'failed', 'error': str(exc)[:300], 'current': ''}

    def cancel(self):
        self._cancel.set()

    def running(self) -> bool:
        return self.state.get('status') == 'running'

    def status(self):
        return dict(self.state)

    def dismiss(self):
        with self._lock:
            if self.state['status'] != 'running':
                self.state = dict(self.IDLE)


class ScanService:
    """One read-only disk scan at a time, in the background, with progress and cancel."""

    def __init__(self):
        import threading
        self._threading = threading
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.state = {'status': 'idle', 'seen': 0, 'report': None, 'error': None}
        self.remover = Remover()

    def start(self, root, **kwargs):
        with self._lock:
            if self.state['status'] == 'scanning':
                raise ValidationError('A disk scan is already running')
            if not Path(root).expanduser().is_dir():
                raise ValidationError('Choose an existing folder')
            self._cancel = cancel = self._threading.Event()
            self.state = {'status': 'scanning', 'seen': 0, 'report': None, 'error': None, 'root': str(root)}
        self._threading.Thread(target=self._run, args=(root, cancel, kwargs), daemon=True).start()

    def _run(self, root, cancel, kwargs):
        def progress(seen):
            self.state['seen'] = seen
        try:
            report = scan(root, keep_going=lambda: not cancel.is_set(), progress=progress, **kwargs)
            self.state = {**self.state, 'status': 'done', 'report': report, 'seen': report['scanned_files']}
        except Cancelled:
            self.state = {**self.state, 'status': 'cancelled'}
        except Exception as exc:  # the state must always settle
            self.state = {**self.state, 'status': 'failed', 'error': str(exc)[:300]}

    def cancel(self):
        self._cancel.set()

    def status(self):
        return dict(self.state)

    def _forget_gone(self, report, item_ids):
        gone = {item['id'] for item in report['items'] if item['id'] in set(item_ids) and not os.path.lexists(item['path'])}
        report['items'] = [item for item in report['items'] if item['id'] not in gone]
        for key in ('top_level', 'biggest_files', 'biggest_folders'):        # the maps must not show what is gone
            report[key] = [entry for entry in report.get(key, []) if os.path.lexists(entry['path'])]
        usage = shutil.disk_usage(report['root'])
        report['disk'] = {'total': usage.total, 'used': usage.used, 'free': usage.free}

    def delete(self, item_ids, mode, confirmation, **kwargs):
        """Remove and wait for the result (used by tests and scripts)."""
        with self._lock:
            report = self.state.get('report')
            if self.state['status'] != 'done' or not report:
                raise ValidationError('Look at your disk first, then choose what to remove')
            result = delete(report, item_ids, mode, confirmation, **kwargs)
            self._forget_gone(report, item_ids)
            return result

    def start_delete(self, item_ids, mode, confirmation, **kwargs):
        """Check everything now, then remove in the background. Watch it with ``removal_status``."""
        with self._lock:
            report = self.state.get('report')
            if self.state['status'] != 'done' or not report:
                raise ValidationError('Look at your disk first, then choose what to remove')
            chosen = _plan(report, item_ids, mode, confirmation)

            def work(progress, keep_going):
                return delete(report, item_ids, mode, confirmation, progress=progress, keep_going=keep_going, **kwargs)

            def after(result):
                with self._lock:
                    self._forget_gone(report, item_ids)

            self.remover.start('cleanup', mode, len(chosen), sum(max(1, i.get('files', 1)) for i in chosen), work, after)

    def removal_status(self):
        return self.remover.status()

    def cancel_removal(self):
        self.remover.cancel()

    def removal_running(self) -> bool:
        return self.remover.running()
