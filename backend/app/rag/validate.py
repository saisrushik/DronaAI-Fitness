"""Checks the handbook files before they are embedded.

    python -m app.rag.validate          # both handbooks
    python -m app.rag.validate --kb diet
"""

import argparse
import re
from dataclasses import dataclass, field

from app.ai.params import params
from app.rag.chunker import TAG_KEYS, chunk_chapter
from app.rag.loader import KBS, Chapter, load_chapters
from app.services.food_catalog import FOODS, MEAL_OPTIONS

_HEADING = re.compile(r"^(#{1,6}) (.+)$")


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    chapters: int = 0
    chunks: int = 0
    words: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


def required_entries(kb: str) -> set[str]:
    """Library entries each handbook must contain, so nothing the app uses is undocumented."""
    if kb == "workout":
        from app.ai.catalog import ALL_EXERCISES

        return set(ALL_EXERCISES)
    meals = {option["name"] for options in MEAL_OPTIONS.values() for option in options}
    return set(FOODS) | meals


def _check_chapter(chapter: Chapter, kb: str, report: Report) -> set[str]:
    name = chapter.path.name
    if chapter.kb != kb:
        report.errors.append(f"{name}: front matter `kb` must be `{kb}`")
    if not chapter.title or not chapter.summary:
        report.errors.append(f"{name}: front matter needs `title` and `summary`")
    if not name[:2].isdigit() or int(name[:2]) != chapter.number:
        report.errors.append(f"{name}: file name must start with the chapter number")

    headings = [m for line in chapter.body.splitlines() if (m := _HEADING.match(line))]
    if sum(len(m.group(1)) == 1 for m in headings) != 1:
        report.errors.append(f"{name}: must have exactly one `# ` heading")
    if any(len(m.group(1)) > 3 for m in headings):
        report.errors.append(f"{name}: headings deeper than `###` are not allowed")

    odd = sorted({ch for ch in chapter.body if ord(ch) > 126})
    if odd:
        report.errors.append(f"{name}: use plain punctuation only (found {' '.join(odd[:10])})")

    for line in chapter.body.splitlines():
        if line.lower().startswith("tags:"):
            keys = {pair.partition("=")[0].strip() for pair in line[5:].split(",")}
            unknown = keys - TAG_KEYS
            if unknown:
                report.errors.append(f"{name}: unknown tag key(s) {sorted(unknown)}")
    return {m.group(2).strip() for m in headings if len(m.group(1)) == 3}


def validate_kb(kb: str) -> Report:
    report = Report()
    chapters = load_chapters(kb)
    if not chapters:
        report.errors.append(f"No chapters found for the {kb} handbook")
        return report

    numbers = [c.number for c in chapters]
    if len(set(numbers)) != len(numbers):
        report.errors.append(f"{kb}: two chapters share a chapter number")

    entries: set[str] = set()
    for chapter in chapters:
        entries |= _check_chapter(chapter, kb, report)
        chunks = chunk_chapter(chapter)
        report.chunks += len(chunks)
        report.words += len(chapter.body.split())
        long = [c for c in chunks if len(c.text) > params.knowledge_base.chunk_size_chars]
        if long:
            # Only a single unbroken run of characters longer than a chunk can cause this.
            report.warnings.append(f"{chapter.path.name}: {len(long)} chunk(s) over the chunk size")
    report.chapters = len(chapters)

    missing = sorted(required_entries(kb) - entries)
    if missing:
        report.errors.append(f"{kb}: no library entry for {', '.join(missing)}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the knowledge handbooks")
    parser.add_argument("--kb", choices=KBS)
    args = parser.parse_args()

    failed = False
    for kb in [args.kb] if args.kb else KBS:
        report = validate_kb(kb)
        failed |= not report.ok
        print(f"\n{kb} handbook: {report.chapters} chapters, {report.chunks} chunks, {report.words} words")
        for problem in report.errors:
            print(f"  ERROR    {problem}")
        for problem in report.warnings:
            print(f"  warning  {problem}")
        print("  OK" if report.ok else "  FAILED")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
