"""Opens a repository elsewhere: editor, terminal, file manager, browser.

Commands are lists of words, never a line for a shell: a folder may have any name.
"""

import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .signin import find_program

FOLDER = "{folder}"  # in the user's own commands
OWN = "own"  # name of the user's own command in the settings


@dataclass(frozen=True)
class Editor:
    key: str
    name: str
    programs: tuple
    flatpak: str = ""
    scheme: str = ""  # of the addresses that ask this editor to clone


EDITORS = (
    Editor("code", "VS Code", ("code",), "com.visualstudio.code", "vscode"),
    Editor("codium", "VSCodium", ("codium", "vscodium"), "com.vscodium.codium", "vscodium"),
    Editor("insiders", "VS Code Insiders", ("code-insiders",), "com.visualstudio.code.insiders", "vscode-insiders"),
    Editor("cursor", "Cursor", ("cursor",), "", "cursor"),
    Editor("windsurf", "Windsurf", ("windsurf",), "", "windsurf"),
    Editor("zed", "Zed", ("zed", "zeditor"), "dev.zed.Zed"),
)

# Options that choose the folder, then those that come before a command. Terminals that are already
# running do not take the folder of the program that calls them, hence the option.
TERMINALS = {
    "ptyxis": (["--new-window", f"--working-directory={FOLDER}"], ["--"]),
    "kgx": ([f"--working-directory={FOLDER}"], ["--"]),
    "gnome-terminal": ([f"--working-directory={FOLDER}"], ["--"]),
    "konsole": (["--workdir", FOLDER], ["-e"]),
    "xfce4-terminal": ([f"--working-directory={FOLDER}"], ["-x"]),
    "mate-terminal": ([f"--working-directory={FOLDER}"], ["-x"]),
    "terminator": ([f"--working-directory={FOLDER}"], ["-x"]),
    "qterminal": (["--workdir", FOLDER], ["-e"]),
    "ghostty": ([f"--working-directory={FOLDER}"], ["-e"]),
    "kitty": (["--directory", FOLDER], []),
    "alacritty": (["--working-directory", FOLDER], ["-e"]),
    "wezterm": (["start", "--cwd", FOLDER], ["--"]),
    "foot": ([f"--working-directory={FOLDER}"], []),
    "x-terminal-emulator": ([], ["-e"]),
    "xterm": ([], ["-e"]),
}
OF_DESKTOP = {"KDE": "konsole", "XFCE": "xfce4-terminal", "MATE": "mate-terminal", "LXQt": "qterminal"}


class Missing(Exception):
    """What cannot be opened, in plain words."""


# ---------------------------------------------------------------------------- what is installed


def _flatpak_folders():
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(data) / "flatpak/app", Path("/var/lib/flatpak/app")


def _editor_command(editor):
    """The words that start an editor, or None if it is not installed."""
    for program in editor.programs:
        if find_program(program):
            return [find_program(program)]
    if editor.flatpak and any((folder / editor.flatpak).exists() for folder in _flatpak_folders()):
        return ["flatpak", "run", editor.flatpak]
    return None


def editors():
    """The editors of this computer."""
    return [editor for editor in EDITORS if _editor_command(editor)]


def terminals():
    """The terminals of this computer, that of the desktop first."""
    found = [name for name in TERMINALS if find_program(name)]
    usual = {OF_DESKTOP.get(desktop) for desktop in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")}
    return sorted(found, key=lambda name: name not in usual)


def preferred_editor(settings):
    """The chosen editor if it is still installed, or else the first one found. None without any."""
    installed = editors()
    chosen = [editor for editor in installed if editor.key == settings["editor"]]
    return (chosen or installed or [None])[0]


# ---------------------------------------------------------------------------- opening


def _start(command, folder=None):
    try:
        subprocess.Popen(
            command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )  # fmt: skip
    except OSError as error:
        raise Missing(f"“{command[0]}” could not be started: {error.strerror}.") from None


def _own_command(line, folder):
    """The words of the user's own command, with the folder in the place of {folder}."""
    try:
        words = shlex.split(line)
    except ValueError as error:
        raise Missing(f"The command of the preferences cannot be read: {error}.") from None
    if not words:
        raise Missing("The command of the preferences is empty.")
    return [word.replace(FOLDER, folder) for word in words]


def open_in_editor(folder, editor, settings):
    """Opens a clone in this editor, or with the user's own command if it is None."""
    if editor is None:
        line = settings["editor_command"]
        command = _own_command(line if FOLDER in line else f"{line} {FOLDER}", folder)
    else:
        command = [*(_editor_command(editor) or []), folder]
        if len(command) == 1:
            raise Missing(f"{editor.name} is not installed any more.")
    _start(command, folder)


def clone_in_editor(name, editor):
    """Asks an editor to clone a repository; it asks where, then opens it."""
    address = quote(f"https://github.com/{name}.git", safe="")
    _start([*_editor_command(editor), "--open-url", f"{editor.scheme}://vscode.git/clone?url={address}"])


def terminal_command(folder, program, settings):
    """The words that open a terminal in a folder, maybe with a program in it."""
    if settings["terminal"] == OWN:
        return [*_own_command(settings["terminal_command"], folder), *([program] if program else [])]
    installed = terminals()
    if not installed:
        raise Missing("No terminal was found. Choose one in Preferences › Tools.")
    name = settings["terminal"] if settings["terminal"] in installed else installed[0]
    options, before = TERMINALS[name]
    words = [find_program(name), *(option.replace(FOLDER, folder) for option in options)]
    return [*words, *before, program] if program else words


def open_terminal(folder, settings, program=None):
    _start(terminal_command(folder, program, settings), folder)


def github_page(name, page=""):
    return f"https://github.com/{name}{'/' if page else ''}{page}"


def browser_editor(name):
    return f"https://vscode.dev/github/{name}"
