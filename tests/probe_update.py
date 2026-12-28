"""The real program updates itself from its menu and starts again. Needs a display and a bus: see run_tests.sh.

The program is a copy that follows a repository on the disk. The version that it installs only writes
its number in a file: this proves that it was started.
"""

import os
import subprocess
import sys
import unittest

import invented
from helpers import TestCase
from published import Published

from gpm import config
from gpm.opening import open_history

BUS = os.environ["DBUS_SESSION_BUS_ADDRESS"]
# Runs inside the copy, in place of the user. Each “yield” waits for its condition
USER = """
import os, runpy, sys, time
from pathlib import Path
copy = Path(sys.argv[1])
sys.path.insert(0, str(copy))
from gpm import about, window as module
from gpm.gtk import GLib, Gtk

def windows(kind):
    return [window for window in Gtk.Window.list_toplevels() if isinstance(window, kind) and window.get_mapped()]

def steps():
    yield lambda: windows(module.Window)
    window = windows(module.Window)[0]
    next(item for item in window.menu.get_children() if item.get_label() == "About").activate()
    yield lambda: windows(about.AboutDialog)
    dialog = windows(about.AboutDialog)[0]
    install, restart = dialog.actions["install"], dialog.actions["restart"]
    yield install.get_visible
    assert "9.0.0" in dialog.headline.get_text() + dialog.detail.get_text() and not restart.get_visible()
    install.clicked()
    dialog.response(Gtk.ResponseType.CLOSE)  # refused during the installation
    yield restart.get_visible
    assert not install.get_visible()
    restart.clicked()

script = steps()
condition, end = next(script), time.monotonic() + 30

def advance():
    global condition
    assert time.monotonic() < end, "nothing happens any more"
    try:
        while condition():
            condition = next(script)
    except StopIteration:
        return False
    return True

def failed(*error):
    sys.__excepthook__(*error)
    os._exit(1)

sys.excepthook = failed
GLib.timeout_add(20, advance)
sys.argv = [str(copy / "github_project_monitor.py")]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class Update(TestCase):
    def test_from_the_menu(self):
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = BUS
        github, marker = Published(self.folder), self.folder / "started"
        launcher = f"from gpm import VERSION\nopen({str(marker)!r}, 'w').write(VERSION)\n"
        (github.source / "github_project_monitor.py").write_text(launcher)
        github.publish("9.0.0", "Everything is new.")
        store = open_history()
        invented.fill(store, 2, 30)
        store.close()
        config.save({**config.load(), "ready": True})
        done = subprocess.run([sys.executable, "-c", USER, str(github.copy)], timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(marker.read_text(), "9.0.0")


if __name__ == "__main__":
    unittest.main()
