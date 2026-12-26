"""The queue behind the local API: one call at a time, close requests share a call, quiet hours wait."""

import asyncio
import json
import sys
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aiohttp import web

MAX_BRIEF = 1500
FINAL = {"answered", "no_answer", "declined", "busy", "failed", "cancelled"}


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Request:
    brief: str
    source: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    state: str = "queued"  # queued, connecting, ringing, talking, then one of FINAL
    detail: str = ""
    seconds: int = 0
    messaged: bool = False
    created: str = field(default_factory=lambda: now().isoformat(timespec="seconds"))
    done: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def public(self) -> dict:
        return {
            "id": self.id, "state": self.state, "detail": self.detail, "seconds": self.seconds,
            "messaged": self.messaged, "source": self.source, "created": self.created}


def compose(batch: list[Request]) -> str:
    return "\n".join(f"- {r.source + ': ' if r.source else ''}{r.brief}" for r in batch)


class Service:
    def __init__(self, cfg, worker: list[str] | None = None):
        self.cfg = cfg
        self.worker = worker or [sys.executable, "-m", "call_meat.worker"]
        self.queue: deque[Request] = deque()
        self.all: dict[str, Request] = {}
        self.wake, self.current = asyncio.Event(), []
        self.last_end: datetime | None = None
        self.placed: deque[datetime] = deque()

    def add(self, brief: str, source: str = "") -> Request:
        brief, source = " ".join(brief.split()), " ".join(source.split())[:80]
        if not brief or len(brief) > MAX_BRIEF:
            raise ValueError(f"The brief must have 1 to {MAX_BRIEF} characters")
        for waiting in self.queue:
            if (waiting.brief, waiting.source) == (brief, source):
                return waiting  # the same news twice is one item
        if len(self.queue) >= 20:
            raise ValueError("Too many requests are waiting")
        request = Request(brief, source)
        self.queue.append(request)
        self.all[request.id] = request
        while len(self.all) > 200:
            oldest = next(iter(self.all.values()))
            if oldest.state not in FINAL:
                break
            del self.all[oldest.id]
        self.wake.set()
        return request

    def cancel(self, request: Request) -> bool:
        if request not in self.queue:
            return False
        self.queue.remove(request)
        self._finish(request, "cancelled")
        return True

    @staticmethod
    def _finish(request: Request, state: str) -> None:
        request.state = state
        request.done.set()

    def not_before(self) -> tuple[datetime, str]:
        """When the next call may start, and why it waits."""
        at, why = now(), ""
        if self.last_end and (gap := self.last_end + timedelta(seconds=self.cfg.min_gap_seconds)) > at:
            at, why = gap, "a call has just ended"
        while self.placed and self.placed[0] < now() - timedelta(days=1):
            self.placed.popleft()
        if len(self.placed) >= self.cfg.max_calls_per_day:
            at, why = max(at, self.placed[0] + timedelta(days=1)), "daily limit"
        if quiet := self.cfg.quiet_until(at):
            at, why = quiet, "quiet hours"
        return at, why

    async def run(self) -> None:
        while True:
            self.wake.clear()
            if not self.queue:
                await self.wake.wait()
                continue
            at, why = self.not_before()
            if (delay := (at - now()).total_seconds()) > 0:
                for request in self.queue:
                    request.detail = f"waiting: {why}"
                try:
                    await asyncio.wait_for(self.wake.wait(), min(delay, 60))
                except TimeoutError:
                    pass
                continue
            batch, size = [], 0
            while self.queue and size + len(self.queue[0].brief) <= 3000:
                size += len(self.queue[0].brief)
                batch.append(self.queue.popleft())
            self.current = batch
            try:
                await self._call(batch)
            finally:
                self.current, self.last_end = [], now()

    async def _call(self, batch: list[Request]) -> None:
        self.placed.append(now())
        for request in batch:
            request.state, request.detail = "connecting", ""
        outcome = "failed"
        proc = await asyncio.create_subprocess_exec(
            *self.worker, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=None, limit=2**24)
        try:
            proc.stdin.write(json.dumps({"news": compose(batch)}).encode() + b"\n")
            async with asyncio.timeout(self.cfg.max_call_minutes * 60 + 300):
                async for line in proc.stdout:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("event") in ("briefed", "messaged", "ended", "problem"):
                        print(line.decode().strip(), file=sys.stderr, flush=True)
                    for request in batch:
                        match event.get("event"):
                            case "ringing":
                                request.state = "ringing"
                            case "answered":
                                request.state = "talking"
                            case "ended":
                                request.seconds = event.get("seconds", 0)
                            case "messaged":
                                request.messaged = True
                            case "problem":
                                request.detail = str(event.get("why", ""))[:300]
                    if event.get("event") == "outcome" and event.get("outcome") in FINAL:
                        outcome = event["outcome"]
        except TimeoutError:
            for request in batch:
                request.detail = "the call process did not finish in time"
        finally:
            proc.stdin.close()
            for stop, patience in ((lambda: None, 3), (proc.terminate, 25), (proc.kill, 5)):
                if proc.returncode is None:
                    stop()
                    try:
                        await asyncio.wait_for(proc.wait(), patience)
                    except TimeoutError:
                        pass
            for request in batch:
                self._finish(request, outcome)

    # HTTP over a private Unix socket

    def app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024)
        app.add_routes([
            web.post("/calls", self._post), web.get("/calls/{id}", self._get),
            web.delete("/calls/{id}", self._delete), web.get("/status", self._status)])
        return app

    def _find(self, http: web.Request) -> Request:
        if found := self.all.get(http.match_info["id"]):
            return found
        raise web.HTTPNotFound(text='{"error":"No such call"}', content_type="application/json")

    async def _post(self, http: web.Request) -> web.Response:
        try:
            body = await http.json()
            unknown = set(body) - {"brief", "source"}
            if unknown:  # above all, nobody can pass a phone number or a username
                raise ValueError(f"Unknown fields: {', '.join(sorted(unknown))}")
            request = self.add(str(body["brief"]), str(body.get("source", "")))
        except (ValueError, KeyError, TypeError) as e:
            return web.json_response({"error": str(e) or "Bad request"}, status=400)
        return web.json_response(request.public(), status=202)

    async def _get(self, http: web.Request) -> web.Response:
        request = self._find(http)
        try:
            wait = min(max(float(http.query.get("wait", 0)), 0), 60)
        except ValueError:
            wait = 0
        if wait and request.state not in FINAL:
            try:
                await asyncio.wait_for(request.done.wait(), wait)
            except TimeoutError:
                pass
        return web.json_response(request.public())

    async def _delete(self, http: web.Request) -> web.Response:
        request = self._find(http)
        if not self.cancel(request):
            return web.json_response({"error": "The call has already started", **request.public()}, status=409)
        return web.json_response(request.public())

    async def _status(self, _) -> web.Response:
        at, why = self.not_before()
        return web.json_response({
            "current": [r.public() for r in self.current], "waiting": [r.public() for r in self.queue],
            "next_call": "now" if not why else at.isoformat(timespec="seconds"), "why": why,
            "calls_today": len(self.placed)})


async def serve(cfg, socket: Path) -> None:
    service = Service(cfg)
    socket.unlink(missing_ok=True)
    runner = web.AppRunner(service.app(), access_log=None)
    await runner.setup()
    await web.UnixSite(runner, str(socket)).start()  # its folder is open to this user only
    socket.chmod(0o600)
    print(f"call-meat is ready: {socket}", flush=True)
    try:
        await service.run()
    finally:
        await runner.cleanup()
        socket.unlink(missing_ok=True)
