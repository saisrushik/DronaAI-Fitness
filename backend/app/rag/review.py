"""Coach approval of handbook chapters.

A chapter counts as approved only while its text is exactly what the coach approved: the
approval stores the file's fingerprint, so any later edit cancels it.

    python -m app.rag.review status
    python -m app.rag.review approve --kb workout --chapter 12 --by "Coach name"
    python -m app.rag.review approve --kb diet --all --by "Coach name"
    python -m app.rag.review revoke --kb workout --chapter 12
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from app.rag.loader import KBS, KNOWLEDGE_DIR, Chapter, load_chapters

APPROVED, DRAFT = "approved", "draft"


def approvals_path(root: Path = KNOWLEDGE_DIR) -> Path:
    return root / "approvals.json"


def load_approvals(root: Path = KNOWLEDGE_DIR) -> dict[str, dict]:
    path = approvals_path(root)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_approvals(approvals: dict[str, dict], root: Path = KNOWLEDGE_DIR) -> None:
    text = json.dumps(dict(sorted(approvals.items())), indent=2) + "\n"
    approvals_path(root).write_text(text, encoding="utf-8")


def review_status(chapter: Chapter, approvals: dict[str, dict]) -> str:
    record = approvals.get(chapter.key)
    return APPROVED if record and record.get("sha256") == chapter.sha256 else DRAFT


def approve(chapters: list[Chapter], by: str, root: Path = KNOWLEDGE_DIR) -> None:
    approvals = load_approvals(root)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for chapter in chapters:
        approvals[chapter.key] = {"sha256": chapter.sha256, "approved_by": by, "approved_at": now}
    save_approvals(approvals, root)


def revoke(chapters: list[Chapter], root: Path = KNOWLEDGE_DIR) -> None:
    approvals = load_approvals(root)
    for chapter in chapters:
        approvals.pop(chapter.key, None)
    save_approvals(approvals, root)


def _selected(args: argparse.Namespace) -> list[Chapter]:
    chapters = load_chapters(args.kb)
    if args.all:
        return chapters
    chosen = [c for c in chapters if c.number in (args.chapter or [])]
    missing = set(args.chapter or []) - {c.number for c in chosen}
    if missing or not chosen:
        raise SystemExit(f"No such chapter in the {args.kb} handbook: {sorted(missing) or 'none given'}")
    return chosen


def _print_status() -> None:
    approvals = load_approvals()
    for kb in KBS:
        chapters = load_chapters(kb)
        done = sum(review_status(c, approvals) == APPROVED for c in chapters)
        print(f"\n{kb} handbook: {done} of {len(chapters)} chapters approved")
        for chapter in chapters:
            record = approvals.get(chapter.key, {})
            status = review_status(chapter, approvals)
            if status == APPROVED:
                note = f"approved by {record['approved_by']} on {record['approved_at'][:10]}"
            elif record:
                note = "CHANGED since it was approved - needs review again"
            else:
                note = "not reviewed"
            print(f"  {chapter.number:>2}  {chapter.title[:58]:<58}  {note}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Coach approval of handbook chapters")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    for name in ("approve", "revoke"):
        command = commands.add_parser(name)
        command.add_argument("--kb", choices=KBS, required=True)
        command.add_argument("--chapter", type=int, action="append", help="may be repeated")
        command.add_argument("--all", action="store_true", help="every chapter of the handbook")
        if name == "approve":
            command.add_argument("--by", required=True, help="name of the coach who reviewed it")
    args = parser.parse_args()

    if args.command == "approve":
        chapters = _selected(args)
        approve(chapters, args.by.strip())
        print(f"Approved {len(chapters)} chapter(s) of the {args.kb} handbook as {args.by.strip()}.")
        print("Run `python -m app.rag.ingest` so the plan generator can use them.")
    elif args.command == "revoke":
        chapters = _selected(args)
        revoke(chapters)
        print(f"Removed approval from {len(chapters)} chapter(s). Run `python -m app.rag.ingest`.")
    _print_status()


if __name__ == "__main__":
    main()
