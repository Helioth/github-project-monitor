"""The daily collection: a systemd timer of the user, or else a line in the crontab of the user.

It does not have the environment of the window. The folders that were moved with a variable are thus written in it.
"""

import itertools
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import NAME, config, environment, words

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
    # The variables that systemd or cron would give it anyway, and those that are written in it
    base: dict = field(default_factory=dict, compare=False, repr=False)
    written: dict = field(default_factory=dict, compare=False, repr=False)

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


def _run(*command, text=None):
    try:
        return subprocess.run(
            command, input=text, capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=20,
            env={**os.environ, "LC_ALL": "C"},
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(command, 1, "", str(error))


def _manager():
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
    """Where systemd looks for the units of the user: seldom where XDG_CONFIG_HOME says, which is not known so early."""
    places = f" {_run('systemctl', '--user', 'show', '--property=UnitPath', '--value').stdout.strip()} "
    folders = [
        folder / "systemd" / "user"
        for folder in (environment.folder("XDG_CONFIG_HOME"), environment.folder("HOME") / ".config")
    ]
    return next((folder for folder in folders if f" {folder} " in places), folders[0])


def mechanism():
    if _manager() is not None:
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
    kind, base = mechanism(), {}
    if kind == SYSTEMD:
        base = _manager() or {}
        if _run("systemctl", "--user", "is-enabled", f"{UNIT}.timer").returncode:
            return State(kind, "", base=base)
        # With what the user may have added to them
        timer, service = (_run("systemctl", "--user", "cat", f"{UNIT}.{part}").stdout for part in ("timer", "service"))
        found = re.search(r"^OnCalendar=.*?(\d\d:\d\d)", timer, re.M)
        command = re.search(r"^ExecStart=(.*)$", service, re.M)
        command = command[1].replace("%%", "%").replace("$$", "$") if command else ""
        program = config.program_in(command, PROGRAM)
        return State(kind, found[1] if found else DEFAULT_TIME, program, base, _written_in_unit(service))
    if kind == CRON:
        # Most distributions give these to cron too, but BusyBox does not, and does not read those of the crontab either
        program = os.path.basename(os.path.realpath(shutil.which("crontab")))
        others = _variables if program not in ("busybox", "bbsuid") else lambda _: {}
        base = others(_read("/etc/environment").splitlines())
        for line in _crontab():
            found = re.match(rf"(\d+) (\d+) \* \* \* (.*) {MARK}$", line)
            if found:
                command = found[3].replace("\\%", "%")
                time, program = f"{int(found[2]):02}:{int(found[1]):02}", config.program_in(command, PROGRAM)
                return State(kind, time, program, base, _written_in_line(command))
            base.update(others([line]))
    return State(kind, "", base=base)


def _written_in_unit(service):
    lines = re.findall(r"^Environment=(.*)$", service, re.M)
    return _pairs(word.replace("%%", "%") for line in lines for word in _words(line))


def _written_in_line(command):
    return _pairs(_words(command)[1:]) if command.startswith("env ") else {}


def _pairs(found):
    """The variables at the start of a list of words."""
    return dict(word.split("=", 1) for word in itertools.takewhile(lambda word: re.match(r"\w+=", word), found))


def _words(text):
    try:
        return shlex.split(text)
    except ValueError:
        return []


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _command():
    return [sys.executable, str(config.PROGRAM / PROGRAM), "--once"]


def enable(time=DEFAULT_TIME, keep=False):
    """Collects every day at this local time, in the folders of this program.

    With ``keep``, the daily collection that is already there keeps the folders that are written in it.
    """
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise Impossible(f"“{time}” is not a time such as {DEFAULT_TIME}.")
    found = state()
    kept = {**environment.moved(found.base), **(found.written if keep else {})}
    pairs = [f"{name}={value}" for name, value in kept.items()]
    if any("\n" in word for word in pairs + _command()):
        raise Impossible("A folder with a line break in its name cannot be used by the daily collection.")
    if found.mechanism == SYSTEMD:
        _enable_systemd(time, pairs)
    elif found.mechanism == CRON:
        _enable_cron(time, pairs)
    else:
        raise Impossible(
            "This computer has neither systemd nor cron: the figures are collected when the window is open."
        )


def disable():
    units = _units()
    if (units / f"{UNIT}.timer").exists():
        _run("systemctl", "--user", "disable", "--now", f"{UNIT}.timer")
        for kind in ("timer", "service"):
            (units / f"{UNIT}.{kind}").unlink(missing_ok=True)
        _run("systemctl", "--user", "daemon-reload")
    if shutil.which("crontab") and any(line.endswith(MARK) for line in _crontab()):
        _write_crontab([])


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


def remove():
    """Stops the daily collection, unless it is that of another copy. Returns the State that was found."""
    found = state()
    if not found.foreign:
        disable()
    return found


def _enable_systemd(time, pairs):
    def quoted(word):  # systemd reads some characters in its own way
        return '"' + word.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'

    units = _units()
    variables = "".join(f"Environment={quoted(pair)}\n" for pair in pairs)
    command = " ".join(quoted(word).replace("$", "$$") for word in _command())
    config.write(
        units / f"{UNIT}.service",
        f"[Unit]\nDescription=Collection of {NAME}\n\n[Service]\nType=oneshot\n{variables}ExecStart={command}\n",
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


def _enable_cron(time, pairs):
    hour, minute = time.split(":")
    line = [*(["env", *pairs] if pairs else []), *_command()]
    # cron reads \% as %, that of BusyBox leaves it to the shell, which does the same if it is not between quotes
    command = " ".join("\\%".join(map(shlex.quote, word.split("%"))) for word in line)
    _write_crontab([f"{int(minute)} {int(hour)} * * * {command} {MARK}"])


def _write_crontab(ours):
    """Replaces our line and keeps all the others."""
    lines = [line for line in _crontab() if not line.endswith(MARK)] + ours
    done = _run("crontab", "-", text="".join(f"{line}\n" for line in lines))
    if done.returncode:
        raise Impossible(f"cron refused the daily collection: {done.stderr.strip()}")
