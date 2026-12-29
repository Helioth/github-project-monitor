# Changelog

The numbers begin with 0 until the first release, which will be 1.0.0. The program that was here before this one called itself 2.0, but was never released: it is “the old version” below.

## 0.9.0 (2026-12-29)

Rewritten. The history of the old version is taken over at the first start, and its timer goes on working.

New:

- What needs your attention, on top of the window: reviews, assignments, failed tests, messages without an answer. A notification after the daily collection, only if something is new.
- The past that GitHub still knows is recovered: stars, forks, issues and pull requests since the creation of each repository.
- The repositories are read at the same time, sixteen at most: a collection takes a few seconds in all, and not for each of them. The program counts what GitHub allows in a minute, and waits when it must.
- A progress bar while the figures are read, and those of each repository as soon as they are there.
- Totals by day, week, month and year, comparison with the period before, all repositories together, releases on the chart, origins of the visitors, popular pages.
- All the figures side by side. The lines between the list, the chart and the recent activity can be dragged, and the window remembers these sizes and its own.
- First start in three steps, and preferences: accounts, organisations, private repositories, forks, archived ones, repositories of other people, local clones, time of the daily collection, notifications, columns, theme, editor and terminal. Each tab tells what it is for.
- A help in the program (F1), which is that of its own version and needs no network.
- Export and import of the whole history, without counting twice. A damaged export is refused and changes nothing.
- A copy of the history every day, which takes its place if it is ever damaged.
- Light and dark themes. The program follows the desktop, also when its theme changes while the window is open.
- Open a clone in VS Code and its variants, in Zed, in a terminal or with your own command; without a clone, VS Code makes one or vscode.dev opens in the browser.
- `install.sh` for any distribution, which never takes the place of another copy without asking. The daily collection works with systemd or cron, and `requests` is no longer needed.

Changed:

- One **About** in the menu looks for updates and installs them. The other update buttons are gone.
- The title of the window tells the version, and how many items need your attention.
- The name and the licence are unchanged. The history is now in `~/.local/share/github-project-monitor`.
- The list of contributors is replaced by a link to its page on GitHub.

Fixed:

- A refusal or a failure of GitHub was stored as zeros, and could replace good figures. Unknown is now never zero.
- Days without collection looked like days without visitors.
- Visitors and cloners were collected but never shown. They are now, as an average per day, since the same person counts again each day.
- Watchers were always 0, downloads of deleted files disappeared, and a renamed repository lost its history.

## The old version, “2.0” (2026-12-28)

- First program published here.
