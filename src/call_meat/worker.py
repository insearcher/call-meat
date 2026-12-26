"""One call in its own process, so a crash of the native call library ends only this call.

The news for the owner comes as {"news": text} on stdin. Events go to stdout, one JSON per line.
"""

import asyncio
import json
import logging
import os
import signal
import sys
from pathlib import Path

from . import config
from .app import desktop
from .errors import CallError
from .phone import NotAnswered, Phone, make_client
from .talk import talk


def emit(event: str, **data) -> None:
    print(json.dumps({"event": event, **data}, ensure_ascii=False), flush=True)


async def call(cfg, phone, news: str) -> str:
    """Returns the outcome: answered, no_answer, declined, busy or failed."""
    outcome, written = "failed", False

    async def write(text):
        nonlocal written
        if cfg.message_if_missed and not written:
            await phone.message(text)
            written = True
            emit("messaged")

    await phone.start()
    try:
        with desktop(config.data_dir(), cfg.app, Path(cfg.pulse_root) if cfg.pulse_root else None) as session:
            await session.ready()
            try:
                await asyncio.to_thread(session.tell, " ".join(f"{cfg.dot_intro} {news}".split()))
                emit("briefed")
            except Exception as e:
                emit("problem", why=f"Dot was not briefed: {e if isinstance(e, CallError) else type(e).__name__}")
                await write(news)  # Dot may not know the reason for the call, so the owner should
            emit("ringing")
            await phone.ring(cfg.ring_seconds)
            emit("answered")
            result = await talk(session, phone, cfg.max_call_minutes * 60)
            outcome = "answered"
            emit("ended", **result)
    except NotAnswered as e:
        outcome = str(e)
    except CallError as e:
        emit("problem", why=str(e))
    except Exception as e:
        emit("problem", why=type(e).__name__)
    if outcome != "answered":
        await write(f"{cfg.missed_intro}\n{news}")
    return outcome


async def main() -> None:
    logging.disable(logging.CRITICAL)
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    news, cfg = json.loads(sys.stdin.readline())["news"], config.load()
    with config.lock():
        phone = Phone(make_client(config.data_dir(), config.telegram_keys()), cfg.owner)
        try:
            outcome = await call(cfg, phone, news)
        finally:
            await phone.stop()
    emit("outcome", outcome=outcome)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except asyncio.CancelledError:
        pass
    except (Exception, SystemExit) as e:
        emit("problem", why=str(e)[:300])
    sys.stdout.flush()
    os._exit(0)  # the native call library aborts in its threads during a normal exit
