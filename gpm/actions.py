"""What can be done with a repository: opened in an editor, in a terminal, on GitHub…"""

import time
from pathlib import Path

from . import clones, launch, words
from .environment import find_program
from .queries import CAN_PUSH
from .widgets import open_page, trying

TRAFFIC = "graphs/traffic"  # GitHub shows this page to those who maintain the repository only
PAGES = (
    ("Issues", "issues"),
    ("Pull requests", "pulls"),
    ("Releases", "releases"),
    ("Traffic", TRAFFIC),
    ("Contributors", "graphs/contributors"),
)
CLONING = 15 * 60  # seconds after which nobody waits any more for the clone that an editor was asked for


class Actions:
    """``window`` receives the messages; ``settings`` and ``clones`` are those of the window."""

    def __init__(self, window, settings):
        self.window, self.settings = window, settings
        self.clones = {}  # {owner/name in lower case: its folders}
        self.former_names = {}  # {number of a repository: its former names, unless another one has them now}
        self.asked = {}  # {number of a repository: until when the clone that an editor was asked for may come}

    def names(self, repository):
        """Its name and the former ones: the address of a clone may have any of them."""
        return [repository.name, *self.former_names.get(repository.id, [])]

    def chosen(self, repository):
        """The folder that the user chose, "" to use none, or None while nothing was chosen."""
        chosen = self.settings["clones"]
        return next((chosen[name] for name in self.names(repository) if name in chosen), None)

    def found(self, repository):
        """All its clones: those of the search, and the one that was chosen by hand."""
        found = [folder for name in self.names(repository) for folder in self.clones.get(name.lower(), [])]
        chosen = self.chosen(repository)
        if chosen and clones.is_there(chosen):
            found.append(chosen)
        return list(dict.fromkeys(found))

    def missing(self, repository):
        """The folder that was chosen, while it is not there: its disk is not mounted, or it was moved."""
        chosen = self.chosen(repository)
        return chosen if chosen and not clones.is_there(chosen) else ""

    def folders(self, repository):
        """Those that are used, the chosen one first.

        There is none if it was chosen so, or while the chosen one is missing: another one may be an old copy.
        """
        chosen = self.chosen(repository)
        if chosen == "" or self.missing(repository):
            return []
        return sorted(self.found(repository), key=lambda folder: folder != chosen)

    def open_with(self, repository):
        """The ways to work on a repository, the usual one first, as (text, action)."""
        folders = self.folders(repository)
        return self._with_clone(repository, folders) if folders else self._without_clone(repository)

    def _with_clone(self, repository, folders):
        folder, settings = folders[0], self.settings
        preferred = launch.preferred_editor(settings)
        others = [editor for editor in launch.editors() if editor is not preferred]
        entries = [(f"Open in {e.name}", self._try(launch.open_in_editor, folder, e, settings)) for e in others]
        if preferred:
            action = self._try(launch.open_in_editor, folder, preferred, settings)
            entries.insert(0, (f"Open in {preferred.name}", action))
        if settings["editor_command"]:
            own = ("Open in your editor", self._try(launch.open_in_editor, folder, None, settings))
            entries.insert(0 if settings["editor"] == launch.OWN else len(entries), own)
        entries += self.terminal(repository)
        claude = find_program("claude")
        if claude:
            entries.append(("Open Claude Code", self._try(launch.open_terminal, folder, settings, claude)))
        entries.append(("Open the folder", lambda: open_page(self.window, Path(folder).as_uri())))
        for other in folders[1:]:
            entries.append((f"Use the clone in {words.path(other)}", lambda o=other: self._choose(repository, o)))
        return entries

    def terminal(self, repository):
        """A terminal in the clone, if there is one."""
        folders = self.folders(repository)[:1]
        return [("Open a terminal", self._try(launch.open_terminal, folder, self.settings)) for folder in folders]

    def _without_clone(self, repository):
        entries = [
            (f"Clone in {editor.name}", self._try(self._clone, repository, editor))
            for editor in launch.editors()
            if editor.scheme
        ]
        address = launch.browser_editor(repository.name)
        return [*entries, ("Open in vscode.dev", lambda: open_page(self.window, address))]

    def _clone(self, repository, editor):
        launch.clone_in_editor(repository.name, editor)
        self.asked[repository.id] = time.monotonic() + CLONING

    def is_awaited(self, repository):
        """Whether an editor may be making its clone."""
        return time.monotonic() < self.asked.get(repository.id, 0) and not self.found(repository)

    def pages(self, repository):
        """The pages of a repository on GitHub, as (text, action)."""
        hidden = [] if repository.row["permission"] in (*CAN_PUSH, None) else [TRAFFIC]
        pages = ("Open on GitHub", ""), *PAGES
        return [
            (text, lambda page=page: open_page(self.window, launch.github_page(repository.name, page)))
            for text, page in pages
            if page not in hidden
        ]

    def _try(self, action, *arguments):
        return lambda: trying(self.window, lambda: action(*arguments))

    def _choose(self, repository, folder):
        self.settings["clones"][repository.name] = folder
        self.window.settings_changed("clones")
