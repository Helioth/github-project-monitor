"""The sign-in to GitHub: an environment variable first, as for GitHub CLI, then GitHub CLI, then the desktop keyring.

A token is only held in memory. This program never writes it to a file.
"""

import os
import re
import subprocess
from dataclasses import dataclass

from . import ID, schedule
from .environment import BUS, NO_BUS, find_program, folder

VARIABLES = "GH_TOKEN", "GITHUB_TOKEN"
GITHUB_CLI = "GitHub CLI"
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


def find(given=None):
    """The present sign-in, or the one that a program with another environment would find. None if there is none."""
    given = os.environ if given is None else given
    name = next((name for name in VARIABLES if given.get(name)), "")
    if name:  # GitHub CLI would give it as if it were its own
        return SignIn(given[name].strip(), f"the variable {name}")
    token = _from_github_cli(given)
    if token:
        return SignIn(token, GITHUB_CLI)
    token = from_keyring() if given.get(BUS) != NO_BUS else ""
    return SignIn(token, "the desktop keyring") if token else None


def written():
    """When GitHub CLI last wrote who is signed in, or None. Unlike ``find``, it never makes the desktop ask for the
    password of its keyring."""
    try:
        return (folder("GH_CONFIG_DIR") / "hosts.yml").stat().st_mtime_ns
    except OSError:
        return None


def for_the_daily_collection(sign_in):
    """What to know if it does not find this sign-in as this program does, or not always. Asks systemd or cron."""
    try:
        daily = schedule.state()
    except schedule.Impossible:
        return ""
    others = {name: value for name, value in os.environ.items() if name not in VARIABLES}
    used, said = sign_in, []
    if daily.mechanism and sign_in.variable and not (daily.given.get(sign_in.variable) or daily.unread):
        used = find({**others, **{name: daily.given[name] for name in VARIABLES if name in daily.given}})
        hidden = f"The daily collection does not see the variable {sign_in.variable}"
        instead = f"{hidden}: it uses {used.origin} instead." if used else ""
        said.append(instead or f"{hidden}. To suit both, remove it, then sign in with “gh auth login”.")
    if daily.mechanism == schedule.CRON and used and not used.variable and not find({**others, BUS: NO_BUS}):
        it = "It" if said else "The daily collection"
        said.append(f"{it} can only read the keyring of the desktop while your session is open.")
    return " ".join(said)


def _from_github_cli(given):
    program = find_program("gh")
    if not program:
        return None
    asked = _run(given, program, "auth", "token", "--hostname", "github.com")
    if asked.returncode == 0:
        return asked.stdout.strip()
    # Before version 2.17, still in Ubuntu 22.04
    shown = _run(given, program, "auth", "status", "--hostname", "github.com", "--show-token")
    found = re.search(r"Token: (\w+)", shown.stdout + shown.stderr)
    return found[1] if found else None


def _run(given, *command):
    try:
        return subprocess.run(
            command, env=dict(given), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20
        )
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
    schema = Secret.Schema.new(ID, Secret.SchemaFlags.NONE, {"host": Secret.SchemaAttributeType.STRING})
    return Secret, schema, {"host": "github.com"}


def from_keyring():
    try:
        secret, schema, attributes = _keyring()
        return secret.password_lookup_sync(schema, attributes, None)
    except Exception:  # NoKeyring, or an error of the desktop, whose type is known only with GLib
        return None


def keyring_can_be_read():
    """Not if the session is closed, nor if the keyring is locked: a sign-in may be there all the same."""
    try:
        secret, *_ = _keyring()
        service = secret.Service.get_sync(secret.ServiceFlags.NONE, None)
        usual = secret.Collection.for_alias_sync(service, secret.COLLECTION_DEFAULT, secret.CollectionFlags.NONE, None)
        return not (usual and usual.get_locked())
    except NoKeyring:  # but GitHub CLI has its own way to it
        return os.environ.get(BUS, NO_BUS) != NO_BUS
    except Exception:
        return False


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
