"""The documents: what the Help window reads of them, and where their links lead."""

import html
import re
import unittest
from pathlib import Path

from helpers import ROOT

from gpm import markdown

DOCUMENTS = "README.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "docs/how-it-works.md"


def texts(block):
    return [cell for row in block.rows for cell in row] or [block.text]


class Documents(unittest.TestCase):
    def test_links(self):
        """Those that stay in this repository. An address that is not there yet once led the Help menu nowhere."""
        seen = 0
        for name in DOCUMENTS:
            source = (ROOT / name).read_text(encoding="utf-8")
            for address in re.findall(r"\]\(([^)\s]+)\)", source):
                if "://" in address:
                    continue
                file, _, part = address.partition("#")
                target = (ROOT / name).parent / file if file else ROOT / name
                self.assertTrue(target.exists(), (name, address))
                if part:
                    blocks = markdown.read(target.read_text(encoding="utf-8"))
                    titles = [markdown.anchor(block.text) for block in blocks if block.kind == markdown.TITLE]
                    self.assertIn(part, titles, (name, address))
                seen += 1
        self.assertGreater(seen, 10)

    def test_everything_is_understood(self):
        """Nothing is left of the marks of Markdown, and no word is lost."""
        for name in DOCUMENTS:
            source = (ROOT / name).read_text(encoding="utf-8")
            read = "\n".join(text for block in markdown.read(source) for text in texts(block))
            bare = re.sub(r"<tt>.*?</tt>", "", re.sub(r"<a href=[^>]*>", "", read), flags=re.S)
            for mark in ("**", "`", "](", "|", "## "):
                self.assertNotIn(mark, bare, name)
            shown = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", source)  # the pictures are left out
            shown = re.sub(r"\]\([^)]*\)", "]", re.sub(r"^```\w*$", "", shown, flags=re.M))
            plain = html.unescape(re.sub(r"<[^>]*>", "", read))
            self.assertEqual(re.findall(r"[^\W\d_]+", shown), re.findall(r"[^\W\d_]+", plain), name)

    def test_blocks(self):
        source = (
            "# One\nTwo **lines** of\ntext.\n\n- first\n  goes on\n  - inside `a < b`\n3. third\n\n"
            "```bash\n./run & # wait\n```\n| A | B |\n| --- | ---: |\n| [x](y.md#z) | 1 |\nThe end\n"
        )
        found = [(block.kind, block.text or block.rows, block.level, block.mark) for block in markdown.read(source)]
        self.assertEqual(
            found,
            [
                ("title", "One", 1, ""),
                ("text", "Two <b>lines</b> of text.", 0, ""),
                ("item", "first goes on", 0, "•"),
                ("item", "inside <tt>a &lt; b</tt>", 1, "•"),
                ("item", "third", 0, "3."),
                ("code", "./run &amp; # wait", 0, ""),
                ("table", (["A", "B"], ['<a href="y.md#z">x</a>', "1"]), 0, ""),
                ("text", "The end", 0, ""),
            ],
        )

    def test_the_program_names_no_account(self):
        """Whoever uses it: the only one that is written in it is that of the project itself."""
        for file in [*Path(ROOT / "gpm").glob("*.py"), *ROOT.glob("*.py")]:
            for line in file.read_text(encoding="utf-8").splitlines():
                if "helioth" in line.lower():
                    self.assertIn((file.name, line.split()[0]), ALLOWED, line)


ALLOWED = [("__init__.py", "PAGE"), ("__init__.py", "ID"), ("about.py", '"By')]


if __name__ == "__main__":
    unittest.main()
