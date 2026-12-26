"""Open the real ChatGPT app with an empty profile. Shows that a new version still starts and can be seen."""

import asyncio
import tempfile
from pathlib import Path

from call_meat.app import desktop
from call_meat.controls import BUTTONS


async def main():
    with desktop(Path(tempfile.mkdtemp()), "chatgpt", create=True) as session:
        for _ in range(90):
            await asyncio.sleep(1)
            if session.inspect().state != "not found":  # not in front yet, or still without a window
                continue
            controls = session.controls
            frame, _ = next(controls.frames(session.client.pid))
            names = [controls.get(ref, "Accessible", "Name") for ref in controls.matches(frame, BUTTONS)]
            if any("sign in" in name.casefold() for name in names):
                print("The app opened:", names)
                return
        raise SystemExit(f"No sign-in screen: {session.inspect().state}")


asyncio.run(main())
