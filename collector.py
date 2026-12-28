#!/usr/bin/env python3
"""Collect public repository metadata and the GitHub 14-day traffic window."""
from __future__ import annotations
import argparse, datetime as dt, json, os, sqlite3, subprocess, sys, time
from pathlib import Path
import requests

APP_DIR = Path(__file__).resolve().parent
DB = APP_DIR / "data" / "github_monitor.sqlite3"
API = "https://api.github.com"
OWNER = "Helioth"
SESSION = requests.Session()
SESSION.headers.update({"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"GitHub-Project-Monitor/1.0"})

def token():
    try:
        return subprocess.check_output(["gh","auth","token"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return os.environ.get("GITHUB_TOKEN","")

def api(path, params=None):
    response = SESSION.get(API + path, params=params, timeout=25)
    if response.status_code in (403,404):
        return None
    response.raise_for_status()
    return response.json()

def init_db(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS repositories (
      full_name TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, html_url TEXT,
      default_branch TEXT, stars INTEGER, watchers INTEGER, forks INTEGER, open_issues INTEGER,
      open_pulls INTEGER, archived INTEGER, updated_at TEXT, pushed_at TEXT, visibility TEXT,
      traffic_available INTEGER, last_collected TEXT
    );
    CREATE TABLE IF NOT EXISTS traffic_daily (
      full_name TEXT NOT NULL, day TEXT NOT NULL, views INTEGER, uniques INTEGER,
      clones INTEGER, clone_uniques INTEGER, PRIMARY KEY(full_name,day)
    );
    CREATE TABLE IF NOT EXISTS snapshots (
      full_name TEXT NOT NULL, collected_on TEXT NOT NULL, release_downloads INTEGER,
      open_issues INTEGER, open_pulls INTEGER, stars INTEGER, watchers INTEGER, forks INTEGER,
      PRIMARY KEY(full_name,collected_on)
    );
    CREATE TABLE IF NOT EXISTS collection_runs (
      collected_at TEXT PRIMARY KEY, repositories INTEGER, traffic_repositories INTEGER, errors TEXT
    );
    """)
    conn.commit()

def collect():
    tok = token()
    if not tok:
        raise RuntimeError("GitHub CLI authentication not found. Run: gh auth login")
    SESSION.headers["Authorization"] = "Bearer " + tok
    now = dt.datetime.now(dt.timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    today = now.date().isoformat()
    conn = sqlite3.connect(DB)
    init_db(conn)
    repos = []
    page = 1
    while True:
        batch = api(f"/users/{OWNER}/repos", {"type":"owner","sort":"updated","per_page":100,"page":page})
        if not batch: break
        repos.extend([r for r in batch if not r.get("private", True)])
        if len(batch) < 100: break
        page += 1
    traffic_ok = 0
    errors = []
    for repo in repos:
        full = repo["full_name"]
        try:
            issues = api(f"/repos/{full}/issues", {"state":"open","per_page":100})
            pulls = api(f"/repos/{full}/pulls", {"state":"open","per_page":100})
            open_issues = sum(1 for x in (issues or []) if "pull_request" not in x)
            open_pulls = len(pulls or [])
            releases = api(f"/repos/{full}/releases", {"per_page":100}) or []
            downloads = sum(a.get("download_count",0) for rel in releases for a in rel.get("assets",[]))
            views = api(f"/repos/{full}/traffic/views")
            clones = api(f"/repos/{full}/traffic/clones")
            traffic_available = views is not None and clones is not None
            if traffic_available:
                traffic_ok += 1
                clone_by_day = {x["timestamp"][:10]:x for x in clones.get("clones",[])}
                for item in views.get("views",[]):
                    day = item["timestamp"][:10]
                    clone = clone_by_day.get(day,{})
                    conn.execute("""INSERT INTO traffic_daily VALUES(?,?,?,?,?,?)
                      ON CONFLICT(full_name,day) DO UPDATE SET views=excluded.views,uniques=excluded.uniques,
                      clones=excluded.clones,clone_uniques=excluded.clone_uniques""",
                      (full,day,item.get("count",0),item.get("uniques",0),clone.get("count",0),clone.get("uniques",0)))
            conn.execute("""INSERT INTO repositories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(full_name) DO UPDATE SET name=excluded.name,description=excluded.description,
              html_url=excluded.html_url,default_branch=excluded.default_branch,stars=excluded.stars,
              watchers=excluded.watchers,forks=excluded.forks,open_issues=excluded.open_issues,
              open_pulls=excluded.open_pulls,archived=excluded.archived,updated_at=excluded.updated_at,
              pushed_at=excluded.pushed_at,visibility=excluded.visibility,traffic_available=excluded.traffic_available,
              last_collected=excluded.last_collected""",
              (full,repo["name"],repo.get("description"),repo["html_url"],repo.get("default_branch"),
               repo.get("stargazers_count",0),repo.get("subscribers_count",0),repo.get("forks_count",0),
               open_issues,open_pulls,int(repo.get("archived",False)),repo.get("updated_at"),repo.get("pushed_at"),
               repo.get("visibility","public"),int(traffic_available),stamp))
            conn.execute("""INSERT INTO snapshots VALUES(?,?,?,?,?,?,?,?)
              ON CONFLICT(full_name,collected_on) DO UPDATE SET release_downloads=excluded.release_downloads,
              open_issues=excluded.open_issues,open_pulls=excluded.open_pulls,stars=excluded.stars,
              watchers=excluded.watchers,forks=excluded.forks""",
              (full,today,downloads,open_issues,open_pulls,repo.get("stargazers_count",0),
               repo.get("subscribers_count",0),repo.get("forks_count",0)))
            conn.commit()
            print(f"OK {full}: {open_issues} issues, {open_pulls} PRs, {downloads} release downloads; traffic {'yes' if traffic_available else 'unavailable'}")
        except Exception as exc:
            errors.append(f"{full}: {exc}")
            print(f"ERROR {full}: {exc}", file=sys.stderr)
    conn.execute("INSERT OR REPLACE INTO collection_runs VALUES(?,?,?,?)",
                 (stamp,len(repos),traffic_ok,"\n".join(errors)))
    conn.commit()
    conn.close()
    print(f"Collected {len(repos)} public repositories; traffic available for {traffic_ok}.")
    return len(repos)

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--once",action="store_true",help="collect once and exit")
    parser.parse_args()
    DB.parent.mkdir(parents=True,exist_ok=True)
    collect()
