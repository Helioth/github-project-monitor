#!/usr/bin/env python3
"""GTK 3 desktop dashboard for GitHub Project Monitor."""
import datetime as dt
import sqlite3, subprocess, threading
from pathlib import Path
import gi
gi.require_version("Gtk","3.0")
from gi.repository import Gtk, GLib, GdkPixbuf

APP_DIR=Path(__file__).resolve().parent
DB=APP_DIR/"data"/"github_monitor.sqlite3"
COLLECTOR=APP_DIR/"collector.py"

class Monitor(Gtk.Window):
    def __init__(self):
        super().__init__(title="GitHub Project Monitor")
        self.set_default_size(1120,700)
        self.set_border_width(14)
        self.connect("destroy",Gtk.main_quit)
        root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        self.add(root)
        header=Gtk.Box(spacing=10)
        title=Gtk.Label()
        title.set_markup("<span size='xx-large' weight='bold'>GitHub Project Monitor</span>")
        title.set_xalign(0)
        header.pack_start(title,True,True,0)
        self.refresh_btn=Gtk.Button(label="↻  Refresh now")
        self.refresh_btn.connect("clicked",self.refresh)
        header.pack_end(self.refresh_btn,False,False,0)
        root.pack_start(header,False,False,0)
        self.status=Gtk.Label(label="Local history is stored in SQLite. Traffic is available only when GitHub grants repository admin access.")
        self.status.set_xalign(0); self.status.get_style_context().add_class("dim-label")
        root.pack_start(self.status,False,False,0)
        self.summary=Gtk.Label()
        self.summary.set_xalign(0)
        root.pack_start(self.summary,False,False,4)
        paned=Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        root.pack_start(paned,True,True,0)
        self.store=Gtk.ListStore(str,str,int,int,int,int,int,int,str)
        tree=Gtk.TreeView(model=self.store)
        self.store_tree=tree
        columns=[("Repository",0),("Stars",2),("Watchers",3),("Forks",4),("Issues",5),("PRs",6),("Downloads",7)]
        for label,col in columns:
            renderer=Gtk.CellRendererText()
            tv=Gtk.TreeViewColumn(label,renderer,text=col)
            tv.set_resizable(True); tv.set_sort_column_id(col)
            tree.append_column(tv)
        tree.get_selection().connect("changed",self.selected)
        scroll=Gtk.ScrolledWindow(); scroll.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC); scroll.add(tree)
        paned.pack1(scroll,True,False)
        self.details=Gtk.TextView(); self.details.set_editable(False); self.details.set_cursor_visible(False); self.details.set_wrap_mode(Gtk.WrapMode.WORD)
        self.details.get_buffer().set_text("Select a repository to inspect its metrics.")
        detail_scroll=Gtk.ScrolledWindow(); detail_scroll.add(self.details)
        paned.pack2(detail_scroll,True,False)
        paned.set_position(650)
        footer=Gtk.Box(spacing=8)
        self.open_btn=Gtk.Button(label="Open selected repository")
        self.open_btn.connect("clicked",self.open_repo)
        footer.pack_start(self.open_btn,False,False,0)
        self.open_profile=Gtk.Button(label="Open GitHub profile")
        self.open_profile.connect("clicked",lambda *_: subprocess.Popen(["xdg-open","https://github.com/Helioth"]))
        footer.pack_start(self.open_profile,False,False,0)
        root.pack_start(footer,False,False,0)
        self.load_data()

    def connect_db(self):
        return sqlite3.connect(DB)

    def load_data(self):
        self.store.clear()
        if not DB.exists():
            self.summary.set_text("No data collected yet. Click Refresh now.")
            return
        con=self.connect_db()
        repos=con.execute("SELECT r.full_name,r.name,r.stars,r.watchers,r.forks,r.open_issues,r.open_pulls,COALESCE(s.release_downloads,0),r.traffic_available FROM repositories r LEFT JOIN (SELECT full_name,MAX(collected_on) d FROM snapshots GROUP BY full_name) x ON x.full_name=r.full_name LEFT JOIN snapshots s ON s.full_name=x.full_name AND s.collected_on=x.d ORDER BY r.name").fetchall()
        totals=[sum((x[i] or 0) for x in repos) for i in range(2,8)]
        for x in repos: self.store.append([*x[:8],str(x[8])])
        traffic=sum(1 for x in repos if x[8])
        run=con.execute("SELECT collected_at FROM collection_runs ORDER BY collected_at DESC LIMIT 1").fetchone()
        con.close()
        last=run[0] if run else "never"
        self.summary.set_markup(f"<b>{len(repos)} public repositories</b>   •   {totals[0]} stars   •   {totals[1]} watchers   •   {totals[2]} forks   •   {totals[3]} open issues   •   {totals[4]} open PRs   •   {totals[5]} release downloads")
        self.status.set_text(f"Last collection: {last} UTC   |   Traffic access: {traffic}/{len(repos)} repositories. GitHub's traffic API exposes a rolling 14-day window.")

    def selected(self,selection):
        model,it=selection.get_selected()
        if not it: return
        full=model[it][0]
        con=self.connect_db()
        r=con.execute("SELECT * FROM repositories WHERE full_name=?",(full,)).fetchone()
        daily=con.execute("SELECT day,views,uniques,clones,clone_uniques FROM traffic_daily WHERE full_name=? ORDER BY day DESC LIMIT 14",(full,)).fetchall()
        snaps=con.execute("SELECT collected_on,release_downloads,stars,watchers,forks FROM snapshots WHERE full_name=? ORDER BY collected_on DESC LIMIT 30",(full,)).fetchall()
        con.close()
        lines=[f"{r[0]}",r[2] or "No description",r[3] or "", "",f"Stars: {r[5]}   Watchers: {r[6]}   Forks: {r[7]}",f"Open issues: {r[8]}   Open pull requests: {r[9]}",f"Archived: {'yes' if r[10] else 'no'}",f"Last push: {r[12]}",f"Traffic API access: {'available' if r[14] else 'unavailable (repository admin permission required)'}",""]
        lines.append("DAILY TRAFFIC (GitHub rolling 14-day data)")
        if daily:
            lines.extend([f"{d}: {v or 0} views ({u or 0} unique), {c or 0} clones ({cu or 0} unique)" for d,v,u,c,cu in daily])
        else: lines.append("No traffic observations collected.")
        lines.extend(["","RELEASE DOWNLOADS (cumulative snapshots)"])
        lines.extend([f"{d}: {n} downloads" for d,n,*_ in snaps] or ["No release assets recorded."])
        lines.extend(["","Note: clones are not installations; release asset downloads are not proof of execution. GitHub does not expose individual visitor identities."])
        self.details.get_buffer().set_text("\n".join(lines))

    def selected_full(self):
        model,it=self.get_tree_selection().get_selected()
        return model[it][0] if it else None
    def get_tree_selection(self):
        # The first TreeView is the only selectable view in this window.
        return self.store_tree.get_selection()
    def open_repo(self,*_):
        full=self.selected_full()
        if full: subprocess.Popen(["xdg-open","https://github.com/"+full])
    def refresh(self,*_):
        self.refresh_btn.set_sensitive(False); self.status.set_text("Collecting repository metadata and traffic from GitHub…")
        def work():
            try:
                p=subprocess.run(["/usr/bin/python3",str(COLLECTOR),"--once"],capture_output=True,text=True,timeout=240)
                result=(p.returncode,p.stdout,p.stderr)
            except Exception as e: result=(1,"",str(e))
            GLib.idle_add(self.finish_refresh,result)
        threading.Thread(target=work,daemon=True).start()
    def finish_refresh(self,result):
        code,out,err=result
        self.refresh_btn.set_sensitive(True); self.load_data()
        self.status.set_text((out.strip() or err.strip() or "Collection finished")[-1200:])
        return False

if __name__=="__main__":
    win=Monitor(); win.show_all(); Gtk.main()
