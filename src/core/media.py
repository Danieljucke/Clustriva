"""Conservative read-only video part detection and lossless FFmpeg concatenation.

Merge never deletes original clips and never overwrites an existing output.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

from .engine import ValidationError
from . import process
from . import windows_names

VIDEO_EXT={'.mp4','.mkv','.mov','.m4v','.webm','.avi','.ts','.mts','.m2ts'}
PART=re.compile(r'^(?P<base>.+?)[ ._-]+(?:part|pt|partie)[ ._-]?(?P<num>\d{1,3})$',re.I)
NUMBERED=re.compile(r'^(?P<base>.+?)[ ._-](?P<num>0\d|[1-9]\d{1,2})$',re.I)


def _part_info(path:Path):
    stem=path.stem
    m=PART.fullmatch(stem) or NUMBERED.fullmatch(stem)
    if not m:return None
    number=int(m.group('num'))
    if not 1<=number<=999:return None
    base=m.group('base').strip(' _-.')
    if not base:return None
    return base,number


def detect_video_parts(folder):
    root=Path(folder).expanduser()
    if not root.is_dir() or root.is_symlink():raise ValidationError('Choose an existing video folder')
    groups={}
    for p in sorted(root.iterdir()):
        if not p.is_file() or p.is_symlink() or p.suffix.lower() not in VIDEO_EXT:continue
        part=_part_info(p)
        if part:
            base,index=part
            key=(base.casefold(),p.suffix.casefold())
            groups.setdefault(key,[]).append((index,p))
    result=[]
    for (base,ext),items in groups.items():
        if len(items)<2 or len(set(i for i,_ in items))!=len(items):continue
        ordered=sorted(items)
        # Incomplete sequences need manual identification; do not guess the missing clips.
        if [i for i,_ in ordered] != list(range(1,len(ordered)+1)):continue
        result.append({'name':ordered[0][1].stem.rsplit('_',1)[0] if '_' in ordered[0][1].stem else base,
                       'extension':ext,'parts':[p for _,p in ordered]})
    return result


def _probe_streams(path):
    try:
        res=process.run(['ffprobe','-v','error','-show_entries',
             'stream=codec_type,codec_name,width,height,sample_rate,channels','-of','json',str(path)],
             capture_output=True,text=True,timeout=30,check=True)
        streams=json.loads(res.stdout or '{}').get('streams')
        if not streams:raise ValidationError('No decodable video/audio streams')
        return tuple(tuple(sorted(d.items())) for d in streams)
    except (subprocess.SubprocessError,OSError,ValueError) as exc:
        raise ValidationError(f'FFprobe cannot inspect {path.name}') from exc


def _quote_ffconcat(p):
    # FFmpeg concat demuxer escaping for apostrophes/backslashes, not shell quoting.
    value=str(p.resolve()).replace('\\','\\\\').replace("'", "'\\''")
    return "file '"+value+"'\n"


def _describe_incompatibility(files, profiles):
    """Name the first stream property that differs from the first part, or None when all match."""
    reference = profiles[0]
    for index, profile in enumerate(profiles[1:], 1):
        if profile == reference:
            continue
        ref_streams = [dict(stream) for stream in reference]
        streams = [dict(stream) for stream in profile]
        if len(streams) != len(ref_streams):
            return f"'{files[index].name}' has {len(streams)} stream(s), '{files[0].name}' has {len(ref_streams)}"
        for number, (expected, actual) in enumerate(zip(ref_streams, streams), 1):
            for key in sorted(set(expected) | set(actual)):
                if expected.get(key) != actual.get(key):
                    return (f"'{files[index].name}' stream {number} {key} is {actual.get(key)!r}, "
                            f"but '{files[0].name}' has {expected.get(key)!r}")
    return None


def merge_videos(parts,output,confirmation):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValidationError('FFmpeg and ffprobe are required')
    files=[Path(p).expanduser().resolve() for p in parts]
    if not 2<=len(files)<=200:raise ValidationError('Choose 2–200 video parts')
    if len(set(files))!=len(files):raise ValidationError('Repeated input path')
    target=Path(output).expanduser()
    if not target.is_absolute():raise ValidationError('Output must be an absolute path')
    target=target.resolve()
    unsafe=windows_names.target_problem(target)
    if unsafe:raise ValidationError('Unsafe output name: '+unsafe)
    if confirmation!='MERGE '+target.name:raise ValidationError('Merge confirmation mismatch')
    if target.exists() or target.is_symlink() or target in files:raise ValidationError('Output exists or overlaps the inputs')
    if not target.parent.is_dir() or target.parent.is_symlink():raise ValidationError('Choose an existing output folder')
    extensions={p.suffix.lower() for p in files}
    if len(extensions)!=1 or target.suffix.lower() not in extensions or not extensions.issubset(VIDEO_EXT):
        raise ValidationError('Video parts/output must share a supported container format')
    for p in files:
        if not p.is_file() or p.is_symlink():raise ValidationError('Video part missing or symbolic link')
    profiles=[_probe_streams(p) for p in files]
    problem=_describe_incompatibility(files,profiles)
    if problem:raise ValidationError('Incompatible streams; lossless concatenation is not safe: '+problem)
    list_file=None
    temp_output=target.parent/('.clustriva-'+uuid.uuid4().hex+target.suffix)
    try:
        with tempfile.NamedTemporaryFile('w',suffix='.ffconcat',prefix='.clustriva-',dir=target.parent,
                                         encoding='utf-8',delete=False) as f:
            list_file=Path(f.name)
            for p in files:f.write(_quote_ffconcat(p))
        proc=process.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-f','concat','-safe','0',
                             '-i',str(list_file),'-map','0','-c','copy','-n',str(temp_output)],
                             capture_output=True,text=True,timeout=3600)
        if proc.returncode!=0 or not temp_output.is_file() or temp_output.stat().st_size<=0:
            raise ValidationError('FFmpeg merge failed: '+(proc.stderr or '')[-350:])
        _probe_streams(temp_output)
        # Destination reservation is atomic and refuses to replace a file that appears during FFmpeg.
        os.link(temp_output,target)
        return {'output':str(target),'bytes':target.stat().st_size,'part_count':len(files),'sources_preserved':True}
    except FileExistsError as exc:
        raise ValidationError('Output appeared during processing; source files preserved') from exc
    finally:
        if list_file and list_file.exists():list_file.unlink()
        if temp_output.exists():temp_output.unlink()
