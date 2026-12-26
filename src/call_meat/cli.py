"""Lets an agent call its owner on Telegram, with ChatGPT Dot on the line."""

import argparse
import asyncio
import json
import os
import re
import signal
import sys
import time
from getpass import getpass
from pathlib import Path

import aiohttp

from . import config
from .errors import CallError
from .service import FINAL


def socket_path() -> Path:
    return config.data_dir() / "api.sock"


async def request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(str(socket_path()))) as http:
            async with http.request(method, f"http://call-meat{path}", json=body) as reply:
                return reply.status, await reply.json()
    except (aiohttp.ClientConnectorError, FileNotFoundError):
        raise SystemExit("The service is not running. Start it with: call-meat serve") from None


async def cmd_call(args) -> int:
    brief = sys.stdin.read() if args.brief == "-" else args.brief
    status, got = await request("POST", "/calls", {"brief": brief, "source": args.source})
    if status != 202:
        print(got["error"], file=sys.stderr)
        return 2
    while args.wait and got["state"] not in FINAL:
        _, got = await request("GET", f"/calls/{got['id']}?wait=55")
    print(json.dumps(got, ensure_ascii=False))
    return 0 if got["state"] in {"answered"} or not args.wait else 1


async def cmd_get(args) -> int:
    path = f"/calls/{args.id}" if args.id else "/status"
    status, got = await request("DELETE" if args.command == "cancel" else "GET", path)
    print(json.dumps(got, ensure_ascii=False, indent=2))
    return 0 if status < 400 else 1


async def cmd_serve(_) -> int:
    from .service import serve
    cfg = config.load()
    config.telegram_keys()
    try:
        await request("GET", "/status")
    except SystemExit:
        pass  # nobody answers on the socket
    else:
        raise SystemExit("The service is already running")
    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)  # so a call in progress ends cleanly
    try:
        await serve(cfg, socket_path())
    except asyncio.CancelledError:
        pass
    return 0


def ask(question: str, pattern: str, *, secret: bool = False) -> str:
    while not re.fullmatch(pattern, answer := (getpass if secret else input)(f"{question}: ").strip()):
        print("That does not look right, try again.")
    return answer


def fill_settings() -> None:
    """Create the two settings files and ask for what is missing. Never changes an answer that is already there."""
    folder = config.config_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    settings, keys = folder / "config.toml", folder / "telegram.env"
    if not settings.exists():
        owner = ask("Your own Telegram username, the only account that will ever be called", r"@?[A-Za-z]\w{3,31}")
        settings.touch(mode=0o600)
        settings.write_text(config.EXAMPLE.replace("your_username", owner.removeprefix("@")))
    if not keys.exists():
        print("Create an application at https://my.telegram.org (API development tools).")
        number = ask("App api_id", r"\d{3,12}")
        secret = ask("App api_hash, not shown while you type", r"[0-9a-f]{32}", secret=True)
        keys.touch(mode=0o600)
        keys.write_text(f"TELEGRAM_API_ID={number}\nTELEGRAM_API_HASH={secret}\n")
    print(f"Settings are in {folder}")


async def cmd_setup(_) -> int:
    """Everything from an empty machine to a working call. Run it again to go on from where it stopped."""
    if not sys.stdin.isatty():
        raise CallError("Run setup in a terminal: it asks questions")
    fill_settings()
    with config.lock():
        await login_telegram()
        if not (config.data_dir() / "desktop-linux").is_dir():
            await login_chatgpt(False, 20)
        print("Checking, this can take a minute.", flush=True)
        if bad := await check():
            print("If the app has no Call button: call-meat login chatgpt")
        else:
            print("Ready. In your own Telegram, let the second account call you: Settings, Privacy, Calls.\n"
                  "Then start the service.")
        return bad


async def login_telegram() -> int:
    """Interactive on purpose: the code and the password go from the terminal to Telegram and nowhere else."""
    from telethon.errors import SessionPasswordNeededError

    from .phone import make_client, session_file
    folder = config.data_dir()
    os.umask(0o077)
    client = make_client(folder, config.telegram_keys())
    await client.connect()
    try:
        if not await client.is_user_authorized():
            print("Sign in with the account that will CALL you, not with your own.")
            number = input("Phone number: ").strip()
            await client.send_code_request(number)
            try:
                await client.sign_in(number, getpass("Code from Telegram: ").strip())
            except SessionPasswordNeededError:
                await client.sign_in(password=getpass("Two-step password: "))
        session_file(folder).chmod(0o600)
        me = await client.get_me()
        owner = await client.get_entity(config.load().owner)
        if me.id == owner.id:
            await client.log_out()
            raise SystemExit("This is the owner's own account. Use a second one, it cannot call itself.")
        print("Signed in. The owner was found.")
    finally:
        await client.disconnect()
    return 0


async def login_chatgpt(browser: bool, minutes: int) -> int:
    """Show the private screen with the app, so the owner can sign in by hand. Nothing presses buttons meanwhile."""
    from .app import desktop
    from .viewer import PAGE, PORT, Viewer
    cfg = config.load()
    with desktop(config.data_dir(), cfg.app, pulse_root(cfg), create=True) as session:
        viewer = Viewer(session.work)
        try:
            print(f"Open http://127.0.0.1:{PORT}{PAGE}  password: {await viewer.start(session.env)}")
            print(f"Sign in, open your Dot, close the app. {minutes} minutes left. F6 switches windows.", flush=True)
            if browser:
                session.show_browser()
            end = time.monotonic() + minutes * 60
            while session.alive() and time.monotonic() < end:
                await asyncio.sleep(.5)
        finally:
            await viewer.stop()
    return 0


def pulse_root(cfg) -> Path | None:
    return Path(cfg.pulse_root) if cfg.pulse_root else None


async def cmd_login(args) -> int:
    with config.lock():
        return await (login_telegram() if args.where == "telegram" else login_chatgpt(args.browser, args.minutes))


async def cmd_check(_) -> int:
    with config.lock():
        return await check()


async def check() -> int:
    """Everything short of a call. Presses nothing and writes to nobody."""
    from .app import desktop
    from .phone import Phone, make_client
    cfg, bad = config.load(), 0

    async def app():
        with desktop(config.data_dir(), cfg.app, pulse_root(cfg)) as session:
            await session.ready()

    phone = Phone(make_client(config.data_dir(), config.telegram_keys()), cfg.owner)
    for name, step in (("Telegram account and owner", phone.start), ("ChatGPT app, sound and Call button", app)):
        try:
            await step()
            print(f"ok    {name}", flush=True)
        except Exception as e:
            bad += 1
            print(f"FAIL  {name}: {e if isinstance(e, CallError) else type(e).__name__}", flush=True)
    await phone.stop()
    return 1 if bad else 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="call-meat", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    call = sub.add_parser("call", help="ring the owner and talk over a brief")
    call.add_argument("brief", help="what happened and what to decide, or - to read it from stdin")
    call.add_argument("--source", default="", help="who asks, for example the thread name")
    call.add_argument("--wait", action="store_true", help="return when the call is over, exit code 0 if answered")
    call.set_defaults(run=cmd_call)
    for name, text in (("status", "show the queue or one call"), ("cancel", "drop a call that has not started")):
        p = sub.add_parser(name, help=text)
        p.add_argument("id", nargs="?" if name == "status" else None)
        p.set_defaults(run=cmd_get)
    sub.add_parser("serve", help="run the service").set_defaults(run=cmd_serve)
    sub.add_parser("setup", help="ask for the settings, sign in, check").set_defaults(run=cmd_setup)
    sub.add_parser("check", help="test everything except the call itself").set_defaults(run=cmd_check)
    login = sub.add_parser("login", help="sign in again")
    login.add_argument("where", choices=["telegram", "chatgpt"])
    login.add_argument("--minutes", type=int, default=20)
    login.add_argument("--browser", action="store_true", help="also open an empty Chrome to paste a sign-in link into")
    login.set_defaults(run=cmd_login)
    args = parser.parse_args()
    try:
        code = asyncio.run(args.run(args))
    except KeyboardInterrupt:
        code = 130
    except CallError as e:
        print(e, file=sys.stderr)
        code = 1
    if "ntgcalls" in sys.modules:  # the native call library aborts in its threads during a normal exit
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    sys.exit(code)


if __name__ == "__main__":
    main()
