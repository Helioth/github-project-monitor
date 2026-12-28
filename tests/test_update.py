"""Update against a repository on the disk: nothing goes through the network."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from published import Published, git  # noqa: E402

from gpm import VERSION, update  # noqa: E402


class Updates(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gpm-update-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        os.environ["XDG_DATA_HOME"] = str(self.folder / "data")
        self.github = Published(self.folder)
        self.copy = self.github.copy
        self.running = update.fingerprint(self.copy)

    def check(self):
        head, files = git(self.copy, "rev-parse", "HEAD"), update.fingerprint(self.copy)
        outcome = update.check(self.copy, self.running)
        self.assertEqual(git(self.copy, "rev-parse", "HEAD"), head, "a check installed something")
        self.assertEqual(update.fingerprint(self.copy), files)
        return outcome

    def install(self):
        return update.install(self.copy, self.running)

    def test_latest_version(self):
        outcome = self.check()
        self.assertEqual((outcome.title, outcome.action), ("No update available", ""))
        self.assertIn(VERSION, outcome.detail)

    def test_new_version(self):
        self.github.publish("9.0.0", "Curves dive.")
        self.github.publish("9.1.0", "Curves come back.")
        outcome = self.check()
        self.assertEqual((outcome.title, outcome.action), ("Update available", "install"))
        self.assertIn("9.1.0", outcome.detail)
        self.assertIn("dive", outcome.notes)
        self.assertIn("come back", outcome.notes)
        self.assertNotIn(f"## {VERSION}", outcome.notes)
        outcome = self.install()
        self.assertEqual((outcome.title, outcome.action), ("Update installed", "restart"))
        self.assertIn(f"{VERSION} → 9.1.0", outcome.detail)
        self.assertIn('"9.1.0"', (self.copy / "gpm" / "__init__.py").read_text())
        self.assertFalse((self.folder / "data").exists(), "a menu entry that nobody asked for")
        # Not restarted yet, then restarted
        self.assertEqual(self.check().action, "restart")
        self.running = update.fingerprint(self.copy)
        self.assertEqual(self.check().title, "No update available")

    def test_same_version_number(self):
        self.github.change(self.github.source, "gpm/schedule.py", '"""', '"""Louder. ')
        self.github.push("Louder")
        outcome = self.check()
        self.assertEqual((outcome.action, outcome.notes), ("install", "- Louder"))
        self.assertEqual(self.install().action, "restart")

    def test_nothing_new_in_the_program_itself(self):
        self.github.change(self.github.source, "CHANGELOG.md", "# Changelog", "# The changelog")
        self.github.push("Clearer title")
        self.assertEqual(self.check().action, "install")
        self.assertEqual((self.install().title, self.install().action), ("Update installed", ""))

    def test_menu_entry_renewed(self):
        entry = self.folder / "data" / "applications" / update.DESKTOP_ENTRY
        entry.parent.mkdir(parents=True)
        entry.write_text("old")
        self.github.publish("9.0.0", "New.")
        self.assertEqual(self.check().action, "install")
        self.assertNotIn("menu entry", self.install().detail)
        self.assertIn(str(self.copy / "github_project_monitor.py"), entry.read_text())

    def test_modified_files_are_kept(self):
        self.github.publish("9.0.0", "New.")
        self.github.change(self.copy, "gpm/history.py", "\n", "\n# mine\n")
        self.running = update.fingerprint(self.copy)
        outcome = self.check()
        self.assertIn("cannot be installed", outcome.title)
        self.assertIn("gpm/history.py", outcome.detail)
        self.assertEqual(outcome.action, "")

    def test_file_modified_after_the_check(self):
        self.github.publish("9.0.0", "New.")
        self.assertEqual(self.check().action, "install")
        self.github.change(self.copy, "gpm/__init__.py", "\n", "\n# mine\n")
        self.assertEqual(self.install().title, "The update was not installed")
        self.assertIn("# mine", (self.copy / "gpm" / "__init__.py").read_text())
        self.assertIn(VERSION, (self.copy / "gpm" / "__init__.py").read_text())

    def test_unpublished_changes(self):
        self.github.change(self.copy, "CHANGELOG.md", "# Changelog", "# My changelog")
        self.github.commit(self.copy, "Mine")
        outcome = self.check()
        self.assertEqual((outcome.title, outcome.action), ("No update available", ""))
        self.assertIn("ahead", outcome.detail)
        self.github.publish("9.0.0", "New.")
        outcome = self.check()
        self.assertIn("cannot be installed", outcome.title)
        self.assertEqual(outcome.action, "")

    def test_branch_that_is_not_published(self):
        git(self.copy, "switch", "--quiet", "--create", "mine")
        self.assertEqual(self.check().title, "No update available")
        self.github.publish("9.0.0", "New.")
        self.assertEqual(self.check().action, "install")
        self.assertEqual(self.install().action, "restart")
        self.assertEqual(git(self.copy, "branch", "--show-current"), "mine")

    def test_github_out_of_reach(self):
        self.github.remote.rename(self.folder / "elsewhere")
        outcome = self.check()
        self.assertEqual((outcome.title, outcome.action), ("Could not check for updates", ""))
        self.assertIn("could not be reached", outcome.detail)

    def test_copy_without_git(self):
        shutil.rmtree(self.copy / ".git")
        outcome = update.check(self.copy, self.running)
        self.assertEqual((outcome.title, outcome.action), ("Could not check for updates", ""))

    def test_git_missing(self):
        path = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", path)
        os.environ["PATH"] = str(self.folder)
        outcome = update.check(self.copy, self.running)
        self.assertIn("Git is missing", outcome.detail)


if __name__ == "__main__":
    unittest.main()
