#!/usr/bin/env python3
"""GTK 3 desktop dashboard for GitHub Project Monitor."""
import datetime as dt
import os, re, sqlite3, subprocess, threading, webbrowser
from pathlib import Path
import gi
gi.require_version("Gtk","3.0")
from gi.repository import Gtk, GLib, Gdk, Pango
import cairo

APP_DIR=Path(__file__).resolve().parent
APP_VERSION="2.0"
APP_NAME=f"GitHub Project Monitor — v{APP_VERSION}"
DB=APP_DIR/"data"/"github_monitor.sqlite3"
COLLECTOR=APP_DIR/"collector.py"
OWNER="Helioth"
WORKSPACE=Path.home()/".config/Code/User/workspaces/Projets.code-workspace"
ROOTS=[Path.home()/"Applications",Path.home()/".local/share",Path.home()/"Documents/amiga/productions"]
PERIODS={"30 jours":30,"90 jours":90,"365 jours":365}

def run(args,cwd=None,timeout=30):
    try:
        return subprocess.run(args,cwd=cwd,text=True,capture_output=True,timeout=timeout)
    except Exception as exc:
        return subprocess.CompletedProcess(args,1,"",str(exc))

class Monitor(Gtk.Window):
    def __init__(self):
        super().__init__(title=APP_NAME)
        self.set_default_size(1420,850); self.set_border_width(10)
        self.connect("destroy",Gtk.main_quit)
        self.repo_paths=self.discover_local_repos()
        self.current_repo=None
        root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8); self.add(root)
        root.pack_start(self.make_menubar(),False,False,0)
        header=Gtk.Box(spacing=10)
        title=Gtk.Label(); title.set_markup("<span size='xx-large' weight='bold'>GitHub Project Monitor</span>"); title.set_xalign(0)
        header.pack_start(title,True,True,0)
        self.refresh_btn=Gtk.Button(label="↻  Refresh now"); self.refresh_btn.connect("clicked",self.refresh)
        header.pack_end(self.refresh_btn,False,False,0)
        root.pack_start(header,False,False,0)
        self.status=Gtk.Label(label=""); self.status.set_xalign(0); self.status.set_line_wrap(True)
        self.status.get_style_context().add_class("dim-label"); root.pack_start(self.status,False,False,0)
        self.summary=Gtk.Label(); self.summary.set_xalign(0); root.pack_start(self.summary,False,False,3)
        paned=Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL); root.pack_start(paned,True,True,0)
        left=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5)
        self.filter=Gtk.SearchEntry(); self.filter.set_placeholder_text("Filter repositories…"); self.filter.connect("search-changed",self.filter_rows)
        left.pack_start(self.filter,False,False,0)
        self.store=Gtk.ListStore(str,str,int,int,int,int,int,int,str,str)
        self.filtered=self.store.filter_new(); self.filtered.set_visible_func(self.visible_row)
        self.tree=Gtk.TreeView(model=self.filtered); self.tree.get_selection().connect("changed",self.selected)
        cols=[("Repository",0),("Action",8),("Stars",2),("Watchers",3),("Forks",4),("Issues",5),("PRs",6),("Downloads",7)]
        for label,col in cols:
            rend=Gtk.CellRendererText()
            if col==8: rend.set_property("weight",Pango.Weight.BOLD)
            c=Gtk.TreeViewColumn(label,rend,text=col); c.set_resizable(True); c.set_sort_column_id(col); c.set_min_width(75)
            self.tree.append_column(c)
        scroll=Gtk.ScrolledWindow(); scroll.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC); scroll.add(self.tree)
        left.pack_start(scroll,True,True,0)
        paned.pack1(left,True,False)
        self.notebook=Gtk.Notebook(); paned.pack2(self.notebook,True,False); paned.set_position(660)
        self.overview=Gtk.TextView(); self.overview.set_editable(False); self.overview.set_cursor_visible(False); self.overview.set_wrap_mode(Gtk.WrapMode.WORD)
        self.add_page(self.overview,"Overview")
        chartbox=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        controls=Gtk.Box(spacing=8)
        self.period=Gtk.ComboBoxText()
        for p in PERIODS:self.period.append_text(p)
        self.period.set_active(1); self.period.connect("changed",lambda *_:self.chart.queue_draw())
        self.metric=Gtk.ComboBoxText()
        for p in ["Views","Clones","Stars","Release downloads"]:self.metric.append_text(p)
        self.metric.set_active(0); self.metric.connect("changed",lambda *_:self.chart.queue_draw())
        controls.pack_start(Gtk.Label(label="Period:"),False,False,0); controls.pack_start(self.period,False,False,0)
        controls.pack_start(Gtk.Label(label="Metric:"),False,False,0); controls.pack_start(self.metric,False,False,0)
        chartbox.pack_start(controls,False,False,0)
        self.chart=Gtk.DrawingArea(); self.chart.set_size_request(650,340); self.chart.connect("draw",self.draw_chart)
        chartbox.pack_start(self.chart,True,True,0); self.notebook.append_page(chartbox,Gtk.Label(label="History"))
        self.community=Gtk.TextView(); self.community.set_editable(False); self.community.set_cursor_visible(False); self.community.set_wrap_mode(Gtk.WrapMode.WORD)
        self.add_page(self.community,"Community")
        eventsbox=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5)
        self.events=Gtk.TextView(); self.events.set_editable(False); self.events.set_cursor_visible(False); self.events.set_wrap_mode(Gtk.WrapMode.WORD)
        es=Gtk.ScrolledWindow(); es.add(self.events); eventsbox.pack_start(es,True,True,0)
        eb=Gtk.Box(spacing=6); self.read_btn=Gtk.Button(label="Mark all alerts as read"); self.read_btn.connect("clicked",self.mark_read)
        eb.pack_end(self.read_btn,False,False,0); eventsbox.pack_start(eb,False,False,0)
        self.notebook.append_page(eventsbox,Gtk.Label(label="Activity & alerts"))
        footer=Gtk.Box(spacing=7)
        for label,cb in [("Open GitHub",self.open_github),("Open in VS Code",self.open_code),("Claude Code",self.open_claude)]:
            b=Gtk.Button(label=label); b.connect("clicked",cb); footer.pack_start(b,False,False,0)
        root.pack_start(footer,False,False,0)
        self.load_data()

    def add_page(self,widget,label):
        sw=Gtk.ScrolledWindow(); sw.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC); sw.add(widget)
        self.notebook.append_page(sw,Gtk.Label(label=label))

    def make_menubar(self):
        bar=Gtk.MenuBar()
        def menu(label,items):
            top=Gtk.MenuItem(label=label); m=Gtk.Menu()
            for text,cb in items:
                if text is None:m.append(Gtk.SeparatorMenuItem()); continue
                item=Gtk.MenuItem(label=text); item.connect("activate",lambda *_ ,f=cb:f()); m.append(item)
            top.set_submenu(m); bar.append(top)
        menu("File",[("Refresh data",self.refresh),("Mark alerts as read",self.mark_read),(None,None),("Quit",Gtk.main_quit)])
        menu("Repository",[("Open on GitHub",self.open_github),("Open in VS Code",self.open_code),("Open Claude Code here",self.open_claude),
            (None,None),("Version history (commits)",self.show_history),("Releases and tags",self.show_releases),
            ("Issues",lambda:self.open_repo_page("issues")),("Pull requests",lambda:self.open_repo_page("pulls"))])
        menu("View",[("Overview",lambda:self.notebook.set_current_page(0)),("Historical charts",lambda:self.notebook.set_current_page(1)),
            ("Community",lambda:self.notebook.set_current_page(2)),("Activity and alerts",lambda:self.notebook.set_current_page(3))])
        menu("Tools",[("Check for application updates",self.check_updates),("Install application update",self.update_app),
            (None,None),("Check updates for all local repositories",self.fetch_all),
            ("Update selected repository",self.update_selected_repo)])
        menu("Help",[("Open README",self.open_readme),("About",self.about)])
        return bar

    def discover_local_repos(self):
        found={}
        for root in ROOTS:
            if not root.exists():continue
            for gitdir in root.glob("**/.git"):
                if not gitdir.is_dir():continue
                path=gitdir.parent
                r=run(["git","remote","get-url","origin"],cwd=path,timeout=5)
                if r.returncode:continue
                url=r.stdout.strip().removesuffix(".git")
                m=re.search(r"github\.com[:/]([^/]+/[^/]+)$",url)
                if m:found[m.group(1).lower()]=path
        return found

    def selected_full(self):
        model,it=self.tree.get_selection().get_selected()
        return model[it][0] if it else None

    def selected_path(self):
        full=self.selected_full()
        return self.repo_paths.get(full.lower()) if full else None

    def connect_db(self):return sqlite3.connect(DB)

    def load_data(self):
        self.store.clear()
        if not DB.exists():self.summary.set_text("No data collected yet. Click Refresh now.");return
        con=self.connect_db()
        repos=con.execute("""SELECT r.full_name,r.name,r.stars,r.watchers,r.forks,r.open_issues,r.open_pulls,
          COALESCE(s.release_downloads,0),COALESCE(a.n,0),r.traffic_available
          FROM repositories r LEFT JOIN (SELECT full_name,MAX(collected_on) d FROM snapshots GROUP BY full_name) x
          ON x.full_name=r.full_name LEFT JOIN snapshots s ON s.full_name=x.full_name AND s.collected_on=x.d
          LEFT JOIN (SELECT full_name,COUNT(*) n FROM action_items GROUP BY full_name) a ON a.full_name=r.full_name
          ORDER BY r.name""").fetchall()
        totals=[sum((x[i] or 0) for x in repos) for i in range(2,8)]
        for x in repos:
            alert=("ACTION REQUIRED" if x[8] else "—")
            self.store.append([*x[:8],alert,str(x[9])])
        traffic=sum(1 for x in repos if x[9])
        runrow=con.execute("SELECT collected_at FROM collection_runs ORDER BY collected_at DESC LIMIT 1").fetchone()
        unread=con.execute("SELECT COUNT(*) FROM events WHERE is_read=0").fetchone()[0]
        action=con.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
        con.close()
        self.summary.set_markup(f"<b>{len(repos)} public repositories</b>   •   {totals[0]} stars   •   {totals[1]} watchers   •   {totals[2]} forks   •   {totals[3]} issues   •   {totals[4]} PRs   •   {totals[5]} release downloads")
        self.status.set_text(f"Last collection: {runrow[0] if runrow else 'never'} UTC   |   Traffic: {traffic}/{len(repos)}   |   <b>{action} explicit action(s) required</b>   |   {unread} unread alert(s)")
        self.status.set_use_markup(True)
        self.refresh_events()
        if self.current_repo:self.show_repo(self.current_repo)

    def visible_row(self,model,it,data=None):
        q=self.filter.get_text().strip().lower()
        return not q or q in model[it][0].lower()

    def filter_rows(self,*_):self.filtered.refilter()

    def selected(self,selection):
        model,it=selection.get_selected()
        if not it:return
        self.current_repo=model[it][0]; self.show_repo(self.current_repo); self.chart.queue_draw()

    def show_repo(self,full):
        self.current_repo=full
        con=self.connect_db()
        r=con.execute("SELECT * FROM repositories WHERE full_name=?",(full,)).fetchone()
        if not r:con.close();return
        actions=con.execute("SELECT kind,title,url,actor,updated_at,reason FROM action_items WHERE full_name=? ORDER BY updated_at DESC",(full,)).fetchall()
        events=con.execute("SELECT event_type,title,actor,created_at,url FROM events WHERE full_name=? ORDER BY created_at DESC LIMIT 15",(full,)).fetchall()
        daily=con.execute("SELECT day,views,uniques,clones,clone_uniques FROM traffic_daily WHERE full_name=? ORDER BY day",(full,)).fetchall()
        snaps=con.execute("SELECT collected_on,release_downloads,stars,watchers,forks FROM snapshots WHERE full_name=? ORDER BY collected_on",(full,)).fetchall()
        contrib=con.execute("""SELECT login,MAX(contributions),html_url FROM contributors WHERE full_name=? AND collected_on=(SELECT MAX(collected_on) FROM contributors WHERE full_name=?) GROUP BY login ORDER BY 2 DESC LIMIT 20""",(full,full)).fetchall()
        con.close()
        lines=[full,r[2] or "No description",r[3] or "","",f"Stars: {r[5]}   Watchers: {r[6]}   Forks: {r[7]}",
          f"Open issues: {r[8]}   Open pull requests: {r[9]}",f"Last push: {r[12]}",
          f"Traffic API: {'available' if r[14] else 'unavailable (admin permission required)'}",
          f"Local clone: {self.repo_paths.get(full.lower(),'not found')}", "", "ACTION REQUIRED"]
        lines += ([f"• {a[5]} — {a[1]} (by {a[3]})" for a in actions] if actions else ["No issue assignment or review request currently requires your action."])
        lines += ["","Historical data is shown in the History tab. GitHub traffic is a rolling 14-day window; locally collected daily samples extend it over time.",
          "","Recent external activity"]
        lines += ([f"• {e[0]} — {e[1]} | {e[2]} | {e[3]}" for e in events] if events else ["No new external activity recorded."])
        self.overview.get_buffer().set_text("\n".join(lines))
        cl=["TOP CONTRIBUTORS"]
        cl += ([f"{c[0]} — {c[1]} contribution(s)  {c[2]}" for c in contrib] if contrib else ["No contributor data available."])
        cl += ["","ACTION ITEMS"]
        cl += ([f"{a[5]}: {a[1]} — {a[2]}" for a in actions] if actions else ["None"])
        self.community.get_buffer().set_text("\n".join(cl))
        self.chart.queue_draw()

    def chart_rows(self):
        if not self.current_repo:return []
        days=PERIODS.get(self.period.get_active_text(),90)
        cutoff=(dt.date.today()-dt.timedelta(days=days)).isoformat()
        con=self.connect_db(); metric=self.metric.get_active_text()
        if metric in ("Views","Clones"):
            col="views" if metric=="Views" else "clones"
            rows=con.execute(f"SELECT day,{col} FROM traffic_daily WHERE full_name=? AND day>=? ORDER BY day",(self.current_repo,cutoff)).fetchall()
        else:
            col="stars" if metric=="Stars" else "release_downloads"
            rows=con.execute(f"SELECT collected_on,{col} FROM snapshots WHERE full_name=? AND collected_on>=? ORDER BY collected_on",(self.current_repo,cutoff)).fetchall()
        con.close();return rows

    def draw_chart(self,widget,cr):
        alloc=widget.get_allocation(); w,h=alloc.width,alloc.height
        cr.set_source_rgb(.97,.97,.97);cr.paint()
        rows=self.chart_rows()
        if not rows:
            cr.set_source_rgb(.25,.25,.25);cr.move_to(30,h/2);cr.show_text("No historical observations yet — run a collection.");return False
        vals=[int(x[1] or 0) for x in rows]; maxv=max(vals+[1])
        left,top,bottom,right=55,25,h-45,w-20
        cr.set_source_rgb(.7,.7,.7);cr.set_line_width(1)
        for i in range(5):
            y=top+(bottom-top)*i/4;cr.move_to(left,y);cr.line_to(right,y);cr.stroke()
            cr.move_to(8,y+4);cr.show_text(str(int(maxv*(4-i)/4)))
        cr.set_source_rgb(.12,.38,.68);cr.set_line_width(2.2)
        for i,v in enumerate(vals):
            x=left+(right-left)*(i/max(1,len(vals)-1));y=bottom-(bottom-top)*(v/maxv)
            if i==0:cr.move_to(x,y)
            else:cr.line_to(x,y)
        cr.stroke()
        cr.set_source_rgb(.2,.2,.2);cr.move_to(left,bottom+25);cr.show_text(rows[0][0])
        cr.move_to(max(left,right-90),bottom+25);cr.show_text(rows[-1][0])
        cr.move_to(left,15);cr.show_text(f"{self.metric.get_active_text()} — {len(rows)} daily observations")
        return False

    def refresh_events(self):
        con=self.connect_db()
        rows=con.execute("SELECT id,full_name,event_type,title,actor,created_at,url,is_read,body FROM events ORDER BY created_at DESC LIMIT 150").fetchall()
        con.close()
        lines=[]
        for e in rows:
            marker="✓" if e[7] else "● NEW"
            lines.append(f"{marker}  {e[1]} — {e[2]}\n    {e[3]}\n    by {e[4]} · {e[5]}\n    {e[6]}\n")
        self.events.get_buffer().set_text("\n".join(lines) if lines else "No alerts yet. New external issues, pull requests and comments will appear here after subsequent collections.")

    def mark_read(self,*_):
        con=self.connect_db();con.execute("UPDATE events SET is_read=1");con.commit();con.close();self.load_data()

    def open_github(self,*_):
        full=self.selected_full()
        if full:webbrowser.open("https://github.com/"+full)

    def open_repo_page(self,suffix):
        full=self.selected_full()
        if full:webbrowser.open("https://github.com/"+full+"/"+suffix)

    def open_code(self,*_):
        path=self.selected_path()
        if path:subprocess.Popen(["code","--reuse-window",str(path)])
        else:self.info("No local clone was found for this repository.")

    def open_claude(self,*_):
        path=self.selected_path()
        if not path:self.info("No local clone was found for this repository.");return
        terminals=[["gnome-terminal","--working-directory",str(path),"--","claude"],["x-terminal-emulator","-e",f"bash -lc 'cd {str(path)!r} && claude'"]]
        for cmd in terminals:
            if run(["which",cmd[0]]).returncode==0:
                subprocess.Popen(cmd);return
        self.info("No supported terminal emulator was found.")

    def show_history(self):
        full=self.selected_full();path=self.selected_path()
        if not full:return
        if path:
            r=run(["git","log","-20","--date=short","--pretty=format:%h  %ad  %s"],cwd=path)
            text=r.stdout if r.returncode==0 else r.stderr
        else:text="No local clone. Open the GitHub commits page instead."
        self.text_dialog("Version history — "+full,text or "No commits found.",url=f"https://github.com/{full}/commits")

    def show_releases(self):
        full=self.selected_full()
        if full:webbrowser.open(f"https://github.com/{full}/releases")

    def check_updates(self):
        r=run(["git","fetch","origin"],cwd=APP_DIR,timeout=90)
        if r.returncode:self.info("Could not check updates:\n"+r.stderr);return
        status=run(["git","status","-uno","--short","--branch"],cwd=APP_DIR).stdout.strip()
        behind=run(["git","rev-list","--count","HEAD..@{u}"],cwd=APP_DIR).stdout.strip() or "0"
        self.info(f"Application update check complete.\n\n{status}\nCommits available: {behind}\n\nUse Tools → Install application update to install a fast-forward update.")

    def update_app(self):
        dirty=run(["git","status","--porcelain"],cwd=APP_DIR).stdout.strip()
        if dirty:self.info("Update cancelled: the application directory has local changes. Commit or back them up first.");return
        behind=run(["git","rev-list","--count","HEAD..@{u}"],cwd=APP_DIR).stdout.strip() or "0"
        if behind=="0":self.info("The application is already up to date.");return
        dlg=Gtk.MessageDialog(transient_for=self,flags=0,message_type=Gtk.MessageType.QUESTION,buttons=Gtk.ButtonsType.YES_NO,text=f"Install {behind} update(s)?")
        dlg.format_secondary_text("The update uses git pull --ff-only. The application should be restarted afterwards.")
        answer=dlg.run();dlg.destroy()
        if answer!=Gtk.ResponseType.YES:return
        r=run(["git","pull","--ff-only"],cwd=APP_DIR,timeout=120)
        self.info((r.stdout+"\n"+r.stderr).strip()+("\n\nRestart GitHub Project Monitor to use the new version." if r.returncode==0 else "\nUpdate failed; no merge was attempted."))

    def update_selected_repo(self):
        path=self.selected_path(); full=self.selected_full()
        if not path or not full:
            self.info("Select a repository with a local clone first.");return
        dirty=run(["git","status","--porcelain"],cwd=path).stdout.strip()
        if dirty:
            self.info(f"Update cancelled for {full}: the working tree has local changes. Commit or stash them first.");return
        fetch=run(["git","fetch","origin"],cwd=path,timeout=90)
        if fetch.returncode:
            self.info(f"Could not fetch {full}:\\n{fetch.stderr}");return
        upstream=run(["git","rev-parse","--abbrev-ref","--symbolic-full-name","@{u}"],cwd=path)
        if upstream.returncode:
            self.info(f"{full} has no configured upstream branch.");return
        behind=run(["git","rev-list","--count","HEAD..@{u}"],cwd=path).stdout.strip() or "0"
        if behind=="0":
            self.info(f"{full} is already up to date.");return
        dlg=Gtk.MessageDialog(transient_for=self,flags=0,message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,text=f"Install {behind} update(s) for {full}?")
        dlg.format_secondary_text("This performs git pull --ff-only. No local changes will be overwritten.")
        answer=dlg.run();dlg.destroy()
        if answer!=Gtk.ResponseType.YES:return
        result=run(["git","pull","--ff-only"],cwd=path,timeout=120)
        self.info((result.stdout+"\\n"+result.stderr).strip() or
                  ("Repository updated successfully." if result.returncode==0 else "Repository update failed."))

    def fetch_all(self):
        results=[]
        for full,path in self.repo_paths.items():
            r=run(["git","fetch","origin"],cwd=path,timeout=90)
            if r.returncode:results.append(f"{full}: fetch failed")
            else:
                n=run(["git","rev-list","--count","HEAD..@{u}"],cwd=path).stdout.strip() or "0"
                results.append(f"{full}: {n} update(s) available")
        self.text_dialog("Local repository update status","\n".join(results))

    def open_readme(self):webbrowser.open("https://github.com/Helioth/github-project-monitor")
    def about(self):
        d=Gtk.AboutDialog(transient_for=self,modal=True);d.set_program_name("GitHub Project Monitor")
        d.set_version(APP_VERSION);d.set_comments("Monitor public GitHub repositories, actionable work, traffic and community activity.")
        d.set_website("https://github.com/Helioth/github-project-monitor");d.run();d.destroy()

    def text_dialog(self,title,text,url=None):
        d=Gtk.Dialog(title,self,0);d.add_button("Close",Gtk.ResponseType.CLOSE)
        if url:d.add_button("Open on GitHub",Gtk.ResponseType.APPLY)
        d.set_default_size(760,520)
        tv=Gtk.TextView();tv.set_editable(False);tv.set_wrap_mode(Gtk.WrapMode.WORD);tv.get_buffer().set_text(text)
        sw=Gtk.ScrolledWindow();sw.add(tv);d.get_content_area().pack_start(sw,True,True,8);d.show_all()
        response=d.run();d.destroy()
        if url and response==Gtk.ResponseType.APPLY:webbrowser.open(url)

    def info(self,message):
        d=Gtk.MessageDialog(transient_for=self,flags=0,message_type=Gtk.MessageType.INFO,buttons=Gtk.ButtonsType.OK,text=message)
        d.run();d.destroy()

    def refresh(self,*_):
        self.refresh_btn.set_sensitive(False);self.status.set_text("Collecting repository metadata, action items, contributors and new activity…")
        def work():
            p=run(["/usr/bin/python3",str(COLLECTOR),"--once"],timeout=240)
            GLib.idle_add(self.finish_refresh,p.returncode,p.stdout,p.stderr)
        threading.Thread(target=work,daemon=True).start()

    def finish_refresh(self,code,out,err):
        self.refresh_btn.set_sensitive(True);self.load_data()
        self.status.set_text((out.strip() or err.strip() or "Collection finished")[-1600:])
        return False

if __name__=="__main__":
    win=Monitor();win.show_all();Gtk.main()
