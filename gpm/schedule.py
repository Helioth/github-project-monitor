"""The daily collection: a systemd timer of the user, or else a line in the crontab of the user.

It does not have the environment of the window. The folders that were moved with a variable are thus written in it.
"""

import functools
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import NAME, config, environment, words

PROGRAM = "collector.py"
UNIT = "github-project-monitor"  # the same name as in the old version, whose timer is thus replaced
MARK = f"# {UNIT}"
FOR_EVERYONE = "/etc/environment"  # variables that every session has, and cron too
DEFAULT_TIME = "09:00"
SYSTEMD, CRON, NOTHING = "systemd", "cron", ""
CHANGE = threading.RLock()


class Impossible(Exception):
    """The reason, in plain words."""


@dataclass(frozen=True)
class State:
    mechanism: str  # what this computer offers: SYSTEMD, CRON or NOTHING
    time: str  # HH:MM, or empty if there is no daily collection
    program: str = ""  # the file that it starts, which may be that of another copy of the program
    # The variables that it has anyway, from systemd, from cron or from the user, and those that are in its command
    base: dict = field(default_factory=dict, compare=False, repr=False)
    written: dict = field(default_factory=dict, compare=False, repr=False)
    unread: bool = False  # it also has those of a file of the user, which this program does not read

    @property
    def broken(self):
        """The copy of the program that it starts was moved or deleted."""
        return bool(self.time) and not os.path.exists(self.program)

    @property
    def foreign(self):
        """It is the daily collection of another copy, which works."""
        return bool(self.time) and not self.broken and not config.is_ours(self.program)

    @property
    def given(self):
        """Its environment."""
        return {**self.base, **self.written}

    @property
    def elsewhere(self):
        """That it does not use the folders of this program, which thus does not see its figures. Or nothing."""
        names = environment.different(self.given) if self.time and not self.foreign else []
        names = [name for name in names if name != "XDG_CACHE_HOME"]  # what is there can be found again
        if not names:
            return ""
        text = f"The daily collection uses other folders ({words.names(names)})"
        history = config.data_folder(self.given)
        return f"{text}." if history == config.data_folder() else f"{text}: its history is in {words.path(history)}."

    def next(self, now=None):
        """The next daily collection, in local time."""
        now = now or datetime.now()
        hour, minute = map(int, self.time.split(":"))
        today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return today if today > now else today + timedelta(days=1)


def _alone(action):
    """A change has several steps: what another thread would read in the middle of it would be wrong."""

    @functools.wraps(action)
    def alone(*values, **named):
        with CHANGE:
            return action(*values, **named)

    return alone


def _run(*command, text=None):
    try:
        return subprocess.run(
            command, input=text, capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=20,
            env={**os.environ, "LC_ALL": "C"},
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(command, 1, "", str(error))


def manager():
    """The environment that systemd gives to the programs of the user, or None if there is no systemd."""
    if not shutil.which("systemctl"):
        return None
    shown = _run("systemctl", "--user", "show-environment")
    return None if shown.returncode else _variables(shown.stdout.splitlines())


def _variables(lines):
    """Those of lines such as NAME=value: systemd tells its own so, and the crontab and /etc/environment have some."""
    found = (re.match(r"\s*(?:export\s+)?(\w+)\s*=\s*(.*?)\s*$", line) for line in lines)
    return {one[1]: _value(one[2]) for one in found if one}


def _value(text):
    if text.startswith("$'"):  # so does systemd write a space or another special character
        return re.sub(r"\\(.)", r"\1", text[2:-1])
    return text[1:-1] if re.fullmatch("([\"']).*\\1", text) else text


def _units():
    """Where systemd looks for the units of the user: seldom where XDG_CONFIG_HOME says, which is not known so early.

    Never in another home than that of this program.
    """
    told = _run("systemctl", "--user", "show", "--property=UnitPath", "--value").stdout.strip()
    usual = environment.folder("HOME") / ".config" / "systemd" / "user"
    for folder in (environment.folder("XDG_CONFIG_HOME") / "systemd" / "user", usual):
        if not told or any(environment.same(folder, place) for place in re.split(" (?=/)", told)):
            return folder
    raise Impossible(f"systemd does not look in {usual}: its variable HOME or XDG_CONFIG_HOME is another one.")


def _cron_is_running():
    names = {"cron", "crond", "cronie", "fcron", "busybox"}
    for file in Path("/proc").glob("[0-9]*/comm"):
        try:
            if file.read_text().strip() in names:
                return True
        except OSError:
            continue
    return False


@_alone
def state():
    base = manager()
    if base is not None:
        if _run("systemctl", "--user", "is-enabled", f"{UNIT}.timer").returncode:
            return State(SYSTEMD, "", base=base)
        # With what the user may have added to them
        timer, service = (_run("systemctl", "--user", "cat", f"{UNIT}.{part}").stdout for part in ("timer", "service"))
        if not timer:  # another program has just removed it
            return State(SYSTEMD, "", base=base)
        times = re.findall(r"^OnCalendar=.*?(\d\d:\d\d)", timer, re.M)  # what the user has added comes last
        command = re.search(r"^ExecStart=(.*)$", service, re.M)
        command = command[1].replace("%%", "%").replace("$$", "$") if command else ""
        program, unread = config.program_in(command, PROGRAM), "\nEnvironmentFile=" in service
        for line in re.findall(r"^Environment=(.*)$", service, re.M):
            base.update(_pairs(line.replace("%%", "%")))
        return State(SYSTEMD, times[-1] if times else DEFAULT_TIME, program, base, _pairs(command), unread)
    if not shutil.which("crontab") or not _cron_is_running():
        return State(NOTHING, "")
    # Most distributions give these to cron too, but BusyBox does not, and does not read those of the crontab either
    program = os.path.basename(os.path.realpath(shutil.which("crontab")))
    others = _variables if program not in ("busybox", "bbsuid") else lambda _: {}
    base = others(_read(FOR_EVERYONE).splitlines())
    for line in _crontab():
        found = re.match(rf"(\d+) (\d+) \* \* \* (.*) {MARK}$", line)
        if found:
            command = found[3].replace("\\%", "%")
            time, program = f"{int(found[2]):02}:{int(found[1]):02}", config.program_in(command, PROGRAM)
            return State(CRON, time, program, base, _pairs(command))
        base.update(others([line]))
    return State(CRON, "", base=base)


def _pairs(text):
    """The variables that are given in a command, or in a line of systemd."""
    try:
        return dict(word.split("=", 1) for word in shlex.split(text) if re.match(r"\w+=", word))
    except ValueError:
        return {}


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _command(given):
    """What is started. Only these variables are ever written, wherever they come from: another one may be a secret."""
    pairs = [f"{name}={given[name]}" for name in (*environment.FOLDERS, "PATH") if name in given]
    words = [*(["/usr/bin/env", *pairs] if pairs else []), sys.executable, str(config.PROGRAM / PROGRAM), "--once"]
    if any("\n" in word for word in words):
        raise Impossible("A folder with a line break in its name cannot be used by the daily collection.")
    return words


def is_time(text):
    return bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text))


def usual_time(settings):
    """The one that was chosen last, also if the daily collection was switched off since."""
    return settings["daily_time"] if is_time(settings["daily_time"]) else DEFAULT_TIME


@_alone
def enable(time=DEFAULT_TIME, keep=False):
    """Collects every day at this local time, in the folders of this program.

    With ``keep``, the daily collection that is already there keeps those that are written in it.
    """
    if not is_time(time):
        raise Impossible(f"“{time}” is not a time such as {DEFAULT_TIME}.")
    found = state()
    command = _command({**environment.moved({}), **found.written} if keep else environment.moved(found.base))
    if found.mechanism == SYSTEMD:
        _enable_systemd(time, command)
        if state().time != time:
            raise Impossible(f"Another file gives its time. This tells which one: systemctl --user cat {UNIT}.timer")
    elif found.mechanism == CRON:
        _enable_cron(time, command)
    else:
        raise Impossible(
            "This computer has neither systemd nor cron: the figures are collected when the window is open."
        )


@_alone
def disable():
    units = _units()
    if (units / f"{UNIT}.timer").exists():
        _run("systemctl", "--user", "disable", "--now", f"{UNIT}.timer")
        for kind in ("timer", "service"):
            (units / f"{UNIT}.{kind}").unlink(missing_ok=True)
        _run("systemctl", "--user", "daemon-reload")
    if shutil.which("crontab") and any(line.endswith(MARK) for line in _crontab()):
        _write_crontab([])


@_alone
def renew(replace=False, time="", keep=False):
    """Writes the daily collection again if it is that of this copy, or of one that is not there any more.

    With a time, begins it if there is none. That of another copy is only changed with ``replace``. See ``enable()``
    for ``keep``.
    Returns the State that was found.
    """
    found = state()
    if (found.time or time) and (replace or not found.foreign):
        enable(found.time or time, keep)
    return found


@_alone
def remove():
    """Stops the daily collection, unless it is that of another copy. Returns the State that was found."""
    found = state()
    if not found.foreign:
        disable()
    return found


def _enable_systemd(time, command):
    def quoted(word):  # systemd reads some characters in its own way
        return '"' + word.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'

    units = _units()
    start = " ".join(quoted(word).replace("$", "$$") for word in command)
    config.write(
        units / f"{UNIT}.service",
        f"[Unit]\nDescription=Collection of {NAME}\n\n[Service]\nType=oneshot\nExecStart={start}\n",
    )
    config.write(
        units / f"{UNIT}.timer",
        f"[Unit]\nDescription=Daily collection of {NAME}\n\n"
        f"[Timer]\nOnCalendar=*-*-* {time}:00\nRandomizedDelaySec=5min\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n",
    )
    for action in (["daemon-reload"], ["enable", f"{UNIT}.timer"], ["restart", f"{UNIT}.timer"]):
        done = _run("systemctl", "--user", *action)
        if done.returncode:
            raise Impossible(f"systemd refused the daily collection: {done.stderr.strip()}")


def _crontab():
    done = _run("crontab", "-l")
    if done.returncode == 0:
        return done.stdout.splitlines()
    if re.search("no crontab|no such file", done.stderr, re.I):
        return []
    raise Impossible(f"cron did not show your tasks: {done.stderr.strip()}")  # writing would lose them


def _enable_cron(time, command):
    hour, minute = time.split(":")
    # cron reads \% as %, that of BusyBox leaves it to the shell, which does the same if it is not between quotes
    line = " ".join("\\%".join(map(shlex.quote, word.split("%"))) for word in command)
    _write_crontab([f"{int(minute)} {int(hour)} * * * {line} {MARK}"])


def _write_crontab(ours):
    """Replaces our line and keeps all the others, in the same order: a variable is for the lines after it."""
    lines = _crontab()
    place = next((number for number, line in enumerate(lines) if line.endswith(MARK)), len(lines))
    lines = lines[:place] + ours + [line for line in lines[place:] if not line.endswith(MARK)]
    done = _run("crontab", "-", text="".join(f"{line}\n" for line in lines))
    if done.returncode:
        raise Impossible(f"cron refused the daily collection: {done.stderr.strip()}")
