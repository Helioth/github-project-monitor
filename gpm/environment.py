"""What the program finds around it, whoever starts it: the menu, a terminal, systemd or cron.

systemd and cron do not give all that a session gives. What exists all the same is found again by ``prepare()``, and
the folders that were moved with a variable are written in the daily collection (see schedule.py).
"""

import os
import pwd
import re
import shutil
import socket
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

# The variables that say where things are, and where they are without them. The last one is that of GitHub CLI
FOLDERS = {
    "HOME": "",
    "XDG_DATA_HOME": ".local/share",
    "XDG_CONFIG_HOME": ".config",
    "XDG_STATE_HOME": ".local/state",
    "XDG_CACHE_HOME": ".cache",
    "GH_CONFIG_DIR": "gh",
}
# Where the programs may be, for whoever does not have the PATH of a terminal. The last ones are those of NixOS
PLACES = (
    "~/.local/bin", "~/bin", "/usr/local/bin", "/usr/bin", "/bin", "/snap/bin", "/home/linuxbrew/.linuxbrew/bin",
    "~/.nix-profile/bin", "/run/current-system/sw/bin",
)  # fmt: skip
PATH_OF_CRON = "/usr/local/bin:/usr/bin:/bin"
BUS, NO_BUS = "DBUS_SESSION_BUS_ADDRESS", "disabled:"
RUNTIME, PROCESSES = Path("/run/user"), Path("/proc")


def prepare():
    """Called once, when the program starts. cron gives neither the runtime folder nor the address of the session bus,
    without which there is no keyring and no notification: they are found if the session is open."""
    runtime = RUNTIME / str(os.getuid())
    if not os.environ.get("XDG_RUNTIME_DIR") and runtime.is_dir():
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
    if not os.environ.get(BUS):
        address = next(filter(_answers, _buses()), "")
        if address:
            os.environ[BUS] = address
        elif not os.environ.get("DISPLAY"):  # GitHub CLI would start a bus, and a locked keyring, that nobody stops
            os.environ[BUS] = NO_BUS


def _buses():
    """Where the bus may be: at its usual place, or where the programs of the session say, without systemd."""
    yield f"unix:path={os.environ.get('XDG_RUNTIME_DIR', '')}/bus"
    told = Counter()
    for process in PROCESSES.glob("[0-9]*"):
        try:
            if process.stat().st_uid == os.getuid():
                found = re.search(rb"(?:^|\0)%b=([^\0]+)" % BUS.encode(), (process / "environ").read_bytes())
                told.update([os.fsdecode(found[1])] if found else [])
        except OSError:  # it has just ended, or keeps its secrets
            continue
    yield from (address for address, _ in told.most_common())


def _answers(address):
    """Whether there is still someone at this address."""
    found = re.match("unix:(path|abstract)=([^,;]+)", address)
    if not found:
        return False
    with socket.socket(socket.AF_UNIX) as one:
        one.settimeout(1)
        try:
            one.connect(("\0" if found[1] == "abstract" else "") + unquote(found[2]))
        except OSError:
            return False
    return True


def folder(name, given=None):
    """The folder that a variable gives, in this environment or in another one."""
    given = os.environ if given is None else given
    if os.path.isabs(given.get(name, "")):
        return Path(given[name])
    if name == "HOME":
        return Path(_home())
    return folder("XDG_CONFIG_HOME" if name == "GH_CONFIG_DIR" else "HOME", given) / FOLDERS[name]


def _home():
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:  # an account that is not in the list
        return "/"


def moved(given):
    """The variables that a program with the environment ``given`` also needs to find what this one finds.

    None of them ever holds a token.
    """
    found = {name: os.environ[name] for name in FOLDERS if os.path.isabs(os.environ.get(name, ""))}
    if _same(folder("HOME"), _home()):
        found.pop("HOME", None)
    path, program = given.get("PATH") or PATH_OF_CRON, shutil.which("gh")
    if program and not find_program("gh", path):
        found["PATH"] = f"{os.path.dirname(program)}{os.pathsep}{path}"
    return found


def different(given):
    """The variables because of which a program with this environment does not use the same folders as this one.

    That of the cache does not matter: what is there can be found again.
    """
    return [
        name
        for name in FOLDERS
        if given.get(name) != os.environ.get(name)
        and name != "XDG_CACHE_HOME"
        and not _same(folder(name), folder(name, given))
    ]


def _same(one, other):
    return os.path.realpath(one) == os.path.realpath(other)


def find_program(name, path=None):
    """The full path of a program, also where a timer would not look."""
    places = [str(Path(place).expanduser()) for place in PLACES]
    return shutil.which(name, path=path) or shutil.which(name, path=os.pathsep.join(places))
