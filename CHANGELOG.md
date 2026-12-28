# Changelog

## 3.0.0 (2026-12-28)

Rewritten. The history of version 2.0 is taken over at the first start, and its timer goes on working.

New:

- What needs your attention, on top of the window: reviews, assignments, failed tests, messages without an answer. A notification after the daily collection, only if something is new.
- The past that GitHub still knows is recovered: stars, forks, issues and pull requests since the creation of each repository.
- A progress bar while the figures are read, and those of each repository as soon as they are there.
- Totals by day, week, month and year, comparison with the period before, all repositories together, releases on the chart, origins of the visitors, popular pages.
- First start in three steps, and preferences: accounts, organisations, private repositories, forks, archived ones, repositories of other people, folders of the clones, time of the daily collection, notifications, columns, theme, editor and terminal.
- Export and import of the whole history, without counting twice. A damaged export is refused and changes nothing.
- A copy of the history every day, which takes its place if it is ever damaged.
- Light and dark themes. The program follows the desktop, also when its theme changes while the window is open.
- Open a clone in VS Code and its variants, in Zed, in a terminal or with your own command; without a clone, VS Code makes one or vscode.dev opens in the browser.
- `install.sh` for any distribution, which never takes the place of another copy without asking. The daily collection works with systemd or cron, and `requests` is no longer needed.

Changed:

- One **About** in the menu looks for updates and installs them. The other update buttons are gone.
- The title and the licence are unchanged. The history is now in `~/.local/share/github-project-monitor`.
- The list of contributors is replaced by a link to its page on GitHub.

Fixed:

- A refusal or a failure of GitHub was stored as zeros, and could replace good figures. Unknown is now never zero.
- Days without collection looked like days without visitors.
- Visitors and cloners were collected but never shown. They are now, as an average per day, since the same person counts again each day.
- Watchers were always 0, downloads of deleted files disappeared, and a renamed repository lost its history.

## 2.0 (2026-12-28)

- First version published.
