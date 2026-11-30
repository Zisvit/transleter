import os
import subprocess
import sys
import unittest

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


class TestHeadlessImport(unittest.TestCase):
    def test_import_without_display(self):
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        env["PYTHONPATH"] = os.pathsep.join(
            [PROJECT_DIR, env["PYTHONPATH"]] if env.get("PYTHONPATH") else [PROJECT_DIR]
        )

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import transleter; assert hasattr(transleter, 'TextBlock')",
            ],
            env=env,
            cwd=PROJECT_DIR,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"headless import failed:\n{result.stdout}\n{result.stderr}",
        )
