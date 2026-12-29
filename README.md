# GitHub Project Monitor

**What needs your attention on GitHub, and how your projects evolve, for years.** A small desktop program for Linux.

GitHub shows the visitors of a repository for the last 14 days, then forgets them. This program reads them every day and keeps them on your computer. It also recovers the past that GitHub still knows: stars, forks, issues and pull requests since the first day of each repository.

![The window with invented repositories: what needs attention, a list, all the figures, a chart of the views, the recent activity](docs/window-light.png)

*Invented repositories and figures.*

- **What waits for you**, on top: review requests, issues assigned to you, failed tests of the default branch, issues and comments from other people without an answer.
- **How it evolves**: views, visitors, downloads, stars, clones, forks and more, by day, week, month or year, compared with the period before, with your releases on the chart.
- **Where visitors come from** in the last 14 days, and which pages they read.
- **Your local clones**: their state, a pull in one click, and “Open in” VS Code, VSCodium, Cursor, Windsurf, Zed, a terminal, or with your own command. Without a clone, VS Code makes one, or the repository opens in vscode.dev, in the browser.
- One notification after the daily collection, only if something new needs you. No program stays in the background.
- **As you left it**: at the next start, each window has its size and its place, and shows what you were looking at.
- Light or dark, like your desktop.

![The same window in the dark theme: a year of stars of one repository, and its local clone](docs/window-dark.png)

## Installation

On any Linux distribution:

```bash
git clone https://github.com/Helioth/github-project-monitor.git
cd github-project-monitor
./install.sh
```

`install.sh` asks before it installs what is missing (Python 3.9 or later, GTK 3, GitHub CLI), then adds the program to the menu of your desktop, among the development tools. `./github_project_monitor.py` starts it too.

- The program stays in this folder: keep it. Its updates are in its own menu, under **About**.
- It also works from the ZIP archive of GitHub. The program is then copied to `~/.local/share/github-project-monitor/program`, and does not receive the updates.
- Only one copy of the program is the installed one. In another copy, `install.sh` names it and asks before it takes its place.
- To remove it: `./install.sh --uninstall`. The history and the settings are kept.

## Compatibility

| System | State |
| --- | --- |
| Linux Mint 22.3 with Cinnamon | tested on a real computer |
| Debian 12 and 13, Ubuntu 22.04, 24.04 and 26.04, Fedora, AlmaLinux 9, openSUSE Tumbleweed, Arch Linux, Alpine Linux | tested in containers: the installation, and the real window on a virtual screen |
| Their relatives, and other distributions | expected to work. `install.sh` knows the packages of the first ones, and tells the others what to install |
| Windows, macOS | not supported |

## First start

1. **Sign in.** The program uses [GitHub CLI](https://cli.github.com): run `gh auth login` once. Or paste a token, which is kept in the keyring of the desktop. The variables `GH_TOKEN` and `GITHUB_TOKEN` work too, and are used first; Preferences › Account says so if the daily collection does not see them.
2. **Choose your repositories.** Your public ones are ticked. Private ones, forks, archived ones and those of your organisations are up to you, now or later in the preferences. You can also add the repositories of other people, by name or by the address of any of their pages.
3. **Leave the daily collection on.** It uses systemd, or cron. Without either, open the window at least every ten days.

## What the figures mean

| Figure | What it is | What it is not |
| --- | --- | --- |
| Views | pages of the repository opened on GitHub | visits of your web site |
| Visitors/day | different people in one day, on average | a number of different people over a month: GitHub does not tell it, so it is never shown |
| Clones, cloners/day | copies made with Git, most of them by machines | users |
| Downloads | downloads of the files of the releases | downloads of the source archives, which GitHub does not count |
| Stars | present total; before the first collection, those that are still given today | the stars that were taken back before the first collection |

- **Unknown is never zero.** A day that nobody collected is a hatched gap on the chart. Periods are compared only when nine days out of ten are known in both.
- **Pale is not complete**: GitHub publishes the traffic up to two days late, in UTC, and may still correct it. So are a week that is not over, and the days when only some of your repositories were followed.
- **Traffic is private**: GitHub shows it only to those who can push to the repository.

More in [How it works](docs/how-it-works.md), which the program also shows under Menu › Help.

## Privacy

Everything stays on your computer. The program talks to GitHub only, reads and never writes there. No account, no telemetry. The token stays where you put it: in GitHub CLI, in the environment or in the keyring, never in a file of this program.

| What | Where |
| --- | --- |
| History | `~/.local/share/github-project-monitor/history.sqlite3`, copied every day in `backups/` beside it |
| Settings, and what the windows showed last | `~/.config/github-project-monitor/settings.json` |

## Command line

```bash
./collector.py --once              # collect now, as the timer does
./collector.py --status            # what is known, and since when
./collector.py --export FILE.zip   # the whole history, with CSV tables
./collector.py --import FILE       # adds an export, nothing is counted twice
./collector.py --daily 08:30       # collect every day at this time; “off” stops it
```

## More

A question, a problem, an idea? [Open an issue](https://github.com/Helioth/github-project-monitor/issues).

[Changes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT licence](LICENSE). By Helioth.
