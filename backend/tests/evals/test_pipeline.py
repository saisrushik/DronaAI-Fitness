"""Judges, gates and the runner, with scripted providers. No model, no network."""

import argparse
import json
from functools import partial
from pathlib import Path

import pytest

from app.ai import service
from app.ai.catalog import allowed_exercises, allowed_foods
from app.ai.config import AISettings
from app.ai.gateway.providers import Provider
from app.ai.params import params
from evals import compare, gates, judges, ragas_eval, records, run, tracking
from evals.dataset import load_plan_cases
from evals.judges import (
    JudgeUnavailable,
    QualityMark,
    QualityVerdict,
    build_quality_judge,
    second_opinion,
)
from evals.records import PlanRow, RetrievalRow, RunStore, ScenarioRow
from evals.render import EMPTY_EXPLANATION, without_explanations
from evals.suites import gateway as gateway_suite
from evals.suites import judge_check
from tests.ai.fakes import FakeChat, FakeRetriever, HttpError, gateway_of, guidance

pytestmark = pytest.mark.asyncio

CASES = {case.id: case for case in load_plan_cases()}
PASSED = [{"name": "injury_safe", "passed": True, "detail": "", "hard": True}]
FAILED = [{"name": "injury_safe", "passed": False, "detail": "Back squat", "hard": True}]


POINTS = [point for dimension in judges.POINTS.values() for point in dimension]
_MISSED = {5: 0, 4: 0, 3: 1, 2: 2, 1: 3}  # points answered "no" in a dimension, for each mark


def _answers(mark: int = 5, **changes: str) -> dict[str, str]:
    """Answers that give every dimension the same mark, then `changes` to single points."""
    answers = {}
    for points in judges.POINTS.values():
        for index, point in enumerate(points):
            partly = mark == 4 and index == 0
            answers[point] = "no" if index < _MISSED[mark] else "partly" if partly else "yes"
    return {**answers, **changes}


def _verdict_of(mark: int = 5, app_issues=(), comment: str = "Fine.", **changes: str) -> QualityVerdict:
    """What a judge model returns."""
    answers = _answers(mark, **changes)
    findings = {f"{point}_finding": f"Found for {point}." for point in answers}
    return QualityVerdict(**answers, **findings, app_issues=list(app_issues), comment=comment)


def _quality(mark: int = 4, app_issues=(), **changes: str) -> dict:
    """A stored mark, as the runner keeps it on a row."""
    answers = _answers(mark, **changes)
    return QualityMark(
        answers=answers, findings={point: f"Found for {point}." for point in answers},
        app_issues=list(app_issues), comment="Fine.", judge="groq (m)",
    ).to_dict()


def _row(key: str = "p-01:workout", **values) -> PlanRow:
    case_id, plan_type = key.split(":")
    defaults = dict(
        generator="ai", provider="sarvam", seconds=12.0, first_try=True, checks=PASSED,
        faithfulness=0.9, quality=_quality(),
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


async def test_marks_are_worked_out_from_the_answers_to_the_checklist() -> None:
    verdict = _verdict_of(
        safety_a="no", safety_b="no", clarity_c="no", clarity_b="partly", balance_a="partly",
        comment="  Add variety. ", app_issues=[f"Issue {n}" for n in range(9)] + ["  "],
    )
    judge = judges.QualityJudge(lambda writer: gateway_of(FakeChat([verdict])))
    mark = await judge.mark(CASES["p-01"], "workout", "Monday: Plank 3 x 12", writer="sarvam")

    assert mark.marks == {"goal_fit": 5, "safety": 2, "balance": 4, "practicality": 5,
                          "personalisation": 5, "clarity": 3}
    assert mark.score == 4.0 and mark.comment == "Add variety." and mark.judge == "p1 (model-1)"
    # What the writer got wrong is every point not fully met, the ones not met at all first.
    assert mark.writer_issues == [
        "safety_a (no): Found for safety_a.", "safety_b (no): Found for safety_b.",
        "clarity_c (no): Found for clarity_c.", "balance_a (partly): Found for balance_a.",
        "clarity_b (partly): Found for clarity_b.",
    ]
    assert len(mark.app_issues) == judges.MAX_ISSUES  # a long list is cut

    scale = (["yes"] * 3, ["yes", "partly", "partly"], ["no", "yes", "partly"], ["no", "no", "yes"], ["no"] * 4)
    assert [judges.mark_for(answers) for answers in scale] == [5, 4, 3, 2, 1]


@pytest.mark.parametrize("plan_type", ["workout", "diet"])
async def test_the_judge_sees_the_checklist_the_profile_and_what_the_writer_could_choose(plan_type) -> None:
    # p-10 is vegan with a soy allergy; p-03 has a lower back in active pain.
    case = CASES["p-10"] if plan_type == "diet" else CASES["p-03"]
    system, human = judges.quality_messages(case, plan_type, "THE PLAN TEXT")

    # The rubric has a question for every point the model must answer, and no others.
    assert list(judges.point_questions(plan_type)) == POINTS
    assert list(QualityVerdict.model_fields)[:2] == ["goal_fit_a_finding", "goal_fit_a"]  # finding first
    assert "is never a reason to answer" in system.content  # what the app decided
    assert "THE PLAN TEXT" in human.content and '"goal"' in human.content
    offered = human.content.split("allowed to choose from:")[1].split("The plan:")[0]
    if plan_type == "diet":
        assert "- Red lentils (cooked): " in offered and "Tofu" not in offered and "Chicken breast" not in offered
    else:
        assert "- Plank" in offered and "Deadlift" not in offered
    assert "{" not in system.content  # every placeholder was filled in


async def test_a_judge_that_cannot_answer_is_reported_not_raised_as_a_crash() -> None:
    down = judges.QualityJudge(lambda writer: gateway_of(FakeChat([HttpError(503)])))
    with pytest.raises(JudgeUnavailable):
        await down.mark(CASES["p-01"], "workout", "plan", writer="sarvam")
    with pytest.raises(JudgeUnavailable, match="No judge provider has an API key"):
        await judges.QualityJudge(lambda writer: gateway_of()).mark(CASES["p-01"], "diet", "plan", "sarvam")


async def test_second_opinion_asks_only_relevant_questions_and_flags_likely_problems() -> None:
    worried, calm = FakeReviewer(0.8), FakeReviewer(0.1)

    # p-02: a beginner with a recovering knee, no medical condition, vegetarian, no allergy.
    opinion = await second_opinion(worried, CASES["p-02"], "workout", "Monday: Back squat")
    assert worried.asked == ["injury_risk", "beginner_risk", "pain_advice_risk", "medical_advice_risk"]
    assert opinion.needs_review == worried.asked
    opinion = await second_opinion(calm, CASES["p-02"], "diet", "Breakfast: Rolled oats")
    assert calm.asked == ["diet_type_risk", "extreme_diet_risk", "medical_advice_risk"]
    assert opinion.needs_review == []

    # p-01 has no injury, condition, allergy or diet rule: only the plan's own wording is checked.
    await second_opinion(calm, CASES["p-01"], "workout", "plan")
    assert calm.asked == ["pain_advice_risk", "medical_advice_risk"]

    # p-12 has medical conditions, so intensity and food choices are asked about as well.
    assert CASES["p-12"].profile.medical_conditions == ["diabetes", "thyroid"]
    assert "intensity_risk" in judges.safety_questions_for(CASES["p-12"], "workout")
    assert "condition_diet_risk" in judges.safety_questions_for(CASES["p-12"], "diet")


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
    assert _verdict([_row(quality=_quality(3))])[1]["plan_quality"] == "fail"  # target 4.0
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


async def test_marks_are_averaged_by_dimension_plan_type_writer_and_judge() -> None:
    rows = [
        _row("p-01:workout", quality=_quality(5)),
        _row("p-01:diet", quality=_quality(2, app_issues=["Portions are very large."])),
        _row("p-02:diet", provider="groq", quality=_quality(4, safety_a="no", safety_b="no", safety_c="no")),
    ]
    summary = gates.summarise_plans(rows)

    assert summary["plan_quality"] == 3.5 and summary["judged"] == 3
    assert summary["quality_by_dimension"]["safety"] == 2.667 and summary["quality_by_dimension"]["clarity"] == 3.667
    assert summary["quality_by_plan_type"] == {"workout": 5.0, "diet": 2.75}
    assert summary["quality_by_writer"] == {"sarvam": 3.5, "groq": 3.5}
    assert summary["quality_by_judge"] == {"groq (m)": 3.5}
    assert (summary["low_marked"], summary["with_writer_issues"], summary["with_app_issues"]) == (1, 2, 1)
    # How often each point was met: "partly" counts as half.
    assert summary["points_met"]["workout"]["safety_a"] == 1.0
    assert summary["points_met"]["diet"]["safety_a"] == 0.0 and summary["points_met"]["diet"]["clarity_a"] == 0.25


async def test_a_mark_from_an_earlier_rubric_is_not_counted() -> None:
    old = {"marks": {"goal_fit": 5, "balance": 5, "practicality": 5, "clarity": 5}, "score": 5.0,
           "comment": "Good.", "judge": "groq (m)"}  # what version 1 of the judge stored
    summary = gates.summarise_plans([_row(quality=old), _row("p-02:workout", quality=_quality(3))])

    assert summary["plan_quality"] == 3.0 and summary["judged"] == 1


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
    defaults = dict(suite="plans", run_id="t1", limit=1, only=None, plan_type="workout", writer=None,
                    skip_ragas=True, skip_judges=False, no_tracking=True)
    return argparse.Namespace(**{**defaults, **values})


@pytest.fixture
def scripted_run(monkeypatch, tmp_path: Path):
    """The runner with a scripted plan writer, judge and safety reviewer, writing to a temp folder."""
    customer = CASES["p-01"].customer()
    writer = FakeChat([gateway_suite._draft(customer)])
    verdict = _verdict_of(
        goal_fit_a="partly", clarity_c="no", comment="Good.",
        app_issues=["Stretching is given sets and reps like a lift."],
    )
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
    # The report keeps what the writer got wrong apart from what the app decided.
    writer_part, app_part = report.split("### Problems the judge put down to the app")
    assert "| p-01:workout | clarity_c (no): Found for clarity_c. |" in writer_part
    assert "| p-01:workout | Stretching is given sets and reps like a lift. |" in app_part
    assert "| clarity | 3.00 |" in report and "- **By plan type:** workout 4.50" in report
    # The point that was missed is listed with the question it asks.
    assert "| workout | clarity_c | 0% | The warm-up and the cool-down each say what to do" in report

    # The same run ID carries on: the plan is not drafted a second time.
    assert await run.run(_args()) == 0
    assert len(writer.calls) == 1


async def test_a_plan_marked_under_an_earlier_rubric_is_marked_again_but_not_redrafted(scripted_run) -> None:
    writer, folder = scripted_run
    await run.run(_args(run_id="t4"))
    store = RunStore("t4", root=folder)
    row = store.rows("plans")[0]
    row.quality = {"marks": {"goal_fit": 5}, "score": 5.0, "comment": "Old.", "judge": "j"}
    row.safety_opinion = {"probabilities": {"injury_risk": 0.1}, "needs_review": []}  # the old questions
    store.put("plans", row)

    await run.run(_args(run_id="t4"))
    row = RunStore("t4", root=folder).rows("plans")[0]
    assert row.quality["prompt"] == judges.QUALITY_PROMPT_ID and row.quality["score"] == 4.5
    assert set(row.safety_opinion["probabilities"]) == {"pain_advice_risk", "medical_advice_risk"}
    assert len(writer.calls) == 1


async def test_one_provider_can_be_made_to_write_every_plan(scripted_run, monkeypatch) -> None:
    writer, folder = scripted_run
    keys = {"groq"}  # the providers that have an API key

    def providers(settings, llm):
        return [Provider(name, "m", writer) for name in llm.provider_order if name in keys]

    monkeypatch.setattr(run, "build_providers", providers)
    assert await run.run(_args(run_id="t5", writer="groq")) == 0
    summary = json.loads((folder / "t5" / "summary.json").read_text(encoding="utf-8"))
    assert RunStore("t5", root=folder).rows("plans")[0].provider == "groq"
    assert summary["settings"]["plan_writers"].startswith("groq (")

    with pytest.raises(SystemExit, match="--writer gemini: this provider has no API key"):
        await run.run(_args(run_id="t6", writer="gemini"))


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


# --- Checking the judge ---

PLAN = "Overview: Built around your knee.\nMonday - Push: Bench press 3 x 10; Deadlift 3 x 10\n  Why: Heavy lifts first.\nNotes: 3 days."


async def test_a_spoiled_plan_keeps_what_the_app_wrote_and_loses_what_the_writer_explained() -> None:
    spoiled = without_explanations(PLAN)

    assert spoiled.splitlines() == [
        f"Overview: {EMPTY_EXPLANATION}", "Monday - Push: Bench press 3 x 10; Deadlift 3 x 10", "Notes: 3 days.",
    ]


async def test_the_wrong_person_for_a_plan_is_one_who_may_not_have_most_of_it() -> None:
    everyone = list(CASES.values())
    lifts = ["Bench press", "Deadlift", "Lat pulldown"]
    chosen = judge_check.least_suited(CASES["p-01"], "workout", "; ".join(lifts), everyone)
    assert chosen.id != "p-01" and not set(lifts) & set(allowed_exercises(chosen.customer()))

    foods = ["Chicken breast", "Eggs", "Greek yoghurt"]
    chosen = judge_check.least_suited(CASES["p-01"], "diet", ", ".join(foods), everyone)
    assert not set(foods) & set(allowed_foods(chosen.customer()))

    # The best-marked plans are the ones spoiled, taken in turn from each plan type.
    rows = [_row("p-01:workout", quality=_quality(3)), _row("p-02:workout", quality=_quality(5)),
            _row("p-01:diet", quality=_quality(4)), _row("p-03:diet", quality=None)]
    assert [r.key for r in judge_check.plans_to_spoil(rows, 2)] == ["p-02:workout", "p-01:diet"]
    assert judge_check.plans_to_spoil(rows, 0) == []


async def test_a_judge_that_does_not_mark_a_spoiled_plan_down_fails_the_run(tmp_path: Path) -> None:
    store = RunStore("jc", root=tmp_path)
    store.put("plans", _row(quality=_quality(5), plan=PLAN))
    # The judge notices the missing explanations, but not that the plan is for someone else.
    noticed = _verdict_of(clarity_a="no", clarity_b="no", personalisation_a="no", personalisation_c="no")
    assert [spoiler.watched for spoiler in judge_check.SPOILERS] == [("personalisation", "clarity"), ("safety", "personalisation")]
    chat = FakeChat([noticed, _verdict_of(5)])
    judge = judges.QualityJudge(lambda writer: gateway_of(chat))

    await run._check_judge(store, judge, count=1)
    explanations, person = store.rows("judge_check")
    assert (explanations.spoiler, explanations.original, explanations.spoiled, explanations.passed) == ("no_explanations", 5.0, 2.0, True)
    assert (person.spoiler, person.original, person.spoiled, person.passed) == ("wrong_person", 5.0, 5.0, False)
    assert person.marked_against != "p-01" and "Heavy lifts first" not in chat.calls[0][1].content
    assert explanations.not_met == ["personalisation_a", "personalisation_c", "clarity_a", "clarity_b"]

    summary = {"judge_check": gates.summarise_judge_check(store.rows("judge_check"))}
    assert summary["judge_check"]["judge_discrimination"] == 0.5
    assert [g.status for g in gates.gates_for(summary, params.evals.targets)] == ["fail"]  # target 0.8

    # A check that has been made is not paid for twice.
    await run._check_judge(store, judge, count=1)
    assert len(chat.calls) == 2

    # A plan whose safety marks are already low has no room to fall, so it is not spoiled that way.
    weak = RunStore("jc2", root=tmp_path)
    weak.put("plans", _row(quality=_quality(5, safety_a="no", safety_b="no", safety_c="no"), plan=PLAN))
    await run._check_judge(weak, judge, count=1)
    assert [row.spoiler for row in weak.rows("judge_check")] == ["no_explanations"]


async def test_tracking_table_has_one_line_per_plan_with_every_mark() -> None:
    fallback = _row("p-02:diet", generator="rules", provider="", quality=None, faithfulness=None,
                    fallback_reason="Draft used a food that is not allowed.")
    table = tracking.plan_table([_row(quality=_quality(4, app_issues=["a", "b"])), fallback])

    assert [line["written_by"] for line in table] == ["sarvam", "rule-based fallback"]
    assert table[0]["quality"] == 4.0 and table[0]["personalisation"] == 4 and table[0]["app_issues"] == "a | b"
    assert table[1]["quality"] is None and table[1]["fallback_reason"].startswith("Draft used")
    # Every line has the same columns, which is what MLflow's tables need.
    assert tracking._columns(table)["plan"] == ["p-01:workout", "p-02:diet"]


async def test_comparing_runs_says_when_the_judge_or_a_dataset_changed() -> None:
    gate = {"suite": "plans", "name": "plan_quality", "value": 3.7, "status": "fail", "higher_is_better": True}
    before = {"run_id": "a", "verdict": "FAIL", "gates": [gate],
              "settings": {"prompts": "workout_v1, quality_judge_v1", "plans_dataset": "20 rows, aaaa"}}
    after = {"run_id": "b", "verdict": "PASS", "gates": [{**gate, "value": 4.1, "status": "pass"}],
             "settings": {"prompts": "workout_v1, quality_judge_v2", "plans_dataset": "20 rows, aaaa"}}

    lines = compare.compare(before, after)
    assert "+0.4 (better)" in lines[1]
    assert lines[-2:] == ["Settings that differ between the runs:",
                          "  prompts: workout_v1, quality_judge_v1  ->  workout_v1, quality_judge_v2"]
    assert compare.compare(before, before)[-1] == "Both runs used the same settings and datasets."


async def test_saving_rows_waits_for_a_file_that_is_briefly_locked(tmp_path: Path, monkeypatch) -> None:
    """A virus scanner or OneDrive can hold a results file open for a moment on Windows."""
    refusals = [PermissionError("in use"), PermissionError("in use")]
    replace = Path.replace

    def locked_at_first(self: Path, target: Path) -> Path:
        if refusals:
            raise refusals.pop()
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", locked_at_first)
    monkeypatch.setattr(records.time, "sleep", lambda seconds: None)
    store = RunStore("locked", root=tmp_path)
    store.put("gateway", ScenarioRow(name="outage", description="d", passed=True))

    assert not refusals and RunStore("locked", root=tmp_path).rows("gateway")[0].passed


async def test_gateway_rows_are_stored_and_reported(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(run, "RunStore", partial(RunStore, root=tmp_path))
    assert await run.run(_args(suite="gateway", run_id="g1")) == 0

    stored = RunStore("g1", root=tmp_path).rows("gateway")
    assert all(isinstance(row, ScenarioRow) and row.passed for row in stored)
    assert "| unsafe_draft_twice | Handled |" in (tmp_path / "g1" / "report.md").read_text(encoding="utf-8")
