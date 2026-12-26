"""Telegram's side of a call: one user account that can ring exactly one person, the owner."""

import asyncio
from pathlib import Path

from pytgcalls import PyTgCalls
from pytgcalls.exceptions import CallBusy, CallDeclined, TimedOutAnswer
from pytgcalls.pytgcalls_session import PyTgCallsSession
from pytgcalls.types import (
    CallConfig,
    ChatUpdate,
    Device,
    Direction,
    ExternalMedia,
    MediaStream,
    RecordStream,
    StreamFrames,
)
from pytgcalls.types.raw import AudioParameters
from telethon import TelegramClient
from telethon.errors import UserPrivacyRestrictedError
from telethon.tl.types import User

from .errors import CallError

PyTgCallsSession.notice_displayed = True  # no banner on stdout and no version check over the network
AUDIO = AudioParameters(48000, 1)


class NotAnswered(Exception):
    """The owner was reached but did not take the call. The text is one of: no_answer, declined, busy."""


def session_file(folder: Path) -> Path:
    return folder / "telegram.session"


def make_client(folder: Path, keys: tuple[int, str]) -> TelegramClient:
    return TelegramClient(str(session_file(folder)), *keys, device_model="call-meat", app_version="0.1",
                          catch_up=False, flood_sleep_threshold=20)


class Phone:
    def __init__(self, client: TelegramClient, owner: str):
        self.client, self.owner = client, owner
        self.send_failed = False
        self.calls = PyTgCalls(client)
        self.ended, self.on_audio, self.uid, self.active = asyncio.Event(), lambda data: None, None, False

    async def start(self) -> None:
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise CallError("not signed in to Telegram, run: call-meat login telegram")
        owner = self.owner.lstrip("@")
        peer = await self.client.get_entity(int(owner) if owner.isdigit() else owner)
        if not isinstance(peer, User) or peer.is_self or peer.bot or peer.deleted:
            raise CallError("the owner in config.toml is not another person's Telegram account")
        self.uid = peer.id
        await self.listen()

    async def listen(self) -> None:
        @self.calls.on_update()
        async def update(_, event):
            if event.chat_id != self.uid:
                return
            if isinstance(event, StreamFrames):
                if event.direction & Direction.INCOMING:
                    for frame in event.frames:
                        self.on_audio(frame.frame)
            elif isinstance(event, ChatUpdate) and event.status & (
                    ChatUpdate.Status.DISCARDED_CALL | ChatUpdate.Status.LEFT_CALL):
                self.ended.set()

        await self.calls.start()

    async def ring(self, seconds: int) -> None:
        try:
            await self.calls.play(self.uid, MediaStream(ExternalMedia.AUDIO, AUDIO), CallConfig(timeout=seconds))
        except asyncio.CancelledError:
            # A local interruption may arrive while the outgoing call is already ringing.
            self.active = True
            raise
        except TimedOutAnswer:
            raise NotAnswered("no_answer") from None
        except CallBusy:
            raise NotAnswered("busy") from None
        except CallDeclined:
            raise NotAnswered("declined") from None
        except UserPrivacyRestrictedError:
            raise CallError("the owner's privacy settings do not allow calls from this account") from None
        self.active = True
        await self.calls.record(self.uid, RecordStream(audio=True, audio_parameters=AUDIO))

    async def send(self, data: bytes) -> None:
        if not self.ended.is_set():
            try:
                await self.calls.send_frame(self.uid, Device.MICROPHONE, data)
            except Exception:
                # The native stream can close just before Telegram delivers DISCARDED_CALL.
                try:
                    await asyncio.wait_for(self.ended.wait(), .25)
                except TimeoutError:
                    self.send_failed = True
                    self.ended.set()

    async def hang_up(self) -> None:
        if self.active:
            self.active = False
            try:
                await self.calls.leave_call(self.uid)
            except Exception:
                pass  # the owner has already hung up

    async def message(self, text: str) -> None:
        await self.client.send_message(self.uid, text[:4000], link_preview=False)

    async def stop(self) -> None:
        await self.hang_up()
        await self.client.disconnect()
