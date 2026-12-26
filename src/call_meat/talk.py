"""One Dot call on an open app, joined to a phone call that the owner has answered. Never presses Call twice."""

import asyncio
import threading
import time

from .errors import CallError

LOOK_EVERY = .5  # seconds between looks at the buttons


async def begin(session) -> None:
    """The owner is already on the line, so give a busy app a few seconds."""
    for _ in range(10):
        ready = await asyncio.to_thread(session.inspect)
        if ready.button and (await asyncio.to_thread(session.inspect, "end")).state == "not found":
            if not await asyncio.to_thread(session.controls.press, ready.button):
                raise CallError("The app did not accept the Call button")
            return
        if not session.alive():
            break
        await asyncio.sleep(LOOK_EVERY)
    raise CallError("Dot is not ready for a call")


async def finish(session) -> None:
    """Hang up with Dot if it has not done so. The app is closed right after, so a failure here is harmless."""
    try:
        end = await asyncio.to_thread(session.inspect, "end")
        if end.button:
            await asyncio.to_thread(session.controls.press, end.button)
            await asyncio.sleep(LOOK_EVERY)
    except Exception:
        pass


async def talk(session, phone, seconds: float) -> dict:
    """Relay audio until somebody hangs up or the limit is reached."""
    began, sound, pump, lost = time.monotonic(), session.sound, None, 0

    def over():
        if not session.alive():
            return "app closed"
        if phone.ended.is_set():
            return "send failed" if phone.send_failed else "owner"
        return "limit" if time.monotonic() - began > seconds else None

    # Independent of this loop, so that Dot's voice time cannot run on if something here hangs.
    watchdog = threading.Timer(seconds + 30, session.close)
    watchdog.daemon = True
    watchdog.start()
    try:
        await begin(session)
        while not (by := over()):
            end = await asyncio.to_thread(session.inspect, "end")
            if end.button:
                lost = 0
                pump = pump or asyncio.create_task(sound.pump(phone, over))
            elif pump:
                lost += 1
                # "not found" means that Dot hung up. Any other answer is a busy app: give it time.
                if lost >= (3 if end.state == "not found" else 20):
                    by = "dot" if end.state == "not found" else "connection"
                    break
            elif time.monotonic() - began > 20:
                raise CallError("Dot did not pick up")
            if pump and pump.done() and not over():
                await pump
                raise CallError("The audio bridge stopped")
            await asyncio.sleep(LOOK_EVERY)
        if not pump:
            raise CallError(f"The call ended before Dot connected ({by})")
        return {"by": by, "seconds": round(time.monotonic() - began), "heard": sound.heard, "dropped": sound.dropped}
    finally:
        if pump:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
        await phone.hang_up()
        await finish(session)
        watchdog.cancel()
