import asyncio

import pytest

from app.ai.catalog import allowed_exercises, allowed_foods
from app.ai.context import build_context
from app.ai.params import params
from app.ai.schemas import DietDraft, MealPick, SessionPicks, WorkoutDay, WorkoutDraft, ExercisePick
from app.ai.graphs.diet import diet_spec
from app.ai.graphs.workflow import build_workflow
from app.ai.service import generate_ai_plan
from app.services.plan_generator import generate_workout_plan
from tests.ai.fakes import FakeChat, FakeRetriever, HttpError, gateway_of, guidance, make_customer

pytestmark = pytest.mark.asyncio

KNEE = {"body_part": "knee", "severity": "moderate", "recovery_status": "recovering",
        "notes": "SECRET NOTE about my knee"}
MEALS = {
    "Breakfast": [["Rolled oats", "Milk", "Banana"], ["Eggs", "Whole-wheat bread", "Avocado"]],
    "Lunch": [
        ["Chicken breast", "Brown rice (cooked)", "Mixed vegetables", "Olive oil"],
        ["Chickpeas (cooked)", "Quinoa (cooked)", "Salad greens", "Olive oil"],
    ],
    "Snack": [["Greek yoghurt", "Almonds"], ["Apple", "Mixed nuts"]],
    "Dinner": [
        ["Salmon fillet", "Sweet potato", "Broccoli"],
        ["Red lentils (cooked)", "Brown rice (cooked)", "Spinach", "Olive oil"],
    ],
}


def workout_draft(names: list[str], days: int = 3) -> WorkoutDraft:
    return WorkoutDraft(
        overview="A simple plan built around your goal.",
        days=[
            WorkoutDay(
                focus=f"Session {d + 1}",
                exercises=[ExercisePick(name=n, note="Move with control.") for n in names],
                rationale="Covers the main movements.",
            )
            for d in range(days)
        ],
        warm_up="Five minutes of easy movement.",
        cool_down="Easy walking and stretching.",
        progression="Add reps before adding load.",
    )


def diet_draft(meals: dict[str, list[list[str]]] = MEALS) -> DietDraft:
    return DietDraft(
        overview="Balanced meals with protein at every sitting.",
        sessions=[
            SessionPicks(
                session=session,
                options=[
                    MealPick(name=f"{session} {i}", items=items, rationale="Fits your target.")
                    for i, items in enumerate(options, start=1)
                ],
            )
            for session, options in meals.items()
        ],
        tips="Prepare lunches ahead.",
    )


SAFE = ["Lat pulldown", "Dumbbell press", "Plank", "Cycling"]


# --- What may leave the app ---


def test_context_holds_no_personal_details_or_free_text() -> None:
    customer = make_customer(
        injuries=[KNEE],
        dietary_preferences=["peanut allergy, please call me Zed"],
        medical_conditions=["asthma", "something I typed myself"],
    )
    sent = build_context(customer).model_dump_json()

    assert "SECRET" not in sent and "Zed" not in sent and "typed myself" not in sent
    context = build_context(customer)
    assert context.allergen_groups == ["nuts", "peanut"]
    assert context.medical_conditions == ["asthma", "other"]
    assert context.injuries[0].body_part == "knee" and context.safe_mode


def test_waist_neck_and_hip_reach_the_model_as_body_composition_not_raw_numbers() -> None:
    man = make_customer(waist_cm=93.7, neck_cm=41.3)
    context = build_context(man)
    assert (context.body_fat_percent, context.body_fat_category) == (20.4, "average")  # US Navy method
    assert context.waist_to_height_ratio == 0.53
    assert "93.7" not in context.model_dump_json() and "41.3" not in context.model_dump_json()

    # Women need the hip measurement too; without it there is no estimate.
    woman = make_customer(gender="female", height_cm=163.0, waist_cm=72.0, neck_cm=32.0)
    assert build_context(woman).body_fat_percent is None
    woman.hip_cm = 96.0
    assert build_context(woman).body_fat_category == "average"

    unmeasured = build_context(make_customer())
    assert unmeasured.body_fat_percent is None and unmeasured.waist_to_height_ratio is None


async def test_body_composition_is_in_the_prompt_for_both_plan_types() -> None:
    customer = make_customer(waist_cm=93.7, neck_cm=41.3)
    for plan_type, draft in (("workout", workout_draft(SAFE)), ("diet", diet_draft())):
        chat = FakeChat([draft])
        await generate_ai_plan(customer, plan_type, gateway_of(chat), FakeRetriever())
        system, human = chat.calls[0][0].content, chat.calls[0][-1].content
        assert '"body_fat_category": "average"' in human and '"waist_to_height_ratio": 0.53' in human
        assert "waist, neck and hip measurements" in system


async def test_draft_that_comments_on_the_persons_body_is_rewritten() -> None:
    customer = make_customer(waist_cm=78.0, neck_cm=39.0)
    judging = workout_draft(SAFE)
    judging.overview = "As a beginner with an athletic build, you will progress steadily."
    chat = FakeChat([judging, workout_draft(SAFE)])
    result = await generate_ai_plan(customer, "workout", gateway_of(chat), FakeRetriever())

    assert result.generator == "ai" and result.meta["repairs"] == 1
    assert "The overview comments on the person's body ('athletic build')" in chat.calls[1][-1].content
    assert "athletic build" not in result.content["rationale"]

    # Ordinary coaching language about the goal and the movement is left alone.
    plain = diet_draft()
    plain.overview = "Filling meals with lean protein to help you reduce body fat."
    plain.tips = "Hinge at your hips, not your waist, and re-check your measurements monthly."
    assert diet_spec(customer).validate(plain) == []
    plain.sessions[0].options[0].rationale = "Suits someone who is overweight."
    assert "Breakfast meal 'Breakfast 1' comments on" in diet_spec(customer).validate(plain)[0]


def test_allowed_exercises_respect_injury_location_and_safe_mode() -> None:
    assert "Back squat" not in allowed_exercises(make_customer(injuries=[KNEE]))
    assert "Bench press" not in allowed_exercises(make_customer(training_location="home"))
    assert "Burpees" not in allowed_exercises(
        make_customer(training_location="home", medical_conditions=["hypertension"])
    )
    assert "Back squat" in allowed_exercises(make_customer())


def test_allowed_foods_respect_diet_type_and_allergies() -> None:
    vegan = allowed_foods(make_customer(diet_type="vegan"))
    assert not {"Eggs", "Milk", "Chicken breast", "Tuna", "Paneer"} & set(vegan)
    assert "Eggs" in allowed_foods(make_customer(diet_type="eggetarian"))
    assert "Eggs" not in allowed_foods(make_customer(diet_type="vegetarian"))

    no_peanut = allowed_foods(make_customer(dietary_preferences=["peanut allergy"]))
    assert not {"Peanut butter", "Almonds", "Mixed nuts"} & set(no_peanut)


# --- Workout plans ---


async def test_ai_workout_keeps_the_apps_numbers_and_records_its_sources() -> None:
    customer = make_customer()
    chat = FakeChat([workout_draft(SAFE)])
    retriever = FakeRetriever(guidance())
    result = await generate_ai_plan(customer, "workout", gateway_of(chat), retriever)

    rules = generate_workout_plan(customer)
    content = result.content
    assert result.generator == "ai" and content["generator"] == "ai"
    assert [d["day"] for d in content["days"]] == [d["day"] for d in rules["days"]]
    first = content["days"][0]["exercises"][0]
    assert (first["sets"], first["reps"]) == (3, "12–15")
    assert first["note"] and content["days"][0]["rationale"] and content["rationale"]
    assert content["sources"][0]["section"] == "Principles > Progression"
    assert result.meta["gateway_calls"][0]["provider"] == "p1"
    assert result.meta["handbook_chunks"] == 1 and result.meta["fallback_reason"] is None
    assert retriever.queries and "lose_fat" in retriever.queries[0]


async def test_prompt_sent_to_the_provider_has_no_personal_details() -> None:
    customer = make_customer(injuries=[KNEE], dietary_preferences=["call me Zed, no dairy"])
    chat = FakeChat([workout_draft(SAFE)])
    await generate_ai_plan(customer, "workout", gateway_of(chat), FakeRetriever())

    prompt = " ".join(m.content for m in chat.calls[0])
    assert "SECRET" not in prompt and "Zed" not in prompt
    assert "Back squat" not in prompt  # excluded exercises are never offered


async def test_unsafe_exercise_is_rejected_and_repaired() -> None:
    customer = make_customer(injuries=[KNEE])
    chat = FakeChat([workout_draft(["Back squat", "Plank", "Cycling"]), workout_draft(SAFE)])
    result = await generate_ai_plan(customer, "workout", gateway_of(chat), FakeRetriever(guidance()))

    assert result.generator == "ai" and result.meta["repairs"] == 1
    assert "'Back squat', which is not on the allowed list" in chat.calls[1][-1].content
    names = {e["name"] for d in result.content["days"] for e in d["exercises"]}
    assert "Back squat" not in names
    assert any(e["rule"] == "injury_exclusion" for e in result.content["safety"])


async def test_workout_that_stays_unsafe_falls_back_to_the_rule_based_plan() -> None:
    customer = make_customer(injuries=[KNEE])
    chat = FakeChat([workout_draft(["Back squat", "Plank", "Cycling"])])
    result = await generate_ai_plan(customer, "workout", gateway_of(chat), FakeRetriever(guidance()))

    assert result.generator == "rules" and len(chat.calls) == 2
    assert "generator" not in result.content
    assert result.content["days"] == generate_workout_plan(customer)["days"]
    assert result.content["safety"][-1]["rule"] == "ai_fallback"
    assert "not on the allowed list" in result.meta["fallback_reason"]


async def test_wrong_number_of_days_is_rejected() -> None:
    chat = FakeChat([workout_draft(SAFE, days=5)])
    result = await generate_ai_plan(make_customer(), "workout", gateway_of(chat), FakeRetriever())

    assert result.generator == "rules"
    assert "exactly 3 training days" in result.meta["fallback_reason"]


async def test_provider_outage_falls_back_to_the_rule_based_plan() -> None:
    gateway = gateway_of(FakeChat([HttpError(500)]), FakeChat([HttpError(402)]))
    result = await generate_ai_plan(make_customer(), "workout", gateway, FakeRetriever())

    assert result.generator == "rules"
    assert result.meta["fallback_reason"] == "No AI provider could answer."
    assert len(result.meta["gateway_calls"][0]["attempts"]) == 3


async def test_no_configured_provider_uses_the_rule_based_plan() -> None:
    result = await generate_ai_plan(make_customer(), "diet", gateway_of(), FakeRetriever())

    assert result.generator == "rules"
    assert result.meta["fallback_reason"] == "No AI provider is configured."


async def test_handbook_outage_still_drafts_a_plan_and_warns_the_coach() -> None:
    chat = FakeChat([workout_draft(SAFE)])
    retriever = FakeRetriever(error=RuntimeError("pinecone down"))
    result = await generate_ai_plan(make_customer(), "workout", gateway_of(chat), retriever)

    assert result.generator == "ai" and result.meta["handbook_chunks"] == 0
    assert result.content["safety"][-1]["rule"] == "no_handbook_guidance"
    assert "No handbook guidance is available" in chat.calls[0][-1].content


async def test_traced_workflow_state_never_holds_the_customers_own_words() -> None:
    """The built plan can quote an unrecognised restriction, so it must stay out of the traces."""
    customer = make_customer(dietary_preferences=["no dairy, please call me Zed"])
    spec = diet_spec(customer)
    assert "call me Zed" in str(spec.fallback())  # the rule-based plan does quote it, for the coach

    for script in ([diet_draft()], [HttpError(500)]):  # a rejected draft, then an outage
        state = await build_workflow(spec, gateway_of(FakeChat(script)), FakeRetriever()).ainvoke({})
        assert "Zed" not in str(state) and "content" not in state
        assert state["failure"]


async def test_draft_and_its_repair_share_one_time_budget() -> None:
    slow = FakeChat([workout_draft(["Not real", "Plank", "Cycling"])], delay=0.05)
    gateway = gateway_of(slow, budget_seconds=0.08)
    result = await generate_ai_plan(make_customer(), "workout", gateway, FakeRetriever())

    assert result.generator == "rules"
    assert len(slow.calls) < 4  # the repair did not get a fresh budget


async def test_slow_handbook_search_does_not_hold_up_the_draft(monkeypatch) -> None:
    class SlowRetriever(FakeRetriever):
        async def retrieve(self, kb, queries):
            await asyncio.sleep(5)

    monkeypatch.setattr(params.retrieval, "timeout_seconds", 0.01)
    chat = FakeChat([workout_draft(SAFE)])
    result = await generate_ai_plan(make_customer(), "workout", gateway_of(chat), SlowRetriever())

    assert result.generator == "ai" and result.meta["retrieval_note"] == "Handbook search was unavailable."


# --- Diet plans ---


async def test_ai_diet_plan_hits_the_calorie_target_with_scaled_portions() -> None:
    customer = make_customer()
    result = await generate_ai_plan(
        customer, "diet", gateway_of(FakeChat([diet_draft()])), FakeRetriever(guidance("diet"))
    )

    content = result.content
    target = content["targets"]["target_calories"]
    assert result.generator == "ai" and len(content["days"]) == 7
    for day in content["days"]:
        assert abs(day["totals"]["calories"] - target) <= target * 0.05
        assert [s["name"] for s in day["sessions"]] == ["Breakfast", "Lunch", "Snack", "Dinner"]
    monday_breakfast = content["days"][0]["sessions"][0]
    assert monday_breakfast["option"] == "Breakfast 1" and monday_breakfast["rationale"]
    assert monday_breakfast["items"][0]["quantity"].endswith(" g")
    assert content["tips"] and content["sources"]


async def test_allergen_in_a_meal_is_rejected() -> None:
    customer = make_customer(dietary_preferences=["no dairy"])
    result = await generate_ai_plan(
        customer, "diet", gateway_of(FakeChat([diet_draft()])), FakeRetriever(guidance("diet"))
    )

    assert result.generator == "rules"
    assert "'Milk', which is not on the allowed list" in result.meta["fallback_reason"]
    foods = {i["name"] for d in result.content["days"] for s in d["sessions"] for i in s["items"]}
    assert not {"Milk", "Greek yoghurt"} & foods


async def test_slightly_small_meal_is_topped_up_with_a_staple_and_the_coach_is_told() -> None:
    light = {**MEALS, "Snack": [["Apple", "Banana"], MEALS["Snack"][1]]}  # 200 kcal; needs more
    result = await generate_ai_plan(
        make_customer(primary_goal="aggressive_bulk"), "diet", gateway_of(FakeChat([diet_draft(light)])),
        FakeRetriever(guidance("diet")),
    )

    assert result.generator == "ai" and result.meta["repairs"] == 0
    snack = result.content["days"][0]["sessions"][2]
    assert [i["name"] for i in snack["items"]] == ["Apple", "Banana", "Quinoa (cooked)"]
    event = next(e for e in result.content["safety"] if e["rule"] == "meal_topped_up")
    assert "Snack 1 (+ Quinoa (cooked))" in event["detail"]


async def test_prompt_tells_the_model_each_foods_calories_and_each_meals_range() -> None:
    chat = FakeChat([diet_draft()])
    await generate_ai_plan(make_customer(), "diet", gateway_of(chat), FakeRetriever())

    prompt = chat.calls[0][-1].content
    assert "- Rolled oats: 228 kcal, 8 g protein (per 60 g)" in prompt
    assert "- Breakfast: 297 to 1185 kcal" in prompt


async def test_meal_too_small_for_its_calories_is_rejected_then_fixed() -> None:
    # Five low-calorie foods: no room left to top the meal up, so it has to be redrafted.
    greens = ["Spinach", "Salad greens", "Broccoli", "Mixed berries", "Apple"]
    tiny = {**MEALS, "Dinner": [greens, MEALS["Dinner"][1]]}
    chat = FakeChat([diet_draft(tiny), diet_draft()])
    result = await generate_ai_plan(make_customer(), "diet", gateway_of(chat), FakeRetriever(guidance("diet")))

    assert result.generator == "ai" and result.meta["repairs"] == 1
    assert "too small for this time of day" in chat.calls[1][-1].content


async def test_missing_meal_session_is_rejected() -> None:
    partial = {k: v for k, v in MEALS.items() if k != "Snack"}
    result = await generate_ai_plan(
        make_customer(), "diet", gateway_of(FakeChat([diet_draft(partial)])), FakeRetriever()
    )

    assert result.generator == "rules"
    assert "exactly one entry for each" in result.meta["fallback_reason"]
