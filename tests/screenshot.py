"""Makes the pictures of the documentation, with an invented history:

xvfb-run -a -s "-screen 0 1366x900x24" python3 tests/screenshot.py
"""

import os
import tempfile
import time
from pathlib import Path

import invented
from helpers import ROOT, private_home

with tempfile.TemporaryDirectory(prefix="gpm-screenshot-") as home:
    os.environ.update(private_home(Path(home)))

    from gpm import clones, config, window
    from gpm.gtk import Gdk, Gtk
    from gpm.opening import open_history

    config.HISTORY_OF_2_0 = Path(home) / "none"
    store = open_history()
    invented.fill(store, 9, 730)
    store.close()
    folder = f"{home}/code/pocket-atlas"
    clones.find = lambda _folders: {"octo/pocket-atlas": [folder]}
    clones.state = lambda *_: clones.State("2 commits behind GitHub", can_pull=True)

    def wait(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            Gtk.main_iteration() if Gtk.events_pending() else time.sleep(0.002)

    def picture(name, theme, period, metric, repository=None):
        config.save({**config.load(), "ready": True, "theme": theme, "period": period, "remind_daily": False})
        application.window = None
        application.activate()
        shown = application.window
        shown.resize(1100, 760)
        wait(0.5)
        if repository:
            shown.list.select(next(r.id for r in shown.repositories if r.short == repository))
        shown.panel.tiles[metric].set_active(True)
        wait(0.8)
        surface = shown.get_window()
        pixels = Gdk.pixbuf_get_from_window(surface, 0, 0, surface.get_width(), surface.get_height())
        pixels.savev(str(ROOT / "docs" / name), "png", [], [])
        shown.destroy()

    application = window.Application()
    application.register(None)
    picture("window-light.png", "light", "30", "views")
    picture("window-dark.png", "dark", "365", "stars", "pocket-atlas")
