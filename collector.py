#!/usr/bin/env python3
"""Collect GitHub repository metrics, actionable work, community activity and alerts."""
from __future__ import annotations
import argparse, datetime as dt, json, os, sqlite3, subprocess, sys
from pathlib import Path
import requests

APP_DIR = Path(__file__).resolve().parent
DB = APP_DIR / "data" / "github_monitor.sqlite3"
API = "https://api.github.com"
OWNER = "Helioth"
SESSION = requests.Session()
SESSION.headers.update({"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"GitHub-Project-Monitor/2.0"})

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
    CREATE TABLE IF NOT EXISTS action_items (
      full_name TEXT NOT NULL, item_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT,
      url TEXT, actor TEXT, updated_at TEXT, reason TEXT,
      PRIMARY KEY(full_name,item_id,kind)
    );
    CREATE TABLE IF NOT EXISTS contributors (
      full_name TEXT NOT NULL, login TEXT NOT NULL, contributions INTEGER,
      avatar_url TEXT, html_url TEXT, collected_on TEXT NOT NULL,
      PRIMARY KEY(full_name,login,collected_on)
    );
    CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL,
      event_type TEXT NOT NULL, event_id TEXT NOT NULL, title TEXT, body TEXT,
      actor TEXT, url TEXT, created_at TEXT, is_read INTEGER NOT NULL DEFAULT 0,
      UNIQUE(full_name,event_type,event_id)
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
    previous = conn.execute("SELECT collected_at FROM collection_runs ORDER BY collected_at DESC LIMIT 1").fetchone()
    since = previous[0] if previous else None
    me = api("/user") or {}
    login = me.get("login", OWNER)
    repos, page = [], 1
    while True:
        batch = api(f"/users/{OWNER}/repos", {"type":"owner","sort":"updated","per_page":100,"page":page})
        if not batch: break
        repos.extend([r for r in batch if not r.get("private", True)])
        if len(batch) < 100: break
        page += 1
    traffic_ok, errors = 0, []
    for repo in repos:
        full = repo["full_name"]
        try:
            issues = api(f"/repos/{full}/issues", {"state":"open","sort":"updated","direction":"desc","per_page":100}) or []
            pulls = api(f"/repos/{full}/pulls", {"state":"open","sort":"updated","direction":"desc","per_page":100}) or []
            issues_only = [x for x in issues if "pull_request" not in x]
            open_issues, open_pulls = len(issues_only), len(pulls)
            # Actionable items are explicit assignments or review requests to the authenticated account.
            conn.execute("DELETE FROM action_items WHERE full_name=?", (full,))
            for item in issues_only:
                assignees = [a.get("login","").lower() for a in item.get("assignees",[])]
                if login.lower() in assignees:
                    conn.execute("INSERT OR REPLACE INTO action_items VALUES(?,?,?,?,?,?,?,?)",
                        (full,str(item["number"]),"assigned_issue",item.get("title"),item.get("html_url"),
                         item.get("user",{}).get("login"),item.get("updated_at"),"Issue assigned to you"))
            for item in pulls:
                reviewers = [a.get("login","").lower() for a in item.get("requested_reviewers",[])]
                if login.lower() in reviewers:
                    conn.execute("INSERT OR REPLACE INTO action_items VALUES(?,?,?,?,?,?,?,?)",
                        (full,str(item["number"]),"review_requested",item.get("title"),item.get("html_url"),
                         item.get("user",{}).get("login"),item.get("updated_at"),"Review requested from you"))
            # New issues and pull requests since the previous successful collection.
            if since:
                for item in issues:
                    if item.get("created_at","") > since and item.get("user",{}).get("login","").lower() != login.lower():
                        kind = "pull_request_opened" if "pull_request" in item else "issue_opened"
                        conn.execute("""INSERT OR IGNORE INTO events(full_name,event_type,event_id,title,body,actor,url,created_at)
                          VALUES(?,?,?,?,?,?,?,?)""",
                          (full,kind,str(item["id"]),item.get("title"),(item.get("body") or "")[:1200],
                           item.get("user",{}).get("login"),item.get("html_url"),item.get("created_at")))
            # External comments since the last collection. First run establishes a baseline without alert spam.
            if since:
                comments = api(f"/repos/{full}/issues/comments", {"since":since,"per_page":100}) or []
                for c in comments:
                    actor = c.get("user",{}).get("login","")
                    if actor.lower() == login.lower(): continue
                    issue_url = c.get("issue_url","")
                    issue_number = issue_url.rsplit("/",1)[-1] if issue_url else ""
                    parent = next((x for x in issues if str(x.get("number")) == issue_number), None)
                    title = parent.get("title") if parent else f"Comment on issue/PR #{issue_number}"
                    conn.execute("""INSERT OR IGNORE INTO events(full_name,event_type,event_id,title,body,actor,url,created_at)
                      VALUES(?,?,?,?,?,?,?,?)""",
                      (full,"external_comment",str(c["id"]),title,(c.get("body") or "")[:1200],actor,
                       c.get("html_url"),c.get("created_at")))
            # Contributors: retain daily snapshots for later comparison.
            contribs = api(f"/repos/{full}/contributors", {"per_page":20}) or []
            for c in contribs:
                u=c.get("login")
                if u:
                    conn.execute("INSERT OR REPLACE INTO contributors VALUES(?,?,?,?,?,?)",
                        (full,u,c.get("contributions",0),c.get("avatar_url"),c.get("html_url"),today))
            releases = api(f"/repos/{full}/releases", {"per_page":100}) or []
            downloads = sum(a.get("download_count",0) for rel in releases for a in rel.get("assets",[]))
            views = api(f"/repos/{full}/traffic/views")
            clones = api(f"/repos/{full}/traffic/clones")
            traffic_available = views is not None and clones is not None
            if traffic_available:
                traffic_ok += 1
                clone_by_day = {x["timestamp"][:10]:x for x in clones.get("clones",[])}
                for item in views.get("views",[]):
                    day=item["timestamp"][:10]; clone=clone_by_day.get(day,{})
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
            print(f"OK {full}: {open_issues} issues, {open_pulls} PRs, {downloads} downloads; traffic {'yes' if traffic_available else 'unavailable'}")
        except Exception as exc:
            errors.append(f"{full}: {exc}")
            print(f"ERROR {full}: {exc}",file=sys.stderr)
    conn.execute("INSERT OR REPLACE INTO collection_runs VALUES(?,?,?,?)",
                 (stamp,len(repos),traffic_ok,"\n".join(errors)))
    conn.commit(); conn.close()
    print(f"Collected {len(repos)} public repositories; traffic available for {traffic_ok}.")
    return len(repos)

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--once",action="store_true",help="collect once and exit")
    parser.parse_args()
    DB.parent.mkdir(parents=True,exist_ok=True)
    collect()
