"""Small Xlib bindings for a private Xvfb screen, without inspecting titles, pixels or keyboard events."""

import ctypes as c
from contextlib import contextmanager

from .errors import CallError

X = c.CDLL("libX11.so.6")
Display, Window, Int = c.c_void_p, c.c_ulong, c.c_int
X.XOpenDisplay.argtypes = [c.c_char_p]
X.XOpenDisplay.restype = Display
X.XDefaultRootWindow.argtypes = [Display]
X.XDefaultRootWindow.restype = Window
X.XInternAtom.argtypes = [Display, c.c_char_p, Int]
X.XInternAtom.restype = Window
X.XGetWindowProperty.argtypes = [Display, Window, Window, c.c_long, c.c_long, Int, Window,
                                 c.POINTER(Window), c.POINTER(Int), c.POINTER(Window), c.POINTER(Window),
                                 c.POINTER(c.c_void_p)]
X.XFree.argtypes = [c.c_void_p]
X.XCloseDisplay.argtypes = [Display]


@contextmanager
def connection():
    display = X.XOpenDisplay(None)
    if not display:
        raise CallError("Private display closed")
    try:
        yield display
    finally:
        X.XCloseDisplay(display)


def property_id(display, window, name):
    key = X.XInternAtom(display, name, 1)
    if not key or not window:
        return None
    raw, fmt, kind, n, left = c.c_void_p(), Int(), Window(), Window(), Window()
    result = X.XGetWindowProperty(display, window, key, 0, 1, 0, 0, c.byref(kind), c.byref(fmt), c.byref(n),
                                  c.byref(left), c.byref(raw))
    try:
        if result or not raw or n.value != 1 or fmt.value != 32:
            return None
        return c.cast(raw, c.POINTER(Window))[0]
    finally:
        if raw:
            X.XFree(raw)


def foreground(pid):
    with connection() as display:
        active = property_id(display, X.XDefaultRootWindow(display), b"_NET_ACTIVE_WINDOW")
        return property_id(display, active, b"_NET_WM_PID") == pid
