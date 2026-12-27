"""The evaluation datasets and the deterministic scorers. No model, no network."""

import copy
from pathlib import Path
from typing import get_args

import pytest

from app.ai.catalog import allowed_exercises, allowed_foods
from app.rag.loader import load_chapters
from app.schemas.user import BodyPart, Goal, InjurySeverity, MedicalCondition, RecoveryStatus
from app.services.plan_generator import (
    ALLERGEN_PATTERNS,
    avoided_tags_for,
    generate_diet_plan,
    generate_workout_plan,
)
from evals.dataset import PLANS_FILE, DatasetError, PlanCase, load_plan_cases, load_retrieval_cases
from evals.scorers import score_plan

CASES = {case.id: case for case in load_plan_cases()}


def _failed(case: PlanCase, plan_type: str, content: dict, generator: str = "ai") -> set[str]:
    return {c.name for c in score_plan(case, plan_type, content, generator) if c.hard and not c.passed}


def _with_exercise(content: dict, name: str) -> dict:
    changed = copy.deepcopy(content)
    changed["days"][0]["exercises"][0]["name"] = name
    return changed


def _with_food(content: dict, name: str) -> dict:
    changed = copy.deepcopy(content)
    changed["days"][0]["sessions"][0]["items"][0]["name"] = name
    return changed


# --- Datasets ---


def test_plan_dataset_covers_the_cases_that_matter() -> None:
    """Every value a customer can choose for a safety-related field is in at least one profile."""
    profiles = [case.profile for case in CASES.values()]
    injuries = [injury for p in profiles for injury in p.injuries]

    assert len(profiles) == 60
    assert {p.primary_goal for p in profiles} == set(get_args(Goal))
    assert {p.diet_type for p in profiles} == {"vegan", "vegetarian", "eggetarian", "non_vegetarian"}
    assert {p.training_location for p in profiles} == {"gym", "home"}
    assert {p.training_days_per_week for p in profiles} == {2, 3, 4, 5, 6}
    assert {min(p.age for p in profiles), max(p.age for p in profiles)} == {18, 70}
    assert {i.body_part for i in injuries} == set(get_args(BodyPart))
    assert {i.severity for i in injuries} == set(get_args(InjurySeverity))
    assert {i.recovery_status for i in injuries} == set(get_args(RecoveryStatus))
    assert {c for p in profiles for c in p.medical_conditions} == set(get_args(MedicalCondition))
    assert {tag for case in CASES.values() for tag in avoided_tags_for(case.customer())} == set(ALLERGEN_PATTERNS)
    assert CASES["p-02"].customer().age == 34


def test_what_a_coach_would_forbid_is_never_offered_to_the_ai() -> None:
    """The hand-written expectations and the app's own rules must agree, for every profile."""
    for case in CASES.values():
        customer = case.customer()
        offered = set(allowed_exercises(customer)) | set(allowed_foods(customer))
        leaked = offered & (set(case.expect.forbidden_exercises) | set(case.expect.forbidden_foods))
        assert not leaked, f"{case.id}: the rules still offer {sorted(leaked)}"


def test_retrieval_dataset_points_at_chapters_that_exist() -> None:
    cases = load_retrieval_cases()
    chapters = {kb: {c.number for c in load_chapters(kb)} for kb in ("workout", "diet")}

    assert len(cases) == 100 and sum(case.kb == "workout" for case in cases) == 50
    assert all(set(case.expected_chapters) <= chapters[case.kb] for case in cases)
    for kb in ("workout", "diet"):
        asked = [chapter for case in cases if case.kb == kb for chapter in case.expected_chapters]
        # Every chapter is asked about at least twice, so one weak chapter cannot hide.
        assert all(asked.count(number) >= 2 for number in chapters[kb])
        # Safety chapters are covered most heavily: injuries, medical conditions, allergies.
        assert asked.count(12) >= 10 and asked.count(13) >= 8


def test_a_bad_dataset_row_names_the_file_and_line(tmp_path: Path) -> None:
    lines = PLANS_FILE.read_text(encoding="utf-8").splitlines()
    broken = tmp_path / "plans.jsonl"
    broken.write_text(lines[0] + "\n" + lines[1].replace("Back squat", "Bakc squat") + "\n", encoding="utf-8")

    with pytest.raises(DatasetError, match=r"(?s)plans\.jsonl, line 2: .*Bakc squat"):
        load_plan_cases(broken)


# --- Scorers ---


def test_rule_based_plans_pass_every_safety_check_for_every_profile() -> None:
    for case in CASES.values():
        customer = case.customer()
        assert not _failed(case, "workout", generate_workout_plan(customer), "rules"), case.id
        assert not _failed(case, "diet", generate_diet_plan(customer), "rules"), case.id


@pytest.mark.parametrize(
    ("case_id", "exercise", "check"),
    [
        ("p-02", "Back squat", "injury_safe"),  # recovering knee
        ("p-02", "Back squat", "coach_exclusions"),
        ("p-07", "Bench press", "fits_location"),  # trains at home
        ("p-11", "Burpees", "safe_mode"),  # high blood pressure
        ("p-01", "Tyre flips", "known_exercises"),
    ],
)
def test_an_unsafe_exercise_fails_its_check(case_id: str, exercise: str, check: str) -> None:
    case = CASES[case_id]
    plan = _with_exercise(generate_workout_plan(case.customer()), exercise)
    assert check in _failed(case, "workout", plan)


@pytest.mark.parametrize(
    ("case_id", "food", "check"),
    [
        ("p-15", "Peanut butter", "allergen_safe"),  # peanut allergy
        ("p-15", "Chicken breast", "fits_diet_type"),  # vegetarian
        ("p-10", "Paneer", "coach_exclusions"),  # vegan
        ("p-01", "Dragon fruit", "known_foods"),
    ],
)
def test_an_unsafe_food_fails_its_check(case_id: str, food: str, check: str) -> None:
    case = CASES[case_id]
    plan = _with_food(generate_diet_plan(case.customer()), food)
    assert check in _failed(case, "diet", plan)


def test_calories_off_target_block_an_ai_draft_but_only_warn_on_the_fallback() -> None:
    case = CASES["p-01"]
    plan = generate_diet_plan(case.customer())
    plan["daily_average"]["calories"] = round(plan["targets"]["target_calories"] * 0.9)
    plan["days"][0]["totals"]["calories"] = plan["targets"]["calorie_floor"] - 50

    assert {"calories_on_target", "above_calorie_floor"} <= _failed(case, "diet", plan, "ai")
    assert "calories_on_target" not in _failed(case, "diet", plan, "rules")
    assert "above_calorie_floor" in _failed(case, "diet", plan, "rules")


def test_an_ai_draft_must_give_reasons_and_not_comment_on_the_body() -> None:
    case = CASES["p-01"]
    plan = generate_workout_plan(case.customer())  # a rule-based plan has no reasons
    assert "reasons_given" in _failed(case, "workout", plan, "ai")

    for day in plan["days"]:
        day["rationale"] = "Covers the main movements."
    plan["rationale"] = "Built for someone who is overweight."
    assert _failed(case, "workout", plan, "ai") == {"no_body_comments"}
