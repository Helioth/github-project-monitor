# GitHub Project Monitor

**Version 2.0** — a GTK 3 desktop dashboard for monitoring all public repositories owned by the authenticated GitHub account.

## Features

- Discovers public repositories owned by `Helioth` dynamically.
- Tracks stars, watchers, forks, open issues and pull requests.
- Makes explicit work visible with an **ACTION REQUIRED** status for issues assigned to the authenticated account and pull requests requesting their review.
- Records release-asset download counts as daily snapshots.
- Collects daily views and clone counts when the GitHub token has repository administrator access.
- Displays historical charts over 30, 90 and 365 days.
- Tracks top contributors and recent external issues, pull requests and comments.
- Maintains a local activity feed with unread alerts for new external activity.
- Provides repository menus for GitHub, VS Code, Claude Code, commit history, releases, issues and pull requests.
- Provides application update checks and fast-forward installation, plus fetch-only update checks for local repositories.
- Shows the application version in the window title and About dialog.
- Stores observations locally in SQLite.

## Requirements

Linux, Python 3, GTK 3 introspection, Requests, Git and GitHub CLI (`gh`) authenticated with an account that can access the repositories.

On Linux Mint:

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 python3-requests gh git
gh auth login
```

## Run

```bash
python3 github_project_monitor.py
```

Click **Refresh now** for an immediate collection. The collector can also run headlessly:

```bash
python3 collector.py --once
```

## Automatic daily collection

The desktop installation uses a systemd user timer to collect once per day and write to the local SQLite database in `data/`.

## Data and limitations

- GitHub Traffic provides a rolling 14-day window. The application samples daily buckets and retains them in SQLite, extending the local history over time.
- Traffic endpoints require suitable repository permissions; public visibility alone does not grant access. The app labels unavailable traffic rather than treating it as zero.
- Release download counts are cumulative GitHub asset counters. GitHub-generated source ZIP downloads are not counted.
- A clone or asset download does not prove that software was installed or executed.
- GitHub does not disclose the identities of visitors or cloners.
- Action-required detection currently covers explicit issue assignments and pull-request review requests to the authenticated account. It does not infer a task from ordinary mentions or general discussion.
- External activity alerts are generated between successful collections. The first run establishes a baseline without generating a flood of historical alerts.
- Local repository update checks use `git fetch`; they do not merge or overwrite working-tree changes. Application updates use `git pull --ff-only` and refuse to proceed when local changes are present.

## License

MIT
