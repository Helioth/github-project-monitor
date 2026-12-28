"""The daily collection: a systemd timer of the user, or else a line in the crontab of the user."""

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import NAME, config

PROGRAM = "collector.py"
UNIT = "github-project-monitor"  # the same name as in version 2.0, whose timer is thus replaced
MARK = f"# {UNIT}"
DEFAULT_TIME = "09:00"
SYSTEMD, CRON, NOTHING = "systemd", "cron", ""


class Impossible(Exception):
    """The reason, in plain words."""


@dataclass(frozen=True)
class State:
    mechanism: str  # what this computer offers: SYSTEMD, CRON or NOTHING
    time: str  # HH:MM, or empty if there is no daily collection
    program: str = ""  # the file that it starts, which may be that of another copy of the program

    @property
    def broken(self):
        """The copy of the program that it starts was moved or deleted."""
        return bool(self.time) and not os.path.exists(self.program)

    @property
    def foreign(self):
        """It is the daily collection of another copy, which works."""
        return bool(self.time) and not self.broken and not config.is_ours(self.program)

    def next(self, now=None):
        """The next daily collection, in local time."""
        now = now or datetime.now()
        hour, minute = map(int, self.time.split(":"))
        today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return today if today > now else today + timedelta(days=1)


def _run(*command, text=None):
    try:
        return subprocess.run(
            command, input=text, capture_output=True, text=True, timeout=20, env={**os.environ, "LC_ALL": "C"}
        )
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(command, 1, "", str(error))


def _units():
    base = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(base) if os.path.isabs(base) else Path.home() / ".config") / "systemd" / "user"


def mechanism():
    if shutil.which("systemctl") and _run("systemctl", "--user", "show-environment").returncode == 0:
        return SYSTEMD
    return CRON if shutil.which("crontab") and _cron_is_running() else NOTHING


def _cron_is_running():
    names = {"cron", "crond", "cronie", "fcron", "busybox"}
    for file in Path("/proc").glob("[0-9]*/comm"):
        try:
            if file.read_text().strip() in names:
                return True
        except OSError:
            continue
    return False


def state():
    kind = mechanism()
    if kind == SYSTEMD and _run("systemctl", "--user", "is-enabled", f"{UNIT}.timer").returncode == 0:
        timer = _run("systemctl", "--user", "cat", f"{UNIT}.timer").stdout
        found = re.search(r"^OnCalendar=.*?(\d\d:\d\d)", timer, re.M)
        command = re.search(r"^ExecStart=(.*)$", _read(_units() / f"{UNIT}.service"), re.M)
        command = command[1].replace("%%", "%").replace("$$", "$") if command else ""
        return State(kind, found[1] if found else DEFAULT_TIME, config.program_in(command, PROGRAM))
    if kind == CRON:
        for line in _crontab():
            found = re.match(rf"(\d+) (\d+) \* \* \* (.*) {MARK}$", line)
            if found:
                program = config.program_in(found[3].replace("\\%", "%"), PROGRAM)
                return State(kind, f"{int(found[2]):02}:{int(found[1]):02}", program)
    return State(kind, "")


def _read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _command():
    return [sys.executable, str(config.PROGRAM / PROGRAM), "--once"]


def enable(time=DEFAULT_TIME):
    """Collects every day at this local time."""
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise Impossible(f"“{time}” is not a time such as {DEFAULT_TIME}.")
    kind = mechanism()
    if kind == SYSTEMD:
        _enable_systemd(time)
    elif kind == CRON:
        _enable_cron(time)
    else:
        raise Impossible(
            "This computer has neither systemd nor cron: the figures are collected when the window is open."
        )


def disable():
    if (_units() / f"{UNIT}.timer").exists():
        _run("systemctl", "--user", "disable", "--now", f"{UNIT}.timer")
        for kind in ("timer", "service"):
            (_units() / f"{UNIT}.{kind}").unlink(missing_ok=True)
        _run("systemctl", "--user", "daemon-reload")
    if shutil.which("crontab") and any(line.endswith(MARK) for line in _crontab()):
        _write_crontab([])


def renew(replace=False, time=""):
    """Writes the daily collection again if it is that of this copy, or of one that is not there any more.

    With a time, begins it if there is none. That of another copy is only changed with ``replace``.
    Returns the State that was found.
    """
    found = state()
    if (found.time or time) and (replace or not found.foreign):
        enable(found.time or time)
    return found


def remove():
    """Stops the daily collection, unless it is that of another copy. Returns the State that was found."""
    found = state()
    if not found.foreign:
        disable()
    return found


def _enable_systemd(time):
    # systemd reads % and $ in its own way
    words = [
        word.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") for word in _command()
    ]
    command = " ".join(f'"{word}"' for word in words)
    config.write(
        _units() / f"{UNIT}.service",
        f"[Unit]\nDescription=Collection of {NAME}\n\n[Service]\nType=oneshot\nExecStart={command}\n",
    )
    config.write(
        _units() / f"{UNIT}.timer",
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


def _enable_cron(time):
    hour, minute = time.split(":")
    # cron reads \% as %, that of BusyBox leaves it to the shell, which does the same if it is not between quotes
    command = " ".join("\\%".join(map(shlex.quote, word.split("%"))) for word in _command())
    _write_crontab([f"{int(minute)} {int(hour)} * * * {command} {MARK}"])


def _write_crontab(ours):
    """Replaces our line and keeps all the others."""
    lines = [line for line in _crontab() if not line.endswith(MARK)] + ours
    done = _run("crontab", "-", text="".join(f"{line}\n" for line in lines))
    if done.returncode:
        raise Impossible(f"cron refused the daily collection: {done.stderr.strip()}")
