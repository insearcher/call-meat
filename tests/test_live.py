import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = ("Xvfb", "xauth", "dbus-daemon", "openbox", "xclip")
PULSE = os.environ.get("CALL_MEAT_TEST_PULSE_ROOT", "")


@pytest.mark.skipif(not all(map(shutil.which, TOOLS)) or not (shutil.which("google-chrome") or shutil.which("chromium"))
                    or not (PULSE or shutil.which("pulseaudio")),
                    reason="needs a Linux host with the programs from README")
@pytest.mark.parametrize("mode", ["talk", "stop"])
def test_whole_call_on_this_machine(tmp_path, mode):
    bench = Path(__file__).with_name("bench.py")
    env = os.environ | {"CALL_MEAT_DATA": str(tmp_path), "CALL_MEAT_CONFIG": str(tmp_path)}  # never the real profile
    done = subprocess.run([sys.executable, bench, PULSE, mode], env=env, timeout=110, text=True, capture_output=True)
    print(done.stdout)
    assert done.returncode == 0, done.stdout + done.stderr
