"""A whole call on this machine: a local page instead of ChatGPT, FarPhone instead of Telegram's servers."""

import asyncio
import json
import os
import shlex
import shutil
import sys
import traceback
from pathlib import Path

import numpy as np
from far_phone import FarPhone
from telethon import TelegramClient
from telethon.sessions import StringSession

from call_meat import app, worker
from call_meat.config import Config
from call_meat.phone import Phone


def fake_app(data: Path) -> Path:
    page = Path(__file__).with_name("fake_dot.html").resolve().as_uri()
    file = data / "test-app"
    file.write_text(
        f"#!/bin/sh\nexec {shutil.which('google-chrome') or 'chromium'} --no-first-run --no-default-browser-check "
        f"--use-fake-ui-for-media-stream --window-size=1130,815 --disable-background-networking "
        f'--disable-component-update --disable-sync --user-data-dir="$HOME/fixture" --app={shlex.quote(page)} "$@"\n')
    file.chmod(0o700)
    (data / "desktop-linux").mkdir(mode=0o700)
    return file


async def main(data: Path, pulse: str, stop: bool) -> None:
    cfg = Config(owner="@me", app=str(fake_app(data)), pulse_root=pulse, max_call_minutes=1, ring_seconds=5,
                 dot_intro="Grüße, Dot! 你好 & <b> 100% “ja” 🙂 " + "A long brief. " * 100)
    phone = Phone(TelegramClient(StringSession(), 1, "0" * 32), cfg.owner)
    far, labels, titles = FarPhone(phone), set(), []
    inspect, tell = app.Desktop.inspect, app.Desktop.tell

    def look(session, kind="start"):
        seen = inspect(session, kind)
        if kind == "end" and seen.button:  # renamed once the page hears the owner's 440 Hz without its own 660
            labels.add(session.controls.get(seen.button.ref, "Accessible", "Name"))
        return seen

    def told(session, text):
        tell(session, text)
        titles.append(session.controls.get(next(session.controls.frames(session.client.pid))[0], "Accessible", "Name"))

    async def hang_up():
        while len(far.heard) < 300 or "End call" not in labels:
            await asyncio.sleep(.1)
        await asyncio.sleep(.5)
        sound = np.frombuffer(b"".join(far.heard[-150:]), "<i2").astype(float)
        await far.hang_up()
        return far.pitch(), sound

    app.Desktop.inspect, app.Desktop.tell = look, told
    watcher = asyncio.create_task(hang_up())
    try:
        async with asyncio.timeout(80):
            calling = asyncio.create_task(worker.call(cfg, phone, "- Site: ready\n- Shop: broken"))
            if stop:  # the service was asked to stop in the middle of a talk
                while not labels:
                    await asyncio.sleep(.1)
                calling.cancel()
                await asyncio.wait([calling])
                assert calling.cancelled() and not phone.active and not far.messages
                assert not Path(os.environ["XAUTHORITY"]).parent.exists(), "the private desktop was left behind"
                return
            outcome = await calling
            pitch, sound = await watcher
    finally:
        print(json.dumps({"labels": sorted(labels), "heard": len(far.heard)}), flush=True)
        watcher.cancel()
        await phone.stop()
    assert outcome == "answered" and not far.messages
    assert titles[0].startswith(f"Sent {cfg.dot_intro}- Site: ready - Shop: broken"), titles
    assert abs(pitch - 660) < 12, pitch
    f, power = np.fft.rfftfreq(len(sound), 1 / 48000), abs(np.fft.rfft(sound))
    assert power[abs(f - 660) < 12].max() > 10 * power[abs(f - 440) < 12].max(), "echo"
    assert not Path(os.environ["XAUTHORITY"]).parent.exists(), "the private desktop was left behind"


if __name__ == "__main__":
    try:
        asyncio.run(main(Path(os.environ["CALL_MEAT_DATA"]).resolve(), sys.argv[1], "stop" in sys.argv))
        code = 0
    except BaseException:
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    os._exit(code)
