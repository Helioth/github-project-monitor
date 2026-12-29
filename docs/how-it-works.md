# How it works

The same text is in the program, under Menu › Help (F1).

## The window

- **On top**, what needs your attention. The title of the window tells how many items there are, after the name and the version of the program. When there is nothing, it tells nothing.
- **On the left**, the repositories that you follow, with their figures in the period that is chosen above: 7, 30 or 90 days, one year, or everything known. A click on the title of a column sorts them, the largest figures first; a second click, the smallest first. A right click on a repository opens its menu: its pages on GitHub, a terminal in its clone, and **Stop following**. Preferences › Appearance chooses the columns, as many as you like: when there is no room for all of them, they are scrolled and the names stay in view.
- **On the right**, all the figures of the repository that is selected, or of all of them together. A click on a figure draws its chart. [The figures](#the-figures) says what each of them counts, and why some are pale.
- **Under the chart**, the recent activity of other people and, for one repository, the sites that send visitors and the pages that they read.

**To give more room to one part**, drag the line that separates it from the next one: between the list and the figures, or between the chart and the recent activity. Preferences › Appearance brings the usual sizes back.

**At the next start, you find everything as you left it**: the size and the place of each window, also when it filled the screen, the size of each part, the order of the list, and the repository, the period and the figure that you were looking at. The search alone starts empty. If the screen where a window was is not there any more, it opens on another one. With Wayland, the desktop chooses the place of the windows by itself, and does not tell the programs where they are: only their sizes come back.

| Key | What it does |
| --- | --- |
| F1 | opens this help; Page Down, or Space, and Page Up turn its pages |
| F5 | collects now |
| Ctrl+F | goes to the search; Enter chooses the first repository that was found, Escape shows all of them again |
| Ctrl+, | opens the preferences |
| Ctrl+Q | closes the window |
| ← and →, on the chart | tell the numbers of one bar after the other, or of one day after the other |
| Menu key, or Shift+F10, in the list | opens the menu of the repository |

## Account and repositories

The program reads GitHub with your own sign-in: a variable (`GH_TOKEN` or `GITHUB_TOKEN`), or else GitHub CLI, or else a token that is kept in the keyring of the desktop. Preferences › Account tells which one it is, and what it is not allowed to read. Nothing is ever written on GitHub, and no account is built into the program: every name that you see comes from your own sign-in, or from a repository that you have added.

You decide what is followed, in three ways:

- **A whole account**, in Preferences › Account: yours, or one of your organisations. Its new repositories are then followed too, without being asked for. Private repositories, forks and archived ones are left out until you tick them there.
- **One repository after the other**, in Preferences › Repositories. What you tick or untick there wins over the rule of the account. What you tick is read at once. Without its tick, a repository leaves the window and is no longer read, but its history is kept: tick it again to get it back. **Stop following**, in its menu, takes this tick away.
- **A repository of someone else**, by its name or by the address of any of its pages. GitHub shows its traffic to its maintainers only, so its views and its clones stay unknown.

## Local clones

A local clone is a copy of a repository on your computer, made with `git clone`, by you or by your editor. The figures do not need any. With one, the window can:

- **open it** in your editor, in a terminal or in the file manager, with the button beside the name of the repository and the list next to this button. Preferences › Tools chooses the editor and the terminal;
- **tell its state**: new commits on GitHub, commits that were not pushed, files that were changed. It is read again when you come back to the window;
- **bring the new commits** with **Pull**. This button is only there when nothing can be mixed or lost: no file that Git knows was changed, and no commit is missing on GitHub.

The clones are looked for each time that the window opens, and when you come back to it in the quarter of an hour after having asked your editor for one. This is done in your home folder, five levels of folders deep. Hidden folders are included, but not the caches nor the trash. A folder is the clone of a repository when the address in its Git configuration says so, even if the repository was renamed since.

Preferences › Local clones has one line for each repository that you follow, and each line works in the same way:

| The line shows | It means | You can |
| --- | --- | --- |
| a folder | this clone is used | leave it so |
| a folder, and “3 found” | several folders are clones of this repository: a backup or a second copy, for example. The first choice is one that is not hidden and is the least deep | choose another one in the list. The others are never changed |
| “Not found” | no clone of it is in the folders that were searched | leave it so if you have none, choose its folder, or add a folder to search, on another disk for example |
| “Not there”, and a folder | you have chosen this folder, and it is not there now: its disk is not mounted, or it was moved. No other clone is used in its place, since it may be an old copy | wait until it is back, or choose another one |
| “None: do not use any” | you have chosen to ignore its clones | choose a folder again |

A folder that you choose yourself must be a clone of this very repository: if it is not, the window says what it is.

## The collection

GitHub shows the visitors of the last 14 days, then forgets them. A collection asks GitHub about each repository that you follow, then writes the answers in the history, which stays on your computer. Two collections never run at the same time.

- **Every day**, your system starts `collector.py --once`, even when the window is closed. Preferences › Collection chooses the time, or stops it. No program stays in the background, nothing is added to the startup applications of the desktop, and no password is asked for. Most distributions have systemd: it is then a timer of your own account, which starts within five minutes after the time that you chose, or as soon as the computer is used again if it was off or asleep. Without systemd, it is one line of your crontab, which starts at this very minute only.
- **The window** collects when you press ⟳ (F5), and by itself when the figures are older than 20 hours. After a failure, it waits for an hour before it tries again.

What you can rely on:

- **Only an answer writes data.** When GitHub refuses or does not answer, the last known figures stay, the reason is kept, and the window says how many repositories are incomplete: click it for the reasons. The next collection asks again.
- **A right that is missing is never a normal state.** If GitHub does not let your sign-in read something in a repository that you maintain, this repository is incomplete too, every day, and the reason says what to do. If its traffic was known before, a message on top of the window also says that it is refused now, because the days that nobody reads within two weeks are lost. Once the right is given, the days that GitHub still has come back. The traffic of other people's repositories is another matter: GitHub shows it to their maintainers only, and nothing is incomplete there. Nor is it when GitHub answers that the plan of the owner does not include the traffic: the figures then say “not in this plan”.
- **A better answer completes a former one, never the opposite.** GitHub publishes the traffic of a day little by little: the highest number read for a day is kept.
- An interruption, even a power cut, leaves the repositories already read complete, and the others as they were.
- If GitHub asks to slow down, the collection stops and tells when it can go on. If this computer is the reason, a full disk for example, the window says it too.

### How long it takes

About five seconds, and less than ten with twenty-five repositories: they are read at the same time, one thread for each of them, sixteen at most. The first collection takes longer, since it also reads the past. A bar under the search shows how far it is, whoever started it, and the figures of a repository are shown as soon as they are read. The bar grows at each answer; it only moves to and fro while the list of your repositories is not known yet. A repository that you add meanwhile is read by another collection, which follows the first one by itself.

GitHub limits what it does for an account. In a minute, its answers must not take more than 90 seconds in all; in an hour, it accepts 5,000 requests. A collection uses about three seconds and six requests for each repository. The program stays below these limits by itself:

- It measures how long each answer takes, and counts those that are still to come. Once they have taken 80 seconds in the last minute, it waits, and the window says for how long. This happens with more than about twenty-five repositories, or if you press ⟳ again and again.
- If GitHub asks to go slower all the same, because of another of your programs for example, nothing more is asked. What was read is kept, the next collection begins with the repositories that were left out, and for thirty days they are read one after the other.

Reading them at the same time changes nothing in the history: a single thread writes in it, one repository after the other, all that was read of it or nothing.

### If the computer was off

GitHub keeps 14 days of traffic. With systemd, a collection that was missed starts when the computer is on again. After ten days without collection, the window warns you and tells how many days are left before figures are lost. A lost day stays unknown: it is a hatched gap on the chart, never a zero.

## Notifications

After the daily collection, one notification tells what is new among [what needs your attention](#what-needs-your-attention). Preferences › Notifications chooses what is worth one, and shows an example.

- **It is an ordinary notification of your desktop**, like those of your other programs. The daily collection asks the desktop to show it, just before it ends. There is no program in the background, no icon in the panel, nothing in the startup applications.
- **A click on it opens the window.** The collection waits ten minutes for this click, then it ends. With cron, a click does nothing, because cron does not know your desktop.
- **Nothing is told twice.** What you have already seen, in the window or in a notification, is not told again until something new happens to it.
- **None comes** when nothing is new, when the daily collection is off, when nobody has opened a session, or when your desktop is set not to disturb you. After ⟳ either: the window is in front of you.
- If the computer was off, there may be two on the same day: that of the missed collection, then the usual one.

## The past

At the first collection, and after days without collection, the program reads the dates of the stars, forks, issues and pull requests, and rebuilds their totals for each day since the creation of the repository.

- Stars: all those that are still given today. GitHub does not tell about the ones that were taken back, nor about deleted forks and issues, so the past may be a little lower than it was.
- Forks, issues and pull requests: up to 50,000 of each kind in a repository, which takes 500 requests. Beyond, their history starts at the first collection, and the window says why.
- What GitHub dates before the creation of the repository, such as the issues that were transferred to it, counts from its first day.
- What could not be read is asked again at each collection until it is known. When fewer than 1,000 requests would be left to your other programs, it waits for the next collection.
- Views, clones, watchers and downloads have no dates on GitHub: their history starts at the first collection (14 days before for views and clones).

## The figures

| Figure | What it counts |
| --- | --- |
| Views | the pages of the repository that were opened on GitHub, not those of your web site |
| Visitors/day | the different people in one day: the average of the known days. Someone who comes back the next day counts again. GitHub does not tell how many different people came in a month, so no number says it |
| Clones, cloners/day | the copies made with Git, and the computers that made them. Most of them are machines: tests, mirrors, search engines |
| Downloads | those of the files of the releases, deleted files included. GitHub does not count those of the source archives |
| Stars, forks | the people who gave a star to the repository, and the copies of it on GitHub |
| Watchers | the people who receive all the notifications of the repository |
| Open issues, open pull requests | those that are not closed yet |

And how to read them:

| You see | It means |
| --- | --- |
| Names and numbers under the pointer, on the chart of all the repositories | what each repository has in the number above them, the largest first. Those that have nothing are not named |
| ▾ on the chart | a release was published on this day. Its name is under the pointer too, below a line: it may explain the number, but it is not a part of it. Where there is little room, the releases are only counted |
| A period | the last 7, 30, 90 or 365 days, today included, or everything known |
| +18% | sum of the last complete days compared with as many days before. Shown only if nine days out of ten are known in both, for each of the repositories that are added; the days before a repository was created count as zero. For small numbers, the difference is shown instead, and from ten times more, the number of times: ×24 |
| “12 of 30 days” | only this part of the period is known |
| +12 beside or under a total | what was gained in the period |
| 12.3k, 1.2M | 12,300 and 1,200,000: where there is little room, numbers from 10,000 on have three digits |
| All repositories | sum of the followed repositories. Visitors may be counted once in each |
| “1 of 2 repositories before 13 Jun” | the other one is known since that day only. A total uses its first known value for the days before, so that its arrival does not look like a growth; nothing is added to the views and the clones. These days are pale, or a dashed line |

A bar is pale when it is not complete: the week or the month is not over, it began before the period, a day is unknown or may still change, or a repository is missing. A number is pale when some days of the period, or some repositories, are missing in it.

The sites that send visitors and the pages that they read are those of the last 14 days, with the numbers of GitHub. If they could not be read for a while, their date is shown.

Move the pointer over a figure or over the chart to see the exact numbers and what must be known to read them. On the chart, the arrow keys do the same.

Days are those of GitHub, in UTC. Weeks start on Monday.

## What needs your attention

| Item | Leaves the list when |
| --- | --- |
| Someone asks for your review | you reviewed it, or it is closed |
| An issue or a pull request is assigned to you | it is closed, or no longer assigned |
| The tests of the default branch failed | they pass |
| An issue, a pull request or a comment from outside waits for an answer | you or another maintainer answered, or it is closed, transferred or deleted |

What comes from people is first. When the tests failed in several repositories, they are one line, which unfolds. **Done** hides an item until something new happens to it; **Undo** brings the last one back, then the one before. Messages of robots and of the maintainers are ignored. The first time, only the last 90 days are read. The messages are read in the repositories that you maintain, not in those of other people.

## Your data

- **Export** (Preferences › Data) writes one archive: the database, and CSV tables that any spreadsheet opens. An unknown number is an empty cell.
- **Import** adds an export of another computer, or the database of the [former program](../CHANGELOG.md). It first says what it would add, then makes a copy of your history. For each day the best known figures are kept, so nothing is counted twice, whatever the order and the number of imports. An export that is damaged, or that holds an impossible value, is refused as a whole, and your history does not change. If the file holds repositories that you do not follow here, the window names them: tick them in Preferences › Repositories to see them.
- A repository that was renamed or transferred keeps its history. If GitHub does not find a repository any more, its history is kept and it is shown crossed out. For a private repository, it may be that your sign-in does not see it any more: GitHub gives the same answer.
- **A copy is made once a day**, after a collection, and it is read again before it is kept. There are two or three of them: the last one, one that is between one and two weeks old, and the one that will take its place.
- If the history is damaged or missing, whoever finds it, the window or the daily collection, puts the last good copy in its place, and the window says so. The damaged file is renamed, never deleted: Preferences › Data tells where it is. The next collection reads again what is missing since the copy: the traffic of the last 14 days, the stars, forks, issues, pull requests, releases and messages. The downloads, the watchers and the referring sites of the days between are lost, and what you did since the copy, such as **Done** or the choice of a repository, may have to be done again.
- Without any good copy, a new history is started, and the window says that too. Settings that are damaged are renamed as well.
- **To forget a repository** (Preferences › Data) erases its history and stops following it. It is refused during a collection. The daily copies hold it for two more weeks at most; those made before an import and the damaged files hold it until you delete them.
- **To start again from nothing**, close the window, then delete `history.sqlite3` and the folder `backups/` beside it: a history that is deleted alone comes back from its last copy. The settings stay.

## Files

| What | Where |
| --- | --- |
| History | `~/.local/share/github-project-monitor/history.sqlite3` |
| Daily copies, and those made before an import | `~/.local/share/github-project-monitor/backups/` |
| Damaged histories, which the program does not use any more | `~/.local/share/github-project-monitor/history-damaged-….sqlite3` |
| Settings, and what the windows showed last | `~/.config/github-project-monitor/settings.json`, or `settings-damaged.json` for damaged ones |
| Daily collection | `github-project-monitor.timer` of systemd, or one line of your crontab |
| Progress of a collection, and how long GitHub worked for it in the last minute | `~/.local/state/github-project-monitor/` |
| Clones that were found | `~/.cache/github-project-monitor/` |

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
- **The clone cannot be pulled**: the button is only there when nothing can be mixed or lost. See [local clones](#local-clones).
- **A clone is not found**, or not the right one: see [local clones](#local-clones).
- **No notification comes**: press **Show an example** in Preferences › Notifications. If you do not see it, look at the settings of your desktop. If you do, see [notifications](#notifications) for the days without one.
