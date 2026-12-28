"""The theme of a desktop, told as Cinnamon, MATE or Xfce do: the XSETTINGS protocol, with libX11 and nothing else."""

import ctypes
import struct

STRUCTURE = 1 << 17  # StructureNotifyMask
CLIENT_MESSAGE = 33


class Message(ctypes.Structure):
    """XClientMessageEvent, as long as any XEvent."""

    _fields_ = (
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("sent", ctypes.c_int), ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong), ("name", ctypes.c_ulong), ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
        ("rest", ctypes.c_long * 24),
    )  # fmt: skip


class Manager:
    """``choose(theme)`` is what the user does in the settings of the desktop."""

    def __init__(self, theme):
        self.x = ctypes.CDLL("libX11.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        for name in ("XDefaultRootWindow", "XCreateSimpleWindow", "XInternAtom"):
            getattr(self.x, name).restype = ctypes.c_ulong
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(None))
        root, long = ctypes.c_ulong(self.x.XDefaultRootWindow(self.display)), ctypes.c_ulong
        self.window = long(self.x.XCreateSimpleWindow(self.display, root, -10, -10, 1, 1, 0, long(0), long(0)))
        selection, self.settings = self._atom(b"_XSETTINGS_S0"), self._atom(b"_XSETTINGS_SETTINGS")
        self.serial = 0
        self.choose(theme)
        self.x.XSetSelectionOwner(self.display, selection, self.window, long(0))
        message = Message(
            type=CLIENT_MESSAGE, window=root.value, name=self._atom(b"MANAGER").value, format=32,
            data=(0, selection.value, self.window.value, 0, 0),
        )  # fmt: skip
        self.x.XSendEvent(self.display, root, 0, ctypes.c_long(STRUCTURE), ctypes.byref(message))
        self.x.XSync(self.display, 0)

    def _atom(self, name):
        return ctypes.c_ulong(self.x.XInternAtom(self.display, name, 0))

    def choose(self, theme):
        self.serial += 1
        name, value = b"Net/ThemeName", theme.encode()
        data = struct.pack("<BxxxIIBxH", 0, self.serial, 1, 1, len(name)) + _padded(name)
        data += struct.pack("<II", self.serial, len(value)) + _padded(value)
        self.x.XChangeProperty(self.display, self.window, self.settings, self.settings, 8, 0, data, len(data))
        self.x.XSync(self.display, 0)

    def close(self):
        self.x.XCloseDisplay(self.display)


def _padded(text):
    return text + bytes(-len(text) % 4)
