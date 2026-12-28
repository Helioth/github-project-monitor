"""The sign-in to GitHub: GitHub CLI first, then an environment variable, then the desktop keyring.

A token is only held in memory. This program never writes it to a file.
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

VARIABLES = "GH_TOKEN", "GITHUB_TOKEN"
# A timer does not have the PATH of a terminal
PLACES = "~/.local/bin", "/usr/local/bin", "/usr/bin", "/bin", "/snap/bin", "/home/linuxbrew/.linuxbrew/bin"
LABEL = "GitHub token of GitHub Project Monitor"
NO_KEYRING = "This desktop has no keyring that the program can use. Sign in with “gh auth login” instead."


class NoKeyring(Exception):
    """The reason, in plain words."""


@dataclass(frozen=True)
class SignIn:
    token: str
    origin: str  # where it comes from, for the user

    def __repr__(self):
        return f"SignIn(from {self.origin})"  # a token never ends up in a message


def find_program(name):
    """The full path of a program, also where a timer would not look."""
    places = [str(Path(place).expanduser()) for place in PLACES]
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(places))


def find():
    """The present sign-in, or None."""
    token = _from_github_cli()
    if token:
        return SignIn(token, "GitHub CLI")
    for name in VARIABLES:
        if os.environ.get(name):
            return SignIn(os.environ[name].strip(), f"the variable {name}")
    token = from_keyring()
    return SignIn(token, "the desktop keyring") if token else None


def _from_github_cli():
    program = find_program("gh")
    if not program:
        return None
    asked = _run(program, "auth", "token", "--hostname", "github.com")
    if asked.returncode == 0:
        return asked.stdout.strip()
    # Before version 2.17, still in Ubuntu 22.04
    shown = _run(program, "auth", "status", "--hostname", "github.com", "--show-token")
    found = re.search(r"Token: (\w+)", shown.stdout + shown.stderr)
    return found[1] if found else None


def _run(*command):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return subprocess.CompletedProcess(command, 1, "", "")


# ---------------------------------------------------------------------------- keyring, optional


def _keyring():
    try:
        import gi

        gi.require_version("Secret", "1")
        from gi.repository import Secret
    except (ImportError, ValueError):
        raise NoKeyring(NO_KEYRING) from None
    schema = Secret.Schema.new(
        "io.github.helioth.GitHubProjectMonitor", Secret.SchemaFlags.NONE, {"host": Secret.SchemaAttributeType.STRING}
    )
    return Secret, schema, {"host": "github.com"}


def from_keyring():
    try:
        secret, schema, attributes = _keyring()
        return secret.password_lookup_sync(schema, attributes, None)
    except Exception:  # NoKeyring, or an error of the desktop, whose type is known only with GLib
        return None


def keep_in_keyring(token):
    """Stores a token, or removes the stored one if it is empty."""
    secret, schema, attributes = _keyring()
    try:
        if token:
            secret.password_store_sync(schema, attributes, secret.COLLECTION_DEFAULT, LABEL, token, None)
        else:
            secret.password_clear_sync(schema, attributes, None)
    except Exception:
        raise NoKeyring(NO_KEYRING) from None
