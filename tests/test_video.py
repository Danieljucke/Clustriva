import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.core.media import detect_video_parts, merge_videos
from src.core.engine import ValidationError


class VideoMergingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()

    def test_conservative_part_detection(self):
        for filename in ('Holiday_part01.mp4','Holiday_part02.mp4','episode_s01e02.mp4','Holiday_2024.mp4','Other.mkv'):
            (self.root/filename).write_bytes(b'video')
        groups=detect_video_parts(self.root)
        self.assertEqual(len(groups),1)
        self.assertEqual([p.name for p in groups[0]['parts']],['Holiday_part01.mp4','Holiday_part02.mp4'])

    def test_merge_does_not_overwrite_or_delete_sources(self):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):self.skipTest('FFmpeg not installed')
        paths=[]
        for i,color in [(1,'red'),(2,'blue')]:
            p=self.root/f'clip_part{i:02d}.mp4'
            subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-f','lavfi','-i',f'color=c={color}:s=160x90:r=1','-t','2','-an','-c:v','mpeg4',str(p)],check=True,timeout=30)
            paths.append(p)
        target=self.root/'joined.mp4'
        result=merge_videos(paths,target,'MERGE joined.mp4')
        self.assertTrue(target.exists())
        self.assertEqual(result['part_count'],2)
        self.assertTrue(all(p.exists() for p in paths))
        with self.assertRaises(ValidationError):merge_videos(paths,target,'MERGE joined.mp4')
        with self.assertRaises(ValidationError):merge_videos(paths,self.root/'new.mp4','WRONG')

if __name__=='__main__':unittest.main()
