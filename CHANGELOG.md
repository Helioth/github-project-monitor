# Changelog

## 1.0.1 (2026-12-29)

- A new icon, which tells what the program is about: a cat that recalls GitHub, behind a bar chart in the green of the contributions. The former one, a letter and a line, said nothing of either.

## 1.0.0 (2026-12-29)

First release.

- **What needs your attention**, on top of the window: reviews, assignments, failed tests, messages without an answer. A notification after the daily collection, only if something is new.
- **The past that GitHub still knows** is recovered: stars, forks, issues and pull requests since the creation of each repository. From then on, a collection every day keeps the views, the visitors and the clones, which GitHub forgets after 14 days.
- **All the figures side by side**, by day, week, month or year, compared with the period before, for one repository or for all of them. Under the pointer, what each repository has in the number. Releases on the chart, origins of the visitors, popular pages. Unknown is never shown as zero.
- **A collection takes a few seconds**: the repositories are read at the same time, sixteen at most. The program counts what GitHub allows in a minute, and waits when it must. A bar shows how far it is, and the figures of each repository are shown as soon as they are there.
- **First start in three steps**, and preferences: accounts, organisations, private repositories, forks, archived ones, repositories of other people, local clones, time of the daily collection, notifications, columns, theme, editor and terminal. Each tab tells what it is for.
- **Everything comes back at the next start**: the size and the place of each window, the lines that were dragged between the list, the chart and the recent activity, the repository, the period and the figure that were shown.
- **Local clones**: their state, a pull in one click, and “Open in” VS Code and its variants, Zed, a terminal or your own command. Without a clone, VS Code makes one, or vscode.dev opens in the browser.
- **Your data**: export and import of the whole history, without counting twice. A copy of the history every day, which takes its place if it is ever damaged.
- Light and dark themes. The program follows the desktop, also when its theme changes while the window is open.
- A help in the program (F1), which is that of its own version and needs no network. **About** looks for updates and installs them.
- `install.sh` for any distribution, which never takes the place of another copy without asking. The daily collection works with systemd or cron.

## The former program, “2.0” (2026-12-28)

It was here before this one, and was never released. For those who have it:

- Its history is taken over at the first start, and its timer goes on working, with the new program. What could not be read in it is said.
- Preferences › Data › Import reads its database too: `data/github_monitor.sqlite3`, in the folder of the program. What cannot be used is left out, and the window says it before anything is added. To start again from nothing, delete this file too, or it is taken over again.
- The history is now in `~/.local/share/github-project-monitor`. The name and the licence are unchanged, and `requests` is no longer needed.
- One **About** in the menu looks for updates. The other update buttons are gone, and the list of contributors is replaced by a link to its page on GitHub.

What it did wrong, and this one does not:

- A refusal or a failure of GitHub was stored as zeros, and could replace good figures. Days without collection looked like days without visitors.
- Visitors and cloners were collected but never shown. They are now, as an average per day, since the same person counts again each day.
- Watchers were always 0, downloads of deleted files disappeared, and a renamed repository lost its history.
