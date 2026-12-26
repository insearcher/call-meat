"""The owner's phone on this machine. The call library is real, only Telegram's servers are replaced."""

import asyncio
import os
import time

import ntgcalls as nt
import numpy as np
from pytgcalls.types import CallProtocol, ChatUpdate, RawCallUpdate

from call_meat.phone import Phone

PRIME = int(
    "C71CAEB9C6B1C9048E6C522F70F13F73980D40238E3E21C14934D037563D930F48198A0AA7C14058229493D22530F4DBFA336F6E0AC9"
    "25139543AED44CCE7C3720FD51F69458705AC68CD4FE6B6B13ABDC9746512969328454F18FAF8C595F642477FE96BB2A941D5BCD1D4A"
    "C8CC49880708FA9B378E3C4F3A9060BEE67CF9A4A4A695811051907E162753B56B0F6B410DBA74D8A84B2A14B3144E0EF1284754FD17"
    "ED950D5965B4B9DD46582DB1178D169C6BC465B0D6FF9CA3928FEF5B9AE4E418FC15E83EBEA0F87FA9FF5EED70050DED2849F47BF959"
    "D956850CE929851F0D8115F635B105EE2E4E15D04B2454BF6F4FADF034B10403119CD8E3B92FCC5B", 16).to_bytes(256, "big")
UID = 777


def dh():
    return nt.DhConfig(3, PRIME, os.urandom(256))


class FarPhone:
    """The owner's phone: answers after a second and plays 440 Hz. Replaces only Telegram's servers."""

    def __init__(self, phone: Phone, answer: bool = True):
        self.phone, self.answer, self.end = phone, answer, nt.NTgCalls()
        self.heard, self.messages, self.ready = [], [], asyncio.Event()
        self.loop, self.versions = asyncio.get_running_loop(), nt.NTgCalls.get_protocol().library_versions
        app = self.app = phone.calls._app

        async def constant(value=None):
            return value

        app.get_id, app.resolve_peer = lambda: constant(1), constant
        app.get_dhc, app.discard_call = lambda: constant(dh()), lambda *a: constant()
        app.request_call, app.confirm_call, app.send_signaling = self.request, self.confirm, self.signal
        app.__class__ = type("Stub", (app.__class__,), {"is_connected": True, "no_updates": False})
        phone.start, phone.client.disconnect = self.start, constant
        phone.message = lambda text: constant(self.messages.append(text))
        self.end.on_signaling_data(self.schedule_back)
        self.end.on_frames(lambda _, mode, d, frames: self.heard.extend(f.data for f in frames)
                           if mode == nt.StreamMode.PLAYBACK else None)

    async def start(self):
        self.phone.uid = UID
        await self.phone.listen()

    def schedule_back(self, _, data):
        # A final native callback may arrive after teardown. Create the coroutine only on the live test loop.
        try:
            self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self.back(data)))
        except RuntimeError:
            if not self.loop.is_closed():
                raise

    async def back(self, data):
        await self.phone.calls._binding.send_signaling_data(UID, data)

    async def signal(self, _, data):
        await self.ready.wait()
        await self.end.send_signaling_data(1, data)

    async def request(self, uid, ga_hash, protocol, video):
        if not self.answer:
            return
        await self.end.create_p2p_call(1)
        for mode in (nt.StreamMode.CAPTURE, nt.StreamMode.PLAYBACK):
            audio = nt.AudioDescription(nt.MediaSource.EXTERNAL, 48000, 1, "", False)
            await self.end.set_stream_sources(1, mode, nt.MediaDescription(audio, None, None, None))
        gb = await self.end.init_exchange(1, dh(), ga_hash)
        update = RawCallUpdate(uid, RawCallUpdate.Type.ACCEPTED, gb, CallProtocol(self.versions))
        self.loop.call_later(1, lambda: asyncio.ensure_future(self.app._bind_client._propagate(update)))

    async def confirm(self, uid, ga, fingerprint, protocol):
        await self.end.exchange_keys(1, ga, fingerprint)

        async def connect():
            await asyncio.sleep(0.3)
            await self.end.connect_p2p(1, [], self.versions, True, None)
            self.ready.set()
            self.tone = asyncio.ensure_future(self.play())
        asyncio.ensure_future(connect())
        return CallProtocol(self.versions, True, [])

    async def play(self):
        i, due = 0, time.monotonic()
        while True:
            wave = np.sin(2 * np.pi * 440 * (np.arange(480) + i * 480) / 48000) * 9000
            try:
                await self.end.send_external_frame(1, nt.StreamDevice.MICROPHONE, wave.astype("<i2").tobytes(),
                                                   nt.FrameData())
            except Exception:
                pass
            i, due = i + 1, due + 0.01
            await asyncio.sleep(max(0, due - time.monotonic()))

    async def hang_up(self):
        self.tone.cancel()
        await self.app._bind_client._propagate(ChatUpdate(UID, ChatUpdate.Status.DISCARDED_CALL))

    def pitch(self):
        x = np.frombuffer(b"".join(self.heard[-150:]), "<i2").astype(float)
        return round(np.fft.rfftfreq(len(x), 1 / 48000)[np.argmax(abs(np.fft.rfft(x)))]) if x.any() else None
