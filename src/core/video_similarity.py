"""Similar videos from sampled frames, plus SHA-256 for byte-identical copies.

A few frames are taken at the same relative positions of each video and reduced to 64-bit difference hashes.
Two videos match when their lengths agree and their frames agree. A match is a suggestion, never proof.
"""
from __future__ import annotations

import json

from . import keeper, process

SAMPLES = 8
MIN_EVIDENCE = 3          # informative frame pairs needed before anything can match
NEAR = 6                  # average differing bits (of 64): near identical
LIKELY = 10               # ... likely the same footage
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.mov', '.avi', '.m4v', '.webm', '.wmv', '.mpg', '.mpeg', '.3gp'}


def frame_hash(raw: bytes):
    """64-bit difference hash of a 9x8 grey frame, or None for a blank frame that proves nothing."""
    if len(raw) != 72:
        raise ValueError('expected a 9x8 grey frame')
    if max(raw) - min(raw) < 8:
        return None
    value = 0
    for row in range(8):
        for column in range(8):
            value = (value << 1) | (raw[row * 9 + column] < raw[row * 9 + column + 1])
    return value


def distance(a, b):
    """Average differing bits over frames both videos have, or None when there is too little evidence."""
    longest = max(a['duration'], b['duration'])
    if abs(a['duration'] - b['duration']) > max(1.5, 0.03 * longest):
        return None
    pairs = [(x, y) for x, y in zip(a['hashes'], b['hashes']) if x is not None and y is not None]
    if len(pairs) < MIN_EVIDENCE:
        return None
    return sum(bin(x ^ y).count('1') for x, y in pairs) / len(pairs)


def group(videos):
    """Groups of two or more matching videos. Each member is compared with the group's best copy only."""
    # Best first: highest resolution, then largest, then the original name rather than a "copy".
    ordered = sorted(videos, key=lambda v: (-(v['width'] * v['height']), -v['size_bytes'],
                                            keeper.keeper_key(v['path'])[0], v['path']))
    used, groups = set(), []
    for index, anchor in enumerate(ordered):
        if index in used:
            continue
        members = [dict(anchor, tier='best', distance=0)]
        for other_index in range(index + 1, len(ordered)):
            if other_index in used:
                continue
            other = ordered[other_index]
            if other['sha256'] == anchor['sha256']:
                tier, score = 'exact', 0
            else:
                score = distance(anchor, other)
                if score is None or score > LIKELY:
                    continue
                tier = 'near_identical' if score <= NEAR else 'likely_variant'
            used.add(other_index)
            members.append(dict(other, tier=tier, distance=round(score, 1)))
        if len(members) > 1:
            used.add(index)
            groups.append(members)
    return groups


def probe(ffprobe: str, path):
    """(duration seconds, width, height) of the first video stream. Raises ValueError for anything else."""
    result = process.run([ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                          'stream=width,height:format=duration', '-of', 'json', str(path)],
                         capture_output=True, timeout=60)
    data = json.loads(result.stdout or b'{}')
    stream = (data.get('streams') or [{}])[0]
    duration = float((data.get('format') or {}).get('duration') or 0)
    width, height = int(stream.get('width') or 0), int(stream.get('height') or 0)
    if result.returncode or duration <= 0 or width < 1 or height < 1:
        raise ValueError('not a readable video')
    return duration, width, height


def sample_hashes(ffmpeg: str, path, duration: float, keep_going=lambda: True):
    hashes = []
    for index in range(SAMPLES):
        if not keep_going():
            break
        position = duration * (index + 0.5) / SAMPLES
        result = process.run([ffmpeg, '-v', 'error', '-nostdin', '-ss', f'{position:.3f}', '-i', str(path),
                              '-frames:v', '1', '-vf', 'scale=9:8:flags=area,format=gray', '-f', 'rawvideo', '-'],
                             capture_output=True, timeout=120)
        hashes.append(frame_hash(result.stdout[:72]) if len(result.stdout) >= 72 else None)
    return hashes
