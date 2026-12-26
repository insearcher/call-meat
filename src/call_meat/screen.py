"""A private virtual screen."""

import os
import secrets
import subprocess
from pathlib import Path

from .errors import CallError


class Screen:
    """Xvfb with a random access cookie."""

    def __init__(self, folder: Path):
        self.auth = folder / "xauth"
        self.proc: subprocess.Popen | None = None

    def start(self) -> dict:
        self.auth.unlink(missing_ok=True)
        self.auth.touch(mode=0o600)
        read, write = os.pipe()
        cookie = secrets.token_hex(16)
        # The display number is chosen by Xvfb, so the cookie is stored for a wildcard first.
        subprocess.run(["xauth", "-q", "-f", str(self.auth)], input=f"add :0 . {cookie}\n", text=True, check=True)
        self.proc = subprocess.Popen(
            ["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x900x24", "-nolisten", "tcp",
             "-auth", str(self.auth)],
            pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        os.close(write)
        with os.fdopen(read) as f:
            number = f.readline().strip()
        if not number:
            raise CallError("Xvfb did not start")
        subprocess.run(["xauth", "-q", "-f", str(self.auth)], input=f"add :{number} . {cookie}\n", text=True,
                       check=True)
        return {"DISPLAY": f":{number}", "XAUTHORITY": str(self.auth)}

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)
