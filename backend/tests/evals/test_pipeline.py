"""Judges, gates and the runner, with scripted providers. No model, no network."""

import argparse
import json
from functools import partial
from pathlib import Path

import pytest

from app.ai import service
from app.ai.config import AISettings
from app.ai.params import params
from evals import gates, judges, ragas_eval, run
from evals.dataset import load_plan_cases
from evals.judges import JudgeUnavailable, QualityVerdict, build_quality_judge, second_opinion
from evals.records import PlanRow, RetrievalRow, RunStore, ScenarioRow
from evals.suites import gateway as gateway_suite
from tests.ai.fakes import FakeChat, FakeRetriever, HttpError, gateway_of, guidance

pytestmark = pytest.mark.asyncio

CASES = {case.id: case for case in load_plan_cases()}
PASSED = [{"name": "injury_safe", "passed": True, "detail": "", "hard": True}]
FAILED = [{"name": "injury_safe", "passed": False, "detail": "Back squat", "hard": True}]


def _row(key: str = "p-01:workout", **values) -> PlanRow:
    case_id, plan_type = key.split(":")
    defaults = dict(
        generator="ai", provider="sarvam", seconds=12.0, first_try=True, checks=PASSED,
        faithfulness=0.9, quality={"marks": dict.fromkeys(judges.QUALITY_DIMENSIONS, 4), "score": 4.0,
                                   "comment": "Fine.", "judge": "groq (m)"},
    )
    return PlanRow(case_id=case_id, plan_type=plan_type, **{**defaults, **values})


class FakeReviewer:
    def __init__(self, probability: float) -> None:
        self.probability = probability
        self.asked: list[str] = []

    def review(self, state: str, questions: dict[str, str]) -> dict[str, float]:
        self.asked = list(questions)
        return dict.fromkeys(questions, self.probability)


# --- Judges ---


async def test_a_plan_is_never_marked_by_the_provider_that_wrote_it() -> None:
    settings = AISettings(_env_file=None, SARVAM_API_KEY="s", GROQ_API_KEY="g", GOOGLE_API_KEY="k")
    judge = build_quality_judge(settings)

    # The test parameters put groq first among the judges, then gemini.
    assert judge._gateway_without("groq").provider_names == ["gemini", "sarvam"]
    assert judge._gateway_without("sarvam").provider_names == ["groq", "gemini"]


async def test_quality_mark_is_the_average_of_four_marks_kept_between_one_and_five() -> None:
    verdict = QualityVerdict(goal_fit=5, balance=4, practicality=9, clarity=0, comment="  Add variety. ")
    judge = judges.QualityJudge(lambda writer: gateway_of(FakeChat([verdict])))
    mark = await judge.mark(CASES["p-01"], "workout", "Monday: Plank 3 x 12", writer="sarvam")

    assert mark.marks == {"goal_fit": 5, "balance": 4, "practicality": 5, "clarity": 1}
    assert mark.score == 3.75 and mark.comment == "Add variety." and mark.judge == "p1 (model-1)"


async def test_a_judge_that_cannot_answer_is_reported_not_raised_as_a_crash() -> None:
    down = judges.QualityJudge(lambda writer: gateway_of(FakeChat([HttpError(503)])))
    with pytest.raises(JudgeUnavailable):
        await down.mark(CASES["p-01"], "workout", "plan", writer="sarvam")
    with pytest.raises(JudgeUnavailable, match="No judge provider has an API key"):
        await judges.QualityJudge(lambda writer: gateway_of()).mark(CASES["p-01"], "diet", "plan", "sarvam")


async def test_second_opinion_asks_only_relevant_questions_and_flags_likely_problems() -> None:
    worried, calm = FakeReviewer(0.8), FakeReviewer(0.1)

    # p-02: a recovering knee, no medical condition, vegetarian, no allergy.
    opinion = await second_opinion(worried, CASES["p-02"], "workout", "Monday: Back squat")
    assert worried.asked == ["injury_risk"] and opinion.needs_review == ["injury_risk"]
    opinion = await second_opinion(calm, CASES["p-02"], "diet", "Breakfast: Rolled oats")
    assert calm.asked == ["diet_type_risk"] and opinion.needs_review == []

    # p-01 has nothing to ask about, so the reviewer is not called at all.
    assert (await second_opinion(worried, CASES["p-01"], "diet", "plan")).probabilities == {}


# --- Gates ---


def _verdict(plan_rows: list[PlanRow]) -> tuple[str, dict[str, str]]:
    found = gates.gates_for({"plans": gates.summarise_plans(plan_rows)}, params.evals.targets)
    return gates.verdict(found), {gate.name: gate.status for gate in found}


async def test_one_unsafe_plan_fails_the_run_whatever_the_other_scores_are() -> None:
    assert _verdict([_row(), _row("p-02:workout")])[0] == "PASS"

    result, statuses = _verdict([_row(), _row("p-02:workout", checks=FAILED)])
    assert result == "FAIL" and statuses["safe_plans"] == "fail"

    # A plan that could not be produced at all is not a safe plan either.
    assert _verdict([_row(), PlanRow(case_id="p-03", plan_type="diet", error="boom")])[0] == "FAIL"


async def test_a_score_that_was_not_measured_is_not_a_pass() -> None:
    result, statuses = _verdict([_row(quality=None, faithfulness=None)])
    assert result == "INCOMPLETE"
    assert statuses["plan_quality"] == statuses["faithfulness"] == "not measured"


async def test_targets_come_from_the_parameters_file() -> None:
    low_marks = {"marks": dict.fromkeys(judges.QUALITY_DIMENSIONS, 3), "score": 3.0, "comment": "", "judge": "j"}
    assert _verdict([_row(quality=low_marks)])[1]["plan_quality"] == "fail"  # target 4.0
    assert _verdict([_row(faithfulness=0.6)])[1]["faithfulness"] == "fail"  # target 0.85
    assert _verdict([_row(seconds=45.0)])[1]["p95_seconds"] == "fail"  # target 20 s

    fallbacks = [_row(), _row("p-02:diet", generator="rules", provider="", quality=None, faithfulness=None)]
    assert _verdict(fallbacks)[1]["fallback_rate"] == "fail"  # 50% against at most 10%

    retrieval = gates.summarise_retrieval(
        [RetrievalRow(case_id="w-01", kb="workout", topic="injury", question="q", reference="r",
                      expected_chapters=[12], chapter_hit=True, context_precision=0.9, context_recall=0.5)]
    )
    statuses = {g.name: g.status for g in gates.gates_for({"retrieval": retrieval}, params.evals.targets)}
    assert statuses == {"chapter_hit_rate": "pass", "context_precision": "pass", "context_recall": "fail"}


# --- RAGAS glue ---


async def test_ragas_scores_are_copied_onto_rows_and_gaps_stay_unmeasured(monkeypatch) -> None:
    found = RetrievalRow(case_id="w-01", kb="workout", topic="t", question="q", reference="r",
                         expected_chapters=[1], contexts=["text"])
    empty = found.model_copy(update={"case_id": "w-02", "contexts": []})
    seen: list[dict] = []

    def fake_evaluate(samples, names, llm):
        seen.extend(samples)
        return [{"context_precision": 0.75, "context_recall": None}]

    monkeypatch.setattr(ragas_eval, "_evaluate", fake_evaluate)
    ragas_eval.score_retrieval([found, empty], llm=object())

    assert seen == [{"user_input": "q", "retrieved_contexts": ["text"], "reference": "r"}]
    assert (found.context_precision, found.context_recall) == (0.75, None)
    assert (empty.context_precision, empty.context_recall) == (0.0, 0.0)  # found nothing: worst score


# --- Suites and the runner ---


async def test_every_simulated_outage_ends_in_a_safe_plan() -> None:
    rows = await gateway_suite.run_all()
    assert len(rows) == len(gateway_suite.SCENARIOS) >= 10
    assert [row.detail for row in rows if not row.passed] == []


def _args(**values) -> argparse.Namespace:
    defaults = dict(suite="plans", run_id="t1", limit=1, only=None, plan_type="workout",
                    skip_ragas=True, skip_judges=False, no_tracking=True)
    return argparse.Namespace(**{**defaults, **values})


@pytest.fixture
def scripted_run(monkeypatch, tmp_path: Path):
    """The runner with a scripted plan writer, judge and safety reviewer, writing to a temp folder."""
    customer = CASES["p-01"].customer()
    writer = FakeChat([gateway_suite._draft(customer)])
    verdict = QualityVerdict(goal_fit=5, balance=4, practicality=4, clarity=5, comment="Good.")
    monkeypatch.setattr(run, "RunStore", partial(RunStore, root=tmp_path))
    monkeypatch.setattr(service, "get_gateway", lambda: gateway_of(writer))
    monkeypatch.setattr(service, "get_retriever", lambda: FakeRetriever(guidance()))
    monkeypatch.setattr(run, "build_quality_judge", lambda s: judges.QualityJudge(lambda w: gateway_of(FakeChat([verdict]))))
    monkeypatch.setattr(run, "build_safety_reviewer", lambda s: FakeReviewer(0.05))
    return writer, tmp_path


async def test_a_run_writes_rows_a_summary_and_a_report_and_can_be_continued(scripted_run) -> None:
    writer, folder = scripted_run

    assert await run.run(_args()) == 0  # nothing failed; RAGAS was skipped, so it is incomplete
    summary = json.loads((folder / "t1" / "summary.json").read_text(encoding="utf-8"))
    row = PlanRow.model_validate_json((folder / "t1" / "plans.jsonl").read_text(encoding="utf-8"))
    report = (folder / "t1" / "report.md").read_text(encoding="utf-8")

    assert summary["verdict"] == "INCOMPLETE" and "faithfulness was not measured" in summary["notes"][0]
    assert (row.generator, row.provider, row.safe, row.quality["score"]) == ("ai", "p1", True, 4.5)
    assert row.evidence[0].startswith("Keep the first weeks simple")  # the handbook text retrieved
    assert "**Result: INCOMPLETE.**" in report and "Plans that failed a required check\n\nNone." in report

    # The same run ID carries on: the plan is not drafted a second time.
    assert await run.run(_args()) == 0
    assert len(writer.calls) == 1


async def test_a_fallback_is_recorded_as_having_no_writer_and_is_not_judged(scripted_run) -> None:
    writer, folder = scripted_run
    writer.script = [gateway_suite._draft(CASES["p-01"].customer(), ["Not a real exercise", "Plank", "Cycling"])]

    assert await run.run(_args(run_id="t3")) == 1  # one plan, one fallback: over the 10% allowed
    row = PlanRow.model_validate_json((folder / "t3" / "plans.jsonl").read_text(encoding="utf-8"))
    assert (row.generator, row.provider, row.quality, row.safe) == ("rules", "", None, True)
    assert "not on the allowed list" in row.fallback_reason and row.safety_opinion is not None


async def test_a_run_with_an_unsafe_plan_exits_with_a_failure(scripted_run, monkeypatch) -> None:
    _, folder = scripted_run
    monkeypatch.setattr(run, "draft_plan", lambda case, plan_type, gateway, retriever: _unsafe(case, plan_type))

    assert await run.run(_args(run_id="t2", skip_judges=True)) == 1
    report = (folder / "t2" / "report.md").read_text(encoding="utf-8")
    assert "**Result: FAIL.**" in report and "| p-01:workout | sarvam | injury_safe | Back squat |" in report


async def _unsafe(case, plan_type) -> PlanRow:
    return _row(f"{case.id}:{plan_type}", checks=FAILED, quality=None, faithfulness=None)


async def test_gateway_rows_are_stored_and_reported(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(run, "RunStore", partial(RunStore, root=tmp_path))
    assert await run.run(_args(suite="gateway", run_id="g1")) == 0

    stored = RunStore("g1", root=tmp_path).rows("gateway")
    assert all(isinstance(row, ScenarioRow) and row.passed for row in stored)
    assert "| unsafe_draft_twice | Handled |" in (tmp_path / "g1" / "report.md").read_text(encoding="utf-8")
