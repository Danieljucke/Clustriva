#!/usr/bin/env python3
"""MeloShelf - recherche locale, en lecture seule, de doublons audio.

Python 3.10+ et Chromaprint (fpcalc) dans le PATH.
Aucune dépendance pip. CSV compatible Excel, XLSX natif, JSON optionnel.

Exemple Windows :
  py meloshelf_doublons.py "G:\\Music" "G:\\my personal files" --cross-folder-only --xlsx

Les empreintes sont mises en cache, pour reprendre un scan interrompu.
Aucune musique n'est modifiée, déplacée ou supprimée.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from itertools import chain
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
import subprocess
from . import process
import threading
import time
from dataclasses import dataclass
from typing import Optional, Callable
import xml.sax.saxutils as xmlutils
import zipfile
import zlib

# Exclusion intentionnelle de .mp4, .mov, .mkv et autres conteneurs vidéo.
AUDIO_EXTENSIONS = {
    '.mp3', '.flac', '.wav', '.m4a', '.aac', '.ogg', '.opus',
    '.wma', '.aiff', '.aif', '.ape', '.mka',
}
MIN_FRAMES = 60
# One shared default for the engine and the standalone CLI. Acoustic matches are review
# suggestions; a higher threshold means fewer, more conservative suggestions.
DEFAULT_THRESHOLD = 0.93


class AnalysisCancelled(Exception):
    """Raised inside a comparison when the caller asks to stop (cancel)."""
COLUMNS = ('Fichier A', 'Fichier B', 'Type', 'Similarité (%)',
           'Durée A (s)', 'Durée B (s)')


@dataclass(frozen=True)
class AudioFile:
    path: Path
    duration: float
    fingerprint: tuple[int, ...]
    size: int


def looks_like_audio(path: Path) -> bool:
    """Filtre rapide sur l'extension ET la signature réelle du conteneur.

    Ce n'est pas un décodeur : fpcalc reste la vérification finale.
    Un MP3 avec tags ID3 volumineux est admis sans analyser les tags.
    """
    ext = path.suffix.lower()
    if ext not in AUDIO_EXTENSIONS:
        return False
    try:
        with path.open('rb') as handle:
            head = handle.read(4096 if ext == '.mp3' else 64)
    except OSError:
        return False
    if len(head) < 4:
        return False
    if ext == '.mp3':
        if head.startswith(b'ID3'):
            return True
        # Le flux MPEG peut commencer après une courte séquence de junk.
        return any(head[i] == 0xff and (head[i + 1] & 0xe0) == 0xe0
                   and ((head[i + 1] >> 1) & 0x03) != 0
                   for i in range(len(head) - 1))
    if ext == '.flac':
        return head.startswith(b'fLaC')
    if ext == '.wav':
        return head[:4] in (b'RIFF', b'RF64', b'BW64') and head[8:12] == b'WAVE'
    if ext in ('.ogg', '.opus'):
        return head.startswith(b'OggS')
    if ext == '.m4a':
        return head[4:8] == b'ftyp'
    if ext == '.aac':
        return head.startswith(b'ADIF') or (head[0] == 0xff and (head[1] & 0xf6) == 0xf0)
    if ext in ('.aif', '.aiff'):
        return head[:4] == b'FORM' and head[8:12] in (b'AIFF', b'AIFC')
    if ext == '.wma':
        return head.startswith(bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c'))
    if ext == '.ape':
        return head.startswith(b'MAC ')
    if ext == '.mka':
        return head.startswith(b'\x1a\x45\xdf\xa3')
    return False


def scan_files(roots: list[Path]) -> list[Path]:
    """Scanne récursivement sans suivre les symlinks ni inclure les non-audios."""
    files: dict[str, Path] = {}
    for root in roots:
        if root.is_file():
            candidates = (root,)
        elif root.is_dir():
            # Générateur : évite de construire de gigantesques listes de fichiers.
            candidates = (Path(parent) / name
                          for parent, _dirs, names in os.walk(root, followlinks=False)
                          for name in names if Path(name).suffix.lower() in AUDIO_EXTENSIONS)
        else:
            continue
        for path in candidates:
            if path.suffix.lower() not in AUDIO_EXTENSIONS or path.is_symlink():
                continue
            if not looks_like_audio(path):
                continue
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_file():
                    continue
            except OSError:
                continue
            files[os.path.normcase(str(resolved))] = resolved
    return sorted(files.values(), key=lambda p: str(p).casefold())


def find_fpcalc(value: str) -> str:
    found = shutil.which(value)
    if found:
        return found
    candidate = Path(value).expanduser()
    is_explicit = candidate.is_absolute() or candidate.parent != Path('.')
    if is_explicit and candidate.is_file():
        return str(candidate.resolve())
    if sys.platform == 'darwin' and value == 'fpcalc':
        for location in ('/opt/homebrew/bin/fpcalc', '/usr/local/bin/fpcalc', '/opt/local/bin/fpcalc'):
            found = shutil.which(location)
            if found:
                return found
    raise RuntimeError(
        f'fpcalc introuvable : {value!r}. Ajoute-le au PATH ou utilise '
        '--fpcalc "C:\\chemin\\vers\\fpcalc.exe"'
    )


def calculate_fingerprint(fpcalc: str, path: Path, seconds: int,
                          timeout: int = 180) -> AudioFile:
    command = [fpcalc, '-json', '-raw', '-length', str(seconds), str(path)]
    try:
        result = process.run(command, capture_output=True, text=True,
                                encoding='utf-8', errors='replace',
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'fpcalc : délai de {timeout} s dépassé') from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or 'erreur inconnue').strip()
        raise RuntimeError(detail[-350:])
    try:
        payload = json.loads(result.stdout)
        duration = float(payload['duration'])
        raw = payload['fingerprint']
        if not isinstance(raw, list):
            raise ValueError('format brut attendu : liste d\'entiers')
        fingerprint = tuple(int(word) & 0xffffffff for word in raw)
        if duration <= 0 or not fingerprint:
            raise ValueError('durée ou empreinte vide')
    except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
        raise RuntimeError(f'sortie fpcalc invalide : {exc}') from exc
    return AudioFile(path=path, duration=duration, fingerprint=fingerprint,
                     size=path.stat().st_size)


def fingerprint_similarity(left: tuple[int, ...], right: tuple[int, ...],
                           *, max_shift: int = 30,
                           min_similarity: float = 0.0) -> Optional[float]:
    """Similarité Hamming alignée, heuristique et non probabilité.

    Rejette rapidement un alignement lorsqu'il ne peut plus franchir le seuil.
    Exige un chevauchement d'au moins 85 % de la plus longue empreinte.
    """
    if min(len(left), len(right)) < MIN_FRAMES:
        return None
    min_overlap = max(MIN_FRAMES, int(max(len(left), len(right)) * 0.85))
    best = -1.0
    shifts = [0] + [s for k in range(1, max_shift + 1) for s in (-k, k)]
    for shift in shifts:
        start = max(0, -shift)
        end = min(len(left), len(right) - shift)
        overlap = end - start
        if overlap < min_overlap:
            continue
        # Si le nombre de bits différents dépasse cette limite, l'alignement
        # ne pourra plus améliorer le résultat ni franchir le seuil.
        target = max(min_similarity, best) if best >= 0 else min_similarity
        max_mismatch = (1.0 - target) * 32 * overlap
        mismatched = 0
        for i in range(start, end):
            mismatched += (left[i] ^ right[i + shift]).bit_count()
            if mismatched > max_mismatch + 1e-9:
                break
        else:
            score = 1.0 - mismatched / (32 * overlap)
            if score > best:
                best = score
                if score == 1.0:
                    break
    return None if best < 0 else best


def compare_audio(left: AudioFile, right: AudioFile, *, threshold: float,
                  duration_gap: float, max_shift: int) -> Optional[float]:
    if abs(left.duration - right.duration) > duration_gap:
        return None
    score = fingerprint_similarity(left.fingerprint, right.fingerprint,
                                   max_shift=max_shift, min_similarity=threshold)
    return score if score is not None and score >= threshold else None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def default_cache_path() -> Path:
    base = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else os.environ.get('XDG_CACHE_HOME')
    if not base:
        base = str(Path.home() / ('.cache' if os.name != 'nt' else 'AppData/Local'))
    return Path(base) / 'MeloShelf' / 'fingerprints.sqlite3'


class FingerprintCache:
    """Cache persistant pour reprendre les scans sans recalculer les empreintes."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute('''CREATE TABLE IF NOT EXISTS fingerprints (
            path TEXT PRIMARY KEY, size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL, seconds INTEGER NOT NULL,
            duration REAL NOT NULL, fingerprint BLOB NOT NULL
        )''')
        self.db.commit()

    def get(self, path: Path, seconds: int) -> Optional[AudioFile]:
        try:
            stat = path.stat()
            row = self.db.execute('''SELECT duration, fingerprint FROM fingerprints
                WHERE path=? AND size=? AND mtime_ns=? AND seconds=?''',
                (str(path), stat.st_size, stat.st_mtime_ns, seconds)).fetchone()
            if row is None:
                return None
            data = zlib.decompress(row[1])
            if len(data) % 4 or not data:
                return None
            nums = struct.unpack(f'<{len(data) // 4}I', data)
            return AudioFile(path, float(row[0]), nums, stat.st_size)
        except (OSError, sqlite3.Error, ValueError, struct.error, zlib.error):
            return None

    def put(self, track: AudioFile, seconds: int) -> None:
        try:
            stat = track.path.stat()
            packed = struct.pack(f'<{len(track.fingerprint)}I', *track.fingerprint)
            self.db.execute('''INSERT OR REPLACE INTO fingerprints
                (path,size,mtime_ns,seconds,duration,fingerprint) VALUES (?,?,?,?,?,?)''',
                (str(track.path), stat.st_size, stat.st_mtime_ns, seconds,
                 track.duration, zlib.compress(packed, 3)))
            self.db.commit()  # Sauvegarde immédiate, même après Ctrl+C.
        except (OSError, sqlite3.Error, struct.error, ValueError):
            pass  # L'absence de cache ne doit jamais empêcher une analyse.

    def close(self) -> None:
        self.db.close()


class TerminalProgress:
    """Une seule ligne animée sur TTY, pas un fichier imprimé par étape."""

    def __init__(self):
        self.enabled = sys.stderr.isatty()
        self._message = 'Préparation...'
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if not self.enabled:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def update(self, message: str) -> None:
        with self._lock:
            self._message = message

    def _loop(self) -> None:
        frames = '|/-\\'
        i = 0
        while not self._stop.is_set():
            with self._lock:
                message = self._message
            width = max(30, shutil.get_terminal_size(fallback=(100, 24)).columns - 2)
            content = f' {frames[i % len(frames)]} {message}'[:width]
            sys.stderr.write('\r' + content.ljust(width))
            sys.stderr.flush()
            i += 1
            self._stop.wait(0.16)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        if self.enabled:
            width = max(30, shutil.get_terminal_size(fallback=(100, 24)).columns - 2)
            sys.stderr.write('\r' + (' ' * width) + '\r')
            sys.stderr.flush()


def find_matches(tracks: list[AudioFile], *, threshold: float,
                 duration_gap: float, max_shift: int, cross_folder_only: bool,
                 progress: Optional[TerminalProgress] = None,
                 keep_going: Optional[Callable[[], bool]] = None) -> list[dict]:
    tracks = sorted(tracks, key=lambda item: item.duration)
    matches: list[dict] = []
    hashes: dict[Path, str] = {}
    for i, left in enumerate(tracks):
        if progress and (i % 25 == 0 or i + 1 == len(tracks)):
            progress.update(f'Comparaison : {i + 1:,}/{len(tracks):,} '
                            f'({(i + 1) / len(tracks):.0%}) | '
                            f'{len(matches)} paire(s) possible(s)')
        for right in tracks[i + 1:]:
            if keep_going is not None and not keep_going():
                raise AnalysisCancelled()
            if right.duration - left.duration > duration_gap:
                break
            if cross_folder_only and left.path.parent == right.path.parent:
                continue
            score = compare_audio(left, right, threshold=threshold,
                                  duration_gap=duration_gap, max_shift=max_shift)
            if score is None:
                continue
            kind = 'acoustic'
            if left.size == right.size:
                try:
                    for track in (left, right):
                        if track.path not in hashes:
                            hashes[track.path] = sha256_file(track.path)
                    if hashes[left.path] == hashes[right.path]:
                        kind = 'exact_sha256'
                except OSError:
                    pass
            matches.append({
                'file_a': str(left.path), 'file_b': str(right.path),
                'similarity': round(score, 5), 'kind': kind,
                'duration_a': left.duration, 'duration_b': right.duration,
            })
    matches.sort(key=lambda m: (m['kind'] != 'exact_sha256', -m['similarity']))
    return matches


def report_rows(matches: list[dict]):
    for match in matches:
        yield (match['file_a'], match['file_b'],
               'Identique (SHA-256)' if match['kind'] == 'exact_sha256' else 'Acoustique (à vérifier)',
               round(match['similarity'] * 100, 2),
               round(match['duration_a'], 2), round(match['duration_b'], 2))


def export_csv(path: Path, matches: list[dict]) -> None:
    """CSV UTF-8 avec BOM et séparateur ;, bien reconnu par Excel FR."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle, delimiter=';')
        writer.writerow(COLUMNS)
        for row in report_rows(matches):
            writer.writerow([("'" + value) if isinstance(value, str) and
                             value.lstrip().startswith(('=', '+', '-', '@'))
                             else value for value in row])


def _excel_col(index: int) -> str:
    result = ''
    while index:
        index, rem = divmod(index - 1, 26)
        result = chr(65 + rem) + result
    return result


def _cell_xml(address: str, value: object, *, header: bool = False) -> str:
    style = ' s="1"' if header else ''
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{address}"{style}><v>{value}</v></c>'
    # Les chaînes sont toujours des textes (pas des formules exécutables).
    clean = ''.join(ch for ch in str(value) if ch in '\t\n\r' or ord(ch) >= 32)
    return (f'<c r="{address}"{style} t="inlineStr"><is><t xml:space="preserve">'
            f'{xmlutils.escape(clean)}</t></is></c>')


def export_xlsx(path: Path, matches: list[dict]) -> None:
    """XLSX simple et valide via les bibliothèques standard, sans pip/Excel installé."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content_types = '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>'''
    package_rels = '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>'''
    workbook = '''<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="Doublons" sheetId="1" r:id="rId1"/></sheets></workbook>'''
    workbook_rels = '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>'''
    styles = '''<?xml version="1.0" encoding="UTF-8"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF16324F"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>
</styleSheet>'''
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in (
            ('[Content_Types].xml', content_types),
            ('_rels/.rels', package_rels),
            ('xl/workbook.xml', workbook),
            ('xl/_rels/workbook.xml.rels', workbook_rels),
            ('xl/styles.xml', styles),
        ):
            zf.writestr(name, content)
        with zf.open('xl/worksheets/sheet1.xml', 'w') as sheet:
            def write(text: str) -> None:
                sheet.write(text.encode('utf-8'))
            write('<?xml version="1.0" encoding="UTF-8"?>'
                  '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                  '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" '
                  'topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                  '</sheetView></sheetViews><cols><col min="1" max="2" width="55" customWidth="1"/>'
                  '<col min="3" max="3" width="28" customWidth="1"/>'
                  '<col min="4" max="6" width="19" customWidth="1"/></cols><sheetData>')
            for rownum, values in enumerate(chain((COLUMNS,), report_rows(matches)), 1):
                write(f'<row r="{rownum}">')
                for colnum, value in enumerate(values, 1):
                    write(_cell_xml(f'{_excel_col(colnum)}{rownum}', value,
                                    header=rownum == 1))
                write('</row>')
            write('</sheetData><autoFilter ref="A1:F' + str(len(matches) + 1) + '"/>'
                  '</worksheet>')


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='MeloShelf - détecter les doublons audio (lecture seule).',
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument('folders', nargs='+', type=Path,
                        help='Dossiers à scanner récursivement, ou fichiers audio')
    parser.add_argument('--fpcalc', default='fpcalc',
                        help='Commande ou chemin complet de fpcalc.exe')
    parser.add_argument('--threshold', type=float, default=DEFAULT_THRESHOLD,
                        help='Seuil de similarité acoustique (0 à 1]')
    parser.add_argument('--duration-gap', type=float, default=3.0,
                        help='Écart de durée maximal (secondes)')
    parser.add_argument('--max-shift', type=int, default=30,
                        help='Décalage maximal (trames Chromaprint)')
    parser.add_argument('--seconds', type=int, default=120,
                        help='Secondes analysées par piste (0 = piste entière)')
    parser.add_argument('--timeout', type=int, default=180,
                        help='Timeout fpcalc par piste (secondes)')
    parser.add_argument('--cross-folder-only', action='store_true',
                        help='Ignorer les paires dans le même dossier parent')
    parser.add_argument('--csv', type=Path, default=Path('doublons_meloshelf.csv'),
                        metavar='REPORT.csv', help='Exporter en CSV (par défaut activé)')
    parser.add_argument('--no-csv', action='store_true',
                        help='Désactiver le CSV automatique')
    parser.add_argument('--xlsx', nargs='?', type=Path,
                        const=Path('doublons_meloshelf.xlsx'), default=None,
                        metavar='REPORT.xlsx', help='Exporter aussi en vrai fichier Excel')
    parser.add_argument('--json', type=Path, metavar='REPORT.json',
                        help='Rapport JSON avec détails des fichiers non décodables')
    parser.add_argument('--cache', type=Path, default=default_cache_path(),
                        help='Emplacement du cache persistant des empreintes')
    parser.add_argument('--no-cache', action='store_true',
                        help='Ne pas utiliser le cache')
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)
    if not 0 < args.threshold <= 1:
        parser.error('--threshold doit être dans ]0, 1]')
    if args.duration_gap < 0 or args.max_shift < 0 or args.seconds < 0 or args.timeout <= 0:
        parser.error('--duration-gap, --max-shift et --seconds >= 0, --timeout > 0')
    missing = [str(root) for root in args.folders if not root.exists()]
    if missing:
        parser.error('chemin(s) introuvable(s) : ' + ', '.join(missing))
    try:
        fpcalc = find_fpcalc(args.fpcalc)
    except RuntimeError as exc:
        print(f'Erreur : {exc}', file=sys.stderr)
        return 2

    progress = TerminalProgress()
    cache: Optional[FingerprintCache] = None
    try:
        if not args.no_cache:
            try:
                cache = FingerprintCache(args.cache)
            except (OSError, sqlite3.Error) as exc:
                print(f'Cache indisponible ({exc}) : analyse sans cache.', file=sys.stderr)
        progress.start()
        progress.update('Recherche des fichiers audio...')
        paths = scan_files(args.folders)
        tracks: list[AudioFile] = []
        errors: list[dict[str, str]] = []
        cache_hits = 0
        for index, path in enumerate(paths, 1):
            progress.update(f'Analyse audio : {index:,}/{len(paths):,} '
                            f'({index / len(paths):.0%}) | '
                            f'{len(tracks):,} validés | {len(errors)} ignorés | '
                            f'{cache_hits:,} en cache')
            try:
                cached = cache.get(path, args.seconds) if cache else None
                if cached:
                    track = cached
                    cache_hits += 1
                else:
                    track = calculate_fingerprint(fpcalc, path, args.seconds, args.timeout)
                    if cache:
                        cache.put(track, args.seconds)
                tracks.append(track)
            except (RuntimeError, OSError) as exc:
                # Un média corrompu n'interrompt pas le scan ni ne pollue le terminal.
                errors.append({'path': str(path), 'error': str(exc)})
        matches = find_matches(tracks, threshold=args.threshold,
                               duration_gap=args.duration_gap,
                               max_shift=args.max_shift,
                               cross_folder_only=args.cross_folder_only,
                               progress=progress) if tracks else []
        progress.stop()
    except KeyboardInterrupt:
        progress.stop()
        print('\nAnalyse interrompue avec Ctrl+C. Les empreintes déjà calculées '
              'sont conservées dans le cache.', file=sys.stderr)
        return 130
    except OSError as exc:
        progress.stop()
        print(f'Erreur I/O : {exc}', file=sys.stderr)
        return 1
    finally:
        if cache:
            cache.close()

    print(f'\nMeloShelf | {len(matches)} paire(s) de doublons possibles.')
    if not matches:
        print('Aucun doublon trouvé avec les critères actuels.')
    for index, match in enumerate(matches, 1):
        kind = ('IDENTIQUES (SHA-256)' if match['kind'] == 'exact_sha256'
                else 'ACOUSTIQUES (à vérifier)')
        print(f'\n[{index}] {kind} | similarité {match["similarity"]:.1%}')
        print(f'    A : {match["file_a"]}')
        print(f'    B : {match["file_b"]}')

    try:
        if not args.no_csv:
            export_csv(args.csv, matches)
            print(f'\nCSV   : {args.csv.resolve()}')
        if args.xlsx is not None:
            export_xlsx(args.xlsx, matches)
            print(f'Excel : {args.xlsx.resolve()}')
        if args.json:
            report = {
                'scanned': len(paths), 'fingerprinted': len(tracks),
                'cache_hits': cache_hits, 'threshold': args.threshold,
                'duration_gap': args.duration_gap, 'seconds': args.seconds,
                'matches': matches, 'errors': errors,
            }
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                 encoding='utf-8')
            print(f'JSON  : {args.json.resolve()}')
    except OSError as exc:
        print(f'Impossible d\'exporter : {exc}', file=sys.stderr)
        return 1
    print(f'Fichiers analysés : {len(tracks):,} | non décodables ignorés : '
          f'{len(errors)} | cache : {cache_hits:,}.')
    print('Aucun fichier musical modifié, déplacé ou supprimé.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
