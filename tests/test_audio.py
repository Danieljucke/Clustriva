from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from src.core.engine import Engine
from src.core.audio_matching import AudioFile

class AudioFingerprintsTest(TestCase):
    def test_audio_matches_are_read_only_and_require_review(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);source=root/'audio';source.mkdir()
            p=source/'track_01.mp3';q=source/'My Great Song.mp3'
            p.write_bytes(b'ID3'+b'alpha'*30)
            q.write_bytes(b'ID3'+b'beta'*30)
            engine=Engine(root/'state')
            fingerprint=tuple([0x0A0A0A0A]*130)
            def mocked_fpcalc(exe,path,seconds,timeout=180):
                return AudioFile(path=path,duration=100.0,fingerprint=fingerprint,size=path.stat().st_size)
            with mock.patch('src.core.audio_matching.find_fpcalc',return_value='fake_fpcalc'), \
                 mock.patch('src.core.audio_matching.calculate_fingerprint',side_effect=mocked_fpcalc):
                job=engine.audio_sync(source)
            self.assertEqual(job['status'],'completed')
            result=engine.audio_matches(job['id'])
            self.assertEqual(result['total'],1)
            self.assertEqual(result['items'][0]['kind'],'acoustic')
            self.assertTrue(p.exists() and q.exists())
