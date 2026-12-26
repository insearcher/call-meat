"""The ChatGPT Linux app on a private desktop. The app keeps its home, everything else is disposable."""

import asyncio
import ctypes
import os
import pwd
import resource
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .controls import Controls, Observation
from .errors import CallError
from .screen import Screen
from .sound import Sound
from .x11 import foreground

# A click focuses and raises. F6 switches windows: a private desktop has no task bar.
OPENBOX = """<openbox_config xmlns="http://openbox.org/3.4/rc"><focus><focusNew>yes</focusNew></focus><mouse>
<context name="Client"><mousebind button="Left" action="Press"><action name="Focus"/><action name="Raise"/>
</mousebind></context></mouse><keyboard><keybind key="F6"><action name="NextWindow"><interactive>no</interactive>
<finalactions><action name="Unshade"/><action name="Raise"/><action name="Focus"/></finalactions>
</action></keybind></keyboard></openbox_config>"""


def profile(folder: Path) -> Path:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise CallError("The data folder must be yours and closed to other users")
    home = folder / "desktop-linux"
    home.mkdir(mode=0o700, exist_ok=True)
    if (home.is_symlink() or not home.is_dir() or home.stat().st_uid != os.getuid()
            or home.stat().st_mode & 0o077):
        raise CallError("The desktop-linux folder must be yours and closed to other users (private)")
    return home


def environment(home: Path, work: Path, app: Path) -> dict:
    """No inherited sessions, tokens, system browser profiles, or access to the owner's desktop bus."""
    user = pwd.getpwuid(os.getuid()).pw_name
    env = dict(USER=user, LOGNAME=user, HOME=str(home), PATH="/usr/local/bin:/usr/bin:/bin", LANG="C.UTF-8",
               SHELL="/bin/bash", XDG_SESSION_TYPE="x11", XDG_CURRENT_DESKTOP="GNOME", GSETTINGS_BACKEND="keyfile",
               ACCESSIBILITY_ENABLED="1", GNOME_ACCESSIBILITY="1", CHROME_CONFIG_HOME=str(work / "chrome"),
               CHROME_USER_DATA_DIR=str(work / "login-browser"))
    for key, path in {"XDG_CONFIG_HOME": home / ".config", "XDG_DATA_HOME": home / ".local/share",
                      "XDG_STATE_HOME": home / ".local/state", "CODEX_HOME": home / ".codex",
                      "XDG_RUNTIME_DIR": work / "run", "XDG_CACHE_HOME": work / "cache",
                      "TMPDIR": work / "tmp"}.items():
        if path.is_symlink() or not path.resolve().is_relative_to(home if home in path.parents else work):
            raise CallError("A folder in the app profile points somewhere else")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        env[key] = str(path)
    # Scope the return from browser sign-in to this desktop. Never intercept the URL.
    apps = work / "applications"
    apps.mkdir(mode=0o700)
    env.update(XDG_DATA_DIRS=f"{work}:/usr/local/share:/usr/share", XDG_CONFIG_DIRS=f"{work}:/etc/xdg")
    (apps / "chatgpt.desktop").write_text(
        f'[Desktop Entry]\nName=ChatGPT\nType=Application\nExec="{app}" %U\nMimeType=x-scheme-handler/codex;\n')
    (work / "mimeapps.list").write_text(
        "[Default Applications]\nx-scheme-handler/codex=chatgpt.desktop\n"
        + "".join(f"x-scheme-handler/{scheme}=com.google.Chrome.desktop;google-chrome.desktop;chromium.desktop\n"
                  for scheme in ("http", "https")))
    return env


def stop(proc, grace=2, *, client=False):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            if client and proc.poll() is None:
                # Only the app started with start_new_session owns this group. Never target a reaped PID.
                try:
                    if os.getsid(proc.pid) == os.getpgid(proc.pid) == proc.pid:
                        os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.kill()
            proc.wait(3)


@contextmanager
def own_helpers():
    """Leave no detached helpers of the app or the sign-in browser behind."""
    if any(f.read_text().strip() for f in Path("/proc/self/task").glob("*/children")):
        raise CallError("The app needs a process of its own")
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
        raise CallError("Could not take charge of the app's helper processes")
    try:
        yield
    finally:
        for attempt in range(40):
            try:
                while os.waitpid(-1, os.WNOHANG)[0]:
                    pass
            except ChildProcessError:
                break
            for file in Path("/proc/self/task").glob("*/children"):
                try:
                    children = file.read_text().split()
                except FileNotFoundError:
                    continue
                for child in children:
                    try:
                        os.kill(int(child), signal.SIGTERM if attempt < 30 else signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            time.sleep(.1)


class Desktop:
    def __init__(self, app, work, env, controls, sound):
        self.app, self.work, self.env = app, work, env
        self.controls, self.sound = controls, sound
        self.client = self.browser = None

    def _spawn(self, args, env):
        return subprocess.Popen(args, cwd=self.work, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def launch(self):
        self.client = self._spawn([self.app, "--force-renderer-accessibility"], self.env)

    def close(self):
        stop(self.client, client=True)

    def show_browser(self):
        """A blank window for manual sign-in, for when the app could not open the system browser."""
        env = {k: v for k, v in self.env.items() if k not in ("ACCESSIBILITY_ENABLED", "GNOME_ACCESSIBILITY")}
        env["CHROME_CONFIG_HOME"] = str(self.work / "signin-config")
        self.browser = self._spawn(
            [shutil.which("google-chrome") or "chromium", f"--user-data-dir={self.work / 'signin-window'}",
             "--no-first-run", "--no-default-browser-check", "--new-window", "about:blank"], env)

    def alive(self):
        return self.client is not None and self.client.poll() is None

    def inspect(self, kind="start"):
        if not self.alive():
            return Observation("closed")
        if not foreground(self.client.pid):
            return Observation("not foreground")
        return self.controls.scan(self.client.pid, kind)

    async def ready(self, seconds=120):
        """Wait until the Call button stays in one place and no call is going on. Presses nothing."""
        deadline, previous = time.monotonic() + seconds, None
        while self.alive() and time.monotonic() < deadline:
            await asyncio.sleep(1)
            current = await asyncio.to_thread(self.inspect)
            if (current.button and current == previous
                    and (await asyncio.to_thread(self.inspect, "end")).state == "not found"):
                return
            previous = current
        raise CallError(f"No Call button in the ChatGPT app ({previous.state if previous else 'closed'}). "
                        "Open your Dot with: call-meat login chatgpt")


    def tell(self, text):
        """Send one line to the chat. An error means that Dot may not have got it."""
        controls, pid = self.controls, self.client.pid

        def until(check):
            for _ in range(20):
                if check():
                    return True
                time.sleep(.25)
            return False

        if not foreground(pid):
            raise CallError("The ChatGPT app is not in front")
        clipboard = subprocess.Popen(["xclip", "-quiet", "-selection", "clipboard"], env=self.env, cwd=self.work,
                                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with clipboard.stdin as pipe:
                pipe.write(text.encode())
            time.sleep(.3)
            controls.paste(controls.message_box(pid))
            if not until(lambda: controls.typed(controls.message_box(pid)) >= len(text) * .9):
                raise CallError("The brief did not fit into the message box")
        finally:
            stop(clipboard)
        if not until(lambda: self.inspect("send").button):
            raise CallError("No Send button in the ChatGPT app")
        controls.press(self.inspect("send").button)
        if not until(lambda: controls.typed(controls.message_box(pid)) < len(text) / 2):
            raise CallError("The ChatGPT app did not send the brief")


@contextmanager
def desktop(folder, executable, pulse_root=None, *, create=False):
    """Needs a process without children: on exit it stops every process that was started meanwhile."""
    if not create and not (folder / "desktop-linux").is_dir():
        raise CallError("Sign in to the ChatGPT app first: call-meat login chatgpt")
    app = shutil.which(executable)
    if not app:
        raise CallError("Install the ChatGPT Linux app or set `app` in config.toml")
    if missing := [tool for tool in ("Xvfb", "xauth", "openbox", "dbus-daemon", "xclip") if not shutil.which(tool)]:
        raise CallError(f"Not installed: {', '.join(missing)}")
    app = Path(app).absolute()
    if any(c in str(app) for c in ('"', '\\', '%', '$', chr(96), '\n', '\r')):
        raise CallError("Unsupported characters in the path of the app")
    runtime = Path("/run/user") / str(os.getuid())  # in memory
    parent = runtime if runtime.is_dir() else None  # or the usual temporary folder
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="cm-", dir=parent)))
        home = profile(folder)
        stack.enter_context(own_helpers())
        env = environment(home, work, app)
        screen = Screen(work)
        stack.callback(screen.stop)
        env |= screen.start()
        os.environ.update(DISPLAY=env["DISPLAY"], XAUTHORITY=env["XAUTHORITY"])  # for our own look at the windows

        def start(args, stdout=subprocess.DEVNULL):
            p = subprocess.Popen(args, env=env, cwd=work, stdin=subprocess.DEVNULL, stdout=stdout,
                                 stderr=subprocess.DEVNULL)
            stack.callback(stop, p)
            return p

        sound = stack.enter_context(Sound(work, env, pulse_root).running())
        env.update(sound.options)
        daemon = start(["dbus-daemon", "--session", "--nofork", "--print-address=1"], subprocess.PIPE)
        with daemon.stdout:
            address = daemon.stdout.readline().decode().strip()
        if not address.startswith("unix:"):
            raise CallError("Could not start private D-Bus")
        env["DBUS_SESSION_BUS_ADDRESS"] = address
        controls = Controls(address)
        stack.callback(controls.close)
        rules = work / "wm.xml"
        rules.write_text(OPENBOX)
        start(["openbox", "--sm-disable", "--config-file", rules])
        session = Desktop(app, work, env, controls, sound)
        stack.callback(lambda: stop(session.browser, client=True))
        stack.callback(session.close)
        session.launch()
        yield session
