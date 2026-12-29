"""Update of the program from GitHub, with Git. Nothing here depends on the window."""

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass

from . import ID, config, environment
from .clones import QUIET

ROOT = config.PROGRAM
WINDOW = "github_project_monitor.py"
DESKTOP_ENTRY = f"{ID}.desktop"
OLD_ENTRY = "github-project-monitor.desktop"
NOTHING_CHANGED = "Nothing was changed."


@dataclass(frozen=True)
class Outcome:
    title: str
    detail: str
    notes: str = ""  # what the new version brings
    action: str = ""  # what may follow: "install" or "restart"


class Impossible(Exception):
    """The reason, in plain words."""


def fingerprint(root):
    """Of the program on the disk. Taken at the start, it is that of the running program."""
    digest = hashlib.sha256()
    for path in [*sorted((root / "gpm").glob("*.py")), *sorted(root.glob("*.py"))]:
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


RUNNING = fingerprint(ROOT)


def _version(source):
    found = re.search(r'^VERSION = "([^"]+)"', source, re.MULTILINE)
    return found[1] if found else "unknown"


def _installed_version(root):
    return _version((root / "gpm" / "__init__.py").read_text(encoding="utf-8"))


def _git(root, *arguments, timeout=20):
    """What the command prints, or None if it fails."""
    done = _run(root, *arguments, timeout=timeout)
    return None if done.returncode else done.stdout.strip()


def _run(root, *arguments, timeout):
    try:
        return subprocess.run(
            ["git", "-C", str(root), *arguments],
            env={**os.environ, **QUIET},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        raise Impossible("Git is missing. Install it with the software manager of your distribution.") from None
    except subprocess.TimeoutExpired:
        raise Impossible("GitHub does not answer. Try again later.") from None


def _published(root):
    """The branch to follow: the same one on GitHub, or else the main one."""
    branch = _git(root, "branch", "--show-current")
    for name in (branch, "HEAD"):
        if name and _git(root, "rev-parse", "--verify", "--quiet", f"origin/{name}^{{commit}}"):
            return f"origin/{name}"
    raise Impossible("The published version was not found on GitHub.")


def readable(notes):
    """A part of the changelog without the signs of Markdown, each paragraph in one line."""
    notes = re.sub(r"(?<=\S)\n *(?=\S)(?![-*#]+ )", " ", notes)
    notes = re.sub(r"^#+ *(.*?) *#*$", r"\1", notes, flags=re.MULTILINE)
    notes = re.sub(r"^( *)[-*] +", r"\1• ", notes, flags=re.MULTILINE)
    notes = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", notes)
    return re.sub(r"(\*\*|`)(?=\S)(.+?)(?<=\S)\1", r"\2", notes)


def _notes(root, published):
    """The sections of the changelog that this copy does not have, or else the changes."""
    known = set(re.findall(r"^## .*$", (root / "CHANGELOG.md").read_text(encoding="utf-8"), re.M))
    text = _git(root, "show", f"{published}:CHANGELOG.md") or ""
    sections = re.split(r"^(?=## )", text, flags=re.M)[1:]
    new = [section.rstrip() for section in sections if section.splitlines()[0] not in known]
    changes = "\n\n".join(new) or _git(root, "log", "--format=- %s", "-n", "20", f"HEAD..{published}") or ""
    return readable(changes)


def _names(paths, shown=4):
    more = f" and {len(paths) - shown} more" if len(paths) > shown else ""
    return ", ".join(paths[:shown]) + more


def check(root=None, running=None):
    """Compares this copy with GitHub. Installs nothing."""
    root = root or ROOT
    try:
        return _check(root, running or RUNNING)
    except (Impossible, OSError) as error:
        return Outcome("Could not check for updates", f"{error}\n\n{NOTHING_CHANGED}")


def _check(root, running):
    if not (root / ".git").exists():
        raise Impossible(
            "This copy of the program was not obtained with “git clone”. "
            "Download the latest version from GitHub, or clone the program to receive its updates."
        )
    fetch = _run(root, "fetch", "--quiet", "--prune", "origin", timeout=90)
    if fetch.returncode:
        raise Impossible(f"GitHub could not be reached:\n{fetch.stderr.strip()}")
    published, installed = _published(root), _installed_version(root)
    if fingerprint(root) != running:
        return Outcome(
            "Restart the program",
            f"Version {installed} is on the disk, but this window was opened before it changed.",
            action="restart",
        )
    missing = _git(root, "rev-list", "--count", f"HEAD..{published}")
    unpublished = _git(root, "rev-list", "--count", f"{published}..HEAD")
    if missing is None or unpublished is None:
        raise Impossible("This copy could not be compared with GitHub.")
    if missing == "0":
        if unpublished != "0":
            return Outcome(
                "No update available",
                f"Your version ({installed}) is ahead of the one published on GitHub.",
            )
        return Outcome("No update available", f"You have the latest version ({installed}).")

    version = _version(_git(root, "show", f"{published}:gpm/__init__.py") or "")
    found = f"Version {version} is" if version != installed else f"Corrections of version {version} are"
    notes = _notes(root, published)
    if unpublished != "0":
        return Outcome(
            "Update available, but it cannot be installed",
            f"{found} on GitHub, but this copy also holds changes that are not there. "
            f"Merge them with Git, or clone the program again. {NOTHING_CHANGED}",
            notes,
        )
    status = _git(root, "status", "--porcelain", "--untracked-files=no") or ""
    changed = [line.split(maxsplit=1)[1] for line in status.splitlines()]
    if changed:
        return Outcome(
            "Update available, but it cannot be installed",
            f"{found} on GitHub, but files of the program were modified on this computer "
            f"({_names(changed)}). Undo these changes, then check again. {NOTHING_CHANGED}",
            notes,
        )
    return Outcome(
        "Update available",
        f"You have version {installed}. {found} on GitHub.",
        notes,
        "install",
    )


def install(root=None, running=None):
    """Installs the version found by “check”."""
    root = root or ROOT
    try:
        before = _installed_version(root)
        merge = _run(root, "merge", "--ff-only", "--quiet", _published(root), timeout=90)
        if merge.returncode:
            raise Impossible(f"Git refused the update:\n{merge.stderr.strip()}")
    except (Impossible, OSError) as error:
        return Outcome("The update was not installed", f"{error}\n\n{NOTHING_CHANGED}")
    # The new files are in place: a failure of the menu entry does not undo the update.
    after, menu = _installed_version(root), _renew_menu_entry(root)
    if fingerprint(root) == (running or RUNNING):
        return Outcome("Update installed", f"The program itself did not change: no restart needed.{menu}")
    change = f"Version {before} → {after}." if after != before else f"Version {after}, corrected."
    return Outcome(
        "Update installed",
        f"{change} It starts with the next launch. Your history and your settings are kept.{menu}",
        action="restart",
    )


def _entries(root):
    """The names of the menu entries that start this copy of the program, and not another one."""
    menu = environment.folder("XDG_DATA_HOME") / "applications"
    found = []
    for name in (DESKTOP_ENTRY, OLD_ENTRY):
        try:
            command = re.search(r"^Exec=(.*)$", (menu / name).read_text(encoding="utf-8", errors="replace"), re.M)
        except OSError:
            continue
        program = config.program_in(command[1], WINDOW) if command else ""
        if os.path.realpath(program) == os.path.realpath(root / WINDOW):
            found.append(name)
    return found


def replace_old_entry():
    """The menu entry of the old version has another name and does not know the new icon of the window."""
    if OLD_ENTRY in _entries(ROOT):
        _renew_menu_entry(ROOT)


def _renew_menu_entry(root):
    """Writes the menu entry again, if there is already one for this copy. Returns what went wrong."""
    if not _entries(root):
        return ""
    try:
        done = subprocess.run(
            ["sh", str(root / "install.sh")],
            stdin=subprocess.DEVNULL,  # so that it asks nothing
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return f"\n\nThe menu entry could not be renewed: {error}"
    return f"\n\nThe menu entry could not be renewed: {done.stderr.strip()}" if done.returncode else ""
