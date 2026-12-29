"""install.sh in a home of its own: from a clone, from an archive, and alone. Installs no package."""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import ROOT, TestCase, private_home

from gpm import ID, NAME, VERSION

ADDRESS = "https://github.com/Helioth/github-project-monitor.git"


class Copies(TestCase):
    def setUp(self):
        super().setUp()
        self.data = self.folder / "data"
        self.entry = self.data / "applications" / f"{ID}.desktop"
        self.copy = self.data / "github-project-monitor" / "program"
        # The program as it is now, in a repository that stands for GitHub
        self.source = self.folder / "source"
        self.unpack(self.source)
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "Now")

    @staticmethod
    def unpack(folder):
        shutil.copytree(ROOT, folder, ignore=shutil.ignore_patterns(".git", "__pycache__", "data"))

    def git(self, *arguments):
        author = ["-c", "user.name=Test", "-c", "user.email=test@example.org"]
        subprocess.run(["git", "-C", str(self.source), *author, *arguments], check=True)

    def install(self, script, *arguments, answer=None):
        """Without an answer there is no terminal, and thus nobody to ask."""
        environment = private_home(self.folder)
        environment.update(
            GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{self.source}.insteadOf", GIT_CONFIG_VALUE_0=ADDRESS
        )
        terminal, keyboard = os.openpty()
        self.addCleanup(os.close, terminal)
        self.addCleanup(os.close, keyboard)
        if answer:
            os.write(terminal, f"{answer}\n".encode())
        return subprocess.run(
            ["sh", str(script), *arguments],
            env=environment, stdin=keyboard if answer else subprocess.DEVNULL,
            capture_output=True, text=True, timeout=60,
        )  # fmt: skip

    def check(self, done, folder):
        self.assertEqual(done.returncode, 0, done.stderr)
        text = self.entry.read_text()
        python, program = re.search(r'^Exec="(.+)" "(.+)"$', text, re.M).groups()
        self.assertEqual(Path(program), folder / "github_project_monitor.py")
        self.assertTrue(Path(re.search("^Icon=(.+)$", text, re.M)[1]).is_file())
        for name in ("collector.py", "github_project_monitor.py"):
            shown = subprocess.run([python, str(folder / name), "--version"], capture_output=True, text=True)
            self.assertEqual(shown.stdout.strip(), f"{NAME} {VERSION}")

    def two(self):
        """Two clones; the first one is installed, with a daily collection at 7:30."""
        one, two = self.folder / "one" / "Monitor", self.folder / "two" / "Monitor"
        for folder in (one, two):
            shutil.copytree(self.source, folder)
        self.check(self.install(one / "install.sh"), one)
        self.daily(one, "--daily", "07:30")
        self.assertEqual(self.installed(), (one, one))
        return one, two

    def daily(self, folder, *arguments):
        command = ["python3", str(folder / "collector.py"), *arguments]
        return subprocess.run(command, env=private_home(self.folder), check=True, capture_output=True, text=True).stdout

    def installed(self):
        """The copies in the menu and in the daily collection."""
        units = self.folder / "config" / "systemd" / "user"
        found = []
        for file, name in ((self.entry, "github_project_monitor.py"),
                           (units / "github-project-monitor.service", "collector.py")):  # fmt: skip
            program = re.search(rf'"([^"]+)/{name}"', file.read_text()) if file.exists() else None
            found.append(Path(program[1]) if program else None)
        return tuple(found)


class Install(Copies):
    def test_clone_stays_where_it_is(self):
        folder = self.folder / "my programs" / "Monitor"
        shutil.copytree(self.source, folder)
        for _ in range(2):
            self.check(self.install(folder / "install.sh"), folder)
        self.assertFalse(self.copy.exists())
        history = self.data / "github-project-monitor" / "history.sqlite3"
        history.parent.mkdir()
        history.write_text("history")
        self.assertEqual(self.install(folder / "install.sh", "--uninstall").returncode, 0)
        self.assertFalse(self.entry.exists())
        self.assertTrue(history.exists() and (folder / "github_project_monitor.py").exists())

    def test_archive_is_copied(self):
        folder = self.folder / "github-project-monitor-main"
        self.unpack(folder)
        for _ in range(2):
            self.check(self.install(folder / "install.sh"), self.copy)
        self.assertEqual(self.copy.parent.stat().st_mode & 0o777, 0o700, "the history will be there")
        for document in (help_documents := re.findall(r'"([\w/-]+\.md)"', (ROOT / "gpm" / "help_view.py").read_text())):
            self.assertTrue((self.copy / document).exists(), document)
        self.assertEqual(len(help_documents), 3)
        shutil.rmtree(folder)
        self.check(self.install(self.copy / "install.sh"), self.copy)
        self.assertEqual(self.install(self.copy / "install.sh", "--uninstall").returncode, 0)
        self.assertFalse(self.entry.exists() or self.copy.exists())

    def test_script_alone_gets_the_program(self):
        script = self.folder / "download" / "install.sh"
        script.parent.mkdir()
        shutil.copy(ROOT / "install.sh", script)
        for _ in range(2):
            self.check(self.install(script), self.copy)
        self.assertEqual(self.copy.parent.stat().st_mode & 0o777, 0o700, "the history will be there")
        self.assertTrue((self.copy / ".git").exists(), "it could not be updated")

    def test_after_version_2(self):
        """The old menu entry is replaced, and the daily collection keeps its time."""
        old = self.data / "applications" / "github-project-monitor.desktop"
        old.parent.mkdir(parents=True)
        old.write_text(f'Exec=/usr/bin/python3 "{self.source}/github_project_monitor.py"\n')
        units = self.folder / "config" / "systemd" / "user"
        units.mkdir(parents=True)
        (units / "github-project-monitor.timer").write_text("[Timer]\nOnCalendar=*-*-* 08:20:00\n")
        (units / "github-project-monitor.timer.enabled").touch()
        self.check(self.install(self.source / "install.sh"), self.source)
        self.assertFalse(old.exists())
        self.assertIn("08:20:00", (units / "github-project-monitor.timer").read_text())
        self.assertIn(f'"{self.source}/collector.py" "--once"', (units / "github-project-monitor.service").read_text())

    def test_a_newer_archive_replaces_the_former_one(self):
        for name in ("monitor-1", "monitor-2"):
            folder = self.folder / name
            self.unpack(folder)
            self.check(self.install(folder / "install.sh"), self.copy)
        self.assertEqual(self.install(folder / "install.sh", "--uninstall").returncode, 0)
        self.assertFalse(self.entry.exists() or self.copy.exists())

    def test_what_is_refused(self):
        folder = self.folder / "100% $HOME"
        shutil.copytree(self.source, folder)
        done = self.install(folder / "install.sh")
        self.assertEqual(done.returncode, 1)
        self.assertIn("name of a folder", done.stderr)
        self.assertFalse(self.entry.exists())
        done = self.install(ROOT / "install.sh", "--everything")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Unknown option", done.stderr)
        self.assertIn("--uninstall", self.install(ROOT / "install.sh", "--help").stdout)


class AnotherCopy(Copies):
    """G1: the menu and the daily collection are never taken from another copy without asking."""

    def test_another_copy_is_asked_for(self):
        one, two = self.two()
        for arguments in ((), ("--yes",)):
            done = self.install(two / "install.sh", *arguments)
            self.assertEqual((done.returncode, self.installed()), (0, (one, one)), done.stderr)
            self.assertIn(f"Another copy of the program is installed, in {one}", done.stdout)
            self.assertIn("install.sh --replace", done.stdout)
        self.assertIn("Use this one instead?", self.install(two / "install.sh", answer="n").stdout)
        self.assertEqual(self.installed(), (one, one))
        self.install(two / "install.sh", answer="y")
        self.assertEqual(self.installed(), (two, two))
        self.install(one / "install.sh", "--replace")
        self.assertEqual(self.installed(), (one, one))
        self.assertIn("every day at 07:30", self.daily(one, "--status"))

    def test_uninstalling_a_copy_leaves_the_other_one(self):
        one, two = self.two()
        done = self.install(two / "install.sh", "--uninstall")
        self.assertEqual((done.returncode, self.installed()), (0, (one, one)), done.stderr)
        self.assertEqual(done.stdout.count("was kept"), 2)
        self.install(one / "install.sh", "--uninstall")
        self.assertEqual(self.installed(), (None, None))

    def test_a_copy_that_is_not_there_any_more_is_replaced(self):
        one, two = self.two()
        moved = one.with_name("Moved")
        one.rename(moved)
        self.assertIn("It does not work: its program is not there any more", self.daily(moved, "--status"))
        self.check(self.install(moved / "install.sh"), moved)
        self.assertEqual(self.installed(), (moved, moved))
        shutil.rmtree(moved)
        self.install(two / "install.sh", "--uninstall")
        self.assertEqual(self.installed(), (None, None))

    def test_the_daily_collection_of_a_copy_that_is_not_in_the_menu(self):
        one, two = self.two()
        self.entry.unlink()
        done = self.install(two / "install.sh")
        self.assertEqual(self.installed(), (two, one))
        self.assertIn(f"The daily collection is that of another copy of the program, in {one}", done.stdout)
        self.assertIn("It is that of another copy of the program", self.daily(two, "--status"))
        self.install(two / "install.sh", answer="y")
        self.assertEqual(self.installed(), (two, two))


if __name__ == "__main__":
    unittest.main()
