"""Where things are kept on the disk, and the settings."""

import copy
import json
import os
from pathlib import Path

FOLDER = "github-project-monitor"
PROGRAM = Path(__file__).resolve().parent.parent
HISTORY_OF_2_0 = PROGRAM / "data" / "github_monitor.sqlite3"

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
    "columns": ["views", "stars", "downloads"],
    "period": "30",
    "remind_daily": True,  # that nothing is collected while the window is closed
    "editor": "",  # the first one found
    "terminal": "",
    "editor_command": "",
    "terminal_command": "",
}


def _folder(variable, default):
    value = os.environ.get(variable, "")
    base = Path(value) if os.path.isabs(value) else Path.home() / default
    return base / FOLDER


def data_folder():
    return _folder("XDG_DATA_HOME", ".local/share")


def state_folder():
    return _folder("XDG_STATE_HOME", ".local/state")


def cache_folder():
    return _folder("XDG_CACHE_HOME", ".cache")


def history_file():
    return data_folder() / "history.sqlite3"


def settings_file():
    return _folder("XDG_CONFIG_HOME", ".config") / "settings.json"


def make_folder(path):
    """The names of private repositories are nobody else's business."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def write(path, text):
    """Replaces a file in one go: an interruption leaves the old one or the new one."""
    make_folder(path.parent)
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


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
        if key in DEFAULTS and type(value) is type(DEFAULTS[key]):
            settings[key] = value
    return settings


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
