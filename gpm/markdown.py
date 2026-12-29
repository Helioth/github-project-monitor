"""Reads the documents of the program for the Help window: only what they use of Markdown."""

import re
from dataclasses import dataclass
from html import escape

TITLE, TEXT, ITEM, CODE, TABLE = "title", "text", "item", "code", "table"
ITEMS = re.compile(r"( *)([-*]|\d+\.) +(.*)")
STARTS = re.compile(rf"#+ |\||```|{ITEMS.pattern}")  # what ends a paragraph that has no empty line after it


@dataclass
class Block:
    kind: str
    text: str = ""  # with the markup of Pango
    level: int = 0  # of a title, or of an item inside another one
    mark: str = ""  # before an item: its number, or a point
    rows: tuple = ()  # of a table, the first one holds the titles


def read(document):
    """The blocks of a document, in their order. The pictures are left out."""
    blocks, lines = [], document.splitlines()
    number = 0
    while number < len(lines):
        line = lines[number]
        number += 1
        title, item = re.match(r"(#+) +(.*?) *#*$", line), ITEMS.match(line)
        if line.startswith("```"):
            end = next((n for n in range(number, len(lines)) if lines[n].startswith("```")), len(lines))
            blocks.append(Block(CODE, escape("\n".join(lines[number:end]))))
            number = end + 1
        elif title:
            blocks.append(Block(TITLE, markup(title[2]), len(title[1])))
        elif line.startswith("|"):
            end = next((n for n in range(number, len(lines)) if not lines[n].startswith("|")), len(lines))
            rows = [[cell.strip() for cell in row.strip().strip("|").split("|")] for row in lines[number - 1 : end]]
            blocks.append(Block(TABLE, rows=tuple([markup(cell) for cell in row] for row in rows if not _is_rule(row))))
            number = end
        elif item or line.strip():
            start = [item[3] if item else line]
            while number < len(lines) and lines[number].strip() and not STARTS.match(lines[number]):
                start.append(lines[number])
                number += 1
            text = markup(" ".join(part.strip() for part in start))
            if item:
                blocks.append(Block(ITEM, text, len(item[1]) // 2, "•" if item[2] in "-*" else item[2]))
            elif text:
                blocks.append(Block(TEXT, text))
    return blocks


def _is_rule(row):
    return all(re.fullmatch(r":?-+:?", cell) for cell in row)


def markup(text):
    """A paragraph with its bold letters, its commands and its links, as Pango writes them."""
    parts = re.split(r"(`[^`]+`)", re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text))
    for number, part in enumerate(parts):
        if number % 2:
            parts[number] = f"<tt>{escape(part[1:-1])}</tt>"
        else:
            parts[number] = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', escape(part))
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", "".join(parts)).strip()


def anchor(title):
    """What the address of a part ends with, as GitHub writes it."""
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
