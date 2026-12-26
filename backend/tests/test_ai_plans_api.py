"""Plans through the API: drafted by the AI layer, saved as drafts, and hidden from the customer
until the coach sends them."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.ai import service
from app.ai.config import ai_settings
from app.db.models import WorkoutDietPlan
from tests.ai.fakes import FakeChat, FakeRetriever, gateway_of, guidance
from tests.ai.test_plan_generation import SAFE, diet_draft, workout_draft
from tests.conftest import COACH, CUSTOMER, CUSTOMER_PROFILE, login, register
from tests.test_requests import OTHER_COACH, _as

PLANS = "/api/v1/coach/customers/{}/plans"


@pytest.fixture
def ai_on(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    """Gives the AI layer a scripted provider. CUSTOMER_PROFILE trains 4 days a week."""
    chat = FakeChat([workout_draft(SAFE, days=4)])
    monkeypatch.setattr(service, "get_gateway", lambda: gateway_of(chat))
    monkeypatch.setattr(service, "get_retriever", lambda: FakeRetriever(guidance()))
    return chat


async def _coach_with_customer(client: AsyncClient) -> str:
    """Leaves COACH logged in and returns the linked customer's ID."""
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    me = (await client.put("/api/v1/auth/me/customer-profile", json=CUSTOMER_PROFILE)).json()
    await client.post("/api/v1/auth/logout")
    await register(client, COACH)
    await login(client, COACH["email"])
    linked = await client.post(
        "/api/v1/coach/customers/link", json={"share_code": me["customer"]["share_code"]}
    )
    return linked.json()["id"]


async def _draft(client: AsyncClient, customer_id: str, plan_type: str = "workout") -> dict:
    response = await client.post(PLANS.format(customer_id), json={"plan_type": plan_type})
    assert response.status_code == 201, response.text
    return response.json()


async def test_no_plan_is_generated_while_the_ai_layer_is_off(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ai_settings, "AI_ENABLED", False)
    customer_id = await _coach_with_customer(client)
    response = await client.post(PLANS.format(customer_id), json={"plan_type": "diet"})

    assert response.status_code == 403
    assert response.json()["detail"] == "Plan generation is switched off."
    assert (await client.get(f"/api/v1/coach/customers/{customer_id}")).json()["plans"] == []


async def test_there_is_no_way_to_ask_for_a_rule_based_plan(client: AsyncClient) -> None:
    """With no provider configured the draft is the fallback; it is never sent on its own."""
    customer_id = await _coach_with_customer(client)
    body = {"plan_type": "workout", "engine": "rules"}  # the retired option is ignored
    plan = (await client.post(PLANS.format(customer_id), json=body)).json()

    assert (plan["status"], plan["generator"]) == ("draft", "rules")
    assert plan["generation_meta"]["fallback_reason"] == "No AI provider is configured."
    await _as(client, CUSTOMER["email"])
    assert (await client.get("/api/v1/plans/mine")).json() == []


async def test_ai_draft_is_stored_and_hidden_until_the_coach_sends_it(
    client: AsyncClient, ai_on: FakeChat
) -> None:
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id)

    assert (draft["status"], draft["generator"]) == ("draft", "ai")
    assert draft["content"]["days"][0]["exercises"][0]["name"] == SAFE[0]
    assert draft["generation_meta"]["gateway_calls"][0]["provider"] == "p1"
    assert draft["generation_meta"]["prompt"] == "workout_v1"

    # It is in the database, with how it was produced.
    async with client.session_factory() as db:  # type: ignore[attr-defined]
        stored = (await db.scalars(select(WorkoutDietPlan))).one()
    assert (stored.status, stored.generator) == ("draft", "ai")
    assert stored.content["rationale"] and stored.generation_meta["handbook_chunks"] == 1

    # The customer can neither see nor accept it.
    await _as(client, CUSTOMER["email"])
    assert (await client.get("/api/v1/plans/mine")).json() == []
    assert (await client.post(f"/api/v1/plans/{draft['id']}/approve")).status_code == 404
    export = (await client.get("/api/v1/auth/me/export")).json()
    assert export["plans"] == []

    # The coach reviews and sends it.
    await _as(client, COACH["email"])
    sent = await client.post(f"/api/v1/coach/plans/{draft['id']}/send")
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    assert sent.json()["generation_meta"]["reviewed_by_coach_at"]
    assert (await client.post(f"/api/v1/coach/plans/{draft['id']}/send")).status_code == 409

    await _as(client, CUSTOMER["email"])
    mine = (await client.get("/api/v1/plans/mine")).json()
    assert [p["id"] for p in mine] == [draft["id"]]
    assert mine[0]["generator"] == "ai" and mine[0]["generation_meta"] is None
    assert mine[0]["content"] is None  # still withheld until the customer accepts
    accepted = await client.post(f"/api/v1/plans/{draft['id']}/approve")
    assert accepted.json()["content"]["rationale"]
    messages = [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]
    assert any("sent you a new workout plan" in m for m in messages)


async def test_discarded_draft_disappears_for_everyone(client: AsyncClient, ai_on: FakeChat) -> None:
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id)

    discarded = await client.post(f"/api/v1/coach/plans/{draft['id']}/discard")
    assert discarded.status_code == 200
    detail = (await client.get(f"/api/v1/coach/customers/{customer_id}")).json()
    assert detail["plans"] == [] and detail["workout_plan_count"] == 0
    assert (await client.post(f"/api/v1/coach/plans/{draft['id']}/send")).status_code == 409

    await _as(client, CUSTOMER["email"])
    assert (await client.get("/api/v1/plans/mine")).json() == []


async def test_only_the_customers_own_coach_can_send_or_discard_a_draft(
    client: AsyncClient, ai_on: FakeChat
) -> None:
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id)

    await client.post("/api/v1/auth/logout")
    await register(client, OTHER_COACH)
    await login(client, OTHER_COACH["email"])
    for action in ("send", "discard"):
        assert (await client.post(f"/api/v1/coach/plans/{draft['id']}/{action}")).status_code == 404

    await _as(client, CUSTOMER["email"])
    for action in ("send", "discard"):
        assert (await client.post(f"/api/v1/coach/plans/{draft['id']}/{action}")).status_code == 403


async def test_failed_ai_draft_is_saved_as_a_rule_based_draft_for_review(
    client: AsyncClient, ai_on: FakeChat
) -> None:
    ai_on.script = [workout_draft(["Not a real exercise", "Plank", "Cycling"], days=4)]
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id)

    assert (draft["status"], draft["generator"]) == ("draft", "rules")
    assert "not on the allowed list" in draft["generation_meta"]["fallback_reason"]
    assert draft["content"]["safety"][-1]["rule"] == "ai_fallback"


async def test_ai_diet_draft_can_be_edited_by_the_coach_before_sending(
    client: AsyncClient, ai_on: FakeChat
) -> None:
    ai_on.script = [diet_draft()]
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id, "diet")
    assert draft["title"].startswith("Weekly diet plan")

    removed = await client.delete(
        f"/api/v1/coach/plans/{draft['id']}/meals", params={"day": "Monday", "session": "Snack"}
    )
    assert removed.status_code == 200 and removed.json()["status"] == "draft"
    assert len(removed.json()["content"]["days"][0]["sessions"]) == 3


async def test_draft_is_not_sent_if_the_customer_has_since_added_an_allergy(
    client: AsyncClient, ai_on: FakeChat
) -> None:
    ai_on.script = [diet_draft()]
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id, "diet")

    await _as(client, CUSTOMER["email"])
    changed = {**CUSTOMER_PROFILE, "dietary_preferences": ["tree nut allergy"]}
    assert (await client.put("/api/v1/auth/me/customer-profile", json=changed)).status_code == 200

    await _as(client, COACH["email"])
    refused = await client.post(f"/api/v1/coach/plans/{draft['id']}/send")
    assert refused.status_code == 409
    assert "Almonds" in refused.json()["detail"] and "Mixed nuts" in refused.json()["detail"]


async def test_sent_draft_becomes_the_customers_newest_plan(client: AsyncClient, ai_on: FakeChat) -> None:
    customer_id = await _coach_with_customer(client)
    first = await _draft(client, customer_id)
    second = await _draft(client, customer_id)
    for plan in (second, first):  # the older draft is sent last
        assert (await client.post(f"/api/v1/coach/plans/{plan['id']}/send")).status_code == 200

    await _as(client, CUSTOMER["email"])
    mine = [p["id"] for p in (await client.get("/api/v1/plans/mine")).json()]
    assert mine == [first["id"], second["id"]]  # ordered by when the customer received them


async def test_drafts_and_their_safety_checks_end_with_the_coaching(
    client: AsyncClient, ai_on: FakeChat
) -> None:
    ai_on.script = [workout_draft(["Not a real exercise", "Plank", "Cycling"], days=4)]
    customer_id = await _coach_with_customer(client)
    draft = await _draft(client, customer_id)  # falls back, so an ai_fallback check is logged

    await _as(client, CUSTOMER["email"])
    export = (await client.get("/api/v1/auth/me/export")).json()
    assert export["plans"] == [] and export["safety_checks"] == []
    assert (await client.post("/api/v1/plans/my-coach/leave")).status_code == 200

    async with client.session_factory() as db:  # type: ignore[attr-defined]
        stored = (await db.scalars(select(WorkoutDietPlan))).one()
    assert stored.status == "discarded"
    await _as(client, COACH["email"])
    assert (await client.post(f"/api/v1/coach/plans/{draft['id']}/send")).status_code in (403, 409)


async def test_pilot_list_and_daily_limit_are_enforced(
    client: AsyncClient, ai_on: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    customer_id = await _coach_with_customer(client)
    body = {"plan_type": "workout"}

    monkeypatch.setattr(ai_settings, "AI_PILOT_COACH_IDS", "some-other-coach")
    assert (await client.post(PLANS.format(customer_id), json=body)).status_code == 403

    monkeypatch.setattr(ai_settings, "AI_PILOT_COACH_IDS", "")
    monkeypatch.setattr(ai_settings, "AI_DAILY_LIMIT_PER_COACH", 1)
    assert (await client.post(PLANS.format(customer_id), json=body)).status_code == 201
    limited = await client.post(PLANS.format(customer_id), json=body)
    assert limited.status_code == 429 and "limit" in limited.json()["detail"]
