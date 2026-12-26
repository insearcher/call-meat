"""Find and press three buttons and fill one text box through the accessibility bus of the private desktop.

Controls are told apart by process, role, position, state and exact label. Nothing here reads the conversation.
"""

import time
from dataclasses import dataclass

from jeepney import DBusAddress, DBusErrorResponse, new_method_call
from jeepney.io.blocking import open_dbus_connection
from jeepney.wrappers import unwrap_msg

from .errors import CallError

AT = "org.a11y.atspi."
PROPERTIES = "org.freedesktop.DBus.Properties"
REGISTRY = (AT + "Registry", "/org/a11y/atspi/accessible/root")
KEYBOARD = (AT + "Registry", "/org/a11y/atspi/registry/deviceeventcontroller")
LABELS = {  # the app runs with LANG=C.UTF-8 and shows English buttons whatever language you talk in
    "start": {"call", "start call", "make a call", "start a call", "voice call", "start voice call",
              "start a voice call", "call dot"},
    "end": {"end call", "hang up", "end voice call", "leave call"},
    "send": {"send", "send message", "send prompt"}}
PRESS = {"press", "activate", "click", "invoke"}
SHOWING = (1 << 25) | (1 << 30)
ENABLED = (1 << 8) | (1 << 24)
CHECKED, EDITABLE, PRESSED = 1 << 4, 1 << 7, 1 << 20
PUSH_BUTTON, TOGGLE_BUTTON, ENTRY = 43, 62, 79
# Collection.GetMatches: everything that is shown and either any button or editable.
BUTTONS = ([SHOWING, 0], 1, {}, 1, [0, (1 << 11) | (1 << 30), 0, 0], 2, [], 1, False)
EDITABLES = ([SHOWING | EDITABLE, 0], 1, {}, 1, [0, 0, 0, 0], 1, [], 1, False)
CONTROL, KEY_A, KEY_V = 37, 38, 55  # key codes of the private screen


@dataclass(frozen=True)
class Button:
    ref: tuple
    frame: tuple
    box: tuple[int, int, int, int]
    action: int


@dataclass(frozen=True)
class Observation:
    state: str
    button: Button | None = None


def in_place(frame, box, kind):
    """Start is in the top bar, Send at the bottom, End in either."""
    x, y, w, h = frame
    bx, by, bw, bh = box
    cx, cy = bx + bw // 2, by + bh // 2
    if not (10 <= bw <= 240 and 10 <= bh <= 90 and x + min(205, w * .24) <= cx < x + w and y <= cy < y + h):
        return False
    top, bottom = cy <= y + min(172, h * .3), cy >= y + h - min(220, h * .33)
    return {"start": top, "send": bottom, "end": top or bottom}[kind]


class Controls:
    def __init__(self, address: str):
        self.session = open_dbus_connection(address)
        launcher = ("org.a11y.Bus", "/org/a11y/bus")
        for key in ("IsEnabled", "ScreenReaderEnabled"):
            self.ask(launcher, PROPERTIES, "Set", "ssv", "org.a11y.Status", key, ("b", True), bus=self.session,
                     timeout=3)
        self.bus = open_dbus_connection(self.ask(launcher, "org.a11y.Bus", "GetAddress", bus=self.session, timeout=4))
        self.ask(REGISTRY, AT + "Accessible", "GetChildren", timeout=4)

    def close(self):
        self.bus.close()
        self.session.close()

    def ask(self, ref, interface, method, signature=None, *args, bus=None, timeout=1):
        message = new_method_call(DBusAddress(ref[1], ref[0], interface), method, signature, args)
        body = unwrap_msg((bus or self.bus).send_and_get_reply(message, timeout=timeout))
        return body[0] if len(body) == 1 else body

    def get(self, ref, interface, name):
        return self.ask(ref, PROPERTIES, "Get", "ss", AT + interface, name)[1]

    def frames(self, pid):
        for root in self.ask(REGISTRY, AT + "Accessible", "GetChildren", timeout=2):
            owner = self.ask(("org.freedesktop.DBus", "/org/freedesktop/DBus"), "org.freedesktop.DBus",
                             "GetConnectionUnixProcessID", "s", root[0])
            if owner != pid:
                continue
            for frame in self.ask(root, AT + "Accessible", "GetChildren"):
                if frame[0] != root[0] or not self.has_state(frame, SHOWING):
                    continue
                box = self.box(frame)
                # Count even small pop-ups. A foreground modal may belong to the same PID.
                if box[2] > 0 and box[3] > 0:
                    yield frame, box

    def box(self, ref):
        return tuple(self.ask(ref, AT + "Component", "GetExtents", "u", 0))

    def role(self, ref):
        return self.ask(ref, AT + "Accessible", "GetRole")

    def has_state(self, ref, mask):
        return self.ask(ref, AT + "Accessible", "GetState")[0] & mask == mask

    def matches(self, frame, rule):
        found = self.ask(frame, AT + "Collection", "GetMatches", "(aiia{ss}iaiiasib)uib", rule, 1, 2000, True,
                         timeout=4)
        return [ref for ref in found if ref[0] == frame[0]]

    def action(self, ref):
        """The index of the action that presses the button, or None."""
        try:
            return self._action(ref)
        except DBusErrorResponse as exc:
            # Some Chromium controls advertise Action but do not implement its properties.
            if exc.name in {"org.freedesktop.DBus.Error." + key for key in
                            ("UnknownMethod", "UnknownInterface", "UnknownProperty", "NotSupported")}:
                return None
            raise

    def _action(self, ref):
        if AT + "Action" not in self.ask(ref, AT + "Accessible", "GetInterfaces"):
            return None
        count = self.get(ref, "Action", "NActions")
        if not 0 <= count <= 6:
            raise CallError("Could not verify all actions on this button")
        allowed = PRESS
        if self.role(ref) == TOGGLE_BUTTON:
            # Chromium exposes aria-pressed buttons as check/uncheck plus showContextMenu.
            active = self.has_state(ref, CHECKED) or self.has_state(ref, PRESSED)
            allowed = PRESS | {"uncheck" if active else "check"}
        found = [i for i in range(count) if self.ask(ref, AT + "Action", "GetName", "i", i).casefold() in allowed]
        if len(found) > 1:
            raise CallError("More than one action on this button")
        return found[0] if found else None

    def scan(self, pid, kind="start") -> Observation:
        try:
            return self._scan(pid, kind)
        except (DBusErrorResponse, OSError):  # a timeout is an OSError too
            return Observation("unavailable")
        except CallError:
            return Observation("ambiguous action")

    def _scan(self, pid, kind):
        deadline = time.monotonic() + 5
        frames = list(self.frames(pid))
        if len(frames) != 1:
            return Observation("no window" if not frames else "multiple windows")
        frame, bounds = frames[0]
        if bounds[2] < 350 or bounds[3] < 200:
            return Observation("small window")
        found = []
        for ref in self.matches(frame, BUTTONS):
            if time.monotonic() > deadline:
                return Observation("incomplete")
            box = self.box(ref)
            if (in_place(bounds, box, kind) and self.has_state(ref, SHOWING)
                    and self.role(ref) in (PUSH_BUTTON, TOGGLE_BUTTON)
                    and self.get(ref, "Accessible", "Name").strip().casefold() in LABELS[kind]):
                found.append((ref, box))
        if len(found) != 1:
            return Observation("ambiguous" if found else "not found")
        ref, box = found[0]
        if not self.has_state(ref, ENABLED):
            return Observation("disabled")
        if kind == "start" and (self.has_state(ref, CHECKED) or self.has_state(ref, PRESSED)):
            return Observation("already active")
        action = self.action(ref)
        if action is None:
            return Observation("no named action")
        return Observation("ready", Button(ref, frame, box, action))

    def press(self, button) -> bool:
        return self.ask(button.ref, AT + "Action", "DoAction", "i", button.action, timeout=2)

    def message_box(self, pid):
        """The one text box at the bottom of the window."""
        frames = list(self.frames(pid))
        if len(frames) == 1:
            frame, (_, y, _, h) = frames[0]
            found = [ref for ref in self.matches(frame, EDITABLES) if self.role(ref) == ENTRY]
            low = [ref for ref in found if (box := self.box(ref))[1] + box[3] > y + h * 2 / 3]
            if len(low) == 1:
                return low[0]
        raise CallError("No message box in the ChatGPT app")

    def typed(self, box) -> int:
        """How many characters are in the box, without reading them. An empty one can report a few."""
        return sum(self.get(line, "Text", "CharacterCount") for line in self.ask(box, AT + "Accessible", "GetChildren"))

    def paste(self, box):
        """Replace what is in the box with the clipboard."""
        self.ask(box, AT + "Component", "GrabFocus", timeout=2)
        for key in (KEY_A, KEY_V):
            for code, kind in ((CONTROL, 0), (key, 2), (CONTROL, 1)):  # hold, press and release, let go
                self.ask(KEYBOARD, AT + "DeviceEventController", "GenerateKeyboardEvent", "isu", code, "", kind,
                         timeout=5)
