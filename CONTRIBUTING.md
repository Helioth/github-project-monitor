# Contributing

Bug reports and pull requests are welcome, one subject at a time. This is a spare-time project: answers may take a while. Please read the [code of conduct](CODE_OF_CONDUCT.md): it is short.

## Setting up

```bash
git clone https://github.com/Helioth/github-project-monitor.git
cd github-project-monitor
./install.sh
./run_tests.sh
```

The tests take less than a minute with twelve processors. They need `git`, and for the window `xvfb-run` and `dbus-run-session` (packages `xvfb` and `dbus` on Debian and Ubuntu). They use an invented GitHub on your own computer, and folders of their own: neither your history, nor your desktop, nor your account is touched.

| Command | What it does |
| --- | --- |
| `./run_tests.sh test_collect window.Damaged` | only the classes whose name holds one of these words |
| `cd tests && python3 -m unittest test_collect` | one file, without the display that the `probe_` files need |
| `PICTURES=/tmp/pictures ./run_tests.sh` | keeps a picture of what the window tests show (the folder must exist) |
| `WM=openbox ./run_tests.sh EachWindow` | the sizes and the places of the windows, with a real window manager. Tried with those of Cinnamon (`muffin --x11 --sm-disable`), MATE (`marco`), Xfce (`xfwm4`), KDE (`kwin_x11`), GNOME (`mutter --x11`) and Openbox |
| `tests/distributions.sh` | installs and tries the program in containers of other distributions (Docker, several hundred MB) |
| `tests/screenshot.py` | makes the pictures of the README again |
| `ruff check . && ruff format .` | style; the settings are in `pyproject.toml` |

## The code

Python 3.9 or later, with its standard library, PyGObject and pycairo. Nothing else.

| Files in `gpm/` | Role |
| --- | --- |
| `github.py`, `queries.py`, `signin.py` | GitHub: requests and what it allows in a minute, questions and answers, sign-in |
| `collect.py`, `past.py`, `running.py` | one collection, the past that GitHub still knows; never two collections at once, and how far it is |
| `store.py`, `opening.py` | the history: tables, what they accept and merge rules; daily copies, damaged files |
| `exchange.py`, `legacy.py`, `rewriting.py` | export and import, history of the old version |
| `history.py`, `figures.py`, `scale.py`, `words.py` | calculations: totals, comparisons, charts, texts. No window, no file, no network |
| `environment.py`, `clones.py`, `launch.py`, `schedule.py`, `notify.py`, `update.py` | the computer: what surrounds the program, clones, editors, daily collection, notifications, updates |
| `window.py`, `listing.py`, `panel.py`, `chart.py`, `preferences.py`… | the window and its dialogs |
| `places.py` | where each window was, and how large |
| `help_view.py`, `markdown.py` | the help, which shows the documents of this repository |
| `command.py` | the command line |

Rules that matter:

1. Only an answer of GitHub writes data. Unknown is never zero.
2. A good value is never replaced by a worse one, and merging twice changes nothing.
3. A number shown says what it is. Unique visitors are never added.
4. Whatever the state of the files, the window opens, says what is wrong in one sentence, and its menu can be used.
5. Several threads read GitHub, but only the main one writes the history: one transaction for each repository.
6. A correction comes with a test that fails without it.

## Releases

The version is in `gpm/__init__.py`. A release is that number, its entry in `CHANGELOG.md`, a commit on `main`, a tag `vX.Y.Z` and, on GitHub, a release with the text of this entry. The numbers begin with 0 until the first release, 1.0.0. The programs already installed follow `main`: it must always work.

The help of the program is `docs/how-it-works.md`. Each tab of the preferences opens one of its parts, by its title.

## Ideas for later

Without any promise: a calendar of the activity, targets (“tell me at 100 stars”), comments of the user on the chart, other forges such as GitLab or Forgejo, a report to share, packages (Flatpak, AUR).
