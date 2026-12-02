"""The holding folder (quarantine): what it keeps, and emptying it on purpose.

Set-aside files stay there so they can be restored. Emptying is the only way their space is freed, and it
ends Undo for those jobs.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import trash
from .engine import ValidationError

PHRASES = {'recycle': 'RECYCLE %d', 'permanent': 'DELETE FOREVER %d'}


def _held(engine, db, job_id):
    """[(operation id, path)] of files of a job that really sit inside that job's own holding folder."""
    root = os.path.normcase(os.path.abspath(engine.state_dir / 'quarantine' / job_id)) + os.sep
    found = []
    for row in db.execute('SELECT id,destination FROM operations WHERE job_id=? AND status="moved"', (job_id,)):
        path = Path(row['destination'])
        real = os.path.normcase(os.path.realpath(path))
        if real.startswith(root) and path.is_file() and not trash.is_link(path):
            found.append((row['id'], path))
    return found


def summary(engine):
    jobs = []
    with engine._db() as db:
        rows = db.execute("""SELECT id,kind,source,created,status FROM jobs
            WHERE status IN ('quarantined','restored') ORDER BY created DESC""").fetchall()
        for row in rows:
            held = _held(engine, db, row['id'])
            if held:
                jobs.append({'id': row['id'], 'kind': row['kind'], 'source': row['source'], 'created': row['created'],
                             'files': len(held), 'bytes': sum(path.stat().st_size for _, path in held)})
    return {'jobs': jobs, 'files': sum(j['files'] for j in jobs), 'bytes': sum(j['bytes'] for j in jobs),
            'folder': str(engine.state_dir / 'quarantine')}


def purge(engine, job_ids, mode, confirmation, *, progress=None, keep_going=None):
    """Remove the held files of the chosen jobs. ``confirmation`` states the mode and the exact file count."""
    if mode not in PHRASES or not isinstance(job_ids, list) or not job_ids or any(not isinstance(j, str) for j in job_ids):
        raise ValidationError('Choose what to empty')
    with engine.lock, engine._batch():
        plan = {}
        for job_id in dict.fromkeys(job_ids):
            job = engine.get_job(job_id)
            if job['status'] not in ('quarantined', 'restored'):
                raise ValidationError('Only finished set-aside tasks can be emptied')
            engine._refuse_if_unresolved(job_id)
            with engine._db() as db:
                plan[job_id] = _held(engine, db, job_id)
        count = sum(len(files) for files in plan.values())
        if confirmation != PHRASES[mode] % count:
            raise ValidationError('Removal confirmation mismatch')
        files = freed = failed = 0
        stopped = False
        for job_id, held in plan.items():
            for operation, path in held:
                if keep_going and not keep_going():
                    stopped = True
                    break
                if progress:
                    progress(current=str(path), done_files=files + failed, total_files=count)
                try:
                    size = path.stat().st_size
                    (trash.move_to_trash if mode == 'recycle' else trash.delete_permanently)(path)
                except OSError as exc:
                    failed += 1
                    with engine._db() as db:
                        db.execute('UPDATE operations SET reason=? WHERE id=?', (str(exc)[:300], operation))
                    continue
                files += 1
                freed += size
                with engine._db() as db:
                    db.execute('UPDATE operations SET status="purged",reason=NULL WHERE id=?', (operation,))
                if progress:
                    progress(current=str(path), done_files=files + failed, total_files=count)
            _remove_empty_folders(engine.state_dir / 'quarantine' / job_id)
            with engine._db() as db:
                left = db.execute('SELECT count(*) FROM operations WHERE job_id=? AND status="moved"', (job_id,)).fetchone()[0]
            if not left and held:
                engine._set(job_id, status='purged')
            if stopped:
                break
    return {'files': files, 'bytes': freed, 'failed': failed, 'mode': mode, 'stopped': stopped}


def count_held(engine, job_ids):
    """How many files the chosen jobs hold, for the confirmation phrase and the progress bar."""
    if not isinstance(job_ids, list) or not job_ids or any(not isinstance(j, str) for j in job_ids):
        raise ValidationError('Choose what to empty')
    with engine._db() as db:
        return sum(len(_held(engine, db, job_id)) for job_id in dict.fromkeys(job_ids))


def _remove_empty_folders(root: Path) -> None:
    if not root.is_dir() or trash.is_link(root):
        return
    for folder, _, _ in sorted(os.walk(root), key=lambda entry: len(entry[0]), reverse=True):
        try:
            os.rmdir(folder)        # refuses a folder that still holds something
        except OSError:
            pass
