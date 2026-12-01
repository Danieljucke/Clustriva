import sys
from unittest import TestCase, mock
from src.core.installers import installation_command
from src.core.engine import ValidationError

class InstallTests(TestCase):
    def test_curated_windows_packages_only(self):
        self.assertEqual(installation_command('ffmpeg',platform='win32')[0:5],['winget','install','-e','--id','Gyan.FFmpeg'])
        self.assertEqual(installation_command('chromaprint',platform='win32')[4],'AcoustID.Chromaprint')
        with self.assertRaises(ValidationError): installation_command('something; rm -rf /',platform='win32')

    def test_no_root_passwordless_linux_install(self):
        with self.assertRaises(ValidationError):installation_command('ffmpeg',platform='linux')
        self.assertEqual(installation_command('pillow',platform='linux')[1:4],['-m','pip','install'])

    def test_frozen_runtime_never_runs_the_executable_as_pip(self):
        # Regression: in the PyInstaller build sys.executable is Clustriva.exe, so
        # "Clustriva.exe -m pip install ImageHash" was passed to the app's own argument parser.
        exe = r'C:\Users\someone\AppData\Local\Programs\Clustriva\Clustriva.exe'
        with mock.patch.object(sys, 'frozen', True, create=True), mock.patch.object(sys, 'executable', exe):
            for tool in ['pillow', 'imagehash', 'opencv']:
                with self.subTest(tool=tool):
                    with self.assertRaises(ValidationError) as cm:
                        installation_command(tool, platform='win32')
                    self.assertNotIn(exe, str(cm.exception))
                    self.assertIn('packaged', str(cm.exception).lower())

if __name__=='__main__':import unittest;unittest.main()
