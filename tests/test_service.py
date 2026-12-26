import asyncio
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from call_meat import cli, config
from call_meat.config import Config
from call_meat.errors import CallError
from call_meat.service import Service, compose

WORKER = [sys.executable, str(Path(__file__).parent / "fake_worker.py")]


def cfg(**more):
    return Config(owner="@me", **{"min_gap_seconds": 0, **more})


@asynccontextmanager
async def running(**more):
    service = Service(cfg(**more), WORKER)
    task = asyncio.create_task(service.run())
    async with TestClient(TestServer(service.app())) as http:
        yield service, http
    task.cancel()


async def test_answered_call_reports_the_result():
    async with running() as (_, http):
        got = await (await http.post("/calls", json={"brief": "Tests passed", "source": "Site"})).json()
        assert got["state"] == "queued"
        got = await (await http.get(f"/calls/{got['id']}?wait=10")).json()
        assert (got["state"], got["seconds"], got["source"]) == ("answered", 7, "Site")


async def test_missed_call_says_that_a_message_was_sent():
    async with running() as (service, _):
        request = service.add("missed")
        await asyncio.wait_for(request.done.wait(), 10)
        assert (request.state, request.messaged) == ("no_answer", True)


async def test_crashed_call_does_not_stop_the_queue():
    async with running() as (service, _):
        first = service.add("crash")
        await asyncio.wait_for(first.done.wait(), 10)
        second = service.add("fine")
        await asyncio.wait_for(second.done.wait(), 10)
        assert (first.state, second.state) == ("failed", "answered")


async def test_requests_made_during_a_call_share_the_next_one():
    async with running() as (service, _):
        first = service.add("one")
        while not service.current:
            await asyncio.sleep(0.01)
        rest = [service.add("two"), service.add("three"), service.add("two")]
        assert rest[0] is rest[2]
        await asyncio.wait_for(asyncio.gather(*(r.done.wait() for r in [first, *rest])), 10)
        assert len(service.placed) == 2


async def test_nobody_can_choose_whom_to_call():
    async with running() as (service, http):
        reply = await http.post("/calls", json={"brief": "x", "owner": "@stranger"})
        assert reply.status == 400 and not service.all


@pytest.mark.parametrize("body", [{}, {"brief": "  "}, {"brief": "x" * 1501}, []])
async def test_bad_requests_are_refused(body):
    async with running() as (_, http):
        assert (await http.post("/calls", json=body)).status == 400


async def test_waiting_call_can_be_cancelled():
    async with running(quiet_hours="00:00-23:59") as (service, http):
        request = service.add("later")
        await asyncio.sleep(0.05)
        assert "quiet hours" in request.detail or service.cfg.quiet_until(datetime.now(UTC)) is None
        assert (await http.delete(f"/calls/{request.id}")).status == 200
        assert request.state == "cancelled" and not service.queue


async def test_daily_limit_and_gap_hold_the_queue():
    async with running(max_calls_per_day=1) as (service, _):
        await asyncio.wait_for(service.add("one").done.wait(), 10)
        assert service.not_before()[1] == "daily limit"
    async with running(min_gap_seconds=60) as (service, _):
        await asyncio.wait_for(service.add("one").done.wait(), 10)
        assert service.not_before()[1] == "a call has just ended"


def test_quiet_hours_cross_midnight_in_the_owners_timezone():
    c = cfg(quiet_hours="23:00-09:00", timezone="Europe/Berlin")
    at = lambda h, m=0: datetime(2026, 1, 10, h, m, tzinfo=UTC)
    assert c.quiet_until(at(21, 59)) is None
    assert c.quiet_until(at(22)).astimezone(UTC) == datetime(2026, 1, 11, 8, tzinfo=UTC)
    assert c.quiet_until(at(3)).astimezone(UTC) == at(8)
    assert c.quiet_until(at(8)) is None


async def test_the_news_name_their_sources():
    service = Service(cfg())
    assert compose([service.add("Done\nall", "Site"), service.add("Broken")]) == "- Site: Done all\n- Broken"


def test_data_folder_comes_from_the_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("CALL_MEAT_DATA", raising=False)
    monkeypatch.setenv("CALL_MEAT_CONFIG", str(tmp_path))
    (tmp_path / "config.toml").write_text(f'data_dir = "{tmp_path}/mine"\n')
    assert config.data_dir() == tmp_path / "mine"
    assert (tmp_path / "mine").stat().st_mode & 0o777 == 0o700


def test_example_settings_are_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("CALL_MEAT_CONFIG", str(tmp_path))
    (tmp_path / "config.toml").write_text(config.EXAMPLE)
    assert config.load() == Config(owner="@your_username")


def test_one_process_uses_the_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("CALL_MEAT_DATA", str(tmp_path))
    with config.lock(), pytest.raises(CallError, match="already running"), config.lock():
        pytest.fail("A second process was let in")
    with config.lock():
        assert not list(tmp_path.iterdir())


def test_setup_asks_only_for_what_is_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CALL_MEAT_CONFIG", str(tmp_path / "config"))
    answers = iter(["not a name!", "@owner_name", "12345"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(cli, "getpass", lambda _: "0123456789abcdef" * 2)
    cli.fill_settings()
    cli.fill_settings()  # nothing left to ask
    assert config.load().owner == "@owner_name"
    assert config.telegram_keys() == (12345, "0123456789abcdef" * 2)
    assert "0123456789abcdef" not in capsys.readouterr().out
    assert {f.stat().st_mode & 0o777 for f in (tmp_path / "config").iterdir()} == {0o600}
