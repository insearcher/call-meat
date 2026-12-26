"""Buttons, profile and hang-up logic without the app, sign-ins or sound."""

import asyncio
import os
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from jeepney import DBusErrorResponse, HeaderFields

from call_meat import app, talk, worker
from call_meat.config import Config
from call_meat.controls import AT, CHECKED, ENABLED, SHOWING, Button, Controls, Observation, in_place
from call_meat.errors import CallError
from call_meat.phone import NotAnswered, Phone

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux desktop")
READY = Observation("ready", Button(("fixture", "/start"), ("fixture", "/frame"), (700, 30, 44, 44), 0))
END = Observation("in call", Button(("fixture", "/end"), READY.button.frame, (400, 710, 50, 50), 0))
MISSING = Observation("not found")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(talk, "LOOK_EVERY", 0)


def test_profile_is_private_and_the_rest_is_disposable(tmp_path, monkeypatch):
    home = app.profile(tmp_path)
    assert home.stat().st_mode & 0o777 == 0o700
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-placeholder")
    monkeypatch.setenv("DISPLAY", "unused")
    for name in ("first", "next"):
        work = tmp_path / name
        work.mkdir()
        env = app.environment(app.profile(tmp_path), work, Path("/usr/bin/chatgpt"))
        assert env["HOME"] == str(home)
        assert not {"DISPLAY", "OPENAI_API_KEY", "DBUS_SESSION_BUS_ADDRESS"} & env.keys()
        for key in ("CODEX_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            assert Path(env[key]).is_relative_to(home)
        for key in ("CHROME_USER_DATA_DIR", "CHROME_CONFIG_HOME", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME"):
            assert Path(env[key]).is_relative_to(work)
    home.chmod(0o755)
    with pytest.raises(CallError, match="private"):
        app.profile(tmp_path)
    alias = tmp_path / "alias"
    alias.mkdir(mode=0o700)
    (alias / "desktop-linux").symlink_to(home)
    home.chmod(0o700)
    with pytest.raises(CallError, match="private"):
        app.profile(alias)


def test_a_call_never_creates_a_profile(tmp_path):
    with pytest.raises(CallError, match="login chatgpt"), app.desktop(tmp_path, "never-run"):
        pytest.fail("Opened without a sign-in")
    assert not list(tmp_path.iterdir())


def test_each_button_counts_only_in_its_place():
    frame = (100, 100, 1000, 780)
    top, side, body, foot = (780, 124, 48, 48), (140, 124, 48, 48), (560, 420, 48, 48), (560, 800, 48, 48)
    places = {kind: [in_place(frame, box, kind) for box in (top, side, body, foot)]
              for kind in ("start", "end", "send")}
    assert places == {"start": [True, False, False, False], "end": [True, False, False, True],
                      "send": [False, False, False, True]}
    assert not in_place(frame, (560, 800, 0, 0), "end")


def test_scan_rejects_ambiguous_disabled_and_missing_actions():
    controls = Controls.__new__(Controls)
    frame, ref, app_window = READY.button.frame, READY.button.ref, (0, 0, 980, 740)
    has, role, names, buttons = {ENABLED, SHOWING}, 43, [], [ref, ("fixture", "/another")]
    controls.frames = lambda pid: [(frame, app_window)]
    controls.box = lambda ref: READY.button.box
    controls.matches = lambda frame, rule: buttons
    controls.has_state = lambda ref, mask: mask in has
    controls.role = lambda ref: role
    controls.get = lambda ref, interface, name: "Call" if name == "Name" else len(names)
    controls.ask = lambda ref, interface, method, *args: (
        [AT + "Action"] if method == "GetInterfaces" else names[args[1]])
    assert controls.scan(1).state == "ambiguous"
    buttons.pop()
    assert controls.scan(1).state == "no named action"
    names = ["press"]
    assert controls.scan(1) == READY
    names = ["check", "showContextMenu"]
    assert controls.scan(1).state == "no named action"
    role = 62
    assert controls.scan(1).button.action == 0
    names = ["press"] * 2
    assert controls.scan(1).state == "ambiguous action"
    names = ["press"] * 7
    assert controls.scan(1).state == "ambiguous action"
    has = {ENABLED, SHOWING, CHECKED}
    assert controls.scan(1).state == "already active"
    has = {SHOWING}
    assert controls.scan(1).state == "disabled"
    controls.frames = lambda pid: [(frame, app_window), (("fixture", "/dialog"), (460, 110, 150, 100))]
    assert controls.scan(1).state == "multiple windows"


def test_a_missing_action_is_not_a_dbus_timeout():
    controls = Controls.__new__(Controls)
    controls._action = Mock(side_effect=[DBusErrorResponse(SimpleNamespace(
        header=SimpleNamespace(fields={HeaderFields.error_name: "org.freedesktop.DBus.Error." + name}), body=()))
        for name in ("UnknownProperty", "NoReply")])
    assert controls.action(READY.button.ref) is None
    with pytest.raises(DBusErrorResponse):
        controls.action(READY.button.ref)


@pytest.mark.parametrize("owns_group", [True, False])
def test_an_app_that_will_not_close_is_killed(monkeypatch, owns_group):
    proc = Mock()
    proc.pid = 700
    monkeypatch.setattr(os, "getsid", lambda pid: pid if owns_group else 124)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    kill_group = Mock()
    monkeypatch.setattr(os, "killpg", kill_group)
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired("test app", 2), 0]
    app.stop(proc, client=True)
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()
    assert kill_group.called == owns_group


class FakeSession:
    """An app with a Call and an End button. `script` changes what is seen after the call has started."""

    def __init__(self, idle=READY):
        self.idle, self.on, self.open, self.looks, self.pressed = idle, False, True, 0, []
        self.script = lambda looks: END
        self.controls = SimpleNamespace(press=self.press)
        self.sound = SimpleNamespace(heard={}, dropped={"owner": Counter(), "dot": Counter()}, pump=self.pump)
        self.pumping, self.broken = False, False

    def alive(self):
        return self.open

    def close(self):
        self.open = False

    def press(self, button):
        self.pressed.append(button)
        self.on = button == READY.button
        return True

    def inspect(self, kind="start"):
        if not self.open:
            return Observation("closed")
        if not self.on:
            return MISSING if kind == "end" else self.idle
        self.looks += kind == "end"
        return self.script(self.looks) if kind == "end" else MISSING

    async def pump(self, phone, over):
        self.pumping = True
        try:
            if self.broken:
                raise CallError("The virtual speaker closed")
            await asyncio.Future()
        finally:
            self.pumping = False


def fake_phone(**more):
    return SimpleNamespace(**{"ended": asyncio.Event(), "send_failed": False, "start": AsyncMock(),
                              "ring": AsyncMock(), "hang_up": AsyncMock(), "message": AsyncMock(), **more})


async def test_call_button_must_be_stable_and_no_call_going_on(monkeypatch):
    monkeypatch.setattr(app.asyncio, "sleep", AsyncMock())
    seen = [MISSING, READY, READY, END, READY, MISSING]
    session = SimpleNamespace(alive=lambda: bool(seen), inspect=lambda kind="start": seen.pop(0))
    await app.Desktop.ready(session)
    assert not seen
    with pytest.raises(CallError, match="No Call button"):
        await app.Desktop.ready(session)


@pytest.mark.parametrize("state", ["disabled", "already active", "not found"])
async def test_dot_is_not_called_without_a_free_button(state):
    session, phone = FakeSession(Observation(state)), fake_phone()
    with pytest.raises(CallError, match="not ready"):
        await talk.talk(session, phone, 60)
    assert not session.pressed
    phone.hang_up.assert_awaited_once()


@pytest.mark.parametrize("who", ["owner", "dot", "limit", "app closed", "send failed", "connection"])
async def test_the_call_ends_on_both_sides(monkeypatch, who):
    session, phone, clock = FakeSession(), fake_phone(), [0.]
    monkeypatch.setattr(talk, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def script(looks):
        if 5 < looks < 12:
            return Observation("unavailable")  # a busy app is not a hang-up
        if looks < 20:
            return END
        if who in ("owner", "send failed"):
            phone.send_failed = who == "send failed"
            phone.ended.set()
        elif who == "limit":
            clock[0] = 61.
        elif who == "app closed":
            session.close()
        else:
            return MISSING if who == "dot" else Observation("unavailable")
        return END

    session.script = script
    result = await talk.talk(session, phone, 60)
    assert result["by"] == who and not session.pumping
    ours = [END.button] if who in ("owner", "limit", "send failed") else []
    assert session.pressed == [READY.button, *ours]
    phone.hang_up.assert_awaited_once()


async def test_a_broken_bridge_or_silent_dot_ends_the_call(monkeypatch):
    session, phone = FakeSession(), fake_phone()
    session.broken = True
    with pytest.raises(CallError, match="speaker"):
        await talk.talk(session, phone, 60)
    assert session.pressed == [READY.button, END.button]
    session, clock = FakeSession(), iter(range(1000))
    monkeypatch.setattr(talk, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    session.script = lambda looks: MISSING
    with pytest.raises(CallError, match="did not pick up"):
        await talk.talk(session, phone, 600)
    assert session.pressed == [READY.button]  # never a second try
    assert phone.hang_up.await_count == 2


@pytest.fixture
def order(monkeypatch, tmp_path):
    """Everything the worker does, in order."""
    did = []

    @contextmanager
    def desktop(*args):
        did.append("app")
        yield SimpleNamespace(ready=AsyncMock(), tell=tell)
        did.append("app closed")

    def tell(text):
        did.append(text)
        if "broken" in text:
            raise CallError("No message box")

    async def talked(*args):
        did.append("talk")
        return {"by": "owner", "seconds": 5}

    monkeypatch.setenv("CALL_MEAT_DATA", str(tmp_path))
    monkeypatch.setattr(worker, "desktop", desktop)
    monkeypatch.setattr(worker, "talk", talked)
    return did


def recording(did, ring=None):
    async def rang(seconds):
        did.append("ring")
        if ring:
            raise ring

    async def message(text):
        did.append(text)

    return fake_phone(ring=rang, message=message)


async def test_dot_is_briefed_before_the_ring(order):
    cfg = Config(owner="@me", dot_intro="Hello,\nDot.")
    assert await worker.call(cfg, recording(order), "- one\n- two") == "answered"
    assert order == ["app", "Hello, Dot. - one - two", "ring", "talk", "app closed"]


async def test_the_owner_gets_the_news_if_dot_did_not(order):
    cfg = Config(owner="@me", dot_intro="Hi")
    assert await worker.call(cfg, recording(order, NotAnswered("no_answer")), "- broken") == "no_answer"
    assert order == ["app", "Hi - broken", "- broken", "ring"]  # one message, not two


@pytest.mark.parametrize(("problem", "outcome"), [(NotAnswered("declined"), "declined"), (OSError(), "failed")])
async def test_a_missed_call_leaves_a_message(order, problem, outcome):
    cfg = Config(owner="@me", dot_intro="Hi", missed_intro="Missed:")
    assert await worker.call(cfg, recording(order, problem), "- news") == outcome
    assert order == ["app", "Hi - news", "ring", "Missed:\n- news"]


async def test_a_broken_app_leaves_a_message_without_ringing(order, monkeypatch):
    monkeypatch.setattr(worker, "desktop", Mock(side_effect=CallError("Sign in first")))
    phone = recording(order)
    assert await worker.call(Config(owner="@me"), phone, "- news") == "failed"
    assert order == ["I tried to call you:\n- news"]


@pytest.mark.parametrize("kind", ["self", "bot", "deleted", "chat", "valid"])
async def test_only_another_person_can_be_called(kind):
    from telethon.tl.types import User
    phone = Phone.__new__(Phone)
    phone.owner, phone.listen = "@owner", AsyncMock()
    peer = SimpleNamespace(id=17) if kind == "chat" else User(
        id=17, username="Owner", deleted=kind == "deleted", is_self=kind == "self", bot=kind == "bot")
    phone.client = SimpleNamespace(connect=AsyncMock(), is_user_authorized=AsyncMock(return_value=True),
                                   get_entity=AsyncMock(return_value=peer))
    if kind == "valid":
        await phone.start()
        assert phone.uid == 17
    else:
        with pytest.raises(CallError):
            await phone.start()
    assert phone.listen.await_count == (kind == "valid")


async def test_stopping_while_it_rings_hangs_up():
    entered = asyncio.Event()

    async def play(*args):
        entered.set()
        await asyncio.Future()

    phone = Phone.__new__(Phone)
    phone.active, phone.uid, phone.calls = False, 7, SimpleNamespace(leave_call=AsyncMock(), play=play)
    phone.client = SimpleNamespace(disconnect=AsyncMock())
    ringing = asyncio.create_task(phone.ring(30))
    await entered.wait()
    ringing.cancel()
    await asyncio.gather(ringing, return_exceptions=True)
    await phone.stop()
    phone.calls.leave_call.assert_awaited_once_with(7)
    phone.client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("event", ["discarded", "send failure"])
async def test_hang_up_can_race_with_the_last_audio_frame(event):
    phone = Phone.__new__(Phone)
    phone.uid, phone.ended, phone.send_failed = 7, asyncio.Event(), False
    phone.calls = SimpleNamespace(send_frame=AsyncMock(side_effect=RuntimeError))
    if event == "discarded":
        asyncio.get_running_loop().call_later(.01, phone.ended.set)
    await phone.send(bytes(960))
    assert phone.ended.is_set()
    assert phone.send_failed == (event == "send failure")
