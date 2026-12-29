"""The local clones: where they are, in what state, and their update. Never asks a question."""

import contextlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import config, words

DEPTH = 5  # folders below the chosen one
SKIPPED = {"node_modules", "Trash", "snap", "venv", ".venv", ".cache", "__pycache__"}  # what programs put there
MAIN_REMOTE = "origin"
QUIET = {
    "LC_ALL": "C",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "/bin/false",
    "SSH_ASKPASS": "/bin/false",
    "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
}


# ---------------------------------------------------------------------------- where they are


def find(folders):
    """{owner/name in lower case: its clones, the best first}, without starting Git."""
    found = {}
    hosts = _github_hosts()
    for number, folder in enumerate(folders or [Path.home()]):
        folder = Path(folder).expanduser()
        for depth, path in _repositories(folder):
            hidden = any(part.startswith(".") for part in Path(path).relative_to(folder).parts)
            for remote, address in _remotes(path):
                name = repository_name(address, hosts)
                if name:
                    rank = remote != MAIN_REMOTE, hidden, depth, number, str(path)
                    found.setdefault(name.lower(), []).append(rank)
    return {name: list(dict.fromkeys(rank[-1] for rank in sorted(ranks))) for name, ranks in found.items()}


def is_there(folder):
    """Whether a folder is a clone, of anything."""
    return os.path.exists(os.path.join(folder, ".git"))


def why_not(folder, names):
    """Why a folder is not a clone of a repository, which has these names. Nothing if it is one."""
    if not is_there(folder):
        return "It is not a clone: there is no “.git” in it."
    hosts = _github_hosts()
    others = [repository_name(address, hosts) or address for _, address in _remotes(folder)]
    if any(other.lower() == name.lower() for other in others for name in names):
        return ""
    return f"It is a clone of {words.names(others)}." if others else "This clone does not say where it comes from."


def _repositories(folder, depth=0):
    """Every repository below a folder. Those inside another one are copies or parts of it."""
    try:
        entries = [entry for entry in os.scandir(folder) if entry.name == ".git" or entry.is_dir(follow_symlinks=False)]
    except OSError:
        return
    if any(entry.name == ".git" for entry in entries):
        yield depth, folder
    elif depth < DEPTH:
        for entry in entries:
            if entry.name not in SKIPPED:
                yield from _repositories(entry.path, depth + 1)


def _remotes(path):
    """The (name, address) of each remote, read from the configuration of the clone."""
    try:
        git = Path(path) / ".git"
        if git.is_file():  # a worktree keeps its configuration in the main clone
            git = Path(path) / git.read_text().partition("gitdir:")[2].strip()
            common = git / "commondir"
            git = git / common.read_text().strip() if common.exists() else git
        text = (git / "config").read_text(errors="replace")
    except OSError:
        return []
    remotes, name = [], None
    for line in text.splitlines():
        section = re.match(r"\s*\[(.*)\]", line)
        address = re.match(r"\s*url\s*=\s*(\S+)", line)
        if section:
            quoted = re.fullmatch(r'remote "(.+)"', section[1])
            name = quoted[1] if quoted else None
        elif address and name:
            remotes.append((name, address[1].strip('"')))
    return remotes


def repository_name(address, hosts=("github.com",)):
    """The owner/name of a repository of GitHub, or None if the address leads elsewhere."""
    found = re.fullmatch(
        r"(?:[a-z+]+://)?(?:[^@/]+@)?(?P<host>[^/:]+)(?::\d+(?=/))?[:/]+(?P<name>[^/]+/[^/]+?)(?:\.git)?/*",
        address,
        re.IGNORECASE,
    )
    return found["name"] if found and found["host"].lower() in hosts else None


def _github_hosts():
    """github.com, and the other names given to it in the configuration of SSH."""
    hosts, names = {"github.com", "www.github.com", "ssh.github.com"}, []
    try:
        lines = (Path.home() / ".ssh" / "config").read_text(errors="replace").splitlines()
    except OSError:
        return hosts
    for line in lines:
        word, _, rest = line.strip().replace("=", " ", 1).partition(" ")
        if word.lower() == "host":
            names = rest.lower().split()
        elif word.lower() == "hostname" and rest.strip().lower() in ("github.com", "ssh.github.com"):
            hosts.update(names)
    return hosts


def _cache():
    return config.cache_folder() / "clones.json"


def remember(found):
    with contextlib.suppress(OSError):  # it only makes the next start faster
        config.write(_cache(), json.dumps(found, indent=1))


def remembered():
    """The clones of the last search that are still there."""
    kept = {}
    for name, paths in config.read_json(_cache()).items():
        paths = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
        present = [path for path in paths if is_there(path)]
        if present:
            kept[name] = present
    return kept


# ---------------------------------------------------------------------------- in what state


@dataclass(frozen=True)
class State:
    text: str
    can_pull: bool = False


def _git(path, *arguments, timeout=20):
    try:
        return subprocess.run(
            # fsmonitor is a command that a clone can bring with it
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(path), *arguments],
            env={**os.environ, **QUIET}, stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )  # fmt: skip
    except FileNotFoundError:
        return subprocess.CompletedProcess(arguments, 1, "", "Git is not installed.")
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(arguments, 1, "", str(error))


def state(path, branch="", head=""):
    """The state of a clone, without the network.

    ``branch`` and ``head`` are the default branch and its last commit on GitHub at the last collection.
    """
    done = _git(path, "status", "--porcelain=v2", "--branch")
    if done.returncode:
        return State(f"Git cannot read it: {done.stderr.strip()}")
    facts = dict(line[2:].split(" ", 1) for line in done.stdout.splitlines() if line.startswith("# "))
    lines = [line for line in done.stdout.splitlines() if not line.startswith("#")]
    untracked = sum(line.startswith("?") for line in lines)
    changes = len(lines) - untracked
    upstream = facts.get("branch.upstream", "")
    ahead, behind = (abs(int(number)) for number in facts.get("branch.ab", "+0 -0").split())
    newer = (
        bool(head)
        and upstream.partition("/")[2] == branch
        and _git(path, "cat-file", "-e", f"{head}^{{commit}}").returncode != 0
    )
    parts = []
    if ahead:
        parts.append(f"{_plural(ahead, 'commit')} not pushed")
    if newer:
        parts.append("new commits on GitHub")
    elif behind:
        parts.append(f"{_plural(behind, 'commit')} behind GitHub")
    if changes:
        parts.append(_plural(changes, "uncommitted change"))
    if untracked:  # Git refuses to pull if one of them is in the way, and changes nothing then
        parts.append(_plural(untracked, "untracked file"))
    if not upstream:
        parts.append(f"the branch {facts.get('branch.head', '?')} does not follow GitHub")
    return State(" · ".join(parts) or "up to date", can_pull=bool(newer or behind) and not ahead and not changes)


def pull(path):
    """Brings the new commits, only if nothing has to be merged. Returns what went wrong."""
    for arguments in (("fetch", "--quiet"), ("merge", "--ff-only", "--quiet", "@{upstream}")):
        done = _git(path, *arguments, timeout=120)
        if done.returncode:
            return f"{done.stderr.strip() or 'Git refused.'}\n\nNothing was changed."
    return ""


def _plural(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"
