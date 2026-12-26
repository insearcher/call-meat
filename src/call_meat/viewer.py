"""Shows the service's virtual screen in a browser tab, so the owner can act on it by hand."""

import asyncio
import os
import secrets
import shutil
import subprocess
from pathlib import Path

from .errors import CallError

PORT, VNC_PORT = 6097, 5997
HOST = os.environ.get("CALL_MEAT_SCREEN_HOST", "127.0.0.1")  # a container has to listen on its own network
PAGE = "/vnc.html?autoconnect=1&resize=scale"


class Viewer:
    """Listens on this machine only, unless told otherwise. A new password every time."""

    def __init__(self, folder: Path):
        self.folder, self.password, self.procs = folder, "", []
        self.secret = folder / "vnc-password"

    async def start(self, env: dict) -> str:
        web = next((p for p in ("/usr/share/novnc", "/usr/share/webapps/novnc") if Path(p).exists()), None)
        if not (shutil.which("x11vnc") and shutil.which("websockify") and web):
            raise CallError("Install x11vnc, novnc and websockify, or sign in on a computer with a screen.")
        self.password = secrets.token_hex(4)
        self.secret.unlink(missing_ok=True)
        self.secret.touch(mode=0o600)
        self.secret.write_text(self.password + "\n")
        commands = [
            ["x11vnc", "-localhost", "-no6", "-rfbport", str(VNC_PORT), "-passwdfile", str(self.secret), "-forever",
             "-noxdamage", "-quiet"],
            ["websockify", "--web", web, f"{HOST}:{PORT}", f"127.0.0.1:{VNC_PORT}"]]
        for command in commands:
            self.procs.append(subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        await asyncio.sleep(1)
        if any(p.poll() is not None for p in self.procs):
            await self.stop()
            raise CallError(f"The screen could not be shown. Is port {PORT} or {VNC_PORT} taken?")
        return self.password

    async def stop(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in self.procs:
            try:
                await asyncio.to_thread(proc.wait, 3)
            except subprocess.TimeoutExpired:
                proc.kill()
                await asyncio.to_thread(proc.wait, 3)
        self.procs.clear()
        self.secret.unlink(missing_ok=True)
