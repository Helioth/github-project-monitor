"""The command line: collection without a window, for a timer or a script."""

import argparse
import os
import sqlite3
import sys

from . import NAME, VERSION, config, environment, exchange, notify, schedule, signin, words
from .collect import collect
from .github import elsewhere
from .opening import open_history
from .store import TooRecent


def main(arguments=None):
    environment.prepare()
    parser = argparse.ArgumentParser(
        description=f"{NAME}: collection and history without the window.",
        epilog="Without any option, github_project_monitor.py opens the window, and collector.py collects once.",
    )
    parser.add_argument("--version", action="version", version=f"{NAME} {VERSION}")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--once", action="store_true", help="collect once and exit (the default)")
    action.add_argument("--status", action="store_true", help="tell what is known and when it was collected")
    action.add_argument("--export", metavar="FILE", help="write the whole history to a .zip file")
    action.add_argument("--import", metavar="FILE", dest="source", help="add the history of a file to this one")
    action.add_argument("--daily", metavar="HH:MM", help="collect every day at this time; “off” stops it")
    # For install.sh: they tell the folder of another copy, whose daily collection was left as it is
    action.add_argument("--renew-daily", action="store_true", help=argparse.SUPPRESS)
    action.add_argument("--remove-daily", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--replace", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-notification", action="store_true", help="with --once: no desktop notification")
    options = parser.parse_args(arguments)
    try:
        if options.status:
            return _status()
        if options.export:
            return _with_history(
                lambda store: (exchange.export(store, options.export), f"Written: {options.export}")[1]
            )
        if options.source:
            return _with_history(lambda store: str(exchange.merge(store, options.source)[0]))
        if options.daily:
            return _daily(options.daily)
        if options.renew_daily or options.remove_daily:
            found = schedule.renew(options.replace, keep=True) if options.renew_daily else schedule.remove()
            if found.foreign and not options.replace:
                print(os.path.dirname(found.program))
            return 0
        return _once(notifying=not options.no_notification)
    except (exchange.Unusable, schedule.Impossible, TooRecent, sqlite3.Error, OSError) as error:
        print(words.reason(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # Ctrl+C in a terminal
        print("Stopped.", file=sys.stderr)
        return 130  # what the shells say too


def _with_history(action):
    store = open_history()
    try:
        print(action(store))
    finally:
        store.close()
    return 0


def _daily(time):
    if time == "off":
        schedule.disable()
        print("The daily collection is off.")
    else:
        schedule.enable(time)
        sign_in = signin.find()
        more = signin.for_the_daily_collection(sign_in) if sign_in else ""
        print(f"The figures are now collected every day at {time}. {more}".strip())
    return 0


def _once(notifying):
    settings = config.load()
    if elsewhere():
        print(elsewhere(), file=sys.stderr)
    result = collect(settings)
    if result.busy:
        print("Another collection is already running.")
        return 0
    for name, what, reason in result.failures:
        print(f"{name}, {what}: {reason}", file=sys.stderr)
    if result.problem:
        print(result.problem, file=sys.stderr)
    print(f"Collected {result.collected} of {result.followed} repositories.")
    if result.collected and notifying and settings["notify"]:
        sys.stdout.flush()
        _notify(settings)
    return 1 if result.problem and not result.collected or result.failures and not result.collected else 0


def _notify(settings):
    """One notification for what is new since the last one."""
    store = open_history()
    try:
        followed = {row["id"] for row in store.repositories() if config.is_followed(row, settings, store.login())}
        items = notify.visible(store.attention(), followed, settings["notify_kinds"])
        news = notify.news(items)
        store.mark("notified", news)
    finally:
        store.close()
    if news:
        notify.send(*notify.text_of(news))


def _status():
    store = open_history()
    try:
        run, success = store.last_run(), store.last_success()
        print(f"History: {store.path}")
        for row in store.rows(
            "SELECT name, min(day) AS first, max(day) AS last, count(*) AS days,"
            " sum(views) AS views, sum(clones) AS clones"
            " FROM traffic JOIN repositories ON id = repository GROUP BY repository ORDER BY name"
        ):
            span = " to ".join(sorted({row["first"], row["last"]}))
            days, views, clones = (words.plural(row[f"{one}s"], one) for one in ("day", "view", "clone"))
            print(f"{row['name']}: {days} ({span}), {views}, {clones}")
        print(f"Last collection: {f'{success} (UTC)' if success else 'none is complete yet'}")
        for note in store.rows("SELECT text FROM notes"):  # the window will say it too
            print(note["text"])
        if run and run["problem"]:
            print(f"The last one stopped: {run['problem']}")
        for line in words.failures(store.last_failures()):
            print(f"Not read: {line}")
        daily = schedule.state()
        print(f"Daily collection: {f'every day at {daily.time}' if daily.time else 'off'}")
        if daily.broken:
            print(f"It does not work: its program is not there any more ({daily.program or 'unknown'}).")
        elif daily.foreign:
            print(f"It is that of another copy of the program: {daily.program}")
        elif daily.elsewhere:
            print(daily.elsewhere)
    finally:
        store.close()
    return 0
