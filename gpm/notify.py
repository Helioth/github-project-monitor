"""One desktop notification for what is new and needs your attention. Silent without a desktop."""

import os
import subprocess
import sys

from . import ID, NAME, config, environment, schedule

WAIT = 600  # seconds during which a click on the notification opens the window
SHOWN = 4
SENTENCES = {
    "review": "{actor} asks for your review: {title}",
    "assigned": "Assigned to you: {title}",
    "failed": "Tests failed on {title}",
    "waiting": "{actor} {title}",
}


def sentence(item):
    """What an item that needs attention is about."""
    return SENTENCES[item["kind"]].format(actor=item["actor"], title=item["title"])


def visible(items, followed, kinds=None):
    """One item for each page, about what is followed or belongs to others, the most pressing reason first."""
    order = list(SENTENCES)
    chosen = {}
    for item in items:
        if kinds is not None and not kinds.get(item["kind"]):
            continue
        if item["repository"] is not None and item["repository"] not in followed:
            continue
        kept = chosen.get(item["url"])
        if kept is None or order.index(item["kind"]) < order.index(kept["kind"]):
            chosen[item["url"]] = item
    return sorted(chosen.values(), key=lambda item: item["at"], reverse=True)


def news(items):
    """Those that changed since they were last shown."""
    return [item for item in items if (item["notified"] or "") < item["at"]]


def lines(items):
    """The items as they are shown: what comes from people first, then the tests that failed, in one line."""
    failed = [item for item in items if item["kind"] == "failed"]
    alone = [[item] for item in items if item["kind"] != "failed"]
    return alone + ([failed] if failed else [])


def line_text(group):
    """What a line says, after the name of the repository if there is only one."""
    return sentence(group[0]) if len(group) == 1 else f"Tests failed in {len(group)} repositories"


def title_of(items):
    return "1 item needs your attention" if len(items) == 1 else f"{len(items)} items need your attention"


def text_of(items):
    """Title and body of the notification."""
    shown = lines(items)[:SHOWN]
    texts = [f"{group[0]['name'].split('/')[-1]}: " * (len(group) == 1) + line_text(group) for group in shown]
    more = len(items) - sum(map(len, shown))
    return title_of(items), "\n".join(texts + ([f"and {more} more"] if more else []))


def send(title, body, wait=WAIT):
    """Shows the notification, then waits a while for a click. Returns whether it was shown."""
    try:
        from gi.repository import Gio, GLib
    except ImportError:
        return False
    service = "org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications"
    escaped = GLib.markup_escape_text(body)
    icon = str(config.PROGRAM / "assets" / "github-project-monitor.svg")
    hints = {"desktop-entry": GLib.Variant("s", ID), "category": GLib.Variant("s", "network")}
    # Without a display, the window could not be opened: a task of cron does not know that of the desktop
    listening = wait and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    answers = ["default", "Open"] if listening else []
    arguments = GLib.Variant("(susssasa{sv}i)", (NAME, 0, icon, title, escaped, answers, hints, -1))
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        number = bus.call_sync(*service, "Notify", arguments, None, Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
    except GLib.Error:
        return False
    if not listening:
        return True
    loop = GLib.MainLoop()

    def answered(_bus, _sender, _path, _interface, signal, parameters):
        if parameters.unpack()[0] == number:
            if signal == "ActionInvoked":
                open_window()
            loop.quit()

    for signal in ("ActionInvoked", "NotificationClosed"):
        bus.signal_subscribe(service[0], service[2], signal, service[1], None, Gio.DBusSignalFlags.NONE, answered)
    GLib.timeout_add_seconds(wait, loop.quit)
    loop.run()
    return True


def open_window():
    program = config.PROGRAM / "github_project_monitor.py"
    command = [sys.executable, str(program)]
    # Started by a timer, this process ends soon, and systemd would end the window with it. The window that systemd
    # starts instead only gets the folders that it would not find: the programs opened from it get them too
    if "INVOCATION_ID" in os.environ:
        missing = environment.different(schedule.manager() or {})
        kept = [f"--setenv={name}={environment.folder(name)}" for name in missing]
        command = ["systemd-run", "--user", "--collect", "--quiet", *kept, *command]
    subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
