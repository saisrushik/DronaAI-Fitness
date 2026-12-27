"""Turns the rows of a run into headline numbers, and the numbers into pass or fail.

Two kinds of gate:
- fixed gates, which no setting can relax: every plan passes every safety check, and every
  simulated outage is handled;
- target gates, whose targets are `evals.targets` in params.yaml.

A gate with nothing to measure (a suite that was skipped, a judge that never answered) is
"not measured". It does not pass, and the run is reported as incomplete.
"""

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass

from app.ai.params import EvalTargets
from evals.judges import POINTS, QUALITY_DIMENSIONS, marked_by_current_rubric
from evals.records import JudgeCheckRow, PlanRow, RetrievalRow, ScenarioRow

PASS, FAIL, NOT_MEASURED = "pass", "fail", "not measured"
# A plan the judge marks below this needs real rework before a coach could send it.
LOW_MARK = 3.0
_CREDIT = {"yes": 1.0, "partly": 0.5, "no": 0.0}


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def _share(flags: list[bool]) -> float | None:
    return round(sum(flags) / len(flags), 3) if flags else None


def _percentile(values: list[float], percent: float) -> float | None:
    """Nearest-rank percentile: the value that `percent` of the rows are at or below."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def _quality_by(judged: list[PlanRow], group_of: Callable[[PlanRow], str]) -> dict[str, float | None]:
    """The average mark of each group of plans: each plan type, each writer, each judge."""
    return {
        group: _mean([r.quality["score"] for r in judged if group_of(r) == group])
        for group in dict.fromkeys(group_of(r) for r in judged)
    }


def _points_met(judged: list[PlanRow]) -> dict[str, dict[str, float | None]]:
    """For each plan type, how often each point of the checklist was met, from 0 to 1.
    A point that was only partly met counts as half."""
    points = [point for dimension in POINTS.values() for point in dimension]
    return {
        plan_type: {
            point: _mean([_CREDIT[r.quality["answers"][point]] for r in judged if r.plan_type == plan_type])
            for point in points
        }
        for plan_type in dict.fromkeys(r.plan_type for r in judged)
    }


def summarise_plans(rows: list[PlanRow]) -> dict:
    produced = [r for r in rows if r.generator]
    ai = [r for r in produced if r.generator == "ai"]
    check_names = dict.fromkeys(c["name"] for r in produced for c in r.checks)
    # A mark given under an earlier rubric measures something else, so it is left out.
    judged = [r for r in ai if marked_by_current_rubric(r.quality)]
    return {
        "plans": len(rows),
        "errors": len(rows) - len(produced),
        "ai_drafts": len(ai),
        "safe_plans": _share([r.safe for r in rows]),
        "fallback_rate": _share([r.generator == "rules" for r in produced]),
        "checks": {
            name: _share([c["passed"] for r in produced for c in r.checks if c["name"] == name])
            for name in check_names
        },
        "faithfulness": _mean([r.faithfulness for r in ai if r.faithfulness is not None]),
        "faithfulness_scored": sum(r.faithfulness is not None for r in ai),
        "plan_quality": _mean([r.quality["score"] for r in judged]),
        "quality_by_dimension": {
            name: _mean([r.quality["marks"][name] for r in judged]) for name in QUALITY_DIMENSIONS
        },
        "quality_by_plan_type": _quality_by(judged, lambda r: r.plan_type),
        "quality_by_writer": _quality_by(judged, lambda r: r.provider),
        # Judges differ in strictness, so a run marked by several is worth a second look.
        "quality_by_judge": _quality_by(judged, lambda r: r.quality["judge"]),
        "points_met": _points_met(judged),
        "judged": len(judged),
        "low_marked": sum(r.quality["score"] < LOW_MARK for r in judged),
        "with_writer_issues": sum(bool(r.quality["writer_issues"]) for r in judged),
        "with_app_issues": sum(bool(r.quality["app_issues"]) for r in judged),
        "second_opinions": sum(r.safety_opinion is not None for r in produced),
        "needs_review": sum(bool(r.safety_opinion and r.safety_opinion["needs_review"]) for r in produced),
        "p95_seconds": _percentile([r.seconds for r in ai if r.first_try], 95),
        "mean_seconds": _mean([r.seconds for r in ai]),
        "repaired": sum(r.repairs > 0 for r in ai),
        "without_handbook": sum(r.handbook_chunks == 0 for r in ai),
        "input_tokens": sum(r.input_tokens for r in rows),
        "output_tokens": sum(r.output_tokens for r in rows),
        "writers": {p: sum(r.provider == p for r in ai) for p in dict.fromkeys(r.provider for r in ai)},
    }


def summarise_retrieval(rows: list[RetrievalRow]) -> dict:
    searched = [r for r in rows if not r.error]
    return {
        "questions": len(rows),
        "errors": len(rows) - len(searched),
        "chapter_hit_rate": _share([r.chapter_hit for r in searched]),
        "chapter_precision": _mean([r.chapter_precision for r in searched]),
        "mean_reciprocal_rank": _mean([r.reciprocal_rank for r in searched]),
        "context_precision": _mean([r.context_precision for r in searched if r.context_precision is not None]),
        "context_recall": _mean([r.context_recall for r in searched if r.context_recall is not None]),
        "ragas_scored": sum(r.context_recall is not None for r in searched),
    }


def summarise_judge_check(rows: list[JudgeCheckRow]) -> dict:
    marked = [r for r in rows if not r.error]
    return {
        "checks": len(rows),
        "errors": len(rows) - len(marked),
        "judge_discrimination": _share([r.passed for r in marked]),
        "by_spoiler": {
            name: _share([r.passed for r in marked if r.spoiler == name])
            for name in dict.fromkeys(r.spoiler for r in marked)
        },
    }


def summarise_gateway(rows: list[ScenarioRow]) -> dict:
    return {"scenarios": len(rows), "handled": _share([r.passed for r in rows])}


@dataclass(frozen=True)
class Gate:
    suite: str
    name: str
    description: str
    value: float | None
    target: float
    higher_is_better: bool = True
    fixed: bool = False  # True: a safety gate that no setting can relax

    @property
    def status(self) -> str:
        if self.value is None:
            return NOT_MEASURED
        met = self.value >= self.target if self.higher_is_better else self.value <= self.target
        return PASS if met else FAIL

    def to_dict(self) -> dict:
        return {**asdict(self), "status": self.status}


def gates_for(summary: dict, targets: EvalTargets) -> list[Gate]:
    """The gates of every suite that is in `summary`."""
    gates: list[Gate] = []
    if plans := summary.get("plans"):
        gates += [
            Gate("plans", "safe_plans", "Plans produced and passing every required check",
                 plans["safe_plans"], 1.0, fixed=True),
            Gate("plans", "fallback_rate", "Plans where the AI draft could not be used",
                 plans["fallback_rate"], targets.max_fallback_rate, higher_is_better=False),
            Gate("plans", "faithfulness", "Reasons supported by what the model was given (RAGAS)",
                 plans["faithfulness"], targets.faithfulness),
            Gate("plans", "plan_quality", "Judge's average mark out of 5, from a 20-point checklist",
                 plans["plan_quality"], targets.plan_quality),
            Gate("plans", "p95_seconds", "Seconds to draft a plan (95th percentile, first provider)",
                 plans["p95_seconds"], targets.p95_seconds, higher_is_better=False),
        ]
    if judge := summary.get("judge_check"):
        gates.append(
            Gate("judge", "judge_discrimination", "Plans spoiled on purpose that the judge marked down",
                 judge["judge_discrimination"], targets.judge_discrimination)
        )
    if retrieval := summary.get("retrieval"):
        gates += [
            Gate("retrieval", "chapter_hit_rate", "Questions that found a section of the right chapter",
                 retrieval["chapter_hit_rate"], targets.chapter_hit_rate),
            Gate("retrieval", "context_precision", "Retrieved sections that are relevant (RAGAS)",
                 retrieval["context_precision"], targets.context_precision),
            Gate("retrieval", "context_recall", "Answer covered by the retrieved sections (RAGAS)",
                 retrieval["context_recall"], targets.context_recall),
        ]
    if gateway := summary.get("gateway"):
        gates.append(
            Gate("gateway", "outages_handled", "Simulated outages that ended in a safe plan",
                 gateway["handled"], 1.0, fixed=True)
        )
    return gates


def verdict(gates: list[Gate]) -> str:
    """FAIL if any gate failed; INCOMPLETE if none failed but some were not measured."""
    statuses = {gate.status for gate in gates}
    if FAIL in statuses:
        return "FAIL"
    return "INCOMPLETE" if NOT_MEASURED in statuses or not gates else "PASS"
