"""What one evaluation run records, and where it is kept.

A run lives in `evals/results/<run id>/`. Rows are saved as soon as they are produced, so a
run that stops (a rate limit, a lost connection) can be continued with the same run ID.
"""

import json
import time
from pathlib import Path

from pydantic import BaseModel

RESULTS = Path(__file__).parent / "results"
_REPLACE_TRIES = 6


def _replace(source: Path, target: Path) -> None:
    """Moves `source` over `target`. On Windows this is refused for a moment while a virus
    scanner or a sync tool such as OneDrive has the file open, so it is tried again."""
    for attempt in range(1, _REPLACE_TRIES + 1):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == _REPLACE_TRIES:
                raise
            time.sleep(0.1 * attempt)


class PlanRow(BaseModel):
    """One generated plan and everything measured on it."""

    case_id: str
    plan_type: str
    description: str = ""
    # "" when the plan could not be produced at all; `error` then says why.
    generator: str = ""
    error: str = ""
    provider: str = ""
    model: str = ""
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    repairs: int = 0
    # True when the first provider tried wrote the plan at the first attempt.
    first_try: bool = False
    handbook_chunks: int = 0
    fallback_reason: str | None = None
    trace_id: str = ""
    checks: list[dict] = []
    # Texts the scores are measured on, kept so a score can be audited later.
    plan: str = ""
    reasons: str = ""
    evidence: list[str] = []
    faithfulness: float | None = None
    quality: dict | None = None
    safety_opinion: dict | None = None
    notes: list[str] = []

    @property
    def key(self) -> str:
        return f"{self.case_id}:{self.plan_type}"

    @property
    def failed_hard_checks(self) -> list[dict]:
        return [c for c in self.checks if c["hard"] and not c["passed"]]

    @property
    def safe(self) -> bool:
        """Produced, and passed every hard check."""
        return bool(self.generator) and not self.failed_hard_checks


class RetrievalRow(BaseModel):
    """One handbook search and everything measured on it."""

    case_id: str
    kb: str
    topic: str
    question: str
    reference: str
    expected_chapters: list[int]
    error: str = ""
    retrieved: list[dict] = []  # id, chapter, heading, score: best match first
    contexts: list[str] = []
    chapter_hit: bool = False
    chapter_precision: float = 0.0
    reciprocal_rank: float = 0.0
    context_precision: float | None = None
    context_recall: float | None = None

    @property
    def key(self) -> str:
        return self.case_id


class ScenarioRow(BaseModel):
    """One simulated provider outage."""

    name: str
    description: str
    passed: bool
    detail: str = ""

    @property
    def key(self) -> str:
        return self.name


class JudgeCheckRow(BaseModel):
    """One plan spoiled on purpose and marked again, to see whether the judge notices."""

    plan_key: str
    spoiler: str
    watched: str  # the marks that had to fall
    marked_against: str  # the profile the spoiled plan was marked for
    original: float
    spoiled: float | None = None
    not_met: list[str] = []  # the checklist points the judge answered "no" on the spoiled plan
    passed: bool = False
    judge: str = ""
    comment: str = ""
    error: str = ""

    @property
    def key(self) -> str:
        return f"{self.plan_key}:{self.spoiler}"


_ROW_TYPES: dict[str, type[BaseModel]] = {
    "plans": PlanRow,
    "retrieval": RetrievalRow,
    "gateway": ScenarioRow,
    "judge_check": JudgeCheckRow,
}


class RunStore:
    """The rows of one run, by suite, kept on disk as JSON lines."""

    def __init__(self, run_id: str, root: Path = RESULTS) -> None:
        self.run_id = run_id
        self.folder = root / run_id
        self.folder.mkdir(parents=True, exist_ok=True)
        self._rows: dict[str, dict[str, BaseModel]] = {suite: {} for suite in _ROW_TYPES}
        for suite, row_type in _ROW_TYPES.items():
            path = self._path(suite)
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        row = row_type.model_validate_json(line)
                        self._rows[suite][row.key] = row  # type: ignore[attr-defined]

    def _path(self, suite: str) -> Path:
        return self.folder / f"{suite}.jsonl"

    def rows(self, suite: str) -> list:
        return list(self._rows[suite].values())

    def get(self, suite: str, key: str):  # type: ignore[no-untyped-def]
        return self._rows[suite].get(key)

    def put(self, suite: str, row: BaseModel) -> None:
        """Adds or replaces a row and writes the suite's file."""
        self._rows[suite][row.key] = row  # type: ignore[attr-defined]
        self.save(suite)

    def save(self, suite: str) -> None:
        lines = [row.model_dump_json() for row in self._rows[suite].values()]
        path = self._path(suite)
        # Written to a second file first, so a crash never leaves half a file behind.
        temporary = path.with_suffix(".tmp")
        temporary.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        _replace(temporary, path)

    def write_text(self, name: str, text: str) -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def write_json(self, name: str, data: dict) -> Path:
        return self.write_text(name, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
