"""Run the real battle script and cable callbacks without a ROM or save."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class BattlePacingTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("gcc"),
                         "host callback fixture needs Linux with GCC")
    def test_controller_queue_and_waits(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            # A clean checkout has no generated map IDs. The callbacks only
            # use the committed map type constants, never individual map IDs.
            temp = Path(directory)
            (temp / "constants").mkdir()
            (temp / "constants/map_groups.h").touch()
            executable = temp / "battle-pacing"
            subprocess.run([
                "gcc", "-std=gnu11", "-ffunction-sections", "-fdata-sections",
                "-Wno-pointer-to-int-cast", "-Wno-int-to-pointer-cast",
                "-D__INTELLISENSE__", "-DFIRERED", "-DREVISION=0", "-DENGLISH", "-DMODERN=1",
                "-iquote", "include", "-iquote", ".", "-iquote", directory,
                "netplay/tests/battle_pacing.c", "-Wl,--gc-sections", "-o", executable,
            ], cwd=root, check=True)
            subprocess.run([executable], check=True, cwd=temp, timeout=10)
