# GitHub Project Monitor

A lightweight GTK 3 desktop dashboard for monitoring all public repositories owned by the authenticated GitHub account.

## Features

- Discovers public repositories owned by `Helioth` (no hard-coded repository list).
- Tracks stars, watchers, forks, open issues and pull requests.
- Records release-asset download counts as daily snapshots.
- Collects GitHub's daily views and clone counts when the token has repository administrator access.
- Stores observations locally in SQLite so daily traffic history is retained beyond GitHub's rolling 14-day window.
- Does not collect visitor identities (GitHub does not expose them).

## Requirements

Linux, Python 3, GTK 3 introspection, Requests, and GitHub CLI (`gh`) authenticated with an account that can access the repositories.

On Linux Mint, the system Python packages are normally sufficient:

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 python3-requests gh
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

The desktop installation can enable a systemd user timer. It runs once per day and writes to the local SQLite database in `data/`.

## Data and limitations

- GitHub Traffic provides a rolling 14-day window. The application samples the daily buckets and retains them in SQLite.
- Traffic endpoints require suitable repository permissions; public visibility alone does not grant access. The app labels unavailable traffic rather than treating it as zero.
- Release download counts are cumulative GitHub asset counters. Source ZIP downloads are not counted here.
- A clone or asset download does not prove that software was installed or executed.
- GitHub does not disclose the identities of visitors or cloners.

## License

MIT
