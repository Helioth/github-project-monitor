"""An invented history, for the window tests and for the screenshots of the documentation."""

import random
from datetime import timedelta
from math import sin

import helpers  # noqa: F401  (tells where the program is)

from gpm.store import stamp, utc_now

NAMES = [
    "paper-lantern",
    "tide-clock",
    "small-forge",
    "night-train",
    "orchard",
    "pocket-atlas",
    "quiet-metronome",
    "seed-library",
]
TITLES = [
    "The clock stops at midnight",
    "Larger letters for the headings",
    "It starts slowly on an old computer",
    "Crash when the file is empty",
    "Could it work without a network?",
    "Translate the menus into Spanish",
    "Add a dark theme",
]
PEOPLE = [("alice", "bob"), ("carol", "dan"), ("erin", "frank")]


def fill(store, repositories=5, length=730, gap=(400, 440), organisation=False, long_names=False):
    """``length`` days of figures up to yesterday; ``gap`` was not collected (days ago)."""
    now = utc_now()
    chance = random.Random(7)
    read_at = stamp(now)
    with store.writing():
        for number in range(repositories):
            name = NAMES[number % len(NAMES)] + (f"-{number // len(NAMES) + 1}" if number >= len(NAMES) else "")
            if long_names and number % 3 == 1:
                name = f"{name}-with-a-name-that-goes-on-and-on-for-documentation-purposes"
            owner = "octo-guild" if organisation and number % 2 else "octo"
            _repository(store, chance, now, read_at, f"{owner}/{name}", 1000 + number, length, gap)
    store.save_run(read_at, read_at, "octo", repositories, repositories, None, [])


def _repository(store, chance, now, read_at, name, github_id, length, gap):
    today = now.date()
    size = chance.choice((1, 2, 5, 9))
    born = today - timedelta(days=length)
    number = store.save_repository(
        {
            "github_id": github_id, "node_id": f"R_{github_id}", "name": name, "created": born.isoformat(),
            "description": f"An invented project called {name.split('/')[1].replace('-', ' ')}", "branch": "main",
            "head": "c0ffee", "permission": "ADMIN", "private": int(github_id % 5 == 4), "no_traffic": "",
        }
    )  # fmt: skip
    stars, downloads, given = 0, 0, {}
    for ago in range(length, 0, -1):
        day = today - timedelta(days=ago)
        text = day.isoformat()
        growth = 0.4 + (length - ago) / length
        wave = 1.2 + 0.4 * sin(ago / 17) - (0.5 if day.weekday() >= 5 else 0)
        new = int(chance.random() < 0.06 * size * growth)
        stars += new
        given[text] = new
        downloads += int(chance.random() * size * growth * 2)
        if gap[0] <= ago < gap[1]:
            continue
        views = max(0, round(size * 4 * growth * wave + chance.gauss(0, size)))
        clones = max(0, round(size * growth + chance.gauss(0, 1)))
        store.connection.execute(
            "INSERT INTO traffic VALUES(?,?,?,?,?,?,?,?)",
            (number, text, views, (views + 1) // 3, clones, (clones + 1) // 2, read_at, read_at),
        )
        counts = {"stars": stars, "watchers": size, "forks": stars // 9, "downloads": downloads}
        # The messages of below: an issue was opened two days ago, and another one is older
        store.save_counts(
            number, text, {**counts, "issues": 1 + ago // 60 % 7 if ago > 2 else 2, "pulls": 1 + ago // 90 % 3}
        )
    store.save_past(number, {"stars": given}, "stars", today.isoformat())
    store.save_counts(number, today.isoformat(), {"stars": stars, "watchers": size, "forks": stars // 9, "issues": 2,
                                                  "pulls": 1, "downloads": downloads})  # fmt: skip
    for release, ago in enumerate(range(20, length, 170)):
        day = (today - timedelta(days=ago)).isoformat()
        store.connection.execute(
            "INSERT INTO releases VALUES(?,?,?,?)", (number, f"v{9 - release}.0", f"Version {9 - release}.0", day)
        )
    store.save_sources(number, "referrer", today.isoformat(), [
        ("Google", 41 * size, 22 * size), ("news.example", 12 * size, 9 * size),
        ("github.com", 7, 3), ("forum.example", 3, 2)])  # fmt: skip
    path = f"/{name}"
    store.save_sources(number, "page", today.isoformat(), [
        (path, 35 * size, 20 * size), (f"{path}/releases", 9 * size, 5 * size), (f"{path}/issues", 4, 2)])  # fmt: skip
    url = f"https://github.com/{name}/issues/7"
    title, author, other = TITLES[github_id % len(TITLES)], *PEOPLE[github_id % len(PEOPLE)]
    opened, commented = stamp(now - timedelta(days=2, hours=github_id % 40)), stamp(now - timedelta(hours=5 + size))
    events = [
        {"url": url, "kind": "issue", "title": title, "actor": author, "at": opened, "text": "Since the last version."},
        {"url": f"{url}#issuecomment-1", "kind": "comment", "title": title, "actor": other, "at": commented,
         "text": "Same here."},
    ]  # fmt: skip
    waiting = {}
    if github_id % 4 == 1:
        waiting[url] = {"url": url, "repository": number, "name": name, "at": commented, "actor": other,
                        "title": f"commented on “{title}”"}  # fmt: skip
    store.save_activity(number, "issue", events, waiting, read_at)
    store.save_activity(number, "pull", [], {}, read_at)
    if github_id % 4 == 0:
        failed = {"url": f"https://github.com/{name}/commit/c0ffee/checks", "repository": number, "name": name,
                  "title": "main", "actor": None, "at": stamp(now - timedelta(hours=3))}  # fmt: skip
        store.replace_attention("failed", [failed], number)
