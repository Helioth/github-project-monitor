"""What surrounds the program: daily collection, local clones, editors, terminals, sign-in, notifications."""

import json
import os
import shlex
import subprocess
import sys
import threading
import unittest
from datetime import datetime
from pathlib import Path

from helpers import TestCase, full_disk
from published import git

from gpm import clones, config, environment, launch, notify, schedule, signin


class Daily(TestCase):
    def units(self):
        return self.folder / "config" / "systemd" / "user"

    def test_systemd(self):
        self.assertEqual(schedule.state(), schedule.State("systemd", ""))
        self.replace(config, "PROGRAM", Path("/opt/my tools/100% $free"))
        schedule.enable("07:30")
        self.assertEqual(schedule.state(), schedule.State("systemd", "07:30", "/opt/my tools/100% $free/collector.py"))
        service = (self.units() / "github-project-monitor.service").read_text()
        self.assertIn('"/opt/my tools/100%% $$free/collector.py" "--once"\n', service)
        schedule.disable()
        self.assertEqual(schedule.state().time, "")
        self.assertEqual([file for file in self.units().iterdir() if file.suffix != ".enabled"], [])

    def test_a_time_that_the_user_gave_to_systemd(self):
        """With “systemctl --user edit”, which adds a file after that of the program."""
        schedule.enable("07:30")
        added = self.units() / "github-project-monitor.timer.d"
        added.mkdir()
        (added / "override.conf").write_text("[Timer]\nOnCalendar=\nOnCalendar=*-*-* 06:15:00\n")
        self.assertEqual(schedule.state().time, "06:15")
        with self.assertRaisesRegex(schedule.Impossible, "Another file gives its time"):
            schedule.enable("09:00")
        schedule.renew()  # as install.sh does
        self.assertEqual(schedule.state().time, "06:15")

    def test_cron(self):
        os.environ["FAKE_SYSTEMD"] = "no"
        self.replace(schedule, "_cron_is_running", lambda: True)
        self.replace(config, "PROGRAM", Path("/opt/my tools/100%"))
        table = self.folder / "state" / "crontab"
        table.write_text("# mine\n5 4 * * * backup\n")
        for time in ("07:30", "18:05"):
            schedule.enable(time)
            self.assertEqual(schedule.state(), schedule.State("cron", time, "/opt/my tools/100%/collector.py"))
        lines = table.read_text().splitlines()
        self.assertEqual(lines[:2], ["# mine", "5 4 * * * backup"])
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[2].startswith("5 18 * * * "), lines[2])
        for cron in (lambda line: line.replace("\\%", "%"), lambda line: line):  # that of BusyBox changes nothing
            command = cron(lines[2]).split(" ", 5)[5].replace(shlex.quote(sys.executable), "echo")
            shown = subprocess.run(["sh", "-c", command], capture_output=True, text=True).stdout
            self.assertEqual(shown, "/opt/my tools/100%/collector.py --once\n")
        schedule.disable()
        self.assertEqual(table.read_text(), "# mine\n5 4 * * * backup\n")

    def test_the_daily_collection_of_another_copy(self):  # G1
        """That of a copy that works is left; that of a copy that was deleted is taken."""
        copies = [self.folder / name for name in ("app", "app-stable")]
        for folder in copies:
            folder.mkdir()
            (folder / "collector.py").touch()
        for systemd in ("yes", "no"):
            os.environ["FAKE_SYSTEMD"] = systemd
            self.replace(schedule, "_cron_is_running", lambda: True)
            self.replace(config, "PROGRAM", copies[1])
            schedule.enable("07:30")
            self.assertFalse(schedule.state().foreign or schedule.state().broken)
            self.replace(config, "PROGRAM", copies[0])
            for change in (schedule.renew, schedule.remove, lambda: schedule.renew(time="09:00")):
                self.assertTrue(change().foreign)
                self.assertEqual(schedule.state().program, str(copies[1] / "collector.py"))
            (copies[1] / "collector.py").unlink()
            self.assertTrue(schedule.state().broken)
            schedule.renew()
            self.assertEqual(
                schedule.state(), schedule.State(schedule.state().mechanism, "07:30", f"{copies[0]}/collector.py")
            )
            (copies[1] / "collector.py").touch()
            schedule.disable()

    def test_crontab_that_cannot_be_read_is_not_replaced(self):
        os.environ["FAKE_SYSTEMD"] = "no"
        self.replace(schedule, "_cron_is_running", lambda: True)
        self.replace(schedule, "_run", lambda *command, **_: subprocess.CompletedProcess(command, 1, "", "denied"))
        with self.assertRaises(schedule.Impossible):
            schedule.enable()

    def test_neither(self):
        os.environ["FAKE_SYSTEMD"] = "no"
        self.replace(schedule, "_cron_is_running", lambda: False)
        self.assertEqual(schedule.state(), schedule.State("", ""))
        with self.assertRaises(schedule.Impossible):
            schedule.enable()

    def test_begun_again_while_it_is_being_stopped(self):
        """In the preferences, then with the message of the window: what is read in between would be half of it."""
        schedule.enable("11:00")
        run, stop = schedule._run, threading.Thread(target=schedule.disable)

        def slowly(*command, **given):
            if "cat" in command and not stop.ident:  # systemd has just said that there is a timer
                stop.start()
                stop.join(0.2)
            return run(*command, **given)

        self.replace(schedule, "_run", slowly)
        self.assertEqual(schedule.renew(time="10:00").time, "11:00")
        stop.join()
        self.assertEqual(schedule.state().time, "", "one after the other")

    def test_removed_by_another_program_meanwhile(self):
        schedule.enable("11:00")
        run = schedule._run
        gone = lambda *command, **given: run("false") if "cat" in command else run(*command, **given)  # noqa: E731
        self.replace(schedule, "_run", gone)
        self.assertEqual(schedule.state(), schedule.State(schedule.SYSTEMD, ""))

    def test_times(self):
        for time in ("9:00", "24:00", "12:60", "noon"):
            with self.subTest(time), self.assertRaises(schedule.Impossible):
                schedule.enable(time)
        state = schedule.State("systemd", "09:00")
        self.assertEqual(state.next(datetime(2026, 6, 15, 8, 0)), datetime(2026, 6, 15, 9, 0))
        self.assertEqual(state.next(datetime(2026, 6, 15, 9, 0)), datetime(2026, 6, 16, 9, 0))


class Clones(TestCase):
    def make(self, path, address="https://github.com/octo/tool.git"):
        path = self.folder / "code" / path
        path.mkdir(parents=True)
        git(path, "init", "--quiet", "--initial-branch=main")
        git(path, "remote", "add", "origin", address)
        return str(path)

    def find(self):
        return clones.find([str(self.folder / "code")])

    def test_addresses(self):
        good = """https://github.com/octo/tool  https://github.com/octo/tool.git/  https://GitHub.com/octo/tool
            git@github.com:octo/tool.git  ssh://git@github.com/octo/tool  ssh://git@ssh.github.com:443/octo/tool.git
            https://name:token@github.com/octo/tool.git  git://github.com/octo/tool.git  git@work:octo/tool.git"""
        hosts = {"github.com", "ssh.github.com", "work"}
        for address in good.split():
            with self.subTest(address):
                self.assertEqual(clones.repository_name(address, hosts), "octo/tool")
        for address in [
            "https://gitlab.com/octo/tool",
            "/srv/octo/tool",
            "https://github.com/octo",
            "https://a.example/b/c/d",
        ]:
            with self.subTest(address):
                self.assertIsNone(clones.repository_name(address, hosts))

    def test_the_real_clone_comes_first(self):  # F17
        real = self.make("tools/tool")
        self.make("tools/tool/build/copy")  # inside another repository
        self.make("trash/Trash/tool")
        self.make("a/b/c/other-copy")
        self.assertEqual(self.find(), {"octo/tool": [real, str(self.folder / "code/a/b/c/other-copy")]})

    def test_hidden_folders(self):
        """A program may be installed in one of them. What is in a cache or in the trash is not to be worked on."""
        hidden = self.make(".local/share/tool")
        self.make(".cache/build/tool")
        self.make(".local/share/Trash/files/tool")
        self.assertEqual(self.find(), {"octo/tool": [hidden]})
        seen = self.make("a/b/c/tool")
        self.assertEqual(self.find(), {"octo/tool": [seen, hidden]}, "deeper, but one that the user sees")

    def test_a_folder_that_is_chosen_by_hand(self):
        real, other = self.make("tool"), self.make("other", "git@github.com:guild/other.git")
        self.assertEqual(clones.why_not(real, ["octo/renamed", "Octo/Tool"]), "")
        self.assertEqual(clones.why_not(other, ["octo/tool"]), "It is a clone of guild/other.")
        self.assertIn("It is not a clone", clones.why_not(str(self.folder), ["octo/tool"]))
        self.assertIn("It is not a clone", clones.why_not(str(self.folder / "absent"), ["octo/tool"]))
        git(other, "remote", "remove", "origin")
        self.assertIn("does not say where it comes from", clones.why_not(other, ["guild/other"]))

    def test_worktree_ssh_alias_and_second_remote(self):
        (self.folder / ".ssh").mkdir()
        (self.folder / ".ssh" / "config").write_text("Host work other\n  HostName github.com\nHost x\n  HostName y\n")
        real = self.make("tool", "git@work:octo/tool.git")
        git(real, "commit", "--quiet", "--allow-empty", "-m", "First")
        git(real, "remote", "add", "upstream", "https://github.com/guild/tool")
        git(real, "worktree", "add", "--quiet", str(self.folder / "code" / "deep" / "tree"))
        tree = str(self.folder / "code" / "deep" / "tree")
        self.assertEqual(self.find(), {"octo/tool": [real, tree], "guild/tool": [real, tree]})

    def test_remembered(self):
        real = self.make("tool")
        clones.remember({"octo/tool": [real, "/gone"], "octo/other": ["/gone"]})
        self.assertEqual(clones.remembered(), {"octo/tool": [real]})

    def test_state_and_pull(self):
        source, copy = self.make("source"), str(self.folder / "copy")
        git(source, "commit", "--quiet", "--allow-empty", "-m", "First")
        git(self.folder, "clone", "--quiet", source, copy)
        self.assertEqual(clones.state(copy, "main", git(copy, "rev-parse", "HEAD")), clones.State("up to date"))
        git(source, "commit", "--quiet", "--allow-empty", "-m", "Second")
        head = git(source, "rev-parse", "HEAD")
        self.assertEqual(clones.state(copy, "main", head), clones.State("new commits on GitHub", True))
        Path(copy, "mine").touch()  # it is in nobody's way
        found = clones.state(copy, "main", head)
        self.assertEqual(found, clones.State("new commits on GitHub · 1 untracked file", True))
        git(copy, "add", "mine")
        found = clones.state(copy, "main", head)
        self.assertEqual(found, clones.State("new commits on GitHub · 1 uncommitted change", False))
        git(copy, "reset", "--quiet")
        self.assertEqual(clones.pull(copy), "")
        self.assertEqual(git(copy, "rev-parse", "HEAD"), head)
        Path(source, "mine").write_text("theirs")
        git(source, "add", "mine")
        git(source, "commit", "--quiet", "-m", "The same name")
        self.assertIn("Nothing was changed", clones.pull(copy))
        self.assertEqual(Path(copy, "mine").read_text(), "")
        Path(copy, "mine").unlink()
        self.assertEqual(clones.pull(copy), "")
        head = git(source, "rev-parse", "HEAD")
        git(copy, "commit", "--quiet", "--allow-empty", "-m", "Mine")
        self.assertEqual(clones.state(copy, "main", head).text, "1 commit not pushed")
        git(source, "commit", "--quiet", "--allow-empty", "-m", "Third")
        self.assertFalse(clones.state(copy, "main", git(source, "rev-parse", "HEAD")).can_pull)
        self.assertIn("Nothing was changed", clones.pull(copy))
        self.assertIn("Git cannot read it", clones.state(str(self.folder)).text)


class Opening(TestCase):
    def setUp(self):
        super().setUp()
        self.programs = self.folder / "bin"
        self.programs.mkdir()
        os.environ["PATH"] = str(self.programs)
        self.replace(environment, "PLACES", ())
        self.settings = config.load()
        self.started = []
        self.replace(launch, "_start", lambda command, folder=None: self.started.append((command, folder)))

    def add(self, *names):
        for name in names:
            (self.programs / name).write_text("#!/bin/sh\n")
            (self.programs / name).chmod(0o755)

    def test_editors(self):  # F22
        self.assertIsNone(launch.preferred_editor(self.settings))
        self.add("codium", "cursor")
        (self.folder / "data" / "flatpak" / "app" / "com.visualstudio.code").mkdir(parents=True)
        self.assertEqual([editor.name for editor in launch.editors()], ["VS Code", "VSCodium", "Cursor"])
        self.settings["editor"] = "cursor"
        self.assertEqual(launch.preferred_editor(self.settings).name, "Cursor")
        self.settings["editor"] = "zed"
        code = launch.preferred_editor(self.settings)
        launch.open_in_editor("/my dir/it's", code, self.settings)
        launch.clone_in_editor("octo/tool", launch.editors()[1])
        self.assertEqual(self.started[0][0], ["flatpak", "run", "com.visualstudio.code", "/my dir/it's"])
        self.assertEqual(
            self.started[1][0][1:],
            ["--open-url", "vscodium://vscode.git/clone?url=https%3A%2F%2Fgithub.com%2Focto%2Ftool.git"],
        )
        (self.programs / "cursor").unlink()
        with self.assertRaises(launch.Missing):
            launch.open_in_editor("/tmp", next(e for e in launch.EDITORS if e.key == "cursor"), self.settings)

    def test_terminals(self):  # F22
        with self.assertRaises(launch.Missing):
            launch.open_terminal("/tmp", self.settings)
        self.add("gnome-terminal", "konsole", "xterm")
        os.environ["XDG_CURRENT_DESKTOP"] = "KDE"
        words = launch.terminal_command("/my dir/it's", ["/bin/claude"], self.settings)
        self.assertEqual(words, [f"{self.programs}/konsole", "--workdir", "/my dir/it's", "-e", "/bin/claude"])
        self.settings["terminal"] = "gnome-terminal"
        words = launch.terminal_command("/my dir/it's", [], self.settings)
        self.assertEqual(words, [f"{self.programs}/gnome-terminal", "--working-directory=/my dir/it's"])

    def test_own_commands(self):
        self.settings.update(terminal="own", terminal_command="myterm --in {folder} -e", editor_command="emacs -n")
        self.assertEqual(launch.terminal_command("/a b", ["x"], self.settings), ["myterm", "--in", "/a b", "-e", "x"])
        launch.open_in_editor("/a b", None, self.settings)
        self.assertEqual(self.started[-1][0], ["emacs", "-n", "/a b"])
        for line in ("", 'emacs "'):
            self.settings["editor_command"] = line
            if line:
                with self.assertRaises(launch.Missing):
                    launch.open_in_editor("/a b", None, self.settings)


class SignIn(TestCase):
    def test_order(self):
        self.assertIsNone(signin.find())
        os.environ["GITHUB_TOKEN"] = "one"
        self.assertEqual(signin.find(), signin.SignIn("one", "the variable GITHUB_TOKEN"))
        os.environ["GH_TOKEN"] = "two"
        self.assertEqual(signin.find().token, "two")
        os.environ["FAKE_GH"] = "three"
        self.assertEqual(signin.find(), signin.SignIn("two", "the variable GH_TOKEN"), "GitHub CLI gives it too")
        del os.environ["GH_TOKEN"], os.environ["GITHUB_TOKEN"]
        self.replace(signin, "from_keyring", lambda: "four")
        self.assertEqual(signin.find(), signin.SignIn("three", "GitHub CLI"))
        self.assertNotIn("three", repr(signin.find()))
        del os.environ["FAKE_GH"]
        self.assertEqual(signin.find(), signin.SignIn("four", "the desktop keyring"))

    def test_old_github_cli(self):
        program = self.folder / "gh"
        program.write_text('#!/bin/sh\n[ "$2" = status ] || exit 1\necho "  ✓ Token: gho_old" >&2\n')
        program.chmod(0o755)
        self.replace(signin, "find_program", lambda name: str(program))
        self.assertEqual(signin.find().token, "gho_old")

    def test_no_keyring(self):
        with self.assertRaises(signin.NoKeyring):
            signin.keep_in_keyring("secret")


class Settings(TestCase):
    """Whatever the file holds, the program starts, and nothing is lost."""

    def test_values_of_another_kind(self):
        written = {"ready": True, "accounts": {"octo": "yes", "guild": False}, "columns": ["views", 3], "folders": {}}
        written.update(clones={"octo/a": None, "octo/b": "/b"}, period=30, fame=1)
        config.write(config.settings_file(), json.dumps(written))
        self.assertEqual(config.set_aside_if_damaged(), "")
        expected = {**config.DEFAULTS, "ready": True, "accounts": {"guild": False}, "columns": ["views"]}
        self.assertEqual(config.load(), {**expected, "clones": {"octo/b": "/b"}})

    def test_a_disk_that_is_full(self):
        """The file stays as it was, and nothing else is left beside it."""
        config.write(config.settings_file(), '{"period": "7"}')
        with full_disk(20), self.assertRaises(OSError):
            config.write(config.settings_file(), json.dumps(config.DEFAULTS))
        self.assertEqual([file.name for file in config.settings_file().parent.iterdir()], ["settings.json"])
        self.assertEqual(config.load()["period"], "7")

    def test_damaged_file(self):
        self.assertEqual(config.set_aside_if_damaged(), "")  # there is none yet
        file = config.settings_file()
        for content in ('{"ready": tr', "[]", ""):
            config.write(file, content)
            self.assertIn("could not be read", config.set_aside_if_damaged())
            self.assertFalse(file.exists())
            self.assertEqual(file.with_name("settings-damaged.json").read_text(), content)
            self.assertEqual(config.load(), config.DEFAULTS)


class Notifications(TestCase):
    @staticmethod
    def item(url, kind, at="2026-06-01", repository=1, title="It crashes"):
        return {
            "url": url,
            "kind": kind,
            "at": at,
            "repository": repository,
            "name": "octo/tool",
            "title": title,
            "actor": "alice",
        }

    def test_one_line_for_each_page(self):
        items = [self.item("a", "waiting"), self.item("a", "review"), self.item("b", "assigned", repository=None),
                 self.item("c", "failed", repository=2), self.item("d", "failed", "2026-06-02")]  # fmt: skip
        found = notify.visible(items, followed={1})
        self.assertEqual(
            [(item["url"], item["kind"]) for item in found], [("d", "failed"), ("a", "review"), ("b", "assigned")]
        )
        found = notify.visible(items, {1}, {"review": False, "waiting": True, "failed": True})
        self.assertEqual([(item["url"], item["kind"]) for item in found], [("d", "failed"), ("a", "waiting")])

    def test_text(self):
        one = self.item("a", "waiting", title="commented on “It crashes”")
        self.assertEqual(
            notify.text_of([one]), ("1 item needs your attention", "tool: alice commented on “It crashes”")
        )
        title, body = notify.text_of([one] * 6)
        self.assertEqual(title, "6 items need your attention")
        self.assertEqual(body.splitlines()[-1], "and 2 more")

    def test_people_first_and_failures_together(self):  # G13
        """Sixteen tests that failed must not hide the one person who waits."""
        items = [self.item(f"f{number}", "failed", "2026-06-05", title="main") for number in range(16)]
        items.append(self.item("a", "waiting", "2026-06-01", title="commented on “It crashes”"))
        found = notify.lines(items)
        self.assertEqual([len(group) for group in found], [1, 16])
        title, body = notify.text_of(items)
        self.assertEqual(title, "17 items need your attention")
        self.assertEqual(
            body.splitlines(), ["tool: alice commented on “It crashes”", "Tests failed in 16 repositories"]
        )
        self.assertEqual(notify.line_text(notify.lines(items[:1])[0]), "Tests failed on main")

    def test_without_a_desktop(self):
        self.assertFalse(notify.send("Title", "Body"))

    def test_open_is_offered_only_if_it_can_be_done(self):
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            self.skipTest("without PyGObject, there is no notification")
        shown, started = [], []

        class Bus:
            def call_sync(self, *arguments):
                shown.append(arguments[4].unpack()[5])
                return GLib.Variant("(u)", (7,))

            def signal_subscribe(self, _sender, _interface, signal, path, _about, _flags, told):
                if signal == "ActionInvoked":
                    GLib.idle_add(told, self, "", path, "", signal, GLib.Variant("(us)", (7, "default")))

        self.replace(Gio, "bus_get_sync", lambda *_: Bus())
        self.replace(notify, "open_window", lambda: started.append(True))
        for name in ("DISPLAY", "WAYLAND_DISPLAY"):
            os.environ.pop(name, None)
        self.assertTrue(notify.send("Title", "Body"))  # as cron does
        self.assertEqual((shown, started), ([[]], []))
        os.environ["DISPLAY"] = ":0"
        self.assertTrue(notify.send("Title", "Body"))
        self.assertEqual((shown[1:], started), ([["default", "Open"]], [True]))


if __name__ == "__main__":
    unittest.main()
