"""The sign-in to GitHub: an environment variable first, as for GitHub CLI, then GitHub CLI, then the desktop keyring.

A token is only held in memory. This program never writes it to a file.
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

VARIABLES = "GH_TOKEN", "GITHUB_TOKEN"
GITHUB_CLI = "GitHub CLI"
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

    @property
    def variable(self):
        return next((name for name in VARIABLES if self.origin.endswith(f" {name}")), "")

    # What to do depends on where the token comes from: GitHub CLI only changes its own, and refuses to do anything
    # as long as there is a variable

    def with_github_cli(self):
        """How to use the sign-in of GitHub CLI instead of a token."""
        before = f"remove the variable {self.variable}, then " if self.variable else ""
        return f"{before}sign in with “gh auth login”"

    def to_allow(self, scope):
        """How to give one more right to a classic token."""
        if self.origin == GITHUB_CLI:
            return f"To allow it: gh auth refresh --scopes {scope}"
        token = "a token with the rights “repo” and “read:org”"
        if self.variable:
            return f"To allow it, put {token} in the variable {self.variable}, or {self.with_github_cli()}."
        return (
            f"To allow it, {self.with_github_cli()}, or remove this token in Preferences › Account and paste {token}."
        )

    def after_refusal(self):
        """What to do when GitHub does not know this token any more."""
        if self.variable:
            return f"Put another token in {self.origin}, or remove it: nothing else is used as long as it is there."
        return "Sign in again."


def find_program(name):
    """The full path of a program, also where a timer would not look."""
    places = [str(Path(place).expanduser()) for place in PLACES]
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(places))


def _variable():
    return next((name for name in VARIABLES if os.environ.get(name)), "")


def for_the_daily_collection():
    """What to know when the sign-in is a variable: a timer does not have those of a terminal."""
    if not _variable():
        return ""
    return (
        f"The daily collection does not see the variable {_variable()} if it is only set for the terminals, in"
        " ~/.bashrc for example. To be sure, remove it from there, then sign in with “gh auth login”."
    )


def find():
    """The present sign-in, or None."""
    name = _variable()  # GitHub CLI would give it as if it were its own
    if name:
        return SignIn(os.environ[name].strip(), f"the variable {name}")
    token = _from_github_cli()
    if token:
        return SignIn(token, GITHUB_CLI)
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
