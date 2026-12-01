"""Translation-key coverage for the connected UI.

Every UI string passed to t(), q() or lt() must exist in French, Spanish and Simplified Chinese, and no translation may
be empty. Quoted literals inside an lt(...) call count, so conditional texts are covered too; literals that are only
compared (mode === 'dupes') are identifiers, not text, and are skipped. The dictionaries are read from the real page
source and evaluated with Node, so the test checks exactly what the browser will load. Allowed identical values are
brand names, technical terms and French words spelled the same as English. Exact backend confirmation phrases are
never translated and are checked as unchanged.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / 'src' / 'public' / 'index.html'
LANGS = ('fr', 'es', 'zh')

# Brand names and technical terms that are deliberately identical in every language.
UNTRANSLATED_OK = {
    'Clustriva', 'Chromaprint', 'FFmpeg', 'FFprobe', 'fpcalc', 'Pillow', 'ImageHash', 'OpenCV', 'SHA-256', 'EXIF', 'JSON',
    'ffmpeg', 'ffprobe', 'SQLite', 'WAL', 'Windows', 'OK', 'ID', 'PDF', 'DOCX', 'XLSX', 'PNG', 'JPG', 'MP4', 'MP3',
    '…', '—', '×', '·', 'C.', 'MB', 'KB', 'GB', 'B', 's', 'px',
    # Real French words spelled the same as the English: they are correct French, not untranslated text.
    'Version', 'versions', 'Copies', 'copies', 'Extensions', 'Long', 'Page', 'page', 'Pause', 'Destination',
    'Dimensions', 'Format', 'Source', 'distance', 'Application',
}

KEY_RE = {
    'lt': re.compile(r"\blt\(\s*'((?:[^'\\]|\\.)*)'\s*\)"),
    'q': re.compile(r"\bq\(\s*'((?:[^'\\]|\\.)*)'\s*\)"),
    't': re.compile(r"\bt\(\s*'((?:[^'\\]|\\.)*)'\s*\)"),
}
LT_CALL = re.compile(r"\blt\(([^()]*)\)")
LITERAL = re.compile(r"'((?:[^'\\]|\\.)*)'")
COMPARED = re.compile(r"(===?|!==?)\s*$")

# Exact backend confirmation phrases: they are protocol, not prose, and must stay as written.
PROTOCOL_PHRASES = ('AUTHORIZE', 'QUARANTINE', 'RESTORE', 'RECOVER', 'APPLY', 'RUN', 'MERGE')


def _text_literals(call):
    """Quoted literals inside one lt(...) call that are text, not comparison operands."""
    found = []
    for match in LITERAL.finditer(call):
        if COMPARED.search(call[:match.start()]):
            continue
        found.append(match.group(1))
    return found


def _balanced_object(text, marker):
    start = text.index(marker)
    open_at = text.index('{', start)
    depth = 0
    in_string = None
    i = open_at
    while i < len(text):
        ch = text[i]
        if in_string:
            if ch == '\\':
                i += 2
                continue
            if ch == in_string:
                in_string = None
        elif ch in ('"', "'", '`'):
            in_string = ch
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
        i += 1
    raise AssertionError(f'unbalanced object after {marker}')


def _evaluate(object_text):
    # Security note: eval runs only on this repository's own tracked page source (a JavaScript object literal, which
    # JSON.parse cannot read because it uses single quotes and unquoted keys). Nothing from outside the project is
    # evaluated. Bytes are used so Chinese text survives the Windows console code page.
    script = ("let s='';process.stdin.setEncoding('utf8');process.stdin.on('data',d=>s+=d).on('end',()=>"
              "console.log(JSON.stringify(eval('('+s+')'))))")
    result = subprocess.run(['node', '-e', script], input=object_text.encode('utf-8'), capture_output=True, timeout=60)
    if result.returncode != 0:
        raise AssertionError(result.stderr.decode('utf-8', 'replace'))
    return json.loads(result.stdout.decode('utf-8'))


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
class LocalizationCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = PAGE.read_text(encoding='utf-8')
        cls.translations = _evaluate(_balanced_object(cls.html, 'const translations='))
        cls.cl_lang = _evaluate(_balanced_object(cls.html, 'const CL_LANG='))
        cls.keys = {name: set(rx.findall(cls.html)) for name, rx in KEY_RE.items()}
        for call in LT_CALL.findall(cls.html):
            cls.keys['lt'].update(_text_literals(call))
        cls.keys['lt'].discard('')

    def _missing(self, keys, lang_value):
        missing = []
        for key in sorted(keys):
            for lang in LANGS:
                value = lang_value(key, lang)
                if value is None or not str(value).strip():
                    missing.append(f'{lang}:{key}')
        return missing

    def test_every_t_and_q_key_has_french_spanish_and_chinese_text(self):
        keys = self.keys['t'] | self.keys['q']
        missing = self._missing(keys, lambda k, lang: (self.translations.get(lang) or {}).get(k))
        self.assertEqual(missing, [], f'{len(missing)} missing translations, first: {missing[:25]}')

    def test_every_lt_key_has_french_spanish_and_chinese_text(self):
        missing = self._missing(self.keys['lt'], lambda k, lang: (self.cl_lang.get(k) or {}).get(lang))
        self.assertEqual(missing, [], f'{len(missing)} missing translations, first: {missing[:25]}')

    def test_translations_are_not_english_copies_unless_allowed(self):
        suspicious = []
        for key in sorted(self.keys['t'] | self.keys['q']):
            for lang in LANGS:
                value = (self.translations.get(lang) or {}).get(key)
                if value and value == key and key not in UNTRANSLATED_OK and not re.fullmatch(r'[\W\d_]+', key):
                    suspicious.append(f'{lang}:{key}')
        for key in sorted(self.keys['lt']):
            for lang in LANGS:
                value = (self.cl_lang.get(key) or {}).get(lang)
                if value and value == key and key not in UNTRANSLATED_OK and not re.fullmatch(r'[\W\d_]+', key):
                    suspicious.append(f'{lang}:{key}')
        self.assertEqual(suspicious, [], f'English copies left in other languages: {suspicious[:25]}')

    def test_protocol_phrases_are_not_translated(self):
        for phrase in PROTOCOL_PHRASES:
            for lang in LANGS:
                for key, value in (self.translations.get(lang) or {}).items():
                    if phrase in key:
                        self.assertIn(phrase, value, f'{lang}: protocol phrase {phrase} was translated in {key!r}')


if __name__ == '__main__':
    unittest.main()
