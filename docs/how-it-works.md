# How it works

## The collection

Once a day, `collector.py --once` asks GitHub about each repository that you follow, then writes the answers in the history. The window starts the same program when you press ⟳ (F5), and by itself when the figures are older than 20 hours; after a failure, it waits for an hour before it tries again. Two collections never run at the same time.

- **Only an answer writes data.** When GitHub refuses or does not answer, the last known figures stay, the reason is kept, and the window says how many repositories are incomplete: click it for the reasons. The next collection asks again.
- **A right that is missing is never a normal state.** If GitHub does not let your sign-in read something in a repository that you maintain, this repository is incomplete too, every day, and the reason says what to do. If its traffic was known before, a message on top of the window also says that it is refused now, because the days that nobody reads within two weeks are lost. Once the right is given, the days that GitHub still has come back. The traffic of other people's repositories is another matter: GitHub shows it to their maintainers only, and nothing is incomplete there. Nor is it when GitHub answers that the plan of the owner does not include the traffic: the figures then say “not in this plan”.
- **A better answer completes a former one, never the opposite.** GitHub publishes the traffic of a day little by little: the highest number read for a day is kept.
- An interruption, even a power cut, leaves the repositories already read complete, and the others as they were.
- If GitHub asks to slow down, the collection stops and tells when it can go on. If this computer is the reason, a full disk for example, the window says it too.

A collection takes three to five seconds for each repository, and a few requests: far from the limit of GitHub, 5,000 requests an hour. The first one takes longer, since it reads the past. A bar under the search shows how far it is, whoever started it, and the figures of a repository are shown as soon as they are read. The bar grows at each answer; it only moves to and fro while the list of your repositories is not known yet. A repository that you add meanwhile is read by another collection, which follows the first one by itself.

### If the computer was off

GitHub keeps 14 days of traffic. With systemd, a collection that was missed starts when the computer is on again. After ten days without collection, the window warns you and tells how many days are left before figures are lost. A lost day stays unknown: it is a hatched gap on the chart, never a zero.

## The past

At the first collection, and after days without collection, the program reads the dates of the stars, forks, issues and pull requests, and rebuilds their totals for each day since the creation of the repository.

- Stars: all those that are still given today. GitHub does not tell about the ones that were taken back, nor about deleted forks and issues, so the past may be a little lower than it was.
- Forks, issues and pull requests: up to 50,000 of each kind in a repository, which takes 500 requests. Beyond, their history starts at the first collection, and the window says why.
- What GitHub dates before the creation of the repository, such as the issues that were transferred to it, counts from its first day.
- What could not be read is asked again at each collection until it is known. When fewer than 1,000 requests would be left to your other programs, it waits for the next collection.
- Views, clones, watchers and downloads have no dates on GitHub: their history starts at the first collection (14 days before for views and clones).

## The figures

| Term | Meaning |
| --- | --- |
| Period | the last 7, 30, 90 or 365 days, today included, or everything known |
| +18% | sum of the last complete days compared with as many days before. Shown only if nine days out of ten are known in both, for each of the repositories that are added; the days before a repository was created count as zero. For small numbers, the difference is shown instead |
| “12 of 30 days” | only this part of the period is known |
| +12 beside a total | what was gained in the period |
| Visitors/day | average of the known days. The same person who comes back the next day counts again |
| All repositories | sum of the followed repositories. Visitors may be counted once in each |
| “1 of 2 repositories before 13 Jun” | the other one is known since that day only. A total uses its first known value for the days before, so that its arrival does not look like a growth; nothing is added to the views and the clones. These days are pale, or a dashed line |

A bar is pale when it is not complete: the week or the month is not over, it began before the period, a day is unknown or may still change, or a repository is missing.

The sites and the pages that send visitors are those of the last 14 days, with the numbers of GitHub. If they could not be read for a while, their date is shown.

Move the pointer over a figure or over the chart to see the exact numbers and what must be known to read them. On the chart, the arrow keys do the same.

Days are those of GitHub, in UTC. Weeks start on Monday.

## What needs your attention

| Item | Leaves the list when |
| --- | --- |
| Someone asks for your review | you reviewed it, or it is closed |
| An issue or a pull request is assigned to you | it is closed, or no longer assigned |
| The tests of the default branch failed | they pass |
| An issue, a pull request or a comment from outside waits for an answer | you or another maintainer answered, or it is closed, transferred or deleted |

What comes from people is first. When the tests failed in several repositories, they are one line, which unfolds. **Done** hides an item until something new happens to it. Messages of robots and of the maintainers are ignored. The first time, only the last 90 days are read. The messages are read in the repositories that you maintain, not in those of other people.

After the daily collection, a notification tells what is new. If the computer was off, there may be two on the same day: that of the missed collection, then the usual one.

## Your data

- **Export** (Preferences › Data) writes one archive: the database, and CSV tables that any spreadsheet opens. An unknown number is an empty cell.
- **Import** adds an export of another computer, or the database of version 2.0. It first says what it would add, then makes a copy of your history. For each day the best known figures are kept, so nothing is counted twice, whatever the order and the number of imports. An export that is damaged, or that holds an impossible value, is refused as a whole, and your history does not change. Of a database of version 2.0, what cannot be used is left out, and the window says it before anything is added.
- A repository that was renamed or transferred keeps its history. If GitHub does not find a repository any more, its history is kept and it is shown crossed out. For a private repository, it may be that your sign-in does not see it any more: GitHub gives the same answer.
- **A copy is made once a day**, after a collection, and it is read again before it is kept. There are two or three of them: the last one, one that is between one and two weeks old, and the one that will take its place.
- If the history is damaged or missing, whoever finds it, the window or the daily collection, puts the last good copy in its place, and the window says so. The damaged file is renamed, never deleted: Preferences › Data tells where it is. The next collection reads again what is missing since the copy: the traffic of the last 14 days, the stars, forks, issues, pull requests, releases and messages. The downloads, the watchers and the referring sites of the days between are lost, and what you did since the copy, such as **Done** or the choice of a repository, may have to be done again.
- Without any good copy, a new history is started, and the window says that too. Settings that are damaged are renamed as well.
- **To forget a repository** (Preferences › Data) erases it from the history at once, but not during a collection, and from the daily copies within two weeks. The copies made before an import and the damaged files still hold it, until you delete them.
- **To start again from nothing**, close the window, then delete `history.sqlite3` and the folder `backups/` beside it: a history that is deleted alone comes back from its last copy. The settings stay. If you had version 2.0, its database is `data/github_monitor.sqlite3` in the folder of the program: delete it too, or it is taken over again.

## Files

| What | Where |
| --- | --- |
| History | `~/.local/share/github-project-monitor/history.sqlite3` |
| Daily copies, and those made before an import | `~/.local/share/github-project-monitor/backups/` |
| Damaged histories, which the program does not use any more | `~/.local/share/github-project-monitor/history-damaged-….sqlite3` |
| Settings | `~/.config/github-project-monitor/settings.json`, or `settings-damaged.json` for damaged ones |
| Daily collection | `github-project-monitor.timer` of systemd, or one line of your crontab |
| Progress of a collection, clones that were found | `~/.local/state/github-project-monitor/`, `~/.cache/github-project-monitor/` |

The folders of the XDG variables are used if they are set. They are written in the daily collection when it is switched on, with `GH_CONFIG_DIR` for GitHub CLI, because neither systemd nor cron has the variables of your session. To remove everything, run `./install.sh --uninstall`, then delete these folders.

## If something goes wrong

- **“You are not signed in”**: run `gh auth status`, then `gh auth login`.
- **“You are not signed in”, but only in the daily collection**: Preferences › Account says what it does not see.
  - The variable `GH_TOKEN` or `GITHUB_TOKEN`, if it is set in `~/.bashrc` or `~/.profile` for example, which are not read by cron, nor always by systemd: remove it from there, open a new session, then run `gh auth login`.
  - The keyring of the desktop, if your session is closed or the keyring locked at that time: the next collection reads the days that were missed. On a computer where nobody opens a session, `gh auth login --insecure-storage` keeps the token in a file of GitHub CLI instead.
- **“cannot be read with this sign-in”**, or **“cannot be listed”**: your token lacks a right. What to do depends on where it comes from, which Preferences › Account says. The first of these that exists is used:
  - the variable `GH_TOKEN`, then `GITHUB_TOKEN`: put a token with the rights `repo` and `read:org` in it, or remove it. As long as it is there, GitHub CLI refuses to change its own sign-in;
  - GitHub CLI: run `gh auth refresh --scopes repo,read:org`;
  - the keyring of the desktop, for a token that was pasted in the window: run `gh auth login`, or press **Remove the token from the keyring** and paste one with both rights.
- **“GitHub does not allow it”**: your sign-in lacks a right, or an organisation refuses it. The reason names the right to give to a fine-grained token, and [the security policy](../SECURITY.md) lists them all. For a classic token, see the point above. Then **Check again**, in Preferences › Account, tries the traffic of one repository, one that was refused if there is any.
- **“The daily collection does not work”**: its program was moved or deleted. Press **Repair it**, and the copy of the program that you are using takes over, at the same time of the day.
- **“The daily collection uses other folders”**: the variables of the folders changed after it was switched on. Press **Repair it**, and it uses those of the window. If the message told where another history is, import its `history.sqlite3` in Preferences › Data.
- **The program was moved, or there are two copies of it**: run `install.sh` in the one that you want to use. If the other one is still there, it asks first; `--replace` answers yes.
- **“The history was made by a later version”**: Menu › About updates the program. The history is not changed.
- **“The history was damaged”**, or **“missing”**: nothing has to be done. See above what the copy that took its place may lack. If this happens again, check the disk.
- **The daily collection does not run**: `systemctl --user status github-project-monitor.timer`, then `journalctl --user -u github-project-monitor`.
- **The clone cannot be pulled**: the button only appears when a plain “fast-forward” is possible: no change to the files that Git knows, and no commit that GitHub does not have.
