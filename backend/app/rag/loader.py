"""Reads handbook chapters (Markdown with a small front-matter block) from data/knowledge."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).resolve().parents[3] / "data" / "knowledge"
KBS = ("workout", "diet")
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class Chapter:
    kb: str
    number: int
    title: str
    summary: str
    path: Path
    body: str  # the Markdown after the front matter
    sha256: str  # fingerprint of the whole file, used to tie an approval to exact text

    @property
    def key(self) -> str:
        return f"{self.kb}/{self.path.name}"


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Splits `key: value` front matter from the body. Returns ({}, text) if there is none."""
    match = _FRONT_MATTER.match(text)
    if not match:
        return {}, text
    fields = {}
    for line in match.group(1).splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, text[match.end():]


def load_chapter(path: Path) -> Chapter:
    # Line endings are normalised so a Windows checkout doesn't change the fingerprint.
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    fields, body = parse_front_matter(text)
    number = fields.get("chapter", "")
    return Chapter(
        kb=fields.get("kb", ""),
        number=int(number) if number.isdigit() else 0,
        title=fields.get("title", ""),
        summary=fields.get("summary", ""),
        path=path,
        body=body,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def load_chapters(kb: str, root: Path = KNOWLEDGE_DIR) -> list[Chapter]:
    chapters = [load_chapter(p) for p in sorted((root / kb).glob("*.md"))]
    return sorted(chapters, key=lambda c: (c.number, c.path.name))
