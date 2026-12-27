"""Splits a chapter into chunks of a fixed size by recursive character splitting.

The text is cut at the largest natural break that keeps a chunk within `chunk_size_chars`:
a blank line first, then a line break, then a space. Neighbouring chunks share
`chunk_overlap_chars` characters, so a sentence cut at a boundary is whole in one of them.

Each chunk also records the handbook section most of it lies in. That is not part of the
text that is embedded; it labels the chunk in a prompt and in a trace.
"""

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.ai.params import KnowledgeBaseParams, params
from app.rag.loader import Chapter

TAG_KEYS = {"goal", "level", "location", "body_part", "condition", "diet", "allergen", "topic"}
_TAGS_LINE = re.compile(r"^Tags:\s*(.+)$", re.IGNORECASE)
_HEADING = re.compile(r"^(#{2,3}) +(.+)$")


@dataclass(frozen=True)
class Chunk:
    id: str
    kb: str
    chapter: int
    chapter_title: str
    heading: str  # "Chapter title > Section > Subsection"
    text: str  # what gets embedded
    tags: list[str] = field(default_factory=list)  # "key=value"

    def metadata(self, review_status: str) -> dict:
        return {
            "kb": self.kb,
            "chapter": self.chapter,
            "chapter_title": self.chapter_title,
            "heading": self.heading,
            "tags": self.tags,
            "review_status": review_status,
            "text": self.text,
        }


@dataclass
class _Section:
    start: int  # where the section begins in the text that is split
    path: tuple[str, ...]  # headings below the chapter title
    tags: list[str] = field(default_factory=list)


def parse_tags(line: str) -> list[str]:
    """`Tags: goal=lose_fat, level=beginner` -> ["goal=lose_fat", "level=beginner"]."""
    match = _TAGS_LINE.match(line.strip())
    if not match:
        return []
    tags = []
    for pair in match.group(1).split(","):
        key, separator, value = pair.partition("=")
        if separator and key.strip() in TAG_KEYS and value.strip():
            tags.append(f"{key.strip()}={value.strip()}")
    return tags


def _text_and_sections(body: str) -> tuple[str, list[_Section]]:
    """The chapter text without its `Tags:` lines (they are labels, not content), and where
    each `##` or `###` section starts in that text."""
    kept: list[str] = []
    sections = [_Section(0, ())]
    section, offset = "", 0
    for line in body.splitlines():
        if _TAGS_LINE.match(line.strip()):
            sections[-1].tags += parse_tags(line)
            continue
        heading = _HEADING.match(line)
        if heading:
            title = heading.group(2).strip()
            if len(heading.group(1)) == 2:
                section = title
                sections.append(_Section(offset, (section,)))
            else:
                sections.append(_Section(offset, tuple(h for h in (section, title) if h)))
        kept.append(line)
        offset += len(line) + 1
    return "\n".join(kept), sections


def chunk_chapter(chapter: Chapter, sizes: KnowledgeBaseParams = params.knowledge_base) -> list[Chunk]:
    """The chunk size and overlap come from params.yaml."""
    text, sections = _text_and_sections(chapter.body)
    starts = [section.start for section in sections]
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=sizes.chunk_size_chars,
        chunk_overlap=sizes.chunk_overlap_chars,
        add_start_index=True,
    )
    chunks: list[Chunk] = []
    for number, piece in enumerate(splitter.create_documents([text]), start=1):
        content = piece.page_content
        # A chunk often opens with the overlap from the section before, so it is labelled
        # with the section its middle lies in.
        middle = piece.metadata["start_index"] + len(content) // 2
        section = sections[bisect_right(starts, middle) - 1]
        digest = hashlib.sha1(content.encode("utf-8")).hexdigest()[:10]
        chunks.append(
            Chunk(
                id=f"{chapter.kb}-{chapter.number:02d}-{number:03d}-{digest}",
                kb=chapter.kb,
                chapter=chapter.number,
                chapter_title=chapter.title,
                heading=" > ".join([chapter.title, *section.path]),
                text=content,
                tags=list(section.tags),
            )
        )
    return chunks