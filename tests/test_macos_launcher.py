"""Regression tests for the Linux/macOS launcher."""

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "run_linux_macos.sh"


@unittest.skipIf(os.name == "nt", "POSIX launcher")
class MacOSLauncherTests(unittest.TestCase):
    def test_launcher_is_executable_and_forwards_arguments_unchanged(self):
        self.assertTrue(LAUNCHER.stat().st_mode & stat.S_IXUSR)

        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            fake_python = temporary_path / "python3"
            fake_python.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$PWD\" \"$@\"\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            environment = os.environ.copy()
            environment["PATH"] = f"{temporary_path}{os.pathsep}{environment.get('PATH', '')}"

            result = subprocess.run(
                [str(LAUNCHER), "--state", "folder with spaces", "--port", "4321"],
                cwd=temporary_path,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )

        self.assertEqual(
            result.stdout.splitlines(),
            [str(ROOT), "-m", "src", "--state", "folder with spaces", "--port", "4321"],
        )


if __name__ == "__main__":
    unittest.main()
