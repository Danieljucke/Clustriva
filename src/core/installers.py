"""Explicitly approved, tightly allowlisted software installation helpers.

An installation is only started after a direct user confirmation. Commands are
executed with a list of arguments, never through a shell. Not a general terminal.
"""
from __future__ import annotations
import os
import subprocess
import sys
import threading
import uuid
from .engine import ValidationError
from . import process

WIN_PACKAGES={'ffmpeg':'Gyan.FFmpeg','chromaprint':'AcoustID.Chromaprint'}
PIP_PACKAGES={'pillow':'Pillow','imagehash':'ImageHash','opencv':'opencv-python'}


def installation_command(tool: str, platform: str | None = None):
    platform=platform or sys.platform
    if tool in WIN_PACKAGES and platform=='win32':
        return ['winget','install','-e','--id',WIN_PACKAGES[tool],
                '--source','winget','--silent','--accept-package-agreements','--accept-source-agreements']
    if tool in PIP_PACKAGES:
        if getattr(sys,'frozen',False):
            # The packaged app is not a Python interpreter: sys.executable is Clustriva.exe.
            raise ValidationError('This library cannot be installed from the packaged Clustriva app. Clustriva works without it, or you can install it in a development environment.')
        command=[sys.executable,'-m','pip','install']
        # Do not change the global Python installation where a user site is possible.
        if sys.prefix==sys.base_prefix:command.append('--user')
        return command+[PIP_PACKAGES[tool]]
    if tool in WIN_PACKAGES:
        raise ValidationError('System package installation is supported on Windows through winget only. On Linux/macOS, install FFmpeg/Chromaprint using your system package manager.')
    raise ValidationError('Unapproved package')


def availability(platform: str | None = None) -> dict:
    """Which installs this runtime can honestly offer, with a readable reason when one is unavailable.

    Derived from installation_command, so the page never offers an action the backend would refuse.
    """
    found={}
    for tool in [*WIN_PACKAGES,*PIP_PACKAGES]:
        try:
            installation_command(tool,platform)
            found[tool]={'available':True,'reason':''}
        except ValidationError as exc:
            found[tool]={'available':False,'reason':str(exc)}
    return found


class InstallManager:
    def __init__(self):
        self.jobs={}
        self.lock=threading.RLock()

    def start(self,tool,confirmation):
        if confirmation!='INSTALL '+tool:raise ValidationError('Installation confirmation mismatch')
        argv=installation_command(tool)
        jid=uuid.uuid4().hex[:12]
        with self.lock:
            self.jobs[jid]={'id':jid,'tool':tool,'status':'queued','exit_code':None,'message':'Installation queued'}
        threading.Thread(target=self._worker,args=(jid,argv),daemon=True).start()
        return self.get(jid)

    def _worker(self,jid,argv):
        with self.lock:self.jobs[jid]['status']='running'
        try:
            proc=process.run(argv,capture_output=True,text=True,errors='replace',timeout=900,check=False,
                                shell=False,env={**os.environ,'PIP_DISABLE_PIP_VERSION_CHECK':'1'})
            status='completed' if proc.returncode==0 else 'failed'
            message=(proc.stdout or '')[-500:] if proc.returncode==0 else (proc.stderr or proc.stdout or '')[-500:]
            result={'status':status,'exit_code':proc.returncode,'message':message.strip() or status}
        except (subprocess.SubprocessError,OSError) as exc:
            result={'status':'failed','exit_code':None,'message':str(exc)[:500]}
        with self.lock:self.jobs[jid].update(result)

    def get(self,jid):
        with self.lock:
            job=self.jobs.get(jid)
            if not job:raise ValidationError('Unknown installation job')
            return dict(job)
