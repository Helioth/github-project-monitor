"""A copy of the program that follows a repository on the disk, which stands in for GitHub."""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARTS = "gpm", "assets", "docs", "collector.py", "github_project_monitor.py", "install.sh", "CHANGELOG.md"
# Neither the settings of this computer nor its passwords take part
os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


def git(folder, *arguments):
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
    return subprocess.run(
        ["git", "-C", str(folder), *identity, *arguments], check=True, capture_output=True, text=True
    ).stdout.strip()


class Published:
    def __init__(self, folder):
        self.source, self.remote, self.copy = (Path(folder) / n for n in ("source", "remote", "copy"))
        self.source.mkdir()
        for name in PARTS:
            path = ROOT / name
            if path.is_dir():
                ignored = shutil.ignore_patterns("__pycache__")
                shutil.copytree(path, self.source / name, ignore=ignored)
            else:
                shutil.copy2(path, self.source / name)
        git(self.source, "init", "--quiet", "--initial-branch=main")
        self.commit(self.source, "First version")
        git(folder, "clone", "--quiet", "--bare", str(self.source), str(self.remote))
        git(self.source, "remote", "add", "origin", str(self.remote))
        git(folder, "clone", "--quiet", str(self.remote), str(self.copy))

    @staticmethod
    def commit(folder, text):
        git(folder, "add", "--all")
        git(folder, "commit", "--quiet", "-m", text)

    @staticmethod
    def change(folder, name, old, new):
        path = Path(folder) / name
        text = path.read_text()
        assert old in text
        path.write_text(text.replace(old, new, 1))

    def push(self, text):
        self.commit(self.source, text)
        git(self.source, "push", "--quiet", "origin", "main")

    def publish(self, version, news):
        path = self.source / "gpm" / "__init__.py"
        lines = [
            f'VERSION = "{version}"' if line.startswith("VERSION") else line for line in path.read_text().splitlines()
        ]
        path.write_text("\n".join(lines) + "\n")
        self.change(self.source, "CHANGELOG.md", "\n## ", f"\n## {version} (2027-01-01)\n\n- {news}\n\n## ")
        self.push(f"Version {version}")
