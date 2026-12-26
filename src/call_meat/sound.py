"""Private PulseAudio server. The app's microphone is a pipe with the owner's voice, its speaker is a null sink.

Both directions run on the clock of the audio that arrives. A timer of our own would drift and cut the sound.
"""

import asyncio
import fcntl
import os
import shutil
import subprocess
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from .errors import CallError

FRAME = 960  # 10 ms of 16-bit mono at 48 kHz
LATE, KEEP = 20 * FRAME, 5 * FRAME  # after a stall longer than 200 ms continue from the last 50 ms


class Sound:
    def __init__(self, work: Path, env: dict, root: Path | None):
        self.work = work
        self.mic_pipe = work / "mic.pipe"
        self.heard = {"owner": False, "dot": False}
        self.dropped = {"owner": Counter(), "dot": Counter()}  # milliseconds by second of the talk
        self.socket = work / "audio.sock"
        conf, alsa = work / "client.conf", work / "alsa.conf"
        conf.write_text("autospawn = no\n")
        alsa.write_text("pcm.!default { type null }\n")
        self.options = {"PULSE_SERVER": f"unix:{self.socket}", "PULSE_SOURCE": "dot_mic",
                        "PULSE_SINK": "dot_out", "PULSE_CLIENTCONFIG": str(conf), "ALSA_CONFIG_PATH": str(alsa)}
        self.env = env | self.options
        self.extra = []
        if root:  # an unpacked Ubuntu amd64 package, without touching system libraries
            usr = root.resolve() / "usr"
            lib = usr / "lib/x86_64-linux-gnu"
            modules = list((usr / "lib").glob("pulse-*/modules"))
            if len(modules) != 1:
                raise CallError("Expected one PulseAudio module directory under pulse_root")
            self.extra = [f"--dl-search-path={modules[0]}"]
            self.env["LD_LIBRARY_PATH"] = os.pathsep.join(map(str, (lib, lib / "pulseaudio", modules[0])))
            self.server, self.ctl_path, self.cat = (usr / "bin" / name for name in ("pulseaudio", "pactl", "pacat"))
        else:
            self.server, self.ctl_path, self.cat = map(shutil.which, ("pulseaudio", "pactl", "pacat"))
        if not all(p and os.access(p, os.X_OK) for p in (self.server, self.ctl_path, self.cat)):
            raise CallError("Install PulseAudio with its utilities, or set `pulse_root` in config.toml")

    @contextmanager
    def running(self):
        script = self.work / "private.pa"
        script.write_text(
            ".fail\n"
            "load-module module-null-sink sink_name=dot_out rate=48000 channels=1\n"
            f"load-module module-pipe-source source_name=dot_mic file={self.mic_pipe} format=s16le rate=48000 "
            "channels=1\n"
            "set-default-sink dot_out\nset-default-source dot_mic\n"
            f"load-module module-native-protocol-unix socket={self.socket}\n")
        command = [self.server, "--daemonize=no", "--use-pid-file=no", "-n", "-F", script, *self.extra,
                   "--disallow-module-loading=yes", "--exit-idle-time=-1", "--realtime=no", "--high-priority=no"]
        self.proc = subprocess.Popen(command, env=self.env, cwd=self.work, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 8
            while not self.socket.is_socket() and self.proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.08)
            self.verify()
            yield self
        finally:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def ctl(self, *args):
        result = subprocess.run([self.ctl_path, "-s", self.options["PULSE_SERVER"], *args], env=self.env,
                                cwd=self.work, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, text=True, timeout=2)
        if result.returncode:
            raise CallError("Private audio server is unavailable")
        return result.stdout.strip()

    def verify(self):
        if self.proc.poll() is not None or not self.socket.is_socket():
            raise CallError("Could not start private PulseAudio")
        names = {row.split("\t")[1] for kind in ("sources", "sinks")
                 for row in self.ctl("list", "short", kind).splitlines()}
        if names != {"dot_mic", "dot_out", "dot_out.monitor"}:
            raise CallError("Unexpected audio routing")

    async def pump(self, phone, done):
        """Relay both directions until cancelled. Live audio that cannot be delivered now is dropped, not delayed."""
        mic = os.open(self.mic_pipe, os.O_WRONLY | os.O_NONBLOCK)
        fcntl.fcntl(mic, fcntl.F_SETPIPE_SZ, 4096)  # about 40 ms: whatever waits here is delay in the talk
        arrived, began = 0., time.monotonic()

        def drop(side, size):
            self.dropped[side][int(time.monotonic() - began)] += size // 96

        def play(data):
            try:
                os.write(mic, data)  # up to PIPE_BUF the write is atomic: a whole frame or nothing
            except BlockingIOError:
                drop("owner", len(data))

        def owner(data):
            nonlocal arrived
            arrived = time.monotonic()
            self._hear("owner", data)
            play(data)

        async def fill():
            """A microphone that gives no data looks broken to the app."""
            while not done():
                if time.monotonic() - arrived > .1:
                    play(bytes(1920))
                await asyncio.sleep(.02)

        async def listen():
            # Everything the app plays. It opens and closes streams during a call, and nothing else can play here.
            rest = b""
            while not done():
                chunk = await dot.stdout.read(65536)
                if not chunk:
                    raise CallError("The virtual speaker closed")
                rest += chunk
                if len(rest) > LATE:
                    drop("dot", len(rest) - KEEP)
                    rest = rest[-KEEP:]
                while len(rest) >= FRAME:
                    self._hear("dot", rest[:FRAME])
                    await phone.send(rest[:FRAME])
                    rest = rest[FRAME:]

        dot, filler = None, asyncio.create_task(fill())
        try:
            dot = await asyncio.create_subprocess_exec(
                self.cat, "--record", "--device", "dot_out.monitor", "--raw", "--rate=48000", "--channels=1",
                "--format=s16le", "--latency-msec=10", env=self.env, cwd=self.work, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            phone.on_audio = owner
            await listen()
        finally:
            filler.cancel()
            phone.on_audio = lambda _: None
            os.close(mic)
            if dot:
                if dot.returncode is None:
                    dot.kill()
                await dot.communicate()

    def _hear(self, side, data):
        if not self.heard[side] and max(memoryview(data).cast("h")) > 200:
            self.heard[side] = True
