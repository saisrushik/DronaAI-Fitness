"""Fakes for the AI layer, so tests never call a provider."""

import asyncio
from typing import Any

from langchain_core.documents import Document
from langchain_core.messages import AIMessage

from app.ai.gateway.providers import Provider
from app.ai.gateway.router import LLMGateway
from app.db.models import Customer


class HttpError(Exception):
    """An SDK-style error carrying an HTTP status."""

    def __init__(self, status_code: int, message: str = "provider error") -> None:
        super().__init__(message)
        self.status_code = status_code


class FakeChat:
    """Plays back a script: each item is an object to return, raw text, or an exception."""

    def __init__(self, script: list[Any], structured: bool = True, delay: float = 0.0) -> None:
        self.script = list(script)
        self.structured = structured
        self.delay = delay
        self.calls: list[list] = []
        self.methods: list[str | None] = []

    def with_structured_output(
        self, schema: Any, include_raw: bool = False, method: str | None = None
    ) -> "FakeChat":
        if not self.structured:
            raise NotImplementedError
        self.methods.append(method)
        return self

    def bind_tools(self, tools: list, **_: Any) -> "FakeChat":
        self.tools = [tool.name for tool in tools]
        return self

    async def ainvoke(self, messages: list, **_: Any) -> Any:
        self.calls.append(list(messages))
        if self.delay:
            await asyncio.sleep(self.delay)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        if isinstance(item, AIMessage):
            return item  # a conversation turn: an answer, or a request for tools
        raw = AIMessage(
            content=item if isinstance(item, str) else "",
            usage_metadata={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        )
        if not self.structured:
            return raw
        return {"raw": raw, "parsed": None if isinstance(item, str) else item, "parsing_error": None}


async def no_sleep(_: float) -> None:
    return None


def gateway_of(*chats: FakeChat, **options: Any) -> LLMGateway:
    providers = [Provider(f"p{i}", f"model-{i}", chat) for i, chat in enumerate(chats, start=1)]
    return LLMGateway(providers, sleep=no_sleep, **options)


class FakeRetriever:
    def __init__(self, documents: list[Document] | None = None, error: Exception | None = None) -> None:
        self.documents = documents or []
        self.error = error
        self.queries: list[str] = []

    async def retrieve(self, kb: str, queries: list[str]) -> list[Document]:
        self.queries = queries
        if self.error:
            raise self.error
        return self.documents


def guidance(kb: str = "workout") -> list[Document]:
    return [
        Document(
            page_content="Keep the first weeks simple and add reps before load.",
            metadata={"id": f"{kb}-01-x-1-abc", "kb": kb, "chapter": 1, "heading": "Principles > Progression"},
        )
    ]


def make_customer(**overrides: Any) -> Customer:
    """An unsaved customer with a complete profile and a name that must never reach a prompt."""
    values = {
        "date_of_birth": None,
        "gender": "male",
        "height_cm": 178.0,
        "weight_kg": 82.0,
        "waist_cm": None,
        "neck_cm": None,
        "hip_cm": None,
        "activity_level": "moderate",
        "primary_goal": "lose_fat",
        "diet_type": "non_vegetarian",
        "budget_level": "medium",
        "dietary_preferences": [],
        "medical_conditions": [],
        "stress_level": "medium",
        "injuries": [],
        "training_experience": "intermediate",
        "training_location": "gym",
        "training_days_per_week": 3,
        "calorie_adjustment": 0,
        "profile_completed": True,
    }
    values.update(overrides)
    return Customer(**values)
