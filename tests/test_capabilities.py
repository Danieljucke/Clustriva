"""Capability flags must follow the detected tools. A media capability is reported only when its tools exist."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.core import server  # noqa: E402


def _deps(**overrides):
    base = {'ffmpeg': True, 'ffprobe': True, 'chromaprint_fpcalc': True, 'pillow': True, 'imagehash': True, 'opencv': True}
    base.update(overrides)
    return base


class CapabilityTests(unittest.TestCase):
    def test_video_merging_requires_both_ffmpeg_and_ffprobe(self):
        self.assertTrue(server.capabilities_for(_deps())['video_merging'])
        self.assertFalse(server.capabilities_for(_deps(ffmpeg=False))['video_merging'])
        self.assertFalse(server.capabilities_for(_deps(ffprobe=False))['video_merging'])
        self.assertFalse(server.capabilities_for(_deps(ffmpeg=False, ffprobe=False))['video_merging'])

    def test_acoustic_similarity_requires_fpcalc(self):
        self.assertTrue(server.capabilities_for(_deps())['acoustic_similarity'])
        self.assertFalse(server.capabilities_for(_deps(chromaprint_fpcalc=False))['acoustic_similarity'])

    def test_capabilities_without_media_tools_do_not_claim_media_features(self):
        caps = server.capabilities_for(_deps(ffmpeg=False, ffprobe=False, chromaprint_fpcalc=False))
        self.assertFalse(caps['video_merging'])
        self.assertFalse(caps['acoustic_similarity'])
        # Features that need only Python code remain available.
        self.assertTrue(caps['organizer'])
        self.assertTrue(caps['exact_duplicates'])


if __name__ == '__main__':
    unittest.main()
