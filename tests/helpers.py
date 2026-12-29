"""A home of its own for each test. Nothing here touches the user, the network or the desktop."""

import contextlib
import os
import resource
import sys
import tempfile
import unittest
import warnings
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FAKES = Path(__file__).resolve().parent / "fakes"
sys.path.insert(0, str(ROOT))
if sys.warnoptions:  # those of run_tests.sh. In our own code only: PyGObject uses some of what it deprecates
    warnings.filterwarnings("error", category=DeprecationWarning, module=r"gpm\b")
    warnings.filterwarnings("ignore", r"Gtk\.Container\.set_focus_chain")  # nothing replaces it

from gpm import config, schedule  # noqa: E402

SECRETS = "GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR"
# That of run_tests.sh. A file that is run alone has none: it would be the one of a real desktop, with its keyring
BUS = os.environ["DBUS_SESSION_BUS_ADDRESS"] if "BUS_OF_THE_TESTS" in os.environ else ""
os.environ["DBUS_SESSION_BUS_ADDRESS"] = BUS or "disabled:"


def private_home(folder):
    """The environment of someone who has just arrived, with an invented systemd and an invented cron."""
    environment = {name: value for name, value in os.environ.items() if name not in SECRETS}
    environment.update(
        HOME=str(folder),
        XDG_DATA_HOME=f"{folder}/data",
        XDG_CONFIG_HOME=f"{folder}/config",
        XDG_STATE_HOME=f"{folder}/state",
        XDG_CACHE_HOME=f"{folder}/cache",
        XDG_RUNTIME_DIR=f"{folder}/run",
        DBUS_SESSION_BUS_ADDRESS=f"unix:path={folder}/no-bus",  # no keyring, no notification
        PATH=f"{FAKES}{os.pathsep}{os.environ['PATH']}",
        NO_AT_BRIDGE="1",
    )
    if "PYTHONPYCACHEPREFIX" not in environment:  # run_tests.sh keeps the bytecode elsewhere
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
    for name in ("state", "run"):
        Path(folder, name).mkdir(mode=0o700, exist_ok=True)
    return environment


class TestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gpm-test-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        before = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(before)))
        environment = private_home(self.folder)
        os.environ.clear()
        os.environ.update(environment)
        self.replace(schedule, "FOR_EVERYONE", self.folder / "environment")  # that of this computer may move folders
        self.replace(config, "OLD_HISTORY", self.folder / "version-2" / "github_monitor.sqlite3")

    def replace(self, owner, name, value):
        change = mock.patch.object(owner, name, value)
        change.start()
        self.addCleanup(change.stop)


@contextlib.contextmanager
def full_disk(size=0):
    """As if a file could not be longer: the system refuses to write what is beyond."""
    usual = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, usual[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, usual)


def d(text):
    return date.fromisoformat(text)
