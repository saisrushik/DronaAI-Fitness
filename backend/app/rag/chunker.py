"""Splits a chapter into chunks, one per `##` or `###` block, so each can be found on its own."""

import hashlib
import re
from dataclasses import dataclass, field

from app.ai.params import KnowledgeBaseParams, params
from app.rag.loader import Chapter

TAG_KEYS = {"goal", "level", "location", "body_part", "condition", "diet", "allergen", "topic"}
_TAGS_LINE = re.compile(r"^Tags:\s*(.+)$", re.IGNORECASE)


@dataclass(frozen=True)
class Chunk:
    id: str
    kb: str
    chapter: int
    chapter_title: str
    heading: str  # "Chapter title > Section > Subsection"
    text: str  # what gets embedded: the heading line plus the block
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


def _blocks(body: str) -> list[tuple[list[str], list[str]]]:
    """(heading path below the chapter title, lines) for each `#`, `##` or `###` block."""
    blocks: list[tuple[list[str], list[str]]] = []
    section = subsection = ""
    lines: list[str] = []

    def flush() -> None:
        if any(line.strip() for line in lines):
            blocks.append(([h for h in (section, subsection) if h], list(lines)))
        lines.clear()

    for line in body.splitlines():
        if line.startswith("### "):
            flush()
            subsection = line[4:].strip()
        elif line.startswith("## "):
            flush()
            section, subsection = line[3:].strip(), ""
        elif line.startswith("# "):
            flush()
        else:
            lines.append(line)
    flush()
    return blocks


def _split(text: str, sizes: KnowledgeBaseParams) -> list[str]:
    """Keeps a block whole if it is short enough, otherwise groups its paragraphs."""
    if len(text.split()) <= sizes.chunk_max_words:
        return [text]
    parts, current, words = [], [], 0
    for paragraph in re.split(r"\n\s*\n", text):
        count = len(paragraph.split())
        if current and words + count > sizes.chunk_target_words:
            parts.append("\n\n".join(current))
            current, words = [], 0
        current.append(paragraph)
        words += count
    if current:
        parts.append("\n\n".join(current))
    return parts


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "intro"


def chunk_chapter(chapter: Chapter, sizes: KnowledgeBaseParams = params.knowledge_base) -> list[Chunk]:
    """Chunk sizes come from params.yaml. A block shorter than `chunk_min_words` (a heading
    with one line) is not worth a vector."""
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for path, lines in _blocks(chapter.body):
        tags = [tag for line in lines for tag in parse_tags(line)]
        body = "\n".join(line for line in lines if not _TAGS_LINE.match(line.strip())).strip()
        if len(body.split()) < sizes.chunk_min_words:
            continue
        heading = " > ".join([chapter.title, *path])
        for part_number, part in enumerate(_split(body, sizes), start=1):
            text = f"{heading}\n\n{part.strip()}"
            digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
            chunk_id = f"{chapter.kb}-{chapter.number:02d}-{_slug(path[-1] if path else '')}-{part_number}-{digest}"
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            chunks.append(
                Chunk(
                    id=chunk_id,
                    kb=chapter.kb,
                    chapter=chapter.number,
                    chapter_title=chapter.title,
                    heading=heading,
                    text=text,
                    tags=tags,
                )
            )
    return chunks
