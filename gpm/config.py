"""Where things are kept on the disk, and the settings."""

import contextlib
import copy
import json
import os
import shlex
import shutil
from pathlib import Path

from . import environment

FOLDER = "github-project-monitor"
PROGRAM = Path(__file__).resolve().parent.parent
OLD_HISTORY = PROGRAM / "data" / "github_monitor.sqlite3"

DEFAULTS = {
    "ready": False,  # the first-run page was completed
    "accounts": {},  # {login: followed}; if absent, yours is followed and organisations are not
    "private": False,  # which repositories of these accounts are followed without being asked for
    "forks": False,
    "archived": False,
    "folders": [],  # where the local clones are; none is the home folder
    "clones": {},  # {repository: folder}, when there are several clones
    "notify": True,
    "notify_kinds": {"review": True, "assigned": True, "failed": True, "waiting": True},
    "theme": "system",
    "columns": ["views", "downloads", "stars"],
    "sort": "",  # by this column, or by “name”; after “-”, the largest first. None is the first figure
    "period": "30",
    "remind_daily": True,  # that nothing is collected while the window is closed
    "daily_time": "",  # the last one that was chosen, for when the daily collection is switched on again
    "refused": [],  # repositories whose traffic was given, then refused, and for which it was said
    "editor": "",  # the first one found
    "terminal": "",
    "editor_command": "",
    "terminal_command": "",
    "layout": {},  # size and place of the windows and of their parts, in pixels; what is absent is as usual
    "last": {},  # “repository”, “figure” and “unit” that were shown last, “tab” of the preferences, and folders
}
INSIDE = {
    "accounts": bool, "clones": str, "folders": str, "columns": str, "notify_kinds": bool, "refused": str,
    "layout": int, "last": str,
}  # fmt: skip
LARGEST = 100_000  # pixels: beyond, a number was not written by this program


def program_in(command, name):
    """The program that a command line starts: the file called ``name``, or else the first word."""
    try:
        words = shlex.split(command)
    except ValueError:
        return ""
    return next((word for word in words if word.endswith(f"/{name}")), words[0] if words else "")


def is_ours(path):
    """Whether a file is that of this copy of the program, and not of another one with a similar name."""
    return bool(path) and os.path.realpath(path) == str(PROGRAM / os.path.basename(path))


def data_folder(given=None):
    """Of this program, or of one with another environment."""
    return environment.folder("XDG_DATA_HOME", given) / FOLDER


def state_folder():
    return environment.folder("XDG_STATE_HOME") / FOLDER


def cache_folder():
    return environment.folder("XDG_CACHE_HOME") / FOLDER


def history_file():
    return data_folder() / "history.sqlite3"


def settings_file():
    return environment.folder("XDG_CONFIG_HOME") / FOLDER / "settings.json"


def make_folder(path):
    """The names of private repositories are nobody else's business."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


@contextlib.contextmanager
def workplace(folder):
    """An empty folder for files that are not ready yet. What an interruption left there is removed."""
    place = folder / "unfinished"
    shutil.rmtree(place, ignore_errors=True)
    make_folder(place)
    try:
        yield place
    finally:
        shutil.rmtree(place, ignore_errors=True)


def write(path, text):
    """Replaces a file in one go: an interruption leaves the old one or the new one."""
    make_folder(path.parent)
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except BaseException:  # the disk is full…
        temporary.unlink(missing_ok=True)
        raise


def read_json(path):
    """What a file of the program holds, or nothing if it is absent or damaged."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def load():
    """The settings. A value of the wrong kind is replaced by the default one."""
    settings = copy.deepcopy(DEFAULTS)
    for key, value in read_json(settings_file()).items():
        if key not in DEFAULTS or type(value) is not type(DEFAULTS[key]):
            continue
        if isinstance(value, dict):
            settings[key].update({name: item for name, item in value.items() if type(item) is INSIDE[key]})
        elif isinstance(value, list):
            settings[key] = [item for item in value if type(item) is INSIDE[key]]
        else:
            settings[key] = value
    settings["layout"] = {name: size for name, size in settings["layout"].items() if abs(size) < LARGEST}
    return settings


def set_aside_if_damaged():
    """Keeps a file of settings that cannot be read, before it is written again. Returns what to tell the user."""
    path = settings_file()
    try:
        if isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
            return ""
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        pass
    text = "The settings could not be read: those of the beginning are used."
    kept = path.with_name(f"{path.stem}-damaged{path.suffix}")
    try:
        os.replace(path, kept)
    except OSError:
        return text
    return f"{text} The file as it was is here: {kept}"


def save(settings):
    write(settings_file(), json.dumps(settings, indent=2, ensure_ascii=False) + "\n")


def is_followed(repository, settings, login):
    """Whether a repository is followed: your own choice first, then the rule of the preferences."""
    if repository["choice"] is not None:
        return bool(repository["choice"])
    owner = repository["name"].split("/")[0].lower()
    accounts = {name.lower(): followed for name, followed in settings["accounts"].items()}
    return (
        accounts.get(owner, owner == (login or "").lower())
        and (settings["private"] or not repository["private"])
        and (settings["forks"] or not repository["fork"])
        and (settings["archived"] or not repository["archived"])
    )
