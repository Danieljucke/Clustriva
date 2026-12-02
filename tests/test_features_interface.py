"""The extra interface file: every sentence it shows is translated, and it never uses browser pop-ups."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUOTED = r"'((?:[^'\\]|\\.)*)'"


def script() -> str:
    return (ROOT / 'src' / 'public' / 'js' / 'features.js').read_text(encoding='utf-8')


class FeatureInterfaceTests(unittest.TestCase):
    def sentences(self):
        used = set(re.findall(r"\bT\(\s*" + QUOTED, script()))
        # The reasons the disk scan gives are shown on screen too.
        scan = (ROOT / 'src' / 'core' / 'cleanup.py').read_text(encoding='utf-8')
        reasons = re.findall(r"'([A-Z.][^'\n]{10,}\.)'", scan)
        return used | {text for text in reasons if ' ' in text and 'match' not in text}

    def test_every_sentence_has_french_spanish_and_chinese(self):
        table = script().split('/* translations */', 1)[1].split('/* end translations */', 1)[0]
        rows = [re.findall(QUOTED, line) for line in table.splitlines() if line.strip().startswith('[')]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(len(row), 4, row)
        self.assertEqual(sorted(self.sentences() - {row[0] for row in rows}), [])

    def test_it_has_something_to_check(self):
        self.assertGreater(len(self.sentences()), 40)

    def test_no_native_dialogs_and_motion_can_be_reduced(self):
        self.assertNotRegex(script(), r'(?<![\w.])(?:alert|confirm|prompt)\(')
        css = (ROOT / 'src' / 'public' / 'css' / 'features.css').read_text(encoding='utf-8')
        self.assertIn('prefers-reduced-motion', css)
        self.assertNotIn('gradient', css)


if __name__ == '__main__':
    unittest.main()
